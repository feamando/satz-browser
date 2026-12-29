#!/usr/bin/env python3
"""v0.48 M3 migration tests (plan dev/plans/v0.48-brain-graph-store/v2.md §2.4). Synthetic legacy Brains only."""

from __future__ import annotations

import hashlib
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

SIDECAR_DIR = Path(__file__).resolve().parent
REPO_ROOT = SIDECAR_DIR.parent
SGS_ROOT = REPO_ROOT.parent / "sgs"
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))
if str(SGS_ROOT) not in sys.path:
    sys.path.insert(0, str(SGS_ROOT))

import satz_brain_migration as mig  # noqa: E402
import satz_brain_store as bstore  # noqa: E402
from satz_brain import SatzBrain, _dump_yaml  # noqa: E402


def _legacy(brain_dir: Path) -> SatzBrain:
    try:
        return SatzBrain(brain_dir, locked=False, backend="legacy")
    except TypeError:
        return SatzBrain(brain_dir, locked=False)


def _fingerprint(brain_dir: Path) -> dict[str, str]:
    """sha256 of every legacy file (registry, BRAIN.md, Markdown), ignoring migration artefacts."""
    out: dict[str, str] = {}
    for p in sorted(brain_dir.rglob("*")):
        rel = p.relative_to(brain_dir).as_posix()
        if not p.is_file() or rel.startswith(mig.BACKUP_PREFIX) or rel in (mig.STATE_FILE, mig.LOCK_FILE):
            continue
        if rel.startswith(mig.DB_NAME):
            continue
        out[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def _quirky_brain(brain_dir: Path) -> SatzBrain:
    b = _legacy(brain_dir)
    b.upsert_entity(entity_type="person", name="Ada Lovelace", summary="Mathematician and writer.", aliases=["Ada"], actor="test")
    b.upsert_entity(entity_type="organization", name="Analytical Engines Ltd", summary="Engine maker.", actor="test")
    b.upsert_entity(
        entity_type="person",
        name="Charles Babbage",
        summary="Engineer at Analytical Engines Ltd.",
        relationships=[{"type": "works_for", "target": "[[Analytical Engines Ltd]]"}],
        actor="mail",
    )
    b.upsert_entity(
        entity_type="account", name="Gmail", summary="Mail account.", attributes={"provider": "Gmail", "email": "a@example.org"}, actor="test"
    )
    b.upsert_entity(entity_type="story", name="Engine news", summary="A story.", attributes={"$source": "news:1", "$cluster_id": "c1"}, actor="news")
    b.upsert_entity(entity_type="document", name="Plan doc", summary="A document.", attributes={"$item_key": "drive:42"}, actor="drives")
    b.upsert_entity(entity_type="person", name="Иван Петров", summary="Коллега.", actor="test")
    b.upsert_entity(entity_type="place", name="Zürich Café", summary="A café.", actor="test")
    b.upsert_entity(entity_type="note", name="Passports", summary="Passport C01X00T47 for Anna.", actor="test")
    return b


def _generated_brain(brain_dir: Path, n: int) -> None:
    """Writes a legacy registry plus Markdown files directly (fast; upserting would rewrite the registry n times)."""
    b = _legacy(brain_dir)
    with b.lock:
        reg = b._load_registry(copy_for_write=True)
        ents = reg.setdefault("entities", {})
        folder = brain_dir / "Entities" / "People"
        folder.mkdir(parents=True, exist_ok=True)
        for i in range(n):
            slug = f"gen-person-{i:05d}"
            rel = f"Entities/People/{slug}.md"
            fm = {
                "type": "person",
                "name": f"Generated Person {i}",
                "slug": slug,
                "tier": 2,
                "status": "active",
                "summary": f"Synthetic person number {i}.",
                "aliases": [f"GP {i}"],
                "attributes": {"team": f"t{i % 9}"},
                "relationships": {"knows": [f"[[Generated Person {(i + 1) % n}]]"]},
                "created": "2026-12-01",
                "updated": "2026-12-01",
                "$events": [{"timestamp": "2026-12-01T10:00:00Z", "type": "entity_create", "actor": "gen", "summary": "created"}],
            }
            (brain_dir / rel).write_text(f"---\n{_dump_yaml(fm)}---\n\n# {fm['name']}\n\nBody {i}.\n", encoding="utf-8")
            ents[slug] = {
                "$type": "person",
                "$ref": rel,
                "name": fm["name"],
                "summary": fm["summary"],
                "aliases": fm["aliases"],
                "attributes": fm["attributes"],
                "updated": "2026-12-01",
                "tier": 2,
            }
        b._save_registry(reg)


class TestBrainMigration(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="satz_test_migration_"))
        self.brain_dir = self.tmp / "brain"
        self.brain_dir.mkdir()

    def tearDown(self) -> None:
        try:
            bstore.BrainStore.close_dir(self.brain_dir)
        except Exception:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _open(self) -> bstore.BrainStore:
        return bstore.BrainStore.for_dir(self.brain_dir)

    def test_quirky_brain_migrates_with_typed_relationships(self) -> None:
        legacy = _quirky_brain(self.brain_dir)
        n_legacy = len(legacy._load_registry()["entities"])
        before = _fingerprint(self.brain_dir)
        seen: list[tuple[int, int]] = []
        res = mig.migrate(self.brain_dir, progress=lambda d, t: seen.append((d, t)))
        self.assertEqual(res.outcome, "done", res.to_dict())
        self.assertEqual(res.source, "registry_v2")
        self.assertEqual(seen[-1], (n_legacy, n_legacy))
        self.assertEqual(_fingerprint(self.brain_dir), before, "legacy files must not change")
        store = self._open()
        self.assertEqual(store.count_entities(), n_legacy)
        rels = store.get_relationships("charles-babbage", direction="out")
        self.assertTrue(any(r.get("type") == "works_for" for r in rels), rels)
        self.assertGreaterEqual(res.counts.get("collapsed_slugs", 0), 1)  # the Cyrillic name became `entity`
        self.assertGreaterEqual(res.counts.get("sensitive", 0), 1)
        self.assertEqual(len(mig.list_backups(self.brain_dir)), 1)
        self.assertEqual(mig.migrate(self.brain_dir).outcome, "already")

    def test_failure_at_every_stage_rolls_back_and_keeps_legacy_identical(self) -> None:
        _quirky_brain(self.brain_dir)
        before = _fingerprint(self.brain_dir)
        import satz_brain_mapping

        real = satz_brain_mapping.legacy_to_row
        calls = {"n": 0}

        def flaky(*a, **k):
            calls["n"] += 1
            if calls["n"] == 4:
                raise ValueError("boom")
            return real(*a, **k)

        for patch_target, side in (
            ("satz_brain_mapping.legacy_to_row", flaky),
            ("satz_brain_migration._verify", mock.Mock(side_effect=mig.VerificationFailed("verify_entity_count"))),
            ("satz_brain_migration.take_backup", mock.Mock(side_effect=OSError("disk"))),
        ):
            calls["n"] = 0
            with mock.patch(patch_target, side_effect=side) if not isinstance(side, mock.Mock) else mock.patch(patch_target, side):
                res = mig.migrate(self.brain_dir, force_retry=True)
            self.assertEqual(res.outcome, "rolled_back", patch_target)
            self.assertFalse(mig.db_path(self.brain_dir).exists())
            self.assertFalse(Path(str(mig.db_path(self.brain_dir)) + mig.MIGRATING_SUFFIX).exists())
            self.assertEqual(_fingerprint(self.brain_dir), before, patch_target)
        self.assertEqual(mig.migrate(self.brain_dir, force_retry=True).outcome, "done")

    def test_abort_midway_and_leftover_migrating_file(self) -> None:
        _generated_brain(self.brain_dir, 600)
        res = mig.migrate(self.brain_dir, should_abort=lambda: True)
        self.assertEqual(res.outcome, "aborted")
        self.assertFalse(mig.db_path(self.brain_dir).exists())
        Path(str(mig.db_path(self.brain_dir)) + mig.MIGRATING_SUFFIX).write_bytes(b"leftover garbage")
        self.assertEqual(mig.migrate(self.brain_dir).outcome, "done")

    def test_truncated_registry_falls_back_to_markdown_scan(self) -> None:
        _generated_brain(self.brain_dir, 50)
        reg = self.brain_dir / "registry.yaml"
        reg.write_text(reg.read_text(encoding="utf-8")[:400] + "\n  broken: [unclosed", encoding="utf-8")
        res = mig.migrate(self.brain_dir)
        self.assertEqual(res.outcome, "done", res.to_dict())
        self.assertEqual(res.source, "md_scan")
        self.assertEqual(self._open().count_entities(), 50)

    def test_disk_space_preflight_and_retry_policy(self) -> None:
        _quirky_brain(self.brain_dir)
        small = shutil._ntuple_diskusage(total=10, used=9, free=1)  # type: ignore[attr-defined]
        with mock.patch("satz_brain_migration.shutil.disk_usage", return_value=small):
            self.assertEqual(mig.migrate(self.brain_dir).outcome, "skipped_disk_space")
        with mock.patch("satz_brain_migration._verify", side_effect=mig.VerificationFailed("verify_name_mismatch")):
            for _ in range(mig.MAX_SAME_FAILURES):
                self.assertEqual(mig.migrate(self.brain_dir).outcome, "rolled_back")
        self.assertTrue(mig.read_state(self.brain_dir).get("stopped"))
        self.assertTrue(mig.read_state(self.brain_dir).get("notice_pending"))
        self.assertEqual(mig.migrate(self.brain_dir).outcome, "stopped")
        mig.reset_retry_policy(self.brain_dir)
        self.assertEqual(mig.migrate(self.brain_dir).outcome, "done")
        self.assertFalse(mig.read_state(self.brain_dir).get("notice_pending"))

    def test_second_process_holding_the_lock_skips(self) -> None:
        _quirky_brain(self.brain_dir)
        import subprocess

        code = (
            "import sys, time; sys.path.insert(0, %r); import satz_brain_migration as m\n"
            "from pathlib import Path\n"
            "with m._process_lock(Path(%r), wait_s=1) as got:\n"
            "    print('LOCKED' if got else 'NO', flush=True); time.sleep(3)\n"
        ) % (str(SIDECAR_DIR), str(self.brain_dir))
        proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(proc.stdout.readline().strip(), "LOCKED")
            self.assertEqual(mig.migrate(self.brain_dir, lock_wait_s=0.5).outcome, "skipped_busy")
        finally:
            proc.wait(10)
        self.assertEqual(mig.migrate(self.brain_dir).outcome, "done")

    def test_new_profile_gets_a_store_directly(self) -> None:
        res = mig.migrate(self.brain_dir)
        self.assertEqual(res.outcome, "new_store")
        self.assertFalse(mig.needs_migration(self.brain_dir))

    def test_restore_previous_and_recover_corrupt(self) -> None:
        _quirky_brain(self.brain_dir)
        before = _fingerprint(self.brain_dir)
        self.assertEqual(mig.migrate(self.brain_dir).outcome, "done")
        (self.brain_dir / "registry.yaml").write_text("$schema: brain://registry/v2\nentities: {}\n", encoding="utf-8")
        out = mig.restore_previous(self.brain_dir)
        self.assertTrue(out["ok"], out)
        self.assertFalse(mig.db_path(self.brain_dir).exists())
        self.assertEqual(_fingerprint(self.brain_dir).get("registry.yaml"), before.get("registry.yaml"))
        self.assertEqual(mig.migrate(self.brain_dir).outcome, "stopped", "a restore stops automatic re-migration")
        mig.reset_retry_policy(self.brain_dir)
        self.assertEqual(mig.migrate(self.brain_dir).outcome, "done")
        bstore.BrainStore.close_dir(self.brain_dir)
        mig.db_path(self.brain_dir).write_bytes(b"not a database at all" * 100)
        res = mig.recover_corrupt(self.brain_dir)
        self.assertEqual(res.outcome, "recovered", res.to_dict())
        self.assertTrue(list(self.brain_dir.glob(mig.DB_NAME + ".corrupt-*")))

    def test_store_backend_after_migration_matches_legacy_and_scan_is_clean(self) -> None:
        legacy = _quirky_brain(self.brain_dir)
        slugs = list(legacy._load_registry()["entities"].keys())
        legacy_view = {s: legacy.get_entity(s) for s in slugs}
        self.assertEqual(mig.migrate(self.brain_dir).outcome, "done")
        sb = SatzBrain(self.brain_dir, locked=False, backend="store")
        self.assertEqual(getattr(sb, "backend", "store"), "store")
        for s in slugs:
            a, b = legacy_view[s], sb.get_entity(s)
            self.assertIsNotNone(b, "missing after migration")
            for key in ("name", "type", "summary"):
                if key in (a or {}):
                    self.assertEqual(" ".join(str(a[key]).split()), " ".join(str(b.get(key)).split()), key)
        scan = sb.scan_external_edits()
        changes = ("imported", "recreated", "new_imported", "registry_reimported", "registry_deleted")
        self.assertEqual(sum(int(scan.get(k) or 0) for k in changes), 0, scan)
        self.assertEqual(int(scan.get("errors") or 0), 0, scan)
        ent = sb.get_entity("ada-lovelace")
        md = self.brain_dir / str(ent.get("path") or ent.get("ref") or "")
        if md.is_file():
            text = md.read_text(encoding="utf-8").replace("Mathematician and writer.", "Mathematician, writer and analyst.")
            time.sleep(0.01)
            md.write_text(text, encoding="utf-8")
            scan2 = sb.scan_external_edits()
            self.assertEqual(int(scan2.get("imported") or 0), 1, scan2)
            self.assertIn("analyst", str(sb.get_entity("ada-lovelace").get("summary")))

    def test_orphan_files_from_before_the_migration_are_not_resurrected(self) -> None:
        _quirky_brain(self.brain_dir)
        orphan = self.brain_dir / "Entities" / "People" / "Deleted_Person.md"
        orphan.parent.mkdir(parents=True, exist_ok=True)
        orphan.write_text("---\ntype: person\nname: Deleted Person\nslug: deleted-person\nsummary: Gone.\n---\n\nOld body.\n", encoding="utf-8")
        old = time.time() - 3600
        os.utime(orphan, (old, old))
        self.assertEqual(mig.migrate(self.brain_dir).outcome, "done")
        sb = SatzBrain(self.brain_dir, locked=False, backend="store")
        scan = sb.scan_external_edits()
        self.assertEqual(int(scan.get("new_imported") or 0), 0, scan)
        self.assertGreaterEqual(int(scan.get("orphan_ignored") or 0), 1, scan)
        self.assertIsNone(sb.get_entity("deleted-person"))
        fresh = self.brain_dir / "Entities" / "People" / "New_Person.md"
        fresh.write_text("---\ntype: person\nname: New Person\nslug: new-person\nsummary: Added in an editor.\n---\n\nHello.\n", encoding="utf-8")
        self.assertEqual(int(sb.scan_external_edits().get("new_imported") or 0), 1)
        self.assertIsNotNone(sb.get_entity("new-person"))

    def test_windows_semantics_fsync_needs_write_handle_and_failed_build_closes_store(self) -> None:
        """Regression for the 0.7.13 Windows CI failure (every migration rolled back with OSError)."""
        _quirky_brain(self.brain_dir)
        real_fsync = os.fsync

        def windows_like_fsync(fd: int) -> None:
            # Windows' _commit() fails with EBADF on a read-only descriptor.
            import fcntl

            if (fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE) == os.O_RDONLY:
                raise OSError(9, "Bad file descriptor")
            real_fsync(fd)

        if os.name != "nt":
            with mock.patch("satz_brain_migration.os.fsync", side_effect=windows_like_fsync):
                self.assertEqual(mig.migrate(self.brain_dir).outcome, "done")
            bstore.BrainStore.close_dir(self.brain_dir)
            mig._remove_db_files(mig.db_path(self.brain_dir))

        opened: list[bstore.BrainStore] = []
        real_init = bstore.BrainStore.__init__

        def tracking_init(self_store, *a, **k):
            real_init(self_store, *a, **k)
            opened.append(self_store)

        with mock.patch.object(bstore.BrainStore, "__init__", tracking_init), mock.patch(
            "satz_brain_mapping.legacy_to_row", side_effect=ValueError("boom")
        ):
            res = mig.migrate(self.brain_dir, force_retry=True)
        self.assertEqual(res.outcome, "rolled_back")
        self.assertTrue(opened, "the build opened a store")
        self.assertTrue(all(s.closed for s in opened), "a failed build must close its store before cleanup")
        self.assertFalse(Path(str(mig.db_path(self.brain_dir)) + mig.MIGRATING_SUFFIX).exists())

    def test_two_slugs_sharing_one_file_are_split(self) -> None:
        _quirky_brain(self.brain_dir)
        b = _legacy(self.brain_dir)
        with b.lock:
            reg = b._load_registry(copy_for_write=True)
            ada = dict(reg["entities"]["ada-lovelace"])
            ada["name"] = "Ada Lovelace (copy)"
            reg["entities"]["ada-lovelace-copy"] = ada
            b._save_registry(reg)
        res = mig.migrate(self.brain_dir)
        self.assertEqual(res.outcome, "done", res.to_dict())
        self.assertEqual(res.counts.get("shared_ref_split"), 1)

    def test_time_budgets(self) -> None:
        for n, budget in ((2000, 3.0), (10000, 15.0)):
            d = self.tmp / f"b{n}"
            d.mkdir()
            _generated_brain(d, n)
            t0 = time.perf_counter()
            res = mig.migrate(d)
            secs = time.perf_counter() - t0
            print(f"\n[migration] {n} entities: {secs:.2f}s outcome={res.outcome} counts={res.counts}")
            self.assertEqual(res.outcome, "done", res.to_dict())
            # The plan budget applies on a user machine (measured in scripts/bench_brain_store.py). Shared CI runners
            # vary several-fold (2,000 entities took 7.7 s and 13.2 s on the same Windows runner image), so CI only
            # guards against pathological slowdowns.
            ci_factor = 10.0 if os.environ.get("CI") else 1.0
            self.assertLess(secs, budget * ci_factor)
            bstore.BrainStore.close_dir(d)


if __name__ == "__main__":
    unittest.main()


class TestRuntimeMigration(unittest.TestCase):
    """The unlock path with `brain.graph_store` on (plan v2 §2.4, §2.12)."""

    def setUp(self) -> None:
        from satz_models import SatzSidecarRuntime

        self.prev_flag = os.environ.get("SATZ_BRAIN_GRAPH_STORE")
        self.prev_backend = os.environ.pop("SATZ_BRAIN_BACKEND", None)
        os.environ["SATZ_BRAIN_GRAPH_STORE"] = "0"
        self.tmp = Path(tempfile.mkdtemp(prefix="satz_test_rt_migration_"))
        self.rt = SatzSidecarRuntime(sgs_root=SGS_ROOT, store_path=self.tmp / "planck_store.sqlite", evals_dir=self.tmp / "evals")
        self.rt.mail.pipeline.stop_worker()
        self.rt.passwords.create_profile("Migrating User", "123456")
        self.rt._refresh_active_profile_brain()
        self.assertEqual(getattr(self.rt.brain, "backend", "legacy"), "legacy")
        for i in range(30):
            self.rt.brain.upsert_entity(entity_type="person", name=f"Person {i}", summary=f"Synthetic person {i}.", actor="test")

    def tearDown(self) -> None:
        try:
            self.rt.close()
        except Exception:
            pass
        for key, val in (("SATZ_BRAIN_GRAPH_STORE", self.prev_flag), ("SATZ_BRAIN_BACKEND", self.prev_backend)):
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _refresh_capturing(self) -> list[dict]:
        events: list[dict] = []
        self.rt._unlock_progress_tls.callback = events.append
        try:
            self.rt._refresh_active_profile_brain()
        finally:
            self.rt._unlock_progress_tls.callback = None
        return events

    def test_unlock_migrates_streams_progress_and_reports_health(self) -> None:
        os.environ["SATZ_BRAIN_GRAPH_STORE"] = "1"
        events = self._refresh_capturing()
        self.assertEqual(self.rt.brain.backend, "store")
        upgrade = [e for e in events if e.get("step") == "brain_upgrade"]
        self.assertTrue(upgrade and upgrade[-1].get("count") == upgrade[-1].get("total"), events)
        self.assertEqual(self.rt.brain.get_entity("person-7")["name"], "Person 7")
        h = self.rt._brain_health()
        self.assertEqual(h["backend"], "store")
        self.assertEqual(h["migration"]["state"], "done")
        rows = self.rt.telemetry.export_pending_batch(limit=200).get("events") or []
        mig_rows = [r for r in rows if r.get("subsystem") == "brain" and r.get("event_name") == "migration"]
        self.assertTrue(mig_rows)
        self.assertNotIn("Person 7", str(mig_rows))
        # A second unlock does not migrate again.
        self.assertFalse([e for e in self._refresh_capturing() if e.get("step") == "brain_upgrade"])

    def test_failed_migration_keeps_legacy_shows_notice_then_restore_and_retry(self) -> None:
        os.environ["SATZ_BRAIN_GRAPH_STORE"] = "1"
        with mock.patch("satz_brain_migration._verify", side_effect=mig.VerificationFailed("verify_summary_mismatch")):
            self._refresh_capturing()
        self.assertEqual(self.rt.brain.backend, "legacy")
        h = self.rt._brain_health()
        self.assertTrue(h["migration"]["notice_pending"])
        self.assertEqual(h["migration"]["failed_check"], "verify_summary_mismatch")
        self.assertTrue(self.rt.brain_ack_notice()["ok"])
        self.assertFalse(self.rt._brain_health()["migration"]["notice_pending"])
        self.assertTrue(self.rt.brain_retry_upgrade()["ok"])
        self.assertEqual(self.rt.brain.backend, "store")
        self.assertEqual(self.rt.brain_restore_previous(confirm=False)["error"], "confirm_required")
        out = self.rt.brain_restore_previous(confirm=True)
        self.assertTrue(out["ok"], out)
        self.assertEqual(self.rt.brain.backend, "legacy")
        self._refresh_capturing()
        self.assertEqual(self.rt.brain.backend, "legacy", "a user restore is not undone at the next unlock")
