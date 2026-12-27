# Execution prompt: Browser Search Capture v0.44 (for Antigravity / Gemini / Claude Code), autonomous

Implement `dev/plans/v0.44-browser-search-capture/v1.md` M1 to M6 in one run, under the binding guardrails in `dev/docs/DECISION_v0.44_browser_search_capture.md`. Do not ask questions and do not wait for approval. Where the plan leaves a choice open, take the default below, record it, and continue.

Keep `dev/versions/NOTES_v0.44.md` current: decisions, exit-check output per milestone, findings, items not verified, deviations, changed files. Update `tasks.md` as each item lands; mark an item done only after its check ran and you saw the output.

## Read first
1. `dev/plans/v0.44-browser-search-capture/v1.md` and the decision record, all of both. Where the plan and the code disagree, the code is right: record the difference in NOTES and follow the code.
2. `dev/agents/INSTRUCTIONS.md`, `dev/agents/core_dev_flows.md`, and the skills `satz-llm-routing-eval`, `satz-tools-safety-boundary`, `satz-privacy-telemetry`, `satz-cross-platform-shell`, `satz-ui-design-i18n`.
3. `dev/docs/DECISION_v0.27_browser_render_capture.md` (guardrail model), `dev/plans/v0.41-browsing-history-autosuggest/v1.md` §2.5, `dev/docs/ONBOARDING.md` (`ob.privacy`).
4. Code: `sidecar/satz_web_harness.py` (`execute_web_search`, `_run_search_api_driver`, fences, cooldowns), `sidecar/satz_providers.py` (`get_ordered_search_backends`, `validate_safe_url`), `sidecar/satz_history.py` (`SEARCH_ENGINES`, settings), `src-tauri/src/webview_manager.rs` (bridge routes, `navigate_and_run_shop_capture_impl`, `eval_webview_script_string`), `src/state.ts` (`getSearchEngineId`), `src/history_view.ts` (Settings > History), `src/chat.ts` (`search_rewrites` chip pattern).

## The working tree may not be clean
- Never revert, stash, reset, checkout or reformat existing changes. Keep unrelated uncommitted edits in files you touch.
- Do not change version numbers. Do not edit existing `CHANGELOG.md` entries or `README.md`. Do not touch `security-private/`.
- Never write absolute paths containing the OS username into any file.
- No new dependencies. Do not edit `sidecar/planck_vendor/`.
- Tests are synthetic only: never contact a real search engine.

## Decisions (already taken, do not ask)
D1 order browser, API, `ddgs`; D2 engines from `search.engine`, DuckDuckGo via `html.duckduckgo.com/html/`; D3 ephemeral session for every engine, Kagi opt-in `agent_kagi_session` (default off, never in ephemeral or guest turns); D4 lxml plus CSS-subset translator; D5 in-memory cache 30 min, backoff 10 min. Guardrails G1 to G8 as written in the decision record.

## Milestones
- **M1 · Sidecar driver:** v1.md §2.1 to §2.3. Exit: harness returns `search_backend = browser:<engine>` with a fake bridge hook; fallthrough keeps the old chain.
- **M2 · Rust bridge:** v1.md §2.4. Exit: `cargo test` green; the capture webview is not a DB tab.
- **M3 · Frontend:** v1.md §2.5. Exit: `npm run build`, `tsc --noEmit`, `i18n_extract --check`, `design_lint`, `validate_components_registry`, `chat_results_check`, `design_probe --check-history-suggest --check-chat`.
- **M4 · Tests and fixtures:** `sidecar/test_search_capture.py`, `scripts/fixtures/search_capture_v1/`. Exit: the regression command in v1.md §3 green.
- **M5 · Onboarding impact (v1.md §4 "Onboarding impact"):**
  - `ob.privacy`: add a stated row `search.agent_browser_capture` (entry in `DEFAULT_ON_DATA_SETTINGS`, label key `settings.history.agent_search_label`) whose detail reuses the Settings line `settings.history.agent_search_line` with the current engine label, next to the history rows. No new step, `ONBOARDING_SCHEMA_VERSION` unchanged. Exit also: `node scripts/onboarding_privacy_check.mjs`.
  - Update `dev/docs/ONBOARDING.md` exactly as v1.md §4 "Surface map update" says.
  - Exit: `python3 dev/agents/hooks/plan_onboarding_check.py --all` and `python3 scripts/onboarding_surface_check.py --strict` pass.
- **M6 · Docs and notes:** NOTES final report, `security_audit.py scan`, Dev Brain reindex and monitor. Do not tag, publish, commit or push.

## Hard stops
- A guardrail in the decision record cannot be met: leave capture off for that engine (fall through to API and `ddgs`) and record the gap.
- A required change is outside the working tree (commit, push, CI).

## Verification commands (macOS paths; `.venv\Scripts\python.exe` on Windows)
- **Sidecar:** `SATZ_MEMORY_KEYRING=1 SATZ_DISABLE_AUTO_NEWS_SYNC=1 .venv/bin/python -m unittest sidecar.test_web_harness sidecar.test_evals_and_redteam sidecar.test_settings_tools sidecar.test_history sidecar.test_telemetry sidecar.test_search_capture -v`
- **Rust:** `cargo test --manifest-path src-tauri/Cargo.toml`
- **Frontend:** `npm run build`, `node_modules/.bin/tsc --noEmit`, `node scripts/i18n_extract.mjs --check`, `python3 scripts/design_lint.py`, `python3 scripts/validate_components_registry.py`, `node scripts/chat_results_check.mjs`, `node scripts/design_probe.mjs --check-history-suggest --check-chat`
- **Gates:** `python3 dev/agents/hooks/plan_onboarding_check.py --all`, `python3 scripts/onboarding_surface_check.py --strict`, `python3 scripts/security_audit.py scan`
- **Dev Brain:** `.venv/bin/python scripts/dev_brain.py reindex && .venv/bin/python scripts/dev_brain.py monitor`

## Final report
In NOTES and the final message: status per milestone; how the chain works; guardrail implementation per G1 to G8; test output (failures verbatim); not verified (expected: real engines, Windows runtime, the injected extractor in a real WebView); deviations; changed files.
