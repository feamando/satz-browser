# Satz v0.18 Notes: Cloud Latency Optimization, Dynamic Effort Routing & Phase-Level Telemetry

Plan: `dev/plans/v0.18-cloud-latency-effort-routing/v1.md` · Checklist: `dev/plans/v0.18-cloud-latency-effort-routing/tasks.md`

## Scope & Preserved Invariants
- Never silently switch away from the user's selected cloud model on interactive chat (`allow_model_fallback=False` in `_run_gemini_with_tools`).
- Preserve `_user_read_act_allowed` and strict `settings` / `news_settings` `ToolRegistry` origin isolation.
- Keep `WebSearchSessionHarness._active_tools_spec` backwards-compatible when `user_msg=""` for unit tests and legacy callers.
- Keep sibling `../sgs` strictly read-only (`satz-browser/sidecar/` only).
- Never log raw prompts, answers, emails, query tokens, or API keys in telemetry.

## Milestone Log

### M1 · Dynamic Effort Tiering & Gemini Thinking Negotiation
- **Files:** `sidecar/satz_models.py`, `sidecar/satz_web_harness.py`
- **Notes:** Added `SatzSidecarRuntime.resolve_effort_level(...)` producing five tiers (`minimal`, `low`, `medium`, `high`, `max`) plus `effort_reason` inside `resolve_chat_route(..., origin="chat")` and settings routing decisions. Updated `build_gemini_generation_config` to select `thinkingLevel` (`"level"` mode) for Gemini 3+/4+ models (including `gemini-4-hydrogen`) or `thinkingBudget` (`"budget"` mode, avoiding zero-budget silent omission on non-flash/lite models unless suppressed). Added per-slug thinking-mode negotiation (`_gemini_thinking_mode` cache + HTTP 400 downgrade chain `level -> budget -> none`), intermediate planning-round capping (`_cap_effort_level(effort_level, "low")`), and `effort_level` forwarding in OpenAI-compat (`reasoning_effort` + 400 strip cache) and Anthropic tool loops.

### M2 · Bridge Fixes, Intent-Scoped Tool Pruning & Single-Turn URL Fast Path
- **Files:** `sidecar/satz_web_harness.py`, `sidecar/satz_models.py`
- **Notes:** Fixed swapped `call_webview_bridge` arguments on `execute_list_open_tabs` (`"GET", "/tabs"`), `execute_open_url_and_capture` (`"POST", "/tab/open_and_capture"`), and `execute_get_page_controls` (`"POST", "/tab/affordances"`). Added `query_type`, `mail_enabled`, and `is_bare_url_summary` to `WebSearchSessionHarness`, intent-scoped `_active_tools_spec` filtering (with `user_msg=""` and `settings`/`news_settings` exclusions), matching concise system-addendum tool documentation, captured bare-URL single-turn fast path (`effort_level="minimal"`, `max_tool_rounds=0`), and per-`query_type` round budgets (`4` settings/coding/comparison, `2` factual/mail/tab_qa, `1` general/nav).

### M3 · Bounded Search Fetch, Lock-Free Robots, Concurrent Pre-Search & Async Preview Hydration
- **Files:** `sidecar/satz_web_harness.py`, `sidecar/satz_models.py`
- **Notes:** Added `_check_robots_fast` outside `web_lock` (`1.5s` timeout), `(2.5, 5.0)` GET timeout in `_polite_fetch_url`, boilerplate path filtering (`_is_boilerplate_fetch_path`), `4.5s` `concurrent.futures.wait` wall-clock cap with non-blocking executor shutdown in `execute_web_search`, and `180s` `_search_provider_cooldown` (invalidated on profile switch, password upsert, or provider upsert). Parallelized speculative pre-search alongside `brain.build_model_context_with_citations` in `stream_chat`, and moved uncached `merge_previews_into_sources(..., fetch_missing=False)` preview network hydration onto `_preview_executor` after `done_payload`.

### M4 · Phase Telemetry & Adaptive Effort Routing
- **Files:** `sidecar/satz_web_harness.py`, `sidecar/satz_models.py`, `src/i18n/catalog.ts`
- **Notes:** Instrumented `t_context_ms`, `t_presearch_ms`, `t_tool_exec_ms`, `t_first_token_ms`, `t_post_ms`, `t_total_ms`, `llm_rounds`, `effort_level`, and `thinking_mode_used`; emitted scrubbed `("chat", "turn_latency")` events via `self.telemetry.record(...)`; added idempotent `ALTER TABLE` columns (`effort_level`, `ttft_ms`, `total_ms`, `tool_rounds`) to `satz_harness_signals` and surfaced `avg_ttft_ms`, `avg_total_ms`, `effort_bump`, and `recommended_effort` in `get_routing_policy()`, plus additive `routing_info` fields (`effort_level`, `ttft_ms`, `llm_rounds`, `t_presearch_ms`). Restored missing `mail.confirm_send_heading` and `mail.undo_send_btn` keys in `src/i18n/catalog.ts`.

## Automated Verification Summary
- Targeted unit tests added in `sidecar/test_web_harness.py` (`test_effort_routing_and_gemini_thinking_negotiation`, `test_bridge_arg_order_intent_pruning_and_bounded_search_fetch`) and `sidecar/test_speedups_and_skills.py` (`test_v018_bare_url_fast_path_concurrent_presearch_async_previews_and_telemetry`).
- Full sidecar unittest run across `test_web_harness`, `test_speedups_and_skills`, `test_satz_models`, `test_settings_tools`, `test_unsubscribe_actor`, `test_providers`, `test_evals_and_redteam`, `test_telemetry`, and `test_harness_learning`: `82` tests passed in `139.387s`.
- Security audit (`scripts/security_audit.py scan`), i18n check (`node scripts/i18n_extract.mjs --check`), and frontend production build (`npm run build`) passed with `0` findings and `0` errors.
- Live Windows interactive GUI benchmark with a live Gemini API key remains pending manual smoke verification.
