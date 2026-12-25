use crate::notifications::NotificationHub;
use crate::webview_manager::{close_all_native_popups, hide_all_tab_webviews, WebviewManagerState};
use crate::SidecarState;
use serde::{Deserialize, Serialize};
use std::io::{Read, Write};
use std::net::TcpStream;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Condvar, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use tauri::{AppHandle, Emitter, Manager};

pub const PLANNED_FLUSH_BUDGET_MS: u64 = 3000;
pub const IMMEDIATE_FLUSH_BUDGET_MS: u64 = 800;
pub const WARNING_LEAD_MS: i64 = 60_000;
pub const ACTIVE_IDLE_THRESHOLD_SECS: f64 = 60.0;
pub const HEARTBEAT_INTERVAL_MS: i64 = 55_000;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct LockConfig {
    #[serde(default = "default_true")]
    pub enabled: bool,
    #[serde(default = "default_autolock_minutes")]
    pub autolock_minutes: u32,
    #[serde(default = "default_true")]
    pub lock_on_sleep: bool,
    #[serde(default = "default_true")]
    pub keep_unlocked_media: bool,
}

fn default_autolock_minutes() -> u32 {
    30
}

fn default_true() -> bool {
    true
}

impl Default for LockConfig {
    fn default() -> Self {
        Self {
            enabled: true,
            autolock_minutes: 30,
            lock_on_sleep: true,
            keep_unlocked_media: true,
        }
    }
}

pub fn normalize_autolock_minutes(val: u32) -> u32 {
    match val {
        0 | 5 | 15 | 30 | 60 => val,
        _ => 30,
    }
}

pub fn normalize_lock_reason(raw: Option<&str>) -> &'static str {
    match raw.unwrap_or("manual").trim() {
        "inactivity" => "inactivity",
        "sleep" => "sleep",
        "screen_lock" => "screen_lock",
        "startup" => "startup",
        "backstop" => "backstop",
        "profile_switch" => "profile_switch",
        _ => "manual",
    }
}

pub fn is_planned_lock_reason(reason: &str) -> bool {
    matches!(reason, "manual" | "inactivity" | "profile_switch")
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ActivityInputs {
    pub window_focused: bool,
    pub os_idle_secs: f64,
    pub has_visible_audible_tab: bool,
    pub has_visible_fullscreen_tab: bool,
    pub recording_active: bool,
    pub keep_unlocked_media: bool,
}

/// Evaluates whether the user is currently active according to Satz auto-lock policy.
pub fn is_user_active(inputs: &ActivityInputs) -> bool {
    let focused_input = inputs.window_focused
        && inputs.os_idle_secs.is_finite()
        && inputs.os_idle_secs >= 0.0
        && inputs.os_idle_secs < ACTIVE_IDLE_THRESHOLD_SECS;
    let media_playing = inputs.keep_unlocked_media
        && (inputs.has_visible_audible_tab || inputs.has_visible_fullscreen_tab);
    focused_input || media_playing || inputs.recording_active
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TimerAction {
    None,
    EmitWarning { seconds: u32 },
    ClearWarning,
    TriggerPlannedLock { reason: &'static str },
}

#[derive(Debug, Clone)]
pub struct LockTimerState {
    pub last_active_ms: i64,
    pub warning_shown: bool,
    pub locked: bool,
}

impl LockTimerState {
    pub fn new(now_ms: i64) -> Self {
        Self {
            last_active_ms: now_ms,
            warning_shown: false,
            locked: false,
        }
    }

    pub fn step(&mut self, now_ms: i64, active: bool, config: &LockConfig) -> TimerAction {
        if !config.enabled || self.locked {
            if self.warning_shown {
                self.warning_shown = false;
                self.last_active_ms = now_ms;
                return TimerAction::ClearWarning;
            }
            self.last_active_ms = now_ms;
            return TimerAction::None;
        }

        let mins = normalize_autolock_minutes(config.autolock_minutes);
        if mins == 0 {
            self.last_active_ms = now_ms;
            if self.warning_shown {
                self.warning_shown = false;
                return TimerAction::ClearWarning;
            }
            return TimerAction::None;
        }

        if active {
            self.last_active_ms = now_ms;
            if self.warning_shown {
                self.warning_shown = false;
                return TimerAction::ClearWarning;
            }
            return TimerAction::None;
        }

        let timeout_ms = (mins as i64) * 60_000;
        let idle_ms = now_ms.saturating_sub(self.last_active_ms);
        if idle_ms >= timeout_ms {
            self.warning_shown = false;
            return TimerAction::TriggerPlannedLock {
                reason: "inactivity",
            };
        }

        let warning_threshold_ms = timeout_ms.saturating_sub(WARNING_LEAD_MS);
        if idle_ms >= warning_threshold_ms {
            let remaining_ms = timeout_ms.saturating_sub(idle_ms);
            let remaining_secs = ((remaining_ms + 999) / 1000).clamp(1, 60) as u32;
            if !self.warning_shown {
                self.warning_shown = true;
                return TimerAction::EmitWarning {
                    seconds: remaining_secs,
                };
            }
        }
        TimerAction::None
    }
}

#[derive(Debug, Clone, Default)]
pub struct HeartbeatTracker {
    pub last_heartbeat_ms: Option<i64>,
}

impl HeartbeatTracker {
    pub fn should_send_heartbeat(
        &mut self,
        now_ms: i64,
        active: bool,
        locked: bool,
        config: &LockConfig,
    ) -> bool {
        if !config.enabled || locked || !active {
            return false;
        }
        let due = match self.last_heartbeat_ms {
            None => true,
            Some(prev) => now_ms.saturating_sub(prev) >= HEARTBEAT_INTERVAL_MS,
        };
        if due {
            self.last_heartbeat_ms = Some(now_ms);
            true
        } else {
            false
        }
    }

    pub fn reset(&mut self) {
        self.last_heartbeat_ms = None;
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SystemPowerOrSessionEvent {
    WillSleep,
    ScreensDidSleep,
    ScreenIsLocked,
    WinSessionLock,
    WinPowerSuspend,
    OtherEvent,
}

/// Maps OS sleep / screen-lock notifications onto immediate lock reasons (pure for unit tests).
pub fn map_system_event(
    ev: SystemPowerOrSessionEvent,
    lock_on_sleep: bool,
) -> Option<&'static str> {
    if !lock_on_sleep {
        return None;
    }
    match ev {
        SystemPowerOrSessionEvent::WillSleep
        | SystemPowerOrSessionEvent::ScreensDidSleep
        | SystemPowerOrSessionEvent::WinPowerSuspend => Some("sleep"),
        SystemPowerOrSessionEvent::ScreenIsLocked | SystemPowerOrSessionEvent::WinSessionLock => {
            Some("screen_lock")
        }
        SystemPowerOrSessionEvent::OtherEvent => None,
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct LockWarningPayload {
    pub seconds: u32,
}

#[derive(Debug, Clone, Serialize)]
pub struct LockImminentPayload {
    pub reason: String,
    pub token: String,
    pub budget_ms: u64,
}

#[derive(Debug, Clone, Serialize)]
pub struct ProfileLockedPayload {
    pub reason: String,
    pub acked: bool,
    pub waited_ms: u64,
}

#[derive(Debug, Default)]
pub struct PendingFlushSlot {
    expected_token: Mutex<Option<String>>,
    cvar: Condvar,
}

impl PendingFlushSlot {
    pub fn arm(&self, token: String) {
        *self.expected_token.lock().unwrap() = Some(token);
    }

    pub fn ack(&self, token: &str) -> bool {
        let mut guard = self.expected_token.lock().unwrap();
        if guard.as_deref() == Some(token) {
            *guard = None;
            self.cvar.notify_all();
            true
        } else {
            false
        }
    }

    pub fn wait_for_ack_or_timeout(&self, token: &str, budget_ms: u64) -> (bool, u64) {
        let start = Instant::now();
        let timeout = Duration::from_millis(budget_ms);
        let mut guard = self.expected_token.lock().unwrap();
        loop {
            if guard.as_deref() != Some(token) {
                return (true, start.elapsed().as_millis() as u64);
            }
            let elapsed = start.elapsed();
            if elapsed >= timeout {
                if guard.as_deref() == Some(token) {
                    *guard = None;
                }
                return (false, elapsed.as_millis() as u64);
            }
            let rem = timeout - elapsed;
            let (next_guard, wait_res) = self.cvar.wait_timeout(guard, rem).unwrap();
            guard = next_guard;
            if guard.as_deref() != Some(token) {
                return (true, start.elapsed().as_millis() as u64);
            }
            if wait_res.timed_out() {
                if guard.as_deref() == Some(token) {
                    *guard = None;
                }
                return (false, start.elapsed().as_millis() as u64);
            }
        }
    }
}

struct MonitorInner {
    config: LockConfig,
    timer: LockTimerState,
    heartbeat: HeartbeatTracker,
    window_focused: bool,
    recording_active: bool,
    lock_in_flight: bool,
}

pub struct LockMonitor {
    inner: Arc<Mutex<MonitorInner>>,
    flush_slot: Arc<PendingFlushSlot>,
    seq: AtomicU64,
    started: AtomicBool,
    observers_started: AtomicBool,
}

fn now_epoch_ms() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis() as i64)
        .unwrap_or(0)
}

impl LockMonitor {
    pub fn new() -> Self {
        let now_ms = now_epoch_ms();
        Self {
            inner: Arc::new(Mutex::new(MonitorInner {
                config: LockConfig::default(),
                timer: LockTimerState::new(now_ms),
                heartbeat: HeartbeatTracker::default(),
                window_focused: true,
                recording_active: false,
                lock_in_flight: false,
            })),
            flush_slot: Arc::new(PendingFlushSlot::default()),
            seq: AtomicU64::new(1),
            started: AtomicBool::new(false),
            observers_started: AtomicBool::new(false),
        }
    }

    pub fn config(&self) -> LockConfig {
        self.inner.lock().unwrap().config.clone()
    }

    pub fn set_config(&self, next: LockConfig) -> LockConfig {
        let normalized = LockConfig {
            enabled: next.enabled,
            autolock_minutes: normalize_autolock_minutes(next.autolock_minutes),
            lock_on_sleep: next.lock_on_sleep,
            keep_unlocked_media: next.keep_unlocked_media,
        };
        let mut guard = self.inner.lock().unwrap();
        guard.config = normalized.clone();
        guard.timer.last_active_ms = now_epoch_ms();
        guard.timer.warning_shown = false;
        normalized
    }

    pub fn set_window_focused(&self, focused: bool) {
        self.inner.lock().unwrap().window_focused = focused;
    }

    pub fn is_window_focused(&self) -> bool {
        self.inner.lock().unwrap().window_focused
    }

    pub fn is_locked(&self) -> bool {
        let g = self.inner.lock().unwrap();
        g.timer.locked || g.lock_in_flight
    }

    pub fn os_idle_secs(&self) -> f64 {
        platform::os_idle_seconds()
    }

    pub fn set_recording(&self, active: bool) {
        let mut guard = self.inner.lock().unwrap();
        guard.recording_active = active;
        if active {
            guard.timer.last_active_ms = now_epoch_ms();
        }
    }

    pub fn set_locked(&self, app: &AppHandle, locked: bool) {
        let mut guard = self.inner.lock().unwrap();
        guard.timer.locked = locked;
        guard.timer.warning_shown = false;
        guard.timer.last_active_ms = now_epoch_ms();
        if !locked {
            guard.lock_in_flight = false;
            guard.heartbeat.reset();
        }
        drop(guard);
        if let Some(hub) = app.try_state::<NotificationHub>() {
            hub.set_app_locked(locked);
        }
    }

    pub fn stay_unlocked(&self, app: &AppHandle) {
        let now_ms = now_epoch_ms();
        let should_clear_warning;
        {
            let mut guard = self.inner.lock().unwrap();
            guard.timer.last_active_ms = now_ms;
            should_clear_warning = guard.timer.warning_shown;
            guard.timer.warning_shown = false;
            guard.heartbeat.reset();
        }
        if should_clear_warning {
            let _ = app.emit("lock-warning-cleared", ());
        }
        let app_c = app.clone();
        std::thread::spawn(move || {
            let _ = post_sidecar_native_json(&app_c, "/profile/activity", "{}");
        });
    }

    pub fn ack_flush(&self, token: &str) -> bool {
        self.flush_slot.ack(token)
    }

    pub fn trigger_lock(&self, app: &AppHandle, reason_raw: Option<&str>) {
        let reason = normalize_lock_reason(reason_raw);
        let planned = is_planned_lock_reason(reason);
        self.begin_lock_sequence(app, reason, planned);
    }

    pub fn handle_system_event(&self, app: &AppHandle, ev: SystemPowerOrSessionEvent) {
        let (enabled, lock_on_sleep, already_locked) = {
            let guard = self.inner.lock().unwrap();
            (
                guard.config.enabled,
                guard.config.lock_on_sleep,
                guard.timer.locked || guard.lock_in_flight,
            )
        };
        if !enabled || already_locked {
            return;
        }
        if let Some(reason) = map_system_event(ev, lock_on_sleep) {
            self.begin_lock_sequence(app, reason, false);
        }
    }

    fn begin_lock_sequence(&self, app: &AppHandle, reason: &'static str, planned: bool) {
        {
            let mut guard = self.inner.lock().unwrap();
            if guard.lock_in_flight {
                return;
            }
            guard.lock_in_flight = true;
            guard.timer.locked = true;
            guard.timer.warning_shown = false;
        }

        if let Some(hub) = app.try_state::<NotificationHub>() {
            hub.set_app_locked(true);
        }
        if let Some(db) = app.try_state::<crate::db::DbState>() {
            let _ = db.delete_ephemeral_conversations();
        }
        close_all_native_popups(app);

        let budget_ms = if planned {
            PLANNED_FLUSH_BUDGET_MS
        } else {
            IMMEDIATE_FLUSH_BUDGET_MS
        };
        let seq = self.seq.fetch_add(1, Ordering::Relaxed);
        let token = format!("lock-flush-{}", seq);
        self.flush_slot.arm(token.clone());

        let _ = app.emit("lock-warning-cleared", ());
        let _ = app.emit(
            "lock-imminent",
            LockImminentPayload {
                reason: reason.to_string(),
                token: token.clone(),
                budget_ms,
            },
        );

        let app_c = app.clone();
        let inner_arc = Arc::clone(&self.inner);
        let flush_slot = Arc::clone(&self.flush_slot);
        std::thread::spawn(move || {
            let (acked, waited_ms) = flush_slot.wait_for_ack_or_timeout(&token, budget_ms);
            hide_all_tab_webviews(&app_c);
            close_all_native_popups(&app_c);
            let body = serde_json::json!({ "reason": reason }).to_string();
            let _ = post_sidecar_native_json(&app_c, "/profile/lock", &body);
            {
                let mut guard = inner_arc.lock().unwrap();
                guard.lock_in_flight = false;
                guard.timer.locked = true;
            }
            let _ = app_c.emit(
                "profile-locked",
                ProfileLockedPayload {
                    reason: reason.to_string(),
                    acked,
                    waited_ms,
                },
            );
        });
    }

    pub fn start(&self, app: AppHandle) {
        if self.started.swap(true, Ordering::SeqCst) {
            return;
        }
        let inner_arc = Arc::clone(&self.inner);
        let flush_slot = Arc::clone(&self.flush_slot);
        std::thread::Builder::new()
            .name("satz-lock-monitor".into())
            .spawn(move || loop {
                std::thread::sleep(Duration::from_secs(1));
                let now_ms = now_epoch_ms();
                let (config, window_focused, recording_active, currently_locked, in_flight) = {
                    let guard = inner_arc.lock().unwrap();
                    (
                        guard.config.clone(),
                        guard.window_focused,
                        guard.recording_active,
                        guard.timer.locked,
                        guard.lock_in_flight,
                    )
                };
                if !config.enabled {
                    continue;
                }

                let (vis_audible, vis_fullscreen) = app
                    .try_state::<WebviewManagerState>()
                    .map(|st| (st.has_visible_audible_tab(), st.has_visible_fullscreen_tab()))
                    .unwrap_or((false, false));
                let idle_secs = platform::os_idle_seconds();
                let active = is_user_active(&ActivityInputs {
                    window_focused,
                    os_idle_secs: idle_secs,
                    has_visible_audible_tab: vis_audible,
                    has_visible_fullscreen_tab: vis_fullscreen,
                    recording_active,
                    keep_unlocked_media: config.keep_unlocked_media,
                });

                let (action, send_heartbeat) = {
                    let mut guard = inner_arc.lock().unwrap();
                    let cfg = guard.config.clone();
                    let act = guard.timer.step(now_ms, active, &cfg);
                    let hb = guard
                        .heartbeat
                        .should_send_heartbeat(now_ms, active, currently_locked || in_flight, &cfg);
                    (act, hb)
                };

                match action {
                    TimerAction::None => {}
                    TimerAction::EmitWarning { seconds } => {
                        let _ = app.emit("lock-warning", LockWarningPayload { seconds });
                    }
                    TimerAction::ClearWarning => {
                        let _ = app.emit("lock-warning-cleared", ());
                    }
                    TimerAction::TriggerPlannedLock { reason } => {
                        if let Some(mon) = app.try_state::<LockMonitor>() {
                            mon.begin_lock_sequence(&app, reason, true);
                        } else {
                            let _ = flush_slot;
                        }
                    }
                }

                if send_heartbeat {
                    if let Some(resp) = post_sidecar_native_json(&app, "/profile/activity", "{}") {
                        let sidecar_unlocked = resp
                            .get("unlocked")
                            .and_then(|v| v.as_bool())
                            .unwrap_or(true);
                        if !sidecar_unlocked && !currently_locked && !in_flight {
                            if let Some(mon) = app.try_state::<LockMonitor>() {
                                mon.set_locked(&app, true);
                            }
                            hide_all_tab_webviews(&app);
                            close_all_native_popups(&app);
                            let _ = app.emit(
                                "profile-locked",
                                ProfileLockedPayload {
                                    reason: "backstop".to_string(),
                                    acked: false,
                                    waited_ms: 0,
                                },
                            );
                        }
                    }
                }
            })
            .ok();
    }

    pub fn start_os_observers(&self, app: AppHandle) {
        if self.observers_started.swap(true, Ordering::SeqCst) {
            return;
        }
        platform::start_observers(app);
    }
}

impl Default for LockMonitor {
    fn default() -> Self {
        Self::new()
    }
}

pub fn trigger_lock_from_shortcut(app: &AppHandle) {
    if let Some(mon) = app.try_state::<LockMonitor>() {
        if mon.config().enabled {
            mon.trigger_lock(app, Some("manual"));
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PowerIdleSnapshot {
    pub idle_seconds: f64,
    pub window_focused: bool,
    pub locked: bool,
    pub on_ac_power: bool,
}

pub fn get_power_idle_snapshot(mon: &LockMonitor) -> PowerIdleSnapshot {
    PowerIdleSnapshot {
        idle_seconds: platform::os_idle_seconds(),
        window_focused: mon.is_window_focused(),
        locked: mon.is_locked(),
        on_ac_power: platform::is_on_ac_power(),
    }
}

pub fn post_sidecar_native_json(
    app: &AppHandle,
    path: &str,
    json_body: &str,
) -> Option<serde_json::Value> {
    let (port, token, native_token) = {
        let sc = app.try_state::<SidecarState>()?;
        let (p, _) = sc.verified_port_and_base()?;
        (p, sc.token.clone(), sc.native_token.clone())
    };
    let sock_addr: std::net::SocketAddr = format!("127.0.0.1:{}", port).parse().ok()?;
    let mut stream = TcpStream::connect_timeout(&sock_addr, Duration::from_millis(750)).ok()?;
    let _ = stream.set_write_timeout(Some(Duration::from_millis(1200)));
    let _ = stream.set_read_timeout(Some(Duration::from_millis(1200)));
    let req = format!(
        "POST {} HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nContent-Type: application/json\r\nX-Satz-Token: {}\r\nX-Satz-Native-Token: {}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
        path,
        port,
        token,
        native_token,
        json_body.len(),
        json_body
    );
    stream.write_all(req.as_bytes()).ok()?;
    let mut bytes = Vec::new();
    let _ = stream.read_to_end(&mut bytes);
    let text = String::from_utf8_lossy(&bytes);
    let (_, body) = text.split_once("\r\n\r\n")?;
    serde_json::from_str::<serde_json::Value>(body.trim()).ok()
}

#[cfg(target_os = "macos")]
mod platform {
    use super::*;
    use block2::RcBlock;
    use objc2::rc::Retained;
    use objc2::runtime::{AnyClass, AnyObject, ProtocolObject};
    use objc2::msg_send;
    use objc2_foundation::{NSNotification, NSNotificationCenter, NSObjectProtocol, NSString};
    use std::ptr::NonNull;
    use std::sync::Mutex as StdMutex;

    #[link(name = "CoreGraphics", kind = "framework")]
    extern "C" {
        fn CGEventSourceSecondsSinceLastEventType(state_id: u32, event_type: u32) -> f64;
    }

    const K_CG_EVENT_SOURCE_STATE_COMBINED_SESSION_STATE: u32 = 0;
    const K_CG_ANY_INPUT_EVENT_TYPE: u32 = u32::MAX;

    pub fn os_idle_seconds() -> f64 {
        let secs = unsafe {
            CGEventSourceSecondsSinceLastEventType(
                K_CG_EVENT_SOURCE_STATE_COMBINED_SESSION_STATE,
                K_CG_ANY_INPUT_EVENT_TYPE,
            )
        };
        if secs.is_finite() && secs >= 0.0 {
            secs
        } else {
            0.0
        }
    }

    static LAST_AC_CHECK_SECS: AtomicU64 = AtomicU64::new(0);
    static LAST_AC_VALUE: AtomicBool = AtomicBool::new(true);

    pub fn is_on_ac_power() -> bool {
        let now_secs = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_secs();
        let prev = LAST_AC_CHECK_SECS.load(Ordering::Relaxed);
        if prev > 0 && now_secs.saturating_sub(prev) < 15 {
            return LAST_AC_VALUE.load(Ordering::Relaxed);
        }
        let ac = std::process::Command::new("/usr/bin/pmset")
            .args(["-g", "batt"])
            .output()
            .map(|o| {
                let s = String::from_utf8_lossy(&o.stdout);
                !s.contains("Battery Power")
            })
            .unwrap_or(true);
        LAST_AC_VALUE.store(ac, Ordering::Relaxed);
        LAST_AC_CHECK_SECS.store(now_secs, Ordering::Relaxed);
        ac
    }

    static OBSERVER_TOKENS: StdMutex<Vec<usize>> = StdMutex::new(Vec::new());

    unsafe fn register_center_observer(
        center: &NSNotificationCenter,
        name: &str,
        app: AppHandle,
        event: SystemPowerOrSessionEvent,
    ) {
        let ns_name = NSString::from_str(name);
        let blk = RcBlock::new(move |_notif: NonNull<NSNotification>| {
            let app_c = app.clone();
            if let Some(mon) = app_c.try_state::<LockMonitor>() {
                mon.handle_system_event(&app_c, event);
            }
        });
        let tok: Retained<ProtocolObject<dyn NSObjectProtocol>> = center
            .addObserverForName_object_queue_usingBlock(Some(&ns_name), None, None, &blk);
        // Leak observer token intentionally so process-lifetime OS listeners stay active.
        let raw_ptr = Retained::into_raw(tok) as usize;
        if let Ok(mut guard) = OBSERVER_TOKENS.lock() {
            guard.push(raw_ptr);
        }
    }

    pub fn start_observers(app: AppHandle) {
        let app_c = app.clone();
        let _ = app.run_on_main_thread(move || unsafe {
            if let Some(ws_cls) = AnyClass::get(c"NSWorkspace") {
                let ws: *mut AnyObject = msg_send![ws_cls, sharedWorkspace];
                if !ws.is_null() {
                    let center: Option<Retained<NSNotificationCenter>> =
                        msg_send![ws, notificationCenter];
                    if let Some(ws_center) = center {
                        register_center_observer(
                            &ws_center,
                            "NSWorkspaceWillSleepNotification",
                            app_c.clone(),
                            SystemPowerOrSessionEvent::WillSleep,
                        );
                        register_center_observer(
                            &ws_center,
                            "NSWorkspaceScreensDidSleepNotification",
                            app_c.clone(),
                            SystemPowerOrSessionEvent::ScreensDidSleep,
                        );
                    }
                }
            }
            if let Some(dist_cls) = AnyClass::get(c"NSDistributedNotificationCenter") {
                let dist_center: Option<Retained<NSNotificationCenter>> =
                    msg_send![dist_cls, defaultCenter];
                if let Some(dc) = dist_center {
                    register_center_observer(
                        &dc,
                        "com.apple.screenIsLocked",
                        app_c.clone(),
                        SystemPowerOrSessionEvent::ScreenIsLocked,
                    );
                }
            }
        });
    }
}

#[cfg(windows)]
mod platform {
    use super::*;
    use std::sync::OnceLock;
    use windows::core::PCWSTR;
    use windows::Win32::Foundation::{HINSTANCE, HWND, LPARAM, LRESULT, WPARAM};
    use windows::Win32::System::LibraryLoader::GetModuleHandleW;
    use windows::Win32::System::Power::{GetSystemPowerStatus, SYSTEM_POWER_STATUS};
    use windows::Win32::System::RemoteDesktop::{
        WTSRegisterSessionNotification, WTSUnRegisterSessionNotification, NOTIFY_FOR_THIS_SESSION,
    };
    use windows::Win32::System::SystemInformation::GetTickCount;
    use windows::Win32::UI::Input::KeyboardAndMouse::{GetLastInputInfo, LASTINPUTINFO};
    use windows::Win32::UI::WindowsAndMessaging::{
        CreateWindowExW, DefWindowProcW, DestroyWindow, DispatchMessageW, GetMessageW, HWND_MESSAGE,
        MSG, PBT_APMSUSPEND, RegisterClassW, TranslateMessage, WINDOW_EX_STYLE, WINDOW_STYLE,
        WM_POWERBROADCAST, WM_WTSSESSION_CHANGE, WNDCLASSW, WTS_SESSION_LOCK,
    };

    static WIN_LOCK_APP: OnceLock<AppHandle> = OnceLock::new();

    pub fn os_idle_seconds() -> f64 {
        unsafe {
            let mut lii = LASTINPUTINFO {
                cbSize: std::mem::size_of::<LASTINPUTINFO>() as u32,
                dwTime: 0,
            };
            if GetLastInputInfo(&mut lii).as_bool() {
                let now = GetTickCount();
                let diff_ms = now.wrapping_sub(lii.dwTime);
                (diff_ms as f64) / 1000.0
            } else {
                0.0
            }
        }
    }

    pub fn is_on_ac_power() -> bool {
        unsafe {
            let mut sps = SYSTEM_POWER_STATUS::default();
            if GetSystemPowerStatus(&mut sps).is_ok() {
                sps.ACLineStatus != 0
            } else {
                true
            }
        }
    }

    unsafe extern "system" fn lock_msg_wnd_proc(
        hwnd: HWND,
        msg: u32,
        wparam: WPARAM,
        lparam: LPARAM,
    ) -> LRESULT {
        if msg == WM_WTSSESSION_CHANGE && (wparam.0 as u32) == WTS_SESSION_LOCK {
            if let Some(app) = WIN_LOCK_APP.get() {
                if let Some(mon) = app.try_state::<LockMonitor>() {
                    mon.handle_system_event(app, SystemPowerOrSessionEvent::WinSessionLock);
                }
            }
            return LRESULT(0);
        }
        if msg == WM_POWERBROADCAST && (wparam.0 as u32) == PBT_APMSUSPEND {
            if let Some(app) = WIN_LOCK_APP.get() {
                if let Some(mon) = app.try_state::<LockMonitor>() {
                    mon.handle_system_event(app, SystemPowerOrSessionEvent::WinPowerSuspend);
                }
            }
            return LRESULT(1);
        }
        DefWindowProcW(hwnd, msg, wparam, lparam)
    }

    pub fn start_observers(app: AppHandle) {
        let _ = WIN_LOCK_APP.set(app);
        std::thread::Builder::new()
            .name("satz-win-lock-events".into())
            .spawn(move || unsafe {
                let class_name: Vec<u16> = "SatzLockMonitorHiddenWnd\0".encode_utf16().collect();
                let hmod = GetModuleHandleW(PCWSTR::null()).unwrap_or_default();
                let wc = WNDCLASSW {
                    lpfnWndProc: Some(lock_msg_wnd_proc),
                    hInstance: HINSTANCE(hmod.0),
                    lpszClassName: PCWSTR(class_name.as_ptr()),
                    ..Default::default()
                };
                RegisterClassW(&wc);
                if let Ok(hwnd) = CreateWindowExW(
                    WINDOW_EX_STYLE(0),
                    PCWSTR(class_name.as_ptr()),
                    PCWSTR::null(),
                    WINDOW_STYLE(0),
                    0,
                    0,
                    0,
                    0,
                    Some(HWND_MESSAGE),
                    None,
                    Some(HINSTANCE(hmod.0)),
                    None,
                ) {
                    let _ = WTSRegisterSessionNotification(hwnd, NOTIFY_FOR_THIS_SESSION);
                    let mut msg = MSG::default();
                    while GetMessageW(&mut msg, None, 0, 0).as_bool() {
                        let _ = TranslateMessage(&msg);
                        DispatchMessageW(&msg);
                    }
                    let _ = WTSUnRegisterSessionNotification(hwnd);
                    let _ = DestroyWindow(hwnd);
                }
            })
            .ok();
    }
}

#[cfg(not(any(target_os = "macos", windows)))]
mod platform {
    use super::*;

    pub fn os_idle_seconds() -> f64 {
        0.0
    }

    pub fn is_on_ac_power() -> bool {
        true
    }

    pub fn start_observers(_app: AppHandle) {}
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn activity_decision_table_matches_spec() {
        let base = ActivityInputs {
            window_focused: true,
            os_idle_secs: 10.0,
            has_visible_audible_tab: false,
            has_visible_fullscreen_tab: false,
            recording_active: false,
            keep_unlocked_media: true,
        };
        // Focused + idle < 60s => active
        assert!(is_user_active(&base));
        // Focused + idle >= 60s => inactive
        assert!(!is_user_active(&ActivityInputs { os_idle_secs: 60.0, ..base }));
        // Unfocused even with 0s OS idle (user typing in another app) => inactive
        assert!(!is_user_active(&ActivityInputs {
            window_focused: false,
            os_idle_secs: 0.0,
            ..base
        }));
        // Audible visible tab keeps active only when keep_unlocked_media == true
        assert!(is_user_active(&ActivityInputs {
            window_focused: false,
            os_idle_secs: 120.0,
            has_visible_audible_tab: true,
            keep_unlocked_media: true,
            ..base
        }));
        assert!(!is_user_active(&ActivityInputs {
            window_focused: false,
            os_idle_secs: 120.0,
            has_visible_audible_tab: true,
            keep_unlocked_media: false,
            ..base
        }));
        // Fullscreen visible tab follows keep_unlocked_media
        assert!(is_user_active(&ActivityInputs {
            window_focused: false,
            os_idle_secs: 120.0,
            has_visible_fullscreen_tab: true,
            keep_unlocked_media: true,
            ..base
        }));
        assert!(!is_user_active(&ActivityInputs {
            window_focused: false,
            os_idle_secs: 120.0,
            has_visible_fullscreen_tab: true,
            keep_unlocked_media: false,
            ..base
        }));
        // Recording active counts as active regardless of focus/media
        assert!(is_user_active(&ActivityInputs {
            window_focused: false,
            os_idle_secs: 300.0,
            has_visible_audible_tab: false,
            has_visible_fullscreen_tab: false,
            recording_active: true,
            keep_unlocked_media: false,
        }));
    }

    #[test]
    fn timer_state_machine_warns_clears_locks_and_respects_never() {
        let cfg = LockConfig {
            enabled: true,
            autolock_minutes: 5,
            lock_on_sleep: true,
            keep_unlocked_media: true,
        };
        let t0 = 1_000_000;
        let mut st = LockTimerState::new(t0);
        // Active keeps timer reset
        assert_eq!(st.step(t0 + 100_000, true, &cfg), TimerAction::None);
        // At 4m (T - 60s), warning fires once
        let warn_ts = t0 + 100_000 + (4 * 60_000);
        assert_eq!(
            st.step(warn_ts, false, &cfg),
            TimerAction::EmitWarning { seconds: 60 }
        );
        // Staying inactive doesn't re-emit duplicate warning before timeout
        assert_eq!(st.step(warn_ts + 10_000, false, &cfg), TimerAction::None);
        // Activity during warning clears it
        assert_eq!(st.step(warn_ts + 20_000, true, &cfg), TimerAction::ClearWarning);
        // Reaching full timeout emits planned inactivity lock
        let warn_again = warn_ts + 20_000 + 4 * 60_000;
        assert_eq!(
            st.step(warn_again, false, &cfg),
            TimerAction::EmitWarning { seconds: 60 }
        );
        assert_eq!(
            st.step(warn_again + 60_000, false, &cfg),
            TimerAction::TriggerPlannedLock { reason: "inactivity" }
        );
        // Never (0) disables inactivity timer completely
        let never_cfg = LockConfig {
            autolock_minutes: 0,
            ..cfg
        };
        let mut never_st = LockTimerState::new(t0);
        assert_eq!(never_st.step(t0 + 999_999_999, false, &never_cfg), TimerAction::None);
    }

    #[test]
    fn sleep_and_screen_lock_mapping_handles_macos_and_windows_events() {
        assert_eq!(map_system_event(SystemPowerOrSessionEvent::WillSleep, true), Some("sleep"));
        assert_eq!(
            map_system_event(SystemPowerOrSessionEvent::ScreensDidSleep, true),
            Some("sleep")
        );
        assert_eq!(
            map_system_event(SystemPowerOrSessionEvent::WinPowerSuspend, true),
            Some("sleep")
        );
        assert_eq!(
            map_system_event(SystemPowerOrSessionEvent::ScreenIsLocked, true),
            Some("screen_lock")
        );
        assert_eq!(
            map_system_event(SystemPowerOrSessionEvent::WinSessionLock, true),
            Some("screen_lock")
        );
        assert_eq!(map_system_event(SystemPowerOrSessionEvent::OtherEvent, true), None);
        // Disabled lock_on_sleep suppresses all sleep/lock events
        assert_eq!(map_system_event(SystemPowerOrSessionEvent::WillSleep, false), None);
        assert_eq!(map_system_event(SystemPowerOrSessionEvent::WinSessionLock, false), None);
    }

    #[test]
    fn heartbeat_throttles_under_60s_and_ignores_inactive_or_locked() {
        let cfg = LockConfig {
            enabled: true,
            ..LockConfig::default()
        };
        let mut hb = HeartbeatTracker::default();
        assert!(hb.should_send_heartbeat(1_000, true, false, &cfg));
        assert!(!hb.should_send_heartbeat(30_000, true, false, &cfg));
        assert!(!hb.should_send_heartbeat(55_000, true, false, &cfg));
        assert!(hb.should_send_heartbeat(56_000, true, false, &cfg));
        assert!(!hb.should_send_heartbeat(120_000, false, false, &cfg));
        assert!(!hb.should_send_heartbeat(120_000, true, true, &cfg));
    }

    #[test]
    fn flush_ack_resolves_immediately_and_times_out_when_unacked() {
        let slot = Arc::new(PendingFlushSlot::default());
        slot.arm("tok-ok".into());
        let slot_bg = Arc::clone(&slot);
        std::thread::spawn(move || {
            std::thread::sleep(Duration::from_millis(25));
            assert!(!slot_bg.ack("wrong-tok"));
            assert!(slot_bg.ack("tok-ok"));
        });
        let (acked, waited_ms) = slot.wait_for_ack_or_timeout("tok-ok", 1000);
        assert!(acked);
        assert!(waited_ms < 500);

        slot.arm("tok-miss".into());
        let (acked_miss, waited_miss) = slot.wait_for_ack_or_timeout("tok-miss", 60);
        assert!(!acked_miss);
        assert!(waited_miss >= 50);
    }

    #[test]
    fn v040_power_idle_snapshot_reports_valid_fields() {
        let mon = LockMonitor::new();
        let snap = get_power_idle_snapshot(&mon);
        assert!(snap.idle_seconds >= 0.0 && snap.idle_seconds.is_finite());
        assert!(!snap.locked);
    }
}
