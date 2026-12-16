# Satz v0.34 Notes: Unified Settings Workspace, News Settings Tab & MCP Capability Controls

- **Plan:** [dev/plans/v0.34-settings-news-unification/v1.md](../plans/v0.34-settings-news-unification/v1.md)
- **Tasks:** [dev/plans/v0.34-settings-news-unification/tasks.md](../plans/v0.34-settings-news-unification/tasks.md)

---

## Summary of Changes

### 1. Three-Tab Unified Settings UI & Navigation (`src/`)
- **`src/tabs.ts`:** Rendered three workspace tabs inside `origin === "settings"`: **Chat** (`chat`), **Manual Browser Settings** (`settings-manual`), and **Manual News Settings** (`news-settings-manual`), while routing the News header/tab shortcut (`[data-open-news-settings="news-settings-manual"]`) directly into unified Settings. Kept legacy `news_settings` fallback markup untouched for existing DB compatibility.
- **`src/main.ts`:**
  - Updated `openNewsSettingsConversation` to delegate into `openSettingsConversation` (`conv-settings`), supporting direct tab activation (`chat`, `settings-manual`, `news-settings-manual`) and optional News onboarding seeding (`seedNewsOnboard`) when launched from an empty News workspace.
  - Updated `isSettingsSurfaceVisible`, `onSelectTab`, `selectConversation`, and `handleSendChatMessage` completion handling so News state refreshes whenever `news_settings_*` tools or `news_*` cards execute inside unified Settings (`conv-settings`).
  - Wired `onNewsSettingsSyncFeeds` (`sidecarRefreshNews`) for one-click feed refreshes from chat cards.
- **`src/news.ts` & `src/knowledge.ts`:** Aligned manual section headers (`Manual Browser Settings` and `Manual News Settings`) and routed News Settings actions (`Perspectives` manage button, News header Settings button) cleanly into the unified Settings tabs.
- **`src/i18n/catalog.ts`:** Renamed `top.settings_manual` and `settings.manual_accordion_title` to **Manual Browser Settings**, `top.news_settings_manual` and `news.manual_title` to **Manual News Settings**, updated unified Settings placeholder `chat.ph_settings` and onboarding subtitle `news.empty_onboard_banner_sub`, and added interactive card translation keys with zero em/en dashes.
- **`src/chat.ts`:**
  - Expanded `isSettingsOrigin` empty-state suggestions across both Browser Settings and News Settings (`Suggest topics to follow`, `Suggest trusted news sources`, `Show current topics & sources`, `Open Manual News Settings`, plus account/profile/API key shortcuts).
  - Upgraded `news_settings_status_card` with interactive **Sync feeds** (`[data-ns-sync-feeds]`), **Open Manual News Settings**, last-sync and auto-translate badges, per-feed pause buttons (`[data-ns-toggle-feed]`), and personal trust override reset buttons (`[data-ns-reset-trust]`).
  - Fixed the subscribe button style class on `news_source_suggestions_card` (`primary` -> `btn--primary`).

### 2. Settings Model Harness, MCP Capability Directory & Fallback (`sidecar/`)
- **`sidecar/satz_tools/registry.py` & `sidecar/satz_tools/__init__.py`:** Exported `SETTINGS_UNIFIED_DOMAINS = ("settings", "news_settings")` and added `ToolRegistry.describe_catalog(..., mcp_safe_only=...)` for read-safe tool inspection.
- **`sidecar/satz_tools/settings_status.py`:**
  - Added `"news"` to `settings_get_summary` (covering tracked topics, enabled/available feeds, personal trust overrides, followed stories, sync timestamps, `auto_translate_news`, and `news_reader`/`news_analyzer`/`news_planner` models) and emitted `news_settings_status_card` when `section="news"`.
  - Added read-only `settings_list_capabilities` (`domain="settings"`, `mcp_safe=True`) returning exposed Settings + News Settings tools, `mcp_safe` flags, manual tabs, summary sections, and card kinds without exposing secrets.
- **`sidecar/satz_tools/news_settings.py`:**
  - Extended `news_settings_capture_interest_sources` with `action="sync_feeds"` to run immediate RSS feed refreshes via `runtime.news.refresh_news_feeds`.
  - Enriched `build_news_settings_status_card` with `last_sync_at`, `sync_interval_seconds`, `auto_translate_news`, `primary_language`, `news_models`, and summary counts.
- **`sidecar/satz_tools/fallback.py`:**
  - Unified `maybe_fallback_settings_cards` around shared `_dispatch_news_settings_rules` and `_fb_dispatch` (recording fallback dispatches into `session.tool_trace` for downstream UI/state refresh), adding `sync_feeds` and `settings_list_capabilities` matching plus News counts/commands inside the Settings catch-all summary, while protecting News topic prompts mentioning AI labs/models from being misrouted to `settings_get_model_roles`.
- **`sidecar/satz_web_harness.py` & `sidecar/satz_models.py`:**
  - Updated `_news_state_block_for`, `_active_tools_spec`, and `_dispatch_tool_call_inner` so `origin == "settings"` includes both `settings` and `news_settings` tools and live `CURRENT NEWS SETTINGS` context, while keeping non-settings origins (`chat`, `mail`, `news`, `notes`, `shopping`, `locate`) strictly blocked.
  - Upgraded `build_local_tool_system_addendum` and `build_cloud_web_system_addendum` for unified `settings` using shared News rules (`_NEWS_SETTINGS_LOCAL_RULES`, `_NEWS_SETTINGS_CLOUD_RULES`), trust cap rules, MCP directory usage, feed sync, and confirm gates.
  - Enabled `ns_multi_intent` `"low"` effort routing for unified `origin == "settings"` in `stream_chat` and `resolve_effort_level`, and extended News card subtitle formatting inside fallback confirmations.

### 3. Tests & Probes Updated
- **`sidecar/test_settings_tools.py`:** Added `test_v034_unified_settings_and_news_mcp_capabilities`.
- **`sidecar/test_news_orchestration.py`:** Updated `test_n3_harness_addendum_and_multi_intent_effort` for unified `settings` multi-intent `"low"` effort and added `test_v034_unified_settings_origin_runs_news_tools_and_multi_intent`.
- **`scripts/design_probe.mjs`:** Updated News Settings trigger selector and added explicit verification for `Manual Browser Settings` and `Manual News Settings` tabs inside unified Settings across Desktop (`1200x800`) and Phone (`390x844`) Light/Dark themes.

---

## Verification Results

- `dev/agents/hooks/release_gate.py`: **ALL GATES PASSED**
  - `npm run build` (`tsc && vite build`): exit 0
  - `node scripts/i18n_extract.mjs --check`: `Catalog keys: 2029, call sites: 2675, unused: 114, errors: 0`
  - `.venv/bin/python scripts/design_lint.py`: `PASS: 0 new violations (0 matched in baseline of 0)`
  - `.venv/bin/python scripts/validate_components_registry.py`: `PASS: 49 components, 879/879 CSS classes registered, 0 deprecated usages in src/`
  - `.venv/bin/python scripts/build_components_gallery.py --write`: `icons=53 v2_components=32 v2_states=96`
  - `cargo test --manifest-path src-tauri/Cargo.toml`: `37 passed; 0 failed`
  - Python test suite inside release gate (`unittest`): `Ran 278 tests in 127.548s` -> `OK`
  - Staged isolated Python runtime smoke test (without `../sgs`): passed
  - `node scripts/shop_capture_check.mjs`, `node scripts/chat_artifacts_check.mjs`, `node scripts/chat_results_check.mjs`: all `PASS`
- `node scripts/design_probe.mjs --check-all-screens --check-v2-tokens --check-reduced-motion`: exit 0 (`"ok": true` across all 23 screens including `06_news_settings` and `09_settings`).

