---
name: satz-profile-portable-state
description: >-
  Use this skill when modifying profile storage, vault.enc / OS Keychain integration,
  portable .satzprofile export/import/merge, SSE unlock/import streams, or save-export dialogs.
---

# Satz Profiles, Keychain & Portable Backup Skill

Password Manager: [satz_passwords.py](../../../../sidecar/satz_passwords.py) · Bundle Transfer: [satz_profile_bundle.py](../../../../sidecar/satz_profile_bundle.py) · Mail Cleanup: [satz_mail.py](../../../../sidecar/satz_mail.py)

## Cross-Platform State Invariants
1. **macOS Keychain `-25244` Recovery:** Unsigned/adhoc bundled `python-runtime` binaries can hit `errSecInvalidOwnerEdit (-25244)` on preexisting Keychain items written under dev Python; preserve per-profile `device_key_account` rotation in `profiles.json` and support `SATZ_MEMORY_KEYRING=1` in tests/CI.
2. **Offline PIN-Only `.satzprofile` Portability:** Portable exports encrypt exclusively with the user's 6-digit PIN (`satz_profile_bundle.py`) with zero OS keychain dependency; imports conflicting on an existing profile UUID prompt for `Local PIN` and merge cleanly.
3. **SSE Keepalives & Shutdown Locking:** Keep `_stream_sse_queue()` heartbeats enabled during Argon2id unlock/import operations, and always invoke `mail._close_active_connection()` inside `SatzSidecarRuntime.close()` so Windows `TemporaryDirectory` cleanup never raises `[WinError 32]` on open `mail.sqlite` WAL handles.
4. **Native Export Save Fallback:** Use `save_exported_file` (`src-tauri/src/lib.rs`) for OS-native save dialogs and fall back cleanly to `POST /files/save-export` (`Downloads/` with filename sanitization) for `.satzprofile` and `.json` exports.

## Verification
```powershell
$env:SATZ_MEMORY_KEYRING="1"; $env:SATZ_DISABLE_AUTO_NEWS_SYNC="1"; ..\sgs\.venv\Scripts\python.exe -m unittest sidecar.test_profile_transfer sidecar.test_i18n -v
cargo test --manifest-path src-tauri/Cargo.toml test_export_helpers
```
