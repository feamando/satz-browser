"""Profile creation, listing, unlock, and switch tools (PINs never pass through LLM)."""
from __future__ import annotations

import secrets
import sys
from typing import Any

from satz_tools.registry import satz_tool
from satz_tools.settings_staging import create_confirm_gate


@satz_tool(
    name="settings_list_profiles",
    domain="settings",
    mode="read",
    mcp_safe=True,
    description="List existing encrypted Satz profiles, active unlocked state, and keychain availability.",
    parameters={
        "type": "object",
        "properties": {},
        "required": [],
    },
)
def settings_list_profiles(runtime: Any, session: Any = None) -> dict[str, Any]:
    return {"model_payload": runtime.passwords.list_profiles()}


@satz_tool(
    name="settings_prepare_create_profile",
    domain="settings",
    mode="ui_prompt",
    mcp_safe=False,
    description=(
        "Prepare an inline profile onboarding card so the user can create a new encrypted profile "
        "and enter their 6-digit PIN safely outside LLM context."
    ),
    parameters={
        "type": "object",
        "properties": {
            "profile_name": {
                "type": "string",
                "description": "Desired display/identifier name for the new profile (e.g. ngorshkov).",
            },
            "enable_keychain": {
                "type": "boolean",
                "description": "Whether to hint enabling OS keychain / Touch ID unlock when supported.",
            },
        },
        "required": ["profile_name"],
    },
)
def settings_prepare_create_profile(
    runtime: Any,
    session: Any = None,
    profile_name: str = "",
    enable_keychain: bool = True,
) -> dict[str, Any]:
    clean_name = (profile_name or "").strip()[:48]
    if not clean_name:
        return {"model_payload": {"ok": False, "error": "Provide a non-empty profile_name."}}

    profiles_state = runtime.passwords.list_profiles()
    existing_names = {
        str(p.get("name") or "").lower(): str(p.get("id") or "")
        for p in (profiles_state.get("profiles") or [])
    }
    already_id = existing_names.get(clean_name.lower()) or next(
        (
            str(p.get("id") or "")
            for p in (profiles_state.get("profiles") or [])
            if str(p.get("id") or "").lower() == clean_name.lower()
        ),
        "",
    )
    if already_id:
        card = {
            "id": f"card_{secrets.token_hex(4)}",
            "kind": "profile_unlock_card",
            "title": f"Profile '{clean_name}' already exists",
            "subtitle": "Enter its 6-digit PIN or use quick unlock below to switch into it.",
            "data": {
                "profile_id": already_id,
                "profile_name": clean_name,
                "keychain_available": bool(profiles_state.get("keychain_supported")),
            },
        }
        return {
            "model_payload": {
                "ok": True,
                "already_exists": True,
                "profile_id": already_id,
                "ui_card_emitted": "profile_unlock_card",
                "instruction": "A profile with this name already exists; tell the user they can unlock/switch to it via the rendered card.",
            },
            "ui_cards": [card],
        }

    card = {
        "id": f"card_{secrets.token_hex(4)}",
        "kind": "profile_create_card",
        "title": f"Create profile: {clean_name}",
        "subtitle": "Choose a 6-digit PIN to encrypt vault.enc, Mail, and Brain for this profile.",
        "data": {
            "profile_name": clean_name,
            "enable_keychain": bool(enable_keychain),
            "keychain_available": bool(profiles_state.get("keychain_supported")),
        },
    }
    return {
        "model_payload": {
            "ok": True,
            "profile_name": clean_name,
            "ui_card_emitted": "profile_create_card",
            "instruction": "An inline profile creation card with masked PIN inputs is now displayed. Ask the user to set a 6-digit PIN and click Create & unlock.",
        },
        "ui_cards": [card],
    }


@satz_tool(
    name="settings_prepare_unlock_or_switch_profile",
    domain="settings",
    mode="confirm_gate",
    mcp_safe=False,
    description=(
        "Prepare an inline card to unlock or switch to an existing Satz profile via 6-digit PIN "
        "or OS keychain / Touch ID."
    ),
    parameters={
        "type": "object",
        "properties": {
            "profile_id": {
                "type": "string",
                "description": "Profile id or name to unlock/switch to.",
            },
            "use_keychain": {
                "type": "boolean",
                "description": "Set true to prepare a Touch ID / OS keychain unlock confirmation when available.",
            },
        },
        "required": ["profile_id"],
    },
)
def settings_prepare_unlock_or_switch_profile(
    runtime: Any,
    session: Any = None,
    profile_id: str = "",
    use_keychain: bool = False,
) -> dict[str, Any]:
    target_raw = (profile_id or "").strip()
    st = runtime.passwords.list_profiles()
    profiles = st.get("profiles") or []
    match = next(
        (
            p
            for p in profiles
            if str(p.get("id") or "").lower() == target_raw.lower()
            or str(p.get("name") or "").lower() == target_raw.lower()
        ),
        None,
    )
    if not match:
        return {
            "model_payload": {
                "ok": False,
                "error": f"No profile matching '{target_raw}' found.",
                "available_profiles": [p.get("id") for p in profiles],
            }
        }

    pid = str(match["id"])
    pname = str(match.get("name") or pid)
    if bool(match.get("is_active")):
        # v0.7.11 (E4): never offer an unlock / switch card for the profile that is already unlocked. A quick unlock
        # (Touch ID / Windows Hello / keychain) ask gets the device unlock card instead.
        ask = str(getattr(session, "user_msg", "") or "") if session is not None else ""
        wants_device = bool(use_keychain)
        if not wants_device and ask:
            from satz_tools.fallback import is_device_unlock_intent

            wants_device = is_device_unlock_intent(ask)
        payload: dict[str, Any] = {
            "ok": True,
            "already_active": True,
            "already_unlocked": True,
            "profile_id": pid,
            "profile_name": pname,
            "instruction": f"'{pname}' is already unlocked; no unlock card is needed.",
        }
        if wants_device:
            existing = [c for c in (getattr(session, "ui_cards", None) or []) if isinstance(c, dict)]
            if any(c.get("kind") == "device_unlock_card" for c in existing):
                payload["ui_card_emitted"] = "device_unlock_card"
                return {"model_payload": payload}
            du = settings_get_device_unlock(runtime, session, profile_id=pid)
            payload.update({"ui_card_emitted": "device_unlock_card", "instruction": (du.get("model_payload") or {}).get("instruction", "")})
            return {"model_payload": payload, "ui_cards": list(du.get("ui_cards") or [])}
        return {"model_payload": payload}

    # One unlock card per profile per turn (a model calling the tool twice must not stack PIN cards).
    for c in (getattr(session, "ui_cards", None) or []) if session is not None else []:
        if isinstance(c, dict) and c.get("kind") == "profile_unlock_card" and str((c.get("data") or {}).get("profile_id") or "") == pid:
            return {"model_payload": {"ok": True, "profile_id": pid, "ui_card_emitted": "profile_unlock_card", "note": "Unlock card already shown."}}

    if use_keychain and match.get("has_keychain_unlock"):
        tok = create_confirm_gate(
            runtime,
            action_type="switch_or_unlock_profile",
            summary=f"Switch active profile to '{pname}' ({pid}) via OS keychain",
            params={"profile_id": pid, "use_keychain": True},
        )
        card = {
            "id": f"card_{secrets.token_hex(4)}",
            "kind": "confirm_gate_card",
            "title": f"Switch profile to {pname}",
            "subtitle": f"Unlocks '{pname}' ({pid}) via OS keychain and rebinds Brain, Mail, and Vault.",
            "confirm_token": tok,
            "data": {
                "action_type": "switch_or_unlock_profile",
                "profile_id": pid,
                "profile_name": pname,
                "requires_pin": False,
            },
        }
        return {
            "model_payload": {
                "ok": True,
                "profile_id": pid,
                "confirm_required": True,
                "ui_card_emitted": "confirm_gate_card",
            },
            "ui_cards": [card],
        }

    card = {
        "id": f"card_{secrets.token_hex(4)}",
        "kind": "profile_unlock_card",
        "title": f"Unlock profile: {pname}",
        "subtitle": f"Enter the 6-digit PIN for '{pname}' ({pid}) or use quick unlock.",
        "data": {
            "profile_id": pid,
            "profile_name": pname,
            "keychain_available": bool(match.get("has_keychain_unlock") or st.get("keychain_supported")),
        },
    }
    return {
        "model_payload": {
            "ok": True,
            "profile_id": pid,
            "ui_card_emitted": "profile_unlock_card",
        },
        "ui_cards": [card],
    }


@satz_tool(
    name="settings_get_lock_settings",
    domain="settings",
    mode="read",
    mcp_safe=True,
    description=(
        "Read the current global auto-lock and screen-lock settings (autolock_minutes, lock_on_sleep, "
        "keep_unlocked_media, and backstop_minutes). Read-only: lock settings can only be changed directly by the user "
        "in Settings > Profiles & Security."
    ),
    parameters={
        "type": "object",
        "properties": {},
        "required": [],
    },
)
def settings_get_lock_settings(runtime: Any, session: Any = None) -> dict[str, Any]:
    cfg = runtime.passwords.get_autolock_settings()
    mins = int(cfg.get("autolock_minutes", 30))
    timeout_label = "Never" if mins <= 0 else f"{mins} min"
    sleep_label = "On" if cfg.get("lock_on_sleep", True) else "Off"
    media_label = "On" if cfg.get("keep_unlocked_media", True) else "Off"
    card = {
        "id": f"card_{secrets.token_hex(4)}",
        "kind": "settings_status_card",
        "title": "Lock settings",
        "subtitle": (
            f"Auto-lock: {timeout_label} · Sleep & screen lock: {sleep_label} · "
            f"Keep unlocked for visible media: {media_label}"
        ),
        "data": {
            "section": "profiles",
            "open_lock_settings": True,
            "lock_settings": cfg,
            "user_controlled_only": True,
        },
    }
    return {
        "model_payload": {
            "ok": True,
            "lock_settings": cfg,
            "user_controlled_only": True,
            "note": "Lock settings are user-controlled only in Settings > Profiles & Security -> Lock.",
            "ui_card_emitted": "settings_status_card",
        },
        "ui_cards": [card],
    }


_DEVICE_UNLOCK_PLATFORM_LABELS = {
    "touch_id": "Touch ID",
    "windows_hello": "Windows Hello",
    "none": "device unlock",
}


def _device_unlock_platform_hint() -> str:
    """Best-effort platform family. Real hardware availability and enrollment live in the Rust host; the UI resolves them."""
    plat = sys.platform
    if plat == "darwin":
        return "touch_id"
    if plat.startswith("win"):
        return "windows_hello"
    return "none"


def _pick_device_unlock_profile(st: dict[str, Any], wanted: str) -> dict[str, Any] | None:
    profiles = [p for p in (st.get("profiles") or []) if isinstance(p, dict)]
    want = (wanted or "").strip().lower()
    if want:
        hit = next(
            (
                p
                for p in profiles
                if str(p.get("id") or "").lower() == want or str(p.get("name") or "").lower() == want
            ),
            None,
        )
        if hit is not None:
            return hit
    active = next((p for p in profiles if p.get("is_active")), None)
    if active is not None:
        return active
    if not profiles:
        return None
    return max(profiles, key=lambda p: str(p.get("last_active_at") or p.get("created_at") or ""))


@satz_tool(
    name="settings_get_device_unlock",
    domain="settings",
    mode="read",
    mcp_safe=True,
    description=(
        "Show quick unlock with Touch ID (macOS) or Windows Hello (Windows) for a Satz profile, including fingerprint "
        "or face unlock requests. Read-only: returns the platform hint and emits a card that opens Settings > Profiles "
        "at the device unlock control; the user turns it on or off there with their PIN and the OS prompt. If the "
        "profile is locked, an unlock card is shown first. Never ask for the PIN in chat."
    ),
    parameters={
        "type": "object",
        "properties": {
            "profile_id": {
                "type": "string",
                "description": "Optional profile id or name. Defaults to the active (or most recently used) profile.",
            },
        },
        "required": [],
    },
)
def settings_get_device_unlock(
    runtime: Any,
    session: Any = None,
    profile_id: str = "",
    **_ignored: Any,
) -> dict[str, Any]:
    # `_ignored` swallows any extra model/page supplied arguments (e.g. a "pin" or "enroll" flag): this tool has no
    # write path, never reads a PIN, and never forwards arguments to the device-auth host.
    st = runtime.passwords.list_profiles()
    platform_hint = _device_unlock_platform_hint()
    method = _DEVICE_UNLOCK_PLATFORM_LABELS.get(platform_hint, "device unlock")
    target = _pick_device_unlock_profile(st, str(profile_id or "")[:64])
    if target is None:
        created = settings_prepare_create_profile(runtime, session, profile_name="default")
        payload = dict(created.get("model_payload") or {})
        payload.update(
            {
                "device_unlock": {"platform_hint": platform_hint, "needs_profile": True},
                "instruction": (
                    f"No profile exists yet. A profile creation card is shown; after the profile is created the user "
                    f"can turn on {method} in Settings > Profiles."
                ),
            }
        )
        return {"model_payload": payload, "ui_cards": list(created.get("ui_cards") or [])}

    pid = str(target.get("id") or "")
    pname = str(target.get("name") or pid)
    needs_unlock = not (bool(st.get("unlocked")) and bool(target.get("is_active")))
    cards: list[dict[str, Any]] = []
    if needs_unlock:
        unlock_res = settings_prepare_unlock_or_switch_profile(runtime, session, profile_id=pid, use_keychain=False)
        cards.extend(c for c in (unlock_res.get("ui_cards") or []) if isinstance(c, dict))

    title = f"Unlock {pname} first" if needs_unlock else f"Set up {method}"
    subtitle = (
        f"After unlocking, open Settings > Profiles and turn on {method} with your PIN."
        if needs_unlock
        else f"Opens Settings > Profiles at {method}. Enter your PIN there and confirm with {method}."
    )
    cards.append(
        {
            "id": f"card_{secrets.token_hex(4)}",
            "kind": "device_unlock_card",
            "title": title,
            "subtitle": subtitle,
            "data": {
                "section": "profiles",
                "open_device_unlock": True,
                "profile_id": pid,
                "profile_name": pname,
                "needs_unlock": needs_unlock,
                "platform_hint": platform_hint,
                "user_controlled_only": True,
            },
        }
    )
    return {
        "model_payload": {
            "ok": True,
            "profile_id": pid,
            "profile_name": pname,
            "needs_unlock": needs_unlock,
            "platform_hint": platform_hint,
            "availability": "checked_by_app",
            "enrollment": "checked_by_app",
            "user_controlled_only": True,
            "ui_card_emitted": [c.get("kind") for c in cards],
            "instruction": (
                "A device unlock card is shown below. Tell the user to "
                + ("unlock the profile in the unlock card first, then " if needs_unlock else "")
                + f"click the card's button: Settings > Profiles opens at the {method} control, where they enter "
                "their PIN and confirm with the OS prompt. The card shows whether it is already on. Never ask for the PIN in chat."
            ),
        },
        "ui_cards": cards,
    }


@satz_tool(
    name="settings_get_personalization",
    domain="settings",
    mode="read",
    mcp_safe=True,
    description=(
        "Read the current Profile & personalization settings (learn_from_activity, share_interest_summary_cloud, "
        "search_personalization, mail_notes_summary_mode, interest_count). Read-only: personalization settings "
        "and learned interests reset can only be changed directly by the user in Settings > Profiles & Security."
    ),
    parameters={
        "type": "object",
        "properties": {},
        "required": [],
    },
)
def settings_get_personalization(runtime: Any, session: Any = None) -> dict[str, Any]:
    from satz_profile_context import get_personalization_prefs

    prefs = get_personalization_prefs(runtime)
    learn_label = "On" if prefs.get("learn_from_activity", True) else "Paused"
    cloud_label = "On" if prefs.get("share_interest_summary_cloud", True) else "Off"
    search_label = "On" if prefs.get("search_personalization", True) else "Off"
    mode_label = (
        "Local only"
        if prefs.get("mail_notes_summary_mode") == "local_only"
        else "Use selected model (may be cloud)"
    )
    card = {
        "id": f"card_{secrets.token_hex(4)}",
        "kind": "settings_status_card",
        "title": "Profile & personalization",
        "subtitle": (
            f"Learn from activity: {learn_label} · Cloud interest summary: {cloud_label} · "
            f"Search personalization: {search_label} · Mail/Notes summaries: {mode_label}"
        ),
        "data": {
            "section": "profiles",
            "open_personalization_settings": True,
            "scroll_target": "kb-personalization-section",
            "personalization": prefs,
            "user_controlled_only": True,
        },
    }
    return {
        "model_payload": {
            "ok": True,
            "personalization": prefs,
            "user_controlled_only": True,
            "note": "Profile & personalization controls are user-controlled only in Settings > Profile & personalization.",
            "ui_card_emitted": "settings_status_card",
        },
        "ui_cards": [card],
    }
