# v0.44 Browser Search Capture · Notes

- **Plan:** [v1.md](../plans/v0.44-browser-search-capture/v1.md) · **Decision:** [DECISION_v0.44_browser_search_capture.md](../docs/DECISION_v0.44_browser_search_capture.md) · **Tasks:** [tasks.md](../plans/v0.44-browser-search-capture/tasks.md)
- **Status:** implementation pass (2026-12-27). Release, tag and manual checks pending.

## Audit (before the change)
- Agent search: `execute_web_search` in `sidecar/satz_web_harness.py` ran vertical providers, then `get_ordered_search_backends()` (Brave, Kagi, Serper `search_api` rows, ending with built-in `ddgs`). Without an API key every search was `ddgs`.
- The v0.41 `search.engine` setting (`sidecar/satz_history.py`) was used only by the address bar and suggestions.
- The webview bridge could render pages only as DB tabs (`/tab/open_and_capture`, `/tab/shop_capture`), which show in the tab strip, with a fixed wait.
- `search_backend` reached the model only; the chat showed nothing.

## What shipped
- **Sidecar `sidecar/satz_search_capture.py` (new):** `ENGINE_RULES` per engine (label, results URL, result/title/link/snippet/skip/ready selectors, challenge/consent/login selectors with URL and text markers, redirect unwrap rules, own hosts) and `GENERIC_RULE` (h2/h3 headline anchors). A CSS-subset to XPath translator lets lxml apply the same selector data as the injected script. `extract_results_from_html`, `unwrap_redirect` (Google `/url` wrapper with `q`, DuckDuckGo `/l/` wrapper with `uddg`, Bing `/ck/a` wrapper with `u` as `a1` plus base64url), wall classification, `BrowserSearchCapture` with an in-memory cache (1800 s) and per-engine backoff (600 s). Outcome enum: `ok`, `cache_hit`, `challenge`, `consent`, `login`, `timeout`, `empty`, `backoff`, `unavailable`, `skipped`, `error`, `blocked`.
- **Harness:** `execute_web_search` runs the capture first for general web search when the webview bridge is available, records `search_backend = browser:<engine>`, and on failure falls into the unchanged provider chain (API with key, then `ddgs`). `search_backends_used` goes to the chat done payload as `search_backends`.
- **Settings:** per-profile `agent_kagi_session` (meta `search.agent_kagi_session`, default off).
- **Rust:** `POST /search/capture` in `src-tauri/src/webview_manager.rs` with the read-only `src-tauri/src/search_capture.js`. A separate `search-capture-<n>` child webview (not a DB tab), incognito unless the Kagi opt-in applies, unfocused, hidden and offscreen, new windows denied; polls until results or a wall marker, settle-with-no-results, or the hard timeout (8000 ms, clamped 2000 to 8000); closed on every path.
- **Frontend:** Settings > History "Agent web search" label and line (Kagi variants with and without the login opt-in) plus the Kagi toggle (shown for Kagi only); the assistant message meta line shows "Searched with {engine} (private tab)" from `search_backends` (persisted in message extras like `search_rewrites`).
- **Onboarding:** `ob.privacy` stated row `search.agent_browser_capture` (new `DEFAULT_ON_DATA_SETTINGS` entry, label `settings.history.agent_search_label`, detail reuses the Settings line via `agentSearchLine()`); surface map rows updated in `dev/docs/ONBOARDING.md`.

## Guardrails mapping
| Guardrail | Where |
| :--- | :--- |
| G1 wall stop, no retry, fallthrough, 10 min backoff | wall markers in `ENGINE_RULES` and generic markers; `BrowserSearchCapture` backoff; harness falls into the provider chain |
| G2 active request only | capture is reachable only from the per-turn harness `execute_web_search` |
| G3 one page, per-turn budget, no clicks | one bridge call per query, counted by `search_calls` / `max_searches`; script never clicks |
| G4 no login, forms, consent, CAPTCHA | read-only `search_capture.js` (cargo test checks it) |
| G5 30 min cache | in-memory cache keyed by profile, engine, normalized query, session mode; not for ephemeral chats |
| G6 rules are data | `ENGINE_RULES` / `GENERIC_RULE`; engine order kept, no engine logic in ranking |
| G7 same scrubbing | capture gets the query after `scrub_pii_for_external_query` and search rewrite |
| G8 invisible | `search-capture-<n>` webview: hidden, offscreen, unfocused, not in the tab strip or history, closed after capture |

## Verification commands
- `SATZ_MEMORY_KEYRING=1 SATZ_DISABLE_AUTO_NEWS_SYNC=1 .venv/bin/python -m unittest sidecar.test_web_harness sidecar.test_evals_and_redteam sidecar.test_settings_tools sidecar.test_history sidecar.test_telemetry sidecar.test_search_capture -v`
- `cargo test --manifest-path src-tauri/Cargo.toml`
- `npm run build`, `node_modules/.bin/tsc --noEmit`, `node scripts/i18n_extract.mjs --check`, `python3 scripts/design_lint.py`, `python3 scripts/validate_components_registry.py`, `node scripts/chat_results_check.mjs`, `node scripts/design_probe.mjs --check-history-suggest --check-chat`
- `python3 dev/agents/hooks/plan_onboarding_check.py --all`, `python3 scripts/onboarding_surface_check.py --strict`, `python3 scripts/security_audit.py scan`
- `.venv/bin/python scripts/dev_brain.py reindex && .venv/bin/python scripts/dev_brain.py monitor`

## Test results (2026-12-27, macOS)
- Sidecar: `test_web_harness`, `test_evals_and_redteam`, `test_settings_tools`, `test_history`, `test_telemetry`, `test_search_capture`: 138 tests OK (29 new in `test_search_capture`).
- `cargo test`: 93 passed (3 new: target allowlist and session rule, timeout clamp and poll classification, read-only script and JSON-only rules).
- `npm run build`, `tsc --noEmit`, `i18n_extract --check` (0 errors), `design_lint` (0 new), `validate_components_registry`, `chat_results_check`, `design_probe --check-history-suggest --check-chat` and `--check-onboarding`, `onboarding_privacy_check.mjs`, `plan_onboarding_check --all`, `onboarding_surface_check --strict`, `security_audit scan` (0 findings): pass.

## Not verified
- Real search engines: all tests use synthetic fixtures in `scripts/fixtures/search_capture_v1/`; real markup and wall pages may differ and selectors may need updates.
- The injected `search_capture.js` extractor in a real WKWebView or WebView2 (only the Python twin is exercised against fixtures; cargo tests check the builder and read-only rules).
- Windows runtime: InPrivate session behaviour, offscreen child webview placement, focus.
- Kagi with a real logged-in session.

## Deviations
- The shell returns the page HTML with the final read so the sidecar's lxml extractor (same selector data) double-checks walls and fills in when the injected script finds nothing; the JS items are used first.
- `ob.privacy` gets a stated row with its own label key (`settings.history.agent_search_label`) because `onboarding_privacy_check.mjs` requires a Settings label key per default-on row; the line text is the Settings string.

## Changed files
- New: `sidecar/satz_search_capture.py`, `sidecar/test_search_capture.py`, `src-tauri/src/search_capture.js`, `scripts/fixtures/search_capture_v1/*.html`, `dev/docs/DECISION_v0.44_browser_search_capture.md`, `dev/plans/v0.44-browser-search-capture/`, this file.
- Edited: `sidecar/satz_web_harness.py`, `sidecar/satz_models.py` (done payload), `sidecar/satz_history.py` (setting), `src-tauri/src/webview_manager.rs`, `src/history_view.ts`, `src/chat.ts`, `src/api.ts`, `src/main.ts`, `src/state.ts`, `src/types.ts`, `src/i18n/catalog.ts`, `src/onboarding_steps.ts`, `src/onboarding_v2.ts`, `dev/docs/ONBOARDING.md`.
