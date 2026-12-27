"""Deterministic safety fallback for Settings turns if a local/small model emits zero tool calls."""
from __future__ import annotations

import re
import secrets
from typing import Any

from satz_tools.registry import REGISTRY
from satz_tools.settings_models import ALL_ROLES_ASK_RE
from satz_tools.settings_surface import DEVICE_UNLOCK_PATTERNS, EARLY_ROUTE_ORDER, SURFACES_BY_ID, surface_matches


def _fb_dispatch(
    tool_name: str,
    args: dict[str, Any],
    *,
    runtime: Any,
    session: Any,
) -> dict[str, Any]:
    """Dispatches a fallback registry tool and records it on `session.tool_trace` for downstream sync."""
    res = REGISTRY.dispatch(tool_name, args, runtime=runtime, session=session)
    trace = getattr(session, "tool_trace", None) if session is not None else None
    if isinstance(trace, list):
        trace.append({"name": tool_name, "ok": bool(res.get("ok", True))})
    return res


# Device unlock (Touch ID / Windows Hello / biometrics) intent phrases, kept as data in the Settings surface map.
DEVICE_UNLOCK_INTENT_PATTERNS: tuple[str, ...] = DEVICE_UNLOCK_PATTERNS
_DEVICE_UNLOCK_INTENT_RES = tuple(re.compile(p, re.IGNORECASE) for p in DEVICE_UNLOCK_INTENT_PATTERNS)
_DEVICE_UNLOCK_PROFILE_STOPWORDS = {"with", "using", "via", "for", "and", "unlock", "please", "now", "is", "to"}


_QUESTION_RE = re.compile(r"^\s*(?:is|are|was|were|does|did|what|which|how|why|where|when)\b", re.IGNORECASE)
_POLITE_REQUEST_RE = re.compile(r"^\s*(?:please\s+)?(?:can|could|would|will)\s+(?:you|u)\b|^\s*please\b", re.IGNORECASE)


def is_settings_question(text: str) -> bool:
    """True for status questions ("is auto translate on?", "are updates automatic?"): they read, never write.
    Polite requests ("can you turn off auto updates?") are not questions."""
    q = (text or "").strip()
    if not q or _POLITE_REQUEST_RE.match(q):
        return False
    return q.endswith("?") or bool(_QUESTION_RE.match(q))


def is_device_unlock_intent(text: str) -> bool:
    """True when the user asks about Touch ID / Windows Hello / fingerprint style quick unlock."""
    q = (text or "").strip()
    if not q:
        return False
    if any(rx.search(q) for rx in _DEVICE_UNLOCK_INTENT_RES):
        return True
    # v0.7.11 (E4): typo-tolerant keywords ("foingerprint", "tuch id", "windows helo") from the surface map.
    surf = SURFACES_BY_ID.get("device_unlock")
    return bool(surf is not None and surface_matches(surf, q))


# ---------------------------------------------------------------------------------------------------------------------
# v0.7.11 surface router: `route="early"` rows of `satz_tools.settings_surface.SURFACES` (patterns are data there) run
# after device unlock and BEFORE the create / unlock / generic profile branches, so "can I add a profile picture?",
# "lock after 5 minutes" or "turn off learning" never fall into the bare "Existing profiles" list.
# Each route returns the turn's cards, or None to decline (the next route / branch then runs).
# ---------------------------------------------------------------------------------------------------------------------
def _cards(session: Any) -> list[dict[str, Any]]:
    return list(getattr(session, "ui_cards", []) or [])


def _set_text(session: Any, text: str) -> None:
    if session is not None and text:
        session.fallback_reply_text = text


def _route_summary_tool(tool: str, args: dict[str, Any] | None = None, *, fail_text: str = "") -> Any:
    def _route(runtime: Any, session: Any, q: str, low: str) -> list[dict[str, Any]] | None:
        res = _fb_dispatch(tool, dict(args or {}), runtime=runtime, session=session)
        if isinstance(res, dict):
            _set_text(session, str(res.get("summary_text") or (res.get("error") if not res.get("ok", True) else "") or fail_text))
        return _cards(session)

    return _route


def _route_shortcuts(runtime: Any, session: Any, q: str, low: str) -> list[dict[str, Any]] | None:
    res = _fb_dispatch("settings_list_shortcuts", {"query": q}, runtime=runtime, session=session)
    _set_text(session, str(res.get("summary_text") or ""))
    return _cards(session)


def _route_lock(runtime: Any, session: Any, q: str, low: str) -> list[dict[str, Any]] | None:
    lk_res = _fb_dispatch("settings_get_lock_settings", {}, runtime=runtime, session=session)
    cfg = lk_res.get("lock_settings") if isinstance(lk_res, dict) else {}
    if session is not None and isinstance(cfg, dict):
        mins = int(cfg.get("autolock_minutes", 30))
        timeout_label = "Never" if mins <= 0 else f"{mins} minutes"
        sleep_label = "on" if cfg.get("lock_on_sleep", True) else "off"
        media_label = "on" if cfg.get("keep_unlocked_media", True) else "off"
        session.fallback_reply_text = (
            f"Lock settings: auto-lock after **{timeout_label}**, lock on sleep/screen lock is **{sleep_label}**, "
            f"and keep unlocked for visible media is **{media_label}**.\n\n"
            "For security, lock settings are changed only by you in **Settings > Profiles & Security -> Lock**."
        )
    return _cards(session)


def _route_personalization(runtime: Any, session: Any, q: str, low: str) -> list[dict[str, Any]] | None:
    p_res = _fb_dispatch("settings_get_personalization", {}, runtime=runtime, session=session)
    pers = p_res.get("personalization") if isinstance(p_res, dict) else {}
    if session is not None and isinstance(pers, dict):
        l_lbl = "on" if pers.get("learn_from_activity", True) else "paused"
        c_lbl = "on" if pers.get("share_interest_summary_cloud", True) else "off"
        s_lbl = "on" if pers.get("search_personalization", True) else "off"
        m_lbl = "local only" if pers.get("mail_notes_summary_mode") == "local_only" else "selected model"
        session.fallback_reply_text = (
            f"Profile & personalization: learn from activity is **{l_lbl}**, cloud interest summary is **{c_lbl}**, "
            f"search personalization is **{s_lbl}**, and feed mail/notes summaries use **{m_lbl}**.\n\n"
            "Personalization controls and interest reset are changed only by you in **Settings > Profiles & Security -> Profile & personalization**."
        )
    return _cards(session)


def _route_passwords(runtime: Any, session: Any, q: str, low: str) -> list[dict[str, Any]] | None:
    mode = "import" if re.search(r"\bimport\b", low) else "view"
    _fb_dispatch("settings_open_passwords_lane", {"mode": mode}, runtime=runtime, session=session)
    _set_text(
        session,
        "Your saved logins are in the **Passwords** tab (Settings > Vault). The card below opens it; passwords themselves "
        "never go through chat.",
    )
    return _cards(session)


_HISTORY_CLEAR_RE = re.compile(r"\b(?:clear|delete|erase|wipe|remove|purge|forget)\b", re.IGNORECASE)
_HISTORY_RANGES: tuple[tuple[str, str], ...] = (
    (r"\b(?:all\s+time|everything|entire|whole|all\s+(?:of\s+)?(?:my\s+)?(?:browsing\s+)?history)\b", "all"),
    (r"\b(?:last|past)\s+(?:4\s+weeks|month|30\s+days)\b|\bthis\s+month\b", "month"),
    (r"\b(?:last|past)\s+(?:7\s+days|week)\b|\bthis\s+week\b", "week"),
    (r"\btoday\b|\b(?:last|past)\s+(?:24\s+hours|day)\b|\bfrom\s+today\b", "day"),
    (r"\b(?:last|past)\s+hour\b|\bhour\b", "hour"),
)


def _history_blocked_text(runtime: Any, session: Any, res: dict[str, Any]) -> None:
    why = str(res.get("blocked") or "")
    if why in ("locked", "no_profile"):
        from satz_tools.settings_surface_tools import _offer_profile_cards

        _t, cards, _n = _offer_profile_cards(runtime, session)
        if session is not None:
            session.ui_cards.extend(cards)
    _set_text(session, str(res.get("error") or "Browsing history is unavailable."))


def _route_history(runtime: Any, session: Any, q: str, low: str) -> list[dict[str, Any]] | None:
    if _HISTORY_CLEAR_RE.search(low):
        rng = next((r for pat, r in _HISTORY_RANGES if re.search(pat, low)), "hour")
        res = _fb_dispatch("settings_prepare_clear_history", {"range": rng}, runtime=runtime, session=session)
        if not res.get("ok"):
            _history_blocked_text(runtime, session, res)
            return _cards(session)
        c = res.get("counts") or {}
        _set_text(
            session,
            f"Review the card below to clear browsing data from **{rng if rng != 'day' else 'the last 24 hours'}** "
            f"({int(c.get('visits', 0))} visits, {int(c.get('queries', 0))} searches, {int(c.get('closed', 0))} closed tabs). "
            "Nothing is removed until you confirm. Other ranges: last hour, 7 days, 4 weeks or all time.",
        )
        return _cards(session)
    res = _fb_dispatch("settings_get_history_settings", {}, runtime=runtime, session=session)
    if not res.get("ok"):
        _history_blocked_text(runtime, session, res)
        return _cards(session)
    s = res.get("history_settings") or {}
    days = int(s.get("retention_days", 90) or 0)
    _set_text(
        session,
        f"Browsing history is **{'on' if s.get('enabled', True) else 'off'}** and kept for **{'ever' if days == 0 else f'{days} days'}**. "
        f"Suggestions from pages are **{'on' if s.get('suggest_pages', True) else 'off'}**, from searches "
        f"**{'on' if s.get('suggest_queries', True) else 'off'}**, and sensitive sites are "
        f"**{'hidden' if s.get('hide_sensitive', True) else 'shown'}**.\n\n"
        "These are changed in **Settings > History**. Say **clear my history from today** to get a confirm card.",
    )
    return _cards(session)


def _route_notifications(runtime: Any, session: Any, q: str, low: str) -> list[dict[str, Any]] | None:
    res = _fb_dispatch("settings_get_notification_settings", {}, runtime=runtime, session=session)
    if not res.get("ok"):
        _set_text(session, str(res.get("error") or "Notification settings are unavailable right now."))
        return _cards(session)
    s = res.get("settings") or {}
    perms = res.get("site_permissions") or []
    allowed = sum(1 for p in perms if p.get("state") == "allow")
    blocked = sum(1 for p in perms if p.get("state") == "block")
    _set_text(
        session,
        f"Notifications are **{'on' if s.get('master_enabled', True) else 'off'}** and Do Not Disturb is "
        f"**{'on' if s.get('dnd_enabled') else 'off'}**. Sites: {allowed} allowed, {blocked} blocked.\n\n"
        "Banners, Do Not Disturb and per-site permissions are changed in **Settings > Notifications**; ask to allow or "
        "block a site and I will prepare a confirm card.",
    )
    return _cards(session)


_LANG_SWITCH_RE = re.compile(
    r"\b(?:translate|switch|set|change)\b.{0,40}\b(?:language\s+)?(?:to|into)\s+[A-Za-z]", re.IGNORECASE
)


def _route_language(runtime: Any, session: Any, q: str, low: str) -> list[dict[str, Any]] | None:
    if _LANG_SWITCH_RE.search(q):
        return None  # the switch / translate branch below handles it
    res = _fb_dispatch("settings_get_language_status", {}, runtime=runtime, session=session)
    if isinstance(res, dict) and res.get("ok"):
        _set_text(
            session,
            f"The interface language is **{res.get('active_label') or res.get('active_locale') or 'English'}** (app-wide, "
            "shared by all profiles). Say **translate interface to German** (or another language) to switch.",
        )
    return _cards(session)


SURFACE_ROUTES: dict[str, Any] = {
    "profile_photo": _route_summary_tool("settings_get_profile_photo"),
    "shortcuts": _route_shortcuts,
    "lock": _route_lock,
    "personalization": _route_personalization,
    "passwords": _route_passwords,
    "search_engine": _route_summary_tool("settings_get_search_settings"),
    "history": _route_history,
    "notifications": _route_notifications,
    "language": _route_language,
    "indexing": _route_summary_tool("settings_open_section", {"surface": "indexing"}),
}


def match_early_surface(text: str) -> str:
    """First `route="early"` surface id (in `EARLY_ROUTE_ORDER`) whose intents match `text`, else ""."""
    for sid in EARLY_ROUTE_ORDER:
        surf = SURFACES_BY_ID.get(sid)
        if surf is not None and surface_matches(surf, text):
            return sid
    return ""


def route_surface_intent(runtime: Any, session: Any, q: str) -> list[dict[str, Any]] | None:
    """Runs the first matching early surface route; None when no route matched or every match declined."""
    low = (q or "").lower()
    for sid in EARLY_ROUTE_ORDER:
        surf = SURFACES_BY_ID.get(sid)
        route = SURFACE_ROUTES.get(sid)
        if surf is None or route is None or not surface_matches(surf, q):
            continue
        out = route(runtime, session, q, low)
        if out is not None:
            return out
    return None


def maybe_fallback_settings_cards(
    runtime: Any,
    session: Any,
    *,
    user_msg: str,
    staged_files: list[dict[str, Any]] | None = None,
    ignore_prior_tools: bool = False,
) -> list[dict[str, Any]]:
    """
    If a Settings turn produced zero tool calls and zero ui_cards, inspect explicit
    staged_files or clear onboarding phrasing and invoke the matching declarative tool.
    Returns list of newly emitted ui_cards (empty if none matched).
    `ignore_prior_tools` lets the claimed-card guard rerun routing when the model called tools but emitted no card.
    """
    if getattr(session, "ui_cards", None):
        return []
    if getattr(session, "tool_trace", None) and not ignore_prior_tools:
        return []

    staged = list(staged_files or [])
    if staged:
        last_sf = staged[-1] if isinstance(staged[-1], dict) else {}
        sid = str(last_sf.get("staging_id") or "").strip()
        kind = str(last_sf.get("detected_kind") or "").strip()
        if sid and kind == "google_client_secret":
            REGISTRY.dispatch(
                "settings_configure_google_oauth",
                {"staging_id": sid},
                runtime=runtime,
                session=session,
            )
            return list(getattr(session, "ui_cards", []) or [])
        if sid and kind == "env_secrets":
            REGISTRY.dispatch(
                "settings_stage_api_key_or_env",
                {"staging_id": sid},
                runtime=runtime,
                session=session,
            )
            return list(getattr(session, "ui_cards", []) or [])

    q = (user_msg or "").strip()
    if not q:
        return []

    # v0.7.11: device unlock (Touch ID / Windows Hello) intents go to the device unlock card BEFORE any generic
    # profile branch ("set up fingerprint unlock for my profile" used to answer with a bare profile list).
    if is_device_unlock_intent(q):
        m_prof = re.search(r"\bprofile\s+['\"]?([A-Za-z0-9_.\-]{2,40})['\"]?", q, re.IGNORECASE)
        wanted = m_prof.group(1) if m_prof and m_prof.group(1).lower() not in _DEVICE_UNLOCK_PROFILE_STOPWORDS else ""
        du_res = _fb_dispatch(
            "settings_get_device_unlock",
            {"profile_id": wanted} if wanted else {},
            runtime=runtime,
            session=session,
        )
        if session is not None and isinstance(du_res, dict) and du_res.get("ok"):
            pname = str(du_res.get("profile_name") or du_res.get("profile_id") or "")
            if du_res.get("needs_unlock"):
                session.fallback_reply_text = (
                    f"Touch ID and Windows Hello are turned on per profile. Unlock **{pname}** with its PIN in the card "
                    "below first, then use the device unlock card to open **Settings > Profiles** and confirm with your device."
                )
            else:
                session.fallback_reply_text = (
                    f"Touch ID and Windows Hello are turned on per profile in **Settings > Profiles**. Use the card below "
                    f"to open the device unlock control for **{pname}**, enter your PIN there, and confirm with your device. "
                    "Your PIN never goes through chat."
                )
        return list(getattr(session, "ui_cards", []) or [])

    # v0.7.11: mapped Settings surfaces (profile photo, shortcuts, lock, personalization, passwords, search engine,
    # history, notifications, language, indexing) beat the create / unlock / generic profile branches.
    routed = route_surface_intent(runtime, session, q)
    if routed is not None:
        return routed

    m_create_prof = re.search(
        r"\b(?:create|new|make|set\s*up)\s+(?:a\s+)?(?:[a-z]+\s+){0,2}profile(?:\s+(?:called|named))?\s+['\"]?([A-Za-z0-9_.\-]{2,40})['\"]?",
        q,
        re.IGNORECASE,
    )
    if m_create_prof:
        pname = m_create_prof.group(1)
        REGISTRY.dispatch(
            "settings_prepare_create_profile",
            {"profile_name": pname},
            runtime=runtime,
            session=session,
        )
        return list(getattr(session, "ui_cards", []) or [])

    if re.search(r"\b(create|new)\s+(?:a\s+)?profile\b", q, re.IGNORECASE):
        REGISTRY.dispatch(
            "settings_prepare_create_profile",
            {"profile_name": "default"},
            runtime=runtime,
            session=session,
        )
        return list(getattr(session, "ui_cards", []) or [])

    if re.search(r"\b(google|oauth|client[\s_-]*secret|gmail)\b", q, re.IGNORECASE) and re.search(
        r"\b(connect|add|link|sign\s*in|setup|set\s*up|configure|auth|work\s*email)\b",
        q,
        re.IGNORECASE,
    ):
        g_st = runtime.google_auth.get_status() if hasattr(runtime, "google_auth") else {}
        if g_st.get("configured") and getattr(runtime.passwords, "unlocked", False):
            REGISTRY.dispatch("settings_start_google_oauth", {}, runtime=runtime, session=session)
        else:
            session.ui_cards.append(
                {
                    "id": f"card_{secrets.token_hex(4)}",
                    "kind": "google_oauth_connect_card",
                    "title": "Connect a Google account",
                    "subtitle": (
                        "Attach or drop your Google Cloud client_secret_*.json file into the composer "
                        "(encrypted locally in vault.enc) to enable Google browser-tab sign-in."
                    ),
                    "data": {
                        "configured": bool(g_st.get("configured")),
                        "signed_in": bool(g_st.get("signed_in")),
                        "email": g_st.get("email") or "",
                        "masked_client_id": g_st.get("masked_client_id") or "",
                        "unlocked": bool(getattr(runtime.passwords, "unlocked", False)),
                    },
                }
            )
        return list(getattr(session, "ui_cards", []) or [])

    if re.search(r"\b(api\s*key|gemini|anthropic|claude|openai|mistral)\b", q, re.IGNORECASE) and re.search(
        r"\b(add|set|configure|update|save|enter)\b",
        q,
        re.IGNORECASE,
    ) and not (
        # v0.7.11 (E5): "set all model roles to mistral medium" is a role change, not an API key request.
        re.search(r"\b(?:models?|roles?|everywhere|chat|reader|planner|analyzer)\b", q, re.IGNORECASE)
        and not re.search(r"\b(?:api\s*key|key|token)\b", q, re.IGNORECASE)
    ):
        prov = "gemini"
        low = q.lower()
        if "anthropic" in low or "claude" in low:
            prov = "anthropic"
        elif "openai" in low or "gpt" in low:
            prov = "openai"
        elif "mistral" in low:
            prov = "mistral"
        REGISTRY.dispatch(
            "settings_stage_api_key_or_env",
            {"provider_id": prov},
            runtime=runtime,
            session=session,
        )
        return list(getattr(session, "ui_cards", []) or [])

    if re.search(r"\b(mail|email|imap|pop3)\s+account\b", q, re.IGNORECASE) and re.search(
        r"\b(add|set\s*up|setup|configure|connect)\b",
        q,
        re.IGNORECASE,
    ):
        REGISTRY.dispatch("settings_prepare_add_mail_account", {}, runtime=runtime, session=session)
        return list(getattr(session, "ui_cards", []) or [])

    m_lang = re.search(
        r"\b(?:translate|switch|set|change)\s+(?:the\s+)?(?:ui|interface|app|browser)?\s*language\s+(?:to|into)\s+([A-Za-z0-9_\-\s]{2,30})",
        q,
        re.IGNORECASE,
    ) or re.search(
        r"\btranslate\s+(?:the\s+)?(?:ui|interface|app|browser)\s+(?:to|into)\s+([A-Za-z0-9_\-\s]{2,30})",
        q,
        re.IGNORECASE,
    )
    if m_lang:
        raw_target = re.split(r"\b(?:using|with|via|please|now)\b", m_lang.group(1), maxsplit=1)[0].strip(" .!?\"'")
        if raw_target:
            if raw_target.lower() in ("en", "english"):
                REGISTRY.dispatch("settings_switch_language", {"language": "en"}, runtime=runtime, session=session)
            else:
                REGISTRY.dispatch("settings_prepare_language_translation", {"language": raw_target}, runtime=runtime, session=session)
            return list(getattr(session, "ui_cards", []) or [])

    low = q.lower()

    m_unlock_prof = re.search(
        r"\b(?:unlock|switch\s+to|open|load)\s+(?:my\s+)?profile(?:\s+(?:called|named))?\s+['\"]?([A-Za-z0-9_.\-]{2,40})['\"]?",
        q,
        re.IGNORECASE,
    )
    if m_unlock_prof:
        pname = m_unlock_prof.group(1)
        res = REGISTRY.dispatch(
            "settings_prepare_unlock_or_switch_profile",
            {"profile_id": pname},
            runtime=runtime,
            session=session,
        )
        cards = list(getattr(session, "ui_cards", []) or [])
        if not cards and res.get("error") and session is not None:
            session.fallback_reply_text = str(res["error"])
        return cards

    if re.search(r"\b(profiles?|vault)\b", low) and not re.search(r"\b(api\s*key|model|drive|mail|news)\b", low):
        prof_res = REGISTRY.dispatch("settings_list_profiles", {}, runtime=runtime, session=session)
        profiles = prof_res.get("profiles") or []
        active_id = str(prof_res.get("active_profile_id") or "")
        unlocked = bool(prof_res.get("unlocked"))
        if session is not None:
            if not profiles:
                REGISTRY.dispatch("settings_prepare_create_profile", {"profile_name": "default"}, runtime=runtime, session=session)
                return list(getattr(session, "ui_cards", []) or [])
            lines = [
                f"- **{p.get('name') or p.get('id')}** (`{p.get('id')}`)"
                + (" [unlocked]" if unlocked and p.get("id") == active_id else "")
                for p in profiles[:10]
            ]
            session.fallback_reply_text = (
                "Existing profiles:\n"
                + "\n".join(lines)
                + "\n\nSay **create profile <name>** or **unlock profile <name>** to open a card."
            )
        return list(getattr(session, "ui_cards", []) or [])

    if re.search(
        r"\b(auto[\s_-]*updates?|auto[\s_-]*check|background\s+(?:update|download)|app\s+updates?|check\s+for\s+updates?|install\s+update|update\s+(?:satz|browser|app))\b",
        low,
    ):
        disabling = bool(
            re.search(r"\b(off|disable|turn\s+off|stop|pause|don'?t|no\s+auto)\b", low)
        ) and not is_settings_question(q)
        enabling = bool(
            re.search(r"\b(on|enable|turn\s+on|start|resume|activate|yes)\b", low)
        ) and not disabling and not is_settings_question(q)
        wants_bg_only = bool(re.search(r"\bbackground\b", low)) and not bool(
            re.search(r"\b(check|checking)\b", low)
        )
        wants_check_only = bool(re.search(r"\bauto[\s_-]*check|update\s+check", low)) and not bool(
            re.search(r"\bdownload|background\b", low)
        )
        kwargs: dict[str, Any] = {}
        if disabling or enabling:
            val = not disabling
            kwargs["action"] = "configure"
            if wants_bg_only:
                kwargs["auto_download_updates"] = val
            elif wants_check_only:
                kwargs["auto_check_updates"] = val
            else:
                kwargs["auto_check_updates"] = val
                kwargs["auto_download_updates"] = val
        elif re.search(r"\b(check\s+for\s+updates?|check\s+(?:if|whether)|latest\s+version|check\s+now)\b", low):
            kwargs["action"] = "check"
        elif re.search(r"\b(install|restart\s+to\s+(?:install|update))\b", low):
            kwargs["action"] = "install"
        else:
            kwargs["action"] = "status"
        u_res = REGISTRY.dispatch("settings_manage_app_updates", kwargs, runtime=runtime, session=session)
        if session is not None:
            chk_lbl = "on" if u_res.get("auto_check_updates", True) else "off"
            dl_lbl = "on" if u_res.get("auto_download_updates", True) else "off"
            session.fallback_reply_text = (
                f"App update settings: automatic checking is **{chk_lbl}** and background downloads are **{dl_lbl}**.\n\n"
                "Use the App Updates card below to toggle either option, check for updates now, or install when ready."
            )
        return list(getattr(session, "ui_cards", []) or [])

    if re.search(r"\b(theme|dark\s+mode|light\s+mode|system\s+theme|floating\s+layout|flush\s+layout|appearance)\b", low):
        app_kwargs: dict[str, Any] = {}
        if re.search(r"\bdark\b", low):
            app_kwargs["theme"] = "dark"
        elif re.search(r"\blight\b", low):
            app_kwargs["theme"] = "light"
        elif re.search(r"\bsystem\b", low):
            app_kwargs["theme"] = "system"
        if re.search(r"\bflush\b", low):
            app_kwargs["layout"] = "flush"
        elif re.search(r"\bfloating\b", low):
            app_kwargs["layout"] = "floating"
        a_res = REGISTRY.dispatch("settings_manage_appearance", app_kwargs, runtime=runtime, session=session)
        if session is not None:
            session.fallback_reply_text = (
                f"Appearance settings: theme is **{a_res.get('theme', 'system')}** and layout is **{a_res.get('layout', 'floating')}**."
            )
        return list(getattr(session, "ui_cards", []) or [])

    if re.search(
        r"\b(bug\s*report|report\s+(?:a\s+)?bug|feature\s+request|send\s+feedback|telemetry|diagnostics?|routing\s+policy|effort\s+routing)\b",
        low,
    ):
        if re.search(r"\breset\b", low) and re.search(r"\b(routing|telemetry|signals)\b", low):
            REGISTRY.dispatch(
                "settings_manage_telemetry_and_feedback",
                {"action": "reset_routing"},
                runtime=runtime,
                session=session,
            )
            if session is not None:
                session.fallback_reply_text = "Confirm below to clear learned adaptive routing signals."
            return list(getattr(session, "ui_cards", []) or [])

        tf_action = "status"
        fb_kind = "bug"
        if re.search(r"\b(bug\s*report|report\s+(?:a\s+)?bug|feature\s+request|send\s+feedback|support)\b", low):
            tf_action = "open_feedback"
            if "feature" in low:
                fb_kind = "feature"
            elif "support" in low:
                fb_kind = "support"
        elif re.search(r"\brouting\b", low):
            tf_action = "routing_status"
        tf_res = REGISTRY.dispatch(
            "settings_manage_telemetry_and_feedback",
            {"action": tf_action, "feedback_kind": fb_kind},
            runtime=runtime,
            session=session,
        )
        if session is not None:
            tel_meta = tf_res.get("telemetry") or {}
            rt_meta = tf_res.get("routing") or {}
            session.fallback_reply_text = (
                "Telemetry, routing & feedback summary:\n"
                f"- Local telemetry events: {tel_meta.get('total_events', 0)} ({tel_meta.get('error_events', 0)} errors)\n"
                f"- Hosted sync: {'enabled' if tel_meta.get('hosted_sync_enabled') else 'off'}\n"
                f"- Adaptive routing signals: {rt_meta.get('total_signals', 0)} across {rt_meta.get('rules_count', 0)} query types\n"
                f"- Feedback target: `{tf_res.get('feedback_email', 'ngorshkov@proton.me')}`"
            )
        return list(getattr(session, "ui_cards", []) or [])

    if re.search(r"\b(auto[\s_-]*translate|known\s+languages?|content\s+translation)\b", low):
        ct_kwargs: dict[str, Any] = {}
        # v0.7.11: a question ("is auto translate on for mail?") reads the state; it never flips it.
        disabling = bool(re.search(r"\b(off|disable|turn\s+off|stop)\b", low)) and not is_settings_question(q)
        enabling = bool(re.search(r"\b(on|enable|turn\s+on)\b", low)) and not disabling and not is_settings_question(q)
        if disabling or enabling:
            val = not disabling
            if "mail" in low:
                ct_kwargs["auto_translate_mail"] = val
            if "news" in low:
                ct_kwargs["auto_translate_news"] = val
            if "promo" in low:
                ct_kwargs["mail_include_promos_pings"] = val
            if not ct_kwargs:
                ct_kwargs["auto_translate_mail"] = val
                ct_kwargs["auto_translate_news"] = val
        ct_res = REGISTRY.dispatch("settings_manage_content_translation", ct_kwargs, runtime=runtime, session=session)
        if not ct_res.get("ok") and session is not None:
            session.fallback_reply_text = str(ct_res.get("error") or "Unlock your profile to manage content translation.")
        return list(getattr(session, "ui_cards", []) or [])

    is_news_topic_or_source_ask = bool(
        re.search(
            r"\b(topic|topics|feed|feeds|rss|source|sources|outlet|outlets|follow|following|track|tracking|subscribe|perspectives?)\b",
            low,
        )
    ) and not bool(
        re.search(
            r"\b(news\s+reader|news\s+analyzer|news\s+planner|reader\s+model|chat\s+model|planner\s+model|web\s+model|reading\s+model)\b",
            low,
        )
    )

    if (
        not is_news_topic_or_source_ask
        and re.search(r"\b(model|models|gemma|planck|hertz|llm|hugging\s*face|local\s+model|gemini|claude|openai|gpt|mistral|anthropic)\b", low)
    ):
        m_role_verb = re.search(
            r"\b(?:change|set|switch|use|update|make|assign)\b",
            low,
        )
        m_role_noun = re.search(
            r"\b(?:model|models|chat|reading|reader|planner|web\s+answer|news\s+reader|news\s+analyzer|news\s+planner|analyzer)\b",
            low,
        )
        if m_role_verb and (m_role_noun or ALL_ROLES_ASK_RE.search(q)) and not re.search(r"\b(?:api\s*key|key|download|install|remove|clear|delete)\b", low):
            target_spec = ""
            m_to = re.search(
                r"\b(?:to|into)\s+([A-Za-z0-9_.:/()+\s-]{2,80}?)(?:\s*(?:please|now|[.!]|$|\band\s+use\b))",
                q,
                re.IGNORECASE,
            )
            if m_to:
                target_spec = m_to.group(1).strip()
            else:
                m_use_for = re.search(
                    r"\b(?:use|switch\s+to)\s+([A-Za-z0-9_.:/()+\s-]{2,60}?)\s+(?:for|as)\s+(?:my\s+)?(.+)$",
                    q,
                    re.IGNORECASE,
                )
                if m_use_for:
                    target_spec = m_use_for.group(1).strip()
                else:
                    m_every = re.search(
                        r"\b(?:use|switch\s+to)\s+([A-Za-z0-9_.:/()+\s-]{2,60}?)\s+(?:everywhere|for\s+everything|across|in\s+all|on\s+all)\b",
                        q,
                        re.IGNORECASE,
                    )
                    if m_every:
                        target_spec = m_every.group(1).strip()

            if target_spec:
                role_kwargs: dict[str, str] = {}
                wants_all = bool(re.search(r"\ball\s+(?:my\s+)?models?\b|\bevery\s+role\b", low)) or bool(ALL_ROLES_ASK_RE.search(q))
                if wants_all or re.search(r"\b(?:chat|primary|conversation)\b", low):
                    role_kwargs["chat_model"] = target_spec
                if wants_all or re.search(r"\b(?:reading|reader)\b", low) and not re.search(r"\bonly\s+news\s+reader\b", low):
                    role_kwargs["reader_model"] = target_spec
                if re.search(r"\bnews\s+reader\b", low) and "reader_model" not in role_kwargs:
                    role_kwargs["news_reader_model"] = target_spec
                if wants_all or re.search(r"\b(?:planner|news\s+planner)\b", low):
                    role_kwargs["planner_model"] = target_spec
                if wants_all or re.search(r"\b(?:web|web\s+answer)\b", low):
                    role_kwargs["web_model"] = target_spec
                if re.search(r"\b(?:analyzer|news\s+analyzer)\b", low) and "chat_model" not in role_kwargs:
                    role_kwargs["news_analyzer_model"] = target_spec
                if not role_kwargs:
                    if re.search(r"\bmodels\b", low):
                        role_kwargs["chat_model"] = target_spec
                        role_kwargs["reader_model"] = target_spec
                    else:
                        role_kwargs["chat_model"] = target_spec

                if wants_all:
                    # v0.7.11 (E5): "all roles" means all seven configurable roles, not four.
                    role_kwargs = {"all_roles_model": target_spec}
                upd_res = _fb_dispatch("settings_set_model_roles", role_kwargs, runtime=runtime, session=session)
                if session is not None:
                    if upd_res.get("ok"):
                        roles_saved = upd_res.get("roles") or {}
                        lines_ok = ["Updated model routing (saved to Satz settings):"]
                        if "all_roles_model" in role_kwargs:
                            role_kwargs.update({k: target_spec for k in ("chat_model", "reader_model", "news_reader_model",
                                                                         "planner_model", "web_model", "news_analyzer_model")})
                            lines_ok.append(f"- News capture: `{roles_saved.get('news_capture', '')}`")
                            missed = upd_res.get("roles_not_matching") or {}
                            if missed:
                                lines_ok.append("- Not changed: " + ", ".join(f"{k} (`{v}`)" for k, v in missed.items()))
                        if "chat_model" in role_kwargs:
                            lines_ok.append(f"- Chat / News analyzer: `{roles_saved.get('chat', '')}`")
                        if "reader_model" in role_kwargs:
                            lines_ok.append(f"- Reader / News reader: `{roles_saved.get('reader', '')}`")
                        if "news_reader_model" in role_kwargs:
                            lines_ok.append(f"- News reader: `{roles_saved.get('news_reader', '')}`")
                        if "planner_model" in role_kwargs:
                            lines_ok.append(f"- News planner: `{roles_saved.get('news_planner', '')}`")
                        if "web_model" in role_kwargs:
                            lines_ok.append(f"- Web answer: `{roles_saved.get('web_answer', '')}`")
                        if "news_analyzer_model" in role_kwargs:
                            lines_ok.append(f"- News analyzer: `{roles_saved.get('news_analyzer', '')}`")
                        session.fallback_reply_text = "\n".join(lines_ok)
                    else:
                        session.fallback_reply_text = (
                            f"Could not update model roles: {upd_res.get('error') or 'Unknown model.'}"
                        )
                return list(getattr(session, "ui_cards", []) or [])

        m_res = REGISTRY.dispatch("settings_get_model_roles", {}, runtime=runtime, session=session)
        roles = m_res.get("roles") or {}
        provs = [p for p in (m_res.get("cloud_providers") or []) if p.get("configured")]
        prov_txt = (
            ", ".join(f"{p.get('id')} ({len(p.get('models') or [])} models)" for p in provs)
            if provs
            else "none configured"
        )
        if session is not None:
            session.fallback_reply_text = (
                "Current model routing:\n"
                f"- Chat: `{roles.get('chat', 'planck3 (web)')}` (effective: `{roles.get('effective_chat', roles.get('chat', 'planck3 (web)'))}`)\n"
                f"- Web answers: `{roles.get('web_answer', 'planck3 (web)')}`\n"
                f"- Reader: `{roles.get('reader', 'planck (reader)')}`\n"
                f"- News reader: `{roles.get('news_reader', roles.get('reader', 'planck (reader)'))}`\n"
                f"- News analyzer: `{roles.get('news_analyzer', 'template')}`\n"
                f"- Cloud providers: {prov_txt}\n\n"
                "Open **Settings -> Models** to download/link Gemma or another local model, or say **add gemini api key** to configure cloud chat."
            )
        return list(getattr(session, "ui_cards", []) or [])

    if re.search(r"\b(drive|drives|google\s+drive|onedrive)\b", low):
        d_res = REGISTRY.dispatch("settings_get_summary", {"section": "drives"}, runtime=runtime, session=session)
        drv = d_res.get("drives") or {}
        if session is not None:
            session.fallback_reply_text = (
                "Cloud Drives status:\n"
                f"- Vault unlocked: {'yes' if drv.get('unlocked') else 'no'}\n"
                f"- Google Drive ready: {'yes' if drv.get('google_drive_ready') else 'no'}"
                + (f" ({drv.get('google_email')})" if drv.get("google_email") else "")
                + "\n"
                f"- OneDrive ready: {'yes' if drv.get('onedrive_signed_in') else 'no'}"
                + (f" ({drv.get('onedrive_email')})" if drv.get("onedrive_email") else "")
                + f"\n- Indexed files: {drv.get('indexed_count', 0)} / {drv.get('total_files', 0)}\n\n"
                "To connect Google Drive, say **connect google** or attach your `client_secret_*.json` file. For OneDrive, open the **Drives** tab in the left rail or **Settings -> Cloud Drives**."
            )
        return list(getattr(session, "ui_cards", []) or [])

    if re.search(r"\b(provider|providers|search\s+api)\b", low):
        p_res = REGISTRY.dispatch("settings_list_providers", {}, runtime=runtime, session=session)
        cats = p_res.get("categories") or []
        if session is not None:
            cat_lines = []
            for c in cats[:6]:
                ready_p = [str(p.get("display_name") or p.get("id")) for p in (c.get("providers") or []) if p.get("auth_ready")]
                total_p = len(c.get("providers") or [])
                cat_lines.append(
                    f"- **{c.get('label') or c.get('id')}**: {total_p} provider(s)"
                    + (f" (ready: {', '.join(ready_p)})" if ready_p else "")
                )
            session.fallback_reply_text = (
                "Action Providers:\n"
                + ("\n".join(cat_lines) if cat_lines else "- No provider categories found.")
                + "\n\nOpen **Settings -> Action Providers** to add credentials or infer a site provider."
            )
        return list(getattr(session, "ui_cards", []) or [])

    # News Settings unified intents (topics, RSS feeds, trust overrides, followed stories, perspectives, feed sync)
    news_handled = _dispatch_news_settings_rules(
        runtime,
        session,
        q=q,
        low=low,
        allow_bare_url_and_onboarding=False,
    )
    if news_handled is not None:
        return news_handled

    if re.search(
        r"\b(capabilit|what\s+(?:settings?\s+)?can\s+you\s+(?:do|change|configure|manage)|list\s+(?:all\s+)?(?:settings\s+)?(?:tools|mcp)|settings\s+mcp)\b",
        low,
    ):
        cap_res = _fb_dispatch("settings_list_capabilities", {"domain": "all"}, runtime=runtime, session=session)
        tools_list = cap_res.get("tools") or []
        settings_names = [t["name"] for t in tools_list if t.get("domain") == "settings"]
        news_names = [t["name"] for t in tools_list if t.get("domain") == "news_settings"]
        if session is not None:
            session.fallback_reply_text = (
                f"Unified Settings MCP & Tool Capabilities ({len(tools_list)} total, "
                f"{cap_res.get('mcp_safe_tools_count', 0)} read-only MCP-safe):\n"
                f"- Manual Tabs: **Chat**, **Manual Browser Settings**, **Manual News Settings**\n"
                f"- Browser Settings tools ({len(settings_names)}): {', '.join(f'`{n}`' for n in settings_names[:14])}\n"
                f"- News Settings tools ({len(news_names)}): {', '.join(f'`{n}`' for n in news_names[:14])}"
            )
        return list(getattr(session, "ui_cards", []) or [])

    # Safe catch-all Settings summary + command guide so Planck-only Settings chat never returns empty output
    sum_res = REGISTRY.dispatch("settings_get_summary", {"section": "all"}, runtime=runtime, session=session)
    prof_info = sum_res.get("profiles") or {}
    models_info = (sum_res.get("models") or {}).get("roles") or {}
    mail_info = sum_res.get("mail") or {}
    oauth_info = sum_res.get("google_oauth") or {}
    upd_info = sum_res.get("updates") or {}
    app_info = sum_res.get("appearance") or {}
    news_info = sum_res.get("news") or {}
    if session is not None:
        stories_n = int(news_info.get("followed_stories_count") or 0)
        # v0.7.11 (E4): the header names the real chat model (a cloud turn used to say "Planck local mode").
        chat_model = str(getattr(session, "active_model_id", "") or models_info.get("effective_chat") or models_info.get("chat") or "planck3 (web)")
        if chat_model.lower().startswith("planck"):
            mode_label = "Planck local mode"
        elif "(cloud)" in chat_model.lower() or getattr(session, "is_cloud_session", False):
            mode_label = f"cloud model {chat_model}"
        else:
            mode_label = f"local model {chat_model}"
        session.fallback_reply_text = (
            f"Satz Settings ({mode_label}):\n"
            f"- Profile unlocked: {'yes' if prof_info.get('unlocked') else 'no'}"
            + (f" (`{prof_info.get('active_profile_id')}`)" if prof_info.get('active_profile_id') else "")
            + "\n"
            f"- Chat / Web model: `{models_info.get('effective_chat') or models_info.get('chat') or 'planck3 (web)'}`\n"
            f"- Auto-updates: check={'on' if upd_info.get('auto_check_updates', True) else 'off'}, bg download={'on' if upd_info.get('auto_download_updates', True) else 'off'}\n"
            f"- Appearance: theme `{app_info.get('ui_theme', 'system')}`, layout `{app_info.get('ui_layout', 'floating')}`\n"
            f"- Mail accounts: {len(mail_info.get('accounts') or [])}\n"
            f"- Google OAuth: {'signed in' if oauth_info.get('signed_in') else ('configured' if oauth_info.get('configured') else 'not configured')}\n"
            f"- News: {news_info.get('active_topics_count', 0)} active topic(s), {news_info.get('enabled_feeds_count', 0)} enabled feed(s), "
            f"{news_info.get('personal_overrides_count', 0)} trust override(s), {stories_n} followed stor{'y' if stories_n == 1 else 'ies'}\n\n"
            "Try commands like:\n"
            "- **turn off auto updates**, **disable background update downloads**, or **check for updates**\n"
            "- **switch to dark mode**, **open bug report**, or **telemetry status**\n"
            "- **create profile <name>**, **add a profile photo**, **add gemini api key**, or **add mail account**\n"
            "- **keyboard shortcuts**, **clear my history from today**, or **which search engine does the agent use?**\n"
            "- **check models**, **check drives**, or **translate interface to German**\n"
            "- **add climate policy topic**, **suggest news sources**, **trust bbc.com 8**, or **sync news feeds**"
        )
    return list(getattr(session, "ui_cards", []) or [])


_TOPIC_ADD_VERB_RE = re.compile(r"\b(?:add|follow|track|monitor|watch|subscribe\s+to|start\s+following|interested\s+in)\b", re.I)
_TOPIC_NOUN_RE = re.compile(r"\b(?:topics?|interests?|beats?|subjects?|i\s+follow|to\s+follow|to\s+track)\b", re.I)
_SOURCE_NOUN_RE = re.compile(r"\b(?:sources?|feeds?|rss|outlets?|papers?|newspapers?)\b", re.I)
_STORY_FOLLOW_RE = re.compile(
    r"\b(?:follow|track|pin|keep\s+(?:me\s+)?(?:posted|updated)\s+on)\s+(?:the\s+)?(?P<title>[^,.;\n]{3,90}?)\s+(?:story|saga|case|coverage|developments?)\b",
    re.I,
)
_COMPARE_RE = re.compile(
    r"\bcompare\s+(?:the\s+)?(?:perspectives?|coverage|framing|viewpoints?)\s+(?:on|of|about|around)\s+(?P<topic>[^.;\n]{2,90})",
    re.I,
)
_TOPIC_FILLER_RE = re.compile(
    r"^\s*(?:please\s+|pls\s+|can\s+you\s+|could\s+you\s+|i\s+(?:also\s+)?(?:want|would\s+like|'d\s+like)\s+(?:to\s+)?)*"
    r"(?:also\s+)?(?:add|follow|track|monitor|watch|include|subscribe\s+to|start\s+following)?\s*",
    re.I,
)
_TOPIC_TAIL_RE = re.compile(
    r"\s*(?:(?:in)?to|in|on|as)\s+(?:the\s+)?(?:topics?|interests?|beats?)(?:\s+(?:i|to)\s+(?:follow|track))?\s*$|\s+(?:to\s+)?(?:my\s+)?topics?\s*$",
    re.I,
)
_EXAMPLE_SPLIT_RE = re.compile(r"\b(?:especially|esp\.?|e\.\s?g\.?|eg\.?|such\s+as|like|including|incl\.?|for\s+example|in\s+particular)\b", re.I)
_KEYWORD_NOISE = {
    "new", "general", "topics", "topic", "around", "updates", "update", "things", "stuff",
    "some", "the", "and", "in", "on", "especially", "esp", "such", "as", "like",
    "including", "incl", "particular", "follow", "following", "track", "tracking",
    "to", "news", "monitor", "watch", "culture",
}


def _clean_keyword_phrase(raw: str) -> str:
    words = [w for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9'\-]*", raw) if w.lower() not in _KEYWORD_NOISE]
    return " ".join(words).strip()[:48]


def parse_multi_topic_request(text: str) -> list[dict[str, Any]]:
    """
    v0.22 N1: deterministic multi-topic parser used when the cloud model is unavailable.
    Splits clauses on `.` `;` newlines, strips filler ("please add ... into topics I follow"), fixes typos
    (`hitstory` -> `history`), maps each clause to a curated beat (word-boundary), and keeps clause examples
    ("especially RPG games and 4x strategy games", "e.g. scaleups and funding rounds") as per-topic keywords.
    """
    from satz_tools.news_settings import clean_topic_text, match_catalog_topic

    cleaned = clean_topic_text(text)
    # Normalize abbreviations first so their periods never split clauses ("e.g. scaleups", "esp. sci-fi").
    cleaned = re.sub(r"\be\.\s?g\.?(?=\s|,|$)", " such as ", cleaned, flags=re.I)
    cleaned = re.sub(r"\bi\.\s?e\.?(?=\s|,|$)", " such as ", cleaned, flags=re.I)
    cleaned = re.sub(r"\b(?:esp|incl|approx|etc)\.(?=\s|,|\)|$)", lambda m: {"esp.": "especially", "incl.": "including"}.get(m.group(0).lower(), " "), cleaned, flags=re.I)
    cleaned = re.sub(r"\(([^)]*)\)", r", especially \1", cleaned)
    clauses = [c.strip() for c in re.split(r"[.;\n]+(?=\s|$)|[.;\n]+", cleaned) if c and c.strip()]
    out: list[dict[str, Any]] = []
    by_name: dict[str, dict[str, Any]] = {}
    for clause in clauses:
        cl = _TOPIC_FILLER_RE.sub("", clause, count=1)
        cl = _TOPIC_TAIL_RE.sub("", cl).strip(" ,:-")
        if len(cl) < 3 or _SOURCE_NOUN_RE.search(cl) or _STORY_FOLLOW_RE.search(clause) or _COMPARE_RE.search(clause):
            continue
        if re.search(r"\b(?:trust|score|weight)\b", cl, re.I):
            continue
        parts = _EXAMPLE_SPLIT_RE.split(cl, maxsplit=1)
        head = parts[0].strip(" ,:-")
        examples_raw = parts[1] if len(parts) > 1 else ""
        examples = [
            kw for kw in (_clean_keyword_phrase(x) for x in re.split(r",|\band\b|\bor\b|/", examples_raw)) if kw and len(kw) >= 2
        ]
        cat = match_catalog_topic(cl)
        if cat:
            name = cat["name"]
            kw_pool = [*examples, *cat["keywords"]]
        else:
            head_kw = _clean_keyword_phrase(head)
            if not head_kw:
                continue
            name = " ".join(w if w.isupper() else w[:1].upper() + w[1:] for w in head_kw.split()[:5])
            kw_pool = [head_kw.lower(), *examples]
        key = name.lower()
        if key in by_name:
            existing = by_name[key]["keywords"]
            for kw in kw_pool:
                if kw.lower() not in {e.lower() for e in existing}:
                    existing.append(kw)
            by_name[key]["keywords"] = existing[:10]
            continue
        dedup: list[str] = []
        for kw in kw_pool:
            if kw and kw.lower() not in {d.lower() for d in dedup}:
                dedup.append(kw)
        spec = {"name": name, "keywords": dedup[:10]}
        by_name[key] = spec
        out.append(spec)
    return out[:12]


_SUGGESTION_ASK_RE = re.compile(
    r"\b(?:suggest|recommend|recommendations?|ideas?|what\s+(?:should|could|can|topics?)|which\s+topics?|any\s+(?:good\s+)?topics?|give\s+me\s+(?:some\s+)?topics?)\b",
    re.I,
)


def _looks_like_topic_add(q: str) -> bool:
    if not _TOPIC_ADD_VERB_RE.search(q):
        return False
    if _SUGGESTION_ASK_RE.search(q):
        return False
    if _TOPIC_NOUN_RE.search(q):
        return True
    clauses = [c for c in re.split(r"[.;\n]+", q) if len(c.strip()) >= 3]
    return len(clauses) >= 3 and not _SOURCE_NOUN_RE.search(q)


def maybe_fallback_news_settings_multi_intent(runtime: Any, session: Any, *, user_msg: str) -> bool:
    """Handles explicit multi-intent News Settings prompts (topics + trust + story follow + perspectives). True if handled."""
    q = (user_msg or "").strip()
    low = q.lower()
    handled = False

    m_story = _STORY_FOLLOW_RE.search(q)
    m_compare = _COMPARE_RE.search(q)
    m_trust = re.search(
        r"\b(?:trust|score|weight)\b[^.;\n]*?\b([a-z0-9.-]+\.[a-z]{2,}|tagesschau|spiegel|euronews|meduza|lemonde|reuters|bbc|guardian|dw|npr|arxiv)\b(?:\s*(?:to|at|=|:)?\s*(\d+(?:\.\d+)?))?",
        q,
        re.IGNORECASE,
    )
    topic_specs = parse_multi_topic_request(q) if _looks_like_topic_add(q) else []
    intents = sum(1 for x in (m_story, m_compare, m_trust, topic_specs) if x)
    if intents == 0 or (intents == 1 and m_trust and not topic_specs):
        return False

    if m_trust:
        score_s = m_trust.group(2)
        reset_flag = bool(re.search(r"\b(reset|clear|default|remove\s+override)\b", low))
        _fb_dispatch(
            "news_settings_set_source_trust",
            {
                "domain": m_trust.group(1),
                "personal_score": float(score_s) if score_s is not None and not reset_flag else None,
                "reset": reset_flag,
            },
            runtime=runtime,
            session=session,
        )
        handled = True

    if topic_specs:
        _fb_dispatch(
            "news_settings_manage_topic",
            {"action": "add", "topics": topic_specs},
            runtime=runtime,
            session=session,
        )
        _fb_dispatch(
            "news_settings_suggest_sources",
            {"topics": [t["name"] for t in topic_specs], "query": q, "discover_live": True},
            runtime=runtime,
            session=session,
        )
        handled = True

    story_title = ""
    if m_story:
        story_title = m_story.group("title").strip(" ,")
        _fb_dispatch(
            "news_settings_manage_followed_story",
            {"action": "follow", "title": story_title},
            runtime=runtime,
            session=session,
        )
        handled = True

    if m_compare:
        cmp_topic = m_compare.group("topic").strip(" ,")
        if re.fullmatch(r"(?:it|that|this|them|that\s+story|this\s+story)", cmp_topic, re.I) and story_title:
            cmp_topic = story_title
        _fb_dispatch(
            "news_settings_compare_perspectives",
            {"topic": cmp_topic},
            runtime=runtime,
            session=session,
        )
        handled = True
    return handled


_NS_STATUS_OBJ = r"(?:topics?|sources?|feeds?|outlets?|stories|settings|subscriptions?|interests?)"


def is_news_settings_status_question(text: str) -> bool:
    """
    True for questions about the user's current News settings ("what topics am I tracking?", "show my sources",
    "list my followed stories", "what am I following"). Requests for NEW ideas ("what topics should I track?",
    "suggest topics") are not status questions.
    """
    low = (text or "").strip().lower()
    if not low:
        return False
    if re.search(r"\b(?:should|could|would|recommend|suggest|ideas?|new|more|else|other)\b", low):
        return False
    if re.search(r"\b(?:show|list|display|view|see)\s+(?:me\s+)?(?:all\s+)?(?:of\s+)?my\b", low):
        return True
    if re.search(rf"\bmy\s+(?:current\s+|tracked\s+|followed\s+|enabled\s+)?{_NS_STATUS_OBJ}\b", low) and re.search(
        r"\b(?:what|which|show|list|are|is|how\s+many)\b", low
    ):
        return True
    if re.search(
        r"\b(?:what|which|how\s+many)\b.*\b(?:am\s+i|do\s+i|i'?m|i\s+am|i\s+have|have\s+i)\b.*\b(?:track|tracking|follow|following|subscribed|subscribe|using|enabled|monitor|monitoring)",
        low,
    ):
        return True
    if re.search(r"\b(?:currently|already)\s+(?:tracked|tracking|followed|following|enabled)\b", low):
        return True
    # terse noun-phrase asks: "my current topics?", "tracked topics", "my sources"
    if re.fullmatch(rf"\s*(?:my\s+)?(?:current\s+|tracked\s+|followed\s+|enabled\s+)?{_NS_STATUS_OBJ}\s*[?.!]*\s*", low) and re.search(
        r"\b(?:my|current|tracked|followed|enabled)\b", low
    ):
        return True
    return False


def _dispatch_news_settings_rules(
    runtime: Any,
    session: Any,
    *,
    q: str,
    low: str,
    allow_bare_url_and_onboarding: bool,
) -> list[dict[str, Any]] | None:
    """Shared deterministic News Settings router used by both unified `settings` and legacy `news_settings`."""
    # 0. v0.22 N1: explicit multi-intent requests (multi-topic adds + dynamic sources, trust, story follow, perspectives)
    if maybe_fallback_news_settings_multi_intent(runtime, session, user_msg=q):
        return list(getattr(session, "ui_cards", []) or [])

    # 0b. v0.24 Bug A: status questions about the user's OWN settings ("what topics am I tracking", "show my topics",
    # "which sources do I follow") are answered from the stored state, never routed to suggestions.
    if is_news_settings_status_question(q):
        _fb_dispatch("news_settings_get_summary", {"focus": "all"}, runtime=runtime, session=session)
        return list(getattr(session, "ui_cards", []) or [])

    # 0c. v0.24: "add / follow the source from this page" -> source suggestions for the referenced page's domain.
    if re.search(r"\bthis\s+(?:tab|page|site|article)\b", low) and re.search(
        r"\b(?:source|sources|feed|feeds|outlet|rss|site)\b", low
    ):
        page_dom = ""
        for src in getattr(session, "combined_sources", None) or getattr(session, "hydrated_sources", None) or []:
            page_dom = str(src.get("domain") or "").strip()
            if page_dom:
                break
        if page_dom:
            _fb_dispatch("news_settings_suggest_sources", {"query": page_dom}, runtime=runtime, session=session)
            return list(getattr(session, "ui_cards", []) or [])

    # 0d. v0.28: explicit interest-driven feed capture or batch enable/pause across categories/queries
    if re.search(
        r"\b(?:auto[- ]?capture|capture\s+(?:matching\s+|interest[- ]?driven\s+)?(?:feeds?|sources?)|match\s+(?:my\s+)?(?:interests?|topics?)\s+(?:to\s+)?(?:feeds?|sources?)|sync\s+(?:matching|interest[- ]?driven)\s+(?:feeds?|sources?))\b",
        low,
    ):
        _fb_dispatch(
            "news_settings_capture_interest_sources",
            {"action": "capture_interests", "discover_live": True, "refresh": True},
            runtime=runtime,
            session=session,
        )
        return list(getattr(session, "ui_cards", []) or [])

    # 0e. v0.34: immediate RSS feed sync ("sync news feeds", "refresh feeds", "pull rss feeds")
    if re.search(
        r"\b(?:sync|refresh|fetch|pull|re-?sync)\s+(?:all\s+|my\s+)?(?:news\s+)?(?:feeds?|rss)\b",
        low,
    ) or re.search(
        r"\b(?:sync|refresh)\s+(?:all\s+|my\s+)?news\s+(?:sources?|outlets?)\b",
        low,
    ):
        _fb_dispatch(
            "news_settings_capture_interest_sources",
            {"action": "sync_feeds"},
            runtime=runtime,
            session=session,
        )
        return list(getattr(session, "ui_cards", []) or [])

    m_batch = re.search(
        r"\b(?P<verb>enable|resume|unpause|pause|disable|mute)\s+all(?:\s+(?P<filter>[a-z0-9_.\- ]{2,40}?))?\s+(?:feeds?|sources?|outlets?|rss)\b",
        low,
    )
    if m_batch:
        verb = m_batch.group("verb")
        flt = re.sub(r"^(?:the|matching|eligible|available)\s+", "", (m_batch.group("filter") or "").strip()).strip()
        known_cats = {
            "independent",
            "science",
            "health_reference",
            "encyclopedia",
            "news_eu",
            "news_us_uk",
            "tech",
            "official",
            "wire",
        }
        cat = flt if flt in known_cats else ""
        qry = "" if cat else flt
        act = "pause_filtered" if verb in ("pause", "disable", "mute") else "enable_filtered"
        _fb_dispatch(
            "news_settings_capture_interest_sources",
            {"action": act, "category": cat, "query": qry},
            runtime=runtime,
            session=session,
        )
        return list(getattr(session, "ui_cards", []) or [])

    # 1. Trust adjustment / inspection on a domain (e.g. "trust bbc.com 9", "set trust on rt.com to 2", "reset trust tagesschau")
    m_trust = re.search(
        r"\b(?:trust|score|weight)\b.*?\b([a-z0-9.-]+\.[a-z]{2,}|tagesschau|spiegel|euronews|meduza|lemonde|reuters|bbc|guardian|dw|npr|arxiv)\b(?:\s*(?:to|at|=|:)?\s*(\d+(?:\.\d+)?))?",
        q,
        re.IGNORECASE,
    )
    if m_trust:
        dom = m_trust.group(1)
        score_s = m_trust.group(2)
        reset_flag = bool(re.search(r"\b(reset|clear|default|remove\s+override)\b", low))
        _fb_dispatch(
            "news_settings_set_source_trust",
            {
                "domain": dom,
                "personal_score": float(score_s) if score_s is not None and not reset_flag else None,
                "reset": reset_flag,
            },
            runtime=runtime,
            session=session,
        )
        return list(getattr(session, "ui_cards", []) or [])

    # 1b. Followed stories list / summary
    if re.search(r"\b(?:followed\s+stor(?:y|ies)|stories\s+(?:i|am)\s+follow)\b", low):
        _fb_dispatch("news_settings_manage_followed_story", {"action": "list"}, runtime=runtime, session=session)
        return list(getattr(session, "ui_cards", []) or [])

    # 2. Ambiguous or explicit topic suggestions (check before generic "news" keyword so "suggest news topics" hits topics)
    if re.search(r"\b(suggest|recommend|ideas|good|interesting|what|which)\b", low) and re.search(
        r"\b(topic|topics|subject|subjects|interest|interests|follow|track|beat|beats)\b",
        low,
    ) and not re.search(r"\b(source|sources|feed|feeds|outlet|outlets|paper|papers|rss)\b", low):
        _fb_dispatch("news_settings_suggest_topics", {"interest_hint": q}, runtime=runtime, session=session)
        return list(getattr(session, "ui_cards", []) or [])

    # 3. Ambiguous or explicit source suggestions / list (e.g. "suggest sources", "good German outlets", "show my sources")
    if re.search(r"\b(suggest|recommend|ideas|good|list|show|what|which|find)\b", low) and re.search(
        r"\b(source|sources|feed|feeds|outlet|outlets|paper|papers|rss|news)\b",
        low,
    ):
        _fb_dispatch("news_settings_suggest_sources", {"query": q}, runtime=runtime, session=session)
        return list(getattr(session, "ui_cards", []) or [])

    # 4. Explicit feed URL addition
    m_url = re.search(r"(https?://[^\s]+)", q, re.IGNORECASE)
    if m_url and (
        allow_bare_url_and_onboarding
        or re.search(r"(?:rss|atom|feed|\.xml)", m_url.group(1), re.IGNORECASE)
        or re.search(r"\b(?:feed|rss|atom|xml|news|source|outlet|subscribe|follow)\b", low)
    ):
        _fb_dispatch(
            "news_settings_manage_source_feed",
            {"action": "add", "feed_url": m_url.group(1)},
            runtime=runtime,
            session=session,
        )
        return list(getattr(session, "ui_cards", []) or [])

    # 5. Summary / status inspection
    summary_re = (
        r"\b(summary|status|overview|current|show\s+settings|my\s+(?:topics|sources))\b"
        if allow_bare_url_and_onboarding
        else r"\b(news\s+settings?|news\s+summary|news\s+status|my\s+(?:topics|sources|feeds)|followed\s+stories)\b"
    )
    if re.search(summary_re, low):
        _fb_dispatch("news_settings_get_summary", {"focus": "all"}, runtime=runtime, session=session)
        return list(getattr(session, "ui_cards", []) or [])

    if allow_bare_url_and_onboarding:
        # 6. Fallback for short general prompts when empty/onboarding: suggest both topics & sources
        _fb_dispatch("news_settings_suggest_topics", {"interest_hint": q}, runtime=runtime, session=session)
        return list(getattr(session, "ui_cards", []) or [])

    return None


def maybe_fallback_news_settings_cards(
    runtime: Any,
    session: Any,
    *,
    user_msg: str,
    ignore_prior_tools: bool = False,
) -> list[dict[str, Any]]:
    """
    Deterministic safety fallback for News Settings turns if a local/small model emits zero tool calls.
    Handles status/list requests, ambiguous source/topic suggestion requests, trust adjustment,
    and explicit feed or topic additions.
    """
    if getattr(session, "ui_cards", None):
        return []
    if getattr(session, "tool_trace", None) and not ignore_prior_tools:
        return []

    q = (user_msg or "").strip()
    if not q:
        return []
    out = _dispatch_news_settings_rules(
        runtime,
        session,
        q=q,
        low=q.lower(),
        allow_bare_url_and_onboarding=True,
    )
    return out if out is not None else []
