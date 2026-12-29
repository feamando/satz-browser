#!/usr/bin/env python3
"""
Per-instance local analytics & telemetry engine for Satz Browser (`<app_data_dir>/dev/`).

Creates a structured local `dev/` workspace inside each user installation's AppData directory:
- Windows: %APPDATA%\\com.satz.browser\\dev\\
- macOS:   ~/Library/Application Support/com.satz.browser/dev/
- Linux:   ~/.local/share/com.satz.browser/dev/

All metrics stay strictly local by default, scrub PII/secrets/raw content before storage,
and emit a hosted-ready envelope with sequential export cursors for future opt-in cloud ingestion.
"""

from __future__ import annotations

import json
import os
import platform
import re
import sqlite3
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

try:
    from satz_version import resolve_app_version
except ImportError:  # imported as ``sidecar.satz_telemetry``
    from sidecar.satz_version import resolve_app_version  # type: ignore[no-redef]

DEFAULT_FEEDBACK_EMAIL = "ngorshkov@proton.me"


def _validate_hosted_endpoint_url(endpoint: str) -> str:
    ep = str(endpoint or "").strip()
    if not ep:
        return ""
    parsed = urllib.parse.urlsplit(ep)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if scheme == "https" and bool(host):
        return ep
    if scheme == "http" and host in ("localhost", "127.0.0.1", "::1"):
        return ep
    raise ValueError("Hosted telemetry endpoint must use https:// (or localhost/127.0.0.1 for testing).")


def get_feedback_email() -> str:
    val = str(os.environ.get("SATZ_FEEDBACK_EMAIL") or "").strip()
    return val or DEFAULT_FEEDBACK_EMAIL


SENSITIVE_KEYS = {
    "prompt",
    "user_msg",
    "answer",
    "bad_assistant_answer",
    "password",
    "secret",
    "token",
    "api_key",
    "cookie",
    "authorization",
    "email",
    "body",
    "raw_html",
}
from satz_scrubber import (  # noqa: E402
    API_SECRET_RE,
    EMAIL_RE,
    IBAN_RE,
    POSIX_USER_PATH_RE,
    URL_SECRET_PARAM_RE,
    WIN_USER_PATH_RE,
    scrub_secrets,
)

PATH_USER_RE = re.compile(r"(?:[A-Za-z]:\\Users\\|/Users/|/home/)[^\\/\s]+", re.I)
URL_RE = re.compile(r"https?://[^\s\"'<>]+", re.I)


def _utc_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_utc_iso(ts_str: str) -> datetime | None:
    try:
        return datetime.strptime(ts_str, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _format_rel_offset(now_dt: datetime, event_dt: datetime | None) -> str:
    if event_dt is None:
        return "-?s"
    delta = max(0, int((now_dt - event_dt).total_seconds()))
    if delta < 60:
        return f"-{delta:02d}s"
    if delta < 3600:
        mins, secs = divmod(delta, 60)
        return f"-{mins:02d}m{secs:02d}s"
    hours, rem = divmod(delta, 3600)
    mins = rem // 60
    return f"-{hours:d}h{mins:02d}m"


def _scrub_value(key: str, value: Any) -> Any:
    lk = key.lower()
    if lk in SENSITIVE_KEYS or any(sk in lk for sk in ("secret", "password", "token", "api_key")):
        return "[redacted]"
    if isinstance(value, dict):
        return {str(k): _scrub_value(str(k), v) for k, v in list(value.items())[:30]}
    if isinstance(value, list):
        return [_scrub_value(key, v) for v in value[:20]]
    if isinstance(value, str):
        cleaned = scrub_secrets(
            value,
            secret_repl="[redacted-token]",
            url_param_repl=r"\1[redacted]",
            kv_repl=r"\1[redacted]",
            card_repl="[redacted-card]",
            prose_repl="[redacted]",
            scrub_iban=True,
            iban_repl="[redacted-iban]",
            scrub_email=True,
            email_repl="[email]",
        )
        cleaned = URL_RE.sub(lambda m: m.group(0).split("/", 3)[:3][-1] if len(m.group(0).split("/")) >= 3 else "[url]", cleaned)
        cleaned = PATH_USER_RE.sub("<user_home>", cleaned)
        return cleaned[:240]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)[:120]


class SatzTelemetryManager:
    """Local-first per-instance browser telemetry stored under `<app_data_dir>/dev/`."""

    def __init__(self, app_data_dir: Path | str, *, app_version: str = "") -> None:
        self.app_data_dir = Path(app_data_dir)
        self.app_version = str(app_version or "").strip() or resolve_app_version()
        self.dev_root = self.app_data_dir / "dev"
        self.analytics_dir = self.dev_root / "analytics"
        self.evals_dir = self.dev_root / "evals"
        self.instance_path = self.dev_root / "instance.json"
        self.db_path = self.analytics_dir / "telemetry.sqlite"
        self.events_jsonl_path = self.analytics_dir / "events.jsonl"
        self.shell_events_path = self.analytics_dir / "shell_events.jsonl"
        self.sidecar_log_path = self.app_data_dir / "sidecar.log"
        self._lock = threading.Lock()
        self._ensure_layout()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=3.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS telemetry_events (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id TEXT NOT NULL UNIQUE,
                ts TEXT NOT NULL,
                instance_id TEXT NOT NULL,
                app_version TEXT NOT NULL,
                os TEXT NOT NULL,
                subsystem TEXT NOT NULL,
                event_name TEXT NOT NULL,
                ok INTEGER NOT NULL DEFAULT 1,
                duration_ms REAL,
                error_code TEXT NOT NULL DEFAULT '',
                metrics_json TEXT NOT NULL DEFAULT '{}',
                exported INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tel_sub ON telemetry_events(subsystem, event_name)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tel_exp ON telemetry_events(exported, seq)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS eval_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                run_type TEXT NOT NULL,
                cases_total INTEGER NOT NULL DEFAULT 0,
                passed_count INTEGER NOT NULL DEFAULT 0,
                failed_count INTEGER NOT NULL DEFAULT 0,
                passed INTEGER NOT NULL DEFAULT 0,
                details_json TEXT NOT NULL DEFAULT '{}'
            )
            """
        )
        return conn

    def _ensure_layout(self) -> None:
        with self._lock:
            self.analytics_dir.mkdir(parents=True, exist_ok=True)
            self.evals_dir.mkdir(parents=True, exist_ok=True)

            readme = self.dev_root / "README.md"
            if not readme.is_file():
                readme.write_text(
                    "# Satz Browser Instance Dev & Telemetry Folder\n\n"
                    "Created automatically per browser installation for local diagnostics, "
                    "analytics summaries, and eval tracking.\n\n"
                    "- `analytics/telemetry.sqlite` — Scrubbed local runtime & harness metrics (hosted sync disabled by default)\n"
                    "- `analytics/events.jsonl` — Inspectable JSONL telemetry tail\n"
                    "- `evals/` — Local eval snapshots & failure captures\n"
                    "- `instance.json` — Instance metadata & opt-in hosted sync preferences\n",
                    encoding="utf-8",
                )

            if not self.instance_path.is_file():
                meta = {
                    "schema_version": 1,
                    "instance_id": uuid.uuid4().hex,
                    "created_at": _utc_iso(),
                    "updated_at": _utc_iso(),
                    "app_version": self.app_version,
                    "os": platform.system().lower(),
                    "arch": platform.machine().lower(),
                    "hosted_sync_enabled": False,
                    "hosted_endpoint": "",
                }
                self.instance_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
            else:
                try:
                    meta = json.loads(self.instance_path.read_text(encoding="utf-8"))
                    if meta.get("app_version") != self.app_version:
                        meta["app_version"] = self.app_version
                        meta["updated_at"] = _utc_iso()
                        self.instance_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
                except Exception:
                    pass

            conn = self._connect()
            conn.close()

    def get_instance_meta(self) -> dict[str, Any]:
        try:
            return json.loads(self.instance_path.read_text(encoding="utf-8"))
        except Exception:
            return {
                "schema_version": 1,
                "instance_id": "unknown",
                "app_version": self.app_version,
                "os": platform.system().lower(),
                "hosted_sync_enabled": False,
                "hosted_endpoint": "",
            }

    def record(
        self,
        subsystem: str,
        event_name: str,
        *,
        ok: bool = True,
        duration_ms: float | None = None,
        error_code: str = "",
        metrics: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean_metrics = _scrub_value("metrics", metrics or {})
        clean_err = _scrub_value("error", str(error_code or ""))
        meta = self.get_instance_meta()
        ts = _utc_iso()
        event_id = f"ev-{uuid.uuid4().hex[:16]}"
        row_payload = {
            "event_id": event_id,
            "ts": ts,
            "instance_id": str(meta.get("instance_id") or "unknown"),
            "app_version": self.app_version,
            "os": platform.system().lower(),
            "subsystem": str(subsystem or "app")[:48],
            "event_name": str(event_name or "event")[:64],
            "ok": bool(ok),
            "duration_ms": round(float(duration_ms), 2) if duration_ms is not None else None,
            "error_code": str(clean_err)[:96],
            "metrics": clean_metrics,
        }

        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    cur = conn.execute(
                        """
                        INSERT INTO telemetry_events (
                            event_id, ts, instance_id, app_version, os,
                            subsystem, event_name, ok, duration_ms, error_code, metrics_json, exported
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                        """,
                        (
                            row_payload["event_id"],
                            row_payload["ts"],
                            row_payload["instance_id"],
                            row_payload["app_version"],
                            row_payload["os"],
                            row_payload["subsystem"],
                            row_payload["event_name"],
                            1 if ok else 0,
                            row_payload["duration_ms"],
                            row_payload["error_code"],
                            json.dumps(clean_metrics, ensure_ascii=True),
                        ),
                    )
                    row_payload["seq"] = int(cur.lastrowid or 0)
            finally:
                conn.close()

            try:
                with self.events_jsonl_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(row_payload, ensure_ascii=True) + "\n")
            except Exception:
                pass
        return row_payload

    def record_eval_run(
        self,
        run_type: str,
        *,
        cases_total: int,
        passed_count: int,
        failed_count: int,
        passed: bool,
        details: dict[str, Any] | None = None,
    ) -> None:
        clean_details = _scrub_value("details", details or {})
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        """
                        INSERT INTO eval_snapshots (
                            ts, run_type, cases_total, passed_count, failed_count, passed, details_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            _utc_iso(),
                            str(run_type or "runtime")[:48],
                            int(cases_total),
                            int(passed_count),
                            int(failed_count),
                            1 if passed else 0,
                            json.dumps(clean_details, ensure_ascii=True),
                        ),
                    )
            finally:
                conn.close()
        self.record(
            "evals",
            f"eval_run_{run_type}",
            ok=passed,
            metrics={
                "cases_total": cases_total,
                "passed_count": passed_count,
                "failed_count": failed_count,
            },
        )

    def get_summary(self) -> dict[str, Any]:
        meta = self.get_instance_meta()
        with self._lock:
            conn = self._connect()
            try:
                totals = conn.execute(
                    """
                    SELECT
                        COUNT(*) AS total_events,
                        COALESCE(SUM(CASE WHEN ok = 0 THEN 1 ELSE 0 END), 0) AS error_events,
                        COALESCE(SUM(CASE WHEN exported = 0 THEN 1 ELSE 0 END), 0) AS unexported_events
                    FROM telemetry_events
                    """
                ).fetchone()
                by_sub = conn.execute(
                    """
                    SELECT subsystem, COUNT(*) AS count,
                           COALESCE(SUM(CASE WHEN ok = 0 THEN 1 ELSE 0 END), 0) AS errors,
                           ROUND(AVG(duration_ms), 2) AS avg_duration_ms
                    FROM telemetry_events
                    GROUP BY subsystem
                    ORDER BY count DESC
                    """
                ).fetchall()
                recent_evals = conn.execute(
                    """
                    SELECT ts, run_type, cases_total, passed_count, failed_count, passed
                    FROM eval_snapshots
                    ORDER BY id DESC
                    LIMIT 5
                    """
                ).fetchall()
            finally:
                conn.close()

        return {
            "ok": True,
            "dev_dir": str(self.dev_root),
            "instance": meta,
            "totals": dict(totals) if totals else {"total_events": 0, "error_events": 0, "unexported_events": 0},
            "by_subsystem": [dict(r) for r in by_sub],
            "recent_evals": [dict(r) for r in recent_evals],
        }

    def export_pending_batch(self, *, limit: int = 200) -> dict[str, Any]:
        meta = self.get_instance_meta()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT seq, event_id, ts, instance_id, app_version, os,
                           subsystem, event_name, ok, duration_ms, error_code, metrics_json
                    FROM telemetry_events
                    WHERE exported = 0
                    ORDER BY seq ASC
                    LIMIT ?
                    """,
                    (max(1, min(1000, int(limit))),),
                ).fetchall()
            finally:
                conn.close()

        events = []
        for r in rows:
            item = dict(r)
            item["ok"] = bool(item.get("ok"))
            try:
                item["metrics"] = json.loads(item.pop("metrics_json") or "{}")
            except Exception:
                item["metrics"] = {}
            events.append(item)

        max_seq = max((int(e["seq"]) for e in events), default=0)
        return {
            "ok": True,
            "schema_version": 1,
            "instance_id": meta.get("instance_id"),
            "app_version": self.app_version,
            "max_seq": max_seq,
            "count": len(events),
            "events": events,
        }

    def mark_exported_through(self, max_seq: int) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    cur = conn.execute(
                        "UPDATE telemetry_events SET exported = 1 WHERE exported = 0 AND seq <= ?",
                        (int(max_seq),),
                    )
                    updated = int(cur.rowcount or 0)
            finally:
                conn.close()
        return {"ok": True, "marked_exported": updated, "through_seq": int(max_seq)}

    def get_app_preferences(self) -> dict[str, Any]:
        """Returns app-wide UI & auto-update preferences shared across all profiles."""
        with self._lock:
            meta = self.get_instance_meta()
            raw = meta.get("app_prefs") if isinstance(meta.get("app_prefs"), dict) else {}
            theme = str(raw.get("ui_theme") or "system").strip().lower()
            if theme not in ("system", "light", "dark"):
                theme = "system"
            layout = str(raw.get("ui_layout") or "floating").strip().lower()
            if layout not in ("floating", "flush"):
                layout = "floating"
            return {
                "auto_check_updates": bool(raw.get("auto_check_updates", True)),
                "auto_download_updates": bool(raw.get("auto_download_updates", True)),
                "ui_theme": theme,
                "ui_layout": layout,
                "app_version": str(self.app_version or meta.get("app_version") or ""),
            }

    def update_app_preferences(self, patch: dict[str, Any]) -> dict[str, Any]:
        """Updates validated app-wide UI & auto-update preferences in instance.json."""
        with self._lock:
            meta = self.get_instance_meta()
            cur = meta.get("app_prefs") if isinstance(meta.get("app_prefs"), dict) else {}
            next_prefs = {
                "auto_check_updates": bool(cur.get("auto_check_updates", True)),
                "auto_download_updates": bool(cur.get("auto_download_updates", True)),
                "ui_theme": str(cur.get("ui_theme") or "system").strip().lower(),
                "ui_layout": str(cur.get("ui_layout") or "floating").strip().lower(),
            }
            if next_prefs["ui_theme"] not in ("system", "light", "dark"):
                next_prefs["ui_theme"] = "system"
            if next_prefs["ui_layout"] not in ("floating", "flush"):
                next_prefs["ui_layout"] = "floating"

            if "auto_check_updates" in patch and patch["auto_check_updates"] is not None:
                next_prefs["auto_check_updates"] = bool(patch["auto_check_updates"])
            if "auto_download_updates" in patch and patch["auto_download_updates"] is not None:
                next_prefs["auto_download_updates"] = bool(patch["auto_download_updates"])
            if patch.get("ui_theme") is not None:
                cand_t = str(patch["ui_theme"]).strip().lower()
                if cand_t not in ("system", "light", "dark"):
                    raise ValueError("ui_theme must be 'system', 'light', or 'dark'.")
                next_prefs["ui_theme"] = cand_t
            if patch.get("ui_layout") is not None:
                cand_l = str(patch["ui_layout"]).strip().lower()
                if cand_l not in ("floating", "flush"):
                    raise ValueError("ui_layout must be 'floating' or 'flush'.")
                next_prefs["ui_layout"] = cand_l

            meta["app_prefs"] = next_prefs
            meta["updated_at"] = _utc_iso()
            self.instance_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
            return {
                **next_prefs,
                "app_version": str(self.app_version or meta.get("app_version") or ""),
            }

    def set_hosted_sync(self, *, enabled: bool, endpoint: str = "") -> dict[str, Any]:
        ep = endpoint.strip()
        if enabled and not ep:
            raise ValueError("Hosted telemetry endpoint URL is required when hosted sync is enabled.")
        if ep:
            _validate_hosted_endpoint_url(ep)
        with self._lock:
            meta = self.get_instance_meta()
            meta["hosted_sync_enabled"] = bool(enabled)
            if endpoint or not enabled:
                meta["hosted_endpoint"] = ep
            meta["updated_at"] = _utc_iso()
            self.instance_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
        return {"ok": True, "instance": meta}

    def flush_hosted_sync(self, *, limit: int = 200, timeout: float = 8.0) -> dict[str, Any]:
        """Upload pending scrubbed telemetry batches when hosted sync is explicitly opted in."""
        meta = self.get_instance_meta()
        enabled = bool(meta.get("hosted_sync_enabled"))
        ep = str(meta.get("hosted_endpoint") or "").strip()
        if not enabled or not ep:
            return {
                "ok": False,
                "skipped": True,
                "uploaded": 0,
                "error": "Hosted telemetry sync is disabled or endpoint is not configured.",
                "instance": meta,
            }
        try:
            _validate_hosted_endpoint_url(ep)
        except ValueError as ve:
            return {
                "ok": False,
                "uploaded": 0,
                "error": str(ve),
                "instance": meta,
            }

        batch = self.export_pending_batch(limit=limit)
        events = batch.get("events") or []
        if not events:
            return {
                "ok": True,
                "uploaded": 0,
                "through_seq": 0,
                "remaining": 0,
                "instance": meta,
            }

        payload = {
            "schema_version": 1,
            "instance_id": str(meta.get("instance_id") or "unknown"),
            "app_version": self.app_version,
            "os": str(meta.get("os") or platform.system().lower()),
            "arch": str(meta.get("arch") or platform.machine().lower()),
            "max_seq": int(batch.get("max_seq") or 0),
            "count": len(events),
            "events": events,
        }
        req = urllib.request.Request(
            ep,
            data=json.dumps(payload, ensure_ascii=True).encode("utf-8"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "X-Satz-Instance": payload["instance_id"],
                "X-Satz-App-Version": self.app_version,
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=float(timeout)) as resp:
                status_code = int(getattr(resp, "status", 200) or 200)
                if status_code < 200 or status_code >= 300:
                    raise RuntimeError(f"HTTP {status_code}")
                _ = resp.read(256)
        except Exception as exc:
            clean_err = str(_scrub_value("error", str(exc)))[:180]
            with self._lock:
                meta = self.get_instance_meta()
                meta["last_sync_error"] = clean_err
                meta["updated_at"] = _utc_iso()
                self.instance_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
            return {"ok": False, "uploaded": 0, "error": clean_err, "instance": meta}

        ack = self.mark_exported_through(int(batch["max_seq"]))
        remaining = int(self.get_summary().get("totals", {}).get("unexported_events") or 0)
        with self._lock:
            meta = self.get_instance_meta()
            meta["last_sync_at"] = _utc_iso()
            meta["last_sync_error"] = ""
            meta["last_sync_count"] = len(events)
            meta["updated_at"] = _utc_iso()
            self.instance_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
        return {
            "ok": True,
            "status": status_code,
            "uploaded": len(events),
            "through_seq": int(ack.get("through_seq") or 0),
            "remaining": remaining,
            "instance": meta,
        }

    def _read_shell_crash_events(self, *, limit: int = 8) -> list[dict[str, Any]]:
        if not self.shell_events_path.is_file():
            return []
        try:
            raw = self.shell_events_path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            return []
        items: list[dict[str, Any]] = []
        for ln in raw.splitlines()[-max(1, min(50, int(limit) * 2)) :]:
            clean = ln.strip()
            if not clean:
                continue
            try:
                parsed = json.loads(clean)
            except Exception:
                continue
            if isinstance(parsed, dict):
                items.append(_scrub_value("shell_event", parsed))
        return items[-max(1, int(limit)) :]

    def _read_sidecar_log_tail(self, *, max_lines: int = 20) -> list[str]:
        if not self.sidecar_log_path.is_file():
            return []
        try:
            size = self.sidecar_log_path.stat().st_size
            with self.sidecar_log_path.open("rb") as fh:
                if size > 32768:
                    fh.seek(size - 32768)
                chunk = fh.read().decode("utf-8", errors="ignore")
        except Exception:
            return []
        lines = [ln.strip() for ln in chunk.splitlines() if ln.strip()]
        interesting = [
            ln
            for ln in lines
            if any(
                kw in ln.lower()
                for kw in ("error", "exception", "traceback", "failed", "warn", "critical", "[err]", "[satz-sidecar]")
            )
        ]
        chosen = interesting[-max(1, int(max_lines)) :] if interesting else lines[-min(8, max(1, int(max_lines))) :]
        return [str(_scrub_value("log_line", ln)) for ln in chosen if ln]

    def build_bug_report_context(
        self,
        *,
        window_minutes: int = 30,
        max_events: int = 40,
        include_log_tail: bool = True,
        runtime_meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Assemble a scrubbed chronological pre-bug timeline & log tail for bug reports."""
        meta = self.get_instance_meta()
        now_dt = datetime.now(timezone.utc)
        lim = max(5, min(100, int(max_events)))
        win_mins = max(1, min(1440, int(window_minutes)))
        cutoff_iso = (now_dt - timedelta(minutes=win_mins)).strftime("%Y-%m-%dT%H:%M:%SZ")

        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT seq, event_id, ts, subsystem, event_name, ok, duration_ms, error_code, metrics_json
                    FROM telemetry_events
                    WHERE ts >= ?
                    ORDER BY seq DESC
                    LIMIT ?
                    """,
                    (cutoff_iso, lim),
                ).fetchall()
                if len(rows) < min(10, lim):
                    rows = conn.execute(
                        """
                        SELECT seq, event_id, ts, subsystem, event_name, ok, duration_ms, error_code, metrics_json
                        FROM telemetry_events
                        ORDER BY seq DESC
                        LIMIT ?
                        """,
                        (min(lim, 25),),
                    ).fetchall()
                err_rows = conn.execute(
                    """
                    SELECT ts, subsystem, event_name, error_code, metrics_json
                    FROM telemetry_events
                    WHERE ok = 0
                    ORDER BY seq DESC
                    LIMIT 10
                    """
                ).fetchall()
            finally:
                conn.close()

        timeline: list[dict[str, Any]] = []
        for r in reversed(rows):
            item = dict(r)
            item["ok"] = bool(item.get("ok"))
            try:
                parsed_metrics = json.loads(item.pop("metrics_json") or "{}")
            except Exception:
                parsed_metrics = {}
            item["metrics"] = _scrub_value("metrics", parsed_metrics)
            item["error_code"] = _scrub_value("error", str(item.get("error_code") or ""))
            ev_dt = _parse_utc_iso(str(item.get("ts") or ""))
            item["rel_offset"] = _format_rel_offset(now_dt, ev_dt)
            timeline.append(item)

        recent_errors: list[dict[str, Any]] = []
        for er in err_rows:
            ed = dict(er)
            try:
                em = json.loads(ed.pop("metrics_json") or "{}")
            except Exception:
                em = {}
            ed["metrics"] = _scrub_value("metrics", em)
            ed["error_code"] = _scrub_value("error", str(ed.get("error_code") or ""))
            recent_errors.append(ed)

        shell_events = self._read_shell_crash_events(limit=8)
        log_tail = self._read_sidecar_log_tail(max_lines=18) if include_log_tail else []

        clean_runtime_meta = _scrub_value("runtime", runtime_meta or {})
        env_info = {
            "feedback_email": get_feedback_email(),
            "instance_prefix": str(meta.get("instance_id") or "unknown")[:12],
            "sidecar_version": self.app_version,
            "os": str(meta.get("os") or platform.system().lower()),
            "arch": str(meta.get("arch") or platform.machine().lower()),
            **(clean_runtime_meta if isinstance(clean_runtime_meta, dict) else {}),
        }

        lines: list[str] = [
            "--- Sidecar & Environment ---",
            f"Generated UTC: {now_dt.strftime('%Y-%m-%dT%H:%M:%SZ')}",
            f"Instance: {env_info['instance_prefix']} | OS: {env_info['os']} ({env_info['arch']}) | Sidecar: {env_info['sidecar_version']}",
        ]
        if env_info.get("unlocked") is not None:
            lines.append(
                f"Profile unlocked: {bool(env_info.get('unlocked'))} | Mail accounts: {int(env_info.get('mail_accounts_count') or 0)}"
            )
        if isinstance(env_info.get("roles"), dict) and env_info["roles"]:
            role_pairs = ", ".join(f"{k}={v}" for k, v in list(env_info["roles"].items())[:8])
            lines.append(f"Model roles: {role_pairs}")
        # v0.48 M0: Brain and lock diagnostics (counts, states and route labels only).
        brain_meta = env_info.get("brain")
        if isinstance(brain_meta, dict) and brain_meta:
            enc = brain_meta.get("encoder") if isinstance(brain_meta.get("encoder"), dict) else {}
            withheld = brain_meta.get("sensitive_withheld") if isinstance(brain_meta.get("sensitive_withheld"), dict) else {}
            lines.append(
                f"Brain: backend={brain_meta.get('backend') or 'legacy'} | encoder={enc.get('state') or 'unknown'}"
                f"/{enc.get('kind') or '-'} load_ms={enc.get('load_ms')} | sensitive withheld: "
                f"notes={int(withheld.get('notes') or 0)} brain_context={int(withheld.get('brain_context') or 0)}"
            )
            mbl = brain_meta.get("mail_brain_link") if isinstance(brain_meta.get("mail_brain_link"), dict) else {}
            if mbl and int(mbl.get("messages") or 0) > 0:
                lines.append(
                    f"Mail brain_link: messages={mbl.get('messages')} upserts/msg={mbl.get('upserts_per_message')} "
                    f"upsert_avg_ms={mbl.get('upsert_ms_avg')} upsert_max_ms={mbl.get('upsert_ms_max')}"
                )
            overruns = brain_meta.get("mail_budget_overrun_steps")
            if isinstance(overruns, dict) and overruns:
                lines.append("Mail budget overruns by slowest step: " + ", ".join(f"{k}={v}" for k, v in list(overruns.items())[:8]))
            for row in (brain_meta.get("locks") or [])[:5]:
                if isinstance(row, dict):
                    holders = ",".join(f"{k}:{v}" for k, v in (row.get("slow_holders") or {}).items())
                    lines.append(
                        f"Lock wait: {row.get('lock')} {row.get('label')} n={row.get('count')} "
                        f"p95={row.get('wait_p95_ms')}ms max={row.get('wait_max_ms')}ms holders={holders or '-'}"
                    )
            viol = brain_meta.get("guard_violations")
            if isinstance(viol, dict) and viol:
                lines.append("Slow work under store_lock: " + ", ".join(f"{k}={v}" for k, v in list(viol.items())[:8]))

        lines.append("")
        lines.append(f"--- Recent Events Leading Up To Report ({len(timeline)}) ---")
        if not timeline:
            lines.append("(no recent telemetry events recorded)")
        else:
            for ev in timeline:
                status_lbl = "OK" if ev.get("ok") else "ERR"
                dur_part = f" {ev['duration_ms']}ms" if ev.get("duration_ms") is not None else ""
                err_part = f" err={ev['error_code']}" if ev.get("error_code") else ""
                m_dict = ev.get("metrics") or {}
                m_str = ""
                if isinstance(m_dict, dict) and m_dict:
                    compact_items = [
                        f"{k}={v}"
                        for k, v in list(m_dict.items())[:5]
                        if v is not None and v != ""
                    ]
                    if compact_items:
                        m_str = " [" + ", ".join(compact_items) + "]"
                lines.append(
                    f"{ev['rel_offset']} | {ev['subsystem']}.{ev['event_name']} | {status_lbl}{dur_part}{err_part}{m_str}"
                )

        if recent_errors:
            lines.append("")
            lines.append(f"--- Recent Errors ({len(recent_errors)}) ---")
            for re_item in recent_errors[:8]:
                msg = ""
                if isinstance(re_item.get("metrics"), dict):
                    msg = str(re_item["metrics"].get("message") or "")
                detail = msg or str(re_item.get("error_code") or "")
                lines.append(f"{re_item.get('ts', '')} | {re_item.get('subsystem')}.{re_item.get('event_name')} | {detail}")

        if shell_events:
            lines.append("")
            lines.append(f"--- Shell Process Events ({len(shell_events)}) ---")
            for se in shell_events:
                lines.append(json.dumps(se, ensure_ascii=True))

        if log_tail:
            lines.append("")
            lines.append(f"--- Sidecar Log Tail ({len(log_tail)} lines, scrubbed) ---")
            lines.extend(log_tail)

        return {
            "ok": True,
            "generated_at": now_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "feedback_email": get_feedback_email(),
            "environment": env_info,
            "timeline_count": len(timeline),
            "error_count": len(recent_errors),
            "timeline": timeline,
            "recent_errors": recent_errors,
            "shell_events": shell_events,
            "sidecar_log_tail": log_tail,
            "formatted_text": "\n".join(lines),
        }
