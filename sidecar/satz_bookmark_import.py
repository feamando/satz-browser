"""Parses bookmarks from other browsers for `ob.import` (v0.42 v1.md §2.4, D7).

Formats: Chromium `Bookmarks` (JSON), Firefox `places.sqlite` (`moz_bookmarks` joined with `moz_places`),
Safari `Bookmarks.plist` (binary or XML, stdlib `plistlib`) and Netscape bookmark HTML (any browser's export).

- Explicit per source; never automatic. Satz never requests Full Disk Access: an unreadable Safari file is
  reported with ``needs_picker`` so the user can pick an exported file instead.
- The source is copied to a private temp dir, only the copy is read (SQLite ``mode=ro&immutable=1``), and the
  copy is deleted afterwards. The source is never opened for writing.
- Another browser's credential stores (`Login Data`, `logins.json`, `key4.db`, cookies) are refused by name.
- Output items are ``{title, url, folder_path}`` with ``folder_path`` a list of folder names below the browser's
  root containers; duplicates by URL plus folder are dropped, so a second parse of the same file is identical.
- Bookmarks live in the Rust `satz.db`: the sidecar only parses; the frontend writes the items through the existing
  Rust bookmark commands, idempotent by URL plus folder (`dev/versions/NOTES_v0.42.md`).
"""
from __future__ import annotations

import json
import os
import plistlib
import shutil
import sqlite3
import tempfile
import urllib.parse
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Iterable

from satz_browser_sources import detect_browser_sources, is_readable

MAX_JSON_BYTES = 64 * 1024 * 1024
MAX_SQLITE_BYTES = 1024 * 1024 * 1024
MAX_ITEMS = 50_000
MAX_DEPTH = 32
MAX_TITLE = 500
MAX_FOLDER = 200
MAX_URL = 4096
KINDS = ("chromium", "firefox", "safari", "html")
_BROWSER_KIND = {
    "chrome": "chromium", "edge": "chromium", "brave": "chromium", "arc": "chromium", "vivaldi": "chromium",
    "chromium": "chromium", "firefox": "firefox", "safari": "safari",
}
#: Never read, even when picked by hand: encrypted login stores, cookies, keys.
FORBIDDEN_NAMES = frozenset(
    {
        "login data", "login data for account", "login data-journal", "logins.json", "logins-backup.json",
        "key3.db", "key4.db", "signons.sqlite", "cookies", "cookies.sqlite", "cookies.binarycookies",
        "web data", "local state", "keychain-2.db", "cert9.db",
    }
)
_ALLOWED_SUFFIXES = frozenset({".json", ".sqlite", ".plist", ".html", ".htm", ""})
_URL_SCHEMES = ("http", "https")
_FIREFOX_ROOT_GUIDS = frozenset({"root________", "menu________", "toolbar_____", "unfiled_____", "mobile______", "tags________"})
_SAFARI_SKIP_TITLES = frozenset({"History"})
_SAFARI_READING_LIST = "com.apple.ReadingList"


class BookmarkImportError(ValueError):
    pass


# ---------------------------------------------------------------------------
# Item helpers
# ---------------------------------------------------------------------------


def _clean_text(raw: Any, cap: int) -> str:
    s = " ".join(str(raw or "").split())
    return "".join(ch for ch in s if ch.isprintable())[:cap].strip()


def _clean_url(raw: Any) -> str:
    u = str(raw or "").strip()
    if not u or len(u) > MAX_URL:
        return ""
    try:
        parts = urllib.parse.urlsplit(u)
    except ValueError:
        return ""
    if parts.scheme.lower() not in _URL_SCHEMES or not parts.netloc:
        return ""
    return u


class _Collector:
    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []
        self.seen: set[tuple[str, tuple[str, ...]]] = set()
        self.skipped = 0
        self.truncated = False

    def add(self, title: Any, url: Any, folder_path: Iterable[str]) -> None:
        if len(self.items) >= MAX_ITEMS:
            self.truncated = True
            return
        u = _clean_url(url)
        if not u:
            self.skipped += 1
            return
        fp = tuple(f for f in (_clean_text(x, MAX_FOLDER) for x in folder_path) if f)[:MAX_DEPTH]
        key = (u, fp)
        if key in self.seen:
            return
        self.seen.add(key)
        t = _clean_text(title, MAX_TITLE) or (urllib.parse.urlsplit(u).hostname or u)
        self.items.append({"title": t, "url": u, "folder_path": list(fp)})


# ---------------------------------------------------------------------------
# Readers (each reads an already-copied temp file)
# ---------------------------------------------------------------------------


def read_chromium(path: Path, col: _Collector) -> None:
    data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    roots = data.get("roots") if isinstance(data, dict) else None
    if not isinstance(roots, dict):
        raise BookmarkImportError("unrecognized Chromium bookmarks file")

    def walk(node: Any, folders: list[str], depth: int) -> None:
        if not isinstance(node, dict) or depth > MAX_DEPTH:
            return
        if node.get("type") == "url":
            col.add(node.get("name"), node.get("url"), folders)
            return
        for child in node.get("children") or []:
            sub = folders + [str(child.get("name") or "")] if isinstance(child, dict) and child.get("type") == "folder" else folders
            walk(child, sub, depth + 1)

    for key in ("bookmark_bar", "other", "synced"):
        walk(roots.get(key), [], 0)


def _open_ro_immutable(path: Path) -> sqlite3.Connection:
    uri = "file:" + urllib.parse.quote(str(path.resolve()).replace(os.sep, "/")) + "?mode=ro&immutable=1"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def read_firefox(path: Path, col: _Collector) -> None:
    conn = _open_ro_immutable(path)
    try:
        tables = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if not {"moz_bookmarks", "moz_places"} <= tables:
            raise BookmarkImportError("unrecognized Firefox places database")
        cols = {str(r[1]) for r in conn.execute("PRAGMA table_info('moz_bookmarks')")}
        guid_sel = "guid" if "guid" in cols else "'' AS guid"
        folders: dict[int, tuple[int, str, str]] = {}
        for r in conn.execute(f"SELECT id, parent, title, {guid_sel} FROM moz_bookmarks WHERE type = 2"):
            folders[int(r["id"])] = (int(r["parent"] or 0), str(r["title"] or ""), str(r["guid"] or ""))
        tags_root = next((fid for fid, (_, _, g) in folders.items() if g == "tags________"), None)

        def path_of(fid: int) -> list[str] | None:
            out: list[str] = []
            cur, hops = fid, 0
            while cur in folders and hops <= MAX_DEPTH:
                parent, title, guid = folders[cur]
                if cur == tags_root:
                    return None  # tag pseudo-folders are not bookmarks
                if guid in _FIREFOX_ROOT_GUIDS or parent == 0:
                    break
                out.append(title)
                cur, hops = parent, hops + 1
            return list(reversed(out))

        cache: dict[int, list[str] | None] = {}
        sql = """SELECT b.parent, b.title AS btitle, p.url, p.title AS ptitle FROM moz_bookmarks b
                 JOIN moz_places p ON p.id = b.fk WHERE b.type = 1 ORDER BY b.parent, b.position"""
        for r in conn.execute(sql):
            parent = int(r["parent"] or 0)
            if parent not in cache:
                cache[parent] = path_of(parent)
            fp = cache[parent]
            if fp is None:
                continue
            col.add(r["btitle"] or r["ptitle"], r["url"], fp)
    finally:
        conn.close()


def read_safari(path: Path, col: _Collector) -> None:
    with path.open("rb") as fh:
        data = plistlib.load(fh)
    if not isinstance(data, dict) or "Children" not in data:
        raise BookmarkImportError("unrecognized Safari bookmarks file")

    def walk(node: Any, folders: list[str], depth: int) -> None:
        if not isinstance(node, dict) or depth > MAX_DEPTH:
            return
        kind = str(node.get("WebBookmarkType") or "")
        if kind == "WebBookmarkTypeLeaf":
            title = (node.get("URIDictionary") or {}).get("title") if isinstance(node.get("URIDictionary"), dict) else ""
            col.add(title or node.get("Title"), node.get("URLString"), folders)
            return
        if kind == "WebBookmarkTypeList":
            for child in node.get("Children") or []:
                if not isinstance(child, dict):
                    continue
                if child.get("WebBookmarkType") == "WebBookmarkTypeList":
                    title = str(child.get("Title") or "")
                    if depth == 0 and title in _SAFARI_SKIP_TITLES:
                        continue
                    if depth == 0 and title in ("BookmarksBar", "BookmarksMenu"):
                        walk(child, folders, depth + 1)
                    elif depth == 0 and title == _SAFARI_READING_LIST:
                        walk(child, folders + ["Reading List"], depth + 1)
                    else:
                        walk(child, folders + [title], depth + 1)
                else:
                    walk(child, folders, depth + 1)

    walk(data, [], 0)


class _NetscapeParser(HTMLParser):
    def __init__(self, col: _Collector) -> None:
        super().__init__(convert_charrefs=True)
        self.col = col
        self.stack: list[str | None] = []
        self.pending: str | None = None
        self._h3: list[str] | None = None
        self._h3_root = False
        self._a: tuple[str, list[str]] | None = None

    def folders(self) -> list[str]:
        return [f for f in self.stack if f]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        a = {k.lower(): (v or "") for k, v in attrs}
        if t == "dt":
            self.pending = None  # an empty folder (H3 without DL) never names a later list
        elif t == "h3":
            self._h3 = []
            self._h3_root = bool(a.get("personal_toolbar_folder") or a.get("unfiled_bookmarks_folder"))
        elif t == "a":
            self._a = (a.get("href", ""), [])
        elif t == "dl":
            self.stack.append(self.pending)
            self.pending = None

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "h3" and self._h3 is not None:
            # Toolbar / unfiled roots are containers, like the Chromium and Firefox roots: no folder level.
            self.pending = "" if self._h3_root else "".join(self._h3)
            self._h3 = None
        elif t == "a" and self._a is not None:
            href, parts = self._a
            self.col.add("".join(parts), href, self.folders())
            self._a = None
        elif t == "dl" and self.stack:
            self.stack.pop()

    def handle_data(self, data: str) -> None:
        if self._h3 is not None:
            self._h3.append(data)
        elif self._a is not None:
            self._a[1].append(data)


def read_netscape_html(path: Path, col: _Collector) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    if "<dl" not in text.lower() and "netscape-bookmark-file" not in text.lower():
        raise BookmarkImportError("unrecognized bookmarks HTML")
    p = _NetscapeParser(col)
    p.feed(text)
    p.close()


_READERS = {"chromium": read_chromium, "firefox": read_firefox, "safari": read_safari, "html": read_netscape_html}


# ---------------------------------------------------------------------------
# Detection and entry points
# ---------------------------------------------------------------------------


def detect_kind(path: Path) -> str | None:
    with path.open("rb") as fh:
        head = fh.read(512)
    if head.startswith(b"SQLite format 3\x00"):
        return "firefox"
    if head.startswith(b"bplist00"):
        return "safari"
    low = head.lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if low.startswith(b"<?xml") and b"<plist" in head.lower():
        return "safari"
    if low.startswith(b"{"):
        return "chromium"
    if b"netscape-bookmark-file" in low or low.startswith(b"<!doctype") or b"<dl" in low or b"<html" in low:
        return "html"
    return None


def _check_source(src: Path) -> None:
    if src.name.lower() in FORBIDDEN_NAMES:
        raise BookmarkImportError("refused: not a bookmarks file")
    if src.suffix.lower() not in _ALLOWED_SUFFIXES and src.name not in ("Bookmarks",):
        raise BookmarkImportError("unsupported file")
    if not src.is_file():
        raise BookmarkImportError("file not found")
    limit = MAX_SQLITE_BYTES if src.suffix.lower() == ".sqlite" else MAX_JSON_BYTES
    if src.stat().st_size > limit:
        raise BookmarkImportError("file too large")


def parse_bookmarks_file(source_path: str | os.PathLike[str], *, kind: str | None = None) -> dict[str, Any]:
    """Copies the source to temp, parses the copy, deletes the copy. Returns ``{ok, kind, items, ...}``."""
    src = Path(source_path)
    try:
        _check_source(src)
    except BookmarkImportError as e:
        return {"ok": False, "error": str(e)}
    if not is_readable(src):
        return {"ok": False, "error": "not_readable", "needs_picker": True}
    tmp_dir = Path(tempfile.mkdtemp(prefix="satz_bm_import_"))
    try:
        copy = tmp_dir / ("source" + src.suffix.lower())
        shutil.copyfile(src, copy)
        detected = detect_kind(copy)
        if detected is None or (kind and kind != detected):
            return {"ok": False, "error": "unrecognized bookmarks file"}
        col = _Collector()
        try:
            _READERS[detected](copy, col)
        except BookmarkImportError as e:
            return {"ok": False, "error": str(e)}
        except (ValueError, sqlite3.DatabaseError, plistlib.InvalidFileException, UnicodeDecodeError):
            return {"ok": False, "error": "unreadable bookmarks file"}
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    folders = sorted({tuple(i["folder_path"]) for i in col.items if i["folder_path"]})
    return {
        "ok": True,
        "kind": detected,
        "items": col.items,
        "count": len(col.items),
        "folders": len(folders),
        "has_folders": bool(folders),
        "skipped": col.skipped,
        "truncated": col.truncated,
    }


def list_bookmark_import_sources(
    *, home: str | None = None, platform: str | None = None, env: dict[str, str] | None = None
) -> list[dict[str, Any]]:
    """`GET /bookmarks/import/sources`: ``{id, browser, label, profile, kind, readable, needs_picker}`` (no paths)."""
    out = []
    for s in detect_browser_sources(home=home, platform=platform, env=env):
        bm = (s.get("paths") or {}).get("bookmarks")
        if s.get("browser") == "safari" and not bm:
            bm = str(Path(home or Path.home()) / "Library" / "Safari" / "Bookmarks.plist")
        if not bm:
            continue
        readable = Path(bm).is_file() and is_readable(bm)
        out.append(
            {
                "id": s["id"],
                "browser": s["browser"],
                "label": s.get("label") or s["browser"],
                "profile": s.get("profile") or "",
                "kind": _BROWSER_KIND.get(s["browser"], "html"),
                "kinds": ["bookmarks"],
                "readable": bool(readable),
                "needs_picker": bool(not readable),
            }
        )
    return out


def default_folder_hint(browser_label: str) -> dict[str, Any]:
    """i18n hint for items without folders ("Imported from <browser>", v1.md §2.4)."""
    return {"i18n_key": "onboard.import.from_browser", "params": {"browser": browser_label}}


def parse_from_request(
    data: dict[str, Any], *, home: str | None = None, platform: str | None = None, env: dict[str, str] | None = None
) -> dict[str, Any]:
    """`POST /bookmarks/import/parse`: ``{source_id}`` (detected sources only) or ``{path, kind?}`` from the picker."""
    sid = str(data.get("source_id") or "").strip()
    if sid:
        for s in detect_browser_sources(home=home, platform=platform, env=env):
            if s["id"] != sid:
                continue
            bm = (s.get("paths") or {}).get("bookmarks")
            if not bm:
                return {"ok": False, "error": "no bookmarks for this source"}
            res = parse_bookmarks_file(bm, kind=_BROWSER_KIND.get(s["browser"]))
            if res.get("ok"):
                res["browser"] = s["browser"]
                res["default_folder"] = default_folder_hint(s.get("label") or s["browser"])
            return res
        return {"ok": False, "error": "unknown source"}
    path = str(data.get("path") or "").strip()
    if not path:
        return {"ok": False, "error": "source_id or path required"}
    kind = str(data.get("kind") or "").strip().lower() or None
    if kind and kind not in KINDS:
        return {"ok": False, "error": "unsupported kind"}
    res = parse_bookmarks_file(path, kind=kind)
    if res.get("ok"):
        label = str(data.get("browser_label") or "").strip()[:40]
        res["default_folder"] = default_folder_hint(label) if label else {"i18n_key": "onboard.import.from_file", "params": {}}
    return res
