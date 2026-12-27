# Satz v0.7.10 Notes: Lock screen and unlock prompt unification, Touch ID / Windows Hello on autolock

Scope: two owner issues. (1) The autolock screen looked and moved differently from the other unlock prompts (no
enter animation, no success transition, separate markup and classes). (2) Autolock (and the startup lock) often did
not offer Touch ID / Windows Hello. Version numbers in manifests are unchanged.

## Root causes

1. **Enrollment cache pruning (`src/device_unlock.ts`).** `refreshDeviceAuth(profileIds)` deleted the cached
   status of every profile not in the list. Since 0.7.9 onboarding v2 (on by default) called it with `[]` when it
   registered its host (wipes every enrollment) and with `[activeProfileId]` when it loaded the per-profile record
   after each unlock (drops every other profile). `main.ts` also called it with `[]` when the 1.5 s startup timer
   fired before `/knowledge` had loaded. Whichever call landed last decided `deviceUnlockReady()`, so the lock screen
   hid the biometric button and `maybeAutoPromptBiometric` returned early. A slow status fetch could also overwrite
   a newer enrollment written by `deviceAuthEnroll`.
2. **Trigger gap on inactivity locks (`src/lock_screen.ts`).** The auto-prompt ran on `window` `focus`, a
   non-digit `keydown` on the lock host, or `pointerdown` on the host. An inactivity lock keeps the window focused,
   so `focus` never fires, and mouse movement did not count. A user coming back and moving the mouse (or typing the
   PIN) never got the OS prompt. A status read while the OS was asleep or locked (Touch ID briefly unavailable,
   Windows Hello `DeviceBusy`) stayed cached until something else refreshed it.
3. **Rust host:** `src-tauri/src/device_auth.rs` has no lock-state condition; `device_auth_status`,
   `device_unlock` and `device_auth_enroll` work while Satz is locked. No Rust change needed.
4. **Issue 1:** the lock screen (`.lock-*`) and the prompts (Home card, first-run modal, inline gates: `<select>`
   + `.input.pin` + a plain device button) were separate implementations. Only the non-lock path showed motion (the
   post-unlock glass overlay); the lock screen jumped straight from "Unlocking..." to the shell.

## Changes

- `src/device_unlock.ts`: `refreshDeviceAuth(ids, { prune })` no longer prunes by default; new
  `refreshPlatformDeviceAuth()` (availability only); pure `mergeDeviceAuthStatuses()`; per-profile write sequence so
  a stale in-flight reply never overwrites a newer enroll/remove.
- `src/onboarding_v2.ts`: host registration uses `refreshPlatformDeviceAuth()`; the per-profile record load refreshes
  only the active profile with `{ prune: false }`.
- `src/main.ts`: `refreshDeviceAuthStatus()` prunes only when the profile list is loaded; the lock-screen unlock
  awaits `playLockScreenUnlockSuccess()` before `exitLockedState`.
- `src/lock.ts`: `enterLockedState` re-reads every profile's status on each new lock and on the startup lock
  (`refreshLockScreenDeviceAuth`, never prunes).
- `src/lock_screen.ts`: renders the shared panel; auto-prompt policy moved to the pure
  `biometricPromptDecision()`; document-level capture listeners for `keydown` (not PIN digits), `pointerdown`
  (not on own controls) and real `pointermove`, plus `visibilitychange`; a stale "not ready" status is refreshed once
  and the decision re-run; success transition; enter animation kept across same-frame re-renders.
- `src/unlock_panel.ts` (new): the one unlock component (render, bind, motion, shake, lockout ticker, prompt
  helpers, auto-prompt policy).
- `src/profile_avatar.ts` (new): `renderProfileAvatar(profile, size)` returns the initial today; the extension point
  for profile pictures (not implemented here).
- `src/start.ts` (Home card, first-run modal) and `src/profile_prompt.ts` (Mail, News, Drive, Notes gates; API
  unchanged so `notes_v2.ts` is untouched) use the inline variant. Old `<select>` + device button helpers removed.
- `src/design-system/components.css`: `.unlock-*`, `.profile-avatar*`, `.lock-screen--enter`, `.is-leaving`;
  replaced `.lock-pin*`, `.lock-avatar`, `.lock-profile-*`, `.lock-reason`, `.lock-feedback`, `.lock-actions`,
  `.lock-switch-*` rules removed.
- `docs/design/COMPONENTS.yaml`: `atom.profile_avatar`, `molecule.unlock_panel`, updated `organism.lock_screen`,
  `deprecated.lock_panel_v039` (removed classes, status `deprecated`). New prototype
  `docs/design/v2/unlock-panel-v1.html` (real tokens and components CSS); `lock-screen-v1.html` marked superseded.
- `src/i18n/catalog.ts`: `unlock.success` ("Unlocked").
- `scripts/unlock_panel_check.mjs` (new, wired into CI and `release_gate.py`); `scripts/design_probe.mjs
  --check-lock-screen` extended.

## Shared component and timing model

`renderUnlockPanelHtml(model)` + `bindUnlockPanel(root, prefix, handlers)`; prompts use
`renderPromptUnlockPanelHtml(prefix, variant, opts)` + `bindPromptUnlockPanel(...)`; `playUnlockSuccess(prefix,
leaveEl)`. Variants: `screen` (lock screen) and `inline`. Ids `${prefix}-panel|avatar|title|reason|pin-form|
pin-input|feedback|bio-btn|unlock-btn` (prefix `lock` keeps the v0.39 ids). Motion: enter `--dur-2` fade and scale,
one shake per failed attempt `--dur-2`, success check `--dur-1` then fade and scale out `--dur-2` (about 460 ms);
`prefers-reduced-motion` zeroes the tokens, so everything is instant. Auto-prompt rules: once per lock; never while
unfocused or hidden; manual lock: 4 s grace and mouse drift never counts; startup: `focus` alone never counts, any
real input does; other reasons: focus, key, click or movement. v0.39 behaviour kept: no Skip on the lock screen, Esc
no-op, Tab trap, `inert` shell, switch list, startup guest links, lockout countdown.

## Checks (local, macOS)

- `npm run build`: built. `tsc --noEmit`: clean.
- `node scripts/i18n_extract.mjs --check`: errors 0.
- `python3 scripts/design_lint.py`: 0 new violations (baseline 0, unchanged).
- `python3 scripts/validate_components_registry.py`: PASS, 70 components, 1243/1243 classes, 0 deprecated usages.
- `node scripts/unlock_panel_check.mjs`: PASS. `node scripts/chat_results_check.mjs`: PASS.
- `design_probe.mjs --check-lock-screen`: ok (manual lock does not prompt, bio button and enter animation on
  manual lock, shake on wrong PIN, success transition seen, inactivity lock prompts on first mouse movement once,
  PIN digits never prompt, enrollment kept after a single-profile refresh, startup lock shows the button and prompts
  on movement but not on focus, guest Home uses the shared panel; 8/8 matrix; unlock to ready about 600 ms, target
  under 2000 ms).
- `--check-onboarding`, `--check-passwords`, `--check-all-screens`, `--check-hardening`, `--check-reduced-motion`:
  ok.
- `python3 scripts/security_audit.py scan`: 0 findings. No Rust change, so no cargo run.

## Not verified

- Real Touch ID and Windows Hello hardware prompts (mocked host only), including the prompt after real sleep, OS
  screen lock and lid close, and Windows `DeviceBusy` recovery.
- Native Windows build. WebView2 `document.hasFocus()` after Windows unlock (a click or key still prompts).
- Dev Brain reindex not run here (other agents were writing `dev/brain/` at the same time).
