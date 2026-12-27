"""Model role configuration & API-key / .env vault onboarding tools (zero secret echo)."""
from __future__ import annotations

import re
import secrets
from typing import Any

from satz_tools.registry import satz_tool
from satz_tools.settings_staging import create_confirm_gate, get_staged_file_entry


def _model_tokens(raw: str) -> list[str]:
    clean = re.sub(r"\s*\(cloud\)\s*$", "", str(raw or ""), flags=re.IGNORECASE).strip().lower()
    return [t for t in re.split(r"[^a-z0-9]+", clean) if t]


def _collect_catalog_models(runtime: Any) -> tuple[list[str], list[str], dict[str, list[str]]]:
    """
    Returns `(configured_models, all_known_models, models_by_provider)`.
    Configured cloud providers come before unconfigured/cached ones so active models win ties.
    """
    cfg = runtime.get_model_management_config() if hasattr(runtime, "get_model_management_config") else {}
    configured: list[str] = ["planck3 (web)", "planck (reader)", "hertz (reader)", "gemma-4-e4b", "template", "heuristic"]
    all_known: list[str] = list(configured)
    by_prov: dict[str, list[str]] = {}

    local_snap = cfg.get("local_models") or {}
    for lm in (local_snap.get("models") or local_snap.get("available") or []) if isinstance(local_snap, dict) else []:
        if isinstance(lm, dict):
            mid = str(lm.get("id") or lm.get("model_id") or "").strip()
            if not mid:
                continue
            if mid not in all_known:
                all_known.append(mid)
            if bool(lm.get("ready") or lm.get("installed") or lm.get("downloaded")) and mid not in configured:
                configured.append(mid)

    for prov in cfg.get("cloud_providers") or []:
        pid = str(prov.get("id") or "").strip().lower()
        p_configured = bool(prov.get("configured"))
        m_ids = [str(m.get("id") or "").strip() for m in (prov.get("models") or []) if isinstance(m, dict) and str(m.get("id") or "").strip()]
        by_prov[pid] = m_ids
        for mid in m_ids:
            if mid not in all_known:
                all_known.append(mid)
            if p_configured and mid not in configured:
                configured.append(mid)
    return configured, all_known, by_prov


def resolve_model_role_alias(
    runtime: Any,
    raw_spec: str,
    *,
    role_hint: str = "chat",
) -> tuple[str | None, str]:
    """
    Resolves user or LLM model strings (e.g. 'mistral 3-5', 'mistral:mistral-3-5', 'gemini flash', 'planck', 'hertz')
    into exact configured model IDs stored by `update_model_management_config`.
    """
    cand = str(raw_spec or "").strip().strip("`\"'.,;!?")
    cand = re.sub(r"\s+", " ", cand).strip()
    if not cand:
        return None, "Empty model identifier."

    cand_no_cloud = re.sub(r"\s*\(cloud\)\s*$", "", cand, flags=re.IGNORECASE).strip()
    low = cand_no_cloud.lower()
    configured, all_known, by_prov = _collect_catalog_models(runtime)

    # 1. Exact ID match (prefer configured catalog)
    for pool in (configured, all_known):
        for m_id in pool:
            m_no_cloud = re.sub(r"\s*\(cloud\)\s*$", "", m_id, flags=re.IGNORECASE).strip().lower()
            if m_id.lower() == cand.lower() or m_no_cloud == low:
                return m_id, ""

    # 2. Local non-generative & built-in role aliases
    role_l = (role_hint or "chat").strip().lower()
    if low in ("planck", "planck3", "planck 3", "planck web", "planck3 web"):
        return ("planck (reader)" if "reader" in role_l else "planck3 (web)"), ""
    if low in ("planck reader",):
        return "planck (reader)", ""
    if low in ("hertz", "hertz reader", "hertz 1.2", "hertz 1-2"):
        return "hertz (reader)", ""
    if low in ("template", "extractive", "heuristic") and role_l in ("news_analyzer", "news_reader", "reader"):
        return ("heuristic" if role_l != "news_analyzer" else "template"), ""
    if low in ("gemma", "local gemma", "gemma 4", "gemma4", "gemma e4b"):
        gemma_ready = next((m for m in configured if m.startswith(("local:", "gemma"))), "gemma-4-e4b")
        return gemma_ready, ""

    # 3. Token / fuzzy catalog matching (handles 'mistral 3-5' or 'mistral:mistral-3-5' -> 'mistral:mistral-medium-3-5 (cloud)')
    noise_toks = {"model", "models", "cloud", "latest", "default"}
    q_toks = [t for t in _model_tokens(cand_no_cloud) if t not in noise_toks]
    explicit_prov = ""
    if ":" in cand_no_cloud:
        prov_part = cand_no_cloud.split(":", 1)[0].strip().lower()
        if prov_part in by_prov:
            explicit_prov = prov_part
    if not explicit_prov:
        for pid in by_prov:
            if pid in q_toks:
                explicit_prov = pid
                break

    if q_toks:
        best_score = -1.0
        best_model: str | None = None
        for is_cfg_pool, pool in ((True, configured), (False, all_known)):
            for m_id in pool:
                if m_id in ("planck3 (web)", "planck (reader)", "hertz (reader)", "template", "heuristic"):
                    continue
                m_prov = m_id.split(":", 1)[0].strip().lower() if ":" in m_id else "local"
                if explicit_prov and m_prov != explicit_prov:
                    continue
                m_toks = _model_tokens(m_id)
                m_tok_set = set(m_toks)
                if not m_tok_set:
                    continue
                matched = 0
                digits_q = [t for t in q_toks if t.isdigit()]
                digits_m = [t for t in m_toks if t.isdigit()]
                for qt in q_toks:
                    if qt in m_tok_set:
                        matched += 1
                    elif len(qt) >= 4 and any(mt.startswith(qt) or qt in mt for mt in m_toks):
                        matched += 0.85
                if not matched:
                    continue
                recall = matched / len(q_toks)
                if recall < 0.75:
                    continue
                if digits_q and not all(dq in digits_m for dq in digits_q):
                    continue
                score = (
                    matched * 2.0
                    + (1.0 if is_cfg_pool else 0.0)
                    + (0.5 if digits_q and digits_m == digits_q else 0.0)
                    - 0.05 * len(m_tok_set - set(q_toks))
                )
                if score > best_score:
                    best_score = score
                    best_model = m_id
            if best_model is not None and is_cfg_pool:
                return best_model, ""
        if best_model is not None:
            return best_model, ""

    # 4. Allow explicit synthetic provider:slug when that provider has no discovered catalog yet (e.g. unit tests)
    if ":" in cand_no_cloud:
        prov_p, slug_p = [x.strip() for x in cand_no_cloud.split(":", 1)]
        prov_l = prov_p.lower()
        if prov_l in ("gemini", "anthropic", "openai", "mistral", "local") and slug_p and " " not in slug_p:
            cached_list = by_prov.get(prov_l) or []
            if not cached_list:
                return cand, ""
            sample = ", ".join(cached_list[:5])
            return None, f"Could not find model '{cand_no_cloud}' in {prov_l.title()} models. Available: {sample}"

    if explicit_prov and (by_prov.get(explicit_prov) or []):
        sample = ", ".join(by_prov[explicit_prov][:5])
        return None, f"Could not resolve '{cand}' among configured {explicit_prov.title()} models. Available: {sample}"
    return None, f"Could not find configured model matching '{cand}'. Check Settings -> Models for available local/cloud models."


# v0.7.11 (E5): the seven configurable roles a bulk "all roles" update sets (Mail classifier, Brain encoder and Whisper
# stay separate), and the user phrasings that ask for it.
BULK_ROLE_KEYS: tuple[str, ...] = (
    "chat", "web_answer", "reader", "news_planner", "news_capture", "news_reader", "news_analyzer",
)
ALL_ROLES_ASK_RE = re.compile(
    r"\b(?:everywhere|every\s+(?:model\s+)?role|all\s+(?:of\s+)?(?:my\s+|the\s+)?(?:model\s+)?(?:roles|models|settings)|"
    r"for\s+everything|across\s+(?:the\s+)?board|all\s+(?:the\s+)?slots)\b",
    re.IGNORECASE,
)


@satz_tool(
    name="settings_get_model_roles",
    domain="settings",
    mode="read",
    mcp_safe=True,
    description=(
        "Inspect active model roles (chat, web_answer, reader, news_planner, news_capture, news_reader, "
        "news_analyzer, whisper), Whisper catalog readiness, and configured cloud API providers without exposing raw API keys."
    ),
    parameters={
        "type": "object",
        "properties": {},
        "required": [],
    },
)
def settings_get_model_roles(runtime: Any, session: Any = None) -> dict[str, Any]:
    cfg = runtime.get_model_management_config()
    safe_providers = [
        {
            "id": p.get("id"),
            "label": p.get("label"),
            "env_key": p.get("env_key"),
            "configured": bool(p.get("configured")),
            "key_source": p.get("key_source") or "none",
            "masked_key": p.get("masked_key") or "",
            "model_count": len(p.get("models") or []),
            "models": [m.get("id") for m in (p.get("models") or [])[:60]],
        }
        for p in (cfg.get("cloud_providers") or [])
    ]
    local_snap = cfg.get("local_models") or {}
    whisper_models = [
        {
            "id": w.get("id"),
            "repo_id": w.get("repo_id"),
            "label": w.get("label"),
            "approx_size": w.get("approx_size"),
            "ready": bool(w.get("ready")),
            "recommended": bool(w.get("recommended")),
        }
        for w in (local_snap.get("whisper_catalog") or [])
        if isinstance(w, dict)
    ]
    return {
        "model_payload": {
            "ok": True,
            "roles": cfg.get("roles") or {},
            "whisper_models": whisper_models,
            "cloud_providers": safe_providers,
        }
    }


@satz_tool(
    name="settings_set_model_roles",
    domain="settings",
    mode="staged_write",
    mcp_safe=False,
    description=(
        "Update default Satz model role assignments (chat_model, web_model, reader_model, "
        "planner_model, news_capture_model, news_reader_model, news_analyzer_model, whisper_model, or "
        "all_roles_model / apply_to_all) across local and cloud models. Resolves friendly names "
        "like 'mistral 3-5', 'whisper small', or display labels to configured exact catalog IDs."
    ),
    parameters={
        "type": "object",
        "properties": {
            "chat_model": {
                "type": "string",
                "description": "Canonical model id or display/friendly name for Chat & synthesis (e.g. gemma-4-e4b or mistral:mistral-medium-latest (cloud)).",
            },
            "web_model": {
                "type": "string",
                "description": "Model id or name for Web answer (e.g. planck3 (web) or a cloud model id).",
            },
            "reader_model": {
                "type": "string",
                "description": "Model id or name for Page reader (also updates news_reader unless overridden or apply_to_all is set).",
            },
            "planner_model": {
                "type": "string",
                "description": "Model id or name for News planner (e.g. planck3 (web), gemma-4-e4b, or a cloud model id).",
            },
            "news_capture_model": {
                "type": "string",
                "description": "Model id or name for News translate / capture (e.g. planck3 (web) or a cloud model id).",
            },
            "news_reader_model": {
                "type": "string",
                "description": "Optional model id or name for News reader (trust-blind) (e.g. hertz (reader) or a cloud model id).",
            },
            "news_analyzer_model": {
                "type": "string",
                "description": "Optional model id or name for News analyzer (e.g. template, gemma-4-e4b, or a cloud model id).",
            },
            "whisper_model": {
                "type": "string",
                "description": "Optional Whisper speech-to-text model (e.g. whisper:small, whisper:tiny.en, whisper:medium, whisper:large-v3-turbo).",
            },
            "all_roles_model": {
                "type": "string",
                "description": "When set, applies this model across all 7 configurable roles in Role routing matrix (Mail classifier, Brain encoder, & Whisper stay separate).",
            },
            "apply_to_all": {
                "type": "boolean",
                "description": "Set true to apply chat_model / all_roles_model across all 7 configurable Role routing matrix slots.",
            },
        },
        "required": [],
    },
)
def settings_set_model_roles(
    runtime: Any,
    session: Any = None,
    chat_model: str = "",
    reader_model: str = "",
    planner_model: str = "",
    web_model: str = "",
    news_capture_model: str = "",
    news_reader_model: str = "",
    news_analyzer_model: str = "",
    whisper_model: str = "",
    all_roles_model: str = "",
    apply_to_all: bool = False,
) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    resolve_errors: list[str] = []

    def _resolve_for(raw_v: str, role_h: str) -> str:
        resolved, err = resolve_model_role_alias(runtime, raw_v, role_hint=role_h)
        if not err and resolved:
            return resolved
        canon_fn = getattr(runtime, "resolve_canonical_model_id", None)
        if callable(canon_fn):
            canon = str(canon_fn(raw_v) or "").strip()
            if canon and canon != raw_v.strip():
                return canon
        resolve_errors.append(err or f"Unrecognized model '{raw_v}' for {role_h}.")
        return ""

    # v0.7.11 (E5): "use X everywhere" / "set all roles to X" must update every configurable role even when the model
    # only passed one role argument. One distinct target plus an all-roles ask in the user's message promotes to bulk.
    if not (all_roles_model or "").strip() and not apply_to_all and session is not None:
        ask = str(getattr(session, "user_msg", "") or "")
        given = {v.strip() for v in (chat_model, reader_model, planner_model, web_model, news_capture_model,
                                     news_reader_model, news_analyzer_model) if (v or "").strip()}
        if len(given) == 1 and ALL_ROLES_ASK_RE.search(ask):
            all_roles_model = next(iter(given))
            chat_model = reader_model = planner_model = web_model = ""
            news_capture_model = news_reader_model = news_analyzer_model = ""

    raw_bulk = (all_roles_model or "").strip() or (chat_model.strip() if apply_to_all else "")
    bulk_target = _resolve_for(raw_bulk, "chat") if raw_bulk else ""
    if bulk_target:
        for role_param in (
            "role_chat",
            "role_web_answer",
            "role_reader",
            "role_news_planner",
            "role_news_capture",
            "role_news_reader",
            "role_news_analyzer",
        ):
            payload[role_param] = bulk_target

    if (chat_model or "").strip():
        r_chat = bulk_target if (apply_to_all and not (all_roles_model or "").strip() and bulk_target) else _resolve_for(chat_model, "chat")
        if r_chat:
            payload["role_chat"] = r_chat
            if not bulk_target and not (news_analyzer_model or "").strip():
                payload["role_news_analyzer"] = r_chat
    if (reader_model or "").strip():
        r_read = _resolve_for(reader_model, "reader")
        if r_read:
            payload["role_reader"] = r_read
            if not bulk_target and not (news_reader_model or "").strip():
                payload["role_news_reader"] = r_read
    if (planner_model or "").strip():
        r_plan = _resolve_for(planner_model, "news_planner")
        if r_plan:
            payload["role_news_planner"] = r_plan
    if (web_model or "").strip():
        r_web = _resolve_for(web_model, "web_answer")
        if r_web:
            payload["role_web_answer"] = r_web
    if (news_capture_model or "").strip():
        r_nc = _resolve_for(news_capture_model, "news_capture")
        if r_nc:
            payload["role_news_capture"] = r_nc
    if (news_reader_model or "").strip():
        r_nr = _resolve_for(news_reader_model, "news_reader")
        if r_nr:
            payload["role_news_reader"] = r_nr
    if (news_analyzer_model or "").strip():
        r_na = _resolve_for(news_analyzer_model, "news_analyzer")
        if r_na:
            payload["role_news_analyzer"] = r_na
    if (whisper_model or "").strip():
        w_raw = whisper_model.strip()
        w_low = w_raw.lower().strip("`\"' ")
        lm = getattr(runtime, "local_models", None)
        w_cat = lm.list_whisper_models() if lm is not None and hasattr(lm, "list_whisper_models") else []
        matched_w = ""
        for item in w_cat:
            wid = str(item.get("id") or "")
            wrid = str(item.get("repo_id") or "")
            wlab = str(item.get("label") or "")
            if w_low in (wid.lower(), wrid.lower(), wlab.lower(), wid.lower().replace("whisper:", "")):
                matched_w = wid
                break
        if not matched_w:
            if w_low in ("tiny", "tiny.en", "whisper tiny"):
                matched_w = "whisper:tiny.en"
            elif w_low in ("small", "whisper small"):
                matched_w = "whisper:small"
            elif w_low in ("medium", "whisper medium"):
                matched_w = "whisper:medium"
            elif "turbo" in w_low or "large" in w_low:
                matched_w = "whisper:large-v3-turbo"
            elif w_raw.startswith(("whisper:", "openai:", "cloud:")):
                matched_w = w_raw
        if matched_w:
            payload["role_whisper"] = matched_w
        else:
            resolve_errors.append(f"Unrecognized Whisper model '{w_raw}'. Available: whisper:tiny.en, whisper:small, whisper:medium, whisper:large-v3-turbo.")

    if resolve_errors:
        return {"model_payload": {"ok": False, "error": " ".join(resolve_errors)}}

    if not payload:
        return {"model_payload": {"ok": False, "error": "Specify at least one model role to update."}}

    res = runtime.update_model_management_config(payload)
    if not res.get("ok"):
        return {"model_payload": {"ok": False, "error": str(res.get("error") or "Failed to update model roles.")}}

    roles_now = res.get("roles") or {}
    warnings: list[str] = []
    seen_warn_pids: set[str] = set()
    parse_cloud = getattr(runtime, "_parse_cloud_model_id", None)
    resolve_key = getattr(runtime, "_resolve_provider_api_key", None)
    if callable(parse_cloud) and callable(resolve_key):
        for role_val in roles_now.values():
            parsed = parse_cloud(str(role_val or ""))
            if not parsed:
                continue
            pid = parsed[0]
            if pid in seen_warn_pids:
                continue
            seen_warn_pids.add(pid)
            key_val, _ = resolve_key(pid)
            if not key_val:
                warnings.append(
                    f"Provider '{pid}' has no saved API key yet; roles are saved, but execution requires an API key in Settings."
                )

    summary_parts = []
    if "role_chat" in payload:
        summary_parts.append(f"Chat: {roles_now.get('chat', payload['role_chat'])}")
    if "role_reader" in payload:
        summary_parts.append(f"Reader: {roles_now.get('reader', payload['role_reader'])}")
    if "role_news_capture" in payload:
        summary_parts.append(f"News capture: {roles_now.get('news_capture', payload['role_news_capture'])}")
    if "role_news_reader" in payload:
        summary_parts.append(f"News reader: {roles_now.get('news_reader', payload['role_news_reader'])}")
    if "role_news_planner" in payload:
        summary_parts.append(f"News planner: {roles_now.get('news_planner', payload['role_news_planner'])}")
    if "role_web_answer" in payload:
        summary_parts.append(f"Web answer: {roles_now.get('web_answer', payload['role_web_answer'])}")
    if "role_news_analyzer" in payload and "role_chat" not in payload:
        summary_parts.append(f"News analyzer: {roles_now.get('news_analyzer', payload['role_news_analyzer'])}")
    if "role_whisper" in payload:
        summary_parts.append(f"Whisper: {roles_now.get('whisper', payload['role_whisper'])}")

    card = {
        "id": f"card_{secrets.token_hex(4)}",
        "kind": "settings_status_card",
        "title": "Model roles updated",
        "subtitle": " · ".join(summary_parts) if summary_parts else "Saved model role routing.",
        "data": {
            "apply_models": True,
            "roles": roles_now,
            "updated_keys": sorted(payload.keys()),
            "refresh_hints": ["models"],
        },
    }
    out_payload: dict[str, Any] = {
        "ok": True,
        "roles": roles_now,
        "updated_keys": sorted(payload.keys()),
        "ui_card_emitted": "settings_status_card",
        "message": f"Updated model role routing ({', '.join(summary_parts)})." if summary_parts else "Updated model role routing.",
    }
    if bulk_target:
        # Verify against the saved state: never let the reply claim a role that did not take the new model.
        not_matching = {r: str(roles_now.get(r) or "") for r in BULK_ROLE_KEYS if str(roles_now.get(r) or "") != bulk_target}
        out_payload["all_roles_target"] = bulk_target
        out_payload["roles_not_matching"] = not_matching
        if not_matching:
            out_payload["instruction"] = (
                "Not every role took the new model. Tell the user exactly which roles still use another model "
                "(roles_not_matching); do not say all roles were changed."
            )
    if warnings:
        out_payload["warnings"] = warnings
    return {
        "ui_cards": [card],
        "model_payload": out_payload,
    }


@satz_tool(
    name="settings_stage_api_key_or_env",
    domain="settings",
    mode="ui_prompt",
    mcp_safe=False,
    redacted_args=("api_key", "raw_env"),
    description=(
        "Add a cloud API key (Gemini, Anthropic, OpenAI, Mistral) or import keys from a staged .env file. "
        "NEVER accepts raw API keys in chat text: renders a masked vault input card or staged .env confirmation card."
    ),
    parameters={
        "type": "object",
        "properties": {
            "provider_id": {
                "type": "string",
                "enum": ["gemini", "anthropic", "openai", "mistral"],
                "description": "Target cloud provider when entering a single API key.",
            },
            "staging_id": {
                "type": "string",
                "description": "Optional staged .env file handle to import keys from.",
            },
        },
        "required": [],
    },
)
def settings_stage_api_key_or_env(
    runtime: Any,
    session: Any = None,
    provider_id: str = "",
    staging_id: str = "",
) -> dict[str, Any]:
    unlocked = bool(getattr(runtime.passwords, "unlocked", False))

    if (staging_id or "").strip():
        entry = get_staged_file_entry(runtime, staging_id, include_raw=False)
        if not entry:
            return {
                "model_payload": {
                    "ok": False,
                    "error": f"Staged file '{staging_id}' expired or was not found.",
                }
            }
        if entry.get("detected_kind") != "env_secrets":
            return {
                "model_payload": {
                    "ok": False,
                    "error": f"File '{entry.get('filename')}' was classified as {entry.get('detected_kind')}, not KEY=VALUE env pairs.",
                }
            }
        safe = entry.get("safe_fields") or {}
        keys_list = list(safe.get("keys") or [])
        previews = dict(safe.get("masked_previews") or {})
        if not unlocked:
            card = {
                "id": f"card_{secrets.token_hex(4)}",
                "kind": "profile_unlock_card",
                "title": "Unlock profile to import staged .env keys",
                "subtitle": f"Staged '{entry.get('filename')}' ({len(keys_list)} keys). Unlock a profile to store them encrypted in vault.enc.",
                "data": {
                    "profile_id": str(
                        ((runtime.passwords.list_profiles().get("profiles") or [{}])[0]).get("id") or ""
                    ),
                    "keychain_available": bool(runtime.passwords.list_profiles().get("keychain_supported")),
                },
            }
            return {
                "model_payload": {
                    "ok": False,
                    "error": "Profile is locked; unlock profile first to import staged .env keys.",
                    "ui_card_emitted": "profile_unlock_card",
                },
                "ui_cards": [card],
            }

        tok = create_confirm_gate(
            runtime,
            action_type="import_staged_env",
            summary=f"Import {len(keys_list)} key(s) from {entry.get('filename')} into active vault.enc",
            params={"staging_id": staging_id, "keys": keys_list},
        )
        card = {
            "id": f"card_{secrets.token_hex(4)}",
            "kind": "confirm_gate_card",
            "title": f"Import keys from {entry.get('filename')}",
            "subtitle": "Merges the staged KEY=VALUE pairs directly into encrypted vault.enc.",
            "confirm_token": tok,
            "data": {
                "action_type": "import_staged_env",
                "keys": keys_list,
                "masked_previews": previews,
            },
        }
        return {
            "model_payload": {
                "ok": True,
                "keys": keys_list,
                "confirm_required": True,
                "ui_card_emitted": "confirm_gate_card",
            },
            "ui_cards": [card],
        }

    prov = (provider_id or "gemini").strip().lower()
    if prov not in {"gemini", "anthropic", "openai", "mistral"}:
        prov = "gemini"

    card = {
        "id": f"card_{secrets.token_hex(4)}",
        "kind": "vault_secret_input_card",
        "title": f"Add {prov.title()} API key",
        "subtitle": "Key is masked locally and encrypted in vault.enc; it never enters chat logs or LLM context.",
        "data": {
            "mode": "cloud_provider",
            "provider_id": prov,
            "unlocked": unlocked,
        },
    }
    return {
        "model_payload": {
            "ok": True,
            "provider_id": prov,
            "ui_card_emitted": "vault_secret_input_card",
            "instruction": "A masked API key entry card is now displayed. Ask the user to paste their API key into the card input.",
        },
        "ui_cards": [card],
    }
