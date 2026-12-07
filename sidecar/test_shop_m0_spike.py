"""
Unit and guardrail tests for v0.27 M0 minimal capture spike (`sidecar/satz_tools/shop_m0_spike.py`).

Enforces:
- G1: needs_user (challenge/consent/login) stops immediately for that host (no retries, tab stays open).
- G2: active request only (no background timers or thread schedulers).
- G3: max 6 discovered sources per category, deduplicated by registrable domain, zero crawler HTTP fetches.
- G6: provider-agnostic guard (no merchant/retailer domains or names in M0 source modules).
"""
from __future__ import annotations

import ast
import os
import re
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
from satz_tools.shop_m0_spike import (  # noqa: E402
    DEFAULT_M0_CATEGORIES,
    MAX_M0_SOURCES,
    discover_m0_sources,
    registrable_domain,
    run_m0_spike,
)


_FORBIDDEN_MERCHANT_RE = re.compile(
    r"\b(?:zalando|asos|amazon|ebay|etsy|ikea|otto|walmart|shopify|aliexpress|temu|shein|decathlon|mediamarkt)\b"
    r"|google\.[a-z.]+/shopping",
    re.IGNORECASE,
)


class TestShopM0Spike(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="satz_m0_")
        self._dir = Path(self._tmp.name)
        self.rt = SatzSidecarRuntime(
            sgs_root=self._dir / "no_sgs",
            store_path=self._dir / "store.sqlite",
        )

    def tearDown(self) -> None:
        self.rt.close()
        self._tmp.cleanup()

    def test_g6_zero_merchant_literals_in_m0_modules(self) -> None:
        files_to_check = [
            REPO_ROOT / "sidecar" / "satz_tools" / "shop_m0_spike.py",
            REPO_ROOT / "src-tauri" / "src" / "shop_capture.js",
        ]
        for path in files_to_check:
            txt = path.read_text(encoding="utf-8")
            m = _FORBIDDEN_MERCHANT_RE.search(txt)
            self.assertIsNone(m, f"Forbidden merchant literal {m.group(0) if m else ''} found in {path}")

    def test_g2_no_background_timers_or_schedulers_in_m0(self) -> None:
        src = (REPO_ROOT / "sidecar" / "satz_tools" / "shop_m0_spike.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        forbidden_names = {"Timer", "Thread", "ThreadPoolExecutor", "ProcessPoolExecutor", "sched"}
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and node.id in forbidden_names:
                self.fail(f"Disallowed background concurrency/timer symbol {node.id} in shop_m0_spike.py")
            if isinstance(node, ast.Attribute) and node.attr in {"Timer", "Thread", "setInterval"}:
                self.fail(f"Disallowed background concurrency attribute {node.attr} in shop_m0_spike.py")

    def test_registrable_domain_and_discovery_cap_without_http_fetch(self) -> None:
        self.assertEqual(registrable_domain("https://www.trail-gear.co.uk/boots"), "trail-gear.co.uk")
        self.assertEqual(registrable_domain("https://shop.knit-caps.example/search?q=hats"), "knit-caps.example")

        fake_hits = [
            {"url": f"https://www.catstore-{i}.example/q?hats=1", "domain": f"catstore-{i}.example", "title": f"Store {i}", "snippet": "Assorted wool hats"}
            for i in range(1, 10)
        ]
        # Insert duplicate host to test domain deduplication
        fake_hits.insert(1, {"url": "https://shop.catstore-1.example/other", "domain": "shop.catstore-1.example", "title": "Dup", "snippet": "Duplicate"})

        with mock.patch.object(self.rt.web, "search", return_value=fake_hits):
            disc = discover_m0_sources(self.rt, "conv-m0", "hats", max_sources=12)
        self.assertTrue(disc["ok"])
        self.assertEqual(len(disc["candidates"]), MAX_M0_SOURCES)
        doms = [c["domain"] for c in disc["candidates"]]
        self.assertEqual(len(doms), len(set(doms)))

    def test_g1_challenge_stops_immediately_no_retry_no_alt_host(self) -> None:
        hits_by_q = {
            "hats": [
                {"url": "https://gate-host.example/hats?p=1", "domain": "gate-host.example", "title": "Gate 1", "snippet": "Hats"},
                {"url": "https://www.gate-host.example/hats?p=2", "domain": "gate-host.example", "title": "Gate 2", "snippet": "Hats 2"},
                {"url": "https://clean-hats.example/list", "domain": "clean-hats.example", "title": "Clean", "snippet": "Good hats"},
            ],
            "hiking boots": [
                {"url": "https://shop.gate-host.example/boots", "domain": "shop.gate-host.example", "title": "Gate Boots", "snippet": "Boots"},
                {"url": "https://clean-boots.example/list", "domain": "clean-boots.example", "title": "Clean Boots", "snippet": "Good boots"},
            ],
        }
        calls: list[tuple[str, str, dict]] = []

        def fake_bridge(method: str, path: str, payload: dict | None = None) -> dict:
            calls.append((method, path, dict(payload or {})))
            u = str((payload or {}).get("url") or "")
            if "gate-host.example" in u:
                return {
                    "ok": True,
                    "tab_id": "tab-gate-1",
                    "status": "needs_user",
                    "challenge_reason": "consent_wall",
                    "challenge_markers": ["blocking_consent_dialog"],
                    "tier_used": "none",
                    "product_count": 0,
                    "price_count": 0,
                    "image_count": 0,
                    "time_to_capture_ms": 1400,
                    "background_rendered": True,
                }
            return {
                "ok": True,
                "tab_id": "tab-clean-1",
                "status": "captured",
                "tier_used": "product_markup",
                "product_count": 5,
                "price_count": 5,
                "image_count": 5,
                "time_to_capture_ms": 1800,
                "background_rendered": True,
            }

        self.rt.webview_bridge_hook = fake_bridge
        with mock.patch.object(self.rt.web, "search", side_effect=lambda q: hits_by_q.get(q, [])):
            res = run_m0_spike(self.rt, conversation_id="conv-g1", categories=["hats", "hiking boots"])

        self.assertTrue(res["ok"])
        # Gate-host must only be called ONCE across the entire request (no focus retry, subdomain in category 2 skipped).
        gate_calls = [c for c in calls if "gate-host.example" in str(c[2].get("url", ""))]
        self.assertEqual(len(gate_calls), 1)
        hats_rows = res["categories"][0]["sources"]
        self.assertEqual(len(hats_rows), 2)  # www subdomain deduplicated before capture
        self.assertEqual(hats_rows[0]["status"], "needs_user")
        self.assertEqual(hats_rows[0]["tab_id"], "tab-gate-1")
        self.assertEqual(hats_rows[1]["status"], "captured")
        boots_rows = res["categories"][1]["sources"]
        self.assertEqual(boots_rows[0]["status"], "needs_user")
        self.assertEqual(boots_rows[0]["challenge_or_consent"], "host_challenged_earlier")
        self.assertEqual(boots_rows[1]["status"], "captured")

    def test_gate_and_background_rule_across_three_categories(self) -> None:
        search_by_q = {
            "hats": [
                {"url": "https://hat-a.example/s", "domain": "hat-a.example", "title": "A", "snippet": "Felt hats"},
                {"url": "https://hat-b.example/s", "domain": "hat-b.example", "title": "B", "snippet": "Wool hats"},
            ],
            "hiking boots": [
                {"url": "https://boot-a.example/s", "domain": "boot-a.example", "title": "BA", "snippet": "Hiking boots"},
                {"url": "https://boot-b.example/s", "domain": "boot-b.example", "title": "BB", "snippet": "Trail boots"},
            ],
            "cookware": [
                {"url": "https://pan-a.example/s", "domain": "pan-a.example", "title": "PA", "snippet": "Skillets"},
                {"url": "https://pan-b.example/s", "domain": "pan-b.example", "title": "PB", "snippet": "Dutch ovens"},
            ],
        }

        def fake_bridge_parallel(_m: str, _p: str, payload: dict | None = None) -> dict:
            return {
                "ok": True,
                "tab_id": "tab-x",
                "status": "captured",
                "tier_used": "structured_data",
                "product_count": 4,
                "price_count": 3,
                "image_count": 4,
                "time_to_capture_ms": 2100,
                "background_rendered": True,
            }

        self.rt.webview_bridge_hook = fake_bridge_parallel
        with mock.patch.object(self.rt.web, "search", side_effect=lambda q: search_by_q.get(q, [])):
            res_ok = run_m0_spike(self.rt, conversation_id="conv-par")
        self.assertTrue(res_ok["ok"])
        self.assertTrue(res_ok["platform_gate_passed"])
        self.assertEqual(res_ok["passed_categories"], len(DEFAULT_M0_CATEGORIES))
        self.assertEqual(res_ok["recommended_background_rule"], "parallel_background")
        self.assertIn("`hats` (PASS", res_ok["markdown"])
        self.assertIn("`hiking boots` (PASS", res_ok["markdown"])
        self.assertIn("`cookware` (PASS", res_ok["markdown"])

        # Now simulate background failing on boot-a while focus succeeds -> sequential_focused
        def fake_bridge_needs_focus(_m: str, _p: str, payload: dict | None = None) -> dict:
            pl = payload or {}
            if "boot-a" in str(pl.get("url", "")) and not pl.get("focus_during_capture"):
                return {
                    "ok": True,
                    "tab_id": "tab-boot-a",
                    "status": "no_products",
                    "tier_used": "none",
                    "product_count": 0,
                    "price_count": 0,
                    "image_count": 0,
                    "time_to_capture_ms": 15000,
                    "background_rendered": False,
                }
            return {
                "ok": True,
                "tab_id": str(pl.get("tab_id") or "tab-x"),
                "status": "captured",
                "tier_used": "generic_repeated_listing",
                "product_count": 5,
                "price_count": 5,
                "image_count": 5,
                "time_to_capture_ms": 3400,
                "background_rendered": not pl.get("focus_during_capture"),
            }

        self.rt.webview_bridge_hook = fake_bridge_needs_focus
        with mock.patch.object(self.rt.web, "search", side_effect=lambda q: search_by_q.get(q, [])):
            res_seq = run_m0_spike(self.rt, conversation_id="conv-seq")
        self.assertTrue(res_seq["platform_gate_passed"])
        self.assertEqual(res_seq["recommended_background_rule"], "sequential_focused")

        # Also if hidden tab finishes DOM load (background_rendered=True) with no_products, then focus captures -> sequential_focused
        def fake_bridge_bg_dom_only(_m: str, _p: str, payload: dict | None = None) -> dict:
            pl = payload or {}
            if "boot-a" in str(pl.get("url", "")) and not pl.get("focus_during_capture"):
                return {
                    "ok": True,
                    "tab_id": "tab-boot-a",
                    "status": "no_products",
                    "tier_used": "none",
                    "product_count": 0,
                    "price_count": 0,
                    "image_count": 0,
                    "time_to_capture_ms": 3300,
                    "background_rendered": True,
                }
            return fake_bridge_needs_focus(_m, _p, payload)

        self.rt.webview_bridge_hook = fake_bridge_bg_dom_only
        with mock.patch.object(self.rt.web, "search", side_effect=lambda q: search_by_q.get(q, [])):
            res_seq_dom = run_m0_spike(self.rt, conversation_id="conv-seq-dom")
        self.assertTrue(res_seq_dom["platform_gate_passed"])
        self.assertEqual(res_seq_dom["recommended_background_rule"], "sequential_focused")

        # Bridge unavailable -> explicitly blocked (no fake HTTP fallback)
        delattr(self.rt, "webview_bridge_hook")
        with mock.patch.dict(os.environ, {"SATZ_WEBVIEW_BRIDGE_URL": "", "SATZ_WEBVIEW_BRIDGE_TOKEN": ""}), mock.patch.object(
            self.rt.web, "search", side_effect=lambda q: search_by_q.get(q, [])
        ):
            res_blk = run_m0_spike(self.rt, conversation_id="conv-blk")
        self.assertFalse(res_blk["ok"])
        self.assertTrue(res_blk["blocked"])
        self.assertFalse(res_blk["platform_gate_passed"])


if __name__ == "__main__":
    unittest.main()
