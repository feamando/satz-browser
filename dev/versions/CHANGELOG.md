# Changelog

All notable milestone releases and pipeline changes for `satz-browser`. Historical milestone logs remain preserved in `NOTES_v0.3.md` through `NOTES_v0.23.md`.

## [0.7.14] - 2027-01-01
### Changed
- Consolidated News story articles and unboxed inline Perspectives (`v0.50`, see [`NOTES_v0.50.md`](NOTES_v0.50.md)): structured `ArticleDoc` renderer, Top stories and Pinned accordions without scores or family counts, chat answer block formatting, clickable Mail HTML/plain fallback links, safe `.md`/`.zip` note export with native macOS/Windows share sheet, and cooperative Stop generation for local and cloud turns.

## [0.7.13] - 2026-12-29
### Changed
- Brain graph store (v0.48): local SQLite graph with typed relationships, history and saved search vectors, migrated automatically once at unlock with backup and rollback; notes no longer slow after unlock; private and sensitive notes (passport, ID, IBAN, card, password) never linked or sent to cloud models; Private toggle for notes and Brain entries; Brain diagnostics in Settings and bug reports.

## [0.7.12] - 2026-12-28
### Fixed
- **"Most important email from the last 24 hours" picked a promo (`v0.47`, see [`NOTES_v0.47.md`](NOTES_v0.47.md)):** mail chat treated "last 24 hours" as search words, not a date range, and searched all mail for "hours". Old "expires in 24 HOURS" and "final hours" mails were sent to the model, and only 1 of the emails from the last 24 hours reached it.
  - **Time ranges:** questions with a time range ("last 24 hours", "today", "yesterday", "this week", "last 3 days", and German basics) now search only mail received in that range.
  - **Importance questions:** "most important", "urgent", "what did I miss" and "what should I reply to" (typos included) rank every email in the range by importance instead of keyword matching.
  - **Ranking:**
    - people asking you something come first;
    - then active conversations, including platform host threads you answered in the platform's app;
    - then deadline reminders, then booking, travel, order and payment updates;
    - promotions and newsletters rank last, even when they sit in your main inbox;
    - one thread counts once, and one automated sender takes at most two places;
    - booking and billing wording is understood in English, German, Russian, Spanish and French.
  - **Coverage:** the model is told what it is looking at, for example "76 messages in the last 24 hours, 8 most important shown", so it can no longer call a keyword sample the most important email.

## [0.7.11] - 2026-12-27
### Added
- **New note hotkey:** `Cmd+Option+N` (macOS) / `Ctrl+Alt+N` (Windows) opens Notes and starts a new note from anywhere, including while focus is inside a web page (native menu accelerator on macOS, WebView2 accelerator on Windows). It does nothing while locked and only opens the Notes unlock gate when no profile is unlocked.
- **Browser search capture (`v0.44`, see [`NOTES_v0.44.md`](NOTES_v0.44.md) and [`DECISION_v0.44_browser_search_capture.md`](../docs/DECISION_v0.44_browser_search_capture.md)):** agent web search now renders your chosen search engine (Settings > History, DuckDuckGo by default) in a hidden, cookie-free tab and reads the results from the page, so no API key is needed.
  - **Fallback order:** the Brave or Kagi API (when a key is set), then the basic `ddgs` fallback.
  - **Kagi:** can use your logged-in session through a new opt-in toggle, off by default.
  - **Guardrails:**
    - stop at CAPTCHAs, consent and login walls, with a 10-minute backoff for that engine;
    - runs only during an active request;
    - one results page per query;
    - never logs in, fills forms or accepts anything on your behalf;
    - 30-minute cache;
    - the same query scrubbing as API search;
    - the capture tab is never shown and never takes focus.
  - **In chat:** answers show "Searched with <engine> (private tab)".
- **Touch ID / Windows Hello card in Settings chat:** asking to set up fingerprint or device unlock now shows a card. Depending on the profile state, it offers to unlock the profile first, explains that device unlock is unavailable, offers "Set up Touch ID / Windows Hello", or shows that it is on with a "Turn off" link. The card links to the device-unlock control in Settings > Profiles, and your PIN never passes through chat.

- **Unlock animation (`v0.45`, see [`NOTES_v0.45.md`](NOTES_v0.45.md)):** after your PIN or Touch ID / Windows Hello, the Satz dither disc fills dot by dot as each real unlock step finishes, with a live list beneath it: Unlocking vault, Loading your notes and Brain, Opening your mail (with the indexing count), Catching up news. The disc then dissolves into the dotted canvas as the app appears.
  - **Inline unlocks:** Home, first run, and the Mail, News, Drive and Notes gates show a compact disc with one status line; the old blurred overlay is gone.
  - **Faster hand-off:** the app opens once the vault, notes and Brain are ready, plus up to 1.2 s for mail and news. Anything still loading continues in a small chip, and the For you feed no longer delays unlock.
  - **Failures:**
    - a failed notes or Brain step offers Try again for that step only;
    - a wrong PIN shakes once;
    - cancelling Touch ID returns to the PIN field.
  - **Reduced motion:** shows the same steps without movement.
- **Settings chat knows every setting:** profile photo, search engine and agent search, history, keyboard shortcuts, notifications and the rest, each with a card that opens the right place in Settings.
  - **Gate:** a new release check (`scripts/settings_chat_coverage_check.py`) fails when a Settings section has no chat tool, card, keyword route or test prompt, so new settings cannot ship without it.
  - **Model:** what the model is told it can do is generated from that map.
  - **Typos:** requests like "add foingerprint to unlock" or "tuch id" still find the right card.
  - **Model roles:** "use Mistral everywhere" now sets every model role.

### Fixed
- **Wrong app version:** Settings chat, telemetry and health checks reported `0.5.0` instead of the installed version. The shell now passes its real version to the sidecar, and the release gate fails if the two ever differ.
- **Empty chat answers:** a stalled model reply was saved as a success with no text. Empty answers are retried once on the next effort tier, then shown as an error with Retry. A stalled stream ends cleanly after 25 to 90 s depending on effort.
- **For you feed crash:** a SQLite error when the feed was built while other jobs used the store; it now reads under the store lock and falls back to the last good feed.
- **Settings chat:**
  - **Questions stopped changing settings:** for example, "is auto translate on for mail?" used to switch it on.
  - **No more redundant unlock cards** for an already-unlocked profile.
  - **The status summary names the real model:** it said "Planck local mode" with a cloud model selected.
- **Settings > History:** said "Unlock a profile" while you were unlocked; it now loads its own settings after unlock and offers Retry if loading fails.
- **Mail:**
  - **Re-linking an account** no longer deletes its folders and messages.
  - **Re-saving a message** no longer drops your labels, extracted details and actions.
  - **A send that times out after the message was handed to the server** is never resent automatically; it says "may have been sent, check your Sent folder".
  - **Sync reconnects after a timeout** instead of reusing a dead connection.
  - **A removed account** no longer causes errors from a sync still running.
- **Background jobs:**
  - **Drive files** that return 401, 403, 404 or 410 back off (1 h, 6 h, 24 h, then weekly) instead of being retried every pass.
  - **Bookmark indexing** backs off per site and skips sites that need a login.
  - **Translation batches** retry and split on timeouts instead of failing whole.
  - **Mail processing** caps heavy steps and records which step overran its time budget.
- **Unlock edge cases:** Try again after a Brain failure retried every step, and a cancelled unlock could write into the next one; both fixed.
- **Notes editor:** the active formatting chip in dark mode is readable.

- **Settings chat promising a card that never appeared:** biometric requests no longer fall through to the generic profile list. A new guard checks Settings and News Settings replies that claim a card or button: it attaches the matching card, or removes the false claim (and any bare "Done.") and says honestly that no card was shown (`sidecar/satz_tools/claimed_card_guard.py`, `sidecar/satz_tools/fallback.py`).

### Changed
- **Developer pipeline:**
  - **Stop hook:** it no longer blocks on errors in files another agent is still writing, but still blocks on breakage in files the session itself edited.
  - **UI probes:** they bound every DevTools call, never leave headless Chrome running after being killed, and name the stuck step when they hang.
  - **Postmortems:** every root cause from this release is recorded in `dev/agents/evals/error_log.jsonl`.

## [0.7.10] - 2026-12-26
### Added
- **Profile pictures (`v0.43`, see [`NOTES_v0.43.md`](NOTES_v0.43.md)):** Each profile can have a photo, added in Settings > Profiles, from the rail profile menu, or optionally while creating a profile.
  - **Where it shows:** the sidebar, the profile switcher, the lock screen and every unlock panel, with the initial as fallback.
  - **Upload limits:** PNG, JPEG and WebP only, up to 10 MB, detected from the file content. SVG and animated images are refused, and oversized or decompression-bomb images are rejected before decoding.
  - **Saving:** a square crop and zoom in the app. The sidecar re-encodes the photo to WebP at 256 px and 64 px with all EXIF, GPS and other metadata removed.
  - **Storage:** the photo is stored next to the profile, outside the encrypted vault, so the lock screen can show it. "Show my photo on the lock screen" (on by default) hides it while locked when turned off.
  - **Portability:** photos travel in `.satzprofile` bundles.
- **Shared unlock panel (`src/unlock_panel.ts`):** one component for the lock screen (every lock reason), the Home and first-run unlock, and the Mail, News, Drive and Notes gates. It brings one timing model to all of them: enter fade and scale, one shake per failed attempt, and a success check before fading out (about 460 ms; instant with reduced motion).

### Fixed
- **Touch ID / Windows Hello after autolock and at startup:**
  - **Status cache:** the cached per-profile enrollment status was wiped by platform-only checks (since `0.7.9`), which hid the biometric button and suppressed the prompt. Refreshes no longer prune profiles unless the full profile list is known, and a stale reply can no longer overwrite a newer enrollment.
  - **Re-reads:** every profile's status is re-read on each lock and at the startup lock.
  - **Prompt trigger:** after an inactivity lock, the prompt is offered on the first key, click, real mouse movement or when the window becomes visible again, not only on window focus. A manual lock still never prompts right away (`src/device_unlock.ts`, `src/lock_screen.ts`, `src/lock.ts`, `src/onboarding_v2.ts`, `src/main.ts`).
- **Notes screen:** the Notes main screen now sits on the dotted canvas like the other screens. The library shows the dots through its panel, and the note page is frosted glass. With reduced transparency both panels are solid.
- **Notes editor (dark mode):** the active formatting chip in the toolbar is readable again.

### Changed
- **README:** new screenshots (Home, News, Notes, unlock panel, first run) and a description of `0.7.9` and `0.7.10`.

## [0.7.9] - 2026-12-26
### Added
- **Browsing History & Autosuggest (`v0.41`, see [`NOTES_v0.41.md`](NOTES_v0.41.md)):** Satz now keeps a private, per-profile history of the pages you visit and the searches and requests you type. Nothing is recorded while locked, in guest or private sessions, or from Settings.
  - **Suggestions:**
    - The command bar and start bar suggest past requests, searches, pages, bookmarks and open tabs.
    - The address bar is a real dropdown with inline completion ("git" becomes "github.com/").
    - `Shift+Delete` removes any suggestion.
  - **History view:** `Cmd+Y` / `Ctrl+H`. Search, day groups, remove an entry or forget a whole site, reopen recently closed tabs (`Cmd+Shift+T` / `Ctrl+Shift+T`), and Clear browsing data by time range.
  - **Settings > History:**
    - keep history on or off;
    - retention (default 90 days);
    - suggestion sources;
    - a default search engine (DuckDuckGo stays the default);
    - opt-in suggestions from the search engine (off by default, with a warning);
    - import from Chrome, Edge, Brave, Arc, Vivaldi, Firefox and Safari.
  - **Portability:** history travels in `.satzprofile` bundles.
  - **Chat:** chat can look up a page you visited only through a private tool that needs your confirmation before anything goes to a cloud model.
  - **Platforms:** in-page (single-page app) navigations are recorded on macOS and Windows.
- **Onboarding Refresh (`v0.42`, see [`NOTES_v0.42.md`](NOTES_v0.42.md)):** a new first-run flow:
  - language detected from your system;
  - create a profile and offer Touch ID / Windows Hello right away, with the lock defaults shown;
  - pick a local or cloud model (a recommended model is preselected);
  - one "Your defaults" screen that shows every on-by-default learning, cloud, history, notification and update setting with the same warnings as Settings;
  - "Bring your stuff" (passwords CSV, bookmarks and history from your other browser);
  - topics to follow.
  - **After onboarding:**
    - Home shows a Get started checklist that completes as you use Satz;
    - a re-anchored guided tour;
    - for existing profiles, a "New to set up" card instead of the full flow.
  - **More:** "Try without a profile" is always a guest session, with an offer to keep its chats when you create a profile. Every new profile gets the same setup, however it was created. Settings "Set up again" replaces "Replay guided tour".

### Fixed
- **Guided tour:** it had stopped appearing after the v0.31 sidebar redesign, and could leave website tabs hidden until Escape. Every stop now anchors, and missing anchors are skipped (`src/rail.ts`, `src/onboarding.ts`).
- **Primary and danger buttons:** they had been silently unstyled since the design system v2 migration. This affected onboarding Continue, chat confirm and retry, mail send, feedback and the profile prompt. A new design-lint rule catches removed v1 class names (`scripts/design_lint.py`).
- **Guest mode after creating or importing a profile from the startup lock:** guest mode is now turned off, so learning, the feed and the agenda work at once instead of after the next lock.
- **Hardened the onboarding entry from the startup lock.**
- **Locking during onboarding:** it no longer leaves the flow stuck. The step is restored after unlock.
- **Onboarding text and accessibility:** all onboarding text is localized, including the cloud disclosure and the model presets, and onboarding now follows the ARIA tab and dialog patterns.
- **Guest tabs** no longer write rows to the conversation page trail (`src-tauri/src/db.rs`).
- **`Mod+Shift+T`** reopens the last closed tab instead of opening a new one (`src/keys.ts`).

### Changed
- **Planning:** every plan from `v0.41` on must declare its onboarding impact against [`dev/docs/ONBOARDING.md`](../docs/ONBOARDING.md). This is enforced by `dev/agents/hooks/plan_onboarding_check.py` (planning-prompt reminder, Stop gate, release gate). The release gate also runs `scripts/onboarding_surface_check.py`, which checks that the step registry, the surface map and the tour anchors agree.

## [0.7.8] - 2026-12-25
First published release since `0.7.6`: it also contains everything listed under `0.7.7`, which was tagged but never published (its release build failed on a transient CI error).

### Added
- **Proper Locked State (`v0.39`, see [`NOTES_v0.39.md`](NOTES_v0.39.md)):** Full-window lock screen that appears whenever Satz locks (manual, inactivity, sleep, screen lock, startup), with the PIN field focused, Touch ID / Windows Hello offered when you return, switch profile, and restore of your exact view and unsent drafts after unlock. Native inactivity detection (input while focused, visible media, recordings) with a 60 s "Locking soon" bar, a Settings Lock section (5 / 15 / 30 / 60 min / Never, lock on sleep, keep unlocked while media plays), `Cmd+Option+L` / `Ctrl+Alt+L` and a macOS "Lock Satz" menu item, redacted OS notifications while locked, and temporary guest sessions at startup that never show saved conversations.
- **Adaptive Profile & Unified Feed (`v0.40`, see [`NOTES_v0.40.md`](NOTES_v0.40.md)):** The start feed becomes Brief, Needs you, Coming up and a ranked For you stream with a reason on every item, "Also in" merging and "Why am I seeing this?". Satz learns a private per-profile interest model from your own actions (dwell, typed searches, notes, mail replies, follows, feed opens and hides), turns reservation and delivery mail into an agenda with trips, and uses one fenced profile summary to guide local models and, scrubbed and disclosed, cloud models. Settings > Profile & personalization holds the learning toggle, Reset learned interests, and the cloud, search and summary choices with their warnings.

### Fixed
- **Websites in tabs (YouTube, video players such as video.js on Corridor Digital):** pages no longer run with a frozen `Object.prototype`. Tauri's `freezePrototype` option is applied to every webview, including website tabs, where it broke YouTube's app shell and stopped video.js from loading. The freeze now lives in the app UI's `public/boot.js`, so Satz's own window keeps the hardening (`src-tauri/tauri.conf.json`, `public/boot.js`).
- **Notes after unlock:** the notes library is reloaded as soon as you unlock while on Notes, instead of showing 0 notes until you navigate away and back; an in-flight background poll can no longer re-apply a stale "locked" state after a successful unlock (`src/lock.ts`, `src/main.ts`).
- **Notification count:** the bell counts only notifications you have not seen yet; opening the feed marks them seen, and locking or unlocking the profile clears the count (`src/notifications.ts`, `src/main.ts`).
- **Notification clicks:** clicking an email notification opens that email; grouped "N new emails" notifications open the matching Mail lane (`src/notifications.ts`, `src/main.ts`).
- **Feed content quality (`sidecar/satz_text_clean.py`, `sidecar/satz_mail_pipeline.py`, `sidecar/satz_mail.py`):** summaries no longer show consent banners, capture markers, tracking URLs or notification counters; "reply waiting" only for real asks from people (one per thread, never a URL as the ask, quoted text and reply subjects ignored); receipts name the actual merchant instead of the payment processor; promo codes need a real code and an explicit expiry.
- **Triggered watches in the feed** keep their `watch_triggered` kind and show the actual change (for example `EUR 129.00 -> EUR 99.00`) in the title.
- **CI & Release Reliability (`package-lock.json`, `scripts/security_audit.py`, `.github/workflows/`):** the notes-editor packages had been resolved through a private registry mirror, which CI runners cannot reach, so `npm ci` hung and crashed (`Exit handler never called!`) and the `0.7.7` build never finished. All lockfile entries now resolve from the public npm registry (same integrity hashes), the security audit fails any lockfile entry outside `registry.npmjs.org`, and `npm ci` retries up to 3 times.

## [0.7.7] - 2026-12-22
### Added
- **WYSIWYG Notes Body Editor (`v0.38`, see [`NOTES_v0.38.md`](NOTES_v0.38.md)):** Replaced the plain `<textarea>` body editor with a lazy-loaded Tiptap/ProseMirror rich Markdown editor (`src/notes_editor/`, `179.44 kB` gzipped lazy chunk via local shims in `vite.config.ts`) enabled by default via `notes.wysiwyg` (`isNotesWysiwygEnabled()` in `src/state.ts`), using `markdown-it` (`html: false, linkify: false, typographer: false`) and `prosemirror-markdown` with structural hashing and byte-exact single-block edit locality (`97/97` fixtures, `25` Python tag/wikilink parity cases).
- **Rich Authoring UX, Tables, Pickers & Safe Clipboard Handling (`src/notes_editor/{ui,editor,markdown,schema}.ts`, `src/notes_v2.ts`, `src/keys.ts`):** Added desktop formatting toolbar / mobile (`<= 760 px`) `"Aa"` sheet, floating selection bubble toolbar, unified `/` slash and `+Insert` menu, inline GFM tables (`3x3` header default, `Tab`/`Shift+Tab` navigation, row/col/alignment controls) & dividers, scheme-validated link popover (`Mod+K` inside `.nv2-editor`, global sidebar filter unchanged outside), live `[[wikilink]]` & `#tag` chips with autocomplete pickers and unknown-note creation offer, Rich/Markdown segmented mode toggle (`satz.notes.editorMode`), pure-TypeScript HTML/Markdown/URL/file paste & drop sanitization with click-to-load HTTPS remote image placeholders (`referrerPolicy="no-referrer"`), RTL / `dir="auto"` / reduced-motion accessibility support, and `80 ms` trailing serialization debounce (`21,411` words opening in `~30 ms`, `0.2 ms` in-page typing p95).

### Fixed
- **Python Notes Body Preservation (`sidecar/satz_notes.py`):** Added fenced-code-block awareness to `parse_note_markdown` / `parse_markdown_blocks`, preserved `---` dividers in `_blocks_to_plain_body`, and kept `notes_body` byte-exact across inline GFM table/divider save and reload without altering storage format or `/notes/v2/*` APIs.
- **Notifications Feed Surface (`src/notifications.ts`, `docs/design/v2/notifications-v1.html`):** Switched `#notif-feed-popover` from `.glass` to opaque `.notif-feed` card surface styling.

## [0.7.6] - 2026-12-22
### Added
- **Password Vault & Autofill (`v0.35`, see [`NOTES_v0.35.md`](NOTES_v0.35.md)):** Upgraded encrypted vault storage to `satz-vault/2` with Mozilla PSL (`sidecar/data/public_suffix_list.dat`) eTLD+1 matching, tab save/update prompt bar (`#region-pw-bar`), Fill v2 chooser (`Mod+Shift+L`), dedicated `Passwords` settings lane (`src/passwords_view.ts`), 5-format CSV import/export (`sidecar/satz_password_import.py`), 60s re-authentication grace, clipboard auto-clear, and 6 Settings password tools (`sidecar/satz_tools/settings_passwords.py`).
- **Unified Notifications & Site Permissions (`v0.36`, see [`NOTES_v0.36.md`](NOTES_v0.36.md)):** Added sidebar unread notification bell and drawer, non-focus-stealing banner stack (`#region-notif-banners`), persistent `notifications` and `site_permissions` SQLite tables, `WKWebView` / `WebView2` web notification interception with per-site permission chrome (`#region-notif-perm-bar`), native OS banners (`UNUserNotificationCenter` / WinRT), and Dock/taskbar unread badge counts across mail, updates, downloads, and Whisper downloads.
- **Shared Safe Fetch & Turn-Level Privacy Controls:** Added centralized SSRF-hardened `safe_fetch` (`sidecar/satz_safe_fetch.py`) with DNS pinning, per-hop IP validation, automatic `Authorization`/`Cookie` header stripping on cross-origin redirects, and byte/time limits across web, news, drive, mail unsubscribe, preview, and tab capture fetches, alongside turn-level privacy scoping with inline outbound confirmation cards, ephemeral non-persistent webview sessions for model page reads, cloud-disclosure badges, and strict grounded-only source previews.
- **Runtime Lockfiles & CI Security Hardening:** Added SHA-256 hashed runtime lockfiles (`requirements-runtime.lock`, `requirements-runtime-win-cpu.lock`) enforced with `--require-hashes`, SHA-pinned GitHub Actions with minimal read permissions and a protected `release` environment, plus initial `v0.38` WYSIWYG notes planning documents (`dev/plans/v0.38-notes-wysiwyg/`).

### Changed
- **Mail, Notes v2 & Audio UX Improvements:** Improved email iframe link-title matching (`markEmailLinkOpenedRecently`, `consumeRecentEmailLinkOpen`, `findEmailIframeLinkLabel`), added Notes v2 Command/Ask bar (`#nv2-ask-btn`), `Pinned` and `Captured` kind filters, unified `Record` menu (`Meeting` / `Thought`), tag filter reset, and Whisper model download completion alerts (`src/audio.ts`).
- **IPC, Shell, Mail & Model Security Hardening:** Restricted native Tauri command handlers strictly to the trusted main application UI webview (`withGlobalTauri: false`), enforced Strict CSP and `freezePrototype: true` with a per-command Tauri ACL capability manifest, replaced email sanitization with allowlist HTML cleaning (`nh3`) paired with Rust-owned `satzmail://` CSP headers and strict inline attachment preview checks, isolated `satzBg` and DOM capture scripts into dedicated content worlds, gated popups and per-origin media/clipboard permissions, upgraded portable profile bundles to v2 (`Argon2id`) and biometric quick unlock to per-enrollment wrapping keys, switched desktop/sidecar startup to ephemeral port binding with stdin secret piping and `/health` HMAC checks, and hardened model loading (`weights_only=True`, `safetensors` preference, `trust_remote_code=False`, shipped Planck SHA-256 verification, and 40-char commit pinning).
- **Agent Action Boundaries, Brain Containment & Scrubber Consolidation:** Enforced per-round tool allowlists, explicit Web toggle checks inside search/fetch tools, interactive confirmation gates for sensitive tab navigation, settings mutations, and login origin updates, per-turn randomized nonce source boundaries, Brain path containment and explicit user-store guards, structured parameter passing for page translation, and consolidated secret/PII redaction in `satz_scrubber.py`.

## [0.7.5] - 2026-12-21
### Changed
- **Sidebar Bookmark & Conversation Row Menu Enhancements (`src/rail.ts`, `src/main.ts`, `src/api.ts`, `src/state.ts`, `src/types.ts`, `src/i18n/catalog.ts`, `src-tauri/src/db.rs`, `src-tauri/src/lib.rs`):** Added `primary_url` conversation matching across Saved and Conversations rows, `rename_bookmark` command and inline rename workflow, URL deduplication in `add_bookmark`, and unarchiving when pinning archived conversations (`scripts/design_probe.mjs` + `docs/design/v2/sidebar-motion-options.html`).

### Fixed
- **Sidebar Row 3-Dot Action Menu Clickability (`src/design-system/components.css`, `scripts/design_probe.mjs`):** Added `position: relative; z-index: 1;` on `#region-rail .row-slot .row-acts` and `pointer-events: none;` on hovered/focused `#region-rail .row-slot .row-meta` so invisible `.row-meta` overlays no longer intercept real mouse clicks on row `⋯` buttons, with real-mouse CDP hit-testing and archive regression checks in `design_probe.mjs --check-sidebar-row`.
- **macOS WKWebView Popup UA & Background Tab Throttling (`src-tauri/src/webview_manager.rs`):** Added `macos_safari_ua_application_name_from()` and set `WKWebViewConfiguration.setApplicationNameForUserAgent` in `build_macos_tab_wk_config` so native `window.open` auth popups retain `Version/27.2 Safari/605.1.15`, and configured `BackgroundThrottlingPolicy::Throttle` on child tabs in `build_child_tab_webview_builder` so hidden or switched FairPlay/HLS media tabs are not hard-suspended.

## [0.7.4] - 2026-12-16
### Changed
- **Unified Settings & News Settings (`v0.34`):** Merged News Settings into the unified Settings workspace (`Chat | Manual Browser Settings | Manual News Settings` in `src/tabs.ts`, `src/main.ts`, `src/news.ts`, `src/knowledge.ts`, `src/i18n/catalog.ts`), upgraded the Settings + News model harness and fallback orchestration (`sidecar/satz_web_harness.py`, `sidecar/satz_models.py`, `sidecar/satz_tools/fallback.py`), added read-only MCP capability discovery (`settings_list_capabilities` in `sidecar/satz_tools/settings_status.py`, `ToolRegistry.describe_catalog` in `sidecar/satz_tools/registry.py`), extended `settings_get_summary(section="news")` and `news_settings_capture_interest_sources(action="sync_feeds")`, and upgraded interactive `news_settings_status_card` controls (`src/chat.ts`). See [NOTES_v0.34.md](NOTES_v0.34.md).

### Fixed
- **macOS Child WebView Titlebar Inset & Navigation Chrome Clipping (`src-tauri/src/webview_manager.rs`):** Fixed `window_titlebar_inset()` under `TitleBarStyle::Visible` (`NSWindowStyleMaskFullSizeContentView`) via `compute_macos_titlebar_inset_from_rects()` using live `NSWindow.contentView.frame` vs `NSWindow.contentLayoutRect` (`32.0 pt` on macOS 27.2.1 instead of `0.0` in `0.7.1` or stale `28.0` fallback in `0.7.0`), eliminating tab-strip/chrome clipping on open browser URL tabs and preserving exact alignment across vertical resizes and fullscreen transitions.

## [0.7.3] - 2026-12-16
### Added
- **Notes System v2 (`v0.32`, merged into `0.7.3`):** Unified single-page Brain-connected capture hub (`src/notes_v2.ts`, `sidecar/satz_notes_*.py`), SSRF-hardened link parsing with per-hop zero-cookie validation and cached OG/snapshots, media asset import (25 MB/file & 500 MB profile cap, magic-byte sniffing, EXIF strip, thumbnails, cascading cleanup), explicit active-tab clipping (`clip_active_tab_article`) and chat capture with G1 challenge stop guard, unified FTS-first search across 7 entity types, 10s bulk-delete undo, local-first assistant blocks with explicit preview + hash confirmation before cloud use, `[[...]]` backlinks/`chat_pinned` Brain context, single `Record` menu (`Meeting` / `Voice`), and removal of legacy v1 notes UI/routes. See [NOTES_v0.32.md](NOTES_v0.32.md).

### Changed
- **Sidebar Ordering, Row Menu Actions & RHS Open-Tab Control (`v0.33`):** Restored sidebar section order beneath `WORK` (`Pinned`, `Saved`, `Conversations`, `Archived`) with token-styled scrollbars, fixed three-dot row menu (`Pin tab`, `Bookmark`, `Archive`, `Rename`, `Delete`), enabled RHS assistant active-tab actions/navigation (`POST /tab/action`, `POST /tab/control`), and replaced YouTube embed iframes with `.chat-video-thumb` preview cards. See [NOTES_v0.33.md](NOTES_v0.33.md).

## [0.7.2] - 2026-12-15 (Merged into 0.7.3)
### Changed
- Internal prep version for Notes System v2 (`v0.32`); folded directly into the `0.7.3` release without a standalone tag. See [NOTES_v0.32.md](NOTES_v0.32.md).

## [0.7.1] - 2026-12-15
### Fixed
- **Unified Content Width & Dot-Grid Canvas (`src/design-system/tokens.css`, `src/design-system/components.css`, `scripts/design_lint.py`):** Expanded `--measure` from `620px` to `780px` and aligned Home (`.home > .home-hello`, `.home > .cmd`, `.home > .home-cols`, `.home > .card.start-unlock-card`), Command Bar (`.cmd-backdrop > .cmd`, `.cmd.cmd-bigbar`), and Chat/Settings threads (`.thread`, `.thread.settings-thread`) on the same measure. Restored the `16px` `--dot` radial-gradient grid across `.stage` while setting `.shell > .main` to `var(--ground)`, permitting semantic `var(--dot)` radial-gradients in `scripts/design_lint.py`.
- **macOS Child WebView Titlebar Inset & Glass Chrome Spacing (`src-tauri/src/webview_manager.rs`, `src/tabs.ts`, `src/main.ts`, `src/design-system/components.css`):** Fixed macOS `window_titlebar_inset()` to compute `NSWindow.frame.height - contentView.frame.height` live on the main thread (and `0.0` in fullscreen) rather than relying on stale `window.inner_size()`, updated child-webview creation fallback y-offset (`108.0`), enforced `.chrome` bottom margin clearance plus `chromeResizeObserver` and `Math.ceil(chromeRect.bottom) + 4` floor in `measureSlotBounds()` so the top glass bar never overlaps active page content.
- **Sidebar Affordances, Chevrons, Mail Sub-Rows, Footer & Theme Controls (`src/rail.ts`, `src/state.ts`, `src/i18n/catalog.ts`, `src/main.ts`, `src/design-system/components.css`, `docs/design/COMPONENTS.yaml`):** Fixed open `.disc.is-open` disclosure chevron orientation (down when expanded), replaced confusing `Unread` conversation filter with dynamic `All | Alerts | Pinned` (showing `Alerts` only when active watch/audio/streaming alerts exist) plus descriptive hover tooltips, restored indented per-account Mail inbox sub-rows (`.nav-item.sub`) under `Mail` when accounts are connected, removed duplicate sidebar Home (`#rail-home-btn`) and `WORK` `Chat` (`#rail-work-chat-btn`) entries (the `Satz` wordmark opens Home and `New` opens and focuses a fresh conversation), removed duplicate sidebar Theme switcher (leaving Theme in Settings), and aligned the sidebar footer into a single horizontal row with an avatar-only `#rail-profile-btn`.
- **Composer Source Pill Toggle Hover Specificity (`src/design-system/components.css`):** Fixed `.btn.is-on`, `.btn.btn--secondary.is-on`, and `[aria-pressed="true"]` hover specificity so toggled source pills (`Web`, `Mail`, `Drives`, `Image`) display active selection clearly on hover and click in both Light and Dark themes.
- **Verification & Design Tooling:** Updated `scripts/build_components_gallery.py`, `docs/design/COMPONENTS.yaml`, and `scripts/design_probe.mjs`, passing `design_lint.py` (`0` violations), `validate_components_registry.py`, and all 23 screens across Desktop (`1200x800`) and Mobile (`390x844`) Light and Dark modes.

## [0.7.0] - 2026-12-15
### Added
- **Design System v2 Permanent Rollout & macOS Squircle Icon (`v0.31`):** Shipped Design System v2 globally across all 23 screens (glass two-row browser chrome, grouped sidebar with fixed-slot row actions, unified disclosure accordion, message action bar, floating composer dock, Command K palette, semantic `--ground`/`--solid`/`--field` palette for Light and Dark modes, reduced-motion guards, consolidated 16px SVG icon set in `src/design-system/icons.ts`, updated component gallery `docs/design/components.html`, and macOS rounded-square dithering icon in `src-tauri/icons/`). Removed the `design.v2` feature flag, legacy CSS classes, and legacy token aliases (`--canvas`, `--panel`, `--sunk`, `--glass`, `--focus`, `--r-xs`..`--r-pill`), zeroed `scripts/design_lint_baseline.json` (`0` violations), and eliminated all `v1-legacy` entries from `docs/design/COMPONENTS.yaml` (`48` components, `795/795` CSS classes). See [NOTES_v0.31.md](NOTES_v0.31.md).
- **Local Model Eval Capture (`v0.30`):** Added privacy-scrubbed local eval case storage (`sidecar/satz_eval_store.py`, `sidecar/satz_evals.py`) and one-click "Save failure as test" workflow from chat message actions (`sidecar/test_eval_logs.py`, `sidecar/test_evals_and_redteam.py`).
### Improved
- **News Consolidation Quality & Chat Card UX (`v0.30`):** Replaced raw `LIMIT 120` briefing retrieval with a stratified `72h` per-domain window (`dom_rn <= 4`) and topic-digest round-robin selection, skipped `entity_type="story"` in `build_local_interest_signals()`, sanitized topic keywords (`_sanitize_topic_keywords`), disambiguated ambiguous topic tokens (`games`, `culture`, `books`, `series`, `supply`), indexed URL path slugs into `satz_news_fts` with `slug_rare_boost` in `hybrid_search_articles()`, prevented standalone section-heading false positives in `faithful_news()`, normalized list-structured Magistral/Mistral `content` chunks via `extract_openai_text_content()`, collapsed chat `news_stories` and `mail_summary` cards by default (`state.expandedNewsStoryLists`, `state.expandedMailSummaryCards`), structured Mail summary/Q&A responses into scannable bullet lists (`sidecar/satz_models.py`, `sidecar/satz_web_harness.py`), and fixed inline bold-italic markdown links (`formatCitationsInText` and `.inline-page-link`). See [NOTES_v0.30.md](NOTES_v0.30.md).
- **Tab Navigation & Layout Fixes:** Added `Cmd/Ctrl+Click` and middle-click tab opening (`src/tabs.ts`), fixed telemetry popover horizontal clipping/scrolling (`src/design-system/components.css`), and fixed mobile tracked-story card action button wrapping in News Settings (`src/news.ts`, `src/design-system/components.css`).

## [0.6.1] - 2026-12-07
### Added
- **Interest-Driven News Source Capture & Scalable Indexing (`v0.28`):** Added `user_override` tracking and `satz_news_domain_probes` negative-cache table (`sidecar/satz_news.py`), category/domain beat taxonomy (`sidecar/config/news_registry_overlay.json`), `sync_interest_driven_sources()` trickle-probing feed-eligible registry domains and frequently visited sites matching the user's tracked topics and local interest signals, non-blocking passive `<link rel="alternate">` feed capture in `ingest_page()`, 30-day article/FTS/embedding retention pruning (`prune_old_news_articles()`), tiered polling cadence + batch cap, expanded FTS5/Planck13 index backfill, stratified `recluster_and_rank()` (`<= 12` per domain, `LIMIT 2000` with inverted token lookup), `/news/feeds/bulk`, Sources bulk controls (`src/news.ts`), and `news_settings_capture_interest_sources` chat tool (`sidecar/satz_tools/news_settings.py`, `sidecar/satz_tools/fallback.py`).
### Changed
- Enable Web search by default on the Start and Command search block (keeping Mail, Drives, and Notes opt-in) and collapse referenced email lists in chat by default so assistant responses remain visible.
- Un-pause untouched core starter news feeds (`meduza.io`, `kyivindependent.com`, `lemonde.fr`, `spiegel.de`, `npr.org`, `abc.net.au`, `cbc.ca`) and display `Available` instead of `Paused` for feeds not explicitly paused by the user.
### Fixed
- Stop audio/video playback immediately when closing or archiving tabs across macOS `WKWebView` and Windows `WebView2` (`src-tauri/src/webview_manager.rs`, `src-tauri/src/lib.rs`, `src/main.ts`): halt JS/DOM/stream/PiP playback, suspend `WKWebView` media, detach `satzAudio`, unload to `about:blank` (counteracting `wry`'s `retain()` on `Drop`), close tab webviews when archiving conversations, and guard against layout-sync resurrection races.

## [0.6.0] - 2026-12-07
### Added
- **Local Whisper Voice Interaction & Pinned Brain Notes (`v0.25`):** Native cross-platform Rust audio capture (`src-tauri/src/audio_capture.rs` with WASAPI Process Loopback on Windows, CoreAudio Process Tap dynamic probe on macOS, `cpal` mic capture, and RAM-only 16 kHz PCM streaming), RAM-only `TranscriptionSession` + `WhisperRuntime` (`faster-whisper>=1.1.0` primary with `transformers` fallback and on-demand Hugging Face Whisper downloads in `sidecar/satz_whisper.py` & `sidecar/satz_local_models.py`), Markdown/YAML + FTS5 + Planck13 `NotesManager` (`sidecar/satz_notes.py`), pinned `conv-notes` Notes workspace (`src/notes.ts`, `src/audio.ts`), `[Rec]`/`[Mic]` chrome controls + `Mod+Shift+Space`, and Read/Act-isolated `search_notes`/`read_note`/`save_note` harness tools (`sidecar/test_whisper_notes.py`).
- **Mail & News Chat Results (`v0.26`):** `ChatResultShape` result routing (`mail_messages`, `mail_summary`, `news_stories`, `page_previews`), shared email accordion `renderEmailAccordionHtml` (`src/mail.ts` & `src/chat.ts`) with sandboxed iframes, grounded 7-day `build_mail_summary` (`sidecar/satz_tools/mail_summary.py`) excluding promotions and bulk senders, News cluster story cards capped at 6 in chat (`src/news.ts`, `sidecar/satz_news.py`), and `scripts/chat_results_check.mjs`.
- **Chat Generative Artifacts & Shopping Harness (`v0.27`):** Intent & slot clarification (`sidecar/satz_tools/chat_intent.py`, `clarify_card`), version `1.0` validated schemas & frontend registry (`sidecar/satz_artifacts.py`, `src/chat_artifacts/`), `[n]`-grounded `answer_sources` (`sidecar/satz_tools/answer_artifacts.py`), 2-to-4-column `comparison_table` with vehicle year/variant and `"unknown"` tracking (`sidecar/satz_tools/compare_artifacts.py`), merchant-agnostic `discover -> capture -> merge -> offer` shopping pipeline (`shop_capture.js` `v0.27-m5.1`, `shop_discovery.py`, `shop_capture.py`, `shop_merge.py`, locale `shop_seeds.json`, `G1-G7` guardrails, `sequential_focused` default), `locate_places` Open in Maps list (`sidecar/satz_tools/locate_places.py`), `chat.artifacts.v1` browsing preview gating, `shopping`/`locate` Read/Act isolation + counts-only telemetry, and expanded CI / `release_gate.py` coverage (`scripts/shop_capture_check.mjs`, `scripts/chat_artifacts_check.mjs`, `sidecar/test_shop_*.py`).
### Fixed
- **Dev Brain Search & Sidecar Bundle Resolution:** Demoted `*_eval_cases.{json,yaml}` fixture manifests during general `DevBrain.search` (`scripts/dev_brain.py`), resolving the `sidecar/test_dev_brain.py:113` BM25 tie while keeping all eval nodes indexed (`hit@1=0.8824`, `mrr=0.9265`). Fixed `resolve_repo_root_with_paths` (`src-tauri/src/lib.rs`) precedence and `shop_m0_spike.py` focus-fallback attribution.

## [0.5.8] - 2026-12-01
### Changed
- v0.24: Cmd/Ctrl+F find-in-page bar on site tabs (WKWebView + WebView2); dynamic, personal News topic suggestions from your own questions, Brain, trending and related stories with truthful reasons (static catalog is cold-start only); News Settings answers status questions from your stored settings; settings turns attach only the active tab; superseded story clusters cleaned up.

## [0.5.7] - 2026-11-30
### Added
- **Device Unlock with Touch ID & Windows Hello (`v0.23`):** New Rust `device_auth` module (`device_auth_status` / `device_auth_enroll` / `device_unlock` / `device_auth_remove`). It runs a real OS prompt (`LAContext` on macOS with Apple Watch / password fallback; window-parented Windows Hello `UserConsentVerifier` on Windows) before any secret is stored or released, keeps the secret in Rust-owned storage (login keychain / Credential Manager), and fails closed everywhere. Fingerprint unlock is offered by default on every unlock surface (start card, unlock modal, Settings, profile gates, Settings chat cards) once per lock, with the PIN as fallback. Opt-in per profile via Settings > Profiles; enrollment is removed automatically when the PIN changes or the profile is deleted.
### Fixed
- **Security:** "Touch ID / keychain unlock" never verified the user. It discarded the `canEvaluatePolicy` result and unlocked with a PIN copy, or an Argon2id-bypassing cached vault key, stored in the OS keyring. Both secrets are no longer written, legacy copies are purged on first launch and on every unlock, and `POST /profile/unlock_keychain` fails closed. `sidecar.test_device_unlock` added to `release_gate.py` and `.github/workflows/ci.yml`.

## [0.5.6] - 2026-11-30
### Added
- **News Settings Multi-Intent Orchestration (`v0.22`):** Batch `news_settings_manage_topic(topics=[{name, keywords[]}])` with conservative typo cleanup and a `news_settings_status_card`, an expanded 15-beat `_TOPIC_CATALOG` (no catch-all `general` tag) with word-boundary matching, new `news_settings_manage_followed_story` (follow / list / refresh / confirm-gated unpin via `delete_followed_story`) and `news_settings_compare_perspectives` tools, multi-intent cloud + local harness instructions, `"low"` effort for multi-clause `news_settings` prompts, and a deterministic multi-intent fallback that handles topics, dynamic sources, trust, story follows, and perspectives in one turn when the cloud model is unavailable.
- **Dynamic Source Discovery (`v0.22`):** SSRF-safe `discover_rss_feeds_for_url` (direct feed, `<link rel="alternate">`, `/feed` `/rss` `/rss.xml` probes, `parse_feed_xml` validation, 4s per-probe cap) and `discover_sources_for_topics` (27 live-verified beat seed feeds plus scrubbed web search and parallel autodiscovery under a 5.5s batch cap), `topic_tags_json` / `source_origin` feed columns, homepage/domain autodiscovery in `add_or_toggle_feed`, batch `feeds[]` enabling, and matched-topic badges with 1-click enable, followed stories, and `[Open Perspectives]` on News Settings cards (`src/chat.ts`, `src/main.ts`).
### Fixed
- Hardened `_is_safe_http_url` to block private, loopback, link-local (`169.254.169.254` metadata), CGNAT, reserved, and numeric-encoded IPs, embedded credentials, and `.internal` / `.lan` hosts, with fail-closed public DNS and redirect re-validation for discovery.
- Settings / News Settings turns no longer attach unrelated open browser tabs, cloud fallbacks report the real reason (`HTTP 503 overloaded`, `request timed out`) instead of `(RuntimeError)`, and `_resolve_ready_cloud_model` prefers the live `cloud_models_<pid>` list over the stale cache.
- Satz News indexes (FTS5 + Planck13) before clustering, matches topics on word boundaries plus Planck13 semantic similarity over a 500-article window (`"ai"` no longer matches `"said"`), matches followed stories via `hybrid_search_articles` (relevance >= 0.30), rotates topic discovery queries fairly, and reclusters immediately after topic and trust changes; `sidecar.test_news_orchestration` (18 tests) added to `release_gate.py` and `.github/workflows/ci.yml`.

## [0.5.5] - 2026-11-30
### Added
- **Hybrid Pre-Generation Search for Mail & News (`v0.20`):** Added shared `sidecar/satz_search.py` query analyzer (fuzzy stopwords, strict uppercase 2-char acronym matching, intent flags, RRF hybrid fusion + relevance gate, `int8` cosine helpers), `mail_embeddings` + thread-sibling expansion in `sidecar/satz_mail.py`, `satz_news_fts` + `satz_news_embeddings` with `0.65 * relevance + 0.35 * trust` ranking in `sidecar/satz_news.py`, Mail-aware `refersOpenMailTab` routing for Planck/Hertz in `src/main.ts`, scrubbed pre-gen search telemetry, and the 22-case `dev/agents/evals/mail_news_search_eval_cases.json` eval suite (`sidecar/test_mail_news_search.py`).
- **Profile-Scoped Mail Contacts Engine (`v0.21`):** Added `ContactsManager` in `sidecar/satz_contacts.py` (`contacts`, `contact_emails`, `contact_aliases`, `contacts_fts` in `mail.sqlite`), automated-sender filtering, strict `status='active'` Brain `Entities/People` projection, DSN bounce tracking, duplicate merge & cleanup, `.satzprofile` tombstone sync (`sidecar/satz_profile_bundle.py`), vCard/CSV + opt-in Google People API import (`sidecar/satz_google_auth.py`), recipient chip autocomplete + `[Contacts]` management sub-view in `src/mail.ts`, `/mail/contacts*` routes, and read-only `search_contacts` / ambiguity-safe recipient resolution (`sidecar/test_contacts.py`).
- **Browser Shell, Audio/Fullscreen & Settings App Controls:** Added child WebView element fullscreen (`compute_fullscreen_webview_bounds`, `set_tab_element_fullscreen_impl`), tab/conversation audio state indicators (`AudioStateChangedPayload`, `get_audio_state`), `focus_webview` keyboard accelerator routing, persisted split-pane `--rail-w` / `--agent-w` widths, background updater download state tracking (`src/updater.ts`), `update_message_extras` / `get_tab_conversation_id` (`src-tauri/src/db.rs`), and Settings Chat app update/appearance/telemetry tools (`sidecar/satz_tools/settings_app.py`).
### Fixed
- Made `test_1_mail_style_learned_from_outbox_edit_diffs_and_injected` independent of cached local Gemma weights on clean CI runners, added `_FakeIMAP` stubs in `sidecar/test_unsubscribe_actor.py` and `sidecar/test_contacts.py` to eliminate `.local` mDNS / external socket hangs on `macos-latest`, honored `runtime._news_sync_disabled` (`SATZ_DISABLE_AUTO_NEWS_SYNC=1`) in `SatzNewsEngine._iter_news_evidence` auto-warming (`sidecar/satz_news.py`), and added `sidecar.test_mail_news_search` + `sidecar.test_contacts` to `release_gate.py` and `.github/workflows/ci.yml`.

## [0.5.4] - 2026-11-29
### Added
- **Complexity Scoring, Model-Scoped Learning & Provider Parity (`v0.19`):** Added `SatzSidecarRuntime.score_turn_complexity(...)` (structural, multilingual EN/DE/FR/ES/JA, context/image, and friction cues), URL precedence fix, post-context refinement in `stream_chat`, persisted `satz_meta["gemini_thinking_caps_json"]` with `MINIMAL->LOW->budget->none` floor negotiation, unified background `_generate_with_cloud_provider` negotiation, Anthropic `high`-effort extended thinking + SSE delta filtering + `_anthropic_no_thinking_slugs`, model-scoped 20-signal decayed effort policy (`by_model_query_type` + latency de-escalation), `effort_override`/`min_effort` + `state.lastEffortByConv` Smart Retry Escalation in `onRetryMessage`, and 29-case `dev/agents/evals/effort_routing_eval_cases.json` eval suite.
- **Dev Pipeline Hardening & Domain Skills (`v0.20`):** Added transient edit/hook noise filtering (`is_transient_edit_retry`), dirty-file Python/TypeScript stop-gate checks, Windows `.sh` executable bit index guard (`_ensure_shell_executable_bit`), dirty WIP plan release-tag guard in `scripts/git_sync.py`, idle worker optimization in `scripts/agent_background_worker.py`, 3 domain skills (`satz-llm-routing-eval`, `satz-privacy-telemetry`, `satz-profile-portable-state`), and expanded CI / `release_gate.py` sidecar test coverage (`test_harness_learning`, `test_unsubscribe_actor`, `test_providers`, `test_evals_and_redteam`).
### Fixed
- Eliminated silent Round 0/synthesis over-capping on `medium`/`high` turns (`_round_effort_level` with `presearched`), scaled default `maxOutputTokens`/`max_tokens` per effort tier above `thinkingBudget`, and prevented local model failures from leaking into cloud model effort bumps.
- Fixed feedback modal close (`X`/backdrop DOM removal), 2-step Send Gate visibility/scroll/focus, XOAUTH2 SMTP challenge ack, and live `GET /mail/outbox/<id>` delivery/error polling (`src/feedback.ts`, `sidecar/satz_mail.py`, `src/i18n/catalog.ts`).

## [0.5.3] - 2026-11-29
### Added
- **Support & Bug Feedback (`v0.18`):** Added Feedback / Bug Report modal (`src/feedback.ts`, Send Gate + Undo, `mailto:` / webmail / `.txt` export via `open_external_mailto`), frontend breadcrumb/error ring (`src/telemetry_client.ts`), `GET /telemetry/bug-context`, enhanced secret/PII scrubbing, `sidecar.log` rotation, and watchdog crash capture.
- **5-Tier Effort Routing & Latency Optimization (`v0.18`):** Added `SatzSidecarRuntime.resolve_effort_level(...)` (`minimal`, `low`, `medium`, `high`, `max`), Gemini `thinkingLevel` vs `thinkingBudget` negotiation with per-slug cache and HTTP 400 fallback (`level -> budget -> none`), planning-round capping, OpenAI `reasoning_effort` handling, fixed swapped `call_webview_bridge` calls, intent-scoped `_active_tools_spec` pruning, bare-URL single-turn fast path, lock-free `_check_robots_fast`, `(2.5, 5.0)` fetch timeouts, `180s` search cooldowns, concurrent speculative pre-search, async background preview hydration, phase-level latency telemetry, and adaptive `satz_harness_signals` routing.
- **Native File & Profile Export Saving:** Added OS-native save dialogs (`save_exported_file` in `src-tauri/src/lib.rs`) and `/files/save-export` Downloads fallback for `.satzprofile` backups and UI translation packs.
- **Browser Popups & Redirect Parity:** Added `is_native_popup_request` (`window.opener` preserved for OAuth/checkout popups), prevented redundant WebView re-navigation across redirects, kept WebView2 evergreen UA on Windows, and added bare-domain chat URL routing.
### Fixed
- Restored missing `mail.confirm_send_heading` and `mail.undo_send_btn` keys in `src/i18n/catalog.ts` referenced by `src/feedback.ts`.
- Invoked local `node_modules/.bin/tauri` in `scripts/build_preview.ps1`/`.sh` & `package.json`, restaged `sidecar/` inside `dev/agents/hooks/release_gate.py` before `-I` smoke checks, and synced SSE warmup / Windows SQLite close CI hardening.

## [0.5.2] - 2026-11-28
### Changed
- macOS squircle icon, Settings telemetry inspector with opt-in hosted sync, macOS Keychain -25244 recovery, path parity fixes, and dual-OS Python CI gates

## [0.5.1] - 2026-11-27
### Changed
- Release v0.5.1: first-run onboarding, Planck default launcher, dev hub/brain & hooks, security gates, macOS WebKit fixes, and automated dual-OS CI updater pipeline

## [0.5.0] - 2026-11-26 (v0.5 Parity + v0.6-v0.11 Cumulative Baseline)
### Added
- **Standalone Packaging & Auto-Updater (`v0.10`):** Relocatable Python 3.12 (`python-build-standalone`) + lean CPU PyTorch staging via `scripts/prepare_sidecar_bundle.py`, Tauri resource bundling (`src-tauri/tauri.bundle.conf.json`), `prepare_for_update` sidecar teardown in `src-tauri/src/lib.rs`, Ed25519 updater UI (`src/updater.ts`), and `.github/workflows/release.yml`.
- **Shipped Planck & Local Model Management:** Vendored `sidecar/planck_vendor/` + `<90 MB` sharded weights in `sidecar/models/planck/` (`xreader_planck`, `planck13`, `tokenizer.model`), Hugging Face downloader & local folder/checkpoint linking in `sidecar/satz_local_models.py`, and clean missing-Gemma startup/cloud fallbacks.
- **Dev Pipeline & Dev Brain (`v0.11`):** Unified `dev/` workspace (`docs/`, `versions/`, `analytics/`, `agents/`, `plans/`, `brain/`), cross-harness Antigravity/Claude Code agent rules & hooks, and `scripts/dev_brain.py` graph DB + retrieval evaluation harness.
- **Profile Portability, UI Localization, Settings & News:** Encrypted offline `.satzprofile` export/import/merge, app-wide LLM UI localization (`v0.9`), conversational Settings (`v0.8`), tokenized Design System (`v0.7`), and Satz News (`v0.6`).

### Fixed
- `CrossReader` (`sidecar/planck_vendor/src/planck3/xreader.py`) updated to handle `onednn` / PyTorch `2.15+` CPU quantization engines cleanly without raising `StopIteration`.
