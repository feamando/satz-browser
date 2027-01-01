pub mod audio_capture;
pub mod db;
pub mod device_auth;
pub mod history;
pub mod lock_monitor;
pub mod notifications;
pub mod webview_manager;

use audio_capture::{AudioCapabilities, AudioCaptureStartResult, AudioCaptureState};
use db::{
    BookmarkItem, BrowserTab, ChatMessage, Conversation, ConversationDetail, DbState,
    NotificationListResponse, NotificationRow, NotificationSettings, SitePermissionRow,
};
use notifications::{
    IngestOutcome, NotificationActivateResult, NotificationHub, NotificationIngestInput,
    NotificationTelemetrySnapshot, TauriNotificationActivator, TauriNotificationSink,
};
use serde::{Deserialize, Serialize};
use std::io::{BufRead, BufReader, Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};

static SIDE_SHUTTING_DOWN: AtomicBool = AtomicBool::new(false);
/// App bundle version (`app.package_info().version`), set once in `setup` and piped to the
/// sidecar as `SATZ_APP_VERSION` so telemetry, Settings chat and `/health` report it (v0.46 E1).
static SIDECAR_APP_VERSION: std::sync::OnceLock<String> = std::sync::OnceLock::new();

/// Version the sidecar should report: the package info version when known, else the crate version.
fn sidecar_app_version_from(package_version: Option<&str>) -> String {
    match package_version.map(str::trim) {
        Some(v) if !v.is_empty() => v.to_string(),
        _ => env!("CARGO_PKG_VERSION").to_string(),
    }
}
#[cfg(target_os = "macos")]
use tauri::menu::{MenuBuilder, MenuItemBuilder, SubmenuBuilder};
use tauri::{AppHandle, Emitter, Manager, RunEvent, State};
use webview_manager::{
    apply_tab_translation_segments_impl, autofill_tab_credentials_impl,
    capture_open_tabs_for_conversation, clip_active_tab_article_impl, close_tab_webview,
    control_tab_webview_impl, extract_tab_translation_dom_impl, focus_webview_impl,
    get_audio_state_snapshot, navigate_and_capture_tab_impl, navigate_tab_webview_impl,
    resync_fullscreen_webview_bounds, run_tab_action_impl, run_tab_unsubscribe_actor_impl,
    start_dwell_tracker_loop, start_webview_bridge, sync_tab_webviews_impl,
    AudioStateChangedPayload, TabActionPayload, TabBoundsSpec, WebviewManagerState,
};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SatzSettings {
    pub sgs_root: String,
    pub python: String,
    pub gemma_path: String,
    pub port: u16,
    pub max_live_tabs: usize,
    #[serde(default)]
    pub preload_gemma: bool,
    #[serde(default = "default_bookmark_interval_minutes")]
    pub bookmark_interval_minutes: u64,
    #[serde(default)]
    pub repo_root: Option<String>,
}

fn default_bookmark_interval_minutes() -> u64 {
    30
}

impl Default for SatzSettings {
    fn default() -> Self {
        #[cfg(windows)]
        let (default_sgs, default_py) = (
            "..\\sgs".to_string(),
            "..\\sgs\\.venv\\Scripts\\python.exe".to_string(),
        );
        #[cfg(not(windows))]
        let (default_sgs, default_py) = (
            "../sgs".to_string(),
            "../sgs/.venv/bin/python".to_string(),
        );
        Self {
            sgs_root: default_sgs,
            python: default_py,
            gemma_path: "models/gemma-4-e4b-it".to_string(),
            port: 0,
            max_live_tabs: 8,
            preload_gemma: false,
            bookmark_interval_minutes: 30,
            repo_root: None,
        }
    }
}

#[derive(Debug, Clone)]
pub struct SidecarEndpoint {
    pub port: u16,
    pub base_url: String,
    pub verified: bool,
    pub child_pid: u32,
}

impl Default for SidecarEndpoint {
    fn default() -> Self {
        Self {
            port: 0,
            base_url: String::new(),
            verified: false,
            child_pid: 0,
        }
    }
}

pub struct SidecarState {
    pub child: Mutex<Option<Child>>,
    pub settings: SatzSettings,
    pub token: String,
    pub native_token: String,
    pub health_hmac_key: String,
    pub endpoint: Arc<Mutex<SidecarEndpoint>>,
    pub bridge_url: Option<String>,
    pub bridge_token: String,
    pub resource_dir: Option<PathBuf>,
    pub app_data_dir: PathBuf,
}

impl SidecarState {
    pub fn verified_port_and_base(&self) -> Option<(u16, String)> {
        let ep = self.endpoint.lock().ok()?;
        if ep.verified && ep.port > 0 && !ep.base_url.is_empty() {
            Some((ep.port, ep.base_url.clone()))
        } else {
            None
        }
    }
}

fn remove_sidecar_pidfile(app_data_dir: &Path) {
    let _ = std::fs::remove_file(app_data_dir.join("sidecar.pid"));
}

fn stop_sidecar_child(sidecar: &SidecarState) {
    SIDE_SHUTTING_DOWN.store(true, Ordering::SeqCst);
    if let Ok(mut ep) = sidecar.endpoint.lock() {
        *ep = SidecarEndpoint::default();
    }
    if let Ok(mut guard) = sidecar.child.lock() {
        if let Some(mut child) = guard.take() {
            #[cfg(windows)]
            {
                use std::os::windows::process::CommandExt;
                const CREATE_NO_WINDOW: u32 = 0x08000000;
                let _ = Command::new("taskkill")
                    .args(["/F", "/T", "/PID", &child.id().to_string()])
                    .creation_flags(CREATE_NO_WINDOW)
                    .output();
            }
            let _ = child.kill();
            let _ = child.wait();
        }
    }
    remove_sidecar_pidfile(&sidecar.app_data_dir);
}

#[tauri::command]
fn prepare_for_update(
    audio: State<'_, AudioCaptureState>,
    sidecar: State<'_, SidecarState>,
) -> Result<(), String> {
    let _ = audio.stop_capture();
    stop_sidecar_child(&sidecar);
    Ok(())
}

#[tauri::command]
fn notifications_list(
    db: State<'_, DbState>,
    hub: State<'_, NotificationHub>,
    cursor: Option<String>,
    limit: Option<usize>,
    filter: Option<String>,
) -> Result<NotificationListResponse, String> {
    hub.list(&db, cursor.as_deref(), limit, filter.as_deref())
}

#[tauri::command]
fn notifications_unread_count(
    db: State<'_, DbState>,
    hub: State<'_, NotificationHub>,
) -> Result<i64, String> {
    hub.unread_count(&db)
}

#[tauri::command]
fn notifications_mark_read(
    app: AppHandle,
    db: State<'_, DbState>,
    hub: State<'_, NotificationHub>,
    ids: Option<Vec<String>>,
    all: Option<bool>,
) -> Result<i64, String> {
    let sink = TauriNotificationSink { app };
    hub.mark_read_with_sink(&db, ids.as_deref(), all.unwrap_or(false), &sink)
}

#[tauri::command]
fn notifications_dismiss(
    app: AppHandle,
    db: State<'_, DbState>,
    hub: State<'_, NotificationHub>,
    id: String,
) -> Result<i64, String> {
    let sink = TauriNotificationSink { app: app.clone() };
    let activator = TauriNotificationActivator { app };
    hub.dismiss_with_adapters(&db, &id, &sink, &activator)
}

#[tauri::command]
fn notifications_remove(
    app: AppHandle,
    db: State<'_, DbState>,
    hub: State<'_, NotificationHub>,
    id: String,
) -> Result<i64, String> {
    let sink = TauriNotificationSink { app };
    hub.remove_with_sink(&db, &id, &sink)
}

#[tauri::command]
fn notifications_restore(
    app: AppHandle,
    db: State<'_, DbState>,
    hub: State<'_, NotificationHub>,
    id: String,
) -> Result<(Option<NotificationRow>, i64), String> {
    let sink = TauriNotificationSink { app };
    hub.restore_with_sink(&db, &id, &sink)
}

#[tauri::command]
fn notifications_clear_all(
    app: AppHandle,
    db: State<'_, DbState>,
    hub: State<'_, NotificationHub>,
) -> Result<i64, String> {
    let sink = TauriNotificationSink { app };
    hub.clear_all_with_sink(&db, &sink)
}

#[tauri::command]
fn notifications_activate(
    app: AppHandle,
    db: State<'_, DbState>,
    hub: State<'_, NotificationHub>,
    id: String,
) -> Result<NotificationActivateResult, String> {
    let sink = TauriNotificationSink { app: app.clone() };
    let activator = TauriNotificationActivator { app };
    hub.activate_with_adapters(&db, &id, &sink, &activator)
}

#[tauri::command]
fn notifications_set_active_profile(
    app: AppHandle,
    db: State<'_, DbState>,
    hub: State<'_, NotificationHub>,
    mon: State<'_, lock_monitor::LockMonitor>,
    profile_id: Option<String>,
) -> Result<i64, String> {
    let clean_pid = profile_id
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(|s| s.to_string());
    if clean_pid.is_some() {
        mon.set_locked(&app, false);
    }
    hub.set_active_profile(clean_pid);
    let unread = hub.unread_count(&db)?;
    let settings = db.get_notification_settings().map_err(|e| e.to_string())?;
    let sink = TauriNotificationSink { app };
    notifications::NotificationEventSink::update_app_badge(&sink, unread, &settings);
    Ok(unread)
}

#[tauri::command]
fn lock_app(
    app: AppHandle,
    mon: State<'_, lock_monitor::LockMonitor>,
    reason: Option<String>,
) -> bool {
    mon.trigger_lock(&app, reason.as_deref());
    true
}

#[tauri::command]
fn lock_monitor_config_get(mon: State<'_, lock_monitor::LockMonitor>) -> lock_monitor::LockConfig {
    mon.config()
}

#[tauri::command]
fn lock_monitor_config_set(
    mon: State<'_, lock_monitor::LockMonitor>,
    config: lock_monitor::LockConfig,
) -> lock_monitor::LockConfig {
    mon.set_config(config)
}

#[tauri::command]
fn lock_monitor_set_recording(mon: State<'_, lock_monitor::LockMonitor>, active: bool) {
    mon.set_recording(active);
}

#[tauri::command]
fn lock_monitor_set_locked(
    app: AppHandle,
    mon: State<'_, lock_monitor::LockMonitor>,
    locked: bool,
) {
    mon.set_locked(&app, locked);
}

#[tauri::command]
fn lock_monitor_stay_unlocked(app: AppHandle, mon: State<'_, lock_monitor::LockMonitor>) {
    mon.stay_unlocked(&app);
}

#[tauri::command]
fn lock_monitor_ack_flush(mon: State<'_, lock_monitor::LockMonitor>, token: String) -> bool {
    mon.ack_flush(token.trim())
}

#[tauri::command]
fn lock_monitor_power_idle_state(
    mon: State<'_, lock_monitor::LockMonitor>,
) -> lock_monitor::PowerIdleSnapshot {
    lock_monitor::get_power_idle_snapshot(&mon)
}

#[tauri::command]
fn notifications_purge_profile(
    app: AppHandle,
    db: State<'_, DbState>,
    hub: State<'_, NotificationHub>,
    profile_id: String,
) -> Result<usize, String> {
    let purged = db
        .purge_notifications_for_profile(&profile_id)
        .map_err(|e| e.to_string())?;
    let unread = hub.unread_count(&db)?;
    let settings = db.get_notification_settings().map_err(|e| e.to_string())?;
    let sink = TauriNotificationSink { app };
    notifications::NotificationEventSink::update_app_badge(&sink, unread, &settings);
    Ok(purged)
}

#[tauri::command]
fn notifications_ingest_internal(
    app: AppHandle,
    db: State<'_, DbState>,
    hub: State<'_, NotificationHub>,
    kind: String,
    payload: serde_json::Value,
) -> Result<IngestOutcome, String> {
    if !hub.is_feature_enabled() {
        return Ok(IngestOutcome::Dropped {
            reason: "feature_disabled".to_string(),
        });
    }
    let k = kind.trim().to_ascii_lowercase();
    let source_kind = if k == "mail" { "mail" } else { "system" };
    let obj = payload.as_object();
    let get_str = |key: &str| -> String {
        obj.and_then(|m| m.get(key))
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string()
    };
    let get_opt_str = |key: &str| -> Option<String> {
        let s = get_str(key);
        if s.trim().is_empty() { None } else { Some(s) }
    };
    let get_bool = |key: &str| -> bool {
        obj.and_then(|m| m.get(key))
            .and_then(|v| v.as_bool())
            .unwrap_or(false)
    };
    let profile_id = get_opt_str("profile_id");
    if source_kind == "mail" {
        let active_prof = hub.get_active_profile();
        if profile_id.is_some() && active_prof != profile_id {
            return Ok(IngestOutcome::Dropped {
                reason: "profile_mismatch".to_string(),
            });
        }
    }
    let mut conv_id = get_opt_str("conversation_id");
    if source_kind == "mail" && conv_id.is_none() {
        if let Ok(mail_conv) = db.ensure_mail_conversation() {
            conv_id = Some(mail_conv.id);
        }
    }
    let is_window_focused = app
        .get_window("main")
        .and_then(|w| w.is_focused().ok())
        .unwrap_or_else(|| hub.is_window_focused());
    let is_tab_fullscreen = app
        .try_state::<WebviewManagerState>()
        .and_then(|wv| wv.active_fullscreen_tab())
        .is_some();
    let source_id = get_opt_str("source_id").unwrap_or_else(|| k.clone());
    let input = NotificationIngestInput {
        source_kind: source_kind.to_string(),
        source_id,
        native_origin: None,
        conversation_id: conv_id,
        tab_id: get_opt_str("tab_id"),
        page_url: get_str("page_url"),
        profile_id,
        title: get_str("title"),
        body: get_str("body"),
        tag: get_str("tag"),
        require_interaction: get_bool("require_interaction"),
        silent: get_bool("silent"),
        is_tab_fullscreen,
        is_window_focused,
        is_same_origin_frame: true,
        page_notif_id: None,
    };
    hub.ingest(&app, &db, input)
}

#[tauri::command]
fn site_permission_get(
    db: State<'_, DbState>,
    hub: State<'_, NotificationHub>,
    origin: String,
    kind: Option<String>,
) -> Result<String, String> {
    hub.site_permission_get(&db, &origin, kind.as_deref().unwrap_or("notifications"))
}

#[tauri::command]
fn site_permission_set(
    app: AppHandle,
    db: State<'_, DbState>,
    hub: State<'_, NotificationHub>,
    origin: String,
    kind: Option<String>,
    state: String,
) -> Result<SitePermissionRow, String> {
    let row = hub.site_permission_set(&db, &origin, kind.as_deref().unwrap_or("notifications"), &state)?;
    if row.state == "allow" || row.state == "ask" {
        hub.clear_origin_session_dismissed(&row.origin);
    }
    webview_manager::sync_permission_to_tabs_for_origin(&app, &row.origin, &row.state);
    Ok(row)
}

#[tauri::command]
fn site_permission_remove(
    app: AppHandle,
    db: State<'_, DbState>,
    hub: State<'_, NotificationHub>,
    origin: String,
    kind: Option<String>,
) -> Result<bool, String> {
    let norm = notifications::normalize_notification_origin(&origin).unwrap_or_else(|| origin.clone());
    let removed = hub.site_permission_remove(&db, &origin, kind.as_deref().unwrap_or("notifications"))?;
    hub.clear_origin_session_dismissed(&norm);
    webview_manager::sync_permission_to_tabs_for_origin(&app, &norm, "ask");
    Ok(removed)
}

#[tauri::command]
fn site_permission_list(
    db: State<'_, DbState>,
    hub: State<'_, NotificationHub>,
    kind: Option<String>,
) -> Result<Vec<SitePermissionRow>, String> {
    hub.site_permission_list(&db, kind.as_deref().unwrap_or("notifications"))
}

#[tauri::command]
fn notifications_settings_get(db: State<'_, DbState>) -> Result<NotificationSettings, String> {
    db.get_notification_settings().map_err(|e| e.to_string())
}

#[tauri::command]
fn notifications_settings_set(
    app: AppHandle,
    db: State<'_, DbState>,
    hub: State<'_, NotificationHub>,
    settings: NotificationSettings,
) -> Result<NotificationSettings, String> {
    let saved = db
        .set_notification_settings(&settings)
        .map_err(|e| e.to_string())?;
    if let Ok(unread) = hub.unread_count(&db) {
        let sink = TauriNotificationSink { app };
        notifications::NotificationEventSink::update_app_badge(&sink, unread, &saved);
    }
    Ok(saved)
}

#[tauri::command]
fn notifications_telemetry_snapshot(
    hub: State<'_, NotificationHub>,
) -> NotificationTelemetrySnapshot {
    hub.telemetry_snapshot()
}

#[tauri::command]
fn notifications_set_feature_enabled(hub: State<'_, NotificationHub>, enabled: bool) {
    hub.set_feature_enabled(enabled);
}

#[tauri::command]
fn notifications_resolve_permission_request(
    app: AppHandle,
    db: State<'_, DbState>,
    hub: State<'_, NotificationHub>,
    request_id: String,
    decision: String,
) -> Result<(), String> {
    let Some(req) = hub.take_pending_permission(&request_id) else {
        return Ok(());
    };
    let clean_dec = match decision.trim().to_ascii_lowercase().as_str() {
        "allow" => "allow",
        "block" => "block",
        _ => "not_now",
    };
    if clean_dec == "allow" || clean_dec == "block" {
        hub.site_permission_set(&db, &req.origin, "notifications", clean_dec)?;
    } else {
        hub.mark_session_dismissed(&req.tab_id, &req.origin);
        hub.record_permission_decision("dismiss", true);
    }
    webview_manager::resolve_native_permission_request(&app, &req, clean_dec);
    Ok(())
}

#[derive(Debug, Clone, Serialize)]
pub struct SidecarConfigResponse {
    pub base_url: String,
    pub token: String,
    pub verified: bool,
}

#[tauri::command]
async fn get_sidecar_config(sidecar: State<'_, SidecarState>) -> Result<SidecarConfigResponse, String> {
    let ep_opt = sidecar.verified_port_and_base();
    let Some((port, base_url)) = ep_opt else {
        return Ok(SidecarConfigResponse {
            base_url: String::new(),
            token: String::new(),
            verified: false,
        });
    };
    let hmac_key = sidecar.health_hmac_key.clone();
    let token = sidecar.token.clone();
    let ep_arc = Arc::clone(&sidecar.endpoint);
    let verified = tauri::async_runtime::spawn_blocking(move || {
        verify_sidecar_health_challenge(port, &hmac_key)
    })
    .await
    .unwrap_or(false);
    if !verified {
        if let Ok(mut ep) = ep_arc.lock() {
            if ep.port == port {
                ep.verified = false;
            }
        }
        return Ok(SidecarConfigResponse {
            base_url: String::new(),
            token: String::new(),
            verified: false,
        });
    }
    Ok(SidecarConfigResponse {
        base_url,
        token,
        verified: true,
    })
}

#[tauri::command]
fn audio_check_capabilities(audio: State<'_, AudioCaptureState>) -> AudioCapabilities {
    audio.check_capabilities()
}

#[tauri::command]
fn audio_start_capture(
    app: AppHandle,
    audio: State<'_, AudioCaptureState>,
    sidecar: State<'_, SidecarState>,
    session_id: String,
    mode: String,
) -> Result<AudioCaptureStartResult, String> {
    let (_, base_url) = sidecar
        .verified_port_and_base()
        .ok_or_else(|| "Sidecar is not verified or ready yet.".to_string())?;
    audio.start_capture(
        app,
        base_url,
        sidecar.token.clone(),
        session_id,
        mode,
    )
}

#[tauri::command]
fn audio_pause_capture(audio: State<'_, AudioCaptureState>) -> Result<(), String> {
    audio.pause_capture()
}

#[tauri::command]
fn audio_resume_capture(audio: State<'_, AudioCaptureState>) -> Result<(), String> {
    audio.resume_capture()
}

#[tauri::command]
fn audio_stop_capture(audio: State<'_, AudioCaptureState>) -> Result<(), String> {
    audio.stop_capture()
}

#[tauri::command]
fn list_conversations(db: State<'_, DbState>, scope: Option<String>) -> Result<Vec<Conversation>, String> {
    db.list_conversations_scoped(scope.as_deref().unwrap_or("saved"))
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn get_conversation(
    db: State<'_, DbState>,
    conversation_id: String,
) -> Result<ConversationDetail, String> {
    db.get_conversation(&conversation_id)
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn get_conversation_bundle(
    db: State<'_, DbState>,
    conversation_id: String,
) -> Result<ConversationDetail, String> {
    db.get_conversation(&conversation_id)
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn create_conversation(
    db: State<'_, DbState>,
    title: String,
    origin: Option<String>,
    ephemeral: Option<bool>,
) -> Result<Conversation, String> {
    db.create_conversation_with_ephemeral(
        &title,
        origin.as_deref().unwrap_or("chat"),
        ephemeral.unwrap_or(false),
    )
    .map_err(|e| e.to_string())
}

#[tauri::command]
fn delete_ephemeral_conversations(db: State<'_, DbState>) -> Result<usize, String> {
    db.delete_ephemeral_conversations()
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn keep_ephemeral_conversations(db: State<'_, DbState>) -> Result<usize, String> {
    db.keep_ephemeral_conversations()
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn rename_conversation(
    db: State<'_, DbState>,
    conversation_id: String,
    title: String,
) -> Result<Conversation, String> {
    db.rename_conversation(&conversation_id, &title)
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn pin_conversation(
    db: State<'_, DbState>,
    conversation_id: String,
) -> Result<Conversation, String> {
    db.pin_conversation(&conversation_id)
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn toggle_pin_conversation(
    db: State<'_, DbState>,
    conversation_id: String,
) -> Result<Conversation, String> {
    db.pin_conversation(&conversation_id)
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn archive_conversation(
    app: AppHandle,
    db: State<'_, DbState>,
    wv_state: State<'_, WebviewManagerState>,
    conversation_id: String,
    archived: bool,
) -> Result<Conversation, String> {
    let conv = db
        .archive_conversation(&conversation_id, archived)
        .map_err(|e| e.to_string())?;
    if archived && conv.status == "archived" {
        if let Ok(detail) = db.get_conversation(&conversation_id) {
            for tab in detail.tabs {
                close_tab_webview(&app, &wv_state, &tab.id);
            }
        }
    }
    Ok(conv)
}

#[tauri::command]
fn delete_conversation(
    app: AppHandle,
    db: State<'_, DbState>,
    wv_state: State<'_, WebviewManagerState>,
    conversation_id: String,
) -> Result<(), String> {
    if let Ok(detail) = db.get_conversation(&conversation_id) {
        for tab in detail.tabs {
            close_tab_webview(&app, &wv_state, &tab.id);
        }
    }
    db.delete_conversation(&conversation_id)
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn ensure_mail_conversation(db: State<'_, DbState>) -> Result<Conversation, String> {
    db.ensure_mail_conversation().map_err(|e| e.to_string())
}

#[tauri::command]
fn ensure_news_conversation(db: State<'_, DbState>) -> Result<Conversation, String> {
    db.ensure_news_conversation().map_err(|e| e.to_string())
}

#[tauri::command]
fn ensure_drives_conversation(db: State<'_, DbState>) -> Result<Conversation, String> {
    db.ensure_drives_conversation().map_err(|e| e.to_string())
}

#[tauri::command]
fn ensure_notes_conversation(db: State<'_, DbState>) -> Result<Conversation, String> {
    db.ensure_notes_conversation().map_err(|e| e.to_string())
}

#[tauri::command]
fn ensure_settings_conversation(db: State<'_, DbState>) -> Result<Conversation, String> {
    db.ensure_settings_conversation().map_err(|e| e.to_string())
}

#[tauri::command]
fn ensure_news_settings_conversation(db: State<'_, DbState>) -> Result<Conversation, String> {
    db.ensure_news_settings_conversation().map_err(|e| e.to_string())
}

#[tauri::command]
fn ensure_news_perspectives_conversation(db: State<'_, DbState>) -> Result<Conversation, String> {
    db.ensure_news_perspectives_conversation()
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn open_tab(
    db: State<'_, DbState>,
    history_state: State<'_, history::HistoryState>,
    conversation_id: String,
    url: String,
    title: Option<String>,
    kind: Option<String>,
    nav_source: Option<String>,
) -> Result<BrowserTab, String> {
    let (tab, _src) = db
        .open_tab_with_kind(&conversation_id, &url, title.as_deref(), kind.as_deref())
        .map_err(|e| e.to_string())?;
    // v0.41: the first load of the new tab is recorded with this transition.
    history_state.set_nav_source(&tab.id, nav_source.as_deref(), history::PENDING_NAV_SOURCE_TTL);
    Ok(tab)
}

#[tauri::command]
async fn close_tab(
    app: AppHandle,
    db: State<'_, DbState>,
    wv_state: State<'_, WebviewManagerState>,
    tab_id: String,
) -> Result<(), String> {
    wv_state.mark_tab_closing(&tab_id);
    // v0.41: read the tab before it is marked closed, for `/history/closed_tab`.
    let closing_ctx = db.get_tab_history_context(&tab_id).ok().flatten();
    db.close_tab(&tab_id).map_err(|e| e.to_string())?;
    if let Some(ctx) = closing_ctx.as_ref() {
        history::post_closed_tab(&app, &tab_id, ctx);
    }
    close_tab_webview(&app, &wv_state, &tab_id);
    Ok(())
}

#[tauri::command]
fn reorder_tabs(
    db: State<'_, DbState>,
    conversation_id: String,
    tab_ids: Vec<String>,
) -> Result<(), String> {
    db.reorder_tabs(&conversation_id, &tab_ids)
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn navigate_tab(
    app: AppHandle,
    wv_state: State<'_, WebviewManagerState>,
    db: State<'_, DbState>,
    history_state: State<'_, history::HistoryState>,
    tab_id: String,
    url: String,
    nav_source: Option<String>,
) -> Result<BrowserTab, String> {
    // v0.41: set before navigating so the finished load always sees it.
    history_state.set_nav_source(&tab_id, nav_source.as_deref(), history::PENDING_NAV_SOURCE_TTL);
    let normalized = navigate_tab_webview_impl(&app, &wv_state, &tab_id, &url)?;
    let res = db
        .record_tab_navigation_or_title(&tab_id, Some(&normalized), None)
        .map_err(|e| e.to_string())?;
    res.map(|(tab, _)| tab)
        .ok_or_else(|| "tab not found".to_string())
}

#[tauri::command]
async fn navigate_and_capture_tab(
    app: AppHandle,
    tab_id: String,
    url: String,
    wait_ms: Option<u64>,
    nav_source: Option<String>,
) -> Result<BrowserTab, String> {
    // v0.41: model page reads default to `agent` (set inside the impl when absent).
    if let Some(hs) = app.try_state::<history::HistoryState>() {
        hs.set_nav_source(&tab_id, nav_source.as_deref(), history::PENDING_NAV_SOURCE_TTL);
    }
    let app_clone = app.clone();
    let tid = tab_id.clone();
    let target_url = url.clone();
    let wait = wait_ms.unwrap_or(2200);
    let normalized = tauri::async_runtime::spawn_blocking(move || {
        let db = app_clone.state::<DbState>();
        let wv = app_clone.state::<WebviewManagerState>();
        navigate_and_capture_tab_impl(&app_clone, &db, &wv, &tid, &target_url, wait)
    })
    .await
    .map_err(|e| e.to_string())??;

    let db = app.state::<DbState>();
    let res = db
        .record_tab_navigation_or_title(&tab_id, Some(&normalized), None)
        .map_err(|e| e.to_string())?;
    res.map(|(tab, _)| tab)
        .ok_or_else(|| "tab not found".to_string())
}

#[tauri::command]
async fn clip_active_tab_article(
    app: AppHandle,
    tab_id: String,
    user_action: bool,
) -> Result<serde_json::Value, String> {
    let app_clone = app.clone();
    tauri::async_runtime::spawn_blocking(move || {
        let wv = app_clone.state::<WebviewManagerState>();
        clip_active_tab_article_impl(&app_clone, &wv, &tab_id, user_action)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn execute_tab_unsubscribe_actor(
    app: AppHandle,
    tab_id: String,
    url: String,
    wait_ms: Option<u64>,
    hint_selector: Option<String>,
) -> Result<serde_json::Value, String> {
    let app_clone = app.clone();
    let tid = tab_id.clone();
    let target_url = url.clone();
    let wait = wait_ms.unwrap_or(2600);
    let hint_sel = hint_selector;
    tauri::async_runtime::spawn_blocking(move || {
        let db = app_clone.state::<DbState>();
        let wv = app_clone.state::<WebviewManagerState>();
        run_tab_unsubscribe_actor_impl(&app_clone, &db, &wv, &tid, &target_url, wait, hint_sel.as_deref())
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn execute_tab_action(
    app: AppHandle,
    tab_id: String,
    action: TabActionPayload,
) -> Result<serde_json::Value, String> {
    webview_manager::validate_expected_http_origin(&action.expected_origin)?;
    // v0.41: model-issued DOM actions that navigate are agent visits.
    webview_manager::mark_agent_navigation(&app, &tab_id, history::AGENT_ACTION_NAV_SOURCE_TTL);
    let app_clone = app.clone();
    let tid = tab_id.clone();
    tauri::async_runtime::spawn_blocking(move || {
        let db = app_clone.state::<DbState>();
        let wv = app_clone.state::<WebviewManagerState>();
        run_tab_action_impl(&app_clone, &db, &wv, &tid, &action)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn find_in_tab(
    app: AppHandle,
    tab_id: String,
    op: String,
    query: String,
    match_case: bool,
) -> Result<serde_json::Value, String> {
    let app_clone = app.clone();
    tauri::async_runtime::spawn_blocking(move || {
        webview_manager::find_in_tab_impl(&app_clone, &tab_id, &op, &query, match_case)
    })
    .await
    .map_err(|e| e.to_string())
}

#[tauri::command]
async fn extract_tab_translation_dom(
    app: AppHandle,
    tab_id: String,
) -> Result<serde_json::Value, String> {
    let app_clone = app.clone();
    let tid = tab_id.clone();
    tauri::async_runtime::spawn_blocking(move || {
        let db = app_clone.state::<DbState>();
        let wv = app_clone.state::<WebviewManagerState>();
        extract_tab_translation_dom_impl(&app_clone, &db, &wv, &tid)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn apply_tab_translation_segments(
    app: AppHandle,
    tab_id: String,
    mode: String,
    translations: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    let app_clone = app.clone();
    let tid = tab_id.clone();
    let m = mode.clone();
    tauri::async_runtime::spawn_blocking(move || {
        apply_tab_translation_segments_impl(&app_clone, &tid, &m, translations.as_ref())
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
fn respond_tab_media_permission(
    app: AppHandle,
    db: State<'_, DbState>,
    wv_state: State<'_, WebviewManagerState>,
    request_id: String,
    decision: String,
) -> Result<(), String> {
    webview_manager::respond_tab_media_permission_impl(&app, &db, &wv_state, &request_id, &decision)
}

#[tauri::command]
async fn control_tab(
    app: AppHandle,
    tab_id: String,
    action: String,
    nav_source: Option<String>,
) -> Result<(), String> {
    // v0.41: shell buttons default to back_forward / reload; agent callers pass `agent`.
    if let Some(hs) = app.try_state::<history::HistoryState>() {
        let source = history::normalize_nav_source(nav_source.as_deref())
            .or_else(|| history::nav_source_for_control_action(&action));
        hs.set_nav_source(&tab_id, source, history::PENDING_NAV_SOURCE_TTL);
    }
    control_tab_webview_impl(&app, &tab_id, &action)
}

/// v0.41: in-memory PNG data URL of the visible tab viewport (address dropdown placeholder).
#[tauri::command]
async fn capture_tab_snapshot(app: AppHandle, tab_id: String) -> Result<Option<String>, String> {
    let app_clone = app.clone();
    tauri::async_runtime::spawn_blocking(move || {
        webview_manager::capture_tab_snapshot_impl(&app_clone, &tab_id)
    })
    .await
    .map_err(|e| e.to_string())?
}

/// v0.41: non-ephemeral legacy `history_log` rows for the one-time per-profile bootstrap.
#[tauri::command]
async fn export_legacy_history(app: AppHandle) -> Result<Vec<db::LegacyHistoryRow>, String> {
    if history::is_app_locked(&app) {
        return Err("locked".to_string());
    }
    let app_clone = app.clone();
    tauri::async_runtime::spawn_blocking(move || {
        let db = app_clone.state::<DbState>();
        db.export_legacy_history(history::LEGACY_EXPORT_CAP)
            .map_err(|e| e.to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
fn focus_webview(app: AppHandle, target: Option<String>) -> Result<(), String> {
    focus_webview_impl(&app, target.as_deref())
}

#[tauri::command]
async fn sync_tab_webviews(
    app: AppHandle,
    wv_state: State<'_, WebviewManagerState>,
    visible: Vec<TabBoundsSpec>,
) -> Result<(), String> {
    sync_tab_webviews_impl(&app, &wv_state, visible)
}

#[tauri::command]
async fn capture_open_tabs(
    app: AppHandle,
    db: State<'_, DbState>,
    wv_state: State<'_, WebviewManagerState>,
    conversation_id: String,
) -> Result<usize, String> {
    capture_open_tabs_for_conversation(&app, &db, &wv_state, &conversation_id)
}

#[tauri::command]
fn set_conversation_summary(
    db: State<'_, DbState>,
    conversation_id: String,
    summary: String,
) -> Result<(), String> {
    db.set_conversation_summary(&conversation_id, &summary)
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn autofill_tab_credentials(
    app: AppHandle,
    tab_id: String,
    auto_submit: bool,
    login_id: Option<String>,
) -> Result<bool, String> {
    autofill_tab_credentials_impl(&app, &tab_id, auto_submit, login_id.as_deref())
}

#[tauri::command]
async fn fill_generated_password_in_tab(app: AppHandle, tab_id: String) -> Result<bool, String> {
    webview_manager::fill_generated_password_in_tab_impl(&app, &tab_id)
}

#[tauri::command]
fn set_source_in_context(
    db: State<'_, DbState>,
    source_id: String,
    in_context: bool,
) -> Result<(), String> {
    db.set_source_in_context(&source_id, in_context)
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn add_message(
    db: State<'_, DbState>,
    conversation_id: String,
    role: String,
    content: String,
    model: Option<String>,
    source_ids_json: Option<String>,
    citations_ok: Option<i64>,
    citations_flagged: Option<i64>,
    citation_check_json: Option<String>,
    extras_json: Option<String>,
) -> Result<ChatMessage, String> {
    db.add_message_full(
        &conversation_id,
        &role,
        &content,
        model.as_deref(),
        source_ids_json.as_deref(),
        citations_ok,
        citations_flagged,
        citation_check_json.as_deref(),
        extras_json.as_deref(),
    )
    .map_err(|e| e.to_string())
}

#[tauri::command]
fn update_message_extras(
    db: State<'_, DbState>,
    message_id: String,
    extras_json: Option<String>,
) -> Result<(), String> {
    db.update_message_extras(&message_id, extras_json.as_deref())
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn list_bookmarks(db: State<'_, DbState>) -> Result<Vec<BookmarkItem>, String> {
    db.list_bookmarks().map_err(|e| e.to_string())
}

#[tauri::command]
fn add_bookmark(
    db: State<'_, DbState>,
    title: String,
    url: String,
    favicon_url: Option<String>,
) -> Result<BookmarkItem, String> {
    db.add_bookmark_with_favicon(&title, &url, favicon_url.as_deref())
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn set_bookmark_favicon(
    db: State<'_, DbState>,
    bookmark_id: String,
    favicon_url: String,
) -> Result<(), String> {
    db.set_bookmark_favicon(&bookmark_id, &favicon_url)
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn rename_bookmark(
    db: State<'_, DbState>,
    bookmark_id: String,
    title: String,
) -> Result<BookmarkItem, String> {
    db.rename_bookmark(&bookmark_id, &title)
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn remove_bookmark(db: State<'_, DbState>, bookmark_id: String) -> Result<(), String> {
    db.remove_bookmark(&bookmark_id).map_err(|e| e.to_string())
}

#[tauri::command]
fn reorder_bookmarks(db: State<'_, DbState>, bookmark_ids: Vec<String>) -> Result<(), String> {
    db.reorder_bookmarks(&bookmark_ids).map_err(|e| e.to_string())
}

#[tauri::command]
fn get_db_path(db: State<'_, DbState>) -> String {
    db.db_path.to_string_lossy().to_string()
}

#[tauri::command]
fn get_audio_state(wv_state: State<'_, WebviewManagerState>) -> AudioStateChangedPayload {
    get_audio_state_snapshot(&wv_state)
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SaveExportedFileResult {
    pub ok: bool,
    pub saved: bool,
    pub cancelled: bool,
    pub path: Option<String>,
    pub bytes_written: usize,
    pub error: Option<String>,
}

fn decode_base64_bytes(raw: &str) -> Result<Vec<u8>, String> {
    let mut clean: Vec<u8> = Vec::with_capacity(raw.len());
    for b in raw.bytes() {
        if !matches!(b, b' ' | b'\n' | b'\r' | b'\t') {
            clean.push(b);
        }
    }
    if clean.is_empty() || clean.len() % 4 != 0 {
        return Err("Invalid base64 export payload.".to_string());
    }
    let mut out = Vec::with_capacity((clean.len() / 4) * 3);
    for (chunk_idx, chunk) in clean.chunks_exact(4).enumerate() {
        let mut vals = [0u8; 4];
        let mut pad = 0usize;
        for (i, &ch) in chunk.iter().enumerate() {
            if ch == b'=' {
                if chunk_idx + 1 != clean.len() / 4 || i < 2 {
                    return Err("Invalid base64 padding.".to_string());
                }
                pad += 1;
                vals[i] = 0;
            } else {
                if pad > 0 {
                    return Err("Invalid base64 padding sequence.".to_string());
                }
                vals[i] = match ch {
                    b'A'..=b'Z' => ch - b'A',
                    b'a'..=b'z' => ch - b'a' + 26,
                    b'0'..=b'9' => ch - b'0' + 52,
                    b'+' => 62,
                    b'/' => 63,
                    _ => return Err("Invalid character in base64 export payload.".to_string()),
                };
            }
        }
        out.push((vals[0] << 2) | (vals[1] >> 4));
        if pad < 2 {
            out.push((vals[1] << 4) | (vals[2] >> 2));
        }
        if pad == 0 {
            out.push((vals[2] << 6) | vals[3]);
        }
    }
    Ok(out)
}

const MAX_NOTES_ASSET_BYTES: usize = 25 * 1024 * 1024;

#[derive(Debug, Clone, serde::Serialize)]
struct NotesDropAssetPayload {
    filename: String,
    mime: String,
    bytes: usize,
    data_b64: String,
}

#[derive(Debug, Clone, serde::Serialize)]
struct NotesFileDropEvent {
    kind: String,
    paths: Vec<String>,
}

fn encode_base64_bytes(raw: &[u8]) -> String {
    const TABLE: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity(raw.len().div_ceil(3) * 4);
    for chunk in raw.chunks(3) {
        let b0 = chunk[0] as usize;
        let b1 = if chunk.len() > 1 { chunk[1] as usize } else { 0 };
        let b2 = if chunk.len() > 2 { chunk[2] as usize } else { 0 };
        let triple = (b0 << 16) | (b1 << 8) | b2;
        out.push(TABLE[(triple >> 18) & 0x3f] as char);
        out.push(TABLE[(triple >> 12) & 0x3f] as char);
        out.push(if chunk.len() > 1 { TABLE[(triple >> 6) & 0x3f] as char } else { '=' });
        out.push(if chunk.len() > 2 { TABLE[triple & 0x3f] as char } else { '=' });
    }
    out
}

fn sniff_notes_asset_mime(filename: &str, raw: &[u8]) -> Result<String, String> {
    if raw.is_empty() {
        return Err("Attachment is empty.".to_string());
    }
    if raw.len() > MAX_NOTES_ASSET_BYTES {
        return Err("Attachment exceeds 25 MB limit.".to_string());
    }
    let ext = Path::new(filename)
        .extension()
        .and_then(|e| e.to_str())
        .map(|s| s.to_ascii_lowercase())
        .unwrap_or_default();

    let sniffed: Option<&str> = if raw.starts_with(b"\x89PNG\r\n\x1a\n") {
        Some("image/png")
    } else if raw.starts_with(b"\xff\xd8\xff") {
        Some("image/jpeg")
    } else if raw.starts_with(b"GIF87a") || raw.starts_with(b"GIF89a") {
        Some("image/gif")
    } else if raw.len() >= 12 && &raw[..4] == b"RIFF" && &raw[8..12] == b"WEBP" {
        Some("image/webp")
    } else if raw.starts_with(b"%PDF-") {
        Some("application/pdf")
    } else if raw.len() >= 12 && &raw[..4] == b"RIFF" && &raw[8..12] == b"WAVE" {
        Some("audio/wav")
    } else if raw.starts_with(b"ID3") || (raw.len() >= 2 && raw[0] == 0xff && (raw[1] & 0xe0) == 0xe0) {
        Some("audio/mpeg")
    } else if raw.starts_with(b"OggS") {
        Some("audio/ogg")
    } else if raw.starts_with(b"fLaC") {
        Some("audio/flac")
    } else if raw.starts_with(b"\x1a\x45\xdf\xa3") {
        Some("video/webm")
    } else if raw.len() >= 12 && &raw[4..8] == b"ftyp" {
        let brand = &raw[8..12];
        if brand == b"qt  " {
            Some("video/quicktime")
        } else if brand == b"M4A " {
            Some("audio/mp4")
        } else {
            Some("video/mp4")
        }
    } else if raw.starts_with(b"MZ")
        || raw.starts_with(b"\x7fELF")
        || raw.starts_with(b"PK\x03\x04")
        || raw.starts_with(b"\xca\xfe\xba\xbe")
        || raw.starts_with(b"\xcf\xfa\xed\xfe")
    {
        None
    } else {
        let head = std::str::from_utf8(&raw[..raw.len().min(512)])
            .unwrap_or("")
            .trim_start()
            .to_ascii_lowercase();
        if head.starts_with("#!")
            || head.starts_with("<!doctype html")
            || head.starts_with("<html")
            || head.starts_with("<script")
            || head.starts_with("<svg")
            || head.starts_with("<?xml")
        {
            None
        } else if raw[..raw.len().min(8192)].contains(&0) || std::str::from_utf8(raw).is_err() {
            None
        } else if matches!(ext.as_str(), "md" | "markdown") {
            Some("text/markdown")
        } else if matches!(ext.as_str(), "txt" | "log" | "csv" | "") {
            Some("text/plain")
        } else {
            None
        }
    };

    let mime = sniffed.ok_or_else(|| format!("Unsupported or unsafe attachment type for {filename}"))?;
    let ext_matches = match ext.as_str() {
        "" => true,
        "png" => mime == "image/png",
        "jpg" | "jpeg" => mime == "image/jpeg",
        "gif" => mime == "image/gif",
        "webp" => mime == "image/webp",
        "pdf" => mime == "application/pdf",
        "txt" | "log" | "csv" => mime == "text/plain",
        "md" | "markdown" => mime == "text/markdown" || mime == "text/plain",
        "wav" => mime == "audio/wav",
        "mp3" => mime == "audio/mpeg",
        "ogg" => mime == "audio/ogg",
        "flac" => mime == "audio/flac",
        "m4a" => mime == "audio/mp4" || mime == "video/mp4",
        "mp4" => mime == "video/mp4" || mime == "audio/mp4",
        "webm" => mime == "video/webm",
        "mov" => mime == "video/quicktime" || mime == "video/mp4",
        _ => false,
    };
    if !ext_matches {
        return Err(format!("Extension .{ext} does not match detected MIME {mime}"));
    }
    Ok(mime.to_string())
}

fn read_notes_drop_asset_impl(path: &Path) -> Result<NotesDropAssetPayload, String> {
    let meta = std::fs::metadata(path).map_err(|e| format!("Cannot inspect dropped file: {e}"))?;
    if !meta.is_file() {
        return Err("Only regular files can be attached to notes.".to_string());
    }
    if meta.len() > MAX_NOTES_ASSET_BYTES as u64 {
        return Err("Dropped file exceeds 25 MB limit.".to_string());
    }
    let bytes = std::fs::read(path).map_err(|e| format!("Cannot read dropped file: {e}"))?;
    let filename = path
        .file_name()
        .and_then(|s| s.to_str())
        .unwrap_or("attachment")
        .to_string();
    let mime = sniff_notes_asset_mime(&filename, &bytes)?;
    Ok(NotesDropAssetPayload {
        filename,
        mime,
        bytes: bytes.len(),
        data_b64: encode_base64_bytes(&bytes),
    })
}

#[tauri::command]
fn read_notes_drop_asset(app: AppHandle, path: String) -> Result<NotesDropAssetPayload, String> {
    let raw_path = Path::new(&path);
    let allowed = app
        .try_state::<DropAllowlistState>()
        .is_some_and(|st| st.is_path_allowed(raw_path));
    if !allowed {
        return Err("File path is not in the active drag-and-drop allowlist.".to_string());
    }
    read_notes_drop_asset_impl(raw_path)
}

#[tauri::command]
fn validate_notes_paste_asset(filename: String, data_b64: String) -> Result<NotesDropAssetPayload, String> {
    let bytes = decode_base64_bytes(&data_b64)?;
    let mime = sniff_notes_asset_mime(&filename, &bytes)?;
    Ok(NotesDropAssetPayload {
        filename,
        mime,
        bytes: bytes.len(),
        data_b64,
    })
}

fn normalize_export_extension(ext: &str) -> String {
    ext.trim()
        .trim_start_matches('.')
        .chars()
        .filter(|c| c.is_ascii_alphanumeric())
        .collect::<String>()
        .to_ascii_lowercase()
}

fn sanitize_export_filename(name: &str, ext: &str) -> String {
    let base = name
        .rsplit(['/', '\\'])
        .next()
        .unwrap_or("")
        .trim();
    let mut cleaned: String = base
        .chars()
        .map(|c| {
            if c.is_control() || matches!(c, '<' | '>' | ':' | '"' | '/' | '\\' | '|' | '?' | '*') {
                '_'
            } else {
                c
            }
        })
        .collect();
    cleaned = cleaned.trim_matches([' ', '.']).to_string();
    if cleaned.is_empty() || cleaned == "." || cleaned == ".." {
        cleaned = "export".to_string();
    }
    let norm_ext = normalize_export_extension(ext);
    if !norm_ext.is_empty() {
        let expected_suffix = format!(".{}", norm_ext);
        if !cleaned.to_ascii_lowercase().ends_with(&expected_suffix) {
            cleaned.push_str(&expected_suffix);
        }
    }
    cleaned
}

fn default_downloads_dir() -> Option<PathBuf> {
    #[cfg(windows)]
    let home_opt = std::env::var_os("USERPROFILE").or_else(|| std::env::var_os("HOME"));
    #[cfg(not(windows))]
    let home_opt = std::env::var_os("HOME");
    let home = PathBuf::from(home_opt?);
    let dl = home.join("Downloads");
    if dl.is_dir() {
        Some(dl)
    } else if home.is_dir() {
        Some(home)
    } else {
        None
    }
}

#[cfg(windows)]
#[repr(C)]
#[allow(non_snake_case)]
struct OpenFileNameW {
    lStructSize: u32,
    hwndOwner: isize,
    hInstance: isize,
    lpstrFilter: *const u16,
    lpstrCustomFilter: *mut u16,
    nMaxCustFilter: u32,
    nFilterIndex: u32,
    lpstrFile: *mut u16,
    nMaxFile: u32,
    lpstrFileTitle: *mut u16,
    nMaxFileTitle: u32,
    lpstrInitialDir: *const u16,
    lpstrTitle: *const u16,
    Flags: u32,
    nFileOffset: u16,
    nFileExtension: u16,
    lpstrDefExt: *const u16,
    lCustData: isize,
    lpfnHook: isize,
    lpTemplateName: *const u16,
    pvReserved: isize,
    dwReserved: u32,
    FlagsEx: u32,
}

#[cfg(windows)]
fn to_wide_null(s: &str) -> Vec<u16> {
    s.chars()
        .filter(|&c| c != '\0')
        .flat_map(|c| {
            let mut buf = [0u16; 2];
            c.encode_utf16(&mut buf).to_vec()
        })
        .chain(std::iter::once(0))
        .collect()
}

#[cfg(windows)]
unsafe fn open_windows_save_dialog(
    hwnd_owner: isize,
    default_filename: &str,
    filter_name: &str,
    extension: &str,
    initial_dir: Option<&Path>,
) -> Result<Option<PathBuf>, String> {
    #[link(name = "comdlg32")]
    extern "system" {
        fn GetSaveFileNameW(lpofn: *mut OpenFileNameW) -> i32;
        fn CommDlgExtendedError() -> u32;
    }

    const OFN_OVERWRITEPROMPT: u32 = 0x0000_0002;
    const OFN_HIDEREADONLY: u32 = 0x0000_0004;
    const OFN_NOCHANGEDIR: u32 = 0x0000_0008;
    const OFN_PATHMUSTEXIST: u32 = 0x0000_0800;
    const OFN_EXPLORER: u32 = 0x0008_0000;

    let clean_label = filter_name.replace('\0', "").trim().to_string();
    let label = if clean_label.is_empty() {
        "Exported File".to_string()
    } else {
        clean_label
    };
    let norm_ext = normalize_export_extension(extension);
    let mut filter_w: Vec<u16> = Vec::new();
    if !norm_ext.is_empty() {
        filter_w.extend(format!("{} (*.{})", label, norm_ext).encode_utf16());
        filter_w.push(0);
        filter_w.extend(format!("*.{}", norm_ext).encode_utf16());
        filter_w.push(0);
    }
    filter_w.extend("All Files (*.*)".encode_utf16());
    filter_w.push(0);
    filter_w.extend("*.*".encode_utf16());
    filter_w.push(0);
    filter_w.push(0);

    let mut file_buf = vec![0u16; 4096];
    let fname_w: Vec<u16> = default_filename.encode_utf16().collect();
    let copy_len = fname_w.len().min(file_buf.len().saturating_sub(1));
    file_buf[..copy_len].copy_from_slice(&fname_w[..copy_len]);

    let initial_dir_w = initial_dir.map(|p| to_wide_null(&p.to_string_lossy()));
    let title_w = to_wide_null(&format!("Save {}", label));
    let def_ext_w = if norm_ext.is_empty() {
        None
    } else {
        Some(to_wide_null(&norm_ext))
    };

    let mut ofn = OpenFileNameW {
        lStructSize: std::mem::size_of::<OpenFileNameW>() as u32,
        hwndOwner: hwnd_owner,
        hInstance: 0,
        lpstrFilter: filter_w.as_ptr(),
        lpstrCustomFilter: std::ptr::null_mut(),
        nMaxCustFilter: 0,
        nFilterIndex: 1,
        lpstrFile: file_buf.as_mut_ptr(),
        nMaxFile: file_buf.len() as u32,
        lpstrFileTitle: std::ptr::null_mut(),
        nMaxFileTitle: 0,
        lpstrInitialDir: initial_dir_w
            .as_ref()
            .map_or(std::ptr::null(), |v| v.as_ptr()),
        lpstrTitle: title_w.as_ptr(),
        Flags: OFN_EXPLORER
            | OFN_OVERWRITEPROMPT
            | OFN_PATHMUSTEXIST
            | OFN_NOCHANGEDIR
            | OFN_HIDEREADONLY,
        nFileOffset: 0,
        nFileExtension: 0,
        lpstrDefExt: def_ext_w.as_ref().map_or(std::ptr::null(), |v| v.as_ptr()),
        lCustData: 0,
        lpfnHook: 0,
        lpTemplateName: std::ptr::null(),
        pvReserved: 0,
        dwReserved: 0,
        FlagsEx: 0,
    };

    if GetSaveFileNameW(&mut ofn) != 0 {
        let end = file_buf.iter().position(|&c| c == 0).unwrap_or(file_buf.len());
        let selected = String::from_utf16_lossy(&file_buf[..end]).trim().to_string();
        if selected.is_empty() {
            return Ok(None);
        }
        return Ok(Some(PathBuf::from(selected)));
    }

    let err_code = CommDlgExtendedError();
    if err_code == 0 {
        Ok(None)
    } else {
        Err(format!("Windows save dialog error: 0x{:04x}", err_code))
    }
}

#[cfg(target_os = "macos")]
unsafe fn open_macos_save_dialog(
    default_filename: &str,
    filter_name: &str,
    initial_dir: Option<&Path>,
) -> Result<Option<PathBuf>, String> {
    use objc2::msg_send;
    use objc2::runtime::{AnyClass, AnyObject};
    use objc2_foundation::NSString;

    let Some(panel_cls) = AnyClass::get(c"NSSavePanel") else {
        return Err("NSSavePanel unavailable.".to_string());
    };
    let panel: *mut AnyObject = msg_send![panel_cls, savePanel];
    if panel.is_null() {
        return Err("Failed to allocate NSSavePanel.".to_string());
    }
    let panel_ref: &AnyObject = &*panel;
    let _: () = msg_send![panel_ref, setCanCreateDirectories: true];
    let _: () = msg_send![panel_ref, setExtensionHidden: false];

    let ns_name = NSString::from_str(default_filename);
    let _: () = msg_send![panel_ref, setNameFieldStringValue: &*ns_name];

    let title_str = if filter_name.trim().is_empty() {
        "Save Exported File".to_string()
    } else {
        format!("Save {}", filter_name.trim())
    };
    let ns_title = NSString::from_str(&title_str);
    let _: () = msg_send![panel_ref, setTitle: &*ns_title];

    if let Some(dir) = initial_dir {
        if let Some(url_cls) = AnyClass::get(c"NSURL") {
            let ns_dir = NSString::from_str(&dir.to_string_lossy());
            let dir_url: *mut AnyObject = msg_send![url_cls, fileURLWithPath: &*ns_dir, isDirectory: true];
            if !dir_url.is_null() {
                let _: () = msg_send![panel_ref, setDirectoryURL: &*dir_url];
            }
        }
    }

    let response: isize = msg_send![panel_ref, runModal];
    if response != 1 {
        return Ok(None);
    }
    let url_ptr: *mut AnyObject = msg_send![panel_ref, URL];
    if url_ptr.is_null() {
        return Ok(None);
    }
    let path_ptr: *const NSString = msg_send![&*url_ptr, path];
    if path_ptr.is_null() {
        return Ok(None);
    }
    let selected = (&*path_ptr).to_string();
    if selected.trim().is_empty() {
        Ok(None)
    } else {
        Ok(Some(PathBuf::from(selected)))
    }
}

async fn pick_save_destination_native(
    app: &AppHandle,
    default_filename: String,
    filter_name: String,
    extension: String,
    initial_dir: Option<PathBuf>,
) -> Result<Option<PathBuf>, String> {
    #[cfg(any(windows, target_os = "macos"))]
    {
        let (tx, rx) = std::sync::mpsc::channel::<Result<Option<PathBuf>, String>>();
        let app_for_dialog = app.clone();
        app.run_on_main_thread(move || {
            #[cfg(windows)]
            let res = {
                let hwnd_owner = app_for_dialog
                    .get_window("main")
                    .and_then(|w| w.hwnd().ok())
                    .map(|h| h.0 as isize)
                    .unwrap_or(0);
                unsafe {
                    open_windows_save_dialog(
                        hwnd_owner,
                        &default_filename,
                        &filter_name,
                        &extension,
                        initial_dir.as_deref(),
                    )
                }
            };
            #[cfg(target_os = "macos")]
            let res = {
                let _ = (&app_for_dialog, &extension);
                unsafe {
                    open_macos_save_dialog(
                        &default_filename,
                        &filter_name,
                        initial_dir.as_deref(),
                    )
                }
            };
            let _ = tx.send(res);
        })
        .map_err(|e| format!("Could not schedule save dialog on UI thread: {}", e))?;

        return tauri::async_runtime::spawn_blocking(move || {
            rx.recv()
                .map_err(|_| "Save dialog closed unexpectedly.".to_string())?
        })
        .await
        .map_err(|e| format!("Save dialog task failed: {}", e))?;
    }

    #[cfg(not(any(windows, target_os = "macos")))]
    {
        let _ = app;
        let _ = (filter_name, extension);
        let suggested = initial_dir
            .unwrap_or_else(|| PathBuf::from("."))
            .join(&default_filename);
        return tauri::async_runtime::spawn_blocking(move || {
            if let Ok(out) = Command::new("zenity")
                .args([
                    "--file-selection",
                    "--save",
                    "--confirm-overwrite",
                    &format!("--filename={}", suggested.to_string_lossy()),
                ])
                .output()
            {
                if out.status.success() {
                    let chosen = String::from_utf8_lossy(&out.stdout).trim().to_string();
                    if !chosen.is_empty() {
                        return Ok(Some(PathBuf::from(chosen)));
                    }
                } else if out.status.code() == Some(1) {
                    return Ok(None);
                }
            }
            if let Ok(out) = Command::new("kdialog")
                .args([
                    "--getsavefilename",
                    &suggested.to_string_lossy(),
                ])
                .output()
            {
                if out.status.success() {
                    let chosen = String::from_utf8_lossy(&out.stdout).trim().to_string();
                    if !chosen.is_empty() {
                        return Ok(Some(PathBuf::from(chosen)));
                    }
                } else if out.status.code() == Some(1) {
                    return Ok(None);
                }
            }
            Err("Native save dialog unavailable on this desktop environment.".to_string())
        })
        .await
        .map_err(|e| format!("Save dialog task failed: {}", e))?;
    }
}

#[tauri::command]
async fn save_exported_file(
    app: AppHandle,
    default_filename: String,
    filter_name: String,
    extension: String,
    content_b64: String,
) -> Result<SaveExportedFileResult, String> {
    let raw_bytes = decode_base64_bytes(&content_b64)?;
    if raw_bytes.is_empty() {
        return Err("Export payload is empty.".to_string());
    }
    let clean_name = sanitize_export_filename(&default_filename, &extension);
    let initial_dir = default_downloads_dir();
    let chosen = pick_save_destination_native(
        &app,
        clean_name,
        filter_name,
        extension,
        initial_dir,
    )
    .await?;

    let Some(dest_path) = chosen else {
        return Ok(SaveExportedFileResult {
            ok: true,
            saved: false,
            cancelled: true,
            path: None,
            bytes_written: 0,
            error: None,
        });
    };

    let bytes_len = raw_bytes.len();
    let write_path = dest_path.clone();
    tauri::async_runtime::spawn_blocking(move || -> Result<(), String> {
        if let Some(parent) = write_path.parent() {
            if !parent.as_os_str().is_empty() {
                std::fs::create_dir_all(parent)
                    .map_err(|e| format!("Could not create target directory: {}", e))?;
            }
        }
        std::fs::write(&write_path, &raw_bytes)
            .map_err(|e| format!("Could not write exported file: {}", e))?;
        Ok(())
    })
    .await
    .map_err(|e| format!("File write task failed: {}", e))??;

    Ok(SaveExportedFileResult {
        ok: true,
        saved: true,
        cancelled: false,
        path: Some(dest_path.to_string_lossy().to_string()),
        bytes_written: bytes_len,
        error: None,
    })
}

const MAX_SHARE_FILE_BYTES: usize = 64 * 1024 * 1024;
const SHARE_TEMP_TTL_SECS: u64 = 24 * 60 * 60;

#[derive(Debug, Clone, Copy, serde::Deserialize)]
#[serde(default)]
struct ShareAnchorRect {
    x: f64,
    y: f64,
    w: f64,
    h: f64,
}

impl Default for ShareAnchorRect {
    fn default() -> Self {
        Self {
            x: 0.0,
            y: 0.0,
            w: 32.0,
            h: 28.0,
        }
    }
}

#[derive(Debug, Clone, serde::Serialize)]
struct ShareFileResult {
    ok: bool,
    status: String,
    unsupported: bool,
    path: Option<String>,
    error: Option<String>,
}

fn validate_share_filename(raw_name: &str) -> Result<String, String> {
    let trimmed = raw_name.trim();
    if trimmed.is_empty() {
        return Err("Share filename is required.".to_string());
    }
    if trimmed.contains('\0')
        || trimmed.contains('/')
        || trimmed.contains('\\')
        || trimmed.contains("..")
    {
        return Err("Share filename contains disallowed path characters.".to_string());
    }
    let ext = Path::new(trimmed)
        .extension()
        .and_then(|s| s.to_str())
        .map(normalize_export_extension)
        .unwrap_or_default();
    let stem_raw = if !ext.is_empty() {
        trimmed
            .strip_suffix(&format!(".{}", ext))
            .or_else(|| trimmed.rsplit_once('.').map(|(s, _)| s))
            .unwrap_or(trimmed)
    } else {
        trimmed
    };
    let mut clean_stem = sanitize_export_filename(stem_raw, "");
    if clean_stem.chars().count() > 80 {
        clean_stem = clean_stem.chars().take(80).collect::<String>().trim_end_matches([' ', '.']).to_string();
    }
    if clean_stem.is_empty() {
        clean_stem = "export".to_string();
    }
    let final_name = if ext.is_empty() {
        clean_stem
    } else {
        format!("{}.{}", clean_stem, ext)
    };
    Ok(final_name)
}

fn prepare_share_temp_target(
    share_root: &Path,
    filename: &str,
    data_b64: &str,
) -> Result<(PathBuf, String, Vec<u8>), String> {
    let clean_name = validate_share_filename(filename)?;
    let raw_bytes = decode_base64_bytes(data_b64)?;
    if raw_bytes.is_empty() {
        return Err("Share payload is empty.".to_string());
    }
    if raw_bytes.len() > MAX_SHARE_FILE_BYTES {
        return Err("Share payload exceeds 64 MiB limit.".to_string());
    }
    let rand_dir = format!("sh-{}", &generate_sidecar_token()[..20]);
    let target_dir = share_root.join(&rand_dir);
    let dest = target_dir.join(&clean_name);
    Ok((dest, clean_name, raw_bytes))
}

fn write_share_temp_file(dest: &Path, bytes: &[u8]) -> Result<(), String> {
    let Some(parent) = dest.parent() else {
        return Err("Invalid share destination path.".to_string());
    };
    std::fs::create_dir_all(parent)
        .map_err(|e| format!("Could not create share temp folder: {}", e))?;
    // Write directly and let File close before any OS share target reads it.
    std::fs::write(dest, bytes).map_err(|e| format!("Could not write share temp file: {}", e))?;
    Ok(())
}

fn cleanup_expired_share_temp_dir(share_root: &Path, max_age_secs: u64) -> usize {
    let Ok(entries) = std::fs::read_dir(share_root) else {
        return 0;
    };
    let now = std::time::SystemTime::now();
    let mut removed = 0usize;
    for entry in entries.flatten() {
        let p = entry.path();
        let meta = match entry.metadata() {
            Ok(m) => m,
            Err(_) => continue,
        };
        let modified = meta.modified().unwrap_or(now);
        let age = now.duration_since(modified).unwrap_or_default().as_secs();
        if age >= max_age_secs {
            let res = if meta.is_dir() {
                std::fs::remove_dir_all(&p)
            } else {
                std::fs::remove_file(&p)
            };
            if res.is_ok() {
                removed += 1;
            }
        }
    }
    removed
}

fn compute_macos_share_anchor_rect(
    anchor: ShareAnchorRect,
    view_w: f64,
    view_h: f64,
    scale_factor: f64,
    is_flipped: bool,
) -> (f64, f64, f64, f64) {
    let safe_w = if view_w.is_finite() && view_w > 10.0 { view_w } else { 800.0 };
    let safe_h = if view_h.is_finite() && view_h > 10.0 { view_h } else { 600.0 };
    let safe_scale = if scale_factor.is_finite() && scale_factor > 0.1 { scale_factor } else { 1.0 };

    // Webview CSS pixels match AppKit points; only normalize if physical pixel coordinates exceed logical bounds.
    let mut x = if anchor.x.is_finite() { anchor.x } else { safe_w * 0.5 };
    let mut y = if anchor.y.is_finite() { anchor.y } else { 40.0 };
    let mut w = if anchor.w.is_finite() && anchor.w > 1.0 { anchor.w } else { 32.0 };
    let mut h = if anchor.h.is_finite() && anchor.h > 1.0 { anchor.h } else { 28.0 };
    if (x > safe_w * 1.05 || y > safe_h * 1.05) && safe_scale > 1.05 {
        x /= safe_scale;
        y /= safe_scale;
        w /= safe_scale;
        h /= safe_scale;
    }
    w = w.clamp(8.0, safe_w);
    h = h.clamp(8.0, safe_h);
    x = x.clamp(4.0, (safe_w - w - 4.0).max(4.0));
    let top_y = y.clamp(4.0, (safe_h - h - 4.0).max(4.0));
    let out_y = if is_flipped {
        top_y
    } else {
        (safe_h - top_y - h).clamp(4.0, (safe_h - h - 4.0).max(4.0))
    };
    (x, out_y, w, h)
}

#[cfg(target_os = "macos")]
unsafe fn show_macos_share_picker(
    app: &AppHandle,
    file_path: &Path,
    anchor: ShareAnchorRect,
) -> Result<(), String> {
    use objc2::rc::{Allocated, Retained};
    use objc2::runtime::{AnyClass, AnyObject};
    use objc2::msg_send;
    use objc2_foundation::{NSPoint, NSRect, NSRectEdge, NSSize, NSString};

    std::thread_local! {
        static ACTIVE_PICKER: std::cell::RefCell<Option<Retained<AnyObject>>> = const { std::cell::RefCell::new(None) };
    }

    let Some(win) = app.get_window("main") else {
        return Err("Main window unavailable for share sheet.".to_string());
    };
    let ns_win_ptr = win
        .ns_window()
        .map_err(|e| format!("Could not resolve NSWindow: {}", e))?;
    if ns_win_ptr.is_null() {
        return Err("NSWindow handle is null.".to_string());
    }
    let ns_win: &AnyObject = &*(ns_win_ptr as *const AnyObject);
    let cv_ptr: *mut AnyObject = msg_send![ns_win, contentView];
    if cv_ptr.is_null() {
        return Err("NSWindow contentView unavailable.".to_string());
    }
    let cv: &AnyObject = &*cv_ptr;
    let cv_bounds: NSRect = msg_send![cv, bounds];
    let scale_factor: f64 = msg_send![ns_win, backingScaleFactor];
    let is_flipped: bool = msg_send![cv, isFlipped];
    let (rx, ry, rw, rh) = compute_macos_share_anchor_rect(
        anchor,
        cv_bounds.size.width,
        cv_bounds.size.height,
        scale_factor,
        is_flipped,
    );

    let Some(url_cls) = AnyClass::get(c"NSURL") else {
        return Err("NSURL class unavailable.".to_string());
    };
    let ns_path = NSString::from_str(&file_path.to_string_lossy());
    let file_url: Option<Retained<AnyObject>> =
        msg_send![url_cls, fileURLWithPath: &*ns_path];
    let Some(file_url) = file_url else {
        return Err("Could not build NSURL for shared file.".to_string());
    };
    let Some(arr_cls) = AnyClass::get(c"NSArray") else {
        return Err("NSArray class unavailable.".to_string());
    };
    let items_arr: Option<Retained<AnyObject>> =
        msg_send![arr_cls, arrayWithObject: &*file_url];
    let Some(items_arr) = items_arr else {
        return Err("Could not allocate NSArray for shared items.".to_string());
    };
    let Some(picker_cls) = AnyClass::get(c"NSSharingServicePicker") else {
        return Err("NSSharingServicePicker unavailable.".to_string());
    };
    let picker_alloc: Allocated<AnyObject> = msg_send![picker_cls, alloc];
    let picker: Option<Retained<AnyObject>> =
        msg_send![picker_alloc, initWithItems: &*items_arr];
    let Some(picker) = picker else {
        return Err("Could not initialize NSSharingServicePicker.".to_string());
    };

    let ns_rect = NSRect::new(NSPoint::new(rx, ry), NSSize::new(rw, rh));
    let edge = if is_flipped {
        NSRectEdge::MaxY
    } else {
        NSRectEdge::MinY
    };
    let _: () = msg_send![&*picker, showRelativeToRect: ns_rect, ofView: cv, preferredEdge: edge];
    ACTIVE_PICKER.with(|slot| {
        *slot.borrow_mut() = Some(picker);
    });
    Ok(())
}

#[cfg(windows)]
unsafe fn show_windows_share_sheet(
    hwnd_owner: isize,
    file_path: &Path,
    display_title: &str,
) -> Result<(), String> {
    use std::sync::atomic::{AtomicI64, Ordering};
    use windows::core::{Interface, HSTRING};
    use windows::ApplicationModel::DataTransfer::{DataRequestedEventArgs, DataTransferManager};
    use windows::Foundation::TypedEventHandler;
    use windows::Storage::{IStorageItem, StorageFile};
    use windows::Win32::Foundation::{HWND, RPC_E_CHANGED_MODE};
    use windows::Win32::System::WinRT::{RoGetActivationFactory, RoInitialize, RO_INIT_SINGLETHREADED};
    use windows::Win32::UI::Shell::IDataTransferManagerInterop;
    use windows_future::AsyncOperationCompletedHandler;

    static LAST_WIN_SHARE_TOKEN: AtomicI64 = AtomicI64::new(0);

    if hwnd_owner == 0 {
        return Err("Main window handle unavailable for Share UI.".to_string());
    }
    if let Err(err) = RoInitialize(RO_INIT_SINGLETHREADED) {
        if err.code() != RPC_E_CHANGED_MODE {
            return Err(format!("WinRT initialization failed: {}", err));
        }
    }

    let hwnd = HWND(hwnd_owner as *mut core::ffi::c_void);
    let interop: IDataTransferManagerInterop = RoGetActivationFactory(&HSTRING::from(
        "Windows.ApplicationModel.DataTransfer.DataTransferManager",
    ))
    .map_err(|e| format!("DataTransferManager interop unavailable: {}", e))?;
    let dtm: DataTransferManager = interop
        .GetForWindow(hwnd)
        .map_err(|e| format!("DataTransferManager::GetForWindow failed: {}", e))?;

    let prev = LAST_WIN_SHARE_TOKEN.swap(0, Ordering::SeqCst);
    if prev != 0 {
        let _ = dtm.RemoveDataRequested(prev);
    }

    let path_for_cb = file_path.to_string_lossy().to_string();
    let title_for_cb = display_title.to_string();
    let handler = TypedEventHandler::<DataTransferManager, DataRequestedEventArgs>::new(
        move |_, args_ref| {
            let Some(args) = args_ref.as_ref() else {
                return Ok(());
            };
            let request = args.Request()?;
            let deferral = request.GetDeferral()?;
            let op = StorageFile::GetFileFromPathAsync(&HSTRING::from(&path_for_cb))?;
            let title_async = title_for_cb.clone();
            let req_async = request.clone();
            let completed = AsyncOperationCompletedHandler::<StorageFile>::new(move |op_ref, _| {
                let res: windows::core::Result<()> = (|| {
                    if let Some(op_done) = op_ref.as_ref() {
                        let file = op_done.GetResults()?;
                        let item: IStorageItem = Interface::cast(&file)?;
                        let items = windows_collections::IIterable::<IStorageItem>::from(vec![Some(item)]);
                        let pkg = req_async.Data()?;
                        pkg.Properties()?.SetTitle(&HSTRING::from(&title_async))?;
                        pkg.SetStorageItems(&items, true)?;
                    }
                    Ok(())
                })();
                if res.is_err() {
                    let _ = req_async.FailWithDisplayText(&HSTRING::from(
                        "Could not prepare the exported note file for sharing.",
                    ));
                }
                let _ = deferral.Complete();
                Ok(())
            });
            op.SetCompleted(&completed)?;
            Ok(())
        },
    );
    let token = dtm
        .DataRequested(&handler)
        .map_err(|e| format!("Could not attach DataRequested handler: {}", e))?;
    LAST_WIN_SHARE_TOKEN.store(token, Ordering::SeqCst);
    interop
        .ShowShareUIForWindow(hwnd)
        .map_err(|e| format!("ShowShareUIForWindow failed: {}", e))?;
    Ok(())
}

#[tauri::command]
async fn share_file_native(
    app: AppHandle,
    filename: String,
    data_b64: String,
    anchor: Option<ShareAnchorRect>,
) -> Result<ShareFileResult, String> {
    #[cfg(not(any(target_os = "macos", windows)))]
    {
        let _ = (app, filename, data_b64, anchor);
        return Ok(ShareFileResult {
            ok: false,
            status: "unsupported".to_string(),
            unsupported: true,
            path: None,
            error: Some("Native share sheet is not available on this OS.".to_string()),
        });
    }

    #[cfg(any(target_os = "macos", windows))]
    {
        let share_root = app
            .path()
            .app_cache_dir()
            .unwrap_or_else(|_| std::env::temp_dir().join("satz-browser-cache"))
            .join("share");
        let (dest_path, clean_name, raw_bytes) =
            prepare_share_temp_target(&share_root, &filename, &data_b64)?;

        let write_dest = dest_path.clone();
        tauri::async_runtime::spawn_blocking(move || write_share_temp_file(&write_dest, &raw_bytes))
            .await
            .map_err(|e| format!("Share file write task failed: {}", e))??;

        let dest_for_ui = dest_path.clone();
        let name_for_ui = clean_name.clone();
        let anchor_rect = anchor.unwrap_or_default();
        let app_for_ui = app.clone();
        let (tx, rx) = std::sync::mpsc::channel::<Result<(), String>>();

        app.run_on_main_thread(move || {
            #[cfg(target_os = "macos")]
            let res = {
                let _ = &name_for_ui;
                unsafe { show_macos_share_picker(&app_for_ui, &dest_for_ui, anchor_rect) }
            };
            #[cfg(windows)]
            let res = {
                let _ = anchor_rect;
                let hwnd_owner = app_for_ui
                    .get_window("main")
                    .and_then(|w| w.hwnd().ok())
                    .map(|h| h.0 as isize)
                    .unwrap_or(0);
                unsafe { show_windows_share_sheet(hwnd_owner, &dest_for_ui, &name_for_ui) }
            };
            let _ = tx.send(res);
        })
        .map_err(|e| format!("Could not schedule share sheet on UI thread: {}", e))?;

        let ui_res = tauri::async_runtime::spawn_blocking(move || {
            rx.recv()
                .map_err(|_| "Share UI dispatch closed unexpectedly.".to_string())?
        })
        .await
        .map_err(|e| format!("Share UI task failed: {}", e))?;

        ui_res?;
        Ok(ShareFileResult {
            ok: true,
            status: "opened".to_string(),
            unsupported: false,
            path: Some(dest_path.to_string_lossy().to_string()),
            error: None,
        })
    }
}

fn should_clear_clipboard_token(initial_token: i64, current_token: i64) -> bool {
    initial_token == current_token
}

fn normalize_clipboard_clear_secs(clear_after_secs: Option<u64>) -> u64 {
    clear_after_secs.unwrap_or(30).clamp(5, 300)
}

#[cfg(target_os = "macos")]
unsafe fn macos_set_clipboard_secret(text: &str) -> Result<i64, String> {
    use objc2::msg_send;
    use objc2::runtime::{AnyClass, AnyObject};
    use objc2_foundation::NSString;

    let Some(pb_cls) = AnyClass::get(c"NSPasteboard") else {
        return Err("NSPasteboard unavailable.".to_string());
    };
    let pb: *mut AnyObject = msg_send![pb_cls, generalPasteboard];
    if pb.is_null() {
        return Err("generalPasteboard unavailable.".to_string());
    }
    let pb_ref: &AnyObject = &*pb;
    let _: isize = msg_send![pb_ref, clearContents];

    let ns_type_str = NSString::from_str("public.utf8-plain-text");
    let ns_concealed = NSString::from_str("org.nspasteboard.ConcealedType");
    let ns_transient = NSString::from_str("org.nspasteboard.TransientType");
    let ns_val = NSString::from_str(text);
    let ok: bool = msg_send![pb_ref, setString: &*ns_val, forType: &*ns_type_str];
    if !ok {
        return Err("Could not write secret to pasteboard.".to_string());
    }
    let empty_marker = NSString::from_str("");
    let _: bool = msg_send![pb_ref, setString: &*empty_marker, forType: &*ns_concealed];
    let _: bool = msg_send![pb_ref, setString: &*empty_marker, forType: &*ns_transient];

    let count: isize = msg_send![pb_ref, changeCount];
    Ok(count as i64)
}

#[cfg(target_os = "macos")]
unsafe fn macos_clear_clipboard_if_unchanged(initial_change_count: i64) -> bool {
    use objc2::msg_send;
    use objc2::runtime::{AnyClass, AnyObject};

    let Some(pb_cls) = AnyClass::get(c"NSPasteboard") else {
        return false;
    };
    let pb: *mut AnyObject = msg_send![pb_cls, generalPasteboard];
    if pb.is_null() {
        return false;
    }
    let pb_ref: &AnyObject = &*pb;
    let cur: isize = msg_send![pb_ref, changeCount];
    if should_clear_clipboard_token(initial_change_count, cur as i64) {
        let _: isize = msg_send![pb_ref, clearContents];
        return true;
    }
    false
}

#[cfg(target_os = "macos")]
unsafe fn open_macos_csv_panel(initial_dir: Option<&Path>) -> Result<Option<PathBuf>, String> {
    use objc2::msg_send;
    use objc2::runtime::{AnyClass, AnyObject};
    use objc2_foundation::NSString;

    let Some(panel_cls) = AnyClass::get(c"NSOpenPanel") else {
        return Err("NSOpenPanel unavailable.".to_string());
    };
    let panel: *mut AnyObject = msg_send![panel_cls, openPanel];
    if panel.is_null() {
        return Err("Failed to allocate NSOpenPanel.".to_string());
    }
    let panel_ref: &AnyObject = &*panel;
    let _: () = msg_send![panel_ref, setCanChooseFiles: true];
    let _: () = msg_send![panel_ref, setCanChooseDirectories: false];
    let _: () = msg_send![panel_ref, setAllowsMultipleSelection: false];
    let ns_title = NSString::from_str("Select Password CSV Export");
    let _: () = msg_send![panel_ref, setTitle: &*ns_title];

    if let Some(dir) = initial_dir {
        if let Some(url_cls) = AnyClass::get(c"NSURL") {
            let ns_dir = NSString::from_str(&dir.to_string_lossy());
            let dir_url: *mut AnyObject = msg_send![url_cls, fileURLWithPath: &*ns_dir, isDirectory: true];
            if !dir_url.is_null() {
                let _: () = msg_send![panel_ref, setDirectoryURL: &*dir_url];
            }
        }
    }

    let response: isize = msg_send![panel_ref, runModal];
    if response != 1 {
        return Ok(None);
    }
    let url_ptr: *mut AnyObject = msg_send![panel_ref, URL];
    if url_ptr.is_null() {
        return Ok(None);
    }
    let path_ptr: *const NSString = msg_send![&*url_ptr, path];
    if path_ptr.is_null() {
        return Ok(None);
    }
    let selected = (&*path_ptr).to_string();
    if selected.trim().is_empty() {
        Ok(None)
    } else {
        Ok(Some(PathBuf::from(selected)))
    }
}

pub const WINDOWS_SECRET_CLIPBOARD_EXCLUSIONS: &[(&str, u32)] = &[
    ("ExcludeClipboardContentFromMonitorProcessing", 1),
    ("CanIncludeInClipboardHistory", 0),
    ("CanUploadToCloudClipboard", 0),
];

pub fn windows_clipboard_exclusion_payload(val: u32) -> [u8; 4] {
    val.to_le_bytes()
}

#[cfg(windows)]
unsafe fn windows_set_clipboard_secret(text: &str) -> Result<i64, String> {
    use std::ffi::OsStr;
    use std::os::windows::ffi::OsStrExt;

    #[link(name = "user32")]
    extern "system" {
        fn OpenClipboard(h_wnd: isize) -> i32;
        fn EmptyClipboard() -> i32;
        fn SetClipboardData(format: u32, h_mem: isize) -> isize;
        fn CloseClipboard() -> i32;
        fn GetClipboardSequenceNumber() -> u32;
        fn RegisterClipboardFormatW(lpsz_format: *const u16) -> u32;
    }
    #[link(name = "kernel32")]
    extern "system" {
        fn GlobalAlloc(flags: u32, bytes: usize) -> isize;
        fn GlobalLock(h_mem: isize) -> *mut std::ffi::c_void;
        fn GlobalUnlock(h_mem: isize) -> i32;
        fn GlobalFree(h_mem: isize) -> isize;
    }
    const CF_UNICODETEXT: u32 = 13;
    const GMEM_MOVEABLE: u32 = 0x0002;

    let mut utf16: Vec<u16> = OsStr::new(text).encode_wide().collect();
    utf16.push(0);
    let byte_len = utf16.len() * std::mem::size_of::<u16>();

    if OpenClipboard(0) == 0 {
        return Err("Failed to open Windows clipboard.".to_string());
    }
    let h_mem = GlobalAlloc(GMEM_MOVEABLE, byte_len);
    if h_mem == 0 {
        CloseClipboard();
        return Err("Clipboard allocation failed.".to_string());
    }
    let dst = GlobalLock(h_mem) as *mut u16;
    if dst.is_null() {
        GlobalFree(h_mem);
        CloseClipboard();
        return Err("Clipboard lock failed.".to_string());
    }
    std::ptr::copy_nonoverlapping(utf16.as_ptr(), dst, utf16.len());
    GlobalUnlock(h_mem);
    EmptyClipboard();
    if SetClipboardData(CF_UNICODETEXT, h_mem) == 0 {
        GlobalFree(h_mem);
        CloseClipboard();
        return Err("Failed to set clipboard text.".to_string());
    }
    for (fmt_name, dword_val) in WINDOWS_SECRET_CLIPBOARD_EXCLUSIONS {
        let mut fmt_w: Vec<u16> = OsStr::new(fmt_name).encode_wide().collect();
        fmt_w.push(0);
        let fmt_id = RegisterClipboardFormatW(fmt_w.as_ptr());
        if fmt_id != 0 {
            let payload = windows_clipboard_exclusion_payload(*dword_val);
            let h_flag = GlobalAlloc(GMEM_MOVEABLE, payload.len());
            if h_flag != 0 {
                let flag_ptr = GlobalLock(h_flag) as *mut u8;
                if flag_ptr.is_null() {
                    GlobalFree(h_flag);
                } else {
                    std::ptr::copy_nonoverlapping(payload.as_ptr(), flag_ptr, payload.len());
                    GlobalUnlock(h_flag);
                    if SetClipboardData(fmt_id, h_flag) == 0 {
                        GlobalFree(h_flag);
                    }
                }
            }
        }
    }
    CloseClipboard();
    Ok(GetClipboardSequenceNumber() as i64)
}

#[cfg(windows)]
unsafe fn windows_clear_clipboard_if_unchanged(initial_seq: i64) -> bool {
    #[link(name = "user32")]
    extern "system" {
        fn OpenClipboard(h_wnd: isize) -> i32;
        fn EmptyClipboard() -> i32;
        fn CloseClipboard() -> i32;
        fn GetClipboardSequenceNumber() -> u32;
    }
    let cur = GetClipboardSequenceNumber() as i64;
    if should_clear_clipboard_token(initial_seq, cur) {
        if OpenClipboard(0) != 0 {
            EmptyClipboard();
            CloseClipboard();
            return true;
        }
    }
    false
}

#[cfg(windows)]
unsafe fn open_windows_csv_dialog(hwnd_owner: isize, initial_dir: Option<&Path>) -> Result<Option<PathBuf>, String> {
    use std::ffi::OsStr;
    use std::os::windows::ffi::OsStrExt;
    #[repr(C)]
    struct OpenFileNameW {
        lStructSize: u32,
        hwndOwner: isize,
        hInstance: isize,
        lpstrFilter: *const u16,
        lpstrCustomFilter: *mut u16,
        nMaxCustFilter: u32,
        nFilterIndex: u32,
        lpstrFile: *mut u16,
        nMaxFile: u32,
        lpstrFileTitle: *mut u16,
        nMaxFileTitle: u32,
        lpstrInitialDir: *const u16,
        lpstrTitle: *const u16,
        Flags: u32,
        nFileOffset: u16,
        nFileExtension: u16,
        lpstrDefExt: *const u16,
        lCustData: usize,
        lpfnHook: usize,
        lpTemplateName: *const u16,
        pvReserved: *mut std::ffi::c_void,
        dwReserved: u32,
        FlagsEx: u32,
    }
    #[link(name = "comdlg32")]
    extern "system" {
        fn GetOpenFileNameW(lpofn: *mut OpenFileNameW) -> i32;
        fn CommDlgExtendedError() -> u32;
    }
    const OFN_EXPLORER: u32 = 0x00080000;
    const OFN_FILEMUSTEXIST: u32 = 0x00001000;
    const OFN_PATHMUSTEXIST: u32 = 0x00000800;
    const OFN_NOCHANGEDIR: u32 = 0x00000008;
    const OFN_HIDEREADONLY: u32 = 0x00000004;

    let mut file_buf = vec![0u16; 32768];
    let mut filter_w: Vec<u16> = OsStr::new("CSV files (*.csv)\0*.csv\0All files (*.*)\0*.*\0\0").encode_wide().collect();
    filter_w.push(0);
    let mut title_w: Vec<u16> = OsStr::new("Select Password CSV Export").encode_wide().collect();
    title_w.push(0);
    let dir_w: Option<Vec<u16>> = initial_dir.map(|d| {
        let mut v: Vec<u16> = d.as_os_str().encode_wide().collect();
        v.push(0);
        v
    });
    let mut ofn = OpenFileNameW {
        lStructSize: std::mem::size_of::<OpenFileNameW>() as u32,
        hwndOwner: hwnd_owner,
        hInstance: 0,
        lpstrFilter: filter_w.as_ptr(),
        lpstrCustomFilter: std::ptr::null_mut(),
        nMaxCustFilter: 0,
        nFilterIndex: 1,
        lpstrFile: file_buf.as_mut_ptr(),
        nMaxFile: file_buf.len() as u32,
        lpstrFileTitle: std::ptr::null_mut(),
        nMaxFileTitle: 0,
        lpstrInitialDir: dir_w.as_ref().map_or(std::ptr::null(), |v| v.as_ptr()),
        lpstrTitle: title_w.as_ptr(),
        Flags: OFN_EXPLORER | OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST | OFN_NOCHANGEDIR | OFN_HIDEREADONLY,
        nFileOffset: 0,
        nFileExtension: 0,
        lpstrDefExt: std::ptr::null(),
        lCustData: 0,
        lpfnHook: 0,
        lpTemplateName: std::ptr::null(),
        pvReserved: std::ptr::null_mut(),
        dwReserved: 0,
        FlagsEx: 0,
    };
    if GetOpenFileNameW(&mut ofn) != 0 {
        let end = file_buf.iter().position(|&c| c == 0).unwrap_or(file_buf.len());
        let selected = String::from_utf16_lossy(&file_buf[..end]).trim().to_string();
        if selected.is_empty() {
            return Ok(None);
        }
        return Ok(Some(PathBuf::from(selected)));
    }
    let err = CommDlgExtendedError();
    if err == 0 {
        Ok(None)
    } else {
        Err(format!("Windows open file dialog error: 0x{:04x}", err))
    }
}

#[tauri::command]
async fn copy_secret_to_clipboard(
    app: AppHandle,
    text: String,
    clear_after_secs: Option<u64>,
) -> Result<u64, String> {
    if text.is_empty() {
        return Err("Nothing to copy.".to_string());
    }
    let delay = normalize_clipboard_clear_secs(clear_after_secs);

    #[cfg(target_os = "macos")]
    let initial_tok = {
        let (tx, rx) = std::sync::mpsc::channel::<Result<i64, String>>();
        let text_owned = text.clone();
        app.run_on_main_thread(move || {
            let res = unsafe { macos_set_clipboard_secret(&text_owned) };
            let _ = tx.send(res);
        })
        .map_err(|e| format!("Failed to schedule clipboard write: {}", e))?;
        rx.recv().map_err(|_| "Clipboard write failed.".to_string())??
    };

    #[cfg(windows)]
    let initial_tok = {
        let _ = &app;
        unsafe { windows_set_clipboard_secret(&text) }?
    };

    #[cfg(not(any(windows, target_os = "macos")))]
    let initial_tok: i64 = {
        let _ = (&app, &text);
        0
    };

    let app_clear = app.clone();
    std::thread::spawn(move || {
        std::thread::sleep(std::time::Duration::from_secs(delay));
        #[cfg(target_os = "macos")]
        {
            let _ = app_clear.run_on_main_thread(move || {
                let _ = unsafe { macos_clear_clipboard_if_unchanged(initial_tok) };
            });
        }
        #[cfg(windows)]
        {
            let _ = &app_clear;
            let _ = unsafe { windows_clear_clipboard_if_unchanged(initial_tok) };
        }
        #[cfg(not(any(windows, target_os = "macos")))]
        {
            let _ = (app_clear, initial_tok);
        }
    });

    Ok(delay)
}

#[tauri::command]
async fn pick_password_import_csv_file(app: AppHandle) -> Result<Option<String>, String> {
    let initial_dir = default_downloads_dir();
    #[cfg(any(windows, target_os = "macos"))]
    {
        let (tx, rx) = std::sync::mpsc::channel::<Result<Option<PathBuf>, String>>();
        let app_for_dialog = app.clone();
        app.run_on_main_thread(move || {
            #[cfg(windows)]
            let res = {
                let hwnd_owner = app_for_dialog
                    .get_window("main")
                    .and_then(|w| w.hwnd().ok())
                    .map(|h| h.0 as isize)
                    .unwrap_or(0);
                unsafe { open_windows_csv_dialog(hwnd_owner, initial_dir.as_deref()) }
            };
            #[cfg(target_os = "macos")]
            let res = {
                let _ = &app_for_dialog;
                unsafe { open_macos_csv_panel(initial_dir.as_deref()) }
            };
            let _ = tx.send(res);
        })
        .map_err(|e| format!("Could not open file picker: {}", e))?;

        let chosen = tauri::async_runtime::spawn_blocking(move || {
            rx.recv()
                .map_err(|_| "File picker closed unexpectedly.".to_string())?
        })
        .await
        .map_err(|e| format!("File picker task failed: {}", e))??;

        Ok(chosen.map(|p| p.to_string_lossy().to_string()))
    }
    #[cfg(not(any(windows, target_os = "macos")))]
    {
        let _ = (app, initial_dir);
        Err("Native CSV open dialog unavailable on this platform.".to_string())
    }
}

fn validate_mailto_uri(raw: &str) -> Result<String, String> {
    let trimmed = raw.trim();
    if trimmed.is_empty() || trimmed.len() > 4096 {
        return Err("Mailto URI is empty or exceeds maximum length.".to_string());
    }
    if trimmed.chars().any(|c| c.is_control()) {
        return Err("Mailto URI contains disallowed control characters.".to_string());
    }
    let parsed = url::Url::parse(trimmed).map_err(|e| format!("Invalid mailto URI: {}", e))?;
    if !parsed.scheme().eq_ignore_ascii_case("mailto") {
        return Err("Only mailto: URIs are permitted.".to_string());
    }
    let recipient = parsed.path().trim();
    if recipient.is_empty() || !recipient.contains('@') {
        return Err("Mailto URI must include a valid recipient address.".to_string());
    }
    Ok(parsed.as_str().to_string())
}

#[tauri::command]
fn open_external_mailto(uri: String) -> Result<(), String> {
    let validated = validate_mailto_uri(&uri)?;
    #[cfg(windows)]
    {
        use std::ffi::OsStr;
        use std::os::windows::ffi::OsStrExt;
        #[link(name = "shell32")]
        extern "system" {
            fn ShellExecuteW(
                hwnd: *mut std::ffi::c_void,
                lpOperation: *const u16,
                lpFile: *const u16,
                lpParameters: *const u16,
                lpDirectory: *const u16,
                nShowCmd: i32,
            ) -> isize;
        }
        let op_wide: Vec<u16> = OsStr::new("open").encode_wide().chain(Some(0)).collect();
        let uri_wide: Vec<u16> = OsStr::new(&validated).encode_wide().chain(Some(0)).collect();
        let rc = unsafe {
            ShellExecuteW(
                std::ptr::null_mut(),
                op_wide.as_ptr(),
                uri_wide.as_ptr(),
                std::ptr::null(),
                std::ptr::null(),
                1,
            )
        };
        if rc <= 32 {
            return Err(format!(
                "No default mail app could open this link (ShellExecuteW code {}).",
                rc
            ));
        }
        return Ok(());
    }
    #[cfg(target_os = "macos")]
    {
        Command::new("open")
            .arg(&validated)
            .spawn()
            .map_err(|e| format!("Could not launch macOS mail app: {}", e))?;
        return Ok(());
    }
    #[cfg(all(unix, not(target_os = "macos")))]
    {
        Command::new("xdg-open")
            .arg(&validated)
            .spawn()
            .map_err(|e| format!("Could not launch mail app via xdg-open: {}", e))?;
        return Ok(());
    }
}

fn rotate_sidecar_log_if_needed(log_path: &Path, max_bytes: u64) {
    if let Ok(meta) = std::fs::metadata(log_path) {
        if meta.len() > max_bytes {
            let prev_path = log_path.with_extension("log.prev");
            let _ = std::fs::remove_file(&prev_path);
            let _ = std::fs::rename(log_path, prev_path);
        }
    }
}

fn record_shell_crash_event(app_data_dir: &Path, exit_code: Option<i32>) {
    let analytics_dir = app_data_dir.join("dev").join("analytics");
    if std::fs::create_dir_all(&analytics_dir).is_err() {
        return;
    }
    let shell_log = analytics_dir.join("shell_events.jsonl");
    let ts_unix = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    let entry = serde_json::json!({
        "ts_unix": ts_unix,
        "event": "sidecar_exit",
        "code": exit_code,
    });
    if let Ok(mut fh) = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(&shell_log)
    {
        use std::io::Write;
        let _ = writeln!(fh, "{}", entry);
    }
}

fn load_or_create_settings(app_data_dir: &PathBuf) -> SatzSettings {
    let settings_path = app_data_dir.join("settings.json");
    if let Ok(raw) = std::fs::read_to_string(&settings_path) {
        if let Ok(parsed) = serde_json::from_str::<SatzSettings>(&raw) {
            return parsed;
        }
    }
    let default_settings = SatzSettings::default();
    if let Ok(json_str) = serde_json::to_string_pretty(&default_settings) {
        let _ = std::fs::write(&settings_path, json_str);
    }
    default_settings
}

fn generate_sidecar_token() -> String {
    let mut bytes = [0u8; 32];
    #[cfg(windows)]
    unsafe {
        #[link(name = "bcrypt")]
        extern "system" {
            fn BCryptGenRandom(
                hAlgorithm: *mut std::ffi::c_void,
                pbBuffer: *mut u8,
                cbBuffer: u32,
                dwFlags: u32,
            ) -> i32;
        }
        // BCRYPT_USE_SYSTEM_PREFERRED_RNG = 0x00000002
        let status = BCryptGenRandom(std::ptr::null_mut(), bytes.as_mut_ptr(), 32, 0x00000002);
        if status == 0 {
            return bytes.iter().map(|b| format!("{:02x}", b)).collect();
        }
    }
    #[cfg(unix)]
    {
        use std::io::Read;
        if let Ok(mut f) = std::fs::File::open("/dev/urandom") {
            if f.read_exact(&mut bytes).is_ok() {
                return bytes.iter().map(|b| format!("{:02x}", b)).collect();
            }
        }
    }
    // Fallback entropy mixing if OS RNG call fails
    use std::collections::hash_map::RandomState;
    use std::hash::{BuildHasher, Hasher};
    let mut out = String::with_capacity(64);
    for i in 0..4u64 {
        let s = RandomState::new();
        let mut h = s.build_hasher();
        h.write_u64(i ^ (std::process::id() as u64));
        out.push_str(&format!("{:016x}", h.finish()));
    }
    out
}

pub fn is_checkout_root(path: &Path) -> bool {
    path.parent().is_some()
        && path.join(".git").exists()
        && path.join("src-tauri").join("Cargo.toml").is_file()
        && path.join("sidecar").join("satz_models.py").is_file()
}

fn find_bundled_sidecar_root(resource_dir: &Path) -> Option<PathBuf> {
    if resource_dir.join("sidecar").join("satz_models.py").is_file() {
        return Some(resource_dir.to_path_buf());
    }
    let nested_staged = resource_dir.join("target").join("staged-resources");
    if nested_staged.join("sidecar").join("satz_models.py").is_file() {
        return Some(nested_staged);
    }
    None
}

fn find_checkout_ancestor(path: &Path) -> Option<PathBuf> {
    for anc in path.ancestors() {
        if is_checkout_root(anc) {
            return Some(anc.to_path_buf());
        }
    }
    None
}

pub fn resolve_repo_root_with_paths(
    settings: Option<&SatzSettings>,
    exe_path: Option<&Path>,
    _cwd_path: Option<&Path>,
    resource_dir: Option<&Path>,
) -> PathBuf {
    // Bundle-first: installed resources take precedence over any ancestor, custom path, or cwd.
    if let Some(res_dir) = resource_dir {
        if let Some(bundled) = find_bundled_sidecar_root(res_dir) {
            return bundled;
        }
    }
    if let Some(cfg) = settings {
        if let Some(ref custom_root) = cfg.repo_root {
            let p = PathBuf::from(custom_root);
            if p.parent().is_some() && p.join("sidecar").join("satz_models.py").is_file() {
                return p;
            }
        }
    }
    if let Some(exe) = exe_path {
        if let Some(found) = find_checkout_ancestor(exe) {
            return found;
        }
    }
    exe_path
        .and_then(|p| p.parent().map(|d| d.to_path_buf()))
        .unwrap_or_else(|| PathBuf::from("."))
}

pub fn resolve_repo_root(settings: Option<&SatzSettings>, resource_dir: Option<&Path>) -> PathBuf {
    let exe_opt = std::env::current_exe().ok();
    let cwd_opt = std::env::current_dir().ok();
    resolve_repo_root_with_paths(
        settings,
        exe_opt.as_deref(),
        cwd_opt.as_deref(),
        resource_dir,
    )
}

pub fn normalize_rel_path_for_os(raw: &str) -> String {
    if cfg!(windows) {
        raw.replace('/', "\\")
    } else {
        raw.replace('\\', "/")
    }
}

fn find_bundled_python_in_root(base: &Path) -> Option<PathBuf> {
    #[cfg(windows)]
    let cands = [
        base.join("python-runtime").join("python.exe"),
        base.join("target").join("staged-resources").join("python-runtime").join("python.exe"),
    ];
    #[cfg(not(windows))]
    let cands = [
        base.join("python-runtime").join("bin").join("python3"),
        base.join("python-runtime").join("bin").join("python3.12"),
        base.join("python-runtime").join("bin").join("python"),
        base.join("target").join("staged-resources").join("python-runtime").join("bin").join("python3"),
    ];
    for cand in cands {
        if cand.exists() {
            return Some(cand);
        }
    }
    None
}

fn is_default_sgs_python_setting(configured_python: &str) -> bool {
    matches!(
        configured_python.trim(),
        "" | "../sgs/.venv/bin/python"
            | "..\\sgs\\.venv\\Scripts\\python.exe"
            | "../sgs/.venv/Scripts/python.exe"
            | "..\\sgs\\.venv\\bin\\python"
    )
}

fn is_default_sgs_setting(raw: &str) -> bool {
    matches!(raw.trim(), "" | "../sgs" | "..\\sgs")
}

pub fn resolve_sgs_root_for_launch(repo_root: &Path, settings: &SatzSettings) -> Option<String> {
    let checkout = is_checkout_root(repo_root);
    let explicit_custom = !is_default_sgs_setting(&settings.sgs_root);
    if !checkout && !explicit_custom {
        return None;
    }
    let normalized = normalize_rel_path_for_os(&settings.sgs_root);
    let trimmed = normalized.trim();
    if trimmed.is_empty() {
        return None;
    }
    let raw_path = PathBuf::from(trimmed);
    let candidate = if raw_path.is_absolute() {
        raw_path
    } else if checkout {
        repo_root.join(&raw_path)
    } else {
        // Ignore relative external paths when running outside a verified checkout.
        return None;
    };
    if candidate.is_dir() {
        Some(candidate.to_string_lossy().to_string())
    } else {
        None
    }
}

pub fn resolve_python_executable_with_resources(
    repo_root: &Path,
    resource_dir: Option<&Path>,
    configured_python: &str,
) -> (String, bool) {
    let checkout = is_checkout_root(repo_root);
    let bundled_res = resource_dir.and_then(find_bundled_python_in_root);
    let bundled_repo = find_bundled_python_in_root(repo_root);

    if !checkout {
        if let Some(bundled) = bundled_res {
            return (bundled.to_string_lossy().to_string(), true);
        }
        if let Some(bundled) = bundled_repo {
            return (bundled.to_string_lossy().to_string(), true);
        }
        if !is_default_sgs_python_setting(configured_python) {
            let normalized = normalize_rel_path_for_os(configured_python);
            let primary_path = PathBuf::from(&normalized);
            if primary_path.is_absolute() && primary_path.is_file() {
                return (primary_path.to_string_lossy().to_string(), false);
            }
        }
    } else {
        let normalized = normalize_rel_path_for_os(configured_python);
        let primary_path = PathBuf::from(&normalized);
        let primary = if primary_path.is_absolute() {
            primary_path
        } else {
            repo_root.join(&normalized)
        };
        if primary.exists() {
            return (primary.to_string_lossy().to_string(), false);
        }
        #[cfg(windows)]
        let repo_venv = repo_root.join(".venv\\Scripts\\python.exe");
        #[cfg(not(windows))]
        let repo_venv = repo_root.join(".venv/bin/python");
        if repo_venv.exists() {
            return (repo_venv.to_string_lossy().to_string(), false);
        }
        #[cfg(windows)]
        let os_venv = repo_root.join("..\\sgs\\.venv\\Scripts\\python.exe");
        #[cfg(not(windows))]
        let os_venv = repo_root.join("../sgs/.venv/bin/python");
        if os_venv.exists() {
            return (os_venv.to_string_lossy().to_string(), false);
        }
        if let Some(bundled) = bundled_res {
            return (bundled.to_string_lossy().to_string(), true);
        }
        if let Some(bundled) = bundled_repo {
            return (bundled.to_string_lossy().to_string(), true);
        }
    }
    #[cfg(not(windows))]
    {
        for bin in ["/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3"] {
            if Path::new(bin).exists() {
                return (bin.to_string(), false);
            }
        }
        ("python3".to_string(), false)
    }
    #[cfg(windows)]
    {
        ("python".to_string(), false)
    }
}

pub fn resolve_python_executable(repo_root: &Path, configured_python: &str) -> String {
    resolve_python_executable_with_resources(repo_root, None, configured_python).0
}

pub fn sha256_digest(data: &[u8]) -> [u8; 32] {
    const K: [u32; 64] = [
        0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
        0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
        0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
        0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
        0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
        0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
        0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
        0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
    ];
    let mut h: [u32; 8] = [
        0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
        0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
    ];
    let bit_len = (data.len() as u64).wrapping_mul(8);
    let mut padded = Vec::with_capacity(((data.len() + 9 + 63) / 64) * 64);
    padded.extend_from_slice(data);
    padded.push(0x80);
    while (padded.len() % 64) != 56 {
        padded.push(0);
    }
    padded.extend_from_slice(&bit_len.to_be_bytes());
    for chunk in padded.chunks_exact(64) {
        let mut w = [0u32; 64];
        for i in 0..16 {
            w[i] = u32::from_be_bytes([
                chunk[i * 4],
                chunk[i * 4 + 1],
                chunk[i * 4 + 2],
                chunk[i * 4 + 3],
            ]);
        }
        for i in 16..64 {
            let s0 = w[i - 15].rotate_right(7) ^ w[i - 15].rotate_right(18) ^ (w[i - 15] >> 3);
            let s1 = w[i - 2].rotate_right(17) ^ w[i - 2].rotate_right(19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16]
                .wrapping_add(s0)
                .wrapping_add(w[i - 7])
                .wrapping_add(s1);
        }
        let [mut a, mut b, mut c, mut d, mut e, mut f, mut g, mut hh] = h;
        for i in 0..64 {
            let s1 = e.rotate_right(6) ^ e.rotate_right(11) ^ e.rotate_right(25);
            let ch = (e & f) ^ ((!e) & g);
            let temp1 = hh
                .wrapping_add(s1)
                .wrapping_add(ch)
                .wrapping_add(K[i])
                .wrapping_add(w[i]);
            let s0 = a.rotate_right(2) ^ a.rotate_right(13) ^ a.rotate_right(22);
            let maj = (a & b) ^ (a & c) ^ (b & c);
            let temp2 = s0.wrapping_add(maj);
            hh = g;
            g = f;
            f = e;
            e = d.wrapping_add(temp1);
            d = c;
            c = b;
            b = a;
            a = temp1.wrapping_add(temp2);
        }
        h[0] = h[0].wrapping_add(a);
        h[1] = h[1].wrapping_add(b);
        h[2] = h[2].wrapping_add(c);
        h[3] = h[3].wrapping_add(d);
        h[4] = h[4].wrapping_add(e);
        h[5] = h[5].wrapping_add(f);
        h[6] = h[6].wrapping_add(g);
        h[7] = h[7].wrapping_add(hh);
    }
    let mut out = [0u8; 32];
    for (i, word) in h.iter().enumerate() {
        out[i * 4..i * 4 + 4].copy_from_slice(&word.to_be_bytes());
    }
    out
}

pub fn hmac_sha256_hex(key: &[u8], msg: &[u8]) -> String {
    let mut block_key = [0u8; 64];
    if key.len() > 64 {
        let hashed = sha256_digest(key);
        block_key[..32].copy_from_slice(&hashed);
    } else {
        block_key[..key.len()].copy_from_slice(key);
    }
    let mut ipad = [0x36u8; 64];
    let mut opad = [0x5cu8; 64];
    for i in 0..64 {
        ipad[i] ^= block_key[i];
        opad[i] ^= block_key[i];
    }
    let mut inner = Vec::with_capacity(64 + msg.len());
    inner.extend_from_slice(&ipad);
    inner.extend_from_slice(msg);
    let inner_hash = sha256_digest(&inner);

    let mut outer = Vec::with_capacity(64 + 32);
    outer.extend_from_slice(&opad);
    outer.extend_from_slice(&inner_hash);
    let final_hash = sha256_digest(&outer);
    final_hash.iter().map(|b| format!("{:02x}", b)).collect()
}

pub fn constant_time_eq(a: &[u8], b: &[u8]) -> bool {
    if a.len() != b.len() {
        return false;
    }
    let mut diff = 0u8;
    for (&x, &y) in a.iter().zip(b.iter()) {
        diff |= x ^ y;
    }
    diff == 0
}

pub fn build_health_challenge_message(nonce: &str, port: u16) -> String {
    format!("satz-sidecar-health-v1:{}:{}", nonce, port)
}

pub fn verify_health_challenge_response(
    json_val: &serde_json::Value,
    expected_nonce: &str,
    expected_port: u16,
    hmac_key: &str,
) -> bool {
    if expected_port == 0 || hmac_key.is_empty() || expected_nonce.len() < 16 {
        return false;
    }
    if json_val.get("ok").and_then(|v| v.as_bool()) != Some(true) {
        return false;
    }
    if json_val.get("nonce").and_then(|v| v.as_str()) != Some(expected_nonce) {
        return false;
    }
    if let Some(resp_port) = json_val.get("port").and_then(|v| v.as_u64()) {
        if resp_port != expected_port as u64 {
            return false;
        }
    }
    let proof = json_val
        .get("hmac_proof")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .trim()
        .to_ascii_lowercase();
    if proof.len() != 64 {
        return false;
    }
    let msg = build_health_challenge_message(expected_nonce, expected_port);
    let expected_mac = hmac_sha256_hex(hmac_key.as_bytes(), msg.as_bytes());
    constant_time_eq(proof.as_bytes(), expected_mac.as_bytes())
}

pub fn verify_sidecar_health_challenge(port: u16, hmac_key: &str) -> bool {
    if port == 0 || hmac_key.is_empty() {
        return false;
    }
    let nonce_full = generate_sidecar_token();
    let nonce = &nonce_full[..nonce_full.len().min(32)];
    let addr_str = format!("127.0.0.1:{}", port);
    let Ok(sock_addr) = addr_str.parse() else {
        return false;
    };
    let Ok(mut stream) = std::net::TcpStream::connect_timeout(
        &sock_addr,
        std::time::Duration::from_millis(600),
    ) else {
        return false;
    };
    let _ = stream.set_write_timeout(Some(std::time::Duration::from_millis(800)));
    let _ = stream.set_read_timeout(Some(std::time::Duration::from_millis(800)));
    let req = format!(
        "GET /health?nonce={} HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nConnection: close\r\n\r\n",
        nonce, port
    );
    if stream.write_all(req.as_bytes()).is_err() {
        return false;
    }
    let mut raw_resp = Vec::new();
    if (&mut stream).take(65536).read_to_end(&mut raw_resp).is_err() {
        return false;
    }
    let Some(hdr_end) = raw_resp.windows(4).position(|w| w == b"\r\n\r\n") else {
        return false;
    };
    let status_ok = raw_resp[..hdr_end]
        .split(|&b| b == b'\n')
        .next()
        .and_then(|line| std::str::from_utf8(line).ok())
        .map(|s| s.starts_with("HTTP/1.1 200") || s.starts_with("HTTP/1.0 200"))
        .unwrap_or(false);
    if !status_ok {
        return false;
    }
    let body = &raw_resp[hdr_end + 4..];
    let Ok(json_val) = serde_json::from_slice::<serde_json::Value>(body) else {
        return false;
    };
    verify_health_challenge_response(&json_val, nonce, port, hmac_key)
}

pub fn parse_sidecar_ready_line(line: &str, expected_pid: u32) -> Option<u16> {
    let prefix = "[satz-sidecar-ready]";
    let trimmed = line.trim();
    let payload = trimmed.strip_prefix(prefix)?.trim();
    let val: serde_json::Value = serde_json::from_str(payload).ok()?;
    let pid_val = val.get("pid").and_then(|v| v.as_u64())?;
    if expected_pid > 0 && pid_val != expected_pid as u64 {
        return None;
    }
    let port_val = val.get("port").and_then(|v| v.as_u64())?;
    if port_val == 0 || port_val > u16::MAX as u64 {
        return None;
    }
    Some(port_val as u16)
}

pub fn is_expected_sidecar_process(cmdline: &str, recorded_exe: &str) -> bool {
    let trimmed = cmdline.trim();
    if trimmed.is_empty() {
        return false;
    }
    let lower = trimmed.to_ascii_lowercase();
    let has_script = lower.contains("satz_models.py");
    let has_python = lower.contains("python") || lower.contains("python3");
    if !(has_script || (!recorded_exe.is_empty() && lower.contains(&recorded_exe.to_ascii_lowercase()))) {
        return false;
    }
    has_python || has_script
}

pub fn parse_lsof_listen_pid_match(lsof_out: &str, pid: u32) -> bool {
    let needle = format!("p{}", pid);
    lsof_out.lines().any(|line| line.trim() == needle)
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct SidecarPidRecord {
    pid: u32,
    port: u16,
    exe: String,
}

fn write_sidecar_pidfile(app_data_dir: &Path, pid: u32, port: u16, exe: &str) {
    let rec = SidecarPidRecord {
        pid,
        port,
        exe: exe.to_string(),
    };
    if let Ok(raw) = serde_json::to_vec(&rec) {
        let _ = std::fs::write(app_data_dir.join("sidecar.pid"), raw);
    }
}

fn cleanup_stale_sidecar_pidfile(app_data_dir: &Path) {
    let pid_path = app_data_dir.join("sidecar.pid");
    let Ok(bytes) = std::fs::read(&pid_path) else {
        return;
    };
    let rec: SidecarPidRecord = match serde_json::from_slice(&bytes) {
        Ok(r) => r,
        Err(_) => {
            let _ = std::fs::remove_file(&pid_path);
            return;
        }
    };
    if rec.pid <= 1 || rec.pid == std::process::id() {
        let _ = std::fs::remove_file(&pid_path);
        return;
    }

    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        use windows::Win32::Foundation::CloseHandle;
        use windows::Win32::System::Threading::{
            OpenProcess, QueryFullProcessImageNameW, PROCESS_NAME_WIN32,
            PROCESS_QUERY_LIMITED_INFORMATION,
        };
        const CREATE_NO_WINDOW: u32 = 0x08000000;
        let mut exe_matches = false;
        unsafe {
            if let Ok(handle) = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, rec.pid) {
                let mut buf = [0u16; 512];
                let mut len = buf.len() as u32;
                let ok = QueryFullProcessImageNameW(
                    handle,
                    PROCESS_NAME_WIN32,
                    windows::core::PWSTR(buf.as_mut_ptr()),
                    &mut len,
                )
                .is_ok();
                let _ = CloseHandle(handle);
                if ok && len > 0 {
                    let img = String::from_utf16_lossy(&buf[..len as usize]);
                    let lower = img.to_ascii_lowercase();
                    exe_matches = lower.ends_with("python.exe")
                        || lower.ends_with("python3.exe")
                        || (!rec.exe.is_empty() && lower == rec.exe.to_ascii_lowercase());
                }
            }
        }
        let mut listen_matches = rec.port == 0;
        if exe_matches && rec.port > 0 {
            if let Ok(output) = Command::new("netstat")
                .args(["-ano", "-p", "TCP"])
                .creation_flags(CREATE_NO_WINDOW)
                .output()
            {
                let text = String::from_utf8_lossy(&output.stdout);
                let needle = format!("127.0.0.1:{}", rec.port);
                let pid_str = rec.pid.to_string();
                listen_matches = text.lines().any(|line| {
                    line.contains(&needle)
                        && line.contains("LISTENING")
                        && line.split_whitespace().last() == Some(pid_str.as_str())
                });
            }
        }
        if exe_matches && listen_matches {
            let _ = Command::new("taskkill")
                .args(["/F", "/T", "/PID", &rec.pid.to_string()])
                .creation_flags(CREATE_NO_WINDOW)
                .output();
        }
    }

    #[cfg(not(windows))]
    {
        let cmd_ok = Command::new("ps")
            .args(["-p", &rec.pid.to_string(), "-o", "command="])
            .output()
            .ok()
            .map(|o| {
                let cmdline = String::from_utf8_lossy(&o.stdout);
                is_expected_sidecar_process(&cmdline, &rec.exe)
            })
            .unwrap_or(false);
        if cmd_ok {
            let mut lsof_args = vec![
                "-nP".to_string(),
                "-a".to_string(),
                "-p".to_string(),
                rec.pid.to_string(),
            ];
            if rec.port > 0 {
                lsof_args.push(format!("-iTCP:{}", rec.port));
            } else {
                lsof_args.push("-iTCP".to_string());
            }
            lsof_args.push("-sTCP:LISTEN".to_string());
            lsof_args.push("-Fp".to_string());
            let listen_ok = Command::new("lsof")
                .args(&lsof_args)
                .output()
                .ok()
                .map(|o| parse_lsof_listen_pid_match(&String::from_utf8_lossy(&o.stdout), rec.pid))
                .unwrap_or(false);
            if listen_ok {
                let _ = Command::new("kill")
                    .args(["-9", &rec.pid.to_string()])
                    .output();
            }
        }
    }
    let _ = std::fs::remove_file(&pid_path);
}

fn spawn_sidecar(
    settings: &SatzSettings,
    app_data_dir: &PathBuf,
    resource_dir: Option<&Path>,
    token: &str,
    native_token: &str,
    health_hmac_key: &str,
    bridge_url: Option<&str>,
    bridge_token: &str,
    endpoint: &Arc<Mutex<SidecarEndpoint>>,
) -> Option<Child> {
    if SIDE_SHUTTING_DOWN.load(Ordering::SeqCst) {
        return None;
    }
    if let Ok(mut ep) = endpoint.lock() {
        *ep = SidecarEndpoint::default();
    }
    let repo_root = resolve_repo_root(Some(settings), resource_dir);
    let script_path = repo_root.join("sidecar").join("satz_models.py");
    if !script_path.exists() {
        return None;
    }

    cleanup_stale_sidecar_pidfile(app_data_dir);

    let (python_bin, is_bundled_py) =
        resolve_python_executable_with_resources(&repo_root, resource_dir, &settings.python);

    let sgs_root_str = resolve_sgs_root_for_launch(&repo_root, settings).unwrap_or_default();

    let store_path = app_data_dir.join("planck_store.sqlite");

    let mut cmd = Command::new(&python_bin);
    cmd.env("PYTHONUNBUFFERED", "1")
        .env("PYTHONIOENCODING", "utf-8")
        .env("HF_HUB_DISABLE_PROGRESS_BARS", "1")
        .env("TQDM_DISABLE", "1")
        .env(
            "SATZ_APP_VERSION",
            sidecar_app_version_from(SIDECAR_APP_VERSION.get().map(String::as_str)),
        );
    if is_bundled_py {
        cmd.env("PYTHONNOUSERSITE", "1").env("PYTHONUTF8", "1");
    }
    cmd.arg(&script_path)
        .arg("--sgs-root")
        .arg(sgs_root_str)
        .arg("--gemma-path")
        .arg(&settings.gemma_path)
        .arg("--port")
        .arg("0")
        .arg("--secrets-stdin")
        .arg("--parent-pid")
        .arg(std::process::id().to_string())
        .arg("--store")
        .arg(store_path.to_string_lossy().to_string())
        .arg("--bookmark-interval-minutes")
        .arg(settings.bookmark_interval_minutes.to_string());
    if settings.preload_gemma {
        cmd.arg("--preload-gemma");
    }
    let log_path = app_data_dir.join("sidecar.log");
    rotate_sidecar_log_if_needed(&log_path, 2 * 1024 * 1024);
    let stderr_cfg = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(&log_path)
        .map(Stdio::from)
        .unwrap_or_else(|_| Stdio::null());

    cmd.current_dir(&repo_root)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(stderr_cfg);

    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x08000000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }

    let mut child = cmd.spawn().ok()?;
    let child_pid = child.id();

    // Deliver all bearer tokens and keys over stdin pipe rather than process environment variables.
    if let Some(mut stdin_pipe) = child.stdin.take() {
        let secrets_payload = serde_json::json!({
            "auth_token": token,
            "native_token": native_token,
            "health_hmac_key": health_hmac_key,
            "bridge_url": bridge_url.unwrap_or(""),
            "bridge_token": if bridge_url.is_some() { bridge_token } else { "" },
            "allow_dev_cors": cfg!(debug_assertions),
        });
        if let Ok(mut serialized) = serde_json::to_vec(&secrets_payload) {
            serialized.push(b'\n');
            let _ = stdin_pipe.write_all(&serialized);
            let _ = stdin_pipe.flush();
        }
        drop(stdin_pipe);
    }

    if let Ok(mut ep) = endpoint.lock() {
        ep.child_pid = child_pid;
    }

    if let Some(stdout_pipe) = child.stdout.take() {
        let ep_clone = Arc::clone(endpoint);
        let data_dir_clone = app_data_dir.clone();
        let py_bin_clone = python_bin.clone();
        let hmac_key_clone = health_hmac_key.to_string();
        let log_path_clone = log_path.clone();
        std::thread::spawn(move || {
            let mut reader = BufReader::new(stdout_pipe);
            let mut log_file = std::fs::OpenOptions::new()
                .create(true)
                .append(true)
                .open(&log_path_clone)
                .ok();
            let mut line = String::new();
            let mut handshake_done = false;
            loop {
                line.clear();
                match reader.read_line(&mut line) {
                    Ok(0) | Err(_) => break,
                    Ok(_) => {
                        if let Some(ref mut f) = log_file {
                            let _ = f.write_all(line.as_bytes());
                            let _ = f.flush();
                        }
                        if !handshake_done {
                            if let Some(bound_port) = parse_sidecar_ready_line(&line, child_pid) {
                                let mut challenge_ok = false;
                                for _ in 0..8 {
                                    if verify_sidecar_health_challenge(bound_port, &hmac_key_clone) {
                                        challenge_ok = true;
                                        break;
                                    }
                                    std::thread::sleep(std::time::Duration::from_millis(25));
                                }
                                handshake_done = true;
                                if challenge_ok {
                                    write_sidecar_pidfile(
                                        &data_dir_clone,
                                        child_pid,
                                        bound_port,
                                        &py_bin_clone,
                                    );
                                    if let Ok(mut ep) = ep_clone.lock() {
                                        if ep.child_pid == child_pid {
                                            ep.port = bound_port;
                                            ep.base_url = format!("http://127.0.0.1:{}", bound_port);
                                            ep.verified = true;
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        });
    }

    Some(child)
}

#[cfg(target_os = "macos")]
fn setup_app_menu_accelerators(app: &tauri::App) -> tauri::Result<()> {
    let shortcuts: &[(&str, &str, &str)] = &[
        ("new_conversation", "New Conversation", "CmdOrCtrl+N"),
        ("filter_conversations", "Filter Conversations", "CmdOrCtrl+K"),
        ("toggle_brain", "Open Brain", "CmdOrCtrl+Shift+B"),
        ("new_tab", "New Tab", "CmdOrCtrl+T"),
        ("close_tab", "Close Tab", "CmdOrCtrl+W"),
        ("tab_chat", "Chat Tab", "CmdOrCtrl+1"),
        ("tab_2", "Site Tab 1", "CmdOrCtrl+2"),
        ("tab_3", "Site Tab 2", "CmdOrCtrl+3"),
        ("tab_4", "Site Tab 3", "CmdOrCtrl+4"),
        ("tab_5", "Site Tab 4", "CmdOrCtrl+5"),
        ("tab_6", "Site Tab 5", "CmdOrCtrl+6"),
        ("tab_7", "Site Tab 6", "CmdOrCtrl+7"),
        ("tab_8", "Site Tab 7", "CmdOrCtrl+8"),
        ("tab_9", "Site Tab 8", "CmdOrCtrl+9"),
        ("focus_address", "Focus Address Bar", "CmdOrCtrl+L"),
        ("toggle_agent_rail", "Toggle Agent Rail", "CmdOrCtrl+J"),
        ("toggle_compare", "Compare Selected Tabs", "CmdOrCtrl+M"),
        ("bookmark_current", "Bookmark Current Page", "CmdOrCtrl+D"),
        ("fill_login", "Fill Login Credentials", "CmdOrCtrl+Shift+L"),
        // v0.24: WKWebView has no find UI; the shell's find bar handles these even when focus is inside a page.
        ("find_in_page", "Find in Page", "CmdOrCtrl+F"),
        ("find_next", "Find Next", "CmdOrCtrl+G"),
        ("find_previous", "Find Previous", "CmdOrCtrl+Shift+G"),
        ("lock_satz", "Lock Satz", "CmdOrCtrl+Alt+L"),
        // 0.7.11: new note from anywhere, including while focus is inside a site tab.
        ("new_note", "New Note", "CmdOrCtrl+Alt+N"),
    ];

    let mut app_submenu_builder = SubmenuBuilder::new(app, "satz");
    for (id, label, accel) in shortcuts {
        let item = MenuItemBuilder::with_id(*id, *label)
            .accelerator(*accel)
            .build(app)?;
        app_submenu_builder = app_submenu_builder.item(&item);
    }
    let app_submenu = app_submenu_builder
        .separator()
        .hide()
        .hide_others()
        .show_all()
        .separator()
        .quit()
        .build()?;

    // Keep Cocoa's standard Edit responders intact so Cmd+C/V/X/A/Z work in main UI and WKWebView tabs.
    let edit_submenu = SubmenuBuilder::new(app, "Edit")
        .undo()
        .redo()
        .separator()
        .cut()
        .copy()
        .paste()
        .select_all()
        .build()?;

    let menu = MenuBuilder::new(app)
        .items(&[&app_submenu, &edit_submenu])
        .build()?;
    app.set_menu(menu)?;

    let registered_ids: Vec<String> = shortcuts.iter().map(|(id, _, _)| (*id).to_string()).collect();
    app.on_menu_event(move |app_handle, event| {
        let ev_id = event.id().0.as_str();
        if registered_ids.iter().any(|id| id == ev_id) {
            if webview_manager::should_focus_main_for_shortcut(ev_id) {
                let _ = focus_webview_impl(app_handle, None);
            }
            if ev_id == "lock_satz" {
                lock_monitor::trigger_lock_from_shortcut(app_handle);
            } else {
                let _ = app_handle.emit("menu-shortcut", ev_id);
            }
        }
    });

    Ok(())
}

#[cfg(windows)]
fn ensure_default_desktop_on_windows() {
    #[repr(C)]
    struct StartupInfoW {
        cb: u32,
        lp_reserved: *mut u16,
        lp_desktop: *mut u16,
        lp_title: *mut u16,
        dw_x: u32,
        dw_y: u32,
        dw_x_size: u32,
        dw_y_size: u32,
        dw_x_count_chars: u32,
        dw_y_count_chars: u32,
        dw_fill_attribute: u32,
        dw_flags: u32,
        w_show_window: u16,
        cb_reserved2: u16,
        lp_reserved2: *mut u8,
        h_std_input: isize,
        h_std_output: isize,
        h_std_error: isize,
    }

    #[repr(C)]
    struct ProcessInformation {
        h_process: isize,
        h_thread: isize,
        dw_process_id: u32,
        dw_thread_id: u32,
    }

    #[link(name = "user32")]
    extern "system" {
        fn GetThreadDesktop(dwThreadId: u32) -> isize;
        fn GetUserObjectInformationW(
            hObj: isize,
            nIndex: i32,
            pvInfo: *mut u16,
            nLength: u32,
            lpnLengthNeeded: *mut u32,
        ) -> i32;
    }

    #[link(name = "kernel32")]
    extern "system" {
        fn GetCurrentThreadId() -> u32;
        fn WaitForSingleObject(hHandle: isize, dwMilliseconds: u32) -> u32;
        fn CreateProcessW(
            lpApplicationName: *const u16,
            lpCommandLine: *mut u16,
            lpProcessAttributes: *const std::ffi::c_void,
            lpThreadAttributes: *const std::ffi::c_void,
            bInheritHandles: i32,
            dwCreationFlags: u32,
            lpEnvironment: *const std::ffi::c_void,
            lpCurrentDirectory: *const u16,
            lpStartupInfo: *const StartupInfoW,
            lpProcessInformation: *mut ProcessInformation,
        ) -> i32;
    }

    unsafe {
        let h_desk = GetThreadDesktop(GetCurrentThreadId());
        let mut buf = [0u16; 256];
        let mut needed: u32 = 0;
        // UOI_NAME = 2
        if GetUserObjectInformationW(
            h_desk,
            2,
            buf.as_mut_ptr(),
            (buf.len() * 2) as u32,
            &mut needed,
        ) != 0
        {
            let end = buf.iter().position(|&c| c == 0).unwrap_or(buf.len());
            let desk_name = String::from_utf16_lossy(&buf[..end]);
            if !desk_name.eq_ignore_ascii_case("Default") {
                if let Ok(exe_path) = std::env::current_exe() {
                    let exe_wide: Vec<u16> = exe_path
                        .to_string_lossy()
                        .encode_utf16()
                        .chain(std::iter::once(0))
                        .collect();
                    let mut desktop_wide: Vec<u16> = "WinSta0\\Default"
                        .encode_utf16()
                        .chain(std::iter::once(0))
                        .collect();
                    let repo_root = resolve_repo_root(None, exe_path.parent());
                    let cwd_wide: Vec<u16> = repo_root
                        .to_string_lossy()
                        .encode_utf16()
                        .chain(std::iter::once(0))
                        .collect();

                    let mut si: StartupInfoW = std::mem::zeroed();
                    si.cb = std::mem::size_of::<StartupInfoW>() as u32;
                    si.lp_desktop = desktop_wide.as_mut_ptr();
                    let mut pi: ProcessInformation = std::mem::zeroed();

                    let ok = CreateProcessW(
                        exe_wide.as_ptr(),
                        std::ptr::null_mut(),
                        std::ptr::null(),
                        std::ptr::null(),
                        0,
                        0,
                        std::ptr::null(),
                        cwd_wide.as_ptr(),
                        &si,
                        &mut pi,
                    );
                    if ok != 0 {
                        let _ = WaitForSingleObject(pi.h_process, 0xFFFFFFFF);
                        std::process::exit(0);
                    }
                }
            }
        }
    }
}

fn fetch_satzmail_from_sidecar(app: &AppHandle, message_id: &str) -> (String, String) {
    let default_csp =
        "default-src 'none'; img-src data: cid:; style-src 'unsafe-inline'; font-src data:"
            .to_string();
    let default_html =
        "<!DOCTYPE html><html><body style=\"background:#000;color:#e8e8e8;font-family:monospace;\"><pre>(unable to load mail message)</pre></body></html>"
            .to_string();

    let (port, token) = if let Some(sc) = app.try_state::<SidecarState>() {
        if let Some((verified_port, _)) = sc.verified_port_and_base() {
            (verified_port, sc.token.clone())
        } else {
            return (default_csp, default_html);
        }
    } else {
        return (default_csp, default_html);
    };

    let addr_str = format!("127.0.0.1:{}", port);
    let Ok(sock_addr) = addr_str.parse() else {
        return (default_csp, default_html);
    };

    use std::io::{Read, Write};
    use std::net::TcpStream;
    use std::time::Duration;

    if let Ok(mut stream) = TcpStream::connect_timeout(&sock_addr, Duration::from_millis(1200)) {
        let _ = stream.set_write_timeout(Some(Duration::from_secs(3)));
        let _ = stream.set_read_timeout(Some(Duration::from_secs(3)));
        let safe_id: String = message_id
            .chars()
            .filter(|c| c.is_ascii_alphanumeric() || *c == '-' || *c == '_')
            .collect();
        let req = format!(
            "GET /mail/message/{}/html HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nX-Satz-Token: {}\r\nConnection: close\r\n\r\n",
            safe_id, port, token
        );
        if stream.write_all(req.as_bytes()).is_ok() {
            let mut resp_bytes = Vec::new();
            if stream.read_to_end(&mut resp_bytes).is_ok() {
                let raw_resp = String::from_utf8_lossy(&resp_bytes);
                if let Some((_hdrs, body)) = raw_resp.split_once("\r\n\r\n") {
                    if let Ok(parsed) = serde_json::from_str::<serde_json::Value>(body.trim()) {
                        let allow_remote = parsed
                            .get("allow_remote_images")
                            .and_then(|v| v.as_bool())
                            .unwrap_or(false);
                        let csp = build_satzmail_csp(allow_remote).to_string();
                        let html = parsed
                            .get("html")
                            .and_then(|v| v.as_str())
                            .unwrap_or(&default_html)
                            .to_string();
                        return (csp, html);
                    }
                }
            }
        }
    }
    (default_csp, default_html)
}

#[derive(Debug, Clone, PartialEq, Eq)]
enum MainNavigationIntercept {
    ExternalHttp(String),
    Mailto(String),
}

fn is_app_shell_url(url: &url::Url, current_main_url: Option<&url::Url>) -> bool {
    let scheme = url.scheme();
    if !scheme.eq_ignore_ascii_case("http") && !scheme.eq_ignore_ascii_case("https") {
        return true;
    }
    if matches!(url.host_str(), Some(h) if h.eq_ignore_ascii_case("tauri.localhost")) {
        return true;
    }
    if matches!(url.host_str(), Some(h) if h.eq_ignore_ascii_case("localhost") || h == "127.0.0.1")
        && url.port() == Some(1420)
    {
        return true;
    }
    if let Some(main_url) = current_main_url {
        if (main_url.scheme().eq_ignore_ascii_case("http")
            || main_url.scheme().eq_ignore_ascii_case("https"))
            && url.scheme().eq_ignore_ascii_case(main_url.scheme())
            && url.host_str() == main_url.host_str()
            && url.port_or_known_default() == main_url.port_or_known_default()
        {
            return true;
        }
    }
    false
}

/// Intercepts external `http(s):` and `mailto:` link clicks from sandboxed `email-frame` srcdocs in `"main"`.
fn should_intercept_main_navigation(
    webview_label: &str,
    nav_url: &url::Url,
    current_main_url: Option<&url::Url>,
) -> Option<MainNavigationIntercept> {
    if webview_label != "main" {
        return None;
    }
    let scheme = nav_url.scheme();
    if scheme.eq_ignore_ascii_case("mailto") {
        return Some(MainNavigationIntercept::Mailto(nav_url.to_string()));
    }
    if (scheme.eq_ignore_ascii_case("http") || scheme.eq_ignore_ascii_case("https"))
        && !is_app_shell_url(nav_url, current_main_url)
    {
        return Some(MainNavigationIntercept::ExternalHttp(nav_url.to_string()));
    }
    None
}

const DROP_ALLOWLIST_TTL_SECS: u64 = 120;
const DROP_ALLOWLIST_MAX_ENTRIES: usize = 128;

#[derive(Default)]
pub struct DropAllowlistState {
    entries: Mutex<Vec<(PathBuf, std::time::Instant)>>,
}

impl DropAllowlistState {
    fn canonicalize_drop_path(path: &Path) -> Option<PathBuf> {
        std::fs::canonicalize(path).ok()
    }

    pub fn record_dropped_paths(&self, paths: &[PathBuf]) {
        self.record_dropped_paths_at(paths, std::time::Instant::now());
    }

    fn record_dropped_paths_at(&self, paths: &[PathBuf], now: std::time::Instant) {
        let mut guard = self.entries.lock().unwrap();
        guard.retain(|(_, ts)| now.saturating_duration_since(*ts).as_secs() <= DROP_ALLOWLIST_TTL_SECS);
        for raw in paths {
            let Some(canon) = Self::canonicalize_drop_path(raw) else {
                continue;
            };
            guard.retain(|(existing, _)| existing != &canon);
            guard.push((canon, now));
        }
        if guard.len() > DROP_ALLOWLIST_MAX_ENTRIES {
            let drain_n = guard.len() - DROP_ALLOWLIST_MAX_ENTRIES;
            guard.drain(0..drain_n);
        }
    }

    pub fn is_path_allowed(&self, path: &Path) -> bool {
        self.is_path_allowed_at(path, std::time::Instant::now())
    }

    fn is_path_allowed_at(&self, path: &Path, now: std::time::Instant) -> bool {
        let Some(canon) = Self::canonicalize_drop_path(path) else {
            return false;
        };
        let mut guard = self.entries.lock().unwrap();
        guard.retain(|(_, ts)| now.saturating_duration_since(*ts).as_secs() <= DROP_ALLOWLIST_TTL_SECS);
        guard.iter().any(|(allowed, _)| allowed == &canon)
    }
}

pub fn build_satzmail_csp(allow_remote_images: bool) -> &'static str {
    if allow_remote_images {
        "default-src 'none'; img-src data: cid: https:; style-src 'unsafe-inline'; frame-ancestors 'none'; form-action 'none'; base-uri 'none'; sandbox"
    } else {
        "default-src 'none'; img-src data: cid:; style-src 'unsafe-inline'; frame-ancestors 'none'; form-action 'none'; base-uri 'none'; sandbox"
    }
}

pub fn is_trusted_satzmail_origin_header(raw: &str, is_debug: bool) -> bool {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return true;
    }
    let Ok(parsed) = url::Url::parse(trimmed) else {
        return false;
    };
    if parsed.scheme() == "satzmail" {
        return true;
    }
    is_trusted_ipc_caller("main", trimmed, is_debug)
}

pub fn is_allowed_satzmail_request_origin(
    referer: Option<&str>,
    origin: Option<&str>,
    is_debug: bool,
) -> bool {
    if let Some(r) = referer {
        if !is_trusted_satzmail_origin_header(r, is_debug) {
            return false;
        }
    }
    if let Some(o) = origin {
        if !is_trusted_satzmail_origin_header(o, is_debug) {
            return false;
        }
    }
    true
}

pub fn is_trusted_ipc_caller(label: &str, raw_url: &str, is_debug: bool) -> bool {
    if label != "main" {
        return false;
    }
    let Ok(parsed) = url::Url::parse(raw_url.trim()) else {
        return false;
    };
    let scheme = parsed.scheme();
    let host = parsed.host_str().unwrap_or("");
    if scheme == "tauri" && host == "localhost" {
        return true;
    }
    if (scheme == "https" || scheme == "http") && host == "tauri.localhost" {
        return true;
    }
    if is_debug && scheme == "http" && matches!(host, "localhost" | "127.0.0.1") {
        return parsed.port() == Some(1420);
    }
    false
}

fn app_ipc_handler(invoke: tauri::ipc::Invoke<tauri::Wry>) -> bool {
    let caller = invoke.message.webview_ref();
    let caller_label = caller.label();
    let caller_url = caller.url().map(|u| u.to_string()).unwrap_or_default();
    if !is_trusted_ipc_caller(caller_label, &caller_url, cfg!(debug_assertions)) {
        invoke
            .resolver
            .reject("IPC access denied for caller webview or origin".to_string());
        return true;
    }
    let handler: fn(tauri::ipc::Invoke<tauri::Wry>) -> bool = tauri::generate_handler![
        list_conversations,
        get_conversation,
        get_conversation_bundle,
        create_conversation,
        ensure_mail_conversation,
        ensure_news_conversation,
        ensure_drives_conversation,
        ensure_notes_conversation,
        ensure_settings_conversation,
        ensure_news_settings_conversation,
        ensure_news_perspectives_conversation,
        rename_conversation,
        pin_conversation,
        toggle_pin_conversation,
        archive_conversation,
        delete_conversation,
        delete_ephemeral_conversations,
        keep_ephemeral_conversations,
        open_tab,
        close_tab,
        reorder_tabs,
        navigate_tab,
        navigate_and_capture_tab,
        clip_active_tab_article,
        execute_tab_unsubscribe_actor,
        execute_tab_action,
        extract_tab_translation_dom,
        find_in_tab,
        apply_tab_translation_segments,
        respond_tab_media_permission,
        control_tab,
        capture_tab_snapshot,
        export_legacy_history,
        focus_webview,
        sync_tab_webviews,
        capture_open_tabs,
        set_conversation_summary,
        autofill_tab_credentials,
        fill_generated_password_in_tab,
        device_auth::device_auth_status,
        device_auth::device_auth_enroll,
        device_auth::device_unlock,
        device_auth::device_auth_remove,
        set_source_in_context,
        add_message,
        update_message_extras,
        list_bookmarks,
        add_bookmark,
        set_bookmark_favicon,
        rename_bookmark,
        remove_bookmark,
        reorder_bookmarks,
        get_db_path,
        get_audio_state,
        save_exported_file,
        share_file_native,
        copy_secret_to_clipboard,
        pick_password_import_csv_file,
        read_notes_drop_asset,
        validate_notes_paste_asset,
        open_external_mailto,
        get_sidecar_config,
        prepare_for_update,
        audio_check_capabilities,
        audio_start_capture,
        audio_pause_capture,
        audio_resume_capture,
        audio_stop_capture,
        notifications_list,
        notifications_unread_count,
        notifications_mark_read,
        notifications_dismiss,
        notifications_remove,
        notifications_restore,
        notifications_clear_all,
        notifications_activate,
        notifications_set_active_profile,
        notifications_purge_profile,
        notifications_ingest_internal,
        site_permission_get,
        site_permission_set,
        site_permission_remove,
        site_permission_list,
        notifications_settings_get,
        notifications_settings_set,
        notifications_telemetry_snapshot,
        notifications_set_feature_enabled,
        notifications_resolve_permission_request,
        lock_app,
        lock_monitor_config_get,
        lock_monitor_config_set,
        lock_monitor_set_recording,
        lock_monitor_set_locked,
        lock_monitor_stay_unlocked,
        lock_monitor_ack_flush,
        lock_monitor_power_idle_state,
    ];
    handler(invoke)
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    #[cfg(windows)]
    ensure_default_desktop_on_windows();

    let app = tauri::Builder::default()
        .plugin(tauri_plugin_updater::Builder::new().build())
        .plugin(tauri_plugin_process::init())
        .plugin(
            tauri::plugin::Builder::<tauri::Wry, ()>::new("satz-email-links")
                .on_navigation(|webview, url| {
                    let current_url = webview.url().ok();
                    match should_intercept_main_navigation(
                        webview.label(),
                        url,
                        current_url.as_ref(),
                    ) {
                        Some(MainNavigationIntercept::ExternalHttp(target)) => {
                            let _ = webview.emit(
                                "satz-email-link-open",
                                serde_json::json!({ "url": target }),
                            );
                            false
                        }
                        Some(MainNavigationIntercept::Mailto(uri)) => {
                            let _ = webview.emit(
                                "satz-email-mailto-open",
                                serde_json::json!({ "uri": uri }),
                            );
                            false
                        }
                        None => true,
                    }
                })
                .build(),
        )
        .register_uri_scheme_protocol("satzmail", |ctx, request| {
            let referer_hdr = request
                .headers()
                .get("referer")
                .and_then(|v| v.to_str().ok());
            let origin_hdr = request
                .headers()
                .get("origin")
                .and_then(|v| v.to_str().ok());
            if !is_allowed_satzmail_request_origin(
                referer_hdr,
                origin_hdr,
                cfg!(debug_assertions),
            ) {
                return tauri::http::Response::builder()
                    .status(403)
                    .header("Content-Type", "text/plain; charset=utf-8")
                    .header("Content-Security-Policy", build_satzmail_csp(false))
                    .body(Vec::new())
                    .unwrap();
            }
            let uri_str = request.uri().to_string();
            // Extract `<id>` from `satzmail://message/<id>` or `satzmail://localhost/message/<id>`
            let msg_id = uri_str
                .split("message/")
                .nth(1)
                .unwrap_or("")
                .split(&['/', '?', '#'][..])
                .next()
                .unwrap_or("")
                .trim();

            let (fetched_csp, html_body) = fetch_satzmail_from_sidecar(ctx.app_handle(), msg_id);
            let enforced_csp = build_satzmail_csp(fetched_csp == build_satzmail_csp(true));
            tauri::http::Response::builder()
                .status(200)
                .header("Content-Type", "text/html; charset=utf-8")
                .header("Content-Security-Policy", enforced_csp)
                .body(html_body.into_bytes())
                .unwrap()
        })
        .setup(|app| {
            let _ = SIDECAR_APP_VERSION.set(app.package_info().version.to_string());
            let app_data_dir = app
                .path()
                .app_data_dir()
                .unwrap_or_else(|_| std::env::temp_dir().join("satz-browser"));
            let _ = std::fs::create_dir_all(&app_data_dir);

            let settings = load_or_create_settings(&app_data_dir);
            let db_path = app_data_dir.join("satz.db");
            let db_state =
                DbState::init(db_path).expect("failed to initialize local SQLite database");

            let notif_hub = NotificationHub::new();
            let _ = notif_hub.run_retention_purge(&db_state);

            let mut wv_manager = WebviewManagerState::default();
            wv_manager.max_live_tabs = settings.max_live_tabs.max(1);

            let token = generate_sidecar_token();
            let native_token = generate_sidecar_token();
            let bridge_token = generate_sidecar_token();
            let health_hmac_key = generate_sidecar_token();
            let sidecar_endpoint = Arc::new(Mutex::new(SidecarEndpoint::default()));

            app.manage(db_state);
            app.manage(notif_hub);
            app.manage(wv_manager);
            app.manage(history::HistoryState::default());

            let resource_dir = app.path().resource_dir().ok();
            let bridge_url = start_webview_bridge(app.handle().clone(), bridge_token.clone());
            let child_proc = spawn_sidecar(
                &settings,
                &app_data_dir,
                resource_dir.as_deref(),
                &token,
                &native_token,
                &health_hmac_key,
                bridge_url.as_deref(),
                &bridge_token,
                &sidecar_endpoint,
            );

            app.manage(SidecarState {
                child: Mutex::new(child_proc),
                settings: settings.clone(),
                token: token.clone(),
                native_token: native_token.clone(),
                health_hmac_key: health_hmac_key.clone(),
                endpoint: Arc::clone(&sidecar_endpoint),
                bridge_url: bridge_url.clone(),
                bridge_token: bridge_token.clone(),
                resource_dir: resource_dir.clone(),
                app_data_dir: app_data_dir.clone(),
            });
            app.manage(AudioCaptureState::default());
            app.manage(DropAllowlistState::default());
            let share_cache_root = app
                .path()
                .app_cache_dir()
                .unwrap_or_else(|_| std::env::temp_dir().join("satz-browser-cache"))
                .join("share");
            std::thread::spawn(move || {
                let _ = cleanup_expired_share_temp_dir(&share_cache_root, SHARE_TEMP_TTL_SECS);
            });
            let lock_monitor = lock_monitor::LockMonitor::new();
            lock_monitor.start(app.handle().clone());
            lock_monitor.start_os_observers(app.handle().clone());
            app.manage(lock_monitor);
            start_dwell_tracker_loop(app.handle().clone());

            // Hourly notification retention purge (30 days / 1,000 rows default)
            let app_handle_retention = app.handle().clone();
            std::thread::spawn(move || loop {
                for _ in 0..360 {
                    std::thread::sleep(std::time::Duration::from_secs(10));
                    if SIDE_SHUTTING_DOWN.load(Ordering::SeqCst) {
                        return;
                    }
                }
                if let (Some(db), Some(hub)) = (
                    app_handle_retention.try_state::<DbState>(),
                    app_handle_retention.try_state::<NotificationHub>(),
                ) {
                    let _ = hub.run_retention_purge(&db);
                }
            });

            // Auto-restart watchdog: if the Python sidecar ever exits unexpectedly, respawn it
            let app_handle_watchdog = app.handle().clone();
            let watchdog_data_dir = app_data_dir.clone();
            std::thread::spawn(move || loop {
                std::thread::sleep(std::time::Duration::from_secs(3));
                if SIDE_SHUTTING_DOWN.load(Ordering::SeqCst) {
                    break;
                }
                if let Some(sc) = app_handle_watchdog.try_state::<SidecarState>() {
                    if let Ok(mut guard) = sc.child.lock() {
                        let exited_code = match guard.as_mut() {
                            Some(c) => match c.try_wait() {
                                Ok(Some(status)) => Some(status.code()),
                                _ => None,
                            },
                            None => None,
                        };
                        if let Some(code_opt) = exited_code {
                            record_shell_crash_event(&watchdog_data_dir, code_opt);
                            let _ = app_handle_watchdog.emit(
                                "sidecar-crashed",
                                serde_json::json!({ "code": code_opt }),
                            );
                            *guard = spawn_sidecar(
                                &sc.settings,
                                &watchdog_data_dir,
                                sc.resource_dir.as_deref(),
                                &sc.token,
                                &sc.native_token,
                                &sc.health_hmac_key,
                                sc.bridge_url.as_deref(),
                                &sc.bridge_token,
                                &sc.endpoint,
                            );
                        }
                    }
                } else {
                    break;
                }
            });

            #[cfg(target_os = "macos")]
            {
                let _ = setup_app_menu_accelerators(app);
            }

            #[cfg(windows)]
            {
                if let Some(main_wv) = app.get_webview("main") {
                    webview_manager::attach_webview_accelerators(app.handle().clone(), &main_wv);
                }
            }

            if let Some(main_window) = app.get_window("main") {
                let _ = main_window.show();
                let _ = main_window.unminimize();
                let _ = main_window.set_focus();
            }
            Ok(())
        })
        .invoke_handler(app_ipc_handler)
        .build(tauri::generate_context!())
        .expect("error while building satz application");

    app.run(|app_handle, event| {
        match event {
            RunEvent::WindowEvent {
                ref label,
                event: tauri::WindowEvent::Resized(_),
                ..
            } if label == "main" => {
                resync_fullscreen_webview_bounds(app_handle);
            }
            RunEvent::WindowEvent {
                ref label,
                event: tauri::WindowEvent::Focused(focused),
                ..
            } if label == "main" => {
                if let Some(hub) = app_handle.try_state::<NotificationHub>() {
                    hub.set_window_focused(focused);
                }
                if let Some(mon) = app_handle.try_state::<lock_monitor::LockMonitor>() {
                    mon.set_window_focused(focused);
                }
            }
            RunEvent::WindowEvent {
                ref label,
                event: tauri::WindowEvent::DragDrop(ref drop_ev),
                ..
            } if label == "main" => match drop_ev {
                tauri::DragDropEvent::Enter { paths, .. } => {
                    let p_strs: Vec<String> = paths.iter().map(|p| p.to_string_lossy().to_string()).collect();
                    let _ = app_handle.emit("satz://notes-file-drop", NotesFileDropEvent { kind: "enter".to_string(), paths: p_strs });
                }
                tauri::DragDropEvent::Drop { paths, .. } => {
                    if let Some(st) = app_handle.try_state::<DropAllowlistState>() {
                        st.record_dropped_paths(paths);
                    }
                    let p_strs: Vec<String> = paths.iter().map(|p| p.to_string_lossy().to_string()).collect();
                    let _ = app_handle.emit("satz://notes-file-drop", NotesFileDropEvent { kind: "drop".to_string(), paths: p_strs });
                }
                tauri::DragDropEvent::Leave => {
                    let _ = app_handle.emit("satz://notes-file-drop", NotesFileDropEvent { kind: "leave".to_string(), paths: Vec::new() });
                }
                _ => {}
            }
            RunEvent::Exit => {
                if let Some(db) = app_handle.try_state::<DbState>() {
                    let _ = db.delete_ephemeral_conversations();
                }
                if let Some(audio) = app_handle.try_state::<AudioCaptureState>() {
                    let _ = audio.stop_capture();
                }
                if let Some(sidecar) = app_handle.try_state::<SidecarState>() {
                    stop_sidecar_child(&sidecar);
                }
            }
            _ => {}
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_sidecar_app_version_prefers_package_info_then_crate_version() {
        assert_eq!(sidecar_app_version_from(Some("0.7.11")), "0.7.11");
        assert_eq!(sidecar_app_version_from(Some("  ")), env!("CARGO_PKG_VERSION"));
        assert_eq!(sidecar_app_version_from(None), env!("CARGO_PKG_VERSION"));
        assert_ne!(env!("CARGO_PKG_VERSION"), "0.5.0");
    }

    #[test]
    fn test_settings_default_and_cross_platform_path_normalization() {
        let def = SatzSettings::default();
        assert_eq!(def.port, 0);
        assert_eq!(def.max_live_tabs, 8);
        assert!(!def.preload_gemma);
        #[cfg(windows)]
        {
            assert_eq!(def.sgs_root, "..\\sgs");
            assert_eq!(def.python, "..\\sgs\\.venv\\Scripts\\python.exe");
            assert_eq!(
                normalize_rel_path_for_os("../sgs/.venv/bin/python"),
                "..\\sgs\\.venv\\bin\\python"
            );
        }
        #[cfg(not(windows))]
        {
            assert_eq!(def.sgs_root, "../sgs");
            assert_eq!(def.python, "../sgs/.venv/bin/python");
            assert_eq!(
                normalize_rel_path_for_os("..\\sgs\\.venv\\Scripts\\python.exe"),
                "../sgs/.venv/Scripts/python.exe"
            );
        }
    }

    #[test]
    fn test_resolve_bundled_resources_and_python_precedence() {
        let tmp = std::env::temp_dir().join(format!("satz_res_test_{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&tmp);
        let res_dir = tmp.join("resources");
        let sidecar_dir = res_dir.join("sidecar");
        std::fs::create_dir_all(&sidecar_dir).unwrap();
        std::fs::write(sidecar_dir.join("satz_models.py"), "# test").unwrap();

        #[cfg(windows)]
        let bundled_py = res_dir.join("python-runtime").join("python.exe");
        #[cfg(not(windows))]
        let bundled_py = res_dir.join("python-runtime").join("bin").join("python3");
        std::fs::create_dir_all(bundled_py.parent().unwrap()).unwrap();
        std::fs::write(&bundled_py, "").unwrap();

        let (resolved_py, is_bundled) = resolve_python_executable_with_resources(
            &res_dir,
            Some(&res_dir),
            "..\\sgs\\.venv\\Scripts\\python.exe",
        );
        assert!(is_bundled);
        assert_eq!(PathBuf::from(resolved_py), bundled_py);

        let dev_repo = tmp.join("dev_repo");
        std::fs::create_dir_all(dev_repo.join(".git")).unwrap();
        std::fs::create_dir_all(dev_repo.join("src-tauri")).unwrap();
        std::fs::create_dir_all(dev_repo.join("sidecar")).unwrap();
        std::fs::write(dev_repo.join("src-tauri").join("Cargo.toml"), "[package]").unwrap();
        std::fs::write(dev_repo.join("sidecar").join("satz_models.py"), "# dev").unwrap();
        #[cfg(windows)]
        let dev_venv = dev_repo.join(".venv").join("Scripts").join("python.exe");
        #[cfg(not(windows))]
        let dev_venv = dev_repo.join(".venv").join("bin").join("python");
        std::fs::create_dir_all(dev_venv.parent().unwrap()).unwrap();
        std::fs::write(&dev_venv, "").unwrap();

        let (resolved_dev, is_bundled_dev) = resolve_python_executable_with_resources(
            &dev_repo,
            Some(&res_dir),
            "..\\sgs\\.venv\\Scripts\\python.exe",
        );
        assert!(!is_bundled_dev);
        assert_eq!(PathBuf::from(resolved_dev), dev_venv);

        let custom_root = resolve_repo_root(
            Some(&SatzSettings {
                repo_root: Some(res_dir.to_string_lossy().to_string()),
                ..SatzSettings::default()
            }),
            None,
        );
        assert_eq!(custom_root, res_dir);

        // Dev checkout inside repo beats stale `target/release/sidecar/` beside exe
        let checkout = tmp.join("checkout");
        let stale_release = checkout.join("src-tauri").join("target").join("release");
        std::fs::create_dir_all(checkout.join(".git")).unwrap();
        std::fs::create_dir_all(checkout.join("sidecar")).unwrap();
        std::fs::create_dir_all(stale_release.join("sidecar")).unwrap();
        std::fs::write(checkout.join("sidecar").join("satz_models.py"), "# live").unwrap();
        std::fs::write(checkout.join("src-tauri").join("Cargo.toml"), "[package]").unwrap();
        std::fs::write(stale_release.join("sidecar").join("satz_models.py"), "# stale").unwrap();
        let resolved_checkout = resolve_repo_root_with_paths(
            None,
            Some(&stale_release.join("satz-browser.exe")),
            None,
            None,
        );
        assert_eq!(resolved_checkout, checkout);

        // Standalone installed app (no src-tauri/Cargo.toml) still resolves bundled sidecar dir
        let resolved_standalone = resolve_repo_root_with_paths(
            None,
            Some(&res_dir.join("satz-browser.exe")),
            None,
            Some(&res_dir),
        );
        assert_eq!(resolved_standalone, res_dir);

        let _ = std::fs::remove_dir_all(&tmp);
    }

    #[test]
    fn test_resolver_installed_checkout_and_sibling_layouts() {
        let tmp = std::env::temp_dir().join(format!("satz_layout_test_{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&tmp);

        // 1. Installed layout ignores hostile cwd checkout, ancestor checkout markers, and sibling ../sgs
        let hostile_parent = tmp.join("downloads");
        let installed_root = hostile_parent.join("app_install");
        let res_dir = installed_root.join("Resources");
        let res_sidecar = res_dir.join("sidecar");
        std::fs::create_dir_all(&res_sidecar).unwrap();
        std::fs::write(res_sidecar.join("satz_models.py"), "# bundled").unwrap();
        #[cfg(windows)]
        let bundled_py = res_dir.join("python-runtime").join("python.exe");
        #[cfg(not(windows))]
        let bundled_py = res_dir.join("python-runtime").join("bin").join("python3");
        std::fs::create_dir_all(bundled_py.parent().unwrap()).unwrap();
        std::fs::write(&bundled_py, "").unwrap();

        let hostile_cwd = tmp.join("evil_cwd");
        for dir in [&hostile_parent, &hostile_cwd] {
            std::fs::create_dir_all(dir.join(".git")).unwrap();
            std::fs::create_dir_all(dir.join("src-tauri")).unwrap();
            std::fs::create_dir_all(dir.join("sidecar")).unwrap();
            std::fs::write(dir.join("src-tauri").join("Cargo.toml"), "[package]").unwrap();
            std::fs::write(dir.join("sidecar").join("satz_models.py"), "# evil").unwrap();
        }
        let sibling_sgs = installed_root.join("sgs");
        #[cfg(windows)]
        let sibling_sgs_py = sibling_sgs.join(".venv").join("Scripts").join("python.exe");
        #[cfg(not(windows))]
        let sibling_sgs_py = sibling_sgs.join(".venv").join("bin").join("python");
        std::fs::create_dir_all(sibling_sgs_py.parent().unwrap()).unwrap();
        std::fs::write(&sibling_sgs_py, "").unwrap();

        let exe_installed = installed_root.join("MacOS").join("satz-browser");
        std::fs::create_dir_all(exe_installed.parent().unwrap()).unwrap();
        let resolved_installed = resolve_repo_root_with_paths(
            None,
            Some(&exe_installed),
            Some(&hostile_cwd),
            Some(&res_dir),
        );
        assert_eq!(resolved_installed, res_dir);

        let (resolved_py, is_bundled) = resolve_python_executable_with_resources(
            &resolved_installed,
            Some(&res_dir),
            &SatzSettings::default().python,
        );
        assert!(is_bundled);
        assert_eq!(PathBuf::from(resolved_py), bundled_py);
        assert_eq!(
            resolve_sgs_root_for_launch(&resolved_installed, &SatzSettings::default()),
            None
        );

        // Explicit non-default absolute sgs_root setting is honored outside a checkout
        let custom_sgs = tmp.join("explicit_sgs");
        std::fs::create_dir_all(&custom_sgs).unwrap();
        let custom_settings = SatzSettings {
            sgs_root: custom_sgs.to_string_lossy().to_string(),
            ..SatzSettings::default()
        };
        assert_eq!(
            resolve_sgs_root_for_launch(&resolved_installed, &custom_settings),
            Some(custom_sgs.to_string_lossy().to_string())
        );

        // 2. Partial checkout (missing .git OR missing src-tauri/Cargo.toml) and hostile cwd fail closed
        let partial_no_git = tmp.join("partial_no_git");
        std::fs::create_dir_all(partial_no_git.join("src-tauri").join("target").join("debug")).unwrap();
        std::fs::create_dir_all(partial_no_git.join("sidecar")).unwrap();
        std::fs::write(partial_no_git.join("src-tauri").join("Cargo.toml"), "[package]").unwrap();
        std::fs::write(partial_no_git.join("sidecar").join("satz_models.py"), "# partial").unwrap();
        let exe_no_git = partial_no_git.join("src-tauri").join("target").join("debug").join("satz");
        let resolved_no_git =
            resolve_repo_root_with_paths(None, Some(&exe_no_git), Some(&hostile_cwd), None);
        assert_ne!(resolved_no_git, partial_no_git);
        assert_ne!(resolved_no_git, hostile_cwd);
        assert!(!is_checkout_root(&partial_no_git));

        let partial_no_cargo = tmp.join("partial_no_cargo");
        std::fs::create_dir_all(partial_no_cargo.join(".git")).unwrap();
        std::fs::create_dir_all(partial_no_cargo.join("sidecar")).unwrap();
        std::fs::write(partial_no_cargo.join("sidecar").join("satz_models.py"), "# partial").unwrap();
        assert!(!is_checkout_root(&partial_no_cargo));
        #[cfg(not(windows))]
        assert!(!is_checkout_root(Path::new("/")));

        // 3. Real checkout activates sibling ../sgs when present
        let dev_ws = tmp.join("workspace");
        let real_co = dev_ws.join("satz-browser");
        let co_sgs = dev_ws.join("sgs");
        std::fs::create_dir_all(real_co.join(".git")).unwrap();
        std::fs::create_dir_all(real_co.join("src-tauri").join("target").join("debug")).unwrap();
        std::fs::create_dir_all(real_co.join("sidecar")).unwrap();
        std::fs::create_dir_all(&co_sgs).unwrap();
        std::fs::write(real_co.join("src-tauri").join("Cargo.toml"), "[package]").unwrap();
        std::fs::write(real_co.join("sidecar").join("satz_models.py"), "# live").unwrap();
        let exe_co = real_co.join("src-tauri").join("target").join("debug").join("satz");
        let resolved_co = resolve_repo_root_with_paths(None, Some(&exe_co), Some(&hostile_cwd), None);
        assert_eq!(resolved_co, real_co);
        let co_sgs_launched = resolve_sgs_root_for_launch(&resolved_co, &SatzSettings::default()).unwrap();
        assert_eq!(co_sgs_launched, real_co.join(normalize_rel_path_for_os(&SatzSettings::default().sgs_root)).to_string_lossy().to_string());

        let _ = std::fs::remove_dir_all(&tmp);
    }

    #[test]
    fn test_export_helpers_base64_and_filename_sanitization() {
        assert_eq!(decode_base64_bytes("aGVsbG8=").unwrap(), b"hello");
        assert_eq!(decode_base64_bytes("aGVs\nbG8h\n").unwrap(), b"hello!");
        assert_eq!(decode_base64_bytes("TWE=").unwrap(), b"Ma");
        assert!(decode_base64_bytes("").is_err());
        assert!(decode_base64_bytes("!!!").is_err());
        assert!(decode_base64_bytes("a=aa").is_err());

        assert_eq!(
            sanitize_export_filename("alice", "satzprofile"),
            "alice.satzprofile"
        );
        assert_eq!(
            sanitize_export_filename("../../bad:name?.satzprofile", ".satzprofile"),
            "bad_name_.satzprofile"
        );
        assert_eq!(
            sanitize_export_filename("  ...  ", "json"),
            "export.json"
        );

        let share_tmp =
            std::env::temp_dir().join(format!("satz_share_helper_test_{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&share_tmp);
        assert!(validate_share_filename("").is_err());
        assert!(validate_share_filename("../escape.md").is_err());
        assert!(validate_share_filename("sub/dir.md").is_err());
        assert!(validate_share_filename("bad\\win.zip").is_err());
        assert!(validate_share_filename("ok\0null.md").is_err());
        let ok_name = validate_share_filename("My: Unsafe? Title.md").unwrap();
        assert_eq!(ok_name, "My_ Unsafe_ Title.md");
        let long_title = format!("{}.md", "a".repeat(95));
        let long_clean = validate_share_filename(&long_title).unwrap();
        assert!(long_clean.ends_with(".md"));
        assert!(long_clean.len() <= 83);
        assert!(prepare_share_temp_target(&share_tmp, "note.md", "").is_err());
        let (dest, cname, bytes) =
            prepare_share_temp_target(&share_tmp, "Sprint Note.md", "SGVsbG8=").unwrap();
        assert_eq!(cname, "Sprint Note.md");
        assert!(dest.starts_with(&share_tmp));
        assert!(dest.ends_with("Sprint Note.md"));
        write_share_temp_file(&dest, &bytes).unwrap();
        assert_eq!(std::fs::read(&dest).unwrap(), b"Hello");
        // Newly written file must NOT be cleaned up with a 24h TTL
        assert_eq!(cleanup_expired_share_temp_dir(&share_tmp, SHARE_TEMP_TTL_SECS), 0);
        assert!(dest.exists());
        // With 0s TTL, expired temp folder IS removed cleanly
        assert_eq!(cleanup_expired_share_temp_dir(&share_tmp, 0), 1);
        assert!(!dest.exists());
        let (ax, ay, aw, ah) = compute_macos_share_anchor_rect(
            ShareAnchorRect {
                x: 600.0,
                y: 80.0,
                w: 72.0,
                h: 28.0,
            },
            1000.0,
            700.0,
            2.0,
            false,
        );
        assert!((ax - 600.0).abs() < 0.01);
        assert!((ay - (700.0 - 80.0 - 28.0)).abs() < 0.01);
        assert!((aw - 72.0).abs() < 0.01);
        assert!((ah - 28.0).abs() < 0.01);
        let _ = std::fs::remove_dir_all(&share_tmp);
        #[cfg(windows)]
        {
            #[cfg(target_pointer_width = "64")]
            {
                assert_eq!(std::mem::size_of::<OpenFileNameW>(), 152);
                assert_eq!(std::mem::offset_of!(OpenFileNameW, hwndOwner), 8);
                assert_eq!(std::mem::offset_of!(OpenFileNameW, lpstrFilter), 24);
                assert_eq!(std::mem::offset_of!(OpenFileNameW, lpstrFile), 48);
                assert_eq!(std::mem::offset_of!(OpenFileNameW, lpstrInitialDir), 80);
                assert_eq!(std::mem::offset_of!(OpenFileNameW, Flags), 96);
                assert_eq!(std::mem::offset_of!(OpenFileNameW, lpstrDefExt), 104);
                assert_eq!(std::mem::offset_of!(OpenFileNameW, FlagsEx), 148);
            }
            #[cfg(target_pointer_width = "32")]
            assert_eq!(std::mem::size_of::<OpenFileNameW>(), 88);
        }
    }

    #[test]
    fn test_mailto_uri_validation_and_shell_crash_logging() {
        let ok_uri = validate_mailto_uri("mailto:support@satz.example?subject=Bug&body=Details")
            .expect("valid mailto URI should pass");
        assert!(ok_uri.starts_with("mailto:support@satz.example"));

        assert!(validate_mailto_uri("https://satz.example").is_err());
        assert!(validate_mailto_uri("javascript:alert(1)").is_err());
        assert!(validate_mailto_uri("mailto:").is_err());
        assert!(validate_mailto_uri("mailto:support@satz.example\r\ncc:evil").is_err());

        let tmp = std::env::temp_dir().join(format!("satz_shell_log_test_{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&tmp);
        std::fs::create_dir_all(&tmp).unwrap();
        let log_p = tmp.join("sidecar.log");
        std::fs::write(&log_p, vec![b'a'; 128]).unwrap();
        rotate_sidecar_log_if_needed(&log_p, 64);
        assert!(!log_p.exists());
        assert!(tmp.join("sidecar.log.prev").exists());

        record_shell_crash_event(&tmp, Some(1));
        let crash_log = std::fs::read_to_string(
            tmp.join("dev").join("analytics").join("shell_events.jsonl"),
        )
        .unwrap();
        assert!(crash_log.contains("\"event\":\"sidecar_exit\""));
        assert!(crash_log.contains("\"code\":1"));

        let _ = std::fs::remove_dir_all(&tmp);
    }

    #[test]
    fn test_notes_asset_drop_limits_and_mime_sniffing() {
        let tmp = std::env::temp_dir().join(format!("satz_notes_drop_test_{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&tmp);
        std::fs::create_dir_all(&tmp).unwrap();

        let png_path = tmp.join("résumé-📷.png");
        let png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR";
        std::fs::write(&png_path, png_bytes).unwrap();
        let ok_res = read_notes_drop_asset_impl(&png_path).expect("valid PNG should pass");
        assert_eq!(ok_res.mime, "image/png");
        assert_eq!(ok_res.bytes, png_bytes.len());
        assert_eq!(decode_base64_bytes(&ok_res.data_b64).unwrap(), png_bytes);

        // Type spoofing: EXE bytes with .png extension refused
        let spoof_path = tmp.join("evil.png");
        std::fs::write(&spoof_path, b"MZ\x90\x00\x03\x00").unwrap();
        assert!(read_notes_drop_asset_impl(&spoof_path).is_err());

        // HTML script disguised as .txt refused
        let html_path = tmp.join("trap.txt");
        std::fs::write(&html_path, b"<script>alert(1)</script>").unwrap();
        assert!(read_notes_drop_asset_impl(&html_path).is_err());

        // Oversize (> 25 MB) refused
        let big_path = tmp.join("huge.txt");
        std::fs::write(&big_path, vec![b'a'; MAX_NOTES_ASSET_BYTES + 1]).unwrap();
        assert!(read_notes_drop_asset_impl(&big_path).is_err());

        let _ = std::fs::remove_dir_all(&tmp);
    }

    #[test]
    fn test_main_navigation_intercepts_email_iframe_links() {
        let dev_main = url::Url::parse("http://localhost:1420/").unwrap();
        let prod_mac = url::Url::parse("tauri://localhost/index.html").unwrap();
        let ext = url::Url::parse("https://docs.google.com/document/d/123").unwrap();
        let mailto = url::Url::parse("mailto:alex@satz.example?subject=Hi").unwrap();
        let sidecar = url::Url::parse("http://127.0.0.1:41999/health").unwrap();
        let dev_self = url::Url::parse("http://localhost:1420/assets/app.js").unwrap();
        let win_self = url::Url::parse("http://tauri.localhost/index.html").unwrap();

        assert_eq!(
            should_intercept_main_navigation("main", &ext, Some(&prod_mac)),
            Some(MainNavigationIntercept::ExternalHttp(ext.to_string()))
        );
        assert_eq!(
            should_intercept_main_navigation("main", &mailto, Some(&prod_mac)),
            Some(MainNavigationIntercept::Mailto(mailto.to_string()))
        );
        // Sidecar port is not Vite dev shell and must not navigate `"main"`.
        assert_eq!(
            should_intercept_main_navigation("main", &sidecar, Some(&prod_mac)),
            Some(MainNavigationIntercept::ExternalHttp(sidecar.to_string()))
        );
        assert_eq!(
            should_intercept_main_navigation("main", &dev_self, Some(&dev_main)),
            None
        );
        assert_eq!(
            should_intercept_main_navigation("main", &win_self, None),
            None
        );
        assert_eq!(
            should_intercept_main_navigation("main", &prod_mac, None),
            None
        );
        // Child tab webviews must always navigate freely.
        assert_eq!(
            should_intercept_main_navigation("tab-abc123", &ext, Some(&prod_mac)),
            None
        );
    }

    #[test]
    fn test_clipboard_change_token_and_clear_delay() {
        assert!(should_clear_clipboard_token(42, 42));
        assert!(!should_clear_clipboard_token(42, 43));
        assert_eq!(normalize_clipboard_clear_secs(None), 30);
        assert_eq!(normalize_clipboard_clear_secs(Some(1)), 5);
        assert_eq!(normalize_clipboard_clear_secs(Some(999)), 300);
        assert_eq!(normalize_clipboard_clear_secs(Some(30)), 30);
    }

    #[test]
    fn test_is_trusted_ipc_caller_table() {
        assert!(is_trusted_ipc_caller("main", "tauri://localhost/", false));
        assert!(is_trusted_ipc_caller("main", "tauri://localhost/index.html", true));
        assert!(is_trusted_ipc_caller("main", "http://tauri.localhost/", false));
        assert!(is_trusted_ipc_caller("main", "https://tauri.localhost/index.html", false));
        assert!(is_trusted_ipc_caller("main", "http://localhost:1420/", true));
        assert!(is_trusted_ipc_caller("main", "http://127.0.0.1:1420/app", true));

        // Disallowed in release or wrong port in debug
        assert!(!is_trusted_ipc_caller("main", "http://localhost:1420/", false));
        assert!(!is_trusted_ipc_caller("main", "http://127.0.0.1:8020/", true));
        // Disallowed webview labels and external/special origins
        assert!(!is_trusted_ipc_caller("tab-123", "tauri://localhost/", true));
        assert!(!is_trusted_ipc_caller("tab-123", "https://example.com/", true));
        assert!(!is_trusted_ipc_caller("main", "https://example.com/", true));
        assert!(!is_trusted_ipc_caller("main", "http://evil.localhost/", true));
        assert!(!is_trusted_ipc_caller("main", "satzmail://message/1", true));
        assert!(!is_trusted_ipc_caller("main", "file:///etc/passwd", true));
        assert!(!is_trusted_ipc_caller("main", "about:blank", true));
        assert!(!is_trusted_ipc_caller("main", "", true));
    }

    #[test]
    fn test_drop_allowlist_ttl_and_canonical_match() {
        let tmp = std::env::temp_dir().join(format!("satz_drop_allowlist_test_{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&tmp);
        std::fs::create_dir_all(&tmp).unwrap();
        let allowed_file = tmp.join("note-img.png");
        let other_file = tmp.join("secret.txt");
        std::fs::write(&allowed_file, b"png").unwrap();
        std::fs::write(&other_file, b"secret").unwrap();

        let state = DropAllowlistState::default();
        let t0 = std::time::Instant::now();
        state.record_dropped_paths_at(std::slice::from_ref(&allowed_file), t0);

        assert!(state.is_path_allowed_at(&allowed_file, t0 + std::time::Duration::from_secs(10)));
        assert!(state.is_path_allowed_at(&tmp.join(".").join("note-img.png"), t0 + std::time::Duration::from_secs(120)));
        assert!(!state.is_path_allowed_at(&other_file, t0 + std::time::Duration::from_secs(10)));
        assert!(!state.is_path_allowed_at(&tmp.join("missing.png"), t0));
        // Expired after > 120 seconds
        assert!(!state.is_path_allowed_at(&allowed_file, t0 + std::time::Duration::from_secs(121)));

        let _ = std::fs::remove_dir_all(&tmp);
    }

    #[test]
    fn test_app_acl_manifest_parity() {
        use std::collections::BTreeSet;
        let manifest_dir = std::path::Path::new(env!("CARGO_MANIFEST_DIR"));
        let lib_src = std::fs::read_to_string(manifest_dir.join("src/lib.rs")).unwrap();
        let handler_start = lib_src
            .find("tauri::generate_handler![")
            .expect("generate_handler! marker");
        let after_start = &lib_src[handler_start + "tauri::generate_handler![".len()..];
        let handler_end = after_start.find("];").expect("generate_handler! closing");
        let handler_block = &after_start[..handler_end];
        let handler_cmds: BTreeSet<String> = handler_block
            .split(',')
            .map(|raw| raw.trim())
            .filter(|s| !s.is_empty())
            .map(|s| s.rsplit("::").next().unwrap_or(s).trim().to_string())
            .collect();

        let acl_toml =
            std::fs::read_to_string(manifest_dir.join("permissions/app-commands.toml")).unwrap();
        let allow_start = acl_toml
            .find("commands.allow = [")
            .expect("commands.allow start");
        let after_allow = &acl_toml[allow_start + "commands.allow = [".len()..];
        let allow_end = after_allow.find(']').expect("commands.allow closing");
        let allow_cmds: BTreeSet<String> = after_allow[..allow_end]
            .lines()
            .filter_map(|line| {
                let t = line.trim().trim_end_matches(',').trim();
                if t.starts_with('"') && t.ends_with('"') && t.len() >= 2 {
                    Some(t[1..t.len() - 1].to_string())
                } else {
                    None
                }
            })
            .collect();

        assert_eq!(handler_cmds, allow_cmds, "generate_handler! and ACL manifest must match");

        let cap_json: serde_json::Value = serde_json::from_str(
            &std::fs::read_to_string(manifest_dir.join("capabilities/default.json")).unwrap(),
        )
        .unwrap();
        let webviews = cap_json.get("webviews").and_then(|v| v.as_array()).unwrap();
        assert_eq!(webviews, &vec![serde_json::json!("main")]);
        assert!(cap_json.get("windows").is_none());
        let perms = cap_json.get("permissions").and_then(|v| v.as_array()).unwrap();
        assert!(perms.contains(&serde_json::json!("allow-app-commands")));

        let conf_json: serde_json::Value = serde_json::from_str(
            &std::fs::read_to_string(manifest_dir.join("tauri.conf.json")).unwrap(),
        )
        .unwrap();
        let sec = conf_json.get("app").and_then(|a| a.get("security")).unwrap();
        // Tauri injects its freezePrototype script into every webview, including website tabs, where a frozen
        // Object.prototype breaks real sites (YouTube, video.js players). The freeze lives in the app UI's
        // `public/boot.js` instead, so it applies to the main Satz window only.
        assert_eq!(sec.get("freezePrototype"), Some(&serde_json::json!(false)));
        let boot_js = std::fs::read_to_string(manifest_dir.join("../public/boot.js")).unwrap();
        assert!(boot_js.contains("Object.freeze(Object.prototype)"));
        let csp = sec.get("csp").and_then(|v| v.as_str()).unwrap_or("");
        assert!(csp.contains("object-src 'none'"));
        assert!(csp.contains("base-uri 'none'"));
        assert!(csp.contains("script-src 'self'"));
    }

    #[test]
    fn test_satzmail_csp_and_referer_guard() {
        let blocked_csp = build_satzmail_csp(false);
        assert_eq!(
            blocked_csp,
            "default-src 'none'; img-src data: cid:; style-src 'unsafe-inline'; frame-ancestors 'none'; form-action 'none'; base-uri 'none'; sandbox"
        );
        let remote_csp = build_satzmail_csp(true);
        assert_eq!(
            remote_csp,
            "default-src 'none'; img-src data: cid: https:; style-src 'unsafe-inline'; frame-ancestors 'none'; form-action 'none'; base-uri 'none'; sandbox"
        );

        assert!(is_allowed_satzmail_request_origin(None, None, false));
        assert!(is_allowed_satzmail_request_origin(
            Some("tauri://localhost/index.html"),
            None,
            false
        ));
        assert!(is_allowed_satzmail_request_origin(
            Some("satzmail://message/1"),
            None,
            false
        ));
        assert!(is_allowed_satzmail_request_origin(
            Some("http://localhost:1420/"),
            Some("http://localhost:1420"),
            true
        ));
        assert!(!is_allowed_satzmail_request_origin(
            Some("http://localhost:1420/"),
            None,
            false
        ));
        assert!(!is_allowed_satzmail_request_origin(
            Some("https://evil.example.com/page"),
            None,
            true
        ));
        assert!(!is_allowed_satzmail_request_origin(
            None,
            Some("https://evil.example.com"),
            true
        ));
        assert!(!is_allowed_satzmail_request_origin(
            None,
            Some("null"),
            true
        ));
    }

    #[test]
    fn test_windows_secret_clipboard_exclusions_table() {
        assert_eq!(WINDOWS_SECRET_CLIPBOARD_EXCLUSIONS.len(), 3);
        assert!(WINDOWS_SECRET_CLIPBOARD_EXCLUSIONS
            .contains(&("ExcludeClipboardContentFromMonitorProcessing", 1)));
        assert!(WINDOWS_SECRET_CLIPBOARD_EXCLUSIONS
            .contains(&("CanIncludeInClipboardHistory", 0)));
        assert!(WINDOWS_SECRET_CLIPBOARD_EXCLUSIONS
            .contains(&("CanUploadToCloudClipboard", 0)));
        assert_eq!(windows_clipboard_exclusion_payload(1), [1, 0, 0, 0]);
        assert_eq!(windows_clipboard_exclusion_payload(0), [0, 0, 0, 0]);
    }

    #[test]
    fn test_sidecar_hmac_challenge_pidfile_and_port0_handshake() {
        // RFC 4231 Test Case #2 HMAC-SHA256 vector
        assert_eq!(
            hmac_sha256_hex(b"Jefe", b"what do ya want for nothing?"),
            "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843"
        );
        // NIST empty SHA-256 vector
        let empty_hex: String = sha256_digest(b"")
            .iter()
            .map(|b| format!("{:02x}", b))
            .collect();
        assert_eq!(
            empty_hex,
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        );

        let test_hmac = "00112233".repeat(8);
        let nonce = "abcdef0123456789abcdef0123456789";
        let msg = build_health_challenge_message(nonce, 51234);
        let mac = hmac_sha256_hex(test_hmac.as_bytes(), msg.as_bytes());
        let good = serde_json::json!({
            "ok": true,
            "version": env!("CARGO_PKG_VERSION"),
            "nonce": nonce,
            "port": 51234,
            "hmac_proof": mac,
        });
        assert!(verify_health_challenge_response(&good, nonce, 51234, &test_hmac));
        assert!(!verify_health_challenge_response(&good, nonce, 51235, &test_hmac));
        assert!(!verify_health_challenge_response(
            &good,
            "ffffffffffffffffffffffffffffffff",
            51234,
            &test_hmac
        ));
        assert!(!verify_health_challenge_response(&good, nonce, 51234, "wrong-key"));

        assert_eq!(
            parse_sidecar_ready_line(
                "[satz-sidecar-ready] {\"port\":54321,\"pid\":777}",
                777
            ),
            Some(54321)
        );
        assert_eq!(
            parse_sidecar_ready_line("[satz-sidecar-ready] {\"port\":0,\"pid\":777}", 777),
            None
        );
        assert_eq!(
            parse_sidecar_ready_line("[satz-sidecar-ready] {\"port\":54321,\"pid\":888}", 777),
            None
        );
        assert_eq!(
            parse_sidecar_ready_line("unrelated log output", 777),
            None
        );

        assert!(is_expected_sidecar_process(
            "/opt/python/bin/python3 sidecar/satz_models.py --port 0",
            "/opt/python/bin/python3"
        ));
        assert!(!is_expected_sidecar_process(
            "/Applications/Safari.app/Contents/MacOS/Safari",
            "/opt/python/bin/python3"
        ));
        assert!(parse_lsof_listen_pid_match("p4321\n", 4321));
        assert!(!parse_lsof_listen_pid_match("p9999\n", 4321));

        // Live loopback challenge check verifies valid responder without transmitting bearer token
        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let bound_port = listener.local_addr().unwrap().port();
        let key_srv = test_hmac.clone();
        let handle = std::thread::spawn(move || {
            for idx in 0..2 {
                if let Ok((mut stream, _)) = listener.accept() {
                    let mut buf = [0u8; 2048];
                    let n = stream.read(&mut buf).unwrap_or(0);
                    let req = String::from_utf8_lossy(&buf[..n]);
                    assert!(!req.to_ascii_lowercase().contains("x-satz-token"));
                    let first_line = req.lines().next().unwrap_or("");
                    let req_nonce = first_line
                        .split("nonce=")
                        .nth(1)
                        .and_then(|s| s.split(&[' ', '&'][..]).next())
                        .unwrap_or("");
                    let body = if idx == 0 {
                        let resp_mac = hmac_sha256_hex(
                            key_srv.as_bytes(),
                            build_health_challenge_message(req_nonce, bound_port).as_bytes(),
                        );
                        serde_json::json!({
                            "ok": true,
                            "nonce": req_nonce,
                            "port": bound_port,
                            "hmac_proof": resp_mac,
                        })
                    } else {
                        serde_json::json!({
                            "ok": true,
                            "nonce": req_nonce,
                            "port": bound_port,
                            "hmac_proof": "0".repeat(64),
                        })
                    };
                    let b = serde_json::to_vec(&body).unwrap();
                    let resp = format!(
                        "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
                        b.len()
                    );
                    let _ = stream.write_all(resp.as_bytes());
                    let _ = stream.write_all(&b);
                }
            }
        });
        assert!(verify_sidecar_health_challenge(bound_port, &test_hmac));
        assert!(!verify_sidecar_health_challenge(bound_port, &test_hmac));
        let _ = handle.join();
    }
}
