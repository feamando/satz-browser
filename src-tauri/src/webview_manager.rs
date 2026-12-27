use crate::db::DbState;
use crate::notifications::{
    compute_permission_decision, normalize_notification_origin, IngestOutcome, NotificationHub,
    NotificationIngestInput, NotificationPermissionDecision, PendingPermissionRequest,
    TauriNotificationActivator, TauriNotificationSink,
};
use crate::SidecarState;
use serde::{Deserialize, Serialize};
use std::collections::{HashMap, HashSet};
use std::io::{Read, Write};
use std::net::TcpStream;
use std::sync::Mutex;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use tauri::{
    webview::{PageLoadEvent, WebviewBuilder},
    AppHandle, Emitter, LogicalPosition, LogicalSize, Manager, Rect, WebviewUrl,
};
use url::Url;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TabBoundsSpec {
    pub tab_id: String,
    pub url: String,
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
    #[serde(default)]
    pub toolbar_bottom: Option<f64>,
    #[serde(default)]
    pub viewport_h: Option<f64>,
}

pub fn default_browser_user_agent() -> &'static str {
    #[cfg(windows)]
    {
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0"
    }
    #[cfg(not(windows))]
    {
        // Google Docs Kix canvas downscales to 0.5x DPR under Safari 18.x-26.x UAs; Version/27.2+ renders at full Retina scale.
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/27.2 Safari/605.1.15"
    }
}

/// Computes the child webview `(x, y, w, h)` in `wry` parent-frame logical coordinates.
/// Guarantees `safe_y >= toolbar_bottom` in content coordinates and adds `titlebar_inset`
/// on macOS (where `wry`'s `parent_view` is `NSThemeFrame` including the window titlebar).
pub fn compute_child_webview_bounds(
    spec: &TabBoundsSpec,
    titlebar_inset: f64,
) -> (f64, f64, f64, f64) {
    let min_toolbar_bottom = spec.toolbar_bottom.unwrap_or(70.0).max(34.0);
    let safe_content_y = spec.y.max(min_toolbar_bottom);
    let dy = (safe_content_y - spec.y).max(0.0);
    let safe_h = (spec.h - dy).max(0.0);
    let safe_w = spec.w.max(0.0);
    let safe_x = spec.x.max(0.0);
    let adjusted_y = safe_content_y + titlebar_inset.max(0.0);
    (safe_x, adjusted_y, safe_w, safe_h)
}

/// Computes logical `(0, 0, w, h)` fullscreen child webview bounds covering the entire window client area.
pub fn compute_fullscreen_webview_bounds(
    inner_w_px: u32,
    inner_h_px: u32,
    scale_factor: f64,
) -> (f64, f64, f64, f64) {
    let safe_scale = if scale_factor.is_finite() && scale_factor > 0.1 {
        scale_factor
    } else {
        1.0
    };
    let logical_w = (inner_w_px as f64 / safe_scale).max(0.0);
    let logical_h = (inner_h_px as f64 / safe_scale).max(0.0);
    (0.0, 0.0, logical_w, logical_h)
}

/// Pure helper computing the macOS titlebar inset (in logical points) between
/// `NSWindow.contentView` top and `NSWindow.contentLayoutRect` top.
///
/// Under Tauri's default `TitleBarStyle::Visible` (`NSWindowStyleMaskFullSizeContentView`),
/// `contentView` spans the full window height behind `NSTitlebarContainerView`, so `win_h - cv_h`
/// is `0.0` while macOS WebKit shifts the root `"main"` `WKWebView` DOM viewport down by
/// `cv_top - layout_top` (`~28–38 pt` depending on macOS version). Child `WKWebView`s anchored
/// below the chrome bar receive `_topContentInset = 0.0`, so positioning them in `TaoView`
/// coordinates requires adding that exact unobscured top inset back.
pub fn compute_macos_titlebar_inset_from_rects(
    win_h: f64,
    cv_origin_y: f64,
    cv_h: f64,
    layout_origin_y: f64,
    layout_h: f64,
    full_size_content_view: bool,
    is_fullscreen: bool,
) -> Option<f64> {
    if is_fullscreen {
        return Some(0.0);
    }
    if !win_h.is_finite()
        || !cv_origin_y.is_finite()
        || !cv_h.is_finite()
        || !layout_origin_y.is_finite()
        || !layout_h.is_finite()
    {
        return None;
    }
    let cv_top = cv_origin_y + cv_h;
    let layout_top = layout_origin_y + layout_h;
    let layout_inset = cv_top - layout_top;
    if (1.0..=80.0).contains(&layout_inset) {
        return Some(layout_inset);
    }
    // Non-FullSizeContentView windows mount contentView below the titlebar, so both
    // the main WebView and child WebViews share the same unobstructed top edge (0.0 inset).
    if !full_size_content_view && (1.0..=80.0).contains(&(win_h - cv_h)) {
        return Some(0.0);
    }
    None
}

#[cfg(target_os = "macos")]
static LAST_MAC_TITLEBAR_INSET_BITS: std::sync::atomic::AtomicU64 =
    std::sync::atomic::AtomicU64::new(0);

fn window_titlebar_inset(window: &tauri::Window) -> f64 {
    #[cfg(target_os = "macos")]
    {
        use std::sync::atomic::Ordering;

        if window.is_fullscreen().unwrap_or(false) {
            return 0.0;
        }
        // Read NSWindow's live `contentView.frame` vs `contentLayoutRect` instead of
        // `win_frame - cv_frame` or `window.inner_size()`, because `TitleBarStyle::Visible`
        // enables `FullSizeContentView` (`win_frame == cv_frame`) while WebKit automatically
        // insets the root WebView by `cv_top - contentLayoutRect_top`.
        let read_live_nswindow_inset = |ns_win_addr: usize| -> Option<f64> {
            use objc2::runtime::AnyObject;
            use objc2_foundation::NSRect;
            if ns_win_addr == 0 {
                return None;
            }
            unsafe {
                const NS_WINDOW_STYLE_MASK_FULL_SCREEN: u64 = 1 << 14;
                const NS_WINDOW_STYLE_MASK_FULL_SIZE_CONTENT_VIEW: u64 = 1 << 15;
                let ns_win: &AnyObject = &*(ns_win_addr as *const AnyObject);
                let style_mask: u64 = objc2::msg_send![ns_win, styleMask];
                let is_fullscreen = (style_mask & NS_WINDOW_STYLE_MASK_FULL_SCREEN) != 0;
                let full_size = (style_mask & NS_WINDOW_STYLE_MASK_FULL_SIZE_CONTENT_VIEW) != 0;
                let win_frame: NSRect = objc2::msg_send![ns_win, frame];
                let content_layout: NSRect = objc2::msg_send![ns_win, contentLayoutRect];
                let cv: *mut AnyObject = objc2::msg_send![ns_win, contentView];
                if cv.is_null() {
                    return None;
                }
                let cv_frame: NSRect = objc2::msg_send![&*cv, frame];
                compute_macos_titlebar_inset_from_rects(
                    win_frame.size.height,
                    cv_frame.origin.y,
                    cv_frame.size.height,
                    content_layout.origin.y,
                    content_layout.size.height,
                    full_size,
                    is_fullscreen,
                )
            }
        };
        if let Ok(ns_win_ptr) = window.ns_window() {
            let ns_win_addr = ns_win_ptr as usize;
            let live = if objc2_foundation::MainThreadMarker::new().is_some() {
                read_live_nswindow_inset(ns_win_addr)
            } else {
                let (tx, rx) = std::sync::mpsc::channel();
                if window
                    .run_on_main_thread(move || {
                        let _ = tx.send(read_live_nswindow_inset(ns_win_addr));
                    })
                    .is_ok()
                {
                    rx.recv_timeout(Duration::from_millis(120)).ok().flatten()
                } else {
                    None
                }
            };
            if let Some(inset) = live {
                if inset >= 1.0 {
                    LAST_MAC_TITLEBAR_INSET_BITS.store(inset.to_bits(), Ordering::Relaxed);
                }
                return inset;
            }
        }
        let scale = window.scale_factor().unwrap_or(1.0).max(0.1);
        if let (Ok(outer), Ok(inner)) = (window.outer_size(), window.inner_size()) {
            if outer.height > inner.height {
                let diff = (outer.height - inner.height) as f64 / scale;
                if diff >= 1.0 && diff <= 80.0 {
                    return diff;
                }
            }
        }
        let cached_bits = LAST_MAC_TITLEBAR_INSET_BITS.load(Ordering::Relaxed);
        if cached_bits != 0 {
            let cached = f64::from_bits(cached_bits);
            if (1.0..=80.0).contains(&cached) {
                return cached;
            }
        }
        28.0
    }
    #[cfg(not(target_os = "macos"))]
    {
        let _ = window;
        0.0
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TabPageEventPayload {
    pub tab_id: String,
    pub event_type: String,
    pub url: Option<String>,
    pub title: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub has_password_field: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub favicon_url: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TabNewWindowPayload {
    pub source_tab_id: String,
    pub url: String,
    pub background: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct AudioStateChangedPayload {
    pub audible_tab_ids: Vec<String>,
    pub audible_conversation_ids: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TabFullscreenPayload {
    pub tab_id: String,
    pub fullscreen: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PasswordPendingEventPayload {
    pub tab_id: String,
    pub locked: bool,
    pub pending: serde_json::Value,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TabCaptureCacheEntry {
    pub tab_id: String,
    pub url: String,
    pub captured_at: u64,
    pub text_hash: u64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum MediaCaptureKind {
    Camera,
    Microphone,
    CameraMicrophone,
    ClipboardRead,
}

impl MediaCaptureKind {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::Camera => "camera",
            Self::Microphone => "microphone",
            Self::CameraMicrophone => "camera_microphone",
            Self::ClipboardRead => "clipboard_read",
        }
    }

    pub fn parse(raw: &str) -> Option<Self> {
        match raw.trim().to_ascii_lowercase().as_str() {
            "camera" => Some(Self::Camera),
            "microphone" => Some(Self::Microphone),
            "camera_microphone" => Some(Self::CameraMicrophone),
            "clipboard_read" => Some(Self::ClipboardRead),
            _ => None,
        }
    }

    pub fn can_combine_with(self, other: Self) -> bool {
        (self == Self::ClipboardRead) == (other == Self::ClipboardRead)
    }

    pub fn combine(self, other: Self) -> Self {
        if self == other {
            self
        } else if !self.can_combine_with(other) {
            other
        } else {
            Self::CameraMicrophone
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MediaPermissionOutcome {
    Grant,
    Deny,
    Prompt,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MediaPermissionRequestPayload {
    pub request_id: String,
    pub tab_id: String,
    pub origin: String,
    pub kind: String,
}

#[derive(Debug, Clone)]
pub struct PendingMediaPromptGroup {
    pub request_id: String,
    pub tab_id: String,
    pub origin: String,
    pub kind: MediaCaptureKind,
    pub waiting_request_ids: Vec<String>,
}

pub fn canonicalize_media_origin(scheme: &str, host: &str, port: i64) -> Option<String> {
    let s = scheme.trim().to_ascii_lowercase();
    if s != "http" && s != "https" {
        return None;
    }
    let h = host.trim().to_ascii_lowercase();
    if h.is_empty() {
        return None;
    }
    let formatted_host = if h.contains(':') && !h.starts_with('[') {
        format!("[{}]", h)
    } else {
        h
    };
    let port_suffix = match (s.as_str(), port) {
        ("https", p) if p > 0 && p != 443 && p <= 65535 => format!(":{}", p),
        ("http", p) if p > 0 && p != 80 && p <= 65535 => format!(":{}", p),
        _ => String::new(),
    };
    let raw = format!("{}://{}{}", s, formatted_host, port_suffix);
    let parsed = Url::parse(&raw).ok()?;
    if parsed.host_str().is_none() {
        return None;
    }
    Some(parsed.origin().ascii_serialization())
}

pub fn canonicalize_origin_from_url(raw_url: &str) -> Option<String> {
    let parsed = Url::parse(raw_url.trim()).ok()?;
    let s = parsed.scheme().to_ascii_lowercase();
    if s != "http" && s != "https" {
        return None;
    }
    parsed.host_str()?;
    Some(parsed.origin().ascii_serialization())
}

pub fn resolve_remembered_media_state(db: &DbState, origin: &str, kind: MediaCaptureKind) -> String {
    let cam = db.get_site_permission(origin, "camera").unwrap_or_else(|_| "ask".to_string());
    let mic = db.get_site_permission(origin, "microphone").unwrap_or_else(|_| "ask".to_string());
    let both = db
        .get_site_permission(origin, "camera_microphone")
        .unwrap_or_else(|_| "ask".to_string());

    match kind {
        MediaCaptureKind::Camera => {
            if cam == "block" || both == "block" {
                "block".to_string()
            } else if cam == "allow" || both == "allow" {
                "allow".to_string()
            } else {
                "ask".to_string()
            }
        }
        MediaCaptureKind::Microphone => {
            if mic == "block" || both == "block" {
                "block".to_string()
            } else if mic == "allow" || both == "allow" {
                "allow".to_string()
            } else {
                "ask".to_string()
            }
        }
        MediaCaptureKind::CameraMicrophone => {
            if both == "block" || cam == "block" || mic == "block" {
                "block".to_string()
            } else if both == "allow" || (cam == "allow" && mic == "allow") {
                "allow".to_string()
            } else {
                "ask".to_string()
            }
        }
        MediaCaptureKind::ClipboardRead => db
            .get_site_permission(origin, "clipboard_read")
            .unwrap_or_else(|_| "ask".to_string()),
    }
}

pub fn decide_media_permission(
    top_origin: Option<&str>,
    frame_origin: Option<&str>,
    requested_origin: Option<&str>,
    is_main_frame: bool,
    remembered_state: &str,
) -> MediaPermissionOutcome {
    let Some(top) = top_origin.and_then(canonicalize_origin_from_url) else {
        return MediaPermissionOutcome::Deny;
    };
    let Some(frame) = frame_origin.and_then(canonicalize_origin_from_url) else {
        return MediaPermissionOutcome::Deny;
    };
    let Some(req) = requested_origin.and_then(canonicalize_origin_from_url) else {
        return MediaPermissionOutcome::Deny;
    };
    if frame != top || req != top {
        return MediaPermissionOutcome::Deny;
    }
    let _ = is_main_frame;
    match remembered_state.trim().to_ascii_lowercase().as_str() {
        "allow" => MediaPermissionOutcome::Grant,
        "block" => MediaPermissionOutcome::Deny,
        _ => MediaPermissionOutcome::Prompt,
    }
}

pub fn decide_clipboard_read_permission(
    top_origin: Option<&str>,
    frame_origin: Option<&str>,
    requested_origin: Option<&str>,
    user_initiated: bool,
    remembered_state: &str,
) -> MediaPermissionOutcome {
    let base = decide_media_permission(
        top_origin,
        frame_origin,
        requested_origin,
        true,
        remembered_state,
    );
    match base {
        MediaPermissionOutcome::Grant | MediaPermissionOutcome::Prompt => {
            if user_initiated {
                base
            } else {
                MediaPermissionOutcome::Deny
            }
        }
        MediaPermissionOutcome::Deny => MediaPermissionOutcome::Deny,
    }
}

#[cfg(any(target_os = "macos", windows))]
fn enqueue_tab_permission_prompt_group(
    app: &AppHandle,
    tab_id: &str,
    origin: &str,
    kind: MediaCaptureKind,
    handler_id: String,
) -> bool {
    let Some(wv_state) = app.try_state::<WebviewManagerState>() else {
        return false;
    };
    let payload = {
        let mut prompts = wv_state.pending_media_prompts.lock().unwrap();
        let existing_key = prompts
            .iter()
            .find(|(_, g)| g.tab_id == tab_id && g.origin == origin && g.kind.can_combine_with(kind))
            .map(|(k, _)| k.clone());
        if let Some(k) = existing_key {
            let group = prompts.get_mut(&k).unwrap();
            group.kind = group.kind.combine(kind);
            group.waiting_request_ids.push(handler_id);
            MediaPermissionRequestPayload {
                request_id: group.request_id.clone(),
                tab_id: group.tab_id.clone(),
                origin: group.origin.clone(),
                kind: group.kind.as_str().to_string(),
            }
        } else {
            let group = PendingMediaPromptGroup {
                request_id: handler_id.clone(),
                tab_id: tab_id.to_string(),
                origin: origin.to_string(),
                kind,
                waiting_request_ids: vec![handler_id],
            };
            let pl = MediaPermissionRequestPayload {
                request_id: group.request_id.clone(),
                tab_id: group.tab_id.clone(),
                origin: group.origin.clone(),
                kind: group.kind.as_str().to_string(),
            };
            prompts.insert(group.request_id.clone(), group);
            pl
        }
    };
    let _ = app.emit("tab-media-permission-request", payload);
    true
}

pub const MAX_TAB_FRAMES: usize = 64;
pub const MAX_GLOBAL_LIVE_FRAMES: usize = 256;
pub const USER_GESTURE_WINDOW_MS: u64 = 1500;

pub fn can_insert_tab_scoped_entry(
    current_for_tab: usize,
    total_entries: usize,
    already_exists: bool,
    max_per_tab: usize,
    max_global: usize,
) -> bool {
    if already_exists {
        return true;
    }
    current_for_tab < max_per_tab && total_entries < max_global
}

#[derive(Debug, Clone)]
pub struct DwellFlushPayload {
    pub tab_id: String,
    pub url: String,
    pub dwell_seconds: f64,
}

#[derive(Debug, Default)]
pub struct DwellTrackerState {
    pub active_tab_id: Option<String>,
    pub active_url: String,
    pub accumulated_secs: f64,
    pub posted_secs: f64,
}

impl DwellTrackerState {
    /// Advances focused-visible dwell timer and emits a delta payload when threshold (>=15s) or switch/blur occurs.
    pub fn step(
        &mut self,
        tab_id: Option<&str>,
        url: Option<&str>,
        focused_and_visible: bool,
        elapsed_secs: f64,
    ) -> Option<DwellFlushPayload> {
        let cur_tid = tab_id.map(|s| s.trim()).filter(|s| !s.is_empty());
        let cur_url = url.map(|s| s.trim()).unwrap_or("");
        let is_http = cur_url.starts_with("http://") || cur_url.starts_with("https://");
        let same_target = cur_tid.is_some()
            && is_http
            && self.active_tab_id.as_deref() == cur_tid
            && self.active_url == cur_url;

        if !same_target {
            let mut flush: Option<DwellFlushPayload> = None;
            if let Some(prev_tid) = self.active_tab_id.take() {
                let unposted = self.accumulated_secs - self.posted_secs;
                if self.accumulated_secs >= 15.0 && unposted >= 1.0 {
                    flush = Some(DwellFlushPayload {
                        tab_id: prev_tid,
                        url: self.active_url.clone(),
                        dwell_seconds: unposted,
                    });
                }
            }
            self.active_url.clear();
            self.accumulated_secs = 0.0;
            self.posted_secs = 0.0;
            if let Some(tid) = cur_tid {
                if is_http && focused_and_visible {
                    self.active_tab_id = Some(tid.to_string());
                    self.active_url = cur_url.to_string();
                }
            }
            return flush;
        }

        if focused_and_visible && elapsed_secs > 0.0 && elapsed_secs.is_finite() {
            self.accumulated_secs += elapsed_secs.min(60.0);
            let unposted = self.accumulated_secs - self.posted_secs;
            let hit_initial = self.posted_secs < 15.0 && self.accumulated_secs >= 15.0;
            let hit_periodic = self.posted_secs >= 15.0 && unposted >= 30.0;
            if (hit_initial || hit_periodic) && unposted >= 1.0 {
                self.posted_secs = self.accumulated_secs;
                return Some(DwellFlushPayload {
                    tab_id: cur_tid.unwrap().to_string(),
                    url: cur_url.to_string(),
                    dwell_seconds: unposted,
                });
            }
        } else if !focused_and_visible {
            let unposted = self.accumulated_secs - self.posted_secs;
            if self.accumulated_secs >= 15.0 && unposted >= 1.0 {
                if let Some(tid) = self.active_tab_id.clone() {
                    self.posted_secs = self.accumulated_secs;
                    return Some(DwellFlushPayload {
                        tab_id: tid,
                        url: cur_url.to_string(),
                        dwell_seconds: unposted,
                    });
                }
            }
        }
        None
    }
}

pub struct WebviewManagerState {
    pub max_live_tabs: usize,
    pub tab_urls: Mutex<HashMap<String, String>>,
    pub last_shown: Mutex<HashMap<String, Instant>>,
    pub visible_tabs: Mutex<HashSet<String>>,
    pub capture_cache: Mutex<HashMap<String, TabCaptureCacheEntry>>,
    pub navigator_tabs: Mutex<HashMap<String, String>>,
    pub last_captures: Mutex<HashMap<String, serde_json::Value>>,
    pub recent_bg_open_ms: Mutex<HashMap<String, Instant>>,
    pub recent_user_gestures: Mutex<HashMap<String, Instant>>,
    pub recent_new_window: Mutex<HashMap<String, (String, Instant)>>,
    pub fullscreen_tab: Mutex<Option<(String, bool)>>,
    pub tab_conversations: Mutex<HashMap<String, String>>,
    pub audible_tabs: Mutex<HashMap<String, String>>,
    pub closing_tabs: Mutex<HashSet<String>>,
    pub pending_media_prompts: Mutex<HashMap<String, PendingMediaPromptGroup>>,
    pub cred_rate_limiter: Mutex<HashMap<String, Vec<Instant>>>,
    pub recent_username_hints: Mutex<HashMap<(String, String), (String, Instant)>>,
    pub dwell_tracker: Mutex<DwellTrackerState>,
    #[cfg(target_os = "macos")]
    pub audible_frames: Mutex<HashMap<String, HashSet<String>>>,
}

impl Default for WebviewManagerState {
    fn default() -> Self {
        Self {
            max_live_tabs: 8,
            tab_urls: Mutex::new(HashMap::new()),
            last_shown: Mutex::new(HashMap::new()),
            visible_tabs: Mutex::new(HashSet::new()),
            capture_cache: Mutex::new(HashMap::new()),
            navigator_tabs: Mutex::new(HashMap::new()),
            last_captures: Mutex::new(HashMap::new()),
            recent_bg_open_ms: Mutex::new(HashMap::new()),
            recent_user_gestures: Mutex::new(HashMap::new()),
            recent_new_window: Mutex::new(HashMap::new()),
            fullscreen_tab: Mutex::new(None),
            tab_conversations: Mutex::new(HashMap::new()),
            audible_tabs: Mutex::new(HashMap::new()),
            closing_tabs: Mutex::new(HashSet::new()),
            pending_media_prompts: Mutex::new(HashMap::new()),
            cred_rate_limiter: Mutex::new(HashMap::new()),
            recent_username_hints: Mutex::new(HashMap::new()),
            dwell_tracker: Mutex::new(DwellTrackerState::default()),
            #[cfg(target_os = "macos")]
            audible_frames: Mutex::new(HashMap::new()),
        }
    }
}

impl WebviewManagerState {
    pub fn allow_cred_capture_event(&self, tab_id: &str) -> bool {
        let now = Instant::now();
        let window = Duration::from_secs(10);
        let mut guard = self.cred_rate_limiter.lock().unwrap();
        let list = guard.entry(tab_id.to_string()).or_default();
        list.retain(|ts| now.duration_since(*ts) <= window);
        if list.len() >= 5 {
            return false;
        }
        list.push(now);
        true
    }

    pub fn record_username_hint(&self, tab_id: &str, host: &str, username: &str) {
        let clean_u = username.trim();
        if clean_u.is_empty() || host.trim().is_empty() {
            return;
        }
        let mut guard = self.recent_username_hints.lock().unwrap();
        guard.insert(
            (tab_id.to_string(), host.trim().to_ascii_lowercase()),
            (clean_u.to_string(), Instant::now()),
        );
    }

    pub fn take_username_hint(&self, tab_id: &str, host: &str) -> Option<String> {
        let now = Instant::now();
        let mut guard = self.recent_username_hints.lock().unwrap();
        guard.retain(|_, (_, ts)| now.duration_since(*ts) <= Duration::from_secs(120));
        guard
            .remove(&(tab_id.to_string(), host.trim().to_ascii_lowercase()))
            .map(|(u, _)| u)
    }
    pub fn record_user_gesture(&self, tab_id: &str) {
        self.recent_user_gestures
            .lock()
            .unwrap()
            .insert(tab_id.to_string(), Instant::now());
    }

    pub fn has_recent_user_gesture(&self, tab_id: &str) -> bool {
        let now = Instant::now();
        let mut guard = self.recent_user_gestures.lock().unwrap();
        if let Some(ts) = guard.get(tab_id).copied() {
            if now.duration_since(ts) <= Duration::from_millis(USER_GESTURE_WINDOW_MS) {
                return true;
            }
            guard.remove(tab_id);
        }
        false
    }

    pub fn consume_recent_user_gesture(&self, tab_id: &str) -> bool {
        let now = Instant::now();
        if let Some(ts) = self.recent_user_gestures.lock().unwrap().remove(tab_id) {
            return now.duration_since(ts) <= Duration::from_millis(USER_GESTURE_WINDOW_MS);
        }
        false
    }

    pub fn record_bg_open_gesture(&self, tab_id: &str) {
        let now = Instant::now();
        self.recent_bg_open_ms
            .lock()
            .unwrap()
            .insert(tab_id.to_string(), now);
        self.recent_user_gestures
            .lock()
            .unwrap()
            .insert(tab_id.to_string(), now);
    }

    pub fn consume_bg_open_if_recent(&self, tab_id: &str, url: &str) -> bool {
        let now = Instant::now();
        self.recent_new_window
            .lock()
            .unwrap()
            .insert(tab_id.to_string(), (url.to_string(), now));
        let mut bg_map = self.recent_bg_open_ms.lock().unwrap();
        if let Some(ts) = bg_map.remove(tab_id) {
            return now.duration_since(ts) <= Duration::from_millis(800);
        }
        false
    }

    pub fn should_emit_aux_fallback(&self, tab_id: &str, url: &str) -> bool {
        let now = Instant::now();
        let mut nw_map = self.recent_new_window.lock().unwrap();
        if let Some((_, ts)) = nw_map.get(tab_id) {
            if now.duration_since(*ts) <= Duration::from_millis(600) {
                return false;
            }
        }
        nw_map.insert(tab_id.to_string(), (url.to_string(), now));
        true
    }

    /// Records element fullscreen for `tab_id`, preserving any pre-existing OS window fullscreen state.
    pub fn begin_tab_fullscreen(&self, tab_id: &str, window_was_fullscreen: bool) {
        let mut guard = self.fullscreen_tab.lock().unwrap();
        let prev_fs = match guard.as_ref() {
            Some((_, existing_prev_fs)) => *existing_prev_fs,
            None => window_was_fullscreen,
        };
        *guard = Some((tab_id.to_string(), prev_fs));
    }

    /// Clears fullscreen only if owned by `tab_id`, returning whether the OS window was already fullscreen.
    pub fn end_tab_fullscreen(&self, tab_id: &str) -> Option<bool> {
        let mut guard = self.fullscreen_tab.lock().unwrap();
        match guard.as_ref() {
            Some((tid, prev_fs)) if tid == tab_id => {
                let restored = *prev_fs;
                *guard = None;
                Some(restored)
            }
            _ => None,
        }
    }

    pub fn active_fullscreen_tab(&self) -> Option<(String, bool)> {
        self.fullscreen_tab.lock().unwrap().clone()
    }

    pub fn has_visible_audible_tab(&self) -> bool {
        let vis = self.visible_tabs.lock().unwrap();
        let aud = self.audible_tabs.lock().unwrap();
        aud.keys().any(|tid| vis.contains(tid))
    }

    pub fn has_visible_fullscreen_tab(&self) -> bool {
        let vis = self.visible_tabs.lock().unwrap();
        if let Some((tid, _)) = self.fullscreen_tab.lock().unwrap().as_ref() {
            vis.contains(tid)
        } else {
            false
        }
    }

    pub fn audio_snapshot(&self) -> AudioStateChangedPayload {
        let guard = self.audible_tabs.lock().unwrap();
        let mut audible_tab_ids: Vec<String> = guard.keys().cloned().collect();
        audible_tab_ids.sort();
        let mut conv_set: HashSet<String> = guard.values().cloned().collect();
        let mut audible_conversation_ids: Vec<String> = conv_set.drain().collect();
        audible_conversation_ids.sort();
        AudioStateChangedPayload {
            audible_tab_ids,
            audible_conversation_ids,
        }
    }

    /// Updates active audio state for `tab_id` and returns `Some(snapshot)` only on change.
    pub fn update_audible_tab(
        &self,
        tab_id: &str,
        conversation_id: Option<&str>,
        playing: bool,
    ) -> Option<AudioStateChangedPayload> {
        let mut guard = self.audible_tabs.lock().unwrap();
        let changed = if playing {
            let Some(cid) = conversation_id.filter(|c| !c.trim().is_empty()) else {
                return None;
            };
            guard.insert(tab_id.to_string(), cid.to_string()).as_deref() != Some(cid)
        } else {
            guard.remove(tab_id).is_some()
        };
        if !changed {
            return None;
        }
        let mut audible_tab_ids: Vec<String> = guard.keys().cloned().collect();
        audible_tab_ids.sort();
        let mut conv_set: HashSet<String> = guard.values().cloned().collect();
        let mut audible_conversation_ids: Vec<String> = conv_set.drain().collect();
        audible_conversation_ids.sort();
        Some(AudioStateChangedPayload {
            audible_tab_ids,
            audible_conversation_ids,
        })
    }

    #[cfg(target_os = "macos")]
    pub fn update_macos_audio_frame(&self, tab_id: &str, frame_id: &str, playing: bool) -> bool {
        let clean_fid = frame_id.trim();
        if clean_fid.is_empty() || clean_fid.len() > 128 {
            return false;
        }
        let mut guard = self.audible_frames.lock().unwrap();
        if playing {
            let frames = guard.entry(tab_id.to_string()).or_default();
            if can_insert_tab_scoped_entry(
                frames.len(),
                frames.len(),
                frames.contains(clean_fid),
                MAX_TAB_FRAMES,
                MAX_TAB_FRAMES,
            ) {
                frames.insert(clean_fid.to_string());
            }
            !frames.is_empty()
        } else {
            if let Some(frames) = guard.get_mut(tab_id) {
                frames.remove(clean_fid);
                if frames.is_empty() {
                    guard.remove(tab_id);
                    return false;
                }
                return true;
            }
            false
        }
    }

    #[cfg(target_os = "macos")]
    pub fn clear_macos_audio_frames(&self, tab_id: &str) {
        self.audible_frames.lock().unwrap().remove(tab_id);
    }

    pub fn mark_tab_closing(&self, tab_id: &str) {
        self.closing_tabs.lock().unwrap().insert(tab_id.to_string());
    }

    pub fn clear_tab_closing(&self, tab_id: &str) {
        self.closing_tabs.lock().unwrap().remove(tab_id);
    }

    pub fn is_tab_closing(&self, tab_id: &str) -> bool {
        self.closing_tabs.lock().unwrap().contains(tab_id)
    }
}

fn resolve_tab_conversation_id(app: &AppHandle, state: &WebviewManagerState, tab_id: &str) -> Option<String> {
    if let Some(cid) = state.tab_conversations.lock().unwrap().get(tab_id).cloned() {
        return Some(cid);
    }
    let cid = app
        .try_state::<DbState>()
        .and_then(|db| db.get_tab_conversation_id(tab_id).ok().flatten())?;
    state
        .tab_conversations
        .lock()
        .unwrap()
        .insert(tab_id.to_string(), cid.clone());
    Some(cid)
}

pub fn set_tab_audio_state(app: &AppHandle, tab_id: &str, playing: bool) {
    let Some(wv_state) = app.try_state::<WebviewManagerState>() else {
        return;
    };
    let conv_id = if playing {
        resolve_tab_conversation_id(app, &wv_state, tab_id)
    } else {
        None
    };
    if let Some(snapshot) = wv_state.update_audible_tab(tab_id, conv_id.as_deref(), playing) {
        let _ = app.emit("tab-audio-changed", snapshot);
    }
}

pub fn get_audio_state_snapshot(state: &WebviewManagerState) -> AudioStateChangedPayload {
    state.audio_snapshot()
}

pub fn should_recapture_tab(
    tab_id: &str,
    tab_url: &str,
    visible_tabs: &HashSet<String>,
    cache: &HashMap<String, TabCaptureCacheEntry>,
) -> bool {
    if visible_tabs.contains(tab_id) {
        return true;
    }
    match cache.get(tab_id) {
        Some(entry) => entry.url != tab_url,
        None => true,
    }
}

pub fn wait_for_receivers_with_shared_deadline(
    receivers: Vec<std::sync::mpsc::Receiver<()>>,
    total_budget: Duration,
) -> usize {
    let deadline = Instant::now() + total_budget;
    let mut completed = 0;
    for rx in receivers {
        let rem = deadline.saturating_duration_since(Instant::now());
        if rem.is_zero() {
            break;
        }
        if rx.recv_timeout(rem).is_ok() {
            completed += 1;
        }
    }
    completed
}

pub fn is_likely_url_token(raw: &str) -> bool {
    let t = raw.trim();
    if t.is_empty() || t.contains(' ') || t.starts_with('?') {
        return false;
    }
    if t.starts_with("http://")
        || t.starts_with("https://")
        || t.starts_with("about:")
        || t.starts_with("satzmail://")
    {
        return true;
    }
    let lower = t.to_ascii_lowercase();
    if lower == "localhost"
        || lower.starts_with("localhost:")
        || lower.starts_with("localhost/")
        || lower == "127.0.0.1"
        || lower.starts_with("127.0.0.1:")
        || lower.starts_with("127.0.0.1/")
    {
        return true;
    }
    t.contains('.') && !t.starts_with('.') && !t.ends_with('.')
}

pub fn normalize_url(raw: &str) -> Result<Url, String> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return Url::parse("about:blank").map_err(|e| e.to_string());
    }
    if trimmed.starts_with("http://")
        || trimmed.starts_with("https://")
        || trimmed.starts_with("about:")
        || trimmed.starts_with("satzmail://")
    {
        Url::parse(trimmed).map_err(|e| e.to_string())
    } else if {
        let lower = trimmed.to_ascii_lowercase();
        lower == "localhost"
            || lower.starts_with("localhost:")
            || lower.starts_with("localhost/")
            || lower == "127.0.0.1"
            || lower.starts_with("127.0.0.1:")
            || lower.starts_with("127.0.0.1/")
    } {
        Url::parse(&format!("http://{}", trimmed)).map_err(|e| e.to_string())
    } else if is_likely_url_token(trimmed) {
        Url::parse(&format!("https://{}", trimmed)).map_err(|e| e.to_string())
    } else {
        let encoded = trimmed.replace(' ', "+");
        Url::parse(&format!("https://duckduckgo.com/?q={}", encoded)).map_err(|e| e.to_string())
    }
}

pub fn is_blocked_bridge_ip(ip: &std::net::IpAddr) -> bool {
    match ip {
        std::net::IpAddr::V4(v4) => {
            let oct = v4.octets();
            let is_cgnat = oct[0] == 100 && (64..=127).contains(&oct[1]);
            let is_benchmark = oct[0] == 198 && (oct[1] == 18 || oct[1] == 19);
            let is_doc = (oct[0] == 192 && oct[1] == 0 && oct[2] == 2)
                || (oct[0] == 198 && oct[1] == 51 && oct[2] == 100)
                || (oct[0] == 203 && oct[1] == 0 && oct[2] == 113);
            let is_ietf_reserved = oct[0] == 192 && oct[1] == 0 && oct[2] == 0;
            v4.is_private()
                || v4.is_loopback()
                || v4.is_link_local()
                || v4.is_multicast()
                || v4.is_broadcast()
                || v4.is_unspecified()
                || oct[0] == 0
                || oct[0] >= 240
                || is_cgnat
                || is_benchmark
                || is_doc
                || is_ietf_reserved
        }
        std::net::IpAddr::V6(v6) => {
            if let Some(mapped) = v6.to_ipv4_mapped() {
                return is_blocked_bridge_ip(&std::net::IpAddr::V4(mapped));
            }
            let seg = v6.segments();
            let is_ula = (seg[0] & 0xfe00) == 0xfc00;
            let is_link_local = (seg[0] & 0xffc0) == 0xfe80;
            let is_site_local = (seg[0] & 0xffc0) == 0xfec0;
            let is_doc = seg[0] == 0x2001 && seg[1] == 0x0db8;
            v6.is_loopback()
                || v6.is_unspecified()
                || v6.is_multicast()
                || is_ula
                || is_link_local
                || is_site_local
                || is_doc
        }
    }
}

pub fn is_blocked_bridge_host(host: &str) -> bool {
    let h = host
        .trim()
        .trim_end_matches('.')
        .trim_start_matches('[')
        .trim_end_matches(']')
        .to_ascii_lowercase();
    if h.is_empty()
        || h.chars().any(|c| c.is_whitespace() || c == '@' || c == '/' || c == '\\')
        || matches!(
            h.as_str(),
            "localhost"
                | "localhost.localdomain"
                | "metadata"
                | "metadata.google.internal"
                | "instance-data"
                | "0.0.0.0"
                | "127.0.0.1"
                | "::1"
        )
    {
        return true;
    }
    const BLOCKED_SUFFIXES: &[&str] = &[
        ".localhost",
        ".local",
        ".internal",
        ".lan",
        ".home.arpa",
        ".arpa",
        ".nip.io",
        ".sslip.io",
        ".xip.io",
        ".localtest.me",
        ".lvh.me",
        ".vcap.me",
    ];
    if BLOCKED_SUFFIXES.iter().any(|suf| h.ends_with(suf)) {
        return true;
    }
    if let Ok(ip) = h.parse::<std::net::IpAddr>() {
        return is_blocked_bridge_ip(&ip);
    }
    if let Ok(raw_int) = h.parse::<u32>() {
        return is_blocked_bridge_ip(&std::net::IpAddr::V4(std::net::Ipv4Addr::from(raw_int)));
    }
    !h.contains('.')
}

pub fn validate_bridge_public_http_url_with_ips(raw_url: &str, resolve_ips: bool) -> Result<String, String> {
    use std::net::ToSocketAddrs;

    let trimmed = raw_url.trim();
    let parsed = Url::parse(trimmed).map_err(|_| "Invalid target URL.".to_string())?;
    let scheme = parsed.scheme().to_ascii_lowercase();
    if scheme != "http" && scheme != "https" {
        return Err("Only http:// and https:// URLs are allowed.".to_string());
    }
    if !parsed.username().is_empty() || parsed.password().is_some() {
        return Err("Embedded credentials in URL are not allowed.".to_string());
    }
    let host_owned = match parsed.host() {
        Some(url::Host::Ipv4(v4)) => {
            if is_blocked_bridge_ip(&std::net::IpAddr::V4(v4)) {
                return Err(format!("Blocked non-public IP: {}", v4));
            }
            v4.to_string()
        }
        Some(url::Host::Ipv6(v6)) => {
            if is_blocked_bridge_ip(&std::net::IpAddr::V6(v6)) {
                return Err(format!("Blocked non-public IP: {}", v6));
            }
            v6.to_string()
        }
        Some(url::Host::Domain(dom)) => {
            if is_blocked_bridge_host(dom) {
                return Err(format!("Blocked target host: {}", dom));
            }
            dom.to_string()
        }
        None => return Err("Missing host in URL.".to_string()),
    };
    if resolve_ips {
        let port = parsed.port_or_known_default().unwrap_or(80);
        let addrs: Vec<_> = (host_owned.as_str(), port)
            .to_socket_addrs()
            .map_err(|e| format!("Could not resolve target host: {}", e))?
            .collect();
        if addrs.is_empty() {
            return Err("Target host resolved to no addresses.".to_string());
        }
        for sa in &addrs {
            if is_blocked_bridge_ip(&sa.ip()) {
                return Err(format!("Target host resolved to blocked IP: {}", sa.ip()));
            }
        }
    }
    Ok(parsed.to_string())
}

pub fn validate_bridge_public_http_url(raw_url: &str) -> Result<String, String> {
    validate_bridge_public_http_url_with_ips(raw_url, true)
}

pub fn tab_webview_label(tab_id: &str) -> String {
    format!("tab-{}", tab_id)
}

fn hide_other_tab_webviews(window: &tauri::Window, active_tab_id: &str) {
    for wv in window.webviews() {
        if let Some(tid) = wv.label().strip_prefix("tab-") {
            if tid != active_tab_id {
                let _ = wv.hide();
            }
        }
    }
}

fn apply_fullscreen_bounds_to_webview(window: &tauri::Window, wv: &tauri::Webview) {
    if let Ok(inner) = window.inner_size() {
        let scale = window.scale_factor().unwrap_or(1.0);
        let (fx, fy, fw, fh) = compute_fullscreen_webview_bounds(inner.width, inner.height, scale);
        if fw >= 10.0 && fh >= 10.0 {
            let _ = wv.set_bounds(Rect {
                position: LogicalPosition::new(fx, fy).into(),
                size: LogicalSize::new(fw, fh).into(),
            });
        }
    }
}

fn restore_window_fullscreen_and_emit(
    app: &AppHandle,
    window: &tauri::Window,
    tab_id: &str,
    prev_window_fullscreen: bool,
) {
    if !prev_window_fullscreen && window.is_fullscreen().unwrap_or(false) {
        let _ = window.set_fullscreen(false);
    }
    let _ = app.emit(
        "tab-fullscreen-changed",
        TabFullscreenPayload {
            tab_id: tab_id.to_string(),
            fullscreen: false,
        },
    );
}

/// Enters or exits native window-level fullscreen when an HTML5 element inside `tab_id` toggles fullscreen.
pub fn set_tab_element_fullscreen_impl(
    app: &AppHandle,
    state: &WebviewManagerState,
    tab_id: &str,
    active: bool,
) {
    let Some(window) = app.get_window("main") else {
        return;
    };
    if active {
        let was_window_fullscreen = window.is_fullscreen().unwrap_or(false);
        state.begin_tab_fullscreen(tab_id, was_window_fullscreen);
        hide_other_tab_webviews(&window, tab_id);
        if !was_window_fullscreen {
            let _ = window.set_fullscreen(true);
        }
        if let Some(fs_wv) = app.get_webview(&tab_webview_label(tab_id)) {
            apply_fullscreen_bounds_to_webview(&window, &fs_wv);
            let _ = fs_wv.show();
            let _ = fs_wv.set_focus();
        }
        let _ = app.emit(
            "tab-fullscreen-changed",
            TabFullscreenPayload {
                tab_id: tab_id.to_string(),
                fullscreen: true,
            },
        );
    } else if let Some(prev_fs) = state.end_tab_fullscreen(tab_id) {
        restore_window_fullscreen_and_emit(app, &window, tab_id, prev_fs);
    }
}

/// Re-applies full-window bounds when the main window finishes resizing during tab element fullscreen.
pub fn resync_fullscreen_webview_bounds(app: &AppHandle) {
    let Some(state) = app.try_state::<WebviewManagerState>() else {
        return;
    };
    let Some((fs_tid, _)) = state.active_fullscreen_tab() else {
        return;
    };
    let (Some(window), Some(fs_wv)) = (
        app.get_window("main"),
        app.get_webview(&tab_webview_label(&fs_tid)),
    ) else {
        return;
    };
    hide_other_tab_webviews(&window, &fs_tid);
    apply_fullscreen_bounds_to_webview(&window, &fs_wv);
    let _ = fs_wv.show();
}

const TAB_MEDIA_TEARDOWN_JS: &str = r#"(() => {
  try { if (typeof window.__satzStopMedia === 'function') window.__satzStopMedia(); } catch (_) {}
  try {
    if (document.pictureInPictureElement && typeof document.exitPictureInPicture === 'function') {
      document.exitPictureInPicture().catch(() => {});
    }
  } catch (_) {}
  try {
    const stopEl = (el) => {
      try { el.muted = true; el.volume = 0; el.autoplay = false; } catch (_) {}
      try { el.pause(); } catch (_) {}
      try {
        if (el.srcObject && typeof el.srcObject.getTracks === 'function') {
          for (const tr of el.srcObject.getTracks()) { try { tr.stop(); } catch (_) {} }
        }
        el.srcObject = null;
      } catch (_) {}
      try { el.removeAttribute('src'); el.src = ''; el.load(); } catch (_) {}
    };
    document.querySelectorAll('audio, video').forEach(stopEl);
    document.querySelectorAll('iframe').forEach((f) => {
      try {
        if (f.contentWindow) f.contentWindow.postMessage('{"event":"command","func":"pauseVideo","args":""}', '*');
        if (f.contentDocument) f.contentDocument.querySelectorAll('audio, video').forEach(stopEl);
      } catch (_) {}
      try { f.src = 'about:blank'; } catch (_) {}
    });
  } catch (_) {}
})();"#;

pub fn should_skip_webview_load_event(url: &str, is_closing: bool) -> bool {
    is_closing || url.trim().eq_ignore_ascii_case("about:blank")
}

/// Halts all HTML5/WebRTC/PiP/WebAudio playback and unloads the remote document on native
/// WebView backends before `close()` drops it (essential on macOS where `wry` retains `WKWebView`).
fn teardown_tab_webview_native(wv: &tauri::Webview) {
    let _ = wv.eval(TAB_MEDIA_TEARDOWN_JS);
    #[cfg(target_os = "macos")]
    let observer_tab_id = wv.label().strip_prefix("tab-").map(|s| s.to_string());
    let _ = wv.with_webview(move |platform_wv| unsafe {
        #[cfg(target_os = "macos")]
        {
            use objc2_foundation::{NSObjectProtocol, NSString};
            use objc2_web_kit::WKWebView;

            let wk_ptr = platform_wv.inner() as *const WKWebView;
            if wk_ptr.is_null() {
                return;
            }
            let wk: &WKWebView = &*wk_ptr;
            if let Some(tid) = observer_tab_id.as_deref() {
                detach_macos_url_observer(tid, wk);
            }
            wk.stopLoading();
            if wk.respondsToSelector(objc2::sel!(closeAllMediaPresentationsWithCompletionHandler:)) {
                wk.closeAllMediaPresentationsWithCompletionHandler(None);
            } else if wk.respondsToSelector(objc2::sel!(closeAllMediaPresentations)) {
                #[allow(deprecated)]
                wk.closeAllMediaPresentations();
            }
            if wk.respondsToSelector(objc2::sel!(setAllMediaPlaybackSuspended:completionHandler:)) {
                wk.setAllMediaPlaybackSuspended_completionHandler(true, None);
            } else if wk.respondsToSelector(objc2::sel!(pauseAllMediaPlaybackWithCompletionHandler:)) {
                wk.pauseAllMediaPlaybackWithCompletionHandler(None);
            }
            let ucc = wk.configuration().userContentController();
            ucc.removeScriptMessageHandlerForName(&NSString::from_str("satzAudio"));
            ucc.removeScriptMessageHandlerForName(&NSString::from_str("satzBg"));
            ucc.removeScriptMessageHandlerForName(&NSString::from_str("satzNotify"));
            if let Some(mtm) = objc2_foundation::MainThreadMarker::new() {
                let bg_world = objc2_web_kit::WKContentWorld::worldWithName(
                    &NSString::from_str("satz-bg"),
                    mtm,
                );
                let cred_world = objc2_web_kit::WKContentWorld::worldWithName(
                    &NSString::from_str("satz-cred"),
                    mtm,
                );
                ucc.removeScriptMessageHandlerForName_contentWorld(
                    &NSString::from_str("satzBg"),
                    &bg_world,
                );
                ucc.removeScriptMessageHandlerForName_contentWorld(
                    &NSString::from_str("satzCred"),
                    &cred_world,
                );
            }
            wk.loadHTMLString_baseURL(&NSString::from_str(""), None);
        }
        #[cfg(windows)]
        {
            use webview2_com::ExecuteScriptCompletedHandler;
            use webview2_com::Microsoft::Web::WebView2::Win32::{ICoreWebView2, ICoreWebView2_8};
            use windows::core::{Interface, PCWSTR};

            let controller = platform_wv.controller();
            if let Ok(core_wv) = controller.CoreWebView2() {
                let core_wv: ICoreWebView2 = core_wv;
                let mut js: Vec<u16> = TAB_MEDIA_TEARDOWN_JS.encode_utf16().collect();
                js.push(0);
                let noop_cb = ExecuteScriptCompletedHandler::create(Box::new(|_, _| Ok(())));
                let _ = core_wv.ExecuteScript(PCWSTR(js.as_ptr()), &noop_cb);
                let _ = core_wv.Stop();
                if let Ok(core_wv8) = core_wv.cast::<ICoreWebView2_8>() {
                    let _ = core_wv8.SetIsMuted(true);
                }
                let empty_html: [u16; 1] = [0];
                let _ = core_wv.NavigateToString(PCWSTR(empty_html.as_ptr()));
            }
        }
        #[cfg(not(any(target_os = "macos", windows)))]
        {
            let _ = platform_wv;
        }
    });
}

fn cleanup_tab_webview_runtime(
    app: &AppHandle,
    state: &WebviewManagerState,
    tab_id: &str,
    remove_visible: bool,
) {
    state.mark_tab_closing(tab_id);
    if let Some(prev_fs) = state.end_tab_fullscreen(tab_id) {
        if let Some(window) = app.get_window("main") {
            restore_window_fullscreen_and_emit(app, &window, tab_id, prev_fs);
        }
    }
    let label = tab_webview_label(tab_id);
    if let Some(wv) = app.get_webview(&label) {
        teardown_tab_webview_native(&wv);
        let _ = wv.close();
    }
    #[cfg(target_os = "macos")]
    state.clear_macos_audio_frames(tab_id);
    if let Some(snapshot) = state.update_audible_tab(tab_id, None, false) {
        let _ = app.emit("tab-audio-changed", snapshot);
    }
    if let Some(hub) = app.try_state::<crate::notifications::NotificationHub>() {
        hub.drop_tab_handles(tab_id);
    }
    drop_native_tab_notification_handles(app, tab_id);
    state.tab_conversations.lock().unwrap().remove(tab_id);
    state.tab_urls.lock().unwrap().remove(tab_id);
    state.last_shown.lock().unwrap().remove(tab_id);
    if remove_visible {
        if let Some(hs) = app.try_state::<crate::history::HistoryState>() {
            hs.forget_tab(tab_id);
        }
        let mut drained_req_ids: Vec<String> = Vec::new();
        {
            let mut prompts = state.pending_media_prompts.lock().unwrap();
            let matching_keys: Vec<String> = prompts
                .iter()
                .filter(|(_, g)| g.tab_id == tab_id)
                .map(|(k, _)| k.clone())
                .collect();
            for k in matching_keys {
                if let Some(group) = prompts.remove(&k) {
                    drained_req_ids.extend(group.waiting_request_ids);
                    let _ = app.emit(
                        "tab-media-permission-resolved",
                        serde_json::json!({
                            "request_id": group.request_id,
                            "tab_id": group.tab_id,
                            "origin": group.origin,
                            "state": "block"
                        }),
                    );
                }
            }
        }
        #[cfg(target_os = "macos")]
        cleanup_macos_media_tab_state(app, tab_id, drained_req_ids);
        #[cfg(windows)]
        resolve_windows_tab_permissions_on_main(app, drained_req_ids, false);
        #[cfg(not(any(target_os = "macos", windows)))]
        let _ = drained_req_ids;

        state.visible_tabs.lock().unwrap().remove(tab_id);
        state.capture_cache.lock().unwrap().remove(tab_id);
        state.last_captures.lock().unwrap().remove(tab_id);
        state.recent_bg_open_ms.lock().unwrap().remove(tab_id);
        state.recent_user_gestures.lock().unwrap().remove(tab_id);
        state.recent_new_window.lock().unwrap().remove(tab_id);
        state
            .navigator_tabs
            .lock()
            .unwrap()
            .retain(|_, v| v != tab_id);
    }
}

pub fn close_tab_webview(app: &AppHandle, state: &WebviewManagerState, tab_id: &str) {
    cleanup_tab_webview_runtime(app, state, tab_id, true);
}

pub fn select_lru_eviction_candidates(
    mut live_tab_ids: Vec<String>,
    last_shown_map: &HashMap<String, Instant>,
    protected_tab_ids: &HashSet<String>,
    max_live_tabs: usize,
) -> Vec<String> {
    if live_tab_ids.len() < max_live_tabs {
        return Vec::new();
    }
    let needed_evictions = (live_tab_ids.len() + 1).saturating_sub(max_live_tabs);
    let fallback = Instant::now();
    live_tab_ids.sort_by_key(|tid| last_shown_map.get(tid).copied().unwrap_or(fallback));

    live_tab_ids
        .into_iter()
        .filter(|tid| !protected_tab_ids.contains(tid))
        .take(needed_evictions)
        .collect()
}

fn enforce_lru_cap(
    app: &AppHandle,
    state: &WebviewManagerState,
    protected_tab_ids: &HashSet<String>,
) {
    let window = match app.get_window("main") {
        Some(w) => w,
        None => return,
    };

    let live_tab_ids: Vec<String> = window
        .webviews()
        .into_iter()
        .filter_map(|wv| {
            wv.label()
                .strip_prefix("tab-")
                .map(|rest| rest.to_string())
        })
        .collect();

    let last_shown_map = state.last_shown.lock().unwrap().clone();
    let to_evict = select_lru_eviction_candidates(
        live_tab_ids,
        &last_shown_map,
        protected_tab_ids,
        state.max_live_tabs,
    );

    for candidate_tid in to_evict {
        cleanup_tab_webview_runtime(app, state, &candidate_tid, false);
    }
}

pub fn sync_tab_webviews_impl(
    app: &AppHandle,
    state: &WebviewManagerState,
    visible: Vec<TabBoundsSpec>,
) -> Result<(), String> {
    let window = app
        .get_window("main")
        .ok_or_else(|| "main window not found".to_string())?;

    let target_ids: HashSet<String> = visible.iter().map(|v| v.tab_id.clone()).collect();

    let mut active_fs_id = state.active_fullscreen_tab().map(|(tid, _)| tid);
    if let Some(ref fs_tid) = active_fs_id {
        if !target_ids.contains(fs_tid) {
            if let Some(prev_fs) = state.end_tab_fullscreen(fs_tid) {
                if let Some(fs_wv) = app.get_webview(&tab_webview_label(fs_tid)) {
                    let _ = fs_wv.eval(
                        "if (document.fullscreenElement) { document.exitFullscreen().catch(() => {}); }",
                    );
                }
                restore_window_fullscreen_and_emit(app, &window, fs_tid, prev_fs);
            }
            active_fs_id = None;
        }
    }

    // If transitioning from site tabs back to main UI (`visible` now empty), restore OS focus to `main`.
    let was_showing_tabs = !state.visible_tabs.lock().unwrap().is_empty();

    // Hide any live tab-* webviews not in `visible` (and sibling tabs while another tab is fullscreen)
    for wv in window.webviews() {
        if let Some(tid) = wv.label().strip_prefix("tab-") {
            if !target_ids.contains(tid)
                || active_fs_id
                    .as_deref()
                    .is_some_and(|fs_tid| tid != fs_tid)
            {
                let _ = wv.hide();
            }
        }
    }

    {
        let mut vis_lock = state.visible_tabs.lock().unwrap();
        *vis_lock = target_ids.clone();
    }

    if was_showing_tabs && target_ids.is_empty() {
        if let Some(main_wv) = app.get_webview("main") {
            let _ = main_wv.set_focus();
        }
    }

    let titlebar_inset = window_titlebar_inset(&window);

    for spec in visible {
        let is_fs_tab = active_fs_id.as_deref() == Some(spec.tab_id.as_str());
        if active_fs_id.is_some() && !is_fs_tab {
            continue;
        }
        let (bx, by, bw, bh) = if is_fs_tab {
            if let Ok(inner) = window.inner_size() {
                let scale = window.scale_factor().unwrap_or(1.0);
                compute_fullscreen_webview_bounds(inner.width, inner.height, scale)
            } else {
                compute_child_webview_bounds(&spec, titlebar_inset)
            }
        } else {
            compute_child_webview_bounds(&spec, titlebar_inset)
        };
        if bw < 10.0 || bh < 10.0 {
            continue;
        }

        let parsed_url = normalize_url(&spec.url)?;
        let normalized_str = parsed_url.to_string();
        let label = tab_webview_label(&spec.tab_id);

        {
            state
                .last_shown
                .lock()
                .unwrap()
                .insert(spec.tab_id.clone(), Instant::now());
        }

        if let Some(existing_wv) = app.get_webview(&label) {
            if state.is_tab_closing(&spec.tab_id) {
                continue;
            }
            let _ = existing_wv.set_bounds(Rect {
                position: LogicalPosition::new(bx, by).into(),
                size: LogicalSize::new(bw, bh).into(),
            });
            // Sync updates geometry and visibility only; never re-navigate a live WebView
            // whose in-flight redirects or OAuth steps may be ahead of frontend state.
            let _ = existing_wv.show();
        } else {
            let db_is_open = app
                .try_state::<DbState>()
                .and_then(|db| db.get_tab(&spec.tab_id).ok().flatten())
                .map(|t| t.is_open)
                .unwrap_or(true);
            if !db_is_open {
                continue;
            }
            state.clear_tab_closing(&spec.tab_id);
            enforce_lru_cap(app, state, &target_ids);

            {
                state
                    .tab_urls
                    .lock()
                    .unwrap()
                    .insert(spec.tab_id.clone(), normalized_str.clone());
            }

            let builder = build_child_tab_webview_builder(
                app,
                &spec.tab_id,
                &label,
                parsed_url,
                true,
            );

            let child_wv = window
                .add_child(
                    builder,
                    LogicalPosition::new(bx, by),
                    LogicalSize::new(bw, bh),
                )
                .map_err(|e| format!("failed to add child webview {}: {}", label, e))?;

            #[cfg(windows)]
            attach_child_webview_accelerators(app.clone(), &child_wv, spec.tab_id.clone());
            #[cfg(target_os = "macos")]
            attach_macos_media_ui_delegate(app, &child_wv, &spec.tab_id);
            attach_tab_history_observers(app, &child_wv, &spec.tab_id);

            let _ = child_wv.show();
        }
    }

    flush_dwell_transition(app, state, 0.0);
    Ok(())
}

fn post_dwell_ingest(app: &AppHandle, flush: &DwellFlushPayload) {
    let Some(db) = app.try_state::<DbState>() else {
        return;
    };
    let Some(src) = db.get_latest_source_for_tab(&flush.tab_id).ok().flatten() else {
        return;
    };
    if let Ok(detail) = db.get_conversation(&src.conversation_id) {
        let orig = detail.conversation.origin.trim().to_ascii_lowercase();
        if detail.conversation.ephemeral || orig == "settings" || orig == "news_settings" {
            return;
        }
        let payload = serde_json::json!({
            "conversation_id": src.conversation_id,
            "source_id": src.id,
            "url": flush.url,
            "title": src.title,
            "dwell_seconds": (flush.dwell_seconds * 10.0).round() / 10.0,
            "capture_mode": "dwell",
            "origin": detail.conversation.origin,
            "ephemeral": detail.conversation.ephemeral,
        });
        let (port, token) = sidecar_port_and_token(app);
        if port == 0 || token.is_empty() {
            return;
        }
        let addr_str = format!("127.0.0.1:{}", port);
        if let Ok(sock_addr) = addr_str.parse() {
            let body_bytes = payload.to_string().into_bytes();
            if let Ok(mut stream) = TcpStream::connect_timeout(&sock_addr, Duration::from_millis(600)) {
                let _ = stream.set_write_timeout(Some(Duration::from_secs(2)));
                let _ = stream.set_read_timeout(Some(Duration::from_secs(2)));
                let req = format!(
                    "POST /ingest HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nX-Satz-Token: {}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
                    port,
                    token,
                    body_bytes.len()
                );
                let _ = stream.write_all(req.as_bytes());
                let _ = stream.write_all(&body_bytes);
                let mut resp = Vec::new();
                let _ = stream.read_to_end(&mut resp);
            }
        }
    }
}

fn flush_dwell_transition(app: &AppHandle, state: &WebviewManagerState, elapsed_secs: f64) {
    let locked_or_blur = app
        .try_state::<crate::lock_monitor::LockMonitor>()
        .map(|mon| (mon.is_locked(), mon.is_window_focused(), mon.os_idle_secs()))
        .unwrap_or((true, false, 999.0));
    let is_locked = locked_or_blur.0;
    let win_focused = locked_or_blur.1;
    let os_idle = locked_or_blur.2;

    let vis_tab_id = if !is_locked {
        let vis = state.visible_tabs.lock().unwrap();
        if vis.len() == 1 {
            vis.iter().next().cloned()
        } else {
            None
        }
    } else {
        None
    };

    let tab_url = vis_tab_id.as_ref().and_then(|tid| {
        state
            .tab_urls
            .lock()
            .unwrap()
            .get(tid)
            .cloned()
    });
    let focused_and_visible = !is_locked
        && win_focused
        && os_idle < 60.0
        && vis_tab_id.is_some()
        && tab_url
            .as_deref()
            .is_some_and(|u| u.starts_with("http://") || u.starts_with("https://"));

    let maybe_flush = {
        let mut tracker = state.dwell_tracker.lock().unwrap();
        tracker.step(
            vis_tab_id.as_deref(),
            tab_url.as_deref(),
            focused_and_visible,
            elapsed_secs,
        )
    };
    if let Some(flush) = maybe_flush {
        let app_c = app.clone();
        std::thread::spawn(move || {
            post_dwell_ingest(&app_c, &flush);
        });
    }
}

/// Starts the per-tab focused-visible dwell background sampler (posts `/ingest dwell_seconds` >= 15s).
pub fn start_dwell_tracker_loop(app: AppHandle) {
    static STARTED: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);
    if STARTED.swap(true, std::sync::atomic::Ordering::SeqCst) {
        return;
    }
    std::thread::Builder::new()
        .name("satz-dwell-tracker".into())
        .spawn(move || loop {
            std::thread::sleep(Duration::from_secs(5));
            if crate::SIDE_SHUTTING_DOWN.load(std::sync::atomic::Ordering::SeqCst) {
                return;
            }
            if let Some(st) = app.try_state::<WebviewManagerState>() {
                flush_dwell_transition(&app, &st, 5.0);
            }
        })
        .ok();
}

fn canonical_origin_from_parts(scheme: &str, host: &str, port: Option<u16>) -> Option<String> {
    let proto = scheme.trim().to_ascii_lowercase();
    if proto != "http" && proto != "https" {
        return None;
    }
    let clean_host = host.trim().trim_end_matches('.').to_ascii_lowercase();
    if clean_host.is_empty() || clean_host.chars().any(|c| c.is_whitespace()) {
        return None;
    }
    let formatted_host = if clean_host.contains(':') && !clean_host.starts_with('[') {
        format!("[{}]", clean_host)
    } else {
        clean_host
    };
    let effective_port = match (proto.as_str(), port) {
        ("http", Some(80)) | ("https", Some(443)) | (_, Some(0)) => None,
        (_, other) => other,
    };
    Some(match effective_port {
        Some(p) => format!("{}://{}:{}", proto, formatted_host, p),
        None => format!("{}://{}", proto, formatted_host),
    })
}

fn normalize_http_origin(raw_url: &str) -> Option<String> {
    let parsed = Url::parse(raw_url.trim()).ok()?;
    let host = parsed.host_str()?;
    canonical_origin_from_parts(parsed.scheme(), host, parsed.port())
}

fn handle_webview_cred_message(app: &AppHandle, tab_id: &str, native_origin: &str, raw_json: &str) {
    if raw_json.len() > 16384 {
        return;
    }
    let Some(origin_norm) = normalize_http_origin(native_origin) else {
        return;
    };
    if let Some(st) = app.try_state::<WebviewManagerState>() {
        if st.is_tab_closing(tab_id) || !st.allow_cred_capture_event(tab_id) {
            return;
        }
    }
    let Ok(parsed) = serde_json::from_str::<serde_json::Value>(raw_json) else {
        return;
    };
    let kind = parsed.get("kind").and_then(|v| v.as_str()).unwrap_or("");
    let origin_host = Url::parse(&origin_norm)
        .ok()
        .and_then(|u| u.host_str().map(|h| h.to_string()))
        .unwrap_or_default();

    if kind == "username_hint" {
        let username = parsed.get("username").and_then(|v| v.as_str()).unwrap_or("").trim();
        if !username.is_empty() {
            if let Some(st) = app.try_state::<WebviewManagerState>() {
                st.record_username_hint(tab_id, &origin_host, username);
            }
        }
        return;
    }

    if kind != "login_capture" {
        return;
    }
    let password = parsed.get("password").and_then(|v| v.as_str()).unwrap_or("");
    if password.is_empty() {
        return;
    }
    let mut username = parsed
        .get("username")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .trim()
        .to_string();
    if username.is_empty() {
        if let Some(st) = app.try_state::<WebviewManagerState>() {
            if let Some(hint) = st.take_username_hint(tab_id, &origin_host) {
                username = hint;
            }
        }
    } else if let Some(st) = app.try_state::<WebviewManagerState>() {
        let _ = st.take_username_hint(tab_id, &origin_host);
    }

    let title = parsed
        .get("title")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .trim()
        .chars()
        .take(120)
        .collect::<String>();
    let (port, native_token) = sidecar_port_and_native_token(app);
    if native_token.is_empty() {
        return;
    }
    let app_clone = app.clone();
    let tid_clone = tab_id.to_string();
    let pw_owned = password.to_string();

    std::thread::spawn(move || {
        let req_body = serde_json::json!({
            "origin": origin_norm,
            "title": title,
            "username": username,
            "password": pw_owned,
            "source": "capture",
        })
        .to_string();
        let addr_str = format!("127.0.0.1:{}", port);
        let Ok(sock_addr) = addr_str.parse() else {
            return;
        };
        let Ok(mut stream) = TcpStream::connect_timeout(&sock_addr, Duration::from_millis(600)) else {
            return;
        };
        let _ = stream.set_write_timeout(Some(Duration::from_millis(1200)));
        let _ = stream.set_read_timeout(Some(Duration::from_millis(1200)));
        let req = format!(
            "POST /passwords/pending/stage HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nX-Satz-Native-Token: {}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
            port,
            native_token,
            req_body.len(),
            req_body
        );
        if stream.write_all(req.as_bytes()).is_err() {
            return;
        }
        let mut resp = Vec::new();
        let _ = stream.read_to_end(&mut resp);
        let resp_str = String::from_utf8_lossy(&resp);
        let Some(body_idx) = resp_str.find("\r\n\r\n") else {
            return;
        };
        let Ok(mut resp_json) = serde_json::from_str::<serde_json::Value>(&resp_str[body_idx + 4..]) else {
            return;
        };
        if !resp_json.get("staged").and_then(|v| v.as_bool()).unwrap_or(false) {
            return;
        }
        let locked = resp_json.get("locked").and_then(|v| v.as_bool()).unwrap_or(false);
        if let Some(pending_obj) = resp_json.get_mut("pending") {
            if let Some(map) = pending_obj.as_object_mut() {
                map.remove("password");
            }
            let _ = app_clone.emit(
                "satz://password-pending",
                PasswordPendingEventPayload {
                    tab_id: tid_clone,
                    locked,
                    pending: pending_obj.clone(),
                },
            );
        }
    });
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum SatzBgCommand {
    UserGesture,
    BgOpenGesture,
    OpenFallback { url: String, background: bool },
}

pub fn current_epoch_ms() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis() as u64)
        .unwrap_or(0)
}

pub fn is_fresh_js_gesture_timestamp(ts_ms: u64, now_epoch_ms: u64) -> bool {
    ts_ms > 0 && ts_ms.saturating_add(2500) >= now_epoch_ms && ts_ms <= now_epoch_ms.saturating_add(5000)
}

pub fn parse_satz_bg_message(msg: &str, now_epoch_ms: u64) -> Option<SatzBgCommand> {
    if let Some(rest) = msg.strip_prefix("__satz_user_gesture__:") {
        let ts = rest.trim().parse::<u64>().ok()?;
        return is_fresh_js_gesture_timestamp(ts, now_epoch_ms).then_some(SatzBgCommand::UserGesture);
    }
    if let Some(rest) = msg.strip_prefix("__satz_bg_open__:") {
        let ts = rest.trim().parse::<u64>().ok()?;
        return is_fresh_js_gesture_timestamp(ts, now_epoch_ms)
            .then_some(SatzBgCommand::BgOpenGesture);
    }
    let (rest, background) = if let Some(u) = msg.strip_prefix("__satz_bg_fallback__:") {
        (u, true)
    } else if let Some(u) = msg.strip_prefix("__satz_fg_fallback__:") {
        (u, false)
    } else {
        return None;
    };
    let (ts_raw, raw_url) = rest.split_once(':')?;
    let ts = ts_raw.trim().parse::<u64>().ok()?;
    if !is_fresh_js_gesture_timestamp(ts, now_epoch_ms) {
        return None;
    }
    let trimmed = raw_url.trim();
    if (trimmed.starts_with("http://") || trimmed.starts_with("https://")) && trimmed.len() <= 8192
    {
        return Some(SatzBgCommand::OpenFallback {
            url: trimmed.to_string(),
            background,
        });
    }
    None
}

fn handle_webview_bg_message(app: &AppHandle, tab_id: &str, msg: &str) {
    let Some(cmd) = parse_satz_bg_message(msg, current_epoch_ms()) else {
        return;
    };
    match cmd {
        SatzBgCommand::UserGesture => {
            if let Some(wv_state) = app.try_state::<WebviewManagerState>() {
                wv_state.record_user_gesture(tab_id);
            }
        }
        SatzBgCommand::BgOpenGesture => {
            if let Some(wv_state) = app.try_state::<WebviewManagerState>() {
                wv_state.record_bg_open_gesture(tab_id);
            }
        }
        SatzBgCommand::OpenFallback { url, background } => {
            let should_emit = app
                .try_state::<WebviewManagerState>()
                .map(|st| {
                    st.record_user_gesture(tab_id);
                    st.should_emit_aux_fallback(tab_id, &url)
                })
                .unwrap_or(false);
            if should_emit {
                let _ = app.emit(
                    "tab-new-window-requested",
                    TabNewWindowPayload {
                        source_tab_id: tab_id.to_string(),
                        url,
                        background,
                    },
                );
            }
        }
    }
}

macro_rules! child_tab_link_open_js {
    ($post_expr:expr) => {
        concat!(
            r#"(() => {
  if (window.top !== window) return;
  if (window.__satzMidInit) return;
  window.__satzMidInit = true;
  const postBg = (m) => {
    try { "#,
            $post_expr,
            r#" } catch (_) {}
    return false;
  };
  const findAnchor = (e) => {
    try {
      const path = typeof e.composedPath === 'function' ? e.composedPath() : [];
      for (const n of path) {
        if (n && n.tagName) {
          const tn = String(n.tagName).toUpperCase();
          if ((tn === 'A' || tn === 'AREA') && (n.href || (n.getAttribute && (n.getAttribute('href') || n.getAttribute('xlink:href'))))) return n;
        }
      }
      const rawT = e.target && e.target.nodeType === 3 ? e.target.parentElement : e.target;
      if (rawT && rawT.closest) return rawT.closest('a[href], area[href], a[xlink\\:href]');
    } catch (_) {}
    return null;
  };
  const readHref = (anchor) => {
    try {
      if (!anchor) return '';
      let raw = typeof anchor.href === 'string'
        ? anchor.href
        : (anchor.href && typeof anchor.href.baseVal === 'string' ? anchor.href.baseVal : '');
      if (!raw && anchor.getAttribute) {
        raw = anchor.getAttribute('href') || anchor.getAttribute('xlink:href') || '';
      }
      const trimmed = String(raw || '').trim();
      if (!trimmed || /^(?:javascript|mailto|tel|data|blob|#)/i.test(trimmed)) return '';
      if (trimmed.startsWith('http://') || trimmed.startsWith('https://')) return trimmed;
      return new URL(trimmed, document.baseURI).href;
    } catch (_) {
      return '';
    }
  };
  const isWebUrl = (u) => u.startsWith('http://') || u.startsWith('https://');
  const isModLeftClick = (e) => Boolean(e && !e.altKey && (e.ctrlKey || e.metaKey) && e.button === 0);
  let lastUserGestureAt = 0;
  const recordUserGesture = (e) => {
    try {
      if (!e || e.isTrusted !== true) return;
      if (e.type === 'keydown' && e.key !== 'Enter' && e.key !== ' ') return;
      const now = Date.now();
      if (now - lastUserGestureAt < 120) return;
      lastUserGestureAt = now;
      postBg('__satz_user_gesture__:' + String(now));
    } catch (_) {}
  };
  const notifyBgGesture = (e) => {
    try {
      if (!e || e.isTrusted !== true) return;
      if (e.button !== 1 && !isModLeftClick(e)) return;
      const anchor = findAnchor(e);
      if (!anchor || !isWebUrl(readHref(anchor))) return;
      postBg('__satz_bg_open__:' + String(Date.now()));
    } catch (_) {}
  };
  window.addEventListener('pointerdown', recordUserGesture, true);
  window.addEventListener('mousedown', (e) => {
    recordUserGesture(e);
    notifyBgGesture(e);
  }, true);
  window.addEventListener('keydown', recordUserGesture, true);
  window.addEventListener('click', (e) => {
    try {
      if (!e || e.isTrusted !== true) return;
      recordUserGesture(e);
      if (!isModLeftClick(e)) return;
      const anchor = findAnchor(e);
      const href = readHref(anchor);
      if (!isWebUrl(href)) return;
      e.preventDefault();
      e.stopPropagation();
      if (typeof e.stopImmediatePropagation === 'function') e.stopImmediatePropagation();
      const now = Date.now();
      postBg('__satz_bg_open__:' + String(now));
      const msg = (e.shiftKey ? '__satz_fg_fallback__:' : '__satz_bg_fallback__:') + String(now) + ':' + href;
      if (!postBg(msg)) {
        window.open(href, '_blank', 'noopener');
      }
    } catch (_) {}
  }, true);
  window.addEventListener('auxclick', (e) => {
    if (!e || e.isTrusted !== true) return;
    recordUserGesture(e);
    notifyBgGesture(e);
    try {
      if (e.button !== 1) return;
      const anchor = findAnchor(e);
      const href = readHref(anchor);
      if (!isWebUrl(href)) return;
      e.preventDefault();
      e.stopPropagation();
      if (typeof e.stopImmediatePropagation === 'function') e.stopImmediatePropagation();
      const now = Date.now();
      postBg('__satz_bg_open__:' + String(now));
      if (!postBg('__satz_bg_fallback__:' + String(now) + ':' + href)) {
        window.open(href, '_blank', 'noopener');
      }
    } catch (_) {}
  }, true);"#
        )
    };
}

macro_rules! child_tab_credential_capture_js_body {
    ($post_cred_expr:expr) => {
        concat!(
            r#"(() => {
  if (window.__satzCredCapInit) return;
  window.__satzCredCapInit = true;
  const postCred = (obj) => {
    try {
      const payload = JSON.stringify(obj);
      "#,
            $post_cred_expr,
            r#"
    } catch (_) {}
  };
  const EXCLUDE_RE = /(?:cc-number|cc-exp|cc-csc|cc-name|cvv|cvc|card-number|security-code|one-time-code|otp|totp|2fa|mfa|search|query)/i;
  const SUBMIT_LABEL_RE = /(?:sign.?in|log.?in|continue|next|submit|create.?account|register|update.?password)/i;
  const pwTracked = new WeakSet();
  let lastUser = '';
  let lastPw = '';
  let lastSentSig = '';
  let lastSentAt = 0;

  const isExcluded = (el) => {
    if (!el || el.tagName !== 'INPUT') return true;
    const t = String(el.type || 'text').toLowerCase();
    if (['hidden', 'checkbox', 'radio', 'file', 'submit', 'button', 'reset', 'image', 'search'].includes(t)) return true;
    const sig = [el.getAttribute('autocomplete') || '', el.name || '', el.id || '', el.placeholder || ''].join(' ');
    return EXCLUDE_RE.test(sig);
  };
  const isPasswordEl = (el) => {
    if (!el || el.tagName !== 'INPUT' || isExcluded(el)) return false;
    const t = String(el.type || '').toLowerCase();
    const ac = String(el.getAttribute('autocomplete') || '').toLowerCase();
    if (t === 'password' || ac === 'current-password' || ac === 'new-password') {
      pwTracked.add(el);
      return true;
    }
    return pwTracked.has(el);
  };
  const scanPasswordInputs = () => {
    try {
      document.querySelectorAll('input[type="password"], input[autocomplete="current-password"], input[autocomplete="new-password"]').forEach((el) => {
        if (!isExcluded(el)) pwTracked.add(el);
      });
    } catch (_) {}
  };
  const isVisible = (el) => {
    if (!el || el.disabled) return false;
    if (el.getAttribute && (el.getAttribute('aria-hidden') === 'true' || el.getAttribute('aria-disabled') === 'true')) return false;
    const r = el.getBoundingClientRect ? el.getBoundingClientRect() : { width: 1, height: 1 };
    return (r.width > 0 && r.height > 0) || el.offsetParent !== null;
  };
  const pickUsernameForScope = (scope) => {
    const inputs = Array.from((scope || document).querySelectorAll('input')).filter((el) => !isExcluded(el) && !isPasswordEl(el) && isVisible(el));
    const scored = [];
    for (const el of inputs) {
      const val = String(el.value || '').trim();
      if (!val) continue;
      const ac = String(el.getAttribute('autocomplete') || '').toLowerCase();
      const t = String(el.type || 'text').toLowerCase();
      const nm = (String(el.name || '') + ' ' + String(el.id || '') + ' ' + String(el.placeholder || '')).toLowerCase();
      let rank = 1;
      if (ac === 'username' || ac === 'email') rank = 4;
      else if (t === 'email') rank = 3;
      else if (/(?:user|email|login|acct|account|identifier|handle)/.test(nm)) rank = 2;
      else if (!['text', 'tel'].includes(t)) continue;
      scored.push({ rank, val });
    }
    scored.sort((a, b) => b.rank - a.rank);
    return scored.length > 0 ? scored[0].val : lastUser;
  };
  const extractFromScope = (scope) => {
    scanPasswordInputs();
    const allInputs = Array.from((scope || document).querySelectorAll('input'));
    const pws = allInputs.filter((el) => isPasswordEl(el) && !el.disabled);
    if (pws.length === 0) {
      const uHint = pickUsernameForScope(scope);
      if (uHint && uHint !== lastUser) {
        lastUser = uHint;
        postCred({ kind: 'username_hint', username: uHint });
      }
      return false;
    }
    let chosenPw = '';
    const newPwEl = pws.find((el) => String(el.getAttribute('autocomplete') || '').toLowerCase() === 'new-password' && el.value);
    if (newPwEl) {
      chosenPw = String(newPwEl.value);
    } else {
      for (let i = pws.length - 1; i >= 0; i--) {
        if (pws[i].value) { chosenPw = String(pws[i].value); break; }
      }
    }
    if (!chosenPw) chosenPw = lastPw;
    if (!chosenPw) return false;
    const formKind = pws.some((el) => String(el.getAttribute('autocomplete') || '').toLowerCase() === 'new-password') || pws.length >= 2 ? 'change_or_signup' : 'login';
    const userVal = pickUsernameForScope(scope);
    const sig = userVal + '\n' + chosenPw;
    const now = Date.now();
    if (sig === lastSentSig && (now - lastSentAt) < 3000) return true;
    lastSentSig = sig;
    lastSentAt = now;
    postCred({
      kind: 'login_capture',
      title: String(document.title || '').slice(0, 120),
      username: userVal,
      password: chosenPw,
      form_kind: formKind
    });
    return true;
  };

  document.addEventListener('input', (ev) => {
    const el = ev.target;
    if (!el || el.tagName !== 'INPUT' || isExcluded(el)) return;
    if (isPasswordEl(el)) {
      if (el.value) lastPw = String(el.value);
    } else {
      const t = String(el.type || 'text').toLowerCase();
      if (['text', 'email', 'tel'].includes(t) && String(el.value || '').trim()) {
        lastUser = String(el.value).trim();
      }
    }
  }, true);

  document.addEventListener('submit', (ev) => {
    const form = ev.target && ev.target.tagName === 'FORM' ? ev.target : document;
    extractFromScope(form);
  }, true);

  document.addEventListener('click', (ev) => {
    const btn = ev.target && ev.target.closest ? ev.target.closest('button, input[type="submit"], [role="button"]') : null;
    if (!btn) return;
    const form = btn.closest('form');
    const txt = String(btn.innerText || btn.value || btn.getAttribute('aria-label') || '');
    const isSubmitType = String(btn.type || '').toLowerCase() === 'submit';
    if (form || isSubmitType || SUBMIT_LABEL_RE.test(txt)) {
      window.setTimeout(() => extractFromScope(form || document), 0);
    }
  }, true);

  document.addEventListener('keydown', (ev) => {
    if (ev.key !== 'Enter') return;
    const el = ev.target;
    if (!el || el.tagName !== 'INPUT') return;
    const form = el.closest ? el.closest('form') : null;
    window.setTimeout(() => extractFromScope(form || document), 0);
  }, true);

  window.addEventListener('pagehide', () => {
    if (lastPw) extractFromScope(document);
  }, true);

  const mo = new MutationObserver(() => {
    scanPasswordInputs();
  });
  if (document.documentElement) {
    mo.observe(document.documentElement, { childList: true, subtree: true });
  }
})();"#
        )
    };
}

pub fn child_tab_credential_capture_js() -> &'static str {
    #[cfg(target_os = "macos")]
    {
        child_tab_credential_capture_js_body!(
            r#"const h = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.satzCred; if (h && typeof h.postMessage === 'function') { h.postMessage(payload); }"#
        )
    }
    #[cfg(not(target_os = "macos"))]
    {
        child_tab_credential_capture_js_body!(
            r#"if (window.chrome && window.chrome.webview) { window.chrome.webview.postMessage('satz-cred|' + payload); }"#
        )
    }
}

/// Page-world Web Notification + ServiceWorkerRegistration.showNotification + Permissions API shim
/// injected at document start for WKWebView child tabs when notifications.v1 is enabled.
/// Security origin is NEVER accepted from page JS; Rust reads WKFrameInfo.securityOrigin natively.
pub fn child_tab_notification_shim_js() -> &'static str {
    r#"(() => {
  if (window.__satzNotifyShimInstalled) return;
  const wkHandler =
    window.webkit &&
    window.webkit.messageHandlers &&
    window.webkit.messageHandlers.satzNotify;
  if (!wkHandler || typeof wkHandler.postMessage !== 'function') return;

  window.__satzNotifyShimInstalled = true;

  const postRaw = wkHandler.postMessage.bind(wkHandler);
  const PromiseCtor = window.Promise;
  const EventCtor = window.Event;
  const EventTargetCtor = window.EventTarget;
  const DOMExceptionCtor = window.DOMException;
  const MapCtor = window.Map;
  const SetCtor = window.Set;
  const defineProp = Object.defineProperty;
  const nowFn = Date.now;
  const dispatchNative =
    EventTargetCtor && EventTargetCtor.prototype && EventTargetCtor.prototype.dispatchEvent;

  const genId = () => {
    try {
      const buf = new Uint8Array(12);
      crypto.getRandomValues(buf);
      let out = '';
      for (let i = 0; i < buf.length; i++) {
        out += buf[i].toString(16).padStart(2, '0');
      }
      return out;
    } catch (_) {
      return (
        Math.random().toString(36).slice(2) +
        Math.random().toString(36).slice(2) +
        nowFn().toString(36)
      );
    }
  };

  const frameToken = genId();
  let permState = 'default';
  let lastTrustedGestureTs = 0;
  const pendingPerms = new MapCtor();
  const pendingShows = new MapCtor();
  const instances = new MapCtor();
  const permStatuses = new SetCtor();

  const postMsg = (obj) => {
    try {
      postRaw(JSON.stringify(obj));
    } catch (_) {}
  };

  const onGestureEvent = (ev) => {
    try {
      if (ev && ev.isTrusted === true) {
        lastTrustedGestureTs = nowFn();
      }
    } catch (_) {}
  };
  for (const evtName of ['pointerdown', 'pointerup', 'click', 'keydown', 'touchend']) {
    try {
      window.addEventListener(evtName, onGestureEvent, { capture: true, passive: true });
    } catch (_) {}
  }

  const hasUserActivation = () => {
    try {
      if (navigator.userActivation && navigator.userActivation.isActive) return true;
    } catch (_) {}
    return nowFn() - lastTrustedGestureTs <= 5000;
  };

  const toPermissionsApiState = (p) => (p === 'granted' ? 'granted' : p === 'denied' ? 'denied' : 'prompt');

  const updatePermState = (next) => {
    const clean = next === 'granted' || next === 'denied' ? next : 'default';
    if (clean === permState) return;
    permState = clean;
    const apiState = toPermissionsApiState(clean);
    permStatuses.forEach((st) => {
      try {
        st._state = apiState;
        const ev = new EventCtor('change');
        if (typeof st.onchange === 'function') st.onchange(ev);
        if (dispatchNative) dispatchNative.call(st, ev);
      } catch (_) {}
    });
  };

  const createNotAllowedError = (msg) => {
    try {
      if (typeof DOMExceptionCtor === 'function') {
        return new DOMExceptionCtor(msg, 'NotAllowedError');
      }
    } catch (_) {}
    return new Error(msg);
  };

  class SatzNotification extends EventTargetCtor {
    constructor(title, options) {
      if (arguments.length === 0) {
        throw new TypeError("Failed to construct 'Notification': 1 argument required, but only 0 present.");
      }
      super();
      const opts = options && typeof options === 'object' ? options : {};
      const nid = genId();
      this._id = nid;
      this._closed = false;
      this._on = { show: null, click: null, close: null, error: null };
      this.title = String(title);
      this.body = opts.body !== undefined && opts.body !== null ? String(opts.body) : '';
      this.tag = opts.tag !== undefined && opts.tag !== null ? String(opts.tag) : '';
      this.icon = opts.icon !== undefined && opts.icon !== null ? String(opts.icon) : '';
      this.dir = opts.dir === 'ltr' || opts.dir === 'rtl' ? opts.dir : 'auto';
      this.lang = opts.lang !== undefined && opts.lang !== null ? String(opts.lang) : '';
      this.requireInteraction = Boolean(opts.requireInteraction);
      this.silent = Boolean(opts.silent);
      this.data = opts.data !== undefined ? opts.data : null;

      instances.set(nid, this);
      postMsg({
        op: 'notify',
        frameToken,
        notifId: nid,
        title: this.title,
        body: this.body,
        tag: this.tag,
        requireInteraction: this.requireInteraction,
        silent: this.silent,
      });
    }

    _emit(type) {
      try {
        const ev = new EventCtor(type);
        const fn = this._on[type];
        if (typeof fn === 'function') {
          try {
            fn.call(this, ev);
          } catch (_) {}
        }
        if (dispatchNative) {
          dispatchNative.call(this, ev);
        }
      } catch (_) {}
    }

    close() {
      if (this._closed) return;
      this._closed = true;
      instances.delete(this._id);
      postMsg({
        op: 'close',
        frameToken,
        notifId: this._id,
      });
      this._emit('close');
    }

    static get permission() {
      return permState;
    }

    static get maxActions() {
      return 0;
    }

    static requestPermission(deprecatedCallback) {
      const reqId = genId();
      const userInitiated = hasUserActivation();
      const p = new PromiseCtor((resolve) => {
        pendingPerms.set(reqId, (resPerm) => {
          const clean =
            resPerm === 'granted' || resPerm === 'denied' ? resPerm : 'default';
          updatePermState(clean);
          resolve(clean);
        });
      });
      postMsg({
        op: 'requestPermission',
        frameToken,
        reqId,
        userInitiated,
      });
      if (typeof deprecatedCallback === 'function') {
        p.then((res) => {
          try {
            deprecatedCallback(res);
          } catch (_) {}
        });
      }
      return p;
    }
  }

  for (const kind of ['show', 'click', 'close', 'error']) {
    defineProp(SatzNotification.prototype, 'on' + kind, {
      enumerable: true,
      configurable: true,
      get() {
        return this._on[kind];
      },
      set(fn) {
        this._on[kind] = typeof fn === 'function' ? fn : null;
      },
    });
  }

  defineProp(window, 'Notification', {
    value: SatzNotification,
    writable: true,
    enumerable: false,
    configurable: true,
  });

  if (typeof window.ServiceWorkerRegistration === 'function' && window.ServiceWorkerRegistration.prototype) {
    const swProto = window.ServiceWorkerRegistration.prototype;
    defineProp(swProto, 'showNotification', {
      writable: true,
      configurable: true,
      enumerable: true,
      value: function showNotification(title, options) {
        if (arguments.length === 0) {
          return PromiseCtor.reject(new TypeError("Failed to execute 'showNotification': 1 argument required."));
        }
        const opts = options && typeof options === 'object' ? options : {};
        const reqId = genId();
        const nid = genId();
        const inst = Object.create(SatzNotification.prototype);
        inst._id = nid;
        inst._closed = false;
        inst._on = { show: null, click: null, close: null, error: null };
        inst.title = String(title);
        inst.body = opts.body !== undefined && opts.body !== null ? String(opts.body) : '';
        inst.tag = opts.tag !== undefined && opts.tag !== null ? String(opts.tag) : '';
        inst.icon = opts.icon !== undefined && opts.icon !== null ? String(opts.icon) : '';
        inst.dir = opts.dir === 'ltr' || opts.dir === 'rtl' ? opts.dir : 'auto';
        inst.lang = opts.lang !== undefined && opts.lang !== null ? String(opts.lang) : '';
        inst.requireInteraction = Boolean(opts.requireInteraction);
        inst.silent = Boolean(opts.silent);
        inst.data = opts.data !== undefined ? opts.data : null;
        instances.set(nid, inst);
        return new PromiseCtor((resolve, reject) => {
          pendingShows.set(reqId, { resolve, reject, nid });
          postMsg({
            op: 'showNotification',
            frameToken,
            reqId,
            notifId: nid,
            title: inst.title,
            body: inst.body,
            tag: inst.tag,
            requireInteraction: inst.requireInteraction,
            silent: inst.silent,
          });
        });
      },
    });
    if (typeof swProto.getNotifications === 'function' || true) {
      defineProp(swProto, 'getNotifications', {
        writable: true,
        configurable: true,
        enumerable: true,
        value: function getNotifications(filter) {
          const wantTag =
            filter && typeof filter === 'object' && filter.tag !== undefined
              ? String(filter.tag)
              : null;
          const out = [];
          instances.forEach((inst) => {
            if (!inst._closed && (wantTag === null || inst.tag === wantTag)) {
              out.push(inst);
            }
          });
          return PromiseCtor.resolve(out);
        },
      });
    }
  }

  try {
    if (navigator.permissions && typeof navigator.permissions.query === 'function') {
      const origQuery = navigator.permissions.query.bind(navigator.permissions);
      defineProp(navigator.permissions, 'query', {
        writable: true,
        configurable: true,
        enumerable: true,
        value: function query(desc) {
          if (desc && desc.name === 'notifications') {
            const st = new EventTargetCtor();
            st._state = toPermissionsApiState(permState);
            st.onchange = null;
            defineProp(st, 'state', {
              enumerable: true,
              get() {
                return st._state;
              },
            });
            defineProp(st, 'name', {
              enumerable: true,
              get() {
                return 'notifications';
              },
            });
            permStatuses.add(st);
            return PromiseCtor.resolve(st);
          }
          return origQuery(desc);
        },
      });
    }
  } catch (_) {}

  defineProp(window, '__satzNotifyRecv', {
    enumerable: false,
    configurable: false,
    writable: false,
    value: function(msg) {
      if (!msg || typeof msg !== 'object') return;
      if (msg.op === 'syncPerm') {
        updatePermState(msg.perm);
        return;
      }
      if (msg.op === 'permResult') {
        const resolver = pendingPerms.get(msg.reqId);
        pendingPerms.delete(msg.reqId);
        if (msg.perm === 'granted' || msg.perm === 'denied') {
          updatePermState(msg.perm);
        }
        if (typeof resolver === 'function') {
          resolver(msg.perm);
        }
        return;
      }
      if (msg.op === 'showResult') {
        const entry = pendingShows.get(msg.reqId);
        pendingShows.delete(msg.reqId);
        if (entry) {
          if (msg.ok) {
            entry.resolve();
          } else {
            instances.delete(entry.nid);
            entry.reject(createNotAllowedError('Notifications permission has not been granted.'));
          }
        }
        return;
      }
      if (msg.op === 'notifEvent') {
        const inst = instances.get(msg.notifId);
        if (!inst) return;
        if (msg.event === 'close') {
          instances.delete(msg.notifId);
          if (inst._closed) return;
          inst._closed = true;
        }
        inst._emit(msg.event);
      }
    },
  });

  postMsg({ op: 'hello', frameToken });
})();"#
}

#[cfg(target_os = "macos")]
fn child_tab_bg_link_only_script() -> &'static str {
    concat!(
        child_tab_link_open_js!(
            r#"const h = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.satzBg; if (h && typeof h.postMessage === 'function') { h.postMessage(m); return true; }"#
        ),
        "\n})();"
    )
}

#[cfg(target_os = "macos")]
fn child_tab_audio_monitor_script() -> &'static str {
    r#"(() => {
  if (!window.__satzAudioInit) {
    window.__satzAudioInit = true;
    const frameId = Math.random().toString(36).slice(2) + ':' + Date.now();
    const detachedMedia = new Set();
    let lastPlaying = false;
    const postState = (playing) => {
      try {
        const h = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.satzAudio;
        if (h && typeof h.postMessage === 'function') {
          h.postMessage((playing ? '1|' : '0|') + frameId);
        }
      } catch (_) {}
    };
    const isMediaAudible = (el) =>
      Boolean(el && !el.paused && !el.ended && !el.muted && (typeof el.volume !== 'number' || el.volume > 0));
    const checkAudio = () => {
      let nowPlaying = false;
      try {
        const els = document.querySelectorAll('audio, video');
        for (let i = 0; i < els.length; i++) {
          if (isMediaAudible(els[i])) {
            nowPlaying = true;
            break;
          }
        }
      } catch (_) {}
      if (!nowPlaying && detachedMedia.size > 0) {
        for (const el of Array.from(detachedMedia)) {
          if (!isMediaAudible(el)) {
            detachedMedia.delete(el);
          } else {
            nowPlaying = true;
            break;
          }
        }
      }
      if (nowPlaying !== lastPlaying) {
        lastPlaying = nowPlaying;
        postState(nowPlaying);
      }
    };
    try {
      const origPlay = HTMLMediaElement.prototype.play;
      if (typeof origPlay === 'function') {
        HTMLMediaElement.prototype.play = function () {
          try {
            if (!this.__satzAudBound) {
              this.__satzAudBound = true;
              detachedMedia.add(this);
              ['playing', 'pause', 'ended', 'volumechange', 'emptied'].forEach((ev) => {
                this.addEventListener(ev, checkAudio);
              });
            } else {
              detachedMedia.add(this);
            }
          } catch (_) {}
          const r = origPlay.apply(this, arguments);
          window.setTimeout(checkAudio, 60);
          return r;
        };
      }
    } catch (_) {}
    ['playing', 'play', 'pause', 'ended', 'volumechange', 'emptied'].forEach((ev) => {
      document.addEventListener(ev, checkAudio, true);
    });
    window.addEventListener('pagehide', () => {
      if (lastPlaying) {
        lastPlaying = false;
        postState(false);
      }
    });
    window.addEventListener('beforeunload', () => {
      if (lastPlaying) {
        lastPlaying = false;
        postState(false);
      }
    });
    const stopTimer = window.setInterval(() => {
      if (lastPlaying) checkAudio();
    }, 1500);
    window.__satzStopMedia = () => {
      try { window.clearInterval(stopTimer); } catch (_) {}
      try {
        for (const el of Array.from(detachedMedia)) {
          try { el.muted = true; el.volume = 0; el.autoplay = false; } catch (_) {}
          try { el.pause(); } catch (_) {}
          try {
            if (el.srcObject && typeof el.srcObject.getTracks === 'function') {
              for (const tr of el.srcObject.getTracks()) { try { tr.stop(); } catch (_) {} }
            }
            el.srcObject = null;
          } catch (_) {}
          try { el.removeAttribute('src'); el.src = ''; el.load(); } catch (_) {}
        }
        detachedMedia.clear();
      } catch (_) {}
      if (lastPlaying) {
        lastPlaying = false;
        postState(false);
      }
    };
  }
})();"#
}

#[cfg(any(not(target_os = "macos"), test))]
fn child_tab_bg_open_script() -> &'static str {
    #[cfg(target_os = "macos")]
    {
        child_tab_bg_link_only_script()
    }
    #[cfg(not(target_os = "macos"))]
    {
        concat!(
            child_tab_link_open_js!(
                r#"if (window.chrome && window.chrome.webview) { window.chrome.webview.postMessage(m); return true; }"#
            ),
            "\n})();"
        )
    }
}

pub fn format_popup_origin_title(url: &Url, opener_url: Option<&str>) -> String {
    if matches!(url.scheme(), "http" | "https") {
        if let Some(orig) = normalize_http_origin(url.as_str()) {
            return orig;
        }
    }
    if url.scheme() == "about" {
        if let Some(opener_orig) = opener_url.and_then(normalize_http_origin) {
            return format!("Popup ({})", opener_orig);
        }
        return "about:blank".to_string();
    }
    url.scheme().to_string()
}

/// Returns true when a new-window request should open natively with `window.opener`
/// preserved (auth/OAuth/checkout popups, `about:blank` targets, or sized `window.open`
/// dialogs) rather than being converted into an unlinked browser tab. Requires a user gesture.
pub fn is_native_popup_request(
    url: &Url,
    has_window_features: bool,
    is_bg_gesture: bool,
    has_user_gesture: bool,
) -> bool {
    if !has_user_gesture || is_bg_gesture {
        return false;
    }
    if url.scheme() == "about" || has_window_features {
        return true;
    }
    let host = url.host_str().unwrap_or("").to_ascii_lowercase();
    let path = url.path().to_ascii_lowercase();
    let is_auth_host = matches!(
        host.as_str(),
        "accounts.google.com"
            | "accounts.youtube.com"
            | "appleid.apple.com"
            | "login.microsoftonline.com"
            | "login.live.com"
            | "login.windows.net"
            | "checkout.stripe.com"
            | "connect.stripe.com"
    ) || host.ends_with(".auth0.com")
        || host.ends_with(".okta.com")
        || host.ends_with(".oktapreview.com")
        || host.ends_with(".amazoncognito.com")
        || host.ends_with(".duosecurity.com")
        || host.ends_with(".paypal.com")
        || host.starts_with("auth.")
        || host.starts_with("sso.")
        || host.starts_with("login.")
        || ((host.ends_with(".firebaseapp.com") || host.ends_with(".web.app"))
            && path.starts_with("/__/auth"))
        || (host == "github.com"
            && (path.starts_with("/login/oauth") || path.starts_with("/sessions")));
    if is_auth_host {
        return true;
    }
    path.contains("/oauth")
        || path.contains("/__/auth/")
        || path.contains("/signin")
        || path.contains("/authorize")
        || path.contains("/saml")
        || path.contains("/oidc")
}

#[cfg(target_os = "macos")]
struct SendableWkConfig(objc2::rc::Retained<objc2_web_kit::WKWebViewConfiguration>);

#[cfg(target_os = "macos")]
// Safety: `WKWebViewConfiguration` is constructed on AppKit's main thread and moved via
// `WebviewBuilder::with_webview_configuration` back onto the main thread in `Window::add_child`.
unsafe impl Send for SendableWkConfig {}

#[cfg(target_os = "macos")]
struct SatzAudioScriptHandlerIvars {
    app: AppHandle,
    tab_id: String,
}

// `define_class!` only accepts bare protocol identifiers (no `crate::Path`), so import them here.
#[cfg(target_os = "macos")]
use objc2_foundation::NSObjectProtocol as SatzNSObjectProtocol;
#[cfg(target_os = "macos")]
use objc2_web_kit::WKScriptMessageHandler as SatzWKScriptMessageHandler;

#[cfg(target_os = "macos")]
objc2::define_class!(
    #[unsafe(super(objc2::runtime::NSObject))]
    #[name = "SatzAudioScriptHandler"]
    #[thread_kind = objc2::MainThreadOnly]
    #[ivars = SatzAudioScriptHandlerIvars]
    struct SatzAudioScriptHandler;

    unsafe impl SatzNSObjectProtocol for SatzAudioScriptHandler {}

    unsafe impl SatzWKScriptMessageHandler for SatzAudioScriptHandler {
        #[unsafe(method(userContentController:didReceiveScriptMessage:))]
        fn did_receive(
            this: &SatzAudioScriptHandler,
            _controller: &objc2_web_kit::WKUserContentController,
            msg: &objc2_web_kit::WKScriptMessage,
        ) {
            use objc2::DeclaredClass;
            unsafe {
                let body = msg.body();
                let msg_name_ns = msg.name();
                let msg_name = std::ffi::CStr::from_ptr(msg_name_ns.UTF8String())
                    .to_str()
                    .unwrap_or("");
                if let Ok(ns_str) = body.downcast::<objc2_foundation::NSString>() {
                    if let Ok(raw) = std::ffi::CStr::from_ptr(ns_str.UTF8String()).to_str() {
                        let ivars = this.ivars();
                        if ivars
                            .app
                            .try_state::<WebviewManagerState>()
                            .is_some_and(|st| st.is_tab_closing(&ivars.tab_id))
                        {
                            return;
                        }
                        if msg_name == "satzCred" {
                            let world_ok = msg
                                .world()
                                .name()
                                .is_some_and(|w| {
                                    std::ffi::CStr::from_ptr(w.UTF8String()).to_str() == Ok("satz-cred")
                                });
                            if !world_ok {
                                return;
                            }
                            let frame_info = msg.frameInfo();
                            let sec_orig = frame_info.securityOrigin();
                            let proto = std::ffi::CStr::from_ptr(sec_orig.protocol().UTF8String())
                                .to_str()
                                .unwrap_or("");
                            let host = std::ffi::CStr::from_ptr(sec_orig.host().UTF8String())
                                .to_str()
                                .unwrap_or("");
                            let raw_port = sec_orig.port();
                            let port_opt = if raw_port > 0 { Some(raw_port as u16) } else { None };
                            let Some(frame_origin) = canonical_origin_from_parts(proto, host, port_opt) else {
                                return;
                            };
                            if !frame_info.isMainFrame() {
                                let top_origin = ivars
                                    .app
                                    .get_webview(&tab_webview_label(&ivars.tab_id))
                                    .and_then(|wv| wv.url().ok())
                                    .and_then(|u| normalize_http_origin(u.as_str()))
                                    .or_else(|| {
                                        ivars
                                            .app
                                            .try_state::<WebviewManagerState>()
                                            .and_then(|st| st.tab_urls.lock().ok().and_then(|m| m.get(&ivars.tab_id).cloned()))
                                            .and_then(|u| normalize_http_origin(&u))
                                    });
                                if top_origin.as_deref() != Some(frame_origin.as_str()) {
                                    return;
                                }
                            }
                            handle_webview_cred_message(&ivars.app, &ivars.tab_id, &frame_origin, raw);
                            return;
                        }
                        if msg_name == "satzNotify" {
                            let frame_info = msg.frameInfo();
                            let sec_orig = frame_info.securityOrigin();
                            let proto = std::ffi::CStr::from_ptr(sec_orig.protocol().UTF8String())
                                .to_str()
                                .unwrap_or("");
                            let host = std::ffi::CStr::from_ptr(sec_orig.host().UTF8String())
                                .to_str()
                                .unwrap_or("");
                            let raw_port = sec_orig.port();
                            let port_opt = if raw_port > 0 { Some(raw_port as u16) } else { None };
                            let frame_origin = canonical_origin_from_parts(proto, host, port_opt);
                            handle_macos_notification_message(
                                &ivars.app,
                                &ivars.tab_id,
                                frame_origin.as_deref(),
                                &frame_info,
                                raw,
                            );
                            return;
                        }
                        if msg_name == "satzBg" {
                            let world_ok = msg
                                .world()
                                .name()
                                .is_some_and(|w| {
                                    std::ffi::CStr::from_ptr(w.UTF8String()).to_str() == Ok("satz-bg")
                                });
                            if !world_ok {
                                return;
                            }
                            let frame_info = msg.frameInfo();
                            if !frame_info.isMainFrame() {
                                return;
                            }
                            let sec_orig = frame_info.securityOrigin();
                            let proto = std::ffi::CStr::from_ptr(sec_orig.protocol().UTF8String())
                                .to_str()
                                .unwrap_or("");
                            let host = std::ffi::CStr::from_ptr(sec_orig.host().UTF8String())
                                .to_str()
                                .unwrap_or("");
                            let raw_port = sec_orig.port();
                            let port_opt = if raw_port > 0 { Some(raw_port as u16) } else { None };
                            let Some(frame_origin) = canonical_origin_from_parts(proto, host, port_opt) else {
                                return;
                            };
                            if let Some(top_origin) = resolve_tab_top_origin(&ivars.app, &ivars.tab_id) {
                                if top_origin != frame_origin {
                                    return;
                                }
                            }
                            handle_webview_bg_message(&ivars.app, &ivars.tab_id, raw);
                            return;
                        }
                        if raw.starts_with("satz-cred|") || raw.starts_with("__satz_") {
                            return;
                        }
                        let playing = if let Some(fid) = raw.strip_prefix("1|") {
                            ivars
                                .app
                                .try_state::<WebviewManagerState>()
                                .map(|st| st.update_macos_audio_frame(&ivars.tab_id, fid, true))
                                .unwrap_or(false)
                        } else if let Some(fid) = raw.strip_prefix("0|") {
                            ivars
                                .app
                                .try_state::<WebviewManagerState>()
                                .map(|st| st.update_macos_audio_frame(&ivars.tab_id, fid, false))
                                .unwrap_or(false)
                        } else {
                            return;
                        };
                        set_tab_audio_state(&ivars.app, &ivars.tab_id, playing);
                    }
                }
            }
        }
    }
);

#[cfg(target_os = "macos")]
impl SatzAudioScriptHandler {
    fn new(
        app: AppHandle,
        tab_id: String,
        mtm: objc2_foundation::MainThreadMarker,
    ) -> objc2::rc::Retained<Self> {
        let alloc = mtm
            .alloc::<SatzAudioScriptHandler>()
            .set_ivars(SatzAudioScriptHandlerIvars { app, tab_id });
        unsafe { objc2::msg_send![super(alloc), init] }
    }
}

#[cfg(target_os = "macos")]
use objc2_web_kit::WKUIDelegate as SatzWKUIDelegate;

#[cfg(target_os = "macos")]
struct SatzChildUIDelegateIvars {
    app: AppHandle,
    tab_id: String,
    inner: Option<objc2::rc::Retained<objc2::runtime::ProtocolObject<dyn SatzWKUIDelegate>>>,
}

#[cfg(target_os = "macos")]
objc2::define_class!(
    #[unsafe(super(objc2::runtime::NSObject))]
    #[name = "SatzChildUIDelegate"]
    #[thread_kind = objc2::MainThreadOnly]
    #[ivars = SatzChildUIDelegateIvars]
    struct SatzChildUIDelegate;

    unsafe impl SatzNSObjectProtocol for SatzChildUIDelegate {}

    unsafe impl SatzWKUIDelegate for SatzChildUIDelegate {
        #[unsafe(method(webView:requestMediaCapturePermissionForOrigin:initiatedByFrame:type:decisionHandler:))]
        fn request_media_capture_permission(
            this: &SatzChildUIDelegate,
            web_view: &objc2_web_kit::WKWebView,
            origin: &objc2_web_kit::WKSecurityOrigin,
            frame: &objc2_web_kit::WKFrameInfo,
            capture_type: objc2_web_kit::WKMediaCaptureType,
            decision_handler: &block2::DynBlock<dyn Fn(objc2_web_kit::WKPermissionDecision)>,
        ) {
            use objc2::DeclaredClass;
            use objc2_web_kit::{WKMediaCaptureType, WKPermissionDecision};

            let ivars = this.ivars();
            let is_closing = ivars
                .app
                .try_state::<WebviewManagerState>()
                .is_some_and(|st| st.is_tab_closing(&ivars.tab_id));
            if is_closing {
                (*decision_handler).call((WKPermissionDecision::Deny,));
                return;
            }

            let top_url_str = unsafe { web_view.URL() }
                .and_then(|u| u.absoluteString().map(|s| s.to_string()))
                .filter(|s| !s.is_empty())
                .or_else(|| {
                    ivars
                        .app
                        .try_state::<WebviewManagerState>()
                        .and_then(|st| st.tab_urls.lock().unwrap().get(&ivars.tab_id).cloned())
                })
                .unwrap_or_default();
            let top_orig = canonicalize_origin_from_url(&top_url_str);

            let req_orig = unsafe {
                let p = origin.protocol().to_string();
                let h = origin.host().to_string();
                let port = origin.port();
                canonicalize_media_origin(&p, &h, port as i64)
            };
            let is_main = unsafe { frame.isMainFrame() };
            let frame_sec = unsafe { frame.securityOrigin() };
            let frame_orig = unsafe {
                let p = frame_sec.protocol().to_string();
                let h = frame_sec.host().to_string();
                let port = frame_sec.port();
                canonicalize_media_origin(&p, &h, port as i64)
            };

            let kind = match capture_type {
                WKMediaCaptureType::Camera => MediaCaptureKind::Camera,
                WKMediaCaptureType::Microphone => MediaCaptureKind::Microphone,
                _ => MediaCaptureKind::CameraMicrophone,
            };

            let remembered = match (
                ivars.app.try_state::<DbState>(),
                top_orig.as_deref(),
            ) {
                (Some(db), Some(orig)) => resolve_remembered_media_state(&db, orig, kind),
                _ => "ask".to_string(),
            };

            let outcome = decide_media_permission(
                top_orig.as_deref(),
                frame_orig.as_deref(),
                req_orig.as_deref(),
                is_main,
                &remembered,
            );

            match outcome {
                MediaPermissionOutcome::Grant => {
                    (*decision_handler).call((WKPermissionDecision::Grant,));
                }
                MediaPermissionOutcome::Deny => {
                    (*decision_handler).call((WKPermissionDecision::Deny,));
                }
                MediaPermissionOutcome::Prompt => {
                    let Some(orig_clean) = top_orig else {
                        (*decision_handler).call((WKPermissionDecision::Deny,));
                        return;
                    };
                    let raw_ptr = decision_handler as *const block2::DynBlock<dyn Fn(WKPermissionDecision)> as *mut block2::DynBlock<dyn Fn(WKPermissionDecision)>;
                    let Some(copied_block) = (unsafe { block2::RcBlock::copy(raw_ptr) }) else {
                        (*decision_handler).call((WKPermissionDecision::Deny,));
                        return;
                    };
                    enqueue_macos_media_permission_prompt(
                        &ivars.app,
                        &ivars.tab_id,
                        &orig_clean,
                        kind,
                        copied_block,
                    );
                }
            }
        }

        #[unsafe(method(webView:runOpenPanelWithParameters:initiatedByFrame:completionHandler:))]
        fn run_open_panel(
            this: &SatzChildUIDelegate,
            web_view: &objc2_web_kit::WKWebView,
            parameters: &objc2_web_kit::WKOpenPanelParameters,
            frame: &objc2_web_kit::WKFrameInfo,
            completion_handler: &block2::DynBlock<
                dyn Fn(*mut objc2_foundation::NSArray<objc2_foundation::NSURL>),
            >,
        ) {
            use objc2::DeclaredClass;
            if let Some(inner) = &this.ivars().inner {
                unsafe {
                    inner.webView_runOpenPanelWithParameters_initiatedByFrame_completionHandler(
                        web_view,
                        parameters,
                        frame,
                        completion_handler,
                    );
                }
            } else {
                (*completion_handler).call((std::ptr::null_mut(),));
            }
        }

        #[unsafe(method_id(webView:createWebViewWithConfiguration:forNavigationAction:windowFeatures:))]
        fn create_web_view(
            this: &SatzChildUIDelegate,
            web_view: &objc2_web_kit::WKWebView,
            configuration: &objc2_web_kit::WKWebViewConfiguration,
            navigation_action: &objc2_web_kit::WKNavigationAction,
            window_features: &objc2_web_kit::WKWindowFeatures,
        ) -> Option<objc2::rc::Retained<objc2_web_kit::WKWebView>> {
            use objc2::runtime::AnyObject;
            use objc2::DeclaredClass;
            use objc2_foundation::NSString;
            use objc2_web_kit::WKNavigationType;

            let ivars = this.ivars();
            let nav_type = unsafe { navigation_action.navigationType() };
            let nav_gesture = nav_type == WKNavigationType::LinkActivated
                || nav_type == WKNavigationType::FormSubmitted;
            let appkit_gesture = unsafe {
                let ns_win: *mut AnyObject = objc2::msg_send![web_view, window];
                if !ns_win.is_null() {
                    let ev: *mut AnyObject = objc2::msg_send![&*ns_win, currentEvent];
                    if !ev.is_null() {
                        let ev_type: usize = objc2::msg_send![&*ev, type];
                        matches!(ev_type, 1 | 2 | 3 | 4 | 10 | 11 | 25 | 26)
                    } else {
                        false
                    }
                } else {
                    false
                }
            };
            let has_gesture = if let Some(wv_state) = ivars.app.try_state::<WebviewManagerState>() {
                if nav_gesture || appkit_gesture {
                    wv_state.record_user_gesture(&ivars.tab_id);
                    true
                } else {
                    wv_state.has_recent_user_gesture(&ivars.tab_id)
                }
            } else {
                nav_gesture || appkit_gesture
            };
            if !has_gesture {
                None
            } else if let Some(inner) = &ivars.inner {
                let created = unsafe {
                    inner.webView_createWebViewWithConfiguration_forNavigationAction_windowFeatures(
                        web_view,
                        configuration,
                        navigation_action,
                        window_features,
                    )
                };
                if let Some(ref popup_wk) = created {
                    let req_url = unsafe {
                        navigation_action
                            .request()
                            .URL()
                            .and_then(|u| u.absoluteString())
                            .map(|s| s.to_string())
                            .unwrap_or_default()
                    };
                    if let Ok(parsed) = Url::parse(&req_url) {
                        let opener_url = ivars
                            .app
                            .try_state::<WebviewManagerState>()
                            .and_then(|st| st.tab_urls.lock().ok().and_then(|m| m.get(&ivars.tab_id).cloned()));
                        let title = format_popup_origin_title(&parsed, opener_url.as_deref());
                        unsafe {
                            let popup_win: *mut AnyObject = objc2::msg_send![&**popup_wk, window];
                            if !popup_win.is_null() {
                                let ns_title = NSString::from_str(&title);
                                let _: () = objc2::msg_send![&*popup_win, setTitle: &*ns_title];
                            }
                        }
                    }
                }
                created
            } else {
                None
            }
        }
    }
);

#[cfg(target_os = "macos")]
impl SatzChildUIDelegate {
    fn new(
        app: AppHandle,
        tab_id: String,
        inner: Option<objc2::rc::Retained<objc2::runtime::ProtocolObject<dyn SatzWKUIDelegate>>>,
        mtm: objc2_foundation::MainThreadMarker,
    ) -> objc2::rc::Retained<Self> {
        let alloc = mtm
            .alloc::<SatzChildUIDelegate>()
            .set_ivars(SatzChildUIDelegateIvars { app, tab_id, inner });
        unsafe { objc2::msg_send![super(alloc), init] }
    }
}

#[cfg(target_os = "macos")]
thread_local! {
    static MACOS_UI_DELEGATES: std::cell::RefCell<HashMap<String, objc2::rc::Retained<SatzChildUIDelegate>>> =
        std::cell::RefCell::new(HashMap::new());
    static MACOS_MEDIA_HANDLERS: std::cell::RefCell<
        HashMap<String, block2::RcBlock<dyn Fn(objc2_web_kit::WKPermissionDecision)>>,
    > = std::cell::RefCell::new(HashMap::new());
}

#[cfg(target_os = "macos")]
fn next_media_prompt_id() -> String {
    use std::sync::atomic::{AtomicU64, Ordering};
    static COUNTER: AtomicU64 = AtomicU64::new(1);
    let seq = COUNTER.fetch_add(1, Ordering::Relaxed);
    format!("mperm-{}", seq)
}

#[cfg(target_os = "macos")]
fn enqueue_macos_media_permission_prompt(
    app: &AppHandle,
    tab_id: &str,
    origin: &str,
    kind: MediaCaptureKind,
    handler_block: block2::RcBlock<dyn Fn(objc2_web_kit::WKPermissionDecision)>,
) {
    let handler_id = next_media_prompt_id();
    MACOS_MEDIA_HANDLERS.with(|cell| {
        cell.borrow_mut().insert(handler_id.clone(), handler_block);
    });

    if !enqueue_tab_permission_prompt_group(app, tab_id, origin, kind, handler_id.clone()) {
        MACOS_MEDIA_HANDLERS.with(|cell| {
            if let Some(h) = cell.borrow_mut().remove(&handler_id) {
                h.call((objc2_web_kit::WKPermissionDecision::Deny,));
            }
        });
    }
}

#[cfg(target_os = "macos")]
fn resolve_macos_media_handlers_on_main(
    app: &AppHandle,
    handler_ids: Vec<String>,
    allow: bool,
) {
    if handler_ids.is_empty() {
        return;
    }
    let decision = if allow {
        objc2_web_kit::WKPermissionDecision::Grant
    } else {
        objc2_web_kit::WKPermissionDecision::Deny
    };
    let dispatch = move || {
        MACOS_MEDIA_HANDLERS.with(|cell| {
            let mut map = cell.borrow_mut();
            for hid in handler_ids {
                if let Some(block) = map.remove(&hid) {
                    block.call((decision,));
                }
            }
        });
    };
    if objc2_foundation::MainThreadMarker::new().is_some() {
        dispatch();
    } else {
        let _ = app.run_on_main_thread(dispatch);
    }
}

#[cfg(target_os = "macos")]
fn cleanup_macos_media_tab_state(app: &AppHandle, tab_id: &str, pending_ids: Vec<String>) {
    resolve_macos_media_handlers_on_main(app, pending_ids, false);
    let tid = tab_id.to_string();
    let drop_delegate = move || {
        MACOS_UI_DELEGATES.with(|cell| {
            cell.borrow_mut().remove(&tid);
        });
    };
    if objc2_foundation::MainThreadMarker::new().is_some() {
        drop_delegate();
    } else {
        let _ = app.run_on_main_thread(drop_delegate);
    }
}

#[cfg(target_os = "macos")]
fn attach_macos_media_ui_delegate(app: &AppHandle, child_wv: &tauri::Webview, tab_id: &str) {
    let app_clone = app.clone();
    let tid = tab_id.to_string();
    let _ = child_wv.with_webview(move |platform_wv| {
        let Some(mtm) = objc2_foundation::MainThreadMarker::new() else {
            return;
        };
        unsafe {
            let wk_ptr = platform_wv.inner() as *const objc2_web_kit::WKWebView;
            if wk_ptr.is_null() {
                return;
            }
            let wk = &*wk_ptr;
            let prev = wk.UIDelegate();
            let delegate = SatzChildUIDelegate::new(app_clone, tid.clone(), prev, mtm);
            let proto = objc2::runtime::ProtocolObject::from_ref(&*delegate);
            wk.setUIDelegate(Some(proto));
            MACOS_UI_DELEGATES.with(|cell| {
                cell.borrow_mut().insert(tid, delegate);
            });
        }
    });
}

#[cfg(target_os = "macos")]
struct SatzTabUrlObserverIvars {
    app: AppHandle,
    tab_id: String,
}

// v0.41: WKWebView `URL` / `loading` key-value observer for same-document (SPA) navigations.
#[cfg(target_os = "macos")]
objc2::define_class!(
    #[unsafe(super(objc2::runtime::NSObject))]
    #[name = "SatzTabUrlObserver"]
    #[thread_kind = objc2::MainThreadOnly]
    #[ivars = SatzTabUrlObserverIvars]
    struct SatzTabUrlObserver;

    unsafe impl SatzNSObjectProtocol for SatzTabUrlObserver {}

    impl SatzTabUrlObserver {
        #[unsafe(method(observeValueForKeyPath:ofObject:change:context:))]
        fn observe_value_for_key_path(
            &self,
            key_path: *mut objc2_foundation::NSString,
            object: *mut objc2::runtime::AnyObject,
            _change: *mut objc2::runtime::AnyObject,
            _context: *mut std::ffi::c_void,
        ) {
            use objc2::DeclaredClass;
            if key_path.is_null() || object.is_null() {
                return;
            }
            unsafe {
                let kp = (*key_path).to_string();
                let wk = &*(object as *const objc2_web_kit::WKWebView);
                let ivars = self.ivars();
                handle_macos_url_kvo(&ivars.app, &ivars.tab_id, &kp, wk);
            }
        }
    }
);

#[cfg(target_os = "macos")]
impl SatzTabUrlObserver {
    fn new(
        app: AppHandle,
        tab_id: String,
        mtm: objc2_foundation::MainThreadMarker,
    ) -> objc2::rc::Retained<Self> {
        let alloc = mtm
            .alloc::<SatzTabUrlObserver>()
            .set_ivars(SatzTabUrlObserverIvars { app, tab_id });
        unsafe { objc2::msg_send![super(alloc), init] }
    }
}

#[cfg(target_os = "macos")]
const MACOS_URL_OBSERVED_KEYS: [&str; 2] = ["URL", "loading"];

#[cfg(target_os = "macos")]
thread_local! {
    /// Observer plus the address of the WKWebView it is registered on (main thread only).
    static MACOS_URL_OBSERVERS: std::cell::RefCell<HashMap<String, (objc2::rc::Retained<SatzTabUrlObserver>, usize)>> =
        std::cell::RefCell::new(HashMap::new());
}

#[cfg(target_os = "macos")]
unsafe fn handle_macos_url_kvo(
    app: &AppHandle,
    tab_id: &str,
    key_path: &str,
    wk: &objc2_web_kit::WKWebView,
) {
    let loading = wk.isLoading();
    match key_path {
        "loading" => {
            if loading {
                if let Some(hs) = app.try_state::<crate::history::HistoryState>() {
                    if let Ok(mut spa) = hs.spa.lock() {
                        spa.note_load_begin(tab_id);
                    }
                }
            }
        }
        "URL" => {
            // A URL change while a provisional/full load is running belongs to on_page_load.
            if !loading {
                if let Some(url) = wk.URL().and_then(|u| u.absoluteString()) {
                    note_spa_url_change(app, tab_id, &url.to_string());
                }
            }
        }
        _ => {}
    }
}

#[cfg(target_os = "macos")]
fn attach_macos_url_observer(app: &AppHandle, child_wv: &tauri::Webview, tab_id: &str) {
    let app_c = app.clone();
    let tid = tab_id.to_string();
    let _ = child_wv.with_webview(move |platform_wv| {
        let Some(mtm) = objc2_foundation::MainThreadMarker::new() else {
            return;
        };
        unsafe {
            let wk_ptr = platform_wv.inner() as *const objc2_web_kit::WKWebView;
            if wk_ptr.is_null() {
                return;
            }
            let wk = &*wk_ptr;
            let observer = SatzTabUrlObserver::new(app_c, tid.clone(), mtm);
            for key in MACOS_URL_OBSERVED_KEYS {
                let k = objc2_foundation::NSString::from_str(key);
                let _: () = objc2::msg_send![
                    wk,
                    addObserver: &*observer,
                    forKeyPath: &*k,
                    options: 0usize,
                    context: std::ptr::null_mut::<std::ffi::c_void>()
                ];
            }
            MACOS_URL_OBSERVERS.with(|cell| {
                if let Some(old) = cell.borrow_mut().insert(tid, (observer, wk_ptr as usize)) {
                    // Possibly still registered on a webview that was never torn down: never free it.
                    std::mem::forget(old);
                }
            });
        }
    });
}

/// Unregisters the KVO observer before the WKWebView is unloaded (main thread).
#[cfg(target_os = "macos")]
unsafe fn detach_macos_url_observer(tab_id: &str, wk: &objc2_web_kit::WKWebView) {
    let entry = MACOS_URL_OBSERVERS.with(|cell| cell.borrow_mut().remove(tab_id));
    if let Some((observer, ptr)) = entry {
        if ptr == wk as *const objc2_web_kit::WKWebView as usize {
            for key in MACOS_URL_OBSERVED_KEYS {
                let k = objc2_foundation::NSString::from_str(key);
                let _: () = objc2::msg_send![wk, removeObserver: &*observer, forKeyPath: &*k];
            }
        } else {
            std::mem::forget(observer);
        }
    }
}

#[cfg(any(target_os = "macos", test))]
pub fn macos_safari_ua_application_name_from(ua: &str) -> &str {
    ua.rsplit(") ")
        .next()
        .filter(|s| s.contains("Safari/"))
        .unwrap_or("Version/27.2 Safari/605.1.15")
}

#[cfg(target_os = "macos")]
fn build_macos_tab_wk_config(
    app: AppHandle,
    tab_id: String,
    ephemeral: bool,
    mtm: objc2_foundation::MainThreadMarker,
) -> SendableWkConfig {
    use objc2_foundation::{NSObjectProtocol, NSString};
    use objc2_web_kit::{WKAudiovisualMediaTypes, WKWebViewConfiguration, WKWebsiteDataStore};

    let config = unsafe { WKWebViewConfiguration::new(mtm) };
    // Allow incoming WebRTC call streams to play audio/video immediately and let pages open auth/call popups.
    unsafe {
        if ephemeral {
            let store = WKWebsiteDataStore::nonPersistentDataStore(mtm);
            config.setWebsiteDataStore(&store);
        }
        config.setMediaTypesRequiringUserActionForPlayback(WKAudiovisualMediaTypes::None);
        // Set applicationNameForUserAgent on configuration so native OAuth/media popups keep Safari UA tokens.
        if config.respondsToSelector(objc2::sel!(setApplicationNameForUserAgent:)) {
            let app_ua = macos_safari_ua_application_name_from(default_browser_user_agent());
            config.setApplicationNameForUserAgent(Some(&NSString::from_str(app_ua)));
        }
    }
    let prefs = unsafe { config.preferences() };
    unsafe {
        prefs.setJavaScriptCanOpenWindowsAutomatically(true);
    }
    if prefs.respondsToSelector(objc2::sel!(setElementFullscreenEnabled:)) {
        unsafe {
            prefs.setElementFullscreenEnabled(true);
        }
    }
    let notifications_enabled = app
        .try_state::<NotificationHub>()
        .is_some_and(|h| h.is_feature_enabled());
    let handler = SatzAudioScriptHandler::new(app, tab_id, mtm);
    let proto_handler = objc2::runtime::ProtocolObject::from_ref(&*handler);
    let ucc = unsafe { config.userContentController() };
    let bg_world = unsafe {
        objc2_web_kit::WKContentWorld::worldWithName(&NSString::from_str("satz-bg"), mtm)
    };
    let bg_script = unsafe {
        objc2_web_kit::WKUserScript::initWithSource_injectionTime_forMainFrameOnly_inContentWorld(
            mtm.alloc::<objc2_web_kit::WKUserScript>(),
            &NSString::from_str(child_tab_bg_link_only_script()),
            objc2_web_kit::WKUserScriptInjectionTime::AtDocumentStart,
            true,
            &bg_world,
        )
    };
    let cred_world = unsafe {
        objc2_web_kit::WKContentWorld::worldWithName(&NSString::from_str("satz-cred"), mtm)
    };
    let cred_script = unsafe {
        objc2_web_kit::WKUserScript::initWithSource_injectionTime_forMainFrameOnly_inContentWorld(
            mtm.alloc::<objc2_web_kit::WKUserScript>(),
            &NSString::from_str(child_tab_credential_capture_js()),
            objc2_web_kit::WKUserScriptInjectionTime::AtDocumentEnd,
            false,
            &cred_world,
        )
    };
    unsafe {
        ucc.addScriptMessageHandler_name(proto_handler, &NSString::from_str("satzAudio"));
        ucc.addScriptMessageHandler_contentWorld_name(
            proto_handler,
            &bg_world,
            &NSString::from_str("satzBg"),
        );
        ucc.addUserScript(&bg_script);
        ucc.addScriptMessageHandler_contentWorld_name(
            proto_handler,
            &cred_world,
            &NSString::from_str("satzCred"),
        );
        ucc.addUserScript(&cred_script);
        if notifications_enabled {
            let page_world = objc2_web_kit::WKContentWorld::pageWorld(mtm);
            let notify_script = objc2_web_kit::WKUserScript::initWithSource_injectionTime_forMainFrameOnly_inContentWorld(
                mtm.alloc::<objc2_web_kit::WKUserScript>(),
                &NSString::from_str(child_tab_notification_shim_js()),
                objc2_web_kit::WKUserScriptInjectionTime::AtDocumentStart,
                false,
                &page_world,
            );
            ucc.addScriptMessageHandler_contentWorld_name(
                proto_handler,
                &page_world,
                &NSString::from_str("satzNotify"),
            );
            ucc.addUserScript(&notify_script);
        }
    }
    SendableWkConfig(config)
}

#[cfg(target_os = "macos")]
fn create_macos_tab_webview_configuration_with_mode(
    app: &AppHandle,
    tab_id: &str,
    ephemeral: bool,
) -> Option<objc2::rc::Retained<objc2_web_kit::WKWebViewConfiguration>> {
    let app_clone = app.clone();
    let tid = tab_id.to_string();
    if let Some(mtm) = objc2_foundation::MainThreadMarker::new() {
        return Some(build_macos_tab_wk_config(app_clone, tid, ephemeral, mtm).0);
    }
    let (tx, rx) = std::sync::mpsc::sync_channel::<Option<SendableWkConfig>>(1);
    if app
        .run_on_main_thread(move || {
            let cfg = objc2_foundation::MainThreadMarker::new()
                .map(|mtm| build_macos_tab_wk_config(app_clone, tid, ephemeral, mtm));
            let _ = tx.send(cfg);
        })
        .is_err()
    {
        return None;
    }
    rx.recv_timeout(Duration::from_secs(2))
        .ok()
        .flatten()
        .map(|wrapped| wrapped.0)
}

fn build_child_tab_webview_builder_with_mode(
    app: &AppHandle,
    tab_id: &str,
    label: &str,
    parsed_url: Url,
    emit_page_events: bool,
    ephemeral: bool,
) -> WebviewBuilder<tauri::Wry> {
    let tid_load = tab_id.to_string();
    let tid_title = tab_id.to_string();
    let tid_nw = tab_id.to_string();
    let app_load = app.clone();
    let app_title = app.clone();
    let app_nw = app.clone();

    // v0.41: remember per-webview recording mode (private webviews never record history).
    if let Some(hs) = app.try_state::<crate::history::HistoryState>() {
        hs.set_mode(
            tab_id,
            crate::history::TabWebviewMode {
                incognito: ephemeral,
                page_events: emit_page_events,
            },
        );
    }

    let builder = WebviewBuilder::new(label, WebviewUrl::External(parsed_url)).incognito(ephemeral);
    // Keep WebView2's native evergreen UA on Windows so User-Agent stays aligned with Sec-CH-UA;
    // WKWebView on macOS omits Version/Safari tokens by default and requires the desktop UA.
    #[cfg(not(windows))]
    let builder = builder.user_agent(default_browser_user_agent());
    #[cfg(target_os = "macos")]
    let builder = if let Some(wk_config) =
        create_macos_tab_webview_configuration_with_mode(app, tab_id, ephemeral)
    {
        builder.with_webview_configuration(wk_config)
    } else {
        builder
    };

    #[cfg(not(target_os = "macos"))]
    let builder = builder
        .initialization_script(child_tab_credential_capture_js())
        .initialization_script(child_tab_bg_open_script());

    let builder = builder
        .focused(false)
        // Throttle rather than suspend hidden tabs on macOS 14+ so FairPlay/HLS and audio tabs survive tab switches.
        .background_throttling(tauri::utils::config::BackgroundThrottlingPolicy::Throttle);
    #[cfg(target_os = "macos")]
    let builder = builder.initialization_script_for_all_frames(child_tab_audio_monitor_script());

    builder
        .on_new_window(move |url, features| {
            let has_window_features =
                features.size().is_some() || features.position().is_some();
            let url_str = url.to_string();
            let (is_bg, has_user_gesture) = app_nw
                .try_state::<WebviewManagerState>()
                .map(|st| {
                    let bg = st.consume_bg_open_if_recent(&tid_nw, &url_str);
                    let gest = bg || st.consume_recent_user_gesture(&tid_nw);
                    (bg, gest)
                })
                .unwrap_or((false, false));
            if !has_user_gesture {
                return tauri::webview::NewWindowResponse::Deny;
            }
            if is_native_popup_request(&url, has_window_features, is_bg, has_user_gesture) {
                #[cfg(windows)]
                {
                    use std::sync::atomic::{AtomicU64, Ordering};
                    static POPUP_WINDOW_SEQ: AtomicU64 = AtomicU64::new(1);
                    let seq = POPUP_WINDOW_SEQ.fetch_add(1, Ordering::Relaxed);
                    let popup_label = format!("satz-popup-{}", seq);
                    let opener_url = app_nw
                        .try_state::<WebviewManagerState>()
                        .and_then(|st| st.tab_urls.lock().ok().and_then(|m| m.get(&tid_nw).cloned()));
                    let popup_title = format_popup_origin_title(&url, opener_url.as_deref());
                    if let Ok(popup_win) = tauri::WebviewWindowBuilder::new(
                        &app_nw,
                        &popup_label,
                        WebviewUrl::External(url.clone()),
                    )
                    .title(&popup_title)
                    .window_features(features)
                    .build()
                    {
                        return tauri::webview::NewWindowResponse::Create { window: popup_win };
                    }
                    return tauri::webview::NewWindowResponse::Deny;
                }
                #[cfg(not(windows))]
                {
                    return tauri::webview::NewWindowResponse::Allow;
                }
            }
            #[cfg(windows)]
            let _ = features;
            if url.scheme() == "http" || url.scheme() == "https" {
                let _ = app_nw.emit(
                    "tab-new-window-requested",
                    TabNewWindowPayload {
                        source_tab_id: tid_nw.clone(),
                        url: url_str,
                        background: is_bg,
                    },
                );
            }
            tauri::webview::NewWindowResponse::Deny
        })
        .on_page_load(move |wv, payload| {
            let url_str = payload.url().to_string();
            let is_closing = app_load
                .try_state::<WebviewManagerState>()
                .is_some_and(|st| st.is_tab_closing(&tid_load));
            if should_skip_webview_load_event(&url_str, is_closing) {
                return;
            }
            let ev_type = match payload.event() {
                PageLoadEvent::Started => "load_started",
                PageLoadEvent::Finished => "load_finished",
            };

            if let Some(wv_state) = app_load.try_state::<WebviewManagerState>() {
                wv_state
                    .tab_urls
                    .lock()
                    .unwrap()
                    .insert(tid_load.clone(), url_str.clone());
            }

            let load_origin_opt = normalize_notification_origin(&url_str);
            if payload.event() == PageLoadEvent::Started {
                clear_tab_notifications_on_navigation(
                    &app_load,
                    &tid_load,
                    load_origin_opt.as_deref(),
                );
            }
            if let Some(origin) = load_origin_opt.as_deref() {
                sync_permission_to_single_tab(&app_load, &tid_load, origin);
            }

            #[cfg(target_os = "macos")]
            if payload.event() == PageLoadEvent::Started {
                if let Some(wv_state) = app_load.try_state::<WebviewManagerState>() {
                    wv_state.clear_macos_audio_frames(&tid_load);
                }
                set_tab_audio_state(&app_load, &tid_load, false);
            }

            if payload.event() == PageLoadEvent::Started {
                // A full-document load owns this navigation: drop any pending SPA candidate.
                if let Some(hs) = app_load.try_state::<crate::history::HistoryState>() {
                    if let Ok(mut spa) = hs.spa.lock() {
                        spa.note_load_begin(&tid_load);
                    }
                }
            }

            if payload.event() == PageLoadEvent::Finished {
                if let Some(db) = app_load.try_state::<DbState>() {
                    let _ = db.record_tab_navigation_or_title(
                        &tid_load,
                        Some(&url_str),
                        None,
                    );
                }
                record_history_visit_on_load_finished(&app_load, &wv, &tid_load, &url_str, ephemeral);
                if !url_str.starts_with("satzmail://") {
                    trigger_dom_capture_and_ingest(
                        app_load.clone(),
                        wv.clone(),
                        tid_load.clone(),
                        url_str.clone(),
                    );
                    if emit_page_events {
                        let app_delayed = app_load.clone();
                        let wv_delayed = wv.clone();
                        let tid_delayed = tid_load.clone();
                        let url_delayed = url_str.clone();
                        std::thread::spawn(move || {
                            std::thread::sleep(Duration::from_millis(1800));
                            trigger_dom_capture_and_ingest(
                                app_delayed,
                                wv_delayed,
                                tid_delayed,
                                url_delayed,
                            );
                        });
                    }
                }
            }

            if emit_page_events {
                let _ = app_load.emit(
                    "tab-page-event",
                    TabPageEventPayload {
                        tab_id: tid_load.clone(),
                        event_type: ev_type.to_string(),
                        url: Some(url_str),
                        title: None,
                        has_password_field: None,
                        favicon_url: None,
                    },
                );
            }
        })
        .on_document_title_changed(move |wv, title| {
            let current_url = wv.url().ok().map(|u| u.to_string());
            let cur_u = current_url.clone().unwrap_or_default();
            let is_closing = app_title
                .try_state::<WebviewManagerState>()
                .is_some_and(|st| st.is_tab_closing(&tid_title));
            if should_skip_webview_load_event(&cur_u, is_closing) {
                return;
            }
            if let Some(db) = app_title.try_state::<DbState>() {
                let _ = db.record_tab_navigation_or_title(
                    &tid_title,
                    current_url.as_deref(),
                    Some(&title),
                );
            }
            // v0.41: `/history/title`, debounced 2 s per tab; never creates a visit.
            if !ephemeral {
                crate::history::schedule_history_title(&app_title, &tid_title, &cur_u, &title);
            }
            if !cur_u.starts_with("satzmail://") {
                trigger_dom_capture_and_ingest(
                    app_title.clone(),
                    wv.clone(),
                    tid_title.clone(),
                    cur_u,
                );
            }
            if emit_page_events {
                let _ = app_title.emit(
                    "tab-page-event",
                    TabPageEventPayload {
                        tab_id: tid_title.clone(),
                        event_type: "title_changed".to_string(),
                        url: current_url,
                        title: Some(title),
                        has_password_field: None,
                        favicon_url: None,
                    },
                );
            }
        })
}

/// Shell shortcut for a WebView2 key-down (VirtualKey + modifier state), or None to leave the key to the page.
/// Pure so the map is unit-tested on every OS; only the WebView2 event handler calls it at runtime.
pub fn webview2_shortcut_for(key: u32, ctrl: bool, shift: bool, alt: bool) -> Option<&'static str> {
    const VK_F3: u32 = 0x72;
    if alt {
        if ctrl && !shift && key == 0x4C {
            return Some("lock_satz"); // Ctrl+Alt+L
        }
        if ctrl && !shift && key == 0x4E {
            return Some("new_note"); // Ctrl+Alt+N
        }
        return None;
    }
    if !ctrl {
        return match (key, shift) {
            (VK_F3, false) => Some("find_next"),     // F3
            (VK_F3, true) => Some("find_previous"),  // Shift+F3
            _ => None,
        };
    }
    match (key, shift) {
        (0x4C, true) => Some("fill_login"),           // Ctrl+Shift+L
        (0x57, true) => Some("archive_conversation"), // Ctrl+Shift+W
        (0x47, true) => Some("find_previous"),        // Ctrl+Shift+G
        (0x42, true) => Some("toggle_brain"),         // Ctrl+Shift+B (leave Ctrl+B for editors)
        (0x4E, false) => Some("new_conversation"),    // Ctrl+N
        (0x4B, false) => Some("filter_conversations"), // Ctrl+K
        (0x54, false) => Some("new_tab"),             // Ctrl+T
        (0x57, false) => Some("close_tab"),           // Ctrl+W
        (0x4C, false) => Some("focus_address"),       // Ctrl+L
        (0x4A, false) => Some("toggle_agent_rail"),   // Ctrl+J
        (0x4D, false) => Some("toggle_compare"),      // Ctrl+M
        (0x44, false) => Some("bookmark_current"),    // Ctrl+D
        (0x46, false) => Some("find_in_page"),        // Ctrl+F (WebView2 shows no find UI of its own)
        (0x47, false) => Some("find_next"),           // Ctrl+G
        (0x31, false) => Some("tab_chat"),            // Ctrl+1
        (0x32, false) => Some("tab_2"),
        (0x33, false) => Some("tab_3"),
        (0x34, false) => Some("tab_4"),
        (0x35, false) => Some("tab_5"),
        (0x36, false) => Some("tab_6"),
        (0x37, false) => Some("tab_7"),
        (0x38, false) => Some("tab_8"),
        (0x39, false) => Some("tab_9"),
        _ => None, // Leave Ctrl+B/C/V/U/P/X/A/Z to WebView2 and page editors
    }
}

pub fn should_focus_main_for_shortcut(action: &str) -> bool {
    matches!(
        action,
        "find_in_page"
            | "focus_address"
            | "filter_conversations"
            | "new_conversation"
            | "new_tab"
            | "open_home"
            | "toggle_brain"
            | "tab_chat"
            | "lock_satz"
            | "new_note"
    )
}

pub fn hide_all_tab_webviews(app: &AppHandle) {
    if let Some(st) = app.try_state::<WebviewManagerState>() {
        let fs_opt = st.fullscreen_tab.lock().unwrap().take();
        if let Some((fs_tid, prev_fs)) = fs_opt {
            if let Some(window) = app.get_window("main") {
                if let Some(fs_wv) = app.get_webview(&tab_webview_label(&fs_tid)) {
                    let _ = fs_wv.eval(
                        "if (document.fullscreenElement) { document.exitFullscreen().catch(() => {}); }",
                    );
                }
                restore_window_fullscreen_and_emit(app, &window, &fs_tid, prev_fs);
            }
        }
        st.visible_tabs.lock().unwrap().clear();
    }
    if let Some(window) = app.get_window("main") {
        for wv in window.webviews() {
            if wv.label().starts_with("tab-") {
                let _ = wv.hide();
            }
        }
    }
    if let Some(main_wv) = app.get_webview("main") {
        let _ = main_wv.set_focus();
    }
    if let Some(st) = app.try_state::<WebviewManagerState>() {
        flush_dwell_transition(app, &st, 0.0);
    }
}

pub fn close_all_native_popups(app: &AppHandle) -> usize {
    let mut closed = 0usize;
    for (label, win) in app.webview_windows() {
        if label.starts_with("satz-popup-") && win.close().is_ok() {
            closed += 1;
        }
    }
    #[cfg(target_os = "macos")]
    {
        let main_ptr_val = app
            .get_window("main")
            .and_then(|w| w.ns_window().ok())
            .map(|p| p as usize)
            .unwrap_or(0);
        let _ = app.run_on_main_thread(move || unsafe {
            use objc2::runtime::{AnyClass, AnyObject, Bool};
            use objc2::msg_send;
            let Some(ns_app_cls) = AnyClass::get(c"NSApplication") else {
                return;
            };
            let shared_app: *mut AnyObject = msg_send![ns_app_cls, sharedApplication];
            if shared_app.is_null() {
                return;
            }
            let wins: *mut AnyObject = msg_send![shared_app, windows];
            if wins.is_null() {
                return;
            }
            let panel_cls = AnyClass::get(c"NSPanel");
            let count: usize = msg_send![wins, count];
            let mut to_close: Vec<*mut AnyObject> = Vec::new();
            for i in 0..count {
                let w: *mut AnyObject = msg_send![wins, objectAtIndex: i];
                if w.is_null() || (main_ptr_val != 0 && (w as usize) == main_ptr_val) {
                    continue;
                }
                if let Some(p_cls) = panel_cls {
                    let is_panel: Bool = msg_send![w, isKindOfClass: p_cls];
                    if is_panel.as_bool() {
                        continue;
                    }
                }
                let is_vis: Bool = msg_send![w, isVisible];
                let can_main: Bool = msg_send![w, canBecomeMainWindow];
                if is_vis.as_bool() && can_main.as_bool() {
                    to_close.push(w);
                }
            }
            for w in to_close {
                let _: () = msg_send![w, close];
            }
        });
    }
    closed
}

pub fn focus_webview_impl(app: &AppHandle, target: Option<&str>) -> Result<(), String> {
    let label = match target.map(str::trim).filter(|s| !s.is_empty() && *s != "main") {
        Some(tab_id) => tab_webview_label(tab_id),
        None => "main".to_string(),
    };
    if let Some(wv) = app.get_webview(&label) {
        let _ = wv.set_focus();
    }
    Ok(())
}

#[cfg(windows)]
unsafe fn register_webview2_permissions(
    app: AppHandle,
    tab_id: Option<String>,
    core_wv: &webview2_com::Microsoft::Web::WebView2::Win32::ICoreWebView2,
    is_main_wv: bool,
) {
    use webview2_com::Microsoft::Web::WebView2::Win32::{
        ICoreWebView2PermissionRequestedEventArgs2, COREWEBVIEW2_PERMISSION_KIND_CLIPBOARD_READ,
        COREWEBVIEW2_PERMISSION_KIND_NOTIFICATIONS, COREWEBVIEW2_PERMISSION_STATE_ALLOW,
        COREWEBVIEW2_PERMISSION_STATE_DENY,
    };
    use webview2_com::{take_pwstr, PermissionRequestedEventHandler};
    use windows::core::{Interface, PWSTR};

    let perm_handler = PermissionRequestedEventHandler::create(Box::new(move |sender, args| {
        let Some(args) = args else {
            return Ok(());
        };
        let mut kind = Default::default();
        if args.PermissionKind(&mut kind).is_err() {
            return Ok(());
        }
        if kind == COREWEBVIEW2_PERMISSION_KIND_CLIPBOARD_READ {
            if let Ok(args2) = args.cast::<ICoreWebView2PermissionRequestedEventArgs2>() {
                let _ = args2.SetHandled(true);
            }
            if is_main_wv {
                let _ = args.SetState(COREWEBVIEW2_PERMISSION_STATE_ALLOW);
                return Ok(());
            }
            let Some(tid) = tab_id.clone() else {
                let _ = args.SetState(COREWEBVIEW2_PERMISSION_STATE_DENY);
                return Ok(());
            };
            let mut uri_ptr = PWSTR::null();
            let raw_uri = if args.Uri(&mut uri_ptr).is_ok() {
                take_pwstr(uri_ptr)
            } else {
                String::new()
            };
            let frame_origin = canonicalize_origin_from_url(&raw_uri);
            let top_origin = sender
                .as_ref()
                .and_then(|s| {
                    let mut p = PWSTR::null();
                    s.Source(&mut p).ok().map(|_| take_pwstr(p))
                })
                .and_then(|u| canonicalize_origin_from_url(&u))
                .or_else(|| resolve_tab_top_url(&app, &tid).and_then(|u| canonicalize_origin_from_url(&u)));
            let mut ui_bool = windows::core::BOOL(0);
            let user_initiated = args.IsUserInitiated(&mut ui_bool).is_ok() && ui_bool.as_bool();
            let remembered = top_origin
                .as_deref()
                .and_then(|orig| {
                    app.try_state::<DbState>()
                        .and_then(|db| db.get_site_permission(orig, "clipboard_read").ok())
                })
                .unwrap_or_else(|| "ask".to_string());
            match decide_clipboard_read_permission(
                top_origin.as_deref(),
                frame_origin.as_deref(),
                frame_origin.as_deref(),
                user_initiated,
                &remembered,
            ) {
                MediaPermissionOutcome::Grant => {
                    let _ = args.SetState(COREWEBVIEW2_PERMISSION_STATE_ALLOW);
                }
                MediaPermissionOutcome::Deny => {
                    let _ = args.SetState(COREWEBVIEW2_PERMISSION_STATE_DENY);
                }
                MediaPermissionOutcome::Prompt => {
                    let Some(orig) = top_origin else {
                        let _ = args.SetState(COREWEBVIEW2_PERMISSION_STATE_DENY);
                        return Ok(());
                    };
                    if let Ok(deferral) = args.GetDeferral() {
                        let request_id = next_native_perm_req_id();
                        win_notif_store::insert_pending_perm(
                            request_id.clone(),
                            tid.clone(),
                            orig.clone(),
                            args.clone(),
                            deferral,
                        );
                        if !enqueue_tab_permission_prompt_group(
                            &app,
                            &tid,
                            &orig,
                            MediaCaptureKind::ClipboardRead,
                            request_id.clone(),
                        ) {
                            win_notif_store::resolve_pending_perm_ids(&[request_id], false);
                        }
                    } else {
                        let _ = args.SetState(COREWEBVIEW2_PERMISSION_STATE_DENY);
                    }
                }
            }
            return Ok(());
        }
        if kind == COREWEBVIEW2_PERMISSION_KIND_NOTIFICATIONS {
            if let Ok(args2) = args.cast::<ICoreWebView2PermissionRequestedEventArgs2>() {
                let _ = args2.SetHandled(true);
            }
            if is_main_wv {
                let _ = args.SetState(COREWEBVIEW2_PERMISSION_STATE_DENY);
                return Ok(());
            }
            let Some(tid) = tab_id.clone() else {
                let _ = args.SetState(COREWEBVIEW2_PERMISSION_STATE_DENY);
                return Ok(());
            };
            let mut uri_ptr = PWSTR::null();
            let raw_uri = if args.Uri(&mut uri_ptr).is_ok() {
                take_pwstr(uri_ptr)
            } else {
                String::new()
            };
            let origin_opt = normalize_notification_origin(&raw_uri);
            let top_origin = sender
                .as_ref()
                .and_then(|s| {
                    let mut p = PWSTR::null();
                    s.Source(&mut p).ok().map(|_| take_pwstr(p))
                })
                .and_then(|u| normalize_notification_origin(&u))
                .or_else(|| resolve_tab_top_origin(&app, &tid));
            let is_same_origin = origin_opt
                .as_ref()
                .is_some_and(|o| top_origin.as_deref() == Some(o.as_str()));

            let mut ui_bool = windows::core::BOOL(0);
            let user_initiated = args.IsUserInitiated(&mut ui_bool).is_ok() && ui_bool.as_bool();

            let (feature_enabled, master_enabled, stored_perm, session_dismissed) =
                query_notification_perm_inputs(&app, &tid, origin_opt.as_deref());
            let decision = compute_permission_decision(
                feature_enabled,
                master_enabled,
                origin_opt.is_some(),
                is_same_origin,
                &stored_perm,
                user_initiated,
                session_dismissed,
            );

            match decision {
                NotificationPermissionDecision::AllowImmediate => {
                    if let Some(hub) = app.try_state::<NotificationHub>() {
                        hub.record_permission_decision("allow_cached", user_initiated);
                    }
                    let _ = args.SetState(COREWEBVIEW2_PERMISSION_STATE_ALLOW);
                }
                NotificationPermissionDecision::DenyQuiet => {
                    let _ = args.SetState(COREWEBVIEW2_PERMISSION_STATE_DENY);
                }
                NotificationPermissionDecision::DenyQuietNoGesture => {
                    let _ = args.SetState(COREWEBVIEW2_PERMISSION_STATE_DENY);
                    if let Some(orig) = origin_opt.as_deref() {
                        emit_quiet_permission_chip(&app, &tid, orig, session_dismissed, user_initiated);
                    }
                }
                NotificationPermissionDecision::DeferAndPrompt => {
                    let Some(orig) = origin_opt else {
                        let _ = args.SetState(COREWEBVIEW2_PERMISSION_STATE_DENY);
                        return Ok(());
                    };
                    if let Ok(deferral) = args.GetDeferral() {
                        let request_id = next_native_perm_req_id();
                        win_notif_store::insert_pending_perm(
                            request_id.clone(),
                            tid.clone(),
                            orig.clone(),
                            args.clone(),
                            deferral,
                        );
                        queue_permission_prompt_to_ui(
                            &app,
                            request_id,
                            &tid,
                            &orig,
                            None,
                            None,
                            user_initiated,
                            "windows",
                        );
                    } else {
                        let _ = args.SetState(COREWEBVIEW2_PERMISSION_STATE_DENY);
                    }
                }
            }
        }
        Ok(())
    }));
    let mut perm_token: i64 = 0;
    let _ = core_wv.add_PermissionRequested(&perm_handler, &mut perm_token);
}

#[cfg(windows)]
unsafe fn register_webview2_notifications(
    app: &AppHandle,
    tab_id: &str,
    core_wv: &webview2_com::Microsoft::Web::WebView2::Win32::ICoreWebView2,
) {
    use webview2_com::Microsoft::Web::WebView2::Win32::ICoreWebView2_24;
    use webview2_com::{
        take_pwstr, NotificationCloseRequestedEventHandler, NotificationReceivedEventHandler,
    };
    use windows::core::{Interface, PWSTR};

    let Ok(core_wv24) = core_wv.cast::<ICoreWebView2_24>() else {
        return;
    };
    let app_n = app.clone();
    let tid_n = tab_id.to_string();
    let handler = NotificationReceivedEventHandler::create(Box::new(move |sender, args| {
        let Some(args) = args else {
            return Ok(());
        };
        let _ = args.SetHandled(true);

        let enabled = app_n
            .try_state::<NotificationHub>()
            .is_some_and(|h| h.is_feature_enabled());
        if !enabled {
            return Ok(());
        }

        let mut origin_ptr = PWSTR::null();
        let sender_raw = if args.SenderOrigin(&mut origin_ptr).is_ok() {
            take_pwstr(origin_ptr)
        } else {
            String::new()
        };
        let origin_opt = normalize_notification_origin(&sender_raw);
        let top_url = sender
            .as_ref()
            .and_then(|s| {
                let mut p = PWSTR::null();
                s.Source(&mut p).ok().map(|_| take_pwstr(p))
            })
            .filter(|u| !u.is_empty())
            .or_else(|| resolve_tab_top_url(&app_n, &tid_n))
            .unwrap_or_default();
        let top_origin = normalize_notification_origin(&top_url);
        let is_same_origin = origin_opt
            .as_ref()
            .is_some_and(|o| top_origin.as_deref() == Some(o.as_str()));

        let Ok(notif) = args.Notification() else {
            return Ok(());
        };
        let mut ptr = PWSTR::null();
        let title = if notif.Title(&mut ptr).is_ok() {
            take_pwstr(ptr)
        } else {
            String::new()
        };
        let mut ptr = PWSTR::null();
        let body = if notif.Body(&mut ptr).is_ok() {
            take_pwstr(ptr)
        } else {
            String::new()
        };
        let mut ptr = PWSTR::null();
        let tag = if notif.Tag(&mut ptr).is_ok() {
            take_pwstr(ptr)
        } else {
            String::new()
        };
        let mut ri = windows::core::BOOL(0);
        let require_interaction = notif.RequiresInteraction(&mut ri).is_ok() && ri.as_bool();
        let mut si = windows::core::BOOL(0);
        let silent = notif.IsSilent(&mut si).is_ok() && si.as_bool();

        let Some(origin) = origin_opt else {
            return Ok(());
        };
        let page_url = if is_same_origin && !top_url.is_empty() {
            top_url
        } else {
            origin.clone()
        };
        let page_nid = next_native_perm_req_id();
        let (is_tab_fs, is_win_focused) = read_tab_focus_and_fs(&app_n, &tid_n);

        if let (Some(hub), Some(db)) = (
            app_n.try_state::<NotificationHub>(),
            app_n.try_state::<DbState>(),
        ) {
            let input = NotificationIngestInput {
                source_kind: "web".to_string(),
                source_id: origin.clone(),
                native_origin: Some(origin),
                conversation_id: None,
                tab_id: Some(tid_n.clone()),
                page_url,
                profile_id: None,
                title,
                body,
                tag,
                require_interaction,
                silent,
                is_tab_fullscreen: is_tab_fs,
                is_window_focused: is_win_focused,
                is_same_origin_frame: is_same_origin,
                page_notif_id: Some(page_nid.clone()),
            };
            if let Ok(IngestOutcome::Accepted { item, .. }) = hub.ingest(&app_n, &db, input) {
                let _ = notif.ReportShown();
                hub.register_active_handle(&item.id, &tid_n);
                win_notif_store::insert_notif(tid_n.clone(), page_nid.clone(), notif.clone());

                let app_close = app_n.clone();
                let tid_close = tid_n.clone();
                let db_id_close = item.id.clone();
                let close_handler = NotificationCloseRequestedEventHandler::create(Box::new(
                    move |_, _| {
                        if let (Some(hub), Some(db)) = (
                            app_close.try_state::<NotificationHub>(),
                            app_close.try_state::<DbState>(),
                        ) {
                            let sink = TauriNotificationSink {
                                app: app_close.clone(),
                            };
                            let activator = TauriNotificationActivator {
                                app: app_close.clone(),
                            };
                            if let Ok(unread) =
                                hub.dismiss_with_adapters(&db, &db_id_close, &sink, &activator)
                            {
                                let _ = app_close.emit(
                                    "notification-dismissed",
                                    serde_json::json!({
                                        "id": db_id_close,
                                        "unread_count": unread,
                                    }),
                                );
                            }
                        }
                        win_notif_store::remove_by_page_id(&tid_close, &page_nid);
                        Ok(())
                    },
                ));
                let mut close_tok: i64 = 0;
                let _ = notif.add_CloseRequested(&close_handler, &mut close_tok);
            }
        }
        Ok(())
    }));
    let mut tok: i64 = 0;
    let _ = core_wv24.add_NotificationReceived(&handler, &mut tok);
}

#[cfg(windows)]
unsafe fn register_webview2_fullscreen_listener<F>(
    core_wv: &webview2_com::Microsoft::Web::WebView2::Win32::ICoreWebView2,
    on_change: F,
) where
    F: Fn(bool) + 'static,
{
    use webview2_com::ContainsFullScreenElementChangedEventHandler;
    let handler = ContainsFullScreenElementChangedEventHandler::create(Box::new(
        move |sender, _args| {
            let Some(core) = sender else {
                return Ok(());
            };
            let mut contains = windows::core::BOOL(0);
            if core.ContainsFullScreenElement(&mut contains).is_ok() {
                on_change(contains.as_bool());
            }
            Ok(())
        },
    ));
    let mut token: i64 = 0;
    let _ = core_wv.add_ContainsFullScreenElementChanged(&handler, &mut token);
}

#[cfg(windows)]
unsafe fn register_webview2_audio_listener<F>(
    core_wv: &webview2_com::Microsoft::Web::WebView2::Win32::ICoreWebView2,
    on_change: F,
) where
    F: Fn(bool) + 'static,
{
    use std::rc::Rc;
    use webview2_com::IsDocumentPlayingAudioChangedEventHandler;
    use webview2_com::Microsoft::Web::WebView2::Win32::ICoreWebView2_8;
    use windows::core::Interface;

    let Ok(core_wv8) = core_wv.cast::<ICoreWebView2_8>() else {
        return;
    };
    let on_change = Rc::new(on_change);
    let mut initial_playing = windows::core::BOOL(0);
    if core_wv8.IsDocumentPlayingAudio(&mut initial_playing).is_ok() && initial_playing.as_bool() {
        on_change(true);
    }
    let cb = Rc::clone(&on_change);
    let handler = IsDocumentPlayingAudioChangedEventHandler::create(Box::new(
        move |sender, _args| {
            let Some(core) = sender else {
                return Ok(());
            };
            if let Ok(wv8) = core.cast::<ICoreWebView2_8>() {
                let mut playing = windows::core::BOOL(0);
                if wv8.IsDocumentPlayingAudio(&mut playing).is_ok() {
                    cb(playing.as_bool());
                }
            }
            Ok(())
        },
    ));
    let mut token: i64 = 0;
    let _ = core_wv8.add_IsDocumentPlayingAudioChanged(&handler, &mut token);
}

#[cfg(windows)]
pub(crate) fn attach_webview_accelerators(app: AppHandle, wv: &tauri::Webview) {
    let is_main_wv = wv.label() == "main";
    let tab_id_opt = (!is_main_wv)
        .then(|| {
            wv.label()
                .strip_prefix("tab-")
                .unwrap_or_default()
                .to_string()
        })
        .filter(|s| !s.is_empty());
    let app_outer = app.clone();
    let _ = wv.with_webview(move |platform_wv| {
        unsafe {
            use std::sync::Arc;
            use webview2_com::AcceleratorKeyPressedEventHandler;
            use webview2_com::Microsoft::Web::WebView2::Win32::{
                COREWEBVIEW2_KEY_EVENT_KIND_KEY_DOWN,
                COREWEBVIEW2_KEY_EVENT_KIND_SYSTEM_KEY_DOWN,
            };

            #[link(name = "user32")]
            extern "system" {
                fn GetKeyState(nVirtKey: i32) -> i16;
            }
            const VK_SHIFT: i32 = 0x10;
            const VK_CONTROL: i32 = 0x11;
            const VK_MENU: i32 = 0x12;

            let app_key = app_outer.clone();
            let controller = platform_wv.controller();
            let handler = AcceleratorKeyPressedEventHandler::create(Box::new(
                move |_controller, args| {
                    if let Some(args) = args {
                        let mut kind = COREWEBVIEW2_KEY_EVENT_KIND_KEY_DOWN;
                        let _ = args.KeyEventKind(&mut kind);
                        if kind == COREWEBVIEW2_KEY_EVENT_KIND_KEY_DOWN
                            || kind == COREWEBVIEW2_KEY_EVENT_KIND_SYSTEM_KEY_DOWN
                        {
                            let ctrl_down = (GetKeyState(VK_CONTROL) as u16 & 0x8000) != 0;
                            let shift_down = (GetKeyState(VK_SHIFT) as u16 & 0x8000) != 0;
                            let alt_down = (GetKeyState(VK_MENU) as u16 & 0x8000) != 0;
                            let mut key: u32 = 0;
                            let _ = args.VirtualKey(&mut key);
                            let cmd = webview2_shortcut_for(key, ctrl_down, shift_down, alt_down);
                            {
                                if let Some(action) = cmd {
                                    let _ = args.SetHandled(true);
                                    if should_focus_main_for_shortcut(action) {
                                        if let Some(main_wv) = app_key.get_webview("main") {
                                            let _ = main_wv.set_focus();
                                        }
                                    }
                                    if action == "lock_satz" {
                                        crate::lock_monitor::trigger_lock_from_shortcut(&app_key);
                                    } else {
                                        let _ = app_key.emit("menu-shortcut", action);
                                    }
                                } else {
                                    let _ = args.SetHandled(false);
                                }
                            }
                        }
                    }
                    Ok(())
                },
            ));
            let mut token: i64 = 0;
            let _ = controller.add_AcceleratorKeyPressed(&handler, &mut token);
            if let Ok(core_wv) = controller.CoreWebView2() {
                use webview2_com::Microsoft::Web::WebView2::Win32::ICoreWebView2Settings3;
                use windows::core::Interface;

                if let Ok(settings) = core_wv.Settings() {
                    if let Ok(settings3) = settings.cast::<ICoreWebView2Settings3>() {
                        let _ = settings3.SetAreBrowserAcceleratorKeysEnabled(true);
                    }
                }
                register_webview2_permissions(app_outer.clone(), tab_id_opt, &core_wv, is_main_wv);
                if is_main_wv {
                    let prev_main_fs: Arc<Mutex<Option<bool>>> = Arc::new(Mutex::new(None));
                    let app_main_fs = app_outer.clone();
                    register_webview2_fullscreen_listener(&core_wv, move |is_full| {
                        let app_run = app_main_fs.clone();
                        let prev_ref = prev_main_fs.clone();
                        let _ = app_main_fs.run_on_main_thread(move || {
                            let Some(window) = app_run.get_window("main") else {
                                return;
                            };
                            if is_full {
                                let mut lock = prev_ref.lock().unwrap();
                                if lock.is_none() {
                                    *lock = Some(window.is_fullscreen().unwrap_or(false));
                                }
                                let was_fs = lock.unwrap_or(false);
                                drop(lock);
                                hide_other_tab_webviews(&window, "");
                                if !was_fs {
                                    let _ = window.set_fullscreen(true);
                                }
                            } else if let Some(was_fs) = prev_ref.lock().unwrap().take() {
                                restore_window_fullscreen_and_emit(&app_run, &window, "", was_fs);
                            }
                        });
                    });
                }
            }
        }
    });
}

#[cfg(windows)]
fn attach_child_webview_accelerators(app: AppHandle, child_wv: &tauri::Webview, tab_id: String) {
    attach_webview_accelerators(app.clone(), child_wv);
    let _ = child_wv.with_webview(move |platform_wv| {
        unsafe {
            use webview2_com::{take_pwstr, WebMessageReceivedEventHandler};
            use windows::core::PWSTR;

            let controller = platform_wv.controller();
            if let Ok(core_wv) = controller.CoreWebView2() {
                register_webview2_notifications(&app, &tab_id, &core_wv);
                let app_fs = app.clone();
                let tid_fs = tab_id.clone();
                register_webview2_fullscreen_listener(&core_wv, move |is_full| {
                    let app_run = app_fs.clone();
                    let tid_run = tid_fs.clone();
                    let _ = app_fs.run_on_main_thread(move || {
                        if let Some(wv_state) = app_run.try_state::<WebviewManagerState>() {
                            set_tab_element_fullscreen_impl(&app_run, &wv_state, &tid_run, is_full);
                        }
                    });
                });

                let app_aud = app.clone();
                let tid_aud = tab_id.clone();
                register_webview2_audio_listener(&core_wv, move |playing| {
                    let app_run = app_aud.clone();
                    let tid_run = tid_aud.clone();
                    let _ = app_aud.run_on_main_thread(move || {
                        set_tab_audio_state(&app_run, &tid_run, playing);
                    });
                });

                let app_msg = app.clone();
                let tid_msg = tab_id.clone();
                let msg_handler = WebMessageReceivedEventHandler::create(Box::new(
                    move |_, args| {
                        let Some(args) = args else {
                            return Ok(());
                        };
                        let mut raw_ptr = PWSTR::null();
                        if args.TryGetWebMessageAsString(&mut raw_ptr).is_ok() {
                            let msg = take_pwstr(raw_ptr);
                            if let Some(json_part) = msg.strip_prefix("satz-cred|") {
                                let mut src_ptr = PWSTR::null();
                                if args.Source(&mut src_ptr).is_ok() {
                                    let src_url = take_pwstr(src_ptr);
                                    if let Some(src_origin) = normalize_http_origin(&src_url) {
                                        let top_origin = app_msg
                                            .get_webview(&tab_webview_label(&tid_msg))
                                            .and_then(|wv| wv.url().ok())
                                            .and_then(|u| normalize_http_origin(u.as_str()))
                                            .or_else(|| {
                                                app_msg
                                                    .try_state::<WebviewManagerState>()
                                                    .and_then(|st| st.tab_urls.lock().ok().and_then(|m| m.get(&tid_msg).cloned()))
                                                    .and_then(|u| normalize_http_origin(&u))
                                            });
                                        if top_origin.as_deref() == Some(src_origin.as_str()) {
                                            handle_webview_cred_message(&app_msg, &tid_msg, &src_origin, json_part);
                                        }
                                    }
                                }
                                return Ok(());
                            }
                            let mut src_ptr = PWSTR::null();
                            let src_matches_top = if args.Source(&mut src_ptr).is_ok() {
                                let src_url = take_pwstr(src_ptr);
                                normalize_http_origin(&src_url)
                                    .is_some_and(|src_origin| {
                                        resolve_tab_top_origin(&app_msg, &tid_msg)
                                            .is_none_or(|top_orig| top_orig == src_origin)
                                    })
                            } else {
                                false
                            };
                            if src_matches_top {
                                handle_webview_bg_message(&app_msg, &tid_msg, &msg);
                            }
                        }
                        Ok(())
                    },
                ));
                let mut msg_token: i64 = 0;
                let _ = core_wv.add_WebMessageReceived(&msg_handler, &mut msg_token);
            }
        }
    });
}

pub fn navigate_tab_webview_impl(
    app: &AppHandle,
    state: &WebviewManagerState,
    tab_id: &str,
    raw_url: &str,
) -> Result<String, String> {
    let parsed_url = normalize_url(raw_url)?;
    let normalized_str = parsed_url.to_string();
    {
        state
            .tab_urls
            .lock()
            .unwrap()
            .insert(tab_id.to_string(), normalized_str.clone());
    }
    let label = tab_webview_label(tab_id);
    if let Some(wv) = app.get_webview(&label) {
        wv.navigate(parsed_url).map_err(|e| e.to_string())?;
        if state.visible_tabs.lock().unwrap().contains(tab_id) {
            let _ = wv.set_focus();
        }
    }
    Ok(normalized_str)
}

pub fn control_tab_webview_impl(
    app: &AppHandle,
    tab_id: &str,
    action: &str,
) -> Result<(), String> {
    let label = tab_webview_label(tab_id);
    if let Some(wv) = app.get_webview(&label) {
        match action {
            "back" => wv
                .eval("window.history.back();")
                .map_err(|e| e.to_string())?,
            "forward" => wv
                .eval("window.history.forward();")
                .map_err(|e| e.to_string())?,
            "reload" => wv.reload().map_err(|e| e.to_string())?,
            _ => return Err(format!("unknown tab action: {}", action)),
        }
    }
    Ok(())
}

const COLLECT_AFFORDANCES_BODY: &str = r##"() => {
  try {
    const clean = (s, n) => String(s || '').replace(/\s+/g, ' ').trim().slice(0, n);
    const SENSITIVE_RE = /(password|passwd|passcode|current-password|new-password|cc-number|cc-csc|cvv|cvc)/i;
    const isVisible = (el) => {
      if (!el || el.disabled) return false;
      if (el.getAttribute && (el.getAttribute('aria-disabled') === 'true' || el.getAttribute('aria-hidden') === 'true')) return false;
      const st = window.getComputedStyle ? window.getComputedStyle(el) : null;
      if (st && (st.display === 'none' || st.visibility === 'hidden' || st.opacity === '0')) return false;
      const rect = el.getBoundingClientRect ? el.getBoundingClientRect() : { width: 1, height: 1 };
      if ((rect.width <= 0 || rect.height <= 0) && el.offsetParent === null) return false;
      return true;
    };
    const isSensitive = (el) => {
      const tag = (el.tagName || '').toLowerCase();
      if (tag !== 'input' && tag !== 'textarea') return false;
      const t = (el.type || '').toLowerCase();
      if (t === 'password' || t === 'hidden') return true;
      const ac = el.getAttribute('autocomplete') || '';
      const nm = el.getAttribute('name') || '';
      const idv = el.id || '';
      return SENSITIVE_RE.test(ac) || SENSITIVE_RE.test(nm) || SENSITIVE_RE.test(idv);
    };
    const getLabel = (el) => {
      const ariaLbl = el.getAttribute('aria-label') || '';
      if (ariaLbl) return clean(ariaLbl, 56);
      const labelledBy = el.getAttribute('aria-labelledby') || '';
      if (labelledBy) {
        const ref = document.getElementById(labelledBy.split(/\s+/)[0]);
        if (ref && ref.innerText) return clean(ref.innerText, 56);
      }
      if (el.id) {
        try {
          const forLbl = document.querySelector('label[for="' + CSS.escape(el.id) + '"]');
          if (forLbl && forLbl.innerText) return clean(forLbl.innerText, 56);
        } catch (_) {}
      }
      const wrapLbl = el.closest ? el.closest('label') : null;
      if (wrapLbl && wrapLbl.innerText) return clean(wrapLbl.innerText, 56);
      const tag = (el.tagName || '').toLowerCase();
      if (tag === 'input' || tag === 'textarea' || tag === 'select' || el.isContentEditable) {
        return clean(el.getAttribute('placeholder') || el.getAttribute('title') || el.getAttribute('name') || el.id || (el.isContentEditable ? el.innerText : '') || '', 56);
      }
      const txt = clean(el.innerText || el.value || el.getAttribute('title') || '', 56);
      if (txt) return txt;
      const img = el.querySelector ? el.querySelector('img[alt]') : null;
      return img ? clean(img.getAttribute('alt') || '', 56) : '';
    };
    const getRole = (el) => {
      const tag = (el.tagName || '').toLowerCase();
      const ar = (el.getAttribute('role') || '').toLowerCase();
      if (tag === 'select') return 'select';
      if (tag === 'textarea') return 'textarea';
      if (tag === 'input') {
        const t = (el.type || 'text').toLowerCase();
        if (t === 'checkbox') return 'checkbox';
        if (t === 'radio') return 'radio';
        if (t === 'submit' || t === 'button' || t === 'reset') return 'button';
        if (t === 'search') return 'searchbox';
        return 'input';
      }
      if (ar && ['button', 'tab', 'checkbox', 'radio', 'combobox', 'switch', 'menuitem', 'searchbox', 'option'].includes(ar)) return ar;
      if (el.isContentEditable) return 'input';
      if (tag === 'button') return 'button';
      if (tag === 'a') return 'link';
      return ar || tag;
    };
    const raw = Array.from(document.querySelectorAll(
      'button, input, select, textarea, [contenteditable="true"], [role="button"], [role="tab"], [role="checkbox"], [role="radio"], [role="combobox"], [role="switch"], [role="menuitem"], [role="searchbox"], a[href]'
    ));
    const scored = [];
    const seenKeys = new Set();
    for (let i = 0; i < raw.length; i++) {
      const el = raw[i];
      if (!isVisible(el) || isSensitive(el)) continue;
      const role = getRole(el);
      const label = getLabel(el);
      if (!label && role === 'link') continue;
      if (!label && !el.name && !el.id && role !== 'input' && role !== 'searchbox') continue;
      const tag = (el.tagName || '').toLowerCase();
      const tp = tag === 'input' ? (el.type || 'text').toLowerCase() : (tag === 'select' ? 'select' : role);
      const sig = role + '|' + label + '|' + (el.id || el.name || '');
      if (label && seenKeys.has(sig)) continue;
      if (label) seenKeys.add(sig);

      let sc = 0;
      if (role === 'select' || role === 'checkbox' || role === 'radio' || role === 'searchbox' || role === 'input' || role === 'textarea' || role === 'switch' || role === 'tab') sc += 25;
      else if (role === 'button' || role === 'combobox') sc += 20;
      else if (role === 'link') sc += 5;
      if (el.closest && el.closest('main, [role="main"], form, [role="dialog"], [role="tablist"], aside')) sc += 15;
      if (el.closest && el.closest('footer')) sc -= 12;
      if (el.closest && el.closest('header, nav') && role === 'link') sc -= 6;
      const rect = el.getBoundingClientRect ? el.getBoundingClientRect() : { top: 9999 };
      if (rect.top >= 0 && rect.top <= (window.innerHeight || 900) * 1.5) sc += 5;
      scored.push({ el, role, label, type: tp, sc, idx: i });
    }
    scored.sort((a, b) => (b.sc - a.sc) || (a.idx - b.idx));
    const chosen = scored.slice(0, 50);
    chosen.sort((a, b) => a.idx - b.idx);

    const out = [];
    for (let i = 0; i < chosen.length; i++) {
      const item = chosen[i];
      const el = item.el;
      const eid = 'e' + (i + 1);
      try { el.setAttribute('data-satz-eid', eid); } catch (_) {}
      const rec = {
        eid,
        role: item.role,
        label: item.label || item.type,
        type: item.type
      };
      const tag = (el.tagName || '').toLowerCase();
      if (item.role === 'checkbox' || item.role === 'radio' || item.role === 'switch') {
        rec.checked = Boolean(el.checked || el.getAttribute('aria-checked') === 'true');
        rec.value = rec.checked ? 'checked' : 'unchecked';
      } else if (tag === 'select') {
        const selOpt = el.options && el.selectedIndex >= 0 ? el.options[el.selectedIndex] : null;
        rec.value = clean((selOpt && (selOpt.text || selOpt.value)) || el.value || '', 40);
        const opts = [];
        for (let k = 0; k < Math.min(el.options ? el.options.length : 0, 8); k++) {
          const ot = clean(el.options[k].text || el.options[k].value, 28);
          if (ot) opts.push(ot);
        }
        if (opts.length > 0) rec.options = opts;
      } else if (tag === 'input' || tag === 'textarea') {
        rec.value = clean(el.value || '', 40);
      } else if (item.role === 'tab') {
        rec.selected = el.getAttribute('aria-selected') === 'true';
        rec.value = rec.selected ? 'selected' : '';
      } else if (tag === 'a' && el.href) {
        rec.href = String(el.href).slice(0, 120);
      }
      rec.selector_hint = {
        tag,
        id: clean(el.id || '', 60),
        name: clean(el.getAttribute('name') || '', 60),
        aria_label: clean(el.getAttribute('aria-label') || '', 60),
        role: item.role,
        label: item.label
      };
      out.push(rec);
    }
    return out;
  } catch (e) {
    return [];
  }
}"##;

fn dom_affordance_js() -> &'static str {
    static JS: std::sync::OnceLock<String> = std::sync::OnceLock::new();
    JS.get_or_init(|| {
        format!(
            r##"(() => {{
  try {{
    if (window.top !== window.self) {{
      return JSON.stringify({{ url: String(location.href || ''), title: String(document.title || ''), elements: [] }});
    }}
    const collectAffordances = {COLLECT_AFFORDANCES_BODY};
    return JSON.stringify({{
      url: String(location.href || ''),
      title: String(document.title || ''),
      elements: collectAffordances()
    }});
  }} catch (e) {{
    return JSON.stringify({{ url: String(location.href || ''), title: String(document.title || ''), elements: [], error: String(e) }});
  }}
}})()"##
        )
    })
}

fn dom_capture_js() -> &'static str {
    static JS: std::sync::OnceLock<String> = std::sync::OnceLock::new();
    JS.get_or_init(|| {
        let tpl = r##"(() => {
  try {
    const parts = [];
    const sel = window.getSelection ? String(window.getSelection()).trim() : '';
    if (sel) {
      parts.push('[SELECTED TEXT]\n' + sel);
    }
    const acctEl = document.querySelector('[aria-label*="@"][aria-label*="Google"], [aria-label*="Account"], [data-email]');
    if (acctEl) {
      const label = acctEl.getAttribute('aria-label') || acctEl.getAttribute('data-email') || '';
      if (label) parts.push('[AUTHENTICATED ACCOUNT] ' + label);
    }
    const emailRows = document.querySelectorAll('tr.zA, [role="row"]');
    if (emailRows && emailRows.length > 0) {
      const rowLines = [];
      for (let i = 0; i < Math.min(emailRows.length, 25); i++) {
        const r = emailRows[i];
        const txt = (r.innerText || '').replace(/\s+/g, ' ').trim();
        if (txt.length > 8) {
          rowLines.push('[' + (i + 1) + '] ' + txt);
        }
      }
      if (rowLines.length > 0) {
        parts.push('[VISIBLE LIST / INBOX ROWS (TOP = LATEST)]\n' + rowLines.join('\n'));
      }
    }

    const findings = [];
    const seenImgs = new Set();
    const seenVideoIds = new Set();
    const ytLinks = Array.from(document.querySelectorAll('a#video-title[href], a[href*="/watch?v="], a[href*="youtu.be/"]'));
    for (let i = 0; i < ytLinks.length && findings.length < 8; i++) {
      const a = ytLinks[i];
      const href = a.href || '';
      const vm = href.match(/(?:[?&]v=|youtu\.be\/)([A-Za-z0-9_-]{11})/);
      if (!vm) continue;
      const vid = vm[1];
      if (seenVideoIds.has(vid)) continue;
      const rawTitle = (a.innerText || a.getAttribute('title') || a.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim();
      if (!rawTitle || rawTitle.length < 4) continue;
      seenVideoIds.add(vid);
      const thumbUrl = 'https://i.ytimg.com/vi/' + vid + '/hqdefault.jpg';
      seenImgs.add(thumbUrl);
      findings.push({
        image_url: thumbUrl,
        title: rawTitle.slice(0, 140),
        price: 'video',
        page_url: 'https://www.youtube.com/watch?v=' + vid
      });
    }
    const imgEls = Array.from(document.querySelectorAll('article img, [data-testid*="product" i] img, [class*="product" i] img, [class*="card" i] img, main img, img'));
    for (let i = 0; i < imgEls.length && findings.length < 8; i++) {
      const img = imgEls[i];
      const src = img.currentSrc || img.src || img.getAttribute('data-src') || img.getAttribute('srcset')?.split(' ')[0] || '';
      if (!src || !src.startsWith('http') || seenImgs.has(src)) continue;
      const lowerSrc = src.toLowerCase();
      if (lowerSrc.includes('sprite') || lowerSrc.includes('logo') || lowerSrc.includes('icon') || lowerSrc.includes('pixel') || lowerSrc.endsWith('.svg')) continue;
      const rect = img.getBoundingClientRect ? img.getBoundingClientRect() : { width: img.naturalWidth || 0, height: img.naturalHeight || 0 };
      const w = Math.max(rect.width || 0, img.naturalWidth || 0, img.width || 0);
      const h = Math.max(rect.height || 0, img.naturalHeight || 0, img.height || 0);
      if (w > 0 && h > 0 && (w < 85 || h < 85)) continue;
      const card = img.closest('article, [data-testid*="product" i], [class*="product" i], [class*="card" i], li, a') || img.parentElement;
      const linkEl = img.closest('a[href]') || (card ? card.querySelector('a[href]') : null);
      const href = linkEl && linkEl.href ? linkEl.href : location.href;
      let cardTxt = card && card.innerText ? card.innerText.replace(/\s+/g, ' ').trim() : '';
      const altTxt = (img.alt || img.title || '').replace(/\s+/g, ' ').trim();
      const titleTxt = (altTxt && altTxt.length > 4 ? altTxt : cardTxt).slice(0, 140);
      if (!titleTxt && w < 120) continue;
      const priceMatch = cardTxt.match(/(?:€|\$|£|EUR|USD|CHF)\s?\d+(?:[.,]\d{2})?|\d+(?:[.,]\d{2})?\s?(?:€|\$|£|EUR|USD|CHF)/i);
      const priceTxt = priceMatch ? priceMatch[0].trim() : '';
      seenImgs.add(src);
      findings.push({
        image_url: src,
        title: titleTxt || document.title || location.hostname,
        price: priceTxt,
        page_url: href
      });
    }
    if (findings.length > 0) {
      const fLines = findings.map((f, idx) =>
        `[ITEM ${idx + 1}] ${f.title}${f.price ? ' (' + f.price + ')' : ''} | link: ${f.page_url} | image: ${f.image_url}`
      );
      parts.push('[EXTRACTED PAGE ITEMS & IMAGES]\n' + fLines.join('\n'));
    }

    const pageLinks = [];
    const seenHrefs = new Set();
    const anchorEls = Array.from(document.querySelectorAll('main a[href], article a[href], [role="main"] a[href], h1 a[href], h2 a[href], h3 a[href], a#video-title[href]'));
    for (let i = 0; i < anchorEls.length && pageLinks.length < 15; i++) {
      const a = anchorEls[i];
      const href = a.href || '';
      if (!href.startsWith('http') || seenHrefs.has(href)) continue;
      const txt = (a.innerText || a.getAttribute('title') || '').replace(/\s+/g, ' ').trim();
      if (txt.length < 10 || txt.length > 160) continue;
      seenHrefs.add(href);
      pageLinks.push(`- [${txt}](${href})`);
    }
    if (pageLinks.length > 0) {
      parts.push('[KEY LINKS ON PAGE]\n' + pageLinks.join('\n'));
    }

    const mainEl = document.querySelector('[role="main"], main, article');
    if (mainEl && mainEl.innerText) {
      const mainTxt = mainEl.innerText.trim();
      if (mainTxt.length > 20) {
        parts.push('[MAIN VIEWPORT CONTENT]\n' + mainTxt.slice(0, 60000));
      }
    }
    let bodyTxt = document.body && document.body.innerText ? document.body.innerText.trim() : '';
    if (bodyTxt) {
      parts.push('[FULL PAGE VISIBLE TEXT]\n' + bodyTxt.slice(0, 80000));
    }
    const passEls = document.querySelectorAll('input[type="password"]');
    let hasVisiblePass = false;
    for (let i = 0; i < passEls.length; i++) {
      if (passEls[i].offsetParent !== null) {
        hasVisiblePass = true;
        break;
      }
    }
    let faviconUrl = '';
    try {
      const iconLinks = Array.from(document.querySelectorAll('link[rel]'));
      let bestScore = -1;
      for (let i = 0; i < iconLinks.length; i++) {
        const el = iconLinks[i];
        const rel = String(el.getAttribute('rel') || '').toLowerCase().trim();
        const relTokens = rel.split(/\s+/);
        const isIcon = relTokens.includes('icon') || rel === 'shortcut icon';
        const isTouch = relTokens.includes('apple-touch-icon') || relTokens.includes('apple-touch-icon-precomposed');
        if (!isIcon && !isTouch) continue;
        const href = String(el.href || el.getAttribute('href') || '').trim();
        if (!href || (!href.startsWith('http://') && !href.startsWith('https://') && !href.startsWith('data:image/'))) continue;
        let sc = isIcon ? 50 : 20;
        if (rel === 'icon') sc += 8;
        const t = String(el.getAttribute('type') || '').toLowerCase();
        if (t.includes('svg') || href.toLowerCase().includes('.svg')) sc += 14;
        else if (t.includes('png') || href.toLowerCase().includes('.png')) sc += 12;
        const sizes = String(el.getAttribute('sizes') || '').toLowerCase();
        const sm = sizes.match(/(\d+)x(\d+)/);
        if (sm) {
          const px = parseInt(sm[1], 10);
          if (px >= 24 && px <= 64) sc += 20;
          else if (px > 0 && px < 24) sc += 6;
          else if (px > 64 && px <= 192) sc += 10;
        }
        if (sc > bestScore) {
          bestScore = sc;
          faviconUrl = href;
        }
      }
      if (!faviconUrl && location.origin && (location.origin.startsWith('http://') || location.origin.startsWith('https://'))) {
        faviconUrl = location.origin + '/favicon.ico';
      }
    } catch (_) {}
    const collectAffordances = __COLLECT_AFFORDANCES_BODY__;
    const elements = window.top === window.self ? collectAffordances() : [];
    return JSON.stringify({
      url: location.href,
      title: document.title,
      favicon_url: faviconUrl || null,
      has_password_field: hasVisiblePass,
      visible_text: parts.join('\n\n').slice(0, 120000),
      html: document.documentElement ? document.documentElement.outerHTML.slice(0, 1500000) : '',
      findings: findings,
      elements: elements
    });
  } catch (e) {
    return JSON.stringify({
      url: location.href,
      title: document.title,
      has_password_field: false,
      visible_text: document.body ? (document.body.innerText || '').slice(0, 100000) : '',
      html: '',
      findings: [],
      elements: []
    });
  }
})()"##;
        tpl.replace("__COLLECT_AFFORDANCES_BODY__", COLLECT_AFFORDANCES_BODY)
    })
}

fn truncate_utf8(s: &str, max_bytes: usize) -> &str {
    if s.len() <= max_bytes {
        return s;
    }
    let mut end = max_bytes;
    while end > 0 && !s.is_char_boundary(end) {
        end -= 1;
    }
    &s[..end]
}

fn sidecar_port_and_token<R: tauri::Runtime>(app: &AppHandle<R>) -> (u16, String) {
    if let Some(sc) = app.try_state::<SidecarState>() {
        if let Some((port, _)) = sc.verified_port_and_base() {
            return (port, sc.token.clone());
        }
    }
    (0, String::new())
}

fn sidecar_port_and_native_token<R: tauri::Runtime>(app: &AppHandle<R>) -> (u16, String) {
    if let Some(sc) = app.try_state::<SidecarState>() {
        if let Some((port, _)) = sc.verified_port_and_base() {
            return (port, sc.native_token.clone());
        }
    }
    (0, String::new())
}

/// v0.41: records a full-document visit after `PageLoadEvent::Finished` (fire-and-forget).
/// The SPA baseline and the pending nav source are updated synchronously; the guard check,
/// optional Navigation Timing probe and the sidecar post run on a worker thread.
/// Redirect chains are collapsed: wry reports Started at commit (macOS) / ContentLoading
/// (Windows), both after redirects, so only the final URL is observable cheaply and
/// `redirect_from` is never sent.
fn record_history_visit_on_load_finished<R: tauri::Runtime>(
    app: &AppHandle<R>,
    wv: &tauri::Webview<R>,
    tab_id: &str,
    url: &str,
    incognito: bool,
) {
    let Some(hs) = app.try_state::<crate::history::HistoryState>() else {
        return;
    };
    if let Ok(mut spa) = hs.spa.lock() {
        spa.note_load_finished(tab_id, url);
    }
    let pending = hs.take_nav_source(tab_id);
    if incognito || !crate::history::is_recordable_history_scheme(url) {
        return;
    }
    let app_c = app.clone();
    let wv_c = wv.clone();
    let tid = tab_id.to_string();
    let url_c = url.to_string();
    let _ = std::thread::Builder::new()
        .name("satz-history-visit".into())
        .spawn(move || {
            let Some(ctx) = crate::history::guarded_tab_context(&app_c, &tid, &url_c, incognito) else {
                return;
            };
            let transition = if pending.is_some() {
                crate::history::classify_load_transition(pending, None)
            } else {
                let perf = eval_webview_script_string(
                    &wv_c,
                    crate::history::PERF_NAV_TYPE_JS,
                    Duration::from_millis(400),
                )
                .and_then(|raw| serde_json::from_str::<String>(&raw).ok());
                crate::history::classify_load_transition(None, perf.as_deref())
            };
            crate::history::send_history_visit_blocking(
                &app_c, &ctx, &tid, &url_c, None, transition, incognito,
            );
        });
}

/// v0.41: a same-document URL change observed natively (macOS KVO, WebView2 SourceChanged).
pub(crate) fn note_spa_url_change<R: tauri::Runtime>(app: &AppHandle<R>, tab_id: &str, url: &str) {
    if app
        .try_state::<WebviewManagerState>()
        .is_some_and(|st| st.is_tab_closing(tab_id))
    {
        return;
    }
    let Some(hs) = app.try_state::<crate::history::HistoryState>() else {
        return;
    };
    let start = hs
        .spa
        .lock()
        .map(|mut g| g.note_url_change(tab_id, url, Instant::now()))
        .unwrap_or(false);
    if start {
        spawn_spa_checker(app.clone(), tab_id.to_string());
    }
}

fn spawn_spa_checker<R: tauri::Runtime>(app: AppHandle<R>, tab_id: String) {
    let _ = std::thread::Builder::new()
        .name("satz-history-spa".into())
        .spawn(move || {
            let mut wait = Duration::from_millis(crate::history::SPA_STABLE_MS + 20);
            for _ in 0..512 {
                std::thread::sleep(wait);
                let Some(hs) = app.try_state::<crate::history::HistoryState>() else {
                    return;
                };
                let poll = match hs.spa.lock() {
                    Ok(mut g) => g.poll(&tab_id, Instant::now()),
                    Err(_) => return,
                };
                match poll {
                    crate::history::DebouncePoll::Fire(url) => {
                        on_spa_visit(&app, &tab_id, &url);
                        return;
                    }
                    crate::history::DebouncePoll::Wait(d) => wait = d + Duration::from_millis(20),
                    crate::history::DebouncePoll::Idle => return,
                }
            }
            if let Some(hs) = app.try_state::<crate::history::HistoryState>() {
                if let Ok(mut g) = hs.spa.lock() {
                    g.reset_checker(&tab_id);
                }
            }
        });
}

/// Records a stable SPA URL as a `spa` visit and tells the shell through the additive
/// `tab-page-event` `url_changed` (address bar refresh). Runs on the checker thread.
fn on_spa_visit<R: tauri::Runtime>(app: &AppHandle<R>, tab_id: &str, url: &str) {
    let Some(hs) = app.try_state::<crate::history::HistoryState>() else {
        return;
    };
    // The shell/agent action that caused a same-document navigation is spent here.
    let _ = hs.take_nav_source(tab_id);
    let incognito = hs.is_incognito(tab_id);
    if hs.emits_page_events(tab_id) {
        let _ = app.emit(
            "tab-page-event",
            TabPageEventPayload {
                tab_id: tab_id.to_string(),
                event_type: "url_changed".to_string(),
                url: Some(url.to_string()),
                title: None,
                has_password_field: None,
                favicon_url: None,
            },
        );
    }
    if let Some(ctx) = crate::history::guarded_tab_context(app, tab_id, url, incognito) {
        crate::history::send_history_visit_blocking(app, &ctx, tab_id, url, None, "spa", incognito);
    }
}

/// v0.41: marks the next load of `tab_id` as agent-driven (keeps an explicit pending source).
pub fn mark_agent_navigation<R: tauri::Runtime>(app: &AppHandle<R>, tab_id: &str, ttl: Duration) {
    if let Some(hs) = app.try_state::<crate::history::HistoryState>() {
        hs.set_nav_source_if_absent(tab_id, Some("agent"), ttl);
    }
}

/// v0.41: attaches the native SPA URL observers to a freshly built tab webview.
fn attach_tab_history_observers(app: &AppHandle, child_wv: &tauri::Webview, tab_id: &str) {
    #[cfg(target_os = "macos")]
    attach_macos_url_observer(app, child_wv, tab_id);
    #[cfg(windows)]
    attach_webview2_source_observer(app, child_wv, tab_id);
    #[cfg(not(any(target_os = "macos", windows)))]
    let _ = (app, child_wv, tab_id);
}

#[cfg(windows)]
fn attach_webview2_source_observer(app: &AppHandle, child_wv: &tauri::Webview, tab_id: &str) {
    let app_c = app.clone();
    let tid = tab_id.to_string();
    let _ = child_wv.with_webview(move |platform_wv| unsafe {
        use webview2_com::{take_pwstr, SourceChangedEventHandler};
        use windows::core::PWSTR;

        let controller = platform_wv.controller();
        let Ok(core_wv) = controller.CoreWebView2() else {
            return;
        };
        let handler = SourceChangedEventHandler::create(Box::new(move |sender, args| {
            let (Some(sender), Some(args)) = (sender, args) else {
                return Ok(());
            };
            // Same-document navigations (pushState, replaceState, popstate, fragments) only.
            let mut is_new_doc = windows::core::BOOL(0);
            if args.IsNewDocument(&mut is_new_doc).is_ok() && !is_new_doc.as_bool() {
                let mut uri = PWSTR::null();
                if sender.Source(&mut uri).is_ok() {
                    let url = take_pwstr(uri);
                    note_spa_url_change(&app_c, &tid, &url);
                }
            }
            Ok(())
        }));
        let mut token: i64 = 0;
        let _ = core_wv.add_SourceChanged(&handler, &mut token);
    });
}

/// v0.41: PNG data URL of the visible tab viewport for the address dropdown placeholder.
/// Kept in memory only (never written to disk). `None` when the tab is hidden, Satz is
/// locked, or capture is unsupported/failed.
pub fn capture_tab_snapshot_impl(app: &AppHandle, tab_id: &str) -> Result<Option<String>, String> {
    if crate::history::is_app_locked(app) {
        return Ok(None);
    }
    let Some(state) = app.try_state::<WebviewManagerState>() else {
        return Ok(None);
    };
    if !state.visible_tabs.lock().unwrap().contains(tab_id) || state.is_tab_closing(tab_id) {
        return Ok(None);
    }
    let Some(wv) = app.get_webview(&tab_webview_label(tab_id)) else {
        return Ok(None);
    };
    let png = capture_webview_png(&wv, Duration::from_millis(1500));
    Ok(png.and_then(|bytes| crate::history::png_data_url(&bytes)))
}

#[cfg(target_os = "macos")]
fn capture_webview_png(wv: &tauri::Webview, timeout: Duration) -> Option<Vec<u8>> {
    let (tx, rx) = std::sync::mpsc::channel::<Option<Vec<u8>>>();
    let tx_outer = tx.clone();
    let res = wv.with_webview(move |platform_wv| unsafe {
        use block2::RcBlock;
        use objc2::rc::Retained;
        use objc2::runtime::AnyObject;
        use objc2_foundation::{NSError, NSNumber, NSRect};

        let wk_ptr = platform_wv.inner() as *const objc2_web_kit::WKWebView;
        if wk_ptr.is_null() {
            let _ = tx.send(None);
            return;
        }
        let wk = &*wk_ptr;
        let bounds: NSRect = objc2::msg_send![wk, bounds];
        let css_w = bounds.size.width.floor();
        let css_h = bounds.size.height.floor();
        if css_w < 2.0 || css_h < 2.0 {
            let _ = tx.send(None);
            return;
        }
        let cfg: Retained<AnyObject> =
            objc2::msg_send![objc2::class!(WKSnapshotConfiguration), new];
        let width_num = NSNumber::new_f64(css_w);
        let _: () = objc2::msg_send![&*cfg, setSnapshotWidth: &*width_num];
        let tx_cb = tx.clone();
        let handler = RcBlock::new(move |img: *mut AnyObject, _err: *mut NSError| {
            let out = if img.is_null() {
                None
            } else {
                macos_image_to_png(&*img, css_w, css_h)
            };
            let _ = tx_cb.send(out);
        });
        let _: () = objc2::msg_send![wk, takeSnapshotWithConfiguration: &*cfg, completionHandler: &*handler];
    });
    if res.is_err() {
        let _ = tx_outer.send(None);
    }
    rx.recv_timeout(timeout).ok().flatten()
}

/// Redraws the snapshot into a 1x bitmap of at most the viewport CSS size and encodes PNG.
#[cfg(target_os = "macos")]
unsafe fn macos_image_to_png(img: &objc2::runtime::AnyObject, max_w: f64, max_h: f64) -> Option<Vec<u8>> {
    use objc2::rc::{Allocated, Retained};
    use objc2::runtime::AnyObject;
    use objc2_foundation::{NSData, NSPoint, NSRect, NSSize, NSString};

    let img_size: NSSize = objc2::msg_send![img, size];
    let (src_w, src_h) = (img_size.width, img_size.height);
    if src_w < 1.0 || src_h < 1.0 {
        return None;
    }
    let scale = (max_w / src_w).min(max_h / src_h).min(1.0);
    let target_w = ((src_w * scale).round() as isize).max(1);
    let target_h = ((src_h * scale).round() as isize).max(1);

    let rep_alloc: Allocated<AnyObject> = objc2::msg_send![objc2::class!(NSBitmapImageRep), alloc];
    let null_planes: *mut *mut u8 = std::ptr::null_mut();
    let color_space = NSString::from_str("NSDeviceRGBColorSpace");
    let rep: Option<Retained<AnyObject>> = objc2::msg_send![
        rep_alloc,
        initWithBitmapDataPlanes: null_planes,
        pixelsWide: target_w,
        pixelsHigh: target_h,
        bitsPerSample: 8isize,
        samplesPerPixel: 4isize,
        hasAlpha: true,
        isPlanar: false,
        colorSpaceName: &*color_space,
        bytesPerRow: 0isize,
        bitsPerPixel: 0isize
    ];
    let rep = rep?;
    let ctx: Option<Retained<AnyObject>> = objc2::msg_send![
        objc2::class!(NSGraphicsContext),
        graphicsContextWithBitmapImageRep: &*rep
    ];
    let ctx = ctx?;
    let _: () = objc2::msg_send![objc2::class!(NSGraphicsContext), saveGraphicsState];
    let _: () = objc2::msg_send![objc2::class!(NSGraphicsContext), setCurrentContext: &*ctx];
    let dst = NSRect::new(NSPoint::new(0.0, 0.0), NSSize::new(target_w as f64, target_h as f64));
    let whole = NSRect::new(NSPoint::new(0.0, 0.0), NSSize::new(0.0, 0.0));
    // NSCompositingOperationCopy = 1; a zero fromRect draws the whole image.
    let _: () = objc2::msg_send![img, drawInRect: dst, fromRect: whole, operation: 1usize, fraction: 1.0f64];
    let _: () = objc2::msg_send![objc2::class!(NSGraphicsContext), restoreGraphicsState];
    let props: Retained<AnyObject> = objc2::msg_send![objc2::class!(NSDictionary), dictionary];
    // NSBitmapImageFileTypePNG = 4.
    let data: Option<Retained<NSData>> =
        objc2::msg_send![&*rep, representationUsingType: 4usize, properties: &*props];
    data.map(|d| d.to_vec())
}

#[cfg(windows)]
fn capture_webview_png(wv: &tauri::Webview, timeout: Duration) -> Option<Vec<u8>> {
    let (tx, rx) = std::sync::mpsc::channel::<Option<Vec<u8>>>();
    let tx_outer = tx.clone();
    let res = wv.with_webview(move |platform_wv| unsafe {
        use webview2_com::CapturePreviewCompletedHandler;
        use webview2_com::Microsoft::Web::WebView2::Win32::COREWEBVIEW2_CAPTURE_PREVIEW_IMAGE_FORMAT_PNG;
        use windows::Win32::Foundation::HGLOBAL;
        use windows::Win32::System::Com::StructuredStorage::CreateStreamOnHGlobal;
        use windows::Win32::System::Com::{STREAM_SEEK_END, STREAM_SEEK_SET};

        let controller = platform_wv.controller();
        let Ok(core_wv) = controller.CoreWebView2() else {
            let _ = tx.send(None);
            return;
        };
        // In-memory stream only; the PNG never touches disk.
        let Ok(stream) = CreateStreamOnHGlobal(HGLOBAL::default(), true) else {
            let _ = tx.send(None);
            return;
        };
        let stream_cb = stream.clone();
        let tx_cb = tx.clone();
        let handler = CapturePreviewCompletedHandler::create(Box::new(move |result| {
            let mut out: Option<Vec<u8>> = None;
            if result.is_ok() {
                let mut size: u64 = 0;
                if stream_cb.Seek(0, STREAM_SEEK_END, Some(&mut size as *mut u64)).is_ok()
                    && size > 0
                    && size < 64 * 1024 * 1024
                    && stream_cb.Seek(0, STREAM_SEEK_SET, None).is_ok()
                {
                    let mut buf = vec![0u8; size as usize];
                    let mut read: u32 = 0;
                    let hr = stream_cb.Read(
                        buf.as_mut_ptr() as *mut core::ffi::c_void,
                        size as u32,
                        Some(&mut read as *mut u32),
                    );
                    if hr.is_ok() {
                        buf.truncate(read as usize);
                        out = Some(buf);
                    }
                }
            }
            let _ = tx_cb.send(out);
            Ok(())
        }));
        if core_wv
            .CapturePreview(COREWEBVIEW2_CAPTURE_PREVIEW_IMAGE_FORMAT_PNG, &stream, &handler)
            .is_err()
        {
            let _ = tx.send(None);
        }
    });
    if res.is_err() {
        let _ = tx_outer.send(None);
    }
    rx.recv_timeout(timeout).ok().flatten()
}

#[cfg(not(any(target_os = "macos", windows)))]
fn capture_webview_png(wv: &tauri::Webview, timeout: Duration) -> Option<Vec<u8>> {
    let _ = (wv, timeout);
    None
}

/// Captures the rendered DOM + visible text on Windows via WebView2 `ExecuteScript`
/// and posts `{conversation_id, source_id, url, title, visible_text, html}` to `POST /ingest`.
/// Section 2.3: Never triggers autofill during capture.
fn trigger_dom_capture_and_ingest<R: tauri::Runtime>(
    app: AppHandle<R>,
    webview: tauri::Webview<R>,
    tab_id: String,
    fallback_url: String,
) {
    trigger_dom_capture_with_completion(app, webview, tab_id, fallback_url, None);
}

pub fn autofill_tab_credentials_impl(
    app: &AppHandle,
    tab_id: &str,
    _auto_submit: bool,
    login_id: Option<&str>,
) -> Result<bool, String> {
    let label = tab_webview_label(tab_id);
    let Some(wv) = app.get_webview(&label) else {
        return Ok(false);
    };
    let url_str = wv.url().ok().map(|u| u.to_string()).unwrap_or_default();
    let (port, native_token) = sidecar_port_and_native_token(app);
    Ok(try_autofill_profile_credentials_on_webview(
        &wv,
        &url_str,
        port,
        &native_token,
        login_id,
    ))
}

pub fn build_credential_fill_js(
    expected_origin: &str,
    username: &str,
    password: &str,
    generated_mode: bool,
) -> String {
    let u_json = serde_json::to_string(username).unwrap_or_else(|_| "\"\"".to_string());
    let p_json = serde_json::to_string(password).unwrap_or_else(|_| "\"\"".to_string());
    let orig_json = serde_json::to_string(expected_origin).unwrap_or_else(|_| "\"\"".to_string());
    let gen_flag = if generated_mode { "true" } else { "false" };

    format!(
        r#"(() => {{
            try {{
                if (window.top !== window.self) return false;
                const expectedOrigin = {orig_json};
                if (!expectedOrigin || window.location.origin !== expectedOrigin) return false;
                const uVal = {u_json};
                const pVal = {p_json};
                const isGen = {gen_flag};
                const EXCLUDE_RE = /(?:cc-number|cc-exp|cc-csc|cc-name|cvv|cvc|card-number|security-code|one-time-code|otp|totp|2fa|mfa|search|query)/i;
                const isVisible = (el) => {{
                    if (!el || el.disabled || el.readOnly) return false;
                    if (el.getAttribute && (el.getAttribute('aria-hidden') === 'true' || el.getAttribute('aria-disabled') === 'true')) return false;
                    const r = el.getBoundingClientRect ? el.getBoundingClientRect() : {{ width: 1, height: 1 }};
                    return (r.width > 0 && r.height > 0) || el.offsetParent !== null;
                }};
                const isExcluded = (el) => {{
                    const t = String(el.type || 'text').toLowerCase();
                    if (['hidden', 'checkbox', 'radio', 'file', 'submit', 'button', 'reset', 'image', 'search'].includes(t)) return true;
                    const sig = [el.getAttribute('autocomplete') || '', el.name || '', el.id || ''].join(' ');
                    return EXCLUDE_RE.test(sig);
                }};
                const setNativeValue = (el, val) => {{
                    const desc = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value');
                    if (desc && desc.set) {{ desc.set.call(el, val); }} else {{ el.value = val; }}
                    el.dispatchEvent(new Event('input', {{ bubbles: true }}));
                    el.dispatchEvent(new Event('change', {{ bubbles: true }}));
                }};

                const activeEl = document.activeElement;
                const activeForm = activeEl && activeEl.closest ? activeEl.closest('form') : null;
                const allForms = Array.from(document.querySelectorAll('form'));
                const pickScope = () => {{
                    if (activeForm && activeForm.querySelector('input[type="password"]')) return activeForm;
                    for (const f of allForms) {{
                        const pw = Array.from(f.querySelectorAll('input[type="password"]')).find(isVisible);
                        if (pw) return f;
                    }}
                    return document;
                }};
                const scope = pickScope();
                const allPw = Array.from(scope.querySelectorAll('input[type="password"]')).filter((el) => isVisible(el) && !isExcluded(el));
                if (allPw.length === 0) return false;

                let filled = false;
                if (isGen) {{
                    const newPwFields = allPw.filter((el) => String(el.getAttribute('autocomplete') || '').toLowerCase() === 'new-password');
                    const targets = newPwFields.length > 0 ? newPwFields : allPw;
                    for (const el of targets) {{
                        setNativeValue(el, pVal);
                        filled = true;
                    }}
                    try {{ targets[0].focus(); }} catch (_) {{}}
                    return filled;
                }}

                const userInputs = Array.from(scope.querySelectorAll(
                    'input[autocomplete="username"], input[autocomplete="email"], input[type="email"], input[name*="user" i], input[name*="email" i], input[name*="login" i], input[type="text"], input[type="tel"]'
                )).filter((el) => isVisible(el) && !isExcluded(el) && String(el.type || '').toLowerCase() !== 'password');
                if (uVal && userInputs.length > 0) {{
                    setNativeValue(userInputs[0], uVal);
                    filled = true;
                }}
                if (pVal && allPw.length > 0) {{
                    setNativeValue(allPw[0], pVal);
                    filled = true;
                }}
                return filled;
            }} catch (e) {{ return false; }}
        }})()"#
    )
}

fn eval_credential_fill_js<R: tauri::Runtime>(webview: &tauri::Webview<R>, js: &str) {
    #[cfg(target_os = "macos")]
    {
        let js_owned = js.to_string();
        let _ = webview.with_webview(move |platform_wv| unsafe {
            use objc2_web_kit::{WKContentWorld, WKWebView};
            let wk_ptr = platform_wv.inner() as *const WKWebView;
            if wk_ptr.is_null() {
                return;
            }
            let wk: &WKWebView = &*wk_ptr;
            if let Some(mtm) = objc2_foundation::MainThreadMarker::new() {
                let cred_world = WKContentWorld::worldWithName(
                    &objc2_foundation::NSString::from_str("satz-cred"),
                    mtm,
                );
                wk.evaluateJavaScript_inFrame_inContentWorld_completionHandler(
                    &objc2_foundation::NSString::from_str(&js_owned),
                    None,
                    &cred_world,
                    None,
                );
            }
        });
    }
    #[cfg(not(target_os = "macos"))]
    {
        let _ = webview.eval(js);
    }
}

fn try_autofill_profile_credentials_on_webview<R: tauri::Runtime>(
    webview: &tauri::Webview<R>,
    url: &str,
    port: u16,
    native_token: &str,
    login_id: Option<&str>,
) -> bool {
    if port == 0 || url.is_empty() || native_token.is_empty() {
        return false;
    }
    let Some(expected_origin) = normalize_http_origin(url) else {
        return false;
    };

    let mut body_obj = serde_json::json!({ "url": url });
    if let Some(lid) = login_id.map(str::trim).filter(|s| !s.is_empty()) {
        body_obj["login_id"] = serde_json::Value::String(lid.to_string());
    }
    let req_body = body_obj.to_string();
    let addr_str = format!("127.0.0.1:{}", port);
    let Ok(sock_addr) = addr_str.parse() else {
        return false;
    };
    let Ok(mut stream) = TcpStream::connect_timeout(&sock_addr, Duration::from_millis(400)) else {
        return false;
    };
    let _ = stream.set_write_timeout(Some(Duration::from_millis(800)));
    let _ = stream.set_read_timeout(Some(Duration::from_millis(800)));
    let req = format!(
        "POST /passwords/fill_payload HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nX-Satz-Native-Token: {}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
        port,
        native_token,
        req_body.len(),
        req_body
    );
    if stream.write_all(req.as_bytes()).is_err() {
        return false;
    }
    let mut resp = Vec::new();
    let _ = stream.read_to_end(&mut resp);
    let resp_str = String::from_utf8_lossy(&resp);
    let Some(body_idx) = resp_str.find("\r\n\r\n") else {
        return false;
    };
    let json_part = &resp_str[body_idx + 4..];
    let Ok(parsed) = serde_json::from_str::<serde_json::Value>(json_part) else {
        return false;
    };
    if !parsed.get("ok").and_then(|v| v.as_bool()).unwrap_or(false) {
        return false;
    }
    let username = parsed
        .get("username")
        .and_then(|v| v.as_str())
        .unwrap_or("");
    let password = parsed
        .get("password")
        .and_then(|v| v.as_str())
        .unwrap_or("");
    if username.is_empty() && password.is_empty() {
        return false;
    }

    // M4 security invariant: re-check live webview origin right before JS evaluation
    let current_origin = webview
        .url()
        .ok()
        .and_then(|u| normalize_http_origin(u.as_str()));
    if current_origin.as_deref() != Some(expected_origin.as_str()) {
        return false;
    }

    let js = build_credential_fill_js(&expected_origin, username, password, false);
    eval_credential_fill_js(webview, &js);
    true
}

pub fn fill_generated_password_in_tab_impl(app: &AppHandle, tab_id: &str) -> Result<bool, String> {
    let label = tab_webview_label(tab_id);
    let Some(wv) = app.get_webview(&label) else {
        return Ok(false);
    };
    let url_str = wv.url().ok().map(|u| u.to_string()).unwrap_or_default();
    let Some(expected_origin) = normalize_http_origin(&url_str) else {
        return Ok(false);
    };
    let (port, ui_token) = sidecar_port_and_token(app);
    let (_, native_token) = sidecar_port_and_native_token(app);
    if port == 0 || ui_token.is_empty() || native_token.is_empty() {
        return Ok(false);
    }

    let addr_str = format!("127.0.0.1:{}", port);
    let Ok(sock_addr) = addr_str.parse() else {
        return Ok(false);
    };
    let gen_body = r#"{"length":20,"digits":true,"symbols":true,"uppercase":true,"lowercase":true}"#;
    let Ok(mut stream) = TcpStream::connect_timeout(&sock_addr, Duration::from_millis(600)) else {
        return Ok(false);
    };
    let _ = stream.set_write_timeout(Some(Duration::from_millis(1200)));
    let _ = stream.set_read_timeout(Some(Duration::from_millis(1200)));
    let req = format!(
        "POST /passwords/generate HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nX-Satz-Token: {}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
        port, ui_token, gen_body.len(), gen_body
    );
    if stream.write_all(req.as_bytes()).is_err() {
        return Ok(false);
    }
    let mut resp = Vec::new();
    let _ = stream.read_to_end(&mut resp);
    let resp_str = String::from_utf8_lossy(&resp);
    let Some(body_idx) = resp_str.find("\r\n\r\n") else {
        return Ok(false);
    };
    let Ok(parsed) = serde_json::from_str::<serde_json::Value>(&resp_str[body_idx + 4..]) else {
        return Ok(false);
    };
    let password = parsed.get("password").and_then(|v| v.as_str()).unwrap_or("");
    if password.is_empty() {
        return Ok(false);
    }

    // Re-check live URL right before filling & staging
    let current_origin = wv.url().ok().and_then(|u| normalize_http_origin(u.as_str()));
    if current_origin.as_deref() != Some(expected_origin.as_str()) {
        return Ok(false);
    }

    // Stage generated password in RAM pending store & emit satz://password-pending (no secret!)
    let stage_title = Url::parse(&expected_origin)
        .ok()
        .and_then(|u| u.host_str().map(|s| s.to_string()))
        .unwrap_or_default();
    let stage_body = serde_json::json!({
        "origin": expected_origin,
        "title": stage_title,
        "username": "",
        "password": password,
        "source": "generated",
    })
    .to_string();
    if let Ok(mut st_stream) = TcpStream::connect_timeout(&sock_addr, Duration::from_millis(600)) {
        let _ = st_stream.set_write_timeout(Some(Duration::from_millis(1200)));
        let _ = st_stream.set_read_timeout(Some(Duration::from_millis(1200)));
        let st_req = format!(
            "POST /passwords/pending/stage HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nX-Satz-Native-Token: {}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
            port, native_token, stage_body.len(), stage_body
        );
        if st_stream.write_all(st_req.as_bytes()).is_ok() {
            let mut st_resp = Vec::new();
            let _ = st_stream.read_to_end(&mut st_resp);
            let st_str = String::from_utf8_lossy(&st_resp);
            if let Some(b_idx) = st_str.find("\r\n\r\n") {
                if let Ok(mut st_json) = serde_json::from_str::<serde_json::Value>(&st_str[b_idx + 4..]) {
                    if st_json.get("staged").and_then(|v| v.as_bool()).unwrap_or(false) {
                        let locked = st_json.get("locked").and_then(|v| v.as_bool()).unwrap_or(false);
                        if let Some(p_obj) = st_json.get_mut("pending") {
                            if let Some(map) = p_obj.as_object_mut() {
                                map.remove("password");
                            }
                            let _ = app.emit(
                                "satz://password-pending",
                                PasswordPendingEventPayload {
                                    tab_id: tab_id.to_string(),
                                    locked,
                                    pending: p_obj.clone(),
                                },
                            );
                        }
                    }
                }
            }
        }
    }

    let js = build_credential_fill_js(&expected_origin, "", password, true);
    eval_credential_fill_js(&wv, &js);
    Ok(true)
}

fn trigger_dom_capture_with_completion<R: tauri::Runtime>(
    app: AppHandle<R>,
    webview: tauri::Webview<R>,
    tab_id: String,
    fallback_url: String,
    done_tx: Option<std::sync::mpsc::Sender<()>>,
) {
    #[cfg(windows)]
    {
        let app_clone = app.clone();
        let tid_clone = tab_id.clone();
        let url_clone = fallback_url.clone();
        let res = webview.with_webview(move |platform_wv| unsafe {
            use webview2_com::ExecuteScriptCompletedHandler;
            use webview2_com::Microsoft::Web::WebView2::Win32::ICoreWebView2;
            use windows::core::PCWSTR;

            let controller = platform_wv.controller();
            if let Ok(core_wv) = controller.CoreWebView2() {
                let core_wv: ICoreWebView2 = core_wv;
                let mut js: Vec<u16> = dom_capture_js().encode_utf16().collect();
                js.push(0);

                let tx_for_handler = done_tx.clone();
                let handler = ExecuteScriptCompletedHandler::create(Box::new(
                    move |_err_code, result_str: String| {
                        let app_bg = app_clone.clone();
                        let tid_bg = tid_clone.clone();
                        let url_bg = url_clone.clone();
                        let tx_bg = tx_for_handler.clone();
                        std::thread::spawn(move || {
                            handle_captured_dom_json(&app_bg, &tid_bg, &url_bg, &result_str);
                            if let Some(tx) = tx_bg {
                                let _ = tx.send(());
                            }
                        });
                        Ok(())
                    },
                ));
                if core_wv.ExecuteScript(PCWSTR(js.as_ptr()), &handler).is_err() {
                    if let Some(tx) = done_tx {
                        let _ = tx.send(());
                    }
                }
            } else if let Some(tx) = done_tx {
                let _ = tx.send(());
            }
        });
        if res.is_err() {
            // Do nothing if webview closed
        }
    }

    #[cfg(target_os = "macos")]
    {
        let app_clone = app.clone();
        let tid_clone = tab_id.clone();
        let url_clone = fallback_url.clone();
        let tx_outer = done_tx.clone();
        let res = webview.with_webview(move |platform_wv| unsafe {
            use block2::RcBlock;
            use objc2::runtime::AnyObject;
            use objc2::AnyThread;
            use objc2_foundation::{
                NSError, NSJSONSerialization, NSJSONWritingOptions, NSString, NSUTF8StringEncoding,
            };
            use objc2_web_kit::{WKContentWorld, WKWebView};

            let wk_ptr = platform_wv.inner() as *const WKWebView;
            if wk_ptr.is_null() {
                if let Some(tx) = done_tx {
                    let _ = tx.send(());
                }
                return;
            }
            let wk_webview: &WKWebView = &*wk_ptr;
            let app_for_block = app_clone.clone();
            let tid_for_block = tid_clone.clone();
            let url_for_block = url_clone.clone();
            let tx_for_block = done_tx.clone();

            let handler = RcBlock::new(move |val: *mut AnyObject, _err: *mut NSError| {
                let mut result_str = String::new();
                if !val.is_null() {
                    if let Ok(json_data) = NSJSONSerialization::dataWithJSONObject_options_error(
                        &*val,
                        NSJSONWritingOptions::FragmentsAllowed,
                    ) {
                        if let Some(json_ns_str) =
                            NSString::initWithData_encoding(NSString::alloc(), &json_data, NSUTF8StringEncoding)
                        {
                            result_str = json_ns_str.to_string();
                        }
                    }
                }
                let app_bg = app_for_block.clone();
                let tid_bg = tid_for_block.clone();
                let url_bg = url_for_block.clone();
                let tx_bg = tx_for_block.clone();
                std::thread::spawn(move || {
                    handle_captured_dom_json(&app_bg, &tid_bg, &url_bg, &result_str);
                    if let Some(tx) = tx_bg {
                        let _ = tx.send(());
                    }
                });
            });

            if let Some(mtm) = objc2_foundation::MainThreadMarker::new() {
                let capture_world =
                    WKContentWorld::worldWithName(&NSString::from_str("satz-capture"), mtm);
                wk_webview.evaluateJavaScript_inFrame_inContentWorld_completionHandler(
                    &NSString::from_str(dom_capture_js()),
                    None,
                    &capture_world,
                    Some(&handler),
                );
            } else if let Some(tx) = done_tx {
                let _ = tx.send(());
            }
        });
        if res.is_err() {
            if let Some(tx) = tx_outer {
                let _ = tx.send(());
            }
        }
    }

    #[cfg(not(any(windows, target_os = "macos")))]
    {
        let _ = webview;
        std::thread::spawn(move || {
            post_ingest_to_sidecar(&app, &tab_id, &fallback_url, "", None, None, None, None, Some("timeout"));
            if let Some(tx) = done_tx {
                let _ = tx.send(());
            }
        });
    }
}

fn build_child_tab_webview_builder(
    app: &AppHandle,
    tab_id: &str,
    label: &str,
    parsed_url: Url,
    emit_page_events: bool,
) -> WebviewBuilder<tauri::Wry> {
    build_child_tab_webview_builder_with_mode(
        app,
        tab_id,
        label,
        parsed_url,
        emit_page_events,
        false,
    )
}

pub fn navigate_and_capture_tab_with_mode(
    app: &AppHandle,
    db: &DbState,
    wv_state: &WebviewManagerState,
    tab_id: &str,
    raw_url: &str,
    wait_ms: u64,
    ephemeral: bool,
) -> Result<String, String> {
    let parsed_url = normalize_url(raw_url)?;
    let normalized_str = parsed_url.to_string();
    // v0.41: model page reads and agent tools navigate as `agent` unless the caller said otherwise.
    mark_agent_navigation(app, tab_id, crate::history::PENDING_NAV_SOURCE_TTL);
    {
        wv_state
            .tab_urls
            .lock()
            .unwrap()
            .insert(tab_id.to_string(), normalized_str.clone());
    }
    let _ = db.record_tab_navigation_or_title(tab_id, Some(&normalized_str), None);

    let label = tab_webview_label(tab_id);
    if !ephemeral {
        if let Some(existing_wv) = app.get_webview(&label) {
            let same_url = existing_wv
                .url()
                .ok()
                .map(|u| {
                    u.as_str().trim_end_matches('/') == parsed_url.as_str().trim_end_matches('/')
                })
                .unwrap_or(false);
            if !same_url {
                let _ = existing_wv.navigate(parsed_url);
            }
        } else if let Some(window) = app.get_window("main") {
            let builder = build_child_tab_webview_builder(
                app,
                tab_id,
                &label,
                parsed_url,
                false,
            );

            let inset = window_titlebar_inset(&window);
            if let Ok(child_wv) = window.add_child(
                builder,
                LogicalPosition::new(220.0, 108.0 + inset),
                LogicalSize::new(940.0, 720.0),
            ) {
                #[cfg(windows)]
                attach_child_webview_accelerators(app.clone(), &child_wv, tab_id.to_string());
                #[cfg(target_os = "macos")]
                attach_macos_media_ui_delegate(app, &child_wv, tab_id);
                attach_tab_history_observers(app, &child_wv, tab_id);
                let is_vis = wv_state.visible_tabs.lock().unwrap().contains(tab_id);
                if !is_vis {
                    let _ = child_wv.hide();
                }
            }
        }
    } else if let Some(window) = app.get_window("main") {
        close_tab_webview(app, wv_state, tab_id);
        let builder = build_child_tab_webview_builder_with_mode(
            app,
            tab_id,
            &label,
            parsed_url,
            false,
            true,
        );
        let inset = window_titlebar_inset(&window);
        if let Ok(child_wv) = window.add_child(
            builder,
            LogicalPosition::new(220.0, 108.0 + inset),
            LogicalSize::new(940.0, 720.0),
        ) {
            #[cfg(windows)]
            attach_child_webview_accelerators(app.clone(), &child_wv, tab_id.to_string());
            #[cfg(target_os = "macos")]
            attach_macos_media_ui_delegate(app, &child_wv, tab_id);
            attach_tab_history_observers(app, &child_wv, tab_id);
            let _ = child_wv.hide();
        }
    }

    let wait_dur = Duration::from_millis(wait_ms.clamp(600, 6000));
    std::thread::sleep(wait_dur);

    if let Some(wv) = app.get_webview(&label) {
        let cur_url = wv
            .url()
            .ok()
            .map(|u| u.to_string())
            .unwrap_or_else(|| normalized_str.clone());
        let (tx, rx) = std::sync::mpsc::channel();
        trigger_dom_capture_with_completion(app.clone(), wv, tab_id.to_string(), cur_url, Some(tx));
        let _ = rx.recv_timeout(Duration::from_millis(1200));
    }

    Ok(normalized_str)
}

/// Navigates a tab's live WebView2 (or spawns an off-screen WebView2 if the user is on the `[1 chat]` tab),
/// waits up to `timeout_ms` for the page + SPA content to render, and captures its DOM + findings into `/ingest`.
pub fn navigate_and_capture_tab_impl(
    app: &AppHandle,
    db: &DbState,
    wv_state: &WebviewManagerState,
    tab_id: &str,
    raw_url: &str,
    wait_ms: u64,
) -> Result<String, String> {
    navigate_and_capture_tab_with_mode(app, db, wv_state, tab_id, raw_url, wait_ms, false)
}
/// All other open tabs (including tabs suspended by the LRU cap) use their cached capture.
/// Waits on all receivers against one shared deadline of 800 ms total.
pub fn capture_open_tabs_for_conversation(
    app: &AppHandle,
    db: &DbState,
    wv_state: &WebviewManagerState,
    conversation_id: &str,
) -> Result<usize, String> {
    let detail = db
        .get_conversation(conversation_id)
        .map_err(|e| e.to_string())?;
    let open_tabs: Vec<_> = detail.tabs.into_iter().filter(|t| t.is_open).collect();
    if open_tabs.is_empty() {
        return Ok(0);
    }

    let visible_snapshot = wv_state.visible_tabs.lock().unwrap().clone();
    let cache_snapshot = wv_state.capture_cache.lock().unwrap().clone();

    let mut receivers = Vec::new();
    let mut pending_tabs = Vec::new();
    for tab in open_tabs {
        if tab.kind != "site" || tab.url.starts_with("satzmail://") {
            continue;
        }
        if !should_recapture_tab(&tab.id, &tab.url, &visible_snapshot, &cache_snapshot) {
            continue;
        }
        let label = tab_webview_label(&tab.id);
        if let Some(wv) = app.get_webview(&label) {
            let (tx, rx) = std::sync::mpsc::channel();
            trigger_dom_capture_with_completion(
                app.clone(),
                wv,
                tab.id.clone(),
                tab.url.clone(),
                Some(tx),
            );
            receivers.push(rx);
            pending_tabs.push((tab.id.clone(), tab.url.clone(), tab.title.clone()));
        }
    }

    let count = receivers.len();
    let deadline = Instant::now() + Duration::from_millis(800);
    for (idx, rx) in receivers.into_iter().enumerate() {
        let rem = deadline.saturating_duration_since(Instant::now());
        let completed_in_time = if rem.is_zero() {
            rx.try_recv().is_ok()
        } else {
            rx.recv_timeout(rem).is_ok()
        };
        if !completed_in_time {
            if let Some((tid, turl, ttitle)) = pending_tabs.get(idx) {
                post_ingest_to_sidecar(
                    app,
                    tid,
                    turl,
                    ttitle,
                    None,
                    None,
                    None,
                    None,
                    Some("timeout"),
                );
            }
        }
    }
    Ok(count)
}

pub fn ensure_tab_is_active_for_clip(
    wv_state: &WebviewManagerState,
    tab_id: &str,
    user_action: bool,
) -> Result<(), String> {
    if !user_action {
        return Err("Active-tab capture requires an explicit user action".to_string());
    }
    let clean_id = tab_id.trim();
    if clean_id.is_empty() {
        return Err("Missing tab_id for active-tab capture".to_string());
    }
    let visible = wv_state.visible_tabs.lock().unwrap();
    if !visible.contains(clean_id) {
        return Err("Active tab check failed: cannot capture a background or hidden tab".to_string());
    }
    Ok(())
}

pub fn build_clip_active_tab_js() -> &'static str {
    r#"(function(){
  try {
    const href = String(location.href || '');
    if (!/^https?:\/\//i.test(href)) {
      return JSON.stringify({ ok: false, blocked_reason: 'unsupported_scheme', url: href, title: String(document.title || '') });
    }
    const title = String(document.title || '').trim();
    const challengeEl = document.querySelector(
      '#cf-challenge-running, [src*="challenges.cloudflare.com"], [src*="hcaptcha.com"], [src*="recaptcha"], .g-recaptcha, [data-sitekey], [name="cf-turnstile-response"]'
    );
    const bodyTextRaw = String((document.body && document.body.innerText) || '').trim();
    if (challengeEl || (/just a moment|verify you are human|checking your browser before accessing/i.test(title + '\n' + bodyTextRaw.slice(0, 1200)) && bodyTextRaw.length < 2000)) {
      return JSON.stringify({ ok: false, blocked_reason: 'challenge_gate', url: href, title });
    }
    const hasPw = Boolean(document.querySelector('input[type="password"]:not([disabled])'));
    const articleCandidate = document.querySelector('article, main, [role="main"], .article-body, .post-content');
    if (hasPw && !articleCandidate && bodyTextRaw.length < 1200) {
      return JSON.stringify({ ok: false, blocked_reason: 'login_wall', url: href, title });
    }
    const sel = window.getSelection ? String(window.getSelection() || '').trim() : '';
    let articleText = '';
    if (!sel) {
      const target = articleCandidate || document.body;
      if (target) {
        const clone = target.cloneNode(true);
        clone.querySelectorAll('script, style, noscript, nav, footer, aside, [aria-hidden="true"]').forEach(n => n.remove());
        articleText = String(clone.innerText || clone.textContent || '').replace(/\r\n/g, '\n').replace(/\n{3,}/g, '\n\n').trim().slice(0, 10000);
      }
    }
    return JSON.stringify({
      ok: true,
      url: href,
      title,
      selection_text: sel.slice(0, 8000),
      article_text: articleText,
      blocked_reason: ''
    });
  } catch (e) {
    return JSON.stringify({ ok: false, blocked_reason: '', error: String(e || 'clip failed') });
  }
})()"#
}

pub fn clip_active_tab_article_impl(
    app: &AppHandle,
    wv_state: &WebviewManagerState,
    tab_id: &str,
    user_action: bool,
) -> Result<serde_json::Value, String> {
    ensure_tab_is_active_for_clip(wv_state, tab_id, user_action)?;
    let label = tab_webview_label(tab_id);
    let Some(wv) = app.get_webview(&label) else {
        return Err("Active tab webview is not available".to_string());
    };
    let current_url = wv
        .url()
        .ok()
        .map(|u| u.to_string())
        .or_else(|| wv_state.tab_urls.lock().unwrap().get(tab_id).cloned())
        .unwrap_or_default();
    if !current_url.starts_with("http://") && !current_url.starts_with("https://") {
        return Err("Active-tab capture supports http(s) pages only".to_string());
    }

    let raw = eval_webview_script_string(&wv, build_clip_active_tab_js(), Duration::from_millis(2500))
        .ok_or_else(|| "Timed out reading visible article content".to_string())?;
    let parsed = decode_webview_json_value(&raw)
        .ok_or_else(|| "Failed to decode clipped page payload".to_string())?;
    let blocked_reason = parsed
        .get("blocked_reason")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_string();
    Ok(serde_json::json!({
        "ok": parsed.get("ok").and_then(|v| v.as_bool()).unwrap_or(false),
        "is_active_tab": true,
        "tab_id": tab_id,
        "url": parsed.get("url").and_then(|v| v.as_str()).unwrap_or(&current_url),
        "title": parsed.get("title").and_then(|v| v.as_str()).unwrap_or(""),
        "selection_text": parsed.get("selection_text").and_then(|v| v.as_str()).unwrap_or(""),
        "article_text": parsed.get("article_text").and_then(|v| v.as_str()).unwrap_or(""),
        "blocked_reason": blocked_reason,
    }))
}

fn decode_webview_json_value(raw_result: &str) -> Option<serde_json::Value> {
    serde_json::from_str::<String>(raw_result)
        .ok()
        .and_then(|inner| serde_json::from_str::<serde_json::Value>(&inner).ok())
        .or_else(|| serde_json::from_str::<serde_json::Value>(raw_result).ok())
}

fn eval_webview_script_string<R: tauri::Runtime>(
    webview: &tauri::Webview<R>,
    script: &str,
    timeout: Duration,
) -> Option<String> {
    let (tx, rx) = std::sync::mpsc::channel::<String>();

    #[cfg(windows)]
    {
        let script_owned = script.to_string();
        let tx_done = tx.clone();
        let res = webview.with_webview(move |platform_wv| unsafe {
            use webview2_com::ExecuteScriptCompletedHandler;
            use webview2_com::Microsoft::Web::WebView2::Win32::ICoreWebView2;
            use windows::core::PCWSTR;

            let controller = platform_wv.controller();
            if let Ok(core_wv) = controller.CoreWebView2() {
                let core_wv: ICoreWebView2 = core_wv;
                let mut js: Vec<u16> = script_owned.encode_utf16().collect();
                js.push(0);
                let tx_cb = tx_done.clone();
                let handler = ExecuteScriptCompletedHandler::create(Box::new(
                    move |_err_code, result_str: String| {
                        let _ = tx_cb.send(result_str);
                        Ok(())
                    },
                ));
                if core_wv.ExecuteScript(PCWSTR(js.as_ptr()), &handler).is_err() {
                    let _ = tx_done.send(String::new());
                }
            } else {
                let _ = tx_done.send(String::new());
            }
        });
        if res.is_err() {
            return None;
        }
    }

    #[cfg(target_os = "macos")]
    {
        let script_owned = script.to_string();
        let tx_done = tx.clone();
        let res = webview.with_webview(move |platform_wv| unsafe {
            use block2::RcBlock;
            use objc2::runtime::AnyObject;
            use objc2::AnyThread;
            use objc2_foundation::{
                NSError, NSJSONSerialization, NSJSONWritingOptions, NSString, NSUTF8StringEncoding,
            };
            use objc2_web_kit::{WKContentWorld, WKWebView};

            let wk_ptr = platform_wv.inner() as *const WKWebView;
            if wk_ptr.is_null() {
                let _ = tx_done.send(String::new());
                return;
            }
            let wk_webview: &WKWebView = &*wk_ptr;
            let tx_cb = tx_done.clone();
            let handler = RcBlock::new(move |val: *mut AnyObject, _err: *mut NSError| {
                let mut result_str = String::new();
                if !val.is_null() {
                    if let Ok(json_data) = NSJSONSerialization::dataWithJSONObject_options_error(
                        &*val,
                        NSJSONWritingOptions::FragmentsAllowed,
                    ) {
                        if let Some(json_ns_str) =
                            NSString::initWithData_encoding(NSString::alloc(), &json_data, NSUTF8StringEncoding)
                        {
                            result_str = json_ns_str.to_string();
                        }
                    }
                }
                let _ = tx_cb.send(result_str);
            });
            if let Some(mtm) = objc2_foundation::MainThreadMarker::new() {
                let capture_world =
                    WKContentWorld::worldWithName(&NSString::from_str("satz-capture"), mtm);
                wk_webview.evaluateJavaScript_inFrame_inContentWorld_completionHandler(
                    &NSString::from_str(&script_owned),
                    None,
                    &capture_world,
                    Some(&handler),
                );
            } else {
                let _ = tx_done.send(String::new());
            }
        });
        if res.is_err() {
            return None;
        }
    }

    #[cfg(not(any(windows, target_os = "macos")))]
    {
        let _ = (webview, script, tx);
        return None;
    }

    rx.recv_timeout(timeout).ok().filter(|s| !s.is_empty())
}

fn build_unsubscribe_actor_js(click_allowed: bool, hint_selector: Option<&str>) -> String {
    let click_flag = if click_allowed { "true" } else { "false" };
    let hint_json = serde_json::to_string(hint_selector.unwrap_or("")).unwrap_or_else(|_| "\"\"".to_string());
    format!(
        r#"(() => {{
  try {{
    if (window.top !== window.self) {{
      return JSON.stringify({{ status: 'ignored_subframe' }});
    }}
    const url = String(location.href || '');
    const title = String(document.title || '');
    const rawBody = document.body ? (document.body.innerText || '') : '';
    const excerpt = rawBody.replace(/\s+/g, ' ').trim().slice(0, 1200);
    const lowBody = excerpt.toLowerCase();
    const hintSelector = String({hint_json} || '').trim();

    const _computeSelector = (node) => {{
      if (!node || node.nodeType !== 1) return '';
      if (node.id) return '#' + CSS.escape(String(node.id));
      const dtid = node.getAttribute && node.getAttribute('data-testid');
      if (dtid) return '[data-testid="' + String(dtid).replace(/"/g, '\\"') + '"]';
      const nm = node.getAttribute && node.getAttribute('name');
      if (nm) return (node.tagName || 'button').toLowerCase() + '[name="' + String(nm).replace(/"/g, '\\"') + '"]';
      const al = node.getAttribute && node.getAttribute('aria-label');
      if (al && al.length <= 64) return (node.tagName || 'button').toLowerCase() + '[aria-label="' + String(al).replace(/"/g, '\\"') + '"]';
      const clsList = Array.from(node.classList || []).filter(c => c && !/^(is-|active|focus|hover)/.test(c)).slice(0, 2);
      const tag = (node.tagName || 'button').toLowerCase();
      return clsList.length ? tag + '.' + clsList.map(c => CSS.escape(c)).join('.') : tag;
    }};

    const passEls = Array.from(document.querySelectorAll('input[type="password"]')).filter(el => el.offsetParent !== null);
    const hasCaptchaEl = Boolean(document.querySelector('iframe[src*="recaptcha" i], iframe[src*="hcaptcha" i], iframe[src*="challenges.cloudflare.com" i], .cf-turnstile, [data-sitekey]'));
    const hasCaptchaTxt = /(verify you are human|complete the captcha|i am not a robot)/i.test(lowBody);
    if (passEls.length > 0 || hasCaptchaEl || hasCaptchaTxt) {{
      return JSON.stringify({{
        status: 'needs_user',
        reason: passEls.length > 0 ? 'login_required' : 'captcha_required',
        url, title, excerpt
      }});
    }}

    const strongPosRe = /\b(unsubscribe|opt[\s-]?out|abmelden|abbestellen|austragen|ja,\s*abmelden|jetzt\s+abmelden|unsubscribe\s+from\s+all|alle\s+abbestellen)\b/i;
    const confirmPosRe = /\b(confirm|bestätigen|speichern|save(?:\s+preferences)?|submit|einstellungen\s+speichern|apply)\b/i;
    const negRe = /\b(resubscribe|subscribe\s+again|wieder\s+anmelden|keep\s+receiving|weiter\s+erhalten|stay\s+subscribed|cancel|abbrechen|zurück|back|anmelden|login|sign\s+in|buy|kaufen|checkout|pay|bestellen|delete\s+account|konto\s+löschen|privacy|datenschutz|impressum|cookie|akzeptieren)\b/i;
    const doneRe = /(you have been unsubscribed|successfully unsubscribed|you are (?:now )?unsubscribed|your e-?mail(?: address)? has been removed|opt[\s-]?out confirmed|erfolgreich abgemeldet|sie wurden(?: erfolgreich)? abgemeldet|abmeldung(?: war)? erfolgreich|abmeldung bestätigt|vom newsletter abgemeldet|erfolgreich ausgetragen|keine (?:weiteren )?(?:e-?mails|newsletter) mehr)/i;
    const pageHasUnsubCtx = strongPosRe.test(lowBody) || /(preferences|einstellungen|newsletter)/i.test(lowBody);

    let bestEl = null;
    let bestScore = -1;
    let bestLabel = '';

    if (hintSelector) {{
      try {{
        const hinted = document.querySelector(hintSelector);
        if (hinted && !hinted.disabled) {{
          const st = window.getComputedStyle(hinted);
          const lbl = String(hinted.innerText || hinted.value || hinted.getAttribute('aria-label') || hinted.getAttribute('title') || 'Confirm').replace(/\s+/g, ' ').trim();
          if ((!st || (st.display !== 'none' && st.visibility !== 'hidden')) && !negRe.test(lbl)) {{
            bestEl = hinted;
            bestScore = 25;
            bestLabel = lbl.slice(0, 90);
          }}
        }}
      }} catch (_) {{}}
    }}

    const candidates = Array.from(document.querySelectorAll('button, input[type="submit"], input[type="button"], a[href], [role="button"]'));

    if (!bestEl) for (const el of candidates) {{
      const style = window.getComputedStyle(el);
      if (style && (style.display === 'none' || style.visibility === 'hidden')) continue;
      if (el.disabled) continue;
      const rect = el.getBoundingClientRect ? el.getBoundingClientRect() : {{ width: 1, height: 1 }};
      if (rect.width === 0 && rect.height === 0 && el.offsetParent === null) continue;

      const labelTxt = String(el.innerText || el.value || el.getAttribute('aria-label') || el.getAttribute('title') || '').replace(/\s+/g, ' ').trim();
      if (!labelTxt || labelTxt.length > 90) continue;
      if (negRe.test(labelTxt)) continue;

      let sc = 0;
      if (strongPosRe.test(labelTxt)) {{
        sc += 15;
      }} else if (confirmPosRe.test(labelTxt) && pageHasUnsubCtx) {{
        sc += 8;
      }} else {{
        continue;
      }}

      const tag = (el.tagName || '').toLowerCase();
      if (tag === 'button' || (tag === 'input' && (el.type === 'submit' || el.type === 'button'))) sc += 5;
      if (el.getAttribute('role') === 'button') sc += 3;

      if (sc > bestScore) {{
        bestScore = sc;
        bestEl = el;
        bestLabel = labelTxt;
      }}
    }}

    if (doneRe.test(lowBody) && bestScore < 15) {{
      return JSON.stringify({{ status: 'already_unsubscribed', url, title, excerpt }});
    }}

    const matchedSelector = bestEl ? _computeSelector(bestEl) : '';

    if (!{click_flag}) {{
      return JSON.stringify({{
        status: bestEl ? 'needs_confirmation' : 'manual_review',
        candidate_label: bestLabel,
        matched_selector: matchedSelector,
        url, title, excerpt
      }});
    }}

    if (bestEl && bestScore >= 8) {{
      // If preference radios/checkboxes offer "unsubscribe from all" / "alle abbestellen", select first
      const toggleInputs = Array.from(document.querySelectorAll('input[type="radio"], input[type="checkbox"]'));
      for (const ti of toggleInputs) {{
        if (ti.checked) continue;
        const wrap = ti.closest('label') || ti.parentElement;
        const lblFor = ti.id ? document.querySelector('label[for="' + CSS.escape(ti.id) + '"]') : null;
        const tTxt = String((lblFor && lblFor.innerText) || (wrap && wrap.innerText) || ti.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim();
        if (/(unsubscribe from all|all emails|alle abbestellen|von allen abmelden|alle e-?mails|keine e-?mails)/i.test(tTxt)) {{
          ti.click();
          break;
        }}
      }}
      if (typeof bestEl.scrollIntoView === 'function') {{
        bestEl.scrollIntoView({{ block: 'center', behavior: 'instant' }});
      }}
      bestEl.click();
      return JSON.stringify({{
        status: 'clicked',
        clicked_label: bestLabel,
        matched_selector: matchedSelector,
        url, title, excerpt
      }});
    }}

    return JSON.stringify({{
      status: 'manual_review',
      candidate_label: bestLabel,
      matched_selector: matchedSelector,
      url, title, excerpt
    }});
  }} catch (e) {{
    return JSON.stringify({{ status: 'error', reason: String(e), url: String(location.href || '') }});
  }}
}})()"#
    )
}

pub fn run_tab_unsubscribe_actor_impl(
    app: &AppHandle,
    db: &DbState,
    wv_state: &WebviewManagerState,
    tab_id: &str,
    raw_url: &str,
    wait_ms: u64,
    hint_selector: Option<&str>,
) -> Result<serde_json::Value, String> {
    let url_before = navigate_and_capture_tab_impl(app, db, wv_state, tab_id, raw_url, wait_ms)?;
    let label = tab_webview_label(tab_id);
    let Some(wv) = app.get_webview(&label) else {
        return Ok(serde_json::json!({
            "ok": false,
            "status": "error",
            "reason": "Tab webview unavailable after navigation",
            "url": url_before
        }));
    };

    let act_script = build_unsubscribe_actor_js(true, hint_selector);
    let raw_step1 = eval_webview_script_string(&wv, &act_script, Duration::from_millis(3500))
        .unwrap_or_default();
    let parsed_step1 = decode_webview_json_value(&raw_step1).unwrap_or_else(|| {
        serde_json::json!({
            "status": "manual_review",
            "url": url_before,
            "excerpt": ""
        })
    });

    let step1_status = parsed_step1
        .get("status")
        .and_then(|v| v.as_str())
        .unwrap_or("manual_review")
        .to_string();
    let step1_selector = parsed_step1
        .get("matched_selector")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_string();

    if step1_status == "clicked" {
        std::thread::sleep(Duration::from_millis(1800));
        let verify_script = build_unsubscribe_actor_js(false, None);
        let raw_step2 = eval_webview_script_string(&wv, &verify_script, Duration::from_millis(3000))
            .unwrap_or_default();
        let parsed_step2 = decode_webview_json_value(&raw_step2);

        let cur_url = wv
            .url()
            .ok()
            .map(|u| u.to_string())
            .unwrap_or_else(|| url_before.clone());
        let (tx, rx) = std::sync::mpsc::channel();
        trigger_dom_capture_with_completion(app.clone(), wv, tab_id.to_string(), cur_url.clone(), Some(tx));
        let _ = rx.recv_timeout(Duration::from_millis(1200));

        let final_status = parsed_step2
            .as_ref()
            .and_then(|v| v.get("status"))
            .and_then(|v| v.as_str())
            .unwrap_or("clicked")
            .to_string();
        let final_url = parsed_step2
            .as_ref()
            .and_then(|v| v.get("url"))
            .and_then(|v| v.as_str())
            .unwrap_or(&cur_url)
            .to_string();
        let final_title = parsed_step2
            .as_ref()
            .and_then(|v| v.get("title"))
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string();
        let final_excerpt = parsed_step2
            .as_ref()
            .and_then(|v| v.get("excerpt"))
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string();

        return Ok(serde_json::json!({
            "ok": true,
            "status": "clicked",
            "clicked_label": parsed_step1.get("clicked_label").and_then(|v| v.as_str()).unwrap_or(""),
            "matched_selector": step1_selector,
            "url_before": url_before,
            "final_status": final_status,
            "url": final_url,
            "title": final_title,
            "excerpt": final_excerpt
        }));
    }

    Ok(serde_json::json!({
        "ok": true,
        "status": step1_status,
        "reason": parsed_step1.get("reason").and_then(|v| v.as_str()).unwrap_or(""),
        "candidate_label": parsed_step1.get("candidate_label").and_then(|v| v.as_str()).unwrap_or(""),
        "matched_selector": step1_selector,
        "url": parsed_step1.get("url").and_then(|v| v.as_str()).unwrap_or(&url_before),
        "title": parsed_step1.get("title").and_then(|v| v.as_str()).unwrap_or(""),
        "excerpt": parsed_step1.get("excerpt").and_then(|v| v.as_str()).unwrap_or("")
    }))
}

fn handle_captured_dom_json<R: tauri::Runtime>(
    app: &AppHandle<R>,
    tab_id: &str,
    fallback_url: &str,
    raw_result: &str,
) {
    // WebView2 ExecuteScript and macOS NSJSONSerialization with FragmentsAllowed return a JSON-encoded string literal;
    // also support a direct JSON object if a runtime returns an unquoted JSON string.
    let parsed_val: Option<serde_json::Value> = decode_webview_json_value(raw_result);

    if let Some(parsed) = parsed_val {
        if parsed.is_object() {
            let url = parsed
                .get("url")
                .and_then(|v| v.as_str())
                .unwrap_or(fallback_url);
            let title = parsed.get("title").and_then(|v| v.as_str()).unwrap_or("");
            let has_password_field = parsed
                .get("has_password_field")
                .and_then(|v| v.as_bool())
                .unwrap_or(false);
            let favicon_url = parsed
                .get("favicon_url")
                .and_then(|v| v.as_str())
                .map(|s| s.trim().to_string())
                .filter(|s| {
                    !s.is_empty()
                        && s.len() <= 262_144
                        && (s.starts_with("http://")
                            || s.starts_with("https://")
                            || s.starts_with("data:image/"))
                });
            let visible_text = parsed.get("visible_text").and_then(|v| v.as_str());
            let html = parsed.get("html").and_then(|v| v.as_str());
            let findings = parsed.get("findings").cloned();
            let elements = parsed.get("elements").cloned();

            if let Some(wv_state) = app.try_state::<WebviewManagerState>() {
                use std::collections::hash_map::DefaultHasher;
                use std::hash::{Hash, Hasher};
                let mut hasher = DefaultHasher::new();
                visible_text.unwrap_or("").hash(&mut hasher);
                html.unwrap_or("").hash(&mut hasher);
                let text_hash = hasher.finish();
                let captured_at = std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .unwrap_or_default()
                    .as_secs();
                wv_state.capture_cache.lock().unwrap().insert(
                    tab_id.to_string(),
                    TabCaptureCacheEntry {
                        tab_id: tab_id.to_string(),
                        url: url.to_string(),
                        captured_at,
                        text_hash,
                    },
                );
                let snap = serde_json::json!({
                    "tab_id": tab_id,
                    "url": url,
                    "title": title,
                    "visible_text": visible_text.unwrap_or(""),
                    "findings": findings.clone().unwrap_or_else(|| serde_json::json!([])),
                    "elements": elements.clone().unwrap_or_else(|| serde_json::json!([])),
                    "captured_at": captured_at,
                });
                wv_state
                    .last_captures
                    .lock()
                    .unwrap()
                    .insert(tab_id.to_string(), snap);
            }

            if let Some(db) = app.try_state::<DbState>() {
                let url_opt = if url.is_empty() { None } else { Some(url) };
                let title_opt = if title.is_empty() { None } else { Some(title) };
                if url_opt.is_some() || title_opt.is_some() {
                    let _ = db.record_tab_navigation_or_title(tab_id, url_opt, title_opt);
                }
            }

            let _ = app.emit(
                "tab-page-event",
                TabPageEventPayload {
                    tab_id: tab_id.to_string(),
                    event_type: "dom_captured".to_string(),
                    url: Some(url.to_string()),
                    title: if title.is_empty() {
                        None
                    } else {
                        Some(title.to_string())
                    },
                    has_password_field: Some(has_password_field),
                    favicon_url,
                },
            );

            post_ingest_to_sidecar(
                app,
                tab_id,
                url,
                title,
                visible_text,
                html,
                findings,
                elements,
                Some("dom"),
            );
            return;
        }
    }
    post_ingest_to_sidecar(
        app,
        tab_id,
        fallback_url,
        "",
        None,
        None,
        None,
        None,
        Some("timeout"),
    );
}

#[allow(clippy::too_many_arguments)]
fn post_ingest_to_sidecar<R: tauri::Runtime>(
    app: &AppHandle<R>,
    tab_id: &str,
    url: &str,
    title: &str,
    visible_text: Option<&str>,
    html: Option<&str>,
    findings: Option<serde_json::Value>,
    elements: Option<serde_json::Value>,
    capture_mode: Option<&str>,
) {
    let source = if let Some(db) = app.try_state::<DbState>() {
        db.get_latest_source_for_tab(tab_id).ok().flatten()
    } else {
        None
    };

    let Some(src) = source else {
        return;
    };

    let capped_html = html.map(|h| truncate_utf8(h, 1_500_000));
    let capped_visible = visible_text.map(|v| truncate_utf8(v, 120_000));

    let captured_len = capped_visible
        .map(|v| v.len())
        .or_else(|| capped_html.map(|h| h.len()))
        .unwrap_or(0);

    if captured_len > 0 {
        if let Some(db) = app.try_state::<DbState>() {
            let _ = db.mark_source_captured(&src.id, captured_len);
        }
    }

    let payload = serde_json::json!({
        "conversation_id": src.conversation_id,
        "source_id": src.id,
        "url": if url.is_empty() { &src.url } else { url },
        "title": if title.is_empty() { &src.title } else { title },
        "visible_text": capped_visible,
        "html": capped_html,
        "findings": findings,
        "elements": elements,
        "capture_mode": capture_mode.unwrap_or("dom"),
    });

    let (port, token) = sidecar_port_and_token(app);
    if port == 0 || token.is_empty() {
        return;
    }
    let addr_str = format!("127.0.0.1:{}", port);
    let Ok(sock_addr) = addr_str.parse() else {
        return;
    };

    let body_bytes = payload.to_string().into_bytes();
    if let Ok(mut stream) = TcpStream::connect_timeout(&sock_addr, Duration::from_millis(800)) {
        let _ = stream.set_write_timeout(Some(Duration::from_secs(3)));
        let _ = stream.set_read_timeout(Some(Duration::from_secs(3)));
        let req = format!(
            "POST /ingest HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nX-Satz-Token: {}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
            port,
            token,
            body_bytes.len()
        );
        let _ = stream.write_all(req.as_bytes());
        let _ = stream.write_all(&body_bytes);
        let mut resp = Vec::new();
        let _ = stream.read_to_end(&mut resp);
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TabActionPayload {
    #[serde(default)]
    pub expected_origin: String,
    #[serde(default)]
    pub eid: String,
    #[serde(default)]
    pub action_kind: String,
    #[serde(default)]
    pub value: String,
    #[serde(default)]
    pub element_label: String,
    #[serde(default)]
    pub selector_hint: Option<serde_json::Value>,
}

pub fn build_tab_action_js(action: &TabActionPayload) -> String {
    let orig_json = serde_json::to_string(&action.expected_origin).unwrap_or_else(|_| "\"\"".to_string());
    let eid_json = serde_json::to_string(&action.eid).unwrap_or_else(|_| "\"\"".to_string());
    let kind_json = serde_json::to_string(&action.action_kind).unwrap_or_else(|_| "\"click\"".to_string());
    let val_json = serde_json::to_string(&action.value).unwrap_or_else(|_| "\"\"".to_string());
    let lbl_json = serde_json::to_string(&action.element_label).unwrap_or_else(|_| "\"\"".to_string());
    let hint_json = serde_json::to_string(
        action
            .selector_hint
            .as_ref()
            .unwrap_or(&serde_json::Value::Null),
    )
    .unwrap_or_else(|_| "null".to_string());

    format!(
        r##"(() => {{
  try {{
    if (window.top !== window.self) {{
      return JSON.stringify({{ ok: false, status: 'ignored_subframe', error: 'Top-frame required.' }});
    }}
    const expectedOrigin = {orig_json};
    if (expectedOrigin && window.location.origin !== expectedOrigin) {{
      return JSON.stringify({{
        ok: false,
        status: 'origin_mismatch',
        error: 'Origin changed since action was proposed (' + window.location.origin + ' != ' + expectedOrigin + ').'
      }});
    }}
    const targetEid = {eid_json};
    const actionKind = String({kind_json} || 'click').toLowerCase();
    const targetValue = String({val_json} || '');
    const targetLabel = String({lbl_json} || '').trim();
    const hint = {hint_json};

    if (actionKind === 'scroll') {{
      const dy = targetValue === 'up' ? -520 : 520;
      window.scrollBy({{ top: dy, behavior: 'instant' }});
      return JSON.stringify({{
        ok: true,
        status: 'scrolled',
        action_kind: 'scroll',
        clicked_label: targetValue || 'down',
        url: String(location.href || ''),
        title: String(document.title || '')
      }});
    }}

    let el = null;
    if (targetEid) {{
      try {{
        el = document.querySelector('[data-satz-eid="' + CSS.escape(targetEid) + '"]');
      }} catch (_) {{}}
    }}
    if (!el && hint && typeof hint === 'object') {{
      if (hint.selector || hint.css) {{
        try {{ el = document.querySelector(String(hint.selector || hint.css)); }} catch (_) {{}}
      }}
      if (!el && hint.id) el = document.getElementById(String(hint.id));
      if (!el && hint.name) {{
        try {{ el = document.querySelector('[name="' + CSS.escape(String(hint.name)) + '"]'); }} catch (_) {{}}
      }}
      if (!el && hint.aria_label) {{
        try {{ el = document.querySelector('[aria-label="' + CSS.escape(String(hint.aria_label)) + '"]'); }} catch (_) {{}}
      }}
    }} else if (!el && typeof hint === 'string' && hint.trim()) {{
      try {{ el = document.querySelector(hint.trim()); }} catch (_) {{}}
    }}
    if (!el && targetLabel) {{
      const lowTarget = targetLabel.toLowerCase();
      const cands = Array.from(document.querySelectorAll('button, input, select, textarea, a[href], [contenteditable="true"], [role="button"], [role="tab"], [role="checkbox"], [role="radio"], [role="combobox"], [role="switch"], [role="searchbox"], [role="menuitem"]'));
      for (const c of cands) {{
        const cTxt = String(c.innerText || c.value || c.getAttribute('aria-label') || c.getAttribute('placeholder') || c.getAttribute('title') || '').replace(/\s+/g, ' ').trim().toLowerCase();
        if (cTxt && (cTxt === lowTarget || cTxt.includes(lowTarget))) {{
          el = c;
          break;
        }}
      }}
    }}
    if (!el) {{
      return JSON.stringify({{ ok: false, status: 'not_found', error: 'Target element not found on current page.' }});
    }}

    const tag = (el.tagName || '').toLowerCase();
    const tp = (el.type || '').toLowerCase();
    const ac = (el.getAttribute('autocomplete') || '').toLowerCase();
    if (tp === 'password' || /(current-password|new-password|cc-number|cc-csc)/i.test(ac)) {{
      return JSON.stringify({{ ok: false, status: 'blocked_sensitive', error: 'Password and payment credential fields cannot be targeted by tab actions.' }});
    }}
    if (el.disabled) {{
      return JSON.stringify({{ ok: false, status: 'disabled', error: 'Target element is disabled.' }});
    }}

    if (typeof el.scrollIntoView === 'function') {{
      el.scrollIntoView({{ block: 'center', behavior: 'instant' }});
    }}

    const usedLabel = String(el.innerText || el.value || el.getAttribute('aria-label') || el.getAttribute('placeholder') || targetLabel || targetEid).replace(/\s+/g, ' ').trim().slice(0, 80);
    const _computeSelector = (node) => {{
      if (!node || node.nodeType !== 1) return '';
      if (node.id) return '#' + CSS.escape(String(node.id));
      const dtid = node.getAttribute && node.getAttribute('data-testid');
      if (dtid) return '[data-testid="' + String(dtid).replace(/"/g, '\\"') + '"]';
      const nm = node.getAttribute && node.getAttribute('name');
      if (nm) return (node.tagName || 'button').toLowerCase() + '[name="' + String(nm).replace(/"/g, '\\"') + '"]';
      const al = node.getAttribute && node.getAttribute('aria-label');
      if (al && al.length <= 64) return (node.tagName || 'button').toLowerCase() + '[aria-label="' + String(al).replace(/"/g, '\\"') + '"]';
      const clsList = Array.from(node.classList || []).filter(c => c && !/^(is-|active|focus|hover)/.test(c)).slice(0, 2);
      const t = (node.tagName || 'button').toLowerCase();
      return clsList.length ? t + '.' + clsList.map(c => CSS.escape(c)).join('.') : t;
    }};
    const matchedSelector = _computeSelector(el);
    const _triggerSubmit = (targetEl) => {{
      const evInit = {{ key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true, cancelable: true }};
      targetEl.dispatchEvent(new KeyboardEvent('keydown', evInit));
      targetEl.dispatchEvent(new KeyboardEvent('keypress', evInit));
      targetEl.dispatchEvent(new KeyboardEvent('keyup', evInit));
      const form = targetEl.form || (targetEl.closest ? targetEl.closest('form') : null);
      if (form) {{
        if (typeof form.requestSubmit === 'function') {{
          form.requestSubmit();
        }} else {{
          const subBtn = form.querySelector('button[type="submit"], input[type="submit"]');
          if (subBtn) subBtn.click();
          else if (typeof form.submit === 'function') form.submit();
        }}
      }}
    }};

    if (actionKind === 'submit' || actionKind === 'press_enter') {{
      try {{ el.focus(); }} catch (_) {{}}
      _triggerSubmit(el);
      return JSON.stringify({{
        ok: true,
        status: 'submitted',
        action_kind: actionKind,
        clicked_label: usedLabel,
        matched_selector: matchedSelector,
        value_after: String(el.value || el.innerText || '').slice(0, 80),
        url: String(location.href || ''),
        title: String(document.title || '')
      }});
    }}

    if (actionKind === 'fill' || actionKind === 'fill_submit' || actionKind === 'type' || actionKind === 'input') {{
      try {{ el.focus(); }} catch (_) {{}}
      if (el.isContentEditable || (tag !== 'input' && tag !== 'textarea')) {{
        el.textContent = targetValue;
      }} else {{
        const proto = tag === 'textarea' ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;
        const desc = Object.getOwnPropertyDescriptor(proto, 'value');
        if (desc && desc.set) {{ desc.set.call(el, targetValue); }} else {{ el.value = targetValue; }}
      }}
      el.dispatchEvent(new Event('input', {{ bubbles: true }}));
      el.dispatchEvent(new Event('change', {{ bubbles: true }}));
      const submitAfter = actionKind === 'fill_submit' || Boolean(hint && typeof hint === 'object' && hint.submit);
      if (submitAfter) {{
        _triggerSubmit(el);
      }}
      return JSON.stringify({{
        ok: true,
        status: submitAfter ? 'submitted' : 'filled',
        action_kind: actionKind,
        clicked_label: usedLabel,
        matched_selector: matchedSelector,
        value_after: String(el.value || el.innerText || '').slice(0, 80),
        url: String(location.href || ''),
        title: String(document.title || '')
      }});
    }}

    if (actionKind === 'select' && tag === 'select') {{
      let matchedVal = '';
      const want = targetValue.toLowerCase();
      for (const opt of Array.from(el.options || [])) {{
        const ot = String(opt.text || '').trim().toLowerCase();
        const ov = String(opt.value || '').trim().toLowerCase();
        if (ov === want || ot === want || ot.includes(want)) {{
          matchedVal = opt.value;
          break;
        }}
      }}
      if (!matchedVal && el.options && el.options.length > 0 && want) {{
        return JSON.stringify({{ ok: false, status: 'option_not_found', error: 'Option "' + targetValue + '" not found in dropdown.' }});
      }}
      if (matchedVal) el.value = matchedVal;
      el.dispatchEvent(new Event('input', {{ bubbles: true }}));
      el.dispatchEvent(new Event('change', {{ bubbles: true }}));
      const selOpt = el.options && el.selectedIndex >= 0 ? el.options[el.selectedIndex] : null;
      return JSON.stringify({{
        ok: true,
        status: 'selected',
        action_kind: 'select',
        clicked_label: usedLabel,
        matched_selector: matchedSelector,
        value_after: selOpt ? String(selOpt.text || selOpt.value || '') : String(el.value || ''),
        url: String(location.href || ''),
        title: String(document.title || '')
      }});
    }}

    if (actionKind === 'check' || actionKind === 'uncheck' || actionKind === 'toggle') {{
      const isChecked = Boolean(el.checked || el.getAttribute('aria-checked') === 'true');
      const wantChecked = actionKind === 'check' ? true : (actionKind === 'uncheck' ? false : !isChecked);
      if (isChecked !== wantChecked) {{
        el.click();
      }}
      return JSON.stringify({{
        ok: true,
        status: wantChecked ? 'checked' : 'unchecked',
        action_kind: actionKind,
        clicked_label: usedLabel,
        matched_selector: matchedSelector,
        value_after: String(Boolean(el.checked || el.getAttribute('aria-checked') === 'true')),
        url: String(location.href || ''),
        title: String(document.title || '')
      }});
    }}

    el.click();
    return JSON.stringify({{
      ok: true,
      status: 'clicked',
      action_kind: 'click',
      clicked_label: usedLabel,
      matched_selector: matchedSelector,
      url: String(location.href || ''),
      title: String(document.title || '')
    }});
  }} catch (e) {{
    return JSON.stringify({{ ok: false, status: 'error', error: String(e), url: String(location.href || '') }});
  }}
}})()"##
    )
}

pub fn validate_expected_http_origin(raw_origin: &str) -> Result<String, String> {
    let trimmed = raw_origin.trim();
    if trimmed.is_empty() {
        return Err("expected_origin is required for tab actions.".to_string());
    }
    let parsed = Url::parse(trimmed)
        .map_err(|_| "expected_origin must be a valid http(s) origin.".to_string())?;
    let scheme = parsed.scheme().to_ascii_lowercase();
    if scheme != "http" && scheme != "https" {
        return Err("expected_origin must use http:// or https://.".to_string());
    }
    if parsed.host_str().is_none() {
        return Err("expected_origin must include a valid host.".to_string());
    }
    Ok(parsed.origin().ascii_serialization())
}

pub fn run_tab_action_impl(
    app: &AppHandle,
    db: &DbState,
    wv_state: &WebviewManagerState,
    tab_id: &str,
    action: &TabActionPayload,
) -> Result<serde_json::Value, String> {
    let is_capture_products = action.action_kind.eq_ignore_ascii_case("capture_products");
    if !is_capture_products {
        validate_expected_http_origin(&action.expected_origin)?;
    }

    let label = tab_webview_label(tab_id);
    if app.get_webview(&label).is_none() {
        let tab_url = db
            .get_tab(tab_id)
            .map_err(|e| e.to_string())?
            .map(|t| t.url)
            .unwrap_or_default();
        if tab_url.starts_with("http://") || tab_url.starts_with("https://") {
            let _ = navigate_and_capture_tab_impl(app, db, wv_state, tab_id, &tab_url, 1800);
        }
    }

    let Some(wv) = app.get_webview(&label) else {
        return Ok(serde_json::json!({
            "ok": false,
            "status": "unavailable",
            "error": "Tab webview is not mounted."
        }));
    };

    if action.action_kind.eq_ignore_ascii_case("capture_products") {
        let script = build_shop_capture_js(&action.expected_origin);
        let raw_res = eval_webview_script_string(&wv, &script, Duration::from_millis(5000))
            .unwrap_or_default();
        if let Some(parsed) = decode_webview_json_value(&raw_res) {
            return Ok(parsed);
        }
        return Ok(serde_json::json!({
            "ok": false,
            "status": "error",
            "action_kind": "capture_products",
            "error": "WebView returned empty capture result."
        }));
    }

    let script = build_tab_action_js(action);
    let raw_res = eval_webview_script_string(&wv, &script, Duration::from_millis(3500))
        .unwrap_or_default();
    let parsed = decode_webview_json_value(&raw_res).unwrap_or_else(|| {
        serde_json::json!({
            "ok": false,
            "status": "error",
            "error": "WebView returned empty action result."
        })
    });

    let act_ok = parsed.get("ok").and_then(|v| v.as_bool()).unwrap_or(false);
    if act_ok {
        std::thread::sleep(Duration::from_millis(1300));
        let cur_url = wv.url().ok().map(|u| u.to_string()).unwrap_or_default();
        let (tx, rx) = std::sync::mpsc::channel();
        trigger_dom_capture_with_completion(app.clone(), wv, tab_id.to_string(), cur_url.clone(), Some(tx));
        let _ = rx.recv_timeout(Duration::from_millis(1200));

        let excerpt = wv_state
            .last_captures
            .lock()
            .unwrap()
            .get(tab_id)
            .and_then(|snap| snap.get("visible_text"))
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .chars()
            .take(500)
            .collect::<String>();

        return Ok(serde_json::json!({
            "ok": true,
            "status": parsed.get("status").and_then(|v| v.as_str()).unwrap_or("ok"),
            "action_kind": parsed.get("action_kind").and_then(|v| v.as_str()).unwrap_or(&action.action_kind),
            "clicked_label": parsed.get("clicked_label").and_then(|v| v.as_str()).unwrap_or(&action.element_label),
            "matched_selector": parsed.get("matched_selector").and_then(|v| v.as_str()).unwrap_or(""),
            "value_after": parsed.get("value_after").and_then(|v| v.as_str()).unwrap_or(""),
            "url": parsed.get("url").and_then(|v| v.as_str()).unwrap_or(&cur_url),
            "title": parsed.get("title").and_then(|v| v.as_str()).unwrap_or(""),
            "excerpt": excerpt
        }));
    }

    Ok(parsed)
}

const SHOP_CAPTURE_JS: &str = include_str!("shop_capture.js");

/// v0.27 M0: fixed, versioned, read-only shop capture engine parameterized solely by an escaped
/// `expected_origin` JSON literal. Pages cannot inspect, modify, or replace it.
pub fn build_shop_capture_js(expected_origin: &str) -> String {
    let orig_json = serde_json::to_string(expected_origin.trim()).unwrap_or_else(|_| "\"\"".to_string());
    SHOP_CAPTURE_JS.replace("__SATZ_SHOP_ORIGIN__", &orig_json)
}

const FIND_IN_PAGE_JS: &str = include_str!("find_in_page.js");

/// v0.24 F1: the fixed find-in-page engine with its three arguments substituted as JSON literals. The query is
/// never spliced in as code: `serde_json::to_string` yields a quoted, escaped string literal.
pub fn build_find_in_page_js(op: &str, query: &str, match_case: bool) -> String {
    let op = match op {
        "next" | "prev" | "clear" => op,
        _ => "search",
    };
    let q: String = query.chars().take(256).collect();
    FIND_IN_PAGE_JS
        .replace("__SATZ_FIND_OP__", &serde_json::to_string(op).unwrap_or_else(|_| "\"search\"".into()))
        .replace("__SATZ_FIND_QUERY__", &serde_json::to_string(&q).unwrap_or_else(|_| "\"\"".into()))
        .replace("__SATZ_FIND_CASE__", if match_case { "true" } else { "false" })
}

/// Runs the find engine in a mounted site-tab webview. Never mounts or navigates a tab, and never re-captures the
/// DOM (find is read-only and must stay fast while the user types).
pub fn find_in_tab_impl(app: &AppHandle, tab_id: &str, op: &str, query: &str, match_case: bool) -> serde_json::Value {
    let label = tab_webview_label(tab_id);
    let Some(wv) = app.get_webview(&label) else {
        return serde_json::json!({ "ok": false, "status": "unavailable", "total": 0, "index": 0 });
    };
    let script = build_find_in_page_js(op, query, match_case);
    let raw = eval_webview_script_string(&wv, &script, Duration::from_millis(1500)).unwrap_or_default();
    decode_webview_json_value(&raw)
        .unwrap_or_else(|| serde_json::json!({ "ok": false, "status": "error", "total": 0, "index": 0 }))
}

pub fn build_translate_extract_js() -> String {
    String::from(
        r##"(() => {
  try {
    if (window.top !== window.self) {
      return JSON.stringify({ ok: false, error: 'Top frame required.' });
    }
    const curUrl = String(location.href || '');
    const htmlLang = String(document.documentElement.getAttribute('lang') || '').trim();
    if (
      window.__satzTr &&
      window.__satzTr.url === curUrl &&
      Object.keys(window.__satzTr.blocks || {}).length > 0
    ) {
      return JSON.stringify({
        ok: true,
        already_extracted: true,
        showing_translated: Boolean(window.__satzTr.showingTranslated),
        has_cached_translation: Boolean(window.__satzTr.hasApplied),
        url: curUrl,
        title: String(window.__satzTr.origTitle || document.title || ''),
        html_lang: htmlLang,
        block_count: Object.keys(window.__satzTr.blocks).length,
        blocks: window.__satzTr.lastExtractedBlocks || []
      });
    }

    const SKIP_TAGS = new Set([
      'SCRIPT','STYLE','NOSCRIPT','SVG','MATH','CODE','PRE','KBD','SAMP',
      'CANVAS','VIDEO','AUDIO','TEXTAREA','IFRAME','OBJECT','EMBED','TIME'
    ]);
    const BLOCK_TAGS = new Set([
      'P','H1','H2','H3','H4','H5','H6','LI','TD','TH','DT','DD',
      'BLOCKQUOTE','FIGCAPTION','CAPTION','LABEL','BUTTON','SUMMARY',
      'LEGEND','OPTION','ARTICLE','SECTION','HEADER','FOOTER','MAIN',
      'ASIDE','NAV','DIV','UL','OL','TABLE','TR','THEAD','TBODY','DL','FORM'
    ]);

    function isSkippableNode(el) {
      if (!el || el.nodeType !== 1) return true;
      const tag = el.tagName ? el.tagName.toUpperCase() : '';
      if (SKIP_TAGS.has(tag)) return true;
      if (tag === 'INPUT') {
        const tp = String(el.type || 'text').toLowerCase();
        return !(tp === 'button' || tp === 'submit' || tp === 'reset');
      }
      if (el.getAttribute && (el.getAttribute('translate') === 'no' || el.isContentEditable)) return true;
      if (el.classList && (el.classList.contains('notranslate') || el.classList.contains('CodeMirror') || el.classList.contains('monaco-editor'))) return true;
      try {
        const st = getComputedStyle(el);
        if (st && (st.display === 'none' || st.visibility === 'hidden' || st.opacity === '0')) return true;
      } catch (_e) {}
      return false;
    }

    const store = {
      url: curUrl,
      origTitle: String(document.title || ''),
      showingTranslated: false,
      hasApplied: false,
      blocks: {},
      lastTranslations: {},
      lastExtractedBlocks: []
    };
    const seenTextNodes = new WeakSet();
    const collected = [];
    let seq = 0;

    function hasChildBlock(el) {
      for (const ch of el.children) {
        if (BLOCK_TAGS.has(ch.tagName.toUpperCase())) return true;
        if (hasChildBlock(ch)) return true;
      }
      return false;
    }

    function collectInlineTextNodes(el, list) {
      if (!el || isSkippableNode(el)) return;
      for (const child of el.childNodes) {
        if (child.nodeType === 3) {
          if (seenTextNodes.has(child)) continue;
          const v = String(child.nodeValue || '');
          if (v.trim()) list.push(child);
        } else if (child.nodeType === 1) {
          collectInlineTextNodes(child, list);
        }
      }
    }

    function extractLeafBlock(el) {
      if (!el || isSkippableNode(el)) return;
      if (hasChildBlock(el)) return;

      const origNodes = [];
      const outerNodes = [];
      const inlineSlots = [];
      let serialized = '';
      let inlineIdx = 0;

      for (const ch of el.childNodes) {
        if (ch.nodeType === 3) {
          if (seenTextNodes.has(ch)) continue;
          const raw = String(ch.nodeValue || '');
          if (!raw.trim()) continue;
          origNodes.push({ node: ch, orig: raw });
          outerNodes.push(ch);
          serialized += (serialized && !/\s$/.test(serialized) && !/^\s/.test(raw) ? ' ' : '') + raw.replace(/\s+/g, ' ').trim();
        } else if (ch.nodeType === 1 && !isSkippableNode(ch)) {
          const innerNodes = [];
          collectInlineTextNodes(ch, innerNodes);
          const innerText = innerNodes.map((n) => String(n.nodeValue || '').replace(/\s+/g, ' ').trim()).filter(Boolean).join(' ');
          if (!innerText) continue;
          innerNodes.forEach((n) => origNodes.push({ node: n, orig: String(n.nodeValue || '') }));
          const slotId = inlineIdx++;
          inlineSlots.push({ slotId, nodes: innerNodes });
          const sep = serialized && !/\s$/.test(serialized) ? ' ' : '';
          serialized += `${sep}[[${slotId}]]${innerText}[[/${slotId}]]`;
        }
      }

      const plainCheck = serialized.replace(/\[\[\/?\d+\]\]/g, '').trim();
      if (!plainCheck || plainCheck.length < 2 || !/[A-Za-z\u00C0-\u024F\u0400-\u04FF\u0600-\u06FF\u3040-\u9FFF\uAC00-\uD7AF\u0370-\u03FF\u0590-\u05FF\u0E00-\u0E7F]/.test(plainCheck)) {
        return;
      }

      origNodes.forEach((item) => seenTextNodes.add(item.node));
      const rect = el.getBoundingClientRect ? el.getBoundingClientRect() : { top: 0, bottom: 0 };
      const vh = window.innerHeight || 900;
      const bid = `b${seq++}`;
      store.blocks[bid] = {
        el,
        origNodes,
        outerNodes,
        inlineSlots,
        isPlaceholder: false
      };
      collected.push({
        id: bid,
        text: serialized.slice(0, 3600),
        viewport: rect.bottom >= 0 && rect.top <= vh
      });
    }

    const candidates = document.querySelectorAll(
      'h1,h2,h3,h4,h5,h6,p,li,td,th,dt,dd,blockquote,figcaption,caption,label,button,summary,legend,a,option,span,div'
    );
    for (const el of candidates) {
      extractLeafBlock(el);
    }

    // Safe placeholders on visible inputs (never reading input .value!)
    const inputs = document.querySelectorAll('input[placeholder], textarea[placeholder]');
    for (const inp of inputs) {
      if (isSkippableNode(inp)) continue;
      const ph = String(inp.getAttribute('placeholder') || '').trim();
      if (!ph || ph.length < 2) continue;
      const rect = inp.getBoundingClientRect ? inp.getBoundingClientRect() : { top: 0, bottom: 0 };
      const vh = window.innerHeight || 900;
      const bid = `b${seq++}`;
      store.blocks[bid] = { el: inp, origAttr: ph, isPlaceholder: true };
      collected.push({
        id: bid,
        text: ph.slice(0, 300),
        viewport: rect.bottom >= 0 && rect.top <= vh
      });
    }

    // Prioritize visible viewport items first and cap total extracted text safely
    collected.sort((a, b) => (a.viewport === b.viewport ? 0 : (a.viewport ? -1 : 1)));
    const finalBlocks = [];
    let charBudget = 0;
    for (const blk of collected) {
      if (finalBlocks.length >= 750 || charBudget + blk.text.length > 42000) break;
      finalBlocks.push(blk);
      charBudget += blk.text.length;
    }

    store.lastExtractedBlocks = finalBlocks;
    window.__satzTr = store;
    return JSON.stringify({
      ok: true,
      already_extracted: false,
      showing_translated: false,
      has_cached_translation: false,
      url: curUrl,
      title: store.origTitle,
      html_lang: htmlLang,
      block_count: finalBlocks.length,
      blocks: finalBlocks
    });
  } catch (e) {
    return JSON.stringify({ ok: false, error: String(e) });
  }
})()"##,
    )
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum TranslateApplyMode {
    Apply,
    Restore,
    Reapply,
}

impl TranslateApplyMode {
    pub fn parse(raw: &str) -> Result<Self, String> {
        match raw.trim().to_ascii_lowercase().as_str() {
            "apply" => Ok(Self::Apply),
            "restore" => Ok(Self::Restore),
            "reapply" => Ok(Self::Reapply),
            other => Err(format!("Unsupported translation mode: {}", other)),
        }
    }
}

pub fn build_translate_apply_js(
    mode: &str,
    segments: Option<&serde_json::Value>,
) -> Result<String, String> {
    let parsed_mode = TranslateApplyMode::parse(mode)?;
    let segs_obj = match segments {
        Some(serde_json::Value::Object(map)) => serde_json::Value::Object(map.clone()),
        _ => serde_json::Value::Object(serde_json::Map::new()),
    };
    let args_json = serde_json::to_string(&serde_json::json!({
        "mode": parsed_mode,
        "segments": segs_obj,
    }))
    .map_err(|e| e.to_string())?
    .replace('<', "\\u003c")
    .replace('>', "\\u003e")
    .replace('\u{2028}', "\\u2028")
    .replace('\u{2029}', "\\u2029");

    let tpl = r##"(() => {
  try {
    if (window.top !== window.self) {
      return JSON.stringify({ ok: false, error: 'Top frame required.' });
    }
    const __satzArgs = __SATZ_ARGS__;
    const mode = __satzArgs.mode;
    const segments = (__satzArgs.segments && typeof __satzArgs.segments === 'object') ? __satzArgs.segments : {};
    const store = window.__satzTr;
    if (!store) {
      return JSON.stringify({ ok: false, status: 'missing_state', showing_translated: false });
    }

    function applyBlockTranslation(bid, rawVal) {
      const trVal = String(rawVal || '').trim();
      if (!trVal) return false;
      if (bid === '__title__') {
        document.title = trVal;
        store.translatedTitle = trVal;
        return true;
      }
      const entry = store.blocks[bid];
      if (!entry) return false;
      if (entry.isPlaceholder) {
        if (entry.el && entry.el.setAttribute) entry.el.setAttribute('placeholder', trVal);
        return true;
      }

      const inlineSlots = entry.inlineSlots || [];
      if (inlineSlots.length === 0) {
        const nodes = entry.origNodes || [];
        if (nodes.length > 0 && nodes[0].node) {
          nodes[0].node.nodeValue = trVal;
          for (let i = 1; i < nodes.length; i++) {
            if (nodes[i].node) nodes[i].node.nodeValue = '';
          }
          return true;
        }
        return false;
      }

      // Match `[[n]]...[[/n]]` placeholders cleanly back to original inline elements
      const slotContents = {};
      const outerParts = [];
      const re = /\[\[(\d+)\]\]([\s\S]*?)\[\[\/\1\]\]/g;
      let lastIdx = 0;
      let m;
      while ((m = re.exec(trVal)) !== null) {
        outerParts.push(trVal.slice(lastIdx, m.index));
        slotContents[Number(m[1])] = m[2];
        lastIdx = m.index + m[0].length;
      }
      outerParts.push(trVal.slice(lastIdx));

      const matchedCount = Object.keys(slotContents).length;
      if (matchedCount > 0 && matchedCount <= inlineSlots.length) {
        for (const slot of inlineSlots) {
          const innerTxt = slotContents[slot.slotId];
          if (innerTxt !== undefined && slot.nodes && slot.nodes.length > 0) {
            slot.nodes[0].nodeValue = innerTxt;
            for (let j = 1; j < slot.nodes.length; j++) {
              slot.nodes[j].nodeValue = '';
            }
          }
        }
        const outerNodes = entry.outerNodes || [];
        if (outerNodes.length > 0) {
          for (let i = 0; i < outerNodes.length; i++) {
            if (i < outerParts.length - 1) {
              outerNodes[i].nodeValue = outerParts[i];
            } else if (i === outerNodes.length - 1) {
              outerNodes[i].nodeValue = outerParts.slice(i).join(' ');
            } else {
              outerNodes[i].nodeValue = '';
            }
          }
        }
        return true;
      }

      // Graceful fallback if markers were dropped/reordered incompatibly
      const cleanPlain = trVal.replace(/\[\[\/?\d+\]\]/g, '').replace(/\s+/g, ' ').trim();
      const nodes = entry.origNodes || [];
      if (nodes.length > 0 && nodes[0].node) {
        nodes[0].node.nodeValue = cleanPlain;
        for (let i = 1; i < nodes.length; i++) {
          if (nodes[i].node) nodes[i].node.nodeValue = '';
        }
        return true;
      }
      return false;
    }

    if (mode === 'restore') {
      document.title = store.origTitle || document.title;
      for (const bid of Object.keys(store.blocks || {})) {
        const entry = store.blocks[bid];
        if (!entry) continue;
        if (entry.isPlaceholder && entry.el && entry.el.setAttribute) {
          entry.el.setAttribute('placeholder', entry.origAttr || '');
        } else {
          for (const item of (entry.origNodes || [])) {
            if (item && item.node) item.node.nodeValue = item.orig;
          }
        }
      }
      store.showingTranslated = false;
      return JSON.stringify({ ok: true, status: 'restored', showing_translated: false });
    }

    if (mode === 'reapply') {
      let applied = 0;
      const cached = store.lastTranslations || {};
      for (const bid of Object.keys(cached)) {
        if (applyBlockTranslation(bid, cached[bid])) applied++;
      }
      store.showingTranslated = true;
      return JSON.stringify({ ok: true, status: 'reapplied', applied, showing_translated: true });
    }

    let applied = 0;
    for (const [bid, trVal] of Object.entries(segments)) {
      if (applyBlockTranslation(bid, trVal)) {
        store.lastTranslations[bid] = String(trVal || '');
        applied++;
      }
    }
    store.hasApplied = Object.keys(store.lastTranslations || {}).length > 0;
    store.showingTranslated = store.hasApplied;
    return JSON.stringify({ ok: true, status: 'applied', applied, showing_translated: store.showingTranslated });
  } catch (e) {
    return JSON.stringify({ ok: false, error: String(e) });
  }
})()"##;

    Ok(tpl.replace("__SATZ_ARGS__", &args_json))
}

pub fn extract_tab_translation_dom_impl(
    app: &AppHandle,
    db: &DbState,
    wv_state: &WebviewManagerState,
    tab_id: &str,
) -> Result<serde_json::Value, String> {
    let label = tab_webview_label(tab_id);
    if app.get_webview(&label).is_none() {
        let tab_url = db
            .get_tab(tab_id)
            .map_err(|e| e.to_string())?
            .map(|t| t.url)
            .unwrap_or_default();
        if tab_url.starts_with("http://") || tab_url.starts_with("https://") {
            let _ = navigate_and_capture_tab_impl(app, db, wv_state, tab_id, &tab_url, 1800);
        }
    }
    let Some(wv) = app.get_webview(&label) else {
        return Ok(serde_json::json!({
            "ok": false,
            "error": "Tab webview is not mounted."
        }));
    };
    let script = build_translate_extract_js();
    let raw_res = eval_webview_script_string(&wv, &script, Duration::from_millis(4000))
        .unwrap_or_default();
    Ok(decode_webview_json_value(&raw_res).unwrap_or_else(|| {
        serde_json::json!({
            "ok": false,
            "error": "WebView returned empty extraction result."
        })
    }))
}

pub fn respond_tab_media_permission_impl(
    app: &AppHandle,
    db: &DbState,
    wv_state: &WebviewManagerState,
    request_id: &str,
    decision: &str,
) -> Result<(), String> {
    let clean_dec = match decision.trim().to_ascii_lowercase().as_str() {
        "allow" => "allow",
        "block" => "block",
        _ => return Err("Permission decision must be 'allow' or 'block'.".to_string()),
    };
    let group_opt = wv_state.pending_media_prompts.lock().unwrap().remove(request_id);
    let Some(group) = group_opt else {
        return Ok(());
    };
    let _ = db.set_site_permission(&group.origin, group.kind.as_str(), clean_dec);
    let _ = app.emit(
        "tab-media-permission-resolved",
        serde_json::json!({
            "request_id": group.request_id,
            "tab_id": group.tab_id,
            "origin": group.origin,
            "state": clean_dec
        }),
    );
    #[cfg(target_os = "macos")]
    resolve_macos_media_handlers_on_main(app, group.waiting_request_ids, clean_dec == "allow");
    #[cfg(windows)]
    resolve_windows_tab_permissions_on_main(app, group.waiting_request_ids, clean_dec == "allow");
    #[cfg(not(any(target_os = "macos", windows)))]
    let _ = app;
    Ok(())
}

pub fn apply_tab_translation_segments_impl(
    app: &AppHandle,
    tab_id: &str,
    mode: &str,
    segments: Option<&serde_json::Value>,
) -> Result<serde_json::Value, String> {
    let label = tab_webview_label(tab_id);
    let Some(wv) = app.get_webview(&label) else {
        return Ok(serde_json::json!({
            "ok": false,
            "error": "Tab webview is not mounted."
        }));
    };
    let script = build_translate_apply_js(mode, segments)?;
    let raw_res = eval_webview_script_string(&wv, &script, Duration::from_millis(4000))
        .unwrap_or_default();
    Ok(decode_webview_json_value(&raw_res).unwrap_or_else(|| {
        serde_json::json!({
            "ok": false,
            "error": "WebView returned empty apply result."
        })
    }))
}

fn constant_time_eq(a: &[u8], b: &[u8]) -> bool {
    if a.len() != b.len() {
        return false;
    }
    let mut diff: u8 = 0;
    for (x, y) in a.iter().zip(b.iter()) {
        diff |= x ^ y;
    }
    diff == 0
}

fn is_authorized_bridge_request(
    host_header: Option<&str>,
    token_header: Option<&str>,
    port: u16,
    expected_token: &str,
) -> bool {
    let Some(h) = host_header else {
        return false;
    };
    let h_low = h.trim().to_ascii_lowercase();
    let valid_host = h_low == format!("127.0.0.1:{}", port) || h_low == format!("localhost:{}", port);
    if !valid_host {
        return false;
    }
    let Some(tok) = token_header else {
        return false;
    };
    !expected_token.is_empty() && constant_time_eq(tok.trim().as_bytes(), expected_token.as_bytes())
}

fn write_bridge_json_response(stream: &mut TcpStream, status_code: u16, reason: &str, body: &serde_json::Value) {
    let body_bytes = body.to_string().into_bytes();
    let header = format!(
        "HTTP/1.1 {} {}\r\nContent-Type: application/json; charset=utf-8\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
        status_code,
        reason,
        body_bytes.len()
    );
    let _ = stream.write_all(header.as_bytes());
    let _ = stream.write_all(&body_bytes);
    let _ = stream.flush();
}

fn parse_query_param(query: &str, key: &str) -> String {
    for pair in query.split('&') {
        if let Some((k, v)) = pair.split_once('=') {
            if k == key {
                return v.replace('+', " ");
            }
        }
    }
    String::new()
}

fn is_valid_tab_control_action(action: &str) -> bool {
    matches!(action, "back" | "forward" | "reload")
}

fn validate_bridge_tab_access(
    db: &DbState,
    tab_id: &str,
    expected_cid: &str,
) -> Result<(String, String), (u16, &'static str, String)> {
    let tid = tab_id.trim();
    if tid.is_empty() {
        return Err((400, "Bad Request", "tab_id required".to_string()));
    }
    let tab = db
        .get_tab(tid)
        .map_err(|e| (500, "Internal Error", e.to_string()))?
        .ok_or_else(|| (404, "Not Found", "tab not found".to_string()))?;
    if !tab.is_open {
        return Err((409, "Conflict", "tab is closed".to_string()));
    }
    if !expected_cid.is_empty() && tab.conversation_id != expected_cid {
        return Err((403, "Forbidden", "tab does not belong to conversation".to_string()));
    }
    if !tab.url.starts_with("http://") && !tab.url.starts_with("https://") {
        return Err((400, "Bad Request", "tab must be an http(s) page".to_string()));
    }
    Ok((tab.conversation_id, tab.url))
}

fn refresh_tab_affordances_snapshot<R: tauri::Runtime>(
    app: &AppHandle<R>,
    wv_state: &WebviewManagerState,
    tab_id: &str,
) -> (String, String, serde_json::Value) {
    let label = tab_webview_label(tab_id);
    if let Some(wv) = app.get_webview(&label) {
        if let Some(raw_res) =
            eval_webview_script_string(&wv, dom_affordance_js(), Duration::from_millis(3000))
        {
            if let Some(parsed) = decode_webview_json_value(&raw_res) {
                let url = parsed.get("url").and_then(|v| v.as_str()).unwrap_or("").to_string();
                let title = parsed.get("title").and_then(|v| v.as_str()).unwrap_or("").to_string();
                let elements = parsed.get("elements").cloned().unwrap_or_else(|| serde_json::json!([]));
                {
                    let mut caps = wv_state.last_captures.lock().unwrap();
                    if let Some(entry) = caps.get_mut(tab_id).and_then(|v| v.as_object_mut()) {
                        if !url.is_empty() {
                            entry.insert("url".to_string(), serde_json::json!(url));
                        }
                        if !title.is_empty() {
                            entry.insert("title".to_string(), serde_json::json!(title));
                        }
                        entry.insert("elements".to_string(), elements.clone());
                    }
                }
                return (url, title, elements);
            }
        }
    }
    if let Some(snap) = wv_state.last_captures.lock().unwrap().get(tab_id).cloned() {
        return (
            snap.get("url").and_then(|v| v.as_str()).unwrap_or("").to_string(),
            snap.get("title").and_then(|v| v.as_str()).unwrap_or("").to_string(),
            snap.get("elements").cloned().unwrap_or_else(|| serde_json::json!([])),
        );
    }
    (String::new(), String::new(), serde_json::json!([]))
}

fn handle_bridge_connection(app: AppHandle, mut stream: TcpStream, port: u16, expected_token: String) {
    let _ = stream.set_read_timeout(Some(Duration::from_secs(5)));
    let _ = stream.set_write_timeout(Some(Duration::from_secs(12)));

    let mut buf = Vec::with_capacity(4096);
    let mut chunk = [0u8; 2048];
    let mut header_end: Option<usize> = None;

    loop {
        match stream.read(&mut chunk) {
            Ok(0) => break,
            Ok(n) => {
                buf.extend_from_slice(&chunk[..n]);
                if let Some(pos) = buf.windows(4).position(|w| w == b"\r\n\r\n") {
                    header_end = Some(pos + 4);
                    break;
                }
                if buf.len() > 32 * 1024 {
                    write_bridge_json_response(&mut stream, 431, "Header Too Large", &serde_json::json!({"ok": false, "error": "headers too large"}));
                    return;
                }
            }
            Err(_) => return,
        }
    }

    let Some(hdr_end) = header_end else {
        return;
    };
    let (method, target, host_hdr, token_hdr, content_len) = {
        let hdr_str = String::from_utf8_lossy(&buf[..hdr_end]);
        let mut lines = hdr_str.lines();
        let req_line = lines.next().unwrap_or("");
        let mut parts = req_line.split_whitespace();
        let method = parts.next().unwrap_or("").to_string();
        let target = parts.next().unwrap_or("/").to_string();

        let mut host_hdr: Option<String> = None;
        let mut token_hdr: Option<String> = None;
        let mut content_len: usize = 0;
        for ln in lines {
            if let Some((k, v)) = ln.split_once(':') {
                let k_low = k.trim().to_ascii_lowercase();
                let v_val = v.trim().to_string();
                if k_low == "host" {
                    host_hdr = Some(v_val);
                } else if k_low == "x-satz-bridge-token" {
                    token_hdr = Some(v_val);
                } else if k_low == "content-length" {
                    content_len = v_val.parse::<usize>().unwrap_or(0).min(256 * 1024);
                }
            }
        }
        (method, target, host_hdr, token_hdr, content_len)
    };

    if !is_authorized_bridge_request(host_hdr.as_deref(), token_hdr.as_deref(), port, &expected_token) {
        write_bridge_json_response(&mut stream, 401, "Unauthorized", &serde_json::json!({"ok": false, "error": "unauthorized"}));
        return;
    }

    while buf.len() < hdr_end + content_len {
        match stream.read(&mut chunk) {
            Ok(0) => break,
            Ok(n) => buf.extend_from_slice(&chunk[..n]),
            Err(_) => break,
        }
    }
    let body_slice = &buf[hdr_end..buf.len().min(hdr_end + content_len)];
    let (route_path, query_str) = target.split_once('?').unwrap_or((&target, ""));

    if method == "GET" && route_path == "/tabs" {
        let cid = parse_query_param(query_str, "conversation_id");
        let db = app.state::<DbState>();
        let wv_state = app.state::<WebviewManagerState>();
        if cid.is_empty() {
            write_bridge_json_response(&mut stream, 400, "Bad Request", &serde_json::json!({"ok": false, "error": "conversation_id required"}));
            return;
        }
        match db.get_conversation(&cid) {
            Ok(detail) => {
                let visible_snap = wv_state.visible_tabs.lock().unwrap().clone();
                let urls_snap = wv_state.tab_urls.lock().unwrap().clone();
                let captures_snap = wv_state.last_captures.lock().unwrap().clone();
                let mut tabs_out = Vec::new();
                for t in detail.tabs.into_iter().filter(|t| t.is_open && t.kind != "compose" && t.url != "about:blank") {
                    let matched_src = detail
                        .sources
                        .iter()
                        .find(|s| s.tab_id.as_deref() == Some(&t.id) && s.in_context)
                        .or_else(|| detail.sources.iter().find(|s| s.tab_id.as_deref() == Some(&t.id)));
                    let live_url = urls_snap.get(&t.id).cloned().unwrap_or_else(|| t.url.clone());
                    let elem_count = captures_snap
                        .get(&t.id)
                        .and_then(|c| c.get("elements"))
                        .and_then(|e| e.as_array())
                        .map(|a| a.len())
                        .unwrap_or(0);
                    tabs_out.push(serde_json::json!({
                        "tab_id": t.id,
                        "source_id": matched_src.map(|s| s.id.clone()).unwrap_or_else(|| t.id.clone()),
                        "url": live_url,
                        "title": t.title,
                        "kind": t.kind,
                        "is_active": visible_snap.contains(&t.id),
                        "text_chars": matched_src.and_then(|s| s.text_chars).unwrap_or(0),
                        "interactive_count": elem_count,
                    }));
                }
                write_bridge_json_response(&mut stream, 200, "OK", &serde_json::json!({"ok": true, "tabs": tabs_out}));
            }
            Err(e) => {
                write_bridge_json_response(&mut stream, 404, "Not Found", &serde_json::json!({"ok": false, "error": e.to_string()}));
            }
        }
        return;
    }

    if method == "POST" && route_path == "/tab/open_and_capture" {
        let Ok(req_json) = serde_json::from_slice::<serde_json::Value>(body_slice) else {
            write_bridge_json_response(&mut stream, 400, "Bad Request", &serde_json::json!({"ok": false, "error": "invalid json"}));
            return;
        };
        let cid = req_json.get("conversation_id").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
        let raw_url = req_json.get("url").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
        let explicit_tid = req_json.get("tab_id").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
        let ephemeral = req_json.get("ephemeral").and_then(|v| v.as_bool()).unwrap_or(false);
        let reuse_tab = !ephemeral
            && req_json
                .get("reuse_tab")
                .and_then(|v| v.as_bool())
                .unwrap_or(true);
        let wait_ms = req_json.get("wait_ms").and_then(|v| v.as_u64()).unwrap_or(2400);

        if cid.is_empty() || (!raw_url.starts_with("http://") && !raw_url.starts_with("https://")) {
            write_bridge_json_response(&mut stream, 400, "Bad Request", &serde_json::json!({"ok": false, "error": "conversation_id and http(s) url required"}));
            return;
        }
        if let Err(err) = validate_bridge_public_http_url(&raw_url) {
            write_bridge_json_response(
                &mut stream,
                400,
                "Bad Request",
                &serde_json::json!({"ok": false, "blocked": true, "error": err}),
            );
            return;
        }

        let db = app.state::<DbState>();
        let wv_state = app.state::<WebviewManagerState>();

        let mut target_tab_id = String::new();
        if !explicit_tid.is_empty() {
            if let Ok(Some(t)) = db.get_tab(&explicit_tid) {
                if t.is_open && t.conversation_id == cid {
                    target_tab_id = t.id;
                }
            }
        }
        if target_tab_id.is_empty() && reuse_tab {
            let nav_cand = wv_state.navigator_tabs.lock().unwrap().get(&cid).cloned();
            if let Some(ntid) = nav_cand {
                if let Ok(Some(t)) = db.get_tab(&ntid) {
                    if t.is_open && t.conversation_id == cid {
                        target_tab_id = t.id;
                    }
                }
            }
        }
        if target_tab_id.is_empty() {
            match db.open_tab_with_kind(&cid, &raw_url, None, Some("site")) {
                Ok((tab, _src)) => {
                    target_tab_id = tab.id.clone();
                    if reuse_tab {
                        wv_state.navigator_tabs.lock().unwrap().insert(cid.clone(), tab.id);
                    }
                    let _ = app.emit("tab-list-updated", &cid);
                }
                Err(e) => {
                    write_bridge_json_response(&mut stream, 500, "Internal Error", &serde_json::json!({"ok": false, "error": e.to_string()}));
                    return;
                }
            }
        }

        match navigate_and_capture_tab_with_mode(
            &app,
            &db,
            &wv_state,
            &target_tab_id,
            &raw_url,
            wait_ms,
            ephemeral,
        ) {
            Ok(final_url) => {
                let (aff_url, aff_title, aff_elements) =
                    refresh_tab_affordances_snapshot(&app, &wv_state, &target_tab_id);
                if ephemeral {
                    close_tab_webview(&app, &wv_state, &target_tab_id);
                }
                let resolved_url = if !aff_url.is_empty() { aff_url } else { final_url };
                if let Err(err) = validate_bridge_public_http_url(&resolved_url) {
                    write_bridge_json_response(
                        &mut stream,
                        400,
                        "Bad Request",
                        &serde_json::json!({"ok": false, "blocked": true, "error": err}),
                    );
                    return;
                }
                if !aff_title.is_empty() || !resolved_url.is_empty() {
                    let _ = db.record_tab_navigation_or_title(
                        &target_tab_id,
                        if resolved_url.is_empty() { None } else { Some(resolved_url.as_str()) },
                        if aff_title.is_empty() { None } else { Some(aff_title.as_str()) },
                    );
                }
                let _ = app.emit("tab-list-updated", &cid);
                let src_id = db
                    .get_latest_source_for_tab(&target_tab_id)
                    .ok()
                    .flatten()
                    .map(|s| s.id)
                    .unwrap_or_else(|| target_tab_id.clone());
                let snap = wv_state.last_captures.lock().unwrap().get(&target_tab_id).cloned();
                let (snap_title, visible_text, findings, snap_elements) = match snap {
                    Some(s) => (
                        s.get("title").and_then(|v| v.as_str()).unwrap_or("").to_string(),
                        s.get("visible_text").and_then(|v| v.as_str()).unwrap_or("").to_string(),
                        s.get("findings").cloned().unwrap_or_else(|| serde_json::json!([])),
                        s.get("elements").cloned().unwrap_or_else(|| serde_json::json!([])),
                    ),
                    None => (String::new(), String::new(), serde_json::json!([]), serde_json::json!([])),
                };
                let title = if !snap_title.is_empty() { snap_title } else { aff_title };
                let elements = if snap_elements.as_array().map(|a| !a.is_empty()).unwrap_or(false) {
                    snap_elements
                } else {
                    aff_elements
                };
                write_bridge_json_response(
                    &mut stream,
                    200,
                    "OK",
                    &serde_json::json!({
                        "ok": true,
                        "tab_id": target_tab_id,
                        "source_id": src_id,
                        "url": resolved_url,
                        "title": title,
                        "visible_text": visible_text,
                        "findings": findings,
                        "elements": elements,
                        "capture_mode": "dom",
                    }),
                );
            }
            Err(e) => {
                write_bridge_json_response(&mut stream, 500, "Navigation Failed", &serde_json::json!({"ok": false, "error": e}));
            }
        }
        return;
    }

    if method == "POST" && route_path == "/tab/affordances" {
        let Ok(req_json) = serde_json::from_slice::<serde_json::Value>(body_slice) else {
            write_bridge_json_response(&mut stream, 400, "Bad Request", &serde_json::json!({"ok": false, "error": "invalid json"}));
            return;
        };
        let tab_id = req_json.get("tab_id").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
        if tab_id.is_empty() {
            write_bridge_json_response(&mut stream, 400, "Bad Request", &serde_json::json!({"ok": false, "error": "tab_id required"}));
            return;
        }
        let db = app.state::<DbState>();
        let wv_state = app.state::<WebviewManagerState>();
        let label = tab_webview_label(&tab_id);
        if app.get_webview(&label).is_none() {
            if let Ok(Some(t)) = db.get_tab(&tab_id) {
                if t.url.starts_with("http://") || t.url.starts_with("https://") {
                    let _ = navigate_and_capture_tab_impl(&app, &db, &wv_state, &tab_id, &t.url, 1800);
                }
            }
        }
        if let Some(wv) = app.get_webview(&label) {
            if let Some(raw_res) = eval_webview_script_string(&wv, dom_affordance_js(), Duration::from_millis(3000)) {
                if let Some(parsed) = decode_webview_json_value(&raw_res) {
                    let url = parsed.get("url").and_then(|v| v.as_str()).unwrap_or("").to_string();
                    let title = parsed.get("title").and_then(|v| v.as_str()).unwrap_or("").to_string();
                    let elements = parsed.get("elements").cloned().unwrap_or_else(|| serde_json::json!([]));
                    {
                        let mut caps = wv_state.last_captures.lock().unwrap();
                        if let Some(entry) = caps.get_mut(&tab_id).and_then(|v| v.as_object_mut()) {
                            entry.insert("elements".to_string(), elements.clone());
                        }
                    }
                    write_bridge_json_response(
                        &mut stream,
                        200,
                        "OK",
                        &serde_json::json!({
                            "ok": true,
                            "tab_id": tab_id,
                            "url": url,
                            "title": title,
                            "elements": elements
                        }),
                    );
                    return;
                }
            }
        }
        if let Some(snap) = wv_state.last_captures.lock().unwrap().get(&tab_id).cloned() {
            write_bridge_json_response(
                &mut stream,
                200,
                "OK",
                &serde_json::json!({
                    "ok": true,
                    "tab_id": tab_id,
                    "url": snap.get("url").and_then(|v| v.as_str()).unwrap_or(""),
                    "title": snap.get("title").and_then(|v| v.as_str()).unwrap_or(""),
                    "elements": snap.get("elements").cloned().unwrap_or_else(|| serde_json::json!([])),
                    "cached": true
                }),
            );
            return;
        }
        write_bridge_json_response(&mut stream, 404, "Not Found", &serde_json::json!({"ok": false, "error": "tab webview unavailable"}));
        return;
    }

    if method == "POST" && route_path == "/tab/action" {
        let Ok(req_json) = serde_json::from_slice::<serde_json::Value>(body_slice) else {
            write_bridge_json_response(&mut stream, 400, "Bad Request", &serde_json::json!({"ok": false, "error": "invalid json"}));
            return;
        };
        let cid = req_json.get("conversation_id").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
        let tab_id = req_json.get("tab_id").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
        let db = app.state::<DbState>();
        let wv_state = app.state::<WebviewManagerState>();
        let resolved_cid = match validate_bridge_tab_access(&db, &tab_id, &cid) {
            Ok((tab_cid, _)) => tab_cid,
            Err((code, status_txt, msg)) => {
                write_bridge_json_response(&mut stream, code, status_txt, &serde_json::json!({"ok": false, "error": msg}));
                return;
            }
        };
        let payload = TabActionPayload {
            expected_origin: req_json.get("expected_origin").and_then(|v| v.as_str()).unwrap_or("").to_string(),
            eid: req_json.get("eid").and_then(|v| v.as_str()).unwrap_or("").to_string(),
            action_kind: req_json.get("action_kind").and_then(|v| v.as_str()).unwrap_or("click").to_string(),
            value: req_json.get("value").and_then(|v| v.as_str()).unwrap_or("").to_string(),
            element_label: req_json.get("element_label").and_then(|v| v.as_str()).unwrap_or("").to_string(),
            selector_hint: req_json.get("selector_hint").cloned(),
        };
        mark_agent_navigation(&app, &tab_id, crate::history::AGENT_ACTION_NAV_SOURCE_TTL);
        match run_tab_action_impl(&app, &db, &wv_state, &tab_id, &payload) {
            Ok(mut res) => {
                let (aff_url, aff_title, elements) =
                    refresh_tab_affordances_snapshot(&app, &wv_state, &tab_id);
                if let Some(obj) = res.as_object_mut() {
                    if obj.get("url").and_then(|v| v.as_str()).unwrap_or("").is_empty() && !aff_url.is_empty() {
                        obj.insert("url".to_string(), serde_json::json!(aff_url));
                    }
                    if obj.get("title").and_then(|v| v.as_str()).unwrap_or("").is_empty() && !aff_title.is_empty() {
                        obj.insert("title".to_string(), serde_json::json!(aff_title));
                    }
                    obj.insert("elements".to_string(), elements);
                    obj.insert("tab_id".to_string(), serde_json::json!(tab_id));
                }
                let final_url = res.get("url").and_then(|v| v.as_str()).unwrap_or("");
                let final_title = res.get("title").and_then(|v| v.as_str()).unwrap_or("");
                if !final_url.is_empty() || !final_title.is_empty() {
                    let _ = db.record_tab_navigation_or_title(
                        &tab_id,
                        if final_url.is_empty() { None } else { Some(final_url) },
                        if final_title.is_empty() { None } else { Some(final_title) },
                    );
                }
                let _ = app.emit("tab-list-updated", &resolved_cid);
                write_bridge_json_response(&mut stream, 200, "OK", &res);
            }
            Err(err) => {
                write_bridge_json_response(&mut stream, 500, "Action Failed", &serde_json::json!({"ok": false, "status": "error", "error": err}));
            }
        }
        return;
    }

    if method == "POST" && route_path == "/tab/control" {
        let Ok(req_json) = serde_json::from_slice::<serde_json::Value>(body_slice) else {
            write_bridge_json_response(&mut stream, 400, "Bad Request", &serde_json::json!({"ok": false, "error": "invalid json"}));
            return;
        };
        let cid = req_json.get("conversation_id").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
        let tab_id = req_json.get("tab_id").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
        let action = req_json.get("action").and_then(|v| v.as_str()).unwrap_or("").trim().to_ascii_lowercase();
        if !is_valid_tab_control_action(&action) {
            write_bridge_json_response(&mut stream, 400, "Bad Request", &serde_json::json!({"ok": false, "error": "action must be back, forward, or reload"}));
            return;
        }
        let db = app.state::<DbState>();
        let wv_state = app.state::<WebviewManagerState>();
        let resolved_cid = match validate_bridge_tab_access(&db, &tab_id, &cid) {
            Ok((tab_cid, _)) => tab_cid,
            Err((code, status_txt, msg)) => {
                write_bridge_json_response(&mut stream, code, status_txt, &serde_json::json!({"ok": false, "error": msg}));
                return;
            }
        };
        if let Some(hs) = app.try_state::<crate::history::HistoryState>() {
            hs.set_nav_source(&tab_id, Some("agent"), crate::history::PENDING_NAV_SOURCE_TTL);
        }
        if let Err(err) = control_tab_webview_impl(&app, &tab_id, &action) {
            write_bridge_json_response(&mut stream, 500, "Control Failed", &serde_json::json!({"ok": false, "error": err}));
            return;
        }
        std::thread::sleep(Duration::from_millis(900));
        let label = tab_webview_label(&tab_id);
        if let Some(wv) = app.get_webview(&label) {
            let cur_url = wv.url().ok().map(|u| u.to_string()).unwrap_or_default();
            let (tx, rx) = std::sync::mpsc::channel();
            trigger_dom_capture_with_completion(app.clone(), wv, tab_id.clone(), cur_url, Some(tx));
            let _ = rx.recv_timeout(Duration::from_millis(1200));
        }
        let (aff_url, aff_title, elements) =
            refresh_tab_affordances_snapshot(&app, &wv_state, &tab_id);
        if !aff_url.is_empty() || !aff_title.is_empty() {
            let _ = db.record_tab_navigation_or_title(
                &tab_id,
                if aff_url.is_empty() { None } else { Some(aff_url.as_str()) },
                if aff_title.is_empty() { None } else { Some(aff_title.as_str()) },
            );
        }
        let excerpt = wv_state
            .last_captures
            .lock()
            .unwrap()
            .get(&tab_id)
            .and_then(|snap| snap.get("visible_text"))
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .chars()
            .take(500)
            .collect::<String>();
        let _ = app.emit("tab-list-updated", &resolved_cid);
        write_bridge_json_response(
            &mut stream,
            200,
            "OK",
            &serde_json::json!({
                "ok": true,
                "action": action,
                "tab_id": tab_id,
                "url": aff_url,
                "title": aff_title,
                "excerpt": excerpt,
                "elements": elements
            }),
        );
        return;
    }

    if method == "POST" && route_path == "/tab/shop_capture" {
        let _ = stream.set_write_timeout(Some(Duration::from_secs(30)));
        let Ok(req_json) = serde_json::from_slice::<serde_json::Value>(body_slice) else {
            write_bridge_json_response(&mut stream, 400, "Bad Request", &serde_json::json!({"ok": false, "error": "invalid json"}));
            return;
        };
        let cid = req_json.get("conversation_id").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
        let raw_url = req_json.get("url").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
        let explicit_tid = req_json.get("tab_id").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
        let wait_ms = req_json.get("wait_ms").and_then(|v| v.as_u64()).unwrap_or(15_000);
        let focus_during_capture = req_json
            .get("focus_during_capture")
            .and_then(|v| v.as_bool())
            .unwrap_or(false);

        if cid.is_empty() || (!raw_url.starts_with("http://") && !raw_url.starts_with("https://")) {
            write_bridge_json_response(&mut stream, 400, "Bad Request", &serde_json::json!({"ok": false, "error": "conversation_id and http(s) url required"}));
            return;
        }
        if let Err(err) = validate_bridge_public_http_url(&raw_url) {
            write_bridge_json_response(
                &mut stream,
                400,
                "Bad Request",
                &serde_json::json!({"ok": false, "blocked": true, "error": err}),
            );
            return;
        }

        let db = app.state::<DbState>();
        let wv_state = app.state::<WebviewManagerState>();
        let res = navigate_and_run_shop_capture_impl(
            &app,
            &db,
            &wv_state,
            &cid,
            &raw_url,
            if explicit_tid.is_empty() { None } else { Some(explicit_tid.as_str()) },
            wait_ms,
            focus_during_capture,
        );
        match res {
            Ok(val) => {
                write_bridge_json_response(&mut stream, 200, "OK", &val);
            }
            Err(err) => {
                write_bridge_json_response(&mut stream, 500, "Capture Error", &serde_json::json!({"ok": false, "status": "error", "error": err}));
            }
        }
        return;
    }

    if method == "POST" && route_path == "/search/capture" {
        // v0.44 Browser Search Capture: one hidden, private (cookie-free by default) results-page render.
        let _ = stream.set_write_timeout(Some(Duration::from_secs(30)));
        let Ok(req_json) = serde_json::from_slice::<serde_json::Value>(body_slice) else {
            write_bridge_json_response(&mut stream, 400, "Bad Request", &serde_json::json!({"ok": false, "error": "invalid json"}));
            return;
        };
        let raw_url = req_json.get("url").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
        let use_user_session = req_json
            .get("use_user_session")
            .and_then(|v| v.as_bool())
            .unwrap_or(false);
        let timeout_ms = clamp_search_capture_timeout(req_json.get("timeout_ms").and_then(|v| v.as_u64()));
        let rules = req_json.get("rules").cloned().unwrap_or_else(|| serde_json::json!({}));
        let target = match search_capture_target_check(&raw_url, use_user_session) {
            Ok(u) => u,
            Err(err) => {
                write_bridge_json_response(
                    &mut stream,
                    400,
                    "Bad Request",
                    &serde_json::json!({"ok": false, "blocked": true, "status": "blocked", "error": err}),
                );
                return;
            }
        };
        if let Err(err) = validate_bridge_public_http_url(target.as_str()) {
            write_bridge_json_response(
                &mut stream,
                400,
                "Bad Request",
                &serde_json::json!({"ok": false, "blocked": true, "status": "blocked", "error": err}),
            );
            return;
        }
        let res = run_search_capture_impl(&app, target, &rules, use_user_session, timeout_ms);
        write_bridge_json_response(&mut stream, 200, "OK", &res);
        return;
    }

    if method == "GET" && route_path == "/notifications/settings" {
        let db = app.state::<DbState>();
        let hub = app.state::<NotificationHub>();
        let settings = db.get_notification_settings().map_err(|e| e.to_string());
        let perms = hub.site_permission_list(&db, "notifications");
        match (settings, perms) {
            (Ok(s), Ok(p)) => {
                write_bridge_json_response(
                    &mut stream,
                    200,
                    "OK",
                    &serde_json::json!({
                        "ok": true,
                        "settings": s,
                        "site_permissions": p,
                    }),
                );
            }
            (Err(e), _) | (_, Err(e)) => {
                write_bridge_json_response(
                    &mut stream,
                    500,
                    "Internal Error",
                    &serde_json::json!({"ok": false, "error": e}),
                );
            }
        }
        return;
    }

    if method == "POST" && route_path == "/notifications/site_permission" {
        let Ok(req_json) = serde_json::from_slice::<serde_json::Value>(body_slice) else {
            write_bridge_json_response(&mut stream, 400, "Bad Request", &serde_json::json!({"ok": false, "error": "invalid json"}));
            return;
        };
        let raw_orig = req_json.get("origin").and_then(|v| v.as_str()).unwrap_or("").trim();
        let Some(norm) = normalize_notification_origin(raw_orig) else {
            write_bridge_json_response(&mut stream, 400, "Bad Request", &serde_json::json!({"ok": false, "error": "invalid notification origin"}));
            return;
        };
        let clean_state = req_json
            .get("state")
            .and_then(|v| v.as_str())
            .unwrap_or("ask")
            .trim()
            .to_ascii_lowercase();
        let db = app.state::<DbState>();
        let hub = app.state::<NotificationHub>();
        let res = match clean_state.as_str() {
            "allow" | "block" => hub
                .site_permission_set(&db, &norm, "notifications", &clean_state)
                .map(|row| {
                    sync_permission_to_tabs_for_origin(&app, &row.origin, &row.state);
                    let _ = app.emit("notification-site-permission-updated", &row);
                    serde_json::json!({"ok": true, "origin": row.origin, "state": row.state})
                }),
            "ask" => hub
                .site_permission_remove(&db, &norm, "notifications")
                .map(|_| {
                    sync_permission_to_tabs_for_origin(&app, &norm, "ask");
                    let _ = app.emit(
                        "notification-site-permission-updated",
                        serde_json::json!({"origin": norm, "kind": "notifications", "state": "ask"}),
                    );
                    serde_json::json!({"ok": true, "origin": norm, "state": "ask"})
                }),
            _ => Err("state must be allow, block, or ask".to_string()),
        };
        match res {
            Ok(v) => write_bridge_json_response(&mut stream, 200, "OK", &v),
            Err(e) => write_bridge_json_response(&mut stream, 400, "Bad Request", &serde_json::json!({"ok": false, "error": e})),
        }
        return;
    }

    if method == "POST" && route_path == "/notifications/ingest_internal" {
        let Ok(req_json) = serde_json::from_slice::<serde_json::Value>(body_slice) else {
            write_bridge_json_response(&mut stream, 400, "Bad Request", &serde_json::json!({"ok": false, "error": "invalid json"}));
            return;
        };
        let hub = app.state::<NotificationHub>();
        if !hub.is_feature_enabled() {
            write_bridge_json_response(&mut stream, 200, "OK", &serde_json::json!({"ok": true, "dropped": "feature_disabled"}));
            return;
        }
        let db = app.state::<DbState>();
        let kind_raw = req_json
            .get("kind")
            .and_then(|v| v.as_str())
            .unwrap_or("system")
            .trim()
            .to_ascii_lowercase();
        let source_kind = if kind_raw == "mail" { "mail" } else { "system" };
        let opt_str = |k: &str| -> Option<String> {
            req_json
                .get(k)
                .and_then(|v| v.as_str())
                .map(str::trim)
                .filter(|s| !s.is_empty())
                .map(str::to_string)
        };
        let profile_id = opt_str("profile_id");
        if source_kind == "mail" {
            let active_prof = hub.get_active_profile();
            if active_prof.is_none() || (profile_id.is_some() && active_prof != profile_id) {
                write_bridge_json_response(&mut stream, 200, "OK", &serde_json::json!({"ok": true, "dropped": "profile_mismatch"}));
                return;
            }
        }
        let mut conv_id = opt_str("conversation_id");
        if source_kind == "mail" && conv_id.is_none() {
            if let Ok(mail_conv) = db.ensure_mail_conversation() {
                conv_id = Some(mail_conv.id);
            }
        }
        let is_tab_fs = app
            .try_state::<WebviewManagerState>()
            .is_some_and(|wv| wv.active_fullscreen_tab().is_some());
        let is_win_focused = app
            .get_window("main")
            .and_then(|w| w.is_focused().ok())
            .unwrap_or(false);
        let input = NotificationIngestInput {
            source_kind: source_kind.to_string(),
            source_id: opt_str("source_id").unwrap_or_else(|| source_kind.to_string()),
            native_origin: None,
            conversation_id: conv_id,
            tab_id: opt_str("tab_id"),
            page_url: opt_str("page_url").unwrap_or_default(),
            profile_id,
            title: opt_str("title").unwrap_or_default(),
            body: opt_str("body").unwrap_or_default(),
            tag: opt_str("tag").unwrap_or_default(),
            require_interaction: req_json.get("require_interaction").and_then(|v| v.as_bool()).unwrap_or(false),
            silent: req_json.get("silent").and_then(|v| v.as_bool()).unwrap_or(false),
            is_tab_fullscreen: is_tab_fs,
            is_window_focused: is_win_focused,
            is_same_origin_frame: true,
            page_notif_id: None,
        };
        match hub.ingest(&app, &db, input) {
            Ok(outcome) => write_bridge_json_response(&mut stream, 200, "OK", &serde_json::json!({"ok": true, "outcome": outcome})),
            Err(e) => write_bridge_json_response(&mut stream, 500, "Internal Error", &serde_json::json!({"ok": false, "error": e})),
        }
        return;
    }

    write_bridge_json_response(&mut stream, 404, "Not Found", &serde_json::json!({"ok": false, "error": "not found"}));
}

/// v0.27 M0: Opens or reuses a conversation site tab, mounts WebView2/WKWebView in either hidden
/// background mode or temporary focused mode, waits up to 15 s for initial settle, executes the
/// fixed read-only `capture_products` script via `run_tab_action_impl`, and enforces G1 on `needs_user`.
pub fn navigate_and_run_shop_capture_impl(
    app: &AppHandle,
    db: &DbState,
    wv_state: &WebviewManagerState,
    conversation_id: &str,
    raw_url: &str,
    explicit_tab_id: Option<&str>,
    wait_ms: u64,
    focus_during_capture: bool,
) -> Result<serde_json::Value, String> {
    let parsed_url = normalize_url(raw_url)?;
    let normalized_str = parsed_url.to_string();
    let max_wait = wait_ms.clamp(600, 15_000);

    let mut target_tab_id = String::new();
    if let Some(tid) = explicit_tab_id.map(str::trim).filter(|s| !s.is_empty()) {
        if let Ok(Some(t)) = db.get_tab(tid) {
            if t.is_open && t.conversation_id == conversation_id {
                target_tab_id = t.id;
            }
        }
    }
    if target_tab_id.is_empty() {
        let (tab, _src) = db
            .open_tab_with_kind(conversation_id, &normalized_str, None, Some("site"))
            .map_err(|e| e.to_string())?;
        target_tab_id = tab.id;
    }
    let _ = app.emit("tab-list-updated", conversation_id);

    {
        wv_state
            .tab_urls
            .lock()
            .unwrap()
            .insert(target_tab_id.clone(), normalized_str.clone());
    }
    let _ = db.record_tab_navigation_or_title(&target_tab_id, Some(&normalized_str), None);
    mark_agent_navigation(app, &target_tab_id, crate::history::PENDING_NAV_SOURCE_TTL);

    let started = Instant::now();
    let label = tab_webview_label(&target_tab_id);
    if let Some(existing_wv) = app.get_webview(&label) {
        let same_url = existing_wv
            .url()
            .ok()
            .map(|u| {
                u.as_str().trim_end_matches('/') == parsed_url.as_str().trim_end_matches('/')
            })
            .unwrap_or(false);
        if !same_url {
            let _ = existing_wv.navigate(parsed_url);
        }
        if focus_during_capture {
            let _ = existing_wv.show();
            let _ = existing_wv.set_focus();
        } else {
            let _ = existing_wv.hide();
        }
    } else if let Some(window) = app.get_window("main") {
        let builder = build_child_tab_webview_builder(
            app,
            &target_tab_id,
            &label,
            parsed_url,
            false,
        );
        let inset = window_titlebar_inset(&window);
        let (bx, by, bw, bh) = if let Ok(inner) = window.inner_size() {
            let scale = window.scale_factor().unwrap_or(1.0).max(0.1);
            let lw = (inner.width as f64 / scale).max(640.0);
            let lh = (inner.height as f64 / scale).max(480.0);
            (220.0, 108.0 + inset, (lw - 240.0).max(480.0), (lh - 128.0 - inset).max(360.0))
        } else {
            (220.0, 108.0 + inset, 940.0, 720.0)
        };
        if let Ok(child_wv) = window.add_child(
            builder,
            LogicalPosition::new(bx, by),
            LogicalSize::new(bw, bh),
        ) {
            #[cfg(windows)]
            attach_child_webview_accelerators(app.clone(), &child_wv, target_tab_id.clone());
            #[cfg(target_os = "macos")]
            attach_macos_media_ui_delegate(app, &child_wv, &target_tab_id);
            attach_tab_history_observers(app, &child_wv, &target_tab_id);
            if focus_during_capture {
                let _ = child_wv.show();
                let _ = child_wv.set_focus();
            } else {
                let _ = child_wv.hide();
            }
        }
    }

    let init_sleep = 750.min(max_wait);
    if init_sleep > 0 {
        std::thread::sleep(Duration::from_millis(init_sleep));
    }

    let mut ready_seen = false;
    while (started.elapsed().as_millis() as u64) < max_wait {
        if let Some(wv) = app.get_webview(&label) {
            let probe_js = r#"(() => { try { return JSON.stringify({ rs: String(document.readyState || ''), href: String(location.href || '') }); } catch (_) { return ''; } })()"#;
            if let Some(raw) = eval_webview_script_string(&wv, probe_js, Duration::from_millis(1200)) {
                if let Some(val) = decode_webview_json_value(&raw) {
                    let rs = val.get("rs").and_then(|v| v.as_str()).unwrap_or("");
                    let href = val.get("href").and_then(|v| v.as_str()).unwrap_or("");
                    if rs == "complete" && !href.is_empty() && href != "about:blank" {
                        ready_seen = true;
                        break;
                    }
                }
            }
        }
        let rem = max_wait.saturating_sub(started.elapsed().as_millis() as u64);
        if rem == 0 {
            break;
        }
        std::thread::sleep(Duration::from_millis(350.min(rem)));
    }

    if ready_seen {
        let settle = max_wait.saturating_sub(started.elapsed().as_millis() as u64).min(700);
        if settle > 0 {
            std::thread::sleep(Duration::from_millis(settle));
        }
    }

    let expected_origin = Url::parse(&normalized_str)
        .ok()
        .map(|u| u.origin().ascii_serialization())
        .unwrap_or_default();
    let mut cap = run_tab_action_impl(
        app,
        db,
        wv_state,
        &target_tab_id,
        &TabActionPayload {
            expected_origin,
            eid: String::new(),
            action_kind: "capture_products".to_string(),
            value: String::new(),
            element_label: String::new(),
            selector_hint: None,
        },
    )?;

    let elapsed_ms = started.elapsed().as_millis() as u64;
    let raw_status = cap
        .get("status")
        .and_then(|v| v.as_str())
        .unwrap_or("error")
        .to_string();
    let final_status = if !ready_seen && raw_status == "error" && elapsed_ms.saturating_add(250) >= max_wait {
        "timeout".to_string()
    } else {
        raw_status
    };

    if focus_during_capture && final_status != "needs_user" {
        if let Some(wv) = app.get_webview(&label) {
            let is_vis = wv_state.visible_tabs.lock().unwrap().contains(&target_tab_id);
            if !is_vis {
                let _ = wv.hide();
            }
        }
        if let Some(main_wv) = app.get_webview("main") {
            let _ = main_wv.set_focus();
        }
    }
    let _ = app.emit("tab-list-updated", conversation_id);

    if let Some(obj) = cap.as_object_mut() {
        obj.insert("tab_id".to_string(), serde_json::json!(target_tab_id));
        obj.insert("status".to_string(), serde_json::json!(final_status));
        obj.insert("time_to_capture_ms".to_string(), serde_json::json!(elapsed_ms));
        obj.insert("focus_during_capture".to_string(), serde_json::json!(focus_during_capture));
        obj.insert(
            "background_rendered".to_string(),
            serde_json::json!(
                !focus_during_capture
                    && elapsed_ms <= 15_000
                    && final_status != "timeout"
                    && final_status != "error"
                    && final_status != "unavailable"
            ),
        );
    }

    Ok(cap)
}

// ---------------------------------------------------------------------------
// v0.44 Browser Search Capture (dev/docs/DECISION_v0.44_browser_search_capture.md)
// ---------------------------------------------------------------------------

const SEARCH_CAPTURE_JS: &str = include_str!("search_capture.js");

/// Engine results hosts the sidecar may render. Defense in depth: the sidecar builds the URL from its own rule data.
pub const SEARCH_CAPTURE_HOSTS: &[&str] = &[
    "html.duckduckgo.com",
    "duckduckgo.com",
    "www.google.com",
    "www.bing.com",
    "search.brave.com",
    "www.startpage.com",
    "www.ecosia.org",
    "kagi.com",
];
/// D3: only Kagi may opt in to the user's real webview session.
pub const SEARCH_CAPTURE_USER_SESSION_HOSTS: &[&str] = &["kagi.com"];
pub const SEARCH_CAPTURE_DEFAULT_TIMEOUT_MS: u64 = 8_000;
pub const SEARCH_CAPTURE_MIN_TIMEOUT_MS: u64 = 2_000;
/// After `document.readyState == complete` with no results and no wall, wait this long before reporting `empty`.
pub const SEARCH_CAPTURE_SETTLE_MS: u64 = 1_500;
const SEARCH_CAPTURE_MAX_CONCURRENT: usize = 2;
static SEARCH_CAPTURE_SEQ: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(1);
static SEARCH_CAPTURE_ACTIVE: std::sync::atomic::AtomicUsize = std::sync::atomic::AtomicUsize::new(0);

/// Hard timeout for one capture: default 8 s, never longer, never shorter than 2 s.
pub fn clamp_search_capture_timeout(ms: Option<u64>) -> u64 {
    ms.unwrap_or(SEARCH_CAPTURE_DEFAULT_TIMEOUT_MS)
        .clamp(SEARCH_CAPTURE_MIN_TIMEOUT_MS, SEARCH_CAPTURE_DEFAULT_TIMEOUT_MS)
}

/// Accepts only `https://<allowlisted engine host>/...` without credentials or custom ports; the user session is
/// only allowed for the Kagi host.
pub fn search_capture_target_check(raw_url: &str, use_user_session: bool) -> Result<Url, String> {
    let parsed = Url::parse(raw_url.trim()).map_err(|_| "invalid search capture url".to_string())?;
    if parsed.scheme() != "https" {
        return Err("search capture requires https".to_string());
    }
    if !parsed.username().is_empty() || parsed.password().is_some() || parsed.port().is_some() {
        return Err("search capture url must not carry credentials or a port".to_string());
    }
    let host = parsed.host_str().unwrap_or("").to_ascii_lowercase();
    if !SEARCH_CAPTURE_HOSTS.contains(&host.as_str()) {
        return Err(format!("search capture host not allowed: {}", host));
    }
    if use_user_session && !SEARCH_CAPTURE_USER_SESSION_HOSTS.contains(&host.as_str()) {
        return Err("the user session is only allowed for Kagi".to_string());
    }
    Ok(parsed)
}

/// Decides when polling stops. `status` comes from the injected script: `ok`, `challenge`, `consent`, `login` or
/// `pending`. Walls and results stop at once (wait-for-results instead of a fixed sleep).
pub fn classify_search_capture_poll(
    status: &str,
    ready_complete: bool,
    settled_ms: u64,
    elapsed_ms: u64,
    deadline_ms: u64,
) -> Option<&'static str> {
    match status {
        "challenge" => return Some("challenge"),
        "consent" => return Some("consent"),
        "login" => return Some("login"),
        "ok" => return Some("ok"),
        _ => {}
    }
    if ready_complete && settled_ms >= SEARCH_CAPTURE_SETTLE_MS {
        return Some("empty");
    }
    if elapsed_ms >= deadline_ms {
        return Some("timeout");
    }
    None
}

/// The fixed read-only capture script with the selector data substituted as a re-serialized JSON literal. Rules
/// that are not a JSON object become `{}`; nothing from the request is ever spliced in as code.
pub fn build_search_capture_js(rules: &serde_json::Value, include_html: bool) -> String {
    let clean = if rules.is_object() { rules.clone() } else { serde_json::json!({}) };
    let rules_json = serde_json::to_string(&clean)
        .unwrap_or_else(|_| "{}".to_string())
        .replace('\u{2028}', "\\u2028")
        .replace('\u{2029}', "\\u2029");
    SEARCH_CAPTURE_JS
        .replace("__SATZ_SEARCH_INCLUDE_HTML__", if include_html { "true" } else { "false" })
        .replace("__SATZ_SEARCH_RULES__", &rules_json)
}

struct SearchCaptureGuard {
    webview: Option<tauri::Webview>,
}

impl Drop for SearchCaptureGuard {
    fn drop(&mut self) {
        if let Some(wv) = self.webview.take() {
            let _ = wv.hide();
            let _ = wv.close();
        }
        SEARCH_CAPTURE_ACTIVE.fetch_sub(1, std::sync::atomic::Ordering::SeqCst);
    }
}

/// G8: renders one engine results page in a separate child webview that is not a Satz tab (no DB row, never in
/// the tab strip, never recorded in history), hidden and offscreen, never focused, closed on every exit path.
/// D3: `incognito(true)` (macOS non-persistent `WKWebsiteDataStore`, Windows InPrivate WebView2) unless the sidecar
/// asked for the Kagi user session.
pub fn run_search_capture_impl(
    app: &AppHandle,
    target: Url,
    rules: &serde_json::Value,
    use_user_session: bool,
    timeout_ms: u64,
) -> serde_json::Value {
    use std::sync::atomic::Ordering;
    let started = Instant::now();
    if SEARCH_CAPTURE_ACTIVE.fetch_add(1, Ordering::SeqCst) >= SEARCH_CAPTURE_MAX_CONCURRENT {
        SEARCH_CAPTURE_ACTIVE.fetch_sub(1, Ordering::SeqCst);
        return serde_json::json!({"ok": false, "status": "busy", "error": "search capture busy"});
    }
    let mut guard = SearchCaptureGuard { webview: None };
    let Some(window) = app.get_window("main") else {
        return serde_json::json!({"ok": false, "unavailable": true, "status": "unavailable"});
    };
    let seq = SEARCH_CAPTURE_SEQ.fetch_add(1, Ordering::Relaxed);
    let label = format!("search-capture-{}", seq);
    let builder = WebviewBuilder::new(&label, WebviewUrl::External(target.clone()))
        .incognito(!use_user_session)
        .focused(false)
        .background_throttling(tauri::utils::config::BackgroundThrottlingPolicy::Disabled);
    #[cfg(not(windows))]
    let builder = builder.user_agent(default_browser_user_agent());
    let builder = builder
        .on_new_window(|_url, _features| tauri::webview::NewWindowResponse::Deny)
        .on_navigation(|u| u.scheme() == "https" || u.scheme() == "http");
    match window.add_child(builder, LogicalPosition::new(-16000.0, -16000.0), LogicalSize::new(1280.0, 900.0)) {
        Ok(wv) => {
            let _ = wv.hide();
            guard.webview = Some(wv);
        }
        Err(e) => {
            return serde_json::json!({"ok": false, "status": "error", "error": e.to_string()});
        }
    }

    let poll_js = build_search_capture_js(rules, false);
    let mut final_status: &'static str = "timeout";
    let mut last: serde_json::Value = serde_json::json!({});
    let mut complete_since: Option<Instant> = None;
    std::thread::sleep(Duration::from_millis(300));
    loop {
        let elapsed = started.elapsed().as_millis() as u64;
        let mut status = String::from("pending");
        let mut ready_complete = false;
        if let Some(wv) = guard.webview.as_ref() {
            if let Some(raw) = eval_webview_script_string(wv, &poll_js, Duration::from_millis(1500)) {
                if let Some(val) = decode_webview_json_value(&raw) {
                    status = val.get("status").and_then(|v| v.as_str()).unwrap_or("pending").to_string();
                    ready_complete = val.get("ready_state").and_then(|v| v.as_str()) == Some("complete");
                    last = val;
                }
            }
        }
        if ready_complete {
            complete_since.get_or_insert_with(Instant::now);
        } else {
            complete_since = None;
        }
        let settled = complete_since.map(|t| t.elapsed().as_millis() as u64).unwrap_or(0);
        let elapsed = elapsed.max(started.elapsed().as_millis() as u64);
        if let Some(done) = classify_search_capture_poll(&status, ready_complete, settled, elapsed, timeout_ms) {
            final_status = done;
            break;
        }
        let rem = timeout_ms.saturating_sub(started.elapsed().as_millis() as u64);
        if rem == 0 {
            break;
        }
        std::thread::sleep(Duration::from_millis(300.min(rem)));
    }

    // One last read with the page HTML so the sidecar's own extractor (same selector data) can double-check walls.
    let mut html = String::new();
    if final_status != "timeout" || last.get("ready_state").is_some() {
        if let Some(wv) = guard.webview.as_ref() {
            let final_js = build_search_capture_js(rules, true);
            if let Some(raw) = eval_webview_script_string(wv, &final_js, Duration::from_millis(2000)) {
                if let Some(val) = decode_webview_json_value(&raw) {
                    html = val.get("html").and_then(|v| v.as_str()).unwrap_or("").to_string();
                    let st = val.get("status").and_then(|v| v.as_str()).unwrap_or("");
                    if matches!(st, "challenge" | "consent" | "login") {
                        final_status = match st {
                            "challenge" => "challenge",
                            "consent" => "consent",
                            _ => "login",
                        };
                    }
                    last = val;
                }
            }
        }
    }
    drop(guard);

    let final_url = last.get("href").and_then(|v| v.as_str()).unwrap_or("").to_string();
    if !final_url.is_empty() && validate_bridge_public_http_url(&final_url).is_err() {
        return serde_json::json!({"ok": false, "blocked": true, "status": "blocked", "error": "capture left the public web"});
    }
    let items = if final_status == "ok" {
        last.get("items").cloned().unwrap_or_else(|| serde_json::json!([]))
    } else {
        serde_json::json!([])
    };
    serde_json::json!({
        "ok": matches!(final_status, "ok" | "empty"),
        "status": final_status,
        "final_url": final_url,
        "title": last.get("title").and_then(|v| v.as_str()).unwrap_or(""),
        "items": items,
        "html": html,
        "elapsed_ms": started.elapsed().as_millis() as u64,
        "private_session": !use_user_session,
    })
}

pub fn start_webview_bridge(app: AppHandle, bridge_token: String) -> Option<String> {
    let listener = std::net::TcpListener::bind("127.0.0.1:0").ok()?;
    let port = listener.local_addr().ok()?.port();
    let url = format!("http://127.0.0.1:{}", port);
    std::thread::spawn(move || {
        for stream_res in listener.incoming() {
            if let Ok(stream) = stream_res {
                let app_c = app.clone();
                let tok_c = bridge_token.clone();
                std::thread::spawn(move || {
                    handle_bridge_connection(app_c, stream, port, tok_c);
                });
            }
        }
    });
    Some(url)
}

static NATIVE_PERM_SEQ: std::sync::atomic::AtomicU64 =
    std::sync::atomic::AtomicU64::new(1);

fn next_native_perm_req_id() -> String {
    let n = NATIVE_PERM_SEQ.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    format!("nperm-{}-{}", nanos, n)
}

fn resolve_tab_top_url(app: &AppHandle, tab_id: &str) -> Option<String> {
    app.get_webview(&tab_webview_label(tab_id))
        .and_then(|wv| wv.url().ok())
        .map(|u| u.to_string())
        .filter(|s| !s.is_empty())
        .or_else(|| {
            app.try_state::<WebviewManagerState>().and_then(|st| {
                st.tab_urls
                    .lock()
                    .ok()
                    .and_then(|m| m.get(tab_id).cloned())
            })
        })
}

fn resolve_tab_top_origin(app: &AppHandle, tab_id: &str) -> Option<String> {
    resolve_tab_top_url(app, tab_id).and_then(|u| normalize_notification_origin(&u))
}

fn read_tab_focus_and_fs(app: &AppHandle, tab_id: &str) -> (bool, bool) {
    let is_tab_fs = app
        .try_state::<WebviewManagerState>()
        .is_some_and(|st| st.active_fullscreen_tab().is_some_and(|(ft, _)| ft == tab_id));
    let is_win_focused = app
        .get_window("main")
        .and_then(|w| w.is_focused().ok())
        .unwrap_or_else(|| {
            app.try_state::<NotificationHub>()
                .is_some_and(|h| h.is_window_focused())
        });
    (is_tab_fs, is_win_focused)
}

fn query_notification_perm_inputs(
    app: &AppHandle,
    tab_id: &str,
    origin_opt: Option<&str>,
) -> (bool, bool, String, bool) {
    let Some(hub) = app.try_state::<NotificationHub>() else {
        return (false, false, "block".to_string(), false);
    };
    let feature_enabled = hub.is_feature_enabled();
    let Some(db) = app.try_state::<DbState>() else {
        return (feature_enabled, true, "ask".to_string(), false);
    };
    let master_enabled = db
        .get_notification_settings()
        .map(|s| s.master_enabled)
        .unwrap_or(true);
    let stored = origin_opt
        .and_then(|orig| hub.site_permission_get(&db, orig, "notifications").ok())
        .unwrap_or_else(|| "ask".to_string());
    let session_dismissed = origin_opt
        .is_some_and(|orig| hub.is_session_dismissed(tab_id, orig));
    (feature_enabled, master_enabled, stored, session_dismissed)
}

fn emit_quiet_permission_chip(
    app: &AppHandle,
    tab_id: &str,
    origin: &str,
    session_dismissed: bool,
    user_initiated: bool,
) {
    if let Some(hub) = app.try_state::<NotificationHub>() {
        hub.record_permission_decision(
            if session_dismissed {
                "session_dismissed_skip"
            } else {
                "quiet_no_gesture"
            },
            user_initiated,
        );
    }
    let host = Url::parse(origin)
        .ok()
        .and_then(|u| u.host_str().map(str::to_string))
        .unwrap_or_else(|| origin.to_string());
    let _ = app.emit(
        "notification-permission-quiet",
        serde_json::json!({
            "tab_id": tab_id,
            "origin": origin,
            "host": host,
            "blocked_reason": if session_dismissed { "session_dismissed" } else { "no_gesture" },
        }),
    );
}

#[allow(clippy::too_many_arguments)]
fn queue_permission_prompt_to_ui(
    app: &AppHandle,
    request_id: String,
    tab_id: &str,
    origin: &str,
    frame_token: Option<String>,
    nonce: Option<String>,
    user_initiated: bool,
    source_platform: &str,
) {
    let host = Url::parse(origin)
        .ok()
        .and_then(|u| u.host_str().map(str::to_string))
        .unwrap_or_else(|| origin.to_string());
    let req = PendingPermissionRequest {
        request_id,
        tab_id: tab_id.to_string(),
        origin: origin.to_string(),
        host,
        frame_token,
        nonce,
        user_initiated,
        source_platform: source_platform.to_string(),
    };
    if let Some(hub) = app.try_state::<NotificationHub>() {
        hub.register_pending_permission(req.clone());
    }
    let _ = app.emit("notification-permission-requested", req);
}

#[cfg(target_os = "macos")]
mod macos_notif_store {
    use objc2::rc::Retained;
    use objc2_web_kit::WKFrameInfo;
    use std::cell::RefCell;
    use std::collections::HashMap;

    pub(crate) struct MacPendingPerm {
        pub tab_id: String,
        pub req_id: String,
        pub frame_info: Retained<WKFrameInfo>,
    }

    pub(crate) struct MacLiveFrame {
        pub tab_id: String,
        pub origin: String,
        pub is_same_origin: bool,
        pub frame_info: Retained<WKFrameInfo>,
    }

    thread_local! {
        pub(crate) static PENDING_PERMS: RefCell<HashMap<String, MacPendingPerm>> =
            RefCell::new(HashMap::new());
        pub(crate) static NOTIF_FRAMES: RefCell<HashMap<(String, String), String>> =
            RefCell::new(HashMap::new());
        pub(crate) static LIVE_FRAMES: RefCell<HashMap<String, MacLiveFrame>> =
            RefCell::new(HashMap::new());
    }

    pub(crate) fn drop_tab(tab_id: &str) {
        PENDING_PERMS.with(|m| m.borrow_mut().retain(|_, v| v.tab_id != tab_id));
        NOTIF_FRAMES.with(|m| m.borrow_mut().retain(|(tid, _), _| tid != tab_id));
        LIVE_FRAMES.with(|m| m.borrow_mut().retain(|_, v| v.tab_id != tab_id));
    }

    pub(crate) fn drop_tab_pending_and_notifs(tab_id: &str) {
        PENDING_PERMS.with(|m| m.borrow_mut().retain(|_, v| v.tab_id != tab_id));
        NOTIF_FRAMES.with(|m| m.borrow_mut().retain(|(tid, _), _| tid != tab_id));
        LIVE_FRAMES.with(|m| m.borrow_mut().retain(|_, v| v.tab_id != tab_id));
    }
}

#[cfg(target_os = "macos")]
struct SendableWkFrame(Option<std::ptr::NonNull<objc2_web_kit::WKFrameInfo>>);

#[cfg(target_os = "macos")]
unsafe impl Send for SendableWkFrame {}

#[cfg(target_os = "macos")]
impl Drop for SendableWkFrame {
    fn drop(&mut self) {
        if let Some(ptr) = self.0.take() {
            unsafe {
                let _ = objc2::rc::Retained::from_raw(ptr.as_ptr());
            }
        }
    }
}

#[cfg(target_os = "macos")]
fn eval_macos_notify_recv(
    app: &AppHandle,
    tab_id: &str,
    frame_info: Option<&objc2_web_kit::WKFrameInfo>,
    payload: serde_json::Value,
) {
    use objc2::Message;

    if objc2_foundation::MainThreadMarker::new().is_none() {
        return;
    }
    let Some(wv) = app.get_webview(&tab_webview_label(tab_id)) else {
        return;
    };
    let Ok(json_str) = serde_json::to_string(&payload) else {
        return;
    };
    let js = format!("window.__satzNotifyRecv&&window.__satzNotifyRecv({});", json_str);
    let send_frame = SendableWkFrame(frame_info.and_then(|f| {
        let retained = f.retain();
        std::ptr::NonNull::new(objc2::rc::Retained::into_raw(retained))
    }));
    let _ = wv.with_webview(move |platform_wv| unsafe {
        let Some(mtm) = objc2_foundation::MainThreadMarker::new() else {
            return;
        };
        let mut frame_guard = send_frame;
        let frame_retained = frame_guard
            .0
            .take()
            .and_then(|p| objc2::rc::Retained::from_raw(p.as_ptr()));
        let wk_ptr = platform_wv.inner() as *const objc2_web_kit::WKWebView;
        if wk_ptr.is_null() {
            return;
        }
        let wk: &objc2_web_kit::WKWebView = &*wk_ptr;
        let page_world = objc2_web_kit::WKContentWorld::pageWorld(mtm);
        let ns_js = objc2_foundation::NSString::from_str(&js);
        wk.evaluateJavaScript_inFrame_inContentWorld_completionHandler(
            &ns_js,
            frame_retained.as_deref(),
            &page_world,
            None,
        );
    });
}

#[cfg(target_os = "macos")]
fn effective_web_perm_string(
    app: &AppHandle,
    origin_opt: Option<&str>,
    is_same_origin: bool,
) -> &'static str {
    let Some(hub) = app.try_state::<NotificationHub>() else {
        return "denied";
    };
    if !hub.is_feature_enabled() || !is_same_origin {
        return "denied";
    }
    let Some(origin) = origin_opt else {
        return "denied";
    };
    let Some(db) = app.try_state::<DbState>() else {
        return "default";
    };
    match hub
        .site_permission_get(&db, origin, "notifications")
        .as_deref()
    {
        Ok("allow") => "granted",
        Ok("block") => "denied",
        _ => "default",
    }
}

#[cfg(target_os = "macos")]
fn handle_macos_notification_message(
    app: &AppHandle,
    tab_id: &str,
    native_frame_origin: Option<&str>,
    frame_info: &objc2_web_kit::WKFrameInfo,
    raw_json: &str,
) {
    use objc2::Message;
    if raw_json.len() > 16384 {
        return;
    }
    let Ok(parsed) = serde_json::from_str::<serde_json::Value>(raw_json) else {
        return;
    };
    let op = parsed.get("op").and_then(|v| v.as_str()).unwrap_or("");
    let frame_token = parsed
        .get("frameToken")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_string();

    let origin_opt = native_frame_origin.and_then(normalize_notification_origin);
    let top_origin = resolve_tab_top_origin(app, tab_id);
    let is_same_origin = unsafe { frame_info.isMainFrame() }
        || origin_opt
            .as_ref()
            .is_some_and(|o| top_origin.as_deref() == Some(o.as_str()));

    if op == "hello" {
        if !frame_token.is_empty() && frame_token.len() <= 128 {
            macos_notif_store::LIVE_FRAMES.with(|m| {
                let mut map = m.borrow_mut();
                let tab_cnt = map.values().filter(|v| v.tab_id == tab_id).count();
                if can_insert_tab_scoped_entry(
                    tab_cnt,
                    map.len(),
                    map.contains_key(&frame_token),
                    MAX_TAB_FRAMES,
                    MAX_GLOBAL_LIVE_FRAMES,
                ) {
                    map.insert(
                        frame_token.clone(),
                        macos_notif_store::MacLiveFrame {
                            tab_id: tab_id.to_string(),
                            origin: origin_opt.clone().unwrap_or_default(),
                            is_same_origin,
                            frame_info: frame_info.retain(),
                        },
                    );
                }
            });
        }
        let perm = effective_web_perm_string(app, origin_opt.as_deref(), is_same_origin);
        eval_macos_notify_recv(
            app,
            tab_id,
            Some(frame_info),
            serde_json::json!({ "op": "syncPerm", "perm": perm }),
        );
        return;
    }

    if op == "requestPermission" {
        let req_id = parsed
            .get("reqId")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string();
        let user_initiated = parsed
            .get("userInitiated")
            .and_then(|v| v.as_bool())
            .unwrap_or(false);
        let (feature_enabled, master_enabled, stored_perm, session_dismissed) =
            query_notification_perm_inputs(app, tab_id, origin_opt.as_deref());
        let decision = compute_permission_decision(
            feature_enabled,
            master_enabled,
            origin_opt.is_some(),
            is_same_origin,
            &stored_perm,
            user_initiated,
            session_dismissed,
        );
        match decision {
            NotificationPermissionDecision::AllowImmediate => {
                if let Some(hub) = app.try_state::<NotificationHub>() {
                    hub.record_permission_decision("allow_cached", user_initiated);
                }
                eval_macos_notify_recv(
                    app,
                    tab_id,
                    Some(frame_info),
                    serde_json::json!({ "op": "permResult", "reqId": req_id, "perm": "granted" }),
                );
            }
            NotificationPermissionDecision::DenyQuiet => {
                eval_macos_notify_recv(
                    app,
                    tab_id,
                    Some(frame_info),
                    serde_json::json!({ "op": "permResult", "reqId": req_id, "perm": "denied" }),
                );
            }
            NotificationPermissionDecision::DenyQuietNoGesture => {
                if let Some(orig) = origin_opt.as_deref() {
                    emit_quiet_permission_chip(
                        app,
                        tab_id,
                        orig,
                        session_dismissed,
                        user_initiated,
                    );
                }
                eval_macos_notify_recv(
                    app,
                    tab_id,
                    Some(frame_info),
                    serde_json::json!({ "op": "permResult", "reqId": req_id, "perm": "default" }),
                );
            }
            NotificationPermissionDecision::DeferAndPrompt => {
                let Some(orig) = origin_opt else {
                    eval_macos_notify_recv(
                        app,
                        tab_id,
                        Some(frame_info),
                        serde_json::json!({ "op": "permResult", "reqId": req_id, "perm": "denied" }),
                    );
                    return;
                };
                let request_id = next_native_perm_req_id();
                let inserted = macos_notif_store::PENDING_PERMS.with(|m| {
                    let mut map = m.borrow_mut();
                    let tab_cnt = map.values().filter(|v| v.tab_id == tab_id).count();
                    if !can_insert_tab_scoped_entry(
                        tab_cnt,
                        map.len(),
                        map.contains_key(&request_id),
                        MAX_TAB_FRAMES,
                        MAX_GLOBAL_LIVE_FRAMES,
                    ) {
                        return false;
                    }
                    map.insert(
                        request_id.clone(),
                        macos_notif_store::MacPendingPerm {
                            tab_id: tab_id.to_string(),
                            req_id: req_id.clone(),
                            frame_info: frame_info.retain(),
                        },
                    );
                    true
                });
                if !inserted {
                    eval_macos_notify_recv(
                        app,
                        tab_id,
                        Some(frame_info),
                        serde_json::json!({ "op": "permResult", "reqId": req_id, "perm": "denied" }),
                    );
                    return;
                }
                queue_permission_prompt_to_ui(
                    app,
                    request_id,
                    tab_id,
                    &orig,
                    Some(frame_token),
                    Some(req_id),
                    user_initiated,
                    "macos",
                );
            }
        }
        return;
    }

    if op == "notify" || op == "showNotification" {
        let notif_id = parsed
            .get("notifId")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string();
        let req_id = parsed
            .get("reqId")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string();
        let enabled = app
            .try_state::<NotificationHub>()
            .is_some_and(|h| h.is_feature_enabled());
        if !enabled || notif_id.is_empty() {
            if op == "showNotification" && !req_id.is_empty() {
                eval_macos_notify_recv(
                    app,
                    tab_id,
                    Some(frame_info),
                    serde_json::json!({ "op": "showResult", "reqId": req_id, "ok": false }),
                );
            }
            return;
        }
        let Some(orig) = origin_opt else {
            if op == "showNotification" && !req_id.is_empty() {
                eval_macos_notify_recv(
                    app,
                    tab_id,
                    Some(frame_info),
                    serde_json::json!({ "op": "showResult", "reqId": req_id, "ok": false }),
                );
            }
            return;
        };
        if !frame_token.is_empty() && frame_token.len() <= 128 {
            macos_notif_store::LIVE_FRAMES.with(|m| {
                let mut map = m.borrow_mut();
                let tab_cnt = map.values().filter(|v| v.tab_id == tab_id).count();
                if can_insert_tab_scoped_entry(
                    tab_cnt,
                    map.len(),
                    map.contains_key(&frame_token),
                    MAX_TAB_FRAMES,
                    MAX_GLOBAL_LIVE_FRAMES,
                ) {
                    map.insert(
                        frame_token.clone(),
                        macos_notif_store::MacLiveFrame {
                            tab_id: tab_id.to_string(),
                            origin: orig.clone(),
                            is_same_origin,
                            frame_info: frame_info.retain(),
                        },
                    );
                }
            });
            macos_notif_store::NOTIF_FRAMES.with(|m| {
                let mut map = m.borrow_mut();
                let key = (tab_id.to_string(), notif_id.clone());
                let tab_cnt = map.keys().filter(|(tid, _)| tid == tab_id).count();
                if can_insert_tab_scoped_entry(
                    tab_cnt,
                    map.len(),
                    map.contains_key(&key),
                    MAX_TAB_FRAMES,
                    MAX_GLOBAL_LIVE_FRAMES,
                ) {
                    map.insert(key, frame_token.clone());
                }
            });
        }
        let top_url = resolve_tab_top_url(app, tab_id).unwrap_or_else(|| orig.clone());
        let page_url = if is_same_origin && normalize_notification_origin(&top_url).as_deref() == Some(orig.as_str()) {
            top_url
        } else {
            orig.clone()
        };
        let (is_tab_fs, is_win_focused) = read_tab_focus_and_fs(app, tab_id);
        let input = NotificationIngestInput {
            source_kind: "web".to_string(),
            source_id: orig.clone(),
            native_origin: Some(orig),
            conversation_id: None,
            tab_id: Some(tab_id.to_string()),
            page_url,
            profile_id: None,
            title: parsed
                .get("title")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string(),
            body: parsed
                .get("body")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string(),
            tag: parsed
                .get("tag")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string(),
            require_interaction: parsed
                .get("requireInteraction")
                .and_then(|v| v.as_bool())
                .unwrap_or(false),
            silent: parsed
                .get("silent")
                .and_then(|v| v.as_bool())
                .unwrap_or(false),
            is_tab_fullscreen: is_tab_fs,
            is_window_focused: is_win_focused,
            is_same_origin_frame: is_same_origin,
            page_notif_id: Some(notif_id.clone()),
        };

        let accepted = match (
            app.try_state::<NotificationHub>(),
            app.try_state::<DbState>(),
        ) {
            (Some(hub), Some(db)) => match hub.ingest(app, &db, input) {
                Ok(IngestOutcome::Accepted { item, .. }) => {
                    hub.register_active_handle(&item.id, tab_id);
                    true
                }
                _ => false,
            },
            _ => false,
        };

        if !accepted {
            macos_notif_store::NOTIF_FRAMES.with(|m| {
                m.borrow_mut().remove(&(tab_id.to_string(), notif_id));
            });
        }
        if op == "showNotification" && !req_id.is_empty() {
            eval_macos_notify_recv(
                app,
                tab_id,
                Some(frame_info),
                serde_json::json!({ "op": "showResult", "reqId": req_id, "ok": accepted }),
            );
        }
        return;
    }

    if op == "close" {
        let notif_id = parsed
            .get("notifId")
            .and_then(|v| v.as_str())
            .unwrap_or("");
        if notif_id.is_empty() {
            return;
        }
        macos_notif_store::NOTIF_FRAMES.with(|m| {
            m.borrow_mut()
                .remove(&(tab_id.to_string(), notif_id.to_string()));
        });
        if let (Some(hub), Some(db)) = (
            app.try_state::<NotificationHub>(),
            app.try_state::<DbState>(),
        ) {
            if let Some(db_id) = hub.find_db_id_for_page_notif(tab_id, notif_id) {
                let sink = TauriNotificationSink { app: app.clone() };
                let activator = TauriNotificationActivator { app: app.clone() };
                if let Ok(unread) = hub.dismiss_with_adapters(&db, &db_id, &sink, &activator) {
                    let _ = app.emit(
                        "notification-dismissed",
                        serde_json::json!({
                            "id": db_id,
                            "unread_count": unread,
                        }),
                    );
                }
            }
        }
    }
}

#[cfg(windows)]
mod win_notif_store {
    use std::cell::RefCell;
    use std::collections::HashMap;
    use webview2_com::Microsoft::Web::WebView2::Win32::{
        ICoreWebView2Deferral, ICoreWebView2Notification,
        ICoreWebView2PermissionRequestedEventArgs, COREWEBVIEW2_PERMISSION_STATE_DENY,
    };

    pub(crate) struct WinPendingPerm {
        pub tab_id: String,
        pub args: ICoreWebView2PermissionRequestedEventArgs,
        pub deferral: ICoreWebView2Deferral,
    }

    thread_local! {
        pub(crate) static PENDING_PERMS: RefCell<HashMap<String, WinPendingPerm>> =
            RefCell::new(HashMap::new());
        pub(crate) static NOTIFS: RefCell<HashMap<(String, String), ICoreWebView2Notification>> =
            RefCell::new(HashMap::new());
    }

    pub(crate) fn resolve_pending_perm_ids(handler_ids: &[String], allow: bool) {
        use webview2_com::Microsoft::Web::WebView2::Win32::{
            ICoreWebView2PermissionRequestedEventArgs2, COREWEBVIEW2_PERMISSION_STATE_ALLOW,
            COREWEBVIEW2_PERMISSION_STATE_DENY,
        };
        use windows::core::Interface;

        let state_val = if allow {
            COREWEBVIEW2_PERMISSION_STATE_ALLOW
        } else {
            COREWEBVIEW2_PERMISSION_STATE_DENY
        };
        PENDING_PERMS.with(|m| {
            let mut map = m.borrow_mut();
            for hid in handler_ids {
                if let Some(entry) = map.remove(hid) {
                    unsafe {
                        if let Ok(args2) =
                            entry.args.cast::<ICoreWebView2PermissionRequestedEventArgs2>()
                        {
                            let _ = args2.SetHandled(true);
                        }
                        let _ = entry.args.SetState(state_val);
                        let _ = entry.deferral.Complete();
                    }
                }
            }
        });
    }

    pub(crate) fn insert_pending_perm(
        request_id: String,
        tab_id: String,
        _origin: String,
        args: ICoreWebView2PermissionRequestedEventArgs,
        deferral: ICoreWebView2Deferral,
    ) {
        PENDING_PERMS.with(|m| {
            let mut map = m.borrow_mut();
            let tab_cnt = map.values().filter(|v| v.tab_id == tab_id).count();
            if !super::can_insert_tab_scoped_entry(
                tab_cnt,
                map.len(),
                map.contains_key(&request_id),
                super::MAX_TAB_FRAMES,
                super::MAX_GLOBAL_LIVE_FRAMES,
            ) {
                let _ = unsafe { args.SetState(COREWEBVIEW2_PERMISSION_STATE_DENY) };
                let _ = unsafe { deferral.Complete() };
                return;
            }
            map.insert(
                request_id,
                WinPendingPerm {
                    tab_id,
                    args,
                    deferral,
                },
            );
        });
    }

    pub(crate) fn insert_notif(
        tab_id: String,
        page_notif_id: String,
        notif: ICoreWebView2Notification,
    ) {
        NOTIFS.with(|m| {
            m.borrow_mut().insert((tab_id, page_notif_id), notif);
        });
    }

    pub(crate) fn remove_by_page_id(tab_id: &str, page_notif_id: &str) {
        NOTIFS.with(|m| {
            m.borrow_mut()
                .remove(&(tab_id.to_string(), page_notif_id.to_string()));
        });
    }

    pub(crate) unsafe fn drop_tab(tab_id: &str) {
        PENDING_PERMS.with(|m| {
            let mut map = m.borrow_mut();
            let keys: Vec<String> = map
                .iter()
                .filter_map(|(k, v)| (v.tab_id == tab_id).then(|| k.clone()))
                .collect();
            for k in keys {
                if let Some(entry) = map.remove(&k) {
                    let _ = entry.args.SetState(COREWEBVIEW2_PERMISSION_STATE_DENY);
                    let _ = entry.deferral.Complete();
                }
            }
        });
        NOTIFS.with(|m| {
            m.borrow_mut().retain(|(tid, _), _| tid != tab_id);
        });
    }
}

pub fn dispatch_notification_page_event(
    app: &AppHandle,
    tab_id: &str,
    notif_id: &str,
    event_name: &str,
) {
    if !matches!(event_name, "show" | "click" | "close" | "error") {
        return;
    }
    let app_run = app.clone();
    let tid = tab_id.to_string();
    let nid = notif_id.to_string();
    let ev = event_name.to_string();
    let _ = app.run_on_main_thread(move || {
        #[cfg(target_os = "macos")]
        {
            let frame_opt = macos_notif_store::NOTIF_FRAMES.with(|m| {
                let mut map = m.borrow_mut();
                let key = (tid.clone(), nid.clone());
                let token = if ev == "close" || ev == "error" {
                    map.remove(&key)
                } else {
                    map.get(&key).cloned()
                }?;
                macos_notif_store::LIVE_FRAMES.with(|lf| {
                    lf.borrow()
                        .get(&token)
                        .map(|f| f.frame_info.clone())
                })
            });
            if let Some(frame_info) = frame_opt {
                eval_macos_notify_recv(
                    &app_run,
                    &tid,
                    Some(&frame_info),
                    serde_json::json!({ "op": "notifEvent", "notifId": nid, "event": ev }),
                );
            }
        }
        #[cfg(windows)]
        unsafe {
            win_notif_store::NOTIFS.with(|m| {
                let mut map = m.borrow_mut();
                let key = (tid.clone(), nid.clone());
                let notif_opt = if ev == "close" || ev == "error" {
                    map.remove(&key)
                } else {
                    map.get(&key).cloned()
                };
                if let Some(notif) = notif_opt {
                    match ev.as_str() {
                        "click" => {
                            let _ = notif.ReportClicked();
                        }
                        "close" => {
                            let _ = notif.ReportClosed();
                        }
                        _ => {}
                    }
                }
            });
        }
        #[cfg(not(any(target_os = "macos", windows)))]
        {
            let _ = (&app_run, &tid, &nid, &ev);
        }
    });
}

pub fn resolve_native_permission_request(
    app: &AppHandle,
    req: &PendingPermissionRequest,
    decision: &str,
) {
    let app_run = app.clone();
    let req_c = req.clone();
    let dec = decision.to_string();
    let _ = app.run_on_main_thread(move || {
        let perm_api = match dec.as_str() {
            "allow" => "granted",
            "block" => "denied",
            _ => "default",
        };
        #[cfg(target_os = "macos")]
        {
            let entry_opt = macos_notif_store::PENDING_PERMS
                .with(|m| m.borrow_mut().remove(&req_c.request_id));
            if let Some(entry) = entry_opt {
                eval_macos_notify_recv(
                    &app_run,
                    &entry.tab_id,
                    Some(&entry.frame_info),
                    serde_json::json!({
                        "op": "permResult",
                        "reqId": entry.req_id,
                        "perm": perm_api,
                    }),
                );
            }
            if dec == "allow" || dec == "block" {
                sync_permission_to_tabs_for_origin(&app_run, &req_c.origin, &dec);
            }
        }
        #[cfg(windows)]
        {
            win_notif_store::resolve_pending_perm_ids(&[req_c.request_id.clone()], dec == "allow");
        }
        #[cfg(not(any(target_os = "macos", windows)))]
        {
            let _ = (&app_run, &req_c, &dec, perm_api);
        }
    });
}

#[cfg(windows)]
fn resolve_windows_tab_permissions_on_main(app: &AppHandle, handler_ids: Vec<String>, allow: bool) {
    if handler_ids.is_empty() {
        return;
    }
    let _ = app.run_on_main_thread(move || {
        win_notif_store::resolve_pending_perm_ids(&handler_ids, allow);
    });
}

fn sync_permission_to_single_tab(app: &AppHandle, tab_id: &str, origin: &str) {
    let Some(norm) = normalize_notification_origin(origin) else {
        return;
    };
    let perm_str = app
        .try_state::<NotificationHub>()
        .and_then(|hub| {
            if !hub.is_feature_enabled() {
                return Some("block".to_string());
            }
            app.try_state::<DbState>()
                .and_then(|db| hub.site_permission_get(&db, &norm, "notifications").ok())
        })
        .unwrap_or_else(|| "ask".to_string());
    let perm_api = match perm_str.as_str() {
        "allow" => "granted",
        "block" => "denied",
        _ => "default",
    };
    #[cfg(target_os = "macos")]
    {
        let app_run = app.clone();
        let tid = tab_id.to_string();
        let api_str = perm_api.to_string();
        let _ = app.run_on_main_thread(move || {
            let frames: Vec<(objc2::rc::Retained<objc2_web_kit::WKFrameInfo>, bool)> =
                macos_notif_store::LIVE_FRAMES.with(|lf| {
                    lf.borrow()
                        .values()
                        .filter(|f| f.tab_id == tid && f.origin == norm)
                        .map(|f| (f.frame_info.clone(), f.is_same_origin))
                        .collect()
                });
            for (fi, is_same) in frames {
                eval_macos_notify_recv(
                    &app_run,
                    &tid,
                    Some(&fi),
                    serde_json::json!({
                        "op": "syncPerm",
                        "perm": if is_same { api_str.as_str() } else { "denied" },
                    }),
                );
            }
        });
    }
    #[cfg(not(target_os = "macos"))]
    {
        let _ = (app, tab_id, norm, perm_api);
    }
}

pub fn sync_permission_to_tabs_for_origin(app: &AppHandle, origin: &str, perm_state: &str) {
    let Some(norm) = normalize_notification_origin(origin) else {
        return;
    };
    let perm_api = match perm_state.trim().to_ascii_lowercase().as_str() {
        "allow" => "granted",
        "block" => "denied",
        _ => "default",
    };
    let app_run = app.clone();
    let api_str = perm_api.to_string();
    let _ = app.run_on_main_thread(move || {
        #[cfg(target_os = "macos")]
        {
            let frames: Vec<(String, objc2::rc::Retained<objc2_web_kit::WKFrameInfo>, bool)> =
                macos_notif_store::LIVE_FRAMES.with(|lf| {
                    lf.borrow()
                        .values()
                        .filter(|f| f.origin == norm)
                        .map(|f| (f.tab_id.clone(), f.frame_info.clone(), f.is_same_origin))
                        .collect()
                });
            for (tid, fi, is_same) in frames {
                eval_macos_notify_recv(
                    &app_run,
                    &tid,
                    Some(&fi),
                    serde_json::json!({
                        "op": "syncPerm",
                        "perm": if is_same { api_str.as_str() } else { "denied" },
                    }),
                );
            }
        }
        #[cfg(not(target_os = "macos"))]
        {
            let _ = (&app_run, &norm, &api_str);
        }
    });
}

fn clear_tab_notifications_on_navigation(
    app: &AppHandle,
    tab_id: &str,
    keep_origin: Option<&str>,
) {
    let had_pending = app
        .try_state::<NotificationHub>()
        .map(|hub| {
            let had = hub.pending_permission_count_for_tab(tab_id) > 0;
            hub.drop_tab_navigation_handles(tab_id, keep_origin);
            had
        })
        .unwrap_or(false);
    if had_pending {
        let _ = app.emit(
            "notification-permission-cleared",
            serde_json::json!({ "tab_id": tab_id }),
        );
    }
    let app_run = app.clone();
    let tid = tab_id.to_string();
    let _ = app.run_on_main_thread(move || {
        #[cfg(target_os = "macos")]
        macos_notif_store::drop_tab_pending_and_notifs(&tid);
        #[cfg(windows)]
        unsafe {
            win_notif_store::drop_tab(&tid);
        }
        let _ = (&app_run, &tid);
    });
}

pub fn drop_native_tab_notification_handles(app: &AppHandle, tab_id: &str) {
    let _ = app.emit(
        "notification-permission-cleared",
        serde_json::json!({ "tab_id": tab_id }),
    );
    let app_run = app.clone();
    let tid = tab_id.to_string();
    let _ = app.run_on_main_thread(move || {
        #[cfg(target_os = "macos")]
        macos_notif_store::drop_tab(&tid);
        #[cfg(windows)]
        unsafe {
            win_notif_store::drop_tab(&tid);
        }
        let _ = (&app_run, &tid);
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[cfg(target_os = "macos")]
    #[test]
    fn test_v041_macos_url_observer_class_registers() {
        // Registers the class and verifies the KVO override signature against NSObject.
        use objc2::ClassType;
        let cls = SatzTabUrlObserver::class();
        assert_eq!(cls.name().to_str().unwrap(), "SatzTabUrlObserver");
        assert!(cls
            .instance_method(objc2::sel!(observeValueForKeyPath:ofObject:change:context:))
            .is_some());
    }

    #[cfg(target_os = "macos")]
    #[test]
    fn test_v041_macos_snapshot_png_is_downscaled_in_memory() {
        use objc2::rc::{Allocated, Retained};
        use objc2::runtime::AnyObject;
        use objc2_foundation::NSSize;
        unsafe {
            let alloc: Allocated<AnyObject> = objc2::msg_send![objc2::class!(NSImage), alloc];
            let img: Option<Retained<AnyObject>> =
                objc2::msg_send![alloc, initWithSize: NSSize::new(80.0, 40.0)];
            let img = img.expect("NSImage");
            let png = macos_image_to_png(&img, 40.0, 30.0).expect("png bytes");
            let url = crate::history::png_data_url(&png).expect("png signature");
            assert!(url.starts_with("data:image/png;base64,"));
            // IHDR width/height (big endian) at bytes 16..24: scaled to fit 40x30 keeping aspect.
            let w = u32::from_be_bytes([png[16], png[17], png[18], png[19]]);
            let h = u32::from_be_bytes([png[20], png[21], png[22], png[23]]);
            assert_eq!((w, h), (40, 20));
        }
    }

    #[test]
    fn test_lru_cap_evicts_oldest_non_visible_tabs_at_8() {
        let max_cap = WebviewManagerState::default().max_live_tabs;
        assert_eq!(max_cap, 8);
        let base = Instant::now();
        let mut live: Vec<String> = Vec::new();
        let mut last_shown: HashMap<String, Instant> = HashMap::new();

        // Simulate opening 10 tabs sequentially with max_live_tabs = 8
        for i in 1..=10 {
            let tid = format!("t{}", i);
            let mut protected = HashSet::new();
            protected.insert(tid.clone());
            // Suppose t1 is also currently visible in split view
            protected.insert("t1".to_string());

            let evicted =
                select_lru_eviction_candidates(live.clone(), &last_shown, &protected, max_cap);
            for ev in evicted {
                live.retain(|x| x != &ev);
                last_shown.remove(&ev);
            }

            live.push(tid.clone());
            last_shown.insert(tid, base + Duration::from_secs(i));
            assert!(
                live.len() <= max_cap,
                "Live tab webviews ({}) exceeded cap ({})",
                live.len(),
                max_cap
            );
        }

        assert_eq!(live.len(), max_cap);
        // t1 was protected (visible), so t2 and t3 (oldest non-visible) must have been evicted
        assert!(live.contains(&"t1".to_string()));
        assert!(!live.contains(&"t2".to_string()));
        assert!(!live.contains(&"t3".to_string()));
        assert!(live.contains(&"t10".to_string()));
    }

    #[test]
    fn test_url_classification_10_cases() {
        let cases = [
            ("https://bbc.com", true),
            ("bbc.co.uk/news", true),
            ("localhost:3000", true),
            ("127.0.0.1:8010", true),
            ("?bbc.co.uk", false),
            ("what is happening in Greenland", false),
            ("github.com/feamando/sgs", true),
            ("rust async traits", false),
            ("dw.com", true),
            ("how does rust borrow checker work", false),
        ];
        for (input, expected_is_url) in cases {
            assert_eq!(
                is_likely_url_token(input),
                expected_is_url,
                "Failed URL classification for {:?}",
                input
            );
        }
    }

    #[test]
    fn test_capture_cache_and_shared_deadline() {
        let mut visible = HashSet::new();
        visible.insert("tab-1".to_string());

        let mut cache = HashMap::new();
        for i in 1..=8 {
            let tid = format!("tab-{}", i);
            cache.insert(
                tid.clone(),
                TabCaptureCacheEntry {
                    tab_id: tid,
                    url: format!("https://example.com/{}", i),
                    captured_at: 1_700_000_000,
                    text_hash: 12345,
                },
            );
        }

        // Visible tab-1 MUST be recaptured even when URL matches cache
        assert!(should_recapture_tab(
            "tab-1",
            "https://example.com/1",
            &visible,
            &cache
        ));

        // Non-visible tabs 2..7 whose URL matches cache MUST NOT be recaptured (use cache)
        for i in 2..=7 {
            assert!(!should_recapture_tab(
                &format!("tab-{}", i),
                &format!("https://example.com/{}", i),
                &visible,
                &cache
            ));
        }

        // Non-visible tab-8 whose URL changed since last capture MUST be recaptured
        assert!(should_recapture_tab(
            "tab-8",
            "https://example.com/8-new-page",
            &visible,
            &cache
        ));

        // Uncached tab-9 MUST be recaptured
        assert!(should_recapture_tab(
            "tab-9",
            "https://example.com/9",
            &visible,
            &cache
        ));

        // Shared 800 ms deadline across 8 hung receivers must complete in ~800 ms, not 8 * 1200 ms
        let mut rxs = Vec::new();
        let mut _txs = Vec::new();
        for _ in 0..8 {
            let (tx, rx) = std::sync::mpsc::channel::<()>();
            _txs.push(tx);
            rxs.push(rx);
        }
        let t0 = Instant::now();
        let completed = wait_for_receivers_with_shared_deadline(rxs, Duration::from_millis(800));
        let elapsed = t0.elapsed();
        assert_eq!(completed, 0);
        assert!(
            elapsed < Duration::from_millis(980),
            "Shared deadline took {:?}, expected ~800ms",
            elapsed
        );
    }

    #[test]
    fn test_child_webview_bounds_never_overlap_toolbar() {
        // 1. Single-tab on Windows (titlebar_inset = 0) and macOS (titlebar_inset = 28)
        let single_spec = TabBoundsSpec {
            tab_id: "t-single".to_string(),
            url: "https://example.com".to_string(),
            x: 220.0,
            y: 70.0,
            w: 940.0,
            h: 808.0,
            toolbar_bottom: Some(70.0),
            viewport_h: Some(900.0),
        };
        let (_wx, wy, _ww, wh) = compute_child_webview_bounds(&single_spec, 0.0);
        assert!(wy >= 70.0, "Windows child_y ({}) must be >= toolbar_bottom (70.0)", wy);
        assert_eq!(wh, 808.0);

        let (_mx, my, _mw, mh) = compute_child_webview_bounds(&single_spec, 28.0);
        // In macOS parent_view coordinates, titlebar is 0..28, tab strip is 28..62, toolbar is 62..98
        assert!(
            my >= 70.0 + 28.0,
            "macOS child_y ({}) must be >= toolbar_bottom + titlebar_inset (98.0)",
            my
        );
        assert_eq!(mh, 808.0);

        // 2. Even if a stale layout measurement passes y < toolbar_bottom (e.g. y = 42.0 while toolbar_bottom = 70.0),
        // compute_child_webview_bounds clamps y >= toolbar_bottom and shrinks height accordingly.
        let overlapping_spec = TabBoundsSpec {
            tab_id: "t-overlap".to_string(),
            url: "https://example.com".to_string(),
            x: 220.0,
            y: 42.0,
            w: 940.0,
            h: 800.0,
            toolbar_bottom: Some(70.0),
            viewport_h: Some(900.0),
        };
        let (_, cy_win, _, ch_win) = compute_child_webview_bounds(&overlapping_spec, 0.0);
        assert_eq!(cy_win, 70.0);
        assert_eq!(ch_win, 772.0);

        let (_, cy_mac, _, ch_mac) = compute_child_webview_bounds(&overlapping_spec, 28.0);
        assert_eq!(cy_mac, 98.0);
        assert_eq!(ch_mac, 772.0);

        // 3. Compare 2-up and 4-up (top row toolbar_bottom = 70, bottom row toolbar_bottom = 490)
        for (tb_bottom, slot_y, slot_h) in [(70.0, 70.0, 380.0), (490.0, 490.0, 380.0)] {
            let tile_spec = TabBoundsSpec {
                tab_id: "t-compare".to_string(),
                url: "https://example.com".to_string(),
                x: 220.0,
                y: slot_y,
                w: 470.0,
                h: slot_h,
                toolbar_bottom: Some(tb_bottom),
                viewport_h: Some(900.0),
            };
            let (_, y_w, _, _) = compute_child_webview_bounds(&tile_spec, 0.0);
            assert!(y_w >= tb_bottom);
            let (_, y_m, _, _) = compute_child_webview_bounds(&tile_spec, 28.0);
            assert!(y_m >= tb_bottom + 28.0);
        }

        // 3b. macOS FullSizeContentView titlebar inset (v0.7.1 regression guard):
        // Under TitleBarStyle::Visible, NSWindow.frame == contentView.frame (diff == 0.0),
        // while contentLayoutRect reflects the real obstructed titlebar height (32pt on macOS 27+,
        // 28pt on older macOS, 38pt with larger toolbars). Must NEVER return 0.0 in windowed mode.
        assert_eq!(
            compute_macos_titlebar_inset_from_rects(900.0, 0.0, 900.0, 0.0, 868.0, true, false),
            Some(32.0)
        );
        assert_eq!(
            compute_macos_titlebar_inset_from_rects(900.0, 0.0, 900.0, 0.0, 872.0, true, false),
            Some(28.0)
        );
        assert_eq!(
            compute_macos_titlebar_inset_from_rects(900.0, 0.0, 900.0, 0.0, 862.0, true, false),
            Some(38.0)
        );
        // Preserves exact inset across vertical resize
        assert_eq!(
            compute_macos_titlebar_inset_from_rects(700.0, 0.0, 700.0, 0.0, 668.0, true, false),
            Some(32.0)
        );
        // Non-FullSizeContentView: contentView already sits below titlebar -> 0.0 inset
        assert_eq!(
            compute_macos_titlebar_inset_from_rects(900.0, 0.0, 868.0, 0.0, 868.0, false, false),
            Some(0.0)
        );
        // Native fullscreen: titlebar auto-hides -> 0.0 inset
        assert_eq!(
            compute_macos_titlebar_inset_from_rects(900.0, 0.0, 900.0, 0.0, 868.0, true, true),
            Some(0.0)
        );
        // Pre-layout FullSizeContentView with un-inset layout rect must return None (fallback), never 0.0
        assert_eq!(
            compute_macos_titlebar_inset_from_rects(900.0, 0.0, 900.0, 0.0, 900.0, true, false),
            None
        );
        assert_eq!(
            compute_macos_titlebar_inset_from_rects(f64::NAN, 0.0, 900.0, 0.0, 868.0, true, false),
            None
        );
        // Open-URL alignment check against chrome bottom (99) + slot top (105) in 1440x900 window
        let mac_inset = compute_macos_titlebar_inset_from_rects(900.0, 0.0, 900.0, 0.0, 868.0, true, false)
            .expect("macOS windowed inset must resolve");
        let open_url_spec = TabBoundsSpec {
            tab_id: "tab-url".to_string(),
            url: "https://example.com".to_string(),
            x: 241.0,
            y: 105.0,
            w: 1182.0,
            h: 754.0,
            toolbar_bottom: Some(103.0),
            viewport_h: Some(868.0),
        };
        let (ux, uy, uw, uh) = compute_child_webview_bounds(&open_url_spec, mac_inset);
        assert_eq!((ux, uy, uw, uh), (241.0, 137.0, 1182.0, 754.0));
        assert!(uy >= 99.0 + mac_inset + 6.0);
        assert!(uy + uh <= 900.0);

        // 4. Default browser user agent is non-empty, realistic, and modern on macOS
        let ua = default_browser_user_agent();
        assert!(ua.starts_with("Mozilla/5.0 ("));
        assert!(ua.contains("AppleWebKit/"));
        #[cfg(target_os = "macos")]
        {
            assert!(ua.contains("Version/27.2 Safari/605.1.15"));
            assert_eq!(
                macos_safari_ua_application_name_from(ua),
                "Version/27.2 Safari/605.1.15"
            );
        }
        assert_eq!(
            macos_safari_ua_application_name_from(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/27.2 Safari/605.1.15"
            ),
            "Version/27.2 Safari/605.1.15"
        );
        assert_eq!(
            macos_safari_ua_application_name_from("Mozilla/5.0 (Windows NT 10.0)"),
            "Version/27.2 Safari/605.1.15"
        );

        // 5. WebView JSON decoder & unsubscribe actor JS builder
        let decoded = decode_webview_json_value("\"{\\\"status\\\":\\\"clicked\\\",\\\"clicked_label\\\":\\\"Abmelden\\\"}\"").unwrap();
        assert_eq!(decoded.get("status").and_then(|v| v.as_str()), Some("clicked"));
        assert_eq!(decoded.get("clicked_label").and_then(|v| v.as_str()), Some("Abmelden"));
        let actor_js = build_unsubscribe_actor_js(true, Some("button#unsub"));
        assert!(actor_js.contains("unsubscribe") && actor_js.contains("abmelden"));
        assert!(actor_js.contains("matched_selector") && actor_js.contains("button#unsub"));

        // 6. Interactive affordance DOM map & gated tab action safety guards
        let affordance_js = dom_affordance_js();
        let capture_js = dom_capture_js();
        assert!(affordance_js.contains("data-satz-eid"));
        assert!(affordance_js.contains("current-password"));
        assert!(affordance_js.contains("cc-number"));
        assert!(capture_js.contains("elements"));

        let tab_act_js = build_tab_action_js(&TabActionPayload {
            expected_origin: "https://shop.example".to_string(),
            eid: "e4".to_string(),
            action_kind: "select".to_string(),
            value: "M".to_string(),
            element_label: "Size".to_string(),
            selector_hint: None,
        });
        assert!(tab_act_js.contains("https://shop.example"));
        assert!(tab_act_js.contains("origin_mismatch"));
        assert!(tab_act_js.contains("blocked_sensitive"));
        assert!(tab_act_js.contains("e4"));

        // 7. Loopback WebView bridge auth checks
        assert!(is_authorized_bridge_request(
            Some("127.0.0.1:41234"),
            Some("secret-tok"),
            41234,
            "secret-tok"
        ));
        assert!(!is_authorized_bridge_request(
            Some("evil.com:41234"),
            Some("secret-tok"),
            41234,
            "secret-tok"
        ));
        assert!(!is_authorized_bridge_request(
            Some("127.0.0.1:41234"),
            Some("wrong-tok"),
            41234,
            "secret-tok"
        ));
        assert!(!is_authorized_bridge_request(
            Some("127.0.0.1:41234"),
            None,
            41234,
            "secret-tok"
        ));

        // 8. Middle-click / Ctrl+Click background-open deduplication state
        let mgr_state = WebviewManagerState::default();
        assert!(
            !mgr_state.consume_bg_open_if_recent("tab-1", "https://example.com/a"),
            "Without a middle/mod gesture, new window defaults to foreground"
        );
        mgr_state.record_bg_open_gesture("tab-1");
        assert!(
            mgr_state.consume_bg_open_if_recent("tab-1", "https://example.com/b"),
            "Middle/mod gesture marks next new-window event as background tab"
        );
        assert!(
            !mgr_state.should_emit_aux_fallback("tab-1", "https://example.com/b"),
            "Aux fallback must not duplicate a tab already handled by on_new_window"
        );
        assert!(
            mgr_state.should_emit_aux_fallback("tab-2", "https://example.com/c"),
            "Aux fallback emits when native NewWindowRequested did not fire on another tab"
        );
        assert!(
            !mgr_state.should_emit_aux_fallback("tab-2", "https://example.com/c"),
            "Duplicate aux fallback on same tab within cooldown is suppressed"
        );
        let bg_js = child_tab_bg_open_script();
        assert!(bg_js.contains("auxclick"));
        assert!(bg_js.contains("ctrlKey"));
        assert!(bg_js.contains("metaKey"));
        assert!(bg_js.contains("'click'"));
        assert!(bg_js.contains("__satz_bg_fallback__:"));
        assert!(bg_js.contains("__satz_fg_fallback__:"));
        #[cfg(target_os = "macos")]
        assert!(bg_js.contains("satzBg"));
        #[cfg(target_os = "windows")]
        assert!(bg_js.contains("postMessage"));

        // 9. Website DOM translation extract + in-place patch/restore builders
        let extract_js = build_translate_extract_js();
        assert!(extract_js.contains("SKIP_TAGS"));
        assert!(extract_js.contains("notranslate"));
        assert!(extract_js.contains("origNodes"));
        assert!(extract_js.contains("[[${slotId}]]"));

        let apply_js = build_translate_apply_js(
            "apply",
            Some(&serde_json::json!({"__title__": "Translated Page", "b0": "Hallo [[0]]Welt[[/0]]"})),
        )
        .expect("apply mode should build JS");
        assert!(apply_js.contains("Translated Page"));
        assert!(apply_js.contains("showingTranslated"));
        assert!(apply_js.contains("\"mode\":\"apply\""));
        assert!(!apply_js.contains("__SATZ_ARGS__"));

        let restore_js = build_translate_apply_js("restore", None).expect("restore mode should build JS");
        assert!(restore_js.contains("origTitle"));
        assert!(restore_js.contains("\"mode\":\"restore\""));

        let reapply_js = build_translate_apply_js("reapply", None).expect("reapply mode should build JS");
        assert!(reapply_js.contains("\"mode\":\"reapply\""));

        // Invalid mode rejection & safe JSON escaping
        assert!(build_translate_apply_js("invalid'; alert(1); //", None).is_err());
        assert!(build_translate_apply_js("", None).is_err());
        let tricky_js = build_translate_apply_js(
            "apply",
            Some(&serde_json::json!({"b0": "</script><img src=x>", "bad\";window.x=1;//": "v"})),
        )
        .expect("arbitrary keys/values serialize inside single JSON object");
        assert!(!tricky_js.contains("</script>"));
        assert!(tricky_js.contains("\\u003c/script\\u003e"));
        assert!(tricky_js.contains("bad\\\";window.x=1;//"));

        // Expected HTTP origin check
        assert_eq!(
            validate_expected_http_origin("https://example.com/path").unwrap(),
            "https://example.com"
        );
        assert_eq!(
            validate_expected_http_origin("http://127.0.0.1:8080/a").unwrap(),
            "http://127.0.0.1:8080"
        );
        assert!(validate_expected_http_origin("").is_err());
        assert!(validate_expected_http_origin("javascript:alert(1)").is_err());
        assert!(validate_expected_http_origin("file:///tmp/x").is_err());
    }

    #[test]
    fn test_media_permission_decision_and_origin_rules() {
        assert_eq!(
            canonicalize_media_origin("https", "Meet.Example", 443).as_deref(),
            Some("https://meet.example")
        );
        assert_eq!(
            canonicalize_media_origin("https", "meet.example", 8443).as_deref(),
            Some("https://meet.example:8443")
        );
        assert!(canonicalize_media_origin("file", "", 0).is_none());
        assert!(canonicalize_media_origin("about", "blank", 0).is_none());

        assert_eq!(
            decide_media_permission(
                Some("https://meet.example"),
                Some("https://meet.example"),
                Some("https://meet.example"),
                true,
                "ask",
            ),
            MediaPermissionOutcome::Prompt
        );
        assert_eq!(
            decide_media_permission(
                Some("https://meet.example"),
                Some("https://meet.example"),
                Some("https://meet.example"),
                true,
                "allow",
            ),
            MediaPermissionOutcome::Grant
        );
        assert_eq!(
            decide_media_permission(
                Some("https://meet.example"),
                Some("https://meet.example"),
                Some("https://meet.example"),
                true,
                "block",
            ),
            MediaPermissionOutcome::Deny
        );
        assert_eq!(
            decide_media_permission(
                Some("https://meet.example"),
                Some("https://meet.example"),
                Some("https://meet.example"),
                false,
                "allow",
            ),
            MediaPermissionOutcome::Grant
        );
        assert_eq!(
            decide_media_permission(
                Some("https://meet.example"),
                Some("https://evil.other.example"),
                Some("https://evil.other.example"),
                false,
                "allow",
            ),
            MediaPermissionOutcome::Deny
        );
        assert_eq!(
            decide_media_permission(
                Some("https://meet.example"),
                Some("https://evil.other.example"),
                Some("https://evil.other.example"),
                false,
                "ask",
            ),
            MediaPermissionOutcome::Deny
        );

        let conn = rusqlite::Connection::open_in_memory().unwrap();
        crate::db::DbState::init_connection(&conn).unwrap();
        let db = crate::db::DbState {
            conn: std::sync::Mutex::new(conn),
            db_path: std::path::PathBuf::from(":memory:"),
        };
        assert_eq!(
            resolve_remembered_media_state(&db, "https://meet.example", MediaCaptureKind::CameraMicrophone),
            "ask"
        );
        db.set_site_permission("https://meet.example", "camera_microphone", "allow")
            .unwrap();
        assert_eq!(
            resolve_remembered_media_state(&db, "https://meet.example", MediaCaptureKind::Camera),
            "allow"
        );
        assert_eq!(
            resolve_remembered_media_state(&db, "https://meet.example", MediaCaptureKind::Microphone),
            "allow"
        );
        db.set_site_permission("https://meet.example", "microphone", "block")
            .unwrap();
        assert_eq!(
            resolve_remembered_media_state(&db, "https://meet.example", MediaCaptureKind::CameraMicrophone),
            "block"
        );
        assert!(MediaCaptureKind::CameraMicrophone.can_combine_with(MediaCaptureKind::Camera));
        assert!(!MediaCaptureKind::ClipboardRead.can_combine_with(MediaCaptureKind::Camera));
        assert_eq!(
            MediaCaptureKind::parse("clipboard_read"),
            Some(MediaCaptureKind::ClipboardRead)
        );
    }

    #[test]
    fn test_clipboard_read_permission_origin_frame_and_gesture_rules() {
        assert_eq!(
            decide_clipboard_read_permission(
                Some("https://docs.example"),
                Some("https://docs.example"),
                Some("https://docs.example"),
                false,
                "ask",
            ),
            MediaPermissionOutcome::Deny
        );
        assert_eq!(
            decide_clipboard_read_permission(
                Some("https://docs.example"),
                Some("https://docs.example"),
                Some("https://docs.example"),
                true,
                "ask",
            ),
            MediaPermissionOutcome::Prompt
        );
        assert_eq!(
            decide_clipboard_read_permission(
                Some("https://docs.example"),
                Some("https://docs.example"),
                Some("https://docs.example"),
                true,
                "allow",
            ),
            MediaPermissionOutcome::Grant
        );
        assert_eq!(
            decide_clipboard_read_permission(
                Some("https://docs.example"),
                Some("https://docs.example"),
                Some("https://docs.example"),
                false,
                "allow",
            ),
            MediaPermissionOutcome::Deny
        );
        assert_eq!(
            decide_clipboard_read_permission(
                Some("https://docs.example"),
                Some("https://docs.example"),
                Some("https://docs.example"),
                true,
                "block",
            ),
            MediaPermissionOutcome::Deny
        );
        // Cross-origin subframe is denied even with gesture + remembered top allow
        assert_eq!(
            decide_clipboard_read_permission(
                Some("https://docs.example"),
                Some("https://tracker.other.example"),
                Some("https://tracker.other.example"),
                true,
                "allow",
            ),
            MediaPermissionOutcome::Deny
        );
        assert_eq!(
            decide_clipboard_read_permission(
                Some("file:///tmp/x"),
                Some("file:///tmp/x"),
                Some("file:///tmp/x"),
                true,
                "allow",
            ),
            MediaPermissionOutcome::Deny
        );
    }

    #[test]
    fn test_is_native_popup_request_for_auth_and_popups() {
        // OAuth/popup detection preserves native window.opener vs regular new-tab links
        assert!(is_native_popup_request(
            &Url::parse("https://accounts.google.com/o/oauth2/v2/auth?client_id=abc").unwrap(),
            true,
            false,
            true
        ));
        assert!(is_native_popup_request(
            &Url::parse("https://accounts.google.com/gsi/select?client_id=abc").unwrap(),
            false,
            false,
            true
        ));
        assert!(is_native_popup_request(
            &Url::parse("about:blank").unwrap(),
            false,
            false,
            true
        ));
        assert!(is_native_popup_request(
            &Url::parse("https://watch-corridor.firebaseapp.com/__/auth/handler").unwrap(),
            false,
            false,
            true
        ));
        assert!(is_native_popup_request(
            &Url::parse("https://example.com/dialog").unwrap(),
            true,
            false,
            true
        ));
        assert!(!is_native_popup_request(
            &Url::parse("https://www.corridordigital.com/videos").unwrap(),
            false,
            false,
            true
        ));
        assert!(!is_native_popup_request(
            &Url::parse("https://github.com/feamando/satz-browser").unwrap(),
            false,
            false,
            true
        ));
        assert!(!is_native_popup_request(
            &Url::parse("https://accounts.google.com/o/oauth2/v2/auth?client_id=abc").unwrap(),
            true,
            true,
            true
        ));
        // Unsolicited requests without a user gesture are denied even with auth/size features
        assert!(!is_native_popup_request(
            &Url::parse("about:blank").unwrap(),
            true,
            false,
            false
        ));
        assert!(!is_native_popup_request(
            &Url::parse("https://accounts.google.com/o/oauth2/v2/auth?client_id=abc").unwrap(),
            true,
            false,
            false
        ));
    }

    #[test]
    fn test_popup_origin_title_satzbg_timestamp_and_frame_caps() {
        assert_eq!(
            format_popup_origin_title(
                &Url::parse("https://accounts.google.com/o/oauth2/auth?x=1").unwrap(),
                Some("https://app.example.org/login")
            ),
            "https://accounts.google.com"
        );
        assert_eq!(
            format_popup_origin_title(
                &Url::parse("about:blank").unwrap(),
                Some("https://app.example.org/login")
            ),
            "Popup (https://app.example.org)"
        );

        let now_ms = 1_700_000_000_000u64;
        assert_eq!(
            parse_satz_bg_message("__satz_user_gesture__:1700000000000", now_ms),
            Some(SatzBgCommand::UserGesture)
        );
        assert_eq!(
            parse_satz_bg_message("__satz_bg_open__:1699999999000", now_ms),
            Some(SatzBgCommand::BgOpenGesture)
        );
        assert_eq!(
            parse_satz_bg_message(
                "__satz_bg_fallback__:1700000000000:https://news.example/story",
                now_ms
            ),
            Some(SatzBgCommand::OpenFallback {
                url: "https://news.example/story".to_string(),
                background: true
            })
        );
        assert_eq!(parse_satz_bg_message("__satz_bg_open__", now_ms), None);
        assert_eq!(
            parse_satz_bg_message("__satz_bg_open__:1699999990000", now_ms),
            None
        );
        assert_eq!(
            parse_satz_bg_message(
                "__satz_bg_fallback__:https://news.example/no-ts",
                now_ms
            ),
            None
        );

        let bg_js = child_tab_bg_open_script();
        assert!(bg_js.contains("window.top !== window"));
        assert!(bg_js.contains("e.isTrusted"));

        let st = WebviewManagerState::default();
        assert!(!st.has_recent_user_gesture("tab-p"));
        st.record_user_gesture("tab-p");
        assert!(st.has_recent_user_gesture("tab-p"));
        assert!(st.consume_recent_user_gesture("tab-p"));
        assert!(!st.consume_recent_user_gesture("tab-p"));

        assert!(can_insert_tab_scoped_entry(63, 63, false, MAX_TAB_FRAMES, MAX_GLOBAL_LIVE_FRAMES));
        assert!(!can_insert_tab_scoped_entry(64, 64, false, MAX_TAB_FRAMES, MAX_GLOBAL_LIVE_FRAMES));
        assert!(can_insert_tab_scoped_entry(64, 64, true, MAX_TAB_FRAMES, MAX_GLOBAL_LIVE_FRAMES));
        #[cfg(target_os = "macos")]
        {
            for i in 0..70 {
                assert!(st.update_macos_audio_frame("tab-cap", &format!("f-{}", i), true));
            }
            let cnt = st.audible_frames.lock().unwrap().get("tab-cap").map(|s| s.len()).unwrap_or(0);
            assert_eq!(cnt, MAX_TAB_FRAMES);
        }
    }

    #[test]
    fn test_fullscreen_bounds_and_state_transitions() {
        assert_eq!(
            compute_fullscreen_webview_bounds(1920, 1080, 1.0),
            (0.0, 0.0, 1920.0, 1080.0)
        );
        assert_eq!(
            compute_fullscreen_webview_bounds(1920, 1080, 1.25),
            (0.0, 0.0, 1536.0, 864.0)
        );
        assert_eq!(
            compute_fullscreen_webview_bounds(3840, 2160, 2.0),
            (0.0, 0.0, 1920.0, 1080.0)
        );
        assert_eq!(
            compute_fullscreen_webview_bounds(1280, 800, 0.0),
            (0.0, 0.0, 1280.0, 800.0)
        );
        assert_eq!(
            compute_fullscreen_webview_bounds(1280, 800, f64::NAN),
            (0.0, 0.0, 1280.0, 800.0)
        );

        let st = WebviewManagerState::default();
        assert_eq!(st.active_fullscreen_tab(), None);
        assert_eq!(st.end_tab_fullscreen("tab-a"), None);

        st.begin_tab_fullscreen("tab-a", false);
        assert_eq!(
            st.active_fullscreen_tab(),
            Some(("tab-a".to_string(), false))
        );
        // Re-entering (e.g. after set_fullscreen(true)) must preserve original false prior state
        st.begin_tab_fullscreen("tab-a", true);
        assert_eq!(
            st.active_fullscreen_tab(),
            Some(("tab-a".to_string(), false))
        );
        // Ending another tab does not clear tab-a
        assert_eq!(st.end_tab_fullscreen("tab-b"), None);
        assert_eq!(
            st.active_fullscreen_tab(),
            Some(("tab-a".to_string(), false))
        );
        assert_eq!(st.end_tab_fullscreen("tab-a"), Some(false));
        assert_eq!(st.active_fullscreen_tab(), None);

        // Pre-existing OS fullscreen must stay true on exit
        st.begin_tab_fullscreen("tab-c", true);
        assert_eq!(st.end_tab_fullscreen("tab-c"), Some(true));
        assert_eq!(st.active_fullscreen_tab(), None);

        assert!(should_focus_main_for_shortcut("focus_address"));
        assert!(should_focus_main_for_shortcut("filter_conversations"));
        assert!(should_focus_main_for_shortcut("new_conversation"));
        assert!(should_focus_main_for_shortcut("new_tab"));
        assert!(should_focus_main_for_shortcut("tab_chat"));
        assert!(!should_focus_main_for_shortcut("tab_2"));
        assert!(!should_focus_main_for_shortcut("close_tab"));
        assert!(should_focus_main_for_shortcut("find_in_page"));
        assert!(!should_focus_main_for_shortcut("find_next"));
    }

    #[test]
    fn test_find_script_passes_query_as_json_literal() {
        let js = build_find_in_page_js("search", "\"); alert(1); (\"", false);
        assert!(js.contains(r#"("search", "\"); alert(1); (\"", false)"#), "query must be an escaped string literal");
        assert!(!js.contains("__SATZ_FIND_"));
        let js2 = build_find_in_page_js("evil()", "x", true);
        assert!(js2.contains(r#"("search", "x", true)"#), "unknown ops collapse to search");
        let long = "a".repeat(1000);
        assert!(build_find_in_page_js("next", &long, false).len() < FIND_IN_PAGE_JS.len() + 400);
    }

    #[test]
    fn test_webview2_find_shortcuts_map() {
        assert_eq!(webview2_shortcut_for(0x46, true, false, false), Some("find_in_page"));
        assert_eq!(webview2_shortcut_for(0x47, true, false, false), Some("find_next"));
        assert_eq!(webview2_shortcut_for(0x47, true, true, false), Some("find_previous"));
        assert_eq!(webview2_shortcut_for(0x72, false, false, false), Some("find_next"));
        assert_eq!(webview2_shortcut_for(0x72, false, true, false), Some("find_previous"));
        assert_eq!(webview2_shortcut_for(0x46, false, false, false), None); // plain "f" typed into a page
        assert_eq!(webview2_shortcut_for(0x46, true, false, true), None); // AltGr combos stay with the page
        assert_eq!(webview2_shortcut_for(0x42, true, false, false), None); // Ctrl+B stays with editor/page
        assert_eq!(webview2_shortcut_for(0x42, true, true, false), Some("toggle_brain")); // Ctrl+Shift+B opens Brain
        assert_eq!(webview2_shortcut_for(0x43, true, false, false), None); // Ctrl+C stays native
        assert_eq!(webview2_shortcut_for(0x56, true, false, false), None); // Ctrl+V stays native
        assert_eq!(webview2_shortcut_for(0x55, true, false, false), None); // Ctrl+U stays with editor/page
        assert_eq!(webview2_shortcut_for(0x50, true, false, false), None); // Ctrl+P stays native/with page
        assert_eq!(webview2_shortcut_for(0x4C, true, false, false), Some("focus_address"));
    }

    #[test]
    fn test_audible_tab_state_tracks_multiple_tabs_per_conversation() {
        let st = WebviewManagerState::default();
        assert_eq!(
            st.audio_snapshot(),
            AudioStateChangedPayload {
                audible_tab_ids: vec![],
                audible_conversation_ids: vec![],
            }
        );

        // Missing/empty conversation id does not register
        assert_eq!(st.update_audible_tab("tab-1", None, true), None);

        // Start audio in tab-1 (conv-a)
        let s1 = st.update_audible_tab("tab-1", Some("conv-a"), true).unwrap();
        assert_eq!(s1.audible_tab_ids, vec!["tab-1"]);
        assert_eq!(s1.audible_conversation_ids, vec!["conv-a"]);

        // Duplicate event emits None
        assert_eq!(st.update_audible_tab("tab-1", Some("conv-a"), true), None);

        // Second tab in same conversation stays deduped at conversation level
        let s2 = st.update_audible_tab("tab-2", Some("conv-a"), true).unwrap();
        assert_eq!(s2.audible_tab_ids, vec!["tab-1", "tab-2"]);
        assert_eq!(s2.audible_conversation_ids, vec!["conv-a"]);

        // Tab in second conversation
        let s3 = st.update_audible_tab("tab-3", Some("conv-b"), true).unwrap();
        assert_eq!(s3.audible_tab_ids, vec!["tab-1", "tab-2", "tab-3"]);
        assert_eq!(s3.audible_conversation_ids, vec!["conv-a", "conv-b"]);

        // Stopping one tab in conv-a keeps conv-a audible via tab-2
        let s4 = st.update_audible_tab("tab-1", None, false).unwrap();
        assert_eq!(s4.audible_tab_ids, vec!["tab-2", "tab-3"]);
        assert_eq!(s4.audible_conversation_ids, vec!["conv-a", "conv-b"]);

        // Stopping tab-2 clears conv-a
        let s5 = st.update_audible_tab("tab-2", None, false).unwrap();
        assert_eq!(s5.audible_tab_ids, vec!["tab-3"]);
        assert_eq!(s5.audible_conversation_ids, vec!["conv-b"]);
    }

    #[test]
    fn test_search_capture_target_check_allowlist_and_session_rule() {
        assert!(search_capture_target_check("https://html.duckduckgo.com/html/?q=satz", false).is_ok());
        assert!(search_capture_target_check("https://www.google.com/search?q=satz", false).is_ok());
        assert!(search_capture_target_check("https://kagi.com/search?q=satz", true).is_ok());
        // D3: the real session is Kagi only.
        assert!(search_capture_target_check("https://www.google.com/search?q=satz", true).is_err());
        assert!(search_capture_target_check("https://www.bing.com/search?q=satz", true).is_err());
        // https only, allowlisted hosts only, no credentials or ports.
        assert!(search_capture_target_check("http://www.bing.com/search?q=satz", false).is_err());
        assert!(search_capture_target_check("https://example.org/search?q=satz", false).is_err());
        assert!(search_capture_target_check("https://www.google.com.evil.test/search", false).is_err());
        assert!(search_capture_target_check("https://user:pw@www.google.com/search", false).is_err());
        assert!(search_capture_target_check("https://www.google.com:8443/search", false).is_err());
        assert!(search_capture_target_check("file:///etc/passwd", false).is_err());
    }

    #[test]
    fn test_search_capture_timeout_clamp_and_poll_classification() {
        assert_eq!(clamp_search_capture_timeout(None), 8_000);
        assert_eq!(clamp_search_capture_timeout(Some(60_000)), 8_000);
        assert_eq!(clamp_search_capture_timeout(Some(10)), 2_000);
        assert_eq!(clamp_search_capture_timeout(Some(5_000)), 5_000);
        // Results or walls stop polling at once.
        assert_eq!(classify_search_capture_poll("ok", false, 0, 300, 8_000), Some("ok"));
        assert_eq!(classify_search_capture_poll("challenge", true, 0, 300, 8_000), Some("challenge"));
        assert_eq!(classify_search_capture_poll("consent", false, 0, 300, 8_000), Some("consent"));
        assert_eq!(classify_search_capture_poll("login", false, 0, 300, 8_000), Some("login"));
        // Loaded with nothing to read: wait for the settle window, then report empty.
        assert_eq!(classify_search_capture_poll("pending", true, 200, 900, 8_000), None);
        assert_eq!(classify_search_capture_poll("pending", true, SEARCH_CAPTURE_SETTLE_MS, 2_400, 8_000), Some("empty"));
        // Still loading at the hard deadline.
        assert_eq!(classify_search_capture_poll("pending", false, 0, 7_999, 8_000), None);
        assert_eq!(classify_search_capture_poll("pending", false, 0, 8_000, 8_000), Some("timeout"));
        assert_eq!(classify_search_capture_poll("weird", false, 0, 9_000, 8_000), Some("timeout"));
    }

    #[test]
    fn test_search_capture_script_is_read_only_and_rules_are_json_only() {
        let rules = serde_json::json!({
            "result": "div.result",
            "title": "a.result__a\"); alert(1); //",
            "walls": {"challenge": {"selectors": ["form#challenge-form"], "url": ["/sorry/"], "text": []}},
        });
        let js = build_search_capture_js(&rules, false);
        assert!(!js.contains("__SATZ_SEARCH_RULES__"));
        assert!(!js.contains("__SATZ_SEARCH_INCLUDE_HTML__"));
        assert!(js.contains("})({\""), "rules must be substituted as a JSON object literal");
        assert!(js.contains("\\\"); alert(1); //"), "quotes inside selector data stay escaped");
        assert!(js.trim_end().ends_with(", false);"));
        assert!(build_search_capture_js(&rules, true).trim_end().ends_with(", true);"));
        // Non-object rules collapse to an empty object.
        let js_bad = build_search_capture_js(&serde_json::json!("alert(1)"), false);
        assert!(js_bad.contains("})({}, false);"));
        // G3/G4: the capture engine never interacts with the page.
        for forbidden in [".click(", ".submit(", "dispatchEvent", ".focus(", "location.assign", "location.href =", ".value =", "innerHTML =", "window.open", "fetch(", "XMLHttpRequest"] {
            assert!(!js.contains(forbidden), "search capture script must not contain {}", forbidden);
        }
        let sep = build_search_capture_js(&serde_json::json!({"title": "a\u{2028}b"}), false);
        assert!(!sep.contains('\u{2028}'));
    }

    #[test]
    fn test_shop_capture_script_is_read_only_and_escapes_origin() {
        let js = build_shop_capture_js("https://example.org\"); alert(1); //");
        assert!(!js.contains("__SATZ_SHOP_ORIGIN__"));
        assert!(js.contains(r#"("https://example.org\"); alert(1); //");"#));
        assert!(js.contains("v0.27-m5.1"));
        assert!(js.contains("window.top !== window.self"));
        assert!(!js.contains(".click("), "shop capture script must be strictly read-only");
        assert!(!js.contains(".submit("), "shop capture script must never submit forms");
    }

    #[test]
    fn test_closing_tabs_and_load_skip_guard() {
        let st = WebviewManagerState::default();
        assert!(!st.is_tab_closing("tab-1"));
        st.mark_tab_closing("tab-1");
        assert!(st.is_tab_closing("tab-1"));
        assert!(should_skip_webview_load_event("https://example.com/watch", true));
        assert!(should_skip_webview_load_event("about:blank", false));
        assert!(should_skip_webview_load_event("about:blank", true));
        assert!(!should_skip_webview_load_event("https://example.com/watch", false));
        st.clear_tab_closing("tab-1");
        assert!(!st.is_tab_closing("tab-1"));
    }

    #[test]
    fn test_tab_media_teardown_script_covers_media_and_streams() {
        assert!(TAB_MEDIA_TEARDOWN_JS.contains("__satzStopMedia"));
        assert!(TAB_MEDIA_TEARDOWN_JS.contains("audio, video"));
        assert!(TAB_MEDIA_TEARDOWN_JS.contains("srcObject"));
        assert!(TAB_MEDIA_TEARDOWN_JS.contains("getTracks"));
        assert!(TAB_MEDIA_TEARDOWN_JS.contains("exitPictureInPicture"));
        let bg = child_tab_bg_open_script();
        #[cfg(target_os = "macos")]
        {
            let audio_js = child_tab_audio_monitor_script();
            assert!(audio_js.contains("__satzStopMedia"));
            assert!(!audio_js.contains("satzBg"));
        }
        let _ = bg;
    }

    #[test]
    fn test_clip_active_tab_guards_and_read_only_script() {
        let st = WebviewManagerState::default();
        assert!(ensure_tab_is_active_for_clip(&st, "tab-1", false).is_err());
        assert!(ensure_tab_is_active_for_clip(&st, "tab-1", true).is_err());
        st.visible_tabs.lock().unwrap().insert("tab-1".to_string());
        assert!(ensure_tab_is_active_for_clip(&st, "tab-1", true).is_ok());
        assert!(ensure_tab_is_active_for_clip(&st, "tab-bg", true).is_err());

        let js = build_clip_active_tab_js();
        assert!(js.contains("challenges.cloudflare.com"));
        assert!(js.contains("verify you are human"));
        assert!(js.contains("getSelection"));
        assert!(js.contains("article, main"));
        assert!(!js.contains(".click("), "active tab clip script must stay strictly read-only");
        assert!(!js.contains(".submit("), "active tab clip script must never submit forms");
    }

    #[test]
    fn test_tab_action_js_supports_submit_and_contenteditable_and_control_validation() {
        let js_fill_submit = build_tab_action_js(&TabActionPayload {
            expected_origin: "https://www.youtube.com".to_string(),
            eid: "e2".to_string(),
            action_kind: "fill_submit".to_string(),
            value: "SKAI".to_string(),
            element_label: "Search".to_string(),
            selector_hint: Some(serde_json::json!({"submit": true})),
        });
        assert!(js_fill_submit.contains("fill_submit"));
        assert!(js_fill_submit.contains("isContentEditable"));
        assert!(js_fill_submit.contains("_triggerSubmit"));
        assert!(js_fill_submit.contains("blocked_sensitive"));

        let js_enter = build_tab_action_js(&TabActionPayload {
            expected_origin: "".to_string(),
            eid: "e2".to_string(),
            action_kind: "press_enter".to_string(),
            value: "".to_string(),
            element_label: "Search".to_string(),
            selector_hint: None,
        });
        assert!(js_enter.contains("press_enter"));

        assert!(is_valid_tab_control_action("back"));
        assert!(is_valid_tab_control_action("forward"));
        assert!(is_valid_tab_control_action("reload"));
        assert!(!is_valid_tab_control_action("navigate"));
        assert!(!is_valid_tab_control_action("eval"));
    }

    #[test]
    fn test_credential_capture_js_origin_helper_and_rate_limiter() {
        let js = child_tab_credential_capture_js();
        assert!(js.contains("one-time-code"));
        assert!(js.contains("cc-number"));
        assert!(js.contains("username_hint"));
        assert!(js.contains("login_capture"));
        #[cfg(target_os = "macos")]
        assert!(js.contains("satzCred"));
        #[cfg(not(target_os = "macos"))]
        assert!(js.contains("satz-cred|"));

        assert_eq!(
            canonical_origin_from_parts("https", "GitHub.com", Some(443)).as_deref(),
            Some("https://github.com")
        );
        assert_eq!(
            canonical_origin_from_parts("http", "127.0.0.1", Some(8080)).as_deref(),
            Some("http://127.0.0.1:8080")
        );
        assert!(canonical_origin_from_parts("file", "localhost", None).is_none());
        assert!(canonical_origin_from_parts("javascript", "evil.com", None).is_none());
        assert_eq!(
            normalize_http_origin("https://App.Example.com/login?next=/"),
            Some("https://app.example.com".to_string())
        );

        let st = WebviewManagerState::default();
        for _ in 0..5 {
            assert!(st.allow_cred_capture_event("tab-rate"));
        }
        assert!(!st.allow_cred_capture_event("tab-rate"), "6th event within 10s must be rate limited");
        assert!(st.allow_cred_capture_event("tab-other"));

        st.record_username_hint("tab-u", "accounts.example.com", "alice@example.com");
        assert_eq!(
            st.take_username_hint("tab-u", "accounts.example.com").as_deref(),
            Some("alice@example.com")
        );
        assert!(st.take_username_hint("tab-u", "accounts.example.com").is_none());
    }

    #[test]
    fn test_credential_fill_js_and_dom_capture_no_leak() {
        let fill_js = build_credential_fill_js(
            "https://github.com",
            "alice@example.com",
            "Secret\"Pass\\123",
            false,
        );
        assert!(fill_js.contains("window.location.origin !== expectedOrigin"));
        assert!(fill_js.contains("window.top !== window.self"));
        assert!(fill_js.contains("HTMLInputElement.prototype"));
        assert!(fill_js.contains("activeElement"));
        assert!(!fill_js.contains("setAttribute"), "fill must never write value attribute into DOM");
        assert!(!fill_js.contains(".submit("), "fill must never auto-submit");
        assert!(!fill_js.contains(".click("), "fill must never auto-click submit");

        let gen_js = build_credential_fill_js("https://github.com", "", "GenPw!999", true);
        assert!(gen_js.contains("new-password"));
        assert!(gen_js.contains("isGen = true"));

        // DOM capture affordances must exclude password / sensitive fields
        assert!(COLLECT_AFFORDANCES_BODY.contains("SENSITIVE_RE"));
        assert!(COLLECT_AFFORDANCES_BODY.contains("isSensitive"));
        assert!(COLLECT_AFFORDANCES_BODY.contains("current-password"));
        assert!(dom_capture_js().contains("if (!isVisible(el) || isSensitive(el)) continue;"));
    }

    #[test]
    fn test_notification_shim_js_template_and_security_guards() {
        let js = child_tab_notification_shim_js();
        assert!(js.contains("window.webkit.messageHandlers.satzNotify"));
        assert!(js.contains("ServiceWorkerRegistration"));
        assert!(js.contains("showNotification"));
        assert!(js.contains("requestPermission"));
        assert!(js.contains("navigator.permissions.query"));
        assert!(js.contains("isTrusted"));
        assert!(js.contains("__satzNotifyRecv"));
        assert!(!js.contains("fetch("));
        assert!(!js.contains("localStorage"));
        assert!(!js.contains("__TAURI__"));
    }

    #[test]
    fn test_validate_bridge_public_http_url_and_ip_checks() {
        for bad in [
            "http://127.0.0.1:8020/health",
            "http://localhost/admin",
            "http://169.254.169.254/latest/meta-data/",
            "http://10.0.0.5/secret",
            "http://172.16.0.1/",
            "http://192.168.1.10/",
            "http://100.64.1.2/",
            "http://[::1]:8080/",
            "http://[fc00::1]/",
            "http://[fe80::1]/",
            "http://[::ffff:127.0.0.1]/",
            "http://2130706433/",
            "http://0x7f000001/",
            "http://127.0.0.1.nip.io/",
            "http://metadata.google.internal/",
            "http://router.lan/",
            "https://user:pass@example.com/path",
            "file:///etc/passwd",
            "satzmail://message/1",
        ] {
            assert!(
                validate_bridge_public_http_url_with_ips(bad, false).is_err(),
                "expected blocked URL: {}",
                bad
            );
            assert!(
                validate_bridge_public_http_url(bad).is_err(),
                "expected blocked resolved URL: {}",
                bad
            );
        }

        assert!(validate_bridge_public_http_url_with_ips("https://93.184.216.34/page", false).is_ok());
        assert!(validate_bridge_public_http_url("https://93.184.216.34/page").is_ok());
    }

    #[test]
    fn test_ephemeral_reader_mode_defaults_and_non_persistent_flag() {
        let req_ephemeral: serde_json::Value =
            serde_json::json!({"conversation_id": "c1", "url": "https://93.184.216.34/", "ephemeral": true, "reuse_tab": true});
        let eph = req_ephemeral
            .get("ephemeral")
            .and_then(|v| v.as_bool())
            .unwrap_or(false);
        let reuse = !eph
            && req_ephemeral
                .get("reuse_tab")
                .and_then(|v| v.as_bool())
                .unwrap_or(true);
        assert!(eph);
        assert!(!reuse);
    }

    #[test]
    fn test_ctrl_alt_l_accelerator_and_audible_fullscreen_visibility() {
        assert_eq!(webview2_shortcut_for(0x4C, true, false, true), Some("lock_satz"));
        assert_eq!(webview2_shortcut_for(0x4E, true, false, true), Some("new_note"));
        assert_eq!(webview2_shortcut_for(0x4E, false, false, true), None); // plain Alt+N stays with the page
        assert_eq!(webview2_shortcut_for(0x4E, true, false, false), Some("new_conversation"));
        assert!(should_focus_main_for_shortcut("new_note"));
        assert_eq!(webview2_shortcut_for(0x4C, true, true, true), None);
        assert_eq!(webview2_shortcut_for(0x4C, false, false, true), None);
        assert_eq!(webview2_shortcut_for(0x4D, true, false, true), None);
        assert!(should_focus_main_for_shortcut("lock_satz"));

        let st = WebviewManagerState::default();
        assert!(!st.has_visible_audible_tab());
        assert!(!st.has_visible_fullscreen_tab());

        st.update_audible_tab("tab-aud", Some("conv-1"), true);
        assert!(!st.has_visible_audible_tab()); // not visible yet
        st.visible_tabs.lock().unwrap().insert("tab-aud".to_string());
        assert!(st.has_visible_audible_tab());

        st.begin_tab_fullscreen("tab-fs", false);
        assert!(!st.has_visible_fullscreen_tab());
        st.visible_tabs.lock().unwrap().insert("tab-fs".to_string());
        assert!(st.has_visible_fullscreen_tab());
    }

    #[test]
    fn test_v040_dwell_tracker_threshold_focus_and_switch() {
        let mut dt = DwellTrackerState::default();
        assert!(dt.step(Some("t1"), Some("https://example.org/a"), true, 5.0).is_none());
        assert!(dt.step(Some("t1"), Some("https://example.org/a"), true, 5.0).is_none());
        assert!(dt.step(Some("t1"), Some("https://example.org/a"), true, 5.0).is_none());
        // Total 15.0s accumulated on 4th 5s step after target initialization
        let first = dt.step(Some("t1"), Some("https://example.org/a"), true, 5.0);
        let f1 = first.expect("expected dwell flush at 15s threshold");
        assert_eq!(f1.tab_id, "t1");
        assert!((f1.dwell_seconds - 15.0).abs() < 0.01);

        // Further 10s without focus does not accumulate or re-emit
        assert!(dt.step(Some("t1"), Some("https://example.org/a"), false, 10.0).is_none());
        // Re-focus 10s, then switch tab before periodic 30s -> flushes remaining 10s
        assert!(dt.step(Some("t1"), Some("https://example.org/a"), true, 10.0).is_none());
        let sw = dt
            .step(Some("t2"), Some("https://example.com/b"), true, 0.0)
            .expect("expected unposted delta flush on tab switch");
        assert_eq!(sw.tab_id, "t1");
        assert!((sw.dwell_seconds - 10.0).abs() < 0.01);
        assert_eq!(dt.active_tab_id.as_deref(), Some("t2"));
    }
}
