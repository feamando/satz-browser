pub mod audio_capture;
pub mod db;
pub mod device_auth;
pub mod webview_manager;

use audio_capture::{AudioCapabilities, AudioCaptureStartResult, AudioCaptureState};
use db::{
    BookmarkItem, BrowserTab, ChatMessage, Conversation, ConversationDetail, DbState,
};
use serde::{Deserialize, Serialize};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;

static SIDE_SHUTTING_DOWN: AtomicBool = AtomicBool::new(false);
#[cfg(target_os = "macos")]
use tauri::menu::{MenuBuilder, MenuItemBuilder, SubmenuBuilder};
use tauri::{AppHandle, Emitter, Manager, RunEvent, State};
use webview_manager::{
    apply_tab_translation_segments_impl, autofill_tab_credentials_impl,
    capture_open_tabs_for_conversation, clip_active_tab_article_impl, close_tab_webview,
    control_tab_webview_impl, extract_tab_translation_dom_impl, focus_webview_impl,
    get_audio_state_snapshot, navigate_and_capture_tab_impl, navigate_tab_webview_impl,
    resync_fullscreen_webview_bounds, run_tab_action_impl, run_tab_unsubscribe_actor_impl,
    start_webview_bridge, sync_tab_webviews_impl, AudioStateChangedPayload, TabActionPayload,
    TabBoundsSpec, WebviewManagerState,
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
            port: 8020,
            max_live_tabs: 8,
            preload_gemma: false,
            bookmark_interval_minutes: 30,
            repo_root: None,
        }
    }
}

pub struct SidecarState {
    pub child: Mutex<Option<Child>>,
    pub settings: SatzSettings,
    pub token: String,
    pub base_url: String,
    pub bridge_url: Option<String>,
    pub bridge_token: String,
    pub resource_dir: Option<PathBuf>,
}

fn stop_sidecar_child(sidecar: &SidecarState) {
    SIDE_SHUTTING_DOWN.store(true, Ordering::SeqCst);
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

#[derive(Debug, Clone, Serialize)]
pub struct SidecarConfigResponse {
    pub base_url: String,
    pub token: String,
}

#[tauri::command]
fn get_sidecar_config(sidecar: State<'_, SidecarState>) -> SidecarConfigResponse {
    SidecarConfigResponse {
        base_url: sidecar.base_url.clone(),
        token: sidecar.token.clone(),
    }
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
    audio.start_capture(
        app,
        sidecar.base_url.clone(),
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
fn list_conversations(db: State<'_, DbState>) -> Result<Vec<Conversation>, String> {
    db.list_conversations().map_err(|e| e.to_string())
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
) -> Result<Conversation, String> {
    db.create_conversation(&title, origin.as_deref().unwrap_or("chat"))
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
    conversation_id: String,
    url: String,
    title: Option<String>,
    kind: Option<String>,
) -> Result<BrowserTab, String> {
    let (tab, _src) = db
        .open_tab_with_kind(&conversation_id, &url, title.as_deref(), kind.as_deref())
        .map_err(|e| e.to_string())?;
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
    db.close_tab(&tab_id).map_err(|e| e.to_string())?;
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
    tab_id: String,
    url: String,
) -> Result<BrowserTab, String> {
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
) -> Result<BrowserTab, String> {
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
async fn control_tab(app: AppHandle, tab_id: String, action: String) -> Result<(), String> {
    control_tab_webview_impl(&app, &tab_id, &action)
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
) -> Result<bool, String> {
    autofill_tab_credentials_impl(&app, &tab_id, auto_submit)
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
fn read_notes_drop_asset(path: String) -> Result<NotesDropAssetPayload, String> {
    read_notes_drop_asset_impl(Path::new(&path))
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

fn find_sidecar_ancestor(path: &Path, require_checkout: bool) -> Option<PathBuf> {
    for anc in path.ancestors() {
        if anc.join("sidecar").join("satz_models.py").exists()
            && (!require_checkout || anc.join("src-tauri").join("Cargo.toml").exists())
        {
            return Some(anc.to_path_buf());
        }
    }
    None
}

pub fn resolve_repo_root_with_paths(
    settings: Option<&SatzSettings>,
    exe_path: Option<&Path>,
    cwd_path: Option<&Path>,
    resource_dir: Option<&Path>,
) -> PathBuf {
    if let Some(cfg) = settings {
        if let Some(ref custom_root) = cfg.repo_root {
            let p = PathBuf::from(custom_root);
            if p.join("sidecar").join("satz_models.py").exists() {
                return p;
            }
        }
    }
    // Prefer an active dev git checkout over leftover bundled `sidecar/` inside `target/release/`.
    if let Some(exe) = exe_path {
        if let Some(found) = find_sidecar_ancestor(exe, true) {
            return found;
        }
    }
    if let Some(cwd) = cwd_path {
        if let Some(found) = find_sidecar_ancestor(cwd, true) {
            return found;
        }
    }
    if let Some(exe) = exe_path {
        if let Some(found) = find_sidecar_ancestor(exe, false) {
            return found;
        }
    }
    if let Some(cwd) = cwd_path {
        if let Some(found) = find_sidecar_ancestor(cwd, false) {
            return found;
        }
    }
    if let Some(res_dir) = resource_dir {
        if res_dir.join("sidecar").join("satz_models.py").exists() {
            return res_dir.to_path_buf();
        }
        let nested_staged = res_dir.join("target").join("staged-resources");
        if nested_staged.join("sidecar").join("satz_models.py").exists() {
            return nested_staged;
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

pub fn resolve_python_executable_with_resources(
    repo_root: &Path,
    resource_dir: Option<&Path>,
    configured_python: &str,
) -> (String, bool) {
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
    if let Some(res_dir) = resource_dir {
        if let Some(bundled) = find_bundled_python_in_root(res_dir) {
            return (bundled.to_string_lossy().to_string(), true);
        }
    }
    if let Some(bundled) = find_bundled_python_in_root(repo_root) {
        return (bundled.to_string_lossy().to_string(), true);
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

fn kill_stale_sidecar_on_port(port: u16) {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x08000000;
        if let Ok(output) = Command::new("netstat")
            .args(["-ano", "-p", "TCP"])
            .creation_flags(CREATE_NO_WINDOW)
            .output()
        {
            let text = String::from_utf8_lossy(&output.stdout);
            let needle = format!("127.0.0.1:{}", port);
            for line in text.lines() {
                if line.contains(&needle) && line.contains("LISTENING") {
                    if let Some(pid_str) = line.split_whitespace().last() {
                        if let Ok(pid) = pid_str.parse::<u32>() {
                            if pid > 0 && pid != std::process::id() {
                                let _ = Command::new("taskkill")
                                    .args(["/F", "/T", "/PID", &pid.to_string()])
                                    .creation_flags(CREATE_NO_WINDOW)
                                    .output();
                            }
                        }
                    }
                }
            }
        }
    }
    #[cfg(not(windows))]
    {
        let _ = Command::new("lsof")
            .args(["-ti", &format!("tcp:{}", port)])
            .output()
            .and_then(|out| {
                let s = String::from_utf8_lossy(&out.stdout);
                for pid_str in s.split_whitespace() {
                    let _ = Command::new("kill").args(["-9", pid_str]).output();
                }
                Ok(())
            });
    }
}

fn spawn_sidecar(
    settings: &SatzSettings,
    app_data_dir: &PathBuf,
    resource_dir: Option<&Path>,
    token: &str,
    bridge_url: Option<&str>,
    bridge_token: &str,
) -> Option<Child> {
    if SIDE_SHUTTING_DOWN.load(Ordering::SeqCst) {
        return None;
    }
    let repo_root = resolve_repo_root(Some(settings), resource_dir);
    let script_path = repo_root.join("sidecar").join("satz_models.py");
    if !script_path.exists() {
        return None;
    }

    kill_stale_sidecar_on_port(settings.port);

    let (python_bin, is_bundled_py) =
        resolve_python_executable_with_resources(&repo_root, resource_dir, &settings.python);

    let normalized_sgs = normalize_rel_path_for_os(&settings.sgs_root);
    let sgs_candidate = repo_root.join(&normalized_sgs);
    let sgs_root_str = if sgs_candidate.exists() {
        sgs_candidate.to_string_lossy().to_string()
    } else {
        normalized_sgs
    };

    let store_path = app_data_dir.join("planck_store.sqlite");

    let mut cmd = Command::new(python_bin);
    cmd.env("SATZ_SIDECAR_TOKEN", token)
        .env("PYTHONUNBUFFERED", "1")
        .env("PYTHONIOENCODING", "utf-8")
        .env("HF_HUB_DISABLE_PROGRESS_BARS", "1")
        .env("TQDM_DISABLE", "1");
    if is_bundled_py {
        cmd.env("PYTHONNOUSERSITE", "1").env("PYTHONUTF8", "1");
    }
    if let Some(b_url) = bridge_url {
        cmd.env("SATZ_WEBVIEW_BRIDGE_URL", b_url)
            .env("SATZ_WEBVIEW_BRIDGE_TOKEN", bridge_token);
    }
    cmd.arg(&script_path)
        .arg("--sgs-root")
        .arg(sgs_root_str)
        .arg("--gemma-path")
        .arg(&settings.gemma_path)
        .arg("--port")
        .arg(settings.port.to_string())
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
    let stdout_cfg = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(&log_path)
        .map(Stdio::from)
        .unwrap_or_else(|_| Stdio::null());
    let stderr_cfg = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(&log_path)
        .map(Stdio::from)
        .unwrap_or_else(|_| Stdio::null());

    cmd.current_dir(&repo_root)
        .stdin(Stdio::null())
        .stdout(stdout_cfg)
        .stderr(stderr_cfg);

    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x08000000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }

    cmd.spawn().ok()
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
            let _ = app_handle.emit("menu-shortcut", ev_id);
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
        (sc.settings.port, sc.token.clone())
    } else {
        (8020, String::new())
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
                        let csp = parsed
                            .get("csp")
                            .and_then(|v| v.as_str())
                            .unwrap_or(&default_csp)
                            .to_string();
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

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    #[cfg(windows)]
    ensure_default_desktop_on_windows();

    let app = tauri::Builder::default()
        .plugin(tauri_plugin_updater::Builder::new().build())
        .plugin(tauri_plugin_process::init())
        .register_uri_scheme_protocol("satzmail", |ctx, request| {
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

            let (csp, html_body) = fetch_satzmail_from_sidecar(ctx.app_handle(), msg_id);
            tauri::http::Response::builder()
                .status(200)
                .header("Content-Type", "text/html; charset=utf-8")
                .header("Content-Security-Policy", csp)
                .body(html_body.into_bytes())
                .unwrap()
        })
        .setup(|app| {
            let app_data_dir = app
                .path()
                .app_data_dir()
                .unwrap_or_else(|_| std::env::temp_dir().join("satz-browser"));
            let _ = std::fs::create_dir_all(&app_data_dir);

            let settings = load_or_create_settings(&app_data_dir);
            let db_path = app_data_dir.join("satz.db");
            let db_state =
                DbState::init(db_path).expect("failed to initialize local SQLite database");

            let mut wv_manager = WebviewManagerState::default();
            wv_manager.max_live_tabs = settings.max_live_tabs.max(1);

            let token = generate_sidecar_token();
            let bridge_token = generate_sidecar_token();
            let base_url = format!("http://127.0.0.1:{}", settings.port);

            app.manage(db_state);
            app.manage(wv_manager);

            let resource_dir = app.path().resource_dir().ok();
            let bridge_url = start_webview_bridge(app.handle().clone(), bridge_token.clone());
            let child_proc = spawn_sidecar(
                &settings,
                &app_data_dir,
                resource_dir.as_deref(),
                &token,
                bridge_url.as_deref(),
                &bridge_token,
            );

            app.manage(SidecarState {
                child: Mutex::new(child_proc),
                settings: settings.clone(),
                token: token.clone(),
                base_url,
                bridge_url: bridge_url.clone(),
                bridge_token: bridge_token.clone(),
                resource_dir: resource_dir.clone(),
            });
            app.manage(AudioCaptureState::default());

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
                                sc.bridge_url.as_deref(),
                                &sc.bridge_token,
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
        .invoke_handler(tauri::generate_handler![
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
            control_tab,
            focus_webview,
            sync_tab_webviews,
            capture_open_tabs,
            set_conversation_summary,
            autofill_tab_credentials,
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
        ])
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
                event: tauri::WindowEvent::DragDrop(ref drop_ev),
                ..
            } if label == "main" => match drop_ev {
                tauri::DragDropEvent::Enter { paths, .. } => {
                    let p_strs: Vec<String> = paths.iter().map(|p| p.to_string_lossy().to_string()).collect();
                    let _ = app_handle.emit("satz://notes-file-drop", NotesFileDropEvent { kind: "enter".to_string(), paths: p_strs });
                }
                tauri::DragDropEvent::Drop { paths, .. } => {
                    let p_strs: Vec<String> = paths.iter().map(|p| p.to_string_lossy().to_string()).collect();
                    let _ = app_handle.emit("satz://notes-file-drop", NotesFileDropEvent { kind: "drop".to_string(), paths: p_strs });
                }
                tauri::DragDropEvent::Leave => {
                    let _ = app_handle.emit("satz://notes-file-drop", NotesFileDropEvent { kind: "leave".to_string(), paths: Vec::new() });
                }
                _ => {}
            }
            RunEvent::Exit => {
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
    fn test_settings_default_and_cross_platform_path_normalization() {
        let def = SatzSettings::default();
        assert_eq!(def.port, 8020);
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
}
