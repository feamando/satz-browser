"""One-time legacy Brain to graph store migration (v0.48 M3, plan v2 §2.4).

Legacy layout: `brain/registry.yaml` (`brain://registry/v2`) plus one Markdown file per entity. The migration builds
`brain/brain_graph.sqlite.migrating` from it, verifies the result against the legacy data, then atomically renames
it to `brain_graph.sqlite`. The legacy files are never modified: a backup copy is taken first, any failure deletes
the `.migrating` file, and the profile keeps using the legacy backend until the next attempt.

Everything this module returns, logs or persists is counts, buckets, timestamps and stable codes. Entity names,
slugs, aliases, paths and exception text never leave it.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator

import satz_brain_store as bstore

BACKUP_PREFIX = ".backup-0.48-"
STATE_FILE = ".migration_state.json"
LOCK_FILE = ".migrate.lock"
DB_NAME = "brain_graph.sqlite"
MIGRATING_SUFFIX = ".migrating"
BACKUP_KEEP_DAYS = 30
MAX_SAME_FAILURES = 3
BATCH = 200
_SKIP_DIRS = ("Notes/versions", "Notes/assets", ".trash")
_ENTITY_DIRS = (
    "Entities", "Projects", "Notes", "Decisions", "News", "Sources", "Skills",
)

ProgressFn = Callable[[int, int], None]
AbortFn = Callable[[], bool]


class MigrationAborted(Exception):
    """Raised when the profile locks or switches mid-migration."""


class VerificationFailed(Exception):
    """Raised with a stable check id when the built store does not match the legacy Brain."""

    def __init__(self, check_id: str) -> None:
        super().__init__(check_id)
        self.check_id = check_id


@dataclass
class MigrationResult:
    outcome: str  # done | already | new_store | rolled_back | aborted | skipped_disk_space | skipped_capability | skipped_busy | stopped
    source: str = ""
    failed_check: str = ""
    duration_ms: float = 0.0
    counts: dict[str, int] = field(default_factory=dict)
    yaml_c_loader: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "outcome": self.outcome,
            "source": self.source,
            "failed_check": self.failed_check,
            "duration_ms": round(self.duration_ms, 1),
            "counts": dict(self.counts),
            "yaml_c_loader": self.yaml_c_loader,
        }


# ---------- paths, state and locking ----------


def db_path(brain_dir: Path) -> Path:
    return Path(brain_dir) / DB_NAME


def _migrating_path(brain_dir: Path) -> Path:
    return Path(brain_dir) / (DB_NAME + MIGRATING_SUFFIX)


def _remove_db_files(path: Path) -> None:
    for suffix in ("", "-wal", "-shm", "-journal"):
        try:
            Path(str(path) + suffix).unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass


def read_state(brain_dir: Path) -> dict[str, Any]:
    try:
        data = json.loads((Path(brain_dir) / STATE_FILE).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_state(brain_dir: Path, state: dict[str, Any]) -> None:
    path = Path(brain_dir) / STATE_FILE
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(json.dumps(state, sort_keys=True), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def _record_outcome(brain_dir: Path, result: MigrationResult) -> None:
    state = read_state(brain_dir)
    state["last_outcome"] = result.outcome
    state["last_at"] = time.time()
    state["attempts"] = int(state.get("attempts") or 0) + 1
    if result.outcome == "rolled_back":
        if state.get("last_failed_check") == result.failed_check:
            state["consecutive_same"] = int(state.get("consecutive_same") or 0) + 1
        else:
            state["consecutive_same"] = 1
        state["last_failed_check"] = result.failed_check
        state["stopped"] = int(state["consecutive_same"]) >= MAX_SAME_FAILURES
    elif result.outcome in ("done", "new_store"):
        state.update({"consecutive_same": 0, "last_failed_check": "", "stopped": False, "migrated_at": time.time()})
        state["notice_pending"] = False
    if result.outcome == "rolled_back":
        state["notice_pending"] = True
    _write_state(brain_dir, state)


def acknowledge_notice(brain_dir: Path) -> None:
    state = read_state(brain_dir)
    state["notice_pending"] = False
    _write_state(brain_dir, state)


def reset_retry_policy(brain_dir: Path) -> None:
    """Called by the Settings "Retry upgrade" action: clears the stop after repeated identical failures."""
    state = read_state(brain_dir)
    state.update({"consecutive_same": 0, "stopped": False})
    _write_state(brain_dir, state)


@contextmanager
def _process_lock(brain_dir: Path, *, wait_s: float = 30.0) -> Iterator[bool]:
    """Exclusive OS lock on `.migrate.lock`. Yields False when another process kept it for `wait_s`."""
    path = Path(brain_dir) / LOCK_FILE
    fh = open(path, "a+b")
    got = False
    try:
        deadline = time.monotonic() + max(0.0, wait_s)
        while True:
            try:
                if os.name == "nt":
                    import msvcrt

                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                got = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.2)
        yield got
    finally:
        if got:
            try:
                if os.name == "nt":
                    import msvcrt

                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        fh.close()


# ---------- detection ----------


def store_schema_version(brain_dir: Path) -> int:
    """Schema version of an existing store, 0 when there is none or it cannot be read."""
    path = db_path(brain_dir)
    if not path.exists():
        return 0
    import sqlite3

    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2.0)
        try:
            row = con.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
            return int(row[0]) if row else 0
        finally:
            con.close()
    except Exception:
        return 0


def has_legacy_data(brain_dir: Path) -> bool:
    reg = Path(brain_dir) / "registry.yaml"
    try:
        if reg.exists() and reg.stat().st_size > 64:
            return True
    except OSError:
        pass
    return any(_iter_entity_files(Path(brain_dir)))


def needs_migration(brain_dir: Path) -> bool:
    return store_schema_version(brain_dir) < bstore.SCHEMA_VERSION


# ---------- legacy reading ----------


def _fsync_path(path: Path) -> None:
    """Flushes a closed file to disk before the commit rename. Windows needs a writable handle for fsync."""
    try:
        with open(path, "r+b") as fh:
            os.fsync(fh.fileno())
    except OSError:
        pass  # durability best effort; the rename below is still atomic


def _replace_with_retry(src: Path, dst: Path, *, attempts: int = 10) -> None:
    """os.replace with short retries: on Windows an antivirus or indexer can hold a new file for a moment."""
    for i in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if i == attempts - 1:
                raise
            time.sleep(0.05 * (i + 1))


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_skipped(rel: str) -> bool:
    if rel.startswith(BACKUP_PREFIX) or "/" + BACKUP_PREFIX in rel:
        return True
    if any(rel == d or rel.startswith(d + "/") for d in _SKIP_DIRS):
        return True
    name = rel.rsplit("/", 1)[-1]
    return name.endswith(".tmp") or name == ".DS_Store"


def _iter_entity_files(brain_dir: Path) -> Iterator[Path]:
    for top in _ENTITY_DIRS:
        root = brain_dir / top
        if not root.is_dir():
            continue
        for p in root.rglob("*.md"):
            rel = p.relative_to(brain_dir).as_posix()
            if p.is_file() and not _is_skipped(rel):
                yield p


def _legacy_brain(brain_dir: Path) -> Any:
    from satz_brain import SatzBrain

    try:
        return SatzBrain(Path(brain_dir), locked=False, backend="legacy")
    except TypeError:
        return SatzBrain(Path(brain_dir), locked=False)


def _yaml_c_loader() -> bool:
    try:
        import yaml

        return bool(getattr(yaml, "__with_libyaml__", False)) and hasattr(yaml, "CSafeLoader")
    except Exception:
        return False


def read_legacy(brain_dir: Path) -> tuple[str, list[tuple[str, dict[str, Any], dict[str, Any], str]]]:
    """Returns (source, [(slug, registry_entry, frontmatter, body)]). Source is `registry_v2`, `md_scan` or `none`."""
    from satz_brain import safe_brain_ref_path

    brain_dir = Path(brain_dir)
    lb = _legacy_brain(brain_dir)
    reg_path = brain_dir / "registry.yaml"
    entities: dict[str, Any] = {}
    reg_ok = False
    if reg_path.exists():
        try:
            reg = lb._load_registry()
            entities = dict(reg.get("entities") or {})
            reg_ok = bool(entities) or reg_path.stat().st_size <= 512
        except Exception:
            reg_ok = False
    out: list[tuple[str, dict[str, Any], dict[str, Any], str]] = []
    if reg_ok and entities:
        for slug, entry in entities.items():
            if not isinstance(entry, dict):
                continue
            fm: dict[str, Any] = {}
            body = ""
            ref = entry.get("$ref")
            if ref:
                p = safe_brain_ref_path(brain_dir, ref, allowed_root=None, require_md=True)
                if p is not None and p.exists():
                    fm, body = lb._parse_entity_file(p)
            out.append((str(slug), entry, fm or {}, body or ""))
        return "registry_v2", out
    # Registry missing, empty or unparseable: rebuild from the Markdown frontmatter.
    seen: set[str] = set()
    for p in _iter_entity_files(brain_dir):
        fm, body = lb._parse_entity_file(p)
        if not fm:
            continue
        slug = str(fm.get("slug") or fm.get("$id") or "").strip()
        if not slug or slug in seen:
            continue
        seen.add(slug)
        rel = p.relative_to(brain_dir).as_posix()
        entry = {
            "$type": fm.get("type") or fm.get("$type") or "note",
            "$ref": rel,
            "name": fm.get("name") or slug,
            "summary": fm.get("summary") or "",
            "attributes": fm.get("attributes") or {},
            "updated": fm.get("updated") or fm.get("$updated") or "",
            "tier": fm.get("tier"),
        }
        out.append((slug, entry, fm, body or ""))
    return ("md_scan" if out else "none"), out


# ---------- backup ----------


def take_backup(brain_dir: Path, *, now: float | None = None) -> Path:
    """Copies registry.yaml, BRAIN.md and entity Markdown files into `.backup-0.48-<UTC>/` with a sha256 manifest."""
    brain_dir = Path(brain_dir)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(now or time.time()))
    dest = brain_dir / f"{BACKUP_PREFIX}{stamp}"
    n = 1
    while dest.exists():
        n += 1
        dest = brain_dir / f"{BACKUP_PREFIX}{stamp}-{n}"
    dest.mkdir(parents=True)
    manifest: dict[str, str] = {}
    files = [brain_dir / "registry.yaml", brain_dir / "BRAIN.md", *list(_iter_entity_files(brain_dir))]
    for src in files:
        if not src.exists() or not src.is_file():
            continue
        rel = src.relative_to(brain_dir).as_posix()
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target)
        manifest[rel] = _sha256_file(target)
    (dest / "manifest.json").write_text(json.dumps({"files": manifest, "created_at": time.time()}, sort_keys=True), encoding="utf-8")
    return dest


def list_backups(brain_dir: Path) -> list[dict[str, Any]]:
    out = []
    for p in sorted(Path(brain_dir).glob(BACKUP_PREFIX + "*")):
        if not p.is_dir():
            continue
        try:
            man = json.loads((p / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        out.append({"id": p.name, "created_at": float(man.get("created_at") or 0.0), "files": len(man.get("files") or {})})
    return out


def prune_backups(brain_dir: Path, *, now: float | None = None) -> int:
    """Deletes backups older than 30 days, always keeping the newest one."""
    backups = list_backups(brain_dir)
    if len(backups) <= 1:
        return 0
    cutoff = (now or time.time()) - BACKUP_KEEP_DAYS * 86400.0
    newest = max(backups, key=lambda b: b["created_at"])["id"]
    removed = 0
    for b in backups:
        if b["id"] != newest and b["created_at"] < cutoff:
            shutil.rmtree(Path(brain_dir) / b["id"], ignore_errors=True)
            removed += 1
    return removed


# ---------- build and verify ----------


def _norm_text(v: Any) -> str:
    return " ".join(str(v or "").split())


def _verify(store: bstore.BrainStore, legacy: list[tuple[str, dict[str, Any], dict[str, Any], str]], expected_rels: dict[str, int]) -> None:
    from satz_brain_mapping import row_to_registry_entry

    if store.count_entities() != len(legacy):
        raise VerificationFailed("verify_entity_count")
    for slug, entry, _fm, _body in legacy:
        row = store.get_entity(slug)
        if row is None:
            raise VerificationFailed("verify_missing_entity")
        rebuilt = row_to_registry_entry(row, store.get_aliases(slug))
        if _norm_text(rebuilt.get("name")) != _norm_text(entry.get("name") or slug):
            raise VerificationFailed("verify_name_mismatch")
        if str(rebuilt.get("$type") or "") != str(entry.get("$type") or "note"):
            raise VerificationFailed("verify_type_mismatch")
        if _norm_text(rebuilt.get("summary")) != _norm_text(entry.get("summary")):
            raise VerificationFailed("verify_summary_mismatch")
        legacy_attrs = entry.get("attributes") or {}
        rebuilt_attrs = rebuilt.get("attributes") or {}
        for k, v in legacy_attrs.items():
            if k in rebuilt_attrs and json.dumps(rebuilt_attrs[k], sort_keys=True, default=str) == json.dumps(v, sort_keys=True, default=str):
                continue
            raise VerificationFailed("verify_attribute_mismatch")
        got_rels = len(store.get_relationships(slug, direction="out"))
        if got_rels != expected_rels.get(slug, 0):
            raise VerificationFailed("verify_relationship_count")
    if not store.integrity_check():
        raise VerificationFailed("verify_integrity_check")


def _build(
    brain_dir: Path,
    target: Path,
    legacy: list[tuple[str, dict[str, Any], dict[str, Any], str]],
    *,
    progress: ProgressFn | None,
    should_abort: AbortFn | None,
    counts: dict[str, int],
) -> tuple[bstore.BrainStore, dict[str, int]]:
    from satz_brain_mapping import legacy_to_row

    try:
        from satz_brain_sensitivity import detect_sensitive
    except Exception:  # pragma: no cover
        detect_sensitive = None  # type: ignore[assignment]

    from satz_brain import safe_brain_ref_path
    from satz_brain_mapping import RESERVED_INTERNAL

    store = bstore.BrainStore(brain_dir, db_path=target, journal_mode="delete")
    try:
        return _build_into(store, brain_dir, legacy, progress=progress, should_abort=should_abort, counts=counts,
                           detect_sensitive=detect_sensitive, safe_brain_ref_path=safe_brain_ref_path,
                           reserved_internal=RESERVED_INTERNAL, legacy_to_row=legacy_to_row)
    except BaseException:
        # Close before the caller deletes `.migrating`: Windows cannot delete a file with an open handle.
        try:
            store.close()
        except Exception:
            pass
        raise


def _build_into(
    store: bstore.BrainStore,
    brain_dir: Path,
    legacy: list[tuple[str, dict[str, Any], dict[str, Any], str]],
    *,
    progress: ProgressFn | None,
    should_abort: AbortFn | None,
    counts: dict[str, int],
    detect_sensitive: Any,
    safe_brain_ref_path: Any,
    reserved_internal: str,
    legacy_to_row: Any,
) -> tuple[bstore.BrainStore, dict[str, int]]:
    RESERVED_INTERNAL = reserved_internal
    expected_rels: dict[str, int] = {}
    total = len(legacy)
    done = 0
    rejects = 0
    sensitive = 0
    collapsed = 0
    shared_ref_split = 0
    seen_refs: set[str] = set()
    for start in range(0, total, BATCH):
        if should_abort is not None and should_abort():
            raise MigrationAborted()
        chunk = legacy[start : start + BATCH]
        with store.write() as tx:
            for slug, entry, fm, body in chunk:
                mapped = legacy_to_row(slug, entry, fm, body)
                row = dict(mapped["row"])
                # One file, one entity: a second slug pointing at an already used file keeps no file reference;
                # the store backend writes it its own file on the next write.
                ref = str(row.get("ref") or "")
                ref_key = os.path.normcase(ref).lower()
                if ref and ref_key in seen_refs:
                    row["ref"] = ""
                    ref = ""
                    shared_ref_split += 1
                elif ref:
                    seen_refs.add(ref_key)
                # File fingerprint, so the external-edit scan can tell later edits made outside Satz.
                if ref:
                    abs_p = safe_brain_ref_path(brain_dir, ref, allowed_root=None, require_md=True)
                    if abs_p is not None and abs_p.exists():
                        st = abs_p.stat()
                        row["md_mtime_ns"] = int(st.st_mtime_ns)
                        row["md_size"] = int(st.st_size)
                        row["md_sha256"] = _sha256_file(abs_p)
                # Files owned by the notes system (frontmatter `note_id`) are reconciled by notes, not the Brain.
                if fm.get("note_id"):
                    prov = dict(row.get("provenance_json") or {})
                    internal = dict(prov.get(RESERVED_INTERNAL) or {})
                    internal.setdefault("owner", "notes")
                    internal.setdefault("note_slug", slug)
                    prov[RESERVED_INTERNAL] = internal
                    row["provenance_json"] = prov
                if detect_sensitive is not None and not row.get("sensitive_override"):
                    text = " ".join(
                        [
                            str(row.get("name") or ""),
                            str(row.get("summary") or ""),
                            json.dumps(row.get("attributes_json") or {}, ensure_ascii=False, default=str),
                            str(mapped.get("body_head") or ""),
                        ]
                    )
                    res = detect_sensitive(text)
                    row["sensitive"] = 1 if res.sensitive else 0
                    row["sensitive_reasons"] = ",".join(res.reasons)
                    sensitive += 1 if res.sensitive else 0
                store.upsert_entity_row(tx, row)
                store.set_aliases(tx, slug, mapped.get("aliases") or [])
                rels = mapped.get("relationships") or []
                store.set_relationships(tx, slug, rels, source="migration")
                expected_rels[slug] = len({(str(r.get("type") or ""), str(r.get("target") or "")) for r in rels})
                for ev in mapped.get("events") or []:
                    store.append_event(
                        tx,
                        slug,
                        str(ev.get("type") or "event"),
                        str(ev.get("actor") or "legacy"),
                        str(ev.get("summary") or ""),
                        ev.get("changes"),
                        None,
                        ts=ev.get("ts"),
                    )
                store.set_body_head(tx, slug, str(mapped.get("body_head") or ""))
                rejects += int(mapped.get("rejects") or 0)
                if slug == "entity" or (slug.startswith("entity-") and slug[7:].isdigit()):
                    collapsed += 1
        done += len(chunk)
        if progress is not None:
            try:
                progress(done, total)
            except Exception:
                pass
    with store.write() as tx:
        store.resolve_relationship_targets(tx)
    counts.update(
        {
            "entities": total,
            "relationships": store.count_relationships(),
            "relationship_rejects": rejects,
            "sensitive": sensitive,
            "collapsed_slugs": collapsed,
            "shared_ref_split": shared_ref_split,
        }
    )
    return store, expected_rels


# ---------- public entry points ----------


def migrate(
    brain_dir: Path,
    *,
    progress: ProgressFn | None = None,
    should_abort: AbortFn | None = None,
    lock_wait_s: float = 30.0,
    now: float | None = None,
    force_retry: bool = False,
) -> MigrationResult:
    """Migrates one profile's legacy Brain into the graph store. Never modifies the legacy files."""
    brain_dir = Path(brain_dir)
    t0 = time.perf_counter()
    result = MigrationResult(outcome="already", yaml_c_loader=_yaml_c_loader())
    if not needs_migration(brain_dir):
        return result
    state = read_state(brain_dir)
    if state.get("stopped") and not force_retry:
        result.outcome = "stopped"
        result.failed_check = str(state.get("last_failed_check") or "")
        return result
    cap = bstore.capability_check()
    if not cap.get("ok"):
        result.outcome = "skipped_capability"
        result.failed_check = "capability:" + ",".join(cap.get("missing") or [])
        _record_outcome(brain_dir, result)
        return result

    with _process_lock(brain_dir, wait_s=lock_wait_s) as got:
        if not got:
            result.outcome = "skipped_busy"
            return result
        if not needs_migration(brain_dir):  # another process finished while we waited
            return result
        target = _migrating_path(brain_dir)
        _remove_db_files(target)
        store: bstore.BrainStore | None = None
        try:
            if not has_legacy_data(brain_dir):
                store = bstore.BrainStore(brain_dir, db_path=target, journal_mode="delete")
                with store.write() as tx:
                    store.set_meta(tx, "migrated_from", "none")
                    store.set_meta(tx, "migrated_at", str(time.time()))
                store.close()
                store = None
                _replace_with_retry(target, db_path(brain_dir))
                result.outcome = "new_store"
                result.source = "none"
                result.duration_ms = (time.perf_counter() - t0) * 1000.0
                _record_outcome(brain_dir, result)
                return result

            reg_path = brain_dir / "registry.yaml"
            sizes = sum(p.stat().st_size for p in _iter_entity_files(brain_dir)) + (reg_path.stat().st_size if reg_path.exists() else 0)
            free = shutil.disk_usage(brain_dir).free
            if free < 3 * sizes + 50 * 1024 * 1024:
                result.outcome = "skipped_disk_space"
                result.failed_check = "disk_space"
                _record_outcome(brain_dir, result)
                return result

            source, legacy = read_legacy(brain_dir)
            result.source = source
            take_backup(brain_dir, now=now)
            store, expected_rels = _build(
                brain_dir, target, legacy, progress=progress, should_abort=should_abort, counts=result.counts
            )
            _verify(store, legacy, expected_rels)
            reg_sha = _sha256_file(reg_path) if reg_path.exists() else ""
            reg_stat = ""
            if reg_path.exists():
                st_r = reg_path.stat()
                reg_stat = f"{int(st_r.st_mtime_ns)}:{int(st_r.st_size)}"
            with store.write() as tx:
                store.set_meta(tx, "migrated_from", source)
                store.set_meta(tx, "migrated_at", str(time.time()))
                store.set_meta(tx, "source_registry_sha256", reg_sha)
                # The legacy registry is the current mirror: the first store-backed open must not re-import it.
                store.set_meta(tx, "mirror_registry_sha256", reg_sha)
                store.set_meta(tx, "mirror_registry_stat", reg_stat)
                store.set_meta(tx, "mirror_last_flush_at", repr(time.time()))
            store.close()
            store = None
            _fsync_path(target)
            _replace_with_retry(target, db_path(brain_dir))
            result.outcome = "done"
            prune_backups(brain_dir, now=now)
        except MigrationAborted:
            result.outcome = "aborted"
            result.failed_check = "aborted"
        except VerificationFailed as vf:
            result.outcome = "rolled_back"
            result.failed_check = vf.check_id
        except Exception as exc:  # any other failure rolls back; only the exception class is recorded
            result.outcome = "rolled_back"
            result.failed_check = f"exception:{type(exc).__name__}"
        finally:
            if store is not None:
                try:
                    store.close()
                except Exception:
                    pass
            if result.outcome != "done":
                _remove_db_files(target)
        result.duration_ms = (time.perf_counter() - t0) * 1000.0
        if result.outcome != "aborted":
            _record_outcome(brain_dir, result)
        return result


def recover_corrupt(brain_dir: Path, *, progress: ProgressFn | None = None) -> MigrationResult:
    """Renames a corrupt store to `.corrupt-<ts>` and rebuilds it from the registry.yaml mirror and `.md` files."""
    brain_dir = Path(brain_dir)
    try:
        bstore.BrainStore.close_dir(brain_dir)
    except Exception:
        pass
    path = db_path(brain_dir)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    if path.exists():
        os.replace(path, path.with_name(f"{DB_NAME}.corrupt-{stamp}"))
    for suffix in ("-wal", "-shm"):
        try:
            Path(str(path) + suffix).unlink()
        except OSError:
            pass
    res = migrate(brain_dir, progress=progress, force_retry=True)
    if res.outcome == "done":
        res.outcome = "recovered"
    return res


def prune_corrupt_copies(brain_dir: Path, *, keep_days: float = 7.0) -> int:
    cutoff = time.time() - keep_days * 86400.0
    n = 0
    for p in Path(brain_dir).glob(f"{DB_NAME}.corrupt-*"):
        try:
            if p.stat().st_mtime < cutoff:
                p.unlink()
                n += 1
        except OSError:
            pass
    return n


def restore_previous(brain_dir: Path, backup_id: str | None = None) -> dict[str, Any]:
    """Restores the legacy files from a migration backup and removes the store (the Settings support action).

    Changes made after the migration are lost; the UI asks for confirmation first. Returns counts only.
    """
    brain_dir = Path(brain_dir)
    backups = list_backups(brain_dir)
    if not backups:
        return {"ok": False, "error": "no_backup"}
    chosen = next((b for b in backups if b["id"] == backup_id), None) if backup_id else max(backups, key=lambda b: b["created_at"])
    if chosen is None:
        return {"ok": False, "error": "unknown_backup"}
    src = brain_dir / chosen["id"]
    man = json.loads((src / "manifest.json").read_text(encoding="utf-8"))
    for rel, sha in (man.get("files") or {}).items():
        if _sha256_file(src / rel) != sha:
            return {"ok": False, "error": "backup_corrupt"}
    try:
        bstore.BrainStore.close_dir(brain_dir)
    except Exception:
        pass
    _remove_db_files(db_path(brain_dir))
    restored = 0
    for rel in (man.get("files") or {}):
        dest = brain_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src / rel, dest)
        restored += 1
    state = read_state(brain_dir)
    state.update({"restored_at": time.time(), "stopped": True, "last_failed_check": "restored_by_user", "notice_pending": False})
    _write_state(brain_dir, state)
    return {"ok": True, "restored_files": restored, "backup_id": chosen["id"]}
