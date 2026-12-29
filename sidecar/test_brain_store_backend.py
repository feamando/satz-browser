#!/usr/bin/env python3
"""v0.48 M2: SatzBrain on the graph store backend (plan dev/plans/v0.48-brain-graph-store/v2.md §2.2, §2.3,
§2.10, §2.11). Parity scenarios run on both backends. All data is synthetic."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Callable
from unittest import mock

SIDECAR_DIR = Path(__file__).resolve().parent
REPO_ROOT = SIDECAR_DIR.parent
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

import satz_brain_mapping as bmap  # noqa: E402
import satz_brain_store as bstore  # noqa: E402
from satz_brain import SatzBrain, _dump_yaml, _load_yaml, resolve_brain_backend  # noqa: E402

PASSPORT_TEXT = "Passport numbers for the trip: Anna C01X00T47, Ben X1234567"
VOLATILE_KEYS = ("age_label", "path", "updated", "published_at", "timestamp_ts", "synced_at")


def _strip(rec: dict[str, Any] | None, extra: tuple[str, ...] = ()) -> dict[str, Any] | None:
    if rec is None:
        return None
    return {k: v for k, v in rec.items() if k not in VOLATILE_KEYS + extra}


class _Dirs(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="satz_test_brain_backend_"))
        self._env = mock.patch.dict(os.environ, {"SATZ_BRAIN_BACKEND": ""})
        self._env.start()

    def tearDown(self) -> None:
        self._env.stop()
        for d in list(self.tmp.iterdir()) if self.tmp.exists() else []:
            bstore.BrainStore.close_dir(d)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def brain(self, name: str, backend: str, **kw: Any) -> SatzBrain:
        return SatzBrain(self.tmp / name, locked=False, backend=backend, **kw)

    def both(self, scenario: Callable[[SatzBrain], Any]) -> tuple[Any, Any]:
        legacy = scenario(self.brain("legacy", "legacy"))
        store = scenario(self.brain("store", "store"))
        return legacy, store


class TestBackendSelection(_Dirs):
    def test_resolution_rules(self) -> None:
        self.assertEqual(resolve_brain_backend(None, locked=False), "legacy")
        self.assertEqual(resolve_brain_backend("store", locked=False), "store")
        self.assertEqual(resolve_brain_backend("store", locked=True), "legacy")
        self.assertEqual(resolve_brain_backend("bogus", locked=False), "legacy")
        with mock.patch.dict(os.environ, {"SATZ_BRAIN_BACKEND": "store"}):
            self.assertEqual(resolve_brain_backend(None, locked=False), "store")
            self.assertEqual(resolve_brain_backend("legacy", locked=False), "legacy")
            b = SatzBrain(self.tmp / "env", locked=False)
            self.assertTrue(b.is_store_backend)
            locked = SatzBrain(self.tmp / "_locked_brain", locked=True)
            self.assertEqual(locked.backend, "legacy")
            self.assertFalse((self.tmp / "_locked_brain" / bstore.DB_FILENAME).exists())

    def test_store_private_registry_api(self) -> None:
        b = self.brain("s", "store")
        b.upsert_entity("person", "Ada Lovelace", summary="Mathematician", actor="test")
        reg = b._load_registry()
        self.assertEqual(reg["$schema"], "brain://registry/v2")
        self.assertIn("ada-lovelace", reg["entities"])
        self.assertEqual(reg["alias_index"]["ada lovelace"], "ada-lovelace")
        with self.assertRaises(RuntimeError):
            b._save_registry(reg)

    def test_dev_brain_stays_legacy(self) -> None:
        text = (REPO_ROOT / "scripts" / "dev_brain.py").read_text(encoding="utf-8")
        self.assertIn('backend="legacy"', text)


class TestParity(_Dirs):
    def test_upsert_merge_rules(self) -> None:
        def run(b: SatzBrain) -> Any:
            b.upsert_entity("person", "Ada Lovelace", summary="Mathematician", attributes={"email": "ada@example.org"}, aliases=["Ada"], actor="t")
            b.upsert_entity(
                "person",
                "ada lovelace",
                attributes={"city": "London", "email": "", "$source": "mail:1"},
                aliases=["A. Lovelace", "Ada"],
                content="Wrote the first program.",
                actor="t",
            )
            return _strip(b.get_entity("Ada"))

        legacy, store = self.both(run)
        self.assertEqual(legacy, store)
        self.assertEqual(store["attributes"], {"email": "ada@example.org", "city": "London"})
        self.assertEqual(store["aliases"], ["Ada", "A. Lovelace"])

    def test_account_provider_email(self) -> None:
        def run(b: SatzBrain) -> list[str]:
            out = []
            for title in ("Inbox - one@example.org", "Sent - one@example.org", "Inbox - two@example.org", "Inbox"):
                out.append(b.enrich_from_page("https://mail.google.com/mail/u/0/", "mail.google.com", title, "")[0]["slug"])
            return out

        legacy, store = self.both(run)
        self.assertEqual(legacy, store)
        self.assertEqual(store[0], store[1])
        self.assertNotEqual(store[0], store[2])
        self.assertEqual(store[3], store[0])

    def test_story_cluster_and_document_item_key(self) -> None:
        def run(b: SatzBrain) -> list[str]:
            s1 = b.upsert_entity("story", "Rates rise", attributes={"$cluster_id": "c-1"}, actor="news/hourly_sync")["slug"]
            s2 = b.upsert_entity("story", "Central bank raises rates", attributes={"$cluster_id": "c-1"}, actor="news/hourly_sync")["slug"]
            d1 = b.upsert_entity("document", "Budget", attributes={"$item_key": "drive:1"}, actor="drives/manual_sync")["slug"]
            d2 = b.upsert_entity("document", "Budget 2027", attributes={"$item_key": "drive:1"}, actor="drives/manual_sync")["slug"]
            d3 = b.upsert_entity("document", "Budget", attributes={"$item_key": "drive:2"}, actor="drives/manual_sync")["slug"]
            return [s1, s2, d1, d2, d3]

        legacy, store = self.both(run)
        self.assertEqual(legacy, store)
        self.assertEqual(store[0], store[1])
        self.assertEqual(store[2], store[3])
        self.assertNotEqual(store[2], store[4])

    def test_search_time_and_hot_entities(self) -> None:
        def run(b: SatzBrain) -> Any:
            b.upsert_entity("organization", "Acme Robotics", summary="Builds warehouse robots", actor="t")
            b.upsert_entity("person", "Grace Hopper", summary="Compiler pioneer at Acme Robotics", actor="t")
            b.register_note_file(
                slug="old-note",
                entity_type="note",
                rel_path="Notes/old-note.md",
                name="Old note",
                summary="Old",
                attributes={"note_id": "n-old"},
                updated_iso="2020-01-01T00:00:00Z",
            )
            search = [e["slug"] for e in b.search_entities("Acme Robotics")]
            recent = sorted(e["slug"] for e in b.search_by_time(hours=1))
            hot = [h["slug"] for h in b.load_hot_entities("tell me about Grace Hopper")]
            return search, recent, hot[:1]

        legacy, store = self.both(run)
        self.assertEqual(legacy, store)
        self.assertIn("acme-robotics", store[0])
        self.assertEqual(store[1], ["acme-robotics", "grace-hopper"])
        self.assertEqual(store[2], ["grace-hopper"])

    def test_delete_by_source(self) -> None:
        def run(b: SatzBrain) -> Any:
            a = b.upsert_entity("order", "Order 1", attributes={"$source": "mail:1"}, actor="mail")
            b.upsert_entity("order", "Order 2", attributes={"$source": "mail:2"}, actor="mail")
            removed = b.delete_entities_by_source({"mail:1"})
            return removed, (b.brain_dir / a["path"]).exists(), sorted(e["slug"] for e in b.list_entities())

        legacy, store = self.both(run)
        self.assertEqual(legacy, store)
        self.assertEqual(store, (1, False, ["order-2"]))

    def test_pii_scrub_on_store(self) -> None:
        def run(b: SatzBrain) -> list[str]:
            b.upsert_entity("person", "Lukas Meyer", summary="Colleague", actor="t")
            first = b.scrub_pii_for_external_query("Lukas Meyer pizza places")
            b.upsert_entity("person", "Mira Novak", summary="Friend", actor="t")
            second = b.scrub_pii_for_external_query("restaurants Mira Novak likes")
            return [first, second]

        legacy, store = self.both(run)
        self.assertEqual(legacy, store)
        self.assertEqual(store[0], "pizza places")
        self.assertNotIn("Mira", store[1])

    def test_brain_md_excludes_sensitive_entity(self) -> None:
        def run(b: SatzBrain) -> tuple[bool, bool]:
            b.upsert_entity("note", "Trip documents", summary=PASSPORT_TEXT, actor="t")
            b.upsert_entity("note", "Groceries", summary="Milk and bread", actor="t")
            md = b.get_cached_brain_md()
            return "trip-documents" in md, "groceries" in md

        legacy, store = self.both(run)
        self.assertEqual(legacy, store)
        self.assertEqual(store, (False, True))
        b = self.brain("store", "store")
        b.flush_mirrors(sync=True)
        self.assertNotIn("C01X00T47", (b.brain_dir / "BRAIN.md").read_text(encoding="utf-8"))
        ctx, sources = b.build_model_context_with_citations("trip documents passport")
        self.assertNotIn("C01X00T47", ctx)
        self.assertFalse(any(s["slug"] == "trip-documents" for s in sources))


class TestStoreBehaviour(_Dirs):
    def test_relationships_typed_rows(self) -> None:
        b = self.brain("s", "store")
        b.upsert_entity("organization", "Acme", actor="t")
        b.upsert_entity(
            "person",
            "Charles Babbage",
            relationships=[{"type": "works_for", "target": "[[Acme]]", "role": "engineer"}],
            actor="mail",
        )
        b.upsert_entity("person", "Charles Babbage", relationships={"knows": ["Ada"]}, actor="t")
        out = {(r["type"], r["target"], r["dst"]) for r in b.get_relationships("charles-babbage")}
        self.assertEqual(out, {("works_for", "Acme", "acme"), ("knows", "Ada", None)})
        inbound = b.get_relationships("acme", direction="in")
        self.assertEqual([(r["src"], r["role"]) for r in inbound], [("charles-babbage", "engineer")])
        rec = b.get_entity("charles-babbage")
        self.assertEqual(sorted(rec["relationships"]), ["knows", "works_for"])
        fm, _ = b.read_entity_file(rec["path"])
        self.assertEqual(fm["$schema"], "brain://entity/v3")
        self.assertEqual(fm["$id"], "charles-babbage")
        self.assertIn({"type": "works_for", "target": "Acme", "role": "engineer"}, fm["$relationships"])
        self.assertEqual(fm["relationships"]["knows"], ["Ada"])
        self.assertEqual([e["type"] for e in b.get_events("charles-babbage")], ["entity_update", "entity_create"])

    def test_legacy_stringified_relationship_imported_as_typed_row(self) -> None:
        legacy = self.brain("shared", "legacy")
        legacy.upsert_entity("organization", "Acme", actor="t")
        legacy.upsert_entity("person", "Charles Babbage", relationships=[{"type": "works_for", "target": "[[Acme]]"}], actor="mail")
        fm, _ = legacy.read_entity_file(legacy.get_entity("charles-babbage")["path"])
        self.assertTrue(any(str(x).startswith("{") for x in fm["relationships"]["relates_to"]))
        store = self.brain("shared", "store")  # no mirror baseline yet: registry entries are imported
        rels = store.get_relationships("charles-babbage")
        self.assertEqual([(r["type"], r["target"], r["dst"]) for r in rels], [("works_for", "Acme", "acme")])
        self.assertEqual(store.get_events("charles-babbage", limit=1)[0]["type"], "external_edit")
        rows, rejects = bmap.parse_legacy_relationships({"relates_to": ["{'type': __import__('os').name}"]})
        self.assertEqual((rows[0]["type"], rejects), ("relates_to", 1))

    def test_proposals_persist_across_instances(self) -> None:
        b = self.brain("s", "store")
        _, stored, props = b.extract_and_execute_brain_directives(
            'Sure <brain_store>{"type":"note","name":"Gate","summary":"Gate code 4821"}</brain_store>',
            user_msg="what is on this page?",
        )
        self.assertEqual((stored, len(props)), ([], 1))
        pid = props[0]["proposal_id"]
        fresh = self.brain("s", "store")
        ent = fresh.accept_proposal(pid)
        self.assertEqual(ent["slug"], "gate")
        with self.assertRaises(KeyError):
            self.brain("s", "store").accept_proposal(pid)
        _, _, props2 = fresh.extract_and_execute_brain_directives(
            'x <brain_store>{"type":"note","name":"Other"}</brain_store>', user_msg="hi"
        )
        self.assertTrue(self.brain("s", "store").reject_proposal(props2[0]["proposal_id"]))
        self.assertFalse(fresh.reject_proposal(props2[0]["proposal_id"]))

    def test_register_note_file_slug_conflict(self) -> None:
        b = self.brain("s", "store")
        b.upsert_entity("person", "Standup", summary="A person nicknamed Standup", actor="t")
        rec = b.register_note_file(
            slug="standup",
            entity_type="meeting_note",
            rel_path="Notes/Meetings/standup.md",
            name="Standup",
            summary="Daily standup notes",
            attributes={"note_id": "n42"},
        )
        self.assertEqual(rec["slug"], "note-n42")
        self.assertEqual(b.get_entity("standup")["type"], "person")
        self.assertEqual(b.get_entity("note-n42")["type"], "meeting_note")
        self.assertEqual(b.diagnostics()["counters"]["note_slug_conflict"], 1)
        self.assertTrue(b.unregister_note("standup"))
        self.assertIsNone(b.get_entity("note-n42"))
        self.assertEqual(b.get_entity("standup")["type"], "person")

    def test_unicode_slugs_and_ascii_files(self) -> None:
        b = self.brain("s", "store")
        ivan = b.upsert_entity("person", "Иван Петров", actor="t")
        tokyo = b.upsert_entity("place", "東京", actor="t")
        jose = b.upsert_entity("person", "José", actor="t")
        self.assertEqual([ivan["slug"], tokyo["slug"], jose["slug"]], ["иван-петров", "東京", "josé"])
        for rec in (ivan, tokyo, jose):
            self.assertTrue(rec["path"].isascii())
        self.assertEqual(jose["path"], "Entities/People/jose.md")
        self.assertEqual(b.count_entities(), 3)
        self.assertEqual(b.get_entity("ИВАН ПЕТРОВ")["slug"], "иван-петров")
        self.assertEqual(b.search_entities("東京")[0]["slug"], "東京")
        legacy = self.brain("l", "legacy")
        self.assertEqual(legacy.upsert_entity("person", "Иван Петров")["slug"], "entity")

    def test_file_ownership_and_case_collision(self) -> None:
        b = self.brain("s", "store")
        foreign = b.brain_dir / "Entities" / "People" / "ada.md"
        foreign.write_text("---\nslug: someone-else\nname: Someone\n---\n\nNot yours\n", encoding="utf-8")
        rec = b.upsert_entity("person", "Ada", actor="t")
        self.assertEqual(rec["path"], "Entities/People/ada-2.md")
        self.assertIn("Not yours", foreign.read_text(encoding="utf-8"))
        # A legacy-style mixed-case file owned by another slug blocks the lower-case name on every FS.
        upper = b.brain_dir / "Entities" / "Organizations" / "ACME.md"
        upper.write_text("---\ntype: organization\nname: ACME Holdings\n$id: acme-holdings\n---\n\nHoldings\n", encoding="utf-8")
        counts = b.scan_external_edits()
        self.assertEqual(counts["new_imported"], 2)  # both hand-written files are valid entity files
        self.assertEqual(b.get_entity("someone-else")["path"], "Entities/People/ada.md")
        org = b.upsert_entity("organization", "Acme", actor="t")
        self.assertEqual(org["slug"], "acme")
        self.assertEqual(org["path"], "Entities/Organizations/acme-2.md")
        self.assertIn("Holdings", upper.read_text(encoding="utf-8"))
        self.assertGreaterEqual(b.diagnostics()["counters"]["file_collision"], 2)

    def test_iter_count_revision_and_diagnostics(self) -> None:
        def run(b: SatzBrain) -> Any:
            sig0 = b.revision_signature()
            b.upsert_entity("person", "Ada", actor="t")
            b.upsert_entity("organization", "Acme", actor="t")
            sig1 = b.revision_signature()
            people = [e["slug"] for e in b.iter_entities(type="person")]
            return sig0 != sig1, people, b.count_entities(), b.count_entities(type=["person", "organization"])

        legacy, store = self.both(run)
        self.assertEqual(legacy, store)
        diag = self.brain("store", "store").diagnostics()
        self.assertEqual(diag["backend"], "store")
        self.assertEqual(diag["store"]["entities"], 2)
        text = repr(diag)
        for needle in ("Ada", "acme", str(self.tmp)):
            self.assertNotIn(needle, text)


class TestMirrors(_Dirs):
    def test_flush_then_open_as_legacy(self) -> None:
        s = self.brain("shared", "store")
        s.upsert_entity("person", "Ada Lovelace", summary="Mathematician", attributes={"email": "ada@example.org"}, aliases=["Ada"], actor="t")
        s.upsert_entity("organization", "Acme", summary="Engines", attributes={"$source": "mail:7"}, actor="t")
        s.upsert_entity("person", "Charles", relationships={"works_for": ["Acme"]}, actor="t")
        s.register_note_file(
            slug="weekly", entity_type="note", rel_path="Notes/weekly.md", name="Weekly", summary="Plan", attributes={"note_id": "n1"}, pinned=True
        )
        self.assertIsNotNone(s._store.get_meta("mirror_dirty_since"))
        s.flush_mirrors(sync=True)
        self.assertIsNone(s._store.get_meta("mirror_dirty_since"))
        self.assertIsNone(s._store.get_meta("brain_md_dirty_since"))
        reg = _load_yaml((s.brain_dir / "registry.yaml").read_text(encoding="utf-8"))
        self.assertEqual((reg["$schema"], reg["$version"]), ("brain://registry/v2", 2))
        legacy = self.brain("shared", "legacy")
        for slug in ("ada-lovelace", "acme", "charles", "weekly"):
            self.assertEqual(_strip(legacy.get_entity(slug), ("age_label",)), _strip(s.get_entity(slug), ("age_label",)), slug)
        self.assertEqual(legacy.get_entity("ada-lovelace")["path"], s.get_entity("ada-lovelace")["path"])
        self.assertIn("ada-lovelace", (s.brain_dir / "BRAIN.md").read_text(encoding="utf-8"))

    def test_worker_debounces_and_stops_on_close(self) -> None:
        with mock.patch.object(bstore.BrainMaintenanceWorker, "BRAIN_MD_DEBOUNCE_S", 0.05), mock.patch.object(
            bstore.BrainMaintenanceWorker, "BRAIN_MD_MIN_INTERVAL_S", 0.05
        ), mock.patch.object(bstore.BrainMaintenanceWorker, "REGISTRY_DEBOUNCE_S", 0.05), mock.patch.object(
            bstore.BrainMaintenanceWorker, "REGISTRY_MIN_INTERVAL_S", 0.05
        ):
            b = self.brain("w", "store")
            b.upsert_entity("person", "Worker Test", actor="t")
            deadline = time.time() + 5.0
            while time.time() < deadline and b._store.get_meta("mirror_dirty_since") is not None:
                time.sleep(0.05)
            self.assertIsNone(b._store.get_meta("mirror_dirty_since"))
            self.assertIn("worker-test", (b.brain_dir / "registry.yaml").read_text(encoding="utf-8"))
            self.assertIn("worker-test", (b.brain_dir / "BRAIN.md").read_text(encoding="utf-8"))
            worker = b._store.existing_worker()
            self.assertTrue(worker.running)
            with b.foreground():
                self.assertTrue(b._store.foreground_active())
            bstore.BrainStore.close_dir(b.brain_dir)
            self.assertFalse(worker.running)
            with self.assertRaises(bstore.BrainLocked):
                b.upsert_entity("person", "After Close", actor="t")


class TestExternalEdits(_Dirs):
    def test_scan_imports_recreates_and_skips(self) -> None:
        b = self.brain("s", "store")
        ada = b.upsert_entity("person", "Ada", summary="Original", actor="t")
        gone = b.upsert_entity("person", "Gone", summary="Will be deleted", actor="t")
        p = b.brain_dir / ada["path"]
        fm, body = b.read_entity_file(ada["path"])
        fm["summary"] = "Edited outside"
        fm["aliases"] = ["Countess"]
        fm["attributes"] = {"city": "London"}
        p.write_text(f"---\n{_dump_yaml(fm)}\n---\n\n{body}\nExtra line\n", encoding="utf-8")
        (b.brain_dir / gone["path"]).unlink()
        new_file = b.brain_dir / "Entities" / "People" / "new-person.md"
        new_file.write_text("---\ntype: person\nname: New Person\nsummary: Added by hand\n---\n\nHello\n", encoding="utf-8")
        skip = {
            "Notes/versions/v1.md": "---\nname: Version\n---\n",
            "Notes/assets/a.md": "---\nname: Asset\n---\n",
            "Notes/.backup-0.48-20261228/x.md": "---\nname: Backup\n---\n",
            "Notes/.trash/t.md": "---\nname: Trash\n---\n",
            "Entities/People/.draft.md.tmp": "---\nname: Temp\n---\n",
            "Notes/my-note.md": "---\nnote_id: n9\nname: Owned by notes\n---\n",
        }
        for rel, text in skip.items():
            f = b.brain_dir / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text, encoding="utf-8")
        counts = b.scan_external_edits()
        self.assertEqual((counts["imported"], counts["recreated"], counts["new_imported"]), (1, 1, 1))
        rec = b.get_entity("ada")
        self.assertEqual(rec["summary"], "Edited outside")
        self.assertEqual(rec["aliases"], ["Countess"])
        self.assertEqual(rec["attributes"], {"city": "London"})
        self.assertIn("Extra line", b._store.get_body_head("ada"))
        self.assertEqual(b.get_events("ada", 1)[0]["type"], "external_edit")
        self.assertTrue((b.brain_dir / gone["path"]).exists())
        self.assertEqual(b.get_entity("new-person")["summary"], "Added by hand")
        names = {e["name"] for e in b.list_entities()}
        for blocked in ("Version", "Asset", "Backup", "Trash", "Temp", "Owned by notes"):
            self.assertNotIn(blocked, names)
        again = b.scan_external_edits()
        self.assertEqual((again["imported"], again["new_imported"], again["recreated"]), (0, 0, 0))

    def test_downgrade_detection(self) -> None:
        s = self.brain("shared", "store")
        s.upsert_entity("person", "Ada", summary="Before downgrade", actor="t")
        s.upsert_entity("person", "Bob", summary="Kept", actor="t")
        s.upsert_entity("person", "Carl", summary="Deleted under 0.7.12", actor="t")
        s.flush_mirrors(sync=True)
        time.sleep(1.05)  # second-precision `updated` must be newer under the old app
        old_app = self.brain("shared", "legacy")
        old_app.upsert_entity("person", "Ada", summary="Edited under 0.7.12", actor="old")
        old_app.upsert_entity("person", "Dora", summary="Created under 0.7.12", actor="old")
        old_app.delete_entity("carl")
        counts = s.scan_external_edits()
        self.assertEqual((counts["registry_reimported"], counts["registry_deleted"]), (2, 1))
        self.assertEqual(s.get_entity("ada")["summary"], "Edited under 0.7.12")
        self.assertEqual(s.get_entity("dora")["summary"], "Created under 0.7.12")
        self.assertIsNone(s.get_entity("carl"))
        self.assertEqual(s.get_entity("bob")["summary"], "Kept")
        self.assertEqual(s.get_events("ada", 1)[0]["type"], "external_edit")
        self.assertEqual(s.scan_external_edits()["registry_reimported"], 0)


class TestUpsertPerf(_Dirs):
    def test_upsert_p95_at_10k(self) -> None:
        b = self.brain("perf", "store")
        store = b._store
        n = 10_000
        now = time.time()
        with store.write() as tx:
            for i in range(n):
                slug = f"seed-entity-{i}"
                store.upsert_entity_row(
                    tx,
                    {
                        "slug": slug,
                        "type": "person" if i % 3 else "organization",
                        "name": f"Seed Entity {i}",
                        "summary": f"Synthetic seed number {i}",
                        "ref": f"Entities/People/{slug}.md",
                        "attributes_json": {"index": i},
                        "provenance_json": {"$source": f"mail:{i}", bmap.RESERVED_REGISTRY: {"updated": "2026-12-01T00:00:00Z"}},
                        "created_at": now,
                        "updated_at": now,
                    },
                )
                store.set_aliases(tx, slug, [f"Seed Entity {i}"])
        self.assertEqual(b.count_entities(), n)
        samples: list[float] = []
        for i in range(200):
            name = f"Perf Person {i % 120}"
            t0 = time.perf_counter()
            b.upsert_entity(
                "person",
                name,
                summary=f"Perf sample {i}",
                attributes={"email": f"perf{i % 120}@example.org"},
                relationships={"knows": [f"Seed Entity {i}"]},
                actor="perf",
            )
            samples.append((time.perf_counter() - t0) * 1000.0)
        samples.sort()
        p50 = samples[len(samples) // 2]
        p95 = samples[int(len(samples) * 0.95) - 1]
        print(f"\n[brain store] upsert at {n} entities: p50={p50:.2f} ms p95={p95:.2f} ms", flush=True)
        self.assertLess(p95, float(os.environ.get("SATZ_BRAIN_UPSERT_P95_MS", "25")) * (10.0 if os.environ.get("CI") else 1.0))  # CI runners: pathological guard only


if __name__ == "__main__":
    unittest.main()
