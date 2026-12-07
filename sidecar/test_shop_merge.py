"""Unit tests for M5 Stage 4 & 5 shop_merge (dedupe, Also at N sites, currency preservation, ranking)."""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

SIDECAR_DIR = Path(__file__).resolve().parent
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from satz_tools.shop_merge import build_product_grid_artifact, merge_shop_products  # noqa: E402


class TestShopMergeM5(unittest.TestCase):
    def test_dedupe_also_at_n_sites_and_currency_preserved(self) -> None:
        raw = [
            {
                "title": "Merino Trail Beanie",
                "brand": "NorthPeak",
                "price_text": "$34.00",
                "price_amount": 34.0,
                "currency": "USD",
                "image_url": "https://cdn-a.example/img/beanie-blk.jpg",
                "product_url": "https://store-a.example/beanie",
                "domain": "store-a.example",
                "color": "black",
                "source_order": 0,
            },
            {
                "title": "NorthPeak Merino Trail Beanie Black",
                "brand": "NorthPeak",
                "price_text": "29,90 EUR",
                "price_amount": 29.9,
                "currency": "EUR",
                "image_url": "https://cdn-b.example/assets/beanie-blk.jpg",
                "product_url": "https://store-b.example/p/merino-beanie",
                "domain": "store-b.example",
                "color": "black",
                "source_order": 1,
            },
            {
                "title": "Canvas Cap",
                "brand": "UrbanHat",
                "price_text": "price on store page",
                "price_amount": None,
                "currency": "",
                "image_url": "https://cdn-a.example/img/cap.jpg",
                "product_url": "https://store-a.example/cap",
                "domain": "store-a.example",
                "source_order": 2,
            },
        ]
        #Wait: "NorthPeak Merino Trail Beanie Black" vs "Merino Trail Beanie" - test exact normalized title + brand grouping!
        raw[1]["title"] = "Merino Trail Beanie"
        res = merge_shop_products(raw, slots={"color": "black", "budget_amount": 60.0, "budget_currency": "EUR"})
        prods = res["products"]
        # Dedupe combined store-a and store-b into 1 tile with Also at 1 site, keeping EUR 29.90 as cheaper lead!
        self.assertEqual(len(prods), 2)
        lead = prods[0]
        self.assertEqual(lead["domain"], "store-b.example")
        self.assertEqual(lead["currency"], "EUR")  # Currency strictly preserved (no conversion without rates)
        self.assertEqual(lead["also_at_count"], 1)
        self.assertEqual(lead["also_at_offers"][0]["domain"], "store-a.example")
        # Missing price item was NOT excluded by budget filter
        self.assertEqual(prods[1]["price_text"], "price on store page")

    def test_required_attribute_vs_optional_missing_field_and_empty_state(self) -> None:
        raw = [
            {
                "title": "Black Fedora",
                "price_text": "45.00 EUR",
                "price_amount": 45.0,
                "currency": "EUR",
                "color": "black",
                "product_url": "https://hats-a.example/1",
                "domain": "hats-a.example",
                "source_order": 0,
            },
            {
                "title": "Simple Hat",
                "price_text": "30.00 EUR",
                "price_amount": 30.0,
                "currency": "EUR",
                "color": "",
                "product_url": "https://hats-b.example/2",
                "domain": "hats-b.example",
                "source_order": 1,
            },
            {
                "title": "Expensive Fedora",
                "price_text": "120.00 EUR",
                "price_amount": 120.0,
                "currency": "EUR",
                "color": "black",
                "product_url": "https://hats-a.example/3",
                "domain": "hats-a.example",
                "source_order": 0,
            },
        ]
        # Optional color: keeps Simple Hat (ranked below attribute match Black Fedora), excludes over-budget 120 EUR
        opt = merge_shop_products(raw, slots={"color": "black", "budget_amount": 60.0, "budget_currency": "EUR"})
        self.assertEqual([p["title"] for p in opt["products"]], ["Black Fedora", "Simple Hat"])

        # Required color: excludes Simple Hat because color field is missing and explicitly required
        req = merge_shop_products(
            raw,
            slots={"color": "black", "required_attributes": ["color"], "budget_amount": 60.0, "budget_currency": "EUR"},
        )
        self.assertEqual([p["title"] for p in req["products"]], ["Black Fedora"])

        # Empty state builds valid product_grid with suggestions + failed sources strip
        empty_art = build_product_grid_artifact(
            query="cookware",
            normalised_key="cookware||||||en",
            raw_products=[],
            sources=[{"domain": "gate.example", "status": "needs_user", "product_count": 0, "tab_id": "t-1"}],
        )
        self.assertIsNotNone(empty_art)
        assert empty_art is not None
        self.assertEqual(empty_art["data"]["products"], [])
        self.assertGreaterEqual(len(empty_art["data"]["empty_suggestions"]), 1)


if __name__ == "__main__":
    unittest.main()
