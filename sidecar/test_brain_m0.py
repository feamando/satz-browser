#!/usr/bin/env python3
"""v0.48 M0 tests (plan dev/plans/v0.48-brain-graph-store/v2.md): lock-wait instrumentation and the store-lock
guard, the non-loading encoder accessor, Brain Connections thresholds, and sensitive-note exclusions.

All data is synthetic. Passport tokens and the IBAN are documented test values, never real personal data.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import threading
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

import satz_lock_metrics as lm  # noqa: E402
from satz_notes import connection_score, connection_tokens  # noqa: E402

PASSPORT_NOTE = "Passport numbers for the trip:\nAnna C01X00T47\nBen X1234567\nCarl L898902C3"
PASSPORT_DIGITS = ("C01X00T47", "X1234567", "L898902C3")


class TestLockMetrics(unittest.TestCase):
    def setUp(self) -> None:
        self.stats = lm.LockStats()

    def test_route_label_hides_ids_slugs_and_queries(self) -> None:
        self.assertEqual(lm.route_label("get", "/notes/v2/connections?id=note-abc123"), "GET /notes/v2")
        self.assertEqual(lm.route_label("GET", "/brain/Ivan-Petrov-7f3a"), "GET /brain/:id")
        self.assertEqual(lm.route_label("POST", "/notes/note-1a2b3c4d"), "POST /notes/:id")
        self.assertEqual(lm.route_label("GET", "/health"), "GET /health")

    def test_reentrant_outermost_wait_and_hold_are_recorded(self) -> None:
        lock = lm.InstrumentedRLock("test_lock", stats=self.stats)
        with lm.lock_label("job_a"):
            with lock:
                with lock:
                    self.assertTrue(lock._is_owned())
                self.assertTrue(lock._is_owned())
        self.assertFalse(lock._is_owned())
        snap = self.stats.snapshot()
        rows = [r for r in snap["keys"] if r["label"] == "job_a"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["count"], 1, "re-entrant acquires must count once")

    def test_waiter_sees_holder_label_and_window_drains(self) -> None:
        lock = lm.InstrumentedRLock("test_lock", stats=self.stats)
        held = threading.Event()
        release = threading.Event()

        def holder() -> None:
            with lm.lock_label("slow_job"):
                with lock:
                    held.set()
                    release.wait(2.0)

        t = threading.Thread(target=holder)
        t.start()
        held.wait(2.0)
        threading.Timer(0.12, release.set).start()
        with lm.lock_label("GET /notes"):
            with lock:
                pass
        t.join(2.0)
        snap = self.stats.snapshot()
        notes_row = next(r for r in snap["keys"] if r["label"] == "GET /notes")
        self.assertGreaterEqual(notes_row["wait_max_ms"], 80.0)
        self.assertIn("slow_job", notes_row["slow_holders"])
        window = self.stats.drain_window()
        self.assertTrue(any(w["label"] == "GET /notes" and w["holder"] == "slow_job" for w in window))
        self.assertEqual(self.stats.drain_window(), [], "a drained window must reset")

    def test_guard_counts_and_raises_only_in_guard_mode(self) -> None:
        lock = lm.InstrumentedRLock("guarded_test_lock", guarded=True)
        prev = os.environ.pop("SATZ_LOCK_GUARD", None)
        try:
            lm.assert_not_holding_guarded_locks("unit_probe")  # not held: no-op
            with lock:
                lm.assert_not_holding_guarded_locks("unit_probe")  # held, counting mode: no raise
            self.assertGreaterEqual(lm.STATS.snapshot()["guard_violations"].get("unit_probe@guarded_test_lock", 0), 1)
            os.environ["SATZ_LOCK_GUARD"] = "1"
            with lock:
                with self.assertRaises(lm.SlowWorkUnderLockError):
                    lm.assert_not_holding_guarded_locks("unit_probe")
        finally:
            os.environ.pop("SATZ_LOCK_GUARD", None)
            if prev is not None:
                os.environ["SATZ_LOCK_GUARD"] = prev


class TestConnectionRules(unittest.TestCase):
    def test_semantic_floor_and_evidence(self) -> None:
        self.assertEqual(connection_score(semantic=0.30, shared_tags=0, token_overlap=0.0), 0.0)
        self.assertEqual(connection_score(semantic=0.50, shared_tags=0, token_overlap=0.05), 0.0)
        self.assertAlmostEqual(connection_score(semantic=0.50, shared_tags=1, token_overlap=0.0), 0.50)
        self.assertEqual(connection_score(semantic=0.70, shared_tags=0, token_overlap=0.0), 0.0)
        self.assertAlmostEqual(connection_score(semantic=0.85, shared_tags=0, token_overlap=0.0), 0.85)
        self.assertGreater(connection_score(semantic=0.0, shared_tags=1, token_overlap=0.0), 0.0)
        self.assertGreater(connection_score(semantic=0.0, shared_tags=0, token_overlap=0.2), 0.0)
        self.assertEqual(connection_score(semantic=0.0, shared_tags=0, token_overlap=0.05), 0.0)

    def test_tokens_ignore_digits_and_support_unicode(self) -> None:
        self.assertEqual(connection_tokens("C01X00T47 X1234567 302-1234567"), set())
        self.assertIn("паспорт", connection_tokens("Паспорт продлить в марте"))
        self.assertNotIn("the", connection_tokens("the movie list"))


class TestBrainM0Runtime(unittest.TestCase):
    def setUp(self) -> None:
        from satz_models import SatzSidecarRuntime

        self.temp_dir = Path(tempfile.mkdtemp(prefix="satz_test_brain_m0_"))
        self.rt = SatzSidecarRuntime(
            sgs_root=SGS_ROOT,
            store_path=self.temp_dir / "planck_store.sqlite",
            evals_dir=self.temp_dir / "docs" / "evals",
        )
        self.rt.mail.pipeline.stop_worker()
        self.rt.passwords.create_profile("M0 User", "123456")
        self.rt._refresh_active_profile_brain()

    def tearDown(self) -> None:
        try:
            self.rt.close()
        except Exception:
            pass
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _note(self, title: str, text: str, tags: list[str] | None = None, **kw) -> dict:
        return self.rt.notes.create_note(
            title=title,
            kind="note",
            tags=tags or [],
            schema_version=2,
            blocks=[{"type": "text", "text": text}],
            **kw,
        )

    def test_store_lock_is_instrumented_and_guarded(self) -> None:
        self.assertIsInstance(self.rt.store_lock, lm.InstrumentedRLock)
        prev = os.environ.get("SATZ_LOCK_GUARD")
        os.environ["SATZ_LOCK_GUARD"] = "1"
        try:
            with self.rt.store_lock:
                with self.assertRaises(lm.SlowWorkUnderLockError):
                    self.rt.brain.regenerate_brain_md()
        finally:
            if prev is None:
                os.environ.pop("SATZ_LOCK_GUARD", None)
            else:
                os.environ["SATZ_LOCK_GUARD"] = prev

    def test_passport_note_is_flagged_and_never_linked(self) -> None:
        passport = self._note("Passports", PASSPORT_NOTE, tags=["travel"])
        movies = self._note("Movies to Watch", "Movies to watch this winter: Dune, Arrival, Heat, Alien.", tags=["travel"])
        trip = self._note("Lisbon trip plan", "Travel plan for Lisbon: flights, hotel near Alfama, museums.", tags=["travel"])

        with self.rt.store_lock:
            row = self.rt.store.db.execute(
                "SELECT sensitive_reasons FROM satz_notes_meta WHERE note_id = ?", (passport["note_id"],)
            ).fetchone()
        self.assertIn("passport", str(row["sensitive_reasons"]))

        conn_pass = self.rt.notes.get_connections(passport["note_id"])
        self.assertEqual(conn_pass["related"], [])
        self.assertEqual(conn_pass.get("related_suppressed"), "sensitive")
        for other in (movies, trip):
            rel_ids = {r["note_id"] for r in self.rt.notes.get_connections(other["note_id"])["related"]}
            self.assertNotIn(passport["note_id"], rel_ids)
        # The shared tag still links the two ordinary notes (evidence rule).
        rel_trip = {r["note_id"] for r in self.rt.notes.get_connections(trip["note_id"])["related"]}
        self.assertIn(movies["note_id"], rel_trip)

    def test_unrelated_notes_without_evidence_are_not_linked(self) -> None:
        ids_note = self._note("Reference codes", "Codes: 4471 9932 1180 7765 2231 0098 7712 6654 1029")
        movies = self._note("Movies to Watch", "Movies to watch: Dune, Arrival, Heat, Alien, Gattaca.")
        rel = {r["note_id"] for r in self.rt.notes.get_connections(movies["note_id"])["related"]}
        self.assertNotIn(ids_note["note_id"], rel)
        self.assertEqual(self.rt.notes.get_connections(ids_note["note_id"])["related"], [])

    def test_sensitive_notes_stay_out_of_brain_md_and_brain_context(self) -> None:
        self._note("Passports", PASSPORT_NOTE)
        self.rt.brain.upsert_entity(
            entity_type="document",
            name="Bank details",
            summary="Rent account IBAN DE89 3704 0044 0532 0130 00",
            actor="test",
        )
        brain_md = self.rt.brain.regenerate_brain_md()
        for token in (*PASSPORT_DIGITS, "DE89"):
            self.assertNotIn(token, brain_md)
        ctx, sources = self.rt.brain.build_model_context_with_citations("passport numbers bank details IBAN")
        joined = ctx + " ".join(str(s.get("full_text") or "") for s in sources)
        for token in (*PASSPORT_DIGITS, "3704 0044"):
            self.assertNotIn(token, joined)

    def test_pinned_sensitive_note_withheld_from_cloud_only(self) -> None:
        note = self._note("Passports", PASSPORT_NOTE, chat_pinned=True)
        ctx_cloud, src_cloud = self.rt._build_chat_brain_context_with_pinned_notes("trip documents", for_cloud=True)
        self.assertNotIn("C01X00T47", ctx_cloud)
        self.assertFalse(any(str(s.get("slug")) == f"note:{note['note_id']}" for s in src_cloud))
        ctx_local, _src_local = self.rt._build_chat_brain_context_with_pinned_notes("trip documents", for_cloud=False)
        self.assertIn("C01X00T47", ctx_local)

    def test_encoder_if_ready_never_blocks(self) -> None:
        brain = self.rt.brain
        brain._encoder = None
        t0 = time.perf_counter()
        brain.encoder_if_ready()
        brain.get_encoder_nonblocking()
        self.assertLess((time.perf_counter() - t0) * 1000.0, 250.0 * (10.0 if os.environ.get("CI") else 1.0))  # CI runners: pathological guard only
        import satz_brain

        self.assertTrue(callable(satz_brain.get_encoder_nonblocking))
        self.assertIn(satz_brain.encoder_state()["state"], {"cold", "loading", "ready", "hash_fallback", "failed"})

    def test_bug_report_has_brain_section_without_content(self) -> None:
        note = self._note("Passports", PASSPORT_NOTE, chat_pinned=True)
        self.rt.notes.get_connections(note["note_id"])
        self.rt._build_chat_brain_context_with_pinned_notes("trip documents", for_cloud=True)
        with self.rt.store_lock:
            pass
        ctx = self.rt.telemetry.build_bug_report_context(
            runtime_meta={"unlocked": True, "brain": self.rt._bug_report_brain_block()}
        )
        text = str(ctx.get("formatted_text") or "")
        self.assertRegex(text, r"Brain: backend=(legacy|store)")
        self.assertIn("sensitive withheld: notes=", text)
        for token in (*PASSPORT_DIGITS, "Passports", note["note_id"], note.get("slug") or "passports"):
            self.assertNotIn(token, text)

    def test_post_unlock_quiet_window_waits_and_yields_to_newer_unlock(self) -> None:
        self.rt.post_unlock_quiet_until = time.time() + 0.4
        t0 = time.perf_counter()
        self.rt.wait_post_unlock_quiet()
        self.assertGreaterEqual(time.perf_counter() - t0, 0.3)
        self.rt.post_unlock_quiet_until = time.time() + 5.0
        gen = self.rt._warmup_gen
        threading.Timer(0.2, lambda: setattr(self.rt, "_warmup_gen", gen + 1)).start()
        t0 = time.perf_counter()
        self.rt.wait_post_unlock_quiet(gen=gen)
        self.assertLess(time.perf_counter() - t0, 4.5 if os.environ.get("CI") else 2.0, "a newer unlock must end the wait")
        self.rt.post_unlock_quiet_until = 0.0
        self.assertEqual(self.rt._brain_health()["post_unlock_quiet_s"], 0.0)

    def test_record_error_code_and_health_blocks(self) -> None:
        try:
            raise FileNotFoundError(str(self.temp_dir / "brain" / "Notes" / "Passports.md"))
        except FileNotFoundError as exc:
            entry = self.rt.record_error_code("notes_probe", "reconcile_failed", exc)
        self.assertEqual(entry["message"], "reconcile_failed (FileNotFoundError)")
        self.assertNotIn("Passports", entry["message"])
        brain_h = self.rt._brain_health()
        self.assertIn("encoder", brain_h)
        self.assertIn("sensitive_withheld", brain_h)
        self.assertIn("guard_violations", lm.STATS.snapshot())


if __name__ == "__main__":
    unittest.main()
