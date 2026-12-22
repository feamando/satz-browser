#!/usr/bin/env python3
"""
P1 unit & migration tests for Notes System v2 data model & Markdown round-trip:
- Additive migrations on a copy of a pre-v2 (v0.25) profile database and Markdown files
- Lossless Markdown round-trip across every block type
- Reconcile from disk after external Markdown edits (tags, backlinks, links, captures, tasks)
- Hourly version snapshots (1/hour cap, 20 max retained, restore)
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path

SIDECAR_DIR = Path(__file__).resolve().parent
REPO_ROOT = SIDECAR_DIR.parent
SGS_ROOT = REPO_ROOT.parent / "sgs"
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))
if str(SGS_ROOT) not in sys.path:
    sys.path.insert(0, str(SGS_ROOT))

from satz_models import SatzSidecarRuntime
from satz_notes import (
    MAX_NOTE_VERSIONS,
    extract_inline_tags,
    extract_wiki_links,
    init_notes_tables,
    parse_note_markdown,
    render_note_markdown,
)


class TestNotesV2Model(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="satz_test_notes_v2_model_"))
        self.rt = SatzSidecarRuntime(
            sgs_root=SGS_ROOT,
            store_path=self.temp_dir / "planck_store.sqlite",
            evals_dir=self.temp_dir / "docs" / "evals",
        )
        self.rt.mail.pipeline.stop_worker()
        self.rt.passwords.create_profile("Notes V2 User", "123456")
        self.rt._refresh_active_profile_brain()

    def tearDown(self) -> None:
        try:
            self.rt.close()
        except Exception:
            pass
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_additive_migration_from_v025_profile_copy(self) -> None:
        # Build a separate legacy v0.25 SQLite + Markdown profile and migrate it additively.
        legacy_dir = self.temp_dir / "legacy_profile"
        legacy_dir.mkdir(parents=True, exist_ok=True)
        legacy_db_path = legacy_dir / "planck_store.sqlite"
        conn = sqlite3.connect(str(legacy_db_path))
        conn.row_factory = sqlite3.Row
        conn.executescript(
            """
            CREATE TABLE satz_notes_meta (
                note_id TEXT PRIMARY KEY,
                slug TEXT UNIQUE NOT NULL,
                entity_type TEXT NOT NULL DEFAULT 'note',
                mode TEXT NOT NULL DEFAULT 'manual',
                title TEXT NOT NULL,
                md_rel_path TEXT NOT NULL,
                summary TEXT DEFAULT '',
                action_items_json TEXT DEFAULT '[]',
                source_url TEXT DEFAULT '',
                source_title TEXT DEFAULT '',
                conversation_id TEXT DEFAULT '',
                duration_secs REAL DEFAULT 0.0,
                word_count INTEGER DEFAULT 0,
                pinned INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );
            CREATE VIRTUAL TABLE satz_notes_fts USING fts5(
                note_id UNINDEXED,
                title,
                summary,
                action_items,
                notes_body,
                transcript_body
            );
            INSERT INTO satz_notes_meta (
                note_id, slug, entity_type, mode, title, md_rel_path, summary,
                action_items_json, duration_secs, word_count, pinned, created_at, updated_at
            ) VALUES (
                'note-legacy01', '2026-12-07-legacy-sync', 'meeting_note', 'meeting',
                'Legacy Sync', 'Notes/Meetings/2026-12-07-legacy-sync.md',
                'Discussed v0.25 audio buffering.', '[{"text":"Keep RAM only","done":false}]',
                125.0, 42, 1, 1765110000.0, 1765110500.0
            );
            INSERT INTO satz_notes_fts (
                note_id, title, summary, action_items, notes_body, transcript_body
            ) VALUES (
                'note-legacy01', 'Legacy Sync', 'Discussed v0.25 audio buffering.',
                'Keep RAM only', 'Existing markdown note body.', '[You] Audio stays local.'
            );
            """
        )
        conn.commit()

        # Run v2 additive migration
        init_notes_tables(conn)

        cols = {r[1] for r in conn.execute("PRAGMA table_info(satz_notes_meta)").fetchall()}
        self.assertTrue({"tags_json", "kind", "schema_version", "deleted_at", "chat_pinned"}.issubset(cols))
        fts_cols = {r[1] for r in conn.execute("PRAGMA table_info(satz_notes_fts)").fetchall()}
        self.assertTrue({"link_titles", "link_snapshots", "capture_quotes", "asset_names", "tags"}.issubset(fts_cols))

        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'view')").fetchall()
        }
        for tbl in (
            "satz_notes_links",
            "satz_notes_captures",
            "satz_notes_assets",
            "satz_notes_backlinks",
            "satz_notes_versions",
        ):
            self.assertIn(tbl, tables)

        migrated_row = dict(conn.execute("SELECT * FROM satz_notes_meta WHERE note_id = 'note-legacy01'").fetchone())
        self.assertEqual(migrated_row["kind"], "meeting")
        self.assertEqual(migrated_row["schema_version"], 1)
        self.assertEqual(migrated_row["tags_json"], "[]")

        fts_hit = conn.execute(
            "SELECT note_id FROM satz_notes_fts WHERE satz_notes_fts MATCH 'buffering'"
        ).fetchall()
        self.assertEqual([r[0] for r in fts_hit], ["note-legacy01"])
        conn.close()

        # Also verify an existing v0.25 note created in runtime opens and saves unchanged
        legacy_rt_note = self.rt.notes.create_note(
            title="Existing V1 Note",
            mode="manual",
            summary="Classic summary",
            action_items=[{"text": "Check migration", "done": False}],
            notes_body="Plain body text from v0.25.",
        )
        det = self.rt.notes.get_note_detail(legacy_rt_note["note_id"])
        self.assertIsNotNone(det)
        self.assertEqual(det["notes_body"], "Plain body text from v0.25.")
        saved = self.rt.notes.update_note(legacy_rt_note["note_id"], notes_body="Plain body text from v0.25, edited.")
        self.assertEqual(saved["notes_body"], "Plain body text from v0.25, edited.")
        self.assertEqual(self.rt.notes.list_notes(query="edited")["total"], 1)

    def test_markdown_roundtrip_all_block_types(self) -> None:
        now = 1797355800.0
        blocks = [
            {"type": "summary", "text": "Concise summary of architecture and links."},
            {
                "type": "text",
                "text": "Opening paragraph referencing [[Design System v2]] with #architecture and #notes-v2.",
            },
            {
                "type": "link",
                "link_id": "lnk-111122223333",
                "url": "https://sqlite.org/fts5.html",
                "canonical_url": "https://sqlite.org/fts5.html",
                "site": "sqlite.org",
                "title": "SQLite FTS5 Extension",
                "description": "Full-text search documentation",
                "image_rel_path": "",
                "status": "ready",
            },
            {
                "type": "asset",
                "asset_id": "ast-111122223333",
                "rel_path": "Notes/assets/note-rt01/diagram.png",
                "original_name": "diagram.png",
                "mime": "image/png",
                "bytes": 2048,
                "sha256": "deadbeef",
                "alt": "Notes layout diagram",
                "thumb_rel_path": "Notes/assets/note-rt01/diagram_thumb.png",
            },
            {
                "type": "asset",
                "asset_id": "ast-444455556666",
                "rel_path": "Notes/assets/note-rt01/spec.pdf",
                "original_name": "spec.pdf",
                "mime": "application/pdf",
                "bytes": 4096,
                "sha256": "cafebabe",
                "alt": "Spec PDF",
                "thumb_rel_path": "",
            },
            {
                "type": "capture",
                "capture_id": "cap-111122223333",
                "source_url": "https://example.org/article",
                "source_title": "Article Title",
                "quote": "Visible article text captured on user action.",
                "captured_at": now,
                "origin": "tab",
            },
            {
                "type": "generated",
                "block_id": "gen-111122223333",
                "action": "summarize",
                "model": "gemma-4-e4b",
                "source": "note",
                "created_at": now,
                "kept": True,
                "content": "Generated bullet summary line.",
            },
            {"type": "table", "markdown": "| Item | Owner |\n| --- | --- |\n| SSRF guard | Sidecar |"},
            {"type": "divider"},
            {"type": "action_item", "text": "Verify redirect block", "done": False, "due": "2026-12-20"},
            {
                "type": "transcript",
                "segments": [
                    {"ts_secs": 12.0, "ts_label": "00:12", "speaker": "You", "text": "Let us ship P1 cleanly."}
                ],
            },
        ]
        note_in = {
            "note_id": "note-rt01",
            "slug": "roundtrip-note",
            "mode": "manual",
            "kind": "note",
            "schema_version": 2,
            "tags": ["architecture", "notes-v2"],
            "title": "Roundtrip All Blocks",
            "summary": "Concise summary of architecture and links.",
            "action_items": [{"text": "Verify redirect block", "done": False, "due": "2026-12-20"}],
            "notes_body": "Opening paragraph referencing [[Design System v2]] with #architecture and #notes-v2.",
            "transcript": [{"ts_secs": 12.0, "ts_label": "00:12", "speaker": "You", "text": "Let us ship P1 cleanly."}],
            "blocks": blocks,
            "md_rel_path": "Notes/2026-12-15-roundtrip-note.md",
            "pinned": True,
            "chat_pinned": True,
            "created_at": now,
            "updated_at": now,
        }
        md_text = render_note_markdown(note_in)
        parsed = parse_note_markdown(md_text)

        self.assertEqual(parsed["title"], "Roundtrip All Blocks")
        self.assertEqual(parsed["schema_version"], 2)
        self.assertTrue(parsed["pinned"])
        self.assertTrue(parsed["chat_pinned"])
        self.assertEqual(parsed["tags"], ["architecture", "notes-v2"])
        self.assertEqual(parsed["wiki_links"], ["Design System v2"])
        self.assertEqual([b["type"] for b in parsed["blocks"]], [b["type"] for b in blocks])
        self.assertEqual(len(parsed["links"]), 1)
        self.assertEqual(parsed["links"][0]["site"], "sqlite.org")
        self.assertEqual(len(parsed["assets"]), 2)
        self.assertEqual(parsed["assets"][0]["rel_path"], "Notes/assets/note-rt01/diagram.png")
        self.assertEqual(len(parsed["captures"]), 1)
        self.assertEqual(parsed["captures"][0]["origin"], "tab")
        self.assertEqual(len(parsed["generated_blocks"]), 1)
        self.assertEqual(parsed["generated_blocks"][0]["model"], "gemma-4-e4b")
        self.assertEqual(parsed["action_items"][0]["due"], "2026-12-20")
        self.assertEqual(len(parsed["transcript"]), 1)

        # Second round-trip preserves exact Markdown
        md_text_2 = render_note_markdown(
            {
                **note_in,
                "blocks": parsed["blocks"],
                "action_items": parsed["action_items"],
                "transcript": parsed["transcript"],
            }
        )
        self.assertEqual(md_text, md_text_2)

    def test_reconcile_external_markdown_edit_and_version_history(self) -> None:
        target = self.rt.notes.create_note(
            title="Target Architecture",
            notes_body="Target note body.",
        )
        src = self.rt.notes.create_note(
            title="External Edit Source",
            kind="note",
            schema_version=2,
            blocks=[{"type": "text", "text": "Initial paragraph."}],
        )
        brain_dir = Path(self.rt.brain.brain_dir)
        md_path = brain_dir / src["md_rel_path"]
        raw = md_path.read_text(encoding="utf-8")
        edited = raw.replace(
            "Initial paragraph.",
            "Edited externally with [[Target Architecture]] and #external-tag.\n\n- [x] Done externally",
        )
        md_path.write_text(edited, encoding="utf-8")

        stats = self.rt.notes.reconcile_from_disk(rebuild_brain_md=True)
        self.assertGreaterEqual(stats["indexed"], 2)

        refreshed = self.rt.notes.get_note_detail(src["note_id"])
        self.assertIsNotNone(refreshed)
        self.assertIn("external-tag", refreshed["tags"])
        self.assertIn("Target Architecture", refreshed["wiki_links"])
        self.assertTrue(any(a["done"] and "Done externally" in a["text"] for a in refreshed["action_items"]))
        self.assertEqual(self.rt.notes.list_notes(tag="external-tag")["total"], 1)

        with self.rt.store_lock:
            bl_rows = self.rt.store.db.execute(
                "SELECT * FROM satz_notes_backlinks WHERE from_note_id = ? AND to_note_id = ?",
                (src["note_id"], target["note_id"]),
            ).fetchall()
            self.assertEqual(len(bl_rows), 1)

        # Version history: hourly throttling & 20-snapshot cap
        # First update within the same hour does NOT create an extra automatic snapshot
        self.rt.notes.update_note(src["note_id"], notes_body="Quick edit within same hour.")
        self.assertEqual(len(self.rt.notes.list_versions(src["note_id"])), 1)

        # Force 22 snapshots to verify MAX_NOTE_VERSIONS = 20 cap
        for idx in range(22):
            self.rt.notes.update_note(src["note_id"], notes_body=f"Snapshot body {idx}", force_version=True)
        versions = self.rt.notes.list_versions(src["note_id"])
        self.assertEqual(len(versions), MAX_NOTE_VERSIONS)

        # Restore an older version
        oldest_ver = versions[-1]
        restored = self.rt.notes.restore_version(src["note_id"], oldest_ver["version_id"])
        self.assertIn("Snapshot body", restored["notes_body"])

    def test_v038_shared_tag_and_wikilink_parity(self) -> None:
        parity_path = REPO_ROOT / "scripts" / "fixtures" / "notes_editor" / "parity_tags_wikilinks.json"
        shapes_path = REPO_ROOT / "scripts" / "fixtures" / "notes_editor" / "satz_shapes.json"
        parity_cases = json.loads(parity_path.read_text(encoding="utf-8"))
        shape_cases = json.loads(shapes_path.read_text(encoding="utf-8"))

        for pc in parity_cases:
            self.assertEqual(extract_inline_tags(pc["text"]), pc["tags"], msg=pc["id"])
            self.assertEqual(extract_wiki_links(pc["text"]), pc["wiki_links"], msg=pc["id"])

        for sc in shape_cases:
            self.assertEqual(extract_inline_tags(sc["notes_body"]), sc["body_inline_tags"], msg=sc["id"])
            self.assertEqual(extract_wiki_links(sc["notes_body"]), sc["body_wiki_links"], msg=sc["id"])

    def test_v038_editor_shaped_markdown_save_reload_roundtrip(self) -> None:
        editor_bodies = [
            "## Approach Plan\n\nFocus on **wet granite** and _light packs_ with [[Gear Checklist]] #alpine #gear.",
            "Intro section.\n\n| Item | Grams |\n| :--- | ---: |\n| Poles | 310 |\n| Stove | 85 |\n\n---\n\nCheck [[Stove Specs]] #packing.",
            "```markdown\n# Fake Heading\n## Notes\n---\n- [ ] Not a section break\n```\n\nActual prose after fence #code-fence [[Code Ref]].",
            "- [ ] Confirm hut [[Hut Portal]]\n- [x] Buy tickets #rail\n\n> Weather alert remains active.",
        ]
        for idx, body in enumerate(editor_bodies):
            created = self.rt.notes.create_note(
                title=f"Editor Roundtrip {idx}",
                mode="manual",
                kind="note",
                schema_version=2,
                blocks=[{"type": "text", "text": body}],
                notes_body=body,
            )
            reloaded = self.rt.notes.get_note_detail(created["note_id"])
            self.assertIsNotNone(reloaded)
            self.assertEqual(reloaded["notes_body"], body, msg=f"Body mismatch for fixture {idx}")
            self.assertEqual(reloaded["tags"], extract_inline_tags(body))
            self.assertEqual(reloaded["wiki_links"], extract_wiki_links(body))

            edited_body = body + "\n\nAppended paragraph #extra-tag [[Extra Link]]."
            updated = self.rt.notes.update_note(
                created["note_id"],
                blocks=[{"type": "text", "text": edited_body}],
                notes_body=edited_body,
            )
            reloaded_2 = self.rt.notes.get_note_detail(updated["note_id"])
            self.assertIsNotNone(reloaded_2)
            self.assertEqual(reloaded_2["notes_body"], edited_body)


if __name__ == "__main__":
    unittest.main()
