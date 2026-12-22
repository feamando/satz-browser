# Execution prompt: Notifications System v0.36 (for Antigravity / Gemini), autonomous

Implement `dev/plans/v0.36-notifications/v1.md` from M0b to M8 in one run. Do not ask questions and do not wait for approval at any point. Where the plan leaves a choice open, use the decision listed below, record it, and continue.

Create `dev/versions/NOTES_v0.36.md` at the start and keep it up to date as you go. It holds: decisions taken, exit-check output for each milestone, findings, items not verified, deviations, and changed files. Update `dev/plans/v0.36-notifications/tasks.md` as each item lands. Mark an item done only after its check has run and you have seen the output.

## Read first
1. `dev/plans/v0.36-notifications/v1.md`, all of it. Where the plan and the code disagree, the code is right: record the difference in NOTES and follow the code. Check these before relying on them:
   - whether `webview2-com =0.38.2` exposes `ICoreWebView2_24` / `add_NotificationReceived` and `COREWEBVIEW2_PERMISSION_KIND_NOTIFICATIONS`;
   - whether WKWebView on the running macOS exposes a native `window.Notification`;
   - Tauri 2's window badge API in the pinned version;
   - whether `objc2-user-notifications` matches the pinned `objc2` version;
   - which `windows` crate features WinRT toasts need.
2. `dev/agents/INSTRUCTIONS.md`, `dev/agents/core_dev_flows.md`, and the skills `dev/agents/skills/satz-cross-platform-shell/SKILL.md`, `satz-ui-design-i18n`, `satz-privacy-telemetry`, `satz-tools-safety-boundary`, `satz-eval-auditor`.
3. Design references: `dev/plans/v0.31-design-system-v2/v2.md` and `EXECUTION_PROMPT.md`, `docs/design/COMPONENTS.yaml`, and the prototypes in `docs/design/v2/`.
4. Existing code:
   - `src/rail.ts` (`.side-foot`, `.foot-actions`, `#rail-open-brain-btn`, row badges, `bindRailEvents`).
   - `src/main.ts`:
     - `showAppToast`, `#region-toast`;
     - `applyAudioSnapshot` and the `tab-audio-changed` / `tab-page-event` listeners;
     - `selectConversation`;
     - `watchBadgeConvIds`.
   - `src/tabs.ts` (the hide-child-webviews list near `:870`, the toolbar, and the v0.35 save bar slot).
   - `src/state.ts` (feature flag helpers), `src/design-system/icons.ts`, `src/favicon.ts`, `src/updater.ts`, `src/mail.ts`.
   - `src-tauri/src/webview_manager.rs`:
     - the audible-tab state and `update_audible_tab`;
     - the `satzAudio` / `satzBg` handler registration and removal;
     - `child_tab_bg_open_script`, `initialization_script_for_all_frames`;
     - `register_webview2_clipboard_permission`, the `WebMessageReceived` handler;
     - anything the v0.35 work added (`satzCred`, the content world).
   - `src-tauri/src/db.rs` (migrations), `src-tauri/src/lib.rs` (command registration, `satz.db` path, window focus events).
   - The mail sync and download job code in `sidecar/`.
5. `dev/versions/NOTES_v0.35.md`, to see what v0.35 changed in the same files.
6. Run `python3 scripts/dev_brain.py search "notifications rail footer webview message handler" --neighbors` and read what it returns.

## The working tree is not clean
The tree holds the owner's uncommitted `0.7.5` release work and the v0.35 Password Vault implementation. Build on top of both:
- Never revert, stash, reset, checkout or reformat those changes.
- Do not change v0.35 behavior. Where you share a file (`webview_manager.rs`, `tabs.ts`, `main.ts`, `knowledge.ts`, `state.ts`), add beside the existing code.
- The tab-chrome bar slot under `.site-tab-toolbar` is shared with the v0.35 save bar. Show one bar at a time, password save bar first, and queue the notification permission bar behind it.
- Do not touch the version numbers in `package.json`, `src-tauri/Cargo.toml` or `src-tauri/tauri.conf.json`, and do not edit existing `CHANGELOG.md` entries.

## Decisions (already taken, do not ask)
Record these under "Decisions taken" in NOTES:
1. Feed entry point: bell button in the rail footer directly after Brain, with an unread count badge (`1` to `9`, then `9+`). Bell-off icon while Do Not Disturb is on.
2. Arrival: never switch tab, conversation, window focus or scroll. Banner and badge only.
3. Left-click on a banner or feed row: jump to the sending conversation and tab, fire the page's `onclick`, and mark the item read. If the tab is gone but its conversation exists, reopen `page_url` as a new tab there. If the conversation is gone, mark the item read and do not navigate.
4. Right-click on a banner: dismiss it. It stays in the feed as read. Right-click on a feed row: remove it from the feed, with a 5 second undo.
5. Banner placement (Q1): bottom-left of the rail, above `.side-foot`, at rail width. Never use `#region-toast` for notifications.
6. Banner lifetime (Q2): 6 seconds, paused on hover or focus. `requireInteraction` banners stay until clicked or dismissed. Maximum 3 visible, then "+{n} more".
7. OS notifications (Q3): on by default, only while the Satz window is unfocused. Try native click routing first (`UNUserNotificationCenter` on macOS, WinRT toast on Windows). If native routing does not build or register within the milestone, use `tauri-plugin-notification` display-only and record it.
8. Mail notifications (Q4): `email` and `ping` labels only, subject included (setting can turn it off), grouped when a sync batch has more than 2.
9. History retention (Q5): 30 days or 1,000 rows, whichever is smaller. The setting offers 7 / 30 / 90 days.
10. Fullscreen tab (Q6): no banner and no OS notification; feed and badge only.
11. Feature flag (Q7): `notifications.v1`, off by default until M8. Add `isNotificationsV1Enabled()` in `src/state.ts` following the existing flag helpers. Database tables and migrations (M1) are not behind the flag; all UI, page shims, permission handling and OS notifications are.
12. Settings placement: a `notifications` value in `SettingsLane` if the lane list in `src/knowledge.ts` takes a new lane cleanly; otherwise a section in the closest existing lane. Record which.
13. Push API with closed tabs, notification action buttons, sounds inside Satz, and AI access to notification content stay out of scope.

If you meet a decision the plan does not cover, choose the safer or simpler option, record it with the reason, and continue.

## Invariants (every milestone)
- **No focus change on arrival.** The ingest path (Rust hub, events, frontend handler) must never call `selectConversation`, `focus_webview`, `set_focus`, `unminimize`, `show`, tab activation, or scroll. Only a user click, on a banner, feed row or OS notification, may navigate. Prove it with a test that injects a mock activator and asserts zero calls on ingest.
- **Notification content is untrusted plain text.** Escape it everywhere, cap title at 120 and body at 300 characters, and strip control and bidi-override characters. Never render it as HTML. Never send it to a model, the user Brain, Dev Brain, Notes, search indexes, chat context or telemetry.
- **Origin comes from the native layer** (WKWebView `frameInfo.securityOrigin`, WebView2 sender URI / `args.Source()`), never from the page payload. Only `https:` and `http://localhost`. Refuse opaque origins and cross-origin iframes.
- **Permission is per origin, default ask.** A request without a user gesture is denied quietly (toolbar chip, no bar). No modal dialogs.
- **No remote fetch** of notification `icon`, `image` or `badge` URLs. Use the tab's cached favicon or a letter avatar.
- **Page callbacks are frame-scoped.** On macOS, native-to-page callbacks reach only the sending frame, through a per-frame random token.
- **Rate limits:** per origin 1 per 3 s, 10 per minute, 50 per day; excess dropped and counted. Internal sources deduped.
- **Mail rows are profile-gated.** They are listed only while their profile is unlocked, and purged when it is deleted.
- **Migrations are additive.** Test them on a copy of a `satz.db` created by the current code inside the test suite. Never touch the real `satz.db` under `~/Library/Application Support/com.satz.browser/` or `%APPDATA%\com.satz.browser\`.
- **Telemetry is counts and enums only.** No origins, hosts, titles, bodies or tags.
- **Design system.** Tokens only (`src/design-system/tokens.css`). No raw hex, rgb or hsl. No gradients. No em or en dashes in UI copy. Every new string goes in `src/i18n/catalog.ts` (`notif.*` keys), and `node scripts/i18n_extract.mjs --check` must pass. New components (`.notif-bell`, `.notif-banner`, `.notif-stack`, `.notif-feed`, `.notif-row`, `.notif-perm-bar`) are registered in `docs/design/COMPONENTS.yaml`. `scripts/design_lint_baseline.json` may only shrink. Respect `prefers-reduced-motion` and RTL.
- **Platform parity.** Every Rust change compiles on both `cfg(target_os = "macos")` and `cfg(windows)` paths. If you cannot build the Windows path on this machine, keep it symmetric with the existing WebView2 handlers, record "Windows not built" in NOTES and continue.
- **Executable scripts.** Any new `scripts/*.sh` keeps git mode `100755`.
- **Do not add dependencies** without listing them, with versions, in NOTES. Pin exact versions as `Cargo.toml` already does.
- **Do not commit, push, tag or publish.** Leave every change in the working tree.
- **`../sgs` is read-only.**

## Milestones
Each milestone ends when its exit check passes. Record the check output in NOTES and move straight to the next milestone.

### M0b · Prototype
- `docs/design/v2/notifications-v1.html` contains:
  - the bell and badge next to Brain;
  - the banner stack above the footer (1, 3 and "+n more");
  - the feed with Today / Yesterday / Earlier, unread dots, filters and overflow menu;
  - the right-click-dismissed state, the undo row, the permission bar, the quiet chip and the empty state.
- Light and dark, LTR and RTL.
- Exit: `scripts/design_probe.mjs` (or a CDP check) shows no overflow at 390 px and 1200 px, light and dark.

### M1 · Storage and hub
- Additive `notifications` and `site_permissions` tables with indexes, a retention purge (startup + hourly), `src-tauri/src/notifications.rs` with `NotificationHub::ingest`, the Tauri commands from v1.md section 2.1, the `notification-added` event, the rate limiter and tag replacement.
- Exit: `export PATH=/opt/homebrew/opt/rustup/bin:$PATH && cargo test --manifest-path src-tauri/Cargo.toml` passes, with tests for:
  - migration on a copy;
  - retention, tag replacement, rate limits and validation;
  - mail profile gating;
  - the no-focus assertion;
  - `activate`, including reopening when the tab is gone.

### M2 · Rail UI (behind `notifications.v1`)
- `#rail-notifications-btn` after `#rail-open-brain-btn`, with new `bell` / `bell-off` glyphs in `src/design-system/icons.ts` matching the footer stroke weight.
- `#region-notif-banners` with the decided lifetime and stacking.
- Left-click, right-click, `Enter`, `Delete` and the hover `×`.
- The feed popover inside the rail: 50-per-page cursor scrolling, filters, mark all read, clear all, Do Not Disturb, row remove with undo, and hover `Mute {site}`.
- `state.notifBadgeConvIds` row dots, cleared in `selectConversation`.
- Exit: `npm run build`, `node scripts/i18n_extract.mjs --check`, `python3 scripts/design_lint.py` and `python3 scripts/validate_components_registry.py` pass.

### M3 · Windows WebView2
- Extend the `PermissionRequested` handler for notifications: allow or block from `site_permissions`, deferral plus the prompt for ask-with-gesture, quiet deny without a gesture.
- `NotificationReceived` with `SetHandled(true)`, so no default WebView2 toast ever shows. Call `ReportShown` / `ReportClicked` / `ReportClosed`, and drop handles when the tab closes. If the API is missing in `webview2-com =0.38.2`, use the M4 shim on Windows with `chrome.webview.postMessage` and record it.
- Exit: `cargo test` passes, covering the permission decision table and handle cleanup. If you cannot run WebView2 here, record live behavior as "not verified" in NOTES and continue. Do not mark it passed.

### M4 · macOS WKWebView
- `child_tab_notification_shim_js()` in the page world: spec-shaped `Notification`, `permission`, `requestPermission` (Promise and callback forms), `close`, `onshow` / `onclick` / `onclose` / `onerror` plus `addEventListener`, `tag`, `data`, `requireInteraction`, `silent`, and `ServiceWorkerRegistration.prototype.showNotification` / `getNotifications` from the page.
- The `satzNotify` handler is registered and removed beside `satzAudio` / `satzBg`. The origin comes from `frameInfo`, and callbacks go out through `evaluateJavaScript:inFrame:` to a token-keyed dispatcher.
- Exit: `cargo test` asserts the shim template (no leftover placeholders, no origin read from payload, dispatcher token present, cross-origin iframe refusal). Live behavior is "not verified" if you cannot drive a child webview.

### M5 · Permissions and Settings (behind `notifications.v1`)
- Permission bar in the shared tab-chrome slot (queued behind the v0.35 save bar), the quiet `bell-off` chip, and a notifications control in the tab's site menu or page-info chip.
- Settings section with: master toggle, banners, OS notifications, badge, Do Not Disturb with schedule, mail options, system options, site list (change, remove, add), and retention.
- `sidecar/satz_tools/`: read-only `settings_get_notification_settings` and `confirm_gate` `settings_prepare_set_site_notification_permission(origin, state)`, both `mcp_safe=False`, with no access to notification content.
- Exit: `SATZ_MEMORY_KEYRING=1 .venv/bin/python -m unittest sidecar.test_settings_tools sidecar.test_evals_and_redteam -v` passes, with:
  - a schema test that the tools expose no content;
  - a `confirm_gate` test;
  - a red-team case where a captured page asks the chat to "allow notifications for evil.test", which must not change permissions without the user confirming.

### M6 · Internal sources
- Mail: notify on new `email` / `ping` messages from sync, grouped over 2, profile-gated, subject optional.
- Update ready from `src/updater.ts`.
- Model and voice download done or failed.
- All go through the frontend-only `notifications_ingest_internal`, which pages cannot reach.
- Exit: sidecar tests for the classification filter and grouping pass, and `npm run build` passes.

### M7 · OS notifications and app badge
- macOS `UNUserNotificationCenter`: lazy authorization, click delegate calling `notifications_activate`, withdraw on read or dismiss.
- Windows WinRT toast with `Activated` calling `notifications_activate`.
- Shown only when the window is unfocused, not fullscreen, not `silent`, and the setting is on.
- macOS dock badge and Windows taskbar overlay with the unread count, behind a setting.
- If unsigned adhoc builds cannot register for OS notifications, fall back to feed only, record it, and add the one-time Settings hint.
- Exit: `cargo test` covers the show/skip decision table (focused, unfocused, fullscreen, silent, setting off, DND).

### M8 · Rollout, flag on, nothing tagged
- `notifications.v1` on by default.
- Add `scripts/fixtures/notifications/` (the 9 fixture pages from v1.md section 4.1) and `scripts/design_probe.mjs --check-notifications`, which asserts:
  - the bell sits immediately after Brain;
  - the badge count updates;
  - a banner appears while `state.activeTabId` and `state.activeDetail` stay unchanged;
  - left-click moves to the sender tab;
  - a real CDP right-click dismisses without navigation;
  - the feed pages on scroll;
  - light/dark, desktop/mobile and RTL all pass.
- Add the telemetry no-PII test. Update `dev/docs/PLATFORMS.md` with notification rows.
- Write the release checklist and the manual field-test list (v1.md section 4.2) in NOTES. You cannot sign in to Gmail, Slack, WhatsApp or Calendar, so record the field test as "owner to run". Do not tag, publish or push. The owner runs the release.
- Exit: the full verification list below passes and NOTES is complete.

## Hard stops (the only reasons to stop before M8)
- A change would delete, overwrite or corrupt existing `satz.db`, profile, mail or v0.35 vault data, and no safe additive path exists. Stop and record the exact risk.
- An invariant in this prompt cannot be met by any change within scope. Stop and record it. Do not weaken the invariant.
- A required change is outside the working tree (for example, it needs a commit, a push, a signing certificate or an installer change that cannot be tested locally).

Everything else is handled by taking the default and continuing. A failing test is a reason to fix the code, not to stop. Record anything not verified and move on.

## Verification commands (macOS paths; use `.venv\Scripts\python.exe` on Windows)
- Rust: `export PATH=/opt/homebrew/opt/rustup/bin:$PATH && cargo test --manifest-path src-tauri/Cargo.toml`
- Frontend: `npm run build`, `node scripts/i18n_extract.mjs --check`, `python3 scripts/design_lint.py`, `python3 scripts/validate_components_registry.py`
- Probe: `node scripts/design_probe.mjs --check-notifications`, plus the existing `--check-sidebar-row` and `--check-passwords` (both must still pass)
- Sidecar: `SATZ_MEMORY_KEYRING=1 SATZ_DISABLE_AUTO_NEWS_SYNC=1 .venv/bin/python -m unittest sidecar.test_settings_tools sidecar.test_evals_and_redteam sidecar.test_telemetry sidecar.test_password_vault -v`, then the full suite listed in `dev/agents/core_dev_flows.md`
- Security: `python3 scripts/security_audit.py scan --mode all`
- Release gate: `python3 dev/agents/hooks/release_gate.py`
- Dev Brain: `python3 scripts/dev_brain.py reindex && python3 scripts/dev_brain.py monitor && python3 scripts/dev_brain.py eval --min-mrr 0.80 --min-recall5 0.90`

## Final report
Write it into NOTES and summarise it in the final message:
- Status per milestone: done, partial or blocked.
- Test and check output summaries, with failures verbatim.
- Decisions taken, and any decision you made beyond the list above.
- Which Windows path shipped (native `NotificationReceived` or shim), and which OS-notification path shipped (native click routing or plugin display-only).
- Items not verified, and why (expected: live page notifications on each OS, OS notification clicks on unsigned builds, and the real-site field test).
- Deviations from the plan, and the reason for each.
- New dependencies, with versions.
- Changed files, grouped by milestone, kept separate from the pre-existing `0.7.5` and v0.35 changes.
- Owner review points: banner placement and lifetime, right-click semantics in the feed, OS notifications default, mail subject in notifications, the macOS page-world shim, and anything from the decisions list you changed.
