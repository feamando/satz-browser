"""Declarative Passwords & Logins tools for Settings Chat (secrets never enter LLM context)."""
from __future__ import annotations

import secrets
from typing import Any

from satz_tools.registry import satz_tool
from satz_tools.settings_staging import create_confirm_gate, get_staged_file_entry


def _is_cloud_session(session: Any) -> bool:
    if session is None:
        return False
    if bool(getattr(session, "is_cloud_session", False)):
        return True
    mid = str(getattr(session, "active_model_id", "") or "").lower()
    return "(cloud)" in mid or mid.startswith(("gemini:", "anthropic:", "openai:", "mistral:"))


def _mask_username_for_cloud(username: str) -> str:
    raw = str(username or "").strip()
    if not raw:
        return ""
    if "@" in raw:
        local, dom = raw.split("@", 1)
        head = local[0] if local else "*"
        return f"{head}***@{dom}"
    return f"{raw[0]}***"


@satz_tool(
    name="settings_list_logins",
    domain="settings",
    mode="read",
    mcp_safe=True,
    description=(
        "List or search saved website login metadata (title, origins, masked username on cloud turns, "
        "usage count, never_save sites). Password secrets and password history are never returned."
    ),
    parameters={
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "Optional search string filtering by title, website host, or username.",
            },
            "origin": {
                "type": "string",
                "description": "Optional origin or hostname filter (e.g. https://github.com).",
            },
            "sort": {
                "type": "string",
                "enum": ["recent", "alpha", "most_used"],
                "description": "Sort order for matched login metadata.",
            },
        },
        "required": [],
    },
)
def settings_list_logins(
    runtime: Any,
    session: Any = None,
    query: str = "",
    origin: str = "",
    sort: str = "recent",
) -> dict[str, Any]:
    if not getattr(runtime.passwords, "unlocked", False):
        return {
            "model_payload": {
                "ok": True,
                "unlocked": False,
                "count": 0,
                "logins": [],
                "never_save": [],
                "instruction": "Profile vault is locked. Ask the user to unlock their profile to inspect website logins.",
            }
        }

    res = runtime.passwords.list_logins(
        query=str(query or ""),
        origin=str(origin or ""),
        sort=str(sort or "recent"),
    )
    cloud = _is_cloud_session(session)
    safe_logins: list[dict[str, Any]] = []
    for item in res.get("logins") or []:
        uname = str(item.get("username") or "")
        safe_item: dict[str, Any] = {
            "id": str(item.get("id") or ""),
            "title": str(item.get("title") or ""),
            "origins": list(item.get("origins") or []),
            "etld1": str(item.get("etld1") or ""),
            "username": _mask_username_for_cloud(uname) if cloud else uname,
            "username_masked": bool(cloud and uname),
            "has_notes": bool(item.get("notes")),
            "created_at": int(item.get("created_at") or 0),
            "updated_at": int(item.get("updated_at") or 0),
            "last_used_at": int(item.get("last_used_at") or 0),
            "times_used": int(item.get("times_used") or 0),
            "history_count": int(item.get("history_count") or 0),
            "needs_review": bool(item.get("needs_review")),
        }
        if not cloud:
            safe_item["notes"] = str(item.get("notes") or "")
        safe_logins.append(safe_item)

    return {
        "model_payload": {
            "ok": True,
            "unlocked": True,
            "cloud_masked": cloud,
            "count": len(safe_logins),
            "logins": safe_logins,
            "never_save": list(res.get("never_save") or []),
        }
    }


@satz_tool(
    name="settings_open_passwords_lane",
    domain="settings",
    mode="ui_prompt",
    mcp_safe=False,
    description=(
        "Open the manual Passwords manager tab so the user can view, reveal, copy, generate, "
        "import, or export website logins directly in encrypted local UI."
    ),
    parameters={
        "type": "object",
        "properties": {
            "mode": {
                "type": "string",
                "enum": ["view", "add", "import", "export", "never_save"],
                "description": "Optional initial view inside the Passwords tab.",
            },
            "query": {
                "type": "string",
                "description": "Optional search filter to prefill in the Passwords manager.",
            },
        },
        "required": [],
    },
)
def settings_open_passwords_lane(
    runtime: Any,
    session: Any = None,
    mode: str = "view",
    query: str = "",
) -> dict[str, Any]:
    clean_mode = (mode or "view").strip().lower()
    if clean_mode not in {"view", "add", "import", "export", "never_save"}:
        clean_mode = "view"
    clean_q = (query or "").strip()[:120]
    card = {
        "id": f"card_{secrets.token_hex(4)}",
        "kind": "settings_status_card",
        "title": "Opening Passwords manager",
        "subtitle": (
            f"Switched to Passwords ({clean_mode})"
            if clean_q == ""
            else f"Switched to Passwords ({clean_mode}) filtered by '{clean_q}'"
        ),
        "data": {
            "open_passwords_lane": True,
            "mode": clean_mode,
            "query": clean_q,
            "unlocked": bool(getattr(runtime.passwords, "unlocked", False)),
        },
    }
    return {
        "model_payload": {
            "ok": True,
            "opened_lane": "passwords",
            "mode": clean_mode,
            "ui_card_emitted": "settings_status_card",
        },
        "ui_cards": [card],
    }


@satz_tool(
    name="settings_prepare_delete_login",
    domain="settings",
    mode="confirm_gate",
    mcp_safe=False,
    description=(
        "Prepare a single-use confirmation card to move a saved website login into tombstoned deletion. "
        "Does not delete until the user explicitly confirms in UI."
    ),
    parameters={
        "type": "object",
        "properties": {
            "login_id": {
                "type": "string",
                "description": "Exact identifier of the saved login entry to remove.",
            }
        },
        "required": ["login_id"],
    },
)
def settings_prepare_delete_login(
    runtime: Any,
    session: Any = None,
    login_id: str = "",
) -> dict[str, Any]:
    if not getattr(runtime.passwords, "unlocked", False):
        return {"model_payload": {"ok": False, "error": "Unlock an active profile before deleting saved logins."}}
    lid = (login_id or "").strip()
    try:
        entry = runtime.passwords.get_login_metadata(lid)
    except (KeyError, PermissionError, ValueError) as exc:
        return {"model_payload": {"ok": False, "error": str(exc)}}
    title = str(entry.get("title") or lid)
    primary_origin = str((entry.get("origins") or [""])[0] or entry.get("etld1") or "")
    tok = create_confirm_gate(
        runtime,
        action_type="delete_login",
        summary=f"Delete saved login '{title}' ({primary_origin})",
        params={"login_id": lid, "title": title, "origin": primary_origin},
    )
    card = {
        "id": f"card_{secrets.token_hex(4)}",
        "kind": "confirm_gate_card",
        "title": f"Delete login: {title}",
        "subtitle": f"Remove saved credentials for {primary_origin or title}.",
        "confirm_token": tok,
        "data": {
            "action_type": "delete_login",
            "login_id": lid,
            "danger": True,
            "requires_pin": False,
        },
    }
    return {
        "model_payload": {
            "ok": True,
            "login_id": lid,
            "confirm_required": True,
            "ui_card_emitted": "confirm_gate_card",
        },
        "ui_cards": [card],
    }


@satz_tool(
    name="settings_prepare_update_login",
    domain="settings",
    mode="confirm_gate",
    mcp_safe=False,
    description=(
        "Prepare a confirmation card to update non-secret metadata on a saved website login "
        "(title, origins, username, or notes). Password values cannot be modified from chat."
    ),
    parameters={
        "type": "object",
        "properties": {
            "login_id": {
                "type": "string",
                "description": "Exact identifier of the saved login to update.",
            },
            "title": {
                "type": "string",
                "description": "Optional updated display title.",
            },
            "origins": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Optional updated list of allowed origin URLs or hostnames.",
            },
            "username": {
                "type": "string",
                "description": "Optional updated username or email.",
            },
            "notes": {
                "type": "string",
                "description": "Optional updated non-secret note.",
            },
        },
        "required": ["login_id"],
    },
)
def settings_prepare_update_login(
    runtime: Any,
    session: Any = None,
    login_id: str = "",
    title: str | None = None,
    origins: list[str] | None = None,
    username: str | None = None,
    notes: str | None = None,
) -> dict[str, Any]:
    if not getattr(runtime.passwords, "unlocked", False):
        return {"model_payload": {"ok": False, "error": "Unlock an active profile before updating login metadata."}}
    lid = (login_id or "").strip()
    try:
        existing_meta = runtime.passwords.get_login_metadata(lid)
    except (KeyError, PermissionError, ValueError) as exc:
        return {"model_payload": {"ok": False, "error": str(exc)}}

    patch: dict[str, Any] = {"login_id": lid}
    changes: list[str] = []
    if title is not None:
        patch["title"] = str(title).strip()[:120]
        changes.append("title")
    if origins is not None:
        patch["origins"] = [str(o).strip() for o in origins if str(o).strip()][:20]
        changes.append("origins")
    if username is not None:
        patch["username"] = str(username).strip()[:160]
        changes.append("username")
    if notes is not None:
        patch["notes"] = str(notes)[:1000]
        changes.append("notes")

    if not changes:
        return {"model_payload": {"ok": False, "error": "Provide at least one metadata field (title, origins, username, or notes) to update."}}

    old_origins = [str(o).strip() for o in (existing_meta.get("origins") or []) if str(o).strip()]
    changing_origins = origins is not None
    new_origins = list(patch.get("origins") or []) if changing_origins else list(old_origins)
    old_orig_disp = ", ".join(old_origins[:6]) or "(none)"
    new_orig_disp = ", ".join(new_origins[:6]) or "(none)"

    cur_title = str(existing_meta.get("title") or lid)
    summary = (
        f"Update allowed origins for '{cur_title}' ({old_orig_disp} -> {new_orig_disp})"
        if changing_origins
        else f"Update {', '.join(changes)} for saved login '{cur_title}'"
    )
    patch["requires_pin"] = changing_origins
    tok = create_confirm_gate(
        runtime,
        action_type="update_login_metadata",
        summary=summary,
        params=patch,
    )
    previews: dict[str, str] = {
        "Old origins": old_orig_disp[:120],
        "New origins": new_orig_disp[:120],
    }
    if "title" in patch:
        previews["Title"] = str(patch["title"])[:80]
    if "username" in patch:
        previews["Username"] = str(patch["username"])[:80]
    card = {
        "id": f"card_{secrets.token_hex(4)}",
        "kind": "confirm_gate_card",
        "title": f"Update login origins: {cur_title}" if changing_origins else f"Update login metadata: {cur_title}",
        "subtitle": (
            f"Enter your 6-digit PIN to change allowed origins ({old_orig_disp} -> {new_orig_disp})."
            if changing_origins
            else summary
        ),
        "confirm_token": tok,
        "data": {
            "action_type": "update_login_metadata",
            "login_id": lid,
            "fields": changes,
            "old_origins": old_origins,
            "new_origins": new_origins,
            "masked_previews": previews,
            "danger": bool(changing_origins),
            "requires_pin": bool(changing_origins),
        },
    }
    return {
        "model_payload": {
            "ok": True,
            "login_id": lid,
            "fields": changes,
            "confirm_required": True,
            "ui_card_emitted": "confirm_gate_card",
        },
        "ui_cards": [card],
    }


@satz_tool(
    name="settings_prepare_never_save",
    domain="settings",
    mode="confirm_gate",
    mcp_safe=False,
    description=(
        "Prepare a confirmation card to add or remove a website origin from the Never-Save suppression list."
    ),
    parameters={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["add", "remove"],
                "description": "Whether to suppress prompts ('add') or re-enable prompts ('remove').",
            },
            "origin": {
                "type": "string",
                "description": "Website origin URL or host (e.g. https://bank.example).",
            },
        },
        "required": ["action", "origin"],
    },
)
def settings_prepare_never_save(
    runtime: Any,
    session: Any = None,
    action: str = "add",
    origin: str = "",
) -> dict[str, Any]:
    if not getattr(runtime.passwords, "unlocked", False):
        return {"model_payload": {"ok": False, "error": "Unlock an active profile before changing Never-Save origins."}}
    act = (action or "add").strip().lower()
    if act not in {"add", "remove"}:
        return {"model_payload": {"ok": False, "error": "action must be 'add' or 'remove'."}}
    orig = (origin or "").strip()[:240]
    if not orig:
        return {"model_payload": {"ok": False, "error": "Provide a valid website origin or hostname."}}

    summary = (
        f"Never ask to save passwords for {orig}"
        if act == "add"
        else f"Allow save password prompts again for {orig}"
    )
    tok = create_confirm_gate(
        runtime,
        action_type="never_save_login",
        summary=summary,
        params={"action": act, "origin": orig},
    )
    card = {
        "id": f"card_{secrets.token_hex(4)}",
        "kind": "confirm_gate_card",
        "title": "Never-save list update" if act == "add" else "Remove from Never-save list",
        "subtitle": summary,
        "confirm_token": tok,
        "data": {
            "action_type": "never_save_login",
            "action": act,
            "origin": orig,
            "danger": False,
            "requires_pin": False,
        },
    }
    return {
        "model_payload": {
            "ok": True,
            "action": act,
            "origin": orig,
            "confirm_required": True,
            "ui_card_emitted": "confirm_gate_card",
        },
        "ui_cards": [card],
    }


@satz_tool(
    name="settings_prepare_import_passwords",
    domain="settings",
    mode="confirm_gate",
    mcp_safe=False,
    description=(
        "Preview a staged CSV password export using its staging_id handle and emit a confirmation card "
        "(or open the Passwords CSV importer UI if no staging_id was attached). Never exposes passwords."
    ),
    parameters={
        "type": "object",
        "properties": {
            "staging_id": {
                "type": "string",
                "description": "Optional staged file handle from an attached CSV export (e.g. stg_a1b2c3d4).",
            },
            "conflict_policy": {
                "type": "string",
                "enum": ["skip", "overwrite", "keep_both"],
                "description": "How conflicting site+username rows are handled upon confirmation.",
            },
        },
        "required": [],
    },
)
def settings_prepare_import_passwords(
    runtime: Any,
    session: Any = None,
    staging_id: str = "",
    conflict_policy: str = "skip",
) -> dict[str, Any]:
    if not getattr(runtime.passwords, "unlocked", False):
        return {"model_payload": {"ok": False, "error": "Unlock an active profile before importing passwords."}}

    sid = (staging_id or "").strip()
    policy = (conflict_policy or "skip").strip().lower()
    if policy not in {"skip", "overwrite", "keep_both"}:
        policy = "skip"

    if not sid:
        card = {
            "id": f"card_{secrets.token_hex(4)}",
            "kind": "settings_status_card",
            "title": "Import passwords from CSV",
            "subtitle": "Open the Passwords manager CSV importer to choose Chrome, Firefox, Safari, Bitwarden, or 1Password files.",
            "data": {
                "open_passwords_lane": True,
                "mode": "import",
                "unlocked": True,
            },
        }
        return {
            "model_payload": {
                "ok": True,
                "opened_lane": "passwords",
                "mode": "import",
                "ui_card_emitted": "settings_status_card",
            },
            "ui_cards": [card],
        }

    entry = get_staged_file_entry(runtime, sid, include_raw=True)
    if not entry:
        return {"model_payload": {"ok": False, "error": f"Staged file '{sid}' not found or expired."}}

    prev = runtime.passwords.preview_password_csv_import(csv_text=str(entry.get("raw_text") or ""))
    if not prev.get("ok"):
        return {"model_payload": {"ok": False, "error": str(prev.get("error") or "CSV could not be parsed.")}}

    counts = prev.get("counts") or {}
    fmt = str(prev.get("format") or "csv")
    pid = str(prev.get("preview_id") or "")
    summary = (
        f"Import {int(counts.get('new') or 0)} new and {int(counts.get('conflicts') or 0)} conflicting "
        f"logins ({fmt}, policy={policy})"
    )
    tok = create_confirm_gate(
        runtime,
        action_type="commit_password_csv_import",
        summary=summary,
        params={
            "preview_id": pid,
            "staging_id": sid,
            "conflict_policy": policy,
        },
    )
    card = {
        "id": f"card_{secrets.token_hex(4)}",
        "kind": "confirm_gate_card",
        "title": f"Import {fmt} passwords",
        "subtitle": summary,
        "confirm_token": tok,
        "data": {
            "action_type": "commit_password_csv_import",
            "preview_id": pid,
            "format": fmt,
            "counts": counts,
            "conflict_policy": policy,
            "danger": policy == "overwrite",
            "requires_pin": False,
        },
    }
    return {
        "model_payload": {
            "ok": True,
            "format": fmt,
            "counts": counts,
            "conflict_policy": policy,
            "confirm_required": True,
            "ui_card_emitted": "confirm_gate_card",
        },
        "ui_cards": [card],
    }
