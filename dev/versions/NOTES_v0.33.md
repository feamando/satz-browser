# Satz v0.33 Notes: Sidebar Ordering, Row Menu Actions & RHS Open-Tab Control

- **Plan:** [dev/plans/v0.33-sidebar-and-tab-control/v1.md](../plans/v0.33-sidebar-and-tab-control/v1.md)
- **Tasks:** [dev/plans/v0.33-sidebar-and-tab-control/tasks.md](../plans/v0.33-sidebar-and-tab-control/tasks.md)
- **Release Manifests:** `0.7.3` (merged with `v0.32` Notes System v2 into `main` and tagged `v0.7.3`; see [NOTES_v0.32.md](NOTES_v0.32.md))

---

## Summary of Fixes

### 1. LHS Sidebar Section Order, Collapsible Scrollable Accordions & Clean Scrollbar
- **`src/rail.ts`:** Removed the `.seg.seg-sm` (`[data-rail-conv-filter]`) `[All | Alerts | Pinned]` switcher from inside `Your conversations`. Restored the pre-v0.7 sidebar section order beneath `Work` (`systemPinned`) as four independent collapsible `.sec-block.disc` accordions scrollable inside `#region-rail .rail-scroll`:
  1. **Pinned** (`data-acc="pinned"`, `userPinned`)
  2. **Saved** (`data-acc="sources"`, `state.bookmarks` + `+ Bookmark current`)
  3. **Conversations** (`data-acc="conversations"`, `recent`)
  4. **Archived** (`data-acc="archived"`, `archived`)
- **`src/i18n/catalog.ts`:** Updated `rail.your_conversations_title` to `"Collapse or expand your conversations"`.
- **`src/design-system/components.css`:** Styled `#region-rail .rail-scroll` with token-based thin scrollbars (`scrollbar-width: thin`, `scrollbar-color: var(--line) transparent`, `scrollbar-gutter: stable`, and `::-webkit-scrollbar` rules using `var(--line)`, `var(--faint)`, `var(--r-pill)`).

### 2. Working Three-Dot Conversation Row Menu (`Pin tab`, `Bookmark`, `Archive`, `Rename`, `Delete`)
- **`src/i18n/catalog.ts`:** Added `common.pin_tab`, `common.unpin_tab`, `common.bookmark`, and `rail.bookmark_tab_unavailable`.
- **`src/rail.ts`:**
  - Added `Bookmark` (`[data-action-bookmark]`), `Pin tab` / `Unpin tab` (`[data-action-pin]`), `Archive` / `Restore` (`[data-action-archive]`), `Rename` (`[data-action-rename]`), and `Delete` (`[data-action-delete]`) with semantic menu icons and `role="menu"` / `role="menuitem"`.
  - Applied `.is-hover` to `.conv-row` while `menuOpen` is true so row action controls remain visible instead of fading out on pointer move into `.row-menu-pop`.
  - Stopped `pointerdown` and `click` event propagation on `.row-acts` and `.row-menu-pop` controls, ignored `.row-acts` in `.conv-row` navigation clicks, and called `scrollIntoView({ block: "nearest" })` when opening `.row-menu-pop`.
  - Wired `onBookmarkConversation` on `RailActions`.
- **`src/main.ts`:** Added shared helpers `bookmarkUrlIntoSaved`, `showBookmarkNotice`, and `handleBookmarkConversation` (resolving an open HTTP(S) tab or saved source URL even for non-active sidebar rows), expanding `Saved` (`state.railAccordion.sources = true`) and surfacing `rail.bookmark_tab_unavailable` if no HTTP(S) URL exists. Added `scheduleWebviewLayoutSync()` on archive/delete.
- **`src/design-system/components.css`:** Overrode `.menu`'s `min-width: 180px` inside `#region-rail .row-menu-pop` (`width: calc(100% - 8px); min-width: 0; margin: 2px 0 6px 8px;`) so menu items do not horizontally clip against narrow rails.

### 3. RHS Assistant Taking Control of the Active Open Browser Tab & YouTube Card Fix
- **`src-tauri/src/webview_manager.rs`:**
  - Extended `COLLECT_AFFORDANCES_BODY` and `build_tab_action_js` to handle `[contenteditable="true"]` / `[role="searchbox"]` fields and `submit` / `press_enter` / `fill_submit` actions (dispatching Enter `KeyboardEvent`s and `form.requestSubmit()` / submit button fallbacks).
  - Added `POST /tab/action` (validating conversation/tab ownership via `validate_bridge_tab_access`, calling `run_tab_action_impl`, refreshing affordances via `refresh_tab_affordances_snapshot`, updating DB title/URL, and emitting `tab-list-updated`).
  - Added `POST /tab/control` (validating `back | forward | reload` via `is_valid_tab_control_action`, calling `control_tab_webview_impl`, capturing refreshed excerpt/affordances, and emitting `tab-list-updated`).
  - Updated `POST /tab/open_and_capture` to refresh `elements` affordances and sync DB title/URL before returning JSON.
- **`sidecar/satz_web_harness.py` & `sidecar/satz_models.py`:**
  - Passed `in_tab_panel` through `/chat`, `stream_chat`, `_stream_chat_impl`, and `WebSearchSessionHarness`.
  - Added `navigate_active_tab` and `control_open_tab` to `TAB_NAV_TOOLS_SPEC`, preserving the Read/Act injection boundary (`active_tab_control` check) and blocking sensitive/financial/account controls (`_SENSITIVE_TAB_ACTION_RE`, directing them to confirmation-gated `propose_tab_action`).
  - Fixed live bridge calls: attached `conversation_id` to real HTTP `GET /tabs` + `POST /tab/open_and_capture` calls (while keeping `webview_bridge_hook` test compatibility), and accepted `elements` alongside `controls` from `/tab/affordances`.
  - Suppressed automatic DuckDuckGo presearch hijacking (`should_spec_presearch` / `is_site_discovery_query`) and raised `eff_max_rounds` to `4` when `in_tab_panel` has an active HTTP(S) tab without explicit web-search overrides.
  - Added `client_tab_commands` fallback queueing when `SATZ_WEBVIEW_BRIDGE_URL` is absent.
- **`src/api.ts` & `src/main.ts`:** Sent `in_tab_panel` on `/chat`, handled `client_tab_commands` in `handleSendChatMessage`, and updated `refreshTabsAndActivateAdded` to refresh `renderTopBarRegion()`, `renderRailRegion()`, `renderTabStripRegion()`, `renderViewportRegion()`, and `scheduleWebviewLayoutSync()` even on in-place tab navigation.
- **`src/chat.ts`, `src/design-system/components.css`, `docs/design/COMPONENTS.yaml`:** Replaced `youtube-nocookie.com/embed/...` iframes (which triggered YouTube Error 153 inside desktop WebViews) with clickable `.chat-video-thumb` preview cards (`data-open-tab-url`) plus `Open tab` buttons, and registered `.chat-video-thumb` and `.chat-video-play` in `docs/design/COMPONENTS.yaml`.

### 4. Automated Test Coverage Added
- **`src-tauri/src/webview_manager.rs`:** `test_tab_action_js_supports_submit_and_contenteditable_and_control_validation`
- **`sidecar/test_web_harness.py`:** `test_rhs_open_tab_control_and_guardrails`
- **`scripts/design_probe.mjs`:** Added `sidebarV33Check` (section order, accordion collapse/expand, switcher removal, `.row-menu-pop` bounds, `Pin tab` / `Bookmark` / `Archive` DOM actions) and YouTube `.chat-video-thumb` / zero-embed-iframe checks in `chatCheck`.

## Scope & Notes
- Headless verification covers Rust bridge/action-JS unit tests, Python mock-bridge/guardrail harness tests, full release gate checks, and Chrome CDP DOM/CSS layout & event tests on `dist/`. Interactive live native macOS `WKWebView` window clicking against third-party sites (such as `youtube.com`) was not executed in a live desktop window during this headless session and should be smoke-checked locally when launching the native app.
