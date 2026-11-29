# Tasks: `v0.19-effort-routing-v2`

- **Plan:** [v1.md](v1.md)
- **Status:** Complete
- **Target Version:** `v0.5.4`

## Milestone E1 · Core M1 Bug Fixes, Output Scaling & Persisted Thinking Capabilities
- [x] Fix silent `medium`/`high` over-capping in `_run_gemini_with_tools` and `_run_openai_compat_with_tools` (only cap Round 0 to `"low"` when `allow_web_tools and not presearched and effort_level != "high"`; unlock full `effort_level` on synthesis rounds and pre-hydrated turns).
- [x] Add `_default_max_tokens_for_effort` (`minimal: 1200`, `low: 1800`, `medium: 3072`, `high: 6144`) and ensure `maxOutputTokens > thinkingBudget + 512` in `build_gemini_generation_config`.
- [x] Implement per-slug capability persistence in `satz_meta["gemini_thinking_caps_json"]` (7-day TTL, synced with `_gemini_thinking_mode` and `_gemini_no_thinking_slugs`) plus `MINIMAL -> LOW` floor negotiation before `level -> budget -> none` downgrade.
- [x] Unify `_generate_with_cloud_provider` to accept `effort_level` (defaulting background tasks to `"minimal"`), use the shared `MINIMAL->LOW -> budget -> none` negotiator, and stop poisoning `_gemini_no_thinking_slugs` on a single 400.

## Milestone E2 · Language-Agnostic Complexity Scorer & Conversational Friction
- [x] Add `SatzSidecarRuntime.score_turn_complexity(...)` combining `query_type` priors, structural signals (code/trace, multi-question, multi-step, prompt length, `context_chars`, `image_count`), multilingual EN/DE/FR/ES/JA analytical/deep cues, and conversational correction friction cues.
- [x] Fix `url_or_navigation` precedence bug so only bare/short URL prompts clamp to `"minimal"` while URL + analytical questions score normally.
- [x] Refactor `resolve_effort_level(...)` to map continuous complexity score -> `minimal | low | medium | high` with `effort_factors`, `effort_override`, and `min_effort` support.
- [x] Add post-context refinement in `stream_chat` once `len(context_str)` and `len(active_images)` are known (preserving `is_bare_url_fast` pinned at `"minimal"`).

## Milestone E3 · Model-Scoped, Decayed Adaptive Effort Learning
- [x] Add `"manual_effort_override"` to `record_harness_signal()` allowed outcome signals.
- [x] Scope adaptive effort learning by `(model_id, query_type)` over the most recent 20 signals in `get_routing_policy()` (keeping `by_query_type` backwards compatible).
- [x] Replace the 90-day ratchet with weighted decayed scoring (`retry: +2.0`, `manual_effort_override: +2.0`, `citation_flagged_click: +1.5`, automated `citations_flagged: +0.35`, `success: -0.50`) plus latency-aware de-escalation when `avg_ttft_ms > 8000` and the last 5 turns are clean successes.
- [x] Wire `by_model_query_type` lookup into `resolve_chat_route()` with fallback to `by_query_type`.

## Milestone E4 · Anthropic High-Effort Thinking & Smart Retry Escalation
- [x] Enable bounded Anthropic extended thinking (`thinking: {"type": "enabled", "budget_tokens": 2048}`, `temperature: 1.0`, `max_tokens >= 6144`) exclusively on `effort_level == "high"` for Claude 3.7/4+ slugs, filter `thinking` deltas cleanly in `_stream_anthropic_sse`, and cache 400 fallback in `_anthropic_no_thinking_slugs`.
- [x] Plumb optional `effort_override` and `min_effort` through `POST /chat`, `stream_chat`, `sidecarStreamChat` (`src/api.ts`), and `handleSendChatMessage` (`src/main.ts`).
- [x] Update `RoutingDecisionInfo` (`src/types.ts`) and `state.lastEffortByConv` (`src/state.ts`), and wire Smart Retry Escalation (`nextEffortTier(prevEffort)`) + `effort_level: prevEffort` telemetry in `onRetryMessage` (`src/main.ts`).

## Milestone E5 · Effort-Routing Eval Suite & Verification Closeout
- [x] Create `dev/agents/evals/effort_routing_eval_cases.json` (24+ deterministic multilingual/structural/URL/friction/override cases).
- [x] Add unit & eval tests across `sidecar/test_web_harness.py`, `sidecar/test_harness_learning.py`, and `sidecar/test_speedups_and_skills.py` asserting `>= 92%` eval accuracy and full E1–E4 coverage.
- [x] Run full sidecar unittest suite, `python scripts/security_audit.py scan`, `node scripts/i18n_extract.mjs --check`, `npm run build`, and `cargo test --manifest-path src-tauri/Cargo.toml`.
- [x] Record milestone notes in `dev/versions/NOTES_v0.19.md` and run `python scripts/dev_brain.py reindex && python scripts/dev_brain.py monitor && python scripts/dev_brain.py eval`.
