# v0.44 Browser Search Capture Tasks

- **Plan:** [v1.md](v1.md) · **Decision:** [DECISION_v0.44_browser_search_capture.md](../../docs/DECISION_v0.44_browser_search_capture.md) · **Execution prompt:** [EXECUTION_PROMPT.md](EXECUTION_PROMPT.md)
- **Status:** Implemented, release pending (2026-12-27; see [NOTES_v0.44.md](../../versions/NOTES_v0.44.md))

## Checklist
- [x] **M0 - Plan and decision:** `v1.md`, `tasks.md`, `EXECUTION_PROMPT.md`, decision record; onboarding impact declared (`plan_onboarding_check.py --all`).
- [x] **M1 - Sidecar driver:**
  - [x] `sidecar/satz_search_capture.py`: `ENGINE_RULES`, `GENERIC_RULE`, CSS-subset to XPath, `extract_results_from_html`, `unwrap_redirect`, wall classification, `BrowserSearchCapture` (cache, backoff, telemetry).
  - [x] `sidecar/satz_web_harness.py`: capture first for general web search, `browser:<engine>` backend, fallthrough to the provider chain, `search_backends_used`.
  - [x] `sidecar/satz_history.py`: `agent_kagi_session` setting.
  - [x] `sidecar/satz_models.py`: `search_backends` in the done payload.
- [x] **M2 - Rust bridge:** `POST /search/capture`, `src-tauri/src/search_capture.js`, hidden offscreen ephemeral webview closed on every path, host allowlist, timeout clamp, status classification, `cargo test`.
- [x] **M3 - Frontend:** Settings > History agent search line and Kagi toggle, chat "Searched with" chip, `search_backends` plumbing, i18n keys.
- [x] **M4 - Tests and fixtures:** `sidecar/test_search_capture.py`, `scripts/fixtures/search_capture_v1/` (synthetic only).
- [x] **M5 - Onboarding impact (v1.md §4):** `ob.privacy` agent search line; `dev/docs/ONBOARDING.md` rows.
- [x] **M6 - Docs and notes:** `NOTES_v0.44.md` final report; Dev Brain reindex and monitor.
- [x] Release notes / snapshot recorded in `dev/versions/` (`CHANGELOG.md` `[0.7.11]`; snapshot captured by the release bump).
