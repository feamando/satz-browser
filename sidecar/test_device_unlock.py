#!/usr/bin/env python3
"""v0.23 Device unlock: the sidecar must hold no secret that opens a profile without the PIN."""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

SIDECAR_DIR = Path(__file__).resolve().parent
SGS_ROOT = SIDECAR_DIR.parent.parent / "sgs"
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))
if str(SGS_ROOT) not in sys.path:
    sys.path.insert(0, str(SGS_ROOT))

os.environ.setdefault("SATZ_MEMORY_KEYRING", "1")

import satz_passwords  # noqa: E402
from satz_passwords import KEYRING_SERVICE, ProfilePasswordManager  # noqa: E402

LEGACY_SUFFIXES = (":touchid_pin", ":vault_key_v1")


class TestDeviceUnlockSidecarHardening(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="satz_test_device_unlock_"))
        self.kr = satz_passwords._active_keyring()
        self.pm = ProfilePasswordManager(self.temp_dir)

    def tearDown(self) -> None:
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _legacy_entries(self, pid: str) -> dict[str, str | None]:
        acct = self.pm._get_device_key_account(pid)
        return {sfx: self.kr.get_password(KEYRING_SERVICE, f"{acct}{sfx}") for sfx in LEGACY_SUFFIXES}

    def test_create_unlock_and_vault_save_never_store_quick_unlock_secrets(self) -> None:
        res = self.pm.create_profile("Alex Mercer", "135790")
        pid = res["active_profile_id"]
        self.assertEqual(self._legacy_entries(pid), {s: None for s in LEGACY_SUFFIXES})
        self.pm.upsert_service_credential("GEMINI", username="u", token="tok-1")  # re-encrypts the vault
        self.pm.lock_profile()
        self.pm.unlock_profile(pid, "135790")
        self.assertEqual(self._legacy_entries(pid), {s: None for s in LEGACY_SUFFIXES})
        # The OS-keychain device key binding is unchanged (still required to decrypt the vault).
        acct = self.pm._get_device_key_account(pid)
        self.assertIsNotNone(self.kr.get_password(KEYRING_SERVICE, acct))

    def test_legacy_secrets_are_purged_on_startup_and_unlock(self) -> None:
        pid = self.pm.create_profile("Legacy User", "246802")["active_profile_id"]
        acct = self.pm._get_device_key_account(pid)
        # Simulate a profile created by <= 0.5.6, which stored the PIN and the vault DEK in the keyring.
        self.kr.set_password(KEYRING_SERVICE, f"{acct}:touchid_pin", "246802")
        self.kr.set_password(KEYRING_SERVICE, f"{acct}:vault_key_v1", json.dumps({"sig": "x", "k": "AAAA"}))
        self.pm.lock_profile()
        # Fresh manager on the same profiles dir (= app restart) purges on startup.
        pm2 = ProfilePasswordManager(self.temp_dir)
        self.assertEqual(
            {sfx: self.kr.get_password(KEYRING_SERVICE, f"{acct}{sfx}") for sfx in LEGACY_SUFFIXES},
            {s: None for s in LEGACY_SUFFIXES},
        )
        # And any copy re-appearing later is purged by the next unlock.
        self.kr.set_password(KEYRING_SERVICE, f"{acct}:touchid_pin", "246802")
        pm2.unlock_profile(pid, "246802")
        self.assertIsNone(self.kr.get_password(KEYRING_SERVICE, f"{acct}:touchid_pin"))

    def test_keychain_unlock_refuses_even_with_legacy_pin_present(self) -> None:
        pid = self.pm.create_profile("Old Build", "112358")["active_profile_id"]
        acct = self.pm._get_device_key_account(pid)
        self.pm.lock_profile()
        self.kr.set_password(KEYRING_SERVICE, f"{acct}:touchid_pin", "112358")
        with self.assertRaises(PermissionError) as ctx:
            self.pm.unlock_with_keychain(pid)
        self.assertIn("Touch ID or Windows Hello", str(ctx.exception))
        self.assertFalse(self.pm.unlocked)
        self.assertIsNone(self.kr.get_password(KEYRING_SERVICE, f"{acct}:touchid_pin"))
        with self.assertRaises(ValueError):
            self.pm.unlock_with_keychain("")

    def test_http_unlock_keychain_endpoint_fails_closed(self) -> None:
        from satz_models import SatzSidecarRuntime, make_sidecar_server
        import threading

        rt = SatzSidecarRuntime(sgs_root=SGS_ROOT, store_path=self.temp_dir / "rt" / "planck_store.sqlite")
        rt.mail.pipeline.stop_worker()
        try:
            pid = rt.passwords.create_profile("Http User", "975310")["active_profile_id"]
            rt.passwords.lock_profile()
            srv = make_sidecar_server(rt, host="127.0.0.1", port=0, auth_token="tok-device")
            port = srv.server_address[1]
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            try:
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/profile/unlock_keychain",
                    data=json.dumps({"profile_id": pid}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Satz-Token": "tok-device", "Host": f"127.0.0.1:{port}"},
                    method="POST",
                )
                try:
                    with urllib.request.urlopen(req, timeout=15) as resp:
                        body = json.loads(resp.read().decode("utf-8") or "{}")
                except urllib.error.HTTPError as he:
                    body = json.loads(he.read().decode("utf-8") or "{}")
                self.assertFalse(body.get("unlocked", False))
                self.assertFalse(rt.passwords.unlocked)
            finally:
                srv.shutdown()
        finally:
            rt.close()


if __name__ == "__main__":
    unittest.main()
