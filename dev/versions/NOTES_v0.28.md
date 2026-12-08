# Satz v0.28 Notes: Interest-Driven Source Capture & Scalable Indexing (`v0.6.1`)

- **Plan:** [dev/plans/v0.28-interest-driven-source-capture/v1.md](../plans/v0.28-interest-driven-source-capture/v1.md)

## Summary of Changes
1. **Starter feed status accuracy (`user_override` vs untouched defaults):**
   - Added `user_override` (`'' | 'paused' | 'enabled'`) to `satz_news_feeds` in [sidecar/satz_news.py](../../sidecar/satz_news.py) and enabled untouched core starter news outlets in [news_registry_overlay.json](../../sidecar/config/news_registry_overlay.json) with a one-time idempotent migration (`news_starter_unpaused_v2`).
   - Updated [src/news.ts](../../src/news.ts) so unsubscribed/unmatched feeds not explicitly paused by the user render as `Available` instead of `Paused`.
2. **Interest-driven discovery across trust registry & visited sites:**
   - Added `satz_news_domain_probes` (14-day negative cache for domains without RSS and exponential backoff on transient failures), `feed_eligible_categories`, `category_beats`, and `domain_beats`.
   - Added `sync_interest_driven_sources()` to combine tracked topics (`satz_news_topics`), inferred local signals (`build_local_interest_signals`, `TopicSignalCollector`), and repeatedly visited domains (`satz_domain_visits`), matching curated feeds and trickle-probing unmapped feed-eligible outlets while filtering out non-feed reference/spam/authoritarian domains.
   - Added passive `<link rel="alternate">` RSS/Atom extraction in `ingest_page()` -> `capture_feed_links_from_page()` (zero blocking HTTP on `/ingest`, asynchronous background validation or candidate queueing when learning is active), `/news/feeds/bulk` (`sidecar/satz_models.py`, `src/api.ts`), toolbar bulk actions (`src/news.ts`), and `news_settings_capture_interest_sources` News Settings chat tool (`sidecar/satz_tools/news_settings.py`, `sidecar/satz_tools/fallback.py`, `sidecar/satz_web_harness.py`).
3. **Scale-safe polling, indexing, retention pruning & clustering:**
   - Added category-tiered polling cadence (`6h` for slower science/health/agency feeds vs `1h` for breaking news) and `45`-feed staleness-first batches per sync pass.
   - Added `prune_old_news_articles(max_age_days=30)` inside `refresh_news_feeds()` so unpinned articles older than 30 days (along with `satz_news_fts`, `satz_news_embeddings`, `satz_news_translations`, and empty unlinked clusters) are pruned while preserving followed-story updates and Brain-synced clusters.
   - Upgraded `recluster_and_rank()` from raw `LIMIT 500` to stratified per-domain partitioning (`<= 12` per domain, cap `2000`) with an inverted token lookup.
4. **Core UX defaults (`v0.6.1`):**
   - Defaulted Start/Command search bar Web search ON (`src/state.ts`, `src/main.ts`, keeping Mail/Drives/Notes opt-in) and collapsed referenced email lists in chat by default (`src/chat.ts`).
