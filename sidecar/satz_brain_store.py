#!/usr/bin/env python3
"""
Satz v0.48 Brain graph store (M1): a per-profile SQLite database that holds the
Brain entities, aliases, typed relationships, events, proposals and persisted
int8 embedding vectors.

Dependencies: stdlib `sqlite3` and numpy only.

Transaction style (one style, used everywhere):
    with store.write() as tx:
        store.upsert_entity_row(tx, {...})
        store.set_aliases(tx, slug, [...])
Every mutating method takes the transaction object as its first argument.
Read methods never take a transaction and read committed data through a
thread-local reader connection (WAL), so they never see the uncommitted rows
of an open write; inside a write use `tx.execute(...)` for read-your-writes.

Thread rules:
    * One writer connection per instance behind a per-instance lock; `write()`
      on the thread that already holds an open transaction joins it (the outer
      block commits or rolls back).
    * Readers use one connection per thread, created lazily.
    * `BrainStore.for_dir(dir)` returns the one shared instance per brain dir.
    * After `close_dir`/`close`, every call on the instance raises BrainLocked
      (except `diagnostics()`, which reports `closed=True`).

Privacy: no exception message, log line or diagnostics field produced here
carries entity content (names, slugs, aliases, text). Codes only.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import re
import sqlite3
import sys
import threading
import time
import unicodedata
import weakref
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

import numpy as np

SCHEMA_VERSION = 1
DB_FILENAME = "brain_graph.sqlite"
MIN_SQLITE_VERSION = (3, 38, 0)
BUSY_TIMEOUT_MS = 5000
SLUG_MAX_CODEPOINTS = 64
FILE_STEM_MAX = 60
SHORT_TERM_LIKE_LIMIT = 200
EFFECTIVE_TIER_RECENT_S = 7.0 * 86400.0
SQLITE_FULL_CODE = 13
# Bundle merge (M7): incoming stamps more than 5 minutes ahead of the importing clock are clamped.
MERGE_CLOCK_SKEW_S = 300.0
MERGE_CHUNK = 500

ENTITY_COLUMNS: tuple[str, ...] = (
    "slug",
    "type",
    "name",
    "status",
    "tier_base",
    "pinned",
    "summary",
    "ref",
    "attributes_json",
    "provenance_json",
    "tags_json",
    "confidence",
    "valid_from",
    "valid_to",
    "sensitive",
    "sensitive_reasons",
    "private",
    "sensitive_override",
    "public_figure",
    "created_at",
    "updated_at",
    "md_mtime_ns",
    "md_size",
    "md_sha256",
    "version",
    "deleted_at",
)
JSON_COLUMNS: dict[str, str] = {
    "attributes_json": "{}",
    "provenance_json": "{}",
    "tags_json": "[]",
}
_ENTITY_DEFAULTS: dict[str, Any] = {
    "status": "active",
    "tier_base": 2,
    "pinned": 0,
    "summary": "",
    "ref": "",
    "attributes_json": "{}",
    "provenance_json": "{}",
    "tags_json": "[]",
    "confidence": None,
    "valid_from": None,
    "valid_to": None,
    "sensitive": 0,
    "sensitive_reasons": "",
    "private": 0,
    "sensitive_override": 0,
    "public_figure": 0,
    "md_mtime_ns": None,
    "md_size": None,
    "md_sha256": None,
    "deleted_at": None,
}
_BOOL_INT_COLUMNS = ("pinned", "sensitive", "private", "sensitive_override", "public_figure")

# Account lookup keys (legacy rule: provider, else service, else name; lowercased). Queries must use the same text.
ACCOUNT_PROVIDER_EXPR = (
    "lower(coalesce(nullif(json_extract(attributes_json, '$.provider'), ''), "
    "nullif(json_extract(attributes_json, '$.service'), ''), name))"
)
ACCOUNT_PROVIDER_NAME_EXPR = "lower(coalesce(nullif(json_extract(attributes_json, '$.provider'), ''), name))"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS entities (
  slug TEXT PRIMARY KEY, type TEXT NOT NULL, name TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active',
  tier_base INTEGER NOT NULL DEFAULT 2, pinned INTEGER NOT NULL DEFAULT 0,
  summary TEXT NOT NULL DEFAULT '', ref TEXT NOT NULL DEFAULT '',
  attributes_json TEXT NOT NULL DEFAULT '{}',
  provenance_json TEXT NOT NULL DEFAULT '{}',
  tags_json TEXT NOT NULL DEFAULT '[]', confidence REAL, valid_from TEXT, valid_to TEXT,
  sensitive INTEGER NOT NULL DEFAULT 0, sensitive_reasons TEXT NOT NULL DEFAULT '', private INTEGER NOT NULL DEFAULT 0,
  sensitive_override INTEGER NOT NULL DEFAULT 0, public_figure INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL, updated_at REAL NOT NULL,
  md_mtime_ns INTEGER, md_size INTEGER, md_sha256 TEXT, version INTEGER NOT NULL DEFAULT 1, deleted_at REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS entities_ref ON entities(ref) WHERE ref <> '' AND deleted_at IS NULL;
CREATE INDEX IF NOT EXISTS entities_type ON entities(type, updated_at DESC);
CREATE INDEX IF NOT EXISTS entities_updated ON entities(updated_at DESC);
CREATE INDEX IF NOT EXISTS entities_source ON entities(json_extract(provenance_json, '$."$source"'));
CREATE INDEX IF NOT EXISTS entities_item_key ON entities(json_extract(provenance_json, '$."$item_key"'));
CREATE INDEX IF NOT EXISTS entities_cluster_id ON entities(json_extract(provenance_json, '$."$cluster_id"'));
CREATE INDEX IF NOT EXISTS entities_account_provider ON entities(__ACCOUNT_PROVIDER_EXPR__) WHERE type = 'account';
CREATE INDEX IF NOT EXISTS entities_account_provider_name ON entities(__ACCOUNT_PROVIDER_NAME_EXPR__) WHERE type = 'account';
CREATE INDEX IF NOT EXISTS entities_account_email ON entities(lower(json_extract(attributes_json, '$.email'))) WHERE type = 'account';
CREATE INDEX IF NOT EXISTS entities_ref_lower ON entities(lower(ref)) WHERE ref <> '';
CREATE TABLE IF NOT EXISTS aliases (
  alias_norm TEXT NOT NULL, slug TEXT NOT NULL REFERENCES entities(slug) ON DELETE CASCADE,
  alias TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (alias_norm, slug)
);
CREATE INDEX IF NOT EXISTS aliases_slug ON aliases(slug);
CREATE TABLE IF NOT EXISTS relationships (
  src TEXT NOT NULL REFERENCES entities(slug) ON DELETE CASCADE, type TEXT NOT NULL,
  dst TEXT,
  dst_text TEXT NOT NULL,
  since TEXT, until TEXT, role TEXT, metadata_json TEXT NOT NULL DEFAULT '{}',
  source TEXT NOT NULL DEFAULT '', confidence REAL, created_at REAL NOT NULL, updated_at REAL NOT NULL,
  PRIMARY KEY (src, type, dst_text)
);
CREATE INDEX IF NOT EXISTS relationships_dst ON relationships(dst, type);
CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, slug TEXT NOT NULL, ts REAL NOT NULL, type TEXT NOT NULL, actor TEXT NOT NULL,
  summary TEXT NOT NULL DEFAULT '', changes_json TEXT NOT NULL DEFAULT '[]', correlation_id TEXT);
CREATE INDEX IF NOT EXISTS events_slug ON events(slug, ts DESC);
CREATE TABLE IF NOT EXISTS entity_vectors (slug TEXT NOT NULL REFERENCES entities(slug) ON DELETE CASCADE,
  model_id TEXT NOT NULL,
  text_sha256 TEXT NOT NULL, dim INTEGER NOT NULL, scale REAL NOT NULL, vec BLOB NOT NULL,
  PRIMARY KEY (slug, model_id));
CREATE TABLE IF NOT EXISTS proposals (id TEXT PRIMARY KEY, created_at REAL NOT NULL, payload_json TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending');
CREATE INDEX IF NOT EXISTS proposals_status ON proposals(status, created_at);
CREATE VIRTUAL TABLE IF NOT EXISTS entity_fts USING fts5(slug UNINDEXED, summary, body_head, tokenize='unicode61 remove_diacritics 2', prefix='2 3');
CREATE VIRTUAL TABLE IF NOT EXISTS entity_name_fts USING fts5(slug UNINDEXED, name, aliases, tokenize='trigram');
""".replace("__ACCOUNT_PROVIDER_EXPR__", ACCOUNT_PROVIDER_EXPR).replace(
    "__ACCOUNT_PROVIDER_NAME_EXPR__", ACCOUNT_PROVIDER_NAME_EXPR
)


class BrainLocked(RuntimeError):
    """Raised for any call on a store instance after close_dir/close (profile locked or switched)."""


class BrainStoreUnavailable(RuntimeError):
    """Raised when the SQLite runtime lacks a required capability; message is `capability:<missing>`."""


class BrainStoreError(RuntimeError):
    """Typed store error; the message is a stable code, never content."""


class BrainDiskFull(BrainStoreError):
    """SQLITE_FULL during a write; the transaction was rolled back."""


_WRITE_AFTER_CLOSE = 0
_COUNTER_LOCK = threading.Lock()


def write_after_close_count() -> int:
    """Process-wide count of write attempts on a closed store (telemetry `brain.write_after_close`)."""
    return _WRITE_AFTER_CLOSE


def _bump_write_after_close() -> None:
    global _WRITE_AFTER_CLOSE
    with _COUNTER_LOCK:
        _WRITE_AFTER_CLOSE += 1


# ---------------------------------------------------------------------------
# Capability check
# ---------------------------------------------------------------------------

_CAPABILITY_CACHE: dict[str, Any] | None = None
_CAPABILITY_LOCK = threading.Lock()


def _sqlite_version_tuple() -> tuple[int, ...]:
    try:
        return tuple(int(p) for p in sqlite3.sqlite_version.split(".")[:3])
    except ValueError:
        return (0, 0, 0)


def _probe_capabilities() -> dict[str, Any]:
    import tempfile

    missing: list[str] = []
    version_ok = _sqlite_version_tuple() >= MIN_SQLITE_VERSION
    if not version_ok:
        missing.append("sqlite_version")
    fts5 = trigram = json1 = wal = False
    try:
        con = sqlite3.connect(":memory:")
        try:
            try:
                con.execute("CREATE VIRTUAL TABLE cap_u USING fts5(a, tokenize='unicode61 remove_diacritics 2')")
                fts5 = True
            except sqlite3.Error:
                fts5 = False
            if fts5:
                try:
                    con.execute("CREATE VIRTUAL TABLE cap_t USING fts5(a, tokenize='trigram')")
                    trigram = True
                except sqlite3.Error:
                    trigram = False
            try:
                json1 = con.execute("SELECT json_extract(?, '$.a')", ('{"a": 1}',)).fetchone()[0] == 1
            except sqlite3.Error:
                json1 = False
        finally:
            con.close()
    except sqlite3.Error:
        pass
    try:
        tmp_dir = tempfile.mkdtemp(prefix="satz-brain-cap-")
        probe = os.path.join(tmp_dir, "probe.sqlite")
        try:
            wcon = sqlite3.connect(probe)
            try:
                mode = str(wcon.execute("PRAGMA journal_mode=WAL").fetchone()[0]).lower()
                wcon.execute("CREATE TABLE IF NOT EXISTS x (a)")
                wcon.commit()
                wal = mode == "wal"
            finally:
                wcon.close()
        finally:
            for suffix in ("", "-wal", "-shm"):
                with contextlib.suppress(OSError):
                    os.remove(probe + suffix)
            with contextlib.suppress(OSError):
                os.rmdir(tmp_dir)
    except (OSError, sqlite3.Error):
        wal = False
    try:
        import yaml  # noqa: PLC0415

        yaml_c = hasattr(yaml, "CSafeLoader")
    except Exception:
        yaml_c = False
    if not fts5:
        missing.append("fts5")
    if not trigram:
        missing.append("trigram")
    if not json1:
        missing.append("json1")
    if not wal:
        missing.append("wal")
    # The C YAML loader is recorded but never blocks the store (plan 2.4 preflight).
    return {
        "ok": not missing,
        "missing": missing,
        "sqlite_version": sqlite3.sqlite_version,
        "fts5": fts5,
        "trigram": trigram,
        "json1": json1,
        "wal": wal,
        "yaml_c_loader": yaml_c,
    }


def capability_check() -> dict[str, Any]:
    """Returns the cached SQLite/YAML capability report for this process (SQLite >= 3.38 required)."""
    global _CAPABILITY_CACHE
    with _CAPABILITY_LOCK:
        if _CAPABILITY_CACHE is None:
            _CAPABILITY_CACHE = _probe_capabilities()
        return {**_CAPABILITY_CACHE, "missing": list(_CAPABILITY_CACHE["missing"])}


# ---------------------------------------------------------------------------
# Text normalisation and slugs
# ---------------------------------------------------------------------------

_WS_RE = re.compile(r"\s+")


def normalize_alias(text: Any) -> str:
    """NFC, casefold, collapse whitespace, strip. Unicode-correct (never SQL lower/NOCASE)."""
    s = unicodedata.normalize("NFC", str(text or ""))
    s = s.casefold()
    s = unicodedata.normalize("NFC", s)
    return _WS_RE.sub(" ", s).strip()


def _type_hash_slug(name: str, entity_type: str) -> str:
    etype = re.sub(r"[^a-z0-9]+", "-", str(entity_type or "entity").strip().lower()).strip("-") or "entity"
    digest = hashlib.sha256(f"{entity_type}\x00{name}".encode("utf-8")).hexdigest()[:8]
    return f"{etype}-{digest}"


def slugify_unicode(name: str, entity_type: str) -> str:
    """NFKC + casefold, keep Unicode letters/digits joined by '-', cap 64 code points; else `<type>-<sha8>`."""
    s = unicodedata.normalize("NFKC", str(name or "")).casefold()
    parts: list[str] = []
    cur: list[str] = []
    for ch in s:
        cat = unicodedata.category(ch)
        if cat[0] in ("L", "N") or cat in ("Mn", "Mc"):
            cur.append(ch)
        elif cur:
            parts.append("".join(cur))
            cur = []
    if cur:
        parts.append("".join(cur))
    # A part made only of combining marks carries no letter; drop it.
    parts = [p for p in parts if any(unicodedata.category(c)[0] in ("L", "N") for c in p)]
    slug = "-".join(parts)
    if len(slug) > SLUG_MAX_CODEPOINTS:
        slug = slug[:SLUG_MAX_CODEPOINTS].rstrip("-")
    slug = unicodedata.normalize("NFC", slug)
    return slug or _type_hash_slug(str(name or ""), entity_type)


def ascii_file_stem(slug: str, entity_type: str) -> str:
    """ASCII-safe file stem: the ASCII part of the slug when non-empty, else `<type>-<sha8>`; cap 60."""
    folded = unicodedata.normalize("NFKD", str(slug or ""))
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch))
    stem = re.sub(r"[^a-z0-9]+", "-", folded.lower()).strip("-")
    if stem:
        return stem[:FILE_STEM_MAX].rstrip("-") or _type_hash_slug(str(slug or ""), entity_type)
    return _type_hash_slug(str(slug or ""), entity_type)


def _fts_rowid(slug: str) -> int:
    """Stable 63-bit FTS rowid derived from the slug (survives VACUUM, unlike implicit rowids)."""
    return int.from_bytes(hashlib.sha256(slug.encode("utf-8")).digest()[:8], "big") & 0x7FFFFFFFFFFFFFFF


def _like_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _fts_quote(term: str) -> str:
    return '"' + term.replace('"', '""') + '"'


# ---------------------------------------------------------------------------
# Journal mode safety
# ---------------------------------------------------------------------------


def _is_remote_path(path: Path) -> bool:
    """True when the path is on a network/remote drive (Windows only; other platforms treated as local)."""
    raw = str(path)
    if sys.platform != "win32":
        return False
    if raw.startswith("\\\\") or raw.startswith("//"):
        return True
    try:
        import ctypes  # noqa: PLC0415

        drive = os.path.splitdrive(os.path.abspath(raw))[0]
        if not drive:
            return False
        drive_remote = 4
        kind = ctypes.windll.kernel32.GetDriveTypeW(drive + "\\")  # type: ignore[attr-defined]
        return int(kind) == drive_remote
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _json_dump(value: Any, default: str) -> str:
    if value is None:
        return default
    if isinstance(value, str):
        return value if value.strip() else default
    return json.dumps(value, ensure_ascii=False, sort_keys=False, default=str)


def _json_load(text: Any, default: Any) -> Any:
    if text is None or text == "":
        return default
    if not isinstance(text, str):
        return text
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return default


def _truthy(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0
    return str(val or "").strip().lower() in ("1", "true", "yes")


def _parse_ts(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        f = float(val)
        return f if f > 0 and math.isfinite(f) else None
    s = str(val).strip()
    if not s:
        return None
    try:
        f = float(s)
        return f if f > 0 and math.isfinite(f) else None
    except ValueError:
        pass
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _chunks(items: list[str], size: int = 500) -> Iterator[list[str]]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


# ---------------------------------------------------------------------------
# Transaction
# ---------------------------------------------------------------------------


class BrainTransaction:
    """Handle for one open write transaction; pass it as the first argument of mutating methods."""

    __slots__ = ("_store", "_conn", "_active", "__weakref__")

    def __init__(self, store: "BrainStore", conn: sqlite3.Connection) -> None:
        self._store = store
        self._conn = conn
        self._active = True

    @property
    def store(self) -> "BrainStore":
        """The owning store."""
        return self._store

    @property
    def active(self) -> bool:
        """False once the `write()` block has committed or rolled back."""
        return self._active

    def _c(self) -> sqlite3.Connection:
        if not self._active:
            raise BrainStoreError("transaction_finished")
        if self._store._closed:
            raise BrainLocked("brain_locked")
        return self._conn

    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        """Runs SQL on the writer connection inside this transaction (sees uncommitted rows)."""
        return self._c().execute(sql, tuple(params))

    def executemany(self, sql: str, seq: Iterable[Iterable[Any]]) -> sqlite3.Cursor:
        """executemany on the writer connection inside this transaction."""
        return self._c().executemany(sql, seq)


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------

_INSTANCES: dict[str, "BrainStore"] = {}
_INSTANCES_LOCK = threading.Lock()


def _dir_key(brain_dir: Path | str) -> str:
    p = Path(brain_dir).expanduser()
    try:
        p = p.resolve()
    except OSError:
        p = p.absolute()
    return os.path.normcase(unicodedata.normalize("NFC", str(p)))


class BrainStore:
    """SQLite Brain graph store for one brain dir. Use `for_dir` for the shared instance."""

    def __init__(
        self,
        brain_dir: Path | str,
        *,
        db_path: Path | str | None = None,
        journal_mode: str | None = None,
    ) -> None:
        cap = capability_check()
        if not cap["ok"]:
            raise BrainStoreUnavailable("capability:" + ",".join(cap["missing"]))
        self.brain_dir = Path(brain_dir)
        self.db_path = Path(db_path) if db_path is not None else self.brain_dir / DB_FILENAME
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        if journal_mode is None:
            journal_mode = "delete" if _is_remote_path(self.db_path.parent) else "wal"
        journal_mode = journal_mode.lower()
        if journal_mode not in ("wal", "delete"):
            raise ValueError("invalid_journal_mode")
        self._requested_journal_mode = journal_mode
        self.journal_mode = journal_mode
        self._closed = False
        self._registered_key: str | None = None
        self._write_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._tx_owner: int | None = None
        self._tx: BrainTransaction | None = None
        self._readers: dict[int, tuple[weakref.ref, sqlite3.Connection]] = {}
        self._local = threading.local()
        self._foreground = 0
        self._foreground_lock = threading.Lock()
        self._worker: "BrainMaintenanceWorker | None" = None
        self._worker_lock = threading.Lock()
        self._writer = self._open_connection(writer=True)
        try:
            self._init_schema()
        except BaseException:
            self._closed = True
            with contextlib.suppress(sqlite3.Error):
                self._writer.close()
            raise

    # -- lifecycle ---------------------------------------------------------

    @classmethod
    def for_dir(cls, brain_dir: Path | str) -> "BrainStore":
        """Returns the single open instance for this brain dir in this process (thread-safe)."""
        key = _dir_key(brain_dir)
        with _INSTANCES_LOCK:
            inst = _INSTANCES.get(key)
            if inst is not None and not inst._closed:
                return inst
            inst = cls(Path(brain_dir))
            inst._registered_key = key
            _INSTANCES[key] = inst
            return inst

    @classmethod
    def close_dir(cls, brain_dir: Path | str) -> bool:
        """Checkpoints (TRUNCATE) and closes the shared instance for this dir; True when one was open."""
        key = _dir_key(brain_dir)
        with _INSTANCES_LOCK:
            inst = _INSTANCES.pop(key, None)
        if inst is None:
            return False
        inst._close_internal()
        return True

    def close(self) -> None:
        """Closes this instance (checkpoint, close all connections, mark closed)."""
        if self._registered_key is not None:
            with _INSTANCES_LOCK:
                if _INSTANCES.get(self._registered_key) is self:
                    _INSTANCES.pop(self._registered_key, None)
        self._close_internal()

    @property
    def closed(self) -> bool:
        """True after close/close_dir."""
        return self._closed

    # -- foreground and maintenance ---------------------------------------

    @contextlib.contextmanager
    def foreground(self) -> Iterator[None]:
        """Marks a foreground Brain or notes request in flight; the maintenance worker yields meanwhile."""
        with self._foreground_lock:
            self._foreground += 1
        try:
            yield
        finally:
            with self._foreground_lock:
                self._foreground = max(0, self._foreground - 1)

    def foreground_active(self) -> bool:
        """True while any foreground() block is open."""
        return self._foreground > 0

    def maintenance_worker(self, flusher: "MirrorFlusher | None" = None) -> "BrainMaintenanceWorker":
        """Returns this store's maintenance worker, creating it (not started) on first call.

        `flusher(kind)` regenerates one mirror (`brain_md` or `registry`); the first non-None flusher is kept.
        """
        self._ensure_open()
        with self._worker_lock:
            if self._worker is None:
                self._worker = BrainMaintenanceWorker(self, flusher)
            elif flusher is not None and self._worker.flusher is None:
                self._worker.flusher = flusher
            return self._worker

    def existing_worker(self) -> "BrainMaintenanceWorker | None":
        """The worker if one was created (never creates one)."""
        return self._worker

    def _stop_worker(self) -> None:
        with self._worker_lock:
            worker = self._worker
        if worker is not None:
            worker.stop()

    def _close_internal(self) -> None:
        self._stop_worker()
        with self._write_lock:
            if self._closed:
                return
            with contextlib.suppress(sqlite3.Error):
                if self.journal_mode == "wal":
                    self._writer.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            with self._state_lock:
                self._closed = True
                readers = list(self._readers.values())
                self._readers.clear()
            for _ref, conn in readers:
                with contextlib.suppress(sqlite3.Error):
                    conn.close()
            with contextlib.suppress(sqlite3.Error):
                self._writer.close()

    def _ensure_open(self) -> None:
        if self._closed:
            raise BrainLocked("brain_locked")

    # -- connections -------------------------------------------------------

    def _open_connection(self, *, writer: bool) -> sqlite3.Connection:
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=BUSY_TIMEOUT_MS / 1000.0,
            isolation_level=None,
            check_same_thread=False,
        )
        conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA synchronous=NORMAL")
        if writer:
            mode = str(conn.execute(f"PRAGMA journal_mode={self._requested_journal_mode.upper()}").fetchone()[0]).lower()
            self.journal_mode = mode
        else:
            conn.execute("PRAGMA query_only=ON")
        return conn

    def _reader(self) -> sqlite3.Connection:
        self._ensure_open()
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            return conn
        conn = self._open_connection(writer=False)
        th = threading.current_thread()
        with self._state_lock:
            if self._closed:
                conn.close()
                raise BrainLocked("brain_locked")
            dead = [tid for tid, (ref, _c) in self._readers.items() if ref() is None or not ref().is_alive()]
            for tid in dead:
                _ref, old = self._readers.pop(tid)
                with contextlib.suppress(sqlite3.Error):
                    old.close()
            self._readers[th.ident or 0] = (weakref.ref(th), conn)
        self._local.conn = conn
        return conn

    @contextlib.contextmanager
    def _reading(self) -> Iterator[sqlite3.Connection]:
        conn = self._reader()
        try:
            yield conn
        except sqlite3.ProgrammingError:
            if self._closed:
                raise BrainLocked("brain_locked") from None
            raise

    def _query(self, sql: str, params: Iterable[Any] = ()) -> list[tuple]:
        with self._reading() as conn:
            return conn.execute(sql, tuple(params)).fetchall()

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[tuple]:
        """Read-only SQL on this thread's reader connection (committed data only)."""
        return self._query(sql, params)

    @contextlib.contextmanager
    def snapshot(self) -> Iterator[sqlite3.Connection]:
        """One read transaction on this thread's reader connection: every query inside sees the same snapshot."""
        with self._reading() as conn:
            if conn.in_transaction:
                yield conn
                return
            conn.execute("BEGIN")
            try:
                yield conn
            finally:
                with contextlib.suppress(sqlite3.Error):
                    if conn.in_transaction:
                        conn.execute("COMMIT")

    def load_all(self, *, include_relationships: bool = False) -> dict[str, Any]:
        """Consistent snapshot of every live entity: {write_counter, entities: [rows, rowid order], aliases: {slug: [...]},
        relationships: {slug: [rows]} (only when include_relationships)}."""
        out: dict[str, Any] = {"write_counter": 0, "entities": [], "aliases": {}, "relationships": {}}
        with self.snapshot() as conn:
            wc = conn.execute("SELECT value FROM meta WHERE key='write_counter'").fetchone()
            try:
                out["write_counter"] = int(wc[0]) if wc else 0
            except (TypeError, ValueError):
                out["write_counter"] = 0
            out["entities"] = [
                self._decode_entity(r)
                for r in conn.execute(self._SELECT_ENTITY + " WHERE deleted_at IS NULL ORDER BY rowid").fetchall()
            ]
            aliases: dict[str, list[str]] = {}
            for slug, norm, display in conn.execute("SELECT slug, alias_norm, alias FROM aliases ORDER BY rowid"):
                aliases.setdefault(slug, []).append(display or norm)
            out["aliases"] = aliases
            if include_relationships:
                rels: dict[str, list[dict[str, Any]]] = {}
                cols = "src, type, dst, dst_text, since, until, role, metadata_json, source, confidence, created_at, updated_at"
                for row in conn.execute(f"SELECT {cols} FROM relationships ORDER BY src, type, dst_text"):
                    rels.setdefault(row[0], []).append(self._decode_rel(row, "out"))
                out["relationships"] = rels
        return out

    def _init_schema(self) -> None:
        with self.write(count=False) as tx:
            # Statements one by one: executescript would COMMIT the open transaction first.
            for stmt in SCHEMA_SQL.split(";\n"):
                if stmt.strip():
                    tx.execute(stmt)
            row = tx.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
            if row is not None:
                try:
                    stored = int(row[0])
                except (TypeError, ValueError):
                    stored = 0
                if stored > SCHEMA_VERSION:
                    raise BrainStoreUnavailable("schema_newer")
            if row is None:
                now = repr(time.time())
                tx.executemany(
                    "INSERT OR IGNORE INTO meta (key, value) VALUES (?, ?)",
                    [("schema_version", str(SCHEMA_VERSION)), ("write_counter", "0"), ("created_at", now)],
                )
            tx.execute("INSERT OR IGNORE INTO meta (key, value) VALUES ('write_counter', '0')")

    # -- transactions ------------------------------------------------------

    @contextlib.contextmanager
    def write(self, *, count: bool = True) -> Iterator[BrainTransaction]:
        """Opens a `BEGIN IMMEDIATE` transaction; commits on success (write_counter += 1), rolls back on error.

        A nested `write()` on the thread that holds the open transaction joins it.
        """
        me = threading.get_ident()
        if self._tx_owner == me and self._tx is not None and self._tx.active:
            yield self._tx
            return
        if self._closed:
            _bump_write_after_close()
            raise BrainLocked("brain_locked")
        with self._write_lock:
            if self._closed:
                _bump_write_after_close()
                raise BrainLocked("brain_locked")
            conn = self._writer
            try:
                conn.execute("BEGIN IMMEDIATE")
            except sqlite3.Error as exc:
                self._raise_typed(exc)
                raise
            tx = BrainTransaction(self, conn)
            self._tx_owner = me
            self._tx = tx
            try:
                try:
                    yield tx
                    if count:
                        conn.execute(
                            "UPDATE meta SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT) WHERE key='write_counter'"
                        )
                    conn.execute("COMMIT")
                except BaseException as exc:
                    with contextlib.suppress(sqlite3.Error):
                        if conn.in_transaction:
                            conn.execute("ROLLBACK")
                    if isinstance(exc, sqlite3.Error):
                        self._raise_typed(exc)
                    raise
            finally:
                tx._active = False
                self._tx_owner = None
                self._tx = None

    @staticmethod
    def _raise_typed(exc: sqlite3.Error) -> None:
        code = getattr(exc, "sqlite_errorcode", None)
        if code is not None and (int(code) & 0xFF) == SQLITE_FULL_CODE:
            raise BrainDiskFull("disk_full") from exc

    def _check_tx(self, tx: BrainTransaction) -> sqlite3.Connection:
        if not isinstance(tx, BrainTransaction) or tx._store is not self:
            raise BrainStoreError("foreign_transaction")
        return tx._c()

    # -- meta --------------------------------------------------------------

    def write_counter(self) -> int:
        """Committed write transactions so far (across processes sharing the file)."""
        rows = self._query("SELECT value FROM meta WHERE key='write_counter'")
        try:
            return int(rows[0][0]) if rows else 0
        except (TypeError, ValueError):
            return 0

    def get_meta(self, key: str, default: Any = None) -> Any:
        """Returns a meta value (string) or default."""
        rows = self._query("SELECT value FROM meta WHERE key=?", (key,))
        return rows[0][0] if rows else default

    def set_meta(self, tx: BrainTransaction, key: str, value: Any) -> None:
        """Sets a meta value (stored as text; dict/list are JSON encoded)."""
        conn = self._check_tx(tx)
        if key == "write_counter":
            raise BrainStoreError("meta_reserved_key")
        if isinstance(value, (dict, list)):
            text = json.dumps(value, ensure_ascii=False)
        elif value is None:
            text = ""
        else:
            text = str(value)
        conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, text),
        )

    def delete_meta(self, tx: BrainTransaction, key: str) -> None:
        """Removes a meta key (not write_counter or schema_version)."""
        conn = self._check_tx(tx)
        if key in ("write_counter", "schema_version"):
            raise BrainStoreError("meta_reserved_key")
        conn.execute("DELETE FROM meta WHERE key=?", (key,))

    # -- entities ----------------------------------------------------------

    _SELECT_ENTITY = "SELECT " + ", ".join(ENTITY_COLUMNS) + " FROM entities"

    @staticmethod
    def _decode_entity(row: tuple) -> dict[str, Any]:
        rec = dict(zip(ENTITY_COLUMNS, row))
        for col, default in JSON_COLUMNS.items():
            rec[col] = _json_load(rec.get(col), json.loads(default))
        return rec

    def upsert_entity_row(self, tx: BrainTransaction, row: dict[str, Any]) -> int:
        """Inserts or updates one entity row and its FTS rows; returns the new version.

        Keys are column names (`slug`, `type`, `name` required for a new row). Keys absent from
        `row` keep their stored value (defaults for a new row). JSON columns accept dict/list.
        `version` is managed here; `created_at` is kept from the stored row unless given;
        `updated_at` defaults to now. Upserting a soft-deleted slug revives it.
        """
        conn = self._check_tx(tx)
        unknown = [k for k in row if k not in ENTITY_COLUMNS]
        if unknown:
            raise BrainStoreError("unknown_column")
        slug = str(row.get("slug") or "").strip()
        if not slug:
            raise BrainStoreError("missing_slug")
        old = conn.execute(self._SELECT_ENTITY + " WHERE slug=?", (slug,)).fetchone()
        now = time.time()
        if old is None:
            if not str(row.get("type") or "").strip() or not str(row.get("name") or "").strip():
                raise BrainStoreError("missing_type_or_name")
            rec: dict[str, Any] = {**_ENTITY_DEFAULTS, "created_at": now}
            version = 1
        else:
            rec = dict(zip(ENTITY_COLUMNS, old))
            version = int(rec.get("version") or 0) + 1
            rec["deleted_at"] = None
        for key, value in row.items():
            if key in ("version",):
                continue
            rec[key] = value
        rec["slug"] = slug
        rec["type"] = str(rec.get("type") or "").strip()
        rec["name"] = str(rec.get("name") or "").strip()
        for col, default in JSON_COLUMNS.items():
            rec[col] = _json_dump(rec.get(col), default)
        for col in _BOOL_INT_COLUMNS:
            rec[col] = 1 if _truthy(rec.get(col)) else 0
        try:
            rec["tier_base"] = 1 if int(rec.get("tier_base") or 2) == 1 else 2
        except (TypeError, ValueError):
            rec["tier_base"] = 2
        for col in ("status", "summary", "ref", "sensitive_reasons"):
            val = rec.get(col)
            rec[col] = "" if val is None else str(val)
        if not rec["status"]:
            rec["status"] = "active"
        if rec.get("created_at") is None:
            rec["created_at"] = now
        if "updated_at" not in row or row.get("updated_at") is None:
            rec["updated_at"] = now
        rec["version"] = version
        cols = list(ENTITY_COLUMNS)
        placeholders = ", ".join("?" for _ in cols)
        updates = ", ".join(f"{c}=excluded.{c}" for c in cols if c != "slug")
        conn.execute(
            f"INSERT INTO entities ({', '.join(cols)}) VALUES ({placeholders}) "
            f"ON CONFLICT(slug) DO UPDATE SET {updates}",
            [rec[c] for c in cols],
        )
        self._reindex_fts(conn, slug, name=rec["name"], summary=rec["summary"])
        return version

    def _reindex_fts(
        self,
        conn: sqlite3.Connection,
        slug: str,
        *,
        name: str | None = None,
        summary: str | None = None,
        body_head: str | None = None,
        aliases_text: str | None = None,
    ) -> None:
        """Rewrites both FTS rows for slug; None arguments keep the stored value."""
        rid = _fts_rowid(slug)
        if summary is None or body_head is None:
            cur = conn.execute("SELECT summary, body_head FROM entity_fts WHERE rowid=?", (rid,)).fetchone()
            if summary is None:
                summary = cur[0] if cur else ""
            if body_head is None:
                body_head = cur[1] if cur else ""
        if name is None or aliases_text is None:
            cur = conn.execute("SELECT name, aliases FROM entity_name_fts WHERE rowid=?", (rid,)).fetchone()
            name_norm = normalize_alias(name) if name is not None else (cur[0] if cur else "")
            if aliases_text is None:
                if cur is not None:
                    aliases_text = cur[1]
                else:
                    rows = conn.execute("SELECT alias_norm FROM aliases WHERE slug=? ORDER BY rowid", (slug,)).fetchall()
                    aliases_text = " | ".join(r[0] for r in rows)
        else:
            name_norm = normalize_alias(name)
        conn.execute("DELETE FROM entity_fts WHERE rowid=?", (rid,))
        conn.execute(
            "INSERT INTO entity_fts (rowid, slug, summary, body_head) VALUES (?, ?, ?, ?)",
            (rid, slug, summary or "", body_head or ""),
        )
        conn.execute("DELETE FROM entity_name_fts WHERE rowid=?", (rid,))
        conn.execute(
            "INSERT INTO entity_name_fts (rowid, slug, name, aliases) VALUES (?, ?, ?, ?)",
            (rid, slug, name_norm or "", aliases_text or ""),
        )

    def _drop_fts(self, conn: sqlite3.Connection, slug: str) -> None:
        rid = _fts_rowid(slug)
        conn.execute("DELETE FROM entity_fts WHERE rowid=?", (rid,))
        conn.execute("DELETE FROM entity_name_fts WHERE rowid=?", (rid,))

    def set_body_head(self, tx: BrainTransaction, slug: str, text: str) -> None:
        """Sets the indexed body head (first part of the `.md` body) for a live entity."""
        conn = self._check_tx(tx)
        if conn.execute("SELECT 1 FROM entities WHERE slug=? AND deleted_at IS NULL", (slug,)).fetchone() is None:
            raise BrainStoreError("entity_not_found")
        self._reindex_fts(conn, slug, body_head=str(text or ""))

    def get_body_head(self, slug: str) -> str:
        """Returns the indexed body head or ''."""
        rows = self._query("SELECT body_head FROM entity_fts WHERE rowid=?", (_fts_rowid(slug),))
        return str(rows[0][0] or "") if rows else ""

    def get_entity(self, slug: str, include_deleted: bool = False) -> dict[str, Any] | None:
        """Returns the entity row as a dict (JSON columns decoded) or None."""
        sql = self._SELECT_ENTITY + " WHERE slug=?"
        if not include_deleted:
            sql += " AND deleted_at IS NULL"
        rows = self._query(sql, (slug,))
        return self._decode_entity(rows[0]) if rows else None

    def get_entities(self, slugs: Iterable[str], include_deleted: bool = False) -> dict[str, dict[str, Any]]:
        """Batch get_entity: returns {slug: row} for the slugs that exist."""
        wanted = list(dict.fromkeys(str(s) for s in slugs))
        out: dict[str, dict[str, Any]] = {}
        for chunk in _chunks(wanted):
            sql = self._SELECT_ENTITY + f" WHERE slug IN ({', '.join('?' for _ in chunk)})"
            if not include_deleted:
                sql += " AND deleted_at IS NULL"
            for row in self._query(sql, chunk):
                rec = self._decode_entity(row)
                out[rec["slug"]] = rec
        return out

    def delete_entity(self, tx: BrainTransaction, slug: str, *, soft: bool = True) -> bool:
        """Soft delete (sets deleted_at, drops FTS rows) or hard delete (row, aliases, rels, vectors, events)."""
        conn = self._check_tx(tx)
        exists = conn.execute("SELECT deleted_at, version FROM entities WHERE slug=?", (slug,)).fetchone()
        if exists is None:
            return False
        if soft:
            if exists[0] is not None:
                return False
            now = time.time()
            conn.execute(
                "UPDATE entities SET deleted_at=?, updated_at=?, version=version+1 WHERE slug=?",
                (now, now, slug),
            )
            self._drop_fts(conn, slug)
            return True
        conn.execute("DELETE FROM entities WHERE slug=?", (slug,))
        conn.execute("UPDATE relationships SET dst=NULL WHERE dst=?", (slug,))
        conn.execute("DELETE FROM events WHERE slug=?", (slug,))
        self._drop_fts(conn, slug)
        return True

    _ORDERS = {
        "updated_desc": "updated_at DESC, slug",
        "updated_asc": "updated_at ASC, slug",
        "created_desc": "created_at DESC, slug",
        "slug": "slug",
    }

    def _entity_filter(self, *, type: str | Iterable[str] | None, since: float | None, include_deleted: bool) -> tuple[str, list[Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if not include_deleted:
            clauses.append("deleted_at IS NULL")
        if type is not None:
            types = [type] if isinstance(type, str) else list(type)
            if not types:
                clauses.append("0")
            else:
                clauses.append(f"type IN ({', '.join('?' for _ in types)})")
                params.extend(types)
        if since is not None:
            clauses.append("updated_at >= ?")
            params.append(float(since))
        return (" WHERE " + " AND ".join(clauses)) if clauses else "", params

    def iter_entities(
        self,
        *,
        type: str | Iterable[str] | None = None,
        since: float | None = None,
        limit: int | None = None,
        offset: int = 0,
        include_deleted: bool = False,
        order: str = "updated_desc",
    ) -> Iterator[dict[str, Any]]:
        """Yields entity rows (JSON decoded). `since` filters on updated_at (epoch seconds)."""
        order_sql = self._ORDERS.get(order)
        if order_sql is None:
            raise BrainStoreError("invalid_order")
        where, params = self._entity_filter(type=type, since=since, include_deleted=include_deleted)
        sql = f"{self._SELECT_ENTITY}{where} ORDER BY {order_sql} LIMIT ? OFFSET ?"
        params.extend([int(limit) if limit is not None else -1, max(0, int(offset or 0))])
        with self._reading() as conn:
            cur = conn.execute(sql, params)
            try:
                while True:
                    batch = cur.fetchmany(256)
                    if not batch:
                        break
                    for row in batch:
                        yield self._decode_entity(row)
            finally:
                cur.close()

    def count_entities(self, *, type: str | Iterable[str] | None = None, include_deleted: bool = False) -> int:
        """Counts entities (live only unless include_deleted)."""
        where, params = self._entity_filter(type=type, since=None, include_deleted=include_deleted)
        return int(self._query(f"SELECT COUNT(*) FROM entities{where}", params)[0][0])

    @staticmethod
    def effective_tier(row: dict[str, Any], now: float | None = None) -> int:
        """Tier at read time; mirrors satz_brain._effective_entity_tier.

        Notes (note_id/mode/pinned markers) and meeting notes: tier 1 when pinned or their event time is
        within 7 days, else 2. Other types: tier 1 when pinned, else tier_base.
        """
        etype = str(row.get("type") or "").strip().lower()
        attrs = _json_load(row.get("attributes_json"), {}) if not isinstance(row.get("attributes_json"), dict) else row["attributes_json"]
        prov = _json_load(row.get("provenance_json"), {}) if not isinstance(row.get("provenance_json"), dict) else row["provenance_json"]
        attrs = attrs if isinstance(attrs, dict) else {}
        prov = prov if isinstance(prov, dict) else {}
        pinned = _truthy(row.get("pinned")) or _truthy(attrs.get("pinned")) or _truthy(prov.get("$pinned"))
        if etype in ("note", "meeting_note") and (
            etype == "meeting_note" or _truthy(row.get("pinned")) or "pinned" in attrs or "mode" in attrs or "note_id" in attrs
        ):
            if pinned:
                return 1
            ev_ts = 0.0
            for cand in (
                prov.get("$published_ts"),
                attrs.get("published_at"),
                attrs.get("event_time"),
                attrs.get("updated_at"),
                prov.get("$synced_ts"),
                attrs.get("synced_at"),
                row.get("updated_at"),
            ):
                parsed = _parse_ts(cand)
                if parsed is not None:
                    ev_ts = parsed
                    break
            cur = float(now if now is not None else time.time())
            if ev_ts > 0.0 and (cur - ev_ts) <= EFFECTIVE_TIER_RECENT_S:
                return 1
            return 2
        if pinned:
            return 1
        try:
            return 1 if int(row.get("tier_base") or 2) == 1 else 2
        except (TypeError, ValueError):
            return 2

    # -- aliases -----------------------------------------------------------

    def set_aliases(self, tx: BrainTransaction, slug: str, aliases: Iterable[str]) -> list[str]:
        """Replaces slug's aliases (normalized; display form kept); returns the stored normalized aliases."""
        conn = self._check_tx(tx)
        if conn.execute("SELECT 1 FROM entities WHERE slug=?", (slug,)).fetchone() is None:
            raise BrainStoreError("entity_not_found")
        conn.execute("DELETE FROM aliases WHERE slug=?", (slug,))
        seen: dict[str, str] = {}
        for raw in aliases or []:
            display = _WS_RE.sub(" ", unicodedata.normalize("NFC", str(raw or ""))).strip()
            norm = normalize_alias(display)
            if norm and norm not in seen:
                seen[norm] = display
        conn.executemany(
            "INSERT INTO aliases (alias_norm, slug, alias) VALUES (?, ?, ?)",
            [(norm, slug, display) for norm, display in seen.items()],
        )
        self._reindex_fts(conn, slug, aliases_text=" | ".join(seen.keys()))
        return list(seen.keys())

    def get_aliases(self, slug: str, *, normalized: bool = False) -> list[str]:
        """Returns slug's aliases in insertion order (display form unless normalized=True)."""
        rows = self._query("SELECT alias_norm, alias FROM aliases WHERE slug=? ORDER BY rowid", (slug,))
        return [r[0] if normalized or not r[1] else r[1] for r in rows]

    def resolve_alias(self, text: str) -> list[str]:
        """Slugs of live entities whose normalized alias equals normalize_alias(text)."""
        norm = normalize_alias(text)
        if not norm:
            return []
        rows = self._query(
            "SELECT a.slug FROM aliases a JOIN entities e ON e.slug=a.slug "
            "WHERE a.alias_norm=? AND e.deleted_at IS NULL ORDER BY e.updated_at DESC, a.slug",
            (norm,),
        )
        return [r[0] for r in rows]

    # -- search ------------------------------------------------------------

    def search(self, query: str, *, limit: int = 20, types: Iterable[str] | None = None) -> list[tuple[str, float]]:
        """Ranked (slug, score) for live entities, combining aliases, trigram names and summary FTS.

        Sources and weights: exact alias 10, alias prefix 5, trigram name/alias up to 4, summary/body
        bm25 up to 3, short-term (< 3 chars) LIKE on the casefolded name/aliases 2.
        """
        q = normalize_alias(query)
        if not q:
            return []
        limit = max(1, int(limit))
        cand_limit = max(50, limit * 5)
        type_list = list(types) if types is not None else None
        if type_list is not None and not type_list:
            return []
        type_sql = ""
        type_params: list[Any] = []
        if type_list is not None:
            type_sql = f" AND e.type IN ({', '.join('?' for _ in type_list)})"
            type_params = list(type_list)
        scores: dict[str, float] = {}

        def add(slug: str, score: float) -> None:
            scores[slug] = scores.get(slug, 0.0) + score

        terms = [t for t in q.split(" ") if t]
        long_terms = [t for t in terms if len(t) >= 3]
        short_terms = [t for t in terms if len(t) < 3]
        with self._reading() as conn:
            for (slug,) in conn.execute(
                "SELECT a.slug FROM aliases a JOIN entities e ON e.slug=a.slug "
                f"WHERE a.alias_norm=? AND e.deleted_at IS NULL{type_sql} LIMIT ?",
                [q, *type_params, cand_limit],
            ):
                add(slug, 10.0)
            prefix_hits: set[str] = set()
            for (slug,) in conn.execute(
                "SELECT DISTINCT a.slug FROM aliases a JOIN entities e ON e.slug=a.slug "
                f"WHERE a.alias_norm > ? AND a.alias_norm < ? AND e.deleted_at IS NULL{type_sql} LIMIT ?",
                [q, q + "\U0010ffff", *type_params, cand_limit],
            ):
                prefix_hits.add(slug)
            for slug in prefix_hits:
                add(slug, 5.0)
            if long_terms:
                match = " OR ".join(_fts_quote(t) for t in long_terms)
                with contextlib.suppress(sqlite3.OperationalError):
                    for slug, rank in conn.execute(
                        "SELECT f.slug, bm25(entity_name_fts, 0.0, 2.0, 1.0) AS r FROM entity_name_fts f "
                        "JOIN entities e ON e.slug=f.slug "
                        f"WHERE entity_name_fts MATCH ? AND e.deleted_at IS NULL{type_sql} ORDER BY r LIMIT ?",
                        [match, *type_params, cand_limit],
                    ):
                        s = max(0.0, -float(rank))
                        add(slug, 1.0 + 3.0 * s / (s + 1.0))
            fts_terms = [t for t in terms if any(ch.isalnum() for ch in t)]
            if fts_terms:
                match = " OR ".join(_fts_quote(t) + "*" for t in fts_terms)
                with contextlib.suppress(sqlite3.OperationalError):
                    for slug, rank in conn.execute(
                        "SELECT f.slug, bm25(entity_fts, 0.0, 1.0, 0.5) AS r FROM entity_fts f "
                        "JOIN entities e ON e.slug=f.slug "
                        f"WHERE entity_fts MATCH ? AND e.deleted_at IS NULL{type_sql} ORDER BY r LIMIT ?",
                        [match, *type_params, cand_limit],
                    ):
                        s = max(0.0, -float(rank))
                        add(slug, 0.5 + 2.5 * s / (s + 1.0))
            for term in short_terms:
                pat = "%" + _like_escape(term) + "%"
                for (slug,) in conn.execute(
                    "SELECT f.slug FROM entity_name_fts f JOIN entities e ON e.slug=f.slug "
                    f"WHERE (f.name LIKE ? ESCAPE '\\' OR f.aliases LIKE ? ESCAPE '\\') AND e.deleted_at IS NULL{type_sql} LIMIT ?",
                    [pat, pat, *type_params, SHORT_TERM_LIKE_LIMIT],
                ):
                    add(slug, 2.0)
        ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
        return [(slug, round(score, 6)) for slug, score in ranked[:limit]]

    # -- relationships -----------------------------------------------------

    def _resolve_target(self, conn: sqlite3.Connection, text: str) -> str | None:
        """Resolves target text to a live slug: exact slug, else a unique normalized alias, else None."""
        raw = str(text or "").strip()
        if not raw:
            return None
        if conn.execute("SELECT 1 FROM entities WHERE slug=? AND deleted_at IS NULL", (raw,)).fetchone():
            return raw
        norm = normalize_alias(raw)
        rows = conn.execute(
            "SELECT DISTINCT a.slug FROM aliases a JOIN entities e ON e.slug=a.slug "
            "WHERE a.alias_norm=? AND e.deleted_at IS NULL LIMIT 2",
            (norm,),
        ).fetchall()
        # Names resolve only through aliases (callers include the name in the alias list).
        return rows[0][0] if len(rows) == 1 else None

    def _rel_params(self, conn: sqlite3.Connection, src: str, rel: dict[str, Any], source: str, now: float, created: float | None) -> tuple:
        rtype = str(rel.get("type") or "").strip() or "relates_to"
        target = str(rel.get("target") if rel.get("target") is not None else (rel.get("dst_text") or rel.get("dst") or "")).strip()
        if not target:
            raise BrainStoreError("relationship_missing_target")
        dst = rel.get("dst")
        dst = str(dst).strip() if dst else None
        if dst is None:
            dst = self._resolve_target(conn, target)
        conf = rel.get("confidence")
        try:
            conf = float(conf) if conf is not None else None
        except (TypeError, ValueError):
            conf = None
        meta = rel.get("metadata")
        if meta is None:
            meta = rel.get("metadata_json")
        rel_source = str(rel.get("source") or source or "")

        def opt(key: str) -> str | None:
            val = rel.get(key)
            return None if val is None or val == "" else str(val)

        return (
            src,
            rtype,
            dst,
            target,
            opt("since"),
            opt("until"),
            opt("role"),
            _json_dump(meta, "{}"),
            rel_source,
            conf,
            created if created is not None else now,
            now,
        )

    _REL_INSERT = (
        "INSERT INTO relationships (src, type, dst, dst_text, since, until, role, metadata_json, source, confidence, "
        "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(src, type, dst_text) DO UPDATE SET dst=excluded.dst, since=excluded.since, until=excluded.until, "
        "role=excluded.role, metadata_json=excluded.metadata_json, source=excluded.source, "
        "confidence=excluded.confidence, updated_at=excluded.updated_at"
    )

    def set_relationships(self, tx: BrainTransaction, src: str, rels: list[dict[str, Any]], *, source: str = "") -> int:
        """Replaces every relationship row of src; `source` stamps rows lacking their own. Returns row count.

        Rel keys: type, target (text, required), dst (slug or None: resolved now when possible), since,
        until, role, metadata, confidence. Duplicates by (type, target) keep the last one; created_at of
        surviving rows is kept.
        """
        conn = self._check_tx(tx)
        if conn.execute("SELECT 1 FROM entities WHERE slug=?", (src,)).fetchone() is None:
            raise BrainStoreError("entity_not_found")
        created = {
            (r[0], r[1]): r[2]
            for r in conn.execute("SELECT type, dst_text, created_at FROM relationships WHERE src=?", (src,))
        }
        conn.execute("DELETE FROM relationships WHERE src=?", (src,))
        now = time.time()
        params = []
        for rel in rels or []:
            p = self._rel_params(conn, src, rel, source, now, None)
            params.append(p[:10] + (created.get((p[1], p[3]), now), now))
        conn.executemany(self._REL_INSERT, params)
        return int(conn.execute("SELECT COUNT(*) FROM relationships WHERE src=?", (src,)).fetchone()[0])

    def add_relationship(self, tx: BrainTransaction, src: str, rel: dict[str, Any], *, source: str = "") -> None:
        """Inserts or updates one relationship row keyed by (src, type, target)."""
        conn = self._check_tx(tx)
        if conn.execute("SELECT 1 FROM entities WHERE slug=?", (src,)).fetchone() is None:
            raise BrainStoreError("entity_not_found")
        conn.execute(self._REL_INSERT, self._rel_params(conn, src, rel, source, time.time(), None))

    def delete_relationship(self, tx: BrainTransaction, src: str, type: str, target: str) -> bool:
        """Deletes one relationship row; True when it existed."""
        conn = self._check_tx(tx)
        cur = conn.execute("DELETE FROM relationships WHERE src=? AND type=? AND dst_text=?", (src, type, str(target)))
        return cur.rowcount > 0

    @staticmethod
    def _decode_rel(row: tuple, direction: str) -> dict[str, Any]:
        return {
            "src": row[0],
            "type": row[1],
            "dst": row[2],
            "target": row[3],
            "since": row[4],
            "until": row[5],
            "role": row[6],
            "metadata": _json_load(row[7], {}),
            "source": row[8],
            "confidence": row[9],
            "created_at": row[10],
            "updated_at": row[11],
            "direction": direction,
        }

    def get_relationships(self, slug: str, *, direction: str = "out", type: str | None = None) -> list[dict[str, Any]]:
        """Relationship rows from slug ("out"), into slug ("in", resolved dst only) or both."""
        if direction not in ("out", "in", "both"):
            raise BrainStoreError("invalid_direction")
        cols = "src, type, dst, dst_text, since, until, role, metadata_json, source, confidence, created_at, updated_at"
        out: list[dict[str, Any]] = []
        tsql = " AND type=?" if type else ""
        tparams = [type] if type else []
        if direction in ("out", "both"):
            for row in self._query(f"SELECT {cols} FROM relationships WHERE src=?{tsql} ORDER BY type, dst_text", [slug, *tparams]):
                out.append(self._decode_rel(row, "out"))
        if direction in ("in", "both"):
            for row in self._query(f"SELECT {cols} FROM relationships WHERE dst=?{tsql} ORDER BY type, src", [slug, *tparams]):
                out.append(self._decode_rel(row, "in"))
        return out

    def count_relationships(self) -> int:
        """Total relationship rows."""
        return int(self._query("SELECT COUNT(*) FROM relationships")[0][0])

    def resolve_relationship_targets(self, tx: BrainTransaction) -> int:
        """Resolves dst for rows with dst NULL through slugs and aliases; returns rows resolved."""
        conn = self._check_tx(tx)
        texts = [r[0] for r in conn.execute("SELECT DISTINCT dst_text FROM relationships WHERE dst IS NULL")]
        resolved = 0
        for text in texts:
            slug = self._resolve_target(conn, text)
            if slug is None:
                continue
            cur = conn.execute("UPDATE relationships SET dst=? WHERE dst IS NULL AND dst_text=?", (slug, text))
            resolved += max(0, cur.rowcount)
        return resolved

    # -- events ------------------------------------------------------------

    def append_event(
        self,
        tx: BrainTransaction,
        slug: str,
        type: str,
        actor: str,
        summary: str = "",
        changes: Any = None,
        correlation_id: str | None = None,
        *,
        ts: float | None = None,
    ) -> int:
        """Appends an event row and returns its id. `ts` defaults to now (migration passes the original time)."""
        conn = self._check_tx(tx)
        cur = conn.execute(
            "INSERT INTO events (slug, ts, type, actor, summary, changes_json, correlation_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                slug,
                float(ts) if ts is not None else time.time(),
                str(type or ""),
                str(actor or ""),
                str(summary or ""),
                _json_dump(changes, "[]"),
                correlation_id,
            ),
        )
        return int(cur.lastrowid or 0)

    def get_events(self, slug: str, limit: int = 12) -> list[dict[str, Any]]:
        """Newest-first events for slug."""
        rows = self._query(
            "SELECT id, slug, ts, type, actor, summary, changes_json, correlation_id FROM events "
            "WHERE slug=? ORDER BY ts DESC, id DESC LIMIT ?",
            (slug, max(0, int(limit))),
        )
        return [
            {
                "id": r[0],
                "slug": r[1],
                "ts": r[2],
                "type": r[3],
                "actor": r[4],
                "summary": r[5],
                "changes": _json_load(r[6], []),
                "correlation_id": r[7],
            }
            for r in rows
        ]

    # -- proposals ---------------------------------------------------------

    def put_proposal(self, tx: BrainTransaction, id: str, payload: Any, *, status: str = "pending") -> None:
        """Inserts or replaces a proposal payload (created_at kept on replace)."""
        conn = self._check_tx(tx)
        conn.execute(
            "INSERT INTO proposals (id, created_at, payload_json, status) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET payload_json=excluded.payload_json, status=excluded.status",
            (str(id), time.time(), json.dumps(payload, ensure_ascii=False, default=str), str(status)),
        )

    @staticmethod
    def _decode_proposal(row: tuple) -> dict[str, Any]:
        return {"id": row[0], "created_at": row[1], "payload": _json_load(row[2], None), "status": row[3]}

    def get_proposal(self, id: str) -> dict[str, Any] | None:
        """Returns {id, created_at, payload, status} or None."""
        rows = self._query("SELECT id, created_at, payload_json, status FROM proposals WHERE id=?", (str(id),))
        return self._decode_proposal(rows[0]) if rows else None

    def list_proposals(self, status: str | None = "pending") -> list[dict[str, Any]]:
        """Proposals with that status (all when None), oldest first."""
        if status is None:
            rows = self._query("SELECT id, created_at, payload_json, status FROM proposals ORDER BY created_at, id")
        else:
            rows = self._query(
                "SELECT id, created_at, payload_json, status FROM proposals WHERE status=? ORDER BY created_at, id",
                (str(status),),
            )
        return [self._decode_proposal(r) for r in rows]

    def set_proposal_status(self, tx: BrainTransaction, id: str, status: str) -> bool:
        """Sets a proposal's status; True when it existed."""
        conn = self._check_tx(tx)
        return conn.execute("UPDATE proposals SET status=? WHERE id=?", (str(status), str(id))).rowcount > 0

    def delete_proposal(self, tx: BrainTransaction, id: str) -> bool:
        """Deletes a proposal; True when it existed."""
        conn = self._check_tx(tx)
        return conn.execute("DELETE FROM proposals WHERE id=?", (str(id),)).rowcount > 0

    # -- vectors -----------------------------------------------------------

    @staticmethod
    def quantize_vector(vec: Any) -> tuple[bytes, float, int]:
        """L2-normalizes and quantizes to int8 with a per-vector scale; returns (blob, scale, dim)."""
        arr = np.asarray(vec, dtype=np.float32).reshape(-1)
        if arr.size == 0 or not np.all(np.isfinite(arr)):
            raise BrainStoreError("invalid_vector")
        norm = float(np.linalg.norm(arr))
        if norm <= 0.0:
            raise BrainStoreError("invalid_vector")
        arr = arr / norm
        peak = float(np.max(np.abs(arr)))
        scale = peak / 127.0 if peak > 0 else 1.0
        q = np.clip(np.rint(arr / scale), -127, 127).astype(np.int8)
        return q.tobytes(), scale, int(arr.size)

    @staticmethod
    def dequantize_vector(blob: bytes, scale: float, dim: int) -> np.ndarray:
        """int8 blob back to an L2-normalized float32 vector."""
        q = np.frombuffer(blob, dtype=np.int8, count=int(dim)).astype(np.float32)
        arr = q * np.float32(scale)
        norm = float(np.linalg.norm(arr))
        return arr / norm if norm > 0 else arr

    def put_vector(self, tx: BrainTransaction, slug: str, model_id: str, text_sha256: str, vec: Any) -> None:
        """Stores (or replaces) slug's vector for model_id."""
        conn = self._check_tx(tx)
        blob, scale, dim = self.quantize_vector(vec)
        conn.execute(
            "INSERT INTO entity_vectors (slug, model_id, text_sha256, dim, scale, vec) VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(slug, model_id) DO UPDATE SET text_sha256=excluded.text_sha256, dim=excluded.dim, "
            "scale=excluded.scale, vec=excluded.vec",
            (slug, str(model_id), str(text_sha256), dim, scale, sqlite3.Binary(blob)),
        )

    def get_vectors(self, model_id: str, slugs: Iterable[str] | None = None) -> dict[str, tuple[str, np.ndarray]]:
        """{slug: (text_sha256, float32 normalized vector)} for model_id (optionally only these slugs)."""
        out: dict[str, tuple[str, np.ndarray]] = {}
        sql = "SELECT slug, text_sha256, dim, scale, vec FROM entity_vectors WHERE model_id=?"
        if slugs is None:
            batches: list[list[Any]] = [[str(model_id)]]
            sqls = [sql]
        else:
            wanted = list(dict.fromkeys(str(s) for s in slugs))
            if not wanted:
                return out
            batches = [[str(model_id), *chunk] for chunk in _chunks(wanted)]
            sqls = [sql + f" AND slug IN ({', '.join('?' for _ in b[1:])})" for b in batches]
        for stmt, params in zip(sqls, batches):
            for slug, sha, dim, scale, blob in self._query(stmt, params):
                out[slug] = (sha, self.dequantize_vector(blob, scale, dim))
        return out

    def missing_or_stale_vectors(self, model_id: str, wanted: dict[str, str]) -> list[str]:
        """Slugs in `wanted` ({slug: text_sha256}) with no vector for model_id or a different text hash."""
        if not wanted:
            return []
        have: dict[str, str] = {}
        keys = list(wanted.keys())
        for chunk in _chunks(keys):
            for slug, sha in self._query(
                f"SELECT slug, text_sha256 FROM entity_vectors WHERE model_id=? AND slug IN ({', '.join('?' for _ in chunk)})",
                [str(model_id), *chunk],
            ):
                have[slug] = sha
        return [s for s in keys if have.get(s) != wanted[s]]

    def delete_vectors(self, tx: BrainTransaction, model_id: str | None = None) -> int:
        """Deletes vectors (all, or one model_id); returns rows deleted."""
        conn = self._check_tx(tx)
        if model_id is None:
            cur = conn.execute("DELETE FROM entity_vectors")
        else:
            cur = conn.execute("DELETE FROM entity_vectors WHERE model_id=?", (str(model_id),))
        return max(0, cur.rowcount)

    # -- integrity, diagnostics, backup ------------------------------------

    def _fresh_read(self, sql: str) -> list[tuple]:
        """Runs one read on a short-lived connection.

        PRAGMA quick_check/integrity_check also verify the FTS5 tables, and on a long-lived reader connection
        FTS5's cached index structure can lag the committed data, which reports a false checksum mismatch.
        """
        self._ensure_open()
        conn = self._open_connection(writer=False)
        try:
            return conn.execute(sql).fetchall()
        finally:
            conn.close()

    def quick_check(self) -> bool:
        """PRAGMA quick_check == ok."""
        rows = self._fresh_read("PRAGMA quick_check")
        return len(rows) == 1 and str(rows[0][0]).lower() == "ok"

    def integrity_check(self) -> bool:
        """PRAGMA integrity_check == ok (plus FTS5 integrity-check on both FTS tables)."""
        rows = self._fresh_read("PRAGMA integrity_check")
        if not (len(rows) == 1 and str(rows[0][0]).lower() == "ok"):
            return False
        try:
            with self.write(count=False) as tx:
                tx.execute("INSERT INTO entity_fts(entity_fts) VALUES('integrity-check')")
                tx.execute("INSERT INTO entity_name_fts(entity_name_fts) VALUES('integrity-check')")
        except sqlite3.DatabaseError:
            return False
        return True

    def db_size_bytes(self) -> int:
        """Main file plus WAL size in bytes."""
        total = 0
        for suffix in ("", "-wal"):
            with contextlib.suppress(OSError):
                total += os.path.getsize(str(self.db_path) + suffix)
        return total

    def audit_relationships(self) -> dict[str, int]:
        """Relationship and file audit (v0.48 M4, plan v2 §3): counts only.

        - unresolved_targets: edges whose target text matches no entity (orphans);
        - dangling_targets: edges pointing at a deleted or missing entity;
        - self_loops and duplicate_edges (same source, type and target entity under different target texts);
        - entities_without_file: live entities with no Markdown file reference.
        """
        def one(sql: str) -> int:
            rows = self.query(sql)
            return int(rows[0][0] or 0) if rows else 0

        return {
            "relationships": one("SELECT COUNT(*) FROM relationships"),
            "unresolved_targets": one("SELECT COUNT(*) FROM relationships WHERE dst IS NULL"),
            "dangling_targets": one(
                "SELECT COUNT(*) FROM relationships r LEFT JOIN entities e ON e.slug = r.dst "
                "WHERE r.dst IS NOT NULL AND (e.slug IS NULL OR e.deleted_at IS NOT NULL)"
            ),
            "self_loops": one("SELECT COUNT(*) FROM relationships WHERE dst IS NOT NULL AND dst = src"),
            "duplicate_edges": one(
                "SELECT COALESCE(SUM(c - 1), 0) FROM (SELECT COUNT(*) AS c FROM relationships "
                "WHERE dst IS NOT NULL GROUP BY src, type, dst HAVING COUNT(*) > 1)"
            ),
            "entities_without_file": one("SELECT COUNT(*) FROM entities WHERE deleted_at IS NULL AND ref = ''"),
        }

    def diagnostics(self) -> dict[str, Any]:
        """Counts only (never names or slugs). Works after close (reports closed=True, no counts)."""
        base: dict[str, Any] = {
            "closed": self._closed,
            "journal_mode": self.journal_mode,
            "journal_mode_requested": self._requested_journal_mode,
            "schema_version": SCHEMA_VERSION,
            "db_size_bytes": self.db_size_bytes(),
            "write_after_close": write_after_close_count(),
        }
        if self._closed:
            return base
        try:
            with self._reading() as conn:
                one = lambda sql: int(conn.execute(sql).fetchone()[0])  # noqa: E731
                base.update(
                    {
                        "entities": one("SELECT COUNT(*) FROM entities WHERE deleted_at IS NULL"),
                        "entities_deleted": one("SELECT COUNT(*) FROM entities WHERE deleted_at IS NOT NULL"),
                        "relationships": one("SELECT COUNT(*) FROM relationships"),
                        "relationships_unresolved": one("SELECT COUNT(*) FROM relationships WHERE dst IS NULL"),
                        "events": one("SELECT COUNT(*) FROM events"),
                        "vectors": one("SELECT COUNT(*) FROM entity_vectors"),
                        "proposals": one("SELECT COUNT(*) FROM proposals"),
                        "proposals_pending": one("SELECT COUNT(*) FROM proposals WHERE status='pending'"),
                        "sensitive": one("SELECT COUNT(*) FROM entities WHERE deleted_at IS NULL AND sensitive=1"),
                        "private": one("SELECT COUNT(*) FROM entities WHERE deleted_at IS NULL AND private=1"),
                    }
                )
                sv = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
                wc = conn.execute("SELECT value FROM meta WHERE key='write_counter'").fetchone()
                base["schema_version"] = int(sv[0]) if sv else SCHEMA_VERSION
                base["write_counter"] = int(wc[0]) if wc else 0
        except BrainLocked:
            base["closed"] = True
        return base

    def backup_to(self, path: Path | str, *, strip_vectors: bool = False) -> Path:
        """Online consistent snapshot into `path` (single file, journal_mode=DELETE); optionally without vectors."""
        self._ensure_open()
        dest = Path(path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        for suffix in ("", "-wal", "-shm", "-journal"):
            with contextlib.suppress(OSError):
                os.remove(str(dest) + suffix)
        src = self._open_connection(writer=False)
        try:
            dst = sqlite3.connect(str(dest), isolation_level=None)
            try:
                src.backup(dst)
                dst.execute("PRAGMA journal_mode=DELETE")
                if strip_vectors:
                    dst.execute("DELETE FROM entity_vectors")
                    dst.execute("VACUUM")
            finally:
                dst.close()
        finally:
            src.close()
        return dest

    # -- bundle merge (v0.48 M7, plan v2 §2.7) ------------------------------

    def merge_from(
        self,
        snapshot_path: Path | str,
        *,
        now: float | None = None,
        winners: list[str] | None = None,
    ) -> dict[str, int]:
        """Row-level merge of a `.satzprofile` graph snapshot file into this store; returns counts only.

        The snapshot opens as its own (unshared) instance and is only read. A live snapshot entity wins when it is
        missing locally or when min(its updated_at, now + 300 s) is newer than the local updated_at at second
        precision (ties keep the local row). Winners get the row (md_* fingerprints left NULL for the caller to
        refresh), aliases, body head and a relationship union keyed by (src, type, target text) where the newer row
        wins. Events (deduped by slug, ts, type, actor) and proposals (by id) are unioned for every entity present
        locally. Vectors are never imported. A future stamp beyond the window is stored as `now`.
        `winners`, when given, receives the winning slugs (in-process only, never logged).
        """
        self._ensure_open()
        snap_path = Path(snapshot_path)
        with contextlib.suppress(OSError):
            if snap_path.exists() and self.db_path.exists() and os.path.samefile(snap_path, self.db_path):
                raise BrainStoreError("merge_self")
        cur_now = float(now if now is not None else time.time())
        horizon = cur_now + MERGE_CLOCK_SKEW_S
        counts: dict[str, int] = {
            "entities_added": 0,
            "entities_updated": 0,
            "entities_kept_local": 0,
            "relationships_merged": 0,
            "events_added": 0,
            "proposals_added": 0,
            "clamped_future": 0,
            "ref_conflicts": 0,
        }
        src = BrainStore(snap_path.parent, db_path=snap_path, journal_mode="delete")
        try:
            data = src.load_all(include_relationships=True)
            body_heads = {str(r[0]): str(r[1] or "") for r in src.query("SELECT slug, body_head FROM entity_fts")}
            snap_events = src.query(
                "SELECT slug, ts, type, actor, summary, changes_json, correlation_id FROM events ORDER BY ts, id"
            )
            snap_proposals = src.query("SELECT id, created_at, payload_json, status FROM proposals ORDER BY created_at, id")
        finally:
            src.close()

        def stamp(raw: Any) -> tuple[float, float, bool]:
            """(comparison time, stored time, clamped) for one incoming updated_at."""
            try:
                val = float(raw or 0.0)
            except (TypeError, ValueError):
                val = 0.0
            if not math.isfinite(val) or val < 0:
                val = 0.0
            if val > horizon:
                return horizon, cur_now, True
            return val, val, False

        snap_entities: list[dict[str, Any]] = list(data["entities"])
        local = self.get_entities([e["slug"] for e in snap_entities], include_deleted=True)
        plan: list[tuple[dict[str, Any], float]] = []
        for row in snap_entities:
            cmp_ts, store_ts, clamped = stamp(row.get("updated_at"))
            if clamped:
                counts["clamped_future"] += 1
            loc = local.get(row["slug"])
            if loc is None or int(cmp_ts) > int(float(loc.get("updated_at") or 0.0)):
                plan.append((row, store_ts))
                counts["entities_added" if loc is None else "entities_updated"] += 1
            else:
                counts["entities_kept_local"] += 1

        skip_cols = ("version", "md_mtime_ns", "md_size", "md_sha256", "deleted_at")
        for start in range(0, len(plan), MERGE_CHUNK):
            with self.write() as tx:
                conn = self._check_tx(tx)
                for row, store_ts in plan[start : start + MERGE_CHUNK]:
                    slug = row["slug"]
                    loc = local.get(slug)
                    rec = {c: row.get(c) for c in ENTITY_COLUMNS if c not in skip_cols}
                    rec["md_mtime_ns"] = rec["md_size"] = rec["md_sha256"] = None
                    rec["updated_at"] = store_ts
                    created = [float(v) for v in (row.get("created_at"), (loc or {}).get("created_at")) if v]
                    rec["created_at"] = min(created) if created else store_ts
                    ref = str(rec.get("ref") or "")
                    if ref and conn.execute(
                        "SELECT 1 FROM entities WHERE ref <> '' AND lower(ref) = lower(?) AND slug <> ? "
                        "AND deleted_at IS NULL LIMIT 1",
                        (ref, slug),
                    ).fetchone():
                        counts["ref_conflicts"] += 1
                        rec["ref"] = str((loc or {}).get("ref") or "") if loc and loc.get("deleted_at") is None else ""
                    self.upsert_entity_row(tx, rec)
                    self.set_aliases(tx, slug, data["aliases"].get(slug) or [rec.get("name") or slug])
                    self.set_body_head(tx, slug, body_heads.get(slug, ""))

        with self.write() as tx:
            conn = self._check_tx(tx)
            for row, _ts in plan:
                slug = row["slug"]
                local_rels = {
                    (str(r[0]), str(r[1])): float(r[2] or 0.0)
                    for r in conn.execute("SELECT type, dst_text, updated_at FROM relationships WHERE src=?", (slug,))
                }
                for rel in data["relationships"].get(slug, []):
                    cmp_ts, store_ts, _clamped = stamp(rel.get("updated_at"))
                    key = (str(rel.get("type") or ""), str(rel.get("target") or ""))
                    if key in local_rels and int(cmp_ts) <= int(local_rels[key]):
                        continue
                    payload = {k: rel.get(k) for k in ("type", "target", "since", "until", "role", "metadata", "confidence")}
                    created_at = rel.get("created_at")
                    conn.execute(
                        self._REL_INSERT,
                        self._rel_params(
                            conn,
                            slug,
                            payload,
                            str(rel.get("source") or ""),
                            store_ts,
                            float(created_at) if created_at else None,
                        ),
                    )
                    counts["relationships_merged"] += 1

            present: set[str] = set()
            ev_slugs = list(dict.fromkeys(str(e[0]) for e in snap_events))
            for start in range(0, len(ev_slugs), 500):
                chunk = ev_slugs[start : start + 500]
                marks = ", ".join("?" for _ in chunk)
                present.update(str(r[0]) for r in conn.execute(f"SELECT slug FROM entities WHERE slug IN ({marks})", chunk))
            seen: set[tuple[str, float, str, str]] = set()
            present_list = sorted(present)
            for start in range(0, len(present_list), 500):
                chunk = present_list[start : start + 500]
                marks = ", ".join("?" for _ in chunk)
                for r in conn.execute(f"SELECT slug, ts, type, actor FROM events WHERE slug IN ({marks})", chunk):
                    seen.add((str(r[0]), float(r[1]), str(r[2]), str(r[3])))
            for slug, ts, etype, actor, summary, changes_json, correlation_id in snap_events:
                key = (str(slug), float(ts), str(etype), str(actor))
                if key[0] not in present or key in seen:
                    continue
                seen.add(key)
                self.append_event(tx, key[0], key[2], key[3], str(summary or ""), changes_json, correlation_id, ts=key[1])
                counts["events_added"] += 1

            for pid, created_at, payload_json, status in snap_proposals:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO proposals (id, created_at, payload_json, status) VALUES (?, ?, ?, ?)",
                    (str(pid), float(created_at or cur_now), str(payload_json or "null"), str(status or "pending")),
                )
                counts["proposals_added"] += max(0, cur.rowcount)

            if plan:
                self.resolve_relationship_targets(tx)
            if plan or counts["events_added"] or counts["proposals_added"]:
                stamp_now = repr(time.time())
                for meta_key in META_DIRTY_KEYS.values():
                    conn.execute("INSERT OR IGNORE INTO meta (key, value) VALUES (?, ?)", (meta_key, stamp_now))
        if winners is not None:
            winners.extend(row["slug"] for row, _ts in plan)
        return counts


# ---------------------------------------------------------------------------
# Maintenance worker (plan 2.10): debounced mirror flushes
# ---------------------------------------------------------------------------

MIRROR_KINDS: tuple[str, ...] = ("brain_md", "registry")
META_DIRTY_KEYS: dict[str, str] = {"brain_md": "brain_md_dirty_since", "registry": "mirror_dirty_since"}

MirrorFlusher = Callable[[str], Any]


class BrainMaintenanceWorker:
    """One daemon thread per open store: regenerates BRAIN.md (2 s after the last write, at most every 10 s) and the
    registry.yaml mirror (at most every 60 s) while their dirty flags are set in `meta`.

    It starts lazily on the first `notify_write()`, yields while `store.foreground_active()`, and stops on
    `BrainStore.close_dir`/`close`. `flush()` runs the flushes now on the caller's thread. Status is counts and
    ages only.
    """

    BRAIN_MD_DEBOUNCE_S = 2.0
    BRAIN_MD_MIN_INTERVAL_S = 10.0
    REGISTRY_DEBOUNCE_S = 2.0
    REGISTRY_MIN_INTERVAL_S = 60.0
    FOREGROUND_POLL_S = 0.25
    ERROR_BACKOFF_S = 5.0

    def __init__(self, store: BrainStore, flusher: "MirrorFlusher | None" = None) -> None:
        self._store = store
        self.flusher = flusher
        self._cond = threading.Condition()
        self._flush_lock = threading.RLock()
        self._stopped = False
        self._thread: threading.Thread | None = None
        self._last_write = 0.0
        self._last_flush: dict[str, float] = {k: 0.0 for k in MIRROR_KINDS}
        self._flush_count: dict[str, int] = {k: 0 for k in MIRROR_KINDS}
        self._errors = 0
        self._last_error_code = ""
        self._yields = 0

    @property
    def running(self) -> bool:
        """True while the daemon thread is alive."""
        return self._thread is not None and self._thread.is_alive()

    def notify_write(self) -> None:
        """Records a write (mirrors are dirty) and starts the thread on first use."""
        with self._cond:
            if self._stopped:
                return
            self._last_write = time.monotonic()
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="satz-brain-maintenance", daemon=True)
                self._thread.start()
            self._cond.notify_all()

    def stop(self, timeout: float = 2.0) -> None:
        """Stops the thread (joins briefly unless called from the worker itself)."""
        with self._cond:
            self._stopped = True
            self._cond.notify_all()
            th = self._thread
        if th is not None and th is not threading.current_thread() and th.is_alive():
            th.join(timeout)

    def _dirty_kinds(self) -> list[str]:
        try:
            rows = self._store.query(
                "SELECT key FROM meta WHERE key IN (?, ?) AND value <> ''",
                (META_DIRTY_KEYS["brain_md"], META_DIRTY_KEYS["registry"]),
            )
        except BrainLocked:
            raise
        except sqlite3.Error:
            return []
        keys = {r[0] for r in rows}
        return [k for k in MIRROR_KINDS if META_DIRTY_KEYS[k] in keys]

    def _due_at(self, kind: str) -> float:
        if kind == "brain_md":
            return max(self._last_write + self.BRAIN_MD_DEBOUNCE_S, self._last_flush[kind] + self.BRAIN_MD_MIN_INTERVAL_S)
        return max(self._last_write + self.REGISTRY_DEBOUNCE_S, self._last_flush[kind] + self.REGISTRY_MIN_INTERVAL_S)

    def _run(self) -> None:
        backoff_until = 0.0
        while True:
            with self._cond:
                if self._stopped:
                    return
            try:
                dirty = self._dirty_kinds()
            except BrainLocked:
                return
            now = time.monotonic()
            if not dirty:
                with self._cond:
                    if self._stopped:
                        return
                    self._cond.wait(30.0)
                continue
            due = {k: max(self._due_at(k), backoff_until) for k in dirty}
            kind = min(due, key=lambda k: due[k])
            wait_s = due[kind] - now
            if wait_s > 0:
                with self._cond:
                    if self._stopped:
                        return
                    self._cond.wait(min(wait_s, 30.0))
                continue
            if self._store.foreground_active():
                self._yields += 1
                with self._cond:
                    if self._stopped:
                        return
                    self._cond.wait(self.FOREGROUND_POLL_S)
                continue
            try:
                self._flush_one(kind)
            except BrainLocked:
                return
            except Exception as exc:  # codes only, never content
                self._errors += 1
                self._last_error_code = type(exc).__name__
                backoff_until = time.monotonic() + self.ERROR_BACKOFF_S
                self._last_flush[kind] = time.monotonic()

    def _flush_one(self, kind: str) -> None:
        flusher = self.flusher
        if flusher is None:
            self._last_flush[kind] = time.monotonic()
            return
        with self._flush_lock:
            flusher(kind)
            self._last_flush[kind] = time.monotonic()
            self._flush_count[kind] += 1

    def flush(self, kinds: Iterable[str] = MIRROR_KINDS) -> dict[str, bool]:
        """Flushes the given mirrors now on this thread; returns {kind: flushed}."""
        out: dict[str, bool] = {}
        for kind in kinds:
            if kind not in MIRROR_KINDS:
                raise BrainStoreError("invalid_mirror_kind")
            self._flush_one(kind)
            out[kind] = self.flusher is not None
        return out

    def status(self) -> dict[str, Any]:
        """Counts and ages only."""
        now = time.monotonic()
        return {
            "running": self.running,
            "stopped": self._stopped,
            "flushes": dict(self._flush_count),
            "last_flush_age_s": {
                k: (round(now - v, 1) if v > 0 else None) for k, v in self._last_flush.items()
            },
            "errors": self._errors,
            "last_error_code": self._last_error_code,
            "foreground_yields": self._yields,
        }


__all__ = [
    "SCHEMA_VERSION",
    "BrainMaintenanceWorker",
    "MIRROR_KINDS",
    "ACCOUNT_PROVIDER_EXPR",
    "ACCOUNT_PROVIDER_NAME_EXPR",
    "META_DIRTY_KEYS",
    "DB_FILENAME",
    "BrainLocked",
    "BrainStoreUnavailable",
    "BrainStoreError",
    "BrainDiskFull",
    "BrainStore",
    "BrainTransaction",
    "capability_check",
    "normalize_alias",
    "slugify_unicode",
    "ascii_file_stem",
    "write_after_close_count",
]
