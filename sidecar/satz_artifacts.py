"""M2 Versioned generative artifact schemas, validation, and plain-text fallback."""
from __future__ import annotations

import json
import re
from typing import Any

ARTIFACT_SCHEMA_VERSION = "1.0"
ARTIFACT_TYPES: tuple[str, ...] = (
    "product_grid",
    "answer_sources",
    "comparison_table",
    "place_list",
    "clarify_card",
)
ARTIFACT_STATES: tuple[str, ...] = ("loading", "partial", "done", "error")

_DANGEROUS_HTML_RE = re.compile(
    r"<\s*(?:script|style|iframe|object|embed|svg)\b|\bon(?:click|error|load|mouseover|focus)\s*=|javascript:",
    re.IGNORECASE,
)


def sanitize_http_url(raw: Any) -> str:
    s = str(raw or "").strip()
    if not s or _DANGEROUS_HTML_RE.search(s):
        return ""
    if s.startswith(("http://", "https://")):
        return s
    return ""


def sanitize_plain_text(raw: Any, max_len: int = 800) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    s = re.sub(r"<\s*script[^>]*>.*?<\s*/\s*script\s*>", "", s, flags=re.IGNORECASE | re.DOTALL)
    s = re.sub(r"<\s*style[^>]*>.*?<\s*/\s*style\s*>", "", s, flags=re.IGNORECASE | re.DOTALL)
    return re.sub(r"\s+", " ", s).strip()[:max_len]


def _validate_clarify_data(data: dict[str, Any]) -> tuple[bool, dict[str, Any], str]:
    qs_in = data.get("questions")
    if qs_in is None:
        qs_in = []
    if not isinstance(qs_in, list):
        return False, {}, "clarify_card.questions must be a list"
    clean_qs: list[dict[str, Any]] = []
    for idx, q in enumerate(qs_in[:2]):
        if not isinstance(q, dict):
            continue
        prompt = sanitize_plain_text(q.get("prompt"), 240)
        if not prompt:
            continue
        chips_out: list[dict[str, str]] = []
        for ch in list(q.get("chips") or [])[:6]:
            if not isinstance(ch, dict):
                continue
            lbl = sanitize_plain_text(ch.get("label") or ch.get("value"), 80)
            val = sanitize_plain_text(ch.get("value") or lbl, 120)
            if lbl:
                chips_out.append(
                    {
                        "label": lbl,
                        "value": val,
                        "slot": sanitize_plain_text(ch.get("slot") or q.get("slot") or "", 40),
                    }
                )
        clean_qs.append(
            {
                "id": sanitize_plain_text(q.get("id") or f"q_{idx + 1}", 64),
                "slot": sanitize_plain_text(q.get("slot") or "", 40),
                "prompt": prompt,
                "multi": bool(q.get("multi", False)),
                "chips": chips_out,
            }
        )
    return (
        True,
        {
            "intent": sanitize_plain_text(data.get("intent") or "shopping", 32),
            "noun": sanitize_plain_text(data.get("noun") or "", 80),
            "original_query": sanitize_plain_text(data.get("original_query") or "", 240),
            "questions": clean_qs,
            "just_show_me_label": sanitize_plain_text(data.get("just_show_me_label") or "Just show me", 40) or "Just show me",
            "slots": data.get("slots") if isinstance(data.get("slots"), dict) else {},
        },
        "",
    )


def _validate_answer_sources_data(data: dict[str, Any], state: str) -> tuple[bool, dict[str, Any], str]:
    summary = str(data.get("summary") or "").strip()
    if state == "done" and not summary:
        return False, {}, "answer_sources.summary is required when state=done"
    srcs_in = data.get("sources")
    if srcs_in is None:
        srcs_in = []
    if not isinstance(srcs_in, list):
        return False, {}, "answer_sources.sources must be a list"
    clean_srcs: list[dict[str, Any]] = []
    for idx, s in enumerate(srcs_in[:12], 1):
        if not isinstance(s, dict):
            continue
        url = sanitize_http_url(s.get("url"))
        dom = sanitize_plain_text(s.get("domain") or "", 120)
        title = sanitize_plain_text(s.get("title") or dom or url, 200)
        if not url and not title:
            continue
        clean_srcs.append(
            {
                "index": int(s.get("index") or idx),
                "source_id": sanitize_plain_text(s.get("source_id") or "", 120),
                "domain": dom,
                "title": title,
                "url": url,
                "favicon_url": sanitize_http_url(s.get("favicon_url")),
                "relevance": sanitize_plain_text(s.get("relevance") or s.get("snippet") or "", 300),
                "was_read": bool(s.get("was_read", False)),
                "trust": float(s["trust"]) if isinstance(s.get("trust"), (int, float)) else None,
            }
        )
    unverified_claims = [
        sanitize_plain_text(c, 220)
        for c in (data.get("unverified_claims") or [])
        if sanitize_plain_text(c, 220)
    ][:8]
    return (
        True,
        {
            "summary": summary[:2500],
            "sources": clean_srcs,
            "unverified_claims": unverified_claims,
        },
        "",
    )


def _validate_comparison_data(data: dict[str, Any], state: str) -> tuple[bool, dict[str, Any], str]:
    cols_in = data.get("columns")
    if cols_in is None:
        cols_in = []
    if not isinstance(cols_in, list):
        return False, {}, "comparison_table.columns must be a list"
    if state == "done" and (len(cols_in) < 2 or len(cols_in) > 4):
        return False, {}, f"comparison_table requires 2 to 4 columns (got {len(cols_in)})"

    is_vehicle = bool(data.get("is_vehicle", False))
    allow_assumed_yv = bool(data.get("assumed_year_variant", False))
    clean_cols: list[dict[str, Any]] = []
    for c in cols_in[:4]:
        if not isinstance(c, dict):
            return False, {}, "comparison_table column must be an object"
        name = sanitize_plain_text(c.get("name") or c.get("label"), 100)
        year = sanitize_plain_text(c.get("year") or "", 16)
        variant = sanitize_plain_text(c.get("variant") or "", 64)
        if not name:
            return False, {}, "comparison_table column missing name"
        if is_vehicle and state == "done" and not allow_assumed_yv and (not year or not variant):
            return False, {}, f"Vehicle column '{name}' requires model year and variant"
        clean_cols.append(
            {
                "name": name,
                "year": year,
                "variant": variant,
                "subtitle": sanitize_plain_text(c.get("subtitle") or "", 120),
            }
        )

    srcs_in = list(data.get("sources") or [])
    valid_source_indices = {int(s.get("index") or i) for i, s in enumerate(srcs_in, 1) if isinstance(s, dict)}
    rows_in = list(data.get("rows") or [])
    clean_rows: list[dict[str, Any]] = []
    for r in rows_in[:20]:
        if not isinstance(r, dict):
            continue
        crit = sanitize_plain_text(r.get("criterion") or r.get("label"), 100)
        if not crit:
            continue
        cells_in = list(r.get("cells") or [])
        clean_cells: list[dict[str, Any]] = []
        for idx_c in range(len(clean_cols)):
            cell = cells_in[idx_c] if idx_c < len(cells_in) and isinstance(cells_in[idx_c], dict) else {}
            val = sanitize_plain_text(cell.get("value") or "unknown", 180) or "unknown"
            unit = sanitize_plain_text(cell.get("unit") or "", 40)
            src_idx = cell.get("source_index")
            src_idx_int = int(src_idx) if isinstance(src_idx, int) and src_idx >= 1 else None
            read_at = sanitize_plain_text(cell.get("read_at") or "", 48)
            reason = sanitize_plain_text(cell.get("reason") or "", 160)
            # Invariant: unsourced claims become "unknown" with reason rather than invented numbers
            if val.lower() != "unknown" and (src_idx_int is None or (valid_source_indices and src_idx_int not in valid_source_indices)):
                reason = reason or "not verified in read sources"
                val = "unknown"
                unit = ""
                src_idx_int = None
            elif val.lower() == "unknown" and not reason:
                reason = "not stated in read sources"
            clean_cells.append(
                {
                    "value": val,
                    "unit": unit,
                    "source_index": src_idx_int,
                    "read_at": read_at,
                    "reason": reason,
                }
            )
        clean_rows.append({"criterion": crit, "cells": clean_cells})

    clean_srcs: list[dict[str, Any]] = []
    for i, s in enumerate(srcs_in[:12], 1):
        if not isinstance(s, dict):
            continue
        clean_srcs.append(
            {
                "index": int(s.get("index") or i),
                "title": sanitize_plain_text(s.get("title") or s.get("domain") or "", 180),
                "domain": sanitize_plain_text(s.get("domain") or "", 120),
                "url": sanitize_http_url(s.get("url")),
                "read_at": sanitize_plain_text(s.get("read_at") or "", 48),
            }
        )

    return (
        True,
        {
            "is_vehicle": is_vehicle,
            "assumed_year_variant": allow_assumed_yv,
            "criteria": [sanitize_plain_text(c, 80) for c in (data.get("criteria") or []) if sanitize_plain_text(c, 80)],
            "columns": clean_cols,
            "rows": clean_rows,
            "sources": clean_srcs,
        },
        "",
    )


def _validate_product_grid_data(data: dict[str, Any]) -> tuple[bool, dict[str, Any], str]:
    prods_in = data.get("products")
    if prods_in is None:
        prods_in = []
    if not isinstance(prods_in, list):
        return False, {}, "product_grid.products must be a list"

    clean_products: list[dict[str, Any]] = []
    for p in prods_in[:120]:
        if not isinstance(p, dict):
            continue
        title = sanitize_plain_text(p.get("title"), 200)
        prod_url = sanitize_http_url(p.get("product_url"))
        source_url = sanitize_http_url(p.get("source_url")) or prod_url
        captured_at = sanitize_plain_text(p.get("captured_at") or "", 48)
        tier = sanitize_plain_text(p.get("extractor_tier") or p.get("tier") or "generic_repeated_listing", 48)
        if not title or not prod_url:
            continue
        price_amt = p.get("price_amount")
        price_num = round(float(price_amt), 2) if isinstance(price_amt, (int, float)) and price_amt > 0 else None
        currency = sanitize_plain_text(p.get("currency") or "", 12).upper()
        price_txt = sanitize_plain_text(p.get("price_text") or "", 48)
        if not price_txt:
            if price_num is not None and currency:
                price_txt = f"{currency} {price_num:.2f}"
            else:
                price_txt = "price on store page"
        also_offers = []
        for off in list(p.get("also_at_offers") or [])[:6]:
            if not isinstance(off, dict):
                continue
            off_u = sanitize_http_url(off.get("product_url") or off.get("url"))
            off_dom = sanitize_plain_text(off.get("domain") or "", 120)
            if off_u and off_dom:
                also_offers.append(
                    {
                        "domain": off_dom,
                        "product_url": off_u,
                        "price_text": sanitize_plain_text(off.get("price_text") or "price on store page", 48),
                    }
                )
        clean_products.append(
            {
                "id": sanitize_plain_text(p.get("id") or "", 80),
                "title": title,
                "brand": sanitize_plain_text(p.get("brand") or "", 80),
                "price_text": price_txt,
                "price_amount": price_num,
                "currency": currency,
                "original_price_text": sanitize_plain_text(p.get("original_price_text") or "", 48),
                "image_url": sanitize_http_url(p.get("image_url")),
                "product_url": prod_url,
                "availability": sanitize_plain_text(p.get("availability") or "", 64),
                "color": sanitize_plain_text(p.get("color") or "", 40),
                "size": sanitize_plain_text(p.get("size") or "", 32),
                "domain": sanitize_plain_text(p.get("domain") or "", 120),
                "source_url": source_url,
                "captured_at": captured_at,
                "extractor_tier": tier,
                "also_at_count": max(0, int(p.get("also_at_count") or len(also_offers))),
                "also_at_offers": also_offers,
            }
        )

    srcs_in = list(data.get("sources") or [])
    clean_sources: list[dict[str, Any]] = []
    for s in srcs_in[:12]:
        if not isinstance(s, dict):
            continue
        dom = sanitize_plain_text(s.get("domain") or "", 120)
        if not dom:
            continue
        clean_sources.append(
            {
                "domain": dom,
                "url": sanitize_http_url(s.get("url")),
                "tab_id": sanitize_plain_text(s.get("tab_id") or "", 80),
                "status": sanitize_plain_text(s.get("status") or "error", 32),
                "extractor_tier": sanitize_plain_text(s.get("extractor_tier") or "none", 48),
                "product_count": max(0, int(s.get("product_count") or 0)),
                "captured_at": sanitize_plain_text(s.get("captured_at") or "", 48),
                "reason": sanitize_plain_text(s.get("reason") or "", 160),
                "action_hint": sanitize_plain_text(s.get("action_hint") or "", 120),
            }
        )

    facets = data.get("refine_facets") if isinstance(data.get("refine_facets"), dict) else {}
    return (
        True,
        {
            "query": sanitize_plain_text(data.get("query") or "", 200),
            "normalised_key": sanitize_plain_text(data.get("normalised_key") or "", 240),
            "cache_hit": bool(data.get("cache_hit", False)),
            "products": clean_products,
            "sources": clean_sources,
            "refine_facets": {
                "colors": [sanitize_plain_text(x, 40) for x in list(facets.get("colors") or [])[:12] if sanitize_plain_text(x, 40)],
                "sizes": [sanitize_plain_text(x, 32) for x in list(facets.get("sizes") or [])[:12] if sanitize_plain_text(x, 32)],
                "currencies": [sanitize_plain_text(x, 12) for x in list(facets.get("currencies") or [])[:6] if sanitize_plain_text(x, 12)],
                "max_price": float(facets["max_price"]) if isinstance(facets.get("max_price"), (int, float)) else None,
            },
            "empty_suggestions": [
                sanitize_plain_text(x, 120)
                for x in list(data.get("empty_suggestions") or [])[:6]
                if sanitize_plain_text(x, 120)
            ],
        },
        "",
    )


def _validate_place_list_data(data: dict[str, Any]) -> tuple[bool, dict[str, Any], str]:
    items_in = data.get("items")
    if items_in is None:
        items_in = []
    if not isinstance(items_in, list):
        return False, {}, "place_list.items must be a list"
    has_given_location = bool(data.get("has_given_location", False))
    clean_items: list[dict[str, Any]] = []
    for it in items_in[:20]:
        if not isinstance(it, dict):
            continue
        name = sanitize_plain_text(it.get("name"), 140)
        if not name:
            continue
        dist = sanitize_plain_text(it.get("distance_text") or "", 40) if has_given_location else ""
        clean_items.append(
            {
                "name": name,
                "address": sanitize_plain_text(it.get("address") or "", 200),
                "distance_text": dist,
                "open_now": sanitize_plain_text(it.get("open_now") or "", 48),
                "rating": float(it["rating"]) if isinstance(it.get("rating"), (int, float)) else None,
                "rating_source": sanitize_plain_text(it.get("rating_source") or "", 80),
                "maps_url": sanitize_http_url(it.get("maps_url")),
                "source_url": sanitize_http_url(it.get("source_url")),
                "maps_provider_name": sanitize_plain_text(it.get("maps_provider_name") or "", 80),
            }
        )
    return (
        True,
        {
            "query": sanitize_plain_text(data.get("query") or "", 200),
            "location": sanitize_plain_text(data.get("location") or "", 120) if has_given_location else "",
            "has_given_location": has_given_location,
            "embed_map_tiles": False,
            "maps_provider": sanitize_plain_text(data.get("maps_provider") or "", 80),
            "items": clean_items,
        },
        "",
    )


def validate_artifact(raw: Any) -> tuple[bool, dict[str, Any] | None, str]:
    """Validates and sanitizes an artifact envelope against M2 schemas."""
    obj = raw
    if isinstance(raw, str):
        try:
            obj = json.loads(raw)
        except Exception as exc:
            return False, None, f"Invalid artifact JSON: {exc}"
    if not isinstance(obj, dict):
        return False, None, "Artifact must be a JSON object"

    atype = str(obj.get("type") or "").strip()
    if atype not in ARTIFACT_TYPES:
        return False, None, f"Unknown artifact type: {atype or 'missing'}"
    if str(obj.get("schema_version") or ARTIFACT_SCHEMA_VERSION) != ARTIFACT_SCHEMA_VERSION:
        return False, None, f"Unsupported schema_version: {obj.get('schema_version')}"
    state = str(obj.get("state") or "done").strip().lower()
    if state not in ARTIFACT_STATES:
        state = "done"

    data_raw = obj.get("data")
    if not isinstance(data_raw, dict):
        if state in ("loading", "error"):
            data_raw = {}
        else:
            return False, None, "Artifact data must be an object"

    ok = False
    clean_data: dict[str, Any] = {}
    err = ""
    if atype == "clarify_card":
        ok, clean_data, err = _validate_clarify_data(data_raw)
    elif atype == "answer_sources":
        ok, clean_data, err = _validate_answer_sources_data(data_raw, state)
    elif atype == "comparison_table":
        ok, clean_data, err = _validate_comparison_data(data_raw, state)
    elif atype == "product_grid":
        ok, clean_data, err = _validate_product_grid_data(data_raw)
    elif atype == "place_list":
        ok, clean_data, err = _validate_place_list_data(data_raw)

    if not ok:
        return False, None, err

    clean_env = {
        "id": sanitize_plain_text(obj.get("id") or f"art-{atype}", 80),
        "type": atype,
        "schema_version": ARTIFACT_SCHEMA_VERSION,
        "state": state,
        "title": sanitize_plain_text(obj.get("title") or "", 160),
        "subtitle": sanitize_plain_text(obj.get("subtitle") or "", 240),
        "error": sanitize_plain_text(obj.get("error") or "", 240),
        "partial_warnings": [
            sanitize_plain_text(w, 160)
            for w in list(obj.get("partial_warnings") or [])[:8]
            if sanitize_plain_text(w, 160)
        ],
        "data": clean_data,
    }
    return True, clean_env, ""


def artifact_to_text_fallback(raw: Any) -> str:
    """Renders any artifact (or invalid JSON/unknown payload) into safe plain text."""
    ok, art, err = validate_artifact(raw)
    if not ok or art is None:
        if isinstance(raw, str):
            stripped = sanitize_plain_text(re.sub(r"<[^>]+>", " ", raw), 1200)
            return stripped or f"[Artifact degraded to text: {err}]"
        if isinstance(raw, dict):
            title = sanitize_plain_text(raw.get("title") or raw.get("type") or "", 120)
            body = sanitize_plain_text(
                (raw.get("data") or {}).get("summary")
                if isinstance(raw.get("data"), dict)
                else raw.get("text") or raw.get("error") or err,
                800,
            )
            return f"{title}: {body}".strip(": ") or f"[Artifact degraded to text: {err}]"
        return f"[Artifact degraded to text: {err}]"

    atype = art["type"]
    data = art["data"]
    lines: list[str] = []
    if art.get("title"):
        lines.append(art["title"])
    if art.get("state") == "error" and art.get("error"):
        lines.append(f"Error: {art['error']}")
        return "\n".join(lines)

    if atype == "clarify_card":
        for q in data.get("questions") or []:
            lines.append(f"- {q.get('prompt', '')}")
        lines.append(f"Option: {data.get('just_show_me_label', 'Just show me')}")
    elif atype == "answer_sources":
        if data.get("summary"):
            lines.append(data["summary"])
        for s in data.get("sources") or []:
            lines.append(f"[{s.get('index')}] {s.get('title')} ({s.get('url')})")
    elif atype == "comparison_table":
        cols = [c.get("name", "") for c in (data.get("columns") or [])]
        if cols:
            lines.append(" | ".join(["Criterion", *cols]))
        for r in data.get("rows") or []:
            vals = [
                f"{c.get('value', 'unknown')}"
                + (f" {c['unit']}" if c.get("unit") else "")
                + (f" [{c['source_index']}]" if c.get("source_index") else f" ({c.get('reason', '')})" if c.get("reason") else "")
                for c in (r.get("cells") or [])
            ]
            lines.append(" | ".join([r.get("criterion", ""), *vals]))
    elif atype == "product_grid":
        for p in (data.get("products") or [])[:12]:
            extra = f" (Also at {p['also_at_count']} sites)" if p.get("also_at_count") else ""
            lines.append(f"- {p.get('title')} - {p.get('price_text')} [{p.get('domain') or 'store'}]{extra}: {p.get('product_url')}")
        if not data.get("products"):
            lines.append("No products captured from these sources.")
    elif atype == "place_list":
        for it in data.get("items") or []:
            dist = f" ({it['distance_text']})" if it.get("distance_text") else ""
            addr = f" - {it['address']}" if it.get("address") else ""
            lines.append(f"- {it.get('name')}{dist}{addr}")
    return "\n".join(lines).strip()


def validate_or_fallback_text(raw: Any) -> tuple[dict[str, Any] | None, str]:
    """Returns `(validated_artifact, '')` when valid, or `(None, fallback_text)` when invalid."""
    ok, art, _err = validate_artifact(raw)
    if ok and art is not None:
        return art, ""
    return None, artifact_to_text_fallback(raw)
