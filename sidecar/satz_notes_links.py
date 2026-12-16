"""
Profile-scoped SSRF-guarded link parsing, metadata extraction, and offline snapshot store
for Satz Notes v2.
"""

from __future__ import annotations

import hashlib
import html as html_lib
import io
import re
import sqlite3
import time
import urllib.parse
import uuid
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import httpx

from satz_providers import validate_safe_url

MAX_LINK_HTML_BYTES = 2 * 1024 * 1024
MAX_LINK_IMAGE_BYTES = 5 * 1024 * 1024
MAX_LINK_REDIRECTS = 5
MAX_SNAPSHOT_CHARS = 24000
DEFAULT_LINK_TIMEOUT_S = 5.0
_LINK_USER_AGENT = "SatzNotes/0.7 (+https://satz.local/read-only-link-card)"


def _sniff_image_mime(raw: bytes) -> tuple[str, str] | None:
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", ".png"
    if raw.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", ".jpg"
    if raw.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif", ".gif"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp", ".webp"
    return None


def _strip_image_exif(raw: bytes, ext: str) -> bytes:
    try:
        from PIL import Image, ImageOps

        with Image.open(io.BytesIO(raw)) as im:
            im = ImageOps.exif_transpose(im)
            fmt = {".png": "PNG", ".jpg": "JPEG", ".gif": "GIF", ".webp": "WEBP"}.get(ext, "PNG")
            out = io.BytesIO()
            if fmt == "JPEG" and im.mode not in ("RGB", "L"):
                im = im.convert("RGB")
            clean = Image.frombytes(im.mode, im.size, im.tobytes())
            clean.save(out, format=fmt)
            return out.getvalue()
    except Exception:
        return raw


class _MetaHTMLParser(HTMLParser):
    """Resilient HTML metadata & fallback text extractor tolerant of malformed HTML."""

    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.in_title = False
        self.title_chunks: list[str] = []
        self.meta: dict[str, str] = {}
        self.canonical_url = ""
        self._skip_depth = 0
        self._text_chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "").strip() for k, v in attrs if k}
        if t == "title":
            self.in_title = True
        elif t in ("script", "style", "noscript", "svg"):
            self._skip_depth += 1
        elif t == "meta":
            key = (attr_map.get("property") or attr_map.get("name") or "").lower()
            content = attr_map.get("content") or ""
            if key and content and key not in self.meta:
                self.meta[key] = content
        elif t == "link":
            rels = {r.strip().lower() for r in attr_map.get("rel", "").split() if r.strip()}
            href = attr_map.get("href") or ""
            if "canonical" in rels and href and not self.canonical_url:
                self.canonical_url = urllib.parse.urljoin(self.base_url, href)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "title":
            self.in_title = False
        elif t in ("script", "style", "noscript", "svg"):
            self._skip_depth = max(0, self._skip_depth - 1)
        elif t in ("p", "div", "h1", "h2", "h3", "h4", "li", "article", "section", "br"):
            self._text_chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title_chunks.append(data)
        if self._skip_depth == 0 and data:
            self._text_chunks.append(data)


def extract_link_metadata(html_text: str, final_url: str) -> dict[str, str]:
    """Extracts title, description, site name, canonical URL, OG image URL, and clean text snapshot."""
    parser = _MetaHTMLParser(final_url)
    try:
        parser.feed(html_text[:MAX_LINK_HTML_BYTES])
        parser.close()
    except Exception:
        pass

    raw_title = (
        parser.meta.get("og:title")
        or parser.meta.get("twitter:title")
        or "".join(parser.title_chunks)
    )
    title = re.sub(r"\s+", " ", html_lib.unescape(raw_title or "")).strip()[:240]
    desc = re.sub(
        r"\s+",
        " ",
        html_lib.unescape(parser.meta.get("og:description") or parser.meta.get("description") or parser.meta.get("twitter:description") or ""),
    ).strip()[:500]
    host = (urllib.parse.urlsplit(final_url).hostname or "").removeprefix("www.")
    site = re.sub(r"\s+", " ", html_lib.unescape(parser.meta.get("og:site_name") or host)).strip()[:120]
    canonical = parser.meta.get("og:url") or parser.canonical_url or final_url
    if canonical:
        canonical = urllib.parse.urljoin(final_url, canonical)
    image_url = parser.meta.get("og:image") or parser.meta.get("twitter:image") or ""
    if image_url:
        image_url = urllib.parse.urljoin(final_url, image_url)

    snapshot = ""
    try:
        import trafilatura

        extracted = trafilatura.extract(html_text, url=final_url, include_comments=False, include_tables=True)
        if extracted:
            snapshot = extracted.strip()
    except Exception:
        snapshot = ""

    if not snapshot:
        raw_txt = " ".join(parser._text_chunks)
        lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in raw_txt.splitlines()]
        snapshot = "\n".join(ln for ln in lines if ln).strip()

    return {
        "title": title or host or final_url,
        "description": desc,
        "site": site or host,
        "canonical_url": canonical or final_url,
        "image_url": image_url,
        "snapshot_text": snapshot[:MAX_SNAPSHOT_CHARS],
    }


class BlockedLinkError(ValueError):
    """Raised when a URL or redirect hop fails the SSRF host guard."""


class OversizeLinkError(ValueError):
    """Raised when a fetched response exceeds size limits."""


class NotesLinksManager:
    """Manages `satz_notes_links` persistence and SSRF-safe link card resolution."""

    def __init__(self, notes_manager: Any) -> None:
        self.notes = notes_manager

    @property
    def runtime(self) -> Any:
        return self.notes.runtime

    def validate_url(self, url: str, *, resolve_dns: bool = True) -> str:
        try:
            return validate_safe_url(url, resolve_dns=resolve_dns)
        except ValueError as exc:
            raise BlockedLinkError(str(exc)) from exc

    def _safe_fetch_bytes(
        self,
        url: str,
        *,
        max_bytes: int,
        timeout_s: float = DEFAULT_LINK_TIMEOUT_S,
        retries: int = 1,
        transport: httpx.BaseTransport | None = None,
        resolve_dns: bool = True,
    ) -> tuple[str, str, bytes]:
        """Fetches URL with SSRF host/redirect guards, zero cookies, size cap, and timeout."""
        self.validate_url(url, resolve_dns=resolve_dns)
        last_exc: Exception | None = None
        timeout = httpx.Timeout(connect=min(2.5, timeout_s), read=timeout_s, write=2.5, pool=2.5)

        for attempt in range(max(1, retries + 1)):
            try:
                with httpx.Client(
                    follow_redirects=False,
                    timeout=timeout,
                    trust_env=False,
                    transport=transport,
                    headers={"User-Agent": _LINK_USER_AGENT, "Accept": "text/html,application/xhtml+xml,image/*;q=0.8,*/*;q=0.5"},
                ) as client:
                    cur_url = url
                    for _hop in range(MAX_LINK_REDIRECTS + 1):
                        self.validate_url(cur_url, resolve_dns=resolve_dns)
                        client.cookies.clear()
                        req_headers = {"User-Agent": _LINK_USER_AGENT}
                        with client.stream("GET", cur_url, headers=req_headers) as resp:
                            client.cookies.clear()
                            if 300 <= resp.status_code < 400 and resp.headers.get("location"):
                                nxt = urllib.parse.urljoin(cur_url, resp.headers["location"])
                                self.validate_url(nxt, resolve_dns=resolve_dns)
                                cur_url = nxt
                                continue
                            if resp.status_code >= 500:
                                raise RuntimeError(f"HTTP {resp.status_code}")
                            if resp.status_code >= 400:
                                raise ValueError(f"HTTP {resp.status_code}")
                            cl_raw = resp.headers.get("content-length")
                            if cl_raw and cl_raw.isdigit() and int(cl_raw) > max_bytes:
                                raise OversizeLinkError(f"Response exceeds {max_bytes} byte limit")
                            buf = bytearray()
                            for chunk in resp.iter_bytes():
                                if not chunk:
                                    continue
                                buf.extend(chunk)
                                if len(buf) > max_bytes:
                                    raise OversizeLinkError(f"Response exceeds {max_bytes} byte limit")
                            ctype = str(resp.headers.get("content-type") or "").lower()
                            return cur_url, ctype, bytes(buf)
                    raise ValueError("Too many redirects")
            except (BlockedLinkError, OversizeLinkError, ValueError):
                raise
            except Exception as exc:
                last_exc = exc
                if attempt < retries:
                    time.sleep(0.05)
                    continue
                raise RuntimeError(str(last_exc or "Link fetch failed")) from exc
        raise RuntimeError(str(last_exc or "Link fetch failed"))

    def _find_cached_ready_link_locked(self, conn: sqlite3.Connection, url: str) -> dict[str, Any] | None:
        row = conn.execute(
            """
            SELECT * FROM satz_notes_links
            WHERE status = 'ready' AND (url = ? OR canonical_url = ?)
            ORDER BY fetched_at DESC
            LIMIT 1
            """,
            (url, url),
        ).fetchone()
        return dict(row) if row else None

    def _store_og_image(
        self,
        image_url: str,
        *,
        note_id: str,
        timeout_s: float,
        transport: httpx.BaseTransport | None,
        resolve_dns: bool,
    ) -> str:
        if not image_url or not self.notes._is_unlocked():
            return ""
        try:
            _final, _ctype, img_bytes = self._safe_fetch_bytes(
                image_url,
                max_bytes=MAX_LINK_IMAGE_BYTES,
                timeout_s=timeout_s,
                retries=0,
                transport=transport,
                resolve_dns=resolve_dns,
            )
            sniffed = _sniff_image_mime(img_bytes)
            if not sniffed:
                return ""
            _mime, ext = sniffed
            cleaned = _strip_image_exif(img_bytes, ext)
            brain_dir = self.notes._require_unlocked()
            clean_nid = re.sub(r"[^a-zA-Z0-9._-]", "_", (note_id or "").strip()).strip(".")
            folder = clean_nid or "links"
            digest = hashlib.sha256(image_url.encode("utf-8")).hexdigest()[:16]
            rel_path = f"Notes/assets/{folder}/link_{digest}{ext}"
            abs_path = self.notes._resolve_note_path(brain_dir, rel_path)
            abs_path.parent.mkdir(parents=True, exist_ok=True)
            abs_path.write_bytes(cleaned)
            return rel_path
        except Exception:
            return ""

    def parse_link(
        self,
        url: str,
        *,
        note_id: str = "",
        force_refresh: bool = False,
        timeout_s: float = DEFAULT_LINK_TIMEOUT_S,
        transport: httpx.BaseTransport | None = None,
        resolve_dns: bool = True,
    ) -> dict[str, Any]:
        """Parses a URL safely, reusing cached ready links or keeping failed cards with retry."""
        clean_url = str(url or "").strip()
        try:
            self.validate_url(clean_url, resolve_dns=resolve_dns)
        except BlockedLinkError as exc:
            return {"ok": False, "blocked": True, "url": clean_url, "error": str(exc)}

        if not self.notes._is_unlocked():
            raise PermissionError("Profile is locked.")

        now = time.time()
        host = (urllib.parse.urlsplit(clean_url).hostname or "").removeprefix("www.")

        if not force_refresh:
            with self.runtime.store_lock:
                self.notes.ensure_tables(self.runtime.store.db)
                cached = self._find_cached_ready_link_locked(self.runtime.store.db, clean_url)
            if cached:
                reused_id = f"lnk-{uuid.uuid4().hex[:12]}"
                rec = {
                    "link_id": reused_id,
                    "note_id": note_id,
                    "url": clean_url,
                    "canonical_url": cached.get("canonical_url") or clean_url,
                    "site": cached.get("site") or host,
                    "title": cached.get("title") or clean_url,
                    "description": cached.get("description") or "",
                    "image_rel_path": cached.get("image_rel_path") or "",
                    "snapshot_text": cached.get("snapshot_text") or "",
                    "status": "ready",
                    "error": "",
                    "fetched_at": float(cached.get("fetched_at") or now),
                    "created_at": now,
                    "reused": True,
                }
                if note_id:
                    self._attach_link_to_note(note_id, rec)
                else:
                    with self.runtime.store_lock:
                        self.sync_note_links_locked(self.runtime.store.db, note_id, [rec])
                        self.runtime.store.db.commit()
                return {"ok": True, "reused": True, "link": rec}

        link_id = f"lnk-{uuid.uuid4().hex[:12]}"
        try:
            final_url, ctype, raw_bytes = self._safe_fetch_bytes(
                clean_url,
                max_bytes=MAX_LINK_HTML_BYTES,
                timeout_s=timeout_s,
                retries=1,
                transport=transport,
                resolve_dns=resolve_dns,
            )
            if ctype and not any(tok in ctype for tok in ("html", "xhtml", "text/plain", "xml")):
                meta = {
                    "title": Path(urllib.parse.urlsplit(final_url).path).name or host or final_url,
                    "description": f"{ctype.split(';', 1)[0]}",
                    "site": host,
                    "canonical_url": final_url,
                    "image_url": "",
                    "snapshot_text": "",
                }
            else:
                html_text = raw_bytes.decode("utf-8", errors="replace")
                meta = extract_link_metadata(html_text, final_url)

            img_rel = self._store_og_image(
                meta.get("image_url") or "",
                note_id=note_id,
                timeout_s=timeout_s,
                transport=transport,
                resolve_dns=resolve_dns,
            )
            rec = {
                "link_id": link_id,
                "note_id": note_id,
                "url": clean_url,
                "canonical_url": meta["canonical_url"],
                "site": meta["site"],
                "title": meta["title"],
                "description": meta["description"],
                "image_rel_path": img_rel,
                "snapshot_text": meta["snapshot_text"],
                "status": "ready",
                "error": "",
                "fetched_at": time.time(),
                "created_at": now,
                "reused": False,
            }
        except BlockedLinkError as exc:
            return {"ok": False, "blocked": True, "url": clean_url, "error": str(exc)}
        except Exception as exc:
            rec = {
                "link_id": link_id,
                "note_id": note_id,
                "url": clean_url,
                "canonical_url": clean_url,
                "site": host,
                "title": clean_url,
                "description": "",
                "image_rel_path": "",
                "snapshot_text": "",
                "status": "failed",
                "error": str(exc)[:300],
                "fetched_at": time.time(),
                "created_at": now,
                "reused": False,
            }

        if note_id:
            self._attach_link_to_note(note_id, rec)
        else:
            with self.runtime.store_lock:
                self.notes.ensure_tables(self.runtime.store.db)
                self.runtime.store.db.execute(
                    """
                    INSERT OR REPLACE INTO satz_notes_links (
                        link_id, note_id, url, canonical_url, site, title, description,
                        image_rel_path, snapshot_text, status, error, fetched_at, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rec["link_id"],
                        "",
                        rec["url"],
                        rec["canonical_url"],
                        rec["site"],
                        rec["title"],
                        rec["description"],
                        rec["image_rel_path"],
                        rec["snapshot_text"],
                        rec["status"],
                        rec["error"],
                        rec["fetched_at"],
                        rec["created_at"],
                    ),
                )
                self.runtime.store.db.commit()

        return {"ok": rec["status"] == "ready", "link": rec, **({"error": rec["error"]} if rec["error"] else {})}

    def _attach_link_to_note(self, note_id: str, link_rec: dict[str, Any]) -> dict[str, Any] | None:
        detail = self.notes.get_note_detail(note_id)
        if not detail:
            return None
        blocks = list(detail.get("blocks") or [])
        if not blocks and detail.get("notes_body"):
            blocks = [{"type": "text", "text": detail["notes_body"]}]
        new_block = {
            "type": "link",
            "link_id": link_rec["link_id"],
            "url": link_rec["url"],
            "canonical_url": link_rec["canonical_url"],
            "site": link_rec["site"],
            "title": link_rec["title"],
            "description": link_rec["description"],
            "image_rel_path": link_rec["image_rel_path"],
            "snapshot_text": link_rec["snapshot_text"],
            "status": link_rec["status"],
            "error": link_rec.get("error") or "",
        }
        replaced = False
        for idx, blk in enumerate(blocks):
            if blk.get("type") == "link" and (
                blk.get("link_id") == link_rec["link_id"] or blk.get("url") == link_rec["url"]
            ):
                blocks[idx] = new_block
                replaced = True
                break
        if not replaced:
            blocks.append(new_block)
        return self.notes.update_note(
            detail["note_id"],
            blocks=blocks,
            schema_version=max(2, int(detail.get("schema_version") or 2)),
        )

    def sync_note_links_locked(
        self,
        conn: sqlite3.Connection,
        note_id: str,
        links: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Synchronizes link blocks extracted from Markdown into `satz_notes_links`."""
        now = time.time()
        existing_rows = {
            str(r["link_id"]): dict(r)
            for r in conn.execute("SELECT * FROM satz_notes_links WHERE note_id = ?", (note_id,)).fetchall()
        }
        existing_by_url = {
            str(r["url"]): dict(r)
            for r in existing_rows.values()
            if str(r.get("url") or "").strip()
        }

        kept_ids: set[str] = set()
        out: list[dict[str, Any]] = []
        for raw in links or []:
            url = str(raw.get("url") or "").strip()
            if not url:
                continue
            prev = existing_rows.get(str(raw.get("link_id") or "")) or existing_by_url.get(url) or {}
            link_id = str(raw.get("link_id") or prev.get("link_id") or f"lnk-{uuid.uuid4().hex[:12]}")
            kept_ids.add(link_id)
            canonical_url = str(raw.get("canonical_url") or prev.get("canonical_url") or url)
            parsed_host = urllib.parse.urlsplit(canonical_url or url).hostname or ""
            site = str(raw.get("site") or prev.get("site") or parsed_host.removeprefix("www."))
            title = str(raw.get("title") or prev.get("title") or url)
            description = str(raw.get("description") or prev.get("description") or "")
            image_rel_path = str(raw.get("image_rel_path") or prev.get("image_rel_path") or "")
            snapshot_text = str(raw.get("snapshot_text") or prev.get("snapshot_text") or "")
            status = str(raw.get("status") or prev.get("status") or "pending")
            error = str(raw.get("error") or prev.get("error") or "")
            fetched_at = float(raw.get("fetched_at") or prev.get("fetched_at") or 0.0)
            created_at = float(raw.get("created_at") or prev.get("created_at") or now)

            conn.execute(
                """
                INSERT INTO satz_notes_links (
                    link_id, note_id, url, canonical_url, site, title, description,
                    image_rel_path, snapshot_text, status, error, fetched_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(link_id) DO UPDATE SET
                    note_id = excluded.note_id,
                    url = excluded.url,
                    canonical_url = excluded.canonical_url,
                    site = excluded.site,
                    title = excluded.title,
                    description = excluded.description,
                    image_rel_path = excluded.image_rel_path,
                    snapshot_text = excluded.snapshot_text,
                    status = excluded.status,
                    error = excluded.error,
                    fetched_at = excluded.fetched_at
                """,
                (
                    link_id,
                    note_id,
                    url,
                    canonical_url,
                    site,
                    title,
                    description,
                    image_rel_path,
                    snapshot_text,
                    status,
                    error,
                    fetched_at,
                    created_at,
                ),
            )
            out.append(
                {
                    "link_id": link_id,
                    "note_id": note_id,
                    "url": url,
                    "canonical_url": canonical_url,
                    "site": site,
                    "title": title,
                    "description": description,
                    "image_rel_path": image_rel_path,
                    "snapshot_text": snapshot_text,
                    "status": status,
                    "error": error,
                    "fetched_at": fetched_at,
                    "created_at": created_at,
                }
            )

        for old_id in existing_rows:
            if old_id not in kept_ids:
                conn.execute("DELETE FROM satz_notes_links WHERE link_id = ?", (old_id,))
        return out

    def list_for_note_locked(self, conn: sqlite3.Connection, note_id: str) -> list[dict[str, Any]]:
        rows = conn.execute(
            "SELECT * FROM satz_notes_links WHERE note_id = ? ORDER BY created_at ASC",
            (note_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def delete_for_note_locked(self, conn: sqlite3.Connection, note_id: str) -> None:
        conn.execute("DELETE FROM satz_notes_links WHERE note_id = ?", (note_id,))
