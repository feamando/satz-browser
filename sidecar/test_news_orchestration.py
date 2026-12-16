#!/usr/bin/env python3
"""v0.22 N1-N5: News Settings multi-intent orchestration, dynamic source discovery, and News search/indexing fixes."""
from __future__ import annotations

import os
import shutil
import socket
import sys
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

SIDECAR_DIR = Path(__file__).resolve().parent
SGS_ROOT = SIDECAR_DIR.parent.parent / "sgs"
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))
if str(SGS_ROOT) not in sys.path:
    sys.path.insert(0, str(SGS_ROOT))

os.environ.setdefault("SATZ_NEWS_RECLUSTER_INLINE", "1")
os.environ.setdefault("SATZ_DISABLE_AUTO_NEWS_SYNC", "1")

import satz_news  # noqa: E402
from satz_models import SatzSidecarRuntime, describe_cloud_error, news_settings_is_multi_intent, settings_turn_references_open_tab  # noqa: E402
from satz_tools.fallback import maybe_fallback_news_settings_cards, parse_multi_topic_request  # noqa: E402
from satz_tools.news_settings import _build_topic_suggestions, clean_topic_text, match_catalog_topic  # noqa: E402
from satz_tools.settings_staging import execute_confirm_gate  # noqa: E402
from satz_web_harness import WebSearchSessionHarness, build_cloud_web_system_addendum  # noqa: E402

SCREENSHOT_PROMPT = (
    "Please add gaming, especially RPG games and 4x strategy games into topics I follow. "
    "Tech updates, e.g. new scaleups and funding rounds. General topics around cyberpunk. "
    "Japan and japanese culture and hitstory. Hiustory in general. Movies (esp. sci-fi)."
)
EXPECTED_TOPICS = [
    "Gaming & RPGs",
    "Startups & Scaleups",
    "Cyberpunk & Sci-Fi Culture",
    "Japan Culture & History",
    "World History",
    "Cinema & Sci-Fi Film",
]
POLLUTION = ("climate", "european union", "kim jong", "duterte", "economy", "geopolitics")

RSS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Strategy Gamer Weekly</title><language>en-us</language>
<item><title>Stellaris expansion announced</title><link>https://strategygamer.example.org/stellaris</link>
<description>Paradox reveals a new 4X expansion.</description><pubDate>Mon, 30 Nov 2026 09:00:00 GMT</pubDate></item>
</channel></rss>"""
HTML_WITH_LINK = """<html><head><title>Strategy Gamer</title>
<link rel="alternate" type="application/rss+xml" title="RSS" href="/feeds/main.xml">
</head><body>Hello</body></html>"""


def _fake_fetch_factory(routes: dict[str, str], *, delay: float = 0.0):
    def _fake(self, url: str, *, timeout: float, max_bytes: int, accept: str = ""):
        if not satz_news._is_safe_http_url(url):
            raise ValueError(f"Blocked non-public URL: {url}")
        if delay:
            time.sleep(min(delay, timeout))
        body = routes.get(url)
        if body is None:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        return {"status": 200, "final_url": url, "content_type": "text/html", "text": body}

    return _fake


class TestNewsOrchestration(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="satz_test_news_orch_"))
        self.rt = SatzSidecarRuntime(sgs_root=SGS_ROOT, store_path=self.temp_dir / "planck_store.sqlite")
        self.rt.mail.pipeline.stop_worker()
        # Never touch the network from tests: web search returns nothing unless a test overrides it.
        self.web_patch = mock.patch.object(self.rt.web, "search", return_value=[])
        self.web_patch.start()

    def tearDown(self) -> None:
        self.web_patch.stop()
        try:
            self.rt.close()
        except Exception:
            pass
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _harness(self, origin: str = "news_settings") -> WebSearchSessionHarness:
        return WebSearchSessionHarness(
            self.rt,
            combined_sources=[],
            hydrated_sources=[],
            used_source_ids=[],
            cited_web_sources=[],
            source_stats_list=[],
            conversation_id="conv-news-settings",
            conversation_origin=origin,
        )

    def _topic_names(self) -> list[str]:
        return [t["name"] for t in self.rt.news.list_topics()["topics"] if not t.get("suppressed")]

    def _assert_screenshot_topics(self) -> None:
        names = self._topic_names()
        for exp in EXPECTED_TOPICS:
            self.assertIn(exp, names)
        self.assertEqual(len(names), 6, names)
        low = " ".join(names).lower()
        for bad in POLLUTION:
            self.assertNotIn(bad, low)
        kws_by_name = {t["name"]: [k.lower() for k in t.get("keywords") or []] for t in self.rt.news.list_topics()["topics"]}
        self.assertIn("4x strategy games", kws_by_name["Gaming & RPGs"])
        self.assertIn("funding rounds", kws_by_name["Startups & Scaleups"])
        self.assertIn("sci-fi", kws_by_name["Cinema & Sci-Fi Film"])

    # ── N1 ─────────────────────────────────────────────────────────────────
    def test_n1_typo_cleanup_catalog_matching_and_parser(self) -> None:
        self.assertEqual(clean_topic_text("Japan culture and hitstory. Hiustory"), "Japan culture and history. History")
        self.assertEqual(clean_topic_text("Baldur's Gate and Stellaris"), "Baldur's Gate and Stellaris")
        self.assertEqual(match_catalog_topic("General topics around cyberpunk")["name"], "Cyberpunk & Sci-Fi Culture")
        self.assertEqual(match_catalog_topic("History in general")["name"], "World History")
        specs = parse_multi_topic_request(SCREENSHOT_PROMPT)
        self.assertEqual([s["name"] for s in specs], EXPECTED_TOPICS)
        self.assertEqual(specs[0]["keywords"][:2], ["RPG games", "4x strategy games"])
        self.assertNotIn("esp", [k.lower() for s in specs for k in s["keywords"]])

    def test_n1_topic_suggestions_word_boundary_and_no_general_tag(self) -> None:
        for item in satz_news.__dict__.get("_TOPIC_CATALOG", []) or []:
            self.assertNotIn("general", item["tags"])
        from satz_tools.news_settings import _TOPIC_CATALOG

        self.assertFalse(any("general" in it["tags"] for it in _TOPIC_CATALOG))
        names = [s["name"] for s in _build_topic_suggestions(self.rt, "General topics around cyberpunk", limit=8)]
        self.assertIn("Cyberpunk & Sci-Fi Culture", names)
        self.assertNotIn("Climate & Energy Transition", names)
        self.assertNotIn("European Union & Policy", names)
        # v0.24: suggestions are subject phrases from the user's own signals, never raw cluster headlines; hint
        # matching is word-boundary ("in" never matches "Spain"/"Philippine").
        now = time.time()
        headlines = (
            "Floods sweep Spain as Philippine typhoon season peaks",
            "Stellaris 4X expansion launches with new strategy campaign and grand alliance mechanics today",
            "Stellaris 4X expansion launches with new strategy campaign",
        )
        for idx, hl in enumerate(headlines):
            self.rt.news.upsert_article(
                {"url": f"https://n1.example/{idx}", "domain": "bbc.com", "title": hl, "snippet": hl, "published_at": now - 60 * idx}
            )
        self.rt.news.recluster_and_rank()
        names_in = [s["name"] for s in _build_topic_suggestions(self.rt, "in", limit=8)]
        self.assertFalse(any("Spain" in n or "Philippine" in n for n in names_in), names_in)
        strat = _build_topic_suggestions(self.rt, "strategy", limit=10)
        self.assertTrue(strat)
        for sg in strat:
            self.assertNotIn(sg["name"], headlines)
            self.assertLessEqual(len(sg["name"].split()), 5, sg)
            self.assertTrue(sg["reason"])

    def test_n1_settings_turns_strip_tabs_and_errors_are_transparent(self) -> None:
        self.assertFalse(settings_turn_references_open_tab(SCREENSHOT_PROMPT))
        self.assertTrue(settings_turn_references_open_tab("add the source from this tab"))
        self.assertEqual(
            describe_cloud_error(urllib.error.HTTPError("https://x", 503, "Service Unavailable", {}, None)),
            "HTTP 503 overloaded",
        )
        self.assertEqual(describe_cloud_error(RuntimeError("HTTP Error 429: Too Many Requests")), "HTTP 429 rate limit")
        self.assertEqual(describe_cloud_error(socket.timeout("timed out")), "request timed out")
        self.assertEqual(describe_cloud_error(RuntimeError("Gemini API error (503 on gemini-x): overloaded")), "HTTP 503 overloaded")
        self.assertNotIn("sk-", describe_cloud_error(RuntimeError("bad key sk-proj-ABCDEF1234567890abcdef")))

    def test_n1_exact_prompt_cloud_unavailable_fallback_mode(self) -> None:
        wiki_tab = [{"id": "s-wiki", "url": "https://en.wikipedia.org/wiki/Tokugawa", "title": "Tokugawa shogunate", "domain": "en.wikipedia.org", "is_open_tab": True}]

        def _failing_503(req, timeout=30.0):
            raise urllib.error.HTTPError(getattr(req, "full_url", str(req)), 503, "Service Unavailable", {}, None)

        with mock.patch.object(self.rt, "_resolve_provider_api_key", return_value=("gem-key", "vault")), mock.patch(
            "urllib.request.urlopen", side_effect=_failing_503
        ), mock.patch.object(self.rt, "assemble_chat_context", wraps=self.rt.assemble_chat_context) as m_ctx:
            evs = list(
                self.rt.stream_chat(
                    [{"role": "user", "content": SCREENSHOT_PROMPT}],
                    wiki_tab,
                    model_id="gemini:gemini-4-hydrogen",
                    conversation_id="conv-news-settings",
                    origin="news_settings",
                    open_tabs=[{"tab_id": "t1", "url": wiki_tab[0]["url"], "title": "Tokugawa", "is_active": True}],
                )
            )
        for call in m_ctx.call_args_list:
            self.assertNotIn("wikipedia", str(call.args[1:] + tuple(call.kwargs.values())).lower())
        text = "".join(str(e.get("delta") or "") for e in evs)
        self.assertIn("HTTP 503 overloaded", text)
        self.assertNotIn("(RuntimeError)", text)
        self.assertNotIn("HTTPError)", text)
        done = [e for e in evs if e.get("done")][-1]
        self.assertNotIn("wikipedia", str(done).lower())
        kinds = [c["kind"] for c in done.get("ui_cards") or []]
        self.assertIn("news_settings_status_card", kinds)
        self.assertIn("news_source_suggestions_card", kinds)
        self._assert_screenshot_topics()
        src_card = next(c for c in done["ui_cards"] if c["kind"] == "news_source_suggestions_card")
        doms = {s["domain"] for s in src_card["data"]["sources"]}
        self.assertTrue(doms & {"pcgamer.com", "rockpapershotgun.com", "eurogamer.net"})
        self.assertTrue(doms & {"techcrunch.com", "sifted.eu"})
        self.assertTrue(doms & {"japantimes.co.jp", "nippon.com", "tofugu.com"})
        self.assertTrue(doms & {"smithsonianmag.com", "historyextra.com"})
        self.assertTrue(doms & {"indiewire.com", "slashfilm.com", "reactormag.com"})
        for s in src_card["data"]["sources"]:
            self.assertTrue(s["matched_topics"])

    def test_n1_exact_prompt_cloud_tool_call_path(self) -> None:
        h = self._harness()
        specs = parse_multi_topic_request(SCREENSHOT_PROMPT)
        res = h._dispatch_tool_call("news_settings_manage_topic", {"action": "add", "topics": specs})
        self.assertTrue(res["ok"])
        self.assertEqual(len(res["added"]), 6)
        self.assertEqual(h.ui_cards[-1]["kind"], "news_settings_status_card")
        self.assertEqual(len(h.ui_cards[-1]["data"]["added_topics"]), 6)
        self._assert_screenshot_topics()
        sres = h._dispatch_tool_call("news_settings_suggest_sources", {"topics": [s["name"] for s in specs]})
        self.assertTrue(sres["ok"])
        self.assertGreaterEqual(sres["dynamic_count"], 5)
        # Legacy single-topic + multi-name calls keep working (backwards compatible).
        legacy = h._dispatch_tool_call("news_settings_manage_topic", {"action": "add", "names": ["Science & Space", "Chess"]})
        self.assertEqual(len(legacy["added"]), 2)

    def test_n1_trust_follow_compare_multi_intent_fallback(self) -> None:
        h = self._harness()
        cards = maybe_fallback_news_settings_cards(
            self.rt, h, user_msg="Set trust on bbc.com to 9, follow the EU AI Act story, and compare perspectives on it."
        )
        kinds = [c["kind"] for c in cards]
        self.assertIn("news_source_trust_card", kinds)
        self.assertIn("news_perspectives_preview_card", kinds)
        trust = next(c for c in cards if c["kind"] == "news_source_trust_card")["data"]
        self.assertAlmostEqual(trust["effective"], round(0.7 * trust["system"] + 0.3 * 9.0, 2), places=1)
        stories = self.rt.news.list_followed_stories(include_updates=False)["stories"]
        self.assertTrue(any("EU AI Act" in s["title"] for s in stories))
        persp = next(c for c in cards if c["kind"] == "news_perspectives_preview_card")
        self.assertEqual(persp["data"]["open_lane"], "perspectives")
        self.assertIn("EU AI Act", persp["data"]["topic"])
        # Single-intent prompts keep their old behaviour.
        h2 = self._harness()
        self.assertEqual(
            maybe_fallback_news_settings_cards(self.rt, h2, user_msg="Suggest topics to follow")[0]["kind"],
            "news_topic_suggestions_card",
        )

    # ── N2 ─────────────────────────────────────────────────────────────────
    def test_n2_ssrf_guard_blocks_private_metadata_and_rebinding(self) -> None:
        safe = satz_news._is_safe_http_url
        for bad in (
            "http://169.254.169.254/latest/meta-data",
            "http://10.0.0.7/feed",
            "http://192.168.1.2/rss",
            "http://[::1]/x",
            "http://2130706433/",
            "https://metadata.google.internal/",
            "https://router.lan/feed",
            "https://user:pw@example.com/feed",
            "file:///etc/passwd",
        ):
            self.assertFalse(safe(bad), bad)
        self.assertTrue(safe("https://www.pcgamer.com/rss/"))
        with mock.patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("10.1.2.3", 0))]):
            self.assertFalse(satz_news._host_resolves_public("evil-rebind.example.com"))
        with mock.patch("socket.getaddrinfo", side_effect=socket.gaierror("nope")):
            self.assertFalse(satz_news._host_resolves_public("nx.example.com"))
        self.assertEqual(self.rt.news.discover_rss_feeds_for_url("http://10.0.0.7/"), [])
        with self.assertRaises(ValueError):
            self.rt.news._discovery_fetch("http://127.0.0.1:9/", timeout=1.0, max_bytes=100)

    def test_n2_rss_autodiscovery_link_alternate_paths_and_validation(self) -> None:
        routes = {
            "https://strategygamer.example.org": HTML_WITH_LINK,
            "https://strategygamer.example.org/feeds/main.xml": RSS_XML,
            "https://pathonly.example.org": "<html><head><title>No links</title></head></html>",
            "https://pathonly.example.org/rss": RSS_XML,
            "https://notafeed.example.org": "<html></html>",
            "https://notafeed.example.org/feed": "<html>this is not xml</html>",
        }
        with mock.patch.object(satz_news.SatzNewsEngine, "_discovery_fetch", _fake_fetch_factory(routes)):
            found = self.rt.news.discover_rss_feeds_for_url("https://strategygamer.example.org")
            self.assertEqual(found[0]["feed_url"], "https://strategygamer.example.org/feeds/main.xml")
            self.assertEqual(found[0]["language"], "en")
            self.assertEqual(found[0]["item_count"], 1)
            for key in ("domain", "title", "system", "effective", "band", "category"):
                self.assertIn(key, found[0])
            self.assertEqual(self.rt.news.discover_rss_feeds_for_url("pathonly.example.org")[0]["feed_url"], "https://pathonly.example.org/rss")
            self.assertEqual(self.rt.news.discover_rss_feeds_for_url("https://notafeed.example.org"), [])
            direct = self.rt.news.discover_rss_feeds_for_url("https://strategygamer.example.org/feeds/main.xml")
            self.assertEqual(len(direct), 1)
            # add_or_toggle_feed autodiscovers homepages and stores topic tags + origin
            res = self.rt.news.add_or_toggle_feed(
                {"feed_url": "https://strategygamer.example.org", "topic_tags": ["Strategy & 4X Games"]}
            )
            self.assertTrue(res["autodiscovered"])
            self.assertEqual(res["feed_url"], "https://strategygamer.example.org/feeds/main.xml")
            self.assertEqual(res["source_origin"], "dynamic")
            with self.rt.store_lock:
                row = self.rt.store.db.execute(
                    "SELECT topic_tags_json, source_origin FROM satz_news_feeds WHERE feed_id = ?", (res["feed_id"],)
                ).fetchone()
            self.assertIn("Strategy & 4X Games", row["topic_tags_json"])
            self.assertEqual(row["source_origin"], "dynamic")
            with self.assertRaises(ValueError):
                self.rt.news.add_or_toggle_feed({"feed_url": "https://notafeed.example.org"})
        # Explicit feed URLs keep the old offline behaviour (validated at sync time).
        self.assertTrue(self.rt.news.add_or_toggle_feed({"feed_url": "https://customnews.example/rss.xml"})["ok"])

    def test_n2_discover_sources_live_layer_filters_and_respects_budget(self) -> None:
        routes = {
            "https://strategygamer.example.org": HTML_WITH_LINK,
            "https://strategygamer.example.org/feeds/main.xml": RSS_XML,
        }
        search_results = [
            {"url": "https://www.reddit.com/r/4Xgaming", "domain": "reddit.com", "title": "r/4X"},
            {"url": "https://strategygamer.example.org/news", "domain": "strategygamer.example.org", "title": "Strategy Gamer"},
            {"url": "http://192.168.0.4/feed", "domain": "192.168.0.4", "title": "lan"},
        ]
        scrubbed: list[str] = []
        orig_scrub = self.rt.brain.scrub_pii_for_external_query

        def _spy_scrub(q: str) -> str:
            scrubbed.append(q)
            return orig_scrub(q)

        with mock.patch.object(satz_news.SatzNewsEngine, "_discovery_fetch", _fake_fetch_factory(routes)), mock.patch.object(
            self.rt.web, "search", return_value=search_results
        ) as m_search, mock.patch.object(self.rt.brain, "scrub_pii_for_external_query", side_effect=_spy_scrub):
            recs = self.rt.news.discover_sources_for_topics(["urban beekeeping"], limit=10)
        self.assertTrue(m_search.called)
        self.assertIn("news rss blog", m_search.call_args[0][0])
        self.assertTrue(scrubbed)
        doms = {r["domain"] for r in recs}
        self.assertIn("strategygamer.example.org", doms)
        self.assertNotIn("reddit.com", doms)
        self.assertFalse(any(d.startswith("192.168") for d in doms))
        dyn = next(r for r in recs if r["domain"] == "strategygamer.example.org")
        self.assertEqual(dyn["source_origin"], "dynamic")
        # Hard 5.5s batch budget even when every probe hangs.
        with mock.patch.object(satz_news.SatzNewsEngine, "_discovery_fetch", _fake_fetch_factory(routes, delay=30.0)), mock.patch.object(
            self.rt.web, "search", return_value=search_results
        ):
            t0 = time.monotonic()
            self.rt.news.discover_sources_for_topics(["obscure niche beat"], limit=5)
            self.assertLess(time.monotonic() - t0, satz_news.DISCOVERY_BATCH_BUDGET + 1.0)
        self.assertLessEqual(satz_news.DISCOVERY_PROBE_TIMEOUT, 4.0)
        self.assertLessEqual(satz_news.DISCOVERY_BATCH_BUDGET, 5.5)

    def test_n2_batch_feed_enable_tool(self) -> None:
        h = self._harness()
        res = h._dispatch_tool_call(
            "news_settings_manage_source_feed",
            {
                "action": "add",
                "feeds": [
                    {"domain": "pcgamer.com", "feed_url": "https://www.pcgamer.com/rss/", "title": "PC Gamer", "topic_tags": ["Gaming & RPGs"]},
                    {"domain": "sifted.eu", "feed_url": "https://sifted.eu/feed", "title": "Sifted", "topic_tags": ["Startups & Scaleups"]},
                ],
            },
        )
        self.assertTrue(res["ok"])
        self.assertEqual(len(res["enabled"]), 2)
        self.assertEqual(h.ui_cards[-1]["kind"], "news_settings_status_card")
        with self.rt.store_lock:
            rows = self.rt.store.db.execute("SELECT domain, source_origin FROM satz_news_feeds WHERE enabled = 1").fetchall()
        self.assertTrue({"pcgamer.com", "sifted.eu"} <= {r["domain"] for r in rows})

    # ── N3 ─────────────────────────────────────────────────────────────────
    def test_n3_followed_story_tool_follow_list_refresh_unpin_gate(self) -> None:
        h = self._harness()
        res = h._dispatch_tool_call("news_settings_manage_followed_story", {"action": "follow", "title": "EU AI Act"})
        self.assertTrue(res["ok"])
        sid = res["story_id"]
        self.assertTrue(sid)
        lst = h._dispatch_tool_call("news_settings_manage_followed_story", {"action": "list"})
        self.assertEqual(lst["total"], 1)
        self.assertEqual(h.ui_cards[-1]["data"]["followed_stories"][0]["story_id"], sid)
        ref = h._dispatch_tool_call("news_settings_manage_followed_story", {"action": "refresh", "story_id": sid})
        self.assertTrue(ref["ok"])
        unp = h._dispatch_tool_call("news_settings_manage_followed_story", {"action": "unpin", "title": "EU AI Act"})
        self.assertTrue(unp["confirm_required"])
        self.assertEqual(h.ui_cards[-1]["kind"], "confirm_gate_card")
        self.assertEqual(len(self.rt.news.list_followed_stories()["stories"]), 1)  # nothing removed before Confirm
        g = execute_confirm_gate(self.rt, confirm_token=h.ui_cards[-1]["confirm_token"])
        self.assertTrue(g["ok"])
        self.assertEqual(self.rt.news.list_followed_stories()["stories"], [])

    def test_n3_compare_perspectives_tool_and_isolation(self) -> None:
        now = time.time()
        for dom, title in (
            ("bbc.com", "EU AI Act enters into force across member states"),
            ("lemonde.fr", "EU AI Act: Brussels begins enforcement of AI rules"),
            ("dw.com", "EU AI Act takes effect, startups worry about compliance"),
        ):
            self.rt.news.upsert_article({"url": f"https://{dom}/ai-act", "domain": dom, "title": title, "snippet": title, "published_at": now - 60})
        self.rt.news.recluster_and_rank()
        h = self._harness()
        res = h._dispatch_tool_call("news_settings_compare_perspectives", {"topic": "EU AI Act"})
        self.assertTrue(res["ok"])
        self.assertGreaterEqual(res["independent_families"], 2)
        card = h.ui_cards[-1]
        self.assertEqual(card["kind"], "news_perspectives_preview_card")
        self.assertEqual(card["data"]["open_lane"], "perspectives")
        # Isolation: news_settings tools are refused outside origin == "news_settings".
        chat_h = self._harness(origin="chat")
        blocked = chat_h._dispatch_tool_call("news_settings_compare_perspectives", {"topic": "EU AI Act"})
        self.assertFalse(blocked.get("ok", False))
        self.assertFalse(any(t["name"].startswith("news_settings_") for t in chat_h._active_tools_spec("hello")))

    def test_n3_harness_addendum_and_multi_intent_effort(self) -> None:
        add = build_cloud_web_system_addendum([], conversation_origin="news_settings") if "conversation_origin" in build_cloud_web_system_addendum.__code__.co_varnames else ""
        if add:
            for tool in ("news_settings_manage_topic", "news_settings_suggest_sources", "news_settings_set_source_trust", "news_settings_manage_followed_story", "news_settings_compare_perspectives"):
                self.assertIn(tool, add)
            self.assertIn("MULTI-INTENT", add)
        self.assertTrue(news_settings_is_multi_intent(SCREENSHOT_PROMPT))
        self.assertFalse(news_settings_is_multi_intent("Suggest German news sources"))
        lvl, _reason = SatzSidecarRuntime.resolve_effort_level(query_type="news_settings", prompt=SCREENSHOT_PROMPT, origin="news_settings")
        self.assertEqual(lvl, "low")
        lvl2, _ = SatzSidecarRuntime.resolve_effort_level(query_type="news_settings", prompt="show my sources", origin="news_settings")
        self.assertEqual(lvl2, "minimal")
        lvl3, _ = SatzSidecarRuntime.resolve_effort_level(query_type="settings", prompt=SCREENSHOT_PROMPT, origin="settings")
        self.assertEqual(lvl3, "low")
        lvl4, _ = SatzSidecarRuntime.resolve_effort_level(query_type="settings", prompt="turn off auto updates", origin="settings")
        self.assertEqual(lvl4, "minimal")

    # ── N4 ─────────────────────────────────────────────────────────────────
    def test_n4_refresh_indexes_before_cluster_and_followed_sync(self) -> None:
        calls: list[str] = []
        news = self.rt.news
        with mock.patch.object(news, "backfill_news_search_indexes", side_effect=lambda *a, **k: calls.append("index") or {}), mock.patch.object(
            news, "recluster_and_rank", side_effect=lambda *a, **k: calls.append("cluster") or 0
        ), mock.patch.object(news, "sync_followed_stories", side_effect=lambda *a, **k: calls.append("followed") or {}):
            news.refresh_news_feeds(
                force=True,
                include_topic_search=False,
                process_to_brain=False,
                translate_recent=False,
                fetcher=lambda url, etag=None, last_modified=None: {"status": 200, "not_modified": False, "text": RSS_XML},
            )
        self.assertIn("index", calls)
        self.assertIn("cluster", calls)
        self.assertLess(calls.index("index"), calls.index("cluster"))
        if "followed" in calls:
            self.assertLess(calls.index("index"), calls.index("followed"))

    def test_n4_recluster_word_boundary_and_semantic_topic_matching(self) -> None:
        self.rt.news.manage_topic({"action": "add", "name": "AI Policy", "keywords": ["ai"], "watch": False})
        self.rt.news.manage_topic({"action": "add", "name": "Gaming & RPGs", "keywords": ["rpg", "baldur's gate"], "watch": False})
        now = time.time()
        self.rt.news.upsert_article({"url": "https://a.example/said", "domain": "bbc.com", "title": "Minister said talks continue in Spain", "snippet": "Officials said more meetings are planned.", "published_at": now - 30})
        self.rt.news.upsert_article({"url": "https://b.example/bg3", "domain": "theguardian.com", "title": "Baldur's Gate 3 gets final patch", "snippet": "Larian ships the last update.", "published_at": now - 40})
        self.rt.news.recluster_and_rank()
        with self.rt.store_lock:
            rows = self.rt.store.db.execute("SELECT headline, topic_tags_json FROM satz_news_clusters").fetchall()
        tags = {r["headline"]: r["topic_tags_json"] for r in rows}
        said = next(v for k, v in tags.items() if "said" in k.lower())
        bg3 = next(v for k, v in tags.items() if "baldur" in k.lower())
        self.assertNotIn("AI Policy", said)
        self.assertIn("Gaming & RPGs", bg3)
        # Semantic path (UNIT TEST OF THE PLUMBING: stub vectors stand in for Planck13; the real-encoder path is
        # exercised by the live owner-data evaluation in NOTES_v0.24). One article is a statistical outlier for the
        # topic (cos 0.95 vs ~0.10 for ten unrelated ones) and gets tagged; the unrelated ones do not.
        eng = self.rt.news
        for i in range(10):
            eng.upsert_article({"url": f"https://filler.example/{i}", "domain": "bbc.com", "title": f"Harbour authority report {i} zebra{i} quartz{i}", "snippet": "Routine notice.", "published_at": now - 100 - i})
        eng.upsert_article({"url": "https://c.example/stellaris", "domain": "pcgamer.com", "title": "Stellaris expansion lands", "snippet": "Paradox ships Machine Age.", "published_at": now - 20})
        with self.rt.store_lock:
            stellaris_id = self.rt.store.db.execute("SELECT article_id FROM satz_news_articles WHERE url = ?", ("https://c.example/stellaris",)).fetchone()["article_id"]
        with mock.patch.object(eng, "_semantic_encoder", return_value=(object(), "PlanckEncoder:4")), mock.patch.object(
            eng, "_topic_signal_vectors", return_value={"Gaming & RPGs": [1.0, 0.0, 0.0, 0.0], "AI Policy": [0.0, 0.0, 1.0, 0.0]}
        ), mock.patch.object(
            eng,
            "_article_vectors",
            side_effect=lambda ids: {i: ([0.95, 0.31, 0.0, 0.0] if i == stellaris_id else [0.1, 0.99, 0.05, 0.0]) for i in ids},
        ):
            eng.recluster_and_rank()
        with self.rt.store_lock:
            st = self.rt.store.db.execute("SELECT topic_tags_json FROM satz_news_clusters WHERE headline LIKE '%Stellaris%'").fetchone()
            filler = self.rt.store.db.execute("SELECT topic_tags_json FROM satz_news_clusters WHERE headline LIKE 'Harbour authority%'").fetchall()
        self.assertIn("Gaming & RPGs", st["topic_tags_json"])
        self.assertTrue(filler)
        self.assertTrue(all("Gaming & RPGs" not in r["topic_tags_json"] for r in filler))
        self.assertEqual(satz_news.SatzNewsEngine.TOPIC_SEMANTIC_MIN_COSINE, 0.50)

    def test_n4_followed_stories_use_hybrid_search(self) -> None:
        now = time.time()
        self.rt.news.upsert_article({"url": "https://dw.com/ai-act-1", "domain": "dw.com", "title": "EU AI Act enforcement begins", "snippet": "Brussels starts enforcing.", "published_at": now - 50})
        pin = self.rt.news.pin_followed_story(title="EU AI Act", keywords=["ai act"])
        sid = pin["story"]["story_id"]
        self.rt.news.upsert_article({"url": "https://lemonde.fr/ai-act-2", "domain": "lemonde.fr", "title": "Regulators publish AI Act guidance", "snippet": "New guidance.", "published_at": now - 10})
        with self.rt.store_lock:
            aid = self.rt.store.db.execute("SELECT article_id FROM satz_news_articles WHERE url = ?", ("https://lemonde.fr/ai-act-2",)).fetchone()["article_id"]
        with mock.patch.object(self.rt.news, "hybrid_search_articles", return_value={"articles": [{"article_id": aid, "relevance_score": 0.12}]}) as m_low:
            self.rt.news.sync_followed_stories(force_story_id=sid, synthesize_new=False)
        self.assertTrue(m_low.called)
        with self.rt.store_lock:
            low_rel = self.rt.store.db.execute("SELECT COUNT(*) FROM satz_news_followed_story_updates WHERE story_id = ? AND article_id = ?", (sid, aid)).fetchone()[0]
        self.assertEqual(low_rel, 0, "relevance < 0.30 must not be added")
        with mock.patch.object(self.rt.news, "hybrid_search_articles", return_value={"articles": [{"article_id": aid, "relevance_score": 0.55}]}):
            self.rt.news.sync_followed_stories(force_story_id=sid, synthesize_new=False)
        with self.rt.store_lock:
            ok_rel = self.rt.store.db.execute("SELECT COUNT(*) FROM satz_news_followed_story_updates WHERE story_id = ? AND article_id = ?", (sid, aid)).fetchone()[0]
        self.assertEqual(ok_rel, 1)
        real = self.rt.news.hybrid_search_articles
        with mock.patch.object(self.rt.news, "hybrid_search_articles", wraps=real) as m_h:
            self.rt.news.sync_followed_stories(force_story_id=sid, synthesize_new=False)
        self.assertTrue(m_h.called)

    def test_n4_topic_query_rotation_is_fair_and_prioritizes_starved(self) -> None:
        names = [f"Beat Number {i} Coverage" for i in range(9)]
        for n in names:
            self.rt.news.manage_topic({"action": "add", "name": n, "watch": False, "recluster": False})
        now = time.time()
        with self.rt.store_lock:
            for i, n in enumerate(names[:6]):
                self.rt.store.db.execute(
                    """INSERT INTO satz_news_clusters (cluster_id, headline, summary_md, confidence10, band, independent_families,
                       topic_tags_json, story_rank, first_seen_at, updated_at, is_hidden) VALUES (?, ?, '', 6.0, 'good', 1, ?, 1.0, ?, ?, 0)""",
                    (f"rot-{i}", f"headline {i}", f'["{n}"]', now, now),
                )
            self.rt.store.db.commit()
        # v0.24: only clusters that still hold articles count as coverage (superseded rows are ignored), so each
        # covered beat gets a real article.
        for i in range(6):
            self.rt.news.upsert_article({"url": f"https://rot.example/{i}", "domain": "bbc.com", "title": f"headline {i}", "snippet": "", "published_at": now - i})
        with self.rt.store_lock:
            for i in range(6):
                self.rt.store.db.execute("UPDATE satz_news_articles SET cluster_id = ? WHERE url = ?", (f"rot-{i}", f"https://rot.example/{i}"))
            self.rt.store.db.commit()
        q1 = self.rt.news._build_scrubbed_topic_queries()
        self.assertEqual(len(q1), 6)
        for starved in names[6:]:
            self.assertTrue(any(starved in q for q in q1[:3]), (starved, q1))
        seen: set[str] = set()
        for _ in range(4):
            for q in self.rt.news._build_scrubbed_topic_queries():
                seen.add(q)
        for n in names:
            self.assertTrue(any(n in q for q in seen), n)

    def test_n4_settings_changes_recluster_immediately(self) -> None:
        with mock.patch.object(self.rt.news, "recluster_and_rank", return_value=0) as m_rc:
            self.rt.set_domain_trust("bbc.com", 8.0)
            self.assertTrue(m_rc.called)
            m_rc.reset_mock()
            h = self._harness()
            h._dispatch_tool_call("news_settings_manage_topic", {"action": "add", "topics": [{"name": "Chess", "keywords": ["chess"]}]})
            self.assertTrue(m_rc.called)
            m_rc.reset_mock()
            tid = next(t["topic_id"] for t in self.rt.news.list_topics()["topics"] if t["name"] == "Chess")
            self.rt.news.manage_topic({"action": "delete", "topic_id": tid})
            self.assertTrue(m_rc.called)

    def test_topic_search_does_not_halt_on_single_domain_and_balances_top_stories(self) -> None:
        # Track non-political beats alongside high-trust EU politics outlets
        self.rt.news.manage_topic({"action": "add", "name": "Gaming", "keywords": ["gaming", "video games", "nintendo"], "watch": False, "recluster": False})
        self.rt.news.manage_topic({"action": "add", "name": "Sci-Fi", "keywords": ["sci-fi", "science fiction", "dystopian"], "watch": False, "recluster": False})
        now = time.time()

        # Seed 8 EU politics stories on euronews.com + dw.com with fresher timestamps,
        # plus an unrelated same-domain euronews article ("Unfinished Beginnings").
        for i in range(4):
            self.rt.news.upsert_article(
                {
                    "url": f"https://euronews.com/my-europe/2026/12/eu-policy-{i}",
                    "domain": "euronews.com",
                    "title": f"Brussels EU Commission parliamentary treaty summit debate {i}",
                    "snippet": "European Parliament lawmakers reviewed new Brussels summit legislation.",
                    "published_at": now - i * 60,
                }
            )
            self.rt.news.upsert_article(
                {
                    "url": f"https://www.dw.com/en/eu-minister-policy-{i}/a-10{i}",
                    "domain": "dw.com",
                    "title": f"EU foreign minister sanctions and parliamentary coalition talks {i}",
                    "snippet": "German chancellor and EU ministers discussed policy tariffs in Brussels.",
                    "published_at": now - (i + 1) * 60,
                }
            )

        self.rt.news.upsert_article(
            {
                "url": "https://euronews.com/culture/hunger-games-tourism",
                "domain": "euronews.com",
                "title": "The Hunger Games effect: European filming locations set for a tourism boom",
                "snippet": "Dystopian sci-fi filming locations attract tourism growth.",
                "body_text": "Fans of dystopian sci-fi blockbuster franchise visit filming locations.",
                "published_at": now - 900,
            }
        )
        self.rt.news.upsert_article(
            {
                "url": "https://euronews.com/culture/unfinished-beginnings-conflict",
                "domain": "euronews.com",
                "title": "Unfinished Beginnings: 20,000 empty baby bottles honour children affected by conflict",
                "snippet": "Exhibition explores how conflict affects children.",
                "body_text": "Art installation highlights humanitarian conflict impact.",
                "published_at": now - 1000,
            }
        )
        self.rt.news.recluster_and_rank()

        # 1. Non-briefing topic query "what about news on gaming and sci-fi" with ONLY euronews.com local hits:
        #    only 1 family matches locally ("euronews.com" for Hunger Games; Unfinished Beginnings is off-topic)
        #    -> MUST NOT suppress live web search, and off-topic baby bottles stays excluded!
        web_calls: list[str] = []

        def fake_gaming_scifi_web(q: str):
            web_calls.append(q)
            return [
                {
                    "url": "https://www.pcgamer.com/best-sci-fi-rpg-gaming-2026/",
                    "domain": "pcgamer.com",
                    "title": "Top sci-fi and RPG gaming launches closing out 2026",
                    "snippet": "Major PC gaming and sci-fi strategy expansions arrive this month.",
                }
            ]

        with mock.patch.object(self.rt.web, "search", side_effect=fake_gaming_scifi_web), mock.patch.object(
            self.rt.web, "fetch", return_value={"html": ""}
        ):
            evs = list(self.rt.news._iter_news_evidence("what about news on gaming and sci-fi"))
        self.assertTrue(web_calls, "Expected live web search when local hits come from <=1 family")
        ctx_gs = [e["__ctx"] for e in evs if "__ctx" in e][-1]
        urls_gs = [s["url"] for s in ctx_gs["sources_for_card"]]
        self.assertIn("https://www.pcgamer.com/best-sci-fi-rpg-gaming-2026/", urls_gs)
        self.assertNotIn("https://euronews.com/culture/unfinished-beginnings-conflict", urls_gs)

        # Now seed tracked Gaming & Sci-Fi articles on independent domains slightly older than EU politics
        self.rt.news.upsert_article(
            {
                "url": "https://www.ign.com/articles/rpg-indie-gaming-awards-2026",
                "domain": "ign.com",
                "title": "Indie RPG video games sweep winter gaming showcase awards",
                "snippet": "Strategy and RPG gaming studios announced major 2027 releases.",
                "body_text": "PC gaming and Nintendo Switch players saw 12 new RPG previews.",
                "published_at": now - 1800,
            }
        )
        self.rt.news.upsert_article(
            {
                "url": "https://www.theverge.com/2026/12/sci-fi-anthology-series",
                "domain": "theverge.com",
                "title": "New cyberpunk sci-fi anthology series debuts at top of streaming charts",
                "snippet": "Science fiction directors blend practical effects in new series.",
                "body_text": "Critics praised the sci-fi worldbuilding.",
                "published_at": now - 2000,
            }
        )
        self.rt.news.recluster_and_rank()

        # 2. Briefing "what are today's top stories?" & get_stories(lane="top")
        #    MUST represent active Gaming & Sci-Fi topics across diverse families instead of 6 EU politics stories.
        stories_top = self.rt.news.get_stories(lane="top", limit=6)["stories"]
        top_headlines = " ".join(s["headline"].lower() for s in stories_top)
        self.assertTrue("gaming" in top_headlines or "rpg" in top_headlines, top_headlines)
        self.assertTrue("sci-fi" in top_headlines or "cyberpunk" in top_headlines, top_headlines)

        with mock.patch.object(self.rt.web, "search", return_value=[]):
            evs_top = list(self.rt.news._iter_news_evidence("what are today's top stories?"))
        ctx_top = [e["__ctx"] for e in evs_top if "__ctx" in e][-1]
        top_domains = [s["domain"] for s in ctx_top["sources_for_card"]]
        top_titles = " ".join((s.get("title") or "").lower() for s in ctx_top["sources_for_card"])
        self.assertGreaterEqual(len(set(top_domains)), 4, top_domains)
        self.assertTrue("gaming" in top_titles or "rpg" in top_titles, top_titles)
        self.assertTrue("sci-fi" in top_titles or "cyberpunk" in top_titles or "hunger games" in top_titles, top_titles)

    def test_v026_m5_m7_chat_story_cards_clusterless_and_cap_across_3_feed_sets(self) -> None:
        now = time.time()

        # Feed set 1: Deep-sea autonomous robotics (1 multi-source cluster + 1 unclustered cited article)
        self.rt.news.upsert_article(
            {
                "url": "https://dw.com/en/abyssal-auv-mapper/a-8001",
                "domain": "dw.com",
                "title": "Deep sea autonomous AUV maps hydrothermal vent trench",
                "snippet": "Acoustic sonar array maps 4200m seafloor ridge.",
                "body_text": "Oceanographic engineers deployed a long-range autonomous underwater vehicle.",
                "lead_image": "https://cdn.dw.com/og/auv-1.jpg",
                "published_at": now - 1200,
            }
        )
        self.rt.news.upsert_article(
            {
                "url": "https://nature.com/articles/deep-sea-auv-sonar-2026",
                "domain": "nature.com",
                "title": "Autonomous underwater vehicle completes hydrothermal trench survey",
                "snippet": "Multibeam sonar confirms new mineral chimneys.",
                "body_text": "Marine robotics researchers verified hydrothermal vent mapping metrics.",
                "lead_image": "https://cdn.nature.com/og/auv-2.jpg",
                "published_at": now - 1300,
            }
        )
        self.rt.news.recluster_and_rank()

        # Insert an unclustered article AFTER clustering so cluster_id is NULL/empty
        solo_aid = self.rt.news.upsert_article(
            {
                "url": "https://mit.edu/research/glider-salinity-sensor",
                "domain": "mit.edu",
                "title": "Low power ocean glider tests optical salinity sensor in North Atlantic",
                "snippet": "Six-month mission logs battery endurance gains.",
                "body_text": "A standalone clusterless article on buoyancy-driven ocean gliders.",
                "lead_image": "https://mit.edu/og/glider.jpg",
                "published_at": now - 400,
            }
        )
        with self.rt.store_lock:
            self.rt.store.db.execute(
                "UPDATE satz_news_articles SET cluster_id = '' WHERE article_id = ?",
                (solo_aid,),
            )
            self.rt.store.db.commit()

        res_set1 = self.rt.news.resolve_chat_news_stories(
            query="deep sea robotics glider",
            sources=[
                {"id": f"news:{solo_aid}", "article_id": solo_aid, "url": "https://mit.edu/research/glider-salinity-sensor"},
                {"url": "https://dw.com/en/abyssal-auv-mapper/a-8001"},
            ],
            cited_urls=[],
            limit=6,
        )
        cards_set1 = res_set1.get("stories") or []
        total_set1 = int(res_set1.get("total_available") or 0)
        self.assertGreaterEqual(total_set1, 2)
        self.assertEqual(len(cards_set1), 2)
        for card in cards_set1:
            self.assertFalse(card.get("lead_image"), "Chat news cards must never carry OG lead_image")
            for ar in card.get("articles") or []:
                self.assertFalse(ar.get("lead_image"))
        solo_cards = [c for c in cards_set1 if any(a.get("article_id") == solo_aid for a in c.get("articles") or [])]
        self.assertEqual(len(solo_cards), 1, f"Cluster-less article must become a single-source card: {cards_set1}")
        self.assertEqual(solo_cards[0]["independent_families"], 1)

        # Feed set 2: European high-speed rail viaduct engineering via stream_news_question
        with self.rt.store_lock:
            self.rt.store.db.executescript("DELETE FROM satz_news_clusters; DELETE FROM satz_news_articles; DELETE FROM satz_news_fts; DELETE FROM satz_news_embeddings;")
            self.rt.store.db.commit()
        rail_aid = self.rt.news.upsert_article(
            {
                "url": "https://railjournal.example.com/brenner-box-girder-viaduct",
                "domain": "railjournal.example.com",
                "title": "Brenner high-speed rail concrete box girder viaduct span completed",
                "snippet": "Dual-track ballastless slab deck tested under dynamic bogie load.",
                "body_text": "Rail civil engineers finished the 140-meter viaduct span for high-speed trains.",
                "lead_image": "https://railjournal.example.com/og-viaduct.png",
                "published_at": now - 600,
            }
        )
        evs_stream = list(
            self.rt.news.stream_news_question(
                "Brenner high-speed rail viaduct span",
            )
        )
        done_news = [e for e in evs_stream if e.get("done")][-1]
        self.assertEqual(done_news.get("findings") or [], [], "News chat must never return OG image findings")
        rs_news = done_news.get("result_shape") or {}
        self.assertEqual(rs_news.get("kind"), "news_stories")
        self.assertTrue(rs_news.get("stories"))
        for st in rs_news["stories"]:
            self.assertFalse(st.get("lead_image"))
            self.assertFalse(st.get("image_url"))
        self.assertTrue(
            any(rail_aid in str(a.get("article_id") or "") for st in rs_news["stories"] for a in (st.get("articles") or [])),
            f"Expected {rail_aid} card in {rs_news}",
        )

        # Feed set 3: Semiconductor EUV lithography & wafer packaging (8 distinct clusters -> capped at 6 in result_shape)
        with self.rt.store_lock:
            self.rt.store.db.executescript("DELETE FROM satz_news_clusters; DELETE FROM satz_news_articles; DELETE FROM satz_news_fts; DELETE FROM satz_news_embeddings;")
            self.rt.store.db.commit()
        euv_items = [
            ("semieng.example.com", "ASML high-NA EUV lithography lens optics calibration report", "Sub-nanometer interferometer test."),
            ("wafertech.example.org", "TSMC hybrid copper wafer bonding packaging capacity doubles", "HBM4 stacked die interconnects."),
            ("photonics.example.net", "Nikon pellicle membrane durability milestone in EUV scanners", "Silicon nitride film resists plasma."),
            ("fabtimes.example.com", "Intel glass core substrate wafer packaging enters pilot line", "Co-packaged optical interconnects."),
            ("chipsource.example.org", "Samsung dry metal-oxide photoresist cuts EUV dose variability", "Deterministic stochastics control."),
            ("euvdigest.example.net", "Imec demonstrates tin droplet plasma source power scaling for EUV", "Collector mirror coating extended."),
            ("packwire.example.com", "Applied Materials selective cobalt etch chamber supports 2nm GAA", "Bottom-up metallization void reduction."),
            ("metrology.example.org", "Rapidus cleanroom installs automated wafer overlay electron beam tool", "Die-to-database defect inspection."),
        ]
        for idx, (dom, headline_s, snip_s) in enumerate(euv_items):
            self.rt.news.upsert_article(
                {
                    "url": f"https://{dom}/euv-story-{idx}",
                    "domain": dom,
                    "title": f"{headline_s}",
                    "snippet": f"{snip_s} EUV lithography wafer packaging analysis.",
                    "body_text": f"{headline_s}. {snip_s} Detailed EUV lithography and wafer packaging engineering metrics.",
                    "lead_image": f"https://{dom}/og/{idx}.jpg",
                    "published_at": now - idx * 300,
                }
            )
        self.rt.news.recluster_and_rank()
        chat_evs = list(
            self.rt.stream_chat(
                messages=[{"role": "user", "content": "High-NA EUV lithography wafer packaging updates"}],
                sources=[],
                web_enabled=False,
                mail_enabled=False,
                model_id="planck (reader)",
                conversation_id="conv-news-euv-cap",
                origin="news",
            )
        )
        done_chat = [e for e in chat_evs if e.get("done")][-1]
        rs_cap = done_chat.get("result_shape") or {}
        self.assertEqual(rs_cap.get("kind"), "news_stories")
        self.assertLessEqual(len(rs_cap.get("stories") or []), 6)
        self.assertGreaterEqual(int(rs_cap.get("total_available") or 0), 7)
        self.assertEqual(done_chat.get("findings") or [], [])
        for st in rs_cap.get("stories") or []:
            self.assertFalse(st.get("lead_image"))
            self.assertFalse(st.get("image_url"))

    def test_topic_scoped_queries_and_beat_feed_matching(self) -> None:
        now = time.time()
        with self.rt.store_lock:
            self.rt.store.db.executescript(
                "DELETE FROM satz_news_clusters; DELETE FROM satz_news_articles; DELETE FROM satz_news_fts; DELETE FROM satz_news_embeddings;"
            )
            self.rt.store.db.commit()

        # 1) Briefing detection & search query planning: topic-qualified queries must NOT become generic briefings.
        self.assertFalse(satz_news._is_briefing_news_query("top stories about sci-fi"))
        self.assertFalse(satz_news._is_briefing_news_query("latest cyberpunk news"))
        self.assertTrue(satz_news._is_briefing_news_query("what are today's top stories?"))
        self.assertTrue(satz_news._is_briefing_news_query("What are today's top corroborated European news stories?"))
        planned = satz_news._plan_news_search_query("top stories about sci-fi")
        self.assertIn("sci-fi", planned.lower())
        self.assertNotIn("top stories", planned.lower())

        # Seed unrelated European starter-feed articles (DW / Tagesschau).
        for idx, (dom, title_s, snip_s) in enumerate(
            [
                ("dw.com", "Brussels debates European steel tariff adjustments", "Trade ministers met in Brussels on Monday."),
                ("tagesschau.de", "Bundestag votes on regional rail modernization bill", "Lawmakers approved funding for regional rail lines."),
            ]
        ):
            self.rt.news.upsert_article(
                {
                    "url": f"https://{dom}/world-{idx}",
                    "domain": dom,
                    "title": title_s,
                    "snippet": snip_s,
                    "body_text": f"{title_s}. {snip_s}",
                    "published_at": now - idx * 60,
                }
            )
        self.rt.news.recluster_and_rank()

        # With zero matching local/web sci-fi items, unrelated DW/Tagesschau stories must NEVER leak into "top stories about sci-fi".
        empty_evs = list(
            self.rt.stream_chat(
                messages=[{"role": "user", "content": "top stories about sci-fi"}],
                sources=[],
                web_enabled=True,
                mail_enabled=False,
                model_id="planck (reader)",
                conversation_id="conv-scifi-empty",
                origin="news",
            )
        )
        done_empty = [e for e in empty_evs if e.get("done")][-1]
        rs_empty = done_empty.get("result_shape") or {}
        empty_txt = str(done_empty.get("answer") or done_empty.get("text") or "") or "".join(
            str(e.get("delta") or "") for e in empty_evs
        )
        self.assertEqual(rs_empty.get("kind"), "news_stories")
        self.assertEqual(rs_empty.get("stories") or [], [])
        self.assertNotIn("Brussels", empty_txt)
        self.assertNotIn("Bundestag", empty_txt)

        empty_ask_evs = list(self.rt.news.stream_news_question("top stories about sci-fi"))
        done_ask_empty = [e for e in empty_ask_evs if e.get("done")][-1]
        empty_ask_txt = str(done_ask_empty.get("answer") or done_ask_empty.get("text") or "") or "".join(
            str(e.get("delta") or "") for e in empty_ask_evs
        )
        self.assertEqual((done_ask_empty.get("result_shape") or {}).get("stories") or [], [])
        self.assertNotIn("Brussels", empty_ask_txt)
        self.assertNotIn("Bundestag", empty_ask_txt)

        # 2) When web search runs for "top stories about sci-fi", cleaned query finds sci-fi web results and fallback never truncates mid-word.
        captured_queries: list[str] = []
        long_scifi_snip = (
            "Science fiction studios unveiled three major speculative cinema adaptations across international "
            "festivals, spotlighting independent worldbuilding, practical spacecraft miniatures, and orbital station cinematography."
        )

        def _fake_scifi_web(query: str, max_results: int = 10, **_kw):
            captured_queries.append(query)
            return [
                {
                    "url": "https://reactormag.com/new-wave-scifi-adaptations-2026",
                    "domain": "reactormag.com",
                    "title": "New Wave Sci-Fi Adaptations Lead Autumn Festival Slate",
                    "snippet": long_scifi_snip,
                }
            ]

        with mock.patch.object(self.rt.web, "search", side_effect=_fake_scifi_web):
            scifi_evs = list(self.rt.news.stream_news_question("top stories about sci-fi"))
            scifi_chat_evs = list(
                self.rt.stream_chat(
                    messages=[{"role": "user", "content": "top stories about sci-fi"}],
                    sources=[],
                    web_enabled=True,
                    mail_enabled=False,
                    model_id="planck (reader)",
                    conversation_id="conv-scifi-web",
                    origin="news",
                )
            )
        self.assertTrue(captured_queries, "Expected live web search to fire for topic-qualified query")
        self.assertTrue(any("sci-fi" in q.lower() and "top stories about" not in q.lower() for q in captured_queries), captured_queries)
        done_scifi = [e for e in scifi_evs if e.get("done")][-1]
        done_scifi_chat = [e for e in scifi_chat_evs if e.get("done")][-1]
        for done_item in (done_scifi, done_scifi_chat):
            rs_scifi = done_item.get("result_shape") or {}
            stories = rs_scifi.get("stories") or []
            self.assertTrue(stories, f"Expected sci-fi stories, got {rs_scifi}")
            domains_out = {
                str(a.get("domain") or "")
                for st in stories
                for a in [*(st.get("articles") or []), *(st.get("families") or [])]
            }
            self.assertIn("reactormag.com", domains_out)
            self.assertNotIn("dw.com", domains_out)
            self.assertNotIn("tagesschau.de", domains_out)
        # Ensure clean word-boundary ellipsis (no cut mid-word right before '...' or end of line)
        answer_txt = str(done_scifi.get("answer") or done_scifi.get("text") or "") or "".join(
            str(e.get("delta") or "") for e in scifi_evs
        )
        self.assertIn("reactormag", answer_txt.lower())
        for line in answer_txt.splitlines():
            if line.rstrip().endswith("..."):
                stem = line.rstrip()[:-3]
                words = stem.split()
                self.assertTrue(
                    stem.endswith((".", "!", "?", " ")) or (bool(words) and words[-1] in long_scifi_snip.split()),
                    line,
                )

        # 3) Topic management auto-enables specialist beat RSS feeds and respects explicit user feed disables.
        res_add = self.rt.news.manage_topic(
            {"action": "add", "name": "movies", "keywords": ["sci-fi"], "watch": False, "recluster": False}
        )
        self.assertTrue(res_add.get("ok"))
        self.assertGreaterEqual(int(res_add.get("feeds_enabled") or 0), 1)
        with self.rt.store_lock:
            feed_rows = self.rt.store.db.execute(
                "SELECT feed_id, domain, enabled FROM satz_news_feeds WHERE enabled = 1"
            ).fetchall()
        active_domains = {str(r["domain"]) for r in feed_rows}
        scifi_movie_seeds = {"reactormag.com", "slashfilm.com", "screenrant.com", "indiewire.com"}
        self.assertTrue(active_domains & scifi_movie_seeds, f"Expected beat feeds active, got {active_domains}")

        # Explicitly disable one matched feed and confirm batch rematch does not re-enable it.
        victim = next(r for r in feed_rows if str(r["domain"]) in scifi_movie_seeds)
        self.rt.news.add_or_toggle_feed({"action": "toggle", "feed_id": str(victim["feed_id"]), "enabled": False})
        self.rt.news.manage_topic(
            {"action": "add", "name": "cyberpunk", "keywords": ["cyberpunk"], "watch": False, "recluster": False}
        )
        batch_res = self.rt.news.enable_beat_feeds_for_topics(None, respect_user_disabled=True, trigger_refresh=False)
        with self.rt.store_lock:
            v_row = self.rt.store.db.execute(
                "SELECT enabled FROM satz_news_feeds WHERE feed_id = ?", (str(victim["feed_id"]),)
            ).fetchone()
            all_active = {
                str(r["domain"])
                for r in self.rt.store.db.execute("SELECT domain FROM satz_news_feeds WHERE enabled = 1").fetchall()
            }
        self.assertIsNotNone(v_row)
        self.assertEqual(int(v_row["enabled"]), 0, "User-disabled feed must remain disabled on rematch")
        self.assertTrue(all_active & {"wired.com", "arstechnica.com", "reactormag.com"}, all_active)
        self.assertIn("feeds_enabled", batch_res)

    def test_v028_interest_driven_capture_unpause_and_stratified_scale(self) -> None:
        now = time.time()

        # 1) Starter general news feeds (meduza.io, kyivindependent.com, etc.) start active;
        # untouched default_enabled=false feed (arxiv.org) is NOT marked user_paused and auto-enables on matching topic.
        srcs_init = {s["domain"]: s for s in self.rt.news.list_sources(with_rss_only=True)["sources"]}
        self.assertTrue(any(f["enabled"] for f in srcs_init["meduza.io"]["feeds"]))
        self.assertTrue(any(f["enabled"] for f in srcs_init["kyivindependent.com"]["feeds"]))
        arxiv_feed = srcs_init["arxiv.org"]["feeds"][0]
        self.assertFalse(arxiv_feed["enabled"])
        self.assertFalse(arxiv_feed["user_paused"])

        # Explicit user pause sets user_override='paused' and stays protected across re-seeding/matching.
        meduza_fid = srcs_init["meduza.io"]["feeds"][0]["feed_id"]
        self.rt.news.add_or_toggle_feed({"action": "toggle", "feed_id": meduza_fid, "enabled": False})
        with self.rt.store_lock:
            self.rt.store.db.execute("DELETE FROM satz_meta WHERE key = 'news_starter_unpaused_v2'")
            self.rt.store.db.commit()
        self.rt.news.seed_starter_feeds(self.rt.store.db)
        srcs_after_mig = {s["domain"]: s for s in self.rt.news.list_sources(with_rss_only=True)["sources"]}
        meduza_after = srcs_after_mig["meduza.io"]["feeds"][0]
        self.assertFalse(meduza_after["enabled"])
        self.assertTrue(meduza_after["user_paused"])
        self.assertEqual(meduza_after["user_override"], "paused")

        # Track an AI / research topic -> untouched arxiv.org becomes enabled automatically.
        self.rt.news.manage_topic({"action": "add", "name": "AI research", "keywords": ["machine learning", "llm"], "recluster": False})
        srcs_ai = {s["domain"]: s for s in self.rt.news.list_sources(with_rss_only=True)["sources"]}
        self.assertTrue(srcs_ai["arxiv.org"]["feeds"][0]["enabled"])

        # 2) Interest-driven trickle probing discovers RSS on matching science/visited registry domains,
        # skips reference/non-feed domains, and negative-caches domains returning no feed.
        with self.rt.store_lock:
            self.rt.store.db.execute(
                "INSERT OR REPLACE INTO satz_domain_visits (domain, visits, dwell_seconds, last_visited) VALUES ('scienceblog.example.org', 4, 180.0, ?)",
                (now,),
            )
            self.rt.store.db.commit()
        self.rt.news.manage_topic(
            {"action": "add", "name": "biomedicine", "keywords": ["science", "biology", "medicine"], "recluster": False}
        )

        probed_domains: list[str] = []

        def fake_probe(dom_or_url: str, timeout: float = 4.0):
            dom = str(dom_or_url).lower().removeprefix("www.").split("/", 1)[0]
            probed_domains.append(dom)
            if dom in ("nature.com", "bmj.com", "scienceblog.example.org"):
                return [{"feed_url": f"https://{dom}/rss.xml", "title": f"{dom} Feed", "language": "en", "domain": dom}]
            return []

        with mock.patch.object(self.rt.news, "discover_rss_feeds_for_url", side_effect=fake_probe):
            res_cap1 = self.rt.news.sync_interest_driven_sources(
                max_curated=8,
                max_probes=12,
                discover_live=True,
                trigger_refresh=False,
                min_probe_interval_secs=0.0,
                force=True,
            )
        self.assertGreaterEqual(res_cap1["discovered"], 2)
        self.assertTrue(set(probed_domains) & {"nature.com", "bmj.com", "scienceblog.example.org"})
        self.assertNotIn("en.wikipedia.org", probed_domains)
        self.assertNotIn("reddit.com", probed_domains)
        self.assertNotIn("alchetron.com", probed_domains)

        # Immediate second pass must skip domains already found or cached as 'none'.
        probed_second: list[str] = []

        def fake_probe_2(dom_or_url: str, timeout: float = 4.0):
            probed_second.append(str(dom_or_url))
            return []

        with mock.patch.object(self.rt.news, "discover_rss_feeds_for_url", side_effect=fake_probe_2):
            self.rt.news.sync_interest_driven_sources(
                max_curated=8,
                max_probes=12,
                discover_live=True,
                trigger_refresh=False,
                min_probe_interval_secs=0.0,
                force=True,
            )
        for prev_dom in probed_domains:
            self.assertNotIn(prev_dom, probed_second)

        # 3) Bulk pause/enable filtered feeds respects user_override cleanly.
        b_pause = self.rt.news.bulk_manage_feeds({"action": "pause_filtered", "query": "scienceblog.example.org"})
        self.assertEqual(b_pause["updated"], 1)
        b_enable = self.rt.news.bulk_manage_feeds({"action": "enable_filtered", "query": "scienceblog.example.org"})
        self.assertEqual(b_enable["updated"], 1)

        # 4) Stratified clustering retains older/slower domains when > 500 articles exist in the 7-day window.
        with self.rt.store_lock:
            self.rt.store.db.executescript(
                "DELETE FROM satz_news_clusters; DELETE FROM satz_news_articles; DELETE FROM satz_news_fts; DELETE FROM satz_news_embeddings;"
            )
            for i in range(520):
                dom = f"fast{i % 4}.example.com"
                self.rt.store.db.execute(
                    """
                    INSERT INTO satz_news_articles
                    (article_id, url, domain, family, title, snippet, published_at, fetched_at, trust_system, trust_effective)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 8.0, 8.0)
                    """,
                    (
                        f"art-fast-{i}",
                        f"https://{dom}/item-{i}",
                        dom,
                        dom,
                        f"Fast wire dispatch batch {i} market bulletin",
                        f"Snippet {i}",
                        now - 60 - i,
                        now,
                    ),
                )
            for j in range(10):
                s_dom = f"slowjournal{j}.example.org"
                self.rt.store.db.execute(
                    """
                    INSERT INTO satz_news_articles
                    (article_id, url, domain, family, title, snippet, published_at, fetched_at, trust_system, trust_effective)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 9.5, 9.5)
                    """,
                    (
                        f"art-slow-{j}",
                        f"https://{s_dom}/paper-{j}",
                        s_dom,
                        s_dom,
                        f"Unique breakthrough study {j} photonics enzyme",
                        f"Research abstract {j}",
                        now - 7200 - j * 60,
                        now,
                    ),
                )
            self.rt.store.db.commit()

        self.rt.news.recluster_and_rank()
        with self.rt.store_lock:
            clustered_slow = self.rt.store.db.execute(
                "SELECT COUNT(*) FROM satz_news_articles WHERE domain LIKE 'slowjournal%.example.org' AND cluster_id IS NOT NULL"
            ).fetchone()[0]
        self.assertEqual(int(clustered_slow), 10, "Stratified clustering must include slow journals beyond 500 recent wire rows")

    def test_passive_tab_link_capture_queues_and_validates_feeds(self) -> None:
        self.rt.passwords.create_profile("Passive Feed User", "123456")
        html = (
            "<html><head>"
            '<link rel="alternate" type="application/rss+xml" title="Hobby Feed" href="/rss.xml">'
            "</head><body><p>Long form article about clean grid storage and batteries.</p></body></html>"
        )
        # Blocked domains and paused learning must never record or probe feeds
        self.rt.pause_learning = True
        self.rt.news.capture_feed_links_from_page("https://hobbygrid.example.org/post-1", html, background_validate=False)
        self.rt.pause_learning = False
        self.rt.news.capture_feed_links_from_page("https://youtube.com/watch?v=1", html, background_validate=False)

        with self.rt.store_lock:
            cnt_blocked = self.rt.store.db.execute("SELECT COUNT(*) FROM satz_news_domain_probes").fetchone()[0]
        self.assertEqual(int(cnt_blocked), 0)

        # First quick visit records candidate without blocking HTTP inside ingest_page
        self.rt.ingest_page(
            conversation_id="conv-passive-test",
            source_id="src-passive-test",
            url="https://hobbygrid.example.org/post-1",
            title="Clean Grid Post",
            html=html,
            dwell_seconds=5.0,
            visible_text="Long form article about clean grid storage and batteries across regions.",
        )
        with self.rt.store_lock:
            prow = self.rt.store.db.execute(
                "SELECT status, feed_url, trigger_reason FROM satz_news_domain_probes WHERE domain = 'hobbygrid.example.org'"
            ).fetchone()
        self.assertIsNotNone(prow)
        self.assertEqual(prow["status"], "candidate")
        self.assertEqual(prow["feed_url"], "https://hobbygrid.example.org/rss.xml")
        self.assertEqual(prow["trigger_reason"], "passive_tab")

        # Repeated visit / dwell >= 30s validates the extracted <link> feed and enables it cleanly
        rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Hobby Grid Journal</title><language>en</language>
<item><title>Grid Batteries</title><link>https://hobbygrid.example.org/a1</link><description>Battery storage report.</description></item>
</channel></rss>"""

        def _fake_fetch(url: str, timeout: float = 4.0, max_bytes: int = 300_000):
            return {"status": 200, "url": url, "text": rss_xml, "content_type": "application/rss+xml"}

        self.rt.news.manage_topic({"action": "add", "name": "Grid Storage", "keywords": "hobbygrid, grid", "watch": False})
        with mock.patch.object(self.rt.news, "_discovery_fetch", side_effect=_fake_fetch):
            res = self.rt.news.capture_feed_links_from_page(
                "https://hobbygrid.example.org/grid-post-2",
                html,
                dwell_seconds=45.0,
                background_validate=False,
            )
        self.assertTrue(res["ok"])
        self.assertEqual(res["added"], 1)

        with self.rt.store_lock:
            frow = self.rt.store.db.execute(
                "SELECT feed_url, enabled, user_override, source_origin FROM satz_news_feeds WHERE domain = 'hobbygrid.example.org'"
            ).fetchone()
            prow2 = self.rt.store.db.execute(
                "SELECT status, feed_url FROM satz_news_domain_probes WHERE domain = 'hobbygrid.example.org'"
            ).fetchone()
        self.assertIsNotNone(frow)
        self.assertEqual(frow["feed_url"], "https://hobbygrid.example.org/rss.xml")
        self.assertEqual(int(frow["enabled"]), 1)
        self.assertEqual(frow["source_origin"], "dynamic")
        self.assertEqual(prow2["status"], "found")

        # Explicit user pause must never be overridden by subsequent visits
        self.rt.news.add_or_toggle_feed(
            {"action": "toggle", "feed_id": self.rt.store.db.execute("SELECT feed_id FROM satz_news_feeds WHERE domain = 'hobbygrid.example.org'").fetchone()[0], "enabled": False}
        )
        skipped = self.rt.news.capture_feed_links_from_page(
            "https://hobbygrid.example.org/post-3",
            html,
            dwell_seconds=60.0,
            background_validate=False,
        )
        self.assertEqual(skipped.get("skipped"), "user_paused")

    def test_stratified_72h_briefing_pool_survives_single_feed_flood(self) -> None:
        now = time.time()
        # Simulate a single noisy feed drowning the most recent ~10h (130 articles > old LIMIT 120)
        for i in range(130):
            self.rt.news.upsert_article(
                {
                    "url": f"https://spammyfeed.example/listicle-{i}",
                    "domain": "spammyfeed.example",
                    "title": f"Top 10 Movie Reboots Number {i}",
                    "snippet": f"Short blurb about item {i}.",
                    "published_at": now - 60 - i,
                },
                language="en",
            )
        # Insert real followed-topic stories 20h and 36h old from distinct beat domains
        ga_url = "https://www.pcgamer.com/game-awards-new-trailers-showcase/"
        neuro_url = "https://www.polygon.com/neuromancer-apple-tv-trailer-sci-fi/"
        self.rt.news.upsert_article(
            {
                "url": ga_url,
                "domain": "pcgamer.com",
                "title": "The Game Awards showcases GTA 6 and upcoming RPG game trailers",
                "snippet": "Major studios debuted gameplay trailers at The Game Awards.",
                "published_at": now - 20 * 3600,
            },
            language="en",
        )
        self.rt.news.upsert_article(
            {
                "url": neuro_url,
                "domain": "polygon.com",
                "title": "Neuromancer sci-fi series on Apple TV reveals new trailer",
                "snippet": "First look at William Gibson cyberpunk adaptation Neuromancer.",
                "published_at": now - 36 * 3600,
            },
            language="en",
        )
        self.rt.news.manage_topic({"action": "add", "name": "Gaming & RPGs", "keywords": "game awards, trailers, rpg", "watch": False})
        self.rt.news.manage_topic({"action": "add", "name": "Cyberpunk & Sci-Fi", "keywords": "neuromancer, cyberpunk, sci-fi", "watch": False})
        self.rt.news.recluster_and_rank()
        self.rt.update_model_management_config({"role_news_reader": "template", "role_news_analyzer": "template"})

        with mock.patch.object(self.rt.web, "search", return_value=[]):
            ans = self.rt.news.answer_news_question("What is new in gaming and sci-fi?")
        self.assertTrue(ans["ok"])
        src_urls = {str(s.get("url") or "") for s in (ans.get("sources") or [])}
        self.assertIn(ga_url, src_urls, f"Stratified pool dropped 20h-old Game Awards article: {src_urls}")
        self.assertIn(neuro_url, src_urls, f"Stratified pool dropped 36h-old Neuromancer article: {src_urls}")
        self.assertLessEqual(
            sum(1 for u in src_urls if "spammyfeed.example" in u),
            2,
            f"Single domain flood dominated briefing sources: {src_urls}",
        )

    def test_v034_unified_settings_origin_runs_news_tools_and_multi_intent(self) -> None:
        h = self._harness(origin="settings")
        spec_names = {s["name"] for s in h._active_tools_spec(allow_web_tools=False)}
        self.assertIn("news_settings_manage_topic", spec_names)
        self.assertIn("settings_list_capabilities", spec_names)

        # Unified origin="settings" can execute News Settings tools directly
        r_topic = h._dispatch_tool_call("news_settings_manage_topic", {"action": "add", "name": "Spaceflight", "keywords": ["rockets", "esa"]})
        self.assertTrue(r_topic["ok"], r_topic)
        r_trust = h._dispatch_tool_call("news_settings_set_source_trust", {"domain": "bbc.com", "personal_score": 8.0})
        self.assertTrue(r_trust["ok"], r_trust)

        # Streaming on unified conversation_id="conv-settings", origin="settings" falls back to News card when LLM skips tools
        def _fake_empty_cloud(sess, **kwargs):
            yield {"__full_raw": ""}

        with mock.patch("satz_web_harness.stream_cloud_chat", side_effect=_fake_empty_cloud):
            evs = list(
                self.rt.stream_chat(
                    [{"role": "user", "content": "show my tracked topics and news sources"}],
                    [],
                    model_id="gemini:gemini-2.5-flash (cloud)",
                    conversation_id="conv-settings",
                    origin="settings",
                )
            )
        done = [e for e in evs if e.get("done")][-1]
        self.assertTrue(done.get("ui_cards"), done)
        self.assertEqual(done["ui_cards"][0]["kind"], "news_settings_status_card")
        self.assertIn("news_settings_get_summary", done.get("tools_used") or [])
        self.assertIn("News settings", done.get("annotated_text") or "")


if __name__ == "__main__":
    unittest.main()
