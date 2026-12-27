"""Declarative Notifications Settings & Site Permission tools for Settings Chat (never exposes notification content)."""
from __future__ import annotations

import secrets
from typing import Any
from urllib.parse import urlparse

from satz_tools.registry import satz_tool
from satz_tools.settings_staging import create_confirm_gate

_ALLOWED_SETTINGS_KEYS: tuple[str, ...] = (
    "master_enabled",
    "banners_enabled",
    "os_enabled",
    "badge_enabled",
    "dnd_enabled",
    "dnd_until",
    "dnd_schedule_enabled",
    "dnd_schedule_start",
    "dnd_schedule_end",
    "mail_enabled",
    "mail_include_subject",
    "system_enabled",
    "retention_days",
)


def normalize_notif_origin(raw: str) -> str | None:
    s = str(raw or "").strip()
    if not s or len(s) > 512 or any(ord(c) < 32 for c in s):
        return None
    if "://" not in s and "/" not in s and not any(ch.isspace() for ch in s):
        s = f"https://{s}"
    try:
        parsed = urlparse(s)
    except Exception:
        return None
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host or any(ch.isspace() for ch in host):
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    if scheme == "https":
        if port == 443:
            port = None
    elif scheme == "http" and host in {"localhost", "127.0.0.1", "::1"}:
        if port == 80:
            port = None
    else:
        return None
    fmt_host = f"[{host}]" if ":" in host and not host.startswith("[") else host
    return f"{scheme}://{fmt_host}:{port}" if port else f"{scheme}://{fmt_host}"


def get_notif_test_store(runtime: Any) -> dict[str, Any]:
    store = getattr(runtime, "_notif_test_store", None)
    if not isinstance(store, dict):
        store = {
            "settings": {
                "master_enabled": True,
                "banners_enabled": True,
                "os_enabled": True,
                "badge_enabled": True,
                "dnd_enabled": False,
                "dnd_until": None,
                "dnd_schedule_enabled": False,
                "dnd_schedule_start": "22:00",
                "dnd_schedule_end": "08:00",
                "mail_enabled": True,
                "mail_include_subject": True,
                "system_enabled": True,
                "retention_days": 30,
            },
            "site_permissions": [],
        }
        runtime._notif_test_store = store
    return store


def sanitize_notif_settings_payload(raw: dict[str, Any] | None) -> dict[str, Any]:
    raw_settings = (raw or {}).get("settings") if isinstance(raw, dict) else {}
    if not isinstance(raw_settings, dict):
        raw_settings = {}
    safe_settings = {k: raw_settings.get(k) for k in _ALLOWED_SETTINGS_KEYS if k in raw_settings}
    raw_perms = (raw or {}).get("site_permissions") if isinstance(raw, dict) else []
    safe_perms: list[dict[str, str]] = []
    if isinstance(raw_perms, list):
        for entry in raw_perms:
            if not isinstance(entry, dict):
                continue
            orig = normalize_notif_origin(str(entry.get("origin") or ""))
            st = str(entry.get("state") or "").strip().lower()
            if orig and st in {"allow", "block"}:
                safe_perms.append({"origin": orig, "state": st})
    return {
        "settings": safe_settings,
        "site_permissions": safe_perms,
    }


@satz_tool(
    name="settings_get_notification_settings",
    domain="settings",
    mode="read",
    mcp_safe=True,
    description=(
        "Read Satz notification preferences (banners, OS notifications, Do Not Disturb, mail/system toggles, "
        "retention days) and site notification permissions (allow/block per origin). Notification message content is never exposed."
    ),
    parameters={
        "type": "object",
        "properties": {
            "origin_filter": {
                "type": "string",
                "description": "Optional substring filter for site origins in the permission list.",
            }
        },
        "required": [],
    },
)
def settings_get_notification_settings(
    runtime: Any,
    session: Any = None,
    origin_filter: str = "",
) -> dict[str, Any]:
    res = (
        runtime.call_webview_bridge("GET", "/notifications/settings")
        if hasattr(runtime, "call_webview_bridge")
        else {"ok": False, "unavailable": True}
    )
    if res.get("unavailable"):
        res = {"ok": True, **get_notif_test_store(runtime)}
    elif not res.get("ok"):
        return {
            "model_payload": {
                "ok": False,
                "error": str(res.get("error") or "Notification settings are unavailable right now."),
            }
        }

    sanitized = sanitize_notif_settings_payload(res)
    flt = str(origin_filter or "").strip().lower()
    perms = sanitized["site_permissions"]
    if flt:
        perms = [p for p in perms if flt in p["origin"].lower()]

    s = sanitized["settings"]
    allowed_n = sum(1 for p in perms if p["state"] == "allow")
    blocked_n = sum(1 for p in perms if p["state"] == "block")
    sub = (
        f"Master: {'on' if s.get('master_enabled', True) else 'off'} · "
        f"DND: {'on' if s.get('dnd_enabled') else 'off'} · "
        f"{allowed_n} allowed, {blocked_n} blocked"
    )
    card = {
        "id": f"card_{secrets.token_hex(4)}",
        "kind": "settings_status_card",
        "title": "Notification settings",
        "subtitle": sub,
        "data": {
            "section": "notifications",
            "scroll_target": "kb-notif-master",
            "settings": s,
            "site_permissions": perms,
        },
    }
    return {
        "model_payload": {
            "ok": True,
            "settings": s,
            "site_permissions": perms,
            "ui_card_emitted": "settings_status_card",
        },
        "ui_cards": [card],
    }


@satz_tool(
    name="settings_prepare_set_site_notification_permission",
    domain="settings",
    mode="confirm_gate",
    mcp_safe=False,
    description=(
        "Stage a change to a website's notification permission (allow, block, or ask) for explicit user "
        "confirmation via a single-use confirm_gate card. Only HTTPS and localhost origins are valid."
    ),
    parameters={
        "type": "object",
        "properties": {
            "origin": {
                "type": "string",
                "description": "Website origin (HTTPS or http://localhost / http://127.0.0.1).",
            },
            "state": {
                "type": "string",
                "enum": ["allow", "block", "ask"],
                "description": "Target notification permission state.",
            },
        },
        "required": ["origin", "state"],
    },
)
def settings_prepare_set_site_notification_permission(
    runtime: Any,
    session: Any = None,
    origin: str = "",
    state: str = "ask",
) -> dict[str, Any]:
    norm_origin = normalize_notif_origin(origin)
    if not norm_origin:
        return {
            "model_payload": {
                "ok": False,
                "error": "Provide a valid https:// or localhost origin for notification permissions.",
            }
        }
    clean_state = str(state or "").strip().lower()
    if clean_state not in {"allow", "block", "ask"}:
        return {
            "model_payload": {
                "ok": False,
                "error": "state must be 'allow', 'block', or 'ask'.",
            }
        }

    summary = f"Set notifications permission for {norm_origin} to '{clean_state}'"
    tok = create_confirm_gate(
        runtime,
        action_type="set_site_notification_permission",
        summary=summary,
        params={
            "origin": norm_origin,
            "state": clean_state,
        },
    )
    card = {
        "id": f"card_{secrets.token_hex(4)}",
        "kind": "confirm_gate_card",
        "title": "Confirm site notification permission",
        "subtitle": summary,
        "confirm_token": tok,
        "danger": clean_state == "allow",
        "data": {
            "action_type": "set_site_notification_permission",
            "origin": norm_origin,
            "state": clean_state,
        },
    }
    return {
        "model_payload": {
            "ok": True,
            "origin": norm_origin,
            "state": clean_state,
            "confirm_required": True,
            "ui_card_emitted": "confirm_gate_card",
        },
        "ui_cards": [card],
    }
