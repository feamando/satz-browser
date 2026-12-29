#!/usr/bin/env python3
"""
v0.48 M1 tests for the Brain graph store (sidecar/satz_brain_store.py), synthetic data only:
- CRUD, versions, soft and hard delete, unique ref
- aliases with Unicode casefold, slugify_unicode, ascii_file_stem
- FTS search (unicode61 summaries, trigram names incl. CJK, 2-char CJK terms)
- relationships both directions and late resolution, events, proposals, vectors
- write_counter, close_dir/for_dir, concurrency, second process, crash safety, backup
- capability_check and upsert latency at 10,000 entities
"""

from __future__ import annotations

import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from pathlib import Path

import numpy as np

SIDECAR_DIR = Path(__file__).resolve().parent
REPO_ROOT = SIDECAR_DIR.parent
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

import satz_brain_store as bs  # noqa: E402
from satz_brain_store import (  # noqa: E402
    BrainLocked,
    BrainStore,
    ascii_file_stem,
    capability_check,
    normalize_alias,
    slugify_unicode,
)


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))]


def _child_env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SIDECAR_DIR) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONUTF8"] = "1"
    return env


class _StoreCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="satz-brain-store-"))
        self.brain_dir = self.tmp / "brain"
        self.store = BrainStore.for_dir(self.brain_dir)

    def tearDown(self) -> None:
        BrainStore.close_dir(self.brain_dir)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _ent(self, tx, slug: str, name: str, etype: str = "person", **extra) -> int:
        return self.store.upsert_entity_row(tx, {"slug": slug, "type": etype, "name": name, **extra})


class TestCrud(_StoreCase):
    def test_create_update_versions_and_json(self) -> None:
        with self.store.write() as tx:
            v1 = self._ent(tx, "p1", "Person One", summary="first", attributes_json={"city": "Berlin"}, tags_json=["a"])
        self.assertEqual(v1, 1)
        rec = self.store.get_entity("p1")
        self.assertEqual(rec["attributes_json"], {"city": "Berlin"})
        self.assertEqual(rec["tags_json"], ["a"])
        created = rec["created_at"]
        with self.store.write() as tx:
            v2 = self.store.upsert_entity_row(tx, {"slug": "p1", "summary": "second"})
        self.assertEqual(v2, 2)
        rec = self.store.get_entity("p1")
        self.assertEqual(rec["summary"], "second")
        self.assertEqual(rec["name"], "Person One")  # absent keys keep stored values
        self.assertEqual(rec["attributes_json"], {"city": "Berlin"})
        self.assertEqual(rec["created_at"], created)
        self.assertEqual(rec["version"], 2)

    def test_unknown_column_and_missing_fields(self) -> None:
        with self.assertRaises(bs.BrainStoreError):
            with self.store.write() as tx:
                self.store.upsert_entity_row(tx, {"slug": "x", "type": "t", "name": "n", "bogus": 1})
        with self.assertRaises(bs.BrainStoreError):
            with self.store.write() as tx:
                self.store.upsert_entity_row(tx, {"slug": "x"})
        self.assertIsNone(self.store.get_entity("x"))

    def test_soft_delete_revive_and_hard_delete(self) -> None:
        with self.store.write() as tx:
            self._ent(tx, "acme", "Acme Corp", "org", summary="widgets maker")
            self.store.set_aliases(tx, "acme", ["Acme Corp", "Acme"])
            self._ent(tx, "bob", "Bob")
            self.store.set_relationships(tx, "bob", [{"type": "works_for", "target": "Acme"}])
            self.store.put_vector(tx, "acme", "m:1", "h", np.ones(8))
        with self.store.write() as tx:
            self.assertTrue(self.store.delete_entity(tx, "acme"))
        self.assertIsNone(self.store.get_entity("acme"))
        self.assertIsNotNone(self.store.get_entity("acme", include_deleted=True))
        self.assertEqual(self.store.search("widgets"), [])
        self.assertEqual(self.store.resolve_alias("acme"), [])
        self.assertEqual(self.store.count_entities(), 1)
        self.assertEqual(self.store.count_entities(include_deleted=True), 2)
        with self.store.write() as tx:
            v = self.store.upsert_entity_row(tx, {"slug": "acme"})
        self.assertEqual(v, 3)
        self.assertEqual([s for s, _ in self.store.search("acme")], ["acme"])
        self.assertEqual(self.store.resolve_alias("ACME"), ["acme"])
        with self.store.write() as tx:
            self.assertTrue(self.store.delete_entity(tx, "acme", soft=False))
        self.assertIsNone(self.store.get_entity("acme", include_deleted=True))
        self.assertEqual(self.store.get_vectors("m:1"), {})
        rels = self.store.get_relationships("bob")
        self.assertEqual(len(rels), 1)
        self.assertIsNone(rels[0]["dst"])
        self.assertEqual(rels[0]["target"], "Acme")

    def test_unique_ref(self) -> None:
        with self.store.write() as tx:
            self._ent(tx, "a", "A", ref="people/a.md")
        with self.assertRaises(sqlite3.IntegrityError):
            with self.store.write() as tx:
                self._ent(tx, "b", "B", ref="people/a.md")
        with self.store.write() as tx:
            self.store.delete_entity(tx, "a")
            self._ent(tx, "b", "B", ref="people/a.md")
        self.assertEqual(self.store.get_entity("b")["ref"], "people/a.md")

    def test_iter_and_count(self) -> None:
        with self.store.write() as tx:
            for i in range(30):
                self._ent(tx, f"e{i:02d}", f"E {i}", "person" if i % 2 else "org", updated_at=1000.0 + i)
        self.assertEqual(self.store.count_entities(), 30)
        self.assertEqual(self.store.count_entities(type="org"), 15)
        rows = list(self.store.iter_entities(limit=5))
        self.assertEqual([r["slug"] for r in rows], ["e29", "e28", "e27", "e26", "e25"])
        rows = list(self.store.iter_entities(type="person", since=1020.0, order="updated_asc"))
        self.assertEqual([r["slug"] for r in rows], ["e21", "e23", "e25", "e27", "e29"])
        self.assertEqual(len(list(self.store.iter_entities(limit=10, offset=25))), 5)

    def test_effective_tier(self) -> None:
        now = 2_000_000_000.0
        self.assertEqual(BrainStore.effective_tier({"type": "person", "tier_base": 1}, now), 1)
        self.assertEqual(BrainStore.effective_tier({"type": "story", "tier_base": 2}, now), 2)
        self.assertEqual(BrainStore.effective_tier({"type": "story", "tier_base": 2, "pinned": 1}, now), 1)
        note = {"type": "note", "tier_base": 2, "attributes_json": {"note_id": "n1"}, "updated_at": now - 3600}
        self.assertEqual(BrainStore.effective_tier(note, now), 1)
        note["updated_at"] = now - 30 * 86400
        self.assertEqual(BrainStore.effective_tier(note, now), 2)
        note["pinned"] = 1
        self.assertEqual(BrainStore.effective_tier(note, now), 1)

    def test_meta_and_nested_write(self) -> None:
        with self.store.write() as tx:
            self.store.set_meta(tx, "migrated_from", "none")
            with self.store.write() as inner:
                self.assertIs(inner, tx)
                self.store.set_meta(inner, "mirror_dirty_since", 12.5)
        self.assertEqual(self.store.get_meta("migrated_from"), "none")
        self.assertEqual(self.store.get_meta("mirror_dirty_since"), "12.5")
        self.assertEqual(self.store.get_meta("schema_version"), str(bs.SCHEMA_VERSION))
        self.assertIsNone(self.store.get_meta("nope"))


class TestAliasesAndSlugs(_StoreCase):
    def test_normalize_alias(self) -> None:
        self.assertEqual(normalize_alias("  Straße   Nord "), "strasse nord")
        self.assertEqual(normalize_alias("José"), normalize_alias("José"))
        self.assertEqual(normalize_alias("ИВАН Петров"), "иван петров")

    def test_alias_casefold_resolution(self) -> None:
        with self.store.write() as tx:
            self._ent(tx, "strasse", "Hauptstraße", "place")
            self.store.set_aliases(tx, "strasse", ["Hauptstraße", "hauptstrasse"])
            self._ent(tx, "jose", "José García")
            self.store.set_aliases(tx, "jose", ["José García"])
            self._ent(tx, "ivan", "Иван Петров")
            self.store.set_aliases(tx, "ivan", ["Иван Петров"])
        self.assertEqual(self.store.get_aliases("strasse", normalized=True), ["hauptstrasse"])
        self.assertEqual(self.store.resolve_alias("HAUPTSTRASSE"), ["strasse"])
        self.assertEqual(self.store.resolve_alias("JOSÉ GARCÍA"), ["jose"])
        self.assertEqual(self.store.resolve_alias("иван   ПЕТРОВ"), ["ivan"])
        self.assertEqual(self.store.get_aliases("ivan"), ["Иван Петров"])

    def test_slugify_unicode(self) -> None:
        self.assertEqual(slugify_unicode("Иван Петров", "person"), "иван-петров")
        self.assertEqual(slugify_unicode("東京", "place"), "東京")
        self.assertEqual(slugify_unicode("José", "person"), "josé")
        self.assertEqual(slugify_unicode("Ｆｕｌｌ Width", "org"), "full-width")
        self.assertRegex(slugify_unicode("", "person"), r"^person-[0-9a-f]{8}$")
        self.assertRegex(slugify_unicode("!!! ???", "order"), r"^order-[0-9a-f]{8}$")
        self.assertLessEqual(len(slugify_unicode("ж" * 200, "person")), 64)

    def test_ascii_file_stem(self) -> None:
        self.assertEqual(ascii_file_stem("josé-garcía", "person"), "jose-garcia")
        self.assertRegex(ascii_file_stem("東京", "place"), r"^place-[0-9a-f]{8}$")
        self.assertRegex(ascii_file_stem("иван-петров", "person"), r"^person-[0-9a-f]{8}$")
        self.assertLessEqual(len(ascii_file_stem("a" * 100, "person")), 60)


class TestSearch(_StoreCase):
    def setUp(self) -> None:
        super().setUp()
        with self.store.write() as tx:
            self._ent(tx, "tokyo-tower", "東京タワー", "place", summary="Observation tower")
            self._ent(tx, "tokyo", "東京", "place", summary="Capital city")
            self._ent(tx, "ivan", "Иван Петров", summary="Ingénieur at Acme Robotics")
            self.store.set_aliases(tx, "ivan", ["Иван Петров", "Vanya"])
            self._ent(tx, "acme", "Acme Robotics", "org", summary="Robots for warehouses")
            self.store.set_aliases(tx, "acme", ["Acme Robotics", "Acme"])
            self.store.set_body_head(tx, "acme", "Founded in Munich. Makes palletizing arms.")

    def test_summary_and_body_fts(self) -> None:
        self.assertIn("acme", [s for s, _ in self.store.search("warehouses")])
        self.assertIn("acme", [s for s, _ in self.store.search("palletizing")])
        self.assertIn("ivan", [s for s, _ in self.store.search("ingenieur")])  # diacritics removed
        self.assertEqual(self.store.get_body_head("acme")[:7], "Founded")

    def test_alias_and_trigram(self) -> None:
        self.assertEqual(self.store.search("acme")[0][0], "acme")
        self.assertEqual(self.store.search("петров")[0][0], "ivan")
        self.assertEqual(self.store.search("VANYA")[0][0], "ivan")
        self.assertEqual(self.store.search("botic")[0][0], "acme")  # substring via trigram

    def test_cjk_trigram_and_short_terms(self) -> None:
        self.assertEqual([s for s, _ in self.store.search("京タワ")], ["tokyo-tower"])
        two = [s for s, _ in self.store.search("東京")]
        self.assertEqual(set(two), {"tokyo", "tokyo-tower"})
        self.assertEqual([s for s, _ in self.store.search("ワー")], ["tokyo-tower"])

    def test_types_and_limit(self) -> None:
        self.assertEqual(self.store.search("acme", types=["person"])[0][0], "ivan")
        self.assertEqual(self.store.search("acme", types=[]), [])
        self.assertEqual(len(self.store.search("a", limit=1)), 1)
        self.assertEqual(self.store.search("   "), [])
        self.assertIsInstance(self.store.search('"weird" AND (*'), list)

    def test_reindex_on_update(self) -> None:
        with self.store.write() as tx:
            self.store.upsert_entity_row(tx, {"slug": "acme", "summary": "Drones now"})
        self.assertNotIn("acme", [s for s, _ in self.store.search("warehouses")])
        self.assertIn("acme", [s for s, _ in self.store.search("drones")])
        self.assertIn("acme", [s for s, _ in self.store.search("palletizing")])  # body head kept


class TestGraph(_StoreCase):
    def test_relationships_both_directions_and_resolve(self) -> None:
        with self.store.write() as tx:
            self._ent(tx, "bob", "Bob Example")
            n = self.store.set_relationships(
                tx,
                "bob",
                [
                    {"type": "works_for", "target": "Initech", "role": "engineer", "since": "2024-01"},
                    {"type": "knows", "target": "alice"},
                    {"type": "knows", "target": "alice", "metadata": {"via": "mail"}},
                ],
                source="mail",
            )
        self.assertEqual(n, 2)
        out = {r["type"]: r for r in self.store.get_relationships("bob")}
        self.assertIsNone(out["works_for"]["dst"])
        self.assertEqual(out["works_for"]["role"], "engineer")
        self.assertEqual(out["knows"]["metadata"], {"via": "mail"})
        self.assertEqual(out["knows"]["source"], "mail")
        with self.store.write() as tx:
            self._ent(tx, "initech", "Initech LLC", "org")
            self.store.set_aliases(tx, "initech", ["Initech LLC", "Initech"])
            self._ent(tx, "alice", "Alice")
            self.assertEqual(self.store.resolve_relationship_targets(tx), 2)
        incoming = self.store.get_relationships("initech", direction="in")
        self.assertEqual([(r["src"], r["type"], r["direction"]) for r in incoming], [("bob", "works_for", "in")])
        with self.store.write() as tx:
            self.store.add_relationship(tx, "initech", {"type": "employs", "target": "Bob Example", "dst": "bob"})
        both = self.store.get_relationships("bob", direction="both")
        self.assertEqual(sorted((r["direction"], r["type"]) for r in both), [("in", "employs"), ("out", "knows"), ("out", "works_for")])
        self.assertEqual(len(self.store.get_relationships("bob", type="knows")), 1)
        with self.store.write() as tx:
            self.store.set_relationships(tx, "bob", [{"type": "knows", "target": "alice"}])
        self.assertEqual(len(self.store.get_relationships("bob")), 1)
        self.assertEqual(self.store.get_relationships("bob")[0]["dst"], "alice")  # resolved inline

    def test_events_order(self) -> None:
        with self.store.write() as tx:
            self._ent(tx, "e", "E")
            for i in range(5):
                self.store.append_event(tx, "e", "entity_update", "test", f"s{i}", changes=[{"k": i}], ts=100.0 + i)
            self.store.append_event(tx, "e", "entity_update", "test", "same-ts", ts=104.0)
        ev = self.store.get_events("e", limit=3)
        self.assertEqual([x["summary"] for x in ev], ["same-ts", "s4", "s3"])
        self.assertEqual(ev[1]["changes"], [{"k": 4}])
        self.assertEqual(len(self.store.get_events("e")), 6)

    def test_proposals_persist_across_close(self) -> None:
        with self.store.write() as tx:
            self.store.put_proposal(tx, "p1", {"kind": "merge", "a": "x"})
            self.store.put_proposal(tx, "p2", {"kind": "link"})
            self.assertTrue(self.store.set_proposal_status(tx, "p2", "accepted"))
        BrainStore.close_dir(self.brain_dir)
        self.store = BrainStore.for_dir(self.brain_dir)
        self.assertEqual(self.store.get_proposal("p1")["payload"], {"kind": "merge", "a": "x"})
        self.assertEqual([p["id"] for p in self.store.list_proposals()], ["p1"])
        self.assertEqual([p["id"] for p in self.store.list_proposals("accepted")], ["p2"])
        self.assertEqual(len(self.store.list_proposals(None)), 2)
        self.assertIsNone(self.store.get_proposal("nope"))


class TestVectors(_StoreCase):
    def test_round_trip_and_stale(self) -> None:
        rng = np.random.default_rng(7)
        vecs = {f"v{i}": rng.normal(size=384).astype(np.float32) for i in range(20)}
        with self.store.write() as tx:
            for slug, vec in vecs.items():
                self._ent(tx, slug, slug.upper(), "note")
                self.store.put_vector(tx, slug, "planck:abc123", "sha-" + slug, vec)
        got = self.store.get_vectors("planck:abc123")
        self.assertEqual(len(got), 20)
        worst = 0.0
        for a in vecs:
            fa = vecs[a] / np.linalg.norm(vecs[a])
            self.assertAlmostEqual(float(np.linalg.norm(got[a][1])), 1.0, places=4)
            self.assertGreater(float(np.dot(fa, got[a][1])), 0.98)
            for b in list(vecs)[:5]:
                fb = vecs[b] / np.linalg.norm(vecs[b])
                worst = max(worst, abs(float(np.dot(fa, fb)) - float(np.dot(got[a][1], got[b][1]))))
        self.assertLess(worst, 0.02)
        self.assertEqual(set(self.store.get_vectors("planck:abc123", ["v1", "v2", "zz"])), {"v1", "v2"})
        wanted = {s: "sha-" + s for s in vecs}
        wanted["v3"] = "changed"
        wanted["v99"] = "new"
        self.assertEqual(self.store.missing_or_stale_vectors("planck:abc123", wanted), ["v3", "v99"])
        self.assertEqual(len(self.store.missing_or_stale_vectors("planck:new", wanted)), 21)
        with self.store.write() as tx:
            self.assertEqual(self.store.delete_vectors(tx, "planck:abc123"), 20)
        self.assertEqual(self.store.get_vectors("planck:abc123"), {})

    def test_invalid_vector(self) -> None:
        with self.store.write() as tx:
            self._ent(tx, "z", "Z")
        for bad in (np.zeros(4), np.array([np.nan, 1.0]), np.array([])):
            with self.assertRaises(bs.BrainStoreError):
                with self.store.write() as tx:
                    self.store.put_vector(tx, "z", "m", "h", bad)


class TestLifecycle(_StoreCase):
    def test_write_counter(self) -> None:
        start = self.store.write_counter()
        for i in range(3):
            with self.store.write() as tx:
                self._ent(tx, f"c{i}", "C")
        self.assertEqual(self.store.write_counter(), start + 3)
        with self.assertRaises(ValueError):
            with self.store.write() as tx:
                self._ent(tx, "rolled", "R")
                raise ValueError("boom")
        self.assertEqual(self.store.write_counter(), start + 3)
        self.assertIsNone(self.store.get_entity("rolled"))

    def test_close_dir_then_calls_raise_and_reopen(self) -> None:
        with self.store.write() as tx:
            self._ent(tx, "keep", "Keep")
        old = self.store
        self.assertIs(BrainStore.for_dir(self.brain_dir), old)
        before = bs.write_after_close_count()
        self.assertTrue(BrainStore.close_dir(self.brain_dir))
        self.assertTrue(old.closed)
        with self.assertRaises(BrainLocked):
            with old.write() as tx:
                pass
        self.assertEqual(bs.write_after_close_count(), before + 1)
        with self.assertRaises(BrainLocked):
            old.get_entity("keep")
        with self.assertRaises(BrainLocked):
            old.search("keep")
        self.assertTrue(old.diagnostics()["closed"])
        self.assertFalse(os.path.exists(str(old.db_path) + "-wal") and os.path.getsize(str(old.db_path) + "-wal") > 0)
        self.store = BrainStore.for_dir(self.brain_dir)
        self.assertIsNot(self.store, old)
        self.assertEqual(self.store.get_entity("keep")["name"], "Keep")

    def test_tx_after_block_is_dead(self) -> None:
        with self.store.write() as tx:
            pass
        with self.assertRaises(bs.BrainStoreError):
            self.store.set_meta(tx, "k", "v")

    def test_diagnostics_counts_only(self) -> None:
        with self.store.write() as tx:
            self._ent(tx, "secret-slug", "Secret Person Name", summary="hidden text")
            self.store.set_aliases(tx, "secret-slug", ["Secret Alias"])
        diag = self.store.diagnostics()
        for key in ("entities", "relationships", "events", "vectors", "proposals", "schema_version", "journal_mode", "write_counter", "db_size_bytes", "closed"):
            self.assertIn(key, diag)
        self.assertEqual(diag["entities"], 1)
        self.assertEqual(diag["journal_mode"], "wal")
        blob = repr(diag).lower()
        for needle in ("secret", "hidden"):
            self.assertNotIn(needle, blob)
        self.assertTrue(self.store.quick_check())
        self.assertTrue(self.store.integrity_check())

    def test_journal_mode_delete_override(self) -> None:
        other = BrainStore(self.tmp / "remote", journal_mode="delete")
        try:
            self.assertEqual(other.diagnostics()["journal_mode"], "delete")
            with other.write() as tx:
                other.upsert_entity_row(tx, {"slug": "r", "type": "t", "name": "R"})
            self.assertEqual(other.get_entity("r")["name"], "R")
        finally:
            other.close()

    def test_db_path_override(self) -> None:
        target = self.brain_dir / "brain_graph.sqlite.migrating"
        mig = BrainStore(self.brain_dir, db_path=target)
        try:
            with mig.write() as tx:
                mig.upsert_entity_row(tx, {"slug": "m", "type": "t", "name": "M"})
            self.assertTrue(target.exists())
            self.assertIsNone(self.store.get_entity("m"))
        finally:
            mig.close()

    def test_capability_check_keys(self) -> None:
        cap = capability_check()
        for key in ("ok", "missing", "sqlite_version", "fts5", "trigram", "json1", "wal", "yaml_c_loader"):
            self.assertIn(key, cap)
        self.assertTrue(cap["ok"], cap["missing"])
        self.assertIs(capability_check()["ok"], cap["ok"])


class TestConcurrencyAndDurability(_StoreCase):
    def test_reader_latency_during_write_burst(self) -> None:
        with self.store.write() as tx:
            for i in range(200):
                self._ent(tx, f"seed{i}", f"Seed Person {i}", summary=f"seed summary {i}")
        latencies: list[float] = []
        done = threading.Event()
        errors: list[BaseException] = []

        def reader() -> None:
            try:
                i = 0
                while not done.is_set():
                    t0 = time.perf_counter()
                    self.store.get_entity(f"seed{i % 200}")
                    self.store.search("seed")
                    latencies.append((time.perf_counter() - t0) * 1000.0)
                    i += 1
            except BaseException as exc:  # pragma: no cover
                errors.append(exc)

        th = threading.Thread(target=reader)
        th.start()
        t0 = time.perf_counter()
        try:
            for i in range(1000):
                with self.store.write() as tx:
                    self._ent(tx, f"burst{i}", f"Burst {i}", summary="burst row")
        finally:
            done.set()
            th.join()
        burst_s = time.perf_counter() - t0
        self.assertFalse(errors)
        p95 = _p95(latencies)
        print(
            f"\n[brain-store] reader during 1000-tx burst: reads={len(latencies)} p95={p95:.2f}ms "
            f"max={max(latencies):.2f}ms burst={burst_s * 1000:.0f}ms",
            flush=True,
        )
        self.assertGreater(len(latencies), 10)
        self.assertLess(p95, 20.0 * (10.0 if os.environ.get("CI") else 1.0))  # CI runners: pathological guard only
        self.assertEqual(self.store.count_entities(), 1200)

    def test_second_process_writes(self) -> None:
        script = textwrap.dedent(
            """
            import sys
            from pathlib import Path
            from satz_brain_store import BrainStore
            s = BrainStore.for_dir(Path(sys.argv[1]))
            for i in range(300):
                with s.write() as tx:
                    s.upsert_entity_row(tx, {"slug": f"child{i}", "type": "t", "name": f"Child {i}"})
            BrainStore.close_dir(Path(sys.argv[1]))
            print("CHILD_OK")
            """
        )
        proc = subprocess.Popen(
            [sys.executable, "-c", script, str(self.brain_dir)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=_child_env(),
        )
        start = self.store.write_counter()
        for i in range(300):
            with self.store.write() as tx:
                self._ent(tx, f"parent{i}", f"Parent {i}")
        out, err = proc.communicate(timeout=120)
        self.assertEqual(proc.returncode, 0, err[-2000:])
        self.assertIn("CHILD_OK", out)
        self.assertEqual(self.store.count_entities(), 600)
        self.assertEqual(self.store.write_counter(), start + 600)

    def test_crash_mid_transaction(self) -> None:
        crash_dir = self.tmp / "crash"
        script = textwrap.dedent(
            """
            import sys, time
            from pathlib import Path
            from satz_brain_store import BrainStore
            s = BrainStore.for_dir(Path(sys.argv[1]))
            with s.write() as tx:
                for i in range(50):
                    s.upsert_entity_row(tx, {"slug": f"committed{i}", "type": "t", "name": f"C {i}"})
            ctx = s.write()
            tx = ctx.__enter__()
            for i in range(5000):
                s.upsert_entity_row(tx, {"slug": f"pending{i}", "type": "t", "name": f"P {i}", "summary": "x" * 200})
            print("IN_TX", flush=True)
            time.sleep(60)
            """
        )
        proc = subprocess.Popen(
            [sys.executable, "-c", script, str(crash_dir)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=_child_env(),
        )
        line = ""
        try:
            line = proc.stdout.readline() if proc.stdout else ""
        finally:
            if sys.platform == "win32":
                proc.kill()
            else:
                os.kill(proc.pid, signal.SIGKILL)
            proc.wait(timeout=30)
            child_err = proc.stderr.read() if proc.stderr else ""
            for f in (proc.stdout, proc.stderr):
                if f:
                    f.close()
        self.assertEqual(line.strip(), "IN_TX", child_err[-2000:])
        self.assertNotEqual(proc.returncode, 0)  # killed, not a clean exit
        reopened = BrainStore.for_dir(crash_dir)
        try:
            self.assertTrue(reopened.quick_check())
            self.assertEqual(reopened.count_entities(), 50)
            self.assertIsNotNone(reopened.get_entity("committed49"))
            self.assertIsNone(reopened.get_entity("pending0"))
            self.assertEqual(reopened.search("pending"), [])
            with reopened.write() as tx:
                reopened.upsert_entity_row(tx, {"slug": "after", "type": "t", "name": "After"})
            self.assertEqual(reopened.count_entities(), 51)
        finally:
            BrainStore.close_dir(crash_dir)

    def test_backup_under_concurrent_writes(self) -> None:
        with self.store.write() as tx:
            self.store.set_meta(tx, "n", 0)
            self._ent(tx, "vec", "Vec")
            self.store.put_vector(tx, "vec", "m:1", "h", np.arange(1, 17, dtype=np.float32))
        stop = threading.Event()

        def writer() -> None:
            i = 0
            while not stop.is_set() and i < 3000:
                with self.store.write() as tx:
                    self._ent(tx, f"bk{i}", f"Backup {i}", summary="row " * 20)
                    self.store.set_meta(tx, "n", i + 1)
                i += 1

        th = threading.Thread(target=writer)
        th.start()
        try:
            time.sleep(0.05)
            snaps = []
            for k in range(3):
                dest = self.tmp / f"snap{k}.sqlite"
                self.store.backup_to(dest)
                snaps.append(dest)
            stripped = self.store.backup_to(self.tmp / "stripped.sqlite", strip_vectors=True)
        finally:
            stop.set()
            th.join()
        for dest in snaps + [stripped]:
            con = sqlite3.connect(str(dest))
            try:
                self.assertEqual(con.execute("PRAGMA quick_check").fetchone()[0], "ok")
                self.assertEqual(str(con.execute("PRAGMA journal_mode").fetchone()[0]).lower(), "delete")
                n = int(con.execute("SELECT value FROM meta WHERE key='n'").fetchone()[0])
                bk = con.execute("SELECT COUNT(*) FROM entities WHERE slug LIKE 'bk%'").fetchone()[0]
                self.assertEqual(n, bk)
                vecs = con.execute("SELECT COUNT(*) FROM entity_vectors").fetchone()[0]
                self.assertEqual(vecs, 0 if dest == stripped else 1)
            finally:
                con.close()
            self.assertFalse(os.path.exists(str(dest) + "-wal"))
        # A stripped (VACUUMed) copy stays searchable: FTS rowids are slug-derived, not implicit rowids.
        copy_dir = self.tmp / "copy"
        copy_dir.mkdir()
        shutil.copy(stripped, copy_dir / bs.DB_FILENAME)
        copy = BrainStore.for_dir(copy_dir)
        try:
            self.assertTrue(copy.integrity_check())
            with copy.write() as tx:
                copy.upsert_entity_row(tx, {"slug": "vec", "summary": "renamed vector"})
            self.assertEqual(copy.search("renamed")[0][0], "vec")
        finally:
            BrainStore.close_dir(copy_dir)

    def test_upsert_latency_at_10k(self) -> None:
        with self.store.write() as tx:
            for i in range(10000):
                self.store.upsert_entity_row(
                    tx,
                    {
                        "slug": f"bulk{i}",
                        "type": "person" if i % 3 else "org",
                        "name": f"Bulk Entity {i}",
                        "summary": f"Synthetic summary number {i} about topic {i % 97}",
                        "attributes_json": {"k": i, "group": i % 13},
                        "provenance_json": {"$source": "test"},
                    },
                )
        lat: list[float] = []
        for j in range(300):
            slug = f"bulk{(j * 37) % 10000}"
            t0 = time.perf_counter()
            with self.store.write() as tx:
                self.store.upsert_entity_row(tx, {"slug": slug, "summary": f"updated {j}", "attributes_json": {"k": j}})
                self.store.set_aliases(tx, slug, [f"Bulk Entity {j}", f"BE{j}"])
                self.store.set_relationships(tx, slug, [{"type": "relates_to", "target": f"bulk{j}"}])
                self.store.append_event(tx, slug, "entity_update", "test", "u")
            lat.append((time.perf_counter() - t0) * 1000.0)
        t0 = time.perf_counter()
        ok = self.store.quick_check()
        qc_ms = (time.perf_counter() - t0) * 1000.0
        t0 = time.perf_counter()
        self.store.search("bulk entity 42")
        search_ms = (time.perf_counter() - t0) * 1000.0
        p95 = _p95(lat)
        print(
            f"\n[brain-store] upsert tx at 10k entities: p50={sorted(lat)[len(lat) // 2]:.2f}ms "
            f"p95={p95:.2f}ms quick_check={qc_ms:.1f}ms search={search_ms:.1f}ms",
            flush=True,
        )
        self.assertTrue(ok)
        self.assertLess(p95, 25.0 * (10.0 if os.environ.get("CI") else 1.0))  # CI runners: pathological guard only


if __name__ == "__main__":
    unittest.main()
