"""
Profile-scoped media and document attachment storage for Satz Notes v2.
Enforces 25 MB per file, 500 MB per profile, magic-byte MIME sniffing,
EXIF/location stripping, thumbnail generation, and per-note asset folders.
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import shutil
import sqlite3
import time
import unicodedata
import uuid
from pathlib import Path
from typing import Any

MAX_ASSET_BYTES = 25 * 1024 * 1024
MAX_PROFILE_ASSETS_BYTES = 500 * 1024 * 1024
THUMB_MAX_DIM = (480, 360)
_SAFE_NOTE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def is_safe_note_id(raw_id: Any) -> bool:
    cid = str(raw_id or "").strip()
    return bool(cid and cid not in (".", "..") and ".." not in cid and _SAFE_NOTE_ID_RE.fullmatch(cid))

ALLOWED_ASSET_MIMES = frozenset(
    {
        "image/png",
        "image/jpeg",
        "image/gif",
        "image/webp",
        "application/pdf",
        "text/plain",
        "text/markdown",
        "audio/wav",
        "audio/mpeg",
        "audio/ogg",
        "audio/flac",
        "audio/mp4",
        "video/mp4",
        "video/webm",
        "video/quicktime",
    }
)

_EXT_TO_MIME_FAMILY: dict[str, set[str]] = {
    ".png": {"image/png"},
    ".jpg": {"image/jpeg"},
    ".jpeg": {"image/jpeg"},
    ".gif": {"image/gif"},
    ".webp": {"image/webp"},
    ".pdf": {"application/pdf"},
    ".txt": {"text/plain"},
    ".log": {"text/plain"},
    ".csv": {"text/plain"},
    ".md": {"text/markdown", "text/plain"},
    ".markdown": {"text/markdown", "text/plain"},
    ".wav": {"audio/wav"},
    ".mp3": {"audio/mpeg"},
    ".ogg": {"audio/ogg"},
    ".flac": {"audio/flac"},
    ".m4a": {"audio/mp4", "video/mp4"},
    ".mp4": {"video/mp4", "audio/mp4"},
    ".webm": {"video/webm"},
    ".mov": {"video/quicktime", "video/mp4"},
}


class AssetValidationError(ValueError):
    """Raised when an attachment fails MIME sniffing, allowlist, or size limits."""


def _sanitize_unicode_filename(raw_name: str, *, fallback_ext: str = "") -> str:
    base = Path(str(raw_name or "").replace("\\", "/")).name
    base = unicodedata.normalize("NFC", base)
    # Strip control characters and path-unsafe separators while keeping unicode letters/marks/spaces
    cleaned = "".join(
        ch for ch in base if ch not in '/\\:*?"<>|\x00' and unicodedata.category(ch)[0] != "C"
    ).strip(" .")
    if not cleaned or cleaned in (".", ".."):
        cleaned = f"attachment{fallback_ext}"
    if len(cleaned) > 120:
        stem = Path(cleaned).stem[:96]
        suf = Path(cleaned).suffix[:20]
        cleaned = f"{stem}{suf}"
    return cleaned


def _sniff_magic_mime(raw: bytes, ext: str) -> str | None:
    if not raw:
        return None
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if raw.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    if raw.startswith(b"%PDF-"):
        return "application/pdf"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WAVE":
        return "audio/wav"
    if raw.startswith(b"ID3") or (len(raw) >= 2 and raw[0] == 0xFF and (raw[1] & 0xE0) == 0xE0):
        return "audio/mpeg"
    if raw.startswith(b"OggS"):
        return "audio/ogg"
    if raw.startswith(b"fLaC"):
        return "audio/flac"
    if raw.startswith(b"\x1a\x45\xdf\xa3"):
        return "video/webm"
    if len(raw) >= 12 and raw[4:8] == b"ftyp":
        brand = raw[8:12]
        if brand == b"qt  ":
            return "video/quicktime"
        if brand == b"M4A ":
            return "audio/mp4"
        return "video/mp4"

    # Reject executable/archive/script headers masquerading as text
    head_l = raw[:512].lstrip().lower()
    if raw.startswith((b"MZ", b"\x7fELF", b"PK\x03\x04", b"\xca\xfe\xba\xbe", b"\xcf\xfa\xed\xfe")):
        return None
    if head_l.startswith((b"#!", b"<!doctype html", b"<html", b"<script", b"<svg", b"<?xml")):
        return None
    if b"\x00" in raw[:8192]:
        return None
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if ext in (".md", ".markdown"):
        return "text/markdown"
    return "text/plain"


def sniff_allowed_asset_mime(filename: str, raw_bytes: bytes) -> str:
    """Sniffs MIME from magic bytes and refuses type spoofing or disallowed formats."""
    ext = Path(str(filename or "")).suffix.lower()
    sniffed = _sniff_magic_mime(raw_bytes, ext)
    if not sniffed or sniffed not in ALLOWED_ASSET_MIMES:
        raise AssetValidationError(f"Unsupported or unsafe file type for {filename or 'attachment'}")
    expected = _EXT_TO_MIME_FAMILY.get(ext)
    if expected is not None and sniffed not in expected:
        raise AssetValidationError(
            f"File extension {ext} does not match detected content type {sniffed}"
        )
    if ext not in _EXT_TO_MIME_FAMILY and sniffed in ("text/plain", "text/markdown") and ext:
        # Reject unknown extensions like .exe/.js/.html even if plain UTF-8 text
        raise AssetValidationError(f"Unsupported file extension {ext}")
    return sniffed


def _strip_exif_and_make_thumbnail(raw_bytes: bytes, mime: str) -> tuple[bytes, bytes | None, str]:
    """Strips EXIF/GPS/metadata from images and produces a clean thumbnail."""
    if not mime.startswith("image/"):
        return raw_bytes, None, ""
    try:
        from PIL import Image, ImageOps

        fmt_map = {
            "image/png": ("PNG", ".png"),
            "image/jpeg": ("JPEG", ".jpg"),
            "image/gif": ("GIF", ".gif"),
            "image/webp": ("WEBP", ".webp"),
        }
        pil_fmt, ext = fmt_map.get(mime, ("PNG", ".png"))
        with Image.open(io.BytesIO(raw_bytes)) as src:
            img = ImageOps.exif_transpose(src)
            if pil_fmt == "JPEG" and img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
            elif pil_fmt == "PNG" and img.mode not in ("RGB", "RGBA", "L", "LA", "P"):
                img = img.convert("RGBA")

            clean = Image.frombytes(img.mode, img.size, img.tobytes())
            if img.mode == "P" and img.getpalette():
                clean.putpalette(img.getpalette())
            out_buf = io.BytesIO()
            clean.save(out_buf, format=pil_fmt)
            stripped_bytes = out_buf.getvalue()

            thumb = clean.copy()
            thumb.thumbnail(THUMB_MAX_DIM)
            thumb_fmt = "PNG" if pil_fmt == "GIF" else pil_fmt
            thumb_ext = ".png" if thumb_fmt == "PNG" else ext
            if thumb_fmt == "JPEG" and thumb.mode not in ("RGB", "L"):
                thumb = thumb.convert("RGB")
            t_buf = io.BytesIO()
            thumb.save(t_buf, format=thumb_fmt)
            return stripped_bytes, t_buf.getvalue(), thumb_ext
    except Exception:
        return raw_bytes, None, ""


class NotesAssetsManager:
    """Manages `satz_notes_assets` records and `<profile>/brain/Notes/assets/<note-id>/` files."""

    def __init__(self, notes_manager: Any) -> None:
        self.notes = notes_manager

    @property
    def runtime(self) -> Any:
        return self.notes.runtime

    def get_usage_locked(self, conn: sqlite3.Connection) -> dict[str, int]:
        row = conn.execute(
            "SELECT COALESCE(SUM(bytes), 0) AS total_bytes, COUNT(*) AS cnt FROM satz_notes_assets"
        ).fetchone()
        return {
            "total_bytes": int(row["total_bytes"] or 0),
            "limit_bytes": MAX_PROFILE_ASSETS_BYTES,
            "count": int(row["cnt"] or 0),
        }

    def get_usage(self) -> dict[str, int]:
        if not self.notes._is_unlocked():
            return {"total_bytes": 0, "limit_bytes": MAX_PROFILE_ASSETS_BYTES, "count": 0}
        with self.runtime.store_lock:
            self.notes.ensure_tables(self.runtime.store.db)
            return self.get_usage_locked(self.runtime.store.db)

    def import_asset(
        self,
        *,
        note_id: str,
        filename: str,
        raw_bytes: bytes,
        alt: str = "",
        keep_original: bool = False,
    ) -> dict[str, Any]:
        """Imports bytes into `<profile>/brain/Notes/assets/<note-id>/` after size, MIME, and EXIF checks."""
        brain_dir = self.notes._require_unlocked()
        if not raw_bytes:
            raise AssetValidationError("Attachment is empty")
        if len(raw_bytes) > MAX_ASSET_BYTES:
            raise AssetValidationError(f"File exceeds {MAX_ASSET_BYTES // (1024 * 1024)} MB per-file limit")

        mime = sniff_allowed_asset_mime(filename, raw_bytes)
        ext_guess = {
            "image/png": ".png",
            "image/jpeg": ".jpg",
            "image/gif": ".gif",
            "image/webp": ".webp",
            "application/pdf": ".pdf",
            "text/plain": ".txt",
            "text/markdown": ".md",
            "audio/wav": ".wav",
            "audio/mpeg": ".mp3",
            "audio/ogg": ".ogg",
            "audio/flac": ".flac",
            "audio/mp4": ".m4a",
            "video/mp4": ".mp4",
            "video/webm": ".webm",
            "video/quicktime": ".mov",
        }.get(mime, "")

        safe_name = _sanitize_unicode_filename(filename, fallback_ext=ext_guess)
        detail = self.notes.get_note_detail(note_id)
        if not detail:
            raise KeyError(f"Note not found: {note_id}")
        resolved_note_id = str(detail["note_id"])

        final_bytes = raw_bytes
        thumb_bytes: bytes | None = None
        thumb_ext = ""
        if mime.startswith("image/"):
            stripped, t_bytes, t_ext = _strip_exif_and_make_thumbnail(raw_bytes, mime)
            if not keep_original:
                final_bytes = stripped
            thumb_bytes = t_bytes
            thumb_ext = t_ext

        if len(final_bytes) > MAX_ASSET_BYTES:
            raise AssetValidationError(f"Processed file exceeds {MAX_ASSET_BYTES // (1024 * 1024)} MB per-file limit")

        with self.runtime.store_lock:
            self.notes.ensure_tables(self.runtime.store.db)
            usage = self.get_usage_locked(self.runtime.store.db)
            if usage["total_bytes"] + len(final_bytes) > MAX_PROFILE_ASSETS_BYTES:
                raise AssetValidationError(
                    f"Profile asset storage limit ({MAX_PROFILE_ASSETS_BYTES // (1024 * 1024)} MB) reached"
                )

        asset_id = f"ast-{uuid.uuid4().hex[:12]}"
        asset_dir = self.notes._resolve_note_path(brain_dir, f"Notes/assets/{resolved_note_id}")
        asset_dir.mkdir(parents=True, exist_ok=True)

        target_name = safe_name
        candidate = asset_dir / target_name
        if candidate.exists():
            stem = Path(safe_name).stem
            suf = Path(safe_name).suffix
            target_name = f"{stem}_{asset_id[:8]}{suf}"
            candidate = asset_dir / target_name

        rel_path = f"Notes/assets/{resolved_note_id}/{target_name}"
        abs_path = self.notes._resolve_note_path(brain_dir, rel_path)
        abs_path.write_bytes(final_bytes)

        thumb_rel_path = ""
        if thumb_bytes and thumb_ext:
            thumb_rel_path = f"Notes/assets/{resolved_note_id}/thumb_{asset_id}{thumb_ext}"
            thumb_abs = self.notes._resolve_note_path(brain_dir, thumb_rel_path)
            thumb_abs.write_bytes(thumb_bytes)

        digest = hashlib.sha256(final_bytes).hexdigest()
        now = time.time()
        asset_rec = {
            "asset_id": asset_id,
            "note_id": resolved_note_id,
            "rel_path": rel_path,
            "original_name": safe_name,
            "mime": mime,
            "bytes": len(final_bytes),
            "sha256": digest,
            "alt": str(alt or safe_name).strip()[:240],
            "thumb_rel_path": thumb_rel_path,
            "created_at": now,
        }

        blocks = list(detail.get("blocks") or [])
        if not blocks and detail.get("notes_body"):
            blocks = [{"type": "text", "text": detail["notes_body"]}]
        blocks.append({"type": "asset", **asset_rec})
        updated_note = self.notes.update_note(
            resolved_note_id,
            blocks=blocks,
            schema_version=max(2, int(detail.get("schema_version") or 2)),
        )
        return {"ok": True, "asset": asset_rec, "note": updated_note}

    def read_asset_bytes(self, note_id: str, asset_id: str, *, thumb: bool = False) -> tuple[str, bytes]:
        brain_dir = self.notes._require_unlocked()
        if not is_safe_note_id(note_id) or not is_safe_note_id(asset_id):
            raise ValueError("Invalid note or asset identifier.")
        with self.runtime.store_lock:
            self.notes.ensure_tables(self.runtime.store.db)
            row = self.runtime.store.db.execute(
                "SELECT * FROM satz_notes_assets WHERE note_id = ? AND asset_id = ? LIMIT 1",
                (note_id, asset_id),
            ).fetchone()
        if not row:
            raise KeyError(f"Asset not found: {asset_id}")
        rel = str(row["thumb_rel_path"] if (thumb and row["thumb_rel_path"]) else row["rel_path"])
        abs_path = self.notes._resolve_note_path(brain_dir, rel)
        assets_root = (brain_dir / "Notes" / "assets").resolve()
        if abs_path == assets_root or not abs_path.is_relative_to(assets_root):
            raise ValueError("Invalid asset file path.")
        if not abs_path.is_file():
            raise FileNotFoundError(f"Asset file missing: {rel}")
        mime = str(row["mime"] or "application/octet-stream")
        if thumb and rel.endswith(".png"):
            mime = "image/png"
        return mime, abs_path.read_bytes()

    def sync_note_assets_locked(
        self,
        conn: sqlite3.Connection,
        note_id: str,
        assets: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Synchronizes asset blocks extracted from Markdown into `satz_notes_assets`."""
        now = time.time()
        existing_rows = {
            str(r["asset_id"]): dict(r)
            for r in conn.execute("SELECT * FROM satz_notes_assets WHERE note_id = ?", (note_id,)).fetchall()
        }
        existing_by_rel = {
            str(r["rel_path"]): dict(r)
            for r in existing_rows.values()
            if str(r.get("rel_path") or "").strip()
        }

        kept_ids: set[str] = set()
        out: list[dict[str, Any]] = []
        for raw in assets or []:
            rel_path = str(raw.get("rel_path") or "").replace("\\", "/").strip()
            if not rel_path:
                continue
            prev = existing_rows.get(str(raw.get("asset_id") or "")) or existing_by_rel.get(rel_path) or {}
            asset_id = str(raw.get("asset_id") or prev.get("asset_id") or f"ast-{uuid.uuid4().hex[:12]}")
            kept_ids.add(asset_id)
            original_name = str(raw.get("original_name") or prev.get("original_name") or Path(rel_path).name)
            mime = str(raw.get("mime") or prev.get("mime") or "application/octet-stream")
            byte_len = int(raw.get("bytes") if raw.get("bytes") is not None else (prev.get("bytes") or 0))
            sha256 = str(raw.get("sha256") or prev.get("sha256") or "")
            alt = str(raw.get("alt") or prev.get("alt") or original_name)
            thumb_rel_path = str(raw.get("thumb_rel_path") or prev.get("thumb_rel_path") or "")
            created_at = float(raw.get("created_at") or prev.get("created_at") or now)

            conn.execute(
                """
                INSERT INTO satz_notes_assets (
                    asset_id, note_id, rel_path, original_name, mime, bytes, sha256,
                    alt, thumb_rel_path, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(asset_id) DO UPDATE SET
                    note_id = excluded.note_id,
                    rel_path = excluded.rel_path,
                    original_name = excluded.original_name,
                    mime = excluded.mime,
                    bytes = excluded.bytes,
                    sha256 = excluded.sha256,
                    alt = excluded.alt,
                    thumb_rel_path = excluded.thumb_rel_path
                """,
                (asset_id, note_id, rel_path, original_name, mime, byte_len, sha256, alt, thumb_rel_path, created_at),
            )
            out.append(
                {
                    "asset_id": asset_id,
                    "note_id": note_id,
                    "rel_path": rel_path,
                    "original_name": original_name,
                    "mime": mime,
                    "bytes": byte_len,
                    "sha256": sha256,
                    "alt": alt,
                    "thumb_rel_path": thumb_rel_path,
                    "created_at": created_at,
                }
            )

        for old_id in existing_rows:
            if old_id not in kept_ids:
                conn.execute("DELETE FROM satz_notes_assets WHERE asset_id = ?", (old_id,))
        return out

    def list_for_note_locked(self, conn: sqlite3.Connection, note_id: str) -> list[dict[str, Any]]:
        rows = conn.execute(
            "SELECT * FROM satz_notes_assets WHERE note_id = ? ORDER BY created_at ASC",
            (note_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def delete_for_note_locked(self, conn: sqlite3.Connection, note_id: str) -> None:
        conn.execute("DELETE FROM satz_notes_assets WHERE note_id = ?", (note_id,))

    def delete_note_asset_files(self, brain_dir: Path, note_id: str) -> None:
        """Removes `<profile>/brain/Notes/assets/<note-id>/` when a note is permanently deleted."""
        clean_id = str(note_id or "").strip()
        if not is_safe_note_id(clean_id):
            return
        notes_assets_root = (brain_dir / "Notes" / "assets").resolve()
        assets_dir = (notes_assets_root / clean_id).resolve()
        if assets_dir == notes_assets_root or not assets_dir.is_relative_to(notes_assets_root):
            return
        if assets_dir.exists() and assets_dir.is_dir():
            shutil.rmtree(assets_dir, ignore_errors=True)
