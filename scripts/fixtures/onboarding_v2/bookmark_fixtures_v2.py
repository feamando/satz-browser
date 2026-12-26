#!/usr/bin/env python3
"""Synthetic bookmark fixtures for v0.42 `ob.import` (`sidecar/test_bookmark_import.py`).

Writes a Chromium `Bookmarks` JSON, a Firefox `places.sqlite`, a Safari `Bookmarks.plist` (binary) and a Netscape
bookmark HTML file into a target directory, laid out like real browser profiles under a fake home. Every site is
invented (`.example` names); nothing is read from a real browser.

Usage: python3 scripts/fixtures/onboarding_v2/bookmark_fixtures_v2.py <out_dir>
"""
from __future__ import annotations

import json
import plistlib
import sqlite3
import sys
from pathlib import Path

#: (folder path below the root containers, title, url). The duplicate row checks URL+folder dedup.
BOOKMARKS: list[tuple[tuple[str, ...], str, str]] = [
    ((), "Quillmoor Daily", "https://quillmoor.example/daily"),
    (("Work",), "Tessaract Board", "https://tessaract.example/board"),
    (("Work", "Docs"), "Brindle API reference", "https://docs.brindle.example/api"),
    (("Recipes",), "Saffron & Salt", "https://saffron-salt.example/soup?x=1&y=2"),
    (("Recipes",), "Saffron & Salt", "https://saffron-salt.example/soup?x=1&y=2"),
]
#: Entries every reader must skip (non-web schemes).
SKIPPED: list[tuple[tuple[str, ...], str, str]] = [((), "Bookmarklet", "javascript:alert(1)")]
UNIQUE_COUNT = 4


def _chromium(out: Path) -> Path:
    def folder(name: str, children: list) -> dict:
        return {"type": "folder", "name": name, "children": children, "id": "0"}

    def build(rows) -> list:
        root: list = []
        for fp, title, url in rows:
            cur = root
            for name in fp:
                nxt = next((c for c in cur if c.get("type") == "folder" and c["name"] == name), None)
                if nxt is None:
                    nxt = folder(name, [])
                    cur.append(nxt)
                cur = nxt["children"]
            cur.append({"type": "url", "name": title, "url": url, "id": "0"})
        return root

    data = {
        "checksum": "0",
        "roots": {
            "bookmark_bar": folder("Bookmarks bar", build(BOOKMARKS + SKIPPED)),
            "other": folder("Other bookmarks", []),
            "synced": folder("Mobile bookmarks", []),
        },
        "version": 1,
    }
    p = out / "Library/Application Support/Google/Chrome/Default/Bookmarks"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2), encoding="utf-8")
    (p.parent.parent / "Local State").write_text(
        json.dumps({"profile": {"info_cache": {"Default": {"name": "Fixture Person"}}}}), encoding="utf-8"
    )
    return p


def _firefox(out: Path) -> Path:
    p = out / "Library/Application Support/Firefox/Profiles/abcd1234.default-release/places.sqlite"
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.exists():
        p.unlink()
    conn = sqlite3.connect(p)
    conn.executescript(
        """
        CREATE TABLE moz_places (id INTEGER PRIMARY KEY, url TEXT, title TEXT);
        CREATE TABLE moz_bookmarks (id INTEGER PRIMARY KEY, type INTEGER, fk INTEGER, parent INTEGER,
                                    position INTEGER, title TEXT, guid TEXT);
        CREATE TABLE moz_historyvisits (id INTEGER PRIMARY KEY, place_id INTEGER, visit_date INTEGER);
        INSERT INTO moz_bookmarks (id, type, fk, parent, position, title, guid) VALUES
          (1, 2, NULL, 0, 0, '', 'root________'),
          (2, 2, NULL, 1, 0, 'menu', 'menu________'),
          (3, 2, NULL, 1, 1, 'toolbar', 'toolbar_____'),
          (4, 2, NULL, 1, 2, 'tags', 'tags________'),
          (5, 2, NULL, 1, 3, 'unfiled', 'unfiled_____');
        """
    )
    folder_ids: dict[tuple[str, ...], int] = {(): 3}
    next_id, next_place = 10, 1
    for fp, title, url in BOOKMARKS + SKIPPED:
        for i in range(1, len(fp) + 1):
            key = fp[:i]
            if key not in folder_ids:
                conn.execute(
                    "INSERT INTO moz_bookmarks (id, type, parent, position, title, guid) VALUES (?, 2, ?, 0, ?, ?)",
                    (next_id, folder_ids[key[:-1]], key[-1], f"fold{next_id:08d}"),
                )
                folder_ids[key] = next_id
                next_id += 1
        conn.execute("INSERT INTO moz_places (id, url, title) VALUES (?, ?, ?)", (next_place, url, title))
        conn.execute(
            "INSERT INTO moz_bookmarks (id, type, fk, parent, position, title, guid) VALUES (?, 1, ?, ?, 0, ?, ?)",
            (next_id, next_place, folder_ids[fp], title, f"book{next_id:08d}"),
        )
        next_id, next_place = next_id + 1, next_place + 1
    # A tag entry (child of a tag folder) must not appear as a bookmark.
    conn.execute("INSERT INTO moz_bookmarks (id, type, parent, position, title, guid) VALUES (90, 2, 4, 0, 'fixture-tag', 'tagf00000090')")
    conn.execute("INSERT INTO moz_bookmarks (id, type, fk, parent, position, title, guid) VALUES (91, 1, 1, 90, 0, NULL, 'tagb00000091')")
    conn.commit()
    conn.close()
    return p


def _safari(out: Path) -> Path:
    def leaf(title: str, url: str) -> dict:
        return {"WebBookmarkType": "WebBookmarkTypeLeaf", "URLString": url, "URIDictionary": {"title": title}}

    def lst(title: str, children: list) -> dict:
        return {"WebBookmarkType": "WebBookmarkTypeList", "Title": title, "Children": children}

    bar: list = []
    for fp, title, url in BOOKMARKS + SKIPPED:
        cur = bar
        for name in fp:
            nxt = next((c for c in cur if c.get("WebBookmarkType") == "WebBookmarkTypeList" and c["Title"] == name), None)
            if nxt is None:
                nxt = lst(name, [])
                cur.append(nxt)
            cur = nxt["Children"]
        cur.append(leaf(title, url))
    data = lst("", [lst("History", []), lst("BookmarksBar", bar), lst("BookmarksMenu", [])])
    p = out / "Library/Safari/Bookmarks.plist"
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("wb") as fh:
        plistlib.dump(data, fh, fmt=plistlib.FMT_BINARY)
    return p


def _netscape(out: Path) -> Path:
    def esc(s: str) -> str:
        return s.replace("&", "&amp;").replace("<", "&lt;").replace('"', "&quot;")

    lines = [
        "<!DOCTYPE NETSCAPE-Bookmark-file-1>",
        '<META HTTP-EQUIV="Content-Type" CONTENT="text/html; charset=UTF-8">',
        "<TITLE>Bookmarks</TITLE>",
        "<H1>Bookmarks</H1>",
        "<DL><p>",
        '    <DT><H3 PERSONAL_TOOLBAR_FOLDER="true">Bookmarks bar</H3>',
        "    <DL><p>",
    ]

    def emit(prefix: tuple[str, ...], depth: int) -> None:
        pad = "    " * (depth + 2)
        for fp, title, url in BOOKMARKS + SKIPPED:
            if fp == prefix:
                lines.append(f'{pad}<DT><A HREF="{esc(url)}" ADD_DATE="0">{esc(title)}</A>')
        children = sorted({fp[len(prefix)] for fp, _, _ in BOOKMARKS if len(fp) > len(prefix) and fp[: len(prefix)] == prefix})
        for name in children:
            lines.append(f"{pad}<DT><H3>{esc(name)}</H3>")
            lines.append(f"{pad}<DL><p>")
            emit(prefix + (name,), depth + 1)
            lines.append(f"{pad}</DL><p>")

    emit((), 0)
    lines += ["    <DT><H3>Empty folder</H3>", "    </DL><p>", "</DL><p>", ""]
    p = out / "exports/bookmarks_export.html"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(lines), encoding="utf-8")
    return p


def build_all(out_dir: str | Path) -> dict[str, Path]:
    """Writes every fixture under `out_dir` (a fake home) and returns `{kind: path}`."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    return {"chromium": _chromium(out), "firefox": _firefox(out), "safari": _safari(out), "html": _netscape(out)}


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    for k, v in build_all(sys.argv[1]).items():
        print(f"{k}: {v}")
