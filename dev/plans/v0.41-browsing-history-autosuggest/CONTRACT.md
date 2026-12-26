# v0.41 Interface Contract (sidecar, Rust, frontend)

Companion to [v1.md](v1.md). The three layers are built in separate passes, so this file fixes the shapes that connect them. If an implementation must change a shape, update this file in the same change and record it in `dev/versions/NOTES_v0.41.md`.

All sidecar routes take and return JSON on the existing authenticated sidecar server. Rust uses the `X-Satz-Token` raw-TCP pattern of `post_dwell_ingest` (`src-tauri/src/webview_manager.rs`); the frontend uses the existing `src/api.ts` sidecar helpers. Every route returns `{"ok": true, "skipped": "<reason>"}` with no side effect when a guard blocks (`locked`, `no_profile`, `guest`, `ephemeral`, `settings_origin`, `disabled`, `excluded_scheme`, `flag_off`). Reads return empty results instead of errors when blocked.

## 1. Recording (Rust → sidecar, fire-and-forget, 600 ms connect timeout)
| Route | Body | Notes |
|---|---|---|
| `POST /history/visit` | `{url, title, tab_id, conversation_id, transition, ts, origin, ephemeral, incognito, redirect_from?: [url]}` | `transition` ∈ `typed, suggestion, bookmark, link, reload, back_forward, redirect, spa, agent`. `ts` is epoch seconds (float). `redirect_from` lists intermediate URLs of the chain (recorded `hidden=1`, transition `redirect`). |
| `POST /history/title` | `{url, title, tab_id}` | Updates `hist_urls.title` only. Rust debounces 2 s per tab. |
| `POST /history/closed_tab` | `{tab_id, conversation_id, url, title, kind, closed_ts}` | Only `kind == "site"` tabs. |

Rust skips sending (and sidecar re-checks) when the conversation is ephemeral, the origin is `settings` / `news_settings`, the webview is incognito, the lock monitor reports locked, or the scheme is not `http`/`https`.

## 2. Recording (frontend → sidecar)
| Route | Body |
|---|---|
| `POST /history/query` | `{query, route, conversation_id?}`; `route` ∈ `web_search, ask, brain, news, mail, notes, command` |

## 3. Reads and actions (frontend → sidecar)
| Route | Body / query | Response |
|---|---|---|
| `GET /history/suggest` | `q, context (command\|address\|start), limit=8, conversation_id?` | `{inline: {completion, url, url_id} \| null, items: [{kind: "history_url"\|"history_query", id, title, url?, query?, route?, favicon_origin?, score, match_ranges: [[start,end]...], field: "title"\|"url"\|"query", sensitive}], took_ms}` |
| `GET /history/top` | `limit=50` | `{items: [...same item shape, kind history_url...]}`, the prefetched snapshot |
| `POST /history/hide` | `{kind: "url"\|"query", id}` | `{ok}` (Shift+Delete) |
| `GET /history/list` | `segment (pages\|queries\|closed), q?, before_ts?, limit=100, host?` | `{items: [{id, kind, title, url?, query?, route?, ts, visit_count?, favicon_origin?}], next_before_ts}` |
| `POST /history/delete` | `{kind: "url"\|"query"\|"visit"\|"closed", ids: [..]}` | `{ok, removed}` |
| `POST /history/forget_site` | `{host}` (eTLD+1 resolved server side) | `{ok, removed: {urls, visits, queries}}` |
| `POST /history/clear` | `{range: hour\|day\|week\|month\|all, kinds: [pages, queries, closed]}` | `{ok, removed: {...}}` |
| `GET /history/clear_preview` | `range, kinds` | `{counts: {...}}` |
| `POST /history/closed_tab/pop` | `{}` | `{item: {tab_id, conversation_id, url, title} \| null}` |
| `GET /history/settings` | | `{enabled, retention_days, suggest_pages, suggest_queries, hide_sensitive, search_engine, remote_suggest}` |
| `POST /history/settings` | partial of the above | `{ok, settings}` (UI only; no tool calls it) |
| `GET /history/remote_suggest` | `q` | `{items: [string], engine}`; empty unless `remote_suggest` is on and every v1.md §2.5 exclusion passes |
| `GET /history/import/sources` | | `{sources: [{id, browser, profile, kinds: ["history"], readable: bool, needs_picker: bool}]}` |
| `POST /history/import` | `{source_id}` or `{browser, path}` (picker) | `{ok, imported: {urls, visits, queries}, skipped}`; progress via the existing sidecar event channel if one fits, else synchronous with batching |
| `GET /history/bootstrap_status` | | `{pending: bool}` (pending = never done for this profile) |
| `POST /history/bootstrap_legacy` | `{rows: [{url, title, visited_at, conversation_id}], profile_count}` | `{ok, imported}`; refuses unless `profile_count == 1` |

Settings keys live in the profile `satz_meta` as `history.enabled`, `history.retention_days`, `history.suggest_pages`, `history.suggest_queries`, `history.hide_sensitive`, `search.engine`, `search.remote_suggest`.

### 3.1 Sidecar implementation notes (sidecar pass, additive only)
No shape above changed. The sidecar adds these fields and options, which callers may ignore:
- `GET /history/suggest`: each item also carries `section` (`top_hit` | `queries` | `pages`), so the command bar can draw its section headers without re-deriving them. Optional query param `mail_context=1` allows `route=mail` queries (v1.md §2.2 "Mail"); a query starting with `mail` also allows them. `match_ranges` index into the returned `title` (field `title`/`query`) or `url` (field `url`) string.
- `GET /history/top`: items also carry `typed_count` and `visit_count`.
- `GET /history/list`: `segment=pages` rows are visits (`kind: "visit"`, `id` = visit id) and also carry `url_id` (so "Remove from history" can use `/history/delete {kind: "url"}`); `segment=closed` rows also carry `tab_id` and `conversation_id`. `host` filters a whole site when it is a registrable domain (`example.com`) and only that host when it is a subdomain.
- `GET /history/clear_preview` → `{counts: {pages, visits, queries, closed}}`; `POST /history/clear` → `removed` uses the same keys. `pages` counts URLs that disappear (no visits left).
- `POST /history/forget_site` → `removed` also has `closed`, and the response has the resolved `site`.
- `GET /history/remote_suggest`: when blocked, `skipped` names the exclusion (`off`, `locked`, `guest`, `flag_off`, `too_short`, `url_like`, `email`, `scrubbable`, `sensitive`, `mail_context`, `rate_limited`, `unsupported_engine`). Optional `mail_context=1` / `context=mail`.
- `POST /history/import` also accepts `days` (default 90) and returns `family`, `seconds`.
- `POST /history/visit` / `closed_tab` / `query` accept the guard fields `origin`, `ephemeral` (and `incognito` for visits / closed tabs) so the sidecar can re-check what Rust and the frontend already checked.

## 4. Tauri commands (frontend → Rust), added to the ACL manifest (`src-tauri/permissions/`)
| Command | Signature | Notes |
|---|---|---|
| `navigate_tab` | existing args + `nav_source: Option<String>` | Stored per tab until the next load finishes; used as `transition`. |
| `open_tab` | existing args + `nav_source: Option<String>` | Same. |
| `capture_tab_snapshot` | `(tab_id) -> Result<Option<String>, String>` | PNG data URL of the visible viewport, downscaled to at most the viewport CSS size; `None` when unsupported or the tab is hidden. macOS `takeSnapshotWithConfiguration`, Windows `CapturePreview`. Never written to disk. |
| `export_legacy_history` | `() -> Result<Vec<{url, title, visited_at, conversation_id}>, String>` | Non-ephemeral `history_log` rows only, oldest first, capped at 50,000 (the newest 50,000). `visited_at` is epoch seconds as a JSON number. Also excludes `settings` / `news_settings` conversations and non-http(s) URLs. Returns `Err("locked")` while locked. |
| `control_tab` | existing args + `nav_source: Option<String>` | Optional. Without it `back`/`forward` record `back_forward` and `reload` records `reload`; agent callers pass `agent`. |
| `navigate_and_capture_tab` | existing args + `nav_source: Option<String>` | Optional; defaults to `agent` (model page reads). |

Rust emits an additive `tab-page-event` with `event_type: "url_changed"` (`url` set, `title` null) when a same-document (SPA) URL has been stable for 1.5 s. `nav_source` values outside `typed, suggestion, bookmark, link, agent, reload, back_forward` are ignored.

## 5. Frontend state and flags
- `isHistoryV1Enabled()` in `src/state.ts` reads `history.v1` (default off until M10). The sidecar checks the same flag through its existing feature-flag path (or `history.v1` in `satz_meta` / env `SATZ_HISTORY_V1=1` for tests) and returns `skipped: "flag_off"` when off.
- New `CommandBarRoute` kinds: `history_url`, `history_query`, `open_tab`, `bookmark`, `remote_suggestion`.
- `state.addressSuggestOpen: boolean` joins the webview-hide list in `syncWebviewsNow`.
