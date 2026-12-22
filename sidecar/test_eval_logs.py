#!/usr/bin/env python3
"""Tests for local model request/response capture and date-bounded plaintext email export (`v.0.30`)."""
from __future__ import annotations

import email
import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("SATZ_MEMORY_KEYRING", "1")
os.environ.setdefault("SATZ_DISABLE_AUTO_NEWS_SYNC", "1")

REPO_ROOT = Path(__file__).resolve().parent.parent
SIDECAR_DIR = REPO_ROOT / "sidecar"
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from satz_eval_store import EvalExchangeStore, local_date_range_to_utc_bounds  # noqa: E402
from satz_models import SatzSidecarRuntime, make_sidecar_server  # noqa: E402


class _FakePasswords:
    def __init__(self, base_dir: Path) -> None:
        self.base_dir = Path(base_dir)
        self.profiles_dir = self.base_dir / "profiles"
        self.profiles_dir.mkdir(parents=True, exist_ok=True)
        self.unlocked = False
        self.active_profile_id = ""
        self.lock = threading.RLock()
        self._unlocked_env_cache: dict[str, str] = {}
        self._unlocked_logins_cache: list[dict[str, Any]] = []

    def _check_autolock(self) -> None:
        return

    def get_profile_dir(self, profile_id: str) -> Path:
        p = self.profiles_dir / profile_id
        p.mkdir(parents=True, exist_ok=True)
        return p


class TestEvalExchangeStore(unittest.TestCase):
    def test_profile_and_preunlock_isolation_and_secret_scrubbing(self) -> None:
        with tempfile.TemporaryDirectory() as tmpd:
            app_dir = Path(tmpd)
            pw = _FakePasswords(app_dir)
            store = EvalExchangeStore(app_dir, passwords=pw)

            # 1. Pre-unlock write goes to dev/evals/preunlock/eval_exchanges.sqlite
            pre_rec = store.record_exchange(
                user_request="Before unlock: what is https://example.com?token=secret999 and sk-testsecret1234567890?",
                model_response="Pre-unlock answer ok",
                model_id="planck3 (web)",
                origin="chat",
            )
            self.assertTrue(pre_rec["ok"])
            self.assertEqual(pre_rec["storage_scope"], "preunlock")
            self.assertTrue(store.preunlock_db_path.is_file())

            # Check DELETE journal mode
            conn = sqlite3.connect(str(store.preunlock_db_path))
            try:
                mode = str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()
                self.assertNotEqual(mode, "wal")
                row = conn.execute("SELECT user_request FROM eval_exchanges").fetchone()
                self.assertIsNotNone(row)
                self.assertNotIn("secret999", row[0])
                self.assertNotIn("sk-testsecret1234567890", row[0])
            finally:
                conn.close()

            # 2. Unlock profile -> writes to profile dir + strips live vault secret and settings PIN
            pw.unlocked = True
            pw.active_profile_id = "prof-alpha"
            pw._unlocked_env_cache = {"GEMINI_API_KEY": "my-super-live-vault-secret"}
            pw._unlocked_logins_cache = [
                {
                    "id": "login-1",
                    "title": "Portal",
                    "password": "CurrentVaultLoginPass!99",
                    "history": [{"password": "PreviousVaultLoginPass!77", "changed_at": 1700000000.0}],
                }
            ]
            prof_rec = store.record_exchange(
                user_request="Set PIN 482910 with key my-super-live-vault-secret and CurrentVaultLoginPass!99",
                model_response="Rotated from PreviousVaultLoginPass!77.",
                model_id="gemini:gemini-2.5-flash",
                origin="settings",
            )
            self.assertEqual(prof_rec["storage_scope"], "profile")
            prof_db = pw.get_profile_dir("prof-alpha") / "eval_exchanges.sqlite"
            self.assertTrue(prof_db.is_file())

            conn_p = sqlite3.connect(str(prof_db))
            try:
                p_row = conn_p.execute("SELECT user_request, model_response FROM eval_exchanges").fetchone()
                self.assertNotIn("482910", p_row[0])
                self.assertNotIn("my-super-live-vault-secret", p_row[0])
                self.assertNotIn("CurrentVaultLoginPass!99", p_row[0])
                self.assertNotIn("PreviousVaultLoginPass!77", p_row[1])
            finally:
                conn_p.close()

            # 3. Export when unlocked defaults to profile only, optional include_preunlock merges both
            exp_prof = store.export_range(include_preunlock=False, scrub_pii=True)
            self.assertEqual(exp_prof["total_count"], 1)
            self.assertEqual(exp_prof["preunlock_count"], 1)

            exp_both = store.export_range(include_preunlock=True, scrub_pii=True)
            self.assertEqual(exp_both["total_count"], 2)

            # 4. When locked, profile logs are inaccessible and clear(scope='profile') is rejected
            pw.unlocked = False
            exp_locked = store.export_range()
            self.assertEqual(exp_locked["total_count"], 1)
            self.assertEqual(json.loads(exp_locked["content"].splitlines()[0])["storage_scope"], "preunlock")
            with self.assertRaises(PermissionError):
                store.clear_logs(scope="profile")

    def test_local_timezone_date_range_filtering_and_default_today(self) -> None:
        with tempfile.TemporaryDirectory() as tmpd:
            app_dir = Path(tmpd)
            pw = _FakePasswords(app_dir)
            pw.unlocked = True
            pw.active_profile_id = "prof-tz"
            store = EvalExchangeStore(app_dir, passwords=pw)

            # User is in UTC+1 (JS getTimezoneOffset = -60)
            # 2026-12-13T23:30:00Z == 2026-12-14 00:30 local (counts as 2026-12-14!)
            # 2026-12-13T22:30:00Z == 2026-12-13 23:30 local (counts as 2026-12-13!)
            ts_dec13_local = datetime(2026, 12, 13, 22, 30, tzinfo=timezone.utc).timestamp()
            ts_dec14_local = datetime(2026, 12, 13, 23, 30, tzinfo=timezone.utc).timestamp()
            store.record_exchange(user_request="Yesterday local prompt", model_response="R1", ts_utc=ts_dec13_local)
            store.record_exchange(user_request="Today local prompt", model_response="R2", ts_utc=ts_dec14_local)

            sum_14 = store.summarize_range(start_date="2026-12-14", end_date="2026-12-14", tz_offset_min=-60)
            self.assertEqual(sum_14["count"], 1)

            exp_14 = store.export_range(start_date="2026-12-14", end_date="2026-12-14", tz_offset_min=-60)
            self.assertEqual(exp_14["included_count"], 1)
            parsed = json.loads(exp_14["content"].strip())
            self.assertEqual(parsed["user_request"], "Today local prompt")

            # Verify default bounds default to 1-day local today
            s_utc, e_utc, s_str, e_str, _ = local_date_range_to_utc_bounds(tz_offset_min=-60)
            self.assertEqual(s_str, e_str)
            self.assertAlmostEqual(e_utc - s_utc, 86400.0, delta=1.0)

    def test_pii_scrub_size_cap_and_retention_pruning(self) -> None:
        with tempfile.TemporaryDirectory() as tmpd:
            app_dir = Path(tmpd)
            store = EvalExchangeStore(app_dir)
            store.set_config(retention_days=7)

            old_ts = (datetime.now(timezone.utc) - timedelta(days=10)).timestamp()
            now_ts = datetime.now(timezone.utc).timestamp()
            store.record_exchange(user_request="Very old prompt", model_response="old", ts_utc=old_ts)
            for i in range(4):
                store.record_exchange(
                    user_request=f"Prompt {i} from alice@gmail.com at /Users/alice/docs IBAN DE89370400440532013000",
                    model_response=("Detailed answer " + ("x" * 4000)),
                    context_snippets=[{"domain": "example.com", "excerpt": "Long page snippet " * 20}],
                    ts_utc=now_ts + i,
                )

            # Force prune by calling _prune_db directly
            conn = store._connect(store.preunlock_db_path)
            try:
                store._prune_db(conn, retention_days=7, max_db_bytes=100_000_000)
                cnt = conn.execute("SELECT COUNT(*) FROM eval_exchanges").fetchone()[0]
                self.assertEqual(cnt, 4)
            finally:
                conn.close()

            # Size-capped plaintext export omits context by default, scrubs PII, and stops cleanly
            exp = store.export_range(scrub_pii=True, include_context=False, max_bytes=10500, fmt="jsonl")
            self.assertTrue(exp["truncated"])
            self.assertGreaterEqual(exp["included_count"], 1)
            self.assertLess(exp["included_count"], 4)
            self.assertLessEqual(exp["size_bytes"], 10500)
            self.assertNotIn("alice@gmail.com", exp["content"])
            self.assertNotIn("/Users/alice", exp["content"])
            self.assertNotIn("DE89370400440532013000", exp["content"])
            self.assertNotIn("Long page snippet", exp["content"])
            for line in exp["content"].splitlines():
                obj = json.loads(line)
                self.assertIn("user_request", obj)
                self.assertNotIn("context_snippets", obj)

    def test_runtime_capture_endpoints_and_mail_send_gate_attachment(self) -> None:
        with tempfile.TemporaryDirectory() as tmpd:
            sgs_root = REPO_ROOT.parent / "sgs"
            rt = SatzSidecarRuntime(sgs_root=sgs_root, store_path=Path(tmpd) / "planck_store.sqlite")
            rt.mail.pipeline.stop_worker()
            server = make_sidecar_server(rt, host="127.0.0.1", port=0, auth_token="eval-tok")
            port = server.server_address[1]
            th = threading.Thread(target=server.serve_forever, daemon=True)
            th.start()

            def _req(path: str, payload: dict | None = None):
                body = json.dumps(payload).encode("utf-8") if payload is not None else None
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}{path}",
                    data=body,
                    method="POST" if body is not None else "GET",
                    headers={
                        "X-Satz-Token": "eval-tok",
                        **({"Content-Type": "application/json"} if body is not None else {}),
                    },
                )
                try:
                    with urllib.request.urlopen(req, timeout=15) as r:
                        return r.status, json.loads(r.read().decode("utf-8"))
                except urllib.error.HTTPError as he:
                    return he.code, json.loads(he.read().decode("utf-8"))

            try:
                # 1. Create & unlock profile so mail + profile eval store are active
                rt.passwords.create_profile("Test User", "123456")

                # 2. Capture summarize_conversation + stream_chat
                s_txt = rt.summarize_conversation(
                    [{"role": "user", "content": "Compare solar tariffs in Germany"}],
                    prev_summary="",
                )
                self.assertTrue(bool(s_txt))

                events = list(
                    rt.stream_chat(
                        messages=[{"role": "user", "content": "What is on this page?"}],
                        sources=[{"id": "s1", "url": "https://example.org", "title": "Ex", "text": "Solar price is 12 cents."}],
                        model_id="planck3 (web)",
                    )
                )
                self.assertTrue(any(e.get("done") for e in events))

                # 3. Query summary & export over HTTP
                st_s, sum_res = _req("/evals/logs/summary?tz_offset_min=0")
                self.assertEqual(st_s, 200)
                self.assertGreaterEqual(sum_res["count"], 2)

                st_e, exp_res = _req(
                    "/evals/logs/export",
                    {"tz_offset_min": 0, "scrub_pii": True, "include_context": False, "format": "jsonl"},
                )
                self.assertEqual(st_e, 200)
                self.assertTrue(exp_res["ok"])
                self.assertGreaterEqual(exp_res["included_count"], 2)
                self.assertTrue(exp_res["filename"].endswith(".jsonl"))

                # 4. Prepare and send via Mail Send Gate with plaintext .jsonl attachment
                sent_messages: list[bytes] = []

                class _FakeSMTP:
                    def __init__(self, host: str, port: int, security: str):
                        pass

                    def login(self, user: str, pwd: str):
                        pass

                    def send_message(self, msg, from_addr=None, to_addrs=None):
                        sent_messages.append(msg.as_bytes())

                    def quit(self):
                        return

                class _FakeIMAP:
                    def __init__(self, host: str, port: int, security: str):
                        pass

                    def login(self, user: str, pwd: str):
                        return ("OK", [b"ok"])

                    def append(self, *args):
                        return ("OK", [b"ok"])

                    def logout(self):
                        return ("BYE", [b""])

                rt.mail.smtp_factory = _FakeSMTP
                rt.mail.imap_factory = _FakeIMAP
                add_res = rt.mail.add_account(
                    {
                        "preset": "gmx",
                        "label": "Test",
                        "email": "tester@example.test",
                        "password": "pw",
                        "vault_prefix": "MAIL_TEST",
                        "start_sync": False,
                    }
                )
                self.assertTrue(add_res["ok"])
                acct_id = add_res["account_id"]

                # Oversized attachment (> 2 MB) is rejected cleanly
                too_big = rt.mail.prepare_send(
                    {
                        "account_id": acct_id,
                        "to": "evals@example.test",
                        "subject": "[Satz Evals] Huge",
                        "body": "Summary",
                        "attachments": [
                            {
                                "filename": "huge.jsonl",
                                "mime_type": "application/x-ndjson",
                                "content": "x" * 2_100_000,
                            }
                        ],
                    }
                )
                self.assertFalse(too_big["ok"])

                prep = rt.mail.prepare_send(
                    {
                        "account_id": acct_id,
                        "to": "evals@example.test",
                        "subject": "[Satz Evals] Today",
                        "body": exp_res["summary_text"],
                        "attachments": [
                            {
                                "filename": exp_res["filename"],
                                "mime_type": exp_res["mime_type"],
                                "content": exp_res["content"],
                            }
                        ],
                    }
                )
                self.assertTrue(prep["ok"])
                self.assertIn(exp_res["filename"], prep["confirm_line"])
                self.assertEqual(len(prep["attachments"]), 1)

                # Invalid token must be rejected
                bad_conf = rt.mail.confirm_and_queue_send(
                    prep["outbox_id"], "ctok-forged", immediate_for_test=True
                )
                self.assertFalse(bad_conf["ok"])

                conf = rt.mail.confirm_and_queue_send(
                    prep["outbox_id"], prep["confirm_token"], immediate_for_test=True
                )
                self.assertTrue(conf["ok"])
                self.assertEqual(len(sent_messages), 1)

                # Single-use confirm_token cannot be replayed
                replay = rt.mail.confirm_and_queue_send(
                    prep["outbox_id"], prep["confirm_token"], immediate_for_test=True
                )
                self.assertFalse(replay["ok"])

                parsed_mime = email.message_from_bytes(sent_messages[0])
                att_names = [
                    part.get_filename()
                    for part in parsed_mime.walk()
                    if part.get_content_disposition() == "attachment"
                ]
                self.assertEqual(att_names, [exp_res["filename"]])

                # 5. Clear logs endpoint
                st_c, clr_res = _req("/evals/logs/clear", {"scope": "both"})
                self.assertEqual(st_c, 200)
                self.assertGreaterEqual(clr_res["deleted"], 2)
            finally:
                server.shutdown()
                rt.close()


if __name__ == "__main__":
    unittest.main()
