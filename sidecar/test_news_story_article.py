#!/usr/bin/env python3
"""
Unit & Integration Tests for v0.50 M1 consolidated story article generator:
- Newest-first report ordering and sections, preserving all family members (no family drop)
- Valid stable ref ids (`u<article_id>` for pinned stories, `a<article_id>` for clusters)
- Unknown ref ids stripped; paragraphs whose refs are all unknown are dropped
- Size caps (headline 140, dek 240, <= 5 sections, <= 4 paragraphs each)
- Garbage / truncated JSON falls back deterministically to a valid ArticleDoc
- No generative model configured (`allow_llm=False` or non-generative roles) still produces an ArticleDoc
- Hash-based cache hits & regeneration on new updates or `force=True`
- Both story and cluster paths + HTTP endpoints (`GET /news/story/article`, `POST /news/story/article/refresh`)
  with auth, lock checks, and read-on-open behavior.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

SIDECAR_DIR = Path(__file__).resolve().parent
SGS_ROOT = SIDECAR_DIR.parent.parent / "sgs"
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))
if str(SGS_ROOT) not in sys.path:
    sys.path.insert(0, str(SGS_ROOT))

from satz_models import SatzSidecarRuntime, make_sidecar_server


def _http_json(url: str, *, method: str = "GET", payload: dict | None = None, token: str = "") -> tuple[int, dict]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Satz-Token"] = token
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as he:
        return he.code, json.loads(he.read().decode("utf-8"))


class TestNewsStoryArticle(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="satz_test_news_art_"))
        store_path = self.temp_dir / "planck_store.sqlite"
        self.rt = SatzSidecarRuntime(sgs_root=SGS_ROOT, store_path=store_path)
        self.rt.mail.pipeline.stop_worker()
        self.rt.stop_news_sync_worker()
        self.rt.passwords.create_profile("Article Tester", "123456")
        self.rt._refresh_active_profile_brain()

    def tearDown(self) -> None:
        try:
            self.rt.close()
        except Exception:
            pass
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _seed_cluster_and_story(self) -> tuple[str, str, str, str, str]:
        now = time.time()
        # Same syndicate family across two outlets (`bbc.com` and `dw.com`) MUST both survive as refs
        a_old = self.rt.news.upsert_article(
            {
                "url": "https://www.reuters.com/world/grid-plan-initial-2026",
                "domain": "reuters.com",
                "family": "reuters",
                "title": "North Sea offshore wind interconnector treaty signed in Brussels",
                "snippet": "Officials outlined an initial North Sea offshore wind interconnector treaty.",
                "body_text": "Officials outlined an initial North Sea offshore wind interconnector treaty in Brussels.",
                "published_at": now - 7200,
            },
            language="en",
        )
        a_mid = self.rt.news.upsert_article(
            {
                "url": "https://www.bbc.com/news/grid-plan-mid-2026",
                "domain": "bbc.com",
                "family": "ap_reuters_synd",
                "title": "North Sea offshore wind interconnector treaty backed by coastal states",
                "snippet": "Coastal energy ministers signed the North Sea interconnector commitment. Talks begin next spring.",
                "body_text": "Coastal energy ministers signed the North Sea interconnector commitment. Talks begin next spring.",
                "published_at": now - 3600,
            },
            language="en",
        )
        a_new_same_fam = self.rt.news.upsert_article(
            {
                "url": "https://www.dw.com/en/north-sea-grid-newest-2026",
                "domain": "dw.com",
                "family": "ap_reuters_synd",
                "title": "Germany backs North Sea offshore wind interconnector treaty with 12 billion EUR",
                "snippet": "Germany pledged 12 billion EUR today to expand North Sea wind cables. Grid operators welcomed the pledge.",
                "body_text": "Germany pledged 12 billion EUR today to expand North Sea wind cables. Grid operators welcomed the pledge.",
                "published_at": now - 600,
            },
            language="en",
        )
        self.rt.news.recluster_and_rank()
        stories = self.rt.news.get_stories(lane="top")["stories"]
        self.assertGreaterEqual(len(stories), 1)
        cid = stories[0]["cluster_id"]
        pin = self.rt.news.pin_followed_story(cluster_id=cid)
        self.assertTrue(pin["ok"])
        sid = pin["story"]["story_id"]
        return cid, sid, a_new_same_fam, a_mid, a_old

    def test_no_model_fallback_yields_valid_newest_first_doc(self) -> None:
        cid, sid, a_new, a_mid, a_old = self._seed_cluster_and_story()
        # No generative model configured (`template` / `planck3`): must succeed deterministically
        res = self.rt.news.synthesize_story_article(story_id=sid, allow_llm=True)
        self.assertTrue(res["ok"])
        self.assertFalse(res["cached"])
        self.assertEqual(res["model"], "fallback")
        doc = res["article"]
        self.assertEqual(doc["kind"], "article")
        self.assertIn("Germany backs North Sea offshore wind interconnector", doc["headline"])
        self.assertIn("12 billion EUR", doc["dek"])
        self.assertGreaterEqual(len(doc["sections"]), 3)
        # Newest-first order in deterministic sections
        self.assertEqual(doc["sections"][0]["title"], "dw.com")
        self.assertEqual(doc["sections"][1]["title"], "bbc.com")
        self.assertEqual(doc["sections"][2]["title"], "reuters.com")
        ref_ids = {r["id"] for r in doc["refs"]}
        self.assertEqual(ref_ids, {f"u{a_new}", f"u{a_mid}", f"u{a_old}"})
        self.assertEqual([r["n"] for r in doc["refs"]], [1, 2, 3])
        # Cluster path uses a<article_id> refs and works independently
        cl_res = self.rt.news.synthesize_story_article(cluster_id=cid, allow_llm=False)
        self.assertTrue(cl_res["ok"])
        self.assertEqual({r["id"] for r in cl_res["article"]["refs"]}, {f"a{a_new}", f"a{a_mid}", f"a{a_old}"})
        # list_followed_stories stays light (no article_json / article object embedded)
        listed = self.rt.news.list_followed_stories()["stories"][0]
        self.assertNotIn("article_json", listed)
        self.assertNotIn("article", listed)

    def test_llm_json_validation_unknown_ref_filtering_caps_and_role_fallback(self) -> None:
        cid, sid, a_new, a_mid, a_old = self._seed_cluster_and_story()
        # Verify role fallback order: news_analyzer="template", news_reader="planck (reader)", chat="gemini:test-chat"
        self.rt.update_model_management_config(
            {
                "role_news_analyzer": "template",
                "role_news_reader": "planck (reader)",
                "role_chat": "gemini:test-chat (cloud)",
            }
        )
        seen_prompts: list[tuple[str, str]] = []

        def fake_complete(model_id, sys_p, usr_p, **kwargs):
            seen_prompts.append((model_id, usr_p))
            self.assertIn(f"[u{a_new}]", usr_p)
            self.assertIn(f"[u{a_mid}]", usr_p)
            self.assertIn(f"[u{a_old}]", usr_p)
            payload = {
                "headline": "X" * 180,
                "dek": "D" * 300,
                "status": "settled",
                "lede": f"Germany committed 12 billion EUR [[ref:u{a_new}]][[ref:u99999]].",
                "sections": [
                    {
                        "title": "Latest funding",
                        "time_label": "10m ago",
                        "paragraphs": [
                            f"Grid operators welcomed the pledge [[ref:u{a_new}]].",
                            "Hallucinated claim referencing only missing source [[ref:u_fake_only]].",
                        ],
                    },
                    {
                        "title": "Treaty background",
                        "time_label": "2h ago",
                        "paragraphs": [
                            f"Earlier ministers drafted the Brussels accord [[ref:u{a_old}]][[ref:u{a_mid}]].",
                        ],
                    },
                    {"title": "S3", "time_label": "3h", "paragraphs": [f"P3 [[ref:u{a_old}]]."]},
                    {"title": "S4", "time_label": "4h", "paragraphs": [f"P4 [[ref:u{a_old}]]."]},
                    {"title": "S5", "time_label": "5h", "paragraphs": [f"P5 [[ref:u{a_old}]]."]},
                    {"title": "S6 should drop", "time_label": "6h", "paragraphs": [f"P6 [[ref:u{a_old}]]."]},
                ],
                "disagreements": f"Budget pace remains debated [[ref:u{a_mid}]][[ref:u_bad]].",
            }
            return "Here is the article:\n```json\n" + json.dumps(payload) + "\n```"

        with mock.patch.object(self.rt, "_complete_role_prompt", side_effect=fake_complete):
            res = self.rt.news.synthesize_story_article(story_id=sid, allow_llm=True)

        self.assertTrue(res["ok"])
        self.assertEqual(res["model"], "gemini:test-chat (cloud)")
        self.assertEqual(len(seen_prompts), 1)
        doc = res["article"]
        self.assertEqual(len(doc["headline"]), 140)
        self.assertEqual(len(doc["dek"]), 240)
        self.assertEqual(doc["status"], "settled")
        self.assertEqual(len(doc["sections"]), 5)
        self.assertNotIn("u99999", doc["lede"])
        self.assertIn(f"[[ref:u{a_new}]]", doc["lede"])
        # Paragraph whose refs were ALL unknown must be dropped cleanly
        self.assertEqual(len(doc["sections"][0]["paragraphs"]), 1)
        self.assertNotIn("Hallucinated claim", doc["sections"][0]["paragraphs"][0])
        self.assertNotIn("u_bad", doc["disagreements"])
        # Every [[ref:...]] in output belongs to doc["refs"] and first appearance order matches [a_new, a_old, a_mid]
        cited = re.findall(r"\[\[ref:([^\]]+)\]\]", json.dumps(doc))
        valid_ids = {r["id"] for r in doc["refs"]}
        self.assertTrue(set(cited).issubset(valid_ids))
        self.assertEqual([r["id"] for r in doc["refs"]], [f"u{a_new}", f"u{a_old}", f"u{a_mid}"])
        self.assertEqual([r["n"] for r in doc["refs"]], [1, 2, 3])

    def test_garbage_json_falls_back_and_hash_regeneration(self) -> None:
        cid, sid, a_new, a_mid, a_old = self._seed_cluster_and_story()
        self.rt.update_model_management_config({"role_news_analyzer": "openai:gpt-5 (cloud)"})

        calls = 0

        def garbage_then_good(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                return "{ this is not valid json at all !!"
            return json.dumps(
                {
                    "headline": "Synthesized Headline V2",
                    "dek": "Concise deck V2.",
                    "status": "developing",
                    "lede": f"Summary [[ref:u{a_new}]].",
                    "sections": [
                        {
                            "title": "Latest",
                            "time_label": "1m ago",
                            "paragraphs": [f"Update covered by DW [[ref:u{a_new}]] and BBC [[ref:u{a_mid}]]."],
                        }
                    ],
                    "disagreements": "",
                }
            )

        with mock.patch.object(self.rt, "_complete_role_prompt", side_effect=garbage_then_good):
            r1 = self.rt.news.synthesize_story_article(story_id=sid, allow_llm=True)
            self.assertEqual(r1["model"], "fallback")
            self.assertFalse(r1["cached"])

            # Force regenerate with valid JSON -> caches under model openai:gpt-5 (cloud)
            r2 = self.rt.news.synthesize_story_article(story_id=sid, force=True, allow_llm=True)
            self.assertEqual(r2["model"], "openai:gpt-5 (cloud)")
            self.assertFalse(r2["cached"])
            self.assertEqual(calls, 2)

            # Calling again without changes must hit cache without calling LLM
            r3 = self.rt.news.synthesize_story_article(story_id=sid, allow_llm=True)
            self.assertTrue(r3["cached"])
            self.assertEqual(calls, 2)

        # Adding a new matching article changes updates hash and forces regeneration
        now = time.time()
        self.rt.news.upsert_article(
            {
                "url": "https://www.ft.com/content/north-sea-grid-ft",
                "domain": "ft.com",
                "family": "ft",
                "title": "North Sea offshore wind interconnector treaty adds financing details",
                "snippet": "Financing terms were finalized today for North Sea grid wind interconnectors.",
                "body_text": "Financing terms were finalized today for North Sea grid wind interconnectors.",
                "published_at": now - 60,
            },
            language="en",
        )
        self.rt.news.sync_followed_stories(synthesize_new=True, force_story_id=sid, allow_llm_in_bg=False)
        with mock.patch.object(self.rt, "_complete_role_prompt", side_effect=garbage_then_good):
            r4 = self.rt.news.synthesize_story_article(story_id=sid, allow_llm=True)
            self.assertFalse(r4["cached"])
            self.assertEqual(calls, 3)

        # Cluster cache hit + force refresh check
        c1 = self.rt.news.synthesize_story_article(cluster_id=cid, allow_llm=False)
        c2 = self.rt.news.synthesize_story_article(cluster_id=cid, allow_llm=False)
        self.assertFalse(c1["cached"])
        self.assertTrue(c2["cached"])

    def test_http_routes_auth_lock_refresh_and_read_on_open(self) -> None:
        cid, sid, _a_new, _a_mid, _a_old = self._seed_cluster_and_story()
        # Simulate one unread update on the pinned story
        with self.rt.store_lock:
            self.rt.store.db.execute("UPDATE satz_news_followed_story_updates SET is_new = 1 WHERE story_id = ?", (sid,))
            self.rt.store.db.execute("UPDATE satz_news_followed_stories SET unread_updates = 2 WHERE story_id = ?", (sid,))
            self.rt.store.db.commit()

        srv = make_sidecar_server(self.rt, host="127.0.0.1", port=0, auth_token="tok-art-1")
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        try:
            # 1. Missing token -> 401
            code, _ = _http_json(f"{base}/news/story/article?story_id={sid}")
            self.assertEqual(code, 401)

            # 2. Opening pinned article marks it read and returns ArticleDoc
            code, body = _http_json(f"{base}/news/story/article?story_id={sid}", token="tok-art-1")
            self.assertEqual(code, 200)
            self.assertTrue(body["ok"])
            self.assertEqual(body["article"]["kind"], "article")
            stories_after = self.rt.news.list_followed_stories()["stories"]
            self.assertEqual(stories_after[0]["unread_updates"], 0)

            # 3. POST refresh regenerates cached article
            code, ref_body = _http_json(
                f"{base}/news/story/article/refresh",
                method="POST",
                payload={"cluster_id": cid},
                token="tok-art-1",
            )
            self.assertEqual(code, 200)
            self.assertTrue(ref_body["ok"])
            self.assertFalse(ref_body["cached"])

            # 4. Missing story/cluster -> 404
            code, _ = _http_json(f"{base}/news/story/article?story_id=story-missing", token="tok-art-1")
            self.assertEqual(code, 404)

            # 5. Locked profile -> 403
            self.rt.passwords.lock_profile()
            code, _ = _http_json(f"{base}/news/story/article?story_id={sid}", token="tok-art-1")
            self.assertEqual(code, 403)
            code, _ = _http_json(
                f"{base}/news/story/article/refresh",
                method="POST",
                payload={"story_id": sid},
                token="tok-art-1",
            )
            self.assertEqual(code, 403)
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
