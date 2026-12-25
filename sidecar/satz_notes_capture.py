"""
Web and chat capture storage for Satz Notes v2.
"""

from __future__ import annotations

import html
import re
import sqlite3
import time
import uuid
from typing import Any
from urllib.parse import urlparse

_ALLOWED_ORIGINS = ("chat", "tab", "selection")
_STRIP_SCRIPT_STYLE_RE = re.compile(
    r"<\s*(script|style|noscript|template)\b[^>]*>[\s\S]*?<\s*/\s*\1\s*>",
    re.IGNORECASE,
)
_STRIP_COMMENT_RE = re.compile(r"<!--[\s\S]*?-->")
_STRIP_TAG_RE = re.compile(r"</?[a-zA-Z!][a-zA-Z0-9:-]*(?:\s+[^>]*)?>")

_G1_CHALLENGE_PATTERNS = (
    ("cloudflare_challenge", re.compile(r"just a moment\.{0,3}|checking your browser before accessing|attention required!\s*\|\s*cloudflare|/cdn-cgi/challenge-platform", re.IGNORECASE)),
    ("captcha_gate", re.compile(r"verify you are human|complete the (?:security )?captcha|are you a robot|i am not a robot|hcaptcha|g-recaptcha|turnstile", re.IGNORECASE)),
    ("login_wall", re.compile(r"^(?:sign in|log in|login) to (?:continue|view|access|read)\b", re.IGNORECASE | re.MULTILINE)),
    ("cookie_consent_wall", re.compile(r"accept cookies to continue|before you continue to\b", re.IGNORECASE)),
)


def sanitize_capture_text(raw: Any, *, max_chars: int = 8000) -> str:
    """Normalizes captured quote/article text into plain text without HTML/script markup."""
    text = str(raw or "")
    text = _STRIP_COMMENT_RE.sub(" ", text)
    text = _STRIP_SCRIPT_STYLE_RE.sub(" ", text)
    text = _STRIP_TAG_RE.sub(" ", text)
    text = html.unescape(text)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.replace("\r\n", "\n").replace("\r", "\n").splitlines()]
    cleaned_lines: list[str] = []
    blank_run = 0
    for ln in lines:
        if not ln:
            blank_run += 1
            if blank_run <= 1 and cleaned_lines:
                cleaned_lines.append("")
        else:
            blank_run = 0
            cleaned_lines.append(ln)
    joined = "\n".join(cleaned_lines).strip()
    if len(joined) > max_chars:
        joined = joined[: max_chars - 3].rstrip() + "..."
    return joined


def detect_capture_block_reason(url: str, title: str = "", text: str = "") -> str:
    """Detects G1 anti-bot, CAPTCHA, login, or consent walls where capture must stop cleanly."""
    clean_url = str(url or "").strip()
    lower_url = clean_url.lower()
    if any(tok in lower_url for tok in ("/cdn-cgi/challenge", "challenges.cloudflare.com")):
        return "challenge_gate"
    title_str = str(title or "").strip()
    text_str = str(text or "").strip()
    combined_head = f"{title_str}\n{text_str[:1500]}"
    # Avoid false positives on long real technical articles talking about CAPTCHAs unless the title/gate itself is blocked
    short_page = len(text_str) < 1600
    for reason, pat in _G1_CHALLENGE_PATTERNS:
        if pat.search(title_str):
            return reason
        if short_page and pat.search(combined_head):
            return reason
    return ""


class NotesCaptureManager:
    """Manages `satz_notes_captures` persistence and active-tab / chat-result capture blocks."""

    def __init__(self, notes_manager: Any) -> None:
        self.notes = notes_manager

    @property
    def runtime(self) -> Any:
        return self.notes.runtime

    def sync_note_captures_locked(
        self,
        conn: sqlite3.Connection,
        note_id: str,
        captures: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Synchronizes capture blocks extracted from Markdown into `satz_notes_captures`."""
        now = time.time()
        existing_rows = {
            str(r["capture_id"]): dict(r)
            for r in conn.execute("SELECT * FROM satz_notes_captures WHERE note_id = ?", (note_id,)).fetchall()
        }
        kept_ids: set[str] = set()
        out: list[dict[str, Any]] = []
        for raw in captures or []:
            quote = str(raw.get("quote") or "").strip()
            source_url = str(raw.get("source_url") or "").strip()
            if not quote and not source_url:
                continue
            prev = existing_rows.get(str(raw.get("capture_id") or "")) or {}
            capture_id = str(raw.get("capture_id") or prev.get("capture_id") or f"cap-{uuid.uuid4().hex[:12]}")
            kept_ids.add(capture_id)
            source_title = str(raw.get("source_title") or prev.get("source_title") or "")
            captured_at = float(raw.get("captured_at") or prev.get("captured_at") or now)
            origin = str(raw.get("origin") or prev.get("origin") or "tab").strip() or "tab"
            if origin not in ("chat", "tab", "selection"):
                origin = "tab"

            conn.execute(
                """
                INSERT INTO satz_notes_captures (
                    capture_id, note_id, source_url, source_title, quote, captured_at, origin
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(capture_id) DO UPDATE SET
                    note_id = excluded.note_id,
                    source_url = excluded.source_url,
                    source_title = excluded.source_title,
                    quote = excluded.quote,
                    captured_at = excluded.captured_at,
                    origin = excluded.origin
                """,
                (capture_id, note_id, source_url, source_title, quote, captured_at, origin),
            )
            out.append(
                {
                    "capture_id": capture_id,
                    "note_id": note_id,
                    "source_url": source_url,
                    "source_title": source_title,
                    "quote": quote,
                    "captured_at": captured_at,
                    "origin": origin,
                }
            )

        for old_id in existing_rows:
            if old_id not in kept_ids:
                conn.execute("DELETE FROM satz_notes_captures WHERE capture_id = ?", (old_id,))
        return out

    def list_for_note_locked(self, conn: sqlite3.Connection, note_id: str) -> list[dict[str, Any]]:
        rows = conn.execute(
            "SELECT * FROM satz_notes_captures WHERE note_id = ? ORDER BY captured_at ASC",
            (note_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def delete_for_note_locked(self, conn: sqlite3.Connection, note_id: str) -> None:
        conn.execute("DELETE FROM satz_notes_captures WHERE note_id = ?", (note_id,))

    def save_capture(
        self,
        *,
        origin: str = "chat",
        source_url: str = "",
        source_title: str = "",
        quote: str = "",
        note_id_or_slug: str = "",
        note_title: str = "",
        kind: str = "capture",
        tags: list[Any] | None = None,
        user_action: bool = True,
        captured_at: float | None = None,
    ) -> dict[str, Any]:
        """Saves an explicit user-triggered quote/clip into a target or new note as a capture block."""
        self.notes._require_unlocked()
        if not user_action:
            raise PermissionError("Capture requires an explicit user action")

        eff_origin = str(origin or "chat").strip().lower()
        if eff_origin not in _ALLOWED_ORIGINS:
            raise ValueError(f"Unsupported capture origin: {eff_origin}")

        clean_url = str(source_url or "").strip()
        if clean_url:
            parsed = urlparse(clean_url)
            if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
                raise ValueError("Capture source_url must be an http(s) URL")

        clean_title = sanitize_capture_text(source_title, max_chars=240).replace("\n", " ").strip()
        clean_quote = sanitize_capture_text(quote, max_chars=8000)
        if not clean_quote and not clean_url:
            raise ValueError("Capture quote or source URL cannot be empty")

        cap_id = f"cap-{uuid.uuid4().hex[:12]}"
        ts = float(captured_at if captured_at is not None else time.time())
        block = {
            "type": "capture",
            "capture_id": cap_id,
            "origin": eff_origin,
            "source_url": clean_url,
            "source_title": clean_title,
            "quote": clean_quote,
            "captured_at": ts,
        }

        target = str(note_id_or_slug or "").strip()
        suggested_tags: list[str] = []
        related_projects: list[dict[str, Any]] = []
        try:
            from satz_profile_context import suggest_project_notes, suggest_tags_for_text

            rt = self.runtime
            if rt is not None and not getattr(rt, "guest_session", False):
                existing_raw = list(tags or [])
                if target:
                    ex_det = self.notes.get_note_detail(target)
                    if ex_det:
                        existing_raw.extend(ex_det.get("tags") or [])
                sug_text = f"{clean_title}\n{clean_quote}".strip()
                suggested_tags = suggest_tags_for_text(rt, sug_text, existing_tags=existing_raw)
                related_projects = suggest_project_notes(rt, note_id=target, text=sug_text)
        except Exception:
            suggested_tags = []
            related_projects = []
        eff_tags = list(dict.fromkeys([*(tags or []), *suggested_tags])) if (tags or suggested_tags) else tags

        if target:
            existing = self.notes.get_note_detail(target)
            if not existing:
                raise KeyError(f"Note not found: {target}")
            prev_blocks = list(existing.get("blocks") or [])
            if not prev_blocks:
                if existing.get("summary"):
                    prev_blocks.append({"type": "summary", "text": str(existing["summary"])})
                if existing.get("notes_body"):
                    prev_blocks.append({"type": "text", "text": str(existing["notes_body"])})
            new_blocks = [*prev_blocks, block]
            merged_tags = [*(existing.get("tags") or []), *(eff_tags or [])]
            detail = self.notes.update_note(
                existing["note_id"],
                blocks=new_blocks,
                schema_version=2,
                tags=merged_tags if eff_tags else None,
                source_url=existing.get("source_url") or clean_url,
                source_title=existing.get("source_title") or clean_title,
            )
        else:
            fallback_title = str(note_title or "").strip() or clean_title
            if not fallback_title and clean_quote:
                fallback_title = clean_quote.splitlines()[0][:72].strip()
            detail = self.notes.create_note(
                title=fallback_title,
                mode="manual",
                kind=str(kind or "capture").strip() or "capture",
                tags=eff_tags,
                blocks=[block],
                schema_version=2,
                source_url=clean_url,
                source_title=clean_title,
            )

        saved_cap = next(
            (c for c in (detail.get("captures") or []) if c.get("capture_id") == cap_id),
            {**block, "note_id": detail["note_id"]},
        )
        return {
            "ok": True,
            "blocked": False,
            "blocked_reason": "",
            "note": detail,
            "capture": saved_cap,
            "suggested_tags": suggested_tags,
            "related_projects": related_projects,
        }

    def clip_active_tab(
        self,
        *,
        tab_id: str,
        is_active_tab: bool,
        user_action: bool,
        source_url: str,
        source_title: str = "",
        article_text: str = "",
        selection_text: str = "",
        note_id_or_slug: str = "",
        note_title: str = "",
        blocked_reason: str = "",
        tags: list[Any] | None = None,
    ) -> dict[str, Any]:
        """Clips visible article text or user selection from the active browser tab only."""
        self.notes._require_unlocked()
        if not user_action:
            raise PermissionError("Active-tab capture requires an explicit user action")
        clean_tab_id = str(tab_id or "").strip()
        if not clean_tab_id or not is_active_tab:
            raise PermissionError("Capture is restricted to the currently active browser tab")

        clean_url = str(source_url or "").strip()
        parsed = urlparse(clean_url)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
            raise ValueError("Active-tab capture supports http(s) pages only")

        clean_title = sanitize_capture_text(source_title, max_chars=240).replace("\n", " ").strip()
        gate_reason = str(blocked_reason or "").strip() or detect_capture_block_reason(
            clean_url, clean_title, article_text or selection_text
        )
        if gate_reason:
            return {
                "ok": False,
                "blocked": True,
                "blocked_reason": gate_reason,
                "source_url": clean_url,
                "source_title": clean_title,
            }

        has_selection = bool(str(selection_text or "").strip())
        chosen_text = selection_text if has_selection else article_text
        clean_quote = sanitize_capture_text(chosen_text, max_chars=8000)
        if not clean_quote:
            raise ValueError("No readable article text found on the active page")

        return self.save_capture(
            origin="selection" if has_selection else "tab",
            source_url=clean_url,
            source_title=clean_title,
            quote=clean_quote,
            note_id_or_slug=note_id_or_slug,
            note_title=note_title,
            kind="capture",
            tags=tags,
            user_action=True,
        )
