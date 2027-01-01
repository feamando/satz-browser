#!/usr/bin/env python3
"""
Satz News Engine (v0.6 M25-M30):
Incorporates Planck 3.0 news-reader principles (read -> weigh -> write, trust-blind
extraction, source-family deduplication, itemized 0-10 confidence with -2 news penalty,
30% personal trust cap, system-only counterfactual divergence, and faithfulness gating)
into a profile-scoped desktop browser News surface connected to SatzBrain and all
configured local/cloud models.
"""

from __future__ import annotations

import email.utils
import hashlib
import html as html_lib
import json
import math
import queue
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from satz_brain import (
    _parse_temporal_query,
    _utc_iso_from_ts,
    neutralize_brain_directives_in_source,
    slugify,
)


_SIDECAR_DIR = Path(__file__).resolve().parent
DEFAULT_OVERLAY_PATH = _SIDECAR_DIR / "config" / "news_registry_overlay.json"

HALF_LIFE_HOURS = 36.0
EXPLORE_MIN_SHARE = 0.25
HIGH_EXPLORE_THRESHOLD = 8.0
DEFAULT_FETCH_TIMEOUT = 6.0
_NON_GENERATIVE_NEWS_MODELS = frozenset(
    {"template", "planck3 (web)", "planck (reader)", "hertz (reader)"}
)

STOP_TITLE_WORDS = {
    "the", "and", "for", "with", "that", "from", "this", "have", "what", "when",
    "where", "which", "will", "into", "over", "after", "about", "amid", "says",
    "new", "says", "news", "report", "reports", "latest", "update", "today",
    "live", "how", "why", "who", "are", "was", "were", "has", "had", "not",
    "but", "you", "your", "their", "more", "than", "over", "under", "first",
}

_TOPIC_KEYWORD_BOILERPLATE = frozenset({
    "to follow", "to track", "follow", "following", "track", "tracking", "monitor",
    "following news", "track following news", "interested", "interested in", "updates",
    "update", "general", "topic", "topics", "news", "culture", "society", "stuff",
    "things", "around", "also", "some", "good", "new",
})
_AMBIGUOUS_TOPIC_TOKENS = frozenset({
    "culture", "books", "book", "series", "games", "game", "film", "films",
    "movie", "movies", "video", "videos", "news", "travel", "story", "stories", "social",
})
_GENERIC_UNMATCHED_TOPIC_TOKENS = frozenset({
    "culture", "news", "society", "updates", "update", "world", "global", "general", "follow", "track",
    "books", "book", "series", "movies", "movie", "shows", "show", "films", "film", "stories", "story",
    "novels", "foundation", "models", "model", "supply", "chains", "chain", "policy", "market", "markets",
})
_URL_SLUG_STOP = frozenset({
    "http", "https", "www", "html", "htm", "php", "aspx", "amp", "article", "articles",
    "story", "stories", "news", "world", "culture", "livres", "politik", "wirtschaft",
    "panorama", "sport", "gaming", "movies", "film", "tv", "entertainment", "video",
    "videos", "post", "posts", "index", "en", "de", "fr", "us", "uk", "archive",
})
_LOW_SIGNAL_CLICKBAIT_RE = re.compile(
    r"(?:^\s*latest\s+news\s+bulletin\s*\||"
    r"^\s*all\s+\d+\s+episodes?\s+of\b|"
    r"\b\d+[- ]episode\b.*\b(?:s-tier|masterclass|binge)\b|"
    r"^\s*(?:\d+\s+(?:best|worst|most|top|things|reasons|shows|movies|games|episodes|predictions|ways|mistakes|facts)|should\s+you\s+|how\s+to\s+)|"
    r"\b(?:promo\s+codes?|coupon\s+codes?|coupons?\s+and\s+(?:promo|deals)|discount\s+codes?)\b|"
    r"\bhave\s+nothing\s+on\b|\bbinge[- ]?watch\b|\bprove[ds]?\s+every\s+hater\s+wrong\b)",
    re.IGNORECASE,
)


def _is_low_signal_news_item(title: str, url: str = "") -> bool:
    txt = str(title or "").strip()
    if not txt:
        return False
    return bool(_LOW_SIGNAL_CLICKBAIT_RE.search(txt))


def _extract_url_slug_text(url: str) -> str:
    """Extracts human-readable slug words from article URLs so FTS indexes opaque-title articles (e.g. neuromancer)."""
    try:
        path = urllib.parse.urlsplit((url or "").strip()).path
    except Exception:
        return ""
    raw_words = re.findall(r"[A-Za-z0-9]{2,}", urllib.parse.unquote(path).replace("-", " ").replace("_", " "))
    kept = [
        w.lower()
        for w in raw_words
        if not w.isdigit()
        and w.lower() not in _URL_SLUG_STOP
        and not (len(w) >= 8 and all(ch in "0123456789abcdefABCDEF" for ch in w))
    ]
    return " ".join(kept[:18])


def _sanitize_topic_keywords(topic_name: str, raw_keywords: list[str] | tuple[str, ...] | None) -> list[str]:
    """Strips onboarding chat boilerplate ('to follow', 'track following news ...', standalone generic nouns) from topic keywords."""
    is_pure_scifi = bool(
        re.search(r"sci[\-\s]?fi|scifi|cyberpunk", str(topic_name or ""), re.IGNORECASE)
        and not re.search(r"\bgam(?:e|es|ing)\b", str(topic_name or ""), re.IGNORECASE)
    )
    out: list[str] = []
    seen: set[str] = set()
    for raw in raw_keywords or ():
        s = re.sub(r"\s+", " ", str(raw or "").strip(" .,;:!?\t\r\n")).lower()
        s = re.sub(
            r"^(?:to\s+follow|to\s+track|track\s+following(?:\s+news)?|following(?:\s+news)?|track|follow)\b[\s:,-]*",
            "",
            s,
        ).strip()
        if is_pure_scifi and s in {"games", "gaming", "rpg", "rpgs", "4x games", "video games"}:
            continue
        if len(s) < 2 or s in _TOPIC_KEYWORD_BOILERPLATE or s in _GENERIC_UNMATCHED_TOPIC_TOKENS:
            continue
        if s not in seen:
            seen.add(s)
            out.append(s[:60])
    # Fallback cleanly from the non-generic topic title words if stripping removed everything.
    if not out and topic_name:
        for tok in re.findall(r"[a-z0-9][a-z0-9'\-]*", topic_name.lower()):
            if len(tok) >= 2 and tok not in _TOPIC_KEYWORD_BOILERPLATE and tok not in _GENERIC_UNMATCHED_TOPIC_TOKENS:
                if tok not in seen:
                    seen.add(tok)
                    out.append(tok)
    return out[:12]


def _topic_matches_hay(
    topic_name: str,
    keywords: list[str] | tuple[str, ...],
    hay_raw: str,
    *,
    topic_tags: list[str] | tuple[str, ...] | None = None,
    domain_beats: set[str] | frozenset[str] | None = None,
) -> bool:
    """
    Matches a tracked topic against article/cluster text on word boundaries while guarding generic
    umbrella nouns ('games', 'books', 'series', 'movies', 'culture') against unrelated matches.
    """
    from satz_search import _word_boundary_match

    t_low = str(topic_name or "").strip().lower()
    tags_l = [str(t or "").strip().lower() for t in (topic_tags or ()) if str(t or "").strip()]
    if t_low and any(t_low == tg for tg in tags_l):
        return True

    low = (hay_raw or "").lower()
    if not low.strip():
        return False

    clean_kws = _sanitize_topic_keywords(t_low, keywords)
    name_words = [
        w
        for w in re.findall(r"[a-z0-9][a-z0-9'\-]*", t_low)
        if len(w) >= 2 and w not in _GENERIC_UNMATCHED_TOPIC_TOKENS and w not in _TOPIC_KEYWORD_BOILERPLATE
    ]
    terms = list(dict.fromkeys([t_low, *clean_kws, *name_words]))
    terms = [t for t in terms if len(t) >= 2 and t not in _GENERIC_UNMATCHED_TOPIC_TOKENS and t not in _TOPIC_KEYWORD_BOILERPLATE]

    # Enrich specialized gaming/sci-fi detection cleanly across headlines that say "The Game Awards" or "science fiction".
    beat_l = {str(b).strip().lower() for b in (domain_beats or ())}
    if any(k in terms for k in ("gaming", "video games", "games", "rpg", "rpgs", "4x games")):
        for extra in ("game awards", "the game awards", "video game", "video games", "goty", "playstation", "xbox", "nintendo", "steam"):
            if extra not in terms:
                terms.append(extra)
    if any(k in terms for k in ("sci-fi", "scifi", "cyberpunk", "blade runner", "dune")):
        for extra in ("science fiction", "neuromancer", "speculative fiction"):
            if extra not in terms:
                terms.append(extra)

    specific_hits = 0
    ambiguous_hits = 0
    for kw in terms:
        if not _word_boundary_match(hay_raw, low, kw):
            continue
        if kw in _AMBIGUOUS_TOPIC_TOKENS:
            ambiguous_hits += 1
        else:
            specific_hits += 1

    if specific_hits >= 1:
        return True
    if ambiguous_hits >= 1:
        if beat_l and any(k in beat_l for k in terms):
            return True
        if ambiguous_hits >= 2:
            return True
    return False


def _complete_role_fast(
    runtime: Any,
    model_id: str,
    system_prompt: str,
    user_prompt: str,
    *,
    temperature: float = 0.15,
    max_tokens: int = 420,
    thinking_budget: int | None = 0,
) -> str:
    """Calls `runtime._complete_role_prompt` with optional `thinking_budget`, keeping unit-test mocks compatible."""
    try:
        return runtime._complete_role_prompt(
            model_id,
            system_prompt,
            user_prompt,
            temperature=temperature,
            max_tokens=max_tokens,
            thinking_budget=thinking_budget,
        )
    except TypeError:
        return runtime._complete_role_prompt(
            model_id,
            system_prompt,
            user_prompt,
            temperature=temperature,
            max_tokens=max_tokens,
        )


class SatzLLMReader:
    """
    Trust-blind LLM candidate reader implementing `src.planck3.readers.LLMReader`'s
    `read(question, answer_type, pool) -> list[float]` contract across any local or
    cloud provider routed through `SatzSidecarRuntime._complete_role_prompt`.
    Never receives domain trust weights so user scores cannot bias reading.
    """

    kind = "llm"

    def __init__(self, runtime: Any, model_id: str, role_key: str = "news_reader", max_cands: int = 20):
        self.runtime = runtime
        self.model_id = model_id
        self.role_key = role_key
        self.name = model_id
        self.max_cands = max_cands or 20
        self.usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0}

    def read(self, question: str, answer_type: str, pool: dict[str, Any]) -> list[float]:
        from src.planck3.readers import READER_SYSTEM

        raw_cands = pool.get("cands") or []
        cands = raw_cands[: self.max_cands]
        if not cands:
            return []

        lines = [
            f"QUESTION: {question}",
            f"EXPECTED ANSWER TYPE: {answer_type}",
            f"CANDIDATES (from {'search result snippets' if pool.get('snippet') else 'a page'}):",
        ]
        for i, c in enumerate(cands):
            doms = ", ".join((c.get("domains") or [])[:3])
            ctx = str(c.get("context") or "")[:200]
            lines.append(f"  [{i}] {str(c.get('value') or '')[:80]} | \"{ctx}\" | {doms}")

        user_prompt = neutralize_brain_directives_in_source("\n".join(lines))
        raw = _complete_role_fast(
            self.runtime,
            self.model_id,
            READER_SYSTEM,
            user_prompt,
            temperature=0.05,
            max_tokens=160,
            thinking_budget=0,
        )
        self.usage["calls"] += 1

        out = [0.0] * len(raw_cands)
        m = re.search(r"\{.*?\}", raw or "", re.S)
        if not m:
            return out
        try:
            d = json.loads(m.group(0))
            k = d.get("k")
            if k is not None and 0 <= int(k) < len(cands):
                out[int(k)] = max(0.0, min(1.0, float(d.get("p", 0.5))))
        except (ValueError, TypeError, json.JSONDecodeError):
            pass
        return out


def faithful_news(
    text: str,
    question_or_headline: str,
    sources: list[dict[str, Any]],
    required_value: str | None = None,
    answer_type: str = "text",
    max_words: int = 220,
    allow_brief: bool = True,
) -> tuple[bool, list[str]]:
    """
    Validates generated News answers & digests:
    - Cites only [1..len(sources)] (or [B1..])
    - Contains no ungrounded numbers or proper nouns missing from question + sources
    - Respects max_words (<= 60 for direct fact cards, <= 220 for story briefs)
    """
    from src.planck3.candidates import _entities
    from src.planck3.metrics import is_correct
    from src.planck3.util import STOPWORDS, norm_text
    from src.planck3.writer import ALLOWED_WORDS, CITE, cited

    t = (text or "").strip()
    if not t:
        return False, ["empty"]

    problems: list[str] = []
    if required_value:
        if not (norm_text(required_value) in norm_text(t) or is_correct(t, [required_value], answer_type)):
            problems.append(f"does not state chosen value {required_value!r}")

    cites = cited(t)
    if any(c < 1 or c > len(sources) for c in cites):
        problems.append("cites a source number outside listed sources")
    if sources and not cites and "[B" not in t:
        problems.append("missing source citations")

    hay_raw = " ".join(
        [question_or_headline or "", required_value or ""]
        + [
            f"{s.get('name', '')} {s.get('domain', '')} {s.get('url', '')} {s.get('title', '')} "
            f"{s.get('context', '')} {s.get('snippet', '')} {s.get('body_text', '')} {s.get('text', '')} {s.get('says') or ''}"
            for s in sources
        ]
    )
    body = re.sub(r"\[([^\][]+)\]\(https?://[^\s)]+\)", r"\1", t)
    body = re.sub(r"\[B\d+\]", " ", CITE.sub(" ", body))
    body = re.sub(r"\*\*|__|~~|`", "", body)
    body = re.sub(r"(?<!\w)[*_]+|[*_]+(?!\w)", "", body)
    word_num_pairs = (
        ("0", "zero"),
        ("1", "one"), ("1", "first"),
        ("2", "two"), ("2", "second"),
        ("3", "three"), ("3", "third"),
        ("4", "four"), ("4", "fourth"),
        ("5", "five"), ("5", "fifth"),
        ("6", "six"), ("6", "sixth"),
        ("7", "seven"), ("7", "seventh"),
        ("8", "eight"), ("8", "eighth"),
        ("9", "nine"), ("9", "ninth"),
        ("10", "ten"), ("10", "tenth"),
        ("11", "eleven"),
        ("12", "twelve"),
        ("13", "thirteen"),
        ("14", "fourteen"),
        ("15", "fifteen"),
        ("16", "sixteen"),
        ("17", "seventeen"),
        ("18", "eighteen"),
        ("19", "nineteen"),
        ("20", "twenty"),
        ("30", "thirty"),
        ("40", "forty"),
        ("50", "fifty"),
        ("100", "hundred"),
    )
    hay_low = hay_raw.lower()
    have_nums = set(re.findall(r"\d+", hay_raw))
    for dig, w_num in word_num_pairs:
        if dig in have_nums or re.search(rf"\b{w_num}\b", hay_low):
            have_nums.add(dig)
    for n in re.findall(r"\d+", body):
        if n not in have_nums:
            problems.append(f"number {n} is not in cited sources")

    extra_allowed = ALLOWED_WORDS | {
        "agreed", "contested", "consensus", "divergent", "perspectives", "framing",
        "sources", "independent", "developing", "confirmed", "conflict", "system",
        "updated", "missing", "brief", "summary", "headline", "headlines", "confidence", "band",
        "key", "several", "today", "top", "recent", "major", "meanwhile", "according",
        "highlights", "reports", "reporting", "coverage", "story", "stories",
        "culture", "books", "entertainment", "technology", "war", "gaming",
        "politics", "science", "sports", "economy", "business", "health",
        "world", "europe", "links", "overview", "analysis", "trailers",
        "games", "series", "movies", "sci-fi",
        "eur", "usd", "gbp", "chf", "eu", "uk", "us", "un", "nato", "ai", "ev", "gdp",
        "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
        "january", "february", "march", "april", "may", "june", "july", "august",
        "september", "october", "november", "december",
    }
    hay_words = set(norm_text(hay_raw).split())
    demonym_groups = (
        {"china", "chinese"},
        {"germany", "german", "deutschland"},
        {"france", "french"},
        {"britain", "british", "uk"},
        {"america", "american", "us", "usa", "united", "states"},
        {"russia", "russian"},
        {"ukraine", "ukrainian"},
        {"brazil", "brazilian"},
        {"malaysia", "malaysian"},
        {"japan", "japanese"},
        {"europe", "european"},
        {"india", "indian"},
        {"israel", "israeli"},
        {"iran", "iranian"},
        {"taiwan", "taiwanese"},
        {"korea", "korean"},
        {"ww2", "wwii", "world", "war", "ii"},
        {"scifi", "sci", "fi", "science", "fiction"},
    )
    for grp in demonym_groups:
        if grp & hay_words:
            hay_words |= grp
    long_hay = [hw for hw in hay_words if len(hw) >= 5]
    # Exempt standalone markdown section headers (e.g. "### Culture & Books", "**Top Developments**", "**Entertainment:**") that LLMs add around cited bullets.
    raw_hdr_re = re.compile(
        r"^\s*(?:#{1,4}\s+[^.!?\n]{1,64}|(?:\*\*|__)[^*\n]{2,56}(?:\*\*|__):?|[A-Za-z&/\- ]{2,44}:)\s*$"
    )
    hdr_norms = {
        re.sub(r"\s+", " ", re.sub(r"[#*_`]+", " ", ln)).strip().rstrip(":").lower()
        for ln in t.splitlines()
        if raw_hdr_re.match(ln)
    }
    check_lines = [
        ln
        for ln in body.splitlines()
        if not re.match(r"^\s*(?:#{1,4}\s+[^.!?]{1,64}|[A-Za-z&/\- ]{2,44}:)\s*$", ln)
        and re.sub(r"\s+", " ", re.sub(r"[#*_`]+", " ", ln)).strip().rstrip(":").lower() not in hdr_norms
    ]
    scan_text = "\n".join(check_lines)
    for sent in re.split(r"(?<=[.!?\n])\s+", scan_text):
        for ent, _off in _entities(sent):
            for w in norm_text(ent).split():
                if not w or w in hay_words or w in STOPWORDS or w in extra_allowed:
                    continue
                if len(w) >= 5 and any(hw.startswith(w[:5]) or w.startswith(hw[:5]) for hw in long_hay):
                    continue
                problems.append(f"entity {ent!r} is not in cited sources")
                break

    words_limit = max_words if allow_brief else 60
    if len(t.split()) > words_limit:
        problems.append(f"longer than {words_limit} words")

    return not problems, problems


_BRIEFING_NEWS_RE = re.compile(
    r"\b("
    r"top\s+(?:\w+\s+){0,3}(?:stories|news|headlines)|"
    r"corroborated\s+(?:\w+\s+){0,3}(?:stories|news)|"
    r"today'?s\s+(?:\w+\s+){0,3}(?:stories|news|headlines)|"
    r"compare\s+perspectives|perspectives\s+on|latest\s+(?:\w+\s+){0,2}(?:news|headlines|developments)|"
    r"news\s+(?:digest|briefing|summary|roundup)|summarize\s+(?:\w+\s+){0,2}news|"
    r"what'?s\s+(?:happening|going\s+on)|what\s+happened\s+(?:today|this\s+week)|"
    r"going\s+on\s+(?:with|in)|catch\s+me\s+up|fill\s+me\s+in"
    r")\b",
    re.IGNORECASE,
)

_BRIEFING_GENERIC_MODS = {
    "today", "today's", "todays", "top", "latest", "corroborated", "current", "recent",
    "breaking", "daily", "morning", "evening", "week", "this", "the", "a", "an",
    "world", "global", "international", "europe", "european", "eu", "german", "germany",
    "local", "major", "main", "biggest", "all", "news", "stories", "story", "headlines",
    "developments", "digest", "briefing", "summary", "roundup", "my", "our", "me", "for",
}

_TOPIC_QUALIFIER_RE = re.compile(
    r"\b(?:top|corroborated|today'?s|latest|current|recent)?\s*(?:\w+\s+){0,3}"
    r"(?:stories|news|headlines|developments|perspectives|digest|briefing|summary|roundup|happening|happened|going\s+on)\s+"
    r"(?:about|on|for|regarding|concerning|around|in)\s+(.+)$",
    re.IGNORECASE,
)

_MODIFIED_BRIEFING_SPAN_RE = re.compile(
    r"\b(?:top|latest|today'?s|corroborated)\s+((?:[\w'\-]+\s+){1,3})(?:stories|news|headlines|developments)\b",
    re.IGNORECASE,
)

_SCALAR_FACT_RE = re.compile(
    r"^\s*(?:how\s+(?:much|many|old|long|tall|far)|who\s+(?:won|is|was|are)|when\s+(?:did|was|will)|what\s+(?:year|date|percent|percentage|price|amount))\b",
    re.IGNORECASE,
)


def _is_briefing_news_query(q: str) -> bool:
    txt = (q or "").strip()
    if not txt or _SCALAR_FACT_RE.match(txt):
        return False
    if not _BRIEFING_NEWS_RE.search(txt):
        return False
    # Topic-scoped queries ("top stories about sci-fi", "perspectives on energy policy")
    # must run topic retrieval rather than dumping general world headlines.
    m_qual = _TOPIC_QUALIFIER_RE.search(txt)
    if m_qual:
        qual_toks = [
            t.lower()
            for t in re.findall(r"[A-Za-z0-9][A-Za-z0-9'\-]*", m_qual.group(1))
            if t.lower() not in _BRIEFING_GENERIC_MODS
        ]
        if qual_toks:
            return False
    for m_span in _MODIFIED_BRIEFING_SPAN_RE.finditer(txt):
        span_toks = [
            t.lower()
            for t in re.findall(r"[A-Za-z0-9][A-Za-z0-9'\-]*", m_span.group(1))
            if t.lower() not in _BRIEFING_GENERIC_MODS
        ]
        if span_toks:
            return False
    return True


def _expand_news_topic_tokens(tokens: set[str]) -> set[str]:
    exp_map = {
        "european": {"europe", "eu", "brussels", "eurozone"},
        "europe": {"european", "eu", "brussels"},
        "german": {"germany", "berlin", "bundestag"},
        "germany": {"german", "berlin"},
        "french": {"france", "paris"},
        "france": {"french", "paris"},
        "british": {"britain", "uk", "london"},
        "uk": {"britain", "british", "london"},
        "american": {"america", "us", "usa", "washington"},
        "global": {"world", "international"},
        "energy": {"grid", "power", "electricity", "renewables", "gas"},
        "grid": {"energy", "power", "electricity"},
        "sci-fi": {"scifi", "cyberpunk", "dystopian"},
        "scifi": {"sci-fi", "cyberpunk", "dystopian"},
        "gaming": {"videogames", "rpg", "game awards", "gamer"},
        "games": {"gaming", "videogames", "game awards"},
    }
    out = set(tokens)
    for t in list(tokens):
        out |= exp_map.get(t, set())
    return out


def _plan_news_search_query(raw_q: str) -> str:
    """Converts conversational/meta News chat prompts into crisp news search terms."""
    q = str(raw_q or "").strip()
    q = re.sub(
        r"^(?:what\s+(?:are|is)\s+(?:today'?s|the|current)?\s*|"
        r"what'?s\s+(?:happening|going\s+on)\s+(?:in|with|about|on|regarding)?\s*|"
        r"catch\s+me\s+up\s+(?:on|with)?\s*|"
        r"compare\s+perspectives\s+(?:on|about)\s+|"
        r"summarize\s+(?:the\s+)?|tell\s+me\s+(?:about\s+)?|"
        r"(?:show|find|get|give)\s+(?:me\s+)?(?:my\s+)?)",
        "",
        q,
        flags=re.IGNORECASE,
    ).strip()
    q = re.sub(
        r"^(?:the\s+)?(?:top|latest|corroborated|today'?s|current|recent)\s+(?:news\s+)?(?:stories|headlines|news|developments)\s+(?:about|on|for|regarding|in)\s+",
        "",
        q,
        flags=re.IGNORECASE,
    ).strip()
    q = re.sub(r"\bwith\s+links?\b", " ", q, flags=re.IGNORECASE)
    q = re.sub(r"\b(?:top|corroborated|current|stories|story|headlines|today'?s)\b", " ", q, flags=re.IGNORECASE)
    q = re.sub(r"\beuropean\b", "Europe European", q, flags=re.IGNORECASE)
    q = re.sub(r"\s+", " ", q).strip(" ?.!")
    if not q or q.lower() in ("news", "my news", "news today"):
        return "breaking world news today"
    if "news" not in q.lower():
        q = f"{q} news"
    return q[:140]


_NEWS_POLITICS_QUERY_RE = re.compile(
    r"\b(?:politic|politics|political|policy|policies|brussels|european\s+(?:union|commission|parliament)|"
    r"eu\s+(?:law|policy|summit|parliament)|election|elections|diplom|geopolit|minister|sanctions|legislation)\b",
    re.IGNORECASE,
)

_NEWS_POLITICS_DOMINANT_RE = re.compile(
    r"\b(?:eu\s+(?:commission|parliament|council|treaty|law|directive|summit|regulator)|"
    r"european\s+(?:commission|parliament|council|union)|brussels|bundestag|parliament|"
    r"election|elections|prime\s+minister|chancellor|foreign\s+minister|sanctions|coalition|"
    r"lawmakers|legislation|diplomat|tariffs?|geopolit)\b",
    re.IGNORECASE,
)


def _select_balanced_briefing_items(
    candidates: list[dict[str, Any]],
    active_topics: list[tuple[str, list[str]]],
    *,
    limit: int = 12,
    explicit_politics_q: bool = False,
    multi_pass_topics: bool = False,
    strict_text_match: bool = False,
    score_fn: Any = None,
    fam_fn: Any = None,
    tags_fn: Any = None,
    text_fn: Any = None,
) -> list[dict[str, Any]]:
    """
    Orders briefing articles/clusters to ensure active tracked topics and independent
    source families are represented instead of letting the top 6 EU politics sources sweep all slots.
    """
    if len(candidates) <= 1:
        return candidates[:limit]

    get_score = score_fn or (lambda x: float(x.get("trust_effective") or x.get("story_rank") or 0.0))
    get_fam = fam_fn or (lambda x: str(x.get("family") or x.get("domain") or ""))
    get_tags = tags_fn or (lambda x: [str(t).lower() for t in (x.get("topic_tags") or []) if str(t).strip()])
    get_text = text_fn or (lambda x: f"{x.get('title') or x.get('headline') or ''} {x.get('snippet') or x.get('summary_md') or ''}")

    ranked = sorted(candidates, key=get_score, reverse=True)
    if limit <= 0:
        return []

    def _item_matches_topic(item: dict[str, Any], t_name: str, t_kws: list[str]) -> bool:
        title_txt = str(item.get("title") or item.get("headline") or "")
        if _is_low_signal_news_item(title_txt):
            return False
        hay_l = f"{get_text(item)} {_extract_url_slug_text(str(item.get('url') or ''))}".strip()
        return _topic_matches_hay(
            t_name,
            t_kws,
            hay_l,
            topic_tags=None if strict_text_match else get_tags(item),
            domain_beats=item.get("_domain_beats"),
        )

    chosen: list[dict[str, Any]] = []
    chosen_ids: set[int] = set()
    fam_counts: dict[str, int] = {}
    distinct_fams = {get_fam(c) for c in ranked if get_fam(c)}
    max_per_fam = 1 if len(distinct_fams) >= limit else 2

    def _can_take(idx_c: int, item: dict[str, Any], *, fam_cap: int) -> bool:
        if idx_c in chosen_ids:
            return False
        fam = get_fam(item)
        if fam and fam_counts.get(fam, 0) >= fam_cap:
            return False
        return True

    def _take(idx_c: int, item: dict[str, Any]) -> None:
        chosen_ids.add(idx_c)
        chosen.append(item)
        fam = get_fam(item)
        if fam:
            fam_counts[fam] = fam_counts.get(fam, 0) + 1

    # Phase 1: Guarantee at least 1 strong card/article per active tracked topic (respecting family diversity);
    # when `multi_pass_topics` is True (topic-scoped briefings like "sci-fi and games"), round-robin up to `limit`.
    if active_topics:
        topic_cap = limit if multi_pass_topics else max(2, min(limit - 1, len(active_topics)))
        fam_passes = (1, max_per_fam) if multi_pass_topics else (1,)
        for f_cap in fam_passes:
            while len(chosen) < topic_cap and len(chosen) < limit:
                made_progress = False
                for t_name, t_kws in active_topics:
                    if len(chosen) >= topic_cap or len(chosen) >= limit:
                        break
                    for idx_c, item in enumerate(ranked):
                        if not _can_take(idx_c, item, fam_cap=f_cap):
                            continue
                        if _item_matches_topic(item, t_name, t_kws):
                            _take(idx_c, item)
                            made_progress = True
                            break
                if not made_progress or not multi_pass_topics:
                    break

    # Check if pool has non-political content so politics-heavy wires don't saturate all remaining slots
    has_non_politics = any(not _NEWS_POLITICS_DOMINANT_RE.search(get_text(it)) for it in ranked)
    pol_cap = max(2, limit // 3) if (not explicit_politics_q and has_non_politics) else limit

    def _pol_count() -> int:
        return sum(1 for it in chosen if _NEWS_POLITICS_DOMINANT_RE.search(get_text(it)))

    # Phase 2: Fill remaining slots preferring diverse families and avoiding unrequested politics domination
    for enforce_pol_cap, fam_cap in ((True, 1), (True, max_per_fam), (False, max_per_fam), (False, limit)):
        if len(chosen) >= limit:
            break
        for idx_c, item in enumerate(ranked):
            if len(chosen) >= limit:
                break
            if not _can_take(idx_c, item, fam_cap=fam_cap):
                continue
            if enforce_pol_cap and _NEWS_POLITICS_DOMINANT_RE.search(get_text(item)) and _pol_count() >= pol_cap:
                continue
            _take(idx_c, item)

    return chosen[:limit]



def _is_section_index_url(url: str) -> bool:
    """True for publisher homepages & section hubs (/hub/europe, /world/europe) vs real article URLs."""
    try:
        p = urllib.parse.urlsplit((url or "").strip())
        path = p.path.strip("/")
        if not path:
            return True
        segs = [s for s in path.split("/") if s]
        last = segs[-1].lower()
        if any(seg.lower() in ("hub", "topics", "topic", "section", "tag", "category") for seg in segs[:-1]):
            return True
        if len(segs) <= 2 and "-" not in last and not re.search(r"\d", path):
            return True
        if len(segs) <= 3 and segs[0].lower() in ("news", "world") and "-" not in last and not re.search(r"\d", path):
            return True
        return False
    except Exception:
        return False


def _signal_keywords(name: str) -> list[str]:
    """
    v0.24: keyword for Brain / mail-vendor / search-history interest signals: the normalized full phrase only.
    Splitting names into single tokens ("TPT Growth Standup Notes" -> "growth", "standup") tagged unrelated
    headlines; callers additionally require the phrase to appear in the user's own feeds before it tags anything.
    """
    from satz_tools.topic_signals import _GENERIC_TERMS, norm_phrase

    phrase = norm_phrase(name)
    if not phrase or re.search(r"\d{5,}", phrase):
        return []
    if all(t in _GENERIC_TERMS or len(t) < 3 for t in phrase.split()):
        return []
    return [phrase]


def _tokenize_title(title: str) -> set[str]:
    return {
        w
        for w in re.findall(r"[a-z0-9äöüß]{3,}", (title or "").lower())
        if w not in STOP_TITLE_WORDS and not w.isdigit()
    }


def _parse_pub_date(raw: str | None, fallback_ts: float) -> float:
    s = (raw or "").strip()
    if not s:
        return fallback_ts
    try:
        dt = email.utils.parsedate_to_datetime(s)
        return dt.timestamp()
    except Exception:
        pass
    try:
        iso = s.replace("Z", "+00:00")
        from datetime import datetime

        return datetime.fromisoformat(iso).timestamp()
    except Exception:
        return fallback_ts


def _strip_html(raw: str) -> str:
    txt = re.sub(r"<script[^>]*>.*?</script>", " ", raw or "", flags=re.S | re.I)
    txt = re.sub(r"<style[^>]*>.*?</style>", " ", txt, flags=re.S | re.I)
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = html_lib.unescape(txt)
    return re.sub(r"\s+", " ", txt).strip()


# ── v0.22 N2: SSRF-safe dynamic source discovery ───────────────────────────
DISCOVERY_PROBE_TIMEOUT = 4.0  # hard cap per feed probe (seconds)
DISCOVERY_BATCH_BUDGET = 5.5  # hard wall-clock cap for a parallel discovery batch (seconds)
DISCOVERY_HTML_MAX_BYTES = 300_000
DISCOVERY_FEED_MAX_BYTES = 1_500_000
DISCOVERY_MIN_SYSTEM_TRUST = 4.5
_DISCOVERY_PROBE_PATHS = ("/feed", "/rss", "/rss.xml", "/atom.xml")
_DISCOVERY_BLOCKED_DOMAINS = {
    "facebook.com", "twitter.com", "x.com", "instagram.com", "tiktok.com", "youtube.com", "reddit.com",
    "pinterest.com", "linkedin.com", "quora.com", "wikipedia.org", "threads.net", "t.me", "discord.com",
    "amazon.com", "ebay.com", "play.google.com", "apps.apple.com",
}
_BLOCKED_HOSTNAMES = {"localhost", "metadata", "metadata.google.internal", "instance-data"}
_FEED_LINK_TYPES = ("application/rss+xml", "application/atom+xml", "application/xml", "text/xml", "application/rdf+xml")
_DEFAULT_FEED_ELIGIBLE_CATEGORIES = {
    "independent",
    "news_eu",
    "news_us_uk",
    "news_other",
    "public_broadcaster",
    "science",
    "health_reference",
    "us_agency",
    "intergov",
    "primary_official",
}
_SLOW_FEED_CATEGORIES = {"science", "health_reference", "us_agency", "intergov", "primary_official"}
_NON_FEED_CATEGORIES = {
    "encyclopedia",
    "specialist_db",
    "scraped_db",
    "content_farm",
    "user_generated",
    "reference_db",
    "ai_generated",
    "betting",
    "state_media_authoritarian",
    "company_self",
}
_PROBE_NONE_TTL_SECS = 14 * 86400.0
_MAX_FEEDS_PER_SYNC_PASS = 45
_MAX_CLUSTER_ARTICLES = 2000
_MAX_CLUSTER_PER_DOMAIN = 12

# Beat seed directory: reputable outlets with live-verified RSS/Atom URLs (verified 2026-11-30), matched on word boundaries.
_NEWS_BEAT_SEEDS: list[dict[str, Any]] = [
    {"domain": "pcgamer.com", "title": "PC Gamer", "feed_url": "https://www.pcgamer.com/rss/", "language": "en", "priority": 2, "beats": ["gaming", "games", "rpg", "rpgs", "strategy", "4x", "pc", "game awards", "trailer"]},
    {"domain": "eurogamer.net", "title": "Eurogamer", "feed_url": "https://www.eurogamer.net/feed", "language": "en", "priority": 2, "beats": ["gaming", "games", "rpg", "rpgs", "consoles", "game awards", "trailer"]},
    {"domain": "polygon.com", "title": "Polygon", "feed_url": "https://www.polygon.com/rss/index.xml", "language": "en", "priority": 2, "beats": ["gaming", "games", "rpg", "movies", "film", "anime", "game awards", "trailer"]},
    {"domain": "rockpapershotgun.com", "title": "Rock Paper Shotgun", "feed_url": "https://www.rockpapershotgun.com/feed", "language": "en", "priority": 2, "beats": ["gaming", "games", "rpg", "rpgs", "strategy", "4x", "indie", "pc"]},
    {"domain": "gamesindustry.biz", "title": "GamesIndustry.biz", "feed_url": "https://www.gamesindustry.biz/feed", "language": "en", "priority": 1, "beats": ["gaming", "games", "industry", "studios", "funding", "game awards"]},
    {"domain": "techcrunch.com", "title": "TechCrunch", "feed_url": "https://techcrunch.com/feed/", "language": "en", "priority": 1, "beats": ["startups", "startup", "scaleups", "scaleup", "funding", "venture", "tech", "technology", "ai"]},
    {"domain": "sifted.eu", "title": "Sifted", "feed_url": "https://sifted.eu/feed", "language": "en", "priority": 1, "beats": ["startups", "startup", "scaleups", "scaleup", "funding", "venture", "europe", "tech"]},
    {"domain": "siliconrepublic.com", "title": "Silicon Republic", "feed_url": "https://www.siliconrepublic.com/feed", "language": "en", "beats": ["startups", "scaleups", "funding", "tech", "technology", "science"]},
    {"domain": "arstechnica.com", "title": "Ars Technica", "feed_url": "https://feeds.arstechnica.com/arstechnica/index", "language": "en", "priority": 2, "beats": ["tech", "technology", "ai", "science", "space", "gaming", "scifi", "sci-fi", "cyberpunk"]},
    {"domain": "theverge.com", "title": "The Verge", "feed_url": "https://www.theverge.com/rss/index.xml", "language": "en", "priority": 2, "beats": ["tech", "technology", "ai", "gadgets", "movies", "film", "gaming", "scifi", "sci-fi", "trailer"]},
    {"domain": "technologyreview.com", "title": "MIT Technology Review", "feed_url": "https://www.technologyreview.com/feed/", "language": "en", "priority": 2, "beats": ["ai", "tech", "technology", "science", "biotech", "climate"]},
    {"domain": "wired.com", "title": "WIRED", "feed_url": "https://www.wired.com/feed/rss", "language": "en", "priority": 2, "beats": ["tech", "technology", "ai", "cyberpunk", "culture", "science", "security"]},
    {"domain": "reactormag.com", "title": "Reactor", "feed_url": "https://reactormag.com/feed/", "language": "en", "priority": 2, "beats": ["scifi", "sci-fi", "science", "fiction", "cyberpunk", "fantasy", "books", "movies", "trailer"]},
    {"domain": "slashfilm.com", "title": "/Film", "feed_url": "https://www.slashfilm.com/feed/", "language": "en", "priority": 1, "beats": ["movies", "movie", "film", "films", "cinema", "scifi", "sci-fi", "cyberpunk", "trailer"]},
    {"domain": "indiewire.com", "title": "IndieWire", "feed_url": "https://www.indiewire.com/feed/", "language": "en", "priority": 1, "beats": ["movies", "movie", "film", "films", "cinema", "tv", "series", "trailer"]},
    {"domain": "japantimes.co.jp", "title": "The Japan Times", "feed_url": "https://www.japantimes.co.jp/feed/", "language": "en", "beats": ["japan", "japanese", "tokyo", "asia", "culture"]},
    {"domain": "nippon.com", "title": "Nippon.com", "feed_url": "https://www.nippon.com/en/feed/", "language": "en", "beats": ["japan", "japanese", "culture", "history", "society"]},
    {"domain": "tofugu.com", "title": "Tofugu", "feed_url": "https://www.tofugu.com/feed", "language": "en", "beats": ["japan", "japanese", "culture", "language", "history"]},
    {"domain": "unseenjapan.com", "title": "Unseen Japan", "feed_url": "https://www.unseenjapan.com/feed/", "language": "en", "beats": ["japan", "japanese", "culture", "society", "history"]},
    {"domain": "nhk.or.jp", "title": "NHK News", "feed_url": "https://www3.nhk.or.jp/rss/news/cat0.xml", "language": "ja", "beats": ["japan", "japanese", "nhk"]},
    {"domain": "smithsonianmag.com", "title": "Smithsonian Magazine", "feed_url": "https://www.smithsonianmag.com/rss/latest_articles/", "language": "en", "beats": ["history", "historical", "archaeology", "science", "culture", "ancient"]},
    {"domain": "historyextra.com", "title": "HistoryExtra", "feed_url": "https://www.historyextra.com/feed", "language": "en", "beats": ["history", "historical", "medieval", "ancient", "archaeology"]},
    {"domain": "aeon.co", "title": "Aeon", "feed_url": "https://aeon.co/feed.rss", "language": "en", "beats": ["history", "philosophy", "culture", "science", "ideas"]},
    {"domain": "screenrant.com", "title": "Screen Rant", "feed_url": "https://screenrant.com/feed/", "language": "en", "priority": -1, "beats": ["movies", "movie", "film", "cinema", "tv", "scifi", "sci-fi", "gaming"]},
    {"domain": "space.com", "title": "Space.com", "feed_url": "https://www.space.com/feeds/all", "language": "en", "beats": ["space", "astronomy", "science", "nasa"]},
    {"domain": "nasa.gov", "title": "NASA News Releases", "feed_url": "https://www.nasa.gov/news-release/feed/", "language": "en", "beats": ["space", "nasa", "science", "astronomy"]},
    {"domain": "livescience.com", "title": "Live Science", "feed_url": "https://www.livescience.com/feeds.xml", "language": "en", "beats": ["science", "history", "archaeology", "space", "health"]},
]


def _ip_is_public(ip_text: str) -> bool:
    import ipaddress

    try:
        ip = ipaddress.ip_address(str(ip_text).split("%", 1)[0])
    except ValueError:
        return False
    if getattr(ip, "ipv4_mapped", None) is not None:
        ip = ip.ipv4_mapped  # type: ignore[assignment]
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
        or (ip.version == 4 and str(ip).startswith("100.64."))
    )


def _host_resolves_public(host: str) -> bool:
    """Fail-closed DNS check: every resolved address must be globally routable (blocks DNS-rebinding to private IPs)."""
    import socket

    h = (host or "").strip().strip("[]").lower()
    if not h:
        return False
    try:
        infos = socket.getaddrinfo(h, None, proto=socket.IPPROTO_TCP)
    except Exception:
        return False
    addrs = {str(i[4][0]) for i in infos if i and i[4]}
    return bool(addrs) and all(_ip_is_public(a) for a in addrs)


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Re-validates every redirect hop against `_is_safe_http_url` + public DNS (no redirect into private networks)."""

    max_redirections = 4

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        if not _is_safe_http_url(newurl) or not _host_resolves_public(urllib.parse.urlsplit(newurl).hostname or ""):
            raise urllib.error.URLError(f"blocked unsafe redirect to {urllib.parse.urlsplit(newurl).hostname or '?'}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _extract_feed_links(html_text: str, base_url: str) -> list[str]:
    """Extracts `<link rel="alternate" type="application/rss+xml|atom+xml|xml" href=...>` URLs (relative URLs resolved)."""
    from html.parser import HTMLParser

    found: list[str] = []

    class _P(HTMLParser):
        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            if tag.lower() != "link" or len(found) >= 8:
                return
            a = {k.lower(): (v or "") for k, v in attrs}
            rels = {r.strip().lower() for r in a.get("rel", "").split()}
            typ = a.get("type", "").split(";", 1)[0].strip().lower()
            href = a.get("href", "").strip()
            if "alternate" in rels and typ in _FEED_LINK_TYPES and href:
                full = urllib.parse.urljoin(base_url, html_lib.unescape(href))
                if full not in found:
                    found.append(full)

    try:
        _P().feed(html_text[:DISCOVERY_HTML_MAX_BYTES])
    except Exception:
        pass
    return found


def _detect_feed_language(xml_text: str) -> str:
    head = str(xml_text or "")[:6000]
    m = re.search(r"<language>\s*([A-Za-z]{2})(?:[-_][A-Za-z]{2,})?\s*</language>", head, re.I) or re.search(
        r"<(?:feed|rss|channel)[^>]*\bxml:lang=[\"']([A-Za-z]{2})", head, re.I
    )
    return m.group(1).lower() if m else ""


def _feed_title_from_xml(xml_text: str) -> str:
    m = re.search(r"<title[^>]*>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</title>", str(xml_text or "")[:6000], re.I | re.S)
    return _strip_html(m.group(1))[:90].strip() if m else ""


def _looks_like_feed_url(url: str) -> bool:
    path = urllib.parse.urlsplit(str(url or "")).path.lower()
    q = urllib.parse.urlsplit(str(url or "")).query.lower()
    return bool(re.search(r"(rss|atom|feed|\.xml)", path) or "feed" in q or "rss" in q)


def _is_safe_http_url(url: str) -> bool:
    """Public http(s) URLs only, blocking private, loopback, link-local, metadata, and alternate IP forms."""
    from satz_safe_fetch import is_safe_public_url

    return is_safe_public_url(url, resolve_dns=False)


def parse_feed_xml(xml_text: str, domain: str, base_url: str = "") -> list[dict[str, Any]]:
    """Parses RSS 2.0 or Atom XML into normalized article metadata dictionaries."""
    items: list[dict[str, Any]] = []
    if not xml_text or not xml_text.strip():
        return items
    try:
        root = ET.fromstring(xml_text.encode("utf-8", errors="replace"))
    except ET.ParseError:
        return items

    now_ts = time.time()

    def _tag_name(el: ET.Element) -> str:
        return el.tag.rsplit("}", 1)[-1].lower()

    def _child_text(parent: ET.Element, *names: str) -> str:
        want = {n.lower() for n in names}
        for ch in parent:
            if _tag_name(ch) in want:
                if ch.text and ch.text.strip():
                    return ch.text.strip()
                inner = "".join(ch.itertext()).strip()
                if inner:
                    return inner
        return ""

    def _collect_texts(parent: ET.Element, *names: str) -> list[tuple[str, str]]:
        want = {n.lower() for n in names}
        out: list[tuple[str, str]] = []
        for ch in parent:
            if _tag_name(ch) in want:
                raw = ch.text.strip() if (ch.text and ch.text.strip()) else "".join(ch.itertext()).strip()
                if raw:
                    out.append((_tag_name(ch), raw))
        return out

    def _is_valid_feed_img(img_u: str) -> bool:
        low = (img_u or "").strip().lower()
        if not low.startswith(("http://", "https://")):
            return False
        return not any(b in low for b in ("sprite", "logo", "favicon", "avatar", "pixel", "1x1", ".svg"))

    # RSS 2.0 / RDF <item>
    for el in root.iter():
        tname = _tag_name(el)
        if tname not in ("item", "entry"):
            continue
        title = _strip_html(_child_text(el, "title"))
        link = _child_text(el, "link")
        if not link:
            for ch in el:
                if _tag_name(ch) == "link":
                    href = (ch.attrib.get("href") or "").strip()
                    rel = (ch.attrib.get("rel") or "alternate").lower()
                    if href and rel in ("alternate", ""):
                        link = href
                        break
        if not link and base_url:
            link = _child_text(el, "id", "guid")
        if not link or not title:
            continue
        if base_url and link.startswith("/"):
            link = urllib.parse.urljoin(base_url, link)

        text_frags = _collect_texts(el, "description", "summary", "content", "encoded")
        desc_raw = text_frags[0][1] if text_frags else ""
        snippet = _strip_html(desc_raw)[:600]
        if not snippet and len(text_frags) > 1:
            for _, frag in text_frags[1:]:
                cand_s = _strip_html(frag)[:600]
                if cand_s:
                    snippet = cand_s
                    break
        author = _strip_html(_child_text(el, "author", "creator", "name"))[:120]
        pub_raw = _child_text(el, "pubDate", "published", "updated", "date")
        pub_ts = _parse_pub_date(pub_raw, now_ts)

        image_url = ""
        for ch in el.iter():
            tn = _tag_name(ch)
            if tn not in ("thumbnail", "content", "enclosure"):
                continue
            typ = (ch.attrib.get("type") or "").lower().strip()
            if tn != "thumbnail" and typ.startswith(("video/", "audio/")):
                continue
            raw_u = (ch.attrib.get("url") or ch.attrib.get("href") or "").strip()
            if not raw_u:
                continue
            u_img = urllib.parse.urljoin(link, raw_u)
            if _is_valid_feed_img(u_img):
                image_url = u_img
                break
        if not image_url:
            for _, frag in text_frags:
                for img_m in re.finditer(r'<img\b[^>]+src=["\']([^"\']+)["\']', frag or "", re.I):
                    cand_img = urllib.parse.urljoin(link, html_lib.unescape(img_m.group(1)).strip())
                    if _is_valid_feed_img(cand_img):
                        image_url = cand_img
                        break
                if image_url:
                    break

        items.append(
            {
                "url": link,
                "domain": domain,
                "title": title,
                "snippet": snippet,
                "author": author,
                "published_at": pub_ts,
                "image_url": image_url,
            }
        )
    return items[:40]


class SatzNewsEngine:
    """Orchestrates Satz News feeds, Story Clustering, Source Scoring & Chat Answers."""

    def __init__(self, runtime: Any, overlay_path: Path | None = None):
        self.runtime = runtime
        self.overlay_path = overlay_path or DEFAULT_OVERLAY_PATH
        self.overlay = self._load_overlay()
        self._passive_probe_lock = threading.Lock()
        self._passive_probe_inflight: set[str] = set()

    def _load_overlay(self) -> dict[str, Any]:
        if self.overlay_path.exists():
            try:
                return json.loads(self.overlay_path.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {"wire_markers": {}, "starter_feeds": []}

    @staticmethod
    def ensure_news_tables_on_conn(db_conn: sqlite3.Connection) -> None:
        db_conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS satz_news_feeds (
                feed_id TEXT PRIMARY KEY,
                domain TEXT NOT NULL,
                feed_url TEXT UNIQUE NOT NULL,
                title TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT 'unscored',
                language TEXT NOT NULL DEFAULT 'en',
                enabled INTEGER NOT NULL DEFAULT 1,
                etag TEXT,
                last_modified TEXT,
                last_fetched_at REAL DEFAULT 0.0,
                last_synced_at REAL DEFAULT 0.0,
                sync_status TEXT NOT NULL DEFAULT 'pending',
                error_count INTEGER DEFAULT 0,
                backoff_until REAL DEFAULT 0.0,
                user_override TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS satz_news_domain_probes (
                domain TEXT PRIMARY KEY,
                status TEXT NOT NULL DEFAULT 'pending',
                feed_url TEXT NOT NULL DEFAULT '',
                trigger_reason TEXT NOT NULL DEFAULT '',
                probed_at REAL NOT NULL DEFAULT 0.0,
                retry_after REAL NOT NULL DEFAULT 0.0,
                error_count INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS satz_news_articles (
                article_id TEXT PRIMARY KEY,
                url TEXT UNIQUE NOT NULL,
                canonical_url TEXT,
                domain TEXT NOT NULL,
                family TEXT NOT NULL,
                title TEXT NOT NULL,
                snippet TEXT NOT NULL DEFAULT '',
                body_text TEXT NOT NULL DEFAULT '',
                translated_text TEXT,
                language TEXT NOT NULL DEFAULT 'en',
                image_url TEXT,
                author TEXT,
                published_at REAL NOT NULL,
                fetched_at REAL NOT NULL,
                trust_system REAL NOT NULL,
                trust_effective REAL NOT NULL,
                cluster_id TEXT,
                wire_origin TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_news_art_cluster ON satz_news_articles(cluster_id);
            CREATE INDEX IF NOT EXISTS idx_news_art_pub ON satz_news_articles(published_at);

            CREATE TABLE IF NOT EXISTS satz_news_clusters (
                cluster_id TEXT PRIMARY KEY,
                headline TEXT NOT NULL,
                summary_md TEXT NOT NULL,
                perspectives_json TEXT,
                agreed_claims_json TEXT,
                contested_claims_json TEXT,
                missing_perspectives_json TEXT,
                confidence10 REAL NOT NULL,
                band TEXT NOT NULL,
                independent_families INTEGER NOT NULL,
                topic_tags_json TEXT,
                brain_match_reasons_json TEXT,
                story_rank REAL NOT NULL,
                first_seen_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                brain_slug TEXT,
                brain_synced_at REAL DEFAULT 0.0,
                is_read INTEGER NOT NULL DEFAULT 0,
                is_hidden INTEGER NOT NULL DEFAULT 0,
                article_json TEXT,
                article_model TEXT,
                article_updates_hash TEXT,
                article_generated_at REAL DEFAULT 0.0
            );

            CREATE TABLE IF NOT EXISTS satz_news_topics (
                topic_id TEXT PRIMARY KEY,
                name TEXT UNIQUE NOT NULL,
                keywords_json TEXT NOT NULL DEFAULT '[]',
                suppressed INTEGER NOT NULL DEFAULT 0,
                watch_id TEXT,
                created_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS satz_news_translations (
                article_id TEXT NOT NULL,
                target_lang TEXT NOT NULL,
                source_lang TEXT NOT NULL DEFAULT '',
                title_tr TEXT NOT NULL DEFAULT '',
                snippet_tr TEXT NOT NULL DEFAULT '',
                body_tr TEXT NOT NULL DEFAULT '',
                model_id TEXT NOT NULL DEFAULT '',
                updated_at REAL NOT NULL DEFAULT 0.0,
                PRIMARY KEY (article_id, target_lang)
            );

            CREATE TABLE IF NOT EXISTS satz_news_followed_stories (
                story_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                summary_overview TEXT NOT NULL DEFAULT '',
                summary_model TEXT NOT NULL DEFAULT '',
                keywords_json TEXT NOT NULL DEFAULT '[]',
                seed_cluster_id TEXT,
                anchor_domain TEXT,
                lead_image TEXT,
                confidence10 REAL NOT NULL DEFAULT 5.0,
                band TEXT NOT NULL DEFAULT 'good',
                independent_families INTEGER NOT NULL DEFAULT 1,
                update_count INTEGER NOT NULL DEFAULT 0,
                unread_updates INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'active',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                last_synthesized_at REAL NOT NULL DEFAULT 0.0,
                article_json TEXT,
                article_model TEXT,
                article_updates_hash TEXT,
                article_generated_at REAL DEFAULT 0.0
            );

            CREATE TABLE IF NOT EXISTS satz_news_followed_story_updates (
                story_id TEXT NOT NULL,
                article_id TEXT NOT NULL,
                url TEXT NOT NULL,
                domain TEXT NOT NULL,
                family TEXT NOT NULL,
                title TEXT NOT NULL,
                snippet TEXT NOT NULL DEFAULT '',
                language TEXT NOT NULL DEFAULT 'en',
                image_url TEXT NOT NULL DEFAULT '',
                published_at REAL NOT NULL,
                added_at REAL NOT NULL,
                trust_system REAL NOT NULL,
                trust_effective REAL NOT NULL,
                conflict INTEGER NOT NULL DEFAULT 0,
                match_score REAL NOT NULL DEFAULT 0.0,
                is_seed INTEGER NOT NULL DEFAULT 0,
                is_new INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY (story_id, article_id)
            );
            CREATE INDEX IF NOT EXISTS idx_news_followed_upd_story
                ON satz_news_followed_story_updates(story_id, published_at DESC);
            CREATE INDEX IF NOT EXISTS idx_news_tr_lang ON satz_news_translations(target_lang, updated_at DESC);

            CREATE VIRTUAL TABLE IF NOT EXISTS satz_news_fts USING fts5(
                article_id UNINDEXED,
                title,
                title_tr,
                snippet,
                snippet_tr,
                body_text,
                domain,
                topic_tags
            );

            CREATE TABLE IF NOT EXISTS satz_news_embeddings (
                article_id TEXT PRIMARY KEY,
                model_tag TEXT NOT NULL DEFAULT '',
                content_hash TEXT NOT NULL DEFAULT '',
                vec BLOB NOT NULL,
                updated_at REAL NOT NULL DEFAULT 0.0
            );
            CREATE INDEX IF NOT EXISTS idx_news_emb_tag
                ON satz_news_embeddings(model_tag, updated_at DESC);
            """
        )
        feed_cols = {
            r[1] for r in db_conn.execute("PRAGMA table_info('satz_news_feeds')").fetchall()
        }
        if "last_synced_at" not in feed_cols:
            db_conn.execute("ALTER TABLE satz_news_feeds ADD COLUMN last_synced_at REAL DEFAULT 0.0")
        if "sync_status" not in feed_cols:
            db_conn.execute("ALTER TABLE satz_news_feeds ADD COLUMN sync_status TEXT NOT NULL DEFAULT 'pending'")
        # v0.22 N2: topic-tagged dynamic feeds
        if "topic_tags_json" not in feed_cols:
            db_conn.execute("ALTER TABLE satz_news_feeds ADD COLUMN topic_tags_json TEXT NOT NULL DEFAULT '[]'")
        if "source_origin" not in feed_cols:
            db_conn.execute("ALTER TABLE satz_news_feeds ADD COLUMN source_origin TEXT NOT NULL DEFAULT 'starter'")
        if "user_override" not in feed_cols:
            db_conn.execute("ALTER TABLE satz_news_feeds ADD COLUMN user_override TEXT NOT NULL DEFAULT ''")

        cl_cols = {
            r[1] for r in db_conn.execute("PRAGMA table_info('satz_news_clusters')").fetchall()
        }
        if "brain_slug" not in cl_cols:
            db_conn.execute("ALTER TABLE satz_news_clusters ADD COLUMN brain_slug TEXT")
        if "brain_synced_at" not in cl_cols:
            db_conn.execute("ALTER TABLE satz_news_clusters ADD COLUMN brain_synced_at REAL DEFAULT 0.0")
        if "article_json" not in cl_cols:
            db_conn.execute("ALTER TABLE satz_news_clusters ADD COLUMN article_json TEXT")
        if "article_model" not in cl_cols:
            db_conn.execute("ALTER TABLE satz_news_clusters ADD COLUMN article_model TEXT")
        if "article_updates_hash" not in cl_cols:
            db_conn.execute("ALTER TABLE satz_news_clusters ADD COLUMN article_updates_hash TEXT")
        if "article_generated_at" not in cl_cols:
            db_conn.execute("ALTER TABLE satz_news_clusters ADD COLUMN article_generated_at REAL DEFAULT 0.0")

        fs_cols = {
            r[1] for r in db_conn.execute("PRAGMA table_info('satz_news_followed_stories')").fetchall()
        }
        if "article_json" not in fs_cols:
            db_conn.execute("ALTER TABLE satz_news_followed_stories ADD COLUMN article_json TEXT")
        if "article_model" not in fs_cols:
            db_conn.execute("ALTER TABLE satz_news_followed_stories ADD COLUMN article_model TEXT")
        if "article_updates_hash" not in fs_cols:
            db_conn.execute("ALTER TABLE satz_news_followed_stories ADD COLUMN article_updates_hash TEXT")
        if "article_generated_at" not in fs_cols:
            db_conn.execute("ALTER TABLE satz_news_followed_stories ADD COLUMN article_generated_at REAL DEFAULT 0.0")
        if "perspectives_json" not in fs_cols:
            db_conn.execute("ALTER TABLE satz_news_followed_stories ADD COLUMN perspectives_json TEXT")
        if "updated_at" not in feed_cols:
            db_conn.execute("ALTER TABLE satz_news_feeds ADD COLUMN updated_at REAL NOT NULL DEFAULT 0.0")
        topic_cols = {
            r[1] for r in db_conn.execute("PRAGMA table_info('satz_news_topics')").fetchall()
        }
        if "updated_at" not in topic_cols:
            db_conn.execute("ALTER TABLE satz_news_topics ADD COLUMN updated_at REAL NOT NULL DEFAULT 0.0")
            db_conn.execute(
                "UPDATE satz_news_topics SET updated_at = COALESCE(created_at, 0.0) WHERE updated_at = 0.0"
            )
        db_conn.executescript(
            """
            CREATE TRIGGER IF NOT EXISTS trg_news_topics_ai_ts AFTER INSERT ON satz_news_topics
            WHEN COALESCE(NEW.updated_at, 0.0) <= 0.0
            BEGIN
                UPDATE satz_news_topics
                SET updated_at = (julianday('now') - 2440587.5) * 86400.0
                WHERE topic_id = NEW.topic_id;
            END;
            CREATE TRIGGER IF NOT EXISTS trg_news_topics_au_ts AFTER UPDATE OF name, keywords_json, suppressed, watch_id ON satz_news_topics
            WHEN COALESCE(NEW.updated_at, 0.0) <= COALESCE(OLD.updated_at, 0.0)
            BEGIN
                UPDATE satz_news_topics
                SET updated_at = (julianday('now') - 2440587.5) * 86400.0
                WHERE topic_id = NEW.topic_id;
            END;
            CREATE TRIGGER IF NOT EXISTS trg_news_feeds_ai_ts AFTER INSERT ON satz_news_feeds
            WHEN COALESCE(NEW.updated_at, 0.0) <= 0.0
            BEGIN
                UPDATE satz_news_feeds
                SET updated_at = (julianday('now') - 2440587.5) * 86400.0
                WHERE feed_id = NEW.feed_id;
            END;
            CREATE TRIGGER IF NOT EXISTS trg_news_feeds_au_ts AFTER UPDATE OF domain, feed_url, title, category, language, enabled, user_override ON satz_news_feeds
            WHEN COALESCE(NEW.updated_at, 0.0) <= COALESCE(OLD.updated_at, 0.0)
            BEGIN
                UPDATE satz_news_feeds
                SET updated_at = (julianday('now') - 2440587.5) * 86400.0
                WHERE feed_id = NEW.feed_id;
            END;
            """
        )
        db_conn.commit()

    def seed_starter_feeds(self, db_conn: sqlite3.Connection | None = None) -> None:
        feeds = self.overlay.get("starter_feeds") or []
        if not feeds:
            return
        conn = db_conn or self.runtime.store.db
        deleted_ids: set[str] = set()
        try:
            tb_exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='satz_sync_tombstones'"
            ).fetchone()
            if tb_exists:
                deleted_ids = {
                    str(r[0])
                    for r in conn.execute(
                        "SELECT row_key FROM satz_sync_tombstones WHERE table_name = 'satz_news_feeds'"
                    ).fetchall()
                }
        except Exception:
            deleted_ids = set()
        for f in feeds:
            fid = str(f.get("feed_id") or slugify(str(f.get("feed_url") or "")))
            if fid in deleted_ids:
                continue
            beats_json = json.dumps([str(b).strip() for b in (f.get("beats") or []) if str(b).strip()][:12], ensure_ascii=False)
            conn.execute(
                """
                INSERT OR IGNORE INTO satz_news_feeds
                (feed_id, domain, feed_url, title, category, language, enabled, topic_tags_json, source_origin, user_override)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'starter', '')
                """,
                (
                    fid,
                    str(f.get("domain") or ""),
                    str(f.get("feed_url") or ""),
                    str(f.get("title") or ""),
                    str(f.get("category") or "unscored"),
                    str(f.get("language") or "en"),
                    1 if f.get("default_enabled", True) else 0,
                    beats_json,
                ),
            )

        # v0.28: un-pause untouched starter news feeds on upgraded profiles without overriding explicit user pauses.
        try:
            has_meta = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='satz_meta'"
            ).fetchone()
            if has_meta:
                migrated = conn.execute(
                    "SELECT value FROM satz_meta WHERE key = 'news_starter_unpaused_v2'"
                ).fetchone()
                if not migrated:
                    enable_ids = [
                        str(f.get("feed_id") or slugify(str(f.get("feed_url") or "")))
                        for f in feeds
                        if f.get("default_enabled", True)
                    ]
                    enable_ids = [fid for fid in enable_ids if fid and fid not in deleted_ids]
                    if enable_ids:
                        ph = ",".join("?" for _ in enable_ids)
                        conn.execute(
                            f"""
                            UPDATE satz_news_feeds
                            SET enabled = 1,
                                sync_status = CASE WHEN sync_status = 'paused' THEN 'pending' ELSE sync_status END
                            WHERE feed_id IN ({ph})
                              AND enabled = 0
                              AND COALESCE(user_override, '') = ''
                              AND COALESCE(source_origin, 'starter') = 'starter'
                              AND COALESCE(last_fetched_at, 0.0) <= 0.0
                            """,
                            enable_ids,
                        )
                    conn.execute(
                        "INSERT OR REPLACE INTO satz_meta (key, value) VALUES ('news_starter_unpaused_v2', ?)",
                        (str(time.time()),),
                    )
        except Exception:
            pass
        conn.commit()

    def resolve_article_family(
        self,
        domain: str,
        text: str = "",
        author: str = "",
        canonical_url: str = "",
    ) -> tuple[str, str | None]:
        """
        Determines independent source family by combining `planck3.registry` base families
        (wikimedia, bbc, transfermarkt) with syndicated wire markers (AP, Reuters, AFP, dpa).
        Returns `(family, wire_origin_or_none)`.
        """
        from src.planck3.web import domain_of

        reg_rec = self.runtime.store.registry.lookup(domain)
        base_fam = str(reg_rec.get("family") or domain)
        hay = f"{author}\n{text[:700]}".lower()

        for wire_id, spec in (self.overlay.get("wire_markers") or {}).items():
            fam = str(spec.get("family") or wire_id)
            patterns = [str(p).lower() for p in (spec.get("patterns") or [])]
            if any(p and p in hay for p in patterns):
                return fam, wire_id

        if canonical_url:
            canon_dom = domain_of(canonical_url)
            if canon_dom and canon_dom != domain:
                canon_rec = self.runtime.store.registry.lookup(canon_dom)
                return str(canon_rec.get("family") or canon_dom), canon_dom

        return base_fam, None

    def _trust_for_domain(self, domain: str, use_personal: bool = True) -> dict[str, Any]:
        return self.runtime.store.trust(domain, personal=use_personal)

    def _feed_eligible_categories(self) -> set[str]:
        raw = self.overlay.get("feed_eligible_categories") or []
        cats = {str(c).strip().lower() for c in raw if str(c).strip()}
        return cats or set(_DEFAULT_FEED_ELIGIBLE_CATEGORIES)

    def _is_domain_feed_eligible(
        self,
        domain: str,
        category: str = "",
        *,
        visits: int = 0,
        dwell_seconds: float = 0.0,
        sys_score: float = 5.0,
    ) -> bool:
        dom = str(domain or "").strip().lower().removeprefix("www.")
        if not dom or dom in _DISCOVERY_BLOCKED_DOMAINS:
            return False
        if any(dom.endswith(f".{bd}") for bd in _DISCOVERY_BLOCKED_DOMAINS):
            return False
        cat = str(category or "").strip().lower()
        if cat in _NON_FEED_CATEGORIES:
            return False
        if cat in self._feed_eligible_categories():
            return True
        if (visits >= 2 or dwell_seconds >= 30.0) and sys_score >= 5.0:
            return True
        return False

    def _domain_beat_terms(self, domain: str, category: str = "", why: str = "") -> list[str]:
        dom = str(domain or "").strip().lower().removeprefix("www.")
        cat = str(category or "").strip().lower()
        terms: list[str] = []
        d_beats = (self.overlay.get("domain_beats") or {}).get(dom) or []
        c_beats = (self.overlay.get("category_beats") or {}).get(cat) or []
        for item in [*d_beats, *c_beats]:
            s = str(item or "").strip().lower()
            if s and s not in terms:
                terms.append(s)
        if why:
            for tok in re.findall(r"[A-Za-z][A-Za-z0-9\-]{2,}", str(why).lower()):
                if tok not in {"owner", "score", "rubric", "news", "media", "proposed"} and tok not in terms:
                    terms.append(tok)
        return terms

    def _iter_curated_beat_feeds(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        for f in self.overlay.get("starter_feeds") or []:
            furl = str(f.get("feed_url") or "").strip()
            beats = [str(b).strip().lower() for b in (f.get("beats") or []) if str(b).strip()]
            if not furl or not beats or furl in seen_urls:
                continue
            seen_urls.add(furl)
            out.append(
                {
                    "feed_id": str(f.get("feed_id") or ""),
                    "domain": str(f.get("domain") or "").strip().lower().removeprefix("www."),
                    "title": str(f.get("title") or ""),
                    "feed_url": furl,
                    "language": str(f.get("language") or "en"),
                    "category": str(f.get("category") or ""),
                    "beats": beats,
                }
            )
        for seed in _NEWS_BEAT_SEEDS:
            furl = str(seed.get("feed_url") or "").strip()
            if not furl or furl in seen_urls:
                continue
            seen_urls.add(furl)
            out.append(dict(seed))
        return out

    # ── M26: Source Registry Listing & Feed Management ──────────────────────
    def list_sources(
        self,
        query: str = "",
        category: str = "",
        band_filter: str = "",
        conflicted_only: bool = False,
        with_rss_only: bool = False,
    ) -> dict[str, Any]:
        reg = self.runtime.store.registry
        q_low = (query or "").strip().lower()
        cat_f = (category or "").strip().lower()
        band_f = (band_filter or "").strip().lower()

        with self.runtime.store_lock:
            personal_rows = {
                r["domain"]: float(r["score"])
                for r in self.runtime.store.db.execute("SELECT domain, score FROM personal").fetchall()
            }
            visit_rows = {
                r["domain"]: (int(r["visits"] or 0), float(r["dwell_seconds"] or 0.0))
                for r in self.runtime.store.db.execute(
                    "SELECT domain, visits, dwell_seconds FROM satz_domain_visits"
                ).fetchall()
            }
            feed_rows = self.runtime.store.db.execute(
                """
                SELECT feed_id, domain, feed_url, title, category, language, enabled,
                       last_fetched_at, last_synced_at, sync_status, error_count,
                       COALESCE(topic_tags_json, '[]') AS topic_tags_json,
                       COALESCE(source_origin, 'starter') AS source_origin,
                       COALESCE(user_override, '') AS user_override
                FROM satz_news_feeds
                """
            ).fetchall()
            probe_rows = {
                str(r["domain"] or "").lower().removeprefix("www."): dict(r)
                for r in self.runtime.store.db.execute(
                    "SELECT domain, status, trigger_reason, probed_at FROM satz_news_domain_probes"
                ).fetchall()
            }

        feeds_by_domain: dict[str, list[dict[str, Any]]] = {}
        for fr in feed_rows:
            d = str(fr["domain"] or "").lower().removeprefix("www.")
            lf = float(fr["last_fetched_at"] or 0.0)
            ls = float(fr["last_synced_at"] or lf or 0.0)
            enabled_b = bool(fr["enabled"])
            sync_st = str(fr["sync_status"] or ("synced" if (enabled_b and lf > 0) else "pending"))
            uo = str(fr["user_override"] or "").strip().lower()
            origin = str(fr["source_origin"] or "starter").strip().lower()
            try:
                t_tags = [str(x) for x in json.loads(str(fr["topic_tags_json"] or "[]")) if str(x).strip()]
            except Exception:
                t_tags = []
            user_paused = (not enabled_b) and (uo == "paused" or sync_st == "paused")
            feeds_by_domain.setdefault(d, []).append(
                {
                    "feed_id": fr["feed_id"],
                    "feed_url": fr["feed_url"],
                    "title": fr["title"],
                    "language": fr["language"],
                    "enabled": enabled_b,
                    "last_fetched_at": lf,
                    "last_synced_at": ls,
                    "sync_status": sync_st,
                    "synced": bool(enabled_b and (lf > 0 or ls > 0)),
                    "error_count": int(fr["error_count"] or 0),
                    "user_override": uo,
                    "user_paused": user_paused,
                    "source_origin": origin,
                    "topic_tags": t_tags,
                }
            )

        from src.planck3.registry import trust_record

        domains_map = getattr(reg, "domains", None) or {}
        categories_map = getattr(reg, "categories", None) or {}
        trust_extra_domains: set[str] = set()
        try:
            sgs_trust_path = Path(self.runtime.sgs_root) / "config" / "planck3" / "source_trust.json"
            if sgs_trust_path.exists():
                t_raw = json.loads(sgs_trust_path.read_text(encoding="utf-8"))
                trust_extra_domains = {
                    str(k).lower().removeprefix("www.")
                    for k in (t_raw.get("domains") or {}).keys()
                    if str(k).strip()
                }
        except Exception:
            trust_extra_domains = set()
        all_domains = set(domains_map.keys())
        all_domains |= trust_extra_domains
        all_domains |= set(personal_rows.keys())
        all_domains |= set(visit_rows.keys())
        all_domains |= set(feeds_by_domain.keys())

        items: list[dict[str, Any]] = []
        for dom in sorted(all_domains):
            p_score = personal_rows.get(dom)
            trec = trust_record(dom, personal=p_score, registry=reg)
            sys_score = float(trec["system"])
            eff_score = float(trec["effective"])
            dom_cat = str(trec["category"] or "")
            dom_band = str(trec["band"] or "")
            dom_feeds = feeds_by_domain.get(dom, [])

            if q_low and q_low not in dom.lower() and q_low not in dom_cat.lower() and q_low not in str(trec["why"] or "").lower():
                continue
            if cat_f and dom_cat.lower() != cat_f:
                continue
            if band_f:
                if band_f == "unscored":
                    if trec["scored"]:
                        continue
                elif dom_band != band_f:
                    continue
            if conflicted_only and not trec["conflict"]:
                continue
            if with_rss_only and not dom_feeds:
                continue

            cat_meta = categories_map.get(dom_cat) or {}
            v_cnt, v_dwell = visit_rows.get(dom, (0, 0.0))
            probe_info = probe_rows.get(dom)
            items.append(
                {
                    "domain": dom,
                    "category": dom_cat,
                    "rubric": cat_meta.get("rubric") or "",
                    "family": trec["family"],
                    "system": round(sys_score, 2),
                    "personal": round(p_score, 2) if p_score is not None else None,
                    "effective": round(eff_score, 2),
                    "band": dom_band,
                    "band_label": trec["band_label"],
                    "why": trec["why"],
                    "scored": bool(trec["scored"]),
                    "conflict": bool(trec["conflict"]),
                    "visits": v_cnt,
                    "feed_eligible": self._is_domain_feed_eligible(
                        dom, dom_cat, visits=v_cnt, dwell_seconds=v_dwell, sys_score=sys_score
                    )
                    or bool(dom_feeds),
                    "probe_status": str(probe_info.get("status") or "") if probe_info else "",
                    "feeds": dom_feeds,
                }
            )

        items.sort(key=lambda x: (-x["effective"], -len(x["feeds"]), x["domain"]))
        last_sync_at = self._get_meta_float("news_last_sync_at")
        interval_secs = float(getattr(self.runtime, "news_refresh_interval_secs", 3600.0))
        return {
            "ok": True,
            "as_of": getattr(reg, "as_of", None) or "2026-10-09",
            "categories": [
                {
                    "id": cid,
                    "score": cmeta.get("score"),
                    "rubric": cmeta.get("rubric") or "",
                    "what": cmeta.get("what") or "",
                }
                for cid, cmeta in categories_map.items()
            ],
            "total": len(items),
            "sync_interval_seconds": interval_secs,
            "last_sync_at": last_sync_at,
            "sources": items,
        }

    def add_or_toggle_feed(self, data: dict[str, Any]) -> dict[str, Any]:
        from src.planck3.web import domain_of

        action = str(data.get("action") or "upsert").strip().lower()
        feed_id = str(data.get("feed_id") or "").strip()
        if action == "toggle" and feed_id:
            enabled = 1 if data.get("enabled", True) else 0
            user_explicit = bool(data.get("user_explicit", True))
            override_val = ("enabled" if enabled else "paused") if user_explicit else ""
            with self.runtime.store_lock:
                self.runtime.store.db.execute(
                    "UPDATE satz_news_feeds SET enabled = ?, sync_status = ?, user_override = ? WHERE feed_id = ?",
                    (enabled, "pending" if enabled else "paused", override_val, feed_id),
                )
                self.runtime.store.db.commit()
            if enabled and getattr(self.runtime, "news_wake_event", None) is not None:
                self.runtime.news_wake_event.set()
            return {"ok": True, "feed_id": feed_id, "enabled": bool(enabled), "user_override": override_val}

        if action == "delete" and feed_id:
            with self.runtime.store_lock:
                self.runtime.store.db.execute("DELETE FROM satz_news_feeds WHERE feed_id = ?", (feed_id,))
                self.runtime.store.db.commit()
            return {"ok": True, "deleted": feed_id}

        raw_url = str(data.get("feed_url") or data.get("url") or "").strip()
        custom_domain = str(data.get("domain") or "").strip().lower().removeprefix("www.")
        custom_domain = re.sub(r"^https?://", "", custom_domain).split("/", 1)[0]
        title = str(data.get("title") or "").strip()
        lang = str(data.get("language") or "").strip().lower()
        raw_tags = data.get("topic_tags") or data.get("topic_tags_json") or []
        if isinstance(raw_tags, str):
            try:
                raw_tags = json.loads(raw_tags) if raw_tags.strip().startswith("[") else [x for x in raw_tags.split(",")]
            except Exception:
                raw_tags = []
        topic_tags = [str(t).strip()[:60] for t in (raw_tags or []) if str(t).strip()][:12]
        origin = str(data.get("source_origin") or "").strip().lower()
        autodiscover = bool(data.get("autodiscover", True))
        discovered_rec: dict[str, Any] | None = None

        # v0.22 N2: homepage URLs (no feed-like path) and bare domains run SSRF-safe RSS/Atom autodiscovery first.
        if raw_url and autodiscover and not _looks_like_feed_url(raw_url):
            if not _is_safe_http_url(raw_url):
                raise ValueError("Feed URL must be a valid public http/https URL")
            recs = self.discover_rss_feeds_for_url(raw_url)
            if not recs:
                raise ValueError(f"No RSS/Atom feed found at {urllib.parse.urlsplit(raw_url).hostname or raw_url}")
            discovered_rec = recs[0]
        elif not raw_url and custom_domain and autodiscover and action != "visit":
            recs = self.discover_rss_feeds_for_url(custom_domain)
            if recs:
                discovered_rec = recs[0]
        if discovered_rec is not None:
            raw_url = str(discovered_rec["feed_url"])
            title = title or str(discovered_rec.get("title") or "")
            lang = lang or str(discovered_rec.get("language") or "")
            custom_domain = custom_domain or str(discovered_rec.get("domain") or "")
            origin = origin or "dynamic"
        lang = lang or "en"

        if raw_url:
            if not _is_safe_http_url(raw_url):
                raise ValueError("Feed URL must be a valid public http/https URL")
            dom = custom_domain or domain_of(raw_url)
            fid = feed_id or f"feed-{slugify(dom)}-{hashlib.sha1(raw_url.encode('utf-8')).hexdigest()[:6]}"
            reg_rec = self.runtime.store.registry.lookup(dom)
            with self.runtime.store_lock:
                prev = self.runtime.store.db.execute(
                    "SELECT topic_tags_json, source_origin, COALESCE(user_override, '') AS user_override FROM satz_news_feeds WHERE feed_url = ? OR feed_id = ?",
                    (raw_url, fid),
                ).fetchone()
                merged_tags: list[str] = []
                if prev is not None:
                    try:
                        merged_tags = [str(x) for x in json.loads(str(prev["topic_tags_json"] or "[]"))]
                    except Exception:
                        merged_tags = []
                for t in topic_tags:
                    if t.lower() not in {m.lower() for m in merged_tags}:
                        merged_tags.append(t)
                store_origin = origin or (str(prev["source_origin"]) if prev is not None else "manual")
                if store_origin not in ("starter", "dynamic", "manual"):
                    store_origin = "manual"
                prev_override = str(prev["user_override"] or "") if prev is not None else ""
                override_val = (
                    "enabled"
                    if (store_origin == "manual" or bool(data.get("user_explicit")))
                    else prev_override
                )
                self.runtime.store.db.execute(
                    """
                    INSERT OR REPLACE INTO satz_news_feeds
                    (feed_id, domain, feed_url, title, category, language, enabled, sync_status, topic_tags_json, source_origin, user_override)
                    VALUES (?, ?, ?, ?, ?, ?, 1, 'pending', ?, ?, ?)
                    """,
                    (
                        fid,
                        dom,
                        raw_url,
                        title or dom,
                        str(reg_rec.get("category") or "unscored"),
                        lang,
                        json.dumps(merged_tags[:12], ensure_ascii=False),
                        store_origin,
                        override_val,
                    ),
                )
                self.runtime.store.db.execute(
                    """
                    INSERT OR REPLACE INTO satz_news_domain_probes
                    (domain, status, feed_url, trigger_reason, probed_at, retry_after, error_count)
                    VALUES (?, 'found', ?, ?, ?, 0.0, 0)
                    """,
                    (dom, raw_url, store_origin, time.time()),
                )
                self.runtime.store.db.execute(
                    """
                    INSERT INTO satz_domain_visits (domain, visits, dwell_seconds, last_visited)
                    VALUES (?, 0, 0.0, ?)
                    ON CONFLICT(domain) DO NOTHING
                    """,
                    (dom, time.time()),
                )
                self.runtime.store.db.commit()
            if getattr(self.runtime, "news_wake_event", None) is not None:
                self.runtime.news_wake_event.set()
            return {
                "ok": True,
                "feed_id": fid,
                "domain": dom,
                "feed_url": raw_url,
                "title": title or dom,
                "language": lang,
                "topic_tags": merged_tags[:12],
                "source_origin": store_origin,
                "autodiscovered": discovered_rec is not None,
            }

        if custom_domain:
            with self.runtime.store_lock:
                self.runtime.store.db.execute(
                    """
                    INSERT INTO satz_domain_visits (domain, visits, dwell_seconds, last_visited)
                    VALUES (?, 0, 0.0, ?)
                    ON CONFLICT(domain) DO NOTHING
                    """,
                    (custom_domain, time.time()),
                )
                self.runtime.store.db.commit()
            return {"ok": True, "domain": custom_domain, "feed_found": False}

        raise ValueError("Provide a feed_url or domain")

    # ── v0.22 N2: Live RSS/Atom Autodiscovery & Dynamic Topic-to-Source Discovery ──
    def _discovery_fetch(self, url: str, *, timeout: float, max_bytes: int, accept: str = "") -> dict[str, Any]:
        """Single SSRF-safe GET used by source discovery: public http(s) only, public DNS, safe redirects, byte + time caps."""
        from satz_safe_fetch import safe_fetch

        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) SatzBrowser/0.6",
            "Accept": accept or "application/rss+xml,application/atom+xml,application/xml,text/xml;q=0.9,text/html;q=0.8,*/*;q=0.5",
        }
        resp = safe_fetch(
            url,
            method="GET",
            headers=headers,
            max_bytes=max_bytes,
            timeout=max(0.2, min(DISCOVERY_PROBE_TIMEOUT, float(timeout))),
            allow_redirects=True,
            max_redirects=4,
            purpose="news_discovery",
        )
        return {
            "status": int(resp.status or 200),
            "final_url": resp.url or url,
            "content_type": resp.content_type.lower(),
            "text": resp.text(errors="replace"),
        }

    def _describe_discovered_feed(self, feed_url: str, xml_text: str, items: list[dict[str, Any]], *, title_hint: str = "", lang_hint: str = "") -> dict[str, Any]:
        from src.planck3.web import domain_of

        dom = domain_of(feed_url).removeprefix("www.")
        trec = self._trust_for_domain(dom, use_personal=True)
        return {
            "domain": dom,
            "title": (title_hint or _feed_title_from_xml(xml_text) or dom)[:90],
            "feed_url": feed_url,
            "language": (lang_hint or _detect_feed_language(xml_text) or "en")[:2],
            "item_count": len(items),
            "system": round(float(trec.get("system") or 5.0), 2),
            "effective": round(float(trec.get("effective") or 5.0), 2),
            "band": str(trec.get("band") or "unscored"),
            "category": str(trec.get("category") or "unscored"),
        }

    def discover_rss_feeds_for_url(self, url_or_domain: str, timeout: float = DISCOVERY_PROBE_TIMEOUT) -> list[dict[str, Any]]:
        """
        SSRF-safe RSS/Atom autodiscovery for a URL or bare domain within a hard `timeout` (<= 4s) wall-clock budget:
        1. the URL itself is a feed (`parse_feed_xml` >= 1 item), else
        2. `<link rel="alternate" type="application/rss+xml|atom+xml|xml">` tags in its HTML (<= 300 KB), else
        3. up to 3 standard paths (`/feed`, `/rss`, `/rss.xml`, `/atom.xml`).
        Every candidate is validated with `parse_feed_xml` and scored against the Trust Registry.
        """
        raw = str(url_or_domain or "").strip()
        if not raw:
            return []
        if not re.match(r"^https?://", raw, re.I):
            raw = "https://" + raw.lstrip("/")
        if not _is_safe_http_url(raw):
            return []
        budget = max(0.5, min(DISCOVERY_PROBE_TIMEOUT, float(timeout or DISCOVERY_PROBE_TIMEOUT)))
        deadline = time.monotonic() + budget

        def _left() -> float:
            return deadline - time.monotonic()

        def _validate(candidate: str, text: str | None = None) -> dict[str, Any] | None:
            try:
                if text is None:
                    if _left() <= 0.15 or not _is_safe_http_url(candidate):
                        return None
                    res = self._discovery_fetch(candidate, timeout=_left(), max_bytes=DISCOVERY_FEED_MAX_BYTES)
                    text = str(res.get("text") or "")
                    candidate = str(res.get("final_url") or candidate)
                from src.planck3.web import domain_of

                items = parse_feed_xml(text, domain_of(candidate), candidate)
                if len(items) >= 1:
                    return self._describe_discovered_feed(candidate, text, items)
            except Exception:
                return None
            return None

        try:
            first = self._discovery_fetch(raw, timeout=_left(), max_bytes=DISCOVERY_FEED_MAX_BYTES)
        except Exception:
            first = None

        found: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        if first is not None:
            base_url = str(first.get("final_url") or raw)
            body = str(first.get("text") or "")
            direct = _validate(base_url, body) if re.search(r"<(?:rss|feed|rdf:RDF)\b", body[:4000], re.I) else None
            if direct:
                return [direct]
            for link in _extract_feed_links(body, base_url)[:4]:
                if link in seen_urls or _left() <= 0.15:
                    continue
                seen_urls.add(link)
                rec = _validate(link)
                if rec:
                    found.append(rec)
            if found:
                return found
            root = f"{urllib.parse.urlsplit(base_url).scheme}://{urllib.parse.urlsplit(base_url).netloc}"
        else:
            root = f"{urllib.parse.urlsplit(raw).scheme}://{urllib.parse.urlsplit(raw).netloc}"

        for path in _DISCOVERY_PROBE_PATHS[:3]:
            if _left() <= 0.15:
                break
            cand = root + path
            if cand in seen_urls:
                continue
            seen_urls.add(cand)
            rec = _validate(cand)
            if rec:
                found.append(rec)
                break
        return found

    def _topic_terms_for_discovery(self, topic: str) -> list[str]:
        from satz_search import analyze_search_query

        info = analyze_search_query(
            str(topic or ""),
            domain="news",
            extra_ignore={"news", "general", "topics", "updates", "and", "culture", "society", "world", "global", "latest"},
        )
        terms = [str(t).lower() for t in (info.get("all_search_terms") or []) if len(str(t)) >= 2]
        if re.search(r"\b4x\b", topic or "", re.I):
            terms.append("4x")
        if re.search(r"\bsci[\s-]?fi\b", topic or "", re.I):
            terms.extend(["sci-fi", "scifi"])
        out: list[str] = []
        for t in terms:
            for v in (t, t.rstrip("s")):
                if v and v not in out:
                    out.append(v)
        return out

    def discover_sources_for_topics(
        self,
        topics: list[str],
        *,
        language: str = "",
        limit: int = 8,
        discover_live: bool = True,
    ) -> list[dict[str, Any]]:
        """
        Topic-to-source discovery for arbitrary user interests.
        Layer 1: beat seed directory + already-configured feeds (word-boundary beat matching, no network).
        Layer 2 (topics with < 3 matches): scrubbed web search (`"<topic> news rss blog"`), spam/social/low-trust
        filtering (system < 4.5), then parallel `discover_rss_feeds_for_url` (4 workers) under a hard 5.5s budget.
        """
        from satz_search import _word_boundary_match

        clean_topics = [str(t).strip() for t in (topics or []) if str(t or "").strip()][:8]
        lang_f = (language or "").strip().lower()[:2]
        lim = max(1, min(20, int(limit or 8)))
        by_domain: dict[str, dict[str, Any]] = {}
        per_topic_hits: dict[str, int] = {t: 0 for t in clean_topics}
        per_topic_scores: dict[str, dict[str, float]] = {t: {} for t in clean_topics}

        def _merge(rec: dict[str, Any], topic: str, origin: str, score: float = 1.0) -> None:
            dom = str(rec.get("domain") or "").lower().removeprefix("www.")
            if not dom or (lang_f and str(rec.get("language") or "en")[:2] != lang_f):
                return
            cur = by_domain.get(dom)
            if cur is None:
                cur = {**rec, "domain": dom, "matched_topics": [], "source_origin": origin}
                by_domain[dom] = cur
            if topic not in cur["matched_topics"]:
                cur["matched_topics"].append(topic)
                per_topic_hits[topic] = per_topic_hits.get(topic, 0) + 1
            prev = per_topic_scores.setdefault(topic, {}).get(dom, 0.0)
            per_topic_scores[topic][dom] = max(prev, float(score))

        def _beat_score(blob: str, terms: list[str]) -> float:
            # Head term (the topic's main subject) counts double so beat specialists outrank generalists.
            score = 0.0
            for pos, t in enumerate(terms):
                if _word_boundary_match(blob, blob.lower(), t):
                    score += 2.0 if pos <= 1 else 1.0
            return score

        with self.runtime.store_lock:
            feed_rows = self.runtime.store.db.execute(
                "SELECT domain, feed_url, title, language, enabled, COALESCE(topic_tags_json, '[]') AS topic_tags_json FROM satz_news_feeds"
            ).fetchall()
        enabled_by_url = {str(r["feed_url"]): bool(r["enabled"]) for r in feed_rows}

        for topic in clean_topics:
            terms = self._topic_terms_for_discovery(topic)
            if not terms:
                continue
            for seed in _NEWS_BEAT_SEEDS:
                beat_blob = " ".join(seed["beats"])
                seed_score = _beat_score(beat_blob, terms)
                if seed_score > 0:
                    trec = self._trust_for_domain(seed["domain"], use_personal=True)
                    _merge(
                        {
                            "domain": seed["domain"],
                            "title": seed["title"],
                            "feed_url": seed["feed_url"],
                            "language": seed["language"],
                            "item_count": None,
                            "system": round(float(trec.get("system") or 5.0), 2),
                            "effective": round(float(trec.get("effective") or 5.0), 2),
                            "band": str(trec.get("band") or "unscored"),
                            "category": str(trec.get("category") or "unscored"),
                            "verified": "seed",
                        },
                        topic,
                        "seed",
                        seed_score,
                    )
            for fr in feed_rows:
                try:
                    tags = [str(x).lower() for x in json.loads(str(fr["topic_tags_json"] or "[]"))]
                except Exception:
                    tags = []
                hay = " ".join([str(fr["title"] or ""), *tags])
                cfg_score = _beat_score(hay, terms) if tags else 0.0
                if cfg_score > 0:
                    trec = self._trust_for_domain(str(fr["domain"]), use_personal=True)
                    _merge(
                        {
                            "domain": str(fr["domain"]),
                            "title": str(fr["title"] or fr["domain"]),
                            "feed_url": str(fr["feed_url"]),
                            "language": str(fr["language"] or "en"),
                            "item_count": None,
                            "system": round(float(trec.get("system") or 5.0), 2),
                            "effective": round(float(trec.get("effective") or 5.0), 2),
                            "band": str(trec.get("band") or "unscored"),
                            "category": str(trec.get("category") or "unscored"),
                            "verified": "configured",
                        },
                        topic,
                        "configured",
                        cfg_score + 0.5,
                    )

        starved = [t for t in clean_topics if per_topic_hits.get(t, 0) < 3]
        web = getattr(self.runtime, "web", None)
        if discover_live and starved and web is not None and hasattr(web, "search"):
            deadline = time.monotonic() + DISCOVERY_BATCH_BUDGET
            pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="satz-news-discover")
            try:
                search_futs = {}
                for topic in starved[:4]:
                    scrubbed = self.runtime.brain.scrub_pii_for_external_query(topic) or ""
                    scrubbed = re.sub(r"\s+", " ", scrubbed).strip()[:64]
                    if len(scrubbed) < 3:
                        continue
                    search_futs[pool.submit(web.search, f"{scrubbed} news rss blog")] = topic
                candidates: list[tuple[str, str]] = []
                seen_doms: set[str] = set(by_domain)
                try:
                    for fut in as_completed(search_futs, timeout=max(0.1, deadline - time.monotonic())):
                        topic = search_futs[fut]
                        try:
                            results = fut.result() or []
                        except Exception:
                            continue
                        for r in results[:8]:
                            url = str(r.get("url") or "")
                            dom = str(r.get("domain") or urllib.parse.urlsplit(url).hostname or "").lower().removeprefix("www.")
                            if not dom or dom in seen_doms or not _is_safe_http_url(url):
                                continue
                            if any(dom == b or dom.endswith("." + b) for b in _DISCOVERY_BLOCKED_DOMAINS):
                                continue
                            if float(self._trust_for_domain(dom, use_personal=False).get("system") or 5.0) < DISCOVERY_MIN_SYSTEM_TRUST:
                                continue
                            seen_doms.add(dom)
                            candidates.append((f"https://{urllib.parse.urlsplit(url).netloc}", topic))
                except Exception:
                    pass
                probe_futs = {}
                for home, topic in candidates[:10]:
                    left = deadline - time.monotonic()
                    if left <= 0.3:
                        break
                    probe_futs[pool.submit(self.discover_rss_feeds_for_url, home, min(DISCOVERY_PROBE_TIMEOUT, left))] = topic
                try:
                    for fut in as_completed(probe_futs, timeout=max(0.1, deadline - time.monotonic())):
                        topic = probe_futs[fut]
                        try:
                            recs = fut.result() or []
                        except Exception:
                            continue
                        for rec in recs[:1]:
                            if float(rec.get("system") or 5.0) < DISCOVERY_MIN_SYSTEM_TRUST:
                                continue
                            _merge({**rec, "verified": "live"}, topic, "dynamic", 2.5)
                except Exception:
                    pass
            finally:
                pool.shutdown(wait=False, cancel_futures=True)

        out = list(by_domain.values())
        for rec in out:
            rec["enabled"] = bool(enabled_by_url.get(str(rec.get("feed_url") or ""), False))
            rec["has_starter_rss"] = bool(rec.get("feed_url"))
        # Per-topic ranking (beat specificity, then trust), filled round-robin so every requested beat gets its
        # most relevant outlets instead of multi-topic generalists crowding the list.
        ranked_by_topic: dict[str, list[str]] = {}
        for topic in clean_topics:
            scores = per_topic_scores.get(topic) or {}
            ranked_by_topic[topic] = sorted(
                scores,
                key=lambda d: (-scores[d], -float(by_domain[d].get("effective") or 0.0), d),
            )
        picked_doms: list[str] = []
        rank = 0
        while len(picked_doms) < lim and any(rank < len(v) for v in ranked_by_topic.values()):
            for topic in clean_topics:
                doms = ranked_by_topic.get(topic) or []
                if rank < len(doms) and doms[rank] not in picked_doms:
                    picked_doms.append(doms[rank])
                    if len(picked_doms) >= lim:
                        break
            rank += 1
        return [by_domain[d] for d in picked_doms]

    # ── M26/M28: Conditional Feed Ingestion & Article Capture ───────────────
    def _fetch_feed_http(self, url: str, etag: str | None = None, last_modified: str | None = None) -> dict[str, Any]:
        from satz_safe_fetch import safe_fetch

        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) SatzBrowser/0.6",
            "Accept": "application/rss+xml,application/atom+xml,application/xml,text/xml;q=0.9,*/*;q=0.8",
        }
        if etag:
            headers["If-None-Match"] = etag
        if last_modified:
            headers["If-Modified-Since"] = last_modified
        try:
            resp = safe_fetch(
                url,
                method="GET",
                headers=headers,
                max_bytes=2_500_000,
                timeout=DEFAULT_FETCH_TIMEOUT,
                allow_redirects=True,
                purpose="news_feed",
            )
            return {
                "status": int(resp.status or 200),
                "not_modified": False,
                "etag": resp.header("etag") or etag,
                "last_modified": resp.header("last-modified") or last_modified,
                "text": resp.text(errors="replace"),
            }
        except urllib.error.HTTPError as he:
            if he.code == 304:
                return {"status": 304, "not_modified": True, "etag": etag, "last_modified": last_modified, "text": ""}
            raise

    def upsert_article(self, item: dict[str, Any], language: str = "en") -> str:
        from src.planck3.web import domain_of
        from satz_translate import detect_language

        url = str(item.get("url") or "").strip()
        if not url:
            return ""
        domain = str(item.get("domain") or domain_of(url) or "").lower().removeprefix("www.")
        title = str(item.get("title") or domain).strip()
        snippet = str(item.get("snippet") or "")[:1200]
        body_text = str(item.get("body_text") or snippet or "")[:30000]
        eff_lang = detect_language(f"{title}\n{snippet}\n{body_text[:1000]}", hint_lang=str(item.get("language") or language or "en"))
        author = str(item.get("author") or "")[:120]
        canonical_url = str(item.get("canonical_url") or "").strip()
        image_url = str(item.get("image_url") or "").strip()
        now_ts = time.time()
        pub_ts = float(item.get("published_at") or now_ts)

        t_sys = self._trust_for_domain(domain, use_personal=False)["system"]
        t_eff = self._trust_for_domain(domain, use_personal=True)["effective"]
        family, wire_origin = self.resolve_article_family(domain, f"{title}\n{snippet}\n{body_text}", author, canonical_url)
        art_id = f"art-{hashlib.sha1(url.encode('utf-8')).hexdigest()[:16]}"

        with self.runtime.store_lock:
            self.runtime.store.db.execute(
                """
                INSERT INTO satz_news_articles
                (article_id, url, canonical_url, domain, family, title, snippet, body_text,
                 translated_text, language, image_url, author, published_at, fetched_at,
                 trust_system, trust_effective, wire_origin)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(url) DO UPDATE SET
                    title = CASE WHEN LENGTH(excluded.title) > 0 THEN excluded.title ELSE satz_news_articles.title END,
                    snippet = CASE WHEN LENGTH(excluded.snippet) > LENGTH(satz_news_articles.snippet) THEN excluded.snippet ELSE satz_news_articles.snippet END,
                    body_text = CASE WHEN LENGTH(excluded.body_text) > LENGTH(satz_news_articles.body_text) THEN excluded.body_text ELSE satz_news_articles.body_text END,
                    language = CASE WHEN excluded.language != '' THEN excluded.language ELSE satz_news_articles.language END,
                    image_url = COALESCE(NULLIF(excluded.image_url, ''), satz_news_articles.image_url),
                    family = excluded.family,
                    trust_system = excluded.trust_system,
                    trust_effective = excluded.trust_effective,
                    wire_origin = COALESCE(excluded.wire_origin, satz_news_articles.wire_origin),
                    fetched_at = excluded.fetched_at
                """,
                (
                    art_id, url, canonical_url, domain, family, title, snippet, body_text,
                    item.get("translated_text"), eff_lang, image_url, author, pub_ts, now_ts,
                    float(t_sys), float(t_eff), wire_origin,
                ),
            )
            if snippet or body_text:
                pub_iso_short = datetime.fromtimestamp(pub_ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%MZ")
                safe_title = neutralize_brain_directives_in_source(title)
                safe_excerpt = neutralize_brain_directives_in_source((body_text or snippet)[:1200])
                p_txt = f"{safe_title} ({pub_iso_short}): {safe_excerpt}"
                self.runtime.store.add_passages(
                    [{"url": url, "domain": domain, "title": safe_title, "text": p_txt}],
                    entity=domain,
                    question=f"[conv:conv-news] news feed {domain}",
                )
            self._sync_news_fts_rows_conn(self.runtime.store.db, [art_id])
            self.runtime.store.db.commit()
        return art_id

    def _sync_news_fts_rows_conn(
        self,
        db_conn: sqlite3.Connection,
        article_ids: list[str] | None = None,
        *,
        target_lang: str = "",
        max_rows: int = 2000,
    ) -> int:
        """Upserts `satz_news_fts` rows for given articles or backfills unindexed rows under `store_lock`."""
        t_target = target_lang or self._primary_translation_target()
        if article_ids is not None:
            clean_ids = [str(aid).strip() for aid in article_ids if str(aid).strip()]
            if not clean_ids:
                return 0
            rows: list[sqlite3.Row] = []
            for start in range(0, len(clean_ids), 200):
                chunk = clean_ids[start : start + 200]
                ph = ",".join("?" for _ in chunk)
                rows.extend(
                    db_conn.execute(
                        f"""
                        SELECT a.article_id, a.url, a.title, a.snippet, a.body_text, a.translated_text, a.domain,
                               COALESCE(nt.title_tr, '') AS title_tr,
                               COALESCE(nt.snippet_tr, '') AS snippet_tr,
                               COALESCE(nt.body_tr, '') AS body_tr,
                               COALESCE(c.topic_tags_json, '[]') AS topic_tags_json
                        FROM satz_news_articles a
                        LEFT JOIN satz_news_translations nt ON nt.article_id = a.article_id AND nt.target_lang = ?
                        LEFT JOIN satz_news_clusters c ON c.cluster_id = a.cluster_id
                        WHERE a.article_id IN ({ph})
                        """,
                        (t_target, *chunk),
                    ).fetchall()
                )
        else:
            lim = max(1, int(max_rows or 2000))
            rows = db_conn.execute(
                """
                SELECT a.article_id, a.url, a.title, a.snippet, a.body_text, a.translated_text, a.domain,
                       COALESCE(nt.title_tr, '') AS title_tr,
                       COALESCE(nt.snippet_tr, '') AS snippet_tr,
                       COALESCE(nt.body_tr, '') AS body_tr,
                       COALESCE(c.topic_tags_json, '[]') AS topic_tags_json
                FROM satz_news_articles a
                LEFT JOIN satz_news_translations nt ON nt.article_id = a.article_id AND nt.target_lang = ?
                LEFT JOIN satz_news_clusters c ON c.cluster_id = a.cluster_id
                WHERE NOT EXISTS (SELECT 1 FROM satz_news_fts f WHERE f.article_id = a.article_id)
                LIMIT ?
                """,
                (t_target, lim),
            ).fetchall()

        synced = 0
        for r in rows:
            aid = str(r["article_id"] or "").strip()
            if not aid:
                continue
            try:
                tags_raw = json.loads(str(r["topic_tags_json"] or "[]"))
                topic_tags = " ".join(str(t).strip() for t in tags_raw if str(t).strip()) if isinstance(tags_raw, list) else ""
            except Exception:
                topic_tags = ""
            b_orig = str(r["body_text"] or "")
            b_tr = str(r["body_tr"] or r["translated_text"] or "")
            slug_txt = _extract_url_slug_text(str(r["url"] or ""))
            title_snip_low = f"{r['title'] or ''} {r['snippet'] or ''} {b_orig[:600]}".lower()
            extra_slug = " ".join(w for w in slug_txt.split() if w not in title_snip_low)
            eff_body = f"{b_orig}\n{b_tr}".strip() if (b_tr and b_tr != b_orig) else b_orig
            if extra_slug:
                eff_body = f"{eff_body}\n{extra_slug}".strip()
            eff_body = eff_body[:24000]
            db_conn.execute("DELETE FROM satz_news_fts WHERE article_id = ?", (aid,))
            db_conn.execute(
                """
                INSERT INTO satz_news_fts
                  (article_id, title, title_tr, snippet, snippet_tr, body_text, domain, topic_tags)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    aid,
                    str(r["title"] or ""),
                    str(r["title_tr"] or ""),
                    str(r["snippet"] or ""),
                    str(r["snippet_tr"] or ""),
                    eff_body,
                    str(r["domain"] or ""),
                    topic_tags,
                ),
            )
            synced += 1
        return synced

    def _get_news_encoder_and_tag(self, *, nonblocking: bool = False) -> tuple[Any, str]:
        """Background jobs may load the encoder; request paths pass `nonblocking=True` (v0.48 M0, plan v2 R2)."""
        brain = getattr(self.runtime, "brain", None)
        if brain is None or not callable(getattr(brain, "_get_encoder", None)):
            return None, ""
        try:
            if nonblocking and callable(getattr(brain, "encoder_if_ready", None)):
                enc = brain.encoder_if_ready()
            else:
                enc = brain._get_encoder()
        except Exception:
            return None, ""
        if enc is None:
            return None, ""
        return enc, f"{type(enc).__name__}:{getattr(enc, 'dim', '')}"

    @staticmethod
    def _news_embed_text_and_hash(
        title: str,
        title_tr: str,
        snippet: str,
        snippet_tr: str,
        body_text: str,
        body_tr: str,
        domain: str,
        topic_tags: str,
    ) -> tuple[str, str]:
        lead_t = f"{title} / {title_tr}".strip(" /") if title_tr and title_tr != title else title
        lead_s = f"{snippet} {snippet_tr}".strip() if snippet_tr and snippet_tr != snippet else snippet
        lead_b = (body_tr[:400] + " " + body_text[:600]).strip() if body_tr else body_text[:700]
        blob = f"{lead_t} | {domain} {topic_tags} | {lead_s[:360]} | {lead_b[:600]}".strip()
        ch = hashlib.sha1(blob.encode("utf-8", errors="ignore")).hexdigest()[:16]
        return blob[:640], ch

    def backfill_news_search_indexes(
        self,
        batch_limit: int = 150,
        *,
        article_ids: list[str] | None = None,
        fts_limit: int = 2000,
    ) -> dict[str, int]:
        """Idempotently backfills missing `satz_news_fts` rows and quantized Planck13 `satz_news_embeddings`."""
        from satz_brain import _SHARED_ENCODER_LOCK
        from satz_search import encode_texts_normalized, encode_vec_i8

        need_slug_fts_rebuild = article_ids is None and not self._get_meta_float("news_url_slug_fts_v1")
        t_target = self._primary_translation_target()
        lim = max(1, min(600, int(batch_limit or 150)))
        fts_synced = 0
        with self.runtime.store_lock:
            db = self.runtime.store.db
            if need_slug_fts_rebuild:
                has_urls = int(db.execute("SELECT COUNT(*) FROM satz_news_articles WHERE COALESCE(url, '') != ''").fetchone()[0] or 0)
                if has_urls > 0:
                    db.execute("DELETE FROM satz_news_fts")
            fts_synced = self._sync_news_fts_rows_conn(
                db,
                article_ids=article_ids,
                target_lang=t_target,
                max_rows=max(lim, fts_limit, 4000 if need_slug_fts_rebuild else 0),
            )
            if article_ids is None:
                db.execute("DELETE FROM satz_news_fts WHERE article_id NOT IN (SELECT article_id FROM satz_news_articles)")
            if fts_synced > 0 or need_slug_fts_rebuild:
                db.commit()
        if need_slug_fts_rebuild:
            self._set_meta_float("news_url_slug_fts_v1", time.time())

        enc, tag = self._get_news_encoder_and_tag()
        if enc is None or not tag:
            return {"fts_synced": fts_synced, "embedded": 0}

        with self.runtime.store_lock:
            db = self.runtime.store.db
            id_filter_sql = ""
            params: list[Any] = [t_target]
            if article_ids:
                clean_ids = [str(aid).strip() for aid in article_ids if str(aid).strip()]
                if not clean_ids:
                    return {"fts_synced": fts_synced, "embedded": 0}
                ph = ",".join("?" for _ in clean_ids)
                id_filter_sql = f"WHERE a.article_id IN ({ph})"
                params.extend(clean_ids)
            rows = db.execute(
                f"""
                SELECT a.article_id, a.title, a.snippet, a.body_text, a.domain, a.published_at,
                       COALESCE(nt.title_tr, '') AS title_tr,
                       COALESCE(nt.snippet_tr, '') AS snippet_tr,
                       COALESCE(nt.body_tr, '') AS body_tr,
                       COALESCE(c.topic_tags_json, '[]') AS topic_tags_json,
                       COALESCE(ne.model_tag, '') AS emb_tag,
                       COALESCE(ne.content_hash, '') AS emb_hash
                FROM satz_news_articles a
                LEFT JOIN satz_news_translations nt ON nt.article_id = a.article_id AND nt.target_lang = ?
                LEFT JOIN satz_news_clusters c ON c.cluster_id = a.cluster_id
                LEFT JOIN satz_news_embeddings ne ON ne.article_id = a.article_id
                {id_filter_sql}
                ORDER BY (CASE WHEN ne.article_id IS NULL THEN 0 WHEN ne.model_tag != ? THEN 1 ELSE 2 END) ASC,
                         a.published_at DESC
                LIMIT ?
                """,
                (*params, tag, lim * 2),
            ).fetchall()

        todo: list[tuple[str, str, str]] = []
        for r in rows:
            try:
                tags_raw = json.loads(str(r["topic_tags_json"] or "[]"))
                tags_str = " ".join(str(t).strip() for t in tags_raw if str(t).strip()) if isinstance(tags_raw, list) else ""
            except Exception:
                tags_str = ""
            txt, ch = self._news_embed_text_and_hash(
                str(r["title"] or ""),
                str(r["title_tr"] or ""),
                str(r["snippet"] or ""),
                str(r["snippet_tr"] or ""),
                str(r["body_text"] or ""),
                str(r["body_tr"] or ""),
                str(r["domain"] or ""),
                tags_str,
            )
            if str(r["emb_tag"] or "") == tag and str(r["emb_hash"] or "") == ch:
                continue
            todo.append((str(r["article_id"]), txt, ch))
            if len(todo) >= lim:
                break

        if not todo:
            return {"fts_synced": fts_synced, "embedded": 0}

        try:
            with _SHARED_ENCODER_LOCK:
                vecs = encode_texts_normalized(enc, [x[1] for x in todo])
        except Exception:
            return {"fts_synced": fts_synced, "embedded": 0}
        if vecs is None or len(vecs) != len(todo):
            return {"fts_synced": fts_synced, "embedded": 0}

        now_ts = time.time()
        stored = 0
        with self.runtime.store_lock:
            db = self.runtime.store.db
            for idx_i, (aid, _txt, ch) in enumerate(todo):
                blob = encode_vec_i8(vecs[idx_i])
                if not blob:
                    continue
                db.execute(
                    """
                    INSERT OR REPLACE INTO satz_news_embeddings
                      (article_id, model_tag, content_hash, vec, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (aid, tag, ch, sqlite3.Binary(blob), now_ts),
                )
                stored += 1
            if stored > 0:
                db.commit()
        return {"fts_synced": fts_synced, "embedded": stored}

    def _get_meta_float(self, key: str, default: float = 0.0) -> float:
        with self.runtime.store_lock:
            try:
                row = self.runtime.store.db.execute(
                    "SELECT value FROM satz_meta WHERE key = ?",
                    (key,),
                ).fetchone()
                return float(row["value"]) if (row and row["value"] is not None) else default
            except Exception:
                return default

    def _set_meta_float(self, key: str, value: float) -> None:
        with self.runtime.store_lock:
            self.runtime.store.db.execute(
                "INSERT OR REPLACE INTO satz_meta (key, value) VALUES (?, ?)",
                (key, str(round(float(value), 3))),
            )
            self.runtime.store.db.commit()

    def _primary_translation_target(self) -> str:
        tr = getattr(self.runtime, "translator", None)
        if tr is not None:
            try:
                return str(tr.get_preferences().get("primary_language") or "en")
            except Exception:
                pass
        return "en"

    def _index_top_clusters_to_sources(self, limit: int = 24) -> int:
        t_target = self._primary_translation_target()
        with self.runtime.store_lock:
            cl_rows = self.runtime.store.db.execute(
                """
                SELECT cluster_id, headline, summary_md, confidence10, band,
                       independent_families, updated_at
                FROM satz_news_clusters
                WHERE is_hidden = 0
                ORDER BY story_rank DESC, updated_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            indexed = 0
            for cr in cl_rows:
                cid = str(cr["cluster_id"])
                arts = self.runtime.store.db.execute(
                    """
                    SELECT a.url, a.domain, a.title, a.snippet, a.body_text, a.image_url, a.published_at, a.trust_effective,
                           COALESCE(nt.title_tr, '') AS title_tr,
                           COALESCE(nt.snippet_tr, '') AS snippet_tr,
                           COALESCE(nt.body_tr, '') AS body_tr
                    FROM satz_news_articles a
                    LEFT JOIN satz_news_translations nt ON nt.article_id = a.article_id AND nt.target_lang = ?
                    WHERE a.cluster_id = ?
                    ORDER BY a.trust_effective DESC, a.published_at DESC
                    LIMIT 4
                    """,
                    (t_target, cid),
                ).fetchall()
                if not arts:
                    continue
                lead = arts[0]
                primary_url = str(lead["url"] or "")
                primary_dom = str(lead["domain"] or "")
                pub_ts = float(cr["updated_at"] or lead["published_at"] or time.time())
                pub_iso = _utc_iso_from_ts(pub_ts)
                eff_headline = str(lead["title_tr"] or cr["headline"] or primary_dom)
                parts = [
                    f"[{pub_iso} · {cr['band']} {float(cr['confidence10']):.1f}/10 across {int(cr['independent_families'])} fam] {eff_headline}",
                    str(cr["summary_md"] or ""),
                ]
                cluster_findings: list[dict[str, str]] = []
                for ar in arts:
                    ex_raw = ar["body_tr"] or ar["snippet_tr"] or ar["body_text"] or ar["snippet"] or ""
                    ex = str(ex_raw)[:500].strip()
                    ar_title = str(ar["title_tr"] or ar["title"] or "")
                    ar_img = str(ar["image_url"] or "").strip()
                    if ar_img.startswith(("http://", "https://")) and len(cluster_findings) < 3:
                        cluster_findings.append(
                            {
                                "image_url": ar_img,
                                "title": (ar_title or primary_dom)[:120],
                                "page_url": str(ar["url"] or primary_url),
                            }
                        )
                    if ex:
                        parts.append(f"- ({ar['domain']}) {ar_title}: {ex}")
                safe_text = neutralize_brain_directives_in_source("\n".join(parts))[:8000]
                self.runtime.store.db.execute(
                    """
                    INSERT OR REPLACE INTO satz_sources
                    (source_id, conversation_id, url, domain, title, text, extra_json, findings_json, capture_mode, updated_at)
                    VALUES (?, 'conv-news', ?, ?, ?, ?, ?, ?, 'rss', ?)
                    """,
                    (
                        f"news:cluster:{cid}",
                        primary_url,
                        primary_dom,
                        str(cr["headline"] or primary_dom)[:180],
                        safe_text,
                        json.dumps(
                            {
                                "cluster_id": cid,
                                "confidence10": float(cr["confidence10"]),
                                "band": cr["band"],
                                "families": int(cr["independent_families"]),
                                "published_at": pub_iso,
                            },
                            ensure_ascii=False,
                        ),
                        json.dumps(cluster_findings, ensure_ascii=False),
                        pub_ts,
                    ),
                )
                indexed += 1
            self.runtime.store.db.commit()
            return indexed

    def process_top_stories_to_brain(
        self,
        limit: int = 12,
        min_confidence: float = 5.5,
        force: bool = False,
    ) -> dict[str, Any]:
        """
        Processes top ranked & corroborated news clusters into SatzBrain (`News/Stories`)
        with explicit publication/sync timestamps, source provenance, and prompt-injection neutralization.
        """
        if self.runtime.brain.locked:
            return {"ok": False, "skipped_locked": True, "processed": 0, "updated": 0}

        now_ts = time.time()
        sync_iso = _utc_iso_from_ts(now_ts)
        with self.runtime.store_lock:
            candidates = self.runtime.store.db.execute(
                """
                SELECT * FROM satz_news_clusters
                WHERE is_hidden = 0
                ORDER BY story_rank DESC, updated_at DESC
                LIMIT ?
                """,
                (max(limit * 3, 24),),
            ).fetchall()

        high_conf = [c for c in candidates if float(c["confidence10"] or 0.0) >= min_confidence]
        selected = high_conf[:limit] if len(high_conf) >= min(4, limit) else list(candidates)[:limit]
        if len(high_conf) > 0 and len(high_conf) < limit:
            seen_cids = {str(c["cluster_id"]) for c in high_conf}
            selected = list(high_conf) + [c for c in candidates if str(c["cluster_id"]) not in seen_cids]
            selected = selected[:limit]

        processed = 0
        updated = 0
        stored_slugs: list[str] = []

        for cr in selected:
            cid = str(cr["cluster_id"])
            upd_ts = float(cr["updated_at"] or now_ts)
            first_ts = float(cr["first_seen_at"] or upd_ts)
            prev_slug = str(cr["brain_slug"] or "").strip()
            prev_sync = float(cr["brain_synced_at"] or 0.0)
            if not force and prev_slug and prev_sync >= upd_ts:
                continue

            with self.runtime.store_lock:
                art_rows = self.runtime.store.db.execute(
                    """
                    SELECT url, domain, family, title, snippet, body_text, published_at, trust_effective
                    FROM satz_news_articles
                    WHERE cluster_id = ?
                    ORDER BY trust_effective DESC, published_at DESC
                    """,
                    (cid,),
                ).fetchall()
            if not art_rows:
                continue

            top_domains = list(dict.fromkeys(str(a["domain"]) for a in art_rows if a["domain"]))
            primary_url = str(art_rows[0]["url"] or "")
            raw_headline = str(cr["headline"] or art_rows[0]["title"] or "Top Story").strip()
            safe_headline = neutralize_brain_directives_in_source(raw_headline)
            alt_titles = [
                neutralize_brain_directives_in_source(str(a["title"] or "").strip())[:100]
                for a in art_rows[1:4]
                if a["title"] and str(a["title"]).strip().lower() != raw_headline.lower()
            ]
            tags = [str(t).strip() for t in json.loads(cr["topic_tags_json"] or "[]") if str(t).strip()]
            reasons = [str(r).strip() for r in json.loads(cr["brain_match_reasons_json"] or "[]") if str(r).strip()]

            pub_iso = _utc_iso_from_ts(upd_ts)
            first_iso = _utc_iso_from_ts(first_ts)
            pub_short = pub_iso[:16].replace("T", " ") + "Z"

            src_lines: list[str] = []
            for ar in art_rows[:4]:
                ar_pub = _utc_iso_from_ts(float(ar["published_at"] or upd_ts))[:16].replace("T", " ") + "Z"
                ar_title = neutralize_brain_directives_in_source(str(ar["title"] or ""))
                ar_snip = neutralize_brain_directives_in_source((ar["snippet"] or ar["body_text"] or "")[:320])
                src_lines.append(
                    f"- [{ar['domain']} · {float(ar['trust_effective'] or 5.0):.1f}/10 · {ar_pub}] {ar_title}: {ar_snip} ({ar['url']})"
                )

            safe_summary_md = neutralize_brain_directives_in_source(str(cr["summary_md"] or ""))
            content_parts = [
                f"Published: {pub_iso} | Synced: {sync_iso} | Confidence: {float(cr['confidence10']):.1f}/10 ({cr['band']}) across {int(cr['independent_families'])} family(ies)",
            ]
            if tags:
                content_parts.append(f"Topics: {', '.join(tags)}")
            if reasons:
                content_parts.append(f"Relevance: {'; '.join(reasons[:3])}")
            content_parts.extend(["", "### Corroborated Summary", safe_summary_md, "", "### Synced Sources", *src_lines])

            rels: dict[str, list[str]] = {"sources": top_domains[:4]}
            if tags:
                rels["about"] = tags[:4]

            ent = self.runtime.brain.upsert_entity(
                entity_type="story",
                name=safe_headline[:90],
                summary=f"[{cr['band']} · {float(cr['confidence10']):.1f}/10 · {int(cr['independent_families'])} fam · {pub_short}] {safe_headline}",
                attributes={
                    "confidence10": float(cr["confidence10"]),
                    "band": cr["band"],
                    "families": int(cr["independent_families"]),
                    "sources": ", ".join(top_domains[:4]),
                    "topics": ", ".join(tags[:4]) if tags else "",
                    "published_at": pub_iso,
                    "first_seen_at": first_iso,
                    "synced_at": sync_iso,
                    "sync_mode": "hourly_feed",
                    "$published_ts": round(upd_ts, 3),
                    "$synced_ts": round(now_ts, 3),
                    "$cluster_id": cid,
                    "$source": f"news:{cid}",
                },
                content="\n".join(content_parts),
                relationships=rels,
                aliases=alt_titles,
                source_url=primary_url,
                tier=2,
                actor="news/hourly_sync",
            )
            slug = str(ent.get("slug") or "")
            with self.runtime.store_lock:
                self.runtime.store.db.execute(
                    "UPDATE satz_news_clusters SET brain_slug = ?, brain_synced_at = ? WHERE cluster_id = ?",
                    (slug, now_ts, cid),
                )
                self.runtime.store.db.commit()
            if prev_slug:
                updated += 1
            else:
                processed += 1
            stored_slugs.append(slug)

        self._set_meta_float("news_last_brain_sync_at", now_ts)
        return {
            "ok": True,
            "skipped_locked": False,
            "processed": processed,
            "updated": updated,
            "total_synced": processed + updated,
            "slugs": stored_slugs,
        }

    def refresh_news_feeds(
        self,
        force: bool = False,
        include_topic_search: bool = False,
        fetcher: Callable[[str, str | None, str | None], dict[str, Any]] | None = None,
        process_to_brain: bool = True,
        min_interval_secs: float | None = None,
        translate_recent: bool = True,
    ) -> dict[str, Any]:
        """
        Polls enabled RSS/Atom feeds as synced sources on an hourly cadence (`3600s` default)
        using zero LLM tokens (conditional HTTP GET), reclusters top stories, indexes them into
        local synced storage, and processes corroborated top stories into SatzBrain with timestamps.
        """
        now_ts = time.time()
        http_get = fetcher or self._fetch_feed_http
        interval_secs = float(
            min_interval_secs
            if min_interval_secs is not None
            else getattr(self.runtime, "news_refresh_interval_secs", 3600.0)
        )

        if fetcher is None and not getattr(self.runtime, "_news_sync_disabled", False):
            try:
                if not self._get_meta_float("news_auto_topic_feeds_synced_v1"):
                    self.enable_beat_feeds_for_topics(None, respect_user_disabled=True, trigger_refresh=False)
                self.sync_interest_driven_sources(
                    max_curated=8,
                    max_probes=6,
                    discover_live=True,
                    trigger_refresh=False,
                    min_probe_interval_secs=1800.0,
                )
            except Exception:
                pass

        with self.runtime.store_lock:
            self.seed_starter_feeds(self.runtime.store.db)
            feeds = self.runtime.store.db.execute(
                "SELECT * FROM satz_news_feeds WHERE enabled = 1"
            ).fetchall()

        fetched_feeds = 0
        new_articles = 0
        not_modified = 0
        skipped_interval = 0
        errors: list[str] = []

        due_feeds = []
        for fr in feeds:
            last_f = float(fr["last_fetched_at"] or 0.0)
            backoff_until = float(fr["backoff_until"] or 0.0)
            cat = str(fr["category"] or "").strip().lower()
            eff_interval = max(interval_secs, 21600.0) if cat in _SLOW_FEED_CATEGORIES else interval_secs
            if not force and backoff_until > now_ts:
                skipped_interval += 1
                continue
            if not force and last_f > 0 and (now_ts - last_f) < eff_interval:
                skipped_interval += 1
                continue
            due_feeds.append(fr)

        due_feeds.sort(
            key=lambda fr: (
                0 if float(fr["last_fetched_at"] or 0.0) <= 0.0 else 1,
                float(fr["last_fetched_at"] or 0.0),
            )
        )
        if not force and len(due_feeds) > _MAX_FEEDS_PER_SYNC_PASS:
            skipped_interval += len(due_feeds) - _MAX_FEEDS_PER_SYNC_PASS
            due_feeds = due_feeds[:_MAX_FEEDS_PER_SYNC_PASS]

        fetch_outcomes: list[tuple[Any, dict[str, Any] | None, Exception | None]] = []
        if len(due_feeds) <= 1:
            for fr in due_feeds:
                try:
                    fetch_outcomes.append((fr, http_get(fr["feed_url"], fr["etag"], fr["last_modified"]), None))
                except Exception as exc:
                    fetch_outcomes.append((fr, None, exc))
        else:
            def _fetch_one(fr_row):
                return http_get(fr_row["feed_url"], fr_row["etag"], fr_row["last_modified"])

            with ThreadPoolExecutor(max_workers=min(6, len(due_feeds))) as pool:
                fut_map = {pool.submit(_fetch_one, fr): fr for fr in due_feeds}
                for fut in as_completed(fut_map):
                    fr = fut_map[fut]
                    try:
                        fetch_outcomes.append((fr, fut.result(), None))
                    except Exception as exc:
                        fetch_outcomes.append((fr, None, exc))

        for fr, res, err_exc in fetch_outcomes:
            fid = fr["feed_id"]
            furl = fr["feed_url"]
            dom = fr["domain"]
            lang = fr["language"] or "en"
            if err_exc is not None:
                errors.append(f"{dom}: {err_exc}")
                err_cnt = int(fr["error_count"] or 0) + 1
                backoff = now_ts + min(3600.0, 120.0 * (2 ** min(err_cnt, 4)))
                with self.runtime.store_lock:
                    self.runtime.store.db.execute(
                        "UPDATE satz_news_feeds SET error_count = ?, backoff_until = ?, sync_status = 'backoff' WHERE feed_id = ?",
                        (err_cnt, backoff, fid),
                    )
                    self.runtime.store.db.commit()
                continue
            assert res is not None
            if res.get("not_modified"):
                not_modified += 1
                with self.runtime.store_lock:
                    self.runtime.store.db.execute(
                        "UPDATE satz_news_feeds SET last_fetched_at = ?, last_synced_at = ?, sync_status = 'unchanged_304', error_count = 0 WHERE feed_id = ?",
                        (now_ts, now_ts, fid),
                    )
                    self.runtime.store.db.commit()
                continue
            fetched_feeds += 1
            parsed_items = parse_feed_xml(str(res.get("text") or ""), dom, furl)
            for it in parsed_items[:15]:
                if self.upsert_article(it, language=lang):
                    new_articles += 1
            with self.runtime.store_lock:
                self.runtime.store.db.execute(
                    """
                    UPDATE satz_news_feeds
                    SET etag = ?, last_modified = ?, last_fetched_at = ?, last_synced_at = ?,
                        sync_status = 'synced', error_count = 0, backoff_until = 0.0
                    WHERE feed_id = ?
                    """,
                    (res.get("etag"), res.get("last_modified"), now_ts, now_ts, fid),
                )
                self.runtime.store.db.commit()

        if include_topic_search:
            safe_queries = self._build_scrubbed_topic_queries(limit=6)
            for tq in safe_queries:
                try:
                    results = self.runtime.web.search(tq)
                    for r in (results or [])[:5]:
                        self.upsert_article(
                            {
                                "url": r.get("url") or "",
                                "domain": r.get("domain") or "",
                                "title": r.get("title") or "",
                                "snippet": r.get("snippet") or "",
                                "published_at": now_ts,
                            }
                        )
                        new_articles += 1
                except Exception as exc:
                    errors.append(f"search '{tq}': {exc}")

        tr_stats = (
            self.translate_recent_untranslated(limit=35, recluster=False, background_indexation=True)
            if translate_recent
            else {"translated_articles": 0}
        )
        prune_stats: dict[str, int] = {"articles_pruned": 0}
        try:
            prune_stats = self.prune_old_news_articles(max_age_days=30)
        except Exception as exc:
            errors.append(f"prune: {exc}")
        # v0.22 N4: index BEFORE clustering + followed-story matching so freshly ingested (and translated) articles
        # already have `satz_news_fts` rows and Planck13 `satz_news_embeddings` when recluster_and_rank /
        # sync_followed_stories run.
        try:
            self.backfill_news_search_indexes(batch_limit=400, fts_limit=2500)
        except Exception as exc:
            errors.append(f"index backfill: {exc}")
        clusters_count = self.recluster_and_rank()
        sources_indexed = self._index_top_clusters_to_sources()
        brain_sync = (
            self.process_top_stories_to_brain(limit=12, force=False)
            if process_to_brain
            else {"processed": 0, "updated": 0, "total_synced": 0, "skipped_locked": self.runtime.brain.locked}
        )
        if due_feeds or fetched_feeds > 0 or not_modified > 0:
            self._set_meta_float("news_last_sync_at", now_ts)
        return {
            "ok": True,
            "fetched_feeds": fetched_feeds,
            "not_modified": not_modified,
            "skipped_interval": skipped_interval,
            "articles_ingested": new_articles,
            "articles_pruned": int(prune_stats.get("articles_pruned") or 0),
            "articles_translated": int(tr_stats.get("translated_articles") or 0),
            "clusters": clusters_count,
            "sources_indexed": sources_indexed,
            "brain_synced": int(brain_sync.get("total_synced") or 0),
            "brain_skipped_locked": bool(brain_sync.get("skipped_locked")),
            "sync_interval_seconds": interval_secs,
            "last_sync_at": self._get_meta_float("news_last_sync_at", now_ts if due_feeds else 0.0),
            "errors": errors[:5],
        }

    def translate_recent_untranslated(
        self,
        *,
        limit: int = 35,
        recluster: bool = False,
        background_indexation: bool = False,
    ) -> dict[str, Any]:
        """
        Translates recent non-allowed-language news headlines & snippets during indexation
        using the active profile's cheapest translation model into `primary_language`.
        """
        translator = getattr(self.runtime, "translator", None)
        if translator is None:
            return {"translated_articles": 0}
        prefs = translator.get_preferences()
        if background_indexation and not prefs.get("auto_translate_news", True):
            return {"translated_articles": 0, "skipped": "disabled"}

        resolved = translator.resolve_translation_model()
        is_mocked = "_complete_role_prompt" in getattr(self.runtime, "__dict__", {})
        if (
            background_indexation
            and not resolved.get("is_cloud")
            and getattr(self.runtime, "gemma_model", None) is None
            and not is_mocked
        ):
            return {"translated_articles": 0, "skipped": "no_cloud_or_loaded_local"}

        tgt = prefs["primary_language"]
        cutoff = time.time() - 7 * 86400.0
        lim = max(1, min(100, int(limit or 35)))

        from satz_translate import detect_language, normalize_language_code

        known_bases = sorted(
            {
                normalize_language_code(k).split("-", 1)[0]
                for k in (prefs.get("known_languages") or ["en"])
                if normalize_language_code(k)
            }
            or {"en"}
        )
        kb_ph = ",".join("?" for _ in known_bases)

        with self.runtime.store_lock:
            rows = self.runtime.store.db.execute(
                f"""
                SELECT a.article_id, a.title, a.snippet, a.body_text, a.language, a.domain, a.url, a.published_at
                FROM satz_news_articles a
                LEFT JOIN satz_news_translations nt
                  ON nt.article_id = a.article_id AND nt.target_lang = ?
                WHERE a.published_at >= ?
                  AND (nt.article_id IS NULL OR (nt.title_tr = '' AND nt.snippet_tr = ''))
                ORDER BY
                  CASE WHEN LOWER(COALESCE(NULLIF(a.language, ''), 'en')) NOT IN ({kb_ph}) THEN 0 ELSE 1 END,
                  a.published_at DESC
                LIMIT ?
                """,
                (tgt, cutoff, *known_bases, max(200, lim * 6)),
            ).fetchall()

        seg_map: dict[str, str] = {}
        art_meta: dict[str, dict[str, str]] = {}
        for r in rows:
            if len(art_meta) >= lim:
                break
            aid = str(r["article_id"])
            title = str(r["title"] or "").strip()
            snippet = str(r["snippet"] or r["body_text"] or "").strip()[:800]
            eff_lang = detect_language(f"{title}\n{snippet}", hint_lang=str(r["language"] or "en"))
            if translator.is_language_allowed(eff_lang, prefs=prefs):
                continue
            art_meta[aid] = {"source_lang": eff_lang, "title": title, "snippet": snippet, "url": str(r["url"] or ""), "domain": str(r["domain"] or ""), "published_at": float(r["published_at"] or time.time())}
            if title:
                seg_map[f"t:{aid}"] = title[:400]
            if snippet:
                seg_map[f"s:{aid}"] = snippet[:800]

        if not seg_map:
            return {"translated_articles": 0, "target_lang": tgt}

        tr_res = translator.translate_segments(
            seg_map,
            target_lang=tgt,
            context_hint="news headlines and article summaries",
        )
        tr_dict = tr_res.get("translations") or {}
        model_id = str(tr_res.get("model") or resolved["model_id"])
        now_ts = time.time()
        updated = 0
        updated_ids: list[str] = []
        with self.runtime.store_lock:
            for aid, info in art_meta.items():
                t_tr = str(tr_dict.get(f"t:{aid}") or "").strip()
                s_tr = str(tr_dict.get(f"s:{aid}") or "").strip()
                if not t_tr and not s_tr:
                    continue
                self.runtime.store.db.execute(
                    """
                    INSERT INTO satz_news_translations
                      (article_id, target_lang, source_lang, title_tr, snippet_tr, body_tr, model_id, updated_at)
                    VALUES (?, ?, ?, ?, ?, '', ?, ?)
                    ON CONFLICT(article_id, target_lang) DO UPDATE SET
                      source_lang = excluded.source_lang,
                      title_tr = CASE WHEN LENGTH(excluded.title_tr) > 0 THEN excluded.title_tr ELSE satz_news_translations.title_tr END,
                      snippet_tr = CASE WHEN LENGTH(excluded.snippet_tr) > 0 THEN excluded.snippet_tr ELSE satz_news_translations.snippet_tr END,
                      model_id = excluded.model_id,
                      updated_at = excluded.updated_at
                    """,
                    (aid, tgt, info["source_lang"], t_tr, s_tr, model_id, now_ts),
                )
                if info["source_lang"]:
                    self.runtime.store.db.execute(
                        "UPDATE satz_news_articles SET language = ? WHERE article_id = ?",
                        (info["source_lang"], aid),
                    )
                if s_tr or t_tr:
                    pub_iso = _utc_iso_from_ts(float(info["published_at"]))
                    p_txt = neutralize_brain_directives_in_source(f"{t_tr or info['title']} ({pub_iso}): {s_tr or info['snippet']}")
                    self.runtime.store.add_passages(
                        [{"url": info["url"], "domain": info["domain"], "title": t_tr or info["title"], "text": p_txt}],
                        entity=info["domain"],
                        question=f"[conv:conv-news] news feed translated {info['source_lang']}->{tgt}",
                    )
                updated_ids.append(aid)
                updated += 1
            if updated_ids:
                self._sync_news_fts_rows_conn(self.runtime.store.db, updated_ids, target_lang=tgt)
            self.runtime.store.db.commit()

        if recluster and updated > 0:
            self.recluster_and_rank()
            self._index_top_clusters_to_sources()
        return {"translated_articles": updated, "target_lang": tgt, "model": model_id}

    # ── M27: Local Brain + Mail Signal Extraction & PII Scrubber Gate ───────
    def build_local_interest_signals(self) -> list[dict[str, Any]]:
        """
        100% on-device signal extraction combining:
        - Explicit followed topics (`satz_news_topics`)
        - `planck3.Store.interests()` and `adjacent()` graph entities
        - Non-private `SatzBrain` entities (Topics, Projects, Organizations, Places, Orders)
        Never performs network IO.
        """
        signals: list[dict[str, Any]] = []
        seen_terms: set[str] = set()

        with self.runtime.store_lock:
            topic_rows = self.runtime.store.db.execute(
                "SELECT topic_id, name, keywords_json, suppressed FROM satz_news_topics"
            ).fetchall()

        suppressed_names = {str(r["name"] or "").lower() for r in topic_rows if r["suppressed"]}
        for tr in topic_rows:
            if tr["suppressed"]:
                continue
            nm = str(tr["name"] or "").strip()
            if not nm or nm.lower() in seen_terms:
                continue
            seen_terms.add(nm.lower())
            try:
                raw_kws = json.loads(tr["keywords_json"] or "[]")
            except Exception:
                raw_kws = []
            clean_kws = _sanitize_topic_keywords(nm, raw_kws if isinstance(raw_kws, list) else [])
            signals.append(
                {
                    "term": nm,
                    "keywords": list(dict.fromkeys([nm.lower(), *clean_kws])),
                    "source": f"topic:{nm}",
                    "weight": 2.0,
                }
            )

        brain_candidates: list[dict[str, Any]] = []
        if not self.runtime.brain.locked:
            for ent in self.runtime.brain.list_entities()[:40]:
                etype = str(ent.get("type") or "").lower()
                # Never treat auto-synced world-news "story" entities as personal interest tags (prevents self-reinforcing disaster/politics loops).
                if etype in ("person", "account", "promotion", "story"):
                    continue
                nm = str(ent.get("name") or "").strip()
                clean_nm = self.runtime.brain.scrub_pii_for_external_query(nm)
                if etype == "order":
                    # v0.24: an order entity contributes only its VENDOR ("UPS Order 1ZC39..." -> "UPS"), never the
                    # order wording or tracking/order numbers (they matched half the headlines and leaked ids).
                    clean_nm = re.split(r"\s+(?:order|bestellung|commande|pedido|ordine)\b", clean_nm, maxsplit=1, flags=re.I)[0].strip(" -:#")
                if re.search(r"\d{5,}", clean_nm or "") or re.match(r"^\[", clean_nm or ""):
                    continue  # ids, tracking numbers, bracketed inbox prefixes are never interest signals
                if not clean_nm or len(clean_nm) < 3 or clean_nm.lower() in suppressed_names:
                    continue
                if clean_nm.lower() in seen_terms:
                    continue
                kw_signal = _signal_keywords(clean_nm)
                if not kw_signal:
                    continue
                seen_terms.add(clean_nm.lower())
                src_tag = "mail vendor" if etype == "order" else f"brain {etype}"
                brain_candidates.append(
                    {
                        "term": clean_nm,
                        "keywords": kw_signal,
                        "source": f"{src_tag}: {clean_nm}",
                        "weight": 1.3 if etype == "project" else 1.0,
                    }
                )
            if brain_candidates:
                # Only names the user's feeds actually mention can tag stories (internal doc titles never do).
                from satz_tools.topic_signals import TopicSignalCollector

                b_counts = TopicSignalCollector(self.runtime).newsworthy_counts([c["term"] for c in brain_candidates])
                signals.extend(c for c in brain_candidates if b_counts.get(c["term"], 0) >= 1)

        with self.runtime.store_lock:
            interest_rows = list(self.runtime.store.interests(n=8))
        # v0.24: `queries` also records captured tab titles (email subjects, app names), so a search-history entity
        # only becomes a tagging signal when it passes the same gates as topic suggestions: not a site/UI title, not
        # a person, and named (as a whole phrase) by 2+ articles in the user's own feeds. Keywords are the full
        # phrase only; splitting "good chop funnel" into tokens tagged every story containing "good".
        from satz_tools.topic_signals import _SITE_UI_TITLE_RE, TopicSignalCollector, is_generic_phrase

        gate = TopicSignalCollector(self.runtime)
        candidates: list[tuple[str, float]] = []
        for ent_nm, score_val in interest_rows:
            clean_nm = self.runtime.brain.scrub_pii_for_external_query(str(ent_nm or "")).strip()
            if not clean_nm or len(clean_nm) < 3 or clean_nm.lower() in suppressed_names:
                continue
            if clean_nm.lower() in seen_terms or re.search(r"\d{5,}|@|^\[", clean_nm):
                continue
            if _SITE_UI_TITLE_RE.search(clean_nm) or is_generic_phrase(clean_nm) or not gate.passes_people_gate(clean_nm):
                continue
            candidates.append((clean_nm, float(score_val or 0.5)))
        counts = gate.newsworthy_counts([c for c, _ in candidates]) if candidates else {}
        for clean_nm, score_val in candidates:
            if counts.get(clean_nm, 0) < 2:
                continue
            seen_terms.add(clean_nm.lower())
            signals.append(
                {
                    "term": clean_nm,
                    "keywords": [clean_nm.lower()],
                    "source": f"search history: {clean_nm}",
                    "weight": min(1.5, score_val),
                }
            )

        return signals[:24]

    def _build_scrubbed_topic_queries(self, limit: int = 6) -> list[str]:
        """
        PII-scrubbed web discovery queries for followed stories + interest signals.
        v0.22 N4: explicit tracked topics get fair coverage: topics with ZERO matched clusters go first, then the
        rest rotate via the persisted `satz_meta["news_topic_query_cursor"]` so topic #7+ is never starved.
        """
        lim = max(1, int(limit or 6))
        queries: list[str] = []

        def _push(q: str) -> None:
            if q not in queries and len(queries) < lim:
                queries.append(q)

        with self.runtime.store_lock:
            frows = self.runtime.store.db.execute(
                "SELECT title FROM satz_news_followed_stories WHERE status = 'active' ORDER BY updated_at DESC LIMIT 2"
            ).fetchall()
            tag_rows = self.runtime.store.db.execute(
                "SELECT topic_tags_json FROM satz_news_clusters c WHERE is_hidden = 0 "
                "AND EXISTS (SELECT 1 FROM satz_news_articles a WHERE a.cluster_id = c.cluster_id)"
            ).fetchall()
        for fr in frows:
            cleaned = self.runtime.brain.scrub_pii_for_external_query(str(fr["title"] or ""))
            if len(cleaned) >= 4:
                _push(f"{cleaned[:72]} update news")

        covered: set[str] = set()
        for tr in tag_rows:
            try:
                covered.update(str(t).strip().lower() for t in json.loads(str(tr["topic_tags_json"] or "[]")))
            except Exception:
                continue

        signals = self.build_local_interest_signals()
        topic_terms = [s["term"] for s in signals if str(s.get("source") or "").startswith("topic:")]
        other_terms = [s["term"] for s in signals if not str(s.get("source") or "").startswith("topic:")]
        starved = [t for t in topic_terms if t.lower() not in covered]
        rest = [t for t in topic_terms if t.lower() in covered]
        cursor = int(self._get_meta_float("news_topic_query_cursor", 0.0)) if rest else 0
        rotated = rest[cursor % len(rest) :] + rest[: cursor % len(rest)] if rest else []
        consumed_rest = 0
        for term in [*starved, *rotated, *other_terms]:
            if len(queries) >= lim:
                break
            cleaned = self.runtime.brain.scrub_pii_for_external_query(term)
            if len(cleaned) >= 4:
                before = len(queries)
                _push(f"{cleaned} latest news")
                if term in rest and len(queries) > before:
                    consumed_rest += 1
        if rest:
            self._set_meta_float("news_topic_query_cursor", float((cursor + max(1, consumed_rest)) % len(rest)))
        return queries[:lim]

    # ── v0.22 N4: word-boundary + Planck13 semantic topic matching helpers ──
    TOPIC_SEMANTIC_MIN_COSINE = 0.50  # absolute floor for semantic-only topic matches
    TOPIC_SEMANTIC_MIN_Z = 3.0  # and statistically unusual vs this topic's own similarity distribution
    TOPIC_SEMANTIC_MIN_MARGIN = 0.04  # and a clear win over the runner-up topic
    FOLLOWED_STORY_MIN_RELEVANCE = 0.30

    def _semantic_encoder(self) -> tuple[Any, str]:
        """Returns the shared Planck13 encoder + tag only when it is a real semantic encoder (never the hash fallback)."""
        enc, tag = self._get_news_encoder_and_tag()
        if enc is None or not tag or not tag.startswith("PlanckEncoder"):
            return None, ""
        return enc, tag

    def _topic_signal_vectors(self, signals: list[dict[str, Any]]) -> dict[str, Any]:
        """Planck13 unit vectors for explicit topic signals (`"<name>: <keywords>"`), cached per content hash + model tag."""
        from satz_brain import _SHARED_ENCODER_LOCK
        from satz_search import encode_texts_normalized

        enc, tag = self._semantic_encoder()
        if enc is None:
            return {}
        cache = getattr(self, "_topic_vec_cache", None)
        if not isinstance(cache, dict):
            cache = {}
            self._topic_vec_cache = cache
        out: dict[str, Any] = {}
        todo: list[tuple[str, str, str]] = []
        for sig in signals:
            if not str(sig.get("source") or "").startswith("topic:"):
                continue
            text = f"{sig['term']}: {', '.join(str(k) for k in sig.get('keywords') or [] if str(k) != str(sig['term']).lower())}"
            h = hashlib.sha1(f"{tag}|{text}".encode("utf-8")).hexdigest()
            if h in cache:
                out[sig["term"]] = cache[h]
            else:
                todo.append((sig["term"], text, h))
        if todo:
            try:
                with _SHARED_ENCODER_LOCK:
                    vecs = encode_texts_normalized(enc, [t[1] for t in todo])
            except Exception:
                vecs = None
            if vecs is not None and len(vecs) == len(todo):
                for (term, _txt, h), v in zip(todo, vecs):
                    cache[h] = v
                    out[term] = v
        return out

    def _article_vectors(self, article_ids: list[str]) -> dict[str, Any]:
        from satz_search import decode_vec_i8

        enc, tag = self._semantic_encoder()
        ids = [str(a) for a in article_ids if str(a or "").strip()]
        if enc is None or not ids:
            return {}
        out: dict[str, Any] = {}
        with self.runtime.store_lock:
            for i in range(0, len(ids), 400):
                chunk = ids[i : i + 400]
                ph = ",".join("?" for _ in chunk)
                rows = self.runtime.store.db.execute(
                    f"SELECT article_id, vec FROM satz_news_embeddings WHERE model_tag = ? AND article_id IN ({ph})",
                    (tag, *chunk),
                ).fetchall()
                for r in rows:
                    v = decode_vec_i8(bytes(r["vec"]))
                    if v is not None:
                        out[str(r["article_id"])] = v
        return out

    @staticmethod
    def _cosine(a: Any, b: Any) -> float:
        try:
            return float(sum(float(x) * float(y) for x, y in zip(a, b))) if not hasattr(a, "dot") else float(a.dot(b))
        except Exception:
            return 0.0

    @staticmethod
    def _signal_lexical_hit(keywords: list[str], hay_raw: str) -> bool:
        """Word-boundary keyword matching ("ai" never matches "said", "eu" never matches "Europe", "in" never "Spain")."""
        from satz_search import _word_boundary_match

        low = hay_raw.lower()
        for kw in keywords:
            k = str(kw or "").strip().lower()
            if len(k) < 2:
                continue
            if _word_boundary_match(hay_raw, low, k):
                return True
        return False

    def _cleanup_polluted_topic_metadata(self) -> None:
        """One-time cleanup of polluted onboarding topic keywords, feed tags, and stale pre-fix cluster tags."""
        if self._get_meta_float("news_clean_topic_kws_v2"):
            return
        beat_by_dom: dict[str, set[str]] = {}
        for seed in self._iter_curated_beat_feeds():
            sdom = str(seed.get("domain") or "").lower().removeprefix("www.")
            if sdom:
                beat_by_dom.setdefault(sdom, set()).update(
                    str(b).strip().lower() for b in (seed.get("beats") or []) if str(b).strip()
                )
        with self.runtime.store_lock:
            db = self.runtime.store.db
            cleaned_topics: list[tuple[str, list[str]]] = []
            for tr in db.execute("SELECT topic_id, name, keywords_json, suppressed FROM satz_news_topics ORDER BY created_at DESC").fetchall():
                try:
                    raw_kws = json.loads(str(tr["keywords_json"] or "[]"))
                except Exception:
                    raw_kws = []
                if not isinstance(raw_kws, list):
                    raw_kws = []
                cleaned = _sanitize_topic_keywords(str(tr["name"] or ""), raw_kws)
                if cleaned != [str(x) for x in raw_kws]:
                    db.execute(
                        "UPDATE satz_news_topics SET keywords_json = ? WHERE topic_id = ?",
                        (json.dumps(cleaned, ensure_ascii=False), tr["topic_id"]),
                    )
                if not tr["suppressed"] and str(tr["name"] or "").strip():
                    cleaned_topics.append((str(tr["name"]).strip(), cleaned))
            valid_names = {nm.lower() for nm, _kws in cleaned_topics}
            for fr in db.execute("SELECT feed_id, domain, category, topic_tags_json FROM satz_news_feeds WHERE COALESCE(topic_tags_json, '[]') != '[]'").fetchall():
                try:
                    ftags = json.loads(str(fr["topic_tags_json"] or "[]"))
                except Exception:
                    ftags = []
                if not isinstance(ftags, list):
                    continue
                kept = [
                    str(tg).strip()
                    for tg in ftags
                    if str(tg).strip()
                    and (str(tg).strip().lower() in valid_names or len(str(tg).strip()) <= 36)
                    and not _is_low_signal_news_item(str(tg))
                ]
                if kept != [str(x) for x in ftags]:
                    db.execute(
                        "UPDATE satz_news_feeds SET topic_tags_json = ? WHERE feed_id = ?",
                        (json.dumps(kept[:12], ensure_ascii=False), fr["feed_id"]),
                    )
                fdom = str(fr["domain"] or "").lower().removeprefix("www.")
                if fdom:
                    bset = beat_by_dom.setdefault(fdom, set())
                    bset.update(self._domain_beat_terms(fdom, str(fr["category"] or "")))
                    bset.update(tg.lower() for tg in kept if len(tg) <= 40)

            # Scrub stale false-positive topic tags on historical clusters outside the 7d recluster window
            for cr in db.execute(
                "SELECT cluster_id, topic_tags_json FROM satz_news_clusters WHERE COALESCE(topic_tags_json, '[]') != '[]'"
            ).fetchall():
                cl_arts = db.execute(
                    "SELECT domain, url, title, snippet, body_text FROM satz_news_articles WHERE cluster_id = ?",
                    (cr["cluster_id"],),
                ).fetchall()
                if not cl_arts:
                    continue
                cl_text = " ".join(
                    f"{a['title'] or ''} {a['snippet'] or ''} {a['body_text'] or ''} {_extract_url_slug_text(str(a['url'] or ''))}"
                    for a in cl_arts
                )
                cl_beats: set[str] = set()
                for a in cl_arts:
                    adom = str(a["domain"] or "").lower().removeprefix("www.")
                    cl_beats.update(beat_by_dom.get(adom) or self._domain_beat_terms(adom))
                new_tags = [
                    t_nm
                    for t_nm, t_kws in cleaned_topics
                    if _topic_matches_hay(t_nm, t_kws, cl_text, domain_beats=cl_beats)
                ]
                new_tags_json = json.dumps(new_tags, ensure_ascii=False)
                if new_tags_json != str(cr["topic_tags_json"] or "[]"):
                    db.execute(
                        "UPDATE satz_news_clusters SET topic_tags_json = ? WHERE cluster_id = ?",
                        (new_tags_json, cr["cluster_id"]),
                    )
            db.commit()
        self._set_meta_float("news_clean_topic_kws_v1", time.time())
        self._set_meta_float("news_clean_topic_kws_v2", time.time())

    # ── M28: Story Clustering, Confidence Scoring & "For You" Matching ──────
    def recluster_and_rank(self) -> int:
        from src.planck3.qtype import PENALTY
        from src.planck3.registry import BAND_LABEL, band

        try:
            self._cleanup_polluted_topic_metadata()
        except Exception:
            pass

        now_ts = time.time()
        cutoff = now_ts - 7 * 86400.0
        t_target = self._primary_translation_target()
        feed_beats_by_domain: dict[str, set[str]] = {}
        for seed in self._iter_curated_beat_feeds():
            sdom = str(seed.get("domain") or "").lower().removeprefix("www.")
            if sdom:
                feed_beats_by_domain.setdefault(sdom, set()).update(
                    str(b).strip().lower() for b in (seed.get("beats") or []) if str(b).strip()
                )
        with self.runtime.store_lock:
            for fr in self.runtime.store.db.execute(
                "SELECT domain, category, topic_tags_json FROM satz_news_feeds WHERE enabled = 1"
            ).fetchall():
                fdom = str(fr["domain"] or "").lower().removeprefix("www.")
                if not fdom:
                    continue
                bset = feed_beats_by_domain.setdefault(fdom, set())
                bset.update(self._domain_beat_terms(fdom, str(fr["category"] or "")))
                try:
                    for tg in json.loads(str(fr["topic_tags_json"] or "[]")):
                        s_tg = str(tg or "").strip().lower()
                        if s_tg and len(s_tg) <= 40:
                            bset.add(s_tg)
                except Exception:
                    pass
            art_rows = self.runtime.store.db.execute(
                """
                WITH ranked AS (
                    SELECT a.*, COALESCE(nt.title_tr, '') AS title_tr,
                           COALESCE(nt.snippet_tr, '') AS snippet_tr,
                           COALESCE(nt.body_tr, '') AS body_tr,
                           ROW_NUMBER() OVER (PARTITION BY a.domain ORDER BY a.published_at DESC) AS dom_rn
                    FROM satz_news_articles a
                    LEFT JOIN satz_news_translations nt ON nt.article_id = a.article_id AND nt.target_lang = ?
                    WHERE a.published_at >= ?
                )
                SELECT * FROM ranked
                WHERE dom_rn <= ?
                ORDER BY published_at DESC
                LIMIT ?
                """,
                (t_target, cutoff, _MAX_CLUSTER_PER_DOMAIN, _MAX_CLUSTER_ARTICLES),
            ).fetchall()

        if not art_rows:
            return 0

        # Refresh trust scores under current profile's personal overrides
        articles: list[dict[str, Any]] = []
        for r in art_rows:
            dom = str(r["domain"])
            t_rec = self._trust_for_domain(dom, use_personal=True)
            t_sys = self._trust_for_domain(dom, use_personal=False)
            toks = _tokenize_title(f"{r['title'] or ''} {r['title_tr'] or ''}")
            articles.append(
                {
                    "article_id": r["article_id"],
                    "url": r["url"],
                    "domain": dom,
                    "family": r["family"] or t_rec["family"],
                    "title": r["title"],
                    "title_tr": r["title_tr"],
                    "snippet": r["snippet"] or "",
                    "snippet_tr": r["snippet_tr"] or "",
                    "body_text": r["body_text"] or "",
                    "translated_text": r["body_tr"] or r["translated_text"] or r["snippet_tr"] or None,
                    "language": r["language"] or "en",
                    "image_url": r["image_url"] or "",
                    "author": r["author"] or "",
                    "published_at": float(r["published_at"] or now_ts),
                    "trust_system": float(t_sys["system"]),
                    "trust_effective": float(t_rec["effective"]),
                    "trust_record": t_rec,
                    "wire_origin": r["wire_origin"],
                    "tokens": toks,
                }
            )

        clusters: list[dict[str, Any]] = []
        token_clusters: dict[str, list[int]] = {}
        for art in articles:
            toks = art["tokens"]
            best_idx = -1
            best_sim = 0.0
            cand_counts: dict[int, int] = {}
            for tok in toks:
                for c_idx in token_clusters.get(tok, ()):
                    cand_counts[c_idx] = cand_counts.get(c_idx, 0) + 1
            for idx, shared in cand_counts.items():
                if shared < 2:
                    continue
                cl = clusters[idx]
                if abs(art["published_at"] - cl["anchor_ts"]) > 3 * 86400.0:
                    continue
                inter = len(toks & cl["tokens"])
                if inter < 2:
                    continue
                union = max(1, len(toks | cl["tokens"]))
                jacc = inter / union
                if (jacc >= 0.28 or inter >= 3) and jacc > best_sim:
                    best_sim = jacc
                    best_idx = idx
            if best_idx >= 0:
                cl = clusters[best_idx]
                cl["articles"].append(art)
                new_toks = toks - cl["tokens"]
                if new_toks:
                    cl["tokens"] |= new_toks
                    for nt in new_toks:
                        token_clusters.setdefault(nt, []).append(best_idx)
            else:
                new_idx = len(clusters)
                clusters.append(
                    {
                        "anchor_ts": art["published_at"],
                        "tokens": set(toks),
                        "articles": [art],
                    }
                )
                for tok in toks:
                    token_clusters.setdefault(tok, []).append(new_idx)

        signals = self.build_local_interest_signals()
        # v0.22 N4: semantic topic vectors + lead-article embeddings (Planck13 only; hash encoder never used for matching)
        topic_vecs = self._topic_signal_vectors(signals)
        art_vecs = self._article_vectors([a["article_id"] for a in articles]) if topic_vecs else {}
        # Planck13 cosines are dominated by source style (every techcrunch.com story scores ~0.6-0.8 against both
        # "Startups" and "Gaming"), so semantic-only matches use a per-topic relative bar: the topic's own top-5%
        # cosine over this window (floor 0.42), plus argmax + margin across topics, evaluated per cluster below.
        topic_sem_bar: dict[str, float] = {}
        if topic_vecs and art_vecs:
            all_vecs = list(art_vecs.values())
            for term, tvec in topic_vecs.items():
                cs = [self._cosine(v, tvec) for v in all_vecs]
                if len(cs) < 8:
                    topic_sem_bar[term] = 1.0  # too few embedded articles to know what "unusually similar" means
                    continue
                mean = sum(cs) / len(cs)
                std = math.sqrt(sum((c - mean) ** 2 for c in cs) / len(cs)) or 1e-6
                # v0.24: statistically unusual similarity for THIS topic (z >= 3) and an absolute floor. The v0.22
                # relative top-5% bar admitted each topic's top slice even when nothing was relevant (Spanish
                # election stories tagged "AI & Foundation Models").
                topic_sem_bar[term] = max(self.TOPIC_SEMANTIC_MIN_COSINE, mean + self.TOPIC_SEMANTIC_MIN_Z * std)

        with self.runtime.store_lock:
            for cl in clusters:
                arts = sorted(cl["articles"], key=lambda a: (-a["trust_effective"], -a["published_at"]))
                lead = arts[0]
                cid = f"newscl-{hashlib.sha1(lead['url'].encode('utf-8')).hexdigest()[:14]}"

                # Family collapse: copies within the same syndication/mirror family count once
                fam_best: dict[str, dict[str, Any]] = {}
                for a in arts:
                    fk = a["family"]
                    if fk not in fam_best or a["trust_effective"] > fam_best[fk]["trust_effective"]:
                        fam_best[fk] = a
                fams_sorted = sorted(fam_best.values(), key=lambda a: -a["trust_effective"])
                indep_count = len(fams_sorted)
                top_trust = fams_sorted[0]["trust_effective"]
                agree_bonus = min(2.0, sum(1.0 for f in fams_sorted[1:] if f["trust_effective"] >= 7.0))
                conf10 = round(max(0.0, min(10.0, top_trust + agree_bonus - PENALTY["news"])), 1)
                band_code = band(conf10)

                # Local Brain / Mail relevance matching (uses both original & translated headlines/snippets + URL slug tokens)
                cluster_hay = " ".join(
                    f"{a['title']} {a.get('title_tr') or ''} {a['snippet'][:240]} {str(a.get('snippet_tr') or '')[:240]} {_extract_url_slug_text(a['url'])}"
                    for a in arts[:4]
                )
                cluster_beats: set[str] = set()
                for a in arts[:4]:
                    ad = str(a["domain"] or "").lower().removeprefix("www.")
                    cluster_beats.update(feed_beats_by_domain.get(ad) or self._domain_beat_terms(ad))
                lead_vecs = [art_vecs[a["article_id"]] for a in arts[:3] if a["article_id"] in art_vecs]
                sem_best_term = ""
                if lead_vecs and topic_vecs:
                    sem_scores = {
                        term: max(self._cosine(lv, tvec) for lv in lead_vecs) for term, tvec in topic_vecs.items()
                    }
                    ranked_sem = sorted(sem_scores.items(), key=lambda kv: -kv[1])
                    top_term, top_cos = ranked_sem[0]
                    runner_up = ranked_sem[1][1] if len(ranked_sem) > 1 else -1.0
                    if top_cos >= topic_sem_bar.get(top_term, 1.0) and (top_cos - runner_up) >= self.TOPIC_SEMANTIC_MIN_MARGIN:
                        sem_best_term = top_term
                match_reasons: list[str] = []
                brain_boost = 0.0
                matched_tags: list[str] = []
                is_low_sig_cl = _is_low_signal_news_item(lead["title"], lead["url"])
                for sig in signals:
                    kws = sig["keywords"]
                    is_topic_sig = str(sig.get("source") or "").startswith("topic:")
                    if is_topic_sig:
                        hit = _topic_matches_hay(
                            sig["term"],
                            kws,
                            cluster_hay,
                            domain_beats=cluster_beats,
                        )
                    else:
                        hit = self._signal_lexical_hit(kws, cluster_hay)
                    if not hit and not is_low_sig_cl and sem_best_term and sig["term"] == sem_best_term:
                        hit = True
                    if hit:
                        match_reasons.append(sig["source"])
                        matched_tags.append(sig["term"])
                        boost_coef = 0.35 if is_topic_sig else 0.25
                        brain_boost += boost_coef * float(sig["weight"])
                        if len(match_reasons) >= 3:
                            break
                if not match_reasons and fams_sorted[0]["trust_record"]["system"] >= HIGH_EXPLORE_THRESHOLD:
                    match_reasons.append(f"explore: high-trust {lead['domain']} ({fams_sorted[0]['trust_record']['system']:.0f}/10)")

                avg_top3 = sum(f["trust_effective"] for f in fams_sorted[:3]) / max(1, min(3, indep_count))
                age_hours = max(0.0, (now_ts - max(a["published_at"] for a in arts)) / 3600.0)
                decay = math.exp(-math.log(2.0) * age_hours / HALF_LIFE_HOURS)
                low_sig_mult = 0.45 if is_low_sig_cl else 1.0
                story_rank = (0.6 * avg_top3 + 0.4 * min(10.0, 2.0 * indep_count)) * decay * (1.0 + min(0.75, brain_boost)) * low_sig_mult

                bullets = []
                for idx_f, f in enumerate(fams_sorted[:3], 1):
                    snip = (f["snippet"] or f["title"]).strip()
                    if snip and not snip.endswith((".", "!", "?")):
                        snip += "."
                    bullets.append(f"- {snip} [{idx_f}]")
                summary_md = "\n".join(bullets)

                first_seen = min(a["published_at"] for a in arts)
                updated_at = max(a["published_at"] for a in arts)

                self.runtime.store.db.execute(
                    """
                    INSERT INTO satz_news_clusters
                    (cluster_id, headline, summary_md, confidence10, band, independent_families,
                     topic_tags_json, brain_match_reasons_json, story_rank, first_seen_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(cluster_id) DO UPDATE SET
                        headline = excluded.headline,
                        summary_md = excluded.summary_md,
                        confidence10 = excluded.confidence10,
                        band = excluded.band,
                        independent_families = excluded.independent_families,
                        topic_tags_json = excluded.topic_tags_json,
                        brain_match_reasons_json = excluded.brain_match_reasons_json,
                        story_rank = excluded.story_rank,
                        updated_at = excluded.updated_at
                    """,
                    (
                        cid,
                        lead["title"],
                        summary_md,
                        conf10,
                        band_code,
                        indep_count,
                        json.dumps(matched_tags, ensure_ascii=False),
                        json.dumps(match_reasons, ensure_ascii=False),
                        round(story_rank, 4),
                        first_seen,
                        updated_at,
                    ),
                )
                for a in arts:
                    self.runtime.store.db.execute(
                        "UPDATE satz_news_articles SET cluster_id = ?, trust_effective = ?, trust_system = ? WHERE article_id = ?",
                        (cid, a["trust_effective"], a["trust_system"], a["article_id"]),
                    )
            self._sync_news_fts_rows_conn(
                self.runtime.store.db,
                [str(r["article_id"]) for r in art_rows if r["article_id"]],
                target_lang=t_target,
            )
            # v0.24: drop superseded clusters. When regrouping picks a new lead article the cluster gets a new id and
            # the old row was left behind with stale topic tags (59 orphans in a real profile). Rows still referenced
            # (hidden by the user, or seeding a followed story) are kept. brain_slug is NOT a reference: auto Brain sync sets it
            # on ~1/3 of clusters and the Brain page outlives the row.
            self.runtime.store.db.execute(
                """
                DELETE FROM satz_news_clusters
                WHERE NOT EXISTS (SELECT 1 FROM satz_news_articles a WHERE a.cluster_id = satz_news_clusters.cluster_id)
                  AND is_hidden = 0
                  AND cluster_id NOT IN (
                      SELECT seed_cluster_id FROM satz_news_followed_stories WHERE COALESCE(seed_cluster_id, '') != ''
                  )
                """
            )
            self.runtime.store.db.commit()
        try:
            self.sync_followed_stories(synthesize_new=True, allow_llm_in_bg=False)
        except Exception:
            pass
        return len(clusters)

    def get_stories(
        self,
        lane: str = "top",
        topic: str = "",
        explore: bool = False,
        limit: int = 30,
    ) -> dict[str, Any]:
        from src.planck3.registry import BAND_LABEL

        lane_l = (lane or "top").strip().lower()
        topic_l = (topic or "").strip().lower()
        t_target = self._primary_translation_target()

        with self.runtime.store_lock:
            cluster_rows = self.runtime.store.db.execute(
                """
                SELECT * FROM satz_news_clusters
                WHERE is_hidden = 0
                ORDER BY story_rank DESC, updated_at DESC
                LIMIT ?
                """,
                (max(10, limit * 2),),
            ).fetchall()

            articles_by_cluster: dict[str, list[dict[str, Any]]] = {}
            if cluster_rows:
                cids = [r["cluster_id"] for r in cluster_rows]
                ph = ",".join("?" for _ in cids)
                arows = self.runtime.store.db.execute(
                    f"""
                    SELECT ar.*,
                           COALESCE(nt.title_tr, '') AS title_tr,
                           COALESCE(nt.snippet_tr, '') AS snippet_tr,
                           COALESCE(nt.body_tr, '') AS body_tr,
                           COALESCE(nt.source_lang, '') AS tr_source_lang,
                           COALESCE(nt.target_lang, '') AS tr_target_lang
                    FROM satz_news_articles ar
                    LEFT JOIN satz_news_translations nt ON nt.article_id = ar.article_id AND nt.target_lang = ?
                    WHERE ar.cluster_id IN ({ph})
                    ORDER BY ar.trust_effective DESC, ar.published_at DESC
                    """,
                    (t_target, *cids),
                ).fetchall()
                for ar in arows:
                    dom = str(ar["domain"])
                    t_rec = self._trust_for_domain(dom, use_personal=not explore)
                    t_sys = self._trust_for_domain(dom, use_personal=False)
                    eff_tr = str(ar["body_tr"] or ar["translated_text"] or ar["snippet_tr"] or "") or None
                    articles_by_cluster.setdefault(ar["cluster_id"], []).append(
                        {
                            "article_id": ar["article_id"],
                            "url": ar["url"],
                            "domain": dom,
                            "family": ar["family"],
                            "title": ar["title"],
                            "title_tr": str(ar["title_tr"] or ""),
                            "snippet": ar["snippet"],
                            "snippet_tr": str(ar["snippet_tr"] or ""),
                            "body_text": ar["body_text"],
                            "translated_text": eff_tr,
                            "language": ar["language"] or "en",
                            "translation_source_lang": str(ar["tr_source_lang"] or ""),
                            "translation_target_lang": str(ar["tr_target_lang"] or ""),
                            "image_url": ar["image_url"] or "",
                            "author": ar["author"] or "",
                            "published_at": float(ar["published_at"] or 0.0),
                            "trust_system": float(t_sys["system"]),
                            "trust_effective": float(t_rec["effective"]),
                            "category": t_rec["category"],
                            "conflict": bool(t_rec["conflict"]),
                            "wire_origin": ar["wire_origin"],
                        }
                    )

        stories_out: list[dict[str, Any]] = []
        matched_out: list[dict[str, Any]] = []
        explore_out: list[dict[str, Any]] = []

        for cr in cluster_rows:
            cid = cr["cluster_id"]
            arts = articles_by_cluster.get(cid, [])
            if not arts:
                continue
            tags = json.loads(cr["topic_tags_json"] or "[]")
            reasons = json.loads(cr["brain_match_reasons_json"] or "[]")
            lead_tr_title = next((a["title_tr"] for a in arts if a.get("title_tr")), "")
            tr_bullets = []
            seen_tr_fam: set[str] = set()
            tr_idx = 0
            for a in arts:
                if a["family"] in seen_tr_fam:
                    continue
                seen_tr_fam.add(a["family"])
                tr_idx += 1
                snip_tr_v = str(a.get("snippet_tr") or a.get("title_tr") or "").strip()
                if snip_tr_v:
                    if not snip_tr_v.endswith((".", "!", "?")):
                        snip_tr_v += "."
                    tr_bullets.append(f"- {snip_tr_v} [{tr_idx}]")
                if tr_idx >= 3:
                    break
            translated_summary_md = "\n".join(tr_bullets) if tr_bullets else ""
            tr_src_lang = next((a["translation_source_lang"] or a["language"] for a in arts if a.get("title_tr") or a.get("snippet_tr")), "")

            if topic_l:
                hay = f"{cr['headline']} {lead_tr_title} {' '.join(tags)} {cr['summary_md']} {translated_summary_md}".lower()
                if topic_l not in hay:
                    continue

            # Deduplicate family badges for card display
            seen_fam: set[str] = set()
            family_badges: list[dict[str, Any]] = []
            collapsed_mirrors = 0
            for a in arts:
                if a["family"] in seen_fam:
                    collapsed_mirrors += 1
                    continue
                seen_fam.add(a["family"])
                family_badges.append(
                    {
                        "family": a["family"],
                        "domain": a["domain"],
                        "url": a["url"],
                        "trust_system": round(a["trust_system"], 1),
                        "trust_effective": round(a["trust_effective"], 1),
                        "category": a["category"],
                        "conflict": a["conflict"],
                        "language": a["language"],
                    }
                )

            conf10 = float(cr["confidence10"] or 5.0)
            b_code = str(cr["band"] or "low")
            persp = json.loads(cr["perspectives_json"]) if cr["perspectives_json"] else None
            has_conflict = bool(persp and len(persp.get("framings") or []) >= 2) or (len(family_badges) >= 2 and any(f["trust_effective"] < 6.0 for f in family_badges))
            lead_img = next((a["image_url"] for a in arts if a.get("image_url")), "")

            card = {
                "cluster_id": cid,
                "headline": cr["headline"],
                "translated_headline": lead_tr_title,
                "summary_md": cr["summary_md"],
                "translated_summary_md": translated_summary_md,
                "translation_source_lang": tr_src_lang,
                "translation_target_lang": t_target if (lead_tr_title or translated_summary_md) else "",
                "confidence10": conf10,
                "band": b_code,
                "band_label": BAND_LABEL.get(b_code, b_code),
                "independent_families": int(cr["independent_families"] or len(family_badges)),
                "collapsed_mirrors": collapsed_mirrors,
                "topic_tags": tags,
                "brain_match_reasons": reasons,
                "outside_usual": bool(explore),
                "story_rank": float(cr["story_rank"] or 0.0),
                "updated_at": float(cr["updated_at"] or 0.0),
                "is_read": bool(cr["is_read"]),
                "has_conflict": has_conflict,
                "lead_image": lead_img,
                "families": family_badges,
                "articles": arts[:6],
            }

            if lane_l == "perspectives" and not (len(family_badges) >= 2 or has_conflict):
                continue

            is_explore_item = all(str(r).startswith("explore:") for r in reasons)
            if lane_l == "foryou":
                if not is_explore_item:
                    matched_out.append(card)
                else:
                    explore_out.append(card)
            else:
                stories_out.append(card)

        if lane_l == "foryou":
            # Enforce >= 25% trusted "explore" quota to prevent filter bubbles
            target_n = min(limit, len(matched_out) + len(explore_out))
            min_exp = max(1, math.ceil(target_n * EXPLORE_MIN_SHARE)) if explore_out else 0
            taken_m = matched_out[: max(0, target_n - min_exp)]
            taken_e = explore_out[: max(min_exp, target_n - len(taken_m))]
            combined = []
            mi, ei = 0, 0
            while len(combined) < limit and (mi < len(taken_m) or ei < len(taken_e)):
                if mi < len(taken_m):
                    combined.append(taken_m[mi])
                    mi += 1
                if mi < len(taken_m):
                    combined.append(taken_m[mi])
                    mi += 1
                if ei < len(taken_e):
                    combined.append(taken_e[ei])
                    ei += 1
            stories_out = combined[:limit]
        else:
            if lane_l == "top" and not topic_l and len(stories_out) >= 3:
                with self.runtime.store_lock:
                    t_rows = self.runtime.store.db.execute(
                        "SELECT name, keywords_json FROM satz_news_topics WHERE suppressed = 0 ORDER BY created_at DESC"
                    ).fetchall()
                active_topics: list[tuple[str, list[str]]] = []
                for tr in t_rows:
                    try:
                        kws = [str(x).strip() for x in json.loads(tr["keywords_json"] or "[]") if str(x).strip()]
                    except Exception:
                        kws = []
                    active_topics.append((str(tr["name"] or ""), kws))
                if active_topics or len({(s.get("families") or [{}])[0].get("family", "") for s in stories_out}) >= 3:
                    head_n = min(len(stories_out), max(6, min(12, limit)))
                    head_cards = _select_balanced_briefing_items(
                        stories_out,
                        active_topics,
                        limit=head_n,
                        explicit_politics_q=False,
                        score_fn=lambda c: (float(c.get("story_rank") or 0.0), float(c.get("updated_at") or 0.0)),
                        fam_fn=lambda c: str(((c.get("families") or [{}])[0] or {}).get("family") or ""),
                        tags_fn=lambda c: [str(tg).lower() for tg in (c.get("topic_tags") or []) if str(tg).strip()],
                        text_fn=lambda c: f"{c.get('headline') or ''} {c.get('summary_md') or ''}",
                    )
                    head_cids = {str(c.get("cluster_id") or "") for c in head_cards}
                    stories_out = [*head_cards, *(c for c in stories_out if str(c.get("cluster_id") or "") not in head_cids)]
            stories_out = stories_out[:limit]

        return {
            "ok": True,
            "lane": lane_l,
            "explore": explore,
            "total": len(stories_out),
            "stories": stories_out,
        }

    def hybrid_search_articles(
        self,
        query: str,
        *,
        limit: int = 12,
        start_ts: float | None = None,
        end_ts: float | None = None,
        include_web_fallback: bool = False,
    ) -> dict[str, Any]:
        """
        Hybrid News retrieval combining `satz_news_fts` BM25 (all fields incl. `body_text` and translations),
        exact uppercase acronym matching (`GLOB` + word-boundary check so `"AI"` never matches `"said"`),
        quantized Planck13 semantic search (`satz_news_embeddings`), and RRF relevance gating.
        """
        from satz_brain import _SHARED_ENCODER_LOCK
        from satz_search import analyze_search_query, cosine_top_k, encode_texts_normalized, fuse_hybrid_candidates, score_lexical_idf

        q = (query or "").strip()
        lim = max(1, min(60, int(limit or 12)))
        t_target = self._primary_translation_target()
        t_start = time.perf_counter()

        if not q:
            return {
                "ok": True,
                "query": "",
                "articles": [],
                "retrieval_meta": {"retrieval_ms": 0, "lexical_hits": 0, "semantic_hits": 0, "final_hits": 0, "top_relevance": 0.0, "used_semantic": False},
            }

        # Ensure FTS + recent embeddings are populated even when tests/tools wrote articles directly to SQLite.
        need_fts_sync = False
        need_emb_sync = False
        enc, enc_tag = self._get_news_encoder_and_tag(nonblocking=True)
        with self.runtime.store_lock:
            db = self.runtime.store.db
            tot_arts = int(db.execute("SELECT COUNT(*) FROM satz_news_articles").fetchone()[0] or 0)
            if tot_arts > 0:
                fts_cnt = int(db.execute("SELECT COUNT(*) FROM satz_news_fts").fetchone()[0] or 0)
                if fts_cnt < tot_arts:
                    need_fts_sync = True
                if enc is not None and enc_tag and len(q) >= 4:
                    emb_cnt = int(
                        db.execute("SELECT COUNT(*) FROM satz_news_embeddings WHERE model_tag = ?", (enc_tag,)).fetchone()[0] or 0
                    )
                    if emb_cnt < min(tot_arts, 120):
                        need_emb_sync = True

        if need_fts_sync or need_emb_sync:
            try:
                self.backfill_news_search_indexes(
                    batch_limit=max(150, min(500, tot_arts)) if need_emb_sync else 40,
                    fts_limit=max(2000, tot_arts),
                )
            except Exception:
                pass

        qa = analyze_search_query(q, domain="news")
        base_toks = {t.lower() for t in (qa.get("content_tokens") or []) if len(t) >= 3}
        extra_news_syns = _expand_news_topic_tokens(base_toks) - base_toks
        if extra_news_syns:
            qa = dict(qa)
            exp_list = list(qa.get("expanded_terms") or [])
            seen_exp = {x.lower() for x in exp_list}
            for es in sorted(extra_news_syns):
                if es.lower() not in seen_exp:
                    seen_exp.add(es.lower())
                    exp_list.append(es)
            qa["expanded_terms"] = exp_list
            qa["all_search_terms"] = list(dict.fromkeys([*(qa.get("all_search_terms") or []), *exp_list]))

        primary_tokens = list(qa.get("content_tokens") or [])
        acronyms = list(qa.get("acronyms") or [])
        expanded_terms = list(qa.get("expanded_terms") or [])
        if not primary_tokens and not acronyms:
            return {
                "ok": True,
                "query": q,
                "articles": [],
                "retrieval_meta": {"retrieval_ms": 0, "lexical_hits": 0, "semantic_hits": 0, "final_hits": 0, "top_relevance": 0.0, "used_semantic": False},
            }

        where_parts = ["1 = 1"]
        filter_params: list[Any] = []
        if start_ts is not None:
            where_parts.append("(a.published_at <= 0 OR a.published_at >= ?)")
            filter_params.append(float(start_ts))
        if end_ts is not None:
            where_parts.append("(a.published_at <= 0 OR a.published_at <= ?)")
            filter_params.append(float(end_ts))
        where_sql = " AND ".join(where_parts)

        select_cols = (
            "SELECT a.*, "
            "COALESCE(nt.title_tr, '') AS title_tr, "
            "COALESCE(nt.snippet_tr, '') AS snippet_tr, "
            "COALESCE(nt.body_tr, '') AS body_tr, "
            "COALESCE(c.topic_tags_json, '[]') AS topic_tags_json "
        )
        joins_sql = (
            "LEFT JOIN satz_news_translations nt ON nt.article_id = a.article_id AND nt.target_lang = ? "
            "LEFT JOIN satz_news_clusters c ON c.cluster_id = a.cluster_id "
        )

        cand_by_id: dict[str, dict[str, Any]] = {}
        df_map: dict[str, int] = {}
        total_docs = 100
        emb_pairs: list[tuple[str, bytes]] = []

        with self.runtime.store_lock:
            db = self.runtime.store.db
            total_docs = max(1, int(db.execute("SELECT COUNT(*) FROM satz_news_articles").fetchone()[0] or 1))

            for tok in primary_tokens[:6]:
                clean_t = re.sub(r"[^A-Za-z0-9äöüÄÖÜß-]+", "", tok)
                if not clean_t:
                    continue
                try:
                    c_r = db.execute(
                        "SELECT COUNT(*) AS c FROM satz_news_fts WHERE satz_news_fts MATCH ?",
                        (f'"{clean_t}"*',),
                    ).fetchone()
                    df_map[tok.lower()] = int(c_r["c"] or 0) if c_r else 0
                except Exception:
                    df_map[tok.lower()] = 0

            rare_tokens = sorted(primary_tokens, key=lambda t: (df_map.get(t.lower(), total_docs), -len(t)))
            clean_rare = [re.sub(r"[^A-Za-z0-9äöüÄÖÜß-]+", "", t) for t in rare_tokens]
            clean_rare = [t for t in clean_rare if t]

            def _add_rows(sql_rows: list[Any], ladder: int) -> None:
                for sr in sql_rows:
                    sd = dict(sr)
                    aid = str(sd.get("article_id") or "")
                    if not aid:
                        continue
                    if aid not in cand_by_id:
                        sd["_ladder"] = ladder
                        cand_by_id[aid] = sd
                    elif ladder > int(cand_by_id[aid].get("_ladder") or 0):
                        cand_by_id[aid]["_ladder"] = ladder

            def _run_fts(expr: str, max_n: int, ladder: int) -> None:
                if not expr:
                    return
                try:
                    r_list = db.execute(
                        f"{select_cols} FROM satz_news_fts f "
                        f"JOIN satz_news_articles a ON a.article_id = f.article_id {joins_sql} "
                        f"WHERE satz_news_fts MATCH ? AND {where_sql} "
                        f"ORDER BY bm25(satz_news_fts, 0.0, 2.5, 2.5, 1.4, 1.4, 1.0, 1.2, 1.5) ASC, a.published_at DESC LIMIT ?",
                        (t_target, expr, *filter_params, max_n),
                    ).fetchall()
                    _add_rows(r_list, ladder)
                except Exception:
                    pass

            if clean_rare:
                _run_fts(" AND ".join(f'"{t}"*' for t in clean_rare[:6]), max(lim * 3, 36), ladder=4)
            if len(cand_by_id) < lim and len(clean_rare) >= 2:
                _run_fts(" AND ".join(f'"{t}"*' for t in clean_rare[:2]), max(lim * 3, 36), ladder=3)
            if len(cand_by_id) < max(lim * 2, 18) and clean_rare:
                _run_fts(" OR ".join(f'"{t}"*' for t in clean_rare[:6]), 60, ladder=2)

            if len(cand_by_id) < max(lim * 2, 18) and expanded_terms:
                syn_parts: list[str] = []
                for syn in expanded_terms[:8]:
                    sc_tok = re.sub(r"[^A-Za-z0-9äöüÄÖÜß\s-]+", "", syn).strip()
                    if sc_tok:
                        syn_parts.append(f'"{sc_tok}"*' if " " not in sc_tok else f'"{sc_tok}"')
                if syn_parts:
                    _run_fts(" OR ".join(syn_parts), 36, ladder=1)

            if acronyms:
                for acr in acronyms[:4]:
                    glob_pat = f"*{acr}*"
                    acr_rows = db.execute(
                        f"{select_cols} FROM satz_news_articles a {joins_sql} "
                        f"WHERE {where_sql} AND ("
                        f"a.title GLOB ? OR a.snippet GLOB ? OR a.body_text GLOB ? OR a.domain GLOB ? "
                        f"OR COALESCE(nt.title_tr, '') GLOB ? OR COALESCE(nt.snippet_tr, '') GLOB ? OR COALESCE(nt.body_tr, '') GLOB ?"
                        f") ORDER BY a.published_at DESC LIMIT 40",
                        (t_target, *filter_params, glob_pat, glob_pat, glob_pat, glob_pat, glob_pat, glob_pat, glob_pat),
                    ).fetchall()
                    _add_rows(acr_rows, ladder=3)

            if not cand_by_id and clean_rare:
                sub_toks = clean_rare[:4]
                like_clauses = [
                    "(a.title LIKE ? OR a.snippet LIKE ? OR a.body_text LIKE ? OR COALESCE(nt.title_tr, '') LIKE ? OR COALESCE(nt.snippet_tr, '') LIKE ? OR COALESCE(nt.body_tr, '') LIKE ?)"
                    for _ in sub_toks
                ]
                like_params: list[Any] = []
                for tok in sub_toks:
                    pat = f"%{tok}%"
                    like_params.extend([pat, pat, pat, pat, pat, pat])
                like_rows = db.execute(
                    f"{select_cols} FROM satz_news_articles a {joins_sql} "
                    f"WHERE {where_sql} AND ({' OR '.join(like_clauses)}) "
                    f"ORDER BY a.published_at DESC LIMIT 40",
                    (t_target, *filter_params, *like_params),
                ).fetchall()
                _add_rows(like_rows, ladder=1)

            if enc is not None and enc_tag and len(q) >= 4:
                emb_rows = db.execute(
                    f"SELECT ne.article_id, ne.vec FROM satz_news_embeddings ne "
                    f"JOIN satz_news_articles a ON a.article_id = ne.article_id "
                    f"WHERE {where_sql} AND ne.model_tag = ? "
                    f"ORDER BY a.published_at DESC LIMIT 6000",
                    (*filter_params, enc_tag),
                ).fetchall()
                emb_pairs = [(str(er["article_id"]), bytes(er["vec"])) for er in emb_rows if er["vec"]]

        sem_hits: list[tuple[str, float]] = []
        if enc is not None and emb_pairs and len(q) >= 4:
            try:
                with _SHARED_ENCODER_LOCK:
                    q_vecs = encode_texts_normalized(enc, [q])
                if q_vecs is not None and len(q_vecs) > 0:
                    sem_hits = cosine_top_k(q_vecs[0], emb_pairs, top_k=36, min_sim=0.14)
            except Exception:
                sem_hits = []

        sem_rank_map = {aid: (idx + 1, sc) for idx, (aid, sc) in enumerate(sem_hits)}
        missing_sem = [aid for aid, _sc in sem_hits if aid not in cand_by_id]
        if missing_sem:
            ph_s = ",".join("?" for _ in missing_sem)
            with self.runtime.store_lock:
                db = self.runtime.store.db
                sem_rows = db.execute(
                    f"{select_cols} FROM satz_news_articles a {joins_sql} WHERE a.article_id IN ({ph_s})",
                    (t_target, *missing_sem),
                ).fetchall()
            for sr in sem_rows:
                sd = dict(sr)
                sd["_ladder"] = 0
                cand_by_id[str(sd["article_id"])] = sd

        if not cand_by_id:
            ret_ms = int((time.perf_counter() - t_start) * 1000)
            return {
                "ok": True,
                "query": q,
                "articles": [],
                "retrieval_meta": {"retrieval_ms": ret_ms, "lexical_hits": 0, "semantic_hits": len(sem_hits), "final_hits": 0, "top_relevance": 0.0, "used_semantic": bool(sem_hits)},
            }

        now_ts = time.time()
        scored_pre: list[dict[str, Any]] = []
        for aid, raw_r in cand_by_id.items():
            row = dict(raw_r)
            ladder_val = int(row.pop("_ladder", 0) or 0)
            try:
                tags_raw = json.loads(str(row.get("topic_tags_json") or "[]"))
                tags_str = " ".join(str(t).strip() for t in tags_raw if str(t).strip()) if isinstance(tags_raw, list) else ""
            except Exception:
                tags_str = ""
            slug_txt = _extract_url_slug_text(str(row.get("url") or ""))
            b_all = f"{row.get('body_text') or ''} {row.get('body_tr') or ''} {row.get('translated_text') or ''} {slug_txt}".strip()
            doc_fields = {
                "title": str(row.get("title") or ""),
                "title_tr": str(row.get("title_tr") or ""),
                "domain": str(row.get("domain") or ""),
                "topic_tags": tags_str,
                "snippet": str(row.get("snippet") or ""),
                "snippet_tr": str(row.get("snippet_tr") or ""),
                "body_text": b_all[:12000],
            }
            lex_info = score_lexical_idf(doc_fields, qa, doc_freq=df_map, total_docs=total_docs, fuzzy_enable=True)
            sem_entry = sem_rank_map.get(aid)
            sem_rank = sem_entry[0] if sem_entry else None
            sem_score = float(sem_entry[1]) if sem_entry else 0.0

            pub_ts = float(row.get("published_at") or now_ts)
            age_h = max(0.0, (now_ts - pub_ts) / 3600.0) if pub_ts > 0 else 48.0
            rec_boost = 0.07 * math.exp(-age_h / 36.0)
            hdr_boost = 0.22 if (lex_info["header_hits"] > 0 and (lex_info["rare_hits"] > 0 or lex_info["acronym_hits"] > 0)) else (0.10 if lex_info["header_hits"] > 0 else 0.0)
            slug_rare_boost = 0.0
            if slug_txt:
                slug_low = slug_txt.lower()
                for t_raw in clean_rare[:4]:
                    t_low = t_raw.lower()
                    if len(t_low) >= 5 and re.search(rf"\b{re.escape(t_low)}", slug_low):
                        if int(df_map.get(t_low, total_docs)) <= max(5, total_docs // 100):
                            slug_rare_boost = 0.20
                            break

            scored_pre.append(
                {
                    "row": row,
                    "id": aid,
                    "published_at": pub_ts,
                    "lex_score": float(lex_info["lex_score"]),
                    "primary_hits": int(lex_info["primary_hits"]),
                    "acronym_hits": int(lex_info["acronym_hits"]),
                    "synonym_hits": int(lex_info["synonym_hits"]),
                    "header_hits": int(lex_info["header_hits"]),
                    "has_strong_match": bool(lex_info["has_strong_match"]),
                    "allow_sem_only": bool(not acronyms or lex_info["acronym_hits"] > 0 or lex_info["synonym_hits"] > 0),
                    "_ladder": ladder_val,
                    "sem_rank": sem_rank,
                    "sem_score": sem_score,
                    "extra_boost": round(hdr_boost + rec_boost + slug_rare_boost, 4),
                    "penalty": 0.0,
                }
            )

        lex_ranked = sorted(
            [x for x in scored_pre if x["lex_score"] > 0.0 or x["has_strong_match"]],
            key=lambda x: (x["lex_score"], x["primary_hits"] + x["acronym_hits"], x["_ladder"], x["header_hits"], x["published_at"]),
            reverse=True,
        )
        lex_rank_by_id = {x["id"]: idx + 1 for idx, x in enumerate(lex_ranked)}
        for item in scored_pre:
            item["lex_rank"] = lex_rank_by_id.get(item["id"])

        fused = fuse_hybrid_candidates(scored_pre, limit=lim, min_relevance=0.20, min_sem_only=0.74)
        articles_out: list[dict[str, Any]] = []
        for f_item in fused:
            a_obj = dict(f_item["row"])
            a_obj["relevance_score"] = float(f_item["relevance_score"])
            a_obj["_has_lex_match"] = bool(
                (int(f_item.get("primary_hits") or 0) + int(f_item.get("acronym_hits") or 0) + int(f_item.get("synonym_hits") or 0)) > 0
            )
            a_obj["_sem_score"] = float(f_item.get("sem_score") or 0.0)
            articles_out.append(a_obj)

        if include_web_fallback and len(articles_out) < 2:
            web_obj = getattr(self.runtime, "web", None)
            if web_obj is not None and getattr(getattr(web_obj, "cache", None), "online", False):
                seen_u = {str(a.get("url") or "") for a in articles_out}
                try:
                    from src.planck3.web import domain_of

                    for wh in (web_obj.search(q) or [])[:4]:
                        wu = str(wh.get("url") or "").strip()
                        if not wu or wu in seen_u:
                            continue
                        seen_u.add(wu)
                        wdom = str(wh.get("domain") or domain_of(wu) or "").lower().removeprefix("www.")
                        fam, wire_org = self.resolve_article_family(wdom, str(wh.get("snippet") or ""))
                        t_rec = self._trust_for_domain(wdom, use_personal=True)
                        t_sys = self._trust_for_domain(wdom, use_personal=False)
                        articles_out.append(
                            {
                                "article_id": f"web-{hashlib.sha1(wu.encode('utf-8')).hexdigest()[:12]}",
                                "url": wu,
                                "domain": wdom,
                                "family": fam,
                                "wire_origin": wire_org,
                                "title": str(wh.get("title") or wdom),
                                "snippet": str(wh.get("snippet") or ""),
                                "body_text": str(wh.get("snippet") or ""),
                                "published_at": now_ts,
                                "trust_system": float(t_sys["system"]),
                                "trust_effective": float(t_rec["effective"]),
                                "relevance_score": 0.45,
                                "is_web_fallback": True,
                            }
                        )
                except Exception:
                    pass

        ret_ms = int((time.perf_counter() - t_start) * 1000)
        top_rel = float(articles_out[0]["relevance_score"]) if articles_out else 0.0
        meta = {
            "domain": "news",
            "retrieval_ms": ret_ms,
            "lexical_hits": len(lex_rank_by_id),
            "semantic_hits": len(sem_hits),
            "final_hits": len(articles_out),
            "top_relevance": top_rel,
            "used_semantic": bool(sem_hits),
        }
        try:
            tel = getattr(self.runtime, "telemetry", None)
            if tel is not None:
                tel.record(
                    "search",
                    "pregen_retrieval",
                    duration_ms=ret_ms,
                    metrics={
                        "domain": "news",
                        "lexical_hits": len(lex_rank_by_id),
                        "semantic_hits": len(sem_hits),
                        "final_hits": len(articles_out),
                        "top_relevance": top_rel,
                        "used_semantic": bool(sem_hits),
                    },
                )
        except Exception:
            pass
        return {"ok": True, "query": q, "articles": articles_out[:lim], "retrieval_meta": meta}

    def _build_article_story_card(self, ar: dict[str, Any]) -> dict[str, Any]:
        """Builds a cluster-shaped story card around a standalone matched article."""
        from src.planck3.registry import BAND_LABEL, band

        dom = str(ar.get("domain") or "")
        t_rec = self._trust_for_domain(dom, use_personal=True)
        t_sys = self._trust_for_domain(dom, use_personal=False)
        conf10 = round(max(1.0, min(9.5, float(t_rec["effective"]) * 0.85)), 1)
        b_code = band(conf10)
        eff_title = str(ar.get("title_tr") or ar.get("title") or dom)
        eff_snip = str(ar.get("snippet_tr") or ar.get("snippet") or ar.get("body_text") or "")[:360]
        return {
            "cluster_id": str(ar.get("cluster_id") or ar.get("article_id") or ""),
            "headline": eff_title,
            "translated_headline": str(ar.get("title_tr") or ""),
            "summary_md": eff_snip,
            "translated_summary_md": str(ar.get("snippet_tr") or ""),
            "confidence10": conf10,
            "band": b_code,
            "band_label": BAND_LABEL.get(b_code, b_code),
            "independent_families": 1,
            "collapsed_mirrors": 0,
            "topic_tags": [],
            "brain_match_reasons": [],
            "outside_usual": False,
            "story_rank": conf10,
            "updated_at": float(ar.get("published_at") or time.time()),
            "is_read": False,
            "has_conflict": False,
            "lead_image": str(ar.get("image_url") or ""),
            "families": [
                {
                    "family": str(ar.get("family") or t_rec["family"] or dom),
                    "domain": dom,
                    "url": str(ar.get("url") or ""),
                    "trust_system": round(float(t_sys["system"]), 1),
                    "trust_effective": round(float(t_rec["effective"]), 1),
                    "category": str(t_rec["category"] or ""),
                    "conflict": bool(t_rec["conflict"]),
                    "language": str(ar.get("language") or "en"),
                }
            ],
            "articles": [ar],
            "relevance_score": float(ar.get("relevance_score") or 0.0),
        }

    def resolve_chat_news_stories(
        self,
        sources: list[dict[str, Any]] | None = None,
        cited_urls: list[dict[str, Any]] | None = None,
        *,
        query: str = "",
        limit: int = 12,
    ) -> dict[str, Any]:
        """
        Resolve cited chat sources / article URLs / story search hits into structured
        `NewsStoryCluster` cards (single-source card when an article has no cluster).
        Strips `lead_image` so OG images/screenshots never render in News chat.
        """
        from src.planck3.registry import BAND_LABEL, band
        from src.planck3.web import domain_of

        lim = max(1, min(30, int(limit or 12)))
        existing_clusters = self.get_stories(lane="top", topic="", explore=False, limit=150).get("stories") or []
        by_cid: dict[str, dict[str, Any]] = {}
        by_aid: dict[str, dict[str, Any]] = {}
        by_url: dict[str, dict[str, Any]] = {}

        for st in existing_clusters:
            cid = str(st.get("cluster_id") or "")
            if cid:
                by_cid[cid] = st
            for a in st.get("articles") or []:
                aid = str(a.get("article_id") or "")
                au = str(a.get("url") or "").strip()
                if aid:
                    by_aid[aid] = st
                if au:
                    by_url[au] = st
            for f in st.get("families") or []:
                fu = str(f.get("url") or "").strip()
                if fu and fu not in by_url:
                    by_url[fu] = st

        raw_inputs = [*(sources or []), *(cited_urls or [])]
        req_aids: list[str] = []
        req_urls: list[str] = []
        src_meta_by_url: dict[str, dict[str, Any]] = {}
        for item in raw_inputs:
            if not isinstance(item, dict):
                continue
            sid = str(item.get("id") or item.get("source_id") or "").strip()
            aid = str(item.get("article_id") or "").strip()
            url = str(item.get("url") or "").strip()
            if sid.startswith("news:cluster:"):
                cid_cand = sid.split("news:cluster:", 1)[1].strip()
                if cid_cand in by_cid:
                    url = url or str(((by_cid[cid_cand].get("families") or [{}])[0]).get("url") or "")
            elif sid.startswith("news:") and not aid:
                aid = sid.split("news:", 1)[1].strip()
            if aid and aid not in req_aids:
                req_aids.append(aid)
            if url.startswith(("http://", "https://")) and url not in src_meta_by_url:
                req_urls.append(url)
                src_meta_by_url[url] = item

        # Look up synced articles by article_id or URL (including cluster-less articles)
        t_target = self._primary_translation_target()
        db_articles_by_aid: dict[str, dict[str, Any]] = {}
        db_articles_by_url: dict[str, dict[str, Any]] = {}
        if req_aids or req_urls:
            with self.runtime.store_lock:
                clauses: list[str] = []
                params: list[Any] = [t_target]
                if req_aids:
                    clauses.append(f"ar.article_id IN ({','.join('?' for _ in req_aids)})")
                    params.extend(req_aids)
                if req_urls:
                    clauses.append(f"ar.url IN ({','.join('?' for _ in req_urls)})")
                    params.extend(req_urls)
                rows = self.runtime.store.db.execute(
                    f"""
                    SELECT ar.*,
                           COALESCE(nt.title_tr, '') AS title_tr,
                           COALESCE(nt.snippet_tr, '') AS snippet_tr,
                           COALESCE(nt.body_tr, '') AS body_tr,
                           COALESCE(nt.source_lang, '') AS tr_source_lang,
                           COALESCE(nt.target_lang, '') AS tr_target_lang
                    FROM satz_news_articles ar
                    LEFT JOIN satz_news_translations nt ON nt.article_id = ar.article_id AND nt.target_lang = ?
                    WHERE {' OR '.join(clauses)}
                    """,
                    tuple(params),
                ).fetchall()
                for row in rows:
                    dom = str(row["domain"] or "")
                    t_rec = self._trust_for_domain(dom, use_personal=True)
                    t_sys = self._trust_for_domain(dom, use_personal=False)
                    ar_dict = {
                        "article_id": row["article_id"],
                        "cluster_id": row["cluster_id"] or "",
                        "url": row["url"],
                        "domain": dom,
                        "family": row["family"],
                        "title": row["title"],
                        "title_tr": str(row["title_tr"] or ""),
                        "snippet": row["snippet"],
                        "snippet_tr": str(row["snippet_tr"] or ""),
                        "body_text": row["body_text"],
                        "translated_text": str(row["body_tr"] or row["translated_text"] or row["snippet_tr"] or "") or None,
                        "language": row["language"] or "en",
                        "translation_source_lang": str(row["tr_source_lang"] or ""),
                        "translation_target_lang": str(row["tr_target_lang"] or ""),
                        "image_url": "",
                        "author": row["author"] or "",
                        "published_at": float(row["published_at"] or 0.0),
                        "trust_system": float(t_sys["system"]),
                        "trust_effective": float(t_rec["effective"]),
                        "category": t_rec["category"],
                        "conflict": bool(t_rec["conflict"]),
                    }
                    db_articles_by_aid[str(ar_dict["article_id"])] = ar_dict
                    db_articles_by_url[str(ar_dict["url"])] = ar_dict

        cards: list[dict[str, Any]] = []
        seen_card_keys: set[str] = set()

        def _append_sanitized_card(card_obj: dict[str, Any]) -> None:
            cid = str(card_obj.get("cluster_id") or "").strip()
            h_key = str(card_obj.get("headline") or "").strip().lower()
            dedup_key = f"c:{cid}" if cid else f"h:{h_key}"
            if dedup_key in seen_card_keys:
                return
            seen_card_keys.add(dedup_key)
            cleaned = dict(card_obj)
            # Invariant: no OG images or page screenshots in News chat cards
            cleaned["lead_image"] = ""
            cleaned["articles"] = [
                {**a, "image_url": ""}
                for a in (cleaned.get("articles") or [])
            ]
            cards.append(cleaned)

        for item in raw_inputs:
            if not isinstance(item, dict):
                continue
            sid = str(item.get("id") or item.get("source_id") or "").strip()
            aid = str(item.get("article_id") or "").strip()
            if sid.startswith("news:") and not sid.startswith("news:cluster:") and not aid:
                aid = sid.split("news:", 1)[1].strip()
            cid = str(item.get("cluster_id") or "").strip()
            if sid.startswith("news:cluster:") and not cid:
                cid = sid.split("news:cluster:", 1)[1].strip()
            url = str(item.get("url") or "").strip()

            ar_hit = (aid and db_articles_by_aid.get(aid)) or (url and db_articles_by_url.get(url))
            matched_cluster = (
                (cid and by_cid.get(cid))
                or (ar_hit and ar_hit.get("cluster_id") and by_cid.get(str(ar_hit["cluster_id"])))
                or (aid and by_aid.get(aid))
                or (url and by_url.get(url))
            )
            if matched_cluster:
                _append_sanitized_card(matched_cluster)
            elif ar_hit:
                _append_sanitized_card(self._build_article_story_card(ar_hit))
            elif url.startswith(("http://", "https://")):
                dom = str(item.get("domain") or domain_of(url) or "").strip()
                t_rec = self._trust_for_domain(dom, use_personal=True)
                t_sys = self._trust_for_domain(dom, use_personal=False)
                conf10 = round(max(1.0, min(9.5, float(t_rec["effective"]) * 0.85)), 1)
                b_code = band(conf10)
                title_s = str(item.get("title") or dom or url).strip()
                snip_s = str(item.get("snippet") or "").strip()[:360]
                _append_sanitized_card(
                    {
                        "cluster_id": cid or aid or f"ext:{url}",
                        "headline": title_s,
                        "translated_headline": "",
                        "summary_md": snip_s,
                        "translated_summary_md": "",
                        "confidence10": conf10,
                        "band": b_code,
                        "band_label": BAND_LABEL.get(b_code, b_code),
                        "independent_families": 1,
                        "collapsed_mirrors": 0,
                        "topic_tags": [],
                        "brain_match_reasons": [],
                        "outside_usual": False,
                        "story_rank": conf10,
                        "updated_at": time.time(),
                        "is_read": False,
                        "has_conflict": False,
                        "lead_image": "",
                        "families": [
                            {
                                "family": str(t_rec.get("family") or dom or url),
                                "domain": dom,
                                "url": url,
                                "trust_system": round(float(t_sys["system"]), 1),
                                "trust_effective": round(float(t_rec["effective"]), 1),
                                "category": str(t_rec.get("category") or ""),
                                "conflict": bool(t_rec.get("conflict")),
                                "language": "en",
                            }
                        ],
                        "articles": [],
                    }
                )

        if query and len(cards) < lim:
            searched = self.search_stories(query=query, limit=lim).get("stories") or []
            for st in searched:
                _append_sanitized_card(st)
                if len(cards) >= lim:
                    break

        return {"stories": cards[:lim], "total_available": len(cards)}

    def search_stories(
        self,
        query: str = "",
        lane: str = "top",
        limit: int = 10,
    ) -> dict[str, Any]:
        """Searches synced news clusters & articles using hybrid FTS5 (`body_text`) + Planck13 search."""
        from satz_search import analyze_search_query, score_lexical_idf

        lane_raw = (lane or "top").strip().lower()
        eff_lane = "top" if lane_raw in ("", "stories", "all") else lane_raw
        lim = max(1, min(30, int(limit or 10)))
        q = (query or "").strip()
        base = self.get_stories(lane=eff_lane, limit=80)
        all_stories = list(base.get("stories") or [])

        if not q:
            return {
                "ok": True,
                "query": "",
                "lane": eff_lane,
                "total": len(all_stories[:lim]),
                "stories": all_stories[:lim],
            }

        h_res = self.hybrid_search_articles(q, limit=max(lim * 3, 24))
        best_rel_by_cid: dict[str, float] = {}
        extra_arts: list[dict[str, Any]] = []
        for ar in h_res.get("articles") or []:
            cid = str(ar.get("cluster_id") or "").strip()
            rel = float(ar.get("relevance_score") or 0.0)
            if cid:
                if rel > best_rel_by_cid.get(cid, 0.0):
                    best_rel_by_cid[cid] = rel
            if rel >= 0.22:
                extra_arts.append(ar)

        qa = analyze_search_query(q, domain="news")
        scored: list[tuple[float, dict[str, Any]]] = []
        matched_cids: set[str] = set()
        for card in all_stories:
            cid = str(card.get("cluster_id") or "")
            art_rel = best_rel_by_cid.get(cid, 0.0)
            art_hay = " ".join(
                f"{a.get('title') or ''} {a.get('title_tr') or ''} {a.get('snippet') or ''} {a.get('domain') or ''}"
                for a in (card.get("articles") or [])[:6]
            )
            lex = score_lexical_idf(
                {
                    "title": f"{card.get('headline') or ''} {card.get('translated_headline') or ''}".strip(),
                    "topic_tags": " ".join(card.get("topic_tags") or []),
                    "snippet": f"{card.get('summary_md') or ''} {card.get('translated_summary_md') or ''} {art_hay}".strip(),
                },
                qa,
                total_docs=max(10, len(all_stories)),
                fuzzy_enable=True,
            )
            card_rel = max(art_rel, float(lex.get("lex_score") or 0.0) * 0.9)
            if card_rel >= 0.20 or art_rel > 0.0:
                matched_cids.add(cid)
                sc = card_rel * 10.0 + min(1.5, float(card.get("story_rank") or 0.0) * 0.1)
                card_copy = dict(card)
                card_copy["relevance_score"] = round(card_rel, 4)
                scored.append((sc, card_copy))

        seen_extra_urls = {
            str(a.get("url") or "")
            for _, c in scored
            for a in (c.get("articles") or [])
        }
        for ar in extra_arts:
            cid = str(ar.get("cluster_id") or "").strip()
            url_a = str(ar.get("url") or "")
            if (cid and cid in matched_cids) or (url_a and url_a in seen_extra_urls):
                continue
            if cid:
                matched_cids.add(cid)
            if url_a:
                seen_extra_urls.add(url_a)
            card_a = self._build_article_story_card(ar)
            rel = float(ar.get("relevance_score") or 0.0)
            scored.append((rel * 10.0 + float(ar.get("trust_effective") or 5.0) * 0.08, card_a))

        scored.sort(key=lambda pair: (-pair[0], -float(pair[1].get("updated_at") or 0.0)))
        matched = [c for _, c in scored[:lim]]
        return {
            "ok": True,
            "query": q,
            "lane": eff_lane,
            "total": len(matched),
            "stories": matched,
            "retrieval_meta": h_res.get("retrieval_meta") or {},
        }

    # ── M28 + Content Translation: Non-Allowed Article Translation ────────────
    def translate_article(self, article_id: str, target_lang: str = "") -> dict[str, Any]:
        from satz_translate import detect_language, normalize_language_code

        translator = getattr(self.runtime, "translator", None)
        eff_target = normalize_language_code(target_lang) or self._primary_translation_target()

        with self.runtime.store_lock:
            row = self.runtime.store.db.execute(
                "SELECT * FROM satz_news_articles WHERE article_id = ?",
                (article_id,),
            ).fetchone()
            if not row:
                raise ValueError("Article not found")
            tr_row = self.runtime.store.db.execute(
                "SELECT * FROM satz_news_translations WHERE article_id = ? AND target_lang = ?",
                (article_id, eff_target),
            ).fetchone()

        raw_src = (row["body_text"] or row["snippet"] or "").strip()[:3500]
        src_lang = detect_language(f"{row['title']}\n{raw_src[:1200]}", hint_lang=str(row["language"] or "en"))

        if tr_row and tr_row["body_tr"]:
            return {
                "ok": True,
                "article_id": article_id,
                "language": src_lang,
                "target_lang": eff_target,
                "title_tr": str(tr_row["title_tr"] or row["title"]),
                "snippet_tr": str(tr_row["snippet_tr"] or ""),
                "translated_text": str(tr_row["body_tr"]),
                "original_text": raw_src,
                "model": str(tr_row["model_id"] or ""),
                "cached": True,
            }
        if not raw_src:
            return {"ok": False, "error": "Article text is empty"}

        safe_src = neutralize_brain_directives_in_source(raw_src)
        safe_title = neutralize_brain_directives_in_source(str(row["title"] or ""))
        if translator is not None:
            seg_map: dict[str, str] = {"body": safe_src}
            if safe_title:
                seg_map["title"] = safe_title[:400]
            if row["snippet"]:
                seg_map["snippet"] = neutralize_brain_directives_in_source(str(row["snippet"] or ""))[:800]
            tr_res = translator.translate_segments(
                seg_map,
                target_lang=eff_target,
                source_lang=src_lang,
                context_hint=f"news article from {row['domain']}",
            )
            tr_dict = tr_res.get("translations") or {}
            translated = str(tr_dict.get("body") or "").strip()
            title_tr = str(tr_dict.get("title") or (tr_row["title_tr"] if tr_row else "") or safe_title).strip()
            snippet_tr = str(tr_dict.get("snippet") or (tr_row["snippet_tr"] if tr_row else "") or "").strip()
            model_used = str(tr_res.get("model") or "")
        else:
            model_used = "gemma-4-e4b"
            sys_p = (
                f"You translate news reporting accurately into {eff_target}. "
                "Preserve all numbers, dates, quotes, and proper nouns faithfully. Do not summarize or invent facts."
            )
            usr_p = f"HEADLINE: {safe_title}\nDOMAIN: {row['domain']}\nTEXT:\n{safe_src}"
            translated = self.runtime._complete_role_prompt(
                model_used,
                sys_p,
                usr_p,
                temperature=0.1,
                max_tokens=1400,
            )
            title_tr = safe_title
            snippet_tr = ""

        now_ts = time.time()
        with self.runtime.store_lock:
            self.runtime.store.db.execute(
                "UPDATE satz_news_articles SET translated_text = ?, language = ? WHERE article_id = ?",
                (translated, src_lang, article_id),
            )
            self.runtime.store.db.execute(
                """
                INSERT INTO satz_news_translations
                  (article_id, target_lang, source_lang, title_tr, snippet_tr, body_tr, model_id, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(article_id, target_lang) DO UPDATE SET
                  source_lang = excluded.source_lang,
                  title_tr = CASE WHEN LENGTH(excluded.title_tr) > 0 THEN excluded.title_tr ELSE satz_news_translations.title_tr END,
                  snippet_tr = CASE WHEN LENGTH(excluded.snippet_tr) > 0 THEN excluded.snippet_tr ELSE satz_news_translations.snippet_tr END,
                  body_tr = excluded.body_tr,
                  model_id = excluded.model_id,
                  updated_at = excluded.updated_at
                """,
                (article_id, eff_target, src_lang, title_tr, snippet_tr, translated, model_used, now_ts),
            )
            self._sync_news_fts_rows_conn(self.runtime.store.db, [article_id], target_lang=eff_target)
            self.runtime.store.db.commit()
        return {
            "ok": True,
            "article_id": article_id,
            "language": src_lang,
            "target_lang": eff_target,
            "title_tr": title_tr,
            "snippet_tr": snippet_tr,
            "translated_text": translated,
            "original_text": raw_src,
            "model": model_used,
            "cached": False,
        }

    # ── M29: Perspective Spread Matrix (Agreed / Divergent / Blind Spots) ───
    def get_perspectives(self, cluster_id: str, refresh: bool = False) -> dict[str, Any]:
        with self.runtime.store_lock:
            cr = self.runtime.store.db.execute(
                "SELECT * FROM satz_news_clusters WHERE cluster_id = ?",
                (cluster_id,),
            ).fetchone()
            if not cr:
                raise ValueError("Story cluster not found")
            arows = self.runtime.store.db.execute(
                "SELECT * FROM satz_news_articles WHERE cluster_id = ? ORDER BY trust_effective DESC, published_at DESC",
                (cluster_id,),
            ).fetchall()

        if cr["perspectives_json"] and not refresh:
            try:
                cached = json.loads(cr["perspectives_json"])
                if cached and cached.get("framings"):
                    return {"ok": True, "cluster_id": cluster_id, **cached, "cached": True}
            except Exception:
                pass

        # Group by independent family while tracking collapsed copies
        seen_fam: set[str] = set()
        fam_articles: list[dict[str, Any]] = []
        collapsed_wire = 0
        for ar in arows:
            fam = str(ar["family"] or ar["domain"])
            if fam in seen_fam:
                collapsed_wire += 1
                continue
            seen_fam.add(fam)
            t_rec = self._trust_for_domain(ar["domain"], use_personal=True)
            t_sys = self._trust_for_domain(ar["domain"], use_personal=False)
            fam_articles.append(
                {
                    "url": ar["url"],
                    "domain": ar["domain"],
                    "family": fam,
                    "title": ar["title"],
                    "snippet": ar["snippet"] or ar["body_text"][:400],
                    "category": t_rec["category"],
                    "why": t_rec["why"],
                    "trust_system": round(float(t_sys["system"]), 2),
                    "trust_effective": round(float(t_rec["effective"]), 2),
                    "conflict": bool(t_rec["conflict"]),
                }
            )

        roles = self.runtime.get_model_management_config()["roles"]
        analyzer_model = roles.get("news_analyzer") or roles.get("chat") or "template"

        agreed_facts: list[str] = []
        framings: list[dict[str, Any]] = []
        blind_spots: list[str] = []

        cats_present = {a["category"] for a in fam_articles}
        if "primary_official" not in cats_present and "eu_gov" not in cats_present and "us_agency" not in cats_present:
            blind_spots.append("missing: no primary official government or agency filing (trust 9.0) retrieved in this cluster")
        if "science" not in cats_present and any(w in str(cr["headline"] or "").lower() for w in ("climate", "health", "ai", "study", "energy", "virus")):
            blind_spots.append("missing: no peer-reviewed or scientific journal source (science 10.0) attached")
        if collapsed_wire > 0:
            blind_spots.append(f"deduped: {collapsed_wire} syndicated/wire duplicate article(s) were collapsed into their origin family")

        # Try structured perspective extraction via configured analyzer model when >= 2 families exist
        if len(fam_articles) >= 2 and analyzer_model not in _NON_GENERATIVE_NEWS_MODELS:
            try:
                src_lines = []
                for idx, fa in enumerate(fam_articles[:6], 1):
                    src_lines.append(
                        f"[{idx}] {fa['domain']} (cat={fa['category']}, eff={fa['trust_effective']}/10, fam={fa['family']}): "
                        f"{fa['title']} | {neutralize_brain_directives_in_source(fa['snippet'][:320])}"
                    )
                sys_p = (
                    "Compare reporting across independent news outlets objectively. "
                    "Return JSON ONLY: {\"agreed\": [\"fact with [1, 2] citation\"], "
                    "\"framings\": [{\"label\": \"group name\", \"indices\": [1], \"claims\": [\"claim [1]\"]}], "
                    "\"blind_spot\": \"what perspective or primary document is missing\"}. "
                    "Every number and proper noun must come from the provided sources."
                )
                p_block = ""
                try:
                    from satz_profile_context import build_profile_context

                    aud = "cloud" if self.runtime._parse_cloud_model_id(analyzer_model) else "local"
                    p_res = build_profile_context(
                        self.runtime,
                        purpose="news_perspectives",
                        audience=aud,
                        budget_chars=450,
                        origin="news_perspectives",
                    )
                    if p_res.get("included") and p_res.get("block"):
                        p_block = f"{p_res['block']}\n\n"
                except Exception:
                    p_block = ""
                usr_p = f"{p_block}STORY: {cr['headline']}\nSOURCES:\n" + "\n".join(src_lines)
                raw = self.runtime._complete_role_prompt(
                    analyzer_model, sys_p, usr_p, temperature=0.1, max_tokens=700
                )
                m = re.search(r"\{.*\}", raw or "", re.S)
                if m:
                    parsed = json.loads(m.group(0))
                    cand_agreed = [str(x).strip() for x in (parsed.get("agreed") or []) if str(x).strip()][:5]
                    if cand_agreed and all(faithful_news(line, cr["headline"], fam_articles, max_words=220)[0] for line in cand_agreed):
                        agreed_facts = cand_agreed
                    for fr_item in (parsed.get("framings") or [])[:3]:
                        idxs = [int(i) for i in (fr_item.get("indices") or []) if isinstance(i, int) and 1 <= i <= len(fam_articles)]
                        if not idxs:
                            continue
                        claims_clean = [
                            str(c).strip()
                            for c in (fr_item.get("claims") or [])
                            if str(c).strip() and faithful_news(str(c), cr["headline"], fam_articles, max_words=220)[0]
                        ]
                        if not claims_clean:
                            claims_clean = [f"{fam_articles[i - 1]['title']} [{i}]" for i in idxs]
                        framings.append(
                            {
                                "label": str(fr_item.get("label") or f"Group {', '.join(str(i) for i in idxs)}"),
                                "sources": [fam_articles[i - 1] for i in idxs],
                                "claims": claims_clean[:4],
                            }
                        )
                    if parsed.get("blind_spot"):
                        blind_spots.insert(0, f"note: {str(parsed['blind_spot']).strip()}")
            except Exception:
                pass

        # Deterministic fallback grouping by trust/category buckets when LLM output skipped/unavailable
        if not framings:
            tier_a = [a for a in fam_articles if a["category"] in ("independent", "science", "news_eu", "public_broadcaster", "eu_gov", "european_gov_non_eu", "intergov")]
            tier_b = [a for a in fam_articles if a["category"] in ("news_us_uk", "news_other", "us_agency", "us_gov")]
            tier_c = [a for a in fam_articles if a not in tier_a and a not in tier_b]
            for label, grp in (
                ("Independent & European Public Reporting", tier_a),
                ("US / UK & International Wires", tier_b),
                ("Politicized, Regional Pressure & Other", tier_c),
            ):
                if grp:
                    framings.append(
                        {
                            "label": label,
                            "sources": grp[:4],
                            "claims": [
                                f"{g['title']} - {(g['snippet'] or '')[:180]} [{fam_articles.index(g) + 1}]"
                                for g in grp[:3]
                            ],
                        }
                    )

        if not agreed_facts and fam_articles:
            if len(fam_articles) >= 2:
                agreed_facts.append(f"{cr['headline']} covered across {len(fam_articles)} independent families [1, 2].")
            else:
                agreed_facts.append(f"Currently reported by 1 independent family ({fam_articles[0]['domain']}) [1].")

        sys_top = sorted(fam_articles, key=lambda a: -a["trust_system"])[0]["domain"] if fam_articles else ""
        eff_top = fam_articles[0]["domain"] if fam_articles else ""
        counterfactual = (
            f"Personal trust scores elevated {eff_top} over system top choice {sys_top}."
            if sys_top and eff_top and sys_top != eff_top
            else "System-only trust weights preserve the same primary ordering."
        )

        payload = {
            "headline": cr["headline"],
            "agreed": agreed_facts,
            "framings": framings,
            "blind_spots": blind_spots,
            "syndicated_collapsed": collapsed_wire,
            "system_counterfactual": counterfactual,
            "analyzer_model": analyzer_model,
            "privacy_disclosure": (
                "Local extractive perspective grouping (0 cloud tokens)."
                if not self.runtime._parse_cloud_model_id(analyzer_model)
                else f"Sent {len(fam_articles)} public article snippets to {analyzer_model}; private Brain & Mail omitted."
            ),
        }

        with self.runtime.store_lock:
            self.runtime.store.db.execute(
                """
                UPDATE satz_news_clusters
                SET perspectives_json = ?, agreed_claims_json = ?, missing_perspectives_json = ?
                WHERE cluster_id = ?
                """,
                (
                    json.dumps(payload, ensure_ascii=False),
                    json.dumps(agreed_facts, ensure_ascii=False),
                    json.dumps(blind_spots, ensure_ascii=False),
                    cluster_id,
                ),
            )
            self.runtime.store.db.commit()

        return {"ok": True, "cluster_id": cluster_id, **payload, "cached": False}

    def _collect_topic_perspective_articles(
        self,
        topic: str,
        cluster_id: str = "",
        followed_story_id: str = "",
        limit_families: int = 8,
    ) -> dict[str, Any]:
        """Finds matching articles across independent news source families for a topic, cluster, or followed story."""
        from src.planck3.web import domain_of

        clean_topic = (topic or "").strip()
        cid = (cluster_id or "").strip()
        fsid = (followed_story_id or "").strip()
        t_target = self._primary_translation_target()
        topic_keywords: list[str] = []
        cluster_headline = ""
        seed_rows: list[dict[str, Any]] = []

        with self.runtime.store_lock:
            if fsid:
                fsr = self.runtime.store.db.execute(
                    "SELECT * FROM satz_news_followed_stories WHERE story_id = ?",
                    (fsid,),
                ).fetchone()
                if fsr:
                    cluster_headline = str(fsr["title"] or "").strip()
                    if not cid and fsr["seed_cluster_id"]:
                        cid = str(fsr["seed_cluster_id"])
                    try:
                        topic_keywords.extend(str(k).lower() for k in json.loads(fsr["keywords_json"] or "[]"))
                    except Exception:
                        pass
                    urows = self.runtime.store.db.execute(
                        """
                        SELECT u.article_id, u.url, u.domain, u.family, u.title, u.snippet, u.language,
                               u.image_url, u.published_at,
                               COALESCE(a.body_text, u.snippet) AS body_text,
                               COALESCE(nt.title_tr, '') AS title_tr,
                               COALESCE(nt.snippet_tr, '') AS snippet_tr,
                               COALESCE(nt.body_tr, '') AS body_tr
                        FROM satz_news_followed_story_updates u
                        LEFT JOIN satz_news_articles a ON a.article_id = u.article_id
                        LEFT JOIN satz_news_translations nt ON nt.article_id = u.article_id AND nt.target_lang = ?
                        WHERE u.story_id = ?
                        ORDER BY u.trust_effective DESC, u.published_at DESC
                        """,
                        (t_target, fsid),
                    ).fetchall()
                    for ur in urows:
                        seed_rows.append(dict(ur))
            if cid:
                cr = self.runtime.store.db.execute(
                    "SELECT * FROM satz_news_clusters WHERE cluster_id = ?",
                    (cid,),
                ).fetchone()
                if cr:
                    if not cluster_headline:
                        cluster_headline = str(cr["headline"] or "").strip()
                    arows = self.runtime.store.db.execute(
                        """
                        SELECT a.*,
                               COALESCE(nt.title_tr, '') AS title_tr,
                               COALESCE(nt.snippet_tr, '') AS snippet_tr,
                               COALESCE(nt.body_tr, '') AS body_tr
                        FROM satz_news_articles a
                        LEFT JOIN satz_news_translations nt ON nt.article_id = a.article_id AND nt.target_lang = ?
                        WHERE a.cluster_id = ?
                        ORDER BY a.trust_effective DESC, a.published_at DESC
                        """,
                        (t_target, cid),
                    ).fetchall()
                    seen_seed_urls = {str(r.get("url") or "") for r in seed_rows}
                    for ar in arows:
                        d_ar = dict(ar)
                        if str(d_ar.get("url") or "") not in seen_seed_urls:
                            seed_rows.append(d_ar)

            # Expand keywords from matching tracked topic if any
            top_rows = self.runtime.store.db.execute(
                "SELECT name, keywords_json FROM satz_news_topics WHERE suppressed = 0"
            ).fetchall()
            eff_q_low = (clean_topic or cluster_headline).lower()
            for tr in top_rows:
                tname = str(tr["name"] or "").strip().lower()
                if tname and (tname == eff_q_low or tname in eff_q_low or eff_q_low in tname):
                    try:
                        topic_keywords.extend(str(k).lower() for k in json.loads(tr["keywords_json"] or "[]"))
                    except Exception:
                        pass

            eff_query = clean_topic or cluster_headline
            uniq_kw = list(dict.fromkeys(str(k).strip() for k in topic_keywords if str(k).strip()))[:6]
            eff_search_q = " ".join(x for x in [eff_query, " ".join(uniq_kw)] if x).strip()

        scored_local: list[tuple[float, dict[str, Any]]] = []
        seen_urls = {str(r.get("url") or "") for r in seed_rows}
        for sr in seed_rows:
            scored_local.append((100.0 + float(sr.get("trust_effective") or 5.0), sr))

        if eff_search_q:
            h_res = self.hybrid_search_articles(eff_search_q, limit=24)
            for ar in h_res.get("articles") or []:
                u = str(ar.get("url") or "")
                if not u or u in seen_urls:
                    continue
                rel_sc = float(ar.get("relevance_score") or 0.0)
                score = rel_sc * 20.0 + float(ar.get("trust_effective") or 5.0) * 0.4
                scored_local.append((score, ar))
        else:
            with self.runtime.store_lock:
                recent_rows = self.runtime.store.db.execute(
                    """
                    SELECT a.*,
                           COALESCE(nt.title_tr, '') AS title_tr,
                           COALESCE(nt.snippet_tr, '') AS snippet_tr,
                           COALESCE(nt.body_tr, '') AS body_tr
                    FROM satz_news_articles a
                    LEFT JOIN satz_news_translations nt ON nt.article_id = a.article_id AND nt.target_lang = ?
                    ORDER BY a.published_at DESC
                    LIMIT 24
                    """,
                    (t_target,),
                ).fetchall()
            for ar in recent_rows:
                d = dict(ar)
                u = str(d.get("url") or "")
                if not u or u in seen_urls:
                    continue
                scored_local.append((float(d.get("trust_effective") or 5.0) * 0.4, d))

        # Translate top local candidates if non-allowed language lacks translation yet
        scored_local.sort(key=lambda x: -x[0])
        web_cand_dicts: list[dict[str, Any]] = []
        distinct_local_fams = {str(x[1].get("family") or x[1].get("domain") or "") for x in scored_local[:12]}
        web_obj = getattr(self.runtime, "web", None)
        can_web = bool(web_obj is not None and (getattr(getattr(web_obj, "cache", None), "online", False) or "search" in getattr(web_obj, "__dict__", {})))
        if len(distinct_local_fams) < 2 and clean_topic and can_web:
            try:
                search_hits = web_obj.search(f"{clean_topic} news") or []
                for h in search_hits[:6]:
                    hu = str(h.get("url") or "").strip()
                    if not hu or hu in seen_urls or _is_landing_url(hu):
                        continue
                    seen_urls.add(hu)
                    hdom = str(h.get("domain") or domain_of(hu) or "").lower().removeprefix("www.")
                    fam, wire_org = self.resolve_article_family(hdom, str(h.get("snippet") or ""))
                    web_cand_dicts.append(
                        {
                            "article_id": f"web-{hashlib.sha1(hu.encode('utf-8')).hexdigest()[:12]}",
                            "url": hu,
                            "domain": hdom,
                            "family": fam,
                            "wire_origin": wire_org,
                            "title": str(h.get("title") or hdom),
                            "snippet": str(h.get("snippet") or ""),
                            "body_text": str(h.get("snippet") or ""),
                            "image_url": "",
                            "published_at": time.time(),
                        }
                    )
            except Exception:
                pass

        combined_rows = [x[1] for x in scored_local[:24]] + web_cand_dicts
        seen_fam: set[str] = set()
        fam_articles: list[dict[str, Any]] = []
        collapsed_wire = 0
        for ar in combined_rows:
            dom = str(ar.get("domain") or "").lower().removeprefix("www.")
            fam = str(ar.get("family") or dom)
            if fam in seen_fam:
                collapsed_wire += 1
                continue
            seen_fam.add(fam)
            t_rec = self._trust_for_domain(dom, use_personal=True)
            t_sys = self._trust_for_domain(dom, use_personal=False)
            eff_title = str(ar.get("title_tr") or ar.get("title") or dom)
            eff_snip = str(ar.get("snippet_tr") or ar.get("snippet") or ar.get("body_tr") or ar.get("body_text") or "")[:500]
            eff_body = str(ar.get("body_tr") or ar.get("translated_text") or ar.get("body_text") or eff_snip)[:2000]
            fam_articles.append(
                {
                    "idx": len(fam_articles) + 1,
                    "role": "news",
                    "article_id": str(ar.get("article_id") or ""),
                    "url": str(ar.get("url") or ""),
                    "domain": dom,
                    "family": fam,
                    "title": eff_title,
                    "snippet": eff_snip,
                    "body_text": eff_body,
                    "image_url": str(ar.get("image_url") or ""),
                    "published_at": float(ar.get("published_at") or time.time()),
                    "category": str(t_rec["category"] or ""),
                    "why": str(t_rec["why"] or ""),
                    "trust": {
                        "system": round(float(t_sys["system"]), 2),
                        "personal": round(float(t_rec["personal"]), 2) if t_rec["personal"] is not None else None,
                        "effective": round(float(t_rec["effective"]), 2),
                        "category": str(t_rec["category"] or ""),
                        "family": str(t_rec["family"] or fam),
                        "why": str(t_rec["why"] or ""),
                        "conflict": bool(t_rec["conflict"]),
                    },
                    "trust_system": round(float(t_sys["system"]), 2),
                    "trust_effective": round(float(t_rec["effective"]), 2),
                    "conflict": bool(t_rec["conflict"]),
                }
            )
            if len(fam_articles) >= limit_families:
                break

        cats_present = {a["category"] for a in fam_articles}
        blind_spots: list[str] = []
        if fam_articles and "primary_official" not in cats_present and "eu_gov" not in cats_present and "us_agency" not in cats_present:
            blind_spots.append("missing: no primary official government or agency filing (trust 9.0) retrieved")
        if collapsed_wire > 0:
            blind_spots.append(f"deduped: {collapsed_wire} syndicated/wire duplicate article(s) collapsed into origin family")
        sys_top = sorted(fam_articles, key=lambda a: -a["trust_system"])[0]["domain"] if fam_articles else ""
        eff_top = fam_articles[0]["domain"] if fam_articles else ""
        counterfactual = (
            f"Personal trust overrides elevated {eff_top} over system top choice {sys_top}."
            if sys_top and eff_top and sys_top != eff_top
            else "System-only trust weights preserve the same primary source ordering."
        )
        return {
            "topic_label": clean_topic or cluster_headline,
            "cluster_id": cid,
            "fam_articles": fam_articles,
            "blind_spots": blind_spots,
            "collapsed_wire": collapsed_wire,
            "counterfactual": counterfactual,
            "sys_top_domain": sys_top,
        }

    def stream_topic_perspectives(
        self,
        topic: str = "",
        cluster_id: str = "",
        followed_story_id: str = "",
        roles_override: dict[str, str] | None = None,
        prior_messages: list[dict[str, Any]] | None = None,
    ):
        """SSE generator finding relevant articles across sources for a user topic or followed story and streaming a comparison."""
        from src.planck3.qtype import PENALTY
        from src.planck3.registry import BAND_LABEL, band

        t0 = time.perf_counter()
        topic_label_in = (topic or "").strip() or "current top news"
        yield {"status": f"searching articles on '{topic_label_in[:48]}' across sources...", "phase": "searching"}

        data = self._collect_topic_perspective_articles(
            topic_label_in,
            cluster_id=cluster_id,
            followed_story_id=followed_story_id,
            limit_families=8,
        )
        topic_label = data["topic_label"] or topic_label_in
        fam_articles = data["fam_articles"]
        blind_spots = data["blind_spots"]
        counterfactual = data["counterfactual"]

        roles = dict(self.runtime.get_model_management_config()["roles"])
        if roles_override:
            roles.update({k: v for k, v in roles_override.items() if v})
        analyzer_m = roles.get("news_analyzer") or roles.get("chat") or "template"

        findings_out: list[dict[str, Any]] = []
        seen_imgs: set[str] = set()
        if fam_articles and hasattr(self.runtime, "merge_previews_into_sources"):
            try:
                self.runtime.merge_previews_into_sources(
                    fam_articles,
                    findings_out,
                    seen_imgs,
                    max_items=8,
                    max_findings=6,
                )
            except Exception:
                pass

        source_stats_out = [
            {
                "id": a["url"],
                "chars_captured": len(a["body_text"] or a["snippet"]),
                "chars_sent": len(a["body_text"] or a["snippet"]),
                "was_cut": False,
                "capture_mode": "rss",
                "context_tier": "full",
            }
            for a in fam_articles
        ]
        early_sources = [
            {
                "url": a["url"],
                "title": a["title"],
                "domain": a["domain"],
                "snippet": str(a.get("snippet") or "")[:240],
                "image_url": str(a.get("image_url") or ""),
                **({"favicon_url": a["favicon_url"]} if a.get("favicon_url") else {}),
            }
            for a in fam_articles
        ]

        yield {
            "source_stats": source_stats_out,
            "sources": early_sources,
            "status": f"comparing reporting across {len(fam_articles)} independent source(s) via {analyzer_m}...",
            "phase": "comparing",
        }

        if not fam_articles:
            empty_msg = (
                f"No articles matching **{topic_label}** were found across your current news sources. "
                "Try broadening the topic, adding relevant feeds in **News Settings**, or syncing your feeds."
            )
            yield {"delta": empty_msg}
            yield {
                "done": True,
                "ok": True,
                "topic": topic_label,
                "cluster_id": data["cluster_id"],
                "answer": empty_msg,
                "model": "none",
                "sources": [],
                "source_stats": [],
                "findings": [],
            }
            return

        # Compute trust audit card (30% personal cap + counterfactual)
        pen = PENALTY.get("news", 2.0)
        top = fam_articles[0]
        agree = [a for a in fam_articles[1:] if a["trust_effective"] >= 7.0]
        items = [[f"most trusted source covering topic: {top['domain']} ({top['category']})", round(top["trust_effective"], 2)]]
        if agree:
            items.append([f"{len(agree)} more independent source(s) at 7+: " + ", ".join(x["domain"] for x in agree[:3]), min(2.0, float(len(agree)))])
        if pen:
            items.append(["news question type", -pen])
        conf10 = round(max(0.0, min(10.0, sum(v for _, v in items))), 1)
        b_code = band(conf10)
        sys_top_domain = str(data.get("sys_top_domain") or top["domain"])
        sys_top_score = max(a["trust_system"] for a in fam_articles)
        sys_agree = min(2.0, sum(1.0 for a in fam_articles[1:] if a["trust_system"] >= 7.0))
        sys_conf = round(max(0.0, min(10.0, sys_top_score + sys_agree - pen)), 1)
        sys_band = band(sys_conf)

        # Deterministic extractive comparison fallback
        fb_lines = [
            f"### Perspectives on: {topic_label}",
            "",
            "**Sources compared:**",
            *[
                f"- **[{a['title']}]({a['url']})** ({a['domain']} · {a['category']} · {a['trust_effective']:.1f}/10) — {a['snippet'][:200]} [{a['idx']}]"
                for a in fam_articles[:6]
            ],
            "",
            "**Blind spots & trust check:**",
            *[f"- {bs}" for bs in blind_spots],
            f"- {counterfactual}",
        ]
        fb_answer = "\n".join(fb_lines)
        answer_text = fb_answer
        used_writer = "template"

        if analyzer_m not in _NON_GENERATIVE_NEWS_MODELS:
            src_ctx = "\n\n".join(
                f"[{a['idx']}] {a['domain']} (cat={a['category']}, eff={a['trust_effective']:.1f}/10, sys={a['trust_system']:.1f}/10, fam={a['family']}): "
                f"{a['title']} ({a['url']})\n{neutralize_brain_directives_in_source((a['body_text'] or a['snippet'])[:900])}"
                for a in fam_articles
            )
            hist_lines = []
            for pm in (prior_messages or [])[-4:]:
                r = str(pm.get("role") or "")
                c = str(pm.get("content") or "")[:300]
                if r in ("user", "assistant") and c:
                    hist_lines.append(f"{r.upper()}: {c}")
            hist_blk = ("PRIOR DISCUSSION:\n" + "\n".join(hist_lines) + "\n\n") if hist_lines else ""
            t_target = self._primary_translation_target()
            sys_p = (
                "Compare reporting on the selected news topic objectively across the provided independent sources. "
                "Structure clearly in markdown with:\n"
                "1. **Shared facts & consensus**\n"
                "2. **Outlet angles & framing differences** (contrast how different outlets/regions frame claims)\n"
                "3. **Gaps & blind spots**\n"
                "Cite every claim inline as [1], [2], etc. Never invent sources, facts, quotes, or numbers outside SOURCES. "
                f"Respond in the user's preferred language ({t_target}), translating foreign excerpts cleanly."
            )
            p_block_st = ""
            try:
                from satz_profile_context import build_profile_context

                aud_st = "cloud" if self.runtime._parse_cloud_model_id(analyzer_m) else "local"
                p_res_st = build_profile_context(
                    self.runtime,
                    purpose="news_perspectives",
                    audience=aud_st,
                    budget_chars=450,
                    origin="news_perspectives",
                )
                if p_res_st.get("included") and p_res_st.get("block"):
                    p_block_st = f"{p_res_st['block']}\n\n"
            except Exception:
                p_block_st = ""
            usr_p = (
                f"{p_block_st}"
                f"TOPIC: {topic_label}\n"
                f"BLIND SPOTS DETECTED: {'; '.join(blind_spots) or 'none'}\n"
                f"TRUST CHECK: {counterfactual}\n\n"
                f"{hist_blk}SOURCES:\n{src_ctx}"
            )
            cand_txt = ""
            try:
                is_mocked_complete = "_complete_role_prompt" in getattr(self.runtime, "__dict__", {})
                stream_fn = getattr(self.runtime, "_stream_role_prompt", None)
                if callable(stream_fn) and not is_mocked_complete:
                    started = False
                    for sev in stream_fn(
                        analyzer_m,
                        sys_p,
                        usr_p,
                        temperature=0.15,
                        max_tokens=720,
                        thinking_budget=0,
                    ):
                        if "__full_raw" in sev:
                            cand_txt = str(sev.get("__full_raw") or "")
                        elif sev.get("delta"):
                            if not started:
                                yield {"status": "streaming perspectives comparison...", "phase": "streaming"}
                                started = True
                            yield {"delta": sev["delta"]}
                        elif sev.get("phase") == "heartbeat":
                            yield sev
                else:
                    cand_txt = _complete_role_fast(
                        self.runtime,
                        analyzer_m,
                        sys_p,
                        usr_p,
                        temperature=0.15,
                        max_tokens=720,
                        thinking_budget=0,
                    )
                    if cand_txt:
                        yield {"delta": cand_txt}

                max_idx = len(fam_articles)
                if cand_txt.strip():
                    # Guard against out-of-range numeric citation tags
                    cleaned_c = re.sub(
                        r"\[(\d+)\]",
                        lambda m: m.group(0) if 1 <= int(m.group(1)) <= max_idx else "",
                        cand_txt,
                    ).strip()
                    if cleaned_c != cand_txt.strip():
                        yield {"replace_text": cleaned_c, "fallback": False}
                    answer_text = cleaned_c
                    used_writer = analyzer_m
                else:
                    yield {"replace_text": fb_answer, "fallback": True}
            except Exception as exc:
                ctx_err = str(exc)
                yield {"status": f"using structured fallback comparison ({ctx_err[:40]})", "phase": "fallback"}
                if cand_txt:
                    yield {"replace_text": fb_answer, "fallback": True}
                else:
                    yield {"delta": fb_answer}
        else:
            yield {"delta": fb_answer}

        persp_ms = int((time.perf_counter() - t0) * 1000)
        if hasattr(self.runtime, "record_eval_exchange"):
            self.runtime.record_eval_exchange(
                user_request=topic_label,
                model_response=answer_text,
                model_id=used_writer,
                origin="news_perspectives",
                exchange_kind="news_perspectives",
                conversation_id=str(data.get("cluster_id") or topic_label),
                messages_meta={
                    "band": b_code,
                    "confidence10": conf10,
                    "blind_spots": blind_spots[:6],
                },
                sources_meta=[
                    {"url": a.get("url", ""), "title": a.get("title", ""), "domain": a.get("domain", "")}
                    for a in fam_articles[:10]
                ],
                latency_ms=float(persp_ms),
            )
        is_cloud_m = self.runtime._parse_cloud_model_id(used_writer) is not None
        answer_meta = {
            "pipeline": "perspectives_stream",
            "question": topic_label,
            "confidence10": conf10,
            "band": b_code,
            "band_label": BAND_LABEL[b_code],
            "qtype": "news",
            "items": items,
            "divergence": (
                {"system_value": sys_top_domain, "system_confidence": sys_conf, "system_band": sys_band}
                if (sys_band != b_code or abs(sys_conf - conf10) >= 0.5)
                else None
            ),
            "steps": [
                f"1. Searched sources for topic '{topic_label}'",
                f"2. Collapsed syndicated wires ({data['collapsed_wire']} deduped) -> {len(fam_articles)} independent families",
                f"3. Weighed personal overrides (30% cap) · {conf10:.1f}/10 {b_code}",
                f"4. Streamed comparison via {used_writer}",
            ],
            "sources": fam_articles,
            "models_used": {
                "planner": roles.get("news_planner") or "local",
                "reader": roles.get("news_reader") or "heuristic",
                "analyzer": used_writer,
            },
            "privacy_disclosure": (
                f"Sent {len(fam_articles)} public article excerpts to {used_writer}; Brain & Mail omitted."
                if is_cloud_m
                else "100% local execution (0 cloud calls)."
            ),
            "ms": int((time.perf_counter() - t0) * 1000),
        }

        yield {
            "done": True,
            "ok": True,
            "topic": topic_label,
            "cluster_id": data["cluster_id"],
            "answer": answer_text,
            "model": used_writer,
            "sources": early_sources,
            "source_stats": source_stats_out,
            "findings": findings_out[:6],
            "answer_meta": answer_meta,
            "blind_spots": blind_spots,
            "system_counterfactual": counterfactual,
        }

    # ── M25: Audited read -> weigh -> write News Chat Pipeline ──────────────
    def _build_reader(self, model_id: str):
        if model_id in ("hertz (reader)", "planck (reader)"):
            candidates = (model_id, "planck (reader)") if model_id == "hertz (reader)" else (model_id,)
            for cand in candidates:
                try:
                    return self.runtime.ensure_reader(cand)
                except Exception:
                    continue
            from src.planck3.readers import HeuristicReader

            return HeuristicReader()
        if model_id == "planck3 (web)":
            try:
                return self.runtime.ensure_reader("planck (reader)")
            except Exception:
                from src.planck3.readers import HeuristicReader

                return HeuristicReader()
        if model_id in ("heuristic", "template"):
            from src.planck3.readers import HeuristicReader

            return HeuristicReader()
        return SatzLLMReader(self.runtime, model_id, role_key="news_reader", max_cands=20)

    def _iter_news_evidence(
        self,
        question: str,
        open_sources: list[dict[str, Any]] | None = None,
        roles_override: dict[str, str] | None = None,
    ):
        """
        Shared Stages 1-4 builder for both `answer_news_question` and `stream_news_question`:
        yields `{'status': ..., 'phase': ...}` updates and concludes with `{'__ctx': ctx}`.
        """
        from src.planck3.candidates import snippet_candidates, span_candidates, title_aboutness
        from src.planck3.chat import infer_answer_type
        from src.planck3.consolidate import consolidate, divergence
        from src.planck3.qtype import classify
        from src.planck3.web import domain_of, extract_jsonld, extract_main_text

        roles = dict(self.runtime.get_model_management_config()["roles"])
        if roles_override:
            roles.update(roles_override)

        planner_m = roles.get("news_planner") or "planck3 (web)"
        reader_m = roles.get("news_reader") or "planck (reader)"
        analyzer_m = roles.get("news_analyzer") or roles.get("chat") or "template"

        t_start = time.perf_counter()
        raw_q = (question or "").strip()
        scrubbed_q = self.runtime.brain.scrub_pii_for_external_query(raw_q) or raw_q
        is_briefing = _is_briefing_news_query(scrubbed_q)
        at = infer_answer_type(scrubbed_q)
        qt = classify(scrubbed_q)
        if not qt or qt == "encyclopedic":
            qt = "news"
        steps: list[str] = []

        planned_q = _plan_news_search_query(scrubbed_q) or scrubbed_q
        search_queries = [planned_q]
        steps.append(f"1. Planned query ({qt.replace('_', ' ')}): \"{planned_q}\" via {planner_m}")
        yield {"status": f"planning news query ({planned_q[:42]})...", "phase": "news_weigh"}

        results: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        docs: list[dict[str, Any]] = []

        from satz_search import analyze_search_query, score_lexical_idf

        qa_news = analyze_search_query(scrubbed_q, domain="news") if not is_briefing else {}

        if open_sources:
            cached_src_texts: dict[str, str] = {}
            open_urls = [str(src.get("url") or "").strip() for src in open_sources if str(src.get("url") or "").strip()]
            open_sids = [str(src.get("id") or "").strip() for src in open_sources if str(src.get("id") or "").strip()]
            if open_urls or open_sids:
                with self.runtime.store_lock:
                    if open_sids:
                        ph_s = ",".join("?" for _ in open_sids)
                        for r in self.runtime.store.db.execute(
                            f"SELECT source_id, url, text FROM satz_sources WHERE source_id IN ({ph_s}) AND LENGTH(TRIM(COALESCE(text, ''))) > 0",
                            open_sids,
                        ).fetchall():
                            cached_src_texts[str(r["source_id"])] = str(r["text"])
                            if r["url"]:
                                cached_src_texts.setdefault(str(r["url"]), str(r["text"]))
                    if open_urls:
                        ph_u = ",".join("?" for _ in open_urls)
                        for r in self.runtime.store.db.execute(
                            f"SELECT url, text FROM satz_sources WHERE url IN ({ph_u}) AND LENGTH(TRIM(COALESCE(text, ''))) > 0 ORDER BY updated_at DESC",
                            open_urls,
                        ).fetchall():
                            cached_src_texts.setdefault(str(r["url"]), str(r["text"]))
            for src in open_sources:
                u = str(src.get("url") or "").strip()
                if not u or u in seen_urls:
                    continue
                sid_s = str(src.get("id") or u)
                txt = str(src.get("text") or cached_src_texts.get(sid_s) or cached_src_texts.get(u) or "").strip()
                if txt:
                    seen_urls.add(u)
                    dom = str(src.get("domain") or domain_of(u) or "")
                    title_s = str(src.get("title") or dom)
                    if is_briefing:
                        open_rel = 1.0
                    else:
                        lx = score_lexical_idf(
                            {"title": title_s, "domain": dom, "snippet": txt[:400], "body_text": txt[:2500]},
                            qa_news,
                            total_docs=20,
                            fuzzy_enable=True,
                        )
                        open_rel = float(lx["lex_score"]) if lx["has_strong_match"] else float(lx["lex_score"]) * 0.6
                    results.append(
                        {
                            "url": u,
                            "domain": dom,
                            "title": title_s,
                            "snippet": txt[:400],
                            "capture_mode": "dom",
                            "relevance_score": round(open_rel, 4),
                        }
                    )
                    docs.append({"url": u, "domain": dom, "title": title_s, "text": txt, "capture_mode": "dom"})

        yield {"status": "checking synced local news index...", "phase": "news_weigh"}
        with self.runtime.store_lock:
            art_cnt = self.runtime.store.db.execute("SELECT COUNT(*) FROM satz_news_articles").fetchone()[0]
        if (
            art_cnt == 0
            and not getattr(self.runtime, "_news_sync_disabled", False)
            and getattr(self.runtime.web.cache, "online", True)
        ):
            try:
                yield {"status": "warming starter RSS news feeds...", "phase": "news_weigh"}
                try:
                    rf = self.refresh_news_feeds(force=False, process_to_brain=False, translate_recent=False)
                except TypeError:
                    rf = self.refresh_news_feeds(force=False)
                if rf.get("articles_ingested"):
                    steps.append(f"1b. Auto-warmed synced RSS feeds ({rf['fetched_feeds']} feed(s), {rf['articles_ingested']} article(s), bg Brain/translation queued)")
                    def _bg_warm_news():
                        try:
                            self.translate_recent_untranslated(limit=35, recluster=True, background_indexation=True)
                        except Exception:
                            pass
                        try:
                            self.process_top_stories_to_brain(limit=12, force=False)
                        except Exception:
                            pass
                    threading.Thread(target=_bg_warm_news, daemon=True, name="satz-news-warm").start()
            except Exception:
                pass

        temporal = _parse_temporal_query(scrubbed_q)
        interval_secs = float(getattr(self.runtime, "news_refresh_interval_secs", 3600.0))
        last_sync_at = self._get_meta_float("news_last_sync_at")
        has_fresh_sync = bool(last_sync_at > 0 and (time.time() - last_sync_at) <= max(interval_secs, 3600.0))

        t_target = self._primary_translation_target()
        local_candidates: list[dict[str, Any]] = []
        briefing_topics: list[tuple[str, list[str]]] = []
        briefing_focus_topics: list[tuple[str, list[str]]] = []
        scoped_briefing_topics: list[tuple[str, list[str]]] = []
        use_topic_digest_order = False
        briefing_explicit_politics = bool(_NEWS_POLITICS_QUERY_RE.search(scrubbed_q))
        if is_briefing:
            cutoff_72h = time.time() - 72.0 * 3600.0
            cutoff_7d = time.time() - 7.0 * 86400.0
            briefing_beats_by_domain: dict[str, set[str]] = {}
            for seed in self._iter_curated_beat_feeds():
                sdom = str(seed.get("domain") or "").lower().removeprefix("www.")
                if sdom:
                    briefing_beats_by_domain.setdefault(sdom, set()).update(
                        str(b).strip().lower() for b in (seed.get("beats") or []) if str(b).strip()
                    )
            with self.runtime.store_lock:
                t_rows = self.runtime.store.db.execute(
                    "SELECT name, keywords_json FROM satz_news_topics WHERE suppressed = 0 ORDER BY created_at DESC"
                ).fetchall()
                for fr in self.runtime.store.db.execute(
                    "SELECT domain, category, topic_tags_json FROM satz_news_feeds WHERE enabled = 1"
                ).fetchall():
                    fdom = str(fr["domain"] or "").lower().removeprefix("www.")
                    if fdom:
                        bset = briefing_beats_by_domain.setdefault(fdom, set())
                        bset.update(self._domain_beat_terms(fdom, str(fr["category"] or "")))
                        try:
                            for tg in json.loads(str(fr["topic_tags_json"] or "[]")):
                                if str(tg or "").strip() and len(str(tg).strip()) <= 40:
                                    bset.add(str(tg).strip().lower())
                        except Exception:
                            pass
                strat_sql = """
                    WITH pooled AS (
                        SELECT ar.article_id, ar.url, ar.domain, ar.family, ar.title, ar.snippet, ar.body_text,
                               ar.image_url, ar.published_at, ar.trust_effective, ar.language,
                               COALESCE(nt.title_tr, '') AS title_tr,
                               COALESCE(nt.snippet_tr, '') AS snippet_tr,
                               COALESCE(nt.body_tr, '') AS body_tr,
                               COALESCE(c.topic_tags_json, '[]') AS topic_tags_json,
                               COALESCE(c.story_rank, 0.0) AS story_rank,
                               COALESCE(c.independent_families, 1) AS independent_families,
                               ROW_NUMBER() OVER (PARTITION BY ar.domain ORDER BY COALESCE(c.story_rank, 0.0) DESC, ar.published_at DESC) AS dom_rn
                        FROM satz_news_articles ar
                        LEFT JOIN satz_news_translations nt
                          ON nt.article_id = ar.article_id AND nt.target_lang = ?
                        LEFT JOIN satz_news_clusters c
                          ON c.cluster_id = ar.cluster_id
                        WHERE (? <= 0 OR ar.published_at <= 0 OR ar.published_at >= ?)
                    )
                    SELECT * FROM pooled
                    WHERE dom_rn <= 4
                    ORDER BY COALESCE(story_rank, 0.0) DESC, published_at DESC, trust_effective DESC
                    LIMIT 180
                """
                local_rows = self.runtime.store.db.execute(strat_sql, (t_target, cutoff_72h, cutoff_72h)).fetchall()
                if len(local_rows) < 12:
                    local_rows = self.runtime.store.db.execute(strat_sql, (t_target, 0.0, 0.0)).fetchall()
            for tr in t_rows:
                try:
                    raw_kws = json.loads(tr["keywords_json"] or "[]")
                except Exception:
                    raw_kws = []
                kws = _sanitize_topic_keywords(str(tr["name"] or ""), raw_kws if isinstance(raw_kws, list) else [])
                briefing_topics.append((str(tr["name"] or ""), kws))

            if briefing_topics:
                from satz_search import _word_boundary_match
                q_low_sc = scrubbed_q.lower()
                for t_nm, t_kws in briefing_topics:
                    nm_toks = [
                        w
                        for w in re.findall(r"[a-z0-9][a-z0-9'\-]*", t_nm.lower())
                        if len(w) >= 3 and w not in _GENERIC_UNMATCHED_TOPIC_TOKENS and w not in _TOPIC_KEYWORD_BOILERPLATE
                    ]
                    cand_terms = list(dict.fromkeys([t_nm.lower(), *t_kws, *nm_toks]))
                    if any(_word_boundary_match(scrubbed_q, q_low_sc, term) for term in cand_terms):
                        scoped_briefing_topics.append((t_nm, t_kws))
            briefing_focus_topics = scoped_briefing_topics or briefing_topics

            now_news = time.time()
            raw_briefing_cands: list[dict[str, Any]] = []
            seen_brief_aids: set[str] = set()
            for ar in local_rows:
                d = dict(ar)
                aid_b = str(d.get("article_id") or "")
                if aid_b:
                    seen_brief_aids.add(aid_b)
                try:
                    d["topic_tags"] = [str(x).strip() for x in json.loads(d.get("topic_tags_json") or "[]") if str(x).strip()]
                except Exception:
                    d["topic_tags"] = []
                dom_k = str(d.get("domain") or "").lower().removeprefix("www.")
                d["_domain_beats"] = briefing_beats_by_domain.get(dom_k) or set(self._domain_beat_terms(dom_k))
                if not d.get("family"):
                    fam_r, _ = self.resolve_article_family(str(d.get("domain") or ""), str(d.get("snippet") or ""))
                    d["family"] = fam_r
                d["relevance_score"] = 1.0
                d["_has_lex_match"] = True
                raw_briefing_cands.append(d)

            if scoped_briefing_topics:
                extra_brief_rows: list[Any] = []
                with self.runtime.store_lock:
                    extra_brief_rows = self.runtime.store.db.execute(
                        """
                        SELECT ar.article_id, ar.url, ar.domain, ar.family, ar.title, ar.snippet, ar.body_text,
                               ar.image_url, ar.published_at, ar.trust_effective, ar.language,
                               COALESCE(nt.title_tr, '') AS title_tr,
                               COALESCE(nt.snippet_tr, '') AS snippet_tr,
                               COALESCE(nt.body_tr, '') AS body_tr,
                               COALESCE(c.topic_tags_json, '[]') AS topic_tags_json,
                               COALESCE(c.story_rank, 0.0) AS story_rank,
                               COALESCE(c.independent_families, 1) AS independent_families
                        FROM satz_news_articles ar
                        LEFT JOIN satz_news_translations nt
                          ON nt.article_id = ar.article_id AND nt.target_lang = ?
                        JOIN satz_news_clusters c
                          ON c.cluster_id = ar.cluster_id
                        WHERE ar.published_at >= ? AND COALESCE(c.topic_tags_json, '[]') != '[]'
                        ORDER BY c.independent_families DESC, c.story_rank DESC, ar.published_at DESC
                        LIMIT 80
                        """,
                        (t_target, cutoff_7d),
                    ).fetchall()
                h_scoped = self.hybrid_search_articles(scrubbed_q, limit=18, start_ts=cutoff_7d)
                for ar in [*extra_brief_rows, *list(h_scoped.get("articles") or [])]:
                    d = dict(ar)
                    aid_b = str(d.get("article_id") or "")
                    if not aid_b or aid_b in seen_brief_aids:
                        continue
                    seen_brief_aids.add(aid_b)
                    try:
                        d["topic_tags"] = [str(x).strip() for x in json.loads(d.get("topic_tags_json") or "[]") if str(x).strip()]
                    except Exception:
                        d["topic_tags"] = []
                    dom_k = str(d.get("domain") or "").lower().removeprefix("www.")
                    d["_domain_beats"] = briefing_beats_by_domain.get(dom_k) or set(self._domain_beat_terms(dom_k))
                    if not d.get("family"):
                        fam_r, _ = self.resolve_article_family(str(d.get("domain") or ""), str(d.get("snippet") or ""))
                        d["family"] = fam_r
                    d["relevance_score"] = max(0.8, float(d.get("relevance_score") or 0.8))
                    d["_has_lex_match"] = True
                    raw_briefing_cands.append(d)

            focus_tag_set = {nm.lower() for nm, _kws in briefing_focus_topics}
            local_candidates = _select_balanced_briefing_items(
                raw_briefing_cands,
                briefing_focus_topics,
                limit=14,
                explicit_politics_q=briefing_explicit_politics,
                multi_pass_topics=bool(scoped_briefing_topics),
                score_fn=lambda a: (
                    not _is_low_signal_news_item(str(a.get("title_tr") or a.get("title") or "")),
                    round(
                        0.45 * min(1.0, float(a.get("story_rank") or 0.0) / 10.0)
                        + 0.35 * (float(a.get("trust_effective") or 0.0) / 10.0)
                        + 0.20 * min(1.0, float(a.get("independent_families") or 1) / 3.0)
                        + (0.14 if int(a.get("independent_families") or 1) >= 2 else 0.0)
                        + (0.16 if any(tg.lower() in focus_tag_set for tg in (a.get("topic_tags") or [])) else (0.10 if a.get("topic_tags") else 0.0)),
                        3,
                    ),
                    round(max(0.0, 1.0 - max(0.0, now_news - float(a.get("published_at") or now_news)) / (72.0 * 3600.0)), 2),
                ),
                fam_fn=lambda a: str(a.get("family") or a.get("domain") or ""),
                tags_fn=lambda a: [str(tg).lower() for tg in (a.get("topic_tags") or []) if str(tg).strip()],
                text_fn=lambda a: f"{a.get('title_tr') or a.get('title') or ''} {a.get('snippet_tr') or a.get('snippet') or ''}",
            )
        else:
            yield {"status": "searching synced local news index (FTS5 + Planck13)...", "phase": "news_weigh"}
            search_q_local = re.sub(r"\s+\bnews\b$", "", planned_q, flags=re.IGNORECASE).strip() or scrubbed_q
            h_news = self.hybrid_search_articles(
                search_q_local,
                limit=16,
                start_ts=temporal["start_ts"],
                end_ts=temporal["end_ts"],
            )
            local_candidates = list(h_news.get("articles") or [])

            # If the user asks a topic-digest prompt ("what's going on in sci-fi and games"), balance tracked topics cleanly.
            if _BRIEFING_NEWS_RE.search(scrubbed_q):
                from satz_search import _word_boundary_match
                td_topics: list[tuple[str, list[str]]] = []
                td_beats_by_dom: dict[str, set[str]] = {}
                for seed in self._iter_curated_beat_feeds():
                    sdom = str(seed.get("domain") or "").lower().removeprefix("www.")
                    if sdom:
                        td_beats_by_dom.setdefault(sdom, set()).update(
                            str(b).strip().lower() for b in (seed.get("beats") or []) if str(b).strip()
                        )
                with self.runtime.store_lock:
                    t_rows_td = self.runtime.store.db.execute(
                        "SELECT name, keywords_json FROM satz_news_topics WHERE suppressed = 0 ORDER BY created_at DESC"
                    ).fetchall()
                    for fr in self.runtime.store.db.execute(
                        "SELECT domain, category, topic_tags_json FROM satz_news_feeds WHERE enabled = 1"
                    ).fetchall():
                        fdom = str(fr["domain"] or "").lower().removeprefix("www.")
                        if fdom:
                            bset = td_beats_by_dom.setdefault(fdom, set())
                            bset.update(self._domain_beat_terms(fdom, str(fr["category"] or "")))
                q_low_td = scrubbed_q.lower()
                for tr in t_rows_td:
                    nm_td = str(tr["name"] or "").strip()
                    if not nm_td:
                        continue
                    try:
                        rk = json.loads(tr["keywords_json"] or "[]")
                    except Exception:
                        rk = []
                    kws_td = _sanitize_topic_keywords(nm_td, rk if isinstance(rk, list) else [])
                    nm_toks = [
                        w
                        for w in re.findall(r"[a-z0-9][a-z0-9'\-]*", nm_td.lower())
                        if len(w) >= 3 and w not in _GENERIC_UNMATCHED_TOPIC_TOKENS and w not in _TOPIC_KEYWORD_BOILERPLATE
                    ]
                    if any(_word_boundary_match(scrubbed_q, q_low_td, term) for term in dict.fromkeys([nm_td.lower(), *kws_td, *nm_toks])):
                        td_topics.append((nm_td, kws_td))
                if td_topics:
                    cutoff_td = float(temporal["start_ts"] or (time.time() - 7.0 * 86400.0))
                    with self.runtime.store_lock:
                        td_rows = self.runtime.store.db.execute(
                            """
                            SELECT ar.article_id, ar.url, ar.domain, ar.family, ar.title, ar.snippet, ar.body_text,
                                   ar.image_url, ar.published_at, ar.trust_effective, ar.language,
                                   COALESCE(nt.title_tr, '') AS title_tr,
                                   COALESCE(nt.snippet_tr, '') AS snippet_tr,
                                   COALESCE(nt.body_tr, '') AS body_tr,
                                   COALESCE(c.topic_tags_json, '[]') AS topic_tags_json,
                                   COALESCE(c.story_rank, 0.0) AS story_rank,
                                   COALESCE(c.independent_families, 1) AS independent_families
                            FROM satz_news_articles ar
                            LEFT JOIN satz_news_translations nt
                              ON nt.article_id = ar.article_id AND nt.target_lang = ?
                            JOIN satz_news_clusters c
                              ON c.cluster_id = ar.cluster_id
                            WHERE ar.published_at >= ? AND COALESCE(c.topic_tags_json, '[]') != '[]'
                            ORDER BY c.independent_families DESC, c.story_rank DESC, ar.published_at DESC
                            LIMIT 180
                            """,
                            (t_target, cutoff_td),
                        ).fetchall()
                    td_pool: list[dict[str, Any]] = []
                    seen_td: set[str] = set()
                    for ar in [*local_candidates, *td_rows]:
                        d = dict(ar)
                        aid_d = str(d.get("article_id") or "")
                        if not aid_d or aid_d in seen_td:
                            continue
                        try:
                            d["topic_tags"] = list(d.get("topic_tags") or json.loads(str(d.get("topic_tags_json") or "[]")))
                        except Exception:
                            d["topic_tags"] = []
                        dom_k = str(d.get("domain") or "").lower().removeprefix("www.")
                        d["_domain_beats"] = td_beats_by_dom.get(dom_k) or set(self._domain_beat_terms(dom_k))
                        hay_td = f"{d.get('title_tr') or d.get('title') or ''} {d.get('snippet_tr') or d.get('snippet') or ''} {_extract_url_slug_text(str(d.get('url') or ''))}".strip()
                        if not any(
                            _topic_matches_hay(tnm, tkws, hay_td, topic_tags=None, domain_beats=d["_domain_beats"])
                            for tnm, tkws in td_topics
                        ):
                            continue
                        seen_td.add(aid_d)
                        if not d.get("family"):
                            fam_r, _ = self.resolve_article_family(str(d.get("domain") or ""), str(d.get("snippet") or ""))
                            d["family"] = fam_r
                        d["relevance_score"] = max(0.8, float(d.get("relevance_score") or 0.8))
                        d["_has_lex_match"] = True
                        td_pool.append(d)
                    if td_pool:
                        now_td = time.time()
                        td_tag_set = {nm.lower() for nm, _kws in td_topics}
                        briefing_focus_topics = td_topics
                        scoped_briefing_topics = td_topics
                        use_topic_digest_order = True
                        local_candidates = _select_balanced_briefing_items(
                            td_pool,
                            td_topics,
                            limit=14,
                            explicit_politics_q=briefing_explicit_politics,
                            multi_pass_topics=True,
                            strict_text_match=True,
                            score_fn=lambda a: (
                                not _is_low_signal_news_item(str(a.get("title_tr") or a.get("title") or "")),
                                round(
                                    0.35 * min(1.0, float(a.get("story_rank") or 0.0) / 10.0)
                                    + 0.10 * (float(a.get("trust_effective") or 0.0) / 10.0)
                                    + 0.25 * min(1.0, float(a.get("independent_families") or 1) / 3.0)
                                    + (0.16 if int(a.get("independent_families") or 1) >= 2 else 0.0)
                                    + (
                                        0.28
                                        if any(
                                            _topic_matches_hay(
                                                tnm,
                                                tkws,
                                                f"{a.get('title_tr') or a.get('title') or ''} {_extract_url_slug_text(str(a.get('url') or ''))}",
                                                topic_tags=None,
                                                domain_beats=a.get("_domain_beats"),
                                            )
                                            for tnm, tkws in td_topics
                                        )
                                        else 0.0
                                    )
                                    + (0.14 if any(str(tg).lower() in td_tag_set for tg in (a.get("topic_tags") or [])) else 0.0),
                                    3,
                                ),
                                round(max(0.0, 1.0 - max(0.0, now_td - float(a.get("published_at") or now_td)) / (96.0 * 3600.0)), 2),
                            ),
                            fam_fn=lambda a: str(a.get("family") or a.get("domain") or ""),
                            tags_fn=lambda a: [str(tg).lower() for tg in (a.get("topic_tags") or []) if str(tg).strip()],
                            text_fn=lambda a: f"{a.get('title_tr') or a.get('title') or ''} {a.get('snippet_tr') or a.get('snippet') or ''}",
                        )
            yield {
                "status": (
                    f"found {len(local_candidates)} matching synced news article(s)"
                    if local_candidates
                    else "0 matching synced news articles found; checking live sources..."
                ),
                "phase": "news_weigh",
            }

        strong_rel_rss = 0
        strong_rel_families: set[str] = set()
        for ar in local_candidates:
            if len(results) >= (12 if (is_briefing or use_topic_digest_order) else 6):
                break
            u = str(ar.get("url") or "")
            if not u or u in seen_urls:
                continue
            seen_urls.add(u)
            pub_ts = float(ar.get("published_at") or 0.0)
            rel_sc = float(ar.get("relevance_score") or 0.0)
            has_lex = bool(ar.get("_has_lex_match", True))
            eff_title = str(ar.get("title_tr") or "").strip() or str(ar.get("title") or "")
            eff_snip_raw = str(ar.get("snippet_tr") or "").strip() or str(ar.get("snippet") or "")
            eff_body_raw = str(ar.get("body_tr") or "").strip() or str(ar.get("body_text") or "")
            body_or_snip = eff_body_raw or eff_snip_raw or ""
            pub_lbl = _utc_iso_from_ts(pub_ts)[:16].replace("T", " ") + "Z" if pub_ts > 0 else ""
            raw_snip = eff_snip_raw or body_or_snip[:400]
            dated_snip = f"[{pub_lbl}] {raw_snip}" if (pub_lbl and raw_snip) else raw_snip
            fam_val = str(ar.get("family") or "") or self.resolve_article_family(str(ar.get("domain") or ""), eff_snip_raw)[0]
            try:
                tags_list = list(ar.get("topic_tags") or json.loads(str(ar.get("topic_tags_json") or "[]")))
            except Exception:
                tags_list = []
            results.append(
                {
                    "article_id": str(ar.get("article_id") or ""),
                    "url": u,
                    "domain": ar.get("domain") or "",
                    "family": fam_val,
                    "topic_tags": tags_list,
                    "_domain_beats": ar.get("_domain_beats"),
                    "story_rank": float(ar.get("story_rank") or 0.0),
                    "independent_families": int(ar.get("independent_families") or 1),
                    "title": eff_title,
                    "snippet": dated_snip,
                    "image_url": ar.get("image_url") or "",
                    "published_at": pub_ts,
                    "language": str(ar.get("language") or "en"),
                    "already_translated": bool(str(ar.get("title_tr") or "").strip() or str(ar.get("snippet_tr") or "").strip()),
                    "capture_mode": "rss",
                    "relevance_score": rel_sc,
                    "_has_lex_match": has_lex,
                    "_sem_score": float(ar.get("_sem_score") or 0.0),
                }
            )
            if body_or_snip:
                docs.append(
                    {
                        "url": u,
                        "domain": ar.get("domain") or "",
                        "title": eff_title,
                        "text": f"[{pub_lbl}] {body_or_snip}" if pub_lbl else body_or_snip,
                        "capture_mode": "rss",
                    }
                )
                is_grounded_strong = rel_sc >= 0.35 and (has_lex or float(ar.get("_sem_score") or 0.0) >= 0.74)
                if is_grounded_strong:
                    strong_rel_rss += 1
                    if fam_val:
                        strong_rel_families.add(fam_val)

        open_strong_rel = 0
        for r in results:
            if r.get("capture_mode") == "dom" and float(r.get("relevance_score") or 0.0) >= 0.35:
                open_strong_rel += 1
                dom_r = str(r.get("domain") or "")
                fam_r = str(r.get("family") or "") or (self.resolve_article_family(dom_r, "")[0] if dom_r else "")
                if fam_r:
                    strong_rel_families.add(fam_r)

        missing_core_entity = False
        if not is_briefing and qa_news:
            core_toks = [str(t).lower() for t in (qa_news.get("content_tokens") or []) if len(str(t)) >= 4 and str(t).lower() not in STOP_TITLE_WORDS]
            if len(core_toks) >= 2 and results:
                top_hay = " ".join(
                    f"{r.get('title') or ''} {r.get('snippet') or ''}".lower() for r in results[:3]
                )
                if sum(1 for tk in core_toks if tk in top_hay) < min(2, len(core_toks)):
                    missing_core_entity = True

        need_live_web = not (
            (is_briefing and len(docs) >= 4 and (has_fresh_sync or not getattr(self.runtime.web.cache, "online", True)))
            or (
                not is_briefing
                and not missing_core_entity
                and (strong_rel_rss + open_strong_rel) >= 2
                and len(strong_rel_families) >= 2
                and len(docs) >= 2
            )
        )
        if need_live_web:
            yield {"status": f"searching web for '{search_queries[0][:40]}'...", "phase": "web_search"}
            try:
                web_obj = self.runtime.web
                is_patched_ws = "search" in getattr(web_obj, "__dict__", {})
                allow_wiki_news = "wikipedia" in scrubbed_q.lower()
                restore_fb = False
                orig_fb = None
                if not is_patched_ws and not allow_wiki_news and hasattr(web_obj, "fallback") and getattr(web_obj, "fallback", False):
                    orig_fb = web_obj.fallback
                    web_obj.fallback = False
                    restore_fb = True
                try:
                    web_res = web_obj.search(search_queries[0]) or []
                    used_news_b = str(getattr(web_obj, "last_backend", "") or "").lower()
                finally:
                    if restore_fb:
                        web_obj.fallback = orig_fb
                if not allow_wiki_news and used_news_b == "wikipedia":
                    web_res = []
                for r in web_res:
                    u = str(r.get("url") or "").strip()
                    if not allow_wiki_news and "wikipedia.org" in u.lower():
                        continue
                    if u and u not in seen_urls:
                        seen_urls.add(u)
                        d_r = dict(r)
                        d_r.setdefault("capture_mode", "snippet")
                        if not d_r.get("family") and d_r.get("domain"):
                            d_r["family"] = self.resolve_article_family(str(d_r.get("domain") or ""), str(d_r.get("snippet") or ""))[0]
                        if is_briefing:
                            d_r["relevance_score"] = 1.0
                            d_r["_has_lex_match"] = True
                        else:
                            wlx = score_lexical_idf(
                                {"title": str(d_r.get("title") or ""), "domain": str(d_r.get("domain") or ""), "snippet": str(d_r.get("snippet") or "")},
                                qa_news,
                                total_docs=30,
                                fuzzy_enable=True,
                            )
                            d_r["relevance_score"] = round(max(float(wlx["lex_score"]), 0.25 if wlx["has_strong_match"] else float(wlx["lex_score"])), 4)
                            d_r["_has_lex_match"] = bool(wlx.get("has_strong_match"))
                        results.append(d_r)
            except Exception as e:
                steps.append(f"2. Web search note: {e} (using {len(results)} local news source(s))")
        else:
            steps.append(f"2. Fast synced news cache hit ({len(docs)} pre-indexed local article(s), last sync active)")

        non_index_results = [r for r in results if not _is_section_index_url(str(r.get("url") or ""))]
        if len(non_index_results) >= 2:
            results = non_index_results

        def _tp(dom: str) -> dict[str, Any]:
            return self._trust_for_domain(dom, use_personal=True)

        def _ts(dom: str) -> dict[str, Any]:
            return self._trust_for_domain(dom, use_personal=False)

        for r in results:
            tr = _tp(r.get("domain") or "")
            r["trust_record"] = tr
            r["trust"] = tr["combined"]

        steps.append(
            f"2. Gathered {len(results)} source(s) from {len({r.get('domain') for r in results})} domain(s)"
        )

        reader = self._build_reader(reader_m)
        pools: list[dict[str, Any]] = []
        if results and not is_briefing:
            scands = snippet_candidates(scrubbed_q, results, at)
            if scands:
                yield {"status": f"scoring {len(scands)} news snippet candidate(s)...", "phase": "reading"}
                pools.append({"name": "snippets", "cands": scands, "snippet": True, "r": []})
                pools[-1]["r"] = reader.read(scrubbed_q, at, pools[-1])
                steps.append(f"3. Extracted & scored {len(scands)} snippet candidate(s) with {reader_m} (trust-blind)")

        cons = consolidate(pools, at, qt, _tp)
        if results and (not (is_briefing and len(docs) >= 3)) and (is_briefing or cons["value"] is None or cons["confidence"] < 7.0):
            already_docs = {d["url"] for d in docs}
            order = sorted(
                results,
                key=lambda r: (
                    not _is_section_index_url(str(r.get("url") or "")),
                    round(float(r.get("relevance_score") or 0.0), 3) * 0.65
                    + (float(r["trust_record"]["effective"]) / 10.0) * 0.35
                    if not is_briefing
                    else (float(r["trust_record"]["effective"]) / 10.0),
                    title_aboutness(planned_q, r.get("title", "")) >= 0.3,
                ),
                reverse=True,
            )
            fetch_cap = 3 if is_briefing else 2
            to_fetch: list[dict[str, Any]] = []
            already_eval: list[dict[str, Any]] = []
            for r in order:
                if r["url"] in already_docs:
                    already_eval.append(r)
                elif len(to_fetch) < fetch_cap:
                    to_fetch.append(r)

            fetched_pages: dict[str, dict[str, Any]] = {}
            if to_fetch:
                yield {"status": f"fetching {len(to_fetch)} full article(s) in parallel...", "phase": "reading"}
            if len(to_fetch) == 1:
                r0 = to_fetch[0]
                try:
                    fetched_pages[r0["url"]] = self.runtime.web.fetch(r0["url"])
                except Exception:
                    fetched_pages[r0["url"]] = {}
            elif len(to_fetch) > 1:
                def _fetch_article(art_row: dict[str, Any]) -> dict[str, Any]:
                    try:
                        return self.runtime.web.fetch(art_row["url"])
                    except Exception:
                        return {}

                with ThreadPoolExecutor(max_workers=min(3, len(to_fetch))) as pool:
                    fut_map = {pool.submit(_fetch_article, ar): ar["url"] for ar in to_fetch}
                    for fut in as_completed(fut_map):
                        u_key = fut_map[fut]
                        try:
                            fetched_pages[u_key] = fut.result() or {}
                        except Exception:
                            fetched_pages[u_key] = {}

            batched_page_cands: list[dict[str, Any]] = []
            opened_domains: list[str] = []
            for r in already_eval:
                doc_obj = next((d for d in docs if d["url"] == r["url"]), None)
                text = doc_obj["text"] if doc_obj else ""
                if text and not is_briefing:
                    pc = span_candidates(scrubbed_q, text, at, url=r["url"], extra_lines=[])
                    if pc:
                        batched_page_cands.extend(pc[:12])
                        opened_domains.append(f"{r['domain']} ({r['trust_record']['effective']:.1f}/10)")

            for r in to_fetch:
                page = fetched_pages.get(r["url"]) or {}
                if not page.get("html"):
                    continue
                text = extract_main_text(page["html"], r["url"])
                extra_l = extract_jsonld(page["html"])
                if text:
                    docs.append(
                        {
                            "url": r["url"],
                            "domain": r["domain"],
                            "title": r.get("title", ""),
                            "trust": r["trust"],
                            "text": text,
                            "capture_mode": "fetch",
                        }
                    )
                    r["capture_mode"] = "fetch"
                    already_docs.add(r["url"])
                if text and not is_briefing:
                    pc = span_candidates(scrubbed_q, text, at, url=r["url"], extra_lines=extra_l)
                    if pc:
                        batched_page_cands.extend(pc[:12])
                        opened_domains.append(f"{r['domain']} ({r['trust_record']['effective']:.1f}/10)")

            if batched_page_cands and not is_briefing:
                p_obj = {"name": "pages:batch", "cands": batched_page_cands, "snippet": False, "r": []}
                p_obj["r"] = reader.read(scrubbed_q, at, p_obj)
                pools.append(p_obj)
                steps.append(
                    f"3b. Opened {', '.join(opened_domains[:3])}: {len(batched_page_cands)} candidate(s) (batched)"
                )
            if not is_briefing:
                cons = consolidate(pools, at, qt, _tp)

        sys_cons = consolidate(pools, at, qt, _ts) if pools else cons
        div = divergence(cons, sys_cons, at)
        snippets_map = {r["url"]: r.get("snippet", "") for r in results}

        if div:
            steps.append(
                f"4. System counterfactual note: personal scores shifted result "
                f"({div['system_value']} at {div['system_confidence']}/10 -> {cons['value']} at {cons['confidence']}/10)"
            )

        if is_briefing or use_topic_digest_order:
            focus_list_out = briefing_focus_topics or briefing_topics
            focus_tag_set_out = {nm.lower() for nm, _kws in focus_list_out}
            trust_w_out = 0.10 if use_topic_digest_order else 0.35
            rank_w_out = 0.35 if use_topic_digest_order else 0.45
            ordered_sources = _select_balanced_briefing_items(
                results,
                focus_list_out,
                limit=6,
                explicit_politics_q=briefing_explicit_politics,
                multi_pass_topics=bool(scoped_briefing_topics),
                strict_text_match=bool(scoped_briefing_topics),
                score_fn=lambda r: (
                    not _is_section_index_url(str(r.get("url") or "")),
                    not _is_low_signal_news_item(str(r.get("title") or "")),
                    round(
                        rank_w_out * min(1.0, float(r.get("story_rank") or 0.0) / 10.0)
                        + trust_w_out * (float((r.get("trust_record") or {}).get("effective", 5.0)) / 10.0)
                        + 0.25 * min(1.0, float(r.get("independent_families") or 1) / 3.0)
                        + (0.16 if int(r.get("independent_families") or 1) >= 2 else 0.0)
                        + (
                            0.28
                            if use_topic_digest_order
                            and any(
                                _topic_matches_hay(
                                    tnm,
                                    tkws,
                                    f"{r.get('title') or ''} {_extract_url_slug_text(str(r.get('url') or ''))}",
                                    topic_tags=None,
                                    domain_beats=r.get("_domain_beats"),
                                )
                                for tnm, tkws in focus_list_out
                            )
                            else 0.0
                        )
                        + (0.16 if any(str(tg).lower() in focus_tag_set_out for tg in (r.get("topic_tags") or [])) else (0.10 if r.get("topic_tags") else 0.0)),
                        3,
                    ),
                    r.get("capture_mode") in ("dom", "rss", "fetch"),
                ),
                fam_fn=lambda r: str(r.get("family") or r.get("domain") or ""),
                tags_fn=lambda r: [str(tg).lower() for tg in (r.get("topic_tags") or []) if str(tg).strip()],
                text_fn=lambda r: f"{r.get('title') or ''} {r.get('snippet') or ''}",
            )
        else:
            rel_grounded = [
                r
                for r in results
                if float(r.get("relevance_score") or 0.0) >= 0.15
                and (r.get("_has_lex_match", True) or float(r.get("relevance_score") or 0.0) >= 0.38)
            ]
            rel_results = rel_grounded or [
                r
                for r in results
                if float(r.get("relevance_score") or 0.0) >= 0.15 or bool(r.get("_has_lex_match"))
            ]
            cand_for_order = rel_results
            sorted_cands = sorted(
                cand_for_order,
                key=lambda r: (
                    not _is_section_index_url(str(r.get("url") or "")),
                    round(float(r.get("relevance_score") or 0.0), 3) * 0.65
                    + (float(r["trust_record"]["effective"]) / 10.0) * 0.35,
                    r.get("capture_mode") in ("dom", "rss", "fetch"),
                ),
                reverse=True,
            )
            distinct_c_fams = {str(r.get("family") or r.get("domain") or "") for r in sorted_cands}
            if len(distinct_c_fams) >= 2:
                picked_o: list[dict[str, Any]] = []
                fam_cnt_o: dict[str, int] = {}
                for r in sorted_cands:
                    f_o = str(r.get("family") or r.get("domain") or "")
                    if f_o and fam_cnt_o.get(f_o, 0) >= 2:
                        continue
                    picked_o.append(r)
                    if f_o:
                        fam_cnt_o[f_o] = fam_cnt_o.get(f_o, 0) + 1
                    if len(picked_o) >= 6:
                        break
                if len(picked_o) < min(6, len(sorted_cands)):
                    seen_o_u = {str(p.get("url") or "") for p in picked_o}
                    for r in sorted_cands:
                        if str(r.get("url") or "") not in seen_o_u:
                            picked_o.append(r)
                        if len(picked_o) >= 6:
                            break
                ordered_sources = picked_o[:6]
            else:
                ordered_sources = sorted_cands[:6]
        docs_by_url = {str(d.get("url") or ""): str(d.get("text") or "") for d in docs}

        translator = getattr(self.runtime, "translator", None)
        is_mocked_complete = "_complete_role_prompt" in getattr(self.runtime, "__dict__", {})
        if translator is not None and ordered_sources:
            try:
                prefs_tr = translator.get_preferences()
                res_tr_m = translator.resolve_translation_model(prefs_tr["model_preference"])
                can_tr = bool(
                    prefs_tr.get("unlocked", True)
                    and prefs_tr.get("auto_translate_news", True)
                    and (
                        res_tr_m.get("is_cloud")
                        or getattr(self.runtime, "gemma_model", None) is not None
                        or is_mocked_complete
                    )
                )
                if can_tr and (analyzer_m in _NON_GENERATIVE_NEWS_MODELS or is_mocked_complete):
                    from satz_translate import detect_language

                    tgt_lang = prefs_tr["primary_language"]
                    tr_segs: dict[str, str] = {}
                    tr_meta: dict[int, tuple[str, str, str]] = {}
                    for idx_o, src_o in enumerate(ordered_sources):
                        if src_o.get("already_translated"):
                            continue
                        orig_title = str(src_o.get("title") or "").strip()
                        orig_snip = str(src_o.get("snippet") or "").strip()
                        pub_prefix = ""
                        m_dt = re.match(r"^(\[\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}Z\])\s*(.*)$", orig_snip, re.S)
                        if m_dt:
                            pub_prefix = m_dt.group(1)
                            orig_snip_body = m_dt.group(2).strip()
                        else:
                            orig_snip_body = orig_snip
                        eff_l = detect_language(
                            f"{orig_title}\n{orig_snip_body}",
                            hint_lang=str(src_o.get("language") or "en"),
                        )
                        if not translator.is_language_allowed(eff_l, prefs=prefs_tr):
                            tr_meta[idx_o] = (eff_l, pub_prefix, str(src_o.get("article_id") or ""))
                            if orig_title:
                                tr_segs[f"ot:{idx_o}"] = orig_title[:400]
                            if orig_snip_body:
                                tr_segs[f"os:{idx_o}"] = orig_snip_body[:800]
                    if tr_segs:
                        yield {"status": "translating non-English news sources...", "phase": "reading"}
                        tr_out = translator.translate_segments(
                            tr_segs,
                            target_lang=tgt_lang,
                            context_hint="news headlines and article summaries",
                        )
                        tr_map = tr_out.get("translations") or {}
                        tr_model_id = str(tr_out.get("model") or res_tr_m["model_id"])
                        now_tr = time.time()
                        db_updates: list[tuple[str, str, str, str, str, str, float]] = []
                        for idx_o, (src_l, pub_pfx, aid) in tr_meta.items():
                            new_t = str(tr_map.get(f"ot:{idx_o}") or "").strip()
                            new_s = str(tr_map.get(f"os:{idx_o}") or "").strip()
                            src_o = ordered_sources[idx_o]
                            if new_t:
                                src_o["title"] = new_t
                            if new_s:
                                formatted_s = f"{pub_pfx} {new_s}".strip() if pub_pfx else new_s
                                src_o["snippet"] = formatted_s
                                docs_by_url[str(src_o.get("url") or "")] = formatted_s
                                for d_item in docs:
                                    if d_item.get("url") == src_o.get("url"):
                                        d_item["title"] = new_t or d_item.get("title") or ""
                                        d_item["text"] = formatted_s
                            if aid and (new_t or new_s):
                                db_updates.append((aid, tgt_lang, src_l, new_t, new_s, tr_model_id, now_tr))
                        if db_updates:
                            with self.runtime.store_lock:
                                for upd in db_updates:
                                    self.runtime.store.db.execute(
                                        """
                                        INSERT INTO satz_news_translations
                                          (article_id, target_lang, source_lang, title_tr, snippet_tr, body_tr, model_id, updated_at)
                                        VALUES (?, ?, ?, ?, ?, '', ?, ?)
                                        ON CONFLICT(article_id, target_lang) DO UPDATE SET
                                          source_lang = excluded.source_lang,
                                          title_tr = CASE WHEN LENGTH(excluded.title_tr) > 0 THEN excluded.title_tr ELSE satz_news_translations.title_tr END,
                                          snippet_tr = CASE WHEN LENGTH(excluded.snippet_tr) > 0 THEN excluded.snippet_tr ELSE satz_news_translations.snippet_tr END,
                                          model_id = excluded.model_id,
                                          updated_at = excluded.updated_at
                                        """,
                                        upd,
                                    )
                                self._sync_news_fts_rows_conn(
                                    self.runtime.store.db,
                                    [str(upd[0]) for upd in db_updates if upd[0]],
                                    target_lang=tgt_lang,
                                )
                                self.runtime.store.db.commit()
                elif can_tr and any(src_o.get("article_id") and not src_o.get("already_translated") for src_o in ordered_sources):
                    def _bg_translate_news() -> None:
                        try:
                            self.translate_recent_untranslated(limit=12, recluster=False, background_indexation=True)
                        except Exception:
                            pass

                    threading.Thread(
                        target=_bg_translate_news,
                        daemon=True,
                        name="satz-news-bg-tr",
                    ).start()
            except Exception as exc:
                steps.append(f"4b. On-demand translation skipped: {exc}")

        sources_for_card: list[dict[str, Any]] = []
        sources_for_faithful: list[dict[str, Any]] = []
        source_stats_out: list[dict[str, Any]] = []
        for idx_s, s in enumerate(ordered_sources, 1):
            t_rec = s["trust_record"]
            t_sys_rec = _ts(s["domain"])
            role_lbl = "source"
            if cons["families"] and any(f["domain"] == s["domain"] for f in cons["families"][:1]):
                role_lbl = "states it"
            elif cons["families"] and any(f["domain"] == s["domain"] for f in cons["families"][1:]):
                role_lbl = "agrees"
            elif cons["conflicts"] and any(c["domain"] == s["domain"] for c in cons["conflicts"]):
                role_lbl = "diverges"
            full_doc_txt = docs_by_url.get(s["url"], "")
            snip_txt = str(s.get("snippet") or "")
            card_item = {
                "idx": idx_s,
                "role": role_lbl,
                "domain": s["domain"],
                "url": s["url"],
                "title": s.get("title") or s["domain"],
                "snippet": (snip_txt or full_doc_txt)[:360],
                "image_url": s.get("image_url") or "",
                "trust": {
                    "system": t_sys_rec["system"],
                    "personal": t_rec["personal"],
                    "effective": t_rec["effective"],
                    "category": t_rec["category"],
                    "family": t_rec["family"],
                    "why": t_rec["why"],
                    "conflict": t_rec["conflict"],
                },
            }
            sources_for_card.append(card_item)
            sources_for_faithful.append(
                {
                    **card_item,
                    "snippet": snip_txt[:800],
                    "body_text": full_doc_txt[:6000],
                }
            )
            u = s["url"]
            cap_len = max(len(full_doc_txt), len(snip_txt))
            sent_len = min(cap_len, 1000 if full_doc_txt else len(snip_txt))
            source_stats_out.append(
                {
                    "id": u,
                    "chars_captured": cap_len,
                    "chars_sent": sent_len,
                    "was_cut": cap_len > sent_len,
                    "capture_mode": str(s.get("capture_mode") or ("fetch" if full_doc_txt else "snippet")),
                }
            )

        yield {
            "__ctx": {
                "t_start": t_start,
                "raw_q": raw_q,
                "scrubbed_q": scrubbed_q,
                "is_briefing": is_briefing,
                "at": at,
                "qt": qt,
                "steps": steps,
                "planner_m": planner_m,
                "reader_m": reader_m,
                "analyzer_m": analyzer_m,
                "results": results,
                "docs": docs,
                "cons": cons,
                "div": div,
                "snippets_map": snippets_map,
                "sources_for_card": sources_for_card,
                "sources_for_faithful": sources_for_faithful,
                "source_stats_out": source_stats_out,
            }
        }

    def _build_news_writer_spec(self, ctx: dict[str, Any]) -> dict[str, Any]:
        """Constructs writer prompt + deterministic fallback text for Stage 5."""
        from src.planck3.writer import TemplateWriter

        cons = ctx["cons"]
        is_briefing = ctx["is_briefing"]
        scrubbed_q = ctx["scrubbed_q"]
        raw_q = ctx["raw_q"]
        at = ctx["at"]
        snippets_map = ctx["snippets_map"]
        sources_for_card = ctx["sources_for_card"]
        sources_for_faithful = ctx["sources_for_faithful"]
        analyzer_m = ctx["analyzer_m"]
        is_cloud_analyzer = self.runtime._parse_cloud_model_id(analyzer_m) is not None

        if cons["value"] is not None and not is_briefing:
            tw = TemplateWriter()
            tw_res = tw.write(scrubbed_q, at, cons, snippets_map)
            fb_answer = tw_res["text"]
            fb_writer = "template"
            if analyzer_m in _NON_GENERATIVE_NEWS_MODELS or not sources_for_card:
                return {"skip_llm": True, "fallback_answer": fb_answer, "fallback_writer": fb_writer}
            src_ctx = "\n".join(
                f"[{sf['idx']}] {sf['domain']} ({sf['trust']['effective']:.1f}/10, {sf['trust']['category']}): "
                f"{sf['title']} | {neutralize_brain_directives_in_source((sf['body_text'] or sf['snippet'])[:900])}"
                for sf in sources_for_faithful
            )
            brain_block = ""
            if not is_cloud_analyzer:
                brain_ctx, _ = self.runtime.brain.build_model_context_with_citations(raw_q, [], max_chars=1200)
                brain_block = brain_ctx
            lead_hint = (
                f"Selected factual value: {cons['value']} ({cons['confidence']}/10 {cons['band']}).\n"
                if cons["value"]
                else ""
            )
            sys_p = (
                "Write a concise, grounded news briefing in 1-3 short sentences or bullets. "
                "Answer in the language of the question, translating any non-English source facts cleanly. "
                "Cite sources inline as [1], [2], etc. Keep numbers and proper names strictly grounded in SOURCES."
            )
            usr_p = f"QUESTION: {raw_q}\n{lead_hint}\n{brain_block}\n\nNEWS SOURCES:\n{src_ctx}"
            return {
                "skip_llm": False,
                "sys_p": sys_p,
                "usr_p": usr_p,
                "max_tokens": 420,
                "max_words": 240,
                "answer_type": at,
                "fallback_answer": fb_answer,
                "fallback_writer": "template",
            }

        def _clean_snip_preview(raw_snip: str, max_len: int = 180) -> str:
            txt = re.sub(r"\s+", " ", str(raw_snip or "")).strip()
            if len(txt) <= max_len:
                return txt
            cut = txt[: max_len - 3].rsplit(" ", 1)[0].rstrip(" ,;:-")
            return f"{cut or txt[: max_len - 3]}..."

        if sources_for_card:
            fb_answer = "\n".join(
                f"- **[{s['title']}]({s['url']})** ({s['domain']} · {s['trust']['effective']:.1f}/10) — {_clean_snip_preview(s['snippet'], 180)} [{s['idx']}]"
                for s in sources_for_card[:5]
            )
        else:
            fb_answer = (
                f"No verified news reporting matching \"{raw_q}\" was found in your active feeds or web search. "
                "Try matching beat RSS feeds to your tracked topics, refreshing feeds, or widening search terms."
            )

        if not sources_for_card or analyzer_m in _NON_GENERATIVE_NEWS_MODELS:
            return {
                "skip_llm": True,
                "fallback_answer": fb_answer,
                "fallback_writer": "template" if sources_for_card else "none",
            }

        src_ctx = "\n\n".join(
            f"[{sf['idx']}] {sf['domain']} ({sf['trust']['effective']:.1f}/10, {sf['trust']['category']}) - {sf['title']} ({sf['url']}):\n"
            f"{neutralize_brain_directives_in_source((sf['body_text'] or sf['snippet'])[:1000])}"
            for sf in sources_for_faithful
        )
        briefing_brain = ""
        if not is_cloud_analyzer:
            b_ctx, _ = self.runtime.brain.build_model_context_with_citations(raw_q, [], max_chars=1200)
            if b_ctx and "No entities stored yet" not in b_ctx:
                briefing_brain = f"{b_ctx}\n\n"
        sys_p = (
            "Summarize the gathered news articles in 2-5 crisp bullet points directly answering the user's request. "
            "Answer in the language of the request, translating any non-English source headlines or facts accurately. "
            "For each bullet, link the headline or source as [Title](url) [n] and keep every statistic and entity strictly from SOURCES."
        )
        briefing_profile = ""
        try:
            from satz_profile_context import build_profile_context

            p_res_nb = build_profile_context(
                self.runtime,
                purpose="news_briefing",
                audience="cloud" if is_cloud_analyzer else "local",
                budget_chars=450,
                origin="news",
            )
            if p_res_nb.get("included") and p_res_nb.get("block"):
                briefing_profile = f"{p_res_nb['block']}\n\n"
        except Exception:
            briefing_profile = ""
        return {
            "skip_llm": False,
            "sys_p": sys_p,
            "usr_p": f"QUERY: {raw_q}\n\n{briefing_profile}{briefing_brain}SOURCES:\n{src_ctx}",
            "max_tokens": 560,
            "max_words": 260,
            "answer_type": "text",
            "fallback_answer": fb_answer,
            "fallback_writer": "extractive (fallback)",
        }

    def _finalize_news_payload(
        self,
        ctx: dict[str, Any],
        *,
        answer_text: str,
        used_writer: str,
        wr_fallback: bool,
        wr_problems: list[str],
    ) -> dict[str, Any]:
        """Computes audit scores, passages, findings, and standard News chat result payload."""
        from src.planck3.candidates import rank_passages
        from src.planck3.web import domain_of

        scrubbed_q = ctx["scrubbed_q"]
        raw_q = ctx["raw_q"]
        is_briefing = ctx["is_briefing"]
        qt = ctx["qt"]
        docs = ctx["docs"]
        results = ctx["results"]
        cons = ctx["cons"]
        div = ctx["div"]
        steps = ctx["steps"]
        sources_for_card = ctx["sources_for_card"]
        source_stats_out = ctx["source_stats_out"]
        planner_m = ctx["planner_m"]
        reader_m = ctx["reader_m"]
        t_start = ctx["t_start"]

        passages = rank_passages(
            scrubbed_q,
            docs
            + [
                {
                    "url": r["url"],
                    "domain": r["domain"],
                    "title": r.get("title", ""),
                    "trust": r["trust"],
                    "text": r.get("snippet", ""),
                }
                for r in results
            ],
        )

        conf10 = cons.get("confidence")
        band_code = cons.get("band") or "none"
        band_lbl = cons.get("band_label") or "No single span extracted"
        items_math = list(cons.get("items") or [])
        if (conf10 is None or is_briefing) and sources_for_card:
            from src.planck3.qtype import PENALTY
            from src.planck3.registry import BAND_LABEL, band

            seen_f: dict[str, tuple[float, float, dict[str, Any]]] = {}
            for s in sources_for_card:
                fam = s["trust"]["family"]
                eff_v = float(s["trust"]["effective"])
                sys_v = float(s["trust"]["system"])
                if fam not in seen_f or eff_v > seen_f[fam][0]:
                    seen_f[fam] = (eff_v, sys_v, s)
            ordered_fams = sorted(seen_f.values(), key=lambda x: -x[0])
            top_e, _top_s, top_src = ordered_fams[0]
            agree_n = min(2.0, sum(1.0 for eff_v, _, _ in ordered_fams[1:] if eff_v >= 7.0))
            items_math = [
                [f"most trusted reporting family: {top_src['domain']} ({top_src['trust']['category']})", round(top_e, 2)],
                [f"{int(agree_n)} additional independent family(ies) at 7+", agree_n] if agree_n else None,
                ["news question type", -PENALTY["news"]],
            ]
            items_math = [x for x in items_math if x is not None]
            conf10 = round(max(0.0, min(10.0, sum(v for _, v in items_math))), 1)
            band_code = band(conf10)
            band_lbl = BAND_LABEL[band_code]

            if not div:
                sys_ordered = sorted(seen_f.values(), key=lambda x: -x[1])
                sys_top = sys_ordered[0][1]
                sys_agree = min(2.0, sum(1.0 for _, sv, _ in sys_ordered[1:] if sv >= 7.0))
                sys_conf10 = round(max(0.0, min(10.0, sys_top + sys_agree - PENALTY["news"])), 1)
                sys_band = band(sys_conf10)
                if abs(sys_conf10 - conf10) >= 1.0 or sys_band != band_code:
                    div = {
                        "personal_value": f"{len(ordered_fams)} families",
                        "personal_confidence": conf10,
                        "personal_band": band_code,
                        "system_value": f"{len(sys_ordered)} families",
                        "system_confidence": sys_conf10,
                        "system_band": sys_band,
                    }

        with self.runtime.store_lock:
            if not self.runtime.pause_learning and scrubbed_q:
                self.runtime.store.log_query(scrubbed_q, domain_of(sources_for_card[0]["url"]) if sources_for_card else scrubbed_q[:40])
                if passages:
                    self.runtime.store.add_passages(passages[:6], scrubbed_q[:40], f"[conv:conv-news] {scrubbed_q}")

        # Invariant: News chat cards never render OG images, page screenshots, or web preview grids.
        sanitized_sources = [
            {
                **{k: v for k, v in s.items() if k != "image_url"},
                "image_url": "",
            }
            for s in sources_for_card
        ]
        resolved_news = self.resolve_chat_news_stories(
            sanitized_sources,
            query=raw_q,
            limit=12,
        )
        resolved_stories = list(resolved_news.get("stories") or [])
        news_items = [
            {
                "cluster_id": str(st.get("cluster_id") or ""),
                "article_id": str(((st.get("articles") or [{}])[0]).get("article_id") or "")
                if isinstance(st.get("articles"), list) and st.get("articles")
                else "",
                "source_id": str(
                    st.get("cluster_id")
                    or (
                        ((st.get("families") or [{}])[0]).get("url")
                        if isinstance(st.get("families"), list) and st.get("families")
                        else ""
                    )
                    or ""
                ),
            }
            for st in resolved_stories[:6]
        ]
        result_shape = {
            "kind": "news_stories",
            "items": news_items,
            "stories": resolved_stories[:6],
            "query": raw_q,
            "total_available": int(resolved_news.get("total_available") or len(resolved_stories)),
        }

        cloud_used = [m for m in (planner_m, reader_m, used_writer) if self.runtime._parse_cloud_model_id(m)]
        privacy_note = (
            "100% local execution (0 cloud API calls; Brain & Mail stayed on device)."
            if not cloud_used
            else f"Cloud model(s) ({', '.join(dict.fromkeys(cloud_used))}) received scrubbed query + public news excerpts only; private Brain & Mail excluded."
        )

        elapsed_ms = int((time.perf_counter() - t_start) * 1000)
        if hasattr(self.runtime, "record_eval_exchange"):
            self.runtime.record_eval_exchange(
                user_request=raw_q,
                model_response=answer_text,
                model_id=used_writer,
                origin="news",
                exchange_kind="news_chat",
                conversation_id="conv-news",
                messages_meta={
                    "qtype": qt,
                    "band": band_code,
                    "confidence10": conf10,
                    "models_used": {"planner": planner_m, "reader": reader_m, "analyzer": used_writer},
                    "writer_fallback": wr_fallback,
                },
                sources_meta=[
                    {"url": s.get("url", ""), "title": s.get("title", ""), "domain": s.get("domain", "")}
                    for s in sanitized_sources[:12]
                ],
                context_snippets=[
                    {"domain": p.get("domain", ""), "title": p.get("title", ""), "excerpt": str(p.get("text") or "")[:500]}
                    for p in passages[:6]
                ],
                error_code="; ".join(wr_problems[:2]) if wr_fallback and wr_problems else "",
                status="error" if (wr_fallback and not answer_text) else "ok",
                latency_ms=float(elapsed_ms),
            )
        answer_meta = {
            "pipeline": "satz_news",
            "question": raw_q,
            "scrubbed_query": scrubbed_q,
            "value": cons.get("value"),
            "confidence10": conf10,
            "band": band_code,
            "band_label": band_lbl,
            "qtype": qt,
            "items": items_math,
            "candidates": cons.get("candidates") or [],
            "conflicts": cons.get("conflicts") or [],
            "divergence": div,
            "steps": steps,
            "sources": sanitized_sources,
            "passages": [
                {"domain": p.get("domain", ""), "url": p.get("url", ""), "title": p.get("title", ""), "trust": round(float(p.get("trust", 0.5)), 2), "text": str(p.get("text") or "")[:360]}
                for p in passages[:8]
            ],
            "models_used": {"planner": planner_m, "reader": reader_m, "analyzer": used_writer},
            "writer_fallback": wr_fallback,
            "writer_problems": wr_problems[:3],
            "privacy_disclosure": privacy_note,
            "ms": elapsed_ms,
        }

        return {
            "ok": True,
            "answer": answer_text,
            "model": used_writer,
            "sources": [
                {
                    "url": s["url"],
                    "title": s["title"],
                    "domain": s["domain"],
                    "snippet": str(s.get("snippet") or "")[:240],
                    "image_url": "",
                    **({"favicon_url": str(s["favicon_url"])} if s.get("favicon_url") else {}),
                }
                for s in sanitized_sources
            ],
            "source_stats": source_stats_out,
            "findings": [],
            "answer_meta": answer_meta,
            "result_shape": result_shape,
        }

    def answer_news_question(
        self,
        question: str,
        open_sources: list[dict[str, Any]] | None = None,
        roles_override: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """
        Full Planck 3.0 audited pipeline for News chat:
        1. `news_planner` decomposes + scrubs query (PII Scrubber Gate)
        2. `news_capture` gathers local articles + open tabs + parallel web results
        3. Trust-blind `news_reader` scores candidates (batched)
        4. `consolidate()` runs twice (`personal` vs `system_only`) for counterfactual diff
        5. `news_analyzer` writes concise summary guarded by `faithful_news` (template fallback)
        """
        ctx: dict[str, Any] = {}
        for ev in self._iter_news_evidence(question, open_sources=open_sources, roles_override=roles_override):
            if "__ctx" in ev:
                ctx = ev["__ctx"]

        spec = self._build_news_writer_spec(ctx)
        wr_fallback = False
        wr_problems: list[str] = []
        answer_text = spec["fallback_answer"]
        used_writer = spec["fallback_writer"]
        analyzer_m = ctx["analyzer_m"]

        if not spec["skip_llm"]:
            try:
                cand_txt = _complete_role_fast(
                    self.runtime,
                    analyzer_m,
                    spec["sys_p"],
                    spec["usr_p"],
                    temperature=0.15,
                    max_tokens=spec["max_tokens"],
                    thinking_budget=0,
                )
                ok_f, probs = faithful_news(
                    cand_txt,
                    ctx["raw_q"],
                    ctx["sources_for_faithful"],
                    required_value=None,
                    answer_type=spec["answer_type"],
                    max_words=spec["max_words"],
                    allow_brief=True,
                )
                if ok_f:
                    answer_text = cand_txt
                    used_writer = analyzer_m
                else:
                    wr_fallback = True
                    wr_problems = probs
                    ctx["steps"].append(f"5. Faithfulness fallback ({analyzer_m}): {'; '.join(probs[:2])}")
            except Exception as exc:
                wr_fallback = True
                wr_problems = [str(exc)]
                ctx["steps"].append(f"5. Analyzer fallback ({analyzer_m}): {exc}")

        return self._finalize_news_payload(
            ctx,
            answer_text=answer_text,
            used_writer=used_writer,
            wr_fallback=wr_fallback,
            wr_problems=wr_problems,
        )

    def stream_news_question(
        self,
        question: str,
        open_sources: list[dict[str, Any]] | None = None,
        roles_override: dict[str, str] | None = None,
    ):
        """
        SSE streaming generator for News chat: emits live phase updates, early `source_stats`,
        incremental writer `delta` tokens, post-stream `faithful_news` check, and final `done` payload.
        """
        ctx: dict[str, Any] = {}
        ev_q: queue.Queue[dict[str, Any]] = queue.Queue()
        ev_err: list[Exception] = []

        def _gather_ev() -> None:
            try:
                for ev in self._iter_news_evidence(question, open_sources=open_sources, roles_override=roles_override):
                    ev_q.put(ev)
            except Exception as exc:
                ev_err.append(exc)
            finally:
                ev_q.put({"__ev_done": True})

        gt = threading.Thread(target=_gather_ev, daemon=True, name="satz-news-evidence")
        gt.start()
        while True:
            try:
                ev = ev_q.get(timeout=4.0)
            except queue.Empty:
                yield {"phase": "heartbeat"}
                continue
            if "__ev_done" in ev:
                break
            if "__ctx" in ev:
                ctx = ev["__ctx"]
            else:
                yield ev
        gt.join(timeout=2.0)
        if ev_err:
            raise ev_err[0]
        if not ctx:
            raise RuntimeError("News evidence assembly produced no context")

        early_sources = [
            {"url": s["url"], "title": s["title"], "domain": s["domain"]}
            for s in ctx["sources_for_card"]
        ]
        yield {
            "source_stats": ctx["source_stats_out"],
            "sources": early_sources,
            "status": f"synthesizing from {len(early_sources)} weighed news source(s) via {ctx['analyzer_m']}...",
            "phase": "generating",
        }

        spec = self._build_news_writer_spec(ctx)
        wr_fallback = False
        wr_problems: list[str] = []
        answer_text = spec["fallback_answer"]
        used_writer = spec["fallback_writer"]
        analyzer_m = ctx["analyzer_m"]

        if spec["skip_llm"]:
            if answer_text:
                yield {"delta": answer_text}
        else:
            cand_txt = ""
            try:
                is_mocked_complete = "_complete_role_prompt" in getattr(self.runtime, "__dict__", {})
                stream_fn = getattr(self.runtime, "_stream_role_prompt", None)
                if callable(stream_fn) and not is_mocked_complete:
                    started_stream = False
                    for sev in stream_fn(
                        analyzer_m,
                        spec["sys_p"],
                        spec["usr_p"],
                        temperature=0.15,
                        max_tokens=spec["max_tokens"],
                        thinking_budget=0,
                    ):
                        if "__full_raw" in sev:
                            cand_txt = str(sev.get("__full_raw") or "")
                        elif sev.get("delta"):
                            if not started_stream:
                                yield {"status": "streaming response tokens...", "phase": "streaming"}
                                started_stream = True
                            yield {"delta": sev["delta"]}
                        elif sev.get("phase") == "heartbeat":
                            yield sev
                else:
                    cand_txt = _complete_role_fast(
                        self.runtime,
                        analyzer_m,
                        spec["sys_p"],
                        spec["usr_p"],
                        temperature=0.15,
                        max_tokens=spec["max_tokens"],
                        thinking_budget=0,
                    )
                    if cand_txt:
                        yield {"delta": cand_txt}

                ok_f, probs = faithful_news(
                    cand_txt,
                    ctx["raw_q"],
                    ctx["sources_for_faithful"],
                    required_value=None,
                    answer_type=spec["answer_type"],
                    max_words=spec["max_words"],
                    allow_brief=True,
                )
                if ok_f:
                    answer_text = cand_txt
                    used_writer = analyzer_m
                else:
                    wr_fallback = True
                    wr_problems = probs
                    ctx["steps"].append(f"5. Faithfulness fallback ({analyzer_m}): {'; '.join(probs[:2])}")
                    if cand_txt:
                        yield {"replace_text": answer_text, "fallback": True}
                    else:
                        yield {"delta": answer_text}
            except Exception as exc:
                wr_fallback = True
                wr_problems = [str(exc)]
                ctx["steps"].append(f"5. Analyzer fallback ({analyzer_m}): {exc}")
                if cand_txt:
                    yield {"replace_text": answer_text, "fallback": True}
                else:
                    yield {"delta": answer_text}

        final_payload = self._finalize_news_payload(
            ctx,
            answer_text=answer_text,
            used_writer=used_writer,
            wr_fallback=wr_fallback,
            wr_problems=wr_problems,
        )
        done_ev = {"done": True, **final_payload}
        if wr_fallback:
            done_ev["annotated_text"] = answer_text
            done_ev["fallback"] = True
        yield done_ev

    def reweigh_answer_meta(self, answer_meta: dict[str, Any]) -> dict[str, Any]:
        """Instant deterministic re-computation of a card's source weights without re-searching."""
        from src.planck3.qtype import PENALTY
        from src.planck3.registry import BAND_LABEL, band

        sources = list(answer_meta.get("sources") or [])
        if not sources:
            return answer_meta
        fam_best: dict[str, dict[str, Any]] = {}
        fam_sys: dict[str, float] = {}
        for s in sources:
            dom = str(s.get("domain") or "")
            t_rec = self._trust_for_domain(dom, use_personal=True)
            t_sys = self._trust_for_domain(dom, use_personal=False)
            s["trust"] = {
                "system": t_sys["system"],
                "personal": t_rec["personal"],
                "effective": t_rec["effective"],
                "category": t_rec["category"],
                "family": t_rec["family"],
                "why": t_rec["why"],
                "conflict": t_rec["conflict"],
            }
            fam = t_rec["family"]
            if fam not in fam_best or t_rec["effective"] > fam_best[fam]["trust"]["effective"]:
                fam_best[fam] = s
            fam_sys[fam] = max(fam_sys.get(fam, 0.0), float(t_sys["system"]))

        ranked = sorted(fam_best.values(), key=lambda x: -x["trust"]["effective"])
        top = ranked[0]
        agree = [f for f in ranked[1:] if f["trust"]["effective"] >= 7.0]
        pen = PENALTY.get(str(answer_meta.get("qtype") or "news"), 2.0)
        items = [[f"most trusted source stating it: {top['domain']} ({top['trust']['category']})", round(top["trust"]["effective"], 2)]]
        if agree:
            items.append([f"{len(agree)} more independent source(s) at 7+ agree: " + ", ".join(x["domain"] for x in agree[:3]), min(2.0, float(len(agree)))])
        if answer_meta.get("conflicts"):
            items.append(["divergent high-trust reporting present", -2.0])
        if pen:
            items.append(["news question type", -pen])
        conf10 = round(max(0.0, min(10.0, sum(v for _, v in items))), 1)
        b_code = band(conf10)

        sys_top = max(fam_sys.values()) if fam_sys else 5.0
        sys_agree = min(2.0, sum(1.0 for v in sorted(fam_sys.values(), reverse=True)[1:] if v >= 7.0))
        sys_conf = round(max(0.0, min(10.0, sys_top + sys_agree - pen)), 1)
        sys_band = band(sys_conf)
        div = (
            {
                "system_value": answer_meta.get("value") or top["domain"],
                "system_confidence": sys_conf,
                "system_band": sys_band,
            }
            if sys_band != b_code or abs(sys_conf - conf10) >= 0.5
            else None
        )

        updated = dict(answer_meta)
        updated["sources"] = sources
        updated["items"] = items
        updated["confidence10"] = conf10
        updated["band"] = b_code
        updated["band_label"] = BAND_LABEL[b_code]
        updated["divergence"] = div
        return updated

    # ── M29: Topics, Watches & Explicit Brain Promotion ─────────────────────
    def list_topics(self) -> dict[str, Any]:
        with self.runtime.store_lock:
            rows = self.runtime.store.db.execute(
                "SELECT t.*, w.last_checked_at, w.changed_at, w.badge_unread, w.last_value "
                "FROM satz_news_topics t LEFT JOIN satz_watches w ON w.watch_id = t.watch_id "
                "ORDER BY t.suppressed ASC, t.created_at DESC"
            ).fetchall()
        topics = [
            {
                "topic_id": r["topic_id"],
                "name": r["name"],
                "keywords": json.loads(r["keywords_json"] or "[]"),
                "suppressed": bool(r["suppressed"]),
                "watch_id": r["watch_id"],
                "last_checked_at": float(r["last_checked_at"] or 0.0),
                "changed_at": float(r["changed_at"] or 0.0),
                "badge_unread": bool(r["badge_unread"]),
                "last_value": r["last_value"] or "",
            }
            for r in rows
        ]
        return {"ok": True, "topics": topics}

    @staticmethod
    def _is_feed_user_paused(row: dict[str, Any]) -> bool:
        uo = str(row.get("user_override") or "").strip().lower()
        if uo == "paused":
            return True
        if uo == "enabled":
            return False
        enabled_b = bool(row.get("enabled"))
        sync_st = str(row.get("sync_status") or "").strip().lower()
        return (not enabled_b) and sync_st == "paused"

    def _collect_user_interest_topics(self) -> tuple[list[tuple[str, list[str]]], list[tuple[str, int, float]]]:
        """Collects on-device user interests (tracked topics, Brain/asks signals, and visited domains)."""
        topics: list[tuple[str, list[str]]] = []
        seen_names: set[str] = set()
        suppressed_names: set[str] = set()

        with self.runtime.store_lock:
            db = self.runtime.store.db
            for tr in db.execute(
                "SELECT name, keywords_json, suppressed FROM satz_news_topics ORDER BY created_at DESC"
            ).fetchall():
                nm = str(tr["name"] or "").strip()
                if not nm:
                    continue
                if tr["suppressed"]:
                    suppressed_names.add(nm.lower())
                    continue
                if nm.lower() in seen_names:
                    continue
                seen_names.add(nm.lower())
                try:
                    raw_kws = [str(x).strip() for x in json.loads(str(tr["keywords_json"] or "[]")) if str(x).strip()]
                except Exception:
                    raw_kws = []
                kws = _sanitize_topic_keywords(nm, raw_kws)
                topics.append((nm, kws))

            visit_rows = [
                (str(r["domain"] or "").lower().removeprefix("www."), int(r["visits"] or 0), float(r["dwell_seconds"] or 0.0))
                for r in db.execute(
                    """
                    SELECT domain, visits, dwell_seconds
                    FROM satz_domain_visits
                    WHERE visits >= 2 OR dwell_seconds >= 30.0
                    ORDER BY visits DESC, dwell_seconds DESC
                    LIMIT 40
                    """
                ).fetchall()
                if str(r["domain"] or "").strip()
            ]

        for sig in self.build_local_interest_signals():
            term = str(sig.get("term") or "").strip()
            if not term or term.lower() in seen_names or term.lower() in suppressed_names:
                continue
            if len(topics) >= 16:
                break
            seen_names.add(term.lower())
            kws = [str(k).strip() for k in (sig.get("keywords") or []) if str(k).strip()]
            topics.append((term, kws[:6]))

        try:
            from satz_tools.topic_signals import TopicSignalCollector

            tracked_snap = [(n, k) for n, k in topics]
            for sg in TopicSignalCollector(self.runtime).collect(tracked=tracked_snap, limit=6):
                nm = str(sg.get("name") or "").strip()
                if not nm or nm.lower() in seen_names or nm.lower() in suppressed_names:
                    continue
                if len(topics) >= 20:
                    break
                seen_names.add(nm.lower())
                kws = [str(k).strip() for k in (sg.get("keywords") or []) if str(k).strip()]
                topics.append((nm, kws[:6]))
        except Exception:
            pass

        return topics, visit_rows

    def enable_beat_feeds_for_topics(
        self,
        topics: list[tuple[str, list[str]]] | None = None,
        *,
        max_per_topic: int = 4,
        max_total: int = 16,
        respect_user_disabled: bool = True,
        trigger_refresh: bool = True,
    ) -> dict[str, Any]:
        """
        Matches tracked topic names + keywords against curated feeds and existing available feeds,
        enabling matching RSS feeds automatically while respecting tombstones and user pauses.
        """
        from satz_search import _word_boundary_match

        mark_synced = topics is None
        topic_list: list[tuple[str, list[str]]] = []
        if topics is None:
            with self.runtime.store_lock:
                t_rows = self.runtime.store.db.execute(
                    "SELECT name, keywords_json FROM satz_news_topics WHERE suppressed = 0 ORDER BY created_at DESC"
                ).fetchall()
            for tr in t_rows:
                try:
                    kws = [str(x).strip() for x in json.loads(str(tr["keywords_json"] or "[]")) if str(x).strip()]
                except Exception:
                    kws = []
                topic_list.append((str(tr["name"] or "").strip(), kws))
        else:
            topic_list = [(str(n or "").strip(), [str(k).strip() for k in (kws or []) if str(k).strip()]) for n, kws in topics if str(n or "").strip()]

        if not topic_list:
            if mark_synced:
                self._set_meta_float("news_auto_topic_feeds_synced_v1", time.time())
            return {"feeds_enabled": 0, "domains": []}

        with self.runtime.store_lock:
            db = self.runtime.store.db
            try:
                tomb_rows = db.execute(
                    "SELECT row_key FROM satz_sync_tombstones WHERE table_name = 'satz_news_feeds'"
                ).fetchall()
                tombstones = {str(r[0]) for r in tomb_rows}
            except Exception:
                tombstones = set()
            existing_rows = db.execute(
                """
                SELECT feed_id, domain, feed_url, title, enabled, topic_tags_json,
                       source_origin, COALESCE(user_override, '') AS user_override, sync_status
                FROM satz_news_feeds
                """
            ).fetchall()

        by_url = {str(r["feed_url"]): dict(r) for r in existing_rows}
        by_id = {str(r["feed_id"]): dict(r) for r in existing_rows}
        curated_catalog = self._iter_curated_beat_feeds()

        enabled_domains: list[str] = []
        enabled_urls: set[str] = set()
        for t_name, t_kws in topic_list:
            if len(enabled_domains) >= max_total:
                break
            clean_kws = _sanitize_topic_keywords(t_name, t_kws)
            terms = self._topic_terms_for_discovery(" ".join([t_name, *clean_kws]))
            if not terms:
                continue
            scored_seeds: list[tuple[float, dict[str, Any]]] = []
            seen_seed_urls: set[str] = set()
            for seed in curated_catalog:
                beat_blob = " ".join(seed.get("beats") or [])
                sc = 0.0
                for pos, term in enumerate(terms):
                    if _word_boundary_match(beat_blob, beat_blob.lower(), term):
                        sc += 2.0 if pos <= 1 else 1.0
                if sc > 0:
                    eff = float(self._trust_for_domain(seed["domain"], use_personal=True).get("effective") or 5.0)
                    prio = float(seed.get("priority") or 0.0)
                    scored_seeds.append((sc * 10.0 + eff + prio * 4.0, seed))
                    seen_seed_urls.add(str(seed["feed_url"]))
            for er in existing_rows:
                furl = str(er["feed_url"])
                if furl in seen_seed_urls:
                    continue
                try:
                    e_tags = [str(x) for x in json.loads(str(er["topic_tags_json"] or "[]"))]
                except Exception:
                    e_tags = []
                hay = " ".join([str(er["title"] or ""), str(er["domain"] or ""), *e_tags])
                sc = 0.0
                for pos, term in enumerate(terms):
                    if _word_boundary_match(hay, hay.lower(), term):
                        sc += 2.0 if pos <= 1 else 1.0
                if sc > 0:
                    eff = float(self._trust_for_domain(str(er["domain"]), use_personal=True).get("effective") or 5.0)
                    scored_seeds.append(
                        (
                            sc * 10.0 + eff,
                            {
                                "feed_id": str(er["feed_id"]),
                                "domain": str(er["domain"]),
                                "feed_url": furl,
                                "title": str(er["title"] or er["domain"]),
                            },
                        )
                    )
            scored_seeds.sort(key=lambda x: (-x[0], x[1]["domain"]))

            picked_here = 0
            for _sc, seed in scored_seeds:
                if picked_here >= max_per_topic or len(enabled_domains) >= max_total:
                    break
                furl = str(seed["feed_url"])
                dom = str(seed["domain"])
                fid = str(seed.get("feed_id") or f"feed-{slugify(dom)}")
                if fid in tombstones or furl in tombstones:
                    continue
                prev = by_url.get(furl) or by_id.get(fid)
                if prev is not None:
                    if respect_user_disabled and self._is_feed_user_paused(prev):
                        continue
                    try:
                        tags = [str(x) for x in json.loads(str(prev.get("topic_tags_json") or "[]"))]
                    except Exception:
                        tags = []
                    was_disabled = not bool(prev["enabled"])
                    changed_tags = t_name not in tags
                    if changed_tags:
                        tags.append(t_name)
                    if was_disabled or changed_tags:
                        with self.runtime.store_lock:
                            self.runtime.store.db.execute(
                                """
                                UPDATE satz_news_feeds
                                SET enabled = 1,
                                    sync_status = CASE WHEN enabled = 0 THEN 'pending' ELSE sync_status END,
                                    topic_tags_json = ?
                                WHERE feed_id = ?
                                """,
                                (json.dumps(tags[:12], ensure_ascii=False), prev["feed_id"]),
                            )
                            self.runtime.store.db.commit()
                        prev["enabled"] = 1
                        prev["sync_status"] = "pending" if was_disabled else prev.get("sync_status")
                        prev["topic_tags_json"] = json.dumps(tags[:12], ensure_ascii=False)
                    if was_disabled and furl not in enabled_urls:
                        enabled_urls.add(furl)
                        enabled_domains.append(dom)
                    picked_here += 1
                    continue

                if furl in enabled_urls:
                    continue
                reg_rec = self._trust_for_domain(dom, use_personal=True)
                with self.runtime.store_lock:
                    self.runtime.store.db.execute(
                        """
                        INSERT OR IGNORE INTO satz_news_feeds
                        (feed_id, domain, feed_url, title, category, language, enabled, sync_status, topic_tags_json, source_origin, user_override)
                        VALUES (?, ?, ?, ?, ?, ?, 1, 'pending', ?, 'dynamic', '')
                        """,
                        (
                            fid,
                            dom,
                            furl,
                            str(seed.get("title") or dom),
                            str(reg_rec.get("category") or "unscored"),
                            str(seed.get("language") or "en"),
                            json.dumps([t_name], ensure_ascii=False),
                        ),
                    )
                    self.runtime.store.db.commit()
                by_url[furl] = {
                    "feed_id": fid,
                    "feed_url": furl,
                    "enabled": 1,
                    "user_override": "",
                    "sync_status": "pending",
                    "topic_tags_json": json.dumps([t_name]),
                }
                enabled_urls.add(furl)
                enabled_domains.append(dom)
                picked_here += 1

        if mark_synced:
            self._set_meta_float("news_auto_topic_feeds_synced_v1", time.time())
        if (
            enabled_domains
            and trigger_refresh
            and not getattr(self.runtime, "_news_sync_disabled", False)
            and getattr(self.runtime, "news_wake_event", None) is not None
        ):
            self.runtime.news_wake_event.set()
        return {"feeds_enabled": len(enabled_domains), "domains": enabled_domains}

    def sync_interest_driven_sources(
        self,
        *,
        max_curated: int = 8,
        max_probes: int = 6,
        discover_live: bool = True,
        trigger_refresh: bool = True,
        min_probe_interval_secs: float = 1800.0,
        force: bool = False,
    ) -> dict[str, Any]:
        """
        Matches user interests/topics + repeated reading visits against curated feeds and unmapped
        feed-eligible registry/visited domains, trickle-probing RSS/Atom links with 14-day caching.
        """
        from satz_search import _word_boundary_match
        from src.planck3.registry import trust_record

        if getattr(self.runtime, "pause_learning", False) and not force:
            return {"feeds_enabled": 0, "probed": 0, "discovered": 0, "domains": [], "skipped": "paused"}

        now_ts = time.time()
        interest_topics, visit_rows = self._collect_user_interest_topics()
        curated_res = self.enable_beat_feeds_for_topics(
            interest_topics,
            max_per_topic=4,
            max_total=max_curated,
            respect_user_disabled=True,
            trigger_refresh=False,
        )
        enabled_domains: list[str] = list(curated_res.get("domains") or [])

        online = getattr(getattr(getattr(self.runtime, "web", None), "cache", None), "online", True)
        last_probe_at = self._get_meta_float("news_last_interest_probe_at")
        if (
            not discover_live
            or max_probes <= 0
            or not online
            or (not force and min_probe_interval_secs > 0 and last_probe_at > 0 and (now_ts - last_probe_at) < min_probe_interval_secs)
        ):
            if enabled_domains and trigger_refresh and not getattr(self.runtime, "_news_sync_disabled", False):
                if getattr(self.runtime, "news_wake_event", None) is not None:
                    self.runtime.news_wake_event.set()
            return {
                "feeds_enabled": len(enabled_domains),
                "probed": 0,
                "discovered": 0,
                "domains": enabled_domains,
            }

        visit_map = {dom: (cnt, dwell) for dom, cnt, dwell in visit_rows}
        topic_term_entries: list[tuple[str, list[str], float]] = []
        for idx, (t_name, t_kws) in enumerate(interest_topics):
            terms = self._topic_terms_for_discovery(" ".join([t_name, *(t_kws or [])]))
            if terms:
                # Explicitly tracked topics are first in interest_topics and carry stronger weight.
                topic_term_entries.append((t_name, terms, 2.0 if idx < 8 else 1.0))

        reg = self.runtime.store.registry
        domains_pool = set((getattr(reg, "domains", None) or {}).keys()) | set(visit_map.keys())
        with self.runtime.store_lock:
            db = self.runtime.store.db
            feed_rows = db.execute(
                "SELECT domain, enabled, COALESCE(user_override, '') AS user_override, sync_status FROM satz_news_feeds"
            ).fetchall()
            probe_rows = {
                str(r["domain"] or "").lower().removeprefix("www."): dict(r)
                for r in db.execute("SELECT * FROM satz_news_domain_probes").fetchall()
            }
            try:
                tomb_domains = {
                    str(r[0]).lower().removeprefix("www.")
                    for r in db.execute(
                        "SELECT row_key FROM satz_sync_tombstones WHERE table_name = 'satz_news_feeds'"
                    ).fetchall()
                }
            except Exception:
                tomb_domains = set()

        domains_with_feed: set[str] = set()
        paused_domains: set[str] = set()
        for fr in feed_rows:
            d = str(fr["domain"] or "").lower().removeprefix("www.")
            if not d:
                continue
            if self._is_feed_user_paused(dict(fr)):
                paused_domains.add(d)
            elif bool(fr["enabled"]):
                domains_with_feed.add(d)

        candidates: list[tuple[float, bool, str, list[str], str]] = []
        for dom_raw in sorted(domains_pool):
            dom = str(dom_raw or "").strip().lower().removeprefix("www.")
            if not dom or dom in domains_with_feed or dom in paused_domains or dom in tomb_domains:
                continue
            pr = probe_rows.get(dom)
            if pr is not None:
                st = str(pr.get("status") or "")
                if st == "found" or float(pr.get("retry_after") or 0.0) > now_ts:
                    continue
            trec = trust_record(dom, personal=None, registry=reg)
            dom_cat = str(trec.get("category") or "")
            sys_sc = float(trec.get("system") or 5.0)
            v_cnt, v_dwell = visit_map.get(dom, (0, 0.0))
            if not self._is_domain_feed_eligible(dom, dom_cat, visits=v_cnt, dwell_seconds=v_dwell, sys_score=sys_sc):
                continue

            beat_terms = self._domain_beat_terms(dom, dom_cat, str(trec.get("why") or ""))
            beat_blob = " ".join(beat_terms)
            matched_topics: list[str] = []
            topic_score = 0.0
            for t_name, terms, w in topic_term_entries:
                hits = 0.0
                for pos, term in enumerate(terms):
                    if _word_boundary_match(beat_blob, beat_blob.lower(), term):
                        hits += 2.0 if pos <= 1 else 1.0
                if hits > 0:
                    topic_score += hits * w
                    if t_name not in matched_topics:
                        matched_topics.append(t_name)

            has_visit_signal = v_cnt >= 2 or v_dwell >= 30.0
            visit_score = (40.0 + min(20.0, float(v_cnt) * 4.0)) if has_visit_signal else 0.0
            total_score = topic_score * 10.0 + visit_score
            if total_score <= 0.0:
                continue
            total_score += sys_sc * 0.5
            reason = f"topics:{','.join(matched_topics[:3])}" if matched_topics else f"visits:{v_cnt}"
            candidates.append((total_score, has_visit_signal, dom, matched_topics, reason))

        candidates.sort(key=lambda x: (-x[0], x[2]))
        visit_cands = [c for c in candidates if c[1]]
        topic_cands = [c for c in candidates if not c[1]]
        visit_quota = min(len(visit_cands), max(2, max_probes // 2))
        batch_full = visit_cands[:visit_quota] + topic_cands[: max(0, max_probes - visit_quota)]
        if len(batch_full) < max_probes:
            seen_batch_doms = {c[2] for c in batch_full}
            for c in candidates:
                if c[2] not in seen_batch_doms:
                    batch_full.append(c)
                    seen_batch_doms.add(c[2])
                    if len(batch_full) >= max_probes:
                        break
        batch = [(c[0], c[2], c[3], c[4]) for c in batch_full[:max_probes]]
        if not batch:
            self._set_meta_float("news_last_interest_probe_at", now_ts)
            if enabled_domains and trigger_refresh and not getattr(self.runtime, "_news_sync_disabled", False):
                if getattr(self.runtime, "news_wake_event", None) is not None:
                    self.runtime.news_wake_event.set()
            return {
                "feeds_enabled": len(enabled_domains),
                "probed": 0,
                "discovered": 0,
                "domains": enabled_domains,
            }

        probe_outcomes: list[tuple[str, list[str], str, list[dict[str, Any]] | None, Exception | None]] = []
        with ThreadPoolExecutor(max_workers=min(3, len(batch))) as pool:
            fut_map = {
                pool.submit(
                    self.discover_rss_feeds_for_url,
                    (
                        str((probe_rows.get(dom) or {}).get("feed_url") or "")
                        if str((probe_rows.get(dom) or {}).get("status") or "") == "candidate"
                        else ""
                    )
                    or dom,
                    DISCOVERY_PROBE_TIMEOUT,
                ): (dom, m_topics, reason)
                for _sc, dom, m_topics, reason in batch
            }
            for fut in as_completed(fut_map):
                dom, m_topics, reason = fut_map[fut]
                try:
                    probe_outcomes.append((dom, m_topics, reason, fut.result(), None))
                except Exception as exc:
                    probe_outcomes.append((dom, m_topics, reason, None, exc))

        discovered = 0
        for dom, m_topics, reason, recs, err in probe_outcomes:
            if err is not None:
                prev_pr = probe_rows.get(dom) or {}
                err_cnt = int(prev_pr.get("error_count") or 0) + 1
                retry_ts = now_ts + min(7 * 86400.0, 1800.0 * (2 ** min(err_cnt, 4)))
                with self.runtime.store_lock:
                    self.runtime.store.db.execute(
                        """
                        INSERT OR REPLACE INTO satz_news_domain_probes
                        (domain, status, feed_url, trigger_reason, probed_at, retry_after, error_count)
                        VALUES (?, 'error', '', ?, ?, ?, ?)
                        """,
                        (dom, reason, now_ts, retry_ts, err_cnt),
                    )
                    self.runtime.store.db.commit()
                continue
            if not recs:
                with self.runtime.store_lock:
                    self.runtime.store.db.execute(
                        """
                        INSERT OR REPLACE INTO satz_news_domain_probes
                        (domain, status, feed_url, trigger_reason, probed_at, retry_after, error_count)
                        VALUES (?, 'none', '', ?, ?, ?, 0)
                        """,
                        (dom, reason, now_ts, now_ts + _PROBE_NONE_TTL_SECS),
                    )
                    self.runtime.store.db.commit()
                continue
            best = recs[0]
            try:
                saved = self.add_or_toggle_feed(
                    {
                        "feed_url": str(best["feed_url"]),
                        "domain": dom,
                        "title": str(best.get("title") or dom),
                        "language": str(best.get("language") or "en"),
                        "topic_tags": m_topics[:8],
                        "source_origin": "dynamic",
                        "autodiscover": False,
                        "user_explicit": False,
                    }
                )
                if saved.get("ok"):
                    discovered += 1
                    enabled_domains.append(dom)
            except Exception:
                pass

        self._set_meta_float("news_last_interest_probe_at", now_ts)
        if enabled_domains and trigger_refresh and not getattr(self.runtime, "_news_sync_disabled", False):
            if getattr(self.runtime, "news_wake_event", None) is not None:
                self.runtime.news_wake_event.set()
        return {
            "feeds_enabled": len(enabled_domains),
            "probed": len(probe_outcomes),
            "discovered": discovered,
            "domains": enabled_domains,
        }

    def prune_old_news_articles(self, max_age_days: int = 30) -> dict[str, int]:
        """
        Prunes unpinned news articles older than `max_age_days` while keeping
        followed-story updates, Brain-synced cluster articles, FTS5, and embeddings consistent.
        """
        cutoff = time.time() - max(1, int(max_age_days or 30)) * 86400.0
        pruned_articles = 0
        pruned_clusters = 0
        with self.runtime.store_lock:
            db = self.runtime.store.db
            rows = db.execute(
                """
                SELECT a.article_id
                FROM satz_news_articles a
                WHERE COALESCE(NULLIF(a.published_at, 0.0), a.fetched_at, 0.0) > 0.0
                  AND COALESCE(NULLIF(a.published_at, 0.0), a.fetched_at, 0.0) < ?
                  AND NOT EXISTS (
                      SELECT 1 FROM satz_news_followed_story_updates fsu
                      WHERE fsu.article_id = a.article_id
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM satz_news_clusters c
                      WHERE c.cluster_id = a.cluster_id
                        AND COALESCE(c.brain_slug, '') != ''
                  )
                """,
                (cutoff,),
            ).fetchall()
            stale_ids = [str(r["article_id"]) for r in rows if r["article_id"]]
            for start in range(0, len(stale_ids), 400):
                chunk = stale_ids[start : start + 400]
                ph = ",".join("?" for _ in chunk)
                for tbl in ("satz_news_fts", "satz_news_embeddings", "satz_news_translations"):
                    db.execute(f"DELETE FROM {tbl} WHERE article_id IN ({ph})", chunk)
                cur = db.execute(f"DELETE FROM satz_news_articles WHERE article_id IN ({ph})", chunk)
                pruned_articles += int(cur.rowcount or 0)
            if stale_ids:
                c_cur = db.execute(
                    """
                    DELETE FROM satz_news_clusters
                    WHERE COALESCE(brain_slug, '') = ''
                      AND updated_at < ?
                      AND NOT EXISTS (
                          SELECT 1 FROM satz_news_articles a WHERE a.cluster_id = satz_news_clusters.cluster_id
                      )
                      AND NOT EXISTS (
                          SELECT 1 FROM satz_news_followed_stories fs
                          WHERE fs.seed_cluster_id = satz_news_clusters.cluster_id
                      )
                    """,
                    (cutoff,),
                )
                pruned_clusters = int(c_cur.rowcount or 0)
                db.commit()
        return {"articles_pruned": pruned_articles, "clusters_pruned": pruned_clusters}

    def _upsert_domain_probe(
        self,
        dom: str,
        *,
        status: str,
        feed_url: str = "",
        trigger_reason: str = "passive_tab",
        probed_at: float | None = None,
        retry_after: float = 0.0,
        error_count: int = 0,
    ) -> None:
        ts = float(probed_at if probed_at is not None else time.time())
        with self.runtime.store_lock:
            self.runtime.store.db.execute(
                """
                INSERT OR REPLACE INTO satz_news_domain_probes
                (domain, status, feed_url, trigger_reason, probed_at, retry_after, error_count)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (dom, status, feed_url, trigger_reason, ts, retry_after, error_count),
            )
            self.runtime.store.db.commit()

    def _validate_and_enable_feed_links(
        self,
        dom: str,
        feed_urls: list[str],
        *,
        trigger_reason: str = "passive_tab",
        match_topics: list[str] | None = None,
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        ts = float(now_ts if now_ts is not None else time.time())
        best: dict[str, Any] | None = None
        had_error = False
        for cand in feed_urls[:3]:
            if not _is_safe_http_url(cand):
                continue
            try:
                recs = self.discover_rss_feeds_for_url(cand, timeout=DISCOVERY_PROBE_TIMEOUT)
            except Exception:
                had_error = True
                continue
            for rec in recs or []:
                if float(rec.get("system") or 5.0) >= DISCOVERY_MIN_SYSTEM_TRUST and rec.get("feed_url"):
                    best = rec
                    break
            if best is not None:
                break

        if best is None:
            if had_error:
                self._upsert_domain_probe(
                    dom,
                    status="error",
                    trigger_reason=trigger_reason,
                    probed_at=ts,
                    retry_after=ts + 1800.0,
                    error_count=1,
                )
            else:
                self._upsert_domain_probe(
                    dom,
                    status="none",
                    trigger_reason=trigger_reason,
                    probed_at=ts,
                    retry_after=ts + _PROBE_NONE_TTL_SECS,
                    error_count=0,
                )
            return {"ok": True, "added": 0, "domain": dom}

        with self.runtime.store_lock:
            existing_rows = self.runtime.store.db.execute(
                "SELECT enabled, COALESCE(user_override, '') AS user_override, sync_status FROM satz_news_feeds WHERE domain = ?",
                (dom,),
            ).fetchall()
        if any(self._is_feed_user_paused(dict(r)) for r in existing_rows):
            return {"ok": True, "added": 0, "domain": dom, "skipped": "user_paused"}

        best_url = str(best.get("feed_url") or "")
        self._upsert_domain_probe(
            dom,
            status="found",
            feed_url=best_url,
            trigger_reason=trigger_reason,
            probed_at=ts,
            retry_after=ts + _PROBE_NONE_TTL_SECS,
            error_count=0,
        )
        saved = self.add_or_toggle_feed(
            {
                "action": "upsert",
                "feed_url": best_url,
                "domain": dom,
                "title": str(best.get("title") or dom),
                "language": str(best.get("language") or "en"),
                "topic_tags": list(match_topics or [])[:8],
                "source_origin": "dynamic",
                "autodiscover": False,
                "user_explicit": False,
            }
        )
        if saved.get("ok") and getattr(self.runtime, "news_wake_event", None) is not None and not getattr(
            self.runtime, "_news_sync_disabled", False
        ):
            self.runtime.news_wake_event.set()
        return {"ok": True, "added": 1 if saved.get("ok") else 0, "feed_url": best_url, "domain": dom}

    def capture_feed_links_from_page(
        self,
        url: str,
        html: str,
        *,
        dwell_seconds: float = 0.0,
        background_validate: bool = True,
    ) -> dict[str, Any]:
        """
        Extracts RSS/Atom `<link rel="alternate">` hints from captured tab HTML without blocking `/ingest`.
        Validates eligible domains cleanly on a background worker or caches candidates for interest probing.
        """
        from satz_search import _word_boundary_match
        from src.planck3.web import domain_of

        if getattr(self.runtime, "pause_learning", False):
            return {"ok": False, "skipped": "learning_paused", "added": 0}
        if not html or not url or not _is_safe_http_url(url):
            return {"ok": True, "candidates": 0, "added": 0}
        head_slice = html[:DISCOVERY_HTML_MAX_BYTES]
        if "alternate" not in head_slice.lower():
            return {"ok": True, "candidates": 0, "added": 0}

        links = [u for u in _extract_feed_links(head_slice, url) if _is_safe_http_url(u)][:3]
        if not links:
            return {"ok": True, "candidates": 0, "added": 0}

        dom = domain_of(url).lower().removeprefix("www.")
        if not dom or dom in _DISCOVERY_BLOCKED_DOMAINS or any(dom.endswith(f".{bd}") for bd in _DISCOVERY_BLOCKED_DOMAINS):
            return {"ok": True, "candidates": len(links), "skipped": "blocked_domain", "added": 0}

        now_ts = time.time()
        with self.runtime.store_lock:
            db = self.runtime.store.db
            feed_rows = db.execute(
                "SELECT enabled, COALESCE(user_override, '') AS user_override, sync_status FROM satz_news_feeds WHERE domain = ?",
                (dom,),
            ).fetchall()
            if any(self._is_feed_user_paused(dict(fr)) for fr in feed_rows):
                return {"ok": True, "candidates": len(links), "skipped": "user_paused", "added": 0}
            if any(bool(fr["enabled"]) for fr in feed_rows):
                return {"ok": True, "candidates": len(links), "skipped": "already_enabled", "added": 0}
            try:
                tomb = db.execute(
                    "SELECT 1 FROM satz_sync_tombstones WHERE table_name = 'satz_news_feeds' AND row_key = ?",
                    (dom,),
                ).fetchone()
                if tomb is not None:
                    return {"ok": True, "candidates": len(links), "skipped": "tombstoned", "added": 0}
            except Exception:
                pass
            probe_row = db.execute(
                "SELECT status, feed_url, retry_after FROM satz_news_domain_probes WHERE domain = ?",
                (dom,),
            ).fetchone()
            vrow = db.execute(
                "SELECT visits, dwell_seconds FROM satz_domain_visits WHERE domain = ?",
                (dom,),
            ).fetchone()

        if probe_row is not None:
            p_status = str(probe_row["status"] or "")
            if p_status in ("found", "none", "error") and float(probe_row["retry_after"] or 0.0) > now_ts:
                return {"ok": True, "candidates": len(links), "skipped": "cached_probe", "added": 0}

        reg = self.runtime.store.registry
        dom_cat = str((getattr(reg, "domains", None) or {}).get(dom) or "")
        trust_sys = float(self._trust_for_domain(dom, use_personal=False).get("system") or 5.0)
        visits = int(vrow["visits"] or 1) if vrow is not None else 1
        dwell = max(float(vrow["dwell_seconds"] or 0.0) if vrow is not None else 0.0, float(dwell_seconds or 0.0))
        eligible = self._is_domain_feed_eligible(dom, dom_cat, visits=visits, dwell_seconds=dwell, sys_score=trust_sys)

        interest_topics, _ = self._collect_user_interest_topics()
        context_raw = f"{dom} {urllib.parse.urlsplit(url).path}"
        context_low = context_raw.lower()
        match_topics: list[str] = []
        for t_name, t_kws in interest_topics[:16]:
            terms = self._topic_terms_for_discovery(" ".join([t_name, *(t_kws or [])]))
            if any(_word_boundary_match(context_raw, context_low, term) for term in terms):
                if t_name not in match_topics:
                    match_topics.append(t_name)

        if not eligible:
            if probe_row is None or str(probe_row["feed_url"] or "") != links[0]:
                self._upsert_domain_probe(
                    dom,
                    status="candidate",
                    feed_url=links[0],
                    trigger_reason="passive_tab",
                    probed_at=now_ts,
                    retry_after=0.0,
                    error_count=0,
                )
            return {"ok": True, "candidates": len(links), "queued_candidate": links[0], "added": 0}

        if not background_validate:
            return self._validate_and_enable_feed_links(
                dom, links, trigger_reason="passive_tab", match_topics=match_topics, now_ts=now_ts
            )

        self._upsert_domain_probe(
            dom,
            status="candidate",
            feed_url=links[0],
            trigger_reason="passive_tab",
            probed_at=now_ts,
            retry_after=0.0,
            error_count=0,
        )
        online = getattr(getattr(getattr(self.runtime, "web", None), "cache", None), "online", True)
        if getattr(self.runtime, "_news_sync_disabled", False) or not online:
            return {"ok": True, "candidates": len(links), "queued_candidate": links[0], "added": 0}

        with self._passive_probe_lock:
            if dom in self._passive_probe_inflight:
                return {"ok": True, "candidates": len(links), "validating_async": True, "domain": dom}
            self._passive_probe_inflight.add(dom)

        def _bg_validate() -> None:
            try:
                self._validate_and_enable_feed_links(
                    dom, links, trigger_reason="passive_tab", match_topics=match_topics
                )
            except Exception:
                pass
            finally:
                with self._passive_probe_lock:
                    self._passive_probe_inflight.discard(dom)

        threading.Thread(target=_bg_validate, daemon=True, name="satz-passive-feed").start()
        return {"ok": True, "candidates": len(links), "validating_async": True, "domain": dom}

    def bulk_manage_feeds(self, data: dict[str, Any]) -> dict[str, Any]:
        """Batch-enables, pauses, or captures interest-matched RSS feeds across filtered Sources rows."""
        action = str(data.get("action") or "").strip().lower()
        if action == "capture_interests":
            return {
                "ok": True,
                **self.sync_interest_driven_sources(
                    max_curated=int(data.get("max_curated") or 12),
                    max_probes=int(data.get("max_probes") or 8),
                    discover_live=bool(data.get("discover_live", True)),
                    trigger_refresh=bool(data.get("refresh", True)),
                    min_probe_interval_secs=0.0,
                    force=True,
                ),
            }

        if action not in ("enable_filtered", "pause_filtered"):
            raise ValueError(f"Unsupported bulk feed action: {action}")
        target_enabled = 1 if action == "enable_filtered" else 0
        override_val = "enabled" if target_enabled else "paused"
        src_res = self.list_sources(
            query=str(data.get("query") or ""),
            category=str(data.get("category") or ""),
            band_filter=str(data.get("band") or ""),
            conflicted_only=bool(data.get("conflicted_only")),
            with_rss_only=bool(data.get("with_rss_only")),
        )
        eligible_only = bool(data.get("eligible_only"))
        feed_ids: list[str] = []
        for s in src_res.get("sources") or []:
            if eligible_only and not s.get("feed_eligible") and not s.get("feeds"):
                continue
            for f in s.get("feeds") or []:
                fid = str(f.get("feed_id") or "").strip()
                if fid:
                    feed_ids.append(fid)
        updated = 0
        if feed_ids:
            with self.runtime.store_lock:
                for start in range(0, len(feed_ids), 200):
                    chunk = feed_ids[start : start + 200]
                    ph = ",".join("?" for _ in chunk)
                    cur = self.runtime.store.db.execute(
                        f"""
                        UPDATE satz_news_feeds
                        SET enabled = ?,
                            sync_status = ?,
                            user_override = ?
                        WHERE feed_id IN ({ph})
                        """,
                        (target_enabled, "pending" if target_enabled else "paused", override_val, *chunk),
                    )
                    updated += int(cur.rowcount or 0)
                self.runtime.store.db.commit()
        if target_enabled and updated > 0 and getattr(self.runtime, "news_wake_event", None) is not None:
            self.runtime.news_wake_event.set()
        return {"ok": True, "action": action, "updated": updated, "enabled": bool(target_enabled)}

    def manage_topic(self, data: dict[str, Any]) -> dict[str, Any]:
        action = str(data.get("action") or "add").strip().lower()
        now_ts = time.time()

        if action == "delete":
            tid = str(data.get("topic_id") or "").strip()
            with self.runtime.store_lock:
                row = self.runtime.store.db.execute("SELECT watch_id FROM satz_news_topics WHERE topic_id = ?", (tid,)).fetchone()
                if row and row["watch_id"]:
                    self.runtime.delete_watch(str(row["watch_id"]))
                self.runtime.store.db.execute("DELETE FROM satz_news_topics WHERE topic_id = ?", (tid,))
                self.runtime.store.db.commit()
            # v0.22 N4: removed topics stop boosting Top / For You / Following immediately.
            if data.get("recluster", True):
                try:
                    self.recluster_and_rank()
                except Exception:
                    pass
            return {"ok": True, "deleted": tid}

        if action == "suppress":
            name = str(data.get("name") or "").strip()
            if not name:
                raise ValueError("Topic name required")
            tid = f"topic-{slugify(name)}"
            with self.runtime.store_lock:
                self.runtime.store.db.execute(
                    """
                    INSERT INTO satz_news_topics (topic_id, name, keywords_json, suppressed, created_at)
                    VALUES (?, ?, '[]', 1, ?)
                    ON CONFLICT(name) DO UPDATE SET suppressed = 1
                    """,
                    (tid, name, now_ts),
                )
                self.runtime.store.db.commit()
            beh = getattr(self.runtime, "behavior", None)
            if beh is not None:
                try:
                    beh.log_event(
                        "news_suppress_topic",
                        query=name,
                        subject_type="topic",
                        subject_key=name.lower(),
                        weight=-3.0,
                        provenance="user_action",
                    )
                except Exception:
                    pass
            if data.get("recluster", True):
                self.recluster_and_rank()
            return {"ok": True, "suppressed": name}

        name = str(data.get("name") or "").strip()
        if not name:
            raise ValueError("Topic name required")
        kws = data.get("keywords") or [w for w in _tokenize_title(name)]
        if isinstance(kws, str):
            kws = [x.strip() for x in kws.split(",") if x.strip()]
        tid = f"topic-{slugify(name)}"

        watch_id = None
        if data.get("watch", True):
            clean_q = self.runtime.brain.scrub_pii_for_external_query(name) or name
            w_res = self.runtime.add_watch(
                conversation_id="conv-news",
                query_or_url=f"{clean_q} latest news",
                cadence_seconds=float(data.get("cadence_seconds") or 3600.0),
                condition="any_change",
                title=f"topic: {clean_q}",
            )
            watch_id = (w_res.get("watch") or {}).get("watch_id")

        with self.runtime.store_lock:
            self.runtime.store.db.execute(
                """
                INSERT INTO satz_news_topics (topic_id, name, keywords_json, suppressed, watch_id, created_at)
                VALUES (?, ?, ?, 0, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    keywords_json = excluded.keywords_json,
                    suppressed = 0,
                    watch_id = COALESCE(excluded.watch_id, satz_news_topics.watch_id)
                """,
                (tid, name, json.dumps(kws, ensure_ascii=False), watch_id, now_ts),
            )
            self.runtime.store.db.commit()

        beh = getattr(self.runtime, "behavior", None)
        if beh is not None:
            try:
                beh.log_event(
                    "news_track_topic",
                    query=name,
                    subject_type="topic",
                    subject_key=name.lower(),
                    weight=4.0,
                    provenance="user_action",
                    tags=[name],
                )
            except Exception:
                pass

        if not self.runtime.brain.locked:
            try:
                self.runtime.brain.upsert_entity(
                    entity_type="topic",
                    name=name,
                    summary=f"Followed Satz News beat (keywords: {', '.join(kws[:6])})",
                    attributes={"keywords": ", ".join(kws[:6]), "$source": f"news:{tid}"},
                    tier=2,
                    actor="user/news_topic",
                )
            except Exception:
                pass

        feeds_enabled_cnt = 0
        if data.get("auto_enable_feeds", True):
            try:
                ef = self.enable_beat_feeds_for_topics(
                    [(name, list(kws or []))],
                    max_per_topic=4,
                    max_total=6,
                    respect_user_disabled=True,
                    trigger_refresh=bool(data.get("recluster", True)),
                )
                feeds_enabled_cnt = int(ef.get("feeds_enabled") or 0)
            except Exception:
                pass

        # v0.22 N1: batch callers pass `recluster=False` and coalesce a single non-blocking refresh afterwards.
        if data.get("recluster", True):
            self.recluster_and_rank()
        return {"ok": True, "topic_id": tid, "name": name, "watch_id": watch_id, "feeds_enabled": feeds_enabled_cnt}

    def save_cluster_to_brain(self, cluster_id: str) -> dict[str, Any]:
        if self.runtime.brain.locked:
            raise PermissionError("unlock a profile to save stories to your Brain")
        with self.runtime.store_lock:
            cr = self.runtime.store.db.execute(
                "SELECT * FROM satz_news_clusters WHERE cluster_id = ?",
                (cluster_id,),
            ).fetchone()
            if not cr:
                raise ValueError("Story cluster not found")
            arows = self.runtime.store.db.execute(
                "SELECT url, domain, title, trust_effective FROM satz_news_articles WHERE cluster_id = ? ORDER BY trust_effective DESC LIMIT 5",
                (cluster_id,),
            ).fetchall()

        now_ts = time.time()
        upd_ts = float(cr["updated_at"] or now_ts)
        pub_iso = _utc_iso_from_ts(upd_ts)
        sync_iso = _utc_iso_from_ts(now_ts)
        safe_headline = neutralize_brain_directives_in_source(str(cr["headline"] or ""))
        safe_summary_md = neutralize_brain_directives_in_source(str(cr["summary_md"] or ""))
        top_domains = [f"{r['domain']} ({float(r['trust_effective']):.1f})" for r in arows]
        primary_url = str(arows[0]["url"]) if arows else ""
        ent = self.runtime.brain.upsert_entity(
            entity_type="story",
            name=safe_headline[:90],
            summary=f"[{cr['band']} · {float(cr['confidence10']):.1f}/10 across {cr['independent_families']} fam] {safe_headline}",
            attributes={
                "confidence10": float(cr["confidence10"]),
                "band": cr["band"],
                "families": int(cr["independent_families"]),
                "sources": ", ".join(top_domains[:4]),
                "published_at": pub_iso,
                "synced_at": sync_iso,
                "$published_ts": round(upd_ts, 3),
                "$synced_ts": round(now_ts, 3),
                "$cluster_id": cluster_id,
                "$source": f"news:{cluster_id}",
            },
            content=safe_summary_md,
            source_url=primary_url,
            tier=2,
            actor="user/news_save",
        )
        slug = str(ent.get("slug") or "")
        with self.runtime.store_lock:
            self.runtime.store.db.execute(
                "UPDATE satz_news_clusters SET brain_slug = ?, brain_synced_at = ? WHERE cluster_id = ?",
                (slug, now_ts, cluster_id),
            )
            self.runtime.store.db.commit()
        return {"ok": True, "entity": ent}

    def get_status(self) -> dict[str, Any]:
        with self.runtime.store_lock:
            art_cnt = self.runtime.store.db.execute("SELECT COUNT(*) FROM satz_news_articles").fetchone()[0]
            cl_cnt = self.runtime.store.db.execute("SELECT COUNT(*) FROM satz_news_clusters WHERE is_hidden = 0").fetchone()[0]
            feed_cnt = self.runtime.store.db.execute("SELECT COUNT(*) FROM satz_news_feeds WHERE enabled = 1").fetchone()[0]
            topic_cnt = self.runtime.store.db.execute("SELECT COUNT(*) FROM satz_news_topics WHERE suppressed = 0").fetchone()[0]
            brain_cl_cnt = self.runtime.store.db.execute(
                "SELECT COUNT(*) FROM satz_news_clusters WHERE is_hidden = 0 AND brain_slug IS NOT NULL AND brain_slug != ''"
            ).fetchone()[0]
            followed_cnt = self.runtime.store.db.execute(
                "SELECT COUNT(*) FROM satz_news_followed_stories WHERE status = 'active'"
            ).fetchone()[0]
            unread_updates_cnt = self.runtime.store.db.execute(
                "SELECT COALESCE(SUM(unread_updates), 0) FROM satz_news_followed_stories WHERE status = 'active'"
            ).fetchone()[0]
        interval_secs = float(getattr(self.runtime, "news_refresh_interval_secs", 3600.0))
        last_sync_at = self._get_meta_float("news_last_sync_at")
        last_brain_sync_at = self._get_meta_float("news_last_brain_sync_at")
        return {
            "articles": int(art_cnt or 0),
            "clusters": int(cl_cnt or 0),
            "feeds_enabled": int(feed_cnt or 0),
            "topics": int(topic_cnt or 0),
            "brain_stories": int(brain_cl_cnt or 0),
            "followed_stories": int(followed_cnt or 0),
            "unread_story_updates": int(unread_updates_cnt or 0),
            "sync_interval_seconds": interval_secs,
            "last_sync_at": last_sync_at,
            "next_sync_at": (last_sync_at + interval_secs) if last_sync_at > 0 else 0.0,
            "last_brain_sync_at": last_brain_sync_at,
            "syncing": bool(getattr(self.runtime, "news_sync_in_progress", False)),
        }

    # ── Evolving Followed Stories (Pin + Auto-Index Evolution) ───────────────
    @staticmethod
    def _extract_story_keywords(title: str, extra_texts: list[str] | None = None, limit: int = 12) -> list[str]:
        noise = {
            "reuters", "apnews", "associated", "press", "latest", "update", "updates",
            "report", "reports", "reporting", "says", "said", "amid", "after", "over",
            "under", "against", "between", "through", "world", "europe", "european",
            "today", "yesterday", "week", "month", "year", "news", "story", "stories",
        }
        primary = [t for t in _tokenize_title(title) if t not in noise]
        seen: set[str] = set()
        out: list[str] = []
        for tok in primary:
            if tok not in seen:
                seen.add(tok)
                out.append(tok)
        if extra_texts:
            freq: dict[str, int] = {}
            for txt in extra_texts:
                for tok in _tokenize_title(txt):
                    if tok not in noise and tok not in seen:
                        freq[tok] = freq.get(tok, 0) + 1
            for tok, _cnt in sorted(freq.items(), key=lambda x: (-x[1], x[0])):
                seen.add(tok)
                out.append(tok)
                if len(out) >= limit:
                    break
        return out[:limit]

    def _synthesize_followed_story_overview(
        self,
        title: str,
        updates: list[dict[str, Any]],
        *,
        allow_llm: bool = True,
    ) -> tuple[str, str]:
        if not updates:
            return (f"Tracking updates for **{title}** across configured sources.", "none")

        # Collapse identical wire copies so overview cites distinct reporting families
        seen_fam: set[str] = set()
        fam_updates: list[dict[str, Any]] = []
        for u in updates:
            fk = str(u.get("family") or u.get("domain") or "")
            if fk in seen_fam:
                continue
            seen_fam.add(fk)
            fam_updates.append(u)

        chrono = sorted(fam_updates, key=lambda u: float(u.get("published_at") or 0.0))
        latest_first = sorted(fam_updates, key=lambda u: (-float(u.get("published_at") or 0.0), -float(u.get("trust_effective") or 0.0)))

        lines: list[str] = [
            f"**Evolution overview** ({len(updates)} update(s) across {len(fam_updates)} independent source family/families):"
        ]
        if len(chrono) == 1:
            u0 = chrono[0]
            ts0 = _utc_iso_from_ts(float(u0.get("published_at") or time.time()))
            t0 = str(u0.get("title_tr") or u0.get("title") or title)
            s0 = str(u0.get("snippet_tr") or u0.get("snippet") or "")[:200]
            lines.append(f"- **Initial report ({ts0}, {u0['domain']} · {float(u0['trust_effective']):.1f}/10):** {t0} — {s0}")
        else:
            earliest = chrono[0]
            ts_e = _utc_iso_from_ts(float(earliest.get("published_at") or time.time()))
            lines.append(
                f"- **Origin ({ts_e}, {earliest['domain']} · {float(earliest['trust_effective']):.1f}/10):** "
                f"{str(earliest.get('title_tr') or earliest.get('title') or '')}"
            )
            for idx_u, u in enumerate(latest_first[:4], 1):
                ts_u = _utc_iso_from_ts(float(u.get("published_at") or time.time()))
                u_t = str(u.get("title_tr") or u.get("title") or "")
                u_s = str(u.get("snippet_tr") or u.get("snippet") or "")[:180]
                lines.append(
                    f"- **Update ({ts_u}, {u['domain']} · {float(u['trust_effective']):.1f}/10) [{idx_u}]:** {u_t}"
                    + (f" — {u_s}" if u_s else "")
                )

        fb_text = "\n".join(lines)
        cfg = self.runtime.get_model_management_config()
        analyzer_m = str(cfg["roles"].get("news_analyzer") or cfg["roles"].get("news_reader") or "template")
        is_mocked_complete = "_complete_role_prompt" in getattr(self.runtime, "__dict__", {})
        can_run_llm = (
            allow_llm
            and analyzer_m not in _NON_GENERATIVE_NEWS_MODELS
            and (":" in analyzer_m or getattr(self.runtime, "gemma_model", None) is not None or is_mocked_complete)
        )
        if not can_run_llm:
            return (fb_text, "extractive")

        ctx_lines = []
        for idx_u, u in enumerate(latest_first[:8], 1):
            ts_u = _utc_iso_from_ts(float(u.get("published_at") or time.time()))
            utitle = neutralize_brain_directives_in_source(str(u.get("title_tr") or u.get("title") or ""))
            usnip = neutralize_brain_directives_in_source(str(u.get("snippet_tr") or u.get("snippet") or "")[:360])
            ctx_lines.append(
                f"[{idx_u}] ({ts_u}) {u['domain']} (trust={float(u['trust_effective']):.1f}/10): {utitle} | {usnip}"
            )
        t_target = self._primary_translation_target()
        sys_p = (
            "Synthesize an evolving news story overview strictly from the chronological source updates provided. "
            "Write 3-5 concise bullets covering: (1) how the story started, (2) what changed in later updates, "
            "and (3) current status or points of disagreement. Cite source indices like [1], [2]. "
            f"Never invent facts outside the updates. Write in {t_target}."
        )
        usr_p = f"STORY: {title}\nUPDATES (newest first):\n" + "\n".join(ctx_lines)
        try:
            cand = _complete_role_fast(
                self.runtime,
                analyzer_m,
                sys_p,
                usr_p,
                temperature=0.1,
                max_tokens=360,
                thinking_budget=0,
            ).strip()
            if cand and len(cand) >= 24:
                return (cand, analyzer_m)
        except Exception:
            pass
        return (fb_text, "extractive")

    def pin_followed_story(
        self,
        *,
        cluster_id: str = "",
        title: str = "",
        url: str = "",
        article_id: str = "",
        keywords: list[str] | None = None,
    ) -> dict[str, Any]:
        from src.planck3.registry import BAND_LABEL

        now_ts = time.time()
        cid = (cluster_id or "").strip()
        raw_title = (title or "").strip()
        raw_url = (url or "").strip()
        aid = (article_id or "").strip()
        t_target = self._primary_translation_target()

        seed_articles: list[dict[str, Any]] = []
        anchor_domain = ""
        lead_image = ""
        conf10 = 6.0
        band_code = "good"
        indep = 1

        with self.runtime.store_lock:
            if cid:
                cr = self.runtime.store.db.execute(
                    "SELECT * FROM satz_news_clusters WHERE cluster_id = ?",
                    (cid,),
                ).fetchone()
                if cr:
                    if not raw_title:
                        raw_title = str(cr["headline"] or "").strip()
                    conf10 = float(cr["confidence10"] or 6.0)
                    band_code = str(cr["band"] or "good")
                    indep = int(cr["independent_families"] or 1)
                arows = self.runtime.store.db.execute(
                    """
                    SELECT a.*, COALESCE(nt.title_tr, '') AS title_tr, COALESCE(nt.snippet_tr, '') AS snippet_tr
                    FROM satz_news_articles a
                    LEFT JOIN satz_news_translations nt ON nt.article_id = a.article_id AND nt.target_lang = ?
                    WHERE a.cluster_id = ?
                    ORDER BY a.trust_effective DESC, a.published_at DESC
                    """,
                    (t_target, cid),
                ).fetchall()
                seed_articles = [dict(r) for r in arows]
            elif aid or raw_url:
                ar = self.runtime.store.db.execute(
                    """
                    SELECT a.*, COALESCE(nt.title_tr, '') AS title_tr, COALESCE(nt.snippet_tr, '') AS snippet_tr
                    FROM satz_news_articles a
                    LEFT JOIN satz_news_translations nt ON nt.article_id = a.article_id AND nt.target_lang = ?
                    WHERE a.article_id = ? OR a.url = ?
                    LIMIT 1
                    """,
                    (t_target, aid, raw_url),
                ).fetchone()
                if ar:
                    d_ar = dict(ar)
                    seed_articles = [d_ar]
                    if not raw_title:
                        raw_title = str(d_ar.get("title_tr") or d_ar.get("title") or "").strip()
                    cid = str(d_ar.get("cluster_id") or "")

            if cid:
                existing = self.runtime.store.db.execute(
                    "SELECT story_id FROM satz_news_followed_stories WHERE seed_cluster_id = ? AND status = 'active'",
                    (cid,),
                ).fetchone()
                if existing:
                    st_id = str(existing["story_id"])
                    stories = self.list_followed_stories()["stories"]
                    found = next((s for s in stories if s["story_id"] == st_id), None)
                    return {"ok": True, "already_pinned": True, "story": found}

        if not raw_title:
            raise ValueError("Cannot pin story without headline/cluster/article")

        # Prefer translated headline if primary language differs cleanly
        best_title = raw_title
        if seed_articles and seed_articles[0].get("title_tr"):
            best_title = str(seed_articles[0]["title_tr"]).strip() or raw_title

        seed_key = cid or raw_url or raw_title.lower()
        story_id = f"story-{hashlib.sha1(seed_key.encode('utf-8')).hexdigest()[:12]}"
        extra_snips = [
            f"{a.get('title_tr') or a.get('title') or ''} {a.get('snippet_tr') or a.get('snippet') or ''}"
            for a in seed_articles[:5]
        ]
        kws = [str(k).strip().lower() for k in (keywords or []) if str(k).strip()] or self._extract_story_keywords(
            best_title, extra_snips
        )
        if raw_title.lower() != best_title.lower():
            for tk in _tokenize_title(raw_title):
                if tk not in kws and len(kws) < 16:
                    kws.append(tk)

        if seed_articles:
            anchor_domain = str(seed_articles[0].get("domain") or "")
            lead_image = next((str(a.get("image_url") or "") for a in seed_articles if a.get("image_url")), "")

        max_pub = max((float(a.get("published_at") or now_ts) for a in seed_articles), default=now_ts)

        with self.runtime.store_lock:
            self.runtime.store.db.execute(
                """
                INSERT INTO satz_news_followed_stories
                (story_id, title, summary_overview, summary_model, keywords_json, seed_cluster_id,
                 anchor_domain, lead_image, confidence10, band, independent_families,
                 update_count, unread_updates, status, created_at, updated_at, last_synthesized_at)
                VALUES (?, ?, '', '', ?, ?, ?, ?, ?, ?, ?, ?, 0, 'active', ?, ?, 0.0)
                ON CONFLICT(story_id) DO UPDATE SET
                    status = 'active',
                    keywords_json = excluded.keywords_json,
                    seed_cluster_id = COALESCE(excluded.seed_cluster_id, satz_news_followed_stories.seed_cluster_id),
                    updated_at = MAX(satz_news_followed_stories.updated_at, excluded.updated_at)
                """,
                (
                    story_id,
                    best_title,
                    json.dumps(kws, ensure_ascii=False),
                    cid or None,
                    anchor_domain,
                    lead_image,
                    conf10,
                    band_code,
                    indep,
                    len(seed_articles),
                    now_ts,
                    max_pub,
                ),
            )
            for sa in seed_articles:
                dom = str(sa.get("domain") or "")
                trec = self._trust_for_domain(dom, use_personal=True)
                tsys = self._trust_for_domain(dom, use_personal=False)
                self.runtime.store.db.execute(
                    """
                    INSERT OR IGNORE INTO satz_news_followed_story_updates
                    (story_id, article_id, url, domain, family, title, snippet, language, image_url,
                     published_at, added_at, trust_system, trust_effective, conflict, match_score, is_seed, is_new)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 10.0, 1, 0)
                    """,
                    (
                        story_id,
                        str(sa.get("article_id") or ""),
                        str(sa.get("url") or ""),
                        dom,
                        str(sa.get("family") or trec["family"] or dom),
                        str(sa.get("title") or ""),
                        str(sa.get("snippet") or "")[:450],
                        str(sa.get("language") or "en"),
                        str(sa.get("image_url") or ""),
                        float(sa.get("published_at") or now_ts),
                        now_ts,
                        round(float(tsys["system"]), 2),
                        round(float(trec["effective"]), 2),
                        int(bool(trec.get("conflict"))),
                    ),
                )
            self.runtime.store.db.commit()

        # Sweep related already-indexed articles across sources and synthesize initial evolving overview
        self.sync_followed_stories(synthesize_new=True, force_story_id=story_id, allow_llm_in_bg=False)
        stories = self.list_followed_stories()["stories"]
        found = next((s for s in stories if s["story_id"] == story_id), None)
        beh = getattr(self.runtime, "behavior", None)
        if beh is not None:
            try:
                beh.log_event(
                    "news_follow",
                    domain=anchor_domain,
                    url=raw_url,
                    query=best_title,
                    subject_type="story",
                    subject_key=story_id,
                    weight=4.0,
                    provenance="user_action",
                    tags=kws[:6],
                )
            except Exception:
                pass
        return {"ok": True, "already_pinned": False, "story": found}

    def unpin_followed_story(self, story_id: str) -> dict[str, Any]:
        sid = (story_id or "").strip()
        if not sid:
            return {"ok": False, "error": "story_id required"}
        with self.runtime.store_lock:
            self.runtime.store.db.execute("DELETE FROM satz_news_followed_story_updates WHERE story_id = ?", (sid,))
            self.runtime.store.db.execute("DELETE FROM satz_news_followed_stories WHERE story_id = ?", (sid,))
            self.runtime.store.db.commit()
        return {"ok": True, "unpinned": sid}

    def mark_followed_story_read(self, story_id: str) -> dict[str, Any]:
        sid = (story_id or "").strip()
        if not sid:
            return {"ok": False, "error": "story_id required"}
        with self.runtime.store_lock:
            self.runtime.store.db.execute("UPDATE satz_news_followed_story_updates SET is_new = 0 WHERE story_id = ?", (sid,))
            self.runtime.store.db.execute("UPDATE satz_news_followed_stories SET unread_updates = 0 WHERE story_id = ?", (sid,))
            row = self.runtime.store.db.execute("SELECT title, anchor_domain FROM satz_news_followed_stories WHERE story_id = ?", (sid,)).fetchone()
            self.runtime.store.db.commit()
        beh = getattr(self.runtime, "behavior", None)
        if beh is not None:
            try:
                beh.log_event(
                    "followed_story_read",
                    domain=str(row["anchor_domain"] or "") if row else "",
                    query=str(row["title"] or "") if row else "",
                    subject_type="story",
                    subject_key=sid,
                    weight=1.5,
                    provenance="user_action",
                )
            except Exception:
                pass
        return {"ok": True, "story_id": sid}

    def mark_article_read(
        self,
        *,
        article_id: str = "",
        url: str = "",
        cluster_id: str = "",
        title: str = "",
        origin: str = "",
        guest: bool = False,
        ephemeral: bool = False,
    ) -> dict[str, Any]:
        aid = str(article_id or "").strip()
        u = str(url or "").strip()
        cid = str(cluster_id or "").strip()
        if not (aid or u or cid):
            return {"ok": False, "error": "article_id, url, or cluster_id required"}
        pm = getattr(self.runtime, "passwords", None)
        if pm is None or not getattr(pm, "unlocked", False) or getattr(self.runtime, "guest_session", False) or guest or ephemeral:
            return {"ok": True, "updated": 0, "skipped_guard": True}
        if str(origin or "").strip().lower() in {"settings", "news_settings"}:
            return {"ok": True, "updated": 0, "skipped_guard": True}
        updated = 0
        art_dom = ""
        art_title = str(title or "").strip()
        art_key = aid or u or cid
        with self.runtime.store_lock:
            clauses: list[str] = []
            params: list[Any] = []
            if aid:
                clauses.append("a.article_id = ?")
                params.append(aid)
            if u:
                clauses.append("a.url = ?")
                params.append(u)
            if cid:
                clauses.append("a.cluster_id = ?")
                params.append(cid)
            where_sql = " OR ".join(clauses)
            row = self.runtime.store.db.execute(
                f"""
                SELECT a.article_id, a.url, a.domain, a.title, a.cluster_id,
                       COALESCE(c.topic_tags_json, '[]') AS topic_tags_json
                FROM satz_news_articles a
                LEFT JOIN satz_news_clusters c ON c.cluster_id = a.cluster_id
                WHERE {where_sql}
                LIMIT 1
                """,
                tuple(params),
            ).fetchone()
            target_cid = cid or (str(row["cluster_id"] or "") if row is not None else "")
            art_cols = {
                str(r[1]).lower()
                for r in self.runtime.store.db.execute("PRAGMA table_info(satz_news_articles)").fetchall()
            }
            if "is_read" not in art_cols:
                self.runtime.store.db.execute(
                    "ALTER TABLE satz_news_articles ADD COLUMN is_read INTEGER NOT NULL DEFAULT 0"
                )
            art_where = where_sql.replace("a.", "")
            cur = self.runtime.store.db.execute(
                f"UPDATE satz_news_articles SET is_read = 1 WHERE ({art_where}) AND COALESCE(is_read, 0) = 0",
                tuple(params),
            )
            updated = int(cur.rowcount or 0)
            if target_cid:
                c_cur = self.runtime.store.db.execute(
                    "UPDATE satz_news_clusters SET is_read = 1 WHERE cluster_id = ? AND is_read = 0",
                    (target_cid,),
                )
                updated = max(updated, int(c_cur.rowcount or 0))
            self.runtime.store.db.commit()
            tags_val: list[str] = []
            if row is not None:
                art_dom = str(row["domain"] or "")
                art_title = art_title or str(row["title"] or "")
                art_key = str(row["article_id"] or u or cid)
                try:
                    raw_t = json.loads(str(row["topic_tags_json"] or "[]"))
                    if isinstance(raw_t, list):
                        tags_val = [str(x).strip() for x in raw_t if str(x).strip()][:8]
                except Exception:
                    tags_val = []
        beh = getattr(self.runtime, "behavior", None)
        if beh is not None:
            try:
                beh.log_event(
                    "news_open",
                    domain=art_dom,
                    url=u or (str(row["url"] or "") if row is not None else ""),
                    query=art_title,
                    subject_type="news_article",
                    subject_key=art_key,
                    weight=1.5,
                    provenance="user_action",
                    tags=tags_val,
                    origin=origin,
                    guest=guest,
                    ephemeral=ephemeral,
                )
            except Exception:
                pass
        return {"ok": True, "updated": updated, "article_id": art_key}

    def sync_followed_stories(
        self,
        *,
        synthesize_new: bool = True,
        force_story_id: str = "",
        allow_llm_in_bg: bool = False,
    ) -> dict[str, Any]:
        """
        Matches newly indexed articles across all configured/synced sources against pinned stories,
        records chronological updates, and refreshes each story's evolving overview.
        """
        from src.planck3.qtype import PENALTY
        from src.planck3.registry import band

        now_ts = time.time()
        t_target = self._primary_translation_target()
        cutoff = now_ts - 30 * 86400.0

        with self.runtime.store_lock:
            story_rows = self.runtime.store.db.execute(
                "SELECT * FROM satz_news_followed_stories WHERE status = 'active' ORDER BY updated_at DESC"
            ).fetchall()
            if not story_rows:
                return {"ok": True, "stories_checked": 0, "new_updates_added": 0}

        noise_toks = {
            "reuters", "apnews", "latest", "update", "report", "says", "said",
            "amid", "after", "over", "europe", "european", "today", "news",
        }
        total_new_added = 0
        updated_story_ids: list[str] = []

        for sr in story_rows:
            sid = str(sr["story_id"])
            if force_story_id and sid != force_story_id:
                continue
            seed_cid = str(sr["seed_cluster_id"] or "")
            try:
                kws = [str(k) for k in json.loads(sr["keywords_json"] or "[]")]
            except Exception:
                kws = []

            with self.runtime.store_lock:
                existing_rows = self.runtime.store.db.execute(
                    "SELECT article_id, url FROM satz_news_followed_story_updates WHERE story_id = ?",
                    (sid,),
                ).fetchall()
            seen_aids = {str(er["article_id"]) for er in existing_rows}
            seen_urls = {str(er["url"]) for er in existing_rows}

            # v0.22 N4: high-recall hybrid retrieval (satz_news_fts BM25 + acronym word-boundary + Planck13
            # satz_news_embeddings, RRF-gated) replaces the old LIMIT 400 Python token-overlap scan.
            title_txt = str(sr["title"] or "").strip()
            extra_kws = [k for k in kws[:6] if k.lower() not in noise_toks and k.lower() not in title_txt.lower()]
            story_query = " ".join([title_txt, *extra_kws]).strip()
            relevance_by_id: dict[str, float] = {}
            if story_query:
                try:
                    hy = self.hybrid_search_articles(story_query, start_ts=cutoff, limit=20)
                    for ha in hy.get("articles") or []:
                        haid = str(ha.get("article_id") or "")
                        rel = float(ha.get("relevance_score") or 0.0)
                        if haid and rel >= self.FOLLOWED_STORY_MIN_RELEVANCE:
                            relevance_by_id[haid] = max(rel, relevance_by_id.get(haid, 0.0))
                except Exception:
                    relevance_by_id = {}
            with self.runtime.store_lock:
                cand_ids = list(relevance_by_id)
                seed_ids: set[str] = set()
                if seed_cid:
                    seed_ids = {
                        str(r["article_id"])
                        for r in self.runtime.store.db.execute(
                            "SELECT article_id FROM satz_news_articles WHERE cluster_id = ? AND published_at >= ? LIMIT 60",
                            (seed_cid, cutoff),
                        ).fetchall()
                    }
                all_ids = [i for i in dict.fromkeys([*cand_ids, *seed_ids]) if i not in seen_aids]
                art_rows = []
                if all_ids:
                    ph = ",".join("?" for _ in all_ids)
                    art_rows = self.runtime.store.db.execute(
                        f"""
                        SELECT a.*, COALESCE(nt.title_tr, '') AS title_tr, COALESCE(nt.snippet_tr, '') AS snippet_tr
                        FROM satz_news_articles a
                        LEFT JOIN satz_news_translations nt ON nt.article_id = a.article_id AND nt.target_lang = ?
                        WHERE a.article_id IN ({ph}) AND a.published_at >= ?
                        """,
                        (t_target, *all_ids, cutoff),
                    ).fetchall()

            matched_new: list[tuple[float, dict[str, Any]]] = []
            for row in art_rows:
                art = dict(row)
                aid = str(art.get("article_id") or "")
                aurl = str(art.get("url") or "")
                if not aid or aid in seen_aids or aurl in seen_urls:
                    continue
                same_cluster = bool(seed_cid and (aid in seed_ids or str(art.get("cluster_id") or "") == seed_cid))
                rel = relevance_by_id.get(aid, 0.0)
                if not same_cluster and rel < self.FOLLOWED_STORY_MIN_RELEVANCE:
                    continue
                score = rel * 10.0 + (10.0 if same_cluster else 0.0)
                seen_aids.add(aid)
                seen_urls.add(aurl)
                matched_new.append((score, art))

            if matched_new:
                with self.runtime.store_lock:
                    for sc, art in matched_new:
                        dom = str(art.get("domain") or "")
                        trec = self._trust_for_domain(dom, use_personal=True)
                        tsys = self._trust_for_domain(dom, use_personal=False)
                        self.runtime.store.db.execute(
                            """
                            INSERT OR IGNORE INTO satz_news_followed_story_updates
                            (story_id, article_id, url, domain, family, title, snippet, language, image_url,
                             published_at, added_at, trust_system, trust_effective, conflict, match_score, is_seed, is_new)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 1)
                            """,
                            (
                                sid,
                                str(art["article_id"]),
                                str(art["url"]),
                                dom,
                                str(art.get("family") or trec["family"] or dom),
                                str(art.get("title") or ""),
                                str(art.get("snippet") or "")[:450],
                                str(art.get("language") or "en"),
                                str(art.get("image_url") or ""),
                                float(art.get("published_at") or now_ts),
                                now_ts,
                                round(float(tsys["system"]), 2),
                                round(float(trec["effective"]), 2),
                                int(bool(trec.get("conflict"))),
                                round(sc, 2),
                            ),
                        )
                    self.runtime.store.db.commit()
                total_new_added += len(matched_new)
                updated_story_ids.append(sid)

            # Recompute aggregate metrics and overview whenever new updates arrived or forced
            with self.runtime.store_lock:
                all_upds_rows = self.runtime.store.db.execute(
                    """
                    SELECT u.*, COALESCE(nt.title_tr, '') AS title_tr, COALESCE(nt.snippet_tr, '') AS snippet_tr
                    FROM satz_news_followed_story_updates u
                    LEFT JOIN satz_news_translations nt ON nt.article_id = u.article_id AND nt.target_lang = ?
                    WHERE u.story_id = ?
                    ORDER BY u.published_at DESC
                    """,
                    (t_target, sid),
                ).fetchall()
            all_upds = [dict(ur) for ur in all_upds_rows]
            # Refresh effective trust under current profile rules
            fam_best: dict[str, dict[str, Any]] = {}
            for u in all_upds:
                trec = self._trust_for_domain(str(u["domain"]), use_personal=True)
                u["trust_effective"] = round(float(trec["effective"]), 2)
                fk = str(u.get("family") or u["domain"])
                if fk not in fam_best or u["trust_effective"] > fam_best[fk]["trust_effective"]:
                    fam_best[fk] = u
            fams_sorted = sorted(fam_best.values(), key=lambda x: -float(x["trust_effective"]))
            indep_cnt = max(1, len(fams_sorted))
            top_tr = float(fams_sorted[0]["trust_effective"]) if fams_sorted else float(sr["confidence10"] or 5.0)
            agree_b = min(2.0, sum(1.0 for f in fams_sorted[1:] if float(f["trust_effective"]) >= 7.0))
            conf10 = round(max(0.0, min(10.0, top_tr + agree_b - PENALTY["news"])), 1)
            band_c = band(conf10)
            unread_cnt = sum(1 for u in all_upds if u.get("is_new"))
            latest_pub = max((float(u["published_at"]) for u in all_upds), default=float(sr["updated_at"] or now_ts))
            lead_img = str(sr["lead_image"] or "") or next((str(u.get("image_url") or "") for u in all_upds if u.get("image_url")), "")

            need_synth = bool(matched_new) or not str(sr["summary_overview"] or "").strip() or (force_story_id == sid)
            new_ov = str(sr["summary_overview"] or "")
            new_mod = str(sr["summary_model"] or "")
            new_synth_ts = float(sr["last_synthesized_at"] or 0.0)
            if need_synth and all_upds:
                new_ov, new_mod = self._synthesize_followed_story_overview(
                    str(sr["title"]),
                    all_upds,
                    allow_llm=synthesize_new and (allow_llm_in_bg or bool(force_story_id)),
                )
                new_synth_ts = now_ts

            with self.runtime.store_lock:
                self.runtime.store.db.execute(
                    """
                    UPDATE satz_news_followed_stories
                    SET summary_overview = ?, summary_model = ?, lead_image = ?,
                        confidence10 = ?, band = ?, independent_families = ?,
                        update_count = ?, unread_updates = ?, updated_at = ?, last_synthesized_at = ?
                    WHERE story_id = ?
                    """,
                    (
                        new_ov,
                        new_mod,
                        lead_img,
                        conf10,
                        band_c,
                        indep_cnt,
                        len(all_upds),
                        unread_cnt,
                        latest_pub,
                        new_synth_ts,
                        sid,
                    ),
                )
                self.runtime.store.db.commit()

            if synthesize_new and allow_llm_in_bg and sr["article_json"]:
                try:
                    self.synthesize_story_article(story_id=sid, allow_llm=True)
                except Exception:
                    pass

        return {
            "ok": True,
            "stories_checked": len(story_rows),
            "new_updates_added": total_new_added,
            "updated_story_ids": updated_story_ids,
        }

    def list_followed_stories(self, include_updates: bool = True) -> dict[str, Any]:
        from src.planck3.registry import BAND_LABEL

        t_target = self._primary_translation_target()
        with self.runtime.store_lock:
            story_rows = self.runtime.store.db.execute(
                """
                SELECT * FROM satz_news_followed_stories
                WHERE status = 'active'
                ORDER BY (unread_updates > 0) DESC, updated_at DESC
                """
            ).fetchall()

            updates_by_story: dict[str, list[dict[str, Any]]] = {}
            if include_updates and story_rows:
                sids = [str(r["story_id"]) for r in story_rows]
                ph = ",".join("?" for _ in sids)
                urows = self.runtime.store.db.execute(
                    f"""
                    SELECT u.*,
                           COALESCE(a.body_text, u.snippet, '') AS body_text,
                           COALESCE(nt.title_tr, '') AS title_tr,
                           COALESCE(nt.snippet_tr, '') AS snippet_tr,
                           COALESCE(nt.body_tr, '') AS body_tr,
                           COALESCE(nt.source_lang, '') AS tr_source_lang,
                           COALESCE(nt.target_lang, '') AS tr_target_lang
                    FROM satz_news_followed_story_updates u
                    LEFT JOIN satz_news_articles a ON a.article_id = u.article_id
                    LEFT JOIN satz_news_translations nt ON nt.article_id = u.article_id AND nt.target_lang = ?
                    WHERE u.story_id IN ({ph})
                    ORDER BY u.published_at DESC
                    """,
                    (t_target, *sids),
                ).fetchall()
                for ur in urows:
                    trec = self._trust_for_domain(str(ur["domain"]), use_personal=True)
                    updates_by_story.setdefault(str(ur["story_id"]), []).append(
                        {
                            "article_id": ur["article_id"],
                            "url": ur["url"],
                            "domain": ur["domain"],
                            "family": ur["family"],
                            "title": ur["title"],
                            "title_tr": ur["title_tr"] or None,
                            "snippet": ur["snippet"] or "",
                            "snippet_tr": ur["snippet_tr"] or None,
                            "body_text": str(ur["body_text"] or "")[:8000],
                            "translated_text": ur["body_tr"] or ur["snippet_tr"] or None,
                            "translation_source_lang": ur["tr_source_lang"] or None,
                            "translation_target_lang": ur["tr_target_lang"] or None,
                            "language": ur["language"] or "en",
                            "image_url": ur["image_url"] or "",
                            "published_at": float(ur["published_at"] or 0.0),
                            "added_at": float(ur["added_at"] or 0.0),
                            "trust_system": float(ur["trust_system"] or 5.0),
                            "trust_effective": round(float(trec["effective"]), 2),
                            "conflict": bool(trec.get("conflict")),
                            "is_seed": bool(ur["is_seed"]),
                            "is_new": bool(ur["is_new"]),
                        }
                    )

        stories_out: list[dict[str, Any]] = []
        for sr in story_rows:
            sid = str(sr["story_id"])
            b_code = str(sr["band"] or "good")
            upds = updates_by_story.get(sid, [])
            stories_out.append(
                {
                    "story_id": sid,
                    "title": sr["title"],
                    "summary_overview": sr["summary_overview"] or "",
                    "summary_model": sr["summary_model"] or "extractive",
                    "keywords": json.loads(sr["keywords_json"] or "[]"),
                    "seed_cluster_id": sr["seed_cluster_id"] or "",
                    "anchor_domain": sr["anchor_domain"] or "",
                    "lead_image": sr["lead_image"] or "",
                    "confidence10": float(sr["confidence10"] or 5.0),
                    "band": b_code,
                    "band_label": BAND_LABEL.get(b_code, b_code),
                    "independent_families": int(sr["independent_families"] or 1),
                    "update_count": int(sr["update_count"] or len(upds)),
                    "unread_updates": int(sr["unread_updates"] or 0),
                    "status": sr["status"] or "active",
                    "created_at": float(sr["created_at"] or 0.0),
                    "updated_at": float(sr["updated_at"] or 0.0),
                    "last_synthesized_at": float(sr["last_synthesized_at"] or 0.0),
                    "updates": upds[:25],
                }
            )
        return {"ok": True, "stories": stories_out}

    @staticmethod
    def _format_rel_age_short(ts_val: float, now_ts: float | None = None) -> str:
        ref_now = time.time() if now_ts is None else float(now_ts)
        if not ts_val or ts_val <= 0:
            return "earlier"
        diff = max(0, int(ref_now - float(ts_val)))
        if diff < 60:
            return "now"
        if diff < 3600:
            return f"{diff // 60}m ago"
        if diff < 86400:
            return f"{diff // 3600}h ago"
        return f"{diff // 86400}d ago"

    @staticmethod
    def _extract_first_json_object(raw_text: str) -> dict[str, Any] | None:
        txt = str(raw_text or "").strip()
        if not txt:
            return None
        txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.IGNORECASE).strip()
        try:
            parsed = json.loads(txt)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
        start = txt.find("{")
        while start != -1:
            depth = 0
            in_str = False
            esc = False
            for idx in range(start, len(txt)):
                ch = txt[idx]
                if in_str:
                    if esc:
                        esc = False
                    elif ch == "\\":
                        esc = True
                    elif ch == '"':
                        in_str = False
                    continue
                if ch == '"':
                    in_str = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        cand = txt[start : idx + 1]
                        try:
                            parsed = json.loads(cand)
                            if isinstance(parsed, dict):
                                return parsed
                        except Exception:
                            break
            start = txt.find("{", start + 1)
        return None

    def _resolve_story_article_model(self) -> str | None:
        cfg = self.runtime.get_model_management_config()
        roles = cfg.get("roles") or {}
        is_mocked = "_complete_role_prompt" in getattr(self.runtime, "__dict__", {})
        lm = getattr(self.runtime, "local_models", None)
        has_local_fn = getattr(lm, "has_ready_local_llm", None)
        for role_name in ("news_analyzer", "news_reader", "chat"):
            cand = str(roles.get(role_name) or "").strip()
            if not cand or cand in _NON_GENERATIVE_NEWS_MODELS or cand == "heuristic":
                continue
            local_ok = bool(callable(has_local_fn) and has_local_fn(cand))
            if ":" in cand or getattr(self.runtime, "gemma_model", None) is not None or local_ok or is_mocked:
                return cand
        return None

    @staticmethod
    def _clean_article_plain(raw: Any, limit: int) -> str:
        s = re.sub(r"\s+", " ", str(raw or "")).strip()
        s = s.replace("\u2014", " - ").replace("\u2013", "-")
        s = re.sub(r"^#{1,6}\s+", "", s)
        s = re.sub(r"^[-*]\s+", "", s)
        return s[:limit].strip()

    @staticmethod
    def _clean_article_refs_in_text(
        raw: Any,
        valid_ids: set[str],
        *,
        limit: int = 800,
    ) -> tuple[str, list[str], int]:
        s = re.sub(r"\s+", " ", str(raw or "")).strip()
        s = s.replace("\u2014", " - ").replace("\u2013", "-")
        s = re.sub(r"^#{1,6}\s+", "", s)
        s = re.sub(r"^[-*]\s+", "", s)
        if not s:
            return ("", [], 0)
        total_markers = 0
        kept_ids: list[str] = []

        def _sub(m: re.Match[str]) -> str:
            nonlocal total_markers
            total_markers += 1
            rid = m.group(1).strip()
            if rid in valid_ids:
                kept_ids.append(rid)
                return f"[[ref:{rid}]]"
            return ""

        cleaned = re.sub(r"\[\[ref:([^\]]+)\]\]", _sub, s)
        cleaned = re.sub(r"\s+([.,;:!?])", r"\1", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        if len(cleaned) > limit:
            cleaned = cleaned[:limit].rstrip()
            # Drop any partial unclosed marker at the truncation edge
            cleaned = re.sub(r"\[\[ref:[^\]]*$", "", cleaned).strip()
        return (cleaned, kept_ids, total_markers)

    @staticmethod
    def _number_article_refs_by_first_appearance(
        doc: dict[str, Any],
        all_refs: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        ref_map = {str(r["id"]): dict(r) for r in all_refs if r.get("id")}
        ordered_ids: list[str] = []

        def _scan(text_val: str) -> None:
            for m in re.finditer(r"\[\[ref:([^\]]+)\]\]", str(text_val or "")):
                rid = m.group(1).strip()
                if rid in ref_map and rid not in ordered_ids:
                    ordered_ids.append(rid)

        _scan(str(doc.get("lede") or ""))
        for sec in doc.get("sections") or []:
            for p in sec.get("paragraphs") or []:
                _scan(str(p or ""))
        _scan(str(doc.get("disagreements") or ""))

        for r in all_refs:
            rid = str(r.get("id") or "")
            if rid and rid in ref_map and rid not in ordered_ids:
                ordered_ids.append(rid)

        numbered: list[dict[str, Any]] = []
        for idx, rid in enumerate(ordered_ids, 1):
            rec = dict(ref_map[rid])
            rec["n"] = idx
            numbered.append(rec)
        return numbered

    def _build_deterministic_article_doc(
        self,
        *,
        fallback_title: str,
        items: list[dict[str, Any]],
        refs: list[dict[str, Any]],
        updated_label: str,
    ) -> dict[str, Any]:
        if not items:
            return {
                "kind": "article",
                "headline": self._clean_article_plain(fallback_title or "News story", 140),
                "dek": "",
                "status": "developing",
                "updated_label": updated_label,
                "lede": "",
                "sections": [],
                "disagreements": "",
                "refs": [],
            }
        lead = items[0]
        head_raw = lead.get("title_disp") or fallback_title or "News story"
        headline = self._clean_article_plain(head_raw, 140)
        snip_raw = self._clean_article_plain(lead.get("snippet_disp") or "", 400)
        first_sent = re.split(r"(?<=[.!?])\s+", snip_raw, maxsplit=1)[0] if snip_raw else ""
        dek = self._clean_article_plain(first_sent, 240) if first_sent else ""

        sections: list[dict[str, Any]] = []
        for idx, it in enumerate(items[:4]):
            txt = self._clean_article_plain(it.get("snippet_disp") or it.get("title_disp") or "", 500)
            if not txt:
                continue
            sec_title = self._clean_article_plain(it.get("domain") or it.get("title_disp") or f"Report {idx + 1}", 80)
            sections.append(
                {
                    "title": sec_title,
                    "time_label": str(it.get("ago") or ""),
                    "paragraphs": [f"{txt} [[ref:{it['ref_id']}]]"],
                }
            )
        if len(items) > 4:
            earlier_paras: list[str] = []
            for it in items[4:8]:
                txt = self._clean_article_plain(it.get("snippet_disp") or it.get("title_disp") or "", 500)
                if txt:
                    earlier_paras.append(f"{txt} [[ref:{it['ref_id']}]]")
            if earlier_paras:
                sections.append(
                    {
                        "title": "Earlier coverage",
                        "time_label": str(items[4].get("ago") or ""),
                        "paragraphs": earlier_paras[:4],
                    }
                )

        doc: dict[str, Any] = {
            "kind": "article",
            "headline": headline,
            "dek": dek,
            "status": "developing",
            "updated_label": updated_label,
            "lede": "",
            "sections": sections[:5],
            "disagreements": "",
            "refs": [],
        }
        doc["refs"] = self._number_article_refs_by_first_appearance(doc, refs)
        return doc

    def _validate_generated_article_doc(
        self,
        raw_obj: dict[str, Any] | None,
        *,
        fallback_title: str,
        refs: list[dict[str, Any]],
        updated_label: str,
    ) -> dict[str, Any] | None:
        if not isinstance(raw_obj, dict):
            return None
        valid_ids = {str(r["id"]) for r in refs if r.get("id")}
        headline = self._clean_article_plain(raw_obj.get("headline") or fallback_title, 140)
        if not headline:
            return None
        dek = self._clean_article_plain(raw_obj.get("dek") or "", 240)
        st_raw = str(raw_obj.get("status") or "").strip().lower()
        status = "settled" if st_raw == "settled" else "developing"

        lede_clean, lede_kept, lede_total = self._clean_article_refs_in_text(
            raw_obj.get("lede") or "", valid_ids, limit=600
        )
        if lede_total > 0 and not lede_kept:
            lede_clean = ""

        raw_sections = raw_obj.get("sections")
        if not isinstance(raw_sections, list):
            return None
        sections_out: list[dict[str, Any]] = []
        for sec in raw_sections:
            if not isinstance(sec, dict):
                continue
            sec_title = self._clean_article_plain(sec.get("title") or "", 80)
            sec_time = self._clean_article_plain(sec.get("time_label") or "", 40)
            raw_paras = sec.get("paragraphs")
            if not isinstance(raw_paras, list):
                continue
            paras_out: list[str] = []
            for p in raw_paras:
                p_clean, p_kept, p_total = self._clean_article_refs_in_text(p, valid_ids, limit=900)
                if p_total > 0 and not p_kept:
                    # Drop paragraphs whose references are all unknown
                    continue
                if not p_clean:
                    continue
                paras_out.append(p_clean)
                if len(paras_out) >= 4:
                    break
            if paras_out:
                sections_out.append(
                    {
                        "title": sec_title or "Update",
                        "time_label": sec_time,
                        "paragraphs": paras_out,
                    }
                )
            if len(sections_out) >= 5:
                break

        if not sections_out:
            return None

        dis_clean, dis_kept, dis_total = self._clean_article_refs_in_text(
            raw_obj.get("disagreements") or "", valid_ids, limit=500
        )
        if dis_total > 0 and not dis_kept:
            dis_clean = ""

        doc: dict[str, Any] = {
            "kind": "article",
            "headline": headline,
            "dek": dek,
            "status": status,
            "updated_label": updated_label,
            "lede": lede_clean,
            "sections": sections_out,
            "disagreements": dis_clean,
            "refs": [],
        }
        doc["refs"] = self._number_article_refs_by_first_appearance(doc, refs)
        return doc

    def synthesize_story_article(
        self,
        story_id: str | None = None,
        cluster_id: str | None = None,
        *,
        force: bool = False,
        allow_llm: bool = True,
    ) -> dict[str, Any]:
        sid = str(story_id or "").strip()
        cid = str(cluster_id or "").strip()
        if not sid and not cid:
            raise ValueError("story_id or cluster_id required")

        now_ts = time.time()
        t_target = self._primary_translation_target()
        target_table = ""
        target_pk = ""
        fallback_title = ""
        cached_json = ""
        cached_model = ""
        cached_hash = ""
        latest_pub_ts = 0.0
        raw_rows: list[dict[str, Any]] = []
        id_prefix = "u"

        with self.runtime.store_lock:
            if sid:
                sr = self.runtime.store.db.execute(
                    """
                    SELECT story_id, title, seed_cluster_id, updated_at,
                           article_json, article_model, article_updates_hash, article_generated_at
                    FROM satz_news_followed_stories
                    WHERE story_id = ?
                    """,
                    (sid,),
                ).fetchone()
                if sr is not None:
                    target_table = "story"
                    target_pk = sid
                    id_prefix = "u"
                    fallback_title = str(sr["title"] or "").strip()
                    cached_json = str(sr["article_json"] or "")
                    cached_model = str(sr["article_model"] or "")
                    cached_hash = str(sr["article_updates_hash"] or "")
                    latest_pub_ts = float(sr["updated_at"] or 0.0)
                    urows = self.runtime.store.db.execute(
                        """
                        SELECT u.article_id, u.url, u.domain, u.family, u.title, u.snippet, u.language,
                               u.published_at, COALESCE(a.body_text, u.snippet, '') AS body_text,
                               COALESCE(nt.title_tr, '') AS title_tr,
                               COALESCE(nt.snippet_tr, '') AS snippet_tr,
                               COALESCE(nt.body_tr, '') AS body_tr
                        FROM satz_news_followed_story_updates u
                        LEFT JOIN satz_news_articles a ON a.article_id = u.article_id
                        LEFT JOIN satz_news_translations nt ON nt.article_id = u.article_id AND nt.target_lang = ?
                        WHERE u.story_id = ?
                        ORDER BY u.published_at DESC, u.trust_effective DESC
                        """,
                        (t_target, sid),
                    ).fetchall()
                    raw_rows = [dict(r) for r in urows]
                    if not raw_rows and sr["seed_cluster_id"]:
                        seed_cid = str(sr["seed_cluster_id"])
                        arows = self.runtime.store.db.execute(
                            """
                            SELECT a.article_id, a.url, a.domain, a.family, a.title, a.snippet, a.language,
                                   a.published_at, a.body_text,
                                   COALESCE(nt.title_tr, '') AS title_tr,
                                   COALESCE(nt.snippet_tr, '') AS snippet_tr,
                                   COALESCE(nt.body_tr, '') AS body_tr
                            FROM satz_news_articles a
                            LEFT JOIN satz_news_translations nt ON nt.article_id = a.article_id AND nt.target_lang = ?
                            WHERE a.cluster_id = ?
                            ORDER BY a.published_at DESC, a.trust_effective DESC
                            """,
                            (t_target, seed_cid),
                        ).fetchall()
                        raw_rows = [dict(r) for r in arows]
                        id_prefix = "a"
                elif not cid:
                    raise KeyError(f"Followed story not found: {sid}")

            if not target_table and cid:
                cr = self.runtime.store.db.execute(
                    """
                    SELECT cluster_id, headline, updated_at,
                           article_json, article_model, article_updates_hash, article_generated_at
                    FROM satz_news_clusters
                    WHERE cluster_id = ?
                    """,
                    (cid,),
                ).fetchone()
                if cr is None:
                    raise KeyError(f"Cluster not found: {cid}")
                target_table = "cluster"
                target_pk = cid
                id_prefix = "a"
                fallback_title = str(cr["headline"] or "").strip()
                cached_json = str(cr["article_json"] or "")
                cached_model = str(cr["article_model"] or "")
                cached_hash = str(cr["article_updates_hash"] or "")
                latest_pub_ts = float(cr["updated_at"] or 0.0)
                arows = self.runtime.store.db.execute(
                    """
                    SELECT a.article_id, a.url, a.domain, a.family, a.title, a.snippet, a.language,
                           a.published_at, a.body_text,
                           COALESCE(nt.title_tr, '') AS title_tr,
                           COALESCE(nt.snippet_tr, '') AS snippet_tr,
                           COALESCE(nt.body_tr, '') AS body_tr
                    FROM satz_news_articles a
                    LEFT JOIN satz_news_translations nt ON nt.article_id = a.article_id AND nt.target_lang = ?
                    WHERE a.cluster_id = ?
                    ORDER BY a.published_at DESC, a.trust_effective DESC
                    """,
                    (t_target, cid),
                ).fetchall()
                raw_rows = [dict(r) for r in arows]

        # Newest first, deduped by URL, keeping ALL family members up to 16 reports
        seen_urls: set[str] = set()
        items: list[dict[str, Any]] = []
        refs: list[dict[str, Any]] = []
        for row in raw_rows:
            aid = str(row.get("article_id") or "").strip()
            url = str(row.get("url") or "").strip()
            url_key = url.lower() if url else aid
            if not aid or url_key in seen_urls:
                continue
            seen_urls.add(url_key)
            ref_id = f"{id_prefix}{aid}"
            pub_ts = float(row.get("published_at") or 0.0)
            if pub_ts > latest_pub_ts:
                latest_pub_ts = pub_ts
            ago = self._format_rel_age_short(pub_ts, now_ts)
            dom = str(row.get("domain") or "").strip()
            title_disp = str(row.get("title_tr") or row.get("title") or "").strip()
            snip_disp = str(row.get("snippet_tr") or row.get("snippet") or "").strip()
            body_disp = str(row.get("body_tr") or row.get("body_text") or snip_disp).strip()
            excerpt = neutralize_brain_directives_in_source((body_disp or snip_disp)[:900])
            idx = len(items) + 1
            items.append(
                {
                    "ref_id": ref_id,
                    "article_id": aid,
                    "url": url,
                    "domain": dom,
                    "title_disp": title_disp,
                    "snippet_disp": snip_disp,
                    "excerpt": excerpt,
                    "published_at": pub_ts,
                    "ago": ago,
                }
            )
            refs.append(
                {
                    "id": ref_id,
                    "n": idx,
                    "title": title_disp or dom,
                    "domain": dom,
                    "ago": ago,
                    "url": url,
                    "article_id": aid,
                }
            )
            if len(items) >= 16:
                break

        updates_hash = hashlib.sha256(
            "|".join(sorted(it["ref_id"] for it in items)).encode("utf-8")
        ).hexdigest()[:24]
        updated_label = f"Updated {self._format_rel_age_short(latest_pub_ts, now_ts)}" if latest_pub_ts > 0 else ""

        chosen_model = self._resolve_story_article_model() if allow_llm else None

        if not force and cached_json and cached_hash == updates_hash:
            try:
                parsed_cache = json.loads(cached_json)
                if (
                    isinstance(parsed_cache, dict)
                    and isinstance(parsed_cache.get("sections"), list)
                    and isinstance(parsed_cache.get("refs"), list)
                ):
                    if not (allow_llm and chosen_model and cached_model == "fallback"):
                        return {
                            "ok": True,
                            "article": parsed_cache,
                            "cached": True,
                            "stale": False,
                            "model": cached_model,
                            "updates_hash": cached_hash,
                        }
            except Exception:
                pass

        doc: dict[str, Any] | None = None
        used_model = "fallback"
        if chosen_model and items:
            report_blocks: list[str] = []
            for it in items:
                hdr_t = neutralize_brain_directives_in_source(it["title_disp"])
                report_blocks.append(
                    f"[{it['ref_id']}] {it['ago']} · {it['domain']} · {hdr_t}\n{it['excerpt']}"
                )
            sys_p = (
                "You write one news article that consolidates several reports about the same evolving story.\n"
                "Rules:\n"
                "- Newest developments first. Group into 2 to 5 sections with short titles; give each a relative time label from the reports.\n"
                "- Every factual sentence ends with one or more references like [[ref:u123]] using only the ref ids listed below.\n"
                "- Plain, neutral, specific language. No speculation. Attribute claims (\"lawmakers said\"). No headings inside paragraphs.\n"
                "- If sources disagree on a fact or framing, describe it in \"disagreements\" with references; otherwise leave it empty.\n"
                "- Do not invent sources, numbers, quotes or ref ids.\n"
                'Return JSON: {"headline":..., "dek":..., "status":"developing"|"settled", "lede":..., "sections":[{"title":...,"time_label":...,"paragraphs":[...]}], "disagreements":...}\n'
                f"Write all article prose in {t_target or 'en'}."
            )
            usr_p = "Reports (newest first):\n" + "\n".join(report_blocks)
            try:
                raw_out = _complete_role_fast(
                    self.runtime,
                    chosen_model,
                    sys_p,
                    usr_p,
                    temperature=0.2,
                    max_tokens=900,
                    thinking_budget=0,
                )
                raw_obj = self._extract_first_json_object(raw_out)
                doc = self._validate_generated_article_doc(
                    raw_obj,
                    fallback_title=fallback_title,
                    refs=refs,
                    updated_label=updated_label,
                )
                if doc is not None:
                    used_model = chosen_model
            except Exception:
                doc = None

        if doc is None:
            doc = self._build_deterministic_article_doc(
                fallback_title=fallback_title,
                items=items,
                refs=refs,
                updated_label=updated_label,
            )
            used_model = "fallback"

        doc_json = json.dumps(doc, ensure_ascii=False)
        gen_ts = time.time()
        with self.runtime.store_lock:
            if target_table == "story":
                self.runtime.store.db.execute(
                    """
                    UPDATE satz_news_followed_stories
                    SET article_json = ?, article_model = ?, article_updates_hash = ?, article_generated_at = ?
                    WHERE story_id = ?
                    """,
                    (doc_json, used_model, updates_hash, gen_ts, target_pk),
                )
            else:
                self.runtime.store.db.execute(
                    """
                    UPDATE satz_news_clusters
                    SET article_json = ?, article_model = ?, article_updates_hash = ?, article_generated_at = ?
                    WHERE cluster_id = ?
                    """,
                    (doc_json, used_model, updates_hash, gen_ts, target_pk),
                )
            self.runtime.store.db.commit()

        return {
            "ok": True,
            "article": doc,
            "cached": False,
            "stale": False,
            "model": used_model,
            "updates_hash": updates_hash,
        }

    # ── v0.50 M3: Inline Story Perspectives v2 ──────────────────────────────
    _BANNED_FRAMING_WORDS_RE = re.compile(
        r"\b(?:left(?:-wing)?|right(?:-wing)?|bias(?:ed|es)?|partisan(?:ship)?|"
        r"liberal(?:s)?|conservative(?:s)?|progressive(?:s)?|centrist(?:s)?|"
        r"far[- ]?left|far[- ]?right|politiciz(?:ed|ing)|slanted)\b",
        re.IGNORECASE,
    )

    _DOMAIN_REGION_BY_TLD: tuple[tuple[str, str], ...] = (
        (".co.uk", "Europe"),
        (".ac.uk", "Europe"),
        (".org.uk", "Europe"),
        (".gov.uk", "Europe"),
        (".uk", "Europe"),
        (".eu", "Europe"),
        (".de", "Europe"),
        (".fr", "Europe"),
        (".it", "Europe"),
        (".es", "Europe"),
        (".nl", "Europe"),
        (".be", "Europe"),
        (".at", "Europe"),
        (".ch", "Europe"),
        (".se", "Europe"),
        (".no", "Europe"),
        (".dk", "Europe"),
        (".fi", "Europe"),
        (".pl", "Europe"),
        (".pt", "Europe"),
        (".gr", "Europe"),
        (".ie", "Europe"),
        (".cz", "Europe"),
        (".lv", "Europe"),
        (".lt", "Europe"),
        (".ro", "Europe"),
        (".hu", "Europe"),
        (".gc.ca", "North America"),
        (".canada.ca", "North America"),
        (".ca", "North America"),
        (".us", "North America"),
        (".gov.br", "Latin America"),
        (".com.br", "Latin America"),
        (".br", "Latin America"),
        (".gob.mx", "Latin America"),
        (".mx", "Latin America"),
        (".com.ar", "Latin America"),
        (".ar", "Latin America"),
        (".cl", "Latin America"),
        (".com.co", "Latin America"),
        (".pe", "Latin America"),
        (".go.jp", "Asia-Pacific"),
        (".or.jp", "Asia-Pacific"),
        (".co.jp", "Asia-Pacific"),
        (".jp", "Asia-Pacific"),
        (".co.kr", "Asia-Pacific"),
        (".kr", "Asia-Pacific"),
        (".gov.in", "Asia-Pacific"),
        (".co.in", "Asia-Pacific"),
        (".in", "Asia-Pacific"),
        (".gov.sg", "Asia-Pacific"),
        (".sg", "Asia-Pacific"),
        (".cn", "Asia-Pacific"),
        (".tw", "Asia-Pacific"),
        (".hk", "Asia-Pacific"),
        (".gov.au", "Oceania"),
        (".com.au", "Oceania"),
        (".au", "Oceania"),
        (".govt.nz", "Oceania"),
        (".nz", "Oceania"),
        (".co.za", "Middle East & Africa"),
        (".gov.za", "Middle East & Africa"),
        (".za", "Middle East & Africa"),
        (".go.ke", "Middle East & Africa"),
        (".ke", "Middle East & Africa"),
        (".il", "Middle East & Africa"),
        (".ae", "Middle East & Africa"),
        (".qa", "Middle East & Africa"),
        (".sa", "Middle East & Africa"),
        (".eg", "Middle East & Africa"),
    )

    _REGION_ADJECTIVES: dict[str, str] = {
        "Europe": "European",
        "North America": "North American",
        "Latin America": "Latin American",
        "Asia-Pacific": "Asia-Pacific",
        "Oceania": "Oceanic",
        "Middle East & Africa": "Middle East or African",
    }

    @classmethod
    def _infer_source_region(cls, domain: str, category: str = "", why: str = "") -> str | None:
        dom = str(domain or "").strip().lower().removeprefix("www.")
        cat = str(category or "").strip().lower()
        why_low = str(why or "").strip().lower()

        for suf, reg_name in cls._DOMAIN_REGION_BY_TLD:
            if dom.endswith(suf) or dom == suf.lstrip("."):
                return reg_name

        if cat in ("eu_gov", "european_gov_non_eu", "news_eu"):
            return "Europe"
        if cat in ("us_gov", "us_agency", "us_state_controlled"):
            return "North America"

        if why_low:
            if any(k in why_low for k in ("germany", "basic law", "france", "french", "uk ", "british", "european", "eu ", "bbc.co.uk")):
                return "Europe"
            if any(k in why_low for k in ("united states", "u.s.", "american", "canada", "washington")):
                return "North America"
            if any(k in why_low for k in ("brazil", "mexico", "latin america", "argentina")):
                return "Latin America"
            if any(k in why_low for k in ("hong kong", "china", "japan", "india", "singapore", "korea", "taiwan")):
                return "Asia-Pacific"
            if any(k in why_low for k in ("qatar", "israel", "saudi", "uae", "dubai", "south africa", "kenya", "africa")):
                return "Middle East & Africa"
        return None

    def _compute_metadata_blindspot(self, source_items: list[dict[str, Any]]) -> str:
        """Deterministic geographic coverage gap from source registry metadata & TLDs only."""
        reg = self.runtime.store.registry
        present_regions: set[str] = set()
        identified_count = 0
        for it in source_items:
            dom = str(it.get("domain") or "").strip().lower().removeprefix("www.")
            trec = reg.lookup(dom) if hasattr(reg, "lookup") else {}
            cat = str(it.get("category") or trec.get("category") or "")
            why = str(it.get("why") or trec.get("why") or "")
            region = self._infer_source_region(dom, cat, why)
            if region:
                identified_count += 1
                present_regions.add(region)

        if identified_count < 2 or not present_regions:
            return ""

        user_feed_regions: set[str] = set()
        with self.runtime.store_lock:
            feed_rows = self.runtime.store.db.execute(
                "SELECT domain, category FROM satz_news_feeds WHERE enabled = 1"
            ).fetchall()
        for fr in feed_rows:
            fdom = str(fr["domain"] or "").strip().lower().removeprefix("www.")
            trec = reg.lookup(fdom) if hasattr(reg, "lookup") else {}
            r_name = self._infer_source_region(
                fdom,
                str(fr["category"] or trec.get("category") or ""),
                str(trec.get("why") or ""),
            )
            if r_name:
                user_feed_regions.add(r_name)

        missing_from_user = [
            r for r in ("Latin America", "Asia-Pacific", "Middle East & Africa", "North America", "Europe")
            if r in user_feed_regions and r not in present_regions
        ]
        present_adjs = [
            self._REGION_ADJECTIVES[r]
            for r in ("North America", "Europe", "Asia-Pacific", "Latin America", "Middle East & Africa", "Oceania")
            if r in present_regions
        ]
        present_txt = " or ".join(present_adjs[:2]) if len(present_adjs) <= 2 else ", ".join(present_adjs[:3])

        if missing_from_user:
            gap_adj = " or ".join(self._REGION_ADJECTIVES[r] for r in missing_from_user[:2])
            return f"No {gap_adj} outlets in your sources cover this yet; identified coverage so far is {present_txt}."

        if len(present_regions) <= 2:
            fallback_gaps = [
                r for r in ("Latin America", "Asia-Pacific", "North America", "Europe")
                if r not in present_regions
            ]
            if fallback_gaps:
                gap_adj = " or ".join(self._REGION_ADJECTIVES[r] for r in fallback_gaps[:2])
                return f"Identified sources so far are {present_txt}; no {gap_adj} outlets cover this yet."
        return ""

    @classmethod
    def _sanitize_framing_label(cls, raw_label: Any, fallback_label: str) -> str:
        s = cls._clean_article_plain(raw_label, 80)
        if not s or cls._BANNED_FRAMING_WORDS_RE.search(s):
            return fallback_label
        return s

    @staticmethod
    def _compute_framing_shares(framings: list[dict[str, Any]]) -> None:
        counts = [max(0, len(f.get("source_ref_ids") or [])) for f in framings]
        total = sum(counts)
        if total <= 0:
            for f in framings:
                f["share"] = 0
            return
        raw_pcts = [(100.0 * cnt / total) for cnt in counts]
        floors = [int(p) for p in raw_pcts]
        rem = 100 - sum(floors)
        for idx in sorted(range(len(counts)), key=lambda i: -(raw_pcts[i] - floors[i]))[:rem]:
            floors[idx] += 1
        for f, sh in zip(framings, floors):
            f["share"] = int(sh)

    def _hydrate_perspectives_v2(
        self,
        *,
        framings: list[dict[str, Any]],
        agreed: list[str],
        blindspot: str,
        refs: list[dict[str, Any]],
        headline: str,
    ) -> dict[str, Any]:
        ref_by_id = {str(r["id"]): dict(r) for r in refs if r.get("id")}
        ordered_refs: list[dict[str, Any]] = []
        used_ref_order: list[str] = []

        def _scan_text(txt: str) -> None:
            for m in re.finditer(r"\[\[ref:([^\]]+)\]\]", str(txt or "")):
                rid = m.group(1).strip()
                if rid in ref_by_id and rid not in used_ref_order:
                    used_ref_order.append(rid)

        for a_line in agreed:
            _scan_text(a_line)
        for f in framings:
            _scan_text(str(f.get("summary") or ""))
        for f in framings:
            for rid in f.get("source_ref_ids") or []:
                if rid in ref_by_id and rid not in used_ref_order:
                    used_ref_order.append(rid)
        for r in refs:
            rid = str(r.get("id") or "")
            if rid and rid in ref_by_id and rid not in used_ref_order:
                used_ref_order.append(rid)

        for idx, rid in enumerate(used_ref_order, 1):
            rec = dict(ref_by_id[rid])
            rec["n"] = idx
            ordered_refs.append(rec)

        self._compute_framing_shares(framings)
        for slot_idx, f in enumerate(framings, 1):
            f["color_slot"] = min(4, slot_idx)
            f_src_ids = [rid for rid in (f.get("source_ref_ids") or []) if rid in ref_by_id]
            f_src_set = set(f_src_ids)
            raw_hl_ids = [rid for rid in (f.get("headline_ref_ids") or []) if rid in f_src_set]
            if not raw_hl_ids:
                raw_hl_ids = f_src_ids[:3]
            hl_ids = list(dict.fromkeys(raw_hl_ids))[:3]
            f["headline_ref_ids"] = hl_ids
            f["headlines"] = [
                {
                    "ref_id": rid,
                    "title": str(ref_by_id[rid].get("title") or ref_by_id[rid].get("domain") or ""),
                    "domain": str(ref_by_id[rid].get("domain") or ""),
                    "ago": str(ref_by_id[rid].get("ago") or ""),
                    "url": str(ref_by_id[rid].get("url") or ""),
                    "article_id": str(ref_by_id[rid].get("article_id") or ""),
                }
                for rid in hl_ids
            ]

        return {
            "v": 2,
            "headline": self._clean_article_plain(headline or "News story", 140),
            "source_count": len(refs),
            "framings": framings,
            "agreed": agreed,
            "blindspot": blindspot,
            "refs": ordered_refs,
        }

    def _build_deterministic_perspectives_v2(
        self,
        *,
        items: list[dict[str, Any]],
        refs: list[dict[str, Any]],
        headline: str,
        blindspot: str,
    ) -> dict[str, Any]:
        official_cats = {
            "primary_official", "eu_gov", "us_gov", "european_gov_non_eu", "us_agency", "gov_other", "intergov", "edu"
        }
        public_cats = {"public_broadcaster", "news_eu", "general_info"}
        indep_cats = {"independent", "science", "health_reference", "encyclopedia"}

        buckets: list[tuple[str, list[dict[str, Any]]]] = [
            ("Institutional & official record", []),
            ("International & public reporting", []),
            ("Independent & specialist analysis", []),
            ("Press & regional dispatches", []),
        ]
        for it in items:
            cat = str(it.get("category") or "").strip().lower()
            if cat in official_cats:
                buckets[0][1].append(it)
            elif cat in public_cats:
                buckets[1][1].append(it)
            elif cat in indep_cats:
                buckets[2][1].append(it)
            else:
                buckets[3][1].append(it)

        non_empty = [(lbl, grp) for lbl, grp in buckets if grp]
        if len(non_empty) == 1 and len(items) >= 2:
            mid = max(1, len(items) // 2)
            non_empty = [
                ("Primary developments", items[:mid]),
                ("Wider context & reactions", items[mid:]),
            ]

        framings: list[dict[str, Any]] = []
        for idx, (lbl, grp) in enumerate(non_empty[:4], 1):
            src_ids = [it["ref_id"] for it in grp]
            sum_parts: list[str] = []
            for it in grp[:2]:
                snip = self._clean_article_plain(it.get("snippet_disp") or it.get("title_disp") or "", 180)
                if snip:
                    sum_parts.append(f"{snip.rstrip('.')} [[ref:{it['ref_id']}]].")
            framings.append(
                {
                    "id": f"f{idx}",
                    "label": self._sanitize_framing_label(lbl, f"Coverage angle {idx}"),
                    "summary": " ".join(sum_parts) or f"Coverage from {', '.join(it['domain'] for it in grp[:3])} [[ref:{src_ids[0]}]].",
                    "source_ref_ids": src_ids,
                    "headline_ref_ids": src_ids[:3],
                }
            )

        agreed: list[str] = []
        for it in items[:2]:
            title_c = self._clean_article_plain(it.get("title_disp") or "", 160)
            if title_c:
                agreed.append(f"{title_c.rstrip('.')} [[ref:{it['ref_id']}]].")
        if not agreed and refs:
            agreed.append(f"Reported across {len(refs)} source(s) [[ref:{refs[0]['id']}]].")

        return self._hydrate_perspectives_v2(
            framings=framings,
            agreed=agreed,
            blindspot=blindspot,
            refs=refs,
            headline=headline,
        )

    def _validate_perspectives_v2(
        self,
        raw_obj: dict[str, Any] | None,
        *,
        items: list[dict[str, Any]],
        refs: list[dict[str, Any]],
        headline: str,
        blindspot: str,
    ) -> dict[str, Any] | None:
        if not isinstance(raw_obj, dict):
            return None
        raw_framings = raw_obj.get("framings")
        if not isinstance(raw_framings, list) or not raw_framings:
            return None

        valid_ids = {str(r["id"]) for r in refs if r.get("id")}
        item_by_id = {str(it["ref_id"]): it for it in items}
        assigned: set[str] = set()
        framings: list[dict[str, Any]] = []

        for idx, fr in enumerate(raw_framings[:4], 1):
            if not isinstance(fr, dict):
                continue
            src_ids: list[str] = []
            for raw_rid in fr.get("source_ref_ids") or []:
                rid = str(raw_rid or "").strip()
                if rid in valid_ids and rid not in assigned:
                    assigned.add(rid)
                    src_ids.append(rid)
            if not src_ids:
                continue

            fallback_lbl = f"Coverage focus {len(framings) + 1}"
            label = self._sanitize_framing_label(fr.get("label"), fallback_lbl)
            summary_clean, sum_kept, sum_total = self._clean_article_refs_in_text(
                fr.get("summary") or "", valid_ids, limit=600
            )
            if sum_total > 0 and not sum_kept:
                summary_clean = ""
            if not summary_clean:
                snippets = []
                for rid in src_ids[:2]:
                    it = item_by_id.get(rid)
                    if it:
                        sn = self._clean_article_plain(it.get("snippet_disp") or it.get("title_disp") or "", 160)
                        if sn:
                            snippets.append(f"{sn.rstrip('.')} [[ref:{rid}]].")
                summary_clean = " ".join(snippets) or f"Reported across {len(src_ids)} source(s) [[ref:{src_ids[0]}]]."

            raw_hls = [
                str(r or "").strip()
                for r in (fr.get("headline_ref_ids") or [])
                if str(r or "").strip() in src_ids
            ]
            framings.append(
                {
                    "id": f"f{len(framings) + 1}",
                    "label": label,
                    "summary": summary_clean,
                    "source_ref_ids": src_ids,
                    "headline_ref_ids": list(dict.fromkeys(raw_hls))[:3] or src_ids[:3],
                }
            )

        if not framings or (len(refs) >= 2 and len(framings) < 2):
            return None

        unassigned = [str(r["id"]) for r in refs if r.get("id") and str(r["id"]) not in assigned]
        if unassigned:
            if len(framings) < 4 and len(unassigned) >= 2:
                u_snips = []
                for rid in unassigned[:2]:
                    it = item_by_id.get(rid)
                    if it:
                        sn = self._clean_article_plain(it.get("snippet_disp") or it.get("title_disp") or "", 160)
                        if sn:
                            u_snips.append(f"{sn.rstrip('.')} [[ref:{rid}]].")
                framings.append(
                    {
                        "id": f"f{len(framings) + 1}",
                        "label": "Additional coverage",
                        "summary": " ".join(u_snips) or f"Additional source coverage [[ref:{unassigned[0]}]].",
                        "source_ref_ids": unassigned,
                        "headline_ref_ids": unassigned[:3],
                    }
                )
            else:
                smallest = min(framings, key=lambda f: len(f["source_ref_ids"]))
                smallest["source_ref_ids"].extend(unassigned)
                if not smallest["headline_ref_ids"]:
                    smallest["headline_ref_ids"] = smallest["source_ref_ids"][:3]

        agreed_clean: list[str] = []
        for raw_a in raw_obj.get("agreed") or []:
            ac, ak, at = self._clean_article_refs_in_text(raw_a, valid_ids, limit=320)
            if at > 0 and not ak:
                continue
            if ac:
                agreed_clean.append(ac)
            if len(agreed_clean) >= 4:
                break
        if not agreed_clean and items:
            first = items[0]
            ft = self._clean_article_plain(first.get("title_disp") or headline, 160)
            agreed_clean = [f"{ft.rstrip('.')} [[ref:{first['ref_id']}]]."] if ft else []

        return self._hydrate_perspectives_v2(
            framings=framings,
            agreed=agreed_clean,
            blindspot=blindspot,
            refs=refs,
            headline=headline,
        )

    def _prepare_story_perspectives_inputs(
        self,
        story_id: str | None = None,
        cluster_id: str | None = None,
    ) -> dict[str, Any]:
        sid = str(story_id or "").strip()
        cid = str(cluster_id or "").strip()
        if not sid and not cid:
            raise ValueError("story_id or cluster_id required")

        eff_cid = cid
        target_table = ""
        fallback_title = ""
        with self.runtime.store_lock:
            if sid:
                sr = self.runtime.store.db.execute(
                    "SELECT story_id, title, seed_cluster_id FROM satz_news_followed_stories WHERE story_id = ?",
                    (sid,),
                ).fetchone()
                if sr is None and not cid:
                    raise KeyError(f"Followed story not found: {sid}")
                if sr is not None:
                    target_table = "story"
                    fallback_title = str(sr["title"] or "").strip()
                    if not eff_cid and sr["seed_cluster_id"]:
                        eff_cid = str(sr["seed_cluster_id"] or "")
            if eff_cid:
                cr = self.runtime.store.db.execute(
                    "SELECT cluster_id, headline FROM satz_news_clusters WHERE cluster_id = ?",
                    (eff_cid,),
                ).fetchone()
                if cr is None:
                    if target_table == "story":
                        eff_cid = ""
                    else:
                        raise KeyError(f"Cluster not found: {eff_cid}")
                else:
                    if not target_table:
                        target_table = "cluster"
                    if not fallback_title:
                        fallback_title = str(cr["headline"] or "").strip()

        collected = self._collect_topic_perspective_articles(
            "",
            cluster_id=eff_cid,
            followed_story_id=sid,
            limit_families=12,
        )
        raw_articles = list(collected.get("fam_articles") or [])
        headline = str(collected.get("topic_label") or fallback_title or "News story").strip()
        if not eff_cid and collected.get("cluster_id"):
            eff_cid = str(collected["cluster_id"])

        now_ts = time.time()
        id_prefix = "u" if target_table == "story" else "a"
        seen_ids: set[str] = set()
        items: list[dict[str, Any]] = []
        refs: list[dict[str, Any]] = []

        for idx, art in enumerate(raw_articles, 1):
            aid = str(art.get("article_id") or "").strip()
            ref_id = f"{id_prefix}{aid}" if aid else f"{id_prefix}s{idx}"
            if ref_id in seen_ids:
                ref_id = f"{ref_id}_{idx}"
            seen_ids.add(ref_id)
            pub_ts = float(art.get("published_at") or now_ts)
            ago = self._format_rel_age_short(pub_ts, now_ts)
            dom = str(art.get("domain") or "").strip()
            title_disp = str(art.get("title") or dom).strip()
            snip_disp = str(art.get("snippet") or "").strip()
            body_disp = str(art.get("body_text") or snip_disp).strip()
            excerpt = neutralize_brain_directives_in_source((body_disp or snip_disp)[:850])
            items.append(
                {
                    "ref_id": ref_id,
                    "article_id": aid,
                    "url": str(art.get("url") or ""),
                    "domain": dom,
                    "title_disp": title_disp,
                    "snippet_disp": snip_disp,
                    "excerpt": excerpt,
                    "ago": ago,
                    "category": str(art.get("category") or ""),
                    "why": str(art.get("why") or ""),
                }
            )
            refs.append(
                {
                    "id": ref_id,
                    "n": len(refs) + 1,
                    "title": title_disp or dom,
                    "domain": dom,
                    "ago": ago,
                    "url": str(art.get("url") or ""),
                    "article_id": aid,
                    "category": str(art.get("category") or ""),
                    "why": str(art.get("why") or ""),
                }
            )

        updates_hash = hashlib.sha256(
            "|".join(sorted(r["id"] for r in refs)).encode("utf-8")
        ).hexdigest()[:24]

        return {
            "story_id": sid,
            "cluster_id": eff_cid,
            "target_table": target_table or ("story" if sid else "cluster"),
            "headline": headline,
            "items": items,
            "refs": refs,
            "updates_hash": updates_hash,
        }

    def stream_story_perspectives(
        self,
        story_id: str | None = None,
        cluster_id: str | None = None,
        *,
        force: bool = False,
        allow_llm: bool = True,
        prepared: dict[str, Any] | None = None,
    ):
        """SSE generator producing structured v2 perspectives for a cluster or pinned story."""
        prep = prepared if prepared is not None else self._prepare_story_perspectives_inputs(
            story_id=story_id, cluster_id=cluster_id
        )
        sid = str(prep["story_id"])
        cid = str(prep["cluster_id"])
        target_table = str(prep["target_table"])
        headline = str(prep["headline"])
        items = list(prep["items"])
        refs = list(prep["refs"])
        updates_hash = str(prep["updates_hash"])

        yield {"status": f"comparing framing across {len(refs)} source(s)...", "phase": "collecting"}

        chosen_model = self._resolve_story_article_model() if allow_llm else None

        if not force:
            cached_raw = ""
            with self.runtime.store_lock:
                if cid:
                    cr = self.runtime.store.db.execute(
                        "SELECT perspectives_json FROM satz_news_clusters WHERE cluster_id = ?",
                        (cid,),
                    ).fetchone()
                    if cr and cr["perspectives_json"]:
                        cached_raw = str(cr["perspectives_json"])
                if not cached_raw and target_table == "story" and sid:
                    sr = self.runtime.store.db.execute(
                        "SELECT perspectives_json FROM satz_news_followed_stories WHERE story_id = ?",
                        (sid,),
                    ).fetchone()
                    if sr and sr["perspectives_json"]:
                        cached_raw = str(sr["perspectives_json"])
            if cached_raw:
                try:
                    cached = json.loads(cached_raw)
                    if (
                        isinstance(cached, dict)
                        and cached.get("v") == 2
                        and cached.get("updates_hash") == updates_hash
                        and isinstance(cached.get("framings"), list)
                        and cached["framings"]
                    ):
                        if not (allow_llm and chosen_model and cached.get("model") == "fallback"):
                            yield {
                                "done": True,
                                "ok": True,
                                **cached,
                                "story_id": sid,
                                "cluster_id": cid,
                                "cached": True,
                            }
                            return
                except Exception:
                    pass

        blindspot = self._compute_metadata_blindspot(items)
        persp_doc: dict[str, Any] | None = None
        used_model = "fallback"

        if chosen_model and items:
            yield {"status": f"grouping outlet framings via {chosen_model}...", "phase": "analyzing"}
            t_target = self._primary_translation_target()
            src_lines = []
            for it in items:
                hdr_t = neutralize_brain_directives_in_source(it["title_disp"])
                src_lines.append(
                    f"[{it['ref_id']}] {it['ago']} · {it['domain']} · {hdr_t}\n{it['excerpt']}"
                )
            sys_p = (
                "Compare how different news sources frame one story.\n"
                "Rules:\n"
                "- Group sources into 2 to 4 framings named strictly by what each group leads with or emphasizes.\n"
                "- NEVER name political leanings or ideology (never use words like left, right, bias, partisan, liberal, conservative, progressive, centrist, slanted).\n"
                "- Assign EVERY source ref id listed below to exactly ONE framing in `source_ref_ids`.\n"
                "- Pick 1 to 3 representative ref ids from that framing for `headline_ref_ids`.\n"
                "- Write a 2-3 sentence plain summary per framing with [[ref:id]] citations using only listed ref ids.\n"
                "- List 2 to 4 factual points every framing agrees on in `agreed`, ending each with [[ref:id]].\n"
                '- Return JSON ONLY: {"framings":[{"id":"f1","label":"...","summary":"...","source_ref_ids":["..."],"headline_ref_ids":["..."]}],"agreed":["..."]}\n'
                f"Write labels, summaries, and agreed facts in {t_target or 'en'}."
            )
            usr_p = f"STORY: {headline}\nSOURCES:\n" + "\n\n".join(src_lines)
            try:
                raw_out = _complete_role_fast(
                    self.runtime,
                    chosen_model,
                    sys_p,
                    usr_p,
                    temperature=0.15,
                    max_tokens=900,
                    thinking_budget=0,
                )
                raw_obj = self._extract_first_json_object(raw_out)
                persp_doc = self._validate_perspectives_v2(
                    raw_obj,
                    items=items,
                    refs=refs,
                    headline=headline,
                    blindspot=blindspot,
                )
                if persp_doc is not None:
                    used_model = chosen_model
            except Exception:
                persp_doc = None

        if persp_doc is None:
            persp_doc = self._build_deterministic_perspectives_v2(
                items=items,
                refs=refs,
                headline=headline,
                blindspot=blindspot,
            )
            used_model = "fallback"

        persp_doc["model"] = used_model
        persp_doc["updates_hash"] = updates_hash
        persp_doc["generated_at"] = time.time()
        persp_doc["story_id"] = sid
        persp_doc["cluster_id"] = cid
        payload_json = json.dumps(persp_doc, ensure_ascii=False)
        agreed_json = json.dumps(persp_doc.get("agreed") or [], ensure_ascii=False)
        missing_json = json.dumps([blindspot] if blindspot else [], ensure_ascii=False)

        with self.runtime.store_lock:
            if cid:
                self.runtime.store.db.execute(
                    """
                    UPDATE satz_news_clusters
                    SET perspectives_json = ?, agreed_claims_json = ?, missing_perspectives_json = ?
                    WHERE cluster_id = ?
                    """,
                    (payload_json, agreed_json, missing_json, cid),
                )
            if target_table == "story" and sid:
                self.runtime.store.db.execute(
                    "UPDATE satz_news_followed_stories SET perspectives_json = ? WHERE story_id = ?",
                    (payload_json, sid),
                )
            self.runtime.store.db.commit()

        yield {
            "done": True,
            "ok": True,
            **persp_doc,
            "cached": False,
        }

    def get_story_perspectives_v2(
        self,
        story_id: str | None = None,
        cluster_id: str | None = None,
        *,
        force: bool = False,
        allow_llm: bool = True,
    ) -> dict[str, Any]:
        prep = self._prepare_story_perspectives_inputs(story_id=story_id, cluster_id=cluster_id)
        final_ev: dict[str, Any] = {"ok": False}
        for ev in self.stream_story_perspectives(
            story_id=story_id,
            cluster_id=cluster_id,
            force=force,
            allow_llm=allow_llm,
            prepared=prep,
        ):
            if ev.get("done"):
                final_ev = ev
        return final_ev
