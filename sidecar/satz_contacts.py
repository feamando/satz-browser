from __future__ import annotations

import csv
import datetime
import email.utils
import hashlib
import io
import json
import quopri
import re
import sqlite3
import threading
import time
import urllib.parse
import urllib.request
import uuid
from typing import Any, Callable


FREE_MAIL_DOMAINS = {
    "gmail.com",
    "googlemail.com",
    "yahoo.com",
    "hotmail.com",
    "outlook.com",
    "live.com",
    "icloud.com",
    "me.com",
    "aol.com",
    "protonmail.com",
    "proton.me",
    "mail.com",
    "yandex.com",
    "gmx.com",
    "gmx.de",
    "gmx.net",
    "web.de",
    "t-online.de",
    "zoho.com",
}

AUTOMATED_LOCAL_PARTS = {
    "noreply",
    "no-reply",
    "no_reply",
    "donotreply",
    "do-not-reply",
    "do_not_reply",
    "mailer-daemon",
    "postmaster",
    "bounce",
    "bounces",
    "notifications",
    "notification",
    "alert",
    "alerts",
    "newsletter",
    "newsletters",
    "marketing",
    "promo",
    "promos",
    "promotions",
    "updates",
    "update",
    "digest",
    "automated",
    "robot",
    "calendar-notification",
    "invitations",
    "magazine",
    "news",
    "campaigns",
    "campaign",
    "daemon",
}

AUTOMATED_SUBDOMAIN_PREFIXES = (
    "bounce.",
    "bounces.",
    "em.",
    "e.",
    "mail.",
    "mailer.",
    "newsletter.",
    "news.",
    "notifications.",
    "notify.",
    "point.",
    "promo.",
    "updates.",
)

LOCKABLE_METADATA_FIELDS = (
    "display_name",
    "given_name",
    "family_name",
    "nickname",
    "company",
    "role",
    "phone",
    "notes",
    "preferred_account_id",
)

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
REPLY_HASH_RE = re.compile(r"^(?:reply|r|bounce|verp|thread|case)\+[a-z0-9._\-]{6,}$", re.IGNORECASE)
HIGH_ENTROPY_HASH_RE = re.compile(r"^[a-f0-9]{18,}$|^[a-z0-9]{20,}$", re.IGNORECASE)
LONG_RANDOM_TOKEN_RE = re.compile(r"^[a-z0-9._\-]*[a-f0-9]{18,}[a-z0-9._\-]*$", re.IGNORECASE)


def normalize_email(raw: str | None) -> str:
    txt = str(raw or "").strip()
    if "<" in txt and ">" in txt:
        parsed = email.utils.getaddresses([txt])
        if parsed and parsed[0][1]:
            txt = parsed[0][1].strip()
    txt = txt.strip("<>\"' \t\r\n").lower()
    if not txt or "@" not in txt:
        return ""
    if not EMAIL_RE.match(txt):
        return ""
    return txt


def parse_rfc5322_addresses(raw: str | list[str] | None) -> list[tuple[str, str]]:
    """Parses RFC 5322 address headers into deduplicated `(clean_name, normalized_email)` pairs."""
    if not raw:
        return []
    vals = [raw] if isinstance(raw, str) else [str(v) for v in raw if v]
    seen: set[str] = set()
    out: list[tuple[str, str]] = []
    for disp_name, addr in email.utils.getaddresses(vals):
        norm = normalize_email(addr)
        if not norm or norm in seen:
            continue
        seen.add(norm)
        out.append((clean_display_name(disp_name, norm), norm))
    return out


def clean_display_name(raw_name: str | None, fallback_email: str = "") -> str:
    s = str(raw_name or "").strip().strip("\"'`")
    if not s:
        return ""
    s = re.sub(r"\s+", " ", s).strip()
    low = s.lower()
    norm_email = normalize_email(fallback_email)
    if norm_email and (low == norm_email or low == f"<{norm_email}>"):
        return ""
    if EMAIL_RE.match(s):
        return ""
    # Strip trailing email in brackets if embedded inside the name
    s = re.sub(r"\s*<[^<>@\s]+@[^<>@\s]+>\s*$", "", s).strip().strip("\"'")
    return s


def split_given_family(display_name: str) -> tuple[str, str]:
    clean = clean_display_name(display_name)
    if not clean:
        return ("", "")
    if "," in clean:
        parts = [p.strip() for p in clean.split(",", 1)]
        if parts[0] and parts[1]:
            return (parts[1].split()[0], parts[0])
    tokens = [t for t in clean.split(" ") if t]
    if len(tokens) == 1:
        return (tokens[0], "")
    return (tokens[0], " ".join(tokens[1:]))


def infer_email_label(addr: str) -> str:
    norm = normalize_email(addr)
    if not norm or "@" not in norm:
        return "other"
    domain = norm.rsplit("@", 1)[-1].lower()
    if domain in FREE_MAIL_DOMAINS:
        return "personal"
    if "." in domain:
        return "work"
    return "other"


def is_raw_local_part_name(display_name: str, emails: list[str]) -> bool:
    clean = clean_display_name(display_name).lower()
    if not clean:
        return True
    for em in emails:
        norm = normalize_email(em)
        if not norm:
            continue
        if clean == norm or clean == norm.split("@", 1)[0]:
            return True
    return False


def is_automated_address(
    addr: str,
    display_name: str = "",
    headers: dict[str, Any] | None = None,
    *,
    user_replied: bool = False,
) -> tuple[bool, str]:
    """
    Classifies automated/no-reply/bulk notification addresses.
    Returns `(is_automated, reason)`.
    """
    norm = normalize_email(addr)
    if not norm:
        return (True, "invalid_email")
    local_part, domain = norm.split("@", 1)
    local_base = local_part.split("+", 1)[0]
    tokens = [t for t in re.split(r"[._\-]+", local_base) if t]

    if REPLY_HASH_RE.match(local_part):
        return (True, "reply_hash_token")
    if local_base in AUTOMATED_LOCAL_PARTS or any(
        local_base.startswith(p) for p in ("noreply", "no-reply", "donotreply", "do-not-reply", "mailer-daemon")
    ):
        return (True, f"automated_local:{local_base}")
    if any(tok in ("noreply", "donotreply", "daemon", "notifications", "newsletter", "bounces") for tok in tokens):
        return (True, f"automated_token:{local_base}")

    if HIGH_ENTROPY_HASH_RE.match(local_part) or (len(local_part) >= 18 and LONG_RANDOM_TOKEN_RE.match(local_part)):
        return (True, "high_entropy_local_part")

    if len(local_part) >= 16:
        digits = sum(c.isdigit() for c in local_part)
        vowels = sum(c in "aeiouy" for c in local_part.lower())
        if digits >= 6 or (vowels <= 1 and re.fullmatch(r"[a-z0-9._\-]+", local_part)):
            return (True, "random_machine_address")

    if not user_replied:
        hdrs = headers or {}
        list_unsub = str(hdrs.get("list_unsubscribe") or hdrs.get("List-Unsubscribe") or "").strip()
        precedence = str(hdrs.get("precedence") or hdrs.get("Precedence") or "").strip().lower()
        auto_submitted = str(hdrs.get("auto_submitted") or hdrs.get("Auto-Submitted") or "").strip().lower()
        if auto_submitted and auto_submitted not in ("no", ""):
            return (True, "auto_submitted_header")
        if precedence in ("bulk", "list", "junk") and not any(t.isalpha() and len(t) >= 2 for t in tokens[:1] if local_base in ("info", "news", "team")):
            return (True, f"bulk_precedence:{precedence}")
        if list_unsub:
            return (True, "list_unsubscribe_marketing")
        if domain.startswith(AUTOMATED_SUBDOMAIN_PREFIXES) and local_base in (
            "info",
            "news",
            "mail",
            "hello",
            "service",
            "support",
            "orders",
            "store",
            "shop",
        ):
            return (True, "automated_subdomain_bulk")

    name_low = clean_display_name(display_name).lower()
    name_words = set(re.findall(r"[a-z0-9]+", name_low))
    if name_low in ("mailer-daemon", "mail delivery subsystem", "do not reply", "no-reply", "noreply"):
        return (True, "automated_display_name")
    if not user_replied and (
        name_words & {"notifications", "newsletter", "noreply", "donotreply", "automated", "unsubscribe"}
        or "no-reply" in name_low
        or "do not reply" in name_low
        or "mailer-daemon" in name_low
    ):
        return (True, "automated_display_name")

    return (False, "")


def _normalize_phone(raw: str | None) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    digits = re.sub(r"[^\d+]", "", s)
    return digits


def _extract_dsn_bounced_addresses(
    subject: str,
    body_text: str,
    sender_email: str,
    display_name: str = "",
) -> list[str]:
    low_subj = (subject or "").lower()
    low_sender = (sender_email or "").lower()
    low_name = (display_name or "").lower()
    looks_like_dsn = (
        "mailer-daemon" in low_sender
        or "postmaster@" in low_sender
        or "mail delivery subsystem" in low_name
        or "delivery status notification" in low_subj
        or "undelivered mail returned" in low_subj
        or "undeliverable" in low_subj
        or "failure notice" in low_subj
        or "returned mail" in low_subj
    )
    if not looks_like_dsn:
        return []
    found: set[str] = set()
    body = str(body_text or "")
    for pat in (
        r"Final-Recipient\s*:\s*(?:rfc822\s*;\s*)?([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})",
        r"Original-Recipient\s*:\s*(?:rfc822\s*;\s*)?([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})",
        r"(?:could not be delivered to|failed to deliver to|address not found|undeliverable to)[^@A-Za-z0-9]{0,20}([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})",
    ):
        for m in re.finditer(pat, body, re.IGNORECASE):
            norm = normalize_email(m.group(1))
            if norm and norm != low_sender:
                found.add(norm)
    return sorted(found)


def _fts_sanitize_query(raw: str) -> str:
    tokens = [tok for tok in re.findall(r"[A-Za-z0-9@._+\-]+", (raw or "").strip()) if tok]
    if not tokens:
        return ""
    parts: list[str] = []
    for tok in tokens[:8]:
        safe = tok.replace('"', "")
        if safe:
            parts.append(f'"{safe}"*')
    return " AND ".join(parts)


class ContactsManager:
    """
    Per-profile Contacts store in `mail.sqlite` (v0.21-mail-contacts).
    Shares `MailManager.db_lock` and `_ensure_connection()`.
    """

    def __init__(
        self,
        mail_manager: Any,
        *,
        people_fetcher: Callable[[str, str], dict[str, Any]] | None = None,
    ) -> None:
        self.mail = mail_manager
        self.runtime = getattr(mail_manager, "runtime", None)
        self.passwords = getattr(mail_manager, "passwords", None)
        self.people_fetcher = people_fetcher
        self._backfill_thread: threading.Thread | None = None

    # ── Schema & FTS5 Sync ────────────────────────────────────────────────
    @staticmethod
    def ensure_schema(conn: sqlite3.Connection) -> None:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS mail_sync_tombstones (
                table_name TEXT NOT NULL,
                row_key TEXT NOT NULL,
                deleted_at REAL NOT NULL DEFAULT 0.0,
                PRIMARY KEY (table_name, row_key)
            );

            CREATE TABLE IF NOT EXISTS contacts (
                id TEXT PRIMARY KEY,
                display_name TEXT NOT NULL DEFAULT '',
                given_name TEXT NOT NULL DEFAULT '',
                family_name TEXT NOT NULL DEFAULT '',
                nickname TEXT NOT NULL DEFAULT '',
                company TEXT NOT NULL DEFAULT '',
                role TEXT NOT NULL DEFAULT '',
                phone TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                preferred_account_id TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'active',
                pinned INTEGER NOT NULL DEFAULT 0,
                source TEXT NOT NULL DEFAULT 'mail_received',
                brain_slug TEXT NOT NULL DEFAULT '',
                locked_fields_json TEXT NOT NULL DEFAULT '[]',
                merged_into_id TEXT NOT NULL DEFAULT '',
                sent_count INTEGER NOT NULL DEFAULT 0,
                received_count INTEGER NOT NULL DEFAULT 0,
                last_sent_at REAL NOT NULL DEFAULT 0.0,
                last_received_at REAL NOT NULL DEFAULT 0.0,
                first_seen_at REAL NOT NULL DEFAULT 0.0,
                updated_at REAL NOT NULL DEFAULT 0.0
            );

            CREATE TABLE IF NOT EXISTS contact_emails (
                id TEXT PRIMARY KEY,
                contact_id TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                raw_display_name TEXT NOT NULL DEFAULT '',
                label TEXT NOT NULL DEFAULT 'other',
                is_primary INTEGER NOT NULL DEFAULT 0,
                verified_human INTEGER NOT NULL DEFAULT 1,
                sent_count INTEGER NOT NULL DEFAULT 0,
                received_count INTEGER NOT NULL DEFAULT 0,
                last_used_at REAL NOT NULL DEFAULT 0.0,
                bounced_at REAL NOT NULL DEFAULT 0.0,
                created_at REAL NOT NULL DEFAULT 0.0,
                FOREIGN KEY (contact_id) REFERENCES contacts(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS contact_aliases (
                id TEXT PRIMARY KEY,
                contact_id TEXT NOT NULL,
                alias TEXT NOT NULL,
                alias_norm TEXT NOT NULL,
                created_at REAL NOT NULL DEFAULT 0.0,
                UNIQUE(contact_id, alias_norm),
                FOREIGN KEY (contact_id) REFERENCES contacts(id) ON DELETE CASCADE
            );

            CREATE VIRTUAL TABLE IF NOT EXISTS contacts_fts USING fts5(
                contact_id UNINDEXED,
                display_name,
                aliases,
                emails,
                company,
                role,
                notes
            );

            CREATE INDEX IF NOT EXISTS idx_contacts_status_rank
                ON contacts(status, pinned DESC, last_sent_at DESC, sent_count DESC);
            CREATE INDEX IF NOT EXISTS idx_contact_emails_cid
                ON contact_emails(contact_id, is_primary DESC, last_used_at DESC);
            CREATE INDEX IF NOT EXISTS idx_contact_aliases_norm
                ON contact_aliases(alias_norm);

            CREATE TRIGGER IF NOT EXISTS trg_contacts_ai AFTER INSERT ON contacts
            BEGIN
                DELETE FROM mail_sync_tombstones WHERE table_name = 'contacts' AND row_key = NEW.id;
                UPDATE contacts SET updated_at = (julianday('now') - 2440587.5) * 86400.0
                WHERE id = NEW.id AND COALESCE(updated_at, 0.0) <= 0.0;
            END;

            CREATE TRIGGER IF NOT EXISTS trg_contacts_ad AFTER DELETE ON contacts
            BEGIN
                INSERT INTO mail_sync_tombstones (table_name, row_key, deleted_at)
                VALUES ('contacts', OLD.id, (julianday('now') - 2440587.5) * 86400.0)
                ON CONFLICT(table_name, row_key) DO UPDATE SET deleted_at = excluded.deleted_at;
            END;

            CREATE TRIGGER IF NOT EXISTS trg_contact_emails_ai AFTER INSERT ON contact_emails
            BEGIN
                DELETE FROM mail_sync_tombstones WHERE table_name = 'contact_emails' AND row_key = LOWER(NEW.email);
            END;

            CREATE TRIGGER IF NOT EXISTS trg_contact_emails_ad AFTER DELETE ON contact_emails
            BEGIN
                INSERT INTO mail_sync_tombstones (table_name, row_key, deleted_at)
                VALUES ('contact_emails', LOWER(OLD.email), (julianday('now') - 2440587.5) * 86400.0)
                ON CONFLICT(table_name, row_key) DO UPDATE SET deleted_at = excluded.deleted_at;
            END;

            CREATE TRIGGER IF NOT EXISTS trg_contact_aliases_ai AFTER INSERT ON contact_aliases
            BEGIN
                DELETE FROM mail_sync_tombstones WHERE table_name = 'contact_aliases' AND row_key = (NEW.contact_id || ':' || NEW.alias_norm);
            END;

            CREATE TRIGGER IF NOT EXISTS trg_contact_aliases_ad AFTER DELETE ON contact_aliases
            BEGIN
                INSERT INTO mail_sync_tombstones (table_name, row_key, deleted_at)
                VALUES ('contact_aliases', OLD.contact_id || ':' || OLD.alias_norm, (julianday('now') - 2440587.5) * 86400.0)
                ON CONFLICT(table_name, row_key) DO UPDATE SET deleted_at = excluded.deleted_at;
            END;
            """
        )

    @staticmethod
    def sync_fts_row(conn: sqlite3.Connection, contact_id: str) -> None:
        conn.execute("DELETE FROM contacts_fts WHERE contact_id = ?", (contact_id,))
        row = conn.execute(
            "SELECT id, display_name, nickname, company, role, notes, status FROM contacts WHERE id = ?",
            (contact_id,),
        ).fetchone()
        if not row or str(row["status"]) == "merged":
            return
        emails = [
            str(r["email"])
            for r in conn.execute("SELECT email FROM contact_emails WHERE contact_id = ?", (contact_id,)).fetchall()
        ]
        aliases = [
            str(r["alias"])
            for r in conn.execute("SELECT alias FROM contact_aliases WHERE contact_id = ?", (contact_id,)).fetchall()
        ]
        if row["nickname"]:
            aliases.append(str(row["nickname"]))
        conn.execute(
            """
            INSERT INTO contacts_fts (contact_id, display_name, aliases, emails, company, role, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                contact_id,
                str(row["display_name"] or ""),
                " ".join(dict.fromkeys(a for a in aliases if a)),
                " ".join(emails),
                str(row["company"] or ""),
                str(row["role"] or ""),
                str(row["notes"] or ""),
            ),
        )

    @staticmethod
    def rebuild_fts(conn: sqlite3.Connection) -> None:
        conn.execute("DELETE FROM contacts_fts")
        cids = [str(r["id"]) for r in conn.execute("SELECT id FROM contacts WHERE status != 'merged'").fetchall()]
        for cid in cids:
            ContactsManager.sync_fts_row(conn, cid)

    def _require_unlocked(self) -> None:
        if self.passwords is not None and not self.passwords.unlocked:
            raise PermissionError("Profile is locked.")

    def _own_account_emails(self, conn: sqlite3.Connection) -> set[str]:
        rows = conn.execute("SELECT email FROM accounts").fetchall()
        return {normalize_email(str(r["email"])) for r in rows if normalize_email(str(r["email"]))}

    @staticmethod
    def _locked_fields_set(row: sqlite3.Row | dict[str, Any]) -> set[str]:
        raw = row["locked_fields_json"] if isinstance(row, sqlite3.Row) else row.get("locked_fields_json")
        if not raw:
            return set()
        try:
            vals = json.loads(str(raw))
            if isinstance(vals, list):
                return {str(v) for v in vals}
        except Exception:
            pass
        return set()

    def _follow_merged_target(self, conn: sqlite3.Connection, contact_id: str) -> str:
        cur = contact_id
        for _ in range(10):
            row = conn.execute(
                "SELECT status, merged_into_id FROM contacts WHERE id = ?",
                (cur,),
            ).fetchone()
            if not row:
                return cur
            if str(row["status"]) == "merged" and str(row["merged_into_id"] or "").strip():
                cur = str(row["merged_into_id"]).strip()
                continue
            return cur
        return cur

    def _serialize_contact(self, conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
        cid = str(row["id"])
        email_rows = conn.execute(
            """
            SELECT id, contact_id, email, raw_display_name, label, is_primary, verified_human,
                   sent_count, received_count, last_used_at, bounced_at, created_at
            FROM contact_emails
            WHERE contact_id = ?
            ORDER BY is_primary DESC, last_used_at DESC, created_at ASC
            """,
            (cid,),
        ).fetchall()
        alias_rows = conn.execute(
            "SELECT alias FROM contact_aliases WHERE contact_id = ? ORDER BY created_at ASC",
            (cid,),
        ).fetchall()
        emails_list = [
            {
                "id": str(er["id"]),
                "email": str(er["email"]),
                "raw_display_name": str(er["raw_display_name"] or ""),
                "label": str(er["label"] or "other"),
                "is_primary": bool(er["is_primary"]),
                "verified_human": bool(er["verified_human"]),
                "sent_count": int(er["sent_count"] or 0),
                "received_count": int(er["received_count"] or 0),
                "last_used_at": float(er["last_used_at"] or 0.0),
                "bounced_at": float(er["bounced_at"] or 0.0),
            }
            for er in email_rows
        ]
        primary_email = ""
        has_bounced = False
        for em in emails_list:
            if not primary_email or em["is_primary"]:
                primary_email = em["email"]
                if em["is_primary"]:
                    break
        for em in emails_list:
            if float(em["bounced_at"]) > 0.0:
                has_bounced = True
                break
        locked = sorted(self._locked_fields_set(row))
        return {
            "id": cid,
            "display_name": str(row["display_name"] or ""),
            "given_name": str(row["given_name"] or ""),
            "family_name": str(row["family_name"] or ""),
            "nickname": str(row["nickname"] or ""),
            "company": str(row["company"] or ""),
            "role": str(row["role"] or ""),
            "phone": str(row["phone"] or ""),
            "notes": str(row["notes"] or ""),
            "preferred_account_id": str(row["preferred_account_id"] or ""),
            "status": str(row["status"] or "active"),
            "pinned": bool(row["pinned"]),
            "source": str(row["source"] or "mail_received"),
            "brain_slug": str(row["brain_slug"] or ""),
            "locked_fields": locked,
            "merged_into_id": str(row["merged_into_id"] or ""),
            "sent_count": int(row["sent_count"] or 0),
            "received_count": int(row["received_count"] or 0),
            "last_sent_at": float(row["last_sent_at"] or 0.0),
            "last_received_at": float(row["last_received_at"] or 0.0),
            "first_seen_at": float(row["first_seen_at"] or 0.0),
            "updated_at": float(row["updated_at"] or 0.0),
            "primary_email": primary_email,
            "has_bounced": has_bounced,
            "emails": emails_list,
            "aliases": [str(ar["alias"]) for ar in alias_rows],
        }

    def get_contact(self, contact_id: str) -> dict[str, Any] | None:
        self._require_unlocked()
        with self.mail.db_lock:
            conn = self.mail._ensure_connection()
            cid = self._follow_merged_target(conn, (contact_id or "").strip())
            row = conn.execute("SELECT * FROM contacts WHERE id = ?", (cid,)).fetchone()
            return self._serialize_contact(conn, row) if row else None

    def get_contact_by_email(self, email_addr: str) -> dict[str, Any] | None:
        self._require_unlocked()
        norm = normalize_email(email_addr)
        if not norm:
            return None
        with self.mail.db_lock:
            conn = self.mail._ensure_connection()
            row = conn.execute(
                """
                SELECT c.*
                FROM contact_emails ce
                JOIN contacts c ON c.id = ce.contact_id
                WHERE LOWER(ce.email) = ?
                LIMIT 1
                """,
                (norm,),
            ).fetchone()
            if not row:
                return None
            cid = self._follow_merged_target(conn, str(row["id"]))
            if cid != str(row["id"]):
                row = conn.execute("SELECT * FROM contacts WHERE id = ?", (cid,)).fetchone()
            return self._serialize_contact(conn, row) if row else None

    # ── Brain Integration (Invariant: ONLY status='active' human contacts) ─
    def _resolve_active_brain(self) -> Any | None:
        pm = self.passwords
        if pm is None or not pm.unlocked or not pm.active_profile_id:
            return None
        vault_path = pm.get_profile_vault_path(pm.active_profile_id)
        if not vault_path or not vault_path.exists():
            return None
        active_brain = getattr(self.runtime, "brain", None)
        if active_brain is not None and not getattr(active_brain, "locked", False):
            return active_brain
        try:
            from satz_brain import SatzBrain

            return SatzBrain(
                pm.get_profile_brain_dir(pm.active_profile_id),
                sgs_root=getattr(self.runtime, "sgs_root", None),
                locked=False,
            )
        except Exception:
            return None

    def project_contact_to_brain(self, contact_id: str, *, remove_if_inactive: bool = True) -> str:
        """
        Projects `status='active'` non-automated human contacts into SatzBrain (`Entities/People`).
        Removes Brain entity if the contact becomes `hidden`, `merged`, or automated.
        """
        brain = self._resolve_active_brain()
        if brain is None:
            return ""
        contact = self.get_contact(contact_id)
        if not contact:
            return ""
        status = str(contact.get("status") or "")
        primary = str(contact.get("primary_email") or "")
        emails = [str(e.get("email") or "") for e in (contact.get("emails") or []) if e.get("email")]
        all_auto = bool(emails) and all(is_automated_address(e, contact.get("display_name") or "")[0] for e in emails)
        existing_slug = str(contact.get("brain_slug") or "").strip()

        if status != "active" or all_auto or not primary:
            if remove_if_inactive and existing_slug:
                try:
                    brain.delete_entity(existing_slug)
                except Exception:
                    pass
                with self.mail.db_lock:
                    conn = self.mail._ensure_connection()
                    conn.execute("UPDATE contacts SET brain_slug = '' WHERE id = ?", (contact["id"],))
                    conn.commit()
            return ""

        disp_name = clean_display_name(contact.get("display_name"), primary)
        person_name = disp_name or primary.split("@", 1)[0]
        last_ts = max(float(contact.get("last_sent_at") or 0.0), float(contact.get("last_received_at") or 0.0))
        attrs: dict[str, Any] = {
            "email": primary,
            "contact_id": contact["id"],
            "$source": f"contact:{contact['id']}",
        }
        if len(emails) > 1:
            attrs["emails"] = emails
        if contact.get("company"):
            attrs["company"] = str(contact["company"])
        if contact.get("role"):
            attrs["role"] = str(contact["role"])
        if contact.get("phone"):
            attrs["phone"] = str(contact["phone"])
        if contact.get("nickname"):
            attrs["nickname"] = str(contact["nickname"])
        if last_ts > 0.0:
            attrs["last_contact"] = datetime.datetime.fromtimestamp(last_ts, tz=datetime.timezone.utc).strftime("%Y-%m-%d")

        aliases = list(dict.fromkeys([a for a in ([disp_name, contact.get("nickname")] + (contact.get("aliases") or []) + emails) if a]))
        rels = [{"type": "works_for", "target": f"[[{contact['company']}]]"}] if contact.get("company") else []
        summary = (
            f"Contact {person_name} ({primary})"
            + (f", {contact['role']} at {contact['company']}" if contact.get("role") and contact.get("company") else f", {contact['company']}" if contact.get("company") else "")
            + f". Sent: {contact.get('sent_count', 0)}, Received: {contact.get('received_count', 0)}."
        )
        content_lines = [f"Contact {person_name} <{primary}>."]
        if contact.get("notes"):
            content_lines.append(str(contact["notes"]))
        try:
            ent = brain.upsert_entity(
                entity_type="person",
                name=person_name,
                summary=summary,
                attributes=attrs,
                content="\n\n".join(content_lines),
                relationships=rels,
                aliases=aliases,
                source_url=f"contact:{contact['id']}",
                tier=1,
                actor="mail/contacts",
            )
            new_slug = str((ent or {}).get("slug") or "")
            if new_slug and new_slug != existing_slug:
                with self.mail.db_lock:
                    conn = self.mail._ensure_connection()
                    conn.execute("UPDATE contacts SET brain_slug = ? WHERE id = ?", (new_slug, contact["id"]))
                    conn.commit()
            return new_slug
        except Exception:
            return existing_slug

    # ── C1 · Continuous Update Engine & Automated-Sender Quarantine ───────
    def mark_bounced_if_dsn(
        self,
        *,
        sender_email: str,
        display_name: str = "",
        subject: str = "",
        body_text: str = "",
        timestamp: float | None = None,
    ) -> list[str]:
        norm_sender = normalize_email(sender_email)
        targets = _extract_dsn_bounced_addresses(subject, body_text, norm_sender, display_name)
        if not targets:
            return []
        now_ts = float(timestamp or time.time())
        marked: list[str] = []
        with self.mail.db_lock:
            conn = self.mail._ensure_connection()
            for target_email in targets:
                res = conn.execute(
                    "UPDATE contact_emails SET bounced_at = MAX(bounced_at, ?) WHERE LOWER(email) = ?",
                    (now_ts, target_email),
                )
                if res.rowcount > 0:
                    marked.append(target_email)
            if marked:
                conn.commit()
        return marked

    def upsert_contact_from_mail(
        self,
        email_addr: str,
        display_name: str = "",
        *,
        direction: str = "inbound",
        account_id: str = "",
        sig_meta: dict[str, str] | None = None,
        headers: dict[str, Any] | None = None,
        is_email_label: bool = False,
        user_replied: bool = False,
        message_count_hint: int | None = None,
        timestamp: float | None = None,
        project_brain: bool = True,
    ) -> dict[str, Any] | None:
        self._require_unlocked()
        norm = normalize_email(email_addr)
        if not norm:
            return None
        now_ts = float(timestamp or time.time())
        dir_norm = "outbound" if str(direction).lower() == "outbound" else "inbound"
        cleaned_name = clean_display_name(display_name, norm)
        sig = sig_meta or {}

        with self.mail.db_lock:
            conn = self.mail._ensure_connection()
            own_emails = self._own_account_emails(conn)
            if norm in own_emails:
                return None

            existing_em = conn.execute(
                "SELECT * FROM contact_emails WHERE LOWER(email) = ?",
                (norm,),
            ).fetchone()
            contact_row = None
            target_cid = ""
            if existing_em:
                target_cid = self._follow_merged_target(conn, str(existing_em["contact_id"]))
                contact_row = conn.execute("SELECT * FROM contacts WHERE id = ?", (target_cid,)).fetchone()

            if contact_row is not None:
                cur_status = str(contact_row["status"] or "active")
                if cur_status == "hidden" and dir_norm != "outbound":
                    return None

            is_auto, _reason = is_automated_address(
                norm,
                cleaned_name,
                headers=headers,
                user_replied=(dir_norm == "outbound" or user_replied),
            )
            if dir_norm != "outbound" and is_auto:
                return None

            if contact_row is None:
                tomb = conn.execute(
                    "SELECT deleted_at FROM mail_sync_tombstones WHERE table_name = 'contact_emails' AND row_key = ?",
                    (norm,),
                ).fetchone()
                if tomb and dir_norm != "outbound":
                    return None

                if dir_norm == "outbound" or user_replied:
                    init_status = "active"
                else:
                    if not is_email_label:
                        return None
                    cnt = message_count_hint
                    if cnt is None:
                        r_cnt = conn.execute(
                            """
                            SELECT COUNT(*) AS c
                            FROM messages m
                            JOIN labels l ON l.message_id = m.id
                            WHERE LOWER(m.from_addr) = ? AND l.label = 'email'
                            """,
                            (norm,),
                        ).fetchone()
                        cnt = int(r_cnt["c"] if r_cnt else 0)
                    if cnt < 2:
                        return None
                    init_status = "suggested"

                target_cid = f"ct-{uuid.uuid4().hex[:12]}"
                given, family = split_given_family(cleaned_name)
                company_val = clean_display_name(sig.get("company"))
                role_val = str(sig.get("role") or "").strip()
                phone_val = _normalize_phone(sig.get("phone"))
                source_val = "mail_sent" if dir_norm == "outbound" else "mail_received"
                sent_inc = 1 if dir_norm == "outbound" else 0
                recv_inc = 1 if dir_norm == "inbound" else 0
                last_s = now_ts if dir_norm == "outbound" else 0.0
                last_r = now_ts if dir_norm == "inbound" else 0.0
                conn.execute(
                    """
                    INSERT INTO contacts (
                        id, display_name, given_name, family_name, nickname,
                        company, role, phone, notes, preferred_account_id,
                        status, pinned, source, brain_slug, locked_fields_json,
                        merged_into_id, sent_count, received_count,
                        last_sent_at, last_received_at, first_seen_at, updated_at
                    ) VALUES (?, ?, ?, ?, '', ?, ?, ?, '', ?, ?, 0, ?, '', '[]', '', ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        target_cid,
                        cleaned_name,
                        given,
                        family,
                        company_val,
                        role_val,
                        phone_val,
                        account_id if dir_norm == "outbound" else "",
                        init_status,
                        source_val,
                        sent_inc,
                        recv_inc,
                        last_s,
                        last_r,
                        now_ts,
                        now_ts,
                    ),
                )
                ce_id = f"ce-{uuid.uuid4().hex[:12]}"
                conn.execute(
                    """
                    INSERT INTO contact_emails (
                        id, contact_id, email, raw_display_name, label,
                        is_primary, verified_human, sent_count, received_count,
                        last_used_at, bounced_at, created_at
                    ) VALUES (?, ?, ?, ?, ?, 1, 1, ?, ?, ?, 0.0, ?)
                    """,
                    (
                        ce_id,
                        target_cid,
                        norm,
                        cleaned_name,
                        infer_email_label(norm),
                        sent_inc,
                        recv_inc,
                        now_ts,
                        now_ts,
                    ),
                )
                self.sync_fts_row(conn, target_cid)
                conn.commit()
                result_status = init_status
            else:
                locked = self._locked_fields_set(contact_row)
                cur_status = str(contact_row["status"] or "active")
                next_status = "active" if (dir_norm == "outbound" or user_replied) else cur_status
                next_disp = str(contact_row["display_name"] or "")
                next_given = str(contact_row["given_name"] or "")
                next_family = str(contact_row["family_name"] or "")
                if cleaned_name and "display_name" not in locked and is_raw_local_part_name(next_disp, [norm]):
                    next_disp = cleaned_name
                    g_new, f_new = split_given_family(cleaned_name)
                    if "given_name" not in locked and not next_given:
                        next_given = g_new
                    if "family_name" not in locked and not next_family:
                        next_family = f_new

                next_company = str(contact_row["company"] or "")
                if not next_company and "company" not in locked and sig.get("company"):
                    next_company = str(sig["company"]).strip()
                next_role = str(contact_row["role"] or "")
                if not next_role and "role" not in locked and sig.get("role"):
                    next_role = str(sig["role"]).strip()
                next_phone = str(contact_row["phone"] or "")
                if not next_phone and "phone" not in locked and sig.get("phone"):
                    next_phone = _normalize_phone(sig["phone"])
                next_pref_acct = str(contact_row["preferred_account_id"] or "")
                if dir_norm == "outbound" and account_id and "preferred_account_id" not in locked and not next_pref_acct:
                    next_pref_acct = account_id

                sent_inc = 1 if dir_norm == "outbound" else 0
                recv_inc = 1 if dir_norm == "inbound" else 0
                last_s = max(float(contact_row["last_sent_at"] or 0.0), now_ts if dir_norm == "outbound" else 0.0)
                last_r = max(float(contact_row["last_received_at"] or 0.0), now_ts if dir_norm == "inbound" else 0.0)
                conn.execute(
                    """
                    UPDATE contacts
                    SET display_name = ?, given_name = ?, family_name = ?,
                        company = ?, role = ?, phone = ?, preferred_account_id = ?,
                        status = ?,
                        sent_count = sent_count + ?,
                        received_count = received_count + ?,
                        last_sent_at = ?, last_received_at = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        next_disp,
                        next_given,
                        next_family,
                        next_company,
                        next_role,
                        next_phone,
                        next_pref_acct,
                        next_status,
                        sent_inc,
                        recv_inc,
                        last_s,
                        last_r,
                        now_ts,
                        target_cid,
                    ),
                )
                if existing_em:
                    conn.execute(
                        """
                        UPDATE contact_emails
                        SET raw_display_name = CASE WHEN raw_display_name = '' AND ? != '' THEN ? ELSE raw_display_name END,
                            sent_count = sent_count + ?,
                            received_count = received_count + ?,
                            last_used_at = MAX(last_used_at, ?)
                        WHERE id = ?
                        """,
                        (cleaned_name, cleaned_name, sent_inc, recv_inc, now_ts, str(existing_em["id"])),
                    )
                self.sync_fts_row(conn, target_cid)
                conn.commit()
                result_status = next_status

        if project_brain and result_status == "active":
            self.project_contact_to_brain(target_cid)
        return self.get_contact(target_cid)

    def record_sent_recipients(
        self,
        account_id: str,
        to_list: list[Any],
        cc_list: list[Any] | None = None,
        bcc_list: list[Any] | None = None,
        *,
        timestamp: float | None = None,
        project_brain: bool = True,
    ) -> list[str]:
        self._require_unlocked()
        now_ts = float(timestamp or time.time())
        pairs: list[tuple[str, str]] = []
        for group in (to_list, cc_list or [], bcc_list or []):
            for item in group:
                if isinstance(item, dict):
                    em = normalize_email(item.get("email") or item.get("addr"))
                    nm = clean_display_name(item.get("name"), em)
                    if em:
                        pairs.append((nm, em))
                elif isinstance(item, str):
                    pairs.extend(parse_rfc5322_addresses(item))
        updated_ids: list[str] = []
        seen_emails: set[str] = set()
        for nm, em in pairs:
            if em in seen_emails:
                continue
            seen_emails.add(em)
            ct = self.upsert_contact_from_mail(
                em,
                nm,
                direction="outbound",
                account_id=account_id,
                timestamp=now_ts,
                project_brain=project_brain,
            )
            if ct:
                updated_ids.append(str(ct["id"]))
        return updated_ids

    def schedule_backfill_if_needed(self) -> None:
        if self.passwords is None or not self.passwords.unlocked:
            return
        with self.mail.db_lock:
            conn = self.mail._ensure_connection()
            row = conn.execute(
                "SELECT value FROM mail_settings WHERE key = 'contacts_backfilled_v1'"
            ).fetchone()
            if row and str(row["value"]) == "1":
                return
        if self._backfill_thread is not None and self._backfill_thread.is_alive():
            return

        def _worker() -> None:
            try:
                self.backfill_contacts_from_mail(force=False)
            except Exception:
                pass

        self._backfill_thread = threading.Thread(
            target=_worker,
            name="satz-contacts-backfill",
            daemon=True,
        )
        self._backfill_thread.start()

    def backfill_contacts_from_mail(self, *, force: bool = False) -> dict[str, Any]:
        self._require_unlocked()
        with self.mail.db_lock:
            conn = self.mail._ensure_connection()
            if not force:
                done = conn.execute(
                    "SELECT value FROM mail_settings WHERE key = 'contacts_backfilled_v1'"
                ).fetchone()
                if done and str(done["value"]) == "1":
                    return {"ok": True, "already_backfilled": True, "processed_outbound": 0, "processed_inbound": 0, "processed_brain": 0}
            own_emails = self._own_account_emails(conn)
            sent_rows = conn.execute(
                """
                SELECT account_id, folder, from_addr, from_name, to_json, cc_json, date, answered
                FROM messages
                WHERE hidden = 0
                  AND UPPER(TRIM(folder)) IN (
                      'SENT', 'SENT ITEMS', 'SENT MESSAGES',
                      '[GMAIL]/SENT MAIL', '[GOOGLE MAIL]/SENT MAIL',
                      'GESENDET', 'INBOX.SENT'
                  )
                ORDER BY date ASC
                """
            ).fetchall()
            outbox_rows = conn.execute(
                "SELECT account_id, to_json, cc_json, bcc_json, sent_at, created_at FROM outbox WHERE status = 'sent'"
            ).fetchall()
            inbound_rows = conn.execute(
                """
                SELECT m.account_id, m.from_addr, m.from_name, m.date, m.answered,
                       m.list_unsubscribe, m.subject, m.body_text, m.sender_header,
                       COALESCE(l.label, '') AS label
                FROM messages m
                LEFT JOIN labels l ON l.message_id = m.id
                WHERE m.hidden = 0
                ORDER BY m.date ASC
                """
            ).fetchall()

        outbound_count = 0
        inbound_count = 0
        brain_count = 0
        replied_senders: set[str] = set()
        inbound_email_counts: dict[str, int] = {}

        for r in sent_rows:
            acct_id = str(r["account_id"] or "")
            ts = float(r["date"] or time.time())
            try:
                to_l = json.loads(str(r["to_json"] or "[]"))
                cc_l = json.loads(str(r["cc_json"] or "[]"))
            except Exception:
                to_l, cc_l = [], []
            for entry in (to_l or []) + (cc_l or []):
                em = normalize_email(entry.get("email") if isinstance(entry, dict) else entry)
                if em and em not in own_emails:
                    replied_senders.add(em)
            ids = self.record_sent_recipients(acct_id, to_l, cc_l, timestamp=ts, project_brain=False)
            outbound_count += len(ids)

        for ob in outbox_rows:
            acct_id = str(ob["account_id"] or "")
            ts = float(ob["sent_at"] or ob["created_at"] or time.time())
            try:
                to_l = json.loads(str(ob["to_json"] or "[]"))
                cc_l = json.loads(str(ob["cc_json"] or "[]"))
                bcc_l = json.loads(str(ob["bcc_json"] or "[]"))
            except Exception:
                to_l, cc_l, bcc_l = [], [], []
            for em_raw in (to_l or []) + (cc_l or []) + (bcc_l or []):
                em = normalize_email(em_raw)
                if em and em not in own_emails:
                    replied_senders.add(em)
            ids = self.record_sent_recipients(acct_id, to_l, cc_l, bcc_l, timestamp=ts, project_brain=False)
            outbound_count += len(ids)

        for ir in inbound_rows:
            fa = normalize_email(str(ir["from_addr"] or ""))
            if not fa or fa in own_emails:
                continue
            self.mark_bounced_if_dsn(
                sender_email=fa,
                display_name=str(ir["from_name"] or ""),
                subject=str(ir["subject"] or ""),
                body_text=str(ir["body_text"] or ""),
                timestamp=float(ir["date"] or time.time()),
            )
            lbl = str(ir["label"] or "").lower()
            if int(ir["answered"] or 0) == 1:
                replied_senders.add(fa)
            if lbl == "email" or not lbl:
                inbound_email_counts[fa] = inbound_email_counts.get(fa, 0) + 1

        for ir in inbound_rows:
            fa = normalize_email(str(ir["from_addr"] or ""))
            if not fa or fa in own_emails:
                continue
            lbl = str(ir["label"] or "").lower()
            is_email = (lbl == "email") or (not lbl)
            did_reply = (fa in replied_senders) or int(ir["answered"] or 0) == 1
            if not did_reply and (not is_email or inbound_email_counts.get(fa, 0) < 2):
                continue
            ct = self.upsert_contact_from_mail(
                fa,
                str(ir["from_name"] or ""),
                direction="inbound",
                account_id=str(ir["account_id"] or ""),
                headers={"list_unsubscribe": str(ir["list_unsubscribe"] or "")},
                is_email_label=is_email,
                user_replied=did_reply,
                message_count_hint=inbound_email_counts.get(fa, 0),
                timestamp=float(ir["date"] or time.time()),
                project_brain=False,
            )
            if ct:
                inbound_count += 1

        brain = self._resolve_active_brain()
        if brain is not None:
            try:
                for ent in brain.list_entities():
                    if str(ent.get("$type") or "") != "person":
                        continue
                    attrs = ent.get("attributes") or {}
                    em_val = normalize_email(str(attrs.get("email") or ""))
                    if not em_val or em_val in own_emails:
                        continue
                    if is_automated_address(em_val, str(ent.get("name") or ""))[0]:
                        continue
                    if self.get_contact_by_email(em_val) is None:
                        saved = self.upsert_manual_contact(
                            {
                                "display_name": clean_display_name(str(ent.get("name") or ""), em_val),
                                "company": str(attrs.get("company") or ""),
                                "role": str(attrs.get("role") or ""),
                                "phone": str(attrs.get("phone") or ""),
                                "status": "active",
                                "source": "brain",
                                "emails": [{"email": em_val, "is_primary": True}],
                            },
                            project_brain=False,
                            track_locks=False,
                        )
                        if saved:
                            brain_count += 1
            except Exception:
                pass

        with self.mail.db_lock:
            conn = self.mail._ensure_connection()
            active_cids = [
                str(r["id"]) for r in conn.execute("SELECT id FROM contacts WHERE status = 'active'").fetchall()
            ]
            conn.execute("INSERT OR REPLACE INTO mail_settings (key, value) VALUES ('contacts_backfilled_v1', '1')")
            conn.commit()

        for cid in active_cids:
            self.project_contact_to_brain(cid, remove_if_inactive=False)

        return {
            "ok": True,
            "already_backfilled": False,
            "processed_outbound": outbound_count,
            "processed_inbound": inbound_count,
            "processed_brain": brain_count,
            "created_or_updated": outbound_count + inbound_count + brain_count,
            "active_synced_to_brain": len(active_cids),
        }

    # ── C2 · Maintain & Cleanup Engine ────────────────────────────────────
    def find_duplicate_candidates(self, limit: int = 50) -> list[dict[str, Any]]:
        self._require_unlocked()
        with self.mail.db_lock:
            conn = self.mail._ensure_connection()
            rows = conn.execute(
                "SELECT * FROM contacts WHERE status IN ('active', 'suggested') ORDER BY sent_count DESC, received_count DESC"
            ).fetchall()
            contacts = [self._serialize_contact(conn, r) for r in rows]

        groups: dict[str, dict[str, Any]] = {}
        generic_names = {"info", "support", "hello", "team", "admin", "sales", "contact", "office"}

        def _add_pair(key: str, reason: str, c_list: list[dict[str, Any]]) -> None:
            if len(c_list) < 2:
                return
            ids = sorted(str(c["id"]) for c in c_list)
            gkey = f"{reason}:{'|'.join(ids)}"
            if gkey in groups:
                return
            # Prefer active/pinned/higher sent_count as merge target
            ranked = sorted(
                c_list,
                key=lambda c: (
                    1 if c["status"] == "active" else 0,
                    1 if c["pinned"] else 0,
                    int(c["sent_count"]),
                    int(c["received_count"]),
                    len(c["emails"]),
                ),
                reverse=True,
            )
            groups[gkey] = {
                "group_id": "dup-" + hashlib.sha1(gkey.encode("utf-8")).hexdigest()[:10],
                "group_key": gkey,
                "reason": reason,
                "suggested_target_id": ranked[0]["id"],
                "target": ranked[0],
                "sources": ranked[1:],
                "contacts": ranked,
            }

        by_disp: dict[str, list[dict[str, Any]]] = {}
        by_gf: dict[str, list[dict[str, Any]]] = {}
        by_phone: dict[str, list[dict[str, Any]]] = {}
        by_slug: dict[str, list[dict[str, Any]]] = {}

        for ct in contacts:
            dn = re.sub(r"\s+", " ", (ct.get("display_name") or "").strip().lower())
            if len(dn) >= 4 and dn not in generic_names:
                by_disp.setdefault(dn, []).append(ct)
            gn = (ct.get("given_name") or "").strip().lower()
            fn = (ct.get("family_name") or "").strip().lower()
            if len(gn) >= 2 and len(fn) >= 2:
                by_gf.setdefault(f"{gn}|{fn}", []).append(ct)
            ph = _normalize_phone(ct.get("phone"))
            if len(ph) >= 7:
                by_phone.setdefault(ph, []).append(ct)
            slug = (ct.get("brain_slug") or "").strip()
            if slug:
                by_slug.setdefault(slug, []).append(ct)

        for _k, lst in by_disp.items():
            _add_pair(_k, "matching_display_name", lst)
        for _k, lst in by_gf.items():
            _add_pair(_k, "matching_full_name", lst)
        for _k, lst in by_phone.items():
            _add_pair(_k, "matching_phone", lst)
        for _k, lst in by_slug.items():
            _add_pair(_k, "shared_brain_entity", lst)

        out = list(groups.values())
        return out[: max(1, int(limit))]

    def merge_contacts(self, target_id: str, source_ids: list[str]) -> dict[str, Any]:
        self._require_unlocked()
        tid = (target_id or "").strip()
        sids = [str(s).strip() for s in (source_ids or []) if str(s).strip() and str(s).strip() != tid]
        if not tid or not sids:
            return {"ok": False, "error": "target_id and non-empty source_ids are required."}
        now_ts = time.time()

        with self.mail.db_lock:
            conn = self.mail._ensure_connection()
            tid = self._follow_merged_target(conn, tid)
            target_row = conn.execute("SELECT * FROM contacts WHERE id = ?", (tid,)).fetchone()
            if not target_row:
                return {"ok": False, "error": f"Target contact '{tid}' not found."}

            merged_slugs: list[str] = []
            locked = self._locked_fields_set(target_row)
            fields = {
                "display_name": str(target_row["display_name"] or ""),
                "given_name": str(target_row["given_name"] or ""),
                "family_name": str(target_row["family_name"] or ""),
                "nickname": str(target_row["nickname"] or ""),
                "company": str(target_row["company"] or ""),
                "role": str(target_row["role"] or ""),
                "phone": str(target_row["phone"] or ""),
                "notes": str(target_row["notes"] or ""),
                "preferred_account_id": str(target_row["preferred_account_id"] or ""),
            }
            sent_sum = int(target_row["sent_count"] or 0)
            recv_sum = int(target_row["received_count"] or 0)
            last_sent = float(target_row["last_sent_at"] or 0.0)
            last_recv = float(target_row["last_received_at"] or 0.0)
            first_seen = float(target_row["first_seen_at"] or now_ts)
            pinned_flag = int(target_row["pinned"] or 0)
            status_val = str(target_row["status"] or "active")

            actual_sources: list[str] = []
            for raw_sid in sids:
                sid = self._follow_merged_target(conn, raw_sid)
                if sid == tid or sid in actual_sources:
                    continue
                srow = conn.execute("SELECT * FROM contacts WHERE id = ?", (sid,)).fetchone()
                if not srow:
                    continue
                actual_sources.append(sid)
                if srow["brain_slug"] and str(srow["brain_slug"]) != str(target_row["brain_slug"] or ""):
                    merged_slugs.append(str(srow["brain_slug"]))

                for fk in fields:
                    if not fields[fk] and fk not in locked and str(srow[fk] or "").strip():
                        fields[fk] = str(srow[fk] or "").strip()
                if str(srow["notes"] or "").strip() and fields["notes"] and str(srow["notes"]).strip() != fields["notes"]:
                    if "notes" not in locked and str(srow["notes"]).strip() not in fields["notes"]:
                        fields["notes"] = f"{fields['notes']}\n{str(srow['notes']).strip()}"

                sent_sum += int(srow["sent_count"] or 0)
                recv_sum += int(srow["received_count"] or 0)
                last_sent = max(last_sent, float(srow["last_sent_at"] or 0.0))
                last_recv = max(last_recv, float(srow["last_received_at"] or 0.0))
                if float(srow["first_seen_at"] or 0.0) > 0.0:
                    first_seen = min(first_seen, float(srow["first_seen_at"]))
                pinned_flag = max(pinned_flag, int(srow["pinned"] or 0))
                if str(srow["status"]) == "active":
                    status_val = "active"

                # Reassign contact_emails atomically (demoting redundant is_primary if target already has primary)
                has_primary = conn.execute(
                    "SELECT 1 FROM contact_emails WHERE contact_id = ? AND is_primary = 1 LIMIT 1",
                    (tid,),
                ).fetchone() is not None
                if has_primary:
                    conn.execute("UPDATE contact_emails SET is_primary = 0 WHERE contact_id = ?", (sid,))
                conn.execute("UPDATE contact_emails SET contact_id = ? WHERE contact_id = ?", (tid, sid))

                # Transfer aliases safely without duplicating UNIQUE(contact_id, alias_norm)
                for ar in conn.execute("SELECT id, alias, alias_norm FROM contact_aliases WHERE contact_id = ?", (sid,)).fetchall():
                    exists_al = conn.execute(
                        "SELECT 1 FROM contact_aliases WHERE contact_id = ? AND alias_norm = ?",
                        (tid, str(ar["alias_norm"])),
                    ).fetchone()
                    if exists_al:
                        conn.execute("DELETE FROM contact_aliases WHERE id = ?", (str(ar["id"]),))
                    else:
                        conn.execute("UPDATE contact_aliases SET contact_id = ? WHERE id = ?", (tid, str(ar["id"])))

                # If source had a distinct display_name, preserve it as alias for instant recall
                s_disp = clean_display_name(str(srow["display_name"] or ""))
                if s_disp and s_disp.lower() != fields["display_name"].lower():
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO contact_aliases (id, contact_id, alias, alias_norm, created_at)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (f"ca-{uuid.uuid4().hex[:12]}", tid, s_disp, s_disp.lower(), now_ts),
                    )

                conn.execute(
                    "UPDATE contacts SET status = 'merged', merged_into_id = ?, brain_slug = '', updated_at = ? WHERE id = ?",
                    (tid, now_ts, sid),
                )
                conn.execute("DELETE FROM contacts_fts WHERE contact_id = ?", (sid,))

            if not actual_sources:
                return {"ok": False, "error": "No valid source contacts to merge."}

            conn.execute(
                """
                UPDATE contacts
                SET display_name = ?, given_name = ?, family_name = ?, nickname = ?,
                    company = ?, role = ?, phone = ?, notes = ?, preferred_account_id = ?,
                    status = ?, pinned = ?, sent_count = ?, received_count = ?,
                    last_sent_at = ?, last_received_at = ?, first_seen_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    fields["display_name"],
                    fields["given_name"],
                    fields["family_name"],
                    fields["nickname"],
                    fields["company"],
                    fields["role"],
                    fields["phone"],
                    fields["notes"],
                    fields["preferred_account_id"],
                    status_val,
                    pinned_flag,
                    sent_sum,
                    recv_sum,
                    last_sent,
                    last_recv,
                    first_seen,
                    now_ts,
                    tid,
                ),
            )
            self.sync_fts_row(conn, tid)
            conn.commit()

        brain = self._resolve_active_brain()
        if brain is not None:
            for old_slug in merged_slugs:
                try:
                    brain.delete_entity(old_slug)
                except Exception:
                    pass
        if status_val == "active":
            self.project_contact_to_brain(tid)

        return {"ok": True, "contact": self.get_contact(tid), "merged_ids": actual_sources}

    def analyze_cleanup(self) -> dict[str, Any]:
        self._require_unlocked()
        now_ts = time.time()
        stale_cutoff = now_ts - (180.0 * 86400.0)
        with self.mail.db_lock:
            conn = self.mail._ensure_connection()
            rows = conn.execute(
                "SELECT * FROM contacts WHERE status IN ('active', 'suggested') ORDER BY updated_at DESC"
            ).fetchall()
            contacts = [self._serialize_contact(conn, r) for r in rows]

        automated_contacts: list[dict[str, Any]] = []
        legacy_brain_noise: list[dict[str, Any]] = []
        automated_noise: list[dict[str, Any]] = []
        bounced_emails: list[dict[str, Any]] = []
        stale_unreplied: list[dict[str, Any]] = []
        missing_names: list[dict[str, Any]] = []

        for ct in contacts:
            em_strs = [str(e["email"]) for e in ct["emails"]]
            auto_reasons: list[str] = []
            for e in ct["emails"]:
                is_auto, reason = is_automated_address(e["email"], ct.get("display_name") or "")
                if is_auto:
                    auto_reasons.append(reason)
                if float(e.get("bounced_at") or 0.0) > 0.0:
                    bounced_emails.append(
                        {
                            "kind": "email",
                            "contact_id": ct["id"],
                            "display_name": ct["display_name"] or e["email"],
                            "email_id": e["id"],
                            "email": e["email"],
                            "bounced_at": e["bounced_at"],
                            "action": "remove_bounced_email",
                        }
                    )
            if auto_reasons and ct["sent_count"] == 0:
                noise_row = {
                    "kind": "contact",
                    "contact_id": ct["id"],
                    "display_name": ct["display_name"] or ct["primary_email"],
                    "primary_email": ct["primary_email"],
                    "reason": auto_reasons[0],
                    "sent_count": ct["sent_count"],
                    "received_count": ct["received_count"],
                    "action": "hide",
                }
                automated_contacts.append(noise_row)
                automated_noise.append(noise_row)
            elif ct["status"] == "suggested" and ct["sent_count"] == 0 and float(ct["last_received_at"] or 0.0) < stale_cutoff:
                stale_unreplied.append(
                    {
                        "kind": "contact",
                        "contact_id": ct["id"],
                        "display_name": ct["display_name"] or ct["primary_email"],
                        "primary_email": ct["primary_email"],
                        "received_count": ct["received_count"],
                        "last_received_at": ct["last_received_at"],
                        "action": "hide",
                    }
                )

            if is_raw_local_part_name(ct.get("display_name") or "", em_strs):
                prim = str(ct.get("primary_email") or (em_strs[0] if em_strs else ""))
                local_hint = prim.split("@", 1)[0] if "@" in prim else prim
                inferred = clean_display_name(re.sub(r"[._\-]+", " ", local_hint).title()) or prim
                missing_names.append(
                    {
                        "kind": "contact",
                        "contact_id": ct["id"],
                        "display_name": ct["display_name"] or "",
                        "primary_email": prim,
                        "inferred_name": inferred,
                        "emails": em_strs,
                    }
                )

        # Also inspect SatzBrain Entities/People for legacy automated senders
        brain = self._resolve_active_brain()
        if brain is not None:
            try:
                for ent in brain.list_entities():
                    etype = str(ent.get("type") or ent.get("$type") or "").lower()
                    if etype != "person":
                        continue
                    attrs = ent.get("attributes") or {}
                    em_val = normalize_email(str(attrs.get("email") or ""))
                    if not em_val:
                        aliases = ent.get("aliases") or []
                        for al in aliases:
                            cand = normalize_email(str(al))
                            if cand:
                                em_val = cand
                                break
                    if em_val:
                        is_auto, reason = is_automated_address(em_val, str(ent.get("name") or ""))
                        if is_auto:
                            slug_val = str(ent.get("slug") or "")
                            disp_val = str(ent.get("name") or em_val)
                            legacy_brain_noise.append(
                                {
                                    "slug": slug_val,
                                    "name": disp_val,
                                    "email": em_val,
                                    "reason": f"brain_legacy:{reason}",
                                }
                            )
                            automated_noise.append(
                                {
                                    "kind": "brain_entity",
                                    "slug": slug_val,
                                    "display_name": disp_val,
                                    "primary_email": em_val,
                                    "reason": f"brain_legacy:{reason}",
                                    "action": "clean_brain_noise",
                                }
                            )
            except Exception:
                pass

        duplicate_groups = self.find_duplicate_candidates(limit=50)
        total_issues = (
            len(automated_contacts)
            + len(legacy_brain_noise)
            + len(duplicate_groups)
            + len(bounced_emails)
            + len(stale_unreplied)
            + len(missing_names)
        )
        return {
            "ok": True,
            "automated_contacts": automated_contacts,
            "legacy_brain_noise": legacy_brain_noise,
            "automated_noise": automated_noise,
            "duplicate_groups": duplicate_groups,
            "bounced_emails": bounced_emails,
            "stale_suggestions": stale_unreplied,
            "stale_unreplied": stale_unreplied,
            "missing_names": missing_names,
            "total_issues": total_issues,
            "counts": {
                "automated_noise": len(automated_noise),
                "duplicate_groups": len(duplicate_groups),
                "bounced_emails": len(bounced_emails),
                "stale_unreplied": len(stale_unreplied),
                "missing_names": len(missing_names),
            },
        }

    def apply_cleanup(self, actions: list[dict[str, Any]]) -> dict[str, Any]:
        self._require_unlocked()
        applied = 0
        errors: list[str] = []
        brain = self._resolve_active_brain()
        now_ts = time.time()

        for act in actions or []:
            kind = str(act.get("action") or "").strip().lower()
            try:
                if kind in ("hide", "hide_contact", "delete"):
                    cid = str(act.get("contact_id") or "").strip()
                    mode = "delete" if kind == "delete" else "hide"
                    res = self.delete_or_hide_contact(cid, mode=mode, clean_brain=True)
                    if res.get("ok"):
                        applied += 1
                    else:
                        errors.append(str(res.get("error") or "delete_failed"))
                elif kind == "merge":
                    tid = str(act.get("target_id") or "").strip()
                    sids = [str(x) for x in (act.get("source_ids") or []) if str(x).strip()]
                    res = self.merge_contacts(tid, sids)
                    if res.get("ok"):
                        applied += 1
                    else:
                        errors.append(str(res.get("error") or "merge_failed"))
                elif kind in ("clean_brain_noise", "delete_brain"):
                    slug = str(act.get("slug") or "").strip()
                    cid = str(act.get("contact_id") or "").strip()
                    if slug and brain is not None:
                        brain.delete_entity(slug)
                    if cid:
                        self.delete_or_hide_contact(cid, mode="hide", clean_brain=True)
                    applied += 1
                elif kind == "apply_name":
                    cid = str(act.get("contact_id") or "").strip()
                    disp = str(act.get("display_name") or "").strip()
                    if cid and disp:
                        res = self.upsert_manual_contact({"id": cid, "display_name": disp})
                        if res.get("ok"):
                            applied += 1
                        else:
                            errors.append(str(res.get("error") or "apply_name_failed"))
                elif kind in ("remove_bounced_email", "remove_email"):
                    cid = str(act.get("contact_id") or "").strip()
                    email_val = normalize_email(str(act.get("email") or ""))
                    email_id = str(act.get("email_id") or "").strip()
                    with self.mail.db_lock:
                        conn = self.mail._ensure_connection()
                        if email_id:
                            conn.execute("DELETE FROM contact_emails WHERE id = ?", (email_id,))
                        elif email_val:
                            conn.execute("DELETE FROM contact_emails WHERE LOWER(email) = ?", (email_val,))
                        if cid:
                            rem = conn.execute(
                                "SELECT id FROM contact_emails WHERE contact_id = ? ORDER BY is_primary DESC, last_used_at DESC",
                                (cid,),
                            ).fetchall()
                            if not rem:
                                conn.execute(
                                    "UPDATE contacts SET status = 'hidden', updated_at = ? WHERE id = ?",
                                    (now_ts, cid),
                                )
                            else:
                                conn.execute("UPDATE contact_emails SET is_primary = 1 WHERE id = ?", (str(rem[0]["id"]),))
                            self.sync_fts_row(conn, cid)
                        conn.commit()
                    if cid:
                        self.project_contact_to_brain(cid)
                    applied += 1
            except Exception as exc:
                errors.append(str(exc))
        return {"ok": len(errors) == 0, "applied": applied, "errors": errors}

    # ── C3 · Expand (vCard / CSV / Opt-In Google Contacts) ─────────────────
    @staticmethod
    def _unfold_vcard_lines(vcf_text: str) -> list[str]:
        raw_lines = str(vcf_text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
        unfolded: list[str] = []
        for ln in raw_lines:
            if unfolded and (ln.startswith(" ") or ln.startswith("\t")):
                unfolded[-1] = unfolded[-1] + ln[1:]
            else:
                unfolded.append(ln)
        # Re-join Quoted-Printable soft line breaks ending with '='
        merged: list[str] = []
        qp_buf = ""
        for ln in unfolded:
            if qp_buf:
                qp_buf += ln
                if not qp_buf.endswith("="):
                    merged.append(qp_buf)
                    qp_buf = ""
                else:
                    qp_buf = qp_buf[:-1]
            elif "ENCODING=QUOTED-PRINTABLE" in ln.upper() and ln.endswith("="):
                qp_buf = ln[:-1]
            else:
                merged.append(ln)
        if qp_buf:
            merged.append(qp_buf)
        return merged

    @staticmethod
    def _decode_vcard_value(val: str, params_upper: list[str]) -> str:
        txt = val
        if any("QUOTED-PRINTABLE" in p for p in params_upper):
            try:
                txt = quopri.decodestring(txt.encode("utf-8", errors="ignore")).decode("utf-8", errors="replace")
            except Exception:
                pass
        txt = (
            txt.replace("\\n", "\n")
            .replace("\\N", "\n")
            .replace("\\,", ",")
            .replace("\\;", ";")
            .replace("\\\\", "\\")
        )
        return txt.strip()

    def import_vcard(self, vcf_text: str) -> dict[str, Any]:
        self._require_unlocked()
        lines = self._unfold_vcard_lines(vcf_text)
        cards: list[list[str]] = []
        cur: list[str] | None = None
        for ln in lines:
            st = ln.strip()
            if not st:
                continue
            up = st.upper()
            if up == "BEGIN:VCARD":
                cur = []
            elif up == "END:VCARD":
                if cur is not None:
                    cards.append(cur)
                cur = None
            elif cur is not None:
                cur.append(st)

        imported = 0
        updated = 0
        merged = 0
        skipped = 0

        for card_lines in cards:
            fn = ""
            given = ""
            family = ""
            nickname = ""
            company = ""
            role = ""
            phone = ""
            notes = ""
            emails_parsed: list[dict[str, Any]] = []

            for line in card_lines:
                if ":" not in line:
                    continue
                lhs, rhs = line.split(":", 1)
                lhs_parts = lhs.split(";")
                prop_raw = lhs_parts[0]
                if "." in prop_raw:
                    prop_raw = prop_raw.split(".", 1)[-1]
                prop = prop_raw.upper().strip()
                params_up = [p.upper().strip() for p in lhs_parts[1:]]
                val = self._decode_vcard_value(rhs, params_up)
                if not val:
                    continue

                if prop == "FN":
                    fn = clean_display_name(val) or fn
                elif prop == "N":
                    segs = [s.strip() for s in val.split(";")]
                    if len(segs) >= 1 and segs[0]:
                        family = segs[0]
                    if len(segs) >= 2 and segs[1]:
                        given = segs[1]
                    if not fn:
                        fn = clean_display_name(f"{given} {family}".strip())
                elif prop == "NICKNAME":
                    nickname = val.split(",")[0].strip()
                elif prop == "ORG":
                    company = val.split(";")[0].strip()
                elif prop == "TITLE":
                    role = val
                elif prop == "TEL" and not phone:
                    phone = _normalize_phone(val)
                elif prop == "NOTE":
                    notes = f"{notes}\n{val}".strip() if notes else val
                elif prop == "EMAIL":
                    em = normalize_email(val)
                    if not em:
                        continue
                    param_blob = " ".join(params_up)
                    lbl = "work" if "WORK" in param_blob else "personal" if "HOME" in param_blob else infer_email_label(em)
                    is_pref = "PREF" in param_blob
                    emails_parsed.append({"email": em, "label": lbl, "is_primary": is_pref})

            if not emails_parsed:
                skipped += 1
                continue
            if not any(e["is_primary"] for e in emails_parsed):
                emails_parsed[0]["is_primary"] = True
            disp = fn or clean_display_name(f"{given} {family}".strip()) or emails_parsed[0]["email"]

            existing_match = None
            for e in emails_parsed:
                existing_match = self.get_contact_by_email(e["email"])
                if existing_match:
                    break
            res = self.upsert_manual_contact(
                {
                    "id": existing_match["id"] if existing_match else None,
                    "display_name": disp,
                    "given_name": given,
                    "family_name": family,
                    "nickname": nickname,
                    "company": company,
                    "role": role,
                    "phone": phone,
                    "notes": notes,
                    "status": "active",
                    "source": "vcard",
                    "emails": emails_parsed,
                },
                track_locks=False,
            )
            res_ct = (res or {}).get("contact") or {}
            if not res or not res.get("ok") or not res_ct:
                skipped += 1
            elif existing_match:
                if len(res_ct.get("emails") or []) > len(existing_match.get("emails") or []):
                    merged += 1
                else:
                    updated += 1
            else:
                imported += 1

        return {"ok": True, "imported": imported, "updated": updated, "merged": merged, "skipped": skipped}

    @staticmethod
    def _escape_vcard_val(val: str) -> str:
        return (
            str(val or "")
            .replace("\\", "\\\\")
            .replace("\r\n", "\n")
            .replace("\r", "\n")
            .replace("\n", "\\n")
            .replace(";", "\\;")
            .replace(",", "\\,")
        )

    def export_vcard(self, contact_ids: list[str] | None = None) -> str:
        self._require_unlocked()
        contacts = self._load_contacts_for_export(contact_ids)
        chunks: list[str] = []
        for ct in contacts:
            fn = ct.get("display_name") or ct.get("primary_email") or "Contact"
            gn = ct.get("given_name") or ""
            fm = ct.get("family_name") or ""
            if not gn and not fm:
                gn, fm = split_given_family(fn)
            lines = [
                "BEGIN:VCARD",
                "VERSION:4.0",
                f"UID:urn:uuid:{ct['id']}",
                f"FN:{self._escape_vcard_val(fn)}",
                f"N:{self._escape_vcard_val(fm)};{self._escape_vcard_val(gn)};;;",
            ]
            if ct.get("nickname"):
                lines.append(f"NICKNAME:{self._escape_vcard_val(ct['nickname'])}")
            for em in ct.get("emails") or []:
                t_up = "WORK" if em.get("label") == "work" else "HOME" if em.get("label") == "personal" else "OTHER"
                pref = ";PREF=1" if em.get("is_primary") else ""
                lines.append(f"EMAIL;TYPE={t_up}{pref}:{em['email']}")
            if ct.get("company"):
                lines.append(f"ORG:{self._escape_vcard_val(ct['company'])}")
            if ct.get("role"):
                lines.append(f"TITLE:{self._escape_vcard_val(ct['role'])}")
            if ct.get("phone"):
                lines.append(f"TEL;TYPE=CELL:{ct['phone']}")
            if ct.get("notes"):
                lines.append(f"NOTE:{self._escape_vcard_val(ct['notes'])}")
            lines.append("END:VCARD")
            chunks.append("\r\n".join(lines))
        return "\r\n".join(chunks) + ("\r\n" if chunks else "")

    def import_csv(self, csv_text: str) -> dict[str, Any]:
        self._require_unlocked()
        clean_text = (csv_text or "").lstrip("\ufeff")
        reader = csv.DictReader(io.StringIO(clean_text))
        if not reader.fieldnames:
            return {"ok": False, "error": "CSV file has no header row."}

        imported = 0
        updated = 0
        merged = 0
        skipped = 0

        for raw_row in reader:
            row = {str(k).strip().lower(): str(v or "").strip() for k, v in raw_row.items() if k is not None}

            given = row.get("first name") or row.get("given name") or ""
            middle = row.get("middle name") or ""
            family = row.get("last name") or row.get("family name") or ""
            disp = (
                row.get("name")
                or row.get("display name")
                or row.get("file as")
                or clean_display_name(" ".join(x for x in (given, middle, family) if x))
            )
            nickname = row.get("nickname") or ""
            company = row.get("organization name") or row.get("company") or row.get("organization 1 - name") or ""
            role = row.get("organization title") or row.get("job title") or row.get("organization 1 - title") or row.get("role") or ""
            phone = _normalize_phone(
                row.get("phone 1 - value")
                or row.get("mobile phone")
                or row.get("primary phone")
                or row.get("phone")
                or ""
            )
            notes = row.get("notes") or ""

            email_candidates: list[dict[str, Any]] = []
            for key, val in row.items():
                if not val:
                    continue
                is_email_col = (
                    key in ("email", "e-mail", "e-mail address", "e-mail 2 address", "e-mail 3 address", "primary email")
                    or (key.startswith("e-mail") and key.endswith("value"))
                    or (key.startswith("email") and "value" in key)
                )
                if is_email_col:
                    for part in re.split(r"[;,|\s]+", val):
                        norm = normalize_email(part)
                        if norm and not any(e["email"] == norm for e in email_candidates):
                            lbl_key = key.replace("- value", "- type")
                            raw_lbl = row.get(lbl_key, "").lower()
                            lbl = "work" if "work" in raw_lbl else "personal" if ("home" in raw_lbl or "personal" in raw_lbl) else infer_email_label(norm)
                            email_candidates.append({"email": norm, "label": lbl, "is_primary": len(email_candidates) == 0})

            if not email_candidates:
                skipped += 1
                continue

            existing_match = None
            for e in email_candidates:
                existing_match = self.get_contact_by_email(e["email"])
                if existing_match:
                    break

            res = self.upsert_manual_contact(
                {
                    "id": existing_match["id"] if existing_match else None,
                    "display_name": clean_display_name(disp, email_candidates[0]["email"]) or email_candidates[0]["email"],
                    "given_name": given,
                    "family_name": family,
                    "nickname": nickname,
                    "company": company,
                    "role": role,
                    "phone": phone,
                    "notes": notes,
                    "status": "active",
                    "source": "csv",
                    "emails": email_candidates,
                },
                track_locks=False,
            )
            res_ct = (res or {}).get("contact") or {}
            if not res or not res.get("ok") or not res_ct:
                skipped += 1
            elif existing_match:
                if len(res_ct.get("emails") or []) > len(existing_match.get("emails") or []):
                    merged += 1
                else:
                    updated += 1
            else:
                imported += 1

        return {"ok": True, "imported": imported, "updated": updated, "merged": merged, "skipped": skipped}

    def export_csv(self, contact_ids: list[str] | None = None) -> str:
        self._require_unlocked()
        contacts = self._load_contacts_for_export(contact_ids)
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "Display Name",
                "First Name",
                "Last Name",
                "Nickname",
                "Email",
                "Other Emails",
                "Company",
                "Job Title",
                "Mobile Phone",
                "Notes",
            ]
        )
        for ct in contacts:
            primary = ct.get("primary_email") or ""
            others = "; ".join(str(e["email"]) for e in (ct.get("emails") or []) if str(e["email"]) != primary)
            writer.writerow(
                [
                    ct.get("display_name") or "",
                    ct.get("given_name") or "",
                    ct.get("family_name") or "",
                    ct.get("nickname") or "",
                    primary,
                    others,
                    ct.get("company") or "",
                    ct.get("role") or "",
                    ct.get("phone") or "",
                    ct.get("notes") or "",
                ]
            )
        return buf.getvalue()

    def _load_contacts_for_export(self, contact_ids: list[str] | None) -> list[dict[str, Any]]:
        with self.mail.db_lock:
            conn = self.mail._ensure_connection()
            if contact_ids:
                clean_ids = [str(cid).strip() for cid in contact_ids if str(cid).strip()]
                placeholders = ",".join("?" for _ in clean_ids)
                rows = (
                    conn.execute(
                        f"SELECT * FROM contacts WHERE id IN ({placeholders}) ORDER BY display_name ASC",
                        tuple(clean_ids),
                    ).fetchall()
                    if clean_ids
                    else []
                )
            else:
                rows = conn.execute(
                    "SELECT * FROM contacts WHERE status = 'active' ORDER BY pinned DESC, sent_count DESC, display_name ASC"
                ).fetchall()
            return [self._serialize_contact(conn, r) for r in rows]

    def _default_people_fetch(self, access_token: str, page_token: str = "") -> dict[str, Any]:
        params = {
            "personFields": "names,emailAddresses,organizations,phoneNumbers,nicknames,biographies",
            "pageSize": "500",
        }
        if page_token:
            params["pageToken"] = page_token
        url = "https://people.googleapis.com/v1/people/me/connections?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(
            url,
            headers={"Authorization": f"Bearer {access_token}"},
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=20.0) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def import_google_contacts(self) -> dict[str, Any]:
        self._require_unlocked()
        ga = getattr(self.runtime, "google_auth", None)
        if ga is None:
            return {"ok": False, "error": "Google OAuth manager is not initialized."}
        from satz_google_auth import GOOGLE_CONTACTS_READONLY_SCOPE

        status = ga.get_status()
        if not status.get("configured"):
            return {"ok": False, "needs_oauth_setup": True, "error": "Configure Google OAuth client first."}
        scopes = [str(s) for s in (status.get("scopes") or [])]
        if not status.get("signed_in") or GOOGLE_CONTACTS_READONLY_SCOPE not in scopes:
            merged_scopes = list(dict.fromkeys(scopes + [GOOGLE_CONTACTS_READONLY_SCOPE]))
            return {
                "ok": False,
                "needs_scope": True,
                "required_scope": GOOGLE_CONTACTS_READONLY_SCOPE,
                "suggested_scopes": merged_scopes,
                "error": "Google Contacts read-only permission is required.",
            }

        access_tok = ga.get_valid_access_token()
        fetcher = self.people_fetcher or self._default_people_fetch
        imported = 0
        updated = 0
        merged = 0
        skipped = 0
        page_token = ""

        while True:
            page_data = fetcher(access_tok, page_token)
            for person in page_data.get("connections") or []:
                emails_in = person.get("emailAddresses") or []
                emails_parsed: list[dict[str, Any]] = []
                for idx, eobj in enumerate(emails_in):
                    norm = normalize_email(str(eobj.get("value") or ""))
                    if not norm or any(x["email"] == norm for x in emails_parsed):
                        continue
                    etype = str(eobj.get("type") or "").lower()
                    lbl = "work" if "work" in etype else "personal" if ("home" in etype or "personal" in etype) else infer_email_label(norm)
                    is_prim = bool((eobj.get("metadata") or {}).get("primary")) or idx == 0
                    emails_parsed.append({"email": norm, "label": lbl, "is_primary": is_prim})
                if not emails_parsed:
                    skipped += 1
                    continue
                if not any(x["is_primary"] for x in emails_parsed):
                    emails_parsed[0]["is_primary"] = True

                names = person.get("names") or []
                n0 = names[0] if names else {}
                disp = clean_display_name(str(n0.get("displayName") or ""), emails_parsed[0]["email"]) or emails_parsed[0]["email"]
                given = str(n0.get("givenName") or "").strip()
                family = str(n0.get("familyName") or "").strip()
                orgs = person.get("organizations") or []
                o0 = orgs[0] if orgs else {}
                phones = person.get("phoneNumbers") or []
                p0 = phones[0] if phones else {}
                nicks = person.get("nicknames") or []
                nick0 = str((nicks[0] or {}).get("value") or "").strip() if nicks else ""
                bios = person.get("biographies") or []
                bio0 = str((bios[0] or {}).get("value") or "").strip() if bios else ""

                existing_match = None
                for em in emails_parsed:
                    existing_match = self.get_contact_by_email(em["email"])
                    if existing_match:
                        break
                res = self.upsert_manual_contact(
                    {
                        "id": existing_match["id"] if existing_match else None,
                        "display_name": disp,
                        "given_name": given,
                        "family_name": family,
                        "nickname": nick0,
                        "company": str(o0.get("name") or "").strip(),
                        "role": str(o0.get("title") or "").strip(),
                        "phone": _normalize_phone(str(p0.get("value") or "")),
                        "notes": bio0,
                        "status": "active",
                        "source": "google",
                        "emails": emails_parsed,
                    },
                    track_locks=False,
                )
                res_ct = (res or {}).get("contact") or {}
                if not res or not res.get("ok") or not res_ct:
                    skipped += 1
                elif existing_match:
                    if len(res_ct.get("emails") or []) > len(existing_match.get("emails") or []):
                        merged += 1
                    else:
                        updated += 1
                else:
                    imported += 1

            page_token = str(page_data.get("nextPageToken") or "").strip()
            if not page_token:
                break

        return {"ok": True, "imported": imported, "updated": updated, "merged": merged, "skipped": skipped}

    # ── C4 · Manual CRUD, Instant FTS5 Typeahead & AI Resolution ──────────
    def list_contacts(
        self,
        *,
        q: str = "",
        status: str = "active",
        pinned: bool | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        self._require_unlocked()
        lim = max(1, min(500, int(limit or 100)))
        off = max(0, int(offset or 0))
        st_filter = (status or "active").strip().lower()
        q_clean = (q or "").strip()

        with self.mail.db_lock:
            conn = self.mail._ensure_connection()
            where = ["status != 'merged'"]
            params: list[Any] = []
            if st_filter != "all":
                where.append("status = ?")
                params.append(st_filter)
            if pinned is not None:
                where.append("pinned = ?")
                params.append(1 if pinned else 0)

            fts_ids: list[str] | None = None
            if q_clean:
                fts_q = _fts_sanitize_query(q_clean)
                if fts_q:
                    try:
                        fts_rows = conn.execute(
                            "SELECT contact_id FROM contacts_fts WHERE contacts_fts MATCH ? LIMIT 400",
                            (fts_q,),
                        ).fetchall()
                        fts_ids = [str(r["contact_id"]) for r in fts_rows]
                    except Exception:
                        fts_ids = []
                like_q = f"%{q_clean.lower()}%"
                like_rows = conn.execute(
                    """
                    SELECT DISTINCT c.id
                    FROM contacts c
                    LEFT JOIN contact_emails ce ON ce.contact_id = c.id
                    LEFT JOIN contact_aliases ca ON ca.contact_id = c.id
                    WHERE LOWER(c.display_name) LIKE ?
                       OR LOWER(c.nickname) LIKE ?
                       OR LOWER(c.company) LIKE ?
                       OR LOWER(COALESCE(ce.email, '')) LIKE ?
                       OR LOWER(COALESCE(ca.alias, '')) LIKE ?
                    LIMIT 400
                    """,
                    (like_q, like_q, like_q, like_q, like_q),
                ).fetchall()
                combined_ids = list(dict.fromkeys((fts_ids or []) + [str(r["id"]) for r in like_rows]))
                if not combined_ids:
                    return {"ok": True, "contacts": [], "total": 0, "counts": self._status_counts(conn)}
                placeholders = ",".join("?" for _ in combined_ids)
                where.append(f"id IN ({placeholders})")
                params.extend(combined_ids)

            where_sql = " AND ".join(where)
            total_row = conn.execute(f"SELECT COUNT(*) AS c FROM contacts WHERE {where_sql}", tuple(params)).fetchone()
            total = int(total_row["c"] if total_row else 0)
            rows = conn.execute(
                f"""
                SELECT * FROM contacts
                WHERE {where_sql}
                ORDER BY pinned DESC, last_sent_at DESC, sent_count DESC, received_count DESC, display_name COLLATE NOCASE ASC
                LIMIT ? OFFSET ?
                """,
                tuple(params + [lim, off]),
            ).fetchall()
            contacts = [self._serialize_contact(conn, r) for r in rows]
            counts = self._status_counts(conn)

        return {"ok": True, "contacts": contacts, "total": total, "counts": counts}

    @staticmethod
    def _status_counts(conn: sqlite3.Connection) -> dict[str, int]:
        rows = conn.execute(
            "SELECT status, COUNT(*) AS c, SUM(CASE WHEN pinned = 1 THEN 1 ELSE 0 END) AS p FROM contacts WHERE status != 'merged' GROUP BY status"
        ).fetchall()
        counts = {"active": 0, "suggested": 0, "hidden": 0, "pinned": 0}
        for r in rows:
            st = str(r["status"] or "")
            if st in counts:
                counts[st] = int(r["c"] or 0)
            if st == "active":
                counts["pinned"] = int(r["p"] or 0)
        return counts

    def upsert_manual_contact(
        self,
        payload: dict[str, Any],
        *,
        project_brain: bool = True,
        track_locks: bool = True,
    ) -> dict[str, Any]:
        self._require_unlocked()
        now_ts = time.time()
        raw_id = str(payload.get("id") or "").strip()
        raw_emails = payload.get("emails") or []
        parsed_emails: list[dict[str, Any]] = []
        for idx, item in enumerate(raw_emails):
            if isinstance(item, str):
                norm = normalize_email(item)
                if norm and not any(e["email"] == norm for e in parsed_emails):
                    parsed_emails.append({"email": norm, "label": infer_email_label(norm), "is_primary": idx == 0})
            elif isinstance(item, dict):
                norm = normalize_email(str(item.get("email") or ""))
                if norm and not any(e["email"] == norm for e in parsed_emails):
                    lbl = str(item.get("label") or "").strip().lower() or infer_email_label(norm)
                    if lbl not in ("work", "personal", "other"):
                        lbl = infer_email_label(norm)
                    parsed_emails.append({"email": norm, "label": lbl, "is_primary": bool(item.get("is_primary"))})
        if payload.get("email"):
            norm = normalize_email(str(payload["email"]))
            if norm and not any(e["email"] == norm for e in parsed_emails):
                parsed_emails.insert(0, {"email": norm, "label": infer_email_label(norm), "is_primary": True})
        if parsed_emails and not any(e["is_primary"] for e in parsed_emails):
            parsed_emails[0]["is_primary"] = True

        with self.mail.db_lock:
            conn = self.mail._ensure_connection()
            existing_row = None
            target_cid = ""
            if raw_id:
                target_cid = self._follow_merged_target(conn, raw_id)
                existing_row = conn.execute("SELECT * FROM contacts WHERE id = ?", (target_cid,)).fetchone()
            if existing_row is None and parsed_emails:
                for em in parsed_emails:
                    er = conn.execute("SELECT contact_id FROM contact_emails WHERE LOWER(email) = ?", (em["email"],)).fetchone()
                    if er:
                        target_cid = self._follow_merged_target(conn, str(er["contact_id"]))
                        existing_row = conn.execute("SELECT * FROM contacts WHERE id = ?", (target_cid,)).fetchone()
                        break

            if existing_row is None:
                if not parsed_emails:
                    return {"ok": False, "error": "At least one valid email address is required."}
                target_cid = raw_id or f"ct-{uuid.uuid4().hex[:12]}"
                disp = clean_display_name(payload.get("display_name"), parsed_emails[0]["email"])
                given = str(payload.get("given_name") or "").strip()
                family = str(payload.get("family_name") or "").strip()
                if disp and not given and not family:
                    given, family = split_given_family(disp)
                locked_fields = sorted(
                    f for f in LOCKABLE_METADATA_FIELDS if track_locks and payload.get(f) not in (None, "")
                )
                status_val = str(payload.get("status") or "active").strip().lower()
                if status_val not in ("active", "suggested", "hidden"):
                    status_val = "active"
                pinned_val = 1 if payload.get("pinned") else 0
                source_val = str(payload.get("source") or "manual").strip() or "manual"
                conn.execute(
                    """
                    INSERT INTO contacts (
                        id, display_name, given_name, family_name, nickname,
                        company, role, phone, notes, preferred_account_id,
                        status, pinned, source, brain_slug, locked_fields_json,
                        merged_into_id, sent_count, received_count,
                        last_sent_at, last_received_at, first_seen_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, '', 0, 0, 0.0, 0.0, ?, ?)
                    """,
                    (
                        target_cid,
                        disp,
                        given,
                        family,
                        str(payload.get("nickname") or "").strip(),
                        str(payload.get("company") or "").strip(),
                        str(payload.get("role") or "").strip(),
                        _normalize_phone(payload.get("phone")),
                        str(payload.get("notes") or "").strip(),
                        str(payload.get("preferred_account_id") or "").strip(),
                        status_val,
                        pinned_val,
                        source_val,
                        json.dumps(locked_fields),
                        now_ts,
                        now_ts,
                    ),
                )
            else:
                locked = self._locked_fields_set(existing_row)
                updates: dict[str, str] = {}
                for fld in LOCKABLE_METADATA_FIELDS:
                    cur_val = str(existing_row[fld] or "")
                    if fld in payload and payload[fld] is not None:
                        inc_val = _normalize_phone(payload[fld]) if fld == "phone" else str(payload[fld]).strip()
                        if fld == "display_name":
                            inc_val = clean_display_name(inc_val)
                        if not track_locks and fld in locked:
                            updates[fld] = cur_val
                            continue
                        if track_locks or not cur_val:
                            updates[fld] = inc_val
                            if track_locks and inc_val != cur_val:
                                locked.add(fld)
                        else:
                            updates[fld] = cur_val
                    else:
                        updates[fld] = cur_val

                if not updates["given_name"] and not updates["family_name"] and updates["display_name"]:
                    g_val, f_val = split_given_family(updates["display_name"])
                    if "given_name" not in locked:
                        updates["given_name"] = g_val
                    if "family_name" not in locked:
                        updates["family_name"] = f_val

                status_val = str(payload.get("status") or existing_row["status"] or "active").strip().lower()
                if status_val not in ("active", "suggested", "hidden"):
                    status_val = str(existing_row["status"] or "active")
                pinned_val = (1 if payload["pinned"] else 0) if "pinned" in payload else int(existing_row["pinned"] or 0)
                conn.execute(
                    """
                    UPDATE contacts
                    SET display_name = ?, given_name = ?, family_name = ?, nickname = ?,
                        company = ?, role = ?, phone = ?, notes = ?, preferred_account_id = ?,
                        status = ?, pinned = ?, locked_fields_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        updates["display_name"],
                        updates["given_name"],
                        updates["family_name"],
                        updates["nickname"],
                        updates["company"],
                        updates["role"],
                        updates["phone"],
                        updates["notes"],
                        updates["preferred_account_id"],
                        status_val,
                        pinned_val,
                        json.dumps(sorted(locked)),
                        now_ts,
                        target_cid,
                    ),
                )

            if parsed_emails:
                replace_emails = bool(payload.get("replace_emails"))
                if replace_emails:
                    new_em_set = {e["email"] for e in parsed_emails}
                    existing_em_rows = conn.execute(
                        "SELECT id, email FROM contact_emails WHERE contact_id = ?",
                        (target_cid,),
                    ).fetchall()
                    for er in existing_em_rows:
                        if str(er["email"]).lower() not in new_em_set:
                            conn.execute("DELETE FROM contact_emails WHERE id = ?", (str(er["id"]),))

                if any(e["is_primary"] for e in parsed_emails):
                    conn.execute("UPDATE contact_emails SET is_primary = 0 WHERE contact_id = ?", (target_cid,))

                for e in parsed_emails:
                    owner = conn.execute(
                        "SELECT id, contact_id FROM contact_emails WHERE LOWER(email) = ?",
                        (e["email"],),
                    ).fetchone()
                    if owner:
                        conn.execute(
                            "UPDATE contact_emails SET contact_id = ?, label = ?, is_primary = ? WHERE id = ?",
                            (target_cid, e["label"], 1 if e["is_primary"] else 0, str(owner["id"])),
                        )
                    else:
                        conn.execute(
                            """
                            INSERT INTO contact_emails (
                                id, contact_id, email, raw_display_name, label,
                                is_primary, verified_human, sent_count, received_count,
                                last_used_at, bounced_at, created_at
                            ) VALUES (?, ?, ?, '', ?, ?, 1, 0, 0, 0.0, 0.0, ?)
                            """,
                            (
                                f"ce-{uuid.uuid4().hex[:12]}",
                                target_cid,
                                e["email"],
                                e["label"],
                                1 if e["is_primary"] else 0,
                                now_ts,
                            ),
                        )

            if "aliases" in payload and isinstance(payload["aliases"], list):
                if bool(payload.get("replace_aliases", True)):
                    conn.execute("DELETE FROM contact_aliases WHERE contact_id = ?", (target_cid,))
                for raw_al in payload["aliases"]:
                    al = str(raw_al or "").strip()
                    if not al:
                        continue
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO contact_aliases (id, contact_id, alias, alias_norm, created_at)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (f"ca-{uuid.uuid4().hex[:12]}", target_cid, al, al.lower(), now_ts),
                    )

            self.sync_fts_row(conn, target_cid)
            conn.commit()
            row_after = conn.execute("SELECT * FROM contacts WHERE id = ?", (target_cid,)).fetchone()
            contact_obj = self._serialize_contact(conn, row_after)

        if project_brain:
            self.project_contact_to_brain(target_cid, remove_if_inactive=True)
            contact_obj = self.get_contact(target_cid) or contact_obj

        return {"ok": True, "contact": contact_obj}

    def delete_or_hide_contact(
        self,
        contact_id: str,
        *,
        mode: str = "hide",
        clean_brain: bool = True,
    ) -> dict[str, Any]:
        self._require_unlocked()
        cid = (contact_id or "").strip()
        if not cid:
            return {"ok": False, "error": "contact_id is required."}
        mode_norm = "delete" if str(mode).lower() == "delete" else "hide"
        now_ts = time.time()
        brain_slug = ""

        with self.mail.db_lock:
            conn = self.mail._ensure_connection()
            row = conn.execute("SELECT id, brain_slug FROM contacts WHERE id = ?", (cid,)).fetchone()
            if not row:
                return {"ok": False, "error": f"Contact '{cid}' not found."}
            brain_slug = str(row["brain_slug"] or "").strip()
            if mode_norm == "delete":
                conn.execute("DELETE FROM contacts_fts WHERE contact_id = ?", (cid,))
                conn.execute("DELETE FROM contacts WHERE id = ?", (cid,))
            else:
                conn.execute(
                    "UPDATE contacts SET status = 'hidden', pinned = 0, brain_slug = '', updated_at = ? WHERE id = ?",
                    (now_ts, cid),
                )
                self.sync_fts_row(conn, cid)
            conn.commit()

        if clean_brain and brain_slug:
            brain = self._resolve_active_brain()
            if brain is not None:
                try:
                    brain.delete_entity(brain_slug)
                except Exception:
                    pass
        return {"ok": True, "contact_id": cid, "mode": mode_norm}

    def suggest(
        self,
        query: str,
        *,
        limit: int = 8,
        account_id: str = "",
        include_suggested: bool = True,
    ) -> list[dict[str, Any]]:
        """Sub-10ms ranked typeahead suggestions across active/suggested contacts."""
        self._require_unlocked()
        q_clean = (query or "").strip().lower()
        lim = max(1, min(25, int(limit or 8)))
        statuses = ("active", "suggested") if include_suggested else ("active",)
        placeholders = ",".join("?" for _ in statuses)

        with self.mail.db_lock:
            conn = self.mail._ensure_connection()
            cand_ids: list[str] = []
            if q_clean:
                fts_q = _fts_sanitize_query(q_clean)
                if fts_q:
                    try:
                        fts_rows = conn.execute(
                            "SELECT contact_id FROM contacts_fts WHERE contacts_fts MATCH ? LIMIT 80",
                            (fts_q,),
                        ).fetchall()
                        cand_ids.extend(str(r["contact_id"]) for r in fts_rows)
                    except Exception:
                        pass
                like_q = f"%{q_clean}%"
                like_rows = conn.execute(
                    f"""
                    SELECT DISTINCT c.id
                    FROM contacts c
                    LEFT JOIN contact_emails ce ON ce.contact_id = c.id
                    LEFT JOIN contact_aliases ca ON ca.contact_id = c.id
                    WHERE c.status IN ({placeholders})
                      AND (
                        LOWER(c.display_name) LIKE ?
                        OR LOWER(c.nickname) LIKE ?
                        OR LOWER(COALESCE(ce.email, '')) LIKE ?
                        OR LOWER(COALESCE(ca.alias, '')) LIKE ?
                        OR LOWER(c.company) LIKE ?
                      )
                    LIMIT 80
                    """,
                    statuses + (like_q, like_q, like_q, like_q, like_q),
                ).fetchall()
                for r in like_rows:
                    cid = str(r["id"])
                    if cid not in cand_ids:
                        cand_ids.append(cid)
                if not cand_ids:
                    return []
                cph = ",".join("?" for _ in cand_ids)
                rows = conn.execute(
                    f"SELECT * FROM contacts WHERE id IN ({cph}) AND status IN ({placeholders})",
                    tuple(cand_ids) + statuses,
                ).fetchall()
            else:
                rows = conn.execute(
                    f"""
                    SELECT * FROM contacts
                    WHERE status IN ({placeholders})
                    ORDER BY pinned DESC, last_sent_at DESC, sent_count DESC, received_count DESC
                    LIMIT 40
                    """,
                    statuses,
                ).fetchall()
            contacts = [self._serialize_contact(conn, r) for r in rows]

        now_ts = time.time()
        acct_norm = (account_id or "").strip()
        suggestions: list[dict[str, Any]] = []

        for ct in contacts:
            if not ct["emails"]:
                continue
            disp_low = (ct.get("display_name") or "").strip().lower()
            nick_low = (ct.get("nickname") or "").strip().lower()
            comp_low = (ct.get("company") or "").strip().lower()
            alias_lows = [str(a).strip().lower() for a in (ct.get("aliases") or [])]

            best_em = ct["emails"][0]
            best_score = -1.0
            for em_obj in ct["emails"]:
                em_str = str(em_obj["email"]).lower()
                is_auto_em, _ = is_automated_address(em_str, ct.get("display_name") or "")
                if is_auto_em and ct["sent_count"] == 0:
                    continue
                score = 0.0
                if q_clean:
                    if em_str == q_clean or disp_low == q_clean or nick_low == q_clean or q_clean in alias_lows:
                        score += 500.0
                    elif disp_low.startswith(q_clean) or nick_low.startswith(q_clean) or em_str.startswith(q_clean) or any(a.startswith(q_clean) for a in alias_lows):
                        score += 220.0
                    elif any(tok.startswith(q_clean) for tok in disp_low.split()):
                        score += 170.0
                    elif q_clean in disp_low or q_clean in em_str or q_clean in comp_low or any(q_clean in a for a in alias_lows):
                        score += 90.0
                    else:
                        continue
                else:
                    score += 40.0

                if ct["status"] == "active":
                    score += 40.0
                if ct["pinned"]:
                    score += 120.0
                if em_obj["is_primary"]:
                    score += 12.0
                if acct_norm and ct.get("preferred_account_id") == acct_norm:
                    score += 25.0
                score += min(120.0, float(em_obj["sent_count"] * 3 + ct["sent_count"] * 2 + em_obj["received_count"]))
                last_used = max(float(em_obj["last_used_at"] or 0.0), float(ct.get("last_sent_at") or 0.0))
                if last_used > 0.0:
                    days_ago = max(0.0, (now_ts - last_used) / 86400.0)
                    score += max(0.0, 40.0 - min(40.0, days_ago * 0.4))
                if float(em_obj.get("bounced_at") or 0.0) > 0.0:
                    score -= 35.0

                if score > best_score:
                    best_score = score
                    best_em = em_obj

            if best_score < 0:
                continue
            suggestions.append(
                {
                    "contact_id": ct["id"],
                    "display_name": ct["display_name"] or best_em["email"].split("@", 1)[0],
                    "email": best_em["email"],
                    "email_label": best_em["label"],
                    "company": ct["company"],
                    "role": ct["role"],
                    "pinned": ct["pinned"],
                    "status": ct["status"],
                    "preferred_account_id": ct["preferred_account_id"],
                    "bounced_at": best_em["bounced_at"],
                    "sent_count": ct["sent_count"],
                    "received_count": ct["received_count"],
                    "aliases": ct["aliases"],
                    "emails": ct["emails"],
                    "_score": best_score,
                }
            )

        suggestions.sort(key=lambda item: float(item["_score"]), reverse=True)
        out: list[dict[str, Any]] = []
        for item in suggestions[:lim]:
            clean_item = dict(item)
            clean_item.pop("_score", None)
            out.append(clean_item)
        return out

    def resolve_recipient(self, query: str) -> dict[str, Any]:
        """
        Resolves a recipient name, nickname, alias, or email cleanly for AI drafting.
        Returns `resolved`, `ambiguous` (top candidates), or `not_found`.
        """
        self._require_unlocked()
        q = (query or "").strip()
        if not q:
            return {"status": "not_found", "query": q, "candidates": []}

        direct_norm = normalize_email(q)
        if direct_norm:
            ct = self.get_contact_by_email(direct_norm)
            if ct and ct.get("status") == "hidden":
                return {"status": "not_found", "query": q, "candidates": []}
            if ct:
                is_auto, _ = is_automated_address(direct_norm, ct.get("display_name") or "")
                if is_auto and ct.get("sent_count", 0) == 0:
                    return {"status": "not_found", "query": q, "candidates": []}
                return {
                    "status": "resolved",
                    "query": q,
                    "email": direct_norm,
                    "display_name": ct.get("display_name") or direct_norm,
                    "preferred_account_id": ct.get("preferred_account_id") or "",
                    "contact": ct,
                    "candidates": [],
                }
            is_auto, _ = is_automated_address(direct_norm)
            if is_auto:
                return {"status": "not_found", "query": q, "candidates": []}
            return {
                "status": "resolved",
                "query": q,
                "email": direct_norm,
                "display_name": direct_norm,
                "preferred_account_id": "",
                "contact": None,
                "candidates": [],
            }

        cands = self.suggest(q, limit=6, include_suggested=True)
        if not cands:
            return {"status": "not_found", "query": q, "candidates": []}

        q_low = q.lower()
        exact_matches = [
            c
            for c in cands
            if c["display_name"].lower() == q_low
            or q_low in [str(a).lower() for a in (c.get("aliases") or [])]
        ]

        if len(exact_matches) == 1:
            chosen = exact_matches[0]
            em_list = chosen.get("emails") or []
            if len(em_list) > 1:
                non_bounced = [e for e in em_list if float(e.get("bounced_at") or 0.0) <= 0.0]
                if len(non_bounced) > 1:
                    top_em = non_bounced[0]
                    second_em = non_bounced[1]
                    if int(top_em.get("sent_count") or 0) == 0 and int(second_em.get("sent_count") or 0) == 0:
                        return {
                            "status": "ambiguous",
                            "query": q,
                            "candidates": [
                                {
                                    "contact_id": chosen["contact_id"],
                                    "display_name": chosen["display_name"],
                                    "email": e["email"],
                                    "label": e["label"],
                                    "company": chosen.get("company") or "",
                                }
                                for e in non_bounced[:4]
                            ],
                        }
            return {
                "status": "resolved",
                "query": q,
                "email": chosen["email"],
                "display_name": chosen["display_name"],
                "preferred_account_id": chosen.get("preferred_account_id") or "",
                "contact": chosen,
                "candidates": cands,
            }

        if len(exact_matches) > 1:
            return {"status": "ambiguous", "query": q, "candidates": exact_matches[:5]}

        if len(cands) == 1:
            chosen = cands[0]
            return {
                "status": "resolved",
                "query": q,
                "email": chosen["email"],
                "display_name": chosen["display_name"],
                "preferred_account_id": chosen.get("preferred_account_id") or "",
                "contact": chosen,
                "candidates": cands,
            }

        # Multiple contacts matched non-exactly; check if first is clearly dominant by exact given name / pinned / frequency
        first_tokens = (cands[0]["display_name"].lower().split() or [""])
        second_tokens = (cands[1]["display_name"].lower().split() or [""])
        same_first_token = first_tokens[0] == q_low and second_tokens[0] == q_low
        if same_first_token:
            return {"status": "ambiguous", "query": q, "candidates": cands[:5]}
        if int(cands[0].get("sent_count") or 0) >= max(3, int(cands[1].get("sent_count") or 0) * 3):
            chosen = cands[0]
            return {
                "status": "resolved",
                "query": q,
                "email": chosen["email"],
                "display_name": chosen["display_name"],
                "preferred_account_id": chosen.get("preferred_account_id") or "",
                "contact": chosen,
                "candidates": cands,
            }
        return {"status": "ambiguous", "query": q, "candidates": cands[:5]}
