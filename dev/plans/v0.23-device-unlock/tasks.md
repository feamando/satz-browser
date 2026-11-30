# Tasks: `v0.23-device-unlock`

- **Plan:** [v1.md](v1.md)
- **Status:** Complete (Windows Hello live check by owner on 0.5.7)
- **Target Version:** `v0.5.7`

## Milestone D1 · Rust device-auth module
- [x] Add `src-tauri/src/device_auth.rs` with `device_auth_status`, `device_auth_enroll`, `device_unlock`, `device_auth_remove` (OS prompt before any secret release; fail closed off-platform).
- [x] macOS: `LAContext` evaluate (Touch ID + fallback) and login-keychain storage.
- [x] Windows: Windows Hello consent (window-parented interop, plain fallback) and Credential Manager storage.

## Milestone D2 · Sidecar hardening
- [x] Stop storing `:touchid_pin` / `:vault_key_v1`, purge legacy entries, and make `unlock_with_keychain` fail closed.

## Milestone D3 · Frontend
- [x] Route all unlock buttons through `device_unlock` and the existing PIN unlock, gated on Rust status; add the enable/disable toggle in Settings → Profiles; handle stale-secret and profile-deletion cleanup; i18n keys.

## Milestone D4 · Tests & closeout
- [x] Sidecar regression suite (`sidecar/test_device_unlock.py`) and updated `test_m17` / `test_speedups_and_skills`.
- [x] Rust unit tests; `cargo test`, `npm run build`, i18n check, security audit; Touch ID manual smoke on macOS; Windows Hello smoke on the Windows host.
- [x] Record notes in `dev/versions/NOTES_v0.23.md` and run `python scripts/dev_brain.py reindex && monitor && eval`.
