# Tasks: `v0.28-interest-driven-source-capture`

- **Plan:** [v1.md](v1.md)
- **Status:** Complete

## Checklist
- [x] Design & plan documentation (`v1.md`)
- [x] Add `user_override`, `satz_news_domain_probes`, and expanded curated `registry_beat_feeds` + `category_beats`
- [x] Implement `sync_interest_driven_sources`, trickle prober, tiered polling, chunked index backfill, and stratified clustering in `sidecar/satz_news.py`
- [x] Wire `/news/feeds/bulk` + Sources toolbar batch actions and `Available` vs `Paused` status in `sidecar/satz_models.py`, `src/api.ts`, `src/news.ts`, and `src/i18n/catalog.ts`
- [x] Add unit/integration tests and pass `dev/agents/hooks/release_gate.py`
- [x] Update `dev/versions/` release notes/snapshot and reindex/eval `dev/brain/`
