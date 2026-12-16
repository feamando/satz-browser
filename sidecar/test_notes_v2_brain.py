#!/usr/bin/env python3
"""
P8 tests for Notes System v2 Brain integration:
- Backlinks from [[...]] ("Linked from") including out-of-order note creation
- Semantic/lexical "Related" notes excluding self and existing backlinks
- Save chat answer as note via /notes/v2/capture
- Pin note as chat context (`chat_pinned=True`) surfacing into Brain/chat prompt citations & unpinning
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

SIDECAR_DIR = Path(__file__).resolve().parent
REPO_ROOT = SIDECAR_DIR.parent
SGS_ROOT = REPO_ROOT.parent / "sgs"
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))
if str(SGS_ROOT) not in sys.path:
    sys.path.insert(0, str(SGS_ROOT))

from satz_models import SatzSidecarRuntime, make_sidecar_server


class TestNotesV2Brain(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="satz_test_notes_v2_brain_"))
        self.rt = SatzSidecarRuntime(
            sgs_root=SGS_ROOT,
            store_path=self.temp_dir / "planck_store.sqlite",
            evals_dir=self.temp_dir / "docs" / "evals",
        )
        self.rt.mail.pipeline.stop_worker()
        self.rt.passwords.create_profile("Brain User", "123456")
        self.rt._refresh_active_profile_brain()

        self.httpd = make_sidecar_server(
            self.rt,
            host="127.0.0.1",
            port=0,
            auth_token="test-brain-token",
        )
        self.port = self.httpd.server_address[1]
        self.srv_thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.srv_thread.start()

    def tearDown(self) -> None:
        try:
            self.httpd.shutdown()
            self.httpd.server_close()
        except Exception:
            pass
        try:
            self.rt.close()
        except Exception:
            pass
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _get_json(self, path: str) -> dict:
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            headers={"X-Satz-Token": "test-brain-token"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _post_json(self, path: str, payload: dict) -> dict:
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "X-Satz-Token": "test-brain-token",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def test_backlinks_related_chat_capture_and_pin_to_chat(self) -> None:
        # 1. Create A referencing [[Target Architecture]] BEFORE Target Architecture exists
        note_a = self.rt.notes.create_note(
            title="Kickoff Memo",
            kind="meeting",
            tags=["architecture"],
            schema_version=2,
            blocks=[
                {
                    "type": "text",
                    "text": "See [[Target Architecture]] for telemetry bus decisions and thermal sensors.",
                }
            ],
        )
        # 2. Create Target Architecture -> out-of-order backlink from A resolves cleanly!
        note_b = self.rt.notes.create_note(
            title="Target Architecture",
            kind="note",
            tags=["architecture", "telemetry"],
            schema_version=2,
            blocks=[
                {
                    "type": "text",
                    "text": "Telemetry bus samples thermal sensors and voltage rails at 10Hz.",
                }
            ],
        )
        # 3. Create unlinked note C with strong topic/tag overlap for "Related"
        note_c = self.rt.notes.create_note(
            title="Thermal Sensor Calibration",
            kind="note",
            tags=["telemetry"],
            schema_version=2,
            blocks=[
                {
                    "type": "text",
                    "text": "Calibrating thermal sensors on voltage rails across alpine field units.",
                }
            ],
        )

        conn_res = self._get_json(f"/notes/v2/connections?id={note_b['note_id']}")
        self.assertTrue(conn_res["ok"])
        backlink_ids = {b["note_id"] for b in conn_res["backlinks"]}
        related_ids = {r["note_id"] for r in conn_res["related"]}
        self.assertIn(note_a["note_id"], backlink_ids)
        self.assertIn(note_c["note_id"], related_ids)
        self.assertNotIn(note_b["note_id"], related_ids)
        self.assertNotIn(note_a["note_id"], related_ids)

        # 4. Save chat answer as note
        cap_res = self._post_json(
            "/notes/v2/capture",
            {
                "origin": "chat",
                "user_action": True,
                "title": "Pinned Decision Summary",
                "quote": "Always enforce redirect validation and strip EXIF metadata.",
                "source_url": "https://docs.example.org/security",
            },
        )
        self.assertTrue(cap_res["ok"])
        saved_note_id = cap_res["note"]["note_id"]

        # 5. Pin note to chat -> surfaces in chat Brain context + unpin removes it
        pin_res = self._post_json(
            "/notes/v2/save",
            {"note_id": saved_note_id, "chat_pinned": True},
        )
        self.assertTrue(pin_res["ok"])
        self.assertTrue(pin_res["note"]["chat_pinned"])

        ctx, brain_sources = self.rt._build_chat_brain_context_with_pinned_notes("What security rules apply?")
        self.assertIn("Pinned Decision Summary", ctx)
        self.assertIn("strip EXIF metadata", ctx)
        self.assertTrue(any(bs.get("chat_pinned") is True for bs in brain_sources))

        unpin_res = self._post_json(
            "/notes/v2/save",
            {"note_id": saved_note_id, "chat_pinned": False},
        )
        self.assertFalse(unpin_res["note"]["chat_pinned"])
        ctx2, brain_sources2 = self.rt._build_chat_brain_context_with_pinned_notes("What security rules apply?")
        self.assertFalse(any(bs.get("chat_pinned") is True for bs in brain_sources2))
        self.assertNotIn("PINNED NOTES IN CHAT CONTEXT", ctx2)


if __name__ == "__main__":
    unittest.main()
