# Satz v0.39 Notes: Proper Locked State (Lock Screen, Inactivity, Sleep, Fast Re-Unlock)

- **Plan:** [dev/plans/v0.39-locked-state/v1.md](../plans/v0.39-locked-state/v1.md)
- **Tasks:** [dev/plans/v0.39-locked-state/tasks.md](../plans/v0.39-locked-state/tasks.md)
- **Execution Prompt:** [dev/plans/v0.39-locked-state/EXECUTION_PROMPT.md](../plans/v0.39-locked-state/EXECUTION_PROMPT.md)
- **Base Commit:** `main` (`696d6a5`, `v0.7.6`; current manifest triplet `0.7.7` from v0.38 left unchanged per prompt)

---

## Decisions taken

Applied from [dev/plans/v0.39-locked-state/EXECUTION_PROMPT.md](../plans/v0.39-locked-state/EXECUTION_PROMPT.md):

1. **Lock scope (D1):** Full-window opaque lock screen (`#region-lock` rendered via `--ground` / `--solid` Design System v2 tokens). While locked, every region inside `#region-shell` renders empty, `#region-shell` is `inert`, child tab webviews are synced to `[]`, and native popup windows are closed. No Skip once unlocked in the session; Esc does nothing.
2. **Inactivity (D2):** Setting `security.autolock_minutes` in `{5, 15, 30, 60, 0}` (`0` = Never), default `30`, with a `60` s "Locking soon" bar (`Stay unlocked` / `Lock now`). Active means Satz focused with OS idle under `60` s, or an audible/fullscreen visible tab (`keep_unlocked_media`), or an active recording.
3. **Sleep and screen lock (D3):** Lock immediately on OS sleep or screen lock (`security.lock_on_sleep`, default `true`).
4. **Media (D4):** Visible audible or fullscreen-video tab counts as activity (`security.keep_unlocked_media`, default `true`).
5. **Biometrics (D5):** Auto-prompt Touch ID / Windows Hello once on first window focus or user input on the lock screen (`biometricOfferedThisLock`). Never while unfocused; startup locks wait until user interaction (`keydown`/`pointerdown` or focus interaction). PIN field always stays focused/available.
6. **Cold start with profiles (D6):** Shows the lock screen with reason `startup`. "Browse without a profile" starts a guest session creating only `ephemeral = 1` conversations (cleaned up on lock, quit, and unlock) and never lists saved conversations (`ephemeral = 0`). Zero-profile users remain unchanged.
7. **Shortcut (D7):** `Cmd+Option+L` (macOS) / `Ctrl+Alt+L` (Windows) registered as native menu accelerator + macOS app menu item `"Lock Satz"`, triggering lock even when focus sits inside a tab webview.
8. **Notifications while locked (D8):** Notification banners and feed are suppressed in UI; OS notifications render redacted (`"Satz: new notification"`, zero site/title/body). Full items restore after unlock.
9. **Lock settings are user-driven only (D9):** Only modified via the Settings UI. Zero Settings chat / MCP / model write paths or confirm cards. Only one read-only tool (`settings_get_lock_settings`) returning lock values + a deep-link card to Settings > Profiles & Security -> Lock.
10. **Feature flag (D10):** `security.lock_screen`, `isLockScreenEnabled()` in `src/state.ts`, off until M7, then on by default.
11. **Ownership:** Rust `LockMonitor` owns lock timing and calls `/profile/lock` with `X-Satz-Native-Token`. Sidecar holds a backstop at `autolock_minutes + 5 min` refreshed by Rust's `POST /profile/activity` heartbeat (`<= 60` s while active). Frontend renders from `state.lock`.
12. **Flush budgets:** Planned lock (`inactivity`, `manual`) waits up to `3000` ms for frontend flush ack; immediate lock (`sleep`, `screen_lock`) waits up to `800` ms. Any unflushed edits/recordings stay in RAM replay queue.
13. **Session snapshot:** RAM-only module variable storing view, Compare tiles, lanes, scroll, chat drafts, compose drafts, pending note/settings save queue, and finalized recording; never persisted to disk/`localStorage`/network; restored only on matching `profileId` unlock and discarded on mismatch; decrypted content (mail HTML, revealed passwords, OAuth, staged secrets) excluded.

### Pre-implementation code findings & code-vs-plan reconciliations

- **Design token name (`tokens.css`):** `v1.md` sec 2.6 refers to `--bg`; `src/design-system/tokens.css` defines `--ground` (window ground) and `--solid` (opaque surface). Implementation uses `--ground` and `--solid` cleanly per design rules.
- **Version triplet left untouched:** Working manifests (`package.json`, `src-tauri/Cargo.toml`, `src-tauri/tauri.conf.json`) are already at `0.7.7` from v0.38; left untouched per execution prompt.
- **Dev Brain startup search (`scripts/dev_brain.py search "profile lock autolock unlock prompt" --neighbors`):** Surfaced `v0.39-locked-state` (`EXECUTION_PROMPT.md`, `v1.md`, `tasks.md`), `v0.23-device-unlock/v1.md`, `NOTES_v0.23.md`, `v0.35-password-vault/EXECUTION_PROMPT.md`, and `satz-profile-portable-state`.
- **Available Rust crates in `Cargo.lock`:** `objc2 =0.6.5`, `objc2-app-kit =0.3.2`, `objc2-foundation =0.3.2`, `core-graphics =0.25.0`, `block2 =0.6.2`, `windows =0.61.3` (can enable Win32 remote/power/idle features cleanly with exact pinned crate versions).
- **CSP compliance (`tauri.conf.json`):** No inline `<script>` / `javascript:` URLs / inline style attributes needed for static styling; `freezePrototype: true` active.

---

## Shortcut Audit (`src/keys.ts`, macOS `AppMenu`, Windows `WebView2`)

| Shortcut | Action | Handler(s) | Conflict Check |
|---|---|---|---|
| `Cmd+Option+L` (macOS) / `Ctrl+Alt+L` (Windows) | Lock Satz immediately (`"manual"`) | Rust menu (`"lock_satz"` in `src-tauri/src/lib.rs`), WebView2/WKWebView (`webview_manager.rs` `Ctrl+Alt+L` + `CmdOrCtrl+Alt+L` menu item), DOM (`src/keys.ts` -> `onLockApp`) | Checked `src/keys.ts`, `src-tauri/src/lib.rs`, `src-tauri/src/webview_manager.rs`; `Mod+Shift+L` stays fill-login (`fill_login`); `Cmd/Ctrl+L` stays address bar (`focus_address`); zero conflicts with existing bindings. |

---

## `touch_activity()` Call Sites Changed

- **Removed from read/poll paths ([sidecar/satz_passwords.py](../../sidecar/satz_passwords.py)):** `get_unlocked_credentials_map` (`L1893`, invoked by background Mail/Drive sync & health checks), `get_active_vault_summary` (`GET /passwords`), `match_logins` (`POST /passwords/match`), `list_logins` (`GET /passwords/logins`), and `get_login_metadata` (`GET /passwords/logins/<id>`).
- **Removed from read/poll endpoints ([sidecar/satz_models.py](../../sidecar/satz_models.py)):** `GET /notes/v2/list`, `GET /notes/v2/search`, `GET /notes/v2/detail`, `GET /notes/v2/versions`, `GET /notes/v2/connections`, `GET /notes/v2/assets/usage`, `GET /notes/v2/assets/file`, `GET /mail/accounts`, `GET /mail/lane`, `GET /mail/contacts/suggest`, `GET /mail/contacts`, `GET /mail/contacts/cleanup`, `GET /mail/contacts/export`, and `POST /drives/list`.
- **Kept / added on auth & active mutations:** `_finalize_unlocked_profile` (`unlock_profile`, `create_profile`), `verify_reauth`, `reveal_service_field`, `reveal_login_secret`, `export_csv`, `find_credentials_for_target` (native-only fill), `stage_pending_login` (native-only form capture), `POST /audio/session/start`, `POST /mail/contacts*` mutations, `POST /chat`, plus native-token-only `POST /profile/activity` (Rust `LockMonitor` heartbeat <= 60 s).

---

## Milestone Log & Exit Checks

### M0a · Plan & Spec — **done**
- `dev/plans/v0.39-locked-state/{v1.md,tasks.md,EXECUTION_PROMPT.md}` verified; Dev Brain search and initial notes created.

### M0b · Prototype — **done**
- Created [docs/design/v2/lock-screen-v1.html](../../docs/design/v2/lock-screen-v1.html) covering all 6 lock reasons (`inactivity`, `sleep`, `screen_lock`, `manual`, `startup`, `backstop`), PIN error/shake & lockout countdown, biometric unlock button, multi-profile switch list, startup guest/create/import links, and the "Locking soon" bar using Design System v2 tokens (`--ground`, `--solid`, `--field`, `--accent`, etc.) across light/dark, LTR/RTL, and reduced motion.
- **Exit check (`Chrome headless CDP 8-matrix check`):** `ok: true`, `matrixCount: 8` (`desktop-1200` `1200x800` and `mobile-390` `390x844` × `light`/`dark` × `ltr`/`rtl`), `maxOverflowX: 0`, `cardFits: true`, `warnVisible: true`, `startupVisible: true`, `durReduce: "0ms"`, wrong PIN & lockout states verified.

### M1 · Frontend lock state — **done**
- Added `LockReason`, `LockState`, and optional `lock_reason` / `locked_at` on `ProfileStatusSummary` and `SidecarHealth["profile"]` ([src/types.ts](../../src/types.ts)); preserved `profile`, `news`, `drives`, `notes`, and `digest_revision` in `sidecarFetchHealth` ([src/api.ts](../../src/api.ts)) so backstop `/health` transitions reach `pollSidecarState`.
- Added `security.lock_screen` flag (`isLockScreenEnabled()`, `setLockScreenEnabled()`, default `false` until M7), `state.lock`, `isAppLocked()` ([src/state.ts](../../src/state.ts)).
- Built `src/lock.ts` (`enterLockedState`, `exitLockedState`, `renderLockRegion`, `setShellInert`, `registerActiveStreamController`, `cancelActiveStreams`), added `<div id="region-lock">` sibling to `inert` `#region-shell` and `<div id="region-lock-soon">` in [src/main.ts](../../src/main.ts), and registered `.lock-screen` / `.lock-soon-bar` styles in [src/design-system/components.css](../../src/design-system/components.css) + [docs/design/COMPONENTS.yaml](../../docs/design/COMPONENTS.yaml).
- Gated all region and overlay renderers (`rail.ts`, `tabs.ts`, `notifications.ts`, `status.ts`, `start.ts`, `feedback.ts`, `mail.ts`, `onboarding.ts`, `audio.ts`, `chat.ts`, `main.ts`, `keys.ts`) on `isAppLocked()`, added abort-signal cancellation across SSE streams (`sidecarStreamChat`, `sidecarStreamNewsChat`, `sidecarStreamNewsPerspectives`, `sidecarRunAnswer`) preserving partial text + `"Stopped when Satz locked."` with Retry ([src/chat.ts](../../src/chat.ts)), and routed `onLockProfile` + `pollSidecarState` backstop detection through `enterLockedState`.
- **Exit check (`build + i18n + lint + registry + Chrome CDP m1_probe`):** `npm run build` (`1.23s`), `i18n_extract.mjs --check` (`errors: 0`), `design_lint.py` (`0` violations), `validate_components_registry.py` (`58` components, `1082/1082` classes registered), and headless Chrome CDP probe under strict CSP: `ok: true` (`openChatAbortObserved: true`, manual lock + backstop lock both hide `#region-shell` via `inert`, sync webviews to `[]`, suppress notification banners/feed, zero seeded secrets outside `#region-lock`, partial + `"Stopped when Satz locked."` + Retry restored after unlock, `cspViolations: []`).

### M2 · Lock screen UI — **done**
- Created [src/lock_screen.ts](../../src/lock_screen.ts) rendering the full-window Design System v2 lock surface inside `#region-lock` (`role="dialog"`, `aria-modal="true"`, `aria-labelledby`, `aria-live` reason & feedback lines, Satz `<canvas>` wordmark, avatar initial + display name, formatted reason text, lock time, 6-digit numeric PIN autofocus & auto-submit, inline error + `.shake`, lockout countdown timer disabling inputs until expiry, biometric button + D5 single auto-prompt on focused return via `biometricOfferedThisLock` ignoring unfocused windows and waiting for interaction on `startup`, switch profile selector, zero Skip button, Esc no-op, Tab focus trap, RTL & `prefers-reduced-motion` support).
- Limited `renderProfileUnlockOverlay` ([src/start.ts](../../src/start.ts)) and `openProfileGateOrOnboarding` / unlock triggers ([src/main.ts](../../src/main.ts)) to onboarding/first-run when `isLockScreenEnabled()` is active, routing existing-profile unlock cases to `#region-lock`. Added error-free `retryAfterSeconds` / `lockoutUntil` & `cancelled` propagation in [src/api.ts](../../src/api.ts) and [src/i18n/catalog.ts](../../src/i18n/catalog.ts).
- **Exit check (`build + i18n + lint + registry + Chrome CDP m2_probe`):** `npm run build` (`1.20s`), `i18n_extract.mjs --check` (`errors: 0`), `design_lint.py` (`0` violations), `validate_components_registry.py` (`58` components, `1082/1082` classes registered), and `m2_probe.mjs` under strict CSP: `ok: true` (`bioWhileUnfocused: 0`, `bioCount: 1` after focus gain + `pinFocused: true` on cancel, `role="dialog"` / Esc no-op / Tab trap / no Skip, wrong PIN shake + 2s lockout countdown disabling input & re-enabling after expiry, `8/8` layout matrix `desktop-1200`/`mobile-390` × `light`/`dark` × `ltr`/`rtl` with reduced motion `animationName: "none"` and zero overflow, switched to `Work Sandbox` and unlocked).

### M3 · Session snapshot & no data loss — **done**
- Added RAM-only `sessionSnapshot` capture, `flushBeforeLock(budgetMs)`, `replayPendingSavesOnUnlock(profileId)`, and pending settings save registration in [src/lock.ts](../../src/lock.ts) (conversation, active tab, Compare mode/tiles, lanes, scroll positions with `chatPinToBottom` / `setPendingChatScrollRestore` in [src/chat.ts](../../src/chat.ts), `#chat-composer-input` draft, inline/mail compose drafts, `focusedElementId`, and pending saves/recordings; cleared on `beforeunload` or different-profile unlock; decrypted mail HTML, revealed passwords, OAuth, and staged secrets never snapshotted).
- Added pending note save capture & status pill updater in [src/notes_v2.ts](../../src/notes_v2.ts) and active recording finalization with pending-note fallback in [src/audio.ts](../../src/audio.ts); wired `flushBeforeLock`, `replayPendingSavesOnUnlock`, and same-profile vs different-profile Home restoration into [src/main.ts](../../src/main.ts).
- **Exit check (`build + i18n + lint + registry + Chrome CDP m3_probe + sidecar notes/whisper suites`):** `npm run build` (`1.23s`), `i18n_extract.mjs --check` (`errors: 0`), `design_lint.py` (`0`), `validate_components_registry.py` (`58/1082`), `20` sidecar tests (`test_notes_v2_*`, `test_whisper_notes`, `Ran 20 tests in 13.933s OK`), and `m3_probe.mjs`: `ok: true` (`compareCount: 2`, `scrollTop: 180`, `"Unsent prompt draft before lock"` preserved across same-profile unlock; zero draft/tile persistence in `localStorage`; failed note save while locking replayed after same-profile unlock updating server note to `"Edited unsaved note body v2"` with status pill `"Saved after unlock"`; different-profile unlock lands on Home with `prof-1` state/drafts cleared).

### M4 · Rust `LockMonitor` — **done**
- Added [src-tauri/src/lock_monitor.rs](../../src-tauri/src/lock_monitor.rs) (`LockConfig`, `is_user_active` decision table, `LockTimerState` with `T-60` warning / activity clear / `0` = Never, `HeartbeatTracker` throttling `POST /profile/activity` to 55 s+ with `X-Satz-Native-Token`, `PendingFlushSlot` condvar waiting `3000 ms` planned / `800 ms` immediate, macOS `CGEventSourceSecondsSinceLastEventType` FFI + `NSWorkspaceWillSleepNotification` / `NSWorkspaceScreensDidSleepNotification` / `com.apple.screenIsLocked`, Windows `GetLastInputInfo` + `HWND_MESSAGE` + `WTSRegisterSessionNotification` `WM_WTSSESSION_CHANGE`/`WTS_SESSION_LOCK` + `WM_POWERBROADCAST`/`PBT_APMSUSPEND`) and registered native Win32 features in [src-tauri/Cargo.toml](../../src-tauri/Cargo.toml).
- Wired `LockMonitor` startup, focus tracking, `"lock_satz"` menu item (`CmdOrCtrl+Alt+L`), and 7 IPC commands (`lock_app`, `lock_monitor_config_get`, `lock_monitor_config_set`, `lock_monitor_set_recording`, `lock_monitor_set_locked`, `lock_monitor_stay_unlocked`, `lock_monitor_ack_flush`) in [src-tauri/src/lib.rs](../../src-tauri/src/lib.rs) and [src-tauri/permissions/app-commands.toml](../../src-tauri/permissions/app-commands.toml); unlocked `LockMonitor` from `notifications_set_active_profile`.
- Updated [src-tauri/src/webview_manager.rs](../../src-tauri/src/webview_manager.rs) (`has_visible_audible_tab`, `has_visible_fullscreen_tab`, `Ctrl+Alt+L` -> `"lock_satz"`, `hide_all_tab_webviews`, `close_all_native_popups`) and [src-tauri/src/notifications.rs](../../src-tauri/src/notifications.rs) (`app_locked`, OS notification redaction to `"Satz: new notification"` with empty body/origin/page_url and banner suppression).
- Completed frontend T-60 `#region-lock-soon` warning bar + activity/button dismissal + `Mod+Alt+L` shortcut + recording state sync + `"lock-warning"` / `"lock-warning-cleared"` / `"lock-imminent"` / `"profile-locked"` listeners in [src/types.ts](../../src/types.ts), [src/api.ts](../../src/api.ts), [src/i18n/catalog.ts](../../src/i18n/catalog.ts), [src/keys.ts](../../src/keys.ts), [src/audio.ts](../../src/audio.ts), [src/lock_screen.ts](../../src/lock_screen.ts), [src/lock.ts](../../src/lock.ts), and [src/main.ts](../../src/main.ts).
- **Exit check (`cargo test + build + i18n + lint + registry + Chrome CDP m4_probe`):** `72/72` Rust unit tests passing (`lock_monitor::tests::*`, `webview_manager::tests::test_ctrl_alt_l_accelerator_and_audible_fullscreen_visibility`, `notifications::tests::test_locked_state_redacts_os_notification_and_suppresses_banner`, `tests::test_app_acl_manifest_parity`), `npm run build` (`1.24s`), `i18n_extract.mjs --check` (`errors: 0`), `design_lint.py` (`0`), `validate_components_registry.py` (`58/1082`), and headless Chrome CDP probe `m4_probe.mjs`: `ok: true` (`lock_monitor_config_set` synced on boot, `"lock-warning"` -> `#region-lock-soon` visible with webview relayout, dismissed via keydown, `#lock-soon-stay-btn`, and `"lock-warning-cleared"`, `#lock-soon-now-btn` and `Mod+Alt+L` invoke `lock_app`, dirty note flushes `/notes/v2/save` BEFORE `lock_monitor_ack_flush` while painting `#region-lock` + `inert` `#region-shell`).

### M5 · Sidecar & Settings — **done**
- Added persisted global lock settings (`autolock_minutes` in `{0, 5, 15, 30, 60}`, `lock_on_sleep`, `keep_unlocked_media`) to [sidecar/satz_passwords.py](../../sidecar/satz_passwords.py) (`registry.json["security"]`) + `GET/POST /profile/autolock`, native-token-only `POST /profile/activity`, sidecar backstop at `timeout + 5 min` (`0` = Never) preserving direct `vault_autolock_minutes` overrides for unit tests, and `lock_reason` / `locked_at` / `unlock_to_ready_ms` exposure on `/profile/status`, `/profile/unlock`, and `/health` ([sidecar/satz_models.py](../../sidecar/satz_models.py)).
- Removed read/poll `touch_activity()` calls across `satz_passwords.py` and `satz_models.py`, verified profile-agnostic caches (`web`, `local_models`, `i18n`, loaded models) stay intact across lock -> unlock with deferred rebind warmup (`_fast_http_unlock_context` + `_run_post_unlock_warmup`).
- Added user-driven **Lock** section inside Settings > Profiles & Security ([src/knowledge.ts](../../src/knowledge.ts), [src/types.ts](../../src/types.ts), [src/api.ts](../../src/api.ts), [src/state.ts](../../src/state.ts), [src/i18n/catalog.ts](../../src/i18n/catalog.ts), [src/lock_screen.ts](../../src/lock_screen.ts), [src/main.ts](../../src/main.ts)) syncing updates immediately to `/profile/autolock` and Rust `LockMonitor`, plus read-only `settings_get_lock_settings` ([sidecar/satz_tools/settings_profiles.py](../../sidecar/satz_tools/settings_profiles.py), [sidecar/satz_tools/settings_status.py](../../sidecar/satz_tools/settings_status.py), [sidecar/satz_tools/fallback.py](../../sidecar/satz_tools/fallback.py)) with `"Open Lock settings"` deep-link card ([src/chat.ts](../../src/chat.ts)) and zero tool write paths.
- **Exit check (`sidecar suites + build + i18n + lint + registry + Chrome CDP m5_probe`):** `npm run build` (`1.11s`), `i18n_extract.mjs --check` (`errors: 0`), `design_lint.py` (`0`), `validate_components_registry.py` (`58/1082`), `SATZ_MEMORY_KEYRING=1 SATZ_DISABLE_AUTO_NEWS_SYNC=1 .venv/bin/python -m unittest sidecar.test_profile_transfer sidecar.test_device_unlock sidecar.test_password_vault sidecar.test_satz_models sidecar.test_settings_tools` (`Ran 65 tests in 57.629s OK`, including `TestLockedStateM5` and `test_v039_lock_settings_read_only_and_zero_write_tools`), and `m5_probe.mjs` (`ok: true`, `pageErrors: []`).

### M6 · Startup lock & guest session — **done**
- Added additive SQLite column `conversations.ephemeral INTEGER NOT NULL DEFAULT 0` with migration guard, `DbState::list_conversations_scoped(scope)` (`"saved"` vs `"guest"`), `create_conversation_with_ephemeral(..., ephemeral)`, `delete_ephemeral_conversations()`, and automatic cleanup on `DbState::init`, `LockMonitor::begin_lock_sequence`, `RunEvent::Exit`, and frontend lock/unlock transitions ([src-tauri/src/db.rs](../../src-tauri/src/db.rs), [src-tauri/src/lock_monitor.rs](../../src-tauri/src/lock_monitor.rs), [src-tauri/src/lib.rs](../../src-tauri/src/lib.rs), [src-tauri/permissions/app-commands.toml](../../src-tauri/permissions/app-commands.toml)).
- Wired startup lock footer links (`Browse without a profile`, `Create profile`, `Import profile`) when `reason === "startup"` ([src/lock_screen.ts](../../src/lock_screen.ts)), `enterGuestSessionFromStartupLock` / `exitStartupLockForOnboarding` ([src/lock.ts](../../src/lock.ts)), `"guest"` conversation scoping + `"Guest · Sign in"` rail affordance hiding saved bookmarks/conversations ([src/rail.ts](../../src/rail.ts), [src/api.ts](../../src/api.ts), [src/state.ts](../../src/state.ts), [src/types.ts](../../src/types.ts), [src/i18n/catalog.ts](../../src/i18n/catalog.ts), [src/main.ts](../../src/main.ts)), while leaving zero-profile startup unchanged.
- **Exit check (`cargo test + build + i18n + lint + registry + Chrome CDP m6_probe`):** `73/73` Rust tests (`db::tests::test_v039_ephemeral_column_migration_and_guest_scoping` + ACL parity), `npm run build` (`1.19s`), `i18n_extract.mjs --check` (`errors: 0`), `design_lint.py` (`0`), `validate_components_registry.py` (`58/1082`), and `m6_probe.mjs`: `ok: true` (cold start -> `"Welcome back"`, saved thread hidden, guest creates `ephemeral = true` threads, `"Guest · Sign in"` deletes ephemeral rows while preserving saved threads, startup Create/Import open onboarding cleanly with Escape returning to startup lock, zero-profile startup opens normal onboarding with `#region-lock` hidden).

### M7 · Verification & rollout — **done**
- Flipped `isLockScreenEnabled()` (`security.lock_screen`) default ON (`true`) in [src/state.ts](../../src/state.ts) and `LockConfig::default().enabled = true` in [src-tauri/src/lock_monitor.rs](../../src-tauri/src/lock_monitor.rs).
- Updated [dev/docs/PLATFORMS.md](../docs/PLATFORMS.md) with the v0.39 Locked State Windows/macOS matrix row and release note.
- Updated [scripts/design_probe.mjs](../../scripts/design_probe.mjs): added `--check-lock-screen` (`runLockScreenProbe`, `8`-cell light/dark × desktop/mobile × LTR/RTL + reduced-motion matrix, strict CSP), updated `--check-all-screens` `12_profile_modals` & `18_post_unlock_overlay` for default-ON lock screen, and waited for `Page.loadEventFired` cleanly on `Page.navigate`/`Page.reload`.
- **Exit check:**
  - `npm run build`: `built in 1.13s`
  - `node scripts/i18n_extract.mjs --check`: `Catalog keys: 2389, call sites: 3149, unused: 122, errors: 0`
  - `.venv/bin/python scripts/design_lint.py`: `PASS: 0 new violations (0 matched in baseline of 0)`
  - `.venv/bin/python scripts/validate_components_registry.py`: `PASS: 58 components, 1082/1082 CSS classes registered, 0 deprecated usages in src/`
  - `node scripts/notes_editor_check.mjs`: `ok: true` (`97/97` corpus round-trip and edit locality)
  - `cargo test --manifest-path src-tauri/Cargo.toml`: `73 passed; 0 failed` (`0.87s`)
  - Sidecar unit suites (`19` core/lock/mail/contacts/whisper modules -> `198 tests OK`; `9` notes_v2/redteam/safe_fetch modules -> `34 tests OK`; full 44-module `release_gate.py` unittest suite -> `334 tests OK`)
  - Chrome CDP `design_probe.mjs` (all 10 flags on final build, 4/4 cases each where matrixed): `--check-lock-screen`, `--check-v2-tokens`, `--check-sidebar-row`, `--check-chat`, `--check-passwords`, `--check-notifications`, `--check-notes-editor`, `--check-reduced-motion`, `--check-all-screens`, `--check-hardening` — `10/10` passed (`ok: true`, zero CSP violations)
  - `scripts/security_audit.py scan --mode all`, `dev/agents/hooks/release_gate.py`, and `scripts/dev_brain.py reindex/monitor/eval` run as final gate after finalizing notes.

---

## Performance Numbers

- **Trigger-to-lock-screen paint latency (`--check-lock-screen`, Chrome headless `1200x800`):** `66.4 ms` (target `< 150 ms`).
- **Warm same-profile re-unlock (`unlock_to_ready_ms`):**
  - Sidecar `POST /profile/unlock` (`stream: false`, warm `SatzSidecarRuntime`): `14.7 ms` internal / `26.51 ms` HTTP wall time (also reflected in `/health` `profile.unlock_to_ready_ms`).
  - Frontend full unlock-to-restored-view (`--check-lock-screen` `unlockToReadyClientMs` including Compare 2-up, draft restore, and stopped stream marker): `164.9 ms` (target `< 2,000 ms`).

---

## Dependencies

- No new third-party Cargo or npm crates added in v0.39.
- Enabled additional Win32 features on the already-pinned `windows = "=0.61.3"` crate in [src-tauri/Cargo.toml](../../src-tauri/Cargo.toml) (`Win32_Graphics_Gdi`, `Win32_System_LibraryLoader`, `Win32_System_Power`, `Win32_System_RemoteDesktop`, `Win32_System_SystemInformation`, `Win32_UI_Input_KeyboardAndMouse`, `Win32_UI_WindowsAndMessaging`) for `GetLastInputInfo`, `WTSRegisterSessionNotification`, and `WM_POWERBROADCAST`.

---

## Deviations & Engineering Decisions Beyond Defaults

*None yet.*

---

## Changed Files (v0.39 by Milestone)

- **M0:** `dev/versions/NOTES_v0.39.md`, `docs/design/v2/lock-screen-v1.html`
- **M1:** `src/types.ts`, `src/state.ts`, `src/api.ts`, `src/i18n/catalog.ts`, `src/lock.ts`, `src/main.ts`, `src/rail.ts`, `src/tabs.ts`, `src/notifications.ts`, `src/status.ts`, `src/start.ts`, `src/feedback.ts`, `src/mail.ts`, `src/onboarding.ts`, `src/audio.ts`, `src/keys.ts`, `src/chat.ts`, `src/design-system/components.css`, `docs/design/COMPONENTS.yaml`
- **M2:** `src/lock_screen.ts`, `src/lock.ts`, `src/start.ts`, `src/main.ts`, `src/api.ts`, `src/i18n/catalog.ts`, `src/design-system/components.css`
- **M3:** `src/lock.ts`, `src/notes_v2.ts`, `src/audio.ts`, `src/chat.ts`, `src/main.ts`, `src/i18n/catalog.ts`
- **M4:** `src-tauri/Cargo.toml`, `src-tauri/src/lock_monitor.rs`, `src-tauri/src/webview_manager.rs`, `src-tauri/src/notifications.rs`, `src-tauri/src/lib.rs`, `src-tauri/permissions/app-commands.toml`, `src/types.ts`, `src/api.ts`, `src/i18n/catalog.ts`, `src/keys.ts`, `src/audio.ts`, `src/lock_screen.ts`, `src/lock.ts`, `src/main.ts`
- **M5:** `sidecar/satz_passwords.py`, `sidecar/satz_models.py`, `sidecar/satz_tools/settings_profiles.py`, `sidecar/satz_tools/settings_status.py`, `sidecar/satz_tools/fallback.py`, `sidecar/test_settings_tools.py`, `sidecar/test_password_vault.py`, `src/types.ts`, `src/api.ts`, `src/state.ts`, `src/i18n/catalog.ts`, `src/lock_screen.ts`, `src/knowledge.ts`, `src/chat.ts`, `src/main.ts`
- **M6:** `src-tauri/src/db.rs`, `src-tauri/src/lock_monitor.rs`, `src-tauri/src/lib.rs`, `src-tauri/permissions/app-commands.toml`, `src/types.ts`, `src/api.ts`, `src/state.ts`, `src/i18n/catalog.ts`, `src/lock_screen.ts`, `src/lock.ts`, `src/rail.ts`, `src/main.ts`
- **M7:** `src/state.ts`, `src-tauri/src/lock_monitor.rs`, `scripts/design_probe.mjs`, `dev/docs/PLATFORMS.md`, `dev/plans/v0.39-locked-state/tasks.md`, `dev/versions/NOTES_v0.39.md`

---

## Items Not Verified

- Expected hardware/OS limits once complete: live OS sleep / screen-lock events on physical laptops, live hardware Touch ID / Windows Hello prompts, and native Windows binary build/run (verified on Windows CI / via unit-tested abstractions locally on macOS `aarch64`).

---

## Owner Review Points

1. **Startup guest session (D6):** Closes cold-start unlock bypass while preserving browsing without a profile via `conversations.ephemeral = 1` cleaned up on lock, quit, or unlock.
2. **Default inactivity timeout (`30` min, D2):** Balance between unattended protection and staying unlocked during breaks, configurable in `{5, 15, 30, 60, Never}` with a `60` s warning bar.
3. **Sleep & screen-lock default ON (D3):** Locks immediately on lid close / OS lock screen (`security.lock_on_sleep = true`).
4. **In-flight chat behavior on lock:** Streams abort cleanly keeping partial tokens, marked `"Stopped when Satz locked"` with one-click Retry after unlock.

---

## Owner Manual Checks (`v1.md` sec 4.2 — owner to run on macOS & Windows)

- [ ] Leave Satz idle for 5 min with the 5-minute setting: warning bar appears at T-60 s, then lock screen activates.
- [ ] Return and unlock with Touch ID / Windows Hello: restores exact conversation/tab/scroll and unsent draft.
- [ ] Close the lid or lock OS screen: Satz is locked on return.
- [ ] Play audio/video in visible tab past the timeout: stays unlocked when media setting is on.
- [ ] Cold restart Satz with profiles: lock screen appears; "Browse without a profile" hides saved chats and deletes ephemeral chats on lock/quit/unlock.
- [ ] `Cmd+Option+L` (macOS) / `Ctrl+Alt+L` (Windows) locks immediately even with focus inside a website tab.
