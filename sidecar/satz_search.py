"""
Shared Pre-Generation Hybrid Search Engine for Mail and News in Satz Browser.

Provides:
1. `analyze_search_query`: Fuzzy Damerau-Levenshtein stopword filtering (catching
   conversational typos like `"answert"`), strict uppercase 2-letter acronym separation
   (`"IT"`, `"AI"`, `"EU"` never sent as `"IT"*` wildcards), intent flags, and controlled
   domain synonym expansion.
2. `score_lexical_idf`: Case-aware word-boundary lexical scorer with corpus IDF weights
   and 1-edit fuzzy fallback (zero substring false positives such as `"it"` in `"invitation"`).
3. `encode_vec_i8` / `decode_vec_i8` / `cosine_top_k`: Compact `int8` + float32-scale
   quantized Planck13 vector serialization and vectorized top-K cosine similarity.
4. `fuse_hybrid_candidates`: Reciprocal Rank Fusion (RRF) + cross-signal reranking +
   strict minimum-relevance gating to suppress off-topic noise.
"""

from __future__ import annotations

import math
import re
import struct
import time
from datetime import datetime, timedelta
from typing import Any

try:
    import numpy as np  # type: ignore[import-not-found]
except Exception:  # pragma: no cover - pure-Python fallback exists below
    np = None  # type: ignore[assignment]


_STOPWORDS_COMMON: frozenset[str] = frozenset(
    {
        "the", "and", "for", "with", "from", "about", "into", "onto", "over", "under",
        "this", "that", "these", "those", "there", "here", "what", "when", "where",
        "which", "who", "whom", "whose", "why", "how", "are", "was", "were", "been",
        "being", "have", "has", "had", "having", "does", "did", "doing", "done",
        "can", "could", "would", "should", "will", "shall", "might", "must",
        "you", "your", "yours", "our", "ours", "mine", "their", "theirs", "any", "some",
        "all", "both", "each", "more", "most", "other", "than", "then", "also",
        "give", "get", "got", "gotten", "find", "show", "tell", "check", "read",
        "look", "looking", "want", "need", "needs", "please", "thanks", "thank",
        "regarding", "concerning", "latest", "newest", "recent", "current", "today",
        "yesterday", "tomorrow", "week", "month", "year", "back", "still", "yet",
        "answer", "answers", "answered", "reply", "replies", "replied",
        "response", "responses", "responded", "respond", "heard", "hear",
        "received", "receive", "receiving", "wrote", "write", "written",
        "sent", "send", "sending", "someone", "anyone", "something", "anything",
        "question", "questions", "update", "updates", "status", "summarize", "summary",
        "tldr", "explain", "overview", "briefing", "happening", "happened",
    }
)

_STOPWORDS_MAIL: frozenset[str] = _STOPWORDS_COMMON | frozenset(
    {
        "mail", "mails", "email", "emails", "e-mail", "e-mails", "inbox", "outbox",
        "message", "messages", "thread", "threads", "unread", "attention", "urgent",
        "important", "deal", "action", "actions", "item", "items", "task", "tasks",
        "pending", "follow", "followup", "follow-up", "work", "personal", "private",
        "home", "folder", "account", "satz",
        # v0.47: conversational filler and time-expression words never become mail search terms
        "whats", "what's", "show", "last", "past", "since", "ago", "within", "during",
        "hour", "hours", "day", "days", "weeks", "months", "morning", "tonight", "evening",
        "afternoon", "recently", "importance", "priority", "priorities", "prioritize",
        "miss", "missed", "act", "matter", "matters", "first", "top",
        # German basics
        "heute", "gestern", "morgen", "woche", "stunden", "stunde", "tage", "tagen", "letzte",
        "letzten", "letzter", "diese", "dieser", "diesen", "seit", "wichtig", "wichtige",
        "wichtigen", "wichtigste", "wichtigsten", "dringend", "dringende", "dringenden",
        "was", "ist", "sind", "die", "der", "das", "den", "von", "meine", "meiner", "mir",
        "zeig", "zeige", "alle", "gibt", "habe", "verpasst", "nachrichten",
    }
)

_STOPWORDS_NEWS: frozenset[str] = _STOPWORDS_COMMON | frozenset(
    {
        "news", "story", "stories", "article", "articles", "headline", "headlines",
        "coverage", "report", "reports", "reporting", "perspectives", "perspective",
        "breaking", "world", "daily", "morning", "evening", "media", "feed", "feeds",
        "top", "trending", "satz",
    }
)

_FUZZY_STOP_BASES_COMMON: tuple[str, ...] = (
    "answer", "answers", "answered", "reply", "replies", "replied",
    "response", "responded", "respond", "received", "receive", "heard",
    "regarding", "concerning", "please", "question", "questions",
    "summarize", "summary", "latest", "recent", "current", "yesterday",
    "tomorrow", "someone", "anyone", "something", "updates", "status",
)
_FUZZY_STOP_BASES_MAIL: tuple[str, ...] = _FUZZY_STOP_BASES_COMMON + (
    "email", "emails", "message", "messages", "inbox", "thread", "threads",
    "unread", "attention", "urgent", "important", "action", "actions", "personal",
)
_FUZZY_STOP_BASES_NEWS: tuple[str, ...] = _FUZZY_STOP_BASES_COMMON + (
    "article", "articles", "story", "stories", "headline", "headlines",
    "coverage", "perspectives", "breaking", "report", "reports",
)

_NON_ENTITY_UPPER2: frozenset[str] = frozenset(
    {
        "AM", "AN", "AS", "AT", "BY", "DO", "FW", "GO", "IF", "IN", "IS",
        "ME", "MY", "NO", "OF", "OK", "ON", "OR", "PM", "RE", "SO", "TO", "UP", "WE",
    }
)

_LOW_PROSE_2CHAR: frozenset[str] = frozenset(
    {
        "it", "is", "in", "at", "on", "or", "an", "as", "to", "us", "am", "pm",
        "no", "so", "do", "go", "me", "my", "by", "of", "if", "up", "we", "re", "fw", "ok",
    }
)

_SYNONYMS_MAIL: dict[str, tuple[str, ...]] = {
    "it": ("servicedesk", "helpdesk", "it support", "jira", "ticket"),
    "hardware": ("laptop", "macbook", "monitor", "equipment", "device", "workstation"),
    "laptop": ("hardware", "macbook", "notebook", "workstation", "equipment"),
    "macbook": ("hardware", "laptop", "apple", "equipment"),
    "invoice": ("receipt", "rechnung", "billing", "payment"),
    "receipt": ("invoice", "rechnung", "billing"),
    "rechnung": ("invoice", "receipt", "billing"),
    "delivery": ("tracking", "shipment", "paket", "order", "shipped", "parcel"),
    "package": ("delivery", "tracking", "shipment", "paket", "order", "parcel"),
    "parcel": ("delivery", "tracking", "shipment", "paket", "order", "package", "shipped"),
    "ship": ("shipment", "shipped", "delivery", "tracking", "parcel"),
    "shipment": ("delivery", "tracking", "parcel", "package", "shipped"),
    "paket": ("delivery", "tracking", "shipment", "order", "parcel"),
    "order": ("delivery", "tracking", "shipment", "invoice"),
    "doctor": ("clinic", "medical", "physician", "appointment", "health"),
    "salary": ("payroll", "payslip", "compensation", "gehalt"),
    "flight": ("airline", "boarding", "itinerary", "booking"),
    "hotel": ("reservation", "booking", "check-in"),
}

_SYNONYMS_NEWS: dict[str, tuple[str, ...]] = {
    "eu": ("european union", "brussels", "europe"),
    "ai": ("artificial intelligence", "llm", "machine learning"),
    "uk": ("britain", "united kingdom", "london"),
    "us": ("united states", "america", "washington"),
    "ev": ("electric vehicle", "electric vehicles", "battery"),
    "fed": ("federal reserve", "interest rate", "central bank"),
    "ecb": ("european central bank", "interest rate"),
    "gaming": ("video games", "video game", "esports", "playstation", "xbox", "nintendo", "steam"),
    "sci-fi": ("scifi", "sci fi", "science fiction", "cyberpunk", "dystopian"),
    "scifi": ("sci-fi", "sci fi", "science fiction", "cyberpunk", "dystopian"),
}

_CALENDAR_CUE_RE = re.compile(
    r"(?:\b(?:calendar|invite|invites|invitation|meeting|meetings|event|events|ics|rsvp|zoom|teams)\b|1:1)",
    re.IGNORECASE,
)
_PROMO_CUE_RE = re.compile(
    r"\b(?:promo|promos|promotion|promotions|coupon|coupons|voucher|vouchers|discount|discounts|deal|deals|newsletter|newsletters|unsubscribe|sale|offer|offers)\b",
    re.IGNORECASE,
)
_PING_CUE_RE = re.compile(
    r"\b(?:otp|verification\s+code|2fa|two-factor|one-time\s+code|login\s+code|security\s+code|confirm\s+your\s+login|ping)\b",
    re.IGNORECASE,
)
_REPLY_STATUS_RE = re.compile(
    r"\b(?:did\s+(?:i|we)\s+get|have\s+(?:i|we)\s+heard|heard\s+back|any\s+(?:reply|replies|answer|answers|response|update)|"
    r"respond(?:ed)?|replied|reply\s+from|answer\s+from|follow[\s-]?up|update\s+from)\b",
    re.IGNORECASE,
)
_SENDER_HINT_RE = re.compile(
    r"\b(?:from|by)\s+([A-Za-z0-9@._äöüÄÖÜß-]{2,40})",
    re.IGNORECASE,
)
_TRIAGE_PHRASE_RE = re.compile(
    r"\b(?:what\s+needs?\s+attention|what\s+do\s+i\s+need\s+to\s+deal\s+with|summarize\s+unread|unread\s+(?:mail|emails?|messages?)|"
    r"(?:latest|newest|recent|today'?s)\s+(?:mail|emails?|messages?|inbox)|action\s+items?|catch\s+me\s+up|needs?\s+reply)\b",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# v0.47: mail time windows ("last 24 hours", "today", "gestern") and importance intents
# ---------------------------------------------------------------------------

_TW_NUM_WORDS: dict[str, int] = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "fourteen": 14, "twenty": 20, "thirty": 30,
    "ein": 1, "eine": 1, "einen": 1, "zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "sechs": 6,
    "sieben": 7, "zehn": 10, "vierzehn": 14,
}
_TW_WEEKDAYS: dict[str, int] = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6,
    "montag": 0, "dienstag": 1, "mittwoch": 2, "donnerstag": 3, "freitag": 4, "samstag": 5, "sonntag": 6,
}
_TW_LEAD = r"(?:(?:from|in|over|during|within|for|of|since|aus|in|von|seit)\s+)?(?:(?:the|den|der|die)\s+)?"
_TW_NUM = r"(\d{1,3}|a|an|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fourteen|twenty|thirty|ein|eine|einen|zwei|drei|vier|fünf|sechs|sieben|zehn|vierzehn)"
_TW_UNIT_EN = r"(h|hrs?|hours?|d|days?|w|wks?|weeks?|months?)"
_TW_UNIT_DE = r"(stunden?|tagen?|tage?|wochen?|monaten?|monate?)"

# Order matters: the first matching pattern wins and its span is removed from the search text.
_TW_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("rel_n", re.compile(rf"\b{_TW_LEAD}(?:last|past|previous|recent)\s+{_TW_NUM}\s*{_TW_UNIT_EN}\b", re.IGNORECASE)),
    ("rel_n_de", re.compile(rf"\b{_TW_LEAD}(?:letzten?|letzter|vergangenen?)\s+{_TW_NUM}\s*{_TW_UNIT_DE}\b", re.IGNORECASE)),
    ("ago_n", re.compile(rf"\b{_TW_NUM}\s*{_TW_UNIT_EN}\s+ago\b", re.IGNORECASE)),
    ("rel_1", re.compile(rf"\b{_TW_LEAD}(?:last|past)\s+(hour|day|24h|month)\b", re.IGNORECASE)),
    ("past_week", re.compile(rf"\b{_TW_LEAD}past\s+week\b", re.IGNORECASE)),
    ("this_morning", re.compile(rf"\b{_TW_LEAD}(?:this\s+morning|heute\s+(?:morgen|früh|frueh|vormittag))\b", re.IGNORECASE)),
    ("since_yesterday", re.compile(r"\b(?:since|seit)\s+(?:yesterday|gestern)\b", re.IGNORECASE)),
    ("today", re.compile(rf"\b{_TW_LEAD}(?:today'?s?|heute|heutigen?|so\s+far\s+today)\b", re.IGNORECASE)),
    ("yesterday", re.compile(rf"\b{_TW_LEAD}(?:yesterday'?s?|gestern|gestrigen?)\b", re.IGNORECASE)),
    ("this_week", re.compile(rf"\b{_TW_LEAD}(?:this\s+week'?s?|diese[rn]?\s+woche)\b", re.IGNORECASE)),
    ("last_week", re.compile(rf"\b{_TW_LEAD}(?:last\s+week'?s?|letzte[rn]?\s+woche|vergangene[rn]?\s+woche)\b", re.IGNORECASE)),
    ("since_wd", re.compile(r"\b(?:since|seit)\s+(?:last\s+)?(monday|tuesday|wednesday|thursday|friday|saturday|sunday|montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag)\b", re.IGNORECASE)),
    ("recent", re.compile(r"\b(?:recent|recently|lately|kürzlich|neulich)\b", re.IGNORECASE)),
]
_TW_DEFAULT_RECENT_DAYS = 7


def _local_midnight(ts: float, day_offset: int = 0) -> float:
    """Local-time midnight for the calendar day containing `ts`, shifted by `day_offset` days (DST-safe)."""
    lt = time.localtime(ts)
    d = datetime(lt.tm_year, lt.tm_mon, lt.tm_mday) + timedelta(days=day_offset)
    return float(time.mktime((d.year, d.month, d.day, 0, 0, 0, 0, 0, -1)))


def _local_clock(ts: float, hour: int) -> float:
    lt = time.localtime(ts)
    return float(time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, hour, 0, 0, 0, 0, -1)))


def _tw_qty(raw: str) -> int:
    low = str(raw or "").strip().lower()
    if low.isdigit():
        return max(1, min(999, int(low)))
    return _TW_NUM_WORDS.get(low, 1)


def _tw_rel_label(qty: int, unit: str) -> tuple[float, str]:
    u = unit.lower()
    if u.startswith(("h", "stund")):
        return qty * 3600.0, f"last {qty} hour{'s' if qty != 1 else ''}"
    if u.startswith(("w", "woch")):
        return qty * 7 * 86400.0, f"last {qty} week{'s' if qty != 1 else ''}"
    if u.startswith(("month", "monat")):
        return qty * 30 * 86400.0, f"last {qty} month{'s' if qty != 1 else ''}"
    return qty * 86400.0, f"last {qty} day{'s' if qty != 1 else ''}"


def parse_time_window(text: str, now_ts: float | None = None) -> tuple[dict[str, Any] | None, str]:
    """
    Extract one time window from a natural mail query and return `(window, text_without_window)`.
    `window` is `{since_ts, until_ts, label, phrase, kind}` in absolute epoch seconds; calendar
    expressions ("today", "yesterday", "this week") use the system local timezone and are DST-safe.
    """
    raw = str(text or "")
    if not raw.strip():
        return None, raw
    now = float(now_ts if now_ts is not None else time.time())
    for kind, pat in _TW_PATTERNS:
        m = pat.search(raw)
        if not m:
            continue
        since = until = now
        label = phrase = ""
        if kind in ("rel_n", "rel_n_de", "ago_n"):
            span_s, label = _tw_rel_label(_tw_qty(m.group(1)), m.group(2))
            since = now - span_s
            phrase = f"in the {label}"
        elif kind == "rel_1":
            unit = m.group(1).lower()
            if unit in ("day", "24h"):
                since, label = now - 86400.0, "last 24 hours"
            elif unit == "hour":
                since, label = now - 3600.0, "last hour"
            else:
                since, label = now - 30 * 86400.0, "last 30 days"
            phrase = f"in the {label}"
        elif kind == "past_week":
            since, label = now - 7 * 86400.0, "last 7 days"
            phrase = f"in the {label}"
        elif kind == "this_morning":
            since = _local_midnight(now)
            until = min(now, _local_clock(now, 12))
            label = phrase = "this morning"
        elif kind == "since_yesterday":
            since = _local_midnight(now, -1)
            label = phrase = "since yesterday"
        elif kind == "today":
            since = _local_midnight(now)
            label = phrase = "today"
        elif kind == "yesterday":
            since = _local_midnight(now, -1)
            until = _local_midnight(now)
            label = phrase = "yesterday"
        elif kind == "this_week":
            wd = time.localtime(now).tm_wday
            since = _local_midnight(now, -wd)
            label = phrase = "this week"
        elif kind == "last_week":
            wd = time.localtime(now).tm_wday
            since = _local_midnight(now, -wd - 7)
            until = _local_midnight(now, -wd)
            label = phrase = "last week"
        elif kind == "since_wd":
            target = _TW_WEEKDAYS[m.group(1).lower()]
            wd = time.localtime(now).tm_wday
            delta = (wd - target) % 7
            since = _local_midnight(now, -delta)
            day_name = [k for k, v in _TW_WEEKDAYS.items() if v == target][0].capitalize()
            label = phrase = f"since {day_name}"
        elif kind == "recent":
            since = now - _TW_DEFAULT_RECENT_DAYS * 86400.0
            label = f"last {_TW_DEFAULT_RECENT_DAYS} days"
            phrase = f"in the {label}"
        stripped = (raw[: m.start()] + " " + raw[m.end():]).strip()
        stripped = re.sub(r"\s{2,}", " ", stripped)
        return (
            {
                "since_ts": round(float(since), 3),
                "until_ts": round(float(until), 3),
                "label": label,
                "phrase": phrase,
                "kind": kind,
                # "recent" is a soft window: a topical search may widen when nothing matches inside it
                "soft": kind == "recent",
            },
            stripped,
        )
    return None, raw


def format_time_window_range(window: dict[str, Any]) -> str:
    """Local-time range such as `Dec 26 14:05 to Dec 27 14:05` (end date omitted when same day)."""
    try:
        s_lt = time.localtime(float(window.get("since_ts") or 0.0))
        e_lt = time.localtime(float(window.get("until_ts") or 0.0))
    except Exception:
        return ""
    s_txt = time.strftime("%b %d %H:%M", s_lt)
    same_day = (s_lt.tm_year, s_lt.tm_yday) == (e_lt.tm_year, e_lt.tm_yday)
    e_txt = time.strftime("%H:%M" if same_day else "%b %d %H:%M", e_lt)
    return f"{s_txt} to {e_txt}"


_IMPORTANCE_BASES: tuple[str, ...] = (
    "important", "importance", "urgent", "urgently", "priority", "priorities", "prioritize",
    "attention", "wichtig", "wichtige", "wichtigen", "wichtigste", "wichtigsten", "dringend", "dringende",
)
_IMPORTANCE_TOP_RE = re.compile(
    r"\b(?:most\s+important|top\s+(?:email|mail|message|priority|priorities|item)s?|"
    r"(?:highest|top|main|biggest)\s+priorit(?:y|ies)|priorit(?:y|ies|ize)|"
    r"what\s+should\s+i\s+(?:reply|respond|answer|read|look\s+at|focus\s+on)(?:\s+to)?(?:\s+first)?|"
    r"(?:reply|respond)\s+to\s+first|who\s+(?:should|do)\s+i\s+(?:need\s+to\s+)?(?:reply|respond|answer)|"
    r"(?:anything|something|what)\s+(?:do\s+)?i\s+(?:need|have)\s+to\s+act\s+on|need\s+to\s+act\s+on|"
    r"wichtigste[nr]?)\b",
    re.IGNORECASE,
)
_IMPORTANCE_DIGEST_RE = re.compile(
    r"\b(?:important|urgent|urgently|attention|what\s+did\s+i\s+miss|did\s+i\s+miss\s+anything|"
    r"anything\s+i\s+missed|wichtig\w*|dringend\w*|was\s+habe\s+ich\s+verpasst)\b",
    re.IGNORECASE,
)


def _normalize_importance_typos(text: str) -> str:
    """Rewrite typo'd importance words ("importatn", "imporant", "urgnet") to their base (length >= 6)."""
    out: list[str] = []
    for piece in re.split(r"(\s+)", str(text or "")):
        core = re.sub(r"^[^\wäöüß]+|[^\wäöüß]+$", "", piece.lower())
        if len(core) >= 6 and core not in _IMPORTANCE_BASES:
            max_d = 2 if len(core) >= 8 else 1
            best: str | None = None
            for base in _IMPORTANCE_BASES:
                if abs(len(base) - len(core)) > max_d:
                    continue
                if damerau_levenshtein(core, base, max_dist=max_d) <= max_d:
                    best = base
                    break
            if best:
                out.append(piece.lower().replace(core, best))
                continue
        out.append(piece)
    return "".join(out)


def detect_importance_intent(text: str) -> str:
    """Return `"top"` (pick the most important), `"digest"` (what needs attention), or `""`."""
    norm = _normalize_importance_typos(text)
    if _IMPORTANCE_TOP_RE.search(norm):
        return "top"
    if _IMPORTANCE_DIGEST_RE.search(norm):
        return "digest"
    return ""


def damerau_levenshtein(a: str, b: str, *, max_dist: int = 1) -> int:
    """Bounded optimal string alignment distance (returns `max_dist + 1` on early exit)."""
    la, lb = len(a), len(b)
    if abs(la - lb) > max_dist:
        return max_dist + 1
    if a == b:
        return 0
    if la == 0:
        return lb
    if lb == 0:
        return la
    d = [[0] * (lb + 1) for _ in range(la + 1)]
    for i in range(la + 1):
        d[i][0] = i
    for j in range(lb + 1):
        d[0][j] = j
    for i in range(1, la + 1):
        row_min = max_dist + 1
        ca = a[i - 1]
        for j in range(1, lb + 1):
            cb = b[j - 1]
            cost = 0 if ca == cb else 1
            val = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + cost)
            if i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                val = min(val, d[i - 2][j - 2] + cost)
            d[i][j] = val
            if val < row_min:
                row_min = val
        if row_min > max_dist:
            return max_dist + 1
    return d[la][lb]


def _match_fuzzy_stopword(low_tok: str, bases: tuple[str, ...]) -> str | None:
    if len(low_tok) < 5:
        return None
    for base in bases:
        if damerau_levenshtein(low_tok, base, max_dist=1) <= 1:
            return base
    return None


def analyze_search_query(
    raw_text: str,
    *,
    domain: str = "mail",
    extra_ignore: set[str] | None = None,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Parses a natural Mail or News query into clean primary terms, acronyms, intent flags, and synonyms."""
    raw = str(raw_text or "").strip()
    norm_domain = "news" if str(domain or "").strip().lower() == "news" else "mail"
    time_window: dict[str, Any] | None = None
    importance_kind = ""
    term_text = raw
    if norm_domain == "mail" and raw:
        # v0.47: time expressions become a SQL date window and never search terms
        time_window, term_text = parse_time_window(raw, now_ts=now_ts)
        importance_kind = detect_importance_intent(raw)
    stop_exact = _STOPWORDS_NEWS if norm_domain == "news" else _STOPWORDS_MAIL
    stop_fuzzy = _FUZZY_STOP_BASES_NEWS if norm_domain == "news" else _FUZZY_STOP_BASES_MAIL
    syn_map = _SYNONYMS_NEWS if norm_domain == "news" else _SYNONYMS_MAIL
    ignore_low = {str(x or "").strip().lower() for x in (extra_ignore or set()) if x}

    content_tokens: list[str] = []
    acronyms: list[str] = []
    canonical_stop_hits: set[str] = set()
    seen_low: set[str] = set()

    for piece in term_text.split():
        cleaned = re.sub(r"^[^A-Za-z0-9@._äöüÄÖÜß-]+|[^A-Za-z0-9@._äöüÄÖÜß-]+$", "", piece)
        if not cleaned:
            continue
        low_c = cleaned.lower()
        if low_c in ignore_low:
            continue
        if len(cleaned) == 2:
            if cleaned.isupper() and cleaned not in _NON_ENTITY_UPPER2 and low_c not in seen_low:
                acronyms.append(cleaned)
                seen_low.add(low_c)
            continue
        if len(cleaned) < 3:
            continue
        if low_c in stop_exact:
            canonical_stop_hits.add(low_c)
            continue
        fuzzy_hit = _match_fuzzy_stopword(low_c, stop_fuzzy)
        if fuzzy_hit:
            canonical_stop_hits.add(fuzzy_hit)
            continue
        if norm_domain == "mail" and len(low_c) >= 6 and _normalize_importance_typos(low_c) != low_c:
            canonical_stop_hits.add(_normalize_importance_typos(low_c))
            continue
        if low_c not in seen_low:
            content_tokens.append(cleaned)
            seen_low.add(low_c)

    sender_hints: list[str] = []
    seen_senders: set[str] = set()
    for m in _SENDER_HINT_RE.finditer(term_text):
        cand = re.sub(r"^[^A-Za-z0-9@._äöüÄÖÜß-]+|[^A-Za-z0-9@._äöüÄÖÜß-]+$", "", m.group(1))
        low_s = cand.lower()
        if not cand or low_s in stop_exact or low_s in ignore_low:
            continue
        if len(cand) == 2 and (not cand.isupper() or cand in _NON_ENTITY_UPPER2):
            continue
        if low_s not in seen_senders:
            sender_hints.append(cand)
            seen_senders.add(low_s)

    expanded_terms: list[str] = []
    seen_exp: set[str] = set(seen_low)
    for base_tok in [*acronyms, *content_tokens]:
        for syn in syn_map.get(base_tok.lower(), ()):
            s_low = syn.lower()
            if s_low not in seen_exp:
                expanded_terms.append(syn)
                seen_exp.add(s_low)

    reply_cues = {"answer", "answers", "answered", "reply", "replies", "replied", "response", "responded", "respond", "heard"}
    wants_reply_status = bool(_REPLY_STATUS_RE.search(raw) or (canonical_stop_hits & reply_cues))
    wants_calendar = bool(_CALENDAR_CUE_RE.search(raw))
    wants_promos = bool(_PROMO_CUE_RE.search(raw))
    wants_pings = bool(_PING_CUE_RE.search(raw))
    has_specific = bool(content_tokens or acronyms or sender_hints)
    is_triage_query = bool((not raw or not has_specific) or (_TRIAGE_PHRASE_RE.search(raw) and not has_specific))

    return {
        "time_window": time_window,
        "importance_intent": bool(importance_kind),
        "importance_kind": importance_kind,
        "raw": raw,
        "domain": norm_domain,
        "content_tokens": content_tokens,
        "acronyms": acronyms,
        "expanded_terms": expanded_terms,
        "sender_hints": sender_hints,
        "canonical_stop_hits": sorted(canonical_stop_hits),
        "is_triage_query": is_triage_query,
        "wants_reply_status": wants_reply_status,
        "wants_calendar": wants_calendar,
        "wants_promos": wants_promos,
        "wants_pings": wants_pings,
        "all_search_terms": [*content_tokens, *acronyms],
    }


def _word_boundary_match(text: str, low_text: str, token: str, *, case_sensitive: bool = False, prefix: bool = False) -> bool:
    if not token:
        return False
    suf = "[A-Za-z0-9äöüÄÖÜß-]*" if prefix else ""
    pat = rf"(?<![A-Za-z0-9äöüÄÖÜß]){re.escape(token)}{suf}(?![A-Za-z0-9äöüÄÖÜß])"
    if case_sensitive:
        return bool(re.search(pat, text))
    return bool(re.search(pat.lower(), low_text))


def score_lexical_idf(
    doc_fields: dict[str, str],
    query_info: dict[str, Any],
    *,
    doc_freq: dict[str, int] | None = None,
    total_docs: int = 100,
    fuzzy_enable: bool = True,
) -> dict[str, Any]:
    """Scores document relevance using word-boundary IDF weights, uppercase acronym matching, and fuzzy 1-edit fallback."""
    header_fields = [str(doc_fields.get(k) or "") for k in ("subject", "title", "title_tr", "sender", "from_name", "from_addr", "domain", "topic_tags")]
    body_fields = [str(doc_fields.get(k) or "") for k in ("snippet", "snippet_tr", "body", "body_text", "new_text")]
    hdr_raw = " ".join(x for x in header_fields if x)
    body_raw = " ".join(x for x in body_fields if x)
    full_raw = f"{hdr_raw} {body_raw}".strip()
    hdr_low = hdr_raw.lower()
    full_low = full_raw.lower()

    if not full_raw:
        return {
            "lex_score": 0.0,
            "primary_hits": 0,
            "rare_hits": 0,
            "acronym_hits": 0,
            "synonym_hits": 0,
            "header_hits": 0,
            "has_strong_match": False,
        }

    df_map = doc_freq or {}
    n_docs = max(1, int(total_docs or 100))

    def _idf(tok_key: str, default_df: int | None = None) -> float:
        df_val = df_map.get(tok_key.lower())
        if df_val is None:
            df_val = default_df if default_df is not None else max(1, n_docs // 10)
        return math.log(1.0 + (n_docs + 1.0) / (max(0, int(df_val)) + 1.0))

    primary_tokens = list(query_info.get("content_tokens") or [])
    acronyms = list(query_info.get("acronyms") or [])
    expanded_terms = list(query_info.get("expanded_terms") or [])
    sender_text = " ".join(str(doc_fields.get(k) or "") for k in ("sender", "from_name", "from_addr", "domain"))
    sender_low = sender_text.lower()

    doc_words: set[str] | None = None
    total_possible = 0.0
    weighted_sum = 0.0
    primary_hits = 0
    rare_hits = 0
    acronym_hits = 0
    synonym_hits = 0
    header_hits = 0

    for tok in primary_tokens:
        low_t = tok.lower()
        idf_w = _idf(low_t)
        total_possible += idf_w
        allow_prefix = len(low_t) >= 4
        hit = _word_boundary_match(full_raw, full_low, low_t, prefix=allow_prefix)
        hdr_hit = _word_boundary_match(hdr_raw, hdr_low, low_t, prefix=allow_prefix)
        mult = 0.0
        if hit:
            mult = 1.0
        elif fuzzy_enable and len(low_t) >= 5:
            if doc_words is None:
                doc_words = {w.lower() for w in re.findall(r"[A-Za-z0-9äöüÄÖÜß-]{4,}", full_low[:4500])}
            for dw in doc_words:
                if damerau_levenshtein(low_t, dw, max_dist=1) <= 1:
                    mult = 0.75
                    break
        if mult > 0.0:
            primary_hits += 1
            if hdr_hit:
                header_hits += 1
            if int(df_map.get(low_t, n_docs)) <= max(3, int(n_docs * 0.08)):
                rare_hits += 1
            weighted_sum += idf_w * mult

    for acr in acronyms:
        low_a = acr.lower()
        idf_w = _idf(low_a, default_df=max(1, n_docs // 5))
        total_possible += idf_w
        exact_upper = _word_boundary_match(full_raw, full_low, acr, case_sensitive=True, prefix=False)
        sender_match = _word_boundary_match(sender_text, sender_low, low_a, case_sensitive=False, prefix=False)
        hdr_case_i = _word_boundary_match(hdr_raw, hdr_low, low_a, case_sensitive=False, prefix=False)
        if exact_upper:
            acronym_hits += 1
            if _word_boundary_match(hdr_raw, hdr_low, acr, case_sensitive=True, prefix=False) or sender_match:
                header_hits += 1
            weighted_sum += idf_w
        elif sender_match or (hdr_case_i and low_a not in _LOW_PROSE_2CHAR):
            acronym_hits += 1
            header_hits += 1
            weighted_sum += idf_w * 0.9
        elif low_a not in _LOW_PROSE_2CHAR and _word_boundary_match(full_raw, full_low, low_a, case_sensitive=False, prefix=False):
            acronym_hits += 1
            weighted_sum += idf_w * 0.85

    syn_bonus = 0.0
    for syn in expanded_terms:
        low_s = syn.lower()
        if " " in low_s:
            hit_syn = bool(re.search(rf"(?<![A-Za-z0-9]){re.escape(low_s)}(?![A-Za-z0-9])", full_low))
            hdr_syn = bool(re.search(rf"(?<![A-Za-z0-9]){re.escape(low_s)}(?![A-Za-z0-9])", hdr_low))
        else:
            hit_syn = _word_boundary_match(full_raw, full_low, low_s, prefix=(len(low_s) >= 5))
            hdr_syn = _word_boundary_match(hdr_raw, hdr_low, low_s, prefix=(len(low_s) >= 5))
        if hit_syn:
            synonym_hits += 1
            if hdr_syn:
                header_hits += 1
            syn_bonus += 0.45 * _idf(low_s, default_df=max(1, n_docs // 6))

    base_norm = (weighted_sum / total_possible) if total_possible > 0 else 0.0
    syn_norm = min(0.55, (syn_bonus / max(total_possible, 1.0))) if syn_bonus > 0 else 0.0
    lex_score = min(1.0, round(0.75 * base_norm + 0.25 * min(1.0, base_norm + syn_norm), 4)) if total_possible > 0 else 0.0
    if total_possible > 0 and base_norm == 0.0 and syn_hits_ok(synonym_hits):
        lex_score = min(0.55, round(syn_norm, 4))

    has_strong_match = bool(
        primary_hits >= 1
        or (acronym_hits >= 1 and header_hits >= 1)
        or (acronym_hits >= 1 and synonym_hits >= 1)
        or synonym_hits >= 2
    )
    return {
        "lex_score": lex_score,
        "primary_hits": primary_hits,
        "rare_hits": rare_hits,
        "acronym_hits": acronym_hits,
        "synonym_hits": synonym_hits,
        "header_hits": header_hits,
        "has_strong_match": has_strong_match,
    }


def syn_hits_ok(synonym_hits: int) -> bool:
    return int(synonym_hits or 0) > 0


def encode_texts_normalized(encoder: Any, texts: list[str]):
    """Encodes texts using `SatzBrain` encoder (`planck13` or `hash`) into unit float32 vectors."""
    if encoder is None or not texts:
        return None
    clean_texts = [str(t or "")[:640] or " " for t in texts]
    raw_vecs = encoder.encode(clean_texts)
    if np is not None:
        arr = np.asarray(raw_vecs, dtype=np.float32)
        if arr.ndim == 1:
            arr = arr.reshape(1, -1)
        norms = np.linalg.norm(arr, axis=1, keepdims=True)
        norms = np.where(norms > 1e-8, norms, 1.0)
        return (arr / norms).astype(np.float32)
    out: list[list[float]] = []
    for row in raw_vecs:
        vals = [float(x) for x in row]
        n = math.sqrt(sum(v * v for v in vals)) or 1.0
        out.append([v / n for v in vals])
    return out


def encode_vec_i8(vec: Any) -> bytes:
    """Serializes a float vector into `float32 scale + int8 quantized coordinates`."""
    if np is not None:
        arr = np.asarray(vec, dtype=np.float32).reshape(-1)
        if arr.size == 0:
            return b""
        norm = float(np.linalg.norm(arr))
        if norm > 1e-8:
            arr = arr / norm
        scale = max(float(np.max(np.abs(arr))), 1e-6) / 127.0
        q = np.clip(np.round(arr / scale), -127, 127).astype(np.int8)
        return struct.pack("<f", scale) + q.tobytes()
    vals = [float(x) for x in vec]
    if not vals:
        return b""
    norm = math.sqrt(sum(v * v for v in vals)) or 1.0
    vals = [v / norm for v in vals]
    scale = max((abs(v) for v in vals), default=1e-6) / 127.0 or 1e-6
    q_bytes = bytes((max(-127, min(127, int(round(v / scale)))) & 0xFF) for v in vals)
    return struct.pack("<f", scale) + q_bytes


def decode_vec_i8(blob: bytes) -> Any:
    """Deserializes `encode_vec_i8` bytes back to a unit float32 vector."""
    if not blob or len(blob) <= 4:
        return None
    (scale,) = struct.unpack("<f", blob[:4])
    if np is not None:
        arr = np.frombuffer(blob[4:], dtype=np.int8).astype(np.float32) * float(scale)
        norm = float(np.linalg.norm(arr))
        return (arr / norm) if norm > 1e-8 else arr
    coords = struct.unpack(f"<{len(blob) - 4}b", blob[4:])
    vals = [float(c) * float(scale) for c in coords]
    norm = math.sqrt(sum(v * v for v in vals)) or 1.0
    return [v / norm for v in vals]


def cosine_top_k(
    query_vec: Any,
    id_blob_pairs: list[tuple[str, bytes]],
    *,
    top_k: int = 30,
    min_sim: float = 0.12,
) -> list[tuple[str, float]]:
    """Computes fast top-K cosine similarity over quantized `int8` embedding blobs."""
    if query_vec is None or not id_blob_pairs or top_k <= 0:
        return []
    if np is not None:
        qv = np.asarray(query_vec, dtype=np.float32).reshape(-1)
        q_dim = int(qv.size)
        if q_dim <= 0:
            return []
        q_norm = float(np.linalg.norm(qv))
        if q_norm > 1e-8:
            qv = qv / q_norm
        expected_bytes = 4 + q_dim
        ids: list[str] = []
        raw_coords = bytearray()
        for doc_id, blob in id_blob_pairs:
            if blob and len(blob) == expected_bytes:
                ids.append(doc_id)
                raw_coords.extend(blob[4:])
        if not ids:
            return []
        mat = np.frombuffer(raw_coords, dtype=np.int8).reshape(len(ids), q_dim).astype(np.float32)
        norms = np.linalg.norm(mat, axis=1, keepdims=True)
        norms = np.where(norms > 1e-8, norms, 1.0)
        sims = (mat / norms) @ qv
        k = min(int(top_k), len(ids))
        if k < len(ids):
            idx_part = np.argpartition(sims, -k)[-k:]
            idx_sorted = idx_part[np.argsort(sims[idx_part])[::-1]]
        else:
            idx_sorted = np.argsort(sims)[::-1]
        out: list[tuple[str, float]] = []
        for i in idx_sorted:
            sc = float(sims[int(i)])
            if sc >= min_sim:
                out.append((ids[int(i)], round(sc, 4)))
        return out

    # Pure-Python fallback
    qv_py = [float(x) for x in query_vec]
    q_norm_py = math.sqrt(sum(v * v for v in qv_py)) or 1.0
    qv_py = [v / q_norm_py for v in qv_py]
    scored: list[tuple[str, float]] = []
    for doc_id, blob in id_blob_pairs:
        dv = decode_vec_i8(blob)
        if dv is None or len(dv) != len(qv_py):
            continue
        dot = sum(a * b for a, b in zip(qv_py, dv))
        if dot >= min_sim:
            scored.append((doc_id, round(dot, 4)))
    scored.sort(key=lambda x: x[1], reverse=True)
    return scored[:top_k]


def fuse_hybrid_candidates(
    candidates: list[dict[str, Any]],
    *,
    limit: int = 12,
    min_relevance: float = 0.22,
    min_sem_only: float = 0.62,
) -> list[dict[str, Any]]:
    """
    Fuses lexical + semantic candidates via Reciprocal Rank Fusion (`rrf`), combines with
    lexical strength, semantic cosine, and domain boosts/penalties, and gates irrelevant hits.
    """
    if not candidates:
        return []
    max_rrf = (0.55 / 41.0) + (0.45 / 41.0)
    top_lex = max((float(c.get("lex_score") or 0.0) for c in candidates), default=0.0)
    fused: list[dict[str, Any]] = []
    for cand in candidates:
        lex_rank = cand.get("lex_rank")
        sem_rank = cand.get("sem_rank")
        lex_score = float(cand.get("lex_score") or 0.0)
        sem_score = float(cand.get("sem_score") or 0.0)
        extra_boost = float(cand.get("extra_boost") or 0.0)
        penalty = float(cand.get("penalty") or 0.0)
        has_strong_lex = bool(cand.get("has_strong_match"))
        allow_sem_only = bool(cand.get("allow_sem_only", True))

        rrf = 0.0
        if lex_rank is not None and int(lex_rank) >= 1:
            rrf += 0.55 / (40.0 + int(lex_rank))
        if sem_rank is not None and int(sem_rank) >= 1:
            rrf += 0.45 / (40.0 + int(sem_rank))
        rrf_norm = rrf / max_rrf

        raw_rel = (
            0.40 * rrf_norm
            + 0.42 * max(0.0, min(1.0, lex_score))
            + 0.18 * max(0.0, min(1.0, sem_score))
            + extra_boost
            - penalty
        )
        rel = round(max(0.0, min(1.0, raw_rel)), 4)

        passes_gate = bool(
            (has_strong_lex and rel >= min_relevance)
            or (has_strong_lex and penalty <= 0.15 and rel >= 0.18)
            or (
                allow_sem_only
                and top_lex < 0.70
                and sem_score >= min_sem_only
                and rel >= max(min_relevance, 0.28)
                and penalty <= 0.10
            )
        )
        if not passes_gate:
            continue

        row = dict(cand)
        row["relevance_score"] = rel
        row["rrf_score"] = round(rrf, 6)
        fused.append(row)

    fused.sort(
        key=lambda x: (
            float(x.get("relevance_score") or 0.0),
            int(x.get("primary_hits") or 0) + int(x.get("acronym_hits") or 0),
            float(x.get("date") or x.get("published_at") or 0.0),
        ),
        reverse=True,
    )
    return fused[: max(1, int(limit or 12))]
