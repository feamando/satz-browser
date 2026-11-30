# Satz v0.23 Notes: Device Unlock with Touch ID & Windows Hello

Plan: `dev/plans/v0.23-device-unlock/v1.md` · Checklist: `dev/plans/v0.23-device-unlock/tasks.md` · Target: `v0.5.7`

## Scope & Preserved Invariants
- The 6-digit Satz PIN stays the root secret. Vault crypto (Argon2id + HKDF-SHA256 + AES-256-GCM bound to the OS-keychain device key), `.satzprofile` portability, and wrong-PIN lockout are unchanged.
- Device unlock is opt-in per profile. The sidecar holds no secret that opens a profile without the PIN.
- No new UI dashes or raw hex, and the i18n catalog stays synced (1685 keys, 0 errors).

## Security Fix (shipped through 0.5.6)
"Touch ID / keychain unlock" never verified the user:
- `unlock_with_keychain` ran an `osascript` `canEvaluatePolicy` check, discarded the result, then unlocked with a PIN copy stored in the OS keyring (`<acct>:touchid_pin`). Its fast path skipped Argon2id entirely by using a cached vault DEK (`<acct>:vault_key_v1`).
- Both secrets were re-saved on every unlock and every vault write.
- Any webview JS holding `X-Satz-Token` could call `POST /profile/unlock_keychain`.
- Result: one click at a logged-in session opened the profile.

## Milestone Log

### D1 · Rust Device-Auth Module
- **Files:** `src-tauri/src/device_auth.rs`, `src-tauri/src/lib.rs`, `src-tauri/Cargo.toml`
- **Commands:** `device_auth_status`, `device_auth_enroll`, `device_unlock`, `device_auth_remove`.
  - Enroll and unlock always run a real OS prompt first, and only then store or release the secret. Every path fails closed.
  - Unsupported OS, missing hardware, a cancelled prompt, or a storage error all return an error, never a secret.
  - Profile ids and PINs are validated before storage is touched.
- **macOS:** `objc2-local-authentication` `LAContext.evaluatePolicy(.deviceOwnerAuthentication)` (Touch ID, with Apple Watch and login password as system fallbacks). `canEvaluatePolicy(.deviceOwnerAuthenticationWithBiometrics)` and `biometryType` pick the "Touch ID" or "Mac password" label.
- **Windows:** Windows Hello through `IUserConsentVerifierInterop::RequestVerificationForWindowAsync` (parented to the Satz window), with `UserConsentVerifier::RequestVerificationAsync` as fallback and `CheckAvailabilityAsync` for status (`not_configured`, `disabled_by_policy`, and so on).
- **Storage:** Rust-owned via `keyring` 3.6.3 (macOS login keychain / Windows Credential Manager) under service `com.satz.browser.device-unlock`, which the sidecar never reads.
- **Dependencies:** new `keyring =3.6.3`, `objc2-local-authentication =0.3.2`, and `windows-future =0.2.1`, plus `windows` features `Security_Credentials_UI`, `Foundation`, `Win32_System_WinRT` and `Win32_Foundation`. The Windows Hello code type-checks against those exact pinned crates (scratch crate, `--target x86_64-pc-windows-msvc`); the full Windows build is verified by CI `windows-latest`.

### D2 · Sidecar Hardening
- **Files:** `sidecar/satz_passwords.py`
- `_save_touchid_pin` and `_save_cached_vault_key` now purge instead of storing.
- `_purge_all_legacy_quick_unlock_secrets()` runs at manager start-up, which removes legacy secrets from existing installs on first launch.
- `unlock_with_keychain` purges, then raises `PermissionError`, so `POST /profile/unlock_keychain` can no longer unlock anything.

### D3 · Frontend
- **Files:** `src/device_unlock.ts` (new), `src/api.ts`, `src/main.ts`, `src/knowledge.ts`, `src/profile_prompt.ts`, `src/chat.ts`, `src/i18n/catalog.ts`
- `sidecarUnlockProfileKeychain` (shared by every unlock button) now runs the OS prompt in Rust, receives the PIN, then performs the normal `POST /profile/unlock` with streamed progress.
  - If the saved PIN fails with an invalid-PIN error (PIN changed), the stale enrollment is removed and the user is told.
  - Lockout errors are left alone.
- Unlock buttons in Settings, the inline profile gate, and Settings chat cards only appear when the device supports it **and** that profile is enrolled. The label follows the method: Touch ID, Windows Hello, or Mac password.
- Settings → Profiles (active profile) gets "Turn on Touch ID" (PIN field, verified by an unlock first, then the OS prompt) and "Turn off Touch ID". Deleting a profile removes its enrollment.

### D4 · Tests & Verification
- New `sidecar/test_device_unlock.py` (4 tests): no quick-unlock secret is written on create, unlock, or vault save; legacy secrets are purged on start-up and on unlock; keychain unlock refuses even when a legacy PIN is present; the HTTP endpoint fails closed.
- `test_m17` and `test_speedups_and_skills` previously asserted the insecure behaviour (unlock with no PIN, an Argon2id-bypassing cached key). They now assert the secure one. Wired into `release_gate.py` and `ci.yml`.
- Rust: 3 new `device_auth` unit tests (input validation, fail-closed outcomes, serialization and reason cleanup). `cargo test`: 25 passed.
- 40 affected sidecar tests OK, `npm run build` clean, and the security audit is clean (567 files, 0 findings).
- **Manual, macOS (verified by owner, 2026-11-30):** enrollment, launch auto-offer of the Touch ID prompt, Touch ID unlock, and PIN fallback all work on the local preview build.
  - The first preview missed two unlock surfaces (the start card and the unlock modal only offered the PIN). Fixed in `88a78bc`: device unlock is now on every surface, the enrolled profile is preselected, and the prompt is auto-offered once per lock (suppressed for 4s after a manual lock).
- **Manual, Windows:** the Windows Hello prompt is to be checked by the owner on the live 0.5.7 release.

## Known Limits (v2 follow-ups)
- Unsigned / ad-hoc builds cannot use biometry-bound Keychain items (they need the data-protection keychain and a signed team ID). Verification is therefore enforced by the Satz host process. That closes the click-to-unlock hole at a logged-in session, but it does not defend against malware running as the same user. With Apple Developer signing, upgrade to `kSecAccessControlBiometryCurrentSet` items.
- On Windows, v1 gates release with Hello user consent. Binding the secret cryptographically to a Hello key (`KeyCredentialManager`) is v2.
