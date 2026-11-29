# Tasks: `v0.18-cloud-latency-effort-routing`

- **Plan:** [v1.md](v1.md)
- **Status:** Ready for Execution (Hydrogen)
- **Target Version:** `v0.5.4`

## Milestone M1 · Automatic Effort-Level Routing & Thinking Config Negotiation
- [x] Add `SatzSidecarRuntime.resolve_effort_level(...)` (`minimal` | `low` | `medium` | `high`) in `sidecar/satz_models.py` and wire `effort_level` + `effort_reason` into `resolve_chat_route()`.
- [x] Update `build_gemini_generation_config()` in `sidecar/satz_web_harness.py` to support `effort_level` and `thinking_mode` (`level` | `budget` | `none`) so non-flash/non-lite models like `gemini-4-hydrogen` never silently drop `thinkingConfig` to unbounded defaults.
- [x] Add per-slug capability cache (`runtime._gemini_thinking_mode`) + HTTP 400 fallback chain (`level` -> `budget` -> `none`, synced with `_gemini_no_thinking_slugs`) in `_run_gemini_with_tools()`.
- [x] Cap intermediate tool-planning rounds at `min(effort_level, "low")` while preserving full `effort_level` on synthesis rounds.
- [x] Wire `effort_level` -> `reasoning_effort` (with 400 strip + slug cache) in `_run_openai_compat_with_tools()`, and accept `effort_level` cleanly in `_run_anthropic_with_tools()`.

## Milestone M2 · WebView Bridge Fix, Intent-Scoped Tool Pruning & Round Budgets
- [x] Fix all 3 swapped-argument `call_webview_bridge(...)` call sites in `sidecar/satz_web_harness.py` (`L2364`, `L2816`, `L2940`).
- [x] Pass `query_type`, `mail_enabled`, and `max_tool_rounds` into `WebSearchSessionHarness` and cloud runners.
- [x] Add single-turn (`single_turn=True`, `effort_level="minimal"`) fast path in `stream_chat()` when a bare-URL tab is already captured (`>= 120` chars) and `[web: off]`.
- [x] Refactor `_active_tools_spec()` for intent-scoped tool exposure (Mail, News, Brain, Providers, Navigator, `read_source`), keeping `settings` / `news_settings` untouched and empty-`user_msg` unit tests backwards-compatible.
- [x] Add concise latency/tool-restraint instructions to `build_cloud_web_system_addendum()`.

## Milestone M3 · Speculative Pre-Search, Bounded Fetch & Non-Blocking Previews
- [x] Run speculative pre-search (`auto_fetch_limit=1`) concurrently with Brain context assembly for cloud `[web: on]` `factual_web` / `comparison_research` turns so Round 0 streams cited answers in 1 LLM call.
- [x] Implement lock-free `_check_robots_fast(..., timeout=1.5)` outside `web_lock` and reduce interactive `_polite_fetch_url` GET timeout to `(2.5s, 5.0s)`.
- [x] Enforce a `4.5s` hard wall-clock budget on `AUTO_FETCH_TOP_N` in `execute_web_search()` with snippet fallback, skip boilerplate paths (`/login`, `/signup`, `/terms`, `/privacy`), and add a `180s` cooldown cache for missing-key/401/403/429 search providers.
- [x] Switch post-stream `merge_previews_into_sources(...)` in `stream_chat()` to `fetch_missing=False` and hydrate missing previews asynchronously on a background worker.

## Milestone M4 · Phase-Level Latency Telemetry & Adaptive Routing Foundation
- [x] Instrument `t_context_ms`, `t_presearch_ms`, `t_tool_exec_ms`, `t_first_token_ms`, `t_post_ms`, `t_total_ms`, `llm_rounds`, `effort_level`, and `thinking_mode_used` across `stream_chat()` and `WebSearchSessionHarness`.
- [x] Emit scrubbed `chat` / `turn_latency` telemetry events via `self.telemetry.record(...)`.
- [x] Add idempotent `ALTER TABLE` columns (`effort_level`, `ttft_ms`, `total_ms`, `tool_rounds`) to `satz_harness_signals`, persist them in `record_harness_signal()`, and compute `avg_ttft_ms` + learned effort promotion in `get_routing_policy()`.
- [x] Expose additive `effort_level` / `ttft_ms` / `llm_rounds` fields in `done_payload["routing_info"]`.

## Verification & Closeout
- [x] Add unit tests in `sidecar/test_web_harness.py` and `sidecar/test_speedups_and_skills.py` covering M1 to M4.
- [x] Run full sidecar unittest suite (`test_web_harness`, `test_speedups_and_skills`, `test_satz_models`, `test_settings_tools`, `test_unsubscribe_actor`, `test_providers`, `test_evals_and_redteam`, `test_telemetry`, `test_harness_learning`).
- [x] Run `python scripts/security_audit.py scan`, `node scripts/i18n_extract.mjs --check`, and `npm run build`.
- [ ] Live Windows smoke verification on `gemini:gemini-4-hydrogen` (`corridordigital.com`, `"corridor digital"`, `[web: on]` search, deep comparison prompt) confirming TTFT targets and zero `call_webview_bridge` errors in `sidecar.log`.
- [x] Record milestone notes in `dev/versions/` and run `python scripts/dev_brain.py reindex && python scripts/dev_brain.py monitor && python scripts/dev_brain.py eval`.
