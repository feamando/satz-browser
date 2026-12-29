#!/usr/bin/env python3
"""
Portable Offline Profile Bundle Export, Ingest & UUID Most-Recently-Updated Merge

Produces and consumes standalone `.satzprofile` encrypted files protected solely by
the user's 6-digit PIN (Argon2id + HKDF-SHA256 `info=b"satz-profile-export-v1"` + AES-256-GCM
over zlib-compressed JSON). No source-machine OS keyring secrets are required to decrypt,
so bundles move freely offline between devices.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import os
import re
import secrets
import sqlite3
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

from satz_passwords import (
    MAX_EXPORT_DECOMPRESS_BYTES,
    MAX_EXPORT_ENVELOPE_BYTES,
    PIN_REGEX,
    PORTABLE_BUNDLE_V2_FORMAT,
    _slugify_profile,
    _utc_iso,
    atomic_write_bytes,
    atomic_write_text,
    decrypt_portable_bundle,
    encrypt_portable_bundle_v2,
)
from satz_profile_avatar import export_avatar_for_bundle, merge_avatar_from_bundle

# Per-file packing limit for directory members (`_read_dir_files`).
BUNDLE_MAX_FILE_BYTES = 24 * 1024 * 1024
# v0.48 M7 (plan v2 §2.7): the `brain_graph` snapshot member and its own size limit (same as a file by default).
BRAIN_GRAPH_MEMBER = "brain_graph"
BRAIN_GRAPH_FORMAT = "satz-brain-graph/1"
BRAIN_GRAPH_MAX_BYTES = BUNDLE_MAX_FILE_BYTES
# Brain dir entries never packed: the live store and its sidecar files, migration state, lock and backups
# (names match satz_brain_store.DB_FILENAME and satz_brain_migration BACKUP_PREFIX/STATE_FILE/LOCK_FILE).
BRAIN_DB_PREFIX = "brain_graph.sqlite"
BRAIN_BACKUP_PREFIX = ".backup-0.48-"
BRAIN_STATE_FILE = ".migration_state.json"
BRAIN_LOCK_FILE = ".migrate.lock"
BRAIN_IMPORT_TMP_PREFIX = ".brain_graph-import-"
_SQLITE_MAGIC = b"SQLite format 3\x00"

# Excludes bulky re-fetchable caches (mail bodies/HTML/attachments, drive file trees, news articles).
SYNC_META_TABLES_CONFIG: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("satz_provider_categories", "category_id", ("updated_at",)),
    ("satz_provider_entries", "id", ("updated_at", "created_at")),
    ("satz_provider_suggestions", "suggestion_id", ("updated_at",)),
    ("satz_news_topics", "topic_id", ("updated_at", "created_at")),
    ("satz_news_feeds", "feed_id", ("updated_at",)),
    ("satz_news_followed_stories", "story_id", ("updated_at", "created_at")),
    ("satz_bookmarks", "bookmark_id", ("changed_at", "last_indexed_at")),
    ("satz_watches", "watch_id", ("changed_at", "last_checked_at", "created_at")),
)


def _safe_bundle_rel_dest(root_dir: Path, raw_rel: Any) -> tuple[str, Path] | None:
    rel_s = str(raw_rel or "").strip().replace("\\", "/")
    if (
        not rel_s
        or "\x00" in rel_s
        or rel_s.startswith("/")
        or ":" in rel_s
        or re.match(r"^[a-zA-Z]:", rel_s)
    ):
        return None
    clean_rel = Path(rel_s)
    if clean_rel.drive or clean_rel.root or clean_rel.is_absolute() or ".." in clean_rel.parts:
        return None
    root_resolved = root_dir.resolve()
    try:
        dest = (root_resolved / clean_rel).resolve()
    except Exception:
        return None
    if not dest.is_relative_to(root_resolved) or dest == root_resolved:
        return None
    return clean_rel.as_posix(), dest


def _to_epoch(val: Any) -> float:
    """Converts numeric epochs or ISO-8601 date strings to UTC float seconds."""
    if val is None or val == "":
        return 0.0
    if isinstance(val, (int, float)):
        return max(0.0, float(val))
    raw = str(val).strip()
    if not raw:
        return 0.0
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    try:
        iso = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(0.0, float(dt.timestamp()))
    except Exception:
        return 0.0


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    ).fetchone()
    return row is not None


def _table_columns(conn: sqlite3.Connection, table_name: str) -> list[str]:
    if not _table_exists(conn, table_name):
        return []
    return [str(r[1]) for r in conn.execute(f"PRAGMA table_info({table_name})").fetchall()]


def _fetch_table_dicts(conn: sqlite3.Connection, table_name: str) -> list[dict[str, Any]]:
    cols = _table_columns(conn, table_name)
    if not cols:
        return []
    col_sql = ", ".join(f'"{c}"' for c in cols)
    rows = conn.execute(f'SELECT {col_sql} FROM "{table_name}"').fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        out.append({cols[i]: r[i] for i in range(len(cols))})
    return out


def _read_dir_files(
    root_dir: Path,
    *,
    max_file_bytes: int | None = None,
    exclude: Callable[[str], bool] | None = None,
    skipped: list[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Packs regular files inside `root_dir` as relative POSIX paths -> `{b64, mtime}`.

    `exclude(rel)` drops files before they are read; files over the per-file limit are left out and, when
    `skipped` is given, their relative paths are appended to it (callers report the count only).
    """
    limit = BUNDLE_MAX_FILE_BYTES if max_file_bytes is None else int(max_file_bytes)
    files: dict[str, dict[str, Any]] = {}
    if not root_dir.exists() or not root_dir.is_dir():
        return files
    for fp in sorted(root_dir.rglob("*")):
        if not fp.is_file():
            continue
        rel = fp.relative_to(root_dir).as_posix()
        if rel.endswith(".tmp") or rel.startswith(".trash/") or rel == ".DS_Store":
            continue
        if exclude is not None and exclude(rel):
            continue
        try:
            st = fp.stat()
            if st.st_size > limit:
                if skipped is not None:
                    skipped.append(rel)
                continue
            raw = fp.read_bytes()
            files[rel] = {
                "b64": base64.b64encode(raw).decode("ascii"),
                "mtime": float(st.st_mtime),
            }
        except Exception:
            continue
    return files


_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _frontmatter_stamp(md_bytes: bytes, fallback_mtime: float = 0.0) -> tuple[float, bool]:
    """(epoch, precise) from a Brain Markdown note: `$updated` (ISO with time) first, then `updated`/`created`.

    `precise` is False only when the stamp came from a bare date (`updated: 2026-12-29`); the file mtime fallback
    counts as precise.
    """
    try:
        text = md_bytes.decode("utf-8", errors="ignore")
        if text.startswith("---"):
            parts = text.split("---", 2)
            if len(parts) >= 3:
                fm_lines = [line.strip() for line in parts[1].splitlines()]
                for key in ("$updated:", "updated:", "created:"):
                    for s in fm_lines:
                        if s.startswith(key):
                            val = s[len(key) :].strip().strip('"').strip("'")
                            ts = _to_epoch(val)
                            if ts > 0.0:
                                return ts, not bool(_DATE_ONLY_RE.match(val))
    except Exception:
        pass
    return max(0.0, float(fallback_mtime or 0.0)), True


def _stamp_newer(inc: tuple[float, bool], loc: tuple[float, bool]) -> bool:
    """True when `inc` is newer: second precision when both sides carry a time, else day precision."""
    if inc[1] and loc[1]:
        return int(inc[0]) > int(loc[0])
    day = lambda ts: datetime.fromtimestamp(ts, tz=timezone.utc).date()  # noqa: E731
    return day(inc[0]) > day(loc[0])


def ensure_planck_sync_triggers(conn: sqlite3.Connection) -> None:
    """Ensures `satz_meta_ts`, `satz_sync_tombstones`, and update triggers exist on `planck_store.sqlite`."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS satz_meta_ts (
            key TEXT PRIMARY KEY,
            updated_at REAL NOT NULL DEFAULT 0.0
        );
        CREATE TABLE IF NOT EXISTS satz_sync_tombstones (
            table_name TEXT NOT NULL,
            row_key TEXT NOT NULL,
            deleted_at REAL NOT NULL DEFAULT 0.0,
            PRIMARY KEY (table_name, row_key)
        );
        """
    )
    if _table_exists(conn, "satz_meta"):
        conn.execute(
            "INSERT OR IGNORE INTO satz_meta_ts (key, updated_at) SELECT key, 0.0 FROM satz_meta"
        )
        conn.executescript(
            """
            CREATE TRIGGER IF NOT EXISTS trg_satz_meta_ai AFTER INSERT ON satz_meta
            BEGIN
                INSERT INTO satz_meta_ts (key, updated_at)
                VALUES (NEW.key, (julianday('now') - 2440587.5) * 86400.0)
                ON CONFLICT(key) DO UPDATE SET updated_at = excluded.updated_at;
                DELETE FROM satz_sync_tombstones WHERE table_name = 'satz_meta' AND row_key = NEW.key;
            END;
            CREATE TRIGGER IF NOT EXISTS trg_satz_meta_au AFTER UPDATE ON satz_meta
            BEGIN
                INSERT INTO satz_meta_ts (key, updated_at)
                VALUES (NEW.key, (julianday('now') - 2440587.5) * 86400.0)
                ON CONFLICT(key) DO UPDATE SET updated_at = excluded.updated_at;
                DELETE FROM satz_sync_tombstones WHERE table_name = 'satz_meta' AND row_key = NEW.key;
            END;
            CREATE TRIGGER IF NOT EXISTS trg_satz_meta_ad AFTER DELETE ON satz_meta
            BEGIN
                DELETE FROM satz_meta_ts WHERE key = OLD.key;
                INSERT INTO satz_sync_tombstones (table_name, row_key, deleted_at)
                VALUES ('satz_meta', OLD.key, (julianday('now') - 2440587.5) * 86400.0)
                ON CONFLICT(table_name, row_key) DO UPDATE SET deleted_at = excluded.deleted_at;
            END;
            """
        )

    for tbl, pk_col in (
        ("satz_news_topics", "topic_id"),
        ("satz_news_feeds", "feed_id"),
        ("satz_news_followed_stories", "story_id"),
        ("satz_provider_entries", "id"),
        ("satz_provider_categories", "category_id"),
        ("satz_bookmarks", "bookmark_id"),
        ("satz_watches", "watch_id"),
        ("personal", "domain"),
    ):
        if _table_exists(conn, tbl):
            conn.executescript(
                f"""
                CREATE TRIGGER IF NOT EXISTS trg_{tbl}_sync_ad AFTER DELETE ON "{tbl}"
                BEGIN
                    INSERT INTO satz_sync_tombstones (table_name, row_key, deleted_at)
                    VALUES ('{tbl}', CAST(OLD."{pk_col}" AS TEXT), (julianday('now') - 2440587.5) * 86400.0)
                    ON CONFLICT(table_name, row_key) DO UPDATE SET deleted_at = excluded.deleted_at;
                END;
                CREATE TRIGGER IF NOT EXISTS trg_{tbl}_sync_ai AFTER INSERT ON "{tbl}"
                BEGIN
                    DELETE FROM satz_sync_tombstones
                    WHERE table_name = '{tbl}' AND row_key = CAST(NEW."{pk_col}" AS TEXT);
                END;
                """
            )
    conn.commit()


def _collect_planck_store_snapshot(
    conn: sqlite3.Connection, *, include_history: bool = True
) -> tuple[dict[str, Any], float]:
    """Reads all portable settings & knowledge tables from a `planck_store.sqlite` connection."""
    ensure_planck_sync_triggers(conn)
    max_ts = 0.0

    ts_map = {
        str(r["key"]): float(r["updated_at"] or 0.0)
        for r in conn.execute("SELECT key, updated_at FROM satz_meta_ts").fetchall()
    }
    meta_rows: list[dict[str, Any]] = []
    for r in conn.execute("SELECT key, value FROM satz_meta").fetchall():
        k = str(r["key"])
        uts = float(ts_map.get(k, 0.0))
        max_ts = max(max_ts, uts)
        meta_rows.append({"key": k, "value": str(r["value"]), "updated_at": uts})

    tombstones = _fetch_table_dicts(conn, "satz_sync_tombstones")
    for tb in tombstones:
        max_ts = max(max_ts, _to_epoch(tb.get("deleted_at")))

    snapshot: dict[str, Any] = {
        "satz_meta": meta_rows,
        "satz_sync_tombstones": tombstones,
    }

    table_names = (
        "domains",
        "personal",
        "feedback",
        "facts",
        "passages",
        "edges",
        "queries",
        "satz_domain_visits",
        "satz_bookmarks",
        "satz_provider_categories",
        "satz_provider_entries",
        "satz_provider_suggestions",
        "satz_news_topics",
        "satz_news_feeds",
        "satz_news_followed_stories",
        "satz_news_followed_story_updates",
        "watches",
        "satz_watches",
        "satz_domain_recipes",
        "satz_skill_proposals",
        "satz_behavior_events",
        "satz_harness_signals",
        "upm_interests",
        "upm_contexts",
        "upm_snapshot",
        "upm_agenda",
        "upm_feed_feedback",
        "upm_ranker_weights",
    )
    for tname in table_names:
        rows = _fetch_table_dicts(conn, tname)
        if tname == "upm_interests":
            encoded_rows: list[dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                raw_emb = d.pop("emb_i8", None)
                if isinstance(raw_emb, (bytes, bytearray, memoryview)):
                    d["emb_i8_b64"] = base64.b64encode(bytes(raw_emb)).decode("ascii")
                encoded_rows.append(d)
            rows = encoded_rows
        snapshot[tname] = rows
        for row in rows:
            for col in ("updated_at", "changed_at", "last_success_at", "ts", "retrieved_at", "created_at", "last_seen", "built_at"):
                if col in row:
                    max_ts = max(max_ts, _to_epoch(row.get(col)))
    if include_history:
        # v0.41 browsing history (export option "Include browsing history", default on).
        from satz_history import collect_history_snapshot

        hist_snap, hts = collect_history_snapshot(conn)
        snapshot.update(hist_snap)
        max_ts = max(max_ts, hts)
    return snapshot, max_ts


def _row_ts(row: dict[str, Any], ts_cols: tuple[str, ...]) -> float:
    best = 0.0
    for c in ts_cols:
        best = max(best, _to_epoch(row.get(c)))
    return best


def _upsert_row_dict(
    conn: sqlite3.Connection,
    table_name: str,
    pk_cols: tuple[str, ...],
    row: dict[str, Any],
    allowed_cols: list[str],
) -> None:
    cols = [c for c in allowed_cols if c in row]
    if not cols:
        return
    col_sql = ", ".join(f'"{c}"' for c in cols)
    ph_sql = ", ".join("?" for _ in cols)
    non_pk = [c for c in cols if c not in pk_cols]
    pk_sql = ", ".join(f'"{c}"' for c in pk_cols)
    if non_pk:
        upd_sql = ", ".join(f'"{c}" = excluded."{c}"' for c in non_pk)
        sql = (
            f'INSERT INTO "{table_name}" ({col_sql}) VALUES ({ph_sql}) '
            f'ON CONFLICT({pk_sql}) DO UPDATE SET {upd_sql}'
        )
    else:
        sql = (
            f'INSERT OR IGNORE INTO "{table_name}" ({col_sql}) VALUES ({ph_sql})'
        )
    conn.execute(sql, [row[c] for c in cols])


def _merge_keyed_table(
    conn: sqlite3.Connection,
    table_name: str,
    pk_col: str,
    ts_cols: tuple[str, ...],
    incoming_rows: list[dict[str, Any]],
    incoming_tombstones: dict[str, float],
    local_tombstones: dict[str, float],
    *,
    is_merge: bool,
    nat_key_fn: Any = None,
    sanitize_insert_fn: Any = None,
) -> None:
    """Merges a keyed settings/knowledge table taking newer `updated_at` / deletion tombstones."""
    cols = _table_columns(conn, table_name)
    if not cols:
        return

    local_rows = _fetch_table_dicts(conn, table_name)
    by_pk: dict[str, dict[str, Any]] = {str(r[pk_col]): r for r in local_rows if r.get(pk_col) is not None}
    by_nat: dict[str, str] = {}
    if callable(nat_key_fn):
        for pk_val, r in by_pk.items():
            nk = nat_key_fn(r)
            if nk:
                by_nat[nk] = pk_val

    for raw_in in incoming_rows or []:
        row = dict(raw_in)
        if pk_col not in row or row[pk_col] is None:
            continue
        in_pk = str(row[pk_col])
        in_ts = _row_ts(row, ts_cols)

        matched_pk = in_pk if in_pk in by_pk else ""
        if not matched_pk and callable(nat_key_fn):
            nk = nat_key_fn(row)
            if nk and nk in by_nat:
                matched_pk = by_nat[nk]
                row[pk_col] = by_pk[matched_pk][pk_col]

        if not matched_pk:
            # Check if deleted locally more recently
            loc_del = max(local_tombstones.get(in_pk, 0.0), 0.0)
            if is_merge and loc_del > in_ts and loc_del > 0.0:
                continue
            if callable(sanitize_insert_fn):
                row = sanitize_insert_fn(row, existing=None)
            _upsert_row_dict(conn, table_name, (pk_col,), row, cols)
            by_pk[str(row[pk_col])] = row
            if callable(nat_key_fn):
                nk = nat_key_fn(row)
                if nk:
                    by_nat[nk] = str(row[pk_col])
        else:
            loc_row = by_pk[matched_pk]
            loc_ts = _row_ts(loc_row, ts_cols)
            if in_ts > loc_ts:
                if callable(sanitize_insert_fn):
                    row = sanitize_insert_fn(row, existing=loc_row)
                _upsert_row_dict(conn, table_name, (pk_col,), row, cols)
                by_pk[matched_pk] = row

    if is_merge and incoming_tombstones:
        for del_pk, del_ts in incoming_tombstones.items():
            if del_ts <= 0.0:
                continue
            loc_row = by_pk.get(del_pk)
            loc_ts = _row_ts(loc_row, ts_cols) if loc_row is not None else 0.0
            if loc_row is not None and del_ts > loc_ts:
                conn.execute(f'DELETE FROM "{table_name}" WHERE "{pk_col}" = ?', (del_pk,))
            if del_ts >= local_tombstones.get(del_pk, 0.0):
                conn.execute(
                    """
                    INSERT INTO satz_sync_tombstones (table_name, row_key, deleted_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(table_name, row_key) DO UPDATE SET
                        deleted_at = MAX(satz_sync_tombstones.deleted_at, excluded.deleted_at)
                    """,
                    (table_name, del_pk, float(del_ts)),
                )


def _merge_satz_meta(
    conn: sqlite3.Connection,
    incoming_meta: list[dict[str, Any]],
    inc_tombstones: dict[str, float],
    loc_tombstones: dict[str, float],
    *,
    is_merge: bool,
) -> None:
    loc_rows = {
        str(r["key"]): str(r["value"])
        for r in conn.execute("SELECT key, value FROM satz_meta").fetchall()
    }
    loc_ts = {
        str(r["key"]): float(r["updated_at"] or 0.0)
        for r in conn.execute("SELECT key, updated_at FROM satz_meta_ts").fetchall()
    }
    inc_map: dict[str, tuple[str, float]] = {}
    for item in incoming_meta or []:
        k = str(item.get("key") or "")
        if not k:
            continue
        inc_map[k] = (str(item.get("value") or ""), float(item.get("updated_at") or 0.0))

    # v0.42 D8: the onboarding record merges (union of completed/skipped, max version) instead of newest-wins.
    ob_item = inc_map.get("onboarding")
    if is_merge and ob_item is not None and "onboarding" in loc_rows:
        from satz_onboarding import merge_onboarding_records

        try:
            loc_ob = json.loads(loc_rows["onboarding"] or "{}")
        except Exception:
            loc_ob = {}
        try:
            inc_ob = json.loads(ob_item[0] or "{}")
        except Exception:
            inc_ob = {}
        merged_ob = json.dumps(merge_onboarding_records(loc_ob, inc_ob), ensure_ascii=False, sort_keys=True)
        inc_map["onboarding"] = (merged_ob, max(float(ob_item[1]), loc_ts.get("onboarding", 0.0)) + 0.000001)

    # Apply newer live entries
    for k, (val, its) in inc_map.items():
        if k in loc_rows:
            if not is_merge or its > loc_ts.get(k, 0.0):
                conn.execute(
                    "INSERT INTO satz_meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (k, val),
                )
                conn.execute(
                    "INSERT INTO satz_meta_ts (key, updated_at) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET updated_at = excluded.updated_at",
                    (k, float(its)),
                )
        else:
            ldel = loc_tombstones.get(k, 0.0)
            if is_merge and ldel > its and ldel > 0.0:
                continue
            conn.execute(
                "INSERT INTO satz_meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (k, val),
            )
            conn.execute(
                "INSERT INTO satz_meta_ts (key, updated_at) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET updated_at = excluded.updated_at",
                (k, float(its)),
            )

    # Apply incoming tombstones
    if inc_tombstones:
        for k, dts in inc_tombstones.items():
            if dts <= 0.0:
                continue
            if k in loc_rows and (not is_merge or dts > loc_ts.get(k, 0.0)):
                conn.execute("DELETE FROM satz_meta WHERE key = ?", (k,))
            if dts >= loc_tombstones.get(k, 0.0):
                conn.execute(
                    """
                    INSERT INTO satz_sync_tombstones (table_name, row_key, deleted_at)
                    VALUES ('satz_meta', ?, ?)
                    ON CONFLICT(table_name, row_key) DO UPDATE SET
                        deleted_at = MAX(satz_sync_tombstones.deleted_at, excluded.deleted_at)
                    """,
                    (k, float(dts)),
                )


def _merge_planck_knowledge_tables(conn: sqlite3.Connection, snap: dict[str, Any], *, is_merge: bool) -> None:
    """Merges Planck core knowledge tables (`domains`, `personal`, `feedback`, `facts`, `passages`, `edges`, `queries`, `satz_domain_visits`)."""
    # domains (domain PK)
    d_cols = _table_columns(conn, "domains")
    for r in snap.get("domains") or []:
        _upsert_row_dict(conn, "domains", ("domain",), r, d_cols)

    # feedback & edges
    f_cols = _table_columns(conn, "feedback")
    loc_fb_ts = {
        str(r["id"]): float(r["ts"] or 0.0)
        for r in conn.execute("SELECT id, ts FROM feedback").fetchall()
    }
    for r in snap.get("feedback") or []:
        rid = str(r.get("id") or "")
        its = _to_epoch(r.get("ts"))
        if rid and (rid not in loc_fb_ts or its > loc_fb_ts[rid]):
            _upsert_row_dict(conn, "feedback", ("id",), r, f_cols)

    e_cols = _table_columns(conn, "edges")
    loc_edges = {
        (str(r["src"]), str(r["dst"])): float(r["ts"] or 0.0)
        for r in conn.execute("SELECT src, dst, ts FROM edges").fetchall()
    }
    for r in snap.get("edges") or []:
        ek = (str(r.get("src") or ""), str(r.get("dst") or ""))
        its = _to_epoch(r.get("ts"))
        if ek[0] and ek[1] and (ek not in loc_edges or its > loc_edges[ek]):
            _upsert_row_dict(conn, "edges", ("src", "dst"), r, e_cols)

    # satz_domain_visits (take cumulative max)
    for r in snap.get("satz_domain_visits") or []:
        dom = str(r.get("domain") or "")
        if not dom:
            continue
        conn.execute(
            """
            INSERT INTO satz_domain_visits (domain, visits, dwell_seconds, last_visited)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(domain) DO UPDATE SET
                visits = MAX(satz_domain_visits.visits, excluded.visits),
                dwell_seconds = MAX(satz_domain_visits.dwell_seconds, excluded.dwell_seconds),
                last_visited = MAX(satz_domain_visits.last_visited, excluded.last_visited)
            """,
            (dom, int(r.get("visits") or 0), float(r.get("dwell_seconds") or 0.0), float(r.get("last_visited") or 0.0)),
        )

    # facts (natural key avoids INTEGER AUTOINCREMENT id collision across devices)
    fact_cols = [c for c in _table_columns(conn, "facts") if c != "id"]
    if fact_cols:
        loc_facts = {
            (
                str(r["question_norm"] or ""),
                str(r["entity"] or ""),
                str(r["attribute"] or ""),
                str(r["value"] or ""),
                str(r["source_url"] or ""),
            ): (int(r["id"]), float(r["retrieved_at"] or 0.0))
            for r in conn.execute(
                "SELECT id, question_norm, entity, attribute, value, source_url, retrieved_at FROM facts"
            ).fetchall()
        }
        ins_sql = f"INSERT INTO facts ({', '.join(fact_cols)}) VALUES ({', '.join('?' for _ in fact_cols)})"
        for r in snap.get("facts") or []:
            nk = (
                str(r.get("question_norm") or ""),
                str(r.get("entity") or ""),
                str(r.get("attribute") or ""),
                str(r.get("value") or ""),
                str(r.get("source_url") or ""),
            )
            its = _to_epoch(r.get("retrieved_at"))
            if nk not in loc_facts:
                conn.execute(ins_sql, [r.get(c) for c in fact_cols])
            elif its > loc_facts[nk][1]:
                upd_cols = [c for c in fact_cols if c in r]
                set_sql = ", ".join(f'"{c}" = ?' for c in upd_cols)
                conn.execute(
                    f"UPDATE facts SET {set_sql} WHERE id = ?",
                    [*[r[c] for c in upd_cols], loc_facts[nk][0]],
                )

    # passages (natural key `(url, text_norm)` prevents AUTOINCREMENT FTS rowid collision)
    pas_cols = [c for c in _table_columns(conn, "passages") if c != "id"]
    if pas_cols:
        loc_passages = {
            (str(r["url"] or ""), str(r["text_norm"] or "")): (int(r["id"]), float(r["ts"] or 0.0))
            for r in conn.execute("SELECT id, url, text_norm, ts FROM passages").fetchall()
        }
        ins_sql = f"INSERT INTO passages ({', '.join(pas_cols)}) VALUES ({', '.join('?' for _ in pas_cols)})"
        for r in snap.get("passages") or []:
            nk = (str(r.get("url") or ""), str(r.get("text_norm") or ""))
            its = _to_epoch(r.get("ts"))
            if nk not in loc_passages:
                conn.execute(ins_sql, [r.get(c) for c in pas_cols])
            elif is_merge and its > loc_passages[nk][1]:
                upd_cols = [c for c in pas_cols if c in r]
                set_sql = ", ".join(f'"{c}" = ?' for c in upd_cols)
                conn.execute(
                    f"UPDATE passages SET {set_sql} WHERE id = ?",
                    [*[r[c] for c in upd_cols], loc_passages[nk][0]],
                )

    # queries (natural key `(question, entity)`)
    q_cols = [c for c in _table_columns(conn, "queries") if c != "id"]
    if q_cols:
        loc_queries = {
            (str(r["question"] or ""), str(r["entity"] or "")): (int(r["id"]), float(r["ts"] or 0.0))
            for r in conn.execute("SELECT id, question, entity, ts FROM queries").fetchall()
        }
        ins_sql = f"INSERT INTO queries ({', '.join(q_cols)}) VALUES ({', '.join('?' for _ in q_cols)})"
        for r in snap.get("queries") or []:
            nk = (str(r.get("question") or ""), str(r.get("entity") or ""))
            its = _to_epoch(r.get("ts"))
            if nk not in loc_queries:
                conn.execute(ins_sql, [r.get(c) for c in q_cols])
            elif its > loc_queries[nk][1]:
                conn.execute(
                    "UPDATE queries SET ts = ? WHERE id = ?",
                    (its, loc_queries[nk][0]),
                )


def _merge_planck_store_conn(conn: sqlite3.Connection, snap: dict[str, Any], *, is_merge: bool) -> None:
    """Applies or UUID-merges portable `planck_store` setups, trust scores, and knowledge."""
    ensure_planck_sync_triggers(conn)

    # Index incoming & local tombstones by table -> {row_key: deleted_at}
    inc_tb: dict[str, dict[str, float]] = {}
    for item in snap.get("satz_sync_tombstones") or []:
        tname = str(item.get("table_name") or "")
        rk = str(item.get("row_key") or "")
        dts = _to_epoch(item.get("deleted_at"))
        if tname and rk:
            inc_tb.setdefault(tname, {})[rk] = max(dts, inc_tb.get(tname, {}).get(rk, 0.0))

    loc_tb: dict[str, dict[str, float]] = {}
    for row in conn.execute("SELECT table_name, row_key, deleted_at FROM satz_sync_tombstones").fetchall():
        loc_tb.setdefault(str(row["table_name"]), {})[str(row["row_key"])] = float(row["deleted_at"] or 0.0)

    _merge_satz_meta(
        conn,
        snap.get("satz_meta") or [],
        inc_tb.get("satz_meta", {}),
        loc_tb.get("satz_meta", {}),
        is_merge=is_merge,
    )

    _merge_keyed_table(
        conn,
        "personal",
        "domain",
        ("ts",),
        snap.get("personal") or [],
        inc_tb.get("personal", {}),
        loc_tb.get("personal", {}),
        is_merge=is_merge,
    )
    _merge_keyed_table(
        conn,
        "satz_provider_categories",
        "category_id",
        ("updated_at",),
        snap.get("satz_provider_categories") or [],
        inc_tb.get("satz_provider_categories", {}),
        loc_tb.get("satz_provider_categories", {}),
        is_merge=is_merge,
    )
    _merge_keyed_table(
        conn,
        "satz_provider_entries",
        "id",
        ("updated_at", "created_at"),
        snap.get("satz_provider_entries") or [],
        inc_tb.get("satz_provider_entries", {}),
        loc_tb.get("satz_provider_entries", {}),
        is_merge=is_merge,
        nat_key_fn=lambda r: f"{str(r.get('category_id') or '').lower()}::{str(r.get('provider_slug') or '').lower()}",
    )
    _merge_keyed_table(
        conn,
        "satz_provider_suggestions",
        "suggestion_id",
        ("updated_at",),
        snap.get("satz_provider_suggestions") or [],
        inc_tb.get("satz_provider_suggestions", {}),
        loc_tb.get("satz_provider_suggestions", {}),
        is_merge=is_merge,
    )
    _merge_keyed_table(
        conn,
        "satz_news_topics",
        "topic_id",
        ("updated_at", "created_at"),
        snap.get("satz_news_topics") or [],
        inc_tb.get("satz_news_topics", {}),
        loc_tb.get("satz_news_topics", {}),
        is_merge=is_merge,
        nat_key_fn=lambda r: str(r.get("name") or "").strip().lower(),
    )

    def _sanitize_feed_row(row: dict[str, Any], existing: dict[str, Any] | None = None) -> dict[str, Any]:
        out = dict(row)
        if existing is not None:
            # Preserve local device polling cursors while updating feed config
            for col in ("etag", "last_modified", "last_fetched_at", "last_synced_at", "sync_status", "error_count", "backoff_until"):
                if col in existing:
                    out[col] = existing[col]
        else:
            out["etag"] = None
            out["last_modified"] = None
            out["last_fetched_at"] = 0.0
            out["last_synced_at"] = 0.0
            out["sync_status"] = "pending"
            out["error_count"] = 0
            out["backoff_until"] = 0.0
        return out

    _merge_keyed_table(
        conn,
        "satz_news_feeds",
        "feed_id",
        ("updated_at",),
        snap.get("satz_news_feeds") or [],
        inc_tb.get("satz_news_feeds", {}),
        loc_tb.get("satz_news_feeds", {}),
        is_merge=is_merge,
        nat_key_fn=lambda r: str(r.get("feed_url") or "").strip().lower(),
        sanitize_insert_fn=_sanitize_feed_row,
    )
    _merge_keyed_table(
        conn,
        "satz_news_followed_stories",
        "story_id",
        ("updated_at", "created_at"),
        snap.get("satz_news_followed_stories") or [],
        inc_tb.get("satz_news_followed_stories", {}),
        loc_tb.get("satz_news_followed_stories", {}),
        is_merge=is_merge,
    )

    # Followed story updates (composite PK story_id, article_id)
    upd_cols = _table_columns(conn, "satz_news_followed_story_updates")
    if upd_cols:
        loc_upd = {
            (str(r["story_id"]), str(r["article_id"])): float(r["added_at"] or 0.0)
            for r in conn.execute("SELECT story_id, article_id, added_at FROM satz_news_followed_story_updates").fetchall()
        }
        for r in snap.get("satz_news_followed_story_updates") or []:
            k = (str(r.get("story_id") or ""), str(r.get("article_id") or ""))
            its = _to_epoch(r.get("added_at"))
            if k[0] and k[1] and (k not in loc_upd or its > loc_upd[k]):
                _upsert_row_dict(conn, "satz_news_followed_story_updates", ("story_id", "article_id"), r, upd_cols)

    def _sanitize_bookmark(row: dict[str, Any], existing: dict[str, Any] | None = None) -> dict[str, Any]:
        out = dict(row)
        if existing is None:
            # New machine hasn't cached page body yet; prompt re-index cleanly
            out["last_indexed_at"] = 0.0
            out["text_chars"] = 0
            out["status"] = "pending"
        return out

    _merge_keyed_table(
        conn,
        "satz_bookmarks",
        "bookmark_id",
        ("changed_at", "last_indexed_at"),
        snap.get("satz_bookmarks") or [],
        inc_tb.get("satz_bookmarks", {}),
        loc_tb.get("satz_bookmarks", {}),
        is_merge=is_merge,
        nat_key_fn=lambda r: str(r.get("url") or "").strip(),
        sanitize_insert_fn=_sanitize_bookmark,
    )
    _merge_keyed_table(
        conn,
        "satz_watches",
        "watch_id",
        ("changed_at", "last_checked_at", "created_at"),
        snap.get("satz_watches") or [],
        inc_tb.get("satz_watches", {}),
        loc_tb.get("satz_watches", {}),
        is_merge=is_merge,
    )

    # watches (INTEGER id PK; match naturally by question)
    w_cols = [c for c in _table_columns(conn, "watches") if c != "id"]
    if w_cols:
        loc_watches = {
            str(r["question"] or ""): (int(r["id"]), max(_to_epoch(r["last_checked"]), _to_epoch(r["created"])))
            for r in conn.execute("SELECT id, question, last_checked, created FROM watches").fetchall()
        }
        ins_w_sql = f"INSERT INTO watches ({', '.join(w_cols)}) VALUES ({', '.join('?' for _ in w_cols)})"
        for r in snap.get("watches") or []:
            qk = str(r.get("question") or "")
            its = max(_to_epoch(r.get("last_checked")), _to_epoch(r.get("created")))
            if qk and qk not in loc_watches:
                conn.execute(ins_w_sql, [r.get(c) for c in w_cols])
            elif qk and its > loc_watches[qk][1]:
                upd_cols = [c for c in w_cols if c in r]
                set_sql = ", ".join(f'"{c}" = ?' for c in upd_cols)
                conn.execute(
                    f"UPDATE watches SET {set_sql} WHERE id = ?",
                    [*[r[c] for c in upd_cols], loc_watches[qk][0]],
                )

    # domain recipes (composite PK domain, control_key)
    rec_cols = _table_columns(conn, "satz_domain_recipes")
    if rec_cols:
        loc_rec = {
            (str(r["domain"]), str(r["control_key"])): float(r["last_success_at"] or 0.0)
            for r in conn.execute("SELECT domain, control_key, last_success_at FROM satz_domain_recipes").fetchall()
        }
        for r in snap.get("satz_domain_recipes") or []:
            rk = (str(r.get("domain") or ""), str(r.get("control_key") or ""))
            its = _to_epoch(r.get("last_success_at"))
            if rk[0] and rk[1] and (rk not in loc_rec or its > loc_rec[rk]):
                _upsert_row_dict(conn, "satz_domain_recipes", ("domain", "control_key"), r, rec_cols)

    _merge_keyed_table(
        conn,
        "satz_skill_proposals",
        "proposal_id",
        ("updated_at", "created_at"),
        snap.get("satz_skill_proposals") or [],
        inc_tb.get("satz_skill_proposals", {}),
        loc_tb.get("satz_skill_proposals", {}),
        is_merge=is_merge,
        nat_key_fn=lambda r: str(r.get("pattern_key") or ""),
    )

    _merge_planck_knowledge_tables(conn, snap, is_merge=is_merge)
    _merge_upm_and_behavior_tables(conn, snap, is_merge=is_merge)
    _merge_history_tables(conn, snap)
    conn.commit()


def _merge_history_tables(conn: sqlite3.Connection, snap: dict[str, Any]) -> None:
    """v1.md §2.8: union by url_norm / (url_norm, ts) / (query_norm, route); frecency recomputed."""
    if not any(snap.get(t) for t in ("hist_urls", "hist_visits", "hist_queries", "hist_closed_tabs")):
        return
    from satz_history import merge_history_snapshot

    merge_history_snapshot(conn, snap)


def _merge_upm_and_behavior_tables(conn: sqlite3.Connection, snap: dict[str, Any], *, is_merge: bool) -> None:
    """Merges satz_behavior_events, satz_harness_signals, upm_* tables, and upm_agenda across devices."""
    from satz_profile_model import ensure_profile_model_tables
    from satz_skills import ensure_skills_tables_on_conn

    ensure_skills_tables_on_conn(conn)
    ensure_profile_model_tables(conn)

    # 1. satz_behavior_events (append deduplicated by natural key)
    ev_cols = [c for c in _table_columns(conn, "satz_behavior_events") if c != "id"]
    inc_evs = snap.get("satz_behavior_events") or []
    if ev_cols and inc_evs:
        seen_ev = {
            (
                str(r["profile_id"] or ""),
                str(r["event_type"] or ""),
                str(r["domain"] or ""),
                str(r["subject_key"] or ""),
                round(float(r["ts"] or 0.0), 3),
            )
            for r in conn.execute(
                "SELECT profile_id, event_type, domain, COALESCE(subject_key, '') AS subject_key, ts FROM satz_behavior_events"
            ).fetchall()
        }
        ins_ev = f"INSERT INTO satz_behavior_events ({', '.join(ev_cols)}) VALUES ({', '.join('?' for _ in ev_cols)})"
        for r in inc_evs:
            nk = (
                str(r.get("profile_id") or ""),
                str(r.get("event_type") or ""),
                str(r.get("domain") or ""),
                str(r.get("subject_key") or ""),
                round(float(r.get("ts") or 0.0), 3),
            )
            if nk in seen_ev:
                continue
            seen_ev.add(nk)
            conn.execute(ins_ev, [r.get(c) for c in ev_cols])

    # 2. satz_harness_signals (append deduplicated by natural key)
    sig_cols = [c for c in _table_columns(conn, "satz_harness_signals") if c != "id"]
    inc_sigs = snap.get("satz_harness_signals") or []
    if sig_cols and inc_sigs:
        seen_sig = {
            (str(r["query_type"] or ""), str(r["model_id"] or ""), round(float(r["created_at"] or 0.0), 3))
            for r in conn.execute("SELECT query_type, model_id, created_at FROM satz_harness_signals").fetchall()
        }
        ins_sig = f"INSERT INTO satz_harness_signals ({', '.join(sig_cols)}) VALUES ({', '.join('?' for _ in sig_cols)})"
        for r in inc_sigs:
            nk = (str(r.get("query_type") or ""), str(r.get("model_id") or ""), round(float(r.get("created_at") or 0.0), 3))
            if nk in seen_sig:
                continue
            seen_sig.add(nk)
            conn.execute(ins_sig, [r.get(c) for c in sig_cols])

    # 3. upm_interests (merge = combine evidence, add scores smoothly, max last_seen, min first_seen)
    inc_ints = snap.get("upm_interests") or []
    if inc_ints:
        loc_ints = {str(r["key"]): dict(r) for r in conn.execute("SELECT * FROM upm_interests").fetchall()}
        for raw_r in inc_ints:
            row = dict(raw_r)
            ikey = str(row.get("key") or "")
            if not ikey:
                continue
            emb_b64 = row.pop("emb_i8_b64", None)
            emb_blob = None
            if isinstance(emb_b64, str) and emb_b64:
                try:
                    emb_blob = base64.b64decode(emb_b64.encode("ascii"))
                except Exception:
                    emb_blob = None
            if ikey not in loc_ints:
                conn.execute(
                    """
                    INSERT INTO upm_interests (key, label, kind, short, long, session, evidence_json, first_seen, last_seen, emb_i8, status, sensitive)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ikey,
                        str(row.get("label") or ikey),
                        str(row.get("kind") or "topic"),
                        float(row.get("short") or 0.0),
                        float(row.get("long") or 0.0),
                        float(row.get("session") or 0.0),
                        str(row.get("evidence_json") or "{}"),
                        float(row.get("first_seen") or 0.0),
                        float(row.get("last_seen") or 0.0),
                        emb_blob,
                        str(row.get("status") or "active"),
                        int(row.get("sensitive") or 0),
                    ),
                )
            elif is_merge:
                loc = loc_ints[ikey]
                try:
                    lev = json.loads(str(loc.get("evidence_json") or "{}"))
                except Exception:
                    lev = {}
                try:
                    iev = json.loads(str(row.get("evidence_json") or "{}"))
                except Exception:
                    iev = {}
                merged_days = sorted({*(lev.get("days") or []), *(iev.get("days") or [])})[-45:]
                ev_cnt = max(int(lev.get("event_count") or 0), int(iev.get("event_count") or 0))
                if len(merged_days) > len(lev.get("days") or []):
                    ev_cnt = int(lev.get("event_count") or 0) + int(iev.get("event_count") or 0)
                has_exp = bool(lev.get("has_explicit") or iev.get("has_explicit"))
                merged_snips = list(dict.fromkeys([*(lev.get("snippets") or []), *(iev.get("snippets") or [])]))[-2:]
                merged_ev = {
                    **lev,
                    "days": merged_days,
                    "event_count": ev_cnt,
                    "has_explicit": has_exp,
                    "last_positive_ts": max(float(lev.get("last_positive_ts") or 0.0), float(iev.get("last_positive_ts") or 0.0)),
                    "snippets": merged_snips,
                }
                new_short = float(loc.get("short") or 0.0) + float(row.get("short") or 0.0)
                new_long = float(loc.get("long") or 0.0) + float(row.get("long") or 0.0)
                new_sess = max(float(loc.get("session") or 0.0), float(row.get("session") or 0.0))
                new_first = min(float(loc.get("first_seen") or 1e18), float(row.get("first_seen") or 1e18))
                if new_first > 1e17:
                    new_first = time.time()
                new_last = max(float(loc.get("last_seen") or 0.0), float(row.get("last_seen") or 0.0))
                new_status = "active" if (has_exp or (len(merged_days) >= 2 and ev_cnt >= 2)) else str(loc.get("status") or "candidate")
                new_sens = 1 if (int(loc.get("sensitive") or 0) or int(row.get("sensitive") or 0)) else 0
                conn.execute(
                    """
                    UPDATE upm_interests
                    SET short = ?, long = ?, session = ?, evidence_json = ?,
                        first_seen = ?, last_seen = ?, emb_i8 = COALESCE(emb_i8, ?), status = ?, sensitive = ?
                    WHERE key = ?
                    """,
                    (
                        round(new_short, 5),
                        round(new_long, 5),
                        round(new_sess, 5),
                        json.dumps(merged_ev, ensure_ascii=False)[:2400],
                        new_first,
                        new_last,
                        emb_blob,
                        new_status,
                        new_sens,
                        ikey,
                    ),
                )

    # 4. upm_contexts, upm_agenda, upm_feed_feedback, upm_ranker_weights (when table exists)
    for tname, pk, ts_c in (
        ("upm_contexts", "context_id", "updated_at"),
        ("upm_agenda", "id", "updated_at"),
        ("upm_feed_feedback", "item_id", "updated_at"),
        ("upm_ranker_weights", "feature_key", "updated_at"),
    ):
        inc_rows = snap.get(tname) or []
        if not inc_rows or not _table_exists(conn, tname):
            continue
        tcols = _table_columns(conn, tname)
        loc_map = {
            str(r[pk]): float(r[ts_c] or 0.0)
            for r in conn.execute(f'SELECT "{pk}", "{ts_c}" FROM "{tname}"').fetchall()
        }
        for r in inc_rows:
            kval = str(r.get(pk) or "")
            its = float(r.get(ts_c) or 0.0)
            if kval and (kval not in loc_map or its > loc_map[kval]):
                _upsert_row_dict(conn, tname, (pk,), r, tcols)

    # 5. upm_snapshot (merge latest up to 10 revisions)
    inc_snaps = snap.get("upm_snapshot") or []
    if inc_snaps:
        existing_built = {
            round(float(r[0] or 0.0), 3)
            for r in conn.execute("SELECT built_at FROM upm_snapshot").fetchall()
        }
        for s in inc_snaps:
            bt = round(float(s.get("built_at") or 0.0), 3)
            js = str(s.get("json") or "")
            if js and bt not in existing_built:
                conn.execute("INSERT INTO upm_snapshot (built_at, json) VALUES (?, ?)", (bt, js))
        conn.execute(
            "DELETE FROM upm_snapshot WHERE revision NOT IN (SELECT revision FROM upm_snapshot ORDER BY built_at DESC LIMIT 10)"
        )


def _collect_mail_snapshot(conn: sqlite3.Connection, mail_model_dir: Path) -> tuple[dict[str, Any], float]:
    max_ts = 0.0
    ts_map: dict[str, float] = {}
    if _table_exists(conn, "mail_settings_ts"):
        ts_map = {
            str(r["key"]): float(r["updated_at"] or 0.0)
            for r in conn.execute("SELECT key, updated_at FROM mail_settings_ts").fetchall()
        }
    settings_rows: list[dict[str, Any]] = []
    if _table_exists(conn, "mail_settings"):
        for r in conn.execute("SELECT key, value FROM mail_settings").fetchall():
            k = str(r["key"])
            uts = float(ts_map.get(k, 0.0))
            max_ts = max(max_ts, uts)
            settings_rows.append({"key": k, "value": str(r["value"]), "updated_at": uts})

    accounts_rows = _fetch_table_dicts(conn, "accounts")
    for ac in accounts_rows:
        max_ts = max(max_ts, _to_epoch(ac.get("updated_at")))

    contacts_rows = _fetch_table_dicts(conn, "contacts")
    for ct in contacts_rows:
        max_ts = max(
            max_ts,
            _to_epoch(ct.get("updated_at")),
            _to_epoch(ct.get("last_sent_at")),
            _to_epoch(ct.get("last_received_at")),
            _to_epoch(ct.get("first_seen_at")),
        )
    contact_email_rows = _fetch_table_dicts(conn, "contact_emails")
    for ce in contact_email_rows:
        max_ts = max(
            max_ts,
            _to_epoch(ce.get("last_used_at")),
            _to_epoch(ce.get("bounced_at")),
            _to_epoch(ce.get("created_at")),
        )
    contact_alias_rows = _fetch_table_dicts(conn, "contact_aliases")
    for ca in contact_alias_rows:
        max_ts = max(max_ts, _to_epoch(ca.get("created_at")))

    tombstones = _fetch_table_dicts(conn, "mail_sync_tombstones")
    for tb in tombstones:
        max_ts = max(max_ts, _to_epoch(tb.get("deleted_at")))

    model_files = _read_dir_files(mail_model_dir)
    for mf in model_files.values():
        max_ts = max(max_ts, float(mf.get("mtime") or 0.0))

    return {
        "mail_settings": settings_rows,
        "accounts": accounts_rows,
        "contacts": contacts_rows,
        "contact_emails": contact_email_rows,
        "contact_aliases": contact_alias_rows,
        "tombstones": tombstones,
        "mail_model_files": model_files,
    }, max_ts


def _merge_mail_snapshot(
    conn: sqlite3.Connection,
    mail_model_dir: Path,
    snap: dict[str, Any],
    *,
    is_merge: bool,
) -> None:
    if not snap:
        return
    inc_tb: dict[str, dict[str, float]] = {}
    for item in snap.get("tombstones") or []:
        tname = str(item.get("table_name") or "")
        rk = str(item.get("row_key") or "")
        dts = _to_epoch(item.get("deleted_at"))
        if tname and rk:
            inc_tb.setdefault(tname, {})[rk] = max(dts, inc_tb.get(tname, {}).get(rk, 0.0))

    loc_tb: dict[str, dict[str, float]] = {}
    if _table_exists(conn, "mail_sync_tombstones"):
        for r in conn.execute("SELECT table_name, row_key, deleted_at FROM mail_sync_tombstones").fetchall():
            loc_tb.setdefault(str(r["table_name"]), {})[str(r["row_key"])] = float(r["deleted_at"] or 0.0)

    # mail_settings
    if _table_exists(conn, "mail_settings"):
        loc_rows = {
            str(r["key"]): str(r["value"])
            for r in conn.execute("SELECT key, value FROM mail_settings").fetchall()
        }
        loc_ts = (
            {
                str(r["key"]): float(r["updated_at"] or 0.0)
                for r in conn.execute("SELECT key, updated_at FROM mail_settings_ts").fetchall()
            }
            if _table_exists(conn, "mail_settings_ts")
            else {}
        )
        for item in snap.get("mail_settings") or []:
            k = str(item.get("key") or "")
            if not k:
                continue
            val = str(item.get("value") or "")
            its = float(item.get("updated_at") or 0.0)
            if k in loc_rows:
                if not is_merge or its > loc_ts.get(k, 0.0):
                    conn.execute(
                        "INSERT INTO mail_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (k, val),
                    )
                    if _table_exists(conn, "mail_settings_ts"):
                        conn.execute(
                            "INSERT INTO mail_settings_ts (key, updated_at) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET updated_at = excluded.updated_at",
                            (k, float(its)),
                        )
            else:
                ldel = loc_tb.get("mail_settings", {}).get(k, 0.0)
                if is_merge and ldel > its and ldel > 0.0:
                    continue
                conn.execute(
                    "INSERT INTO mail_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (k, val),
                )
                if _table_exists(conn, "mail_settings_ts"):
                    conn.execute(
                        "INSERT INTO mail_settings_ts (key, updated_at) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET updated_at = excluded.updated_at",
                        (k, float(its)),
                    )
        for k, dts in inc_tb.get("mail_settings", {}).items():
            if dts > 0.0 and k in loc_rows and (not is_merge or dts > loc_ts.get(k, 0.0)):
                conn.execute("DELETE FROM mail_settings WHERE key = ?", (k,))

    # accounts
    acc_cols = _table_columns(conn, "accounts")
    if acc_cols:
        loc_accts = {str(r["id"]): r for r in _fetch_table_dicts(conn, "accounts")}
        by_email = {str(r.get("email") or "").strip().lower(): aid for aid, r in loc_accts.items() if r.get("email")}
        inc_accts = snap.get("accounts") or []
        msg_counts: dict[str, int] = {}
        if _table_exists(conn, "messages"):
            for r in conn.execute("SELECT account_id, COUNT(*) AS c FROM messages GROUP BY account_id").fetchall():
                msg_counts[str(r["account_id"])] = int(r["c"] or 0)

        for raw_ac in inc_accts:
            ac = dict(raw_ac)
            aid = str(ac.get("id") or "")
            if not aid:
                continue
            its = _to_epoch(ac.get("updated_at"))
            em_key = str(ac.get("email") or "").strip().lower()
            matched_id = aid if aid in loc_accts else by_email.get(em_key, "")
            if not matched_id:
                ldel = loc_tb.get("accounts", {}).get(aid, 0.0)
                if is_merge and ldel > its and ldel > 0.0:
                    continue
                # Fresh install on destination: reset last_sync_at so full inbox syncs automatically
                ac["last_sync_at"] = 0.0
                ac["last_error"] = ""
                _upsert_row_dict(conn, "accounts", ("id",), ac, acc_cols)
            else:
                loc_ac = loc_accts[matched_id]
                lts = _to_epoch(loc_ac.get("updated_at"))
                if its > lts:
                    ac["id"] = matched_id
                    if msg_counts.get(matched_id, 0) > 0:
                        ac["last_sync_at"] = loc_ac.get("last_sync_at", 0.0)
                        ac["last_error"] = loc_ac.get("last_error", "")
                    else:
                        ac["last_sync_at"] = 0.0
                        ac["last_error"] = ""
                    _upsert_row_dict(conn, "accounts", ("id",), ac, acc_cols)

        if is_merge:
            for del_id, dts in inc_tb.get("accounts", {}).items():
                loc_ac = loc_accts.get(del_id)
                if loc_ac and dts > _to_epoch(loc_ac.get("updated_at")):
                    conn.execute("DELETE FROM accounts WHERE id = ?", (del_id,))

    # contacts + contact_emails + contact_aliases (with tombstone sync & email dedupe)
    from satz_contacts import ContactsManager

    ContactsManager.ensure_schema(conn)
    ct_cols = _table_columns(conn, "contacts")
    ce_cols = _table_columns(conn, "contact_emails")
    ca_cols = _table_columns(conn, "contact_aliases")
    if ct_cols:
        loc_contacts = {str(r["id"]): dict(r) for r in _fetch_table_dicts(conn, "contacts")}
        loc_emails_all = [dict(r) for r in _fetch_table_dicts(conn, "contact_emails")]
        loc_emails_by_addr = {
            str(r.get("email") or "").strip().lower(): r
            for r in loc_emails_all
            if str(r.get("email") or "").strip()
        }
        loc_aliases = {
            (str(r.get("contact_id") or ""), str(r.get("alias_norm") or "").strip().lower()): dict(r)
            for r in _fetch_table_dicts(conn, "contact_aliases")
        }

        inc_emails_by_cid: dict[str, list[str]] = {}
        for raw_ce in snap.get("contact_emails") or []:
            em_k = str(raw_ce.get("email") or "").strip().lower()
            cid_k = str(raw_ce.get("contact_id") or "")
            if em_k and cid_k:
                inc_emails_by_cid.setdefault(cid_k, []).append(em_k)

        cid_remap: dict[str, str] = {}
        for raw_ct in snap.get("contacts") or []:
            ct = dict(raw_ct)
            orig_cid = str(ct.get("id") or "")
            if not orig_cid:
                continue
            its = _to_epoch(ct.get("updated_at"))
            if is_merge:
                ldel = loc_tb.get("contacts", {}).get(orig_cid, 0.0)
                if ldel > its and ldel > 0.0:
                    continue

            target_cid = orig_cid
            if orig_cid not in loc_contacts:
                for em_k in inc_emails_by_cid.get(orig_cid, []):
                    matched_ce = loc_emails_by_addr.get(em_k)
                    if matched_ce and str(matched_ce.get("contact_id") or "") in loc_contacts:
                        target_cid = str(matched_ce["contact_id"])
                        break
            if is_merge:
                ldel_target = loc_tb.get("contacts", {}).get(target_cid, 0.0)
                if ldel_target > its and ldel_target > 0.0:
                    continue

            cid_remap[orig_cid] = target_cid
            if target_cid not in loc_contacts:
                ct["id"] = target_cid
                _upsert_row_dict(conn, "contacts", ("id",), ct, ct_cols)
                loc_contacts[target_cid] = ct
            else:
                loc_ct = loc_contacts[target_cid]
                lts = _to_epoch(loc_ct.get("updated_at"))
                merged_ct = dict(ct) if (not is_merge or its > lts) else dict(loc_ct)
                merged_ct["id"] = target_cid
                merged_ct["sent_count"] = max(int(loc_ct.get("sent_count") or 0), int(ct.get("sent_count") or 0))
                merged_ct["received_count"] = max(int(loc_ct.get("received_count") or 0), int(ct.get("received_count") or 0))
                merged_ct["last_sent_at"] = max(_to_epoch(loc_ct.get("last_sent_at")), _to_epoch(ct.get("last_sent_at")))
                merged_ct["last_received_at"] = max(_to_epoch(loc_ct.get("last_received_at")), _to_epoch(ct.get("last_received_at")))
                fs_vals = [v for v in (_to_epoch(loc_ct.get("first_seen_at")), _to_epoch(ct.get("first_seen_at"))) if v > 0.0]
                merged_ct["first_seen_at"] = min(fs_vals) if fs_vals else 0.0
                merged_ct["updated_at"] = max(lts, its)
                _upsert_row_dict(conn, "contacts", ("id",), merged_ct, ct_cols)
                loc_contacts[target_cid] = merged_ct

        for raw_ce in snap.get("contact_emails") or []:
            ce = dict(raw_ce)
            em_k = str(ce.get("email") or "").strip().lower()
            orig_cid = str(ce.get("contact_id") or "")
            target_cid = cid_remap.get(orig_cid, orig_cid)
            if not em_k or target_cid not in loc_contacts:
                continue
            ce_ts = max(_to_epoch(ce.get("last_used_at")), _to_epoch(ce.get("created_at")))
            if is_merge:
                ldel_em = loc_tb.get("contact_emails", {}).get(em_k, 0.0)
                if ldel_em > ce_ts and ldel_em > 0.0:
                    continue
            if em_k in loc_emails_by_addr:
                loc_ce = loc_emails_by_addr[em_k]
                loc_ce_ts = max(_to_epoch(loc_ce.get("last_used_at")), _to_epoch(loc_ce.get("created_at")))
                merged_ce = dict(ce) if (not is_merge or ce_ts > loc_ce_ts) else dict(loc_ce)
                merged_ce["id"] = loc_ce["id"]
                merged_ce["contact_id"] = target_cid if (not is_merge or ce_ts > loc_ce_ts) else loc_ce["contact_id"]
                merged_ce["email"] = em_k
                merged_ce["sent_count"] = max(int(loc_ce.get("sent_count") or 0), int(ce.get("sent_count") or 0))
                merged_ce["received_count"] = max(int(loc_ce.get("received_count") or 0), int(ce.get("received_count") or 0))
                merged_ce["last_used_at"] = max(_to_epoch(loc_ce.get("last_used_at")), _to_epoch(ce.get("last_used_at")))
                merged_ce["bounced_at"] = max(_to_epoch(loc_ce.get("bounced_at")), _to_epoch(ce.get("bounced_at")))
                _upsert_row_dict(conn, "contact_emails", ("id",), merged_ce, ce_cols)
                loc_emails_by_addr[em_k] = merged_ce
            else:
                ce["email"] = em_k
                ce["contact_id"] = target_cid
                _upsert_row_dict(conn, "contact_emails", ("id",), ce, ce_cols)
                loc_emails_by_addr[em_k] = ce

        for raw_ca in snap.get("contact_aliases") or []:
            ca = dict(raw_ca)
            orig_cid = str(ca.get("contact_id") or "")
            target_cid = cid_remap.get(orig_cid, orig_cid)
            alias_norm = str(ca.get("alias_norm") or "").strip().lower()
            if not alias_norm or target_cid not in loc_contacts:
                continue
            ca_ts = _to_epoch(ca.get("created_at"))
            if is_merge:
                ldel_ca = max(
                    loc_tb.get("contact_aliases", {}).get(f"{target_cid}|{alias_norm}", 0.0),
                    loc_tb.get("contact_aliases", {}).get(f"{orig_cid}|{alias_norm}", 0.0),
                )
                if ldel_ca > ca_ts and ldel_ca > 0.0:
                    continue
            if (target_cid, alias_norm) not in loc_aliases:
                ca["contact_id"] = target_cid
                ca["alias_norm"] = alias_norm
                _upsert_row_dict(conn, "contact_aliases", ("id",), ca, ca_cols)
                loc_aliases[(target_cid, alias_norm)] = ca

        if is_merge:
            for del_id, dts in inc_tb.get("contacts", {}).items():
                cid_cand = cid_remap.get(del_id, del_id)
                for chk_id in dict.fromkeys((del_id, cid_cand)):
                    loc_ct = loc_contacts.get(chk_id)
                    if loc_ct and dts > _to_epoch(loc_ct.get("updated_at")):
                        conn.execute("DELETE FROM contacts WHERE id = ?", (chk_id,))
                        loc_contacts.pop(chk_id, None)
                conn.execute(
                    "INSERT INTO mail_sync_tombstones (table_name, row_key, deleted_at) VALUES ('contacts', ?, ?) "
                    "ON CONFLICT(table_name, row_key) DO UPDATE SET deleted_at = MAX(mail_sync_tombstones.deleted_at, excluded.deleted_at)",
                    (del_id, float(dts)),
                )
            for del_em, dts in inc_tb.get("contact_emails", {}).items():
                norm_em = del_em.strip().lower()
                loc_ce = loc_emails_by_addr.get(norm_em)
                if loc_ce and dts > max(_to_epoch(loc_ce.get("last_used_at")), _to_epoch(loc_ce.get("created_at"))):
                    conn.execute("DELETE FROM contact_emails WHERE LOWER(email) = ?", (norm_em,))
                    loc_emails_by_addr.pop(norm_em, None)
                conn.execute(
                    "INSERT INTO mail_sync_tombstones (table_name, row_key, deleted_at) VALUES ('contact_emails', ?, ?) "
                    "ON CONFLICT(table_name, row_key) DO UPDATE SET deleted_at = MAX(mail_sync_tombstones.deleted_at, excluded.deleted_at)",
                    (norm_em, float(dts)),
                )
            for del_key, dts in inc_tb.get("contact_aliases", {}).items():
                if "|" in del_key:
                    dcid, dalias = del_key.split("|", 1)
                    for chk_cid in dict.fromkeys((dcid, cid_remap.get(dcid, dcid))):
                        loc_ca = loc_aliases.get((chk_cid, dalias))
                        if loc_ca and dts > _to_epoch(loc_ca.get("created_at")):
                            conn.execute(
                                "DELETE FROM contact_aliases WHERE contact_id = ? AND alias_norm = ?",
                                (chk_cid, dalias),
                            )
                            loc_aliases.pop((chk_cid, dalias), None)
                conn.execute(
                    "INSERT INTO mail_sync_tombstones (table_name, row_key, deleted_at) VALUES ('contact_aliases', ?, ?) "
                    "ON CONFLICT(table_name, row_key) DO UPDATE SET deleted_at = MAX(mail_sync_tombstones.deleted_at, excluded.deleted_at)",
                    (del_key, float(dts)),
                )

        ContactsManager.rebuild_fts(conn)

    conn.commit()

    # mail_model files
    model_files = snap.get("mail_model_files") or {}
    if model_files:
        mail_model_dir.mkdir(parents=True, exist_ok=True)
        model_root = mail_model_dir.resolve()
        for rel, meta in model_files.items():
            resolved_mod = _safe_bundle_rel_dest(model_root, rel)
            if resolved_mod is None:
                continue
            _rel_posix, dest = resolved_mod
            inc_mtime = float(meta.get("mtime") or 0.0)
            if dest.exists() and is_merge:
                try:
                    if dest.stat().st_mtime >= inc_mtime and inc_mtime > 0.0:
                        continue
                except OSError:
                    pass
            try:
                raw_bytes = base64.b64decode(meta.get("b64") or "")
                dest.parent.mkdir(parents=True, exist_ok=True)
                atomic_write_bytes(dest, raw_bytes, private=False)
                if inc_mtime > 0.0:
                    os.utime(dest, (inc_mtime, inc_mtime))
            except Exception:
                continue


def _collect_drives_snapshot(conn: sqlite3.Connection) -> tuple[dict[str, Any], float]:
    max_ts = 0.0
    rows = _fetch_table_dicts(conn, "drive_sync_state")
    for r in rows:
        max_ts = max(max_ts, _to_epoch(r.get("updated_at")))
    tombstones = _fetch_table_dicts(conn, "drive_sync_tombstones")
    for tb in tombstones:
        max_ts = max(max_ts, _to_epoch(tb.get("deleted_at")))
    return {"drive_sync_state": rows, "tombstones": tombstones}, max_ts


def _merge_drives_snapshot(conn: sqlite3.Connection, snap: dict[str, Any], *, is_merge: bool) -> None:
    if not snap or not _table_exists(conn, "drive_sync_state"):
        return
    cols = _table_columns(conn, "drive_sync_state")
    loc_rows = {str(r["provider"]): r for r in _fetch_table_dicts(conn, "drive_sync_state")}
    inc_tb = {
        str(item.get("row_key") or ""): _to_epoch(item.get("deleted_at"))
        for item in (snap.get("tombstones") or [])
        if str(item.get("table_name") or "") == "drive_sync_state"
    }
    loc_tb = (
        {
            str(r["row_key"]): float(r["deleted_at"] or 0.0)
            for r in conn.execute("SELECT row_key, deleted_at FROM drive_sync_tombstones WHERE table_name = 'drive_sync_state'").fetchall()
        }
        if _table_exists(conn, "drive_sync_tombstones")
        else {}
    )
    item_counts: dict[str, int] = {}
    if _table_exists(conn, "drive_items"):
        for r in conn.execute("SELECT provider, COUNT(*) AS c FROM drive_items GROUP BY provider").fetchall():
            item_counts[str(r["provider"])] = int(r["c"] or 0)

    for raw_r in snap.get("drive_sync_state") or []:
        r = dict(raw_r)
        prov = str(r.get("provider") or "")
        if not prov:
            continue
        its = _to_epoch(r.get("updated_at"))
        loc_r = loc_rows.get(prov)
        if loc_r is None:
            ldel = loc_tb.get(prov, 0.0)
            if is_merge and ldel > its and ldel > 0.0:
                continue
            r["delta_token"] = ""
            r["last_synced_at"] = 0.0
            r["total_files"] = 0
            r["indexed_docs"] = 0
            r["status"] = "idle"
            r["last_error"] = ""
            _upsert_row_dict(conn, "drive_sync_state", ("provider",), r, cols)
        else:
            lts = _to_epoch(loc_r.get("updated_at"))
            if its > lts:
                if item_counts.get(prov, 0) > 0:
                    for col in ("delta_token", "last_synced_at", "total_files", "indexed_docs", "status", "last_error"):
                        r[col] = loc_r.get(col, r.get(col))
                else:
                    r["delta_token"] = ""
                    r["last_synced_at"] = 0.0
                    r["total_files"] = 0
                    r["indexed_docs"] = 0
                    r["status"] = "idle"
                    r["last_error"] = ""
                _upsert_row_dict(conn, "drive_sync_state", ("provider",), r, cols)

    if is_merge:
        for del_prov, dts in inc_tb.items():
            loc_r = loc_rows.get(del_prov)
            if loc_r and dts > _to_epoch(loc_r.get("updated_at")):
                conn.execute("DELETE FROM drive_sync_state WHERE provider = ?", (del_prov,))
    conn.commit()


def _store_brain_for(brain_dir: Path) -> Any:
    """A store-backed SatzBrain when this brain dir already has a graph store (v0.48 M2), else None."""
    try:
        from satz_brain import SatzBrain
        from satz_brain_store import DB_FILENAME
    except Exception:
        return None
    if not (brain_dir / DB_FILENAME).exists():
        return None
    try:
        sb = SatzBrain(brain_dir, locked=False, backend="store")
    except Exception:
        return None
    return sb if sb.is_store_backend else None


def _brain_export_excluded(rel: str) -> bool:
    """True for Brain dir entries that never go into a bundle (live store files, backups, migration state, lock)."""
    parts = str(rel or "").split("/")
    leaf = parts[-1]
    return (
        any(p.startswith(BRAIN_BACKUP_PREFIX) for p in parts[:-1])
        or leaf in (BRAIN_STATE_FILE, BRAIN_LOCK_FILE)
        or leaf.startswith(BRAIN_DB_PREFIX)
        or leaf.startswith(BRAIN_IMPORT_TMP_PREFIX)
    )


def _snapshot_brain_graph(brain_dir: Path) -> tuple[dict[str, Any] | None, str]:
    """Consistent, vector-free snapshot of the open graph store as a bundle member; (member, status).

    Status is `included`, or `skipped_too_large` when the snapshot exceeds BRAIN_GRAPH_MAX_BYTES (the registry.yaml
    and `.md` mirrors still carry the entities).
    """
    from satz_brain_store import SCHEMA_VERSION, BrainStore

    store = BrainStore.for_dir(brain_dir)
    with tempfile.TemporaryDirectory(prefix="satz-brain-export-") as td:
        snap = store.backup_to(Path(td) / "snapshot.sqlite", strip_vectors=True)
        size = snap.stat().st_size
        if size > BRAIN_GRAPH_MAX_BYTES:
            return None, "skipped_too_large"
        raw = snap.read_bytes()
        mirror_sha = ""
        con = sqlite3.connect(f"file:{snap}?mode=ro", uri=True)
        try:
            row = con.execute("SELECT value FROM meta WHERE key='mirror_registry_sha256'").fetchone()
            mirror_sha = str(row[0]) if row else ""
        finally:
            con.close()
    member = {
        "format": BRAIN_GRAPH_FORMAT,
        "schema_version": SCHEMA_VERSION,
        "bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "mirror_registry_sha256": mirror_sha,
        "b64": base64.b64encode(raw).decode("ascii"),
    }
    return member, "included"


def _collect_brain_bundle(brain_dir: Path) -> dict[str, Any]:
    """Brain part of an export: flushed mirrors as `brain_files` plus the `brain_graph` snapshot when a store exists.

    Returns {files, graph (member or None), graph_status (`included`/`skipped_too_large`/`none`),
    files_skipped_too_large (count)}.
    """
    live = _store_brain_for(brain_dir)
    graph: dict[str, Any] | None = None
    status = "none"
    if live is not None:
        # Flush first so the snapshot's mirror_registry_sha256 matches the packed registry.yaml.
        live.flush_mirrors(sync=True)
        graph, status = _snapshot_brain_graph(brain_dir)
    skipped: list[str] = []
    files = _read_dir_files(brain_dir, exclude=_brain_export_excluded, skipped=skipped)
    return {"files": files, "graph": graph, "graph_status": status, "files_skipped_too_large": len(skipped)}


def _decode_brain_graph(brain_dir: Path, member: Any) -> Path | None:
    """Writes a valid `brain_graph` member to a private temp file inside brain_dir (same volume for the rename)."""
    if not isinstance(member, dict) or str(member.get("format") or "") != BRAIN_GRAPH_FORMAT:
        return None
    try:
        raw = base64.b64decode(str(member.get("b64") or ""), validate=True)
    except Exception:
        return None
    if not raw.startswith(_SQLITE_MAGIC) or len(raw) > MAX_EXPORT_DECOMPRESS_BYTES:
        return None
    want_sha = str(member.get("sha256") or "")
    if want_sha and hashlib.sha256(raw).hexdigest() != want_sha:
        return None
    brain_dir.mkdir(parents=True, exist_ok=True)
    tmp = brain_dir / f"{BRAIN_IMPORT_TMP_PREFIX}{secrets.token_hex(6)}.tmp"
    atomic_write_bytes(tmp, raw, private=True)
    return tmp


def _remove_sqlite_files(path: Path) -> None:
    for suffix in ("", "-journal", "-wal", "-shm"):
        with contextlib.suppress(OSError):
            os.remove(str(path) + suffix)


def _snapshot_refs(snap_path: Path) -> dict[str, str]:
    """{slug: ref} for every row of a snapshot file (read-only connection on the temp file)."""
    con = sqlite3.connect(f"file:{snap_path}?mode=ro", uri=True)
    try:
        return {str(r[0]): str(r[1] or "") for r in con.execute("SELECT slug, ref FROM entities")}
    finally:
        con.close()


@contextlib.contextmanager
def _brain_process_lock(brain_dir: Path) -> Iterator[bool]:
    """The migration's `.migrate.lock` so an install never races an unlock-time migration in another process."""
    try:
        from satz_brain_migration import _process_lock
    except Exception:
        yield True
        return
    with _process_lock(brain_dir, wait_s=10.0) as got:
        yield bool(got)


def _split_md(raw: bytes) -> tuple[dict[str, Any], str]:
    """(frontmatter, body) of entity Markdown bytes, parsed like SatzBrain._parse_entity_file."""
    from satz_brain import _load_yaml

    text = raw.decode("utf-8", errors="replace")
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            try:
                fm = _load_yaml(parts[1])
            except Exception:
                fm = {}
            return (fm if isinstance(fm, dict) else {}), parts[2].strip()
    return {}, text.strip()


def _write_md_if_newer(dest: Path, raw_bytes: bytes, inc_mtime: float, now_ts: float) -> bool:
    """Writes an incoming `.md` when the local file is missing or older (second precision via `$updated`)."""
    inc_ts, inc_precise = _frontmatter_stamp(raw_bytes, fallback_mtime=inc_mtime)
    inc = (min(inc_ts, now_ts), inc_precise)
    write_file = not dest.exists()
    if not write_file:
        try:
            loc = _frontmatter_stamp(dest.read_bytes(), fallback_mtime=dest.stat().st_mtime)
            write_file = _stamp_newer(inc, loc)
        except OSError:
            write_file = True
    if write_file:
        dest.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_bytes(dest, raw_bytes, private=False)
        if inc_mtime > 0.0:
            with contextlib.suppress(OSError):
                os.utime(dest, (inc_mtime, inc_mtime))
    return write_file


def _install_brain_snapshot(brain_dir: Path, snap_tmp: Path) -> dict[str, Any] | None:
    """Installs a snapshot as `brain_graph.sqlite` in a Brain dir without a store (mirrors already written).

    Unsafe refs are cleared, vectors dropped and the registry baseline set to the written registry.yaml, then the
    file is renamed into place under the migration lock and opened once: mirrors flushed, scan run so file
    fingerprints match the written files. Returns None when it could not install (the caller keeps the files).
    """
    from satz_brain import safe_brain_ref_path
    from satz_brain_store import DB_FILENAME, BrainStore

    db = brain_dir / DB_FILENAME
    store = BrainStore(snap_tmp.parent, db_path=snap_tmp, journal_mode="delete")
    try:
        if not store.quick_check():
            return None
        reg = brain_dir / "registry.yaml"
        with store.write(count=False) as tx:
            for slug, ref in tx.execute("SELECT slug, ref FROM entities WHERE ref <> ''").fetchall():
                if safe_brain_ref_path(brain_dir, ref) is None:
                    tx.execute("UPDATE entities SET ref='' WHERE slug=?", (slug,))
            tx.execute("DELETE FROM entity_vectors")
            if reg.exists():
                st_r = reg.stat()
                store.set_meta(tx, "mirror_registry_sha256", hashlib.sha256(reg.read_bytes()).hexdigest())
                store.set_meta(tx, "mirror_registry_stat", f"{int(st_r.st_mtime_ns)}:{int(st_r.st_size)}")
            else:
                store.delete_meta(tx, "mirror_registry_sha256")
                store.delete_meta(tx, "mirror_registry_stat")
            store.set_meta(tx, "mirror_last_flush_at", repr(time.time()))
            store.set_meta(tx, "imported_from_bundle_at", repr(time.time()))
    finally:
        store.close()
    # Windows: fsync needs a writable handle, and a just-written file can be held briefly by an indexer.
    from satz_brain_migration import _fsync_path, _replace_with_retry

    _fsync_path(snap_tmp)
    with _brain_process_lock(brain_dir) as got:
        if not got or db.exists():
            return None
        _replace_with_retry(snap_tmp, db)
    live = _store_brain_for(brain_dir)
    if live is None:
        return {"mode": "installed", "scan": {}}
    live.flush_mirrors(sync=True)
    scan = live.scan_external_edits()
    return {"mode": "installed", "scan": scan}


def _merge_brain_snapshot_into_store(
    brain_dir: Path,
    brain_files: dict[str, dict[str, Any]],
    snap_tmp: Path,
    *,
    now: float | None = None,
) -> dict[str, Any] | None:
    """Row-level merge of a snapshot into the Brain dir's graph store (live or not), through `BrainStore.for_dir`.

    Winning entities get their `.md` written (bundle body, frontmatter rendered from the merged row); losers keep
    their local files. Bundle `.md` files no snapshot entity owns use the per-file newer-wins rule. Then mirrors
    are flushed and the external-edit scan runs. Returns None when no store could be opened.
    """
    import satz_brain_mapping as bmap
    from satz_brain import SatzBrain, safe_brain_ref_path
    from satz_brain_store import BrainStore

    live = _store_brain_for(brain_dir)
    if live is None:
        return None
    live.flush_mirrors(sync=True)
    store = BrainStore.for_dir(brain_dir)
    snap_refs = _snapshot_refs(snap_tmp)
    winners: list[str] = []
    counts = store.merge_from(snap_tmp, now=now, winners=winners)

    brain_root = brain_dir.resolve()
    bundle_md: dict[str, tuple[Path, dict[str, Any]]] = {}
    for rel, meta in (brain_files or {}).items():
        resolved = _safe_bundle_rel_dest(brain_root, rel)
        if resolved is None or not isinstance(meta, dict):
            continue
        rel_posix, dest = resolved
        if rel_posix in ("BRAIN.md", "registry.yaml") or dest.suffix.lower() != ".md":
            continue
        bundle_md[SatzBrain._ref_key(rel_posix)] = (dest, meta)

    def bundle_bytes(ref: str) -> bytes | None:
        hit = bundle_md.get(SatzBrain._ref_key(ref)) if ref else None
        if hit is None:
            return None
        try:
            return base64.b64decode(hit[1].get("b64") or "")
        except Exception:
            return None

    files_written = 0
    files_skipped = 0
    for slug in winners:
        row = store.get_entity(slug)
        ref = str((row or {}).get("ref") or "")
        dest = safe_brain_ref_path(brain_dir, ref) if ref else None
        if row is None or dest is None:
            continue
        if dest.exists():
            owner = live._file_owner(live._parse_entity_file(dest)[0])
            if owner and owner != slug:
                files_skipped += 1
                continue
        snap_ref = snap_refs.get(slug, "")
        raw = bundle_bytes(snap_ref) if SatzBrain._ref_key(snap_ref) == SatzBrain._ref_key(ref) else None
        if bmap.internal_meta(row).get("owner") == "notes":
            # Notes own their file format; write it as exported (the scan never imports notes files).
            if raw is not None:
                dest.parent.mkdir(parents=True, exist_ok=True)
                atomic_write_bytes(dest, raw, private=False)
                files_written += 1
            continue
        body = _split_md(raw)[1] if raw is not None else (store.get_body_head(slug) or f"# {row.get('name') or slug}")
        fm = bmap.row_to_frontmatter(
            row, store.get_aliases(slug), store.get_relationships(slug), store.get_events(slug, bmap.EVENTS_IN_FILE)
        )
        with store.write(count=False) as tx:
            live._store_write_md(tx, slug, dest, fm, body)
        files_written += 1

    owned = {SatzBrain._ref_key(r) for r in snap_refs.values() if r}
    owned.update(SatzBrain._ref_key(str(r[0])) for r in store.query("SELECT ref FROM entities WHERE ref <> ''"))
    now_ts = time.time()
    other_files = 0
    for key, (dest, meta) in bundle_md.items():
        if key in owned:
            continue
        try:
            raw = base64.b64decode(meta.get("b64") or "")
        except Exception:
            continue
        if _write_md_if_newer(dest, raw, min(float(meta.get("mtime") or 0.0), now_ts), now_ts):
            other_files += 1
    live.flush_mirrors(sync=True)
    scan = live.scan_external_edits()
    return {
        "mode": "merged",
        "merge": counts,
        "files_written": files_written,
        "files_skipped_foreign": files_skipped,
        "other_files_written": other_files,
        "scan": scan,
    }


def _merge_brain_directory(
    brain_dir: Path,
    brain_files: dict[str, dict[str, Any]],
    *,
    is_merge: bool,
    brain_graph: Any = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Unpacks or merges the Brain part of a bundle; returns counts and codes only.

    Decision table (v0.48 M7, plan v2 §2.7):
      * snapshot + target with a graph store: row-level `BrainStore.merge_from`, then winners' `.md` files;
      * snapshot + target without a store and without local Brain data (fresh or replace): mirrors written as
        before, then the snapshot installed as `brain_graph.sqlite`;
      * snapshot + legacy target with local Brain data: file merge only (the M3 migration runs at next unlock);
      * no snapshot (old bundle or `skipped_too_large`): file merge; a store target imports it via the scan.
    """
    from satz_brain_store import DB_FILENAME

    snap_tmp = _decode_brain_graph(brain_dir, brain_graph) if brain_graph is not None else None
    graph_code = "absent" if brain_graph is None else ("invalid" if snap_tmp is None else "used")
    try:
        if snap_tmp is not None and (brain_dir / DB_FILENAME).exists():
            try:
                res = _merge_brain_snapshot_into_store(brain_dir, brain_files, snap_tmp, now=now)
            except Exception as exc:  # codes only; fall back to the file merge below
                res = None
                graph_code = f"merge_failed:{type(exc).__name__}"
            if res is not None:
                return {**res, "brain_graph": graph_code}
        fresh = not is_merge or not (brain_dir / "registry.yaml").exists()
        live = _store_brain_for(brain_dir)
        if live is not None:
            live.flush_mirrors(sync=True)
        _merge_brain_directory_files(brain_dir, brain_files, is_merge=is_merge)
        if snap_tmp is not None and live is None and graph_code == "used":
            if fresh:
                try:
                    res = _install_brain_snapshot(brain_dir, snap_tmp)
                except Exception as exc:
                    res = None
                    graph_code = f"install_failed:{type(exc).__name__}"
                if res is not None:
                    return {**res, "brain_graph": graph_code}
                if graph_code == "used":
                    graph_code = "install_skipped"
            else:
                graph_code = "ignored_legacy_target"
        live = live or _store_brain_for(brain_dir)
        scan = live.scan_external_edits() if live is not None else {}
        return {"mode": "files", "brain_graph": graph_code, "scan": scan}
    finally:
        if snap_tmp is not None:
            _remove_sqlite_files(snap_tmp)


def _merge_brain_directory_files(brain_dir: Path, brain_files: dict[str, dict[str, Any]], *, is_merge: bool) -> None:
    """Unpacks or most-recent-wins merges `brain/` Markdown notes and `registry.yaml`, then rebuilds `BRAIN.md`."""
    from satz_brain import SatzBrain, _dump_yaml, _load_yaml, safe_brain_ref_path

    brain_dir.mkdir(parents=True, exist_ok=True)
    brain_root = brain_dir.resolve()
    incoming_reg: dict[str, Any] | None = None
    now_ts = time.time()

    def _safe_bundle_brain_dest(raw_rel: Any) -> tuple[str, Path] | None:
        return _safe_bundle_rel_dest(brain_root, raw_rel)

    def _sanitize_incoming_entities(raw_entities: dict[str, Any]) -> dict[str, Any]:
        cleaned: dict[str, Any] = {}
        for slug, inc_entry in raw_entities.items():
            if not isinstance(inc_entry, dict):
                continue
            item = dict(inc_entry)
            raw_ref = item.get("$ref")
            if raw_ref:
                safe_p = safe_brain_ref_path(brain_root, raw_ref)
                if safe_p is None:
                    item["$ref"] = ""
                    item["$invalid_ref"] = True
                else:
                    item["$ref"] = safe_p.relative_to(brain_root).as_posix()
            cleaned[slug] = item
        return cleaned

    if not is_merge or not (brain_dir / "registry.yaml").exists():
        # Fresh install into empty Brain directory
        for rel, meta in (brain_files or {}).items():
            resolved = _safe_bundle_brain_dest(rel)
            if resolved is None:
                continue
            rel_posix, dest = resolved
            if rel_posix == "BRAIN.md":
                continue
            try:
                raw_bytes = base64.b64decode(meta.get("b64") or "")
            except Exception:
                continue
            if rel_posix == "registry.yaml":
                try:
                    parsed = _load_yaml(raw_bytes.decode("utf-8", errors="ignore"))
                    if isinstance(parsed, dict):
                        if isinstance(parsed.get("entities"), dict):
                            parsed["entities"] = _sanitize_incoming_entities(parsed["entities"])
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        atomic_write_text(dest, _dump_yaml(parsed), private=False)
                except Exception:
                    pass
                continue
            if dest.suffix.lower() != ".md":
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_bytes(dest, raw_bytes, private=False)
            mtime = min(float(meta.get("mtime") or 0.0), now_ts)
            if mtime > 0.0:
                try:
                    os.utime(dest, (mtime, mtime))
                except OSError:
                    pass
        sb = SatzBrain(brain_dir, locked=False, backend="legacy")
        sb.regenerate_brain_md()
        sb.invalidate_summary_cache()
        return

    # UUID merge: compare per-file updated timestamps
    for rel, meta in (brain_files or {}).items():
        resolved = _safe_bundle_brain_dest(rel)
        if resolved is None:
            continue
        rel_posix, dest = resolved
        try:
            raw_bytes = base64.b64decode(meta.get("b64") or "")
        except Exception:
            continue
        if rel_posix == "registry.yaml":
            try:
                parsed = _load_yaml(raw_bytes.decode("utf-8", errors="ignore"))
                if isinstance(parsed, dict):
                    incoming_reg = parsed
            except Exception:
                pass
            continue
        if rel_posix == "BRAIN.md" or dest.suffix.lower() != ".md":
            # Regenerated from merged registry below; ignore non-markdown artifacts
            continue

        # Second precision via `$updated` when both files carry it; day precision only for bare `updated:` dates.
        _write_md_if_newer(dest, raw_bytes, min(float(meta.get("mtime") or 0.0), now_ts), now_ts)

    # Merge registry.yaml entities by newer `updated`/`created` timestamp (ISO with time, second precision).
    # Without a `brain_graph` snapshot, a store-backed Brain on this dir imports the result through the scan.
    sb = SatzBrain(brain_dir, locked=False, backend="legacy")
    loc_reg = sb._load_registry(copy_for_write=True)
    if incoming_reg and isinstance(incoming_reg.get("entities"), dict):
        loc_entities: dict[str, Any] = dict(loc_reg.get("entities") or {})
        sanitized_inc = _sanitize_incoming_entities(incoming_reg["entities"])
        for slug, inc_entry in sanitized_inc.items():
            loc_entry = loc_entities.get(slug)
            if not isinstance(loc_entry, dict):
                loc_entities[slug] = inc_entry
                continue
            inc_ets = min(
                max(
                    _to_epoch(inc_entry.get("updated")),
                    _to_epoch(inc_entry.get("created")),
                ),
                now_ts,
            )
            loc_ets = max(
                _to_epoch(loc_entry.get("updated")),
                _to_epoch(loc_entry.get("created")),
            )
            if int(inc_ets) > int(loc_ets):
                loc_entities[slug] = inc_entry
        loc_reg["entities"] = loc_entities
        sb._save_registry(loc_reg)
    sb.regenerate_brain_md()
    sb.invalidate_summary_cache()


def export_profile_bundle(
    runtime: Any,
    *,
    profile_id: str | None = None,
    pin: str | None = None,
    passphrase: str | None = None,
    use_recovery_code: bool = False,
    include_history: bool = True,
) -> dict[str, Any]:
    """
    Exports a profile's decrypted vault + Brain + settings/knowledge setups into a standalone
    v2 `.satzprofile` bundle protected by a >=12-char passphrase or generated 128-bit recovery code
    (Argon2id m=256 MiB, t=3). Requires recent PIN re-authentication.
    """
    runtime.passwords.on_progress and runtime._relay_password_progress("vault", "running", "exporting_profile")
    target_meta, v2_payload, _verified_pin = runtime.passwords.export_profile_vault_v2(
        profile_id=profile_id,
        pin=pin,
    )
    env_map = dict(v2_payload.get("secrets") or {})
    vault_meta_ts = dict(v2_payload.get("meta_ts") or {})
    vault_logins = list(v2_payload.get("logins") or [])
    vault_never_save = list(v2_payload.get("never_save") or [])
    pid = str(target_meta["id"])
    pdir = runtime.passwords.get_profile_dir(pid)
    # v0.48 M7: a graph store flushes registry.yaml/BRAIN.md, then adds a vector-free `brain_graph` snapshot member;
    # the live database files, backups, migration state and lock are never packed. Old importers read only the
    # registry.yaml + `.md` mirrors and ignore the extra member.
    brain_pack = _collect_brain_bundle(pdir / "brain")
    brain_files = brain_pack["files"]
    brain_graph = brain_pack["graph"]
    brain_graph_status = str(brain_pack["graph_status"])

    max_ts = max(
        _to_epoch(target_meta.get("updated_at")),
        max((float(v) for v in (vault_meta_ts.get("k") or {}).values()), default=0.0),
        max((float(v) for v in (vault_meta_ts.get("d") or {}).values()), default=0.0),
        max((float(v) for v in (vault_meta_ts.get("l") or {}).values()), default=0.0),
        max((float(v) for v in (vault_meta_ts.get("ld") or {}).values()), default=0.0),
        max((float(v) for v in (vault_meta_ts.get("n") or {}).values()), default=0.0),
        max((float(v.get("mtime") or 0.0) for v in brain_files.values()), default=0.0),
    )

    is_active = bool(runtime.passwords.unlocked and runtime.passwords.active_profile_id == pid)
    store_path = runtime.passwords.get_profile_store_path(pid)
    planck_snap: dict[str, Any] = {}
    if is_active:
        with runtime.store_lock:
            planck_snap, pts = _collect_planck_store_snapshot(runtime.store.db, include_history=include_history)
            max_ts = max(max_ts, pts)
    elif store_path.exists():
        tmp_store = type(runtime.store)(store_path)
        try:
            runtime._init_satz_tables_on_conn(tmp_store.db)
            planck_snap, pts = _collect_planck_store_snapshot(tmp_store.db, include_history=include_history)
            max_ts = max(max_ts, pts)
        finally:
            tmp_store.close()

    mail_snap: dict[str, Any] = {}
    mail_db_path = pdir / "mail.sqlite"
    mail_model_dir = pdir / "mail_model"
    if is_active and getattr(runtime, "mail", None) is not None:
        with runtime.mail.db_lock:
            m_conn = runtime.mail._ensure_connection()
            mail_snap, mts = _collect_mail_snapshot(m_conn, mail_model_dir)
            max_ts = max(max_ts, mts)
    elif mail_db_path.exists() or mail_model_dir.exists():
        if mail_db_path.exists():
            m_conn = sqlite3.connect(str(mail_db_path), timeout=5.0)
            m_conn.row_factory = sqlite3.Row
            try:
                if getattr(runtime, "mail", None) is not None:
                    runtime.mail._init_schema(m_conn)
                mail_snap, mts = _collect_mail_snapshot(m_conn, mail_model_dir)
                max_ts = max(max_ts, mts)
            finally:
                m_conn.close()
        else:
            mail_snap = {"mail_model_files": _read_dir_files(mail_model_dir)}

    drives_snap: dict[str, Any] = {}
    drives_db_path = pdir / "drives.sqlite"
    if is_active and getattr(runtime, "drives", None) is not None:
        with runtime.drives._db_lock:
            d_conn = runtime.drives._get_conn()
            drives_snap, dts = _collect_drives_snapshot(d_conn)
            max_ts = max(max_ts, dts)
    elif drives_db_path.exists():
        d_conn = sqlite3.connect(str(drives_db_path), timeout=5.0)
        d_conn.row_factory = sqlite3.Row
        try:
            if getattr(runtime, "drives", None) is not None:
                runtime.drives._init_tables(d_conn)
            drives_snap, dts = _collect_drives_snapshot(d_conn)
            max_ts = max(max_ts, dts)
        finally:
            d_conn.close()

    # v0.43: the profile picture (256 px WebP, already sanitized) and its lock-screen setting.
    avatar_entry = export_avatar_for_bundle(runtime.passwords, pid)
    if avatar_entry:
        max_ts = max(max_ts, float(avatar_entry.get("updated_at") or 0.0), float(avatar_entry.get("settings_updated_at") or 0.0))

    eff_updated_iso = (
        datetime.fromtimestamp(max_ts, tz=timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        if max_ts > 0.0
        else str(target_meta.get("updated_at") or target_meta.get("last_active_at") or target_meta.get("created_at") or _utc_iso())
    )
    bundle_obj = {
        "bundle_version": 1,
        "exported_at": _utc_iso(),
        "manifest": {
            "uuid": str(target_meta.get("uuid") or ""),
            "id": pid,
            "name": str(target_meta.get("name") or pid),
            "created_at": str(target_meta.get("created_at") or _utc_iso()),
            "updated_at": eff_updated_iso,
        },
        "vault": {
            "format": "satz-vault/2",
            "env": env_map,
            "secrets": env_map,
            "logins": vault_logins,
            "never_save": vault_never_save,
            "meta_ts": vault_meta_ts,
        },
        "brain_files": brain_files,
        "planck_store": planck_snap,
        "mail_store": mail_snap,
        "drives_store": drives_snap,
    }
    if avatar_entry:
        bundle_obj["avatar"] = avatar_entry
    if brain_graph is not None:
        bundle_obj[BRAIN_GRAPH_MEMBER] = brain_graph
    bundle_obj["meta"] = {BRAIN_GRAPH_MEMBER: brain_graph_status}
    payload_bytes = json.dumps(bundle_obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if len(payload_bytes) > MAX_EXPORT_DECOMPRESS_BYTES and brain_graph is not None:
        # The importer caps the decompressed payload; drop the snapshot (the mirrors still carry the data).
        bundle_obj.pop(BRAIN_GRAPH_MEMBER, None)
        brain_graph_status = "skipped_too_large"
        bundle_obj["meta"] = {BRAIN_GRAPH_MEMBER: brain_graph_status}
        payload_bytes = json.dumps(bundle_obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    enc_bytes, recovery_code, secret_kind = encrypt_portable_bundle_v2(
        payload_bytes,
        passphrase=passphrase,
        use_recovery_code=use_recovery_code,
    )
    runtime.passwords.on_progress and runtime._relay_password_progress("vault", "done", None)
    out: dict[str, Any] = {
        "profile_id": pid,
        "profile_uuid": str(target_meta.get("uuid") or ""),
        "profile_name": str(target_meta.get("name") or pid),
        "filename": f"{_slugify_profile(pid)}.satzprofile",
        "bytes_len": len(enc_bytes),
        "bundle_b64": base64.b64encode(enc_bytes).decode("ascii"),
        "bundle_version": 2,
        "format": PORTABLE_BUNDLE_V2_FORMAT,
        "secret_kind": secret_kind,
        "brain_graph": brain_graph_status,
        "brain_files_skipped_too_large": int(brain_pack["files_skipped_too_large"]),
    }
    if recovery_code:
        out["recovery_code"] = recovery_code
    return out


def import_profile_bundle(
    runtime: Any,
    raw_bundle_bytes: bytes,
    pin: str,
    *,
    local_pin: str = "",
    activate: bool = True,
) -> dict[str, Any]:
    """
    Decrypts an offline v2 (passphrase/recovery code) or legacy v1 (PIN) `.satzprofile` bundle and installs
    or merges it into the local device, using `local_pin` to seal the local OS-bound vault.
    """
    if not raw_bundle_bytes or len(raw_bundle_bytes) > MAX_EXPORT_ENVELOPE_BYTES:
        raise ValueError("Unsupported profile file size.")
    try:
        outer_env = json.loads(raw_bundle_bytes.decode("utf-8"))
    except Exception as exc:
        raise ValueError("Invalid backup secret or corrupted profile file.") from exc
    envelope_ver = outer_env.get("v") if isinstance(outer_env, dict) else None
    clean_secret = (pin or "").strip()
    if envelope_ver != 2:
        if not PIN_REGEX.match(clean_secret):
            raise ValueError("PIN must be exactly 6 digits.")

    runtime._relay_password_progress("vault", "running", "decrypting_bundle")
    plaintext_bytes = decrypt_portable_bundle(
        raw_bundle_bytes,
        clean_secret,
        max_decompress_bytes=MAX_EXPORT_DECOMPRESS_BYTES,
    )
    try:
        bundle_obj = json.loads(plaintext_bytes.decode("utf-8"))
    except Exception as exc:
        raise ValueError("Corrupted profile bundle payload.") from exc
    if not isinstance(bundle_obj, dict) or int(bundle_obj.get("bundle_version") or 0) != 1:
        raise ValueError("Unsupported profile bundle version.")

    manifest = bundle_obj.get("manifest") if isinstance(bundle_obj.get("manifest"), dict) else {}
    vault_data = bundle_obj.get("vault") if isinstance(bundle_obj.get("vault"), dict) else {}
    raw_secrets = vault_data.get("secrets") if isinstance(vault_data.get("secrets"), dict) else vault_data.get("env")
    incoming_env = {str(k): str(v) for k, v in (raw_secrets or {}).items()}
    incoming_meta_ts = vault_data.get("meta_ts") if isinstance(vault_data.get("meta_ts"), dict) else {}
    incoming_format = str(vault_data.get("format") or "")
    mail_snap = bundle_obj.get("mail_store") if isinstance(bundle_obj.get("mail_store"), dict) else {}
    if incoming_format != "satz-vault/2" and vault_data.get("logins") is None:
        # Upgrade legacy v1 bundle payload first (respecting mail accounts in bundle snapshot)
        snap_mail_prefixes = {
            str(a.get("vault_prefix") or "").strip().upper()
            for a in (mail_snap.get("accounts") or [])
            if isinstance(a, dict) and str(a.get("vault_prefix") or "").strip()
        }
        migrated_bundle = runtime.passwords._migrate_v1_payload_to_v2(
            incoming_env,
            incoming_meta_ts,
            mail_prefixes=snap_mail_prefixes,
        )
        incoming_env = migrated_bundle["secrets"]
        incoming_logins = migrated_bundle["logins"]
        incoming_never_save = migrated_bundle["never_save"]
        incoming_meta_ts = migrated_bundle["meta_ts"]
        incoming_format = "satz-vault/2"
    else:
        incoming_logins = list(vault_data.get("logins") or []) if isinstance(vault_data.get("logins"), list) else None
        incoming_never_save = list(vault_data.get("never_save") or []) if isinstance(vault_data.get("never_save"), list) else None

    runtime._relay_password_progress("vault", "running", "merging_profile")
    prepared = runtime.passwords.prepare_profile_import(
        manifest,
        incoming_env,
        incoming_meta_ts,
        "" if envelope_ver == 2 else clean_secret,
        local_pin=local_pin,
        incoming_logins=incoming_logins,
        incoming_never_save=incoming_never_save,
        incoming_format=incoming_format,
        require_local_pin_for_create=(envelope_ver == 2),
    )
    pid = str(prepared["pid"])
    pdir = Path(prepared["pdir"])
    is_merge = prepared["action"] == "merge"
    is_currently_active = bool(runtime.passwords.unlocked and runtime.passwords.active_profile_id == pid)

    # 1. Unpack / merge Brain directory
    brain_files = bundle_obj.get("brain_files") if isinstance(bundle_obj.get("brain_files"), dict) else {}
    brain_graph = bundle_obj.get(BRAIN_GRAPH_MEMBER) if isinstance(bundle_obj.get(BRAIN_GRAPH_MEMBER), dict) else None
    brain_import = _merge_brain_directory(pdir / "brain", brain_files, is_merge=is_merge, brain_graph=brain_graph)

    # 2. Unpack / merge planck_store.sqlite
    planck_snap = bundle_obj.get("planck_store") if isinstance(bundle_obj.get("planck_store"), dict) else {}
    if planck_snap:
        if is_currently_active:
            with runtime.store_lock:
                runtime._init_satz_tables_on_conn(runtime.store.db)
                _merge_planck_store_conn(runtime.store.db, planck_snap, is_merge=is_merge)
        else:
            store_path = runtime.passwords.get_profile_store_path(pid)
            store_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_store = type(runtime.store)(store_path)
            try:
                runtime._init_satz_tables_on_conn(tmp_store.db)
                _merge_planck_store_conn(tmp_store.db, planck_snap, is_merge=is_merge)
            finally:
                tmp_store.close()

    # 3. Unpack / merge mail.sqlite + mail_model/
    mail_snap = bundle_obj.get("mail_store") if isinstance(bundle_obj.get("mail_store"), dict) else {}
    if mail_snap and getattr(runtime, "mail", None) is not None:
        mail_model_dir = pdir / "mail_model"
        if is_currently_active:
            with runtime.mail.db_lock:
                m_conn = runtime.mail._ensure_connection()
                _merge_mail_snapshot(m_conn, mail_model_dir, mail_snap, is_merge=is_merge)
        else:
            mail_db_path = pdir / "mail.sqlite"
            mail_db_path.parent.mkdir(parents=True, exist_ok=True)
            m_conn = sqlite3.connect(str(mail_db_path), timeout=5.0)
            m_conn.row_factory = sqlite3.Row
            try:
                runtime.mail._init_schema(m_conn)
                _merge_mail_snapshot(m_conn, mail_model_dir, mail_snap, is_merge=is_merge)
            finally:
                m_conn.close()

    # 4. Unpack / merge drives.sqlite
    drives_snap = bundle_obj.get("drives_store") if isinstance(bundle_obj.get("drives_store"), dict) else {}
    if drives_snap and getattr(runtime, "drives", None) is not None:
        if is_currently_active:
            with runtime.drives._db_lock:
                d_conn = runtime.drives._get_conn()
                _merge_drives_snapshot(d_conn, drives_snap, is_merge=is_merge)
        else:
            drives_db_path = pdir / "drives.sqlite"
            drives_db_path.parent.mkdir(parents=True, exist_ok=True)
            d_conn = sqlite3.connect(str(drives_db_path), timeout=5.0)
            d_conn.row_factory = sqlite3.Row
            try:
                runtime.drives._init_tables(d_conn)
                _merge_drives_snapshot(d_conn, drives_snap, is_merge=is_merge)
            finally:
                d_conn.close()

    # 5. Seal OS-bound vault.enc & unlock/refresh active runtime
    res = runtime.passwords.finalize_profile_import(prepared, activate=activate)

    # 6. v0.43 profile picture: newest side wins; incoming bytes are decoded and re-encoded again.
    avatar_action = "none"
    if isinstance(bundle_obj.get("avatar"), dict):
        try:
            avatar_action = merge_avatar_from_bundle(runtime.passwords, pid, bundle_obj["avatar"])
        except Exception:
            avatar_action = "none"
        if avatar_action in ("set", "removed"):
            res = {**res, **runtime.passwords.list_profiles()}
    runtime._relay_password_progress("vault", "done", None)
    return {
        **res,
        "avatar_action": avatar_action,
        "brain_import": brain_import,
        "import_action": prepared["action"],
        "imported_profile_id": pid,
        "imported_profile_uuid": prepared["uuid"],
        "imported_profile_name": prepared["name"],
        "unlocking": False,
    }
