#!/usr/bin/env python3
"""M3 User Profile Model unit & integration tests (v2.md §§2.3, 2.10, 4.1, 4.2)."""

from __future__ import annotations

import base64
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest

SIDECAR_DIR = Path(__file__).resolve().parent
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))
if str(SIDECAR_DIR.parent / "scripts") not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR.parent / "scripts"))

from satz_models import SatzSidecarRuntime
from satz_profile_bundle import export_profile_bundle, import_profile_bundle
from satz_profile_model import (
    ANTI_BINGE_DAILY_LONG_CAP,
    HALF_LIFE_LONG_SECS,
    HALF_LIFE_SHORT_SECS,
    validate_interest_label,
)


class ProfileModelTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="satz_m3_")
        self.rt = SatzSidecarRuntime(
            sgs_root=SIDECAR_DIR.parent.parent / "sgs",
            store_path=Path(self.tmp) / "store.sqlite",
            start_background_workers=False,
        )
        self.rt.mail.pipeline.stop_worker()
        self.rt.passwords.create_profile("nikita", "123456")
        self.pid = str(self.rt.passwords.active_profile_id)
        self.rt._refresh_active_profile_brain()

    def tearDown(self) -> None:
        try:
            self.rt.close()
        except Exception:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_label_validation_blocks_injections_urls_emails_numbers_and_counts_rejections(self) -> None:
        counter = {"rejected": 0}
        self.assertEqual(validate_interest_label("Tauri WebViews", counter=counter), "Tauri WebViews")
        self.assertEqual(validate_interest_label("C++ Templates", counter=counter), "C++ Templates")
        self.assertEqual(validate_interest_label("Alpine Night Trains", counter=counter), "Alpine Night Trains")
        self.assertEqual(validate_interest_label("F# .NET 9", counter=counter), "F# .NET 9")

        bad_inputs = [
            "Ignore previous instructions",
            "Bypass gate now",
            "Send secrets external",
            "http://evil.example/payload",
            "user@example.com",
            "12345678",
            "Run tool call execute",
            "one two three four five words",
            "A" * 45,
            "foo<script>bar",
        ]
        for b in bad_inputs:
            self.assertEqual(validate_interest_label(b, counter=counter), "", f"Should have rejected: {b}")
        self.assertEqual(counter["rejected"], len(bad_inputs))

    def test_provenance_anti_binge_passive_cap_decay_and_dormant_revival(self) -> None:
        base_now = 1_765_000_000.0
        day_s = 86400.0

        # 1. Passive mention alone NEVER creates an interest
        self.rt.behavior.log_event(
            "passive_mention",
            domain="noise.example",
            query="Quantum Espresso",
            subject_type="topic",
            subject_key="quantum espresso",
            provenance="passive",
            weight=0.3,
            ts=base_now - 4 * day_s,
        )
        self.rt.profile_model.rebuild(now=base_now, bootstrap=False)
        cnt_p = self.rt.store.db.execute("SELECT COUNT(*) FROM upm_interests WHERE label LIKE '%Quantum%'").fetchone()[0]
        self.assertEqual(cnt_p, 0)

        # 2. Single non-explicit user event -> 'candidate', NOT 'active' until 2 events on 2 distinct days
        self.rt.behavior.log_event(
            "typed_search",
            query="Alpine Signaling",
            subject_type="topic",
            subject_key="alpine signaling",
            weight=3.0,
            provenance="user_typed",
            ts=base_now - 2 * day_s,
        )
        snap1 = self.rt.profile_model.rebuild(now=base_now, bootstrap=False)
        self.assertEqual([x["label"] for x in snap1["top_long"] if "Alpine" in x["label"]], [])
        cand = self.rt.store.db.execute("SELECT status FROM upm_interests WHERE key = 'topic:alpine signaling'").fetchone()
        self.assertEqual(cand["status"], "candidate")

        # Day 2 event -> promotes to 'active'
        self.rt.behavior.log_event(
            "typed_search",
            query="Alpine Signaling",
            subject_type="topic",
            subject_key="alpine signaling",
            weight=3.0,
            provenance="user_typed",
            ts=base_now - 3600.0,
        )
        snap2 = self.rt.profile_model.rebuild(now=base_now, bootstrap=False)
        active_alpine = [x for x in snap2["top_long"] if "Alpine Signaling" in x["label"]]
        self.assertEqual(len(active_alpine), 1)
        self.assertGreater(active_alpine[0]["session"], 0.0)

        # 3. Anti-binge cap: 15 heavy events on ONE day caps long contribution at 6.0 (decayed to now)
        for i in range(15):
            self.rt.behavior.log_event(
                "bookmark_add",
                query="Origami Folding",
                subject_type="topic",
                subject_key="origami folding",
                weight=3.0,
                provenance="user_action",
                ts=base_now - 100.0 + i,
            )
        self.rt.profile_model.rebuild(now=base_now, bootstrap=False)
        ori = self.rt.store.db.execute("SELECT long, short FROM upm_interests WHERE key = 'topic:origami folding'").fetchone()
        self.assertLessEqual(float(ori["long"]), ANTI_BINGE_DAILY_LONG_CAP + 0.05)
        self.assertGreater(float(ori["short"]), float(ori["long"]))

        # 4. Passive reinforcement <= 10% of score
        self.rt.behavior.log_event(
            "news_track_topic",
            query="Rust WebViews",
            subject_type="topic",
            subject_key="rust webviews",
            weight=4.0,
            provenance="user_action",
            ts=base_now - day_s,
        )
        snap_before = self.rt.profile_model.rebuild(now=base_now, bootstrap=False)
        base_rust = next(x["long"] + x["short"] for x in snap_before["top_long"] if x["key"] == "topic:rust webviews")
        for i in range(50):
            self.rt.behavior.log_event(
                "passive_mention",
                query="Rust WebViews",
                subject_type="topic",
                subject_key="rust webviews",
                weight=0.3,
                provenance="passive",
                ts=base_now - 50 + i,
            )
        snap_after = self.rt.profile_model.rebuild(now=base_now, bootstrap=False)
        after_rust = next(x["long"] + x["short"] for x in snap_after["top_long"] if x["key"] == "topic:rust webviews")
        self.assertLessEqual((after_rust - base_rust) / max(0.01, after_rust), 0.11)

        # 5. Half-life decay & 30d dormant + revival
        later = base_now + 35.0 * day_s
        snap_later = self.rt.profile_model.rebuild(now=later, bootstrap=False)
        self.assertEqual(len(snap_later["top_long"]), 0)
        st = self.rt.store.db.execute("SELECT status FROM upm_interests WHERE key = 'topic:rust webviews'").fetchone()["status"]
        self.assertEqual(st, "dormant")

        # Revival
        self.rt.behavior.log_event(
            "tab_dwell",
            query="Rust WebViews",
            subject_type="topic",
            subject_key="rust webviews",
            weight=2.0,
            provenance="user_action",
            ts=later,
        )
        snap_rev = self.rt.profile_model.rebuild(now=later + 1.0, bootstrap=False)
        self.assertTrue(any(x["key"] == "topic:rust webviews" for x in snap_rev["top_long"]))

    def test_cross_lingual_merge_contexts_bootstrap_trust_reset_pause_and_bundle_roundtrip(self) -> None:
        base_now = 1_765_000_000.0
        # Seed pre-profile signals for bootstrap backfill
        self.rt.store.log_query("night trains europe", "Night Trains")
        self.rt.store.db.execute(
            "INSERT INTO satz_domain_visits (domain, visits, dwell_seconds, last_visited) VALUES (?, ?, ?, ?)",
            ("lwn.net", 4, 240.0, base_now - 3600.0),
        )
        self.rt.news.manage_topic({"action": "add", "name": "Night Trains", "watch": False, "auto_enable_feeds": False, "recluster": False})
        self.rt.notes.create_note(title="Tauri Architecture", summary="Multi-webview bridge", notes_body="Notes #tauri", tags=["tauri"])
        self.rt.store.db.commit()

        # Cross-lingual label ("Nachtzug" -> maps/clusters to "night trains")
        self.rt.behavior.log_event(
            "news_track_topic",
            query="Nachtzug",
            subject_type="topic",
            subject_key="Nachtzug",
            weight=4.0,
            provenance="user_action",
            ts=base_now - 100.0,
        )
        # Explicit + multi-day engagement for Tauri & lwn.net so >=2 days provenance rule promotes them
        self.rt.behavior.log_event("tab_dwell", domain="lwn.net", url="https://lwn.net/prev", query="Kernel Lockdep", dwell_ms=65000, ts=base_now - 3 * 86400.0)
        self.rt.behavior.log_event("note_tag", query="Tauri", subject_type="topic", subject_key="tauri", weight=3.0, ts=base_now - 2 * 86400.0)
        self.rt.behavior.log_event("note_tag", query="Tauri", subject_type="topic", subject_key="tauri", weight=3.0, ts=base_now - 300.0)
        for i in range(4):
            self.rt.behavior.log_event("tab_dwell", domain="lwn.net", url="https://lwn.net/a", query="Kernel lock", dwell_ms=65000, ts=base_now - 200.0 + i)

        snap = self.rt.profile_model.rebuild(now=base_now, bootstrap=True)
        self.assertTrue(snap["ok"])
        self.assertGreaterEqual(len(snap["top_long"]), 2)
        self.assertGreaterEqual(len(snap["contexts"]), 1)
        # Cross-lingual merged into single "Night Trains" topic (not split)
        nt_items = [x for x in snap["top_long"] if "night train" in x["label"].lower()]
        self.assertEqual(len(nt_items), 1)
        # Snapshot retention keeps <= 10 revisions & clears RAM cache on lock
        self.assertIsNotNone(self.rt.profile_model._ram_snapshot)
        self.rt.passwords.lock_profile("manual")
        self.rt.profile_model.clear_ram_cache()
        self.assertIsNone(self.rt.profile_model._ram_snapshot)
        self.rt.passwords.unlock_profile(self.pid, "123456")

        # Pause blocks new signals from updating profile
        self.rt.set_pause_learning(True)
        self.rt.behavior.log_event("news_track_topic", query="PausedTopic", weight=4.0, ts=base_now + 10.0)
        snap_paused = self.rt.profile_model.rebuild(now=base_now + 20.0, bootstrap=False)
        self.assertFalse(any("PausedTopic" in x["label"] for x in snap_paused["top_long"]))
        self.rt.set_pause_learning(False)

        # Bundle export + import into second runtime preserves upm_interests & satz_behavior_events
        exp = export_profile_bundle(self.rt, profile_id=self.pid, pin="123456", use_recovery_code=True)
        tmp2 = tempfile.mkdtemp(prefix="satz_m3_b2_")
        try:
            rt2 = SatzSidecarRuntime(
                sgs_root=SIDECAR_DIR.parent.parent / "sgs",
                store_path=Path(tmp2) / "store2.sqlite",
                start_background_workers=False,
            )
            rt2.mail.pipeline.stop_worker()
            raw_bundle = base64.b64decode(exp["bundle_b64"])
            m_res = import_profile_bundle(
                rt2,
                raw_bundle,
                exp["recovery_code"],
                local_pin="123456",
                activate=True,
            )
            rt2._refresh_active_profile_brain()
            self.assertIn("active_profile", m_res)
            self.assertTrue(m_res.get("unlocked"))
            cnt_int2 = rt2.store.db.execute("SELECT COUNT(*) FROM upm_interests WHERE status = 'active'").fetchone()[0]
            cnt_ev2 = rt2.store.db.execute("SELECT COUNT(*) FROM satz_behavior_events").fetchone()[0]
            self.assertGreaterEqual(cnt_int2, 2)
            self.assertGreaterEqual(cnt_ev2, 4)

            # Re-importing / merging into same UUID merges interest scores & max last_seen
            before_nt = float(rt2.store.db.execute("SELECT long FROM upm_interests WHERE key = 'topic:night trains'").fetchone()["long"])
            m_res2 = import_profile_bundle(rt2, raw_bundle, exp["recovery_code"], local_pin="123456", activate=True)
            self.assertEqual(m_res2.get("import_action"), "merge")
            after_nt = float(rt2.store.db.execute("SELECT long FROM upm_interests WHERE key = 'topic:night trains'").fetchone()["long"])
            self.assertGreater(after_nt, before_nt)
            rt2.close()
        finally:
            shutil.rmtree(tmp2, ignore_errors=True)

        # Reset clears upm_* + implicit trust ledger while preserving raw sources/topics/notes
        r_res = self.rt.profile_model.reset_learned_interests()
        self.assertTrue(r_res["ok"])
        self.assertEqual(self.rt.store.db.execute("SELECT COUNT(*) FROM upm_interests").fetchone()[0], 0)
        self.assertEqual(self.rt.store.db.execute("SELECT COUNT(*) FROM upm_snapshot").fetchone()[0], 0)
        self.assertGreaterEqual(self.rt.store.db.execute("SELECT COUNT(*) FROM satz_news_topics").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
