"""
Multi-format CSV password importer (v0.35 M5).

Supports 5 export formats with automatic header detection:
  1. Chrome / Chromium / Edge / Brave (`name,url,username,password[,note]`)
  2. Firefox Lockwise (`url,username,password[,httpRealm,formActionOrigin,...]`)
  3. Safari / iCloud Keychain (`Title,URL,Username,Password[,Notes,OTPAuth]`)
  4. Bitwarden (`folder,favorite,type,name,notes,fields,reprompt,login_uri,login_username,login_password,login_totp`)
  5. 1Password (`Title,Url,Username,Password,Notes,Type` or `title,website,username,password,notes`)

Security invariants:
  - Parsed plaintext CSV rows stay in RAM-only preview slots (TTL 10 min, max 4 slots), cleared on lock.
  - `preview` NEVER returns password values to UI/logs (only title, origins, username, conflict status).
  - `commit` persists atomically into `vault.enc` and optionally securely zeros + unlinks the source `.csv`.
"""

from __future__ import annotations

import csv
import io
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from satz_passwords import (
    _normalize_login_entry,
    _parse_origin_parts,
    _secure_zero_and_unlink,
    _strip_www,
    canonicalize_origin_entry,
)

PREVIEW_TTL_SECONDS = 600.0
PREVIEW_MAX_SLOTS = 4
_ALLOWED_CSV_IMPORT_SUFFIXES = frozenset({".csv", ".txt"})


def _allowed_csv_read_roots() -> tuple[Path, ...]:
    home = Path.home()
    roots = [
        home / "Downloads",
        home / "Desktop",
        home / "Documents",
    ]
    resolved: list[Path] = []
    for r in roots:
        try:
            resolved.append(r.resolve())
        except Exception:
            pass
    return tuple(resolved)


def _allowed_csv_shred_roots() -> tuple[Path, ...]:
    home = Path.home()
    roots = [
        home / "Downloads",
        home / "Desktop",
    ]
    resolved: list[Path] = []
    for r in roots:
        try:
            resolved.append(r.resolve())
        except Exception:
            pass
    return tuple(resolved)


def _validate_csv_source_path(raw_path: str, *, for_shred: bool = False) -> Path:
    raw_p = Path(raw_path).expanduser()
    if raw_p.is_symlink():
        raise ValueError("Refusing symlink CSV import path.")
    p = raw_p.resolve(strict=False)
    if p.suffix.lower() not in _ALLOWED_CSV_IMPORT_SUFFIXES:
        raise ValueError("Only .csv or .txt password export files are permitted.")
    allowed_roots = _allowed_csv_shred_roots() if for_shred else _allowed_csv_read_roots()
    if not any(p != root and p.is_relative_to(root) for root in allowed_roots):
        scope = "Downloads or Desktop" if for_shred else "Downloads, Desktop, or Documents"
        raise ValueError(f"CSV file path must reside within {scope}.")
    return p


def _normalize_row_keys(raw_row: dict[Any, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in (raw_row or {}).items():
        if k is None:
            continue
        clean_k = str(k).strip().lstrip("\ufeff").lower().replace(" ", "_")
        out[clean_k] = "" if v is None else str(v)
    return out


def detect_csv_format(raw_headers: list[str]) -> str:
    clean_raw = [h.strip().lstrip("\ufeff") for h in raw_headers if h is not None]
    lower = {h.lower().replace(" ", "_") for h in clean_raw}

    if {"login_uri", "login_username", "login_password"}.issubset(lower) or (
        "login_password" in lower and ("login_uri" in lower or "login_username" in lower)
    ):
        return "bitwarden"
    if "formactionorigin" in lower or "httprealm" in lower:
        return "firefox"
    if "otpauth" in lower or ("title" in lower and "notes" in lower and "Title" in clean_raw and "URL" in clean_raw and "OTPAuth" in clean_raw):
        return "safari"
    if "website" in lower or ("type" in lower and "url" in lower and "notes" in lower) or ("Url" in clean_raw and "Title" in clean_raw):
        return "1password"
    if {"url", "username", "password"}.issubset(lower) or {"website", "username", "password"}.issubset(lower):
        if "notes" in lower and "Title" in clean_raw:
            return "safari"
        return "chrome"
    if any(k in lower for k in ("password", "login_password", "pass")) and any(
        k in lower for k in ("url", "login_uri", "website", "origin", "host", "hostname")
    ):
        return "chrome"
    raise ValueError("Unrecognized password CSV headers. Expected Chrome, Firefox, Safari, Bitwarden, or 1Password CSV.")


def _extract_origins_field(raw_val: str) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for part in str(raw_val or "").replace("\r", "\n").replace(",", "\n").splitlines():
        token = part.strip()
        if not token:
            continue
        if token.startswith("android://") or token.startswith("ios://"):
            continue
        if "://" not in token and "." in token and not any(c.isspace() for c in token):
            token = "https://" + token
        c = canonicalize_origin_entry(token)
        if c and (c.startswith("http://") or c.startswith("https://")) and c not in seen:
            seen.add(c)
            out.append(c)
    return out


def parse_password_csv(csv_text: str) -> tuple[str, list[dict[str, Any]], int]:
    """Parses raw CSV text into `(detected_format, normalized_entries, skipped_count)`."""
    clean_text = (csv_text or "").lstrip("\ufeff")
    if not clean_text.strip():
        raise ValueError("CSV file is empty.")
    reader = csv.DictReader(io.StringIO(clean_text))
    if not reader.fieldnames:
        raise ValueError("CSV file is missing a header row.")

    fmt = detect_csv_format(list(reader.fieldnames))
    parsed_entries: list[dict[str, Any]] = []
    skipped = 0

    for raw_row in reader:
        row = _normalize_row_keys(raw_row)
        row_type = row.get("type", "").strip().lower()
        if fmt == "bitwarden" and row_type and row_type != "login":
            skipped += 1
            continue
        if fmt == "1password" and row_type and row_type not in ("login", "password", "web", ""):
            skipped += 1
            continue

        raw_url = (
            row.get("login_uri")
            or row.get("url")
            or row.get("website")
            or row.get("origin")
            or row.get("host")
            or row.get("hostname")
            or row.get("formactionorigin")
            or ""
        )
        password = (
            row.get("login_password")
            or row.get("password")
            or row.get("pass")
            or ""
        )
        username = (
            row.get("login_username")
            or row.get("username")
            or row.get("user")
            or row.get("email")
            or row.get("login")
            or ""
        ).strip()
        title = (row.get("name") or row.get("title") or "").strip()
        notes = (row.get("notes") or row.get("note") or "").strip()

        origins = _extract_origins_field(raw_url)
        if not origins or not password:
            skipped += 1
            continue
        if not title:
            _, h, _ = _parse_origin_parts(origins[0])
            title = _strip_www(h) or origins[0]

        parsed_entries.append(
            {
                "title": title,
                "origins": origins,
                "username": username,
                "password": password,
                "notes": notes,
            }
        )

    return fmt, parsed_entries, skipped


def _host_keys_for_origins(origins: list[str]) -> set[str]:
    out: set[str] = set()
    for orig in origins:
        _, h, _ = _parse_origin_parts(orig)
        if h:
            out.add(_strip_www(h))
    return out


class PasswordCsvImportManager:
    """In-memory staging store for 5-format password CSV import previews."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._previews: dict[str, dict[str, Any]] = {}

    def clear_all(self) -> None:
        with self._lock:
            self._previews.clear()

    def _prune_locked(self) -> None:
        now = time.time()
        expired = [k for k, v in self._previews.items() if float(v.get("expires_at") or 0.0) <= now]
        for k in expired:
            self._previews.pop(k, None)

    def preview_import(
        self,
        pm: Any,
        *,
        path: str = "",
        csv_text: str = "",
    ) -> dict[str, Any]:
        with pm.lock:
            pm._check_autolock()
            if not pm.unlocked or not pm.active_profile_id:
                raise PermissionError("Unlock a profile before importing passwords.")
            existing_logins = list(pm._unlocked_logins_cache)

        source_path = ""
        raw_text = csv_text
        clean_path = (path or "").strip().strip('"').strip("'")
        if clean_path:
            p = _validate_csv_source_path(clean_path)
            if not p.exists() or not p.is_file():
                raise FileNotFoundError(f"CSV file not found: {p}")
            if p.stat().st_size > 20 * 1024 * 1024:
                raise ValueError("CSV file exceeds 20 MB safety limit.")
            raw_text = p.read_text(encoding="utf-8", errors="replace")
            source_path = str(p)

        fmt, candidates, skipped = parse_password_csv(raw_text)

        # Compare each candidate against unlocked logins (match on normalized host + lowercased username)
        existing_index: dict[tuple[str, str], dict[str, Any]] = {}
        for entry in existing_logins:
            uname = str(entry.get("username") or "").strip().lower()
            for hk in _host_keys_for_origins(entry.get("origins") or []):
                existing_index.setdefault((hk, uname), entry)

        staged_rows: list[dict[str, Any]] = []
        sample_rows: list[dict[str, Any]] = []
        counts = {"total": len(candidates), "new": 0, "conflicts": 0, "duplicates": 0, "skipped": skipped}

        for idx, cand in enumerate(candidates):
            uname_l = str(cand["username"] or "").strip().lower()
            matched_existing: dict[str, Any] | None = None
            for hk in _host_keys_for_origins(cand["origins"]):
                if (hk, uname_l) in existing_index:
                    matched_existing = existing_index[(hk, uname_l)]
                    break
            if matched_existing is not None:
                if str(matched_existing.get("password") or "") == cand["password"]:
                    status = "duplicate"
                    counts["duplicates"] += 1
                else:
                    status = "conflict"
                    counts["conflicts"] += 1
                match_id = str(matched_existing.get("id") or "")
            else:
                status = "new"
                counts["new"] += 1
                match_id = ""

            staged_rows.append(
                {
                    "index": idx,
                    "title": cand["title"],
                    "origins": cand["origins"],
                    "username": cand["username"],
                    "password": cand["password"],
                    "notes": cand["notes"],
                    "status": status,
                    "existing_id": match_id,
                }
            )
            if len(sample_rows) < 100:
                sample_rows.append(
                    {
                        "index": idx,
                        "title": cand["title"],
                        "origins": cand["origins"],
                        "username": cand["username"],
                        "status": status,
                    }
                )

        preview_id = f"imp_{uuid.uuid4().hex[:12]}"
        with self._lock:
            self._prune_locked()
            if len(self._previews) >= PREVIEW_MAX_SLOTS:
                oldest = min(self._previews.items(), key=lambda kv: float(kv[1].get("created_at") or 0.0))[0]
                self._previews.pop(oldest, None)
            now_ts = time.time()
            self._previews[preview_id] = {
                "preview_id": preview_id,
                "profile_id": str(pm.active_profile_id),
                "format": fmt,
                "source_path": source_path,
                "source_filename": Path(source_path).name if source_path else "pasted.csv",
                "rows": staged_rows,
                "counts": counts,
                "created_at": now_ts,
                "expires_at": now_ts + PREVIEW_TTL_SECONDS,
            }

        return {
            "ok": True,
            "preview_id": preview_id,
            "format": fmt,
            "source_filename": Path(source_path).name if source_path else "pasted.csv",
            "has_source_file": bool(source_path),
            "counts": counts,
            "rows": sample_rows,
        }

    def commit_import(
        self,
        pm: Any,
        *,
        preview_id: str,
        conflict_policy: str = "skip",
        shred_source: bool = False,
    ) -> dict[str, Any]:
        policy = (conflict_policy or "skip").strip().lower()
        if policy not in ("skip", "overwrite", "keep_both", "keep_existing"):
            raise ValueError("Invalid conflict_policy; expected skip, overwrite, or keep_both.")
        if policy == "keep_existing":
            policy = "skip"

        with pm.lock, self._lock:
            pm._check_autolock()
            if not pm.unlocked or not pm.active_profile_id:
                raise PermissionError("Profile is locked.")
            self._prune_locked()
            pid = (preview_id or "").strip()
            snap = self._previews.get(pid)
            if not snap or snap.get("profile_id") != pm.active_profile_id:
                raise KeyError("Import preview expired or not found.")

            src_path = str(snap.get("source_path") or "").strip()
            if shred_source and src_path:
                _validate_csv_source_path(src_path, for_shred=True)
            self._previews.pop(pid, None)
            now_ts = time.time()
            next_logins = [dict(e) for e in pm._unlocked_logins_cache]
            id_to_idx = {str(e.get("id") or ""): i for i, e in enumerate(next_logins)}

            added = 0
            updated = 0
            skipped = int((snap.get("counts") or {}).get("skipped") or 0)

            for row in snap.get("rows") or []:
                status = row.get("status")
                if status == "duplicate":
                    skipped += 1
                    continue
                if status == "conflict":
                    ex_id = str(row.get("existing_id") or "")
                    if policy == "skip":
                        skipped += 1
                        continue
                    if policy == "overwrite" and ex_id in id_to_idx:
                        idx = id_to_idx[ex_id]
                        cur = dict(next_logins[idx])
                        old_pw = str(cur.get("password") or "")
                        hist = list(cur.get("history") or [])
                        if old_pw and old_pw != row["password"]:
                            hist.insert(0, {"password": old_pw, "changed_at": now_ts})
                        cur["password"] = row["password"]
                        if row.get("notes"):
                            cur["notes"] = row["notes"]
                        merged_origins = list(cur.get("origins") or [])
                        for o in row.get("origins") or []:
                            if o not in merged_origins:
                                merged_origins.append(o)
                        cur["origins"] = merged_origins
                        cur["updated_at"] = now_ts
                        cur["history"] = hist
                        next_logins[idx] = _normalize_login_entry(cur, now=now_ts)
                        updated += 1
                        continue
                    # policy == "keep_both" falls through to creating a new entry

                new_entry = _normalize_login_entry(
                    {
                        "id": str(uuid.uuid4()),
                        "title": row["title"],
                        "origins": row["origins"],
                        "username": row["username"],
                        "password": row["password"],
                        "notes": row.get("notes") or "",
                        "created_at": now_ts,
                        "updated_at": now_ts,
                        "last_used_at": 0.0,
                        "times_used": 0,
                        "history": [],
                    },
                    now=now_ts,
                )
                id_to_idx[new_entry["id"]] = len(next_logins)
                next_logins.append(new_entry)
                added += 1

            pm._persist_active_vault(dict(pm._unlocked_env_cache), logins=next_logins)

            shredded = False
            src_path = str(snap.get("source_path") or "").strip()
            if shred_source and src_path:
                sp = _validate_csv_source_path(src_path, for_shred=True)
                if sp.exists() and sp.is_file():
                    _secure_zero_and_unlink(sp)
                    shredded = not sp.exists()

            return {
                "ok": True,
                "format": snap.get("format"),
                "added": added,
                "updated": updated,
                "skipped": skipped,
                "shredded": shredded,
                "logins_count": len(next_logins),
            }

    def discard_import(self, preview_id: str) -> dict[str, Any]:
        with self._lock:
            self._prune_locked()
            existed = self._previews.pop((preview_id or "").strip(), None) is not None
            return {"ok": True, "discarded": existed}
