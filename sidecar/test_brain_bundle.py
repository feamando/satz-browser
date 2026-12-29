#!/usr/bin/env python3
"""v0.48 M7: Brain graph portability in `.satzprofile` bundles (plan v2 §2.7, R10).

Covers the `brain_graph` snapshot member, export exclusions, the oversize path, row-level merge into a store
(second-precision time, clock-skew clamp, typed relationships, events, proposals, no vectors), snapshot install
into a fresh profile, and old/new bundle compatibility both ways. Synthetic data only.
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

SIDECAR_DIR = Path(__file__).resolve().parent
SGS_ROOT = SIDECAR_DIR.parent.parent / "sgs"
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))
if str(SGS_ROOT) not in sys.path:
    sys.path.insert(0, str(SGS_ROOT))

import satz_brain_migration as bmig
import satz_passwords
import satz_profile_bundle as spb
from satz_brain import SatzBrain
from satz_brain_store import DB_FILENAME, BrainStore

PASS = "Correct-Horse-Battery-2026!"


class MemoryKeyring:
    def __init__(self) -> None:
        self._data: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, user: str) -> str | None:
        return self._data.get((service, user))

    def set_password(self, service: str, user: str, val: str) -> None:
        self._data[(service, user)] = val

    def delete_password(self, service: str, user: str) -> None:
        self._data.pop((service, user), None)


class _BrainDirs(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="satz_test_brain_bundle_"))
        self._dirs: list[Path] = []

    def tearDown(self) -> None:
        for d in self._dirs:
            BrainStore.close_dir(d)
        shutil.rmtree(self.root, ignore_errors=True)

    def brain_dir(self, name: str) -> Path:
        d = self.root / name / "brain"
        d.mkdir(parents=True, exist_ok=True)
        self._dirs.append(d)
        return d

    @staticmethod
    def store_brain(d: Path) -> SatzBrain:
        sb = SatzBrain(d, backend="store")
        assert sb.is_store_backend
        return sb

    @staticmethod
    def set_updated(d: Path, slug: str, ts: float, summary: str | None = None) -> None:
        store = BrainStore.for_dir(d)
        row: dict[str, Any] = {"slug": slug, "updated_at": ts}
        if summary is not None:
            row["summary"] = summary
        with store.write() as tx:
            store.upsert_entity_row(tx, row)

    @staticmethod
    def pack(d: Path) -> dict[str, Any]:
        return spb._collect_brain_bundle(d)


class TestBrainBundleExport(_BrainDirs):
    def test_export_exclusions_and_snapshot_member(self) -> None:
        a = self.brain_dir("a")
        sb = self.store_brain(a)
        sb.upsert_entity("project", "Project Helios", summary="Synthetic project", content="Body text")
        (a / ".backup-0.48-20261229T000000Z" / "Projects").mkdir(parents=True)
        (a / ".backup-0.48-20261229T000000Z" / "registry.yaml").write_text("entities: {}\n", encoding="utf-8")
        (a / ".backup-0.48-20261229T000000Z" / "Projects" / "x.md").write_text("---\nname: X\n---\n", encoding="utf-8")
        (a / ".migration_state.json").write_text("{}", encoding="utf-8")
        (a / ".migrate.lock").write_bytes(b"")
        (a / "brain_graph.sqlite.migrating").write_bytes(b"x")
        (a / "brain_graph.sqlite.corrupt-20261229").write_bytes(b"x")
        (a / f"{spb.BRAIN_IMPORT_TMP_PREFIX}abc.tmp").write_bytes(b"x")
        pack = self.pack(a)
        keys = set(pack["files"])
        self.assertIn("registry.yaml", keys)
        self.assertIn("Projects/project-helios.md", keys)
        for rel in keys:
            leaf = rel.rsplit("/", 1)[-1]
            self.assertFalse(rel.startswith(".backup-0.48-"), "backup dir packed")
            self.assertFalse(leaf.startswith("brain_graph.sqlite"), "store file packed")
            self.assertNotIn(leaf, (".migration_state.json", ".migrate.lock"))
        self.assertEqual(pack["graph_status"], "included")
        member = pack["graph"]
        raw = base64.b64decode(member["b64"])
        self.assertTrue(raw.startswith(b"SQLite format 3\x00"))
        self.assertEqual(member["format"], spb.BRAIN_GRAPH_FORMAT)
        # Taken right after the flush: the snapshot's mirror hash is the packed registry.yaml.
        import hashlib

        reg_raw = base64.b64decode(pack["files"]["registry.yaml"]["b64"])
        self.assertEqual(member["mirror_registry_sha256"], hashlib.sha256(reg_raw).hexdigest())

    def test_constants_match_migration_names(self) -> None:
        self.assertEqual(spb.BRAIN_BACKUP_PREFIX, bmig.BACKUP_PREFIX)
        self.assertEqual(spb.BRAIN_STATE_FILE, bmig.STATE_FILE)
        self.assertEqual(spb.BRAIN_LOCK_FILE, bmig.LOCK_FILE)
        self.assertEqual(spb.BRAIN_DB_PREFIX, DB_FILENAME)

    def test_oversize_snapshot_is_flagged_not_dropped_silently(self) -> None:
        a = self.brain_dir("a")
        self.store_brain(a).upsert_entity("person", "Elena Rostova", summary="Synthetic person")
        with mock.patch.object(spb, "BRAIN_GRAPH_MAX_BYTES", 1024):
            pack = self.pack(a)
        self.assertIsNone(pack["graph"])
        self.assertEqual(pack["graph_status"], "skipped_too_large")
        self.assertIn("registry.yaml", pack["files"])

    def test_legacy_brain_exports_without_snapshot(self) -> None:
        a = self.brain_dir("a")
        SatzBrain(a, backend="legacy").upsert_entity("person", "Elena Rostova", summary="Synthetic person")
        pack = self.pack(a)
        self.assertIsNone(pack["graph"])
        self.assertEqual(pack["graph_status"], "none")


class TestBrainBundleImport(_BrainDirs):
    def _seed_source(self, a: Path) -> SatzBrain:
        sb = self.store_brain(a)
        sb.upsert_entity("person", "Elena Rostova", summary="Synthetic architect")
        sb.upsert_entity(
            "project",
            "Project Helios",
            summary="Synthetic project",
            content="Helios body",
            relationships=[{"type": "led_by", "target": "Elena Rostova", "role": "lead", "since": "2026-01"}],
        )
        store = BrainStore.for_dir(a)
        with store.write() as tx:
            store.put_proposal(tx, "prop-1", {"kind": "synthetic"})
            store.put_vector(tx, "project-helios", "model-x", "sha", [0.1, 0.2, 0.3])
        return sb

    def test_new_to_fresh_installs_snapshot(self) -> None:
        a = self.brain_dir("a")
        self._seed_source(a)
        pack = self.pack(a)
        b = self.brain_dir("b")
        res = spb._merge_brain_directory(b, pack["files"], is_merge=False, brain_graph=pack["graph"])
        self.assertEqual(res["mode"], "installed")
        self.assertEqual(res["brain_graph"], "used")
        for key in ("imported", "new_imported", "registry_reimported", "registry_deleted", "recreated", "errors"):
            self.assertEqual(res["scan"][key], 0, key)
        self.assertTrue((b / DB_FILENAME).exists())
        self.assertFalse(bmig.needs_migration(b))
        self.assertEqual(list(b.glob(spb.BRAIN_IMPORT_TMP_PREFIX + "*")), [])
        sb = SatzBrain(b)  # resolves like the runtime does once the store exists
        sb_store = SatzBrain(b, backend="store")
        self.assertEqual(sb_store.backend, "store")
        store = BrainStore.for_dir(b)
        self.assertIsNotNone(store.get_entity("project-helios"))
        self.assertTrue(store.get_events("project-helios"))
        self.assertIsNotNone(store.get_proposal("prop-1"))
        rels = store.get_relationships("project-helios")
        self.assertEqual([(r["type"], r["role"], r["since"]) for r in rels], [("led_by", "lead", "2026-01")])
        self.assertEqual(store.diagnostics()["vectors"], 0)
        again = sb_store.scan_external_edits()
        self.assertEqual((again["imported"], again["new_imported"], again["registry_reimported"]), (0, 0, 0))
        self.assertIsNotNone(sb.get_entity("elena-rostova"))

    def test_new_to_new_merge_second_precision(self) -> None:
        a = self.brain_dir("a")
        self._seed_source(a)
        b = self.brain_dir("b")
        pack = self.pack(a)
        spb._merge_brain_directory(b, pack["files"], is_merge=False, brain_graph=pack["graph"])
        sb_b = self.store_brain(b)
        store_a, store_b = BrainStore.for_dir(a), BrainStore.for_dir(b)
        events_before = len(store_b.get_events("project-helios", 100))

        base = float(int(time.time())) - 3600.0  # same day on both sides, seconds apart
        self.set_updated(a, "project-helios", base + 10, summary="Edit from A")
        self.set_updated(b, "project-helios", base + 12, summary="Edit from B")
        self.set_updated(a, "elena-rostova", base + 20, summary="Elena edit from A")
        self.set_updated(b, "elena-rostova", base + 15, summary="Elena edit from B")
        sb_a = self.store_brain(a)
        sb_a.upsert_entity("note", "Note From A", summary="Only on A")
        with store_a.write() as tx:
            store_a.add_relationship(tx, "project-helios", {"type": "depends_on", "target": "Note From A"})
            store_a.put_proposal(tx, "prop-2", {"kind": "synthetic"})
        with store_b.write() as tx:
            store_b.delete_vectors(tx)

        pack_a = self.pack(a)
        res = spb._merge_brain_directory(b, pack_a["files"], is_merge=True, brain_graph=pack_a["graph"])
        self.assertEqual(res["mode"], "merged")
        counts = res["merge"]
        self.assertEqual(counts["entities_added"], 1)
        self.assertEqual(counts["entities_updated"], 1)
        self.assertEqual(counts["entities_kept_local"], 1)
        self.assertEqual(counts["clamped_future"], 0)
        self.assertGreaterEqual(counts["events_added"], 1)
        self.assertEqual(counts["proposals_added"], 1)
        self.assertEqual(store_b.get_entity("project-helios")["summary"], "Edit from B")
        self.assertEqual(store_b.get_entity("elena-rostova")["summary"], "Elena edit from A")
        self.assertIsNotNone(store_b.get_entity("note-from-a"))
        self.assertIsNotNone(store_b.get_proposal("prop-2"))
        self.assertGreater(len(store_b.get_events("elena-rostova", 100)), 0)
        self.assertGreaterEqual(len(store_b.get_events("project-helios", 100)), events_before)
        self.assertEqual(store_b.diagnostics()["vectors"], 0)
        # The winner's file carries the merged row; the scan does not re-import it.
        fm, _body = sb_b.read_entity_file(store_b.get_entity("elena-rostova")["ref"])
        self.assertEqual(fm.get("summary"), "Elena edit from A")
        self.assertEqual((res["scan"]["imported"], res["scan"]["new_imported"]), (0, 0))
        self.assertTrue(store_b.quick_check())

        # Typed relationships from the newer side survive (winner = B's Helios keeps its own rows).
        rels_b = {(r["type"], r["target"]) for r in store_b.get_relationships("project-helios")}
        self.assertIn(("led_by", "Elena Rostova"), rels_b)

        # The other direction: B's newer Helios wins on A, and A gains B's typed relationships union.
        pack_b = self.pack(b)
        res_a = spb._merge_brain_directory(a, pack_b["files"], is_merge=True, brain_graph=pack_b["graph"])
        self.assertEqual(res_a["merge"]["entities_updated"], 1)
        self.assertEqual(store_a.get_entity("project-helios")["summary"], "Edit from B")
        rels_a = {(r["type"], r["target"]): r for r in store_a.get_relationships("project-helios")}
        self.assertEqual(rels_a[("led_by", "Elena Rostova")]["role"], "lead")
        self.assertIn(("depends_on", "Note From A"), rels_a)  # local-only row kept by the union

        # Re-merging the same snapshot adds no duplicate events.
        again = spb._merge_brain_directory(a, pack_b["files"], is_merge=True, brain_graph=pack_b["graph"])
        self.assertEqual(again["merge"]["events_added"], 0)
        self.assertEqual(again["merge"]["entities_updated"] + again["merge"]["entities_added"], 0)

    def test_merge_never_imports_vectors(self) -> None:
        a = self.brain_dir("a")
        self._seed_source(a)
        b = self.brain_dir("b")
        self.store_brain(b)
        snap = BrainStore.for_dir(a).backup_to(self.root / "with_vectors.sqlite", strip_vectors=False)
        counts = BrainStore.for_dir(b).merge_from(snap)
        self.assertEqual(counts["entities_added"], 2)
        self.assertEqual(BrainStore.for_dir(b).diagnostics()["vectors"], 0)
        self.assertEqual(BrainStore.for_dir(b).get_body_head("project-helios"), BrainStore.for_dir(a).get_body_head("project-helios"))

    def test_clock_skew_clamp(self) -> None:
        a = self.brain_dir("a")
        self._seed_source(a)
        b = self.brain_dir("b")
        self.store_brain(b).upsert_entity("person", "Elena Rostova", summary="Local edit")
        now = time.time()
        self.set_updated(a, "elena-rostova", now + 100000.0, summary="Future edit")
        self.set_updated(b, "elena-rostova", now + 400.0, summary="Local edit after the window")
        snap = BrainStore.for_dir(a).backup_to(self.root / "future.sqlite", strip_vectors=True)
        store_b = BrainStore.for_dir(b)
        counts = store_b.merge_from(snap, now=now)
        self.assertGreaterEqual(counts["clamped_future"], 1)
        self.assertEqual(store_b.get_entity("elena-rostova")["summary"], "Local edit after the window")

        # Inside the window the clamped stamp still beats an older local edit and is stored as the import time.
        self.set_updated(b, "elena-rostova", now + 100.0, summary="Older local edit")
        counts = store_b.merge_from(snap, now=now)
        row = store_b.get_entity("elena-rostova")
        self.assertEqual(row["summary"], "Future edit")
        self.assertAlmostEqual(float(row["updated_at"]), now, places=3)

    def test_old_bundle_into_store_target_imports_via_scan(self) -> None:
        a = self.brain_dir("a")
        SatzBrain(a, backend="legacy").upsert_entity("person", "Elena Rostova", summary="From an old app")
        pack = self.pack(a)
        self.assertIsNone(pack["graph"])
        b = self.brain_dir("b")
        self.store_brain(b).upsert_entity("project", "Project Helios", summary="Local")
        res = spb._merge_brain_directory(b, pack["files"], is_merge=True, brain_graph=None)
        self.assertEqual(res["mode"], "files")
        self.assertEqual(res["brain_graph"], "absent")
        store_b = BrainStore.for_dir(b)
        self.assertIsNotNone(store_b.get_entity("elena-rostova"))
        self.assertIsNotNone(store_b.get_entity("project-helios"))

    def test_old_bundle_into_legacy_target_then_migration(self) -> None:
        a = self.brain_dir("a")
        SatzBrain(a, backend="legacy").upsert_entity("person", "Elena Rostova", summary="From an old app")
        pack = self.pack(a)
        c = self.brain_dir("c")
        SatzBrain(c, backend="legacy").upsert_entity("project", "Project Helios", summary="Local legacy")
        res = spb._merge_brain_directory(c, pack["files"], is_merge=True, brain_graph=None)
        self.assertEqual(res["mode"], "files")
        self.assertFalse((c / DB_FILENAME).exists())
        out = bmig.migrate(c)
        self.assertEqual(out.outcome, "done")
        store = BrainStore.for_dir(c)
        self.assertIsNotNone(store.get_entity("elena-rostova"))
        self.assertIsNotNone(store.get_entity("project-helios"))

    def test_new_bundle_into_legacy_target_with_data_uses_files(self) -> None:
        a = self.brain_dir("a")
        self._seed_source(a)
        pack = self.pack(a)
        c = self.brain_dir("c")
        SatzBrain(c, backend="legacy").upsert_entity("project", "Project Local", summary="Local legacy")
        res = spb._merge_brain_directory(c, pack["files"], is_merge=True, brain_graph=pack["graph"])
        self.assertEqual((res["mode"], res["brain_graph"]), ("files", "ignored_legacy_target"))
        self.assertFalse((c / DB_FILENAME).exists())
        legacy = SatzBrain(c, backend="legacy")
        self.assertIsNotNone(legacy.get_entity("project-helios"))
        self.assertIsNotNone(legacy.get_entity("project-local"))

    def test_new_bundle_read_by_old_importer(self) -> None:
        a = self.brain_dir("a")
        self._seed_source(a)
        pack = self.pack(a)
        d = self.brain_dir("old")
        # An old importer reads only `brain_files` (registry.yaml + `.md`) and ignores the snapshot member.
        spb._merge_brain_directory_files(d, pack["files"], is_merge=False)
        legacy = SatzBrain(d, backend="legacy")
        self.assertIsNotNone(legacy.get_entity("elena-rostova"))
        helios = legacy.get_entity("project-helios")
        self.assertIsNotNone(helios)
        self.assertIn("Helios body", str(helios.get("body") or ""))
        self.assertFalse(any(p.name.startswith("brain_graph.sqlite") for p in d.iterdir()))

    def test_invalid_snapshot_falls_back_to_files(self) -> None:
        a = self.brain_dir("a")
        self._seed_source(a)
        pack = self.pack(a)
        bad = dict(pack["graph"], sha256="0" * 64)
        b = self.brain_dir("b")
        res = spb._merge_brain_directory(b, pack["files"], is_merge=False, brain_graph=bad)
        self.assertEqual((res["mode"], res["brain_graph"]), ("files", "invalid"))
        self.assertFalse((b / DB_FILENAME).exists())
        self.assertIsNotNone(SatzBrain(b, backend="legacy").get_entity("project-helios"))


class TestFrontmatterPrecision(unittest.TestCase):
    @staticmethod
    def md(updated_iso: str | None, day: str) -> bytes:
        lines = ["---", "name: X"]
        if updated_iso:
            lines.append(f"$updated: '{updated_iso}'")
        lines += [f"updated: '{day}'", "---", "", "body"]
        return "\n".join(lines).encode("utf-8")

    def test_same_day_resolved_by_seconds(self) -> None:
        early = spb._frontmatter_stamp(self.md("2026-06-15T10:00:00Z", "2026-06-15"))
        late = spb._frontmatter_stamp(self.md("2026-06-15T10:00:05Z", "2026-06-15"))
        self.assertTrue(early[1] and late[1])
        self.assertTrue(spb._stamp_newer(late, early))
        self.assertFalse(spb._stamp_newer(early, late))
        self.assertFalse(spb._stamp_newer(late, late))

    def test_day_precision_only_without_time(self) -> None:
        dated = spb._frontmatter_stamp(self.md(None, "2026-06-15"))
        self.assertFalse(dated[1])
        timed = spb._frontmatter_stamp(self.md("2026-06-15T10:00:05Z", "2026-06-15"))
        self.assertFalse(spb._stamp_newer(dated, timed))
        self.assertFalse(spb._stamp_newer(timed, dated))
        next_day = spb._frontmatter_stamp(self.md(None, "2026-06-16"))
        self.assertTrue(spb._stamp_newer(next_day, timed))

    def test_file_merge_uses_seconds(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="satz_test_fm_"))
        try:
            dest = root / "x.md"
            dest.write_bytes(self.md("2026-06-15T10:00:00Z", "2026-06-15"))
            now = time.time()
            self.assertFalse(spb._write_md_if_newer(dest, self.md("2026-06-15T09:59:59Z", "2026-06-15"), 0.0, now))
            self.assertTrue(spb._write_md_if_newer(dest, self.md("2026-06-15T10:00:02Z", "2026-06-15"), 0.0, now))
            self.assertIn(b"10:00:02", dest.read_bytes())
        finally:
            shutil.rmtree(root, ignore_errors=True)


class TestBrainBundleRuntime(unittest.TestCase):
    """End to end through export_profile_bundle/import_profile_bundle with the graph store switched on."""

    def setUp(self) -> None:
        self.temp_a = Path(tempfile.mkdtemp(prefix="satz_test_bb_a_"))
        self.temp_b = Path(tempfile.mkdtemp(prefix="satz_test_bb_b_"))
        self.kr_a = MemoryKeyring()
        self.kr_b = MemoryKeyring()
        self.env = mock.patch.dict(os.environ, {"SATZ_BRAIN_GRAPH_STORE": "1"})
        self.env.start()

    def tearDown(self) -> None:
        self.env.stop()
        shutil.rmtree(self.temp_a, ignore_errors=True)
        shutil.rmtree(self.temp_b, ignore_errors=True)

    def _runtime(self, base_dir: Path, kr: MemoryKeyring) -> Any:
        from satz_models import SatzSidecarRuntime

        with mock.patch.object(satz_passwords, "keyring", kr):
            rt = SatzSidecarRuntime(sgs_root=SGS_ROOT, store_path=base_dir / "planck_store.sqlite")
            rt.mail.pipeline.stop_worker()
            rt.stop_news_sync_worker()
            return rt

    @staticmethod
    def _payload(bundle: bytes) -> dict[str, Any]:
        return json.loads(satz_passwords.decrypt_portable_bundle(bundle, PASS).decode("utf-8"))

    def test_export_snapshot_and_fresh_import_opens_store(self) -> None:
        with mock.patch.object(satz_passwords, "keyring", self.kr_a):
            rt_a = self._runtime(self.temp_a, self.kr_a)
            try:
                rt_a.passwords.create_profile("Bundle Profile", "246810")
                self.assertEqual(rt_a.brain.backend, "store")
                rt_a.brain.upsert_entity(
                    "project",
                    "Project Helios",
                    summary="Synthetic project",
                    relationships=[{"type": "led_by", "target": "Elena Rostova", "role": "lead"}],
                )
                brain_dir = Path(rt_a.brain.brain_dir)
                (brain_dir / ".backup-0.48-20261229T000000Z").mkdir()
                (brain_dir / ".backup-0.48-20261229T000000Z" / "registry.yaml").write_text("x", encoding="utf-8")
                exported = export_bundle(rt_a)
                self.assertEqual(exported["brain_graph"], "included")
                bundle = base64.b64decode(exported["bundle_b64"])
                payload = self._payload(bundle)
                self.assertEqual(payload["meta"]["brain_graph"], "included")
                self.assertIn("brain_graph", payload)
                for rel in payload["brain_files"]:
                    self.assertFalse(rel.startswith(".backup-0.48-") or rel.rsplit("/", 1)[-1].startswith("brain_graph.sqlite"))

                with mock.patch.object(spb, "BRAIN_GRAPH_MAX_BYTES", 1024):
                    small = export_bundle(rt_a)
                self.assertEqual(small["brain_graph"], "skipped_too_large")
                small_payload = self._payload(base64.b64decode(small["bundle_b64"]))
                self.assertNotIn("brain_graph", small_payload)
                self.assertEqual(small_payload["meta"]["brain_graph"], "skipped_too_large")
                self.assertIn("registry.yaml", small_payload["brain_files"])
            finally:
                rt_a.close()

        with mock.patch.object(satz_passwords, "keyring", self.kr_b):
            rt_b = self._runtime(self.temp_b, self.kr_b)
            try:
                res = spb.import_profile_bundle(rt_b, bundle, PASS, local_pin="246810")
                self.assertEqual(res["import_action"], "create")
                self.assertEqual(res["brain_import"]["mode"], "installed")
                self.assertEqual(rt_b.brain.backend, "store")
                self.assertIsNotNone(rt_b.brain.get_entity("project-helios"))
                self.assertTrue(rt_b.brain.get_events("project-helios"))
                rels = rt_b.brain.get_relationships("project-helios")
                self.assertEqual([(r["type"], r["role"]) for r in rels], [("led_by", "lead")])
                self.assertIsNone(rt_b._brain_migration_last)  # no migration ran: the snapshot was installed
            finally:
                rt_b.close()


def export_bundle(rt: Any) -> dict[str, Any]:
    return spb.export_profile_bundle(rt, pin="246810", passphrase=PASS)


class TestWindowsFsyncSemantics(unittest.TestCase):
    """Re-runs the snapshot install and merge flows under Windows' fsync rule (EBADF on a read-only descriptor).

    The first 0.7.13 tag failed these flows on Windows CI only; this keeps macOS and Linux runs honest.
    """

    def test_install_and_merge_under_windows_fsync_rule(self) -> None:
        if os.name == "nt":
            self.skipTest("real Windows semantics already apply")
        import fcntl

        real_fsync = os.fsync

        def windows_like(fd: int) -> None:
            if (fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE) == os.O_RDONLY:
                raise OSError(9, "Bad file descriptor")
            real_fsync(fd)

        suite = unittest.TestSuite(
            [
                TestBrainBundleImport("test_new_to_fresh_installs_snapshot"),
                TestBrainBundleImport("test_new_to_new_merge_second_precision"),
                TestBrainBundleRuntime("test_export_snapshot_and_fresh_import_opens_store"),
            ]
        )
        result = unittest.TestResult()
        with mock.patch("os.fsync", side_effect=windows_like):
            suite.run(result)
        self.assertTrue(result.wasSuccessful(), [str(f[1])[-300:] for f in result.failures + result.errors])


if __name__ == "__main__":
    unittest.main()
