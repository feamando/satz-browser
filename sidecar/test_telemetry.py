#!/usr/bin/env python3
"""Tests for per-instance local browser telemetry (`sidecar/satz_telemetry.py`)."""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SIDECAR_DIR = REPO_ROOT / "sidecar"
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from satz_models import SatzSidecarRuntime, make_sidecar_server  # noqa: E402
from satz_telemetry import SatzTelemetryManager  # noqa: E402


class TestSatzTelemetry(unittest.TestCase):
    def test_initializes_per_instance_dev_folder_scrubs_pii_and_tracks_export_cursor(self) -> None:
        with tempfile.TemporaryDirectory() as tmpd:
            app_root = Path(tmpd)
            mgr = SatzTelemetryManager(app_root, app_version="0.5.0")

            self.assertTrue((app_root / "dev" / "instance.json").is_file())
            self.assertTrue((app_root / "dev" / "analytics" / "telemetry.sqlite").is_file())
            self.assertTrue((app_root / "dev" / "evals").is_dir())
            meta = mgr.get_instance_meta()
            self.assertFalse(meta["hosted_sync_enabled"])

            mgr.record(
                "chat_harness",
                "completion",
                ok=True,
                duration_ms=412.5,
                metrics={
                    "prompt": "my secret email nikita@example.com",
                    "api_key": "sk-secret123",
                    "model": "qwen2.5",
                },
            )
            mgr.record_eval_run("deterministic", cases_total=5, passed_count=4, failed_count=1, passed=False)

            batch = mgr.export_pending_batch(limit=10)
            self.assertEqual(batch["count"], 2)
            first_metrics = batch["events"][0]["metrics"]
            self.assertEqual(first_metrics["prompt"], "[redacted]")
            self.assertEqual(first_metrics["api_key"], "[redacted]")
            self.assertEqual(first_metrics["model"], "qwen2.5")

            ack = mgr.mark_exported_through(batch["max_seq"])
            self.assertEqual(ack["marked_exported"], 2)
            self.assertEqual(mgr.export_pending_batch()["count"], 0)

            summary = mgr.get_summary()
            self.assertEqual(summary["totals"]["total_events"], 2)
            self.assertEqual(summary["totals"]["error_events"], 1)
            self.assertEqual(summary["recent_evals"][0]["failed_count"], 1)

            # Confirm SQLite uses DELETE journal mode cleanly without WAL lock files
            conn = sqlite3.connect(str(mgr.db_path))
            try:
                mode = str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()
                self.assertNotEqual(mode, "wal")
            finally:
                conn.close()

    def test_rejects_insecure_hosted_endpoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmpd:
            mgr = SatzTelemetryManager(Path(tmpd))
            with self.assertRaises(ValueError):
                mgr.set_hosted_sync(enabled=True, endpoint="http://example.com/ingest")
            cfg = mgr.set_hosted_sync(enabled=True, endpoint="https://telemetry.satz.example/v1/ingest")
            self.assertTrue(cfg["instance"]["hosted_sync_enabled"])

    def test_hosted_sync_uploader_and_http_endpoints(self) -> None:
        received: list[dict] = []
        fail_next = {"flag": False}

        class _Collector(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                return

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length > 0 else b"{}"
                if fail_next["flag"]:
                    self.send_response(500)
                    self.end_headers()
                    self.wfile.write(b'{"ok":false}')
                    return
                received.append(json.loads(raw.decode("utf-8")))
                self.send_response(202)
                self.end_headers()
                self.wfile.write(b'{"ok":true}')

        collector = ThreadingHTTPServer(("127.0.0.1", 0), _Collector)
        c_port = collector.server_address[1]
        c_thread = threading.Thread(target=collector.serve_forever, daemon=True)
        c_thread.start()

        with tempfile.TemporaryDirectory() as tmpd:
            sgs_root = REPO_ROOT.parent / "sgs"
            rt = SatzSidecarRuntime(sgs_root=sgs_root, store_path=Path(tmpd) / "planck_store.sqlite")
            rt.mail.pipeline.stop_worker()
            server = make_sidecar_server(rt, host="127.0.0.1", port=0, auth_token="tel-tok")
            s_port = server.server_address[1]
            s_thread = threading.Thread(target=server.serve_forever, daemon=True)
            s_thread.start()

            def _req(path: str, payload: dict | None = None):
                body = json.dumps(payload).encode("utf-8") if payload is not None else None
                req = urllib.request.Request(
                    f"http://127.0.0.1:{s_port}{path}",
                    data=body,
                    method="POST" if body is not None else "GET",
                    headers={
                        "X-Satz-Token": "tel-tok",
                        **({"Content-Type": "application/json"} if body is not None else {}),
                    },
                )
                try:
                    with urllib.request.urlopen(req, timeout=10) as r:
                        return r.status, json.loads(r.read().decode("utf-8"))
                except urllib.error.HTTPError as he:
                    return he.code, json.loads(he.read().decode("utf-8"))

            try:
                # 1. Opt-out default rejects / skips upload
                st_skip, res_skip = _req("/telemetry/sync", {})
                self.assertEqual(st_skip, 400)
                self.assertTrue(res_skip["skipped"])
                self.assertEqual(len(received), 0)

                # 2. Record scrubbed frontend event + enable opt-in hosted sync
                _req(
                    "/telemetry/event",
                    {
                        "subsystem": "frontend",
                        "event_name": "tab_open",
                        "metrics": {"api_key": "sk-secret", "email": "alice@example.com"},
                    },
                )
                st_cfg, res_cfg = _req(
                    "/telemetry/config",
                    {
                        "hosted_sync_enabled": True,
                        "hosted_endpoint": f"http://127.0.0.1:{c_port}/v1/ingest",
                    },
                )
                self.assertEqual(st_cfg, 200)
                self.assertTrue(res_cfg["instance"]["hosted_sync_enabled"])

                # 3. Flush batch advances export cursor and strips PII before wire send
                st_sync, res_sync = _req("/telemetry/sync", {"limit": 50})
                self.assertEqual(st_sync, 200)
                self.assertTrue(res_sync["ok"])
                self.assertGreaterEqual(res_sync["uploaded"], 2)
                self.assertEqual(res_sync["remaining"], 0)
                wire_dump = json.dumps(received)
                self.assertNotIn("sk-secret", wire_dump)
                self.assertNotIn("alice@example.com", wire_dump)

                st_sum, res_sum = _req("/telemetry/summary")
                self.assertEqual(st_sum, 200)
                self.assertEqual(res_sum["totals"]["unexported_events"], 0)
                self.assertTrue(res_sum["instance"].get("last_sync_at"))

                # 4. Collector 500 error preserves unexported event
                fail_next["flag"] = True
                _req("/telemetry/event", {"subsystem": "evals", "event_name": "retry_check"})
                st_err, res_err = _req("/telemetry/sync", {})
                self.assertEqual(st_err, 400)
                self.assertFalse(res_err["ok"])
                _, res_sum2 = _req("/telemetry/summary")
                self.assertEqual(res_sum2["totals"]["unexported_events"], 1)
                self.assertIn("500", res_sum2["instance"].get("last_sync_error", ""))

                # 5. record_error persists scrubbed errors and /telemetry/bug-context assembles timeline + log tail
                leak_tok = "AIza" + "SyRealLeakToken9876543210abcd"
                rt.record_error("mail_sync", f"Auth failed for someone@gmail.com at C:\\Users\\actualperson\\file {leak_tok}")
                ctx_code, ctx_res = _req("/telemetry/bug-context?window_minutes=30&limit=30")
                self.assertEqual(ctx_code, 200)
                self.assertTrue(ctx_res["ok"])
                self.assertGreaterEqual(ctx_res["timeline_count"], 2)
                self.assertGreaterEqual(ctx_res["error_count"], 1)
                self.assertIn("formatted_text", ctx_res)
                self.assertIn("mail_sync", ctx_res["formatted_text"])
                self.assertNotIn("someone@gmail.com", ctx_res["formatted_text"])
                self.assertNotIn("actualperson", ctx_res["formatted_text"])
                self.assertNotIn(leak_tok, ctx_res["formatted_text"])

                # 6. GET /mail/outbox/<outbox_id> enforces lock state and reports live status
                ob_locked_code, ob_locked_res = _req("/mail/outbox/out-nonexistent")
                self.assertEqual(ob_locked_code, 404)
                self.assertFalse(ob_locked_res["ok"])

                rt.passwords.create_profile("OutboxTester", "123456")
                rt._refresh_active_profile_brain()
                rt.mail.pipeline.stop_worker()

                class _RouteSMTP:
                    def __init__(self, *args):
                        pass

                    def login(self, *args):
                        pass

                    def send_message(self, *args, **kwargs):
                        pass

                    def quit(self):
                        pass

                class _RouteIMAP:
                    def __init__(self, *args):
                        pass

                    def login(self, *args):
                        return ("OK", [b"ok"])

                    def append(self, *args):
                        return ("OK", [b"ok"])

                    def logout(self):
                        return ("BYE", [b""])

                rt.mail.smtp_factory = _RouteSMTP
                rt.mail.imap_factory = _RouteIMAP
                acct_res = rt.mail.add_account(
                    {
                        "preset": "gmx",
                        "label": "Route Mail",
                        "email": "route@example.test",
                        "password": "secret-app-password",
                        "vault_prefix": "ROUTE_TEST",
                        "start_sync": False,
                    }
                )
                self.assertTrue(acct_res["ok"])
                _, prep_http = _req(
                    "/mail/send/prepare",
                    {
                        "account_id": acct_res["account_id"],
                        "to": "ngorshkov@proton.me",
                        "subject": "[Satz Bug] HTTP route test",
                        "body": "Body text",
                    },
                )
                self.assertTrue(prep_http["ok"])
                ob_id = prep_http["outbox_id"]
                c1, r1 = _req(f"/mail/outbox/{ob_id}")
                self.assertEqual(c1, 200)
                self.assertEqual(r1["status"], "confirm")
                _, send_http = _req(
                    "/mail/send",
                    {
                        "outbox_id": ob_id,
                        "confirm_token": prep_http["confirm_token"],
                        "immediate_for_test": True,
                    },
                )
                self.assertTrue(send_http["ok"])
                c2, r2 = _req(f"/mail/outbox/{ob_id}")
                self.assertEqual(c2, 200)
                self.assertEqual(r2["status"], "sent")
            finally:
                server.shutdown()
                server.server_close()
                rt.close()
                self.assertIsNone(rt.mail._conn)
                collector.shutdown()
                collector.server_close()

    def test_bug_report_context_includes_shell_events_and_scrubbed_log_tail(self) -> None:
        with tempfile.TemporaryDirectory() as tmpd:
            app_root = Path(tmpd)
            mgr = SatzTelemetryManager(app_root, app_version="0.5.4")
            mgr.record("chat_harness", "stream_chat", ok=True, duration_ms=340.0, metrics={"model": "planck3"})
            mgr.record("error", "web_fetch", ok=False, error_code="timeout", metrics={"url": "https://shop.example/cart?token=secret999"})

            mgr.shell_events_path.write_text(
                json.dumps({"ts_unix": 1795770000, "event": "sidecar_exit", "code": 1}) + "\n",
                encoding="utf-8",
            )
            fake_key = "sk-" + "proj-SecretKeyValue1234567890"
            mgr.sidecar_log_path.write_text(
                "\n".join(
                    [
                        "[satz-sidecar] listening on http://127.0.0.1:8020",
                        f"[satz-sidecar] [error] failed C:\\Users\\realowner\\secret.txt {fake_key} user@gmail.com",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )

            ctx = mgr.build_bug_report_context(
                window_minutes=30,
                max_events=20,
                include_log_tail=True,
                runtime_meta={"unlocked": True, "mail_accounts_count": 1},
            )
            self.assertEqual(ctx["feedback_email"], "ngorshkov@proton.me")
            self.assertEqual(len(ctx["shell_events"]), 1)
            self.assertEqual(len(ctx["sidecar_log_tail"]), 2)
            txt = ctx["formatted_text"]
            self.assertIn("chat_harness.stream_chat", txt)
            self.assertIn("sidecar_exit", txt)
            self.assertIn("shop.example", txt)
            self.assertNotIn("secret999", txt)
            self.assertNotIn("realowner", txt)
            self.assertNotIn(fake_key, txt)
            self.assertNotIn("user@gmail.com", txt)

    def test_send_with_satz_bug_report_send_gate_and_undo(self) -> None:
        with tempfile.TemporaryDirectory() as tmpd:
            sgs_root = REPO_ROOT.parent / "sgs"
            rt = SatzSidecarRuntime(sgs_root=sgs_root, store_path=Path(tmpd) / "planck_store.sqlite")
            try:
                rt.passwords.create_profile("Tester", "123456")
                rt._refresh_active_profile_brain()
                rt.mail.pipeline.stop_worker()

                smtp_sent: list[dict] = []

                class _FakeSMTP:
                    def __init__(self, host: str, port: int, security: str):
                        pass

                    def login(self, user: str, pwd: str):
                        pass

                    def send_message(self, msg, from_addr: str = "", to_addrs=None):
                        smtp_sent.append(
                            {
                                "from": from_addr,
                                "to": list(to_addrs or []),
                                "subject": str(msg.get("Subject") or ""),
                                "body": str(msg.get_content() or ""),
                            }
                        )

                    def quit(self):
                        pass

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
                        "label": "Test Mail",
                        "email": "sender@example.test",
                        "password": "test-password",
                        "vault_prefix": "TEST",
                        "start_sync": False,
                    }
                )
                self.assertTrue(add_res["ok"])
                acct_id = add_res["account_id"]

                rt.record_error("chat_stream", "Model stalled at C:\\Users\\actualperson\\repo")
                ctx = rt.telemetry.build_bug_report_context(window_minutes=30, max_events=20)
                body = "Steps: opened chat and clicked send.\n\n" + ctx["formatted_text"]

                prep = rt.mail.prepare_send(
                    {
                        "account_id": acct_id,
                        "to": ctx["feedback_email"],
                        "subject": "[Satz Bug] Stream stalled",
                        "body": body,
                    }
                )
                self.assertTrue(prep["ok"])
                self.assertIn(ctx["feedback_email"], prep["confirm_line"])

                st_confirm = rt.mail.get_outbox_status(prep["outbox_id"])
                self.assertTrue(st_confirm["ok"])
                self.assertEqual(st_confirm["status"], "confirm")

                # Queued + undone within 10s
                q_res = rt.mail.confirm_and_queue_send(prep["outbox_id"], prep["confirm_token"], immediate_for_test=False)
                self.assertTrue(q_res["ok"])
                st_queued = rt.mail.get_outbox_status(prep["outbox_id"])
                self.assertEqual(st_queued["status"], "queued")
                undo_res = rt.mail.undo_send(prep["outbox_id"])
                self.assertTrue(undo_res["ok"])
                self.assertEqual(len(smtp_sent), 0)
                st_undone = rt.mail.get_outbox_status(prep["outbox_id"])
                self.assertEqual(st_undone["status"], "draft")
                self.assertEqual(st_undone["error"], "")

                # Confirmed immediate send delivers scrubbed pre-bug report to configured support address
                prep2 = rt.mail.prepare_send(
                    {
                        "account_id": acct_id,
                        "to": ctx["feedback_email"],
                        "subject": "[Satz Bug] Stream stalled",
                        "body": body,
                    }
                )
                send_res = rt.mail.confirm_and_queue_send(prep2["outbox_id"], prep2["confirm_token"], immediate_for_test=True)
                self.assertTrue(send_res["ok"])
                self.assertEqual(len(smtp_sent), 1)
                self.assertEqual(smtp_sent[0]["to"], ["ngorshkov@proton.me"])
                self.assertIn("[Satz Bug]", smtp_sent[0]["subject"])
                self.assertIn("chat_stream", smtp_sent[0]["body"])
                self.assertNotIn("actualperson", smtp_sent[0]["body"])
                st_sent = rt.mail.get_outbox_status(prep2["outbox_id"])
                self.assertTrue(st_sent["ok"])
                self.assertEqual(st_sent["status"], "sent")
                self.assertGreater(st_sent["sent_at"], 0.0)

                # SMTP failure preserves error message for outbox status polling & records mail_send error
                class _FailingSMTP(_FakeSMTP):
                    def send_message(self, msg, from_addr: str = "", to_addrs=None):
                        raise RuntimeError("535 5.7.8 Authentication Credentials Invalid")

                rt.mail.smtp_factory = _FailingSMTP
                prep3 = rt.mail.prepare_send(
                    {
                        "account_id": acct_id,
                        "to": ctx["feedback_email"],
                        "subject": "[Satz Bug] SMTP error test",
                        "body": "Body",
                    }
                )
                fail_res = rt.mail.confirm_and_queue_send(prep3["outbox_id"], prep3["confirm_token"], immediate_for_test=True)
                self.assertFalse(fail_res["ok"])
                st_failed = rt.mail.get_outbox_status(prep3["outbox_id"])
                self.assertTrue(st_failed["ok"])
                self.assertEqual(st_failed["status"], "draft")
                self.assertIn("535 5.7.8", st_failed["error"])
            finally:
                rt.close()

    def test_xoauth2_smtp_challenge_ack_returns_empty_on_challenge(self) -> None:
        with tempfile.TemporaryDirectory() as tmpd:
            sgs_root = REPO_ROOT.parent / "sgs"
            rt = SatzSidecarRuntime(sgs_root=sgs_root, store_path=Path(tmpd) / "planck_store.sqlite")
            try:
                seen_responses: list[tuple[str, str | None]] = []

                class _FakeChallengeSMTP:
                    def auth(self, mech, authobject):
                        init_resp = authobject()
                        seen_responses.append(("init", init_resp))
                        challenge_resp = authobject(b'{"status":"400","scope":"https://mail.google.com/"}')
                        seen_responses.append(("challenge", challenge_resp))

                rt.mail._smtp_authenticate(
                    _FakeChallengeSMTP(),
                    {"mode": "oauth2", "username": "u@example.test", "access_token": "tok123"},
                )
                self.assertEqual(seen_responses[0][0], "init")
                self.assertIn("auth=Bearer tok123", seen_responses[0][1] or "")
                self.assertEqual(seen_responses[1], ("challenge", ""))
            finally:
                rt.close()


if __name__ == "__main__":
    unittest.main()
