#!/usr/bin/env python3
"""v0.42 onboarding state, interests and telemetry tests (v1.md §2.6, §2.7, M2, M7). Synthetic data, SATZ_MEMORY_KEYRING=1."""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

SIDECAR_DIR = Path(__file__).resolve().parent
REPO = SIDECAR_DIR.parent
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))
os.environ.setdefault("SATZ_MEMORY_KEYRING", "1")

import satz_onboarding as ob  # noqa: E402
from satz_models import SatzSidecarRuntime, make_sidecar_server  # noqa: E402
from satz_profile_bundle import _collect_planck_store_snapshot, _merge_satz_meta, ensure_planck_sync_triggers  # noqa: E402


def _doc_step_ids() -> list[str]:
    text = (REPO / "dev" / "docs" / "ONBOARDING.md").read_text(encoding="utf-8")
    sec = text.split("## 2. Steps", 1)[1].split("\n## ", 1)[0]
    return re.findall(r"^\|\s*`(ob\.[a-z.]+)`\s*\|", sec, flags=re.M)


class StaticTests(unittest.TestCase):
    def test_step_ids_equal_onboarding_doc_table(self) -> None:
        doc = _doc_step_ids()
        self.assertTrue(doc, "ONBOARDING.md step table not found")
        self.assertEqual(sorted(doc), sorted(ob.ONBOARDING_STEP_IDS))
        self.assertEqual(len(set(ob.ONBOARDING_STEP_IDS)), len(ob.ONBOARDING_STEP_IDS))

    def test_topics_file_has_24_localizable_chips(self) -> None:
        topics = ob.load_topics()
        self.assertEqual(len(topics), 24)
        self.assertEqual(len({t["id"] for t in topics}), 24)
        for t in topics:
            self.assertEqual(set(t), {"id", "i18n_key", "en", "query"})
            self.assertEqual(t["i18n_key"], f"onboard.topic.{t['id']}")
            self.assertNotRegex(t["en"] + t["query"], "[–—]")
        ids = {t["id"] for t in topics}
        for area in ("technology", "science", "business", "design", "health", "sports", "travel", "food", "music",
                     "film", "gaming", "climate", "politics", "finance", "education", "parenting", "books", "art",
                     "cars", "space", "programming", "ai", "startups", "local_news"):
            self.assertIn(area, ids)

    def test_record_normalize_patch_and_merge(self) -> None:
        rec = ob.normalize_record({"version": 9, "completed": ["ob.models", "bogus"], "skipped": ["ob.models", "ob.import"],
                                   "checklist": {"mail": "done", "x": "done", "notes": "weird"}, "tour": "??"})
        self.assertEqual(rec["version"], 2)
        self.assertEqual(rec["completed"], ["ob.models"])
        self.assertEqual(rec["skipped"], ["ob.import"])
        self.assertEqual(rec["checklist"], {"mail": "done"})
        self.assertEqual(rec["tour"], "offered")
        with self.assertRaises(ValueError):
            ob.apply_patch(rec, {"completed": ["ob.nope"]})
        with self.assertRaises(ValueError):
            ob.apply_patch(rec, {"checklist": {"mail": "maybe"}})
        with self.assertRaises(ValueError):
            ob.apply_patch(rec, {"version": 3})
        p = ob.apply_patch(rec, {"completed": ["ob.import"], "skipped": ["ob.interests"], "finished": True}, now=100.0)
        self.assertEqual(p["completed"], ["ob.models", "ob.import"])
        self.assertEqual(p["skipped"], ["ob.interests"])
        self.assertEqual(p["completed_at"], 100.0)
        r = ob.apply_patch({**p, "completed": ["ob.profile.create", "ob.models"]}, {"reset": True})
        self.assertEqual(r["completed"], ["ob.profile.create"])
        self.assertEqual((r["skipped"], r["checklist"], r["tour"], r["completed_at"]), ([], {}, "offered", 0))
        m = ob.merge_onboarding_records(
            {"version": 1, "completed": ["ob.models"], "skipped": ["ob.import"], "checklist": {"mail": "dismissed"}, "tour": "dismissed", "completed_at": 50},
            {"version": 2, "completed": ["ob.import"], "skipped": ["ob.privacy"], "checklist": {"mail": "done", "notes": "dismissed"}, "tour": "offered", "completed_at": 20},
        )
        self.assertEqual(m["version"], 2)
        self.assertEqual(m["completed"], ["ob.models", "ob.import"])
        self.assertEqual(m["skipped"], ["ob.privacy"])
        self.assertEqual(m["checklist"], {"mail": "done", "notes": "dismissed"})
        self.assertEqual(m["tour"], "dismissed")
        self.assertEqual(m["completed_at"], 20)

    def test_bundle_carries_and_merges_onboarding(self) -> None:
        def mk(rec: dict) -> sqlite3.Connection:
            c = sqlite3.connect(":memory:")
            c.row_factory = sqlite3.Row
            c.executescript("CREATE TABLE satz_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);")
            ensure_planck_sync_triggers(c)
            c.execute("INSERT INTO satz_meta (key, value) VALUES ('onboarding', ?)", (json.dumps(rec),))
            c.execute("UPDATE satz_meta_ts SET updated_at = 10.0 WHERE key = 'onboarding'")
            return c

        src = mk({"version": 2, "completed": ["ob.import"], "skipped": ["ob.privacy"], "tour": "done"})
        snap, _ = _collect_planck_store_snapshot(src)
        meta = {m["key"]: m for m in snap["satz_meta"]}
        self.assertIn("onboarding", meta, "bundle must carry the onboarding record")
        # Local record is newer (ts 10 vs incoming 5): a plain newest-wins merge would drop the incoming steps.
        dst = mk({"version": 1, "completed": ["ob.models"], "skipped": ["ob.import"], "tour": "offered"})
        inc = [{"key": "onboarding", "value": meta["onboarding"]["value"], "updated_at": 5.0}]
        _merge_satz_meta(dst, inc, {}, {}, is_merge=True)
        got = json.loads(dst.execute("SELECT value FROM satz_meta WHERE key = 'onboarding'").fetchone()[0])
        self.assertEqual(got["version"], 2)
        self.assertEqual(got["completed"], ["ob.models", "ob.import"])
        self.assertEqual(got["skipped"], ["ob.privacy"])
        self.assertEqual(got["tour"], "done")

    def test_no_chat_tool_writes_onboarding_state(self) -> None:
        from satz_tools import REGISTRY

        for td in REGISTRY.list_tools():
            blob = json.dumps({"name": td.name, "desc": td.description, "params": td.parameters}).lower()
            if td.mode == "read":
                continue
            # `settings_prepare_create_profile` says "profile onboarding card" (the create card), so match the state
            # surfaces precisely: the route, the meta record, step ids and the tour/checklist state fields.
            for tok in ("/profile/onboarding", "onboarding state", "onboarding_state", "onboarding record",
                        "satz_onboarding", "whatsnew", "tour_done", "onboardingtourdone"):
                self.assertNotIn(tok, blob, f"Non-read tool {td.name} must never write onboarding state ({tok!r})")
            self.assertIsNone(re.search(r"\bob\.(" + "|".join(re.escape(i[3:]) for i in ob.ONBOARDING_STEP_IDS) + r")\b", blob),
                              f"Non-read tool {td.name} must never name an onboarding step id")
        for py in (SIDECAR_DIR / "satz_tools").glob("*.py"):
            src = py.read_text(encoding="utf-8")
            self.assertNotIn("satz_onboarding", src, py.name)
            self.assertNotRegex(src, r"satz_meta[^\n]*'onboarding'", py.name)

    def test_telemetry_metrics_are_allowlisted_counts(self) -> None:
        self.assertIsNone(ob.build_event_metrics({"event": "step_shown", "step": "/Users/someone/x"}))
        self.assertIsNone(ob.build_event_metrics({"event": "custom", "step": "ob.models"}))
        self.assertIsNone(ob.build_event_metrics({"event": "import_started", "kind": "Chrome Profile 2"}))
        ev, m = ob.build_event_metrics({"event": "step_completed", "step": "ob.models", "ms": 12_000, "name": "Alice"})
        self.assertEqual((ev, m), ("step_completed", {"count": 1, "step": "ob.models", "time_bucket": "5_15s"}))
        self.assertEqual(ob.time_bucket(999_999), "gt_3m")
        self.assertEqual(ob.time_bucket(10), "lt_5s")


class _RuntimeBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="satz_ob_test_")).resolve()
        self.rt = SatzSidecarRuntime(
            sgs_root=SIDECAR_DIR.parent.parent / "sgs", store_path=self.tmp / "store.sqlite", start_background_workers=False
        )
        self.rt.mail.pipeline.stop_worker()
        self.srv = make_sidecar_server(self.rt, host="127.0.0.1", port=0, auth_token="tok-ob")
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()
        try:
            self.rt.close()
        except Exception:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def call(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(body).encode() if body is not None else None,
            headers={"X-Satz-Token": "tok-ob", "Content-Type": "application/json"},
            method=method,
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode())

    def meta(self, key: str):
        with self.rt.store_lock:
            row = self.rt.store.db.execute("SELECT value FROM satz_meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    def topic_count(self) -> int:
        with self.rt.store_lock:
            return int(self.rt.store.db.execute("SELECT COUNT(*) FROM satz_news_topics").fetchone()[0])


class OnboardingRouteTests(_RuntimeBase):
    def test_locked_then_new_profile_starts_at_v2_and_post_updates(self) -> None:
        code, res = self.call("GET", "/profile/onboarding")
        self.assertEqual(code, 200)
        self.assertEqual((res["available"], res["reason"], res["onboarding"]), (False, "locked", None))
        code, res = self.call("POST", "/profile/onboarding", {"completed": ["ob.models"]})
        self.assertEqual(code, 403)
        code, res = self.call("POST", "/profile/create", {"name": "Onboard Tester", "pin": "123456"})
        self.assertEqual(code, 200, res)
        code, res = self.call("GET", "/profile/onboarding")
        self.assertTrue(res["exists"])
        self.assertEqual(res["onboarding"]["version"], 2)
        self.assertEqual(res["onboarding"]["completed"], ["ob.profile.create"])
        self.assertEqual(res["step_ids"], list(ob.ONBOARDING_STEP_IDS))
        code, res = self.call("POST", "/profile/onboarding", {"completed": ["ob.unlock", "ob.models"], "skipped": ["ob.import"],
                                                              "checklist": {"mail": "dismissed"}, "tour": "offered", "legacy_tour_done": True})
        self.assertEqual(code, 200, res)
        self.assertFalse(res["migrated"])
        self.assertEqual(res["onboarding"]["tour"], "offered", "legacy flag only applies to the first migration")
        code, res = self.call("POST", "/profile/onboarding", {"completed": ["ob.nope"]})
        self.assertEqual(code, 400)
        stored = json.loads(self.meta("onboarding"))
        self.assertEqual(stored["completed"], ["ob.profile.create", "ob.models", "ob.unlock"])
        self.assertEqual(stored["skipped"], ["ob.import"])
        self.assertNotIn("123456", self.meta("onboarding"))
        # Guest session: read and write are blocked.
        self.rt.guest_session = True
        self.assertEqual(self.call("GET", "/profile/onboarding")[1]["reason"], "guest")
        self.assertEqual(self.call("POST", "/profile/onboarding", {"tour": "done"})[0], 403)
        # Locked again: blocked, and nothing leaks.
        self.rt.guest_session = False
        self.call("POST", "/profile/lock", {})
        code, res = self.call("GET", "/profile/onboarding")
        self.assertIsNone(res["onboarding"])

    def test_existing_profile_migrates_to_v1_with_non_default_settings(self) -> None:
        self.rt.passwords.create_profile("Old Profile", "246810")  # no /profile/create route: a pre-v0.42 profile
        self.rt._refresh_active_profile_brain()
        self.assertIsNone(self.meta("onboarding"))
        with self.rt.store_lock:
            db = self.rt.store.db
            db.execute("INSERT OR REPLACE INTO satz_meta (key, value) VALUES ('model_role_chat', 'gemini:gemini-3.5-flash (cloud)')")
            db.execute("INSERT OR REPLACE INTO satz_meta (key, value) VALUES ('pause_learning', '1')")
            db.commit()
        code, res = self.call("GET", "/profile/onboarding")
        self.assertFalse(res["exists"])
        rec = res["onboarding"]
        self.assertEqual(rec["version"], 1)
        self.assertEqual(rec["completed"], ["ob.profile.create", "ob.models", "ob.privacy"])
        self.assertIsNone(self.meta("onboarding"), "GET never writes")
        code, res = self.call("POST", "/profile/onboarding", {"legacy_tour_done": True})
        self.assertEqual(code, 200)
        self.assertTrue(res["migrated"])
        self.assertEqual(res["onboarding"]["tour"], "done")
        self.assertEqual(json.loads(self.meta("onboarding"))["version"], 1)

    def test_history_default_keeps_privacy_open_and_change_completes_it(self) -> None:
        self.rt.passwords.create_profile("History Default", "135790")
        self.rt._refresh_active_profile_brain()
        with self.rt.store_lock:
            self.rt.store.db.execute("INSERT OR REPLACE INTO satz_meta (key, value) VALUES ('history.enabled', '1')")
            self.rt.store.db.commit()
        self.assertNotIn("ob.privacy", ob.migrate_existing_profile(self.rt)["completed"])
        with self.rt.store_lock:
            self.rt.store.db.execute("INSERT OR REPLACE INTO satz_meta (key, value) VALUES ('history.retention_days', '30')")
            self.rt.store.db.commit()
        self.assertIn("ob.privacy", ob.migrate_existing_profile(self.rt)["completed"])

    def test_guest_flag_clears_without_lock(self) -> None:
        self.rt.passwords.create_profile("Guest Clear", "112233")
        self.rt._refresh_active_profile_brain()
        for body in ({"guest": False}, {"enabled": False}):
            self.assertTrue(self.call("POST", "/profile/guest", {"guest": True})[1]["guest_session"])
            code, res = self.call("POST", "/profile/guest", body)
            self.assertEqual(code, 200)
            self.assertFalse(res["guest_session"])
            self.assertFalse(self.rt.guest_session)
            self.assertTrue(self.rt.passwords.unlocked, "clearing guest mode must not lock the profile")
        self.assertTrue(self.call("POST", "/profile/guest", {"enabled": True})[1]["guest_session"])

    def test_interests_create_follows_only_when_unlocked(self) -> None:
        body = {"topic_ids": ["ai", "climate"], "labels": {"ai": "KI"}, "custom": ["Tidepool robotics"]}
        before = self.topic_count()
        code, res = self.call("POST", "/onboarding/interests", body)
        self.assertEqual((code, res["reason"]), (403, "locked"))
        self.assertEqual(self.topic_count(), before)
        self.rt.passwords.create_profile("Interests", "998877")
        self.rt._refresh_active_profile_brain()
        base = self.topic_count()
        with self.rt.store_lock:
            watches = int(self.rt.store.db.execute("SELECT COUNT(*) FROM satz_watches").fetchone()[0])
        self.rt.guest_session = True
        self.assertEqual(self.call("POST", "/onboarding/interests", body)[0], 403)
        self.assertEqual(self.topic_count(), base)
        self.rt.guest_session = False
        self.assertEqual(self.call("POST", "/onboarding/interests", {"topic_ids": ["nope"]})[0], 400)
        code, res = self.call("POST", "/onboarding/interests", body)
        self.assertEqual(code, 200, res)
        self.assertEqual(res["count"], 3)
        names = {t["name"] for t in self.rt.news.list_topics()["topics"]}
        self.assertTrue({"KI", "Climate", "Tidepool robotics"} <= names)
        with self.rt.store_lock:
            self.assertEqual(int(self.rt.store.db.execute("SELECT COUNT(*) FROM satz_watches").fetchone()[0]), watches,
                             "onboarding follows create no web watch")
        # Idempotent: the same chips again add no rows.
        n = self.topic_count()
        self.call("POST", "/onboarding/interests", body)
        self.assertEqual(self.topic_count(), n)
        code, res = self.call("GET", "/onboarding/topics")
        self.assertEqual(len(res["topics"]), 24)

    def test_onboarding_telemetry_has_no_names_paths_profiles_or_topic_text(self) -> None:
        self.rt.passwords.create_profile("Telemetry Person", "424242")
        self.rt._refresh_active_profile_brain()
        events = [
            {"event": "step_shown", "step": "ob.welcome"},
            {"event": "step_completed", "step": "ob.profile.create", "ms": 4000, "name": "Telemetry Person"},
            {"event": "step_skipped", "step": "ob.import", "ms": 70_000},
            {"event": "step_back", "step": "ob.models"},
            {"event": "import_started", "kind": "bookmarks", "path": "/Users/someone/Library/Safari/Bookmarks.plist",
             "profile": "Work Profile"},
            {"event": "import_completed", "kind": "bookmarks", "ok": True, "items": 1234},
            {"event": "checklist_item", "item": "mail", "state": "done"},
            {"event": "tour_stop_shown", "stop": "saved"},
        ]
        for e in events:
            code, res = self.call("POST", "/onboarding/event", e)
            self.assertEqual(code, 200, (e, res))
        self.assertEqual(self.call("POST", "/onboarding/event", {"event": "step_shown", "step": "Telemetry Person"})[0], 400)
        self.call("POST", "/onboarding/interests", {"topic_ids": ["space"], "custom": ["Secret hobby topic"]})
        lines = [json.loads(ln) for ln in self.rt.telemetry.events_jsonl_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        ob_rows = [r for r in lines if r.get("subsystem") == "onboarding"]
        self.assertEqual(len(ob_rows), len(events) + 1)
        blob = json.dumps(ob_rows)
        for forbidden in ("Telemetry Person", "/Users/", "Bookmarks.plist", "Work Profile", "Secret hobby", "Space", "1234"):
            self.assertNotIn(forbidden, blob)
        allowed_metric_keys = {"count", "step", "time_bucket", "kind", "ok", "item", "state", "stop", "curated", "custom"}
        for r in ob_rows:
            self.assertLessEqual(set(r["metrics"]), allowed_metric_keys)
        saved = [r for r in ob_rows if r["event_name"] == "interests_saved"][0]
        self.assertEqual(saved["metrics"], {"count": 1, "curated": 1, "custom": 1})


if __name__ == "__main__":
    unittest.main()
