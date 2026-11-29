# Changelog

All notable milestone releases and pipeline changes for `satz-browser`. Historical milestone logs remain preserved in `NOTES_v0.3.md` through `NOTES_v0.19.md`.

## [0.5.4] - 2026-11-29
### Added
- **Complexity Scoring, Model-Scoped Learning & Provider Parity (`v0.19`):** Added `SatzSidecarRuntime.score_turn_complexity(...)` (structural, multilingual EN/DE/FR/ES/JA, context/image, and friction cues), URL precedence fix, post-context refinement in `stream_chat`, persisted `satz_meta["gemini_thinking_caps_json"]` with `MINIMAL->LOW->budget->none` floor negotiation, unified background `_generate_with_cloud_provider` negotiation, Anthropic `high`-effort extended thinking + SSE delta filtering + `_anthropic_no_thinking_slugs`, model-scoped 20-signal decayed effort policy (`by_model_query_type` + latency de-escalation), `effort_override`/`min_effort` + `state.lastEffortByConv` Smart Retry Escalation in `onRetryMessage`, and 29-case `dev/agents/evals/effort_routing_eval_cases.json` eval suite.
- **Dev Pipeline Hardening & Domain Skills (`v0.20`):** Added transient edit/hook noise filtering (`is_transient_edit_retry`), dirty-file Python/TypeScript stop-gate checks, Windows `.sh` executable bit index guard (`_ensure_shell_executable_bit`), dirty WIP plan release-tag guard in `scripts/git_sync.py`, idle worker optimization in `scripts/agent_background_worker.py`, 3 domain skills (`satz-llm-routing-eval`, `satz-privacy-telemetry`, `satz-profile-portable-state`), and expanded CI / `release_gate.py` sidecar test coverage (`test_harness_learning`, `test_unsubscribe_actor`, `test_providers`, `test_evals_and_redteam`).
### Fixed
- Eliminated silent Round 0/synthesis over-capping on `medium`/`high` turns (`_round_effort_level` with `presearched`), scaled default `maxOutputTokens`/`max_tokens` per effort tier above `thinkingBudget`, and prevented local model failures from leaking into cloud model effort bumps.
- Fixed feedback modal close (`X`/backdrop DOM removal), 2-step Send Gate visibility/scroll/focus, XOAUTH2 SMTP challenge ack, and live `GET /mail/outbox/<id>` delivery/error polling (`src/feedback.ts`, `sidecar/satz_mail.py`, `src/i18n/catalog.ts`).

## [0.5.3] - 2026-11-29
### Added
- **Support & Bug Feedback (`v0.18`):** Added Feedback / Bug Report modal (`src/feedback.ts`, Send Gate + Undo, `mailto:` / webmail / `.txt` export via `open_external_mailto`), frontend breadcrumb/error ring (`src/telemetry_client.ts`), `GET /telemetry/bug-context`, enhanced secret/PII scrubbing, `sidecar.log` rotation, and watchdog crash capture.
- **5-Tier Effort Routing & Latency Optimization (`v0.18`):** Added `SatzSidecarRuntime.resolve_effort_level(...)` (`minimal`, `low`, `medium`, `high`, `max`), Gemini `thinkingLevel` vs `thinkingBudget` negotiation with per-slug cache and HTTP 400 fallback (`level -> budget -> none`), planning-round capping, OpenAI `reasoning_effort` handling, fixed swapped `call_webview_bridge` calls, intent-scoped `_active_tools_spec` pruning, bare-URL single-turn fast path, lock-free `_check_robots_fast`, `(2.5, 5.0)` fetch timeouts, `180s` search cooldowns, concurrent speculative pre-search, async background preview hydration, phase-level latency telemetry, and adaptive `satz_harness_signals` routing.
- **Native File & Profile Export Saving:** Added OS-native save dialogs (`save_exported_file` in `src-tauri/src/lib.rs`) and `/files/save-export` Downloads fallback for `.satzprofile` backups and UI translation packs.
- **Browser Popups & Redirect Parity:** Added `is_native_popup_request` (`window.opener` preserved for OAuth/checkout popups), prevented redundant WebView re-navigation across redirects, kept WebView2 evergreen UA on Windows, and added bare-domain chat URL routing.
### Fixed
- Restored missing `mail.confirm_send_heading` and `mail.undo_send_btn` keys in `src/i18n/catalog.ts` referenced by `src/feedback.ts`.
- Invoked local `node_modules/.bin/tauri` in `scripts/build_preview.ps1`/`.sh` & `package.json`, restaged `sidecar/` inside `dev/agents/hooks/release_gate.py` before `-I` smoke checks, and synced SSE warmup / Windows SQLite close CI hardening.

## [0.5.2] - 2026-11-28
### Changed
- macOS squircle icon, Settings telemetry inspector with opt-in hosted sync, macOS Keychain -25244 recovery, path parity fixes, and dual-OS Python CI gates

## [0.5.1] - 2026-11-27
### Changed
- Release v0.5.1: first-run onboarding, Planck default launcher, dev hub/brain & hooks, security gates, macOS WebKit fixes, and automated dual-OS CI updater pipeline

## [0.5.0] - 2026-11-26 (v0.5 Parity + v0.6-v0.11 Cumulative Baseline)
### Added
- **Standalone Packaging & Auto-Updater (`v0.10`):** Relocatable Python 3.12 (`python-build-standalone`) + lean CPU PyTorch staging via `scripts/prepare_sidecar_bundle.py`, Tauri resource bundling (`src-tauri/tauri.bundle.conf.json`), `prepare_for_update` sidecar teardown in `src-tauri/src/lib.rs`, Ed25519 updater UI (`src/updater.ts`), and `.github/workflows/release.yml`.
- **Shipped Planck & Local Model Management:** Vendored `sidecar/planck_vendor/` + `<90 MB` sharded weights in `sidecar/models/planck/` (`xreader_planck`, `planck13`, `tokenizer.model`), Hugging Face downloader & local folder/checkpoint linking in `sidecar/satz_local_models.py`, and clean missing-Gemma startup/cloud fallbacks.
- **Dev Pipeline & Dev Brain (`v0.11`):** Unified `dev/` workspace (`docs/`, `versions/`, `analytics/`, `agents/`, `plans/`, `brain/`), cross-harness Antigravity/Claude Code agent rules & hooks, and `scripts/dev_brain.py` graph DB + retrieval evaluation harness.
- **Profile Portability, UI Localization, Settings & News:** Encrypted offline `.satzprofile` export/import/merge, app-wide LLM UI localization (`v0.9`), conversational Settings (`v0.8`), tokenized Design System (`v0.7`), and Satz News (`v0.6`).

### Fixed
- `CrossReader` (`sidecar/planck_vendor/src/planck3/xreader.py`) updated to handle `onednn` / PyTorch `2.15+` CPU quantization engines cleanly without raising `StopIteration`.
