//! v0.23 Device unlock: Touch ID (macOS) and Windows Hello (Windows) for Satz profiles.
//!
//! Security model:
//! - The 6-digit Satz PIN stays the root secret. Device unlock is an opt-in convenience per profile.
//! - The PIN is kept in Rust-owned OS secure storage (macOS login keychain / Windows Credential Manager)
//!   under `DEVICE_UNLOCK_SERVICE`, which the Python sidecar never reads.
//! - `device_unlock` and `device_auth_enroll` ALWAYS run a real OS user-verification prompt first and only
//!   release / store the secret after it succeeds. Every path fails closed (unsupported OS, no hardware,
//!   cancelled prompt, storage errors).
//! - Removing an enrollment needs no prompt (it can only reduce access).

use serde::Serialize;

pub const DEVICE_UNLOCK_SERVICE: &str = "com.satz.browser.device-unlock";

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum DeviceAuthKind {
    /// macOS with an enrolled Touch ID sensor (Apple Watch / login password remain as system fallbacks).
    TouchId,
    /// macOS without usable biometrics: the system prompt asks for the Mac login password.
    DevicePassword,
    /// Windows Hello (fingerprint, face, or Hello PIN).
    WindowsHello,
    /// Unsupported OS, no hardware, not configured, or disabled by policy.
    None,
}

#[derive(Debug, Clone, Serialize)]
pub struct DeviceAuthStatus {
    pub available: bool,
    pub kind: DeviceAuthKind,
    pub enrolled: bool,
    /// Short machine-readable reason when unavailable (e.g. `not_configured`, `unsupported_os`).
    pub reason: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum VerifyOutcome {
    Verified,
    Cancelled,
    Failed(String),
    Unavailable(String),
}

impl VerifyOutcome {
    pub fn into_result(self) -> Result<(), String> {
        match self {
            VerifyOutcome::Verified => Ok(()),
            VerifyOutcome::Cancelled => Err("device_auth_cancelled".into()),
            VerifyOutcome::Failed(why) => Err(format!("device_auth_failed: {why}")),
            VerifyOutcome::Unavailable(why) => Err(format!("device_auth_unavailable: {why}")),
        }
    }
}

/// Only ids that the sidecar profile registry can produce (slug-like); rejects anything else before touching storage.
pub fn valid_profile_id(profile_id: &str) -> bool {
    let p = profile_id.trim();
    !p.is_empty()
        && p.len() <= 96
        && p
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_' || c == '.')
}

pub fn valid_pin(pin: &str) -> bool {
    pin.len() == 6 && pin.chars().all(|c| c.is_ascii_digit())
}

fn clean_reason(reason: &str, fallback: &str) -> String {
    let r: String = reason
        .chars()
        .filter(|c| !c.is_control())
        .take(140)
        .collect::<String>()
        .trim()
        .to_string();
    if r.is_empty() {
        fallback.to_string()
    } else {
        r
    }
}

// ── Secret storage (Rust-owned, never read by the sidecar) ─────────────────

#[cfg(any(target_os = "macos", windows))]
fn entry(profile_id: &str) -> Result<keyring::Entry, String> {
    keyring::Entry::new(DEVICE_UNLOCK_SERVICE, profile_id.trim()).map_err(|e| format!("secure_storage: {e}"))
}

#[cfg(any(target_os = "macos", windows))]
pub fn store_secret(profile_id: &str, pin: &str) -> Result<(), String> {
    entry(profile_id)?.set_password(pin).map_err(|e| format!("secure_storage: {e}"))
}

#[cfg(any(target_os = "macos", windows))]
pub fn load_secret(profile_id: &str) -> Result<Option<String>, String> {
    match entry(profile_id)?.get_password() {
        Ok(v) => Ok(Some(v)),
        Err(keyring::Error::NoEntry) => Ok(None),
        Err(e) => Err(format!("secure_storage: {e}")),
    }
}

#[cfg(any(target_os = "macos", windows))]
pub fn delete_secret(profile_id: &str) -> Result<(), String> {
    match entry(profile_id)?.delete_credential() {
        Ok(()) | Err(keyring::Error::NoEntry) => Ok(()),
        Err(e) => Err(format!("secure_storage: {e}")),
    }
}

#[cfg(not(any(target_os = "macos", windows)))]
pub fn store_secret(_profile_id: &str, _pin: &str) -> Result<(), String> {
    Err("device_auth_unavailable: unsupported_os".into())
}

#[cfg(not(any(target_os = "macos", windows)))]
pub fn load_secret(_profile_id: &str) -> Result<Option<String>, String> {
    Ok(None)
}

#[cfg(not(any(target_os = "macos", windows)))]
pub fn delete_secret(_profile_id: &str) -> Result<(), String> {
    Ok(())
}

fn is_enrolled(profile_id: &str) -> bool {
    matches!(load_secret(profile_id), Ok(Some(ref v)) if valid_pin(v))
}

// ── macOS: LocalAuthentication ─────────────────────────────────────────────

#[cfg(target_os = "macos")]
mod platform {
    use super::{DeviceAuthKind, VerifyOutcome};
    use block2::RcBlock;
    use objc2::runtime::Bool;
    use objc2_foundation::{NSError, NSString};
    use objc2_local_authentication::{LABiometryType, LAContext, LAPolicy};
    use std::sync::mpsc;
    use std::time::Duration;

    // LAError codes (LocalAuthentication/LAError.h)
    const LA_ERR_AUTH_FAILED: isize = -1;
    const LA_ERR_USER_CANCEL: isize = -2;
    const LA_ERR_USER_FALLBACK: isize = -3;
    const LA_ERR_SYSTEM_CANCEL: isize = -4;
    const LA_ERR_APP_CANCEL: isize = -9;

    pub fn availability() -> (DeviceAuthKind, String) {
        unsafe {
            let ctx = LAContext::new();
            let bio_ok = ctx
                .canEvaluatePolicy_error(LAPolicy::DeviceOwnerAuthenticationWithBiometrics)
                .is_ok();
            if bio_ok && ctx.biometryType() == LABiometryType::TouchID {
                return (DeviceAuthKind::TouchId, String::new());
            }
            match ctx.canEvaluatePolicy_error(LAPolicy::DeviceOwnerAuthentication) {
                Ok(()) => (DeviceAuthKind::DevicePassword, "no_biometrics".into()),
                Err(e) => (DeviceAuthKind::None, format!("la_error_{}", e.code())),
            }
        }
    }

    pub fn verify(reason: &str, _hwnd: Option<isize>) -> VerifyOutcome {
        let (kind, why) = availability();
        if kind == DeviceAuthKind::None {
            return VerifyOutcome::Unavailable(why);
        }
        let (tx, rx) = mpsc::channel::<Result<(), isize>>();
        unsafe {
            let ctx = LAContext::new();
            let reply = RcBlock::new(move |ok: Bool, err: *mut NSError| {
                let res = if ok.as_bool() {
                    Ok(())
                } else if err.is_null() {
                    Err(LA_ERR_AUTH_FAILED)
                } else {
                    Err((*err).code())
                };
                let _ = tx.send(res);
            });
            let ns_reason = NSString::from_str(reason);
            // `.deviceOwnerAuthentication`: Touch ID first, with Apple Watch / login password as system fallbacks.
            ctx.evaluatePolicy_localizedReason_reply(LAPolicy::DeviceOwnerAuthentication, &ns_reason, &reply);
            // The reply block fires on a private queue; the system dialog has its own timeout.
            match rx.recv_timeout(Duration::from_secs(180)) {
                Ok(Ok(())) => VerifyOutcome::Verified,
                Ok(Err(code)) if [LA_ERR_USER_CANCEL, LA_ERR_SYSTEM_CANCEL, LA_ERR_APP_CANCEL, LA_ERR_USER_FALLBACK].contains(&code) => {
                    VerifyOutcome::Cancelled
                }
                Ok(Err(code)) => VerifyOutcome::Failed(format!("la_error_{code}")),
                Err(_) => {
                    ctx.invalidate();
                    VerifyOutcome::Failed("timeout".into())
                }
            }
        }
    }
}

// ── Windows: Windows Hello (UserConsentVerifier) ───────────────────────────

#[cfg(windows)]
mod platform {
    use super::{DeviceAuthKind, VerifyOutcome};
    use windows::core::{factory, HSTRING};
    use windows::Security::Credentials::UI::{
        UserConsentVerificationResult, UserConsentVerifier, UserConsentVerifierAvailability,
    };
    use windows::Win32::Foundation::HWND;
    use windows::Win32::System::WinRT::IUserConsentVerifierInterop;
    use windows_future::IAsyncOperation;

    pub fn availability() -> (DeviceAuthKind, String) {
        let res = UserConsentVerifier::CheckAvailabilityAsync().and_then(|op| op.get());
        match res {
            Ok(a) if a == UserConsentVerifierAvailability::Available => (DeviceAuthKind::WindowsHello, String::new()),
            Ok(a) if a == UserConsentVerifierAvailability::DeviceNotPresent => (DeviceAuthKind::None, "device_not_present".into()),
            Ok(a) if a == UserConsentVerifierAvailability::NotConfiguredForUser => (DeviceAuthKind::None, "not_configured".into()),
            Ok(a) if a == UserConsentVerifierAvailability::DisabledByPolicy => (DeviceAuthKind::None, "disabled_by_policy".into()),
            Ok(a) if a == UserConsentVerifierAvailability::DeviceBusy => (DeviceAuthKind::None, "device_busy".into()),
            Ok(_) => (DeviceAuthKind::None, "unknown".into()),
            Err(e) => (DeviceAuthKind::None, format!("winrt_{:#x}", e.code().0)),
        }
    }

    fn request(reason: &str, hwnd: Option<isize>) -> windows::core::Result<UserConsentVerificationResult> {
        let msg = HSTRING::from(reason);
        if let Some(h) = hwnd.filter(|h| *h != 0) {
            // Parent the Hello dialog to the Satz window so it appears in front instead of behind the app.
            let interop = factory::<UserConsentVerifier, IUserConsentVerifierInterop>()?;
            let op: IAsyncOperation<UserConsentVerificationResult> =
                unsafe { interop.RequestVerificationForWindowAsync(HWND(h as *mut core::ffi::c_void), &msg)? };
            return op.get();
        }
        UserConsentVerifier::RequestVerificationAsync(&msg)?.get()
    }

    pub fn verify(reason: &str, hwnd: Option<isize>) -> VerifyOutcome {
        let (kind, why) = availability();
        if kind == DeviceAuthKind::None {
            return VerifyOutcome::Unavailable(why);
        }
        match request(reason, hwnd) {
            Ok(r) if r == UserConsentVerificationResult::Verified => VerifyOutcome::Verified,
            Ok(r) if r == UserConsentVerificationResult::Canceled => VerifyOutcome::Cancelled,
            Ok(r) if r == UserConsentVerificationResult::RetriesExhausted => VerifyOutcome::Failed("retries_exhausted".into()),
            Ok(r) if r == UserConsentVerificationResult::DeviceBusy => VerifyOutcome::Failed("device_busy".into()),
            Ok(r) => VerifyOutcome::Unavailable(format!("result_{}", r.0)),
            Err(e) => VerifyOutcome::Failed(format!("winrt_{:#x}", e.code().0)),
        }
    }
}

#[cfg(not(any(target_os = "macos", windows)))]
mod platform {
    use super::{DeviceAuthKind, VerifyOutcome};

    pub fn availability() -> (DeviceAuthKind, String) {
        (DeviceAuthKind::None, "unsupported_os".into())
    }

    pub fn verify(_reason: &str, _hwnd: Option<isize>) -> VerifyOutcome {
        VerifyOutcome::Unavailable("unsupported_os".into())
    }
}

// ── Tauri commands ──────────────────────────────────────────────────────────

#[cfg(windows)]
fn window_hwnd(window: &tauri::Window) -> Option<isize> {
    window.hwnd().ok().map(|h| h.0 as isize)
}

#[cfg(not(windows))]
fn window_hwnd(_window: &tauri::Window) -> Option<isize> {
    None
}

async fn blocking<T: Send + 'static>(f: impl FnOnce() -> Result<T, String> + Send + 'static) -> Result<T, String> {
    tauri::async_runtime::spawn_blocking(f)
        .await
        .map_err(|e| format!("device_auth_internal: {e}"))?
}

#[tauri::command]
pub async fn device_auth_status(profile_id: Option<String>) -> Result<DeviceAuthStatus, String> {
    blocking(move || {
        let (kind, reason) = platform::availability();
        let pid = profile_id.unwrap_or_default();
        let enrolled = kind != DeviceAuthKind::None && valid_profile_id(&pid) && is_enrolled(&pid);
        Ok(DeviceAuthStatus { available: kind != DeviceAuthKind::None, kind, enrolled, reason })
    })
    .await
}

#[tauri::command]
pub async fn device_auth_enroll(window: tauri::Window, profile_id: String, pin: String, reason: Option<String>) -> Result<DeviceAuthStatus, String> {
    if !valid_profile_id(&profile_id) {
        return Err("invalid_profile_id".into());
    }
    if !valid_pin(&pin) {
        return Err("invalid_pin".into());
    }
    let hwnd = window_hwnd(&window);
    let why = clean_reason(&reason.unwrap_or_default(), "turn on quick unlock for this Satz profile");
    blocking(move || {
        platform::verify(&why, hwnd).into_result()?;
        store_secret(&profile_id, &pin)?;
        let (kind, reason) = platform::availability();
        Ok(DeviceAuthStatus { available: kind != DeviceAuthKind::None, kind, enrolled: true, reason })
    })
    .await
}

/// Runs the OS prompt and, only on success, returns the profile PIN to the webview, which then performs the normal
/// `POST /profile/unlock` (Argon2id + OS-keychain device key). Nothing is returned on cancel or failure.
#[tauri::command]
pub async fn device_unlock(window: tauri::Window, profile_id: String, reason: Option<String>) -> Result<String, String> {
    if !valid_profile_id(&profile_id) {
        return Err("invalid_profile_id".into());
    }
    let hwnd = window_hwnd(&window);
    let why = clean_reason(&reason.unwrap_or_default(), "unlock your Satz profile");
    blocking(move || {
        // Never prompt for a profile that has no usable enrollment.
        match load_secret(&profile_id)? {
            Some(ref v) if valid_pin(v) => {}
            _ => return Err("device_auth_not_enrolled".into()),
        }
        platform::verify(&why, hwnd).into_result()?;
        match load_secret(&profile_id)? {
            Some(pin) if valid_pin(&pin) => Ok(pin),
            _ => Err("device_auth_not_enrolled".into()),
        }
    })
    .await
}

#[tauri::command]
pub async fn device_auth_remove(profile_id: String) -> Result<bool, String> {
    if !valid_profile_id(&profile_id) {
        return Err("invalid_profile_id".into());
    }
    blocking(move || {
        delete_secret(&profile_id)?;
        Ok(true)
    })
    .await
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_device_auth_input_validation() {
        assert!(valid_profile_id("default"));
        assert!(valid_profile_id("alex-mercer_2.home"));
        assert!(!valid_profile_id(""));
        assert!(!valid_profile_id("../etc/passwd"));
        assert!(!valid_profile_id("a b"));
        assert!(!valid_profile_id(&"x".repeat(97)));
        assert!(valid_pin("012345"));
        assert!(!valid_pin("12345"));
        assert!(!valid_pin("12345a"));
        assert!(!valid_pin("١٢٣٤٥٦")); // non-ASCII digits rejected
    }

    #[test]
    fn test_device_auth_outcomes_fail_closed() {
        assert!(VerifyOutcome::Verified.into_result().is_ok());
        assert_eq!(VerifyOutcome::Cancelled.into_result().unwrap_err(), "device_auth_cancelled");
        assert!(VerifyOutcome::Failed("x".into()).into_result().is_err());
        assert!(VerifyOutcome::Unavailable("y".into()).into_result().is_err());
    }

    #[test]
    fn test_device_auth_status_serialization_and_reason_cleanup() {
        let st = DeviceAuthStatus { available: true, kind: DeviceAuthKind::TouchId, enrolled: false, reason: String::new() };
        let v = serde_json::to_value(&st).unwrap();
        assert_eq!(v["kind"], "touch_id");
        assert_eq!(serde_json::to_value(DeviceAuthKind::WindowsHello).unwrap(), "windows_hello");
        assert_eq!(serde_json::to_value(DeviceAuthKind::DevicePassword).unwrap(), "device_password");
        assert_eq!(clean_reason("  ", "fallback"), "fallback");
        assert_eq!(clean_reason("unlock\n\u{0007}now", "f"), "unlocknow");
        assert_eq!(clean_reason(&"r".repeat(300), "f").len(), 140);
    }
}
