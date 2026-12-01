# Changelog

All notable milestone releases and pipeline changes for `satz-browser`. Historical milestone logs remain preserved in `NOTES_v0.3.md` through `NOTES_v0.23.md`.

## [0.5.8] - 2026-12-01
### Changed
- v0.24: Cmd/Ctrl+F find-in-page bar on site tabs (WKWebView + WebView2); dynamic, personal News topic suggestions from your own questions, Brain, trending and related stories with truthful reasons (static catalog is cold-start only); News Settings answers status questions from your stored settings; settings turns attach only the active tab; superseded story clusters cleaned up.

## [0.5.7] - 2026-11-30
### Added
- **Device Unlock with Touch ID & Windows Hello (`v0.23`):** New Rust `device_auth` module (`device_auth_status` / `device_auth_enroll` / `device_unlock` / `device_auth_remove`). It runs a real OS prompt (`LAContext` on macOS with Apple Watch / password fallback; window-parented Windows Hello `UserConsentVerifier` on Windows) before any secret is stored or released, keeps the secret in Rust-owned storage (login keychain / Credential Manager), and fails closed everywhere. Fingerprint unlock is offered by default on every unlock surface (start card, unlock modal, Settings, profile gates, Settings chat cards) once per lock, with the PIN as fallback. Opt-in per profile via Settings > Profiles; enrollment is removed automatically when the PIN changes or the profile is deleted.
### Fixed
- **Security:** "Touch ID / keychain unlock" never verified the user. It discarded the `canEvaluatePolicy` result and unlocked with a PIN copy, or an Argon2id-bypassing cached vault key, stored in the OS keyring. Both secrets are no longer written, legacy copies are purged on first launch and on every unlock, and `POST /profile/unlock_keychain` fails closed. `sidecar.test_device_unlock` added to `release_gate.py` and `.github/workflows/ci.yml`.

## [0.5.6] - 2026-11-30
### Added
- **News Settings Multi-Intent Orchestration (`v0.22`):** Batch `news_settings_manage_topic(topics=[{name, keywords[]}])` with conservative typo cleanup and a `news_settings_status_card`, an expanded 15-beat `_TOPIC_CATALOG` (no catch-all `general` tag) with word-boundary matching, new `news_settings_manage_followed_story` (follow / list / refresh / confirm-gated unpin via `delete_followed_story`) and `news_settings_compare_perspectives` tools, multi-intent cloud + local harness instructions, `"low"` effort for multi-clause `news_settings` prompts, and a deterministic multi-intent fallback that handles topics, dynamic sources, trust, story follows, and perspectives in one turn when the cloud model is unavailable.
- **Dynamic Source Discovery (`v0.22`):** SSRF-safe `discover_rss_feeds_for_url` (direct feed, `<link rel="alternate">`, `/feed` `/rss` `/rss.xml` probes, `parse_feed_xml` validation, 4s per-probe cap) and `discover_sources_for_topics` (27 live-verified beat seed feeds plus scrubbed web search and parallel autodiscovery under a 5.5s batch cap), `topic_tags_json` / `source_origin` feed columns, homepage/domain autodiscovery in `add_or_toggle_feed`, batch `feeds[]` enabling, and matched-topic badges with 1-click enable, followed stories, and `[Open Perspectives]` on News Settings cards (`src/chat.ts`, `src/main.ts`).
### Fixed
- Hardened `_is_safe_http_url` to block private, loopback, link-local (`169.254.169.254` metadata), CGNAT, reserved, and numeric-encoded IPs, embedded credentials, and `.internal` / `.lan` hosts, with fail-closed public DNS and redirect re-validation for discovery.
- Settings / News Settings turns no longer attach unrelated open browser tabs, cloud fallbacks report the real reason (`HTTP 503 overloaded`, `request timed out`) instead of `(RuntimeError)`, and `_resolve_ready_cloud_model` prefers the live `cloud_models_<pid>` list over the stale cache.
- Satz News indexes (FTS5 + Planck13) before clustering, matches topics on word boundaries plus Planck13 semantic similarity over a 500-article window (`"ai"` no longer matches `"said"`), matches followed stories via `hybrid_search_articles` (relevance >= 0.30), rotates topic discovery queries fairly, and reclusters immediately after topic and trust changes; `sidecar.test_news_orchestration` (18 tests) added to `release_gate.py` and `.github/workflows/ci.yml`.

## [0.5.5] - 2026-11-30
### Added
- **Hybrid Pre-Generation Search for Mail & News (`v0.20`):** Added shared `sidecar/satz_search.py` query analyzer (fuzzy stopwords, strict uppercase 2-char acronym matching, intent flags, RRF hybrid fusion + relevance gate, `int8` cosine helpers), `mail_embeddings` + thread-sibling expansion in `sidecar/satz_mail.py`, `satz_news_fts` + `satz_news_embeddings` with `0.65 * relevance + 0.35 * trust` ranking in `sidecar/satz_news.py`, Mail-aware `refersOpenMailTab` routing for Planck/Hertz in `src/main.ts`, scrubbed pre-gen search telemetry, and the 22-case `dev/agents/evals/mail_news_search_eval_cases.json` eval suite (`sidecar/test_mail_news_search.py`).
- **Profile-Scoped Mail Contacts Engine (`v0.21`):** Added `ContactsManager` in `sidecar/satz_contacts.py` (`contacts`, `contact_emails`, `contact_aliases`, `contacts_fts` in `mail.sqlite`), automated-sender filtering, strict `status='active'` Brain `Entities/People` projection, DSN bounce tracking, duplicate merge & cleanup, `.satzprofile` tombstone sync (`sidecar/satz_profile_bundle.py`), vCard/CSV + opt-in Google People API import (`sidecar/satz_google_auth.py`), recipient chip autocomplete + `[Contacts]` management sub-view in `src/mail.ts`, `/mail/contacts*` routes, and read-only `search_contacts` / ambiguity-safe recipient resolution (`sidecar/test_contacts.py`).
- **Browser Shell, Audio/Fullscreen & Settings App Controls:** Added child WebView element fullscreen (`compute_fullscreen_webview_bounds`, `set_tab_element_fullscreen_impl`), tab/conversation audio state indicators (`AudioStateChangedPayload`, `get_audio_state`), `focus_webview` keyboard accelerator routing, persisted split-pane `--rail-w` / `--agent-w` widths, background updater download state tracking (`src/updater.ts`), `update_message_extras` / `get_tab_conversation_id` (`src-tauri/src/db.rs`), and Settings Chat app update/appearance/telemetry tools (`sidecar/satz_tools/settings_app.py`).
### Fixed
- Made `test_1_mail_style_learned_from_outbox_edit_diffs_and_injected` independent of cached local Gemma weights on clean CI runners, added `_FakeIMAP` stubs in `sidecar/test_unsubscribe_actor.py` and `sidecar/test_contacts.py` to eliminate `.local` mDNS / external socket hangs on `macos-latest`, honored `runtime._news_sync_disabled` (`SATZ_DISABLE_AUTO_NEWS_SYNC=1`) in `SatzNewsEngine._iter_news_evidence` auto-warming (`sidecar/satz_news.py`), and added `sidecar.test_mail_news_search` + `sidecar.test_contacts` to `release_gate.py` and `.github/workflows/ci.yml`.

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
