#!/usr/bin/env python3
"""
Shared Secret, Token, Payment-Card, Prose-Credential, and Path Scrubber for Satz Browser.

Single source of truth used across:
- `sidecar/satz_telemetry.py`
- `sidecar/satz_eval_store.py`
- `sidecar/satz_evals.py`
- `scripts/security_audit.py`
"""

from __future__ import annotations

import re
from typing import Any

PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY-----"
)

API_SECRET_RE = re.compile(
    r"(?:"
    r"AIza[0-9A-Za-z\-_]{20,}|"
    r"ya29\.[0-9A-Za-z\-_.]{12,}|"
    r"1//0[0-9A-Za-z\-_]{16,}|"
    r"eyJ[A-Za-z0-9_-]{6,}\.eyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}|"
    r"AKIA[0-9A-Z]{16}|"
    r"ASIA[0-9A-Z]{16}|"
    r"xox[baprs]-[0-9A-Za-z-]{10,}|"
    r"xapp-\d+-[0-9A-Za-z-]+|"
    r"sk-(?:ant-|proj-|svcacct-)?[0-9A-Za-z\-_]{16,}|"
    r"sk_live_[0-9A-Za-z]{16,}|"
    r"rk_live_[0-9A-Za-z]{16,}|"
    r"hf_[0-9A-Za-z]{10,}|"
    r"gh[pousr]_[0-9A-Za-z]{16,}|"
    r"github_pat_[0-9A-Za-z_]{20,}|"
    r"(?i:Bearer)\s+[0-9A-Za-z\-._~+/]+=*"
    r")"
)

URL_SECRET_PARAM_RE = re.compile(
    r"([?&](?:token|tok|auth|secret|api_key|apikey|password|passwd|pwd|session|sid|sig|signature|key|code|u)=)"
    r"([^&#\s\"'<>]+)",
    re.IGNORECASE,
)

CREDENTIAL_KV_RE = re.compile(
    r"((?:\"(?:password|passwd|pwd|secret|api_key|apikey|client_secret|access_token|refresh_token|pin|passcode|passphrase|token)\"\s*:\s*\")|"
    r"(?:\b(?:password|passwd|pwd|secret|api_key|apikey|client_secret|access_token|refresh_token|pin|passcode|passphrase)\s*[=:]\s*))"
    r"([^\"\n\r,}]+)",
    re.IGNORECASE,
)

PROSE_SECRET_RE = re.compile(
    r"\b((?:(?:master|login|vault|local|account|my|the|your|our|user|a)?\s*"
    r"(?:password|passwd|pwd|passcode|passphrase|pin(?:\s+code)?|secret(?:\s+key)?|api[\s_-]?key|access[\s_-]?token|refresh[\s_-]?token|auth[\s_-]?token)"
    r"\s+(?:is|was|equals)\s+))"
    r"(?:\"([^\"\n]{3,})\"|'([^'\n]{3,})'|([^\s\"'\n,;!?)\]]{2,}[^\s\"'\n,;!?)\].:]))",
    re.IGNORECASE,
)

_PROSE_NON_SECRET_WORDS = frozenset(
    {
        "a",
        "absent",
        "already",
        "also",
        "always",
        "an",
        "blank",
        "bound",
        "built",
        "caught",
        "changed",
        "checked",
        "cleared",
        "configured",
        "correct",
        "created",
        "derived",
        "disabled",
        "done",
        "drawn",
        "empty",
        "enabled",
        "encrypted",
        "entered",
        "expected",
        "expired",
        "false",
        "fed",
        "forgotten",
        "found",
        "generated",
        "given",
        "hashed",
        "held",
        "here",
        "hidden",
        "incorrect",
        "invalid",
        "just",
        "kept",
        "known",
        "left",
        "loaded",
        "locked",
        "long",
        "lost",
        "made",
        "managed",
        "masked",
        "matched",
        "mismatched",
        "missing",
        "needed",
        "never",
        "none",
        "not",
        "now",
        "null",
        "only",
        "optional",
        "passed",
        "persisted",
        "present",
        "protected",
        "provided",
        "put",
        "read",
        "redacted",
        "removed",
        "required",
        "reset",
        "returned",
        "revoked",
        "run",
        "saved",
        "seen",
        "sent",
        "set",
        "short",
        "shown",
        "skipped",
        "split",
        "still",
        "stored",
        "strong",
        "taken",
        "the",
        "then",
        "there",
        "told",
        "too",
        "true",
        "unavailable",
        "unknown",
        "unlocked",
        "unset",
        "updated",
        "used",
        "valid",
        "verified",
        "very",
        "weak",
        "wrapped",
        "written",
        "wrong",
        "[redacted]",
        "[redacted_secret]",
        "[redacted_pin]",
    }
)
_PROSE_STATUS_SUFFIX_RE = re.compile(r"^[a-z]{4,}(?:ed|ing|able|ible|tion|ment|ness)$")

SETTINGS_PIN_RE = re.compile(r"\b(\d{6})\b")
IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){2,7}(?:\s?[A-Z0-9]{1,4})?\b")
PHONE_RE = re.compile(r"(?<!\w)\+\d[\d\s\-().]{6,15}\d\b")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
WIN_USER_PATH_RE = re.compile(r"[A-Za-z]:\\Users\\[^\\\s\"'<>]+", re.IGNORECASE)
POSIX_USER_PATH_RE = re.compile(r"(?:/Users/|/home/)[^/\s\"'<>]+")

_CARD_CANDIDATE_RE = re.compile(
    r"(?<![A-Za-z0-9._:/-])"
    r"(?:\d{13,19}|\d{4,6}(?:[ -]\d{4,6}){2,3}(?:[ -]\d{1,5})?)"
    r"(?![A-Za-z0-9._:/-])"
)


def luhn_is_valid(digits: str) -> bool:
    """Return True iff `digits` is 13..19 digits (non-uniform) passing the Luhn checksum."""
    if not digits or not digits.isdigit() or not (13 <= len(digits) <= 19):
        return False
    if len(set(digits)) == 1:
        return False
    total = 0
    for idx, ch in enumerate(reversed(digits)):
        val = ord(ch) - 48
        if idx % 2 == 1:
            val *= 2
            if val > 9:
                val -= 9
        total += val
    return (total % 10) == 0


def find_luhn_card_numbers(text: str) -> list[str]:
    """Return matched substrings containing Luhn-valid payment card numbers."""
    hits: list[str] = []
    for m in _CARD_CANDIDATE_RE.finditer(text or ""):
        digits = re.sub(r"\D", "", m.group(0))
        if luhn_is_valid(digits):
            hits.append(m.group(0))
    return hits


def scrub_luhn_cards(text: str, repl: str = "[REDACTED_CARD]") -> str:
    """Replace Luhn-valid 13..19 digit payment card sequences with `repl`."""
    if not text:
        return ""

    def _sub_card(m: re.Match[str]) -> str:
        raw = m.group(0)
        digits = re.sub(r"\D", "", raw)
        if luhn_is_valid(digits):
            return repl
        return raw

    return _CARD_CANDIDATE_RE.sub(_sub_card, text)


def scrub_prose_credentials(text: str, repl: str = "[REDACTED]") -> str:
    """Scrub `"password is X"` / `"pin is X"` prose phrases without clobbering status adjectives."""
    if not text:
        return ""

    def _sub_prose(m: re.Match[str]) -> str:
        prefix = m.group(1)
        q_double = m.group(2)
        q_single = m.group(3)
        bare = m.group(4)
        secret_val = q_double if q_double is not None else (q_single if q_single is not None else (bare or ""))
        norm_val = secret_val.strip().rstrip(".:!?;,").lower()
        if (
            not norm_val
            or norm_val.startswith("[")
            or norm_val in _PROSE_NON_SECRET_WORDS
            or _PROSE_STATUS_SUFFIX_RE.match(norm_val)
        ):
            return m.group(0)
        if q_double is not None:
            return f'{prefix}"{repl}"'
        if q_single is not None:
            return f"{prefix}'{repl}'"
        return f"{prefix}{repl}"

    return PROSE_SECRET_RE.sub(_sub_prose, text)


def scrub_secrets(
    raw: Any,
    *,
    live_secrets: list[str] | None = None,
    is_settings: bool = False,
    secret_repl: str = "[SECRET_KEY]",
    url_param_repl: str = r"\1[REDACTED]",
    kv_repl: str = r"\1[REDACTED]",
    card_repl: str = "[REDACTED_CARD]",
    prose_repl: str = "[REDACTED]",
    private_key_repl: str = "[PRIVATE_KEY_REDACTED]",
    scrub_paths: bool = False,
    path_repl: str = "[LOCAL_USER_DIR]",
    scrub_iban: bool = False,
    iban_repl: str = "[IBAN]",
    scrub_email: bool = False,
    email_repl: str = "[email]",
    max_len: int | None = None,
) -> str:
    """Uniformly scrub secrets, tokens, payment cards, credential KV/prose, and optional PII."""
    txt = str(raw or "")
    if not txt:
        return ""
    if live_secrets:
        for sec in live_secrets:
            if sec and sec in txt:
                txt = txt.replace(sec, secret_repl)
    txt = PRIVATE_KEY_RE.sub(private_key_repl, txt)
    txt = API_SECRET_RE.sub(secret_repl, txt)
    txt = URL_SECRET_PARAM_RE.sub(url_param_repl, txt)
    txt = CREDENTIAL_KV_RE.sub(kv_repl, txt)
    txt = scrub_prose_credentials(txt, repl=prose_repl)
    txt = scrub_luhn_cards(txt, repl=card_repl)
    if is_settings:
        txt = SETTINGS_PIN_RE.sub("[REDACTED_PIN]", txt)
    if scrub_iban:
        txt = IBAN_RE.sub(iban_repl, txt)
    if scrub_email:
        txt = EMAIL_RE.sub(email_repl, txt)
    if scrub_paths:
        txt = WIN_USER_PATH_RE.sub(path_repl, txt)
        txt = POSIX_USER_PATH_RE.sub(path_repl, txt)
    if max_len is not None and len(txt) > max_len:
        txt = txt[:max_len] + "...[truncated]"
    return txt
