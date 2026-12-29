#!/usr/bin/env python3
"""
Satz v0.48 Brain record mapping (M2, reused by the M3 migration): pure functions that convert between the
legacy layout (`registry.yaml` `brain://registry/v2` entries plus per-entity Markdown frontmatter) and rows of
the graph store (`satz_brain_store.BrainStore`).

No I/O, no logging, no exceptions that carry content.

Store row conventions (keys are `entities` column names; JSON columns hold decoded dicts/lists):
    attributes_json   user-visible attributes (keys without a leading `$`)
    provenance_json   `$`-prefixed attribute keys (`$source`, `$item_key`, `$cluster_id`, `$published_ts`, ...)
                      plus two reserved keys that are never attributes:
                        `$$registry`  extra top-level keys of the registry entry (`updated`, `pinned`,
                                      `updated_at`, `published_at`, `synced_at`, `$published_ts`, ...), so
                                      `row_to_registry_entry` rebuilds the exact legacy entry
                        `$$internal`  store-only bookkeeping (owner of the file, original note slug); never
                                      written to any mirror
Aliases: the store alias table holds the entity name first, then the legacy aliases (display form). The
registry entry drops aliases whose normalized form equals the name's (documented normalisation).
Relationships: typed rows `{type, target, since, until, role, metadata, confidence, source}`.
"""

from __future__ import annotations

import ast
import json
import math
import re
import unicodedata
from datetime import datetime, timezone
from typing import Any

RESERVED_REGISTRY = "$$registry"
RESERVED_INTERNAL = "$$internal"
RESERVED_PROVENANCE_KEYS = (RESERVED_REGISTRY, RESERVED_INTERNAL)
REGISTRY_BASE_KEYS = ("$type", "$status", "$ref", "name", "tier", "summary", "aliases", "attributes")
BODY_HEAD_MAX = 16000
EVENTS_IN_FILE = 12
LITERAL_MAX_CHARS = 20000
LITERAL_MAX_DEPTH = 8
ENTITY_SCHEMA_V3 = "brain://entity/v3"
SKILL_FM_KEYS = (
    "trigger_examples",
    "required_context",
    "step_graph",
    "send_gate_steps",
    "domain_recipes",
    "last_success_at",
    "redteam_passed",
    "redteam_checked_at",
    "redteam_cases_run",
    "redteam_summary",
)
_REL_FIELDS = ("since", "until", "role")
_WS_RE = re.compile(r"\s+")
_WIKILINK_RE = re.compile(r"^\[\[(.+?)\]\]$")


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def normalize_alias(text: Any) -> str:
    """NFC + casefold + collapsed whitespace (same rule as satz_brain_store.normalize_alias)."""
    s = unicodedata.normalize("NFC", str(text or "")).casefold()
    s = unicodedata.normalize("NFC", s)
    return _WS_RE.sub(" ", s).strip()


def truthy(val: Any) -> bool:
    """Legacy flag semantics: bool, non-zero number, or '1'/'true'/'yes'."""
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0
    return str(val or "").strip().lower() in ("1", "true", "yes")


def parse_ts(val: Any) -> float | None:
    """Legacy timestamp parsing (satz_brain._parse_ts): epoch > 1e9, ISO datetime, or a date (noon UTC)."""
    if val is None or val == "" or isinstance(val, bool):
        return None
    if isinstance(val, datetime):
        dt = val if val.tzinfo is not None else val.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    if isinstance(val, (int, float)):
        v = float(val)
        return v if v > 1_000_000_000.0 and math.isfinite(v) else None
    s = str(val).strip()
    if not s:
        return None
    try:
        v = float(s)
        if v > 1_000_000_000.0 and math.isfinite(v):
            return v
    except ValueError:
        pass
    try:
        iso_s = s.replace("Z", "+00:00")
        if len(iso_s) == 10 and iso_s[4] == "-" and iso_s[7] == "-":
            iso_s += "T12:00:00+00:00"
        dt = datetime.fromisoformat(iso_s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except (TypeError, ValueError):
        return None


def iso_from_ts(ts: float) -> str:
    """UTC ISO seconds, legacy format `YYYY-MM-DDTHH:MM:SSZ`."""
    return datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def date_from_ts(ts: float) -> str:
    """UTC date `YYYY-MM-DD`."""
    return datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime("%Y-%m-%d")


def _as_dict(val: Any) -> dict[str, Any]:
    return dict(val) if isinstance(val, dict) else {}


def _as_str_list(val: Any) -> list[str]:
    if isinstance(val, (list, tuple)):
        return [str(v).strip() for v in val if v is not None and str(v).strip()]
    if isinstance(val, str) and val.strip():
        return [val.strip()]
    return []


def _tier(val: Any) -> int:
    try:
        return 1 if int(val or 2) == 1 else 2
    except (TypeError, ValueError):
        return 2


def _float_or_none(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


# ---------------------------------------------------------------------------
# Strict literal parser (never eval)
# ---------------------------------------------------------------------------


class _LiteralRejected(ValueError):
    """Text is not a plain dict/list/str/int/float/bool literal."""


def _literal_node(node: ast.AST, depth: int) -> Any:
    if depth > LITERAL_MAX_DEPTH:
        raise _LiteralRejected("depth")
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (str, bool, int, float)):
            return node.value
        raise _LiteralRejected("constant")
    if isinstance(node, ast.Dict):
        out: dict[Any, Any] = {}
        for k, v in zip(node.keys, node.values):
            if k is None:
                raise _LiteralRejected("unpack")
            key = _literal_node(k, depth + 1)
            if not isinstance(key, (str, int, float, bool)):
                raise _LiteralRejected("key")
            out[key] = _literal_node(v, depth + 1)
        return out
    if isinstance(node, ast.List):
        return [_literal_node(el, depth + 1) for el in node.elts]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        operand = node.operand
        if isinstance(operand, ast.Constant) and isinstance(operand.value, (int, float)) and not isinstance(operand.value, bool):
            return -operand.value if isinstance(node.op, ast.USub) else operand.value
    raise _LiteralRejected("node")


def parse_strict_literal(text: str) -> Any:
    """Parses a Python-repr style literal made only of dict, list, str, int, float and bool.

    Raises ValueError for anything else (None, names, calls, sets, tuples, operators). Never evaluates code.
    """
    s = str(text or "").strip()
    if not s or len(s) > LITERAL_MAX_CHARS:
        raise _LiteralRejected("size")
    try:
        tree = ast.parse(s, mode="eval")
    except (SyntaxError, ValueError, MemoryError, RecursionError) as exc:
        raise _LiteralRejected("syntax") from exc
    return _literal_node(tree.body, 0)


# ---------------------------------------------------------------------------
# Relationships
# ---------------------------------------------------------------------------


def _clean_target(text: Any) -> str:
    s = _WS_RE.sub(" ", str(text if text is not None else "")).strip()
    m = _WIKILINK_RE.match(s)
    if m:
        s = m.group(1).strip()
    return s


def _rel_from_dict(d: dict[Any, Any], default_type: str) -> dict[str, Any] | None:
    rtype = str(d.get("type") or d.get("rel") or d.get("relation") or default_type or "relates_to").strip() or "relates_to"
    raw_target = d.get("target")
    if raw_target is None:
        for key in ("dst", "to", "name", "slug", "id", "$id"):
            if d.get(key) is not None:
                raw_target = d.get(key)
                break
    if isinstance(raw_target, (dict, list)) or raw_target is None:
        return None
    target = _clean_target(raw_target)
    if not target:
        return None
    rel: dict[str, Any] = {"type": rtype, "target": target}
    for key in _REL_FIELDS:
        val = d.get(key)
        if val is not None and str(val).strip() != "":
            rel[key] = str(val)
    meta = d.get("metadata")
    if isinstance(meta, dict) and meta:
        rel["metadata"] = dict(meta)
    conf = _float_or_none(d.get("confidence"))
    if conf is not None:
        rel["confidence"] = conf
    src = d.get("source")
    if isinstance(src, str) and src.strip():
        rel["source"] = src.strip()
    return rel


def parse_legacy_relationships(value: Any) -> tuple[list[dict[str, Any]], int]:
    """Normalizes legacy relationship values into typed rows; returns (rows, rejects).

    Accepts a dict of lists (relation key -> targets), a list (targets under `relates_to`), dict or string items,
    and strings that are Python dict/list reprs (parsed with `parse_strict_literal`, never eval). A string that
    looks like a literal but is not a plain literal, or a literal without a target, becomes
    `{type: "relates_to", target: <text>}` and counts as one reject. Plain strings are targets (`[[x]]` is
    unwrapped). Duplicates by (type, target) keep the last row.
    """
    rows: list[dict[str, Any]] = []
    rejects = 0

    def add_item(item: Any, default_type: str) -> None:
        nonlocal rejects
        if item is None:
            return
        if isinstance(item, dict):
            rel = _rel_from_dict(item, default_type)
            if rel is None:
                rejects += 1
                text = _clean_target(json.dumps(item, ensure_ascii=False, default=str))
                if text:
                    rows.append({"type": "relates_to", "target": text})
                return
            rows.append(rel)
            return
        if isinstance(item, (list, tuple)):
            for sub in item:
                add_item(sub, default_type)
            return
        if isinstance(item, str):
            s = item.strip()
            if not s:
                return
            if (s.startswith("{") and s.endswith("}")) or (s.startswith("[") and s.endswith("]") and not s.startswith("[[")):
                try:
                    parsed = parse_strict_literal(s)
                except ValueError:
                    rejects += 1
                    rows.append({"type": "relates_to", "target": _WS_RE.sub(" ", s)})
                    return
                if isinstance(parsed, dict):
                    rel = _rel_from_dict(parsed, default_type)
                    if rel is None:
                        rejects += 1
                        rows.append({"type": "relates_to", "target": _WS_RE.sub(" ", s)})
                        return
                    rows.append(rel)
                    return
                if isinstance(parsed, list):
                    for sub in parsed:
                        add_item(sub, default_type)
                    return
            target = _clean_target(s)
            if target:
                rows.append({"type": default_type or "relates_to", "target": target})
            return
        if isinstance(item, (int, float)) and not isinstance(item, bool):
            rows.append({"type": default_type or "relates_to", "target": str(item)})
            return
        rejects += 1

    if value is None or value == "" or value == {} or value == []:
        return [], 0
    if isinstance(value, dict):
        for key, items in value.items():
            rtype = str(key or "").strip() or "relates_to"
            add_item(items if isinstance(items, (list, tuple)) else [items], rtype)
    elif isinstance(value, (list, tuple)):
        add_item(list(value), "relates_to")
    elif isinstance(value, str):
        s = value.strip()
        if s.startswith("{") and s.endswith("}"):
            try:
                parsed = parse_strict_literal(s)
            except ValueError:
                parsed = None
            if isinstance(parsed, dict) and not ("target" in parsed or "type" in parsed):
                return parse_legacy_relationships(parsed)
        add_item(s, "relates_to")
    else:
        rejects += 1
    dedup: dict[tuple[str, str], dict[str, Any]] = {}
    for rel in rows:
        dedup.pop((rel["type"], rel["target"]), None)
        dedup[(rel["type"], rel["target"])] = rel
    return list(dedup.values()), rejects


def render_relationships(rels: list[dict[str, Any]]) -> dict[str, list[Any]]:
    """Legacy frontmatter shape: {type: [target | {type, target, since, until, role}]} (no stringified dicts)."""
    out: dict[str, list[Any]] = {}
    for rel in rels or []:
        rtype = str(rel.get("type") or "relates_to")
        target = str(rel.get("target") if rel.get("target") is not None else rel.get("dst_text") or "")
        if not target:
            continue
        extra = {k: rel.get(k) for k in _REL_FIELDS if rel.get(k) not in (None, "")}
        item: Any = target if not extra else {"type": rtype, "target": target, **extra}
        bucket = out.setdefault(rtype, [])
        if item not in bucket:
            bucket.append(item)
    return out


def render_pmos_relationships(rels: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """PM-OS v3 `$relationships` typed list: [{type, target, since, until, role}] (empty fields omitted)."""
    out: list[dict[str, Any]] = []
    for rel in rels or []:
        target = str(rel.get("target") if rel.get("target") is not None else rel.get("dst_text") or "")
        if not target:
            continue
        item: dict[str, Any] = {"type": str(rel.get("type") or "relates_to"), "target": target}
        for key in _REL_FIELDS:
            if rel.get(key) not in (None, ""):
                item[key] = rel.get(key)
        out.append(item)
    return out


def relationship_types(rels: list[dict[str, Any]]) -> list[str]:
    """Relationship keys in render order (what legacy `get_entity()['relationships']` returns)."""
    return list(render_relationships(rels).keys())


# ---------------------------------------------------------------------------
# Attributes
# ---------------------------------------------------------------------------


def split_attributes(attrs: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """Splits attributes into (user_attrs, provenance): `$`-prefixed keys go to provenance."""
    user: dict[str, Any] = {}
    prov: dict[str, Any] = {}
    for k, v in _as_dict(attrs).items():
        key = str(k)
        if key in RESERVED_PROVENANCE_KEYS:
            continue
        (prov if key.startswith("$") else user)[key] = v
    return user, prov


def merge_attributes(user: Any, prov: Any) -> dict[str, Any]:
    """Inverse of split_attributes (reserved provenance keys dropped)."""
    out = dict(_as_dict(user))
    for k, v in _as_dict(prov).items():
        if k not in RESERVED_PROVENANCE_KEYS:
            out[k] = v
    return out


def registry_extras(row: dict[str, Any]) -> dict[str, Any]:
    """The `$$registry` extras stored on a row (copy)."""
    return dict(_as_dict(_as_dict(row.get("provenance_json")).get(RESERVED_REGISTRY)))


def internal_meta(row: dict[str, Any]) -> dict[str, Any]:
    """The `$$internal` bookkeeping stored on a row (copy)."""
    return dict(_as_dict(_as_dict(row.get("provenance_json")).get(RESERVED_INTERNAL)))


# ---------------------------------------------------------------------------
# Frontmatter reader (external edits)
# ---------------------------------------------------------------------------


def _pick(fm: dict[str, Any], dollar_key: str, legacy_key: str, previous: dict[str, Any] | None, prev_key: str, conv) -> Any:
    has_d = dollar_key in fm and fm.get(dollar_key) is not None
    has_l = legacy_key in fm and fm.get(legacy_key) is not None
    d_val = conv(fm.get(dollar_key)) if has_d else None
    l_val = conv(fm.get(legacy_key)) if has_l else None
    if has_d and has_l and previous is not None and prev_key in previous:
        prev = previous.get(prev_key)
        # The key that still equals the stored value was not edited; take the other one.
        if d_val == prev and l_val != prev:
            return l_val
    if has_d:
        return d_val
    if has_l:
        return l_val
    return None


def frontmatter_reader(fm: Any, previous: dict[str, Any] | None = None) -> dict[str, Any]:
    """Normalized view of entity frontmatter: PM-OS `$`-keys first, then legacy keys.

    `previous` (optional, the same shape for the stored entity) resolves conflicts: when the `$`-key still equals
    the stored value but the legacy key differs, the legacy key was the one edited and wins.
    Returned keys: slug, type, name, status, summary, tier, aliases, tags, confidence, source, attributes,
    relationships (typed rows), rejects, note_id, has_frontmatter.
    """
    f = _as_dict(fm)

    def as_text(v: Any) -> str:
        return str(v).strip() if v is not None else ""

    def as_rels(v: Any) -> list[dict[str, Any]]:
        if isinstance(v, list) and all(isinstance(x, dict) for x in v):
            return parse_legacy_relationships(v)[0]
        return parse_legacy_relationships(v)[0]

    rel_rejects = 0
    if f.get("$relationships") is not None:
        _rows, rel_rejects_d = parse_legacy_relationships(f.get("$relationships"))
    else:
        rel_rejects_d = 0
    if f.get("relationships") is not None:
        _rows_l, rel_rejects_l = parse_legacy_relationships(f.get("relationships"))
    else:
        rel_rejects_l = 0
    rels = _pick(f, "$relationships", "relationships", previous, "relationships", as_rels)
    rel_rejects = rel_rejects_d if f.get("$relationships") is not None else rel_rejects_l
    return {
        "has_frontmatter": bool(f),
        "slug": as_text(f.get("$id") if f.get("$id") is not None else f.get("slug")),
        "type": (_pick(f, "$type", "type", previous, "type", as_text) or "").lower(),
        "name": as_text(f.get("name")),
        "status": _pick(f, "$status", "status", previous, "status", as_text) or "",
        "summary": _WS_RE.sub(" ", as_text(f.get("summary"))),
        "tier": _tier(f.get("tier")),
        "aliases": _pick(f, "$aliases", "aliases", previous, "aliases", _as_str_list) or [],
        "tags": _pick(f, "$tags", "tags", previous, "tags", _as_str_list) or [],
        "confidence": _float_or_none(f.get("$confidence", f.get("confidence"))),
        "source": as_text(f.get("$source")),
        "attributes": _as_dict(f.get("attributes")),
        "relationships": rels or [],
        "rejects": rel_rejects,
        "note_id": as_text(f.get("note_id")),
    }


# ---------------------------------------------------------------------------
# Legacy <-> store row
# ---------------------------------------------------------------------------


def legacy_events(fm_events: Any) -> list[dict[str, Any]]:
    """Frontmatter `$events` to store events: [{type, actor, summary, changes, ts}] oldest first."""
    out: list[dict[str, Any]] = []
    if not isinstance(fm_events, list):
        return out
    for ev in fm_events:
        if not isinstance(ev, dict):
            continue
        out.append(
            {
                "type": str(ev.get("type") or "event"),
                "actor": str(ev.get("actor") or "legacy"),
                "summary": str(ev.get("summary") or ""),
                "changes": ev.get("changes") if isinstance(ev.get("changes"), (list, dict)) else None,
                "ts": parse_ts(ev.get("timestamp") if ev.get("timestamp") is not None else ev.get("ts")),
            }
        )
    return out


def legacy_to_row(slug: str, registry_entry: Any, frontmatter: Any, body: str) -> dict[str, Any]:
    """Maps one legacy entity (registry entry + `.md` frontmatter + body) to store inputs.

    Returns {"row": {...entities columns...}, "aliases": [name, *aliases], "relationships": [typed rows],
    "events": [{type, actor, summary, changes, ts}], "body_head": str, "rejects": int}.
    The registry entry wins for the fields legacy reads from it; the frontmatter fills gaps (and is the only
    source of relationships and events).
    """
    entry = _as_dict(registry_entry)
    fm = _as_dict(frontmatter)
    rd = frontmatter_reader(fm)
    slug = str(slug or "").strip()
    etype = str(entry.get("$type") or rd["type"] or "note").strip() or "note"
    name = _WS_RE.sub(" ", str(entry.get("name") or rd["name"] or slug)).strip() or slug
    status = str(entry.get("$status") or rd["status"] or "active").strip() or "active"
    tier_base = _tier(entry.get("tier") if entry.get("tier") is not None else fm.get("tier"))
    summary = str(entry.get("summary") if entry.get("summary") is not None else rd["summary"] or "")
    attrs_src = entry.get("attributes") if isinstance(entry.get("attributes"), dict) else rd["attributes"]
    user_attrs, prov = split_attributes(attrs_src)
    extras = {k: v for k, v in entry.items() if k not in REGISTRY_BASE_KEYS}
    if extras:
        prov[RESERVED_REGISTRY] = extras
    alias_src = entry.get("aliases") if isinstance(entry.get("aliases"), list) else rd["aliases"]
    aliases = [name, *_as_str_list(alias_src)]
    rel_src = fm.get("$relationships") if fm.get("$relationships") is not None else fm.get("relationships")
    if rel_src is None:
        rel_src = entry.get("relationships")
    rels, rejects = parse_legacy_relationships(rel_src)
    updated_at = (
        parse_ts(entry.get("updated"))
        or parse_ts(entry.get("updated_at"))
        or parse_ts(fm.get("$updated"))
        or parse_ts(fm.get("updated"))
    )
    created_at = parse_ts(fm.get("created")) or updated_at
    if updated_at is None:
        updated_at = created_at
    row: dict[str, Any] = {
        "slug": slug,
        "type": etype,
        "name": name,
        "status": status,
        "tier_base": tier_base,
        "pinned": 1 if truthy(entry.get("pinned")) else 0,
        "summary": summary,
        "ref": str(entry.get("$ref") or ""),
        "attributes_json": user_attrs,
        "provenance_json": prov,
        "tags_json": list(rd["tags"]) if fm.get("$tags") is not None else [],
        "confidence": rd["confidence"],
        "public_figure": 1 if truthy(user_attrs.get("public_figure")) else 0,
        "private": 1 if truthy(user_attrs.get("private")) else 0,
    }
    if created_at is not None:
        row["created_at"] = created_at
    if updated_at is not None:
        row["updated_at"] = updated_at
    return {
        "row": row,
        "aliases": aliases,
        "relationships": rels,
        "events": legacy_events(fm.get("$events")),
        "body_head": str(body or "")[:BODY_HEAD_MAX],
        "rejects": rejects,
    }


def row_to_registry_entry(row: dict[str, Any], aliases: list[str] | None) -> dict[str, Any]:
    """Store row (JSON columns decoded) plus its alias list to the exact `brain://registry/v2` entry shape."""
    prov = _as_dict(row.get("provenance_json"))
    extras = _as_dict(prov.get(RESERVED_REGISTRY))
    name = str(row.get("name") or row.get("slug") or "")
    seen = {normalize_alias(name)}
    alias_out: list[str] = []
    for al in aliases or []:
        norm = normalize_alias(al)
        if norm and norm not in seen:
            seen.add(norm)
            alias_out.append(str(al))
    entry: dict[str, Any] = {
        "$type": str(row.get("type") or "note"),
        "$status": str(row.get("status") or "active"),
        "$ref": str(row.get("ref") or ""),
        "name": name,
        "tier": _tier(row.get("tier_base")),
        "summary": str(row.get("summary") or ""),
        "aliases": alias_out,
        "attributes": merge_attributes(row.get("attributes_json"), prov),
    }
    for k, v in extras.items():
        if k not in entry:
            entry[k] = v
    if "pinned" in entry or truthy(row.get("pinned")):
        # The store column is authoritative (effective tier is computed at read time from tier_base/pinned).
        entry["pinned"] = truthy(row.get("pinned"))
    if "updated" not in entry and row.get("updated_at") is not None:
        entry["updated"] = iso_from_ts(float(row["updated_at"]))
    return entry


def _fm_events(events: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    items: list[tuple[float, int, dict[str, Any]]] = []
    for idx, ev in enumerate(events or []):
        if not isinstance(ev, dict):
            continue
        ts = ev.get("ts")
        if ts is None:
            ts = parse_ts(ev.get("timestamp"))
        ts_f = float(ts) if isinstance(ts, (int, float)) else 0.0
        items.append(
            (
                ts_f,
                int(ev.get("id") or idx),
                {
                    "timestamp": iso_from_ts(ts_f) if ts_f > 0 else str(ev.get("timestamp") or ""),
                    "type": str(ev.get("type") or "event"),
                    "actor": str(ev.get("actor") or ""),
                    "summary": str(ev.get("summary") or ""),
                },
            )
        )
    items.sort(key=lambda t: (t[0], t[1]))
    return [it[2] for it in items][-EVENTS_IN_FILE:]


def row_to_frontmatter(
    row: dict[str, Any],
    aliases: list[str] | None,
    relationships: list[dict[str, Any]] | None,
    events: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    """Entity file frontmatter: the legacy keys (read by 0.7.12) plus the PM-OS Brain v3 `$`-keys (D11)."""
    entry = row_to_registry_entry(row, aliases)
    slug = str(row.get("slug") or "")
    attrs = entry["attributes"]
    updated_ts = float(row.get("updated_at") or 0.0) or (parse_ts(entry.get("updated")) or 0.0)
    created_ts = float(row.get("created_at") or 0.0) or updated_ts
    fm: dict[str, Any] = {
        "type": entry["$type"],
        "name": entry["name"],
        "slug": slug,
        "tier": entry["tier"],
        "status": entry["$status"],
        "summary": entry["summary"],
        "aliases": list(entry["aliases"]),
        "attributes": attrs,
        "relationships": render_relationships(relationships or []),
        "$updated": iso_from_ts(updated_ts) if updated_ts > 0 else "",
        "created": date_from_ts(created_ts) if created_ts > 0 else "",
        "updated": date_from_ts(updated_ts) if updated_ts > 0 else "",
        "$events": _fm_events(events),
    }
    if entry["$type"] == "skill":
        for key in SKILL_FM_KEYS:
            if key in attrs:
                fm[key] = attrs[key]
    source = str(attrs.get("$source") or attrs.get("source_url") or "")
    fm.update(
        {
            "$schema": ENTITY_SCHEMA_V3,
            "$id": slug,
            "$type": entry["$type"],
            "$status": entry["$status"],
            "$aliases": list(entry["aliases"]),
            "$tags": list(row.get("tags_json") or []) if isinstance(row.get("tags_json"), list) else [],
            "$confidence": _float_or_none(row.get("confidence")),
            "$source": source,
            "$relationships": render_pmos_relationships(relationships or []),
        }
    )
    return fm


__all__ = [
    "RESERVED_REGISTRY",
    "RESERVED_INTERNAL",
    "BODY_HEAD_MAX",
    "ENTITY_SCHEMA_V3",
    "parse_strict_literal",
    "parse_legacy_relationships",
    "render_relationships",
    "render_pmos_relationships",
    "relationship_types",
    "split_attributes",
    "merge_attributes",
    "registry_extras",
    "internal_meta",
    "frontmatter_reader",
    "legacy_events",
    "legacy_to_row",
    "row_to_registry_entry",
    "row_to_frontmatter",
    "parse_ts",
    "iso_from_ts",
    "date_from_ts",
    "normalize_alias",
    "truthy",
]
