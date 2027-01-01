# Execution prompt · v0.50 News articles, perspectives in stories, mail links, note export, stop (for Gemini in Antigravity)

You are implementing [v1.md](v1.md) in the `satz-browser` repository (Tauri 2 app: TypeScript UI in `src/`, Rust shell in `src-tauri/`, Python sidecar in `sidecar/`). Work through [tasks.md](tasks.md) milestone by milestone, in the order given there. Tick each item in `tasks.md` as you finish it and keep notes as you go in `dev/versions/NOTES_v0.50.md`. Do **not** commit, push, tag or bump the version unless the owner asks you to in the conversation.

Open [demo/news-article-rendering.html](demo/news-article-rendering.html) in a browser first. It is the approved visual target:
- option **A · Article** for a pinned story;
- **Top stories** as an accordion;
- the **perspectives** sub-view behind "See perspectives";
- option **C** as the Timeline toggle.

Match its structure and hierarchy using the app's design system, not the demo's literal CSS.

## 0. Ground rules (read before touching code)
1. **Working directory:** run every command from the repository root and use repo-relative paths (`sidecar/...`, `src/...`). Never `cd` into a subdirectory in a shell command. The project's hooks resolve paths from the project root, and a moved working directory breaks them.
2. **Python:** use `.venv/bin/python` (or `python3`); plain `python` may not be on PATH. Run sidecar tests with `SATZ_MEMORY_KEYRING=1`.
3. **Read first:** `dev/agents/INSTRUCTIONS.md`, `dev/agents/core_dev_flows.md`, then the skills listed in v1.md: `dev/agents/skills/satz-ui-design-i18n/SKILL.md` before any `src/` change, `satz-llm-routing-eval` before the generation prompts, `satz-tools-safety-boundary` before the stop work, `satz-privacy-telemetry` before export and telemetry, `satz-cross-platform-shell` before Rust. Run `python3 scripts/dev_brain.py search "<topic>" --neighbors` before each milestone.
4. **UI rules:**
   - tokens from `src/design-system/tokens.css` only (no raw colours or timings);
   - every user-visible string in `src/i18n/catalog.ts` through `t()`/`tCount()`, escaped with `escapeHtml(...)` in templates;
   - **no em dashes or en dashes** anywhere in UI copy;
   - RTL-safe (logical properties);
   - every new or changed CSS class registered in `docs/design/COMPONENTS.yaml`;
   - `scripts/design_lint_baseline.json` may only shrink.
5. **Line numbers in v1.md §1 are from 2026-12-31.** Re-locate each spot by its function name before editing.
6. **Synthetic data only** in tests and fixtures. Never copy the owner's real mail, notes or news into the repository. Real-data checks in the live app are observed and recorded as counts or behaviour in NOTES, never as content.
7. **Privacy and safety:**
   - generated text is rendered only through the escaping renderer;
   - model output is never trusted as HTML;
   - the Stop button must never confirm a gated action;
   - exporting a private or sensitive note requires the in-app confirmation (plan §3.9);
   - telemetry carries codes and buckets, never titles or text.
8. **Cross-platform lessons from 0.7.13** (Windows CI failed three times on code that passed on macOS):
   - never `os.fsync` a file opened read-only (open it `r+b`);
   - close every handle before renaming or deleting a file, and retry `os.replace` briefly on `PermissionError`;
   - when a server closes a socket, drain unread input first;
   - timing assertions in tests must allow 10× on CI (`10.0 if os.environ.get("CI") else 1.0`), keeping the strict target locally.
9. **New test modules:** add every new Python test module to the unittest list in `.github/workflows/ci.yml` (the long `-m unittest ...` line), or CI will never run it.
10. **Dev Brain:** after editing files under `dev/`, run `python3 scripts/dev_brain.py reindex && python3 scripts/dev_brain.py monitor`. The monitor must report `"ok": true` with empty `stale_files` and `extra_files`. Untracked work by other sessions (for example `dev/plans/v0.49-mobile-agent-prototype/` and `docs/design/mobile/`) must not be committed. If the index lists them, they must not end up in a commit either; tell the owner.

## 1. Milestones (exit checks are binding; plan §4 has the full table)

### M0 Article renderer (foundation)
- **Renderer:** create `src/news_article.ts` with the `ArticleDoc`, `ArticleSection` and `ArticleRef` types and the pure functions `renderArticleHtml`, `renderBriefingHtml`, `renderTimelineHtml`, `renderArticleRefsHtml` and `markdownToArticleDoc` (plan §3.1).
- **Markup:** references are `<sup class="art-ref"><button type="button" data-art-ref="ID">n</button></sup>` with a pop-over carrying **Open original** and **Read here**. The sources list is collapsed by default to one line.
- **CSS** in `src/design-system/components.css`: `.art`, `.art-eyebrow`, `.art-headline` (`--font-display`), `.art-dek`, `.art-byline`, `.art-lede`, `.art-section`, `.art-callout`, `.art-ref`, `.art-ref-pop`, `.art-sources`, `.art-brief-row`, `.art-tl`. Use a 66ch measure and `--lh-read`. Register all of them under a new `organism.article` in `docs/design/COMPONENTS.yaml`.
- **Check script:** add `scripts/news_article_check.mjs`. Model it on `scripts/unlock_panel_check.mjs`, which bundles the TypeScript module on the fly with `esbuild.build` and imports the bundle, so no app build is needed. It asserts:
  - HTML and script in every field are escaped;
  - refs are numbered by first appearance;
  - unknown refs are dropped;
  - sources are collapsed by default;
  - no raw `- ` or `**` reaches the output;
  - no em or en dashes appear in rendered copy;
  - B and C render from the same doc;
  - `markdownToArticleDoc` turns a bulleted overview with `[n]` into paragraphs with refs.
- **Verify:** `npm run build && node scripts/news_article_check.mjs && node scripts/i18n_extract.mjs --check && python3 scripts/design_lint.py && python3 scripts/validate_components_registry.py`.

### M1 Consolidated article per story
- **Generator:** in `sidecar/satz_news.py`, add `synthesize_story_article(story_id=None, cluster_id=None, *, force=False, allow_llm=True)`. Use the plan §3.2 prompt verbatim as a starting point. Model roles: `news_analyzer`, then `news_reader`, then `chat`, called through the existing role-completion helper used by `_synthesize_followed_story_overview`.
- **Validation:** validate the JSON, keep stable `u<update_id>` or `a<article_id>` refs, strip unknown refs, cap sizes, and use the deterministic fallback on any failure or when there is no generative model.
- **Cache:** add the columns `article_json`, `article_model`, `article_updates_hash` and `article_generated_at` through the existing additive migration helpers. For plain clusters, add a small keyed table. Regenerate when the ref-id hash changes or on force.
- **Routes:** add `GET /news/story/article` and `POST /news/story/article/refresh` in `sidecar/satz_models.py`, next to the existing `/news/followed_stories/*` routes, with the same auth and lock checks. Opening a pinned article marks it read.
- **Tests:** add `sidecar/test_news_story_article.py`:
  - newest-first sections;
  - all refs valid;
  - garbage JSON falls back;
  - the no-model path yields a valid doc;
  - hash-based regeneration;
  - both the cluster and the story path.
- **Existing test:** update `sidecar/test_satz_news.py` (the assertion on "New update" in `summary_overview`) to the new contract and record the change in NOTES.

### M2 News information architecture
- **Lanes:** Top stories and Pinned only. Remove the `perspectives` lane everywhere listed in plan §3.3: `src/tabs.ts`, `src/types.ts`, `src/lock.ts` (map a saved `"perspectives"` lane to `"stories"`), `src/main.ts` lane routing and `onOpenNewsLane`, and the `src/chat.ts` jump buttons.
- **Top stories accordion** (in the News lane only; the chat card keeps its markup when `inChat`):
  - **Collapsed row:** headline in the display face, a one-line dek, and a quiet meta line.
  - **Expanded:** the summary from cluster data, with no new LLM call on expand. Its footer has **Read the full story** (loads the M1 article in place, with a skeleton and "Writing the full story…"), **See perspectives**, **Pin**, and the quiet source line.
  - **State:** keep the open set in `state.newsExpandedClusterIds` (a Set), and use buttons with `aria-expanded` and `aria-controls`. Enter and Space toggle; ArrowUp and ArrowDown move focus.
- **Pinned accordion:**
  - **Collapsed row:** headline, unread badge, meta line.
  - **Expanded:** the article, an **Article | Timeline** toggle, and a footer with **See perspectives**, **Unpin** and an overflow menu (**Refresh article**, **Open all sources**).
  - **Removed:** the "Source updates" list, the per-update rows, and the scores and family counts in the reading view.
- **Reader card:** delete `renderReaderOverlayHtml` and `newsReaderArticleId`.
  - **Read here:** expands the source's cleaned text inline inside the article's sources list, as an accordion item, using the existing reader text endpoint. Translate stays as a small action there.
  - **From chat:** redirect `openChatNewsReader` to Top stories with that story expanded and that source expanded.
- **Probe:** add a `--check-news` mode to `scripts/design_probe.mjs`, mocking `/news/story/article` and the new perspectives route. It asserts:
  - expand and collapse by click and keyboard;
  - no `.reader-card`;
  - no "/10" score text and no family-count text inside `.art`;
  - sources collapsed by default;
  - Read here expands inline;
  - the Timeline toggle works;
  - a saved `perspectives` lane restores to Top stories.
- **Existing flow:** update the all-screens flow (two lane tabs).
- **Verify:** `node scripts/design_probe.mjs --check-news --check-all-screens`.

### M3 Perspectives sub-view
- **Endpoint:** add `POST /news/story/perspectives {story_id|cluster_id}`. Reuse `stream_topic_perspectives` article collection and stream status lines as today, then send one final JSON event in the plan §3.5 shape.
  - **Shares** are computed in Python from the `source_ref_ids` counts.
  - **Headlines** are copied from source titles by ref id.
  - **Framing labels** describe what a source leads with and never name a political leaning.
  - **Blindspot** comes from source metadata only (outlet region or TLD), and is omitted when the metadata is thin.
  - **Cache:** in `satz_news_clusters.perspectives_json` with `"v": 2`.
- **Renderer:** unboxed, like the demo: a coverage bar plus a key, "What every source agrees on", one section per framing (colour dot, share, summary paragraph, 1-3 `<q>` headlines with outlet and age), and a Blindspot line. Framing colours come from tokens. It opens below the story's summary or article and is toggled by **See perspectives** / **Hide perspectives**.
- **Chat entry:** "perspectives on <topic>" opens News with the best-matching cluster expanded and its sub-view open, or shows "No matching story yet".
- **Tests:** add `sidecar/test_news_perspectives_v2.py`:
  - shares equal the ref counts and sum to 100%;
  - headlines are real titles;
  - no "left", "right" or "bias" in the labels the code produces;
  - blindspot only from metadata.
- **Probe:** extend `--check-news` to open and close the sub-view from both lists.

### M4 Chat answer blocks
- **Function:** add `renderAnswerBlocks(text)`, used for assistant messages after `formatCitationsInText`. It turns paragraphs, `-`/`*` and numbered lists, and `##`/`###` headings into `<p>`, `<ul>`/`<ol>` and `<h4>`, keeping citation chips, tables, links and email blocks unchanged.
- **CSS:** `.msg-text` keeps `pre-wrap` only for code and pre blocks.
- **Flag:** `chat.answer_blocks`, default on, following the existing flag pattern in `src/state.ts` (for example `isChatArtifactsEnabled`).
- **Verify:** `node scripts/chat_results_check.mjs` stays green; record any expectation you change, and why, in NOTES.

### M5 Mail links
1. **Instrument first:** set `data-body-source="translated|html|plain"` on the `iframe.email-frame` in `renderEmailAccordionHtml` (`src/mail.ts`) and in the email tab path (`src/main.ts`).
   - **Find the branch:** run the dev app, open the owner's Workday notification email ("A Task Awaits You: Approval by Manager …"), and record the attribute value in NOTES. Do not copy any of its content into the repo.
   - **Known facts** (plan §1.2): stored HTML is present, both anchors survive `sanitize_email_html`, and there is no translation row. So `plain` is the most likely value.
2. **Fixes (all of them, whatever the branch was):**
   - re-render the open item when its HTML arrives after the first render;
   - do not cache a failed or empty HTML result;
   - add `links: [{text, href}]` (safe schemes, at most 50) to `get_message_detail`, extracted from the stored HTML with the existing anchor parser;
   - in the plain fallback, link the first occurrence of each anchor text and list the unmatched anchors under "Links in this email";
   - linkify bare URLs in the sidecar `<pre>` branches;
   - treat a `text/html` part with `name=` or `filename=` but no `attachment` disposition as the body.
3. **Tests:**
   - **Sidecar:** a synthetic Workday-like MIME (table layout, two `https://` anchors, inline `cid:` PNG, html part with `name=`) gives `has_html=1`, no html attachment, `links` with both hrefs, and sanitized HTML containing both. A plain-only URL gives `<a href` in the `<pre>`.
   - **Frontend:** in `scripts/chat_results_check.mjs` §11, the plain fallback with `links` produces anchors, `data-body-source` is correct, and late HTML triggers a re-render.
   - **Probe:** add an `<a>` to the design-probe mail mock.

### M6 Note export
- **Sidecar:** add `export_note(note_id, *, fmt="md"|"zip", include_frontmatter=True)` to `sidecar/satz_notes.py` and `POST /notes/v2/export` (plan §3.9).
  - **Clean Markdown:** strip `<!-- satz:... -->` comments and keep safe frontmatter only (`title`, `tags`, `created`, `updated`, `source_url`).
  - **Assets:** zip with `images/`, capped at 64 MiB.
  - **Privacy:** return `409 confirm_required` for private or sensitive notes unless `confirmed_private: true`.
- **UI:** a **Share** button (`share` icon) in the note header (`src/notes_v2.ts` `.nv2-editor-acts`) opens a menu: **Save as Markdown…**, **Save with images (.zip)…** (only when the note has assets), **Copy as Markdown**, and **Share…** (macOS and Windows, flag `notes.share_sheet`).
  - **Saving:** through the existing `saveExportedFileToDisk` (`src/main.ts`), reached via a new `onExportNote` in `NotesViewActions` (`src/notes.ts`).
  - **Confirmation:** private or sensitive notes get the in-app confirm dialog (copy in plan §3.9, reason codes named in plain words, never matched text).
- **Rust:** add `share_file_native(filename, data_b64, anchor)` in `src-tauri/src/lib.rs`, registered with the other commands.
  - **macOS:** `NSSharingServicePicker` on the main thread, anchored at the button rect (convert CSS pixels to points with the window scale factor).
  - **Windows:** `IDataTransferManagerInterop`, a `StorageFile` and `ShowShareUIForWindow`. Add the needed `windows` crate features and check their names against `Cargo.lock`.
  - **Linux:** return `unsupported`.
  - **Temp files:** write under `app_cache_dir/share/<uuid>/`; clean up anything older than 24 h at startup.
- **Tests:** add `sidecar/test_notes_export.py` and `cargo test` cases for argument and path validation. Extend the `--check-notes-editor` probe (menu, private confirm, mocked save). Do manual QA on macOS (Mail, AirDrop, Notes) and Windows (Mail, Nearby Sharing) and record the outcomes in NOTES.

### M7 Stop generation
- **Client:** generates `turn_id` (uuid v4) and sends it with `POST /chat`.
- **Sidecar:** tracks `runtime.active_turns[turn_id] = threading.Event()` and removes the entry in `finally`. Add `POST /chat/cancel {turn_id}`, which sets the event and returns `{ok, found}`. Client disconnect (`GeneratorExit`) sets it too.
- **Local Gemma:** add a `CancelStop` `StoppingCriteria`, listed next to `_ToolTagStop`, so `generate` stops within a token or two and releases `gemma_infer_lock`.
- **Cloud** (`stream_cloud_chat` / `generate_cloud_response` / web-search harness): check the event before every provider call, between tool rounds and before every tool. Break and close httpx streams when it is set. Never start a gate step after a cancel.
- **Final event:** `{"done": true, "stopped": true, ...}` with the partial answer and the `source_ids` cited so far. Tasks in `waiting_confirm` created by this turn become `cancelled` and are returned. The eval exchange status is `"stopped"`.
- **UI:** enable the existing stop button (`src/chat.ts`, the `send stop` markup) while the conversation streams, with `aria-label` "Stop generating". **Escape** in the composer stops too.
  - **On stop:** call `/chat/cancel`, then abort the fetch if no `done` event arrives within 1.5 s.
  - **Keep the partial:** keep the partial text, citations and artifacts, and save the message with a new `chat.stopped_by_user` marker ("Stopped") and a **Retry** action that resends the same user message.
  - **Per conversation:** stopping one conversation never affects another.
- **Tests:** add `sidecar/test_chat_stop.py`:
  - a local fake stops within 2 steps and a second turn starts immediately;
  - a cloud mock with 3 tool rounds stops after the current round with no further provider call;
  - a `waiting_confirm` task becomes `cancelled`;
  - an unknown turn returns `found:false`;
  - a disconnect sets the event.

  Then extend the `--check-chat` probe with a slow mocked stream: the stop button is enabled, click and Escape both work, `/chat/cancel` is called with the turn id, "Stopped" and Retry are shown, and the composer is enabled again.

### M8 Docs and release prep (Onboarding impact)
- **Onboarding impact** (plan §5, verdict `affects` `ob.tour`): change `onboard.tour_news_body` in `src/i18n/catalog.ts` to the copy given in plan §5 (no dashes) and update the `ob.tour` row in `dev/docs/ONBOARDING.md` if it names Perspectives. Run `python3 dev/agents/hooks/plan_onboarding_check.py --changed` and `python3 scripts/onboarding_surface_check.py --strict`.
- **Docs:**
  - update the news and mail rows in `dev/docs/SYSTEM_OVERVIEW.md`;
  - complete `dev/versions/NOTES_v0.50.md`: decisions, deviations, every changed test expectation with its reason, the mail branch finding, measured latencies (article generation time with the configured `news_analyzer` model, accordion expand time, stop latency for local and cloud), and the QA outcomes per platform.
- **Gates:** all green before you report done (§2).
- **Release:** ask the owner before running `.venv/bin/python scripts/release_version.py bump fix --notes "..."` to `0.7.14`, `python3 dev/agents/hooks/release_gate.py`, the builds, and any commit, tag or push.

## 2. Verification (run all, from the repo root; report the results with counts)
```
SATZ_MEMORY_KEYRING=1 .venv/bin/python -m unittest sidecar.test_news_story_article sidecar.test_news_perspectives_v2 sidecar.test_notes_export sidecar.test_chat_stop sidecar.test_mail_summary sidecar.test_satz_news sidecar.test_news_orchestration sidecar.test_chat_turn_guard sidecar.test_web_harness sidecar.test_satz_models
SATZ_MEMORY_KEYRING=1 .venv/bin/python -m unittest $(grep -o '"\$PY_BIN" -m unittest [^\n]*' .github/workflows/ci.yml | head -1 | sed 's/"\$PY_BIN" -m unittest //; s/ -v$//')
npm run build && node_modules/.bin/tsc --noEmit
node scripts/i18n_extract.mjs --check && python3 scripts/design_lint.py && python3 scripts/validate_components_registry.py
node scripts/news_article_check.mjs && node scripts/chat_results_check.mjs && node scripts/unlock_panel_check.mjs
node scripts/design_probe.mjs --check-news --check-chat --check-notes-editor --check-all-screens
cargo test --manifest-path src-tauri/Cargo.toml
python3 scripts/security_audit.py scan
python3 scripts/settings_chat_coverage_check.py
python3 dev/agents/hooks/plan_onboarding_check.py --changed
python3 scripts/dev_brain.py reindex && python3 scripts/dev_brain.py monitor
```
Then do the live-app checks in plan §6, in a macOS dev build with a real profile:
- **News:** expand and collapse, read an article, references and Read here, perspectives from both lists, no Perspectives tab.
- **Mail:** the Workday mail's links are clickable, and `data-body-source` is recorded.
- **Notes:** export `.md` and `.zip`; share via AirDrop or Mail.
- **Stop:** stop a local and a cloud answer, then send a new message immediately.

Windows is verified through CI and, for the share sheet, on a Windows machine.

## 3. Definition of done
- **Exit checks:** every exit check in plan §4 passes and every box in `tasks.md` is ticked.
- **Requirements met:**
  - no generated news text renders as raw markdown;
  - sources never outweigh the article;
  - the Perspectives tab is gone;
  - mail links work in every branch;
  - note export works on macOS and Windows;
  - Stop works for local and cloud turns.
- **NOTES:** `dev/versions/NOTES_v0.50.md` records results, numbers and deviations; postmortems for real defects go to `dev/agents/evals/error_log.jsonl`.
- **Nothing left behind:** no commit, tag, push or version bump without the owner's go-ahead.
