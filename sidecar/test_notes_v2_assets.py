#!/usr/bin/env python3
"""
P3 tests for Notes System v2 media attachments:
- Type spoofing refused (EXE/PDF/HTML disguised under allowed extensions or disallowed extensions)
- Size limit refused (>25 MB per file and >500 MB cumulative profile cap)
- EXIF & GPS location metadata stripped on import (original and thumbnail)
- Unicode filenames stored safely under `<profile>/brain/Notes/assets/<note-id>/`
- Assets and thumbnails deleted cleanly when the parent note is deleted
"""

from __future__ import annotations

import base64
import io
import json
import shutil
import struct
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from PIL import Image

SIDECAR_DIR = Path(__file__).resolve().parent
REPO_ROOT = SIDECAR_DIR.parent
SGS_ROOT = REPO_ROOT.parent / "sgs"
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))
if str(SGS_ROOT) not in sys.path:
    sys.path.insert(0, str(SGS_ROOT))

from satz_models import SatzSidecarRuntime, make_sidecar_server
from satz_notes_assets import AssetValidationError, MAX_ASSET_BYTES, MAX_PROFILE_ASSETS_BYTES


def _jpeg_with_gps_exif() -> bytes:
    img = Image.new("RGB", (64, 48), (120, 90, 160))
    exif = Image.Exif()
    # Standard EXIF Make (271) + Software (305) + GPSInfo pointer / DateTime (306)
    exif[271] = "TestPhone"
    exif[305] = "SecretLocationApp"
    exif[306] = "2026:12:15 10:20:30"
    # GPS IFD (0x8825)
    exif[34853] = {1: "N", 2: (47.0, 22.0, 0.0), 3: "E", 4: (8.0, 32.0, 0.0)}
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes())
    return buf.getvalue()


class TestNotesV2Assets(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="satz_test_notes_v2_assets_"))
        self.rt = SatzSidecarRuntime(
            sgs_root=SGS_ROOT,
            store_path=self.temp_dir / "planck_store.sqlite",
            evals_dir=self.temp_dir / "docs" / "evals",
        )
        self.rt.mail.pipeline.stop_worker()
        self.rt.passwords.create_profile("Assets User", "123456")
        self.rt._refresh_active_profile_brain()

        self.httpd = make_sidecar_server(
            self.rt,
            host="127.0.0.1",
            port=0,
            auth_token="test-assets-token",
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

    def test_spoofing_and_size_limits_refused(self) -> None:
        note = self.rt.notes.create_note(title="Assets Guard", kind="note", schema_version=2)
        nid = note["note_id"]

        spoofs = [
            ("malware.png", b"MZ\x90\x00\x03\x00\x00\x00"),
            ("doc_as_img.jpg", b"%PDF-1.7\n1 0 obj"),
            ("script.txt", b"<script>alert(1)</script>"),
            ("page.html", b"<html><body>hi</body></html>"),
            ("archive.zip", b"PK\x03\x04\x14\x00\x00\x00"),
            ("elf.bin", b"\x7fELF\x02\x01\x01\x00"),
        ]
        for fname, payload in spoofs:
            with self.assertRaises(AssetValidationError, msg=f"Should refuse {fname}"):
                self.rt.notes.assets.import_asset(note_id=nid, filename=fname, raw_bytes=payload)

        # > 25 MB per file refused
        oversize = b"a" * (MAX_ASSET_BYTES + 1)
        with self.assertRaises(AssetValidationError):
            self.rt.notes.assets.import_asset(note_id=nid, filename="oversize.txt", raw_bytes=oversize)

        # > 500 MB cumulative profile cap refused
        with mock.patch.object(
            self.rt.notes.assets,
            "get_usage_locked",
            return_value={"total_bytes": MAX_PROFILE_ASSETS_BYTES - 10, "limit_bytes": MAX_PROFILE_ASSETS_BYTES, "count": 20},
        ):
            with self.assertRaises(AssetValidationError):
                self.rt.notes.assets.import_asset(note_id=nid, filename="small.txt", raw_bytes=b"hello world 12345")

    def test_exif_stripped_unicode_names_http_serve_and_delete_with_note(self) -> None:
        note = self.rt.notes.create_note(title="Media Note", kind="note", schema_version=2)
        nid = note["note_id"]
        brain_dir = Path(self.rt.brain.brain_dir)

        raw_jpg = _jpeg_with_gps_exif()
        with Image.open(io.BytesIO(raw_jpg)) as orig_im:
            self.assertGreater(len(orig_im.getexif()), 0, "Fixture JPEG must contain EXIF before import")

        unicode_name = "résumé-日本語-📷.jpg"
        b64 = base64.b64encode(raw_jpg).decode("ascii")
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/notes/v2/assets/import",
            data=json.dumps({"note_id": nid, "filename": unicode_name, "data_b64": b64, "alt": "Mountain trip"}).encode("utf-8"),
            method="POST",
            headers={"X-Satz-Token": "test-assets-token", "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            imp_res = json.loads(resp.read().decode("utf-8"))
        self.assertTrue(imp_res["ok"], imp_res)
        asset = imp_res["asset"]
        self.assertEqual(asset["mime"], "image/jpeg")
        self.assertIn("Notes/assets/" + nid + "/", asset["rel_path"])
        self.assertTrue(asset["thumb_rel_path"])

        stored_abs = brain_dir / asset["rel_path"]
        thumb_abs = brain_dir / asset["thumb_rel_path"]
        self.assertTrue(stored_abs.is_file())
        self.assertTrue(thumb_abs.is_file())

        # Verify EXIF/GPS completely stripped from stored asset AND thumbnail
        with Image.open(stored_abs) as cleaned_im:
            self.assertEqual(len(cleaned_im.getexif()), 0)
            self.assertNotIn("exif", cleaned_im.info)
        with Image.open(thumb_abs) as thumb_im:
            self.assertEqual(len(thumb_im.getexif()), 0)

        # Also import a PDF with unicode name
        pdf_res = self.rt.notes.assets.import_asset(
            note_id=nid,
            filename="Заметка_тест.pdf",
            raw_bytes=b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n",
        )
        self.assertTrue(pdf_res["ok"])
        self.assertEqual(pdf_res["asset"]["mime"], "application/pdf")

        # Serve thumbnail over HTTP with sandbox CSP + attachment headers
        file_req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/notes/v2/assets/file?note_id={nid}&asset_id={asset['asset_id']}&thumb=1",
            headers={"X-Satz-Token": "test-assets-token"},
        )
        with urllib.request.urlopen(file_req, timeout=10) as fresp:
            self.assertEqual(fresp.headers.get("Content-Type"), "image/jpeg")
            self.assertEqual(fresp.headers.get("Content-Disposition"), "attachment")
            self.assertEqual(fresp.headers.get("Content-Security-Policy"), "default-src 'none'; sandbox")
            self.assertEqual(fresp.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertGreater(len(fresp.read()), 50)

        # Path resolution refuses root-level Notes dir, drive prefixes, and traversal
        for bad_rel in ("Notes", "Notes/", "../Notes", "D:foo.md", "Notes\\..\\outside.md"):
            with self.assertRaises(ValueError):
                self.rt.notes._resolve_note_path(brain_dir, bad_rel)

        # Empty / traversal note_id guards never remove the top-level Notes/assets root
        other = self.rt.notes.create_note(title="Keep Media", kind="note", schema_version=2)
        kept_res = self.rt.notes.assets.import_asset(
            note_id=other["note_id"],
            filename="keep.png",
            raw_bytes=self._sample_valid_png(),
        )
        self.assertTrue(kept_res["ok"])
        kept_dir = brain_dir / "Notes" / "assets" / other["note_id"]
        for bad_id in ("", ".", "..", "../Notes", "a..b", "a/b"):
            self.rt.notes.assets.delete_note_asset_files(brain_dir, bad_id)
        self.assertTrue(kept_dir.is_dir())

        # Deleting the note deletes all per-note asset files and SQLite rows
        asset_folder = brain_dir / "Notes" / "assets" / nid
        self.assertTrue(asset_folder.is_dir())
        self.assertTrue(self.rt.notes.delete_note(nid))
        self.assertFalse(asset_folder.exists())
        with self.rt.store_lock:
            rem = self.rt.store.db.execute("SELECT COUNT(*) FROM satz_notes_assets WHERE note_id = ?", (nid,)).fetchone()[0]
            self.assertEqual(rem, 0)

    def _sample_valid_png(self) -> bytes:
        buf = io.BytesIO()
        Image.new("RGB", (8, 8), (60, 70, 90)).save(buf, format="PNG")
        return buf.getvalue()


if __name__ == "__main__":
    unittest.main()
