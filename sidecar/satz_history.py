"""Per-profile browsing history, searches/requests, frecency and autosuggest (v0.41).

Everything lives in the active profile's `planck_store.sqlite` (``:memory:`` while locked).
History never feeds the v0.40 profile model or the feed (D3), and nothing here is sent to
telemetry except counts (v1.md §2.9).
"""
from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import threading
import time
import unicodedata
import urllib.parse
from typing import Any, Callable, Iterable

from satz_safe_fetch import safe_fetch
from satz_scrubber import EMAIL_RE, scrub_secrets
from satz_sensitive import classify_sensitive_domain, is_sensitive_signal

# ---------------------------------------------------------------------------
# Flags, defaults and D11 numbers
# ---------------------------------------------------------------------------

#: `history.v1` default (D10). On since M10 (2026-12-26); the owner accepted query recall@3 0.853.
HISTORY_V1_DEFAULT = True

DAY = 86400.0

#: Frecency age buckets (days, weight) and fallback weight (v1.md §2.3).
AGE_BUCKETS: tuple[tuple[float, float], ...] = ((4.0, 100.0), (14.0, 70.0), (31.0, 50.0), (90.0, 30.0))
AGE_OLDER_WEIGHT = 10.0
#: M3 tuning against the replay benchmark (NOTES_v0.41 §4.1): typed 2.0 -> 6.0, link 1.0 -> 0.6.
TRANSITION_BONUS: dict[str, float] = {
    "typed": 6.0,
    "suggestion": 1.5,
    "bookmark": 1.4,
    "link": 0.6,
    "spa": 0.6,
    "back_forward": 0.5,
    "reload": 0.2,
    "agent": 0.25,
    "import": 0.8,
    "redirect": 0.0,
}
ROUTE_BONUS: dict[str, float] = {
    "web_search": 1.0,
    "ask": 1.0,
    "brain": 0.9,
    "news": 0.8,
    "notes": 0.8,
    "mail": 0.6,
    "command": 1.2,
}
FRECENCY_VISITS = 10
DWELL_BONUS_MS = 30_000
DWELL_BONUS = 1.10
BOOKMARK_BONUS = 1.20

#: Suggestion caps (D11).
CAP_TOP_HIT = 1
CAP_QUERIES = 3
CAP_PAGES = 4
CAP_ADDRESS = 8
TOP_HIT_MIN_SCORE = 1.0
#: Collapse one query text across routes into one row. Off: the benchmark showed (query, route) recall@3
#: 0.787 without collapsing vs 0.607 with it (NOTES_v0.41 §4.1), and Enter re-runs the row's own route.
QUERY_COLLAPSE_ROUTES = False
CANDIDATE_POOL = 2000

#: Inline completion thresholds (v1.md §2.4).
INLINE_MIN_TYPED = 1
INLINE_MIN_VISITS = 3
INLINE_URL_MIN_TYPED = 2

#: D5: sensitive rows need a host/title match of at least this many characters.
SENSITIVE_MIN_CHARS = 4

CLOSED_TABS_CAP = 50
REMOTE_RATE_LIMIT_SECS = 0.150
REMOTE_CACHE_TTL_SECS = 600.0
IMPORT_BATCH = 5000

TRANSITIONS = frozenset(TRANSITION_BONUS.keys())
QUERY_ROUTES = frozenset(ROUTE_BONUS.keys())
RETENTION_CHOICES = (30, 90, 365, 0)  # 0 == forever
CLEAR_RANGES: dict[str, float | None] = {
    "hour": 3600.0,
    "day": DAY,
    "week": 7 * DAY,
    "month": 28 * DAY,
    "all": None,
}
CLEAR_KINDS = ("pages", "queries", "closed")

SEARCH_ENGINES: dict[str, dict[str, str]] = {
    "duckduckgo": {"search": "https://duckduckgo.com/?q={q}", "suggest": "https://duckduckgo.com/ac/?q={q}&type=list"},
    "google": {"search": "https://www.google.com/search?q={q}", "suggest": "https://suggestqueries.google.com/complete/search?client=firefox&q={q}"},
    "bing": {"search": "https://www.bing.com/search?q={q}", "suggest": "https://api.bing.com/osjson.aspx?query={q}"},
    "brave": {"search": "https://search.brave.com/search?q={q}", "suggest": "https://search.brave.com/api/suggest?q={q}"},
    "startpage": {"search": "https://www.startpage.com/do/search?q={q}", "suggest": "https://www.startpage.com/osuggestions?q={q}"},
    "ecosia": {"search": "https://www.ecosia.org/search?q={q}", "suggest": "https://ac.ecosia.org/autocomplete?q={q}&type=list"},
    # Kagi suggestions need an account session; Satz never sends cookies, so it stays empty.
    "kagi": {"search": "https://kagi.com/search?q={q}", "suggest": ""},
}

SETTINGS_DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "retention_days": 90,
    "suggest_pages": True,
    "suggest_queries": True,
    "hide_sensitive": True,
    "search_engine": "duckduckgo",
    "remote_suggest": False,
    # v0.44 D3: agent web search may use the user's own webview session for Kagi only (default off).
    "agent_kagi_session": False,
}
SETTINGS_META_KEYS: dict[str, str] = {
    "enabled": "history.enabled",
    "retention_days": "history.retention_days",
    "suggest_pages": "history.suggest_pages",
    "suggest_queries": "history.suggest_queries",
    "hide_sensitive": "history.hide_sensitive",
    "search_engine": "search.engine",
    "remote_suggest": "search.remote_suggest",
    "agent_kagi_session": "search.agent_kagi_session",
}
META_FLAG = "history.v1"
META_BOOTSTRAP = "history.bootstrap_legacy"
META_LAST_MAINT = "history.maintenance_at"

#: hist_urls.hidden values: 0 visible, 1 system hidden (redirect/error), 2 removed by the user (Shift+Delete).
HIDDEN_SYSTEM = 1
HIDDEN_USER = 2

# ---------------------------------------------------------------------------
# URL / query normalization
# ---------------------------------------------------------------------------

_TRACKING_PARAM_EXACT = frozenset(
    {
        "fbclid", "gclid", "dclid", "gclsrc", "msclkid", "yclid", "igshid", "mc_cid", "mc_eid", "_ga", "_gl",
        "_hsenc", "_hsmi", "mkt_tok", "ref_src", "spm", "wickedid", "twclid", "ttclid", "srsltid", "oly_anon_id",
        "oly_enc_id", "vero_conv", "vero_id", "si",
    }
)
_TRACKING_PARAM_PREFIX = ("utm_", "pk_", "piwik_", "matomo_", "hsa_")
_TOKEN_SPLIT_RE = re.compile(r"[^0-9a-zÀ-\uffff]+")
_WORD_RE = re.compile(r"[0-9A-Za-zÀ-\uffff]+")
_WS_RE = re.compile(r"\s+")
_URL_LIKE_RE = re.compile(
    r"^(?:[a-z][a-z0-9+.-]*://\S*|(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}(?::\d+)?(?:[/?#]\S*)?|localhost(?::\d+)?(?:/\S*)?|\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?(?:/\S*)?)$",
    re.I,
)
_EXCLUDED_ORIGINS = frozenset({"settings", "news_settings", "passwords"})


def _is_tracking_param(key: str) -> bool:
    k = key.lower()
    return k in _TRACKING_PARAM_EXACT or k.startswith(_TRACKING_PARAM_PREFIX)


def canonicalize_url(raw_url: str) -> dict[str, str] | None:
    """Returns ``{url_norm, url, host, etld1, bare}`` or None for excluded schemes / invalid URLs.

    - scheme + host lowercased, default ports dropped, credentials dropped, fragment dropped;
    - tracking parameters stripped; secret-looking parameters scrubbed (`satz_scrubber.scrub_secrets`).
    """
    s = str(raw_url or "").strip()
    if not s or len(s) > 8192 or any(ord(c) < 32 for c in s):
        return None
    try:
        parts = urllib.parse.urlsplit(s)
    except ValueError:
        return None
    scheme = (parts.scheme or "").lower()
    if scheme not in ("http", "https"):
        return None
    try:
        host = (parts.hostname or "").lower().rstrip(".")
        port = parts.port
    except ValueError:
        return None
    if not host:
        return None
    if (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        port = None
    host_fmt = f"[{host}]" if ":" in host else host
    netloc = f"{host_fmt}:{port}" if port else host_fmt
    path = parts.path or "/"
    q_pairs = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
        if not _is_tracking_param(k)
    ]
    query = urllib.parse.urlencode(q_pairs, doseq=True, safe="/:,@+") if q_pairs else ""
    rebuilt = urllib.parse.urlunsplit((scheme, netloc, path, query, ""))
    display = scrub_secrets(rebuilt, url_param_repl=r"\1REDACTED", secret_repl="REDACTED")
    bare_host = host.removeprefix("www.")
    etld1 = _etld1(bare_host)
    bare = display.split("://", 1)[1] if "://" in display else display
    if bare.startswith("www."):
        bare = bare[4:]
    return {"url_norm": display, "url": display, "host": bare_host, "etld1": etld1, "bare": bare.lower()}


def _etld1(host: str) -> str:
    try:
        from satz_passwords import etld_plus_1

        return etld_plus_1(host) or host
    except Exception:
        return host


def url_tokens(bare: str) -> str:
    """Splits host and path on `.`, `/`, `-`, `_`, `?` (and other separators) for FTS."""
    toks = [t for t in _TOKEN_SPLIT_RE.split(str(bare or "").lower()) if t and t not in ("www", "http", "https")]
    return " ".join(toks[:64])


def normalize_query(raw: str) -> str:
    s = unicodedata.normalize("NFKC", str(raw or ""))
    return _WS_RE.sub(" ", s.casefold()).strip()


def looks_like_url(text: str) -> bool:
    t = str(text or "").strip()
    return bool(t) and " " not in t and bool(_URL_LIKE_RE.match(t))


def bare_of(url: str) -> str:
    """Stored display URL without scheme and leading `www.`, lowercased (cheap, no re-canonicalization)."""
    s = str(url or "")
    if "://" in s:
        s = s.split("://", 1)[1]
    if s[:4].lower() == "www.":
        s = s[4:]
    return s.lower()


def favicon_origin(url: str) -> str:
    try:
        p = urllib.parse.urlsplit(url)
        return f"{p.scheme}://{p.netloc}" if p.scheme and p.netloc else ""
    except ValueError:
        return ""


def sensitive_for(host: str, title: str = "", url: str = "") -> bool:
    try:
        flag, _cat = is_sensitive_signal(domain=host, url=url, query=title)
        return bool(flag)
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

HIST_TABLES = ("hist_urls", "hist_visits", "hist_queries", "hist_closed_tabs")


def ensure_history_tables_on_conn(conn: sqlite3.Connection) -> None:
    """Creates the v0.41 tables idempotently (additive only)."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS hist_urls (
          id INTEGER PRIMARY KEY,
          url_norm TEXT NOT NULL UNIQUE,
          url TEXT NOT NULL,
          title TEXT NOT NULL DEFAULT '',
          host TEXT NOT NULL,
          etld1 TEXT NOT NULL,
          visit_count INTEGER NOT NULL DEFAULT 0,
          typed_count INTEGER NOT NULL DEFAULT 0,
          first_visit_ts REAL NOT NULL,
          last_visit_ts REAL NOT NULL,
          frecency REAL NOT NULL DEFAULT 0,
          sensitive INTEGER NOT NULL DEFAULT 0,
          hidden INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS hist_urls_host ON hist_urls(host);
        -- Covering index for inline-completion host totals and the best URL per host (index-only reads).
        CREATE INDEX IF NOT EXISTS hist_urls_host_cover ON hist_urls(host, hidden, frecency, typed_count, visit_count, sensitive);
        CREATE INDEX IF NOT EXISTS hist_urls_etld1 ON hist_urls(etld1);
        CREATE INDEX IF NOT EXISTS hist_urls_frecency ON hist_urls(frecency DESC);

        CREATE TABLE IF NOT EXISTS hist_visits (
          id INTEGER PRIMARY KEY,
          url_id INTEGER NOT NULL REFERENCES hist_urls(id) ON DELETE CASCADE,
          ts REAL NOT NULL,
          transition TEXT NOT NULL,
          conversation_id TEXT,
          tab_id TEXT,
          from_visit_id INTEGER,
          dwell_ms INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS hist_visits_ts ON hist_visits(ts DESC);
        CREATE INDEX IF NOT EXISTS hist_visits_url ON hist_visits(url_id, ts DESC);

        CREATE TABLE IF NOT EXISTS hist_queries (
          id INTEGER PRIMARY KEY,
          query_norm TEXT NOT NULL,
          query TEXT NOT NULL,
          route TEXT NOT NULL,
          use_count INTEGER NOT NULL DEFAULT 0,
          first_ts REAL NOT NULL,
          last_ts REAL NOT NULL,
          frecency REAL NOT NULL DEFAULT 0,
          sensitive INTEGER NOT NULL DEFAULT 0,
          hidden INTEGER NOT NULL DEFAULT 0,
          UNIQUE(query_norm, route)
        );
        CREATE INDEX IF NOT EXISTS hist_queries_last ON hist_queries(last_ts DESC);
        CREATE INDEX IF NOT EXISTS hist_queries_frecency ON hist_queries(frecency DESC);

        CREATE TABLE IF NOT EXISTS hist_closed_tabs (
          id INTEGER PRIMARY KEY,
          tab_id TEXT NOT NULL, conversation_id TEXT, url TEXT NOT NULL, title TEXT NOT NULL,
          closed_ts REAL NOT NULL, kind TEXT NOT NULL DEFAULT 'site'
        );

        CREATE VIRTUAL TABLE IF NOT EXISTS hist_fts USING fts5(
          kind UNINDEXED, ref_id UNINDEXED, title, url_tokens, query,
          tokenize = 'unicode61 remove_diacritics 2', prefix = '1 2 3'
        );
        """
    )
    existing = {r[1] for r in conn.execute("PRAGMA table_info('hist_urls')").fetchall()}
    for col, ddl in (("sensitive", "INTEGER NOT NULL DEFAULT 0"), ("hidden", "INTEGER NOT NULL DEFAULT 0")):
        if col not in existing:
            conn.execute(f"ALTER TABLE hist_urls ADD COLUMN {col} {ddl}")


# FTS rowids: urls use 2*id, queries use 2*id+1 so a row can be replaced without scanning.
def _fts_url_rowid(url_id: int) -> int:
    return int(url_id) * 2


def _fts_query_rowid(query_id: int) -> int:
    return int(query_id) * 2 + 1


def _fts_put_url(conn: sqlite3.Connection, url_id: int, title: str, bare: str) -> None:
    rid = _fts_url_rowid(url_id)
    conn.execute("DELETE FROM hist_fts WHERE rowid = ?", (rid,))
    conn.execute(
        "INSERT INTO hist_fts (rowid, kind, ref_id, title, url_tokens, query) VALUES (?, 'url', ?, ?, ?, '')",
        (rid, int(url_id), str(title or ""), url_tokens(bare)),
    )


def _fts_put_query(conn: sqlite3.Connection, query_id: int, query: str) -> None:
    rid = _fts_query_rowid(query_id)
    conn.execute("DELETE FROM hist_fts WHERE rowid = ?", (rid,))
    conn.execute(
        "INSERT INTO hist_fts (rowid, kind, ref_id, title, url_tokens, query) VALUES (?, 'query', ?, '', '', ?)",
        (rid, int(query_id), str(query or "")),
    )


def _fts_delete_urls(conn: sqlite3.Connection, url_ids: Iterable[int]) -> None:
    conn.executemany("DELETE FROM hist_fts WHERE rowid = ?", [(_fts_url_rowid(i),) for i in url_ids])


def _fts_delete_queries(conn: sqlite3.Connection, query_ids: Iterable[int]) -> None:
    conn.executemany("DELETE FROM hist_fts WHERE rowid = ?", [(_fts_query_rowid(i),) for i in query_ids])


def fts_match_expr(text: str) -> str:
    toks = [t for t in _TOKEN_SPLIT_RE.split(normalize_query(text)) if t][:6]
    return " AND ".join(f'"{t}"*' for t in toks)


# ---------------------------------------------------------------------------
# Frecency
# ---------------------------------------------------------------------------


def age_bucket_weight(age_secs: float) -> float:
    days = max(0.0, float(age_secs)) / DAY
    for limit, weight in AGE_BUCKETS:
        if days <= limit:
            return weight
    return AGE_OLDER_WEIGHT


def compute_frecency(
    visits: list[tuple[float, str, int]],
    visit_count: int,
    *,
    now: float,
    bookmarked: bool = False,
) -> float:
    """`visit_count × mean(bucket(age) × transition_bonus)` over the 10 most recent visits (v1.md §2.3).

    `visits` are `(ts, transition, dwell_ms)` newest first. A row whose visits were pruned by retention
    (bookmarked rows) keeps one synthetic "older" weight so it does not drop to zero.
    """
    if visit_count <= 0:
        return 0.0
    recent = list(visits[:FRECENCY_VISITS])
    if recent:
        weights = [age_bucket_weight(now - ts) * TRANSITION_BONUS.get(tr, 1.0) for ts, tr, _d in recent]
        mean_w = sum(weights) / len(weights)
    else:
        mean_w = AGE_OLDER_WEIGHT
    score = float(visit_count) * mean_w
    if recent and int(recent[0][2] or 0) >= DWELL_BONUS_MS:
        score *= DWELL_BONUS
    if bookmarked:
        score *= BOOKMARK_BONUS
    return round(score, 4)


def compute_query_frecency(use_count: int, last_ts: float, route: str, *, now: float) -> float:
    if use_count <= 0:
        return 0.0
    return round(float(use_count) * age_bucket_weight(now - last_ts) * ROUTE_BONUS.get(route, 1.0), 4)


def recompute_url_frecency(
    conn: sqlite3.Connection,
    url_ids: Iterable[int],
    *,
    now: float,
    bookmarked_norms: set[str] | frozenset[str] = frozenset(),
) -> dict[int, float]:
    ids = sorted({int(i) for i in url_ids})
    out: dict[int, float] = {}
    for start in range(0, len(ids), 500):
        chunk = ids[start : start + 500]
        ph = ",".join("?" for _ in chunk)
        meta = {
            int(r[0]): (int(r[1] or 0), str(r[2] or ""))
            for r in conn.execute(f"SELECT id, visit_count, url_norm FROM hist_urls WHERE id IN ({ph})", chunk)
        }
        visits: dict[int, list[tuple[float, str, int]]] = {i: [] for i in chunk}
        for r in conn.execute(
            f"""
            SELECT url_id, ts, transition, dwell_ms FROM (
              SELECT url_id, ts, transition, dwell_ms,
                     ROW_NUMBER() OVER (PARTITION BY url_id ORDER BY ts DESC) AS rn
              FROM hist_visits WHERE url_id IN ({ph})
            ) WHERE rn <= {FRECENCY_VISITS}
            ORDER BY url_id, ts DESC
            """,
            chunk,
        ):
            visits[int(r[0])].append((float(r[1]), str(r[2]), int(r[3] or 0)))
        updates = []
        for uid, (vc, norm) in meta.items():
            fr = compute_frecency(visits.get(uid, []), vc, now=now, bookmarked=norm in bookmarked_norms)
            out[uid] = fr
            updates.append((fr, uid))
        conn.executemany("UPDATE hist_urls SET frecency = ? WHERE id = ?", updates)
    return out


def bookmarked_url_norms(conn: sqlite3.Connection, extra_urls: Iterable[str] | None = None) -> set[str]:
    """Bookmarks mirrored into the profile store by the bookmark indexer, plus optional caller-supplied URLs."""
    out: set[str] = set()
    try:
        rows = conn.execute("SELECT url FROM satz_bookmarks").fetchall()
    except sqlite3.Error:
        rows = []
    for r in rows:
        c = canonicalize_url(str(r[0] or ""))
        if c:
            out.add(c["url_norm"])
    for u in extra_urls or ():
        c = canonicalize_url(str(u or ""))
        if c:
            out.add(c["url_norm"])
    return out


# ---------------------------------------------------------------------------
# Batched writers shared by import, legacy bootstrap and `.satzprofile` merge
# ---------------------------------------------------------------------------


def _chunks(seq: list[Any], n: int = 500) -> Iterable[list[Any]]:
    for i in range(0, len(seq), n):
        yield seq[i : i + n]


def bulk_import_visits(
    conn: sqlite3.Connection,
    items: Iterable[dict[str, Any]],
    *,
    transition: str = "import",
    now: float | None = None,
    bookmarked_norms: set[str] | None = None,
    batch_size: int = IMPORT_BATCH,
    progress_cb: Callable[[int], None] | None = None,
    recompute: bool = True,
) -> dict[str, Any]:
    """Idempotently inserts visits (`url`, `title`, `ts`, optional `transition`, `typed`, `conversation_id`).

    Dedupe: URLs by `url_norm`, visits by `(url_id, ts)` rounded to the millisecond. `visit_count` and
    `typed_count` grow only by newly inserted visits, so a rerun changes nothing. One transaction per batch.
    """
    t_now = float(now if now is not None else time.time())
    default_tr = transition if transition in TRANSITIONS else "import"
    canon_cache: dict[str, dict[str, str] | None] = {}
    touched: set[int] = set()
    new_urls = 0
    new_visits = 0
    skipped = 0
    processed = 0
    batch: list[dict[str, Any]] = []

    def _flush(rows: list[dict[str, Any]]) -> None:
        nonlocal new_urls, new_visits, skipped
        grouped: dict[str, dict[str, Any]] = {}
        for it in rows:
            raw = str(it.get("url") or "")
            if raw not in canon_cache:
                canon_cache[raw] = canonicalize_url(raw)
            c = canon_cache[raw]
            try:
                ts = float(it.get("ts") or 0.0)
            except (TypeError, ValueError):
                ts = 0.0
            if not c or ts <= 0.0 or ts > t_now + 86400.0:
                skipped += 1
                continue
            tr = str(it.get("transition") or default_tr)
            if tr not in TRANSITIONS:
                tr = default_tr
            title = str(it.get("title") or "")[:1000]
            g = grouped.setdefault(
                c["url_norm"], {"c": c, "title": "", "title_ts": 0.0, "visits": [], "min": ts, "max": ts}
            )
            if title and ts >= g["title_ts"]:
                g["title"], g["title_ts"] = title, ts
            g["min"], g["max"] = min(g["min"], ts), max(g["max"], ts)
            typed = bool(it.get("typed")) or tr == "typed"
            g["visits"].append((ts, tr, typed, str(it.get("conversation_id") or "") or None))
        if not grouped:
            return
        norms = list(grouped.keys())
        ids: dict[str, int] = {}
        for ch in _chunks(norms):
            ph = ",".join("?" for _ in ch)
            for r in conn.execute(f"SELECT id, url_norm FROM hist_urls WHERE url_norm IN ({ph})", ch):
                ids[str(r[1])] = int(r[0])
        to_insert = []
        for n in norms:
            if n in ids:
                continue
            g = grouped[n]
            c = g["c"]
            to_insert.append(
                (n, c["url"], g["title"], c["host"], c["etld1"], g["min"], g["max"], 1 if sensitive_for(c["host"], g["title"], c["url"]) else 0)
            )
        if to_insert:
            conn.executemany(
                """
                INSERT OR IGNORE INTO hist_urls (url_norm, url, title, host, etld1, visit_count, typed_count,
                  first_visit_ts, last_visit_ts, frecency, sensitive, hidden)
                VALUES (?, ?, ?, ?, ?, 0, 0, ?, ?, 0, ?, 0)
                """,
                to_insert,
            )
            new_urls += len(to_insert)
            for ch in _chunks([t[0] for t in to_insert]):
                ph = ",".join("?" for _ in ch)
                for r in conn.execute(f"SELECT id, url_norm FROM hist_urls WHERE url_norm IN ({ph})", ch):
                    ids[str(r[1])] = int(r[0])
        id_list = list(ids.values())
        existing_ts: set[tuple[int, int]] = set()
        for ch in _chunks(id_list):
            ph = ",".join("?" for _ in ch)
            for r in conn.execute(f"SELECT url_id, ts FROM hist_visits WHERE url_id IN ({ph})", ch):
                existing_ts.add((int(r[0]), int(round(float(r[1]) * 1000))))
        visit_rows = []
        url_updates = []
        for n, g in grouped.items():
            uid = ids.get(n)
            if uid is None:
                continue
            add_v = 0
            add_t = 0
            for ts, tr, typed, conv in g["visits"]:
                key = (uid, int(round(ts * 1000)))
                if key in existing_ts:
                    skipped += 1
                    continue
                existing_ts.add(key)
                visit_rows.append((uid, ts, tr, conv))
                if tr != "redirect":
                    add_v += 1
                    if typed:
                        add_t += 1
            if add_v or g["title"]:
                url_updates.append(
                    (add_v, add_t, g["min"], g["max"], g["max"], g["title"], g["title"], 1 if add_v else 0, uid)
                )
                touched.add(uid)
        if visit_rows:
            conn.executemany(
                "INSERT INTO hist_visits (url_id, ts, transition, conversation_id) VALUES (?, ?, ?, ?)",
                visit_rows,
            )
            new_visits += len(visit_rows)
        if url_updates:
            conn.executemany(
                """
                UPDATE hist_urls SET
                  visit_count = visit_count + ?,
                  typed_count = typed_count + ?,
                  first_visit_ts = MIN(first_visit_ts, ?),
                  last_visit_ts = MAX(last_visit_ts, ?),
                  title = CASE WHEN ? >= last_visit_ts AND ? != '' THEN ? ELSE title END,
                  hidden = CASE WHEN ? = 1 AND hidden = 1 THEN 0 ELSE hidden END
                WHERE id = ?
                """,
                url_updates,
            )
        conn.commit()

    for it in items:
        if not isinstance(it, dict):
            skipped += 1
            continue
        batch.append(it)
        if len(batch) >= batch_size:
            _flush(batch)
            processed += len(batch)
            batch = []
            if progress_cb:
                progress_cb(processed)
    if batch:
        _flush(batch)
        processed += len(batch)
        if progress_cb:
            progress_cb(processed)

    if touched:
        rows = []
        for ch in _chunks(sorted(touched)):
            ph = ",".join("?" for _ in ch)
            rows.extend(conn.execute(f"SELECT id, title, url FROM hist_urls WHERE id IN ({ph})", ch).fetchall())
        for r in rows:
            c = canonicalize_url(str(r[2]))
            _fts_put_url(conn, int(r[0]), str(r[1] or ""), c["bare"] if c else str(r[2]))
        if recompute:
            recompute_url_frecency(conn, touched, now=t_now, bookmarked_norms=bookmarked_norms or set())
        conn.commit()
    return {"urls": new_urls, "visits": new_visits, "skipped": skipped, "touched_ids": sorted(touched)}


def bulk_import_queries(
    conn: sqlite3.Connection,
    items: Iterable[dict[str, Any]],
    *,
    now: float | None = None,
) -> dict[str, int]:
    """Idempotent union of queries by `(query_norm, route)`: `use_count = max`, min first / max last timestamps."""
    t_now = float(now if now is not None else time.time())
    agg: dict[tuple[str, str], dict[str, Any]] = {}
    for it in items:
        if not isinstance(it, dict):
            continue
        q_raw = scrub_secrets(str(it.get("query") or "")[:500]).strip()
        qn = normalize_query(q_raw)
        route = str(it.get("route") or "web_search")
        if not qn or route not in QUERY_ROUTES:
            continue
        try:
            ts = float(it.get("ts") or 0.0)
        except (TypeError, ValueError):
            ts = 0.0
        if ts <= 0.0:
            continue
        first = float(it.get("first_ts") or ts)
        cnt = max(1, int(it.get("count") or 1))
        a = agg.setdefault((qn, route), {"query": q_raw, "count": 0, "first": first, "last": ts, "sensitive": 0, "hidden": 0})
        a["count"] += cnt
        a["first"] = min(a["first"], first)
        if ts >= a["last"]:
            a["last"], a["query"] = ts, q_raw
        a["sensitive"] = max(a["sensitive"], int(it.get("sensitive") or 0))
        a["hidden"] = max(a["hidden"], int(it.get("hidden") or 0))
    added = 0
    for (qn, route), a in agg.items():
        sens = 1 if (a["sensitive"] or sensitive_for("", a["query"])) else 0
        row = conn.execute(
            "SELECT id, use_count, first_ts, last_ts, query FROM hist_queries WHERE query_norm = ? AND route = ?",
            (qn, route),
        ).fetchone()
        if row:
            uc = max(int(row[1] or 0), a["count"])
            last = max(float(row[3] or 0.0), a["last"])
            first = min(float(row[2] or a["first"]), a["first"])
            conn.execute(
                """UPDATE hist_queries SET use_count = ?, first_ts = ?, last_ts = ?, frecency = ?,
                   sensitive = MAX(sensitive, ?), hidden = MAX(hidden, ?) WHERE id = ?""",
                (uc, first, last, compute_query_frecency(uc, last, route, now=t_now), sens, a["hidden"], int(row[0])),
            )
            qid = int(row[0])
        else:
            cur = conn.execute(
                """INSERT INTO hist_queries (query_norm, query, route, use_count, first_ts, last_ts, frecency, sensitive, hidden)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (qn, a["query"], route, a["count"], a["first"], a["last"],
                 compute_query_frecency(a["count"], a["last"], route, now=t_now), sens, a["hidden"]),
            )
            qid = int(cur.lastrowid)
            added += 1
        if a["hidden"]:
            _fts_delete_queries(conn, [qid])
        else:
            _fts_put_query(conn, qid, a["query"])
    conn.commit()
    return {"queries": added, "total": len(agg)}


def collect_history_snapshot(conn: sqlite3.Connection) -> tuple[dict[str, Any], float]:
    """Portable rows for `.satzprofile`: visits carry `url_norm` instead of local ids; `hist_fts` is rebuilt."""
    ensure_history_tables_on_conn(conn)
    cols_u = ["url_norm", "url", "title", "host", "etld1", "visit_count", "typed_count",
              "first_visit_ts", "last_visit_ts", "sensitive", "hidden"]
    urls = [dict(zip(cols_u, r)) for r in conn.execute(f"SELECT {', '.join(cols_u)} FROM hist_urls")]
    visits = [
        {"url_norm": r[0], "ts": r[1], "transition": r[2], "conversation_id": r[3], "dwell_ms": r[4]}
        for r in conn.execute(
            "SELECT u.url_norm, v.ts, v.transition, v.conversation_id, v.dwell_ms FROM hist_visits v JOIN hist_urls u ON u.id = v.url_id"
        )
    ]
    cols_q = ["query_norm", "query", "route", "use_count", "first_ts", "last_ts", "sensitive", "hidden"]
    queries = [dict(zip(cols_q, r)) for r in conn.execute(f"SELECT {', '.join(cols_q)} FROM hist_queries")]
    cols_c = ["tab_id", "conversation_id", "url", "title", "closed_ts", "kind"]
    closed = [dict(zip(cols_c, r)) for r in conn.execute(f"SELECT {', '.join(cols_c)} FROM hist_closed_tabs")]
    max_ts = max(
        [float(u.get("last_visit_ts") or 0.0) for u in urls]
        + [float(q.get("last_ts") or 0.0) for q in queries]
        + [float(c.get("closed_ts") or 0.0) for c in closed]
        + [0.0]
    )
    return {"hist_urls": urls, "hist_visits": visits, "hist_queries": queries, "hist_closed_tabs": closed}, max_ts


def merge_history_snapshot(conn: sqlite3.Connection, snap: dict[str, Any], *, now: float | None = None) -> dict[str, int]:
    """v1.md §2.8 merge: URL union by `url_norm` (counts grow by new visits, never below the incoming counts,
    min first / max last, OR of sensitive/hidden), visits deduped by `(url_norm, ts)`, queries unioned by
    `(query_norm, route)`, closed tabs unioned (cap 50), frecency recomputed."""
    ensure_history_tables_on_conn(conn)
    t_now = float(now if now is not None else time.time())
    inc_urls = [u for u in (snap.get("hist_urls") or []) if isinstance(u, dict)]
    inc_visits = [v for v in (snap.get("hist_visits") or []) if isinstance(v, dict)]
    if not (inc_urls or inc_visits or snap.get("hist_queries") or snap.get("hist_closed_tabs")):
        return {"urls": 0, "visits": 0, "queries": 0, "closed": 0}
    url_meta: dict[str, dict[str, Any]] = {}
    for u in inc_urls:
        c = canonicalize_url(str(u.get("url") or u.get("url_norm") or ""))
        if c:
            url_meta[c["url_norm"]] = {"c": c, "row": u}
    title_by_norm = {n: str(m["row"].get("title") or "")[:1000] for n, m in url_meta.items()}
    items = []
    for v in inc_visits:
        c = canonicalize_url(str(v.get("url_norm") or ""))
        if not c:
            continue
        items.append(
            {
                "url": c["url"],
                "title": title_by_norm.get(c["url_norm"], ""),
                "ts": v.get("ts"),
                "transition": str(v.get("transition") or "link"),
                "conversation_id": v.get("conversation_id"),
            }
        )
    bm = bookmarked_url_norms(conn)
    res = bulk_import_visits(conn, items, transition="link", now=t_now, bookmarked_norms=bm, recompute=False)
    touched = set(res["touched_ids"])
    new_urls = int(res["urls"])
    for n, m in url_meta.items():
        u = m["row"]
        c = m["c"]
        try:
            ivc = max(0, int(u.get("visit_count") or 0))
            itc = max(0, int(u.get("typed_count") or 0))
            ifirst = float(u.get("first_visit_ts") or 0.0)
            ilast = float(u.get("last_visit_ts") or 0.0)
        except (TypeError, ValueError):
            continue
        if ilast <= 0.0:
            continue
        ifirst = ifirst if ifirst > 0.0 else ilast
        isens = 1 if int(u.get("sensitive") or 0) else 0
        ihid = min(HIDDEN_USER, max(0, int(u.get("hidden") or 0)))
        title = str(u.get("title") or "")[:1000]
        row = conn.execute("SELECT id FROM hist_urls WHERE url_norm = ?", (n,)).fetchone()
        if row is None:
            cur = conn.execute(
                """INSERT INTO hist_urls (url_norm, url, title, host, etld1, visit_count, typed_count,
                   first_visit_ts, last_visit_ts, frecency, sensitive, hidden) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)""",
                (n, c["url"], title, c["host"], c["etld1"], ivc, itc, ifirst, ilast, isens, ihid),
            )
            uid = int(cur.lastrowid)
            new_urls += 1
        else:
            uid = int(row[0])
            conn.execute(
                """UPDATE hist_urls SET visit_count = MAX(visit_count, ?), typed_count = MAX(typed_count, ?),
                   first_visit_ts = MIN(first_visit_ts, ?), last_visit_ts = MAX(last_visit_ts, ?),
                   title = CASE WHEN title = '' THEN ? ELSE title END,
                   sensitive = MAX(sensitive, ?), hidden = MAX(hidden, ?) WHERE id = ?""",
                (ivc, itc, ifirst, ilast, title, isens, ihid, uid),
            )
        touched.add(uid)
        r2 = conn.execute("SELECT title, hidden FROM hist_urls WHERE id = ?", (uid,)).fetchone()
        if r2 and int(r2[1] or 0) == 0:
            _fts_put_url(conn, uid, str(r2[0] or ""), c["bare"])
        else:
            _fts_delete_urls(conn, [uid])
    q_items = []
    for q in snap.get("hist_queries") or []:
        if not isinstance(q, dict):
            continue
        q_items.append(
            {
                "query": q.get("query"),
                "route": q.get("route"),
                "ts": q.get("last_ts"),
                "first_ts": q.get("first_ts"),
                "count": q.get("use_count"),
                "sensitive": q.get("sensitive"),
                "hidden": q.get("hidden"),
            }
        )
    q_res = bulk_import_queries(conn, q_items, now=t_now)
    closed_new = 0
    existing_closed = {
        (str(r[0]), int(round(float(r[1]) * 1000)))
        for r in conn.execute("SELECT url, closed_ts FROM hist_closed_tabs")
    }
    for ct in snap.get("hist_closed_tabs") or []:
        if not isinstance(ct, dict):
            continue
        c = canonicalize_url(str(ct.get("url") or ""))
        try:
            cts = float(ct.get("closed_ts") or 0.0)
        except (TypeError, ValueError):
            continue
        if not c or cts <= 0.0:
            continue
        key = (c["url"], int(round(cts * 1000)))
        if key in existing_closed:
            continue
        existing_closed.add(key)
        conn.execute(
            "INSERT INTO hist_closed_tabs (tab_id, conversation_id, url, title, closed_ts, kind) VALUES (?, ?, ?, ?, ?, 'site')",
            (str(ct.get("tab_id") or "")[:128], str(ct.get("conversation_id") or "")[:128] or None, c["url"],
             str(ct.get("title") or "")[:1000], cts),
        )
        closed_new += 1
    _trim_closed_tabs(conn)
    if touched:
        recompute_url_frecency(conn, touched, now=t_now, bookmarked_norms=bm)
    conn.commit()
    return {"urls": new_urls, "visits": int(res["visits"]), "queries": int(q_res["queries"]), "closed": closed_new}


def _trim_closed_tabs(conn: sqlite3.Connection) -> None:
    conn.execute(
        "DELETE FROM hist_closed_tabs WHERE id NOT IN (SELECT id FROM hist_closed_tabs ORDER BY closed_ts DESC LIMIT ?)",
        (CLOSED_TABS_CAP,),
    )


# ---------------------------------------------------------------------------
# Runtime-bound store
# ---------------------------------------------------------------------------


class _UrlEntry:
    __slots__ = ("id", "url", "bare", "host", "etld1", "title", "tl", "words", "tokens", "frecency",
                 "typed", "visits", "sensitive", "hidden", "last_ts", "blob")

    def __init__(self, row: Any) -> None:
        self.id = int(row["id"])
        self.url = str(row["url"])
        self.bare = bare_of(self.url)
        self.host = str(row["host"])
        self.etld1 = str(row["etld1"])
        self.title = str(row["title"] or "")
        self.tl = self.title.lower()
        self.words = [w.lower() for w in _WORD_RE.findall(self.title)][:40]
        path_part = self.bare.split("/", 1)[1] if "/" in self.bare else ""
        self.tokens = [t for t in _TOKEN_SPLIT_RE.split(path_part) if t][:40]
        self.frecency = float(row["frecency"] or 0.0)
        self.typed = int(row["typed_count"] or 0)
        self.visits = int(row["visit_count"] or 0)
        self.sensitive = bool(row["sensitive"])
        self.hidden = int(row["hidden"] or 0)
        self.last_ts = float(row["last_visit_ts"] or 0.0)
        # Every match type implies a substring of this blob, so `t in blob` is an exact cheap prefilter.
        self.blob = f"{self.host} {self.etld1} {self.tl} {self.bare}"


class _QueryEntry:
    __slots__ = ("id", "query", "qn", "words", "route", "frecency", "sensitive", "hidden", "last_ts", "use_count")

    def __init__(self, row: Any) -> None:
        self.id = int(row["id"])
        self.query = str(row["query"])
        self.qn = str(row["query_norm"])
        self.words = [w for w in _TOKEN_SPLIT_RE.split(self.qn) if w][:30]
        self.route = str(row["route"])
        self.frecency = float(row["frecency"] or 0.0)
        self.sensitive = bool(row["sensitive"])
        self.hidden = int(row["hidden"] or 0)
        self.last_ts = float(row["last_ts"] or 0.0)
        self.use_count = int(row["use_count"] or 0)


_URL_COLS = "id, url, host, etld1, title, frecency, typed_count, visit_count, sensitive, hidden, last_visit_ts"
_QUERY_COLS = "id, query, query_norm, route, frecency, sensitive, hidden, last_ts, use_count"


class SatzHistory:
    """Guards, recording, suggestions, controls and remote suggestions for the active profile."""

    def __init__(self, runtime: Any) -> None:
        self.runtime = runtime
        self._lock = threading.RLock()
        self._settings_cache: tuple[int, str, dict[str, Any]] | None = None
        self._url_cache: dict[int, _UrlEntry] = {}
        self._query_cache: dict[int, _QueryEntry] = {}
        self._cache_store_id: int = 0
        self._cache_valid = False
        self._bm_cache: tuple[float, int, set[str]] = (0.0, 0, set())
        self._last_visit_by_tab: dict[str, tuple[int, int, float]] = {}
        self._remote_cache: dict[tuple[str, str, str], tuple[float, list[str]]] = {}
        self._remote_last_ts: float = 0.0
        self._stats: dict[str, Any] = self._empty_stats()
        #: Optional override of the home dir used by browser import detection (tests only).
        self.import_home: str | None = None
        #: Injectable wall clock (replay benchmark / tests).
        self.clock: Callable[[], float] = time.time

    def _now(self) -> float:
        return float(self.clock())

    # ------------------------------------------------------------------ plumbing
    @staticmethod
    def _empty_stats() -> dict[str, Any]:
        return {"suggest_served": 0, "suggest_items": 0, "inline_offered": 0, "took_ms_le_5": 0,
                "took_ms_le_10": 0, "took_ms_le_25": 0, "took_ms_le_60": 0, "took_ms_gt_60": 0,
                "visits_recorded": 0, "queries_recorded": 0}

    def _db(self) -> sqlite3.Connection:
        return self.runtime.store.db

    def _store_id(self) -> int:
        return id(getattr(self.runtime, "store", None))

    def _meta_get(self, key: str) -> str | None:
        try:
            row = self._db().execute("SELECT value FROM satz_meta WHERE key = ?", (key,)).fetchone()
        except sqlite3.Error:
            return None
        return str(row[0]) if row and row[0] is not None else None

    def _meta_set(self, key: str, value: str) -> None:
        self._db().execute("INSERT OR REPLACE INTO satz_meta (key, value) VALUES (?, ?)", (key, value))

    def _active_pid(self) -> str | None:
        pm = getattr(self.runtime, "passwords", None)
        if pm is None or not getattr(pm, "unlocked", False):
            return None
        pid = getattr(pm, "active_profile_id", None)
        return str(pid) if pid else None

    def on_profile_change(self) -> None:
        """Called after the profile store is swapped (unlock, lock, switch). Clears RAM caches."""
        with self._lock:
            self._settings_cache = None
            self._url_cache.clear()
            self._query_cache.clear()
            self._cache_valid = False
            self._bm_cache = (0.0, 0, set())
            self._last_visit_by_tab.clear()
            self._remote_cache.clear()
            self._remote_last_ts = 0.0
        if self._active_pid() and self.flag_enabled():
            try:
                self.apply_retention()
            except Exception as exc:  # never block unlock
                self._record_error("history_retention_unlock", exc)

    def _record_error(self, scope: str, exc: Exception) -> None:
        try:
            self.runtime.record_error(scope, exc)
        except Exception:
            pass

    def _invalidate(self) -> None:
        with self._lock:
            self._cache_valid = False

    # ------------------------------------------------------------------ flag + guards
    def flag_enabled(self) -> bool:
        ov = getattr(self.runtime, "history_v1_enabled", None)
        if isinstance(ov, bool):
            return ov
        env = os.environ.get("SATZ_HISTORY_V1", "").strip().lower()
        if env in ("1", "true", "on"):
            return True
        if env in ("0", "false", "off"):
            return False
        if not self._active_pid():
            return HISTORY_V1_DEFAULT
        try:
            with self.runtime.store_lock:
                v = self._meta_get(META_FLAG)
        except Exception:
            v = None
        if v is not None:
            return v.strip().lower() in ("1", "true", "on")
        return HISTORY_V1_DEFAULT

    def _base_block(self) -> str | None:
        pm = getattr(self.runtime, "passwords", None)
        if pm is None or not getattr(pm, "unlocked", False):
            return "locked"
        pid = getattr(pm, "active_profile_id", None)
        if not pid:
            return "no_profile"
        if getattr(self.runtime, "_current_store_key", pid) != pid:
            return "no_profile"
        if not self.flag_enabled():
            return "flag_off"
        if getattr(self.runtime, "guest_session", False):
            return "guest"
        return None

    def can_record_history(
        self,
        origin: str = "",
        conversation_id: str | None = None,
        *,
        ephemeral: bool = False,
        incognito: bool = False,
        guest: bool = False,
    ) -> tuple[bool, str]:
        """The single recording guard (v1.md §2.2). Pause learning is deliberately not a guard."""
        del conversation_id
        blk = self._base_block()
        if blk:
            return False, blk
        if guest:
            return False, "guest"
        if ephemeral or incognito:
            return False, "ephemeral"
        if str(origin or "").strip().lower() in _EXCLUDED_ORIGINS:
            return False, "settings_origin"
        if not self.get_settings()["enabled"]:
            return False, "disabled"
        return True, ""

    def can_read_history(self, *, require_enabled: bool = False) -> tuple[bool, str]:
        blk = self._base_block()
        if blk:
            return False, blk
        if require_enabled and not self.get_settings()["enabled"]:
            return False, "disabled"
        return True, ""

    # ------------------------------------------------------------------ settings
    def get_settings(self) -> dict[str, Any]:
        sid = self._store_id()
        pid = self._active_pid() or ""
        cached = self._settings_cache
        if cached and cached[0] == sid and cached[1] == pid:
            return dict(cached[2])
        out = dict(SETTINGS_DEFAULTS)
        if pid:
            try:
                with self.runtime.store_lock:
                    for field, key in SETTINGS_META_KEYS.items():
                        raw = self._meta_get(key)
                        if raw is None:
                            continue
                        out[field] = self._coerce_setting(field, raw, out[field])
            except Exception:
                pass
            self._settings_cache = (sid, pid, dict(out))
        return out

    @staticmethod
    def _coerce_setting(field: str, raw: Any, default: Any) -> Any:
        if field == "retention_days":
            try:
                v = int(raw)
            except (TypeError, ValueError):
                return default
            return v if v in RETENTION_CHOICES else default
        if field == "search_engine":
            v = str(raw or "").strip().lower()
            return v if v in SEARCH_ENGINES else default
        if isinstance(raw, bool):
            return raw
        return str(raw).strip().lower() in ("1", "true", "on", "yes")

    def set_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        """UI-only writer (no chat tool calls this)."""
        if not isinstance(patch, dict):
            raise ValueError("settings patch must be an object")
        cur = self.get_settings()
        clean: dict[str, Any] = {}
        for field in SETTINGS_META_KEYS:
            if field not in patch:
                continue
            v = self._coerce_setting(field, patch[field], None)
            if v is None:
                raise ValueError(f"invalid value for {field}")
            clean[field] = v
        if not clean:
            return cur
        with self.runtime.store_lock:
            for field, v in clean.items():
                stored = str(v) if field in ("retention_days", "search_engine") else ("1" if v else "0")
                self._meta_set(SETTINGS_META_KEYS[field], stored)
            self._db().commit()
        self._settings_cache = None
        if "search_engine" in clean or clean.get("remote_suggest") is False:
            with self._lock:
                self._remote_cache.clear()
        out = self.get_settings()
        if "retention_days" in clean:
            try:
                self.apply_retention()
            except Exception as exc:
                self._record_error("history_retention_settings", exc)
        return out

    # ------------------------------------------------------------------ bookmarks
    def _bookmarked(self) -> set[str]:
        now = self._now()
        ts, sid, norms = self._bm_cache
        if sid == self._store_id() and now - ts < 30.0:
            return norms
        with self.runtime.store_lock:
            norms = bookmarked_url_norms(self._db())
        self._bm_cache = (now, self._store_id(), norms)
        return norms

    # ------------------------------------------------------------------ recording
    def record_visit(
        self,
        url: str,
        title: str = "",
        *,
        tab_id: str = "",
        conversation_id: str = "",
        transition: str = "link",
        ts: float | None = None,
        origin: str = "",
        ephemeral: bool = False,
        incognito: bool = False,
        redirect_from: list[str] | None = None,
    ) -> dict[str, Any]:
        ok, why = self.can_record_history(origin, conversation_id, ephemeral=ephemeral, incognito=incognito)
        if not ok:
            return {"ok": True, "skipped": why}
        c = canonicalize_url(url)
        if not c:
            return {"ok": True, "skipped": "excluded_scheme"}
        now = self._now()
        t = float(ts) if isinstance(ts, (int, float)) and ts > 0 else now
        t = min(t, now + 60.0)
        tr = transition if transition in TRANSITIONS else "link"
        clean_title = scrub_secrets(str(title or "")[:1000]).strip()
        tab = str(tab_id or "")[:128]
        conv = str(conversation_id or "")[:128] or None
        bm = self._bookmarked()
        with self.runtime.store_lock:
            db = self._db()
            from_visit = None
            last = self._last_visit_by_tab.get(tab) if tab else None
            for raw in (redirect_from or [])[:10]:
                rc = canonicalize_url(str(raw or ""))
                if not rc or rc["url_norm"] == c["url_norm"]:
                    continue
                rid = self._upsert_url_row(db, rc, "", t, count_visit=False, typed=False, hidden_if_new=HIDDEN_SYSTEM)
                cur = db.execute(
                    "INSERT INTO hist_visits (url_id, ts, transition, conversation_id, tab_id, from_visit_id) VALUES (?, ?, 'redirect', ?, ?, ?)",
                    (rid, t, conv, tab or None, from_visit),
                )
                from_visit = int(cur.lastrowid)
            uid = self._upsert_url_row(
                db, c, clean_title, t, count_visit=tr != "redirect", typed=tr == "typed", hidden_if_new=0, probe_dupe=(last, tab, t, tr)
            )
            if uid < 0:
                db.commit()
                return {"ok": True, "skipped": "duplicate", "url_id": -uid}
            if from_visit is None and last is not None and last[0] != uid:
                from_visit = last[1]
            cur = db.execute(
                "INSERT INTO hist_visits (url_id, ts, transition, conversation_id, tab_id, from_visit_id) VALUES (?, ?, ?, ?, ?, ?)",
                (uid, t, tr, conv, tab or None, from_visit),
            )
            vid = int(cur.lastrowid)
            fr = recompute_url_frecency(db, [uid], now=now, bookmarked_norms=bm).get(uid, 0.0)
            db.commit()
            if tab:
                self._last_visit_by_tab[tab] = (uid, vid, t)
                if len(self._last_visit_by_tab) > 512:
                    self._last_visit_by_tab.pop(next(iter(self._last_visit_by_tab)))
            self._cache_touch_url(db, uid, fr)
        self._stats["visits_recorded"] += 1
        return {"ok": True, "url_id": uid, "visit_id": vid}

    def _upsert_url_row(
        self,
        db: sqlite3.Connection,
        c: dict[str, str],
        title: str,
        ts: float,
        *,
        count_visit: bool,
        typed: bool,
        hidden_if_new: int,
        probe_dupe: tuple[Any, str, float, str] | None = None,
    ) -> int:
        row = db.execute(
            "SELECT id, title, hidden, last_visit_ts FROM hist_urls WHERE url_norm = ?", (c["url_norm"],)
        ).fetchone()
        sens = 1 if sensitive_for(c["host"], title, c["url"]) else 0
        if row is None:
            cur = db.execute(
                """INSERT INTO hist_urls (url_norm, url, title, host, etld1, visit_count, typed_count,
                   first_visit_ts, last_visit_ts, frecency, sensitive, hidden) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)""",
                (c["url_norm"], c["url"], title, c["host"], c["etld1"], 1 if count_visit else 0,
                 1 if (typed and count_visit) else 0, ts, ts, sens, hidden_if_new),
            )
            uid = int(cur.lastrowid)
            if not hidden_if_new:
                _fts_put_url(db, uid, title, c["bare"])
            return uid
        uid = int(row["id"])
        if probe_dupe is not None:
            last, tab, t, tr = probe_dupe
            # Double page-load events from the shell: same tab, same URL within 1 s and not a reload.
            if last is not None and last[0] == uid and tab and abs(t - float(last[2])) < 1.0 and tr != "reload":
                return -uid
        new_title = title or str(row["title"] or "")
        hidden = int(row["hidden"] or 0)
        if count_visit and hidden == HIDDEN_SYSTEM:
            hidden = 0
        db.execute(
            """UPDATE hist_urls SET url = ?, title = ?, visit_count = visit_count + ?, typed_count = typed_count + ?,
               last_visit_ts = MAX(last_visit_ts, ?), first_visit_ts = MIN(first_visit_ts, ?),
               sensitive = MAX(sensitive, ?), hidden = ? WHERE id = ?""",
            (c["url"], new_title, 1 if count_visit else 0, 1 if (typed and count_visit) else 0, ts, ts, sens, hidden, uid),
        )
        if hidden == 0 and (new_title != str(row["title"] or "") or int(row["hidden"] or 0) != 0):
            _fts_put_url(db, uid, new_title, c["bare"])
        return uid

    def record_title(self, url: str, title: str, *, tab_id: str = "", origin: str = "") -> dict[str, Any]:
        ok, why = self.can_record_history(origin)
        if not ok:
            return {"ok": True, "skipped": why}
        c = canonicalize_url(url)
        if not c:
            return {"ok": True, "skipped": "excluded_scheme"}
        clean_title = scrub_secrets(str(title or "")[:1000]).strip()
        if not clean_title:
            return {"ok": True, "updated": False}
        with self.runtime.store_lock:
            db = self._db()
            row = db.execute("SELECT id, title, hidden FROM hist_urls WHERE url_norm = ?", (c["url_norm"],)).fetchone()
            if row is None or str(row["title"] or "") == clean_title:
                return {"ok": True, "updated": False}
            sens = 1 if sensitive_for(c["host"], clean_title, c["url"]) else 0
            db.execute(
                "UPDATE hist_urls SET title = ?, sensitive = MAX(sensitive, ?) WHERE id = ?",
                (clean_title, sens, int(row["id"])),
            )
            if int(row["hidden"] or 0) == 0:
                _fts_put_url(db, int(row["id"]), clean_title, c["bare"])
            db.commit()
            self._cache_touch_url(db, int(row["id"]), None)
        return {"ok": True, "updated": True, "url_id": int(row["id"])}

    def record_query(
        self,
        query: str,
        route: str,
        *,
        conversation_id: str = "",
        origin: str = "",
        ephemeral: bool = False,
        ts: float | None = None,
    ) -> dict[str, Any]:
        ok, why = self.can_record_history(origin, conversation_id, ephemeral=ephemeral)
        if not ok:
            return {"ok": True, "skipped": why}
        r = str(route or "").strip().lower()
        if r not in QUERY_ROUTES:
            return {"ok": False, "error": "invalid route"}
        clean = scrub_secrets(str(query or "")[:500]).strip()
        qn = normalize_query(clean)
        if not qn:
            return {"ok": True, "skipped": "empty"}
        now = self._now()
        t = float(ts) if isinstance(ts, (int, float)) and ts > 0 else now
        sens = 1 if sensitive_for("", clean) else 0
        with self.runtime.store_lock:
            db = self._db()
            row = db.execute(
                "SELECT id, use_count, last_ts FROM hist_queries WHERE query_norm = ? AND route = ?", (qn, r)
            ).fetchone()
            if row:
                uc = int(row["use_count"] or 0) + 1
                last = max(float(row["last_ts"] or 0.0), t)
                db.execute(
                    """UPDATE hist_queries SET query = ?, use_count = ?, last_ts = ?, frecency = ?,
                       sensitive = MAX(sensitive, ?) WHERE id = ?""",
                    (clean, uc, last, compute_query_frecency(uc, last, r, now=now), sens, int(row["id"])),
                )
                qid = int(row["id"])
            else:
                cur = db.execute(
                    """INSERT INTO hist_queries (query_norm, query, route, use_count, first_ts, last_ts, frecency, sensitive, hidden)
                       VALUES (?, ?, ?, 1, ?, ?, ?, ?, 0)""",
                    (qn, clean, r, t, t, compute_query_frecency(1, t, r, now=now), sens),
                )
                qid = int(cur.lastrowid)
            hidden = int(db.execute("SELECT hidden FROM hist_queries WHERE id = ?", (qid,)).fetchone()[0] or 0)
            if not hidden:
                _fts_put_query(db, qid, clean)
            db.commit()
            self._cache_touch_query(db, qid)
        self._stats["queries_recorded"] += 1
        return {"ok": True, "query_id": qid}

    def record_closed_tab(
        self,
        *,
        tab_id: str,
        conversation_id: str = "",
        url: str,
        title: str = "",
        kind: str = "site",
        closed_ts: float | None = None,
        origin: str = "",
        ephemeral: bool = False,
        incognito: bool = False,
    ) -> dict[str, Any]:
        ok, why = self.can_record_history(origin, conversation_id, ephemeral=ephemeral, incognito=incognito)
        if not ok:
            return {"ok": True, "skipped": why}
        if str(kind or "site") != "site":
            return {"ok": True, "skipped": "not_site_tab"}
        c = canonicalize_url(url)
        if not c:
            return {"ok": True, "skipped": "excluded_scheme"}
        t = float(closed_ts) if isinstance(closed_ts, (int, float)) and closed_ts > 0 else self._now()
        with self.runtime.store_lock:
            db = self._db()
            db.execute(
                "INSERT INTO hist_closed_tabs (tab_id, conversation_id, url, title, closed_ts, kind) VALUES (?, ?, ?, ?, ?, 'site')",
                (str(tab_id or "")[:128], str(conversation_id or "")[:128] or None, c["url"],
                 scrub_secrets(str(title or "")[:1000]).strip(), t),
            )
            _trim_closed_tabs(db)
            db.commit()
        return {"ok": True}

    def pop_closed_tab(self) -> dict[str, Any]:
        ok, why = self.can_read_history()
        if not ok:
            return {"item": None, "skipped": why}
        with self.runtime.store_lock:
            db = self._db()
            row = db.execute(
                "SELECT id, tab_id, conversation_id, url, title FROM hist_closed_tabs ORDER BY closed_ts DESC, id DESC LIMIT 1"
            ).fetchone()
            if row is None:
                return {"item": None}
            db.execute("DELETE FROM hist_closed_tabs WHERE id = ?", (int(row["id"]),))
            db.commit()
        return {"item": {"tab_id": row["tab_id"], "conversation_id": row["conversation_id"], "url": row["url"], "title": row["title"]}}

    def add_dwell(
        self, url: str, dwell_ms: int, *, origin: str = "", guest: bool = False, ephemeral: bool = False
    ) -> bool:
        """Adds a Rust dwell tick (via `/ingest`) to the latest visit of that URL (v1.md §2.2 item 5)."""
        if int(dwell_ms or 0) <= 0:
            return False
        ok, _why = self.can_record_history(origin, ephemeral=ephemeral, guest=guest)
        if not ok:
            return False
        c = canonicalize_url(url)
        if not c:
            return False
        with self.runtime.store_lock:
            db = self._db()
            row = db.execute(
                """SELECT v.id, v.dwell_ms, u.id AS uid FROM hist_visits v JOIN hist_urls u ON u.id = v.url_id
                   WHERE u.url_norm = ? ORDER BY v.ts DESC LIMIT 1""",
                (c["url_norm"],),
            ).fetchone()
            if row is None:
                return False
            before = int(row["dwell_ms"] or 0)
            after = before + int(dwell_ms)
            db.execute("UPDATE hist_visits SET dwell_ms = ? WHERE id = ?", (after, int(row["id"])))
            if before < DWELL_BONUS_MS <= after:
                fr = recompute_url_frecency(db, [int(row["uid"])], now=self._now(), bookmarked_norms=self._bm_cache[2]).get(int(row["uid"]))
                self._cache_touch_url(db, int(row["uid"]), fr)
            db.commit()
        return True

    # ------------------------------------------------------------------ candidate caches
    def _ensure_cache(self) -> None:
        """Top-2000-by-frecency URL and query pools kept in RAM (store lock held by caller)."""
        if self._cache_valid and self._cache_store_id == self._store_id():
            return
        db = self._db()
        self._url_cache = {
            int(r["id"]): _UrlEntry(r)
            for r in db.execute(
                f"SELECT {_URL_COLS} FROM hist_urls WHERE hidden = 0 ORDER BY frecency DESC LIMIT ?", (CANDIDATE_POOL,)
            )
        }
        self._query_cache = {
            int(r["id"]): _QueryEntry(r)
            for r in db.execute(
                f"SELECT {_QUERY_COLS} FROM hist_queries WHERE hidden = 0 ORDER BY frecency DESC LIMIT ?", (CANDIDATE_POOL,)
            )
        }
        self._cache_store_id = self._store_id()
        self._cache_valid = True

    @staticmethod
    def _trim(cache: dict[int, Any]) -> None:
        if len(cache) > int(CANDIDATE_POOL * 1.25):
            keep = sorted(cache.values(), key=lambda e: e.frecency, reverse=True)[:CANDIDATE_POOL]
            cache.clear()
            cache.update({e.id: e for e in keep})

    def _cache_touch_url(self, db: sqlite3.Connection, uid: int, _fr: float | None) -> None:
        if not self._cache_valid:
            return
        row = db.execute(f"SELECT {_URL_COLS} FROM hist_urls WHERE id = ?", (uid,)).fetchone()
        if row is None or int(row["hidden"] or 0) != 0:
            self._url_cache.pop(uid, None)
            return
        self._url_cache[uid] = _UrlEntry(row)
        self._trim(self._url_cache)

    def _cache_touch_query(self, db: sqlite3.Connection, qid: int) -> None:
        if not self._cache_valid:
            return
        row = db.execute(f"SELECT {_QUERY_COLS} FROM hist_queries WHERE id = ?", (qid,)).fetchone()
        if row is None or int(row["hidden"] or 0) != 0:
            self._query_cache.pop(qid, None)
            return
        self._query_cache[qid] = _QueryEntry(row)
        self._trim(self._query_cache)

    # ------------------------------------------------------------------ matching
    @staticmethod
    def _score_url(e: _UrlEntry, toks: list[str], q_url: str, has_sep: bool) -> tuple[float, str, bool]:
        """Returns (match_quality, field, host_or_title_only). 0 quality == no match."""
        if has_sep and q_url and e.bare.startswith(q_url):
            return 1.0, "url", True
        quals: list[float] = []
        field = "url"
        ht_only = True
        for i, t in enumerate(toks):
            best, f, ht = 0.0, "url", False
            if e.host.startswith(t) or e.etld1.startswith(t):
                best, f, ht = 1.0, "url", True
            elif any(w.startswith(t) for w in e.words):
                best, f, ht = 0.8, "title", True
            elif any(p.startswith(t) for p in e.tokens):
                best, f, ht = 0.6, "url", False
            elif t in e.tl:
                best, f, ht = 0.3, "title", True
            elif t in e.host:
                best, f, ht = 0.3, "url", True
            elif t in e.bare:
                best, f, ht = 0.3, "url", False
            if best <= 0.0:
                return 0.0, field, False
            if i == 0:
                field = f
            ht_only = ht_only and ht
            quals.append(best)
        return (sum(quals) / len(quals) if quals else 0.0), field, ht_only

    @staticmethod
    def _score_query(e: _QueryEntry, qn: str, toks: list[str]) -> float:
        if e.qn.startswith(qn):
            return 1.0
        if toks and all(any(w.startswith(t) for w in e.words) for t in toks):
            return 0.8
        if len(qn) >= 3 and qn in e.qn:
            return 0.3
        return 0.0

    @staticmethod
    def match_ranges(text: str, toks: list[str]) -> list[list[int]]:
        low = str(text or "").lower()
        spans: list[tuple[int, int]] = []
        for t in toks:
            if not t:
                continue
            m = re.search(r"(?<![0-9a-zÀ-\uffff])" + re.escape(t), low)
            idx = m.start() if m else low.find(t)
            if idx >= 0:
                spans.append((idx, idx + len(t)))
        spans.sort()
        merged: list[list[int]] = []
        for s, e in spans:
            if merged and s <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], e)
            else:
                merged.append([s, e])
        return merged

    # ------------------------------------------------------------------ suggest
    def suggest(
        self,
        q: str,
        *,
        context: str = "command",
        limit: int = 8,
        conversation_id: str = "",
        mail_context: bool = False,
    ) -> dict[str, Any]:
        """`GET /history/suggest` (v1.md §2.4)."""
        del conversation_id
        t0 = time.perf_counter()
        out: dict[str, Any] = {"inline": None, "items": [], "took_ms": 0.0}
        ok, why = self.can_read_history(require_enabled=True)
        if not ok:
            out["skipped"] = why
            return out
        st = self.get_settings()
        ctx = context if context in ("command", "address", "start") else "command"
        lim = max(1, min(int(limit or 8), 20))
        qs = str(q or "")[:200].strip()
        qn = normalize_query(qs)
        toks = [t for t in _TOKEN_SPLIT_RE.split(qn) if t][:6]
        if not qs or not toks:
            out["took_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)
            return out
        q_len = len(qs.replace(" ", ""))
        q_url = re.sub(r"^[a-z][a-z0-9+.-]*://", "", qs.lower())
        if q_url.startswith("www."):
            q_url = q_url[4:]
        no_space = " " not in qs
        has_sep = no_space and ("/" in q_url or "." in q_url)
        allow_mail = bool(mail_context) or qn.startswith("mail")
        hide_sens = bool(st["hide_sensitive"])

        url_scored: list[tuple[float, float, _UrlEntry, str]] = []
        query_scored: list[Any] = []
        inline: dict[str, Any] | None = None
        with self.runtime.store_lock:
            db = self._db()
            self._ensure_cache()
            if st["suggest_pages"]:
                cands: dict[int, _UrlEntry] = dict(self._url_cache)
                extra_ids: set[int] = set()
                if no_space and len(q_url) >= 3:
                    host_part = q_url.split("/", 1)[0]
                    for col in ("host", "etld1"):
                        for r in db.execute(
                            f"SELECT id FROM hist_urls WHERE {col} >= ? AND {col} < ? AND hidden = 0 ORDER BY frecency DESC LIMIT 30",
                            (host_part, host_part + "\uffff"),
                        ):
                            extra_ids.add(int(r[0]))
                    if "/" in q_url:
                        for pre in ("https://", "https://www.", "http://", "http://www."):
                            for r in db.execute(
                                "SELECT id FROM hist_urls WHERE url_norm >= ? AND url_norm < ? AND hidden = 0 LIMIT 20",
                                (pre + q_url, pre + q_url + "\uffff"),
                            ):
                                extra_ids.add(int(r[0]))
                if len(toks[0]) >= 3 or len(toks) > 1:
                    expr = "{title url_tokens} : (" + " AND ".join(f'"{t}"*' for t in toks) + ")"
                    try:
                        for r in db.execute(
                            "SELECT rowid FROM hist_fts WHERE hist_fts MATCH ? AND kind = 'url' LIMIT 300", (expr,)
                        ):
                            extra_ids.add(int(r[0]) // 2)
                    except sqlite3.Error:
                        pass
                missing = [i for i in extra_ids if i not in cands]
                for ch in _chunks(missing):
                    ph = ",".join("?" for _ in ch)
                    for r in db.execute(f"SELECT {_URL_COLS} FROM hist_urls WHERE id IN ({ph}) AND hidden = 0", ch):
                        cands[int(r["id"])] = _UrlEntry(r)
                for e in cands.values():
                    if e.hidden:
                        continue
                    blob = e.blob
                    if not (has_sep and e.bare.startswith(q_url)) and not all(t in blob for t in toks):
                        continue
                    qual, field, ht = self._score_url(e, toks, q_url, has_sep)
                    if qual <= 0.0:
                        continue
                    if e.sensitive and hide_sens and not (q_len >= SENSITIVE_MIN_CHARS and ht):
                        continue
                    url_scored.append((qual * math.log1p(max(0.0, e.frecency)), e.frecency, e, field))
                if (ctx in ("address", "command") or (ctx == "start" and q_len >= 2)) and no_space:
                    inline = self._inline_completion(db, q_url, pool=self._url_cache)
            if st["suggest_queries"]:
                qcands: dict[int, _QueryEntry] = dict(self._query_cache)
                extra_q: set[int] = set()
                for r in db.execute(
                    "SELECT id FROM hist_queries WHERE query_norm >= ? AND query_norm < ? AND hidden = 0 ORDER BY frecency DESC LIMIT 30",
                    (qn, qn + "\uffff"),
                ):
                    extra_q.add(int(r[0]))
                if len(toks[0]) >= 3 or len(toks) > 1:
                    expr = "query : (" + " AND ".join(f'"{t}"*' for t in toks) + ")"
                    try:
                        for r in db.execute(
                            "SELECT rowid FROM hist_fts WHERE hist_fts MATCH ? AND kind = 'query' LIMIT 200", (expr,)
                        ):
                            extra_q.add((int(r[0]) - 1) // 2)
                    except sqlite3.Error:
                        pass
                missing_q = [i for i in extra_q if i not in qcands]
                for ch in _chunks(missing_q):
                    ph = ",".join("?" for _ in ch)
                    for r in db.execute(f"SELECT {_QUERY_COLS} FROM hist_queries WHERE id IN ({ph}) AND hidden = 0", ch):
                        qcands[int(r["id"])] = _QueryEntry(r)
                for e in qcands.values():
                    if e.hidden:
                        continue
                    if ctx == "address" and e.route != "web_search":
                        continue
                    if e.route == "mail" and not allow_mail:
                        continue
                    if not all(t in e.qn for t in toks):
                        continue
                    qual = self._score_query(e, qn, toks)
                    if qual <= 0.0:
                        continue
                    if e.sensitive and hide_sens and q_len < SENSITIVE_MIN_CHARS:
                        continue
                    query_scored.append((qual * math.log1p(max(0.0, e.frecency)), e.frecency, e, qual))

        url_scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
        # One row per query text: the most-used route represents it, ranked by the summed frecency of all routes.
        by_text: dict[Any, list[Any]] = {}
        for item in query_scored:
            by_text.setdefault(item[2].qn if QUERY_COLLAPSE_ROUTES else (item[2].qn, item[2].route), []).append(item)
        collapsed: list[tuple[float, float, _QueryEntry]] = []
        for group in by_text.values():
            best = max(group, key=lambda x: x[1])
            tot_f = sum(max(0.0, x[1]) for x in group)
            collapsed.append((best[3] * math.log1p(tot_f), tot_f, best[2]))
        query_scored = sorted(collapsed, key=lambda x: (x[0], x[1]), reverse=True)

        def _url_item(sc: float, e: _UrlEntry, field: str, section: str) -> dict[str, Any]:
            text = e.title if field == "title" else e.url
            return {
                "kind": "history_url", "id": e.id, "title": e.title, "url": e.url,
                "favicon_origin": favicon_origin(e.url), "score": round(sc, 4),
                "match_ranges": self.match_ranges(text, toks), "field": field,
                "sensitive": bool(e.sensitive), "section": section,
            }

        def _query_item(sc: float, e: _QueryEntry, section: str) -> dict[str, Any]:
            return {
                "kind": "history_query", "id": e.id, "title": e.query, "query": e.query, "route": e.route,
                "score": round(sc, 4), "match_ranges": self.match_ranges(e.query, toks), "field": "query",
                "sensitive": bool(e.sensitive), "section": section,
            }

        items: list[dict[str, Any]] = []
        if ctx == "address":
            merged: list[tuple[float, float, str, Any, str]] = [(s, f, "u", e, fld) for s, f, e, fld in url_scored[: CAP_ADDRESS * 2]]
            merged += [(s, f, "q", e, "query") for s, f, e in query_scored[: CAP_ADDRESS]]
            merged.sort(key=lambda x: (x[0], x[1]), reverse=True)
            for s, _f, k, e, fld in merged[: min(lim, CAP_ADDRESS)]:
                items.append(_url_item(s, e, fld, "pages") if k == "u" else _query_item(s, e, "queries"))
        else:
            top_kind = None
            best_u = url_scored[0] if url_scored else None
            best_q = query_scored[0] if query_scored else None
            if best_u and (not best_q or best_u[0] >= best_q[0]) and best_u[0] >= TOP_HIT_MIN_SCORE:
                items.append(_url_item(best_u[0], best_u[2], best_u[3], "top_hit"))
                top_kind = ("u", best_u[2].id)
            elif best_q and best_q[0] >= TOP_HIT_MIN_SCORE:
                items.append(_query_item(best_q[0], best_q[2], "top_hit"))
                top_kind = ("q", best_q[2].id)
            qs_items = [x for x in query_scored if top_kind != ("q", x[2].id)][:CAP_QUERIES]
            us_items = [x for x in url_scored if top_kind != ("u", x[2].id)][:CAP_PAGES]
            items += [_query_item(s, e, "queries") for s, _f, e in qs_items]
            items += [_url_item(s, e, fld, "pages") for s, _f, e, fld in us_items]
            items = items[:lim]
        out["inline"] = inline
        out["items"] = items
        took = round((time.perf_counter() - t0) * 1000.0, 3)
        out["took_ms"] = took
        self._note_suggest(took, len(items), inline is not None)
        return out

    def _inline_completion(
        self, db: sqlite3.Connection, q_url: str, *, pool: dict[int, _UrlEntry] | None = None
    ) -> dict[str, Any] | None:
        """Origins first (v1.md §2.4): host + `/`, or a full URL with `typed_count >= 2` once the user typed past the host."""
        if not q_url:
            return None
        if "/" in q_url:
            for pre in ("https://", "https://www.", "http://", "http://www."):
                r = db.execute(
                    """SELECT id, url FROM hist_urls WHERE url_norm >= ? AND url_norm < ? AND hidden = 0
                       AND sensitive = 0 AND typed_count >= ? ORDER BY frecency DESC LIMIT 1""",
                    (pre + q_url, pre + q_url + "\uffff", INLINE_URL_MIN_TYPED),
                ).fetchone()
                if r is not None:
                    url = str(r["url"])
                    if classify_sensitive_domain(url):
                        return None
                    return {"completion": bare_of(url), "url": url, "url_id": int(r["id"])}
            return None
        if pool is not None and len(q_url) <= 2:
            # 1-2 characters match thousands of rows: rank hosts from the RAM pool (top 2,000 by frecency),
            # then read exact per-host totals for the few leading hosts only.
            agg: dict[str, float] = {}
            for e in pool.values():
                if e.host.startswith(q_url):
                    agg[e.host] = agg.get(e.host, 0.0) + e.frecency
            rows = []
            for host in sorted(agg, key=agg.get, reverse=True)[:5]:
                r = db.execute(
                    """SELECT host, SUM(CASE WHEN hidden = 0 THEN typed_count ELSE 0 END) AS t,
                              SUM(CASE WHEN hidden = 0 THEN visit_count ELSE 0 END) AS v, MAX(sensitive) AS s
                       FROM hist_urls WHERE host = ?""",
                    (host,),
                ).fetchone()
                if r is not None and r["host"] is not None:
                    rows.append(r)
            return self._pick_inline_host(db, rows)
        rows = db.execute(
            """SELECT host, SUM(CASE WHEN hidden = 0 THEN typed_count ELSE 0 END) AS t,
                      SUM(CASE WHEN hidden = 0 THEN visit_count ELSE 0 END) AS v,
                      SUM(CASE WHEN hidden = 0 THEN frecency ELSE 0 END) AS f,
                      MAX(sensitive) AS s
               FROM hist_urls WHERE host >= ? AND host < ? GROUP BY host ORDER BY f DESC LIMIT 5""",
            (q_url, q_url + "\uffff"),
        ).fetchall()
        return self._pick_inline_host(db, rows)

    def _pick_inline_host(self, db: sqlite3.Connection, rows: list[Any]) -> dict[str, Any] | None:
        for r in rows:
            host = str(r["host"])
            if int(r["s"] or 0) or classify_sensitive_domain(host):
                continue
            if int(r["t"] or 0) < INLINE_MIN_TYPED and int(r["v"] or 0) < INLINE_MIN_VISITS:
                continue
            roots = [f"{s}://{w}{host}/" for s in ("https", "http") for w in ("", "www.")]
            ph = ",".join("?" for _ in roots)
            root_rows = db.execute(f"SELECT id, url, hidden FROM hist_urls WHERE url_norm IN ({ph})", roots).fetchall()
            if any(int(x["hidden"] or 0) == HIDDEN_USER for x in root_rows):
                continue
            visible_root = next((x for x in root_rows if int(x["hidden"] or 0) == 0), None)
            if visible_root is not None:
                url = str(visible_root["url"])
                uid: int | None = int(visible_root["id"])
            else:
                best = db.execute(
                    "SELECT url FROM hist_urls WHERE host = ? AND hidden = 0 ORDER BY frecency DESC LIMIT 1", (host,)
                ).fetchone()
                url = (favicon_origin(str(best["url"])) if best else f"https://{host}") + "/"
                uid = None
            return {"completion": host + "/", "url": url, "url_id": uid}
        return None

    def _note_suggest(self, took_ms: float, n_items: int, inline: bool) -> None:
        s = self._stats
        s["suggest_served"] += 1
        s["suggest_items"] += n_items
        s["inline_offered"] += 1 if inline else 0
        key = ("took_ms_le_5" if took_ms <= 5 else "took_ms_le_10" if took_ms <= 10 else
               "took_ms_le_25" if took_ms <= 25 else "took_ms_le_60" if took_ms <= 60 else "took_ms_gt_60")
        s[key] += 1
        if s["suggest_served"] >= 500:
            self.flush_telemetry()

    def flush_telemetry(self) -> None:
        """Counts only (v1.md §2.9): never URLs, hosts, titles or query text."""
        stats, self._stats = self._stats, self._empty_stats()
        if not any(stats.values()):
            return
        self._telemetry("stats", {k: int(v) for k, v in stats.items()})

    def _telemetry(self, event: str, metrics: dict[str, Any]) -> None:
        tel = getattr(self.runtime, "telemetry", None)
        if tel is None:
            return
        safe = {k: v for k, v in metrics.items() if isinstance(v, (int, float, bool))}
        safe.update({k: v for k, v in metrics.items() if isinstance(v, str) and k in ("range", "family", "context")})
        try:
            tel.record("history", event, metrics=safe)
        except Exception:
            pass

    def top(self, limit: int = 50) -> dict[str, Any]:
        """Prefetched snapshot for the first keystroke. Sensitive rows are left out while they are hidden (D5)."""
        ok, why = self.can_read_history(require_enabled=True)
        if not ok:
            return {"items": [], "skipped": why}
        st = self.get_settings()
        if not st["suggest_pages"]:
            return {"items": []}
        lim = max(1, min(int(limit or 50), 200))
        sens_sql = " AND sensitive = 0" if st["hide_sensitive"] else ""
        with self.runtime.store_lock:
            rows = self._db().execute(
                f"SELECT {_URL_COLS} FROM hist_urls WHERE hidden = 0{sens_sql} ORDER BY frecency DESC LIMIT ?", (lim,)
            ).fetchall()
        items = [
            {
                "kind": "history_url", "id": int(r["id"]), "title": str(r["title"] or ""), "url": str(r["url"]),
                "favicon_origin": favicon_origin(str(r["url"])), "score": round(math.log1p(float(r["frecency"] or 0.0)), 4),
                "match_ranges": [], "field": "url", "sensitive": bool(r["sensitive"]),
                "typed_count": int(r["typed_count"] or 0), "visit_count": int(r["visit_count"] or 0),
            }
            for r in rows
        ]
        return {"items": items}

    def hide(self, kind: str, item_id: Any) -> dict[str, Any]:
        """Shift+Delete: `hidden=2`, removed from `hist_fts` and from the RAM pools immediately."""
        ok, why = self.can_read_history()
        if not ok:
            return {"ok": True, "skipped": why}
        try:
            iid = int(item_id)
        except (TypeError, ValueError):
            return {"ok": False, "error": "invalid id"}
        with self.runtime.store_lock:
            db = self._db()
            if kind == "url":
                n = db.execute("UPDATE hist_urls SET hidden = ? WHERE id = ?", (HIDDEN_USER, iid)).rowcount
                _fts_delete_urls(db, [iid])
                self._url_cache.pop(iid, None)
            elif kind == "query":
                n = db.execute("UPDATE hist_queries SET hidden = ? WHERE id = ?", (HIDDEN_USER, iid)).rowcount
                _fts_delete_queries(db, [iid])
                self._query_cache.pop(iid, None)
            else:
                return {"ok": False, "error": "invalid kind"}
            db.commit()
        return {"ok": True, "hidden": bool(n)}

    # ------------------------------------------------------------------ History view
    def list_items(
        self,
        segment: str = "pages",
        *,
        q: str = "",
        before_ts: float | None = None,
        limit: int = 100,
        host: str = "",
    ) -> dict[str, Any]:
        ok, why = self.can_read_history()
        if not ok:
            return {"items": [], "next_before_ts": None, "skipped": why}
        lim = max(1, min(int(limit or 100), 500))
        bts = float(before_ts) if isinstance(before_ts, (int, float)) and before_ts > 0 else 1e18
        qs = str(q or "").strip()
        expr = fts_match_expr(qs) if qs else ""
        items: list[dict[str, Any]] = []
        with self.runtime.store_lock:
            db = self._db()
            if segment == "pages":
                where = ["v.ts < ?", "u.hidden != 1", "v.transition != 'redirect'"]
                params: list[Any] = [bts]
                if host:
                    h = str(host).strip().lower().removeprefix("www.")
                    # "More from this site": a registrable domain filters the whole site, a subdomain only itself.
                    where.append("u.etld1 = ?" if _etld1(h) == h else "u.host = ?")
                    params.append(h)
                if expr:
                    where.append(
                        "u.id IN (SELECT rowid / 2 FROM hist_fts WHERE hist_fts MATCH ? AND kind = 'url')"
                    )
                    params.append("{title url_tokens} : (" + expr + ")")
                sql = f"""SELECT v.id, v.ts, v.url_id, u.title, u.url, u.visit_count FROM hist_visits v
                          JOIN hist_urls u ON u.id = v.url_id WHERE {' AND '.join(where)} ORDER BY v.ts DESC LIMIT ?"""
                for r in db.execute(sql, params + [lim]):
                    items.append({"id": int(r["id"]), "kind": "visit", "url_id": int(r["url_id"]), "title": str(r["title"] or ""),
                                  "url": str(r["url"]), "ts": float(r["ts"]), "visit_count": int(r["visit_count"] or 0),
                                  "favicon_origin": favicon_origin(str(r["url"]))})
            elif segment == "queries":
                where = ["last_ts < ?"]
                params = [bts]
                if expr:
                    where.append("id IN (SELECT (rowid - 1) / 2 FROM hist_fts WHERE hist_fts MATCH ? AND kind = 'query')")
                    params.append("query : (" + expr + ")")
                for r in db.execute(
                    f"SELECT id, query, route, last_ts, use_count FROM hist_queries WHERE {' AND '.join(where)} ORDER BY last_ts DESC LIMIT ?",
                    params + [lim],
                ):
                    items.append({"id": int(r["id"]), "kind": "query", "title": str(r["query"]), "query": str(r["query"]),
                                  "route": str(r["route"]), "ts": float(r["last_ts"]), "visit_count": int(r["use_count"] or 0)})
            elif segment == "closed":
                for r in db.execute(
                    "SELECT id, tab_id, conversation_id, url, title, closed_ts FROM hist_closed_tabs WHERE closed_ts < ? ORDER BY closed_ts DESC LIMIT ?",
                    (bts, lim),
                ):
                    items.append({"id": int(r["id"]), "kind": "closed", "title": str(r["title"] or ""), "url": str(r["url"]),
                                  "ts": float(r["closed_ts"]), "tab_id": str(r["tab_id"] or ""),
                                  "conversation_id": r["conversation_id"], "favicon_origin": favicon_origin(str(r["url"]))})
            else:
                return {"items": [], "next_before_ts": None, "error": "invalid segment"}
        nxt = items[-1]["ts"] if len(items) >= lim else None
        return {"items": items, "next_before_ts": nxt}

    def _delete_urls(self, db: sqlite3.Connection, ids: list[int]) -> int:
        n = 0
        for ch in _chunks(ids):
            ph = ",".join("?" for _ in ch)
            db.execute(f"DELETE FROM hist_visits WHERE url_id IN ({ph})", ch)
            n += db.execute(f"DELETE FROM hist_urls WHERE id IN ({ph})", ch).rowcount
            _fts_delete_urls(db, ch)
        for i in ids:
            self._url_cache.pop(i, None)
        return n

    def _delete_queries(self, db: sqlite3.Connection, ids: list[int]) -> int:
        n = 0
        for ch in _chunks(ids):
            ph = ",".join("?" for _ in ch)
            n += db.execute(f"DELETE FROM hist_queries WHERE id IN ({ph})", ch).rowcount
            _fts_delete_queries(db, ch)
        for i in ids:
            self._query_cache.pop(i, None)
        return n

    def _resync_urls_after_visit_delete(self, db: sqlite3.Connection, url_ids: Iterable[int], *, drop_orphans: bool, keep: set[str]) -> int:
        """Recounts URL rows after visits were removed; deletes orphans (no visits left) unless kept."""
        ids = sorted({int(i) for i in url_ids})
        orphans: list[int] = []
        alive: list[int] = []
        for ch in _chunks(ids):
            ph = ",".join("?" for _ in ch)
            stats = {
                int(r[0]): (int(r[1] or 0), int(r[2] or 0), float(r[3] or 0.0))
                for r in db.execute(
                    f"""SELECT url_id, SUM(CASE WHEN transition != 'redirect' THEN 1 ELSE 0 END),
                               SUM(CASE WHEN transition = 'typed' THEN 1 ELSE 0 END), MAX(ts)
                        FROM hist_visits WHERE url_id IN ({ph}) GROUP BY url_id""",
                    ch,
                )
            }
            for r in db.execute(f"SELECT id, url_norm, visit_count, typed_count FROM hist_urls WHERE id IN ({ph})", ch):
                uid = int(r[0])
                if uid not in stats:
                    if drop_orphans and str(r[1]) not in keep:
                        orphans.append(uid)
                    continue
                vc, tc, last = stats[uid]
                db.execute(
                    "UPDATE hist_urls SET visit_count = MIN(visit_count, ?), typed_count = MIN(typed_count, ?), last_visit_ts = ? WHERE id = ?",
                    (max(vc, 0), max(tc, 0), last, uid),
                )
                alive.append(uid)
        removed = self._delete_urls(db, orphans) if orphans else 0
        if alive:
            recompute_url_frecency(db, alive, now=self._now(), bookmarked_norms=keep)
        return removed

    def delete_items(self, kind: str, ids: list[Any]) -> dict[str, Any]:
        ok, why = self.can_read_history()
        if not ok:
            return {"ok": True, "removed": 0, "skipped": why}
        clean: list[int] = []
        for i in ids or []:
            try:
                clean.append(int(i))
            except (TypeError, ValueError):
                continue
        clean = clean[:5000]
        removed = 0
        with self.runtime.store_lock:
            db = self._db()
            if kind == "url":
                removed = self._delete_urls(db, clean)
            elif kind == "query":
                removed = self._delete_queries(db, clean)
            elif kind == "visit":
                touched: set[int] = set()
                for ch in _chunks(clean):
                    ph = ",".join("?" for _ in ch)
                    touched.update(int(r[0]) for r in db.execute(f"SELECT url_id FROM hist_visits WHERE id IN ({ph})", ch))
                    removed += db.execute(f"DELETE FROM hist_visits WHERE id IN ({ph})", ch).rowcount
                self._resync_urls_after_visit_delete(db, touched, drop_orphans=True, keep=set())
            elif kind == "closed":
                for ch in _chunks(clean):
                    ph = ",".join("?" for _ in ch)
                    removed += db.execute(f"DELETE FROM hist_closed_tabs WHERE id IN ({ph})", ch).rowcount
            else:
                return {"ok": False, "error": "invalid kind"}
            db.commit()
        self._invalidate()
        return {"ok": True, "removed": int(removed)}

    def forget_site(self, host: str) -> dict[str, Any]:
        """Removes every URL, visit, query and closed tab on that eTLD+1 (resolved server side)."""
        ok, why = self.can_read_history()
        if not ok:
            return {"ok": True, "removed": {"urls": 0, "visits": 0, "queries": 0}, "skipped": why}
        raw = str(host or "").strip().lower()
        c = canonicalize_url(raw if "://" in raw else f"https://{raw}")
        if not c:
            return {"ok": False, "error": "invalid host"}
        site = c["etld1"]
        with self.runtime.store_lock:
            db = self._db()
            ids = [int(r[0]) for r in db.execute("SELECT id FROM hist_urls WHERE etld1 = ? OR host = ?", (site, site))]
            visits = 0
            for ch in _chunks(ids):
                ph = ",".join("?" for _ in ch)
                visits += int(db.execute(f"SELECT COUNT(*) FROM hist_visits WHERE url_id IN ({ph})", ch).fetchone()[0])
            urls = self._delete_urls(db, ids)
            # Queries carry no result URL; remove those that name the site (more private, see NOTES deviations).
            site_label = site.split(".", 1)[0]
            q_ids = [
                int(r[0])
                for r in db.execute(
                    "SELECT id FROM hist_queries WHERE instr(query_norm, ?) > 0 OR instr(query_norm, ?) > 0",
                    (site, site_label if len(site_label) >= 4 else site),
                )
            ]
            queries = self._delete_queries(db, q_ids)
            closed_rows = [int(r[0]) for r in db.execute("SELECT id, url FROM hist_closed_tabs").fetchall()
                           if (canonicalize_url(str(r[1])) or {}).get("etld1") == site]
            for ch in _chunks(closed_rows):
                ph = ",".join("?" for _ in ch)
                db.execute(f"DELETE FROM hist_closed_tabs WHERE id IN ({ph})", ch)
            db.commit()
        self._invalidate()
        return {"ok": True, "site": site, "removed": {"urls": urls, "visits": visits, "queries": queries, "closed": len(closed_rows)}}

    @staticmethod
    def _parse_range(rng: str) -> tuple[bool, float | None]:
        if rng not in CLEAR_RANGES:
            return False, None
        return True, CLEAR_RANGES[rng]

    def clear_preview(self, rng: str, kinds: list[str] | None, *, now: float | None = None) -> dict[str, Any]:
        ok, why = self.can_read_history()
        zero = {"pages": 0, "visits": 0, "queries": 0, "closed": 0}
        if not ok:
            return {"counts": zero, "skipped": why}
        valid, span = self._parse_range(str(rng or ""))
        if not valid:
            return {"counts": zero, "error": "invalid range"}
        ks = [k for k in (kinds or list(CLEAR_KINDS)) if k in CLEAR_KINDS]
        t = float(now if now is not None else self._now())
        cutoff = (t - span) if span is not None else -1.0
        counts = dict(zero)
        with self.runtime.store_lock:
            db = self._db()
            if "pages" in ks:
                counts["visits"] = int(db.execute("SELECT COUNT(*) FROM hist_visits WHERE ts >= ?", (cutoff,)).fetchone()[0])
                counts["pages"] = int(
                    db.execute(
                        """SELECT COUNT(*) FROM hist_urls u WHERE u.last_visit_ts >= ? AND NOT EXISTS
                           (SELECT 1 FROM hist_visits v WHERE v.url_id = u.id AND v.ts < ?)""",
                        (cutoff, cutoff),
                    ).fetchone()[0]
                )
            if "queries" in ks:
                counts["queries"] = int(db.execute("SELECT COUNT(*) FROM hist_queries WHERE last_ts >= ?", (cutoff,)).fetchone()[0])
            if "closed" in ks:
                counts["closed"] = int(db.execute("SELECT COUNT(*) FROM hist_closed_tabs WHERE closed_ts >= ?", (cutoff,)).fetchone()[0])
        return {"counts": counts, "range": rng, "kinds": ks}

    def clear(self, rng: str, kinds: list[str] | None, *, now: float | None = None) -> dict[str, Any]:
        """Clear browsing data: visits in the window, then orphan URLs; queries / closed tabs used in the window."""
        ok, why = self.can_read_history()
        removed = {"pages": 0, "visits": 0, "queries": 0, "closed": 0}
        if not ok:
            return {"ok": True, "removed": removed, "skipped": why}
        valid, span = self._parse_range(str(rng or ""))
        if not valid:
            return {"ok": False, "error": "invalid range", "removed": removed}
        ks = [k for k in (kinds or list(CLEAR_KINDS)) if k in CLEAR_KINDS]
        if not ks:
            return {"ok": False, "error": "no kinds", "removed": removed}
        t = float(now if now is not None else self._now())
        cutoff = (t - span) if span is not None else -1.0
        with self.runtime.store_lock:
            db = self._db()
            if "pages" in ks:
                if span is None:
                    removed["visits"] = db.execute("DELETE FROM hist_visits").rowcount
                    removed["pages"] = db.execute("DELETE FROM hist_urls").rowcount
                    db.execute("DELETE FROM hist_fts WHERE kind = 'url'")
                    self._url_cache.clear()
                else:
                    touched = [int(r[0]) for r in db.execute("SELECT DISTINCT url_id FROM hist_visits WHERE ts >= ?", (cutoff,))]
                    removed["visits"] = db.execute("DELETE FROM hist_visits WHERE ts >= ?", (cutoff,)).rowcount
                    # URLs first seen inside the window that have no visits (e.g. title-only rows) go too.
                    touched += [int(r[0]) for r in db.execute("SELECT id FROM hist_urls WHERE first_visit_ts >= ?", (cutoff,))]
                    removed["pages"] = self._resync_urls_after_visit_delete(db, touched, drop_orphans=True, keep=set())
            if "queries" in ks:
                q_ids = [int(r[0]) for r in db.execute("SELECT id FROM hist_queries WHERE last_ts >= ?", (cutoff,))]
                removed["queries"] = self._delete_queries(db, q_ids)
            if "closed" in ks:
                removed["closed"] = db.execute("DELETE FROM hist_closed_tabs WHERE closed_ts >= ?", (cutoff,)).rowcount
            db.commit()
        self._invalidate()
        self._telemetry("clear", {"range": str(rng), "pages": removed["pages"], "visits": removed["visits"],
                                  "queries": removed["queries"], "closed": removed["closed"]})
        return {"ok": True, "removed": removed}

    # ------------------------------------------------------------------ retention + idle
    def apply_retention(self, *, now: float | None = None, keep_urls: Iterable[str] | None = None) -> dict[str, Any]:
        """Deletes visits older than the window, then URLs with no visits that are not bookmarked, then queries."""
        ok, why = self.can_read_history()
        if not ok:
            return {"ok": True, "skipped": why}
        days = int(self.get_settings()["retention_days"])
        t = float(now if now is not None else self._now())
        out = {"visits": 0, "urls": 0, "queries": 0, "closed": 0, "retention_days": days}
        with self.runtime.store_lock:
            db = self._db()
            if days > 0:
                cutoff = t - days * DAY
                keep = bookmarked_url_norms(db, keep_urls)
                touched = [int(r[0]) for r in db.execute("SELECT DISTINCT url_id FROM hist_visits WHERE ts < ?", (cutoff,))]
                out["visits"] = db.execute("DELETE FROM hist_visits WHERE ts < ?", (cutoff,)).rowcount
                stale = [int(r[0]) for r in db.execute(
                    "SELECT id FROM hist_urls u WHERE last_visit_ts < ? AND NOT EXISTS (SELECT 1 FROM hist_visits v WHERE v.url_id = u.id)",
                    (cutoff,),
                )]
                out["urls"] = self._resync_urls_after_visit_delete(db, set(touched) | set(stale), drop_orphans=True, keep=keep)
                q_ids = [int(r[0]) for r in db.execute("SELECT id FROM hist_queries WHERE last_ts < ?", (cutoff,))]
                out["queries"] = self._delete_queries(db, q_ids)
                out["closed"] = db.execute("DELETE FROM hist_closed_tabs WHERE closed_ts < ?", (cutoff,)).rowcount
            _trim_closed_tabs(db)
            db.commit()
        if out["visits"] or out["urls"] or out["queries"]:
            self._invalidate()
        return {"ok": True, **out}

    def recompute_frecency_pass(self, *, now: float | None = None, since: float | None = None) -> dict[str, Any]:
        """Idle pass: recomputes rows whose age bucket can have changed since the previous pass."""
        ok, why = self.can_read_history()
        if not ok:
            return {"ok": True, "skipped": why}
        t = float(now if now is not None else self._now())
        prev = float(since) if since is not None else t - DAY
        lower = prev - (AGE_BUCKETS[-1][0] + 1.0) * DAY
        with self.runtime.store_lock:
            db = self._db()
            ids = [int(r[0]) for r in db.execute("SELECT id FROM hist_urls WHERE last_visit_ts >= ?", (lower,))]
            recompute_url_frecency(db, ids, now=t, bookmarked_norms=bookmarked_url_norms(db))
            q_rows = db.execute("SELECT id, use_count, last_ts, route FROM hist_queries WHERE last_ts >= ?", (lower,)).fetchall()
            db.executemany(
                "UPDATE hist_queries SET frecency = ? WHERE id = ?",
                [(compute_query_frecency(int(r[1] or 0), float(r[2] or 0.0), str(r[3]), now=t), int(r[0])) for r in q_rows],
            )
            db.commit()
        self._invalidate()
        return {"ok": True, "urls": len(ids), "queries": len(q_rows)}

    def run_idle_maintenance(self, *, now: float | None = None, force: bool = False) -> list[str]:
        """Called by the v0.40 scheduler on idle: at most once per 24 h, retention + frecency recompute."""
        ok, _why = self.can_read_history()
        if not ok:
            return []
        t = float(now if now is not None else self._now())
        with self.runtime.store_lock:
            raw = self._meta_get(META_LAST_MAINT)
        try:
            last = float(raw) if raw else 0.0
        except ValueError:
            last = 0.0
        if not force and last > 0.0 and t - last < DAY:
            return []
        self.apply_retention(now=t)
        self.recompute_frecency_pass(now=t, since=last if last > 0.0 else None)
        with self.runtime.store_lock:
            self._meta_set(META_LAST_MAINT, repr(t))
            self._db().commit()
        self.flush_telemetry()
        return ["history_maintenance"]

    # ------------------------------------------------------------------ remote suggestions (opt-in)
    def remote_suggest_block(self, q: str, *, context: str = "", mail_context: bool = False) -> str | None:
        """Returns the exclusion reason, or None when the text may be sent (v1.md §2.5)."""
        ok, why = self.can_read_history()
        if not ok:
            return why
        st = self.get_settings()
        if not st["remote_suggest"]:
            return "off"
        if not SEARCH_ENGINES.get(st["search_engine"], {}).get("suggest"):
            return "unsupported_engine"
        text = str(q or "").strip()
        if len(text) <= 2:
            return "too_short"
        if mail_context or context == "mail" or normalize_query(text).startswith("mail"):
            return "mail_context"
        if looks_like_url(text):
            return "url_like"
        if EMAIL_RE.search(text):
            return "email"
        if scrub_secrets(text) != text:
            return "scrubbable"
        if sensitive_for("", text) or any(
            classify_sensitive_domain(tok) for tok in text.split() if "." in tok
        ):
            return "sensitive"
        return None

    def remote_suggest(self, q: str, *, context: str = "", mail_context: bool = False) -> dict[str, Any]:
        st = self.get_settings()
        engine = st["search_engine"]
        block = self.remote_suggest_block(q, context=context, mail_context=mail_context)
        if block:
            return {"items": [], "engine": engine, "skipped": block}
        text = str(q or "").strip()[:120]
        pid = self._active_pid() or ""
        key = (pid, engine, normalize_query(text))
        now = time.monotonic()
        with self._lock:
            hit = self._remote_cache.get(key)
            if hit and now - hit[0] < REMOTE_CACHE_TTL_SECS:
                return {"items": list(hit[1]), "engine": engine, "cached": True}
            if now - self._remote_last_ts < REMOTE_RATE_LIMIT_SECS:
                return {"items": [], "engine": engine, "skipped": "rate_limited"}
            self._remote_last_ts = now
        url = SEARCH_ENGINES[engine]["suggest"].format(q=urllib.parse.quote(text, safe=""))
        items: list[str] = []
        try:
            resp = safe_fetch(
                url,
                headers={"Accept": "application/json", "User-Agent": "Satz"},
                timeout=1.5,
                max_bytes=64 * 1024,
                require_https=True,
                allow_redirects=False,
                purpose="history_remote_suggest",
            )
            items = self._parse_remote(resp.text())
        except Exception as exc:
            return {"items": [], "engine": engine, "error": type(exc).__name__}
        with self._lock:
            if self._active_pid() == pid and pid:
                self._remote_cache[key] = (time.monotonic(), list(items))
                if len(self._remote_cache) > 500:
                    self._remote_cache.pop(next(iter(self._remote_cache)))
        return {"items": items, "engine": engine}

    @staticmethod
    def _parse_remote(body: str) -> list[str]:
        try:
            data = json.loads(body)
        except (ValueError, TypeError):
            return []
        raw: list[Any] = []
        if isinstance(data, list) and len(data) >= 2 and isinstance(data[1], list):
            raw = data[1]
        elif isinstance(data, list):
            raw = [d.get("phrase") if isinstance(d, dict) else d for d in data]
        out: list[str] = []
        for s in raw:
            if not isinstance(s, str):
                continue
            clean = _WS_RE.sub(" ", re.sub(r"[\x00-\x1f\x7f]+", " ", s)).strip()[:120]
            if clean and clean not in out:
                out.append(clean)
            if len(out) >= 8:
                break
        return out

    def clear_remote_cache(self) -> None:
        with self._lock:
            self._remote_cache.clear()

    # ------------------------------------------------------------------ import + bootstrap
    def import_visits(self, visits: Iterable[dict[str, Any]], queries: Iterable[dict[str, Any]] = (), *,
                      transition: str = "import", family: str = "", progress_cb: Callable[[int], None] | None = None,
                      emit: bool = True) -> dict[str, Any]:
        ok, why = self.can_record_history()
        if not ok:
            return {"ok": True, "skipped": why, "imported": {"urls": 0, "visits": 0, "queries": 0}}
        with self.runtime.store_lock:
            db = self._db()
            bm = bookmarked_url_norms(db)
            res = bulk_import_visits(db, visits, transition=transition, bookmarked_norms=bm, progress_cb=progress_cb)
            q_res = bulk_import_queries(db, queries)
        self._invalidate()
        imported = {"urls": int(res["urls"]), "visits": int(res["visits"]), "queries": int(q_res["queries"])}
        if emit:
            self._telemetry("import", {"family": family or "unknown", **imported, "skipped": int(res["skipped"])})
        return {"ok": True, "imported": imported, "skipped": int(res["skipped"])}

    def bootstrap_status(self) -> dict[str, Any]:
        ok, why = self.can_read_history()
        if not ok:
            return {"pending": False, "skipped": why}
        with self.runtime.store_lock:
            v = self._meta_get(META_BOOTSTRAP)
        return {"pending": v is None, "state": v or ""}

    def _local_profile_count(self) -> int:
        try:
            return len((self.runtime.passwords.list_profiles() or {}).get("profiles") or [])
        except Exception:
            return -1

    def bootstrap_legacy(self, rows: list[dict[str, Any]], profile_count: Any) -> dict[str, Any]:
        """One-time copy of the install-wide `history_log` (no profile_id) into the only profile."""
        ok, why = self.can_record_history()
        if not ok:
            return {"ok": True, "imported": 0, "skipped": why}
        with self.runtime.store_lock:
            state = self._meta_get(META_BOOTSTRAP)
        if state is not None:
            return {"ok": True, "imported": 0, "skipped": "already_done", "state": state}
        try:
            pc = int(profile_count)
        except (TypeError, ValueError):
            pc = -1
        local_pc = self._local_profile_count()
        if pc != 1 or local_pc != 1:
            with self.runtime.store_lock:
                self._meta_set(META_BOOTSTRAP, "skipped_multi_profile")
                self._db().commit()
            return {"ok": False, "imported": 0, "skipped": "multi_profile",
                    "error": "Legacy history is copied only when the install has exactly one profile."}
        items = []
        for r in (rows or [])[:50000]:
            if not isinstance(r, dict):
                continue
            items.append({"url": r.get("url"), "title": r.get("title"), "ts": _parse_ts(r.get("visited_at")),
                          "conversation_id": r.get("conversation_id"), "transition": "link"})
        res = self.import_visits(items, transition="link", family="legacy")
        with self.runtime.store_lock:
            self._meta_set(META_BOOTSTRAP, "done")
            self._db().commit()
        return {"ok": True, "imported": int(res.get("imported", {}).get("visits", 0)), "skipped": res.get("skipped", 0)}

    # ------------------------------------------------------------------ chat tool helper
    def search_for_tool(self, query: str, *, since_days: int | None = None, limit: int = 10,
                        allow_sensitive_hosts: Iterable[str] = ()) -> list[dict[str, Any]]:
        ok, _why = self.can_read_history()
        if not ok:
            return []
        lim = max(1, min(int(limit or 10), 10))
        expr = fts_match_expr(query)
        allow = {str(h).lower().removeprefix("www.") for h in allow_sensitive_hosts if h}
        cutoff = self._now() - int(since_days) * DAY if since_days else -1.0
        with self.runtime.store_lock:
            db = self._db()
            if expr:
                rows = db.execute(
                    """SELECT u.id, u.url, u.title, u.host, u.etld1, u.last_visit_ts, u.sensitive FROM hist_urls u
                       WHERE u.id IN (SELECT rowid / 2 FROM hist_fts WHERE hist_fts MATCH ? AND kind = 'url')
                       AND u.hidden = 0 AND u.last_visit_ts >= ? ORDER BY u.frecency DESC LIMIT ?""",
                    ("{title url_tokens} : (" + expr + ")", cutoff, lim * 4),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT id, url, title, host, etld1, last_visit_ts, sensitive FROM hist_urls WHERE hidden = 0 AND last_visit_ts >= ? ORDER BY last_visit_ts DESC LIMIT ?",
                    (cutoff, lim * 4),
                ).fetchall()
        out = []
        for r in rows:
            names = {str(r["host"]), str(r["etld1"]), str(r["etld1"]).split(".", 1)[0]}
            if int(r["sensitive"] or 0) and not (names & allow):
                continue
            out.append({"title": str(r["title"] or ""), "url": str(r["url"]), "last_visit_ts": float(r["last_visit_ts"])})
            if len(out) >= lim:
                break
        return out

    # ------------------------------------------------------------------ HTTP
    def handle_get(self, route: str, params: dict[str, str]) -> tuple[dict[str, Any], int]:
        try:
            if route == "/history/suggest":
                return self.suggest(params.get("q", ""), context=params.get("context", "command"),
                                    limit=_int(params.get("limit"), 8), conversation_id=params.get("conversation_id", ""),
                                    mail_context=params.get("mail_context") == "1"), 200
            if route == "/history/top":
                return self.top(_int(params.get("limit"), 50)), 200
            if route == "/history/list":
                return self.list_items(params.get("segment", "pages"), q=params.get("q", ""),
                                       before_ts=_float(params.get("before_ts")), limit=_int(params.get("limit"), 100),
                                       host=params.get("host", "")), 200
            if route == "/history/clear_preview":
                return self.clear_preview(params.get("range", ""), _kinds(params.get("kinds"))), 200
            if route == "/history/settings":
                ok, why = self.can_read_history()
                base = self.get_settings() if ok else dict(SETTINGS_DEFAULTS)
                return ({**base, "skipped": why} if not ok else base), 200
            if route == "/history/remote_suggest":
                return self.remote_suggest(params.get("q", ""), context=params.get("context", ""),
                                           mail_context=params.get("mail_context") == "1"), 200
            if route == "/history/bootstrap_status":
                return self.bootstrap_status(), 200
            if route == "/history/import/sources":
                from satz_history_import import list_import_sources

                ok, why = self.can_read_history()
                if not ok:
                    return {"sources": [], "skipped": why}, 200
                return {"sources": list_import_sources(home=self.import_home)}, 200
        except Exception as exc:
            self._record_error("history_get", exc)
            return {"ok": False, "error": str(exc)}, 400
        return {"error": "not found"}, 404

    def handle_post(self, route: str, data: dict[str, Any]) -> tuple[dict[str, Any], int]:
        d = data if isinstance(data, dict) else {}
        try:
            if route == "/history/visit":
                rf = d.get("redirect_from")
                return self.record_visit(
                    str(d.get("url") or ""), str(d.get("title") or ""), tab_id=str(d.get("tab_id") or ""),
                    conversation_id=str(d.get("conversation_id") or ""), transition=str(d.get("transition") or "link"),
                    ts=_float(d.get("ts")), origin=str(d.get("origin") or ""), ephemeral=bool(d.get("ephemeral", False)),
                    incognito=bool(d.get("incognito", False)),
                    redirect_from=[str(x) for x in rf] if isinstance(rf, list) else None,
                ), 200
            if route == "/history/title":
                return self.record_title(str(d.get("url") or ""), str(d.get("title") or ""),
                                         tab_id=str(d.get("tab_id") or ""), origin=str(d.get("origin") or "")), 200
            if route == "/history/closed_tab":
                return self.record_closed_tab(
                    tab_id=str(d.get("tab_id") or ""), conversation_id=str(d.get("conversation_id") or ""),
                    url=str(d.get("url") or ""), title=str(d.get("title") or ""), kind=str(d.get("kind") or "site"),
                    closed_ts=_float(d.get("closed_ts")), origin=str(d.get("origin") or ""),
                    ephemeral=bool(d.get("ephemeral", False)), incognito=bool(d.get("incognito", False)),
                ), 200
            if route == "/history/closed_tab/pop":
                return self.pop_closed_tab(), 200
            if route == "/history/query":
                res = self.record_query(str(d.get("query") or ""), str(d.get("route") or ""),
                                        conversation_id=str(d.get("conversation_id") or ""), origin=str(d.get("origin") or ""),
                                        ephemeral=bool(d.get("ephemeral", False)))
                return res, (200 if res.get("ok") else 400)
            if route == "/history/hide":
                res = self.hide(str(d.get("kind") or ""), d.get("id"))
                return res, (200 if res.get("ok") else 400)
            if route == "/history/delete":
                ids = d.get("ids") if isinstance(d.get("ids"), list) else []
                res = self.delete_items(str(d.get("kind") or ""), ids)
                return res, (200 if res.get("ok") else 400)
            if route == "/history/forget_site":
                res = self.forget_site(str(d.get("host") or ""))
                return res, (200 if res.get("ok") else 400)
            if route == "/history/clear":
                kinds = d.get("kinds") if isinstance(d.get("kinds"), list) else None
                res = self.clear(str(d.get("range") or ""), [str(k) for k in kinds] if kinds else None)
                return res, (200 if res.get("ok") else 400)
            if route == "/history/settings":
                ok, why = self.can_read_history()
                if not ok:
                    return {"ok": True, "skipped": why, "settings": dict(SETTINGS_DEFAULTS)}, 200
                try:
                    return {"ok": True, "settings": self.set_settings(d)}, 200
                except ValueError as ve:
                    return {"ok": False, "error": str(ve)}, 400
            if route == "/history/import":
                from satz_history_import import import_from_request

                res = import_from_request(self.runtime, d, home=self.import_home)
                return res, (200 if res.get("ok") else 400)
            if route == "/history/bootstrap_legacy":
                rows = d.get("rows") if isinstance(d.get("rows"), list) else []
                res = self.bootstrap_legacy(rows, d.get("profile_count"))
                return res, (200 if res.get("ok") or res.get("skipped") else 400)
        except Exception as exc:
            self._record_error("history_post", exc)
            return {"ok": False, "error": str(exc)}, 400
        return {"error": "not found"}, 404


def _int(v: Any, default: int) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _float(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _kinds(raw: Any) -> list[str] | None:
    if not raw:
        return None
    if isinstance(raw, list):
        return [str(x) for x in raw]
    return [k.strip() for k in str(raw).split(",") if k.strip()]


def _parse_ts(v: Any) -> float:
    """`history_log.visited_at` may be epoch seconds/ms or an ISO / SQLite datetime string."""
    if isinstance(v, (int, float)):
        f = float(v)
        return f / 1000.0 if f > 1e11 else f
    s = str(v or "").strip()
    if not s:
        return 0.0
    try:
        f = float(s)
        return f / 1000.0 if f > 1e11 else f
    except ValueError:
        pass
    from datetime import datetime, timezone

    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00").replace(" ", "T", 1))
    except ValueError:
        return 0.0
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()
