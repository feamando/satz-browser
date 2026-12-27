#!/usr/bin/env python3
"""v0.46 E2 / E11: empty answers are never `ok`, stalled turns end cleanly, client disconnects are quiet."""
from __future__ import annotations

import io
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("SATZ_MEMORY_KEYRING", "1")
os.environ.setdefault("SATZ_DISABLE_AUTO_NEWS_SYNC", "1")

SIDECAR_DIR = Path(__file__).resolve().parent
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

import satz_chat_guard as guard  # noqa: E402
from satz_eval_store import EvalExchangeStore  # noqa: E402
from satz_models import SatzSidecarRuntime  # noqa: E402

MESSAGES = [{"role": "user", "content": "Synthetic question about the weather"}]


class _StubTelemetry:
    def __init__(self) -> None:
        self.events: list[tuple[str, str, bool, str, dict]] = []

    def record(self, subsystem, event_name, *, ok=True, error_code="", metrics=None, **_kw):
        self.events.append((subsystem, event_name, ok, error_code, dict(metrics or {})))
        return {"ok": True}


class _StubRuntime:
    """Just enough of `SatzSidecarRuntime` for the `stream_chat` wrapper; `_stream_chat_impl` is the stub provider."""

    def __init__(self, attempts: list, *, stall_s: float = 0.0) -> None:
        self._attempts = list(attempts)
        self.calls: list[str] = []
        self.evals: list[dict] = []
        self.telemetry = _StubTelemetry()
        self.chat_stall_s = stall_s

    def _stream_chat_impl(self, messages, sources, *, effort_override="", _eval_ctx=None, **_kw):
        self.calls.append(effort_override)
        script = self._attempts.pop(0)
        for ev in script(effort_override):
            yield ev

    def record_eval_exchange(self, **kwargs) -> None:
        self.evals.append(kwargs)

    def stream(self, **kwargs) -> list[dict]:
        return list(SatzSidecarRuntime.stream_chat(self, MESSAGES, [], **kwargs))


def _empty_answer(effort: str):
    yield {"status": "searching the web...", "phase": "search"}
    yield {"done": True, "source_ids": [], "annotated_text": "", "routing_info": {"effort_level": effort or "low"}}


def _good_answer(effort: str):
    yield {"delta": "It is sunny."}
    yield {"done": True, "source_ids": ["s1"], "annotated_text": "It is sunny.", "routing_info": {"effort_level": effort}}


def _whitespace_answer(effort: str):
    yield {"delta": "   \n"}
    yield {"done": True, "source_ids": [], "routing_info": {"effort_level": effort or "low"}}


def _card_only(effort: str):
    yield {"done": True, "source_ids": [], "annotated_text": "", "ui_cards": [{"kind": "app_updates_card"}]}


def _stall(effort: str):
    yield {"status": "calling model...", "phase": "generating"}
    time.sleep(1.5)  # no event at all, longer than the stall budget
    yield {"delta": "too late"}
    yield {"done": True, "source_ids": [], "annotated_text": "too late"}


class TestEmptyAnswerRetry(unittest.TestCase):
    def test_empty_then_success_retries_on_next_effort_tier(self) -> None:
        rt = _StubRuntime([_empty_answer, _good_answer])
        events = rt.stream(effort_override="low")
        self.assertEqual(rt.calls, ["low", "medium"])
        dones = [e for e in events if e.get("done")]
        self.assertEqual(len(dones), 1, "the empty attempt's done event must be held back")
        self.assertEqual(dones[0]["annotated_text"], "It is sunny.")
        self.assertNotIn("error", dones[0])
        self.assertTrue(any(e.get("phase") == "retry" for e in events))
        self.assertEqual(rt.evals[-1]["status"], "ok")
        self.assertEqual(rt.evals[-1]["model_response"], "It is sunny.")

    def test_empty_twice_is_visible_error_and_status_empty(self) -> None:
        rt = _StubRuntime([_empty_answer, _whitespace_answer])
        events = rt.stream()
        self.assertEqual(len(rt.calls), 2)
        done = [e for e in events if e.get("done")][-1]
        self.assertEqual(done["error_code"], guard.EMPTY_ANSWER_CODE)
        self.assertEqual(done["error"], guard.EMPTY_ANSWER_ERROR)
        self.assertEqual(rt.evals[-1]["status"], "empty")
        self.assertEqual(rt.evals[-1]["error_code"], guard.EMPTY_ANSWER_CODE)
        self.assertIn(("chat", "turn_outcome", False, guard.EMPTY_ANSWER_CODE), [e[:4] for e in rt.telemetry.events])

    def test_top_tier_retries_at_same_tier(self) -> None:
        rt = _StubRuntime([_empty_answer, _good_answer])
        rt.stream(effort_override="high")
        self.assertEqual(rt.calls, ["high", "high"])

    def test_card_only_reply_is_not_empty(self) -> None:
        rt = _StubRuntime([_card_only])
        events = rt.stream()
        self.assertEqual(len(rt.calls), 1)
        done = [e for e in events if e.get("done")][-1]
        self.assertNotIn("error_code", done)
        self.assertEqual(rt.evals[-1]["status"], "ok")


class TestStalledTurn(unittest.TestCase):
    def test_stall_ends_turn_cleanly_with_stalled_code(self) -> None:
        rt = _StubRuntime([_stall], stall_s=0.4)
        t0 = time.perf_counter()
        events = rt.stream()
        elapsed = time.perf_counter() - t0
        self.assertLess(elapsed, 1.4, "the turn must end at the stall budget, not wait for the provider")
        done = [e for e in events if e.get("done")][-1]
        self.assertEqual(done["error_code"], guard.STALLED_CODE)
        self.assertFalse(any(e.get("delta") == "too late" for e in events))
        self.assertEqual(rt.evals[-1]["status"], "empty")
        self.assertEqual(rt.evals[-1]["error_code"], guard.STALLED_CODE)
        self.assertEqual(len(rt.calls), 1, "a stalled turn is not retried")

    def test_stall_limit_depends_on_effort_and_env(self) -> None:
        with mock.patch.dict(os.environ, {"SATZ_CHAT_STALL_S": ""}):
            self.assertEqual(guard.chat_stall_seconds("low"), 25.0)
            self.assertEqual(guard.chat_stall_seconds("minimal"), 25.0)
            self.assertEqual(guard.chat_stall_seconds("medium"), 45.0)
            self.assertEqual(guard.chat_stall_seconds(None), 45.0)  # auto routing: not known yet
            self.assertEqual(guard.chat_stall_seconds("high"), 90.0)
        with mock.patch.dict(os.environ, {"SATZ_CHAT_STALL_S": "7"}):
            self.assertEqual(guard.chat_stall_seconds("high"), 7.0)

    def test_guard_sends_heartbeats_while_producer_is_busy(self) -> None:
        def _slow():
            time.sleep(0.35)
            yield {"delta": "x"}

        events = list(guard.iter_with_stall_guard(_slow, stall_s=2.0, heartbeat_s=0.1))
        self.assertTrue(any(e.get("phase") == "heartbeat" for e in events))
        self.assertEqual(events[-1], {"delta": "x"})

    def test_guard_reraises_producer_errors(self) -> None:
        def _boom():
            yield {"delta": "a"}
            raise RuntimeError("provider failed")

        with self.assertRaises(RuntimeError):
            list(guard.iter_with_stall_guard(_boom, stall_s=2.0, heartbeat_s=0.1))


class TestClientDisconnect(unittest.TestCase):
    def test_disconnect_mid_stream_is_never_ok(self) -> None:
        def _long(effort: str):
            yield {"delta": "partial"}
            yield {"delta": " answer"}
            yield {"done": True, "source_ids": [], "annotated_text": "partial answer"}

        rt = _StubRuntime([_long])
        gen = SatzSidecarRuntime.stream_chat(rt, MESSAGES, [])
        first = next(gen)
        while first.get("phase") == "heartbeat":
            first = next(gen)
        self.assertEqual(first.get("delta"), "partial")
        gen.close()  # what the /chat handler does after a BrokenPipeError
        self.assertEqual(rt.evals[-1]["status"], "error")
        self.assertEqual(rt.evals[-1]["error_code"], guard.CLIENT_DISCONNECT_CODE)

    def test_disconnect_detection_and_one_line_log(self) -> None:
        self.assertTrue(guard.is_client_disconnect(BrokenPipeError(32, "Broken pipe")))
        self.assertTrue(guard.is_client_disconnect(ConnectionResetError(54, "reset")))
        self.assertFalse(guard.is_client_disconnect(ValueError("x")))
        buf = io.StringIO()
        with redirect_stderr(buf):
            guard.log_client_disconnect("/chat", BrokenPipeError(32, "Broken pipe"))
        out = buf.getvalue()
        self.assertEqual(out.count("\n"), 1)
        self.assertNotIn("Traceback", out)

    def test_server_handle_error_is_quiet_for_disconnects(self) -> None:
        from satz_models import make_sidecar_server

        srv = make_sidecar_server(SimpleNamespace(), host="127.0.0.1", port=0, auth_token="guard-tok")
        try:
            buf = io.StringIO()
            with redirect_stderr(buf):
                try:
                    raise BrokenPipeError(32, "Broken pipe")
                except BrokenPipeError:
                    srv.handle_error(None, ("127.0.0.1", 1))
            out = buf.getvalue()
            self.assertIn("client disconnected", out)
            self.assertNotIn("Traceback", out)
            self.assertEqual(out.count("\n"), 1)
        finally:
            srv.server_close()


class TestEvalStoreEmptyStatus(unittest.TestCase):
    def test_empty_status_is_stored_not_collapsed_to_ok(self) -> None:
        with tempfile.TemporaryDirectory() as tmpd:
            store = EvalExchangeStore(Path(tmpd))
            res = store.record_exchange(
                user_request="Synthetic question",
                model_response="",
                model_id="mistral:mistral-medium (cloud)",
                status="empty",
                error_code="stalled",
            )
            self.assertTrue(res["ok"])
            conn = sqlite3.connect(str(store.preunlock_db_path))
            try:
                row = conn.execute("SELECT status, error_code FROM eval_exchanges").fetchone()
            finally:
                conn.close()
            self.assertEqual(row[0], "empty")
            self.assertEqual(row[1], "stalled")


if __name__ == "__main__":
    unittest.main()
