# Tasks: `v0.22-news-orchestration-dynamic-sources`

- **Plan:** [v1.md](v1.md)
- **Status:** Complete (N1-N5; live Windows smoke test pending)
- **Target Version:** `v0.5.6`

## Milestone N1 · News Settings Isolation, Error Clarity, Multi-Topic Batching & Clean Suggestions
- [x] Strip unrelated open browser tabs from `settings` and `news_settings` turns in `src/main.ts` (`handleSendChatMessage`) and `sidecar/satz_models.py` (`stream_chat`) unless explicitly referenced by the user.
- [x] Replace opaque `(RuntimeError)` in `settings_cloud_fallback` (`sidecar/satz_models.py:6864`) with a concise scrubbed HTTP/timeout reason, and avoid stale fallback slug preferences when valid configured models exist.
- [x] Upgrade `news_settings_manage_topic` (`sidecar/satz_tools/news_settings.py`) to support batch `topics: [{name, keywords[]}]`, clean common typos (`hitstory`/`hiustory`), trigger recluster/sync, and emit a `news_settings_status_card`.
- [x] Fix `_TOPIC_CATALOG` (remove `"general"` tag, broaden beat taxonomy) and `_build_topic_suggestions` (word-boundary matching via `satz_search`, clean headline truncation, near-duplicate cluster dedup, stopword-filtered keywords).
- [x] Upgrade `maybe_fallback_news_settings_cards` (`sidecar/satz_tools/fallback.py`) with a deterministic multi-intent parser handling explicit multi-topic adds + matching dynamic source suggestions + trust + story follow requests.

## Milestone N2 · Dynamic Source Discovery & Live RSS/Atom Autodiscovery
- [x] Implement SSRF-safe `discover_rss_feeds_for_url()` in `sidecar/satz_news.py` (`<link rel="alternate">` RSS/Atom extraction, `/feed`/`/rss`/`/atom.xml` probe, `parse_feed_xml` validation, language detection, Trust Registry scoring).
- [x] Implement `discover_sources_for_topics()` combining a broadened beat-to-outlet seed directory + live scrubbed web search & parallel `discover_rss_feeds_for_url` (`5.5s` bounded timeout) for arbitrary user niches.
- [x] Add idempotent `topic_tags_json` and `source_origin` columns to `satz_news_feeds`, and upgrade `add_or_toggle_feed()` to auto-discover/validate feeds from homepage URLs or domains.
- [x] Upgrade `news_settings_suggest_sources` and `news_settings_manage_source_feed` to use dynamic discovery + batch feed enabling.

## Milestone N3 · Followed Stories, Perspective Comparison & Multi-Intent Prompt Orchestration
- [x] Add `news_settings_manage_followed_story` (`follow` / `list` / `unpin` / `refresh`) to `sidecar/satz_tools/news_settings.py` (with confirm gate on destructive remove/unpin and immediate `sync_followed_stories`).
- [x] Add `news_settings_compare_perspectives` tool (`_collect_topic_perspective_articles` + preview card with `[Open Perspectives]` jump action).
- [x] Update `build_cloud_web_system_addendum` (`sidecar/satz_web_harness.py`) for `news_settings` multi-intent orchestration across topics, dynamic sources, trust, and story tracking/comparison, and allow `"low"` effort on multi-clause `news_settings` prompts in `resolve_effort_level`.

## Milestone N4 · Audit & Upgrade Satz News Search, Indexing & Major Functionalities
- [x] Fix `refresh_news_feeds()` ordering (`sidecar/satz_news.py:1706-1724`): run `backfill_news_search_indexes()` and FTS row sync **before** `recluster_and_rank()` and `sync_followed_stories()`.
- [x] Upgrade `recluster_and_rank()` to `LIMIT 500` and replace raw substring `kw in cluster_hay` topic matching with word-boundary lexical scoring + Planck13 semantic similarity (`satz_news_embeddings`).
- [x] Refactor `sync_followed_stories()` (`L5354-5448`) to use `hybrid_search_articles()` (`satz_news_fts` + `satz_news_embeddings`) instead of the `LIMIT 400` Python overlap loop.
- [x] Add fair rotation cursor (`satz_meta["news_topic_query_cursor"]`, `limit=6`, zero-cluster topics prioritized first) to `_build_scrubbed_topic_queries()`.
- [x] Trigger immediate `recluster_and_rank()` on `manage_topic` and `set_domain_trust` updates so Top, For You, Following, and Perspectives lanes stay fresh.

## Milestone N5 · Frontend Card Wiring, Tests & Closeout
- [x] Wire `matched_topics` badges + 1-click dynamic feed subscribe on `news_source_suggestions_card`, followed-stories summary on `news_settings_status_card`, and `[Open Perspectives]` action on `news_perspectives_preview_card` (`src/chat.ts`, `src/news.ts`, `src/design-system/components.css`, `src/i18n/catalog.ts`).
- [x] Add `sidecar/test_news_orchestration.py` covering N1–N4 end-to-end (including the exact gaming/scaleups/cyberpunk/Japan/history/sci-fi prompt in both cloud and fallback modes).
- [x] Run full verification suite: `unittest`, `python scripts/security_audit.py scan`, `node scripts/i18n_extract.mjs --check`, `npm run build`, and `cargo test --manifest-path src-tauri/Cargo.toml`.
- [x] Record notes in `dev/versions/NOTES_v0.22.md` and run `python scripts/dev_brain.py reindex && python scripts/dev_brain.py monitor && python scripts/dev_brain.py eval`.
