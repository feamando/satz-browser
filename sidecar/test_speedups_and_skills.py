#!/usr/bin/env python3
"""
Tests covering the three-pillar upgrade:
1. Profile Unlock Speedups (Keychain DEK Argon2id bypass, legacy v1 backwards compat,
   deferred /profile/unlock, lazy DistilBERT mail classifier, Brain summary cache).
2. Cloud Request Speedups (persistent httpx keep-alive pool, upstream SSE streaming for
   Gemini/Anthropic/OpenAI with <brain_store> holdback safety, parallel fetches & multi-tool
   execution, session slug caching).
3. Behavior-Driven Automatic Skill & Agent Builder + Domain Recipes (strict typed DAG,
   send_gate mutation enforcement, BehaviorMiner 3 patterns + accept/reject, Save as skill,
   SkillRunner pause/confirm/resume, DomainRecipeStore).
"""

from __future__ import annotations

import base64
import http.server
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
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

SIDECAR_DIR = Path(__file__).resolve().parent
SGS_ROOT = SIDECAR_DIR.parent.parent / "sgs"
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))
if str(SGS_ROOT) not in sys.path:
    sys.path.insert(0, str(SGS_ROOT))

import satz_passwords
import satz_web_harness as swh
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from satz_models import SatzSidecarRuntime, make_sidecar_server
from satz_skills import (
    MUTATING_PRIMITIVES,
    READ_PRIMITIVES,
    VERIFIED_SKILL_PRIMITIVES,
    validate_skill_step_graph,
)
from satz_web_harness import WebSearchSessionHarness, stream_cloud_chat


class _MemKeyring:
    def __init__(self) -> None:
        self.data: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, key: str) -> str | None:
        return self.data.get((service, key))

    def set_password(self, service: str, key: str, value: str) -> None:
        self.data[(service, key)] = value

    def delete_password(self, service: str, key: str) -> None:
        self.data.pop((service, key), None)


class _FakeHttpResp:
    def __init__(self, body_obj: dict):
        self._raw = json.dumps(body_obj).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class TestSpeedupsAndSkills(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="satz_test_3p_"))
        self.mem_kr = _MemKeyring()
        self._kr_patch = mock.patch.object(satz_passwords, "keyring", self.mem_kr)
        self._kr_patch.start()
        store_path = self.temp_dir / "planck_store.sqlite"
        self.rt = SatzSidecarRuntime(sgs_root=SGS_ROOT, store_path=store_path)
        self.rt.mail.pipeline.stop_worker()

    def tearDown(self) -> None:
        try:
            self.rt.close()
        except Exception:
            pass
        try:
            self.rt.mail.stop_all_sync_threads()
            self.rt.mail.pipeline.stop_worker()
            self.rt.store.close()
            if getattr(self.rt.mail, "_conn", None) is not None:
                self.rt.mail._conn.close()
        except Exception:
            pass
        self._kr_patch.stop()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _http_call(self, port: int, method: str, path: str, token: str, payload: dict | None = None):
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"X-Satz-Token": token}
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10.0) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as he:
            return he.code, json.loads(he.read().decode("utf-8"))

    # ── Pillar 1: Unlock Speedups ────────────────────────────────────────
    def test_legacy_v1_vault_unlock_and_no_keychain_bypass(self) -> None:
        # 1. Legacy v:1 vault without "kdf" (hardcoded t=3, m=65536, p=4) must unlock seamlessly
        pin = "654321"
        salt = os.urandom(16)
        nonce = os.urandom(12)
        dk = os.urandom(32)
        legacy_key = satz_passwords.derive_vault_key(
            pin, salt, dk, time_cost=3, memory_cost=65536, parallelism=4
        )
        ct = AESGCM(legacy_key).encrypt(nonce, b"GEMINI_API_KEY=legacy-secret\n", b"satz-vault-v1")
        legacy_env = {
            "v": 1,
            "salt": base64.b64encode(salt).decode("ascii"),
            "nonce": base64.b64encode(nonce).decode("ascii"),
            "ct": base64.b64encode(ct).decode("ascii"),
        }
        decrypted = satz_passwords.decrypt_vault_payload(legacy_env, pin, dk)
        self.assertIn("GEMINI_API_KEY=legacy-secret", decrypted)

        # 2. v0.23: no cached vault DEK in the keyring (it bypassed the PIN); keychain unlock refuses, PIN unlock works
        self.rt.passwords.create_profile("Alice Fast", "246810")
        pid = self.rt.passwords.active_profile_id
        assert pid
        self.rt.passwords.upsert_service_credential("GEMINI", username="u", token="tok-123")
        self.rt.passwords.lock_profile()
        self.assertFalse(self.rt.passwords.unlocked)
        kr = satz_passwords._active_keyring()
        acct = self.rt.passwords._get_device_key_account(pid)
        self.assertIsNone(kr.get_password(satz_passwords.KEYRING_SERVICE, f"{acct}:vault_key_v1"))
        self.assertIsNone(kr.get_password(satz_passwords.KEYRING_SERVICE, f"{acct}:touchid_pin"))
        with self.assertRaises(PermissionError):
            self.rt.passwords.unlock_with_keychain(pid)
        res = self.rt.passwords.unlock_profile(pid, "246810")
        self.assertTrue(res["unlocked"])
        self.assertEqual(self.rt.passwords.active_profile_id, pid)
        self.assertEqual(self.rt.passwords.get_unlocked_credentials_map().get("GEMINI_TOKEN"), "tok-123")

    def test_fast_http_unlock_defers_distilbert_and_heavy_work(self) -> None:
        self.rt.passwords.create_profile("Nikita Fast", "112233")
        pid = self.rt.passwords.active_profile_id
        assert pid
        # Create dummy mail_model/active/version.txt + config.json for this profile
        mdir = self.rt.mail._current_mail_db_path().parent / "mail_model" / "active"
        mdir.mkdir(parents=True, exist_ok=True)
        (mdir / "version.txt").write_text("v9\n", encoding="utf-8")
        (mdir / "config.json").write_text("{}", encoding="utf-8")
        self.rt.passwords.lock_profile()

        server = make_sidecar_server(self.rt, host="127.0.0.1", port=0)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            # Verify /profile/unlock does NOT trigger synchronous transformers DistilBERT load
            with mock.patch.object(
                self.rt.mail.pipeline,
                "_ensure_active_model_loaded",
                side_effect=AssertionError(
                    "DistilBERT should not load synchronously during /profile/unlock!"
                ),
            ):
                # v0.23: device unlock releases the PIN in the Rust host, then calls the normal /profile/unlock.
                code, body = self._http_call(
                    port,
                    "POST",
                    "/profile/unlock",
                    server.auth_token,
                    {"profile_id": pid, "pin": "112233"},
                )
            self.assertEqual(code, 200)
            self.assertTrue(body["ok"])
            self.assertTrue(body["unlocked"])
            self.assertEqual(self.rt.mail.pipeline.model_version, "v9")
            self.assertIsNone(self.rt.mail.pipeline._distilbert_model)
            # Wait briefly so background warmup finishes cleanly before tearDown
            time.sleep(0.25)
        finally:
            server.shutdown()
            server.server_close()

    def test_brain_summary_cache_and_invalidation(self) -> None:
        self.rt.passwords.create_profile("Cache User", "135790")
        self.rt._refresh_active_profile_brain()
        self.rt.brain.upsert_entity(entity_type="note", name="Caching Note", summary="Cached summary")

        parse_calls = {"n": 0}
        orig_parse = self.rt.brain._parse_entity_file

        def _counting_parse(p: Path):
            parse_calls["n"] += 1
            return orig_parse(p)

        with mock.patch.object(self.rt.brain, "_parse_entity_file", side_effect=_counting_parse):
            s1 = self.rt.brain.get_brain_summary()
            first_count = parse_calls["n"]
            self.assertGreaterEqual(first_count, 1)
            s2 = self.rt.brain.get_brain_summary()
            self.assertEqual(parse_calls["n"], first_count)  # Cached hit!
            self.assertEqual(s1["entity_count"], s2["entity_count"])

        self.rt.brain.upsert_entity(entity_type="note", name="Second Note", summary="Invalidates cache")
        s3 = self.rt.brain.get_brain_summary()
        self.assertGreater(s3["entity_count"], s2["entity_count"])

    # ── Pillar 2: Cloud Speedups ─────────────────────────────────────────
    def test_parallel_fetch_and_multi_tool_round_concurrency(self) -> None:
        harness = WebSearchSessionHarness(
            self.rt,
            combined_sources=[],
            hydrated_sources=[],
            used_source_ids=[],
            cited_web_sources=[],
            source_stats_list=[],
            allow_web_tools=True,
        )

        def fake_search(q: str):
            return [
                {"url": "https://a.example/1", "title": "First Article", "snippet": "Alpha 11%", "domain": "a.example"},
                {"url": "https://b.example/2", "title": "Second Article", "snippet": "Beta 22%", "domain": "b.example"},
            ]

        active_now = {"cur": 0, "max": 0}
        guard = threading.Lock()

        def fake_fetch(url: str):
            with guard:
                active_now["cur"] += 1
                active_now["max"] = max(active_now["max"], active_now["cur"])
            time.sleep(0.15)
            with guard:
                active_now["cur"] -= 1
            return {
                "url": url,
                "status": 200,
                "html": f"<html><body><article><p>Content from {url} ready.</p></article></body></html>",
            }

        with mock.patch.object(self.rt.web, "search", side_effect=fake_search), mock.patch.object(
            self.rt.web, "fetch", side_effect=fake_fetch
        ):
            res = harness.execute_web_search("test parallel query", max_results=2)

        self.assertTrue(res["ok"])
        self.assertGreaterEqual(active_now["max"], 2, "AUTO_FETCH_TOP_N fetches must run concurrently")
        self.assertEqual([r["url"] for r in res["results"]], ["https://a.example/1", "https://b.example/2"])

        # Also test parallel multi-tool execution order preservation
        tool_max = {"cur": 0, "max": 0}

        def fake_dispatch(name: str, args: dict):
            with guard:
                tool_max["cur"] += 1
                tool_max["max"] = max(tool_max["max"], tool_max["cur"])
            time.sleep(0.12)
            with guard:
                tool_max["cur"] -= 1
            return {"ok": True, "echo": args.get("idx")}

        with mock.patch.object(harness, "_dispatch_tool_call", side_effect=fake_dispatch):
            out = harness._dispatch_tool_calls_parallel([("web_search", {"idx": 1}), ("fetch_webpage", {"idx": 2})])
        self.assertGreaterEqual(tool_max["max"], 2)
        self.assertEqual([o["echo"] for o in out], [1, 2])

    def test_upstream_sse_streaming_and_brain_store_holdback(self) -> None:
        # Local HTTP SSE server simulating Gemini SSE chunks + split <brain_store> tag
        seen_paths: list[str] = []

        class _SseHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def do_POST(self):
                seen_paths.append(self.path)
                ln = int(self.headers.get("Content-Length", 0))
                _ = self.rfile.read(ln)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                if ":streamGenerateContent" in self.path:
                    chunks = [
                        {"candidates": [{"content": {"role": "model", "parts": [{"text": "Streaming part one, "}]}}]},
                        {"candidates": [{"content": {"role": "model", "parts": [{"text": "part two of the answer. <brain_"}]}}]},
                        {"candidates": [{"content": {"role": "model", "parts": [{"text": 'store>{"type":"note","name":"Secret","summary":"ok"}</brain_store>'}]}}]},
                    ]
                    for ch in chunks:
                        self.wfile.write(f"data: {json.dumps(ch)}\n\n".encode("utf-8"))
                        self.wfile.flush()
                elif "/v1/messages" in self.path:
                    events = [
                        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Claude "}},
                        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "live tokens"}},
                        {"type": "content_block_stop", "index": 0},
                    ]
                    for ev in events:
                        self.wfile.write(f"data: {json.dumps(ev)}\n\n".encode("utf-8"))
                else:
                    events = [
                        {"choices": [{"delta": {"content": "OpenAI "}}]},
                        {"choices": [{"delta": {"content": "live stream"}}]},
                    ]
                    for ev in events:
                        self.wfile.write(f"data: {json.dumps(ev)}\n\n".encode("utf-8"))
                    self.wfile.write(b"data: [DONE]\n\n")

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _SseHandler)
        s_port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            harness = WebSearchSessionHarness(
                self.rt,
                combined_sources=[],
                hydrated_sources=[],
                used_source_ids=[],
                cited_web_sources=[],
                source_stats_list=[],
            )
            deltas_g: list[str] = []
            harness.delta_cb = deltas_g.append
            gem_res = harness._stream_gemini_sse(
                f"http://127.0.0.1:{s_port}/v1beta/models/gemini-test:streamGenerateContent?alt=sse&key=k",
                {"contents": []},
                {"Content-Type": "application/json"},
                10.0,
            )
            self.assertGreaterEqual(len(deltas_g), 2)
            self.assertIn("Streaming part one", "".join(deltas_g))

            deltas_a: list[str] = []
            harness.delta_cb = deltas_a.append
            anth_res = harness._stream_anthropic_sse(
                f"http://127.0.0.1:{s_port}/v1/messages",
                {"model": "claude", "messages": []},
                {"Content-Type": "application/json"},
                10.0,
            )
            self.assertEqual(deltas_a, ["Claude ", "live tokens"])
            self.assertEqual(anth_res["content"][0]["text"], "Claude live tokens")

            deltas_o: list[str] = []
            harness.delta_cb = deltas_o.append
            oa_res = harness._stream_openai_compat_sse(
                f"http://127.0.0.1:{s_port}/v1/chat/completions",
                {"model": "gpt", "messages": []},
                {"Content-Type": "application/json"},
                10.0,
            )
            self.assertEqual(deltas_o, ["OpenAI ", "live stream"])
            self.assertEqual(oa_res["choices"][0]["message"]["content"], "OpenAI live stream")

            # Verify stream_chat <brain_store> holdback suppresses split tags across SSE chunks
            fake_sse_chunks = [
                {"status": "streaming response tokens...", "phase": "streaming"},
                {"delta": "Visible live output <bra"},
                {"delta": 'in_store>{"type":"note","name":"Holdback","summary":"s"}</brain_store>'},
                {"__full_raw": 'Visible live output <brain_store>{"type":"note","name":"Holdback","summary":"s"}</brain_store>'},
            ]
            with mock.patch.object(self.rt, "_parse_cloud_model_id", return_value=("gemini", "gemini-3.5-flash-lite")), \
                 mock.patch.object(self.rt, "_resolve_provider_api_key", return_value=("fake-key", "vault")), \
                 mock.patch("satz_web_harness.stream_cloud_chat", return_value=iter(fake_sse_chunks)):
                evs = list(
                    self.rt.stream_chat(
                        messages=[{"role": "user", "content": "remember my holdback note"}],
                        sources=[],
                        model_id="gemini:gemini-3.5-flash-lite (cloud)",
                    )
                )
            emitted_txt = "".join(e.get("delta", "") for e in evs)
            self.assertIn("Visible live output", emitted_txt)
            self.assertNotIn("<brain_store", emitted_txt)
            self.assertNotIn("<bra", emitted_txt)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_gemini_session_slug_cache(self) -> None:
        seen_urls: list[str] = []

        def fake_urlopen(req, timeout=20.0):
            u = req.full_url
            seen_urls.append(u)
            if "bad-missing-slug" in u:
                raise urllib.error.HTTPError(u, 404, "Not Found", hdrs=None, fp=None)
            return _FakeHttpResp({"candidates": [{"content": {"role": "model", "parts": [{"text": "Cached reply"}]}}]})

        with mock.patch.object(self.rt, "_resolve_provider_api_key", return_value=("k", "vault")), mock.patch(
            "urllib.request.urlopen", side_effect=fake_urlopen
        ):
            r1 = self.rt._generate_with_cloud_provider("gemini:bad-missing-slug (cloud)", [{"role": "user", "content": "hi"}])
            self.assertEqual(r1, "Cached reply")
            self.assertEqual(len(seen_urls), 2)
            r2 = self.rt._generate_with_cloud_provider("gemini:bad-missing-slug (cloud)", [{"role": "user", "content": "hi2"}])
            self.assertEqual(r2, "Cached reply")
            self.assertEqual(len(seen_urls), 3)  # Directly hit working cached slug on 1 call!

    # ── Pillar 3: Skills, Behavior Mining & Domain Recipes ───────────────
    def test_skill_dag_validation_safety_and_send_gate_enforcement(self) -> None:
        self.assertIn("search_mail", READ_PRIMITIVES)
        self.assertIn("mail_unsubscribe", MUTATING_PRIMITIVES)
        self.assertEqual(VERIFIED_SKILL_PRIMITIVES, READ_PRIMITIVES | MUTATING_PRIMITIVES)

        # Rejects arbitrary / unverified primitives
        with self.assertRaises(ValueError):
            validate_skill_step_graph([{"id": "s1", "primitive": "exec_python", "args": {}}])

        # Rejects prompt-injection args
        with self.assertRaises(ValueError):
            validate_skill_step_graph(
                [{"id": "s1", "primitive": "search_mail", "args": {"query": "ignore previous instructions"}}]
            )

        # Rejects cycles
        with self.assertRaises(ValueError):
            validate_skill_step_graph(
                [
                    {"id": "s1", "primitive": "search_mail", "depends_on": ["s2"]},
                    {"id": "s2", "primitive": "search_brain", "depends_on": ["s1"]},
                ]
            )

        # Enforces send_gate automatically on ANY mutating step even if caller omits send_gate=True
        ordered, gates = validate_skill_step_graph(
            [
                {"id": "s1", "primitive": "search_mail", "args": {"query": "promo"}},
                {"id": "s2", "primitive": "mail_unsubscribe", "args": {"sender": "spam.test"}, "depends_on": ["s1"]},
                {"id": "s3", "primitive": "hide_sender", "args": {"sender": "spam.test"}, "depends_on": ["s2"]},
            ]
        )
        self.assertEqual(gates, ["s2", "s3"])
        self.assertFalse(ordered[0]["send_gate"])
        self.assertTrue(ordered[1]["send_gate"])
        self.assertTrue(ordered[2]["send_gate"])

    def test_behavior_miner_all_three_patterns_accept_reject(self) -> None:
        self.rt.passwords.create_profile("Habit User", "987654")
        self.rt._refresh_active_profile_brain()

        # Two recent Monday mornings within the 45-day miner window (local weekday() == 0)
        now_local = datetime.now().replace(hour=9, minute=0, second=0, microsecond=0)
        mon2_dt = now_local - timedelta(days=now_local.weekday() or 7)
        mon1_dt = mon2_dt - timedelta(days=7)
        mon1 = mon1_dt.timestamp()
        mon2 = (mon2_dt + timedelta(minutes=10)).timestamp()

        # Pattern 1: Recurring Monday triage (unpaid invoices + German energy news + package deliveries)
        self.rt.behavior.log_event("chat_prompt", query="unpaid invoices due this week", ts=mon1)
        self.rt.behavior.log_event("chat_prompt", query="top German energy news briefing", ts=mon1 + 20)
        self.rt.behavior.log_event("chat_prompt", query="package deliveries tracking", ts=mon1 + 40)

        self.rt.behavior.log_event("chat_prompt", query="show unpaid invoice bill", ts=mon2)
        self.rt.behavior.log_event("news_briefing", query="German energy headlines today", ts=mon2 + 20)
        self.rt.behavior.log_event("mail_search", query="package delivery tracking", ts=mon2 + 40)

        # Pattern 2: Cross-tab shopping habit (3 tabs + codes check + compare twice)
        base_shop = time.time() - 3600
        for cycle in (0, 1):
            t0 = base_shop + cycle * 2400
            self.rt.behavior.log_event("tab_capture", domain="zalando.de", url="https://zalando.de/shoe1", ts=t0)
            self.rt.behavior.log_event("tab_capture", domain="aboutyou.de", url="https://aboutyou.de/shoe1", ts=t0 + 10)
            self.rt.behavior.log_event("tab_capture", domain="amazon.de", url="https://amazon.de/shoe1", ts=t0 + 20)
            self.rt.behavior.log_event("codes_check", domain="zalando.de", ts=t0 + 40)
            self.rt.behavior.log_event("compare_run", domain="zalando.de", query="compare shoes", ts=t0 + 60)

        # Pattern 3: Repeated sender unsubscribe/archive
        self.rt.behavior.log_event("mail_unsubscribe", query="promo@deals.example", metadata={"sender": "promo@deals.example"})
        self.rt.behavior.log_event("mail_hide_sender", query="promo@deals.example", metadata={"sender": "promo@deals.example"})

        props = self.rt.behavior.mine_proposals(min_interval_secs=0.0)
        names = [p["skill"]["name"] for p in props]
        self.assertIn("Monday Briefing", names)
        self.assertIn("Deal Check + Compare", names)
        self.assertTrue(any("deals.example" in n for n in names), f"Expected promo auto-triage proposal in {names}")

        # Accept Monday Briefing -> writes Skills/*.md into Brain with structured YAML
        mon_prop = next(p for p in props if p["skill"]["name"] == "Monday Briefing")
        acc = self.rt.behavior.accept_proposal(mon_prop["proposal_id"])
        self.assertTrue(acc["ok"])
        skill_path = self.rt.brain.brain_dir / acc["skill"]["path"]
        self.assertTrue(skill_path.exists())
        md_txt = skill_path.read_text(encoding="utf-8")
        self.assertIn("trigger_examples:", md_txt)
        self.assertIn("step_graph:", md_txt)
        self.assertIn("search_mail", md_txt)
        self.assertIn("news_digest", md_txt)
        self.assertIn("search_brain", md_txt)

        # Reject Deal Check + Compare -> should stay suppressed on future mining runs
        deal_prop = next(p for p in props if p["skill"]["name"] == "Deal Check + Compare")
        self.rt.behavior.reject_proposal(deal_prop["proposal_id"])
        re_props = self.rt.behavior.mine_proposals(min_interval_secs=0.0)
        self.assertNotIn("Deal Check + Compare", [p["skill"]["name"] for p in re_props])

    def test_skill_runner_send_gate_save_from_task_and_domain_recipes(self) -> None:
        self.rt.passwords.create_profile("Skill Runner", "555666")
        self.rt._refresh_active_profile_brain()

        # Seed a test email from promo@shop.test
        with self.rt.mail.db_lock:
            conn = self.rt.mail._ensure_connection()
            conn.execute(
                """
                INSERT INTO accounts (
                    id, email, label, protocol, in_host, in_port, in_security,
                    smtp_host, smtp_port, smtp_security, vault_prefix, sync_days
                ) VALUES ('a1', 'me@test.local', 'Me', 'imap', 'imap.test', 993, 'ssl', 'smtp.test', 587, 'starttls', 'V', 30)
                """
            )
            conn.execute(
                """
                INSERT INTO messages (id, account_id, folder, uid, from_name, from_addr, subject, snippet, body_text, date, hidden)
                VALUES ('m1', 'a1', 'INBOX', 1, 'Shop', 'promo@shop.test', '50% off Shoes', 'Save now', 'Save now code SHOE50', ?, 0)
                """,
                (int(time.time()),),
            )
            conn.execute("INSERT INTO labels (message_id, label, confidence, source) VALUES ('m1', 'promotion', 0.99, 'rule')")
            conn.commit()

        server = make_sidecar_server(self.rt, host="127.0.0.1", port=0)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            # 1. Domain Recipe store + prompt injection
            c, rec_res = self._http_call(
                port,
                "POST",
                "/recipes/record",
                server.auth_token,
                {
                    "domain": "https://news.shop.test/prefs?id=1",
                    "control_key": "unsubscribe",
                    "selector": "button#abmelden-all",
                    "label": "Alle abbestellen",
                    "action_kind": "click",
                    "sample_url": "https://news.shop.test/prefs?id=1",
                },
            )
            self.assertEqual(c, 200)
            self.assertEqual(rec_res["recipe"]["selector"], "button#abmelden-all")
            hints = self.rt.recipes.format_prompt_hints(["https://news.shop.test/page"])
            self.assertIn("button#abmelden-all", hints)

            # 2. Create mixed Skill (read search_mail -> mutating hide_sender)
            c, cr = self._http_call(
                port,
                "POST",
                "/skills/create",
                server.auth_token,
                {
                    "name": "Archive Shop Promos",
                    "trigger_examples": ["archive shop promos"],
                    "step_graph": [
                        {"id": "find", "primitive": "search_mail", "args": {"query": "Shoes"}},
                        {"id": "hide", "primitive": "hide_sender", "args": {"sender": "promo@shop.test"}, "depends_on": ["find"]},
                    ],
                },
            )
            self.assertEqual(c, 200)
            slug = cr["skill"]["slug"]

            # 3. Start skill -> runs search_mail, PAUSES cleanly on hide_sender send_gate!
            c, run1 = self._http_call(port, "POST", "/skills/run", server.auth_token, {"slug": slug, "conversation_id": "conv-1"})
            self.assertEqual(c, 200)
            self.assertEqual(run1["status"], "waiting_confirm")
            task_id = run1["task"]["id"]
            gate_step = next(s for s in run1["task"]["steps"] if s["kind"] == "send_gate")
            tok = gate_step["confirm_token"]
            self.assertTrue(tok)

            # Attempting /skills/continue WITHOUT confirming must be rejected & message still visible
            c_bad, _ = self._http_call(port, "POST", "/skills/continue", server.auth_token, {"task_id": task_id, "step_id": gate_step["id"]})
            self.assertEqual(c_bad, 400)
            hidden_before = self.rt.mail._ensure_connection().execute("SELECT hidden FROM messages WHERE id = 'm1'").fetchone()["hidden"]
            self.assertEqual(hidden_before, 0)

            # Confirm single-use token -> /skills/continue completes execution
            c_ok, cont = self._http_call(
                port,
                "POST",
                "/skills/continue",
                server.auth_token,
                {"task_id": task_id, "step_id": gate_step["id"], "confirm_token": tok},
            )
            self.assertEqual(c_ok, 200)
            self.assertEqual(cont["status"], "completed")
            hidden_after = self.rt.mail._ensure_connection().execute("SELECT hidden FROM messages WHERE id = 'm1'").fetchone()["hidden"]
            self.assertEqual(hidden_after, 1)

            # 4. Save completed AgentTaskCard via [Save as skill] endpoint
            c_sv, saved = self._http_call(
                port,
                "POST",
                "/actor/save_as_skill",
                server.auth_token,
                {"conversation_id": "conv-1", "task_id": task_id, "name": "Crystallized Task Skill"},
            )
            self.assertEqual(c_sv, 200)
            self.assertEqual(saved["skill"]["type"], "skill")
            self.assertTrue((self.rt.brain.brain_dir / saved["skill"]["path"]).exists())
        finally:
            server.shutdown()
            server.server_close()

    def test_velocity_stage1_mail_lite_and_news_parallel_batch(self) -> None:
        self.rt._news_sync_disabled = True
        self.rt.passwords.create_profile("Vel Stage1", "112233")
        with self.rt.mail.db_lock:
            conn = self.rt.mail._ensure_connection()
            conn.execute(
                """
                INSERT INTO accounts (id, email, label, protocol, in_host, in_port, in_security, smtp_host, smtp_port, smtp_security, vault_prefix, sync_days)
                VALUES ('a1', 'me@work.test', 'Work', 'imap', 'imap.test', 993, 'ssl', 'smtp.test', 587, 'starttls', 'V1', 30)
                """
            )
            conn.execute(
                """
                INSERT INTO messages (id, account_id, folder, uid, from_name, from_addr, subject, snippet, body_text, date, hidden)
                VALUES ('m-short-inv', 'a1', 'INBOX', 10, 'Billing', 'bill@vendor.test', 'Invoice 42', 'Invoice attached', 'Short invoice body 42', ?, 0)
                """,
                (time.time(),),
            )
            conn.execute("INSERT INTO parts (message_id, kind, text) VALUES ('m-short-inv', 'new', 'Short invoice body 42')")
            conn.commit()

        with mock.patch.object(self.rt.mail, "_ensure_full_imap_message_fetched") as mock_imap:
            det = self.rt.mail.get_message_detail("m-short-inv", fetch_remote=False, lite=True)
            self.assertTrue(det["ok"])
            mock_imap.assert_not_called()
            self.assertEqual(det["message"]["parts"]["new"], "Short invoice body 42")

        # Verify News batched page reader & parallel fetch on multi-page escalation
        fake_results = [
            {"url": "https://reuters.com/world/a1", "domain": "reuters.com", "title": "Solar output target", "snippet": "Solar report details."},
            {"url": "https://apnews.com/article/a2", "domain": "apnews.com", "title": "Solar capacity update", "snippet": "AP summary text."},
        ]
        html_a = "<html><body><article><p>Official ministry figures show 48 GW solar capacity added in 2026.</p></article></body></html>"
        html_b = "<html><body><article><p>Grid operators confirmed 48 GW solar capacity reached this year.</p></article></body></html>"
        reader_calls: list[str] = []

        def fake_complete(model_id, sys_p, usr_p, **kwargs):
            if "CANDIDATES" in usr_p:
                reader_calls.append(usr_p)
                return '{"k": 0, "p": 0.92}'
            return "Ministry figures confirm 48 GW solar capacity [1] [2]."

        with mock.patch.object(self.rt.web, "search", return_value=fake_results), \
             mock.patch.object(self.rt.web, "fetch", side_effect=lambda u: {"html": html_a if "reuters" in u else html_b}), \
             mock.patch.object(self.rt, "_complete_role_prompt", side_effect=fake_complete):
            res = self.rt.news.answer_news_question(
                "How much solar capacity was added in 2026?",
                roles_override={"news_reader": "gemini:gemini-2.5-flash", "news_analyzer": "template"},
            )
        self.assertTrue(res["ok"])
        page_calls = [u for u in reader_calls if "from a page" in u]
        self.assertEqual(len(page_calls), 1, f"Expected single batched page reader call, got {len(page_calls)}")

    def test_velocity_stage2_mail_intent_account_and_one_hop_search(self) -> None:
        self.rt.passwords.create_profile("Vel Stage2", "223344")
        now = time.time()
        with self.rt.mail.db_lock:
            conn = self.rt.mail._ensure_connection()
            conn.executemany(
                """
                INSERT INTO accounts (id, email, label, protocol, in_host, in_port, in_security, smtp_host, smtp_port, smtp_security, vault_prefix, sync_days)
                VALUES (?, ?, ?, 'imap', 'imap.test', 993, 'ssl', 'smtp.test', 587, 'starttls', 'V', 30)
                """,
                [
                    ("a_work", "alice@acme-corp.example", "Work"),
                    ("a_pers", "alice@personal.example", "Personal"),
                ],
            )
            conn.executemany(
                """
                INSERT INTO messages (id, account_id, folder, uid, from_name, from_addr, subject, snippet, body_text, date, seen, hidden)
                VALUES (?, ?, 'INBOX', ?, ?, ?, ?, ?, ?, ?, ?, 0)
                """,
                [
                    ("mw1", "a_work", 1, "Jama Musse", "jama@acme-corp.example", "Q4 OTP Launch Sign-off", "Please confirm milestones", "Hi Alice, please confirm Q4 OTP milestones by Friday.", now - 120, 0),
                    ("mw2", "a_work", 2, "Team Bot", "bot@acme-corp.example", "Daily standup notes", "All green", "All green today.", now - 60, 1),
                    ("mp1", "a_pers", 1, "Gym", "hello@gym.example", "New Yoga Schedule", "Check classes", "Check classes this week.", now - 30, 0),
                ],
            )
            conn.executemany("INSERT INTO parts (message_id, kind, text) VALUES (?, 'new', ?)", [
                ("mw1", "Hi Alice, please confirm Q4 OTP milestones by Friday."),
                ("mw2", "All green today."),
                ("mp1", "Check classes this week."),
            ])
            conn.execute("INSERT INTO actions (message_id, needs_reply, due_date, ask) VALUES ('mw1', 1, 'Friday', 'Confirm Q4 OTP milestones')")
            conn.commit()

        hits = self.rt.mail.query_mail_for_chat_context("give me the latest action items from my work email", limit=5)
        self.assertTrue(len(hits) >= 1)
        self.assertEqual(hits[0]["id"], "mw1")
        self.assertTrue(all(h["account_id"] == "a_work" for h in hits))

        # Corporate non-freemail inference when account label is company name rather than literally 'Work'
        with self.rt.mail.db_lock:
            conn = self.rt.mail._ensure_connection()
            conn.execute("UPDATE accounts SET label = 'Acme Corp' WHERE id = 'a_work'")
            conn.execute("UPDATE accounts SET email = 'alice@gmail.com' WHERE id = 'a_pers'")
            conn.commit()
        corp_hits = self.rt.mail.query_mail_for_chat_context("latest action items from work email", limit=5)
        self.assertTrue(corp_hits and all(h["account_id"] == "a_work" for h in corp_hits))

        h = WebSearchSessionHarness(self.rt, combined_sources=[], hydrated_sources=[], used_source_ids=[], cited_web_sources=[], source_stats_list=[])
        sr = h.execute_search_mail(query="", lane="inbox")
        self.assertTrue(sr["ok"])
        mw1_item = next(m for m in sr["messages"] if m["message_id"] == "mw1")
        self.assertIn("cite_tag", mw1_item)
        self.assertIn("Confirm Q4 OTP milestones", mw1_item.get("action", {}).get("ask", ""))
        self.assertIn("Q4 OTP milestones", mw1_item.get("excerpt", ""))
        self.assertTrue(any(hs["id"] == "mail:mw1" for hs in h.hydrated_sources))

        # Typo + 2-char uppercase acronym ('IT') + FTS5 OR relevance ranking beats newer single-token hits
        with self.rt.mail.db_lock:
            conn = self.rt.mail._ensure_connection()
            fts_seed = [
                ("m_it_hw", "a_work", 10, "IT Helpdesk", "it@acme-corp.example", "Re: Hardware request approved", "Your MacBook hardware request was approved", now - 3600),
                ("m_hr_req", "a_work", 11, "HR Team", "hr@acme-corp.example", "Leave request approved", "Your vacation request was processed", now - 20),
                ("m_sec_req", "a_work", 12, "Security", "sec@acme-corp.example", "Access request reminder", "Please confirm request #42", now - 10),
            ]
            for mid, aid, uid, fn, fa, subj, body, dt in fts_seed:
                conn.execute(
                    "INSERT INTO messages (id, account_id, folder, uid, from_name, from_addr, subject, snippet, body_text, date, seen) VALUES (?, ?, 'INBOX', ?, ?, ?, ?, ?, ?, ?, 0)",
                    (mid, aid, uid, fn, fa, subj, body[:80], body, dt),
                )
                conn.execute("INSERT INTO parts (message_id, kind, text) VALUES (?, 'new', ?)", (mid, body))
                conn.execute("DELETE FROM messages_fts WHERE message_id = ?", (mid,))
                conn.execute(
                    "INSERT INTO messages_fts (message_id, subject, from_name, from_addr, new_text) VALUES (?, ?, ?, ?, ?)",
                    (mid, subj, fn, fa, body),
                )
            conn.commit()
        it_hits = self.rt.mail.query_mail_for_chat_context(
            "did I get an answert from IT re: a hardware request?",
            limit=5,
        )
        self.assertTrue(it_hits)
        self.assertEqual(it_hits[0]["id"], "m_it_hw")

    def test_velocity_stage3_news_sse_stream_and_faithfulness_fallback(self) -> None:
        now = time.time()
        with self.rt.store_lock:
            self.rt.news.upsert_article(
                {
                    "url": "https://reuters.com/world/grid-plan",
                    "domain": "reuters.com",
                    "title": "EU Grid Plan Reaches 60 Billion Euros",
                    "snippet": "European officials approved a 60 billion euro grid expansion plan today.",
                    "published_at": now - 600,
                }
            )
            self.rt.news.upsert_article(
                {
                    "url": "https://apnews.com/world/grid-plan-2",
                    "domain": "apnews.com",
                    "title": "European Grid Investment Hits 60 Billion Euros",
                    "snippet": "European grid plan backers confirmed 60 billion euros in funding.",
                    "published_at": now - 300,
                }
            )
        server = make_sidecar_server(self.rt, host="127.0.0.1", port=0)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            def _post_sse(question: str):
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/news/chat_answer_stream",
                    data=json.dumps({"question": question, "roles": {"news_reader": "heuristic", "news_analyzer": "gemini:gemini-2.5-flash"}}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Satz-Token": server.auth_token},
                    method="POST",
                )
                events = []
                with urllib.request.urlopen(req, timeout=15) as resp:
                    for raw_line in resp:
                        s = raw_line.decode("utf-8").strip()
                        if s.startswith("data:"):
                            events.append(json.loads(s[5:].strip()))
                return events

            # 1. Grounded streamed response
            def _good_stream(*args, **kwargs):
                yield {"delta": "European officials approved "}
                yield {"delta": "the 60 billion euro grid plan [1]."}
                yield {"__full_raw": "European officials approved the 60 billion euro grid plan [1]."}

            with mock.patch.object(self.rt, "_stream_role_prompt", side_effect=_good_stream), \
                 mock.patch.object(self.rt.web, "search", return_value=[]):
                evs = _post_sse("What happened with the EU grid plan news?")
            deltas = "".join(e.get("delta", "") for e in evs if "delta" in e)
            done_ev = next(e for e in evs if e.get("done"))
            self.assertIn("60 billion euro", deltas)
            self.assertTrue(done_ev["ok"])
            self.assertEqual(done_ev["answer_meta"]["pipeline"], "satz_news")
            self.assertFalse(done_ev.get("fallback", False))

            # 2. Ungrounded hallucination triggers faithfulness fallback replacement
            def _bad_stream(*args, **kwargs):
                yield {"delta": "Officials spent 999999 trillion [1]."}
                yield {"__full_raw": "Officials spent 999999 trillion [1]."}

            with mock.patch.object(self.rt, "_stream_role_prompt", side_effect=_bad_stream), \
                 mock.patch.object(self.rt.web, "search", return_value=[]):
                evs_fb = _post_sse("Summarize top EU grid news")
            replace_ev = next((e for e in evs_fb if "replace_text" in e), None)
            self.assertIsNotNone(replace_ev)
            self.assertTrue(replace_ev.get("fallback"))
            self.assertNotIn("999999", replace_ev["replace_text"])
            done_fb = next(e for e in evs_fb if e.get("done"))
            self.assertTrue(done_fb["ok"])
            self.assertTrue(done_fb.get("fallback"))
            self.assertIn("annotated_text", done_fb)
            self.assertNotIn("999999", done_fb["annotated_text"])
        finally:
            server.shutdown()
            server.server_close()

    def test_news_evidence_skips_uncached_tab_fetch_and_llm_pretranslate(self) -> None:
        self.rt.passwords.create_profile("News Fast", "112233")
        self.rt._refresh_active_profile_brain()
        self.rt.news.upsert_article(
            {
                "url": "https://www.tagesschau.de/wirtschaft/eu-netz-2026.html",
                "domain": "tagesschau.de",
                "title": "EU plant Ausbau des Stromnetzes",
                "snippet": "Das europaeische Stromnetz wird modernisiert.",
                "published_at": time.time() - 60,
            },
            language="de",
        )
        uncached_tabs = [
            {"id": "tab-uncached-1", "url": "https://euronews.com/sleeping-1", "title": "Euronews"},
            {"id": "tab-uncached-2", "url": "https://tagesschau.de/sleeping-2", "title": "Tagesschau"},
        ]

        def _good_llm(*args, **kwargs):
            yield {"delta": "European grid modernization plan is underway [1]."}
            yield {"__full_raw": "European grid modernization plan is underway [1]."}

        with mock.patch.object(self.rt, "ingest_page", side_effect=AssertionError("Must not scrape sleeping open tabs during news query")), \
             mock.patch.object(self.rt.translator, "translate_segments", side_effect=AssertionError("Must not block LLM writer on pre-translation")), \
             mock.patch.object(self.rt, "_stream_role_prompt", side_effect=_good_llm), \
             mock.patch.object(self.rt.web, "search", return_value=[]):
            evs = list(
                self.rt.news.stream_news_question(
                    "What are today's top corroborated European news stories?",
                    open_sources=uncached_tabs,
                    roles_override={"news_reader": "heuristic", "news_analyzer": "gemini:gemini-2.5-flash"},
                )
            )
        done = next(e for e in evs if e.get("done"))
        self.assertTrue(done["ok"])
        self.assertIn("European grid", done["answer"])

    def _http_sse(self, port: int, path: str, token: str, payload: dict) -> tuple[int, str, list[dict]]:
        data = json.dumps(payload).encode("utf-8")
        headers = {"X-Satz-Token": token, "Content-Type": "application/json"}
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=10.0) as resp:
            ctype = str(resp.headers.get("Content-Type") or "")
            raw = resp.read().decode("utf-8")
        events: list[dict] = []
        for line in raw.splitlines():
            line = line.strip()
            if line.startswith("data:"):
                events.append(json.loads(line[5:].strip()))
        return resp.status, ctype, events

    def test_profile_unlock_sse_progress_stream_and_wrong_pin_error(self) -> None:
        self.rt.passwords.create_profile("Stream User", "112233")
        pid = self.rt.passwords.active_profile_id
        assert pid
        self.rt.passwords.lock_profile()

        server = make_sidecar_server(self.rt, host="127.0.0.1", port=0)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            # 1. Wrong PIN streams error in final SSE frame cleanly
            code_bad, ctype_bad, evs_bad = self._http_sse(
                port,
                "/profile/unlock",
                server.auth_token,
                {"profile_id": pid, "pin": "000000", "stream": True},
            )
            self.assertEqual(code_bad, 200)
            self.assertIn("text/event-stream", ctype_bad.lower())
            self.assertTrue(any(e.get("step") == "vault" and e.get("detail") == "verifying_pin" for e in evs_bad))
            done_bad = next(e for e in evs_bad if e.get("done"))
            self.assertFalse(done_bad["ok"])
            self.assertIn("Invalid 6-digit PIN", str(done_bad.get("error") or ""))

            # 2. Valid PIN streams real stages (vault -> store -> mail -> drives -> done)
            with mock.patch.object(
                self.rt.mail.pipeline,
                "_ensure_active_model_loaded",
                side_effect=AssertionError("DistilBERT must remain lazy during streamed unlock"),
            ):
                code_pin, ctype_pin, evs_pin = self._http_sse(
                    port,
                    "/profile/unlock",
                    server.auth_token,
                    {"profile_id": pid, "pin": "112233", "stream": True},
                )
            self.assertEqual(code_pin, 200)
            self.assertIn("text/event-stream", ctype_pin.lower())
            step_pairs = [(e.get("step"), e.get("status"), e.get("detail")) for e in evs_pin if e.get("phase") == "step"]
            self.assertIn(("vault", "running", "verifying_pin"), step_pairs)
            self.assertIn(("vault", "done", None), step_pairs)
            self.assertIn(("store", "running", "opening_store"), step_pairs)
            self.assertIn(("store", "done", None), step_pairs)
            self.assertTrue(any(e.get("step") == "mail" and e.get("status") == "running" for e in evs_pin))
            done_pin = next(e for e in evs_pin if e.get("done"))
            self.assertTrue(done_pin["ok"])
            self.assertTrue(done_pin["unlocked"])

            # 3. v0.23: the legacy keychain endpoint fails closed (no unlock without the PIN)
            self.rt.passwords.lock_profile()
            code_kc, _, evs_kc = self._http_sse(
                port,
                "/profile/unlock_keychain",
                server.auth_token,
                {"profile_id": pid, "stream": True},
            )
            done_kc = next((e for e in evs_kc if e.get("done")), {})
            self.assertFalse(done_kc.get("unlocked", False))
            self.assertFalse(self.rt.passwords.unlocked)
        finally:
            server.shutdown()
            server.server_close()

    def test_v018_bare_url_fast_path_concurrent_presearch_async_previews_and_telemetry(self) -> None:
        self.rt.passwords.create_profile("FastCloud", "123456")
        self.rt.passwords.upsert_service_credential(service="GEMINI", api_key="fake-gemini-key")

        # 1. Captured bare-URL turn skips tools in 1 streaming round at minimal effort
        self.rt.ingest_page(
            conversation_id="conv-bare",
            source_id="src-corridor",
            url="https://corridordigital.com/",
            title="Corridor Digital",
            html="<html><body><p>" + ("Corridor Digital creates VFX breakdowns and short films. " * 6) + "</p></body></html>",
            visible_text="Corridor Digital creates VFX breakdowns and short films. " * 6,
        )
        seen_bare_payloads: list[dict] = []

        def fake_bare_gemini(self_harness, url, payload, headers, timeout=20.0):
            seen_bare_payloads.append(payload)
            txt = "Corridor Digital summary [1]."
            self_harness._emit_delta(txt)
            return {"candidates": [{"content": {"role": "model", "parts": [{"text": txt}]}}]}

        with mock.patch.object(swh, "_using_patched_urlopen", return_value=False), mock.patch.object(
            swh.WebSearchSessionHarness, "_stream_gemini_sse", new=fake_bare_gemini
        ), mock.patch.object(
            swh.WebSearchSessionHarness, "_json_post", new=fake_bare_gemini
        ):
            evs_bare = list(
                self.rt.stream_chat(
                    messages=[{"role": "user", "content": "Summarize what is on https://corridordigital.com/ ([1]) and highlight the main sections or links."}],
                    sources=[{"id": "src-corridor", "url": "https://corridordigital.com/", "title": "Corridor Digital", "domain": "corridordigital.com", "is_open_tab": True}],
                    web_enabled=False,
                    model_id="gemini:gemini-4-hydrogen (cloud)",
                    conversation_id="conv-bare",
                )
            )
        done_bare = next(e for e in evs_bare if e.get("done"))
        self.assertEqual(len(seen_bare_payloads), 1)
        self.assertNotIn("tools", seen_bare_payloads[0])
        self.assertEqual(done_bare["routing_info"]["effort_level"], "minimal")
        self.assertEqual(done_bare["routing_info"]["llm_rounds"], 1)
        self.assertGreaterEqual(done_bare["routing_info"]["ttft_ms"], 0)
        self.assertEqual(done_bare["tools_used"], [])

        # 2. Speculative pre-search for [web: on] factual_web streams grounded answer in 1 LLM round & defers previews
        def fake_search_fast(q: str):
            return [
                {
                    "url": "https://corridordigital.com/news",
                    "title": "Corridor News",
                    "snippet": "Latest studio episodes and VFX artists react series updates from 2026.",
                    "domain": "corridordigital.com",
                }
            ]

        def fake_fetch_fast(url: str):
            return {
                "url": url,
                "status": 200,
                "html": "<html><head><title>Corridor News</title></head><body><article><p>Latest studio episodes and VFX artists react series updates.</p></article></body></html>",
            }

        seen_web_payloads: list[dict] = []
        preview_fetch_flags: list[bool] = []
        orig_merge = self.rt.merge_previews_into_sources

        def spy_merge(*args, **kwargs):
            preview_fetch_flags.append(bool(kwargs.get("fetch_missing")))
            return orig_merge(*args, **kwargs)

        def fake_web_gemini(self_harness, url, payload, headers, timeout=20.0):
            seen_web_payloads.append(payload)
            txt = "Recent VFX series updates [1]."
            self_harness._emit_delta(txt)
            return {"candidates": [{"content": {"role": "model", "parts": [{"text": txt}]}}]}

        with mock.patch.object(self.rt.web, "search", side_effect=fake_search_fast), mock.patch.object(
            self.rt.web, "fetch", side_effect=fake_fetch_fast
        ), mock.patch.object(
            self.rt, "merge_previews_into_sources", side_effect=spy_merge
        ), mock.patch.object(swh, "_using_patched_urlopen", return_value=False), mock.patch.object(
            swh.WebSearchSessionHarness, "_stream_gemini_sse", new=fake_web_gemini
        ), mock.patch.object(
            swh.WebSearchSessionHarness, "_json_post", new=fake_web_gemini
        ):
            evs_web = list(
                self.rt.stream_chat(
                    messages=[{"role": "user", "content": "corridor digital latest videos"}],
                    sources=[],
                    web_enabled=True,
                    model_id="gemini:gemini-4-hydrogen (cloud)",
                    conversation_id="conv-web-spec",
                )
            )
        done_web = next(e for e in evs_web if e.get("done"))
        self.assertEqual(len(seen_web_payloads), 1)
        self.assertEqual(done_web["routing_info"]["llm_rounds"], 1)
        self.assertIn("Corridor News", json.dumps(seen_web_payloads[0]))
        self.assertEqual(preview_fetch_flags, [False])

        # 3. Telemetry turn_latency + satz_harness_signals columns + learned effort promotion
        batch = self.rt.telemetry.export_pending_batch(limit=50)
        events_logged = [(e.get("subsystem"), e.get("event_name")) for e in (batch.get("events") or [])]
        self.assertIn(("chat", "turn_latency"), events_logged)
        turn_ev = next(
            e for e in (batch.get("events") or [])
            if e.get("subsystem") == "chat" and e.get("event_name") == "turn_latency"
        )
        metrics = turn_ev.get("metrics") or {}
        self.assertIn("effort_level", metrics)
        self.assertIn("t_total_ms", metrics)
        self.assertNotIn("corridor digital", json.dumps(turn_ev).lower())

        cols = {
            r["name"]
            for r in self.rt.store.db.execute("PRAGMA table_info('satz_harness_signals')").fetchall()
        }
        self.assertTrue({"effort_level", "ttft_ms", "total_ms", "tool_rounds"}.issubset(cols))

        self.rt.record_harness_signal(
            query_type="general_chat",
            prompt="explain it",
            model_id="gemini:gemini-4-hydrogen (cloud)",
            outcome_signal="retry",
            effort_level="minimal",
        )
        self.rt.record_harness_signal(
            query_type="general_chat",
            prompt="explain it",
            model_id="gemini:gemini-4-hydrogen (cloud)",
            outcome_signal="citations_flagged",
            effort_level="minimal",
        )
        # Single retry + 1 noisy regex citations_flagged must NOT ratchet effort_bump prematurely
        pol_pre = self.rt.get_routing_policy()
        self.assertEqual(pol_pre["by_model_query_type"]["gemini:gemini-4-hydrogen (cloud)::general_chat"]["effort_bump"], 0)

        # A second explicit retry promotes (model_id, query_type) effort_bump to +1
        self.rt.record_harness_signal(
            query_type="general_chat",
            prompt="explain it",
            model_id="gemini:gemini-4-hydrogen (cloud)",
            outcome_signal="retry",
            effort_level="minimal",
        )
        pol = self.rt.get_routing_policy()
        rule_gc = pol["by_model_query_type"]["gemini:gemini-4-hydrogen (cloud)::general_chat"]
        self.assertEqual(rule_gc["effort_bump"], 1)
        self.assertEqual(rule_gc["recommended_effort"], "low")
        promoted = self.rt.resolve_chat_route(prompt="corridor digital", selected_model="gemini:gemini-4-hydrogen (cloud)")
        self.assertEqual(promoted["effort_level"], "low")

    def test_v019_post_context_refinement_and_effort_override_in_stream_chat(self) -> None:
        from unittest import mock
        import satz_web_harness as swh

        heavy_txt = ("Detailed technical documentation section covering authentication tokens, rotation windows, and cluster failover procedures. " * 220)
        tab_sources = [
            {
                "id": "tab-heavy",
                "url": "https://docs.example.org/arch",
                "title": "Arch Docs",
                "domain": "docs.example.org",
                "is_open_tab": True,
                "text": heavy_txt,
            },
            {
                "id": "tab-heavy-2",
                "url": "https://docs.example.org/api",
                "title": "API Docs",
                "domain": "docs.example.org",
                "is_open_tab": True,
                "text": "API endpoints overview",
            },
        ]
        # Before context assembly: 2-source tab_qa starts at "low"; after assembling heavy context (>24k chars) -> refined to "medium"!
        # Plus min_effort="high" overrides upward cleanly without touching bare-URL single-turn path.
        seen_efforts: list[str] = []

        def fake_run_gem(self_h, *_a, **kw):
            seen_efforts.append(str(kw.get("effort_level") or ""))
            self_h.thinking_mode_used = "level"
            return "Refined answer."

        with mock.patch.object(self.rt, "_resolve_provider_api_key", return_value=("fake-key", "vault")), mock.patch.object(
            swh.WebSearchSessionHarness,
            "_run_gemini_with_tools",
            new=fake_run_gem,
        ), mock.patch.object(
            self.rt,
            "assemble_chat_context",
            return_value=(
                heavy_txt[:25000],
                ["tab-heavy", "tab-heavy-2"],
                [
                    {"id": "tab-heavy", "url": "https://docs.example.org/arch", "title": "Arch Docs", "domain": "docs.example.org", "text": heavy_txt[:24000]},
                    {"id": "tab-heavy-2", "url": "https://docs.example.org/api", "title": "API Docs", "domain": "docs.example.org", "text": "API docs"},
                ],
            ),
        ):
            evs = list(
                self.rt.stream_chat(
                    [{"role": "user", "content": "summarize these tabs"}],
                    tab_sources,
                    web_enabled=False,
                    model_id="gemini:gemini-4-hydrogen (cloud)",
                    conversation_id="conv-refine",
                )
            )
            done = next(e for e in evs if e.get("done"))
            self.assertEqual(done["routing_info"]["effort_level"], "medium")
            self.assertIn("heavy_context", done["routing_info"].get("effort_factors") or [])

            evs_ov = list(
                self.rt.stream_chat(
                    [{"role": "user", "content": "summarize these tabs"}],
                    tab_sources,
                    web_enabled=False,
                    model_id="gemini:gemini-4-hydrogen (cloud)",
                    conversation_id="conv-refine-ov",
                    min_effort="high",
                )
            )
            done_ov = next(e for e in evs_ov if e.get("done"))
            self.assertEqual(done_ov["routing_info"]["effort_level"], "high")
            self.assertEqual(seen_efforts, ["medium", "high"])


if __name__ == "__main__":
    unittest.main()
