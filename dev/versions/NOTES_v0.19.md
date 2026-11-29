# Satz v0.19 Notes: Adaptive Effort Routing v2 & Provider Parity

Plan: `dev/plans/v0.19-effort-routing-v2/v1.md` · Checklist: `dev/plans/v0.19-effort-routing-v2/tasks.md`

## Scope & Preserved Invariants
- Never silently switch away from the user's selected cloud model on interactive chat (`allow_model_fallback=False` in `_run_gemini_with_tools`).
- Preserve all `v0.18` latency fast paths (bare-URL captured single-turn `"minimal"` path with `0` tool calls, speculative pre-search, lock-free `robots.txt`, `4.5s` bounded auto-fetch, and non-blocking post-stream preview hydration).
- Keep `runtime._gemini_thinking_mode` and `runtime._gemini_no_thinking_slugs` synchronized with persisted `satz_meta["gemini_thinking_caps_json"]`.
- Keep sibling `../sgs` strictly read-only, preserve `settings` / `news_settings` `ToolRegistry` isolation, and never log raw prompts, answers, or secrets to telemetry.
- Keep frontend updates minimal (`RoutingDecisionInfo`, `effort_override`/`min_effort` plumbing, `state.lastEffortByConv`, and Smart Retry Escalation in `onRetryMessage`) with zero UI copy/CSS changes.

## Milestone Log

### E1 · Core M1 Bug Fixes, Output Scaling & Persisted Thinking Capabilities
- **Files:** `sidecar/satz_web_harness.py`, `sidecar/satz_models.py`
- **Notes:** Replaced unconditional intermediate-round capping with `_round_effort_level(...)`, only capping Round 0 to `"low"` when `allow_web_tools and not presearched and effort_level != "high"` (`WebSearchSessionHarness.presearched` set when speculative pre-search hydrates web results). Added `_default_max_tokens_for_effort` (`minimal: 1200`, `low: 1800`, `medium: 3072`, `high: 6144`) across Gemini, Anthropic, and OpenAI-compat runners when callers omit positive `max_tokens`, and ensured `maxOutputTokens > thinkingBudget + 512` in `build_gemini_generation_config`. Implemented persisted per-slug Gemini capabilities in `satz_meta["gemini_thinking_caps_json"]` (7-day TTL, reloaded on boot and profile switch, synced with `_gemini_thinking_mode` and `_gemini_no_thinking_slugs`) with shared `next_gemini_thinking_cap` negotiation (`MINIMAL -> LOW -> budget -> none`). Unified `_generate_with_cloud_provider` to accept `effort_level` (defaulting background tasks to `"minimal"`) and share the same negotiation chain instead of immediately blacklisting slugs.

### E2 · Language-Agnostic Complexity Scorer & Conversational Friction
- **Files:** `sidecar/satz_models.py`
- **Notes:** Added `SatzSidecarRuntime.score_turn_complexity(...)` combining `query_type` priors, structural boosts (`code_or_trace`, `multi_question`, `structured_multistep`, `long_prompt`, `heavy_context`/`medium_context`, `single_image`/`multi_image`), multilingual EN/DE/FR/ES/JA analytical/deep cues, and `user_correction` friction cues. Fixed the `url_or_navigation` precedence bug via `_is_bare_url_nav_prompt` across `resolve_effort_level` and `stream_chat` so short bare URLs remain `"minimal"` while URL + analytical/debug prompts score cleanly. Updated `resolve_effort_level` to emit `effort_factors`, `effort_override`, and `min_effort`, and added post-context refinement inside `stream_chat` once `len(context_str)` and `len(active_images)` are known.

### E3 · Model-Scoped, Decayed Adaptive Effort Learning
- **Files:** `sidecar/satz_models.py`
- **Notes:** Added `"manual_effort_override"` to `record_harness_signal()`. Scoped adaptive effort learning per `(model_id, query_type)` in `by_model_query_type` over the newest 20 signals using weighted decayed scoring (`retry: +2.0`, `manual_effort_override: +2.0`, `citation_flagged_click: +1.5`, automated `citations_flagged: +0.35` with `neg_events` gated at `>= 3`, `success: -0.50`) and latency-aware de-escalation (`avg_ttft_ms > 8000` with 5 consecutive clean successes, floored at `"low"` for `coding_technical`/`comparison_research`). Wired `by_model_query_type` lookup into `resolve_chat_route()` so local model failures never contaminate cloud model routing.

### E4 · Anthropic High-Effort Thinking & Smart Retry Escalation
- **Files:** `sidecar/satz_web_harness.py`, `sidecar/satz_models.py`, `src/types.ts`, `src/state.ts`, `src/api.ts`, `src/main.ts`
- **Notes:** Enabled bounded Anthropic extended thinking (`{"type": "enabled", "budget_tokens": 2048}`, `temperature: 1.0`, `max_tokens >= 6144`) strictly on `effort_level == "high"` for Claude 3.7/4+ slugs while keeping thinking off on `minimal`/`low`/`medium`, suppressed internal `thinking_delta`/`signature_delta` chunks in `_stream_anthropic_sse` while preserving `signature` blocks on `tool_use` turns, and cached HTTP 400 fallback in `_anthropic_no_thinking_slugs`. Plumbed `effort_override` and `min_effort` through `POST /chat`, `stream_chat`, `sidecarStreamChat`, and `handleSendChatMessage`, extended `RoutingDecisionInfo` and `HarnessSignalPayload`, tracked `state.lastEffortByConv`, and wired `nextEffortTier(prevEffort)` + `effort_level: prevEffort` retry telemetry in `onRetryMessage`.

### E5 · Effort-Routing Eval Suite & Verification Closeout
- **Files:** `dev/agents/evals/effort_routing_eval_cases.json`, `sidecar/test_web_harness.py`, `sidecar/test_harness_learning.py`, `sidecar/test_speedups_and_skills.py`
- **Verification Summary:**
  - Created 29-case deterministic eval suite (`dev/agents/evals/effort_routing_eval_cases.json`) and added E1-E4 unit/regression tests.
  - 9-module sidecar unittest suite (`test_web_harness`, `test_harness_learning`, `test_speedups_and_skills`, `test_satz_models`, `test_settings_tools`, `test_unsubscribe_actor`, `test_providers`, `test_evals_and_redteam`, `test_telemetry`): `85` tests passed in `154.330s`.
  - Rust workspace tests (`cargo test --manifest-path src-tauri/Cargo.toml`): `20` passed, `0` failed.
  - Frontend i18n check (`node scripts/i18n_extract.mjs --check`), production build (`npm run build`), security audit (`scripts/security_audit.py scan`), and Dev Brain (`reindex`, `monitor`, `eval`) verified clean after all edits.
