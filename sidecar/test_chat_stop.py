#!/usr/bin/env python3
"""v0.50 M7: Cooperative chat turn cancellation tests (`POST /chat/cancel`, CancelStop, cloud harness, disconnect)."""
from __future__ import annotations

import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

os.environ.setdefault("SATZ_MEMORY_KEYRING", "1")
os.environ.setdefault("SATZ_DISABLE_AUTO_NEWS_SYNC", "1")

SIDECAR_DIR = Path(__file__).resolve().parent
SGS_ROOT = SIDECAR_DIR.parent.parent / "sgs"
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))
if SGS_ROOT.exists() and str(SGS_ROOT) not in sys.path:
    sys.path.append(str(SGS_ROOT))

import satz_chat_guard as guard  # noqa: E402
import satz_web_harness as swh  # noqa: E402
from satz_models import SatzSidecarRuntime, make_sidecar_server  # noqa: E402

TIME_SCALE = 10.0 if os.environ.get("CI") else 1.0


class TestChatStop(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="satz_test_chat_stop_"))
        store_path = self.temp_dir / "planck_store.sqlite"
        self.rt = SatzSidecarRuntime(
            sgs_root=SGS_ROOT if SGS_ROOT.exists() else None,
            store_path=store_path,
            start_background_workers=False,
        )
        self.rt.mail.pipeline.stop_worker()
        self.rt.stop_news_sync_worker()
        self.rt.passwords.create_profile("Alice Stop", "123456")
        self.rt._refresh_active_profile_brain()
        self.srv = make_sidecar_server(
            self.rt,
            host="127.0.0.1",
            port=0,
            auth_token="stop-test-token",
        )
        self.port = self.srv.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.srv_thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.srv_thread.start()

    def tearDown(self) -> None:
        try:
            self.srv.shutdown()
            self.srv.server_close()
        except Exception:
            pass
        try:
            self.rt.close()
        except Exception:
            pass
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _post_json(self, path: str, body: dict) -> tuple[int, dict]:
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=json.dumps(body).encode("utf-8"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "X-Satz-Token": "stop-test-token",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=10.0 * TIME_SCALE) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as he:
            return he.code, json.loads(he.read().decode("utf-8"))

    def _stream_chat_http(
        self,
        body: dict,
        *,
        on_event=None,
    ) -> list[dict]:
        req = urllib.request.Request(
            f"{self.base_url}/chat",
            data=json.dumps(body).encode("utf-8"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "X-Satz-Token": "stop-test-token",
            },
        )
        events: list[dict] = []
        with urllib.request.urlopen(req, timeout=10.0 * TIME_SCALE) as resp:
            for raw_line in resp:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                ev = json.loads(line[5:].strip())
                events.append(ev)
                if on_event is not None:
                    on_event(ev)
        return events

    def test_unknown_turn_returns_found_false(self) -> None:
        status, res = self._post_json("/chat/cancel", {"turn_id": "unknown-turn-id"})
        self.assertEqual(status, 200)
        self.assertTrue(res["ok"])
        self.assertFalse(res["found"])

    def test_local_fake_stops_within_two_steps_and_second_turn_starts_immediately(self) -> None:
        import torch

        steps_after_cancel: list[int] = []
        turn_calls: list[str] = []
        first_token_seen = threading.Event()

        class FakeInputs(dict):
            def __init__(self) -> None:
                super().__init__()
                self["input_ids"] = torch.zeros((1, 4), dtype=torch.long)

            def to(self, device):
                return self

        class FakeTok:
            def apply_chat_template(self, msgs, **kwargs):
                return FakeInputs()

            def decode(self, token_ids, skip_special_tokens=True):
                return ""

        class FakeLocalModel:
            device = "cpu"

            def __init__(self) -> None:
                self.cancel_flag_ref = None

            def generate(self, **kwargs):
                streamer = kwargs.get("streamer")
                criteria = list(kwargs.get("stopping_criteria") or [])
                turn_idx = len(turn_calls)
                turn_calls.append(f"turn-{turn_idx}")
                extra_steps = 0
                if turn_idx == 0:
                    cancel_seen = False
                    for step in range(30):
                        streamer.text_queue.put(f"part{step} ")
                        if step == 1:
                            first_token_seen.set()
                        time.sleep(0.025)
                        stopped = any(bool(sc(torch.zeros((1, 6 + step), dtype=torch.long), None)) for sc in criteria)
                        if stopped:
                            extra_steps = 1 if cancel_seen else 0
                            break
                        if self.cancel_flag_ref is not None and self.cancel_flag_ref.is_set():
                            cancel_seen = True
                            extra_steps += 1
                    steps_after_cancel.append(extra_steps)
                else:
                    streamer.text_queue.put("Second turn clean answer.")
                streamer.end()

        fake_tok = FakeTok()
        fake_model = FakeLocalModel()
        orig_model = self.rt.gemma_model
        orig_tok = self.rt.gemma_tok
        orig_ensure = self.rt.ensure_gemma
        self.rt.gemma_tok = fake_tok
        self.rt.gemma_model = fake_model
        self.rt.ensure_gemma = lambda *_a, **_kw: (fake_tok, fake_model)

        try:
            events_holder: list[list[dict]] = []
            errors_holder: list[BaseException] = []

            def _run_first():
                try:
                    evs = self._stream_chat_http(
                        {
                            "model": "gemma-4-e4b",
                            "messages": [{"role": "user", "content": "Write a long local response"}],
                            "sources": [],
                            "web": False,
                            "conversation_id": "conv-stop-local",
                            "turn_id": "turn-local-stop-1",
                        }
                    )
                    events_holder.append(evs)
                except BaseException as exc:  # noqa: BLE001
                    errors_holder.append(exc)

            t1 = threading.Thread(target=_run_first, daemon=True)
            t1.start()
            self.assertTrue(first_token_seen.wait(timeout=3.0 * TIME_SCALE))
            cancel_ev = self.rt.active_turns["turn-local-stop-1"]
            fake_model.cancel_flag_ref = cancel_ev
            st, cancel_res = self._post_json("/chat/cancel", {"turn_id": "turn-local-stop-1"})
            self.assertEqual(st, 200)
            self.assertTrue(cancel_res["ok"])
            self.assertTrue(cancel_res["found"])

            t1.join(timeout=4.0 * TIME_SCALE)
            self.assertFalse(errors_holder, f"Unexpected errors: {errors_holder}")
            self.assertEqual(len(events_holder), 1)
            done1 = [e for e in events_holder[0] if e.get("done")][-1]
            self.assertTrue(done1.get("stopped"))
            self.assertIn("part0", done1.get("answer", ""))
            self.assertNotIn("part20", done1.get("answer", ""))
            # Ensure gemma_infer_lock is released immediately and turn removed from active_turns.
            acquired = self.rt.gemma_infer_lock.acquire(blocking=False)
            self.assertTrue(acquired, "gemma_infer_lock must be released after CancelStop")
            if acquired:
                self.rt.gemma_infer_lock.release()
            self.assertNotIn("turn-local-stop-1", self.rt.active_turns)
            self.assertLessEqual(steps_after_cancel[0], 3)

            # Eval log records "stopped"
            _, _, eval_db_path = self.rt.eval_store._resolve_active_target()
            conn_ex = self.rt.eval_store._connect(eval_db_path)
            try:
                rows = conn_ex.execute(
                    "SELECT status FROM eval_exchanges ORDER BY rowid DESC LIMIT 1"
                ).fetchall()
            finally:
                conn_ex.close()
            self.assertEqual(rows[0][0], "stopped")

            # Unknown/old turn now returns found: false
            _, res_after = self._post_json("/chat/cancel", {"turn_id": "turn-local-stop-1"})
            self.assertFalse(res_after["found"])

            # Second turn starts and finishes immediately without lock contention.
            evs2 = self._stream_chat_http(
                {
                    "model": "gemma-4-e4b",
                    "messages": [{"role": "user", "content": "Second question"}],
                    "sources": [],
                    "web": False,
                    "conversation_id": "conv-stop-local",
                    "turn_id": "turn-local-stop-2",
                }
            )
            done2 = [e for e in evs2 if e.get("done")][-1]
            self.assertFalse(done2.get("stopped"))
            self.assertIn("Second turn clean answer.", done2.get("annotated_text", ""))
        finally:
            self.rt.gemma_model = orig_model
            self.rt.gemma_tok = orig_tok
            self.rt.ensure_gemma = orig_ensure

    def test_cloud_mock_three_tool_rounds_stops_after_current_round_no_further_provider_call(self) -> None:
        provider_calls: list[int] = []
        round1_tool_started = threading.Event()
        allow_tool_finish = threading.Event()

        def fake_json_post(harness_self, url, payload, headers, timeout=60.0):
            idx = len(provider_calls)
            provider_calls.append(idx)
            if idx == 0:
                harness_self._emit_delta("Checking step one [1]. ")
                return {
                    "candidates": [
                        {
                            "content": {
                                "role": "model",
                                "parts": [
                                    {"text": "Checking step one [1]. "},
                                    {"functionCall": {"name": "get_page_controls", "args": {"tab_id": "tab-1"}}},
                                ],
                            }
                        }
                    ]
                }
            if idx in (1, 2):
                harness_self._emit_delta(f"Unexpected round {idx}. ")
                return {
                    "candidates": [
                        {
                            "content": {
                                "role": "model",
                                "parts": [{"functionCall": {"name": "get_page_controls", "args": {"tab_id": "tab-1"}}}],
                            }
                        }
                    ]
                }
            return {
                "candidates": [{"content": {"role": "model", "parts": [{"text": "Unexpected final round."}]}}]
            }

        def fake_page_controls(harness_self, tab_id: str = ""):
            round1_tool_started.set()
            allow_tool_finish.wait(timeout=3.0 * TIME_SCALE)
            return {"ok": True, "tab_id": tab_id, "controls": []}

        sources = [
            {
                "id": "src-cloud-1",
                "url": "https://trail.example/spec",
                "title": "Trail Spec",
                "domain": "trail.example",
                "text": "Waterproof boot specs checked in round zero.",
                "is_open_tab": True,
            }
        ]
        open_tabs = [
            {
                "id": "tab-1",
                "url": "https://trail.example/spec",
                "title": "Trail Spec",
                "is_open": True,
            }
        ]

        with (
            mock.patch.object(self.rt, "_resolve_provider_api_key", return_value=("fake-cloud-key", "vault")),
            mock.patch.object(self.rt.web, "search", return_value=[]),
            mock.patch.object(swh.WebSearchSessionHarness, "_json_post", new=fake_json_post),
            mock.patch.object(swh.WebSearchSessionHarness, "_stream_gemini_sse", new=fake_json_post),
            mock.patch.object(swh.WebSearchSessionHarness, "execute_get_page_controls", new=fake_page_controls),
        ):
            events_holder: list[list[dict]] = []
            errs: list[BaseException] = []

            def _run():
                try:
                    events_holder.append(
                        self._stream_chat_http(
                            {
                                "model": "gemini:gemini-2.5-flash (cloud)",
                                "messages": [{"role": "user", "content": "Inspect controls on this page and summarize details [1]"}],
                                "sources": sources,
                                "open_tabs": open_tabs,
                                "web": False,
                                "user_overrode_model": True,
                                "conversation_id": "conv-stop-cloud",
                                "turn_id": "turn-cloud-stop-1",
                            }
                        )
                    )
                except BaseException as exc:  # noqa: BLE001
                    errs.append(exc)

            t = threading.Thread(target=_run, daemon=True)
            t.start()
            self.assertTrue(round1_tool_started.wait(timeout=3.0 * TIME_SCALE))
            st, cancel_res = self._post_json("/chat/cancel", {"turn_id": "turn-cloud-stop-1"})
            self.assertEqual(st, 200)
            self.assertTrue(cancel_res["found"])
            allow_tool_finish.set()
            t.join(timeout=4.0 * TIME_SCALE)

        self.assertFalse(errs, f"Unexpected errors: {errs}")
        self.assertEqual(len(provider_calls), 1, "Must stop after current round with zero further provider calls")
        done = [e for e in events_holder[0] if e.get("done")][-1]
        self.assertTrue(done.get("stopped"))
        self.assertIn("Checking step one [1].", done.get("answer", ""))
        self.assertEqual(done.get("source_ids"), ["src-cloud-1"])

    def test_waiting_confirm_task_becomes_cancelled_on_stop(self) -> None:
        gate_created = threading.Event()
        allow_tool_exit = threading.Event()

        def fake_json_post(harness_self, url, payload, headers, timeout=60.0):
            harness_self._emit_delta("Prepared action gate for confirmation. ")
            return {
                "candidates": [
                    {
                        "content": {
                            "role": "model",
                            "parts": [
                                {"functionCall": {"name": "get_page_controls", "args": {"tab_id": "tab-gate-1"}}},
                            ],
                        }
                    }
                ]
            }

        def fake_tool_creates_gate(harness_self, tab_id: str = ""):
            task_pub = harness_self.runtime._create_gated_task_card(
                conversation_id=harness_self.conversation_id,
                agent="actor",
                goal="Confirm test action",
                gate_text="Confirm synthetic send",
                action_summary="Confirm synthetic send",
                action_payload={"action_type": "synthetic_test"},
            )
            harness_self.prepared_tasks.append(task_pub)
            gate_created.set()
            allow_tool_exit.wait(timeout=3.0 * TIME_SCALE)
            return {"ok": True, "task_id": task_pub["id"], "controls": []}

        sources = [
            {
                "id": "src-gate-1",
                "url": "https://action.example/item",
                "title": "Action Item",
                "domain": "action.example",
                "text": "Synthetic item body.",
                "is_open_tab": True,
            }
        ]
        open_tabs = [
            {
                "id": "tab-gate-1",
                "url": "https://action.example/item",
                "title": "Action Item",
                "is_open": True,
            }
        ]

        with (
            mock.patch.object(self.rt, "_resolve_provider_api_key", return_value=("fake-cloud-key", "vault")),
            mock.patch.object(swh.WebSearchSessionHarness, "_json_post", new=fake_json_post),
            mock.patch.object(swh.WebSearchSessionHarness, "_stream_gemini_sse", new=fake_json_post),
            mock.patch.object(swh.WebSearchSessionHarness, "execute_get_page_controls", new=fake_tool_creates_gate),
        ):
            events_holder: list[list[dict]] = []

            def _run():
                events_holder.append(
                    self._stream_chat_http(
                        {
                            "model": "gemini:gemini-2.5-flash (cloud)",
                            "messages": [{"role": "user", "content": "Inspect controls on this tab and prepare action"}],
                            "sources": sources,
                            "open_tabs": open_tabs,
                            "web": False,
                            "user_overrode_model": True,
                            "conversation_id": "conv-stop-gate",
                            "turn_id": "turn-gate-stop-1",
                        }
                    )
                )

            t = threading.Thread(target=_run, daemon=True)
            t.start()
            self.assertTrue(gate_created.wait(timeout=3.0 * TIME_SCALE))
            self._post_json("/chat/cancel", {"turn_id": "turn-gate-stop-1"})
            allow_tool_exit.set()
            t.join(timeout=4.0 * TIME_SCALE)

        done = [e for e in events_holder[0] if e.get("done")][-1]
        self.assertTrue(done.get("stopped"))
        tasks_out = done.get("tasks") or []
        self.assertEqual(len(tasks_out), 1)
        task_out = tasks_out[0]
        self.assertEqual(task_out["status"], "cancelled")
        gate_step = [st for st in task_out["steps"] if st.get("kind") == "send_gate"][0]
        self.assertEqual(gate_step["status"], "cancelled")
        self.assertFalse(gate_step.get("confirm_token"))
        live_task = self.rt.tasks[task_out["id"]]
        self.assertEqual(live_task["status"], "cancelled")
        self.assertEqual(live_task["steps"][-1].get("confirm_token"), "")
        self.assertTrue(live_task["steps"][-1]["_consumed"])

    def test_client_disconnect_sets_cancel_event(self) -> None:
        gen = self.rt.stream_chat(
            [{"role": "user", "content": "Disconnect mid-stream"}],
            [],
            web_enabled=False,
            model_id="planck3 (web)",
            turn_id="turn-disconnect-1",
        )
        ev = self.rt.active_turns["turn-disconnect-1"]
        self.assertFalse(ev.is_set())
        first_ev = next(gen)
        while isinstance(first_ev, dict) and first_ev.get("phase") == "heartbeat":
            first_ev = next(gen)
        gen.close()
        self.assertTrue(ev.is_set(), "GeneratorExit on disconnect must set cancel event")
        self.assertNotIn("turn-disconnect-1", self.rt.active_turns)

    def test_http_client_disconnect_sets_cancel_event(self) -> None:
        import torch

        first_token = threading.Event()
        released = threading.Event()

        class FakeInputs(dict):
            def __init__(self) -> None:
                super().__init__()
                self["input_ids"] = torch.zeros((1, 4), dtype=torch.long)

            def to(self, device):
                return self

        class SlowFakeTok:
            def apply_chat_template(self, msgs, **kwargs):
                return FakeInputs()

            def decode(self, token_ids, skip_special_tokens=True):
                return ""

        class SlowFakeModel:
            device = "cpu"

            def generate(self, **kwargs):
                streamer = kwargs.get("streamer")
                criteria = list(kwargs.get("stopping_criteria") or [])
                for i in range(40):
                    streamer.text_queue.put(f"chunk{i} ")
                    if i == 0:
                        first_token.set()
                    time.sleep(0.03)
                    if any(bool(sc(torch.zeros((1, 5 + i), dtype=torch.long), None)) for sc in criteria):
                        break
                released.set()
                streamer.end()

        orig_m, orig_t, orig_e = self.rt.gemma_model, self.rt.gemma_tok, self.rt.ensure_gemma
        self.rt.gemma_model = SlowFakeModel()
        self.rt.gemma_tok = SlowFakeTok()
        self.rt.ensure_gemma = lambda *_a, **_kw: (self.rt.gemma_tok, self.rt.gemma_model)
        try:
            payload = json.dumps(
                {
                    "model": "gemma-4-e4b",
                    "messages": [{"role": "user", "content": "Close socket mid stream"}],
                    "sources": [],
                    "web": False,
                    "turn_id": "turn-http-disc-1",
                }
            ).encode("utf-8")
            sock = socket.create_connection(("127.0.0.1", self.port), timeout=5.0)
            sock.sendall(
                (
                    f"POST /chat HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
                    f"X-Satz-Token: stop-test-token\r\n"
                    f"Content-Type: application/json\r\nContent-Length: {len(payload)}\r\n"
                    f"Connection: close\r\n\r\n"
                ).encode("utf-8")
                + payload
            )
            self.assertTrue(first_token.wait(timeout=3.0 * TIME_SCALE))
            ev = self.rt.active_turns.get("turn-http-disc-1")
            self.assertIsNotNone(ev)
            sock.recv(4096)
            sock.close()
            deadline = time.monotonic() + 3.0 * TIME_SCALE
            while time.monotonic() < deadline and not ev.is_set():
                time.sleep(0.02)
            # Trigger additional write on server by waiting until either cancel fires or generation finishes
            if not ev.is_set():
                time.sleep(0.15)
            self.assertTrue(ev.is_set(), "Closing HTTP /chat socket must set cancel event")
            released.wait(timeout=2.0 * TIME_SCALE)
        finally:
            self.rt.gemma_model, self.rt.gemma_tok, self.rt.ensure_gemma = orig_m, orig_t, orig_e

    def test_stall_guard_treats_cancel_as_clean_end(self) -> None:
        ev = threading.Event()
        entered = threading.Event()

        def _slow():
            entered.set()
            yield {"phase": "generating", "status": "working"}
            time.sleep(2.0)
            yield {"delta": "never-emitted"}

        out: list[dict] = []

        def _consume():
            for item in guard.iter_with_stall_guard(_slow, stall_s=0.35, heartbeat_s=0.05, cancel_event=ev):
                out.append(item)

        t = threading.Thread(target=_consume, daemon=True)
        t.start()
        self.assertTrue(entered.wait(timeout=1.5 * TIME_SCALE))
        ev.set()
        t.join(timeout=2.5 * TIME_SCALE)
        self.assertFalse(t.is_alive())
        self.assertFalse(any(e.get(guard.STALLED_MARKER) for e in out))


if __name__ == "__main__":
    unittest.main()
