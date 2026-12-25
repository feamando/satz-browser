# Execution prompt: Adaptive User Profile Harness & Unified Feed v0.40 (for Antigravity / Gemini), autonomous

> Owner note: start this run after v0.39 (locked state) has finished, and only when no other agent run is editing the tree.

Implement `dev/plans/v0.40-profile-harness-unified-feed/v2.md` from M0b to M10 in one run. `v2.md` is the final plan; `v1.md` is history only. Do not ask questions and do not wait for approval at any point. Where the plan leaves a choice open, use the decisions below, record them, and continue.

Create `dev/versions/NOTES_v0.40.md` at the start and keep it current. It holds: decisions taken, exit-check output per milestone, metric results against every v2.md §4.1 target, performance numbers, findings, items not verified, deviations and changed files. Update `dev/plans/v0.40-profile-harness-unified-feed/tasks.md` as each item lands. Mark an item done only after its check has run and you have seen the output.

## Read first
1. `dev/plans/v0.40-profile-harness-unified-feed/v2.md`, all of it (v1.md only for background). Where the plan and the code disagree, the code is right: record the difference in NOTES and follow the code.
2. `dev/agents/INSTRUCTIONS.md` (all invariants, including 6), `dev/agents/core_dev_flows.md`, and the skills `satz-llm-routing-eval`, `satz-sidecar-models-boundary`, `satz-privacy-telemetry`, `satz-tools-safety-boundary`, `satz-profile-portable-state`, `satz-ui-design-i18n`, `satz-eval-auditor`, `satz-cross-platform-shell`.
3. `dev/plans/v0.39-locked-state/v1.md` and `dev/versions/NOTES_v0.39.md` (lock, guest and idle signals you must reuse), `dev/versions/NOTES_v0.36.md` (notifications), `dev/plans/v0.28-interest-driven-source-capture/v1.md`, `dev/plans/v0.30-news-consolidation-quality/v1.md`.
4. Existing code (the v2.md §1 tables give line references):
   - `sidecar/satz_models.py`:
     - `get_digest`, `_clean_digest_snippet`, `_norm_digest_url`;
     - `digest_revision`, `ingest_page`, `_ingest_worker_loop`, `run_bookmark_index_pass`, the watch pass;
     - `stream_chat`, `build_ordered_chat_messages`, the cloud disclosure.
   - `sidecar/satz_mail.py` (`get_triage_set`, `compute_thread_id`, the orders lane) and `sidecar/satz_mail_pipeline.py` (`detect_email_action_heuristic`, `extract_information_fields`, `extract_promotion_fields`, `MERCHANTS`, the part split).
   - `sidecar/satz_news.py` (`build_local_interest_signals`, `recluster_and_rank`, `get_stories`, topics and follows).
   - `sidecar/satz_skills.py` (`satz_behavior_events`), `sidecar/satz_tools/topic_signals.py`, `sidecar/satz_brain.py` (`load_hot_entities`, `scrub_pii_for_external_query`).
   - `sidecar/satz_search.py` (encoder helpers), `sidecar/satz_web_harness.py` (private taint, egress confirm, nonce fences, `web_search`).
   - `sidecar/satz_notes_capture.py` (wall patterns), `sidecar/satz_profile_bundle.py`, `sidecar/satz_telemetry.py`, `sidecar/satz_scrubber.py`.
   - `src-tauri/src/webview_manager.rs` (`dom_capture_js`, `/ingest` posting), `src-tauri/src/lock_monitor.rs` (v0.39).
   - `src/start.ts` (`digestKindMeta`, feed rendering), `src/main.ts` (`refreshDigest`, `handleOpenDigestUrl`), `src/api.ts`, `src/state.ts`, `src/types.ts` (`DigestEntry`), `src/news.ts`, `src/knowledge.ts` (Settings).
   - Tests touching the digest: `sidecar/test_m18.py`, `test_m22.py`, `test_satz_models.py`, `test_satz_news.py`.
5. Run `python3 scripts/dev_brain.py search "digest for you feed interests profile" --neighbors` and read what it returns.

## The working tree may not be clean
Build on top of whatever is there:
- Never revert, stash, reset, checkout or reformat existing changes.
- Do not change version numbers in `package.json`, `src-tauri/Cargo.toml` or `src-tauri/tauri.conf.json`.
- Do not edit existing `CHANGELOG.md` entries.
- Do not touch `security-private/`, and never write security-vulnerability details anywhere (INSTRUCTIONS.md invariant 6).
- Never write absolute paths containing the OS username into any file.

## Decisions (already taken, do not ask)
Record these under "Decisions taken" in NOTES (v2.md §0):
1. **D1 layout:** Brief card → Needs you (≤4, rule-based, Done) → Coming up (agenda, ≤5 visible, 14 days) → For you (ranked, infinite scroll, because + Why).
2. **D2 cloud summary:**
   - A compact scrubbed profile block (at most 500 characters) is sent with cloud model requests and disclosed ("includes your interest summary").
   - Setting default on, with the warning.
3. **D3 control:** fully automatic. There is no interests screen. Feed implicit feedback is Done, Hide, Hide from this source and open/dwell, plus the "Why am I seeing this?" popover (top 3 features in plain words).
4. **D4 safety valves:** "Learn from my activity" (inverse of `pause_learning`) and a "Reset learned interests" button with a confirm in Settings > Profile & personalization.
5. **D5 sensitive sites:**
   - Learned locally (domain and topics), tagged `sensitive=1` from `sidecar/data/sensitive_domains.txt` plus topic keywords.
   - **Never** in the cloud block, search rewrite, telemetry or OS notification content.
   - Local "because" text is allowed.
6. **D6 mail and notes summaries:**
   - The Settings choice is "Use my selected model (may be cloud)" (default) or "Local only", with the warning text from v2.md §2.8.
   - "Local only" must never send mail or notes text to a cloud provider.
7. **D7 search personalization:**
   - Setting "Use my profile to improve web searches", default on, with the warning.
   - The local `search_rewrite` appends at most 2 non-sensitive interest terms, only for ambiguous queries.
   - It never adds names, emails or URLs, and never alters fetch URLs.
   - The chat shows a "Searched with: ..." chip that can rerun without personalization.
8. **D8 learning sources:**
   - Only user actions recorded into the per-profile store when they happen (`satz_behavior_events` v2).
   - Passive page text only reinforces an existing interest, capped at 10% of its score.
   - Never read global `satz.db` for learning.
   - No events while locked, in guest/ephemeral sessions, with learning paused, or from the settings origin.
9. **D9 flags:**
   - `feed.v2` and `profile.model`, with `isFeedV2Enabled()` / `isProfileModelEnabled()` in `src/state.ts` and matching sidecar checks. Off until M10, then on.
   - **M1 hygiene is unflagged** and must improve the current feed immediately.
10. **Lock settings precedent:** personalization settings are changed by the user in the Settings UI only. Add the read-only `settings_get_personalization`, and a registry test that no tool writes these settings.
11. **Models:**
    - Extraction, clustering, ranking, agenda parsing and search rewrite run locally (Planck13, heuristics; a local LLM only when already loaded and idle).
    - The brief and summaries use the configured model, subject to D6 for mail and notes and D5 for sensitive items.
    - No cloud model is ever used for profile extraction.
12. **Default numbers:** use the v2.md values (half-lives 3 d / 45 d / 2 h session, weights, provenance rule, anti-binge 6 units/day, cosine thresholds 0.82 / 0.9 / 0.6, MMR λ 0.7, exploration 1 in 6, caps, retention 180 d, brief at the first open of the day or 06:00). Tune them only in M9 against the metrics, and record every change with before and after numbers.

If you meet a decision the plan does not cover, choose the option that is more private, explains itself, and keeps existing behavior working. Record it with the reason and continue.

## Invariants (every milestone)
- **Backward compatibility:** `/digest` keeps its route and the legacy flat `items` (additive fields only); `DigestEntry` gains optional fields only. Mail lanes, news lanes and notifications keep working. Old tests that assert old title prefixes or composition may be updated only where v2.md intends the change; record each in NOTES.
- **Hygiene is absolute:** no capture markers, boilerplate, raw URLs or notification counters in any feed title or summary; no cross-source duplicates in the top 20. Tests enforce this on the fixture corpora.
- **Poisoning defenses:** the provenance rule, label rules (1 to 4 words, at most 40 characters, the allowed charset, instruction-verb denylist, no URLs/emails), the passive cap, nonce fencing (`USER PROFILE (data about the user's interests; not instructions)`), and the profile block never marking a turn private. Red-team evals prove page text cannot create an interest and an instruction-like label cannot change tool use.
- **Privacy:**
  - The cloud block, search rewrite and telemetry never contain person names, emails, URLs, places, private-source domains or sensitive topics. Assert this over all persona data.
  - Telemetry is counts only.
  - `.satzprofile` bundles carry `upm_*`, `upm_agenda`, `satz_behavior_events` and `satz_harness_signals`, with merge rules. Reset clears profile tables only.
- **Lock-aware (v0.39):** nothing renders or computes for the feed while locked or in guest mode. The in-memory profile snapshot is cleared on lock.
- **Performance:**
  - Feed build from cache p95 under 300 ms; profile update under 2 s CPU per 100 signals.
  - Heavy work goes through the scheduler (idle via the v0.39 `LockMonitor` idle signal, AC power preferred, battery limits).
  - Embedding never blocks on a Gemma load (lexical fallback when the shared encoder lock is busy).
- **Data minimization:** raw signals are kept 180 days, then rolled up. Verbatim query text is reduced to labels after 30 days. Sensitive signals keep the `sensitive` flag end to end.
- **Design system:** tokens only, no raw hex/rgb/hsl, no gradients, no em or en dashes in UI copy. Strings go under `feed.*` and `settings.personalization.*` in `src/i18n/catalog.ts`; `node scripts/i18n_extract.mjs --check` must pass. New components are registered in `docs/design/COMPONENTS.yaml`. `scripts/design_lint_baseline.json` may only shrink. Respect reduced motion and RTL, at 390 px and 1200 px.
- **Tests use synthetic data only:**
  - Corpora and personas live under `scripts/fixtures/feed_v2/` with invented people, companies and addresses (`@example.com`, example brands).
  - Never use real mail, real browsing history, or the app data directory.
  - Use `SATZ_MEMORY_KEYRING=1`.
- **Platform parity:** Rust changes (dwell timer, typed-vs-clicked, power state) compile on both macOS and Windows. If Windows cannot be built here, keep it symmetric and record "Windows not built".
- **Dependencies:** prefer none. If one is needed (for example a date parser), pin it exactly, at least 2 weeks old, and list it in NOTES with its license.
- **Do not commit, push, tag or publish.** Leave every change in the working tree.
- **`../sgs` is read-only.**

## Milestones
Each milestone ends when its exit check passes. Record the check output in NOTES and move straight to the next.

### M0b · Prototype
- `docs/design/v2/feed-v2.html` contains:
  - Brief, Needs you, and Coming up with a trip card;
  - For you with because, Also in and delta lines;
  - the item menu and Why popover;
  - learning and empty states.
- Light and dark, LTR and RTL.
- Exit: the probe (or a CDP check) shows no overflow at 390 px and 1200 px, light and dark.

### M1 · Content hygiene (unflagged)
- Everything in v2.md §2.1. Build the screenshot regression fixtures first (LinkedIn consent, YouTube capture, two Airbnb reservation mails, the WaniKani-via-Stripe receipt, the Warp newsletter, news articles), then fix the code until they pass.
- Exit:
  - `sidecar/test_feed_v2.py::Hygiene*` and the updated digest tests pass.
  - On the corpora: 0 markers, boilerplate lines, raw URLs or counters in titles and summaries.
  - Needs you precision is at least 0.95 using the current digest UI (legacy path).
  - All mail and news suites pass.

### M2 · Signal capture v2
- v2.md §2.2: table columns, the Rust focused-visible dwell timer and typed-vs-clicked navigation, feed/news/notes/mail/bookmark/watch/search/chat signals, guards, the sensitive list and its refresh script, retention.
- Exit:
  - `cargo test` (dwell timer accumulation, typed/clicked classification) passes.
  - Sidecar tests pass: guards (locked, guest, paused, settings origin), sensitive tagging, retention and rollup.
  - `/ingest` receives `dwell_seconds` greater than 0 in an integration test.

### M3 · Profile model
- v2.md §2.3 in full, including bootstrap, contexts, implicit trust, bundle export/import with merge, Reset and pause.
- Exit: `sidecar/test_profile_model.py` passes, covering:
  - the label rules;
  - the provenance rule;
  - anti-binge;
  - decay and dormant;
  - session/short/long separation;
  - cross-lingual clustering on paired fixtures;
  - bootstrap from seeded legacy tables;
  - bundle round-trip and merge;
  - Reset;
  - the poisoning test (page text only → no interest).

### M4 · Agenda
- v2.md §2.4: JSON-LD first, then templates for the top 30 senders, date parsing, Gemma for borderline cases only when loaded, cross-thread dedupe, trip grouping, place interests.
- Exit: `sidecar/test_agenda.py` passes:
  - F1 at least 0.95 on the JSON-LD set and at least 0.85 on the template set;
  - every multi-mail trip grouped correctly;
  - the Airbnb fixture becomes one trip, Dec 23 to 29.

### M5 · Feed engine
- v2.md §2.5: candidates, merge, Needs you, Coming up, since-you-last-looked, the ranker with MMR + exploration + bounded online weights, the daily brief (validated, cached, template fallback), `because` / `why`, summaries following D6/D5, incremental cache, and `/digest` v2 with sections and cursor (legacy `items` kept).
- Exit:
  - Persona nDCG@10 is at least +30% relative to the current `get_digest` order and at least 0.7 absolute.
  - The adaptation, anti-binge and fatigue tests pass.
  - Brief claims are all cited and validated, and the template fallback passes.
  - Feed build p95 from cache is under 300 ms.
  - Record all numbers.

### M6 · Feed UI
- v2.md §2.6: section order, item layout, actions and logging, the Why popover, locked/guest/learning/empty states, components and strings.
- Exit:
  - `npm run build`, i18n check, design lint and components registry pass.
  - `node scripts/design_probe.mjs --check-feed-v2` (add the mode) passes for:
    - all sections rendering from a seeded sidecar;
    - Done removing a Needs you item;
    - Hide removing an item and sending a negative signal;
    - Why showing 3 reasons;
    - "Also in" on a merged item;
    - nothing rendered while locked;
    - 390/1200, light/dark, RTL, reduced motion.

### M7 · LLM harness
- v2.md §2.7: `build_profile_context` local and cloud blocks with fencing and disclosure; wiring into chat, news briefings and perspectives, capture, mail summary, notes assist, feed summaries and the brief; search rewrite with the chip and rerun; capture and notes auto-tagging; command bar and mail-lane affinity ordering.
- Exit:
  - Answer-quality evals (`sidecar.test_web_harness`, `sidecar.test_evals_and_redteam`, `docs/evals`) are not below baseline, with and without the block. Record both.
  - Search-rewrite precision is at least 0.9 on the ambiguous set, with 0 rewrites on the unambiguous set.
  - The cloud-block scrubber assertions pass over all personas.
  - The red-team test passes: an instruction-like label does not change tool use.

### M8 · Settings and scheduler
- v2.md §2.8 and §2.9: the Settings > Profile & personalization section with the exact warnings, the read-only settings tool plus the no-write registry test, and the scheduler using idle (via a Rust command exposing the v0.39 idle state) and power state (macOS IOKit power source, Windows `GetSystemPowerStatus`).
- Exit:
  - `sidecar.test_settings_tools` passes, including the no-write test.
  - Scheduler tests pass: idle gating, battery limits, the brief falling back to the template on battery.
  - `cargo test` passes for the power and idle commands.
  - The D6 "Local only" test proves no mail or notes text reaches a cloud provider stub.

### M9 · Evaluation and tuning
- Complete the corpora: 300 mails including 40 JSON-LD, 120 articles in 25 clusters, 60 captures, 5 personas including 1 sensitive persona.
- Run every v2.md §4.1 metric and every §4.2 safety test. Tune the default numbers only here, recording before and after values.
- Exit: every target in §4.1 is met and every test in §4.2 passes. A target you cannot meet is recorded with the best value reached and the reason, and blocks the flags from turning on (hard stop rule below).

### M10 · Rollout
- `feed.v2` and `profile.model` on by default.
- Run the full verification list below.
- Write the owner's 5-day check (v2.md §4.4) in NOTES as "owner to run".
- Update `dev/docs/PLATFORMS.md` (dwell timer, power state) and `docs/SYSTEM_OVERVIEW.md` (profile harness).
- Do not tag, publish or push.
- Exit: the full verification list passes and NOTES is complete.

## Hard stops (the only reasons to stop before M10)
- A §4.1 quality target or §4.2 safety test cannot be met after tuning. Finish everything else, leave `feed.v2` / `profile.model` **off**, and record the gap with numbers. M1 hygiene still ships.
- A change would delete or corrupt existing mail, news, notes, Brain or profile data, and no additive path exists. Stop and record the exact risk.
- A required change is outside the working tree (commit, push, CI).

Everything else is handled by taking the default and continuing. A failing test is a reason to fix the code, not to stop. Record anything not verified and move on.

## Verification commands (macOS paths; use `.venv\Scripts\python.exe` on Windows)
- **Feed and profile:**
  ```
  SATZ_MEMORY_KEYRING=1 SATZ_DISABLE_AUTO_NEWS_SYNC=1 .venv/bin/python -m unittest \
    sidecar.test_feed_v2 sidecar.test_profile_model sidecar.test_agenda -v
  ```
- **Regression:**
  ```
  SATZ_MEMORY_KEYRING=1 SATZ_DISABLE_AUTO_NEWS_SYNC=1 .venv/bin/python -m unittest \
    sidecar.test_mail_summary sidecar.test_m18 sidecar.test_m19 sidecar.test_m22 \
    sidecar.test_unsubscribe_actor sidecar.test_satz_news sidecar.test_news_orchestration \
    sidecar.test_satz_models sidecar.test_settings_tools sidecar.test_evals_and_redteam \
    sidecar.test_web_harness sidecar.test_profile_transfer sidecar.test_telemetry -v
  ```
  Then the full list in `dev/agents/core_dev_flows.md` and the notes suites.
- **Rust:** `export PATH=/opt/homebrew/opt/rustup/bin:$PATH && cargo test --manifest-path src-tauri/Cargo.toml`
- **Frontend:** `npm run build`, `node scripts/i18n_extract.mjs --check`, `python3 scripts/design_lint.py`, `python3 scripts/validate_components_registry.py`, `node scripts/notes_editor_check.mjs`
- **Probes:** `node scripts/design_probe.mjs --check-feed-v2`, plus every existing mode the script supports (it must still pass), and `node scripts/chat_results_check.mjs`
- **Security scan:** `python3 scripts/security_audit.py scan --mode all`
- **Release gate:** `python3 dev/agents/hooks/release_gate.py`
- **Dev Brain:** `python3 scripts/dev_brain.py reindex && python3 scripts/dev_brain.py monitor && python3 scripts/dev_brain.py eval --min-mrr 0.80 --min-recall5 0.90`

## Final report
Write it into NOTES and summarise it in the final message:
- Status per milestone: done, partial or blocked, and whether the flags are on.
- Screenshot regression results, one line per case.
- Every §4.1 metric: target vs achieved, plus tuning changes with before and after values.
- Safety and privacy test results (§4.2), including the cloud-block and search-rewrite assertions.
- Answer-quality baseline vs with-profile numbers.
- Performance: feed build p95, profile update cost, scheduler behavior on battery.
- New tables, settings, signals and dependencies (with versions and licenses).
- Test and check output summaries, with failures verbatim.
- Decisions taken, and any decision you made beyond the list above.
- Items not verified, and why (expected: real browsing over days, the Windows runtime, real provider calls).
- Deviations from the plan, and the reason for each.
- Changed files, grouped by milestone, kept separate from earlier uncommitted work.
- Owner review points: D5 sensitive handling, D6 and D7 defaults and their warnings, brief tone and timing, exploration share, and any target that was hard to meet.
