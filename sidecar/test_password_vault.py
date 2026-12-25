#!/usr/bin/env python3
"""
M1-M7 tests for the v0.35 Password Vault & Autofill stack (`sidecar/satz_passwords.py`).
All tests isolate OS keyring access with SATZ_MEMORY_KEYRING=1 and temporary directories.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("SATZ_MEMORY_KEYRING", "1")
os.environ.setdefault("SATZ_DISABLE_AUTO_NEWS_SYNC", "1")

SIDECAR_DIR = Path(__file__).resolve().parent
SGS_ROOT = SIDECAR_DIR.parent.parent / "sgs"
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))
if str(SGS_ROOT) not in sys.path:
    sys.path.insert(0, str(SGS_ROOT))

import satz_passwords  # noqa: E402
from satz_models import (  # noqa: E402
    SatzSidecarRuntime,
    is_sensitive_vault_route,
    make_sidecar_server,
    sanitize_http_log_payload,
)
from satz_profile_bundle import export_profile_bundle, import_profile_bundle  # noqa: E402


def _make_runtime(base_dir: Path, autolock_minutes: float = 30.0) -> SatzSidecarRuntime:
    base_dir.mkdir(parents=True, exist_ok=True)
    rt = SatzSidecarRuntime(sgs_root=SGS_ROOT, store_path=base_dir / "planck_store.sqlite")
    rt.mail.pipeline.stop_worker()
    rt.stop_news_sync_worker()
    rt.passwords.vault_autolock_minutes = autolock_minutes
    return rt


class TestPasswordVaultM1(unittest.TestCase):
    def setUp(self) -> None:
        self._old_kr_env = os.environ.get("SATZ_MEMORY_KEYRING")
        os.environ["SATZ_MEMORY_KEYRING"] = "1"
        self.tmp = Path(tempfile.mkdtemp(prefix="satz_test_pw_m1_"))

    def tearDown(self) -> None:
        if self._old_kr_env is None:
            os.environ.pop("SATZ_MEMORY_KEYRING", None)
        else:
            os.environ["SATZ_MEMORY_KEYRING"] = self._old_kr_env

    def test_v2_encryption_roundtrip_and_lock_clears_caches(self) -> None:
        rt = _make_runtime(self.tmp / "rt1")
        try:
            pm = rt.passwords
            pm.create_profile("Vault Two", "123456")
            pid = pm.active_profile_id
            assert pid
            created = pm.create_login(
                title="GitHub",
                origins=["https://github.com"],
                username="nikita@example.com",
                password="Correct-Horse-Battery-Staple!",
                notes="Primary account",
            )
            lid = created["login"]["id"]
            self.assertNotIn("Correct-Horse", json.dumps(created))

            ns = pm.add_never_save("accounts.google.com")
            self.assertIn("accounts.google.com", ns["never_save"])

            # Verify encrypted vault.enc uses satz-vault/2 plaintext and has no plaintext secret leaks on disk
            vault_path = pm.get_profile_vault_path(pid)
            assert vault_path and vault_path.exists()
            raw_enc_text = vault_path.read_text(encoding="utf-8")
            self.assertNotIn("Correct-Horse-Battery-Staple!", raw_enc_text)
            self.assertNotIn("nikita@example.com", raw_enc_text)

            dk = pm._get_device_key(pid, create_if_missing=False)
            assert dk is not None
            envelope = json.loads(raw_enc_text)
            decrypted_pt = satz_passwords.decrypt_vault_payload(envelope, "123456", dk)
            decrypted_obj = json.loads(decrypted_pt)
            self.assertEqual(decrypted_obj["format"], "satz-vault/2")
            self.assertEqual(len(decrypted_obj["logins"]), 1)
            self.assertEqual(decrypted_obj["never_save"], ["accounts.google.com"])

            # Verify lock clears RAM caches
            self.assertEqual(len(pm._unlocked_logins_cache), 1)
            self.assertEqual(pm._unlocked_never_save_cache, ["accounts.google.com"])
            pm.lock_profile()
            self.assertFalse(pm.unlocked)
            self.assertEqual(pm._unlocked_logins_cache, [])
            self.assertEqual(pm._unlocked_never_save_cache, [])
            self.assertEqual(pm._unlocked_env_cache, {})

            # Re-unlock restores logins and never_save, and reveal requires valid PIN
            pm.unlock_profile(pid, "123456")
            listed = pm.list_logins()
            self.assertEqual(len(listed["logins"]), 1)
            self.assertEqual(listed["logins"][0]["id"], lid)
            self.assertNotIn("password", listed["logins"][0])
            rev = pm.reveal_login_secret(lid, pin="123456")
            self.assertEqual(rev["password"], "Correct-Horse-Battery-Staple!")

            # Verify autolock clears caches too
            pm._last_activity_ts = time.time() - (pm.vault_autolock_minutes * 60.0 + 10.0)
            pm._check_autolock()
            self.assertFalse(pm.unlocked)
            self.assertEqual(pm._unlocked_logins_cache, [])
            self.assertEqual(pm._unlocked_never_save_cache, [])
        finally:
            rt.close()

    def test_v1_migration_creates_single_backup_and_preserves_mail_provider_oauth(self) -> None:
        rt = _make_runtime(self.tmp / "rt_mig")
        try:
            pm = rt.passwords
            pm.create_profile("Migrator", "246810")
            pid = pm.active_profile_id
            assert pid
            pdir = pm.get_profile_dir(pid)

            # Seed mail.sqlite account referencing vault_prefix GMAIL_WORK
            mail_db = pdir / "mail.sqlite"
            conn = sqlite3.connect(str(mail_db))
            conn.execute(
                """
                INSERT OR REPLACE INTO accounts
                  (id, label, email, protocol, in_host, in_port, in_security, smtp_host, smtp_port, smtp_security, vault_prefix)
                VALUES ('m1', 'Work Mail', 'alice@work.com', 'imap', 'imap.gmail.com', 993, 'ssl', 'smtp.gmail.com', 587, 'starttls', 'GMAIL_WORK')
                """
            )
            conn.commit()
            conn.close()

            # Overwrite vault.enc with an authentic v1 env-text vault
            dk = pm._get_device_key(pid, create_if_missing=False)
            assert dk is not None
            v1_env_text = (
                "# Legacy v1 vault\n"
                "GEMINI_API_KEY=gem-key-123\n"
                "GOOGLE_OAUTH_ACCESS_TOKEN=oauth-tok-xyz\n"
                "GOOGLE_OAUTH_REFRESH_TOKEN=oauth-ref-xyz\n"
                "GMAIL_WORK_USERNAME=alice@work.com\n"
                "GMAIL_WORK_PASSWORD=work-app-pass\n"
                "WORKMAIL_USERNAME=bob@corp.com\n"
                "WORKMAIL_PASSWORD=corp-app-pass\n"
                "WORKMAIL_IMAP_HOST=imap.corp.com\n"
                "GITHUB_USERNAME=feamando\n"
                "GITHUB_PASSWORD=gh-web-secret!\n"
                "GITHUB_URL=https://github.com/login\n"
                "PORTAL_USERNAME=alice\n"
                "PORTAL_PASSWORD=portal-secret!\n"
                "PORTAL_URL=https://portal.acme.example/auth\n"
            )
            v1_envelope = satz_passwords.encrypt_vault_payload(v1_env_text, "246810", dk)
            vault_path = pdir / "vault.enc"
            v1_bytes = (json.dumps(v1_envelope, indent=2) + "\n").encode("utf-8")
            vault_path.write_bytes(v1_bytes)
            pm.lock_profile()

            # Unlock triggers v1 -> v2 migration + writes vault.v1.bak.enc once
            pm.unlock_profile(pid, "246810")
            bak_path = pdir / "vault.v1.bak.enc"
            self.assertTrue(bak_path.is_file(), "vault.v1.bak.enc must be written on first v1->v2 rewrite")
            self.assertEqual(bak_path.read_bytes(), v1_bytes)
            # Verify backup still decrypts to original v1 plaintext
            bak_pt = satz_passwords.decrypt_vault_payload(json.loads(bak_path.read_text(encoding="utf-8")), "246810", dk)
            self.assertIn("GITHUB_PASSWORD=gh-web-secret!", bak_pt)

            # Verify mail/provider/OAuth keys stay in secrets, web logins moved to logins[]
            self.assertEqual(pm._unlocked_env_cache.get("GEMINI_API_KEY"), "gem-key-123")
            self.assertEqual(pm._unlocked_env_cache.get("GOOGLE_OAUTH_ACCESS_TOKEN"), "oauth-tok-xyz")
            self.assertEqual(pm._unlocked_env_cache.get("GMAIL_WORK_PASSWORD"), "work-app-pass")
            self.assertEqual(pm._unlocked_env_cache.get("WORKMAIL_PASSWORD"), "corp-app-pass")
            self.assertNotIn("GITHUB_PASSWORD", pm._unlocked_env_cache)
            self.assertNotIn("PORTAL_PASSWORD", pm._unlocked_env_cache)

            titles = {e["title"]: e for e in pm._unlocked_logins_cache}
            self.assertIn("GitHub", titles)
            self.assertEqual(titles["GitHub"]["origins"], ["https://github.com"])
            self.assertIn("portal.acme.example", titles)

            # Subsequent vault write must NOT overwrite vault.v1.bak.enc
            pm.create_login(title="Extra", origins=["https://extra.example"], username="u", password="pw")
            self.assertEqual(bak_path.read_bytes(), v1_bytes)
        finally:
            rt.close()

    def test_psl_matching_public_private_ip_scheme_and_ranking(self) -> None:
        # PSL unit checks
        self.assertEqual(satz_passwords.etld_plus_1("a.co.uk"), "a.co.uk")
        self.assertEqual(satz_passwords.etld_plus_1("b.co.uk"), "b.co.uk")
        self.assertEqual(satz_passwords.etld_plus_1("user1.github.io"), "user1.github.io")
        self.assertEqual(satz_passwords.etld_plus_1("user2.github.io"), "user2.github.io")
        self.assertEqual(satz_passwords.etld_plus_1("app.example.com"), "example.com")
        self.assertEqual(satz_passwords.etld_plus_1("auth.example.com"), "example.com")
        self.assertIsNone(satz_passwords.etld_plus_1("127.0.0.1"))
        self.assertIsNone(satz_passwords.etld_plus_1("http://localhost:3000"))
        self.assertIsNone(satz_passwords.etld_plus_1("intranet"))

        rt = _make_runtime(self.tmp / "rt_psl")
        try:
            pm = rt.passwords
            pm.create_profile("PSL User", "135790")
            # Seed entries for PSL & scheme checks
            a_couk = pm.create_login(title="A co uk", origins=["https://a.co.uk"], username="ua", password="pa")["login"]["id"]
            u1_ghio = pm.create_login(title="User1 Pages", origins=["https://user1.github.io"], username="u1", password="p1")["login"]["id"]
            ex_app = pm.create_login(title="Example App", origins=["https://app.example.com"], username="uex", password="pex")["login"]["id"]
            gh_http = pm.create_login(title="HTTP GitHub", origins=["http://github.com"], username="uhttp", password="phttp")["login"]["id"]
            gh_www = pm.create_login(title="WWW GitHub", origins=["https://www.github.com"], username="uwww", password="pwww")["login"]["id"]
            gh_exact_older = pm.create_login(title="Exact Old", origins=["https://github.com"], username="uold", password="pold")["login"]["id"]
            gh_exact_newer = pm.create_login(title="Exact New", origins=["https://github.com"], username="unew", password="pnew")["login"]["id"]
            ip_entry = pm.create_login(title="Local Dev", origins=["http://127.0.0.1:8080"], username="dev", password="pdev")["login"]["id"]
            _ = a_couk, u1_ghio

            # Update recency on gh_exact_newer via fill
            fill_res = pm.get_login_fill_payload("https://github.com/login", login_id=gh_exact_newer)
            self.assertEqual(fill_res["password"], "pnew")

            # Check b.co.uk and user2.github.io NEVER match a.co.uk or user1.github.io
            m_b = pm.match_logins("https://b.co.uk/login")
            self.assertEqual(m_b["primary"], [])
            self.assertEqual(m_b["related"], [])

            m_gh2 = pm.match_logins("https://user2.github.io/")
            self.assertEqual(m_gh2["primary"], [])
            self.assertEqual(m_gh2["related"], [])

            # Check auth.example.com sees app.example.com ONLY in related (not primary!)
            m_auth = pm.match_logins("https://auth.example.com/signin")
            self.assertEqual(m_auth["primary"], [])
            self.assertEqual([x["id"] for x in m_auth["related"]], [ex_app])
            self.assertEqual(m_auth["etld_plus_1"], "example.com")
            self.assertIsNone(pm.find_credentials_for_target("https://auth.example.com/signin"))

            # Check HTTPS github.com excludes http://github.com and ranks exact+most recent first, www second
            m_gh = pm.match_logins("https://github.com/login")
            p_ids = [x["id"] for x in m_gh["primary"]]
            self.assertEqual(p_ids, [gh_exact_newer, gh_exact_older, gh_www])
            self.assertNotIn(gh_http, p_ids)
            self.assertNotIn(gh_http, [x["id"] for x in m_gh["related"]])

            # HTTP page never matches https://-only entry
            m_gh_http = pm.match_logins("http://github.com/login")
            self.assertEqual([x["id"] for x in m_gh_http["primary"]], [gh_http])

            # IP literal only matches exact host, never shows up as related on another IP
            m_ip2 = pm.match_logins("http://127.0.0.2:8080/")
            self.assertEqual(m_ip2["primary"], [])
            self.assertEqual(m_ip2["related"], [])
            m_ip1 = pm.match_logins("http://127.0.0.1:8080/")
            self.assertEqual([x["id"] for x in m_ip1["primary"]], [ip_entry])

            # Legacy find_credentials_for_target checks logins first (primary), then falls back to secrets
            fc_gh = pm.find_credentials_for_target("https://github.com/settings")
            assert fc_gh is not None
            self.assertEqual(fc_gh["username"], "unew")
            self.assertEqual(fc_gh["password"], "pnew")
            self.assertEqual(fc_gh["matched_from"], "logins")

            pm.upsert_service_credential("LEGACY_SVC", username="luser", password="lpw", url="https://legacy.example.org")
            fc_leg = pm.find_credentials_for_target("https://legacy.example.org/login")
            assert fc_leg is not None
            self.assertEqual(fc_leg["password"], "lpw")
            self.assertEqual(fc_leg["matched_from"], "secrets")
        finally:
            rt.close()

    def test_merge_vault_payload_v2_lww_tombstones_collision_and_bundle_upgrade(self) -> None:
        base_t = 1765000000.0
        # 1. LWW update + delete tombstone + resurrection + id collision
        local_payload = {
            "format": "satz-vault/2",
            "secrets": {"BRAVE_API_KEY": "old-brave"},
            "logins": [
                {"id": "l-upd", "title": "Site A", "origins": ["https://a.com"], "username": "u", "password": "old", "updated_at": base_t + 1},
                {"id": "l-col", "title": "Collided", "origins": ["https://col.com"], "username": "alice", "password": "pwA", "updated_at": base_t + 5},
                {"id": "l-res", "title": "Resurrect", "origins": ["https://res.com"], "username": "r", "password": "resumed", "updated_at": base_t + 20},
            ],
            "never_save": ["old.example.com"],
            "meta_ts": {
                "k": {"BRAVE_API_KEY": base_t + 1},
                "d": {},
                "l": {"l-upd": base_t + 1, "l-col": base_t + 5, "l-res": base_t + 20},
                "ld": {"l-del": base_t + 15},
                "n": {"old.example.com": base_t + 2},
            },
        }
        incoming_payload = {
            "format": "satz-vault/2",
            "secrets": {"BRAVE_API_KEY": "new-brave"},
            "logins": [
                {"id": "l-upd", "title": "Site A", "origins": ["https://a.com"], "username": "u", "password": "new", "updated_at": base_t + 10},
                {"id": "l-del", "title": "Deleted", "origins": ["https://del.com"], "username": "d", "password": "pd", "updated_at": base_t + 3},
                {"id": "l-col", "title": "Collided", "origins": ["https://col.com"], "username": "alice", "password": "pwB", "updated_at": base_t + 5},
            ],
            "never_save": ["accounts.google.com"],
            "meta_ts": {
                "k": {"BRAVE_API_KEY": base_t + 10},
                "d": {},
                "l": {"l-upd": base_t + 10, "l-del": base_t + 3, "l-col": base_t + 5},
                "ld": {"l-res": base_t + 4},
                "n": {"accounts.google.com": base_t + 8},
            },
        }
        merged = satz_passwords.merge_vault_payload_v2(local_payload, incoming_payload)
        self.assertEqual(merged["secrets"]["BRAVE_API_KEY"], "new-brave")
        by_title = {e["title"]: e for e in merged["logins"]}
        self.assertEqual(by_title["Site A"]["password"], "new")
        self.assertEqual(by_title["Site A"]["history"][0]["password"], "old")
        self.assertNotIn("Deleted", by_title)
        self.assertIn("Resurrect", by_title)
        self.assertIn("l-del", merged["meta_ts"]["ld"])
        self.assertEqual(merged["conflicts"], 1)
        conflict_entries = [e for e in merged["logins"] if e.get("needs_review")]
        self.assertEqual(len(conflict_entries), 1)
        self.assertIn("conflict", conflict_entries[0]["title"].lower())
        self.assertEqual(sorted(merged["never_save"]), ["accounts.google.com", "old.example.com"])

        # 2. Bundle export/import roundtrip for v2 AND upgrade of legacy v1 bundle
        rt_a = _make_runtime(self.tmp / "rt_exp_a")
        rt_b = _make_runtime(self.tmp / "rt_exp_b")
        try:
            rt_a.passwords.create_profile("SyncProfile", "556677")
            rt_a.passwords.create_login(title="Notion", origins=["https://notion.so"], username="sync@example.com", password="v2-bundle-password")
            rt_a.passwords.add_never_save("login.live.com")
            exported = export_profile_bundle(
                rt_a,
                pin="556677",
                passphrase="Sync-Passphrase-Long-1!",
            )
            raw_bundle = base64.b64decode(exported["bundle_b64"])
            imported = import_profile_bundle(
                rt_b,
                raw_bundle,
                "Sync-Passphrase-Long-1!",
                local_pin="556677",
            )
            self.assertEqual(imported["import_action"], "create")
            self.assertEqual(len(rt_b.passwords._unlocked_logins_cache), 1)
            self.assertEqual(rt_b.passwords._unlocked_logins_cache[0]["title"], "Notion")
            self.assertEqual(rt_b.passwords._unlocked_never_save_cache, ["login.live.com"])

            # Synthesize a v1 .satzprofile bundle (no logins key, only flat env + mail account)
            v1_bundle_obj = {
                "bundle_version": 1,
                "exported_at": "2026-10-01T00:00:00Z",
                "manifest": {
                    "uuid": "11111111-2222-3333-4444-555555555555",
                    "id": "legacy-bundle",
                    "name": "Legacy Bundle",
                    "created_at": "2026-10-01T00:00:00Z",
                    "updated_at": "2026-10-01T00:00:00Z",
                },
                "vault": {
                    "env": {
                        "GMAIL_USERNAME": "mailuser@gmail.com",
                        "GMAIL_PASSWORD": "app-pw-stay-secret",
                        "GITHUB_USERNAME": "v1git",
                        "GITHUB_PASSWORD": "v1-git-login-pw",
                        "GITHUB_URL": "https://github.com",
                    },
                    "meta_ts": {"k": {}, "d": {}},
                },
                "brain_files": {},
                "planck_store": {},
                "mail_store": {
                    "accounts": [
                        {
                            "id": "mail-1",
                            "label": "Gmail",
                            "email": "mailuser@gmail.com",
                            "protocol": "imap",
                            "in_host": "imap.gmail.com",
                            "in_port": 993,
                            "in_security": "ssl",
                            "smtp_host": "smtp.gmail.com",
                            "smtp_port": 587,
                            "smtp_security": "starttls",
                            "vault_prefix": "GMAIL",
                        }
                    ]
                },
                "drives_store": {},
            }
            v1_bundle_bytes = satz_passwords.encrypt_portable_bundle_v1(
                json.dumps(v1_bundle_obj).encode("utf-8"), "334455"
            )
            rt_c = _make_runtime(self.tmp / "rt_exp_c")
            try:
                imp_v1 = import_profile_bundle(rt_c, v1_bundle_bytes, "334455")
                self.assertEqual(imp_v1["import_action"], "create")
                self.assertEqual(rt_c.passwords._unlocked_env_cache.get("GMAIL_PASSWORD"), "app-pw-stay-secret")
                self.assertNotIn("GITHUB_PASSWORD", rt_c.passwords._unlocked_env_cache)
                self.assertEqual(len(rt_c.passwords._unlocked_logins_cache), 1)
                self.assertEqual(rt_c.passwords._unlocked_logins_cache[0]["username"], "v1git")
            finally:
                rt_c.close()
        finally:
            rt_a.close()
            rt_b.close()


class TestPasswordVaultM2Http(unittest.TestCase):
    def setUp(self) -> None:
        self._old_kr_env = os.environ.get("SATZ_MEMORY_KEYRING")
        os.environ["SATZ_MEMORY_KEYRING"] = "1"
        self.tmp = Path(tempfile.mkdtemp(prefix="satz_test_pw_m2_"))
        self.rt = _make_runtime(self.tmp / "rt_http")
        self.token = "test-ui-token-123"
        self.native_token = "test-native-token-999"
        self.server = make_sidecar_server(
            self.rt,
            host="127.0.0.1",
            port=0,
            auth_token=self.token,
            native_token=self.native_token,
        )
        self.port = self.server.server_address[1]
        import threading

        self.srv_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.srv_thread.start()

    def tearDown(self) -> None:
        try:
            self.server.shutdown()
            self.server.server_close()
        except Exception:
            pass
        try:
            self.rt.close()
        except Exception:
            pass
        if self._old_kr_env is None:
            os.environ.pop("SATZ_MEMORY_KEYRING", None)
        else:
            os.environ["SATZ_MEMORY_KEYRING"] = self._old_kr_env

    def _req(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        *,
        headers: dict[str, str] | None = None,
        use_token: bool = True,
    ) -> tuple[int, dict]:
        import http.client

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            hdrs = {"Content-Type": "application/json"}
            if use_token:
                hdrs["X-Satz-Token"] = self.token
            if headers:
                hdrs.update(headers)
            raw = json.dumps(body).encode("utf-8") if body is not None else (b"{}" if method == "POST" else None)
            conn.request(method, path, body=raw, headers=hdrs)
            resp = conn.getresponse()
            data = json.loads(resp.read().decode("utf-8") or "{}")
            return resp.status, data
        finally:
            conn.close()

    def test_native_token_isolation_cors_and_fill_payload(self) -> None:
        self.rt.passwords.create_profile("HttpUser", "112233")
        c_code, c_data = self._req(
            "POST",
            "/passwords/logins",
            {
                "title": "Example",
                "origins": ["https://example.com"],
                "username": "alice@example.com",
                "password": "SuperSecretValue#42",
            },
        )
        self.assertEqual(c_code, 200)
        lid = c_data["login"]["id"]
        self.assertNotIn("SuperSecretValue#42", json.dumps(c_data))

        # 1. X-Satz-Token MUST NOT unlock /passwords/fill_payload or /passwords/pending/stage
        st1, _ = self._req("POST", "/passwords/fill_payload", {"url": "https://example.com/login"})
        self.assertEqual(st1, 401)
        st2, _ = self._req(
            "POST",
            "/passwords/pending/stage",
            {"origin": "https://example.com", "username": "alice", "password": "abc"},
        )
        self.assertEqual(st2, 401)

        # 2. Even with X-Satz-Native-Token, any browser Origin header is rejected with 403
        st_org, _ = self._req(
            "POST",
            "/passwords/fill_payload",
            {"url": "https://example.com/login"},
            use_token=False,
            headers={"X-Satz-Native-Token": self.native_token, "Origin": "https://evil.example"},
        )
        self.assertEqual(st_org, 403)

        # 3. Valid native token gets payload & updates usage metrics; /passwords/match NEVER leaks passwords
        st_ok, fill_data = self._req(
            "POST",
            "/passwords/fill_payload",
            {"url": "https://example.com/login", "login_id": lid},
            use_token=False,
            headers={"X-Satz-Native-Token": self.native_token},
        )
        self.assertEqual(st_ok, 200)
        self.assertEqual(fill_data["password"], "SuperSecretValue#42")

        m_code, m_data = self._req("POST", "/passwords/match", {"url": "https://example.com/login"})
        self.assertEqual(m_code, 200)
        self.assertEqual(len(m_data["primary"]), 1)
        self.assertEqual(m_data["primary"][0]["times_used"], 1)
        self.assertNotIn("SuperSecretValue#42", json.dumps(m_data))

        g_code, g_data = self._req("GET", "/passwords/logins")
        self.assertEqual(g_code, 200)
        self.assertNotIn("SuperSecretValue#42", json.dumps(g_data))

        # 4. Origin mismatch against unrelated URL rejected cleanly
        st_mm, _ = self._req(
            "POST",
            "/passwords/fill_payload",
            {"url": "https://other.org/login", "login_id": lid},
            use_token=False,
            headers={"X-Satz-Native-Token": self.native_token},
        )
        self.assertEqual(st_mm, 403)

    def test_pending_staging_commit_never_save_locked_slot_and_cap(self) -> None:
        pending_pid = self.rt.passwords.create_profile("PendingUser", "654321")["active_profile_id"]

        # Stage capture while unlocked
        s_code, s_data = self._req(
            "POST",
            "/passwords/pending/stage",
            {
                "origin": "https://app.test.example/login",
                "username": "bob",
                "password": "InitialPassword!1",
            },
            use_token=False,
            headers={"X-Satz-Native-Token": self.native_token},
        )
        self.assertEqual(s_code, 200)
        self.assertTrue(s_data["staged"])
        pid1 = s_data["pending"]["pending_id"]
        self.assertNotIn("InitialPassword!1", json.dumps(s_data))

        # GET /passwords/pending returns metadata only
        gp_code, gp_data = self._req("GET", "/passwords/pending")
        self.assertEqual(gp_code, 200)
        self.assertEqual(len(gp_data["pending"]), 1)
        self.assertNotIn("InitialPassword!1", json.dumps(gp_data))

        # Commit saves to vault; repeat capture is ignored as unchanged
        cm_code, cm_data = self._req("POST", "/passwords/pending/commit", {"pending_id": pid1})
        self.assertEqual(cm_code, 200)
        self.assertEqual(cm_data["action"], "created")
        login_id = cm_data["login"]["id"]

        rep_code, rep_data = self._req(
            "POST",
            "/passwords/pending/stage",
            {
                "origin": "https://app.test.example",
                "username": "bob",
                "password": "InitialPassword!1",
            },
            use_token=False,
            headers={"X-Satz-Native-Token": self.native_token},
        )
        self.assertEqual(rep_code, 200)
        self.assertTrue(rep_data["ignored"])
        self.assertEqual(rep_data["reason"], "unchanged")

        # Changed password -> mode "update" -> commit appends old password to history
        u_code, u_data = self._req(
            "POST",
            "/passwords/pending/stage",
            {
                "origin": "https://app.test.example",
                "username": "bob",
                "password": "RotatedPassword!2",
            },
            use_token=False,
            headers={"X-Satz-Native-Token": self.native_token},
        )
        self.assertEqual(u_code, 200)
        self.assertEqual(u_data["pending"]["mode"], "update")
        self.assertEqual(u_data["pending"]["matching_login_id"], login_id)

        cm2_code, cm2_data = self._req("POST", "/passwords/pending/commit", {"pending_id": u_data["pending"]["pending_id"]})
        self.assertEqual(cm2_code, 200)
        self.assertEqual(cm2_data["action"], "updated")
        self.assertEqual(cm2_data["login"]["history_count"], 1)

        # Reveal requires reauth/PIN
        rev_denied, _ = self._req("POST", "/passwords/logins/reveal", {"id": login_id})
        self.assertEqual(rev_denied, 403)
        rev_ok, rev_data = self._req("POST", "/passwords/logins/reveal", {"id": login_id, "pin": "654321"})
        self.assertEqual(rev_ok, 200)
        self.assertEqual(rev_data["password"], "RotatedPassword!2")
        self.assertEqual(rev_data["history"][0]["password"], "InitialPassword!1")
        # 60s reauth grace allows second reveal without re-typing PIN
        rev_grace, rev_grace_data = self._req("POST", "/passwords/logins/reveal", {"id": login_id})
        self.assertEqual(rev_grace, 200)
        self.assertEqual(rev_grace_data["password"], "RotatedPassword!2")

        # Never-save blocks future captures on that host
        ns_code, _ = self._req("POST", "/passwords/never_save/add", {"origin": "https://blocked.example"})
        self.assertEqual(ns_code, 200)
        st_blk, st_blk_data = self._req(
            "POST",
            "/passwords/pending/stage",
            {"origin": "https://blocked.example/signin", "username": "x", "password": "pw"},
            use_token=False,
            headers={"X-Satz-Native-Token": self.native_token},
        )
        self.assertEqual(st_blk, 200)
        self.assertTrue(st_blk_data["ignored"])
        self.assertEqual(st_blk_data["reason"], "never_save")

        # Cap 8 pending slots & locked slot behavior
        for idx in range(10):
            self._req(
                "POST",
                "/passwords/pending/stage",
                {"origin": f"https://site-{idx}.example", "username": "u", "password": f"p-{idx}"},
                use_token=False,
                headers={"X-Satz-Native-Token": self.native_token},
            )
        _, cap_list = self._req("GET", "/passwords/pending")
        self.assertEqual(len(cap_list["pending"]), 8)

        # Lock clears pending items & reauth grace; stage while locked stores in locked_slot
        self.rt.passwords.lock_profile()
        self.assertEqual(self.rt.passwords.list_pending()["pending"], [])
        self.assertFalse(self.rt.passwords.has_valid_reauth())
        lk_code, lk_data = self._req(
            "POST",
            "/passwords/pending/stage",
            {"origin": "https://lockedsite.example", "username": "luk", "password": "LockedSlotPassword9"},
            use_token=False,
            headers={"X-Satz-Native-Token": self.native_token},
        )
        self.assertEqual(lk_code, 200)
        self.assertTrue(lk_data["locked"])
        self.rt.passwords.unlock_profile(pending_pid, "654321")
        promoted = self._req("GET", "/passwords/pending")[1]
        self.assertEqual(len(promoted["pending"]), 1)
        self.assertEqual(promoted["pending"][0]["host"], "lockedsite.example")

    def test_generator_export_and_log_suppression(self) -> None:
        self.rt.passwords.create_profile("GenUser", "998877")
        # Random generator constraints
        g_code, g_data = self._req(
            "POST",
            "/passwords/generate",
            {"length": 24, "digits": True, "symbols": True, "uppercase": True, "lowercase": True, "avoid_ambiguous": True},
        )
        self.assertEqual(g_code, 200)
        pw = g_data["password"]
        self.assertEqual(len(pw), 24)
        for ch in "0O1lI":
            self.assertNotIn(ch, pw)
        self.assertTrue(any(c.isdigit() for c in pw))
        self.assertTrue(any(c.isupper() for c in pw))
        self.assertTrue(any(c.islower() for c in pw))

        # Passphrase mode
        p_code, p_data = self._req("POST", "/passwords/generate", {"mode": "passphrase", "word_count": 5})
        self.assertEqual(p_code, 200)
        self.assertEqual(len(p_data["password"].split("-")), 5)

        # Export CSV requires re-auth and emits clean CSV
        self._req(
            "POST",
            "/passwords/logins",
            {"title": "Bank", "origins": ["https://bank.example"], "username": "me", "password": "ExportSecret!9"},
        )
        exp_denied, _ = self._req("POST", "/passwords/export", {})
        self.assertEqual(exp_denied, 403)
        exp_ok, exp_data = self._req("POST", "/passwords/export", {"pin": "998877"})
        self.assertEqual(exp_ok, 200)
        self.assertIn("ExportSecret!9", exp_data["csv"])
        self.assertIn("name,url,username,password,note", exp_data["csv"])

        # Sensitive route log suppression
        self.assertTrue(is_sensitive_vault_route("/passwords/fill_payload"))
        self.assertTrue(is_sensitive_vault_route("/profile/unlock"))
        self.assertEqual(sanitize_http_log_payload("/passwords/logins", {"password": "secret"}), "<redacted-vault-body>")

        # Ensure telemetry never stores password or origin values
        telem_summary = self.rt.telemetry.export_pending_batch(limit=200)
        telem_dump = json.dumps(telem_summary)
        self.assertNotIn("SuperSecretValue#42", telem_dump)
        self.assertNotIn("RotatedPassword!2", telem_dump)
        self.assertNotIn("lockedsite.example", telem_dump)

    def test_5_format_csv_import_conflicts_shred_and_lock_clearing(self) -> None:
        csv_pid = self.rt.passwords.create_profile("CsvUser", "223344")["active_profile_id"]
        self._req(
            "POST",
            "/passwords/logins",
            {"title": "GitHub", "origins": ["https://github.com"], "username": "alice", "password": "OldGitHubPassword!1"},
        )

        # 1. Chrome CSV with conflict + new + exact duplicate
        chrome_csv = (
            "name,url,username,password,note\n"
            "GitHub,https://github.com/login,alice,NewGitHubPassword!2,work\n"
            "Notion,https://notion.so,alice@ex.com,NotionSecret!3,notes\n"
        )
        pr_code, pr = self._req("POST", "/passwords/import/preview", {"csv_text": chrome_csv})
        self.assertEqual(pr_code, 200)
        self.assertEqual(pr["format"], "chrome")
        self.assertEqual(pr["counts"]["new"], 1)
        self.assertEqual(pr["counts"]["conflicts"], 1)
        self.assertNotIn("NewGitHubPassword!2", json.dumps(pr))
        self.assertNotIn("NotionSecret!3", json.dumps(pr))

        # Commit with overwrite
        cm_code, cm = self._req(
            "POST",
            "/passwords/import/commit",
            {"preview_id": pr["preview_id"], "conflict_policy": "overwrite"},
        )
        self.assertEqual(cm_code, 200)
        self.assertEqual(cm["added"], 1)
        self.assertEqual(cm["updated"], 1)

        # 2. Firefox, Safari, Bitwarden, 1Password format detection
        fx_csv = "url,username,password,httpRealm,formActionOrigin,guid\nhttps://fx.example,fuser,FxSecret!1,,https://fx.example,g1\n"
        sf_csv = "Title,URL,Username,Password,Notes,OTPAuth\nSafariSite,https://safari.example,suser,SfSecret!2,n,\n"
        bw_csv = (
            "folder,favorite,type,name,notes,fields,reprompt,login_uri,login_username,login_password,login_totp\n"
            ",0,note,SecureNote,body,,,,,,\n"
            ",0,login,BW Site,n,,,https://bw.example,buser,BwSecret!3,\n"
        )
        op_csv = "Title,Url,Username,Password,Notes,Type\nOnePass,https://1p.example,ouser,OpSecret!4,n,Login\n"

        for expected_fmt, raw_csv in [
            ("firefox", fx_csv),
            ("safari", sf_csv),
            ("bitwarden", bw_csv),
            ("1password", op_csv),
        ]:
            c_code, c_data = self._req("POST", "/passwords/import/preview", {"csv_text": raw_csv})
            self.assertEqual(c_code, 200)
            self.assertEqual(c_data["format"], expected_fmt)
            self._req("POST", "/passwords/import/commit", {"preview_id": c_data["preview_id"], "conflict_policy": "skip"})

        listed = self._req("GET", "/passwords/logins")[1]["logins"]
        self.assertEqual(len(listed), 6)

        # 3. File-backed preview + shred_source=True unlinks file securely from Downloads/Desktop only
        from unittest import mock

        fake_home = self.tmp / "fake_home"
        dl_dir = fake_home / "Downloads"
        docs_dir = fake_home / "Documents"
        dl_dir.mkdir(parents=True, exist_ok=True)
        docs_dir.mkdir(parents=True, exist_ok=True)
        csv_file = dl_dir / "export_secret.csv"
        csv_file.write_text("name,url,username,password\nTempSite,https://shred.example,s,ShredPw!9\n", encoding="utf-8")
        with mock.patch.object(Path, "home", return_value=fake_home):
            pf_code, pf = self._req("POST", "/passwords/import/preview", {"path": str(csv_file)})
            self.assertEqual(pf_code, 200)
            self.assertTrue(pf["has_source_file"])
            cf_code, cf = self._req(
                "POST",
                "/passwords/import/commit",
                {"preview_id": pf["preview_id"], "conflict_policy": "skip", "shred_source": True},
            )
            self.assertEqual(cf_code, 200)
            self.assertTrue(cf["shredded"])
            self.assertFalse(csv_file.exists())

            # Documents CSV can be previewed, but shred_source is restricted to Downloads/Desktop
            doc_csv = docs_dir / "keep_me.csv"
            doc_csv.write_text("name,url,username,password\nKeepSite,https://keep.example,u,KeepPw!9\n", encoding="utf-8")
            pd_code, pd = self._req("POST", "/passwords/import/preview", {"path": str(doc_csv)})
            self.assertEqual(pd_code, 200)
            shred_refused_code, _ = self._req(
                "POST",
                "/passwords/import/commit",
                {"preview_id": pd["preview_id"], "conflict_policy": "skip", "shred_source": True},
            )
            self.assertEqual(shred_refused_code, 400)
            self.assertTrue(doc_csv.exists())

            # Disallowed file extensions and paths outside allowed folders are refused
            non_csv = dl_dir / "secret.sqlite"
            non_csv.write_text("name,url,username,password\nX,https://x.example,u,p\n", encoding="utf-8")
            bad_ext_code, _ = self._req("POST", "/passwords/import/preview", {"path": str(non_csv)})
            self.assertEqual(bad_ext_code, 400)
            outside_path = self.tmp / "outside_secret.csv"
            outside_path.write_text("name,url,username,password\nX,https://x.example,u,p\n", encoding="utf-8")
            bad_dir_code, _ = self._req("POST", "/passwords/import/preview", {"path": str(outside_path)})
            self.assertEqual(bad_dir_code, 400)

        # 4. Staged preview cleared on lock
        p_lock_code, p_lock = self._req("POST", "/passwords/import/preview", {"csv_text": chrome_csv})
        self.assertEqual(p_lock_code, 200)
        self.rt.passwords.lock_profile()
        self.rt.passwords.unlock_profile(csv_pid, "223344")
        c_exp_code, _ = self._req(
            "POST",
            "/passwords/import/commit",
            {"preview_id": p_lock["preview_id"], "conflict_policy": "skip"},
        )
        self.assertEqual(c_exp_code, 404)


class TestPasswordVaultM6Tools(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="satz_test_pw_m6_"))
        self.rt = SatzSidecarRuntime(sgs_root=SGS_ROOT, store_path=self.tmp / "planck_store.sqlite")
        self.rt.mail.pipeline.stop_worker()
        self.rt.passwords.create_profile("m6user", "223344")

    def tearDown(self) -> None:
        try:
            self.rt.close()
        except Exception:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_6_password_tools_schema_origin_isolation_cloud_masking_and_gates(self) -> None:
        from satz_tools import REGISTRY as SATZ_TOOL_REGISTRY
        from satz_tools.settings_staging import execute_confirm_gate, stage_settings_file
        from satz_web_harness import WebSearchSessionHarness

        pw_tool_names = [
            "settings_list_logins",
            "settings_open_passwords_lane",
            "settings_prepare_delete_login",
            "settings_prepare_update_login",
            "settings_prepare_never_save",
            "settings_prepare_import_passwords",
        ]
        # 1. All 6 tools registered; zero password/secret/history/pin parameters in any schema
        specs = {s["name"]: s for s in SATZ_TOOL_REGISTRY.active_specs(domains=("settings",))}
        for name in pw_tool_names:
            self.assertIn(name, specs)
            props = set((specs[name].get("parameters") or {}).get("properties") or {})
            self.assertFalse(props & {"password", "secret", "history", "pin", "token", "cookie"}, (name, props))

        created = self.rt.passwords.create_login(
            title="GitHub",
            origins=["https://github.com"],
            username="alice@example.org",
            password="TopSecretM6Password!9",
            notes="personal token reminder",
        )["login"]
        lid = created["id"]

        # 2. Strictly blocked outside conversation_origin='settings'
        for bad_origin in ("chat", "mail", "news", "notes"):
            h_bad = WebSearchSessionHarness(
                self.rt,
                combined_sources=[],
                hydrated_sources=[],
                used_source_ids=[],
                cited_web_sources=[],
                source_stats_list=[],
                conversation_origin=bad_origin,
            )
            exposed = {s["name"] for s in h_bad._active_tools_spec(allow_web_tools=True)}
            for name in pw_tool_names:
                self.assertNotIn(name, exposed)
                blk = h_bad._dispatch_tool_call(name, {"login_id": lid})
                self.assertTrue(blk.get("blocked"), (bad_origin, name, blk))
                self.assertNotIn("TopSecretM6Password!9", json.dumps(blk))

        # 3. settings_list_logins returns metadata without secrets, and masks username on cloud sessions
        h_local = WebSearchSessionHarness(
            self.rt,
            combined_sources=[],
            hydrated_sources=[],
            used_source_ids=[],
            cited_web_sources=[],
            source_stats_list=[],
            conversation_origin="settings",
        )
        local_res = h_local._dispatch_tool_call("settings_list_logins", {"query": "github"})
        self.assertTrue(local_res["ok"])
        self.assertFalse(local_res["cloud_masked"])
        self.assertEqual(local_res["logins"][0]["username"], "alice@example.org")
        self.assertNotIn("TopSecretM6Password!9", json.dumps(local_res))
        self.assertNotIn("password", local_res["logins"][0])

        h_cloud = WebSearchSessionHarness(
            self.rt,
            combined_sources=[],
            hydrated_sources=[],
            used_source_ids=[],
            cited_web_sources=[],
            source_stats_list=[],
            conversation_origin="settings",
        )
        h_cloud.is_cloud_session = True
        h_cloud.active_model_id = "gemini:gemini-2.5-flash (cloud)"
        cloud_res = h_cloud._dispatch_tool_call("settings_list_logins", {})
        self.assertTrue(cloud_res["ok"])
        self.assertTrue(cloud_res["cloud_masked"])
        self.assertEqual(cloud_res["logins"][0]["username"], "a***@example.org")
        self.assertNotIn("personal token reminder", json.dumps(cloud_res))
        self.assertNotIn("TopSecretM6Password!9", json.dumps(cloud_res))

        # 4. settings_open_passwords_lane emits navigation card without touching vault
        open_res = h_local._dispatch_tool_call("settings_open_passwords_lane", {"mode": "add", "query": "git"})
        self.assertTrue(open_res["ok"])
        self.assertTrue(h_local.ui_cards[-1]["data"]["open_passwords_lane"])

        # 5. Update metadata / never_save / delete / staged CSV import ALL require confirm_gate execution
        upd_res = h_local._dispatch_tool_call(
            "settings_prepare_update_login",
            {"login_id": lid, "title": "GitHub Work", "username": "work@example.org"},
        )
        self.assertTrue(upd_res["ok"], upd_res)
        self.assertEqual(self.rt.passwords.get_login_metadata(lid)["title"], "GitHub")
        tok_upd = h_local.ui_cards[-1]["confirm_token"]
        self.assertTrue(execute_confirm_gate(self.rt, confirm_token=tok_upd)["ok"])
        self.assertEqual(self.rt.passwords.get_login_metadata(lid)["title"], "GitHub Work")
        # Single-use replay rejected
        self.assertFalse(execute_confirm_gate(self.rt, confirm_token=tok_upd)["ok"])

        # Updating login origins shows old + new origins, sets danger=True + requires_pin=True, and enforces PIN
        upd_orig_res = h_local._dispatch_tool_call(
            "settings_prepare_update_login",
            {"login_id": lid, "origins": ["https://github.com", "https://alt.github.example"]},
        )
        self.assertTrue(upd_orig_res["ok"])
        orig_card = h_local.ui_cards[-1]
        self.assertEqual(orig_card["kind"], "confirm_gate_card")
        self.assertTrue(orig_card["data"].get("danger"))
        self.assertTrue(orig_card["data"].get("requires_pin"))
        mp_previews = orig_card["data"].get("masked_previews") or {}
        self.assertIn("github.com", mp_previews.get("Old origins", ""))
        self.assertIn("alt.github.example", mp_previews.get("New origins", ""))
        tok_orig = orig_card["confirm_token"]
        # Missing or wrong PIN rejected without consuming origin update
        no_pin_res = execute_confirm_gate(self.rt, confirm_token=tok_orig)
        self.assertFalse(no_pin_res["ok"])
        # Re-prepare and confirm with valid PIN succeeds
        upd_orig_res2 = h_local._dispatch_tool_call(
            "settings_prepare_update_login",
            {"login_id": lid, "origins": ["https://github.com", "https://alt.github.example"]},
        )
        tok_orig2 = h_local.ui_cards[-1]["confirm_token"]
        self.assertTrue(execute_confirm_gate(self.rt, confirm_token=tok_orig2, action_payload={"pin": "223344"})["ok"])
        self.assertIn("https://alt.github.example", self.rt.passwords.get_login_metadata(lid)["origins"])
        # Stored password untouched
        rev = self.rt.passwords.reveal_login_secret(lid, pin="223344")
        self.assertEqual(rev["password"], "TopSecretM6Password!9")

        nev_res = h_local._dispatch_tool_call(
            "settings_prepare_never_save",
            {"action": "add", "origin": "https://bank.example"},
        )
        self.assertTrue(nev_res["ok"])
        self.assertFalse(self.rt.passwords.is_never_saved("https://bank.example"))
        self.assertTrue(execute_confirm_gate(self.rt, confirm_token=h_local.ui_cards[-1]["confirm_token"])["ok"])
        self.assertTrue(self.rt.passwords.is_never_saved("https://bank.example"))

        csv_txt = "name,url,username,password\nGitLab,https://gitlab.com,bob,GitLabSecret!8\n"
        stg = stage_settings_file(self.rt, filename="chrome_passwords.csv", mime="text/csv", content_text=csv_txt)
        self.assertTrue(stg["ok"])
        self.assertEqual(stg["staged"]["detected_kind"], "password_csv")
        self.assertNotIn("GitLabSecret!8", json.dumps(stg))
        imp_res = h_local._dispatch_tool_call(
            "settings_prepare_import_passwords",
            {"staging_id": stg["staged"]["staging_id"], "conflict_policy": "skip"},
        )
        self.assertTrue(imp_res["ok"])
        self.assertNotIn("GitLabSecret!8", json.dumps(imp_res))
        self.assertTrue(execute_confirm_gate(self.rt, confirm_token=h_local.ui_cards[-1]["confirm_token"])["ok"])
        self.assertEqual(len(self.rt.passwords.list_logins()["logins"]), 2)

        del_res = h_local._dispatch_tool_call("settings_prepare_delete_login", {"login_id": lid})
        self.assertTrue(del_res["ok"])
        self.assertEqual(self.rt.passwords.get_login_metadata(lid)["id"], lid)
        self.assertTrue(execute_confirm_gate(self.rt, confirm_token=h_local.ui_cards[-1]["confirm_token"])["ok"])
        self.assertRaises(KeyError, self.rt.passwords.get_login_metadata, lid)

    def test_security_audit_flags_v2_plaintext_vault_and_v1_backup_name(self) -> None:
        scripts_dir = str(SIDECAR_DIR.parent / "scripts")
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        import security_audit

        self.assertIn("vault.v1.bak.enc", security_audit.BLOCKED_FILENAMES)
        sample_v2_dump = json.dumps(
            {
                "format": "satz-vault/2",
                "logins": [{"id": "l1", "username": "u", "password": "ExposedLeakPassword!1"}],
                "secrets": {},
            }
        )
        findings = security_audit.scan_text_content("leaked/dump.json", sample_v2_dump)
        self.assertTrue(any(f["category"] == "vault_v2_plaintext" for f in findings), findings)


class TestLockedStateM5(unittest.TestCase):
    def setUp(self) -> None:
        self._old_kr_env = os.environ.get("SATZ_MEMORY_KEYRING")
        os.environ["SATZ_MEMORY_KEYRING"] = "1"
        self.tmp = Path(tempfile.mkdtemp(prefix="satz_test_m5_lock_"))
        self.store_path = self.tmp / "planck_store.sqlite"
        self.rt = _make_runtime(self.tmp)
        self.token = "ui-tok-m5"
        self.native_token = "nat-tok-m5"
        self.server = make_sidecar_server(
            self.rt,
            host="127.0.0.1",
            port=0,
            auth_token=self.token,
            native_token=self.native_token,
        )
        self.port = self.server.server_address[1]
        import threading

        self.srv_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.srv_thread.start()

    def tearDown(self) -> None:
        try:
            self.server.shutdown()
            self.server.server_close()
        except Exception:
            pass
        try:
            self.rt.close()
        except Exception:
            pass
        if self._old_kr_env is None:
            os.environ.pop("SATZ_MEMORY_KEYRING", None)
        else:
            os.environ["SATZ_MEMORY_KEYRING"] = self._old_kr_env

    def _req(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        *,
        headers: dict[str, str] | None = None,
        use_token: bool = True,
    ) -> tuple[int, dict]:
        import http.client

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            hdrs = {"Content-Type": "application/json"}
            if use_token:
                hdrs["X-Satz-Token"] = self.token
            if headers:
                hdrs.update(headers)
            raw = json.dumps(body).encode("utf-8") if body is not None else (b"{}" if method == "POST" else None)
            conn.request(method, path, body=raw, headers=hdrs)
            resp = conn.getresponse()
            data = json.loads(resp.read().decode("utf-8") or "{}")
            return resp.status, data
        finally:
            conn.close()

    def test_autolock_persistence_backstop_and_native_activity(self) -> None:
        # 1. Default global settings
        st, cfg = self._req("GET", "/profile/autolock")
        self.assertEqual(st, 200)
        self.assertEqual(cfg["autolock_minutes"], 30)
        self.assertEqual(cfg["backstop_minutes"], 35)
        self.assertTrue(cfg["lock_on_sleep"])
        self.assertTrue(cfg["keep_unlocked_media"])

        # Reject invalid values
        bad_st, _ = self._req("POST", "/profile/autolock", {"autolock_minutes": 7})
        self.assertEqual(bad_st, 400)
        bad_bool_st, _ = self._req("POST", "/profile/autolock", {"autolock_minutes": True})
        self.assertEqual(bad_bool_st, 400)

        # Persist 5 min setting -> backstop = 10 min; survives runtime restart
        ok_st, upd = self._req(
            "POST",
            "/profile/autolock",
            {"autolock_minutes": 5, "lock_on_sleep": False, "keep_unlocked_media": False},
        )
        self.assertEqual(ok_st, 200)
        self.assertEqual(upd["autolock_minutes"], 5)
        self.assertEqual(upd["backstop_minutes"], 10)
        self.assertFalse(upd["lock_on_sleep"])
        self.assertFalse(upd["keep_unlocked_media"])

        rt_restarted = satz_passwords.ProfilePasswordManager(self.tmp)
        reloaded = rt_restarted.get_autolock_settings()
        self.assertEqual(reloaded["autolock_minutes"], 5)
        self.assertEqual(reloaded["backstop_minutes"], 10)
        self.assertFalse(reloaded["lock_on_sleep"])

        # 2. Backstop locks at timeout + 5 min (10 min), NOT at 6 min
        pm = self.rt.passwords
        pm.create_profile("BackstopUser", "123456")
        pm._last_activity_ts = time.time() - (6 * 60)
        pm._check_autolock()
        self.assertTrue(pm.unlocked)

        pm._last_activity_ts = time.time() - (10 * 60 + 5)
        pm._check_autolock()
        self.assertFalse(pm.unlocked)
        self.assertEqual(pm.lock_reason, "backstop")
        self.assertIsNotNone(pm.locked_at)

        st_status, prof_status = self._req("GET", "/profile/status")
        self.assertEqual(st_status, 200)
        self.assertEqual(prof_status["lock_reason"], "backstop")
        self.assertIsNotNone(prof_status["locked_at"])
        st_health, health_data = self._req("GET", "/health")
        self.assertEqual(st_health, 200)
        self.assertEqual(health_data["profile"]["lock_reason"], "backstop")
        self.assertIsNotNone(health_data["profile"]["locked_at"])

        # 3. 0 ("Never") disables backstop even after hours
        self._req("POST", "/profile/autolock", {"autolock_minutes": 0})
        pid = prof_status["profiles"][0]["id"]
        st_ul, ul_data = self._req("POST", "/profile/unlock", {"profile_id": pid, "pin": "123456"})
        self.assertEqual(st_ul, 200)
        self.assertGreaterEqual(float(ul_data.get("unlock_to_ready_ms") or 0), 0.0)
        self.assertLess(float(ul_data.get("unlock_to_ready_ms") or 99999), 2000.0)

        pm._last_activity_ts = time.time() - 36000.0
        pm._check_autolock()
        self.assertTrue(pm.unlocked)

        # 4. /profile/activity requires native token & no Origin
        st_no_nat, _ = self._req("POST", "/profile/activity", {})
        self.assertEqual(st_no_nat, 401)
        st_origin, _ = self._req(
            "POST",
            "/profile/activity",
            {},
            headers={"X-Satz-Native-Token": self.native_token, "Origin": "https://evil.example"},
            use_token=False,
        )
        self.assertEqual(st_origin, 403)
        old_ts = time.time() - 1000.0
        pm._last_activity_ts = old_ts
        st_nat, nat_data = self._req(
            "POST",
            "/profile/activity",
            {},
            headers={"X-Satz-Native-Token": self.native_token},
            use_token=False,
        )
        self.assertEqual(st_nat, 200)
        self.assertTrue(nat_data["ok"])
        self.assertGreater(pm._last_activity_ts, old_ts + 500.0)

    def test_read_poll_endpoints_do_not_touch_activity_and_fast_reunlock_keeps_caches(self) -> None:
        pm = self.rt.passwords
        pm.create_profile("ReadAudit", "123456")
        pid = pm.active_profile_id
        assert pid

        # Seed sentinel timestamp far earlier than now
        stale_ts = time.time() - 500.0
        pm._last_activity_ts = stale_ts

        for get_route in (
            "/health",
            "/knowledge",
            "/profile/status",
            "/passwords",
            "/passwords/logins",
            "/passwords/pending",
            "/notes/v2/list",
            "/notes/v2/search?q=test",
            "/mail/accounts",
            "/mail/lane?name=inbox",
        ):
            st_code, _ = self._req("GET", get_route)
            self.assertEqual(st_code, 200, get_route)
            self.assertAlmostEqual(
                pm._last_activity_ts,
                stale_ts,
                places=3,
                msg=f"GET {get_route} unexpectedly refreshed _last_activity_ts!",
            )

        for post_route, post_body in (
            ("/passwords/match", {"url": "https://example.com"}),
            ("/drives/list", {"folder_key": ""}),
        ):
            st_dl, _ = self._req("POST", post_route, post_body)
            self.assertEqual(st_dl, 200, post_route)
            self.assertAlmostEqual(
                pm._last_activity_ts,
                stale_ts,
                places=3,
                msg=f"POST {post_route} unexpectedly refreshed _last_activity_ts!",
            )

        # Calling get_unlocked_credentials_map (used by background sync/health) must not touch activity
        _ = pm.get_unlocked_credentials_map()
        self.assertAlmostEqual(pm._last_activity_ts, stale_ts, places=3)

        # Reauth DOES refresh activity
        pm.verify_reauth("123456")
        self.assertGreater(pm._last_activity_ts, stale_ts + 100.0)

        # Profile-agnostic caches survive lock + unlock, and lock reason records cleanly
        web_before = self.rt.web
        local_before = self.rt.local_models
        i18n_before = self.rt.i18n
        self._req("POST", "/profile/lock", {"reason": "sleep"})
        self.assertEqual(pm.lock_reason, "sleep")

        st_re, re_data = self._req("POST", "/profile/unlock", {"profile_id": pid, "pin": "123456"})
        self.assertEqual(st_re, 200)
        self.assertIs(self.rt.web, web_before)
        self.assertIs(self.rt.local_models, local_before)
        self.assertIs(self.rt.i18n, i18n_before)
        self.assertIsNone(pm.lock_reason)
        self.assertLess(float(re_data["unlock_to_ready_ms"]), 2000.0)


if __name__ == "__main__":
    unittest.main()
