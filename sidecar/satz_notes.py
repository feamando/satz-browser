"""
Profile-scoped Voice Notes & Meeting Notes Manager for Satz Browser.

Canonical storage:
- Markdown files inside `<profile>/brain/Notes/*.md` and `<profile>/brain/Notes/Meetings/*.md`
- Tier 1/2 promotion metadata in `<profile>/brain/registry.yaml` and `BRAIN.md`
- Fast metadata & FTS5 search index in `<profile>/planck_store.sqlite`
  (`satz_notes_meta` and `satz_notes_fts`)
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from satz_search import (
    analyze_search_query,
    cosine_top_k,
    encode_texts_normalized,
    encode_vec_i8,
    fuse_hybrid_candidates,
    score_lexical_idf,
)

_SLUG_CLEAN_RE = re.compile(r"[^a-z0-9]+")
_ACTION_ITEM_LINE_RE = re.compile(r"^\s*[-*]\s+\[( |x|X)\]\s*(.+?)\s*$")
_PLAIN_BULLET_RE = re.compile(r"^\s*[-*]\s+(.+?)\s*$")
_SPEAKER_SEG_RE = re.compile(
    r"^\s*[-*]\s+\*\*\[(\d{1,4}:\d{2}(?::\d{2})?)\s*(?:\u00b7|\||-)\s*([^\]]+?)\]\*\*\s*(.*)$"
)
_FTS_TOKEN_RE = re.compile(r"[0-9A-Za-zÀ-ÖØ-öø-ÿ_]{2,}")

VALID_NOTE_MODES = ("meeting", "thought", "manual")


def _utc_iso(ts: float | None = None) -> str:
    val = float(ts if ts is not None else time.time())
    return datetime.fromtimestamp(val, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _utc_date(ts: float | None = None) -> str:
    val = float(ts if ts is not None else time.time())
    return datetime.fromtimestamp(val, tz=timezone.utc).strftime("%Y-%m-%d")


def _parse_ts_value(val: Any) -> float | None:
    if isinstance(val, (int, float)):
        num = float(val)
        return num if math.isfinite(num) and num > 0 else None
    raw = str(val or "").strip()
    if not raw:
        return None
    if re.fullmatch(r"\d+(?:\.\d+)?", raw):
        num = float(raw)
        return num if num > 0 else None
    try:
        iso_s = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
        dt = datetime.fromisoformat(iso_s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return None


def _slugify(text: str, fallback: str = "note") -> str:
    cleaned = _SLUG_CLEAN_RE.sub("-", str(text or "").strip().lower()).strip("-")
    if not cleaned:
        cleaned = fallback
    return cleaned[:64].strip("-") or fallback


def format_ts_label(secs: float) -> str:
    total = max(0, int(round(float(secs or 0.0))))
    hours, rem = divmod(total, 3600)
    mins, s = divmod(rem, 60)
    if hours > 0:
        return f"{hours:d}:{mins:02d}:{s:02d}"
    return f"{mins:02d}:{s:02d}"


def parse_ts_label(label: str) -> float:
    parts = [p.strip() for p in str(label or "").split(":") if p.strip()]
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return 0.0
    if len(nums) == 2:
        return float(max(0, nums[0] * 60 + nums[1]))
    if len(nums) == 3:
        return float(max(0, nums[0] * 3600 + nums[1] * 60 + nums[2]))
    return 0.0


def normalize_action_items(items: list[Any] | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in items or []:
        if isinstance(item, dict):
            text = str(item.get("text") or item.get("title") or "").strip()
            done = bool(item.get("done", False))
            owner = str(item.get("owner") or "").strip()
        else:
            raw = str(item or "").strip()
            m = _ACTION_ITEM_LINE_RE.match(raw)
            if m:
                done = m.group(1).lower() == "x"
                text = m.group(2).strip()
            else:
                text = re.sub(r"^[-*]\s+", "", raw).strip()
                done = False
            owner = ""
        if not text:
            continue
        key = text.lower()
        if key in seen:
            continue
        seen.add(key)
        rec: dict[str, Any] = {"text": text, "done": done}
        if owner:
            rec["owner"] = owner
        out.append(rec)
    return out


def normalize_transcript_segments(segments: list[Any] | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for seg in segments or []:
        if isinstance(seg, dict):
            text = re.sub(r"\s+", " ", str(seg.get("text") or "")).strip()
            if not text:
                continue
            ts_val = float(seg.get("ts_secs") if seg.get("ts_secs") is not None else seg.get("start_secs") or 0.0)
            speaker = str(seg.get("speaker") or seg.get("channel_label") or "You").strip() or "You"
            ts_label = str(seg.get("ts_label") or "").strip() or format_ts_label(ts_val)
            out.append(
                {
                    "ts_secs": round(max(0.0, ts_val), 2),
                    "ts_label": ts_label,
                    "speaker": speaker[:40],
                    "text": text,
                }
            )
        else:
            raw = str(seg or "").strip()
            if not raw:
                continue
            m = _SPEAKER_SEG_RE.match(raw)
            if m:
                ts_label = m.group(1).strip()
                out.append(
                    {
                        "ts_secs": parse_ts_label(ts_label),
                        "ts_label": ts_label,
                        "speaker": m.group(2).strip()[:40] or "You",
                        "text": m.group(3).strip(),
                    }
                )
            else:
                out.append(
                    {
                        "ts_secs": 0.0,
                        "ts_label": "00:00",
                        "speaker": "Speaker",
                        "text": raw,
                    }
                )
    return out


def _parse_frontmatter_and_body(raw_text: str) -> tuple[dict[str, Any], str]:
    text = str(raw_text or "")
    if text.startswith("---\n") or text.startswith("---\r\n"):
        lines = text.splitlines()
        end_idx = None
        for idx in range(1, len(lines)):
            if lines[idx].strip() == "---":
                end_idx = idx
                break
        if end_idx is not None:
            fm_raw = "\n".join(lines[1:end_idx])
            body = "\n".join(lines[end_idx + 1 :]).lstrip("\r\n")
            try:
                loaded = yaml.safe_load(fm_raw)
                fm = loaded if isinstance(loaded, dict) else {}
                return fm, body
            except Exception:
                return {}, body
    return {}, text


def parse_note_markdown(raw_text: str, *, fallback_title: str = "Untitled Note") -> dict[str, Any]:
    fm, body = _parse_frontmatter_and_body(raw_text)
    attrs = fm.get("attributes") if isinstance(fm.get("attributes"), dict) else {}

    title = str(fm.get("name") or fm.get("title") or "").strip()
    lines = body.splitlines()

    section_name = ""
    heading_title = ""
    preamble_lines: list[str] = []
    sec_lines: dict[str, list[str]] = {
        "summary": [],
        "action_items": [],
        "notes": [],
        "transcript": [],
    }
    extra_lines: list[str] = []

    for line in lines:
        stripped = line.strip()
        if not section_name and not heading_title and stripped.startswith("# "):
            heading_title = stripped[2:].strip()
            continue
        if stripped.startswith("## "):
            sec_key = stripped[3:].strip().lower()
            if sec_key in ("summary",):
                section_name = "summary"
            elif sec_key in ("action items", "actions", "tasks"):
                section_name = "action_items"
            elif sec_key in ("notes", "body"):
                section_name = "notes"
            elif sec_key in ("transcript",):
                section_name = "transcript"
            else:
                section_name = f"other:{stripped}"
                extra_lines.append(line)
            continue

        if section_name in sec_lines:
            sec_lines[section_name].append(line)
        elif section_name.startswith("other:"):
            extra_lines.append(line)
        else:
            preamble_lines.append(line)

    resolved_title = title or heading_title or fallback_title
    summary_body = "\n".join(sec_lines["summary"]).strip() or str(fm.get("summary") or "").strip()

    action_items: list[dict[str, Any]] = []
    for raw_line in sec_lines["action_items"]:
        st = raw_line.strip()
        if not st:
            continue
        m_chk = _ACTION_ITEM_LINE_RE.match(st)
        if m_chk:
            action_items.append({"text": m_chk.group(2).strip(), "done": m_chk.group(1).lower() == "x"})
        else:
            m_b = _PLAIN_BULLET_RE.match(st)
            if m_b:
                action_items.append({"text": m_b.group(1).strip(), "done": False})
            else:
                action_items.append({"text": st, "done": False})
    action_items = normalize_action_items(action_items)

    notes_parts = [p for p in ["\n".join(sec_lines["notes"]).strip(), "\n".join(preamble_lines).strip(), "\n".join(extra_lines).strip()] if p]
    notes_body = "\n\n".join(notes_parts).strip()

    transcript: list[dict[str, Any]] = []
    for raw_line in sec_lines["transcript"]:
        st = raw_line.strip()
        if not st:
            continue
        m_seg = _SPEAKER_SEG_RE.match(st)
        if m_seg:
            ts_lbl = m_seg.group(1).strip()
            transcript.append(
                {
                    "ts_secs": parse_ts_label(ts_lbl),
                    "ts_label": ts_lbl,
                    "speaker": m_seg.group(2).strip() or "Speaker",
                    "text": m_seg.group(3).strip(),
                }
            )
        else:
            transcript.append(
                {
                    "ts_secs": 0.0,
                    "ts_label": "00:00",
                    "speaker": "Speaker",
                    "text": re.sub(r"^[-*]\s+", "", st),
                }
            )

    raw_mode = str(fm.get("mode") or attrs.get("mode") or "").strip().lower()
    raw_type = str(fm.get("type") or "").strip().lower()
    if raw_mode not in VALID_NOTE_MODES:
        if raw_type == "meeting_note":
            raw_mode = "meeting"
        elif transcript:
            raw_mode = "thought"
        else:
            raw_mode = "manual"

    created_ts = (
        _parse_ts_value(fm.get("created_at"))
        or _parse_ts_value(fm.get("created"))
        or _parse_ts_value(fm.get("updated_at"))
        or time.time()
    )
    updated_ts = (
        _parse_ts_value(fm.get("updated_at"))
        or _parse_ts_value(attrs.get("updated_at"))
        or _parse_ts_value(fm.get("$updated"))
        or _parse_ts_value(fm.get("updated"))
        or created_ts
    )
    pinned = bool(fm.get("pinned") or attrs.get("pinned") or False)
    try:
        duration_secs = float(fm.get("duration_secs") if fm.get("duration_secs") is not None else attrs.get("duration_secs") or 0.0)
    except (TypeError, ValueError):
        duration_secs = 0.0

    return {
        "frontmatter": fm,
        "entity_type": "meeting_note" if raw_mode == "meeting" else "note",
        "mode": raw_mode,
        "note_id": str(fm.get("note_id") or "").strip(),
        "slug": str(fm.get("slug") or "").strip(),
        "title": resolved_title,
        "summary": summary_body,
        "action_items": action_items,
        "notes_body": notes_body,
        "transcript": transcript,
        "source_url": str(fm.get("source_url") or attrs.get("source_url") or "").strip(),
        "source_title": str(fm.get("source_title") or attrs.get("source_title") or "").strip(),
        "conversation_id": str(fm.get("conversation_id") or attrs.get("conversation_id") or "").strip(),
        "duration_secs": max(0.0, duration_secs),
        "pinned": pinned,
        "created_at": created_ts,
        "updated_at": updated_ts,
    }


def render_note_markdown(note: dict[str, Any]) -> str:
    mode = str(note.get("mode") or "manual").strip().lower()
    if mode not in VALID_NOTE_MODES:
        mode = "manual"
    entity_type = "meeting_note" if mode == "meeting" else "note"
    title = str(note.get("title") or "Untitled Note").strip() or "Untitled Note"
    slug = str(note.get("slug") or _slugify(title)).strip()
    note_id = str(note.get("note_id") or "").strip()
    summary = str(note.get("summary") or "").strip()
    action_items = normalize_action_items(note.get("action_items"))
    notes_body = str(note.get("notes_body") or "").strip()
    transcript = normalize_transcript_segments(note.get("transcript"))
    source_url = str(note.get("source_url") or "").strip()
    source_title = str(note.get("source_title") or "").strip()
    conversation_id = str(note.get("conversation_id") or "").strip()
    duration_secs = round(max(0.0, float(note.get("duration_secs") or 0.0)), 2)
    pinned = bool(note.get("pinned", False))
    created_ts = float(note.get("created_at") or time.time())
    updated_ts = float(note.get("updated_at") or created_ts)
    created_iso = _utc_iso(created_ts)
    updated_iso = _utc_iso(updated_ts)
    tier = 1 if (pinned or (time.time() - updated_ts) <= 7.0 * 86400.0) else 2

    attrs: dict[str, Any] = {
        "mode": mode,
        "duration_secs": duration_secs,
        "pinned": pinned,
        "updated_at": updated_iso,
    }
    if note_id:
        attrs["note_id"] = note_id
    if source_url:
        attrs["source_url"] = source_url
    if source_title:
        attrs["source_title"] = source_title
    if conversation_id:
        attrs["conversation_id"] = conversation_id

    fm: dict[str, Any] = {
        "type": entity_type,
        "note_id": note_id,
        "name": title,
        "slug": slug,
        "mode": mode,
        "tier": tier,
        "pinned": pinned,
        "status": "active",
        "summary": re.sub(r"\s+", " ", summary).strip()[:220],
        "duration_secs": duration_secs,
        "source_url": source_url,
        "source_title": source_title,
        "conversation_id": conversation_id,
        "attributes": attrs,
        "created_at": created_iso,
        "updated_at": updated_iso,
        "created": _utc_date(created_ts),
        "updated": _utc_date(updated_ts),
    }

    fm_yaml = yaml.safe_dump(fm, sort_keys=False, allow_unicode=True, default_flow_style=False).strip()

    lines: list[str] = [
        "---",
        fm_yaml,
        "---",
        "",
        f"# {title}",
        "",
        "## Summary",
        summary if summary else "",
        "",
        "## Action Items",
    ]
    if action_items:
        for ai in action_items:
            mark = "x" if ai.get("done") else " "
            lines.append(f"- [{mark}] {ai['text']}")
    lines.extend(["", "## Notes", notes_body if notes_body else "", "", "## Transcript"])
    if transcript:
        for seg in transcript:
            ts_lbl = str(seg.get("ts_label") or format_ts_label(float(seg.get("ts_secs") or 0.0)))
            spk = str(seg.get("speaker") or "You").strip() or "You"
            txt = str(seg.get("text") or "").strip()
            if txt:
                lines.append(f"- **[{ts_lbl} \u00b7 {spk}]** {txt}")
    lines.append("")
    return "\n".join(lines)


def init_notes_tables(db_conn: sqlite3.Connection) -> None:
    """Initializes profile-scoped Notes SQLite metadata and FTS5 tables."""
    db_conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS satz_notes_meta (
            note_id TEXT PRIMARY KEY,
            slug TEXT UNIQUE NOT NULL,
            entity_type TEXT NOT NULL DEFAULT 'note',
            mode TEXT NOT NULL DEFAULT 'manual',
            title TEXT NOT NULL,
            md_rel_path TEXT NOT NULL,
            summary TEXT DEFAULT '',
            action_items_json TEXT DEFAULT '[]',
            source_url TEXT DEFAULT '',
            source_title TEXT DEFAULT '',
            conversation_id TEXT DEFAULT '',
            duration_secs REAL DEFAULT 0.0,
            word_count INTEGER DEFAULT 0,
            pinned INTEGER NOT NULL DEFAULT 0,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_satz_notes_updated ON satz_notes_meta(updated_at DESC);
        CREATE INDEX IF NOT EXISTS idx_satz_notes_mode ON satz_notes_meta(mode, updated_at DESC);

        CREATE VIRTUAL TABLE IF NOT EXISTS satz_notes_fts USING fts5(
            note_id UNINDEXED,
            title,
            summary,
            action_items,
            notes_body,
            transcript_body
        );
        """
    )
    db_conn.commit()


def _transcript_plain_text(segments: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for seg in segments:
        txt = str(seg.get("text") or "").strip()
        if not txt:
            continue
        spk = str(seg.get("speaker") or "").strip()
        if spk:
            parts.append(f"[{spk}] {txt}")
        else:
            parts.append(txt)
    return "\n".join(parts)


def _compute_word_count(summary: str, action_items: list[dict[str, Any]], notes_body: str, transcript: list[dict[str, Any]]) -> int:
    blob = " ".join(
        [
            summary or "",
            " ".join(str(it.get("text") or "") for it in action_items),
            notes_body or "",
            " ".join(str(seg.get("text") or "") for seg in transcript),
        ]
    )
    return len([w for w in blob.split() if w.strip()])


def _build_fts_match_query(raw_query: str, extra_terms: list[str] | None = None) -> str:
    tokens: list[str] = []
    seen: set[str] = set()
    for tok in _FTS_TOKEN_RE.findall(str(raw_query or "").lower()):
        if tok not in seen:
            seen.add(tok)
            tokens.append(f"{tok}*")
    for term in extra_terms or []:
        for tok in _FTS_TOKEN_RE.findall(str(term or "").lower()):
            if tok not in seen:
                seen.add(tok)
                tokens.append(f"{tok}*")
            if len(tokens) >= 12:
                break
        if len(tokens) >= 12:
            break
    if not tokens:
        return ""
    if len(tokens) == 1:
        return tokens[0]
    return " OR ".join(tokens[:12])


class NotesManager:
    """Manages structured Markdown voice/manual notes + SQLite FTS5 + Brain index integration."""

    def __init__(self, runtime: Any) -> None:
        self.runtime = runtime
        self._lock = threading.RLock()
        self._note_vec_cache: dict[str, tuple[float, bytes]] = {}
        self._active_recording_meta: dict[str, Any] | None = None

    def _is_unlocked(self) -> bool:
        pw = getattr(self.runtime, "passwords", None)
        brain = getattr(self.runtime, "brain", None)
        return bool(pw is not None and getattr(pw, "unlocked", False) and brain is not None and not getattr(brain, "locked", True))

    def _require_unlocked(self) -> Path:
        if not self._is_unlocked():
            raise PermissionError("Profile is locked.")
        brain_dir = Path(self.runtime.brain.brain_dir)
        (brain_dir / "Notes").mkdir(parents=True, exist_ok=True)
        (brain_dir / "Notes" / "Meetings").mkdir(parents=True, exist_ok=True)
        return brain_dir

    def _resolve_note_path(self, brain_dir: Path, rel_path: str) -> Path:
        notes_root = (brain_dir / "Notes").resolve()
        candidate = (brain_dir / rel_path).resolve()
        try:
            candidate.relative_to(notes_root)
        except ValueError as exc:
            raise ValueError(f"Invalid note path outside Notes/: {rel_path}") from exc
        return candidate

    def _rel_path_for(self, *, mode: str, slug: str, created_ts: float) -> str:
        date_prefix = _utc_date(created_ts)
        short_slug = slug[:64].strip("-") or "note"
        if short_slug.startswith(date_prefix):
            fname = f"{short_slug}.md"
        else:
            fname = f"{date_prefix}-{short_slug}.md"
        if mode == "meeting":
            return f"Notes/Meetings/{fname}"
        return f"Notes/{fname}"

    def _unique_slug(self, conn: sqlite3.Connection, base_slug: str, *, exclude_note_id: str | None = None) -> str:
        cand = _slugify(base_slug)
        idx = 1
        while True:
            row = conn.execute("SELECT note_id FROM satz_notes_meta WHERE slug = ?", (cand,)).fetchone()
            if not row or (exclude_note_id and str(row["note_id"]) == exclude_note_id):
                return cand
            idx += 1
            cand = f"{_slugify(base_slug)[:56]}-{idx}"

    def _upsert_sqlite_locked(
        self,
        conn: sqlite3.Connection,
        *,
        note_id: str,
        slug: str,
        entity_type: str,
        mode: str,
        title: str,
        md_rel_path: str,
        summary: str,
        action_items: list[dict[str, Any]],
        notes_body: str,
        transcript: list[dict[str, Any]],
        source_url: str,
        source_title: str,
        conversation_id: str,
        duration_secs: float,
        pinned: bool,
        created_at: float,
        updated_at: float,
    ) -> dict[str, Any]:
        action_json = json.dumps(action_items, ensure_ascii=False)
        action_plain = "\n".join(str(a.get("text") or "") for a in action_items if a.get("text"))
        transcript_plain = _transcript_plain_text(transcript)
        word_count = _compute_word_count(summary, action_items, notes_body, transcript)

        conn.execute(
            """
            INSERT INTO satz_notes_meta (
                note_id, slug, entity_type, mode, title, md_rel_path, summary,
                action_items_json, source_url, source_title, conversation_id,
                duration_secs, word_count, pinned, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(note_id) DO UPDATE SET
                slug = excluded.slug,
                entity_type = excluded.entity_type,
                mode = excluded.mode,
                title = excluded.title,
                md_rel_path = excluded.md_rel_path,
                summary = excluded.summary,
                action_items_json = excluded.action_items_json,
                source_url = excluded.source_url,
                source_title = excluded.source_title,
                conversation_id = excluded.conversation_id,
                duration_secs = excluded.duration_secs,
                word_count = excluded.word_count,
                pinned = excluded.pinned,
                created_at = excluded.created_at,
                updated_at = excluded.updated_at
            """,
            (
                note_id,
                slug,
                entity_type,
                mode,
                title,
                md_rel_path.replace("\\", "/"),
                summary,
                action_json,
                source_url,
                source_title,
                conversation_id,
                float(max(0.0, duration_secs)),
                int(word_count),
                1 if pinned else 0,
                float(created_at),
                float(updated_at),
            ),
        )
        conn.execute("DELETE FROM satz_notes_fts WHERE note_id = ?", (note_id,))
        conn.execute(
            """
            INSERT INTO satz_notes_fts (note_id, title, summary, action_items, notes_body, transcript_body)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (note_id, title, summary, action_plain, notes_body, transcript_plain),
        )
        return {
            "note_id": note_id,
            "slug": slug,
            "entity_type": entity_type,
            "mode": mode,
            "title": title,
            "md_rel_path": md_rel_path.replace("\\", "/"),
            "summary": summary,
            "action_items": action_items,
            "notes_body": notes_body,
            "transcript": transcript,
            "transcript_text": transcript_plain,
            "source_url": source_url,
            "source_title": source_title,
            "conversation_id": conversation_id,
            "duration_secs": round(max(0.0, float(duration_secs)), 2),
            "word_count": word_count,
            "pinned": bool(pinned),
            "created_at": float(created_at),
            "updated_at": float(updated_at),
            "created_iso": _utc_iso(created_at),
            "updated_iso": _utc_iso(updated_at),
        }

    def _register_in_brain(self, note: dict[str, Any], *, rebuild_index: bool = True) -> None:
        brain = getattr(self.runtime, "brain", None)
        if brain is None or getattr(brain, "locked", True):
            return
        attrs: dict[str, Any] = {
            "note_id": note["note_id"],
            "mode": note["mode"],
            "duration_secs": note["duration_secs"],
            "pinned": note["pinned"],
            "updated_at": note["updated_iso"],
        }
        if note.get("source_url"):
            attrs["source_url"] = note["source_url"]
        if note.get("source_title"):
            attrs["source_title"] = note["source_title"]
        if note.get("conversation_id"):
            attrs["conversation_id"] = note["conversation_id"]
        brain.register_note_file(
            slug=note["slug"],
            entity_type=note["entity_type"],
            rel_path=note["md_rel_path"],
            name=note["title"],
            summary=note.get("summary") or note.get("notes_body") or note.get("transcript_text") or note["title"],
            attributes=attrs,
            updated_iso=note["updated_iso"],
            pinned=bool(note["pinned"]),
            rebuild_index=rebuild_index,
        )

    def _write_and_index(
        self,
        note_data: dict[str, Any],
        *,
        old_rel_path: str | None = None,
        rebuild_index: bool = True,
    ) -> dict[str, Any]:
        brain_dir = self._require_unlocked()
        md_rel = str(note_data["md_rel_path"]).replace("\\", "/")
        abs_path = self._resolve_note_path(brain_dir, md_rel)
        abs_path.parent.mkdir(parents=True, exist_ok=True)
        raw_md = render_note_markdown(note_data)
        tmp_path = abs_path.with_suffix(".md.tmp")
        tmp_path.write_text(raw_md, encoding="utf-8")
        tmp_path.replace(abs_path)

        if old_rel_path and old_rel_path.replace("\\", "/") != md_rel:
            try:
                old_abs = self._resolve_note_path(brain_dir, old_rel_path)
                if old_abs.exists():
                    old_abs.unlink()
            except Exception:
                pass

        with self.runtime.store_lock:
            init_notes_tables(self.runtime.store.db)
            detail = self._upsert_sqlite_locked(
                self.runtime.store.db,
                note_id=note_data["note_id"],
                slug=note_data["slug"],
                entity_type=note_data["entity_type"],
                mode=note_data["mode"],
                title=note_data["title"],
                md_rel_path=md_rel,
                summary=note_data["summary"],
                action_items=note_data["action_items"],
                notes_body=note_data["notes_body"],
                transcript=note_data["transcript"],
                source_url=note_data["source_url"],
                source_title=note_data["source_title"],
                conversation_id=note_data["conversation_id"],
                duration_secs=note_data["duration_secs"],
                pinned=bool(note_data["pinned"]),
                created_at=note_data["created_at"],
                updated_at=note_data["updated_at"],
            )
            self.runtime.store.db.commit()

        self._note_vec_cache.pop(detail["note_id"], None)
        self._register_in_brain(detail, rebuild_index=rebuild_index)
        detail["abs_path"] = str(abs_path)
        detail["raw_markdown"] = raw_md
        return detail

    def create_note(
        self,
        *,
        title: str = "",
        mode: str = "manual",
        summary: str = "",
        action_items: list[Any] | None = None,
        notes_body: str = "",
        transcript: list[Any] | None = None,
        source_url: str = "",
        source_title: str = "",
        conversation_id: str = "",
        duration_secs: float = 0.0,
        pinned: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            self._require_unlocked()
            norm_mode = str(mode or "manual").strip().lower()
            if norm_mode not in VALID_NOTE_MODES:
                norm_mode = "manual"
            now = time.time()
            clean_title = str(title or "").strip()
            if not clean_title:
                if source_title:
                    clean_title = source_title.strip()[:80]
                elif norm_mode == "meeting":
                    clean_title = f"Meeting {_utc_date(now)}"
                elif norm_mode == "thought":
                    clean_title = f"Voice Note {_utc_date(now)}"
                else:
                    clean_title = f"Note {_utc_date(now)}"

            note_id = f"note-{uuid.uuid4().hex[:12]}"
            base_slug = f"{'meeting-' if norm_mode == 'meeting' else ''}{_slugify(clean_title)}"
            with self.runtime.store_lock:
                init_notes_tables(self.runtime.store.db)
                slug = self._unique_slug(self.runtime.store.db, base_slug)

            rel_path = self._rel_path_for(mode=norm_mode, slug=slug, created_ts=now)
            note_data = {
                "note_id": note_id,
                "slug": slug,
                "entity_type": "meeting_note" if norm_mode == "meeting" else "note",
                "mode": norm_mode,
                "title": clean_title,
                "md_rel_path": rel_path,
                "summary": str(summary or "").strip(),
                "action_items": normalize_action_items(action_items),
                "notes_body": str(notes_body or "").strip(),
                "transcript": normalize_transcript_segments(transcript),
                "source_url": str(source_url or "").strip(),
                "source_title": str(source_title or "").strip(),
                "conversation_id": str(conversation_id or "").strip(),
                "duration_secs": round(max(0.0, float(duration_secs or 0.0)), 2),
                "pinned": bool(pinned),
                "created_at": now,
                "updated_at": now,
            }
            return self._write_and_index(note_data, rebuild_index=True)

    def _lookup_meta_row(self, conn: sqlite3.Connection, note_id_or_slug: str) -> sqlite3.Row | None:
        key = str(note_id_or_slug or "").strip()
        if key.startswith("brain:"):
            key = key[6:].strip()
        if not key:
            return None
        return conn.execute(
            "SELECT * FROM satz_notes_meta WHERE note_id = ? OR slug = ? LIMIT 1",
            (key, key),
        ).fetchone()

    def get_note_detail(self, note_id_or_slug: str) -> dict[str, Any] | None:
        if not self._is_unlocked():
            return None
        with self._lock:
            brain_dir = Path(self.runtime.brain.brain_dir)
            with self.runtime.store_lock:
                init_notes_tables(self.runtime.store.db)
                row = self._lookup_meta_row(self.runtime.store.db, note_id_or_slug)
            if not row:
                return None

            row_d = dict(row)
            md_rel = str(row_d.get("md_rel_path") or "").replace("\\", "/")
            abs_path = self._resolve_note_path(brain_dir, md_rel)
            if abs_path.exists():
                raw_md = abs_path.read_text(encoding="utf-8", errors="replace")
                parsed = parse_note_markdown(raw_md, fallback_title=str(row_d.get("title") or "Untitled Note"))
                disk_mtime = abs_path.stat().st_mtime
                # Reflect external Markdown edits immediately
                if parsed["updated_at"] <= float(row_d.get("updated_at") or 0.0) and disk_mtime > float(row_d.get("updated_at") or 0.0) + 1.0:
                    eff_updated = disk_mtime
                else:
                    eff_updated = max(float(row_d.get("updated_at") or 0.0), float(parsed["updated_at"] or 0.0))
                transcript = parsed["transcript"]
                transcript_plain = _transcript_plain_text(transcript)
                action_items = parsed["action_items"]
                summary = parsed["summary"]
                notes_body = parsed["notes_body"]
                title = parsed["title"]
                mode = parsed["mode"] if parsed["mode"] in VALID_NOTE_MODES else str(row_d.get("mode") or "manual")
                pinned = bool(parsed.get("pinned")) if ("pinned" in parsed.get("frontmatter", {})) else bool(row_d.get("pinned"))
                detail = {
                    "note_id": str(row_d["note_id"]),
                    "slug": str(row_d["slug"]),
                    "entity_type": "meeting_note" if mode == "meeting" else "note",
                    "mode": mode,
                    "title": title,
                    "md_rel_path": md_rel,
                    "abs_path": str(abs_path),
                    "summary": summary,
                    "action_items": action_items,
                    "notes_body": notes_body,
                    "transcript": transcript,
                    "transcript_text": transcript_plain,
                    "source_url": parsed["source_url"] or str(row_d.get("source_url") or ""),
                    "source_title": parsed["source_title"] or str(row_d.get("source_title") or ""),
                    "conversation_id": parsed["conversation_id"] or str(row_d.get("conversation_id") or ""),
                    "duration_secs": round(max(0.0, float(parsed.get("duration_secs") or row_d.get("duration_secs") or 0.0)), 2),
                    "word_count": _compute_word_count(summary, action_items, notes_body, transcript),
                    "pinned": pinned,
                    "created_at": float(row_d.get("created_at") or parsed["created_at"]),
                    "updated_at": eff_updated,
                    "created_iso": _utc_iso(float(row_d.get("created_at") or parsed["created_at"])),
                    "updated_iso": _utc_iso(eff_updated),
                    "raw_markdown": raw_md,
                }
                return detail

            try:
                action_items = json.loads(str(row_d.get("action_items_json") or "[]"))
                if not isinstance(action_items, list):
                    action_items = []
            except Exception:
                action_items = []
            return {
                "note_id": str(row_d["note_id"]),
                "slug": str(row_d["slug"]),
                "entity_type": str(row_d.get("entity_type") or "note"),
                "mode": str(row_d.get("mode") or "manual"),
                "title": str(row_d.get("title") or "Untitled Note"),
                "md_rel_path": md_rel,
                "abs_path": str(abs_path),
                "summary": str(row_d.get("summary") or ""),
                "action_items": normalize_action_items(action_items),
                "notes_body": "",
                "transcript": [],
                "transcript_text": "",
                "source_url": str(row_d.get("source_url") or ""),
                "source_title": str(row_d.get("source_title") or ""),
                "conversation_id": str(row_d.get("conversation_id") or ""),
                "duration_secs": float(row_d.get("duration_secs") or 0.0),
                "word_count": int(row_d.get("word_count") or 0),
                "pinned": bool(row_d.get("pinned")),
                "created_at": float(row_d.get("created_at") or 0.0),
                "updated_at": float(row_d.get("updated_at") or 0.0),
                "created_iso": _utc_iso(float(row_d.get("created_at") or 0.0)),
                "updated_iso": _utc_iso(float(row_d.get("updated_at") or 0.0)),
                "raw_markdown": "",
            }

    def update_note(
        self,
        note_id_or_slug: str,
        *,
        title: str | None = None,
        mode: str | None = None,
        summary: str | None = None,
        action_items: list[Any] | None = None,
        notes_body: str | None = None,
        transcript: list[Any] | None = None,
        source_url: str | None = None,
        source_title: str | None = None,
        conversation_id: str | None = None,
        duration_secs: float | None = None,
        pinned: bool | None = None,
        rebuild_index: bool = True,
    ) -> dict[str, Any]:
        with self._lock:
            self._require_unlocked()
            existing = self.get_note_detail(note_id_or_slug)
            if not existing:
                raise KeyError(f"Note not found: {note_id_or_slug}")

            new_mode = existing["mode"]
            if mode is not None:
                cand_mode = str(mode).strip().lower()
                if cand_mode in VALID_NOTE_MODES:
                    new_mode = cand_mode

            old_rel = existing["md_rel_path"]
            new_rel = old_rel
            if new_mode != existing["mode"]:
                new_rel = self._rel_path_for(mode=new_mode, slug=existing["slug"], created_ts=existing["created_at"])

            now = time.time()
            note_data = {
                "note_id": existing["note_id"],
                "slug": existing["slug"],
                "entity_type": "meeting_note" if new_mode == "meeting" else "note",
                "mode": new_mode,
                "title": str(title if title is not None else existing["title"]).strip() or existing["title"],
                "md_rel_path": new_rel,
                "summary": str(summary if summary is not None else existing["summary"]).strip(),
                "action_items": normalize_action_items(action_items if action_items is not None else existing["action_items"]),
                "notes_body": str(notes_body if notes_body is not None else existing["notes_body"]).strip(),
                "transcript": normalize_transcript_segments(transcript if transcript is not None else existing["transcript"]),
                "source_url": str(source_url if source_url is not None else existing["source_url"]).strip(),
                "source_title": str(source_title if source_title is not None else existing["source_title"]).strip(),
                "conversation_id": str(conversation_id if conversation_id is not None else existing["conversation_id"]).strip(),
                "duration_secs": round(max(0.0, float(duration_secs if duration_secs is not None else existing["duration_secs"])), 2),
                "pinned": bool(pinned if pinned is not None else existing["pinned"]),
                "created_at": existing["created_at"],
                "updated_at": now,
            }
            return self._write_and_index(note_data, old_rel_path=old_rel, rebuild_index=rebuild_index)

    def append_transcript_segments(
        self,
        note_id_or_slug: str,
        segments: list[dict[str, Any]],
        *,
        duration_secs: float | None = None,
        rebuild_index: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            self._require_unlocked()
            existing = self.get_note_detail(note_id_or_slug)
            if not existing:
                raise KeyError(f"Note not found: {note_id_or_slug}")
            new_segs = normalize_transcript_segments(segments)
            merged_transcript = list(existing["transcript"]) + new_segs
            max_seg_ts = max((float(s.get("ts_secs") or 0.0) for s in merged_transcript), default=0.0)
            eff_dur = max(float(existing.get("duration_secs") or 0.0), float(duration_secs or 0.0), max_seg_ts)
            now = time.time()
            note_data = {
                "note_id": existing["note_id"],
                "slug": existing["slug"],
                "entity_type": existing["entity_type"],
                "mode": existing["mode"],
                "title": existing["title"],
                "md_rel_path": existing["md_rel_path"],
                "summary": existing["summary"],
                "action_items": existing["action_items"],
                "notes_body": existing["notes_body"],
                "transcript": merged_transcript,
                "source_url": existing["source_url"],
                "source_title": existing["source_title"],
                "conversation_id": existing["conversation_id"],
                "duration_secs": eff_dur,
                "pinned": existing["pinned"],
                "created_at": existing["created_at"],
                "updated_at": now,
            }
            return self._write_and_index(note_data, rebuild_index=rebuild_index)

    def delete_note(self, note_id_or_slug: str) -> bool:
        if not self._is_unlocked():
            raise PermissionError("Profile is locked.")
        with self._lock:
            brain_dir = Path(self.runtime.brain.brain_dir)
            with self.runtime.store_lock:
                init_notes_tables(self.runtime.store.db)
                row = self._lookup_meta_row(self.runtime.store.db, note_id_or_slug)
                if not row:
                    return False
                note_id = str(row["note_id"])
                slug = str(row["slug"])
                md_rel = str(row["md_rel_path"] or "")
                self.runtime.store.db.execute("DELETE FROM satz_notes_meta WHERE note_id = ?", (note_id,))
                self.runtime.store.db.execute("DELETE FROM satz_notes_fts WHERE note_id = ?", (note_id,))
                self.runtime.store.db.commit()

            self._note_vec_cache.pop(note_id, None)
            if getattr(self.runtime, "brain", None) is not None and not self.runtime.brain.locked:
                self.runtime.brain.unregister_note(slug, delete_file=False, rebuild_index=True)

            if md_rel:
                try:
                    abs_path = self._resolve_note_path(brain_dir, md_rel)
                    if abs_path.exists():
                        abs_path.unlink()
                except Exception:
                    pass
            return True

    def _row_to_summary(self, row_d: dict[str, Any], *, snippet: str = "", score: float = 0.0) -> dict[str, Any]:
        try:
            actions = json.loads(str(row_d.get("action_items_json") or "[]"))
            if not isinstance(actions, list):
                actions = []
        except Exception:
            actions = []
        created_at = float(row_d.get("created_at") or 0.0)
        updated_at = float(row_d.get("updated_at") or created_at)
        return {
            "note_id": str(row_d["note_id"]),
            "slug": str(row_d["slug"]),
            "entity_type": str(row_d.get("entity_type") or "note"),
            "mode": str(row_d.get("mode") or "manual"),
            "title": str(row_d.get("title") or "Untitled Note"),
            "md_rel_path": str(row_d.get("md_rel_path") or ""),
            "summary": str(row_d.get("summary") or ""),
            "action_items": normalize_action_items(actions),
            "action_items_count": len(actions),
            "source_url": str(row_d.get("source_url") or ""),
            "source_title": str(row_d.get("source_title") or ""),
            "conversation_id": str(row_d.get("conversation_id") or ""),
            "duration_secs": round(float(row_d.get("duration_secs") or 0.0), 2),
            "word_count": int(row_d.get("word_count") or 0),
            "pinned": bool(row_d.get("pinned")),
            "created_at": created_at,
            "updated_at": updated_at,
            "created_iso": _utc_iso(created_at),
            "updated_iso": _utc_iso(updated_at),
            "snippet": snippet,
            "score": round(float(score), 4),
        }

    def list_notes(
        self,
        *,
        query: str = "",
        mode: str = "all",
        limit: int = 40,
        offset: int = 0,
    ) -> dict[str, Any]:
        if not self._is_unlocked():
            return {"notes": [], "total": 0, "counts": {"all": 0, "meeting": 0, "thought": 0, "manual": 0, "pinned": 0}, "locked": True}

        norm_mode = str(mode or "all").strip().lower()
        clean_q = str(query or "").strip()
        lim = max(1, min(200, int(limit or 40)))
        off = max(0, int(offset or 0))

        with self.runtime.store_lock:
            db = self.runtime.store.db
            init_notes_tables(db)

            count_rows = db.execute(
                "SELECT mode, COUNT(*) AS cnt, SUM(CASE WHEN pinned != 0 THEN 1 ELSE 0 END) AS pinned_cnt FROM satz_notes_meta GROUP BY mode"
            ).fetchall()
            counts = {"all": 0, "meeting": 0, "thought": 0, "manual": 0, "pinned": 0}
            for cr in count_rows:
                m_key = str(cr["mode"] or "manual")
                c_val = int(cr["cnt"] or 0)
                counts["all"] += c_val
                if m_key in counts:
                    counts[m_key] += c_val
                counts["pinned"] += int(cr["pinned_cnt"] or 0)

            where_clauses: list[str] = []
            params: list[Any] = []
            if norm_mode in VALID_NOTE_MODES:
                where_clauses.append("m.mode = ?")
                params.append(norm_mode)
            elif norm_mode == "pinned":
                where_clauses.append("m.pinned != 0")

            where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

            if not clean_q:
                rows = db.execute(
                    f"""
                    SELECT m.*, COALESCE(f.notes_body, '') AS notes_body, COALESCE(f.transcript_body, '') AS transcript_body
                    FROM satz_notes_meta m
                    LEFT JOIN satz_notes_fts f ON f.note_id = m.note_id
                    {where_sql}
                    ORDER BY m.pinned DESC, m.updated_at DESC
                    LIMIT ? OFFSET ?
                    """,
                    (*params, lim, off),
                ).fetchall()
                total_filtered = counts.get(norm_mode, counts["all"]) if norm_mode in counts else counts["all"]
                notes_out: list[dict[str, Any]] = []
                for r in rows:
                    rd = dict(r)
                    snip_src = str(rd.get("summary") or rd.get("notes_body") or rd.get("transcript_body") or "").strip()
                    snip = re.sub(r"\s+", " ", snip_src)[:180]
                    notes_out.append(self._row_to_summary(rd, snippet=snip, score=1.0 if rd.get("pinned") else 0.5))
                return {"notes": notes_out, "total": total_filtered, "counts": counts, "locked": False}

            all_rows = db.execute(
                f"""
                SELECT m.*, COALESCE(f.action_items, '') AS action_plain,
                       COALESCE(f.notes_body, '') AS notes_body,
                       COALESCE(f.transcript_body, '') AS transcript_body
                FROM satz_notes_meta m
                LEFT JOIN satz_notes_fts f ON f.note_id = m.note_id
                {where_sql}
                ORDER BY m.updated_at DESC
                LIMIT 300
                """,
                params,
            ).fetchall()

            q_info = analyze_search_query(clean_q, domain="notes")
            fts_expr = _build_fts_match_query(clean_q, q_info.get("expanded_terms"))
            fts_ranks: dict[str, tuple[int, float]] = {}
            if fts_expr:
                try:
                    fts_rows = db.execute(
                        "SELECT note_id, bm25(satz_notes_fts, 3.0, 2.0, 1.5, 1.2, 1.0) AS rank FROM satz_notes_fts WHERE satz_notes_fts MATCH ? ORDER BY rank ASC LIMIT 120",
                        (fts_expr,),
                    ).fetchall()
                    for idx, fr in enumerate(fts_rows, start=1):
                        fts_ranks[str(fr["note_id"])] = (idx, float(fr["rank"] or 0.0))
                except sqlite3.OperationalError:
                    fts_ranks = {}

        if not all_rows:
            return {"notes": [], "total": 0, "counts": counts, "locked": False}

        # Semantic scoring via Planck13 when encoder is already initialized in Brain
        sem_scores: dict[str, float] = {}
        sem_ranks: dict[str, int] = {}
        brain = getattr(self.runtime, "brain", None)
        if brain is not None and not getattr(brain, "locked", True):
            try:
                enc = brain._get_encoder() if hasattr(brain, "_get_encoder") else None
                if enc is not None:
                    q_vec_arr = encode_texts_normalized(enc, [clean_q])
                    if q_vec_arr is not None and len(q_vec_arr) > 0:
                        q_vec = q_vec_arr[0]
                        id_blobs: list[tuple[str, bytes]] = []
                        missing_rows: list[tuple[str, float, str]] = []
                        for r in all_rows:
                            nid = str(r["note_id"])
                            upd = float(r["updated_at"] or 0.0)
                            cached = self._note_vec_cache.get(nid)
                            if cached and cached[0] == upd:
                                id_blobs.append((nid, cached[1]))
                            else:
                                blob_txt = "\n".join(
                                    filter(
                                        None,
                                        [
                                            str(r["title"] or ""),
                                            str(r["summary"] or ""),
                                            str(r["action_plain"] or "")[:400],
                                            str(r["notes_body"] or "")[:700],
                                            str(r["transcript_body"] or "")[:900],
                                        ],
                                    )
                                )[:2200]
                                missing_rows.append((nid, upd, blob_txt))
                        if missing_rows:
                            vecs = encode_texts_normalized(enc, [x[2] for x in missing_rows])
                            if vecs is not None:
                                for (nid, upd, _), v in zip(missing_rows, vecs):
                                    packed = encode_vec_i8(v)
                                    self._note_vec_cache[nid] = (upd, packed)
                                    id_blobs.append((nid, packed))
                        top_sem = cosine_top_k(q_vec, id_blobs, top_k=60, min_sim=0.14)
                        for idx, (nid, sim_val) in enumerate(top_sem, start=1):
                            sem_scores[nid] = float(sim_val)
                            sem_ranks[nid] = idx
            except Exception:
                sem_scores = {}

        now = time.time()
        lex_ranked: list[tuple[float, str]] = []
        lex_details: dict[str, dict[str, Any]] = {}
        row_by_id: dict[str, dict[str, Any]] = {}
        for r in all_rows:
            rd = dict(r)
            nid = str(rd["note_id"])
            row_by_id[nid] = rd
            doc_fields = {
                "title": str(rd.get("title") or ""),
                "subject": str(rd.get("summary") or ""),
                "body": "\n".join(
                    filter(
                        None,
                        [
                            str(rd.get("action_plain") or ""),
                            str(rd.get("notes_body") or ""),
                            str(rd.get("transcript_body") or ""),
                        ],
                    )
                ),
            }
            lex_res = score_lexical_idf(doc_fields, q_info, total_docs=max(10, len(all_rows)))
            fts_info = fts_ranks.get(nid)
            eff_lex = float(lex_res["lex_score"])
            if fts_info is not None:
                eff_lex = min(1.0, max(eff_lex, 0.45) + 0.12)
            lex_res["eff_lex"] = eff_lex
            lex_details[nid] = lex_res
            if eff_lex > 0.05 or fts_info is not None:
                lex_ranked.append((eff_lex, nid))

        lex_ranked.sort(key=lambda item: item[0], reverse=True)
        lex_rank_map = {nid: idx for idx, (_, nid) in enumerate(lex_ranked, start=1)}

        candidates: list[dict[str, Any]] = []
        for nid, rd in row_by_id.items():
            lr = lex_details[nid]
            fts_info = fts_ranks.get(nid)
            eff_lex = float(lr["eff_lex"])
            sem_val = float(sem_scores.get(nid, 0.0))
            if eff_lex <= 0.01 and sem_val <= 0.14 and fts_info is None:
                continue
            age_days = max(0.0, (now - float(rd.get("updated_at") or 0.0)) / 86400.0)
            extra = (0.06 if rd.get("pinned") else 0.0) + 0.05 * math.exp(-age_days / 14.0)
            if fts_info is not None:
                extra += 0.04
            candidates.append(
                {
                    "id": nid,
                    "lex_rank": lex_rank_map.get(nid) or (fts_info[0] if fts_info else None),
                    "sem_rank": sem_ranks.get(nid),
                    "lex_score": eff_lex,
                    "sem_score": sem_val,
                    "has_strong_match": bool(lr["has_strong_match"] or fts_info is not None),
                    "primary_hits": int(lr["primary_hits"]) + (1 if fts_info is not None and int(lr["primary_hits"]) == 0 else 0),
                    "acronym_hits": int(lr["acronym_hits"]),
                    "synonym_hits": int(lr["synonym_hits"]),
                    "extra_boost": extra,
                    "penalty": 0.0,
                    "date": float(rd.get("updated_at") or 0.0),
                    "allow_sem_only": True,
                }
            )

        fused = fuse_hybrid_candidates(candidates, limit=max(12, lim + off), min_relevance=0.20, min_sem_only=0.58)
        sliced = fused[off : off + lim]
        notes_out = []
        for item in sliced:
            nid = str(item["id"])
            rd = row_by_id[nid]
            snip_src = str(rd.get("summary") or rd.get("notes_body") or rd.get("transcript_body") or "").strip()
            snip = re.sub(r"\s+", " ", snip_src)[:180]
            notes_out.append(self._row_to_summary(rd, snippet=snip, score=float(item.get("relevance_score") or 0.0)))

        return {"notes": notes_out, "total": len(fused), "counts": counts, "locked": False}

    def reconcile_from_disk(self, *, rebuild_brain_md: bool = True) -> dict[str, int]:
        """Synchronizes `<profile>/brain/Notes/**/*.md` with SQLite FTS5 and `registry.yaml`."""
        if not self._is_unlocked():
            return {"indexed": 0, "updated": 0, "removed": 0}
        with self._lock:
            brain_dir = self._require_unlocked()
            notes_root = brain_dir / "Notes"
            disk_files: list[Path] = []
            for pat in ("*.md", "Meetings/*.md"):
                for p in sorted(notes_root.glob(pat)):
                    if p.is_file() and not p.name.endswith(".tmp"):
                        disk_files.append(p)

            changed_brain = False
            indexed = 0
            updated = 0
            removed = 0
            seen_rel_paths: set[str] = set()

            with self.runtime.store_lock:
                db = self.runtime.store.db
                init_notes_tables(db)
                existing_rows = {str(r["md_rel_path"]).replace("\\", "/"): dict(r) for r in db.execute("SELECT * FROM satz_notes_meta").fetchall()}

                for p in disk_files:
                    rel_path = p.relative_to(brain_dir).as_posix()
                    raw_text = p.read_text(encoding="utf-8", errors="replace")
                    parsed = parse_note_markdown(raw_text, fallback_title=p.stem)
                    fm = parsed["frontmatter"]
                    fm_type = str(fm.get("type") or "").strip().lower()
                    # Leave legacy extracted plain facts untouched unless they already carry note_id/mode
                    if fm_type == "fact" and not fm.get("note_id") and not fm.get("mode"):
                        continue

                    seen_rel_paths.add(rel_path)
                    existing = existing_rows.get(rel_path)
                    note_id = parsed["note_id"] or (str(existing["note_id"]) if existing else f"note-{uuid.uuid5(uuid.NAMESPACE_URL, rel_path).hex[:12]}")
                    base_slug = parsed["slug"] or (str(existing["slug"]) if existing else _slugify(p.stem))
                    slug = self._unique_slug(db, base_slug, exclude_note_id=note_id)
                    disk_mtime = p.stat().st_mtime
                    eff_updated = max(float(parsed["updated_at"] or 0.0), float(disk_mtime or 0.0))
                    eff_created = float(parsed["created_at"] or disk_mtime)

                    mode = parsed["mode"]
                    if rel_path.startswith("Notes/Meetings/"):
                        mode = "meeting"
                    entity_type = "meeting_note" if mode == "meeting" else "note"

                    needs_update = (
                        existing is None
                        or abs(float(existing.get("updated_at") or 0.0) - eff_updated) > 0.5
                        or str(existing.get("title") or "") != parsed["title"]
                        or str(existing.get("summary") or "") != parsed["summary"]
                        or bool(existing.get("pinned")) != bool(parsed["pinned"])
                        or str(existing.get("mode") or "") != mode
                    )

                    detail = self._upsert_sqlite_locked(
                        db,
                        note_id=note_id,
                        slug=slug,
                        entity_type=entity_type,
                        mode=mode,
                        title=parsed["title"],
                        md_rel_path=rel_path,
                        summary=parsed["summary"],
                        action_items=parsed["action_items"],
                        notes_body=parsed["notes_body"],
                        transcript=parsed["transcript"],
                        source_url=parsed["source_url"],
                        source_title=parsed["source_title"],
                        conversation_id=parsed["conversation_id"],
                        duration_secs=parsed["duration_secs"],
                        pinned=bool(parsed["pinned"]),
                        created_at=eff_created,
                        updated_at=eff_updated,
                    )
                    indexed += 1
                    if needs_update:
                        updated += 1
                        self._note_vec_cache.pop(note_id, None)
                        self._register_in_brain(detail, rebuild_index=False)
                        changed_brain = True

                for old_rel, old_row in existing_rows.items():
                    if old_rel not in seen_rel_paths:
                        db.execute("DELETE FROM satz_notes_meta WHERE note_id = ?", (old_row["note_id"],))
                        db.execute("DELETE FROM satz_notes_fts WHERE note_id = ?", (old_row["note_id"],))
                        if getattr(self.runtime, "brain", None) is not None and not self.runtime.brain.locked:
                            self.runtime.brain.unregister_note(str(old_row["slug"]), delete_file=False, rebuild_index=False)
                            changed_brain = True
                        self._note_vec_cache.pop(str(old_row["note_id"]), None)
                        removed += 1

                db.commit()

            if changed_brain and rebuild_brain_md and getattr(self.runtime, "brain", None) is not None and not self.runtime.brain.locked:
                self.runtime.brain.regenerate_brain_md()
            return {"indexed": indexed, "updated": updated, "removed": removed}

    def rebind_profile(self, *, defer_sync_start: bool = False) -> None:
        with self._lock:
            self._note_vec_cache.clear()
            self._active_recording_meta = None
        if not self._is_unlocked():
            return
        with self.runtime.store_lock:
            init_notes_tables(self.runtime.store.db)
        if not defer_sync_start:
            self.reconcile_from_disk(rebuild_brain_md=True)

    def get_status_summary(self) -> dict[str, Any]:
        active = dict(self._active_recording_meta) if self._active_recording_meta else None
        if not self._is_unlocked():
            return {
                "total_notes": 0,
                "meetings_count": 0,
                "thoughts_count": 0,
                "manual_count": 0,
                "active_session_id": None,
                "recording": False,
                "mode": None,
                "note_slug": None,
                "locked": True,
            }
        try:
            with self.runtime.store_lock:
                db = self.runtime.store.db
                init_notes_tables(db)
                rows = db.execute("SELECT mode, COUNT(*) AS cnt FROM satz_notes_meta GROUP BY mode").fetchall()
            counts = {"meeting": 0, "thought": 0, "manual": 0}
            total = 0
            for r in rows:
                mk = str(r["mode"] or "manual")
                cnt = int(r["cnt"] or 0)
                total += cnt
                if mk in counts:
                    counts[mk] += cnt
            return {
                "total_notes": total,
                "meetings_count": counts["meeting"],
                "thoughts_count": counts["thought"],
                "manual_count": counts["manual"],
                "active_session_id": active.get("session_id") if active else None,
                "recording": bool(active and active.get("state") in ("recording", "paused")),
                "mode": active.get("mode") if active else None,
                "note_slug": active.get("note_slug") if active else None,
                "locked": False,
            }
        except Exception:
            return {
                "total_notes": 0,
                "meetings_count": 0,
                "thoughts_count": 0,
                "manual_count": 0,
                "active_session_id": None,
                "recording": False,
                "mode": None,
                "note_slug": None,
                "locked": False,
            }
