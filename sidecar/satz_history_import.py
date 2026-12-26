"""Imports history from Chromium-family browsers, Firefox and Safari (v1.md §2.8, D8).

- Explicit per source; never automatic.
- The source file is copied to a private temp dir, the copy is opened ``mode=ro&immutable=1``,
  and the copy is deleted afterwards. The source is never opened for writing.
- Last N days (default 90) as transition ``import``; idempotent; 5,000-row batches.
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
import time
import urllib.parse
from pathlib import Path
from typing import Any, Iterator

from satz_browser_sources import detect_browser_sources, is_readable

CHROMIUM_EPOCH_OFFSET = 11644473600.0  # seconds between 1601-01-01 and 1970-01-01
SAFARI_EPOCH_OFFSET = 978307200.0  # seconds between 1970-01-01 and 2001-01-01
MAX_SOURCE_BYTES = 2 * 1024 * 1024 * 1024
FAMILIES = ("chromium", "firefox", "safari")
_BROWSER_FAMILY = {
    "chrome": "chromium", "edge": "chromium", "brave": "chromium", "arc": "chromium", "vivaldi": "chromium",
    "chromium": "chromium", "firefox": "firefox", "safari": "safari",
}


def list_import_sources(*, home: str | None = None, platform: str | None = None, env: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """`GET /history/import/sources` shape: `{id, browser, profile, kinds, readable, needs_picker}`."""
    out = []
    for s in detect_browser_sources(home=home, platform=platform, env=env):
        hist = (s.get("paths") or {}).get("history")
        if not hist:
            continue
        readable = Path(hist).is_file() and is_readable(hist)
        out.append(
            {
                "id": s["id"],
                "browser": s["browser"],
                "label": s.get("label") or s["browser"],
                "profile": s.get("profile") or "",
                "kinds": ["history"],
                "readable": bool(readable),
                "needs_picker": bool(s["browser"] == "safari" and not readable),
            }
        )
    return out


def _copy_to_temp(src: Path) -> tuple[Path, Path]:
    tmp_dir = Path(tempfile.mkdtemp(prefix="satz_hist_import_"))
    dst = tmp_dir / "source.sqlite"
    shutil.copyfile(src, dst)
    return tmp_dir, dst


def _open_ro_immutable(path: Path) -> sqlite3.Connection:
    uri = "file:" + urllib.parse.quote(str(path.resolve()).replace(os.sep, "/")) + "?mode=ro&immutable=1"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def _cols(conn: sqlite3.Connection, table: str) -> set[str]:
    return {str(r[1]) for r in conn.execute(f"PRAGMA table_info('{table}')")}


def detect_family(conn: sqlite3.Connection) -> str | None:
    t = _tables(conn)
    if {"urls", "visits"} <= t:
        return "chromium"
    if {"moz_places", "moz_historyvisits"} <= t:
        return "firefox"
    if {"history_items", "history_visits"} <= t:
        return "safari"
    return None


# ---------------------------------------------------------------------------
# Readers (yield `{url, title, ts, typed}`)
# ---------------------------------------------------------------------------


def read_chromium(conn: sqlite3.Connection, cutoff: float) -> tuple[Iterator[dict[str, Any]], list[dict[str, Any]]]:
    since = int((cutoff + CHROMIUM_EPOCH_OFFSET) * 1_000_000)
    has_hidden = "hidden" in _cols(conn, "urls")

    def _visits() -> Iterator[dict[str, Any]]:
        sql = f"""SELECT u.url, u.title, v.visit_time, v.transition FROM visits v JOIN urls u ON u.id = v.url
                  WHERE v.visit_time >= ? {'AND u.hidden = 0' if has_hidden else ''} ORDER BY v.visit_time"""
        for r in conn.execute(sql, (since,)):
            tr = int(r["transition"] or 0)
            core = tr & 0xFF
            if core in (3, 4):  # subframes
                continue
            is_redirect = bool(tr & 0xC0000000)
            chain_end = bool(tr & 0x20000000)
            if is_redirect and not chain_end:
                continue
            yield {
                "url": str(r["url"] or ""),
                "title": str(r["title"] or ""),
                "ts": float(r["visit_time"]) / 1_000_000.0 - CHROMIUM_EPOCH_OFFSET,
                "typed": core == 1,
            }

    queries: list[dict[str, Any]] = []
    if "keyword_search_terms" in _tables(conn):
        for r in conn.execute(
            """SELECT k.term, u.last_visit_time FROM keyword_search_terms k JOIN urls u ON u.id = k.url_id
               WHERE u.last_visit_time >= ?""",
            (since,),
        ):
            queries.append(
                {"query": str(r["term"] or ""), "route": "web_search",
                 "ts": float(r["last_visit_time"]) / 1_000_000.0 - CHROMIUM_EPOCH_OFFSET, "count": 1}
            )
    return _visits(), queries


def read_firefox(conn: sqlite3.Connection, cutoff: float) -> tuple[Iterator[dict[str, Any]], list[dict[str, Any]]]:
    since = int(cutoff * 1_000_000)
    has_hidden = "hidden" in _cols(conn, "moz_places")

    def _visits() -> Iterator[dict[str, Any]]:
        sql = f"""SELECT p.url, p.title, v.visit_date, v.visit_type FROM moz_historyvisits v
                  JOIN moz_places p ON p.id = v.place_id WHERE v.visit_date >= ? {'AND p.hidden = 0' if has_hidden else ''}
                  ORDER BY v.visit_date"""
        for r in conn.execute(sql, (since,)):
            vt = int(r["visit_type"] or 1)
            if vt in (4, 7, 8):  # embed, download, framed link
                continue
            yield {"url": str(r["url"] or ""), "title": str(r["title"] or ""),
                   "ts": float(r["visit_date"]) / 1_000_000.0, "typed": vt == 2}

    return _visits(), []


def read_safari(conn: sqlite3.Connection, cutoff: float) -> tuple[Iterator[dict[str, Any]], list[dict[str, Any]]]:
    since = cutoff - SAFARI_EPOCH_OFFSET
    vcols = _cols(conn, "history_visits")
    conds = ["v.visit_time >= ?"]
    if "load_successful" in vcols:
        conds.append("v.load_successful = 1")
    if "redirect_destination" in vcols:
        conds.append("v.redirect_destination IS NULL")
    title_col = "v.title" if "title" in vcols else "''"

    def _visits() -> Iterator[dict[str, Any]]:
        sql = f"""SELECT i.url, {title_col} AS title, v.visit_time FROM history_visits v
                  JOIN history_items i ON i.id = v.history_item WHERE {' AND '.join(conds)} ORDER BY v.visit_time"""
        for r in conn.execute(sql, (since,)):
            yield {"url": str(r["url"] or ""), "title": str(r["title"] or ""),
                   "ts": float(r["visit_time"]) + SAFARI_EPOCH_OFFSET, "typed": False}

    return _visits(), []


_READERS = {"chromium": read_chromium, "firefox": read_firefox, "safari": read_safari}


def import_history_file(
    runtime: Any,
    source_path: str | os.PathLike[str],
    *,
    family: str | None = None,
    days: int = 90,
    now: float | None = None,
    batch_size: int = 5000,
) -> dict[str, Any]:
    """Copies, opens read-only + immutable, imports in batches, deletes the copy."""
    hist = getattr(runtime, "history", None)
    if hist is None:
        return {"ok": False, "error": "history unavailable"}
    ok, why = hist.can_record_history()
    if not ok:
        return {"ok": True, "skipped": why, "imported": {"urls": 0, "visits": 0, "queries": 0}}
    src = Path(source_path)
    if not src.is_file():
        return {"ok": False, "error": "file not found"}
    if src.stat().st_size > MAX_SOURCE_BYTES:
        return {"ok": False, "error": "file too large"}
    if not is_readable(src):
        return {"ok": False, "error": "not_readable", "needs_picker": True}
    t_now = float(now if now is not None else time.time())
    cutoff = t_now - max(1, int(days or 90)) * 86400.0
    tmp_dir, copy_path = _copy_to_temp(src)
    totals = {"urls": 0, "visits": 0, "queries": 0}
    skipped = 0
    fam = family
    t0 = time.perf_counter()
    try:
        conn = _open_ro_immutable(copy_path)
        try:
            detected = detect_family(conn)
            if detected is None or (fam and fam != detected):
                return {"ok": False, "error": "unrecognized history database"}
            fam = detected
            visits_iter, queries = _READERS[fam](conn, cutoff)
            chunk: list[dict[str, Any]] = []
            for v in visits_iter:
                chunk.append(v)
                if len(chunk) >= batch_size:
                    res = hist.import_visits(chunk, (), family=fam, emit=False)
                    _acc(totals, res)
                    skipped += int(res.get("skipped") or 0)
                    chunk = []
            res = hist.import_visits(chunk, queries, family=fam, emit=False)
            _acc(totals, res)
            skipped += int(res.get("skipped") or 0)
        finally:
            conn.close()
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    secs = round(time.perf_counter() - t0, 3)
    hist._telemetry("import", {"family": fam or "unknown", **totals, "skipped": skipped, "seconds": secs})
    return {"ok": True, "family": fam, "imported": totals, "skipped": skipped, "seconds": secs}


def _acc(totals: dict[str, int], res: dict[str, Any]) -> None:
    imp = res.get("imported") or {}
    for k in totals:
        totals[k] += int(imp.get(k) or 0)


def import_from_request(runtime: Any, data: dict[str, Any], *, home: str | None = None) -> dict[str, Any]:
    """`POST /history/import`: `{source_id}` (detected sources only) or `{browser, path}` from the file picker."""
    days = int(data.get("days") or 90)
    sid = str(data.get("source_id") or "").strip()
    if sid:
        for s in detect_browser_sources(home=home):
            if s["id"] == sid and (s.get("paths") or {}).get("history"):
                return import_history_file(runtime, s["paths"]["history"], family=_BROWSER_FAMILY.get(s["browser"]), days=days)
        return {"ok": False, "error": "unknown source"}
    path = str(data.get("path") or "").strip()
    browser = str(data.get("browser") or "").strip().lower()
    if not path:
        return {"ok": False, "error": "source_id or path required"}
    p = Path(path)
    if p.name not in ("History", "places.sqlite", "History.db") and p.suffix.lower() not in (".db", ".sqlite"):
        return {"ok": False, "error": "unsupported file"}
    return import_history_file(runtime, p, family=_BROWSER_FAMILY.get(browser), days=days)
