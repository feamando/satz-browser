"""Read-only Settings inspection tools (safe masked views only, zero raw secrets)."""
from __future__ import annotations

from typing import Any

from satz_tools.registry import REGISTRY, SETTINGS_UNIFIED_DOMAINS, satz_tool
from satz_tools.settings_staging import get_staged_file_entry


@satz_tool(
    name="settings_get_summary",
    domain="settings",
    mode="read",
    mcp_safe=True,
    description=(
        "Read the current Satz Settings summary across browser settings and News settings: profiles, "
        "models/API keys, Google OAuth status, Cloud Drives (Google Drive & OneDrive), Mail accounts, "
        "Action Providers, App Updates, Appearance, Telemetry/Feedback, Adaptive Routing, Content Translation, "
        "and News (tracked topics, RSS feeds, trust overrides, followed stories, sync status). "
        "Never returns raw secrets."
    ),
    parameters={
        "type": "object",
        "properties": {
            "section": {
                "type": "string",
                "enum": [
                    "all",
                    "profiles",
                    "models",
                    "oauth",
                    "drives",
                    "mail",
                    "providers",
                    "updates",
                    "appearance",
                    "telemetry",
                    "routing",
                    "translation",
                    "news",
                ],
                "description": "Settings section to inspect (defaults to all; use 'news' for topics/feeds/trust/followed stories).",
            }
        },
        "required": [],
    },
)
def settings_get_summary(runtime: Any, session: Any = None, section: str = "all") -> dict[str, Any]:
    sec = (section or "all").strip().lower()
    valid_sections = {
        "all",
        "profiles",
        "models",
        "oauth",
        "drives",
        "mail",
        "providers",
        "updates",
        "appearance",
        "telemetry",
        "routing",
        "translation",
        "news",
    }
    if sec not in valid_sections:
        sec = "all"

    out: dict[str, Any] = {"ok": True, "section": sec}

    if sec in ("all", "profiles"):
        out["profiles"] = runtime.passwords.list_profiles()
        out["lock_settings"] = runtime.passwords.get_autolock_settings()

    if sec in ("all", "models"):
        mcfg = runtime.get_model_management_config()
        safe_providers = [
            {
                "id": p.get("id"),
                "label": p.get("label"),
                "configured": bool(p.get("configured")),
                "key_source": p.get("key_source") or "none",
                "masked_key": p.get("masked_key") or "",
                "model_count": len(p.get("models") or []),
                "models": [m.get("id") for m in (p.get("models") or [])[:60]],
            }
            for p in (mcfg.get("cloud_providers") or [])
        ]
        out["models"] = {
            "roles": mcfg.get("roles") or {},
            "cloud_providers": safe_providers,
        }

    if sec in ("all", "oauth"):
        g_st = dict(runtime.google_auth.get_status() or {})
        g_scopes = [str(s) for s in (g_st.get("scopes") or [])]
        g_st["drive_scope_authorized"] = any("drive" in s.lower() for s in g_scopes)
        out["google_oauth"] = g_st

    if sec in ("all", "drives"):
        drives_mgr = getattr(runtime, "drives", None)
        if drives_mgr is not None:
            try:
                d_st = dict(drives_mgr.get_status() or {})
            except Exception as exc:
                d_st = {"unlocked": bool(getattr(runtime.passwords, "unlocked", False)), "error": str(exc)}
        else:
            d_st = {"unlocked": bool(getattr(runtime.passwords, "unlocked", False))}
        g_drv = dict(d_st.get("google") or {})
        od_drv = dict(d_st.get("onedrive") or {})
        out["drives"] = {
            "unlocked": bool(d_st.get("unlocked")),
            "google_configured": bool(g_drv.get("configured")),
            "google_drive_ready": bool(g_drv.get("connected")),
            "signed_in_gmail_only": bool(g_drv.get("signed_in_gmail_only")),
            "needs_drive_scope": bool(g_drv.get("signed_in_gmail_only") and not g_drv.get("connected")),
            "google_email": g_drv.get("email") or "",
            "onedrive_configured": bool(od_drv.get("configured")),
            "onedrive_signed_in": bool(od_drv.get("connected")),
            "onedrive_email": od_drv.get("email") or "",
            "total_files": int(d_st.get("total_files") or 0),
            "indexed_count": int(d_st.get("indexed_docs") or 0),
            "syncing": bool(d_st.get("syncing")),
            "pinned_tab_hint": "Look for 'Drives' in the left sidebar Pinned section.",
        }

    if sec in ("all", "mail"):
        ml = runtime.mail.list_accounts()
        out["mail"] = {
            "unlocked": bool(ml.get("unlocked")),
            "accounts": [
                {
                    "id": a.get("id"),
                    "label": a.get("label"),
                    "email": a.get("email"),
                    "protocol": a.get("protocol"),
                    "inbox_unread": a.get("inbox_unread", 0),
                }
                for a in (ml.get("accounts") or [])
            ],
        }

    if sec in ("all", "providers"):
        reg = runtime.providers.list_registry() if hasattr(runtime, "providers") else {}
        by_cat = reg.get("providers_by_category") or {}
        out["providers"] = {
            "unlocked": bool(reg.get("unlocked")),
            "categories": [
                {
                    "id": c.get("id"),
                    "label": c.get("label"),
                    "providers": [
                        {
                            "id": p.get("id"),
                            "display_name": p.get("display_name"),
                            "auth_ready": bool(p.get("auth_ready")),
                            "priority": p.get("priority"),
                        }
                        for p in (by_cat.get(c.get("id") or "", []) or [])
                    ],
                }
                for c in (reg.get("categories") or [])
            ],
        }

    if sec in ("all", "updates", "appearance"):
        tel = getattr(runtime, "telemetry", None)
        app_prefs = (
            dict(tel.get_app_preferences() or {})
            if (tel is not None and hasattr(tel, "get_app_preferences"))
            else {}
        )
        if sec in ("all", "updates"):
            out["updates"] = {
                "auto_check_updates": bool(app_prefs.get("auto_check_updates", True)),
                "auto_download_updates": bool(app_prefs.get("auto_download_updates", True)),
                "app_version": str(app_prefs.get("app_version") or ""),
            }
        if sec in ("all", "appearance"):
            out["appearance"] = {
                "ui_theme": str(app_prefs.get("ui_theme") or "system"),
                "ui_layout": str(app_prefs.get("ui_layout") or "floating"),
            }

    if sec in ("all", "telemetry"):
        tel = getattr(runtime, "telemetry", None)
        if tel is not None:
            sum_res = tel.get_summary()
            totals = sum_res.get("totals") or {}
            inst = sum_res.get("instance") or {}
            out["telemetry"] = {
                "total_events": int(totals.get("total_events") or 0),
                "error_events": int(totals.get("error_events") or 0),
                "unexported_events": int(totals.get("unexported_events") or 0),
                "hosted_sync_enabled": bool(inst.get("hosted_sync_enabled")),
            }

    if sec in ("all", "routing"):
        pol = runtime.get_routing_policy() if hasattr(runtime, "get_routing_policy") else {}
        out["routing"] = {
            "total_signals": int(pol.get("total_signals") or 0),
            "rules_count": len(pol.get("rules") or []),
        }

    if sec in ("all", "translation"):
        tr = getattr(runtime, "translator", None)
        if tr is not None:
            tp = tr.get_preferences()
            out["translation"] = {
                "unlocked": bool(tp.get("unlocked")),
                "primary_language": tp.get("primary_language"),
                "known_languages": tp.get("known_languages"),
                "auto_translate_mail": bool(tp.get("auto_translate_mail")),
                "auto_translate_news": bool(tp.get("auto_translate_news")),
            }

    cards: list[dict[str, Any]] = []
    if sec in ("all", "news"):
        try:
            from satz_tools.news_settings import (
                _collect_news_settings_state,
                _list_followed_stories_brief,
                build_news_settings_status_card,
            )

            nsnap = _collect_news_settings_state(runtime)
            followed = _list_followed_stories_brief(runtime, limit=12)
            roles = (
                (runtime.get_model_management_config() or {}).get("roles") or {}
                if hasattr(runtime, "get_model_management_config")
                else {}
            )
            tr = getattr(runtime, "translator", None)
            tp = tr.get_preferences() if (tr is not None and hasattr(tr, "get_preferences")) else {}
            out["news"] = {
                "topics_count": int(nsnap.get("topics_count") or 0),
                "active_topics_count": int(nsnap.get("active_topics_count") or 0),
                "topics": list(nsnap.get("topics") or [])[:30],
                "enabled_feeds_count": int(nsnap.get("enabled_feeds_count") or 0),
                "enabled_feeds": list(nsnap.get("enabled_feeds") or [])[:25],
                "available_starter_feeds_count": len(nsnap.get("available_starter_feeds") or []),
                "personal_overrides_count": int(nsnap.get("personal_overrides_count") or 0),
                "personal_overrides": list(nsnap.get("personal_overrides") or [])[:25],
                "followed_stories_count": len(followed),
                "followed_stories": followed,
                "last_sync_at": float(nsnap.get("last_sync_at") or 0.0),
                "sync_interval_seconds": float(nsnap.get("sync_interval_seconds") or 3600.0),
                "auto_translate_news": bool(tp.get("auto_translate_news")),
                "primary_language": tp.get("primary_language") or "en",
                "news_models": {
                    "news_reader": roles.get("news_reader") or roles.get("reader") or "planck (reader)",
                    "news_analyzer": roles.get("news_analyzer") or roles.get("chat") or "planck3 (web)",
                    "news_planner": roles.get("news_planner") or roles.get("planner") or "",
                },
                "trust_rule": "effective = 0.7 * system + 0.3 * personal (hard 30% personal cap; scale 0..10)",
            }
            if sec == "news":
                cards.append(build_news_settings_status_card(runtime, title="News settings summary"))
        except Exception as exc:
            out["news"] = {"error": str(exc)}

    if cards:
        return {"model_payload": out, "ui_cards": cards}
    return {"model_payload": out}


@satz_tool(
    name="settings_list_capabilities",
    domain="settings",
    mode="read",
    mcp_safe=True,
    description=(
        "List all exposed Settings and News Settings MCP/declarative tools, interactive UI card kinds, "
        "summary sections, and manual settings tabs without exposing any raw credentials."
    ),
    parameters={
        "type": "object",
        "properties": {
            "domain": {
                "type": "string",
                "enum": ["all", "settings", "news_settings"],
                "description": "Filter capability directory by domain (defaults to all unified Settings tools).",
            },
            "mcp_safe_only": {
                "type": "boolean",
                "description": "When true, list only read-only MCP-safe tools (defaults to false).",
            },
        },
        "required": [],
    },
)
def settings_list_capabilities(
    runtime: Any,
    session: Any = None,
    domain: str = "all",
    mcp_safe_only: bool = False,
) -> dict[str, Any]:
    dom = (domain or "all").strip().lower()
    if dom == "settings":
        domains: tuple[str, ...] = ("settings",)
    elif dom == "news_settings":
        domains = ("news_settings",)
    else:
        dom = "all"
        domains = SETTINGS_UNIFIED_DOMAINS

    tools = REGISTRY.describe_catalog(domains=domains, mcp_safe_only=bool(mcp_safe_only))
    return {
        "model_payload": {
            "ok": True,
            "domain_filter": dom,
            "mcp_safe_only": bool(mcp_safe_only),
            "unified_domains": list(SETTINGS_UNIFIED_DOMAINS),
            "manual_tabs": [
                {"tab_id": "chat", "label": "Chat"},
                {"tab_id": "settings-manual", "label": "Manual Browser Settings"},
                {"tab_id": "news-settings-manual", "label": "Manual News Settings"},
            ],
            "summary_sections": [
                "all",
                "profiles",
                "models",
                "oauth",
                "drives",
                "mail",
                "providers",
                "updates",
                "appearance",
                "telemetry",
                "routing",
                "translation",
                "news",
            ],
            "ui_card_kinds": [
                "settings_status_card",
                "profile_unlock_card",
                "profile_create_card",
                "google_oauth_connect_card",
                "api_key_stage_card",
                "mail_account_card",
                "language_translation_card",
                "app_updates_card",
                "appearance_card",
                "telemetry_feedback_card",
                "content_translation_card",
                "news_settings_status_card",
                "news_topic_suggestions_card",
                "news_source_suggestions_card",
                "news_perspectives_preview_card",
                "news_source_trust_card",
                "news_add_feed_card",
                "confirm_gate_card",
            ],
            "tools_count": len(tools),
            "mcp_safe_tools_count": sum(1 for t in tools if t["mcp_safe"]),
            "tools": tools,
        }
    }


@satz_tool(
    name="settings_inspect_staged_file",
    domain="settings",
    mode="read",
    mcp_safe=True,
    description=(
        "Inspect a staged configuration file using its staging_id handle. "
        "Returns safe metadata (detected_kind, project_id, masked key prefixes) without exposing raw secrets."
    ),
    parameters={
        "type": "object",
        "properties": {
            "staging_id": {
                "type": "string",
                "description": "Handle of the staged file (e.g. stg_a1b2c3d4).",
            }
        },
        "required": ["staging_id"],
    },
)
def settings_inspect_staged_file(
    runtime: Any,
    session: Any = None,
    staging_id: str = "",
) -> dict[str, Any]:
    entry = get_staged_file_entry(runtime, staging_id, include_raw=False)
    if not entry:
        return {
            "model_payload": {
                "ok": False,
                "error": f"Staged file '{staging_id}' was not found or expired. Ask the user to attach or drop it again.",
            }
        }
    return {"model_payload": {"ok": True, "staged": entry}}
