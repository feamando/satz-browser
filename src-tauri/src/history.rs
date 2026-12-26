//! v0.41 Browsing History: the Rust half of recording.
//!
//! Pure, unit-tested helpers (navigation source plumbing, transition classification, the
//! recording guard, SPA and title debouncers, PNG data URLs) plus fire-and-forget posts to the
//! sidecar `/history/*` routes (`dev/plans/v0.41-browsing-history-autosuggest/CONTRACT.md` §1).
//! Posting never blocks navigation: every post runs on its own thread with a 600 ms connect
//! timeout, mirroring `post_dwell_ingest` in `webview_manager.rs`.

use crate::db::{DbState, TabHistoryContext};
use std::collections::HashMap;
use std::io::{Read, Write};
use std::net::TcpStream;
use std::sync::Mutex;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use tauri::{AppHandle, Manager};

/// Accepted `nav_source` values (`navigate_tab`, `open_tab`, `control_tab`, `navigate_and_capture_tab`).
pub const NAV_SOURCES: &[&str] = &[
    "typed",
    "suggestion",
    "bookmark",
    "link",
    "agent",
    "reload",
    "back_forward",
];
/// SPA URL must be stable this long before a `spa` visit is recorded (also the per-tab rate cap).
pub const SPA_STABLE_MS: u64 = 1500;
/// Title posts are debounced to once per 2 s per tab.
pub const TITLE_DEBOUNCE_MS: u64 = 2000;
/// A frontend-supplied nav source is kept until the next load finishes, at most this long.
pub const PENDING_NAV_SOURCE_TTL: Duration = Duration::from_secs(60);
/// Agent DOM actions (clicks) may or may not navigate; their `agent` mark expires quickly.
pub const AGENT_ACTION_NAV_SOURCE_TTL: Duration = Duration::from_secs(10);
/// `export_legacy_history` row cap.
pub const LEGACY_EXPORT_CAP: usize = 50_000;
/// Sidecar connect timeout for every history post.
pub const HISTORY_POST_CONNECT_TIMEOUT: Duration = Duration::from_millis(600);

/// Validates a caller-supplied nav source. Unknown values are dropped (never forwarded).
pub fn normalize_nav_source(raw: Option<&str>) -> Option<&'static str> {
    let clean = raw?.trim().to_ascii_lowercase();
    NAV_SOURCES.iter().copied().find(|s| *s == clean)
}

/// Default nav source for the shell's back/forward/reload buttons (`control_tab`).
pub fn nav_source_for_control_action(action: &str) -> Option<&'static str> {
    match action.trim().to_ascii_lowercase().as_str() {
        "back" | "forward" => Some("back_forward"),
        "reload" => Some("reload"),
        _ => None,
    }
}

/// Transition of a finished full-document load.
/// An explicit pending nav source wins; otherwise the page's own Navigation Timing type
/// (`performance.getEntriesByType('navigation')[0].type`) marks reload and back/forward;
/// everything else the page started itself is `link`.
pub fn classify_load_transition(pending: Option<&str>, perf_nav_type: Option<&str>) -> &'static str {
    if let Some(src) = normalize_nav_source(pending) {
        return src;
    }
    match perf_nav_type.map(|s| s.trim().to_ascii_lowercase()).as_deref() {
        Some("reload") => "reload",
        Some("back_forward") => "back_forward",
        _ => "link",
    }
}

/// JS returning the Navigation Timing type of the current document (`navigate`, `reload`, `back_forward`, `prerender`).
pub const PERF_NAV_TYPE_JS: &str = "(() => { try { const e = performance.getEntriesByType('navigation')[0]; return e && typeof e.type === 'string' ? e.type : ''; } catch (_) { return ''; } })()";

/// Only `http`/`https` pages are history.
pub fn is_recordable_history_scheme(url: &str) -> bool {
    let lower = url.trim_start().to_ascii_lowercase();
    lower.starts_with("http://") || lower.starts_with("https://")
}

/// URL without its `#fragment` (fragment-only changes are not navigations).
pub fn strip_fragment(url: &str) -> &str {
    match url.find('#') {
        Some(idx) => &url[..idx],
        None => url,
    }
}

#[derive(Debug, Clone, Copy)]
pub struct HistoryGuardInput<'a> {
    pub url: &'a str,
    pub origin: &'a str,
    pub ephemeral: bool,
    pub incognito: bool,
    pub locked: bool,
}

/// Why Rust must not send a history post (`None` = send). The sidecar re-checks every guard.
/// Order matters only for the reason reported; any `Some` blocks.
pub fn history_skip_reason(input: &HistoryGuardInput<'_>) -> Option<&'static str> {
    if input.locked {
        return Some("locked");
    }
    if input.ephemeral {
        return Some("ephemeral");
    }
    if input.incognito {
        return Some("incognito");
    }
    let origin = input.origin.trim().to_ascii_lowercase();
    if origin == "settings" || origin == "news_settings" {
        return Some("settings_origin");
    }
    if !is_recordable_history_scheme(input.url) {
        return Some("excluded_scheme");
    }
    None
}

/// Result of polling a debouncer.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum DebouncePoll<T> {
    /// Value is due now.
    Fire(T),
    /// Check again after this long.
    Wait(Duration),
    /// Nothing pending; the checker may exit.
    Idle,
}

/// Per-tab nav sources supplied by the shell, consumed by the next finished load.
#[derive(Debug, Default)]
pub struct PendingNavSources {
    map: HashMap<String, (&'static str, Instant, Duration)>,
}

impl PendingNavSources {
    pub fn set(&mut self, tab_id: &str, source: Option<&str>, now: Instant, ttl: Duration) -> bool {
        let Some(src) = normalize_nav_source(source) else {
            return false;
        };
        if tab_id.trim().is_empty() {
            return false;
        }
        self.map.insert(tab_id.to_string(), (src, now, ttl));
        true
    }

    /// Sets the source only when no unexpired explicit source is pending (keeps a frontend `typed`).
    pub fn set_if_absent(&mut self, tab_id: &str, source: Option<&str>, now: Instant, ttl: Duration) -> bool {
        if let Some((_, at, old_ttl)) = self.map.get(tab_id) {
            if now.saturating_duration_since(*at) <= *old_ttl {
                return false;
            }
        }
        self.set(tab_id, source, now, ttl)
    }

    pub fn take(&mut self, tab_id: &str, now: Instant) -> Option<&'static str> {
        let (src, at, ttl) = self.map.remove(tab_id)?;
        if now.saturating_duration_since(at) <= ttl {
            Some(src)
        } else {
            None
        }
    }

    pub fn peek(&self, tab_id: &str, now: Instant) -> Option<&'static str> {
        self.map
            .get(tab_id)
            .filter(|(_, at, ttl)| now.saturating_duration_since(*at) <= *ttl)
            .map(|(src, _, _)| *src)
    }

    pub fn remove(&mut self, tab_id: &str) {
        self.map.remove(tab_id);
    }
}

#[derive(Debug, Default)]
struct SpaTabState {
    /// Fragment-stripped URL of the last recorded visit (load or spa).
    last_recorded: String,
    pending: Option<(String, Instant)>,
    last_emit: Option<Instant>,
    loading: bool,
    checker_running: bool,
}

/// Same-document (pushState / replaceState / popstate) URL changes, debounced to a `spa`
/// visit once the URL is stable for `SPA_STABLE_MS`, at most one per `SPA_STABLE_MS` per tab.
/// Full-document loads are owned by `on_page_load`: a load beginning drops any candidate and a
/// finished load becomes the new baseline, so a navigation is never recorded twice.
#[derive(Debug)]
pub struct SpaNavTracker {
    tabs: HashMap<String, SpaTabState>,
    stable: Duration,
}

impl Default for SpaNavTracker {
    fn default() -> Self {
        Self::with_stable(Duration::from_millis(SPA_STABLE_MS))
    }
}

impl SpaNavTracker {
    pub fn with_stable(stable: Duration) -> Self {
        Self {
            tabs: HashMap::new(),
            stable,
        }
    }

    pub fn note_load_begin(&mut self, tab_id: &str) {
        let st = self.tabs.entry(tab_id.to_string()).or_default();
        st.loading = true;
        st.pending = None;
    }

    pub fn note_load_finished(&mut self, tab_id: &str, url: &str) {
        let st = self.tabs.entry(tab_id.to_string()).or_default();
        st.loading = false;
        st.pending = None;
        st.last_recorded = strip_fragment(url).to_string();
    }

    /// Records a same-document URL change. Returns `true` when the caller must start a checker
    /// (one checker per tab at a time).
    pub fn note_url_change(&mut self, tab_id: &str, url: &str, now: Instant) -> bool {
        let st = self.tabs.entry(tab_id.to_string()).or_default();
        if !is_recordable_history_scheme(url) {
            st.pending = None;
            return false;
        }
        if st.loading {
            return false;
        }
        let norm = strip_fragment(url);
        if norm == st.last_recorded {
            // Fragment-only change, or back to the recorded URL: nothing to record.
            st.pending = None;
            return false;
        }
        match st.pending.as_mut() {
            Some((p, _)) if strip_fragment(p) == norm => {
                // Same document URL with a different fragment: keep the stability timer.
                *p = url.to_string();
            }
            _ => st.pending = Some((url.to_string(), now)),
        }
        if st.checker_running {
            false
        } else {
            st.checker_running = true;
            true
        }
    }

    pub fn poll(&mut self, tab_id: &str, now: Instant) -> DebouncePoll<String> {
        let stable = self.stable;
        let Some(st) = self.tabs.get_mut(tab_id) else {
            return DebouncePoll::Idle;
        };
        if st.loading {
            st.pending = None;
        }
        let Some((url, changed_at)) = st.pending.clone() else {
            st.checker_running = false;
            return DebouncePoll::Idle;
        };
        let since_change = now.saturating_duration_since(changed_at);
        if since_change < stable {
            return DebouncePoll::Wait(stable - since_change);
        }
        if let Some(last) = st.last_emit {
            let since_emit = now.saturating_duration_since(last);
            if since_emit < stable {
                return DebouncePoll::Wait(stable - since_emit);
            }
        }
        st.pending = None;
        st.checker_running = false;
        let norm = strip_fragment(&url).to_string();
        if norm == st.last_recorded {
            return DebouncePoll::Idle;
        }
        st.last_recorded = norm;
        st.last_emit = Some(now);
        DebouncePoll::Fire(url)
    }

    /// Clears the checker flag after a checker gave up (so the next change starts a new one).
    pub fn reset_checker(&mut self, tab_id: &str) {
        if let Some(st) = self.tabs.get_mut(tab_id) {
            st.checker_running = false;
        }
    }

    pub fn remove_tab(&mut self, tab_id: &str) {
        self.tabs.remove(tab_id);
    }
}

#[derive(Debug, Default)]
struct TitleTabState {
    pending: Option<(String, String, Instant)>,
    latest: Option<(String, String)>,
    last_sent: Option<(String, String, Instant)>,
    checker_running: bool,
}

/// Trailing 2 s debounce for `/history/title`, plus the latest known title per tab
/// (used as the visit title when the title arrived before the load finished).
#[derive(Debug)]
pub struct TitleDebouncer {
    tabs: HashMap<String, TitleTabState>,
    quiet: Duration,
}

impl Default for TitleDebouncer {
    fn default() -> Self {
        Self::with_quiet(Duration::from_millis(TITLE_DEBOUNCE_MS))
    }
}

impl TitleDebouncer {
    pub fn with_quiet(quiet: Duration) -> Self {
        Self {
            tabs: HashMap::new(),
            quiet,
        }
    }

    /// Returns `true` when the caller must start a checker.
    pub fn note_title(&mut self, tab_id: &str, url: &str, title: &str, now: Instant) -> bool {
        let clean = title.trim();
        if clean.is_empty() || !is_recordable_history_scheme(url) {
            return false;
        }
        let st = self.tabs.entry(tab_id.to_string()).or_default();
        st.latest = Some((url.to_string(), clean.to_string()));
        st.pending = Some((url.to_string(), clean.to_string(), now));
        if st.checker_running {
            false
        } else {
            st.checker_running = true;
            true
        }
    }

    pub fn poll(&mut self, tab_id: &str, now: Instant) -> DebouncePoll<(String, String)> {
        let quiet = self.quiet;
        let Some(st) = self.tabs.get_mut(tab_id) else {
            return DebouncePoll::Idle;
        };
        let Some((url, title, changed_at)) = st.pending.clone() else {
            st.checker_running = false;
            return DebouncePoll::Idle;
        };
        let since_change = now.saturating_duration_since(changed_at);
        if since_change < quiet {
            return DebouncePoll::Wait(quiet - since_change);
        }
        if let Some((_, _, sent_at)) = st.last_sent.as_ref() {
            let since_sent = now.saturating_duration_since(*sent_at);
            if since_sent < quiet {
                return DebouncePoll::Wait(quiet - since_sent);
            }
        }
        st.pending = None;
        st.checker_running = false;
        let duplicate = st
            .last_sent
            .as_ref()
            .is_some_and(|(u, t, _)| u == &url && t == &title);
        if duplicate {
            return DebouncePoll::Idle;
        }
        st.last_sent = Some((url.clone(), title.clone(), now));
        DebouncePoll::Fire((url, title))
    }

    /// Latest title seen for `url` on this tab (fragment-insensitive).
    pub fn latest_title_for(&self, tab_id: &str, url: &str) -> Option<String> {
        let (u, t) = self.tabs.get(tab_id)?.latest.as_ref()?;
        (strip_fragment(u) == strip_fragment(url)).then(|| t.clone())
    }

    pub fn reset_checker(&mut self, tab_id: &str) {
        if let Some(st) = self.tabs.get_mut(tab_id) {
            st.checker_running = false;
        }
    }

    pub fn remove_tab(&mut self, tab_id: &str) {
        self.tabs.remove(tab_id);
    }
}

/// Per-webview recording mode, set whenever a tab webview is built.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct TabWebviewMode {
    pub incognito: bool,
    /// The webview emits `tab-page-event` to the shell (false for hidden agent capture webviews).
    pub page_events: bool,
}

/// Managed Tauri state for history recording (in-memory only; nothing here is persisted).
#[derive(Debug, Default)]
pub struct HistoryState {
    pub pending_nav: Mutex<PendingNavSources>,
    pub spa: Mutex<SpaNavTracker>,
    pub titles: Mutex<TitleDebouncer>,
    pub modes: Mutex<HashMap<String, TabWebviewMode>>,
}

impl HistoryState {
    pub fn set_nav_source(&self, tab_id: &str, source: Option<&str>, ttl: Duration) -> bool {
        self.pending_nav
            .lock()
            .map(|mut g| g.set(tab_id, source, Instant::now(), ttl))
            .unwrap_or(false)
    }

    pub fn set_nav_source_if_absent(&self, tab_id: &str, source: Option<&str>, ttl: Duration) -> bool {
        self.pending_nav
            .lock()
            .map(|mut g| g.set_if_absent(tab_id, source, Instant::now(), ttl))
            .unwrap_or(false)
    }

    pub fn take_nav_source(&self, tab_id: &str) -> Option<&'static str> {
        self.pending_nav
            .lock()
            .ok()
            .and_then(|mut g| g.take(tab_id, Instant::now()))
    }

    pub fn set_mode(&self, tab_id: &str, mode: TabWebviewMode) {
        if let Ok(mut g) = self.modes.lock() {
            g.insert(tab_id.to_string(), mode);
        }
    }

    pub fn is_incognito(&self, tab_id: &str) -> bool {
        self.modes
            .lock()
            .ok()
            .and_then(|g| g.get(tab_id).copied())
            .is_some_and(|m| m.incognito)
    }

    pub fn emits_page_events(&self, tab_id: &str) -> bool {
        self.modes
            .lock()
            .ok()
            .and_then(|g| g.get(tab_id).copied())
            .is_some_and(|m| m.page_events)
    }

    pub fn latest_title_for(&self, tab_id: &str, url: &str) -> Option<String> {
        self.titles.lock().ok()?.latest_title_for(tab_id, url)
    }

    /// Drops every per-tab entry (tab closed for good).
    pub fn forget_tab(&self, tab_id: &str) {
        if let Ok(mut g) = self.pending_nav.lock() {
            g.remove(tab_id);
        }
        if let Ok(mut g) = self.spa.lock() {
            g.remove_tab(tab_id);
        }
        if let Ok(mut g) = self.titles.lock() {
            g.remove_tab(tab_id);
        }
        if let Ok(mut g) = self.modes.lock() {
            g.remove(tab_id);
        }
    }
}

const B64: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

/// Standard (RFC 4648) base64 with padding.
pub fn base64_encode(bytes: &[u8]) -> String {
    let mut out = String::with_capacity(bytes.len().div_ceil(3) * 4);
    for chunk in bytes.chunks(3) {
        let b0 = chunk[0] as u32;
        let b1 = chunk.get(1).copied().unwrap_or(0) as u32;
        let b2 = chunk.get(2).copied().unwrap_or(0) as u32;
        let n = (b0 << 16) | (b1 << 8) | b2;
        out.push(B64[((n >> 18) & 63) as usize] as char);
        out.push(B64[((n >> 12) & 63) as usize] as char);
        out.push(if chunk.len() > 1 { B64[((n >> 6) & 63) as usize] as char } else { '=' });
        out.push(if chunk.len() > 2 { B64[(n & 63) as usize] as char } else { '=' });
    }
    out
}

const PNG_SIGNATURE: [u8; 8] = [0x89, b'P', b'N', b'G', 0x0D, 0x0A, 0x1A, 0x0A];

/// `data:image/png;base64,...` for PNG bytes; `None` for anything that is not a PNG.
pub fn png_data_url(png: &[u8]) -> Option<String> {
    if png.len() < PNG_SIGNATURE.len() || png[..PNG_SIGNATURE.len()] != PNG_SIGNATURE {
        return None;
    }
    Some(format!("data:image/png;base64,{}", base64_encode(png)))
}

pub fn epoch_secs_f64() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| (d.as_millis() as f64) / 1000.0)
        .unwrap_or(0.0)
}

/// `POST /history/visit` body (CONTRACT §1).
#[allow(clippy::too_many_arguments)]
pub fn build_visit_payload(
    ctx: &TabHistoryContext,
    tab_id: &str,
    url: &str,
    title: &str,
    transition: &str,
    ts: f64,
    incognito: bool,
    redirect_from: &[String],
) -> serde_json::Value {
    let mut body = serde_json::json!({
        "url": url,
        "title": title,
        "tab_id": tab_id,
        "conversation_id": ctx.conversation_id,
        "transition": transition,
        "ts": ts,
        "origin": ctx.origin,
        "ephemeral": ctx.ephemeral,
        "incognito": incognito,
    });
    if !redirect_from.is_empty() {
        body["redirect_from"] = serde_json::json!(redirect_from);
    }
    body
}

pub fn is_app_locked<R: tauri::Runtime>(app: &AppHandle<R>) -> bool {
    // Fail closed: without a lock monitor (early startup, tests) nothing is recorded.
    app.try_state::<crate::lock_monitor::LockMonitor>()
        .map(|m| m.is_locked())
        .unwrap_or(true)
}

fn sidecar_endpoint<R: tauri::Runtime>(app: &AppHandle<R>) -> Option<(u16, String)> {
    let sc = app.try_state::<crate::SidecarState>()?;
    let (port, _) = sc.verified_port_and_base()?;
    if port == 0 || sc.token.is_empty() {
        return None;
    }
    Some((port, sc.token.clone()))
}

/// Raw-TCP authenticated JSON POST to the local sidecar (blocking; call from a worker thread).
pub fn post_sidecar_json(port: u16, token: &str, path: &str, body: &serde_json::Value) -> bool {
    let addr_str = format!("127.0.0.1:{}", port);
    let Ok(sock_addr) = addr_str.parse() else {
        return false;
    };
    let Ok(mut stream) = TcpStream::connect_timeout(&sock_addr, HISTORY_POST_CONNECT_TIMEOUT) else {
        return false;
    };
    let _ = stream.set_write_timeout(Some(Duration::from_secs(2)));
    let _ = stream.set_read_timeout(Some(Duration::from_secs(2)));
    let body_bytes = body.to_string().into_bytes();
    let req = format!(
        "POST {} HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nX-Satz-Token: {}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
        path,
        port,
        token,
        body_bytes.len()
    );
    if stream.write_all(req.as_bytes()).is_err() || stream.write_all(&body_bytes).is_err() {
        return false;
    }
    let mut resp = Vec::new();
    let _ = stream.read_to_end(&mut resp);
    resp.starts_with(b"HTTP/1.1 2") || resp.starts_with(b"HTTP/1.0 2")
}

fn post_in_background<R: tauri::Runtime>(app: &AppHandle<R>, path: &'static str, body: serde_json::Value) {
    let Some((port, token)) = sidecar_endpoint(app) else {
        return;
    };
    let _ = std::thread::Builder::new()
        .name("satz-history-post".into())
        .spawn(move || {
            let _ = post_sidecar_json(port, &token, path, &body);
        });
}

/// Looks up the tab's conversation and applies every Rust-side guard.
/// Blocking DB read; call it off the main thread.
pub fn guarded_tab_context<R: tauri::Runtime>(
    app: &AppHandle<R>,
    tab_id: &str,
    url: &str,
    incognito: bool,
) -> Option<TabHistoryContext> {
    let db = app.try_state::<DbState>()?;
    let ctx = db.get_tab_history_context(tab_id).ok().flatten()?;
    let guard = HistoryGuardInput {
        url,
        origin: &ctx.origin,
        ephemeral: ctx.ephemeral,
        incognito,
        locked: is_app_locked(app),
    };
    if history_skip_reason(&guard).is_some() {
        return None;
    }
    Some(ctx)
}

/// Sends `POST /history/visit` for an already-classified visit. Blocking; call from a worker thread.
pub fn send_history_visit_blocking<R: tauri::Runtime>(
    app: &AppHandle<R>,
    ctx: &TabHistoryContext,
    tab_id: &str,
    url: &str,
    title_hint: Option<&str>,
    transition: &str,
    incognito: bool,
) {
    let Some((port, token)) = sidecar_endpoint(app) else {
        return;
    };
    let title = title_hint
        .map(|t| t.trim().to_string())
        .filter(|t| !t.is_empty())
        .or_else(|| {
            app.try_state::<HistoryState>()
                .and_then(|hs| hs.latest_title_for(tab_id, url))
        })
        .unwrap_or_else(|| ctx.title.clone());
    let body = build_visit_payload(ctx, tab_id, url, &title, transition, epoch_secs_f64(), incognito, &[]);
    let _ = post_sidecar_json(port, &token, "/history/visit", &body);
}

/// Fire-and-forget `POST /history/title {url, title, tab_id}` (called by the title debouncer).
pub fn post_history_title<R: tauri::Runtime>(app: &AppHandle<R>, tab_id: &str, url: &str, title: &str) {
    let app_c = app.clone();
    let tid = tab_id.to_string();
    let url_c = url.to_string();
    let title_c = title.to_string();
    let _ = std::thread::Builder::new()
        .name("satz-history-title".into())
        .spawn(move || {
            let incognito = app_c
                .try_state::<HistoryState>()
                .is_some_and(|hs| hs.is_incognito(&tid));
            if guarded_tab_context(&app_c, &tid, &url_c, incognito).is_none() {
                return;
            }
            let Some((port, token)) = sidecar_endpoint(&app_c) else {
                return;
            };
            let body = serde_json::json!({"url": url_c, "title": title_c, "tab_id": tid});
            let _ = post_sidecar_json(port, &token, "/history/title", &body);
        });
}

/// Queues a debounced title post for the tab (2 s trailing, once per 2 s).
pub fn schedule_history_title<R: tauri::Runtime>(app: &AppHandle<R>, tab_id: &str, url: &str, title: &str) {
    let Some(hs) = app.try_state::<HistoryState>() else {
        return;
    };
    let start = hs
        .titles
        .lock()
        .map(|mut g| g.note_title(tab_id, url, title, Instant::now()))
        .unwrap_or(false);
    if !start {
        return;
    }
    let app_c = app.clone();
    let tid = tab_id.to_string();
    let _ = std::thread::Builder::new()
        .name("satz-history-title-debounce".into())
        .spawn(move || {
            let mut wait = Duration::from_millis(TITLE_DEBOUNCE_MS + 20);
            for _ in 0..512 {
                std::thread::sleep(wait);
                let Some(hs) = app_c.try_state::<HistoryState>() else {
                    return;
                };
                let poll = match hs.titles.lock() {
                    Ok(mut g) => g.poll(&tid, Instant::now()),
                    Err(_) => return,
                };
                match poll {
                    DebouncePoll::Fire((url, title)) => {
                        post_history_title(&app_c, &tid, &url, &title);
                        return;
                    }
                    DebouncePoll::Wait(d) => wait = d + Duration::from_millis(20),
                    DebouncePoll::Idle => return,
                }
            }
            if let Some(hs) = app_c.try_state::<HistoryState>() {
                if let Ok(mut g) = hs.titles.lock() {
                    g.reset_checker(&tid);
                }
            }
        });
}

/// Fire-and-forget `POST /history/closed_tab` for a site tab that was just closed.
/// `ctx` must be read before the tab row is marked closed.
pub fn post_closed_tab<R: tauri::Runtime>(app: &AppHandle<R>, tab_id: &str, ctx: &TabHistoryContext) {
    if ctx.kind != "site" {
        return;
    }
    let incognito = app
        .try_state::<HistoryState>()
        .is_some_and(|hs| hs.is_incognito(tab_id));
    let guard = HistoryGuardInput {
        url: &ctx.url,
        origin: &ctx.origin,
        ephemeral: ctx.ephemeral,
        incognito,
        locked: is_app_locked(app),
    };
    if history_skip_reason(&guard).is_some() {
        return;
    }
    let body = serde_json::json!({
        "tab_id": tab_id,
        "conversation_id": ctx.conversation_id,
        "url": ctx.url,
        "title": ctx.title,
        "kind": ctx.kind,
        "closed_ts": epoch_secs_f64(),
    });
    post_in_background(app, "/history/closed_tab", body);
}

#[cfg(test)]
mod tests {
    use super::*;

    fn ms(n: u64) -> Duration {
        Duration::from_millis(n)
    }

    #[test]
    fn nav_source_validation_and_control_defaults() {
        assert_eq!(normalize_nav_source(Some("typed")), Some("typed"));
        assert_eq!(normalize_nav_source(Some(" Suggestion ")), Some("suggestion"));
        assert_eq!(normalize_nav_source(Some("BACK_FORWARD")), Some("back_forward"));
        assert_eq!(normalize_nav_source(Some("spa")), None, "spa is Rust-detected only");
        assert_eq!(normalize_nav_source(Some("redirect")), None);
        assert_eq!(normalize_nav_source(Some("<script>")), None);
        assert_eq!(normalize_nav_source(Some("")), None);
        assert_eq!(normalize_nav_source(None), None);
        assert_eq!(nav_source_for_control_action("back"), Some("back_forward"));
        assert_eq!(nav_source_for_control_action("forward"), Some("back_forward"));
        assert_eq!(nav_source_for_control_action("reload"), Some("reload"));
        assert_eq!(nav_source_for_control_action("stop"), None);
    }

    #[test]
    fn transition_classification_prefers_explicit_source() {
        assert_eq!(classify_load_transition(Some("typed"), Some("reload")), "typed");
        assert_eq!(classify_load_transition(Some("agent"), None), "agent");
        assert_eq!(classify_load_transition(Some("bookmark"), Some("navigate")), "bookmark");
        assert_eq!(classify_load_transition(None, Some("reload")), "reload");
        assert_eq!(classify_load_transition(None, Some("back_forward")), "back_forward");
        assert_eq!(classify_load_transition(None, Some("navigate")), "link");
        assert_eq!(classify_load_transition(None, Some("prerender")), "link");
        assert_eq!(classify_load_transition(None, None), "link");
        // Invalid explicit source falls through to the page's own load type.
        assert_eq!(classify_load_transition(Some("bogus"), Some("reload")), "reload");
    }

    #[test]
    fn pending_nav_source_is_consumed_once_and_expires() {
        let t0 = Instant::now();
        let mut p = PendingNavSources::default();
        assert!(p.set("tab-1", Some("typed"), t0, PENDING_NAV_SOURCE_TTL));
        assert!(!p.set("tab-1", Some("bogus"), t0, PENDING_NAV_SOURCE_TTL));
        assert_eq!(p.peek("tab-1", t0), Some("typed"));
        // An agent default never overwrites an explicit frontend source.
        assert!(!p.set_if_absent("tab-1", Some("agent"), t0 + ms(10), PENDING_NAV_SOURCE_TTL));
        assert_eq!(p.take("tab-1", t0 + ms(500)), Some("typed"));
        assert_eq!(p.take("tab-1", t0 + ms(600)), None, "consumed by the first finished load");

        assert!(p.set_if_absent("tab-2", Some("agent"), t0, AGENT_ACTION_NAV_SOURCE_TTL));
        assert_eq!(p.take("tab-2", t0 + Duration::from_secs(11)), None, "expired");

        // An expired entry no longer blocks set_if_absent.
        p.set("tab-3", Some("typed"), t0, ms(100));
        assert!(p.set_if_absent("tab-3", Some("agent"), t0 + ms(200), ms(100)));
        assert_eq!(p.take("tab-3", t0 + ms(250)), Some("agent"));
    }

    #[test]
    fn history_guard_predicate_blocks_every_case() {
        let ok = HistoryGuardInput {
            url: "https://example.test/a",
            origin: "chat",
            ephemeral: false,
            incognito: false,
            locked: false,
        };
        assert_eq!(history_skip_reason(&ok), None);
        assert_eq!(history_skip_reason(&HistoryGuardInput { origin: "direct", url: "http://example.test", ..ok }), None);
        assert_eq!(history_skip_reason(&HistoryGuardInput { locked: true, ..ok }), Some("locked"));
        assert_eq!(history_skip_reason(&HistoryGuardInput { ephemeral: true, ..ok }), Some("ephemeral"));
        assert_eq!(history_skip_reason(&HistoryGuardInput { incognito: true, ..ok }), Some("incognito"));
        assert_eq!(history_skip_reason(&HistoryGuardInput { origin: "settings", ..ok }), Some("settings_origin"));
        assert_eq!(history_skip_reason(&HistoryGuardInput { origin: " News_Settings ", ..ok }), Some("settings_origin"));
        for url in [
            "satzmail://message/1",
            "about:blank",
            "data:text/html,hi",
            "blob:https://example.test/x",
            "file:///tmp/x.html",
            "javascript:alert(1)",
            "",
        ] {
            assert_eq!(
                history_skip_reason(&HistoryGuardInput { url, ..ok }),
                Some("excluded_scheme"),
                "{url}"
            );
        }
        // Locked wins over everything else and blocks valid pages.
        assert_eq!(
            history_skip_reason(&HistoryGuardInput { locked: true, ephemeral: true, url: "about:blank", ..ok }),
            Some("locked")
        );
    }

    #[test]
    fn spa_tracker_debounces_and_ignores_fragments() {
        let t0 = Instant::now();
        let mut s = SpaNavTracker::with_stable(ms(1500));
        s.note_load_finished("t", "https://app.test/inbox");

        // Fragment-only change: ignored.
        assert!(!s.note_url_change("t", "https://app.test/inbox#section", t0));
        assert_eq!(s.poll("t", t0 + ms(2000)), DebouncePoll::Idle);

        // pushState: checker starts, fires only after 1.5 s of stability.
        assert!(s.note_url_change("t", "https://app.test/thread/1", t0));
        assert_eq!(s.poll("t", t0 + ms(1000)), DebouncePoll::Wait(ms(500)));
        // URL changes again before stable: timer restarts, no second checker.
        assert!(!s.note_url_change("t", "https://app.test/thread/2", t0 + ms(1200)));
        assert_eq!(s.poll("t", t0 + ms(1500)), DebouncePoll::Wait(ms(1200)));
        // Fragment tweak on the pending URL keeps the timer.
        assert!(!s.note_url_change("t", "https://app.test/thread/2#c5", t0 + ms(2000)));
        assert_eq!(
            s.poll("t", t0 + ms(2700)),
            DebouncePoll::Fire("https://app.test/thread/2#c5".to_string())
        );
        assert_eq!(s.poll("t", t0 + ms(2800)), DebouncePoll::Idle);

        // Back to the recorded URL with only a fragment: nothing.
        assert!(!s.note_url_change("t", "https://app.test/thread/2#top", t0 + ms(2900)));

        // Rate cap: a new change right after an emit waits until 1.5 s after the emit too.
        assert!(s.note_url_change("t", "https://app.test/thread/3", t0 + ms(2750)));
        assert_eq!(s.poll("t", t0 + ms(4250)), DebouncePoll::Fire("https://app.test/thread/3".to_string()));
    }

    #[test]
    fn spa_tracker_rate_cap_and_load_ownership() {
        let t0 = Instant::now();
        let mut s = SpaNavTracker::with_stable(ms(1500));
        s.note_load_finished("t", "https://app.test/");
        assert!(s.note_url_change("t", "https://app.test/a", t0));
        assert_eq!(s.poll("t", t0 + ms(1500)), DebouncePoll::Fire("https://app.test/a".to_string()));

        // Bursts collapse to one visit, and consecutive emits are at least 1.5 s apart.
        let mut fast = SpaNavTracker::with_stable(ms(1500));
        fast.note_load_finished("t", "https://app.test/");
        assert!(fast.note_url_change("t", "https://app.test/a", t0));
        assert!(!fast.note_url_change("t", "https://app.test/b", t0 + ms(10)));
        assert_eq!(fast.poll("t", t0 + ms(1510)), DebouncePoll::Fire("https://app.test/b".to_string()));
        assert!(fast.note_url_change("t", "https://app.test/c", t0 + ms(1600)));
        assert_eq!(fast.poll("t", t0 + ms(3000)), DebouncePoll::Wait(ms(100)));
        assert_eq!(fast.poll("t", t0 + ms(3100)), DebouncePoll::Fire("https://app.test/c".to_string()));

        // A full load beginning drops the candidate; the finished load becomes the baseline.
        assert!(s.note_url_change("t", "https://other.test/x", t0 + ms(5000)));
        s.note_load_begin("t");
        assert!(!s.note_url_change("t", "https://other.test/y", t0 + ms(5100)), "ignored while loading");
        assert_eq!(s.poll("t", t0 + ms(9000)), DebouncePoll::Idle);
        s.note_load_finished("t", "https://other.test/y");
        assert!(!s.note_url_change("t", "https://other.test/y#frag", t0 + ms(9100)));

        // Non-http URLs never become candidates; unknown tabs are idle.
        assert!(!s.note_url_change("t", "about:blank", t0 + ms(9200)));
        assert_eq!(s.poll("nope", t0), DebouncePoll::Idle);

        // A removed tab stops its checker.
        assert!(s.note_url_change("t", "https://other.test/z", t0 + ms(9300)));
        s.remove_tab("t");
        assert_eq!(s.poll("t", t0 + ms(20000)), DebouncePoll::Idle);
    }

    #[test]
    fn title_debouncer_trailing_two_seconds() {
        let t0 = Instant::now();
        let mut d = TitleDebouncer::with_quiet(ms(2000));
        assert!(!d.note_title("t", "https://a.test/", "   ", t0), "blank titles ignored");
        assert!(!d.note_title("t", "about:blank", "x", t0), "non-http ignored");
        assert!(d.note_title("t", "https://a.test/", "Loading", t0));
        assert!(!d.note_title("t", "https://a.test/", "Inbox (3)", t0 + ms(500)));
        assert_eq!(d.poll("t", t0 + ms(2000)), DebouncePoll::Wait(ms(500)));
        assert_eq!(
            d.poll("t", t0 + ms(2500)),
            DebouncePoll::Fire(("https://a.test/".to_string(), "Inbox (3)".to_string()))
        );
        assert_eq!(d.latest_title_for("t", "https://a.test/#x"), Some("Inbox (3)".to_string()));
        assert_eq!(d.latest_title_for("t", "https://b.test/"), None);
        // Same value again is not re-sent; a new value waits for the 2 s spacing.
        assert!(d.note_title("t", "https://a.test/", "Inbox (3)", t0 + ms(5000)));
        assert_eq!(d.poll("t", t0 + ms(7000)), DebouncePoll::Idle);
        assert!(d.note_title("t", "https://a.test/", "Inbox (4)", t0 + ms(7100)));
        assert_eq!(
            d.poll("t", t0 + ms(9100)),
            DebouncePoll::Fire(("https://a.test/".to_string(), "Inbox (4)".to_string()))
        );
        d.remove_tab("t");
        assert_eq!(d.poll("t", t0 + ms(20000)), DebouncePoll::Idle);
    }

    #[test]
    fn base64_and_png_data_url() {
        assert_eq!(base64_encode(b""), "");
        assert_eq!(base64_encode(b"f"), "Zg==");
        assert_eq!(base64_encode(b"fo"), "Zm8=");
        assert_eq!(base64_encode(b"foo"), "Zm9v");
        assert_eq!(base64_encode(b"foobar"), "Zm9vYmFy");
        assert_eq!(base64_encode(&[0xff, 0xfe, 0xfd]), "//79");
        assert_eq!(png_data_url(b"GIF89a"), None);
        let png = [0x89, b'P', b'N', b'G', 0x0D, 0x0A, 0x1A, 0x0A, 0, 0];
        assert_eq!(png_data_url(&png).unwrap(), "data:image/png;base64,iVBORw0KGgoAAA==");
    }

    #[test]
    fn visit_payload_matches_contract_shape() {
        let ctx = TabHistoryContext {
            conversation_id: "conv-1".into(),
            origin: "chat".into(),
            ephemeral: false,
            kind: "site".into(),
            url: "https://example.test/".into(),
            title: "Example".into(),
        };
        let body = build_visit_payload(&ctx, "tab-1", "https://example.test/", "Example", "typed", 1.5, false, &[]);
        let obj = body.as_object().unwrap();
        let mut keys: Vec<&str> = obj.keys().map(|k| k.as_str()).collect();
        keys.sort();
        assert_eq!(
            keys,
            vec!["conversation_id", "ephemeral", "incognito", "origin", "tab_id", "title", "transition", "ts", "url"]
        );
        assert_eq!(obj["ts"], serde_json::json!(1.5));
        let with_redirect = build_visit_payload(
            &ctx,
            "tab-1",
            "https://example.test/",
            "Example",
            "link",
            2.0,
            false,
            &["http://example.test/".to_string()],
        );
        assert_eq!(with_redirect["redirect_from"], serde_json::json!(["http://example.test/"]));
    }
}
