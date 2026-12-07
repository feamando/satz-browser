"""Unit tests for M4 comparison_table artifact builder."""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

SIDECAR_DIR = Path(__file__).resolve().parent
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from satz_tools.compare_artifacts import build_comparison_table_artifact  # noqa: E402


class TestCompareArtifactsM4(unittest.TestCase):
    def test_vehicle_comparison_requires_year_and_variant_and_tracks_unknowns(self) -> None:
        hydrated = [
            {
                "id": "s1",
                "url": "https://vehicle-specs.example/sedan-a",
                "domain": "vehicle-specs.example",
                "title": "2024 Compact Sedan Hybrid Review",
                "captured_at": "2026-12-06T12:00Z",
            },
            {
                "id": "s2",
                "url": "https://vehicle-specs.example/hatch-b",
                "domain": "vehicle-specs.example",
                "title": "2024 Compact Hatch EV Review",
                "captured_at": "2026-12-06T12:01Z",
            },
        ]
        md_answer = """
| Criterion | 2024 Compact Sedan Hybrid | 2024 Compact Hatch EV |
| :--- | :--- | :--- |
| Horsepower | 196 hp [1] | 201 hp [2] |
| Towing capacity | unknown (not published in trim sheet) | 1500 kg |
"""
        intent = {
            "intent": "comparison",
            "readiness": "ready",
            "slots": {"is_vehicle": True, "entities": ["2024 Compact Sedan Hybrid", "2024 Compact Hatch EV"]},
            "assumptions": [],
        }
        art = build_comparison_table_artifact(
            answer_text=md_answer,
            hydrated_sources=hydrated,
            intent_analysis=intent,
            query="Compare 2024 Compact Sedan Hybrid vs 2024 Compact Hatch EV",
        )
        self.assertIsNotNone(art)
        assert art is not None
        data = art["data"]
        self.assertEqual(len(data["columns"]), 2)
        self.assertEqual(data["columns"][0]["year"], "2024")
        self.assertEqual(data["columns"][0]["variant"].lower(), "hybrid")
        # Row 0: both sourced
        r0 = data["rows"][0]["cells"]
        self.assertEqual(r0[0]["value"], "196 hp")
        self.assertEqual(r0[0]["source_index"], 1)
        self.assertTrue(bool(r0[0]["read_at"]))
        # Row 1: cell 0 explicitly unknown with reason; cell 1 had NO [n] marker -> coerced to unknown with reason!
        r1 = data["rows"][1]["cells"]
        self.assertEqual(r1[0]["value"], "unknown")
        self.assertIn("trim sheet", r1[0]["reason"])
        self.assertEqual(r1[1]["value"], "unknown")
        self.assertIn("not verified", r1[1]["reason"])

    def test_missing_vehicle_year_variant_without_assumption_returns_none(self) -> None:
        hydrated = [{"id": "s1", "url": "https://specs.example/1", "domain": "specs.example", "title": "Specs"}]
        md_bad = "| Crit | Sedan A | Sedan B |\n| :--- | :--- | :--- |\n| Weight | 1400 kg [1] | 1500 kg [1] |"
        art = build_comparison_table_artifact(
            answer_text=md_bad,
            hydrated_sources=hydrated,
            intent_analysis={"intent": "comparison", "slots": {"is_vehicle": True}, "assumptions": []},
        )
        self.assertIsNone(art)


if __name__ == "__main__":
    unittest.main()
