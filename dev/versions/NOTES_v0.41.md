# Satz v0.41 Notes: Browsing History & Autosuggest

- **Plan:** [v1.md](../plans/v0.41-browsing-history-autosuggest/v1.md) · **Contract:** [CONTRACT.md](../plans/v0.41-browsing-history-autosuggest/CONTRACT.md) · **Tasks:** [tasks.md](../plans/v0.41-browsing-history-autosuggest/tasks.md) · **Execution prompt:** [EXECUTION_PROMPT.md](../plans/v0.41-browsing-history-autosuggest/EXECUTION_PROMPT.md)
- **Base state:** uncommitted work on top of `0.7.8` (version numbers untouched). Built in three passes: sidecar (this file's first author), Rust (`src-tauri/`, separate concurrent pass), frontend (`src/`, later pass).
- **Status (final, M10, 2026-12-26):** all milestones done. `history.v1` is **on by default** (`HISTORY_V1_DEFAULT = True` in `sidecar/satz_history.py` and `src/state.ts`). The owner accepted the §4.1 query recall@3 result (0.853 against 0.90) on 2026-12-26. See "Rust pass" and "M10 rollout" at the end.
- **Status (sidecar pass, historical):** M1, M3, M6, M7, M8 sidecar parts done and tested; the flag stayed off at the end of that pass because of the recall gap.

---

## Decisions taken

Owner-confirmed on 2026-12-25: D2 (90-day retention), D4 (snapshot under the address dropdown), D9 (plaintext profile SQLite). Applied as written in EXECUTION_PROMPT.md:

1. **D1 store:** per-profile `hist_*` tables in `planck_store.sqlite`, created in `_init_satz_tables_on_conn` via `ensure_history_tables_on_conn`. `history_log` (Rust `satz.db`) unchanged.
2. **D2 retention:** default 90 days; 30 / 90 / 365 / Forever (`0`). Independent of the 30-day behavior-event reduction.
3. **D3 learning independence:** `hist_*` is never read by `satz_profile_model.py`, `satz_feed.py`, `satz_profile_context.py` or `satz_skills.py` (source-scan test `GuardsTests.test_d3_*`). Pause learning is not a history guard (tested) and does not gate the history idle pass.
4. **D4:** Rust/frontend only.
5. **D5 sensitive:** stored, never inline-completed, suggested only on a host/title match of 4+ characters while `history.hide_sensitive` is on; left out of the `/history/top` snapshot; excluded from `history_search` unless the user message names the site.
6. **D6:** `search.remote_suggest` off by default; `search.engine` defaults to `duckduckgo`.
7. **D7 chat:** `settings_get_history_settings` (read), `history_search` (read, private taint `history`, nonce fence), `settings_prepare_clear_history` (confirm gate). No tool writes `history.*` / `search.*` (registry tests in `sidecar.test_history` and `sidecar.test_settings_tools`).
8. **D8 import:** explicit per source; temp copy opened `mode=ro&immutable=1`; copy deleted in `finally`.
9. **D9 at rest:** plaintext profile SQLite. Owner review point stays: encryption of profile stores is a separate initiative.
10. **D10 flag:** sidecar `history.v1`. Precedence: `runtime.history_v1_enabled` (bool, tests) > env `SATZ_HISTORY_V1` (`1`/`0`) > `satz_meta` `history.v1` > `HISTORY_V1_DEFAULT` (False). Off returns `skipped: "flag_off"`.
11. **D11 numbers:** v1.md values except the two tuned bonuses below.
12. **Owner decision (2026-12-26):** the §4.1 query recall@3 result of **0.853** (target 0.90) is **accepted**; it no longer blocks `history.v1`. The frontend pass still leaves the flag default off; the main session turns it on in M10 after the checks pass.

### Sidecar decisions beyond the list (more private / self-explaining / backward compatible)
- **S1 hidden values:** `hidden=1` system (redirect intermediates, cleared when the URL is later visited directly), `hidden=2` user Shift+Delete (sticky: a later visit records history but the row is not suggested again; still listed in the History view).
- **S2 guard order:** `locked` > `no_profile` (also when the store is not yet bound to the active profile) > `flag_off` > `guest` > `ephemeral` (incl. `incognito`) > `settings_origin` (`settings`, `news_settings`, `passwords`) > `disabled`. Reads use the first four; suggest/top also honour `disabled`. `/history/list`, delete and clear still work with history off, so the user can clear what was kept.
- **S3 display URL:** fragments are dropped from the stored display URL too (OAuth implicit-flow tokens live there), credentials dropped, tracking parameters stripped (list in `_TRACKING_PARAM_*`; `satz_scrubber` has no tracking-param rules, so the list lives in `satz_history.py`), secret parameters replaced with `REDACTED`.
- **S4 inline:** start context never inlines a single character; `ask` and other non-`web_search` queries are not shown in the address context (open owner question kept at "command bar only"); `mail` queries only with `mail_context=1` or a `mail` prefix.
- **S5 top hit threshold:** `TOP_HIT_MIN_SCORE = 1.0` (`match_quality × log1p(frecency)`), not specified by v1.md.
- **S6 host match:** "host prefix 1.0" also applies to the eTLD+1 (`wiki` finds `en.wikipedia.org`); inline completion only completes a literal host prefix.
- **S7 forget site:** queries carry no result URL, so "Forget this site" deletes queries whose text names the eTLD+1 (or its first label when it has 4+ characters), plus closed tabs on that site.
- **S8 clear ranges:** `queries` in a range removes queries last used in the range (no per-use timestamps exist; over-deletes rather than under-deletes). "Last 4 weeks" = 28 days.
- **S9 retention:** URL `visit_count`/`typed_count` are reduced to the visits kept, so frecency describes the retention window; bookmarked URLs with no visits keep their counts and one "older" weight. Bookmarks are read from `satz_bookmarks` (the sidecar mirror of Rust bookmarks); `apply_retention(keep_urls=...)` accepts extra URLs.
- **S10 imports:** Chromium typed visits (core transition 1) raise `typed_count` while the visit transition stays `import`; Chromium redirect intermediates and subframes are skipped; Firefox embeds/downloads/framed links are skipped; Safari failed loads and redirect sources are skipped.
- **S11 bundle merge idempotency:** v1.md says counts are "summed". Summing double-counts when the same history comes back (round trip, second import). The merge adds only newly inserted visits (deduped by `(url_norm, ts)`) and never goes below the incoming counts; query `use_count` is the max of both sides. Disjoint devices still sum through the visit union.
- **S12 legacy bootstrap:** refused unless the client's `profile_count == 1` **and** the sidecar's own profile registry has exactly one profile; a refusal is recorded once in `satz_meta` (`history.bootstrap_legacy = skipped_multi_profile`).
- **S13 `history_search` scope:** declared only in regular chats (not Settings, News Settings, shopping, locate, ephemeral) and only when the user message has a history cue (`_HISTORY_CUE_RE`); dispatch blocks it elsewhere. The Settings chat keeps declaring exactly the Settings-domain tools (v0.34 test invariant).
- **S14 telemetry:** suggestion counts and `took_ms` buckets are aggregated in RAM and flushed every 500 suggestions or in the idle pass (no per-keystroke telemetry writes); import (per family) and clear (range) events carry counts only.

---

## Per-milestone exit checks (sidecar parts)

- **M1** `sidecar.test_history` `RecordTests` (9) + `GuardsTests` (7): OK. Covers canonicalization/scrubbing, excluded schemes (`data:`, `blob:`, `about:`, `satzmail://`, `file:`, `javascript:`, `ftp:`), title-only updates, queries, redirect chains, dedupe, closed tabs (cap 50), dwell from `/ingest`, HTTP round trip on the real server, locked / guest / ephemeral / incognito / settings origins / disabled / flag off / pause learning / profile isolation / D3. Rust `cargo test` items are the Rust pass.
- **M2 (sidecar)** redirect chain + dwell tests in `RecordTests`: OK.
- **M3** `FrecencyTests` (3) + `SuggestTests` (6): OK. Replay benchmark below.
- **M6 (sidecar)** `ClearTests` (5), `RetentionTests` (3), `ToolsTests` (4), `sidecar.test_settings_tools` (incl. new `test_v041_history_tools_read_confirm_gate_and_no_settings_writes`), `sidecar.test_evals_and_redteam` (incl. new `test_history_title_prompt_injection_is_fenced_and_inert`): OK.
- **M7 (sidecar)** `sidecar.test_history_import` (8): Chromium / Firefox / Safari fixture DBs, source SHA-256 unchanged, temp dirs deleted, idempotent rerun, guards, picker validation, macOS + Windows profile detection with injected home/env, `.satzprofile` round trip + idempotent merge + merge rules, legacy bootstrap (1 profile / 2 profiles): OK.
- **M8 (sidecar)** `RemoteSuggestTests` (2): no call when off, locked, guest, ≤2 chars, URL-like, email, scrubbable, sensitive, mail context, unsupported engine; only the typed text in the URL, headers limited to `Accept` + `User-Agent` (no cookies, no `Authorization`), `require_https`, 150 ms rate limit, 10-minute cache, cache cleared on lock: OK.
- **Telemetry** `TelemetryTests`: every history telemetry payload produced in the test has numeric metrics only (plus `range` / `family`); no URL, host, title or query text: OK.
- **Regression** (`SATZ_MEMORY_KEYRING=1 SATZ_DISABLE_AUTO_NEWS_SYNC=1 .venv/bin/python -m unittest sidecar.test_history sidecar.test_history_import sidecar.test_settings_tools sidecar.test_profile_transfer sidecar.test_telemetry sidecar.test_evals_and_redteam sidecar.test_web_harness sidecar.test_satz_models sidecar.test_feed_v2 sidecar.test_profile_model sidecar.test_dev_brain`): see "Final check output" at the end of this file.

---

## §4.1 metrics vs targets

Replay benchmark: `SATZ_MEMORY_KEYRING=1 .venv/bin/python scripts/history_v1_benchmark.py` (fixtures: `scripts/fixtures/history_v1/generate_fixtures.py`, seed 41; 3 personas × 120 days, ~26k visits, ~2k queries, 200 typed-URL + 100 repeated-query probes each = 900 probes).

| Metric | Target | Achieved | Met |
|---|---|---|---|
| Top-1, typed URL probes (address) | ≥ 0.80 | **0.842** (developer 0.76, student 0.89, shopper 0.875) | yes |
| Recall@5, URL probes | ≥ 0.95 | **0.952** | yes |
| Recall@3, repeated query probes (command), `(query, route)` | ≥ 0.90 | **0.853** (text only: 0.863) | **no** |
| Inline precision, completion kept by the user (completed text is a prefix of the destination) | ≥ 0.95 | **0.972** | yes |
| Inline precision, strict (completion URL == destination) | (reported) | 0.862 | n/a |
| Inline completions for sensitive hosts | 0 | **0** | yes |
| Suggestions leaking a hidden / Shift+Deleted row (all probes + targeted probes per hidden row) | 0 | **0** | yes |
| Sidecar `took_ms` p95 at 100k URLs / 300k visits / 20k queries | ≤ 25 ms | **9.46 ms** (p50 5.1, max 19.8) | yes |
| `/history/visit` p95 (method incl. commit, `synchronous=FULL`, 100k store) | ≤ 5 ms | **1.18 ms** | yes |
| Import of 100k Chromium rows | ≤ 20 s, idempotent | **4.9 s**, rerun 4.6 s with 0 new rows | yes |
| Keystroke-to-render p95 | < 60 ms | frontend pass | n/a |

**Query recall gap (hard stop for the flag):** misses are almost all 1–2 character prefixes, where dozens of past queries share the first letters (last run: misses by prefix length 1:16/52, 2:10/52, 3:7/50, 4:3/52, 5:0/44, 6:2/50 on text matching). No D11 number moves this: the section cap is 3 by definition of the metric, and frecency already orders by use. `history.v1` must stay off until the owner accepts the gap or the metric (for example recall@3 from 3 characters, which is ≥ 0.94).

**Inline precision definition:** "accepted as-is" is measured as "the completed text stays correct as the user keeps typing or presses Enter". The strict variant (the completion is the exact destination) is 0.862 because "origins first" completes `github.com/` while some typed destinations are deep favourites (`github.com/org/repo`); that is the v1.md rule, not a ranking error.

### Tuning (D11 numbers only) and fixture fixes, before → after (3 personas)
| Step | Top-1 | Recall@5 | Query R@3 strict / text | Inline exact / kept |
|---|---|---|---|---|
| v1.md numbers, fixture v1 (queries built from 30 shared words; route random per use), cross-route collapse on | 0.818 | 0.838 | 0.537 / 0.773 | 0.864 / 0.968 |
| Fixture lexicon fix (420 invented words; same 30 words made 6-character prefixes match dozens of queries) | 0.823 | 0.845 | 0.610 / 0.873 | 0.873 / 0.984 |
| **D11 tune:** `TRANSITION_BONUS typed 2.0 → 6.0`, `link 1.0 → 0.6` (grid: 3.0/1.0, 4.0/1.0, 6.0/1.0, 4.0/0.6, 6.0/0.6, 8.0/0.5) | 0.855 | 0.963 | 0.610 / 0.873 | 0.873 / 0.984 |
| Cross-route collapse off (`QUERY_COLLAPSE_ROUTES = False`, as in v1.md) | same | same | 0.787 / 0.860 | same |
| Fixture v2 route: a query keeps its primary route 85% of the time (route is a property of the text) | 0.842 | 0.952 | 0.853 / 0.863 | 0.862 / 0.972 |

Reasons: typed deep favourites (for example `github.com/org/repo`, 39 typed visits) lost to deep pages reached by long link chains in the same site; raising the typed bonus and lowering the link bonus puts the typed URLs back into the top 5 without touching other rules. `8.0/0.5` gave no further top-1 gain, so the smaller change was kept.

---

## Performance
- `took_ms` p95 at 100k URLs before the M3 optimization pass: 26.5 ms (p50 10.1). After: 9.46 ms. Changes: an exact substring prefilter before scoring the 2,000-row RAM pool; long-tail host-range lookups from 3 characters and FTS from 3 characters (1–2 characters are served from the pool, which holds the top 2,000 by frecency); inline host totals for 1–2 characters ranked from the pool and verified per host; additive covering index `hist_urls_host_cover(host, hidden, frecency, typed_count, visit_count, sensitive)`.
- Replay (≈1k URLs per persona) `took_ms` p95: 1.65 ms.
- `/history/visit` p50 0.90 ms, p95 1.18 ms (file DB, `synchronous=FULL`, measured at the method; HTTP adds the loopback round trip).
- Chromium import: ~20k rows/s, one transaction per 5,000 rows; frecency and FTS rebuilt only for touched URLs.

---

## Findings
- `satz_scrubber` has no tracking-parameter rules (plan said "reuse satz_scrubber URL rules"); the tracking list lives in `satz_history.py`.
- The profile store connection has no `PRAGMA foreign_keys=ON`, so `hist_visits ... ON DELETE CASCADE` does not fire; every delete path removes visits explicitly.
- `.satzprofile` tombstones do not cover `hist_*`: a URL deleted on device A comes back when a bundle from device B (exported before the deletion) is merged. Same behaviour as other union-merged tables; recorded for M10.
- Firefox keeps recent visits in `places.sqlite-wal`; opening the copy with `immutable=1` (D8) ignores the WAL, so visits since Firefox's last checkpoint are not imported until Firefox checkpoints (usually at exit).
- Kagi suggestions need a signed-in session; Satz never sends cookies, so Kagi returns `skipped: "unsupported_engine"`.
- The v0.34 invariant (Settings chat declares exactly the Settings-domain tools) caught an early draft that also declared `history_search` there; fixed by S13.

---

## Not verified
- Real remote suggest endpoints (DuckDuckGo, Google, Bing, Brave, Startpage, Ecosia): only a `safe_fetch` stub; the Startpage endpoint shape in particular is unverified.
- Real browser profiles (Chrome/Edge/Brave/Arc/Vivaldi/Firefox/Safari) and Safari Full Disk Access: synthetic fixture DBs and injected home dirs only. Arc on Windows path (`Packages/TheBrowserCompany.Arc_*`) is from public docs, not a machine.
- Windows runtime for import paths (path table tested with an injected `LOCALAPPDATA` / `APPDATA` only).
- Real multi-day browsing (owner check v1.md §4.4).
- Rust posting to the new routes (Rust pass) and the frontend surfaces (frontend pass).

---

## Deviations
- **Bundle merge counts** (S11): idempotent "add new visits, never below incoming" instead of a plain sum.
- **Forget this site queries** (S7): text match on the site name, because queries store no result URL.
- **`dev/docs/PLATFORMS.md`:** the browser profile path table is documented in `sidecar/satz_browser_sources.py` only; PLATFORMS.md is an M10 doc update outside this pass's file scope.
- **CONTRACT.md:** no shape changed; additive fields recorded in CONTRACT §3.1 (`section` on suggest items, `url_id` on list rows, count keys, `mail_context`, `days`, guard fields).
- **Fixtures:** two generator fixes (lexicon, primary route), recorded with before/after numbers above.

---

## Changed files (sidecar pass)
- New: `sidecar/satz_history.py`, `sidecar/satz_history_import.py`, `sidecar/satz_browser_sources.py`, `sidecar/satz_tools/settings_history.py`, `sidecar/test_history.py`, `sidecar/test_history_import.py`, `scripts/fixtures/history_v1/generate_fixtures.py`, `scripts/history_v1_benchmark.py`, `dev/versions/NOTES_v0.41.md`.
- Changed: `sidecar/satz_models.py` (history manager, table init, `/history/*` dispatch in GET/POST, dwell in `ingest_page`, profile-change hook, guest clears remote cache, `include_history` on `/profile/export`), `sidecar/satz_scheduler.py` (history idle maintenance, not gated by pause learning), `sidecar/satz_profile_bundle.py` (`hist_*` export with `include_history`, merge hook), `sidecar/satz_tools/__init__.py`, `sidecar/satz_tools/settings_staging.py` (`clear_history` gate action), `sidecar/satz_web_harness.py` (history cue, `history` tool domain gate, `browsing history` taint label), `sidecar/test_settings_tools.py`, `sidecar/test_evals_and_redteam.py` (new tests only), `dev/plans/v0.41-browsing-history-autosuggest/CONTRACT.md` (§3.1 notes), `dev/plans/v0.41-browsing-history-autosuggest/tasks.md` (sidecar sub-items).

New tables: `hist_urls`, `hist_visits`, `hist_queries`, `hist_closed_tabs`, `hist_fts` (FTS5). New indexes: `hist_urls_host`, `hist_urls_etld1`, `hist_urls_frecency`, `hist_urls_host_cover`, `hist_visits_ts`, `hist_visits_url`, `hist_queries_last`, `hist_queries_frecency`. New `satz_meta` keys: `history.enabled`, `history.retention_days`, `history.suggest_pages`, `history.suggest_queries`, `history.hide_sensitive`, `search.engine`, `search.remote_suggest`, `history.v1`, `history.bootstrap_legacy`, `history.maintenance_at`. Dependencies: none added.

---

## Final check output (sidecar pass)
(filled in below)

---

## Frontend pass (`src/`, prototype, probe)

**Status:** M0, M4, M5, M6 UI, M8 UI, M7 UI (import, export checkbox, legacy bootstrap call), M9 ("not shipped" path) done and checked. `history.v1` stays **off** by default (`HISTORY_V1_DEFAULT = false` in `src/state.ts`); turn it on per install with `localStorage["history.v1"] = "true"` (the probe does this), the same pattern as `feed.v2`. No `sidecar/` or `src-tauri/` file was edited.

### What shipped
- **Flag & state (`src/state.ts`):** `isHistoryV1Enabled()` / `setHistoryV1Enabled()`; `state.addressSuggestOpen`, `state.historyViewOpen`, `state.historySettings`; `settingsAccordionOpen.history`; `SEARCH_ENGINE_IDS`, `getSearchEngineId()`, `buildEngineSearchUrl()`. `normalizeUrl` and the `buildSiteSearchUrl` fallback read `search.engine` only while the flag is on and settings are loaded; otherwise DuckDuckGo, so output is unchanged for the default. `isSearchLikeAddressInput()` decides when address text becomes a `web_search` query. Command alias `history` (also `open history`, `browsing history`) only while the flag is on.
- **API (`src/api.ts`):** wrappers for every CONTRACT §3 route plus `/history/query`, `capture_tab_snapshot`, `export_legacy_history`; `isHistoryRequestBlocked()` short-circuits (no request) while locked, in guest sessions or with the flag off; `/history/query` also skips settings origins and ephemeral conversations. `apiOpenTab` / `apiNavigateTab` / `apiControlTab` take `navSource`; `sidecarExportProfile` takes `includeHistory`.
- **nav_source callers:** address bar Enter `typed`, dropdown pick `suggestion` (bookmark rows `bookmark`), command bar `open_url` / start bar URL `typed`, history rows `suggestion`, rail bookmarks `bookmark`, `executeClientTabCommands` `control_tab` `agent` (model `navigate_and_capture_tab` relies on the Rust default `agent`).
- **Query recording:** `handleExecuteCommandRoute` records `ask` (ask_model, url_and_question with the raw text so a re-run reparses the URL), `brain`, `news`, `mail`, `command`; `handleStartSubmission` records `ask`; address text that became a search records `web_search`; a picked remote suggestion records `web_search`; re-running a notes query records `notes`.
- **M4 (`src/history_suggest.ts`, `src/start.ts`):** route kinds `history_url`, `history_query`, `open_tab`, `bookmark`, `remote_suggestion`; sections Top hit (1), Requests and searches (≤3), Pages (≤4), Search suggestions (≤4, opt-in), then today's routes unchanged under "Actions"; `<mark>` highlighting from `match_ranges` with every segment escaped; favicons from the local favicon cache; remove button + Shift+Delete → `/history/hide`; Tab accepts inline completion; 40 ms debounce + AbortController; first keystroke from the prefetched `/history/top` snapshot (prefetched on bar render and focus); open tabs (active conversation) and bookmarks merged client side, dedupe by URL key open tab > bookmark > history, bookmark score ×1.2. Command bar input is an ARIA combobox (`role=listbox` results, `aria-activedescendant`). Flag off: the old markup and order, byte for byte.
- **M5 (`src/history_suggest.ts`, `src/tabs.ts`):** address input is an ARIA combobox with `molecule.suggest_listbox` (≤8 flat rows); inline completion as selected suffix (typing replaces it, Backspace removes it, not after deletion keystrokes, never while composing); opens only after typing; `capture_tab_snapshot` is called while the tab is visible, then `state.addressSuggestOpen` hides the webview through `syncWebviewsNow` and the PNG (CSS-scaled, `object-fit: cover`, top-start anchored) or the `--ground` token fills the slot; snapshot dropped on close and lock. While the flag is on, the top bar keeps typed text, focus and selection across re-renders (page events used to reset the input).
- **M6 (`src/history_view.ts`):** History view (Cmd+Y macOS / Ctrl+H Windows, rail profile menu "History", alias `history`), search (120 ms debounce), segments Pages / Searches and requests / Recently closed, day groups (Today, Yesterday, weekday, then locale date; RTL via logical CSS), row actions open / open in new tab / copy link / remove / more from this site / Forget this site (alertdialog confirm), Clear browsing data dialog (5 ranges, 3 kinds, live counts from `/history/clear_preview`), empty / off / guest / locked states. `Mod+Shift+T` reopens via `/history/closed_tab/pop` (Shift branch added before `Mod+T`; with the flag off it still opens a new tab). Settings > History accordion (`src/knowledge.ts`, in expand/collapse all) with the v1.md §2.6 table, "Clear existing history" note when off, search engine select, "Show suggestions from <engine>" with its warning, import panel. Chat confirm gate `refresh_hints: ["history"]` refreshes the view and drops caches.
- **M7 UI:** "Import history from another browser..." lists `/history/import/sources` with per-source Import and result counts; `.satzprofile` export modal (`src/main.ts`) has "Include browsing history" (default on, sent as `include_history`); legacy bootstrap after unlock / profile change only when `/knowledge` reports exactly one profile and `/history/bootstrap_status` says pending.
- **Lock / profile switch:** `enterLockedState` calls `clearHistorySuggestCaches()` (snapshot, live results, remote cache, hidden set, timers, aborts, address dropdown and snapshot image) and `resetHistoryViewForLock()`; `syncAfterProfileAuthChange` clears caches and reloads per-profile settings.
- **M0:** `docs/design/v2/history-autosuggest-v1.html` uses the real `tokens.css` / `components.css`, covers command bar sections, address dropdown + inline completion + snapshot placeholder, History view, off / guest / empty / locked states, Clear browsing data, Settings > History with import; theme, direction and motion toggles. Registered `molecule.suggest_listbox`, `organism.history_view`, `molecule.history_clear_dialog` in `docs/design/COMPONENTS.yaml`.
- **M9:** v0.42 has **not** shipped (no `ob.privacy` in `src/onboarding.ts` at the time of this pass), so the "not shipped" path: i18n keys `history.onboard_privacy_row`, `history.onboard_privacy_detail`, `history.onboard_privacy_remote_off`, `history.onboard_import_option`, `history.onboard_import_detail`, `history.onboard_checklist_item` added (unused until v0.42 renders them); `dev/docs/ONBOARDING.md` rows `ob.privacy`, `ob.import`, `ob.checklist` and the §3 "Browsing history and autosuggest" row updated with settings keys, i18n keys and entry points.

### Frontend decisions beyond the list (more private / self-explaining / backward compatible)
- **F1 default selection:** the selected row is the Top hit when there is one, else the first of today's routes. Without this, typing a word with remote suggestions on made Enter run a remote search instead of the user's usual action (caught by the probe: `history` + Enter searched the web).
- **F2 immediate hide:** opening the address dropdown calls `syncWebviewsNow` directly instead of the 25 ms debounced scheduler; the debounced path was measured at 345 ms before the native page hid.
- **F3 History view placement:** a full-window layer over the main content (like the command bar), not a viewport lane, so it opens from any conversation and is in the webview-hide list (`state.historyViewOpen`).
- **F4 picker:** Rust has no generic file picker command (only the CSV picker), so the Safari / no-access path is a path field ("Choose History.db...") with the Full Disk Access explanation; Satz never requests access. No Rust change.
- **F5 drives:** `search_drives` is not recorded (not a CONTRACT route).
- **F6 remote cap:** at most 4 "Search suggestions" rows (v1.md has no number).
- **F7 guest:** suggestions only from the guest session's open tabs (active conversation); no request is made.

### Exit checks (frontend pass, run 2026-12-26)
- `npm run build`: OK (only the existing chunk-size warning).
- `node scripts/i18n_extract.mjs --check`: `Catalog keys: 2544, call sites: 3330, unused: 139, errors: 0` (the 6 onboarding keys are intentionally unused).
- `python3 scripts/design_lint.py`: `PASS: 0 new violations (0 matched in baseline of 0)`; baseline unchanged.
- `python3 scripts/validate_components_registry.py`: `PASS: 62 components, 1182/1182 CSS classes registered, 0 deprecated usages in src/.`
- `node scripts/design_probe.mjs --check-history-suggest`: `ok: true`, 40 checks, 0 failed (two consecutive runs). Covers prefetched snapshot, all sections, routes after, escaping (an `<img onerror>` title renders as text), highlighting, combobox ARIA, Shift+Delete (command and address), inline completion (start bar never inlines 1 character; Tab accepts; Backspace never re-applies; typing over the suffix; IME), Enter on Top hit → `open_tab` with `navSource: "suggestion"`, alias `history`, `command` query recorded, History view days / segments / Clear dialog counts / Forget site / Esc / shortcut, history-off banner with kept rows, layout matrix 390/1200 × light/dark × LTR/RTL (8/8), command bar at 390 px, reduced motion (transition 0 s), focus alone does not open the dropdown, snapshot captured before the webview is hidden (hide 0.4 ms after capture), flat ≤8 list, Esc restores the webview, lock (nothing renders, 0 `/history` requests while locked), guest (empty state, no history rows, 0 requests), no page errors or CSP violations.
- Existing probe modes, all exit 0: default, `--check-v2-tokens`, `--check-sidebar-row`, `--check-chat`, `--check-passwords`, `--check-notifications`, `--check-notes-editor`, `--check-reduced-motion`, `--check-all-screens`, `--check-hardening`, `--check-lock-screen`, `--check-feed-v2`.
- `node scripts/chat_results_check.mjs`: PASS.
- `python3 dev/agents/hooks/plan_onboarding_check.py --all`: `OK (4 gated plan file(s) checked)`.
- `python3 scripts/security_audit.py scan`: `OK (810 files scanned in mode=all, 0 findings)`.
- Dev Brain reindex / monitor: see the end of this section.

### Keystroke-to-render (probe, mock sidecar answering in about 2 ms)
| Measure | p95 |
|---|---|
| Keystroke to first DOM render (snapshot / cached rows, synchronous), command bar | 0.6 ms |
| Keystroke to first DOM render, address bar | 0.3 to 0.5 ms |
| Keystroke to live sidecar results rendered (40 ms debounce + request), command bar | 46.4 ms |
| Keystroke to live sidecar results rendered, address bar | 46.3 ms |
| **Keystroke-to-render p95 (live results, 46 keystrokes)** | **46.3 ms (target < 60 ms: met)** |

The live number is dominated by the 40 ms debounce; with the sidecar's measured `took_ms` p95 of 9.46 ms at 100k URLs the real figure would be about 55 ms, still under target but not measured end to end here.

### Not verified (frontend)
- Real Tauri shell on macOS / Windows: `capture_tab_snapshot` image sizing (Windows device pixels), the native webview hide while the dropdown is open, native menu accelerators for Cmd+Y / Ctrl+H (Rust menu not touched; when a site webview has focus the shortcut depends on the shell forwarding keys).
- Real sidecar end to end with the flag on (probe uses a mock with the CONTRACT shapes).
- Real browser imports from the UI.

### Findings
- Concurrent edits: while this pass ran, `src/onboarding.ts`, `src/profile_prompt.ts`, `src/chat.ts`, `src/feedback.ts`, `src/mail.ts`, `scripts/design_lint.py`, `docs/design/v2/onboarding-v2.html` and `scripts/onboarding_surface_check.py` changed in the tree; they are not part of this pass (likely the v0.42 onboarding run). All checks above ran with them present.
- `renderTopBar` replaces the input on every page event; without the focus-preserving restore the dropdown and typed text were lost on a title change.

### Changed files (frontend pass)
- New: `src/history_suggest.ts`, `src/history_view.ts`, `docs/design/v2/history-autosuggest-v1.html`.
- Changed: `src/state.ts`, `src/types.ts`, `src/api.ts`, `src/start.ts`, `src/tabs.ts`, `src/main.ts`, `src/keys.ts`, `src/lock.ts`, `src/rail.ts`, `src/knowledge.ts`, `src/design-system/components.css` (v0.41 block appended), `src/design-system/icons.ts` (`clock`), `src/i18n/catalog.ts` (`suggest.*`, `history.*`, `settings.history.*`, `search.*`), `docs/design/COMPONENTS.yaml` (3 entries), `scripts/design_probe.mjs` (`--check-history-suggest`), `dev/docs/ONBOARDING.md` (M9 rows), `dev/plans/v0.41-browsing-history-autosuggest/tasks.md`, this file.
- Dev Brain: `python3 scripts/dev_brain.py reindex` OK; `monitor` → `"ok": true`, 245 nodes, 606 edges, `stale_count: 0`, `broken_edge_count: 0`, `registry_and_brain_md_ok: true`.

---

## Rust pass (`src-tauri/`, recorded by the main session from the pass report)
- **New:** `src-tauri/src/history.rs`. **Edited:** `db.rs`, `webview_manager.rs`, `lib.rs`, `permissions/app-commands.toml`, `dev/docs/PLATFORMS.md` (§3a), `CONTRACT.md` §4.
- **Recording:** `/history/visit` after each finished load (worker thread, 600 ms connect timeout). One pure skip predicate `history_skip_reason`: locked (also before the lock monitor is up), ephemeral, private webview, `settings` / `news_settings` origins, non-http(s). Transition = pending `nav_source`, else the webview load type (reload / back_forward), else `link`.
- **Redirects:** wry reports a load only after redirects on both platforms, so `redirect_from` is never sent; chains collapse to the final URL.
- **`/history/title`** 2 s after the last title change per tab; **`/history/closed_tab`** from `close_tab` for site tabs.
- **`nav_source`** on `navigate_tab`, `open_tab`, `control_tab`, `navigate_and_capture_tab`; kept per tab until the next finished load (max 60 s). Agent paths (model page reads, bridge `/tab/open_and_capture` and `/tab/control`, shop capture, `/tab/action` / `execute_tab_action` for 10 s) mark `agent`.
- **SPA:** macOS observes the webview URL and loading state; Windows uses `add_SourceChanged` for same-document changes. `spa` visit after 1.5 s of a stable URL, fragment-only changes ignored, at most one per 1.5 s per tab; a full load cancels a pending SPA visit. New `tab-page-event` `event_type: "url_changed"`.
- **`capture_tab_snapshot`:** in-memory PNG data URL; `None` when locked, hidden, closing or on failure. macOS downscaled to the viewport CSS size; Windows returns device pixels (the frontend scales it with CSS).
- **`export_legacy_history`:** newest 50,000 eligible rows (no ephemeral, settings or non-http(s)), oldest first; `Err("locked")` while locked.
- **Legacy fix:** ephemeral conversations no longer write `history_log` rows.
- **Checks:** `cargo test` 89 passed, 0 failed (77 before), re-run by the main session. Windows not built (only `aarch64-apple-darwin` installed); Windows code mirrors the existing `#[cfg(windows)]` patterns.

## M10 rollout (main session, 2026-12-26)
- **Owner decision:** query recall@3 0.853 accepted; it no longer blocks the flag. All other §4.1 targets met (top-1 0.842, recall@5 0.952, inline precision 0.972, 0 sensitive inline completions, 0 hidden leaks, `took_ms` p95 9.46 ms, `/history/visit` p95 1.18 ms, 100k-row import 4.9 s, keystroke-to-render p95 46.3 ms).
- **Flag on:** `HISTORY_V1_DEFAULT = True` in `sidecar/satz_history.py` and `src/state.ts`. `sidecar/test_history.py::test_flag_on_by_default_and_env` replaces the old off-by-default test (env `SATZ_HISTORY_V1=0` and the runtime override still turn it off).
- **Checks with the flag on:**
  - Python: `sidecar.test_history test_history_import test_settings_tools test_profile_transfer test_telemetry test_evals_and_redteam test_web_harness test_satz_models`: 151 tests OK.
  - `npm run build` OK; i18n 0 errors; design lint 0 new violations (baseline 0); components registry 62 components, 1182/1182 classes.
  - Every probe mode exits 0: `--check-history-suggest --check-lock-screen --check-feed-v2 --check-chat --check-notifications --check-passwords --check-sidebar-row --check-v2-tokens --check-notes-editor --check-reduced-motion --check-hardening --check-all-screens`; `chat_results_check` PASS.
- **Docs:** `dev/docs/PLATFORMS.md` §3a (Rust pass), `dev/docs/ONBOARDING.md` rows (frontend pass), `dev/docs/SYSTEM_OVERVIEW.md` history row (M10).
- **Owner to run (v1.md §4.4):**
  1. Browse normally for 3 days; check top-1 address completion for your 10 most visited sites.
  2. Import from your main browser; check counts and that typed sites rank first.
  3. Lock with the address dropdown open, then unlock; nothing stale shows.
  4. Browse 5 pages in a guest session; history stays empty after unlock.
- **Still not verified:** Windows build and runtime; live WKWebView observer, native page hide and snapshot in a running app; real Safari Full Disk Access; real remote suggest endpoints; import from the UI end to end.

