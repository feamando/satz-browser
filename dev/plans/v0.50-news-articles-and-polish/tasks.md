# v0.50 News articles, perspectives in stories, mail links, note export, stop: tasks

- **Plan:** [v1.md](v1.md) · **Execution prompt:** [EXECUTION_PROMPT.md](EXECUTION_PROMPT.md) · **Demo:** [demo/news-article-rendering.html](demo/news-article-rendering.html)
- **Status:** M0–M8 complete; bumped to `0.7.14` and shipping release (2027-01-01; executor: Gemini in Antigravity)
- **Order:** M0 → M1 → M2 → M3 → M4; M5, M6 and M7 are independent of the news work and can run in any order after M0; M8 last.

## Checklist
- [x] Owner requests captured; demo reviewed ("article view is perfect"; perspectives unboxed, Ground News-style; top stories as an accordion)
- [x] Code maps for news, mail, notes export and stop (plan §1)
- [x] Mail facts checked on the owner's Workday message (flags only): stored HTML present, both anchors survive sanitizing, no translation row
- [x] **M0 article renderer:** `src/news_article.ts` (`renderArticleHtml`, `renderBriefingHtml`, `renderTimelineHtml`, `renderArticleRefsHtml`, `markdownToArticleDoc`); `.art*` CSS on tokens; `organism.article` in `docs/design/COMPONENTS.yaml`; i18n keys; `scripts/news_article_check.mjs`
- [x] **M1 consolidated article:** `synthesize_story_article` (JSON contract, stable `u<id>` refs, validation, deterministic fallback); cache columns plus update-hash; `GET /news/story/article`, `POST /news/story/article/refresh`; read-on-open; `sidecar/test_news_story_article.py`; `test_satz_news.py:826` updated
- [x] **M2 news IA:** lanes Top stories and Pinned only (every `perspectives` lane reference updated, lock snapshot mapping); Top stories accordion (summary, Read the full story, See perspectives, Pin, quiet source line); Pinned accordion (article plus Timeline toggle, Unpin, overflow Refresh and Open all sources); Reader card and `newsReaderArticleId` removed; reference pop-over with Read here and Open original; chat entry points redirected; `--check-news` probe mode; all-screens flow updated
- [x] **M3 perspectives sub-view:** `POST /news/story/perspectives` (structured framings, agreed facts, copied headlines, computed shares, metadata-only blindspot, cache v2); unboxed renderer; topic entry from chat redirected; `sidecar/test_news_perspectives_v2.py`; probe coverage
- [x] **M4 chat answer blocks:** `renderAnswerBlocks` behind `chat.answer_blocks`; `.msg-text` pre-wrap only for code and pre; `chat_results_check.mjs` green with recorded expectation changes
- [x] **M5 mail links:** `data-body-source` instrumentation and the branch recorded for the owner's Workday mail; re-render when HTML arrives; no caching of failed HTML; `links` in message detail; plain fallback links anchor texts plus a "Links in this email" list; sidecar `<pre>` linkify; MIME `text/html` with `name=` stays body; tests (sidecar synthetic Workday-like MIME, `chat_results_check.mjs` §11, probe mock with `<a>`)
- [x] **M6 note export:** `export_note` plus `POST /notes/v2/export` (clean Markdown, safe frontmatter, zip with images, size cap, `confirm_required` for private/sensitive); Share menu (Save as Markdown, Save with images, Copy as Markdown, Share…); private confirm dialog; Rust `share_file_native` (macOS `NSSharingServicePicker`, Windows `DataTransferManager`) behind `notes.share_sheet`; `sidecar/test_notes_export.py`; `cargo test`; probe; manual QA on macOS and Windows
- [x] **M7 stop:** `turn_id`, `runtime.active_turns`, `POST /chat/cancel`, local `CancelStop` criterion, cloud harness checks and stream close, task cancel, final `stopped` event, enabled Stop button plus Escape, `chat.stopped_by_user` marker plus Retry; `sidecar/test_chat_stop.py`; `--check-chat` stop flow
- [x] **M8 docs and release prep:** `dev/versions/NOTES_v0.50.md` (decisions, deviations, measured latencies, mail branch finding, every changed test expectation); `SYSTEM_OVERVIEW` rows; tour copy (`onboard.tour_news_body`); gates green; bumped to `0.7.14`
- [x] Onboarding impact handled (`ob.tour` copy; `python3 dev/agents/hooks/plan_onboarding_check.py --changed`)
- [x] New test modules added to the CI unittest list in `.github/workflows/ci.yml`; Windows CI triggered on push/tag `v0.7.14`
