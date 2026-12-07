#!/usr/bin/env python3
"""
Milestone S1-S4 End-to-End Test & Eval Suite for Hybrid Mail & News Search (v0.20):
- S1: Query analyzer, acronym boundary checks ("IT" vs "invitation", "AI" vs "said"),
  Damerau-Levenshtein 1-edit typo matching, int8 quantization & RRF fusion
- S2: Mail `mail_embeddings` idempotent backfill, rarity-first FTS5 + semantic hybrid search,
  thread-sibling expansion, calendar/ping/promo penalties, zero-hit triage suppression,
  and `planck (reader)` / `hertz (reader)` + Cloud pre-generation Mail search parity
- S3: News `satz_news_fts` (`body_text` + translations) & `satz_news_embeddings` backfill,
  `hybrid_search_articles`, `search_stories`, `_collect_topic_perspective_articles`,
  `_iter_news_evidence` `need_live_web`, off-topic filtering, and relevance+trust ranking
- S4: SSE pre-generation retrieval status, scrubbed `("search", "pregen_retrieval")`
  telemetry (zero PII/raw content), and all 22 cases in `dev/agents/evals/mail_news_search_eval_cases.json`
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("SATZ_MEMORY_KEYRING", "1")
os.environ.setdefault("SATZ_DISABLE_AUTO_NEWS_SYNC", "1")

SIDECAR_DIR = Path(__file__).resolve().parent
REPO_ROOT = SIDECAR_DIR.parent
SGS_ROOT = REPO_ROOT.parent / "sgs"
EVAL_CASES_PATH = REPO_ROOT / "dev" / "agents" / "evals" / "mail_news_search_eval_cases.json"
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))
if str(SGS_ROOT) not in sys.path:
    sys.path.insert(0, str(SGS_ROOT))

from satz_models import SatzSidecarRuntime  # noqa: E402
from satz_news import _is_briefing_news_query  # noqa: E402
from satz_search import (  # noqa: E402
    analyze_search_query,
    cosine_top_k,
    decode_vec_i8,
    encode_vec_i8,
    fuse_hybrid_candidates,
    score_lexical_idf,
)


class _FakeHttpResp:
    def __init__(self, body_obj: dict):
        self._raw = json.dumps(body_obj).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class _DummyVecEncoder:
    dim = 8

    def encode(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for t in texts:
            low = (t or "").lower()
            v = [
                1.0 if ("laptop" in low or "hardware" in low or "workstation" in low or "notebook" in low or "desktop" in low) else 0.05,
                1.0 if ("wind" in low or "offshore" in low or "grid" in low or "interconnector" in low) else 0.05,
                1.0 if ("parcel" in low or "package" in low or "shipped" in low or "tracking" in low) else 0.05,
                1.0 if ("doctor" in low or "clinic" in low or "medical" in low or "physician" in low) else 0.05,
                1.0 if ("tariff" in low or "steel" in low or "trade" in low) else 0.05,
                1.0 if ("hydrogen" in low or "pipeline" in low) else 0.05,
                0.2 if "calendar" in low else 0.05,
                0.15,
            ]
            out.append(v)
        return out


class TestMailNewsHybridSearch(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="satz_test_mns_"))
        self.store_path = self.temp_dir / "planck_store.sqlite"
        self.rt = SatzSidecarRuntime(sgs_root=SGS_ROOT, store_path=self.store_path)
        self.rt.mail.pipeline.stop_worker()
        self.rt.stop_news_sync_worker()
        self.rt.passwords.create_profile("Hybrid Search Tester", "246810")
        self.rt._refresh_active_profile_brain()
        self.rt.mail.rebind_profile()

    def tearDown(self) -> None:
        try:
            self.rt.close()
        except Exception:
            pass
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _reset_mail_db(self) -> None:
        with self.rt.mail.db_lock:
            conn = self.rt.mail._ensure_connection()
            conn.executescript(
                """
                DELETE FROM mail_embeddings;
                DELETE FROM messages_fts;
                DELETE FROM message_translations;
                DELETE FROM parts;
                DELETE FROM labels;
                DELETE FROM actions;
                DELETE FROM messages;
                DELETE FROM accounts;
                """
            )
            conn.execute(
                """
                INSERT INTO accounts (
                    id, email, label, protocol, in_host, in_port, in_security,
                    smtp_host, smtp_port, smtp_security, vault_prefix, sync_days
                ) VALUES ('a1', 'tester@work.invalid', 'Work', 'imap', 'imap.invalid', 993, 'ssl', 'smtp.invalid', 587, 'starttls', 'V1', 30)
                """
            )
            conn.commit()

    def _seed_mail_docs(self, docs: list[dict]) -> None:
        self._reset_mail_db()
        now = time.time()
        with self.rt.mail.db_lock:
            conn = self.rt.mail._ensure_connection()
            for idx, d in enumerate(docs, start=1):
                mid = str(d["id"])
                from_addr = (
                    f"{d.get('from_local', 'sender')}@{d.get('from_domain', 'work.invalid')}"
                    if d.get("from_local")
                    else str(d.get("from_addr") or f"u{idx}@work.invalid")
                )
                ts_val = now - float(d.get("age_hours", idx)) * 3600.0
                conn.execute(
                    """
                    INSERT INTO messages (
                        id, account_id, folder, uid, thread_id, from_name, from_addr,
                        subject, snippet, body_text, date, list_unsubscribe, is_calendar, hidden
                    ) VALUES (?, 'a1', 'INBOX', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                    """,
                    (
                        mid,
                        idx,
                        str(d.get("thread_id") or f"thr-{idx}"),
                        str(d.get("from_name") or ""),
                        from_addr,
                        str(d.get("subject") or ""),
                        str(d.get("snippet") or ""),
                        str(d.get("body_text") or ""),
                        ts_val,
                        str(d.get("list_unsubscribe") or ""),
                        int(d.get("is_calendar") or 0),
                    ),
                )
                conn.execute(
                    "INSERT INTO parts (message_id, kind, text) VALUES (?, 'new', ?)",
                    (mid, str(d.get("body_text") or d.get("snippet") or "")),
                )
                conn.execute(
                    "INSERT INTO labels (message_id, label, confidence, source) VALUES (?, ?, 0.99, 'rule')",
                    (mid, str(d.get("label") or "email")),
                )
                if d.get("needs_reply") or d.get("due_date") or d.get("ask"):
                    conn.execute(
                        "INSERT INTO actions (message_id, needs_reply, due_date, ask) VALUES (?, ?, ?, ?)",
                        (
                            mid,
                            int(bool(d.get("needs_reply"))),
                            d.get("due_date"),
                            str(d.get("ask") or ""),
                        ),
                    )
                if d.get("translated_subject") or d.get("translated_snippet") or d.get("translated_body"):
                    conn.execute(
                        """
                        INSERT INTO message_translations (
                            message_id, target_lang, source_lang, subject_tr, snippet_tr, new_text_tr, model_id, created_at
                        ) VALUES (?, 'en', 'de', ?, ?, ?, 'test', ?)
                        """,
                        (
                            mid,
                            str(d.get("translated_subject") or ""),
                            str(d.get("translated_snippet") or ""),
                            str(d.get("translated_body") or ""),
                            ts_val,
                        ),
                    )
                conn.execute("DELETE FROM messages_fts WHERE message_id = ?", (mid,))
                conn.execute(
                    """
                    INSERT INTO messages_fts (message_id, subject, from_name, from_addr, new_text)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        mid,
                        f"{d.get('subject') or ''} {d.get('translated_subject') or ''}".strip(),
                        str(d.get("from_name") or ""),
                        from_addr,
                        f"{d.get('body_text') or ''} {d.get('translated_body') or ''}".strip(),
                    ),
                )
            conn.commit()
        self.rt.mail.backfill_embeddings(batch_limit=60)

    def _reset_news_db(self) -> None:
        with self.rt.store_lock:
            db = self.rt.store.db
            db.executescript(
                """
                DELETE FROM satz_news_embeddings;
                DELETE FROM satz_news_fts;
                DELETE FROM satz_news_translations;
                DELETE FROM satz_news_followed_story_updates;
                DELETE FROM satz_news_followed_stories;
                DELETE FROM satz_news_clusters;
                DELETE FROM satz_news_articles;
                """
            )
            db.commit()

    def _seed_news_articles(self, articles: list[dict], *, background_count: int = 0) -> None:
        self._reset_news_db()
        now = time.time()
        with self.rt.store_lock:
            db = self.rt.store.db
            for bi in range(background_count):
                aid_b = f"art-bg-{bi:04d}"
                u_b = f"https://bgnews.invalid/story-{bi}"
                t_b = f"Daily regional bulletin number {bi}"
                s_b = f"Routine regional digest entry {bi} covering local transport."
                db.execute(
                    """
                    INSERT INTO satz_news_articles (
                        article_id, url, canonical_url, domain, family, title, snippet, body_text,
                        language, published_at, fetched_at, trust_system, trust_effective
                    ) VALUES (?, ?, ?, 'bgnews.invalid', 'bgnews', ?, ?, ?, 'en', ?, ?, 7.0, 7.0)
                    """,
                    (aid_b, u_b, u_b, t_b, s_b, s_b, now - (bi + 1) * 60.0, now),
                )
            for idx, a in enumerate(articles, start=1):
                aid = str(a["article_id"])
                dom = str(a["domain"])
                t_val = float(a.get("trust_effective") or 7.5)
                pub_ts = now - float(a.get("age_hours", idx)) * 3600.0
                db.execute(
                    """
                    INSERT INTO satz_news_articles (
                        article_id, url, canonical_url, domain, family, title, snippet, body_text,
                        language, published_at, fetched_at, trust_system, trust_effective
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        aid,
                        str(a["url"]),
                        str(a["url"]),
                        dom,
                        dom.split(".")[0],
                        str(a["title"]),
                        str(a["snippet"]),
                        str(a.get("body_text") or a["snippet"]),
                        str(a.get("language") or "en"),
                        pub_ts,
                        now,
                        t_val,
                        t_val,
                    ),
                )
                if a.get("title_tr") or a.get("snippet_tr") or a.get("body_tr"):
                    db.execute(
                        """
                        INSERT INTO satz_news_translations (
                            article_id, target_lang, source_lang, title_tr, snippet_tr, body_tr, model_id, updated_at
                        ) VALUES (?, 'en', ?, ?, ?, ?, 'test', ?)
                        """,
                        (
                            aid,
                            str(a.get("language") or "de"),
                            str(a.get("title_tr") or ""),
                            str(a.get("snippet_tr") or ""),
                            str(a.get("body_tr") or ""),
                            now,
                        ),
                    )
            db.commit()

    def test_s1_query_analyzer_acronym_typo_quantization_and_rrf(self) -> None:
        qa = analyze_search_query("did I get an answert from IT re: a hardware request?", domain="mail")
        self.assertIn("IT", qa["acronyms"])
        self.assertIn("hardware", qa["content_tokens"])
        self.assertIn("request", qa["content_tokens"])
        self.assertNotIn("answert", qa["content_tokens"])
        self.assertNotIn("re", qa["content_tokens"])

        # Acronym word boundary: "IT" must not match "invitation" or lowercase prose "it"
        noise_score = score_lexical_idf(
            {"subject": "Invitation to meeting", "body": "Join it tomorrow and wait inside."},
            analyze_search_query("email from IT", domain="mail"),
        )
        self.assertEqual(noise_score["acronym_hits"], 0)
        self.assertEqual(noise_score["lex_score"], 0.0)

        # Prefix trap check: "tax" must not match "taxi"
        taxi_score = score_lexical_idf(
            {"subject": "Airport taxi receipt", "body": "Taxi ride to terminal"},
            analyze_search_query("tax return form", domain="mail"),
        )
        self.assertEqual(taxi_score["primary_hits"], 0)

        # Int8 quantization round-trip and RRF fusion ordering
        v1 = [0.9, 0.2, 0.1, 0.0]
        v2 = [0.05, 0.1, 0.9, 0.3]
        hits = cosine_top_k([0.9, 0.2, 0.1, 0.0], [("d1", encode_vec_i8(v1)), ("d2", encode_vec_i8(v2))], top_k=5, min_sim=0.1)
        self.assertEqual(hits[0][0], "d1")
        self.assertGreater(len(decode_vec_i8(encode_vec_i8(v1))), 0)

        fused = fuse_hybrid_candidates(
            [
                {"id": "exact", "lex_rank": 1, "sem_rank": 1, "lex_score": 0.9, "sem_score": 0.85, "has_strong_match": True, "extra_boost": 0.2, "penalty": 0.0, "date": 100},
                {"id": "noise", "lex_rank": None, "sem_rank": 3, "lex_score": 0.0, "sem_score": 0.18, "has_strong_match": False, "extra_boost": 0.0, "penalty": 0.35, "date": 200},
            ],
            limit=5,
        )
        self.assertEqual([x["id"] for x in fused], ["exact"])

    def test_s2_mail_embeddings_idempotent_backfill_and_invalidates_on_edit(self) -> None:
        self._seed_mail_docs(
            [
                {
                    "id": "m-emb-1",
                    "thread_id": "t1",
                    "from_name": "IT Support",
                    "from_local": "helpdesk",
                    "from_domain": "work.invalid",
                    "subject": "Workstation ready",
                    "snippet": "Pickup Desk 2",
                    "body_text": "Laptop order approved for pickup.",
                    "label": "email",
                }
            ]
        )
        # Seeding already ran backfill_embeddings once; running again must be an idempotent no-op
        second = self.rt.mail.backfill_embeddings(batch_limit=20)
        self.assertEqual(second, 0)

        # Updating subject/body invalidates content_hash and re-encodes 1 message
        with self.rt.mail.db_lock:
            conn = self.rt.mail._ensure_connection()
            conn.execute("UPDATE messages SET subject = 'Workstation pickup rescheduled' WHERE id = 'm-emb-1'")
            conn.commit()
        third = self.rt.mail.backfill_embeddings(batch_limit=20)
        self.assertEqual(third, 1)

    def test_s2_semantic_only_recall_with_encoder(self) -> None:
        enc = _DummyVecEncoder()
        with mock.patch.object(self.rt.mail, "_get_mail_encoder_and_tag", return_value=(enc, "DummyVec:8")):
            self._seed_mail_docs(
                [
                    {
                        "id": "m-sem-ws",
                        "thread_id": "thr-sem-1",
                        "from_name": "Procurement",
                        "from_local": "proc",
                        "from_domain": "work.invalid",
                        "subject": "Workstation pickup window",
                        "snippet": "Your new laptop arrives tomorrow",
                        "body_text": "Pick up your assigned laptop at Desk 4.",
                        "label": "email",
                        "age_hours": 3,
                    },
                    {
                        "id": "m-sem-other",
                        "thread_id": "thr-sem-2",
                        "from_name": "Calendar",
                        "from_local": "cal",
                        "from_domain": "work.invalid",
                        "subject": "Weekly sync agenda",
                        "snippet": "Friday slot",
                        "body_text": "Calendar room details.",
                        "label": "ping",
                        "is_calendar": 1,
                        "age_hours": 1,
                    },
                ]
            )
            res = self.rt.mail.search_messages("hardware request", limit=5)
            got_ids = [r["id"] for r in res["rows"]]
            self.assertIn("m-sem-ws", got_ids)
            self.assertNotIn("m-sem-other", got_ids)

            # Pure semantic-only recall (0 lexical/synonym overlap, sem_score >= 0.62)
            with self.rt.mail.db_lock:
                conn = self.rt.mail._ensure_connection()
                conn.execute("UPDATE messages SET subject = 'New notebook ready', body_text = 'Pick up assigned notebook at Desk 4.' WHERE id = 'm-sem-ws'")
                conn.execute("UPDATE parts SET text = 'Pick up assigned notebook at Desk 4.' WHERE message_id = 'm-sem-ws'")
                conn.execute("DELETE FROM messages_fts WHERE message_id = 'm-sem-ws'")
                conn.execute("INSERT INTO messages_fts (message_id, subject, from_name, from_addr, new_text) VALUES ('m-sem-ws', 'New notebook ready', 'Procurement', 'proc@work.invalid', 'Pick up assigned notebook at Desk 4.')")
                conn.commit()
            self.rt.mail.backfill_embeddings(batch_limit=20)
            pure_sem = self.rt.mail.search_messages("desktop computer", limit=5)
            self.assertIn("m-sem-ws", [r["id"] for r in pure_sem["rows"]])

    def test_s3_news_fts_embedding_idempotency_and_search_stories(self) -> None:
        with self.rt.store_lock:
            self.rt.store.db.execute("DELETE FROM satz_news_articles")
            self.rt.store.db.commit()

        aid1 = self.rt.news.upsert_article(
            {
                "url": "https://www.dw.com/en/deep-geothermal-study/a-7001",
                "domain": "dw.com",
                "title": "Mineral survey overview",
                "snippet": "Regional engineers summarize pilots.",
                "body_text": "Upper Rhine geothermal lithium extraction exceeded pilot targets by 18 percent.",
                "published_at": time.time() - 3600,
            }
        )
        # Seed clusters/FTS and check idempotent backfill
        bf1 = self.rt.news.backfill_news_search_indexes(batch_limit=50)
        self.assertEqual(bf1["embedded"], 1)
        bf2 = self.rt.news.backfill_news_search_indexes(batch_limit=50)
        self.assertEqual(bf2["fts_synced"], 0)
        self.assertEqual(bf2["embedded"], 0)

        st_res = self.rt.news.search_stories("geothermal lithium extraction", limit=5)
        self.assertTrue(st_res["ok"])
        found_urls = [u for s in st_res["stories"] for u in ([a["url"] for a in s.get("articles") or []])]
        self.assertIn("https://www.dw.com/en/deep-geothermal-study/a-7001", found_urls)
        self.assertTrue(aid1.startswith("art-"))

    def test_s4_eval_cases_suite_end_to_end(self) -> None:
        cases = json.loads(EVAL_CASES_PATH.read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(cases), 20)

        for case in cases:
            cid = case["id"]
            surf = case["surface"]

            if surf == "mail":
                with self.subTest(case=cid):
                    self._seed_mail_docs(case["docs"])
                    res, meta = self.rt.mail.query_mail_for_chat_context(case["query"], limit=6, return_meta=True)
                    got_ids = [r["id"] for r in res]

                    if case.get("expect_is_triage_query"):
                        self.assertTrue(meta["is_triage_query"])
                        continue

                    for exp_id in case.get("expected_top_ids") or []:
                        self.assertIn(exp_id, got_ids, f"{cid}: expected {exp_id} in {got_ids}")
                    for bad_id in case.get("expected_excluded_ids") or []:
                        self.assertNotIn(bad_id, got_ids, f"{cid}: unexpected {bad_id} in {got_ids}")
                    for sib_id in case.get("expected_thread_sibling_ids") or []:
                        self.assertIn(sib_id, got_ids, f"{cid}: expected thread sibling {sib_id} in {got_ids}")

                    if case.get("expect_zero_hit_no_triage"):
                        self.assertEqual(got_ids, [])
                        self.assertFalse(meta["is_triage_query"])
                        with mock.patch.object(self.rt.mail, "get_triage_set") as mock_triage:
                            events = list(
                                self.rt.stream_chat(
                                    messages=[{"role": "user", "content": case["query"]}],
                                    sources=[],
                                    web_enabled=False,
                                    mail_enabled=True,
                                    model_id="planck (reader)",
                                    conversation_id=f"conv-{cid}",
                                    origin="mail",
                                )
                            )
                        mock_triage.assert_not_called()
                        done_ev = [e for e in events if e.get("done")][-1]
                        ans_zero = ("".join(e.get("delta") or "" for e in events) or str(done_ev.get("annotated_text") or "")).lower()
                        self.assertIn("no matching emails", ans_zero)
                        self.assertTrue(any("no matching emails" in str(e.get("status") or "").lower() for e in events))

            elif surf == "mail_chat_reader":
                with self.subTest(case=cid):
                    hw_docs = next(c["docs"] for c in cases if c["id"] == "mail-it-hardware-typo-thread")
                    self._seed_mail_docs(hw_docs)
                    unrelated_tab = {
                        "id": "tab-unrelated",
                        "url": "https://gardening-blog.invalid/tulips",
                        "title": "Spring Tulip Soil Guide",
                        "domain": "gardening-blog.invalid",
                        "is_open_tab": True,
                        "text": "Plant tulip bulbs in well drained autumn compost.",
                    }
                    # 1. planck (reader) on Mail query
                    evs_planck = list(
                        self.rt.stream_chat(
                            messages=[{"role": "user", "content": case["query"]}],
                            sources=[unrelated_tab],
                            web_enabled=False,
                            mail_enabled=True,
                            model_id=case["model_id"],
                            conversation_id="conv-reader-it",
                            origin="mail",
                        )
                    )
                    done_p = [e for e in evs_planck if e.get("done")][-1]
                    ans_p = "".join(e.get("delta") or "" for e in evs_planck) or str(done_p.get("annotated_text") or "")
                    ans_low = ans_p.lower()
                    self.assertTrue(
                        any(w.lower() in ans_low for w in case["expect_contains_any"]),
                        f"Expected IT hardware reply tokens in reader answer: {ans_p}",
                    )
                    self.assertNotIn("tulip", ans_low)
                    self.assertTrue(any("relevant email(s)" in str(e.get("status") or "").lower() for e in evs_planck))
                    if case.get("expect_result_shape"):
                        rs_p = done_p.get("result_shape") or {}
                        self.assertEqual(rs_p.get("kind"), case["expect_result_shape"])
                        if case.get("expect_no_page_previews"):
                            self.assertEqual(done_p.get("findings") or [], [])
                            self.assertEqual(done_p.get("cited_sources") or [], [])
                        if case.get("expect_ids_in_store"):
                            with self.rt.mail.db_lock:
                                conn = self.rt.mail._ensure_connection()
                                db_ids = {
                                    str(r["id"])
                                    for r in conn.execute("SELECT id FROM messages").fetchall()
                                }
                            for item in rs_p.get("items") or []:
                                self.assertIn(item.get("message_id") or item.get("id"), db_ids)

                    # 2. hertz (reader) parity
                    evs_hertz = list(
                        self.rt.stream_chat(
                            messages=[{"role": "user", "content": case["query"]}],
                            sources=[unrelated_tab],
                            web_enabled=False,
                            mail_enabled=True,
                            model_id="hertz (reader)",
                            conversation_id="conv-hertz-it",
                            origin="mail",
                        )
                    )
                    done_h = [e for e in evs_hertz if e.get("done")][-1]
                    ans_h = "".join(e.get("delta") or "" for e in evs_hertz) or str(done_h.get("annotated_text") or "")
                    self.assertTrue(any(w.lower() in ans_h.lower() for w in case["expect_contains_any"]))

                    # 3. Cloud model receives expanded thread & hybrid search hits too
                    with mock.patch.object(self.rt, "_resolve_provider_api_key", return_value=("fake-key", "vault")), \
                         mock.patch(
                             "urllib.request.urlopen",
                             return_value=_FakeHttpResp(
                                 {"candidates": [{"content": {"role": "model", "parts": [{"text": "Yes, IT approved your laptop for Friday [1]."}]}}]}
                             ),
                         ):
                        evs_cloud = list(
                            self.rt.stream_chat(
                                messages=[{"role": "user", "content": case["query"]}],
                                sources=[unrelated_tab],
                                web_enabled=False,
                                mail_enabled=True,
                                model_id="gemini:gemini-3.5-flash-lite (cloud)",
                                conversation_id="conv-cloud-it",
                                origin="mail",
                            )
                        )
                    done_c = [e for e in evs_cloud if e.get("done")][-1]
                    cited_sids = list(done_c.get("source_ids") or []) + [
                        str(s.get("url") or "") for s in (done_c.get("cited_sources") or [])
                    ]
                    self.assertTrue(
                        any("m-it-reply" in u for u in cited_sids),
                        f"Cloud sources missing m-it-reply: {cited_sids}",
                    )

            elif surf == "news":
                with self.subTest(case=cid):
                    self._seed_news_articles(case["articles"], background_count=int(case.get("seed_background_articles") or 0))
                    n_res = self.rt.news.hybrid_search_articles(case["query"], limit=10)
                    got_ids = [a["article_id"] for a in n_res.get("articles") or []]
                    for exp_aid in case.get("expected_article_ids") or []:
                        self.assertIn(exp_aid, got_ids, f"{cid}: expected {exp_aid} in {got_ids}")
                    for bad_aid in case.get("excluded_article_ids") or []:
                        self.assertNotIn(bad_aid, got_ids, f"{cid}: unexpected {bad_aid} in {got_ids}")

            elif surf == "news_evidence":
                with self.subTest(case=cid):
                    self._seed_news_articles(case["articles"])
                    with mock.patch.object(self.rt.web, "search", side_effect=AssertionError("web.search should not be called when >=2 strong local articles match")):
                        evs = list(self.rt.news._iter_news_evidence(case["query"]))
                    ctx = [e["__ctx"] for e in evs if "__ctx" in e][-1]
                    src_urls = [s["url"] for s in ctx["sources_for_card"]]
                    for eu in case.get("expected_top_urls") or []:
                        self.assertIn(eu, src_urls, f"{cid}: missing {eu} in {src_urls}")
                    for bu in case.get("excluded_urls") or []:
                        self.assertNotIn(bu, src_urls, f"{cid}: off-topic {bu} should be excluded from {src_urls}")
                    self.assertTrue(any("matching synced news" in str(e.get("status") or "").lower() for e in evs))

            elif surf == "news_perspectives":
                with self.subTest(case=cid):
                    self._seed_news_articles(case["articles"])
                    p_out = self.rt.news._collect_topic_perspective_articles(case["topic"], limit_families=6)
                    fam_arts = p_out.get("fam_articles") or []
                    got_aids = [a["article_id"] for a in fam_arts]
                    for exp_aid in case.get("expected_article_ids") or []:
                        self.assertIn(exp_aid, got_aids, f"{cid}: expected {exp_aid} in {got_aids}")
                    self.assertGreaterEqual(len({a["family"] for a in fam_arts}), int(case.get("expect_min_families") or 1))

            elif surf == "news_briefing":
                with self.subTest(case=cid):
                    self.assertEqual(_is_briefing_news_query(case["query"]), bool(case["expect_is_briefing"]))

            elif surf == "mail_summary":
                with self.subTest(case=cid):
                    self._seed_mail_docs(case["docs"])
                    evs = list(
                        self.rt.stream_chat(
                            messages=[{"role": "user", "content": case["query"]}],
                            sources=[],
                            web_enabled=False,
                            mail_enabled=True,
                            model_id="planck (reader)",
                            conversation_id=f"conv-{cid}",
                            origin="mail",
                        )
                    )
                    done_ev = [e for e in evs if e.get("done")][-1]
                    rs = done_ev.get("result_shape") or {}
                    self.assertEqual(rs.get("kind"), case.get("expect_result_shape") or "mail_summary")
                    self.assertEqual(done_ev.get("findings") or [], [])
                    self.assertEqual(done_ev.get("cited_sources") or [], [])
                    hidden_ids = {h.get("message_id") for h in rs.get("hidden_promotions") or []}
                    for hp in case.get("expected_hidden_promo_ids") or []:
                        self.assertIn(hp, hidden_ids, f"{cid}: expected promo {hp} in hidden_promotions")
                    msg_ids = {m.get("message_id") or m.get("id") for m in rs.get("messages") or []}
                    for cand_id in case.get("expected_candidate_ids") or []:
                        self.assertIn(cand_id, msg_ids, f"{cid}: missing candidate {cand_id}")
                    for bad_id in (case.get("expected_hidden_promo_ids") or []) + (case.get("expected_dropped_noise_ids") or []):
                        self.assertNotIn(bad_id, msg_ids, f"{cid}: excluded {bad_id} must not be summarized")
                    for topic in rs.get("topics") or []:
                        topic_mids = set(topic.get("message_ids") or [])
                        self.assertTrue(topic_mids)
                        self.assertTrue(topic_mids.issubset(msg_ids))
                        for sent in topic.get("sentences") or []:
                            self.assertTrue(set(sent.get("message_ids") or []).issubset(msg_ids))
                            self.assertTrue(sent.get("message_ids"))

            elif surf == "news_chat_cards":
                with self.subTest(case=cid):
                    extra_n = int(case.get("extra_matching_articles") or 0)
                    extra_rows = [
                        {
                            "article_id": f"eval-nc-extra-{i}",
                            "url": f"https://extra{i}.example.org/solid-state-ceramics-{i}",
                            "domain": f"extra{i}.example.org",
                            "title": f"Solid state battery ceramic electrolyte manufacturing study #{i}",
                            "snippet": f"Ceramic separator line throughput report #{i}.",
                            "body_text": f"Battery plant deploys solid state battery ceramic sintering furnace #{i}.",
                            "trust_effective": 7.8,
                            "age_hours": 5 + i,
                        }
                        for i in range(extra_n)
                    ]
                    all_arts = list(case["articles"]) + extra_rows
                    self._seed_news_articles(all_arts)
                    self.rt.news.recluster_and_rank()
                    unclustered_aids = [str(a["article_id"]) for a in case["articles"] if a.get("unclustered")]
                    if unclustered_aids:
                        with self.rt.store_lock:
                            for uaid in unclustered_aids:
                                self.rt.store.db.execute(
                                    "UPDATE satz_news_articles SET cluster_id = '' WHERE article_id = ?",
                                    (uaid,),
                                )
                            self.rt.store.db.commit()
                    evs = list(
                        self.rt.stream_chat(
                            messages=[{"role": "user", "content": case["query"]}],
                            sources=[],
                            web_enabled=False,
                            mail_enabled=False,
                            model_id="planck (reader)",
                            conversation_id=f"conv-{cid}",
                            origin="news",
                        )
                    )
                    done_ev = [e for e in evs if e.get("done")][-1]
                    self.assertEqual(done_ev.get("findings") or [], [])
                    rs = done_ev.get("result_shape") or {}
                    self.assertEqual(rs.get("kind"), case.get("expect_result_shape") or "news_stories")
                    stories = rs.get("stories") or []
                    self.assertLessEqual(len(stories), int(case.get("expect_max_cards") or 6))
                    self.assertGreaterEqual(int(rs.get("total_available") or 0), len(stories))
                    if case.get("expect_no_og_images"):
                        for st in stories:
                            self.assertFalse(st.get("lead_image"))
                            self.assertFalse(st.get("image_url"))
                    res_direct = self.rt.news.resolve_chat_news_stories(
                        query=case["query"],
                        sources=[{"id": f"news:{uaid}", "article_id": uaid} for uaid in unclustered_aids]
                        + [{"id": f"news:{case['articles'][0]['article_id']}", "article_id": case["articles"][0]["article_id"]}],
                        limit=6,
                    )
                    cards_direct = res_direct.get("stories") or []
                    direct_aids = {
                        str(a.get("article_id") or "")
                        for st in cards_direct
                        for a in (st.get("articles") or [])
                    }
                    for exp_aid in case.get("expected_article_ids") or []:
                        self.assertIn(exp_aid, direct_aids, f"{cid}: missing {exp_aid} in resolved story cards")

    def test_v026_m7_shapes_triage_gate_and_store_ids_across_3_mailboxes(self) -> None:
        mailboxes = [
            (
                "marine",
                [
                    {
                        "id": "mar-thr-1",
                        "thread_id": "thr-mar-hull",
                        "from_name": "Elena Naval",
                        "from_addr": "elena@hullworks.invalid",
                        "subject": "Trawler propeller cavitation sea trial Thursday",
                        "snippet": "Need signoff on pitch curve before drydock flood.",
                        "body_text": "Please approve the brass propeller pitch sheet for Thursday sea trials.",
                        "label": "email",
                        "needs_reply": 1,
                        "age_hours": 4,
                    },
                    {
                        "id": "mar-promo",
                        "thread_id": "thr-mar-promo",
                        "from_name": "DeckSale",
                        "from_addr": "sale@decksale.invalid",
                        "subject": "Save 25% on marine flare packs",
                        "snippet": "Promo discount inside",
                        "body_text": "Discount marine flares.",
                        "label": "promotion",
                        "age_hours": 2,
                    },
                ],
                "did Elena send the propeller pitch sheet",
                "where is my EU customs declaration form?",
            ),
            (
                "ceramics",
                [
                    {
                        "id": "cer-kiln-1",
                        "thread_id": "thr-cer-kiln",
                        "from_name": "Milo Potter",
                        "from_addr": "milo@claykiln.invalid",
                        "subject": "Cone 10 reduction kiln thermocouple replacement",
                        "snippet": "Shipping Type-S thermocouple tomorrow.",
                        "body_text": "The stoneware reduction kiln reaches 1305C once the Type-S probe arrives.",
                        "label": "email",
                        "needs_reply": 1,
                        "age_hours": 5,
                    },
                ],
                "thermocouple stoneware kiln",
                "did NASA confirm the Mars lander telemetry?",
            ),
            (
                "alpine",
                [
                    {
                        "id": "alp-hut-1",
                        "thread_id": "thr-alp-hut",
                        "from_name": "Greta Guide",
                        "from_addr": "greta@bergfuhrer.invalid",
                        "subject": "Zermatt glacier hut rope deposit invoice",
                        "snippet": "Confirm 4 bunks before Friday hut lock.",
                        "body_text": "Alpine hut warden requires deposit confirmation for 4 glacier bunks.",
                        "label": "email",
                        "needs_reply": 1,
                        "age_hours": 6,
                    },
                ],
                "glacier hut deposit",
                "when does my passport visa interview start?",
            ),
        ]

        with mock.patch.object(self.rt._preview_executor, "submit") as mock_bg_hydrate, \
             mock.patch.object(self.rt.web, "search", return_value=[]):
            for name, docs, hit_q, miss_q in mailboxes:
                with self.subTest(mailbox=name):
                    self._seed_mail_docs(docs)
                    with self.rt.mail.db_lock:
                        valid_store_ids = {
                            str(r["id"])
                            for r in self.rt.mail._ensure_connection().execute("SELECT id FROM messages").fetchall()
                        }

                    # 1. Specific search -> mail_messages, valid store IDs, never page_previews
                    hit_evs = list(
                        self.rt.stream_chat(
                            messages=[{"role": "user", "content": hit_q}],
                            sources=[],
                            web_enabled=False,
                            mail_enabled=True,
                            model_id="planck (reader)",
                            conversation_id=f"conv-m-{name}-hit",
                            origin="mail",
                        )
                    )
                    done_hit = [e for e in hit_evs if e.get("done")][-1]
                    rs_hit = done_hit.get("result_shape") or {}
                    self.assertEqual(rs_hit.get("kind"), "mail_messages")
                    self.assertTrue(rs_hit.get("items"))
                    for it in rs_hit["items"]:
                        self.assertIn(it.get("message_id") or it.get("id"), valid_store_ids)
                    self.assertEqual(done_hit.get("findings") or [], [])
                    self.assertEqual(done_hit.get("cited_sources") or [], [])

                    # 2. Zero-hit non-triage -> must NOT call get_triage_set; no_match=True
                    with mock.patch.object(self.rt.mail, "get_triage_set") as mock_triage:
                        miss_evs = list(
                            self.rt.stream_chat(
                                messages=[{"role": "user", "content": miss_q}],
                                sources=[],
                                web_enabled=False,
                                mail_enabled=True,
                                model_id="planck (reader)",
                                conversation_id=f"conv-m-{name}-miss",
                                origin="mail",
                            )
                        )
                    mock_triage.assert_not_called()
                    done_miss = [e for e in miss_evs if e.get("done")][-1]
                    rs_miss = done_miss.get("result_shape") or {}
                    self.assertEqual(rs_miss.get("kind"), "mail_messages")
                    self.assertTrue(rs_miss.get("no_match"))
                    self.assertEqual(rs_miss.get("items") or [], [])

                    # 3. Triage summary -> mail_summary
                    sum_evs = list(
                        self.rt.stream_chat(
                            messages=[{"role": "user", "content": "what emails need my attention this week"}],
                            sources=[],
                            web_enabled=False,
                            mail_enabled=True,
                            model_id="planck (reader)",
                            conversation_id=f"conv-m-{name}-sum",
                            origin="mail",
                        )
                    )
                    done_sum = [e for e in sum_evs if e.get("done")][-1]
                    self.assertEqual((done_sum.get("result_shape") or {}).get("kind"), "mail_summary")

            # 4. News & News Perspectives -> news_stories, never page_previews
            self._seed_news_articles(
                [
                    {
                        "article_id": "m7-news-1",
                        "url": "https://dw.com/en/coastal-dike-upgrade/a-5501",
                        "domain": "dw.com",
                        "title": "North Sea coastal dike upgrade enters second phase",
                        "snippet": "Engineers reinforce surge gates.",
                        "body_text": "Coastal engineering teams upgrade North Sea flood barriers.",
                        "trust_effective": 8.1,
                        "age_hours": 3,
                    }
                ]
            )
            self.rt.news.recluster_and_rank()
            for origin_n in ("news", "news_perspectives"):
                n_evs = list(
                    self.rt.stream_chat(
                        messages=[{"role": "user", "content": "coastal dike upgrade"}],
                        sources=[],
                        web_enabled=False,
                        mail_enabled=False,
                        model_id="planck (reader)",
                        conversation_id=f"conv-{origin_n}",
                        origin=origin_n,
                    )
                )
                done_n = [e for e in n_evs if e.get("done")][-1]
                self.assertEqual((done_n.get("result_shape") or {}).get("kind"), "news_stories")
                self.assertEqual(done_n.get("findings") or [], [])
            mock_bg_hydrate.assert_not_called()

            # 5. Browsing origin='chat' -> page_previews
            chat_evs = list(
                self.rt.stream_chat(
                    messages=[{"role": "user", "content": "summarize the open guide tab"}],
                    sources=[
                        {
                            "id": "src-chat-1",
                            "url": "https://example.org/guide",
                            "title": "Field Guide",
                            "domain": "example.org",
                            "is_open_tab": True,
                            "text": "Field guide reference notes for alpine trails.",
                        }
                    ],
                    web_enabled=False,
                    mail_enabled=False,
                    model_id="planck (reader)",
                    conversation_id="conv-chat-browsing",
                    origin="chat",
                )
            )
            done_chat = [e for e in chat_evs if e.get("done")][-1]
            self.assertEqual((done_chat.get("result_shape") or {}).get("kind"), "page_previews")

    def test_s4_telemetry_records_pregen_retrieval_and_scrubs_all_pii(self) -> None:
        self._seed_mail_docs(
            [
                {
                    "id": "m-secret-it",
                    "thread_id": "thr-sec-it",
                    "from_name": "IT Support",
                    "from_local": "it-secret-sender",
                    "from_domain": "work.invalid",
                    "subject": "Confidential Laptop Pickup Code 88412",
                    "snippet": "Your workstation awaits",
                    "body_text": "Private pickup instructions inside.",
                    "label": "email",
                }
            ]
        )
        list(
            self.rt.stream_chat(
                messages=[{"role": "user", "content": "did I get an answert from IT re: Confidential Laptop?"}],
                sources=[],
                web_enabled=False,
                mail_enabled=True,
                model_id="planck (reader)",
                conversation_id="conv-tel-mail",
                origin="mail",
            )
        )
        self._seed_news_articles(
            [
                {
                    "article_id": "n-tel-1",
                    "url": "https://www.dw.com/en/offshore-wind-update/a-9100",
                    "domain": "dw.com",
                    "title": "Offshore wind capacity climbs",
                    "snippet": "Grid expansion continues",
                    "body_text": "Offshore wind farms added gigawatts across northern seas.",
                    "trust_effective": 8.0,
                }
            ]
        )
        self.rt.news.hybrid_search_articles("offshore wind capacity", limit=6)

        batch = self.rt.telemetry.export_pending_batch(limit=100)
        events = batch.get("events") or []
        pregen_events = [
            e for e in events if e.get("subsystem") == "search" and e.get("event_name") == "pregen_retrieval"
        ]
        domains_seen = {str((e.get("metrics") or {}).get("domain") or "") for e in pregen_events}
        self.assertIn("mail", domains_seen)
        self.assertIn("news", domains_seen)

        # Strict zero-PII / zero-raw-content check across entire exported telemetry envelope
        serialized = json.dumps(events).lower()
        for forbidden in ("it-secret-sender", "88412", "answert", "confidential laptop", "offshore wind", "work.invalid"):
            self.assertNotIn(forbidden, serialized)

    def test_s4_frontend_reader_mail_guard_present(self) -> None:
        main_ts = (REPO_ROOT / "src" / "main.ts").read_text(encoding="utf-8")
        self.assertIn("refersOpenMailTab", main_ts)
        self.assertIn("sidecarRunRead", main_ts)


if __name__ == "__main__":
    unittest.main()
