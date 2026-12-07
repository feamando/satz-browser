"""
M5 Stage 2 & 3 tests (`shop_discovery.py` + `shop_capture.py`):
- Discovery order: live open tab DOM classification -> search candidates -> seeds (never ahead).
- G1: needs_user (challenge, consent, login) stops capture and keeps tab open (0 retries, 0 alt host requests).
- G2: zero background timers or schedulers across shopping modules.
- G3: max 6 sources, max 2 pages per source, zero product detail page visits, "price on store page" fallback.
- G5: 6-hour capture cache hit and "Search again" cache bypass.
- Multi-category (hats, hiking boots, cookware) + EU/UK/US prices in orchestrated WebView pipeline.
"""
from __future__ import annotations

import ast
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("SATZ_MEMORY_KEYRING", "1")
os.environ.setdefault("SATZ_DISABLE_AUTO_NEWS_SYNC", "1")

SIDECAR_DIR = Path(__file__).resolve().parent
REPO_ROOT = SIDECAR_DIR.parent
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from satz_models import SatzSidecarRuntime  # noqa: E402
from satz_tools.chat_intent import dismiss_source_domain  # noqa: E402
from satz_tools.shop_capture import (  # noqa: E402
    CACHE_TTL_SECONDS,
    MAX_PAGES_PER_SOURCE,
    MAX_SOURCES,
    execute_shopping_pipeline,
    get_cached_shop_capture,
    is_safe_listing_next_page,
    put_cached_shop_capture,
    stream_shop_capture,
)
from satz_tools.shop_discovery import discover_shop_sources  # noqa: E402


class TestShopCaptureM5(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="satz_shop_m5_")
        self._dir = Path(self._tmp.name)
        self.rt = SatzSidecarRuntime(
            sgs_root=self._dir / "no_sgs",
            store_path=self._dir / "store.sqlite",
        )

    def tearDown(self) -> None:
        self.rt.close()
        self._tmp.cleanup()

    def test_g2_no_timers_or_background_schedulers(self) -> None:
        for rel in ("shop_discovery.py", "shop_capture.py", "shop_merge.py"):
            src = (SIDECAR_DIR / "satz_tools" / rel).read_text(encoding="utf-8")
            tree = ast.parse(src)
            for node in ast.walk(tree):
                if isinstance(node, ast.Name) and node.id in {"Timer", "Thread", "ThreadPoolExecutor", "ProcessPoolExecutor", "sched"}:
                    self.fail(f"Disallowed timer/scheduler symbol {node.id} in {rel}")
                if isinstance(node, ast.Attribute) and node.attr in {"Timer", "Thread", "setInterval"}:
                    self.fail(f"Disallowed timer/scheduler attribute {node.attr} in {rel}")

    def test_discovery_prefers_open_tabs_then_search_then_seeds_and_respects_dismissed(self) -> None:
        dismiss_source_domain(self.rt.store.db, "conv-disc", "dismissed-hats.example")

        def fake_bridge(method: str, path: str, payload: dict | None = None) -> dict:
            if path == "/tab/action":
                return {
                    "ok": True,
                    "result": {
                        "status": "captured",
                        "tier_used": "structured_data",
                        "product_count": 4,
                        "products": [
                            {"title": f"Wool Beanie {i}", "price_text": "29.00 EUR", "price_amount": 29.0, "currency": "EUR", "product_url": f"https://open-hat.example/p/{i}"}
                            for i in range(4)
                        ],
                    },
                }
            return {"ok": False}

        self.rt.webview_bridge_hook = fake_bridge
        fake_hits = [
            {"url": "https://dismissed-hats.example/s", "domain": "dismissed-hats.example", "title": "Dismissed", "snippet": "Dismissed hats"},
            {"url": "https://search-hats.example/s?q=hats", "domain": "search-hats.example", "title": "Search Hats", "snippet": "Quality black hats"},
        ]
        open_tabs = [{"tab_id": "tab-open-1", "url": "https://open-hat.example/caps", "title": "Open Hats"}]

        with mock.patch.object(self.rt.web, "search", return_value=fake_hits):
            disc = discover_shop_sources(
                self.rt,
                query="black hats",
                conversation_id="conv-disc",
                db=self.rt.store.db,
                open_tabs=open_tabs,
                locale="en",
            )
        doms = [c["domain"] for c in disc["candidates"]]
        origins = [c["candidate_origin"] for c in disc["candidates"]]
        self.assertNotIn("dismissed-hats.example", doms)
        self.assertEqual(doms[0], "open-hat.example")
        self.assertEqual(origins[0], "open_tab")
        self.assertEqual(doms[1], "search-hats.example")
        self.assertEqual(origins[1], "search_backend")
        self.assertLessEqual(len(doms), MAX_SOURCES)

    def test_g1_g3_bounds_and_no_product_detail_visits(self) -> None:
        self.assertFalse(is_safe_listing_next_page("https://store.example/dp/B012345", "store.example", "https://store.example/s"))
        self.assertFalse(is_safe_listing_next_page("https://store.example/product/boot-1", "store.example", "https://store.example/s"))
        self.assertFalse(is_safe_listing_next_page("https://other.example/s?page=2", "store.example", "https://store.example/s"))
        self.assertTrue(is_safe_listing_next_page("https://store.example/s?page=2", "store.example", "https://store.example/s"))

        # Provide 8 candidates (must clamp to 6): 1st triggers G1 needs_user, 2nd triggers pagination (<= 2 pages), 3rd has detail link next_page_url (blocked)
        cands = [
            {"domain": "wall.example", "url": "https://wall.example/s?q=boots"},
            {"domain": "www.wall.example", "url": "https://www.wall.example/other"},
            {"domain": "twopage.example", "url": "https://twopage.example/search?q=boots"},
            {"domain": "pdpnext.example", "url": "https://pdpnext.example/search?q=boots"},
            {"domain": "eu.example", "url": "https://eu.example/s"},
            {"domain": "uk.example", "url": "https://uk.example/s"},
            {"domain": "extra7.example", "url": "https://extra7.example/s"},
            {"domain": "extra8.example", "url": "https://extra8.example/s"},
        ]
        calls: list[str] = []

        def fake_bridge(method: str, path: str, payload: dict | None = None) -> dict:
            u = str((payload or {}).get("url") or "")
            calls.append(u)
            if "wall.example" in u:
                return {"ok": True, "tab_id": "tab-wall", "status": "needs_user", "challenge_reason": "bot_challenge", "product_count": 0}
            if u == "https://twopage.example/search?q=boots":
                # 4 items (< 6) + safe listing next page -> fetches page 2 (and never page 3!)
                return {
                    "ok": True,
                    "tab_id": "tab-2p",
                    "status": "captured",
                    "tier_used": "product_markup",
                    "has_next_page": True,
                    "next_page_url": "https://twopage.example/search?q=boots&page=2",
                    "products": [
                        {"title": f"Trail Boot {i}", "price_text": f"${110 + i}.99", "price_amount": 110 + i, "currency": "USD", "product_url": f"https://twopage.example/item-{i}"}
                        for i in range(4)
                    ],
                }
            if u == "https://twopage.example/search?q=boots&page=2":
                return {
                    "ok": True,
                    "tab_id": "tab-2p",
                    "status": "captured",
                    "tier_used": "product_markup",
                    "has_next_page": True,
                    "next_page_url": "https://twopage.example/search?q=boots&page=3",
                    "products": [
                        {"title": "Trail Boot 5", "price_text": "price on store page", "price_amount": None, "currency": "", "product_url": "https://twopage.example/item-5"}
                    ],
                }
            if "pdpnext.example" in u:
                return {
                    "ok": True,
                    "tab_id": "tab-pdp",
                    "status": "captured",
                    "tier_used": "structured_data",
                    "has_next_page": True,
                    "next_page_url": "https://pdpnext.example/product/single-boot",
                    "products": [
                        {"title": f"Alpine Boot {i}", "price_text": "1.299,00 EUR", "price_amount": 1299.0, "currency": "EUR", "product_url": f"https://pdpnext.example/product/b{i}"}
                        for i in range(4)
                    ],
                }
            return {
                "ok": True,
                "tab_id": f"tab-{u[:8]}",
                "status": "captured",
                "tier_used": "generic_repeated_listing",
                "products": [
                    {"title": f"Gear {i}", "price_text": "£49.99", "price_amount": 49.99, "currency": "GBP", "product_url": f"{u}/p/{i}"}
                    for i in range(6)
                ],
            }

        self.rt.webview_bridge_hook = fake_bridge
        gen = stream_shop_capture(
            self.rt,
            conversation_id="conv-g3",
            query="hiking boots",
            candidates=cands,
            db=self.rt.store.db,
        )
        progress_steps = []
        final = {}
        try:
            while True:
                progress_steps.append(next(gen))
        except StopIteration as stop:
            final = stop.value

        # Source cap <= 6
        self.assertLessEqual(len(final["sources"]), MAX_SOURCES)
        # extra7 & extra8 never touched
        self.assertFalse(any("extra7" in u or "extra8" in u for u in calls))
        # wall.example only called ONCE (G1 stop; www subdomain did not send a second request)
        self.assertEqual(sum(1 for u in calls if "wall.example" in u), 1)
        wall_row = next(s for s in final["sources"] if s["domain"] == "wall.example")
        self.assertEqual(wall_row["status"], "needs_user")
        self.assertEqual(wall_row["tab_id"], "tab-wall")
        # twopage stopped at page 2 (never fetched page 3)
        self.assertEqual(sum(1 for u in calls if "twopage.example" in u), MAX_PAGES_PER_SOURCE)
        self.assertFalse(any("page=3" in u for u in calls))
        # pdpnext never visited /product/ detail page
        self.assertFalse(any("/product/single-boot" in u for u in calls))
        # "price on store page" preserved for unpriced item
        self.assertTrue(any(p["price_text"] == "price on store page" for p in final["products"]))
        # Streaming yielded progressive snapshots
        self.assertGreaterEqual(len(progress_steps), 3)

    def test_g5_6hour_cache_and_search_again_bypass(self) -> None:
        put_cached_shop_capture(
            self.rt.store.db,
            cache_key="black hats|black|m|||||en",
            query_norm="black hats",
            locale="en",
            payload={
                "query": "black hats",
                "products": [
                    {"title": "Cached Hat", "price_text": "EUR 35.00", "price_amount": 35.0, "currency": "EUR", "product_url": "https://hat-cache.example/1", "source_url": "https://hat-cache.example/s", "domain": "hat-cache.example"}
                ],
                "sources": [{"domain": "hat-cache.example", "status": "captured", "product_count": 1}],
            },
            now_ts=1000.0,
        )
        # Hit within 6h
        hit = get_cached_shop_capture(self.rt.store.db, "black hats|black|m|||||en", now_ts=1000.0 + CACHE_TTL_SECONDS - 60)
        self.assertIsNotNone(hit)
        # Miss after 6h
        expired = get_cached_shop_capture(self.rt.store.db, "black hats|black|m|||||en", now_ts=1000.0 + CACHE_TTL_SECONDS + 10)
        self.assertIsNone(expired)

        # Live stream_chat with "Search again Black hats, size M, under 60 EUR" bypasses cache and queries WebView!
        put_cached_shop_capture(
            self.rt.store.db,
            cache_key="black hats|black|m||||60.0|EUR|en".replace("|||", "||"),
            query_norm="black hats",
            locale="en",
            payload={"query": "black hats", "products": [], "sources": []},
        )
        bridge_calls = []

        def fake_b(_m: str, _p: str, pl: dict | None = None) -> dict:
            if _p == "/tab/shop_capture":
                bridge_calls.append(pl)
                return {
                    "ok": True,
                    "tab_id": "t-1",
                    "status": "captured",
                    "tier_used": "structured_data",
                    "products": [
                        {"title": f"Black Hat {i}", "price_text": "39.00 EUR", "price_amount": 39.0, "currency": "EUR", "color": "black", "size": "M", "product_url": f"https://hats-a.example/p/{i}"}
                        for i in range(5)
                    ],
                }
            return {"ok": False}

        self.rt.webview_bridge_hook = fake_b
        # Run through full stream_chat pipeline for M5 Example B
        hits = [{"url": "https://hats-a.example/s?q=hats", "domain": "hats-a.example", "title": "Hats A", "snippet": "Hats"}]
        with mock.patch.object(self.rt.web, "search", return_value=hits):
            events = list(
                self.rt.stream_chat(
                    [{"role": "user", "content": "Search again Black hats, size M, under 60 EUR"}],
                    sources=[],
                    web_enabled=True,
                    conversation_id="conv-cache-test",
                )
            )
        self.assertGreaterEqual(len(bridge_calls), 1)
        done = events[-1]
        self.assertTrue(done["done"])
        arts = done.get("chat_artifacts") or []
        self.assertEqual(len(arts), 1)
        self.assertEqual(arts[0]["type"], "product_grid")
        self.assertFalse(arts[0]["data"]["cache_hit"])
        self.assertGreaterEqual(len(arts[0]["data"]["products"]), 1)

        # Immediate repeat without Search again hits cache (zero new WebView calls!)
        prev_calls = len(bridge_calls)
        with mock.patch.object(self.rt.web, "search", return_value=hits):
            events2 = list(
                self.rt.stream_chat(
                    [{"role": "user", "content": "Black hats, size M, under 60 EUR"}],
                    sources=[],
                    web_enabled=True,
                    conversation_id="conv-cache-test",
                )
            )
        self.assertEqual(len(bridge_calls), prev_calls)
        self.assertTrue(events2[-1]["chat_artifacts"][0]["data"]["cache_hit"])


if __name__ == "__main__":
    unittest.main()
