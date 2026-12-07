"""Tests for M1 chat intent classification, slot extraction, clarify state, and stream_chat hook."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("SATZ_MEMORY_KEYRING", "1")
os.environ.setdefault("SATZ_DISABLE_AUTO_NEWS_SYNC", "1")

SIDECAR_DIR = Path(__file__).resolve().parent
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from satz_models import SatzSidecarRuntime  # noqa: E402
from satz_tools.chat_intent import (  # noqa: E402
    analyze_turn_intent,
    build_clarify_card_payload,
    dismiss_source_domain,
    get_dismissed_domains,
)


class TestChatIntentM1(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="satz_intent_")
        self._dir = Path(self._tmp.name)
        self.rt = SatzSidecarRuntime(
            sgs_root=self._dir / "no_sgs",
            store_path=self._dir / "store.sqlite",
        )

    def tearDown(self) -> None:
        self.rt.close()
        self._tmp.cleanup()

    def test_worked_examples_a_through_e(self) -> None:
        db = self.rt.store.db

        # A: broad hats ask -> ask <= 2 clarifying questions + Just show me
        a1 = analyze_turn_intent(
            "Find me some good hats on the internet that I would want to get",
            db=db,
            conversation_id="conv-a",
        )
        self.assertEqual(a1["intent"], "shopping")
        self.assertEqual(a1["readiness"], "ask")
        self.assertEqual(a1["noun"], "hats")
        self.assertGreaterEqual(len(a1["questions"]), 1)
        self.assertLessEqual(len(a1["questions"]), 2)
        self.assertEqual(a1["just_show_me_label"], "Just show me")
        self.assertFalse(a1["used_model_classifier"])

        # Reply to A clarifies slots and reaches ready
        a2 = analyze_turn_intent("beanie, black, unisex", db=db, conversation_id="conv-a")
        self.assertEqual(a2["intent"], "shopping")
        self.assertEqual(a2["readiness"], "ready")
        self.assertEqual(a2["clarify_outcome"], "answered")
        self.assertEqual(a2["slots"].get("color"), "black")
        self.assertEqual(a2["slots"].get("style_or_use"), "beanie")
        self.assertIn("hats", a2["search_query"].lower())
        self.assertIn("black", a2["search_query"].lower())

        # B: "Black hats, size M, under 60 EUR" -> ready immediately with slots
        b = analyze_turn_intent(
            "Black hats, size M, under 60 EUR",
            db=db,
            conversation_id="conv-b",
        )
        self.assertEqual(b["intent"], "shopping")
        self.assertEqual(b["readiness"], "ready")
        self.assertEqual(b["slots"].get("color"), "black")
        self.assertEqual(b["slots"].get("size"), "M")
        self.assertEqual(b["slots"].get("budget_amount"), 60.0)
        self.assertEqual(b["slots"].get("budget_currency"), "EUR")
        self.assertEqual(b["questions"], [])

        # C: factual question -> answer, ready
        c = analyze_turn_intent(
            "What is the population of Lyon?",
            db=db,
            conversation_id="conv-c",
        )
        self.assertEqual(c["intent"], "answer")
        self.assertEqual(c["readiness"], "ready")

        # D: "Compare two cars" -> ask entities (with year & variant) & criteria
        d1 = analyze_turn_intent("Compare two cars", db=db, conversation_id="conv-d")
        self.assertEqual(d1["intent"], "comparison")
        self.assertEqual(d1["readiness"], "ask")
        self.assertLessEqual(len(d1["questions"]), 2)
        self.assertTrue(any("year" in q["prompt"].lower() for q in d1["questions"]))

        # Named vehicles without year/variant still trigger vehicle year+variant clarify once
        d_no_year = analyze_turn_intent(
            "Compare compact sedan vs compact hatchback",
            db=db,
            conversation_id="conv-d2",
        )
        self.assertEqual(d_no_year["intent"], "comparison")
        self.assertEqual(d_no_year["readiness"], "ask")

        # Vehicle with year + variant -> ready
        d_full = analyze_turn_intent(
            "Compare 2024 compact sedan hybrid vs 2024 compact hatchback ev",
            db=db,
            conversation_id="conv-d3",
        )
        self.assertEqual(d_full["intent"], "comparison")
        self.assertEqual(d_full["readiness"], "ready")

        # E: "Where can I buy hiking boots near me" -> ask location -> "Just show me" -> ready_with_assumptions
        e1 = analyze_turn_intent(
            "Where can I buy hiking boots near me",
            db=db,
            conversation_id="conv-e",
        )
        self.assertEqual(e1["intent"], "locate")
        self.assertEqual(e1["readiness"], "ask")
        e2 = analyze_turn_intent("Just show me", db=db, conversation_id="conv-e")
        self.assertEqual(e2["intent"], "locate")
        self.assertEqual(e2["readiness"], "ready_with_assumptions")
        self.assertEqual(e2["clarify_outcome"], "just_show_me")
        self.assertIn("no_location_distance_unknown", e2["assumptions"])

    def test_three_unrelated_synthetic_domains_and_ambiguous_model_hook(self) -> None:
        db = self.rt.store.db

        # Synthetic domain 1: camping lanterns
        s1 = analyze_turn_intent("Looking for camping lanterns", db=db, conversation_id="syn-1")
        self.assertEqual(s1["intent"], "shopping")
        self.assertEqual(s1["readiness"], "ask")
        s1_ready = analyze_turn_intent(
            "waterproof rechargeable camping lantern under $45",
            db=db,
            conversation_id="syn-1b",
        )
        self.assertEqual(s1_ready["intent"], "shopping")
        self.assertEqual(s1_ready["readiness"], "ready")
        self.assertEqual(s1_ready["slots"].get("budget_currency"), "USD")
        self.assertEqual(s1_ready["slots"].get("budget_amount"), 45.0)

        # Synthetic domain 2: bicycle repair locate with explicit city -> ready
        s2 = analyze_turn_intent(
            "Where can I fix a flat bicycle tire in Utrecht",
            db=db,
            conversation_id="syn-2",
        )
        self.assertEqual(s2["intent"], "locate")
        self.assertEqual(s2["readiness"], "ready")
        self.assertEqual(s2["slots"].get("location"), "Utrecht")

        # Synthetic domain 3: non-vehicle comparison -> ready
        s3 = analyze_turn_intent(
            "Compare titanium pots vs cast iron skillets for weight and durability",
            db=db,
            conversation_id="syn-3",
        )
        self.assertEqual(s3["intent"], "comparison")
        self.assertEqual(s3["readiness"], "ready")
        self.assertEqual(s3["slots"].get("entities"), ["titanium pots", "cast iron skillets"])

        # Ambiguous turn invokes optional classifier callback only on low confidence
        calls: list[str] = []
        amb = analyze_turn_intent(
            "weekend gear ideas",
            db=db,
            conversation_id="syn-amb",
            model_classifier_fn=lambda q: (calls.append(q) or "shopping"),
        )
        self.assertEqual(len(calls), 1)
        self.assertTrue(amb["used_model_classifier"])
        self.assertEqual(amb["intent"], "shopping")

    def test_dismiss_source_domain_and_stream_chat_clarify_shortcircuit(self) -> None:
        db = self.rt.store.db
        dismiss_source_domain(db, "conv-dim", "www.bad-site.example")
        self.assertEqual(get_dismissed_domains(db, "conv-dim"), ["bad-site.example"])

        # Verify clarify card builds cleanly and stream_chat returns clarify_card before answer pipeline
        events = list(
            self.rt.stream_chat(
                [{"role": "user", "content": "Find me some good hats on the internet that I would want to get"}],
                sources=[],
                web_enabled=True,
                conversation_id="conv-stream-clarify",
            )
        )
        done = events[-1]
        self.assertTrue(done.get("done"))
        cards = done.get("ui_cards") or []
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["kind"], "clarify_card")
        self.assertEqual(cards[0]["data"]["just_show_me_label"], "Just show me")
        self.assertLessEqual(len(cards[0]["data"]["questions"]), 2)

        # Build helper smoke
        built = build_clarify_card_payload(
            {"intent": "shopping", "noun": "hats", "questions": [], "slots": {}, "original_query": "hats"},
            card_id="c-1",
        )
        self.assertEqual(built["kind"], "clarify_card")


if __name__ == "__main__":
    unittest.main()
