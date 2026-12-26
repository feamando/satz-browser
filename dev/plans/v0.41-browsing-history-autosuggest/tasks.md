# v0.41 Browsing History & Autosuggest Tasks

- **Plan:** [v1.md](v1.md) · **Execution prompt:** [EXECUTION_PROMPT.md](EXECUTION_PROMPT.md)
- **Status:** Complete (sidecar, Rust and frontend passes done; `history.v1` on by default since M10, 2026-12-26; see [NOTES_v0.41.md](../../versions/NOTES_v0.41.md)). Not verified: Windows build and runtime, live WKWebView observer and snapshot in a running app.

## Checklist
- [x] **M0a - Plan & spec:** `v1.md`, `tasks.md`, `EXECUTION_PROMPT.md`; onboarding impact declared; Dev Brain reindex/monitor/eval.
- [x] **M0 - Prototype:** `docs/design/v2/history-autosuggest-v1.html` (command bar sections, address dropdown + inline completion, History view, Clear browsing data, Settings section, empty/guest/locked states; light/dark; LTR/RTL; 390/1200 px).
- [x] **M1 - Store & recording (`sidecar/satz_history.py`, `sidecar/satz_models.py`, `src-tauri/src/webview_manager.rs`, `src-tauri/src/lib.rs`, `src-tauri/src/db.rs`):**
  - [x] `hist_urls`, `hist_visits`, `hist_queries`, `hist_closed_tabs`, `hist_fts`; URL canonicalization + scrubbing; excluded schemes. (`sidecar.test_history` Record*)
  - [x] `/history/visit`, `/history/title`, `/history/query`, `/history/closed_tab`; `can_record_history` guards; frontend short-circuit.
    - [x] Sidecar: routes + single guard `can_record_history` (locked, no profile, flag off, guest, ephemeral/incognito, settings origins, disabled; pause learning is not a guard). (`sidecar.test_history` Record*, Guards*)
    - [x] Frontend: `/history/query` from command bar, start bar and address bar; `isHistoryRequestBlocked` short-circuit (no request while locked / guest / flag off). (`design_probe --check-history-suggest` lockNoRequests, guestNoRequests, commandQueryRecorded)
  - [x] Rust `post_history_visit`; `nav_source` on `navigate_tab`; frontend callers pass it; ephemeral `history_log` fix. (`cargo test` 89 passed; Windows not built)
    - [x] Frontend callers pass `navSource` (typed, suggestion, bookmark, agent). (`design_probe --check-history-suggest` cmdEnterNavSuggestion)
  - [x] Retention pass (idle + unlock); `history.enabled` off stops recording. (`sidecar.test_history` Retention*, Guards*)
- [x] **M2 - Transitions & SPA:** WebView2 `HistoryChanged`/`SourceChanged`, WKWebView `URL` KVO, 1.5 s debounce, redirect collapsing, dwell into `hist_visits`.
  - [x] Sidecar: `redirect_from` chain recorded as hidden `redirect` visits; `/ingest` dwell added to the latest `hist_visits.dwell_ms`. (`sidecar.test_history` Record*)
- [x] **M3 - Suggest engine:** frecency, idle recompute, `hist_fts` prefix search, `/history/suggest` sections + inline completion rules, sensitive/hidden rules, Shift+Delete hide; replay benchmark fixtures under `scripts/fixtures/history_v1/`.
  - [x] Sidecar engine, `/history/suggest`, `/history/top`, `/history/hide`, idle recompute, replay fixtures + `scripts/history_v1_benchmark.py`. (`sidecar.test_history` Frecency*, Suggest*)
  - [x] §4.1 query recall@3 = 0.853 (target 0.90): accepted by the owner on 2026-12-26; see NOTES §4.1.
- [x] **M4 - Command bar & start bar:** new route kinds, `.suggest-section`, highlighting, keyboard, remove button, prefetched top-50 snapshot, cache cleared on lock/profile switch.
- [x] **M5 - Address bar:** combobox ARIA, `molecule.suggest_listbox`, inline completion + IME guard, `state.addressSuggestOpen` in `syncWebviewsNow`, `capture_tab_snapshot` (macOS + Windows).
  - [x] Frontend: combobox, listbox, inline completion + IME guard, webview-hide flag, snapshot placeholder; keystroke-to-render p95 46.3 ms. (`design_probe --check-history-suggest` addr*, perfTarget) Real-shell snapshot check is the Rust pass / owner.
- [x] **M6 - History view & controls:** `src/history_view.ts`, `Cmd+Y`/`Ctrl+H`, recently closed + `Mod+Shift+T`, Clear browsing data, Forget this site, Settings > History, `settings_get_history_settings`, `history_search` (private taint), `settings_prepare_clear_history`, no-write registry test.
  - [x] Sidecar: `/history/list`, `/history/delete`, `/history/forget_site`, `/history/clear` + `/clear_preview`, `/history/closed_tab/pop`, `/history/settings`; the three chat tools; registry no-write tests; red-team case. (`sidecar.test_history` Clear*, Tools*; `sidecar.test_settings_tools`; `sidecar.test_evals_and_redteam`)
  - [x] Frontend: `src/history_view.ts`, Cmd+Y / Ctrl+H, rail item, alias, segments, Clear browsing data, Forget this site, `Mod+Shift+T`, Settings > History, `refresh_hints: ["history"]`. (`design_probe --check-history-suggest` view*, clearDialog, forgetSite, historyOffBanner)
- [x] **M7 - Import & portability:** `sidecar/satz_history_import.py` (Chromium, Firefox, Safari + picker), `.satzprofile` export checkbox + merge, single-profile legacy bootstrap.
  - [x] Sidecar: importers, `satz_browser_sources.py` (macOS + Windows), `/history/import/sources`, `/history/import`, bundle `hist_*` + `include_history`, `/history/bootstrap_status` + `/history/bootstrap_legacy`. (`sidecar.test_history_import`, `sidecar.test_profile_transfer`)
  - [x] Frontend: Settings import panel (sources + path field), export "Include browsing history" checkbox, single-profile legacy bootstrap after unlock. (`npm run build`; probe not covering import, see NOTES "Not verified")
- [x] **M8 - Search engine & remote suggestions:** `search.engine` read by `normalizeUrl`/`buildSiteSearchUrl`; opt-in `search.remote_suggest` via `satz_safe_fetch` with every exclusion.
  - [x] Sidecar: `search.engine` / `search.remote_suggest` settings, `/history/remote_suggest` (safe_fetch, no cookies/auth, 150 ms rate limit, 10 min per-profile cache cleared on lock, every §2.5 exclusion). (`sidecar.test_history` RemoteSuggest*)
  - [x] Frontend: engine select + remote toggle with warning; `normalizeUrl` / `buildSiteSearchUrl` read `search.engine` (DuckDuckGo default unchanged); "Search suggestions" section. (`design_probe --check-history-suggest` cmdSections; existing probes unchanged)
- [x] **M9 - Onboarding impact (v1.md §5):** (v0.42 not shipped: i18n keys + `dev/docs/ONBOARDING.md` rows; `plan_onboarding_check.py --all` OK) `ob.privacy` history row, `ob.import` history option, `ob.checklist` item, or surface map rows if v0.42 has not shipped.
- [x] **M10 - Eval & rollout:** every §4.1 target and §4.2 test, `history.v1` on, `dev/docs/PLATFORMS.md`, `dev/docs/SYSTEM_OVERVIEW.md`, `dev/docs/ONBOARDING.md`, `dev/versions/NOTES_v0.41.md`.
