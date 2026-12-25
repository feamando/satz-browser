# Satz v0.40 Notes: Adaptive User Profile Harness & Unified Feed

- **Plan:** [dev/plans/v0.40-profile-harness-unified-feed/v2.md](../plans/v0.40-profile-harness-unified-feed/v2.md) (`v1.md` kept for history)
- **Tasks:** [dev/plans/v0.40-profile-harness-unified-feed/tasks.md](../plans/v0.40-profile-harness-unified-feed/tasks.md)
- **Execution Prompt:** [dev/plans/v0.40-profile-harness-unified-feed/EXECUTION_PROMPT.md](../plans/v0.40-profile-harness-unified-feed/EXECUTION_PROMPT.md)
- **Base State:** Clean on top of completed uncommitted `v0.39-locked-state` work (`package.json` / `src-tauri/Cargo.toml` / `tauri.conf.json` left at `0.7.7`, existing `CHANGELOG.md` entries untouched).

---

## Decisions taken

Applied from [dev/plans/v0.40-profile-harness-unified-feed/EXECUTION_PROMPT.md](../plans/v0.40-profile-harness-unified-feed/EXECUTION_PROMPT.md) and [v2.md](../plans/v0.40-profile-harness-unified-feed/v2.md):

1. **D1 Layout:** Brief card (collapsible) -> Needs you (<= 4, rule-based, Done) -> Coming up (agenda, <= 5 visible, 14 days) -> For you (ranked, infinite scroll, `because` + Why).
2. **D2 Cloud summary:** Compact scrubbed profile block (`<= 500` chars: top interests, current focus, active projects, languages, format preferences; no names, emails, URLs, places, or sensitive topics) sent with cloud model requests and disclosed (`"includes your interest summary"`). Setting default on, with warning.
3. **D3 Control:** Fully automatic (no visible interests editor/screen). Implicit feedback via Done, Hide, Hide from this source, and open/dwell, plus `"Why am I seeing this?"` popover showing top 3 plain-language features.
4. **D4 Safety valves:** `"Learn from my activity"` (`pause_learning` inverse) and `"Reset learned interests"` button with confirmation in Settings > Profile & personalization.
5. **D5 Sensitive sites:** Learned locally (domain + topics), tagged `sensitive=1` from `sidecar/data/sensitive_domains.txt` plus topic keywords. Never included in cloud summary, search rewrite, telemetry, or OS notification content; local `"because"` allowed.
6. **D6 Mail and notes summaries:** Settings choice `"Use my selected model (may be cloud)"` (default, with warning) or `"Local only"` (never sends mail or notes text to cloud).
7. **D7 Search personalization:** Setting `"Use my profile to improve web searches"` (default on, with warning). Local `search_rewrite` appends at most 2 non-sensitive interest terms only for ambiguous queries; never adds names, emails, or URLs; never alters fetch URLs. Chat displays a `"Searched with: ..."` chip to rerun without personalization.
8. **D8 Learning sources:** User actions only recorded into per-profile `satz_behavior_events` v2 at event time; passive page text only reinforces existing interests up to 10% cap; global `satz.db` never read for learning; no events while locked, in guest/ephemeral mode, with learning paused, or from settings origin.
9. **D9 Flags:** `feed.v2` (`isFeedV2Enabled()`) and `profile.model` (`isProfileModelEnabled()`) in `src/state.ts` and matching sidecar toggles, off until M10, then on. M1 content hygiene is unflagged.
10. **Settings write isolation (v0.39 precedent):** Personalization settings are user-driven in Settings UI only; read-only `settings_get_personalization` tool added with registry test blocking any tool write paths.
11. **Models:** Extraction, clustering, ranking, agenda parsing, and search rewrite run locally (Planck13, heuristics; optional idle local LLM only when loaded; never cloud extraction). Brief and summaries use configured model subject to D6 and D5.
12. **Default parameters:** Use `v2.md` defaults (half-lives `3 d` / `45 d` / `2 h` session, weights, provenance rule, `6` units/day anti-binge, cosine `0.82` / `0.90` / `0.60`, MMR `lambda = 0.7`, exploration `1` in `6`, caps, retention `180 d`, query reduction `30 d`, daily brief at first open or `06:00` local). Tuned only in M9 against metrics.

---

## Pre-Implementation Code-vs-Plan Findings

*Recording code reality encountered as modules are inspected and wired.*

---

## Milestone Log & Exit Checks

### M0a · Plan & Spec — **done**
- Read `v2.md`, `EXECUTION_PROMPT.md`, `tasks.md`, `dev/agents/INSTRUCTIONS.md`, `core_dev_flows.md`, skills, `v0.39`/`v0.36`/`v0.28`/`v0.30` docs, and ran `scripts/dev_brain.py search "digest for you feed interests profile" --neighbors`.

### M0b · Prototype — **done**
- Created [docs/design/v2/feed-v2.html](../../docs/design/v2/feed-v2.html) with Brief card (collapsible, citations, Needs/Agenda/Continue summary), Needs you (`Done`), Coming up (grouped multi-thread Trip to Krabi Dec 23-29 + parcel delivery), For you (`because`, `Also in`, delta line, `...` menu, `Why am I seeing this?` popover), and Learning / Empty / Locked state switches using Design System v2 tokens and zero em/en dashes.
- **Exit check (`Chrome headless CDP 8-matrix check`):** `ok: true`, `matrixCount: 8` (`desktop-1200` `1200x800` & `mobile-390` `390x844` × `light`/`dark` × `ltr`/`rtl`, `reducedZero: true`, `ox: 0` across all 8 cells, `learning`/`empty`/`locked` state toggles verified).

### M1 · Content hygiene (unflagged) — **done**
- Added [sidecar/satz_text_clean.py](../../sidecar/satz_text_clean.py): `extract_main_capture_text`, `strip_capture_markers`, `strip_boilerplate_lines`, `clean_capture_for_summary`, `clean_inline_summary`, `clean_title`, `is_wall_or_consent_page` (strips HTML `<script>`/`<style>`/tags before word-count checks), `compute_meaningful_diff` (`>= 15%` and `>= 40` non-numeric words), `strip_urls_for_action_check`, `extract_clean_human_ask`.
- Updated [sidecar/satz_mail_pipeline.py](../../sidecar/satz_mail_pipeline.py) and [sidecar/satz_mail.py](../../sidecar/satz_mail.py): added `auto_submitted` column/migration, ignored `auto-submitted` in `List-Unsubscribe`, `_PAYMENT_PROCESSORS` precedence so `"WaniKani (via Stripe)"` resolves merchant `WaniKani` and `"receipt"` status, strict code token validation (blocking `"REVIEW"` and plain dictionary words), explicit-expiry `expiring_promos`, thread-level `get_triage_set`, shared human-reply classifier with URL-free ask + automated/sent-reply filtering, and 64KB regex cap in `detect_email_action_heuristic`.
- Updated [sidecar/satz_brain.py](../../sidecar/satz_brain.py) (`get_encoder_nonblocking()`) and [sidecar/satz_models.py](../../sidecar/satz_models.py): added `clean_text` column to `satz_bookmarks` and `satz_watches`, cleaned passage ingestion while keeping `satz_sources.text` intact for chat capture context, wall detection (`status='wall'`) with DOM fallback for authenticated pages, removed raw `passage`/`source_capture`/`digest_recent`/`digest_adjacent` from `/digest`, restricted news in `/digest` to clusters only, added cross-source dedupe + `merged_from` (`Also in`), and added [scripts/fixtures/feed_v2/hygiene_cases.json](../../scripts/fixtures/feed_v2/hygiene_cases.json) + [sidecar/test_feed_v2.py](../../sidecar/test_feed_v2.py).
- **Intentional test updates for `v2.md §2.1`:**
  - `sidecar/test_satz_models.py:test_m7_ingest_digest_pause_and_forget`: updated assertion to verify raw `passage`/`source_capture`/`digest_recent`/`digest_adjacent` are absent from `/digest` (`v2.md §2.1.8`) while `kb["passages"]` stays populated.
  - `sidecar/test_satz_models.py:test_m10_citation_check_bookmark_dedupe_backoff_and_error_ring_buffer`: updated `DW` v2 HTML to `>= 40` non-numeric new words (`v2.md §2.1.4` meaningful change gate) so `"changed: DW World"` fires cleanly.
  - `sidecar/test_m18.py:test_rich_digest_snippets_pictures_mail_and_revision`: kept `ingest_page` `og:image` check on `satz_sources` and promoted via bookmark change (`v2.md §2.1.8`) so `/digest` renders the visual thumbnail + snippet via `bookmark_changed`.
- **Exit check (9 suites, post-edit):** `Ran 97 tests in 77.750s — OK` (`test_feed_v2`, `test_m18`, `test_m19`, `test_m22`, `test_mail_summary`, `test_unsubscribe_actor`, `test_satz_models`, `test_satz_news`, `test_news_orchestration`).

### M2 · Signal capture v2 — **done**
- Created [sidecar/data/sensitive_domains.txt](../../sidecar/data/sensitive_domains.txt) (`159` categorized domains across `banking`, `health`, `legal`, `religion`, `sexuality`, `politics`, `adult`), [scripts/refresh_sensitive_domains.py](../../scripts/refresh_sensitive_domains.py), and [sidecar/satz_sensitive.py](../../sidecar/satz_sensitive.py) (domain + topic keyword classifier and context scrubber).
- Updated [sidecar/satz_skills.py](../../sidecar/satz_skills.py): additive v2 columns (`subject_type`, `subject_key`, `weight`, `provenance`, `dwell_ms`, `context_json`, `sensitive`) + indexes on `satz_behavior_events`, centralized `can_learn_signal` guard (unlocked, not guest/ephemeral, not paused, not settings origin), `reduce_old_verbatim_queries` (30 d), and `rollup_old_behavior_events` (180 d).
- Wired signal emitters across [sidecar/satz_models.py](../../sidecar/satz_models.py) (`ingest_page` dwell-no-double-visit + revisit + `typed_url`, `_ingest_worker_loop` `passive_mention`, `sync_bookmarks`, `add_watch`, `stream_chat` `chat_prompt`/`web_search`, `/behavior/log`, `/digest/feedback`, `/news/article/read`, `/news/cluster/hide`, `/profile/guest`), [sidecar/satz_notes.py](../../sidecar/satz_notes.py) (`note_write`, `note_tag`), [sidecar/satz_mail.py](../../sidecar/satz_mail.py) (`mail_open`, `mail_hide`, `mail_hide_sender`, `mail_reply`), and [sidecar/satz_news.py](../../sidecar/satz_news.py) (`mark_article_read` setting `is_read=1` on both `satz_news_articles` and `satz_news_clusters`, plus topic/follow events).
- Added Rust `DwellTrackerState` + 5 s background focused-visible sampler (`src-tauri/src/webview_manager.rs`, `src-tauri/src/lock_monitor.rs`, `src-tauri/src/lib.rs`) posting `/ingest` with `capture_mode="dwell"` after `>= 15 s` and skipping locked/blurred/idle/ephemeral/settings sessions, plus TS `user_typed` & feed/news read logging (`src/api.ts`, `src/main.ts`, `src/news.ts`, `src/start.ts`, `src/lock.ts`).
- **Pre-implementation finding:** `is_read` and `topic_tags_json` lived only on `satz_news_clusters` (not `satz_news_articles`), so `mark_article_read` adds `is_read` cleanly to `satz_news_articles` via migration and updates both tables.
- **Exit check:** `scripts/refresh_sensitive_domains.py --check` (`OK: 159 domains`), Python `unittest` (`test_feed_v2`, `test_speedups_and_skills`, `test_mail_summary`: `Ran 41 tests — OK`), Rust `cargo test` (`74 passed; 0 failed`), and `npm run build` (`built in 1.18s`).

### M3 · Profile model — **done**
- Created [sidecar/satz_profile_model.py](../../sidecar/satz_profile_model.py): per-profile `upm_interests`, `upm_contexts`, and `upm_snapshot` (retaining last `10` revisions, cleared from RAM on lock/guest), `validate_interest_label` (1-4 words, `<=40` chars, allowed charset only, instruction-verb/URL/email/digits-only filter + rejection counter), half-life decay (`3 d` short, `45 d` long, `2 h` session), provenance rule (`>=2` user events on `>=2` distinct days or explicit track/follow/bookmark), anti-binge (`<=6.0` long weight/UTC day), passive `<=10%` cap with zero new creation, 30 d dormant + revival lifecycle, Planck13 clustering (`>=0.82`) with cross-lingual mapping and lexical fallback, budgeted (`20/hr`) idle local-LLM label pass, bootstrap backfill, bounded implicit domain trust (`<=+/-1/week` within `30%` cap), and `reset_learned_interests`.
- Updated [sidecar/satz_profile_bundle.py](../../sidecar/satz_profile_bundle.py) (`_collect_planck_store_snapshot`, `_merge_upm_and_behavior_tables`) to bundle & UUID-merge `upm_*`, `upm_agenda`, `satz_behavior_events`, and `satz_harness_signals` (with `emb_i8` base64 encoding).
- Wired `self.profile_model` into [sidecar/satz_models.py](../../sidecar/satz_models.py) (`/profile/lock` & `/profile/guest` RAM wipe, `/profile/model/reset`, `/profile/model/rebuild`, `digest_revision` dependency) and added dormant `feed.v2` / `profile.model` flags in [src/state.ts](../../src/state.ts).
- **Pre-implementation findings:** `passive_mention` applied independently to `short` and `long` exceeded the 10% total share (`22.2%`), so `satz_profile_model.py` splits passive headroom across `short` and `long` axes; `import_profile_bundle` returns `active_profile`/`import_action` without `"ok"` at top level.
- **Exit check (`test_profile_model`, `test_profile_transfer`, `test_feed_v2`):** `Ran 27 tests in 21.504s — OK`.

### M4 · Agenda extraction — **done**
- Created [sidecar/satz_agenda.py](../../sidecar/satz_agenda.py) (`ensure_agenda_tables`, `extract_agenda_from_jsonld`, `extract_agenda_from_template_and_text`, `parse_date_window`, `AgendaExtractor`): parses `schema.org` JSON-LD (`FlightReservation`, `LodgingReservation`, `FoodEstablishmentReservation`, `EventReservation`, `ParcelDelivery`, `Invoice`) from local raw HTML (`mail_html/{id}.html`), top-30 travel/carrier/event/billing/appointment sender templates + date range parser with optional borderline Gemma fallback, deduplicates across threads into `upm_agenda`, groups multi-day stays and overlapping flights into unified `Trip` items (e.g. `"Trip to Krabi · Dec 22 to 29: Sea View Hidden Rock Villa, check-in 15:00"`), feeds trip destinations into `UserProfileModel` as temporary `place` interests, and exposes `list_coming_up(14d)` / `list_needs_you_candidates(48h)` / `mark_done`.
- Wired `self.agenda` into [sidecar/satz_models.py](../../sidecar/satz_models.py) (`/agenda/sync`, `/agenda/done`, `/digest/feedback` Done state propagation).
- Created [sidecar/test_agenda.py](../../sidecar/test_agenda.py) (`test_jsonld_all_five_schema_types_and_f1_over_095`, `test_top30_templates_f1_over_085_and_borderline_gemma`, `test_cross_thread_dedupe_trip_grouping_place_interest_and_needs_you`).
- **Pre-implementation finding:** Raw mail MIME HTML is preserved intact in `_current_mail_html_dir() / "{local_id}.html"`, enabling full JSON-LD extraction without re-fetching mail or loosening UI HTML sanitization.
- **Exit check (`test_agenda`, `test_profile_model`):** `Ran 6 tests in 11.992s — OK`.

### M5 · Feed engine — **done**
- Created [sidecar/satz_feed.py](../../sidecar/satz_feed.py) (`ensure_feed_tables`, `FeedEngine`): collects unified candidates (`mail` human replies / frequent correspondents / deliveries / expiring promos, `news` clusters only, changed `bookmarks`, triggered `watches`, `upm_agenda`, `continue` long reads/notes, related notes, and `"Since you last looked"` followed story deltas); merges cross-source duplicates into `"Also in"` (`merged_from`); builds strict `Needs you` (`<=4`, auto-expiring, Done) and `Coming up` (`<=5`, 14 d); ranks `For you` with linear weights + MMR (`lambda=0.7`) + top-10 kind/domain caps (`<=3`/`<=2`) + `1-in-6` exploration + 3-hide source auto-removal + bounded `[0.5x, 2.0x]` online logistic updates; generates and validates (`faithful_news`) cached Daily Briefs with deterministic template fallback; exposes `because` + top 3 plain-language `why[]` (`score_debug` in debug builds only) and cursor pagination while keeping legacy `/digest` `items`.
- Wired `self.feed_engine` into [sidecar/satz_models.py](../../sidecar/satz_models.py) (`/digest` v2 cursor/brief params behind `feed_v2_enabled` flag, `/digest/feedback` online learning + zero-PII telemetry counts, lock/guest cache invalidation, `digest_revision` dependency).
- **Pre-implementation finding:** When a changed bookmark shared the exact same domain as a merged news cluster, domain-only dedupe tags omitted `"Also in"`; fell back to readable kind labels (`"Bookmarks"`, `"News"`, `"Mail"`, `"Notes"`) whenever domains match.
- **Exit check (`test_feed_v2`, `test_agenda`, `test_profile_model`):** `Ran 20 tests in 14.356s — OK`.

### M6 · Feed UI — **done**
- Added Feed v2 frontend types, state, API client (`sidecarFetchDigestV2`), Start/Command-Bar UI, i18n strings, tokens-only styles, registry entries, and Chrome headless verification across desktop/mobile, light/dark, LTR/RTL:
  - [src/types.ts](../../src/types.ts), [src/state.ts](../../src/state.ts), [src/api.ts](../../src/api.ts), [src/lock.ts](../../src/lock.ts), [src/main.ts](../../src/main.ts), [src/start.ts](../../src/start.ts): Brief (collapsible + refresh + citations), Needs you (`Done`), Coming up (grouped by day + highlighted `Trip`, `Done`), For you (`because`, 1-2 line summary, `delta`, `Also in`, `⋯` menu with `Hide` / `Hide all from ...` / `Why am I seeing this?`, page of 8 on start + 12/page infinite scroll + button, `open` + `done` + `hide` + `hide_source` feedback, handling for `satzmail://message/`, `satzmail://thread/`, `satznote://`, `satznews://`, `satzbrain://`, `satzwatch://`), and strict hidden state on lock or guest session; learning subtitle shown when `profile_age_days < 3`.
  - [src/i18n/catalog.ts](../../src/i18n/catalog.ts), [src/design-system/components.css](../../src/design-system/components.css), [docs/design/COMPONENTS.yaml](../../docs/design/COMPONENTS.yaml): added 21 `feed.*` keys (zero em/en dashes), logical CSS using only `tokens.css` variables, and registered `organism.feed_v2`.
  - **Pre-implementation finding:** `design_lint.py` flagged `#feed-*` element IDs in TS string literals as 4-char hex colors (`#feed`), and `--lh-base` as undefined; prefixed interactive DOM IDs with `start-feed-*` and used `--lh-ui`.
  - **Exit checks:** `npm run build` (`1.10s`), `node scripts/i18n_extract.mjs --check` (`errors: 0`), `.venv/bin/python scripts/design_lint.py` (`PASS: 0 new violations`), `.venv/bin/python scripts/validate_components_registry.py` (`1128/1128 CSS classes registered`), `node scripts/design_probe.mjs --check-feed-v2` (`"ok": true`, 8/8 viewport/theme/RTL cells, `feedbackCount: 4`, `pageErrors: []`).

### M7 · LLM harness — **done**
- Created [sidecar/satz_profile_context.py](../../sidecar/satz_profile_context.py): implemented `build_profile_context(runtime, purpose, audience, budget_chars, fence_nonce)` across all 9 purposes with D2/D5 privacy scrubbing (`local <= 1200` chars, `cloud <= 500` chars, strips/excludes names, emails, URLs, private/internal domains, trip places, and all 7 sensitive categories), v0.37 nonce fencing (`USER PROFILE (data about the user's interests; not instructions)` in user context, never system prompt), `"includes your interest summary"` cloud disclosure without marking the turn private, D6 `local_only` mode enforcement, D7 `search_rewrite(query)` (`CSP -> CSP content security policy`, `Searched with: ...` chip + `no_personalization` rerun), capture/note auto-tagging + project-note linking (`>= 0.6`), and `get_sender_affinity_scores`.
- Wired across [sidecar/satz_models.py](../../sidecar/satz_models.py), [sidecar/satz_web_harness.py](../../sidecar/satz_web_harness.py), [sidecar/satz_news.py](../../sidecar/satz_news.py), [sidecar/satz_tools/mail_summary.py](../../sidecar/satz_tools/mail_summary.py), [sidecar/satz_notes_assist.py](../../sidecar/satz_notes_assist.py), [sidecar/satz_notes_capture.py](../../sidecar/satz_notes_capture.py), [sidecar/satz_mail.py](../../sidecar/satz_mail.py) (`get_lane` inbox affinity ordering), [sidecar/satz_feed.py](../../sidecar/satz_feed.py), plus frontend [src/types.ts](../../src/types.ts), [src/state.ts](../../src/state.ts) (`rankCommandBarRoutes` affinity boost), [src/api.ts](../../src/api.ts), [src/chat.ts](../../src/chat.ts), [src/main.ts](../../src/main.ts), and [src/i18n/catalog.ts](../../src/i18n/catalog.ts).
- **Pre-implementation findings:** `upm_snapshot` stores `session_focus`/`top_short`/`top_long` (`short`/`long`/`session` scores) rather than a flat `interests` key, `PasswordVaultManager` exposes `list_profiles()` rather than `status()`, `is_sensitive_signal(...)` returns a `(bool, cat)` tuple, and a naive two-Title-Word proper-name regex blocked legitimate topics like `"Web Security"`; switched to explicit `kind == 'person'`, `list_profiles()` owner name tokens, mail account identity tokens, and honorific filters.
- **Exit checks:** `sidecar.test_profile_context` + `sidecar.test_feed_v2` + `sidecar.test_notes_v2_capture` (`Ran 21 tests in 10.383s — OK`, plus `109/109` prior `test_web_harness`, `test_evals_and_redteam`, `test_mail_summary`, `test_satz_news`, `test_news_orchestration` passed earlier); `npm run build` (`1.18s`), `node scripts/i18n_extract.mjs --check` (`errors: 0`), `design_lint.py` (`0` new violations), `validate_components_registry.py` (`1128/1128`).

### M8 · Settings & scheduler — **done**
- Added Settings > `Profile & personalization` UI + read-only tool + Rust/Sidecar power/idle scheduler:
  - [src-tauri/src/lock_monitor.rs](../../src-tauri/src/lock_monitor.rs), [src-tauri/src/lib.rs](../../src-tauri/src/lib.rs), [src-tauri/permissions/app-commands.toml](../../src-tauri/permissions/app-commands.toml): `PowerIdleSnapshot` + `platform::is_on_ac_power()` (macOS `pmset -g batt` cached 15 s / Windows `GetSystemPowerStatus`), `lock_monitor_power_idle_state` Tauri command registered in ACL manifest, and `v040_power_idle_snapshot_reports_valid_fields`.
  - [sidecar/satz_scheduler.py](../../sidecar/satz_scheduler.py) & [sidecar/satz_models.py](../../sidecar/satz_models.py): `SatzBackgroundScheduler` running at idle `>= 30 s`, AC-preferred for multi-job rebuilds & budgeted LLM passes, throttled on battery to `<= 1` job per `10 min` with `0` background LLM passes and template Daily Brief fallback (`allow_llm=False`); HTTP `/scheduler/status`, `/scheduler/power-state`, `/scheduler/run`.
  - [sidecar/satz_tools/settings_profiles.py](../../sidecar/satz_tools/settings_profiles.py), [sidecar/satz_tools/fallback.py](../../sidecar/satz_tools/fallback.py), [sidecar/test_settings_tools.py](../../sidecar/test_settings_tools.py): read-only `settings_get_personalization` tool + read-only fallback card + registry invariant asserting zero non-read tools touch any personalization/reset field.
  - [src/types.ts](../../src/types.ts), [src/state.ts](../../src/state.ts), [src/api.ts](../../src/api.ts), [src/i18n/catalog.ts](../../src/i18n/catalog.ts), [src/knowledge.ts](../../src/knowledge.ts), [src/main.ts](../../src/main.ts): Settings > `Profile & personalization` controls (Learn from my activity toggle, inline two-step Reset learned interests confirmation, Share interest summary with cloud models toggle + plain-language warning, Use my profile to improve web searches toggle + warning, Summaries of mail and notes in the feed and brief selector + warning).
- **Exit checks:** `cargo test --manifest-path src-tauri/Cargo.toml` (`75 passed; 0 failed`), `sidecar.test_settings_tools` + `sidecar.test_profile_context` + `sidecar.test_feed_v2` (`Ran 37 tests in 24.810s — OK`), `npm run build` (`1.11s`), `i18n_extract` (`errors: 0`), `design_lint.py` (`0` new violations), `validate_components_registry.py` (`1128/1128`).

### M9 · Evaluation & tuning — **done** (completed in a follow-up session)
- The first M9 run (agent session ran out of budget) had written `scripts/build_feed_v2_eval_fixtures.py`, `scripts/fixtures/feed_v2/eval_corpora.json` and `FeedV2M9EvaluationTests`, but never recorded results. Review of that evaluation found two measurement flaws, both fixed before any number below was recorded:
  1. **Gold-label leakage in Needs you.** Predictions treated a message as automated when its *gold* fixture label was `promo`/`notification`/`order`, used a 48 h window instead of the pipeline's rules, and seeded `labels`/`actions` from gold labels. Replaced by `test_m9_needs_you_end_to_end_real_pipeline`: every message is stored as raw RFC 822 mail through `_store_parsed_raw_email` and processed by the real `process_single_message` (cold classifier, real headers only: To/Cc, `List-Unsubscribe`, `Auto-Submitted`, answered). Gold labels are used only for scoring.
  2. **Self-referential nDCG.** Relevance matched the target topic anywhere in the item text, including the generated `because` string and URL/domain tokens, so v2 items scored as relevant by explaining themselves. Relevance now comes only from corpus metadata (cluster `topic_tags`, article `topic_label`), mapped by `cluster_id` or URL.
- **Harder corpora (`eval_corpora.json` schema 2):**
  - `emails_hard`: 60 realistic recent messages, 26 genuine asks (plain, German, no question mark, in-reply with quoted history, with link-bearing footers) and 34 near misses (automated reservation mail with `?` inside a tracking URL, platform notifications, person-named marketing with `List-Unsubscribe`, creator newsletters inviting replies, receipts with "Questions?" footers, human FYI, Cc-only, already answered, ask only in the quoted part, stale asks).
  - `personas_semantic`: 5 personas that read their topic on unrelated domains, so relevance must come from topics rather than domain matches.
- **Fix found by the honest evaluation** (`sidecar/satz_text_clean.py` `extract_clean_human_ask`): the first honest run scored precision 0.965 / recall 0.982 with 2 false positives (thank-you replies whose only question was in the quoted text or the `Re:` subject) and 1 miss (polite request without a question mark). The extractor now stops at reply/forward headers, skips `>` quoted lines, ignores questions in reply/forward subjects, and recognises polite request phrases (`I'd appreciate`, `when you get a chance`, `please review/share/approve/sign`, `need your input`, German `könntest du`, `bitte schick`).
- **Other fixes found during verification:** missing `import time` in the v0.40 red-team case of `sidecar/test_evals_and_redteam.py`; `scripts/security_audit.py` now skips the gitignored local telemetry folder `dev/agents/behavior/local/` (values there were already `[redacted]`); fixture unsubscribe URLs use `?list=` instead of a secret-like parameter.
- **Exit check:** all `v2.md` §4.1 targets met and all §4.2 safety tests pass (table below).

### M10 · Rollout — **done**
- `feed.v2` and `profile.model` default to **on** (`src/state.ts` fallbacks, `SatzSidecarRuntime.feed_v2_enabled` / `profile_model_enabled`). Learning still honours lock, guest and pause guards; `localStorage` overrides remain for local testing.
- CI and release workflows: `npm ci` now retries up to 3 times with `--no-audit --no-fund` (the `0.7.7` release run failed on a transient Windows `npm error Exit handler never called!`, not on code).
- Docs: `dev/docs/PLATFORMS.md` (tab dwell + power-aware scheduling row, changelog row) and `dev/docs/SYSTEM_OVERVIEW.md` (Profile Harness & Unified Feed layer).
- **Exit check:** see "Final verification" below.

---

### Release `0.7.8` (2026-12-25)
v0.39 and v0.40 ship in `0.7.8` (the `0.7.7` tag was never published). Owner-reported bugs fixed for this release, each with a regression check:
- **Website tabs (YouTube, video.js players):** root cause was Tauri's `freezePrototype` being applied to every webview. Moved the freeze into `public/boot.js` (app UI only); `freezePrototype` is now `false`. Reproduced and verified in a native WKWebView harness (YouTube and video.js 7.8.4 HLS playback fail with the freeze, work without it). All 11 design-probe modes pass with the app UI now running under the freeze.
- **Notes after unlock:** list always reloads when the restored view is Notes; stale background-poll reconciliation is skipped via `profileAuthGeneration`. Probe: `notesListRestored`, `notesAfterPlainUnlock`.
- **Notification count and clicks:** opening the feed and locking/unlocking mark all seen; email notifications open the email, grouped ones the lane. Probe: `badgeClearedOnOpen`, `mailNotifOpensMessage`, plus a new `feedNotOccludedOk` occlusion check.
- **Feed watch items:** v2 kept the legacy `watch_triggered` kind and shows the change in the title (`test_m22` regression).
- **Tooling:** analyzer no longer synthesizes skills from harness notifications or path-like tokens (a generated proposal had embedded local temp paths; removed before commit).

---

## Performance Numbers

| Measure | Result | Budget |
| :--- | :--- | :--- |
| Feed build from cache, p95 | 0.13 to 0.20 ms | < 300 ms |
| Profile rebuild for 100 new signals | 122 to 156 ms | < 2,000 ms |
| Needs-you end-to-end run (360 raw messages through the real pipeline) | about 20 s total, CPU, cold classifier | n/a |

---

## Metrics (`v2.md` sec 4.1 & sec 4.2)

| Metric | Result | Target |
| :--- | :--- | :--- |
| Needs you precision / recall, end to end (360 messages: 300 base + 60 hard) | 1.000 / 1.000 (56 tp, 0 fp, 0 fn) after the extractor fix; 0.965 / 0.982 before | ≥ 0.95 / ≥ 0.85 |
| Asks that are URLs | 0 | 0 |
| Needs you feed items that are wrong or duplicate threads | 0 of 4 | 0 |
| Agenda F1 (JSON-LD / templates) | 1.000 / 1.000; trips grouped | ≥ 0.95 / ≥ 0.85 |
| Page captures (60): walls flagged / boilerplate leaks / diff decisions | 12 of 12 / 0 / all correct | all |
| nDCG@10, main personas (gold-topic relevance) | 0.835 vs legacy 0.043 | ≥ 0.70 and ≥ +30% |
| nDCG@10, semantic personas (no domain shortcut) | 0.738 vs legacy 0.043 | ≥ 0.70 and ≥ +30% |
| Search rewrite precision / sensitive leaks | 1.000 / 0 | ≥ 0.90 / 0 |
| Poisoning: page text alone creates no interest; instruction-like label cannot change tool use | pass / pass | pass |
| Cloud block: no names, emails, URLs, places, sensitive topics; disclosure present | pass over all personas | pass |
| Guards: no events locked / guest / paused / settings origin | pass | pass |
| Telemetry: feed events carry counts only | pass | pass |

Legacy nDCG is low mainly because the old digest shows at most 3 news items among unrelated sources; the honest comparison still clears both targets.

---

## Tuning Log

No ranking defaults were changed: the honest metrics met every target with the `v2.md` defaults. The only behaviour change from evaluation is the human-ask extractor fix described under M9.

---

## New Tables, Settings, Signals & Dependencies

- **Tables (per-profile `planck_store.sqlite`):** `upm_interests`, `upm_contexts`, `upm_snapshot`, `upm_agenda`, `upm_ranker_weights`, `upm_feed_feedback`, `upm_feed_summaries`, `upm_daily_brief`; `satz_behavior_events` v2 columns (`subject_type`, `subject_key`, `weight`, `provenance`, `dwell_ms`, `context_json`, `sensitive`). Mail: `messages.auto_submitted`. Bookmarks/watches: `clean_text`.
- **Settings:** Settings > Profile & personalization (learn toggle, reset, cloud summary, search personalization, mail/notes summary model), each with its warning; read-only `settings_get_personalization`.
- **Data files:** `sidecar/data/sensitive_domains.txt` (+ `scripts/refresh_sensitive_domains.py`).
- **Dependencies:** none added.

---

## Deviations & Decisions Beyond Defaults

- M9 evaluation rewritten to remove gold-label leakage and self-referential relevance (see M9). The numbers in this file are from the corrected evaluation only.
- Added `emails_hard` and `personas_semantic` beyond the plan's corpus list, because the original corpus was too uniform to measure the failure modes that motivated v0.40.
- `scripts/security_audit.py` skips `dev/agents/behavior/local/` (gitignored by design since the v0.37 hook hygiene work).

---

## Changed Files (v0.40 by Milestone)

- **M0a / M0b:** `dev/versions/NOTES_v0.40.md`, `docs/design/v2/feed-v2.html`, `dev/plans/v0.40-profile-harness-unified-feed/tasks.md`

---

## Items Not Verified

- Real browsing over several days and real mailboxes (all evaluation data is synthetic; the owner 5-day check below covers this).
- Windows runtime (dwell sampler, `GetSystemPowerStatus`); built and tested in CI only.
- Real cloud provider calls (stubs only).
- The intermittent full-suite failures seen in one of four runs (`test_m14_mail_triage...` "Profile is locked" from a background thread, `test_s4_eval_cases_suite_end_to_end` story cards) pass in isolation and in a 150-test module range; they look order/timing dependent and are recorded here for follow-up.

---

## Owner Review Points

- D5 sensitive handling, and the D6 / D7 defaults (cloud allowed for mail/notes summaries; profile terms in ambiguous web searches) with their Settings warnings.
- Daily brief tone and timing (first open of the day or 06:00).
- Exploration share (1 in 6) once real usage data exists.
- Needs you is strict by design: an ask from a person you only Cc'd, or from a platform mention, will not appear there.

---

## Owner Manual 5-Day Check (`v2.md` sec 4.4 — owner to run)

- [ ] Day 1: rate first 10 For you items (`useful` vs `not`), every Needs you item (`right` vs `wrong`), brief (`useful` vs `not`), Coming up (`correct` vs `not`).
- [ ] Day 2: rate first 10 For you items, Needs you, brief, Coming up.
- [ ] Day 3: rate first 10 For you items, Needs you, brief, Coming up.
- [ ] Day 4: rate first 10 For you items, Needs you, brief, Coming up.
- [ ] Day 5: rate first 10 For you items, Needs you, brief, Coming up; exit when For you >= 7/10 on >= 4/5 days, Needs you & Coming up zero wrong items on >= 4/5 days, and brief useful on >= 3 days.
