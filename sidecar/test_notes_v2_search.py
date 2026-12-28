#!/usr/bin/env python3
"""
P5 tests for Notes System v2 unified search, organization & 10,000-note scale benchmark:
- Single unified query returns filtered hits across notes, transcripts, links, captures, assets, tags, and Brain
- Tags, pinning, and bulk actions (add_tag, remove_tag, pin, set_kind, soft_delete + 10s undo)
- 10,000 synthetic notes benchmark runs under 300 ms per query
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
import time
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
from satz_notes import init_notes_tables


class TestNotesV2Search(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="satz_test_notes_v2_search_"))
        self.rt = SatzSidecarRuntime(
            sgs_root=SGS_ROOT,
            store_path=self.temp_dir / "planck_store.sqlite",
            evals_dir=self.temp_dir / "docs" / "evals",
        )
        self.rt.mail.pipeline.stop_worker()
        self.rt.passwords.create_profile("Search User", "123456")
        self.rt._refresh_active_profile_brain()

        self.httpd = make_sidecar_server(
            self.rt,
            host="127.0.0.1",
            port=0,
            auth_token="test-search-token",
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
            headers={"X-Satz-Token": "test-search-token"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _post_json(self, path: str, payload: dict) -> dict:
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "X-Satz-Token": "test-search-token",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def test_unified_search_all_entity_types_and_bulk_undo(self) -> None:
        # Brain standalone entity (not a note) matching term "solargrid"
        self.rt.brain.upsert_entity(
            entity_type="project",
            name="Project Solargrid",
            summary="Microgrid inverter telemetry architecture for alpine cabins",
            content="Inverter firmware notes for solargrid controllers.",
        )

        n1 = self.rt.notes.create_note(
            title="Solargrid Spec",
            kind="meeting",
            tags=["energy", "solargrid"],
            schema_version=2,
            blocks=[
                {"type": "text", "text": "Reviewing inverter telemetry limits for solargrid."},
                {
                    "type": "link",
                    "link_id": "lnk-s1",
                    "url": "https://docs.example.org/solargrid-spec",
                    "title": "Solargrid API Reference",
                    "site_name": "Example Docs",
                    "snapshot_text": "Telemetry endpoint returns inverter voltage.",
                    "status": "ok",
                },
                {
                    "type": "capture",
                    "capture_id": "cap-s1",
                    "origin": "chat",
                    "source_url": "https://chat.local/solargrid",
                    "source_title": "Design Chat",
                    "quote": "Peak output capped at 4.8kW for solargrid nodes.",
                },
                {
                    "type": "asset",
                    "asset_id": "ast-s1",
                    "rel_path": "Notes/assets/n1/solargrid-wiring.png",
                    "original_name": "solargrid-wiring.png",
                    "alt": "Solargrid wiring schematic",
                    "mime": "image/png",
                },
            ],
            transcript=[
                {"ts_secs": 12.0, "ts_label": "00:12", "speaker": "You", "text": "Verify solargrid battery cutoff."}
            ],
        )
        n2 = self.rt.notes.create_note(
            title="Weekly Groceries",
            kind="note",
            tags=["home"],
            schema_version=2,
            blocks=[{"type": "text", "text": "Buy oats and espresso beans."}],
        )

        # Unified HTTP query across all 7 types
        res = self._get_json("/notes/v2/search?q=solargrid")
        self.assertTrue(res["ok"])
        hit_types = {h["hit_type"] for h in res["hits"]}
        self.assertEqual(
            hit_types,
            {"note", "transcript", "link", "capture", "asset", "tag", "brain"},
        )

        # Type filter returns only matching type
        link_only = self._get_json("/notes/v2/search?q=solargrid&types=link")
        self.assertEqual({h["hit_type"] for h in link_only["hits"]}, {"link"})

        # Bulk actions: tag + pin + kind + soft_delete + 10s undo
        self._post_json(
            "/notes/v2/bulk",
            {"note_ids": [n1["note_id"], n2["note_id"]], "action": "add_tag", "value": "urgent"},
        )
        self._post_json("/notes/v2/bulk", {"note_ids": [n2["note_id"]], "action": "pin"})
        d2 = self.rt.notes.get_note_detail(n2["note_id"])
        self.assertIn("urgent", d2["tags"])
        self.assertTrue(d2["pinned"])

        del_res = self._post_json(
            "/notes/v2/bulk",
            {"note_ids": [n2["note_id"]], "action": "soft_delete"},
        )
        self.assertEqual(del_res["affected_ids"], [n2["note_id"]])
        after_del = self._get_json("/notes/v2/search?q=groceries")
        self.assertEqual(len(after_del["notes"]), 0)

        undo_res = self._post_json("/notes/v2/undo-delete", {"note_ids": [n2["note_id"]]})
        self.assertEqual(undo_res["restored_ids"], [n2["note_id"]])
        after_undo = self._get_json("/notes/v2/search?q=groceries")
        self.assertEqual(len(after_undo["notes"]), 1)

    def test_benchmark_10000_notes_under_300ms(self) -> None:
        now = time.time()
        with self.rt.store_lock:
            db = self.rt.store.db
            init_notes_tables(db)
            meta_rows = []
            fts_rows = []
            for idx in range(10000):
                nid = f"note-bench-{idx:05d}"
                slug = f"bench-{idx:05d}"
                is_needle = idx in (1337, 4242, 8888)
                title = (
                    f"Quantum Battery Milestone {idx}"
                    if is_needle
                    else f"Engineering Log Entry {idx} Weekly Operations"
                )
                body = (
                    f"Contains quantum_battery_needle specification revision {idx} for solid state separator."
                    if is_needle
                    else f"Routine sprint status update number {idx} discussing builds and deploy checklists."
                )
                tags = ["quantum", "priority"] if is_needle else [f"sprint{idx % 20}"]
                kind = "meeting" if idx % 3 == 0 else ("voice" if idx % 5 == 0 else "note")
                mode = "meeting" if kind == "meeting" else ("thought" if kind == "voice" else "manual")
                meta_rows.append(
                    (
                        nid,
                        slug,
                        "meeting_note" if mode == "meeting" else "note",
                        mode,
                        kind,
                        2,
                        json.dumps(tags),
                        title,
                        f"Notes/{slug}.md",
                        f"Summary {idx}",
                        "[]",
                        "",
                        "",
                        "",
                        0.0,
                        18,
                        1 if idx == 4242 else 0,
                        0,
                        0.0,
                        now - idx,
                        now - idx,
                    )
                )
                fts_rows.append(
                    (
                        nid,
                        title,
                        f"Summary {idx}",
                        "",
                        body,
                        f"Transcript line quantum_battery_needle {idx}" if idx == 4242 else "",
                        " ".join(tags),
                        "Solid State Paper" if idx == 1337 else "",
                        "Separator snapshot quantum_battery_needle" if idx == 1337 else "",
                        "Quoted quantum_battery_needle limit" if idx == 8888 else "",
                        "separator-scan.png" if idx == 1337 else "",
                    )
                )
            db.executemany(
                """
                INSERT INTO satz_notes_meta (
                    note_id, slug, entity_type, mode, kind, schema_version, tags_json,
                    title, md_rel_path, summary, action_items_json, source_url, source_title,
                    conversation_id, duration_secs, word_count, pinned, chat_pinned, deleted_at,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                meta_rows,
            )
            db.executemany(
                """
                INSERT INTO satz_notes_fts (
                    note_id, title, summary, action_items, notes_body, transcript_body,
                    tags, link_titles, link_snapshots, capture_quotes, asset_names
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                fts_rows,
            )
            db.commit()

        # Warm the shared Planck13 encoder first. It loads lazily on the first semantic query (torch import,
        # weight init, checkpoint hash: about 1.5 s), and the app loads it in the background at startup.
        # Without this the needle timing measured model loading whenever no earlier test in the process had
        # loaded the encoder, so the result depended on test order (0.7.12 release gate).
        brain = getattr(self.rt, "brain", None)
        if brain is not None and hasattr(brain, "_get_encoder"):
            brain._get_encoder()

        # Run multiple realistic queries across the 10,000 notes and measure latency
        timings_ms: dict[str, float] = {}

        t0 = time.perf_counter()
        browse = self.rt.notes.unified_search(query="", limit=40)
        timings_ms["browse_empty"] = round((time.perf_counter() - t0) * 1000.0, 2)
        self.assertEqual(browse["counts"]["all"], 10000)

        t1 = time.perf_counter()
        needle = self.rt.notes.unified_search(query="quantum_battery_needle", limit=40)
        timings_ms["needle_unified"] = round((time.perf_counter() - t1) * 1000.0, 2)
        matched_ids = {n["note_id"] for n in needle["notes"]}
        self.assertTrue({"note-bench-01337", "note-bench-04242", "note-bench-08888"}.issubset(matched_ids))

        t2 = time.perf_counter()
        common = self.rt.notes.unified_search(query="sprint checklist", kind="meeting", limit=40)
        timings_ms["common_filtered"] = round((time.perf_counter() - t2) * 1000.0, 2)
        self.assertGreater(len(common["notes"]), 0)

        t3 = time.perf_counter()
        tagged = self.rt.notes.unified_search(query="#quantum", limit=40)
        timings_ms["tag_lookup"] = round((time.perf_counter() - t3) * 1000.0, 2)
        self.assertEqual(len(tagged["notes"]), 3)

        print(f"\n[P5 benchmark] 10,000-note search timings (ms): {json.dumps(timings_ms)}")
        budget_ms = 1000.0 if (os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS")) else 300.0
        for label, ms in timings_ms.items():
            self.assertLess(ms, budget_ms, f"{label} took {ms} ms (>= {budget_ms} ms)")


if __name__ == "__main__":
    unittest.main()
