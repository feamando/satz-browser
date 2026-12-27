#!/usr/bin/env python3
"""v0.7.11 Settings chat evals ("check the new functionality through chat").

For every eval prompt of every surface in `satz_tools.settings_surface.SURFACES`, run a real Settings chat turn
through `SatzSidecarRuntime.stream_chat(origin="settings")` with a stub cloud model (mistral-medium, as in the owner's
screenshots) that:
  (a) answers with plain text and no tool calls (worst case: the deterministic fallback must route it), and
  (b) calls the surface's tool itself,
and assert the expected card (or tool) appears, the generic "Existing profiles" list never answers a non-profile-list
question, write tools only run where the surface allows chat writes, and status questions change nothing.
Also covers the gate itself and the v0.46 E4 / E5 regressions (typo device unlock, unlock card for an unlocked
profile, real model in the status header, prompt facts, all-roles updates and the roles claim guard).
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

SIDECAR_DIR = Path(__file__).resolve().parent
ROOT = SIDECAR_DIR.parent
SGS_ROOT = ROOT.parent / "sgs"
for p in (str(SIDECAR_DIR), str(SGS_ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

from satz_models import SatzSidecarRuntime  # noqa: E402
from satz_tools import REGISTRY  # noqa: E402
from satz_tools import settings_surface  # noqa: E402
from satz_tools.claimed_card_guard import apply_roles_claim_guard  # noqa: E402
from satz_tools.fallback import is_device_unlock_intent, is_settings_question, maybe_fallback_settings_cards  # noqa: E402
from satz_tools.settings_models import BULK_ROLE_KEYS  # noqa: E402
from satz_tools.settings_surface import SURFACES, EvalPrompt, SettingsSurface, format_surface_prompt_block  # noqa: E402
from satz_tools.settings_surface_tools import SHORTCUTS, match_shortcuts  # noqa: E402
from satz_web_harness import (  # noqa: E402
    WebSearchSessionHarness,
    build_cloud_web_system_addendum,
    build_local_tool_system_addendum,
)

MISTRAL = "mistral:mistral-medium-3-5 (cloud)"
PIN = "135790"
PLAIN_REPLY = "You can manage that in Settings."
TOOL_REPLY = "Here is what I found."
WRITE_MODES = ("write", "staged_write")

# Arguments a well-behaved model would pass when it calls the surface tool itself.
TOOL_ARGS: dict[str, dict[str, Any]] = {
    "settings_prepare_create_profile": {"profile_name": "Work"},
    "settings_prepare_clear_history": {"range": "day"},
    "settings_switch_language": {"language": "en"},
    "settings_stage_api_key_or_env": {"provider_id": "gemini"},
    "settings_manage_appearance": {"theme": "dark"},
    "settings_manage_app_updates": {"action": "status"},
    "settings_manage_telemetry_and_feedback": {"action": "status"},
    "settings_get_summary": {"section": "drives"},
    "settings_open_section": {"surface": "indexing"},
    "settings_list_shortcuts": {"query": "new note"},
    "news_settings_get_summary": {"focus": "all"},
    "settings_set_model_roles": {"all_roles_model": MISTRAL},
    "settings_list_capabilities": {"domain": "all"},
}


def _snapshot(rt: SatzSidecarRuntime) -> dict[str, Any]:
    from satz_profile_context import get_personalization_prefs

    snap: dict[str, Any] = {
        "lock": rt.passwords.get_autolock_settings(),
        "personalization": {k: v for k, v in get_personalization_prefs(rt).items() if k != "profile_age_days"},
        "app": {k: rt.telemetry.get_app_preferences().get(k) for k in ("ui_theme", "ui_layout", "auto_check_updates", "auto_download_updates")},
        "roles": {k: rt.get_model_management_config()["roles"].get(k) for k in BULK_ROLE_KEYS},
    }
    try:
        snap["history"] = rt.history.get_settings()
    except Exception:
        snap["history"] = None
    return snap


class _EvalBase(unittest.TestCase):
    rt: SatzSidecarRuntime
    temp_dir: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.temp_dir = Path(tempfile.mkdtemp(prefix="satz_test_settings_evals_"))
        cls.rt = SatzSidecarRuntime(
            sgs_root=SGS_ROOT, store_path=cls.temp_dir / "planck_store.sqlite", start_background_workers=False
        )
        cls.rt.mail.pipeline.stop_worker()
        cls.pid = cls.rt.passwords.create_profile("Ada", PIN)["active_profile"]["id"]
        cls.rt._refresh_active_profile_brain()
        cls.rt.history_v1_enabled = True
        with cls.rt.store_lock:
            cls.rt.store.db.execute(
                "INSERT OR REPLACE INTO satz_meta (key, value) VALUES (?, ?)", ("cloud_api_key_mistral", "mistral-test-key")
            )
            cls.rt.store.db.execute(
                "INSERT OR REPLACE INTO satz_meta (key, value) VALUES (?, ?)",
                ("cloud_models_mistral", json.dumps([{"id": MISTRAL, "label": "Mistral Medium 3.5"}])),
            )
            cls.rt.store.db.commit()

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.rt.close()
        except Exception:
            pass
        shutil.rmtree(cls.temp_dir, ignore_errors=True)

    def _ensure(self, setup: str) -> None:
        pw = self.rt.passwords
        if setup == "locked":
            if pw.unlocked:
                pw.lock_profile()
            return
        if not pw.unlocked:
            pw.unlock_profile(self.pid, PIN)
            self.rt._refresh_active_profile_brain()

    def _harness(self, user_msg: str = "") -> WebSearchSessionHarness:
        return WebSearchSessionHarness(
            self.rt,
            combined_sources=[],
            hydrated_sources=[],
            used_source_ids=[],
            cited_web_sources=[],
            source_stats_list=[],
            conversation_id="conv-settings-evals",
            conversation_origin="settings",
            user_msg=user_msg,
        )

    def _turn(self, prompt: str, fake) -> tuple[dict[str, Any], list[str]]:
        with mock.patch("satz_web_harness.stream_cloud_chat", side_effect=fake), mock.patch.object(
            REGISTRY, "dispatch", wraps=REGISTRY.dispatch
        ) as spy:
            evs = list(
                self.rt.stream_chat(
                    [{"role": "user", "content": prompt}],
                    [],
                    model_id=MISTRAL,
                    conversation_id="conv-settings-evals",
                    origin="settings",
                )
            )
        done = [e for e in evs if e.get("done")][-1]
        return done, [str(c.args[0]) for c in spy.call_args_list]

    def _check_turn(self, surf: SettingsSurface, ep: EvalPrompt, done: dict[str, Any], called: list[str], before: dict[str, Any]) -> None:
        kinds = [str(c.get("kind")) for c in done.get("ui_cards") or []]
        text = str(done.get("annotated_text") or "")
        if ep.card:
            self.assertIn(ep.card, kinds, f"{surf.id}: {ep.prompt!r} expected card {ep.card}, got {kinds} / {text[:200]!r}")
        elif ep.tool:
            self.assertIn(ep.tool, called, f"{surf.id}: {ep.prompt!r} expected tool {ep.tool}, called {called}")
        if not (surf.id == "profiles" and ep.tool == "settings_list_profiles"):
            self.assertNotIn("Existing profiles:", text, f"{surf.id}: {ep.prompt!r} answered with the generic profile list")
        if ep.setup != "locked" and surf.id in ("device_unlock", "profile_photo"):
            self.assertNotIn("profile_unlock_card", kinds, f"{surf.id}: {ep.prompt!r} offered an unlock card for the unlocked profile")
        writes = [n for n in called if (REGISTRY.get(n) is not None and REGISTRY.get(n).mode in WRITE_MODES)]
        for w in writes:
            self.assertIn(w, surf.chat_writes, f"{surf.id}: {ep.prompt!r} ran write tool {w}, not allowed for this surface")
        if not surf.chat_writes or is_settings_question(ep.prompt):
            self.assertEqual(_snapshot(self.rt), before, f"{surf.id}: {ep.prompt!r} changed a setting")


class TestSettingsSurfaceMap(unittest.TestCase):
    def test_gate_passes_on_the_current_tree(self) -> None:
        import settings_chat_coverage_check as gate

        self.assertEqual(gate.run(), [])

    def test_gate_fails_when_a_surface_is_dropped(self) -> None:
        import settings_chat_coverage_check as gate

        trimmed = tuple(s for s in SURFACES if s.id != "profile_photo")
        with mock.patch.object(settings_surface, "SURFACES", trimmed):
            errs = gate.run()
        self.assertTrue(any("kb-profile-photo" in e for e in errs), errs)
        self.assertTrue(any("settings_get_profile_photo is not mapped" in e for e in errs), errs)

    def test_gate_fails_on_unknown_tool_unrendered_card_and_missing_eval(self) -> None:
        import settings_chat_coverage_check as gate

        bad = SettingsSurface(
            id="bogus", label="Bogus", settings_path="Settings > Bogus", hint="x", tools=("settings_no_such_tool",),
            cards=("bogus_card",), fallback_intents=(), eval_prompts=(),
        )
        with mock.patch.object(settings_surface, "SURFACES", (*SURFACES, bad)):
            errs = "\n".join(gate.run())
        for needle in ("settings_no_such_tool is not in REGISTRY", "bogus_card is not rendered", "bogus: no fallback intent", "bogus: no eval prompt"):
            self.assertIn(needle, errs)

    def test_every_surface_has_tool_intent_and_eval(self) -> None:
        for s in SURFACES:
            self.assertTrue(s.tools and s.fallback_intents and s.eval_prompts, s.id)

    def test_shortcuts_match_keys_ts_handlers(self) -> None:
        keys_ts = (ROOT / "src" / "keys.ts").read_text(encoding="utf-8")
        import re

        block = re.search(r"export interface ShortcutHandlers \{(.*?)\n\}", keys_ts, re.S)
        assert block is not None
        handlers = set(re.findall(r"^\s*(on[A-Za-z]+)\??\s*:", block.group(1), re.M))
        self.assertEqual(handlers, {r["handler"] for r in SHORTCUTS})
        self.assertEqual([m["id"] for m in match_shortcuts("what's the shortcut for a new note?")], ["new_note"])
        self.assertEqual([m["id"] for m in match_shortcuts("how do I reopen a closed tab")], ["reopen_tab"])
        note = next(r for r in SHORTCUTS if r["id"] == "new_note")
        self.assertEqual((note["mac"], note["win"]), ("Cmd+Option+N", "Ctrl+Alt+N"))

    def test_prompt_block_generated_bounded_and_wired_into_both_prompts(self) -> None:
        full = format_surface_prompt_block()
        compact = format_surface_prompt_block(compact=True)
        self.assertLessEqual(len(full), settings_surface.PROMPT_BLOCK_MAX_CHARS)
        self.assertLessEqual(len(compact), settings_surface.PROMPT_BLOCK_COMPACT_MAX_CHARS)
        for s in SURFACES:
            self.assertIn(f"- {s.label}", full)
            self.assertIn(s.tools[0], compact)
        for fact in settings_surface.PROMPT_FACTS:
            self.assertIn(fact, full)
            self.assertIn(fact, compact)
        cloud = build_cloud_web_system_addendum(False, conversation_origin="settings")
        local = build_local_tool_system_addendum([], allow_web_tools=False, conversation_origin="settings")
        self.assertIn("settings_get_profile_photo", cloud)
        self.assertIn("settings_get_profile_photo", local)
        self.assertIn("creating a new profile does not turn it on", cloud)
        self.assertIn("never invent profile names", local)
        # Bounded: a tiny cap still yields a valid, shorter block.
        self.assertLessEqual(len(format_surface_prompt_block(max_chars=900)), 900)

    def test_capabilities_list_card_kinds_and_surfaces_from_map(self) -> None:
        res = REGISTRY.dispatch("settings_list_capabilities", {}, runtime=mock.MagicMock(), session=None)
        self.assertIn("profile_photo_card", res["ui_card_kinds"])
        self.assertNotIn("api_key_stage_card", res["ui_card_kinds"])
        self.assertIn("profile_photo", {s["id"] for s in res["surfaces"]})

    def test_typo_tolerant_device_unlock_intents(self) -> None:
        for msg in ("add foingerprint to unlock", "enable tuch id please", "set up windows helo", "fingerprnt unlock",
                    "biometrc unlock", "keychain unlok", "I want to set up fingerprint unlock"):
            self.assertTrue(is_device_unlock_intent(msg), msg)
        for msg in ("I touched my profile settings", "create a new profile", "unlock profile Ada", "lock after 5 minutes"):
            self.assertFalse(is_device_unlock_intent(msg), msg)

    def test_question_detection(self) -> None:
        self.assertTrue(is_settings_question("is auto translate on for mail?"))
        self.assertTrue(is_settings_question("are auto updates on"))
        self.assertFalse(is_settings_question("can you turn off auto updates?"))
        self.assertFalse(is_settings_question("turn off auto updates"))


class TestSettingsChatFallbackRouting(_EvalBase):
    """Every eval prompt through the deterministic fallback (no model), as the zero-tool path runs it."""

    def test_every_eval_prompt_routes_to_its_card_or_tool(self) -> None:
        for surf in SURFACES:
            for ep in surf.eval_prompts:
                with self.subTest(surface=surf.id, prompt=ep.prompt):
                    self._ensure(ep.setup)
                    h = self._harness(ep.prompt)
                    with mock.patch.object(REGISTRY, "dispatch", wraps=REGISTRY.dispatch) as spy:
                        cards = maybe_fallback_settings_cards(self.rt, h, user_msg=ep.prompt)
                    called = [str(c.args[0]) for c in spy.call_args_list]
                    kinds = [str(c.get("kind")) for c in cards]
                    if ep.tool:
                        self.assertIn(ep.tool, called)
                    if ep.card:
                        self.assertIn(ep.card, kinds)
                    if not (surf.id == "profiles" and ep.tool == "settings_list_profiles"):
                        self.assertNotIn("Existing profiles:", str(getattr(h, "fallback_reply_text", "") or ""))
        self._ensure("unlocked")


class TestSettingsChatPlainTextModel(_EvalBase):
    """(a) Worst case: the cloud model answers with plain text and calls no tool."""

    def test_every_eval_prompt_plain_text_model(self) -> None:
        def _fake(sess, **kwargs):
            yield {"delta": PLAIN_REPLY}
            yield {"__full_raw": PLAIN_REPLY}

        for surf in SURFACES:
            for ep in surf.eval_prompts:
                with self.subTest(surface=surf.id, prompt=ep.prompt):
                    self._ensure(ep.setup)
                    before = _snapshot(self.rt)
                    done, called = self._turn(ep.prompt, _fake)
                    self._check_turn(surf, ep, done, called, before)
        self._ensure("unlocked")


class TestSettingsChatToolCallingModel(_EvalBase):
    """(b) The model calls the surface tool itself."""

    def test_every_eval_prompt_tool_calling_model(self) -> None:
        for surf in SURFACES:
            for ep in surf.eval_prompts:
                if not ep.tool:
                    continue
                with self.subTest(surface=surf.id, prompt=ep.prompt):
                    self._ensure(ep.setup)
                    before = _snapshot(self.rt)

                    def _fake(sess, _tool=ep.tool, **kwargs):
                        sess._dispatch_tool_call(_tool, dict(TOOL_ARGS.get(_tool, {})))
                        yield {"delta": TOOL_REPLY}
                        yield {"__full_raw": TOOL_REPLY}

                    done, called = self._turn(ep.prompt, _fake)
                    self.assertIn(ep.tool, called)
                    self._check_turn(surf, ep, done, called, before)
        self._ensure("unlocked")


class TestEvalErrorRegressions(_EvalBase):
    """v0.46 E4 / E5 phrasings from the owner's eval export (synthetic text, typos kept)."""

    def setUp(self) -> None:
        self._ensure("unlocked")

    def test_e4_unlock_card_never_offered_for_unlocked_profile(self) -> None:
        def _fake(sess, **kwargs):
            sess._dispatch_tool_call("settings_prepare_unlock_or_switch_profile", {"profile_id": "Ada"})
            sess._dispatch_tool_call("settings_prepare_unlock_or_switch_profile", {"profile_id": "Ada", "use_keychain": True})
            yield {"delta": "Unlock your profile with the card below."}
            yield {"__full_raw": "Unlock your profile with the card below."}

        done, _called = self._turn("add foingerprint to unlock", _fake)
        kinds = [c.get("kind") for c in done.get("ui_cards") or []]
        self.assertNotIn("profile_unlock_card", kinds)
        self.assertEqual(kinds.count("device_unlock_card"), 1, kinds)
        self.assertNotIn("Planck local mode", done.get("annotated_text") or "")

    def test_e4_unlock_card_not_stacked_for_locked_profile(self) -> None:
        self._ensure("locked")
        h = self._harness("unlock profile Ada")
        h._dispatch_tool_call("settings_prepare_unlock_or_switch_profile", {"profile_id": "Ada"})
        h._dispatch_tool_call("settings_prepare_unlock_or_switch_profile", {"profile_id": "Ada"})
        self.assertEqual([c.get("kind") for c in h.ui_cards], ["profile_unlock_card"])
        self._ensure("unlocked")

    def test_e4_status_header_names_the_real_cloud_model(self) -> None:
        def _fake(sess, **kwargs):
            yield {"delta": PLAIN_REPLY}
            yield {"__full_raw": PLAIN_REPLY}

        done, _ = self._turn("help me configure satz", _fake)
        txt = done.get("annotated_text") or ""
        self.assertIn(f"cloud model {MISTRAL}", txt)
        self.assertNotIn("Planck local mode", txt)

    def test_e4_create_profile_uses_no_invented_name(self) -> None:
        h = self._harness("Create a new profile")
        cards = maybe_fallback_settings_cards(self.rt, h, user_msg="Create a new profile")
        self.assertEqual([c["kind"] for c in cards], ["profile_create_card"])
        self.assertNotIn("fingerprint", json.dumps(cards).lower())

    def test_e5_partial_tool_call_for_all_roles_request_updates_every_role(self) -> None:
        def _fake(sess, **kwargs):
            sess._dispatch_tool_call("settings_set_model_roles", {"chat_model": MISTRAL})
            yield {"delta": "Updated."}
            yield {"__full_raw": "Updated."}

        self._turn("use mistral medium for all roles", _fake)
        roles = self.rt.get_model_management_config()["roles"]
        self.assertEqual({k: roles.get(k) for k in BULK_ROLE_KEYS}, {k: MISTRAL for k in BULK_ROLE_KEYS})
        self._reset_roles()

    def test_e5_plain_text_everywhere_request_updates_every_role(self) -> None:
        def _fake(sess, **kwargs):
            yield {"delta": "Done."}
            yield {"__full_raw": "Done."}

        done, called = self._turn("use mistral medium everywhere", _fake)
        self.assertIn("settings_set_model_roles", called)
        roles = self.rt.get_model_management_config()["roles"]
        self.assertEqual({k: roles.get(k) for k in BULK_ROLE_KEYS}, {k: MISTRAL for k in BULK_ROLE_KEYS}, done.get("annotated_text"))
        self._reset_roles()

    def test_e5_false_all_roles_claim_is_corrected(self) -> None:
        claim = "Done. All model roles in Settings are now set to Mistral Medium."

        def _fake(sess, **kwargs):
            sess._dispatch_tool_call("settings_get_model_roles", {})
            yield {"delta": claim}
            yield {"__full_raw": claim}

        self._reset_roles()
        self.rt.update_model_management_config({"role_chat": MISTRAL})
        done, _ = self._turn("make every role mistral medium", _fake)
        txt = done.get("annotated_text") or ""
        self.assertIn("not every model role uses the same model yet", txt)
        self._reset_roles()

    def test_e5_roles_guard_quiet_when_roles_match_or_no_claim(self) -> None:
        h = self._harness("x")
        self.rt.update_model_management_config({f"role_{k}": MISTRAL for k in BULK_ROLE_KEYS})
        self.assertEqual(apply_roles_claim_guard(self.rt, h, reply_text="All model roles are now set to Mistral.")["action"], "none")
        self._reset_roles()
        self.assertEqual(apply_roles_claim_guard(self.rt, h, reply_text="Your chat model is Gemma.")["action"], "none")

    def _reset_roles(self) -> None:
        self.rt.update_model_management_config(
            {"role_chat": "planck3 (web)", "role_web_answer": "planck3 (web)", "role_reader": "planck (reader)",
             "role_news_planner": "planck3 (web)", "role_news_capture": "planck3 (web)",
             "role_news_reader": "planck (reader)", "role_news_analyzer": "template"}
        )

    def test_profile_photo_states_and_no_write_args(self) -> None:
        h = self._harness("add a photo")
        res = h._dispatch_tool_call("settings_get_profile_photo", {"data_url": "data:image/png;base64,AAAA", "show_on_lock_screen": False})
        self.assertTrue(res.get("ok"), res)
        card = h.ui_cards[-1]
        self.assertEqual(card["kind"], "profile_photo_card")
        self.assertFalse(card["data"]["has_photo"])
        self.assertEqual(card["data"]["scroll_target"], "kb-profile-photo")
        self.assertNotIn("data:image", json.dumps(h.ui_cards))
        real = self.rt.passwords.list_profiles

        def _with_photo():
            st = real()
            for p in st.get("profiles") or []:
                p["has_avatar"] = True
                p["avatar_on_lock_screen"] = False
            return st

        with mock.patch.object(self.rt.passwords, "list_profiles", side_effect=_with_photo):
            h2 = self._harness("change my avatar")
            res2 = h2._dispatch_tool_call("settings_get_profile_photo", {})
        self.assertTrue(res2["has_photo"])
        self.assertFalse(res2["show_on_lock_screen"])
        self.assertIn("change or remove", res2["summary_text"])
        no_writes = [t.name for t in REGISTRY.list_tools() if t.mode != "read" and "avatar" in json.dumps(t.parameters).lower()]
        self.assertEqual(no_writes, [])


if __name__ == "__main__":
    unittest.main()
