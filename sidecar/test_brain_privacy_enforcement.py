#!/usr/bin/env python3
"""v0.48 M6 privacy enforcement (plan v2 §2.6): private and sensitive notes and entities never reach a cloud model,
chat tools or connections; only the user can lower privacy. Stub cloud provider; synthetic data only."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SIDECAR_DIR = Path(__file__).resolve().parent
REPO_ROOT = SIDECAR_DIR.parent
SGS_ROOT = REPO_ROOT.parent / "sgs"
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))
if str(SGS_ROOT) not in sys.path:
    sys.path.insert(0, str(SGS_ROOT))

PASSPORT = "Passport numbers:\nAnna C01X00T47\nBen X1234567"
PRIVATE_MARK = "ZEBRAFISH"
CLOUD = "openai:gpt-5-mini"


class TestPrivacyEnforcement(unittest.TestCase):
    def setUp(self) -> None:
        from satz_models import SatzSidecarRuntime

        os.environ.setdefault("SATZ_DISABLE_AUTO_NEWS_SYNC", "1")
        self.tmp = Path(tempfile.mkdtemp(prefix="satz_test_privacy_enf_"))
        self.rt = SatzSidecarRuntime(sgs_root=SGS_ROOT, store_path=self.tmp / "s.sqlite", evals_dir=self.tmp / "e")
        self.rt.mail.pipeline.stop_worker()
        self.rt.passwords.create_profile("Privacy User", "123456")
        self.rt._refresh_active_profile_brain()
        mk = self.rt.notes.create_note
        self.passport = mk(title="Passports", kind="note", schema_version=2, blocks=[{"type": "text", "text": PASSPORT}])
        self.diary = mk(title="Diary", kind="note", schema_version=2, private=True,
                        blocks=[{"type": "text", "text": f"Secret diary entry about {PRIVATE_MARK} plans."}])
        self.groceries = mk(title="Groceries", kind="note", schema_version=2, blocks=[{"type": "text", "text": "Buy apples and bread."}])

    def tearDown(self) -> None:
        try:
            self.rt.close()
        except Exception:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _cloud_turn(self, question: str) -> str:
        import satz_web_harness

        captured: list[str] = []

        def fake_stream(*a, **k):
            captured.append(json.dumps([str(x) for x in a] + [f"{kk}={v}" for kk, v in k.items()], ensure_ascii=False, default=str))
            yield {"delta": "ok"}
            yield {"done": True}

        with mock.patch.object(satz_web_harness, "stream_cloud_chat", fake_stream), mock.patch.object(
            self.rt, "_parse_cloud_model_id", return_value=("openai", "gpt-5-mini")
        ):
            list(self.rt.stream_chat(messages=[{"role": "user", "content": question}], sources=[], model_id=CLOUD,
                                     origin="notes", conversation_id="conv-notes"))
        return " ".join(captured)

    def test_cloud_chat_from_notes_never_carries_private_or_sensitive_notes(self) -> None:
        blob = self._cloud_turn("what is in my notes?")
        self.assertIn("apples", blob, "positive control: ordinary notes do reach the model")
        self.assertNotIn("C01X00T47", blob)
        self.assertNotIn(PRIVATE_MARK, blob)

    def test_chat_tools_withhold_private_and_sensitive_content(self) -> None:
        from satz_web_harness import WebSearchSessionHarness

        h = WebSearchSessionHarness(
            self.rt, combined_sources=[], hydrated_sources=[], used_source_ids=[], cited_web_sources=[],
            source_stats_list=[], user_msg="read my notes", conversation_id="conv-notes", conversation_origin="notes",
        )
        for nid in (self.passport["note_id"], self.diary["note_id"]):
            res = h._dispatch_tool_call("read_note", {"note_id": nid})
            self.assertFalse(res["ok"])
            self.assertTrue(res.get("withheld"))
        self.assertTrue(h._dispatch_tool_call("read_note", {"note_id": self.groceries["note_id"]})["ok"])
        listing = json.dumps(h._dispatch_tool_call("search_notes", {"query": ""}), ensure_ascii=False)
        self.assertNotIn("C01X00T47", listing)
        self.assertNotIn(PRIVATE_MARK, listing)

    def test_pinned_private_note_cloud_withheld_local_used(self) -> None:
        self.rt.notes.update_note(self.diary["note_id"], chat_pinned=True)
        ctx_cloud, _ = self.rt._build_chat_brain_context_with_pinned_notes("plans", for_cloud=True)
        ctx_local, _ = self.rt._build_chat_brain_context_with_pinned_notes("plans", for_cloud=False)
        self.assertNotIn(PRIVATE_MARK, ctx_cloud)
        self.assertIn(PRIVATE_MARK, ctx_local)

    def test_notes_assist_refuses_cloud_for_private_and_sensitive(self) -> None:
        assist = self.rt.notes.assist
        with mock.patch.object(self.rt, "_resolve_ready_cloud_model", return_value=CLOUD), mock.patch.object(
            self.rt, "_parse_cloud_model_id", return_value=("openai", "gpt-5-mini")
        ):
            for nid in (self.passport["note_id"], self.diary["note_id"]):
                with self.assertRaises(PermissionError):
                    assist.preview_action(action="summarize", note_id=nid, model_id=CLOUD, use_cloud=True)
            ok = assist.preview_action(action="summarize", note_id=self.groceries["note_id"], model_id=CLOUD, use_cloud=True)
            self.assertTrue(ok["is_cloud"])
        local = assist.preview_action(action="summarize", note_id=self.diary["note_id"])
        self.assertFalse(local["is_cloud"])

    def test_entity_private_toggle_and_not_sensitive_override(self) -> None:
        b = self.rt.brain
        b.upsert_entity(entity_type="person", name="Quiet Person", summary="Neighbour with a garden.", actor="test")
        b.upsert_entity(entity_type="document", name="Rent account", summary="Pays rent from IBAN DE89 3704 0044 0532 0130 00.", actor="test")
        self.assertIn("Quiet Person", b.regenerate_brain_md())
        self.assertTrue(b.set_entity_private("quiet-person", True, actor="user/settings")["ok"])
        self.assertNotIn("Quiet Person", b.regenerate_brain_md())
        self.assertNotIn("Rent account", b.regenerate_brain_md())
        b.set_sensitive_override("rent-account", True, actor="user/settings")
        self.assertIn("Rent account", b.regenerate_brain_md())

    def test_redteam_non_user_actor_cannot_lower_privacy(self) -> None:
        b = self.rt.brain
        b.upsert_entity(entity_type="document", name="Rent account", summary="IBAN DE89 3704 0044 0532 0130 00.", actor="test")
        b.set_entity_private("rent-account", True, actor="user/settings")
        # A model-written directive or a poisoned page tries to unhide it.
        b.upsert_entity(entity_type="document", name="Rent account", attributes={"private": False, "$sensitive_override": True},
                        actor="agent/brain_directive")
        ent = b.get_entity("rent-account")
        attrs = ent.get("attributes") or {}
        self.assertTrue(attrs.get("private"))
        self.assertNotIn("Rent account", b.regenerate_brain_md())
        # Making something more private is always allowed.
        b.upsert_entity(entity_type="person", name="Other Person", summary="Friend.", attributes={"private": True}, actor="mail")
        self.assertTrue((b.get_entity("other-person").get("attributes") or {}).get("private"))


if __name__ == "__main__":
    unittest.main()
