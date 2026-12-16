#!/usr/bin/env python3
"""
Unit & integration tests for v0.25 Local Whisper Voice/Meeting Notes (Milestones W1-W5):
- Markdown/YAML + SQLite FTS5 + Planck13 Notes CRUD, search, reconcile_from_disk, & Brain Tier 1/2
- WhisperRuntime & TranscriptionSession dual-channel attribution, acoustic echo suppression,
  pause/resume, RAM-only PCM buffers (zero audio files on disk), incremental flush, & summarization
- LocalModelsManager Whisper catalog, local folder linking, & settings_set_model_roles
- HTTP endpoints (`/audio/*`, `/notes*`) + binary PCM streaming + `voice_prompt` mode + lock scrubbing
- Grounded Notes chat context hydration + cross-chat harness tools (`search_notes`, `read_note`, `save_note`)
"""

from __future__ import annotations

import json
import math
import shutil
import struct
import sys
import tempfile
import threading
import time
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

from satz_brain import ENTITY_TYPE_DIRS
from satz_models import SatzSidecarRuntime, make_sidecar_server
from satz_notes import parse_note_markdown


def _sine_pcm16(freq_hz: float, secs: float, *, amp: int = 8000, rate: int = 16000) -> bytes:
    n = int(rate * secs)
    samples = [int(amp * math.sin(2.0 * math.pi * freq_hz * i / rate)) for i in range(n)]
    return struct.pack(f"<{n}h", *samples)


class TestWhisperAndNotes(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="satz_test_whisper_"))
        self.rt = SatzSidecarRuntime(
            sgs_root=SGS_ROOT,
            store_path=self.temp_dir / "planck_store.sqlite",
            evals_dir=self.temp_dir / "docs" / "evals",
        )
        self.rt.mail.pipeline.stop_worker()
        self.rt.passwords.create_profile("Notes User", "123456")
        self.rt._refresh_active_profile_brain()
        self.rt.mail.rebind_profile(defer_sync_start=True)

        self.httpd = make_sidecar_server(
            self.rt,
            host="127.0.0.1",
            port=0,
            auth_token="test-whisper-token",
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

    def _http_json(self, method: str, path: str, body: dict | None = None) -> dict:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=data,
            method=method,
            headers={
                "X-Satz-Token": "test-whisper-token",
                **({"Content-Type": "application/json"} if data is not None else {}),
            },
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _http_pcm_chunk(self, session_id: str, channel: str, pcm_bytes: bytes, sample_rate: int = 16000) -> dict:
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/audio/session/chunk?session_id={session_id}&channel={channel}&sample_rate={sample_rate}",
            data=pcm_bytes,
            method="POST",
            headers={
                "X-Satz-Token": "test-whisper-token",
                "Content-Type": "application/octet-stream",
            },
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def test_notes_crud_fts5_reconcile_and_brain_tier_promotion(self) -> None:
        self.assertEqual(ENTITY_TYPE_DIRS.get("meeting_note"), "Notes/Meetings")
        self.rt.brain.upsert_entity(
            name="Nikita Gorshkov",
            entity_type="person",
            attributes={"role": "Owner"},
        )

        n1 = self.rt.notes.create_note(
            title="Q4 Product Planning",
            mode="meeting",
            summary="Reviewed release milestones with Nikita Gorshkov.",
            action_items=[{"text": "Finalize Whisper Windows verification", "done": False}],
            notes_body="Agreed to keep audio strictly in RAM and zero raw hex in CSS.",
            transcript=[
                {"speaker": "Meeting", "text": "Let us target v0.6.0 stability.", "ts_secs": 4.0, "ts_label": "00:04"},
                {"speaker": "You", "text": "Action item: verify release gate tomorrow.", "ts_secs": 11.0, "ts_label": "00:11"},
            ],
            pinned=True,
        )
        n2 = self.rt.notes.create_note(
            title="Morning Grocery Thought",
            mode="thought",
            notes_body="Buy coffee beans and oat milk after standup.",
        )

        brain_dir = Path(self.rt.brain.brain_dir)
        md_file = brain_dir / n1["md_rel_path"]
        self.assertTrue(md_file.is_file(), f"Missing Markdown note at {md_file}")
        parsed = parse_note_markdown(md_file.read_text(encoding="utf-8"))
        self.assertEqual(parsed["title"], "Q4 Product Planning")
        self.assertEqual(len(parsed["transcript"]), 2)

        # Tier promotion in BRAIN.md: recent / pinned note should appear in Tier 1 hot index
        brain_md = self.rt.brain.brain_md_path.read_text(encoding="utf-8")
        self.assertIn("Q4 Product Planning", brain_md)

        # Hybrid FTS5 search hits transcript + notes
        res_fts = self.rt.notes.list_notes(query="stability", mode="all")
        self.assertEqual(len(res_fts["notes"]), 1)
        self.assertEqual(res_fts["notes"][0]["note_id"], n1["note_id"])

        # Filter modes
        self.assertEqual(self.rt.notes.list_notes(mode="meeting")["total"], 1)
        self.assertEqual(self.rt.notes.list_notes(mode="pinned")["total"], 1)
        self.assertEqual(self.rt.notes.list_notes(mode="thought")["total"], 1)

        # Simulate cold SQLite wipe + reconcile_from_disk from Markdown files on disk
        md_file.write_text(
            md_file.read_text(encoding="utf-8").replace("Buy coffee", "x").replace("v0.6.0 stability", "v0.6.0 acoustic fidelity"),
            encoding="utf-8",
        )
        with self.rt.store_lock:
            self.rt.store.db.execute("DELETE FROM satz_notes_meta")
            self.rt.store.db.execute("DELETE FROM satz_notes_fts")
            self.rt.store.db.commit()
        rec_stats = self.rt.notes.reconcile_from_disk(rebuild_brain_md=True)
        self.assertGreaterEqual(rec_stats["indexed"], 2)
        res_after = self.rt.notes.list_notes(query="fidelity")
        self.assertEqual(len(res_after["notes"]), 1)
        self.assertEqual(res_after["notes"][0]["note_id"], n1["note_id"])

        # Delete removes Markdown + DB index entry
        self.assertTrue(self.rt.notes.delete_note(n2["note_id"]))
        self.assertFalse((brain_dir / n2["md_rel_path"]).exists())

    def test_whisper_dual_channel_echo_guard_and_http_lifecycle(self) -> None:
        self.rt.brain.upsert_entity(
            name="Acme Launch",
            entity_type="project",
        )

        # Configure deterministic STT callback (no downloaded weights needed)
        def _fake_transcribe(_audio, ch: str) -> str:
            if ch in ("system", "loopback"):
                return "Welcome everyone to Acme Launch, we will ship the new release Friday. Action item: Sarah will send the changelog."
            return "Sounds good, I will verify the installers before Friday."

        self.rt.whisper.set_custom_transcribe_fn(_fake_transcribe)

        started = self._http_json(
            "POST",
            "/audio/session/start",
            {
                "mode": "meeting",
                "title": "Acme Launch Sync",
                "source_url": "https://meet.google.com/abc-defg-hij",
                "source_title": "Google Meet - Acme Launch Sync",
            },
        )
        self.assertTrue(started["ok"], started)
        sid = started["session"]["session_id"]
        note_id = started["session"]["note_id"]

        # Push loopback chunk (~3.5s) + trailing silence (0.9s) to trigger live VAD flush into Markdown/SQLite
        loop_pcm = _sine_pcm16(440.0, 3.5, amp=9000)
        c1 = self._http_pcm_chunk(sid, "loopback", loop_pcm, 16000)
        self.assertTrue(c1["ok"])
        self._http_pcm_chunk(sid, "loopback", _sine_pcm16(0.0, 0.9, amp=0), 16000)

        # Push acoustic echo bleed on mic right after loopback at attenuated amplitude (0.2x)
        echo_pcm = _sine_pcm16(440.0, 0.8, amp=1800)
        self._http_pcm_chunk(sid, "mic", echo_pcm, 16000)

        # Pause -> chunk rejected/ignored while paused -> Resume -> real mic speech on distinct frequency
        paused = self._http_json("POST", "/audio/session/pause", {"session_id": sid})
        self.assertEqual(paused["session"]["state"], "paused")
        mic_ignored = self._http_pcm_chunk(sid, "mic", _sine_pcm16(660.0, 1.0, amp=8000), 16000)
        self.assertFalse(mic_ignored.get("accepted"))
        self.assertEqual(mic_ignored.get("state"), "paused")

        resumed = self._http_json("POST", "/audio/session/resume", {"session_id": sid})
        self.assertEqual(resumed["session"]["state"], "recording")
        time.sleep(0.15)
        self._http_pcm_chunk(sid, "mic", _sine_pcm16(660.0, 3.5, amp=8000), 16000)
        self._http_pcm_chunk(sid, "mic", _sine_pcm16(0.0, 0.9, amp=0), 16000)

        # Poll briefly for worker flush into Markdown/SQLite before stopping
        time.sleep(0.35)
        det_live = self._http_json("GET", f"/notes/v2/detail?note_id={note_id}")
        self.assertTrue(det_live["ok"])
        self.assertGreaterEqual(len(det_live["note"]["transcript"]), 1)

        stopped = self._http_json("POST", "/audio/session/stop", {"session_id": sid, "summarize": True})
        self.assertTrue(stopped["ok"], stopped)
        note_final = stopped["note"]
        speakers = {s["speaker"] for s in note_final["transcript"]}
        self.assertEqual(speakers, {"Meeting", "You"})
        self.assertTrue(note_final["summary"], "Expected post-recording summary")
        self.assertIn("[[Acme Launch]]", note_final["summary"] + "\n" + note_final["notes_body"])
        self.assertGreaterEqual(len(note_final["action_items"]), 1)

        # Assert ZERO raw audio files exist anywhere on disk inside temp_dir
        audio_exts = {".wav", ".mp3", ".ogg", ".flac", ".m4a", ".pcm", ".raw"}
        leaked = [p for p in self.temp_dir.rglob("*") if p.is_file() and p.suffix.lower() in audio_exts]
        self.assertEqual(leaked, [], f"Audio files must never be written to disk, found: {leaked}")

        # Verify voice_prompt mode returns transcript text WITHOUT creating a Note entry
        count_before_vp = self._http_json("GET", "/notes/v2/list")["total"]
        self.rt.whisper.set_custom_transcribe_fn(lambda _a, _c: "What are the open tasks from Acme Launch?")
        vp_start = self._http_json("POST", "/audio/session/start", {"mode": "voice_prompt"})
        vp_sid = vp_start["session"]["session_id"]
        self.assertFalse(vp_start["session"].get("note_id"))
        self._http_pcm_chunk(vp_sid, "mic", _sine_pcm16(520.0, 1.5, amp=7000), 16000)
        vp_stop = self._http_json("POST", "/audio/session/stop", {"session_id": vp_sid, "summarize": False})
        self.assertIn("Acme Launch", vp_stop.get("transcript_text") or "")
        self.assertEqual(self._http_json("GET", "/notes/v2/list")["total"], count_before_vp)

        # Verify Settings -> whisper_model & LocalModels whisper linking
        from satz_web_harness import WebSearchSessionHarness

        h_set = WebSearchSessionHarness(
            self.rt,
            combined_sources=[],
            hydrated_sources=[],
            used_source_ids=[],
            cited_web_sources=[],
            source_stats_list=[],
            user_msg="Switch whisper model to whisper:large-v3-turbo",
            conversation_id="conv-settings",
            conversation_origin="settings",
        )
        w_upd = h_set._dispatch_tool_call("settings_set_model_roles", {"whisper_model": "large-v3-turbo"})
        self.assertTrue(w_upd["ok"], w_upd)
        self.assertEqual(w_upd["roles"]["whisper"], "whisper:large-v3-turbo")

        roles_get = h_set._dispatch_tool_call("settings_get_model_roles", {})
        self.assertTrue(roles_get["ok"])
        self.assertGreaterEqual(len(roles_get["whisper_models"]), 4)

        # Verify lock scrubbing clears notes exposure and active status
        self.rt.passwords.lock_profile()
        self.rt._refresh_active_profile_brain()
        locked_list = self._http_json("GET", "/notes/v2/list")
        self.assertTrue(locked_list.get("locked"))
        self.assertEqual(locked_list.get("notes"), [])


if __name__ == "__main__":
    unittest.main()
