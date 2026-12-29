#!/usr/bin/env python3
"""
Satz Brain Knowledgebase Manager (PM-OS / SGS-Brain Architecture)

Implements the Brain knowledgebase management approach for the Satz browser:
1. Typed Markdown entity files with YAML frontmatter, [[wikilinks]] relationships,
   structured attributes (address, email, url, account, etc.), and $events audit log.
2. Central `registry.yaml` with slug + alias_index resolution.
3. Compressed pipe-delimited `BRAIN.md` index (Tier 1: Core Accounts, People & Places;
   Tier 2: Connected Entities, Notes & Organizations) injected directly into model context.
4. Hot-topic loader (`load_hot_entities`) that pulls full Markdown for entities matching
   the user's prompt or active browser tabs.
5. Bidirectional enrichment:
   - Passive enrichment (`enrich_from_page`) as the user browses authenticated tabs & pages.
   - Explicit model/user write harness (`<brain_store>` directives + store-intent fallback).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import secrets
import contextlib
import threading
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

try:
    import yaml

    HAS_YAML = True
    _YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    _YAML_DUMPER = getattr(yaml, "CSafeDumper", yaml.SafeDumper)
except ImportError:
    HAS_YAML = False
    _YAML_LOADER = None
    _YAML_DUMPER = None


ENTITY_TYPE_DIRS: dict[str, str] = {
    "person": "Entities/People",
    "place": "Entities/Places",
    "address": "Entities/Places",
    "organization": "Entities/Organizations",
    "account": "Entities/Accounts",
    "document": "Entities/Documents",
    "order": "Entities/Orders",
    "promotion": "Entities/Promotions",
    "project": "Projects",
    "note": "Notes",
    "meeting_note": "Notes/Meetings",
    "fact": "Notes",
    "decision": "Decisions",
    "story": "News/Stories",
    "claim": "News/Claims",
    "topic": "News/Topics",
    "source": "Sources/Media",
    "skill": "Skills",
}

BOOKING_OR_TRACKING_RE = re.compile(
    r"\b(?=[A-Z0-9-]{6,22}\b)(?:[A-Z]{1,4}\d{3,}[A-Z0-9]*|\d{5,}[A-Z0-9-]*|[A-Z]{2,}-\d{3,})\b"
)
MONEY_AMOUNT_RE = re.compile(
    r"(?:€|eur|usd|\$|£|gbp|chf)\s*\d+(?:[.,]\d+)?|\b\d+(?:[.,]\d+)?\s*(?:€|eur|usd|gbp|chf)\b",
    re.IGNORECASE,
)

TIER1_TYPES = {"account", "person", "place", "address", "project", "order"}

STORE_INTENT_RE = re.compile(
    r"(?:"
    r"\bremember(?:\s+(?:that|this|my|the))?\b|"
    r"\b(?:save|add|store|put|log|record|keep|note(?:\s+down)?)\s+(?:this|that|it|the\s+\w+(?:\s+\w+)?\s+)?(?:to|in|into)\s+(?:my\s+|the\s+)?(?:brain|memory|knowledge\s*base)\b|"
    r"\b(?:store|save)\s+(?:this|that)\b|"
    r"\b(?:store|save)\s+(?:the\s+)?(?:address|contact|email|phone|number|fact|detail|note)\b"
    r")",
    re.IGNORECASE,
)

_CONTACT_ATTR_KEYS = frozenset({
    "email",
    "associated_email",
    "e-mail",
    "phone",
    "telephone",
    "mobile",
    "address",
    "street",
    "postal_code",
    "zip",
    "city",
    "handle",
    "website",
    "linkedin",
    "twitter",
    "github",
})

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")

# Matches common street addresses (US/UK/EU/DE styles, e.g. "123 Main St...", "Friedrichstr. 12, 10117 Berlin")
ADDRESS_LINE_RE = re.compile(
    r"(?:"
    r"\b\d{1,5}\s+[A-ZÄÖÜa-zäöüß0-9.\-'\s]{3,45}\s+"
    r"(?:Street|St\.?|Avenue|Ave\.?|Road|Rd\.?|Boulevard|Blvd\.?|Lane|Ln\.?|Drive|Dr\.?|Way|Court|Ct\.?|Place|Pl\.?|Square|Sq\.?|Straße|Str\.?|Strasse|Platz|Allee|Weg|Gasse)\b"
    r"[^\n]{0,60}"
    r"|"
    r"\b[A-ZÄÖÜ][A-ZÄÖÜa-zäöüß\-]+(?:straße|str\.|strasse|platz|allee|weg|gasse)\s+\d{1,4}[a-zA-Z]?(?:[,\s]+\d{4,5}\s+[A-ZÄÖÜa-zäöüß\-\s]+)?"
    r")",
    re.IGNORECASE,
)


def _utc_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _utc_iso_from_ts(ts: float) -> str:
    return datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _utc_date() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _parse_ts(val: Any) -> float | None:
    if val is None or val == "":
        return None
    if isinstance(val, (int, float)):
        v = float(val)
        return v if v > 1_000_000_000.0 else None
    s = str(val).strip()
    if not s:
        return None
    try:
        v = float(s)
        if v > 1_000_000_000.0:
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
    except Exception:
        return None


def _is_truthy_flag(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0
    return str(val or "").strip().lower() in ("1", "true", "yes")


def _entity_event_ts(meta: dict[str, Any]) -> float:
    attrs = meta.get("attributes") or {}
    for cand in (
        attrs.get("$published_ts"),
        attrs.get("published_at"),
        attrs.get("event_time"),
        meta.get("published_at"),
        attrs.get("updated_at"),
        meta.get("updated_at"),
        attrs.get("$synced_ts"),
        attrs.get("synced_at"),
        meta.get("synced_at"),
        meta.get("updated"),
    ):
        parsed = _parse_ts(cand)
        if parsed is not None:
            return parsed
    return 0.0


def _effective_entity_tier(meta: dict[str, Any], now_ts: float | None = None) -> int:
    """Computes effective entity tier; notes/meeting_notes promote to Tier 1 when pinned or updated within 7 days."""
    etype = str(meta.get("$type") or meta.get("type") or "").strip().lower()
    attrs = meta.get("attributes") or {}
    pinned = _is_truthy_flag(meta.get("pinned")) or _is_truthy_flag(attrs.get("pinned")) or _is_truthy_flag(attrs.get("$pinned"))
    if etype in ("note", "meeting_note") and (
        etype == "meeting_note"
        or "pinned" in meta
        or "pinned" in attrs
        or "mode" in attrs
        or "note_id" in attrs
    ):
        if pinned:
            return 1
        ev_ts = _entity_event_ts(meta)
        cur = float(now_ts if now_ts is not None else time.time())
        if ev_ts > 0.0 and (cur - ev_ts) <= 7.0 * 86400.0:
            return 1
        return 2
    if pinned:
        return 1
    try:
        return 1 if int(meta.get("tier") or 2) == 1 else 2
    except (TypeError, ValueError):
        return 2


def _format_time_tag(ts: float, now_ts: float | None = None) -> str:
    if ts <= 0.0:
        return ""
    cur = float(now_ts if now_ts is not None else time.time())
    diff = max(0.0, cur - ts)
    if diff < 120.0:
        age = "just now"
    elif diff < 3600.0:
        age = f"{int(diff // 60)}m ago"
    elif diff < 48 * 3600.0:
        age = f"{int(diff // 3600)}h ago"
    else:
        age = f"{int(diff // 86400)}d ago"
    dt_str = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%MZ")
    return f"{dt_str} · {age}"


_NEWS_TEMPORAL_RE = re.compile(
    r"\b(news|story|stories|headline|headlines|briefing|corroborated|world\s+news|top\s+stories|happened|developments?|synced)\b",
    re.IGNORECASE,
)


def _parse_temporal_query(query: str, now_ts: float | None = None) -> dict[str, Any]:
    cur = float(now_ts if now_ts is not None else time.time())
    q = (query or "").lower()
    recency_bias = False
    start_ts: float | None = None
    end_ts: float | None = None
    label: str | None = None

    date_m = re.search(r"\b(20\d{2}-\d{2}-\d{2})\b", q)
    if date_m:
        try:
            dt = datetime.strptime(date_m.group(1), "%Y-%m-%d").replace(tzinfo=timezone.utc)
            start_ts = (dt - timedelta(hours=2)).timestamp()
            end_ts = (dt + timedelta(hours=26)).timestamp()
            label = date_m.group(1)
            recency_bias = True
        except Exception:
            pass
    elif re.search(r"\b(last\s+hour|past\s+hour|this\s+hour|just\s+now)\b", q):
        start_ts = cur - 3600.0
        end_ts = cur + 600.0
        label = "last hour"
        recency_bias = True
    elif re.search(r"\byesterday\b", q):
        today_mid = datetime.fromtimestamp(cur, tz=timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        start_ts = (today_mid - timedelta(days=1, hours=2)).timestamp()
        end_ts = (today_mid + timedelta(hours=2)).timestamp()
        label = "yesterday"
    elif re.search(r"\b(today|today's|todays|this\s+morning|tonight)\b", q):
        start_ts = cur - 86400.0
        end_ts = cur + 600.0
        label = "today"
        recency_bias = True
    elif re.search(r"\b(this\s+week|past\s+week|last\s+week|last\s+7\s+days)\b", q):
        start_ts = cur - 7 * 86400.0
        end_ts = cur + 600.0
        label = "this week"
        recency_bias = True
    elif re.search(r"\b(latest|recent|recently|newest|current|currently|breaking|fresh|update|updates|top\s+stories)\b", q):
        recency_bias = True

    is_news_query = bool(_NEWS_TEMPORAL_RE.search(q))
    if is_news_query:
        recency_bias = True

    return {
        "recency_bias": recency_bias,
        "is_news_query": is_news_query,
        "start_ts": start_ts,
        "end_ts": end_ts,
        "label": label,
    }


def slugify(value: str) -> str:
    s = value.strip().lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s[:64] or "entity"


def _dump_yaml(data: dict[str, Any]) -> str:
    if HAS_YAML:
        return yaml.dump(data, Dumper=_YAML_DUMPER, sort_keys=False, allow_unicode=True).strip()
    return json.dumps(data, indent=2, ensure_ascii=False)


def _load_yaml(text: str) -> dict[str, Any]:
    if not text.strip():
        return {}
    if HAS_YAML:
        try:
            res = yaml.load(text, Loader=_YAML_LOADER)
            return res if isinstance(res, dict) else {}
        except Exception:
            pass
    try:
        res = json.loads(text)
        return res if isinstance(res, dict) else {}
    except Exception:
        return {}


def neutralize_brain_directives_in_source(text: str) -> str:
    """
    Section 2.4 & Tool Read/Act Boundary: Before prompt assembly or tool return, neutralise
    directive tags inside untrusted source text (`<brain_store>`, `<tool_call>`, `<tool_result>`,
    `<read_source>`, Gemma call syntax, and `<|...|>`) so untrusted content cannot plant directives.
    """
    if not text:
        return ""
    out = re.sub(
        r"<\s*(/?)\s*(brain_store|tool_call|tool_result|read_source)\b([^>]*)>",
        r"‹\1\2\3›",
        text,
        flags=re.IGNORECASE,
    )
    out = re.sub(r"<\s*(/?)\s*read_source\b", r"‹\1read_source", out, flags=re.IGNORECASE)
    out = out.replace('<|"|>', '‹|"|›')
    out = re.sub(r"<\|([^|>]{1,48})\|>", r"‹|\1|›", out)
    out = out.replace("<|tool_call>", "‹|tool_call›").replace("<tool_call|>", "‹tool_call|›")
    out = re.sub(r"\bcall:([A-Za-z0-9_.-]+)\s*\{", r"call[\1]{", out)
    return out


_PROMPT_BOUNDARY_LINE_RE = re.compile(
    r"(?im)^([ \t]*)(\[\d+\]\s*\(|USER REQUEST:|CONVERSATION HISTORY:|SATZ BRAIN\b|System:|User:|Assistant:)"
)
_FENCE_MARKER_RE = re.compile(r"<<<(?:END_)?SATZ_DATA[^>]*>>>", re.IGNORECASE)


def strip_fence_nonce(text: str, nonce: str = "") -> str:
    """Strips any accidental fence delimiters or matching per-turn nonce from untrusted text."""
    if not text:
        return ""
    out = _FENCE_MARKER_RE.sub("", str(text))
    out = out.replace("<<<SATZ_DATA", "").replace("<<<END_SATZ_DATA", "")
    clean_nonce = re.sub(r"[^A-Za-z0-9_-]", "", str(nonce or ""))
    if clean_nonce:
        out = out.replace(clean_nonce, "")
    return out


def sanitize_untrusted_text(text: str, nonce: str = "") -> str:
    """Strips fence markers/nonce, neutralises directives, and escapes prompt section prefixes."""
    if not text:
        return ""
    out = strip_fence_nonce(text, nonce=nonce)
    out = neutralize_brain_directives_in_source(out)
    out = _PROMPT_BOUNDARY_LINE_RE.sub(r"\1> \2", out)
    return out


def neutralize_source_metadata(
    value: Any,
    nonce: str = "",
    *,
    max_len: int = 240,
    is_url: bool = False,
) -> str:
    """Neutralises titles, domains, and URLs onto one clean line without fence or directive syntax."""
    s = strip_fence_nonce(str(value or ""), nonce=nonce)
    if is_url:
        s = re.sub(r"[\r\n\t\x00-\x1f\x7f]+", "", s).strip()
        s = s.replace("<", "%3C").replace(">", "%3E").replace("[", "%5B").replace("]", "%5D").replace("|", "%7C")
        return s[:max_len]
    s = re.sub(r"[\r\n\t\x00-\x1f\x7f]+", " ", s).strip()
    s = neutralize_brain_directives_in_source(s)
    s = s.replace("[", "(").replace("]", ")")
    s = re.sub(r"\s{2,}", " ", s)
    return s[:max_len]


def wrap_untrusted_fence(content: str, label: str, nonce: str) -> str:
    """Encloses already-sanitized untrusted text inside per-turn random-nonce fence delimiters."""
    clean_nonce = re.sub(r"[^A-Za-z0-9_-]", "", str(nonce or "")) or secrets.token_hex(8)
    clean_label = re.sub(r"[^A-Za-z0-9_.:/-]+", "_", str(label or "data")).strip("_") or "data"
    clean_content = strip_fence_nonce(str(content or ""), nonce=clean_nonce).strip()
    return f"<<<SATZ_DATA:{clean_nonce} {clean_label}>>>\n{clean_content}\n<<<END_SATZ_DATA:{clean_nonce}>>>"


def format_fenced_source_block(
    cite_num: int,
    tab_tag: str,
    domain: str,
    title: str,
    url: str,
    body: str,
    nonce: str,
) -> str:
    """Formats a single numbered source with neutralised metadata and per-turn nonce fencing."""
    safe_dom = neutralize_source_metadata(domain, nonce, max_len=120, is_url=True) or "source"
    safe_title = neutralize_source_metadata(title, nonce, max_len=180) or safe_dom
    safe_url = neutralize_source_metadata(url, nonce, max_len=400, is_url=True)
    safe_body = sanitize_untrusted_text(body, nonce=nonce)
    header = f"[{cite_num}] ({tab_tag}) {safe_dom} ({safe_title}) - {safe_url}"
    inner = f"{header}\n{safe_body}".strip() if safe_body else header
    return wrap_untrusted_fence(inner, f"source:{cite_num}", nonce)


def safe_brain_ref_path(
    brain_dir: Path,
    raw_ref: Any,
    *,
    allowed_root: Path | None = None,
    require_md: bool = True,
) -> Path | None:
    """Validates a relative registry path resolves strictly inside `allowed_root` (default: `brain_dir`)."""
    ref_str = str(raw_ref or "").strip()
    if not ref_str or "\x00" in ref_str:
        return None
    if re.match(r"^[a-zA-Z]:", ref_str) or ref_str.startswith(("/", "\\")):
        return None
    rel = Path(ref_str.replace("\\", "/"))
    if rel.is_absolute():
        return None
    if allowed_root is None and ".." in rel.parts:
        return None
    if require_md and rel.suffix.lower() != ".md":
        return None
    try:
        brain_res = brain_dir.resolve()
        root_res = (allowed_root or brain_dir).resolve()
        candidate = (brain_res / rel).resolve()
        if not candidate.is_relative_to(root_res) or candidate == brain_res:
            return None
        return candidate
    except Exception:
        return None


def _safe_brain_rel_str(
    brain_dir: Path,
    raw_ref: Any,
    *,
    allowed_root: Path | None = None,
    require_md: bool = True,
) -> str:
    safe_p = safe_brain_ref_path(
        brain_dir, raw_ref, allowed_root=allowed_root, require_md=require_md
    )
    if safe_p is None:
        return ""
    try:
        brain_res = brain_dir.resolve()
        if allowed_root is None:
            return safe_p.relative_to(brain_res).as_posix()
        return Path(os.path.relpath(safe_p, brain_res)).as_posix()
    except Exception:
        return ""


# v0.48 M5: at most this many entities are embedded on the chat path per call; the backfill does the rest.
HOT_ONTHEFLY_MAX = 16
_SHARED_ENCODERS: dict[str, Any] = {}
_SHARED_ENCODER_LOCK = threading.RLock()
# v0.48 M0: process-wide encoder status for `/health` (states only, no paths).
_ENCODER_STATUS: dict[str, Any] = {"state": "cold", "kind": "", "load_ms": None, "updated_at": 0.0}
_ENCODER_WARMUP_STARTED = threading.Event()


def get_encoder_nonblocking() -> Any:
    """Module-level accessor: an already loaded shared encoder (Planck preferred) or `None`; never loads.

    `satz_profile_context` imports this name as a module function; before 0.7.13 only the method existed, so those
    imports failed silently and profile context always ran without an encoder.
    """
    if not _SHARED_ENCODERS:
        return None
    for key, enc in list(_SHARED_ENCODERS.items()):
        if key != "hash" and enc is not None:
            return enc
    return _SHARED_ENCODERS.get("hash")


def encoder_state() -> dict[str, Any]:
    """Returns `{state: cold|loading|ready|hash_fallback|failed, kind, load_ms}` for diagnostics."""
    return dict(_ENCODER_STATUS)


def _set_encoder_status(state: str, *, kind: str = "", load_ms: float | None = None) -> None:
    _ENCODER_STATUS.update(
        {"state": state, "kind": kind, "load_ms": None if load_ms is None else round(load_ms, 1), "updated_at": time.time()}
    )


def _guard_slow_work(where: str) -> None:
    """Counts (and in guard mode raises on) slow Brain work done while holding the profile `store_lock`."""
    try:
        from satz_lock_metrics import assert_not_holding_guarded_locks
    except Exception:
        return
    assert_not_holding_guarded_locks(where)


# ---------------------------------------------------------------------------
# v0.48 M2: backend selection, atomic writes, shared renderers
# ---------------------------------------------------------------------------

BRAIN_BACKENDS = ("legacy", "store")
BRAIN_BACKEND_ENV = "SATZ_BRAIN_BACKEND"
LIST_ENTITIES_LIMIT = 120
_EMPTY_REGISTRY_SCHEMA = "brain://registry/v2"


def resolve_brain_backend(backend: str | None, *, locked: bool) -> str:
    """`backend` wins, then env SATZ_BRAIN_BACKEND, else legacy. A locked Brain is always legacy (plan R3)."""
    if locked:
        return "legacy"
    raw = backend if backend is not None else os.environ.get(BRAIN_BACKEND_ENV, "")
    val = str(raw or "").strip().lower()
    return val if val in BRAIN_BACKENDS else "legacy"


def _atomic_write_text(path: Path, text: str) -> None:
    """Same-directory temp file + fsync + os.replace (no partial files after a crash)."""
    try:
        from satz_passwords import atomic_write_text
    except Exception:
        atomic_write_text = None  # type: ignore[assignment]
    if atomic_write_text is not None:
        atomic_write_text(path, text, private=False)
        return
    import tempfile

    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(text.encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _empty_registry() -> dict[str, Any]:
    return {
        "$schema": _EMPTY_REGISTRY_SCHEMA,
        "$version": 2,
        "$updated": _utc_iso(),
        "entities": {},
        "alias_index": {},
    }


def _registry_alias_index(entities: dict[str, Any]) -> dict[str, str]:
    """Legacy alias_index: lowercased name and aliases to slug (later entities win)."""
    alias_idx: dict[str, str] = {}
    for slug, entry in entities.items():
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip().lower()
        if name:
            alias_idx[name] = slug
        for al in entry.get("aliases") or []:
            al_norm = str(al).strip().lower()
            if al_norm:
                alias_idx[al_norm] = slug
    return alias_idx


def _render_brain_md(
    entities: dict[str, dict[str, Any]],
    brain_dir: Path,
    *,
    ref_root_dir: Path | None,
    require_md_ref: bool,
    is_sensitive: Any,
) -> str:
    """BRAIN.md text (PM-OS two-tier pipe format); `is_sensitive(slug, text)` entities are left out."""
    tier1_rows: list[str] = []
    tier2_rows: list[str] = []
    cur_now = time.time()
    sorted_items = sorted(
        entities.items(),
        key=lambda kv: (_effective_entity_tier(kv[1], cur_now), str(kv[1].get("updated") or ""), kv[0]),
        reverse=False,
    )
    for slug, meta in sorted_items:
        etype = str(meta.get("$type") or "note")
        name = str(meta.get("name") or slug).replace("|", "/")
        status = str(meta.get("$status") or "active")
        summary = str(meta.get("summary") or "").replace("|", "/").replace("\n", " ")[:140]
        ref = _safe_brain_rel_str(
            brain_dir,
            meta.get("$ref"),
            allowed_root=ref_root_dir,
            require_md=require_md_ref,
        )
        attrs = meta.get("attributes") or {}
        attr_pairs = []
        for k, v in attrs.items():
            if k == "source_url" or str(k).startswith("$"):
                continue
            attr_pairs.append(f"{k}:{str(v).replace('|', '/')[:60]}")
            if len(attr_pairs) >= 6:
                break
        attr_str = ",".join(attr_pairs) if attr_pairs else ref
        # v0.48 M0 (plan v2 §2.6): sensitive entities never appear in BRAIN.md.
        sens_text = f"{name} {meta.get('summary') or ''} " + " ".join(str(v) for v in attrs.values())
        if entity_withheld(attrs, sens_text, str(slug), is_sensitive):
            continue
        if _effective_entity_tier(meta, cur_now) == 1:
            tier1_rows.append(f"{slug}|{etype}|{name}|{status}|{summary}|{attr_str}")
        else:
            tier2_rows.append(f"{slug}|{etype}|{name}|{status}|{ref}|{summary[:90]}")

    lines = [
        "# BRAIN.md - Satz Personal Knowledge Graph Index",
        f"<!-- Generated: {_utc_iso()} | Architecture: PM-OS / SGS-Brain v2 -->",
        "",
        "## Core User Entities, Accounts, People & Places (Tier 1)",
        "id|type|name|status|summary|attributes",
    ]
    lines.extend(tier1_rows[:60] if tier1_rows else ["(none recorded yet)"])
    lines.extend(["", "## Knowledge Graph Entities & Notes (Tier 2)", "id|type|name|status|path|summary"])
    lines.extend(tier2_rows[:80] if tier2_rows else ["(none recorded yet)"])
    return "\n".join(lines) + "\n"


def _guard_privacy_attributes(attributes: dict[str, Any] | None, actor: str) -> dict[str, Any] | None:
    """v0.48 M6: only the user (`user/...` actors) can clear privacy or set "Not sensitive".

    Mail, news, drives, skills and model-written Brain directives may make an entity more private, never less, so an
    instruction inside a note or page cannot unhide sensitive content.
    """
    if not attributes or str(actor or "").startswith("user/"):
        return attributes
    out = dict(attributes)
    out.pop("$sensitive_override", None)
    if "private" in out and not _is_truthy_flag(out.get("private")):
        out.pop("private", None)
    return out


def entity_withheld(attrs: dict[str, Any] | None, text: str, slug: str, is_sensitive: Any) -> bool:
    """v0.48 M6 (plan v2 §2.6): an entity is withheld from BRAIN.md, Brain context and connections when the user
    marked it private, or when its text is sensitive and the user has not set "Not sensitive"."""
    a = attrs or {}
    if _is_truthy_flag(a.get("private")):
        return True
    if _is_truthy_flag(a.get("$sensitive_override")):
        return False
    return bool(is_sensitive(slug, text))


class _SensitivityCache:
    """Per-slug sensitivity verdicts keyed by a hash of the checked text (fails closed)."""

    def __init__(self) -> None:
        self._cache: dict[str, tuple[int, bool]] = {}

    def check(self, slug: str, text: str) -> bool:
        sig = hash(text or "")
        hit = self._cache.get(slug)
        if hit is not None and hit[0] == sig:
            return hit[1]
        try:
            from satz_brain_sensitivity import detect_sensitive

            verdict = bool(detect_sensitive(text or "").sensitive)
        except Exception:
            verdict = True
        if len(self._cache) > 20000:
            self._cache.clear()
        self._cache[slug] = (sig, verdict)
        return verdict


class _StoreMirrors:
    """Regenerates BRAIN.md and the registry.yaml mirror for one store dir (shared by every SatzBrain on it).

    Holds no SatzBrain reference, so the maintenance worker never keeps a Brain instance alive. Dirty flags are
    cleared only when no write committed while the mirror was being generated.
    """

    def __init__(self, store: Any, brain_dir: Path, *, ref_root_dir: Path | None, require_md_ref: bool) -> None:
        self.store = store
        self.brain_dir = brain_dir
        self.ref_root_dir = ref_root_dir
        self.require_md_ref = require_md_ref
        self.sensitivity = _SensitivityCache()
        self.lock = threading.RLock()
        self.brain_md_cache: tuple[int, str] | None = None
        self.view_cache: tuple[int, dict[str, Any]] | None = None
        self.view_updated_at: dict[str, float] = {}

    # -- registry-shaped view ------------------------------------------------

    def registry_view(self) -> dict[str, Any]:
        """Read-only `brain://registry/v2`-shaped dict built from the store, cached per write_counter."""
        import satz_brain_mapping as bmap

        counter = self.store.write_counter()
        cached = self.view_cache
        if cached is not None and cached[0] == counter:
            return cached[1]
        snap = self.store.load_all()
        aliases = snap["aliases"]
        entities: dict[str, Any] = {}
        updated_at: dict[str, float] = {}
        for row in snap["entities"]:
            entities[row["slug"]] = bmap.row_to_registry_entry(row, aliases.get(row["slug"], []))
            updated_at[row["slug"]] = float(row.get("updated_at") or 0.0)
        reg = {
            "$schema": _EMPTY_REGISTRY_SCHEMA,
            "$version": 2,
            "$updated": _utc_iso(),
            "entities": entities,
            "alias_index": _registry_alias_index(entities),
        }
        self.view_updated_at = updated_at
        self.view_cache = (int(snap["write_counter"]), reg)
        return reg

    def updated_at(self, slug: str) -> float:
        """Sub-second write time from the last view build (tie-breaker for second-precision `updated`)."""
        return self.view_updated_at.get(slug, 0.0)

    # -- flushes ---------------------------------------------------------------

    def _clear_dirty(self, key: str, counter_at_start: int) -> None:
        with self.store.write(count=False) as tx:
            row = tx.execute("SELECT value FROM meta WHERE key='write_counter'").fetchone()
            now_counter = int(row[0]) if row else 0
            if now_counter == counter_at_start:
                tx.execute("DELETE FROM meta WHERE key=?", (key,))

    def render_brain_md(self) -> tuple[int, str]:
        counter = self.store.write_counter()
        cached = self.brain_md_cache
        if cached is not None and cached[0] == counter:
            return cached
        reg = self.registry_view()
        text = _render_brain_md(
            reg.get("entities") or {},
            self.brain_dir,
            ref_root_dir=self.ref_root_dir,
            require_md_ref=self.require_md_ref,
            is_sensitive=self.sensitivity.check,
        )
        self.brain_md_cache = (counter, text)
        return counter, text

    def flush_brain_md(self) -> str:
        with self.lock:
            counter, text = self.render_brain_md()
            _atomic_write_text(self.brain_dir / "BRAIN.md", text)
            self._clear_dirty("brain_md_dirty_since", counter)
            return text

    def flush_registry(self) -> str:
        with self.lock:
            reg = self.registry_view()
            counter = int(self.view_cache[0]) if self.view_cache else self.store.write_counter()
            out = {
                "$schema": _EMPTY_REGISTRY_SCHEMA,
                "$version": 2,
                "$updated": _utc_iso(),
                "entities": reg.get("entities") or {},
                "alias_index": _registry_alias_index(reg.get("entities") or {}),
            }
            text = _dump_yaml(out) + "\n"
            path = self.brain_dir / "registry.yaml"
            _atomic_write_text(path, text)
            sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
            try:
                st = path.stat()
                stat_sig = f"{int(st.st_mtime_ns)}:{int(st.st_size)}"
            except OSError:
                stat_sig = ""
            with self.store.write(count=False) as tx:
                self.store.set_meta(tx, "mirror_registry_sha256", sha)
                self.store.set_meta(tx, "mirror_registry_stat", stat_sig)
                self.store.set_meta(tx, "mirror_last_flush_at", repr(time.time()))
            self._clear_dirty("mirror_dirty_since", counter)
            return sha

    def flush(self, kind: str) -> None:
        """Maintenance-worker entry point (no-op when the brain dir is gone, e.g. a deleted profile)."""
        if not self.brain_dir.is_dir():
            return
        if kind == "brain_md":
            self.flush_brain_md()
        elif kind == "registry":
            self.flush_registry()


_STORE_MIRRORS_LOCK = threading.Lock()


def _mirrors_for(store: Any, brain_dir: Path, *, ref_root_dir: Path | None, require_md_ref: bool) -> _StoreMirrors:
    with _STORE_MIRRORS_LOCK:
        cur = getattr(store, "_satz_mirrors", None)
        if isinstance(cur, _StoreMirrors) and cur.store is store:
            return cur
        mirrors = _StoreMirrors(store, brain_dir, ref_root_dir=ref_root_dir, require_md_ref=require_md_ref)
        store._satz_mirrors = mirrors
        return mirrors


class SatzBrain:
    """Manages the local Satz Brain knowledge graph on disk."""

    def __init__(
        self,
        brain_dir: Path,
        sgs_root: Path | None = None,
        locked: bool = False,
        local_models: Any = None,
        *,
        ref_root_dir: Path | None = None,
        require_md_ref: bool = True,
        backend: str | None = None,
    ):
        self.brain_dir = Path(brain_dir)
        brain_dir = self.brain_dir
        self.sgs_root = sgs_root
        self.local_models = local_models
        self.locked = bool(locked)
        self._ref_root_dir = ref_root_dir
        self._require_md_ref = bool(require_md_ref)
        self.lock = threading.RLock()
        self.registry_path = self.brain_dir / "registry.yaml"
        self.brain_md_path = self.brain_dir / "BRAIN.md"
        self.proposals: dict[str, dict[str, Any]] = {}
        self._brain_md_cache: str = ""
        self._brain_md_mtime: float = -1.0
        self._summary_cache: dict[str, Any] | None = None
        self._summary_cache_mtime: float = -1.0
        self._summary_cache_brain_mtime: float = -1.0
        self._registry_cache: dict[str, Any] | None = None
        self._registry_cache_sig: tuple[int, int] | None = None
        self._pii_cache_sig: tuple[int, int] | None = None
        self._pii_person_res: list[re.Pattern[str]] = []
        self._pii_emails: tuple[str, ...] = ()
        self._encoder: Any = None
        self._entity_emb_cache: dict[str, tuple[str, Any]] = {}
        # v0.48 M0: per-entity sensitivity verdicts keyed by a hash of the checked text (codes only, no content).
        self._sensitive_cache: dict[str, tuple[int, bool]] = {}
        self.sensitive_withheld_count = 0
        # v0.48 M2: storage backend (plan v2 §2.1, D8). Legacy paths below stay unchanged.
        self.backend = resolve_brain_backend(backend, locked=self.locked)
        self.backend_fallback_code = ""
        self._last_error_code = ""
        self._store: Any = None
        self._mirrors: _StoreMirrors | None = None
        self._store_summary_counter = -1
        self._pii_counter = -1
        self._diag: dict[str, int] = {
            "note_slug_conflict": 0,
            "file_collision": 0,
            "foreign_file_skipped": 0,
            "relationship_rejects": 0,
            "md_write_errors": 0,
        }
        if self.backend == "store":
            try:
                from satz_brain_store import BrainStore

                self.brain_dir.mkdir(parents=True, exist_ok=True)
                self._store = BrainStore.for_dir(self.brain_dir)
                self._mirrors = _mirrors_for(
                    self._store, self.brain_dir, ref_root_dir=ref_root_dir, require_md_ref=self._require_md_ref
                )
            except Exception as exc:  # capability missing or schema newer: stay legacy (codes only)
                self.backend = "legacy"
                self.backend_fallback_code = type(exc).__name__
                self._store = None
                self._mirrors = None
        if not self.locked:
            self._ensure_layout()

    @property
    def is_store_backend(self) -> bool:
        """True when this instance reads and writes the SQLite graph store."""
        return self.backend == "store" and self._store is not None

    def entity_text_is_sensitive(self, slug: str, text: str) -> bool:
        """True when an entity's text matches ID, passport, card, IBAN, secret or password patterns (v0.48 M0).

        Fails closed: a detector error counts as sensitive.
        """
        sig = hash(text or "")
        hit = self._sensitive_cache.get(slug)
        if hit is not None and hit[0] == sig:
            return hit[1]
        try:
            from satz_brain_sensitivity import detect_sensitive

            verdict = bool(detect_sensitive(text or "").sensitive)
        except Exception:
            verdict = True
        if len(self._sensitive_cache) > 20000:
            self._sensitive_cache.clear()
        self._sensitive_cache[slug] = (sig, verdict)
        return verdict

    def prewarm_encoder(self) -> bool:
        """Warms the Brain semantic/lexical encoder in the background without blocking callers."""
        if self.locked:
            return False
        try:
            enc = self._get_encoder()
            return enc is not None
        except Exception:
            return False

    def invalidate_summary_cache(self) -> None:
        with self.lock:
            self._summary_cache = None
            self._summary_cache_mtime = -1.0
            self._summary_cache_brain_mtime = -1.0
            self._registry_cache = None
            self._registry_cache_sig = None
            self._pii_cache_sig = None
            self._store_summary_counter = -1
            self._pii_counter = -1

    def _resolve_planck13_paths(self) -> tuple[Path | None, Path | None, str]:
        if self.local_models is not None:
            try:
                ckpt, tok, src = self.local_models.resolve_planck13_encoder()
                if ckpt is not None and tok is not None:
                    return ckpt, tok, src
            except Exception:
                pass
        sgs_base = self.sgs_root
        if sgs_base is None:
            try:
                from satz_models import resolve_default_sgs_root

                sgs_base = resolve_default_sgs_root(Path(__file__).resolve().parent)
            except Exception:
                sgs_base = None
        if sgs_base is not None:
            sgs_ckpt = sgs_base / "checkpoints" / "planck13" / "best.pt"
            sgs_tok = sgs_base / "data" / "wikipedia" / "tokenizer.model"
            if sgs_ckpt.is_file() and sgs_tok.is_file():
                return sgs_ckpt, sgs_tok, "local_sgs"
        side_models = Path(__file__).resolve().parent / "models" / "planck"
        ship_ckpt = side_models / "planck13" / "manifest.json"
        ship_tok = side_models / "tokenizer.model"
        if ship_ckpt.is_file() and ship_tok.is_file():
            return ship_ckpt, ship_tok, "shipped"
        return None, None, "missing"

    def get_encoder_status(self) -> dict[str, Any]:
        ckpt, tok, src = self._resolve_planck13_paths()
        if ckpt is not None and tok is not None:
            return {
                "mode": "planck13",
                "state": "ready",
                "source": src,
                "label": "brain ranking: semantic (planck13)",
            }
        return {
            "mode": "lexical",
            "state": "missing",
            "source": "lexical",
            "label": "brain ranking: lexical (planck13 missing)",
        }

    def _get_encoder(self) -> Any:
        if self._encoder is not None:
            return self._encoder
        with _SHARED_ENCODER_LOCK:
            if self._encoder is not None:
                return self._encoder
            t0 = time.perf_counter()
            try:
                from src.planck3.encoders import make_encoder

                ckpt, tok, _src = self._resolve_planck13_paths()
                cache_key = f"{ckpt}::{tok}" if (ckpt is not None and tok is not None) else "hash"
                self._encoder_cache_key = cache_key
                if cache_key in _SHARED_ENCODERS:
                    self._encoder = _SHARED_ENCODERS[cache_key]
                    return self._encoder
                _guard_slow_work("encoder_load")
                _set_encoder_status("loading")
                if ckpt is not None and tok is not None:
                    self._encoder = make_encoder(
                        "planck",
                        checkpoint=str(ckpt),
                        tokenizer=str(tok),
                        device="cpu",
                    )
                    _set_encoder_status("ready", kind="planck", load_ms=(time.perf_counter() - t0) * 1000.0)
                else:
                    self._encoder = make_encoder("hash")
                    _set_encoder_status("hash_fallback", kind="hash", load_ms=(time.perf_counter() - t0) * 1000.0)
                _SHARED_ENCODERS[cache_key] = self._encoder
            except Exception as enc_exc:
                if type(enc_exc).__name__ == "SlowWorkUnderLockError":
                    raise
                try:
                    from src.planck3.encoders import make_encoder

                    self._encoder = make_encoder("hash")
                    _set_encoder_status("hash_fallback", kind="hash", load_ms=(time.perf_counter() - t0) * 1000.0)
                except Exception:
                    self._encoder = None
                    _set_encoder_status("failed")
            return self._encoder

    def encoder_if_ready(self) -> Any:
        """v0.48 M0: returns the encoder only if it is already loaded; never loads it on the caller's thread.

        When it is not loaded yet, a single background warm-up starts and the caller gets `None` (callers fall back
        to lexical ranking, as they do on encoder failure).
        """
        if self._encoder is not None:
            return self._encoder
        if self.locked:
            return None
        # Never resolve checkpoint paths here: resolution verifies the shipped model (about 140 ms).
        key = getattr(self, "_encoder_cache_key", None)
        if key is not None:
            enc = _SHARED_ENCODERS.get(key)
        else:
            enc = get_encoder_nonblocking()
            if enc is not None:
                self._encoder_cache_key = next((k for k, v in list(_SHARED_ENCODERS.items()) if v is enc), None)
        if enc is not None:
            self._encoder = enc
            return enc
        self.start_encoder_warmup()
        return None

    def start_encoder_warmup(self) -> bool:
        """Starts one background encoder load per process (no-op when loaded, loading or locked)."""
        if self.locked or self._encoder is not None:
            return False
        if _ENCODER_WARMUP_STARTED.is_set() and _ENCODER_STATUS.get("state") in ("loading", "ready", "hash_fallback"):
            return False
        _ENCODER_WARMUP_STARTED.set()

        def _run() -> None:
            try:
                if _ENCODER_STATUS.get("state") == "cold":
                    _set_encoder_status("loading")
                self._get_encoder()
            except Exception:
                _set_encoder_status("failed")

        threading.Thread(target=_run, daemon=True, name="satz-encoder-warmup").start()
        return True

    def get_encoder_nonblocking(self) -> Any:
        """Returns the encoder only when it is already loaded (v0.48 M0: never loads on the caller's thread).

        Before 0.7.13 this loaded the model synchronously whenever no other thread held the encoder lock, which put
        a cold load (about 2 s) on request paths, sometimes while `store_lock` was held.
        """
        return self.encoder_if_ready()

    def get_cached_brain_md(self) -> str:
        if self.locked:
            return ""
        if self.is_store_backend:
            # Current for the store's write_counter; the file itself is written by the maintenance worker.
            return self._mirrors.render_brain_md()[1]
        with self.lock:
            if not self.brain_md_path.exists():
                return self.regenerate_brain_md()
            try:
                mtime = self.brain_md_path.stat().st_mtime
                if self._brain_md_cache and mtime == self._brain_md_mtime:
                    return self._brain_md_cache
                text = self.brain_md_path.read_text(encoding="utf-8")
                self._brain_md_cache = text
                self._brain_md_mtime = mtime
                return text
            except OSError:
                return self.regenerate_brain_md()

    def _ensure_layout(self) -> None:
        if self.locked:
            return
        with self.lock:
            self.brain_dir.mkdir(parents=True, exist_ok=True)
            for rel_dir in set(ENTITY_TYPE_DIRS.values()):
                (self.brain_dir / rel_dir).mkdir(parents=True, exist_ok=True)
            if self.is_store_backend:
                self._store_ensure_layout()
                return
            if not self.registry_path.exists():
                self._save_registry(
                    {
                        "$schema": "brain://registry/v2",
                        "$version": 2,
                        "$updated": _utc_iso(),
                        "entities": {},
                        "alias_index": {},
                    }
                )
            if not self.brain_md_path.exists():
                self.regenerate_brain_md()

    def _load_registry(self, copy_for_write: bool = False) -> dict[str, Any]:
        if self.is_store_backend:
            # Read-only registry-shaped view of the store, cached per write_counter (shared by instances).
            view = self._mirrors.registry_view()
            if copy_for_write:
                return {**view, "entities": dict(view.get("entities") or {}), "alias_index": dict(view.get("alias_index") or {})}
            return view
        with self.lock:
            if not self.registry_path.exists():
                return {
                    "$schema": "brain://registry/v2",
                    "$version": 2,
                    "$updated": _utc_iso(),
                    "entities": {},
                    "alias_index": {},
                }
            try:
                st = self.registry_path.stat()
                sig = (int(st.st_mtime_ns), int(st.st_size))
                if self._registry_cache is not None and sig == self._registry_cache_sig:
                    data = self._registry_cache
                else:
                    _guard_slow_work("registry_parse")
                    raw = self.registry_path.read_text(encoding="utf-8")
                    data = _load_yaml(raw)
                    if "entities" not in data or not isinstance(data["entities"], dict):
                        data["entities"] = {}
                    if "alias_index" not in data or not isinstance(data["alias_index"], dict):
                        data["alias_index"] = {}
                    sanitized_refs = 0
                    for slug_k, ent_meta in data["entities"].items():
                        if not isinstance(ent_meta, dict):
                            continue
                        raw_ref = ent_meta.get("$ref")
                        if raw_ref and safe_brain_ref_path(
                            self.brain_dir,
                            raw_ref,
                            allowed_root=self._ref_root_dir,
                            require_md=self._require_md_ref,
                        ) is None:
                            etype_l = str(ent_meta.get("$type") or "note").lower()
                            subdir = ENTITY_TYPE_DIRS.get(etype_l, "Notes")
                            cname = str(ent_meta.get("name") or slug_k or "").strip()
                            safe_fn = re.sub(r"[^A-Za-z0-9_\-]+", "_", cname).strip("_")[:60] or str(slug_k)
                            derived_rel = f"{subdir}/{safe_fn}.md"
                            derived_p = safe_brain_ref_path(self.brain_dir, derived_rel)
                            if derived_p is not None and derived_p.exists():
                                ent_meta["$ref"] = derived_rel
                                ent_meta.pop("$invalid_ref", None)
                            else:
                                ent_meta["$ref"] = ""
                                ent_meta["$invalid_ref"] = True
                            sanitized_refs += 1
                    if sanitized_refs > 0:
                        print(f"[satz-brain] sanitized {sanitized_refs} invalid registry path reference(s)", flush=True)
                        if not self.locked:
                            try:
                                self._save_registry(data)
                                st = self.registry_path.stat()
                                sig = (int(st.st_mtime_ns), int(st.st_size))
                            except Exception:
                                pass
                    self._registry_cache = data
                    self._registry_cache_sig = sig
                    self._pii_cache_sig = None
                if copy_for_write:
                    return {
                        **data,
                        "entities": dict(data.get("entities") or {}),
                        "alias_index": dict(data.get("alias_index") or {}),
                    }
                return data
            except Exception:
                return {
                    "$schema": "brain://registry/v2",
                    "$version": 2,
                    "$updated": _utc_iso(),
                    "entities": {},
                    "alias_index": {},
                }

    def _save_registry(self, reg: dict[str, Any]) -> None:
        if self.is_store_backend:
            raise RuntimeError("legacy_only")
        _guard_slow_work("registry_save")
        reg["$updated"] = _utc_iso()
        alias_idx: dict[str, str] = {}
        for slug, entry in reg.get("entities", {}).items():
            name = str(entry.get("name") or "").strip().lower()
            if name:
                alias_idx[name] = slug
            for al in entry.get("aliases") or []:
                al_norm = str(al).strip().lower()
                if al_norm:
                    alias_idx[al_norm] = slug
        reg["alias_index"] = alias_idx
        self.registry_path.write_text(_dump_yaml(reg) + "\n", encoding="utf-8")
        try:
            st = self.registry_path.stat()
            self._registry_cache = reg
            self._registry_cache_sig = (int(st.st_mtime_ns), int(st.st_size))
        except OSError:
            self._registry_cache = None
            self._registry_cache_sig = None
        self._pii_cache_sig = None

    def read_entity_file(self, path: Path | str) -> tuple[dict[str, Any], str]:
        """Public: parses one entity Markdown file into (frontmatter, body); ({}, "") when missing or unreadable.

        Relative paths resolve against the brain dir with the usual containment rules.
        """
        p = Path(path)
        if not p.is_absolute():
            safe_p = safe_brain_ref_path(
                self.brain_dir, str(path), allowed_root=self._ref_root_dir, require_md=self._require_md_ref
            )
            if safe_p is None:
                return {}, ""
            p = safe_p
        return self._parse_entity_file(p)

    def _parse_entity_file(self, path: Path) -> tuple[dict[str, Any], str]:
        if not path.exists():
            return {}, ""
        try:
            raw = path.read_text(encoding="utf-8")
            if raw.startswith("---"):
                parts = raw.split("---", 2)
                if len(parts) >= 3:
                    fm = _load_yaml(parts[1])
                    body = parts[2].strip()
                    return fm, body
            return {}, raw.strip()
        except Exception:
            return {}, ""

    def _write_entity_file(self, path: Path, frontmatter: dict[str, Any], body: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fm_str = _dump_yaml(frontmatter)
        full = f"---\n{fm_str}\n---\n\n{body.strip()}\n"
        path.write_text(full, encoding="utf-8")

    def upsert_entity(
        self,
        entity_type: str,
        name: str,
        summary: str = "",
        attributes: dict[str, Any] | None = None,
        content: str = "",
        relationships: list[str] | dict[str, list[str]] | None = None,
        aliases: list[str] | None = None,
        source_url: str = "",
        tier: int | None = None,
        actor: str = "agent/harness",
    ) -> dict[str, Any]:
        if self.locked:
            raise PermissionError("unlock a profile to save to your Brain")
        attributes = _guard_privacy_attributes(attributes, actor)
        if self.is_store_backend:
            return self._store_upsert_entity(
                entity_type=entity_type,
                name=name,
                summary=summary,
                attributes=attributes,
                content=content,
                relationships=relationships,
                aliases=aliases,
                source_url=source_url,
                tier=tier,
                actor=actor,
            )
        norm_type = (entity_type or "note").strip().lower()
        if norm_type not in ENTITY_TYPE_DIRS:
            norm_type = "note"
        clean_name = (name or "").strip() or "Untitled Entity"
        slug = slugify(clean_name)

        with self.lock:
            reg = self._load_registry(copy_for_write=True)
            # Resolve via alias_index if already registered under an alias
            alias_idx = reg.get("alias_index") or {}
            if clean_name.lower() in alias_idx:
                slug = alias_idx[clean_name.lower()]

            # Section 4 (M18): For webmail accounts, upsert by (provider, email) so a second account
            # updates or keys cleanly while keeping the entity name as the provider.
            if norm_type == "account":
                in_attrs = attributes or {}
                provider_val = str(in_attrs.get("provider") or in_attrs.get("service") or clean_name).strip()
                email_val = str(in_attrs.get("email") or "").strip().lower()
                matched_slug: str | None = None
                for cand_slug, cand_meta in (reg.get("entities") or {}).items():
                    if str(cand_meta.get("$type") or "") != "account":
                        continue
                    cand_attrs = cand_meta.get("attributes") or {}
                    cand_prov = str(cand_attrs.get("provider") or cand_attrs.get("service") or cand_meta.get("name") or "").strip()
                    cand_email = str(cand_attrs.get("email") or "").strip().lower()
                    if cand_prov.lower() != provider_val.lower():
                        continue
                    if email_val and cand_email == email_val:
                        matched_slug = cand_slug
                        break
                    if email_val and not cand_email:
                        matched_slug = cand_slug
                        break
                    if not email_val:
                        matched_slug = cand_slug
                        break
                if matched_slug:
                    slug = matched_slug
                elif email_val:
                    # Check if another account on the same provider already exists with a different email
                    other_prov = any(
                        str(m.get("$type") or "") == "account"
                        and str((m.get("attributes") or {}).get("provider") or m.get("name") or "").strip().lower() == provider_val.lower()
                        for m in (reg.get("entities") or {}).values()
                    )
                    if other_prov:
                        slug = slugify(f"{provider_val}-{email_val}")

            if norm_type == "story":
                in_attrs = attributes or {}
                src_key = str(in_attrs.get("$source") or "").strip()
                cid_key = str(in_attrs.get("$cluster_id") or "").strip()
                if src_key or cid_key:
                    for cand_slug, cand_meta in (reg.get("entities") or {}).items():
                        if str(cand_meta.get("$type") or "") != "story":
                            continue
                        cand_attrs = cand_meta.get("attributes") or {}
                        if (src_key and str(cand_attrs.get("$source") or "").strip() == src_key) or (
                            cid_key and str(cand_attrs.get("$cluster_id") or "").strip() == cid_key
                        ):
                            slug = cand_slug
                            break

            if norm_type == "document":
                in_attrs = attributes or {}
                item_key = str(in_attrs.get("$item_key") or "").strip()
                if item_key:
                    matched_doc_slug: str | None = None
                    for cand_slug, cand_meta in (reg.get("entities") or {}).items():
                        if str(cand_meta.get("$type") or "") != "document":
                            continue
                        cand_attrs = cand_meta.get("attributes") or {}
                        if str(cand_attrs.get("$item_key") or "").strip() == item_key:
                            matched_doc_slug = cand_slug
                            break
                    if matched_doc_slug:
                        slug = matched_doc_slug
                    elif slug in (reg.get("entities") or {}):
                        existing_meta = reg["entities"][slug]
                        existing_ikey = str((existing_meta.get("attributes") or {}).get("$item_key") or "").strip()
                        if existing_ikey and existing_ikey != item_key:
                            short_suffix = hashlib.sha1(item_key.encode("utf-8")).hexdigest()[:6]
                            slug = f"{slug[:56]}-{short_suffix}"

            existing_entry = reg["entities"].get(slug)
            existing_safe = (
                safe_brain_ref_path(
                    self.brain_dir,
                    existing_entry.get("$ref"),
                    allowed_root=self._ref_root_dir,
                    require_md=self._require_md_ref,
                )
                if existing_entry and existing_entry.get("$ref")
                else None
            )
            if existing_safe is not None:
                rel_path = _safe_brain_rel_str(
                    self.brain_dir,
                    existing_entry.get("$ref"),
                    allowed_root=self._ref_root_dir,
                    require_md=self._require_md_ref,
                )
                abs_path = existing_safe
            else:
                subdir = ENTITY_TYPE_DIRS.get(norm_type, "Notes")
                safe_filename = re.sub(r"[^A-Za-z0-9_\-]+", "_", clean_name).strip("_")[:60] or slug
                rel_path = f"{subdir}/{safe_filename}.md"
                abs_path = safe_brain_ref_path(self.brain_dir, rel_path)
                if abs_path is None:
                    rel_path = f"Notes/{hashlib.sha1(slug.encode('utf-8')).hexdigest()[:12]}.md"
                    abs_path = self.brain_dir / rel_path
            fm, existing_body = self._parse_entity_file(abs_path)

            is_create = not bool(fm)
            now_iso = _utc_iso()
            today = _utc_date()

            merged_aliases: list[str] = list(fm.get("aliases") or [])
            for a in aliases or []:
                a_str = str(a).strip()
                if a_str and a_str.lower() != clean_name.lower() and a_str not in merged_aliases:
                    merged_aliases.append(a_str)

            merged_attrs: dict[str, Any] = dict(fm.get("attributes") or {})
            for k, v in (attributes or {}).items():
                if v is not None and str(v).strip() != "":
                    merged_attrs[str(k).strip()] = v
            if source_url and "source_url" not in merged_attrs:
                merged_attrs["source_url"] = source_url

            # Merge relationships
            merged_rels: dict[str, list[str]] = {}
            old_rels = fm.get("relationships")
            if isinstance(old_rels, dict):
                for rk, rv in old_rels.items():
                    if isinstance(rv, list):
                        merged_rels[rk] = list(rv)
            if isinstance(relationships, dict):
                for rk, rv in relationships.items():
                    bucket = merged_rels.setdefault(rk, [])
                    for item in rv if isinstance(rv, list) else [rv]:
                        item_s = str(item).strip()
                        if item_s and item_s not in bucket:
                            bucket.append(item_s)
            elif isinstance(relationships, list):
                bucket = merged_rels.setdefault("relates_to", [])
                for item in relationships:
                    item_s = str(item).strip()
                    if item_s and item_s not in bucket:
                        bucket.append(item_s)

            effective_summary = (summary or fm.get("summary") or content[:160] or clean_name).strip()
            effective_summary = re.sub(r"\s+", " ", effective_summary)[:220]

            effective_tier = tier if tier in (1, 2) else _effective_entity_tier(
                {"$type": norm_type, "tier": fm.get("tier") or (1 if norm_type in TIER1_TYPES else 2), "attributes": merged_attrs, "updated": now_iso}
            )

            events: list[dict[str, Any]] = list(fm.get("$events") or [])
            events.append(
                {
                    "timestamp": now_iso,
                    "type": "entity_create" if is_create else "entity_update",
                    "actor": actor,
                    "summary": effective_summary[:120],
                }
            )
            events = events[-12:]

            new_fm: dict[str, Any] = {
                "type": norm_type,
                "name": clean_name,
                "slug": slug,
                "tier": effective_tier,
                "status": "active",
                "summary": effective_summary,
                "aliases": merged_aliases,
                "attributes": merged_attrs,
                "relationships": merged_rels,
                "$updated": now_iso,
                "created": fm.get("created") or today,
                "updated": today,
                "$events": events,
            }
            if norm_type == "skill":
                for sk_key in (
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
                ):
                    if sk_key in merged_attrs:
                        new_fm[sk_key] = merged_attrs[sk_key]

            # Assemble Markdown body
            body_lines: list[str] = []
            refresh_story_body = bool(
                (
                    norm_type == "story"
                    and actor in ("news/hourly_sync", "user/news_save")
                    and (content or "").strip()
                )
                or (
                    norm_type == "document"
                    and actor in ("drives/background_sync", "drives/manual_sync")
                    and (content or "").strip()
                )
            )
            if not existing_body or refresh_story_body:
                body_lines.append(f"# {clean_name}")
                body_lines.append("")
                if effective_summary:
                    body_lines.append(effective_summary)
                    body_lines.append("")
            else:
                body_lines.append(existing_body)
                body_lines.append("")

            visible_attrs = {k: v for k, v in merged_attrs.items() if not str(k).startswith("$") and k != "source_url"}
            if visible_attrs:
                attr_block = "\n".join(f"- **{k}**: {v}" for k, v in visible_attrs.items())
                if refresh_story_body or "## Attributes" not in existing_body:
                    body_lines.append("## Attributes")
                    body_lines.append(attr_block)
                    body_lines.append("")
                else:
                    # Replace existing Attributes section or append new keys
                    for k, v in visible_attrs.items():
                        line_check = f"**{k}**:"
                        if line_check not in existing_body:
                            body_lines.append(f"- **{k}**: {v}")

            clean_content = (content or "").strip()
            if clean_content and (refresh_story_body or clean_content not in existing_body):
                body_lines.append(f"## Captured Context ({today})")
                if source_url:
                    body_lines.append(f"Source: `{source_url}`")
                body_lines.append(clean_content)
                body_lines.append("")

            final_body = "\n".join(body_lines).strip()
            self._write_entity_file(abs_path, new_fm, final_body)

            pub_at_str = str(merged_attrs.get("published_at") or "").strip()
            sync_at_str = str(merged_attrs.get("synced_at") or "").strip()
            pub_ts_num = _parse_ts(merged_attrs.get("$published_ts")) or _parse_ts(pub_at_str)
            reg_rec: dict[str, Any] = {
                "$type": norm_type,
                "$status": "active",
                "$ref": rel_path,
                "name": clean_name,
                "tier": effective_tier,
                "summary": effective_summary,
                "aliases": merged_aliases,
                "attributes": merged_attrs,
                "updated": now_iso,
            }
            if pub_at_str:
                reg_rec["published_at"] = pub_at_str
            if sync_at_str:
                reg_rec["synced_at"] = sync_at_str
            if pub_ts_num is not None:
                reg_rec["$published_ts"] = float(pub_ts_num)
            reg["entities"][slug] = reg_rec
            self._save_registry(reg)
            self.regenerate_brain_md()
            self.invalidate_summary_cache()

            return {
                "slug": slug,
                "type": norm_type,
                "name": clean_name,
                "path": rel_path,
                "tier": effective_tier,
                "summary": effective_summary,
                "attributes": merged_attrs,
                "published_at": pub_at_str or now_iso,
                "synced_at": sync_at_str,
                "updated": now_iso,
            }

    def delete_entity(self, slug: str) -> bool:
        if self.is_store_backend:
            return self._store_delete_slugs([slug], delete_files=True) > 0
        with self.lock:
            self._entity_emb_cache.pop(slug, None)
            reg = self._load_registry()
            entry = reg.get("entities", {}).pop(slug, None)
            if not entry:
                return False
            ref = entry.get("$ref")
            if ref:
                p = safe_brain_ref_path(
                    self.brain_dir,
                    ref,
                    allowed_root=self._ref_root_dir,
                    require_md=self._require_md_ref,
                )
                if p is not None and p.exists():
                    try:
                        p.unlink()
                    except OSError:
                        pass
            self._save_registry(reg)
            self.regenerate_brain_md()
            self.invalidate_summary_cache()
            return True

    def delete_entities_by_source(self, sources: set[str], entity_type: str | None = None) -> int:
        """Removes entities matching any `$source` / `source_url` using registry metadata without rebuilding summaries per entity."""
        if not sources:
            return 0
        if self.is_store_backend:
            return self._store_delete_by_source(sources, entity_type)
        removed = 0
        with self.lock:
            reg = self._load_registry(copy_for_write=True)
            entities = reg.get("entities") or {}
            to_delete: list[str] = []
            for slug, meta in entities.items():
                if entity_type and str(meta.get("$type") or "") != entity_type:
                    continue
                attrs = meta.get("attributes") or {}
                src = str(attrs.get("source_url") or attrs.get("$source") or "")
                if src in sources:
                    to_delete.append(slug)
            if not to_delete:
                return 0
            for slug in to_delete:
                self._entity_emb_cache.pop(slug, None)
                entry = entities.pop(slug, None)
                ref = entry.get("$ref") if isinstance(entry, dict) else None
                if ref:
                    p = safe_brain_ref_path(
                        self.brain_dir,
                        ref,
                        allowed_root=self._ref_root_dir,
                        require_md=self._require_md_ref,
                    )
                    if p is not None and p.exists():
                        try:
                            p.unlink()
                        except OSError:
                            pass
                removed += 1
            self._save_registry(reg)
            self.regenerate_brain_md()
            self.invalidate_summary_cache()
        return removed

    def regenerate_brain_md(self) -> str:
        """
        Generates the compressed pipe-delimited BRAIN.md index following the
        PM-OS Brain / SGS-Brain two-tier format.
        """
        _guard_slow_work("brain_md_rebuild")
        if self.locked:
            return ""
        if self.is_store_backend:
            return self._mirrors.flush_brain_md()
        with self.lock:
            reg = self._load_registry(copy_for_write=True)
            entities: dict[str, dict[str, Any]] = reg.get("entities") or {}

            tier1_rows: list[str] = []
            tier2_rows: list[str] = []

            cur_now = time.time()
            sorted_items = sorted(
                entities.items(),
                key=lambda kv: (_effective_entity_tier(kv[1], cur_now), str(kv[1].get("updated") or ""), kv[0]),
                reverse=False,
            )

            for slug, meta in sorted_items:
                etype = str(meta.get("$type") or "note")
                name = str(meta.get("name") or slug).replace("|", "/")
                status = str(meta.get("$status") or "active")
                summary = str(meta.get("summary") or "").replace("|", "/").replace("\n", " ")[:140]
                ref = _safe_brain_rel_str(
                    self.brain_dir,
                    meta.get("$ref"),
                    allowed_root=self._ref_root_dir,
                    require_md=self._require_md_ref,
                )
                attrs = meta.get("attributes") or {}
                attr_pairs = []
                for k, v in attrs.items():
                    if k == "source_url" or str(k).startswith("$"):
                        continue
                    attr_pairs.append(f"{k}:{str(v).replace('|', '/')[:60]}")
                    if len(attr_pairs) >= 6:
                        break
                attr_str = ",".join(attr_pairs) if attr_pairs else ref
                # v0.48 M0 (plan v2 §2.6): sensitive entities never appear in BRAIN.md.
                sens_text = f"{name} {meta.get('summary') or ''} " + " ".join(str(v) for v in attrs.values())
                if entity_withheld(attrs, sens_text, str(slug), self.entity_text_is_sensitive):
                    continue

                if _effective_entity_tier(meta, cur_now) == 1:
                    tier1_rows.append(f"{slug}|{etype}|{name}|{status}|{summary}|{attr_str}")
                else:
                    tier2_rows.append(f"{slug}|{etype}|{name}|{status}|{ref}|{summary[:90]}")

            lines = [
                "# BRAIN.md - Satz Personal Knowledge Graph Index",
                f"<!-- Generated: {_utc_iso()} | Architecture: PM-OS / SGS-Brain v2 -->",
                "",
                "## Core User Entities, Accounts, People & Places (Tier 1)",
                "id|type|name|status|summary|attributes",
            ]
            if tier1_rows:
                lines.extend(tier1_rows[:60])
            else:
                lines.append("(none recorded yet)")

            lines.extend(
                [
                    "",
                    "## Knowledge Graph Entities & Notes (Tier 2)",
                    "id|type|name|status|path|summary",
                ]
            )
            if tier2_rows:
                lines.extend(tier2_rows[:80])
            else:
                lines.append("(none recorded yet)")

            content = "\n".join(lines) + "\n"
            self.brain_md_path.write_text(content, encoding="utf-8")
            try:
                self._brain_md_mtime = self.brain_md_path.stat().st_mtime
            except OSError:
                self._brain_md_mtime = time.time()
            self._brain_md_cache = content
            return content

    def list_entities(self, limit: int = LIST_ENTITIES_LIMIT) -> list[dict[str, Any]]:
        """Most recent entities (default 120, as before). Use `iter_entities` to walk everything."""
        lim = max(0, int(limit))
        if lim <= LIST_ENTITIES_LIMIT:
            return list(self.get_brain_summary().get("entities") or [])[:lim]
        if self.locked:
            return []
        reg = self._load_registry()
        now_snap = time.time()
        upd = self._mirrors.updated_at if self.is_store_backend else (lambda _s: 0.0)
        items = sorted(
            (reg.get("entities") or {}).items(),
            key=lambda kv: (_entity_event_ts(kv[1]), str(kv[1].get("updated") or ""), upd(kv[0])),
            reverse=True,
        )
        return [self._build_entity_record(slug, meta, now_snap=now_snap, body_limit=600) for slug, meta in items[:lim]]

    def get_entity_by_slug(self, slug: str, body_limit: int | None = 4000) -> dict[str, Any] | None:
        """Returns a full entity record (including clean attributes and body) by slug or alias."""
        if self.locked:
            return None
        if self.is_store_backend:
            return self._store_get_entity(slug, body_limit=body_limit, slugify_first=True)
        key = slugify(slug) if slug else ""
        if not key:
            return None
        with self.lock:
            reg = self._load_registry(copy_for_write=True)
            entities = reg.get("entities") or {}
            meta = entities.get(key)
            if meta is None:
                alias_idx = reg.get("alias_index") or {}
                mapped = alias_idx.get((slug or "").strip().lower())
                if mapped and mapped in entities:
                    key = mapped
                    meta = entities[mapped]
            if meta is None:
                return None
            return self._build_entity_record(key, meta, body_limit=body_limit)

    def _build_entity_record(
        self,
        slug: str,
        meta: dict[str, Any],
        *,
        now_snap: float | None = None,
        body_limit: int | None = 600,
    ) -> dict[str, Any]:
        raw_attrs = meta.get("attributes") or {}
        clean_attrs = {
            k: v
            for k, v in raw_attrs.items()
            if not str(k).startswith("$")
        }
        raw_ref = str(meta.get("$ref") or "")
        safe_p = (
            safe_brain_ref_path(
                self.brain_dir,
                raw_ref,
                allowed_root=self._ref_root_dir,
                require_md=self._require_md_ref,
            )
            if raw_ref
            else None
        )
        ref = (
            _safe_brain_rel_str(
                self.brain_dir,
                raw_ref,
                allowed_root=self._ref_root_dir,
                require_md=self._require_md_ref,
            )
            if safe_p is not None
            else ""
        )
        fm: dict[str, Any] = {}
        body_text = ""
        if safe_p is not None:
            try:
                fm, body_text = self._parse_entity_file(safe_p)
            except Exception:
                fm, body_text = {}, ""
        source_url = str(raw_attrs.get("source_url") or raw_attrs.get("$source") or "")
        ev_ts = _entity_event_ts(meta)
        cur_now = float(now_snap if now_snap is not None else time.time())
        body_out = body_text[:body_limit] if (body_limit is not None and body_limit > 0) else body_text
        record: dict[str, Any] = {
            "slug": slug,
            "type": str(meta.get("$type") or "note"),
            "name": str(meta.get("name") or slug),
            "tier": _effective_entity_tier(meta, cur_now),
            "summary": str(meta.get("summary") or ""),
            "path": ref,
            "source_url": source_url,
            "body": body_out,
            "attributes": clean_attrs,
            "published_at": str(raw_attrs.get("published_at") or meta.get("published_at") or meta.get("updated") or ""),
            "synced_at": str(raw_attrs.get("synced_at") or meta.get("synced_at") or ""),
            "timestamp_ts": round(ev_ts, 3) if ev_ts > 0 else 0.0,
            "age_label": _format_time_tag(ev_ts, cur_now),
            "updated": str(meta.get("updated") or ""),
        }
        if body_limit is None:
            record["aliases"] = list(meta.get("aliases") or fm.get("aliases") or [])
            record["relationships"] = list(fm.get("relationships") or meta.get("relationships") or [])
        return record

    def get_entity(self, slug: str) -> dict[str, Any] | None:
        """Reads the complete entity record (frontmatter + full Markdown body) by slug or alias."""
        if self.locked:
            return None
        key = (slug or "").strip()
        if key.startswith("brain:"):
            key = key[6:].strip()
        if not key:
            return None
        if self.is_store_backend:
            return self._store_get_entity(key, body_limit=None, slugify_first=False)
        with self.lock:
            reg = self._load_registry(copy_for_write=True)
            entities = reg.get("entities") or {}
            resolved_slug = key if key in entities else (reg.get("alias_index") or {}).get(key.lower(), "")
            if not resolved_slug:
                cand = slugify(key)
                if cand in entities:
                    resolved_slug = cand
            if not resolved_slug or resolved_slug not in entities:
                return None
            return self._build_entity_record(
                resolved_slug,
                entities[resolved_slug],
                body_limit=None,
            )

    def get_brain_summary(self) -> dict[str, Any]:
        enc_status = self.get_encoder_status()
        if self.locked:
            return {
                "brain_dir": "",
                "brain_md": "",
                "entity_count": 0,
                "entities": [],
                "locked": True,
                "message": "unlock a profile to save to your Brain",
                "encoder": enc_status,
                "brain_ranking": enc_status["label"],
            }
        if self.is_store_backend:
            return self._store_brain_summary(enc_status)
        with self.lock:
            try:
                reg_mtime = self.registry_path.stat().st_mtime if self.registry_path.exists() else -2.0
            except OSError:
                reg_mtime = -2.0
            try:
                bmd_mtime = self.brain_md_path.stat().st_mtime if self.brain_md_path.exists() else -2.0
            except OSError:
                bmd_mtime = -2.0
            if (
                self._summary_cache is not None
                and reg_mtime == self._summary_cache_mtime
                and bmd_mtime == self._summary_cache_brain_mtime
            ):
                now_snap = time.time()
                cached = self._summary_cache
                refreshed_entities: list[dict[str, Any]] = []
                for ent in cached.get("entities") or []:
                    ev_ts = float(ent.get("timestamp_ts") or 0.0)
                    ent_copy = dict(ent)
                    ent_copy["age_label"] = _format_time_tag(ev_ts, now_snap)
                    refreshed_entities.append(ent_copy)
                return {
                    "brain_dir": cached["brain_dir"],
                    "brain_md": cached["brain_md"],
                    "entity_count": cached["entity_count"],
                    "entities": refreshed_entities,
                    "locked": False,
                    "encoder": enc_status,
                    "brain_ranking": enc_status["label"],
                }

            reg = self._load_registry()
            brain_md = self.get_cached_brain_md()
            entities_items = list((reg.get("entities") or {}).items())
            now_snap = time.time()
            sorted_items = sorted(
                entities_items,
                key=lambda kv: (_entity_event_ts(kv[1]), str(kv[1].get("updated") or "")),
                reverse=True,
            )
            entities_out = [
                self._build_entity_record(slug, meta, now_snap=now_snap, body_limit=600)
                for slug, meta in sorted_items[:120]
            ]
            summary_payload = {
                "brain_dir": str(self.brain_dir),
                "brain_md": brain_md,
                "entity_count": len(entities_items),
                "entities": entities_out,
                "locked": False,
                "encoder": enc_status,
                "brain_ranking": enc_status["label"],
            }
            self._summary_cache = summary_payload
            try:
                self._summary_cache_mtime = self.registry_path.stat().st_mtime if self.registry_path.exists() else -2.0
                self._summary_cache_brain_mtime = self.brain_md_path.stat().st_mtime if self.brain_md_path.exists() else -2.0
            except OSError:
                self._summary_cache_mtime = reg_mtime
                self._summary_cache_brain_mtime = bmd_mtime
            return summary_payload

    def search_by_time(
        self,
        hours: float = 24.0,
        entity_types: list[str] | None = None,
        query: str = "",
        limit: int = 20,
        now_ts: float | None = None,
    ) -> list[dict[str, Any]]:
        if self.locked:
            return []
        cur = float(now_ts if now_ts is not None else time.time())
        cutoff = cur - max(0.1, float(hours)) * 3600.0
        type_filter = {t.strip().lower() for t in (entity_types or []) if t.strip()}
        q_low = (query or "").strip().lower()
        q_toks = re.findall(r"[a-z0-9äöüß]{3,}", q_low) if q_low else []
        matched: list[dict[str, Any]] = []
        candidates = (
            self._store_time_candidates(cutoff, type_filter, cur)
            if self.is_store_backend
            else (self.get_brain_summary().get("entities") or [])
        )
        for ent in candidates:
            if type_filter and str(ent.get("type") or "").lower() not in type_filter:
                continue
            ev_ts = float(ent.get("timestamp_ts") or 0.0)
            if ev_ts < cutoff:
                continue
            if q_toks:
                hay = f"{ent['slug']} {ent['name']} {ent['summary']} {ent.get('body') or ''}".lower()
                if q_low not in hay and not any(tok in hay for tok in q_toks):
                    continue
            matched.append(ent)
        matched.sort(key=lambda e: (-float(e.get("timestamp_ts") or 0.0), float((e.get("attributes") or {}).get("confidence10") or 0.0)))
        return matched[:limit]

    def search_entities(
        self,
        query: str,
        limit: int = 20,
        hours: float | None = None,
        entity_type: str | None = None,
        now_ts: float | None = None,
    ) -> list[dict[str, Any]]:
        if self.locked:
            return []
        q_str = (query or "").strip()
        cur = float(now_ts if now_ts is not None else time.time())
        cutoff = (cur - float(hours) * 3600.0) if (hours is not None and hours > 0) else None
        etype_f = entity_type.strip().lower() if entity_type else None

        if not q_str:
            ents = list(self.get_brain_summary().get("entities") or [])
            if etype_f:
                ents = [e for e in ents if str(e.get("type") or "").lower() == etype_f]
            if cutoff is not None:
                ents = [e for e in ents if float(e.get("timestamp_ts") or 0.0) >= cutoff]
            return ents[:limit]

        hot = self.load_hot_entities(q_str, open_sources=None, limit=limit * 2, now_ts=cur)
        seen_slugs = {h["slug"] for h in hot}
        q_low = q_str.lower()
        for ent in self.get_brain_summary().get("entities") or []:
            if ent["slug"] in seen_slugs:
                continue
            hay = f"{ent['slug']} {ent['name']} {ent['type']} {ent['summary']} {json.dumps(ent['attributes'], ensure_ascii=False)} {ent.get('body') or ''}".lower()
            if q_low in hay or any(tok in hay for tok in re.findall(r"[a-z0-9äöüß]{3,}", q_low)):
                hot.append(ent)
                seen_slugs.add(ent["slug"])
        if self.is_store_backend and len(hot) < limit * 2:
            # Indexed name/alias/summary search covers entities beyond the 120 most recent (Unicode-aware).
            for ent in self._store_search_records(q_str, limit * 2, etype_f, seen_slugs, cur):
                hot.append(ent)
                seen_slugs.add(ent["slug"])
        if etype_f:
            hot = [e for e in hot if str(e.get("type") or "").lower() == etype_f]
        if cutoff is not None:
            hot = [e for e in hot if float(e.get("timestamp_ts") or 0.0) >= cutoff]
        return hot[:limit]

    def load_hot_entities(
        self,
        query: str,
        open_sources: list[dict[str, Any]] | None = None,
        limit: int = 5,
        now_ts: float | None = None,
    ) -> list[dict[str, Any]]:
        if self.locked:
            return []
        with self.lock:
            reg = self._load_registry(copy_for_write=True)
            entities = reg.get("entities") or {}
            if not entities:
                return []

            cur_now = float(now_ts if now_ts is not None else time.time())
            temporal = _parse_temporal_query(query or "", now_ts=cur_now)

            search_blob = (query or "").lower()
            for src in open_sources or []:
                search_blob += " " + str(src.get("title") or "").lower()
                search_blob += " " + str(src.get("domain") or "").lower()

            query_tokens = [
                t for t in re.findall(r"[a-z0-9]{3,}", search_blob)
                if t not in {"the", "and", "for", "from", "with", "this", "that", "what", "where", "when", "does", "give", "show", "tell"}
            ]

            scored: list[tuple[float, str, dict[str, Any]]] = []
            slug_list = list(entities.keys())
            ent_texts: list[str] = []
            for slug in slug_list:
                meta = entities[slug]
                aliases_str = " ".join(str(a) for a in (meta.get("aliases") or []))
                ent_texts.append(
                    f"{meta.get('name') or slug} {aliases_str} {meta.get('summary') or ''}"
                )

            sim_scores: dict[str, float] = {}
            if search_blob.strip() and ent_texts:
                # v0.48 M0/M5: never load the encoder on the chat path; use persisted vectors (store backend) and
                # encode at most HOT_ONTHEFLY_MAX missing entities per call (the backfill fills in the rest).
                enc = self.encoder_if_ready()
                if enc is not None:
                    try:
                        import numpy as np

                        self._adopt_persisted_vectors(enc, slug_list, ent_texts)
                        missing_indices: list[int] = []
                        missing_texts: list[str] = []
                        for idx, sl in enumerate(slug_list):
                            txt = ent_texts[idx]
                            cached = self._entity_emb_cache.get(sl)
                            if cached is None or cached[0] != txt:
                                if len(missing_indices) < HOT_ONTHEFLY_MAX:
                                    missing_indices.append(idx)
                                    missing_texts.append(txt)

                        q_and_missing = [search_blob[:400]] + missing_texts
                        with _SHARED_ENCODER_LOCK:
                            encoded_batch = enc.encode(q_and_missing).astype(np.float32)
                        q_vec = encoded_batch[0]
                        for m_offset, orig_idx in enumerate(missing_indices):
                            sl = slug_list[orig_idx]
                            self._entity_emb_cache[sl] = (ent_texts[orig_idx], encoded_batch[1 + m_offset])

                        have = [
                            sl for idx, sl in enumerate(slug_list)
                            if (c := self._entity_emb_cache.get(sl)) is not None and c[0] == ent_texts[idx]
                        ]
                        if have:
                            cand_vecs = np.stack([np.asarray(self._entity_emb_cache[sl][1], dtype=np.float32) for sl in have], axis=0)
                            dots = cand_vecs @ np.asarray(q_vec, dtype=np.float32)
                            for i, sl in enumerate(have):
                                sim_scores[sl] = float(dots[i])
                    except Exception:
                        pass

            for slug, meta in entities.items():
                score = 0.0
                name_l = str(meta.get("name") or "").lower()
                summary_l = str(meta.get("summary") or "").lower()
                etype_l = str(meta.get("$type") or "").lower()
                attrs_dict = meta.get("attributes") or {}
                attrs_str = json.dumps(attrs_dict, ensure_ascii=False).lower()
                ev_ts = _entity_event_ts(meta)
                age_hours = max(0.0, (cur_now - ev_ts) / 3600.0) if ev_ts > 0.0 else 1e6

                if slug in search_blob or (name_l and name_l in search_blob):
                    score += 5.0
                for al in meta.get("aliases") or []:
                    if str(al).lower() in search_blob:
                        score += 4.0
                matched_name_toks = 0
                matched_type = False
                for tok in query_tokens:
                    if tok in name_l:
                        score += 2.5
                        matched_name_toks += 1
                    elif tok in etype_l or tok.rstrip("s") == etype_l:
                        score += 2.0
                        matched_type = True
                    elif tok in summary_l or tok in attrs_str:
                        score += 1.0
                if matched_name_toks >= 2 or (matched_name_toks >= 1 and matched_type):
                    score += 3.0
                if any(w in search_blob for w in ("arrive", "delivery", "shipped", "tracking", "package", "parcel")) and etype_l == "order":
                    score += 3.5
                if any(w in search_blob for w in ("code", "voucher", "discount", "promo", "coupon")) and etype_l == "promotion":
                    score += 3.5
                if etype_l == "skill":
                    for trig in attrs_dict.get("trigger_examples") or []:
                        t_l = str(trig or "").strip().lower()
                        if t_l and (t_l in search_blob or (query_tokens and any(tok in t_l for tok in query_tokens))):
                            score += 4.0
                            break
                eff_tier = _effective_entity_tier(meta, cur_now)
                if eff_tier == 1:
                    score += 1.0

                has_lex_signal = score > (1.0 if eff_tier == 1 else 0.2)
                sim = sim_scores.get(slug, 0.0)
                if sim > 0.24 or (sim > 0.14 and has_lex_signal):
                    score += sim * 2.5

                # Do not inject news 'story' entities into unrelated non-news chats via weak similarity alone.
                is_news_story_ent = etype_l in ("story", "news_story") or bool(attrs_dict.get("cluster_id"))
                if is_news_story_ent and not temporal["is_news_query"]:
                    strong_story_hit = (
                        (slug in search_blob)
                        or (name_l and name_l in search_blob)
                        or matched_name_toks >= 2
                        or sim >= 0.62
                    )
                    if not strong_story_hit:
                        score = 0.0

                # Time-aware ranking for synced news stories and timestamped knowledge
                has_topical_signal = has_lex_signal or sim >= 0.32
                is_news_story_temporal = temporal["is_news_query"] and etype_l in ("story", "claim")
                if ev_ts > 0.0 and (has_topical_signal or is_news_story_temporal):
                    if temporal["start_ts"] is not None:
                        end_bound = temporal["end_ts"] if temporal["end_ts"] is not None else (cur_now + 600.0)
                        if temporal["start_ts"] <= ev_ts <= end_bound:
                            span_pos = math.exp(-age_hours / 36.0)
                            score += 1.2 + 2.6 * span_pos
                        elif etype_l == "story":
                            score -= 2.5
                    elif temporal["recency_bias"]:
                        score += 2.8 * math.exp(-age_hours / 48.0)
                    elif etype_l in ("claim", "note", "meeting_note") or temporal["is_news_query"]:
                        score += 0.9 * math.exp(-age_hours / 72.0)

                    if etype_l == "story" and score > 0.0:
                        try:
                            conf10 = float(attrs_dict.get("confidence10") or 0.0)
                        except (TypeError, ValueError):
                            conf10 = 0.0
                        score += min(0.8, conf10 / 12.5)

                if score > 0.6:
                    scored.append((score, slug, meta))

            scored.sort(key=lambda item: item[0], reverse=True)
            results: list[dict[str, Any]] = []
            for sc_val, slug, meta in scored[:limit]:
                raw_ref = meta.get("$ref")
                safe_p = (
                    safe_brain_ref_path(
                        self.brain_dir,
                        raw_ref,
                        allowed_root=self._ref_root_dir,
                        require_md=self._require_md_ref,
                    )
                    if raw_ref
                    else None
                )
                ref = (
                    _safe_brain_rel_str(
                        self.brain_dir,
                        raw_ref,
                        allowed_root=self._ref_root_dir,
                        require_md=self._require_md_ref,
                    )
                    if safe_p is not None
                    else ""
                )
                body_text = ""
                if safe_p is not None:
                    _, body_text = self._parse_entity_file(safe_p)
                raw_attrs = meta.get("attributes") or {}
                clean_attrs = {
                    k: v
                    for k, v in raw_attrs.items()
                    if not str(k).startswith("$")
                }
                source_url = str(raw_attrs.get("source_url") or raw_attrs.get("$source") or "")
                ev_ts = _entity_event_ts(meta)
                results.append(
                    {
                        "slug": slug,
                        "type": meta.get("$type") or "note",
                        "name": meta.get("name") or slug,
                        "tier": int(meta.get("tier") or 2),
                        "path": ref or "",
                        "source_url": source_url,
                        "summary": meta.get("summary") or "",
                        "attributes": clean_attrs,
                        "published_at": str(raw_attrs.get("published_at") or meta.get("published_at") or meta.get("updated") or ""),
                        "synced_at": str(raw_attrs.get("synced_at") or meta.get("synced_at") or ""),
                        "timestamp_ts": round(ev_ts, 3) if ev_ts > 0.0 else 0.0,
                        "age_label": _format_time_tag(ev_ts, cur_now),
                        "body": body_text[:1400],
                        "score": round(float(sc_val), 3),
                    }
                )
            return results

    def build_model_context_with_citations(
        self,
        query: str,
        open_sources: list[dict[str, Any]] | None = None,
        max_chars: int = 3400,
    ) -> tuple[str, list[dict[str, Any]]]:
        """
        Section 3.2 (M9) & Section 6 (M20):
        - Keeps BRAIN.md cached in memory (reloaded only when mtime changes).
        - Numbers Brain items used in the prompt as `[B1]`, `[B2]`, ... in a separate
          `brain_sources` list so answers can cite `[B1]`, `[B2]` and the citation checker
          can verify them.
        """
        if self.locked:
            return (
                (
                    "SATZ BRAIN (LOCAL KNOWLEDGE GRAPH):\n"
                    "Brain is locked (unlock a profile to save to your Brain)."
                )[:max_chars],
                [],
            )
        with self.lock:
            reg = self._load_registry(copy_for_write=True)
            entities = reg.get("entities") or {}
            if not entities:
                return (
                    (
                        "SATZ BRAIN (LOCAL KNOWLEDGE GRAPH):\n"
                        "No entities stored yet. You can store entities, addresses, contacts, accounts, "
                        "and notes into the Brain at any time using <brain_store>..."
                    )[:max_chars],
                    [],
                )

            # Warm / validate in-memory BRAIN.md cache via mtime check
            _ = self.get_cached_brain_md()

            hot = self.load_hot_entities(query, open_sources, limit=5)
            brain_sources: list[dict[str, Any]] = []
            seen_slugs: set[str] = set()

            for h in hot:
                slug = str(h["slug"])
                if slug in seen_slugs:
                    continue
                seen_slugs.add(slug)
                b_idx = len(brain_sources) + 1
                cite_lbl = f"B{b_idx}"
                clean_h_attrs = {
                    k: v
                    for k, v in (h.get("attributes") or {}).items()
                    if not str(k).startswith("$")
                }
                attrs_json = json.dumps(clean_h_attrs, ensure_ascii=False) if clean_h_attrs else "{}"
                body_str = str(h.get("body") or "").strip()
                full_text = f"{h['name']} ({h['type']}) {h.get('summary') or ''} {attrs_json} {body_str}".strip()
                # v0.48 M0 (plan v2 §2.6): automatic Brain context never carries sensitive entities, for any model.
                if entity_withheld(h.get("attributes") or {}, full_text, slug, self.entity_text_is_sensitive):
                    self.sensitive_withheld_count += 1
                    seen_slugs.discard(slug)
                    continue
                brain_sources.append(
                    {
                        "id": f"brain:{slug}",
                        "citation": cite_lbl,
                        "cite_label": cite_lbl,
                        "b_index": b_idx,
                        "slug": slug,
                        "name": str(h["name"]),
                        "type": str(h["type"]),
                        "summary": str(h.get("summary") or ""),
                        "path": str(h.get("path") or ""),
                        "source_url": str(h.get("source_url") or ""),
                        "attributes": clean_h_attrs,
                        "published_at": str(h.get("published_at") or ""),
                        "timestamp_ts": float(h.get("timestamp_ts") or 0.0),
                        "age_label": str(h.get("age_label") or ""),
                        "body": body_str,
                        "text": full_text[:1200],
                        "full_text": full_text,
                    }
                )

            lines: list[str] = [
                "# NUMBERED SATZ BRAIN ITEMS (cite inline as [B1], [B2], ... when used):"
            ]
            if not brain_sources:
                lines.append("(no matching Brain entities for this query)")
            else:
                for bs in brain_sources:
                    attrs_json = (
                        json.dumps(bs["attributes"], ensure_ascii=False)
                        if bs["attributes"]
                        else "{}"
                    )
                    safe_bname = neutralize_source_metadata(bs["name"], max_len=160)
                    safe_bsum = neutralize_source_metadata(bs["summary"], max_len=240)
                    safe_attrs = sanitize_untrusted_text(attrs_json)
                    age_line = f"Time: {bs['age_label']}\n" if bs.get("age_label") else ""
                    block = (
                        f"\n[{bs['cite_label']}] ({bs['type']}) {safe_bname} · {safe_bsum}\n"
                        f"{age_line}"
                        f"Attributes: {safe_attrs}"
                    )
                    if bs["body"]:
                        safe_bbody = sanitize_untrusted_text(bs["body"][:900])
                        block += f"\nDetails: {safe_bbody}"
                    cur_len = sum(len(x) + 1 for x in lines)
                    if cur_len + len(block) <= max_chars:
                        lines.append(block)
                    else:
                        rem = max_chars - cur_len
                        if rem > 80:
                            lines.append(block[:rem])
                        break

            return "\n".join(lines)[:max_chars], brain_sources

    def build_model_context(
        self,
        query: str,
        open_sources: list[dict[str, Any]] | None = None,
        max_chars: int = 3000,
    ) -> str:
        ctx, _ = self.build_model_context_with_citations(
            query=query,
            open_sources=open_sources,
            max_chars=max_chars,
        )
        return ctx

    def enrich_from_page(
        self,
        url: str,
        domain: str,
        title: str,
        text: str,
        conversation_id: str = "default",
    ) -> list[dict[str, Any]]:
        """
        Passive Brain enrichment as the user browses:
        - Detects authenticated user accounts on known web apps (e.g. Gmail, GitHub, Outlook, Proton Mail)
        - Entity name is the provider; address goes in `attributes.email`. Upserts by `(provider, email)`.
        """
        created_or_updated: list[dict[str, Any]] = []
        if self.locked or not url or not domain:
            return created_or_updated

        emails_found = EMAIL_RE.findall(f"{title or ''}\n{(text or '')[:600]}")
        acct_email = emails_found[0].lower() if emails_found else ""

        provider: str | None = None
        aliases_base: list[str] = ["email", "webmail"]
        if "mail.google.com" in domain:
            provider = "Gmail"
            aliases_base = ["gmail", "google mail", "email", "my email"]
        elif "outlook.live.com" in domain or "outlook.office.com" in domain:
            provider = "Outlook"
            aliases_base = ["outlook", "email", "webmail", domain]
        elif "mail.proton.me" in domain:
            provider = "Proton Mail"
            aliases_base = ["proton", "proton mail", "email", "webmail", domain]

        if provider:
            attrs: dict[str, Any] = {
                "provider": provider,
                "service": provider,
                "domain": domain,
                "url": url,
                "last_seen": _utc_iso(),
            }
            if acct_email:
                attrs["email"] = acct_email
            aliases = list(aliases_base)
            if acct_email and acct_email not in aliases:
                aliases.append(acct_email)
            ent = self.upsert_entity(
                entity_type="account",
                name=provider,
                summary=f"Authenticated {provider} session ({(title or domain)[:100]})",
                attributes=attrs,
                aliases=aliases,
                source_url=url,
                tier=1,
                actor="passive/browser",
            )
            created_or_updated.append(ent)

        return created_or_updated

    @staticmethod
    def _is_untrusted_source_url(raw_url: str) -> bool:
        u = str(raw_url or "").strip().lower()
        return u.startswith(("http://", "https://", "satzmail://", "satzdrive://", "gdrive://", "onedrive://"))

    @classmethod
    def has_untrusted_sources(cls, sources: list[dict[str, Any]] | None) -> bool:
        for src in sources or []:
            if not isinstance(src, dict):
                continue
            sid = str(src.get("id") or "").lower()
            surl = str(src.get("url") or "").lower()
            scap = str(src.get("capture_mode") or "").lower()
            if cls._is_untrusted_source_url(surl):
                return True
            if sid.startswith(("mail:", "mail_summary:", "web:", "drive:", "gdrive:", "onedrive:", "news:", "rss:", "bookmark:")):
                return True
            if scap in ("dom", "fetch", "snippet", "mail", "mail_summary", "drive", "news", "rss"):
                return True
        return False

    def _would_overwrite_contact_attributes(
        self,
        name: str,
        entity_type: str,
        attributes: dict[str, Any] | None,
    ) -> bool:
        in_attrs = attributes if isinstance(attributes, dict) else {}
        incoming_contacts = {
            str(k).strip().lower(): str(v).strip()
            for k, v in in_attrs.items()
            if str(k).strip().lower() in _CONTACT_ATTR_KEYS and str(v or "").strip()
        }
        if not incoming_contacts:
            return False
        norm_type = (entity_type or "note").strip().lower()
        clean_name = (name or "").strip() or "Untitled Entity"
        slug = slugify(clean_name)
        with self.lock:
            reg = self._load_registry(copy_for_write=False)
            alias_idx = reg.get("alias_index") or {}
            if clean_name.lower() in alias_idx:
                slug = alias_idx[clean_name.lower()]
            existing_entry = (reg.get("entities") or {}).get(slug)
            if not isinstance(existing_entry, dict):
                return False
            existing_attrs: dict[str, str] = {}
            for ak, av in (existing_entry.get("attributes") or {}).items():
                if str(av or "").strip():
                    existing_attrs[str(ak).strip().lower()] = str(av).strip()
            existing_safe = (
                safe_brain_ref_path(
                    self.brain_dir,
                    existing_entry.get("$ref"),
                    allowed_root=self._ref_root_dir,
                    require_md=self._require_md_ref,
                )
                if existing_entry.get("$ref")
                else None
            )
            if existing_safe is not None:
                fm, _ = self._parse_entity_file(existing_safe)
                for ak, av in (fm.get("attributes") or {}).items():
                    if str(av or "").strip():
                        existing_attrs[str(ak).strip().lower()] = str(av).strip()
        if not any(ck in existing_attrs for ck in _CONTACT_ATTR_KEYS) and norm_type not in ("person", "account", "organization", "place"):
            return False
        for ck, cv in incoming_contacts.items():
            old_v = existing_attrs.get(ck, "")
            if old_v and old_v.lower() != cv.lower():
                return True
        if any(ck in existing_attrs for ck in _CONTACT_ATTR_KEYS):
            for ck, cv in incoming_contacts.items():
                if ck not in existing_attrs and cv:
                    return True
        return False

    def extract_and_execute_brain_directives(
        self,
        raw_text: str,
        source_url: str = "",
        user_msg: str | None = None,
        *,
        sources: list[dict[str, Any]] | None = None,
        has_untrusted_source: bool = False,
        max_direct: int = 1,
    ) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
        """
        Section 2.4:
        Parses <brain_store>JSON</brain_store> blocks from model output.
        - Executed directly ONLY when the user's own message matches strict `STORE_INTENT_RE`,
          no untrusted source is in the turn, within max 1 direct directive, and without
          overwriting an existing entity's contact attributes.
        - Otherwise each directive becomes a proposal (`proposals`) shown under the answer:
          `[store] <type>: <name>, <summary/attrs> [accept] [reject]`.
        Returns `(cleaned_text, stored_entities, proposals)`.
        """
        stored: list[dict[str, Any]] = []
        proposals: list[dict[str, Any]] = []
        untrusted_turn = bool(
            has_untrusted_source
            or (source_url and self._is_untrusted_source_url(source_url))
            or self.has_untrusted_sources(sources)
        )
        allow_direct = bool(user_msg and STORE_INTENT_RE.search(user_msg)) and (not untrusted_turn)
        pattern = re.compile(
            r"(?:```(?:xml|json|html)?\s*)?<brain_store>\s*(?:```(?:json)?\s*)?(\{.*?\})\s*(?:```\s*)?</brain_store>(?:\s*```)?",
            re.DOTALL | re.IGNORECASE,
        )

        def _replacer(match: re.Match) -> str:
            payload_str = match.group(1).strip()
            try:
                data = json.loads(payload_str)
                if isinstance(data, dict):
                    etype = str(data.get("type") or "note")
                    ename = str(data.get("name") or data.get("title") or "Saved Fact")
                    esummary = str(data.get("summary") or "")
                    eattrs = data.get("attributes") if isinstance(data.get("attributes"), dict) else {}
                    econtent = str(data.get("content") or data.get("summary") or "")
                    erels = data.get("relationships")
                    ealiases = data.get("aliases") if isinstance(data.get("aliases"), list) else []
                    esrc = str(data.get("source_url") or source_url or "")

                    can_direct_here = (
                        allow_direct
                        and not self.locked
                        and len(stored) < max(1, int(max_direct))
                        and not self._would_overwrite_contact_attributes(ename, etype, eattrs)
                    )
                    if can_direct_here:
                        ent = self.upsert_entity(
                            entity_type=etype,
                            name=ename,
                            summary=esummary,
                            attributes=eattrs,
                            content=econtent,
                            relationships=erels,
                            aliases=ealiases,
                            source_url=esrc,
                            tier=1,
                            actor="model/brain_store",
                        )
                        stored.append(ent)
                    else:
                        pid = f"prop-{secrets.token_hex(6)}"
                        prop = {
                            "proposal_id": pid,
                            "type": etype,
                            "name": ename,
                            "summary": esummary,
                            "attributes": eattrs,
                            "content": econtent,
                            "relationships": erels,
                            "aliases": ealiases,
                            "source_url": esrc,
                        }
                        with self.lock:
                            self.proposals[pid] = prop
                            self._store_put_proposal(pid, prop)
                        proposals.append(prop)
            except Exception as e:
                print(f"[satz-brain] failed to parse <brain_store>: {e}", flush=True)
            return ""

        cleaned = pattern.sub(_replacer, raw_text).strip()
        return cleaned, stored, proposals

    def accept_proposal(self, proposal_id: str) -> dict[str, Any]:
        """POST /brain/accept {proposal_id} -> commits a pending Brain proposal to disk."""
        if self.locked:
            raise PermissionError("unlock a profile to save to your Brain")
        with self.lock:
            if self.is_store_backend:
                prop = self._store_take_proposal(proposal_id, "accepted")
                self.proposals.pop(proposal_id, None)
            else:
                prop = self.proposals.pop(proposal_id, None)
            if not prop:
                raise KeyError(f"Proposal '{proposal_id}' not found or already resolved.")
            return self.upsert_entity(
                entity_type=prop["type"],
                name=prop["name"],
                summary=prop["summary"],
                attributes=prop["attributes"],
                content=prop["content"],
                relationships=prop["relationships"],
                aliases=prop["aliases"],
                source_url=prop["source_url"],
                tier=1,
                actor="user/proposal_accept",
            )

    def _get_pii_scrub_rules(self) -> tuple[list[re.Pattern[str]], tuple[str, ...]]:
        if self.is_store_backend:
            return self._store_pii_scrub_rules()
        with self.lock:
            reg = self._load_registry()
            if self._pii_cache_sig is not None and self._pii_cache_sig == self._registry_cache_sig:
                return self._pii_person_res, self._pii_emails
            entities = reg.get("entities") or {}
            person_names: set[str] = set()
            emails: set[str] = set()
            for _slug, meta in entities.items():
                etype = str(meta.get("$type") or "").lower()
                attrs = meta.get("attributes") or {}
                if etype == "person" and not attrs.get("public_figure"):
                    for nm in [meta.get("name"), *(meta.get("aliases") or [])]:
                        nm_s = str(nm or "").strip()
                        if len(nm_s) >= 3:
                            person_names.add(nm_s)
                elif etype == "account":
                    em = str(attrs.get("email") or "").strip()
                    if em:
                        emails.add(em)
            sorted_names = sorted(person_names, key=len, reverse=True)
            patterns: list[re.Pattern[str]] = []
            for i in range(0, len(sorted_names), 200):
                chunk = sorted_names[i : i + 200]
                if chunk:
                    patterns.append(
                        re.compile(r"\b(?:" + "|".join(re.escape(nm_s) for nm_s in chunk) + r")\b", re.IGNORECASE)
                    )
            self._pii_person_res = patterns
            self._pii_emails = tuple(sorted(emails, key=len, reverse=True))
            self._pii_cache_sig = self._registry_cache_sig
            return self._pii_person_res, self._pii_emails

    def scrub_pii_for_external_query(self, raw_query: str) -> str:
        """
        Strips personal identifiers (emails, street addresses, booking/order codes,
        invoice amounts, and non-public personal contact names from Brain) before
        sending a topic query to an external web search engine.
        """
        cleaned = str(raw_query or "").strip()
        if not cleaned:
            return ""
        cleaned = EMAIL_RE.sub(" ", cleaned)
        cleaned = ADDRESS_LINE_RE.sub(" ", cleaned)
        cleaned = BOOKING_OR_TRACKING_RE.sub(" ", cleaned)
        cleaned = MONEY_AMOUNT_RE.sub(" ", cleaned)

        if not self.locked:
            try:
                person_res, emails = self._get_pii_scrub_rules()
                for pat in person_res:
                    cleaned = pat.sub(" ", cleaned)
                for em in emails:
                    cleaned = cleaned.replace(em, " ")
            except Exception:
                pass

        cleaned = re.sub(r"\b(?:for|on|of|by|with|to|from)\s*$", "", cleaned, flags=re.I)
        cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" ,.;:-")
        return cleaned

    def reject_proposal(self, proposal_id: str) -> bool:
        with self.lock:
            if self.is_store_backend:
                self.proposals.pop(proposal_id, None)
                return self._store_take_proposal(proposal_id, "rejected") is not None
            return self.proposals.pop(proposal_id, None) is not None

    def ensure_explicit_store_fulfilled(
        self,
        user_msg: str,
        assistant_msg: str,
        sources: list[dict[str, Any]],
        already_stored: list[dict[str, Any]],
        *,
        has_untrusted_source: bool = False,
        proposals_out: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """
        Fallback guarantee: if the user explicitly asked to store/save/remember something
        and the model answered without emitting a <brain_store> tag, deterministically extract
        and either store directly (when no untrusted source is in the turn and no contact
        attributes are overwritten) or queue as a user-approved proposal.
        """
        if self.locked or already_stored or not user_msg or not STORE_INTENT_RE.search(user_msg):
            return already_stored
        untrusted_turn = bool(has_untrusted_source or self.has_untrusted_sources(sources))

        combined_source_text = "\n".join(
            f"{s.get('title', '')}\n{s.get('text', '')}" for s in (sources or [])
        )
        primary_url = str(sources[0].get("url") or "") if sources else ""
        primary_title = str(sources[0].get("title") or "") if sources else ""

        user_l = user_msg.lower()
        search_pool = f"{assistant_msg}\n{combined_source_text}"

        attrs: dict[str, Any] = {}
        entity_type = "note"
        entity_name = "Saved Browser Note"
        summary = ""

        # Check if user is asking to store an address
        if "address" in user_l or "location" in user_l or "where" in user_l:
            entity_type = "place"
            addr_matches = ADDRESS_LINE_RE.findall(search_pool)
            emails = EMAIL_RE.findall(search_pool)
            if addr_matches:
                best_addr = addr_matches[0].strip(" ,.;:-")
                attrs["address"] = best_addr
                entity_name = f"Address ({best_addr[:42]})"
                summary = f"Stored address from {primary_title or primary_url or 'conversation'}: {best_addr}"
            else:
                # Use assistant's extracted answer or key lines from the source
                clean_ans = assistant_msg.strip()
                attrs["address_note"] = clean_ans[:240]
                entity_name = f"Address from {primary_title[:36] or 'Email'}"
                summary = clean_ans[:200] or f"Address note from {user_msg}"
            if emails:
                attrs["associated_email"] = emails[0]
        elif "email" in user_l or "contact" in user_l or "sender" in user_l:
            entity_type = "person"
            emails = EMAIL_RE.findall(search_pool)
            if emails:
                attrs["email"] = emails[0]
                entity_name = emails[0]
                summary = f"Contact stored from {primary_title or primary_url}: {emails[0]}"
            else:
                entity_name = f"Contact ({primary_title[:36] or 'Saved'})"
                summary = assistant_msg.strip()[:200] or user_msg
        else:
            entity_type = "note"
            entity_name = re.sub(
                STORE_INTENT_RE, "", user_msg
            ).strip(" .,;:!?\"'")[:50] or "Saved Fact"
            summary = assistant_msg.strip()[:200] or user_msg

        if primary_url:
            attrs["source_url"] = primary_url
        if primary_title:
            attrs["source_title"] = primary_title

        if untrusted_turn or self._would_overwrite_contact_attributes(entity_name, entity_type, attrs):
            pid = f"prop-{secrets.token_hex(6)}"
            prop = {
                "proposal_id": pid,
                "type": entity_type,
                "name": entity_name,
                "summary": summary,
                "attributes": attrs,
                "content": f"User request: {user_msg}\nExtracted details: {assistant_msg[:600]}",
                "relationships": None,
                "aliases": [],
                "source_url": primary_url,
            }
            with self.lock:
                self.proposals[pid] = prop
                self._store_put_proposal(pid, prop)
            if proposals_out is not None:
                proposals_out.append(prop)
            return []

        ent = self.upsert_entity(
            entity_type=entity_type,
            name=entity_name,
            summary=summary,
            attributes=attrs,
            content=f"User request: {user_msg}\nExtracted details: {assistant_msg[:600]}",
            source_url=primary_url,
            tier=1,
            actor="harness/store_intent",
        )
        return [ent]

    def register_note_file(
        self,
        *,
        slug: str,
        entity_type: str,
        rel_path: str,
        name: str,
        summary: str,
        attributes: dict[str, Any] | None = None,
        updated_iso: str | None = None,
        pinned: bool = False,
        aliases: list[str] | None = None,
        rebuild_index: bool = True,
    ) -> dict[str, Any]:
        """Registers or refreshes a structured note Markdown file in registry.yaml and BRAIN.md."""
        if self.locked:
            return {
                "slug": slug,
                "type": entity_type,
                "name": name,
                "path": rel_path,
                "tier": 2,
                "summary": summary,
            }
        if self.is_store_backend:
            return self._store_register_note_file(
                slug=slug,
                entity_type=entity_type,
                rel_path=rel_path,
                name=name,
                summary=summary,
                attributes=attributes,
                updated_iso=updated_iso,
                pinned=pinned,
                aliases=aliases,
                rebuild_index=rebuild_index,
            )
        with self.lock:
            self._entity_emb_cache.pop(slug, None)
            reg = self._load_registry(copy_for_write=True)
            now_iso = str(updated_iso or _utc_iso()).strip() or _utc_iso()
            norm_rel = str(rel_path or "").replace("\\", "/")
            clean_attrs = dict(attributes or {})
            clean_attrs["pinned"] = bool(pinned)
            clean_attrs["updated_at"] = now_iso
            clean_name = str(name or slug).strip() or slug
            clean_summary = re.sub(r"\s+", " ", str(summary or clean_name)).strip()[:220]
            reg_rec: dict[str, Any] = {
                "$type": "meeting_note" if entity_type == "meeting_note" else "note",
                "$status": "active",
                "$ref": norm_rel,
                "name": clean_name,
                "tier": 2,
                "pinned": bool(pinned),
                "summary": clean_summary,
                "aliases": [str(a).strip() for a in (aliases or []) if str(a).strip()][:12],
                "attributes": clean_attrs,
                "updated_at": now_iso,
                "updated": now_iso,
            }
            eff_tier = _effective_entity_tier(reg_rec)
            reg_rec["tier"] = eff_tier
            reg.setdefault("entities", {})[slug] = reg_rec
            self._save_registry(reg)
            if rebuild_index:
                self.regenerate_brain_md()
            self.invalidate_summary_cache()
            return {
                "slug": slug,
                "type": reg_rec["$type"],
                "name": clean_name,
                "path": norm_rel,
                "tier": eff_tier,
                "summary": clean_summary,
                "pinned": bool(pinned),
                "updated": now_iso,
            }

    def unregister_note(self, slug: str, *, delete_file: bool = False, rebuild_index: bool = True) -> bool:
        """Removes a note entity from registry.yaml (and optionally deletes its Markdown file)."""
        if self.locked or not slug:
            return False
        if self.is_store_backend:
            return self._store_unregister_note(slug, delete_file=delete_file, rebuild_index=rebuild_index)
        with self.lock:
            self._entity_emb_cache.pop(slug, None)
            reg = self._load_registry(copy_for_write=True)
            entry = (reg.get("entities") or {}).pop(slug, None)
            if not entry:
                return False
            if delete_file:
                ref = entry.get("$ref")
                if ref:
                    p = safe_brain_ref_path(
                        self.brain_dir,
                        ref,
                        allowed_root=self._ref_root_dir,
                        require_md=self._require_md_ref,
                    )
                    if p is not None and p.exists():
                        try:
                            p.unlink()
                        except OSError:
                            pass
            self._save_registry(reg)
            if rebuild_index:
                self.regenerate_brain_md()
            self.invalidate_summary_cache()
            return True

    # ------------------------------------------------------------------
    # v0.48 M2: store backend internals (plan v2 §2.2, §2.3, §2.11)
    # ------------------------------------------------------------------

    _NOTE_TYPES = ("note", "meeting_note")

    def _store_ensure_layout(self) -> None:
        """Creates missing mirrors and imports registry.yaml changes made by another app (downgrade detection)."""
        try:
            self._store_sync_external_registry(force_hash=False)
        except Exception as exc:
            self._diag["registry_sync_errors"] = self._diag.get("registry_sync_errors", 0) + 1
            self._last_error_code = f"registry_sync:{type(exc).__name__}"
        kinds = []
        if not self.brain_md_path.exists():
            kinds.append("brain_md")
        if not self.registry_path.exists():
            kinds.append("registry")
        if kinds:
            self.flush_mirrors(sync=True, kinds=kinds)

    @staticmethod
    def _store_mark_dirty(tx: Any) -> None:
        now = repr(time.time())
        tx.execute("INSERT OR IGNORE INTO meta (key, value) VALUES ('mirror_dirty_since', ?)", (now,))
        tx.execute("INSERT OR IGNORE INTO meta (key, value) VALUES ('brain_md_dirty_since', ?)", (now,))

    def _store_notify_write(self) -> None:
        try:
            self._store.maintenance_worker(self._mirrors.flush).notify_write()
        except Exception:
            pass

    @staticmethod
    def _ref_key(rel: str) -> str:
        """Case- and normalization-insensitive file identity (APFS and NTFS are case-insensitive)."""
        return os.path.normcase(unicodedata.normalize("NFC", str(rel or "").replace("\\", "/"))).casefold()

    @staticmethod
    def _tx_row(tx: Any, slug: str) -> dict[str, Any] | None:
        from satz_brain_store import ENTITY_COLUMNS, BrainStore

        row = tx.execute(
            "SELECT " + ", ".join(ENTITY_COLUMNS) + " FROM entities WHERE slug=? AND deleted_at IS NULL", (slug,)
        ).fetchone()
        return BrainStore._decode_entity(row) if row is not None else None

    @staticmethod
    def _tx_aliases(tx: Any, slug: str) -> list[str]:
        return [r[1] or r[0] for r in tx.execute("SELECT alias_norm, alias FROM aliases WHERE slug=? ORDER BY rowid", (slug,))]

    @staticmethod
    def _tx_rels(tx: Any, slug: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for r in tx.execute(
            "SELECT type, dst_text, since, until, role, metadata_json, confidence, source FROM relationships "
            "WHERE src=? ORDER BY rowid",
            (slug,),
        ):
            rel: dict[str, Any] = {"type": r[0], "target": r[1]}
            for key, val in (("since", r[2]), ("until", r[3]), ("role", r[4])):
                if val not in (None, ""):
                    rel[key] = val
            try:
                meta = json.loads(r[5] or "{}")
            except ValueError:
                meta = {}
            if isinstance(meta, dict) and meta:
                rel["metadata"] = meta
            if r[6] is not None:
                rel["confidence"] = r[6]
            if r[7]:
                rel["source"] = r[7]
            out.append(rel)
        return out

    @staticmethod
    def _tx_events(tx: Any, slug: str, limit: int = 12) -> list[dict[str, Any]]:
        return [
            {"id": r[0], "ts": r[1], "type": r[2], "actor": r[3], "summary": r[4]}
            for r in tx.execute(
                "SELECT id, ts, type, actor, summary FROM events WHERE slug=? ORDER BY ts DESC, id DESC LIMIT ?",
                (slug, int(limit)),
            )
        ]

    def _store_resolve_upsert_slug(self, tx: Any, norm_type: str, clean_name: str, in_attrs: dict[str, Any]) -> str:
        """Legacy upsert slug rules with indexed lookups instead of registry scans."""
        from satz_brain_store import ACCOUNT_PROVIDER_EXPR, ACCOUNT_PROVIDER_NAME_EXPR, normalize_alias, slugify_unicode

        slug = slugify_unicode(clean_name, norm_type)
        cands = [
            r[0]
            for r in tx.execute(
                "SELECT a.slug FROM aliases a JOIN entities e ON e.slug=a.slug "
                "WHERE a.alias_norm=? AND e.deleted_at IS NULL ORDER BY e.rowid",
                (normalize_alias(clean_name),),
            )
        ]
        if cands and slug not in cands:
            slug = cands[-1]  # legacy alias_index: the later registry entry wins

        if norm_type == "account":
            provider_val = str(in_attrs.get("provider") or in_attrs.get("service") or clean_name).strip()
            email_val = str(in_attrs.get("email") or "").strip().lower()
            p_low = provider_val.lower()
            if provider_val.isascii():
                rows = tx.execute(
                    f"SELECT slug, attributes_json, name FROM entities WHERE type='account' AND deleted_at IS NULL "
                    f"AND {ACCOUNT_PROVIDER_EXPR} = ? ORDER BY rowid",
                    (p_low,),
                ).fetchall()
            else:
                rows = tx.execute(
                    "SELECT slug, attributes_json, name FROM entities WHERE type='account' AND deleted_at IS NULL ORDER BY rowid"
                ).fetchall()
            matched_slug: str | None = None
            for cand_slug, attrs_json, cand_name in rows:
                try:
                    cand_attrs = json.loads(attrs_json or "{}")
                except ValueError:
                    cand_attrs = {}
                cand_attrs = cand_attrs if isinstance(cand_attrs, dict) else {}
                cand_prov = str(cand_attrs.get("provider") or cand_attrs.get("service") or cand_name or "").strip()
                cand_email = str(cand_attrs.get("email") or "").strip().lower()
                if cand_prov.lower() != p_low:
                    continue
                if (email_val and cand_email == email_val) or (email_val and not cand_email) or not email_val:
                    matched_slug = cand_slug
                    break
            if matched_slug:
                slug = matched_slug
            elif email_val:
                if provider_val.isascii():
                    other_prov = (
                        tx.execute(
                            f"SELECT 1 FROM entities WHERE type='account' AND deleted_at IS NULL "
                            f"AND {ACCOUNT_PROVIDER_NAME_EXPR} = ? LIMIT 1",
                            (p_low,),
                        ).fetchone()
                        is not None
                    )
                else:
                    other_prov = False
                    for _s, attrs_json, cand_name in rows:
                        try:
                            ca = json.loads(attrs_json or "{}")
                        except ValueError:
                            ca = {}
                        ca = ca if isinstance(ca, dict) else {}
                        if str(ca.get("provider") or cand_name or "").strip().lower() == p_low:
                            other_prov = True
                            break
                if other_prov:
                    slug = slugify_unicode(f"{provider_val}-{email_val}", "account")

        if norm_type == "story":
            src_key = str(in_attrs.get("$source") or "").strip()
            cid_key = str(in_attrs.get("$cluster_id") or "").strip()
            clauses: list[str] = []
            params: list[Any] = []
            if src_key:
                clauses.append("json_extract(provenance_json, '$.\"$source\"') = ?")
                params.append(src_key)
            if cid_key:
                clauses.append("json_extract(provenance_json, '$.\"$cluster_id\"') = ?")
                params.append(cid_key)
            if clauses:
                hit = tx.execute(
                    f"SELECT slug FROM entities WHERE type='story' AND deleted_at IS NULL AND ({' OR '.join(clauses)}) "
                    "ORDER BY rowid LIMIT 1",
                    params,
                ).fetchone()
                if hit is not None:
                    slug = hit[0]

        if norm_type == "document":
            item_key = str(in_attrs.get("$item_key") or "").strip()
            if item_key:
                hit = tx.execute(
                    "SELECT slug FROM entities WHERE type='document' AND deleted_at IS NULL "
                    "AND json_extract(provenance_json, '$.\"$item_key\"') = ? ORDER BY rowid LIMIT 1",
                    (item_key,),
                ).fetchone()
                if hit is not None:
                    slug = hit[0]
                else:
                    cur = tx.execute(
                        "SELECT json_extract(provenance_json, '$.\"$item_key\"') FROM entities WHERE slug=? AND deleted_at IS NULL",
                        (slug,),
                    ).fetchone()
                    existing_ikey = str(cur[0] or "").strip() if cur is not None else ""
                    if existing_ikey and existing_ikey != item_key:
                        short_suffix = hashlib.sha1(item_key.encode("utf-8")).hexdigest()[:6]
                        slug = f"{slug[:56]}-{short_suffix}"
        return slug

    def _file_owner(self, fm: dict[str, Any]) -> str:
        return str(fm.get("$id") or fm.get("slug") or "").strip() if isinstance(fm, dict) else ""

    def _store_ref_taken(self, tx: Any, rel: str, slug: str) -> bool:
        key = self._ref_key(rel)
        for other_slug, other_ref in tx.execute(
            "SELECT slug, ref FROM entities WHERE ref <> '' AND lower(ref) = lower(?)", (rel,)
        ):
            if other_slug != slug and self._ref_key(other_ref) == key:
                return True
        p = safe_brain_ref_path(self.brain_dir, rel)
        if p is None:
            return True
        if p.exists():
            fm, body = self._parse_entity_file(p)
            owner = self._file_owner(fm)
            if owner and owner != slug:
                return True
            if not fm and body:
                return True
        return False

    def _store_alloc_ref(self, tx: Any, slug: str, norm_type: str) -> str:
        """New file name: `<type dir>/<ascii_file_stem>.md`, then `-2`, `-3`, ... on collisions (§2.2)."""
        from satz_brain_store import ascii_file_stem

        subdir = ENTITY_TYPE_DIRS.get(norm_type, "Notes")
        stem = ascii_file_stem(slug, norm_type)
        for i in range(1, 200):
            cand = f"{subdir}/{stem}.md" if i == 1 else f"{subdir}/{stem}-{i}.md"
            if not self._store_ref_taken(tx, cand, slug):
                if i > 1:
                    self._diag["file_collision"] += 1
                return cand
        self._diag["file_collision"] += 1
        return f"{subdir}/{stem}-{secrets.token_hex(4)}.md"

    def _store_entity_path(self, tx: Any, slug: str, norm_type: str, old: dict[str, Any] | None) -> tuple[str, Path, str]:
        """(rel_path, abs_path, existing_body): reuses the entity's own file, never a file owned by another slug."""
        if old is not None and old.get("ref"):
            safe_p = safe_brain_ref_path(
                self.brain_dir, old["ref"], allowed_root=self._ref_root_dir, require_md=self._require_md_ref
            )
            if safe_p is not None:
                fm, body = self._parse_entity_file(safe_p)
                owner = self._file_owner(fm)
                if not owner or owner == slug:
                    rel = _safe_brain_rel_str(
                        self.brain_dir, old["ref"], allowed_root=self._ref_root_dir, require_md=self._require_md_ref
                    )
                    return rel, safe_p, body
                self._diag["foreign_file_skipped"] += 1
        rel = self._store_alloc_ref(tx, slug, norm_type)
        abs_p = safe_brain_ref_path(self.brain_dir, rel) or (self.brain_dir / rel)
        fm, body = self._parse_entity_file(abs_p) if abs_p.exists() else ({}, "")
        return rel, abs_p, body if self._file_owner(fm) in ("", slug) else ""

    def _store_write_md(self, tx: Any, slug: str, abs_path: Path, fm: dict[str, Any], body: str) -> None:
        """Atomic `.md` write inside the entity's write transaction, then records mtime/size/sha256."""
        text = f"---\n{_dump_yaml(fm)}\n---\n\n{(body or '').strip()}\n"
        _atomic_write_text(abs_path, text)
        try:
            st = abs_path.stat()
            mtime_ns, size = int(st.st_mtime_ns), int(st.st_size)
        except OSError:
            mtime_ns, size = None, None
        tx.execute(
            "UPDATE entities SET md_mtime_ns=?, md_size=?, md_sha256=? WHERE slug=?",
            (mtime_ns, size, hashlib.sha256(text.encode("utf-8")).hexdigest(), slug),
        )

    @staticmethod
    def _sensitivity_columns(text: str) -> tuple[int, str]:
        """(sensitive, reason codes) for the store columns; fails closed."""
        try:
            from satz_brain_sensitivity import detect_sensitive

            res = detect_sensitive(text or "")
            return (1 if res.sensitive else 0), ",".join(getattr(res, "reasons", []) or [])
        except Exception:
            return 1, "detector_error"

    def _store_upsert_entity(
        self,
        *,
        entity_type: str,
        name: str,
        summary: str,
        attributes: dict[str, Any] | None,
        content: str,
        relationships: Any,
        aliases: list[str] | None,
        source_url: str,
        tier: int | None,
        actor: str,
    ) -> dict[str, Any]:
        """Legacy merge rules on one store transaction (row, aliases, typed relationships, event, body head, `.md`)."""
        import satz_brain_mapping as bmap

        norm_type = (entity_type or "note").strip().lower()
        if norm_type not in ENTITY_TYPE_DIRS:
            norm_type = "note"
        clean_name = (name or "").strip() or "Untitled Entity"
        in_attrs = attributes if isinstance(attributes, dict) else {}
        store = self._store
        with self.lock, store.write() as tx:
            slug = self._store_resolve_upsert_slug(tx, norm_type, clean_name, in_attrs)
            old = self._tx_row(tx, slug)
            old_entry = bmap.row_to_registry_entry(old, self._tx_aliases(tx, slug)) if old is not None else {}
            old_rels = self._tx_rels(tx, slug) if old is not None else []
            rel_path, abs_path, existing_body = self._store_entity_path(tx, slug, norm_type, old)
            is_create = old is None
            now_ts = time.time()
            now_iso = _utc_iso_from_ts(now_ts)
            today = now_iso[:10]

            merged_aliases: list[str] = list(old_entry.get("aliases") or [])
            for a in aliases or []:
                a_str = str(a).strip()
                if a_str and a_str.lower() != clean_name.lower() and a_str not in merged_aliases:
                    merged_aliases.append(a_str)

            merged_attrs: dict[str, Any] = dict(old_entry.get("attributes") or {})
            for k, v in in_attrs.items():
                if v is not None and str(v).strip() != "":
                    merged_attrs[str(k).strip()] = v
            if source_url and "source_url" not in merged_attrs:
                merged_attrs["source_url"] = source_url

            merged_rels: dict[tuple[str, str], dict[str, Any]] = {(r["type"], r["target"]): r for r in old_rels}
            if isinstance(relationships, (dict, list)):
                new_rels, rejects = bmap.parse_legacy_relationships(relationships)
                self._diag["relationship_rejects"] += rejects
                for rel in new_rels:
                    merged_rels[(rel["type"], rel["target"])] = rel
            rel_rows = list(merged_rels.values())

            effective_summary = (summary or old_entry.get("summary") or content[:160] or clean_name).strip()
            effective_summary = re.sub(r"\s+", " ", effective_summary)[:220]
            base_tier = int(old["tier_base"]) if old is not None else None
            effective_tier = tier if tier in (1, 2) else _effective_entity_tier(
                {
                    "$type": norm_type,
                    "tier": base_tier or (1 if norm_type in TIER1_TYPES else 2),
                    "attributes": merged_attrs,
                    "updated": now_iso,
                }
            )

            # Markdown body: the same assembly rules as the legacy backend.
            body_lines: list[str] = []
            refresh_story_body = bool(
                (norm_type == "story" and actor in ("news/hourly_sync", "user/news_save") and (content or "").strip())
                or (
                    norm_type == "document"
                    and actor in ("drives/background_sync", "drives/manual_sync")
                    and (content or "").strip()
                )
            )
            if not existing_body or refresh_story_body:
                body_lines.append(f"# {clean_name}")
                body_lines.append("")
                if effective_summary:
                    body_lines.append(effective_summary)
                    body_lines.append("")
            else:
                body_lines.append(existing_body)
                body_lines.append("")
            visible_attrs = {k: v for k, v in merged_attrs.items() if not str(k).startswith("$") and k != "source_url"}
            if visible_attrs:
                attr_block = "\n".join(f"- **{k}**: {v}" for k, v in visible_attrs.items())
                if refresh_story_body or "## Attributes" not in existing_body:
                    body_lines.append("## Attributes")
                    body_lines.append(attr_block)
                    body_lines.append("")
                else:
                    for k, v in visible_attrs.items():
                        if f"**{k}**:" not in existing_body:
                            body_lines.append(f"- **{k}**: {v}")
            clean_content = (content or "").strip()
            if clean_content and (refresh_story_body or clean_content not in existing_body):
                body_lines.append(f"## Captured Context ({today})")
                if source_url:
                    body_lines.append(f"Source: `{source_url}`")
                body_lines.append(clean_content)
                body_lines.append("")
            final_body = "\n".join(body_lines).strip()

            pub_at_str = str(merged_attrs.get("published_at") or "").strip()
            sync_at_str = str(merged_attrs.get("synced_at") or "").strip()
            pub_ts_num = _parse_ts(merged_attrs.get("$published_ts")) or _parse_ts(pub_at_str)
            extras: dict[str, Any] = {"updated": now_iso}
            if pub_at_str:
                extras["published_at"] = pub_at_str
            if sync_at_str:
                extras["synced_at"] = sync_at_str
            if pub_ts_num is not None:
                extras["$published_ts"] = float(pub_ts_num)

            user_attrs, prov = bmap.split_attributes(merged_attrs)
            prov[bmap.RESERVED_REGISTRY] = extras
            prov[bmap.RESERVED_INTERNAL] = {"owner": "brain"}
            sens_text = f"{clean_name} {effective_summary} " + " ".join(str(v) for v in merged_attrs.values())
            row: dict[str, Any] = {
                "slug": slug,
                "type": norm_type,
                "name": clean_name,
                "status": "active",
                "tier_base": effective_tier,
                "pinned": 0,
                "summary": effective_summary,
                "ref": rel_path,
                "attributes_json": user_attrs,
                "provenance_json": prov,
                "public_figure": 1 if _is_truthy_flag(user_attrs.get("public_figure")) else 0,
                "private": 1 if _is_truthy_flag(user_attrs.get("private")) else 0,
                "updated_at": now_ts,
            }
            if old is None or not old.get("sensitive_override"):
                row["sensitive"], row["sensitive_reasons"] = self._sensitivity_columns(sens_text + " " + final_body[:4000])
            if is_create:
                row["created_at"] = now_ts
            store.upsert_entity_row(tx, row)
            store.set_aliases(tx, slug, [clean_name, *merged_aliases])
            store.set_relationships(tx, slug, rel_rows, source=str(actor or ""))
            store.append_event(
                tx,
                slug,
                "entity_create" if is_create else "entity_update",
                actor,
                effective_summary[:120],
                ts=now_ts,
            )
            store.set_body_head(tx, slug, final_body[: bmap.BODY_HEAD_MAX])
            full_row = self._tx_row(tx, slug) or row
            new_fm = bmap.row_to_frontmatter(full_row, [clean_name, *merged_aliases], rel_rows, self._tx_events(tx, slug))
            new_fm["tier"] = effective_tier
            self._store_write_md(tx, slug, abs_path, new_fm, final_body)
            self._store_mark_dirty(tx)
        self._store_notify_write()
        return {
            "slug": slug,
            "type": norm_type,
            "name": clean_name,
            "path": rel_path,
            "tier": effective_tier,
            "summary": effective_summary,
            "attributes": merged_attrs,
            "published_at": pub_at_str or now_iso,
            "synced_at": sync_at_str,
            "updated": now_iso,
        }

    def _unlink_ref(self, ref: str) -> None:
        if not ref:
            return
        p = safe_brain_ref_path(self.brain_dir, ref, allowed_root=self._ref_root_dir, require_md=self._require_md_ref)
        if p is not None and p.exists():
            try:
                p.unlink()
            except OSError:
                pass

    def _store_delete_slugs(self, slugs: list[str], *, delete_files: bool) -> int:
        """Hard-deletes entities (row, aliases, relationships, events, vectors); unlinks files after commit."""
        removed: list[tuple[str, str]] = []
        with self.lock:
            with self._store.write() as tx:
                for slug in dict.fromkeys(str(s or "") for s in slugs):
                    if not slug:
                        continue
                    cur = tx.execute("SELECT ref FROM entities WHERE slug=? AND deleted_at IS NULL", (slug,)).fetchone()
                    if cur is None:
                        continue
                    self._store.delete_entity(tx, slug, soft=False)
                    removed.append((slug, str(cur[0] or "")))
                if removed:
                    self._store_mark_dirty(tx)
            for slug, ref in removed:
                self._entity_emb_cache.pop(slug, None)
                if delete_files:
                    self._unlink_ref(ref)
        if removed:
            self._store_notify_write()
        return len(removed)

    def _store_delete_by_source(self, sources: set[str], entity_type: str | None) -> int:
        wanted = [str(s) for s in sources if s is not None]
        if not wanted:
            return 0
        sql = (
            "SELECT slug FROM entities WHERE deleted_at IS NULL "
            "AND coalesce(nullif(json_extract(attributes_json, '$.source_url'), ''), "
            "nullif(json_extract(provenance_json, '$.\"$source\"'), ''), '') IN ("
            + ", ".join("?" for _ in wanted)
            + ")"
        )
        params: list[Any] = list(wanted)
        if entity_type:
            sql += " AND type = ?"
            params.append(entity_type)
        slugs = [r[0] for r in self._store.query(sql, params)]
        return self._store_delete_slugs(slugs, delete_files=True) if slugs else 0

    def _store_register_note_file(
        self,
        *,
        slug: str,
        entity_type: str,
        rel_path: str,
        name: str,
        summary: str,
        attributes: dict[str, Any] | None,
        updated_iso: str | None,
        pinned: bool,
        aliases: list[str] | None,
        rebuild_index: bool = True,
    ) -> dict[str, Any]:
        """Registry-only note registration (the notes module owns the file); a non-note slug gets `note-<note_id>`.

        `rebuild_index=True` (single note saves) rewrites BRAIN.md after the write commits; bulk reconcile passes
        False and leaves it to the maintenance worker.
        """
        import satz_brain_mapping as bmap

        store = self._store
        now_iso = str(updated_iso or _utc_iso()).strip() or _utc_iso()
        norm_rel = str(rel_path or "").replace("\\", "/")
        clean_attrs = dict(attributes or {})
        clean_attrs["pinned"] = bool(pinned)
        clean_attrs["updated_at"] = now_iso
        clean_name = str(name or slug).strip() or slug
        clean_summary = re.sub(r"\s+", " ", str(summary or clean_name)).strip()[:220]
        note_type = "meeting_note" if entity_type == "meeting_note" else "note"
        clean_aliases = [str(a).strip() for a in (aliases or []) if str(a).strip()][:12]
        reg_rec: dict[str, Any] = {
            "$type": note_type,
            "$status": "active",
            "$ref": norm_rel,
            "name": clean_name,
            "tier": 2,
            "pinned": bool(pinned),
            "summary": clean_summary,
            "aliases": clean_aliases,
            "attributes": clean_attrs,
            "updated_at": now_iso,
            "updated": now_iso,
        }
        eff_tier = _effective_entity_tier(reg_rec)
        reg_rec["tier"] = eff_tier
        body = ""
        note_p = safe_brain_ref_path(self.brain_dir, norm_rel, allowed_root=self._ref_root_dir, require_md=self._require_md_ref)
        if note_p is not None and note_p.exists():
            _fm, body = self._parse_entity_file(note_p)
        with self.lock:
            with store.write() as tx:
                target = slug
                cur = tx.execute("SELECT type FROM entities WHERE slug=? AND deleted_at IS NULL", (slug,)).fetchone()
                if cur is not None and str(cur[0] or "").lower() not in self._NOTE_TYPES:
                    note_id = re.sub(r"[^A-Za-z0-9_-]+", "-", str(clean_attrs.get("note_id") or "")).strip("-")
                    target = f"note-{note_id}" if note_id else f"note-{hashlib.sha1(slug.encode('utf-8')).hexdigest()[:12]}"
                    self._diag["note_slug_conflict"] += 1
                self._entity_emb_cache.pop(target, None)
                if norm_rel:
                    # One file, one entity: a different entity pointing at this note file loses the reference.
                    for other_slug, other_ref in tx.execute(
                        "SELECT slug, ref FROM entities WHERE ref <> '' AND lower(ref) = lower(?) AND slug <> ?",
                        (norm_rel, target),
                    ).fetchall():
                        if self._ref_key(other_ref) == self._ref_key(norm_rel):
                            tx.execute("UPDATE entities SET ref='' WHERE slug=?", (other_slug,))
                            self._diag["shared_ref_split"] = self._diag.get("shared_ref_split", 0) + 1
                existed = tx.execute("SELECT 1 FROM entities WHERE slug=? AND deleted_at IS NULL", (target,)).fetchone()
                mapped = bmap.legacy_to_row(target, reg_rec, {}, body)
                row = dict(mapped["row"])
                row["provenance_json"] = dict(row.get("provenance_json") or {})
                row["provenance_json"][bmap.RESERVED_INTERNAL] = {"owner": "notes", "note_slug": slug}
                row["md_mtime_ns"] = None
                row["md_size"] = None
                row["md_sha256"] = None
                if existed is not None:
                    row.pop("created_at", None)
                elif row.get("created_at") is None:
                    row["created_at"] = time.time()
                if row.get("updated_at") is None:
                    row["updated_at"] = time.time()
                row["sensitive"], row["sensitive_reasons"] = self._sensitivity_columns(
                    f"{clean_name} {clean_summary} {body[:4000]}"
                )
                store.upsert_entity_row(tx, row)
                store.set_aliases(tx, target, mapped["aliases"])
                store.set_body_head(tx, target, mapped["body_head"])
                if existed is None:
                    store.append_event(tx, target, "note_register", "notes", clean_summary[:120])
                self._store_mark_dirty(tx)
        self._store_notify_write()
        if rebuild_index:
            self._mirrors.flush_brain_md()
        return {
            "slug": target,
            "type": note_type,
            "name": clean_name,
            "path": norm_rel,
            "tier": eff_tier,
            "summary": clean_summary,
            "pinned": bool(pinned),
            "updated": now_iso,
        }

    def _store_unregister_note(self, slug: str, *, delete_file: bool, rebuild_index: bool = True) -> bool:
        rows = self._store.query(
            "SELECT slug FROM entities WHERE slug LIKE 'note-%' AND deleted_at IS NULL "
            "AND json_extract(provenance_json, '$.\"$$internal\".note_slug') = ?",
            (slug,),
        )
        targets = [r[0] for r in rows if r[0] != slug]
        if not targets:
            targets = [slug]
        removed = self._store_delete_slugs(targets, delete_files=delete_file) > 0
        if removed and rebuild_index:
            self._mirrors.flush_brain_md()
        return removed

    def _store_resolve_key(self, key: str, *, slugify_first: bool) -> str | None:
        from satz_brain_store import slugify_unicode

        raw = (key or "").strip()
        if not raw:
            return None
        exact = [raw, slugify(raw), slugify_unicode(raw, "entity")] if slugify_first else [raw]
        got = self._store.get_entities(exact)
        for cand in exact:
            if cand in got:
                return cand
        hits = self._store.resolve_alias(raw)
        if hits:
            return hits[0]
        if not slugify_first:
            later = [slugify_unicode(raw, "entity"), slugify(raw)]
            got = self._store.get_entities(later)
            for cand in later:
                if cand in got:
                    return cand
        return None

    def _store_record(self, row: dict[str, Any], aliases: list[str], *, body_limit: int | None, now_snap: float | None = None) -> dict[str, Any]:
        import satz_brain_mapping as bmap

        entry = bmap.row_to_registry_entry(row, aliases)
        record = self._build_entity_record(row["slug"], entry, now_snap=now_snap, body_limit=body_limit)
        if body_limit is None:
            record["aliases"] = list(entry.get("aliases") or [])
            record["relationships"] = bmap.relationship_types(self._store.get_relationships(row["slug"], direction="out"))
        return record

    def _store_get_entity(self, key: str, *, body_limit: int | None, slugify_first: bool) -> dict[str, Any] | None:
        slug = self._store_resolve_key(key, slugify_first=slugify_first)
        if slug is None:
            return None
        row = self._store.get_entity(slug)
        if row is None:
            return None
        return self._store_record(row, self._store.get_aliases(slug), body_limit=body_limit)

    def _store_brain_summary(self, enc_status: dict[str, Any]) -> dict[str, Any]:
        counter = self._store.write_counter()
        with self.lock:
            if self._summary_cache is not None and self._store_summary_counter == counter:
                now_snap = time.time()
                cached = self._summary_cache
                refreshed: list[dict[str, Any]] = []
                for ent in cached.get("entities") or []:
                    ent_copy = dict(ent)
                    ent_copy["age_label"] = _format_time_tag(float(ent.get("timestamp_ts") or 0.0), now_snap)
                    refreshed.append(ent_copy)
                return {
                    "brain_dir": cached["brain_dir"],
                    "brain_md": cached["brain_md"],
                    "entity_count": cached["entity_count"],
                    "entities": refreshed,
                    "locked": False,
                    "encoder": enc_status,
                    "brain_ranking": enc_status["label"],
                }
            reg = self._load_registry()
            brain_md = self.get_cached_brain_md()
            entities_items = list((reg.get("entities") or {}).items())
            now_snap = time.time()
            upd = self._mirrors.updated_at
            sorted_items = sorted(
                entities_items,
                key=lambda kv: (_entity_event_ts(kv[1]), str(kv[1].get("updated") or ""), upd(kv[0])),
                reverse=True,
            )
            entities_out = [
                self._build_entity_record(slug, meta, now_snap=now_snap, body_limit=600)
                for slug, meta in sorted_items[:LIST_ENTITIES_LIMIT]
            ]
            payload = {
                "brain_dir": str(self.brain_dir),
                "brain_md": brain_md,
                "entity_count": len(entities_items),
                "entities": entities_out,
                "locked": False,
                "encoder": enc_status,
                "brain_ranking": enc_status["label"],
            }
            self._summary_cache = payload
            self._store_summary_counter = counter
            return payload

    def _store_time_candidates(self, cutoff: float, type_filter: set[str], now: float) -> list[dict[str, Any]]:
        """Every entity whose event time is at or after cutoff (not only the 120 most recent), newest first."""
        reg = self._load_registry()
        picked: list[tuple[float, str, dict[str, Any]]] = []
        for slug, meta in (reg.get("entities") or {}).items():
            if type_filter and str(meta.get("$type") or "").lower() not in type_filter:
                continue
            ev_ts = _entity_event_ts(meta)
            if ev_ts >= cutoff:
                picked.append((ev_ts, slug, meta))
        upd = self._mirrors.updated_at
        picked.sort(key=lambda t: (-t[0], -upd(t[1])))
        return [self._build_entity_record(slug, meta, now_snap=now, body_limit=600) for _ts, slug, meta in picked[:500]]

    def _store_search_records(
        self, query: str, limit: int, etype: str | None, seen: set[str], now: float
    ) -> list[dict[str, Any]]:
        hits = self._store.search(query, limit=max(1, limit), types=[etype] if etype else None)
        slugs = [s for s, _score in hits if s not in seen]
        if not slugs:
            return []
        rows = self._store.get_entities(slugs)
        out: list[dict[str, Any]] = []
        for slug in slugs:
            row = rows.get(slug)
            if row is not None:
                out.append(self._store_record(row, self._store.get_aliases(slug), body_limit=600, now_snap=now))
        return out

    def _store_put_proposal(self, pid: str, prop: dict[str, Any]) -> None:
        if not self.is_store_backend:
            return
        with self._store.write(count=False) as tx:
            self._store.put_proposal(tx, pid, prop)

    def _store_take_proposal(self, pid: str, status: str) -> dict[str, Any] | None:
        """Atomically moves a pending proposal to `status`; returns its payload or None."""
        with self._store.write(count=False) as tx:
            cur = tx.execute("SELECT payload_json, status FROM proposals WHERE id=?", (str(pid),)).fetchone()
            if cur is None or str(cur[1]) != "pending":
                return None
            tx.execute("UPDATE proposals SET status=? WHERE id=?", (status, str(pid)))
        try:
            payload = json.loads(cur[0])
        except (TypeError, ValueError):
            return None
        return payload if isinstance(payload, dict) else None

    def _store_pii_scrub_rules(self) -> tuple[list[re.Pattern[str]], tuple[str, ...]]:
        """Person names and account emails from the store; cached per write_counter (plan R8)."""
        counter = self._store.write_counter()
        with self.lock:
            if self._pii_counter == counter:
                return self._pii_person_res, self._pii_emails
            person_names: set[str] = set()
            emails: set[str] = set()
            rows = self._store.query(
                "SELECT slug, lower(type), attributes_json FROM entities WHERE deleted_at IS NULL "
                "AND lower(type) IN ('person', 'account')"
            )
            persons: set[str] = set()
            for slug, etype, attrs_json in rows:
                try:
                    attrs = json.loads(attrs_json or "{}")
                except ValueError:
                    attrs = {}
                attrs = attrs if isinstance(attrs, dict) else {}
                if etype == "person" and not attrs.get("public_figure"):
                    persons.add(slug)
                elif etype == "account":
                    em = str(attrs.get("email") or "").strip()
                    if em:
                        emails.add(em)
            if persons:
                for slug, alias in self._store.query(
                    "SELECT a.slug, a.alias FROM aliases a JOIN entities e ON e.slug=a.slug "
                    "WHERE e.deleted_at IS NULL AND lower(e.type)='person' ORDER BY a.rowid"
                ):
                    nm_s = str(alias or "").strip()
                    if slug in persons and len(nm_s) >= 3:
                        person_names.add(nm_s)
            sorted_names = sorted(person_names, key=len, reverse=True)
            patterns: list[re.Pattern[str]] = []
            for i in range(0, len(sorted_names), 200):
                chunk = sorted_names[i : i + 200]
                if chunk:
                    patterns.append(re.compile(r"\b(?:" + "|".join(re.escape(n) for n in chunk) + r")\b", re.IGNORECASE))
            self._pii_person_res = patterns
            self._pii_emails = tuple(sorted(emails, key=len, reverse=True))
            self._pii_counter = counter
            return self._pii_person_res, self._pii_emails

    # ------------------------------------------------------------------
    # v0.48 M2: public API added for both backends
    # ------------------------------------------------------------------

    def iter_entities(
        self,
        type: str | list[str] | None = None,
        since: float | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> Iterator[dict[str, Any]]:
        """Yields registry-shaped entries (`brain://registry/v2` entry keys plus `slug`), newest `updated` first.

        `type` filters on the entity type (one or several); `since` keeps entries updated at or after that epoch.
        Unlike `list_entities`, there is no 120 cap.
        """
        if self.locked:
            return iter(())
        types = None if type is None else ([type] if isinstance(type, str) else list(type))
        if self.is_store_backend:
            return self._store_iter_entities(types, since, limit, offset)
        return self._legacy_iter_entities(types, since, limit, offset)

    def _legacy_iter_entities(
        self, types: list[str] | None, since: float | None, limit: int | None, offset: int
    ) -> Iterator[dict[str, Any]]:
        reg = self._load_registry()
        items: list[tuple[float, str, dict[str, Any]]] = []
        want = {str(t).lower() for t in types} if types is not None else None
        for slug, meta in (reg.get("entities") or {}).items():
            if not isinstance(meta, dict):
                continue
            if want is not None and str(meta.get("$type") or "").lower() not in want:
                continue
            ts = _parse_ts(meta.get("updated")) or 0.0
            if since is not None and ts < float(since):
                continue
            items.append((ts, str(slug), meta))
        items.sort(key=lambda t: (-t[0], t[1]))
        start = max(0, int(offset or 0))
        end = None if limit is None else start + max(0, int(limit))
        for _ts, slug, meta in items[start:end]:
            yield {"slug": slug, **meta}

    def _store_iter_entities(
        self, types: list[str] | None, since: float | None, limit: int | None, offset: int
    ) -> Iterator[dict[str, Any]]:
        import satz_brain_mapping as bmap

        batch_size = 500
        done = 0
        cur_offset = max(0, int(offset or 0))
        while limit is None or done < int(limit):
            take = batch_size if limit is None else min(batch_size, int(limit) - done)
            rows = list(self._store.iter_entities(type=types, since=since, limit=take, offset=cur_offset))
            if not rows:
                return
            slugs = [r["slug"] for r in rows]
            aliases: dict[str, list[str]] = {}
            placeholders = ", ".join("?" for _ in slugs)
            for slug, norm, display in self._store.query(
                f"SELECT slug, alias_norm, alias FROM aliases WHERE slug IN ({placeholders}) ORDER BY rowid", slugs
            ):
                aliases.setdefault(slug, []).append(display or norm)
            for row in rows:
                yield {"slug": row["slug"], **bmap.row_to_registry_entry(row, aliases.get(row["slug"], []))}
            done += len(rows)
            cur_offset += len(rows)
            if len(rows) < take:
                return

    def count_entities(self, type: str | list[str] | None = None) -> int:
        """Number of entities (optionally of one or several types)."""
        if self.locked:
            return 0
        if self.is_store_backend:
            return self._store.count_entities(type=type)
        return sum(1 for _ in self._legacy_iter_entities(None if type is None else ([type] if isinstance(type, str) else list(type)), None, None, 0))

    def get_relationships(self, slug: str, direction: str = "out", type: str | None = None) -> list[dict[str, Any]]:
        """Typed relationships of an entity: out (from slug), in (pointing at slug) or both.

        Rows: {src, type, target, dst, since, until, role, metadata, direction}. `dst` is the resolved slug or None.
        """
        if direction not in ("out", "in", "both"):
            raise ValueError("invalid_direction")
        if self.locked or not slug:
            return []
        if self.is_store_backend:
            return self._store.get_relationships(slug, direction=direction, type=type)
        return self._legacy_relationships(slug, direction, type)

    def _legacy_relationships(self, slug: str, direction: str, rtype: str | None) -> list[dict[str, Any]]:
        import satz_brain_mapping as bmap

        reg = self._load_registry()
        entities = reg.get("entities") or {}
        alias_idx = reg.get("alias_index") or {}

        def resolve(target: str) -> str | None:
            if target in entities:
                return target
            return alias_idx.get(target.strip().lower())

        def rows_of(src: str, meta: dict[str, Any]) -> list[dict[str, Any]]:
            p = safe_brain_ref_path(self.brain_dir, meta.get("$ref"), allowed_root=self._ref_root_dir, require_md=self._require_md_ref) if meta.get("$ref") else None
            fm = self._parse_entity_file(p)[0] if p is not None else {}
            rels, _rej = bmap.parse_legacy_relationships(fm.get("relationships") if fm else meta.get("relationships"))
            return [
                {
                    "src": src,
                    "type": r["type"],
                    "target": r["target"],
                    "dst": resolve(r["target"]),
                    "since": r.get("since"),
                    "until": r.get("until"),
                    "role": r.get("role"),
                    "metadata": r.get("metadata") or {},
                }
                for r in rels
                if rtype is None or r["type"] == rtype
            ]

        out: list[dict[str, Any]] = []
        if direction in ("out", "both") and isinstance(entities.get(slug), dict):
            out.extend({**r, "direction": "out"} for r in rows_of(slug, entities[slug]))
        if direction in ("in", "both"):
            for src, meta in entities.items():
                if isinstance(meta, dict):
                    out.extend({**r, "direction": "in"} for r in rows_of(str(src), meta) if r["dst"] == slug)
        return out

    def get_events(self, slug: str, limit: int = 12) -> list[dict[str, Any]]:
        """Newest-first audit events of an entity: {timestamp, ts, type, actor, summary}."""
        if self.locked or not slug:
            return []
        lim = max(0, int(limit))
        if self.is_store_backend:
            return [
                {
                    "timestamp": _utc_iso_from_ts(float(ev["ts"])) if ev.get("ts") else "",
                    "ts": float(ev.get("ts") or 0.0),
                    "type": ev.get("type") or "",
                    "actor": ev.get("actor") or "",
                    "summary": ev.get("summary") or "",
                }
                for ev in self._store.get_events(slug, lim)
            ]
        meta = (self._load_registry().get("entities") or {}).get(slug)
        if not isinstance(meta, dict) or not meta.get("$ref"):
            return []
        p = safe_brain_ref_path(self.brain_dir, meta.get("$ref"), allowed_root=self._ref_root_dir, require_md=self._require_md_ref)
        fm = self._parse_entity_file(p)[0] if p is not None else {}
        out = []
        for ev in reversed(list(fm.get("$events") or [])):
            if isinstance(ev, dict):
                ts = _parse_ts(ev.get("timestamp")) or 0.0
                out.append(
                    {
                        "timestamp": str(ev.get("timestamp") or ""),
                        "ts": ts,
                        "type": str(ev.get("type") or ""),
                        "actor": str(ev.get("actor") or ""),
                        "summary": str(ev.get("summary") or ""),
                    }
                )
        return out[:lim]

    def revision_signature(self) -> str:
        """Changes whenever the Brain content changes: legacy registry mtime/size, store write_counter."""
        if self.locked:
            return "locked"
        if self.is_store_backend:
            try:
                return f"store:{self._store.write_counter()}"
            except Exception:
                return "store:closed"
        try:
            st = self.registry_path.stat()
            return f"{int(st.st_mtime_ns)}:{st.st_size}"
        except OSError:
            return "0"

    def set_entity_private(self, slug: str, private: bool, *, actor: str = "user/settings") -> dict[str, Any]:
        """Marks one entity private (or not). Private entities never reach models, connections or BRAIN.md."""
        return self._set_privacy_attr(slug, "private", bool(private), actor=actor)

    def set_sensitive_override(self, slug: str, not_sensitive: bool, *, actor: str = "user/settings") -> dict[str, Any]:
        """"Not sensitive" override: clears automatic detection for one entity (recorded as an event)."""
        out = self._set_privacy_attr(slug, "$sensitive_override", bool(not_sensitive), actor=actor)
        store = getattr(self, "_store", None)
        if out.get("ok") and getattr(self, "backend", "legacy") == "store" and store is not None:
            with store.write() as tx:
                tx.execute(
                    "UPDATE entities SET sensitive_override = ?, sensitive = CASE WHEN ? = 1 THEN 0 ELSE sensitive END WHERE slug = ?",
                    (1 if not_sensitive else 0, 1 if not_sensitive else 0, slug),
                )
        return out

    def _set_privacy_attr(self, slug: str, key: str, value: bool, *, actor: str) -> dict[str, Any]:
        if self.locked:
            raise PermissionError("unlock a profile to change your Brain")
        ent = self.get_entity(slug)
        if not ent:
            return {"ok": False, "error": "not_found"}
        self.upsert_entity(
            entity_type=str(ent.get("type") or ent.get("$type") or "note"),
            name=str(ent.get("name") or slug),
            attributes={key: value},
            actor=actor,
        )
        store = getattr(self, "_store", None)
        if getattr(self, "backend", "legacy") == "store" and store is not None:
            with store.write() as tx:
                store.append_event(tx, slug, "privacy_change", actor, "private" if key == "private" else "not_sensitive", [{"field": key, "value": value}])
                if key == "private":
                    tx.execute("UPDATE entities SET private = ? WHERE slug = ?", (1 if value else 0, slug))
        self._sensitive_cache.pop(slug, None)
        self.invalidate_summary_cache()
        return {"ok": True, "slug": slug, key.lstrip("$"): value}

    def vector_model_id(self, enc: Any = None) -> str | None:
        """Identifies the encoder for persisted vectors: `<kind>:<sha256 prefix of the checkpoint identity>`.

        The hash fallback encoder is never persisted (its vectors are not semantic), so it returns None.
        """
        enc = enc if enc is not None else self.encoder_if_ready()
        if enc is None or "hash" in type(enc).__name__.lower():
            return None
        key = str(getattr(self, "_encoder_cache_key", "") or "")
        if not key or key == "hash":
            return None
        ident = key
        try:
            ckpt = Path(key.split("::", 1)[0])
            st = ckpt.stat()
            ident = f"{key}|{st.st_size}|{int(st.st_mtime)}"
        except (OSError, ValueError):
            pass
        return f"{type(enc).__name__.lower()}:{hashlib.sha256(ident.encode('utf-8')).hexdigest()[:12]}"

    @staticmethod
    def entity_embed_text(slug: str, meta: dict[str, Any]) -> str:
        """The text embedded for one entity (shared by hot entities and the backfill)."""
        aliases_str = " ".join(str(a) for a in (meta.get("aliases") or []))
        return f"{meta.get('name') or slug} {aliases_str} {meta.get('summary') or ''}"

    def _adopt_persisted_vectors(self, enc: Any, slug_list: list[str], ent_texts: list[str]) -> int:
        """Store backend: loads persisted vectors whose text hash matches into the in-memory cache (v0.48 M5)."""
        store = getattr(self, "_store", None)
        if getattr(self, "backend", "legacy") != "store" or store is None:
            return 0
        model_id = self.vector_model_id(enc)
        if model_id is None:
            return 0
        need = [
            i for i, sl in enumerate(slug_list)
            if (c := self._entity_emb_cache.get(sl)) is None or c[0] != ent_texts[i]
        ]
        if not need:
            return 0
        got = store.get_vectors(model_id, [slug_list[i] for i in need])
        n = 0
        for i in need:
            sl = slug_list[i]
            hit = got.get(sl)
            if hit is not None and hit[0] == hashlib.sha256(ent_texts[i].encode("utf-8")).hexdigest():
                self._entity_emb_cache[sl] = (ent_texts[i], hit[1])
                n += 1
        return n

    def backfill_vectors(self, *, batch: int = 64, max_batches: int | None = None,
                         should_stop: Any = None) -> dict[str, Any]:
        """Store backend: computes missing or stale entity vectors in batches, encoding outside every lock.

        Vector writes do not bump the write counter (vectors are not content), so caches and mirrors stay valid.
        """
        store = getattr(self, "_store", None)
        if getattr(self, "backend", "legacy") != "store" or store is None or self.locked:
            return {"ok": False, "reason": "legacy_backend"}
        enc = self.encoder_if_ready()
        model_id = self.vector_model_id(enc)
        if model_id is None:
            return {"ok": False, "reason": "encoder_not_ready"}
        wanted: dict[str, str] = {}
        texts: dict[str, str] = {}
        import satz_brain_mapping as _bmap

        for row in store.iter_entities():
            slug = str(row.get("slug") or "")
            # Same registry-shaped view the chat path reads (its alias list omits the entity's own name).
            meta = _bmap.row_to_registry_entry(row, store.get_aliases(slug))
            txt = self.entity_embed_text(slug, meta)
            texts[slug] = txt
            wanted[slug] = hashlib.sha256(txt.encode("utf-8")).hexdigest()
        missing = store.missing_or_stale_vectors(model_id, wanted)
        done = 0
        batches = 0
        from satz_search import encode_texts_normalized

        for start in range(0, len(missing), max(1, batch)):
            if should_stop is not None and should_stop():
                break
            if max_batches is not None and batches >= max_batches:
                break
            chunk = missing[start : start + batch]
            vecs = encode_texts_normalized(enc, [texts[s] for s in chunk])
            if vecs is None:
                break
            with store.write(count=False) as tx:
                for s, v in zip(chunk, vecs):
                    store.put_vector(tx, s, model_id, wanted[s], v)
            done += len(chunk)
            batches += 1
        return {"ok": True, "model_id": model_id, "total": len(wanted), "missing_before": len(missing), "written": done,
                "remaining": max(0, len(missing) - done)}

    def vector_status(self) -> dict[str, int]:
        store = getattr(self, "_store", None)
        if getattr(self, "backend", "legacy") != "store" or store is None:
            return {}
        model_id = self.vector_model_id()
        total = store.count_entities()
        if model_id is None:
            return {"total": total, "ready": 0}
        rows = store.query("SELECT COUNT(*) FROM entity_vectors WHERE model_id = ?", (model_id,))
        return {"total": total, "ready": int(rows[0][0] or 0) if rows else 0}

    def run_audit(self, *, now: float | None = None) -> dict[str, Any]:
        """Store backend: relationship audit plus `quick_check`, saved to meta `last_audit_json` (counts only)."""
        store = getattr(self, "_store", None)
        if getattr(self, "backend", "legacy") != "store" or store is None or self.locked:
            return {"ok": False, "error": "legacy_backend"}
        t0 = time.perf_counter()
        counts = store.audit_relationships()
        counts["quick_check_ok"] = 1 if store.quick_check() else 0
        out = {"ok": True, "at": float(now or time.time()), "duration_ms": round((time.perf_counter() - t0) * 1000.0, 1), **counts}
        with store.write(count=False) as tx:
            store.set_meta(tx, "last_audit_json", json.dumps(out, sort_keys=True))
        return out

    def last_audit(self) -> dict[str, Any]:
        store = getattr(self, "_store", None)
        if store is None:
            return {}
        try:
            return json.loads(store.get_meta("last_audit_json") or "{}")
        except (TypeError, ValueError):
            return {}

    def diagnostics(self) -> dict[str, Any]:
        """Counts and states only (never names, slugs, paths or text)."""
        out: dict[str, Any] = {
            "backend": self.backend,
            "locked": self.locked,
            "backend_fallback": self.backend_fallback_code,
            "last_error_code": self._last_error_code,
            "encoder": encoder_state().get("state"),
            "sensitive_withheld": int(self.sensitive_withheld_count),
            "counters": dict(self._diag),
        }
        if self.locked:
            return out
        if not self.is_store_backend:
            try:
                out["entities"] = len(self._load_registry().get("entities") or {})
            except Exception:
                out["entities"] = None
            return out
        try:
            store_diag = self._store.diagnostics()
            out["store"] = {k: v for k, v in store_diag.items() if isinstance(v, (int, float, bool, str)) or v is None}
            now = time.time()

            def age(key: str) -> float | None:
                raw = self._store.get_meta(key)
                try:
                    return round(max(0.0, now - float(raw)), 1) if raw else None
                except (TypeError, ValueError):
                    return None

            out["mirrors"] = {
                "registry_dirty_age_s": age("mirror_dirty_since"),
                "brain_md_dirty_age_s": age("brain_md_dirty_since"),
                "last_flush_age_s": age("mirror_last_flush_at"),
            }
            worker = self._store.existing_worker()
            out["maintenance"] = worker.status() if worker is not None else {"running": False}
        except Exception as exc:
            out["store_error"] = type(exc).__name__
        return out

    def flush_mirrors(self, *, sync: bool = True, kinds: list[str] | tuple[str, ...] | None = None) -> dict[str, Any]:
        """Regenerates BRAIN.md and the registry.yaml mirror now (sync) or wakes the maintenance worker.

        The runtime calls this on lock, profile switch and startup. Legacy backend: nothing to flush.
        """
        if self.locked or not self.is_store_backend:
            return {"backend": self.backend, "flushed": []}
        wanted = list(kinds) if kinds else ["brain_md", "registry"]
        worker = self._store.maintenance_worker(self._mirrors.flush)
        if not sync:
            worker.notify_write()
            return {"backend": "store", "flushed": [], "scheduled": wanted}
        worker.flush(wanted)
        return {"backend": "store", "flushed": wanted}

    @contextlib.contextmanager
    def foreground(self) -> Iterator[None]:
        """Marks a foreground request; the maintenance worker yields while any is open."""
        if self.is_store_backend:
            with self._store.foreground():
                yield
        else:
            yield

    # ------------------------------------------------------------------
    # v0.48 M2: external edits and downgrade detection (plan v2 §2.2)
    # ------------------------------------------------------------------

    _SCAN_SKIP_PREFIXES = ("Notes/versions/", "Notes/assets/")

    @classmethod
    def _scan_skipped(cls, rel_posix: str) -> bool:
        if rel_posix.startswith(cls._SCAN_SKIP_PREFIXES):
            return True
        parts = rel_posix.split("/")
        if any(p.startswith(".backup-0.48-") or p == ".trash" or (p.startswith(".") and p not in (".", "..")) for p in parts[:-1]):
            return True
        leaf = parts[-1]
        return (
            leaf.endswith(".tmp")
            or leaf == ".DS_Store"
            or leaf.startswith("brain_graph.sqlite")
            or leaf == ".migrate.lock"
            or leaf.startswith(".")
            or not leaf.lower().endswith(".md")
        )

    @staticmethod
    def _entry_fingerprint(entry: dict[str, Any]) -> str:
        return json.dumps(entry, sort_keys=True, ensure_ascii=False, default=str)

    def _store_record_registry_baseline(self, sha: str, stat_sig: str) -> None:
        with self._store.write(count=False) as tx:
            self._store.set_meta(tx, "mirror_registry_sha256", sha)
            self._store.set_meta(tx, "mirror_registry_stat", stat_sig)

    def _store_sync_external_registry(self, *, force_hash: bool) -> dict[str, int]:
        """Downgrade detection: when registry.yaml differs from the last mirror we wrote, re-import entries that
        changed there (newer `updated` wins) with `external_edit` events. Cheap stat check unless force_hash."""
        counts = {"registry_reimported": 0, "registry_deleted": 0}
        store = self._store
        path = self.registry_path
        try:
            st = path.stat()
        except OSError:
            return counts
        stat_sig = f"{int(st.st_mtime_ns)}:{int(st.st_size)}"
        if not force_hash and store.get_meta("mirror_registry_stat") == stat_sig:
            return counts
        try:
            raw = path.read_bytes()
        except OSError:
            return counts
        sha = hashlib.sha256(raw).hexdigest()
        base_sha = store.get_meta("mirror_registry_sha256")
        if base_sha == sha:
            if store.get_meta("mirror_registry_stat") != stat_sig:
                self._store_record_registry_baseline(sha, stat_sig)
            return counts
        reg = _load_yaml(raw.decode("utf-8", errors="replace"))
        entities = reg.get("entities") if isinstance(reg.get("entities"), dict) else {}
        if entities:
            counts = self._store_import_registry_entries(entities, baseline_present=bool(base_sha))
        self._store_record_registry_baseline(sha, stat_sig)
        return counts

    def _store_import_registry_entries(self, entities: dict[str, Any], *, baseline_present: bool) -> dict[str, int]:
        import satz_brain_mapping as bmap

        store = self._store
        snap = store.load_all()
        current = {row["slug"]: row for row in snap["entities"]}
        aliases = snap["aliases"]
        try:
            last_flush = float(store.get_meta("mirror_last_flush_at") or 0.0)
        except (TypeError, ValueError):
            last_flush = 0.0
        imported = 0
        deleted: list[tuple[str, str]] = []
        with self.lock:
            with store.write() as tx:
                for raw_slug, entry in entities.items():
                    slug = str(raw_slug or "").strip()
                    if not slug or not isinstance(entry, dict):
                        continue
                    cur = current.get(slug)
                    if cur is not None:
                        cur_entry = bmap.row_to_registry_entry(cur, aliases.get(slug, []))
                        if self._entry_fingerprint(cur_entry) == self._entry_fingerprint(entry):
                            continue
                        inc_ts = _parse_ts(entry.get("updated")) or 0.0
                        if int(inc_ts) <= int(float(cur.get("updated_at") or 0.0)):
                            continue
                    if self._store_import_one(tx, slug, entry, actor="external/registry", existing=cur is not None):
                        imported += 1
                if baseline_present and last_flush > 0:
                    for slug, row in current.items():
                        if slug in entities:
                            continue
                        if float(row.get("updated_at") or 0.0) <= last_flush:
                            store.delete_entity(tx, slug, soft=False)
                            deleted.append((slug, str(row.get("ref") or "")))
                if imported or deleted:
                    self._store_mark_dirty(tx)
        for slug, _ref in deleted:
            self._entity_emb_cache.pop(slug, None)
        if imported or deleted:
            self._store_notify_write()
        return {"registry_reimported": imported, "registry_deleted": len(deleted)}

    def _store_import_one(
        self,
        tx: Any,
        slug: str,
        entry: dict[str, Any],
        *,
        actor: str,
        existing: bool,
        fm: dict[str, Any] | None = None,
        body: str | None = None,
        file_path: Path | None = None,
    ) -> bool:
        """Imports one legacy entry (+ its `.md`) into the store inside tx, with an `external_edit` event."""
        import satz_brain_mapping as bmap

        ref = str(entry.get("$ref") or "")
        p = file_path
        if p is None and ref:
            p = safe_brain_ref_path(self.brain_dir, ref, allowed_root=self._ref_root_dir, require_md=self._require_md_ref)
        if fm is None or body is None:
            fm, body = self._parse_entity_file(p) if p is not None and p.exists() else ({}, "")
        mapped = bmap.legacy_to_row(slug, entry, fm, body)
        row = dict(mapped["row"])
        owner_notes = bool(str((fm or {}).get("note_id") or "").strip()) or (
            str(row.get("type") or "").lower() in self._NOTE_TYPES and "note_id" in (row.get("attributes_json") or {})
        )
        row["provenance_json"] = dict(row.get("provenance_json") or {})
        row["provenance_json"][bmap.RESERVED_INTERNAL] = {"owner": "notes" if owner_notes else "brain"}
        if row.get("ref") and p is None:
            # Same containment rule as the legacy registry load: an unsafe $ref is dropped and flagged.
            row["ref"] = ""
            extras = dict(row["provenance_json"].get(bmap.RESERVED_REGISTRY) or {})
            extras["$invalid_ref"] = True
            row["provenance_json"][bmap.RESERVED_REGISTRY] = extras
        if row.get("ref"):
            for other_slug, other_ref in tx.execute(
                "SELECT slug, ref FROM entities WHERE ref <> '' AND lower(ref) = lower(?) AND slug <> ?", (row["ref"], slug)
            ).fetchall():
                if self._ref_key(other_ref) == self._ref_key(row["ref"]):
                    row["ref"] = ""
                    self._diag["shared_ref_split"] = self._diag.get("shared_ref_split", 0) + 1
                    break
        if existing:
            row.pop("created_at", None)
        else:
            row.setdefault("created_at", time.time())
        if row.get("updated_at") is None:
            row["updated_at"] = time.time()
        md_stats: tuple[Any, Any, Any] = (None, None, None)
        if not owner_notes and p is not None and row.get("ref"):
            try:
                data = p.read_bytes()
                st = p.stat()
                md_stats = (int(st.st_mtime_ns), int(st.st_size), hashlib.sha256(data).hexdigest())
            except OSError:
                pass
        row["md_mtime_ns"], row["md_size"], row["md_sha256"] = md_stats
        row["sensitive"], row["sensitive_reasons"] = self._sensitivity_columns(
            f"{row.get('name') or ''} {row.get('summary') or ''} "
            + json.dumps(row.get("attributes_json") or {}, ensure_ascii=False, default=str)
            + " "
            + str(mapped.get("body_head") or "")[:4000]
        )
        self._store.upsert_entity_row(tx, row)
        self._store.set_aliases(tx, slug, mapped["aliases"])
        self._store.set_relationships(tx, slug, mapped["relationships"], source="external_edit")
        self._store.set_body_head(tx, slug, mapped["body_head"])
        self._store.append_event(tx, slug, "external_edit", actor, str(row.get("summary") or "")[:120])
        self._diag["relationship_rejects"] += int(mapped.get("rejects") or 0)
        self._entity_emb_cache.pop(slug, None)
        return True

    def scan_external_edits(self) -> dict[str, int]:
        """Unlock-time scan (store backend): imports `.md` files changed outside Satz, recreates missing files,
        imports new entity files, and re-imports registry.yaml changes made by another app. Returns counts."""
        counts = {
            "checked": 0,
            "unchanged": 0,
            "imported": 0,
            "recreated": 0,
            "new_imported": 0,
            "skipped": 0,
            "errors": 0,
            "registry_reimported": 0,
            "registry_deleted": 0,
        }
        if self.locked or not self.is_store_backend:
            return counts
        import satz_brain_mapping as bmap

        store = self._store
        try:
            counts.update(self._store_sync_external_registry(force_hash=True))
        except Exception:
            counts["errors"] += 1
        snap = store.load_all(include_relationships=True)
        known_refs: set[str] = set()
        changed_any = False
        with self.lock:
            for row in snap["entities"]:
                ref = str(row.get("ref") or "")
                if ref:
                    known_refs.add(self._ref_key(ref))
                if not ref or row.get("md_mtime_ns") is None:
                    continue
                slug = row["slug"]
                if bmap.internal_meta(row).get("owner") == "notes":
                    continue
                p = safe_brain_ref_path(self.brain_dir, ref, allowed_root=self._ref_root_dir, require_md=self._require_md_ref)
                if p is None:
                    counts["skipped"] += 1
                    continue
                counts["checked"] += 1
                try:
                    if not p.exists():
                        aliases = snap["aliases"].get(slug, [])
                        rels = snap["relationships"].get(slug, [])
                        fm = bmap.row_to_frontmatter(row, aliases, rels, store.get_events(slug, 12))
                        with store.write(count=False) as tx:
                            self._store_write_md(tx, slug, p, fm, store.get_body_head(slug) or f"# {row.get('name') or slug}")
                        counts["recreated"] += 1
                        continue
                    st = p.stat()
                    if int(st.st_mtime_ns) == int(row.get("md_mtime_ns") or -1) and int(st.st_size) == int(row.get("md_size") or -1):
                        counts["unchanged"] += 1
                        continue
                    data = p.read_bytes()
                    sha = hashlib.sha256(data).hexdigest()
                    if sha == row.get("md_sha256"):
                        with store.write(count=False) as tx:
                            tx.execute(
                                "UPDATE entities SET md_mtime_ns=?, md_size=? WHERE slug=?",
                                (int(st.st_mtime_ns), int(st.st_size), slug),
                            )
                        counts["unchanged"] += 1
                        continue
                    fm, body = self._parse_entity_file(p)
                    if not fm or str(fm.get("note_id") or "").strip():
                        counts["skipped"] += 1
                        continue
                    owner = self._file_owner(fm)
                    if owner and owner != slug:
                        counts["skipped"] += 1
                        continue
                    with store.write() as tx:
                        self._store_apply_file_edit(tx, row, snap, fm, body, p, st)
                        self._store_mark_dirty(tx)
                    changed_any = True
                    counts["imported"] += 1
                except Exception:
                    counts["errors"] += 1
            # New entity files in entity type folders.
            folders = sorted(set(ENTITY_TYPE_DIRS.values()))
            dir_types = {d: t for t, d in ENTITY_TYPE_DIRS.items() if t not in ("address", "fact")}
            seen_files: set[str] = set()
            # v0.48: Markdown files that already existed when the store was created (for example files of entities
            # deleted in the legacy Brain) were not part of the Brain; only files written after that are imported.
            try:
                new_file_baseline = float(store.get_meta("scan_new_file_baseline") or store.get_meta("migrated_at") or 0.0)
            except (TypeError, ValueError):
                new_file_baseline = 0.0
            for folder in folders:
                base = self.brain_dir / folder
                if not base.is_dir():
                    continue
                for p in base.rglob("*.md"):
                    try:
                        rel = p.relative_to(self.brain_dir).as_posix()
                    except ValueError:
                        continue
                    key = self._ref_key(rel)
                    if key in seen_files or key in known_refs:
                        continue
                    seen_files.add(key)
                    if self._scan_skipped(rel):
                        counts["skipped"] += 1
                        continue
                    try:
                        fm, body = self._parse_entity_file(p)
                        if not fm or str(fm.get("note_id") or "").strip():
                            counts["skipped"] += 1
                            continue
                        rd = bmap.frontmatter_reader(fm)
                        name = rd["name"]
                        if not name:
                            counts["skipped"] += 1
                            continue
                        etype = rd["type"] or dir_types.get(rel.rsplit("/", 1)[0], "note")
                        if etype not in ENTITY_TYPE_DIRS:
                            etype = "note"
                        from satz_brain_store import slugify_unicode

                        slug = rd["slug"] or slugify_unicode(name, etype)
                        if store.get_entity(slug) is not None:
                            counts["skipped"] += 1
                            continue
                        st = p.stat()
                        if new_file_baseline and st.st_mtime <= new_file_baseline:
                            counts["orphan_ignored"] = counts.get("orphan_ignored", 0) + 1
                            continue
                        entry = {
                            "$type": etype,
                            "$status": rd["status"] or "active",
                            "$ref": rel,
                            "name": name,
                            "tier": rd["tier"],
                            "summary": rd["summary"],
                            "aliases": rd["aliases"],
                            "attributes": rd["attributes"],
                            "updated": _utc_iso_from_ts(st.st_mtime),
                        }
                        with store.write() as tx:
                            self._store_import_one(
                                tx, slug, entry, actor="external/file", existing=False, fm=fm, body=body, file_path=p
                            )
                            self._store_mark_dirty(tx)
                        known_refs.add(key)
                        changed_any = True
                        counts["new_imported"] += 1
                    except Exception:
                        counts["errors"] += 1
        if changed_any:
            self._store_notify_write()
        return counts

    def _store_apply_file_edit(
        self,
        tx: Any,
        row: dict[str, Any],
        snap: dict[str, Any],
        fm: dict[str, Any],
        body: str,
        p: Path,
        st: os.stat_result,
    ) -> None:
        """Imports name, summary, aliases, attributes, relationships and body head from an edited `.md`."""
        import satz_brain_mapping as bmap

        slug = row["slug"]
        entry = bmap.row_to_registry_entry(row, snap["aliases"].get(slug, []))
        previous = {
            "type": entry["$type"],
            "status": entry["$status"],
            "aliases": list(entry["aliases"]),
            "tags": list(row.get("tags_json") or []),
            "relationships": [
                {k: v for k, v in r.items() if k in ("type", "target", "since", "until", "role") and v not in (None, "")}
                for r in snap["relationships"].get(slug, [])
            ],
        }
        rd = bmap.frontmatter_reader(fm, previous=previous)
        name = rd["name"] or entry["name"]
        attrs = rd["attributes"] if isinstance(fm.get("attributes"), dict) else entry["attributes"]
        user_attrs, prov = bmap.split_attributes(attrs)
        extras = bmap.registry_extras(row)
        extras["updated"] = _utc_iso_from_ts(st.st_mtime)
        prov[bmap.RESERVED_REGISTRY] = extras
        prov[bmap.RESERVED_INTERNAL] = bmap.internal_meta(row) or {"owner": "brain"}
        update = {
            "slug": slug,
            "name": name,
            "summary": rd["summary"] if "summary" in fm else entry["summary"],
            "attributes_json": user_attrs,
            "provenance_json": prov,
            "updated_at": float(st.st_mtime),
            "md_mtime_ns": int(st.st_mtime_ns),
            "md_size": int(st.st_size),
            "md_sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
            "public_figure": 1 if _is_truthy_flag(user_attrs.get("public_figure")) else 0,
        }
        if not row.get("sensitive_override"):
            update["sensitive"], update["sensitive_reasons"] = self._sensitivity_columns(
                f"{name} {update['summary']} " + " ".join(str(v) for v in attrs.values()) + " " + (body or "")[:4000]
            )
        self._store.upsert_entity_row(tx, update)
        self._store.set_aliases(tx, slug, [name, *rd["aliases"]])
        self._store.set_relationships(tx, slug, rd["relationships"], source="external_edit")
        self._store.set_body_head(tx, slug, (body or "")[: bmap.BODY_HEAD_MAX])
        self._store.append_event(tx, slug, "external_edit", "external/file", str(update["summary"])[:120])
        self._diag["relationship_rejects"] += int(rd.get("rejects") or 0)
        self._entity_emb_cache.pop(slug, None)
