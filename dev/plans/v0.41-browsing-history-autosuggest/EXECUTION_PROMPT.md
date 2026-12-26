# Execution prompt: Browsing History & Autosuggest v0.41 (for Antigravity / Gemini / Claude Code), autonomous

> Owner note: start this run only when no other agent run is editing the tree. It can run before or after v0.42 (onboarding refresh); M9 covers both orders.

Implement `dev/plans/v0.41-browsing-history-autosuggest/v1.md` from M0 to M10 in one run. Do not ask questions and do not wait for approval at any point. Where the plan leaves a choice open, use the decisions below, record them, and continue.

Create `dev/versions/NOTES_v0.41.md` at the start and keep it current. It holds:
- decisions taken;
- exit-check output per milestone;
- every v1.md §4.1 metric against its target;
- performance numbers;
- findings;
- items not verified;
- deviations;
- changed files.

Update `dev/plans/v0.41-browsing-history-autosuggest/tasks.md` as each item lands. Mark an item done only after its check has run and you have seen the output.

## Read first
1. `dev/plans/v0.41-browsing-history-autosuggest/v1.md`, all of it. Its §1.1 table gives the line references. Where the plan and the code disagree, the code is right: record the difference in NOTES and follow the code.
2. `dev/agents/INSTRUCTIONS.md` (all invariants, including 6 and 7), `dev/agents/core_dev_flows.md`, and these skills:
   - `satz-profile-portable-state`
   - `satz-cross-platform-shell`
   - `satz-ui-design-i18n`
   - `satz-privacy-telemetry`
   - `satz-tools-safety-boundary`
   - `satz-eval-auditor`
3. `dev/plans/v0.39-locked-state/v1.md` and `dev/versions/NOTES_v0.39.md` (lock, guest, ephemeral, `LockMonitor` idle). Then `dev/plans/v0.40-profile-harness-unified-feed/v2.md` §2.2 and `dev/versions/NOTES_v0.40.md` (behavior events, sensitive tagging, scheduler). Then `dev/versions/NOTES_v0.36.md` (safe fetch, private taint, confirm gates).
4. `dev/docs/ONBOARDING.md` (step ids for M9).
5. Existing code:
   - **Rust:**
     - `src-tauri/src/db.rs`: `history_log`, `record_tab_navigation_or_title`, `open_tab_with_kind`, the `tabs.is_open` close path, `list_conversations_scoped`.
     - `src-tauri/src/webview_manager.rs`: `build_tab_webview_builder`, `.on_page_load`, `.on_document_title_changed`, dwell tracker, `post_dwell_ingest`, incognito handling.
     - `src-tauri/src/lib.rs` (`navigate_tab`).
   - **Sidecar:**
     - `sidecar/satz_models.py`: `_init_satz_tables_on_conn`, `ingest_page`, `satz_favicons`, `/behavior/log`.
     - `sidecar/satz_skills.py`: `can_learn_signal`, `log_event`, retention.
     - `sidecar/satz_sensitive.py`, `sidecar/satz_scrubber.py`, `sidecar/satz_safe_fetch.py`, `sidecar/satz_profile_bundle.py`, `sidecar/satz_tools/settings_notifications.py`, `sidecar/satz_tools/settings_staging.py`.
   - **Frontend:**
     - `src/state.ts`: `normalizeUrl`, `classifyStartInput`, `rankCommandBarRoutes`, `buildSiteSearchUrl`, `settingsAccordionOpen`.
     - `src/start.ts`: `renderRoutesListHtml`, `renderBigBarHtml`, `renderCommandBarOverlay`, `bindBigBarEvents`.
     - `src/tabs.ts`: address input, `syncWebviewsNow`.
     - `src/main.ts`: `onNavigateAddress`, `handleExecuteCommandRoute`, `handleStartSubmission`, `handleTabPageEvent`.
     - `src/mail.ts`: compose suggest debounce and keyboard handling.
     - `src/keys.ts`, `src/knowledge.ts` (Settings accordion), `src/lock.ts` (`enterLockedState`).
6. Run `python3 scripts/dev_brain.py search "history autosuggest command bar address bar" --neighbors` and read what it returns.

## The working tree may not be clean
Build on top of whatever is there:
- Never revert, stash, reset, checkout or reformat existing changes.
- Do not change version numbers in `package.json`, `src-tauri/Cargo.toml` or `src-tauri/tauri.conf.json`.
- Do not edit existing `CHANGELOG.md` entries.
- Do not touch `security-private/`, and never write security-vulnerability details anywhere (INSTRUCTIONS.md invariant 6).
- Never write absolute paths containing the OS username into any file.

## Decisions (already taken, do not ask)
Record these under "Decisions taken" in NOTES (v1.md §6):
1. **D1 store:**
   - Per-profile `hist_*` tables in `planck_store.sqlite`, created in `_init_satz_tables_on_conn`.
   - `history_log` in `satz.db` keeps its schema and role. Only its ephemeral writes are removed.
2. **D2 retention:** 90 days by default; options 30, 90, 365 and Forever. It does not follow the 30-day behavior-event reduction.
3. **D3 learning independence:** `hist_*` is never read by the v0.40 profile model or the feed. Pause learning does not stop history.
4. **D4 address dropdown:**
   - It opens only after typing.
   - While open, the native page is hidden under an in-memory snapshot from `capture_tab_snapshot`, falling back to the `--ground` background.
5. **D5 sensitive sites:** stored locally, never inline-completed, suggested only on a match of 4 or more characters while `history.hide_sensitive` is on (the default).
6. **D6 remote suggestions and engine:**
   - `search.remote_suggest` is off by default and shows a warning when turned on.
   - `search.engine` defaults to DuckDuckGo, so the current URLs are unchanged.
7. **D7 chat:**
   - `settings_get_history_settings` (read).
   - `history_search` (read, marks the turn private, nonce-fenced results).
   - `settings_prepare_clear_history` (confirm gate).
   - No tool writes `history.*` or `search.*` settings; add a registry test.
8. **D8 import:**
   - Explicit per source.
   - Copy the file to temp, open it read-only and immutable, delete the copy.
   - Safari falls back to a file picker. Never request Full Disk Access programmatically.
9. **D9 at rest:** plaintext profile SQLite, like the other profile stores. Record it in NOTES as an owner review point.
10. **D10 flag:**
    - `history.v1` (`isHistoryV1Enabled()` in `src/state.ts`, with a matching sidecar check). Recording and UI both sit behind it.
    - It is off until M10, then on.
11. **D11 numbers:** use the v1.md values:
    - frecency buckets and bonuses;
    - suggestion caps (Top hit 1, queries 3, pages 4, address 8);
    - 40 ms debounce;
    - 1.5 s SPA debounce;
    - 2 s title debounce;
    - 50 closed tabs;
    - remote suggest 150 ms and a 10 min cache.

    Tune them only in M10 against the replay benchmark, and record every change with before and after numbers.

If you meet a decision the plan does not cover, choose the option that is more private, explains itself, and keeps existing behavior working. Record it with the reason and continue.

## Invariants (every milestone)
- **Backward compatibility:**
  - `ConversationDetail.history`, `/behavior/log`, and the existing command-bar route kinds and their order keep working.
  - `normalizeUrl` output is unchanged for the default engine.
  - Old tests change only where v1.md intends it; record each change in NOTES.
- **Guards are absolute.** No history row is written, and no suggestion is served:
  - while locked;
  - with no unlocked profile;
  - in a guest session;
  - for an ephemeral conversation or a private webview;
  - from the settings or news_settings origin;
  - with `history.enabled=0`.

  Test every case in the sidecar, and in Rust where Rust decides.
- **Privacy:**
  - Telemetry is counts only: no URL, host, title or query text. Assert this over every payload produced in the suite.
  - History reaches a cloud model only through `history_search` with the private taint and the existing confirm.
  - Remote suggestions go only through `satz_safe_fetch`, never send cookies or credentials, and respect every exclusion in v1.md §2.5.
  - `.satzprofile` bundles carry `hist_*` with the merge rules.
  - The legacy bootstrap runs only with exactly one profile.
- **Lock-aware (v0.39):**
  - Nothing renders while locked.
  - `enterLockedState` clears the suggestion snapshot cache, the address snapshot image and the remote-suggest cache.
- **Performance:** v1.md §4.1 targets.
  - Recording never blocks navigation: Rust posts fire-and-forget with a short timeout.
  - Heavy passes (frecency recompute, retention, import) run through the v0.40 scheduler on idle.
- **Design system:**
  - Tokens only: no raw hex, rgb or hsl, no gradients, no em or en dashes in UI copy.
  - Strings go under `history.*`, `suggest.*`, `settings.history.*` and `search.*` in `src/i18n/catalog.ts`, and `node scripts/i18n_extract.mjs --check` must pass.
  - Register `molecule.suggest_listbox` and the History view in `docs/design/COMPONENTS.yaml`.
  - `scripts/design_lint_baseline.json` may only shrink.
  - Respect reduced motion and RTL, at 390 px and 1200 px.
  - The comboboxes follow the ARIA combobox pattern.
- **Tests use synthetic data only.**
  - Fixture browser databases (Chromium `History`, Firefox `places.sqlite`, Safari `History.db`) are generated by a script under `scripts/fixtures/history_v1/`, with invented URLs and titles.
  - Never read the real browser profiles or the app data directory in tests.
  - Use `SATZ_MEMORY_KEYRING=1`.
- **Platform parity:**
  - Rust changes compile on both macOS and Windows: `nav_source`, the SPA observers, `capture_tab_snapshot`, the ephemeral fix.
  - If Windows cannot be built here, keep it symmetric and record "Windows not built".
- **Dependencies:** prefer none, since SQLite FTS5 is already used (`satz_contacts.py`, `satz_mail.py`). If one is needed, pin it exactly, at least 2 weeks old, and list it in NOTES with its license.
- **Do not commit, push, tag or publish.** Leave every change in the working tree.
- **`../sgs` is read-only.**

## Milestones
Each milestone ends when its exit check (v1.md §3) passes. Record the check output in NOTES and move straight to the next.

- **M0 · Prototype:** `docs/design/v2/history-autosuggest-v1.html`, covering every surface in v1.md §2.6 and every empty, guest and locked state.
- **M1 · Store and recording:** v1.md §2.1 and §2.2, except SPA. Include the retention pass and the `history_log` ephemeral fix.
- **M2 · Transitions and SPA:** v1.md §2.2 items 3 to 5.
- **M3 · Suggest engine:**
  - v1.md §2.3 and §2.4.
  - Build the replay benchmark fixtures first, then the engine, then report every §4.1 suggestion metric.
- **M4 · Command bar and start bar:** v1.md §2.6, command bar part. Add the `--check-history-suggest` mode to `scripts/design_probe.mjs`.
- **M5 · Address bar:** v1.md §2.6, address bar part, including `capture_tab_snapshot` on both platforms. Extend the probe with an address mode.
- **M6 · History view and controls:** v1.md §2.6 History view and Settings, and §2.7 tools.
- **M7 · Import and portability:** v1.md §2.8.
- **M8 · Search engine and remote suggestions:** v1.md §2.5.
- **M9 · Onboarding impact:**
  - Implement v1.md §5 "Onboarding impact" exactly.
  - **If v0.42 has shipped** (`ob.privacy` exists in `src/onboarding.ts`): add the history row to `ob.privacy`, the history option to `ob.import`, and the `ob.checklist` item, then extend `--check-onboarding`.
  - **If v0.42 has not shipped:** add the settings and i18n keys those rows need, and update `dev/docs/ONBOARDING.md` (the `ob.privacy`, `ob.import` and `ob.checklist` rows, and the history feature row) so that v0.42 picks them up. Record which path you took.
  - Exit: `python3 dev/agents/hooks/plan_onboarding_check.py --all` passes, and either the onboarding probe passes or the surface map rows are updated.
- **M10 · Eval and rollout:**
  - Run every §4.1 metric and §4.2 test, tuning only the D11 numbers. Then turn `history.v1` on.
  - Update `dev/docs/PLATFORMS.md` (SPA observers, snapshot, browser profile paths), `dev/docs/SYSTEM_OVERVIEW.md` (history store) and `dev/docs/ONBOARDING.md`.
  - Write the owner checks (v1.md §4.4) in NOTES as "owner to run".
  - Do not tag, publish or push.

## Hard stops (the only reasons to stop before M10)
- **Quality or safety target not met:** a §4.1 target or §4.2 test cannot be met after tuning.
  - Finish everything else, leave `history.v1` **off**, and record the gap with numbers.
  - A §4.2 privacy or guard failure always blocks the flag.
- **Data at risk:** a change would delete or corrupt existing conversations, bookmarks, behavior events or profile data, and no additive path exists. Stop and record the exact risk.
- **Outside the working tree:** a required change is outside it (commit, push, CI).

Everything else is handled by taking the default and continuing. A failing test is a reason to fix the code, not to stop. Record anything not verified and move on.

## Verification commands (macOS paths; use `.venv\Scripts\python.exe` on Windows)
- **History:**
  ```
  SATZ_MEMORY_KEYRING=1 SATZ_DISABLE_AUTO_NEWS_SYNC=1 .venv/bin/python -m unittest \
    sidecar.test_history sidecar.test_history_import -v
  ```
- **Regression:**
  ```
  SATZ_MEMORY_KEYRING=1 SATZ_DISABLE_AUTO_NEWS_SYNC=1 .venv/bin/python -m unittest \
    sidecar.test_settings_tools sidecar.test_profile_transfer sidecar.test_telemetry \
    sidecar.test_evals_and_redteam sidecar.test_web_harness sidecar.test_satz_models \
    sidecar.test_feed_v2 sidecar.test_profile_model sidecar.test_dev_brain -v
  ```
  Then the full list in `dev/agents/core_dev_flows.md`.
- **Rust:** `export PATH=/opt/homebrew/opt/rustup/bin:$PATH && cargo test --manifest-path src-tauri/Cargo.toml`
- **Frontend:** `npm run build`, `node scripts/i18n_extract.mjs --check`, `python3 scripts/design_lint.py`, `python3 scripts/validate_components_registry.py`
- **Probes:** `node scripts/design_probe.mjs --check-history-suggest`, plus every existing mode the script supports (it must still pass), including `--check-lock-screen` and `--check-feed-v2`.
- **Onboarding gate:** `python3 dev/agents/hooks/plan_onboarding_check.py --all`
- **Security scan:** `python3 scripts/security_audit.py scan --mode all`
- **Release gate:** `python3 dev/agents/hooks/release_gate.py`
- **Dev Brain:** `python3 scripts/dev_brain.py reindex && python3 scripts/dev_brain.py monitor && python3 scripts/dev_brain.py eval --min-mrr 0.80 --min-recall5 0.90`

## Final report
Write it into NOTES and summarise it in the final message:
- **Status:** done, partial or blocked per milestone, and whether `history.v1` is on.
- **Quality:** every §4.1 metric, target against achieved, plus tuning changes with before and after values.
- **Safety and privacy (§4.2):** guard matrix, telemetry assertion, cloud taint, remote-suggest exclusions, lock clearing, import read-only proof.
- **Performance:** `/history/visit` p95, `took_ms` p95 at 100k URLs, keystroke-to-render p95, and import throughput.
- **Additions:** new tables, endpoints, settings, Tauri commands and dependencies (with versions and licenses).
- **Onboarding:** which M9 path was taken, and the rows or screens changed.
- **Checks:** test and check output summaries, with failures verbatim.
- **Decisions:** the decisions taken, and any decision beyond the list above.
- **Not verified:** each item and why (expected: real multi-day browsing, the Windows runtime, real Safari Full Disk Access, real remote suggest endpoints).
- **Deviations** from the plan, with the reason for each.
- **Changed files:** grouped by milestone, kept separate from earlier uncommitted work.
- **Owner review points:** D5 sensitive handling, and whether `ask` requests belong in the address bar. (D2, D4 and D9 were confirmed by the owner on 2026-12-25.)
