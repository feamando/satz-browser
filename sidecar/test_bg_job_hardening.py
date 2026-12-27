#!/usr/bin/env python3
"""
v0.46 E6 to E10: background-job hardening (synthetic data only, no network, no real app data).

- E6 drives core index: permanent HTTP errors (401/403/404/410) back off per item, persisted.
- E7 bookmark indexer: per-host backoff after repeated failures, login-only hosts skipped.
- E8 translation batches: retry on timeout/disconnect, split once, keep partial results.
- E9 mail sync: never reuse a timed-out IMAP object; vanished parent account stops the sync.
- E10 mail pipeline: heavy-step text cap, optional steps skipped over budget, slowest step named.
"""

from __future__ import annotations

import imaplib
import io
import shutil
import smtplib
import sqlite3
import sys
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from typing import Any
from unittest import mock

SIDECAR_DIR = Path(__file__).resolve().parent
SGS_ROOT = SIDECAR_DIR.parent.parent / "sgs"
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))
if str(SGS_ROOT) not in sys.path:
    sys.path.insert(0, str(SGS_ROOT))

import satz_drives
from satz_bookmark_hosts import bookmark_host_backoff_secs, needs_login_host
from satz_drives import SatzDrivesManager, drive_http_status_of, drive_unavailable_recheck_delay
from satz_mail import MailAccountGoneError, is_mail_transport_error
from satz_models import SatzSidecarRuntime
from satz_translate import SatzContentTranslator, is_transient_translation_error


class _FakeTelemetry:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def record(self, subsystem: str, event_name: str, **kw: Any) -> dict[str, Any]:
        ev = {"subsystem": subsystem, "event_name": event_name, **kw}
        self.events.append(ev)
        return ev


# ── E6 ──────────────────────────────────────────────────────────────────


class _FakePasswords:
    def __init__(self, db_path: Path) -> None:
        self.unlocked = True
        self.active_profile_id = "p-test"
        self._db_path = db_path

    def get_profile_drives_db_path(self, pid: str | None = None) -> Path:
        return self._db_path


class _FakeDriveRuntime:
    def __init__(self, db_path: Path) -> None:
        self.passwords = _FakePasswords(db_path)
        self.pause_learning = False
        self.brain = type("B", (), {"locked": False})()
        self.telemetry = _FakeTelemetry()
        self.errors: list[tuple[str, str]] = []

    def record_error(self, scope: str, err: Any) -> dict[str, Any]:
        self.errors.append((scope, str(err)))
        return {}


def _http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://drive.invalid/x", code, f"HTTP {code}", {}, io.BytesIO(b""))  # type: ignore[arg-type]


class TestE6DrivePermanentErrors(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="satz_test_e6_"))
        self.db_path = self.tmp / "drives.sqlite"
        self.rt = _FakeDriveRuntime(self.db_path)
        self.mgr = self._new_manager()
        now = time.time()
        with self.mgr._db_lock:
            conn = self.mgr._get_conn()
            for key, name in (("gdrive:gone", "Gone.docx"), ("gdrive:denied", "Denied.docx"), ("gdrive:flaky", "Flaky.docx")):
                conn.execute(
                    """
                    INSERT INTO drive_items (item_key, provider, remote_id, name, mime_type, file_category,
                                             modified_at, size_bytes, revision_id)
                    VALUES (?, 'gdrive', ?, ?, ?, 'doc', ?, 1000, 'r1')
                    """,
                    (key, key.split(":")[1], name, satz_drives.DOCX_MIME, now - 3600),
                )
            conn.commit()

    def tearDown(self) -> None:
        self.mgr.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _new_manager(self) -> SatzDrivesManager:
        mgr = SatzDrivesManager(self.rt)
        self.fetch_calls: list[str] = []
        self.behaviour: dict[str, Any] = {
            "gdrive:gone": _http_error(404),
            "gdrive:denied": RuntimeError("Drive API HTTP 403: forbidden"),
            "gdrive:flaky": TimeoutError("The read operation timed out"),
        }

        def fake_fetch(row: dict[str, Any]) -> str:
            self.fetch_calls.append(str(row["item_key"]))
            b = self.behaviour[str(row["item_key"])]
            if isinstance(b, BaseException):
                raise b
            return str(b)

        def fake_store(row: dict[str, Any], raw_text: str) -> None:
            mgr._mark_item_indexed(str(row["item_key"]), revision_id=str(row["revision_id"]), core_summary="s", brain_slug="")

        mgr._fetch_and_extract_item_in_memory = fake_fetch  # type: ignore[method-assign]
        mgr._store_extracted_doc_in_brain = fake_store  # type: ignore[method-assign]
        return mgr

    def _row(self, key: str) -> sqlite3.Row:
        with self.mgr._db_lock:
            return self.mgr._get_conn().execute("SELECT * FROM drive_items WHERE item_key = ?", (key,)).fetchone()

    def test_status_parsing_and_schedule(self) -> None:
        self.assertEqual(drive_http_status_of(_http_error(410)), 410)
        self.assertEqual(drive_http_status_of(RuntimeError("Drive API HTTP 401: x")), 401)
        self.assertEqual(drive_http_status_of(TimeoutError("timed out")), 0)
        wrapped = RuntimeError("outer")
        wrapped.__cause__ = _http_error(404)
        self.assertEqual(drive_http_status_of(wrapped), 404)
        self.assertEqual(
            [drive_unavailable_recheck_delay(n) for n in (1, 2, 3, 4, 9)],
            [3600.0, 21600.0, 86400.0, 604800.0, 604800.0],
        )

    def test_permanent_errors_back_off_persist_and_recover(self) -> None:
        t0 = time.time()
        self.mgr.run_core_content_index_pass()
        self.assertEqual(sorted(self.fetch_calls), ["gdrive:denied", "gdrive:flaky", "gdrive:gone"])
        gone = self._row("gdrive:gone")
        self.assertEqual((gone["unavailable_code"], gone["unavailable_strikes"]), (404, 1))
        self.assertAlmostEqual(gone["recheck_after"], t0 + 3600, delta=30)
        self.assertEqual(self._row("gdrive:denied")["unavailable_code"], 403)
        # Transient error keeps the old per-pass retry and the old error record; permanent ones do not.
        self.assertEqual([s for s, _ in self.rt.errors], ["drives_core_index"])
        self.assertIn("Flaky", self.rt.errors[0][1])
        unavailable_events = [e for e in self.rt.telemetry.events if e["event_name"] == "core_index_item_unavailable"]
        self.assertEqual(sorted(e["error_code"] for e in unavailable_events), ["http_403", "http_404"])
        for ev in unavailable_events:  # counts and codes only, no item names
            self.assertNotIn("Gone", str(ev))
            self.assertNotIn("Denied", str(ev))

        # Next passes inside the window: only the transient item is retried.
        self.fetch_calls.clear()
        self.mgr.run_core_content_index_pass()
        self.mgr.run_core_content_index_pass()
        self.assertEqual(self.fetch_calls, ["gdrive:flaky", "gdrive:flaky"])

        # Restart: backoff state survives in drives.sqlite.
        self.mgr.close()
        self.mgr = self._new_manager()
        self.mgr.run_core_content_index_pass()
        self.assertEqual(self.fetch_calls, ["gdrive:flaky"])

        # After 1 h: re-check fails again -> 6 h, no second telemetry event for the same state.
        with mock.patch.object(satz_drives.time, "time", return_value=t0 + 3700):
            self.fetch_calls.clear()
            self.mgr.run_core_content_index_pass()
        self.assertIn("gdrive:gone", self.fetch_calls)
        gone = self._row("gdrive:gone")
        self.assertEqual(gone["unavailable_strikes"], 2)
        self.assertAlmostEqual(gone["recheck_after"], t0 + 3700 + 21600, delta=5)
        self.assertEqual(
            len([e for e in self.rt.telemetry.events if e["event_name"] == "core_index_item_unavailable"]), 2
        )

        # Access restored: one "available" event, backoff columns reset, item indexed.
        self.behaviour["gdrive:gone"] = "Restored synthetic document text."
        with mock.patch.object(satz_drives.time, "time", return_value=t0 + 3700 + 21700):
            self.mgr.run_core_content_index_pass()
        gone = self._row("gdrive:gone")
        self.assertEqual((gone["unavailable_code"], gone["unavailable_strikes"], gone["recheck_after"]), (0, 0, 0.0))
        self.assertGreater(gone["indexed_at"], 0)
        self.assertEqual(
            len([e for e in self.rt.telemetry.events if e["event_name"] == "core_index_item_available"]), 1
        )


# ── E7 ──────────────────────────────────────────────────────────────────


class TestE7BookmarkHostBackoff(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="satz_test_e7_"))
        self.rt = SatzSidecarRuntime(
            sgs_root=SGS_ROOT, store_path=self.tmp / "planck_store.sqlite", start_background_workers=False
        )
        self.tel = _FakeTelemetry()
        self.rt.telemetry = self.tel

    def tearDown(self) -> None:
        try:
            self.rt.close()
        except Exception:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_policy_helpers(self) -> None:
        self.assertTrue(needs_login_host("https://calendar.google.com/calendar/u/0/r"))
        self.assertTrue(needs_login_host("https://outlook.office.com/mail/"))
        self.assertFalse(needs_login_host("https://www.example.org/news"))
        self.assertFalse(needs_login_host("not a url"))
        self.assertEqual(
            [bookmark_host_backoff_secs(n) for n in (1, 2, 3, 4, 5, 12)],
            [60.0, 120.0, 21600.0, 43200.0, 86400.0, 604800.0],
        )

    def test_failing_host_backs_off_and_login_host_is_never_fetched(self) -> None:
        self.rt.sync_bookmarks(
            [
                {"id": "bm-slow", "title": "Slow Shop", "url": "https://slow.example.org/deals"},
                {"id": "bm-cal", "title": "Calendar", "url": "https://calendar.google.com/calendar/r"},
            ],
            wake=False,
        )
        fetched: list[str] = []

        def fake_fetch(url: str, etag: str | None = None, last_modified: str | None = None) -> dict[str, Any]:
            fetched.append(url)
            raise TimeoutError("The read operation timed out")

        self.rt._fetch_bookmark_url = fake_fetch  # type: ignore[method-assign]
        self.rt.clear_errors()
        t = 1_760_000_000.0
        fail_times: list[float] = []
        host_key = ""
        for _ in range(3):  # 3 failures, each after the previous backoff ran out
            self.rt.run_bookmark_index_pass(now=t)
            fail_times.append(t)
            host_key = next(k for k in self.rt.domain_backoff if "example.org" in k)
            t = self.rt.domain_backoff[host_key]["backoff_until"] + 1.0
        self.assertEqual(fetched, ["https://slow.example.org/deals"] * 3)
        st = self.rt.domain_backoff[host_key]
        self.assertEqual(st["errors"], 3.0)
        last_fail_at = fail_times[-1]
        self.assertEqual(st["backoff_until"], last_fail_at + 21600.0)  # 3rd failure -> 6 h

        # Inside the 6 h window the host is skipped.
        self.rt.run_bookmark_index_pass(now=last_fail_at + 3600.0)
        self.assertEqual(len(fetched), 3)

        # Error + telemetry once per host state change, not per attempt.
        bm_errors = [e for e in self.rt.get_errors() if e["scope"] == "bookmark_indexer"]
        self.assertEqual(len(bm_errors), 1)
        self.assertNotIn("/deals", bm_errors[0]["message"])
        backoff_events = [e for e in self.tel.events if e.get("event_name") == "indexer_host_backoff"]
        self.assertEqual(len(backoff_events), 1)
        self.assertEqual(backoff_events[0]["metrics"]["host"], host_key)

        # Login-only calendar host: never fetched session-less, marked login_required.
        self.assertNotIn("https://calendar.google.com/calendar/r", fetched)
        with self.rt.store_lock:
            row = self.rt.store.db.execute(
                "SELECT status FROM satz_bookmarks WHERE bookmark_id = 'bm-cal'"
            ).fetchone()
        self.assertEqual(row["status"], "login_required")
        self.assertGreaterEqual(self.rt.bookmark_stats.get("skipped_login", 0), 1)

        # Host recovers after the window: one "recovered" event.
        def ok_fetch(url: str, etag: str | None = None, last_modified: str | None = None) -> dict[str, Any]:
            return {"status": 304, "not_modified": True, "etag": etag, "last_modified": last_modified, "html": ""}

        self.rt._fetch_bookmark_url = ok_fetch  # type: ignore[method-assign]
        self.rt.run_bookmark_index_pass(now=last_fail_at + 21601.0)
        self.assertEqual(
            len([e for e in self.tel.events if e.get("event_name") == "indexer_host_recovered"]), 1
        )
        self.assertEqual(self.rt.domain_backoff[host_key]["errors"], 0.0)


# ── E8 ──────────────────────────────────────────────────────────────────


class _FakeTranslateRuntime:
    def __init__(self) -> None:
        self.telemetry = _FakeTelemetry()
        self.errors: list[tuple[str, str]] = []

    def record_error(self, scope: str, err: Any) -> dict[str, Any]:
        self.errors.append((scope, str(err)))
        return {}


class TestE8TranslationRetrySplit(unittest.TestCase):
    def _translator(self, behaviour) -> tuple[SatzContentTranslator, list[dict[str, str]], _FakeTranslateRuntime]:
        rt = _FakeTranslateRuntime()
        tr = SatzContentTranslator(rt)
        tr.retry_backoff_secs = 0.0
        calls: list[dict[str, str]] = []

        def fake_single(batch_items: dict[str, str], **kw: Any) -> dict[str, str]:
            calls.append(dict(batch_items))
            return behaviour(len(calls), batch_items)

        tr._translate_single_batch = fake_single  # type: ignore[method-assign]
        tr.get_preferences = lambda: {"primary_language": "en", "model_preference": "auto_cheapest"}  # type: ignore[method-assign]
        tr.resolve_translation_model = lambda pref: {"model_id": "fake-cloud-mini", "is_cloud": True, "provider": "fake"}  # type: ignore[method-assign]
        return tr, calls, rt

    @staticmethod
    def _upper(items: dict[str, str]) -> dict[str, str]:
        return {k: v.upper() for k, v in items.items()}

    def test_error_classification(self) -> None:
        self.assertTrue(is_transient_translation_error(TimeoutError("The read operation timed out")))
        self.assertTrue(is_transient_translation_error(RuntimeError("Server disconnected without sending a response.")))
        self.assertFalse(is_transient_translation_error(RuntimeError("HTTP 429 Too Many Requests")))
        self.assertFalse(is_transient_translation_error(ValueError("bad json")))

    def test_timeout_retried_then_ok(self) -> None:
        def behaviour(n: int, items: dict[str, str]) -> dict[str, str]:
            if n == 1:
                raise TimeoutError("The read operation timed out")
            return self._upper(items)

        tr, calls, rt = self._translator(behaviour)
        res = tr.translate_segments({"a": "hallo", "b": "welt"}, target_lang="en", use_cache=False)
        self.assertEqual(res["translations"], {"a": "HALLO", "b": "WELT"})
        self.assertEqual(len(calls), 2)
        self.assertEqual(rt.errors, [])
        ev = [e for e in rt.telemetry.events if e["event_name"] == "batch_outcomes"][0]
        self.assertEqual(ev["metrics"]["retried_ok"], 1)
        self.assertTrue(ev["ok"])

    def test_split_keeps_partial_result_and_does_not_resend_failed_half(self) -> None:
        segs = {f"k{i}": f"wort {i}" for i in range(6)}

        def behaviour(n: int, items: dict[str, str]) -> dict[str, str]:
            if len(items) == 6:
                raise RuntimeError("Server disconnected without sending a response.")
            if "wort 0" in items.values():
                return self._upper(items)  # first half succeeds
            raise TimeoutError("The read operation timed out")  # second half fails

        tr, calls, rt = self._translator(behaviour)
        res = tr.translate_segments(segs, target_lang="en", use_cache=False)
        self.assertEqual(sorted(res["translations"]), ["k0", "k1", "k2"])
        # 2 full-batch attempts + 2 halves; the failed half is not re-sent by the dropped-key retry.
        self.assertEqual([len(c) for c in calls], [6, 6, 3, 3])
        ev = [e for e in rt.telemetry.events if e["event_name"] == "batch_outcomes"][0]
        self.assertEqual(ev["metrics"]["partial"], 1)
        self.assertEqual(ev["metrics"]["transient_errors"], 2)
        self.assertFalse(ev["ok"])

    def test_rate_limit_is_not_retried(self) -> None:
        def behaviour(n: int, items: dict[str, str]) -> dict[str, str]:
            raise RuntimeError("HTTP 429 Too Many Requests")

        tr, calls, rt = self._translator(behaviour)
        res = tr.translate_segments({"a": "hallo"}, target_lang="en", use_cache=False)
        self.assertEqual(res["translations"], {})
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(rt.errors), 1)


# ── E9 / E10 (shared runtime with an isolated temp profile) ───────────


class _MailRuntimeCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="satz_test_e9_"))
        self.rt = SatzSidecarRuntime(
            sgs_root=SGS_ROOT, store_path=self.tmp / "planck_store.sqlite", start_background_workers=False
        )
        self.rt.mail.pipeline.stop_worker()
        self.rt.passwords.create_profile("Background Tester", "135790")
        self.rt._refresh_active_profile_brain()
        self.rt.mail.rebind_profile()
        with self.rt.mail.db_lock:
            conn = self.rt.mail._ensure_connection()
            conn.execute(
                """
                INSERT INTO accounts (
                    id, email, label, protocol, in_host, in_port, in_security,
                    smtp_host, smtp_port, smtp_security, vault_prefix, sync_days
                ) VALUES ('a1', 'me@example.org', 'Work', 'imap', 'imap.invalid', 993, 'ssl',
                          'smtp.invalid', 587, 'starttls', 'V1', 30)
                """
            )
            conn.commit()

    def tearDown(self) -> None:
        try:
            self.rt.close()
        except Exception:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _acct(self) -> dict[str, Any]:
        with self.rt.mail.db_lock:
            return dict(self.rt.mail._ensure_connection().execute("SELECT * FROM accounts WHERE id = 'a1'").fetchone())


def _raw_mail(n: int) -> bytes:
    return (
        f"Message-ID: <m{n}@example.org>\r\nFrom: Sender <sender@example.org>\r\nTo: me@example.org\r\n"
        f"Subject: Synthetic {n}\r\nDate: Mon, 21 Dec 2026 10:00:00 +0000\r\n\r\nSynthetic body {n}.\r\n"
    ).encode()


class _FakeIMAP:
    instances: list["_FakeIMAP"] = []
    fetch_hook: Any = None

    def __init__(self, host: str, port: int, security: str) -> None:
        self.calls: list[str] = []
        _FakeIMAP.instances.append(self)

    def login(self, u: str, p: str):
        self.calls.append("login")
        return "OK", [b"OK"]

    def list(self):
        return "OK", [b'(\\HasNoChildren) "/" "INBOX"']

    def select(self, folder: str = "INBOX", readonly: bool = False):
        self.calls.append("select")
        return "OK", [b"2"]

    def response(self, code: str):
        return code, [b"7"]

    def uid(self, cmd: str, *args: Any):
        self.calls.append(cmd)
        if cmd == "SEARCH":
            return "OK", [b"1 2"]
        uid_val = int(args[0])
        if _FakeIMAP.fetch_hook is not None:
            _FakeIMAP.fetch_hook(self, uid_val)
        raw = _raw_mail(uid_val)
        hdr, body = raw.split(b"\r\n\r\n", 1)
        return "OK", [(f"{uid_val} (UID {uid_val} FLAGS () BODY[HEADER]".encode(), hdr + b"\r\n\r\n"),
                      (b"BODY[TEXT]<0>", body), b")"]

    def logout(self):
        self.calls.append("logout")
        return "BYE", [b"Bye"]

    def shutdown(self):
        self.calls.append("shutdown")


class TestE9MailSync(_MailRuntimeCase):
    def setUp(self) -> None:
        super().setUp()
        _FakeIMAP.instances = []
        _FakeIMAP.fetch_hook = None
        self.rt.mail.imap_factory = _FakeIMAP
        self.auth_patch = mock.patch.object(
            self.rt.mail,
            "_resolve_auth_for_prefix",
            return_value={"mode": "password", "username": "me@example.org", "password": "app-pw", "access_token": ""},
        )
        self.auth_patch.start()

    def tearDown(self) -> None:
        self.auth_patch.stop()
        _FakeIMAP.fetch_hook = None
        super().tearDown()

    def test_transport_error_classification(self) -> None:
        self.assertTrue(is_mail_transport_error(TimeoutError("The read operation timed out")))
        self.assertTrue(is_mail_transport_error(OSError("cannot read from timed out object")))
        self.assertTrue(is_mail_transport_error(imaplib.IMAP4.abort("command: EXAMINE => socket error: EOF")))
        self.assertFalse(is_mail_transport_error(imaplib.IMAP4.error("[AUTHENTICATIONFAILED] Invalid credentials")))

    def test_oauth_retry_only_on_rejection_never_on_timed_out_socket(self) -> None:
        mail = self.rt.mail

        class _AuthIMAP:
            def __init__(self, first_exc: BaseException) -> None:
                self.first_exc = first_exc
                self.auth_calls = 0

            def authenticate(self, mech: str, cb: Any):
                self.auth_calls += 1
                if self.auth_calls == 1:
                    raise self.first_exc
                return "OK", [b"OK"]

        oauth = {"mode": "oauth2", "username": "me@example.org", "password": "", "access_token": "tok-1"}
        with mock.patch.object(
            mail, "_resolve_auth_for_prefix", return_value={**oauth, "access_token": "tok-2"}
        ) as refresh:
            timed_out = _AuthIMAP(TimeoutError("The read operation timed out"))
            with self.assertRaises(TimeoutError):
                mail._imap_authenticate(timed_out, dict(oauth), vault_prefix="V1", acct_email="me@example.org")
            self.assertEqual(timed_out.auth_calls, 1)
            refresh.assert_not_called()

            rejected = _AuthIMAP(imaplib.IMAP4.error("AUTHENTICATE failed"))
            mail._imap_authenticate(rejected, dict(oauth), vault_prefix="V1", acct_email="me@example.org")
            self.assertEqual(rejected.auth_calls, 2)
            refresh.assert_called_once()

    def test_timeout_closes_socket_and_next_sync_reconnects(self) -> None:
        def hook(imap: _FakeIMAP, uid_val: int) -> None:
            raise TimeoutError("The read operation timed out")

        _FakeIMAP.fetch_hook = hook
        res1 = self.rt.mail.sync_account_once("a1")
        self.assertFalse(res1["ok"])
        first = _FakeIMAP.instances[0]
        self.assertIn("shutdown", first.calls)
        self.assertNotIn("logout", first.calls)  # no LOGOUT over the timed-out socket

        _FakeIMAP.fetch_hook = None
        self.rt.mail._account_backoff.clear()
        res2 = self.rt.mail.sync_account_once("a1")
        self.assertTrue(res2["ok"], res2)
        self.assertEqual(len(_FakeIMAP.instances), 2)  # fresh connection, old object never reused
        self.assertEqual(res2["synced_count"], 2)
        self.assertIn("logout", _FakeIMAP.instances[1].calls)

    def test_account_removed_mid_sync_stops_cleanly_without_fk_failure(self) -> None:
        def hook(imap: _FakeIMAP, uid_val: int) -> None:
            if uid_val == 2:  # newest first: delete the account before the first insert
                self.rt.mail.remove_account("a1")

        _FakeIMAP.fetch_hook = hook
        self.rt.clear_errors()
        res = self.rt.mail.sync_account_once("a1")
        self.assertFalse(res["ok"])
        self.assertTrue(res.get("account_gone"), res)
        self.assertNotIn("FOREIGN KEY", str(res))
        self.assertEqual([e for e in self.rt.get_errors() if e["scope"] == "mail_sync"], [])
        with self.rt.mail.db_lock:
            conn = self.rt.mail._ensure_connection()
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM folders").fetchone()[0], 0)
            # Without the parent-row guard this is the exact failure seen in telemetry.
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("INSERT INTO folders (account_id, name) VALUES ('a1', 'INBOX')")
            conn.rollback()
        with self.assertRaises(MailAccountGoneError):
            self.rt.mail._store_parsed_raw_email("a1", "INBOX", "inbox", 9, "", _raw_mail(9), 0, 0, 0)


class TestE10PipelineBudget(_MailRuntimeCase):
    def _insert_message(self, mid: str, body: str) -> None:
        with self.rt.mail.db_lock:
            conn = self.rt.mail._ensure_connection()
            conn.execute(
                """
                INSERT INTO messages (id, account_id, folder, uid, thread_id, from_name, from_addr,
                                      subject, snippet, body_text, date, seen, hidden)
                VALUES (?, 'a1', 'INBOX', 1, ?, 'Sender', 'sender@example.org', 'Synthetic', '', ?, ?, 0, 0)
                """,
                (mid, f"thr-{mid}", body, time.time()),
            )
            conn.commit()

    def test_heavy_steps_get_capped_text(self) -> None:
        from satz_mail_pipeline import MAIL_HEAVY_STEP_MAX_CHARS

        self._insert_message("msg-big", "word " * 60_000)
        pipe = self.rt.mail.pipeline
        seen_lens: list[int] = []
        orig = pipe.classify_message

        def spy(**kw: Any):
            seen_lens.append(len(kw.get("new_text") or ""))
            seen_lens.append(len(kw.get("full_body_text") or ""))
            return orig(**kw)

        with mock.patch.object(pipe, "classify_message", side_effect=spy):
            pipe.process_single_message("msg-big")
        self.assertTrue(seen_lens)
        self.assertLessEqual(max(seen_lens), MAIL_HEAVY_STEP_MAX_CHARS)
        with self.rt.mail.db_lock:
            part = self.rt.mail._ensure_connection().execute(
                "SELECT LENGTH(text) FROM parts WHERE message_id = 'msg-big' AND kind = 'new'"
            ).fetchone()
        self.assertGreater(part[0], MAIL_HEAVY_STEP_MAX_CHARS)  # stored text is not truncated

    def test_optional_steps_skipped_and_slowest_step_named(self) -> None:
        self._insert_message("msg-slow", "Could you confirm the synthetic plan by Friday?")
        pipe = self.rt.mail.pipeline
        pipe._per_message_budget_sec = 0.2
        self.rt.clear_errors()

        def slow_link(**kw: Any) -> None:
            time.sleep(0.3)

        with mock.patch.object(pipe, "_store_and_link_brain_and_passages", side_effect=slow_link), mock.patch.object(
            self.rt.mail, "backfill_embeddings"
        ) as emb:
            res = pipe.process_single_message("msg-slow")
        self.assertIsNotNone(res)
        self.assertNotEqual(res.get("budget_exceeded"), True)  # label kept, not a fallback
        emb.assert_not_called()  # optional step skipped once the budget is spent
        msgs = [e["message"] for e in self.rt.get_errors() if e["scope"] == "mail_pipeline_budget"]
        self.assertEqual(len(msgs), 1)
        self.assertIn("slowest step=brain_link", msgs[0])
        self.assertIn("skipped=embeddings", msgs[0])
        self.assertEqual(pipe.budget_overrun_steps.get("brain_link"), 1)



# ── E14 / E15 ───────────────────────────────────────────────────────────


class _FakeSMTP:
    """Fake SMTP server: per-connection mode from `plan` (ok / timeout_before_data / timeout_after_data)."""

    instances: list["_FakeSMTP"] = []
    plan: list[str] = []
    delivered: list[bytes] = []

    def __init__(self, host: str, port: int, security: str) -> None:
        self.mode = _FakeSMTP.plan.pop(0) if _FakeSMTP.plan else "ok"
        self.calls: list[str] = []
        _FakeSMTP.instances.append(self)

    def login(self, u: str, p: str) -> None:
        self.calls.append("login")

    def ehlo_or_helo_if_needed(self) -> None:
        pass

    def mail(self, from_addr: str):
        self.calls.append("mail")
        if self.mode == "timeout_before_data":
            raise smtplib.SMTPServerDisconnected("Connection unexpectedly closed: timed out")
        return 250, b"ok"

    def rcpt(self, rcpt: str):
        return 250, b"ok"

    def rset(self) -> None:
        pass

    def data(self, raw: bytes):
        self.calls.append("data")
        _FakeSMTP.delivered.append(raw)  # the server has the body from here on
        if self.mode == "timeout_after_data":
            raise smtplib.SMTPServerDisconnected("Connection unexpectedly closed: The read operation timed out")
        return 250, b"queued"

    def quit(self) -> None:
        self.calls.append("quit")

    def close(self) -> None:
        self.calls.append("close")


class TestE14SmtpNoDuplicateSend(_MailRuntimeCase):
    def setUp(self) -> None:
        super().setUp()
        _FakeSMTP.instances, _FakeSMTP.plan, _FakeSMTP.delivered = [], [], []
        _FakeIMAP.instances, _FakeIMAP.fetch_hook = [], None
        self.rt.mail.smtp_factory = _FakeSMTP
        self.rt.mail.imap_factory = _FakeIMAP
        self.auth_patch = mock.patch.object(
            self.rt.mail,
            "_resolve_auth_for_prefix",
            return_value={"mode": "password", "username": "me@example.org", "password": "app-pw", "access_token": ""},
        )
        self.auth_patch.start()

    def tearDown(self) -> None:
        self.auth_patch.stop()
        super().tearDown()

    def _send(self) -> dict[str, Any]:
        prep = self.rt.mail.prepare_send(
            {"account_id": "a1", "to": "Pat <pat@example.net>", "subject": "Synthetic", "body": "Hello there."}
        )
        self.assertTrue(prep["ok"], prep)
        self.outbox_id = prep["outbox_id"]
        return self.rt.mail.confirm_and_queue_send(prep["outbox_id"], prep["confirm_token"], immediate_for_test=True)

    def test_timeout_before_data_reconnects_and_sends_once(self) -> None:
        _FakeSMTP.plan = ["timeout_before_data", "ok"]
        res = self._send()
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["status"], "sent")
        self.assertEqual(len(_FakeSMTP.instances), 2)  # fresh connection, not the broken one
        self.assertEqual(len(_FakeSMTP.delivered), 1)
        self.assertNotIn("quit", _FakeSMTP.instances[0].calls)
        self.assertIn("close", _FakeSMTP.instances[0].calls)

    def test_timeout_after_data_is_never_resent_and_says_maybe_sent(self) -> None:
        _FakeSMTP.plan = ["timeout_after_data", "ok"]
        res = self._send()
        self.assertFalse(res["ok"])
        self.assertTrue(res.get("maybe_sent"), res)
        self.assertEqual(res["status"], "failed")
        self.assertEqual(len(_FakeSMTP.instances), 1)  # no automatic second attempt
        self.assertEqual(len(_FakeSMTP.delivered), 1)
        st = self.rt.mail.get_outbox_status(self.outbox_id)
        self.assertEqual(st["status"], "failed")  # existing poll path -> onFailed(error)
        self.assertIn("may have been sent", st["error"])
        self.assertIn("Sent", st["error"])
        again = self.rt.mail._execute_outbox_send(self.outbox_id)
        self.assertFalse(again["ok"])
        self.assertEqual(len(_FakeSMTP.delivered), 1)


class TestE15UpsertKeepsChildren(_MailRuntimeCase):
    def test_restore_keeps_user_label_extract_and_action(self) -> None:
        mail = self.rt.mail
        raw = _raw_mail(41)
        mid = mail._store_parsed_raw_email("a1", "INBOX", "inbox", 41, "", raw, 0, 0, 0)
        mail.pipeline.process_single_message(mid)
        mail.pipeline.record_user_correction(mid, "information")
        with mail.db_lock:
            conn = mail._ensure_connection()
            conn.execute("INSERT OR REPLACE INTO extracts (message_id, field, value) VALUES (?, 'order_number', 'SYN-1')", (mid,))
            conn.execute("INSERT OR REPLACE INTO actions (message_id, needs_reply, ask) VALUES (?, 1, 'confirm')", (mid,))
            conn.execute("UPDATE messages SET hidden = 1 WHERE id = ?", (mid,))
            conn.commit()

        mid2 = mail._store_parsed_raw_email("a1", "INBOX", "inbox", 41, "", raw, 1, 0, 0)
        self.assertEqual(mid2, mid)
        with mail.db_lock:
            conn = mail._ensure_connection()
            lbl = conn.execute("SELECT label, source FROM labels WHERE message_id = ?", (mid,)).fetchone()
            ext = conn.execute("SELECT value FROM extracts WHERE message_id = ? AND field = 'order_number'", (mid,)).fetchone()
            act = conn.execute("SELECT needs_reply FROM actions WHERE message_id = ?", (mid,)).fetchone()
            msg = conn.execute("SELECT seen, hidden FROM messages WHERE id = ?", (mid,)).fetchone()
        self.assertEqual((lbl["label"], lbl["source"]), ("information", "user"))
        self.assertEqual(ext["value"], "SYN-1")
        self.assertEqual(act["needs_reply"], 1)
        self.assertEqual((msg["seen"], msg["hidden"]), (1, 1))

    def test_relinking_account_keeps_its_messages(self) -> None:
        mail = self.rt.mail
        mid = mail._store_parsed_raw_email("a1", "INBOX", "inbox", 42, "", _raw_mail(42), 0, 0, 0)
        with mock.patch.object(mail, "_start_account_sync_thread"):
            res = mail.add_account(
                {
                    "id": "a1",
                    "label": "Work renamed",
                    "email": "me@example.org",
                    "protocol": "imap",
                    "in_host": "imap.invalid",
                    "smtp_host": "smtp.invalid",
                    "password": "app-pw",
                    "start_sync": False,
                }
            )
        self.assertTrue(res.get("ok"), res)
        with mail.db_lock:
            conn = mail._ensure_connection()
            self.assertEqual(conn.execute("SELECT label FROM accounts WHERE id = 'a1'").fetchone()[0], "Work renamed")
            self.assertIsNotNone(conn.execute("SELECT 1 FROM messages WHERE id = ?", (mid,)).fetchone())

if __name__ == "__main__":
    unittest.main()
