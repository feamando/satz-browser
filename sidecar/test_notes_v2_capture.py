#!/usr/bin/env python3
"""
P4 tests for Notes System v2 capture:
- Chat answer and source quote capture stored with origin, source_url, and captured_at
- HTML / script markup stripped cleanly from captured quotes
- Active-tab clipping requires explicit user_action=True and is_active_tab=True
- Non-http(s) URLs and background tabs are refused
- G1 challenge and login walls stop capture cleanly without creating a bogus note
- No background capture triggers
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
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


class TestNotesV2Capture(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="satz_test_notes_v2_capture_"))
        self.rt = SatzSidecarRuntime(
            sgs_root=SGS_ROOT,
            store_path=self.temp_dir / "planck_store.sqlite",
            evals_dir=self.temp_dir / "docs" / "evals",
        )
        self.rt.mail.pipeline.stop_worker()
        self.rt.passwords.create_profile("Capture User", "123456")
        self.rt._refresh_active_profile_brain()

        self.httpd = make_sidecar_server(
            self.rt,
            host="127.0.0.1",
            port=0,
            auth_token="test-capture-token",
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

    def _post_json(self, path: str, payload: dict) -> tuple[int, dict]:
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "X-Satz-Token": "test-capture-token",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as he:
            return he.code, json.loads(he.read().decode("utf-8"))

    def test_chat_and_selection_capture_persist_metadata_and_sanitize_html(self) -> None:
        status, body = self._post_json(
            "/notes/v2/capture",
            {
                "origin": "chat",
                "user_action": True,
                "title": "Battery Chemistry Summary",
                "source_url": "https://example.org/cells/lfp",
                "source_title": "<b>LFP Guide</b>",
                "quote": "LFP cells <script>alert(1)</script> last 3000+ cycles cleanly.",
                "tags": ["research"],
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        cap = body["capture"]
        self.assertEqual(cap["origin"], "chat")
        self.assertEqual(cap["source_url"], "https://example.org/cells/lfp")
        self.assertEqual(cap["source_title"], "LFP Guide")
        self.assertGreater(cap["captured_at"], 0)
        self.assertIn("LFP cells", cap["quote"])
        self.assertNotIn("<script>", cap["quote"])
        self.assertNotIn("alert(1)", cap["quote"])

        # Append a user-clipped selection into the same note via active-tab clip
        note_id = body["note"]["note_id"]
        status2, body2 = self._post_json(
            "/notes/v2/capture",
            {
                "origin": "tab",
                "note_id": note_id,
                "tab_id": "tab-active-1",
                "is_active_tab": True,
                "user_action": True,
                "source_url": "https://example.org/cells/lfp#thermal",
                "source_title": "LFP Guide",
                "selection_text": "Thermal runaway threshold exceeds 270C.",
                "article_text": "Ignored full article when selection exists.",
            },
        )
        self.assertEqual(status2, 200)
        reloaded = self.rt.notes.get_note_detail(note_id)
        self.assertIsNotNone(reloaded)
        self.assertEqual(len(reloaded["captures"]), 2)
        self.assertEqual(reloaded["captures"][1]["origin"], "selection")
        self.assertIn("270C", reloaded["captures"][1]["quote"])

        # Markdown file also round-trips cleanly
        md_path = self.rt.notes._resolve_note_path(Path(self.rt.brain.brain_dir), reloaded["md_rel_path"])
        md_text = md_path.read_text(encoding="utf-8")
        self.assertIn("Thermal runaway threshold exceeds 270C.", md_text)

    def test_active_tab_guards_and_g1_challenge_stop(self) -> None:
        # 1. Background/auto call without user_action=True is refused (403)
        st_no_user, body_no_user = self._post_json(
            "/notes/v2/capture",
            {
                "origin": "tab",
                "tab_id": "tab-1",
                "is_active_tab": True,
                "user_action": False,
                "source_url": "https://example.org/article",
                "article_text": "Background scrape attempt",
            },
        )
        self.assertEqual(st_no_user, 403)
        self.assertFalse(body_no_user["ok"])

        # 2. Non-active tab refused (403)
        st_bg_tab, _ = self._post_json(
            "/notes/v2/capture",
            {
                "origin": "tab",
                "tab_id": "tab-bg",
                "is_active_tab": False,
                "user_action": True,
                "source_url": "https://example.org/article",
                "article_text": "Inactive tab attempt",
            },
        )
        self.assertEqual(st_bg_tab, 403)

        # 3. Unsupported scheme refused (400)
        st_bad_scheme, _ = self._post_json(
            "/notes/v2/capture",
            {
                "origin": "tab",
                "tab_id": "tab-1",
                "is_active_tab": True,
                "user_action": True,
                "source_url": "file:///etc/passwd",
                "article_text": "root:x:0:0",
            },
        )
        self.assertEqual(st_bad_scheme, 400)

        # 4. G1 challenge / login wall stops cleanly (422) without creating a note
        notes_before = len(self.rt.notes.list_notes()["notes"])
        st_gate, body_gate = self._post_json(
            "/notes/v2/capture",
            {
                "origin": "tab",
                "tab_id": "tab-1",
                "is_active_tab": True,
                "user_action": True,
                "source_url": "https://example.org/protected",
                "source_title": "Just a moment...",
                "article_text": "Verify you are human before continuing",
            },
        )
        self.assertEqual(st_gate, 422)
        self.assertTrue(body_gate["blocked"])
        self.assertTrue(bool(body_gate["blocked_reason"]))
        notes_after = len(self.rt.notes.list_notes()["notes"])
        self.assertEqual(notes_before, notes_after)

        # 5. Calling ingest_page background indexing does NOT auto-create captures
        self.rt.ingest_page(
            "conv-auto",
            "src-auto",
            "https://example.org/auto",
            "Background Ingest",
            visible_text="Normal browser page ingest",
            capture_mode="dom",
        )
        self.assertEqual(len(self.rt.notes.list_notes()["notes"]), notes_before)


if __name__ == "__main__":
    unittest.main()
