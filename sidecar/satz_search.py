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
) -> dict[str, Any]:
    """Parses a natural Mail or News query into clean primary terms, acronyms, intent flags, and synonyms."""
    raw = str(raw_text or "").strip()
    norm_domain = "news" if str(domain or "").strip().lower() == "news" else "mail"
    stop_exact = _STOPWORDS_NEWS if norm_domain == "news" else _STOPWORDS_MAIL
    stop_fuzzy = _FUZZY_STOP_BASES_NEWS if norm_domain == "news" else _FUZZY_STOP_BASES_MAIL
    syn_map = _SYNONYMS_NEWS if norm_domain == "news" else _SYNONYMS_MAIL
    ignore_low = {str(x or "").strip().lower() for x in (extra_ignore or set()) if x}

    content_tokens: list[str] = []
    acronyms: list[str] = []
    canonical_stop_hits: set[str] = set()
    seen_low: set[str] = set()

    for piece in raw.split():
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
        if low_c not in seen_low:
            content_tokens.append(cleaned)
            seen_low.add(low_c)

    sender_hints: list[str] = []
    seen_senders: set[str] = set()
    for m in _SENDER_HINT_RE.finditer(raw):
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
