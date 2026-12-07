"""Unit tests for M3 answer_sources artifact builder and citation verification."""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

SIDECAR_DIR = Path(__file__).resolve().parent
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from satz_models import check_citations  # noqa: E402
from satz_tools.answer_artifacts import build_answer_sources_artifact  # noqa: E402


class TestAnswerArtifactsM3(unittest.TestCase):
    def test_word_budget_verified_citations_and_uncited_marked_not_verified(self) -> None:
        hydrated = [
            {
                "id": "src-1",
                "url": "https://demographics.example/lyon",
                "domain": "demographics.example",
                "title": "Lyon Population Data",
                "capture_mode": "fetch",
                "text": "The city of Lyon has a population of 522,250 residents according to the census.",
                "snippet": "Official municipal census report for Lyon.",
            }
        ]
        answer = (
            "Lyon has a city population of 522,250 residents [1]. "
            "It was also founded on a Tuesday by time travelers."
        )
        cite_res = check_citations(answer, hydrated)
        art = build_answer_sources_artifact(
            answer_text=answer,
            hydrated_sources=hydrated,
            cite_res=cite_res,
            query="What is the population of Lyon?",
        )
        self.assertIsNotNone(art)
        assert art is not None
        self.assertEqual(art["type"], "answer_sources")
        data = art["data"]
        self.assertIn("[1]", data["summary"])
        self.assertIn("not verified", data["summary"].lower())
        self.assertEqual(len(data["unverified_claims"]), 1)
        self.assertEqual(len(data["sources"]), 1)
        self.assertTrue(data["sources"][0]["was_read"])
        self.assertEqual(data["sources"][0]["url"], "https://demographics.example/lyon")

    def test_respects_120_word_limit(self) -> None:
        hydrated = [
            {
                "id": "s1",
                "url": "https://notes.example/long",
                "domain": "notes.example",
                "title": "Notes",
                "text": "Details word " * 200,
                "capture_mode": "fetch",
            }
        ]
        long_ans = " ".join(["Detail"] * 180) + " [1]."
        art = build_answer_sources_artifact(
            answer_text=long_ans,
            hydrated_sources=hydrated,
            cite_res={"annotated_text": long_ans, "citation_check": []},
            query="Long query",
        )
        assert art is not None
        words = art["data"]["summary"].split()
        self.assertLessEqual(len(words), 122)


if __name__ == "__main__":
    unittest.main()
