"""Unit tests for M2 artifact schemas, validation guards, and text fallback (`sidecar/satz_artifacts.py`)."""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

SIDECAR_DIR = Path(__file__).resolve().parent
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from satz_artifacts import (  # noqa: E402
    ARTIFACT_SCHEMA_VERSION,
    artifact_to_text_fallback,
    validate_artifact,
    validate_or_fallback_text,
)


class TestSatzArtifactsM2(unittest.TestCase):
    def test_validates_all_five_artifact_types(self) -> None:
        cases = [
            {
                "id": "art-clarify",
                "type": "clarify_card",
                "schema_version": ARTIFACT_SCHEMA_VERSION,
                "state": "done",
                "title": "Clarify hats search",
                "data": {
                    "intent": "shopping",
                    "noun": "hats",
                    "questions": [{"id": "q1", "slot": "color", "prompt": "Colour?", "chips": [{"label": "Black", "value": "black"}]}],
                    "just_show_me_label": "Just show me",
                },
            },
            {
                "id": "art-ans",
                "type": "answer_sources",
                "schema_version": ARTIFACT_SCHEMA_VERSION,
                "state": "done",
                "title": "Lyon population",
                "data": {
                    "summary": "Lyon has about 520,000 residents in the city proper [1].",
                    "sources": [
                        {
                            "index": 1,
                            "domain": "census-data.example",
                            "title": "Census Facts",
                            "url": "https://census-data.example/lyon",
                            "relevance": "Official city census report.",
                            "was_read": True,
                        }
                    ],
                },
            },
            {
                "id": "art-cmp",
                "type": "comparison_table",
                "schema_version": ARTIFACT_SCHEMA_VERSION,
                "state": "done",
                "title": "Car comparison",
                "data": {
                    "is_vehicle": True,
                    "columns": [
                        {"name": "Compact Car A", "year": "2024", "variant": "Hybrid"},
                        {"name": "Compact Car B", "year": "2024", "variant": "Base"},
                    ],
                    "rows": [
                        {
                            "criterion": "Horsepower",
                            "cells": [
                                {"value": "196", "unit": "hp", "source_index": 1, "read_at": "2026-12-06"},
                                {"value": "unknown", "reason": "not stated in read sources"},
                            ],
                        }
                    ],
                    "sources": [
                        {"index": 1, "title": "Spec Sheet", "domain": "auto-specs.example", "url": "https://auto-specs.example/a"}
                    ],
                },
            },
            {
                "id": "art-prod",
                "type": "product_grid",
                "schema_version": ARTIFACT_SCHEMA_VERSION,
                "state": "done",
                "title": "Black hats",
                "data": {
                    "query": "black hats",
                    "products": [
                        {
                            "title": "Wool Felt Fedora",
                            "price_text": "",
                            "image_url": "https://cdn.hats-shop.example/f.jpg",
                            "product_url": "https://hats-shop.example/p/fedora",
                            "source_url": "https://hats-shop.example/search?q=hats",
                            "captured_at": "2026-12-06T12:00:00Z",
                            "extractor_tier": "structured_data",
                        }
                    ],
                    "sources": [
                        {
                            "domain": "hats-shop.example",
                            "status": "captured",
                            "product_count": 1,
                            "captured_at": "2026-12-06T12:00:00Z",
                        }
                    ],
                },
            },
            {
                "id": "art-place",
                "type": "place_list",
                "schema_version": ARTIFACT_SCHEMA_VERSION,
                "state": "done",
                "title": "Outdoor stores",
                "data": {
                    "query": "hiking boots in Zurich",
                    "has_given_location": False,
                    "items": [
                        {
                            "name": "Alpine Outfitter",
                            "address": "Bahnhofstrasse 10, Zurich",
                            "distance_text": "should be stripped when no location given",
                            "open_now": "Open until 19:00",
                            "rating": 4.6,
                            "rating_source": "directory.example",
                            "maps_url": "https://www.openstreetmap.org/search?query=Alpine+Outfitter",
                        }
                    ],
                },
            },
        ]
        for raw in cases:
            ok, art, err = validate_artifact(raw)
            self.assertTrue(ok, f"Failed {raw['type']}: {err}")
            assert art is not None
            self.assertEqual(art["type"], raw["type"])

        # Specific invariant checks:
        _, p_art, _ = validate_artifact(cases[3])
        assert p_art is not None
        self.assertEqual(p_art["data"]["products"][0]["price_text"], "price on store page")

        _, pl_art, _ = validate_artifact(cases[4])
        assert pl_art is not None
        self.assertEqual(pl_art["data"]["items"][0]["distance_text"], "")
        self.assertFalse(pl_art["data"]["embed_map_tiles"])

    def test_invalid_output_unknown_type_and_unsourced_comparison_fallback(self) -> None:
        # Unknown type degrades cleanly to text
        art, txt = validate_or_fallback_text({"type": "unknown_widget", "title": "Widget", "text": "hello world"})
        self.assertIsNone(art)
        self.assertIn("Widget", txt)

        # Invalid JSON degrades to text without raising
        art2, txt2 = validate_or_fallback_text("{bad json <script>alert(1)</script>")
        self.assertIsNone(art2)
        self.assertNotIn("<script>", txt2)

        # javascript: URLs stripped cleanly
        ok, grid, _ = validate_artifact(
            {
                "type": "product_grid",
                "schema_version": "1.0",
                "state": "done",
                "data": {
                    "products": [
                        {
                            "title": "Evil",
                            "image_url": "javascript:alert(1)",
                            "product_url": "https://safe-store.example/item",
                        }
                    ]
                },
            }
        )
        self.assertTrue(ok)
        assert grid is not None
        self.assertEqual(grid["data"]["products"][0]["image_url"], "")

        # Vehicle column missing year/variant fails validation unless assumed_year_variant=True
        ok_bad_car, _, err_car = validate_artifact(
            {
                "type": "comparison_table",
                "schema_version": "1.0",
                "state": "done",
                "data": {
                    "is_vehicle": True,
                    "columns": [{"name": "Sedan A"}, {"name": "Sedan B"}],
                    "rows": [],
                },
            }
        )
        self.assertFalse(ok_bad_car)
        self.assertIn("year", err_car.lower())

        # Unsourced comparison cell is forced to "unknown" with reason
        ok_cmp, cmp_art, _ = validate_artifact(
            {
                "type": "comparison_table",
                "schema_version": "1.0",
                "state": "done",
                "data": {
                    "is_vehicle": False,
                    "columns": [{"name": "A"}, {"name": "B"}],
                    "rows": [
                        {
                            "criterion": "Weight",
                            "cells": [{"value": "120g"}, {"value": "150g", "source_index": 1}],
                        }
                    ],
                    "sources": [{"index": 1, "url": "https://spec.example/b", "domain": "spec.example", "title": "Spec B"}],
                },
            }
        )
        self.assertTrue(ok_cmp)
        assert cmp_art is not None
        c0 = cmp_art["data"]["rows"][0]["cells"][0]
        self.assertEqual(c0["value"], "unknown")
        self.assertIn("not verified", c0["reason"].lower())

        # Fallback text covers comparison / product_grid cleanly
        txt_grid = artifact_to_text_fallback(
            {
                "type": "product_grid",
                "schema_version": "1.0",
                "state": "done",
                "title": "Boots",
                "data": {"products": [], "sources": []},
            }
        )
        self.assertIn("No products captured", txt_grid)


if __name__ == "__main__":
    unittest.main()
