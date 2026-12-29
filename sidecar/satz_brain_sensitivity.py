#!/usr/bin/env python3
"""
Local, deterministic sensitivity detector for Brain entities and notes (v0.48, plan v2 section 2.6).

Flags text that carries identity documents, tax or national IDs, bank accounts, payment
cards, secrets, labelled passwords, passport MRZ lines and sensitive health topics.

Privacy contract: results carry reason CODES only. Matched text never appears in the
result, in logs or in exceptions raised from this module. No network, no new dependencies.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterator

import satz_sensitive as _ss
from satz_scrubber import API_SECRET_RE, PRIVATE_KEY_RE, luhn_is_valid, scrub_prose_credentials
from satz_sensitive import classify_sensitive_topic

__all__ = ["SensitivityResult", "detect_sensitive", "is_low_information", "DEFAULT_MAX_CHARS"]

DEFAULT_MAX_CHARS = 20000

# Reason codes.
R_PASSPORT = "passport"
R_NATIONAL_ID = "national_id"
R_TAX_ID = "tax_id"
R_IBAN = "iban"
R_PAYMENT_CARD = "payment_card"
R_SECRET = "secret"
R_PASSWORD = "password"
R_MRZ = "mrz"
# Fail-closed code: a detector raised, so the text is treated as sensitive.
R_DETECTOR_ERROR = "detector_error"


@dataclass(frozen=True)
class SensitivityResult:
    """Detection outcome. `reasons` holds sorted, deduplicated reason codes only."""

    sensitive: bool
    reasons: tuple[str, ...]


_NOT_SENSITIVE = SensitivityResult(False, ())

# ---------------------------------------------------------------------------
# Data tables
# ---------------------------------------------------------------------------

# Context window sizes (characters after a keyword, or around a card number).
_ID_WINDOW = 60
_CARD_WINDOW = 40
# Extra look-ahead so a token cut at the window edge is not mistaken for a short token.
_WINDOW_SLACK = 24

# Passport keywords (case-insensitive). EN, DE, RU, ES, FR, IT, NL, PT.
_PASSPORT_KEYWORDS: tuple[str, ...] = (
    r"passports?",
    r"passport\s*(?:no|nr|number|num)\.?",
    r"reisepass\w*",
    r"passnummer",
    r"pass-?nr\.?",
    r"паспорт\w*",
    r"pasaportes?",
    r"passeports?",
    r"passaport[oi]",
    r"paspoort\w*",
    r"passaportes?",
)

# National ID keywords. Long forms are case-insensitive; acronyms are case-sensitive so
# that ordinary words ("nie" in German) do not count as context.
_NATIONAL_ID_KEYWORDS_CI: tuple[str, ...] = (
    r"personalausweis\w*",
    r"ausweisnummer",
    r"ausweis-?nr\.?",
    r"id[\s-]?card",
    r"identity\s+card",
    r"national\s+id(?:entity)?(?:\s+(?:number|no\.?|card))?",
    r"social\s+security(?:\s+(?:number|no\.?))?",
    r"carte\s+d['’]identit[eé]",
    r"n[uú]mero\s+de\s+identificaci[oó]n",
    r"documento\s+nacional\s+de\s+identidad",
    r"carta\s+d['’]identit[aà]",
    r"identiteitskaart",
    r"cart[aã]o\s+de\s+cidad[aã]o",
    r"снилс",
)
_NATIONAL_ID_KEYWORDS_CS: tuple[str, ...] = (r"DNI", r"NIE", r"SSN", r"BSN", r"СНИЛС")

_TAX_ID_KEYWORDS_CI: tuple[str, ...] = (
    r"steuer-?id\w*",
    r"steueridentifikationsnummer",
    r"steuernummer",
    r"tax\s*id(?:entification)?(?:\s+(?:number|no\.?))?",
    r"taxpayer\s+id\w*",
    r"codice\s+fiscale",
    r"num[eé]ro\s+fiscal",
    r"n[uú]mero\s+de\s+identificaci[oó]n\s+fiscal",
    r"fiscaal\s+nummer",
    r"n[uú]mero\s+de\s+contribuinte",
    r"инн",
)
_TAX_ID_KEYWORDS_CS: tuple[str, ...] = (r"NIF", r"TIN", r"ИНН", r"NIP", r"CPF")

# Payment card context keywords (case-insensitive).
_CARD_KEYWORDS: tuple[str, ...] = (
    r"cards?",
    r"credit\s*cards?",
    r"debit\s*cards?",
    r"visa",
    r"master\s*card",
    r"amex",
    r"american\s+express",
    r"kreditkarte\w*",
    r"karten?\w*",
    r"карт[аыуеой]\w*",
    r"tarjetas?",
    r"carte\s+bancaire",
    r"carta\s+di\s+credito",
    r"cart[aã]o",
    r"creditcard",
    r"cvv2?",
    r"cvc2?",
    r"expiry",
    r"exp\.?\s*date",
)

# Password labels (case-insensitive). The PIN label requires a numeric value.
_PASSWORD_LABELS: tuple[str, ...] = (
    r"passwords?",
    r"passwort",
    r"kennwort",
    r"пароль",
    r"contrase[nñ]a",
    r"mot\s+de\s+passe",
    r"wachtwoord",
    r"senha",
    r"pwd",
    r"passwd",
    r"passcode",
    r"passphrase",
)
_PIN_LABELS: tuple[str, ...] = (r"pin\s*code", r"pin-code", r"pin", r"пин(?:-?код)?")

# Secret key/value labels not covered by the scrubber's literal token shapes.
_SECRET_LABELS: tuple[str, ...] = (
    r"api[\s_-]?key",
    r"api[\s_-]?secret",
    r"client[\s_-]?secret",
    r"secret[\s_-]?key",
    r"access[\s_-]?token",
    r"refresh[\s_-]?token",
    r"auth[\s_-]?token",
    r"private[\s_-]?key",
)

# Literal prefixes of `satz_scrubber.API_SECRET_RE`, used as a cheap prefilter.
_API_SECRET_PREFIXES: tuple[str, ...] = (
    "AIza", "ya29.", "1//0", "eyJ", "AKIA", "ASIA", "xox", "xapp-", "sk-", "sk_live_",
    "rk_live_", "hf_", "ghp_", "gho_", "ghu_", "ghs_", "ghr_", "github_pat_",
)

# IBAN lengths by country (ISO 13616 registry).
_IBAN_LENGTHS: dict[str, int] = {
    "AD": 24, "AE": 23, "AL": 28, "AT": 20, "AZ": 28, "BA": 20, "BE": 16, "BG": 22,
    "BH": 22, "BR": 29, "BY": 28, "CH": 21, "CR": 22, "CY": 28, "CZ": 24, "DE": 22,
    "DK": 18, "DO": 28, "EE": 20, "EG": 29, "ES": 24, "FI": 18, "FO": 18, "FR": 27,
    "GB": 22, "GE": 22, "GI": 23, "GL": 18, "GR": 27, "GT": 28, "HR": 21, "HU": 28,
    "IE": 22, "IL": 23, "IQ": 23, "IS": 26, "IT": 27, "JO": 30, "KW": 30, "KZ": 20,
    "LB": 28, "LC": 32, "LI": 21, "LT": 20, "LU": 20, "LV": 21, "MC": 27, "MD": 24,
    "ME": 22, "MK": 19, "MR": 27, "MT": 31, "MU": 30, "NL": 18, "NO": 15, "PK": 24,
    "PL": 28, "PS": 29, "PT": 25, "QA": 29, "RO": 24, "RS": 22, "SA": 24, "SC": 31,
    "SE": 24, "SI": 19, "SK": 24, "SM": 27, "ST": 25, "SV": 28, "TL": 23, "TN": 24,
    "TR": 26, "UA": 29, "VA": 22, "VG": 24, "XK": 20,
}

# Card issuer prefixes: (prefix low, prefix high, prefix length, allowed lengths or None).
_CARD_ISSUERS: tuple[tuple[int, int, int, tuple[int, ...] | None], ...] = (
    (4, 4, 1, (13, 16, 19)),            # Visa
    (51, 55, 2, (16,)),                 # Mastercard
    (2221, 2720, 4, (16,)),             # Mastercard 2-series
    (34, 34, 2, (15,)),                 # Amex
    (37, 37, 2, (15,)),                 # Amex
    (6011, 6011, 4, (16, 17, 18, 19)),  # Discover
    (65, 65, 2, (16, 17, 18, 19)),      # Discover
    (35, 35, 2, (16, 17, 18, 19)),      # JCB
    (62, 62, 2, (16, 17, 18, 19)),      # UnionPay
    (50, 50, 2, None),                  # Maestro
    (56, 69, 2, None),                  # Maestro
)

# ES DNI check letters, indexed by number mod 23.
_DNI_LETTERS = "TRWAGMYFPDXBNJZSQVHLCKE"

# satz_sensitive topic category -> reason code. Only health or medical-type categories
# map to a reason: "health" (diagnoses, medication, therapy) and "sexuality" (sexual and
# reproductive health, gender care). Banking is covered structurally by iban and
# payment_card; legal, religion, politics and adult are left to their existing callers.
_TOPIC_REASONS: dict[str, str] = {
    "health": "topic_health",
    "sexuality": "topic_sexuality",
}
# classify_sensitive_topic reads 4000 chars and returns the first category only.
_TOPIC_CHUNK = 4000
_TOPIC_SUBCHUNK = 600
_TOPIC_OVERLAP = 60

# Minimum fraction of letters among non-whitespace chars for informative text.
_LOW_INFO_MIN_LETTER_RATIO = 0.40
_LOW_INFO_MIN_LETTERS = 12

# ---------------------------------------------------------------------------
# Compiled patterns
# ---------------------------------------------------------------------------


def _is_word_char(c: str) -> bool:
    return c.isalnum() or c == "_"


def _bounded(pat: re.Pattern[str], src: str, pos: int, endpos: int) -> Iterator[tuple[int, int]]:
    """Yield spans of `pat` hits in src[pos:endpos] that sit on word boundaries."""
    n = len(src)
    for m in pat.finditer(src, pos, endpos):
        s, e = m.span()
        if s > 0 and _is_word_char(src[s - 1]):
            continue
        if e < n and _is_word_char(src[e]):
            continue
        yield s, e


class _KeywordSet:
    """Whole-word keyword finder.

    Lowercase forms scan a pre-lowered copy of the text with a boundary-free regex, which
    is much faster than IGNORECASE with lookarounds; boundaries are checked by hand.
    Acronyms scan the original text case-sensitively. List longer forms before their
    prefixes so a prefix hit that fails the boundary check does not hide the longer one.
    """

    __slots__ = ("_low", "_ci", "_cs")

    def __init__(self, lower_forms: tuple[str, ...], acronyms: tuple[str, ...] = ()) -> None:
        joined = "|".join(lower_forms)
        self._low = re.compile(joined) if lower_forms else None
        self._ci = re.compile("(?i:" + joined + ")") if lower_forms else None
        self._cs = re.compile("|".join(acronyms)) if acronyms else None

    def spans(self, text: str, low: str | None, pos: int = 0, endpos: int | None = None) -> Iterator[tuple[int, int]]:
        """Yield keyword spans. `low` is text.lower() when it keeps offsets, else None."""
        end = len(text) if endpos is None else endpos
        if self._low is not None and self._ci is not None:
            if low is not None:
                yield from _bounded(self._low, low, pos, end)
            else:
                yield from _bounded(self._ci, text, pos, end)
        if self._cs is not None:
            yield from _bounded(self._cs, text, pos, end)

    def found(self, text: str, low: str | None, pos: int = 0, endpos: int | None = None) -> bool:
        return next(self.spans(text, low, pos, endpos), None) is not None


_PASSPORT_KW = _KeywordSet(_PASSPORT_KEYWORDS)
_NATIONAL_ID_KW = _KeywordSet(_NATIONAL_ID_KEYWORDS_CI, _NATIONAL_ID_KEYWORDS_CS)
_TAX_ID_KW = _KeywordSet(_TAX_ID_KEYWORDS_CI, _TAX_ID_KEYWORDS_CS)
_CARD_KW = _KeywordSet(_CARD_KEYWORDS)
_PASSWORD_KW = _KeywordSet(_PASSWORD_LABELS)
_PIN_KW = _KeywordSet(_PIN_LABELS)
_SECRET_KW = _KeywordSet(_SECRET_LABELS)

# Passport token: RU series plus number ("45 00 123456"), or 6..10 uppercase alphanumerics.
_PASSPORT_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9+])(?:\d{2} ?\d{2}[ \t]*(?:(?:№|N|No\.?|номер)[ \t]*)?\d{6}|[A-Z0-9]{6,10})(?![A-Za-z0-9])"
)
_PASSPORT_MIN_DIGIT_TOKEN = 6
# Generic ID token: alphanumeric groups joined by single separators.
_ID_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9+])[A-Z0-9]{2,}(?:[ .\-/][A-Z0-9]+){0,5}(?![A-Za-z0-9])"
)
_DATE_TOKEN_RE = re.compile(
    r"(?:\d{4}[-./]\d{1,2}[-./]\d{1,2}|\d{1,2}[-./]\d{1,2}[-./]\d{2,4}|"
    r"(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])|"
    r"(?:0[1-9]|[12]\d|3[01])(?:0[1-9]|1[0-2])(?:19|20)\d{2})"
)
_ID_SEPARATORS_RE = re.compile(r"[ .\-/]")
_SPACED_BEFORE_RE = re.compile(r"\d[ -]$")
_SPACED_AFTER_RE = re.compile(r"[ -]\d")
_DNI_RE = re.compile(r"(?<![A-Za-z0-9])(\d{8})[ -]?([A-HJ-NP-TV-Z])(?![A-Za-z0-9])")

# MRZ: TD3 passport first line ("P<" plus issuing state plus names with "<<"), or whole
# lines of 30, 36 or 44 MRZ characters with filler.
_MRZ_PREFIX_RE = re.compile(r"(?<![A-Z0-9<])P[A-Z<][A-Z<]{3}[A-Z<]*<<[A-Z<]{2,}")
_MRZ_LINE_RE = re.compile(
    r"(?m)^[ \t]*(?:[A-Z0-9<]{44}|[A-Z0-9<]{36}|[A-Z0-9<]{30})[ \t]*$"
)

_IBAN_CANDIDATE_RE = re.compile(r"(?<![A-Za-z0-9])([A-Z]{2})\d{2} ?[A-Z0-9]")

# Re-declared from the private `satz_scrubber._CARD_CANDIDATE_RE`, with "+" added to the
# left boundary so phone numbers in international format are not candidates.
_CARD_CANDIDATE_RE = re.compile(
    r"(?<![A-Za-z0-9._:/+-])"
    r"(?:\d{13,19}|\d{4,6}(?:[ -]\d{4,6}){2,3}(?:[ -]\d{1,5})?)"
    r"(?![A-Za-z0-9._:/-])"
)
_CARD_GROUPED_RE = re.compile(
    r"\d{4}([ -])\d{4}\1\d{4}\1\d{4}(?:\1\d{1,3})?|\d{4}([ -])\d{6}\2\d{5}"
)

# Values matched right after a label (an optional "(wifi)" style note, then ":" or "=").
_PASSWORD_VALUE_RE = re.compile(r"(?:[ \t]*\([^)\n]{0,30}\))?[ \t]*[:=][ \t]*[\"']?\S{4,}")
_PIN_VALUE_RE = re.compile(r"(?:[ \t]*\([^)\n]{0,30}\))?[ \t]*[:=][ \t]*[\"']?\d{4,8}(?!\d)")
_SECRET_VALUE_RE = re.compile(r"[\"']?[ \t]*[:=][ \t]*[\"']?[A-Za-z0-9+/_\-.~]{12,}")
# Gate for the scrubber's prose credential check ("<label> is <value>").
_PROSE_HINT_LOW_RE = re.compile(
    r"(?:password|passwd|pwd|passcode|passphrase|pin|secret|key|token)\s+(?:is|was|equals)\s"
)
_PROSE_HINT_CI_RE = re.compile(_PROSE_HINT_LOW_RE.pattern, re.IGNORECASE)
_BEARER_MIN_TOKEN = 16

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _windows(kws: _KeywordSet, text: str, low: str | None, window: int) -> Iterator[tuple[int, int]]:
    """Yield (start, stop) ranges right after each keyword hit."""
    n = len(text)
    for _s, e in kws.spans(text, low):
        yield e, min(n, e + window)


def _in_spaced_number(text: str, s: int, e: int) -> bool:
    """True when a digit token is one group of a longer spaced number (phones, amounts)."""
    return bool(_SPACED_BEFORE_RE.search(text[max(0, s - 2):s]) or _SPACED_AFTER_RE.match(text[e:e + 2]))


def _has_passport(text: str, low: str | None) -> bool:
    n = len(text)
    for start, stop in _windows(_PASSPORT_KW, text, low, _ID_WINDOW):
        for t in _PASSPORT_TOKEN_RE.finditer(text, start, min(n, stop + _WINDOW_SLACK)):
            if t.start() >= stop:
                break
            tok = t.group(0)
            if not any(c.isdigit() for c in tok):
                continue
            if tok.isdigit():
                if len(tok) < _PASSPORT_MIN_DIGIT_TOKEN or _DATE_TOKEN_RE.fullmatch(tok) or _in_spaced_number(text, t.start(), t.end()):
                    continue
            return True
    return False


def _id_token_near(kws: _KeywordSet, text: str, low: str | None) -> bool:
    n = len(text)
    for start, stop in _windows(kws, text, low, _ID_WINDOW):
        for t in _ID_TOKEN_RE.finditer(text, start, min(n, stop + _WINDOW_SLACK)):
            if t.start() >= stop:
                break
            tok = t.group(0)
            if _DATE_TOKEN_RE.fullmatch(tok):
                continue
            compact = _ID_SEPARATORS_RE.sub("", tok)
            digits = sum(c.isdigit() for c in compact)
            if 6 <= len(compact) <= 20 and digits >= 5:
                return True
    return False


def _has_valid_dni(text: str) -> bool:
    for m in _DNI_RE.finditer(text):
        if _DNI_LETTERS[int(m.group(1)) % 23] == m.group(2):
            return True
    return False


def _has_mrz(text: str) -> bool:
    if "<<" not in text:
        return False
    if _MRZ_PREFIX_RE.search(text):
        return True
    for m in _MRZ_LINE_RE.finditer(text):
        if m.group(0).count("<") >= 2:
            return True
    return False


def _iban_checksum_ok(iban: str) -> bool:
    rearranged = iban[4:] + iban[:4]
    return int("".join(str(int(c, 36)) for c in rearranged)) % 97 == 1


def _has_iban(text: str) -> bool:
    n = len(text)
    for m in _IBAN_CANDIDATE_RE.finditer(text):
        length = _IBAN_LENGTHS.get(m.group(1))
        if not length:
            continue
        chars: list[str] = []
        i = m.start()
        prev_space = False
        while i < n and len(chars) < length:
            c = text[i]
            if ("A" <= c <= "Z") or ("0" <= c <= "9"):
                chars.append(c)
                prev_space = False
            elif c == " " and not prev_space:
                prev_space = True
            else:
                break
            i += 1
        if len(chars) != length or (i < n and text[i].isalnum()):
            continue
        if _iban_checksum_ok("".join(chars)):
            return True
    return False


def _card_issuer_ok(digits: str) -> bool:
    n = len(digits)
    for low, high, plen, lengths in _CARD_ISSUERS:
        if n >= plen and low <= int(digits[:plen]) <= high and (lengths is None or n in lengths):
            return True
    return False


def _has_card(text: str, low: str | None) -> bool:
    n = len(text)
    for m in _CARD_CANDIDATE_RE.finditer(text):
        raw = m.group(0)
        digits = raw.replace(" ", "").replace("-", "")
        if not (13 <= len(digits) <= 19) or not luhn_is_valid(digits) or not _card_issuer_ok(digits):
            continue
        if _CARD_GROUPED_RE.fullmatch(raw):
            return True
        if _CARD_KW.found(text, low, max(0, m.start() - _CARD_WINDOW), min(n, m.end() + _CARD_WINDOW)):
            return True
    return False


def _label_value(kws: _KeywordSet, value_re: re.Pattern[str], text: str, low: str | None) -> bool:
    """True when a label keyword is directly followed by a matching value."""
    return any(value_re.match(text, e) for _s, e in kws.spans(text, low))


def _has_secret(text: str, low: str | None) -> bool:
    if "-----BEGIN" in text and PRIVATE_KEY_RE.search(text):
        return True
    lowered = low if low is not None else text.lower()
    if "bearer" in lowered or any(p in text for p in _API_SECRET_PREFIXES):
        for m in API_SECRET_RE.finditer(text):
            tok = m.group(0)
            if tok[:6].lower() == "bearer":
                # Prose such as "bearer of bad news" must not count.
                value = tok[6:].strip()
                if len(value) < _BEARER_MIN_TOKEN or not any(c.isdigit() for c in value):
                    continue
            return True
    return _label_value(_SECRET_KW, _SECRET_VALUE_RE, text, low)


def _has_password(text: str, low: str | None) -> bool:
    if _label_value(_PASSWORD_KW, _PASSWORD_VALUE_RE, text, low):
        return True
    if _label_value(_PIN_KW, _PIN_VALUE_RE, text, low):
        return True
    # Prose credentials ("<label> is <value>"), with the scrubber's status-word filter.
    hint = _PROSE_HINT_LOW_RE.search(low) if low is not None else _PROSE_HINT_CI_RE.search(text)
    if hint:
        return scrub_prose_credentials(text, repl="\x00") != text
    return False


def _build_topic_patterns() -> tuple[tuple[str, re.Pattern[str], re.Pattern[str] | None], ...]:
    """Pick the mapped categories from satz_sensitive's topic table.

    Returns (reason code, original pattern, case-sensitive twin for lowered text or None).
    Empty when the table is unavailable, in which case the public classifier is used.
    """
    out = []
    try:
        for cat, pat in getattr(_ss, "_TOPIC_KEYWORD_CATEGORY", ()) or ():
            code = _TOPIC_REASONS.get(cat)
            if not code:
                continue
            twin = None
            if pat.pattern == pat.pattern.lower():
                twin = re.compile(pat.pattern, pat.flags & ~re.IGNORECASE)
            out.append((code, pat, twin))
    except Exception:  # noqa: BLE001 - fall back to the public classifier
        return ()
    return tuple(out)


_TOPIC_PATTERNS = _build_topic_patterns()


def _topic_reasons(text: str, low: str | None) -> set[str]:
    if not _TOPIC_PATTERNS:
        return _topic_reasons_public(text)
    out: set[str] = set()
    for code, pat, twin in _TOPIC_PATTERNS:
        hit = twin.search(low) if (twin is not None and low is not None) else pat.search(text)
        if hit:
            out.add(code)
    return out


def _topic_reasons_public(text: str) -> set[str]:
    """Fallback through `classify_sensitive_topic`, which reads 4000 chars and returns one category."""
    out: set[str] = set()
    step = _TOPIC_CHUNK - _TOPIC_OVERLAP
    for i in range(0, max(1, len(text)), step):
        chunk = text[i:i + _TOPIC_CHUNK]
        cat = classify_sensitive_topic(chunk)
        if not cat:
            continue
        code = _TOPIC_REASONS.get(cat)
        if code:
            out.add(code)
            continue
        # The first match was an unmapped category; look again line by line so a health
        # term elsewhere in the chunk is not hidden behind it. A line that holds both an
        # unmapped and a health term still reports only the first category.
        for line in chunk.splitlines():
            for j in range(0, len(line), _TOPIC_SUBCHUNK - _TOPIC_OVERLAP):
                sub_code = _TOPIC_REASONS.get(classify_sensitive_topic(line[j:j + _TOPIC_SUBCHUNK]))
                if sub_code:
                    out.add(sub_code)
    return out


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def detect_sensitive(text: str, *, max_chars: int = DEFAULT_MAX_CHARS) -> SensitivityResult:
    """Classify `text` (capped at `max_chars`) and return reason codes, never matched text."""
    s = str(text or "")
    if max_chars is not None and max_chars >= 0:
        s = s[:max_chars]
    if not s.strip():
        return _NOT_SENSITIVE
    reasons: set[str] = set()
    try:
        low: str | None = s.lower()
        if len(low) != len(s):
            low = None  # lowering changed offsets (rare characters); use IGNORECASE paths
        if any(c.isdigit() for c in s):
            if _has_passport(s, low):
                reasons.add(R_PASSPORT)
            if _id_token_near(_NATIONAL_ID_KW, s, low) or _has_valid_dni(s):
                reasons.add(R_NATIONAL_ID)
            if _id_token_near(_TAX_ID_KW, s, low):
                reasons.add(R_TAX_ID)
            if _has_iban(s):
                reasons.add(R_IBAN)
            if _has_card(s, low):
                reasons.add(R_PAYMENT_CARD)
        if _has_mrz(s):
            reasons.add(R_MRZ)
        if _has_secret(s, low):
            reasons.add(R_SECRET)
        if _has_password(s, low):
            reasons.add(R_PASSWORD)
        reasons |= _topic_reasons(s, low)
    except Exception:  # noqa: BLE001 - fail closed and never surface text
        reasons.add(R_DETECTOR_ERROR)
    if not reasons:
        return _NOT_SENSITIVE
    return SensitivityResult(True, tuple(sorted(reasons)))


def is_low_information(text: str) -> bool:
    """True when letters are under 40% of non-whitespace chars, or fewer than 12 letters."""
    s = str(text or "")[:DEFAULT_MAX_CHARS]
    letters = sum(map(str.isalpha, s))
    if letters < _LOW_INFO_MIN_LETTERS:
        return True
    non_ws = len(s) - sum(map(str.isspace, s))
    return non_ws <= 0 or (letters / non_ws) < _LOW_INFO_MIN_LETTER_RATIO
