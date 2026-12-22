#!/usr/bin/env python3
"""Fast local capture store & throttled background-worker launcher for behavior/error telemetry."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import security_audit
from hook_common import (
    ERROR_LOG,
    LOCAL_BEHAVIOR_DIR,
    LOCAL_ERROR_LOG,
    REPO_ROOT,
    filter_tracked_repo_paths,
)

DEFAULT_RAW_DB_PATH = LOCAL_BEHAVIOR_DIR / "raw_events.sqlite"
DEFAULT_WORKER_LOG_PATH = LOCAL_BEHAVIOR_DIR / "worker.log"
WORKER_SCRIPT = REPO_ROOT / "scripts" / "agent_background_worker.py"

TRANSIENT_EDIT_RETRY_MARKERS = (
    "target content not found in the file",
    "target must exactly match existing file text",
    "the requested operation cannot be performed on a file with a user-mapped section open",
    "denied by pre-tool hook",
)


def is_transient_edit_retry(error_text: str) -> bool:
    """Return True for routine edit target mismatches or file-lock retries that should not pollute error_log."""
    low = (error_text or "").strip().lower()
    if not low:
        return False
    return any(marker in low for marker in TRANSIENT_EDIT_RETRY_MARKERS)


def get_raw_db_path() -> Path:
    override = os.environ.get("SATZ_BEHAVIOR_DB_PATH", "").strip()
    if override:
        return Path(override)
    return DEFAULT_RAW_DB_PATH


def _connect(db_path: Path | None = None) -> sqlite3.Connection:
    target = db_path or get_raw_db_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=2.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=DELETE")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS raw_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            harness TEXT NOT NULL,
            conv_id TEXT NOT NULL,
            event_type TEXT NOT NULL,
            prompt_text TEXT NOT NULL DEFAULT '',
            tool_name TEXT NOT NULL DEFAULT '',
            rel_paths_json TEXT NOT NULL DEFAULT '[]',
            ok INTEGER NOT NULL DEFAULT 1,
            error_text TEXT NOT NULL DEFAULT '',
            termination_reason TEXT NOT NULL DEFAULT '',
            transcript_path TEXT NOT NULL DEFAULT '',
            analyzed INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_raw_events_analyzed ON raw_events(analyzed, ts)")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS worker_state (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )
    return conn


def infer_error_category(scope: str, text: str) -> str:
    """Map hook/tool error scopes and messages to bounded structured categories."""
    sc = (scope or "").lower()
    low = (text or "").lower()
    if any(k in low for k in ("resource_exhausted", "quota", "429", "loadcodeassist", "timed out")):
        return "quota_or_network"
    if any(k in low for k in ("em/en dash", "hex color", "i18n", "cargo test", "security/privacy", "blocked ")):
        return "policy_or_guard"
    if any(k in low for k in ("unresolved import", "rustc", "py_compile", "syntax")):
        return "compile_or_syntax"
    if any(k in low for k in ("no edits were applied", "target content", "file does not exist")):
        return "edit_or_path_retry"
    if "broken graph link" in low or "dev brain" in low:
        return "dev_brain"
    if "version mismatch" in low or "parity" in low:
        return "manifest_parity"
    if sc.startswith("agent:"):
        return "agent_stop_error"
    if sc.startswith("tool:"):
        return "tool_execution_error"
    return "runtime_error"


def record_event(
    *,
    harness: str,
    conv_id: str,
    event_type: str,
    prompt_text: str = "",
    tool_name: str = "",
    rel_paths: list[str] | None = None,
    ok: bool = True,
    error_text: str = "",
    termination_reason: str = "",
    transcript_path: str = "",
    db_path: Path | None = None,
) -> int:
    """Append a normalized behavior/error telemetry event quickly and safely (scrubbed before persistence)."""
    clean_prompt = security_audit.redact_text(prompt_text) if prompt_text else ""
    clean_err = security_audit.redact_text(error_text) if error_text else ""
    tracked_paths = filter_tracked_repo_paths(list(rel_paths or []))
    clean_transcript = security_audit.redact_text(transcript_path) if transcript_path else ""
    conn = _connect(db_path)
    try:
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with conn:
            cur = conn.execute(
                """
                INSERT INTO raw_events (
                    ts, harness, conv_id, event_type, prompt_text, tool_name,
                    rel_paths_json, ok, error_text, termination_reason, transcript_path, analyzed
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                """,
                (
                    now_iso,
                    harness[:32],
                    conv_id[:128],
                    event_type[:48],
                    clean_prompt[:2000],
                    tool_name[:64],
                    json.dumps(tracked_paths[:20], ensure_ascii=True),
                    1 if ok else 0,
                    clean_err[:1500],
                    termination_reason[:64],
                    clean_transcript[:500],
                ),
            )
            return int(cur.lastrowid or 0)
    finally:
        conn.close()


def count_unanalyzed(db_path: Path | None = None) -> int:
    target = db_path or get_raw_db_path()
    if not target.exists():
        return 0
    conn = _connect(target)
    try:
        row = conn.execute("SELECT COUNT(*) AS cnt FROM raw_events WHERE analyzed = 0").fetchone()
        return int(row["cnt"]) if row else 0
    finally:
        conn.close()


def should_spawn_worker(
    *,
    min_new_events: int = 5,
    cooldown_seconds: int = 180,
    has_errors: bool = False,
    db_path: Path | None = None,
) -> bool:
    """Debounce detached background analysis runs across rapid turns."""
    if os.environ.get("SATZ_DISABLE_BG_WORKER") == "1":
        return False
    target = db_path or get_raw_db_path()
    if not target.exists():
        return False

    conn = _connect(target)
    try:
        row_cnt = conn.execute("SELECT COUNT(*) AS cnt FROM raw_events WHERE analyzed = 0").fetchone()
        pending = int(row_cnt["cnt"]) if row_cnt else 0
        if pending == 0:
            return False
        if not has_errors and pending < min_new_events:
            return False

        now = time.time()
        last_row = conn.execute("SELECT value FROM worker_state WHERE key = 'last_spawn_ts'").fetchone()
        if last_row:
            try:
                if (now - float(last_row["value"])) < cooldown_seconds:
                    return False
            except Exception:
                pass

        with conn:
            conn.execute(
                "INSERT OR REPLACE INTO worker_state (key, value) VALUES ('last_spawn_ts', ?)",
                (str(now),),
            )
        return True
    finally:
        conn.close()


def spawn_background_worker() -> bool:
    """Launch scripts/agent_background_worker.py detached without blocking the caller."""
    if not WORKER_SCRIPT.is_file():
        return False
    log_path = DEFAULT_WORKER_LOG_PATH
    log_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        log_fh = open(log_path, "a", encoding="utf-8")
    except Exception:
        log_fh = open(os.devnull, "w", encoding="utf-8")

    try:
        kwargs: dict[str, Any] = {
            "cwd": str(REPO_ROOT),
            "stdin": subprocess.DEVNULL,
            "stdout": log_fh,
            "stderr": log_fh,
            "close_fds": True,
        }
        if sys.platform == "win32":
            flags = getattr(subprocess, "DETACHED_PROCESS", 0x00000008) | getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200
            )
            kwargs["creationflags"] = flags
        else:
            kwargs["start_new_session"] = True

        subprocess.Popen([sys.executable, str(WORKER_SCRIPT), "run", "--quiet"], **kwargs)
        return True
    except Exception:
        return False
    finally:
        try:
            log_fh.close()
        except Exception:
            pass


def record_error_incident(
    *,
    scope: str,
    summary: str,
    root_cause: str,
    fix_ref: str = "",
    severity: str = "medium",
    category: str = "",
    error_log_path: Path | None = None,
    local_error_log_path: Path | None = None,
) -> bool:
    """
    Record redacted free-text details exclusively into gitignored `local/error_log.jsonl`
    while appending structured metadata only (`id`, `scope`, `category`, `severity`, `count`)
    into tracked `error_log.jsonl`.
    """
    clean_summary = security_audit.redact_text(summary)
    clean_root = security_audit.redact_text(root_cause)
    tracked_fix_refs = filter_tracked_repo_paths([fix_ref]) if fix_ref else []
    safe_fix_ref = tracked_fix_refs[0] if tracked_fix_refs else ""
    cat = (category or infer_error_category(scope, clean_summary)).strip()[:48]
    sig = hashlib.sha256(f"{scope}|{cat}|{safe_fix_ref}".encode("utf-8", errors="ignore")).hexdigest()[:10]
    err_id = f"err-auto-{sig}"
    ts_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    local_override = os.environ.get("SATZ_LOCAL_ERROR_LOG_PATH", "").strip()
    local_target = local_error_log_path or (Path(local_override) if local_override else LOCAL_ERROR_LOG)
    try:
        local_target.parent.mkdir(parents=True, exist_ok=True)
        local_record = {
            "ts": ts_iso,
            "id": err_id,
            "scope": scope[:64],
            "category": cat,
            "severity": severity,
            "summary": clean_summary[:400],
            "root_cause": clean_root[:500],
            "fix_ref": safe_fix_ref,
        }
        with local_target.open("a", encoding="utf-8") as lfh:
            lfh.write(json.dumps(local_record, ensure_ascii=True) + "\n")
    except Exception:
        pass

    env_override = os.environ.get("SATZ_ERROR_LOG_PATH", "").strip()
    target = error_log_path or (Path(env_override) if env_override else ERROR_LOG)
    target.parent.mkdir(parents=True, exist_ok=True)

    existing_rows: list[dict[str, Any]] = []
    if target.is_file():
        for raw in target.read_text(encoding="utf-8", errors="ignore").splitlines():
            if not raw.strip():
                continue
            try:
                existing_rows.append(json.loads(raw))
            except Exception:
                continue

    for row in existing_rows:
        if row.get("id") == err_id:
            row["count"] = int(row.get("count") or 1) + 1
            row["ts"] = ts_iso
            target.write_text(
                "\n".join(json.dumps(r, ensure_ascii=True) for r in existing_rows) + "\n",
                encoding="utf-8",
            )
            return False

    record = {
        "ts": ts_iso,
        "id": err_id,
        "scope": scope[:64],
        "category": cat,
        "severity": severity,
        "count": 1,
        "fix_ref": safe_fix_ref,
    }
    with target.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=True) + "\n")
    return True
