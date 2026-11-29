---
name: satz-llm-routing-eval
description: >-
  Use this skill when editing LLM routing, effort tiers, cloud thinking-config negotiation,
  WebSearchSessionHarness tool execution, or routing-policy learning and evals in sidecar/.
---

# Satz LLM Routing, Effort Tiers & Harness Eval Skill

Core files: [satz_models.py](../../../../sidecar/satz_models.py) · [satz_web_harness.py](../../../../sidecar/satz_web_harness.py) · Active effort plan: [v0.19-effort-routing-v2](../../../plans/v0.19-effort-routing-v2/v1.md)

## Non-Negotiable Routing Invariants
1. **Model Preservation (`allow_model_fallback=False`):** Interactive chat runs on the user's selected cloud model without silently switching away; reserve automatic model fallbacks for missing-local-Gemma startup or background tasks (`resolve_preload_local_llm_id()`).
2. **Non-LLM & Origin Guardrails:** Never route `"planck3 (web)"`, `"planck (reader)"`, `"hertz (reader)"`, or `"template"` through local LLM / Gemma discovery (`resolve_chat_llm_dir`); pin `settings` and `news_settings` origins strictly to `"minimal"` effort and `ToolRegistry` isolation.
3. **WebView Bridge Argument Signature:** Calls to `call_webview_bridge` always take `(method, path, ...)` (for example `("GET", "/tabs")`, `("POST", "/tab/open_and_capture")`, `("POST", "/tab/affordances")`).
4. **Thinking Config Negotiation:** Synchronize `_gemini_thinking_mode` and `_gemini_no_thinking_slugs`; ensure `maxOutputTokens > thinkingBudget + 512` before posting to Gemini, and prevent background News/Mail/Translation cloud errors from poisoning interactive chat slugs.
5. **Latency & Bounded Network Hygiene:** Keep speculative pre-search concurrent with Brain context assembly, `_check_robots_fast` outside `web_lock`, `AUTO_FETCH_TOP_N` within the `4.5s` wall-clock cap, and post-stream preview hydration async (`fetch_missing=False` on initial stream completion).
6. **Backwards-Compatible Test Isolation:** Preserve empty `user_msg=""` behavior in `_active_tools_spec`, and always disable background RSS threads (`SATZ_DISABLE_AUTO_NEWS_SYNC=1`) and use `SATZ_MEMORY_KEYRING=1` when running harness tests.

## Verification Suite
```powershell
$env:SATZ_MEMORY_KEYRING="1"; $env:SATZ_DISABLE_AUTO_NEWS_SYNC="1"; ..\sgs\.venv\Scripts\python.exe -m unittest sidecar.test_web_harness sidecar.test_speedups_and_skills sidecar.test_harness_learning sidecar.test_satz_models -v
```
