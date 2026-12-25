# Execution prompt: Proper Locked State v0.39 (for Antigravity / Gemini), autonomous

> Owner note: start this run only when no other agent run is editing the tree.

Implement `dev/plans/v0.39-locked-state/v1.md` from M0b to M7 in one run. Do not ask questions and do not wait for approval at any point. Where the plan leaves a choice open, use the decisions below, record them, and continue.

Create `dev/versions/NOTES_v0.39.md` at the start and keep it current. It holds: decisions taken, exit-check output per milestone, performance numbers, the shortcut audit, findings, items not verified, deviations and changed files. Update `dev/plans/v0.39-locked-state/tasks.md` as each item lands. Mark an item done only after its check has run and you have seen the output.

## Read first
1. `dev/plans/v0.39-locked-state/v1.md`, all of it. Where the plan and the code disagree, the code is right: record the difference in NOTES and follow the code.
2. `dev/agents/INSTRUCTIONS.md` (all invariants, including 6), `dev/agents/core_dev_flows.md`, and the skills `satz-profile-portable-state`, `satz-cross-platform-shell`, `satz-ui-design-i18n`, `satz-privacy-telemetry`, `satz-tools-safety-boundary`, `satz-eval-auditor`.
3. `dev/plans/v0.23-device-unlock/v1.md`, `dev/versions/NOTES_v0.35.md`, `NOTES_v0.36.md`, `NOTES_v0.38.md` (device unlock, passwords, notifications and the notes editor all interact with locking).
4. Existing code:
   - `sidecar/satz_passwords.py`: `_check_autolock_locked`, `_check_autolock`, `touch_activity`, `lock_profile`, `list_profiles`, lockout fields, `_notify_profile_change`.
   - `sidecar/satz_models.py`: the `on_profile_change` handler, rebinds and `defer_sync_start`, `/profile/*` and `/health` routes, every `touch_activity()` call site.
   - `src/main.ts`:
     - `pollSidecarState`, `syncAfterProfileAuthChange`, `onLockProfile`, `openProfileGateOrOnboarding`;
     - `maybeAutoOfferDeviceUnlock`, `renderAllRegions`, the region renderers, streaming and task polling, notes save scheduling.
   - `src/start.ts` (`renderProfileUnlockOverlay`), `src/profile_prompt.ts`, `src/device_unlock.ts`, `src/rail.ts` (profile menu), `src/tabs.ts` (hide-webviews list), `src/keys.ts`, `src/notifications.ts`, `src/audio.ts`, `src/notes_v2.ts` and `src/notes_editor/`.
   - `src-tauri/src/lib.rs`:
     - `WindowEvent::Focused`, menu accelerators (`setup_app_menu_accelerators`);
     - the IPC guard `app_ipc_handler`, sidecar calls with the native token.
   - `src-tauri/src/webview_manager.rs`: audible-tab state, native popups.
   - `src-tauri/src/notifications.rs`, `src-tauri/src/db.rs`, `src-tauri/permissions/app-commands.toml`, `src-tauri/Cargo.toml`.
5. Run `python3 scripts/dev_brain.py search "profile lock autolock unlock prompt" --neighbors` and read what it returns.

## The working tree may not be clean
Build on top of whatever is there:
- Never revert, stash, reset, checkout or reformat existing changes.
- Do not change version numbers in `package.json`, `src-tauri/Cargo.toml` or `src-tauri/tauri.conf.json`.
- Do not edit existing `CHANGELOG.md` entries.
- Do not touch `security-private/`, and never write security-vulnerability details anywhere (INSTRUCTIONS.md invariant 6).
- Never write absolute paths containing the OS username into any file.

## Decisions (already taken, do not ask)
Record these under "Decisions taken" in NOTES:
1. **Lock scope (D1):** a full-window opaque lock screen. While locked, every region renders empty, `#region-shell` is `inert`, tab webviews are synced to `[]`, and native popups are closed. There is no Skip once a profile was unlocked in this session, and Esc does nothing.
2. **Inactivity (D2):** setting `security.autolock_minutes` ∈ {5, 15, 30, 60, 0 = Never}, default 30, with a 60 s "Locking soon" bar (**Stay unlocked** / **Lock now**). "Active" is defined in v1.md section 2.2: Satz focused + OS idle under 60 s, or a visible audible/fullscreen tab, or an active recording.
3. **Sleep and screen lock (D3):** lock immediately. Setting `security.lock_on_sleep`, default on.
4. **Media (D4):** an audible or fullscreen-video visible tab counts as activity. Setting `security.keep_unlocked_media`, default on.
5. **Biometrics (D5):** auto-prompt Touch ID / Windows Hello once, on the first window focus or input after a lock. Never while unfocused; for startup locks only after the user interacts. The PIN field is always available.
6. **Cold start with profiles (D6):** the same lock screen with reason `startup`. "Browse without a profile" opens a guest session that uses only `ephemeral` conversations (deleted on lock, quit or unlock) and never lists saved ones. Users with zero profiles are unchanged.
7. **Shortcut (D7):** `Cmd+Option+L` on macOS, `Ctrl+Alt+L` on Windows. Register it as a native menu accelerator so it works while focus is inside a website tab, plus the macOS app menu item "Lock Satz". Audit `src/keys.ts` and the existing accelerators, and record the result.
8. **Notifications while locked (D8):** no banners and no feed. OS notifications show only "Satz: new notification" (no site, title or body). Full items appear after unlock.
9. **Lock settings are user-driven only (D9):** they change only in the Settings UI. No Settings chat, MCP or model path can write them, and no confirm card is offered for them. There is one read-only tool, `settings_get_lock_settings`, with a deep-link card to the Lock section. A registry test asserts that no tool writes `security.*` lock settings.
10. **Feature flag (D10):** `security.lock_screen`, `isLockScreenEnabled()` in `src/state.ts` following the existing flag helpers. Off until M7, then on. With the flag off, behavior is exactly as today.
11. **Ownership:**
    - Rust `LockMonitor` decides lock timing and calls sidecar `/profile/lock` with the native token.
    - The sidecar keeps a backstop at `autolock_minutes + 5 min`, refreshed by Rust's `POST /profile/activity` heartbeat (at most every 60 s, only while active).
    - The frontend renders only from `state.lock`.
12. **Flush budgets:** a planned lock (inactivity, manual) waits up to 3000 ms for the frontend's flush ack; an immediate lock (sleep, screen lock) waits up to 800 ms. Anything unflushed goes to the RAM replay queue.
13. **Session snapshot:**
    - RAM only (module variable): view, Compare tiles, lanes, scroll, chat drafts, compose drafts, the pending save queue and a finalised recording.
    - Never written to `localStorage`, disk or the network.
    - Restored only if the same profile unlocks; discarded otherwise.
    - Decrypted content (mail HTML, revealed passwords, OAuth sessions, settings staging) is never snapshotted.

If you meet a decision the plan does not cover, choose the option that loses no user work and shows less content while locked, record it with the reason, and continue.

## Invariants (every milestone)
- **Nothing sensitive is rendered while locked.** The probe seeds conversations, messages, notes, emails and URLs, locks, and asserts that none of that text exists in the DOM outside `#region-lock`.
- **No data loss.** Note edits, chat drafts, compose drafts and recordings survive a same-profile lock and unlock in every trigger path (manual, inactivity, sleep, screen lock, backstop).
- **No lock while actively used.** Typing or scrolling in a website tab, typing in a note, a playing video, or a recording never triggers the inactivity lock. Prove this with the `LockMonitor` decision-table tests.
- **No bypass by restart.** Cold start with profiles always shows the lock screen; the guest session never lists saved conversations.
- **Existing flows keep working:**
  - PIN unlock with lockout, Touch ID / Windows Hello, profile switch, create, import, onboarding and the first-run create modal;
  - mail send undo window, model and Whisper downloads, notifications after unlock, the passwords lane, autofill after unlock, the notes WYSIWYG editor.
- **IPC and ACL:** every new Rust command goes through the existing `app_ipc_handler` guard and is added to `src-tauri/permissions/app-commands.toml` (the parity test must stay green). The new sidecar `/profile/activity` route requires the native token.
- **Honest copy:** UI text must not claim that locking encrypts chat history. Use the v1.md section 2.8 wording.
- **Migrations are additive** (`conversations.ephemeral`, default 0) and tested on a copy of `satz.db` created by the current code inside the test suite. Never read or write real user data in the app data directory, and never touch the real keychain (`SATZ_MEMORY_KEYRING=1`).
- **Design system.** Tokens only (`src/design-system/tokens.css`). No raw hex, rgb or hsl. No gradients. No em or en dashes in UI copy. Every string goes in `src/i18n/catalog.ts` under `lock.*`, and `node scripts/i18n_extract.mjs --check` must pass. New components (`.lock-screen`, `.lock-screen-card`, `.lock-pin`, `.lock-reason`, `.lock-switch-list`, `.lock-soon-bar`) are registered in `docs/design/COMPONENTS.yaml`. `scripts/design_lint_baseline.json` may only shrink. Respect reduced motion and RTL, and work at 390 px and 1200 px.
- **Platform parity.** Every Rust change compiles on both `cfg(target_os = "macos")` and `cfg(windows)`. Native APIs:
  - macOS: `CGEventSourceSecondsSinceLastEventType`, the `NSWorkspace` sleep / screens-did-sleep notifications, the `com.apple.screenIsLocked` distributed notification.
  - Windows: `GetLastInputInfo`, `WTSRegisterSessionNotification` / `WM_WTSSESSION_CHANGE`, `WM_POWERBROADCAST` / `PBT_APMSUSPEND` on a message-only window.
  - If Windows cannot be built here, keep it symmetric, unit-test the event mapping with a fake source, and record "Windows not built".
- **Dependencies:** add only what the native hooks need (for example `objc2-app-kit`, `core-graphics` bindings, or extra `windows` crate features). Pin versions exactly as `Cargo.toml` already does, and list each in NOTES.
- **Do not commit, push, tag or publish.** Leave every change in the working tree.
- **`../sgs` is read-only.**

## Milestones
Each milestone ends when its exit check passes. Record the check output in NOTES and move straight to the next.

### M0b · Prototype
- `docs/design/v2/lock-screen-v1.html` contains:
  - the lock screen for each reason (inactivity, sleep, screen lock, manual, startup, backstop);
  - the PIN error, the lockout countdown and the biometric button;
  - the switch-profile list and the startup guest links;
  - the "Locking soon" bar.
- Light and dark, LTR and RTL.
- Exit: `scripts/design_probe.mjs` (or a CDP check) shows no overflow at 390 px and 1200 px, light and dark.

### M1 · Frontend lock state (behind the flag)
- `state.lock`, `isAppLocked()`, `src/lock.ts` with `enterLockedState` / `exitLockedState`.
- Every region renders empty while locked; `inert` on `#region-shell`; `isAppLocked()` in the hide-webviews list.
- Banner and feed suppression; stream cancellation with "Stopped when Satz locked" + Retry.
- `onLockProfile` and the `pollSidecarState` lock detection both route through `enterLockedState`.
- Exit: `npm run build` passes. With the flag on, a probe check proves the DOM has no seeded content while locked after a manual lock and after a mocked backstop lock.

### M2 · Lock screen
- `src/lock_screen.ts` + `#region-lock`:
  - reason line and lock time; the PIN field with focus and auto-submit;
  - wrong-PIN error and lockout countdown from the sidecar `lockout_until`;
  - the biometric button with the D5 auto-prompt; switch profile;
  - focus trap, `role="dialog"`, `aria-modal`, Esc no-op.
- Limit the old unlock modal to onboarding and first run.
- Exit: the probe passes for wrong PIN, lockout countdown, correct PIN, the biometric auto-prompt firing once on first focus or input (stub the device call), switch profile, focus trap and Esc, at 390 px and 1200 px, light and dark, RTL.

### M3 · Session snapshot and no data loss
- The RAM snapshot and restore; drafts kept instead of discarded.
- The pending note and settings save queue with replay and the "Saved after unlock" status.
- Recording finalisation into the queue.
- The same-profile and different-profile paths.
- Exit:
  - The probe proves that the same-profile unlock restores conversation, tab, Compare tiles, scroll, chat draft and compose draft, and replays a queued note save.
  - A different-profile unlock lands on Home with drafts gone.
  - Notes suites pass (`test_notes_v2_model` and the others).

### M4 · Rust `LockMonitor`
- `src-tauri/src/lock_monitor.rs`:
  - the activity signal, the timer with `lock-warning` / `lock-warning-cleared`;
  - the planned lock (`lock-imminent` + `lock_monitor_ack_flush`) and the immediate lock;
  - macOS and Windows sleep and screen-lock hooks;
  - the D7 accelerator + menu item, the `lock_app` / config / recording / ack commands (ACL-listed);
  - the heartbeat, native popup close, and OS notification redaction while locked.
- Exit: `export PATH=/opt/homebrew/opt/rustup/bin:$PATH && cargo test --manifest-path src-tauri/Cargo.toml` passes, with tests for:
  - the decision table (focused/unfocused, idle threshold, audible/fullscreen with the setting on and off, recording, Never, activity during the warning);
  - event mapping from a fake sleep and screen-lock source;
  - heartbeat throttling, flush-ack timeout;
  - the ACL parity test;
  - the accelerator registration.

### M5 · Sidecar and Settings
- The persisted global autolock setting with `/profile/autolock`; `/profile/activity` (native token); the backstop; `lock_reason` / `locked_at` in status.
- Remove `touch_activity()` from read and poll paths, keeping it on unlock and reauth. Record every call site you changed.
- Fast re-unlock: keep profile-agnostic caches and defer the rebinds. Measure `unlock_to_ready_ms`.
- The Settings Lock section (D9 user-driven), `settings_get_lock_settings` (read-only) and the registry test.
- Exit: `SATZ_MEMORY_KEYRING=1 SATZ_DISABLE_AUTO_NEWS_SYNC=1 .venv/bin/python -m unittest sidecar.test_profile_transfer sidecar.test_device_unlock sidecar.test_password_vault sidecar.test_satz_models sidecar.test_settings_tools -v` passes, with new tests for:
  - activity touch only when unlocked;
  - the backstop timing, and `0` disabling it;
  - reads not extending activity;
  - setting persistence;
  - the lock reason in status;
  - the read-only tool and no write path.

### M6 · Startup lock and guest session
- The additive `conversations.ephemeral` column, `list_conversations(scope)`, and cleanup on lock, quit and unlock.
- Cold start with profiles shows the lock screen; the guest session; zero-profile users unchanged.
- Exit:
  - `cargo test` covers the migration on a copy, scoped listing and cleanup.
  - The probe proves cold start with profiles shows the lock screen, the guest session lists no saved conversations, and its conversations are gone after lock.
  - A zero-profile start shows no lock screen.

### M7 · Verification and rollout
- `security.lock_screen` on by default.
- Add `node scripts/design_probe.mjs --check-lock-screen` covering every case in v1.md section 4.1 (all trigger paths, no-content DOM proof, restore, replay, warning bar, cold start, guest, Esc, focus trap, light/dark, 390/1200, RTL, reduced motion).
- Record the performance numbers:
  - same-profile `unlock_to_ready_ms`, target under 2000 ms warm;
  - trigger-to-lock-screen paint, target under 150 ms.
- Update `dev/docs/PLATFORMS.md` with the lock rows.
- Write the owner's manual checks (v1.md section 4.2) in NOTES as "owner to run". Do not tag, publish or push.
- Exit: the full verification list below passes and NOTES is complete.

## Hard stops (the only reasons to stop before M7)
- A change would delete, overwrite or corrupt existing conversations, notes, profile, vault or keychain data, and no additive path exists. Stop and record the exact risk.
- An invariant above cannot be met by any design within scope. Stop that item, record it, and leave the flag off.
- A required change is outside the working tree (commit, push, CI, signing).

Everything else is handled by taking the default and continuing. A failing test is a reason to fix the code, not to stop. Record anything not verified and move on.

## Verification commands (macOS paths; use `.venv\Scripts\python.exe` on Windows)
- **Rust:** `export PATH=/opt/homebrew/opt/rustup/bin:$PATH && cargo test --manifest-path src-tauri/Cargo.toml`
- **Sidecar (lock-related):** `SATZ_MEMORY_KEYRING=1 SATZ_DISABLE_AUTO_NEWS_SYNC=1 .venv/bin/python -m unittest sidecar.test_profile_transfer sidecar.test_device_unlock sidecar.test_password_vault sidecar.test_satz_models sidecar.test_settings_tools -v`
- **Sidecar (full):** the list in `dev/agents/core_dev_flows.md`, plus the notes suites (`sidecar.test_notes_v2_*`, `sidecar.test_whisper_notes`)
- **Frontend:** `npm run build`, `node scripts/i18n_extract.mjs --check`, `python3 scripts/design_lint.py`, `python3 scripts/validate_components_registry.py`, `node scripts/notes_editor_check.mjs`
- **Probes:** `node scripts/design_probe.mjs --check-lock-screen`, plus every existing mode the script supports (it must still pass)
- **Security scan:** `python3 scripts/security_audit.py scan --mode all`
- **Release gate:** `python3 dev/agents/hooks/release_gate.py`
- **Dev Brain:** `python3 scripts/dev_brain.py reindex && python3 scripts/dev_brain.py monitor && python3 scripts/dev_brain.py eval --min-mrr 0.80 --min-recall5 0.90`

## Final report
Write it into NOTES and summarise it in the final message:
- Status per milestone: done, partial or blocked.
- Trigger paths verified (manual, inactivity, sleep, screen lock, backstop, startup) and how each was verified.
- The no-content DOM proof result.
- Performance: same-profile `unlock_to_ready_ms` and lock paint time.
- Shortcut audit and accelerator result.
- `touch_activity()` call sites changed.
- Test and check output summaries, with failures verbatim.
- Decisions taken, and any decision you made beyond the list above.
- Items not verified, and why (expected: real sleep / screen-lock events and the biometric prompt on hardware, and the Windows runtime).
- New dependencies, with versions.
- Deviations from the plan, and the reason for each.
- Changed files, grouped by milestone, kept separate from earlier uncommitted work.
- Owner review points: the guest session at startup (D6), the default timeout, the sleep-lock default, and the "Stopped when Satz locked" behavior for in-flight chats.
