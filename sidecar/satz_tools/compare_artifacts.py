"""M4 Comparison artifact builder: 2-4 columns, sourced cells with read-at, vehicle year+variant enforcement."""
from __future__ import annotations

import datetime
import json
import re
from typing import Any

from satz_artifacts import validate_artifact

_YEAR_RE = re.compile(r"\b(19\d{2}|20[0-3]\d)\b")
_VARIANT_RE = re.compile(
    r"\b(hybrid|phev|plug-in|ev|electric|awd|4wd|fwd|rwd|gt|gti|rs|si|type\s*r|"
    r"se|sel|le|xle|limited|touring|sport|base|standard|long\s*range|performance|pro|plus|ultra|max)\b",
    re.IGNORECASE,
)


def parse_vehicle_header(raw_name: str, *, assumed_base: bool = False) -> dict[str, str]:
    clean = re.sub(r"\s+", " ", str(raw_name or "")).strip()
    yr_m = _YEAR_RE.search(clean)
    year = yr_m.group(1) if yr_m else ("latest" if assumed_base else "")
    var_m = _VARIANT_RE.search(clean)
    variant = var_m.group(1) if var_m else ""
    if not variant:
        # Look for trailing trim token after model name if >= 3 words with a year
        toks = [t for t in clean.split() if not _YEAR_RE.match(t)]
        if len(toks) >= 3:
            variant = toks[-1]
        elif assumed_base:
            variant = "Base (assumed)"
    name = _YEAR_RE.sub("", clean)
    if variant and variant != "Base (assumed)":
        name = re.sub(r"\b" + re.escape(variant) + r"\b", "", name, flags=re.IGNORECASE)
    name = re.sub(r"\s+", " ", name).strip(" ,-") or clean
    return {"name": name, "year": year, "variant": variant}


def _extract_json_block(text: str) -> dict[str, Any] | None:
    for m in re.finditer(r"```(?:json)?\s*(\{.*?\})\s*```", text or "", flags=re.DOTALL | re.IGNORECASE):
        try:
            obj = json.loads(m.group(1))
            if isinstance(obj, dict) and ("columns" in obj or "comparison_table" in obj):
                inner = obj.get("comparison_table") if isinstance(obj.get("comparison_table"), dict) else obj
                if isinstance(inner, dict):
                    return inner
        except Exception:
            continue
    return None


def _parse_markdown_table(text: str) -> tuple[list[str], list[tuple[str, list[str]]]]:
    lines = [ln.strip() for ln in (text or "").splitlines() if "|" in ln]
    if len(lines) < 3:
        return [], []

    def _split_row(ln: str) -> list[str]:
        parts = [c.strip() for c in ln.strip("|").split("|")]
        return parts

    headers = _split_row(lines[0])
    # Second line should be separator | :--- | --- |
    if not all(re.match(r"^:?-{2,}:?$", c.replace(" ", "")) for c in _split_row(lines[1]) if c):
        return [], []
    if len(headers) < 3 or len(headers) > 5:
        return [], []
    rows: list[tuple[str, list[str]]] = []
    for ln in lines[2:]:
        cells = _split_row(ln)
        if not cells:
            continue
        crit = cells[0]
        vals = cells[1 : len(headers)]
        while len(vals) < len(headers) - 1:
            vals.append("unknown")
        rows.append((crit, vals))
    return headers[1:5], rows


def comparison_prompt_addendum(intent_analysis: dict[str, Any] | None) -> str:
    slots = (intent_analysis or {}).get("slots") or {}
    ents = list(slots.get("entities") or [])[:4]
    crits = list(slots.get("criteria") or [])[:5]
    is_veh = bool(slots.get("is_vehicle"))
    parts = [
        "COMPARISON FORMAT RULES:",
        "- Present a Markdown comparison table with 2 to 4 columns for the compared options.",
        "- Cite every factual figure or claim with [n] matching a read web source.",
        "- Never invent numbers or ratings: write 'unknown (not in read sources)' when a read source does not state a figure.",
    ]
    if ents:
        parts.append(f"- Entities: {', '.join(ents)}")
    if crits:
        parts.append(f"- Criteria: {', '.join(crits)}")
    if is_veh:
        parts.append("- Include model year and trim/variant in each vehicle column header.")
    return "\n".join(parts)


def build_comparison_table_artifact(
    *,
    answer_text: str,
    hydrated_sources: list[dict[str, Any]],
    intent_analysis: dict[str, Any] | None = None,
    cite_res: dict[str, Any] | None = None,
    query: str = "",
    artifact_id: str = "art-compare-1",
    default_read_at: str = "",
) -> dict[str, Any] | None:
    """
    Produces a validated M4 `comparison_table` artifact with strictly sourced cells
    (or 'unknown' + reason for unsourced values). Returns None if invalid/incomplete.
    """
    read_date = default_read_at or datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    web_sources = [
        s
        for s in (hydrated_sources or [])
        if isinstance(s, dict) and str(s.get("url") or "").startswith(("http://", "https://"))
    ]
    slots = (intent_analysis or {}).get("slots") or {}
    assumptions = list((intent_analysis or {}).get("assumptions") or [])
    is_vehicle = bool(slots.get("is_vehicle", False))
    assumed_yv = "latest_base_variant_assumed" in assumptions or "user_chose_just_show_me" in assumptions

    raw_text = str((cite_res or {}).get("annotated_text") or answer_text or "").strip()
    json_spec = _extract_json_block(raw_text)

    sources_meta = [
        {
            "index": i,
            "title": str(ws.get("title") or ws.get("domain") or ws.get("url") or "").strip(),
            "domain": str(ws.get("domain") or "").strip().removeprefix("www."),
            "url": str(ws.get("url") or "").strip(),
            "read_at": str(ws.get("captured_at") or read_date)[:16],
        }
        for i, ws in enumerate(web_sources[:10], 1)
    ]

    if json_spec is not None:
        raw_cols = list(json_spec.get("columns") or [])[:4]
        cols_out = []
        for rc in raw_cols:
            if isinstance(rc, str):
                cols_out.append(parse_vehicle_header(rc, assumed_base=assumed_yv) if is_vehicle else {"name": rc, "year": "", "variant": ""})
            elif isinstance(rc, dict):
                c_name = str(rc.get("name") or "").strip()
                if is_vehicle and (not rc.get("year") or not rc.get("variant")):
                    parsed = parse_vehicle_header(c_name, assumed_base=assumed_yv)
                    cols_out.append(
                        {
                            "name": parsed["name"],
                            "year": str(rc.get("year") or parsed["year"]),
                            "variant": str(rc.get("variant") or parsed["variant"]),
                            "subtitle": str(rc.get("subtitle") or ""),
                        }
                    )
                else:
                    cols_out.append(
                        {
                            "name": c_name,
                            "year": str(rc.get("year") or ""),
                            "variant": str(rc.get("variant") or ""),
                            "subtitle": str(rc.get("subtitle") or ""),
                        }
                    )
        payload = {
            "id": artifact_id,
            "type": "comparison_table",
            "schema_version": "1.0",
            "state": "done",
            "title": query[:140] if query else "Comparison",
            "data": {
                "is_vehicle": bool(json_spec.get("is_vehicle", is_vehicle)),
                "assumed_year_variant": assumed_yv,
                "criteria": list(json_spec.get("criteria") or slots.get("criteria") or []),
                "columns": cols_out,
                "rows": list(json_spec.get("rows") or []),
                "sources": sources_meta,
            },
        }
        ok, clean, _err = validate_artifact(payload)
        return clean if ok else None

    md_headers, md_rows = _parse_markdown_table(raw_text)
    raw_entities = md_headers or list(slots.get("entities") or [])
    if len(raw_entities) < 2 or len(raw_entities) > 4:
        return None

    cols_out = [
        parse_vehicle_header(ent, assumed_base=assumed_yv) if is_vehicle else {"name": str(ent), "year": "", "variant": ""}
        for ent in raw_entities[:4]
    ]

    criteria_list = list(slots.get("criteria") or [])
    rows_out: list[dict[str, Any]] = []
    for crit_label, cell_strs in md_rows:
        criteria_list.append(crit_label)
        cells_out: list[dict[str, Any]] = []
        for raw_cell in cell_strs:
            c_txt = re.sub(r"\[unsourced\]", "", raw_cell or "").strip()
            m_cite = re.search(r"\[(\d+)\]", c_txt)
            src_idx = int(m_cite.group(1)) if m_cite else None
            val_no_cite = re.sub(r"\[\d+\]", "", c_txt).strip()
            if not val_no_cite or val_no_cite.lower().startswith("unknown") or "[unsourced]" in (raw_cell or ""):
                reason_m = re.search(r"\(([^)]+)\)", val_no_cite)
                cells_out.append(
                    {
                        "value": "unknown",
                        "unit": "",
                        "source_index": None,
                        "read_at": "",
                        "reason": reason_m.group(1).strip() if reason_m else "not stated in read sources",
                    }
                )
            elif src_idx is not None and 1 <= src_idx <= len(sources_meta):
                cells_out.append(
                    {
                        "value": val_no_cite,
                        "unit": "",
                        "source_index": src_idx,
                        "read_at": sources_meta[src_idx - 1]["read_at"],
                        "reason": "",
                    }
                )
            else:
                cells_out.append(
                    {
                        "value": "unknown",
                        "unit": "",
                        "source_index": None,
                        "read_at": "",
                        "reason": "not verified in read sources",
                    }
                )
        rows_out.append({"criterion": crit_label, "cells": cells_out})

    # If the model returned narrative instead of a Markdown table, preserve skeleton rows with explicit unknown reasons
    if not rows_out:
        default_crits = criteria_list or (
            ["Price", "Powertrain", "Range / Fuel economy", "Cargo space"]
            if is_vehicle
            else ["Price", "Specifications", "Key strength"]
        )
        criteria_list = list(default_crits)
        for crit in default_crits:
            rows_out.append(
                {
                    "criterion": crit,
                    "cells": [
                        {
                            "value": "unknown",
                            "unit": "",
                            "source_index": None,
                            "read_at": "",
                            "reason": "no structured comparison row extracted from answer",
                        }
                        for _ in cols_out
                    ],
                }
            )

    payload = {
        "id": artifact_id,
        "type": "comparison_table",
        "schema_version": "1.0",
        "state": "done",
        "title": query[:140] if query else "Comparison",
        "data": {
            "is_vehicle": is_vehicle,
            "assumed_year_variant": assumed_yv,
            "criteria": list(dict.fromkeys(criteria_list)),
            "columns": cols_out,
            "rows": rows_out,
            "sources": sources_meta,
        },
    }
    ok, clean, _err = validate_artifact(payload)
    return clean if ok else None
