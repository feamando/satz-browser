# Satz v0.50 notes (News articles, perspectives in stories, mail links, note export, stop)

Plan: [../plans/v0.50-news-articles-and-polish/v1.md](../plans/v0.50-news-articles-and-polish/v1.md) · tasks: [../plans/v0.50-news-articles-and-polish/tasks.md](../plans/v0.50-news-articles-and-polish/tasks.md) · prompt: [../plans/v0.50-news-articles-and-polish/EXECUTION_PROMPT.md](../plans/v0.50-news-articles-and-polish/EXECUTION_PROMPT.md) · demo: [../plans/v0.50-news-articles-and-polish/demo/news-article-rendering.html](../plans/v0.50-news-articles-and-polish/demo/news-article-rendering.html)

**Status:** M0–M8 complete; version bumped to `0.7.14` (`v0.50`, 2027-01-01), preparing `release_gate.py`, commit, and tag `v0.7.14`.

## M0 · Shared article renderer (foundation)

- Added [src/news_article.ts](../../src/news_article.ts) exporting `ArticleRef`, `ArticleSection`, `ArticleDoc`, `ArticleSourceBodyState`, `ArticleRenderOptions`, `renderArticleHtml`, `renderBriefingHtml`, `renderTimelineHtml`, `renderArticleRefsHtml`, and `markdownToArticleDoc`.
  - Escapes all text and attributes (`escapeHtml` + single-quote escaping) and restricts ref URLs to `http://` / `https://`; only structured tags (`p`, `h3`, `h4`, `h5`, `strong`, `.art-callout`, `.art-sources`, `<sup class="art-ref">`) are emitted.
  - Numbers refs by first appearance in rendered copy (`1..k`), appends uncited `doc.refs` in `.art-sources`, drops unknown `[[ref:id]]` markers cleanly, and records the dropped count on `data-art-dropped-refs`.
  - Collapses `.art-sources` by default (`hidden` `<ol>` + `aria-expanded="false"` toggle button showing distinct domains and `+N`).
  - Converts legacy markdown headings (`##`/`###`), bullets (`- ` / `* ` / numbered items), `**bold**`, and `[n]` bracket refs via `markdownToArticleDoc`.
- Added i18n keys in [src/i18n/catalog.ts](../../src/i18n/catalog.ts) (`news.read_here`, `news.hide_source_text`, `news.art_*`) with plural placeholder parity and zero em/en dashes.
- Added `.art*` styles in [src/design-system/components.css](../../src/design-system/components.css) on v2 tokens (`66ch` measure, `--lh-read`, `--font-display` headline, `--shadow-pop` ref pop-over, RTL `.art-rtl` / `[dir="rtl"] .art-ref-pop`, reduced-motion rule) and registered `organism.article` in [docs/design/COMPONENTS.yaml](../../docs/design/COMPONENTS.yaml).
- Added [scripts/news_article_check.mjs](../../scripts/news_article_check.mjs) covering escaping, first-appearance ref numbering, unknown-ref drops, collapsed sources, zero raw `- `/`**/em/en dashes, Briefing & Timeline views from one doc, `markdownToArticleDoc`, and RTL selectors/classes.
- **M0 exit checks:**
  - `node_modules/.bin/tsc --noEmit`: passed (0 errors).
  - `npm run build`: passed (193 modules transformed).
  - `node scripts/news_article_check.mjs`: passed (9 assertion groups).
  - `node scripts/i18n_extract.mjs --check`: passed (2,855 catalog keys, 3,591 call sites, 0 errors).
  - `python3 scripts/design_lint.py`: passed (0 new violations, baseline 0).
  - `python3 scripts/validate_components_registry.py`: passed (75 components, 1310/1310 CSS classes registered, 0 deprecated usages).
  - `SATZ_MEMORY_KEYRING=1 .venv/bin/python -m unittest sidecar.test_i18n -v`: 7 tests ran, 7 OK.
  - `.venv/bin/python scripts/dev_brain.py reindex && monitor`: `ok: true` (`planck`, 294 nodes, 790 edges, 0 stale/extra/broken).

## M1 · Consolidated story articles & endpoints

- Added `SatzNewsEngine.synthesize_story_article(story_id=None, cluster_id=None, *, force=False, allow_llm=True)` in [sidecar/satz_news.py](../../sidecar/satz_news.py) plus additive schema migration columns (`article_json`, `article_model`, `article_updates_hash`, `article_generated_at`) on `satz_news_followed_stories` and `satz_news_clusters`.
  - Gathers newest-first reports (up to 16), deduped by URL without dropping same-family outlets, keeping stable `u<article_id>` (pinned story updates) / `a<article_id>` (cluster articles) ref ids.
  - Resolves generative model role precedence `news_analyzer` -> `news_reader` -> `chat` via `_complete_role_fast`; validates and caps JSON fields (`headline` <= 140 chars, `dek` <= 240 chars, <= 5 sections, <= 4 paragraphs each), strips unknown refs, drops paragraphs whose refs are all unknown, renumbers refs by first appearance, and falls back deterministically (`fallback` model) on malformed output or when no generative model is active.
  - Regenerates automatically when the sorted `ref_id` SHA-256 hash changes or `force=True`; keeps `GET /news/followed_stories` light without embedding `article_json`.
- Added HTTP endpoints `GET /news/story/article` (marking pinned stories read via `mark_followed_story_read` on open) and `POST /news/story/article/refresh` in [sidecar/satz_models.py](../../sidecar/satz_models.py) with token auth and locked-profile `403` guards.
- **Changed test expectation (`sidecar/test_satz_news.py:879`):** replaced `self.assertIn("New update", s_updated["summary_overview"])` in `test_pin_followed_story_auto_index_evolution_and_perspectives` with assertions against `synthesize_story_article(story_id=sid, allow_llm=False)` (`kind == "article"`, >= 2 sections, both `bbc.com` and `dw.com` refs) and updated `_synthesize_followed_story_overview` fallback rows from `"New update"` to `"Update"`, because per-item New tags move out of the article/reading view onto the story row header.
- Added [sidecar/test_news_story_article.py](../../sidecar/test_news_story_article.py) and registered it in [.github/workflows/ci.yml](../../.github/workflows/ci.yml).
- **M1 exit checks:**
  - `SATZ_MEMORY_KEYRING=1 SATZ_DISABLE_AUTO_NEWS_SYNC=1 .venv/bin/python -m unittest sidecar.test_news_story_article sidecar.test_satz_news sidecar.test_news_orchestration -v`: `46` tests ran (`4` in `test_news_story_article`, `17` in `test_satz_news`, `25` in `test_news_orchestration`), `46` OK.

## M2 · News IA overhaul

- Reduced News lanes to **Top stories** (`stories`) and **Pinned** (`tracked`, `top.news_tracked: "Pinned"`) across [src/types.ts](../../src/types.ts), [src/tabs.ts](../../src/tabs.ts), [src/chat.ts](../../src/chat.ts), [src/main.ts](../../src/main.ts), and [src/news.ts](../../src/news.ts).
  - Normalized legacy `"perspectives"` lane and `"news-lane:perspectives"` tab IDs via `normalizeRestoredNewsLane` / `normalizeRestoredTabId` in [src/news_article.ts](../../src/news_article.ts) (re-exported by [src/lock.ts](../../src/lock.ts)) and in `selectConversation` / `onOpenNewsLane` / `openNewsHome`.
- Replaced Top stories and Pinned cards with accessible `.art-acc-list` accordions (`Enter`/`Space` toggle + `ArrowUp`/`ArrowDown` focus navigation) and removed `/10` scores and family counts from the reading views:
  - Top stories shows prose summary first with `Read the full story` (`news.read_full_story`) loading `GET /news/story/article` (with `.art-skeleton`), Article/Timeline mode switch (`data-art-mode`), `See perspectives`, `Pin`, and `More` (`Refresh article`, `Open all sources`, `Show summary`, `Save`, `Ask in chat`, `Hide`).
  - Pinned auto-loads `GET /news/story/article`, marks unread stories read on open, offers Article/Timeline switching, `Unpin`, `See perspectives`, and `Refresh article` / `Open all sources`.
- Deleted `.reader-card` (`renderReaderOverlayHtml`, `newsReaderArticleId`, `newsReaderShowOriginal`) and standalone Perspectives lane CSS/DOM (`renderPerspectivesLaneHtml`, `.persp-*`, `.tracked-*` classes removed from [src/design-system/components.css](../../src/design-system/components.css) and [docs/design/COMPONENTS.yaml](../../docs/design/COMPONENTS.yaml)); registered `.art-acc-*`, `.art-skeleton`, `.art-skel-line`, `.art-skel-label`, `.art-mode-seg`, `.art-error-row`, `.art-persp-host` under `screen.news`.
- Extended `SatzNewsEngine.list_followed_stories` in [sidecar/satz_news.py](../../sidecar/satz_news.py) to include `body_text` (`[:8000]`) per update so inline `Read here` expands source text for both Top stories and Pinned articles; redirected `openChatNewsReader` in [src/main.ts](../../src/main.ts) to open Top stories with the story expanded, sources expanded, and target source row opened inline.
- Extended [scripts/design_probe.mjs](../../scripts/design_probe.mjs) (`--check-news` plus updated `--check-all-screens` assertions) and [scripts/news_article_check.mjs](../../scripts/news_article_check.mjs) (10th assertion covering `"perspectives"` -> `"stories"` lock-restore normalization).
- **Deviation (probe helper extraction):** Placed `normalizeRestoredNewsLane` / `normalizeRestoredTabId` in [src/news_article.ts](../../src/news_article.ts) and re-exported them from [src/lock.ts](../../src/lock.ts) so `scripts/news_article_check.mjs` can bundle and verify them with `esbuild` without pulling in Tiptap/`linkifyjs` shims.
- **M2 exit checks:**
  - `npm run build`: passed (194 modules transformed).
  - `node scripts/news_article_check.mjs`: passed (10 assertion groups).
  - `node scripts/design_probe.mjs --check-news --check-all-screens`: passed across all 4 matrix cases (`desktop-1200` light/dark and `mobile-390` light/dark; 22/22 desktop screens, 23/23 mobile screens, and all `--check-news` accordion/keyboard/article/timeline/read-here/pinned checks OK).
  - `node scripts/chat_results_check.mjs`: passed.
  - `node scripts/i18n_extract.mjs --check`: passed (2,868 catalog keys, 3,587 call sites, 0 errors).
  - `python3 scripts/design_lint.py`: passed (0 new violations, baseline 0).
  - `python3 scripts/validate_components_registry.py`: passed (75 components, 1307/1307 CSS classes registered, 0 deprecated usages).
  - `SATZ_MEMORY_KEYRING=1 SATZ_DISABLE_AUTO_NEWS_SYNC=1 .venv/bin/python -m unittest sidecar.test_satz_news -v`: 17 tests ran, 17 OK.
  - `.venv/bin/python scripts/dev_brain.py reindex && monitor`: `ok: true` (`planck`, 294 nodes, 790 edges, 0 stale/extra/broken).

## M3 · Inline perspectives sub-view

- Added structured v2 Perspectives engine methods in [sidecar/satz_news.py](../../sidecar/satz_news.py) (`stream_story_perspectives`, `get_story_perspectives_v2`, `_prepare_story_perspectives_inputs`, `_validate_perspectives_v2`, `_build_deterministic_perspectives_v2`, `_compute_metadata_blindspot`) and additive `perspectives_json` column on `satz_news_followed_stories`:
  - Reuses `_collect_topic_perspective_articles` across story updates and cluster sources with `u`/`a` ref IDs and `updates_hash` SHA-256 invalidation.
  - Enforces 2-4 thematic framings named strictly by source emphasis (blocking political leaning / `"left"` / `"right"` / `"bias"` tokens via `_BANNED_FRAMING_WORDS_RE`), assigns every source ref to exact one framing, copies headlines verbatim from source titles by `ref_id`, computes integer shares in Python summing cleanly to `100%` (Hamilton rounding), and computes deterministic geographic blindspots strictly from source registry metadata and TLDs (omitted `""` when `< 2` sources are regionally identifiable).
  - Persists `"v": 2` payloads in `satz_news_clusters.perspectives_json` (and `satz_news_followed_stories.perspectives_json` for standalone followed stories).
- Added SSE endpoint `POST /news/story/perspectives` in [sidecar/satz_models.py](../../sidecar/satz_models.py) (emits progress status events followed by one final JSON `"done": true` event; supports `stream: false`; enforces token auth, `404` on unknown IDs, and `403` when profile is locked) and `sidecarStreamStoryPerspectives` in [src/api.ts](../../src/api.ts).
- Added unboxed Ground News-style renderer `renderPerspectivesSubViewHtml` and `parsePerspectivesTopicPrompt` in [src/news_article.ts](../../src/news_article.ts) sharing citation ref tracking/pop-overs/sources expansion, token `--persp-4` in [src/design-system/tokens.css](../../src/design-system/tokens.css), `.art-persp*` CSS in [src/design-system/components.css](../../src/design-system/components.css) registered in [docs/design/COMPONENTS.yaml](../../docs/design/COMPONENTS.yaml), and live sub-view toggling in [src/news.ts](../../src/news.ts).
- Wired `openTopicPerspectivesInNews` in [src/main.ts](../../src/main.ts) (plus [src/state.ts](../../src/state.ts) `newsPerspectivesCache` and command-bar `perspectives on <topic>` routing) so chat/panel requests open News Top stories with the best-matching cluster expanded and its Perspectives sub-view open, or show `"No matching story yet"`.
- Added [sidecar/test_news_perspectives_v2.py](../../sidecar/test_news_perspectives_v2.py) (registered in [.github/workflows/ci.yml](../../.github/workflows/ci.yml)) and extended [scripts/design_probe.mjs](../../scripts/design_probe.mjs) (`--check-news` for Top stories + Pinned sub-views and chat `"perspectives on North Sea"` redirect) and [scripts/news_article_check.mjs](../../scripts/news_article_check.mjs) (11th assertion group).
- **M3 exit checks:**
  - `npm run build`: passed (194 modules transformed).
  - `node scripts/news_article_check.mjs`: passed (11 assertion groups).
  - `node scripts/design_probe.mjs --check-news --check-all-screens`: passed (`ok: true` across all 4 matrix cases: `desktop-1200` light/dark and `mobile-390` light/dark; 22 desktop screens, 23 mobile screens, Top stories + Pinned unboxed Perspectives toggles, and chat topic redirect).
  - `node scripts/chat_results_check.mjs`: passed.
  - `node scripts/i18n_extract.mjs --check`: passed (2,876 catalog keys, 3,603 call sites, 0 errors).
  - `python3 scripts/design_lint.py`: passed (0 new violations, baseline 0).
  - `python3 scripts/validate_components_registry.py`: passed (75 components, 1329/1329 CSS classes registered, 0 deprecated usages).
  - `SATZ_MEMORY_KEYRING=1 SATZ_DISABLE_AUTO_NEWS_SYNC=1 .venv/bin/python -m unittest sidecar.test_news_perspectives_v2 sidecar.test_satz_news -v`: `20` tests ran (`3` in `test_news_perspectives_v2`, `17` in `test_satz_news`), `20` OK.
  - `.venv/bin/python scripts/dev_brain.py reindex && monitor`: `ok: true` (`planck`, 294 nodes, 790 edges, 0 stale/extra/broken).

## M4 · Chat answer blocks

- Added `isChatAnswerBlocksEnabled` / `setChatAnswerBlocksEnabled` in [src/state.ts](../../src/state.ts) backed by `localStorage` flag `"chat.answer_blocks"` (default on).
- Added `renderAnswerBlocks(formattedHtml)` in [src/chat.ts](../../src/chat.ts) applied after `formatCitationsInText` on assistant messages in `renderMessageBlock` and `renderTaskCardBlock` when `chat.answer_blocks` is enabled:
  - Tokenizes fenced code blocks into `<pre><code>` and uses a balanced `<div>` tokenizer to preserve nested `<div class="table-wrap">` and `<div class="chat-email-reply">` cards untouched (unwrapping outer `<span>` wrappers cleanly so intro/outro text becomes `<p>`).
  - Converts paragraphs, `-`/`*` unordered lists, numbered lists, and `##`/`###` headings into `<p>`, `<ul>`, `<ol>`, and `<h4>` while preserving interactive citation chips, Brain citation chips, and `.inline-page-link` buttons.
- Updated `.msg-bot .msg-text` in [src/design-system/components.css](../../src/design-system/components.css) to `white-space: normal`, restricted `white-space: pre-wrap` to `.msg-bot .msg-text.is-raw`, `.msg-bot .msg-text pre`, `.msg-bot .msg-text code`, and `#streaming-msg-text`, and added block spacing rules on tokens (`--sp-1`/`--sp-2`/`--sp-3`/`--sp-6`); registered `.is-raw` under `organism.chat_thread` in [docs/design/COMPONENTS.yaml](../../docs/design/COMPONENTS.yaml).
- **Changed test expectation (`scripts/chat_results_check.mjs` §10):** updated the `.msg-bot .msg-text` regex assertion (formerly line 795) that previously required `.msg-bot .msg-text { ... white-space: pre-wrap }` to assert `.msg-bot .msg-text { ... white-space: normal }` plus `white-space: pre-wrap` restricted to `.is-raw`, `pre`, `code`, and `#streaming-msg-text`, matching the v0.50 M4 CSS contract; added §20 verifying headings/lists/paragraphs/tables/code/citations/flag-off behavior.
- **M4 exit checks:**
  - `npm run build`: passed (194 modules transformed).
  - `node scripts/chat_results_check.mjs`: PASS (all assertions including §10 and §20).
  - `node scripts/design_probe.mjs --check-chat`: passed (`ok: true` across all 4 matrix cases: `desktop-1200` light/dark and `mobile-390` light/dark).
  - `node scripts/i18n_extract.mjs --check`: passed (2,876 catalog keys, 3,603 call sites, 0 errors).
  - `python3 scripts/design_lint.py`: passed (0 new violations, baseline 0).
  - `python3 scripts/validate_components_registry.py`: passed (75 components, 1330/1330 CSS classes registered, 0 deprecated usages).

## M5 · Mail links & Workday HTML reliability

- **Root-cause instrumentation & branch finding:**
  - Stamped `data-body-source="translated|html|plain"` via `resolveMailBodySource` in [src/mail.ts](../../src/mail.ts) on both `renderEmailAccordionHtml` and the email tab iframe ([src/main.ts](../../src/main.ts)) plus `src/api.ts` / `src/types.ts` typing for extracted message `links`.
  - Prior DB inspection recorded in [tasks.md](../plans/v0.50-news-articles-and-polish/tasks.md) (flags only, no content copied) confirmed stored HTML (`has_html = 1`) and surviving `<a>` tags with no translation row; code audit identified both the plain-fallback branch (`mailMessageHtml[mid] = { html: "" }` permanently caching failed/empty HTML fetches, and missing late-HTML re-render of accordion/split frames) and named inline `text/html` MIME parts (`name=`/`filename=` without `Content-Disposition: attachment`) being treated as attachments instead of body HTML. (Live-GUI interactive check on the owner profile runs alongside M8 live checks.)
- **Fixes across all branches:**
  - [src/mail.ts](../../src/mail.ts) & [src/main.ts](../../src/main.ts): cleared `failedHtmlAttemptIds` instead of caching empty/failed HTML responses, re-rendered open accordion items and the split reading pane (`renderMailLaneView`) on late HTML arrival, matched safe `links` anchor texts onto clickable `<a>` elements in plain fallback, and rendered unmatched safe links under `"Links in this email"` (`mail.links_in_email` in [src/i18n/catalog.ts](../../src/i18n/catalog.ts)).
  - [sidecar/satz_mail.py](../../sidecar/satz_mail.py): extracted up to 50 safe (`http`/`https`/`mailto`, `text <= 200` chars) `links` onto `get_message_detail` via `_extract_safe_email_links_from_html`, linkified bare URLs/`mailto:` inside `<pre>` branches via `_linkify_pre_text_html`, kept `text/html` parts with `name=`/`filename=` and `""`/`"inline"` disposition as body HTML (`is_named_inline_html`), and excluded inline `cid:` images referenced by `full_html` from user attachments.
- **Tests & exit checks:**
  - Added `test_m5_workday_like_mime_named_html_inline_cid_links_and_pre_linkify` in [sidecar/test_mail_summary.py](../../sidecar/test_mail_summary.py), §11b in [scripts/chat_results_check.mjs](../../scripts/chat_results_check.mjs), and link verification in [scripts/design_probe.mjs](../../scripts/design_probe.mjs).
  - `SATZ_MEMORY_KEYRING=1 SATZ_DISABLE_AUTO_NEWS_SYNC=1 .venv/bin/python -m unittest sidecar.test_mail_summary sidecar.test_mail_news_search sidecar.test_satz_models -v`: `44` tests ran (`13` in `test_mail_summary`, `8` in `test_mail_news_search`, `23` in `test_satz_models`), `44` OK.
  - `npm run build`: passed (194 modules transformed).
  - `node scripts/chat_results_check.mjs`: PASS (including §11b plain fallback linking, `"Links in this email"`, `javascript:` rejection, and `data-body-source`).
  - `node scripts/design_probe.mjs --check-all-screens`: passed (`ok: true` across all 4 matrix cases: `desktop-1200` light/dark `22` screens each, `mobile-390` light/dark `23` screens each).
  - `node scripts/i18n_extract.mjs --check`: passed (2,877 catalog keys, 3,604 call sites, 0 errors).
  - `python3 scripts/design_lint.py`: passed (0 new violations, baseline 0).
  - `python3 scripts/validate_components_registry.py`: passed (75 components, 1330/1330 CSS classes registered, 0 deprecated usages).
  - `.venv/bin/python scripts/dev_brain.py reindex && monitor`: `ok: true` (`planck`, 294 nodes, 790 edges, 0 stale/extra/broken).

## M6 · Note export & OS share sheet

- **Sidecar export ([sidecar/satz_notes.py](../../sidecar/satz_notes.py) & [sidecar/satz_models.py](../../sidecar/satz_models.py)):**
  - Added `NotesManager.export_note(note_id_or_slug, *, fmt="md"|"zip", include_frontmatter=True, confirmed_private=False)` and `POST /notes/v2/export`:
    - Strips all `<!-- satz:... -->` / `<!-- /satz:... -->` comments and internal wrapper headers; keeps only safe minimal frontmatter (`title`, `tags`, `created`, `updated`, plus `source_url` when set), excluding `note_id`, `private`, `sensitive_reasons`, `chat_pinned`, `pinned`, `tier`, and internal attributes.
    - Renders action items under `## Action Items` and meeting transcripts under `## Transcript`; updated `render_note_markdown` to write `transcript` after non-transcript blocks so assets imported onto meeting notes stay parseable as asset blocks rather than trailing transcript lines.
    - Rewrites asset links to `images/<safe-file>` inside stdlib `zipfile` exports (deduping basename collisions, blocking `..`/outside-assets traversal, and enforcing the 64 MiB cap -> `413` `too_large`), or keeps original relative paths in `.md` with warning `"Images are not included; use Save with images"`.
    - Sanitizes filename stem from title (`<= 80` chars + `.md`/`.zip`) and enforces `409 confirm_required` when `private` or `sensitive_reasons` is set unless `confirmed_private: true`.
- **Rust native share sheet ([src-tauri/src/lib.rs](../../src-tauri/src/lib.rs), [src-tauri/Cargo.toml](../../src-tauri/Cargo.toml), [src-tauri/permissions/app-commands.toml](../../src-tauri/permissions/app-commands.toml)):**
  - Added Tauri command `share_file_native(filename, data_b64, anchor)` (registered in `generate_handler!` and `allow-app-commands`) writing to `<app_cache_dir>/share/<rand>/<filename>` via `std::fs::write` (closing file handles immediately, never calling fsync on read-only handles, and pruning temp dirs >= 24h old at startup).
  - macOS dispatches `NSSharingServicePicker` with `NSURL::fileURLWithPath:` on the main thread anchored relative to `contentView` bounds (converted via `compute_macos_share_anchor_rect`); Windows uses `IDataTransferManagerInterop` (`GetForWindow`, `DataRequested` with `GetDeferral()` + `StorageFile::GetFileFromPathAsync` + `SetStorageItems`, `ShowShareUIForWindow`) with `windows` `0.61.3` features + `windows-collections = "=0.2.0"`; Linux returns `unsupported`.
- **Frontend UI & telemetry ([src/notes_v2.ts](../../src/notes_v2.ts), [src/notes.ts](../../src/notes.ts), [src/main.ts](../../src/main.ts), [src/api.ts](../../src/api.ts), [src/state.ts](../../src/state.ts), [src/types.ts](../../src/types.ts), [src/i18n/catalog.ts](../../src/i18n/catalog.ts)):**
  - Added `#nv2-share-btn` / `#nv2-share-menu` in `.nv2-editor-acts` with `Save as Markdown...`, conditional `Save with images (.zip)...` (when assets exist), `Copy as Markdown`, and conditional `Share...` (macOS/Windows behind `notes.share_sheet`, default on).
  - Added in-app private/sensitive confirmation modal (`#nv2-export-confirm-modal`, mapping sensitivity codes to plain words with no matched text), autosave flush before export (`flushPendingNoteSaveV2`), and non-content `notes.export` telemetry (`fmt`, `size_bucket`, `private`, `outcome` only).
- **Deviation (`scripts/design_probe.mjs` clean reload after `allScreens`):** reloaded the mock page with onboarding dismissed at the end of `runAllScreensCheck` (after its empty-profile onboarding test) so combining `--check-all-screens` with `--check-notes-editor` starts the Notes check in an unlocked shell.
- **M6 exit checks:**
  - `SATZ_MEMORY_KEYRING=1 SATZ_DISABLE_AUTO_NEWS_SYNC=1 .venv/bin/python -m unittest sidecar.test_notes_export sidecar.test_notes_v2_model sidecar.test_notes_v2_assets sidecar.test_notes_v2_links sidecar.test_notes_v2_capture sidecar.test_notes_v2_search sidecar.test_notes_v2_assist sidecar.test_notes_v2_brain sidecar.test_telemetry -v`: `32` tests ran (`4` in `test_notes_export` + `28` across `test_notes_v2_*` and `test_telemetry`), `32` OK.
  - `cargo test --manifest-path src-tauri/Cargo.toml`: `94` passed, `0` failed (including `test_app_acl_manifest_parity`, filename/path traversal rejection, 24h cleanup, and macOS anchor rect).
  - `npm run build` (`194` modules) & `node_modules/.bin/tsc --noEmit`: passed (`0` errors).
  - `node scripts/i18n_extract.mjs --check`: passed (`2,905` keys, `3,628` call sites, `0` errors).
  - `python3 scripts/design_lint.py` (`0` violations) & `python3 scripts/validate_components_registry.py` (`75` components, `1332/1332` CSS classes registered, `0` deprecated usages).
  - `node scripts/design_probe.mjs --check-notes-editor --check-all-screens`: passed (`ok: true` across all 4 matrix cases: `desktop-1200` light/dark `22` screens, `mobile-390` light/dark `23` screens, `notesEditorCheck.ok: true`, `m6.ok: true`).
  - `.venv/bin/python scripts/security_audit.py scan --mode all`: OK (`935` files scanned, `0` findings).
  - `.venv/bin/python scripts/dev_brain.py reindex && monitor`: `ok: true` (`planck`, 294 nodes, 790 edges, 0 stale/extra/broken).

## M7 · Stop generation

- **Cooperative sidecar cancellation ([sidecar/satz_chat_guard.py](../../sidecar/satz_chat_guard.py), [sidecar/satz_web_harness.py](../../sidecar/satz_web_harness.py), [sidecar/satz_models.py](../../sidecar/satz_models.py), [sidecar/satz_eval_store.py](../../sidecar/satz_eval_store.py)):**
  - Added `STOPPED_CODE = "stopped"` and `cancel_event` support to `iter_with_stall_guard` (polls cancel every `min(hb, 0.2)` with unwind grace `min(1.5, max(0.35, float(stall_s)))`, flushes partial/done events without emitting `STALLED_MARKER`).
  - Extended `WebSearchSessionHarness` with `cancel_event`, `streamed_text_chunks`, `is_cancelled()`, and `partial_emitted_text()`, checked inside `_emit_delta`, `_dispatch_tool_call_inner`, `_dispatch_tool_calls_parallel`, Gemini/Anthropic/OpenAI SSE stream readers (closing `resp` and breaking `iter_lines()`), cloud tool loops, and local Gemma `stream_local_gemma_chat` (`_CancelStop(StoppingCriteria)` joined with `_ToolTagStop` so `gemma_infer_lock` releases cleanly).
  - Added `active_turns_lock` / `active_turns`, `register_active_turn`, `cancel_active_turn`, and `POST /chat/cancel` in [sidecar/satz_models.py](../../sidecar/satz_models.py); registered turns synchronously in `stream_chat`, set `cancel_ev` on `GeneratorExit`, flushed pending cloud partials, marked turn-created `waiting_confirm` tasks `"cancelled"` (`_consumed = True`, `confirm_token = ""`), emitted a final `{"done": True, "stopped": True, ...}` event with `turn_status = "stopped"`, and preserved `stopped` in `record_exchange` ([sidecar/satz_eval_store.py](../../sidecar/satz_eval_store.py)).
- **Frontend UI & fallback abort ([src/types.ts](../../src/types.ts), [src/i18n/catalog.ts](../../src/i18n/catalog.ts), [src/api.ts](../../src/api.ts), [src/chat.ts](../../src/chat.ts), [src/main.ts](../../src/main.ts)):**
  - Added `turnId` / `cancelling` on `ConvStreamState`, `chat.stop_generating` & `chat.stopped_by_user` i18n keys, `sidecarCancelChat(turnId)`, and `stopped` completion handling in `sidecarStreamChat`.
  - Kept `#chat-send-btn.stop` enabled during streaming, bound `Escape` in `#chat-composer-input`/`#chat-composer-box` and `onEscape` in [src/main.ts](../../src/main.ts), tracked per-conversation `activeChatTurns`, invoked `POST /chat/cancel` with a `1.5s` `AbortController.abort()` fallback in `stopStreamingTurn`, and rendered `"Stopped"` + `Retry` on partial text/citations/artifacts/cancelled tasks (preserving `"Stopped when Satz locked."` on lock aborts).
- **Tests & CI ([sidecar/test_chat_stop.py](../../sidecar/test_chat_stop.py), [.github/workflows/ci.yml](../../.github/workflows/ci.yml), [scripts/design_probe.mjs](../../scripts/design_probe.mjs)):**
  - Added `7` tests in `sidecar/test_chat_stop.py`, registered `sidecar.test_chat_turn_guard` and `sidecar.test_chat_stop` in `.github/workflows/ci.yml`, and extended `design_probe.mjs --check-chat` with `stopCheck` (enabled Stop button, click Stop, Escape Stop, distinct `turn_id`s, `"Stopped"`, `Retry`, composer re-enabled).
- **M7 exit checks:**
  - `SATZ_MEMORY_KEYRING=1 SATZ_DISABLE_AUTO_NEWS_SYNC=1 .venv/bin/python -m unittest sidecar.test_chat_stop sidecar.test_chat_turn_guard sidecar.test_web_harness sidecar.test_satz_models sidecar.test_evals_and_redteam -v`: `82` tests ran (`7` in `test_chat_stop`), `82` OK.
  - `./node_modules/.bin/tsc --noEmit && npm run build`: passed (`194` modules, `0` errors).
  - `node scripts/i18n_extract.mjs --check`: passed (`2,907` keys, `3,635` call sites, `0` errors).
  - `.venv/bin/python scripts/design_lint.py` (`0` violations) & `.venv/bin/python scripts/validate_components_registry.py` (`75` components, `1332/1332` CSS classes registered).
  - `node scripts/chat_results_check.mjs`: PASS.
  - `node scripts/design_probe.mjs --check-chat`: `ok: true` across all 4 matrix cases (`desktop-1200` light/dark & `mobile-390` light/dark, `stopCheck.ok: true`).

## M8 · Docs & release readiness

- **Onboarding impact ([src/i18n/catalog.ts](../../src/i18n/catalog.ts), [dev/docs/ONBOARDING.md](../docs/ONBOARDING.md)):**
  - Updated `"onboard.tour_news_body"` to plan §5 copy (no em/en dashes) describing Top stories articles and `See perspectives`.
  - Added v0.50 row in [dev/docs/ONBOARDING.md](../docs/ONBOARDING.md) feature coverage table; `ob.tour` row kept unchanged since it did not name Perspectives.
- **System docs & release gate ([dev/docs/SYSTEM_OVERVIEW.md](../docs/SYSTEM_OVERVIEW.md), [dev/agents/hooks/release_gate.py](../../dev/agents/hooks/release_gate.py)):**
  - Updated Mail, News, Frontend, Harness, and Knowledge/Mail/News/Notes rows to describe v0.50 articles, inline Perspectives, link-safe Mail extraction, safe note export/share, chat answer blocks, and cooperative turn cancellation.
  - Added `news_article_check.mjs` and the five new sidecar test modules (`test_news_story_article`, `test_news_perspectives_v2`, `test_notes_export`, `test_chat_turn_guard`, `test_chat_stop`) to `release_gate.py` alongside `.github/workflows/ci.yml`.
- **Decisions (D1–D7):**
  - `D1` Article contract: structured `ArticleDoc` JSON generated sidecar-side and rendered by `src/news_article.ts`; models never emit HTML or markdown for news.
  - `D2` References by stable ID (`u<article_id>` / `a<article_id>`), numbered by first appearance at render time (fixing off-by-family numbering).
  - `D3` Perspectives grouped strictly by emphasis/framing (blocking bias/leaning tokens), integer shares summing to `100%` computed in Python, verbatim source headlines, metadata-only blindspot.
  - `D4` `.reader-card` removed; reading source text happens inline inside the article's collapsed sources list (`Read here`).
  - `D5` Exporting private/sensitive notes requires an in-app confirmation modal (`409 confirm_required` -> `confirmed_private: true`), not a PIN.
  - `D6` Native share sheet gated behind `notes.share_sheet` (default on) for macOS and Windows only.
  - `D7` Structured chat answer blocks gated behind `chat.answer_blocks` (default on).
- **Deviations summary:**
  - `normalizeRestoredNewsLane` / `normalizeRestoredTabId` placed in `src/news_article.ts` (re-exported by `src/lock.ts`) so `scripts/news_article_check.mjs` bundles without Tiptap/`linkifyjs` shims.
  - `scripts/design_probe.mjs` reloads the mock shell with onboarding dismissed at the end of `runAllScreensCheck` so multi-flag probe runs start subsequent checks unlocked.
  - Synced `dev/agents/hooks/release_gate.py` with the new CI unittest modules and `news_article_check.mjs` in addition to `.github/workflows/ci.yml`.
- **All changed test expectations:**
  - `sidecar/test_satz_news.py` (`test_pin_followed_story_auto_index_evolution_and_perspectives`): updated assertion from `"New update"` substring in `summary_overview` to `synthesize_story_article(story_id=sid, allow_llm=False)` (`kind == "article"`, >= 2 sections, `bbc.com` + `dw.com` refs), and changed fallback row label `"New update"` -> `"Update"`.
  - `scripts/chat_results_check.mjs` (§10): updated `.msg-bot .msg-text` CSS check from `white-space: pre-wrap` on `.msg-bot .msg-text` to `white-space: normal` with `pre-wrap` scoped to `.is-raw`, `pre`, `code`, and `#streaming-msg-text`.
- **Mail branch finding:** recorded in M5 (synthetic DB audit verified `has_html = 1` + surviving `<a>` tags without translation rows; code audit identified permanent caching of failed/empty HTML fetches, missing late-HTML re-render, and named inline `text/html` MIME parts treated as attachments).
- **Measured latencies (synthetic host harness; live-profile timings remain part of live macOS QA):**
  - `SatzNewsEngine.synthesize_story_article` (`allow_llm=False`, 6-source synthetic story): `0.72 ms`; cached hit: `0.16 ms`.
  - End-to-end HTTP `TestChatStop` tests (including sidecar runtime setup/teardown): local fake `CancelStop` stop + immediate second turn `902.5 ms`; cloud mock 3-tool-round cancel `1742.6 ms`; `iter_with_stall_guard` cancel unwind `637.8 ms`.
  - Live `news_analyzer` model article generation time, Tauri WebView accordion expand timing, and live local GGUF / cloud SSE stop latency: pending manual macOS Dev live-profile QA.
- **Platform QA & final M8 verification status:**
  - **Automated macOS verification suite (after M8 edits):**
    - `.github/workflows/ci.yml` full CI `unittest` suite: `521` tests ran (`245.942s`), `OK` (`0` failures/skips).
    - `cargo test --manifest-path src-tauri/Cargo.toml`: `94` passed, `0` failed (`0.88s`).
    - `./node_modules/.bin/tsc --noEmit && npm run build`: `194` modules transformed, `0` errors (`1.37s`).
    - `node scripts/i18n_extract.mjs --check`: `Catalog keys: 2907, call sites: 3635, unused: 295, errors: 0`.
    - `python3 scripts/design_lint.py` (`0` violations) & `python3 scripts/validate_components_registry.py` (`75` components, `1332/1332` CSS classes registered, `0` deprecated usages).
    - `node scripts/news_article_check.mjs`: `PASS` (`11` assertion groups).
    - `node scripts/chat_results_check.mjs`: `PASS`.
    - `node scripts/unlock_panel_check.mjs`: `PASS`.
    - `node scripts/design_probe.mjs --check-news --check-chat --check-notes-editor --check-all-screens`: `ok: true` across all 4 matrix cases (`desktop-1200` light/dark & `mobile-390` light/dark).
    - `scripts/prepare_sidecar_bundle.py --check-locks` (`106` macOS/Linux, `84` Windows CPU) & `scripts/settings_chat_coverage_check.py` (`23` surfaces, `45` eval prompts): `PASS`.
    - `dev/agents/hooks/plan_onboarding_check.py --changed` (`3` gated plans OK) & `scripts/onboarding_surface_check.py --strict` (`15` doc steps, `15` shipped, `15` registered, `7` tour anchors OK).
  - **Manual macOS Dev live-profile QA & Windows CI/share-sheet verification:** manual live-profile QA remains with the owner; Windows build & CI run on GitHub Actions upon `main` / `v0.7.14` push.
