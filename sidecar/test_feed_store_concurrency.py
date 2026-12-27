#!/usr/bin/env python3
"""v0.46 E3: the For you ranker must not use the shared planck3 store connection outside `store_lock`,
and a failed digest rebuild serves the last good digest."""
from __future__ import annotations

import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

SIDECAR_DIR = Path(__file__).resolve().parent
for _p in (SIDECAR_DIR / "planck_vendor" / "src", SIDECAR_DIR / "planck_vendor", SIDECAR_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from planck3.store import Store  # noqa: E402

import satz_feed  # noqa: E402

N_DOMAINS = 150


class _Runtime:
    def __init__(self, store_path: Path) -> None:
        self.store = Store(store_path)
        self.store_lock = threading.RLock()
        satz_feed.ensure_feed_tables(self.store.db)
        for i in range(N_DOMAINS):
            self.store.set_personal(f"site{i}.example", 5.0)
        self.revision = "r1"
        self.events: list[tuple[str, str, bool, str]] = []
        self.telemetry = self

    def record(self, subsystem: str, event_name: str, *, ok: bool = True, error_code: str = "", **_kw) -> dict:
        self.events.append((subsystem, event_name, ok, error_code))
        return {"ok": True}

    def _compute_digest_revision(self) -> str:
        return self.revision


def _candidates(now: float) -> list[dict]:
    return [
        {
            "id": f"c{i}",
            "kind": "web_page",
            "title": f"Story {i}",
            "summary": "synthetic",
            "topics": [],
            "domain": f"site{i}.example",
            "ts": now - 3600,
        }
        for i in range(N_DOMAINS)
    ]


class TestFeedStoreConcurrency(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="satz_feed_conc_"))
        self.rt = _Runtime(self.tmp / "planck_store.sqlite")
        self.engine = satz_feed.FeedEngine(self.rt)

    def tearDown(self) -> None:
        try:
            self.rt.store.close()
        except Exception:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_ranker_while_another_thread_uses_store(self) -> None:
        """Before the fix `store.trust` ran unlocked and raised `InterfaceError: bad parameter or other API misuse`."""
        # Tiny GIL switch interval so the threads interleave inside sqlite calls (reproduces reliably).
        prev_switch = sys.getswitchinterval()
        sys.setswitchinterval(1e-6)
        self.addCleanup(sys.setswitchinterval, prev_switch)
        stop = time.time() + 2.0
        errors: list[str] = []

        def _other_store_user() -> None:
            i = 0
            while time.time() < stop:
                try:
                    with self.rt.store_lock:
                        self.rt.store.set_personal(f"site{i % N_DOMAINS}.example", 4.0 + (i % 3))
                        self.rt.store.db.execute("SELECT * FROM personal").fetchall()
                        self.rt.store.trust(f"site{(i * 7) % N_DOMAINS}.example")
                except Exception as exc:  # pragma: no cover - only on regression
                    errors.append(f"other: {exc!r}")
                i += 1

        others = [threading.Thread(target=_other_store_user, daemon=True) for _ in range(3)]
        for t in others:
            t.start()
        snap = {"profile_age_days": 10.0}
        runs = 0
        while time.time() < stop:
            now = time.time()
            try:
                ranked = self.engine._score_and_rank_for_you(_candidates(now), snap=snap, cur_now=now)
                self.assertTrue(ranked)
            except Exception as exc:
                errors.append(f"ranker: {exc!r}")
            runs += 1
        for t in others:
            t.join(timeout=5)
        self.assertGreater(runs, 0)
        self.assertEqual(errors, [], msg=f"{len(errors)} concurrent store errors, first: {errors[:3]}")

    def test_ranker_only_touches_store_under_store_lock(self) -> None:
        """Deterministic form of the race above: every statement on the shared connection must hold `store_lock`."""
        real_db = self.rt.store.db
        lock = self.rt.store_lock
        unlocked: list[str] = []

        class _GuardedConn:
            def execute(self, sql, *args, **kwargs):
                if not lock._is_owned():
                    unlocked.append(str(sql).split()[0:4].__repr__())
                return real_db.execute(sql, *args, **kwargs)

            def __getattr__(self, name):
                return getattr(real_db, name)

        self.rt.store.db = _GuardedConn()
        self.addCleanup(setattr, self.rt.store, "db", real_db)
        now = time.time()
        ranked = self.engine._score_and_rank_for_you(_candidates(now), snap={"profile_age_days": 10.0}, cur_now=now)
        self.assertTrue(ranked)
        self.assertEqual(unlocked, [], msg=f"{len(unlocked)} store statements ran without store_lock")

    def test_non_string_domain_never_reaches_store(self) -> None:
        now = time.time()
        cands = _candidates(now)[:3]
        cands[0]["domain"] = b"bytes.example"
        cands[1]["domain"] = 42
        cands[2]["domain"] = None
        ranked = self.engine._score_and_rank_for_you(cands, snap={"profile_age_days": 10.0}, cur_now=now)
        self.assertEqual(len(ranked), 3)

    def test_failed_rebuild_serves_last_good_digest(self) -> None:
        self.engine._is_unlocked = lambda: True  # type: ignore[method-assign]
        calls = {"n": 0}
        good = {
            "needs_you": [],
            "coming_up": [],
            "brief": None,
            "for_you_all": [{"id": "x1", "title": "Good"}],
            "profile_age_days": 5.0,
            "learning": False,
            "_ranked_raw": [],
        }

        def _build(**_kw):
            calls["n"] += 1
            if calls["n"] == 1:
                return good
            raise satz_feed.sqlite3.InterfaceError("bad parameter or other API misuse")

        self.engine._build_digest_payload = _build  # type: ignore[method-assign]
        first = self.engine.get_digest_v2()
        self.assertTrue(first["ok"])
        self.assertNotIn("degraded", first)
        self.rt.revision = "r2"  # new data forces a rebuild, which fails
        second = self.engine.get_digest_v2()
        self.assertTrue(second["ok"])
        self.assertTrue(second["degraded"])
        self.assertEqual(second["error_code"], "feed_build_failed")
        self.assertEqual(second["sections"]["for_you"], [{"id": "x1", "title": "Good"}])
        self.assertIn(("feed", "digest_build", False, "InterfaceError"), self.rt.events)

        # Lock / guest invalidation drops the fallback, so nothing leaks across profiles.
        self.engine.invalidate_cache()
        with self.assertRaises(satz_feed.sqlite3.InterfaceError):
            self.engine.get_digest_v2()

    def test_feedback_invalidation_keeps_last_good(self) -> None:
        self.engine._last_good = {"for_you_all": []}
        self.engine.invalidate_cache(keep_last_good=True)
        self.assertIsNotNone(self.engine._last_good)


if __name__ == "__main__":
    unittest.main()
