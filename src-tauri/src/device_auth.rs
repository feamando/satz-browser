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
pub const DEVICE_UNLOCK_WRAP_SERVICE: &str = "com.satz.browser.device-unlock.wrap";
const WRAPPED_SECRET_PREFIX: &str = "wrapped:v1:";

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

// ── Secret storage & biometry-bound wrapping (Rust-owned) ─────────────────

fn hex_encode(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{:02x}", b)).collect()
}

fn hex_decode(hex_str: &str) -> Option<Vec<u8>> {
    let s = hex_str.trim();
    if s.is_empty() || s.len() % 2 != 0 {
        return None;
    }
    let mut out = Vec::with_capacity(s.len() / 2);
    let raw = s.as_bytes();
    for pair in raw.chunks_exact(2) {
        let hi = match pair[0] {
            b'0'..=b'9' => pair[0] - b'0',
            b'a'..=b'f' => pair[0] - b'a' + 10,
            b'A'..=b'F' => pair[0] - b'A' + 10,
            _ => return None,
        };
        let lo = match pair[1] {
            b'0'..=b'9' => pair[1] - b'0',
            b'a'..=b'f' => pair[1] - b'a' + 10,
            b'A'..=b'F' => pair[1] - b'A' + 10,
            _ => return None,
        };
        out.push((hi << 4) | lo);
    }
    Some(out)
}

fn fill_random_bytes(dst: &mut [u8]) -> Result<(), String> {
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
        let status = BCryptGenRandom(std::ptr::null_mut(), dst.as_mut_ptr(), dst.len() as u32, 0x00000002);
        if status == 0 {
            return Ok(());
        }
    }
    #[cfg(unix)]
    {
        use std::io::Read;
        if let Ok(mut f) = std::fs::File::open("/dev/urandom") {
            if f.read_exact(dst).is_ok() {
                return Ok(());
            }
        }
    }
    Err("secure_rng_unavailable".into())
}

fn derive_pin_keystream(wrap_key: &[u8; 32], profile_id: &str, salt: &[u8; 16], nonce: &[u8; 16]) -> [u8; 32] {
    let mut input = Vec::with_capacity(32 + profile_id.len() + 48);
    input.extend_from_slice(b"satz-device-pin-enc-v1|");
    input.extend_from_slice(profile_id.as_bytes());
    input.push(b'|');
    input.extend_from_slice(salt);
    input.extend_from_slice(nonce);
    input.extend_from_slice(wrap_key);
    crate::sha256_digest(&input)
}

fn wrap_pin_with_key(profile_id: &str, pin: &str, wrap_key: &[u8; 32]) -> Result<String, String> {
    if !valid_profile_id(profile_id) || !valid_pin(pin) {
        return Err("invalid_pin_or_profile".into());
    }
    let mut salt = [0u8; 16];
    let mut nonce = [0u8; 16];
    fill_random_bytes(&mut salt)?;
    fill_random_bytes(&mut nonce)?;
    let ks = derive_pin_keystream(wrap_key, profile_id.trim(), &salt, &nonce);
    let pin_bytes = pin.as_bytes();
    let mut ct = Vec::with_capacity(pin_bytes.len());
    for (i, &b) in pin_bytes.iter().enumerate() {
        ct.push(b ^ ks[i]);
    }
    let salt_hex = hex_encode(&salt);
    let nonce_hex = hex_encode(&nonce);
    let ct_hex = hex_encode(&ct);
    let auth_msg = format!(
        "satz-device-pin-v1|{}|{}|{}|{}",
        profile_id.trim(),
        salt_hex,
        nonce_hex,
        ct_hex
    );
    let tag_hex = crate::hmac_sha256_hex(wrap_key, auth_msg.as_bytes());
    Ok(format!(
        "{WRAPPED_SECRET_PREFIX}{salt_hex}:{nonce_hex}:{ct_hex}:{tag_hex}"
    ))
}

fn parse_wrapped_parts(stored: &str) -> Option<(&str, &str, &str, &str)> {
    let body = stored.strip_prefix(WRAPPED_SECRET_PREFIX)?;
    let parts: Vec<&str> = body.split(':').collect();
    if parts.len() != 4 {
        return None;
    }
    let (salt_hex, nonce_hex, ct_hex, tag_hex) = (parts[0], parts[1], parts[2], parts[3]);
    if salt_hex.len() != 32
        || nonce_hex.len() != 32
        || ct_hex.len() != 12
        || tag_hex.len() != 64
    {
        return None;
    }
    Some((salt_hex, nonce_hex, ct_hex, tag_hex))
}

fn is_wrapped_secret_format(stored: &str) -> bool {
    let Some((s, n, c, t)) = parse_wrapped_parts(stored) else {
        return false;
    };
    hex_decode(s).is_some()
        && hex_decode(n).is_some()
        && hex_decode(c).is_some()
        && hex_decode(t).is_some()
}

fn unwrap_pin_with_key(profile_id: &str, stored: &str, wrap_key: &[u8; 32]) -> Result<String, String> {
    let Some((salt_hex, nonce_hex, ct_hex, tag_hex)) = parse_wrapped_parts(stored) else {
        return Err("invalid_wrapped_pin_envelope".into());
    };
    let expected_msg = format!(
        "satz-device-pin-v1|{}|{}|{}|{}",
        profile_id.trim(),
        salt_hex,
        nonce_hex,
        ct_hex
    );
    let expected_tag = crate::hmac_sha256_hex(wrap_key, expected_msg.as_bytes());
    let norm_tag = tag_hex.to_ascii_lowercase();
    if !crate::constant_time_eq(norm_tag.as_bytes(), expected_tag.as_bytes()) {
        return Err("wrapped_pin_auth_failed".into());
    }
    let salt_vec = hex_decode(salt_hex).ok_or_else(|| "invalid_salt".to_string())?;
    let nonce_vec = hex_decode(nonce_hex).ok_or_else(|| "invalid_nonce".to_string())?;
    let ct_vec = hex_decode(ct_hex).ok_or_else(|| "invalid_ct".to_string())?;
    let mut salt = [0u8; 16];
    let mut nonce = [0u8; 16];
    salt.copy_from_slice(&salt_vec);
    nonce.copy_from_slice(&nonce_vec);
    let ks = derive_pin_keystream(wrap_key, profile_id.trim(), &salt, &nonce);
    let mut pin_bytes = Vec::with_capacity(ct_vec.len());
    for (i, &b) in ct_vec.iter().enumerate() {
        pin_bytes.push(b ^ ks[i]);
    }
    let pin = String::from_utf8(pin_bytes).map_err(|_| "wrapped_pin_utf8_invalid".to_string())?;
    if !valid_pin(&pin) {
        return Err("wrapped_pin_invalid".into());
    }
    Ok(pin)
}

#[cfg(any(target_os = "macos", windows))]
fn entry(profile_id: &str) -> Result<keyring::Entry, String> {
    keyring::Entry::new(DEVICE_UNLOCK_SERVICE, profile_id.trim()).map_err(|e| format!("secure_storage: {e}"))
}

#[cfg(any(target_os = "macos", windows))]
fn wrap_entry(profile_id: &str) -> Result<keyring::Entry, String> {
    keyring::Entry::new(DEVICE_UNLOCK_WRAP_SERVICE, profile_id.trim()).map_err(|e| format!("secure_storage: {e}"))
}

#[cfg(any(target_os = "macos", windows))]
pub fn store_raw_secret(profile_id: &str, raw: &str) -> Result<(), String> {
    entry(profile_id)?.set_password(raw).map_err(|e| format!("secure_storage: {e}"))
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
    platform::delete_platform_wrapping_key(profile_id);
    let _ = match wrap_entry(profile_id) {
        Ok(e) => match e.delete_credential() {
            Ok(()) | Err(keyring::Error::NoEntry) => Ok(()),
            Err(err) => Err(format!("secure_storage: {err}")),
        },
        Err(err) => Err(err),
    };
    match entry(profile_id)?.delete_credential() {
        Ok(()) | Err(keyring::Error::NoEntry) => Ok(()),
        Err(e) => Err(format!("secure_storage: {e}")),
    }
}

#[cfg(not(any(target_os = "macos", windows)))]
pub fn store_raw_secret(_profile_id: &str, _raw: &str) -> Result<(), String> {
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

fn is_valid_enrolled_secret(stored: &str) -> bool {
    valid_pin(stored) || is_wrapped_secret_format(stored)
}

fn is_enrolled(profile_id: &str) -> bool {
    matches!(load_secret(profile_id), Ok(Some(ref v)) if is_valid_enrolled_secret(v))
}

#[cfg(test)]
trait WrapSecretBackend {
    fn load_raw(&mut self, profile_id: &str) -> Result<Option<String>, String>;
    fn store_raw(&mut self, profile_id: &str, raw: &str) -> Result<(), String>;
    fn store_key(&mut self, profile_id: &str, key: &[u8; 32]) -> Result<(), String>;
    fn load_key(&mut self, profile_id: &str) -> Result<[u8; 32], String>;
}

#[cfg(test)]
fn unlock_or_migrate_with_ops(
    backend: &mut dyn WrapSecretBackend,
    profile_id: &str,
) -> Result<(String, bool), String> {
    let raw = backend
        .load_raw(profile_id)?
        .ok_or_else(|| "device_auth_not_enrolled".to_string())?;
    if valid_pin(&raw) {
        let mut wrap_key = [0u8; 32];
        fill_random_bytes(&mut wrap_key)?;
        backend.store_key(profile_id, &wrap_key)?;
        let wrapped = wrap_pin_with_key(profile_id, &raw, &wrap_key)?;
        backend.store_raw(profile_id, &wrapped)?;
        return Ok((raw, true));
    }
    if is_wrapped_secret_format(&raw) {
        let wrap_key = backend.load_key(profile_id)?;
        let pin = unwrap_pin_with_key(profile_id, &raw, &wrap_key)?;
        return Ok((pin, false));
    }
    Err("device_auth_not_enrolled".into())
}

// ── macOS: LocalAuthentication ─────────────────────────────────────────────

#[cfg(target_os = "macos")]
mod platform {
    use super::{
        fill_random_bytes, hex_decode, hex_encode, load_secret, store_raw_secret,
        unwrap_pin_with_key, valid_pin, wrap_entry, wrap_pin_with_key, is_wrapped_secret_format,
        DeviceAuthKind, VerifyOutcome, DEVICE_UNLOCK_WRAP_SERVICE,
    };
    use block2::RcBlock;
    use core::ffi::c_void;
    use objc2::rc::Retained;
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

    const ERR_SEC_SUCCESS: i32 = 0;
    const ERR_SEC_MISSING_ENTITLEMENT: i32 = -34018;
    const K_SEC_ACCESS_CONTROL_USER_PRESENCE: usize = 1 << 0;

    type CFAllocatorRef = *const c_void;
    type CFTypeRef = *const c_void;
    type CFDataRef = *const c_void;
    type CFStringRef = *const c_void;
    type CFDictionaryRef = *const c_void;
    type CFIndex = isize;

    #[link(name = "CoreFoundation", kind = "framework")]
    extern "C" {
        static kCFAllocatorDefault: CFAllocatorRef;
        static kCFBooleanTrue: CFTypeRef;
        static kCFTypeDictionaryKeyCallBacks: c_void;
        static kCFTypeDictionaryValueCallBacks: c_void;
        fn CFRelease(cf: CFTypeRef);
        fn CFDataCreate(allocator: CFAllocatorRef, bytes: *const u8, length: CFIndex) -> CFDataRef;
        fn CFDataGetLength(the_data: CFDataRef) -> CFIndex;
        fn CFDataGetBytePtr(the_data: CFDataRef) -> *const u8;
        fn CFStringCreateWithBytes(
            alloc: CFAllocatorRef,
            bytes: *const u8,
            num_bytes: CFIndex,
            encoding: u32,
            is_external: u8,
        ) -> CFStringRef;
        fn CFDictionaryCreate(
            allocator: CFAllocatorRef,
            keys: *const CFTypeRef,
            values: *const CFTypeRef,
            num_values: CFIndex,
            key_callbacks: *const c_void,
            value_callbacks: *const c_void,
        ) -> CFDictionaryRef;
    }

    #[link(name = "Security", kind = "framework")]
    extern "C" {
        static kSecClass: CFTypeRef;
        static kSecClassGenericPassword: CFTypeRef;
        static kSecAttrService: CFTypeRef;
        static kSecAttrAccount: CFTypeRef;
        static kSecAttrAccessControl: CFTypeRef;
        static kSecAttrAccessibleWhenUnlockedThisDeviceOnly: CFTypeRef;
        static kSecUseDataProtectionKeychain: CFTypeRef;
        static kSecUseAuthenticationContext: CFTypeRef;
        static kSecValueData: CFTypeRef;
        static kSecReturnData: CFTypeRef;
        static kSecMatchLimit: CFTypeRef;
        static kSecMatchLimitOne: CFTypeRef;
        fn SecAccessControlCreateWithFlags(
            allocator: CFAllocatorRef,
            protection: CFTypeRef,
            flags: usize,
            error: *mut CFTypeRef,
        ) -> CFTypeRef;
        fn SecItemAdd(attributes: CFDictionaryRef, result: *mut CFTypeRef) -> i32;
        fn SecItemCopyMatching(query: CFDictionaryRef, result: *mut CFTypeRef) -> i32;
        fn SecItemDelete(query: CFDictionaryRef) -> i32;
    }

    unsafe fn cf_str(s: &str) -> CFStringRef {
        // kCFStringEncodingUTF8 = 0x08000100
        CFStringCreateWithBytes(
            kCFAllocatorDefault,
            s.as_ptr(),
            s.len() as CFIndex,
            0x0800_0100,
            0,
        )
    }

    #[cfg(test)]
    pub(crate) fn create_user_presence_acl_handle() -> bool {
        unsafe {
            let mut err: CFTypeRef = std::ptr::null();
            let ac = SecAccessControlCreateWithFlags(
                kCFAllocatorDefault,
                kSecAttrAccessibleWhenUnlockedThisDeviceOnly,
                K_SEC_ACCESS_CONTROL_USER_PRESENCE,
                &mut err,
            );
            let ok = !ac.is_null();
            if !ac.is_null() {
                CFRelease(ac);
            }
            if !err.is_null() {
                CFRelease(err);
            }
            ok
        }
    }

    fn delete_dp_keychain_item(profile_id: &str) {
        unsafe {
            let svc = cf_str(DEVICE_UNLOCK_WRAP_SERVICE);
            let acct = cf_str(profile_id.trim());
            let keys = [kSecClass, kSecAttrService, kSecAttrAccount, kSecUseDataProtectionKeychain];
            let vals = [kSecClassGenericPassword, svc, acct, kCFBooleanTrue];
            let q = CFDictionaryCreate(
                kCFAllocatorDefault,
                keys.as_ptr(),
                vals.as_ptr(),
                keys.len() as CFIndex,
                &kCFTypeDictionaryKeyCallBacks as *const c_void,
                &kCFTypeDictionaryValueCallBacks as *const c_void,
            );
            if !q.is_null() {
                let _ = SecItemDelete(q);
                CFRelease(q);
            }
            if !svc.is_null() {
                CFRelease(svc);
            }
            if !acct.is_null() {
                CFRelease(acct);
            }
        }
    }

    fn store_dp_keychain_wrap_key(
        profile_id: &str,
        key: &[u8; 32],
        ctx: &Retained<LAContext>,
    ) -> Result<(), i32> {
        delete_dp_keychain_item(profile_id);
        unsafe {
            let mut err: CFTypeRef = std::ptr::null();
            let ac = SecAccessControlCreateWithFlags(
                kCFAllocatorDefault,
                kSecAttrAccessibleWhenUnlockedThisDeviceOnly,
                K_SEC_ACCESS_CONTROL_USER_PRESENCE,
                &mut err,
            );
            if !err.is_null() {
                CFRelease(err);
            }
            if ac.is_null() {
                return Err(-50);
            }
            let svc = cf_str(DEVICE_UNLOCK_WRAP_SERVICE);
            let acct = cf_str(profile_id.trim());
            let data = CFDataCreate(kCFAllocatorDefault, key.as_ptr(), key.len() as CFIndex);
            let ctx_ptr = Retained::as_ptr(ctx).cast::<c_void>();
            let keys = [
                kSecClass,
                kSecAttrService,
                kSecAttrAccount,
                kSecAttrAccessControl,
                kSecUseDataProtectionKeychain,
                kSecUseAuthenticationContext,
                kSecValueData,
            ];
            let vals = [
                kSecClassGenericPassword,
                svc,
                acct,
                ac,
                kCFBooleanTrue,
                ctx_ptr,
                data,
            ];
            let dict = CFDictionaryCreate(
                kCFAllocatorDefault,
                keys.as_ptr(),
                vals.as_ptr(),
                keys.len() as CFIndex,
                &kCFTypeDictionaryKeyCallBacks as *const c_void,
                &kCFTypeDictionaryValueCallBacks as *const c_void,
            );
            let status = if dict.is_null() {
                -50
            } else {
                let s = SecItemAdd(dict, std::ptr::null_mut());
                CFRelease(dict);
                s
            };
            CFRelease(ac);
            if !svc.is_null() {
                CFRelease(svc);
            }
            if !acct.is_null() {
                CFRelease(acct);
            }
            if !data.is_null() {
                CFRelease(data);
            }
            if status == ERR_SEC_SUCCESS {
                Ok(())
            } else {
                Err(status)
            }
        }
    }

    fn load_dp_keychain_wrap_key(
        profile_id: &str,
        ctx: &Retained<LAContext>,
    ) -> Result<[u8; 32], i32> {
        unsafe {
            let svc = cf_str(DEVICE_UNLOCK_WRAP_SERVICE);
            let acct = cf_str(profile_id.trim());
            let ctx_ptr = Retained::as_ptr(ctx).cast::<c_void>();
            let keys = [
                kSecClass,
                kSecAttrService,
                kSecAttrAccount,
                kSecUseDataProtectionKeychain,
                kSecUseAuthenticationContext,
                kSecReturnData,
                kSecMatchLimit,
            ];
            let vals = [
                kSecClassGenericPassword,
                svc,
                acct,
                kCFBooleanTrue,
                ctx_ptr,
                kCFBooleanTrue,
                kSecMatchLimitOne,
            ];
            let query = CFDictionaryCreate(
                kCFAllocatorDefault,
                keys.as_ptr(),
                vals.as_ptr(),
                keys.len() as CFIndex,
                &kCFTypeDictionaryKeyCallBacks as *const c_void,
                &kCFTypeDictionaryValueCallBacks as *const c_void,
            );
            let mut result: CFTypeRef = std::ptr::null();
            let status = if query.is_null() {
                -50
            } else {
                let s = SecItemCopyMatching(query, &mut result);
                CFRelease(query);
                s
            };
            if !svc.is_null() {
                CFRelease(svc);
            }
            if !acct.is_null() {
                CFRelease(acct);
            }
            if status != ERR_SEC_SUCCESS || result.is_null() {
                if !result.is_null() {
                    CFRelease(result);
                }
                return Err(if status == ERR_SEC_SUCCESS { -25300 } else { status });
            }
            let len = CFDataGetLength(result);
            let ptr = CFDataGetBytePtr(result);
            let mut out = [0u8; 32];
            let valid = len == 32 && !ptr.is_null();
            if valid {
                let slice = std::slice::from_raw_parts(ptr, 32);
                out.copy_from_slice(slice);
            }
            CFRelease(result);
            if valid {
                Ok(out)
            } else {
                Err(-25300)
            }
        }
    }

    pub fn delete_platform_wrapping_key(profile_id: &str) {
        delete_dp_keychain_item(profile_id);
    }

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

    fn verify_with_context(reason: &str) -> Result<Retained<LAContext>, VerifyOutcome> {
        let (kind, why) = availability();
        if kind == DeviceAuthKind::None {
            return Err(VerifyOutcome::Unavailable(why));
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
                Ok(Ok(())) => Ok(ctx),
                Ok(Err(code)) if [LA_ERR_USER_CANCEL, LA_ERR_SYSTEM_CANCEL, LA_ERR_APP_CANCEL, LA_ERR_USER_FALLBACK].contains(&code) => {
                    Err(VerifyOutcome::Cancelled)
                }
                Ok(Err(code)) => Err(VerifyOutcome::Failed(format!("la_error_{code}"))),
                Err(_) => {
                    ctx.invalidate();
                    Err(VerifyOutcome::Failed("timeout".into()))
                }
            }
        }
    }

    fn store_wrapping_key_for_ctx(
        profile_id: &str,
        key: &[u8; 32],
        ctx: &Retained<LAContext>,
    ) -> Result<(), String> {
        match store_dp_keychain_wrap_key(profile_id, key, ctx) {
            Ok(()) => Ok(()),
            // Unsigned local dev builds lack Data Protection Keychain entitlements (-34018):
            // store wrapping key in login keychain only after LAContext verification succeeded.
            Err(ERR_SEC_MISSING_ENTITLEMENT) => wrap_entry(profile_id)?
                .set_password(&hex_encode(key))
                .map_err(|e| format!("secure_storage: {e}")),
            Err(code) => Err(format!("secure_storage_sec_{code}")),
        }
    }

    fn load_wrapping_key_for_ctx(
        profile_id: &str,
        ctx: &Retained<LAContext>,
    ) -> Result<[u8; 32], String> {
        match load_dp_keychain_wrap_key(profile_id, ctx) {
            Ok(k) => return Ok(k),
            Err(ERR_SEC_MISSING_ENTITLEMENT) | Err(-25300) => {}
            Err(code) => return Err(format!("secure_storage_sec_{code}")),
        }
        let hex_key = match wrap_entry(profile_id)?.get_password() {
            Ok(v) => v,
            Err(keyring::Error::NoEntry) => return Err("device_auth_not_enrolled".into()),
            Err(e) => return Err(format!("secure_storage: {e}")),
        };
        let raw = hex_decode(&hex_key).ok_or_else(|| "invalid_wrapping_key".to_string())?;
        if raw.len() != 32 {
            return Err("invalid_wrapping_key".into());
        }
        let mut out = [0u8; 32];
        out.copy_from_slice(&raw);
        Ok(out)
    }

    pub fn enroll_and_store_pin(profile_id: &str, pin: &str, reason: &str, _hwnd: Option<isize>) -> Result<(), String> {
        let ctx = verify_with_context(reason).map_err(|o| o.into_result().unwrap_err())?;
        let mut wrap_key = [0u8; 32];
        fill_random_bytes(&mut wrap_key)?;
        store_wrapping_key_for_ctx(profile_id, &wrap_key, &ctx)?;
        let wrapped = wrap_pin_with_key(profile_id, pin, &wrap_key)?;
        store_raw_secret(profile_id, &wrapped)
    }

    pub fn unlock_and_unwrap_pin(profile_id: &str, reason: &str, _hwnd: Option<isize>) -> Result<String, String> {
        let stored = load_secret(profile_id)?.ok_or_else(|| "device_auth_not_enrolled".to_string())?;
        if !valid_pin(&stored) && !is_wrapped_secret_format(&stored) {
            return Err("device_auth_not_enrolled".into());
        }
        let ctx = verify_with_context(reason).map_err(|o| o.into_result().unwrap_err())?;
        if valid_pin(&stored) {
            let mut wrap_key = [0u8; 32];
            fill_random_bytes(&mut wrap_key)?;
            store_wrapping_key_for_ctx(profile_id, &wrap_key, &ctx)?;
            let wrapped = wrap_pin_with_key(profile_id, &stored, &wrap_key)?;
            store_raw_secret(profile_id, &wrapped)?;
            return Ok(stored);
        }
        let wrap_key = load_wrapping_key_for_ctx(profile_id, &ctx)?;
        unwrap_pin_with_key(profile_id, &stored, &wrap_key)
    }
}

// ── Windows: Windows Hello KeyCredentialManager / UserConsentVerifier + DPAPI ──

#[cfg(windows)]
mod platform {
    use super::{
        fill_random_bytes, hex_decode, hex_encode, load_secret, store_raw_secret,
        unwrap_pin_with_key, valid_pin, wrap_entry, wrap_pin_with_key, is_wrapped_secret_format,
        DeviceAuthKind, VerifyOutcome,
    };
    use windows::core::{factory, Array, HSTRING};
    use windows::Security::Credentials::{
        KeyCredentialCreationOption, KeyCredentialManager, KeyCredentialStatus,
    };
    use windows::Security::Credentials::UI::{
        UserConsentVerificationResult, UserConsentVerifier, UserConsentVerifierAvailability,
    };
    use windows::Security::Cryptography::CryptographicBuffer;
    use windows::Win32::Foundation::{LocalFree, HLOCAL, HWND};
    use windows::Win32::Security::Cryptography::{
        CryptProtectData, CryptUnprotectData, CRYPT_INTEGER_BLOB,
    };
    use windows::Win32::System::WinRT::IUserConsentVerifierInterop;
    use windows_future::IAsyncOperation;

    const CRYPTPROTECT_UI_FORBIDDEN: u32 = 0x1;

    fn key_credential_name(profile_id: &str) -> HSTRING {
        HSTRING::from(format!("com.satz.browser.hello.{}", profile_id.trim()))
    }

    fn dpapi_protect(plain: &[u8]) -> Result<Vec<u8>, String> {
        let mut in_blob = CRYPT_INTEGER_BLOB {
            cbData: plain.len() as u32,
            pbData: plain.as_ptr() as *mut u8,
        };
        let mut out_blob = CRYPT_INTEGER_BLOB::default();
        let desc = HSTRING::from("satz-device-wrap");
        unsafe {
            CryptProtectData(
                &mut in_blob,
                &desc,
                None,
                None,
                None,
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut out_blob,
            )
            .map_err(|e| format!("dpapi_protect: {e}"))?;
            let slice = std::slice::from_raw_parts(out_blob.pbData, out_blob.cbData as usize);
            let out = slice.to_vec();
            let _ = LocalFree(Some(HLOCAL(out_blob.pbData as *mut _)));
            Ok(out)
        }
    }

    fn dpapi_unprotect(cipher: &[u8]) -> Result<Vec<u8>, String> {
        let mut in_blob = CRYPT_INTEGER_BLOB {
            cbData: cipher.len() as u32,
            pbData: cipher.as_ptr() as *mut u8,
        };
        let mut out_blob = CRYPT_INTEGER_BLOB::default();
        unsafe {
            CryptUnprotectData(
                &mut in_blob,
                None,
                None,
                None,
                None,
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut out_blob,
            )
            .map_err(|e| format!("dpapi_unprotect: {e}"))?;
            let slice = std::slice::from_raw_parts(out_blob.pbData, out_blob.cbData as usize);
            let out = slice.to_vec();
            let _ = LocalFree(Some(HLOCAL(out_blob.pbData as *mut _)));
            Ok(out)
        }
    }

    fn derive_hello_bound_key(profile_id: &str, dpapi_seed: &[u8; 32], create_new: bool) -> Result<[u8; 32], String> {
        let cred_name = key_credential_name(profile_id);
        let retrieval = if create_new {
            KeyCredentialManager::RequestCreateAsync(&cred_name, KeyCredentialCreationOption::ReplaceExisting)
                .and_then(|op| op.get())
                .map_err(|e| format!("device_auth_failed: {e}"))?
        } else {
            KeyCredentialManager::OpenAsync(&cred_name)
                .and_then(|op| op.get())
                .map_err(|e| format!("device_auth_failed: {e}"))?
        };
        let status = retrieval.Status().map_err(|e| format!("device_auth_failed: {e}"))?;
        if status == KeyCredentialStatus::UserCanceled {
            return Err("device_auth_cancelled".into());
        }
        if status != KeyCredentialStatus::Success {
            return Err(format!("device_auth_failed: hello_status_{}", status.0));
        }
        let cred = retrieval.Credential().map_err(|e| format!("device_auth_failed: {e}"))?;
        let challenge = format!("satz-hello-wrap-v1|{}", profile_id.trim());
        let buf = CryptographicBuffer::CreateFromByteArray(challenge.as_bytes())
            .map_err(|e| format!("device_auth_failed: {e}"))?;
        let sign_res = cred
            .RequestSignAsync(&buf)
            .and_then(|op| op.get())
            .map_err(|e| format!("device_auth_failed: {e}"))?;
        let sign_status = sign_res.Status().map_err(|e| format!("device_auth_failed: {e}"))?;
        if sign_status == KeyCredentialStatus::UserCanceled {
            return Err("device_auth_cancelled".into());
        }
        if sign_status != KeyCredentialStatus::Success {
            return Err(format!("device_auth_failed: sign_status_{}", sign_status.0));
        }
        let sig_buf = sign_res.Result().map_err(|e| format!("device_auth_failed: {e}"))?;
        let mut sig_arr = Array::<u8>::new();
        CryptographicBuffer::CopyToByteArray(&sig_buf, &mut sig_arr)
            .map_err(|e| format!("device_auth_failed: {e}"))?;
        let mut mix = Vec::with_capacity(32 + sig_arr.len());
        mix.extend_from_slice(dpapi_seed);
        mix.extend_from_slice(&sig_arr);
        Ok(crate::sha256_digest(&mix))
    }

    pub fn delete_platform_wrapping_key(profile_id: &str) {
        if let Ok(op) = KeyCredentialManager::DeleteAsync(&key_credential_name(profile_id)) {
            let _ = op.get();
        }
    }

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

    fn store_dpapi_seed(profile_id: &str, seed: &[u8; 32], mode_prefix: &str) -> Result<(), String> {
        let sealed = dpapi_protect(seed)?;
        wrap_entry(profile_id)?
            .set_password(&format!("{mode_prefix}:{}", hex_encode(&sealed)))
            .map_err(|e| format!("secure_storage: {e}"))
    }

    fn load_dpapi_seed(profile_id: &str) -> Result<(String, [u8; 32]), String> {
        let raw = match wrap_entry(profile_id)?.get_password() {
            Ok(v) => v,
            Err(keyring::Error::NoEntry) => return Err("device_auth_not_enrolled".into()),
            Err(e) => return Err(format!("secure_storage: {e}")),
        };
        let (mode, hex_part) = raw
            .split_once(':')
            .ok_or_else(|| "invalid_wrapping_key".to_string())?;
        let sealed = hex_decode(hex_part).ok_or_else(|| "invalid_wrapping_key".to_string())?;
        let plain = dpapi_unprotect(&sealed)?;
        if plain.len() != 32 {
            return Err("invalid_wrapping_key".into());
        }
        let mut seed = [0u8; 32];
        seed.copy_from_slice(&plain);
        Ok((mode.to_string(), seed))
    }

    pub fn enroll_and_store_pin(profile_id: &str, pin: &str, reason: &str, hwnd: Option<isize>) -> Result<(), String> {
        verify(reason, hwnd).into_result()?;
        let mut seed = [0u8; 32];
        fill_random_bytes(&mut seed)?;
        let hello_supported = KeyCredentialManager::IsSupportedAsync()
            .and_then(|op| op.get())
            .unwrap_or(false);
        let wrap_key = if hello_supported {
            match derive_hello_bound_key(profile_id, &seed, true) {
                Ok(k) => {
                    store_dpapi_seed(profile_id, &seed, "hello_v1")?;
                    k
                }
                Err(err) if err == "device_auth_cancelled" => return Err(err),
                Err(_) => {
                    store_dpapi_seed(profile_id, &seed, "dpapi_v1")?;
                    seed
                }
            }
        } else {
            store_dpapi_seed(profile_id, &seed, "dpapi_v1")?;
            seed
        };
        let wrapped = wrap_pin_with_key(profile_id, pin, &wrap_key)?;
        store_raw_secret(profile_id, &wrapped)
    }

    pub fn unlock_and_unwrap_pin(profile_id: &str, reason: &str, hwnd: Option<isize>) -> Result<String, String> {
        let stored = load_secret(profile_id)?.ok_or_else(|| "device_auth_not_enrolled".to_string())?;
        if !valid_pin(&stored) && !is_wrapped_secret_format(&stored) {
            return Err("device_auth_not_enrolled".into());
        }
        verify(reason, hwnd).into_result()?;
        if valid_pin(&stored) {
            enroll_and_store_pin(profile_id, &stored, reason, hwnd)?;
            return Ok(stored);
        }
        let (mode, seed) = load_dpapi_seed(profile_id)?;
        let wrap_key = if mode == "hello_v1" {
            derive_hello_bound_key(profile_id, &seed, false)?
        } else {
            seed
        };
        unwrap_pin_with_key(profile_id, &stored, &wrap_key)
    }
}

#[cfg(not(any(target_os = "macos", windows)))]
mod platform {
    use super::{DeviceAuthKind, VerifyOutcome};

    pub fn delete_platform_wrapping_key(_profile_id: &str) {}

    pub fn availability() -> (DeviceAuthKind, String) {
        (DeviceAuthKind::None, "unsupported_os".into())
    }

    pub fn verify(_reason: &str, _hwnd: Option<isize>) -> VerifyOutcome {
        VerifyOutcome::Unavailable("unsupported_os".into())
    }

    pub fn enroll_and_store_pin(_profile_id: &str, _pin: &str, _reason: &str, _hwnd: Option<isize>) -> Result<(), String> {
        Err("device_auth_unavailable: unsupported_os".into())
    }

    pub fn unlock_and_unwrap_pin(_profile_id: &str, _reason: &str, _hwnd: Option<isize>) -> Result<String, String> {
        Err("device_auth_unavailable: unsupported_os".into())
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
        platform::enroll_and_store_pin(&profile_id, &pin, &why, hwnd)?;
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
    blocking(move || platform::unlock_and_unwrap_pin(&profile_id, &why, hwnd)).await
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
        assert!(valid_profile_id("550e8400-e29b-41d4-a716-446655440000"));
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

    #[test]
    fn test_biometry_pin_wrapping_tamper_and_legacy_migration() {
        let pid = "550e8400-e29b-41d4-a716-446655440000";
        let mut wrap_key = [0u8; 32];
        fill_random_bytes(&mut wrap_key).unwrap();

        let wrapped = wrap_pin_with_key(pid, "246810", &wrap_key).unwrap();
        assert!(wrapped.starts_with(WRAPPED_SECRET_PREFIX));
        assert!(!valid_pin(&wrapped));
        assert!(is_wrapped_secret_format(&wrapped));
        assert!(is_valid_enrolled_secret(&wrapped));
        assert_eq!(unwrap_pin_with_key(pid, &wrapped, &wrap_key).unwrap(), "246810");

        // Wrong profile_id AAD or tampered MAC fails closed
        assert!(unwrap_pin_with_key("other-profile-uuid", &wrapped, &wrap_key).is_err());
        let mut tampered = wrapped.clone();
        let last = if tampered.ends_with('0') { '1' } else { '0' };
        tampered.pop();
        tampered.push(last);
        assert!(unwrap_pin_with_key(pid, &tampered, &wrap_key).is_err());

        // Legacy plaintext entry migrates to wrapped envelope on first unlock
        struct MockBackend {
            secrets: std::collections::HashMap<String, String>,
            keys: std::collections::HashMap<String, [u8; 32]>,
        }
        impl WrapSecretBackend for MockBackend {
            fn load_raw(&mut self, profile_id: &str) -> Result<Option<String>, String> {
                Ok(self.secrets.get(profile_id).cloned())
            }
            fn store_raw(&mut self, profile_id: &str, raw: &str) -> Result<(), String> {
                self.secrets.insert(profile_id.to_string(), raw.to_string());
                Ok(())
            }
            fn store_key(&mut self, profile_id: &str, key: &[u8; 32]) -> Result<(), String> {
                self.keys.insert(profile_id.to_string(), *key);
                Ok(())
            }
            fn load_key(&mut self, profile_id: &str) -> Result<[u8; 32], String> {
                self.keys.get(profile_id).copied().ok_or_else(|| "missing".into())
            }
        }
        let mut backend = MockBackend {
            secrets: std::collections::HashMap::from([(pid.to_string(), "135790".to_string())]),
            keys: std::collections::HashMap::new(),
        };

        let (pin1, migrated) = unlock_or_migrate_with_ops(&mut backend, pid).unwrap();
        assert_eq!(pin1, "135790");
        assert!(migrated);
        let upgraded = backend.secrets.get(pid).unwrap();
        assert!(is_wrapped_secret_format(upgraded));
        assert!(is_valid_enrolled_secret(upgraded));

        let (pin2, migrated2) = unlock_or_migrate_with_ops(&mut backend, pid).unwrap();
        assert_eq!(pin2, "135790");
        assert!(!migrated2);

        #[cfg(target_os = "macos")]
        assert!(platform::create_user_presence_acl_handle());
    }
}
