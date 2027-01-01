#!/usr/bin/env python3
"""
Local Model Request & Response Capture Store for Satz Browser Evals (`v.0.30`).

Stores user requests and model communications locally in plain SQLite (`journal_mode=DELETE`):
- Unlocked profile: `<app_data_dir>/profiles/<profile_id>/eval_exchanges.sqlite`
- Pre-unlock / anonymous sessions: `<app_data_dir>/dev/evals/preunlock/eval_exchanges.sqlite`

Security & Privacy Invariants:
1. Secrets, API keys, Bearer/OAuth tokens, passwords, secret URL query params, and
   `origin == "settings"` credential values are stripped BEFORE touching disk.
2. Locked profile stores cannot be read, exported, or cleared while locked.
3. Plaintext email exports scrub personal PII (emails, Brain contacts, addresses, IBANs,
   phones, OS paths) by default via `sanitize_text_for_eval()` and enforce strict size caps.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from satz_scrubber import scrub_secrets

DEFAULT_RETENTION_DAYS = 30
DEFAULT_MAX_DB_BYTES = 100 * 1024 * 1024  # 100 MB per store
DEFAULT_EXPORT_MAX_BYTES = 1_000_000  # ~1 MB plaintext JSONL email cap

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SENSITIVE_FIELD_NAMES = frozenset(
    {
        "password",
        "passwd",
        "pwd",
        "secret",
        "api_key",
        "apikey",
        "client_secret",
        "access_token",
        "refresh_token",
        "token",
        "pin",
        "passcode",
        "authorization",
        "cookie",
    }
)


def _utc_iso(ts: float | None = None) -> str:
    val = float(ts if ts is not None else time.time())
    return datetime.fromtimestamp(val, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def default_local_tz_offset_min() -> int:
    """Returns JS-compatible timezone offset (`UTC - local` minutes, e.g. -60 for UTC+1)."""
    off = datetime.now().astimezone().utcoffset()
    if off is None:
        return 0
    return max(-840, min(840, -int(round(off.total_seconds() / 60.0))))


def resolve_tz_offset_min(tz_offset_min: int | str | None) -> int:
    if tz_offset_min is None or str(tz_offset_min).strip() == "":
        return default_local_tz_offset_min()
    try:
        val = int(tz_offset_min)
    except Exception as exc:
        raise ValueError(f"Invalid tz_offset_min: {tz_offset_min}") from exc
    return max(-840, min(840, val))


def local_today_date_str(tz_offset_min: int | str | None = None) -> str:
    offset = resolve_tz_offset_min(tz_offset_min)
    local_now = datetime.now(timezone.utc) - timedelta(minutes=offset)
    return local_now.strftime("%Y-%m-%d")


def local_date_range_to_utc_bounds(
    start_date: str | None = None,
    end_date: str | None = None,
    tz_offset_min: int | str | None = None,
) -> tuple[float, float, str, str, int]:
    """
    Converts local calendar `[start_date, end_date]` (inclusive YYYY-MM-DD) into
    UTC epoch `[start_ts, end_ts_exclusive)` using JS `getTimezoneOffset()` sign convention.
    Defaults both bounds to the user's local today.
    """
    offset = resolve_tz_offset_min(tz_offset_min)
    today_s = local_today_date_str(offset)
    s_str = str(start_date or "").strip() or today_s
    e_str = str(end_date or "").strip() or s_str

    if not _DATE_RE.match(s_str) or not _DATE_RE.match(e_str):
        raise ValueError("Dates must use YYYY-MM-DD format.")
    try:
        s_dt = datetime.strptime(s_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        e_dt = datetime.strptime(e_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except Exception as exc:
        raise ValueError("Invalid calendar date.") from exc

    if s_dt > e_dt:
        raise ValueError("start_date cannot be after end_date.")

    delta = timedelta(minutes=offset)
    start_utc = (s_dt + delta).timestamp()
    end_utc_exclusive = (e_dt + timedelta(days=1) + delta).timestamp()
    return start_utc, end_utc_exclusive, s_str, e_str, offset


def _collect_live_secret_literals(passwords: Any) -> list[str]:
    """Reads currently unlocked vault secrets strictly to scrub accidental echoes before disk writes."""
    if passwords is None or not getattr(passwords, "unlocked", False):
        return []
    seen_secrets: set[str] = set()
    secrets_out: list[str] = []
    lock = getattr(passwords, "lock", None)
    try:
        if lock is not None:
            lock.acquire()
        env_map = getattr(passwords, "_unlocked_env_cache", None)
        if isinstance(env_map, dict):
            for k, v in env_map.items():
                ks = str(k or "").upper()
                vs = str(v or "")
                if (
                    len(vs) >= 8
                    and vs not in seen_secrets
                    and any(tok in ks for tok in ("KEY", "SECRET", "PASS", "TOKEN", "AUTH", "CREDENTIAL", "PWD"))
                ):
                    seen_secrets.add(vs)
                    secrets_out.append(vs)
        logins_list = getattr(passwords, "_unlocked_logins_cache", None)
        if isinstance(logins_list, list):
            for entry in logins_list:
                if not isinstance(entry, dict):
                    continue
                pw = str(entry.get("password") or "")
                if len(pw) >= 8 and pw not in seen_secrets:
                    seen_secrets.add(pw)
                    secrets_out.append(pw)
                hist = entry.get("history")
                if isinstance(hist, list):
                    for h in hist:
                        if not isinstance(h, dict):
                            continue
                        hpw = str(h.get("password") or "")
                        if len(hpw) >= 8 and hpw not in seen_secrets:
                            seen_secrets.add(hpw)
                            secrets_out.append(hpw)
    except Exception:
        return []
    finally:
        if lock is not None:
            try:
                lock.release()
            except Exception:
                pass
    secrets_out.sort(key=len, reverse=True)
    return secrets_out[:128]


def _scrub_secret_text(
    raw: Any,
    *,
    live_secrets: list[str] | None = None,
    is_settings: bool = False,
    max_len: int | None = None,
) -> str:
    return scrub_secrets(
        raw,
        live_secrets=live_secrets,
        is_settings=is_settings,
        secret_repl="[REDACTED_SECRET]",
        max_len=max_len,
    )


def _scrub_secret_obj(
    obj: Any,
    *,
    live_secrets: list[str] | None = None,
    is_settings: bool = False,
    max_str_len: int = 2400,
    max_items: int = 40,
) -> Any:
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in list(obj.items())[:max_items]:
            ks = str(k)
            if ks.lower() in _SENSITIVE_FIELD_NAMES or any(
                tok in ks.lower() for tok in ("secret", "password", "api_key", "token")
            ):
                out[ks] = "[REDACTED]"
            else:
                out[ks] = _scrub_secret_obj(
                    v,
                    live_secrets=live_secrets,
                    is_settings=is_settings,
                    max_str_len=max_str_len,
                    max_items=max_items,
                )
        return out
    if isinstance(obj, list):
        return [
            _scrub_secret_obj(
                x,
                live_secrets=live_secrets,
                is_settings=is_settings,
                max_str_len=max_str_len,
                max_items=max_items,
            )
            for x in obj[:max_items]
        ]
    if isinstance(obj, str):
        return _scrub_secret_text(
            obj,
            live_secrets=live_secrets,
            is_settings=is_settings,
            max_len=max_str_len,
        )
    if isinstance(obj, (int, float, bool)) or obj is None:
        return obj
    return _scrub_secret_text(
        str(obj),
        live_secrets=live_secrets,
        is_settings=is_settings,
        max_len=max_str_len,
    )


def _scrub_export_value(
    val: Any,
    *,
    runtime: Any | None,
    email_map: dict[str, str],
    person_map: dict[str, str],
    live_secrets: list[str],
    is_settings: bool = False,
) -> Any:
    from satz_evals import sanitize_text_for_eval

    if isinstance(val, dict):
        return {
            str(k): _scrub_export_value(
                v,
                runtime=runtime,
                email_map=email_map,
                person_map=person_map,
                live_secrets=live_secrets,
                is_settings=is_settings,
            )
            for k, v in val.items()
        }
    if isinstance(val, list):
        return [
            _scrub_export_value(
                x,
                runtime=runtime,
                email_map=email_map,
                person_map=person_map,
                live_secrets=live_secrets,
                is_settings=is_settings,
            )
            for x in val
        ]
    if isinstance(val, str):
        cleaned = _scrub_secret_text(val, live_secrets=live_secrets, is_settings=is_settings)
        return sanitize_text_for_eval(
            cleaned,
            runtime=runtime,
            email_map=email_map,
            person_map=person_map,
        )
    return val


class EvalExchangeStore:
    """Local profile-isolated + pre-unlock-buffered store for model eval exchanges."""

    def __init__(
        self,
        app_data_dir: Path | str,
        *,
        passwords: Any | None = None,
        runtime: Any | None = None,
    ) -> None:
        self.app_data_dir = Path(app_data_dir)
        self.passwords = passwords
        self.runtime = runtime
        self.preunlock_dir = self.app_data_dir / "dev" / "evals" / "preunlock"
        self.preunlock_db_path = self.preunlock_dir / "eval_exchanges.sqlite"
        self.config_path = self.app_data_dir / "dev" / "evals" / "eval_capture_config.json"
        self._lock = threading.RLock()
        self._write_count = 0
        self._ensure_dirs()

    def _ensure_dirs(self) -> None:
        with self._lock:
            self.preunlock_dir.mkdir(parents=True, exist_ok=True)
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            if not self.config_path.is_file():
                self._write_config_unlocked(
                    {
                        "enabled": True,
                        "retention_days": DEFAULT_RETENTION_DAYS,
                        "max_db_bytes": DEFAULT_MAX_DB_BYTES,
                    }
                )

    def _write_config_unlocked(self, cfg: dict[str, Any]) -> None:
        self.config_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

    def get_config(self) -> dict[str, Any]:
        with self._lock:
            try:
                raw = json.loads(self.config_path.read_text(encoding="utf-8"))
            except Exception:
                raw = {}
            enabled = bool(raw.get("enabled", True))
            ret_days = max(1, min(365, int(raw.get("retention_days") or DEFAULT_RETENTION_DAYS)))
            max_db = max(1_000_000, min(1_000_000_000, int(raw.get("max_db_bytes") or DEFAULT_MAX_DB_BYTES)))
            return {
                "ok": True,
                "enabled": enabled,
                "retention_days": ret_days,
                "max_db_bytes": max_db,
            }

    def set_config(
        self,
        *,
        enabled: bool | None = None,
        retention_days: int | None = None,
        max_db_bytes: int | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            cur = self.get_config()
            next_cfg = {
                "enabled": cur["enabled"] if enabled is None else bool(enabled),
                "retention_days": (
                    cur["retention_days"]
                    if retention_days is None
                    else max(1, min(365, int(retention_days)))
                ),
                "max_db_bytes": (
                    cur["max_db_bytes"]
                    if max_db_bytes is None
                    else max(1_000_000, min(1_000_000_000, int(max_db_bytes)))
                ),
            }
            self._write_config_unlocked(next_cfg)
            return {"ok": True, **next_cfg}

    def _is_unlocked(self) -> tuple[bool, str]:
        pw = self.passwords
        if pw is None:
            return False, ""
        try:
            if hasattr(pw, "_check_autolock"):
                pw._check_autolock()
            unlocked = bool(getattr(pw, "unlocked", False))
            pid = str(getattr(pw, "active_profile_id", "") or "").strip()
            if unlocked and pid:
                return True, pid
        except Exception:
            pass
        return False, ""

    def _profile_db_path(self, profile_id: str) -> Path:
        if self.passwords is not None and hasattr(self.passwords, "get_profile_dir"):
            return Path(self.passwords.get_profile_dir(profile_id)) / "eval_exchanges.sqlite"
        return self.app_data_dir / "profiles" / profile_id / "eval_exchanges.sqlite"

    def _resolve_active_target(self) -> tuple[str, str, Path]:
        unlocked, pid = self._is_unlocked()
        if unlocked and pid:
            return "profile", pid, self._profile_db_path(pid)
        return "preunlock", "", self.preunlock_db_path

    def _connect(self, db_path: Path) -> sqlite3.Connection:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_path), timeout=3.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS eval_exchanges (
                id TEXT PRIMARY KEY,
                ts_utc REAL NOT NULL,
                storage_scope TEXT NOT NULL,
                profile_id TEXT NOT NULL DEFAULT '',
                conversation_id TEXT NOT NULL DEFAULT '',
                origin TEXT NOT NULL DEFAULT 'chat',
                exchange_kind TEXT NOT NULL DEFAULT 'chat',
                model_id TEXT NOT NULL DEFAULT '',
                provider_id TEXT NOT NULL DEFAULT '',
                effort_level TEXT NOT NULL DEFAULT '',
                user_request TEXT NOT NULL DEFAULT '',
                messages_meta_json TEXT NOT NULL DEFAULT '{}',
                tool_calls_json TEXT NOT NULL DEFAULT '[]',
                model_response TEXT NOT NULL DEFAULT '',
                sources_meta_json TEXT NOT NULL DEFAULT '[]',
                context_snippets_json TEXT NOT NULL DEFAULT '[]',
                status TEXT NOT NULL DEFAULT 'ok',
                error_code TEXT NOT NULL DEFAULT '',
                latency_ms REAL,
                approx_bytes INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_eval_ex_ts ON eval_exchanges(ts_utc)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_eval_ex_origin_ts ON eval_exchanges(origin, ts_utc)")
        return conn

    def _prune_db(self, conn: sqlite3.Connection, *, retention_days: int, max_db_bytes: int) -> None:
        cutoff = time.time() - float(max(1, retention_days)) * 86400.0
        with conn:
            conn.execute("DELETE FROM eval_exchanges WHERE ts_utc < ?", (cutoff,))
            row = conn.execute("SELECT COALESCE(SUM(approx_bytes), 0) AS total_b FROM eval_exchanges").fetchone()
            total_b = int(row["total_b"] or 0) if row else 0
            if total_b > max_db_bytes:
                target_b = int(max_db_bytes * 0.85)
                rows = conn.execute(
                    "SELECT id, approx_bytes FROM eval_exchanges ORDER BY ts_utc ASC"
                ).fetchall()
                to_del: list[str] = []
                running = total_b
                for r in rows:
                    if running <= target_b:
                        break
                    to_del.append(str(r["id"]))
                    running -= max(1, int(r["approx_bytes"] or 0))
                if to_del:
                    for i in range(0, len(to_del), 200):
                        chunk = to_del[i : i + 200]
                        placeholders = ",".join("?" for _ in chunk)
                        conn.execute(f"DELETE FROM eval_exchanges WHERE id IN ({placeholders})", chunk)

    def record_exchange(
        self,
        *,
        user_request: str,
        model_response: str = "",
        model_id: str = "",
        provider_id: str = "",
        effort_level: str = "",
        origin: str = "chat",
        exchange_kind: str = "chat",
        conversation_id: str = "",
        messages_meta: dict[str, Any] | None = None,
        tool_calls: list[dict[str, Any]] | None = None,
        sources_meta: list[dict[str, Any]] | None = None,
        context_snippets: list[dict[str, Any]] | None = None,
        status: str = "ok",
        error_code: str = "",
        latency_ms: float | None = None,
        ts_utc: float | None = None,
    ) -> dict[str, Any]:
        cfg = self.get_config()
        if not cfg["enabled"]:
            return {"ok": True, "skipped": True, "reason": "disabled"}

        norm_origin = str(origin or "chat").strip().lower()[:32] or "chat"
        is_settings = norm_origin in ("settings", "news_settings")
        live_secrets = _collect_live_secret_literals(self.passwords)

        clean_req = _scrub_secret_text(
            user_request, live_secrets=live_secrets, is_settings=is_settings, max_len=32_000
        )
        clean_resp = _scrub_secret_text(
            model_response, live_secrets=live_secrets, is_settings=is_settings, max_len=64_000
        )
        clean_err = _scrub_secret_text(
            error_code, live_secrets=live_secrets, is_settings=is_settings, max_len=512
        )
        clean_meta = _scrub_secret_obj(
            messages_meta or {}, live_secrets=live_secrets, is_settings=is_settings, max_str_len=1200, max_items=24
        )
        clean_tools = _scrub_secret_obj(
            tool_calls or [], live_secrets=live_secrets, is_settings=is_settings, max_str_len=1200, max_items=24
        )
        clean_sources = _scrub_secret_obj(
            sources_meta or [], live_secrets=live_secrets, is_settings=is_settings, max_str_len=400, max_items=20
        )
        clean_ctx = _scrub_secret_obj(
            (context_snippets or [])[:8],
            live_secrets=live_secrets,
            is_settings=is_settings,
            max_str_len=1200,
            max_items=8,
        )

        meta_json = json.dumps(clean_meta, ensure_ascii=False)
        tools_json = json.dumps(clean_tools, ensure_ascii=False)
        sources_json = json.dumps(clean_sources, ensure_ascii=False)
        ctx_json = json.dumps(clean_ctx, ensure_ascii=False)
        approx_bytes = (
            len(clean_req.encode("utf-8"))
            + len(clean_resp.encode("utf-8"))
            + len(meta_json.encode("utf-8"))
            + len(tools_json.encode("utf-8"))
            + len(sources_json.encode("utf-8"))
            + 220
        )

        ex_id = f"ex-{uuid.uuid4().hex[:16]}"
        now_ts = float(ts_utc if ts_utc is not None else time.time())
        # v0.46 E2 / v0.50 M7: `empty` and `stopped` preserve their own statuses rather than collapsing to `ok`.
        raw_status = str(status or "").strip().lower()
        if raw_status in ("empty", "stopped"):
            norm_status = raw_status
        else:
            norm_status = "error" if raw_status == "error" or clean_err else "ok"
        lat_val = round(float(latency_ms), 2) if latency_ms is not None else None

        with self._lock:
            scope, pid, db_path = self._resolve_active_target()
            conn = self._connect(db_path)
            try:
                with conn:
                    conn.execute(
                        """
                        INSERT INTO eval_exchanges (
                            id, ts_utc, storage_scope, profile_id, conversation_id,
                            origin, exchange_kind, model_id, provider_id, effort_level,
                            user_request, messages_meta_json, tool_calls_json, model_response,
                            sources_meta_json, context_snippets_json, status, error_code,
                            latency_ms, approx_bytes
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            ex_id,
                            now_ts,
                            scope,
                            pid,
                            str(conversation_id or "")[:96],
                            norm_origin,
                            str(exchange_kind or "chat").strip().lower()[:32],
                            str(model_id or "").strip()[:96],
                            str(provider_id or "").strip()[:48],
                            str(effort_level or "").strip().lower()[:24],
                            clean_req,
                            meta_json,
                            tools_json,
                            clean_resp,
                            sources_json,
                            ctx_json,
                            norm_status,
                            clean_err,
                            lat_val,
                            approx_bytes,
                        ),
                    )
                self._write_count += 1
                if self._write_count % 20 == 0 or approx_bytes >= 50_000:
                    self._prune_db(
                        conn,
                        retention_days=cfg["retention_days"],
                        max_db_bytes=cfg["max_db_bytes"],
                    )
            finally:
                conn.close()

        return {"ok": True, "id": ex_id, "storage_scope": scope, "approx_bytes": approx_bytes}

    def _fetch_rows_from_db(
        self,
        db_path: Path,
        start_utc: float,
        end_utc_exclusive: float,
    ) -> list[dict[str, Any]]:
        if not db_path.is_file():
            return []
        conn = self._connect(db_path)
        try:
            rows = conn.execute(
                """
                SELECT * FROM eval_exchanges
                WHERE ts_utc >= ? AND ts_utc < ?
                ORDER BY ts_utc ASC
                """,
                (float(start_utc), float(end_utc_exclusive)),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def _date_bounds_for_db(self, db_path: Path, tz_offset_min: int) -> tuple[str | None, str | None, int]:
        if not db_path.is_file():
            return None, None, 0
        conn = self._connect(db_path)
        try:
            row = conn.execute(
                "SELECT MIN(ts_utc) AS min_ts, MAX(ts_utc) AS max_ts, COUNT(*) AS cnt FROM eval_exchanges"
            ).fetchone()
            if not row or int(row["cnt"] or 0) == 0:
                return None, None, 0
            delta = timedelta(minutes=tz_offset_min)
            min_d = (datetime.fromtimestamp(float(row["min_ts"]), tz=timezone.utc) - delta).strftime("%Y-%m-%d")
            max_d = (datetime.fromtimestamp(float(row["max_ts"]), tz=timezone.utc) - delta).strftime("%Y-%m-%d")
            return min_d, max_d, int(row["cnt"])
        finally:
            conn.close()

    def _gather_rows_for_range(
        self,
        *,
        start_utc: float,
        end_utc_exclusive: float,
        include_preunlock: bool,
    ) -> tuple[str, list[dict[str, Any]], int, int]:
        unlocked, pid = self._is_unlocked()
        if unlocked and pid:
            prof_rows = self._fetch_rows_from_db(self._profile_db_path(pid), start_utc, end_utc_exclusive)
            pre_rows = self._fetch_rows_from_db(self.preunlock_db_path, start_utc, end_utc_exclusive)
            rows = [*prof_rows, *pre_rows] if include_preunlock else list(prof_rows)
            rows.sort(key=lambda r: float(r.get("ts_utc") or 0.0))
            return "profile", rows, len(prof_rows), len(pre_rows)
        pre_rows = self._fetch_rows_from_db(self.preunlock_db_path, start_utc, end_utc_exclusive)
        return "preunlock", pre_rows, 0, len(pre_rows)

    def summarize_range(
        self,
        *,
        start_date: str | None = None,
        end_date: str | None = None,
        tz_offset_min: int | str | None = None,
        include_preunlock: bool = False,
        max_bytes: int = DEFAULT_EXPORT_MAX_BYTES,
    ) -> dict[str, Any]:
        start_utc, end_utc, s_str, e_str, offset = local_date_range_to_utc_bounds(
            start_date, end_date, tz_offset_min
        )
        cfg = self.get_config()
        cap_bytes = max(10_000, min(3_000_000, int(max_bytes or DEFAULT_EXPORT_MAX_BYTES)))
        with self._lock:
            scope, rows, prof_ct, pre_ct = self._gather_rows_for_range(
                start_utc=start_utc,
                end_utc_exclusive=end_utc,
                include_preunlock=bool(include_preunlock),
            )
            unlocked, pid = self._is_unlocked()
            active_db = self._profile_db_path(pid) if (unlocked and pid) else self.preunlock_db_path
            earliest, latest, total_stored = self._date_bounds_for_db(active_db, offset)
            _, _, pre_total = self._date_bounds_for_db(self.preunlock_db_path, offset)

        est_bytes = sum(max(120, int(r.get("approx_bytes") or 0)) for r in rows)
        models: dict[str, int] = {}
        origins: dict[str, int] = {}
        err_ct = 0
        for r in rows:
            mid = str(r.get("model_id") or "unknown")
            models[mid] = models.get(mid, 0) + 1
            orig = str(r.get("origin") or "chat")
            origins[orig] = origins.get(orig, 0) + 1
            if str(r.get("status") or "") in ("error", "empty"):
                err_ct += 1

        return {
            "ok": True,
            "enabled": cfg["enabled"],
            "retention_days": cfg["retention_days"],
            "scope": scope,
            "start_date": s_str,
            "end_date": e_str,
            "tz_offset_min": offset,
            "include_preunlock": bool(include_preunlock) if scope == "profile" else True,
            "count": len(rows),
            "profile_count": prof_ct,
            "preunlock_count": pre_ct,
            "total_stored": total_stored,
            "preunlock_total_stored": pre_total,
            "error_count": err_ct,
            "estimated_bytes": est_bytes,
            "would_truncate": est_bytes > cap_bytes,
            "max_bytes": cap_bytes,
            "models": models,
            "origins": origins,
            "earliest_date": earliest,
            "latest_date": latest,
        }

    def export_range(
        self,
        *,
        start_date: str | None = None,
        end_date: str | None = None,
        tz_offset_min: int | str | None = None,
        include_preunlock: bool = False,
        scrub_pii: bool = True,
        include_context: bool = False,
        max_bytes: int = DEFAULT_EXPORT_MAX_BYTES,
        fmt: str = "jsonl",
    ) -> dict[str, Any]:
        start_utc, end_utc, s_str, e_str, offset = local_date_range_to_utc_bounds(
            start_date, end_date, tz_offset_min
        )
        norm_fmt = str(fmt or "jsonl").strip().lower()
        if norm_fmt not in ("jsonl", "json"):
            norm_fmt = "jsonl"
        cap_bytes = max(10_000, min(3_000_000, int(max_bytes or DEFAULT_EXPORT_MAX_BYTES)))

        with self._lock:
            scope, rows, prof_ct, pre_ct = self._gather_rows_for_range(
                start_utc=start_utc,
                end_utc_exclusive=end_utc,
                include_preunlock=bool(include_preunlock),
            )

        live_secrets = _collect_live_secret_literals(self.passwords)
        email_map: dict[str, str] = {}
        person_map: dict[str, str] = {}
        records: list[dict[str, Any]] = []

        for r in rows:
            is_settings = str(r.get("origin") or "") in ("settings", "news_settings")
            try:
                msg_meta = json.loads(r.get("messages_meta_json") or "{}")
            except Exception:
                msg_meta = {}
            try:
                tool_calls = json.loads(r.get("tool_calls_json") or "[]")
            except Exception:
                tool_calls = []
            try:
                src_meta = json.loads(r.get("sources_meta_json") or "[]")
            except Exception:
                src_meta = []
            try:
                ctx_snips = json.loads(r.get("context_snippets_json") or "[]") if include_context else []
            except Exception:
                ctx_snips = []

            rec: dict[str, Any] = {
                "schema_version": 1,
                "id": str(r.get("id") or ""),
                "ts_utc": float(r.get("ts_utc") or 0.0),
                "ts_iso": _utc_iso(float(r.get("ts_utc") or 0.0)),
                "storage_scope": str(r.get("storage_scope") or scope),
                "origin": str(r.get("origin") or "chat"),
                "exchange_kind": str(r.get("exchange_kind") or "chat"),
                "model_id": str(r.get("model_id") or ""),
                "provider_id": str(r.get("provider_id") or ""),
                "effort_level": str(r.get("effort_level") or ""),
                "user_request": str(r.get("user_request") or ""),
                "tool_calls": tool_calls,
                "model_response": str(r.get("model_response") or ""),
                "sources_meta": src_meta,
                "messages_meta": msg_meta,
                "status": str(r.get("status") or "ok"),
                "error_code": str(r.get("error_code") or ""),
                "latency_ms": r.get("latency_ms"),
            }
            if include_context and ctx_snips:
                rec["context_snippets"] = ctx_snips

            if scrub_pii:
                for key_s in (
                    "user_request",
                    "model_response",
                    "tool_calls",
                    "sources_meta",
                    "messages_meta",
                    "error_code",
                    "context_snippets",
                ):
                    if key_s in rec:
                        rec[key_s] = _scrub_export_value(
                            rec[key_s],
                            runtime=self.runtime,
                            email_map=email_map,
                            person_map=person_map,
                            live_secrets=live_secrets,
                            is_settings=is_settings,
                        )
            records.append(rec)

        total_count = len(records)
        included_records: list[dict[str, Any]] = []
        truncated = False

        if norm_fmt == "jsonl":
            lines: list[str] = []
            used_bytes = 0
            for rec in records:
                line = json.dumps(rec, ensure_ascii=False)
                line_b = len((line + "\n").encode("utf-8"))
                if lines and (used_bytes + line_b) > cap_bytes:
                    truncated = True
                    break
                if not lines and line_b > cap_bytes:
                    # Fit at least a compact first record rather than returning empty when 1 huge turn exists
                    compact_rec = dict(rec)
                    compact_rec["user_request"] = str(compact_rec.get("user_request") or "")[:2000]
                    compact_rec["model_response"] = str(compact_rec.get("model_response") or "")[:2000]
                    compact_rec.pop("context_snippets", None)
                    line = json.dumps(compact_rec, ensure_ascii=False)
                    line_b = len((line + "\n").encode("utf-8"))
                    truncated = True
                    included_records.append(compact_rec)
                    lines.append(line)
                    used_bytes += line_b
                    break
                included_records.append(rec)
                lines.append(line)
                used_bytes += line_b
            content = "\n".join(lines) + ("\n" if lines else "")
            mime_type = "application/x-ndjson"
            ext = "jsonl"
        else:
            envelope_base = {
                "schema_version": 1,
                "start_date": s_str,
                "end_date": e_str,
                "tz_offset_min": offset,
                "scrubbed_pii": bool(scrub_pii),
                "included_context": bool(include_context),
                "exchanges": [],
            }
            base_bytes = len(json.dumps(envelope_base, ensure_ascii=False).encode("utf-8"))
            used_bytes = base_bytes
            for rec in records:
                rec_b = len(json.dumps(rec, ensure_ascii=False).encode("utf-8")) + 2
                if included_records and (used_bytes + rec_b) > cap_bytes:
                    truncated = True
                    break
                included_records.append(rec)
                used_bytes += rec_b
            envelope = {
                **envelope_base,
                "included_count": len(included_records),
                "total_count": total_count,
                "truncated": truncated,
                "exchanges": included_records,
            }
            content = json.dumps(envelope, ensure_ascii=False, indent=2) + "\n"
            mime_type = "application/json"
            ext = "json"

        size_bytes = len(content.encode("utf-8"))
        date_tag = s_str if s_str == e_str else f"{s_str}_to_{e_str}"
        filename = f"satz-evals-{date_tag}.{ext}"

        models_used: dict[str, int] = {}
        for rec in included_records:
            m = str(rec.get("model_id") or "unknown")
            models_used[m] = models_used.get(m, 0) + 1
        models_line = ", ".join(f"{k} ({v})" for k, v in sorted(models_used.items())) or "none"

        summary_lines = [
            "=== Satz Eval Log Export (Plaintext) ===",
            f"Date range (local): {s_str} to {e_str} (tz_offset_min={offset})",
            f"Scope: {scope}" + (" + preunlock" if (scope == "profile" and include_preunlock and pre_ct > 0) else ""),
            f"Exchanges included: {len(included_records)} of {total_count}" + (" [TRUNCATED to fit size cap]" if truncated else ""),
            f"Scrubbed PII & secrets: {'yes' if scrub_pii else 'no'} | Context snippets: {'included' if include_context else 'omitted'}",
            f"Models: {models_line}",
            f"Attachment: {filename} ({size_bytes} bytes)",
        ]
        summary_text = "\n".join(summary_lines)
        preview_sample = content[:4000] + ("\n... (preview truncated)" if len(content) > 4000 else "")

        return {
            "ok": True,
            "filename": filename,
            "mime_type": mime_type,
            "format": norm_fmt,
            "content": content,
            "size_bytes": size_bytes,
            "included_count": len(included_records),
            "total_count": total_count,
            "profile_count": prof_ct,
            "preunlock_count": pre_ct,
            "truncated": truncated,
            "start_date": s_str,
            "end_date": e_str,
            "tz_offset_min": offset,
            "scrubbed_pii": bool(scrub_pii),
            "include_context": bool(include_context),
            "summary_text": summary_text,
            "preview_sample": preview_sample,
        }

    def clear_logs(
        self,
        *,
        scope: str = "active",
        start_date: str | None = None,
        end_date: str | None = None,
        tz_offset_min: int | str | None = None,
    ) -> dict[str, Any]:
        req_scope = str(scope or "active").strip().lower()
        if req_scope not in ("active", "profile", "preunlock", "both"):
            raise ValueError("scope must be 'active', 'profile', 'preunlock', or 'both'.")

        unlocked, pid = self._is_unlocked()
        if req_scope in ("profile", "both") and not (unlocked and pid):
            raise PermissionError("Unlock the active profile before clearing profile eval logs.")

        targets: list[Path] = []
        if req_scope == "preunlock":
            targets.append(self.preunlock_db_path)
        elif req_scope == "profile":
            targets.append(self._profile_db_path(pid))
        elif req_scope == "both":
            targets.append(self._profile_db_path(pid))
            targets.append(self.preunlock_db_path)
        else:
            targets.append(self._profile_db_path(pid) if (unlocked and pid) else self.preunlock_db_path)

        use_range = bool(str(start_date or "").strip() or str(end_date or "").strip())
        if use_range:
            start_utc, end_utc, _, _, _ = local_date_range_to_utc_bounds(
                start_date, end_date, tz_offset_min
            )
        else:
            start_utc, end_utc = 0.0, 0.0

        deleted = 0
        with self._lock:
            for dbp in targets:
                if not dbp.is_file():
                    continue
                conn = self._connect(dbp)
                try:
                    with conn:
                        if use_range:
                            cur = conn.execute(
                                "DELETE FROM eval_exchanges WHERE ts_utc >= ? AND ts_utc < ?",
                                (start_utc, end_utc),
                            )
                        else:
                            cur = conn.execute("DELETE FROM eval_exchanges")
                        deleted += int(cur.rowcount or 0)
                finally:
                    conn.close()

        return {"ok": True, "deleted": deleted, "scope": req_scope}
