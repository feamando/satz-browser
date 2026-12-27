"""Settings chat coverage tools (v0.7.11): profile photo, search engine, keyboard shortcuts, and a generic deep link.

All tools here are read-only. Writes stay in the Settings UI: the photo upload needs a file picker, the search engine
and Kagi opt-in live in Settings > History, and shortcuts are fixed. `settings_open_section` deep-links to any surface
in `satz_tools.settings_surface.SURFACES` that has a Settings section, so every mapped surface is reachable from chat.
"""
from __future__ import annotations

import re
import secrets
import sys
from typing import Any

from satz_tools.registry import satz_tool
from satz_tools.settings_profiles import (
    _pick_device_unlock_profile,
    settings_prepare_create_profile,
    settings_prepare_unlock_or_switch_profile,
)
from satz_tools.settings_surface import SECTION_DEEPLINKS, SURFACES_BY_ID

# ---------------------------------------------------------------------------------------------------------------------
# Keyboard shortcuts. `handler` is the `ShortcutHandlers` member in `src/keys.ts`; `sidecar/test_settings_chat_evals.py`
# and `scripts/settings_chat_coverage_check.py` fail when a handler in keys.ts has no row here.
# ---------------------------------------------------------------------------------------------------------------------
SHORTCUTS: tuple[dict[str, Any], ...] = (
    {"id": "new_note", "handler": "onNewNote", "label": "New note", "mac": "Cmd+Option+N", "win": "Ctrl+Alt+N", "keywords": ("note", "notes", "notiz", "nota")},
    {"id": "lock_app", "handler": "onLockApp", "label": "Lock Satz now", "mac": "Cmd+Option+L", "win": "Ctrl+Alt+L", "keywords": ("lock",)},
    {"id": "new_chat", "handler": "onNewConversation", "label": "New chat", "mac": "Cmd+N", "win": "Ctrl+N", "keywords": ("chat", "conversation")},
    {"id": "filter_chats", "handler": "onFilterConversations", "label": "Search chats", "mac": "Cmd+K", "win": "Ctrl+K", "keywords": ("filter", "find chat", "search chats", "command")},
    {"id": "new_tab", "handler": "onNewTab", "label": "New tab", "mac": "Cmd+T", "win": "Ctrl+T", "keywords": ("tab",)},
    {"id": "reopen_tab", "handler": "onReopenClosedTab", "label": "Reopen closed tab", "mac": "Cmd+Shift+T", "win": "Ctrl+Shift+T", "keywords": ("reopen", "closed", "restore", "undo close")},
    {"id": "close_tab", "handler": "onCloseTab", "label": "Close tab", "mac": "Cmd+W", "win": "Ctrl+W", "keywords": ("close",)},
    {"id": "select_tab", "handler": "onSelectTabByNumber", "label": "Go to tab 1 to 9", "mac": "Cmd+1 to Cmd+9", "win": "Ctrl+1 to Ctrl+9", "keywords": ("switch tab", "tab number", "go to tab")},
    {"id": "history", "handler": "onOpenHistory", "label": "Open History", "mac": "Cmd+Y", "win": "Ctrl+H", "keywords": ("history",)},
    {"id": "home", "handler": "onOpenHome", "label": "Home", "mac": "Cmd+Shift+H", "win": "Ctrl+Shift+H", "keywords": ("home", "start")},
    {"id": "archive_chat", "handler": "onArchiveConversation", "label": "Archive chat", "mac": "Cmd+Shift+W", "win": "Ctrl+Shift+W", "keywords": ("archive",)},
    {"id": "address_bar", "handler": "onFocusAddressBar", "label": "Focus address bar", "mac": "Cmd+L", "win": "Ctrl+L", "keywords": ("address", "url", "location")},
    {"id": "fill_login", "handler": "onFillLogin", "label": "Fill saved login", "mac": "Cmd+Shift+L", "win": "Ctrl+Shift+L", "keywords": ("login", "password", "autofill", "fill")},
    {"id": "brain", "handler": "onToggleBrain", "label": "Show or hide Brain", "mac": "Cmd+Shift+B", "win": "Ctrl+Shift+B", "keywords": ("brain", "knowledge")},
    {"id": "agent_rail", "handler": "onToggleAgentRail", "label": "Show or hide the agent rail", "mac": "Cmd+J", "win": "Ctrl+J", "keywords": ("agent", "rail", "sidebar", "assistant")},
    {"id": "compare", "handler": "onToggleCompare", "label": "Compare view", "mac": "Cmd+M", "win": "Ctrl+M", "keywords": ("compare",)},
    {"id": "bookmark", "handler": "onBookmarkCurrentPage", "label": "Bookmark this page", "mac": "Cmd+D", "win": "Ctrl+D", "keywords": ("bookmark", "favorite", "save page")},
    {"id": "find", "handler": "onFindInPage", "label": "Find in page", "mac": "Cmd+F", "win": "Ctrl+F", "keywords": ("find", "search page", "search in page")},
    {"id": "find_step", "handler": "onFindStep", "label": "Next or previous match", "mac": "Cmd+G / Cmd+Shift+G or F3", "win": "Ctrl+G / Ctrl+Shift+G or F3", "keywords": ("next match", "previous match", "match")},
    {"id": "voice", "handler": "onToggleVoicePrompt", "label": "Voice prompt", "mac": "Cmd+Shift+Space", "win": "Ctrl+Shift+Space", "keywords": ("voice", "dictate", "speak", "microphone")},
    {"id": "escape", "handler": "onEscape", "label": "Close popovers and dialogs", "mac": "Esc", "win": "Esc", "keywords": ("escape", "esc", "dismiss")},
)

_SHORTCUT_STOP = {"what", "whats", "what's", "the", "for", "a", "an", "is", "to", "shortcut", "shortcuts", "keyboard", "key", "keys",
                  "hotkey", "hotkeys", "new", "open", "my", "how", "do", "i", "can", "which", "list", "show", "all", "me", "of", "in"}

_ENGINE_LABELS = {
    "duckduckgo": "DuckDuckGo",
    "google": "Google",
    "bing": "Bing",
    "brave": "Brave Search",
    "startpage": "Startpage",
    "ecosia": "Ecosia",
    "kagi": "Kagi",
}


def _platform_family() -> str:
    return "mac" if sys.platform == "darwin" else "win"


def _offer_profile_cards(runtime: Any, session: Any, wanted: str = "") -> tuple[dict[str, Any] | None, list[dict[str, Any]], bool]:
    """(target profile, cards, needs_unlock). Locked or inactive profile gets an unlock card; no profile gets a create card."""
    st = runtime.passwords.list_profiles()
    target = _pick_device_unlock_profile(st, str(wanted or "")[:64])
    if target is None:
        created = settings_prepare_create_profile(runtime, session, profile_name="default")
        return None, [c for c in (created.get("ui_cards") or []) if isinstance(c, dict)], True
    needs_unlock = not (bool(st.get("unlocked")) and bool(target.get("is_active")))
    cards: list[dict[str, Any]] = []
    if needs_unlock:
        res = settings_prepare_unlock_or_switch_profile(runtime, session, profile_id=str(target.get("id") or ""), use_keychain=False)
        cards.extend(c for c in (res.get("ui_cards") or []) if isinstance(c, dict))
    return target, cards, needs_unlock


@satz_tool(
    name="settings_get_profile_photo",
    domain="settings",
    mode="read",
    mcp_safe=True,
    description=(
        "Show the profile photo (avatar / profile picture) for a Satz profile: whether one is set and whether it shows on "
        "the lock screen. Read-only: emits a card that opens Settings > Profiles at the photo control, where the user adds, "
        "changes or removes the photo and toggles 'Show my photo on the lock screen'. Chat never uploads a photo. A locked "
        "profile gets an unlock card first."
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
def settings_get_profile_photo(runtime: Any, session: Any = None, profile_id: str = "", **_ignored: Any) -> dict[str, Any]:
    # `_ignored` swallows model or page supplied arguments (an image, a data URL, a toggle value): nothing is written.
    target, cards, needs_unlock = _offer_profile_cards(runtime, session, profile_id)
    if target is None:
        return {
            "model_payload": {
                "ok": True,
                "needs_profile": True,
                "ui_card_emitted": [c.get("kind") for c in cards],
                "summary_text": "Profile photos belong to a profile. Create one with the card below, then add a photo in **Settings > Profiles**.",
            },
            "ui_cards": cards,
        }
    pid = str(target.get("id") or "")
    pname = str(target.get("name") or pid)
    has_photo = bool(target.get("has_avatar")) if not needs_unlock else None
    show_on_lock = target.get("avatar_on_lock_screen") is not False
    title = f"Unlock {pname} first" if needs_unlock else ("Your profile photo" if has_photo else "Add a profile photo")
    subtitle = (
        "After unlocking, open Settings > Profiles to add or change the photo."
        if needs_unlock
        else f"Opens Settings > Profiles at the photo control. Shown on the lock screen: {'on' if show_on_lock else 'off'}."
    )
    cards.append(
        {
            "id": f"card_{secrets.token_hex(4)}",
            "kind": "profile_photo_card",
            "title": title,
            "subtitle": subtitle,
            "data": {
                "section": "profiles",
                "scroll_target": "kb-profile-photo",
                "open_profile_photo": True,
                "profile_id": pid,
                "profile_name": pname,
                "needs_unlock": needs_unlock,
                "has_photo": has_photo,
                "show_on_lock_screen": show_on_lock,
                "user_controlled_only": True,
            },
        }
    )
    if needs_unlock:
        summary = (
            f"Yes. Profile photos are set per profile in **Settings > Profiles**. Unlock **{pname}** with the card below "
            "first, then use the photo card to open the photo control."
        )
    elif has_photo:
        summary = (
            f"**{pname}** has a profile photo. Use the card below to open **Settings > Profiles**, where you can change or "
            f"remove it. Showing it on the lock screen is **{'on' if show_on_lock else 'off'}** and is toggled there too."
        )
    else:
        summary = (
            f"Yes. Use the card below to open **Settings > Profiles** and choose **Add a photo** for **{pname}** "
            "(PNG, JPEG or WebP, up to 10 MB; you can crop it). You can also choose whether it shows on the lock screen."
        )
    return {
        "model_payload": {
            "ok": True,
            "profile_id": pid,
            "profile_name": pname,
            "needs_unlock": needs_unlock,
            "has_photo": has_photo,
            "show_on_lock_screen": show_on_lock,
            "user_controlled_only": True,
            "ui_card_emitted": [c.get("kind") for c in cards],
            "instruction": (
                "A profile photo card is shown below. The user adds, changes or removes the photo and the lock screen "
                "option in Settings > Profiles; chat cannot upload or change it."
            ),
            "summary_text": summary,
        },
        "ui_cards": cards,
    }


def _agent_search_line(engine: str, kagi_session: bool) -> str:
    if engine == "kagi":
        return (
            "Agent web search opens Kagi in a hidden tab with your Kagi login. If that fails it uses your API key or a basic fallback."
            if kagi_session
            else "Agent web search uses your Kagi API key or a basic fallback, because Kagi results need your login."
        )
    return (
        f"Agent web search opens {_ENGINE_LABELS.get(engine, engine)} in a private hidden tab. If that fails it uses your "
        "API key or a basic fallback."
    )


@satz_tool(
    name="settings_get_search_settings",
    domain="settings",
    mode="read",
    mcp_safe=True,
    description=(
        "Read the search engine settings: the default search engine (address bar and agent web search), how agent web "
        "search runs (a private hidden tab on that engine, then an API key or a basic fallback), search-engine suggestions, "
        "and the Kagi login opt-in. Read-only: the user changes them in Settings > History."
    ),
    parameters={"type": "object", "properties": {}, "required": []},
)
def settings_get_search_settings(runtime: Any, session: Any = None, **_ignored: Any) -> dict[str, Any]:
    hist = getattr(runtime, "history", None)
    if hist is None:
        return {"model_payload": {"ok": False, "error": "Search settings are unavailable."}}
    ok, why = hist.can_read_history()
    if not ok:
        cards: list[dict[str, Any]] = []
        if why in ("locked", "no_profile"):
            _t, cards, _n = _offer_profile_cards(runtime, session)
        return {
            "model_payload": {
                "ok": False,
                "blocked": why,
                "error": "Search settings are per profile. Unlock your profile to see them.",
                "ui_card_emitted": [c.get("kind") for c in cards],
            },
            "ui_cards": cards,
        }
    s = hist.get_settings()
    engine = str(s.get("search_engine") or "duckduckgo")
    label = _ENGINE_LABELS.get(engine, engine)
    kagi = bool(s.get("agent_kagi_session"))
    line = _agent_search_line(engine, kagi)
    info = {
        "search_engine": engine,
        "search_engine_label": label,
        "agent_web_search": line,
        "remote_suggest": bool(s.get("remote_suggest")),
        "agent_kagi_session": kagi,
    }
    card = {
        "id": f"card_{secrets.token_hex(4)}",
        "kind": "settings_status_card",
        "title": "Search engine",
        "subtitle": f"Engine: {label} · {line}",
        "data": {
            "section": "history",
            "scroll_target": "kb-history-engine",
            "open_search_settings": True,
            "search_settings": info,
            "user_controlled_only": True,
        },
    }
    kagi_note = (
        " The Kagi login option is on." if engine == "kagi" and kagi else
        (" To let agent search use your Kagi login, pick Kagi and turn on the Kagi option in **Settings > History**." if engine == "kagi" else
         " The Kagi login option appears there when Kagi is the engine.")
    )
    summary = (
        f"Your search engine is **{label}**. {line} Search-engine suggestions are **{'on' if info['remote_suggest'] else 'off'}**."
        f"{kagi_note} These settings are changed in **Settings > History**; use the card below to open them."
    )
    return {
        "model_payload": {
            "ok": True,
            "search_settings": info,
            "user_controlled_only": True,
            "ui_card_emitted": "settings_status_card",
            "summary_text": summary,
        },
        "ui_cards": [card],
    }


def match_shortcuts(query: str) -> list[dict[str, Any]]:
    """Rows whose keywords best match `query` (empty when nothing specific matches)."""
    low = (query or "").lower()
    words = {w for w in re.findall(r"[a-z0-9']+", low) if w not in _SHORTCUT_STOP}
    if not words and not low.strip():
        return []
    best: list[tuple[int, dict[str, Any]]] = []
    for row in SHORTCUTS:
        score = 0
        for kw in row["keywords"]:
            if " " in kw:
                score += 2 if kw in low else 0
            elif kw in words or (kw + "s") in words:
                score += 1
        if score:
            best.append((score, row))
    if not best:
        return []
    top = max(sc for sc, _ in best)
    return [row for sc, row in best if sc == top]


@satz_tool(
    name="settings_list_shortcuts",
    domain="settings",
    mode="read",
    mcp_safe=True,
    description=(
        "List Satz keyboard shortcuts (hotkeys) for macOS and Windows, e.g. new note, lock, new tab, reopen closed tab, "
        "history. Pass 'query' (e.g. 'new note') to get the matching shortcut first. Shortcuts are fixed, not configurable."
    ),
    parameters={
        "type": "object",
        "properties": {"query": {"type": "string", "description": "Optional action to look up, e.g. 'new note' or 'lock'."}},
        "required": [],
    },
)
def settings_list_shortcuts(runtime: Any, session: Any = None, query: str = "", **_ignored: Any) -> dict[str, Any]:
    q = str(query or "")[:120]
    matches = match_shortcuts(q)
    plat = _platform_family()
    rows = [{k: r[k] for k in ("id", "label", "mac", "win")} for r in SHORTCUTS]
    match_ids = [m["id"] for m in matches]
    card = {
        "id": f"card_{secrets.token_hex(4)}",
        "kind": "shortcuts_card",
        "title": "Keyboard shortcuts",
        "subtitle": "",
        "data": {"shortcuts": rows, "highlight": match_ids, "platform": plat},
    }
    if matches:
        summary = "\n".join(f"- **{m['label']}**: {m['mac']} on macOS, {m['win']} on Windows" for m in matches[:3])
        summary += "\n\nThe card below lists every shortcut."
    else:
        summary = "Here are the Satz keyboard shortcuts. They are fixed and work everywhere except on the lock screen."
    return {
        "model_payload": {
            "ok": True,
            "platform": plat,
            "matches": [{k: m[k] for k in ("id", "label", "mac", "win")} for m in matches],
            "shortcuts": rows,
            "configurable": False,
            "ui_card_emitted": "shortcuts_card",
            "summary_text": summary,
        },
        "ui_cards": [card],
    }


@satz_tool(
    name="settings_open_section",
    domain="settings",
    mode="read",
    mcp_safe=True,
    description=(
        "Open a Settings section for the user (a card with an 'Open in Settings' button that scrolls to the control). "
        "Use it for Settings areas without a dedicated tool, or when the user asks where a setting is."
    ),
    parameters={
        "type": "object",
        "properties": {
            "surface": {
                "type": "string",
                "enum": sorted(SECTION_DEEPLINKS.keys()),
                "description": "Settings surface id from the SETTINGS SURFACES list.",
            },
        },
        "required": ["surface"],
    },
)
def settings_open_section(runtime: Any, session: Any = None, surface: str = "", **_ignored: Any) -> dict[str, Any]:
    sid = str(surface or "").strip().lower()
    surf = SURFACES_BY_ID.get(sid)
    if surf is None or sid not in SECTION_DEEPLINKS:
        return {"model_payload": {"ok": False, "error": f"Unknown Settings surface: {sid or '(empty)'}.", "surfaces": sorted(SECTION_DEEPLINKS)}}
    section, target = SECTION_DEEPLINKS[sid]
    card = {
        "id": f"card_{secrets.token_hex(4)}",
        "kind": "settings_status_card",
        "title": surf.label,
        "subtitle": surf.settings_path,
        "data": {"section": section, "scroll_target": target, "open_section": True, "surface": sid},
    }
    return {
        "model_payload": {
            "ok": True,
            "surface": sid,
            "settings_path": surf.settings_path,
            "hint": surf.hint,
            "ui_card_emitted": "settings_status_card",
            "summary_text": f"**{surf.label}** lives in **{surf.settings_path}**. Use the card below to open it.",
        },
        "ui_cards": [card],
    }
