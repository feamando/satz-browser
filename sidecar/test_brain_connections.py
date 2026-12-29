#!/usr/bin/env python3
"""Brain Connections precision regression on the labelled synthetic fixture (v0.48 M8, plan v2 §2.5).

Uses the shipped Planck13 encoder; skipped when only the hash fallback is available. Recalibrate with
`scripts/calibrate_connections.py` when the encoder or the rules change.
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

SIDECAR_DIR = Path(__file__).resolve().parent
REPO_ROOT = SIDECAR_DIR.parent
SGS_ROOT = REPO_ROOT.parent / "sgs"
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))
if str(SGS_ROOT) not in sys.path:
    sys.path.insert(0, str(SGS_ROOT))

FIXTURE = SIDECAR_DIR / "fixtures" / "connections_fixture.json"


class TestBrainConnectionsPrecision(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from satz_models import SatzSidecarRuntime

        cls.temp_dir = Path(tempfile.mkdtemp(prefix="satz_test_connections_"))
        cls.rt = SatzSidecarRuntime(
            sgs_root=SGS_ROOT,
            store_path=cls.temp_dir / "planck_store.sqlite",
            evals_dir=cls.temp_dir / "docs" / "evals",
        )
        cls.rt.mail.pipeline.stop_worker()
        cls.rt.passwords.create_profile("Connections User", "123456")
        cls.rt._refresh_active_profile_brain()
        enc = cls.rt.brain._get_encoder()
        cls.semantic = enc is not None and "hash" not in type(enc).__name__.lower()
        from connections_fixture import load_fixture_notes

        cls.notes = load_fixture_notes()
        cls.ids: dict[str, str] = {}
        for n in cls.notes:
            created = cls.rt.notes.create_note(
                title=n["title"], kind="note", schema_version=2, tags=n["tags"], blocks=[{"type": "text", "text": n["text"]}]
            )
            cls.ids[n["id"]] = created["note_id"]

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.rt.close()
        except Exception:
            pass
        shutil.rmtree(cls.temp_dir, ignore_errors=True)

    def test_precision_and_no_links_to_noise_or_sensitive_notes(self) -> None:
        if not self.semantic:
            self.skipTest("Planck13 encoder not available (hash fallback)")
        group_of = {self.ids[n["id"]]: n["group"] for n in self.notes}
        tp = fp = forbidden = 0
        for n in self.notes:
            got = {r["note_id"] for r in self.rt.notes.get_connections(self.ids[n["id"]], limit=6)["related"]}
            if n["group"] in ("noise", "sensitive"):
                forbidden += len(got)
                continue
            for g in got:
                if group_of[g] in ("noise", "sensitive"):
                    forbidden += 1
                elif group_of[g] == n["group"]:
                    tp += 1
                else:
                    fp += 1
        precision = tp / max(1, tp + fp)
        print(f"\n[connections fixture] precision={precision:.3f} tp={tp} fp={fp} forbidden={forbidden}")
        self.assertEqual(forbidden, 0)
        self.assertGreaterEqual(precision, 0.9)
        self.assertGreaterEqual(tp, 20, "recall collapsed: rules too strict")


if __name__ == "__main__":
    unittest.main()
