"""App-wide updates, appearance (theme/layout), telemetry, routing & feedback tools for Settings Chat."""
from __future__ import annotations

import secrets
from typing import Any

from satz_tools.registry import satz_tool
from satz_tools.settings_staging import create_confirm_gate


def _get_app_prefs(runtime: Any) -> dict[str, Any]:
    tel = getattr(runtime, "telemetry", None)
    if tel is not None and hasattr(tel, "get_app_preferences"):
        return dict(tel.get_app_preferences() or {})
    return {
        "auto_check_updates": True,
        "auto_download_updates": True,
        "ui_theme": "system",
        "ui_layout": "floating",
        "app_version": "",
    }


@satz_tool(
    name="settings_manage_app_updates",
    domain="settings",
    mode="write",
    mcp_safe=True,
    description=(
        "Inspect or control Satz app updates, including automatic update checking, background update downloads, "
        "checking for updates now, or prompting to install/restart. Applies across all profiles."
    ),
    parameters={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["status", "configure", "check", "install"],
                "description": (
                    "'status' shows current update settings and controls; "
                    "'configure' toggles auto_check_updates and/or auto_download_updates; "
                    "'check' runs an immediate update check in the app UI; "
                    "'install' starts downloading/installing if an update is available."
                ),
            },
            "auto_check_updates": {
                "type": "boolean",
                "description": "Enable or disable automatic startup and periodic background update checks.",
            },
            "auto_download_updates": {
                "type": "boolean",
                "description": "Enable or disable downloading discovered updates automatically in the background.",
            },
        },
        "required": [],
    },
)
def settings_manage_app_updates(
    runtime: Any,
    session: Any = None,
    action: str = "status",
    auto_check_updates: bool | None = None,
    auto_download_updates: bool | None = None,
) -> dict[str, Any]:
    act = (action or "status").strip().lower()
    if act not in {"status", "configure", "check", "install"}:
        act = "status"

    patch: dict[str, Any] = {}
    if auto_check_updates is not None:
        patch["auto_check_updates"] = bool(auto_check_updates)
    if auto_download_updates is not None:
        patch["auto_download_updates"] = bool(auto_download_updates)

    has_pref_change = bool(patch)
    if has_pref_change and act == "status":
        act = "configure"

    tel = getattr(runtime, "telemetry", None)
    if patch and tel is not None and hasattr(tel, "update_app_preferences"):
        prefs = tel.update_app_preferences(patch)
    else:
        prefs = _get_app_prefs(runtime)
        if patch:
            prefs = {**prefs, **patch}

    auto_chk = bool(prefs.get("auto_check_updates", True))
    auto_dl = bool(prefs.get("auto_download_updates", True))
    ver = str(prefs.get("app_version") or "")

    card = {
        "id": f"card_{secrets.token_hex(4)}",
        "kind": "app_updates_card",
        "title": "App updates",
        "subtitle": (
            f"Auto-check: {'on' if auto_chk else 'off'} · Background download: {'on' if auto_dl else 'off'}"
            + (f" · v{ver}" if ver else "")
        ),
        "data": {
            "requested_action": act,
            "apply_prefs": has_pref_change,
            "auto_check_updates": auto_chk,
            "auto_download_updates": auto_dl,
            "app_version": ver,
        },
    }
    return {
        "model_payload": {
            "ok": True,
            "action": act,
            "auto_check_updates": auto_chk,
            "auto_download_updates": auto_dl,
            "app_version": ver,
            "ui_card_emitted": "app_updates_card",
            "instruction": (
                "An interactive App Updates card is rendered below. Requested preference updates or checks are synced directly with the Satz updater."
            ),
        },
        "ui_cards": [card],
    }


@satz_tool(
    name="settings_manage_appearance",
    domain="settings",
    mode="write",
    mcp_safe=True,
    description=(
        "Inspect or change app-wide Satz appearance settings (shared across profiles): "
        "theme ('system', 'light', 'dark') and workspace layout ('floating', 'flush')."
    ),
    parameters={
        "type": "object",
        "properties": {
            "theme": {
                "type": "string",
                "enum": ["system", "light", "dark"],
                "description": "Color theme preference.",
            },
            "layout": {
                "type": "string",
                "enum": ["floating", "flush"],
                "description": "Workspace panel chrome style.",
            },
        },
        "required": [],
    },
)
def settings_manage_appearance(
    runtime: Any,
    session: Any = None,
    theme: str | None = None,
    layout: str | None = None,
) -> dict[str, Any]:
    patch: dict[str, Any] = {}
    if theme is not None and str(theme).strip():
        patch["ui_theme"] = str(theme).strip().lower()
    if layout is not None and str(layout).strip():
        patch["ui_layout"] = str(layout).strip().lower()

    tel = getattr(runtime, "telemetry", None)
    try:
        if patch and tel is not None and hasattr(tel, "update_app_preferences"):
            prefs = tel.update_app_preferences(patch)
        else:
            prefs = _get_app_prefs(runtime)
    except ValueError as ve:
        return {"model_payload": {"ok": False, "error": str(ve)}}

    eff_theme = str(prefs.get("ui_theme") or "system")
    eff_layout = str(prefs.get("ui_layout") or "floating")
    card = {
        "id": f"card_{secrets.token_hex(4)}",
        "kind": "appearance_card",
        "title": "Appearance & layout",
        "subtitle": f"Theme: {eff_theme} · Layout: {eff_layout}",
        "data": {
            "theme": eff_theme,
            "layout": eff_layout,
            "apply_theme": "ui_theme" in patch,
            "apply_layout": "ui_layout" in patch,
        },
    }
    return {
        "model_payload": {
            "ok": True,
            "theme": eff_theme,
            "layout": eff_layout,
            "ui_card_emitted": "appearance_card",
        },
        "ui_cards": [card],
    }


@satz_tool(
    name="settings_manage_telemetry_and_feedback",
    domain="settings",
    mode="staged_write",
    mcp_safe=False,
    description=(
        "Inspect local analytics/telemetry, configure opt-in hosted telemetry sync, flush telemetry batches, "
        "open the Bug Report / Feature Request / Support feedback dialog, inspect adaptive routing policy, "
        "or prepare a confirmation gate to reset learned routing signals."
    ),
    parameters={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["status", "configure_sync", "flush_sync", "open_feedback", "routing_status", "reset_routing"],
                "description": "Operation to perform.",
            },
            "hosted_sync_enabled": {
                "type": "boolean",
                "description": "Turn opt-in hosted telemetry sync on or off (for configure_sync).",
            },
            "hosted_endpoint": {
                "type": "string",
                "description": "HTTPS collector endpoint URL when enabling hosted telemetry sync.",
            },
            "feedback_kind": {
                "type": "string",
                "enum": ["bug", "feature", "support"],
                "description": "Pre-selected feedback category when opening the feedback popup.",
            },
            "feedback_subject": {
                "type": "string",
                "description": "Optional short prefilled title for the bug report or feature request.",
            },
            "query_type": {
                "type": "string",
                "description": "Optional specific routing query_type to reset (empty clears all learned routing rules).",
            },
        },
        "required": [],
    },
)
def settings_manage_telemetry_and_feedback(
    runtime: Any,
    session: Any = None,
    action: str = "status",
    hosted_sync_enabled: bool | None = None,
    hosted_endpoint: str = "",
    feedback_kind: str = "bug",
    feedback_subject: str = "",
    query_type: str = "",
) -> dict[str, Any]:
    act = (action or "status").strip().lower()
    if act not in {"status", "configure_sync", "flush_sync", "open_feedback", "routing_status", "reset_routing"}:
        act = "status"

    if act == "reset_routing":
        qt = (query_type or "").strip()
        tok = create_confirm_gate(
            runtime,
            action_type="reset_routing_telemetry",
            summary=f"Reset adaptive routing telemetry ({qt or 'all query types'})",
            params={"query_type": qt},
        )
        card = {
            "id": f"card_{secrets.token_hex(4)}",
            "kind": "confirm_gate_card",
            "title": "Confirm routing telemetry reset",
            "subtitle": (
                f"Clear learned escalation and routing signals for '{qt}'."
                if qt
                else "Clear all learned adaptive routing rules and signal counts."
            ),
            "confirm_token": tok,
            "data": {
                "action_type": "reset_routing_telemetry",
                "danger": True,
                "requires_pin": False,
                "query_type": qt,
            },
        }
        return {
            "model_payload": {
                "ok": True,
                "confirm_required": True,
                "ui_card_emitted": "confirm_gate_card",
            },
            "ui_cards": [card],
        }

    tel = getattr(runtime, "telemetry", None)
    sync_note = ""
    if act == "configure_sync" and tel is not None:
        enabled = bool(hosted_sync_enabled) if hosted_sync_enabled is not None else False
        ep = str(hosted_endpoint or "").strip()
        if not ep and not enabled:
            ep = ""
        elif not ep and enabled:
            cur_meta = tel.get_instance_meta()
            ep = str(cur_meta.get("hosted_endpoint") or "").strip()
        try:
            tel.set_hosted_sync(enabled=enabled, endpoint=ep)
            sync_note = f"Hosted telemetry sync {'enabled' if enabled else 'disabled'}."
        except ValueError as ve:
            return {"model_payload": {"ok": False, "error": str(ve)}}
    elif act == "flush_sync" and tel is not None:
        fl = tel.flush_hosted_sync()
        if not fl.get("ok"):
            return {"model_payload": {"ok": False, "error": str(fl.get("error") or "Hosted telemetry sync failed.")}}
        sync_note = f"Uploaded {int(fl.get('uploaded') or 0)} telemetry event(s)."

    sum_res = tel.get_summary() if tel is not None else {}
    totals = sum_res.get("totals") or {}
    inst = sum_res.get("instance") or {}
    policy = runtime.get_routing_policy() if hasattr(runtime, "get_routing_policy") else {}
    fb_kind = (feedback_kind or "bug").strip().lower()
    if fb_kind not in {"bug", "feature", "support"}:
        fb_kind = "bug"

    from satz_telemetry import get_feedback_email

    card = {
        "id": f"card_{secrets.token_hex(4)}",
        "kind": "telemetry_feedback_card",
        "title": "Telemetry, Routing & Feedback",
        "subtitle": sync_note
        or f"{int(totals.get('total_events') or 0)} events · {int(totals.get('error_events') or 0)} errors · {int(policy.get('total_signals') or 0)} routing signals",
        "data": {
            "total_events": int(totals.get("total_events") or 0),
            "error_events": int(totals.get("error_events") or 0),
            "unexported_events": int(totals.get("unexported_events") or 0),
            "hosted_sync_enabled": bool(inst.get("hosted_sync_enabled")),
            "hosted_endpoint": str(inst.get("hosted_endpoint") or ""),
            "routing_signals": int(policy.get("total_signals") or 0),
            "routing_rules_count": len(policy.get("rules") or []),
            "feedback_email": get_feedback_email(),
            "open_feedback": act == "open_feedback",
            "feedback_kind": fb_kind,
            "feedback_subject": str(feedback_subject or "").strip(),
        },
    }
    return {
        "model_payload": {
            "ok": True,
            "action": act,
            "note": sync_note,
            "telemetry": {
                "total_events": int(totals.get("total_events") or 0),
                "error_events": int(totals.get("error_events") or 0),
                "unexported_events": int(totals.get("unexported_events") or 0),
                "hosted_sync_enabled": bool(inst.get("hosted_sync_enabled")),
            },
            "routing": {
                "total_signals": int(policy.get("total_signals") or 0),
                "rules_count": len(policy.get("rules") or []),
            },
            "feedback_email": get_feedback_email(),
            "ui_card_emitted": "telemetry_feedback_card",
        },
        "ui_cards": [card],
    }
