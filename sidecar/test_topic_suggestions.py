"""
v0.24 F2/F3: dynamic, personal News topic suggestions.

Every suggestion test runs on synthetic profiles whose interests have nothing to do with the owner's (cooking +
cycling, law + EU policy, music + Korean culture). Signals are seeded through the same tables the app writes
(satz_behavior_events, satz_news_articles via upsert_article, satz_news_topics via manage_topic) and the REAL
collector, clustering and gates run on top. The only stub is `_FakeBrain`, a stand-in for the encrypted Brain
store's `list_entities()` (the data source, not the ranking logic).
"""

from __future__ import annotations

import json
import os
import random
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

SIDECAR_DIR = Path(__file__).resolve().parent
SGS_ROOT = SIDECAR_DIR.parent.parent / "sgs"
for _p in (SIDECAR_DIR, SGS_ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

os.environ.setdefault("SATZ_NEWS_RECLUSTER_INLINE", "1")
os.environ.setdefault("SATZ_DISABLE_AUTO_NEWS_SYNC", "1")

from satz_models import SatzSidecarRuntime, select_active_tab_sources, settings_turn_wants_all_open_tabs  # noqa: E402
from satz_tools.fallback import is_news_settings_status_question, maybe_fallback_news_settings_cards  # noqa: E402
from satz_tools.news_settings import (  # noqa: E402
    _TOPIC_CATALOG,
    _build_topic_suggestions,
    build_news_settings_state_block,
    news_settings_suggest_topics,
)
from satz_tools.topic_signals import TopicSignalCollector, binom_sf, extract_subject_phrases  # noqa: E402
from satz_web_harness import WebSearchSessionHarness, build_cloud_web_system_addendum, build_local_tool_system_addendum  # noqa: E402

DAY = 86400.0

# Catalog beats whose ordering v0.22 tuned around the owner's own prompt. None may surface for these profiles
# unless the profile itself asked for them.
OWNER_BEATS = {
    "Gaming & RPGs",
    "Strategy & 4X Games",
    "Cyberpunk & Sci-Fi Culture",
    "Japan Culture & History",
    "Cinema & Sci-Fi Film",
    "Startups & Scaleups",
    "World History",
    "Semiconductors & Supply Chains",
    "AI & Foundation Models",
}



class _FakeBrain:
    """Stand-in for SatzBrain.list_entities() (unlocked); the encrypted Brain store itself is out of scope here."""

    locked = False

    def __init__(self, entities: list[dict[str, Any]]) -> None:
        self._ents = entities

    def list_entities(self) -> list[dict[str, Any]]:
        return list(self._ents)

    def scrub_pii_for_external_query(self, text: str) -> str:
        return text


PROFILES: dict[str, dict[str, Any]] = {
    "cooking_cycling": {
        "tracked": [("Cycling", ["cycling", "peloton", "bike race"])],
        "asks": ["Is Yotam Ottolenghi releasing a new cookbook?", "What does Yotam Ottolenghi put in his tahini sauce?"],
        "ask_article": "Yotam Ottolenghi opens a vegetable-first bistro in Lisbon",
        "related": ("Tadej Pogacar", "cycling", [
            "Tadej Pogacar dominates mountain stage as cycling rivals crack",
            "Peloton watches Tadej Pogacar sprint clear on cobbled finale",
            "Bike race organisers confirm Tadej Pogacar for autumn classic",
        ]),
        "trending": ("Michelin Guide", [
            "Michelin Guide awards three stars to Basque seafood tavern",
            "Inspectors behind the Michelin Guide reveal surprise Copenhagen bakery pick",
            "Michelin Guide expands coverage to Vietnamese street kitchens",
        ]),
        "brain": [{"name": "Sourdough Starter Project", "type": "project"}, {"name": "Rafael Mendes", "type": "person"}],
        "brain_article": "Home bakers revive the Sourdough Starter Project during winter",
        "person_ask": "What did Rafael Mendes say about the Sourdough Starter Project?",
    },
    "law_eu": {
        "tracked": [("EU Competition Law", ["antitrust", "competition law", "digital markets act"])],
        "asks": ["What is the Court of Justice deciding on data transfers?", "When will the Court of Justice rule on Schrems?"],
        "ask_article": "Court of Justice hears landmark appeal on cross-border data transfers",
        "related": ("Margrethe Vestager", "antitrust", [
            "Margrethe Vestager defends antitrust fine against search giant",
            "Competition law scholars invite Margrethe Vestager to university faculty",
            "Digital markets act review: Margrethe Vestager warns enforcement lags cloud",
        ]),
        "trending": ("European Ombudsman", [
            "European Ombudsman opens inquiry into lobbying meeting disclosures",
            "Report by the European Ombudsman criticises procurement transparency",
            "European Ombudsman demands faster access to tender documents",
        ]),
        "brain": [{"name": "GDPR Compliance Audit", "type": "project"}, {"name": "Ingrid Solberg", "type": "person"}],
        "brain_article": "Regulators publish checklist for the GDPR Compliance Audit season",
        "person_ask": "Did Ingrid Solberg send the GDPR Compliance Audit memo?",
    },
    "music_korea": {
        "tracked": [("K-pop", ["k-pop", "kpop", "idol group"])],
        "asks": ["When is the Seoul Jazz Festival lineup announced?", "Which artists play the Seoul Jazz Festival?"],
        "ask_article": "Seoul Jazz Festival unveils first wave of international headliners",
        "related": ("Hybe Labels", "k-pop", [
            "Hybe Labels restructures k-pop subsidiaries after earnings miss",
            "Idol group quintet debuts under Hybe Labels with chart-topping single",
            "Hybe Labels signs Latin America distribution pact for kpop catalogue",
        ]),
        "trending": ("Busan Philharmonic", [
            "Busan Philharmonic announces free open-air summer concert series",
            "Conductor appointed to lead the Busan Philharmonic from next season",
            "Busan Philharmonic commissions symphony inspired by fishing villages",
        ]),
        "brain": [{"name": "Gayageum Lessons", "type": "topic"}, {"name": "Min-jun Park", "type": "person"}],
        "brain_article": "Gayageum Lessons draw record numbers at community centres",
        "person_ask": "Can Min-jun Park recommend Gayageum Lessons teachers?",
    },
}


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="satz_test_topic_sugg_"))
        self.rt = SatzSidecarRuntime(sgs_root=SGS_ROOT, store_path=self.temp_dir / "planck_store.sqlite")
        self.rt.mail.pipeline.stop_worker()
        self.web_patch = mock.patch.object(self.rt.web, "search", return_value=[])
        self.web_patch.start()
        self.now = time.time()
        self._url_n = 0

    def tearDown(self) -> None:
        self.web_patch.stop()
        try:
            self.rt.close()
        except Exception:
            pass
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    # ── seeding helpers (real write paths) ─────────────────────────────────
    def _article(self, title: str, age_s: float, domain: str = "") -> None:
        self._url_n += 1
        self.rt.news.upsert_article(
            {
                "url": f"https://news{self._url_n % 7}.example/a/{self._url_n}",
                "domain": domain or f"news{self._url_n % 7}.example",
                "title": title,
                "snippet": title,
                "published_at": self.now - age_s,
            }
        )

    def _ask(self, query: str, age_s: float) -> None:
        with self.rt.store_lock:
            self.rt.store.db.execute(
                "INSERT INTO satz_behavior_events (profile_id, event_type, domain, url, query, metadata_json, ts) VALUES ('default', 'chat_prompt', '', '', ?, '{}', ?)",
                (query, self.now - age_s),
            )
            self.rt.store.db.commit()

    def _filler(self, n: int, min_age_d: float, max_age_d: float, seed: int) -> None:
        # Unrelated background stories with no shared template words (otherwise the clusterer rightly merges them).
        rnd = random.Random(seed)

        def _word() -> str:
            return "".join(rnd.choice("bcdfghklmnprstvz") + rnd.choice("aeiou") for _ in range(3))

        for _i in range(n):
            words = [_word() for _ in range(5)]
            self._article(" ".join([words[0].title(), *words[1:]]), rnd.uniform(min_age_d, max_age_d) * DAY)

    def _seed_profile(self, spec: dict[str, Any]) -> None:
        for name, kws in spec["tracked"]:
            self.rt.news.manage_topic({"action": "add", "name": name, "keywords": kws, "watch": False, "recluster": False})
        for i, q in enumerate(spec["asks"]):
            self._ask(q, (i + 1) * 3600.0)
        self._article(spec["ask_article"], 5 * 3600.0)
        self._article(spec["brain_article"], 30 * 3600.0)
        self._article(spec["brain_article"] + " again", 50 * 3600.0)
        for i, hl in enumerate(spec["related"][2]):
            self._article(hl, (4 + i) * DAY)
        for i, hl in enumerate(spec["trending"][1]):
            self._article(hl, (2 + 6 * i) * 3600.0)
        # Realistic feed volume (real profiles see ~250 clusters a week): a 4-day baseline the trending spike is
        # measured against, plus unrelated recent stories. Tiny feeds get no "trending" by design (see NOTES_v0.24).
        self._filler(80, 3.5, 6.5, seed=len(spec["asks"][0]))
        self._filler(20, 0.1, 2.8, seed=7)
        self.rt.news.recluster_and_rank()

    def _brain(self, ents: list[dict[str, Any]]):
        return mock.patch.object(self.rt, "brain", _FakeBrain(ents))


class TestSyntheticProfiles(_Base):
    def _run_profile(self, key: str) -> list[dict[str, Any]]:
        spec = PROFILES[key]
        self._seed_profile(spec)
        with self._brain(spec["brain"]):
            return _build_topic_suggestions(self.rt, "", limit=8)

    def _check_profile(self, key: str) -> None:
        spec = PROFILES[key]
        sugg = self._run_profile(key)
        by_name = {s["name"]: s for s in sugg}
        names_low = " | ".join(by_name).lower()
        msg = json.dumps(sugg, indent=1)

        ask_subject = extract_subject_phrases(spec["asks"][0])[-1]
        self.assertIn(ask_subject, by_name, msg)
        self.assertEqual(by_name[ask_subject]["reason"], "You asked about this 2 times", msg)
        self.assertEqual(by_name[ask_subject]["source"], "asks")

        rel_name, rel_kw, _ = spec["related"]
        self.assertIn(rel_name, by_name, msg)
        parent = spec["tracked"][0][0]
        self.assertEqual(by_name[rel_name]["reason"], f"Related to {parent}", msg)
        self.assertEqual(by_name[rel_name]["parent_topic"], parent)

        trend_name = spec["trending"][0]
        self.assertIn(trend_name, by_name, msg)
        self.assertTrue(by_name[trend_name]["reason"].startswith("Trending in your feeds"), msg)

        brain_topic = spec["brain"][0]
        self.assertIn(brain_topic["name"], by_name, msg)
        self.assertEqual(by_name[brain_topic["name"]]["reason"], f"From your Brain ({brain_topic['type']})", msg)

        # tracked topics never come back, people never surface, and no owner-tuned catalog beat leaks in
        for tracked, _kws in spec["tracked"]:
            self.assertNotIn(tracked.lower(), [n.lower() for n in by_name], msg)
        person = next(e["name"] for e in spec["brain"] if e["type"] == "person")
        self.assertNotIn(person.lower(), names_low, msg)
        self.assertFalse(OWNER_BEATS & set(by_name), msg)
        self.assertFalse(any(s["source"] == "catalog" for s in sugg), msg)
        for s in sugg:
            self.assertNotIn("Popular news beat", s["reason"])
            self.assertTrue(s["keywords"])

    def test_profile_cooking_cycling(self) -> None:
        self._check_profile("cooking_cycling")

    def test_profile_law_eu_policy(self) -> None:
        self._check_profile("law_eu")

    def test_profile_music_korean_culture(self) -> None:
        self._check_profile("music_korea")

    def test_person_named_in_questions_is_never_suggested(self) -> None:
        for key, spec in PROFILES.items():
            with self.subTest(profile=key):
                self.tearDown()
                self.setUp()
                self._seed_profile(spec)
                self._ask(spec["person_ask"], 1800.0)
                self._ask(spec["person_ask"], 2400.0)
                person = next(e["name"] for e in spec["brain"] if e["type"] == "person")
                self._article(f"{person} speaks at regional conference", 7200.0)
                with self._brain(spec["brain"]):
                    names = [s["name"].lower() for s in _build_topic_suggestions(self.rt, "", limit=8)]
                self.assertFalse(any(person.lower() in n or n in person.lower() for n in names), (person, names))

    def test_suppressed_topic_is_never_suggested(self) -> None:
        spec = PROFILES["law_eu"]
        self._seed_profile(spec)
        self.rt.news.manage_topic({"action": "add", "name": "Margrethe Vestager", "watch": False, "recluster": False})
        self.rt.news.manage_topic({"action": "suppress", "name": "Margrethe Vestager"})
        with self._brain(spec["brain"]):
            names = [s["name"] for s in _build_topic_suggestions(self.rt, "", limit=8)]
        self.assertNotIn("Margrethe Vestager", names)

    def test_hint_filters_on_word_boundaries(self) -> None:
        spec = PROFILES["music_korea"]
        self._seed_profile(spec)
        with self._brain(spec["brain"]):
            jazz = _build_topic_suggestions(self.rt, "jazz", limit=8)
            busan = _build_topic_suggestions(self.rt, "busan", limit=8)
        self.assertIn("Seoul Jazz Festival", [s["name"] for s in jazz])
        self.assertNotIn("Hybe Labels", [s["name"] for s in jazz])
        self.assertIn("Busan Philharmonic", [s["name"] for s in busan])


class TestColdStartAndEmptyResults(_Base):
    def test_cold_start_uses_neutral_labelled_catalog(self) -> None:
        sugg = _build_topic_suggestions(self.rt, "", limit=8)
        self.assertTrue(sugg)
        for s in sugg:
            self.assertEqual(s["source"], "catalog")
            self.assertEqual(s["reason"], "Starter suggestion (Satz learns from your reading)")
        # The neutral order leads with broad beats, not the niche ones v0.22 front-loaded for the owner.
        niche = {"Gaming & RPGs", "Strategy & 4X Games", "Cyberpunk & Sci-Fi Culture", "Japan Culture & History", "Cinema & Sci-Fi Film"}
        self.assertFalse(niche & {s["name"] for s in sugg}, [s["name"] for s in sugg])
        self.assertNotIn("Gaming & RPGs", [it["name"] for it in _TOPIC_CATALOG[:5]])

    def test_vague_hint_on_cold_profile_still_offers_starters(self) -> None:
        self.assertTrue(_build_topic_suggestions(self.rt, "something interesting", limit=8))

    def test_empty_result_explains_why(self) -> None:
        self.rt.news.manage_topic({"action": "add", "name": "Cycling", "keywords": ["cycling", "peloton"], "watch": False, "recluster": False})
        tracked = news_settings_suggest_topics(self.rt, None, "cycling")["model_payload"]
        self.assertEqual(tracked["suggestions"], [])
        self.assertEqual(tracked["already_tracked_matches"], ["Cycling"])
        self.assertIn("already tracked", tracked["note"])
        none = news_settings_suggest_topics(self.rt, None, "beekeeping")["model_payload"]
        self.assertEqual(none["suggestions"], [])
        self.assertIn("manage_topic", none["note"])

    def test_binomial_rejects_chance_overlap(self) -> None:
        self.assertGreater(binom_sf(3, 6, 31 / 242), 0.01)  # broad word in 3 of a 6-cluster topic: chance
        self.assertLess(binom_sf(3, 4, 1 / 244), 0.01)  # rare name concentrated in a topic: signal


class TestSuperseededClustersAndSignals(_Base):
    def test_recluster_drops_orphan_clusters_but_keeps_referenced_ones(self) -> None:
        self._article("Seoul Jazz Festival unveils first wave of headliners", 3600.0)
        self.rt.news.recluster_and_rank()
        with self.rt.store_lock:
            db = self.rt.store.db
            for cid, hidden in (("orphan-plain", 0), ("orphan-hidden", 1), ("orphan-seed", 0), ("orphan-brain", 0)):
                db.execute(
                    """INSERT INTO satz_news_clusters (cluster_id, headline, summary_md, confidence10, band, independent_families,
                       topic_tags_json, story_rank, first_seen_at, updated_at, is_hidden, brain_slug)
                       VALUES (?, 'stale', '', 5, 'good', 1, '["K-pop"]', 1, ?, ?, ?, ?)""",
                    (cid, self.now, self.now, hidden, "stale-slug" if cid == "orphan-brain" else None),
                )
            db.commit()
        pin = self.rt.news.pin_followed_story(title="Seoul Jazz Festival", keywords=["seoul jazz"])
        with self.rt.store_lock:
            self.rt.store.db.execute("UPDATE satz_news_followed_stories SET seed_cluster_id = 'orphan-seed' WHERE story_id = ?", (pin["story"]["story_id"],))
            self.rt.store.db.commit()
        self.rt.news.recluster_and_rank()
        with self.rt.store_lock:
            ids = {r[0] for r in self.rt.store.db.execute("SELECT cluster_id FROM satz_news_clusters").fetchall()}
        self.assertNotIn("orphan-plain", ids)
        self.assertNotIn("orphan-brain", ids)  # auto Brain sync is not a user reference; the Brain page outlives the row
        self.assertIn("orphan-hidden", ids)
        self.assertIn("orphan-seed", ids)

    def test_collector_ignores_clusters_without_articles(self) -> None:
        with self.rt.store_lock:
            for i in range(3):
                self.rt.store.db.execute(
                    """INSERT INTO satz_news_clusters (cluster_id, headline, summary_md, confidence10, band, independent_families,
                       topic_tags_json, story_rank, first_seen_at, updated_at, is_hidden)
                       VALUES (?, ?, '', 5, 'good', 2, '[]', 1, ?, ?, 0)""",
                    (f"ghost-{i}", f"Ghost Orchestra tour stop {i}", self.now, self.now),
                )
            self.rt.store.db.commit()
        self.assertEqual(TopicSignalCollector(self.rt)._clusters(), [])

    def test_polluted_search_history_does_not_tag_stories(self) -> None:
        # `queries` also records captured tab titles; generic tokens from them must not tag headlines.
        for t in ("Re: good chop funnel regression", "a task awaits your approval", "good chop funnel regression"):
            for d in range(3):
                self.rt.store.log_query(t, t)
        self._article("A good night for the opposition in regional elections", 3600.0)
        self.rt.news.recluster_and_rank()
        terms = [s["term"].lower() for s in self.rt.news.build_local_interest_signals()]
        self.assertFalse(any("chop" in t or "task" in t for t in terms), terms)
        with self.rt.store_lock:
            tags = [r[0] for r in self.rt.store.db.execute("SELECT topic_tags_json FROM satz_news_clusters").fetchall()]
        self.assertTrue(all(t in ("[]", "") or "chop" not in t for t in tags), tags)

    def test_brain_doc_titles_only_tag_when_feeds_name_them(self) -> None:
        ents = [{"name": "Growth Standup Notes", "type": "project"}, {"name": "Seoul Jazz Festival", "type": "topic"}]
        self._article("Seoul Jazz Festival unveils first wave of headliners", 3600.0)
        self._article("Growth slows across Asian export markets", 7200.0)
        with self._brain(ents):
            sig_terms = [s["term"] for s in self.rt.news.build_local_interest_signals()]
            self.rt.news.recluster_and_rank()
        self.assertIn("Seoul Jazz Festival", sig_terms)
        self.assertNotIn("Growth Standup Notes", sig_terms)
        with self.rt.store_lock:
            growth = self.rt.store.db.execute("SELECT topic_tags_json FROM satz_news_clusters WHERE headline LIKE 'Growth slows%'").fetchone()
        self.assertNotIn("Growth Standup", growth[0] or "")


class TestStatusQuestionsStateBlockAndSources(_Base):
    def _harness(self, combined_sources: list[dict[str, Any]] | None = None) -> WebSearchSessionHarness:
        return WebSearchSessionHarness(
            self.rt,
            combined_sources=combined_sources or [],
            hydrated_sources=[],
            used_source_ids=[],
            cited_web_sources=[],
            source_stats_list=[],
            conversation_id="conv-ns",
            conversation_origin="news_settings",
        )

    def test_status_questions_route_to_summary(self) -> None:
        for name in ("Cycling", "EU Competition Law", "K-pop"):
            self.rt.news.manage_topic({"action": "add", "name": name, "watch": False, "recluster": False})
        for q in ("What topics am I tracking?", "show my topics", "which sources do I follow", "my current topics?"):
            with self.subTest(q=q):
                self.assertTrue(is_news_settings_status_question(q))
                h = self._harness()
                cards = maybe_fallback_news_settings_cards(self.rt, h, user_msg=q)
                self.assertEqual(cards[-1]["kind"], "news_settings_status_card")
        for q in ("What topics should I track?", "suggest topics", "which topics are trending"):
            self.assertFalse(is_news_settings_status_question(q), q)

    def test_state_block_lists_tracked_topics_in_both_addenda(self) -> None:
        names = ["Cycling", "EU Competition Law", "K-pop"]
        for name in names:
            self.rt.news.manage_topic({"action": "add", "name": name, "watch": False, "recluster": False})
        blk = build_news_settings_state_block(self.rt)
        self.assertIn("Tracked topics (3)", blk)
        for n in names:
            self.assertIn(n, blk)
        cloud = build_cloud_web_system_addendum(False, conversation_origin="news_settings", news_state_block=blk)
        local = build_local_tool_system_addendum([], allow_web_tools=False, conversation_origin="news_settings", news_state_block=blk)
        for add in (cloud, local):
            self.assertIn("CURRENT NEWS SETTINGS", add)
            self.assertIn("K-pop", add)
        # other origins never carry it
        self.assertNotIn("CURRENT NEWS SETTINGS", build_cloud_web_system_addendum(False, conversation_origin="chat"))

    def test_this_page_attaches_only_the_active_tab(self) -> None:
        srcs = [{"id": f"s{i}", "url": f"https://site{i}.example/", "domain": f"site{i}.example"} for i in range(5)]
        tabs = [{"url": s["url"], "is_active": i == 3} for i, s in enumerate(srcs)]
        self.assertEqual([s["id"] for s in select_active_tab_sources(srcs, tabs)], ["s3"])
        self.assertEqual(select_active_tab_sources(srcs, None)[0]["id"], "s0")
        self.assertFalse(settings_turn_wants_all_open_tabs("add the source from this page"))
        self.assertTrue(settings_turn_wants_all_open_tabs("which of my open tabs are news sources"))

    def test_settings_turn_without_tab_reference_reports_zero_sources(self) -> None:
        import urllib.error

        tabs = [{"id": f"s{i}", "url": f"https://site{i}.example/a", "title": f"Tab {i}", "domain": f"site{i}.example", "is_open_tab": True, "text": "Lorem ipsum " * 80} for i in range(5)]

        def _fail(req, timeout=30.0):
            raise urllib.error.HTTPError(getattr(req, "full_url", str(req)), 503, "x", {}, None)

        for prompt, expected in (("suggest topics", 0), ("add the source from this page", 1)):
            with mock.patch.object(self.rt, "_resolve_provider_api_key", return_value=("k", "vault")), mock.patch("urllib.request.urlopen", side_effect=_fail):
                evs = list(
                    self.rt.stream_chat(
                        [{"role": "user", "content": prompt}],
                        tabs,
                        model_id="gemini:gemini-4-hydrogen",
                        conversation_id="c1",
                        origin="news_settings",
                        open_tabs=[{"tab_id": f"t{i}", "url": t["url"], "title": t["title"], "is_active": i == 0} for i, t in enumerate(tabs)],
                    )
                )
            done = [e for e in evs if e.get("done")][-1]
            self.assertEqual(len(done["source_ids"]), expected, prompt)
            self.assertEqual(len(done["source_stats"]), expected, prompt)


if __name__ == "__main__":
    unittest.main()
