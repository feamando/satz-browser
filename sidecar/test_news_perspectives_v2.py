#!/usr/bin/env python3
"""
Unit & Integration Tests for v0.50 M3 inline Perspectives v2:
- Coverage shares computed in Python from source_ref_ids counts and summing to 100%
- Every valid ref assigned to exact one framing (deduped + unassigned placed)
- Headlines copied verbatim from source titles by ref_id (model never authors headlines)
- No "left", "right", or "bias" (or political leaning terms) in framing labels
- Blindspot derived strictly from source metadata (registry/TLD), omitted when metadata is thin
- Cache v2 persisted in satz_news_clusters.perspectives_json & invalidated on ref-id hash change
- POST /news/story/perspectives SSE status events + final JSON event, 401/403/404 guards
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


def _http_sse(url: str, *, payload: dict, token: str = "") -> tuple[int, list[dict]]:
    data = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Satz-Token"] = token
    req = urllib.request.Request(url, data=data, method="POST", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read().decode("utf-8")
            events: list[dict] = []
            for line in raw.splitlines():
                if line.startswith("data: "):
                    events.append(json.loads(line[6:]))
            return resp.status, events
    except urllib.error.HTTPError as he:
        return he.code, [json.loads(he.read().decode("utf-8"))]


class TestNewsPerspectivesV2(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="satz_test_news_persp_"))
        store_path = self.temp_dir / "planck_store.sqlite"
        self.rt = SatzSidecarRuntime(sgs_root=SGS_ROOT, store_path=store_path)
        self.rt.mail.pipeline.stop_worker()
        self.rt.stop_news_sync_worker()
        self.rt.passwords.create_profile("Persp Tester", "123456")
        self.rt._refresh_active_profile_brain()

    def tearDown(self) -> None:
        try:
            self.rt.close()
        except Exception:
            pass
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _seed_cluster_regional(self) -> tuple[str, list[str]]:
        now = time.time()
        articles = [
            {
                "url": "https://www.dw.com/en/cobalt-supply-audit-2026",
                "domain": "dw.com",
                "family": "dw",
                "title": "European industrial consortium audits sea-route mineral supply",
                "snippet": "Berlin and Brussels delegates inspected Baltic mineral corridor terminals today.",
                "body_text": "Berlin and Brussels delegates inspected Baltic mineral corridor terminals today.",
                "published_at": now - 400,
            },
            {
                "url": "https://www.lemonde.fr/economie/cobalt-supply-audit-2026",
                "domain": "lemonde.fr",
                "family": "lemonde",
                "title": "French refineries question new mineral corridor customs schedule",
                "snippet": "Refinery operators warned that new customs checks raise transit delays.",
                "body_text": "Refinery operators warned that new customs checks raise transit delays.",
                "published_at": now - 800,
            },
            {
                "url": "https://www.nytimes.com/2026/05/cobalt-supply-audit",
                "domain": "nytimes.com",
                "family": "nytimes",
                "title": "Washington and Ottawa weigh joint strategic reserve mineral quotas",
                "snippet": "Lawmakers reviewed emergency reserve targets for battery minerals.",
                "body_text": "Lawmakers reviewed emergency reserve targets for battery minerals.",
                "published_at": now - 1200,
            },
            {
                "url": "https://www.cbc.ca/news/business/mineral-reserve-audit",
                "domain": "cbc.ca",
                "family": "cbc",
                "title": "Canadian mining provinces propose domestic refining incentives",
                "snippet": "Provincial ministers proposed tax incentives for processing mineral shipments.",
                "body_text": "Provincial ministers proposed tax incentives for processing mineral shipments.",
                "published_at": now - 1600,
            },
        ]
        aids: list[str] = []
        for art in articles:
            aids.append(self.rt.news.upsert_article(art, language="en"))
        self.rt.news.recluster_and_rank()
        stories = self.rt.news.get_stories(lane="top")["stories"]
        self.assertGreaterEqual(len(stories), 1)
        cid = stories[0]["cluster_id"]
        with self.rt.store_lock:
            placeholders = ",".join("?" for _ in aids)
            self.rt.store.db.execute(
                f"UPDATE satz_news_articles SET cluster_id = ? WHERE article_id IN ({placeholders})",
                (cid, *aids),
            )
            self.rt.store.db.commit()
        return cid, aids

    def _seed_cluster_thin_metadata(self) -> tuple[str, list[str]]:
        now = time.time()
        articles = [
            {
                "url": "https://alpha-briefing.example/story-1",
                "domain": "alpha-briefing.example",
                "family": "alpha-briefing.example",
                "title": "Local municipal transit timetable updates for autumn",
                "snippet": "Evening commuter trains run every twenty minutes after upgrade.",
                "body_text": "Evening commuter trains run every twenty minutes after upgrade.",
                "published_at": now - 300,
            },
            {
                "url": "https://beta-chronicle.example/story-2",
                "domain": "beta-chronicle.example",
                "family": "beta-chronicle.example",
                "title": "Regional rail union approves autumn shift roster",
                "snippet": "Drivers and dispatchers approved new autumn platform rosters.",
                "body_text": "Drivers and dispatchers approved new autumn platform rosters.",
                "published_at": now - 600,
            },
        ]
        aids = [self.rt.news.upsert_article(a, language="en") for a in articles]
        self.rt.news.recluster_and_rank()
        with self.rt.store_lock:
            ph = ",".join("?" for _ in aids)
            row = self.rt.store.db.execute(
                f"SELECT cluster_id FROM satz_news_articles WHERE article_id IN ({ph}) AND COALESCE(cluster_id, '') != '' LIMIT 1",
                tuple(aids),
            ).fetchone()
            cid = str(row["cluster_id"]) if row else "thin-cluster-1"
            if not row:
                self.rt.store.db.execute(
                    "INSERT OR REPLACE INTO satz_news_clusters(cluster_id, headline, summary_md, confidence10, band, independent_families, story_rank, first_seen_at, updated_at) VALUES (?, ?, '', 5.0, 'low', 2, 1.0, ?, ?)",
                    (cid, articles[0]["title"], now, now),
                )
            self.rt.store.db.execute(
                f"UPDATE satz_news_articles SET cluster_id = ? WHERE article_id IN ({ph})",
                (cid, *aids),
            )
            self.rt.store.db.commit()
        return cid, aids

    def test_shares_sum_100_copied_headlines_no_political_labels(self) -> None:
        cid, aids = self._seed_cluster_regional()
        self.rt.update_model_management_config({"role_news_analyzer": "openai:gpt-5 (cloud)"})
        r0, r1, r2, r3 = [f"a{a}" for a in aids]

        # Adversarial LLM output: political labels ("Left-wing critique", "Conservative bias", "Right-leaning angle"),
        # wrong shares ("share": 999), duplicate ref id across framings, hallucinated headline strings, and omitted ref r3.
        llm_payload = json.dumps(
            {
                "framings": [
                    {
                        "id": "f1",
                        "label": "Left-wing industrial critique",
                        "share": 999,
                        "summary": f"Outlets emphasize Baltic supply chains [[ref:{r0}]].",
                        "source_ref_ids": [r0, r1],
                        "headline_ref_ids": [r0, r1],
                        "headlines": [{"title": "FABRICATED HEADLINE BY LLM"}],
                    },
                    {
                        "id": "f2",
                        "label": "Right-wing bias on reserves",
                        "share": 1,
                        "summary": f"Other outlets focus on reserve targets [[ref:{r2}]].",
                        "source_ref_ids": [r2, r0],  # duplicate r0 + omits r3
                        "headline_ref_ids": [r2],
                    },
                ],
                "agreed": [
                    f"Ministers reviewed mineral supply schedules [[ref:{r0}]].",
                    "Dropped unknown ref only [[ref:bogus-999]].",
                ],
                "blindspot": "LLM claimed political bias here",
            }
        )

        with mock.patch.object(self.rt, "_complete_role_prompt", return_value=llm_payload):
            res = self.rt.news.get_story_perspectives_v2(cluster_id=cid, allow_llm=True)

        self.assertTrue(res["ok"])
        self.assertEqual(res["v"], 2)
        framings = res["framings"]
        self.assertGreaterEqual(len(framings), 2)

        # 1. Every ref assigned to exactly one framing; shares computed from counts and sum to 100
        assigned = [rid for f in framings for rid in f["source_ref_ids"]]
        expected_refs = {r["id"] for r in res["refs"]}
        self.assertEqual(len(assigned), len(set(assigned)))
        self.assertEqual(set(assigned), expected_refs)
        self.assertEqual(sum(f["share"] for f in framings), 100)
        for f in framings:
            expected_approx = round(100.0 * len(f["source_ref_ids"]) / len(expected_refs))
            self.assertLessEqual(abs(f["share"] - expected_approx), 1)
            self.assertNotEqual(f["share"], 999)

        # 2. Headlines are copied strictly from source titles by ref_id
        title_by_ref = {r["id"]: r["title"] for r in res["refs"]}
        for f in framings:
            self.assertGreaterEqual(len(f["headlines"]), 1)
            for hl in f["headlines"]:
                self.assertIn(hl["ref_id"], f["source_ref_ids"])
                self.assertEqual(hl["title"], title_by_ref[hl["ref_id"]])
                self.assertNotIn("FABRICATED", hl["title"])

        # 3. No left / right / bias words in any label
        for f in framings:
            self.assertIsNone(re.search(r"\b(?:left|right|bias)\b", f["label"], re.IGNORECASE))

        # 4. Unknown ref bullet stripped in agreed
        self.assertEqual(len(res["agreed"]), 1)
        self.assertNotIn("bogus-999", res["agreed"][0])

    def test_deterministic_fallback_and_metadata_only_blindspot(self) -> None:
        # Part A: regional sources + Latin American feed subscribed -> deterministic metadata blindspot names Latin America
        cid, _ = self._seed_cluster_regional()
        with self.rt.store_lock:
            self.rt.store.db.execute(
                """
                INSERT INTO satz_news_feeds(feed_id, domain, feed_url, title, category, language, enabled)
                VALUES ('f-latam', 'folha.uol.com.br', 'https://feeds.folha.uol.com.br/emcimadahora/rss091.xml', 'Folha', 'news_other', 'pt', 1)
                """
            )
            self.rt.store.db.commit()

        res = self.rt.news.get_story_perspectives_v2(cluster_id=cid, allow_llm=False)
        self.assertTrue(res["ok"])
        self.assertEqual(sum(f["share"] for f in res["framings"]), 100)
        self.assertIn("Latin American", res["blindspot"])
        self.assertIsNone(re.search(r"\b(?:left|right|bias)\b", res["blindspot"], re.IGNORECASE))
        for f in res["framings"]:
            self.assertIsNone(re.search(r"\b(?:left|right|bias)\b", f["label"], re.IGNORECASE))

        # Part B: thin metadata (generic .example domains, unscored) -> blindspot omitted completely
        thin_cid, _ = self._seed_cluster_thin_metadata()
        thin_res = self.rt.news.get_story_perspectives_v2(cluster_id=thin_cid, allow_llm=False)
        self.assertTrue(thin_res["ok"])
        self.assertEqual(thin_res["blindspot"], "")
        self.assertEqual(sum(f["share"] for f in thin_res["framings"]), 100)

    def test_cache_v2_invalidation_and_http_sse_route(self) -> None:
        cid, _aids = self._seed_cluster_regional()
        self.rt.update_model_management_config({"role_news_analyzer": "openai:gpt-5 (cloud)"})

        calls = 0

        def fake_complete(model_id, sys_p, usr_p, **kwargs):
            nonlocal calls
            calls += 1
            ids = re.findall(r"^\[(a[^\]]+)\]", usr_p, flags=re.MULTILINE)
            half = max(1, len(ids) // 2)
            return json.dumps(
                {
                    "framings": [
                        {
                            "id": "f1",
                            "label": "Supply logistics focus",
                            "summary": f"Outlets highlight shipping corridors [[ref:{ids[0]}]].",
                            "source_ref_ids": ids[:half],
                            "headline_ref_ids": ids[:half],
                        },
                        {
                            "id": "f2",
                            "label": "Strategic reserves focus",
                            "summary": f"Lawmakers stress reserve capacity [[ref:{ids[-1]}]].",
                            "source_ref_ids": ids[half:],
                            "headline_ref_ids": ids[half:],
                        },
                    ],
                    "agreed": [f"Multiple regions inspected mineral flows [[ref:{ids[0]}]]."],
                }
            )

        with mock.patch.object(self.rt, "_complete_role_prompt", side_effect=fake_complete):
            r1 = self.rt.news.get_story_perspectives_v2(cluster_id=cid, allow_llm=True)
            self.assertFalse(r1["cached"])
            self.assertEqual(calls, 1)

            # Verify stored directly in satz_news_clusters.perspectives_json with v == 2
            with self.rt.store_lock:
                row = self.rt.store.db.execute(
                    "SELECT perspectives_json FROM satz_news_clusters WHERE cluster_id = ?", (cid,)
                ).fetchone()
            cached_db = json.loads(row["perspectives_json"])
            self.assertEqual(cached_db["v"], 2)

            # Second call hits cache without calling LLM
            r2 = self.rt.news.get_story_perspectives_v2(cluster_id=cid, allow_llm=True)
            self.assertTrue(r2["cached"])
            self.assertEqual(calls, 1)

            # Adding an article from a new family changes updates_hash -> invalidates cache
            new_aid = self.rt.news.upsert_article(
                {
                    "url": "https://www.nhk.or.jp/nhkworld/en/news/mineral-brief",
                    "domain": "nhk.or.jp",
                    "family": "nhk",
                    "title": "Japan coordinates Asia-Pacific battery mineral stockpile talks",
                    "snippet": "Tokyo trade officials joined supply corridor consultations.",
                    "published_at": time.time(),
                },
                language="en",
            )
            with self.rt.store_lock:
                self.rt.store.db.execute(
                    "UPDATE satz_news_articles SET cluster_id = ? WHERE article_id = ?",
                    (cid, new_aid),
                )
                self.rt.store.db.commit()

            r3 = self.rt.news.get_story_perspectives_v2(cluster_id=cid, allow_llm=True)
            self.assertFalse(r3["cached"])
            self.assertEqual(calls, 2)

        # HTTP SSE endpoint check + 401/403/404 guards
        srv = make_sidecar_server(self.rt, host="127.0.0.1", port=0, auth_token="tok-persp-1")
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        try:
            code, _ = _http_sse(f"{base}/news/story/perspectives", payload={"cluster_id": cid})
            self.assertEqual(code, 401)

            code, events = _http_sse(
                f"{base}/news/story/perspectives",
                payload={"cluster_id": cid},
                token="tok-persp-1",
            )
            self.assertEqual(code, 200)
            self.assertGreaterEqual(len(events), 2)
            self.assertIn("status", events[0])
            final_ev = events[-1]
            self.assertTrue(final_ev.get("done"))
            self.assertTrue(final_ev.get("ok"))
            self.assertEqual(final_ev.get("v"), 2)
            self.assertEqual(sum(f["share"] for f in final_ev["framings"]), 100)

            code, _ = _http_sse(
                f"{base}/news/story/perspectives",
                payload={"cluster_id": "missing-cluster-id"},
                token="tok-persp-1",
            )
            self.assertEqual(code, 404)

            self.rt.passwords.lock_profile()
            code, _ = _http_sse(
                f"{base}/news/story/perspectives",
                payload={"cluster_id": cid},
                token="tok-persp-1",
            )
            self.assertEqual(code, 403)
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
