#!/usr/bin/env python3
"""
Tests for offline encrypted Profile Export, Ingest (`Upload profile`),
and UUID-based most-recently-updated bidirectional merge.
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

SIDECAR_DIR = Path(__file__).resolve().parent
SGS_ROOT = SIDECAR_DIR.parent.parent / "sgs"
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))
if str(SGS_ROOT) not in sys.path:
    sys.path.insert(0, str(SGS_ROOT))

import satz_passwords
from satz_models import SatzSidecarRuntime, make_sidecar_server
from satz_profile_bundle import export_profile_bundle, import_profile_bundle


class MemoryKeyring:
    """Simulated isolated per-device OS keychain."""

    def __init__(self) -> None:
        self._data: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, user: str) -> str | None:
        return self._data.get((service, user))

    def set_password(self, service: str, user: str, val: str) -> None:
        self._data[(service, user)] = val

    def delete_password(self, service: str, user: str) -> None:
        self._data.pop((service, user), None)


class TestProfileTransferAndUuidMerge(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_a = Path(tempfile.mkdtemp(prefix="satz_test_prof_a_"))
        self.temp_b = Path(tempfile.mkdtemp(prefix="satz_test_prof_b_"))
        self.kr_a = MemoryKeyring()
        self.kr_b = MemoryKeyring()

    def tearDown(self) -> None:
        shutil.rmtree(self.temp_a, ignore_errors=True)
        shutil.rmtree(self.temp_b, ignore_errors=True)

    def _new_runtime(self, base_dir: Path, keyring_obj: MemoryKeyring) -> SatzSidecarRuntime:
        with mock.patch.object(satz_passwords, "keyring", keyring_obj):
            rt = SatzSidecarRuntime(sgs_root=SGS_ROOT, store_path=base_dir / "planck_store.sqlite")
            rt.mail.pipeline.stop_worker()
            rt.stop_news_sync_worker()
            return rt

    def test_cross_device_offline_export_and_import_without_source_device_key(self) -> None:
        """
        Exports a profile on Device A, verifies ciphertext hides all metadata & secrets,
        rejects wrong PINs on Device B cleanly, and installs cleanly on Device B with ZERO
        access to Device A's OS keychain.
        """
        with mock.patch.object(satz_passwords, "keyring", self.kr_a):
            rt_a = self._new_runtime(self.temp_a, self.kr_a)
            try:
                created = rt_a.passwords.create_profile("Alice Primary", "123456")
                p_a = created["active_profile"]
                pid_a = p_a["id"]
                uuid_a = p_a["uuid"]
                self.assertTrue(len(uuid_a) >= 32)

                rt_a.passwords.upsert_service_credential(
                    service="OPENAI",
                    username="alice@example.com",
                    api_key="sk-secret-openai-abc123",
                    url="https://api.openai.com",
                )
                rt_a.brain.upsert_entity(
                    entity_type="person",
                    name="Elena Rostova",
                    summary="Lead systems architect",
                    content="Works on distributed browser storage.",
                    tier=1,
                )
                rt_a.set_domain_trust("bbc.com", 9.5)
                rt_a.news.manage_topic({"action": "add", "name": "Quantum Computing", "keywords": ["quantum", "qubit"]})
                with rt_a.store_lock:
                    rt_a.store.db.execute(
                        "INSERT OR REPLACE INTO satz_meta (key, value) VALUES (?, ?)",
                        ("model_role_planner", "gemma-4-e4b"),
                    )
                    rt_a.store.db.commit()

                # Seed a mail account + personalized model weight file + drive state
                with rt_a.mail.db_lock:
                    mc = rt_a.mail._ensure_connection()
                    mc.execute(
                        """
                        INSERT INTO accounts
                          (id, label, email, protocol, in_host, in_port, in_security, smtp_host, smtp_port, smtp_security, vault_prefix, last_sync_at)
                        VALUES (?, ?, ?, 'imap', 'imap.gmail.com', 993, 'ssl', 'smtp.gmail.com', 587, 'starttls', 'GMAIL', 1750000000.0)
                        """,
                        ("acct-1", "Alice Mail", "alice@gmail.com"),
                    )
                    mc.execute("INSERT OR REPLACE INTO mail_settings (key, value) VALUES ('eval_mode', '1')")
                    mc.commit()
                pdir_a = rt_a.passwords.get_profile_dir(pid_a)
                (pdir_a / "mail_model").mkdir(parents=True, exist_ok=True)
                (pdir_a / "mail_model" / "weights.json").write_text('{"acc": 0.96}', encoding="utf-8")

                with rt_a.drives._db_lock:
                    dc = rt_a.drives._get_conn()
                    dc.execute(
                        """
                        INSERT INTO drive_sync_state (provider, account_email, account_name, delta_token, last_synced_at, total_files, status)
                        VALUES ('gdrive', 'alice@gmail.com', 'Alice Drive', 'tok_abc', 1750000000.0, 42, 'idle')
                        """
                    )
                    dc.commit()

                exported = export_profile_bundle(
                    rt_a,
                    profile_id=pid_a,
                    pin="123456",
                    passphrase="Correct-Horse-Battery-2026!",
                )
                bundle_bytes = base64.b64decode(exported["bundle_b64"])
                envelope = json.loads(bundle_bytes.decode("utf-8"))
                self.assertEqual(envelope["format"], "satz-profile-v2")
                self.assertEqual(envelope["v"], 2)
                self.assertEqual(envelope["kdf"], {"t": 3, "m": 262144, "p": 4})
                raw_text = bundle_bytes.decode("utf-8")
                self.assertNotIn("Alice Primary", raw_text)
                self.assertNotIn(uuid_a, raw_text)
                self.assertNotIn("sk-secret-openai-abc123", raw_text)
                self.assertNotIn("Elena Rostova", raw_text)
            finally:
                rt_a.close()

        # Simulate Device B with completely fresh OS Keychain (self.kr_b)
        with mock.patch.object(satz_passwords, "keyring", self.kr_b):
            rt_b = self._new_runtime(self.temp_b, self.kr_b)
            try:
                # Wrong passphrase must fail cleanly with zero profile installed
                with self.assertRaises(ValueError):
                    import_profile_bundle(rt_b, bundle_bytes, "Wrong-Passphrase-2026!", local_pin="123456")
                self.assertEqual(rt_b.passwords.list_profiles()["profiles"], [])

                # Correct passphrase and local PIN install and unlock on Device B cleanly
                res = import_profile_bundle(rt_b, bundle_bytes, "Correct-Horse-Battery-2026!", local_pin="123456")
                self.assertEqual(res["import_action"], "create")
                self.assertTrue(res["unlocked"])
                self.assertEqual(res["active_profile"]["uuid"], uuid_a)
                self.assertEqual(res["active_profile"]["name"], "Alice Primary")

                # Vault decrypted with Device B's new keychain key works
                self.assertEqual(rt_b.passwords.get_provider_secret("OPENAI", "api_key"), "sk-secret-openai-abc123")
                # Lock and unlock on Device B again using Device B keychain
                rt_b.passwords.lock_profile()
                rt_b.passwords.unlock_profile(res["active_profile_id"], "123456")
                self.assertEqual(rt_b.passwords.get_provider_secret("OPENAI", "api_key"), "sk-secret-openai-abc123")

                # Brain, Trust, News topic, Meta, Mail, Drives restored cleanly
                ent = rt_b.brain.get_entity("elena-rostova")
                self.assertIsNotNone(ent)
                self.assertIn("Lead systems architect", str(ent.get("summary") or ""))

                self.assertEqual(round(rt_b.store.trust("bbc.com")["personal"], 1), 9.5)
                topics = [
                    str(r["name"])
                    for r in rt_b.store.db.execute("SELECT name FROM satz_news_topics").fetchall()
                ]
                self.assertIn("Quantum Computing", topics)

                with rt_b.store_lock:
                    row = rt_b.store.db.execute(
                        "SELECT value FROM satz_meta WHERE key = 'model_role_planner'"
                    ).fetchone()
                    self.assertEqual(row["value"], "gemma-4-e4b")

                with rt_b.mail.db_lock:
                    mc_b = rt_b.mail._ensure_connection()
                    acct = mc_b.execute("SELECT email, last_sync_at FROM accounts WHERE id = 'acct-1'").fetchone()
                    self.assertEqual(acct["email"], "alice@gmail.com")
                    # Reset on empty local inbox so Device B syncs full mail
                    self.assertEqual(float(acct["last_sync_at"]), 0.0)
                    ms = mc_b.execute("SELECT value FROM mail_settings WHERE key = 'eval_mode'").fetchone()
                    self.assertEqual(ms["value"], "1")
                pdir_b = rt_b.passwords.get_profile_dir(res["active_profile_id"])
                self.assertTrue((pdir_b / "mail_model" / "weights.json").exists())

                with rt_b.drives._db_lock:
                    dc_b = rt_b.drives._get_conn()
                    ds = dc_b.execute("SELECT account_email, delta_token FROM drive_sync_state WHERE provider = 'gdrive'").fetchone()
                    self.assertEqual(ds["account_email"], "alice@gmail.com")
                    self.assertEqual(ds["delta_token"], "")
            finally:
                rt_b.close()

    def test_slug_collision_with_distinct_uuid_creates_separate_profile(self) -> None:
        with mock.patch.object(satz_passwords, "keyring", self.kr_a):
            rt_a = self._new_runtime(self.temp_a, self.kr_a)
            try:
                rt_a.passwords.create_profile("Work", "111111")
                rt_a.passwords.upsert_service_credential(service="GITHUB", api_key="ghp_from_a")
                exp_a = export_profile_bundle(rt_a, pin="111111", passphrase="Correct-Horse-Battery-2026!")
                bundle_a = base64.b64decode(exp_a["bundle_b64"])
            finally:
                rt_a.close()

        with mock.patch.object(satz_passwords, "keyring", self.kr_b):
            rt_b = self._new_runtime(self.temp_b, self.kr_b)
            try:
                created_b = rt_b.passwords.create_profile("Work", "222222")
                pid_b = created_b["active_profile"]["id"]
                rt_b.passwords.upsert_service_credential(service="GITHUB", api_key="ghp_from_b")
                uuid_b = created_b["active_profile"]["uuid"]

                res = import_profile_bundle(rt_b, bundle_a, "Correct-Horse-Battery-2026!", local_pin="111111")
                self.assertEqual(res["import_action"], "create")
                self.assertRegex(
                    res["imported_profile_id"],
                    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$",
                )
                self.assertNotEqual(res["imported_profile_id"], pid_b)
                self.assertNotEqual(res["imported_profile_uuid"], uuid_b)
                self.assertEqual(len(res["profiles"]), 2)
                self.assertEqual(rt_b.passwords.get_provider_secret("GITHUB", "api_key"), "ghp_from_a")

                rt_b.passwords.unlock_profile(pid_b, "222222")
                self.assertEqual(rt_b.passwords.get_provider_secret("GITHUB", "api_key"), "ghp_from_b")
            finally:
                rt_b.close()

    def test_same_uuid_bidirectional_most_recent_updated_wins(self) -> None:
        """
        Tests bidirectional merge on identical UUID:
        - Newer setting/credential/Brain/topic/trust on EITHER side wins.
        - Importing an OLDER snapshot onto a NEWER device preserves the NEWER device's edits.
        - Importing a NEWER snapshot onto an OLDER device updates with the NEWER edits.
        """
        # 1. Create baseline on Device A (T0) and export to Device B
        with mock.patch.object(satz_passwords, "keyring", self.kr_a):
            rt_a = self._new_runtime(self.temp_a, self.kr_a)
            try:
                rt_a.passwords.create_profile("SyncProfile", "555555")
                rt_a.passwords.upsert_service_credential(service="BRAVE", api_key="brave_t0")
                rt_a.passwords.upsert_service_credential(service="ANTHROPIC", api_key="anth_t0")
                rt_a.brain.upsert_entity(
                    entity_type="project",
                    name="Project Helios",
                    summary="Summary T0",
                    content="Initial content",
                )
                rt_a.set_domain_trust("example.com", 6.0)
                with rt_a.store_lock:
                    rt_a.store.db.execute(
                        "INSERT OR REPLACE INTO satz_meta (key, value) VALUES ('planner_model', 'model_t0')"
                    )
                    rt_a.store.db.execute(
                        "INSERT OR REPLACE INTO satz_meta (key, value) VALUES ('reader_model', 'reader_t0')"
                    )
                    rt_a.store.db.commit()
                bundle_t0 = base64.b64decode(
                    export_profile_bundle(rt_a, pin="555555", passphrase="Correct-Horse-Battery-2026!")["bundle_b64"]
                )
            finally:
                pass

        with mock.patch.object(satz_passwords, "keyring", self.kr_b):
            rt_b = self._new_runtime(self.temp_b, self.kr_b)
            import_profile_bundle(rt_b, bundle_t0, "Correct-Horse-Battery-2026!", local_pin="555555")

        # 2. At T1 (~+0.05s or explicit newer epoch), Device A updates ANTHROPIC & deletes BRAVE? No, let's split edits!
        # Wait briefly so SQLite julianday('now') and time.time() strictly advance between T1 and T2.
        time.sleep(0.08)
        with mock.patch.object(satz_passwords, "keyring", self.kr_a):
            # T1 on Device A: updates planner_model, BRAVE key, adds entity "Note From A"
            rt_a.passwords.upsert_service_credential(service="BRAVE", api_key="brave_t1_from_a")
            rt_a.passwords.delete_service_credential("ANTHROPIC")
            rt_a.brain.upsert_entity(
                entity_type="note",
                name="Note From A",
                summary="Created at T1",
                content="Content A",
            )
            rt_a.set_domain_trust("example.com", 8.0)
            with rt_a.store_lock:
                rt_a.store.db.execute(
                    "INSERT OR REPLACE INTO satz_meta (key, value) VALUES ('planner_model', 'model_t1_from_a')"
                )
                rt_a.store.db.commit()
            bundle_a_t1 = base64.b64decode(
                export_profile_bundle(rt_a, pin="555555", passphrase="Correct-Horse-Battery-2026!")["bundle_b64"]
            )

        # T2 on Device B (> T1): updates reader_model, BRAVE key EVEN NEWER, updates Project Helios, updates trust EVEN NEWER
        time.sleep(1.1)  # YAML frontmatter & ISO strings use 1-second resolution
        with mock.patch.object(satz_passwords, "keyring", self.kr_b):
            rt_b.passwords.upsert_service_credential(service="BRAVE", api_key="brave_t2_from_b")
            rt_b.brain.upsert_entity(
                entity_type="project",
                name="Project Helios",
                summary="Summary T2 Newer",
                content="Updated on B",
            )
            rt_b.set_domain_trust("example.com", 9.8)
            with rt_b.store_lock:
                rt_b.store.db.execute(
                    "INSERT OR REPLACE INTO satz_meta (key, value) VALUES ('reader_model', 'reader_t2_from_b')"
                )
                rt_b.store.db.commit()

            # Import A@T1 INTO B@T2 -> B should:
            # - gain T1's planner_model='model_t1_from_a' (newer than B's T0)
            # - KEEP B's T2 reader_model='reader_t2_from_b'
            # - KEEP B's T2 brave_t2_from_b (newer than A's T1)
            # - APPLY A's T1 tombstone deleting ANTHROPIC (newer than B's T0)
            # - KEEP B's T2 Project Helios & trust=9.8
            # - GAIN A's T1 Note From A
            merged_b = import_profile_bundle(rt_b, bundle_a_t1, "Correct-Horse-Battery-2026!", local_pin="555555")
            self.assertEqual(merged_b["import_action"], "merge")
            self.assertEqual(rt_b.passwords.get_provider_secret("BRAVE", "api_key"), "brave_t2_from_b")
            self.assertEqual(rt_b.passwords.get_provider_secret("ANTHROPIC", "api_key"), "")
            self.assertIsNotNone(rt_b.brain.get_entity("note-from-a"))
            helios = rt_b.brain.get_entity("project-helios")
            self.assertEqual(helios["summary"], "Summary T2 Newer")
            self.assertEqual(round(rt_b.store.trust("example.com")["personal"], 1), 9.8)
            with rt_b.store_lock:
                pm = rt_b.store.db.execute("SELECT value FROM satz_meta WHERE key = 'planner_model'").fetchone()
                rm = rt_b.store.db.execute("SELECT value FROM satz_meta WHERE key = 'reader_model'").fetchone()
                self.assertEqual(pm["value"], "model_t1_from_a")
                self.assertEqual(rm["value"], "reader_t2_from_b")

            bundle_b_merged = base64.b64decode(
                export_profile_bundle(rt_b, pin="555555", passphrase="Correct-Horse-Battery-2026!")["bundle_b64"]
            )
            rt_b.close()

        # Import merged B@T2 INTO older Device A@T1 -> Device A catches up cleanly!
        with mock.patch.object(satz_passwords, "keyring", self.kr_a):
            try:
                merged_a = import_profile_bundle(rt_a, bundle_b_merged, "Correct-Horse-Battery-2026!", local_pin="555555")
                self.assertEqual(merged_a["import_action"], "merge")
                self.assertEqual(rt_a.passwords.get_provider_secret("BRAVE", "api_key"), "brave_t2_from_b")
                self.assertEqual(rt_a.passwords.get_provider_secret("ANTHROPIC", "api_key"), "")
                self.assertEqual(rt_a.brain.get_entity("project-helios")["summary"], "Summary T2 Newer")
                self.assertEqual(round(rt_a.store.trust("example.com")["personal"], 1), 9.8)
                with rt_a.store_lock:
                    pm = rt_a.store.db.execute("SELECT value FROM satz_meta WHERE key = 'planner_model'").fetchone()
                    rm = rt_a.store.db.execute("SELECT value FROM satz_meta WHERE key = 'reader_model'").fetchone()
                    self.assertEqual(pm["value"], "model_t1_from_a")
                    self.assertEqual(rm["value"], "reader_t2_from_b")
            finally:
                rt_a.close()

    def test_http_export_and_sse_import_endpoints(self) -> None:
        with mock.patch.object(satz_passwords, "keyring", self.kr_a):
            rt_a = self._new_runtime(self.temp_a, self.kr_a)
            srv_a = make_sidecar_server(rt_a, host="127.0.0.1", port=0, auth_token="tok-a")
            threading.Thread(target=srv_a.serve_forever, daemon=True).start()
            try:
                port_a = srv_a.server_address[1]
                rt_a.passwords.create_profile("HttpUser", "777777")
                rt_a.passwords.upsert_service_credential(service="DEEPSEEK", api_key="sk-ds-test-123")

                req_exp = urllib.request.Request(
                    f"http://127.0.0.1:{port_a}/profile/export",
                    data=json.dumps({"pin": "777777", "passphrase": "Correct-Horse-Battery-2026!"}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Satz-Token": "tok-a"},
                    method="POST",
                )
                with urllib.request.urlopen(req_exp, timeout=30) as resp:
                    exp_json = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(exp_json["ok"])
                self.assertTrue(exp_json["filename"].endswith(".satzprofile"))
                bundle_b64 = exp_json["bundle_b64"]
            finally:
                srv_a.shutdown()
                srv_a.server_close()
                rt_a.close()

        with mock.patch.object(satz_passwords, "keyring", self.kr_b):
            rt_b = self._new_runtime(self.temp_b, self.kr_b)
            srv_b = make_sidecar_server(rt_b, host="127.0.0.1", port=0, auth_token="tok-b")
            threading.Thread(target=srv_b.serve_forever, daemon=True).start()
            try:
                port_b = srv_b.server_address[1]
                req_imp = urllib.request.Request(
                    f"http://127.0.0.1:{port_b}/profile/import",
                    data=json.dumps(
                        {
                            "bundle_b64": bundle_b64,
                            "pin": "Correct-Horse-Battery-2026!",
                            "local_pin": "777777",
                            "stream": True,
                        }
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Satz-Token": "tok-b"},
                    method="POST",
                )
                events = []
                with urllib.request.urlopen(req_imp, timeout=45) as resp:
                    for raw_line in resp:
                        line = raw_line.decode("utf-8").strip()
                        if line.startswith("data: "):
                            events.append(json.loads(line[6:]))
                final_ev = [ev for ev in events if ev.get("done")]
                self.assertEqual(len(final_ev), 1)
                self.assertTrue(final_ev[0]["ok"])
                self.assertEqual(final_ev[0]["import_action"], "create")
                self.assertEqual(rt_b.passwords.get_provider_secret("DEEPSEEK", "api_key"), "sk-ds-test-123")
            finally:
                srv_b.shutdown()
                srv_b.server_close()
                rt_b.close()

    def test_same_uuid_different_local_pin_and_topic_tombstones(self) -> None:
        with mock.patch.object(satz_passwords, "keyring", self.kr_a):
            rt_a = self._new_runtime(self.temp_a, self.kr_a)
            try:
                rt_a.passwords.create_profile("DualPin", "112233")
                rt_a.passwords.upsert_service_credential(service="GROQ", api_key="gsk_from_a")
                rt_a.news.manage_topic({"action": "add", "name": "Temp Topic", "keywords": ["temp"]})
                tid = str(
                    rt_a.store.db.execute(
                        "SELECT topic_id FROM satz_news_topics WHERE name = 'Temp Topic'"
                    ).fetchone()["topic_id"]
                )
                bundle_t0 = base64.b64decode(
                    export_profile_bundle(rt_a, pin="112233", passphrase="Correct-Horse-Battery-2026!")["bundle_b64"]
                )

                time.sleep(0.08)
                rt_a.news.manage_topic({"action": "delete", "topic_id": tid})
                rt_a.passwords.upsert_service_credential(service="GROQ", api_key="gsk_newer_from_a")
                bundle_t1 = base64.b64decode(
                    export_profile_bundle(rt_a, pin="112233", passphrase="Correct-Horse-Battery-2026!")["bundle_b64"]
                )
            finally:
                rt_a.close()

        with mock.patch.object(satz_passwords, "keyring", self.kr_b):
            rt_b = self._new_runtime(self.temp_b, self.kr_b)
            try:
                res0 = import_profile_bundle(rt_b, bundle_t0, "Correct-Horse-Battery-2026!", local_pin="112233")
                pid_b = res0["imported_profile_id"]
                self.assertEqual(
                    rt_b.store.db.execute("SELECT COUNT(*) FROM satz_news_topics WHERE topic_id = ?", (tid,)).fetchone()[0],
                    1,
                )

                # Re-seal local vault on Device B with a distinct PIN ("998877") and lock
                env_b = dict(rt_b.passwords._unlocked_env_cache)
                meta_b = dict(rt_b.passwords._unlocked_meta_ts_cache)
                rt_b.passwords._active_pin = "998877"
                rt_b.passwords._persist_active_vault(env_b, meta_ts=meta_b)
                rt_b.passwords.lock_profile()

                # Attempting to merge T1 (PIN 112233) without local_pin asks clearly for local PIN
                with self.assertRaises(ValueError) as ctx:
                    import_profile_bundle(rt_b, bundle_t1, "Correct-Horse-Battery-2026!")
                self.assertIn("local PIN", str(ctx.exception))

                # Providing local_pin="998877" decrypts both, merges tombstones + newer key, and unlocks
                res1 = import_profile_bundle(rt_b, bundle_t1, "Correct-Horse-Battery-2026!", local_pin="998877")
                self.assertEqual(res1["import_action"], "merge")
                self.assertEqual(res1["imported_profile_id"], pid_b)
                self.assertEqual(rt_b.passwords.get_provider_secret("GROQ", "api_key"), "gsk_newer_from_a")
                self.assertEqual(
                    rt_b.store.db.execute("SELECT COUNT(*) FROM satz_news_topics WHERE topic_id = ?", (tid,)).fetchone()[0],
                    0,
                )
            finally:
                rt_b.close()

    def test_http_save_export_writes_downloads_and_sanitizes_filename(self) -> None:
        with mock.patch.object(satz_passwords, "keyring", self.kr_a):
            rt_a = self._new_runtime(self.temp_a, self.kr_a)
            srv_a = make_sidecar_server(rt_a, host="127.0.0.1", port=0, auth_token="tok-dl")
            threading.Thread(target=srv_a.serve_forever, daemon=True).start()
            try:
                port_a = srv_a.server_address[1]
                rt_a.passwords.create_profile("DlUser", "445566")
                req_exp = urllib.request.Request(
                    f"http://127.0.0.1:{port_a}/profile/export",
                    data=json.dumps({"pin": "445566", "passphrase": "Correct-Horse-Battery-2026!"}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Satz-Token": "tok-dl"},
                    method="POST",
                )
                with urllib.request.urlopen(req_exp, timeout=10) as resp:
                    exp_json = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(exp_json["ok"])
                bundle_b64 = exp_json["bundle_b64"]

                fake_home = Path(self.temp_a) / "fake_home"
                with mock.patch.object(Path, "home", return_value=fake_home):
                    req_save1 = urllib.request.Request(
                        f"http://127.0.0.1:{port_a}/files/save-export",
                        data=json.dumps(
                            {
                                "filename": "../evil/dir\\dluser.satzprofile",
                                "content_b64": bundle_b64,
                            }
                        ).encode("utf-8"),
                        headers={"Content-Type": "application/json", "X-Satz-Token": "tok-dl"},
                        method="POST",
                    )
                    with urllib.request.urlopen(req_save1, timeout=10) as resp1:
                        s1 = json.loads(resp1.read().decode("utf-8"))
                    self.assertTrue(s1["ok"])
                    saved_path = Path(s1["saved_to"])
                    self.assertEqual(saved_path.parent, fake_home / "Downloads")
                    self.assertEqual(saved_path.name, "dluser.satzprofile")
                    self.assertEqual(saved_path.read_bytes(), base64.b64decode(bundle_b64))

                    # Second save with identical filename avoids overwriting existing export
                    req_save2 = urllib.request.Request(
                        f"http://127.0.0.1:{port_a}/files/save-export",
                        data=json.dumps(
                            {
                                "filename": "dluser.satzprofile",
                                "content_b64": bundle_b64,
                            }
                        ).encode("utf-8"),
                        headers={"Content-Type": "application/json", "X-Satz-Token": "tok-dl"},
                        method="POST",
                    )
                    with urllib.request.urlopen(req_save2, timeout=10) as resp2:
                        s2 = json.loads(resp2.read().decode("utf-8"))
                    self.assertTrue(s2["ok"])
                    self.assertEqual(Path(s2["saved_to"]).name, "dluser-1.satzprofile")

                    # Disallowed file extension is rejected with 400
                    req_bad = urllib.request.Request(
                        f"http://127.0.0.1:{port_a}/files/save-export",
                        data=json.dumps(
                            {
                                "filename": "script.exe",
                                "content_b64": bundle_b64,
                            }
                        ).encode("utf-8"),
                        headers={"Content-Type": "application/json", "X-Satz-Token": "tok-dl"},
                        method="POST",
                    )
                    with self.assertRaises(urllib.error.HTTPError) as ctx:
                        urllib.request.urlopen(req_bad, timeout=10)
                    self.assertEqual(ctx.exception.code, 400)
            finally:
                srv_a.shutdown()
                srv_a.server_close()
                rt_a.close()

    def test_contacts_export_merge_and_tombstones(self) -> None:
        """
        Verifies contacts, multi-emails, aliases, locked fields, and delete tombstones
        travel cleanly inside .satzprofile bundles across devices and merge by email/ID.
        """
        with mock.patch.object(satz_passwords, "keyring", self.kr_a):
            rt_a = self._new_runtime(self.temp_a, self.kr_a)
            rt_a.passwords.create_profile("ContactSyncUser", "999999")
            pid_a = str(rt_a.passwords.active_profile_id)
            rt_a._refresh_active_profile_brain()
            ct_alice = rt_a.mail.contacts.upsert_manual_contact(
                {
                    "display_name": "Alice Export",
                    "company": "SyncCo",
                    "nickname": "Ali",
                    "aliases": ["Ali", "Alice E."],
                    "pinned": True,
                    "emails": [
                        {"email": "alice@syncco.de", "label": "work", "is_primary": True},
                        {"email": "alice@gmail.com", "label": "personal", "is_primary": False},
                    ],
                }
            )
            ct_shared = rt_a.mail.contacts.upsert_manual_contact(
                {
                    "display_name": "Shared Old Name",
                    "emails": [{"email": "shared@partner.org", "label": "work", "is_primary": True}],
                }
            )["contact"]
            ct_del = rt_a.mail.contacts.upsert_manual_contact(
                {
                    "display_name": "Delete Me Later",
                    "emails": [{"email": "deleteme@temp.org", "label": "other", "is_primary": True}],
                }
            )["contact"]
            bundle_a_t1 = base64.b64decode(
                export_profile_bundle(rt_a, pin="999999", passphrase="Correct-Horse-Battery-2026!")["bundle_b64"]
            )
            rt_a.close()

        # Device B imports fresh bundle
        with mock.patch.object(satz_passwords, "keyring", self.kr_b):
            rt_b = self._new_runtime(self.temp_b, self.kr_b)
            res_b = import_profile_bundle(rt_b, bundle_a_t1, "Correct-Horse-Battery-2026!", local_pin="999999")
            self.assertEqual(res_b["import_action"], "create")
            got_alice = rt_b.mail.contacts.get_contact_by_email("alice@syncco.de")
            assert got_alice is not None
            self.assertEqual(got_alice["company"], "SyncCo")
            self.assertEqual(got_alice["nickname"], "Ali")
            self.assertTrue(got_alice["pinned"])
            self.assertIn("Ali", got_alice["aliases"])
            self.assertIn("Alice E.", got_alice["aliases"])
            self.assertEqual(len(got_alice["emails"]), 2)

            # On Device B later: delete `ct_del`, and independently add a distinct-ID local contact with same email? No: update `shared` newer!
            time.sleep(0.02)
            rt_b.mail.contacts.delete_or_hide_contact(ct_del["id"], mode="delete")
            rt_b.mail.contacts.upsert_manual_contact(
                {
                    "id": ct_shared["id"],
                    "display_name": "Shared Newer Name",
                    "role": "CTO",
                }
            )
            bundle_b_t2 = base64.b64decode(
                export_profile_bundle(rt_b, pin="999999", passphrase="Correct-Horse-Battery-2026!")["bundle_b64"]
            )
            rt_b.close()

        # Device A merges Device B's T2 bundle back: tombstone removes `ct_del`, newer edit wins `Shared Newer Name`
        with mock.patch.object(satz_passwords, "keyring", self.kr_a):
            rt_a2 = self._new_runtime(self.temp_a, self.kr_a)
            try:
                rt_a2.passwords.unlock_profile(pid_a, "999999")
                rt_a2.mail.rebind_profile(defer_sync_start=True)
                # Also create an extra local-only contact with same email as another contact? Tested below via merge_action
                merge_res = import_profile_bundle(rt_a2, bundle_b_t2, "Correct-Horse-Battery-2026!", local_pin="999999")
                self.assertEqual(merge_res["import_action"], "merge")
                self.assertIsNone(rt_a2.mail.contacts.get_contact_by_email("deleteme@temp.org"))
                shared_a = rt_a2.mail.contacts.get_contact_by_email("shared@partner.org")
                assert shared_a is not None
                self.assertEqual(shared_a["display_name"], "Shared Newer Name")
                self.assertEqual(shared_a["role"], "CTO")
                # FTS works immediately on merged DB
                self.assertEqual(rt_a2.mail.contacts.suggest("Ali")[0]["email"], "alice@syncco.de")
            finally:
                rt_a2.close()

    def test_import_merge_preserves_local_pin_counts_failures_and_clamps_timestamps(self) -> None:
        future_iso = "2099-01-01T00:00:00Z"
        future_epoch = 4070908800.0
        with mock.patch.object(satz_passwords, "keyring", self.kr_a):
            rt_a = self._new_runtime(self.temp_a, self.kr_a)
            try:
                rt_a.passwords.create_profile("LocalOwner", "654321")
                rt_a.passwords.upsert_service_credential(service="GITHUB", api_key="ghp_local_keep")
                prof = rt_a.passwords.list_profiles()["profiles"][0]
                prof_uuid = prof["uuid"]
                pid = prof["id"]
                rt_a.passwords.lock_profile()

                # Wrong local PIN during merge must increment failed_attempts and trigger lockout
                inc_manifest = {
                    "uuid": prof_uuid,
                    "id": pid,
                    "name": "LocalOwnerFuture",
                    "created_at": "2025-01-01T00:00:00Z",
                    "updated_at": future_iso,
                }
                for _ in range(5):
                    with self.assertRaises(ValueError):
                        rt_a.passwords.prepare_profile_import(
                            inc_manifest,
                            {"GITHUB_API_KEY": "ghp_future_override"},
                            {"k": {"GITHUB_API_KEY": future_epoch}, "d": {}},
                            "111111",
                        )
                with self.assertRaises(ValueError) as lock_ctx:
                    rt_a.passwords.prepare_profile_import(
                        inc_manifest,
                        {},
                        {"k": {}, "d": {}},
                        "654321",
                    )
                self.assertIn("locked", str(lock_ctx.exception).lower())

                # Unsigned lockout clearing in registry must fail closed under lockout HMAC verification
                reg = rt_a.passwords._load_registry()
                reg["profiles"][0]["lockout_until"] = 0.0
                rt_a.passwords._save_registry(reg)
                with self.assertRaises(ValueError) as tamper_ctx:
                    rt_a.passwords.prepare_profile_import(inc_manifest, {}, {"k": {}, "d": {}}, "654321")
                self.assertIn("locked", str(tamper_ctx.exception).lower())

                # Reset lockout state via authenticated helper to verify valid merge behavior cleanly
                reg = rt_a.passwords._load_registry()
                rt_a.passwords._sync_lockout_state(reg["profiles"][0], pid, 0, 0.0)
                rt_a.passwords._save_registry(reg)

                # Providing matching local_pin succeeds, never replaces local PIN with incoming PIN, and clamps timestamps <= now
                now_before = time.time()
                prep = rt_a.passwords.prepare_profile_import(
                    inc_manifest,
                    {"GITHUB_API_KEY": "ghp_future_override"},
                    {"k": {"GITHUB_API_KEY": future_epoch}, "d": {}},
                    "222222",
                    local_pin="654321",
                )
                now_after = time.time()
                self.assertEqual(prep["seal_pin"], "654321")
                self.assertLessEqual(
                    float(prep["merged_meta_ts"]["k"].get("GITHUB_API_KEY") or 0.0),
                    now_after + 1.0,
                )
                self.assertLess(prep["updated_at"], "2030-01-01T00:00:00Z")
                rt_a.passwords.finalize_profile_import(prep, activate=True)
                rt_a.passwords.lock_profile()
                with self.assertRaises(ValueError):
                    rt_a.passwords.unlock_profile(pid, "222222")
                rt_a.passwords.unlock_profile(pid, "654321")
                self.assertTrue(rt_a.passwords.unlocked)
                self.assertGreater(now_before, 0.0)
            finally:
                rt_a.close()

    def test_export_v2_recovery_code_passphrase_bounds_and_legacy_v1_import(self) -> None:
        with mock.patch.object(satz_passwords, "keyring", self.kr_a):
            rt_a = self._new_runtime(self.temp_a, self.kr_a)
            try:
                created = rt_a.passwords.create_profile("RecoveryOwner", "135790")
                pid = created["active_profile"]["id"]
                rt_a.passwords.upsert_service_credential(service="OPENAI", api_key="sk-rec-v2-test")

                # Reject short passphrase or 6-digit PIN on v2 export
                for weak in ("short", "135790", "000000"):
                    with self.assertRaises(ValueError):
                        export_profile_bundle(rt_a, profile_id=pid, pin="135790", passphrase=weak)
                    with self.assertRaises(ValueError):
                        satz_passwords.encrypt_portable_bundle(b'{"v":2}', weak)

                # Export using generated one-time recovery code
                exported = export_profile_bundle(rt_a, profile_id=pid, pin="135790", use_recovery_code=True)
                self.assertEqual(exported["bundle_version"], 2)
                self.assertEqual(exported["format"], "satz-profile-v2")
                self.assertEqual(exported["secret_kind"], "recovery_code")
                rec_code = str(exported.get("recovery_code") or "")
                self.assertGreaterEqual(len(rec_code.replace("-", "")), 20)
                bundle_bytes = base64.b64decode(exported["bundle_b64"])

                # Reject weakened or excessive KDF parameters in forged envelopes
                env = json.loads(bundle_bytes.decode("utf-8"))
                for bad_kdf in (
                    {"t": 2, "m": 262144, "p": 4},
                    {"t": 3, "m": 65536, "p": 4},
                    {"t": 3, "m": 1048576, "p": 4},
                ):
                    bad_env = dict(env)
                    bad_env["kdf"] = bad_kdf
                    with self.assertRaises(ValueError):
                        satz_passwords.decrypt_portable_bundle(json.dumps(bad_env).encode("utf-8"), rec_code)

                # Enforce streaming decompression output cap
                padded_payload = json.dumps({"v": 2, "pad": "A" * (128 * 1024)}).encode("utf-8")
                v2_big = satz_passwords.encrypt_portable_bundle(padded_payload, "Long-Passphrase-Cap-Test-2026!")
                with self.assertRaises(ValueError):
                    satz_passwords.decrypt_portable_bundle(
                        v2_big,
                        "Long-Passphrase-Cap-Test-2026!",
                        max_decompress_bytes=64 * 1024,
                    )

                # Legacy v1 bundle still imports cleanly when created on offline source
                raw_payload = satz_passwords.decrypt_portable_bundle(bundle_bytes, rec_code)
                v1_bundle = satz_passwords.encrypt_portable_bundle_v1(raw_payload, "135790")
            finally:
                rt_a.close()

        # Import v2 recovery-code bundle using stripped lowercase secret + new local PIN
        with mock.patch.object(satz_passwords, "keyring", self.kr_b):
            rt_b = self._new_runtime(self.temp_b, self.kr_b)
            try:
                stripped_code = rec_code.replace("-", "").lower()
                res_v2 = import_profile_bundle(rt_b, bundle_bytes, stripped_code, local_pin="246810")
                self.assertEqual(res_v2["import_action"], "create")
                rt_b.passwords.unlock_profile(res_v2["active_profile_id"], "246810")
                self.assertTrue(rt_b.passwords.unlocked)
                self.assertEqual(rt_b.passwords.get_provider_secret("OPENAI", "api_key"), "sk-rec-v2-test")
            finally:
                rt_b.close()

        # Verify legacy v1 bundle remains importable into a clean device runtime
        temp_c = Path(tempfile.mkdtemp(prefix="satz_v1_import_"))
        self.addCleanup(shutil.rmtree, str(temp_c), True)
        kr_c = MemoryKeyring()
        with mock.patch.object(satz_passwords, "keyring", kr_c):
            rt_c = self._new_runtime(temp_c, kr_c)
            try:
                res_v1 = import_profile_bundle(rt_c, v1_bundle, "135790")
                self.assertEqual(res_v1["import_action"], "create")
                self.assertEqual(rt_c.passwords.get_provider_secret("OPENAI", "api_key"), "sk-rec-v2-test")
            finally:
                rt_c.close()

    def test_export_reauth_grace_and_lockout_hmac_persistence(self) -> None:
        import urllib.error

        with mock.patch.object(satz_passwords, "keyring", self.kr_a):
            rt_a = self._new_runtime(self.temp_a, self.kr_a)
            srv = make_sidecar_server(rt_a, host="127.0.0.1", port=0, auth_token="tok-reauth")
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                port = srv.server_address[1]
                created = rt_a.passwords.create_profile("ReauthUser", "314159")
                pid = created["active_profile"]["id"]

                # Simulate expired 60s reauth window: export without PIN returns 403 reauth_required
                rt_a.passwords._reauth_valid_until = 0.0
                req_no_pin = urllib.request.Request(
                    f"http://127.0.0.1:{port}/profile/export",
                    data=json.dumps({"passphrase": "Reauth-Passphrase-Valid-2026!"}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Satz-Token": "tok-reauth"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as http_ctx:
                    urllib.request.urlopen(req_no_pin, timeout=10)
                self.assertEqual(http_ctx.exception.code, 403)
                err_body = json.loads(http_ctx.exception.read().decode("utf-8"))
                self.assertTrue(err_body.get("reauth_required"))

                # Calling /passwords/reauth opens the 60s grace window so export succeeds without repeating PIN
                req_reauth = urllib.request.Request(
                    f"http://127.0.0.1:{port}/passwords/reauth",
                    data=json.dumps({"pin": "314159"}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Satz-Token": "tok-reauth"},
                    method="POST",
                )
                with urllib.request.urlopen(req_reauth, timeout=10) as r_reauth:
                    self.assertTrue(json.loads(r_reauth.read().decode("utf-8"))["ok"])

                req_with_grace = urllib.request.Request(
                    f"http://127.0.0.1:{port}/profile/export",
                    data=json.dumps({"passphrase": "Reauth-Passphrase-Valid-2026!"}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Satz-Token": "tok-reauth"},
                    method="POST",
                )
                with urllib.request.urlopen(req_with_grace, timeout=30) as r_exp:
                    self.assertTrue(json.loads(r_exp.read().decode("utf-8"))["ok"])

                # Locking profile clears reauth grace window
                rt_a.passwords.lock_profile()
                self.assertFalse(rt_a.passwords.has_valid_reauth())

                # Trigger lockout on unlock and verify deleting HMAC or resetting counters still locks across restarts
                for _ in range(5):
                    with self.assertRaises(ValueError):
                        rt_a.passwords.unlock_profile(pid, "000000")
                reg = rt_a.passwords._load_registry()
                reg["profiles"][0]["failed_attempts"] = 0
                reg["profiles"][0]["lockout_until"] = 0.0
                reg["profiles"][0].pop("lockout_hmac", None)
                rt_a.passwords._save_registry(reg)
            finally:
                srv.shutdown()
                srv.server_close()
                rt_a.close()

            rt_a2 = self._new_runtime(self.temp_a, self.kr_a)
            try:
                with self.assertRaises(ValueError) as lock_after_restart:
                    rt_a2.passwords.unlock_profile(pid, "314159")
                self.assertIn("locked", str(lock_after_restart.exception).lower())
            finally:
                rt_a2.close()

    def test_bundle_rel_dest_and_save_export_edge_cases(self) -> None:
        from satz_profile_bundle import _safe_bundle_rel_dest

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for bad in ("", "D:foo.md", "C:/Windows/win.ini", "note.md:ads", "../escape.md", "/abs.md", "a\x00b.md"):
                self.assertIsNone(_safe_bundle_rel_dest(root, bad), bad)
            ok = _safe_bundle_rel_dest(root, "Notes/valid.md")
            self.assertIsNotNone(ok)
            assert ok is not None
            self.assertEqual(ok[0], "Notes/valid.md")


if __name__ == "__main__":
    unittest.main()
