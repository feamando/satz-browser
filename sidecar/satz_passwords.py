#!/usr/bin/env python3
"""
Satz Profile & Encrypted Password Vault (v0.4 Security Model)

1. User profiles with a Name and a 6-digit PIN.
2. Vault encryption (`profiles/<id>/vault.enc`):
   - `k_pin = Argon2id(pin, salt16, time_cost=3, memory_cost=64 MiB, parallelism=4, len=32)`
   - `device_key` = 32-byte random per-profile secret stored in OS keychain via `keyring`
     (service `satz-browser`, user `<profile_id>`).
   - `final_key = HKDF-SHA256(k_pin || device_key, info="satz-vault-v1", length=32)`
   - Cipher: `AES-256-GCM` with 12-byte random nonce per write.
   - File format: `{"v": 1, "salt": "<b64>", "nonce": "<b64>", "ct": "<b64>"}`
   - PIN verification is "does it decrypt" (no stored SHA-256 hash).
3. Lockout & Autolock:
   - After 5 wrong PIN attempts, wait 30s, doubling on each further failure up to 3600s (1 hour).
     Persisted in `profiles/profiles.json` (`registry.json` synced) so restarts do not reset it.
   - Auto-lock after `vault_autolock_minutes` (default 30 min) of inactivity, clearing in-memory env.
4. Automatic v0.3 Migration:
   - On first successful unlock of a legacy v0.3 profile (verified via legacy `salt` + `pin_hash`
     and existing `.env`), encrypts into `vault.enc`, overwrites `.env` with zeros, deletes `.env`,
     and removes `pin_hash` from the profile record.
5. Masked HTTP API & Exact-Host Matching:
   - `get_active_vault_summary()` never returns secret values or raw `.env` text.
   - `reveal_service_field(service, field, pin)` verifies the PIN by decrypting `vault.enc` and
     returns only the requested single secret value.
   - `find_credentials_for_target(url)` matches ONLY when the target URL's host equals, or is a
     subdomain of, an allowed host for that service (`<SERVICE>_URL` host or `KNOWN_SERVICE_ALIASES`).
"""

from __future__ import annotations

import base64
import csv
import email
import hashlib
import hmac
import http.cookiejar
import imaplib
import io
import ipaddress
import json
import os
import re
import secrets
import shutil
import sqlite3
import ssl
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zlib
from datetime import datetime, timezone
from email.header import decode_header
from pathlib import Path
from typing import Any

import keyring
from argon2.low_level import Type, hash_secret_raw
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF


PIN_REGEX = re.compile(r"^\d{6}$")
ENV_LINE_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$")
KEYRING_SERVICE = "satz-browser"
_DEFAULT_OS_KEYRING = keyring


class _ProcessMemoryKeyring:
    """Isolated in-memory keyring used only when SATZ_MEMORY_KEYRING=1 (tests/headless CI)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._store: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        with self._lock:
            return self._store.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        with self._lock:
            self._store[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        with self._lock:
            self._store.pop((service, username), None)


_MEM_KEYRING = _ProcessMemoryKeyring()


def _active_keyring() -> Any:
    """Return mocked keyring when patched, in-memory keyring under SATZ_MEMORY_KEYRING=1, else OS keyring."""
    if keyring is not _DEFAULT_OS_KEYRING:
        return keyring
    if os.environ.get("SATZ_MEMORY_KEYRING", "").strip() == "1":
        return _MEM_KEYRING
    return keyring

# Section 2.3: Exact host / subdomain matching. Notice `google.com` is NOT in GMAIL.
KNOWN_SERVICE_ALIASES: dict[str, list[str]] = {
    "GMAIL": ["mail.google.com", "gmail.com", "accounts.google.com"],
    "GOOGLE": ["accounts.google.com", "mail.google.com"],
    "GOOGLE_OAUTH": ["accounts.google.com", "oauth2.googleapis.com", "mail.google.com", "drive.google.com", "docs.google.com"],
    "GOOGLE_DRIVE": ["drive.google.com", "docs.google.com", "accounts.google.com"],
    "ONEDRIVE_OAUTH": ["login.microsoftonline.com", "login.live.com", "onedrive.live.com", "graph.microsoft.com"],
    "OUTLOOK": ["outlook.live.com", "outlook.office.com", "outlook.office365.com", "login.live.com", "hotmail.com"],
    "GITHUB": ["github.com", "api.github.com"],
    "ZALANDO": ["zalando.de", "en.zalando.de", "zalando.com"],
    "AMAZON": ["amazon.com", "amazon.de", "amazon.co.uk"],
    "NOTION": ["notion.so"],
    "SLACK": ["slack.com", "app.slack.com"],
    "CONFLUENCE": ["atlassian.net", "id.atlassian.com"],
    "JIRA": ["atlassian.net", "id.atlassian.com"],
    "BRAVE": ["search.brave.com", "api.search.brave.com"],
    "BRAVE_SEARCH": ["search.brave.com", "api.search.brave.com"],
    "KAGI": ["kagi.com"],
    "SERPER": ["google.serper.dev", "serper.dev"],
    "TAVILY": ["api.tavily.com", "tavily.com"],
    "WIKIPEDIA": ["wikipedia.org", "en.wikipedia.org", "de.wikipedia.org"],
    "WOLFRAM": ["wolframalpha.com", "api.wolframalpha.com"],
    "BOOKING": ["booking.com"],
    "AIRBNB": ["airbnb.com", "airbnb.de"],
    "HOTELS": ["hotels.com"],
    "SKYSCANNER": ["skyscanner.net", "skyscanner.com"],
    "DB_BAHN": ["bahn.de", "int.bahn.de"],
    "TRAINLINE": ["thetrainline.com", "trainline.com"],
    "GOOGLE_MAPS": ["maps.google.com", "maps.googleapis.com"],
    "MAPBOX": ["mapbox.com", "api.mapbox.com"],
    "GEIZHALS": ["geizhals.de", "geizhals.eu"],
    "CYBERPORT": ["cyberport.de"],
    "NOTEBOOKSBILLIGER": ["notebooksbilliger.de"],
    "NEWEGG": ["newegg.com"],
    "UNIQLO": ["uniqlo.com"],
    "ASOS": ["asos.com", "asos.de"],
    "REWE": ["rewe.de", "shop.rewe.de"],
    "HELLOFRESH": ["hellofresh.de", "hellofresh.com"],
    "WOLT": ["wolt.com"],
    "INSTACART": ["instacart.com"],
}


def _utc_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def atomic_write_bytes(path: Path, data: bytes, *, private: bool = True) -> None:
    """Writes bytes via same-directory temp file + fsync + atomic os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        if private and os.name != "nt":
            try:
                os.fchmod(fd, 0o600)
            except Exception:
                pass
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
        if os.name != "nt":
            try:
                dir_fd = os.open(str(path.parent), os.O_RDONLY)
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
            except Exception:
                pass
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass
        raise


def atomic_write_text(
    path: Path,
    text: str,
    *,
    encoding: str = "utf-8",
    private: bool = True,
) -> None:
    atomic_write_bytes(path, (text or "").encode(encoding), private=private)


def _slugify_profile(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (name or "").strip().lower()).strip("-")
    return s[:40] or "user"


def _legacy_hash_pin(pin: str, salt: str) -> str:
    return hashlib.sha256(f"{salt}:{pin}".encode("utf-8")).hexdigest()


def _extract_host(url_or_host: str) -> str:
    raw = (url_or_host or "").strip()
    if not raw or " " in raw or raw.startswith("?"):
        return ""
    if "://" in raw:
        try:
            parsed = urllib.parse.urlparse(raw)
            if parsed.scheme not in ("http", "https"):
                return ""
            return (parsed.hostname or "").lower().rstrip(".")
        except Exception:
            return ""
    # Only accept bare hostname if it looks like a valid domain (no query/search strings)
    candidate = raw.split("/")[0].split(":")[0].lower().rstrip(".")
    if re.match(r"^[a-z0-9-]+(\.[a-z0-9-]+)+$", candidate) or candidate in ("localhost", "127.0.0.1"):
        return candidate
    return ""


def host_matches_allowed(page_host: str, allowed_host: str) -> bool:
    """
    Returns True iff `page_host` equals `allowed_host` or is a subdomain of `allowed_host`.
    Example:
      - mail.google.com matches google.com or mail.google.com
      - accounts.google.com.evil.test does NOT match google.com or accounts.google.com
    """
    ph = (page_host or "").lower().rstrip(".")
    ah = (allowed_host or "").lower().rstrip(".")
    if not ph or not ah:
        return False
    if ph == ah:
        return True
    return ph.endswith("." + ah)


def _normalize_service_prefix(service_or_domain: str) -> str:
    s = (service_or_domain or "").strip().lower()
    s = re.sub(r"^https?://", "", s).split("/")[0].split(":")[0]
    for prefix in ("www.", "en.", "de.", "mail.", "app.", "my.", "accounts.", "login."):
        if s.startswith(prefix):
            s = s[len(prefix) :]
    parts = s.split(".")
    base = parts[0] if parts else s
    clean = re.sub(r"[^a-z0-9]+", "_", base).strip("_").upper()
    return clean or "SERVICE"


def _decode_mime_words(raw: str) -> str:
    if not raw:
        return ""
    out = []
    for part, enc in decode_header(raw):
        if isinstance(part, bytes):
            out.append(part.decode(enc or "utf-8", errors="replace"))
        else:
            out.append(str(part))
    return "".join(out)


LEGACY_ARGON2_TIME_COST = 3
LEGACY_ARGON2_MEMORY_COST = 65536  # 64 MiB in KiB
LEGACY_ARGON2_PARALLELISM = 4

# Portable v2 export parameters: 256 MiB Argon2id (t=3, p=4) protected by a >=12-char passphrase or 128-bit recovery code
EXPORT_V2_ARGON2_TIME_COST = 3
EXPORT_V2_ARGON2_MEMORY_COST = 262144  # 256 MiB in KiB
EXPORT_V2_ARGON2_PARALLELISM = 4
MIN_EXPORT_PASSPHRASE_LEN = 12
MAX_EXPORT_ENVELOPE_BYTES = 160 * 1024 * 1024
MAX_EXPORT_DECOMPRESS_BYTES = 128 * 1024 * 1024

_LOCKOUT_HMAC_INFO = b"satz-lockout-hmac-v1"
_LOCKOUT_SHADOW_SUFFIX = ":lockout_hmac"

# Faster interactive PIN derivation still backed by hardware-bound OS keyring device_key
INTERACTIVE_ARGON2_TIME_COST = 2
INTERACTIVE_ARGON2_MEMORY_COST = 32768  # 32 MiB in KiB
INTERACTIVE_ARGON2_PARALLELISM = 4


def derive_vault_key(
    pin: str,
    salt16: bytes,
    device_key: bytes,
    *,
    time_cost: int = LEGACY_ARGON2_TIME_COST,
    memory_cost: int = LEGACY_ARGON2_MEMORY_COST,
    parallelism: int = LEGACY_ARGON2_PARALLELISM,
) -> bytes:
    """
    Section 2.2:
    k_pin = Argon2id(pin, salt16, time_cost, memory_cost, parallelism, len=32)
    final_key = HKDF-SHA256(k_pin || device_key, info="satz-vault-v1")
    """
    if len(salt16) != 16:
        raise ValueError("salt16 must be 16 bytes")
    if len(device_key) != 32:
        raise ValueError("device_key must be 32 bytes")
    k_pin = hash_secret_raw(
        secret=pin.encode("utf-8"),
        salt=salt16,
        time_cost=max(1, int(time_cost)),
        memory_cost=max(8192, int(memory_cost)),
        parallelism=max(1, int(parallelism)),
        hash_len=32,
        type=Type.ID,
    )
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=b"satz-vault-v1",
    )
    return hkdf.derive(k_pin + device_key)


def _envelope_kdf_params(
    envelope: dict[str, Any],
    *,
    default_t: int = LEGACY_ARGON2_TIME_COST,
    default_m: int = LEGACY_ARGON2_MEMORY_COST,
    default_p: int = LEGACY_ARGON2_PARALLELISM,
    min_t: int = 1,
    min_m: int = 8192,
    max_m: int = 524288,
) -> tuple[int, int, int]:
    """Extracts and validates Argon2id parameters from a vault/export envelope."""
    raw = envelope.get("kdf") if isinstance(envelope, dict) else None
    if isinstance(raw, dict):
        try:
            t = int(raw.get("t", default_t))
            m = int(raw.get("m", default_m))
            p = int(raw.get("p", default_p))
        except Exception as exc:
            raise ValueError("Unsupported KDF parameters in profile file.") from exc
        if t < min_t or t > 10 or m < min_m or m > max_m or p < 1 or p > 16:
            raise ValueError("Unsupported KDF parameters in profile file.")
        return t, m, p
    return default_t, default_m, default_p


def vault_kdf_signature(envelope: dict[str, Any]) -> str:
    """Stable binding signature tying a cached vault key to its salt and Argon2id parameters."""
    t, m, p = _envelope_kdf_params(envelope)
    return f"{envelope.get('salt', '')}:{t}:{m}:{p}"


def encrypt_vault_payload_with_key(
    plaintext: str,
    pin: str,
    device_key: bytes,
    salt16: bytes | None = None,
    *,
    time_cost: int = INTERACTIVE_ARGON2_TIME_COST,
    memory_cost: int = INTERACTIVE_ARGON2_MEMORY_COST,
    parallelism: int = INTERACTIVE_ARGON2_PARALLELISM,
) -> tuple[dict[str, Any], bytes]:
    salt = salt16 if (salt16 and len(salt16) == 16) else os.urandom(16)
    nonce = os.urandom(12)
    key = derive_vault_key(
        pin,
        salt,
        device_key,
        time_cost=time_cost,
        memory_cost=memory_cost,
        parallelism=parallelism,
    )
    aesgcm = AESGCM(key)
    ct = aesgcm.encrypt(nonce, plaintext.encode("utf-8"), b"satz-vault-v1")
    envelope = {
        "v": 1,
        "kdf": {"t": int(time_cost), "m": int(memory_cost), "p": int(parallelism)},
        "salt": base64.b64encode(salt).decode("ascii"),
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ct": base64.b64encode(ct).decode("ascii"),
    }
    return envelope, key


def encrypt_vault_payload(plaintext: str, pin: str, device_key: bytes, salt16: bytes | None = None) -> dict[str, Any]:
    envelope, _ = encrypt_vault_payload_with_key(plaintext, pin, device_key, salt16=salt16)
    return envelope


def decrypt_vault_payload_with_key(envelope: dict[str, Any], key: bytes) -> str:
    if int(envelope.get("v", 0)) != 1:
        raise ValueError("Unsupported vault version")
    nonce = base64.b64decode(envelope["nonce"])
    ct = base64.b64decode(envelope["ct"])
    aesgcm = AESGCM(key)
    pt_bytes = aesgcm.decrypt(nonce, ct, b"satz-vault-v1")
    return pt_bytes.decode("utf-8")


def decrypt_vault_payload_and_key(envelope: dict[str, Any], pin: str, device_key: bytes) -> tuple[str, bytes]:
    if int(envelope.get("v", 0)) != 1:
        raise ValueError("Unsupported vault version")
    salt = base64.b64decode(envelope["salt"])
    t, m, p = _envelope_kdf_params(envelope)
    key = derive_vault_key(pin, salt, device_key, time_cost=t, memory_cost=m, parallelism=p)
    return decrypt_vault_payload_with_key(envelope, key), key


def decrypt_vault_payload(envelope: dict[str, Any], pin: str, device_key: bytes) -> str:
    pt, _ = decrypt_vault_payload_and_key(envelope, pin, device_key)
    return pt


PORTABLE_BUNDLE_FORMAT = "satz-profile-v1"
PORTABLE_BUNDLE_AAD = b"satz-profile-export-v1"
PORTABLE_BUNDLE_V2_FORMAT = "satz-profile-v2"
PORTABLE_BUNDLE_V2_AAD = b"satz-profile-export-v2"
VAULT_META_TS_PREFIX = "# @satz-meta-ts "
VAULT_V2_FORMAT = "satz-vault/2"
VAULT_V1_BACKUP_NAME = "vault.v1.bak.enc"
#: v0.43 profile pictures: plaintext WebP files in `profiles/<id>/`, outside the vault (see satz_profile_avatar).
AVATAR_FILENAMES: dict[int, str] = {256: "avatar.webp", 64: "avatar_64.webp"}
PSL_DAT_PATH = Path(__file__).resolve().parent / "data" / "public_suffix_list.dat"

_NON_LOGIN_OAUTH_PREFIXES = frozenset({"GOOGLE_OAUTH", "ONEDRIVE_OAUTH"})
_API_ONLY_PROVIDER_PREFIXES = frozenset(
    {
        "GEMINI",
        "OPENAI",
        "ANTHROPIC",
        "MISTRAL",
        "XAI",
        "GROQ",
        "DEEPSEEK",
        "COHERE",
        "BRAVE",
        "BRAVE_SEARCH",
        "KAGI",
        "SERPER",
        "DDGS",
        "EXA",
        "TAVILY",
        "HF",
        "WOLFRAM",
        "CLOUD_AI",
    }
)
_LOGIN_SECRET_SUFFIXES = (
    "_USERNAME",
    "_USER",
    "_EMAIL",
    "_LOGIN",
    "_PASSWORD",
    "_PASS",
    "_SECRET",
    "_URL",
    "_DOMAIN",
)
_NON_LOGIN_INFRA_SUFFIXES = (
    "_IMAP_HOST",
    "_SMTP_HOST",
    "_POP3_HOST",
    "_API_KEY",
    "_TOKEN",
    "_ACCESS_TOKEN",
    "_REFRESH_TOKEN",
    "_CLIENT_ID",
    "_CLIENT_SECRET",
)

_PSL_LOCK = threading.Lock()
_PSL_CACHE: tuple[frozenset[str], frozenset[str], frozenset[str]] | None = None


def _load_psl_rules() -> tuple[frozenset[str], frozenset[str], frozenset[str]]:
    """Loads vendored Mozilla Public Suffix List (ICANN + Private domains) once."""
    global _PSL_CACHE
    with _PSL_LOCK:
        if _PSL_CACHE is not None:
            return _PSL_CACHE
        exact: set[str] = set()
        wildcard: set[str] = set()
        exception: set[str] = set()
        if PSL_DAT_PATH.is_file():
            for raw_line in PSL_DAT_PATH.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("//"):
                    continue
                token = line.split()[0].lower().rstrip(".")
                if not token:
                    continue
                try:
                    labels = [
                        (lbl.encode("idna").decode("ascii").lower() if not lbl.isascii() else lbl.lower())
                        for lbl in token.lstrip("!").lstrip("*.").split(".")
                        if lbl
                    ]
                    norm = ".".join(labels)
                except Exception:
                    norm = token.lstrip("!").lstrip("*.").lower()
                if not norm:
                    continue
                if token.startswith("!"):
                    exception.add(norm)
                elif token.startswith("*."):
                    wildcard.add(norm)
                else:
                    exact.add(norm)
        else:
            exact.update({"com", "org", "net", "edu", "gov", "io", "de", "co.uk", "org.uk", "com.au", "github.io"})
        _PSL_CACHE = (frozenset(exact), frozenset(wildcard), frozenset(exception))
        return _PSL_CACHE


def _normalize_host_punycode(host: str) -> str:
    clean = (host or "").strip().lower().rstrip(".")
    if clean.startswith("[") and clean.endswith("]"):
        clean = clean[1:-1]
    if not clean or any(c.isspace() for c in clean):
        return ""
    if clean.isascii():
        return clean
    try:
        return ".".join(
            lbl.encode("idna").decode("ascii").lower() if not lbl.isascii() else lbl
            for lbl in clean.split(".")
        )
    except Exception:
        return clean


def _parse_origin_parts(raw: str) -> tuple[str, str, int | None]:
    """Extracts `(scheme_or_empty, hostname, non_default_port_or_none)` from an origin, URL, or bare host."""
    s = (raw or "").strip()
    if not s or any(c.isspace() for c in s) or s.startswith("?"):
        return "", "", None
    if "://" in s:
        try:
            parsed = urllib.parse.urlparse(s)
        except Exception:
            return "", "", None
        scheme = (parsed.scheme or "").lower()
        if scheme not in ("http", "https"):
            return "", "", None
        host = _normalize_host_punycode(parsed.hostname or "")
        if not host:
            return "", "", None
        port: int | None = None
        try:
            raw_port = parsed.port
            if raw_port is not None and not (
                (scheme == "http" and raw_port == 80) or (scheme == "https" and raw_port == 443)
            ):
                port = int(raw_port)
        except ValueError:
            port = None
        return scheme, host, port

    # Bare hostname with optional :port or /path
    head = s.split("/")[0]
    host_part = head
    port_val: int | None = None
    if head.startswith("[") and "]" in head:
        end_idx = head.index("]")
        host_part = head[1:end_idx]
        rest = head[end_idx + 1 :]
        if rest.startswith(":") and rest[1:].isdigit():
            port_val = int(rest[1:])
    elif ":" in head:
        hp, pp = head.rsplit(":", 1)
        if pp.isdigit():
            host_part = hp
            port_val = int(pp)
    host = _normalize_host_punycode(host_part)
    if not host:
        return "", "", None
    if is_ip_or_localhost(host) or re.match(r"^[a-z0-9-]+(\.[a-z0-9-]+)+$", host):
        return "", host, port_val
    return "", "", None


def is_ip_or_localhost(host: str) -> bool:
    clean = _normalize_host_punycode(host)
    if not clean:
        return True
    if clean == "localhost" or clean.endswith(".localhost"):
        return True
    try:
        ipaddress.ip_address(clean)
        return True
    except ValueError:
        pass
    return "." not in clean


def etld_plus_1(url_or_host: str) -> str | None:
    """
    Computes the registrable domain (eTLD+1) using the vendored Mozilla Public Suffix List.
    Returns `None` for IP literals, `localhost`, single-label hosts, invalid inputs, or bare public suffixes.
    """
    _scheme, host, _port = _parse_origin_parts(url_or_host)
    if not host or is_ip_or_localhost(host):
        return None
    labels = [lbl for lbl in host.split(".") if lbl]
    if len(labels) < 2:
        return None
    exact, wildcard, exception = _load_psl_rules()

    suffix_len = 0
    for i in range(len(labels)):
        candidate = ".".join(labels[i:])
        if candidate in exception:
            suffix_len = max(1, len(labels) - i - 1)
            break
    if suffix_len == 0:
        best_match = 0
        for i in range(len(labels)):
            candidate = ".".join(labels[i:])
            label_count = len(labels) - i
            if candidate in exact and label_count > best_match:
                best_match = label_count
            if i + 1 <= len(labels):
                # *.tail matches one label before tail
                tail = ".".join(labels[i + 1 :]) if (i + 1) < len(labels) else ""
                if tail and tail in wildcard and label_count > best_match:
                    best_match = label_count
        suffix_len = best_match if best_match > 0 else 1

    if len(labels) <= suffix_len:
        return None
    return ".".join(labels[-(suffix_len + 1) :])


def canonicalize_origin_entry(raw: str) -> str:
    scheme, host, port = _parse_origin_parts(raw)
    if not host:
        return ""
    rendered_host = f"[{host}]" if ":" in host else host
    netloc = f"{rendered_host}:{port}" if port is not None else rendered_host
    if scheme:
        return f"{scheme}://{netloc}"
    return netloc


def _normalize_never_save_host(raw: str) -> str:
    scheme, host, port = _parse_origin_parts(raw)
    if not host:
        return ""
    rendered_host = f"[{host}]" if ":" in host else host
    if port is not None and scheme:
        return f"{scheme}://{rendered_host}:{port}"
    return f"{rendered_host}:{port}" if port is not None else rendered_host


def _strip_www(host: str) -> str:
    return host[4:] if host.startswith("www.") and len(host) > 4 else host


def _scheme_compatible(page_scheme: str, entry_scheme: str) -> bool:
    if not page_scheme:
        return True
    if page_scheme == "https":
        return entry_scheme in ("https", "")
    if page_scheme == "http":
        return entry_scheme in ("http", "")
    return False


def _match_login_against_page(page_url: str, entry: dict[str, Any]) -> tuple[str | None, int]:
    """
    Returns `(tier, match_quality)` where `tier` is `'primary'`, `'related'`, or `None`.
    `match_quality` is higher for exact host/scheme matches than www.-stripped matches.
    """
    p_scheme, p_host, p_port = _parse_origin_parts(page_url)
    if not p_host:
        return None, 0
    p_bare = _strip_www(p_host)
    p_etld = etld_plus_1(p_host)

    best_tier: str | None = None
    best_quality = -1

    for raw_orig in entry.get("origins") or []:
        e_scheme, e_host, e_port = _parse_origin_parts(str(raw_orig or ""))
        if not e_host:
            continue
        if not _scheme_compatible(p_scheme, e_scheme):
            continue
        port_mismatch = (e_port is not None and p_port is not None and e_port != p_port)
        if e_host == p_host and not port_mismatch:
            q = 4 if e_scheme == p_scheme and e_scheme else 3
            if best_tier != "primary" or q > best_quality:
                best_tier = "primary"
                best_quality = q
            continue
        if _strip_www(e_host) == p_bare and not port_mismatch:
            q = 2 if e_scheme == p_scheme and e_scheme else 1
            if best_tier != "primary" or q > best_quality:
                best_tier = "primary"
                best_quality = q
            continue
        if p_etld and etld_plus_1(e_host) == p_etld and best_tier != "primary":
            best_tier = "related"
            best_quality = 1 if e_scheme == p_scheme else 0

    return best_tier, best_quality


def _empty_vault_meta_ts() -> dict[str, dict[str, float]]:
    return {"k": {}, "d": {}, "l": {}, "ld": {}, "n": {}}


def _normalize_meta_ts(raw_meta: dict[str, Any] | None) -> dict[str, dict[str, float]]:
    out = _empty_vault_meta_ts()
    if not isinstance(raw_meta, dict):
        return out
    for src_key in ("u", "k"):
        b = raw_meta.get(src_key)
        if isinstance(b, dict):
            for k, v in b.items():
                if k and isinstance(v, (int, float)):
                    out["k"][str(k)] = max(out["k"].get(str(k), 0.0), float(v))
    for bucket in ("d", "l", "ld", "n"):
        b = raw_meta.get(bucket)
        if isinstance(b, dict):
            out[bucket] = {
                str(k): float(v)
                for k, v in b.items()
                if k and isinstance(v, (int, float))
            }
    if isinstance(raw_meta.get("nd"), dict):
        out["nd"] = {
            str(k): float(v)
            for k, v in raw_meta["nd"].items()
            if k and isinstance(v, (int, float))
        }
    return out


def _normalize_login_history(raw_hist: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not isinstance(raw_hist, list):
        return out
    seen: set[tuple[str, float]] = set()
    for item in raw_hist:
        if not isinstance(item, dict):
            continue
        pw = str(item.get("password") or "")
        if not pw:
            continue
        ch_at = float(item.get("changed_at") or 0.0)
        sig = (pw, ch_at)
        if sig in seen:
            continue
        seen.add(sig)
        out.append({"password": pw, "changed_at": ch_at})
    out.sort(key=lambda x: float(x.get("changed_at") or 0.0), reverse=True)
    return out[:20]


def _normalize_login_entry(raw: dict[str, Any], *, now: float | None = None) -> dict[str, Any]:
    ts_now = float(now if now is not None else time.time())
    origins_raw = raw.get("origins")
    if isinstance(origins_raw, str):
        origins_list = [origins_raw]
    elif isinstance(origins_raw, list):
        origins_list = [str(o or "") for o in origins_raw]
    else:
        origins_list = []
    origins: list[str] = []
    seen_orig: set[str] = set()
    for orig in origins_list:
        c = canonicalize_origin_entry(orig)
        if c and c not in seen_orig:
            seen_orig.add(c)
            origins.append(c)

    created_at = float(raw.get("created_at") or ts_now)
    updated_at = float(raw.get("updated_at") or created_at)
    last_used_at = float(raw.get("last_used_at") or 0.0)
    try:
        times_used = max(0, int(raw.get("times_used") or 0))
    except Exception:
        times_used = 0

    title = str(raw.get("title") or "").strip()
    if not title and origins:
        _, h, _ = _parse_origin_parts(origins[0])
        title = _strip_www(h) or origins[0]
    if not title:
        title = "Login"

    entry: dict[str, Any] = {
        "id": str(raw.get("id") or uuid.uuid4()).strip() or str(uuid.uuid4()),
        "title": title,
        "origins": origins,
        "username": str(raw.get("username") or "").strip(),
        "password": str(raw.get("password") or ""),
        "notes": str(raw.get("notes") or ""),
        "created_at": created_at,
        "updated_at": updated_at,
        "last_used_at": last_used_at,
        "times_used": times_used,
        "history": _normalize_login_history(raw.get("history")),
    }
    if bool(raw.get("needs_review")):
        entry["needs_review"] = True
    return entry


def sanitize_login_metadata(entry: dict[str, Any]) -> dict[str, Any]:
    """Strips secret password strings before returning a login summary over HTTP or to chat tools."""
    hist = entry.get("history") if isinstance(entry.get("history"), list) else []
    out: dict[str, Any] = {
        "id": str(entry.get("id") or ""),
        "title": str(entry.get("title") or ""),
        "origins": list(entry.get("origins") or []),
        "username": str(entry.get("username") or ""),
        "notes": str(entry.get("notes") or ""),
        "created_at": float(entry.get("created_at") or 0.0),
        "updated_at": float(entry.get("updated_at") or 0.0),
        "last_used_at": float(entry.get("last_used_at") or 0.0),
        "times_used": int(entry.get("times_used") or 0),
        "has_password": bool(entry.get("password")),
        "history_count": len(hist),
        "history_timestamps": [float(h.get("changed_at") or 0.0) for h in hist if isinstance(h, dict)],
    }
    if bool(entry.get("needs_review")):
        out["needs_review"] = True
    return out


def _friendly_title_for_v1_prefix(pfx: str, origins: list[str]) -> str:
    pretty_map = {
        "GITHUB": "GitHub",
        "GMAIL": "Gmail",
        "NOTION": "Notion",
        "SLACK": "Slack",
        "AMAZON": "Amazon",
        "ZALANDO": "Zalando",
    }
    if pfx in pretty_map:
        return pretty_map[pfx]
    if origins:
        _, h, _ = _parse_origin_parts(origins[0])
        if h:
            return _strip_www(h)
    return pfx.replace("_", " ").title()


def derive_export_key(
    pin: str,
    salt16: bytes,
    *,
    time_cost: int = INTERACTIVE_ARGON2_TIME_COST,
    memory_cost: int = INTERACTIVE_ARGON2_MEMORY_COST,
    parallelism: int = INTERACTIVE_ARGON2_PARALLELISM,
) -> bytes:
    """
    Derives a standalone portable 256-bit export key solely from the 6-digit PIN and salt
    so `.satzprofile` bundles can be opened offline on another device without source OS keychain state.
    """
    clean_pin = (pin or "").strip()
    if not PIN_REGEX.match(clean_pin):
        raise ValueError("PIN must be exactly 6 digits (000000-999999).")
    if len(salt16) != 16:
        raise ValueError("salt16 must be 16 bytes")
    k_pin = hash_secret_raw(
        secret=clean_pin.encode("utf-8"),
        salt=salt16,
        time_cost=max(1, int(time_cost)),
        memory_cost=max(8192, int(memory_cost)),
        parallelism=max(1, int(parallelism)),
        hash_len=32,
        type=Type.ID,
    )
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=PORTABLE_BUNDLE_AAD,
    )
    return hkdf.derive(k_pin)


def generate_export_recovery_code() -> str:
    """Generates a 128-bit random uppercase recovery code grouped into 4-character hex blocks."""
    raw_hex = secrets.token_bytes(16).hex().upper()
    return "-".join(raw_hex[i : i + 4] for i in range(0, len(raw_hex), 4))


def _normalize_export_v2_secret(secret: str, secret_kind: str) -> str:
    kind = (secret_kind or "").strip().lower()
    if kind == "recovery_code":
        cleaned = re.sub(r"[\s-]+", "", str(secret or "")).upper()
        if len(cleaned) < 24 or not re.fullmatch(r"[0-9A-F]+", cleaned):
            raise ValueError("Invalid recovery code format.")
        return cleaned
    if kind == "passphrase":
        cleaned = str(secret or "").strip()
        if len(cleaned) < MIN_EXPORT_PASSPHRASE_LEN:
            raise ValueError(
                f"Export passphrase must be at least {MIN_EXPORT_PASSPHRASE_LEN} characters."
            )
        return cleaned
    raise ValueError("Unsupported portable backup secret kind.")


def derive_export_v2_key(
    secret: str,
    salt16: bytes,
    *,
    secret_kind: str = "passphrase",
    time_cost: int = EXPORT_V2_ARGON2_TIME_COST,
    memory_cost: int = EXPORT_V2_ARGON2_MEMORY_COST,
    parallelism: int = EXPORT_V2_ARGON2_PARALLELISM,
) -> bytes:
    """
    Derives a 256-bit export key using Argon2id (m=256 MiB, t=3 by default)
    and HKDF-SHA256 from a >=12-char passphrase or 128-bit recovery code.
    """
    norm_secret = _normalize_export_v2_secret(secret, secret_kind)
    if len(salt16) != 16:
        raise ValueError("salt16 must be 16 bytes")
    k_sec = hash_secret_raw(
        secret=norm_secret.encode("utf-8"),
        salt=salt16,
        time_cost=max(1, int(time_cost)),
        memory_cost=max(8192, int(memory_cost)),
        parallelism=max(1, int(parallelism)),
        hash_len=32,
        type=Type.ID,
    )
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=PORTABLE_BUNDLE_V2_AAD,
    )
    return hkdf.derive(k_sec)


def _decompress_bundle_capped(compressed: bytes, max_bytes: int = MAX_EXPORT_DECOMPRESS_BYTES) -> bytes:
    """Streaming zlib decompression enforcing an upper output byte cap before full allocation."""
    if max_bytes <= 0:
        raise ValueError("Invalid decompression limit.")
    dec = zlib.decompressobj()
    out = dec.decompress(compressed, max_bytes)
    if dec.unconsumed_tail:
        raise ValueError(f"Profile bundle exceeds maximum uncompressed size ({max_bytes} bytes).")
    tail = dec.flush()
    if len(out) + len(tail) > max_bytes:
        raise ValueError(f"Profile bundle exceeds maximum uncompressed size ({max_bytes} bytes).")
    return out + tail


def encrypt_portable_bundle_v1(
    payload_bytes: bytes,
    pin: str,
    *,
    time_cost: int = INTERACTIVE_ARGON2_TIME_COST,
    memory_cost: int = INTERACTIVE_ARGON2_MEMORY_COST,
    parallelism: int = INTERACTIVE_ARGON2_PARALLELISM,
) -> bytes:
    """Legacy v1 `.satzprofile` encryption retained strictly for backwards-compatibility tests."""
    salt = os.urandom(16)
    nonce = os.urandom(12)
    key = derive_export_key(
        pin,
        salt,
        time_cost=time_cost,
        memory_cost=memory_cost,
        parallelism=parallelism,
    )
    compressed = zlib.compress(payload_bytes, level=6)
    ct = AESGCM(key).encrypt(nonce, compressed, PORTABLE_BUNDLE_AAD)
    envelope = {
        "v": 1,
        "format": PORTABLE_BUNDLE_FORMAT,
        "kdf": {"t": int(time_cost), "m": int(memory_cost), "p": int(parallelism)},
        "salt": base64.b64encode(salt).decode("ascii"),
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ct": base64.b64encode(ct).decode("ascii"),
    }
    return json.dumps(envelope, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def encrypt_portable_bundle_v2(
    payload_bytes: bytes,
    passphrase: str | None = None,
    *,
    use_recovery_code: bool = False,
    time_cost: int = EXPORT_V2_ARGON2_TIME_COST,
    memory_cost: int = EXPORT_V2_ARGON2_MEMORY_COST,
    parallelism: int = EXPORT_V2_ARGON2_PARALLELISM,
) -> tuple[bytes, str, str]:
    """
    Compresses and AES-256-GCM encrypts a `.satzprofile` v2 bundle with Argon2id (m=256 MiB, t=3).
    Requires a >=12-char passphrase or generates a 128-bit recovery code.
    Returns `(envelope_bytes, generated_recovery_code_or_empty, secret_kind)`.
    """
    clean_pass = str(passphrase or "").strip()
    if use_recovery_code or not clean_pass:
        recovery_code = generate_export_recovery_code()
        secret_kind = "recovery_code"
        secret_val = recovery_code
    else:
        recovery_code = ""
        secret_kind = "passphrase"
        secret_val = _normalize_export_v2_secret(clean_pass, "passphrase")

    salt = os.urandom(16)
    nonce = os.urandom(12)
    key = derive_export_v2_key(
        secret_val,
        salt,
        secret_kind=secret_kind,
        time_cost=time_cost,
        memory_cost=memory_cost,
        parallelism=parallelism,
    )
    compressed = zlib.compress(payload_bytes, level=6)
    ct = AESGCM(key).encrypt(nonce, compressed, PORTABLE_BUNDLE_V2_AAD)
    envelope = {
        "v": 2,
        "format": PORTABLE_BUNDLE_V2_FORMAT,
        "secret_kind": secret_kind,
        "kdf": {"t": int(time_cost), "m": int(memory_cost), "p": int(parallelism)},
        "salt": base64.b64encode(salt).decode("ascii"),
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ct": base64.b64encode(ct).decode("ascii"),
    }
    return json.dumps(envelope, separators=(",", ":"), ensure_ascii=False).encode("utf-8"), recovery_code, secret_kind


def encrypt_portable_bundle(
    payload_bytes: bytes,
    passphrase: str,
    *,
    time_cost: int = EXPORT_V2_ARGON2_TIME_COST,
    memory_cost: int = EXPORT_V2_ARGON2_MEMORY_COST,
    parallelism: int = EXPORT_V2_ARGON2_PARALLELISM,
) -> bytes:
    """Encrypts a `.satzprofile` v2 bundle with a >=12-character passphrase (Argon2id m=256 MiB, t=3)."""
    enc_bytes, _, _ = encrypt_portable_bundle_v2(
        payload_bytes,
        passphrase=_normalize_export_v2_secret(passphrase, "passphrase"),
        use_recovery_code=False,
        time_cost=time_cost,
        memory_cost=memory_cost,
        parallelism=parallelism,
    )
    return enc_bytes


def decrypt_portable_bundle(
    raw_bytes: bytes,
    secret: str,
    *,
    max_decompress_bytes: int = MAX_EXPORT_DECOMPRESS_BYTES,
) -> bytes:
    """Decrypts and boundedly decompresses a v2 (passphrase/recovery code) or legacy v1 (PIN) `.satzprofile` bundle."""
    if not raw_bytes or len(raw_bytes) > MAX_EXPORT_ENVELOPE_BYTES:
        raise ValueError("Unsupported profile file size.")
    try:
        envelope = json.loads(raw_bytes.decode("utf-8"))
        if not isinstance(envelope, dict):
            raise ValueError("Unsupported profile file format.")
        ver = envelope.get("v")
        fmt = envelope.get("format")
        if ver == 2 and fmt == PORTABLE_BUNDLE_V2_FORMAT:
            secret_kind = str(envelope.get("secret_kind") or "passphrase").strip().lower()
            t, m, p = _envelope_kdf_params(
                envelope,
                default_t=EXPORT_V2_ARGON2_TIME_COST,
                default_m=EXPORT_V2_ARGON2_MEMORY_COST,
                default_p=EXPORT_V2_ARGON2_PARALLELISM,
                min_t=EXPORT_V2_ARGON2_TIME_COST,
                min_m=EXPORT_V2_ARGON2_MEMORY_COST,
            )
            salt = base64.b64decode(envelope["salt"])
            nonce = base64.b64decode(envelope["nonce"])
            ct = base64.b64decode(envelope["ct"])
            key = derive_export_v2_key(
                secret,
                salt,
                secret_kind=secret_kind,
                time_cost=t,
                memory_cost=m,
                parallelism=p,
            )
            compressed = AESGCM(key).decrypt(nonce, ct, PORTABLE_BUNDLE_V2_AAD)
            return _decompress_bundle_capped(compressed, max_bytes=max_decompress_bytes)
        if ver == 1 and fmt == PORTABLE_BUNDLE_FORMAT:
            clean_pin = (secret or "").strip()
            if not PIN_REGEX.match(clean_pin):
                raise ValueError("PIN must be exactly 6 digits.")
            t, m, p = _envelope_kdf_params(envelope)
            salt = base64.b64decode(envelope["salt"])
            nonce = base64.b64decode(envelope["nonce"])
            ct = base64.b64decode(envelope["ct"])
            key = derive_export_key(clean_pin, salt, time_cost=t, memory_cost=m, parallelism=p)
            compressed = AESGCM(key).decrypt(nonce, ct, PORTABLE_BUNDLE_AAD)
            return _decompress_bundle_capped(compressed, max_bytes=max_decompress_bytes)
        raise ValueError("Unsupported profile file format.")
    except ValueError as exc:
        msg = str(exc)
        if any(
            tok in msg
            for tok in (
                "Unsupported",
                "6 digits",
                "at least",
                "Invalid recovery code",
                "maximum uncompressed size",
                "Invalid decompression",
                "KDF",
            )
        ):
            raise
        raise ValueError("Invalid backup secret or corrupted profile file.") from exc
    except (InvalidTag, KeyError, json.JSONDecodeError, UnicodeDecodeError, zlib.error, Exception) as exc:
        raise ValueError("Invalid backup secret or corrupted profile file.") from exc


def _compute_lockout_hmac(
    device_key: bytes,
    profile_id: str,
    failed_attempts: int,
    lockout_until: float,
) -> str:
    """Computes a device-key-bound HMAC-SHA256 authenticating per-profile lockout counters."""
    subkey = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=_LOCKOUT_HMAC_INFO,
    ).derive(device_key)
    msg = f"satz-lockout-v1|{profile_id}|{int(failed_attempts)}|{float(lockout_until):.6f}".encode("utf-8")
    return hmac.new(subkey, msg, hashlib.sha256).hexdigest()


def _clamp_iso_timestamp_to_now(raw_iso: Any, now_ts: float | None = None) -> str:
    cap = float(now_ts if now_ts is not None else time.time())
    s = str(raw_iso or "").strip()
    if not s:
        return datetime.fromtimestamp(cap, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        ts = dt.timestamp()
        if ts > cap:
            return datetime.fromtimestamp(cap, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        return datetime.fromtimestamp(cap, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clamp_vault_meta_ts(meta_ts: dict[str, Any] | None, now_ts: float | None = None) -> dict[str, dict[str, float]]:
    cap = float(now_ts if now_ts is not None else time.time())
    cleaned = _empty_vault_meta_ts()
    if not isinstance(meta_ts, dict):
        return cleaned
    for bucket in ("k", "d", "l", "ld", "n", "nd"):
        src = meta_ts.get(bucket)
        if not isinstance(src, dict):
            continue
        dst = cleaned.setdefault(bucket, {})
        for key, raw_v in src.items():
            try:
                v = float(raw_v)
            except (TypeError, ValueError):
                continue
            if key and v > 0.0:
                dst[str(key)] = min(v, cap)
    return cleaned


def merge_vault_env_by_timestamps(
    local_env: dict[str, str],
    local_meta_ts: dict[str, Any] | None,
    incoming_env: dict[str, str],
    incoming_meta_ts: dict[str, Any] | None,
) -> tuple[dict[str, str], dict[str, dict[str, float]]]:
    """Merges two credential vault maps taking whichever live edit or deletion tombstone is newer."""
    l_k = dict((local_meta_ts or {}).get("k") or {})
    l_d = dict((local_meta_ts or {}).get("d") or {})
    r_k = dict((incoming_meta_ts or {}).get("k") or {})
    r_d = dict((incoming_meta_ts or {}).get("d") or {})

    all_keys = (
        set(local_env.keys())
        | set(incoming_env.keys())
        | set(l_k.keys())
        | set(l_d.keys())
        | set(r_k.keys())
        | set(r_d.keys())
    )
    merged_env: dict[str, str] = {}
    merged_meta = _empty_vault_meta_ts()

    for key in sorted(all_keys):
        in_loc = key in local_env
        in_inc = key in incoming_env
        loc_live_ts = float(l_k.get(key) or 0.0) if in_loc else -1.0
        loc_del_ts = float(l_d.get(key) or 0.0)
        inc_live_ts = float(r_k.get(key) or 0.0) if in_inc else -1.0
        inc_del_ts = float(r_d.get(key) or 0.0)

        if in_loc and loc_del_ts > loc_live_ts:
            loc_del_ts = 0.0
        if in_inc and inc_del_ts > inc_live_ts:
            inc_del_ts = 0.0

        loc_event_ts = loc_live_ts if in_loc else loc_del_ts
        inc_event_ts = inc_live_ts if in_inc else inc_del_ts
        loc_present = in_loc or loc_del_ts > 0.0
        inc_present = in_inc or inc_del_ts > 0.0

        if loc_present and (not inc_present or loc_event_ts > inc_event_ts):
            win_is_live = in_loc
            win_val = local_env.get(key, "")
            win_ts = loc_event_ts
        elif inc_present and (not loc_present or inc_event_ts > loc_event_ts):
            win_is_live = in_inc
            win_val = incoming_env.get(key, "")
            win_ts = inc_event_ts
        else:
            if in_loc and in_inc:
                win_is_live = True
                win_val = local_env[key]
                win_ts = max(loc_event_ts, inc_event_ts)
            elif in_loc:
                win_is_live = True
                win_val = local_env[key]
                win_ts = loc_event_ts
            elif in_inc:
                win_is_live = True
                win_val = incoming_env[key]
                win_ts = inc_event_ts
            else:
                win_is_live = False
                win_val = ""
                win_ts = max(loc_del_ts, inc_del_ts)

        if win_is_live:
            merged_env[key] = win_val
            if win_ts > 0.0:
                merged_meta["k"][key] = float(win_ts)
        elif win_ts > 0.0:
            merged_meta["d"][key] = float(win_ts)

    return merged_env, merged_meta


def _normalize_vault_payload_for_merge(raw: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {
            "format": VAULT_V2_FORMAT,
            "secrets": {},
            "logins": [],
            "never_save": [],
            "meta_ts": _empty_vault_meta_ts(),
        }
    raw_secrets = raw.get("secrets") if isinstance(raw.get("secrets"), dict) else raw.get("env")
    secrets_map = {str(k): str(v) for k, v in (raw_secrets or {}).items()}
    logins = [
        _normalize_login_entry(item)
        for item in (raw.get("logins") or [])
        if isinstance(item, dict)
    ]
    never_save: list[str] = []
    seen_ns: set[str] = set()
    for ns_raw in raw.get("never_save") or []:
        ns = _normalize_never_save_host(str(ns_raw or ""))
        if ns and ns not in seen_ns:
            seen_ns.add(ns)
            never_save.append(ns)
    meta_ts = _normalize_meta_ts(raw.get("meta_ts"))
    return {
        "format": VAULT_V2_FORMAT,
        "secrets": secrets_map,
        "logins": logins,
        "never_save": never_save,
        "meta_ts": meta_ts,
    }


def merge_vault_payload_v2(
    local_payload: dict[str, Any] | None,
    incoming_payload: dict[str, Any] | None,
) -> dict[str, Any]:
    """
    Merges two vault v2 payloads (`secrets`, `logins`, `never_save`, `meta_ts`):
      - `secrets`: key-level LWW with `k`/`d` tombstones (`merge_vault_env_by_timestamps`).
      - `logins`: per-id LWW with `l`/`ld` tombstones; emits a `needs_review` conflict copy
        on id collision (distinct origins or tied timestamps with differing credentials).
      - `never_save`: union with `n`/`nd` tombstone precedence.
    """
    loc = _normalize_vault_payload_for_merge(local_payload)
    inc = _normalize_vault_payload_for_merge(incoming_payload)

    merged_secrets, sec_meta = merge_vault_env_by_timestamps(
        loc["secrets"], loc["meta_ts"], inc["secrets"], inc["meta_ts"]
    )
    merged_meta = _normalize_meta_ts(sec_meta)

    loc_logins = {str(e["id"]): e for e in loc["logins"]}
    inc_logins = {str(e["id"]): e for e in inc["logins"]}
    l_l = loc["meta_ts"]["l"]
    l_ld = loc["meta_ts"]["ld"]
    r_l = inc["meta_ts"]["l"]
    r_ld = inc["meta_ts"]["ld"]

    all_login_ids = sorted(
        set(loc_logins.keys())
        | set(inc_logins.keys())
        | set(l_l.keys())
        | set(l_ld.keys())
        | set(r_l.keys())
        | set(r_ld.keys())
    )
    merged_logins: list[dict[str, Any]] = []
    conflicts = 0

    def _merge_login_pair(primary_e: dict[str, Any], secondary_e: dict[str, Any]) -> dict[str, Any]:
        merged = dict(primary_e)
        merged["created_at"] = min(
            float(primary_e.get("created_at") or 0.0) or float(secondary_e.get("created_at") or 0.0),
            float(secondary_e.get("created_at") or 0.0) or float(primary_e.get("created_at") or 0.0),
        )
        merged["last_used_at"] = max(
            float(primary_e.get("last_used_at") or 0.0),
            float(secondary_e.get("last_used_at") or 0.0),
        )
        merged["times_used"] = max(
            int(primary_e.get("times_used") or 0),
            int(secondary_e.get("times_used") or 0),
        )
        comb_hist = list(primary_e.get("history") or []) + list(secondary_e.get("history") or [])
        if secondary_e.get("password") and secondary_e.get("password") != primary_e.get("password"):
            comb_hist.append(
                {
                    "password": str(secondary_e["password"]),
                    "changed_at": float(secondary_e.get("updated_at") or time.time()),
                }
            )
        merged["history"] = _normalize_login_history(comb_hist)
        return merged

    def _origin_hosts(e: dict[str, Any]) -> set[str]:
        out: set[str] = set()
        for o in e.get("origins") or []:
            _, h, _ = _parse_origin_parts(str(o))
            if h:
                out.add(_strip_www(h))
        return out

    for lid in all_login_ids:
        in_loc = lid in loc_logins
        in_inc = lid in inc_logins
        loc_live_ts = max(float(l_l.get(lid) or 0.0), float((loc_logins.get(lid) or {}).get("updated_at") or 0.0)) if in_loc else -1.0
        loc_del_ts = float(l_ld.get(lid) or 0.0)
        inc_live_ts = max(float(r_l.get(lid) or 0.0), float((inc_logins.get(lid) or {}).get("updated_at") or 0.0)) if in_inc else -1.0
        inc_del_ts = float(r_ld.get(lid) or 0.0)

        if in_loc and loc_del_ts > loc_live_ts:
            loc_del_ts = 0.0
        if in_inc and inc_del_ts > inc_live_ts:
            inc_del_ts = 0.0

        loc_event_ts = loc_live_ts if in_loc else loc_del_ts
        inc_event_ts = inc_live_ts if in_inc else inc_del_ts
        loc_present = in_loc or loc_del_ts > 0.0
        inc_present = in_inc or inc_del_ts > 0.0

        if in_loc and in_inc:
            loc_e = loc_logins[lid]
            inc_e = inc_logins[lid]
            loc_hosts = _origin_hosts(loc_e)
            inc_hosts = _origin_hosts(inc_e)
            diff_creds = (
                loc_e.get("username") != inc_e.get("username")
                or loc_e.get("password") != inc_e.get("password")
                or set(loc_e.get("origins") or []) != set(inc_e.get("origins") or [])
            )
            disjoint_sites = bool(loc_hosts and inc_hosts and loc_hosts.isdisjoint(inc_hosts))
            tied_ts = abs(loc_live_ts - inc_live_ts) <= 1e-6

            if diff_creds and (disjoint_sites or tied_ts):
                # Keep newer (or local on tie) under `lid` and emit conflict copy with needs_review
                keep_loc = loc_live_ts >= inc_live_ts
                winner = dict(loc_e if keep_loc else inc_e)
                loser = dict(inc_e if keep_loc else loc_e)
                win_ts = loc_live_ts if keep_loc else inc_live_ts
                merged_logins.append(winner)
                merged_meta["l"][lid] = float(win_ts)
                conflict_id = str(uuid.uuid4())
                loser["id"] = conflict_id
                if not str(loser.get("title") or "").endswith("(conflict)"):
                    loser["title"] = f"{loser.get('title') or 'Login'} (conflict)"
                loser["needs_review"] = True
                merged_logins.append(loser)
                merged_meta["l"][conflict_id] = float(inc_live_ts if keep_loc else loc_live_ts)
                conflicts += 1
                continue

            if inc_live_ts > loc_live_ts:
                winner = _merge_login_pair(inc_e, loc_e)
                win_ts = inc_live_ts
            else:
                winner = _merge_login_pair(loc_e, inc_e)
                win_ts = loc_live_ts
            merged_logins.append(winner)
            if win_ts > 0.0:
                merged_meta["l"][lid] = float(win_ts)
            continue

        if loc_present and (not inc_present or loc_event_ts >= inc_event_ts):
            win_is_live = in_loc
            win_entry = loc_logins.get(lid)
            win_ts = loc_event_ts
        elif inc_present and (not loc_present or inc_event_ts > loc_event_ts):
            win_is_live = in_inc
            win_entry = inc_logins.get(lid)
            win_ts = inc_event_ts
        else:
            win_is_live = False
            win_entry = None
            win_ts = max(loc_del_ts, inc_del_ts)

        if win_is_live and win_entry is not None:
            merged_logins.append(dict(win_entry))
            if win_ts > 0.0:
                merged_meta["l"][lid] = float(win_ts)
        elif win_ts > 0.0:
            merged_meta["ld"][lid] = float(win_ts)

    # Merge never_save with n / nd tombstones
    l_n = loc["meta_ts"]["n"]
    l_nd = dict(loc["meta_ts"].get("nd") or {})
    r_n = inc["meta_ts"]["n"]
    r_nd = dict(inc["meta_ts"].get("nd") or {})
    all_ns = sorted(
        set(loc["never_save"]) | set(inc["never_save"]) | set(l_n.keys()) | set(l_nd.keys()) | set(r_n.keys()) | set(r_nd.keys())
    )
    merged_ns: list[str] = []
    for host in all_ns:
        in_l = host in loc["never_save"]
        in_r = host in inc["never_save"]
        lt = float(l_n.get(host) or 0.0) if in_l else float(l_nd.get(host) or 0.0)
        rt = float(r_n.get(host) or 0.0) if in_r else float(r_nd.get(host) or 0.0)
        if in_l and not in_r:
            if float(r_nd.get(host) or 0.0) > lt:
                merged_meta.setdefault("nd", {})[host] = float(r_nd[host])
            else:
                merged_ns.append(host)
                if lt > 0.0:
                    merged_meta["n"][host] = lt
        elif in_r and not in_l:
            if float(l_nd.get(host) or 0.0) > rt:
                merged_meta.setdefault("nd", {})[host] = float(l_nd[host])
            else:
                merged_ns.append(host)
                if rt > 0.0:
                    merged_meta["n"][host] = rt
        elif in_l and in_r:
            merged_ns.append(host)
            mt = max(lt, rt)
            if mt > 0.0:
                merged_meta["n"][host] = mt
        else:
            dt = max(float(l_nd.get(host) or 0.0), float(r_nd.get(host) or 0.0))
            if dt > 0.0:
                merged_meta.setdefault("nd", {})[host] = dt

    return {
        "format": VAULT_V2_FORMAT,
        "secrets": merged_secrets,
        "logins": merged_logins,
        "never_save": merged_ns,
        "meta_ts": merged_meta,
        "conflicts": conflicts,
    }


def _secure_zero_and_unlink(path: Path) -> None:
    if not path.exists() or not path.is_file():
        return
    try:
        size = path.stat().st_size
        with open(path, "r+b") as f:
            f.write(b"\x00" * max(size, 64))
            f.flush()
            os.fsync(f.fileno())
    except Exception:
        pass
    try:
        path.unlink()
    except Exception:
        pass


AUTOLOCK_ALLOWED_MINUTES = (0, 5, 15, 30, 60)
DEFAULT_SECURITY_SETTINGS: dict[str, Any] = {
    "autolock_minutes": 30,
    "lock_on_sleep": True,
    "keep_unlocked_media": True,
}
ALLOWED_LOCK_REASONS = (
    "manual",
    "inactivity",
    "sleep",
    "screen_lock",
    "startup",
    "backstop",
    "profile_switch",
)


class ProfilePasswordManager:
    """
    Manages user profiles (Name + 6-digit PIN) and encrypted `vault.enc` credential files.
    """

    def __init__(self, base_dir: Path, vault_autolock_minutes: float = 30.0):
        self.base_dir = base_dir
        self.profiles_dir = self.base_dir / "profiles"
        self.registry_file = self.profiles_dir / "registry.json"
        self.legacy_registry_file = self.profiles_dir / "profiles.json"
        self._lifecycle_lock = threading.RLock()
        self.lock = threading.RLock()

        raw_mins = float(vault_autolock_minutes)
        self._autolock_override_minutes: float | None = raw_mins if raw_mins != 30.0 else None
        self._security_settings: dict[str, Any] = dict(DEFAULT_SECURITY_SETTINGS)
        self.active_profile_id: str | None = None
        self.unlocked: bool = False
        self._unlock_in_progress: bool = False
        self._active_pin: str | None = None
        self._unlocked_env_cache: dict[str, str] = {}
        self._unlocked_logins_cache: list[dict[str, Any]] = []
        self._unlocked_never_save_cache: list[str] = []
        self._unlocked_meta_ts_cache: dict[str, dict[str, float]] = _empty_vault_meta_ts()
        self._device_key_accounts: dict[str, str] = {}
        self._reauth_valid_until: float = 0.0
        self._pending_lock = threading.RLock()
        self._pending_items: list[dict[str, Any]] = []
        self._locked_pending_slot: dict[str, Any] | None = None
        self._import_manager: Any = None
        self._last_activity_ts: float = 0.0
        self.lock_reason: str | None = None
        self.locked_at: int | None = None
        self.on_profile_change: Any = None
        self.on_progress: Any = None

        self._ensure_layout()
        reg_init = self._load_registry()
        self._security_settings = self._normalize_security_settings(reg_init.get("security"))

        # v0.23: one-time cleanup of legacy quick-unlock secrets (PIN copy + cached vault DEK) from older builds.
        try:
            self._purge_all_legacy_quick_unlock_secrets()
        except Exception:
            pass

    def _emit_progress(self, step: str, status: str, detail: str | None = None) -> None:
        cb = getattr(self, "on_progress", None)
        if callable(cb):
            try:
                cb(step, status, detail)
            except Exception:
                pass

    def _notify_profile_change(self) -> None:
        cb = getattr(self, "on_profile_change", None)
        if callable(cb):
            try:
                cb()
            except Exception:
                pass

    # ── OS Keychain Device Key Management ────────────────────────────────
    def _get_device_key_account(self, profile_id: str) -> str:
        with self.lock:
            cached = self._device_key_accounts.get(profile_id)
            if cached:
                return cached
            reg = self._load_registry()
            for p in reg.get("profiles", []):
                if p.get("id") == profile_id:
                    acct = str(p.get("device_key_account") or "").strip()
                    if acct:
                        self._device_key_accounts[profile_id] = acct
                        return acct
                    break
        return profile_id

    def _get_device_key(self, profile_id: str, create_if_missing: bool = False) -> bytes | None:
        kr = _active_keyring()
        acct = self._get_device_key_account(profile_id)
        try:
            raw_b64 = kr.get_password(KEYRING_SERVICE, acct)
            if raw_b64:
                dk = base64.b64decode(raw_b64)
                if len(dk) == 32:
                    return dk
        except Exception:
            pass
        if not create_if_missing:
            return None
        dk = os.urandom(32)
        dk_b64 = base64.b64encode(dk).decode("ascii")
        try:
            kr.set_password(KEYRING_SERVICE, acct, dk_b64)
            self._device_key_accounts[profile_id] = acct
            return dk
        except Exception as exc:
            msg = f"{type(exc).__name__}: {exc}".lower()
            # macOS Keychain raises -25244 (errSecInvalidOwnerEdit) when an adhoc/different
            # binary signature writes to a slug created by another executable.
            if "-25244" in msg or "owner" in msg or "passwordseterror" in msg:
                alt_acct = f"{profile_id}:{secrets.token_hex(6)}"
                kr.set_password(KEYRING_SERVICE, alt_acct, dk_b64)
                self._device_key_accounts[profile_id] = alt_acct
                with self.lock:
                    reg = self._load_registry()
                    changed = False
                    for p in reg.get("profiles", []):
                        if p.get("id") == profile_id and p.get("device_key_account") != alt_acct:
                            p["device_key_account"] = alt_acct
                            changed = True
                    if changed:
                        self._save_registry(reg)
                return dk
            raise

    def _delete_device_key(self, profile_id: str) -> None:
        kr = _active_keyring()
        acct = self._get_device_key_account(profile_id)
        self._device_key_accounts.pop(profile_id, None)
        for target_acct in dict.fromkeys((acct, profile_id)):
            for suffix in ("", ":touchid_pin", ":vault_key_v1", _LOCKOUT_SHADOW_SUFFIX):
                try:
                    kr.delete_password(KEYRING_SERVICE, f"{target_acct}{suffix}")
                except Exception:
                    pass

    def _read_lockout_shadow(self, profile_id: str) -> str:
        kr = _active_keyring()
        acct = self._get_device_key_account(profile_id)
        for target_acct in dict.fromkeys((acct, profile_id)):
            try:
                val = kr.get_password(KEYRING_SERVICE, f"{target_acct}{_LOCKOUT_SHADOW_SUFFIX}")
                if val:
                    return str(val).strip()
            except Exception:
                pass
        return ""

    def _write_lockout_shadow(self, profile_id: str, mac: str) -> None:
        kr = _active_keyring()
        acct = self._get_device_key_account(profile_id)
        try:
            kr.set_password(KEYRING_SERVICE, f"{acct}{_LOCKOUT_SHADOW_SUFFIX}", mac)
        except Exception:
            pass

    def _sync_lockout_state(
        self,
        target: dict[str, Any],
        profile_id: str,
        failed_attempts: int,
        lockout_until: float,
    ) -> None:
        fails = max(0, int(failed_attempts))
        until = round(float(lockout_until or 0.0), 6)
        target["failed_attempts"] = fails
        target["lockout_until"] = until
        dk = self._get_device_key(profile_id, create_if_missing=False)
        if dk:
            mac = _compute_lockout_hmac(dk, profile_id, fails, until)
            target["lockout_hmac"] = mac
            self._write_lockout_shadow(profile_id, mac)

    def _verify_lockout_state(self, target: dict[str, Any], profile_id: str) -> tuple[int, bool]:
        """
        Verifies device-key HMAC over `(failed_attempts, lockout_until)` and checks the OS keyring shadow
        so offline registry.json edits or deletions fail closed as locked.
        Returns `(retry_after_seconds, integrity_failed)`.
        """
        now_ts = time.time()
        try:
            fails = int(target.get("failed_attempts") or 0)
            until = float(target.get("lockout_until") or 0.0)
        except Exception:
            return 3600, True
        mac = str(target.get("lockout_hmac") or "").strip()
        dk = self._get_device_key(profile_id, create_if_missing=False)
        if dk:
            expected = _compute_lockout_hmac(dk, profile_id, fails, until)
            shadow = self._read_lockout_shadow(profile_id)
            if mac:
                if not hmac.compare_digest(mac, expected):
                    return 3600, True
                if shadow and not hmac.compare_digest(mac, shadow):
                    return 3600, True
            elif shadow:
                return 3600, True
            else:
                vault_path = self.get_profile_vault_path(profile_id)
                if vault_path and vault_path.exists():
                    return 3600, True
        if until > now_ts:
            return max(1, int(round(until - now_ts))), False
        return 0, False

    # v0.23 device unlock: the sidecar no longer holds ANY secret that opens a profile without the PIN.
    # Quick unlock moved to the Rust host (`src-tauri/src/device_auth.rs`), which releases the PIN only after a
    # real Touch ID / Windows Hello prompt. Legacy keyring entries written through 0.5.6 are purged here.
    _LEGACY_QUICK_UNLOCK_SUFFIXES: tuple[str, ...] = (":touchid_pin", ":vault_key_v1")

    def _purge_legacy_quick_unlock_secrets(self, profile_id: str) -> int:
        """Deletes legacy `<acct>:touchid_pin` / `<acct>:vault_key_v1` keyring entries. Returns how many were found."""
        kr = _active_keyring()
        removed = 0
        try:
            acct = self._get_device_key_account(profile_id)
        except Exception:
            acct = profile_id
        for target_acct in dict.fromkeys((acct, profile_id)):
            for suffix in self._LEGACY_QUICK_UNLOCK_SUFFIXES:
                name = f"{target_acct}{suffix}"
                try:
                    if kr.get_password(KEYRING_SERVICE, name) is not None:
                        kr.delete_password(KEYRING_SERVICE, name)
                        removed += 1
                except Exception:
                    pass
        return removed

    def _purge_all_legacy_quick_unlock_secrets(self) -> int:
        try:
            reg = self._load_registry()
        except Exception:
            return 0
        total = 0
        for prof in reg.get("profiles", []) or []:
            pid = str(prof.get("id") or "").strip()
            if pid:
                total += self._purge_legacy_quick_unlock_secrets(pid)
        return total

    def _save_touchid_pin(self, profile_id: str, pin: str) -> None:
        """Deprecated (v0.23): never stores the PIN; purges any legacy copy instead."""
        self._purge_legacy_quick_unlock_secrets(profile_id)

    def _save_cached_vault_key(self, profile_id: str, kdf_sig: str, vault_key: bytes) -> None:
        """Deprecated (v0.23): never caches the vault DEK (it bypassed the PIN); purges any legacy copy instead."""
        self._purge_legacy_quick_unlock_secrets(profile_id)

    def _ensure_registry_uuids(self, reg: dict[str, Any]) -> bool:
        changed = False
        for p in reg.get("profiles", []):
            if not isinstance(p, dict):
                continue
            raw_uid = str(p.get("uuid") or "").strip()
            if not raw_uid:
                p["uuid"] = str(uuid.uuid4())
                changed = True
            if not str(p.get("updated_at") or "").strip():
                p["updated_at"] = str(p.get("last_active_at") or p.get("created_at") or _utc_iso())
                changed = True
        return changed

    def _ensure_layout(self) -> None:
        with self.lock:
            self.profiles_dir.mkdir(parents=True, exist_ok=True)
            if not self.registry_file.exists():
                if self.legacy_registry_file.exists():
                    try:
                        data = json.loads(self.legacy_registry_file.read_text(encoding="utf-8"))
                        self._ensure_registry_uuids(data)
                        self._save_registry(data)
                        return
                    except Exception:
                        pass
                self._save_registry(
                    {"profiles": [], "last_profile_id": None, "security": dict(DEFAULT_SECURITY_SETTINGS)}
                )
            else:
                data = self._load_registry()
                changed = self._ensure_registry_uuids(data)
                norm_sec = self._normalize_security_settings(data.get("security"))
                if data.get("security") != norm_sec:
                    data["security"] = norm_sec
                    changed = True
                for p in data.get("profiles", []) or []:
                    pid = str(p.get("id") or "").strip()
                    if not pid:
                        continue
                    vpath = self.get_profile_vault_path(pid)
                    if vpath and vpath.is_file() and ("pin_hash" in p or "salt" in p):
                        p.pop("pin_hash", None)
                        p.pop("salt", None)
                        changed = True
                    if not str(p.get("lockout_hmac") or "").strip() and not self._read_lockout_shadow(pid):
                        dk = self._get_device_key(pid, create_if_missing=False)
                        if dk:
                            self._sync_lockout_state(
                                p,
                                pid,
                                int(p.get("failed_attempts") or 0),
                                float(p.get("lockout_until") or 0.0),
                            )
                            changed = True
                if changed:
                    self._save_registry(data)

    def _load_registry(self) -> dict[str, Any]:
        target_file = self.registry_file if self.registry_file.exists() else self.legacy_registry_file
        if not target_file.exists():
            return {"profiles": [], "last_profile_id": None}
        try:
            data = json.loads(target_file.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return {"profiles": [], "last_profile_id": None}
            if "profiles" not in data or not isinstance(data["profiles"], list):
                data["profiles"] = []
            return data
        except Exception:
            return {"profiles": [], "last_profile_id": None}

    def _save_registry(self, data: dict[str, Any]) -> None:
        self.profiles_dir.mkdir(parents=True, exist_ok=True)
        serialized = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
        atomic_write_text(self.registry_file, serialized)
        # Keep legacy filename in sync if external tools inspect it
        try:
            atomic_write_text(self.legacy_registry_file, serialized)
        except Exception:
            pass

    @staticmethod
    def _normalize_security_settings(raw: Any) -> dict[str, Any]:
        src = raw if isinstance(raw, dict) else {}
        raw_mins = src.get("autolock_minutes", DEFAULT_SECURITY_SETTINGS["autolock_minutes"])
        mins = 30
        if not isinstance(raw_mins, bool):
            try:
                cand = int(raw_mins)
                if cand in AUTOLOCK_ALLOWED_MINUTES:
                    mins = cand
            except (TypeError, ValueError):
                pass
        return {
            "autolock_minutes": mins,
            "lock_on_sleep": bool(src.get("lock_on_sleep", True)),
            "keep_unlocked_media": bool(src.get("keep_unlocked_media", True)),
        }

    @property
    def vault_autolock_minutes(self) -> float:
        if self._autolock_override_minutes is not None:
            return self._autolock_override_minutes
        return float(self._security_settings.get("autolock_minutes", 30))

    @vault_autolock_minutes.setter
    def vault_autolock_minutes(self, value: float) -> None:
        self._autolock_override_minutes = float(value)

    def get_autolock_settings(self) -> dict[str, Any]:
        with self.lock:
            reg = self._load_registry()
            self._security_settings = self._normalize_security_settings(reg.get("security"))
            mins = int(self._security_settings["autolock_minutes"])
            return {
                "autolock_minutes": mins,
                "backstop_minutes": 0 if mins <= 0 else mins + 5,
                "lock_on_sleep": bool(self._security_settings["lock_on_sleep"]),
                "keep_unlocked_media": bool(self._security_settings["keep_unlocked_media"]),
            }

    def update_autolock_settings(
        self,
        *,
        autolock_minutes: Any = None,
        lock_on_sleep: Any = None,
        keep_unlocked_media: Any = None,
    ) -> dict[str, Any]:
        did_lock = False
        with self.lock:
            reg = self._load_registry()
            sec = self._normalize_security_settings(reg.get("security"))
            if autolock_minutes is not None:
                if isinstance(autolock_minutes, bool):
                    raise ValueError("autolock_minutes must be one of 0, 5, 15, 30, 60.")
                try:
                    cand = int(autolock_minutes)
                except (TypeError, ValueError) as exc:
                    raise ValueError("autolock_minutes must be one of 0, 5, 15, 30, 60.") from exc
                if cand not in AUTOLOCK_ALLOWED_MINUTES:
                    raise ValueError("autolock_minutes must be one of 0, 5, 15, 30, 60.")
                sec["autolock_minutes"] = cand
            if lock_on_sleep is not None:
                sec["lock_on_sleep"] = bool(lock_on_sleep)
            if keep_unlocked_media is not None:
                sec["keep_unlocked_media"] = bool(keep_unlocked_media)
            reg["security"] = sec
            self._security_settings = sec
            self._autolock_override_minutes = None
            self._save_registry(reg)
            did_lock = self._check_autolock_locked()
            res = {
                "autolock_minutes": int(sec["autolock_minutes"]),
                "backstop_minutes": 0 if int(sec["autolock_minutes"]) <= 0 else int(sec["autolock_minutes"]) + 5,
                "lock_on_sleep": bool(sec["lock_on_sleep"]),
                "keep_unlocked_media": bool(sec["keep_unlocked_media"]),
            }
        if did_lock:
            self._notify_profile_change()
        return res

    def _check_autolock_locked(self) -> bool:
        if not self.unlocked or not self.active_profile_id:
            return False
        if self._autolock_override_minutes is not None:
            if self._autolock_override_minutes <= 0:
                return False
            threshold_secs = self._autolock_override_minutes * 60.0
        else:
            base_mins = int(self._security_settings.get("autolock_minutes", 30))
            if base_mins <= 0:
                return False
            threshold_secs = (base_mins + 5.0) * 60.0
        elapsed = time.time() - self._last_activity_ts
        if elapsed >= threshold_secs:
            self.unlocked = False
            self.active_profile_id = None
            self._active_pin = None
            self.lock_reason = "backstop"
            self.locked_at = int(time.time() * 1000)
            self._unlocked_env_cache.clear()
            self._unlocked_logins_cache.clear()
            self._unlocked_never_save_cache.clear()
            self._unlocked_meta_ts_cache = _empty_vault_meta_ts()
            self._reauth_valid_until = 0.0
            with self._pending_lock:
                self._pending_items.clear()
            if self._import_manager is not None:
                self._import_manager.clear_all()
            self._last_activity_ts = 0.0
            return True
        return False

    def _check_autolock(self) -> None:
        did_lock = False
        with self.lock:
            did_lock = self._check_autolock_locked()
        if did_lock:
            self._notify_profile_change()

    def touch_activity(self) -> None:
        did_lock = False
        with self.lock:
            did_lock = self._check_autolock_locked()
            if not did_lock and self.unlocked:
                self._last_activity_ts = time.time()
        if did_lock:
            self._notify_profile_change()

    def get_profile_dir(self, profile_id: str) -> Path:
        p = self.profiles_dir / profile_id
        p.mkdir(parents=True, exist_ok=True)
        return p

    def get_profile_brain_dir(self, profile_id: str | None = None) -> Path:
        self._check_autolock()
        pid = profile_id or (self.active_profile_id if self.unlocked else None)
        if not pid:
            return self.base_dir / "_locked_brain"
        d = self.get_profile_dir(pid) / "brain"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def get_profile_store_path(self, profile_id: str | None = None) -> Path:
        self._check_autolock()
        pid = profile_id or (self.active_profile_id if self.unlocked else None)
        if not pid:
            return Path(":memory:")
        return self.get_profile_dir(pid) / "planck_store.sqlite"

    def get_profile_mail_db_path(self, profile_id: str | None = None) -> Path:
        self._check_autolock()
        pid = profile_id or (self.active_profile_id if self.unlocked else None)
        if not pid:
            return self.base_dir / "mail.sqlite"
        return self.get_profile_dir(pid) / "mail.sqlite"

    def get_profile_drives_db_path(self, profile_id: str | None = None) -> Path:
        self._check_autolock()
        pid = profile_id or (self.active_profile_id if self.unlocked else None)
        if not pid:
            return Path(":memory:")
        return self.get_profile_dir(pid) / "drives.sqlite"

    def get_unlocked_credentials_map(self) -> dict[str, str]:
        with self.lock:
            self._check_autolock()
            if not self.unlocked or not self._unlocked_env_cache:
                return {}
            return dict(self._unlocked_env_cache)

    def get_profile_vault_path(self, profile_id: str | None = None) -> Path | None:
        pid = profile_id or self.active_profile_id
        if not pid:
            return None
        return self.get_profile_dir(pid) / "vault.enc"

    def get_legacy_env_path(self, profile_id: str | None = None) -> Path | None:
        pid = profile_id or self.active_profile_id
        if not pid:
            return None
        return self.get_profile_dir(pid) / ".env"

    def _avatar_public_fields(self, entry: dict[str, Any], pid: str, is_active: bool) -> dict[str, Any]:
        """v0.43: `has_avatar` / `avatar_version` only when the picture may be shown (lock-screen option on, or active)."""
        meta = entry.get("avatar") if isinstance(entry.get("avatar"), dict) else {}
        show = bool(meta.get("show_on_lock_screen", True))
        version = str(meta.get("version") or "")
        visible = bool(version) and (show or is_active)
        if visible and (not pid or not (self.profiles_dir / pid / AVATAR_FILENAMES[256]).is_file()):
            visible = False
        return {
            "has_avatar": visible,
            "avatar_version": version if visible else None,
            "avatar_on_lock_screen": show,
        }

    def has_profile(self, profile_id: str) -> bool:
        clean = str(profile_id or "").strip()
        if not clean:
            return False
        with self.lock:
            return any(str(p.get("id") or "") == clean for p in self._load_registry().get("profiles", []))

    def get_profile_avatar_meta(self, profile_id: str) -> dict[str, Any] | None:
        """v0.43: the registry `avatar` dict (`version`, `updated_at`, `show_on_lock_screen`, `settings_updated_at`)."""
        clean = str(profile_id or "").strip()
        with self.lock:
            for p in self._load_registry().get("profiles", []):
                if str(p.get("id") or "") == clean:
                    meta = p.get("avatar")
                    return dict(meta) if isinstance(meta, dict) else None
        return None

    def update_profile_avatar_meta(self, profile_id: str, updates: dict[str, Any]) -> dict[str, Any]:
        """v0.43: merges `updates` into the registry `avatar` dict and saves the registry. Returns the new dict."""
        clean = str(profile_id or "").strip()
        allowed = {"version", "updated_at", "show_on_lock_screen", "settings_updated_at"}
        with self.lock:
            reg = self._load_registry()
            target = next((p for p in reg.get("profiles", []) if str(p.get("id") or "") == clean), None)
            if target is None:
                raise ValueError("Profile not found.")
            meta = dict(target.get("avatar")) if isinstance(target.get("avatar"), dict) else {}
            for key, val in (updates or {}).items():
                if key in allowed:
                    meta[key] = val
            meta.setdefault("show_on_lock_screen", True)
            target["avatar"] = meta
            self._save_registry(reg)
            return dict(meta)

    def list_profiles(self) -> dict[str, Any]:
        did_lock = False
        with self.lock:
            did_lock = self._check_autolock_locked()
            reg = self._load_registry()
            if self._ensure_registry_uuids(reg):
                self._save_registry(reg)
            profiles_public = []
            active_profile = None
            now_ts = time.time()
            for p in reg.get("profiles", []):
                pid = str(p.get("id") or "")
                is_act = bool(pid == self.active_profile_id and self.unlocked)
                cred_count = int(p.get("credential_services_count") or 0)
                if is_act:
                    cred_count = len(self._group_credentials(self._unlocked_env_cache))
                lockout_until = float(p.get("lockout_until") or 0.0)
                retry_after, _tampered = self._verify_lockout_state(p, pid)
                if lockout_until > now_ts:
                    retry_after = max(retry_after, int(round(lockout_until - now_ts)))
                item = {
                    "id": pid,
                    "uuid": str(p.get("uuid") or ""),
                    "name": p.get("name"),
                    "created_at": p.get("created_at"),
                    "updated_at": str(p.get("updated_at") or p.get("last_active_at") or p.get("created_at") or ""),
                    "last_active_at": p.get("last_active_at"),
                    "credential_services_count": cred_count,
                    "is_active": is_act,
                    "failed_attempts": int(p.get("failed_attempts") or 0),
                    "retry_after_seconds": retry_after,
                    **self._avatar_public_fields(p, pid, is_act),
                }
                profiles_public.append(item)
                if is_act:
                    active_profile = item

            res = {
                "profiles": profiles_public,
                "active_profile_id": self.active_profile_id if self.unlocked else None,
                "unlocked": self.unlocked,
                "unlocking": bool(self._unlock_in_progress),
                "active_profile": active_profile,
                "lock_reason": None if self.unlocked else self.lock_reason,
                "locked_at": None if self.unlocked else self.locked_at,
            }
        if did_lock:
            self._notify_profile_change()
        return res

    def create_profile(self, name: str, pin: str) -> dict[str, Any]:
        clean_name = (name or "").strip()
        clean_pin = (pin or "").strip()
        if not clean_name:
            raise ValueError("Profile name is required.")
        if not PIN_REGEX.match(clean_pin):
            raise ValueError("PIN must be exactly 6 digits (000000-999999).")

        with self._lifecycle_lock:
            prev_prog = self._unlock_in_progress
            self._unlock_in_progress = True
            self._emit_progress("vault", "running", "creating_vault")
            try:
                with self.lock:
                    reg = self._load_registry()
                    existing_ids = {p.get("id") for p in reg.get("profiles", [])}
                    prof_uuid = str(uuid.uuid4())
                    while prof_uuid in existing_ids:
                        prof_uuid = str(uuid.uuid4())
                    pid = prof_uuid

                    now = _utc_iso()
                    pdir = self.get_profile_dir(pid)
                    (pdir / "brain").mkdir(parents=True, exist_ok=True)

                    device_key = self._get_device_key(pid, create_if_missing=True)
                    assert device_key is not None

                    starter_payload = {
                        "format": VAULT_V2_FORMAT,
                        "secrets": {},
                        "logins": [],
                        "never_save": [],
                        "meta_ts": _empty_vault_meta_ts(),
                    }
                    starter_text = json.dumps(starter_payload, separators=(",", ":"), ensure_ascii=False)
                    envelope, vault_key = encrypt_vault_payload_with_key(starter_text, clean_pin, device_key)
                    vault_path = pdir / "vault.enc"
                    atomic_write_text(vault_path, json.dumps(envelope, indent=2) + "\n")

                    # Notice: No pin_hash stored! PIN verification is "does vault.enc decrypt".
                    profile_entry = {
                        "id": pid,
                        "uuid": prof_uuid,
                        "name": clean_name,
                        "created_at": now,
                        "updated_at": now,
                        "last_active_at": now,
                        "credential_services_count": 0,
                        "failed_attempts": 0,
                        "lockout_until": 0.0,
                    }
                    self._sync_lockout_state(profile_entry, pid, 0, 0.0)
                    dk_acct = self._device_key_accounts.get(pid)
                    if dk_acct and dk_acct != pid:
                        profile_entry["device_key_account"] = dk_acct
                    reg["profiles"].append(profile_entry)
                    reg["last_profile_id"] = pid
                    self._save_registry(reg)

                    self.active_profile_id = pid
                    self.unlocked = True
                    self._active_pin = clean_pin
                    self._unlocked_env_cache = {}
                    self._unlocked_logins_cache = []
                    self._unlocked_never_save_cache = []
                    self._unlocked_meta_ts_cache = _empty_vault_meta_ts()
                    self._last_activity_ts = time.time()
                    self._save_touchid_pin(pid, clean_pin)
                    self._save_cached_vault_key(pid, vault_kdf_signature(envelope), vault_key)
                    res = self.list_profiles()
                self._emit_progress("vault", "done", None)
                self._notify_profile_change()
                res["unlocking"] = False
                return res
            finally:
                self._unlock_in_progress = prev_prog

    def _record_failed_pin(self, reg: dict[str, Any], target: dict[str, Any]) -> None:
        pid = str(target.get("id") or "").strip()
        fails = int(target.get("failed_attempts") or 0) + 1
        until = float(target.get("lockout_until") or 0.0)
        if fails >= 5:
            # 5th wrong PIN -> 30s, 6th -> 60s, 7th -> 120s, capped at 3600s (1 hour)
            wait_sec = min(3600, 30 * (2 ** (fails - 5)))
            until = time.time() + wait_sec
        self._sync_lockout_state(target, pid, fails, until)
        self._save_registry(reg)

    def _collect_v1_migration_exclusions(self, profile_id: str | None) -> tuple[set[str], set[str]]:
        """Reads active profile's mail.sqlite and planck_store.sqlite to keep non-web credentials in `secrets`."""
        mail_prefixes: set[str] = set()
        api_prefixes: set[str] = set(_API_ONLY_PROVIDER_PREFIXES)
        if profile_id:
            pdir = self.get_profile_dir(profile_id)
            mail_db = pdir / "mail.sqlite"
            if mail_db.is_file():
                try:
                    conn = sqlite3.connect(str(mail_db), timeout=2.0)
                    try:
                        rows = conn.execute("SELECT vault_prefix FROM accounts").fetchall()
                        for r in rows:
                            pfx = str(r[0] or "").strip().upper()
                            if pfx:
                                mail_prefixes.add(pfx)
                    finally:
                        conn.close()
                except Exception:
                    pass
            store_db = pdir / "planck_store.sqlite"
            if store_db.is_file():
                try:
                    conn = sqlite3.connect(str(store_db), timeout=2.0)
                    try:
                        rows = conn.execute(
                            "SELECT vault_service, mode FROM satz_provider_entries"
                        ).fetchall()
                        for r in rows:
                            svc = str(r[0] or "").strip().upper()
                            mode = str(r[1] or "").strip().lower()
                            if svc and mode == "search_api":
                                api_prefixes.add(svc)
                    finally:
                        conn.close()
                except Exception:
                    pass
        return mail_prefixes, api_prefixes

    def _migrate_v1_payload_to_v2(
        self,
        env_map: dict[str, str],
        meta_ts: dict[str, Any] | None = None,
        *,
        profile_id: str | None = None,
        mail_prefixes: set[str] | None = None,
        api_prefixes: set[str] | None = None,
    ) -> dict[str, Any]:
        """
        Splits legacy v1 flat KEY=VALUE map into v2 `{secrets, logins, never_save, meta_ts}`:
          - Mail `vault_prefix`, OAuth, API-only providers, and infra keys remain in `secrets`.
          - Web login groups with a password + domain move to `logins` (`LoginEntry`).
        """
        secrets_out = {str(k): str(v) for k, v in (env_map or {}).items()}
        norm_meta = _normalize_meta_ts(meta_ts)
        auto_mail, auto_api = self._collect_v1_migration_exclusions(profile_id)
        eff_mail = {p.upper() for p in (mail_prefixes if mail_prefixes is not None else auto_mail) if p}
        eff_api = {p.upper() for p in (api_prefixes if api_prefixes is not None else auto_api) if p}

        # Group keys by prefix across login & infra suffixes
        prefixes: dict[str, list[str]] = {}
        all_known_suffixes = _LOGIN_SECRET_SUFFIXES + _NON_LOGIN_INFRA_SUFFIXES
        for key in list(secrets_out.keys()):
            k_up = key.upper()
            for sfx in all_known_suffixes:
                if k_up.endswith(sfx) and len(k_up) > len(sfx):
                    pfx = k_up[: -len(sfx)]
                    prefixes.setdefault(pfx, []).append(key)
                    break

        logins_out: list[dict[str, Any]] = []
        now_ts = time.time()

        for pfx in sorted(prefixes.keys()):
            p_keys = prefixes[pfx]
            if pfx in eff_mail or pfx.startswith("MAIL_"):
                continue
            if pfx in _NON_LOGIN_OAUTH_PREFIXES or pfx.endswith("_OAUTH"):
                continue
            # Check infra / mail / OAuth / API suffixes inside group
            if any(secrets_out.get(f"{pfx}{sfx}") for sfx in ("_IMAP_HOST", "_SMTP_HOST", "_POP3_HOST", "_ACCESS_TOKEN", "_REFRESH_TOKEN", "_CLIENT_ID", "_CLIENT_SECRET")):
                continue

            pw = (
                secrets_out.get(f"{pfx}_PASSWORD")
                or secrets_out.get(f"{pfx}_PASS")
                or secrets_out.get(f"{pfx}_SECRET")
                or ""
            ).strip()
            user = (
                secrets_out.get(f"{pfx}_USERNAME")
                or secrets_out.get(f"{pfx}_USER")
                or secrets_out.get(f"{pfx}_EMAIL")
                or secrets_out.get(f"{pfx}_LOGIN")
                or ""
            ).strip()
            raw_url = (
                secrets_out.get(f"{pfx}_URL")
                or secrets_out.get(f"{pfx}_DOMAIN")
                or ""
            ).strip()
            has_api_keys = bool(secrets_out.get(f"{pfx}_API_KEY") or secrets_out.get(f"{pfx}_TOKEN") or secrets_out.get(f"{pfx}_COOKIE"))

            if pfx in eff_api and not pw:
                continue
            if not pw:
                continue

            origins: list[str] = []
            if raw_url:
                c = canonicalize_origin_entry(raw_url)
                if c:
                    origins.append(c)
            elif pfx in KNOWN_SERVICE_ALIASES:
                for alias in KNOWN_SERVICE_ALIASES[pfx][:1]:
                    c = canonicalize_origin_entry(f"https://{alias}")
                    if c:
                        origins.append(c)
            if not origins:
                continue
            # Pure API provider without explicit login credentials/url stays in secrets
            if pfx in eff_api and has_api_keys and not raw_url and not user:
                continue

            moved_keys = [
                f"{pfx}{sfx}"
                for sfx in _LOGIN_SECRET_SUFFIXES
                if f"{pfx}{sfx}" in secrets_out
            ]
            # Keep _URL in secrets too only if non-login secrets (e.g. TOKEN/API_KEY/COOKIE) remain on that prefix
            if has_api_keys and f"{pfx}_URL" in moved_keys:
                moved_keys.remove(f"{pfx}_URL")

            entry_ts = max(
                [float(norm_meta["k"].get(mk) or 0.0) for mk in moved_keys] + [0.0]
            ) or now_ts
            login_id = str(
                uuid.uuid5(
                    uuid.NAMESPACE_URL,
                    f"satz-v1-login:{pfx}:{user}:{','.join(origins)}",
                )
            )
            entry = _normalize_login_entry(
                {
                    "id": login_id,
                    "title": _friendly_title_for_v1_prefix(pfx, origins),
                    "origins": origins,
                    "username": user,
                    "password": pw,
                    "notes": "",
                    "created_at": entry_ts,
                    "updated_at": entry_ts,
                    "last_used_at": 0.0,
                    "times_used": 0,
                    "history": [],
                },
                now=entry_ts,
            )
            logins_out.append(entry)
            norm_meta["l"][login_id] = float(entry_ts)
            for mk in moved_keys:
                secrets_out.pop(mk, None)
                norm_meta["k"].pop(mk, None)

        return {
            "format": VAULT_V2_FORMAT,
            "is_v1": False,
            "secrets": secrets_out,
            "logins": logins_out,
            "never_save": [],
            "meta_ts": norm_meta,
        }

    def _parse_vault_payload(self, raw_text: str) -> dict[str, Any]:
        trimmed = (raw_text or "").lstrip()
        if trimmed.startswith("{"):
            try:
                obj = json.loads(trimmed)
                if isinstance(obj, dict) and obj.get("format") == VAULT_V2_FORMAT:
                    secrets_raw = obj.get("secrets") if isinstance(obj.get("secrets"), dict) else {}
                    secrets_map = {str(k): str(v) for k, v in secrets_raw.items()}
                    logins = [
                        _normalize_login_entry(item)
                        for item in (obj.get("logins") or [])
                        if isinstance(item, dict)
                    ]
                    never_save: list[str] = []
                    seen_ns: set[str] = set()
                    for ns_raw in obj.get("never_save") or []:
                        ns = _normalize_never_save_host(str(ns_raw or ""))
                        if ns and ns not in seen_ns:
                            seen_ns.add(ns)
                            never_save.append(ns)
                    return {
                        "format": VAULT_V2_FORMAT,
                        "is_v1": False,
                        "secrets": secrets_map,
                        "logins": logins,
                        "never_save": never_save,
                        "meta_ts": _normalize_meta_ts(obj.get("meta_ts")),
                    }
            except Exception:
                pass
        env_map, meta_ts = self._parse_env_with_meta(raw_text)
        return {
            "format": "satz-vault/1",
            "is_v1": True,
            "secrets": env_map,
            "logins": [],
            "never_save": [],
            "meta_ts": _normalize_meta_ts(meta_ts),
        }

    def _serialize_vault_v2(
        self,
        secrets_map: dict[str, str],
        logins: list[dict[str, Any]],
        never_save: list[str],
        meta_ts: dict[str, Any] | None = None,
    ) -> str:
        norm_logins = [_normalize_login_entry(e) for e in logins if isinstance(e, dict)]
        norm_ns: list[str] = []
        seen_ns: set[str] = set()
        for ns_raw in never_save:
            ns = _normalize_never_save_host(str(ns_raw or ""))
            if ns and ns not in seen_ns:
                seen_ns.add(ns)
                norm_ns.append(ns)
        payload = {
            "format": VAULT_V2_FORMAT,
            "secrets": {str(k): str(v) for k, v in sorted((secrets_map or {}).items())},
            "logins": norm_logins,
            "never_save": sorted(norm_ns),
            "meta_ts": _normalize_meta_ts(meta_ts),
        }
        return json.dumps(payload, separators=(",", ":"), ensure_ascii=False)

    def _decrypt_profile_vault_v2(
        self,
        reg: dict[str, Any],
        target: dict[str, Any],
        profile_id: str,
        clean_pin: str,
        *,
        record_failure: bool = True,
        migrate_and_backup: bool = False,
    ) -> tuple[dict[str, Any], str | None, bytes | None]:
        """
        Verifies lockout, then decrypts `vault.enc` (or migrates a legacy v0.3 `.env`).
        When `migrate_and_backup=True` and an existing `vault.enc` uses v1 plaintext, writes
        `vault.v1.bak.enc` once (exact copy of original v1 encrypted file) and rewrites `vault.enc` as v2.
        """
        rem, tampered = self._verify_lockout_state(target, profile_id)
        if tampered or rem > 0:
            raise ValueError(f"locked, retry in {rem}s")

        vault_path = self.get_profile_vault_path(profile_id)
        legacy_env = self.get_legacy_env_path(profile_id)

        if vault_path and vault_path.exists():
            device_key = self._get_device_key(profile_id, create_if_missing=False)
            if not device_key:
                # Never burn a PIN attempt or desync lockout_hmac when the device key itself is absent.
                raise ValueError("Device key missing from OS keychain; vault cannot be unlocked on this account.")
            try:
                raw_vault_bytes = vault_path.read_bytes()
                envelope = json.loads(raw_vault_bytes.decode("utf-8"))
                plaintext, derived_key = decrypt_vault_payload_and_key(envelope, clean_pin, device_key)
                kdf_sig = vault_kdf_signature(envelope)
            except (InvalidTag, ValueError, KeyError, json.JSONDecodeError):
                if record_failure:
                    self._record_failed_pin(reg, target)
                raise ValueError("Invalid 6-digit PIN for this profile.")

            # Clean up any leftover legacy .env if present
            if legacy_env and legacy_env.exists():
                _secure_zero_and_unlink(legacy_env)

            parsed = self._parse_vault_payload(plaintext)
            if parsed.get("is_v1"):
                migrated = self._migrate_v1_payload_to_v2(
                    parsed["secrets"], parsed["meta_ts"], profile_id=profile_id
                )
                if migrate_and_backup:
                    backup_path = vault_path.parent / VAULT_V1_BACKUP_NAME
                    if not backup_path.exists():
                        atomic_write_bytes(backup_path, raw_vault_bytes)
                    try:
                        salt16 = base64.b64decode(envelope.get("salt", ""))
                        if len(salt16) != 16:
                            salt16 = None
                    except Exception:
                        salt16 = None
                    serialized_v2 = self._serialize_vault_v2(
                        migrated["secrets"],
                        migrated["logins"],
                        migrated["never_save"],
                        migrated["meta_ts"],
                    )
                    new_env, new_key = encrypt_vault_payload_with_key(
                        serialized_v2, clean_pin, device_key, salt16=salt16
                    )
                    atomic_write_text(vault_path, json.dumps(new_env, indent=2) + "\n")
                    kdf_sig = vault_kdf_signature(new_env)
                    derived_key = new_key
                if "pin_hash" in target or "salt" in target:
                    target.pop("pin_hash", None)
                    target.pop("salt", None)
                    self._save_registry(reg)
                return migrated, kdf_sig, derived_key
            if "pin_hash" in target or "salt" in target:
                target.pop("pin_hash", None)
                target.pop("salt", None)
                self._save_registry(reg)
            return parsed, kdf_sig, derived_key

        # Legacy v0.3 migration path
        expected_hash = target.get("pin_hash")
        salt = target.get("salt", "")
        if not expected_hash or _legacy_hash_pin(clean_pin, str(salt)) != expected_hash:
            if record_failure:
                self._record_failed_pin(reg, target)
            raise ValueError("Invalid 6-digit PIN for this profile.")

        raw_legacy = ""
        if legacy_env and legacy_env.exists():
            raw_legacy = legacy_env.read_text(encoding="utf-8", errors="ignore")

        device_key = self._get_device_key(profile_id, create_if_missing=True)
        assert device_key is not None
        assert vault_path is not None

        env_map, meta_ts = self._parse_env_with_meta(raw_legacy)
        migrated = self._migrate_v1_payload_to_v2(env_map, meta_ts, profile_id=profile_id)
        serialized_v2 = self._serialize_vault_v2(
            migrated["secrets"],
            migrated["logins"],
            migrated["never_save"],
            migrated["meta_ts"],
        )
        envelope, derived_key = encrypt_vault_payload_with_key(serialized_v2, clean_pin, device_key)
        atomic_write_text(vault_path, json.dumps(envelope, indent=2) + "\n")

        if legacy_env and legacy_env.exists():
            _secure_zero_and_unlink(legacy_env)

        target.pop("pin_hash", None)
        target.pop("salt", None)
        dk_acct = self._device_key_accounts.get(profile_id)
        if dk_acct and dk_acct != profile_id:
            target["device_key_account"] = dk_acct
        return migrated, vault_kdf_signature(envelope), derived_key

    def _decrypt_profile_vault_full(
        self,
        reg: dict[str, Any],
        target: dict[str, Any],
        profile_id: str,
        clean_pin: str,
        *,
        record_failure: bool = True,
    ) -> tuple[dict[str, str], dict[str, dict[str, float]], str | None, bytes | None]:
        """
        Verifies lockout, then attempts to decrypt `vault.enc` (or migrate a legacy v0.3 `.env`).
        Returns `(env_map, meta_ts, kdf_signature, derived_key)` on success.
        """
        v2_payload, kdf_sig, derived_key = self._decrypt_profile_vault_v2(
            reg,
            target,
            profile_id,
            clean_pin,
            record_failure=record_failure,
            migrate_and_backup=False,
        )
        return dict(v2_payload["secrets"]), dict(v2_payload["meta_ts"]), kdf_sig, derived_key

    def _decrypt_profile_vault_with_key(
        self,
        reg: dict[str, Any],
        target: dict[str, Any],
        profile_id: str,
        clean_pin: str,
    ) -> tuple[dict[str, str], str | None, bytes | None]:
        """
        Verifies lockout, then attempts to decrypt `vault.enc` (or migrate a legacy v0.3 `.env`).
        Returns `(env_map, kdf_signature, derived_key)` on success.
        """
        env_map, _meta_ts, kdf_sig, derived_key = self._decrypt_profile_vault_full(
            reg, target, profile_id, clean_pin
        )
        return env_map, kdf_sig, derived_key

    def _decrypt_profile_vault_or_migrate(
        self,
        reg: dict[str, Any],
        target: dict[str, Any],
        profile_id: str,
        clean_pin: str,
    ) -> dict[str, str]:
        env_map, _, _ = self._decrypt_profile_vault_with_key(reg, target, profile_id, clean_pin)
        return env_map

    def _finalize_unlocked_profile(
        self,
        reg: dict[str, Any],
        target: dict[str, Any],
        profile_id: str,
        clean_pin: str,
        env_map: dict[str, str],
        *,
        kdf_sig: str | None = None,
        vault_key: bytes | None = None,
        meta_ts: dict[str, Any] | None = None,
        logins: list[dict[str, Any]] | None = None,
        never_save: list[str] | None = None,
    ) -> dict[str, Any]:
        eff_logins = [_normalize_login_entry(e) for e in (logins or []) if isinstance(e, dict)]
        eff_ns = []
        seen_ns: set[str] = set()
        for ns_raw in never_save or []:
            ns = _normalize_never_save_host(str(ns_raw or ""))
            if ns and ns not in seen_ns:
                seen_ns.add(ns)
                eff_ns.append(ns)

        self._sync_lockout_state(target, profile_id, 0, 0.0)
        target["last_active_at"] = _utc_iso()
        target["credential_services_count"] = len(self._group_credentials(env_map)) + len(eff_logins)
        reg["last_profile_id"] = profile_id
        self._save_registry(reg)

        self.active_profile_id = profile_id
        self.unlocked = True
        self.lock_reason = None
        self.locked_at = None
        self._active_pin = clean_pin
        self._unlocked_env_cache = dict(env_map)
        self._unlocked_logins_cache = eff_logins
        self._unlocked_never_save_cache = eff_ns
        self._unlocked_meta_ts_cache = _normalize_meta_ts(meta_ts)
        self._last_activity_ts = time.time()
        self._save_touchid_pin(profile_id, clean_pin)
        if kdf_sig and vault_key:
            self._save_cached_vault_key(profile_id, kdf_sig, vault_key)
        self._promote_locked_pending_slot()
        return self.list_profiles()

    def unlock_profile(self, profile_id: str, pin: str) -> dict[str, Any]:
        clean_pin = (pin or "").strip()
        if not PIN_REGEX.match(clean_pin):
            raise ValueError("PIN must be exactly 6 digits.")

        with self._lifecycle_lock:
            prev_prog = self._unlock_in_progress
            self._unlock_in_progress = True
            self._emit_progress("vault", "running", "verifying_pin")
            try:
                with self.lock:
                    reg = self._load_registry()
                    target = next((p for p in reg.get("profiles", []) if p.get("id") == profile_id), None)
                    if not target:
                        raise ValueError(f"Profile '{profile_id}' not found.")

                    v2_payload, kdf_sig, vault_key = self._decrypt_profile_vault_v2(
                        reg, target, profile_id, clean_pin, migrate_and_backup=True
                    )
                    res = self._finalize_unlocked_profile(
                        reg,
                        target,
                        profile_id,
                        clean_pin,
                        v2_payload["secrets"],
                        kdf_sig=kdf_sig,
                        vault_key=vault_key,
                        meta_ts=v2_payload["meta_ts"],
                        logins=v2_payload["logins"],
                        never_save=v2_payload["never_save"],
                    )
                self._emit_progress("vault", "done", None)
                self._notify_profile_change()
                res["unlocking"] = False
                return res
            finally:
                self._unlock_in_progress = prev_prog

    def unlock_with_keychain(self, profile_id: str) -> dict[str, Any]:
        """
        v0.23: fails closed. The pre-0.5.7 "Touch ID / keychain unlock" never verified the user (it only checked
        whether Touch ID was available, then unlocked with a PIN copy stored in the keyring). Quick unlock now lives in
        the Rust host (`device_unlock`), which runs a real Touch ID / Windows Hello prompt and then performs the normal
        PIN unlock. This method only purges legacy secrets and refuses.
        """
        pid = (profile_id or "").strip()
        if not pid:
            raise ValueError("profile_id is required.")
        self._purge_legacy_quick_unlock_secrets(pid)
        raise PermissionError(
            "Quick unlock now uses Touch ID or Windows Hello. Unlock with your PIN, then turn it on in Settings > Profiles."
        )

    def lock_profile(self, reason: str = "manual") -> dict[str, Any]:
        clean_reason = str(reason or "manual").strip().lower()
        if clean_reason not in ALLOWED_LOCK_REASONS:
            clean_reason = "manual"
        with self._lifecycle_lock:
            with self.lock:
                self.unlocked = False
                self.active_profile_id = None
                self._active_pin = None
                self.lock_reason = clean_reason
                self.locked_at = int(time.time() * 1000)
                self._unlocked_env_cache.clear()
                self._unlocked_logins_cache.clear()
                self._unlocked_never_save_cache.clear()
                self._unlocked_meta_ts_cache = _empty_vault_meta_ts()
                self._reauth_valid_until = 0.0
                with self._pending_lock:
                    self._pending_items.clear()
                if self._import_manager is not None:
                    self._import_manager.clear_all()
                self._last_activity_ts = 0.0
                res = self.list_profiles()
            self._notify_profile_change()
            return res

    def delete_profile(self, profile_id: str, pin: str) -> dict[str, Any]:
        clean_pin = (pin or "").strip()
        clean_pid = (profile_id or "").strip()
        if not clean_pid or "/" in clean_pid or "\\" in clean_pid or ".." in clean_pid:
            raise ValueError("Invalid profile id.")
        if not PIN_REGEX.match(clean_pin):
            raise ValueError("PIN must be exactly 6 digits.")
        with self._lifecycle_lock:
            was_active = False
            with self.lock:
                reg = self._load_registry()
                target = next((p for p in reg.get("profiles", []) if p.get("id") == clean_pid), None)
                if not target:
                    raise ValueError("Profile not found.")

                # Verify PIN by decrypting
                _ = self._decrypt_profile_vault_or_migrate(reg, target, clean_pid, clean_pin)

                raw_pdir = self.profiles_dir / clean_pid
                resolved_root = self.profiles_dir.resolve()
                resolved_pdir = raw_pdir.resolve()
                if resolved_pdir.parent != resolved_root:
                    raise ValueError("Invalid profile directory path.")

                vault_path = raw_pdir / "vault.enc"
                if vault_path.exists():
                    _secure_zero_and_unlink(vault_path)
                backup_path = raw_pdir / VAULT_V1_BACKUP_NAME
                if backup_path.exists():
                    _secure_zero_and_unlink(backup_path)
                legacy_env = raw_pdir / ".env"
                if legacy_env.exists():
                    _secure_zero_and_unlink(legacy_env)
                self._delete_device_key(clean_pid)

                reg["profiles"] = [p for p in reg.get("profiles", []) if p.get("id") != clean_pid]
                if reg.get("last_profile_id") == clean_pid:
                    reg["last_profile_id"] = (
                        reg["profiles"][0].get("id") if reg.get("profiles") else None
                    )
                if self.active_profile_id == clean_pid:
                    was_active = True
                    self.active_profile_id = None
                    self.unlocked = False
                    self._active_pin = None
                    self._unlocked_env_cache.clear()
                    self._unlocked_logins_cache.clear()
                    self._unlocked_never_save_cache.clear()
                    self._unlocked_meta_ts_cache = _empty_vault_meta_ts()
                    self._reauth_valid_until = 0.0
                self._save_registry(reg)
                res = self.list_profiles()
            if was_active:
                self._notify_profile_change()
            if raw_pdir.exists():
                # v0.48 (plan v2 R13): close the Brain graph store first; on Windows open SQLite, -wal and -shm
                # handles make rmtree fail and leave a half-deleted profile.
                try:
                    import satz_brain_store

                    satz_brain_store.BrainStore.close_dir(resolved_pdir / "brain")
                except Exception:
                    pass
                shutil.rmtree(resolved_pdir)
            res["deleted_profile_id"] = clean_pid
            res["deleted_data_removed"] = not raw_pdir.exists()
            return res

    # ── Vault Parsing & Encrypted Persistence ────────────────────────────
    def _parse_env_with_meta(self, raw_text: str) -> tuple[dict[str, str], dict[str, dict[str, float]]]:
        env_map: dict[str, str] = {}
        meta_ts = _empty_vault_meta_ts()
        for line in (raw_text or "").splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.startswith(VAULT_META_TS_PREFIX):
                try:
                    raw_meta = json.loads(stripped[len(VAULT_META_TS_PREFIX) :].strip())
                    if isinstance(raw_meta, dict):
                        for bucket in ("k", "d"):
                            b_map = raw_meta.get(bucket)
                            if isinstance(b_map, dict):
                                meta_ts[bucket] = {
                                    str(k): float(v)
                                    for k, v in b_map.items()
                                    if k and isinstance(v, (int, float))
                                }
                except Exception:
                    pass
                continue
            if stripped.startswith("#"):
                continue
            if stripped.startswith("export "):
                stripped = stripped[7:].strip()
            m = ENV_LINE_RE.match(stripped)
            if m:
                k = m.group(1).strip()
                v = m.group(2).strip()
                if len(v) >= 2 and ((v[0] == '"' and v[-1] == '"') or (v[0] == "'" and v[-1] == "'")):
                    v = v[1:-1]
                env_map[k] = v
        return env_map, meta_ts

    def _parse_env_text(self, raw_text: str) -> dict[str, str]:
        env_map, _ = self._parse_env_with_meta(raw_text)
        return env_map

    def _serialize_env_map(
        self,
        env_map: dict[str, str],
        meta_ts: dict[str, Any] | None = None,
        profile_id: str | None = None,
    ) -> str:
        pid = profile_id or self.active_profile_id
        lines = [
            f"# Satz Profile Encrypted Vault ({pid})",
            f"# Updated: {_utc_iso()}",
        ]
        eff_meta = meta_ts if meta_ts is not None else self._unlocked_meta_ts_cache
        if isinstance(eff_meta, dict) and (eff_meta.get("k") or eff_meta.get("d")):
            compact_meta = json.dumps(
                {"k": eff_meta.get("k") or {}, "d": eff_meta.get("d") or {}},
                separators=(",", ":"),
                sort_keys=True,
            )
            lines.append(f"{VAULT_META_TS_PREFIX}{compact_meta}")
        lines.append("")
        for k, v in sorted(env_map.items()):
            safe_val = v.replace("\n", " ").strip()
            if " " in safe_val or "#" in safe_val or '"' in safe_val:
                safe_val = '"' + safe_val.replace('"', '\\"') + '"'
            lines.append(f"{k}={safe_val}")
        return "\n".join(lines) + "\n"

    def _persist_active_vault(
        self,
        env_map: dict[str, str],
        meta_ts: dict[str, dict[str, float]] | None = None,
        *,
        logins: list[dict[str, Any]] | None = None,
        never_save: list[str] | None = None,
    ) -> None:
        with self.lock:
            if not self.unlocked or not self.active_profile_id or not self._active_pin:
                raise PermissionError("Profile is locked.")
            vault_path = self.get_profile_vault_path(self.active_profile_id)
            assert vault_path is not None
            device_key = self._get_device_key(self.active_profile_id, create_if_missing=True)
            assert device_key is not None

            next_logins = (
                [_normalize_login_entry(e) for e in logins if isinstance(e, dict)]
                if logins is not None
                else [dict(e) for e in self._unlocked_logins_cache]
            )
            if never_save is not None:
                next_ns: list[str] = []
                seen_ns: set[str] = set()
                for raw_ns in never_save:
                    c_ns = _normalize_never_save_host(str(raw_ns or ""))
                    if c_ns and c_ns not in seen_ns:
                        seen_ns.add(c_ns)
                        next_ns.append(c_ns)
            else:
                next_ns = list(self._unlocked_never_save_cache)

            if meta_ts is None:
                now_epoch = time.time()
                next_meta = _normalize_meta_ts(self._unlocked_meta_ts_cache)
                prev_env = self._unlocked_env_cache
                for k, v in env_map.items():
                    if prev_env.get(k) != v or k not in prev_env:
                        next_meta["k"][k] = now_epoch
                        next_meta["d"].pop(k, None)
                for k in list(prev_env.keys()):
                    if k not in env_map:
                        next_meta["k"].pop(k, None)
                        next_meta["d"][k] = now_epoch

                if logins is not None:
                    prev_by_id = {str(e["id"]): e for e in self._unlocked_logins_cache}
                    next_by_id = {str(e["id"]): e for e in next_logins}
                    for lid, entry in next_by_id.items():
                        prev_e = prev_by_id.get(lid)
                        if prev_e is None or (
                            prev_e.get("title") != entry.get("title")
                            or prev_e.get("username") != entry.get("username")
                            or prev_e.get("password") != entry.get("password")
                            or prev_e.get("origins") != entry.get("origins")
                            or prev_e.get("notes") != entry.get("notes")
                            or bool(prev_e.get("needs_review")) != bool(entry.get("needs_review"))
                        ):
                            next_meta["l"][lid] = max(now_epoch, float(entry.get("updated_at") or now_epoch))
                            next_meta["ld"].pop(lid, None)
                        elif lid not in next_meta["l"]:
                            next_meta["l"][lid] = float(entry.get("updated_at") or now_epoch)
                    for lid in list(prev_by_id.keys()):
                        if lid not in next_by_id:
                            next_meta["l"].pop(lid, None)
                            next_meta["ld"][lid] = now_epoch

                if never_save is not None:
                    prev_ns_set = set(self._unlocked_never_save_cache)
                    next_ns_set = set(next_ns)
                    nd_map = next_meta.setdefault("nd", {})
                    for host in next_ns_set:
                        if host not in prev_ns_set or host not in next_meta["n"]:
                            next_meta["n"][host] = now_epoch
                            nd_map.pop(host, None)
                    for host in prev_ns_set:
                        if host not in next_ns_set:
                            next_meta["n"].pop(host, None)
                            nd_map[host] = now_epoch
            else:
                next_meta = _normalize_meta_ts(meta_ts)
                if logins is None:
                    next_meta["l"] = dict(self._unlocked_meta_ts_cache.get("l") or {})
                    next_meta["ld"] = dict(self._unlocked_meta_ts_cache.get("ld") or {})
                if never_save is None:
                    next_meta["n"] = dict(self._unlocked_meta_ts_cache.get("n") or {})
                    if "nd" in self._unlocked_meta_ts_cache:
                        next_meta["nd"] = dict(self._unlocked_meta_ts_cache.get("nd") or {})

            salt16: bytes | None = None
            if vault_path.exists():
                try:
                    existing_env = json.loads(vault_path.read_text(encoding="utf-8"))
                    raw_salt = base64.b64decode(existing_env.get("salt", ""))
                    if len(raw_salt) == 16:
                        salt16 = raw_salt
                except Exception:
                    salt16 = None

            serialized = self._serialize_vault_v2(
                env_map, next_logins, next_ns, meta_ts=next_meta
            )
            envelope, vault_key = encrypt_vault_payload_with_key(
                serialized, self._active_pin, device_key, salt16=salt16
            )
            atomic_write_text(vault_path, json.dumps(envelope, indent=2) + "\n")
            self._save_cached_vault_key(self.active_profile_id, vault_kdf_signature(envelope), vault_key)
            self._unlocked_env_cache = dict(env_map)
            self._unlocked_logins_cache = next_logins
            self._unlocked_never_save_cache = next_ns
            self._unlocked_meta_ts_cache = next_meta
            self._last_activity_ts = time.time()

            now_iso = _utc_iso()
            reg = self._load_registry()
            for p in reg.get("profiles", []):
                if p.get("id") == self.active_profile_id:
                    p["credential_services_count"] = len(self._group_credentials(env_map)) + len(next_logins)
                    p["last_active_at"] = now_iso
                    p["updated_at"] = now_iso
            self._save_registry(reg)

    def export_profile_vault_v2(
        self,
        profile_id: str | None = None,
        pin: str | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any], str]:
        """Returns `(profile_entry_copy, v2_payload_copy, verified_pin)` for portable encrypted export."""
        with self.lock:
            self._check_autolock()
            reg = self._load_registry()
            if self._ensure_registry_uuids(reg):
                self._save_registry(reg)
            pid = (profile_id or "").strip() or (self.active_profile_id or "")
            if not pid:
                raise PermissionError("Unlock or specify a profile before exporting.")
            target = next((p for p in reg.get("profiles", []) if p.get("id") == pid), None)
            if not target:
                raise ValueError(f"Profile '{pid}' not found.")

            clean_pin = (pin or "").strip()
            if clean_pin:
                if not PIN_REGEX.match(clean_pin):
                    raise ValueError("PIN must be exactly 6 digits.")
                v2_payload, _, _ = self._decrypt_profile_vault_v2(
                    reg, target, pid, clean_pin, migrate_and_backup=False
                )
                self._sync_lockout_state(target, pid, 0, 0.0)
                self._save_registry(reg)
                verified_pin = clean_pin
                if self.unlocked and self.active_profile_id == pid:
                    self._reauth_valid_until = time.time() + 60.0
            elif self.unlocked and self.active_profile_id == pid and self._active_pin:
                if time.time() >= self._reauth_valid_until:
                    raise PermissionError("Re-authentication required.")
                v2_payload = {
                    "format": VAULT_V2_FORMAT,
                    "secrets": dict(self._unlocked_env_cache),
                    "logins": [dict(e) for e in self._unlocked_logins_cache],
                    "never_save": list(self._unlocked_never_save_cache),
                    "meta_ts": _normalize_meta_ts(self._unlocked_meta_ts_cache),
                }
                verified_pin = self._active_pin
            else:
                raise PermissionError("Re-authentication required.")

            return dict(target), v2_payload, verified_pin

    def export_profile_vault(
        self,
        profile_id: str | None = None,
        pin: str | None = None,
    ) -> tuple[dict[str, Any], dict[str, str], dict[str, dict[str, float]], str]:
        """
        Returns `(profile_entry_copy, env_map, meta_ts, verified_pin)` for portable encrypted export.
        If `pin` is omitted and the target profile is already unlocked, uses the active unlocked session PIN.
        """
        with self.lock:
            self._check_autolock()
            reg = self._load_registry()
            if self._ensure_registry_uuids(reg):
                self._save_registry(reg)
            pid = (profile_id or "").strip() or (self.active_profile_id or "")
            if not pid:
                raise PermissionError("Unlock or specify a profile before exporting.")
            target = next((p for p in reg.get("profiles", []) if p.get("id") == pid), None)
            if not target:
                raise ValueError(f"Profile '{pid}' not found.")

            clean_pin = (pin or "").strip()
            if clean_pin:
                if not PIN_REGEX.match(clean_pin):
                    raise ValueError("PIN must be exactly 6 digits.")
                env_map, meta_ts, _, _ = self._decrypt_profile_vault_full(reg, target, pid, clean_pin)
                self._sync_lockout_state(target, pid, 0, 0.0)
                self._save_registry(reg)
                verified_pin = clean_pin
                if self.unlocked and self.active_profile_id == pid:
                    self._reauth_valid_until = time.time() + 60.0
            elif self.unlocked and self.active_profile_id == pid and self._active_pin:
                if time.time() >= self._reauth_valid_until:
                    raise PermissionError("Re-authentication required.")
                env_map = dict(self._unlocked_env_cache)
                meta_ts = {
                    "k": dict(self._unlocked_meta_ts_cache.get("k") or {}),
                    "d": dict(self._unlocked_meta_ts_cache.get("d") or {}),
                }
                verified_pin = self._active_pin
            else:
                raise PermissionError("Re-authentication required.")

            return dict(target), env_map, meta_ts, verified_pin

    def prepare_profile_import(
        self,
        manifest: dict[str, Any],
        incoming_env: dict[str, str],
        incoming_meta_ts: dict[str, Any],
        pin: str = "",
        local_pin: str = "",
        *,
        incoming_logins: list[dict[str, Any]] | None = None,
        incoming_never_save: list[str] | None = None,
        incoming_format: str = "",
        require_local_pin_for_create: bool = False,
    ) -> dict[str, Any]:
        """
        Resolves UUID collision vs fresh install and prepares merged vault v2 payload + target slug.
        """
        clean_pin = (pin or "").strip()
        clean_local_pin = (local_pin or "").strip()
        if require_local_pin_for_create:
            if clean_local_pin and not PIN_REGEX.match(clean_local_pin):
                raise ValueError("Local PIN must be exactly 6 digits.")
        elif not PIN_REGEX.match(clean_pin):
            raise ValueError("PIN must be exactly 6 digits.")
        in_uuid = str(manifest.get("uuid") or "").strip()
        if not in_uuid:
            in_uuid = str(uuid.uuid4())
        in_name = str(manifest.get("name") or manifest.get("id") or "Imported Profile").strip() or "Imported Profile"
        in_slug_hint = str(manifest.get("id") or in_name).strip()
        now_ts = time.time()
        now_iso = datetime.fromtimestamp(now_ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        in_created = _clamp_iso_timestamp_to_now(manifest.get("created_at") or now_iso, now_ts=now_ts)
        in_updated = _clamp_iso_timestamp_to_now(
            manifest.get("updated_at") or manifest.get("last_active_at") or in_created,
            now_ts=now_ts,
        )
        clamped_incoming_meta_ts = _clamp_vault_meta_ts(incoming_meta_ts, now_ts=now_ts)

        if incoming_format != VAULT_V2_FORMAT and incoming_logins is None:
            inc_payload = self._migrate_v1_payload_to_v2(
                incoming_env or {}, clamped_incoming_meta_ts
            )
        else:
            clamped_logins: list[dict[str, Any]] = []
            for raw_item in incoming_logins or []:
                if not isinstance(raw_item, dict):
                    continue
                item = dict(raw_item)
                for ts_field in ("created_at", "updated_at", "last_used_at"):
                    if item.get(ts_field) is not None:
                        try:
                            val = float(item[ts_field])
                            if val > now_ts:
                                item[ts_field] = now_ts
                        except (TypeError, ValueError):
                            pass
                if isinstance(item.get("history"), list):
                    clamped_hist = []
                    for h in item["history"]:
                        if not isinstance(h, dict):
                            continue
                        h_copy = dict(h)
                        if h_copy.get("changed_at") is not None:
                            try:
                                hv = float(h_copy["changed_at"])
                                if hv > now_ts:
                                    h_copy["changed_at"] = now_ts
                            except (TypeError, ValueError):
                                pass
                        clamped_hist.append(h_copy)
                    item["history"] = clamped_hist
                clamped_logins.append(item)
            inc_payload = _normalize_vault_payload_for_merge(
                {
                    "format": VAULT_V2_FORMAT,
                    "secrets": incoming_env or {},
                    "logins": clamped_logins,
                    "never_save": incoming_never_save or [],
                    "meta_ts": clamped_incoming_meta_ts,
                }
            )

        with self.lock:
            reg = self._load_registry()
            if self._ensure_registry_uuids(reg):
                self._save_registry(reg)
            existing = next((p for p in reg.get("profiles", []) if str(p.get("uuid") or "").strip() == in_uuid), None)

            if existing is not None:
                pid = str(existing.get("id") or "")
                loc_updated = _clamp_iso_timestamp_to_now(
                    existing.get("updated_at") or existing.get("last_active_at") or existing.get("created_at") or in_created,
                    now_ts=now_ts,
                )
                loc_created = str(existing.get("created_at") or in_created)

                local_payload: dict[str, Any]
                resolved_local_pin = ""

                if self.unlocked and self.active_profile_id == pid and self._active_pin:
                    local_payload = {
                        "format": VAULT_V2_FORMAT,
                        "secrets": dict(self._unlocked_env_cache),
                        "logins": [dict(e) for e in self._unlocked_logins_cache],
                        "never_save": list(self._unlocked_never_save_cache),
                        "meta_ts": _normalize_meta_ts(self._unlocked_meta_ts_cache),
                    }
                    resolved_local_pin = self._active_pin
                else:
                    tried_pins = []
                    for candidate in ((local_pin or "").strip(), clean_pin):
                        if candidate and PIN_REGEX.match(candidate) and candidate not in tried_pins:
                            tried_pins.append(candidate)
                    dec_ok = False
                    last_err: Exception | None = None
                    local_payload = _normalize_vault_payload_for_merge(None)
                    for candidate in tried_pins:
                        try:
                            local_payload, _, _ = self._decrypt_profile_vault_v2(
                                reg,
                                existing,
                                pid,
                                candidate,
                                record_failure=True,
                                migrate_and_backup=False,
                            )
                            resolved_local_pin = candidate
                            dec_ok = True
                            break
                        except Exception as exc:
                            last_err = exc
                            if "locked" in str(exc).lower():
                                break
                    if not dec_ok:
                        if last_err is not None and "locked" in str(last_err).lower():
                            raise ValueError(str(last_err)) from last_err
                        raise ValueError(
                            f"Local profile '{existing.get('name') or pid}' uses a different 6-digit PIN; provide its local PIN to merge."
                        ) from last_err
                    if int(existing.get("failed_attempts") or 0) > 0 or float(existing.get("lockout_until") or 0.0) > 0.0:
                        self._sync_lockout_state(existing, pid, 0, 0.0)
                        self._save_registry(reg)

                merged = merge_vault_payload_v2(local_payload, inc_payload)
                incoming_newer = in_updated >= loc_updated
                final_name = in_name if incoming_newer else str(existing.get("name") or in_name)
                final_updated = min(max(loc_updated, in_updated), now_iso)
                final_pin = resolved_local_pin
                pdir = self.get_profile_dir(pid)
                return {
                    "action": "merge",
                    "pid": pid,
                    "uuid": in_uuid,
                    "name": final_name,
                    "created_at": min(loc_created, in_created) if loc_created and in_created else (loc_created or in_created),
                    "updated_at": final_updated,
                    "local_updated_at": loc_updated,
                    "incoming_updated_at": in_updated,
                    "incoming_newer": incoming_newer,
                    "merged_env": merged["secrets"],
                    "merged_logins": merged["logins"],
                    "merged_never_save": merged["never_save"],
                    "merged_meta_ts": merged["meta_ts"],
                    "conflicts": merged.get("conflicts", 0),
                    "seal_pin": final_pin,
                    "pdir": pdir,
                }

            # Fresh UUID: allocate a unique UUIDv4 directory ID
            create_pin = clean_local_pin if require_local_pin_for_create else clean_pin
            if not PIN_REGEX.match(create_pin):
                raise ValueError("Enter a 6-digit local PIN to protect the imported profile on this device.")
            existing_ids = {str(p.get("id") or "") for p in reg.get("profiles", [])}
            pid = str(uuid.uuid4())
            while pid in existing_ids:
                pid = str(uuid.uuid4())
            pdir = self.get_profile_dir(pid)
            (pdir / "brain").mkdir(parents=True, exist_ok=True)
            merged = merge_vault_payload_v2(None, inc_payload)
            return {
                "action": "create",
                "pid": pid,
                "uuid": in_uuid,
                "name": in_name,
                "created_at": in_created,
                "updated_at": in_updated,
                "local_updated_at": "",
                "incoming_updated_at": in_updated,
                "incoming_newer": True,
                "merged_env": merged["secrets"],
                "merged_logins": merged["logins"],
                "merged_never_save": merged["never_save"],
                "merged_meta_ts": merged["meta_ts"],
                "conflicts": merged.get("conflicts", 0),
                "seal_pin": create_pin,
                "pdir": pdir,
            }

    def finalize_profile_import(
        self,
        prepared: dict[str, Any],
        *,
        activate: bool = True,
    ) -> dict[str, Any]:
        """Seals the local `vault.enc` with the device's OS keychain secret, updates registry, and optionally unlocks."""
        pid = str(prepared["pid"])
        in_uuid = str(prepared["uuid"])
        name = str(prepared["name"])
        seal_pin = str(prepared["seal_pin"])
        merged_env = dict(prepared.get("merged_env") or {})
        merged_logins = list(prepared.get("merged_logins") or [])
        merged_ns = list(prepared.get("merged_never_save") or [])
        merged_meta_ts = _normalize_meta_ts(prepared.get("merged_meta_ts"))

        with self.lock:
            pdir = self.get_profile_dir(pid)
            (pdir / "brain").mkdir(parents=True, exist_ok=True)
            device_key = self._get_device_key(pid, create_if_missing=True)
            assert device_key is not None

            serialized = self._serialize_vault_v2(
                merged_env, merged_logins, merged_ns, meta_ts=merged_meta_ts
            )
            envelope, vault_key = encrypt_vault_payload_with_key(serialized, seal_pin, device_key)
            vault_path = pdir / "vault.enc"
            atomic_write_text(vault_path, json.dumps(envelope, indent=2) + "\n")

            reg = self._load_registry()
            self._ensure_registry_uuids(reg)
            existing = next((p for p in reg.get("profiles", []) if p.get("id") == pid), None)
            now_iso = _utc_iso()
            cred_count = len(self._group_credentials(merged_env)) + len(merged_logins)

            if existing is not None:
                existing["uuid"] = in_uuid
                existing["name"] = name
                existing["updated_at"] = str(prepared.get("updated_at") or now_iso)
                existing["last_active_at"] = now_iso if activate else str(existing.get("last_active_at") or now_iso)
                existing["credential_services_count"] = cred_count
                existing.pop("pin_hash", None)
                existing.pop("salt", None)
                self._sync_lockout_state(existing, pid, 0, 0.0)
                target = existing
            else:
                target = {
                    "id": pid,
                    "uuid": in_uuid,
                    "name": name,
                    "created_at": str(prepared.get("created_at") or now_iso),
                    "updated_at": str(prepared.get("updated_at") or now_iso),
                    "last_active_at": now_iso,
                    "credential_services_count": cred_count,
                    "failed_attempts": 0,
                    "lockout_until": 0.0,
                }
                self._sync_lockout_state(target, pid, 0, 0.0)
                reg["profiles"].append(target)
            dk_acct = self._device_key_accounts.get(pid)
            if dk_acct and dk_acct != pid:
                target["device_key_account"] = dk_acct

            if activate:
                res = self._finalize_unlocked_profile(
                    reg,
                    target,
                    pid,
                    seal_pin,
                    merged_env,
                    kdf_sig=vault_kdf_signature(envelope),
                    vault_key=vault_key,
                    meta_ts=merged_meta_ts,
                    logins=merged_logins,
                    never_save=merged_ns,
                )
            else:
                self._save_registry(reg)
                res = self.list_profiles()
        if activate:
            self._notify_profile_change()
        return res

    def _group_credentials(self, env_map: dict[str, str]) -> list[dict[str, Any]]:
        """
        Groups flat keys into structured service entries with secret values masked.
        """
        groups: dict[str, dict[str, Any]] = {}
        suffixes = (
            "_USERNAME",
            "_USER",
            "_EMAIL",
            "_LOGIN",
            "_NAME",
            "_PASSWORD",
            "_PASS",
            "_CLIENT_SECRET",
            "_SECRET",
            "_ACCESS_TOKEN",
            "_REFRESH_TOKEN",
            "_TOKEN",
            "_API_KEY",
            "_CLIENT_ID",
            "_COOKIE",
            "_URL",
            "_DOMAIN",
            "_IMAP_HOST",
            "_SMTP_HOST",
            "_EXPIRY",
            "_SCOPES",
            "_REDIRECT_PORT",
            "_AUTH_TYPE",
        )
        for k, v in env_map.items():
            k_up = k.upper()
            matched_prefix = None
            matched_field = None
            for sfx in suffixes:
                if k_up.endswith(sfx) and len(k_up) > len(sfx):
                    matched_prefix = k_up[: -len(sfx)]
                    matched_field = sfx.lstrip("_").lower()
                    break
            if not matched_prefix:
                matched_prefix = k_up
                matched_field = "value"

            g = groups.setdefault(
                matched_prefix,
                {
                    "service": matched_prefix,
                    "domain": "",
                    "username": "",
                    "has_password": False,
                    "has_token": False,
                    "has_api_key": False,
                    "has_cookie": False,
                    "fields": [],
                    "keys": [],
                },
            )
            g["keys"].append(k)
            if matched_field not in g["fields"]:
                g["fields"].append(matched_field)
            if matched_field in ("username", "user", "email", "login"):
                g["username"] = v
            elif matched_field in ("password", "pass", "secret", "client_secret"):
                g["has_password"] = bool(v)
            elif matched_field == "api_key":
                g["has_api_key"] = bool(v)
                g["has_token"] = g["has_token"] or bool(v)
            elif matched_field in ("token", "access_token", "refresh_token", "client_id"):
                g["has_token"] = bool(v)
            elif matched_field == "cookie":
                g["has_cookie"] = bool(v)
            elif matched_field in ("url", "domain"):
                g["domain"] = v

            if not g["domain"] and matched_prefix in KNOWN_SERVICE_ALIASES:
                g["domain"] = KNOWN_SERVICE_ALIASES[matched_prefix][0]

        return sorted(groups.values(), key=lambda x: x["service"])

    def get_active_vault_summary(self, include_raw_env: bool = False) -> dict[str, Any]:
        """
        Section 2.2: Never return raw secrets over HTTP (`include_raw_env` is ignored and raw_env is always empty).
        """
        _ = include_raw_env
        with self.lock:
            self._check_autolock()
            if not self.unlocked or not self.active_profile_id:
                return {
                    "unlocked": False,
                    "profile_id": None,
                    "env_path": None,
                    "services": [],
                    "raw_env": "",
                }
            vault_path = self.get_profile_vault_path(self.active_profile_id)
            return {
                "unlocked": True,
                "profile_id": self.active_profile_id,
                "env_path": str(vault_path) if vault_path else "",
                "services": self._group_credentials(self._unlocked_env_cache),
                "logins_count": len(self._unlocked_logins_cache),
                "never_save_count": len(self._unlocked_never_save_cache),
                "raw_env": "",
            }

    def reveal_service_field(self, service: str, field: str, pin: str) -> str:
        """
        POST /passwords/reveal {service, field, pin}:
        Verifies the PIN against the active profile's encrypted vault (respecting lockout)
        and returns the single requested field value.
        """
        clean_pin = (pin or "").strip()
        if not PIN_REGEX.match(clean_pin):
            raise ValueError("PIN must be exactly 6 digits.")
        with self.lock:
            self._check_autolock()
            if not self.unlocked or not self.active_profile_id:
                raise PermissionError("Profile is locked.")
            reg = self._load_registry()
            target = next((p for p in reg.get("profiles", []) if p.get("id") == self.active_profile_id), None)
            if not target:
                raise ValueError("Active profile not found.")

            v2_payload, _, _ = self._decrypt_profile_vault_v2(
                reg, target, self.active_profile_id, clean_pin, migrate_and_backup=False
            )
            env_map = v2_payload["secrets"]
            self._sync_lockout_state(target, self.active_profile_id, 0, 0.0)
            self._save_registry(reg)
            self.touch_activity()

            pfx = service.strip().upper()
            fld = field.strip().lower()
            candidates: list[str] = []
            if fld in ("password", "pass", "secret"):
                candidates = [f"{pfx}_PASSWORD", f"{pfx}_PASS", f"{pfx}_SECRET"]
            elif fld in ("token", "api_key"):
                candidates = [f"{pfx}_TOKEN", f"{pfx}_API_KEY"]
            elif fld == "cookie":
                candidates = [f"{pfx}_COOKIE"]
            elif fld in ("username", "user", "email"):
                candidates = [f"{pfx}_USERNAME", f"{pfx}_USER", f"{pfx}_EMAIL", f"{pfx}_LOGIN"]
            else:
                candidates = [f"{pfx}_{fld.upper()}", pfx]

            for key in candidates:
                if key in env_map and env_map[key]:
                    return env_map[key]

            # Fallback for logins migrated from v1 to v2 logins[]
            for login in v2_payload.get("logins") or []:
                norm_title = _normalize_service_prefix(str(login.get("title") or ""))
                origin_pfxs = {
                    _normalize_service_prefix(str(o)) for o in (login.get("origins") or [])
                }
                if pfx == norm_title or pfx in origin_pfxs:
                    if fld in ("password", "pass", "secret") and login.get("password"):
                        return str(login["password"])
                    if fld in ("username", "user", "email") and login.get("username"):
                        return str(login["username"])
            raise KeyError(f"Field '{field}' not found for service '{service}'.")

    def upsert_service_credential(
        self,
        service_or_domain: str = "",
        username: str = "",
        password: str = "",
        token: str = "",
        cookie: str = "",
        url: str = "",
        imap_host: str = "",
        smtp_host: str = "",
        extra: dict[str, str] | None = None,
        service: str = "",
        api_key: str = "",
    ) -> dict[str, Any]:
        with self.lock:
            self._check_autolock()
            if not self.unlocked or not self.active_profile_id:
                raise PermissionError("Unlock a profile with its 6-digit PIN before storing passwords.")

            target_svc = service_or_domain or service
            prefix = _normalize_service_prefix(target_svc)
            env_map = dict(self._unlocked_env_cache)

            if username.strip():
                env_map[f"{prefix}_USERNAME"] = username.strip()
            if password.strip():
                env_map[f"{prefix}_PASSWORD"] = password.strip()
            if api_key.strip():
                env_map[f"{prefix}_API_KEY"] = api_key.strip()
            if token.strip():
                env_map[f"{prefix}_TOKEN"] = token.strip()
            if cookie.strip():
                env_map[f"{prefix}_COOKIE"] = cookie.strip()
            if imap_host.strip():
                env_map[f"{prefix}_IMAP_HOST"] = imap_host.strip()
            if smtp_host.strip():
                env_map[f"{prefix}_SMTP_HOST"] = smtp_host.strip()
            if extra:
                for k, v in extra.items():
                    if k and v:
                        env_map[str(k).strip().upper()] = str(v).strip()
            effective_url = (url or target_svc or "").strip()
            if effective_url and not imap_host:
                env_map[f"{prefix}_URL"] = effective_url

            self._persist_active_vault(env_map)
            return self.get_active_vault_summary()

    def save_raw_env(self, raw_env_text: str) -> dict[str, Any]:
        """Write-only raw .env editor: merges/overwrites keys into encrypted vault.enc."""
        with self.lock:
            self._check_autolock()
            if not self.unlocked or not self.active_profile_id:
                raise PermissionError("Unlock a profile with its 6-digit PIN before editing its vault.")
            new_map = self._parse_env_text(raw_env_text)
            if not new_map and raw_env_text.strip():
                raise ValueError("No valid KEY=VALUE lines found.")
            env_map = dict(self._unlocked_env_cache)
            env_map.update(new_map)
            self._persist_active_vault(env_map)
            return self.get_active_vault_summary()

    def import_env_file(self, external_path: str) -> dict[str, Any]:
        with self.lock:
            self._check_autolock()
            if not self.unlocked or not self.active_profile_id:
                raise PermissionError("Unlock a profile with its 6-digit PIN before importing a .env file.")
            src_path = Path(external_path.strip().strip('"').strip("'"))
            if not src_path.exists() or not src_path.is_file():
                raise FileNotFoundError(f".env file not found at: {src_path}")

            imported_raw = src_path.read_text(encoding="utf-8", errors="ignore")
            imported_map = self._parse_env_text(imported_raw)
            current_map = dict(self._unlocked_env_cache)
            current_map.update(imported_map)
            self._persist_active_vault(current_map)
            return self.get_active_vault_summary()

    def delete_service_credential(self, service_prefix: str) -> dict[str, Any]:
        with self.lock:
            self._check_autolock()
            if not self.unlocked or not self.active_profile_id:
                raise PermissionError("Profile is locked.")
            prefix = service_prefix.strip().upper()
            env_map = dict(self._unlocked_env_cache)
            to_remove = [k for k in env_map if k.upper() == prefix or k.upper().startswith(f"{prefix}_")]
            for k in to_remove:
                env_map.pop(k, None)
            self._persist_active_vault(env_map)
            return self.get_active_vault_summary()

    def update_vault_entries(self, entries: dict[str, str]) -> dict[str, Any]:
        """Atomically merges explicit UPPERCASE vault entries into encrypted vault.enc."""
        with self.lock:
            self._check_autolock()
            if not self.unlocked or not self.active_profile_id:
                raise PermissionError("Unlock a profile with its 6-digit PIN before editing its vault.")
            env_map = dict(self._unlocked_env_cache)
            for k, v in (entries or {}).items():
                clean_k = str(k or "").strip().upper()
                if not clean_k:
                    continue
                if v is None or str(v) == "":
                    env_map.pop(clean_k, None)
                else:
                    env_map[clean_k] = str(v)
            self._persist_active_vault(env_map)
            return self.get_active_vault_summary()

    def delete_vault_keys(self, keys: list[str]) -> dict[str, Any]:
        """Removes specific keys from the active profile's encrypted vault.enc."""
        with self.lock:
            self._check_autolock()
            if not self.unlocked or not self.active_profile_id:
                raise PermissionError("Profile is locked.")
            env_map = dict(self._unlocked_env_cache)
            for k in keys or []:
                env_map.pop(str(k or "").strip().upper(), None)
            self._persist_active_vault(env_map)
            return self.get_active_vault_summary()

    def get_provider_secret(
        self,
        service_prefix: str = "",
        field: str = "api_key",
        alt_keys: list[str] | None = None,
    ) -> str:
        """Internal-only secret lookup for active unlocked profile; never expose directly over HTTP."""
        with self.lock:
            self._check_autolock()
            if not self.unlocked or not self.active_profile_id:
                return ""
            env_map = self._unlocked_env_cache
            if not env_map:
                return ""
            pfx = re.sub(r"[^A-Z0-9_]+", "_", (service_prefix or "").strip().upper()).strip("_")
            fld = (field or "api_key").strip().lower()
            candidates: list[str] = []
            if pfx:
                if fld in ("api_key", "key"):
                    candidates.extend([f"{pfx}_API_KEY", f"{pfx}_TOKEN"])
                elif fld == "token":
                    candidates.extend([f"{pfx}_TOKEN", f"{pfx}_API_KEY", f"{pfx}_ACCESS_TOKEN"])
                elif fld in ("password", "pass"):
                    candidates.extend([f"{pfx}_PASSWORD", f"{pfx}_PASS", f"{pfx}_SECRET"])
                elif fld in ("username", "user", "email"):
                    candidates.extend([f"{pfx}_USERNAME", f"{pfx}_USER", f"{pfx}_EMAIL", f"{pfx}_LOGIN"])
                else:
                    candidates.append(f"{pfx}_{fld.upper()}")
            for ak in alt_keys or []:
                ak_up = str(ak or "").strip().upper()
                if ak_up and ak_up not in candidates:
                    candidates.append(ak_up)
            for k in candidates:
                val = str(env_map.get(k) or "").strip()
                if val:
                    return val
            return ""

    def get_service_auth_status(
        self,
        service_prefix: str = "",
        *,
        domains: list[str] | None = None,
        alt_prefixes: list[str] | None = None,
    ) -> dict[str, Any]:
        """Returns masked non-secret credential readiness metadata for a provider or its domains."""
        with self.lock:
            self._check_autolock()
            pfx = re.sub(r"[^A-Z0-9_]+", "_", (service_prefix or "").strip().upper()).strip("_")
            if not self.unlocked or not self.active_profile_id:
                return {
                    "auth_status": "locked",
                    "matched_service": pfx,
                    "masked_label": "",
                    "fields": [],
                    "auth_ready": False,
                }
            env_map = self._unlocked_env_cache
            grouped = self._group_credentials(env_map)
            by_svc = {str(g.get("service") or "").upper(): g for g in grouped}
            matched: dict[str, Any] | None = None
            for cand in [pfx, *[str(a or "").strip().upper() for a in (alt_prefixes or []) if str(a or "").strip()]]:
                if cand and cand in by_svc:
                    matched = by_svc[cand]
                    break
            if matched is None and domains:
                clean_doms = [_extract_host(d) or str(d or "").strip().lower().removeprefix("www.") for d in domains if str(d or "").strip()]
                for svc_name, g in by_svc.items():
                    allowed_h = self._allowed_hosts_for_prefix(svc_name, env_map)
                    if any(host_matches_allowed(d, ah) or host_matches_allowed(ah, d) for d in clean_doms for ah in allowed_h if d and ah):
                        matched = g
                        break
            if not matched:
                return {
                    "auth_status": "none",
                    "matched_service": pfx,
                    "masked_label": "",
                    "fields": [],
                    "auth_ready": False,
                }
            svc_key = str(matched.get("service") or pfx)
            has_api_key = bool(matched.get("has_api_key"))
            has_pwd = bool(matched.get("has_password"))
            has_tok = bool(matched.get("has_token"))
            has_cookie = bool(matched.get("has_cookie"))
            user_val = str(matched.get("username") or "").strip()
            masked_lbl = ""
            if has_api_key or (has_tok and not user_val and not has_pwd):
                raw_sec = str(env_map.get(f"{svc_key}_API_KEY") or env_map.get(f"{svc_key}_TOKEN") or "")
                masked_lbl = f"{raw_sec[:4]}...{raw_sec[-4:]}" if len(raw_sec) >= 10 else ("***" if raw_sec else "")
                status = "api_key" if has_api_key else "token_or_cookie"
            elif has_pwd or user_val:
                masked_lbl = user_val or "saved login"
                status = "login"
            elif has_cookie or has_tok:
                masked_lbl = "session cookie/token"
                status = "token_or_cookie"
            else:
                status = "none"
            return {
                "auth_status": status,
                "matched_service": svc_key,
                "masked_label": masked_lbl,
                "fields": list(matched.get("fields") or []),
                "auth_ready": status != "none",
            }

    # ── Exact-Host Credential Matching (Section 2.3) ─────────────────────
    def _allowed_hosts_for_prefix(self, prefix: str, env_map: dict[str, str]) -> list[str]:
        hosts: list[str] = []
        raw_url = env_map.get(f"{prefix}_URL") or env_map.get(f"{prefix}_DOMAIN") or ""
        if raw_url:
            h = _extract_host(raw_url)
            if h:
                hosts.append(h)
        for alias in KNOWN_SERVICE_ALIASES.get(prefix, []):
            ah = alias.lower().rstrip(".")
            if ah and ah not in hosts:
                hosts.append(ah)
        return hosts

    def find_credentials_for_target(self, url_or_host: str) -> dict[str, str] | None:
        """
        Checks v2 `logins` (primary exact-host / www.-stripped matches only; never subdomains)
        first, then falls back to legacy flat `secrets`.
        Search queries and non-URLs never match credentials.
        """
        with self.lock:
            self._check_autolock()
            if not self.unlocked or not self.active_profile_id:
                return None

            page_host = _extract_host(url_or_host)
            if not page_host:
                return None

            primary_matches: list[tuple[tuple[int, float, int, str, str], dict[str, Any]]] = []
            for entry in self._unlocked_logins_cache:
                tier, quality = _match_login_against_page(url_or_host, entry)
                if tier == "primary":
                    sort_key = (
                        -quality,
                        -float(entry.get("last_used_at") or 0.0),
                        -int(entry.get("times_used") or 0),
                        str(entry.get("title") or "").lower(),
                        str(entry.get("username") or "").lower(),
                    )
                    primary_matches.append((sort_key, entry))
            if primary_matches:
                primary_matches.sort(key=lambda item: item[0])
                best = primary_matches[0][1]
                self.touch_activity()
                return {
                    "service": str(best.get("title") or page_host),
                    "login_id": str(best.get("id") or ""),
                    "matched_host": page_host,
                    "username": str(best.get("username") or ""),
                    "password": str(best.get("password") or ""),
                    "token": "",
                    "cookie": "",
                    "imap_host": "",
                    "url": str((best.get("origins") or [""])[0] or ""),
                    "matched_from": "logins",
                }

            env_map = self._unlocked_env_cache
            if not env_map:
                return None

            prefixes: set[str] = set()
            for k in env_map:
                k_up = k.upper()
                for sfx in ("_USERNAME", "_USER", "_EMAIL", "_PASSWORD", "_PASS", "_TOKEN", "_API_KEY", "_COOKIE", "_URL", "_DOMAIN"):
                    if k_up.endswith(sfx) and len(k_up) > len(sfx):
                        prefixes.add(k_up[: -len(sfx)])

            matched_prefix: str | None = None
            for pfx in sorted(prefixes):
                allowed_hosts = self._allowed_hosts_for_prefix(pfx, env_map)
                if any(host_matches_allowed(page_host, ah) for ah in allowed_hosts):
                    matched_prefix = pfx
                    break

            if not matched_prefix:
                return None

            self.touch_activity()
            username = (
                env_map.get(f"{matched_prefix}_USERNAME")
                or env_map.get(f"{matched_prefix}_USER")
                or env_map.get(f"{matched_prefix}_EMAIL")
                or env_map.get(f"{matched_prefix}_LOGIN")
                or ""
            )
            password = (
                env_map.get(f"{matched_prefix}_PASSWORD")
                or env_map.get(f"{matched_prefix}_PASS")
                or env_map.get(f"{matched_prefix}_SECRET")
                or ""
            )
            token = (
                env_map.get(f"{matched_prefix}_TOKEN")
                or env_map.get(f"{matched_prefix}_API_KEY")
                or ""
            )
            cookie = env_map.get(f"{matched_prefix}_COOKIE") or ""
            imap_host = env_map.get(f"{matched_prefix}_IMAP_HOST") or ""
            service_url = env_map.get(f"{matched_prefix}_URL") or ""

            return {
                "service": matched_prefix,
                "matched_host": page_host,
                "username": username,
                "password": password,
                "token": token,
                "cookie": cookie,
                "imap_host": imap_host,
                "url": service_url,
                "matched_from": "secrets",
            }

    # ── v2 Web Logins, PSL Matching, Re-auth & Never-Save ─────────────────────
    def is_never_saved(self, url_or_origin: str) -> bool:
        """Returns True iff the page's exact host/origin is in `never_save`."""
        with self.lock:
            self._check_autolock()
            if not self.unlocked or not self.active_profile_id:
                return False
            p_scheme, p_host, p_port = _parse_origin_parts(url_or_origin)
            if not p_host:
                return False
            for ns in self._unlocked_never_save_cache:
                n_scheme, n_host, n_port = _parse_origin_parts(ns)
                if not n_host:
                    continue
                if n_scheme and p_scheme and n_scheme != p_scheme:
                    continue
                if n_port is not None and p_port is not None and n_port != p_port:
                    continue
                if n_host == p_host:
                    return True
            return False

    def match_logins(self, url: str) -> dict[str, Any]:
        """Returns primary + PSL-related login matches for `url` WITHOUT secret passwords."""
        with self.lock:
            self._check_autolock()
            clean_url = (url or "").strip()
            p_scheme, p_host, _p_port = _parse_origin_parts(clean_url)
            canonical_orig = canonicalize_origin_entry(clean_url)
            etld1 = etld_plus_1(p_host) if p_host else None
            if not self.unlocked or not self.active_profile_id:
                return {
                    "ok": True,
                    "unlocked": False,
                    "url": clean_url,
                    "origin": canonical_orig,
                    "host": p_host,
                    "etld_plus_1": etld1,
                    "never_saved": False,
                    "primary": [],
                    "related": [],
                }
            if not p_host:
                return {
                    "ok": True,
                    "unlocked": True,
                    "url": clean_url,
                    "origin": "",
                    "host": "",
                    "etld_plus_1": None,
                    "never_saved": False,
                    "primary": [],
                    "related": [],
                }

            primary_ranked: list[tuple[tuple[int, float, int, str, str], dict[str, Any]]] = []
            related_ranked: list[tuple[tuple[int, float, int, str, str], dict[str, Any]]] = []
            for entry in self._unlocked_logins_cache:
                tier, quality = _match_login_against_page(clean_url, entry)
                if not tier:
                    continue
                sort_key = (
                    -quality,
                    -float(entry.get("last_used_at") or 0.0),
                    -int(entry.get("times_used") or 0),
                    str(entry.get("title") or "").lower(),
                    str(entry.get("username") or "").lower(),
                )
                meta = sanitize_login_metadata(entry)
                meta["match_tier"] = tier
                if tier == "primary":
                    primary_ranked.append((sort_key, meta))
                else:
                    related_ranked.append((sort_key, meta))

            primary_ranked.sort(key=lambda it: it[0])
            related_ranked.sort(key=lambda it: it[0])
            legacy_available = False
            if not primary_ranked and not related_ranked:
                try:
                    legacy_hit = self.find_credentials_for_target(clean_url)
                    legacy_available = bool(legacy_hit and (legacy_hit.get("username") or legacy_hit.get("password")))
                except Exception:
                    legacy_available = False
            return {
                "ok": True,
                "unlocked": True,
                "url": clean_url,
                "origin": canonical_orig,
                "host": p_host,
                "etld_plus_1": etld1,
                "never_saved": self.is_never_saved(clean_url),
                "primary": [it[1] for it in primary_ranked],
                "related": [it[1] for it in related_ranked],
                "legacy_available": legacy_available,
            }

    def list_logins(self, *, query: str = "", origin: str = "", sort: str = "recent") -> dict[str, Any]:
        """Lists stored login metadata (NO password values)."""
        with self.lock:
            self._check_autolock()
            if not self.unlocked or not self.active_profile_id:
                raise PermissionError("Profile is locked.")
            q = (query or "").strip().lower()
            orig_filter = (origin or "").strip().lower()
            items: list[dict[str, Any]] = []
            for entry in self._unlocked_logins_cache:
                if orig_filter:
                    tier, _ = _match_login_against_page(orig_filter, entry)
                    if not tier:
                        continue
                if q:
                    hay = " ".join(
                        [
                            str(entry.get("title") or ""),
                            str(entry.get("username") or ""),
                            " ".join(str(o) for o in (entry.get("origins") or [])),
                        ]
                    ).lower()
                    if q not in hay:
                        continue
                items.append(sanitize_login_metadata(entry))

            if sort == "alpha":
                items.sort(key=lambda x: (x["title"].lower(), x["username"].lower()))
            elif sort == "most_used":
                items.sort(key=lambda x: (-int(x.get("times_used") or 0), -float(x.get("last_used_at") or 0.0), x["title"].lower()))
            else:
                items.sort(
                    key=lambda x: (
                        -max(float(x.get("last_used_at") or 0.0), float(x.get("updated_at") or 0.0)),
                        x["title"].lower(),
                    )
                )
            reauth_rem = max(0.0, self._reauth_valid_until - time.time())
            return {
                "ok": True,
                "logins": items,
                "never_save": list(self._unlocked_never_save_cache),
                "reauth_grace_seconds": round(reauth_rem, 1),
            }

    def get_login_metadata(self, login_id: str) -> dict[str, Any]:
        with self.lock:
            self._check_autolock()
            if not self.unlocked or not self.active_profile_id:
                raise PermissionError("Profile is locked.")
            lid = (login_id or "").strip()
            entry = next((e for e in self._unlocked_logins_cache if str(e.get("id")) == lid), None)
            if not entry:
                raise KeyError("Login not found.")
            return sanitize_login_metadata(entry)

    def create_login(
        self,
        *,
        title: str = "",
        origins: list[str] | str = "",
        username: str = "",
        password: str = "",
        notes: str = "",
    ) -> dict[str, Any]:
        with self.lock:
            self._check_autolock()
            if not self.unlocked or not self.active_profile_id:
                raise PermissionError("Unlock a profile with its 6-digit PIN before saving logins.")
            if not password:
                raise ValueError("Password is required.")
            now_ts = time.time()
            raw_origins = [origins] if isinstance(origins, str) else list(origins or [])
            norm_origins: list[str] = []
            for o in raw_origins:
                c = canonicalize_origin_entry(str(o or ""))
                if c and c not in norm_origins:
                    norm_origins.append(c)
            if not norm_origins:
                raise ValueError("At least one valid website origin or hostname is required.")

            entry = _normalize_login_entry(
                {
                    "id": str(uuid.uuid4()),
                    "title": (title or "").strip(),
                    "origins": norm_origins,
                    "username": (username or "").strip(),
                    "password": str(password),
                    "notes": str(notes or ""),
                    "created_at": now_ts,
                    "updated_at": now_ts,
                    "last_used_at": 0.0,
                    "times_used": 0,
                    "history": [],
                },
                now=now_ts,
            )
            next_logins = [dict(e) for e in self._unlocked_logins_cache]
            next_logins.append(entry)
            self._persist_active_vault(dict(self._unlocked_env_cache), logins=next_logins)
            return {"ok": True, "login": sanitize_login_metadata(entry)}

    def update_login(
        self,
        login_id: str,
        *,
        title: str | None = None,
        origins: list[str] | str | None = None,
        username: str | None = None,
        password: str | None = None,
        notes: str | None = None,
        clear_needs_review: bool = True,
    ) -> dict[str, Any]:
        with self.lock:
            self._check_autolock()
            if not self.unlocked or not self.active_profile_id:
                raise PermissionError("Profile is locked.")
            lid = (login_id or "").strip()
            idx = next((i for i, e in enumerate(self._unlocked_logins_cache) if str(e.get("id")) == lid), -1)
            if idx < 0:
                raise KeyError("Login not found.")
            now_ts = time.time()
            cur = dict(self._unlocked_logins_cache[idx])
            if title is not None and title.strip():
                cur["title"] = title.strip()
            if username is not None:
                cur["username"] = username.strip()
            if notes is not None:
                cur["notes"] = str(notes)
            if origins is not None:
                raw_origins = [origins] if isinstance(origins, str) else list(origins or [])
                norm_origins: list[str] = []
                for o in raw_origins:
                    c = canonicalize_origin_entry(str(o or ""))
                    if c and c not in norm_origins:
                        norm_origins.append(c)
                if not norm_origins:
                    raise ValueError("At least one valid website origin or hostname is required.")
                cur["origins"] = norm_origins
            if password is not None and password != "" and str(password) != str(cur.get("password") or ""):
                old_pw = str(cur.get("password") or "")
                hist = list(cur.get("history") or [])
                if old_pw:
                    hist.insert(0, {"password": old_pw, "changed_at": now_ts})
                cur["history"] = _normalize_login_history(hist)
                cur["password"] = str(password)
            if clear_needs_review:
                cur.pop("needs_review", None)
            cur["updated_at"] = now_ts
            updated_entry = _normalize_login_entry(cur, now=now_ts)
            next_logins = [dict(e) for e in self._unlocked_logins_cache]
            next_logins[idx] = updated_entry
            self._persist_active_vault(dict(self._unlocked_env_cache), logins=next_logins)
            return {"ok": True, "login": sanitize_login_metadata(updated_entry)}

    def delete_login(self, login_id: str) -> dict[str, Any]:
        with self.lock:
            self._check_autolock()
            if not self.unlocked or not self.active_profile_id:
                raise PermissionError("Profile is locked.")
            lid = (login_id or "").strip()
            next_logins = [dict(e) for e in self._unlocked_logins_cache if str(e.get("id")) != lid]
            if len(next_logins) == len(self._unlocked_logins_cache):
                raise KeyError("Login not found.")
            self._persist_active_vault(dict(self._unlocked_env_cache), logins=next_logins)
            return {"ok": True, "deleted_id": lid, "logins_count": len(next_logins)}

    def verify_reauth(self, pin: str) -> dict[str, Any]:
        """Verifies the active profile's PIN against `vault.enc` and opens a 60 s RAM-only reveal grace window."""
        clean_pin = (pin or "").strip()
        if not PIN_REGEX.match(clean_pin):
            raise ValueError("PIN must be exactly 6 digits.")
        with self.lock:
            self._check_autolock()
            if not self.unlocked or not self.active_profile_id:
                raise PermissionError("Profile is locked.")
            reg = self._load_registry()
            target = next((p for p in reg.get("profiles", []) if p.get("id") == self.active_profile_id), None)
            if not target:
                raise ValueError("Active profile not found.")
            self._decrypt_profile_vault_v2(
                reg, target, self.active_profile_id, clean_pin, migrate_and_backup=False
            )
            self._sync_lockout_state(target, self.active_profile_id, 0, 0.0)
            self._save_registry(reg)
            self.touch_activity()
            self._reauth_valid_until = time.time() + 60.0
            return {"ok": True, "reauth_grace_seconds": 60.0}

    def has_valid_reauth(self) -> bool:
        with self.lock:
            self._check_autolock()
            if not self.unlocked or not self.active_profile_id:
                return False
            return time.time() < self._reauth_valid_until

    def reveal_login_secret(self, login_id: str, *, pin: str = "", include_history: bool = True) -> dict[str, Any]:
        """Returns the secret password (and history if requested) ONLY after PIN verification or 60 s re-auth grace."""
        with self.lock:
            self._check_autolock()
            if not self.unlocked or not self.active_profile_id:
                raise PermissionError("Profile is locked.")
            clean_pin = (pin or "").strip()
            if clean_pin:
                self.verify_reauth(clean_pin)
            elif time.time() >= self._reauth_valid_until:
                raise PermissionError("Re-authentication required.")
            self.touch_activity()
            lid = (login_id or "").strip()
            entry = next((e for e in self._unlocked_logins_cache if str(e.get("id")) == lid), None)
            if not entry:
                raise KeyError("Login not found.")
            out: dict[str, Any] = {
                "ok": True,
                "id": lid,
                "password": str(entry.get("password") or ""),
                "reauth_grace_seconds": round(max(0.0, self._reauth_valid_until - time.time()), 1),
            }
            if include_history:
                out["history"] = [
                    {"password": str(h.get("password") or ""), "changed_at": float(h.get("changed_at") or 0.0)}
                    for h in (entry.get("history") or [])
                    if isinstance(h, dict) and h.get("password")
                ]
            return out

    def get_login_fill_payload(self, url: str, login_id: str | None = None) -> dict[str, Any]:
        """
        Native-only fill lookup for `POST /passwords/fill_payload`.
        If `login_id` is provided, checks URL compatibility (primary or related) before returning credentials.
        If `login_id` is omitted, only returns a primary match (or legacy `secrets` fallback) -- never auto-selects subdomains.
        """
        with self.lock:
            self._check_autolock()
            if not self.unlocked or not self.active_profile_id:
                raise PermissionError("Profile is locked.")
            clean_url = (url or "").strip()
            _p_scheme, p_host, _p_port = _parse_origin_parts(clean_url)
            if not p_host:
                raise ValueError("Valid HTTP/HTTPS target URL is required.")

            chosen_idx = -1
            chosen_tier = ""
            if login_id:
                lid = str(login_id).strip()
                for idx, entry in enumerate(self._unlocked_logins_cache):
                    if str(entry.get("id")) == lid:
                        tier, _ = _match_login_against_page(clean_url, entry)
                        if not tier:
                            raise PermissionError("Origin mismatch: login does not match target URL.")
                        chosen_idx = idx
                        chosen_tier = tier
                        break
                if chosen_idx < 0:
                    raise KeyError("Login not found.")
            else:
                best_key: tuple[int, float, int, str, str] | None = None
                for idx, entry in enumerate(self._unlocked_logins_cache):
                    tier, quality = _match_login_against_page(clean_url, entry)
                    if tier != "primary":
                        continue
                    sk = (
                        -quality,
                        -float(entry.get("last_used_at") or 0.0),
                        -int(entry.get("times_used") or 0),
                        str(entry.get("title") or "").lower(),
                        str(entry.get("username") or "").lower(),
                    )
                    if best_key is None or sk < best_key:
                        best_key = sk
                        chosen_idx = idx
                        chosen_tier = "primary"

            if chosen_idx >= 0:
                now_ts = time.time()
                next_logins = [dict(e) for e in self._unlocked_logins_cache]
                entry = dict(next_logins[chosen_idx])
                entry["last_used_at"] = now_ts
                entry["times_used"] = int(entry.get("times_used") or 0) + 1
                next_logins[chosen_idx] = entry
                self._persist_active_vault(
                    dict(self._unlocked_env_cache),
                    meta_ts=_normalize_meta_ts(self._unlocked_meta_ts_cache),
                    logins=next_logins,
                )
                return {
                    "ok": True,
                    "login_id": str(entry.get("id") or ""),
                    "title": str(entry.get("title") or ""),
                    "username": str(entry.get("username") or ""),
                    "password": str(entry.get("password") or ""),
                    "match_tier": chosen_tier,
                }

            # Fallback to legacy secrets (exact host match only)
            legacy = self.find_credentials_for_target(clean_url)
            if legacy and (legacy.get("username") or legacy.get("password")):
                return {
                    "ok": True,
                    "login_id": "",
                    "title": str(legacy.get("service") or p_host),
                    "username": str(legacy.get("username") or ""),
                    "password": str(legacy.get("password") or ""),
                    "match_tier": "legacy_secret",
                }
            raise KeyError("No matching credential for URL.")

    def add_never_save(self, origin_or_url: str) -> dict[str, Any]:
        with self.lock:
            self._check_autolock()
            if not self.unlocked or not self.active_profile_id:
                raise PermissionError("Profile is locked.")
            host = _normalize_never_save_host(origin_or_url)
            if not host:
                raise ValueError("Valid hostname or origin is required.")
            next_ns = list(self._unlocked_never_save_cache)
            if host not in next_ns:
                next_ns.append(host)
                self._persist_active_vault(dict(self._unlocked_env_cache), never_save=next_ns)
            return {"ok": True, "added": host, "never_save": list(self._unlocked_never_save_cache)}

    def remove_never_save(self, origin_or_url: str) -> dict[str, Any]:
        with self.lock:
            self._check_autolock()
            if not self.unlocked or not self.active_profile_id:
                raise PermissionError("Profile is locked.")
            host = _normalize_never_save_host(origin_or_url)
            next_ns = [h for h in self._unlocked_never_save_cache if h != host]
            if len(next_ns) != len(self._unlocked_never_save_cache):
                self._persist_active_vault(dict(self._unlocked_env_cache), never_save=next_ns)
            return {"ok": True, "removed": host, "never_save": list(self._unlocked_never_save_cache)}

    # ── M2: RAM Pending Capture Staging, Password Generator & CSV Export ──────
    PENDING_TTL_SECONDS = 300.0
    PENDING_MAX_SLOTS = 8

    @staticmethod
    def _sanitize_pending_item(item: dict[str, Any]) -> dict[str, Any]:
        return {
            "pending_id": str(item.get("pending_id") or ""),
            "origin": str(item.get("origin") or ""),
            "host": str(item.get("host") or ""),
            "title": str(item.get("title") or ""),
            "username": str(item.get("username") or ""),
            "mode": str(item.get("mode") or "save"),
            "source": str(item.get("source") or "capture"),
            "matching_login_id": str(item.get("matching_login_id") or ""),
            "existing_candidates": list(item.get("existing_candidates") or []),
            "created_at": float(item.get("created_at") or 0.0),
            "expires_at": float(item.get("expires_at") or 0.0),
            "locked": bool(item.get("locked", False)),
        }

    def _prune_pending_locked(self) -> None:
        now = time.time()
        self._pending_items = [
            it for it in self._pending_items if float(it.get("expires_at") or 0.0) > now
        ]
        if self._locked_pending_slot is not None and float(self._locked_pending_slot.get("expires_at") or 0.0) <= now:
            self._locked_pending_slot = None

    def _classify_pending_against_unlocked(
        self,
        *,
        origin: str,
        username: str,
        password: str,
        title: str,
        source: str,
    ) -> tuple[str | None, str, list[dict[str, Any]]]:
        """
        Determines capture mode while unlocked:
          - Returns `('ignore_never_save', '', [])` or `('ignore_unchanged', '', [])`
          - Or `('update', login_id, [candidates...])` / `('update_or_save', login_id, [candidates...])` / `('save', '', [])`.
        """
        if self.is_never_saved(origin):
            return "ignore_never_save", "", []

        p_scheme, p_host, p_port = _parse_origin_parts(origin)
        p_bare = _strip_www(p_host)
        matches: list[dict[str, Any]] = []
        for entry in self._unlocked_logins_cache:
            tier, _ = _match_login_against_page(origin, entry)
            if tier == "primary":
                matches.append(entry)

        clean_user = (username or "").strip()
        # Same username check
        if clean_user:
            for m in matches:
                if str(m.get("username") or "").strip().lower() == clean_user.lower():
                    if str(m.get("password") or "") == password:
                        return "ignore_unchanged", str(m["id"]), []
                    return "update", str(m["id"]), [sanitize_login_metadata(m)]
        elif not clean_user and source == "capture" and len(matches) == 1:
            if str(matches[0].get("password") or "") == password:
                return "ignore_unchanged", str(matches[0]["id"]), []

        # Different username(s) already stored for same primary origin
        if matches:
            cands = [sanitize_login_metadata(m) for m in matches]
            if not clean_user and len(matches) == 1:
                return "update", str(matches[0]["id"]), cands
            return "update_or_save", str(matches[0]["id"]), cands

        _ = p_scheme, p_bare, p_port, title
        return "save", "", []

    def _promote_locked_pending_slot(self) -> None:
        with self._pending_lock:
            self._prune_pending_locked()
            slot = self._locked_pending_slot
            self._locked_pending_slot = None
            if not slot or not self.unlocked or not self.active_profile_id:
                return
            self.stage_pending_login(
                origin=str(slot.get("origin") or ""),
                title=str(slot.get("title") or ""),
                username=str(slot.get("username") or ""),
                password=str(slot.get("password") or ""),
                source=str(slot.get("source") or "capture"),
            )

    def stage_pending_login(
        self,
        *,
        origin: str,
        title: str = "",
        username: str = "",
        password: str = "",
        source: str = "capture",
    ) -> dict[str, Any]:
        """
        Native-only capture/generated staging in RAM (TTL 5 min, cap 8, plus 1 locked slot).
        Never writes to disk or SQLite until explicit user commit.
        """
        clean_origin = canonicalize_origin_entry(origin)
        if not clean_origin or not (clean_origin.startswith("http://") or clean_origin.startswith("https://")):
            raise ValueError("Valid HTTP or HTTPS origin is required.")
        pw_val = str(password or "")
        if not pw_val:
            raise ValueError("Non-empty password is required.")
        _scheme, host, _port = _parse_origin_parts(clean_origin)
        clean_user = (username or "").strip()
        clean_title = (title or "").strip() or _strip_www(host) or host
        clean_source = "generated" if str(source or "").strip().lower() == "generated" else "capture"
        now_ts = time.time()

        with self.lock, self._pending_lock:
            self._check_autolock()
            self._prune_pending_locked()

            if not self.unlocked or not self.active_profile_id:
                slot = {
                    "pending_id": f"pend_{uuid.uuid4().hex[:12]}",
                    "origin": clean_origin,
                    "host": host,
                    "title": clean_title,
                    "username": clean_user,
                    "password": pw_val,
                    "mode": "save",
                    "source": clean_source,
                    "matching_login_id": "",
                    "existing_candidates": [],
                    "created_at": now_ts,
                    "expires_at": now_ts + self.PENDING_TTL_SECONDS,
                    "locked": True,
                }
                self._locked_pending_slot = slot
                return {
                    "ok": True,
                    "staged": True,
                    "locked": True,
                    "pending": self._sanitize_pending_item(slot),
                }

            self.touch_activity()
            mode, match_id, cands = self._classify_pending_against_unlocked(
                origin=clean_origin,
                username=clean_user,
                password=pw_val,
                title=clean_title,
                source=clean_source,
            )
            if mode == "ignore_never_save":
                return {"ok": True, "staged": False, "ignored": True, "reason": "never_save"}
            if mode == "ignore_unchanged":
                return {"ok": True, "staged": False, "ignored": True, "reason": "unchanged"}

            # Dedup/replace existing pending slot with same (origin, username)
            for idx, existing in enumerate(self._pending_items):
                if (
                    existing.get("origin") == clean_origin
                    and str(existing.get("username") or "").lower() == clean_user.lower()
                ):
                    existing["password"] = pw_val
                    existing["title"] = clean_title
                    existing["mode"] = mode or "save"
                    existing["source"] = clean_source
                    existing["matching_login_id"] = match_id
                    existing["existing_candidates"] = cands
                    existing["expires_at"] = now_ts + self.PENDING_TTL_SECONDS
                    item = self._pending_items.pop(idx)
                    self._pending_items.append(item)
                    return {
                        "ok": True,
                        "staged": True,
                        "locked": False,
                        "pending": self._sanitize_pending_item(item),
                    }

            if len(self._pending_items) >= self.PENDING_MAX_SLOTS:
                self._pending_items = self._pending_items[-(self.PENDING_MAX_SLOTS - 1) :]

            item = {
                "pending_id": f"pend_{uuid.uuid4().hex[:12]}",
                "origin": clean_origin,
                "host": host,
                "title": clean_title,
                "username": clean_user,
                "password": pw_val,
                "mode": mode or "save",
                "source": clean_source,
                "matching_login_id": match_id,
                "existing_candidates": cands,
                "created_at": now_ts,
                "expires_at": now_ts + self.PENDING_TTL_SECONDS,
                "locked": False,
            }
            self._pending_items.append(item)
            return {
                "ok": True,
                "staged": True,
                "locked": False,
                "pending": self._sanitize_pending_item(item),
            }

    def list_pending(self) -> dict[str, Any]:
        with self.lock, self._pending_lock:
            self._check_autolock()
            self._prune_pending_locked()
            items = [self._sanitize_pending_item(it) for it in self._pending_items]
            locked_item = (
                self._sanitize_pending_item(self._locked_pending_slot)
                if self._locked_pending_slot is not None
                else None
            )
            return {
                "ok": True,
                "unlocked": bool(self.unlocked and self.active_profile_id),
                "pending": items,
                "locked_slot": locked_item,
            }

    def commit_pending(
        self,
        pending_id: str,
        *,
        username: str | None = None,
        title: str | None = None,
        create_new: bool = False,
        login_id: str | None = None,
    ) -> dict[str, Any]:
        with self.lock, self._pending_lock:
            self._check_autolock()
            if not self.unlocked or not self.active_profile_id:
                raise PermissionError("Unlock the vault before saving pending credentials.")
            self._prune_pending_locked()
            pid = (pending_id or "").strip()
            idx = next((i for i, it in enumerate(self._pending_items) if it.get("pending_id") == pid), -1)
            if idx < 0:
                raise KeyError("Pending login capture expired or not found.")
            item = self._pending_items.pop(idx)
            eff_user = item["username"] if username is None else str(username).strip()
            eff_title = (item["title"] if title is None else str(title).strip()) or item["title"]
            target_login_id = (login_id or "").strip() or (item.get("matching_login_id") or "")

            if not create_new and target_login_id and item.get("mode") in ("update", "update_or_save"):
                upd = self.update_login(
                    target_login_id,
                    title=eff_title,
                    username=eff_user if eff_user else None,
                    password=item["password"],
                )
                return {"ok": True, "action": "updated", **upd}

            created = self.create_login(
                title=eff_title,
                origins=[item["origin"]],
                username=eff_user,
                password=item["password"],
            )
            return {"ok": True, "action": "created", **created}

    def dismiss_pending(self, pending_id: str) -> dict[str, Any]:
        with self._pending_lock:
            self._prune_pending_locked()
            pid = (pending_id or "").strip()
            before = len(self._pending_items)
            self._pending_items = [it for it in self._pending_items if it.get("pending_id") != pid]
            removed_locked = False
            if self._locked_pending_slot and self._locked_pending_slot.get("pending_id") == pid:
                self._locked_pending_slot = None
                removed_locked = True
            return {
                "ok": True,
                "dismissed": (len(self._pending_items) < before) or removed_locked,
                "pending_id": pid,
            }

    def never_save_pending(self, pending_id: str = "", origin: str = "") -> dict[str, Any]:
        with self.lock, self._pending_lock:
            self._check_autolock()
            if not self.unlocked or not self.active_profile_id:
                raise PermissionError("Profile is locked.")
            self._prune_pending_locked()
            eff_origin = (origin or "").strip()
            pid = (pending_id or "").strip()
            if pid:
                for i, it in enumerate(self._pending_items):
                    if it.get("pending_id") == pid:
                        eff_origin = eff_origin or str(it.get("origin") or "")
                        self._pending_items.pop(i)
                        break
            if not eff_origin:
                raise ValueError("Origin or pending_id is required.")
            res = self.add_never_save(eff_origin)
            return {**res, "dismissed_id": pid}

    @staticmethod
    def score_password_strength(password: str) -> dict[str, Any]:
        pw = str(password or "")
        if not pw:
            return {"score": 0, "label": "weak", "entropy_bits": 0}
        pool = 0
        if any("a" <= c <= "z" for c in pw):
            pool += 26
        if any("A" <= c <= "Z" for c in pw):
            pool += 26
        if any("0" <= c <= "9" for c in pw):
            pool += 10
        if any(not c.isalnum() for c in pw):
            pool += 32
        pool = max(pool, 10)
        import math

        bits = round(len(pw) * math.log2(pool))
        # Penalty for repeated single char or tiny length
        unique_ratio = len(set(pw)) / max(1, len(pw))
        eff_bits = int(bits * min(1.0, unique_ratio + 0.35))
        if len(pw) < 8 or eff_bits < 36:
            score, label = 0, "weak"
        elif eff_bits < 52:
            score, label = 1, "fair"
        elif eff_bits < 72:
            score, label = 2, "good"
        elif eff_bits < 96:
            score, label = 3, "strong"
        else:
            score, label = 4, "excellent"
        return {"score": score, "label": label, "entropy_bits": eff_bits}

    _PASSPHRASE_WORDS: tuple[str, ...] = (
        "acorn", "agate", "alder", "amber", "anchor", "anise", "apricot", "arbor",
        "aspen", "atlas", "aurora", "badger", "bamboo", "banjo", "banyan", "barley",
        "basalt", "beacon", "beech", "birch", "bison", "bloom", "boulder", "bramble",
        "breeze", "briar", "bronze", "brook", "cairn", "camphor", "candle", "canopy",
        "canyon", "caramel", "cardamom", "cascade", "cashew", "cedar", "chalk", "cinder",
        "citron", "clay", "clover", "cobalt", "coconut", "comet", "compass", "copper",
        "coral", "cornet", "cosmos", "crater", "creek", "crest", "crimson", "crocus",
        "crystal", "cypress", "dahlia", "daisy", "dusk", "eagle", "ember", "emerald",
        "enamel", "equinox", "falcon", "fennel", "fern", "fiddle", "fjord", "flax",
        "flint", "fossil", "garnet", "geyser", "ginger", "glacier", "granite", "gravel",
        "harbor", "hazel", "heather", "heron", "hickory", "horizon", "indigo", "iris",
        "ivory", "jade", "jasmine", "jasper", "juniper", "kayak", "kestrel", "kettle",
        "lagoon", "lantern", "larch", "lark", "laurel", "lavender", "lichen", "lilac",
        "linden", "linnet", "lotus", "lupine", "lynx", "magpie", "mahogany", "malachite",
        "mango", "maple", "marble", "marigold", "meadow", "mercury", "mesa", "mica",
        "mint", "mistral", "monarch", "monolith", "moon", "mosaic", "moss", "mulberry",
        "myrtle", "nectar", "nebula", "nettle", "nimbus", "nutmeg", "oak", "oasis",
        "obsidian", "ochre", "olive", "onyx", "opal", "orbit", "orchid", "oriole",
        "osprey", "otter", "paprika", "parchment", "pebble", "pecan", "pelican", "pepper",
        "peridot", "petal", "pewter", "pheasant", "pine", "pistachio", "planet", "plover",
        "plum", "poplar", "poppy", "prism", "pumice", "quail", "quartz", "quill",
        "quince", "radish", "raven", "redwood", "reed", "ridge", "ripple", "river",
        "robin", "rosewood", "rowan", "ruby", "saffron", "sage", "sandstone", "sapphire",
        "sequoia", "shadow", "shell", "sienna", "silver", "slate", "solstice", "sorrel",
        "sparrow", "spruce", "starling", "steel", "stone", "summit", "sundial", "sunflower",
        "sycamore", "tamarind", "tansy", "teapot", "thistle", "thrush", "thyme", "timber",
        "topaz", "torrent", "trillium", "tundra", "tulip", "turquoise", "umber", "valerian",
        "valley", "velvet", "verbena", "vermilion", "violet", "walnut", "waterfall", "willow",
        "wind", "wisteria", "wren", "yarrow", "yew", "zenith", "zephyr", "zinnia",
    )

    def generate_password(
        self,
        *,
        length: int = 20,
        digits: bool = True,
        symbols: bool = True,
        uppercase: bool = True,
        lowercase: bool = True,
        avoid_ambiguous: bool = False,
        mode: str = "random",
        word_count: int = 4,
    ) -> dict[str, Any]:
        clean_mode = (mode or "random").strip().lower()
        if clean_mode == "passphrase":
            wc = max(3, min(8, int(word_count or 4)))
            words = [self._PASSPHRASE_WORDS[secrets.randbelow(len(self._PASSPHRASE_WORDS))] for _ in range(wc)]
            pw = "-".join(words)
            return {
                "ok": True,
                "password": pw,
                "mode": "passphrase",
                "word_count": wc,
                "length": len(pw),
                **self.score_password_strength(pw),
            }

        eff_len = max(8, min(64, int(length or 20)))
        ambiguous = set("0O1lI|`'\"\\")
        pools: list[str] = []
        lo = "abcdefghijkmnpqrstuvwxyz" if avoid_ambiguous else "abcdefghijklmnopqrstuvwxyz"
        up = "ABCDEFGHJKLMNPQRSTUVWXYZ" if avoid_ambiguous else "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        dg = "23456789" if avoid_ambiguous else "0123456789"
        sy = "!@#$%^&*-_=+?" if avoid_ambiguous else "!@#$%^&*()-_=+[]{}:;,.?"
        if lowercase:
            pools.append(lo)
        if uppercase:
            pools.append(up)
        if digits:
            pools.append(dg)
        if symbols:
            pools.append(sy)
        if not pools:
            pools = [lo, up, dg]
        if avoid_ambiguous:
            pools = ["".join(ch for ch in p if ch not in ambiguous) or p for p in pools]

        chars: list[str] = [p[secrets.randbelow(len(p))] for p in pools[:eff_len]]
        combined = "".join(pools)
        while len(chars) < eff_len:
            chars.append(combined[secrets.randbelow(len(combined))])
        # Fisher-Yates shuffle via CSPRNG
        for i in range(len(chars) - 1, 0, -1):
            j = secrets.randbelow(i + 1)
            chars[i], chars[j] = chars[j], chars[i]
        pw = "".join(chars)
        return {
            "ok": True,
            "password": pw,
            "mode": "random",
            "length": len(pw),
            **self.score_password_strength(pw),
        }

    def export_logins_csv(self, *, pin: str = "") -> dict[str, Any]:
        """Plaintext CSV export (`name,url,username,password,note`). Requires explicit re-auth."""
        with self.lock:
            self._check_autolock()
            if not self.unlocked or not self.active_profile_id:
                raise PermissionError("Profile is locked.")
            clean_pin = (pin or "").strip()
            if clean_pin:
                self.verify_reauth(clean_pin)
            elif time.time() >= self._reauth_valid_until:
                raise PermissionError("Re-authentication required.")
            self.touch_activity()
            buf = io.StringIO()
            writer = csv.writer(buf, lineterminator="\n")
            writer.writerow(["name", "url", "username", "password", "note"])
            for entry in self._unlocked_logins_cache:
                origins = entry.get("origins") or []
                writer.writerow(
                    [
                        str(entry.get("title") or ""),
                        str(origins[0] if origins else ""),
                        str(entry.get("username") or ""),
                        str(entry.get("password") or ""),
                        str(entry.get("notes") or ""),
                    ]
                )
            return {
                "ok": True,
                "format": "csv",
                "count": len(self._unlocked_logins_cache),
                "csv": buf.getvalue(),
                "filename": f"{_slugify_profile(self.active_profile_id or 'vault')}-passwords.csv",
            }

    def _get_import_manager(self) -> Any:
        if self._import_manager is None:
            from satz_password_import import PasswordCsvImportManager

            self._import_manager = PasswordCsvImportManager()
        return self._import_manager

    def preview_password_csv_import(self, *, path: str = "", csv_text: str = "") -> dict[str, Any]:
        return self._get_import_manager().preview_import(self, path=path, csv_text=csv_text)

    def commit_password_csv_import(
        self,
        *,
        preview_id: str,
        conflict_policy: str = "skip",
        shred_source: bool = False,
    ) -> dict[str, Any]:
        return self._get_import_manager().commit_import(
            self,
            preview_id=preview_id,
            conflict_policy=conflict_policy,
            shred_source=shred_source,
        )

    def discard_password_csv_import(self, *, preview_id: str) -> dict[str, Any]:
        return self._get_import_manager().discard_import(preview_id=preview_id)

    def extract_with_profile_credentials(self, url: str) -> dict[str, Any] | None:
        """
        Background authenticated extraction for bookmarks/mail using exact-host match.
        """
        creds = self.find_credentials_for_target(url)
        if not creds:
            return None

        service = creds["service"]
        username = creds["username"]
        password = creds["password"]
        token = creds["token"]
        cookie = creds["cookie"]
        imap_host = creds["imap_host"]
        matched_host = creds["matched_host"]

        if not imap_host:
            if service in ("GMAIL", "GOOGLE") or host_matches_allowed(matched_host, "mail.google.com"):
                imap_host = "imap.gmail.com"
            elif service == "OUTLOOK" or host_matches_allowed(matched_host, "outlook.live.com") or host_matches_allowed(matched_host, "outlook.office.com"):
                imap_host = "outlook.office365.com"

        # Section 4.4 (M11): Once an account exists in mail.sqlite for that service/host/email,
        # read from mail.sqlite instead of the 8-email raw IMAP snippet path.
        mail_sqlite_text = self._read_recent_emails_from_mail_sqlite(
            service=service,
            host=imap_host,
            username=username,
            limit=8,
        )
        if mail_sqlite_text:
            return {
                "service": service,
                "username": username,
                "mode": "mail_sqlite",
                "text": mail_sqlite_text,
            }

        if imap_host and username and password:
            imap_text = self._fetch_imap_recent_emails(imap_host, username, password, limit=8)
            if imap_text:
                return {
                    "service": service,
                    "username": username,
                    "mode": "imap",
                    "text": imap_text,
                }

        service_url = str(creds.get("url") or "").strip()
        raw_url_s = str(url or "").strip()
        target_url = raw_url_s if "://" in raw_url_s else service_url
        if token and service_url.lower().startswith("https://") and target_url.lower().startswith("https://"):
            p_target = urllib.parse.urlsplit(target_url)
            p_service = urllib.parse.urlsplit(service_url)
            h_target = (p_target.hostname or "").lower().rstrip(".")
            h_service = (p_service.hostname or "").lower().rstrip(".")
            port_target = p_target.port or 443
            port_service = p_service.port or 443
            if h_target and h_target == h_service and port_target == port_service:
                html_out = self._fetch_authenticated_http(
                    target_url,
                    "",
                    "",
                    token,
                    "",
                    expected_url=service_url,
                )
                if html_out:
                    return {
                        "service": service,
                        "username": username,
                        "mode": "http_auth",
                        "html": html_out,
                    }

        return None

    def _read_recent_emails_from_mail_sqlite(
        self,
        service: str,
        host: str,
        username: str,
        limit: int = 8,
    ) -> str:
        """
        Section 4.4 (M11): Reads recent messages from `profiles/<id>/mail.sqlite` once an account
        exists for that service/email/host, replacing the legacy 8-email live IMAP snippet path.
        """
        import sqlite3

        mail_db = self.get_profile_mail_db_path()
        if not mail_db.exists():
            return ""
        try:
            conn = sqlite3.connect(str(mail_db), timeout=5.0)
            conn.row_factory = sqlite3.Row
            try:
                acct = conn.execute(
                    """
                    SELECT id, email, in_host, vault_prefix
                    FROM accounts
                    WHERE LOWER(vault_prefix) = LOWER(?)
                       OR LOWER(email) = LOWER(?)
                       OR (? != '' AND LOWER(in_host) = LOWER(?))
                    LIMIT 1
                    """,
                    (service, username, host, host),
                ).fetchone()
                if not acct:
                    return ""
                rows = conn.execute(
                    """
                    SELECT id, from_name, from_addr, subject, date, snippet, body_text
                    FROM messages
                    WHERE account_id = ? AND hidden = 0
                    ORDER BY date DESC
                    LIMIT ?
                    """,
                    (acct["id"], limit),
                ).fetchall()
                if not rows:
                    return ""
                blocks: list[str] = [
                    f"[LOCAL MAIL.SQLITE INBOX ({acct['email']} on {acct['in_host']}) - LATEST {len(rows)} EMAILS]"
                ]
                for idx, r in enumerate(rows, 1):
                    sender = f"{r['from_name']} <{r['from_addr']}>".strip() if r["from_name"] else r["from_addr"]
                    snip = (r["snippet"] or r["body_text"] or "").strip()[:500]
                    blocks.append(
                        f"[{idx}] From: {sender} | Subject: {r['subject']} | ID: mail:{r['id']}\n    Snippet: {snip}"
                    )
                return "\n".join(blocks)
            finally:
                conn.close()
        except Exception:
            return ""

    def _fetch_imap_recent_emails(self, host: str, username: str, password: str, limit: int = 8) -> str:
        try:
            ctx = ssl.create_default_context()
            with imaplib.IMAP4_SSL(host, 993, ssl_context=ctx) as mail:
                mail.login(username, password)
                mail.select("INBOX", readonly=True)
                status, data = mail.search(None, "ALL")
                if status != "OK" or not data or not data[0]:
                    return ""
                msg_ids = data[0].split()
                latest_ids = list(reversed(msg_ids[-limit:]))
                extracted_blocks: list[str] = [
                    f"[AUTHENTICATED IMAP INBOX ({username} on {host}) - LATEST {len(latest_ids)} EMAILS]"
                ]
                for idx, mid in enumerate(latest_ids, 1):
                    st, msg_data = mail.fetch(mid, "(RFC822.HEADER BODY.PEEK[TEXT]<0.2500>)")
                    if st != "OK" or not msg_data:
                        continue
                    header_bytes = b""
                    body_bytes = b""
                    for part in msg_data:
                        if isinstance(part, tuple):
                            if b"HEADER" in part[0]:
                                header_bytes = part[1]
                            else:
                                body_bytes = part[1]
                    msg = email.message_from_bytes(header_bytes)
                    subj = _decode_mime_words(msg.get("Subject", "(no subject)"))
                    sender = _decode_mime_words(msg.get("From", ""))
                    date_str = msg.get("Date", "")
                    body_snip = body_bytes.decode("utf-8", errors="ignore").strip()
                    body_snip = re.sub(r"<[^>]+>", " ", body_snip)
                    body_snip = re.sub(r"\s+", " ", body_snip)[:500]
                    extracted_blocks.append(
                        f"[{idx}] From: {sender} | Subject: {subj} | Date: {date_str}\n    Snippet: {body_snip}"
                    )
                return "\n".join(extracted_blocks)
        except Exception as e:
            print(f"[satz-passwords] IMAP fetch note for {host}: {e}", flush=True)
            return ""

    def _fetch_authenticated_http(
        self,
        url: str,
        username: str,
        password: str,
        token: str,
        cookie: str,
        *,
        expected_url: str = "",
    ) -> str:
        """Fetches an explicit HTTPS API-token endpoint strictly on its exact host."""
        del username, password, cookie  # Never transmit form-login passwords or raw cookies in background HTTP fetch.
        clean_token = str(token or "").strip()
        if not clean_token:
            return ""
        clean_url = str(url or "").strip()
        parsed_req = urllib.parse.urlsplit(clean_url)
        if parsed_req.scheme.lower() != "https" or not parsed_req.hostname:
            return ""
        req_host = (parsed_req.hostname or "").lower().rstrip(".")
        req_port = parsed_req.port or 443

        exp_raw = str(expected_url or clean_url).strip()
        parsed_exp = urllib.parse.urlsplit(exp_raw)
        if parsed_exp.scheme.lower() != "https" or not parsed_exp.hostname:
            return ""
        exp_host = (parsed_exp.hostname or "").lower().rstrip(".")
        exp_port = parsed_exp.port or 443
        if req_host != exp_host or req_port != exp_port:
            return ""

        try:
            from satz_providers import validate_safe_url

            validate_safe_url(clean_url, resolve_dns=True)

            class _ExactHostHttpsRedirectHandler(urllib.request.HTTPRedirectHandler):
                def redirect_request(self, req, fp, code, msg, headers_in, newurl):
                    abs_target = urllib.parse.urljoin(req.full_url, str(newurl))
                    p_new = urllib.parse.urlsplit(abs_target)
                    nhost = (p_new.hostname or "").lower().rstrip(".")
                    nport = p_new.port or (443 if p_new.scheme.lower() == "https" else 80)
                    if p_new.scheme.lower() != "https" or nhost != exp_host or nport != exp_port:
                        raise urllib.error.HTTPError(
                            req.full_url,
                            code,
                            "Cross-host or insecure redirect blocked for credentialed request",
                            headers_in,
                            fp,
                        )
                    validate_safe_url(abs_target, resolve_dns=True)
                    return super().redirect_request(req, fp, code, msg, headers_in, abs_target)

            opener = urllib.request.build_opener(_ExactHostHttpsRedirectHandler())
            auth_val = (
                clean_token
                if clean_token.lower().startswith(("bearer ", "token "))
                else f"Bearer {clean_token}"
            )
            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                "Accept": "application/json,text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
                "Authorization": auth_val,
            }

            req = urllib.request.Request(clean_url, headers=headers)
            with opener.open(req, timeout=8) as resp:
                return resp.read(500_000).decode("utf-8", errors="ignore")
        except Exception as e:
            print(f"[satz-passwords] HTTP auth fetch note for {url}: {e}", flush=True)
            return ""
