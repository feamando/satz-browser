use crate::db::{
    epoch_micros_to_rfc3339, gen_notification_id, now_epoch_micros_monotonic, now_rfc3339_utc,
    rfc3339_to_epoch_secs, BrowserTab, DbState, NotificationListResponse, NotificationRow,
    NotificationSettings, SitePermissionRow,
};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, HashMap, HashSet};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;
use tauri::{AppHandle, Emitter, Manager};
use url::Url;

pub const NOTIF_TITLE_MAX_CHARS: usize = 120;
pub const NOTIF_BODY_MAX_CHARS: usize = 300;
pub const NOTIF_TAG_MAX_CHARS: usize = 128;
pub const NOTIF_RETENTION_MAX_ROWS: usize = 1000;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct NotificationAddedPayload {
    pub item: NotificationRow,
    pub unread_count: i64,
    pub show_banner: bool,
    pub is_replacement: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct NotificationActivateResult {
    pub ok: bool,
    pub item: Option<NotificationRow>,
    pub conversation_id: Option<String>,
    pub tab_id: Option<String>,
    pub reopened_tab: Option<BrowserTab>,
    pub conversation_missing: bool,
    pub page_url: String,
    pub source_kind: String,
    pub source_id: String,
    pub unread_count: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct NotificationIngestInput {
    pub source_kind: String, // "web" | "mail" | "system"
    pub source_id: String,
    pub native_origin: Option<String>,
    pub conversation_id: Option<String>,
    pub tab_id: Option<String>,
    pub page_url: String,
    pub profile_id: Option<String>,
    pub title: String,
    pub body: String,
    pub tag: String,
    pub require_interaction: bool,
    pub silent: bool,
    pub is_tab_fullscreen: bool,
    pub is_window_focused: bool,
    pub is_same_origin_frame: bool,
    pub page_notif_id: Option<String>,
}

impl Default for NotificationIngestInput {
    fn default() -> Self {
        Self {
            source_kind: "web".to_string(),
            source_id: String::new(),
            native_origin: None,
            conversation_id: None,
            tab_id: None,
            page_url: String::new(),
            profile_id: None,
            title: String::new(),
            body: String::new(),
            tag: String::new(),
            require_interaction: false,
            silent: false,
            is_tab_fullscreen: false,
            is_window_focused: false,
            is_same_origin_frame: true,
            page_notif_id: None,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub enum IngestOutcome {
    Accepted {
        item: NotificationRow,
        unread_count: i64,
        show_banner: bool,
        show_os: bool,
        is_replacement: bool,
    },
    Dropped {
        reason: String,
    },
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct NotificationTelemetrySnapshot {
    pub shown_by_kind: BTreeMap<String, u64>,
    pub clicked: u64,
    pub dismissed: u64,
    pub dropped_by_reason: BTreeMap<String, u64>,
    pub permission_decisions: BTreeMap<String, u64>,
}

pub trait NotificationEventSink: Send + Sync {
    fn emit_added(&self, payload: &NotificationAddedPayload);
    fn show_os(&self, item: &NotificationRow, settings: &NotificationSettings);
    fn withdraw_os(&self, ids: &[String]);
    fn update_app_badge(&self, unread_count: i64, settings: &NotificationSettings);
}

pub trait NotificationActivator: Send + Sync {
    fn navigate_to_notification(&self, res: &NotificationActivateResult);
    fn notify_page_event(&self, tab_id: &str, notif_id: &str, event_name: &str);
}

pub struct TauriNotificationSink {
    pub app: AppHandle,
}

impl NotificationEventSink for TauriNotificationSink {
    fn emit_added(&self, payload: &NotificationAddedPayload) {
        let _ = self.app.emit("notification-added", payload);
    }

    fn show_os(&self, item: &NotificationRow, settings: &NotificationSettings) {
        os_notifications::show_os_notification(&self.app, item, settings);
    }

    fn withdraw_os(&self, ids: &[String]) {
        os_notifications::withdraw_os_notifications(&self.app, ids);
    }

    fn update_app_badge(&self, unread_count: i64, settings: &NotificationSettings) {
        let Some(window) = self.app.get_window("main") else {
            return;
        };
        let effective = compute_app_badge_count(settings, unread_count);
        #[cfg(target_os = "macos")]
        {
            let _ = window.set_badge_count(effective);
        }
        #[cfg(windows)]
        {
            os_notifications::set_windows_taskbar_badge(&window, effective);
        }
        #[cfg(not(any(target_os = "macos", windows)))]
        {
            let _ = (window, effective);
        }
    }
}

pub struct TauriNotificationActivator {
    pub app: AppHandle,
}

impl NotificationActivator for TauriNotificationActivator {
    fn navigate_to_notification(&self, res: &NotificationActivateResult) {
        if let Some(window) = self.app.get_window("main") {
            let _ = window.unminimize();
            let _ = window.show();
            let _ = window.set_focus();
        }
        let _ = self.app.emit("notification-activated", res);
    }

    fn notify_page_event(&self, tab_id: &str, notif_id: &str, event_name: &str) {
        crate::webview_manager::dispatch_notification_page_event(
            &self.app,
            tab_id,
            notif_id,
            event_name,
        );
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum NotificationPermissionDecision {
    AllowImmediate,
    DenyQuiet,
    DenyQuietNoGesture,
    DeferAndPrompt,
}

pub fn compute_permission_decision(
    feature_enabled: bool,
    master_enabled: bool,
    origin_allowed: bool,
    is_same_origin_frame: bool,
    stored_permission: &str,
    user_initiated: bool,
    session_dismissed: bool,
) -> NotificationPermissionDecision {
    if !feature_enabled || !origin_allowed || !is_same_origin_frame {
        return NotificationPermissionDecision::DenyQuiet;
    }
    match stored_permission.trim().to_ascii_lowercase().as_str() {
        "allow" => NotificationPermissionDecision::AllowImmediate,
        "block" => NotificationPermissionDecision::DenyQuiet,
        _ => {
            if !master_enabled {
                NotificationPermissionDecision::DenyQuiet
            } else if session_dismissed || !user_initiated {
                NotificationPermissionDecision::DenyQuietNoGesture
            } else {
                NotificationPermissionDecision::DeferAndPrompt
            }
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PendingPermissionRequest {
    pub request_id: String,
    pub tab_id: String,
    pub origin: String,
    pub host: String,
    pub frame_token: Option<String>,
    pub nonce: Option<String>,
    pub user_initiated: bool,
    pub source_platform: String,
}

#[derive(Default)]
struct NotificationRateLimiter {
    web_hits_ms: HashMap<String, Vec<u64>>,
    internal_dedupe_ms: HashMap<String, u64>,
}

impl NotificationRateLimiter {
    fn check_and_record_web(&mut self, origin: &str, now_ms: u64) -> Result<(), &'static str> {
        const THREE_SECS_MS: u64 = 3_000;
        const ONE_MIN_MS: u64 = 60_000;
        const ONE_DAY_MS: u64 = 86_400_000;

        let entries = self.web_hits_ms.entry(origin.to_string()).or_default();
        entries.retain(|&ts| now_ms.saturating_sub(ts) < ONE_DAY_MS);

        if entries.iter().any(|&ts| now_ms.saturating_sub(ts) < THREE_SECS_MS) {
            return Err("rate_limit_3s");
        }
        let per_min = entries
            .iter()
            .filter(|&&ts| now_ms.saturating_sub(ts) < ONE_MIN_MS)
            .count();
        if per_min >= 10 {
            return Err("rate_limit_1m");
        }
        if entries.len() >= 50 {
            return Err("rate_limit_1d");
        }
        entries.push(now_ms);
        Ok(())
    }

    fn check_and_record_internal(&mut self, key: &str, now_ms: u64) -> Result<(), &'static str> {
        const DEDUPE_WINDOW_MS: u64 = 30_000;
        self.internal_dedupe_ms
            .retain(|_, ts| now_ms.saturating_sub(*ts) < DEDUPE_WINDOW_MS);
        if let Some(&prev) = self.internal_dedupe_ms.get(key) {
            if now_ms.saturating_sub(prev) < DEDUPE_WINDOW_MS {
                return Err("internal_deduped");
            }
        }
        self.internal_dedupe_ms.insert(key.to_string(), now_ms);
        Ok(())
    }
}

pub struct NotificationHub {
    feature_enabled: AtomicBool,
    window_focused: AtomicBool,
    app_locked: AtomicBool,
    os_hint_emitted: AtomicBool,
    active_profile_id: Mutex<Option<String>>,
    rate_limiter: Mutex<NotificationRateLimiter>,
    metrics: Mutex<NotificationTelemetrySnapshot>,
    db_to_page_notif: Mutex<HashMap<String, (String, String)>>, // db_notif_id -> (tab_id, page_notif_id)
    pending_perms: Mutex<HashMap<String, PendingPermissionRequest>>,
    session_dismissed_perms: Mutex<HashSet<(String, String)>>, // (tab_id, origin)
    active_handles: Mutex<HashMap<String, String>>,          // db_notif_id -> tab_id
}

pub fn should_show_os_notification(
    settings: &NotificationSettings,
    is_window_focused: bool,
    is_tab_fullscreen: bool,
    silent: bool,
    now_secs: i64,
) -> bool {
    settings.master_enabled
        && settings.os_enabled
        && !is_dnd_active(settings, now_secs)
        && !is_tab_fullscreen
        && !silent
        && !is_window_focused
}

pub fn compute_app_badge_count(settings: &NotificationSettings, unread_count: i64) -> Option<i64> {
    if settings.badge_enabled && unread_count > 0 {
        Some(unread_count)
    } else {
        None
    }
}

pub fn build_win_toast_tag(notif_id: &str) -> String {
    // Deterministic 16-hex-char tag fits WinRT ToastNotification.Tag limits cleanly.
    let mut h1: u64 = 0xcbf2_9ce4_8422_2325;
    for b in notif_id.as_bytes() {
        h1 ^= *b as u64;
        h1 = h1.wrapping_mul(0x0100_0000_01b3);
    }
    format!("{:016x}", h1)
}

pub fn xml_escape_attr_or_text(raw: &str) -> String {
    let mut out = String::with_capacity(raw.len());
    for ch in raw.chars() {
        match ch {
            '&' => out.push_str("&amp;"),
            '<' => out.push_str("&lt;"),
            '>' => out.push_str("&gt;"),
            '"' => out.push_str("&quot;"),
            '\'' => out.push_str("&apos;"),
            c if c.is_control() && c != '\n' && c != '\r' && c != '\t' => {}
            c => out.push(c),
        }
    }
    out
}

pub fn build_win_toast_xml(title: &str, body: &str) -> String {
    let esc_title = xml_escape_attr_or_text(title);
    let esc_body = xml_escape_attr_or_text(body);
    if esc_body.is_empty() {
        format!(
            "<toast><visual><binding template=\"ToastGeneric\"><text>{}</text></binding></visual><audio silent=\"true\"/></toast>",
            esc_title
        )
    } else {
        format!(
            "<toast><visual><binding template=\"ToastGeneric\"><text>{}</text><text>{}</text></binding></visual><audio silent=\"true\"/></toast>",
            esc_title, esc_body
        )
    }
}

mod os_notifications {
    use super::*;

    pub(crate) fn maybe_emit_os_hint_once(app: &AppHandle, settings: &NotificationSettings, reason: &str) {
        if settings.os_permission_hint_dismissed {
            return;
        }
        if let Some(hub) = app.try_state::<NotificationHub>() {
            if hub.mark_os_hint_emitted() {
                let _ = app.emit(
                    "notification-os-permission-hint",
                    serde_json::json!({ "reason": reason }),
                );
            }
        }
    }

    #[cfg(target_os = "macos")]
    #[link(name = "UserNotifications", kind = "framework")]
    extern "C" {}

    #[cfg(target_os = "macos")]
    mod macos_un {
        use super::*;
        use block2::RcBlock;
        use objc2::rc::Retained;
        use objc2::runtime::{AnyClass, AnyObject};
        use objc2::msg_send;
        use objc2_foundation::{NSArray, NSBundle, NSError, NSString};
        use std::cell::RefCell;
        use std::sync::{Once, OnceLock};

        static APP_HANDLE: OnceLock<AppHandle> = OnceLock::new();
        static DELEGATE_INIT: Once = Once::new();
        static AUTH_REQUESTED: Once = Once::new();

        thread_local! {
            static DELEGATE_HOLDER: RefCell<Option<Retained<SatzUNDelegate>>> = const { RefCell::new(None) };
        }

        pub(crate) fn macos_has_app_bundle() -> bool {
            let bundle = NSBundle::mainBundle();
            let has_id = bundle.bundleIdentifier().is_some();
            let path = bundle.bundlePath().to_string();
            has_id && path.ends_with(".app")
        }

        use objc2_foundation::NSObjectProtocol as SatzUNNSObjectProtocol;

        objc2::define_class!(
            #[unsafe(super(objc2::runtime::NSObject))]
            #[name = "SatzUNDelegate"]
            #[thread_kind = objc2::MainThreadOnly]
            struct SatzUNDelegate;

            unsafe impl SatzUNNSObjectProtocol for SatzUNDelegate {}

            impl SatzUNDelegate {
                #[unsafe(method(userNotificationCenter:didReceiveNotificationResponse:withCompletionHandler:))]
                fn did_receive_response(
                    &self,
                    _center: *mut AnyObject,
                    response: *mut AnyObject,
                    completion_handler: Option<&block2::DynBlock<dyn Fn()>>,
                ) {
                    if !response.is_null() {
                        unsafe {
                            let notification: *mut AnyObject = msg_send![response, notification];
                            if !notification.is_null() {
                                let request: *mut AnyObject = msg_send![notification, request];
                                if !request.is_null() {
                                    let ident: Option<Retained<NSString>> = msg_send![request, identifier];
                                    if let (Some(id_ns), Some(app)) = (ident, APP_HANDLE.get().cloned()) {
                                        let notif_id = id_ns.to_string();
                                        if !notif_id.is_empty() {
                                            std::thread::spawn(move || {
                                                if let (Some(hub), Some(db)) = (
                                                    app.try_state::<NotificationHub>(),
                                                    app.try_state::<DbState>(),
                                                ) {
                                                    let sink = TauriNotificationSink { app: app.clone() };
                                                    let activator = TauriNotificationActivator { app: app.clone() };
                                                    let _ = hub.activate_with_adapters(&db, &notif_id, &sink, &activator);
                                                }
                                            });
                                        }
                                    }
                                }
                            }
                        }
                    }
                    if let Some(cb) = completion_handler {
                        cb.call(());
                    }
                }

                #[unsafe(method(userNotificationCenter:willPresentNotification:withCompletionHandler:))]
                fn will_present(
                    &self,
                    _center: *mut AnyObject,
                    _notification: *mut AnyObject,
                    completion_handler: Option<&block2::DynBlock<dyn Fn(usize)>>,
                ) {
                    if let Some(cb) = completion_handler {
                        // Present Banner | List (16 | 8 = 24) without Sound if delivered while active.
                        cb.call((24usize,));
                    }
                }
            }
        );

        unsafe fn ensure_delegate_and_auth(app: &AppHandle, settings: &NotificationSettings) -> Option<*mut AnyObject> {
            let cls = AnyClass::get(c"UNUserNotificationCenter")?;
            let center: *mut AnyObject = msg_send![cls, currentNotificationCenter];
            if center.is_null() {
                return None;
            }
            let _ = APP_HANDLE.set(app.clone());
            let app_auth = app.clone();
            let settings_c = settings.clone();

            DELEGATE_INIT.call_once(|| {
                let app_d = app.clone();
                let center_addr = center as usize;
                let _ = app.run_on_main_thread(move || {
                    if let Some(mtm) = objc2_foundation::MainThreadMarker::new() {
                        let alloc = mtm.alloc::<SatzUNDelegate>();
                        let del: Retained<SatzUNDelegate> = msg_send![alloc, init];
                        let ctr = center_addr as *mut AnyObject;
                        let _: () = msg_send![ctr, setDelegate: &*del];
                        DELEGATE_HOLDER.with(|slot| *slot.borrow_mut() = Some(del));
                    }
                    let _ = app_d;
                });
            });

            AUTH_REQUESTED.call_once(|| {
                // UNAuthorizationOptionAlert (4) | UNAuthorizationOptionBadge (1) = 5; never request sound.
                let blk = RcBlock::new(move |granted: objc2::runtime::Bool, _err: *mut NSError| {
                    if !granted.as_bool() {
                        maybe_emit_os_hint_once(&app_auth, &settings_c, "os_denied");
                    }
                });
                let opts: usize = 5;
                let _: () = msg_send![center, requestAuthorizationWithOptions: opts, completionHandler: &*blk];
            });

            Some(center)
        }

        pub(crate) fn show(app: &AppHandle, item: &NotificationRow, settings: &NotificationSettings) {
            if !macos_has_app_bundle() {
                maybe_emit_os_hint_once(app, settings, "unbundled");
                return;
            }
            unsafe {
                let Some(center) = ensure_delegate_and_auth(app, settings) else {
                    maybe_emit_os_hint_once(app, settings, "unsupported");
                    return;
                };
                let Some(content_cls) = AnyClass::get(c"UNMutableNotificationContent") else {
                    return;
                };
                let Some(req_cls) = AnyClass::get(c"UNNotificationRequest") else {
                    return;
                };
                let content: Retained<AnyObject> = msg_send![content_cls, new];
                let ns_title = NSString::from_str(&item.title);
                let ns_body = NSString::from_str(&item.body);
                let ns_thread = NSString::from_str(&item.source_kind);
                let _: () = msg_send![&*content, setTitle: &*ns_title];
                if !item.body.is_empty() {
                    let _: () = msg_send![&*content, setBody: &*ns_body];
                }
                let _: () = msg_send![&*content, setThreadIdentifier: &*ns_thread];
                let ns_id = NSString::from_str(&item.id);
                let null_trigger: *mut AnyObject = std::ptr::null_mut();
                let req: Option<Retained<AnyObject>> = msg_send![
                    req_cls,
                    requestWithIdentifier: &*ns_id,
                    content: &*content,
                    trigger: null_trigger
                ];
                if let Some(request) = req {
                    let app_cb = app.clone();
                    let settings_cb = settings.clone();
                    let blk = RcBlock::new(move |err: *mut NSError| {
                        if !err.is_null() {
                            maybe_emit_os_hint_once(&app_cb, &settings_cb, "os_denied");
                        }
                    });
                    let _: () = msg_send![center, addNotificationRequest: &*request, withCompletionHandler: &*blk];
                }
            }
        }

        pub(crate) fn withdraw(ids: &[String]) {
            if ids.is_empty() || !macos_has_app_bundle() {
                return;
            }
            unsafe {
                let Some(cls) = AnyClass::get(c"UNUserNotificationCenter") else {
                    return;
                };
                let center: *mut AnyObject = msg_send![cls, currentNotificationCenter];
                if center.is_null() {
                    return;
                }
                let ns_ids: Vec<Retained<NSString>> = ids.iter().map(|id| NSString::from_str(id)).collect();
                let ns_arr = NSArray::from_retained_slice(&ns_ids);
                let ns_arr_ref: &NSArray<NSString> = &ns_arr;
                let _: () = msg_send![center, removePendingNotificationRequestsWithIdentifiers: ns_arr_ref];
                let _: () = msg_send![center, removeDeliveredNotificationsWithIdentifiers: ns_arr_ref];
            }
        }
    }

    #[cfg(windows)]
    mod win_toast {
        use super::*;
        use windows::core::{IInspectable, HSTRING};
        use windows::Data::Xml::Dom::XmlDocument;
        use windows::Foundation::TypedEventHandler;
        use windows::UI::Notifications::{ToastNotification, ToastNotificationManager};

        const SATZ_AUMI: &str = "com.satz.browser";

        fn create_notifier() -> windows::core::Result<windows::UI::Notifications::ToastNotifier> {
            ToastNotificationManager::CreateToastNotifierWithId(&HSTRING::from(SATZ_AUMI))
                .or_else(|_| ToastNotificationManager::CreateToastNotifier())
        }

        pub(crate) fn show(app: &AppHandle, item: &NotificationRow, settings: &NotificationSettings) {
            let xml_str = build_win_toast_xml(&item.title, &item.body);
            let Ok(doc) = XmlDocument::new() else {
                maybe_emit_os_hint_once(app, settings, "unsupported");
                return;
            };
            if doc.LoadXml(&HSTRING::from(xml_str)).is_err() {
                return;
            }
            let Ok(toast) = ToastNotification::CreateToastNotification(&doc) else {
                maybe_emit_os_hint_once(app, settings, "unsupported");
                return;
            };
            let tag = build_win_toast_tag(&item.id);
            let _ = toast.SetTag(&HSTRING::from(&tag));
            let _ = toast.SetGroup(&HSTRING::from("satz"));

            let app_click = app.clone();
            let notif_id = item.id.clone();
            let handler = TypedEventHandler::<ToastNotification, IInspectable>::new(move |_, _| {
                let app_run = app_click.clone();
                let id_run = notif_id.clone();
                std::thread::spawn(move || {
                    if let (Some(hub), Some(db)) = (
                        app_run.try_state::<NotificationHub>(),
                        app_run.try_state::<DbState>(),
                    ) {
                        let sink = TauriNotificationSink { app: app_run.clone() };
                        let activator = TauriNotificationActivator { app: app_run.clone() };
                        let _ = hub.activate_with_adapters(&db, &id_run, &sink, &activator);
                    }
                });
                Ok(())
            });
            let _ = toast.Activated(&handler);

            if let Ok(notifier) = create_notifier() {
                if notifier.Show(&toast).is_err() {
                    maybe_emit_os_hint_once(app, settings, "os_denied");
                }
            } else {
                maybe_emit_os_hint_once(app, settings, "unsupported");
            }
        }

        pub(crate) fn withdraw(ids: &[String]) {
            let Ok(hist) = ToastNotificationManager::History() else {
                return;
            };
            let group = HSTRING::from("satz");
            let aumi = HSTRING::from(SATZ_AUMI);
            for id in ids {
                let tag = HSTRING::from(build_win_toast_tag(id));
                let _ = hist.RemoveGroupedTagWithId(&tag, &group, &aumi);
                let _ = hist.Remove(&tag);
            }
        }

        pub(crate) fn build_badge_rgba_16x16() -> Vec<u8> {
            let mut rgba = vec![0u8; 16 * 16 * 4];
            let cx = 7.5f32;
            let cy = 7.5f32;
            for y in 0..16 {
                for x in 0..16 {
                    let dx = x as f32 - cx;
                    let dy = y as f32 - cy;
                    let dist = (dx * dx + dy * dy).sqrt();
                    let idx = (y * 16 + x) * 4;
                    if dist <= 5.2 {
                        // Accent teal inner circle (#0EA5E9 / bright cyan-teal badge dot)
                        rgba[idx] = 20;
                        rgba[idx + 1] = 184;
                        rgba[idx + 2] = 166;
                        rgba[idx + 3] = 255;
                    } else if dist <= 6.8 {
                        // High-contrast crisp border
                        rgba[idx] = 255;
                        rgba[idx + 1] = 255;
                        rgba[idx + 2] = 255;
                        rgba[idx + 3] = 255;
                    }
                }
            }
            rgba
        }
    }

    pub(crate) fn show_os_notification(app: &AppHandle, item: &NotificationRow, settings: &NotificationSettings) {
        #[cfg(target_os = "macos")]
        macos_un::show(app, item, settings);
        #[cfg(windows)]
        win_toast::show(app, item, settings);
        #[cfg(not(any(target_os = "macos", windows)))]
        {
            let _ = (app, item, settings);
        }
    }

    pub(crate) fn withdraw_os_notifications(app: &AppHandle, ids: &[String]) {
        let _ = app;
        #[cfg(target_os = "macos")]
        macos_un::withdraw(ids);
        #[cfg(windows)]
        win_toast::withdraw(ids);
        #[cfg(not(any(target_os = "macos", windows)))]
        {
            let _ = ids;
        }
    }

    #[cfg(windows)]
    pub(crate) fn set_windows_taskbar_badge(window: &tauri::Window, count: Option<i64>) {
        if count.is_some() {
            let img = tauri::image::Image::new_owned(win_toast::build_badge_rgba_16x16(), 16, 16);
            let _ = window.set_overlay_icon(Some(img));
        } else {
            let _ = window.set_overlay_icon(None);
        }
    }
}

impl Default for NotificationHub {
    fn default() -> Self {
        Self::new()
    }
}

pub fn is_bidi_or_control(c: char) -> bool {
    if c.is_control() {
        return true;
    }
    matches!(
        c,
        '\u{202A}'..='\u{202E}'
            | '\u{2066}'..='\u{2069}'
            | '\u{200E}'
            | '\u{200F}'
            | '\u{061C}'
    )
}

pub fn sanitize_notification_text(raw: &str, max_chars: usize) -> String {
    let mut out = String::with_capacity(raw.len().min(max_chars));
    let mut last_space = true;
    for ch in raw.chars() {
        let mapped = if ch == '\n' || ch == '\r' || ch == '\t' {
            ' '
        } else if is_bidi_or_control(ch) {
            continue;
        } else {
            ch
        };
        if mapped == ' ' {
            if !last_space {
                out.push(' ');
                last_space = true;
            }
        } else {
            out.push(mapped);
            last_space = false;
        }
        if out.chars().count() >= max_chars {
            break;
        }
    }
    out.trim().chars().take(max_chars).collect()
}

pub fn normalize_notification_origin(raw: &str) -> Option<String> {
    let trimmed = raw.trim();
    if trimmed.is_empty() || trimmed.eq_ignore_ascii_case("null") {
        return None;
    }
    let parsed = Url::parse(trimmed).ok()?;
    let scheme = parsed.scheme().to_ascii_lowercase();
    let host = parsed.host_str()?.trim().trim_end_matches('.').to_ascii_lowercase();
    if host.is_empty() || host.chars().any(|c| c.is_whitespace()) {
        return None;
    }
    let is_https = scheme == "https";
    let is_localhost_http = scheme == "http"
        && (host == "localhost" || host == "127.0.0.1" || host == "[::1]" || host == "::1");
    if !is_https && !is_localhost_http {
        return None;
    }
    let formatted_host = if host.contains(':') && !host.starts_with('[') {
        format!("[{}]", host)
    } else {
        host
    };
    let effective_port = match (scheme.as_str(), parsed.port()) {
        ("https", Some(443)) | ("http", Some(80)) | (_, Some(0)) => None,
        (_, other) => other,
    };
    Some(match effective_port {
        Some(p) => format!("{}://{}:{}", scheme, formatted_host, p),
        None => format!("{}://{}", scheme, formatted_host),
    })
}

pub fn normalize_page_url(raw: &str) -> String {
    let clean = raw.trim();
    if clean.is_empty() {
        return String::new();
    }
    let Ok(parsed) = Url::parse(clean) else {
        return String::new();
    };
    let scheme = parsed.scheme().to_ascii_lowercase();
    if scheme == "https" || scheme == "http" || scheme == "satzmail" {
        parsed.to_string().chars().take(1024).collect()
    } else {
        String::new()
    }
}

pub fn is_dnd_active(settings: &NotificationSettings, now_secs: i64) -> bool {
    if settings.dnd_enabled {
        if let Some(until) = settings.dnd_until.as_deref() {
            if let Some(until_secs) = rfc3339_to_epoch_secs(until) {
                if now_secs < until_secs {
                    return true;
                }
            }
        } else {
            return true;
        }
    }
    if settings.dnd_schedule_enabled {
        let sod_mins = ((now_secs.rem_euclid(86_400)) / 60) as i32;
        if let (Some(start), Some(end)) = (
            parse_hhmm(&settings.dnd_schedule_start),
            parse_hhmm(&settings.dnd_schedule_end),
        ) {
            if start < end {
                return sod_mins >= start && sod_mins < end;
            } else if start > end {
                return sod_mins >= start || sod_mins < end;
            }
        }
    }
    false
}

fn parse_hhmm(raw: &str) -> Option<i32> {
    let (h, m) = raw.trim().split_once(':')?;
    let hh: i32 = h.parse().ok()?;
    let mm: i32 = m.parse().ok()?;
    if (0..=23).contains(&hh) && (0..=59).contains(&mm) {
        Some(hh * 60 + mm)
    } else {
        None
    }
}

impl NotificationHub {
    pub fn new() -> Self {
        Self {
            feature_enabled: AtomicBool::new(true),
            window_focused: AtomicBool::new(true),
            app_locked: AtomicBool::new(false),
            os_hint_emitted: AtomicBool::new(false),
            active_profile_id: Mutex::new(None),
            rate_limiter: Mutex::new(NotificationRateLimiter::default()),
            metrics: Mutex::new(NotificationTelemetrySnapshot::default()),
            db_to_page_notif: Mutex::new(HashMap::new()),
            pending_perms: Mutex::new(HashMap::new()),
            session_dismissed_perms: Mutex::new(HashSet::new()),
            active_handles: Mutex::new(HashMap::new()),
        }
    }

    pub fn set_window_focused(&self, focused: bool) {
        self.window_focused.store(focused, Ordering::Relaxed);
    }

    pub fn is_window_focused(&self) -> bool {
        self.window_focused.load(Ordering::Relaxed)
    }

    pub fn set_app_locked(&self, locked: bool) {
        self.app_locked.store(locked, Ordering::Relaxed);
    }

    pub fn is_app_locked(&self) -> bool {
        self.app_locked.load(Ordering::Relaxed)
    }

    pub fn redact_row_for_locked_os(row: &NotificationRow) -> NotificationRow {
        NotificationRow {
            id: row.id.clone(),
            created_at: row.created_at.clone(),
            source_kind: "system".to_string(),
            source_id: "satz".to_string(),
            origin: String::new(),
            profile_id: row.profile_id.clone(),
            conversation_id: None,
            tab_id: None,
            page_url: String::new(),
            title: "Satz: new notification".to_string(),
            body: String::new(),
            tag: row.tag.clone(),
            require_interaction: row.require_interaction,
            silent: row.silent,
            read_at: row.read_at.clone(),
            dismissed_at: row.dismissed_at.clone(),
            clicked_at: row.clicked_at.clone(),
            removed_at: row.removed_at.clone(),
        }
    }

    pub fn mark_os_hint_emitted(&self) -> bool {
        !self.os_hint_emitted.swap(true, Ordering::Relaxed)
    }

    pub fn is_feature_enabled(&self) -> bool {
        self.feature_enabled.load(Ordering::Relaxed)
    }

    pub fn set_feature_enabled(&self, enabled: bool) {
        self.feature_enabled.store(enabled, Ordering::Relaxed);
    }

    pub fn register_pending_permission(&self, req: PendingPermissionRequest) {
        self.pending_perms
            .lock()
            .unwrap()
            .insert(req.request_id.clone(), req);
    }

    pub fn take_pending_permission(&self, request_id: &str) -> Option<PendingPermissionRequest> {
        self.pending_perms.lock().unwrap().remove(request_id)
    }

    pub fn pending_permission_count_for_tab(&self, tab_id: &str) -> usize {
        self.pending_perms
            .lock()
            .unwrap()
            .values()
            .filter(|r| r.tab_id == tab_id)
            .count()
    }

    pub fn mark_session_dismissed(&self, tab_id: &str, origin: &str) {
        self.session_dismissed_perms
            .lock()
            .unwrap()
            .insert((tab_id.to_string(), origin.to_string()));
    }

    pub fn is_session_dismissed(&self, tab_id: &str, origin: &str) -> bool {
        self.session_dismissed_perms
            .lock()
            .unwrap()
            .contains(&(tab_id.to_string(), origin.to_string()))
    }

    pub fn clear_tab_session_dismissed_except(&self, tab_id: &str, keep_origin: Option<&str>) {
        self.session_dismissed_perms
            .lock()
            .unwrap()
            .retain(|(tid, orig)| tid != tab_id || keep_origin == Some(orig.as_str()));
    }

    pub fn clear_origin_session_dismissed(&self, origin: &str) {
        self.session_dismissed_perms
            .lock()
            .unwrap()
            .retain(|(_, orig)| orig != origin);
    }

    pub fn register_active_handle(&self, db_notif_id: &str, tab_id: &str) {
        self.active_handles
            .lock()
            .unwrap()
            .insert(db_notif_id.to_string(), tab_id.to_string());
    }

    pub fn active_handle_count_for_tab(&self, tab_id: &str) -> usize {
        self.active_handles
            .lock()
            .unwrap()
            .values()
            .filter(|tid| tid.as_str() == tab_id)
            .count()
    }

    pub fn find_db_id_for_page_notif(&self, tab_id: &str, page_notif_id: &str) -> Option<String> {
        self.db_to_page_notif
            .lock()
            .unwrap()
            .iter()
            .find_map(|(db_id, (tid, pid))| {
                if tid == tab_id && pid == page_notif_id {
                    Some(db_id.clone())
                } else {
                    None
                }
            })
    }

    pub fn set_active_profile(&self, profile_id: Option<String>) {
        let clean = profile_id
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty());
        *self.active_profile_id.lock().unwrap() = clean;
    }

    pub fn get_active_profile(&self) -> Option<String> {
        self.active_profile_id.lock().unwrap().clone()
    }

    pub fn telemetry_snapshot(&self) -> NotificationTelemetrySnapshot {
        self.metrics.lock().unwrap().clone()
    }

    pub fn record_permission_decision(&self, decision: &str, gesture: bool) {
        let mut guard = self.metrics.lock().unwrap();
        let key = format!(
            "{}:{}",
            decision.trim().to_ascii_lowercase(),
            if gesture { "gesture" } else { "no_gesture" }
        );
        *guard.permission_decisions.entry(key).or_insert(0) += 1;
    }

    fn record_drop(&self, reason: &str) {
        let mut guard = self.metrics.lock().unwrap();
        *guard
            .dropped_by_reason
            .entry(reason.to_string())
            .or_insert(0) += 1;
    }

    fn record_shown(&self, source_kind: &str) {
        let mut guard = self.metrics.lock().unwrap();
        *guard
            .shown_by_kind
            .entry(source_kind.to_string())
            .or_insert(0) += 1;
    }

    /// Core ingest pipeline. NEVER focuses windows, activates tabs, or switches conversations.
    pub fn ingest_with_clock_and_adapters(
        &self,
        db: &DbState,
        input: NotificationIngestInput,
        now_ms_override: Option<u64>,
        sink: &dyn NotificationEventSink,
        activator: &dyn NotificationActivator,
    ) -> Result<IngestOutcome, String> {
        let kind = input.source_kind.trim().to_ascii_lowercase();
        if !matches!(kind.as_str(), "web" | "mail" | "system") {
            self.record_drop("invalid_kind");
            return Ok(IngestOutcome::Dropped {
                reason: "invalid_kind".to_string(),
            });
        }

        let settings = db.get_notification_settings().map_err(|e| e.to_string())?;
        let now_micros = match now_ms_override {
            Some(ms) => (ms as u128) * 1_000,
            None => now_epoch_micros_monotonic(),
        };
        let now_ms = (now_micros / 1_000) as u64;
        let now_secs = (now_ms / 1_000) as i64;

        let normalized_origin = if kind == "web" {
            if !input.is_same_origin_frame {
                self.record_drop("cross_origin");
                return Ok(IngestOutcome::Dropped {
                    reason: "cross_origin".to_string(),
                });
            }
            let Some(origin) = input
                .native_origin
                .as_deref()
                .and_then(normalize_notification_origin)
            else {
                self.record_drop("invalid_origin");
                return Ok(IngestOutcome::Dropped {
                    reason: "invalid_origin".to_string(),
                });
            };
            let perm = db
                .get_site_permission(&origin, "notifications")
                .map_err(|e| e.to_string())?;
            if perm != "allow" {
                self.record_drop("permission_denied");
                return Ok(IngestOutcome::Dropped {
                    reason: "permission_denied".to_string(),
                });
            }
            if let Err(reason) = self
                .rate_limiter
                .lock()
                .unwrap()
                .check_and_record_web(&origin, now_ms)
            {
                self.record_drop(reason);
                return Ok(IngestOutcome::Dropped {
                    reason: reason.to_string(),
                });
            }
            origin
        } else {
            if kind == "mail" && !settings.mail_enabled {
                self.record_drop("setting_disabled");
                return Ok(IngestOutcome::Dropped {
                    reason: "setting_disabled".to_string(),
                });
            }
            if kind == "system" && !settings.system_enabled {
                self.record_drop("setting_disabled");
                return Ok(IngestOutcome::Dropped {
                    reason: "setting_disabled".to_string(),
                });
            }
            String::new()
        };

        let mut title = sanitize_notification_text(&input.title, NOTIF_TITLE_MAX_CHARS);
        if title.is_empty() {
            if !normalized_origin.is_empty() {
                title = Url::parse(&normalized_origin)
                    .ok()
                    .and_then(|u| u.host_str().map(str::to_string))
                    .unwrap_or_else(|| "Notification".to_string());
            } else {
                title = "Notification".to_string();
            }
        }
        let body = if kind == "mail" && !settings.mail_include_subject {
            String::new()
        } else {
            sanitize_notification_text(&input.body, NOTIF_BODY_MAX_CHARS)
        };
        let tag = sanitize_notification_text(&input.tag, NOTIF_TAG_MAX_CHARS);
        let source_id = sanitize_notification_text(&input.source_id, 96);

        if kind != "web" {
            let dedupe_key = format!("{}|{}|{}|{}", kind, source_id, title, body);
            if let Err(reason) = self
                .rate_limiter
                .lock()
                .unwrap()
                .check_and_record_internal(&dedupe_key, now_ms)
            {
                self.record_drop(reason);
                return Ok(IngestOutcome::Dropped {
                    reason: reason.to_string(),
                });
            }
        }

        let resolved_conv_id = match input
            .conversation_id
            .as_deref()
            .map(str::trim)
            .filter(|s| !s.is_empty())
        {
            Some(cid) => Some(cid.to_string()),
            None => match input
                .tab_id
                .as_deref()
                .map(str::trim)
                .filter(|s| !s.is_empty())
            {
                Some(tid) => db.get_tab_conversation_id(tid).ok().flatten(),
                None => None,
            },
        };

        let profile_id = if kind == "mail" {
            input
                .profile_id
                .as_deref()
                .map(str::trim)
                .filter(|s| !s.is_empty())
                .map(str::to_string)
                .or_else(|| self.get_active_profile())
        } else {
            None
        };

        let created_at = if now_ms_override.is_some() {
            epoch_micros_to_rfc3339(now_micros)
        } else {
            now_rfc3339_utc()
        };

        let candidate = NotificationRow {
            id: gen_notification_id(),
            created_at,
            source_kind: kind.clone(),
            source_id,
            origin: normalized_origin,
            profile_id,
            conversation_id: resolved_conv_id,
            tab_id: input.tab_id.clone(),
            page_url: normalize_page_url(&input.page_url),
            title,
            body,
            tag,
            require_interaction: input.require_interaction,
            silent: input.silent,
            read_at: None,
            dismissed_at: None,
            clicked_at: None,
            removed_at: None,
        };

        let (saved_row, is_replacement) = db
            .insert_or_replace_notification(&candidate)
            .map_err(|e| e.to_string())?;

        if let (Some(tid), Some(page_nid)) = (input.tab_id.as_deref(), input.page_notif_id.as_deref()) {
            self.db_to_page_notif
                .lock()
                .unwrap()
                .insert(saved_row.id.clone(), (tid.to_string(), page_nid.to_string()));
            activator.notify_page_event(tid, page_nid, "show");
        }

        let active_prof = self.get_active_profile();
        let unread_count = db
            .unread_notification_count(active_prof.as_deref())
            .map_err(|e| e.to_string())?;

        let app_locked = self.is_app_locked();
        let dnd_active = is_dnd_active(&settings, now_secs);
        let show_banner = !app_locked
            && settings.master_enabled
            && settings.banners_enabled
            && !dnd_active
            && !input.is_tab_fullscreen;
        let show_os = should_show_os_notification(
            &settings,
            input.is_window_focused,
            input.is_tab_fullscreen,
            input.silent,
            now_secs,
        );

        self.record_shown(&kind);
        sink.emit_added(&NotificationAddedPayload {
            item: saved_row.clone(),
            unread_count,
            show_banner,
            is_replacement,
        });
        sink.update_app_badge(unread_count, &settings);
        if show_os {
            let os_item = if app_locked {
                Self::redact_row_for_locked_os(&saved_row)
            } else {
                saved_row.clone()
            };
            sink.show_os(&os_item, &settings);
        }

        // Note: `activator.navigate_to_notification` is intentionally NEVER called here.
        let _ = activator;

        Ok(IngestOutcome::Accepted {
            item: saved_row,
            unread_count,
            show_banner,
            show_os,
            is_replacement,
        })
    }

    pub fn ingest(
        &self,
        app: &AppHandle,
        db: &DbState,
        input: NotificationIngestInput,
    ) -> Result<IngestOutcome, String> {
        let sink = TauriNotificationSink { app: app.clone() };
        let activator = TauriNotificationActivator { app: app.clone() };
        self.ingest_with_clock_and_adapters(db, input, None, &sink, &activator)
    }

    pub fn list(
        &self,
        db: &DbState,
        cursor: Option<&str>,
        limit: Option<usize>,
        filter: Option<&str>,
    ) -> Result<NotificationListResponse, String> {
        let active_prof = self.get_active_profile();
        let lim = limit.unwrap_or(50).clamp(1, 200);
        let flt = filter.unwrap_or("all");
        let (items, next_cursor, has_more) = db
            .list_notifications(cursor, lim, flt, active_prof.as_deref())
            .map_err(|e| e.to_string())?;
        let unread_count = db
            .unread_notification_count(active_prof.as_deref())
            .map_err(|e| e.to_string())?;
        Ok(NotificationListResponse {
            items,
            next_cursor,
            has_more,
            unread_count,
        })
    }

    pub fn unread_count(&self, db: &DbState) -> Result<i64, String> {
        let active_prof = self.get_active_profile();
        db.unread_notification_count(active_prof.as_deref())
            .map_err(|e| e.to_string())
    }

    pub fn mark_read_with_sink(
        &self,
        db: &DbState,
        ids: Option<&[String]>,
        all: bool,
        sink: &dyn NotificationEventSink,
    ) -> Result<i64, String> {
        let active_prof = self.get_active_profile();
        let affected = db
            .mark_notifications_read(ids, all, active_prof.as_deref())
            .map_err(|e| e.to_string())?;
        if !affected.is_empty() {
            sink.withdraw_os(&affected);
        }
        let unread = db
            .unread_notification_count(active_prof.as_deref())
            .map_err(|e| e.to_string())?;
        let settings = db.get_notification_settings().map_err(|e| e.to_string())?;
        sink.update_app_badge(unread, &settings);
        Ok(unread)
    }

    pub fn dismiss_with_adapters(
        &self,
        db: &DbState,
        id: &str,
        sink: &dyn NotificationEventSink,
        activator: &dyn NotificationActivator,
    ) -> Result<i64, String> {
        if let Some(row) = db.dismiss_notification(id).map_err(|e| e.to_string())? {
            self.metrics.lock().unwrap().dismissed += 1;
            sink.withdraw_os(&[id.to_string()]);
            self.active_handles.lock().unwrap().remove(id);
            if let Some((tid, page_nid)) = self.db_to_page_notif.lock().unwrap().remove(id) {
                activator.notify_page_event(&tid, &page_nid, "close");
            } else if row.source_kind == "web" {
                if let Some(tid) = row.tab_id.as_deref() {
                    activator.notify_page_event(tid, id, "close");
                }
            }
        }
        let active_prof = self.get_active_profile();
        let unread = db
            .unread_notification_count(active_prof.as_deref())
            .map_err(|e| e.to_string())?;
        let settings = db.get_notification_settings().map_err(|e| e.to_string())?;
        sink.update_app_badge(unread, &settings);
        Ok(unread)
    }

    pub fn remove_with_sink(
        &self,
        db: &DbState,
        id: &str,
        sink: &dyn NotificationEventSink,
    ) -> Result<i64, String> {
        if db.remove_notification(id).map_err(|e| e.to_string())? {
            sink.withdraw_os(&[id.to_string()]);
        }
        let active_prof = self.get_active_profile();
        let unread = db
            .unread_notification_count(active_prof.as_deref())
            .map_err(|e| e.to_string())?;
        let settings = db.get_notification_settings().map_err(|e| e.to_string())?;
        sink.update_app_badge(unread, &settings);
        Ok(unread)
    }

    pub fn restore_with_sink(
        &self,
        db: &DbState,
        id: &str,
        sink: &dyn NotificationEventSink,
    ) -> Result<(Option<NotificationRow>, i64), String> {
        let restored = db.restore_notification(id).map_err(|e| e.to_string())?;
        let active_prof = self.get_active_profile();
        let unread = db
            .unread_notification_count(active_prof.as_deref())
            .map_err(|e| e.to_string())?;
        let settings = db.get_notification_settings().map_err(|e| e.to_string())?;
        sink.update_app_badge(unread, &settings);
        Ok((restored, unread))
    }

    pub fn clear_all_with_sink(
        &self,
        db: &DbState,
        sink: &dyn NotificationEventSink,
    ) -> Result<i64, String> {
        let active_prof = self.get_active_profile();
        let ids = db
            .clear_all_notifications(active_prof.as_deref())
            .map_err(|e| e.to_string())?;
        if !ids.is_empty() {
            sink.withdraw_os(&ids);
        }
        let unread = db
            .unread_notification_count(active_prof.as_deref())
            .map_err(|e| e.to_string())?;
        let settings = db.get_notification_settings().map_err(|e| e.to_string())?;
        sink.update_app_badge(unread, &settings);
        Ok(unread)
    }

    pub fn activate_with_adapters(
        &self,
        db: &DbState,
        id: &str,
        sink: &dyn NotificationEventSink,
        activator: &dyn NotificationActivator,
    ) -> Result<NotificationActivateResult, String> {
        let active_prof = self.get_active_profile();
        let outcome = db.activate_notification_db(id).map_err(|e| e.to_string())?;
        let Some((row, reopened_tab, conversation_missing)) = outcome else {
            let unread_count = db
                .unread_notification_count(active_prof.as_deref())
                .map_err(|e| e.to_string())?;
            return Ok(NotificationActivateResult {
                ok: false,
                item: None,
                conversation_id: None,
                tab_id: None,
                reopened_tab: None,
                conversation_missing: true,
                page_url: String::new(),
                source_kind: String::new(),
                source_id: String::new(),
                unread_count,
            });
        };

        self.metrics.lock().unwrap().clicked += 1;
        sink.withdraw_os(&[id.to_string()]);

        if let Some((tid, page_nid)) = self.db_to_page_notif.lock().unwrap().get(id).cloned() {
            activator.notify_page_event(&tid, &page_nid, "click");
        } else if row.source_kind == "web" {
            if let Some(tid) = row.tab_id.as_deref() {
                activator.notify_page_event(tid, id, "click");
            }
        }

        let unread_count = db
            .unread_notification_count(active_prof.as_deref())
            .map_err(|e| e.to_string())?;
        let settings = db.get_notification_settings().map_err(|e| e.to_string())?;
        sink.update_app_badge(unread_count, &settings);

        let res = NotificationActivateResult {
            ok: true,
            conversation_id: row.conversation_id.clone(),
            tab_id: reopened_tab
                .as_ref()
                .map(|t| t.id.clone())
                .or_else(|| row.tab_id.clone()),
            reopened_tab,
            conversation_missing,
            page_url: row.page_url.clone(),
            source_kind: row.source_kind.clone(),
            source_id: row.source_id.clone(),
            item: Some(row),
            unread_count,
        };
        if !res.conversation_missing {
            activator.navigate_to_notification(&res);
        }
        Ok(res)
    }

    pub fn site_permission_get(
        &self,
        db: &DbState,
        origin: &str,
        kind: &str,
    ) -> Result<String, String> {
        let Some(norm) = normalize_notification_origin(origin) else {
            return Err("invalid notification origin".to_string());
        };
        let k = if kind.trim().is_empty() {
            "notifications"
        } else {
            kind.trim()
        };
        db.get_site_permission(&norm, k).map_err(|e| e.to_string())
    }

    pub fn site_permission_set(
        &self,
        db: &DbState,
        origin: &str,
        kind: &str,
        state: &str,
    ) -> Result<SitePermissionRow, String> {
        let Some(norm) = normalize_notification_origin(origin) else {
            return Err("invalid notification origin".to_string());
        };
        let k = if kind.trim().is_empty() {
            "notifications"
        } else {
            kind.trim()
        };
        let row = db
            .set_site_permission(&norm, k, state)
            .map_err(|e| e.to_string())?;
        self.clear_origin_session_dismissed(&norm);
        self.record_permission_decision(&row.state, true);
        Ok(row)
    }

    pub fn site_permission_remove(
        &self,
        db: &DbState,
        origin: &str,
        kind: &str,
    ) -> Result<bool, String> {
        let norm = normalize_notification_origin(origin)
            .unwrap_or_else(|| origin.trim().to_ascii_lowercase());
        let k = if kind.trim().is_empty() {
            "notifications"
        } else {
            kind.trim()
        };
        let removed = db.remove_site_permission(&norm, k).map_err(|e| e.to_string())?;
        self.clear_origin_session_dismissed(&norm);
        Ok(removed)
    }

    pub fn site_permission_list(
        &self,
        db: &DbState,
        kind: &str,
    ) -> Result<Vec<SitePermissionRow>, String> {
        let k = if kind.trim().is_empty() {
            "notifications"
        } else {
            kind.trim()
        };
        db.list_site_permissions(k).map_err(|e| e.to_string())
    }

    pub fn drop_tab_handles(&self, tab_id: &str) {
        self.db_to_page_notif
            .lock()
            .unwrap()
            .retain(|_, (tid, _)| tid != tab_id);
        self.pending_perms
            .lock()
            .unwrap()
            .retain(|_, req| req.tab_id != tab_id);
        self.session_dismissed_perms
            .lock()
            .unwrap()
            .retain(|(tid, _)| tid != tab_id);
        self.active_handles
            .lock()
            .unwrap()
            .retain(|_, tid| tid != tab_id);
    }

    /// Clears document-scoped pending permission prompts and notification handles on navigation,
    /// keeping `session_dismissed_perms` if staying on the same origin.
    pub fn drop_tab_navigation_handles(&self, tab_id: &str, keep_origin: Option<&str>) {
        self.db_to_page_notif
            .lock()
            .unwrap()
            .retain(|_, (tid, _)| tid != tab_id);
        self.pending_perms
            .lock()
            .unwrap()
            .retain(|_, req| req.tab_id != tab_id);
        self.clear_tab_session_dismissed_except(tab_id, keep_origin);
        self.active_handles
            .lock()
            .unwrap()
            .retain(|_, tid| tid != tab_id);
    }

    pub fn run_retention_purge(&self, db: &DbState) -> Result<usize, String> {
        let settings = db.get_notification_settings().map_err(|e| e.to_string())?;
        db.purge_expired_notifications(settings.retention_days, NOTIF_RETENTION_MAX_ROWS)
            .map_err(|e| e.to_string())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use rusqlite::Connection;
    use std::path::PathBuf;
    use std::sync::Arc;

    fn test_db() -> DbState {
        let conn = Connection::open_in_memory().unwrap();
        DbState::init_connection(&conn).unwrap();
        DbState {
            conn: Mutex::new(conn),
            db_path: PathBuf::from(":memory:"),
        }
    }

    #[derive(Default)]
    struct MockSink {
        added: Mutex<Vec<NotificationAddedPayload>>,
        os_shown: Mutex<Vec<NotificationRow>>,
        os_withdrawn: Mutex<Vec<Vec<String>>>,
        badge_updates: Mutex<Vec<Option<i64>>>,
    }

    impl NotificationEventSink for MockSink {
        fn emit_added(&self, payload: &NotificationAddedPayload) {
            self.added.lock().unwrap().push(payload.clone());
        }
        fn show_os(&self, item: &NotificationRow, _settings: &NotificationSettings) {
            self.os_shown.lock().unwrap().push(item.clone());
        }
        fn withdraw_os(&self, ids: &[String]) {
            self.os_withdrawn.lock().unwrap().push(ids.to_vec());
        }
        fn update_app_badge(&self, unread_count: i64, settings: &NotificationSettings) {
            let eff = if settings.badge_enabled && unread_count > 0 {
                Some(unread_count)
            } else {
                None
            };
            self.badge_updates.lock().unwrap().push(eff);
        }
    }

    #[derive(Default)]
    struct MockActivator {
        navigations: Arc<Mutex<Vec<NotificationActivateResult>>>,
        page_events: Arc<Mutex<Vec<(String, String, String)>>>,
    }

    impl NotificationActivator for MockActivator {
        fn navigate_to_notification(&self, res: &NotificationActivateResult) {
            self.navigations.lock().unwrap().push(res.clone());
        }
        fn notify_page_event(&self, tab_id: &str, notif_id: &str, event_name: &str) {
            self.page_events.lock().unwrap().push((
                tab_id.to_string(),
                notif_id.to_string(),
                event_name.to_string(),
            ));
        }
    }

    #[test]
    fn test_validation_origin_filtering_and_sanitization() {
        assert_eq!(
            normalize_notification_origin("https://App.Example.com:443/path"),
            Some("https://app.example.com".to_string())
        );
        assert_eq!(
            normalize_notification_origin("http://localhost:3000/app"),
            Some("http://localhost:3000".to_string())
        );
        assert_eq!(
            normalize_notification_origin("http://127.0.0.1:8080"),
            Some("http://127.0.0.1:8080".to_string())
        );
        assert_eq!(normalize_notification_origin("http://example.com"), None);
        assert_eq!(normalize_notification_origin("file:///etc/passwd"), None);
        assert_eq!(normalize_notification_origin("about:blank"), None);
        assert_eq!(normalize_notification_origin("data:text/html,hi"), None);
        assert_eq!(normalize_notification_origin("blob:https://a.test/1"), None);
        assert_eq!(normalize_notification_origin("null"), None);

        let dirty = "Hi\u{202E}evil\u{0007}\nthere\t" .to_string() + &"a".repeat(200);
        let clean_title = sanitize_notification_text(&dirty, NOTIF_TITLE_MAX_CHARS);
        assert_eq!(clean_title.chars().count(), 120);
        assert!(!clean_title.contains('\u{202E}'));
        assert!(!clean_title.contains('\u{0007}'));
    }

    #[test]
    fn test_ingest_never_calls_focus_or_activate_and_enforces_origin_perms() {
        let db = test_db();
        let hub = NotificationHub::new();
        let sink = MockSink::default();
        let activator = MockActivator::default();

        let conv = db.create_conversation("Work", "chat").unwrap();
        let (tab, _) = db.open_tab(&conv.id, "https://chat.example", Some("Chat")).unwrap();

        // Permission default 'ask' -> nothing stored, zero activator calls
        let res_ask = hub
            .ingest_with_clock_and_adapters(
                &db,
                NotificationIngestInput {
                    source_kind: "web".to_string(),
                    native_origin: Some("https://chat.example".to_string()),
                    tab_id: Some(tab.id.clone()),
                    page_url: "https://chat.example/room".to_string(),
                    title: "Ping".to_string(),
                    body: "Hello".to_string(),
                    ..Default::default()
                },
                Some(1_700_000_000_000),
                &sink,
                &activator,
            )
            .unwrap();
        assert_eq!(
            res_ask,
            IngestOutcome::Dropped {
                reason: "permission_denied".to_string()
            }
        );
        assert!(activator.navigations.lock().unwrap().is_empty());

        // Allow permission and ingest -> accepted, NO navigation on ingest!
        hub.site_permission_set(&db, "https://chat.example", "notifications", "allow")
            .unwrap();
        let res_ok = hub
            .ingest_with_clock_and_adapters(
                &db,
                NotificationIngestInput {
                    source_kind: "web".to_string(),
                    native_origin: Some("https://chat.example".to_string()),
                    tab_id: Some(tab.id.clone()),
                    page_url: "https://chat.example/room".to_string(),
                    title: "<b>New message</b>".to_string(),
                    body: "Meeting at 3pm".to_string(),
                    page_notif_id: Some("pg-1".to_string()),
                    ..Default::default()
                },
                Some(1_700_000_005_000),
                &sink,
                &activator,
            )
            .unwrap();
        assert!(matches!(res_ok, IngestOutcome::Accepted { .. }));
        assert_eq!(
            activator.navigations.lock().unwrap().len(),
            0,
            "Ingest must NEVER switch tab, conversation, or window focus"
        );
        assert_eq!(sink.added.lock().unwrap().len(), 1);
        assert_eq!(sink.os_shown.lock().unwrap().len(), 1);

        // Cross-origin iframe refused
        let res_xorig = hub
            .ingest_with_clock_and_adapters(
                &db,
                NotificationIngestInput {
                    source_kind: "web".to_string(),
                    native_origin: Some("https://chat.example".to_string()),
                    is_same_origin_frame: false,
                    title: "Spoof".to_string(),
                    ..Default::default()
                },
                Some(1_700_000_010_000),
                &sink,
                &activator,
            )
            .unwrap();
        assert_eq!(
            res_xorig,
            IngestOutcome::Dropped {
                reason: "cross_origin".to_string()
            }
        );
    }

    #[test]
    fn test_tag_replacement_and_rate_limits() {
        let db = test_db();
        let hub = NotificationHub::new();
        let sink = MockSink::default();
        let activator = MockActivator::default();
        hub.site_permission_set(&db, "https://app.example", "notifications", "allow")
            .unwrap();

        // Tag replacement updates unread row in place without increasing count
        let t0 = 1_700_000_000_000u64;
        let r1 = hub
            .ingest_with_clock_and_adapters(
                &db,
                NotificationIngestInput {
                    source_kind: "web".to_string(),
                    native_origin: Some("https://app.example".to_string()),
                    title: "First".to_string(),
                    tag: "thread-1".to_string(),
                    ..Default::default()
                },
                Some(t0),
                &sink,
                &activator,
            )
            .unwrap();
        let id1 = match r1 {
            IngestOutcome::Accepted { item, .. } => item.id,
            _ => panic!("expected accepted"),
        };

        let r2 = hub
            .ingest_with_clock_and_adapters(
                &db,
                NotificationIngestInput {
                    source_kind: "web".to_string(),
                    native_origin: Some("https://app.example".to_string()),
                    title: "Replaced".to_string(),
                    tag: "thread-1".to_string(),
                    ..Default::default()
                },
                Some(t0 + 4_000),
                &sink,
                &activator,
            )
            .unwrap();
        match r2 {
            IngestOutcome::Accepted {
                item,
                is_replacement,
                unread_count,
                ..
            } => {
                assert!(is_replacement);
                assert_eq!(item.id, id1);
                assert_eq!(item.title, "Replaced");
                assert_eq!(unread_count, 1);
            }
            _ => panic!("expected replacement"),
        }

        // 1 per 3s limit drops immediate burst at +1s
        let burst = hub
            .ingest_with_clock_and_adapters(
                &db,
                NotificationIngestInput {
                    source_kind: "web".to_string(),
                    native_origin: Some("https://app.example".to_string()),
                    title: "Burst".to_string(),
                    ..Default::default()
                },
                Some(t0 + 5_000),
                &sink,
                &activator,
            )
            .unwrap();
        assert_eq!(
            burst,
            IngestOutcome::Dropped {
                reason: "rate_limit_3s".to_string()
            }
        );

        // 10 per minute limit (already 2 in window [t0, t0+4s]); push 8 more spaced 4s apart -> 11th drops
        for i in 0..8 {
            let ok_res = hub
                .ingest_with_clock_and_adapters(
                    &db,
                    NotificationIngestInput {
                        source_kind: "web".to_string(),
                        native_origin: Some("https://app.example".to_string()),
                        title: format!("Item {}", i),
                        ..Default::default()
                    },
                    Some(t0 + 8_000 + i * 4_000),
                    &sink,
                    &activator,
                )
                .unwrap();
            assert!(matches!(ok_res, IngestOutcome::Accepted { .. }));
        }
        let drop_1m = hub
            .ingest_with_clock_and_adapters(
                &db,
                NotificationIngestInput {
                    source_kind: "web".to_string(),
                    native_origin: Some("https://app.example".to_string()),
                    title: "Eleventh in minute".to_string(),
                    ..Default::default()
                },
                Some(t0 + 40_000),
                &sink,
                &activator,
            )
            .unwrap();
        assert_eq!(
            drop_1m,
            IngestOutcome::Dropped {
                reason: "rate_limit_1m".to_string()
            }
        );

        // Advance past minute windows to hit 50 per day cap (currently 10 accepted). Accept 40 more, 51st drops.
        for i in 0..40 {
            let window_ts = t0 + (1 + i / 10) * 65_000 + (i % 10) * 4_000;
            let res = hub
                .ingest_with_clock_and_adapters(
                    &db,
                    NotificationIngestInput {
                        source_kind: "web".to_string(),
                        native_origin: Some("https://app.example".to_string()),
                        title: format!("Day {}", i),
                        ..Default::default()
                    },
                    Some(window_ts),
                    &sink,
                    &activator,
                )
                .unwrap();
            assert!(matches!(res, IngestOutcome::Accepted { .. }), "failed at {}", i);
        }
        let drop_1d = hub
            .ingest_with_clock_and_adapters(
                &db,
                NotificationIngestInput {
                    source_kind: "web".to_string(),
                    native_origin: Some("https://app.example".to_string()),
                    title: "Over daily cap".to_string(),
                    ..Default::default()
                },
                Some(t0 + 1_000_000),
                &sink,
                &activator,
            )
            .unwrap();
        assert_eq!(
            drop_1d,
            IngestOutcome::Dropped {
                reason: "rate_limit_1d".to_string()
            }
        );
    }

    #[test]
    fn test_retention_and_mail_profile_gating() {
        let db = test_db();
        let hub = NotificationHub::new();
        let sink = MockSink::default();
        let activator = MockActivator::default();

        // Mail rows gated to unlocked profile
        hub.set_active_profile(Some("prof-a".to_string()));
        hub.ingest_with_clock_and_adapters(
            &db,
            NotificationIngestInput {
                source_kind: "mail".to_string(),
                source_id: "acct-1".to_string(),
                profile_id: Some("prof-a".to_string()),
                title: "New email from Alice".to_string(),
                body: "Budget".to_string(),
                ..Default::default()
            },
            Some(1_700_000_000_000),
            &sink,
            &activator,
        )
        .unwrap();

        assert_eq!(hub.unread_count(&db).unwrap(), 1);
        assert_eq!(hub.list(&db, None, Some(50), None).unwrap().items.len(), 1);

        // Lock profile -> hidden!
        hub.set_active_profile(None);
        assert_eq!(hub.unread_count(&db).unwrap(), 0);
        assert_eq!(hub.list(&db, None, Some(50), None).unwrap().items.len(), 0);

        // Different profile -> hidden!
        hub.set_active_profile(Some("prof-b".to_string()));
        assert_eq!(hub.unread_count(&db).unwrap(), 0);

        // Unlock prof-a -> visible, then purge on delete
        hub.set_active_profile(Some("prof-a".to_string()));
        assert_eq!(hub.unread_count(&db).unwrap(), 1);
        assert_eq!(db.purge_notifications_for_profile("prof-a").unwrap(), 1);
        assert_eq!(hub.unread_count(&db).unwrap(), 0);

        // Retention: 30 days age + 1000 max rows
        for idx in 0..1005 {
            let old_or_new_ms = if idx == 0 {
                1_690_000_000_000u64 // > 30 days older than 1_700_000_000_000
            } else {
                1_700_000_000_000u64 + (idx as u64) * 10
            };
            let r = NotificationRow {
                id: format!("n-ret-{:04}", idx),
                created_at: epoch_micros_to_rfc3339((old_or_new_ms as u128) * 1000),
                source_kind: "system".to_string(),
                source_id: "test".to_string(),
                origin: String::new(),
                profile_id: None,
                conversation_id: None,
                tab_id: None,
                page_url: String::new(),
                title: format!("Item {}", idx),
                body: String::new(),
                tag: String::new(),
                require_interaction: false,
                silent: true,
                read_at: None,
                dismissed_at: None,
                clicked_at: None,
                removed_at: None,
            };
            db.insert_or_replace_notification(&r).unwrap();
        }
        let purged = db
            .purge_expired_notifications_at(30, 1000, 1_700_000_100)
            .unwrap();
        assert_eq!(purged, 5);
        assert_eq!(db.unread_notification_count(None).unwrap(), 1000);
    }

    #[test]
    fn test_activate_jumps_and_reopens_closed_tab_or_handles_missing_conv() {
        let db = test_db();
        let hub = NotificationHub::new();
        let sink = MockSink::default();
        let activator = MockActivator::default();

        hub.site_permission_set(&db, "https://docs.example", "notifications", "allow")
            .unwrap();
        let conv = db.create_conversation("Docs", "chat").unwrap();
        let (tab, _) = db
            .open_tab(&conv.id, "https://docs.example/page", Some("Docs Page"))
            .unwrap();

        let nid = match hub
            .ingest_with_clock_and_adapters(
                &db,
                NotificationIngestInput {
                    source_kind: "web".to_string(),
                    native_origin: Some("https://docs.example".to_string()),
                    tab_id: Some(tab.id.clone()),
                    page_url: "https://docs.example/page#section".to_string(),
                    title: "Comment reply".to_string(),
                    page_notif_id: Some("p-1".to_string()),
                    ..Default::default()
                },
                Some(1_700_000_000_000),
                &sink,
                &activator,
            )
            .unwrap()
        {
            IngestOutcome::Accepted { item, .. } => item.id,
            _ => panic!("expected accepted"),
        };

        // Close the tab first; conversation still exists -> activate should reopen page_url
        db.close_tab(&tab.id).unwrap();
        let act = hub
            .activate_with_adapters(&db, &nid, &sink, &activator)
            .unwrap();
        assert!(act.ok);
        assert!(!act.conversation_missing);
        assert_eq!(act.conversation_id.as_deref(), Some(conv.id.as_str()));
        let reopened = act.reopened_tab.expect("should reopen missing tab");
        assert_eq!(reopened.url, "https://docs.example/page#section");
        assert_eq!(reopened.conversation_id, conv.id);
        assert_eq!(activator.navigations.lock().unwrap().len(), 1);
        assert_eq!(
            activator.page_events.lock().unwrap().last().cloned(),
            Some((tab.id.clone(), "p-1".to_string(), "click".to_string()))
        );

        // Missing conversation -> marks read and does NOT navigate
        let nid2 = match hub
            .ingest_with_clock_and_adapters(
                &db,
                NotificationIngestInput {
                    source_kind: "web".to_string(),
                    native_origin: Some("https://docs.example".to_string()),
                    conversation_id: Some("conv-deleted-999".to_string()),
                    tab_id: Some("tab-gone-999".to_string()),
                    page_url: "https://docs.example/gone".to_string(),
                    title: "Old alert".to_string(),
                    ..Default::default()
                },
                Some(1_700_000_010_000),
                &sink,
                &activator,
            )
            .unwrap()
        {
            IngestOutcome::Accepted { item, .. } => item.id,
            _ => panic!("expected accepted"),
        };
        let act2 = hub
            .activate_with_adapters(&db, &nid2, &sink, &activator)
            .unwrap();
        assert!(act2.ok);
        assert!(act2.conversation_missing);
        assert!(act2.reopened_tab.is_none());
        assert_eq!(
            activator.navigations.lock().unwrap().len(),
            1,
            "must NOT navigate when conversation is gone"
        );
        assert_eq!(hub.unread_count(&db).unwrap(), 0);
    }

    #[test]
    fn test_telemetry_contains_no_pii_origins_or_content() {
        let db = test_db();
        let hub = NotificationHub::new();
        let sink = MockSink::default();
        let activator = MockActivator::default();

        hub.site_permission_set(&db, "https://secret-bank.example", "notifications", "allow")
            .unwrap();
        hub.ingest_with_clock_and_adapters(
            &db,
            NotificationIngestInput {
                source_kind: "web".to_string(),
                native_origin: Some("https://secret-bank.example".to_string()),
                title: "Wire transfer $9999".to_string(),
                body: "Account 123456".to_string(),
                tag: "secret-tag".to_string(),
                ..Default::default()
            },
            Some(1_700_000_000_000),
            &sink,
            &activator,
        )
        .unwrap();

        let snap_json = serde_json::to_string(&hub.telemetry_snapshot()).unwrap();
        for forbidden in ["secret-bank.example", "Wire transfer", "Account 123456", "secret-tag"] {
            assert!(!snap_json.contains(forbidden), "telemetry leaked {}", forbidden);
        }
    }

    #[test]
    fn test_permission_decision_table_and_handle_cleanup() {
        assert_eq!(
            compute_permission_decision(false, true, true, true, "allow", true, false),
            NotificationPermissionDecision::DenyQuiet
        );
        assert_eq!(
            compute_permission_decision(true, true, false, true, "allow", true, false),
            NotificationPermissionDecision::DenyQuiet
        );
        assert_eq!(
            compute_permission_decision(true, true, true, false, "allow", true, false),
            NotificationPermissionDecision::DenyQuiet
        );
        assert_eq!(
            compute_permission_decision(true, true, true, true, "allow", false, false),
            NotificationPermissionDecision::AllowImmediate
        );
        assert_eq!(
            compute_permission_decision(true, true, true, true, "block", true, false),
            NotificationPermissionDecision::DenyQuiet
        );
        assert_eq!(
            compute_permission_decision(true, false, true, true, "ask", true, false),
            NotificationPermissionDecision::DenyQuiet
        );
        assert_eq!(
            compute_permission_decision(true, true, true, true, "ask", false, false),
            NotificationPermissionDecision::DenyQuietNoGesture
        );
        assert_eq!(
            compute_permission_decision(true, true, true, true, "ask", true, true),
            NotificationPermissionDecision::DenyQuietNoGesture
        );
        assert_eq!(
            compute_permission_decision(true, true, true, true, "ask", true, false),
            NotificationPermissionDecision::DeferAndPrompt
        );

        let hub = NotificationHub::new();
        hub.register_pending_permission(PendingPermissionRequest {
            request_id: "req-1".to_string(),
            tab_id: "tab-1".to_string(),
            origin: "https://a.example".to_string(),
            host: "a.example".to_string(),
            frame_token: None,
            nonce: None,
            user_initiated: true,
            source_platform: "windows".to_string(),
        });
        hub.register_active_handle("notif-1", "tab-1");
        hub.register_active_handle("notif-2", "tab-2");
        hub.mark_session_dismissed("tab-1", "https://a.example");
        assert_eq!(hub.pending_permission_count_for_tab("tab-1"), 1);
        assert_eq!(hub.active_handle_count_for_tab("tab-1"), 1);
        assert!(hub.is_session_dismissed("tab-1", "https://a.example"));

        hub.drop_tab_handles("tab-1");
        assert_eq!(hub.pending_permission_count_for_tab("tab-1"), 0);
        assert_eq!(hub.active_handle_count_for_tab("tab-1"), 0);
        assert!(!hub.is_session_dismissed("tab-1", "https://a.example"));
        assert_eq!(hub.active_handle_count_for_tab("tab-2"), 1);
    }

    #[test]
    fn test_os_notification_policy_badge_and_xml_escaping() {
        let s = NotificationSettings::default();
        // Unfocused & non-fullscreen & non-silent -> shows OS alert
        assert!(should_show_os_notification(&s, false, false, false, 1000));
        // Focused window -> skips OS alert
        assert!(!should_show_os_notification(&s, true, false, false, 1000));
        // Fullscreen tab -> skips OS alert
        assert!(!should_show_os_notification(&s, false, true, false, 1000));
        // Silent notification -> skips OS alert
        assert!(!should_show_os_notification(&s, false, false, true, 1000));

        let mut dnd_s = s.clone();
        dnd_s.dnd_enabled = true;
        assert!(!should_show_os_notification(&dnd_s, false, false, false, 1000));

        let mut off_os = s.clone();
        off_os.os_enabled = false;
        assert!(!should_show_os_notification(&off_os, false, false, false, 1000));

        let mut off_master = s.clone();
        off_master.master_enabled = false;
        assert!(!should_show_os_notification(&off_master, false, false, false, 1000));

        // Badge gating
        assert_eq!(compute_app_badge_count(&s, 5), Some(5));
        assert_eq!(compute_app_badge_count(&s, 0), None);
        let mut badge_off = s.clone();
        badge_off.badge_enabled = false;
        assert_eq!(compute_app_badge_count(&badge_off, 5), None);

        // XML escaping + silent audio element for WinRT toast
        let xml = build_win_toast_xml("A & <B>", "Hello \"world\" 'ok'");
        assert!(xml.contains("A &amp; &lt;B&gt;"));
        assert!(xml.contains("Hello &quot;world&quot; &apos;ok&apos;"));
        assert!(xml.contains("<audio silent=\"true\"/>"));

        // Deterministic short toast tag
        let t1 = build_win_toast_tag("notif-1234567890-abcdef");
        let t2 = build_win_toast_tag("notif-1234567890-abcdef");
        assert_eq!(t1, t2);
        assert_eq!(t1.len(), 16);
    }

    #[test]
    fn test_locked_state_redacts_os_notification_and_suppresses_banner() {
        let dir = std::env::temp_dir().join(format!(
            "satz-notif-lock-redact-{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        let _ = std::fs::create_dir_all(&dir);
        let db = DbState::init(dir.join("satz.db")).expect("db init");
        let mut settings = db.get_notification_settings().unwrap();
        settings.os_enabled = true;
        settings.banners_enabled = true;
        db.set_notification_settings(&settings).unwrap();

        #[derive(Default)]
        struct CaptureSink {
            shown_os: Mutex<Vec<NotificationRow>>,
            emitted: Mutex<Vec<NotificationAddedPayload>>,
        }
        impl NotificationEventSink for CaptureSink {
            fn emit_added(&self, payload: &NotificationAddedPayload) {
                self.emitted.lock().unwrap().push(payload.clone());
            }
            fn show_os(&self, item: &NotificationRow, _s: &NotificationSettings) {
                self.shown_os.lock().unwrap().push(item.clone());
            }
            fn withdraw_os(&self, _ids: &[String]) {}
            fn update_app_badge(&self, _unread_count: i64, _s: &NotificationSettings) {}
        }
        struct NoopActivator;
        impl NotificationActivator for NoopActivator {
            fn navigate_to_notification(&self, _res: &NotificationActivateResult) {}
            fn notify_page_event(&self, _tab_id: &str, _notif_id: &str, _event_name: &str) {}
        }

        let hub = NotificationHub::new();
        hub.set_window_focused(false);
        hub.set_app_locked(true);
        let sink = CaptureSink::default();
        let activator = NoopActivator;

        let input = NotificationIngestInput {
            source_kind: "mail".to_string(),
            source_id: "acct-1".to_string(),
            native_origin: Some("https://mail.private.example".to_string()),
            profile_id: None,
            conversation_id: Some("sys-mail".to_string()),
            tab_id: Some("tab-1".to_string()),
            page_url: "https://mail.private.example/msg/42".to_string(),
            title: "Secret M&A Closing Subject".to_string(),
            body: "Confidential body details here".to_string(),
            tag: "mail-secret-1".to_string(),
            require_interaction: false,
            silent: false,
            is_same_origin_frame: true,
            page_notif_id: None,
            is_window_focused: false,
            is_tab_fullscreen: false,
        };
        let out = hub
            .ingest_with_clock_and_adapters(&db, input, Some(1_700_000_000_000), &sink, &activator)
            .expect("ingest succeeds");
        match out {
            IngestOutcome::Accepted {
                show_banner,
                show_os,
                item,
                ..
            } => {
                assert!(!show_banner, "banners must be suppressed while locked");
                assert!(show_os);
                assert_eq!(item.title, "Secret M&A Closing Subject");
            }
            other => panic!("unexpected outcome: {:?}", other),
        }

        // Full item preserved in DB for feed after unlock
        let (items, _cursor, _more) = db.list_notifications(None, 10, "all", None).unwrap();
        assert_eq!(items.len(), 1);
        assert_eq!(items[0].title, "Secret M&A Closing Subject");

        // OS notification sink received strictly redacted text
        let os_calls = sink.shown_os.lock().unwrap();
        assert_eq!(os_calls.len(), 1);
        assert_eq!(os_calls[0].title, "Satz: new notification");
        assert!(os_calls[0].body.is_empty());
        assert!(os_calls[0].origin.is_empty());
        assert!(os_calls[0].page_url.is_empty());

        let _ = std::fs::remove_dir_all(&dir);
    }
}
