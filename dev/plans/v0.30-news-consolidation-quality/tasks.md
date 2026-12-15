# Tasks: `v0.30-news-consolidation-quality`

- **Plan:** [v1.md](v1.md)
- **Status:** Completed

## Checklist
- [x] Quantitative evaluation & plan (`v1.md`)
- [x] Stratified briefing window, rank rebalancing, URL slug FTS & `need_live_web` guard (`sidecar/satz_news.py`)
- [x] Break Brain `story` loop, fix ambiguous topic precision, sanitize keywords & expand gaming/sci-fi beats (`sidecar/satz_news.py`, `sidecar/satz_tools/news_settings.py`, `sidecar/satz_tools/fallback.py`)
- [x] Fix `faithful_news` section headers & Mistral/Magistral content parsing (`sidecar/satz_news.py`, `sidecar/satz_web_harness.py`, `sidecar/satz_models.py`)
- [x] Collapse news story cards by default in chat & fix inline bold-italic markdown links (`src/chat.ts`, `src/state.ts`, `src/design-system/components.css`)
- [x] Add Python & JS regression tests + run full `dev/agents/hooks/release_gate.py` & isolated DB benchmark
- [x] Re-index & evaluate `dev/brain/` (`dev_brain.py reindex && dev_brain.py eval`)
