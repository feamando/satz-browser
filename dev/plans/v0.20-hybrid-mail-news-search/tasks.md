# Tasks: `v0.20-hybrid-mail-news-search`

- **Plan:** [v1.md](v1.md)
- **Status:** Implemented (S1–S4 Automated Gates Verified)
- **Target Version:** `v0.5.5`

## Milestone S1 · Shared Pre-Generation Query Analyzer & Hybrid RRF Core (`sidecar/satz_search.py`)
- [x] Create `sidecar/satz_search.py` with `analyze_search_query` (fuzzy stopword filtering for typos like `"answert"`, strict uppercase 2-char acronym separation like `"IT"`/`"AI"`/`"EU"`, `is_triage_query` / `wants_reply_status` / `wants_calendar` / `wants_promos` / `sender_hints`, and controlled query-side synonym expansion).
- [x] Implement word-boundary IDF lexical scorer (`score_lexical_idf`) with case-aware acronym matching and 1-edit fuzzy fallback (eliminating `"it" in "invitation"` false positives).
- [x] Implement RRF hybrid fusion + strict relevance gate (`fuse_hybrid_candidates`) and compact `int8` embedding encode/decode + cosine top-K helper (`encode_vec_i8`, `decode_vec_i8`, `cosine_top_k`).

## Milestone S2 · Mail Pre-Generation Hybrid Search, Thread Expansion & Reader Fix
- [x] Add `mail_embeddings` table to `mail.sqlite` in `sidecar/satz_mail.py` plus incremental background `backfill_embeddings()` using `SatzBrain._get_encoder()` (Planck13 with hash fallback).
- [x] Upgrade `MailManager.search_messages()` to run rarity-first FTS5 recall (never wildcarding 2-char `"IT"*`), semantic recall over `mail_embeddings`, cross-signal reranking (`is_calendar`/`ping`/`promotion` penalties unless requested), and the relevance gate.
- [x] Upgrade `MailManager.query_mail_for_chat_context()` with thread-sibling expansion (`thread_id`) for reply/status queries and structured `return_meta` output.
- [x] Update `stream_chat()` in `sidecar/satz_models.py` so `get_triage_set()` only triggers on genuine triage queries, while zero-hit specific queries inject an explicit no-match retrieval note instead of unrelated mail.
- [x] Fix `src/main.ts` (`handleSendChatMessage`) so `Use Planck instead` / `planck (reader)` / `hertz (reader)` in Mail context runs pre-generation Mail hybrid search via `stream_chat` instead of bypassing to 1 open tab via `sidecarRunRead`, and make `_answer_with_planck_stream` report zero-match Mail cleanly (never falling back to web search or unrelated tabs).

## Milestone S3 · News FTS5 + Planck13 Hybrid Search & Relevance-Preserving Ranking
- [x] Add `satz_news_fts` (FTS5 over `title`, `title_tr`, `snippet`, `snippet_tr`, `body_text`, `domain`, `topic_tags`) and `satz_news_embeddings` to `planck_store.sqlite` in `sidecar/satz_news.py`, kept synced on RSS ingest/translation with idempotent backfill.
- [x] Implement `SatzNewsManager.hybrid_search_articles()` combining `satz_news_fts` BM25 (including `body_text`) + `satz_news_embeddings` cosine similarity via RRF.
- [x] Wire `hybrid_search_articles()` into `search_stories()`, `_collect_topic_perspective_articles()`, and `_iter_news_evidence()`, replacing `LIMIT 200`/`LIMIT 260` substring scans.
- [x] Fix `ordered_sources` in `_iter_news_evidence()` (`satz_news.py:3324-3332`) to preserve relevance alongside trust (`0.65 * relevance + 0.35 * trust_effective/10`) and filter off-topic articles on non-briefing queries.

## Milestone S4 · Pre-Generation Status, Telemetry & Eval Suite
- [x] Emit clear pre-generation retrieval SSE status messages and scrubbed `("search", "pregen_retrieval")` telemetry events (zero PII/raw content).
- [x] Create `dev/agents/evals/mail_news_search_eval_cases.json` (20+ Mail + News cases including the exact `"answert from IT re: hardware request"` scenario, synonym recall, calendar-noise penalty, zero-hit triage suppression, and News `body_text` + relevance-vs-trust ordering).
- [x] Add `sidecar/test_mail_news_search.py` covering S1–S4 end-to-end (including `planck (reader)` Mail pre-retrieval).
- [x] Run full sidecar unittest suite, `python scripts/security_audit.py scan`, `node scripts/i18n_extract.mjs --check`, and `npm run build`.
- [ ] Verify live on Windows with the exact screenshot query on both Cloud and `Use Planck instead`.
- [x] Record notes in `dev/versions/NOTES_v0.20.md` and run `python scripts/dev_brain.py reindex && python scripts/dev_brain.py monitor && python scripts/dev_brain.py eval`.
