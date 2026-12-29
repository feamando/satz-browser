#!/usr/bin/env python3
"""v0.48 M4 (typed relationships, auditor) and M5 (persisted embeddings) tests on the store backend. Synthetic data."""

from __future__ import annotations

import json
import os
import shutil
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

import satz_brain_store as bstore  # noqa: E402
from satz_brain import SatzBrain  # noqa: E402


class TestTypedRelationships(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="satz_test_graph_"))
        self.brain_dir = self.tmp / "brain"
        self.brain_dir.mkdir()
        self.b = SatzBrain(self.brain_dir, locked=False, backend="store")

    def tearDown(self) -> None:
        bstore.BrainStore.close_dir(self.brain_dir)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _mail_like(self) -> None:
        b = self.b
        b.upsert_entity(entity_type="organization", name="Acme GmbH", summary="Shop.", actor="mail")
        b.upsert_entity(
            entity_type="person",
            name="Jane Doe",
            summary="Sender.",
            relationships=[{"type": "works_for", "target": "[[Acme GmbH]]"}, {"type": "from_email_profile", "target": "[[me@example.org]]"}],
            actor="mail",
        )
        b.upsert_entity(entity_type="order", name="Order 1234", summary="An order.", actor="mail")
        b.upsert_entity(
            entity_type="organization", name="Acme GmbH", summary="Shop.", relationships=[{"type": "has_order", "target": "[[Order 1234]]"}], actor="mail"
        )

    def test_mail_edges_are_typed_and_queryable_both_ways(self) -> None:
        self._mail_like()
        out = {(r["type"], r["dst"]) for r in self.b.get_relationships("jane-doe", direction="out")}
        self.assertIn(("works_for", "acme-gmbh"), out)
        self.assertIn(("works_for", "jane-doe"), {(r["type"], r["src"]) for r in self.b.get_relationships("acme-gmbh", direction="in")})
        self.assertIn(("has_order", "order-1234"), {(r["type"], r["dst"]) for r in self.b.get_relationships("acme-gmbh", direction="out")})
        self.assertIn(("has_order", "acme-gmbh"), {(r["type"], r["src"]) for r in self.b.get_relationships("order-1234", direction="in")})

    def test_reupsert_merges_edges_like_legacy(self) -> None:
        self._mail_like()
        self.b.upsert_entity(
            entity_type="person", name="Jane Doe", summary="Sender.", relationships=[{"type": "knows", "target": "[[Order 1234]]"}], actor="mail"
        )
        types = {r["type"] for r in self.b.get_relationships("jane-doe", direction="out")}
        self.assertTrue({"works_for", "knows"} <= types, types)

    def test_audit_counts(self) -> None:
        self._mail_like()
        self.b.upsert_entity(
            entity_type="person", name="Loop Person", summary="Self.", relationships=[{"type": "relates_to", "target": "[[Loop Person]]"}], actor="test"
        )
        res = self.b.run_audit()
        self.assertTrue(res["ok"])
        self.assertGreaterEqual(res["unresolved_targets"], 1)  # me@example.org has no entity
        self.assertEqual(res["self_loops"], 1)
        self.assertEqual(res["quick_check_ok"], 1)
        self.assertEqual(self.b.last_audit()["self_loops"], 1)
        for k, v in res.items():
            self.assertIsInstance(v, (int, float, bool), k)


class TestPersistedVectors(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="satz_test_vectors_"))
        cls.brain_dir = cls.tmp / "brain"
        cls.brain_dir.mkdir()
        cls.b = SatzBrain(cls.brain_dir, locked=False, backend="store", sgs_root=SGS_ROOT)
        enc = cls.b._get_encoder()
        cls.semantic = enc is not None and "hash" not in type(enc).__name__.lower()
        for i in range(300):
            cls.b.upsert_entity(
                entity_type=("person", "organization", "topic")[i % 3],
                name=f"Vector entity {i}",
                summary=f"Synthetic entity about area {i % 17} and hobby {i % 5}.",
                actor="test",
            )

    @classmethod
    def tearDownClass(cls) -> None:
        bstore.BrainStore.close_dir(cls.brain_dir)
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self) -> None:
        if not self.semantic:
            self.skipTest("Planck13 encoder not available (hash fallback)")

    def test_backfill_then_stale_after_edit(self) -> None:
        first = self.b.backfill_vectors(batch=64)
        self.assertTrue(first["ok"], first)
        self.assertEqual(first["remaining"], 0)
        again = self.b.backfill_vectors()
        self.assertEqual(again["missing_before"], 0)
        self.assertEqual(self.b.vector_status()["ready"], self.b.vector_status()["total"])
        self.b.upsert_entity(entity_type="person", name="Vector entity 0", summary="Changed summary for the stale check.", actor="test")
        self.assertEqual(self.b.backfill_vectors()["missing_before"], 1)

    def test_hot_entities_encode_at_most_the_query_plus_cap(self) -> None:
        import satz_brain

        self.b.backfill_vectors()
        fresh = SatzBrain(self.brain_dir, locked=False, backend="store", sgs_root=SGS_ROOT)  # empty in-memory cache
        enc = fresh.encoder_if_ready()
        self.assertIsNotNone(enc)
        calls: list[int] = []
        real = enc.encode

        def counting(texts, *a, **k):
            calls.append(len(texts))
            return real(texts, *a, **k)

        enc.encode = counting  # type: ignore[assignment]
        try:
            t0 = time.perf_counter()
            hot = fresh.load_hot_entities("area 3 hobby 2", limit=5)
            ms = (time.perf_counter() - t0) * 1000.0
        finally:
            enc.encode = real  # type: ignore[assignment]
        print(f"\n[hot entities] 300 entities with persisted vectors: {ms:.1f} ms, encode batch sizes {calls}")
        self.assertTrue(hot)
        self.assertEqual(calls, [1], "with every vector persisted only the query is encoded")


class TestStoreRefContainment(unittest.TestCase):
    def test_tampered_registry_mirror_cannot_reference_files_outside_the_brain(self) -> None:
        outer = Path(tempfile.mkdtemp(prefix="satz_test_store_refs_"))
        try:
            outside = outer / "outside.md"
            outside.write_text("---\ntitle: Outside\n---\nSECRET_OUTSIDE_CONTENT\n", encoding="utf-8")
            before = outside.read_bytes()
            brain_dir = outer / "brain"
            brain_dir.mkdir()
            b = SatzBrain(brain_dir, locked=False, backend="store")
            b.upsert_entity(entity_type="note", name="Local Note", summary="Safe inside brain", actor="test")
            b.flush_mirrors(sync=True)
            bstore.BrainStore.close_dir(brain_dir)
            reg_path = brain_dir / "registry.yaml"
            text = reg_path.read_text(encoding="utf-8")
            text = text.replace("entities:\n", "entities:\n  escape-rel:\n    $type: note\n    $ref: ../outside.md\n    name: Escape Rel\n    summary: bad path\n    tier: 2\n    updated: '2099-01-01T00:00:00Z'\n", 1)
            reg_path.write_text(text, encoding="utf-8")
            b2 = SatzBrain(brain_dir, locked=False, backend="store")
            b2.scan_external_edits()
            ent = b2.get_entity("escape-rel")
            dump = json.dumps(ent or {}, ensure_ascii=False, default=str)
            self.assertNotIn("SECRET_OUTSIDE_CONTENT", dump)
            self.assertNotIn("../outside.md", dump)
            self.assertNotIn("SECRET_OUTSIDE_CONTENT", b2.regenerate_brain_md())
            self.assertEqual(outside.read_bytes(), before, "files outside the Brain are never written")
            bstore.BrainStore.close_dir(brain_dir)
        finally:
            shutil.rmtree(outer, ignore_errors=True)


class TestRuntimeAuditGate(unittest.TestCase):
    def test_audit_runs_at_most_once_a_day(self) -> None:
        from satz_models import SatzSidecarRuntime

        prev = os.environ.get("SATZ_BRAIN_GRAPH_STORE")
        os.environ["SATZ_BRAIN_GRAPH_STORE"] = "1"
        tmp = Path(tempfile.mkdtemp(prefix="satz_test_audit_gate_"))
        rt = SatzSidecarRuntime(sgs_root=SGS_ROOT, store_path=tmp / "s.sqlite", evals_dir=tmp / "e")
        try:
            rt.mail.pipeline.stop_worker()
            rt.passwords.create_profile("Audit User", "123456")
            rt._refresh_active_profile_brain()
            self.assertEqual(rt.brain.backend, "store")
            self.assertIsNotNone(rt._maybe_run_brain_audit())
            self.assertIsNone(rt._maybe_run_brain_audit())
            self.assertIn("relationships", rt._brain_health().get("last_audit") or {})
        finally:
            rt.close()
            if prev is None:
                os.environ.pop("SATZ_BRAIN_GRAPH_STORE", None)
            else:
                os.environ["SATZ_BRAIN_GRAPH_STORE"] = prev
            shutil.rmtree(tmp, ignore_errors=True)


class TestConnectionVectorsPersisted(unittest.TestCase):
    def test_second_connections_call_encodes_nothing(self) -> None:
        from satz_models import SatzSidecarRuntime

        tmp = Path(tempfile.mkdtemp(prefix="satz_test_conn_vectors_"))
        rt = SatzSidecarRuntime(sgs_root=SGS_ROOT, store_path=tmp / "s.sqlite", evals_dir=tmp / "e")
        try:
            rt.mail.pipeline.stop_worker()
            rt.passwords.create_profile("Conn User", "123456")
            rt._refresh_active_profile_brain()
            enc = rt.brain._get_encoder()
            if enc is None or "hash" in type(enc).__name__.lower():
                self.skipTest("Planck13 encoder not available")
            ids = [
                rt.notes.create_note(title=f"Hiking note {i}", kind="note", tags=["hiking"], schema_version=2,
                                     blocks=[{"type": "text", "text": f"Trail {i} in the alps with lakes and huts."}])["note_id"]
                for i in range(40)
            ]
            rt.notes.get_connections(ids[0])
            first = dict(rt.notes.connection_vector_stats)
            t0 = time.perf_counter()
            rt.notes.get_connections(ids[0])
            ms = (time.perf_counter() - t0) * 1000.0
            second = dict(rt.notes.connection_vector_stats)
            print(f"\n[connections] first={first} second={second} second_call_ms={ms:.1f}")
            self.assertGreater(first["encoded"], 0)
            self.assertEqual(second["encoded"], 0)
        finally:
            rt.close()
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
