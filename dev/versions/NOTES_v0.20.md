# Satz v0.20 Notes: Hybrid Pre-Generation Search for Mail & News

Plan: [v1.md](../plans/v0.20-hybrid-mail-news-search/v1.md) · Checklist: [tasks.md](../plans/v0.20-hybrid-mail-news-search/tasks.md)

## Scope & Preserved Invariants
- Pre-generation hybrid search runs before final generation across all models (`Cloud`, local `gemma`, `planck (reader)`, `hertz (reader)`, `planck3 (web)`), with `src/main.ts` (`refersOpenMailTab`) ensuring `Use Planck instead` / reader models in Mail context route through `stream_chat` Mail search instead of bypassing to one open tab via `sidecarRunRead`.
- Strictly separated 2-char uppercase acronyms (`"IT"`, `"AI"`, `"EU"`) so case-insensitive FTS5 never runs `"IT"*` wildcards and word-boundary matching never falsely matches `"it"` in `"invitation"` or `"AI"` in `"said"`.
- Zero-hit specific Mail queries never silently dump `get_triage_set()` or unrelated open `mail:` tabs; instead they inject `[MAIL SEARCH: ...]` and report no matches cleanly (`_answer_with_planck_stream` and `stream_chat`).
- Kept sibling `../sgs` strictly read-only, reused `SatzBrain._get_encoder()` (`PlanckEncoder` / `planck13` with `HashEncoder` fallback), preserved Planck 3.0's trust-blind News reader and 30% personal trust cap (`0.7 * system + 0.3 * personal`), and scrubbed all raw subjects/bodies/queries/emails from telemetry (`("search", "pregen_retrieval")` logs counts, scores, and flags only).

## Milestone Log

### S1 · Shared Pre-Generation Query Analyzer & Hybrid RRF Core
- **Files:** `sidecar/satz_search.py`
- **Notes:** Implemented `damerau_levenshtein`, `analyze_search_query` (fuzzy stopword filtering catching typos like `"answert"`, strict uppercase acronym extraction, intent flags `is_triage_query`/`wants_reply_status`/`wants_calendar`/`wants_promos`/`sender_hints`, and controlled domain synonyms), `score_lexical_idf` (word-boundary IDF scoring with 1-edit fuzzy fallback), `encode_texts_normalized`/`encode_vec_i8`/`decode_vec_i8`/`cosine_top_k`, and `fuse_hybrid_candidates` (Reciprocal Rank Fusion + strict relevance gate preventing pure-semantic noise leakage when unresolved acronyms or strong lexical hits exist).

### S2 · Mail Pre-Generation Hybrid Search, Thread Expansion & Reader Fix
- **Files:** `sidecar/satz_mail.py`, `sidecar/satz_mail_pipeline.py`, `sidecar/satz_models.py`, `src/main.ts`
- **Notes:** Added `mail_embeddings` table to `mail.sqlite` and idempotent `MailManager.backfill_embeddings()` wired into `satz_mail_pipeline.py` (`process_single_message` and `_pipeline_worker_loop`). Upgraded `MailManager.search_messages()` with rarity-first FTS5 ladders, SQL acronym matching, semantic recall over `mail_embeddings`, cross-signal penalties (`is_calendar`/`ping`/`promotion`), and RRF relevance gating, plus fixed `find_unsubscribe_targets()` match-tier ordering (`explicit message_id` > `SQL LIKE` > `search_messages`). Upgraded `MailManager.query_mail_for_chat_context()` with `thread_id` sibling expansion and `return_meta`. Updated `stream_chat` and `_answer_with_planck_stream` for triage-only `get_triage_set()`, explicit no-match notes, and `refersOpenMailTab` guard in `src/main.ts`.

### S3 · News FTS5 + Planck13 Hybrid Search & Relevance-Preserving Ranking
- **Files:** `sidecar/satz_news.py`
- **Notes:** Added `satz_news_fts` (over `title`, `title_tr`, `snippet`, `snippet_tr`, `body_text`, `domain`, `topic_tags`) and `satz_news_embeddings` to `planck_store.sqlite` with FTS sync hooks on `upsert_article`, translation methods, and `recluster_and_rank`, plus idempotent `backfill_news_search_indexes()`. Implemented `SatzNewsEngine.hybrid_search_articles()` (BM25 + case-sensitive `GLOB` acronym recall + Planck13 cosine + RRF) and wired it into `search_stories()`, `_collect_topic_perspective_articles()`, and `_iter_news_evidence()`, replacing `LIMIT 200`/`LIMIT 260` substring scans. Fixed `ordered_sources` (`0.65 * relevance + 0.35 * trust_effective / 10` on non-briefing queries, filtering off-topic candidates `< 0.15`) and `need_live_web` cache checks.

### S4 · Pre-Generation Status, Telemetry & Eval Suite
- **Files:** `dev/agents/evals/mail_news_search_eval_cases.json`, `sidecar/test_mail_news_search.py`, `dev/versions/NOTES_v0.20.md`
- **Verification Summary:**
  - Created 22-case Mail + News eval suite (`dev/agents/evals/mail_news_search_eval_cases.json`) and end-to-end test suite (`sidecar/test_mail_news_search.py`).
  - Section 5 8-module unittest suite (`test_mail_news_search`, `test_satz_news`, `test_m18`, `test_web_harness`, `test_satz_models`, `test_unsubscribe_actor`, `test_evals_and_redteam`, `test_telemetry`): `71` tests passed in `183.041s`.
  - Additional regression check (`test_translation` + 3 Mail/News `test_speedups_and_skills` tests): `10` tests passed in `13.771s`.
  - Security audit (`scripts/security_audit.py scan`): `0` findings across `548` files.
  - Localization check (`node scripts/i18n_extract.mjs --check`): `0` errors (`1590` catalog keys, `2157` call sites).
  - Frontend build (`npm run build`): `tsc && vite build` passed cleanly (`35` modules transformed, built in `1.06s`).
  - Dev Brain (`dev_brain.py reindex`, `monitor`, `eval`): `0` broken links / `0` stale files (`132` nodes); `cases=17`, `hit@1=0.8824`, `recall@3=0.9412`, `recall@5=1.0`, `mrr=0.9265`, `avg_ms=180.25`, `passed=True`.
  - Live Windows GUI smoke test with live cloud API remains manual/unchecked in `tasks.md`.
