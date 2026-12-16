"""Declarative tools for Satz News Settings (Topics, Sources/Feeds, Personal Trust)."""
from __future__ import annotations

import json
import os
import re
import secrets
import threading
from typing import Any

from satz_brain import slugify
from satz_tools.registry import satz_tool
from satz_tools.settings_staging import create_confirm_gate


_TOPIC_CATALOG: list[dict[str, Any]] = [
    # v0.24: COLD-START / HINT-MATCH FALLBACK ONLY. Personal suggestions come from the user's own on-device
    # signals (satz_tools/topic_signals.py). Neutral broad-first order, not tuned to any user. No catch-all
    # "general" tag; tags match on word boundaries only. Also used to enrich keywords for user-named topics.
    {
        "name": "Global Economy & Markets",
        "keywords": ["inflation", "ecb", "fed", "tariffs", "trade", "markets", "gdp"],
        "tags": ["economy", "finance", "markets", "business", "trade", "money"],
    },
    {
        "name": "Climate & Energy Transition",
        "keywords": ["climate", "grid", "renewable", "solar", "wind", "emissions", "energy"],
        "tags": ["climate", "energy", "environment", "green", "renewables", "emissions"],
    },
    {
        "name": "Science & Space",
        "keywords": ["research", "study", "space", "nasa", "esa", "physics", "astronomy", "biotech"],
        "tags": ["science", "space", "research", "physics", "astronomy", "biotech", "medicine"],
    },
    {
        "name": "AI & Foundation Models",
        "keywords": ["artificial intelligence", "llm", "foundation model", "openai", "anthropic", "gemma", "machine learning"],
        "tags": ["ai", "llm", "llms", "tech", "technology", "software", "machine", "learning", "innovation"],
    },
    {
        "name": "Security & Geopolitics",
        "keywords": ["nato", "ukraine", "defense", "sanctions", "security", "diplomacy"],
        "tags": ["geopolitics", "security", "defense", "ukraine", "war", "international", "diplomacy"],
    },
    {
        "name": "European Union & Policy",
        "keywords": ["european union", "brussels", "european commission", "european parliament", "regulation"],
        "tags": ["europe", "eu", "policy", "brussels", "regulation"],
    },
    {
        "name": "Cinema & Sci-Fi Film",
        "keywords": ["film", "movie", "box office", "science fiction film", "sci-fi movie", "director", "trailer"],
        "tags": ["movies", "movie", "film", "films", "cinema", "scifi", "sci-fi", "hollywood"],
    },
    {
        "name": "Startups & Scaleups",
        "keywords": ["startup", "scaleup", "funding round", "series a", "series b", "venture capital", "unicorn", "seed round"],
        "tags": ["startups", "startup", "scaleups", "scaleup", "funding", "venture", "vc", "founders", "unicorns", "tech", "business"],
    },
    {
        "name": "World History",
        "keywords": ["history", "historians", "archaeology", "ancient", "medieval", "historical discovery"],
        "tags": ["history", "historical", "archaeology", "ancient", "medieval", "past"],
    },
    {
        "name": "Semiconductors & Supply Chains",
        "keywords": ["semiconductor", "chip", "nvidia", "tsmc", "asml", "fab"],
        "tags": ["tech", "technology", "chips", "hardware", "semiconductors", "economy"],
    },
    {
        "name": "Gaming & RPGs",
        "keywords": ["rpg", "role-playing game", "video games", "gaming", "game awards", "the game awards", "baldur's gate", "elden ring", "final fantasy", "trailer"],
        "tags": ["gaming", "games", "game", "rpg", "rpgs", "roleplaying", "videogames", "esports", "consoles"],
    },
    {
        "name": "Germany Politics & Economy",
        "keywords": ["germany", "berlin", "bundestag", "bundesbank", "dax", "wirtschaft"],
        "tags": ["germany", "german", "deutschland", "berlin", "politics"],
    },
    {
        "name": "Japan Culture & History",
        "keywords": ["japan", "japanese culture", "japanese history", "tokyo", "edo period", "anime", "kyoto"],
        "tags": ["japan", "japanese", "nihon", "tokyo", "anime", "manga", "culture", "asia"],
    },
    {
        "name": "Strategy & 4X Games",
        "keywords": ["4x", "strategy game", "grand strategy", "civilization", "stellaris", "total war", "paradox interactive"],
        "tags": ["strategy", "4x", "civilization", "wargames", "rts", "grand-strategy"],
    },
    {
        "name": "Cyberpunk & Sci-Fi Culture",
        "keywords": ["cyberpunk", "science fiction", "sci-fi", "dystopia", "william gibson", "neuromancer", "blade runner", "transhumanism", "trailer"],
        "tags": ["cyberpunk", "scifi", "sci-fi", "dystopian", "speculative", "fiction", "culture"],
    },
]

# v0.22 N1: conservative typo cleanup for topic names / keywords (lowercase words only, proper nouns untouched).
_TOPIC_TYPO_FIXES: dict[str, str] = {
    "hitstory": "history",
    "hiustory": "history",
    "histroy": "history",
    "hisotry": "history",
    "histoy": "history",
    "japanse": "japanese",
    "japaneese": "japanese",
    "cyberpunck": "cyberpunk",
    "cyber-punk": "cyberpunk",
    "technolgy": "technology",
    "tecnology": "technology",
    "startps": "startups",
    "scale-ups": "scaleups",
    "scale-up": "scaleup",
    "fundng": "funding",
    "moviess": "movies",
    "scifi": "sci-fi",
    "strtegy": "strategy",
    "stratgy": "strategy",
}
_TOPIC_FUZZY_VOCAB: tuple[str, ...] = (
    "history", "culture", "gaming", "strategy", "technology", "science", "politics", "economy",
    "movies", "cinema", "startups", "scaleups", "funding", "japanese", "cyberpunk", "climate", "energy",
)
_TOPIC_HINT_IGNORE: set[str] = {
    "general", "topic", "topics", "around", "about", "news", "some", "good", "suggest", "please", "add", "follow",
    "following", "track", "tracking", "interested", "interest", "interests", "into", "especially", "esp", "e.g", "eg",
    "like", "updates", "update", "things", "stuff", "related", "also", "new", "want", "would", "love", "more",
    # v0.24: vague request words ("something interesting") carry no subject; treat them as no hint at all.
    "something", "anything", "interesting", "cool", "fun", "nice", "great", "best", "top", "worth", "read", "reading",
}
_HEADLINE_STOPWORDS: set[str] = {
    "with", "from", "that", "this", "over", "after", "says", "said", "into", "will", "have", "been", "were", "they",
    "their", "about", "amid", "against", "could", "would", "more", "than", "what", "when", "where", "which", "while",
    "news", "live", "latest", "update", "updates", "report", "reports", "year", "week", "today",
}


def clean_topic_text(text: str) -> str:
    """Fixes common lowercase typos (`hitstory` -> `history`) without mangling proper nouns or acronyms."""
    from satz_search import damerau_levenshtein

    def _fix(m: re.Match[str]) -> str:
        tok = m.group(0)
        low = tok.lower()
        if low in _TOPIC_TYPO_FIXES:
            fixed = _TOPIC_TYPO_FIXES[low]
            return fixed.capitalize() if tok[:1].isupper() and tok[1:].islower() else fixed
        if tok != low or len(low) < 6 or low in _TOPIC_FUZZY_VOCAB:
            return tok
        for base in _TOPIC_FUZZY_VOCAB:
            if abs(len(base) - len(low)) <= 1 and damerau_levenshtein(low, base, max_dist=1) <= 1:
                return base
        return tok

    return re.sub(r"[A-Za-z][A-Za-z'\-]*", _fix, str(text or "")).strip()


def _word_hit(token: str, text: str) -> bool:
    from satz_search import _word_boundary_match

    tok = str(token or "").strip().lower()
    if not tok:
        return False
    return _word_boundary_match(text, text.lower(), tok)


def _hint_terms(hint: str) -> list[str]:
    from satz_search import analyze_search_query

    cleaned = clean_topic_text(hint)
    info = analyze_search_query(cleaned, domain="news", extra_ignore=_TOPIC_HINT_IGNORE)
    terms = [str(t).lower() for t in (info.get("all_search_terms") or []) if str(t).strip()]
    if re.search(r"\b4x\b", cleaned, re.I):
        terms.append("4x")
    if re.search(r"\bsci[\s-]?fi\b", cleaned, re.I):
        terms.append("sci-fi")
    out: list[str] = []
    for t in terms:
        if t in _TOPIC_HINT_IGNORE or len(t) < 2:
            continue
        if t not in out:
            out.append(t)
    return out


def _catalog_hits(item: dict[str, Any], terms: list[str]) -> int:
    blob = " ".join([item["name"], *item["keywords"], *item["tags"]])
    return sum(1 for tok in terms if len(tok) >= 2 and (_word_hit(tok, blob) or _word_hit(tok.rstrip("s"), blob)))


def match_catalog_topic(text: str) -> dict[str, Any] | None:
    """Best catalog beat for a free-text topic phrase (word-boundary matching, head term weighted 2x), or None."""
    terms = _hint_terms(text)
    if not terms:
        return None
    best: tuple[tuple[int, int], int, dict[str, Any]] | None = None
    for idx, item in enumerate(_TOPIC_CATALOG):
        score = 0
        for pos, tok in enumerate(terms):
            if _catalog_hits(item, [tok]):
                score += 2 if pos == 0 else 1
        # Ties prefer the more specific (shorter) beat, so "History in general" maps to World History.
        rank = (score, -len(re.findall(r"[A-Za-z0-9]+", item["name"])))
        if score and (best is None or rank > best[0]):
            best = (rank, idx, item)
    return best[2] if best else None


def _trim_headline(headline: str, max_len: int = 78) -> str:
    hl = re.sub(r"\s+", " ", str(headline or "")).strip()
    if len(hl) <= max_len:
        return hl.rstrip(" ,;:-")
    cut = hl[:max_len]
    punct = max(cut.rfind(p) for p in (":", ";", ",", " - ", "|", "?", "!"))
    if punct >= max_len * 0.5:
        return cut[:punct].rstrip(" ,;:-|")
    return cut.rsplit(" ", 1)[0].rstrip(" ,;:-|")


def _headline_tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9À-ſ]{3,}", str(text or "").lower()) if w not in _HEADLINE_STOPWORDS}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / float(len(a | b))


_DOMAIN_ALIASES: dict[str, str] = {
    "tagesschau": "tagesschau.de",
    "ard": "tagesschau.de",
    "spiegel": "spiegel.de",
    "der spiegel": "spiegel.de",
    "dw": "dw.com",
    "deutsche welle": "dw.com",
    "euronews": "euronews.com",
    "bbc": "bbc.com",
    "guardian": "theguardian.com",
    "the guardian": "theguardian.com",
    "le monde": "lemonde.fr",
    "lemonde": "lemonde.fr",
    "meduza": "meduza.io",
    "kyiv independent": "kyivindependent.com",
    "npr": "npr.org",
    "abc": "abc.net.au",
    "cbc": "cbc.ca",
    "arxiv": "arxiv.org",
    "reuters": "reuters.com",
    "ap": "apnews.com",
    "associated press": "apnews.com",
    "rt": "rt.com",
}


def _safe_store_trust(runtime: Any, dom: str, personal: bool = True) -> dict[str, Any]:
    lock = getattr(runtime, "store_lock", None)
    if lock is not None:
        with lock:
            return runtime.store.trust(dom, personal=personal)
    return runtime.store.trust(dom, personal=personal)


def _collect_news_settings_state(runtime: Any) -> dict[str, Any]:
    topics = (runtime.news.list_topics().get("topics") or []) if getattr(runtime, "news", None) else []
    src_data = runtime.news.list_sources() if getattr(runtime, "news", None) else {"sources": [], "categories": []}
    all_sources = src_data.get("sources") or []
    overlay_feeds = list((getattr(runtime.news, "overlay", None) or {}).get("starter_feeds") or [])

    enabled_feeds: list[dict[str, Any]] = []
    feed_by_domain: dict[str, dict[str, Any]] = {}
    for s in all_sources:
        dom = str(s.get("domain") or "")
        for f in s.get("feeds") or []:
            entry = {**f, "domain": dom, "system": s.get("system"), "effective": s.get("effective"), "band": s.get("band"), "category": s.get("category")}
            feed_by_domain.setdefault(dom, entry)
            if f.get("enabled"):
                enabled_feeds.append(entry)

    available_starter: list[dict[str, Any]] = []
    for sf in overlay_feeds:
        dom = str(sf.get("domain") or "").lower().removeprefix("www.")
        trec = _safe_store_trust(runtime, dom, personal=True)
        existing_f = feed_by_domain.get(dom)
        available_starter.append(
            {
                "feed_id": str(sf.get("feed_id") or ""),
                "domain": dom,
                "title": str(sf.get("title") or dom),
                "feed_url": str(sf.get("feed_url") or ""),
                "language": str(sf.get("language") or "en"),
                "category": str(trec.get("category") or sf.get("category") or "unscored"),
                "system": round(float(trec.get("system") or 5.0), 2),
                "effective": round(float(trec.get("effective") or 5.0), 2),
                "band": str(trec.get("band") or "low"),
                "enabled": bool(existing_f and existing_f.get("enabled")),
            }
        )

    personal_overrides = [
        {
            "domain": s["domain"],
            "category": s["category"],
            "system": s["system"],
            "personal": s["personal"],
            "effective": s["effective"],
            "band": s["band"],
            "conflict": bool(s.get("conflict")),
        }
        for s in all_sources
        if s.get("personal") is not None
    ]

    return {
        "topics": topics,
        "topics_count": len(topics),
        "active_topics_count": sum(1 for t in topics if not t.get("suppressed")),
        "enabled_feeds": enabled_feeds,
        "enabled_feeds_count": len(enabled_feeds),
        "available_starter_feeds": available_starter,
        "personal_overrides": personal_overrides,
        "personal_overrides_count": len(personal_overrides),
        "all_sources": all_sources,
        "categories": src_data.get("categories") or [],
        "last_sync_at": float(src_data.get("last_sync_at") or 0.0),
        "sync_interval_seconds": float(src_data.get("sync_interval_seconds") or 3600.0),
    }


def _resolve_domain_alias(runtime: Any, raw_domain: str) -> str:
    clean = (raw_domain or "").strip().lower()
    clean = re.sub(r"^https?://", "", clean).split("/", 1)[0].removeprefix("www.")
    if clean in _DOMAIN_ALIASES:
        return _DOMAIN_ALIASES[clean]
    for alias, dom in _DOMAIN_ALIASES.items():
        if clean == alias or (len(clean) >= 3 and alias in clean):
            return dom
    if "." in clean:
        return clean
    if getattr(runtime, "news", None) is not None and clean:
        all_s = runtime.news.list_sources(query=clean).get("sources") or []
        if all_s:
            return str(all_s[0]["domain"])
    return clean


def build_news_settings_state_block(runtime: Any, max_topics: int = 15) -> str:
    """
    v0.24 Bug A: compact, factual snapshot of the user's News settings for the News Settings system prompt, so the
    model never claims "you have no tracked topics" when the profile has some. Names only, no article content.
    """
    try:
        snap = _collect_news_settings_state(runtime)
    except Exception:
        return ""
    active = [str(t.get("name") or "").strip() for t in snap.get("topics") or [] if not t.get("suppressed")]
    active = [n for n in active if n]
    suppressed = [str(t.get("name") or "").strip() for t in snap.get("topics") or [] if t.get("suppressed")]
    stories: list[str] = []
    try:
        fs = runtime.news.list_followed_stories(include_updates=False) if getattr(runtime, "news", None) else {}
        stories = [str(st.get("title") or "").strip() for st in (fs.get("stories") or []) if str(st.get("title") or "").strip()]
    except Exception:
        stories = []
    shown = active[:max_topics]
    more = f" (+{len(active) - len(shown)} more)" if len(active) > len(shown) else ""
    lines = [
        "CURRENT NEWS SETTINGS (authoritative state; answer status questions from this, never claim it is empty when it is not):",
        f"- Tracked topics ({len(active)}): " + (", ".join(shown) + more if shown else "none"),
        f"- Suppressed topics: {len(suppressed)}",
        f"- Enabled source feeds: {int(snap.get('enabled_feeds_count') or 0)}",
        f"- Personal trust overrides: {int(snap.get('personal_overrides_count') or 0)}",
        f"- Followed stories ({len(stories)}): " + (", ".join(stories[:8]) if stories else "none"),
    ]
    return "\n".join(lines)


def _build_topic_suggestions(runtime: Any, hint: str = "", limit: int = 8) -> list[dict[str, Any]]:
    """
    v0.24: dynamic, personal suggestions from the user's own on-device signals (questions, Brain, trending and
    tracked-adjacent stories in their feeds, pages read), each with a truthful reason. The static catalog only
    fills in for (a) a hint that matches a curated beat, or (b) genuine cold start (fewer than 3 personal signals).
    Tracked and suppressed topics are never suggested.
    """
    from satz_tools.topic_signals import TopicSignalCollector, covered_by

    state_snap = _collect_news_settings_state(runtime)
    existing = [
        (str(t.get("name") or ""), [str(k) for k in (t.get("keywords") or [])])
        for t in state_snap["topics"]
    ]
    hint_terms = _hint_terms(hint)

    suggestions: list[dict[str, Any]] = []
    try:
        suggestions = TopicSignalCollector(runtime).collect(tracked=existing, hint_terms=hint_terms or None, limit=limit)
    except Exception as exc:
        try:
            runtime.record_error("news_topic_suggestions", exc)
        except Exception:
            pass
        suggestions = []
    for sg in suggestions:
        # Enrich keywords when the personal topic maps cleanly onto a curated beat.
        cat = match_catalog_topic(sg["name"])
        if cat and covered_by(sg["name"], [(cat["name"], list(cat["keywords"]))]):
            sg["keywords"] = list(dict.fromkeys([*sg["keywords"], *cat["keywords"][:4]]))[:6]

    seen = {s["name"].strip().lower() for s in suggestions}

    def _add_catalog(item: dict[str, Any], reason: str) -> None:
        nm = item["name"]
        if nm.lower() in seen or covered_by(nm, existing):
            return
        seen.add(nm.lower())
        suggestions.append(
            {"name": nm, "keywords": list(item["keywords"])[:6], "reason": reason, "source": "catalog", "parent_topic": ""}
        )

    if hint_terms and len(suggestions) < limit:
        for item in sorted(_TOPIC_CATALOG, key=lambda it: -_catalog_hits(it, hint_terms)):
            if _catalog_hits(item, hint_terms) and len(suggestions) < limit:
                _add_catalog(item, "Matches your request")
    elif not hint_terms and len(suggestions) < 3:
        # Genuine cold start: not enough personal signal yet. Say so honestly.
        for item in _TOPIC_CATALOG:
            if len(suggestions) >= min(limit, 6):
                break
            _add_catalog(item, "Starter suggestion (Satz learns from your reading)")
    return suggestions[:limit]

def _build_source_suggestions(
    runtime: Any,
    query: str = "",
    region_or_topic: str = "",
    language: str = "",
    limit: int = 10,
) -> list[dict[str, Any]]:
    snap = _collect_news_settings_state(runtime)
    combined_q = " ".join(x for x in (query, region_or_topic, language) if x).strip().lower()
    tokens = [
        w
        for w in re.findall(r"[a-z0-9\u00c0-\u017f]{2,}", combined_q)
        if w not in {"good", "best", "news", "source", "sources", "add", "some", "the", "and", "for", "with", "suggest", "show"}
    ]
    lang_filter = (language or "").strip().lower()[:2]

    starter_by_dom = {f["domain"]: f for f in snap["available_starter_feeds"]}
    results: list[tuple[float, dict[str, Any]]] = []
    seen_doms: set[str] = set()

    # Curated starter feeds first (1-click RSS subscribe)
    for dom, sf in starter_by_dom.items():
        hay = f"{dom} {sf['title']} {sf['category']} {sf['language']}".lower()
        hits = sum(1 for tok in tokens if tok in hay)
        if tokens and hits == 0:
            # Map common language/region keywords
            if any(k in tokens for k in ("german", "germany", "deutsch")) and sf["language"] == "de":
                hits = 2
            elif any(k in tokens for k in ("europe", "european", "eu")) and (
                sf["category"] in ("news_eu", "independent") or sf["language"] in ("de", "fr")
            ):
                hits = 1
            elif any(k in tokens for k in ("science", "ai", "tech", "research")) and dom == "arxiv.org":
                hits = 2
        if lang_filter and sf["language"].lower() != lang_filter:
            continue
        score = float(sf["effective"]) + hits * 4.0 + (2.0 if not sf["enabled"] else -1.0)
        seen_doms.add(dom)
        results.append(
            (
                score,
                {
                    "domain": dom,
                    "title": sf["title"],
                    "feed_id": sf["feed_id"],
                    "feed_url": sf["feed_url"],
                    "language": sf["language"],
                    "category": sf["category"],
                    "system": sf["system"],
                    "effective": sf["effective"],
                    "band": sf["band"],
                    "enabled": sf["enabled"],
                    "has_starter_rss": True,
                },
            )
        )

    # High-trust registry outlets matching query tokens (or top trustworthy references if ambiguous)
    for s in snap["all_sources"]:
        dom = str(s.get("domain") or "")
        if not dom or dom in seen_doms:
            continue
        if float(s.get("effective") or 0.0) < 6.5:
            continue
        hay = f"{dom} {s.get('category') or ''} {s.get('why') or ''}".lower()
        hits = sum(1 for tok in tokens if tok in hay)
        if tokens and hits == 0:
            continue
        if not tokens and len(results) >= limit:
            continue
        seen_doms.add(dom)
        has_feed = bool(s.get("feeds"))
        f0 = (s.get("feeds") or [{}])[0]
        results.append(
            (
                float(s["effective"]) + hits * 3.0,
                {
                    "domain": dom,
                    "title": dom,
                    "feed_id": str(f0.get("feed_id") or ""),
                    "feed_url": str(f0.get("feed_url") or ""),
                    "language": str(f0.get("language") or ""),
                    "category": str(s.get("category") or ""),
                    "system": s["system"],
                    "effective": s["effective"],
                    "band": s["band"],
                    "enabled": bool(f0.get("enabled")),
                    "has_starter_rss": has_feed,
                },
            )
        )

    results.sort(key=lambda x: -x[0])
    # Fallback to all starter feeds if specific filter yielded none
    if not results:
        return list(starter_by_dom.values())[:limit]
    return [r[1] for r in results[:limit]]


_RECLUSTER_GUARD = threading.Lock()


def trigger_news_refresh(runtime: Any, *, recluster: bool = True, wake: bool = True, reason: str = "") -> dict[str, Any]:
    """
    v0.22 N1/N4: lightweight, non-blocking freshness kick after Settings changes.
    Runs one `recluster_and_rank()` in a daemon thread (coalesced, never stacked) and wakes the news sync loop.
    Set `SATZ_NEWS_RECLUSTER_INLINE=1` (tests) to run inline and deterministically.
    """
    news = getattr(runtime, "news", None)
    if news is None:
        return {"scheduled": False}
    if wake and getattr(runtime, "news_wake_event", None) is not None:
        try:
            runtime.news_wake_event.set()
        except Exception:
            pass
    if not recluster:
        return {"scheduled": False, "woke": bool(wake)}

    def _run() -> None:
        if not _RECLUSTER_GUARD.acquire(blocking=False):
            return
        try:
            news.recluster_and_rank()
        except Exception as exc:
            try:
                runtime.record_error("news_settings_recluster", exc)
            except Exception:
                pass
        finally:
            _RECLUSTER_GUARD.release()

    if os.environ.get("SATZ_NEWS_RECLUSTER_INLINE") == "1":
        _run()
        return {"scheduled": True, "inline": True, "reason": reason}
    threading.Thread(target=_run, name="satz-news-recluster", daemon=True).start()
    return {"scheduled": True, "inline": False, "reason": reason}


def _list_followed_stories_brief(runtime: Any, limit: int = 8) -> list[dict[str, Any]]:
    news = getattr(runtime, "news", None)
    if news is None or not hasattr(news, "list_followed_stories"):
        return []
    try:
        stories = (news.list_followed_stories(include_updates=False) or {}).get("stories") or []
    except Exception:
        return []
    out: list[dict[str, Any]] = []
    for st in stories[:limit]:
        out.append(
            {
                "story_id": str(st.get("story_id") or ""),
                "title": str(st.get("title") or ""),
                "status": str(st.get("status") or "active"),
                "update_count": int(st.get("update_count") or len(st.get("updates") or []) or 0),
            }
        )
    return out


def build_news_settings_status_card(
    runtime: Any,
    *,
    title: str = "News settings summary",
    added_topics: list[dict[str, Any]] | None = None,
    note: str = "",
) -> dict[str, Any]:
    """Interactive `news_settings_status_card` summarizing topics, active feeds, trust overrides, sync state, and followed stories."""
    snap = _collect_news_settings_state(runtime)
    followed = _list_followed_stories_brief(runtime)
    roles: dict[str, Any] = {}
    auto_translate_news = False
    primary_language = "en"
    try:
        if hasattr(runtime, "get_model_management_config"):
            roles = (runtime.get_model_management_config() or {}).get("roles") or {}
    except Exception:
        roles = {}
    try:
        tr = getattr(runtime, "translator", None)
        if tr is not None and hasattr(tr, "get_preferences"):
            tp = tr.get_preferences() or {}
            auto_translate_news = bool(tp.get("auto_translate_news"))
            primary_language = str(tp.get("primary_language") or "en")
    except Exception:
        pass
    subtitle = (
        f"{snap['active_topics_count']} tracked topic(s) · {snap['enabled_feeds_count']} active feed(s) · "
        f"{snap['personal_overrides_count']} personal trust override(s) · {len(followed)} followed stor{'y' if len(followed) == 1 else 'ies'}"
    )
    if note:
        subtitle = f"{note} · {subtitle}"
    return {
        "id": f"card_{secrets.token_hex(4)}",
        "kind": "news_settings_status_card",
        "title": title,
        "subtitle": subtitle,
        "data": {
            "topics": snap["topics"][:15],
            "added_topics": list(added_topics or [])[:12],
            "enabled_feeds": snap["enabled_feeds"][:15],
            "personal_overrides": snap["personal_overrides"][:15],
            "followed_stories": followed,
            "last_sync_at": float(snap.get("last_sync_at") or 0.0),
            "sync_interval_seconds": float(snap.get("sync_interval_seconds") or 3600.0),
            "auto_translate_news": auto_translate_news,
            "primary_language": primary_language,
            "news_models": {
                "news_reader": str(roles.get("news_reader") or roles.get("reader") or "planck (reader)"),
                "news_analyzer": str(roles.get("news_analyzer") or roles.get("chat") or "planck3 (web)"),
                "news_planner": str(roles.get("news_planner") or roles.get("planner") or ""),
            },
            "active_topics_count": int(snap.get("active_topics_count") or 0),
            "enabled_feeds_count": int(snap.get("enabled_feeds_count") or 0),
            "personal_overrides_count": int(snap.get("personal_overrides_count") or 0),
            "followed_stories_count": len(followed),
        },
    }


def _normalize_topic_specs(
    name: str = "",
    names: list[str] | None = None,
    keywords: Any = "",
    topics: list[Any] | None = None,
) -> list[dict[str, Any]]:
    """Merges legacy `name`/`names`/`keywords` with v0.22 batch `topics: [{name, keywords[]}]` into clean specs."""

    def _kw_list(raw: Any) -> list[str]:
        from satz_news import _sanitize_topic_keywords

        if isinstance(raw, str):
            items = [x for x in re.split(r"[,;]", raw)]
        elif isinstance(raw, (list, tuple)):
            items = [str(x) for x in raw]
        else:
            items = []
        cleaned = _sanitize_topic_keywords("", [clean_topic_text(str(k)).strip(" .") for k in items])
        return cleaned[:10]

    specs: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _push(raw_name: Any, raw_kws: Any = None) -> None:
        nm = clean_topic_text(str(raw_name or "")).strip(" .,;:")
        if not nm:
            return
        nm = nm[:80]
        key = slugify(nm)
        if not key or key in seen:
            return
        seen.add(key)
        specs.append({"name": nm, "keywords": _kw_list(raw_kws)})

    for t in topics or []:
        if isinstance(t, dict):
            _push(t.get("name"), t.get("keywords"))
        elif isinstance(t, str):
            _push(t)
    multi_legacy = len([n for n in (names or []) if str(n).strip()]) + (1 if (name or "").strip() else 0) > 1
    for n in names or []:
        _push(n)
    if (name or "").strip():
        _push(name, None if multi_legacy else keywords)
    # Legacy single-topic call: keep explicit keywords (multi-name legacy calls never share one keyword string).
    if len(specs) == 1 and not specs[0]["keywords"] and keywords and not topics:
        specs[0]["keywords"] = _kw_list(keywords)
    return specs[:12]


def build_news_settings_onboarding_payload(runtime: Any) -> dict[str, Any]:
    """Builds onboarding prompt + inline suggestion UI cards when topics or enabled sources are empty."""
    snap = _collect_news_settings_state(runtime)
    no_topics = snap["topics_count"] == 0
    no_feeds = snap["enabled_feeds_count"] == 0
    needs = bool(no_topics or no_feeds)
    topic_suggs = _build_topic_suggestions(runtime, "", limit=6)
    source_suggs = _build_source_suggestions(runtime, "", limit=8)

    cards: list[dict[str, Any]] = []
    if no_topics:
        cards.append(
            {
                "id": f"card_{secrets.token_hex(4)}",
                "kind": "news_topic_suggestions_card",
                "title": "Pick topics of interest to follow",
                "subtitle": "Click topics below to start tracking them, or type your own subjects in chat.",
                "data": {"suggestions": topic_suggs},
            }
        )
    if no_feeds:
        cards.append(
            {
                "id": f"card_{secrets.token_hex(4)}",
                "kind": "news_source_suggestions_card",
                "title": "Choose starter news sources",
                "subtitle": "All source weights keep a strict 30% cap on personal overrides (0.7 * system + 0.3 * personal).",
                "data": {"sources": source_suggs},
            }
        )

    if no_topics and no_feeds:
        prompt_text = (
            "Welcome to **News Settings**. You do not have any tracked topics or active news feeds yet.\n\n"
            "What topics and outlets are you interested in? Reply with subjects (for example *European energy policy, AI chips, German economy*) "
            "or countries/outlets, or click any suggestion card below."
        )
    elif no_topics:
        prompt_text = (
            f"You have **{snap['enabled_feeds_count']} active news feed(s)** configured, but **no tracked topics** yet.\n\n"
            "What topics of interest would you like Satz News to follow? Tell me a few subjects in chat or click suggestions below."
        )
    elif no_feeds:
        prompt_text = (
            f"You have **{snap['active_topics_count']} tracked topic(s)**, but **no enabled RSS sources** yet.\n\n"
            "Tell me which outlets, countries, or beats you trust, or enable starter feeds below."
        )
    else:
        prompt_text = ""

    return {
        "ok": True,
        "needs_onboarding": needs,
        "topics_count": snap["topics_count"],
        "enabled_feeds_count": snap["enabled_feeds_count"],
        "personal_overrides_count": snap["personal_overrides_count"],
        "prompt_text": prompt_text,
        "ui_cards": cards,
        "topic_suggestions": topic_suggs,
        "source_suggestions": source_suggs,
    }


@satz_tool(
    name="news_settings_get_summary",
    domain="news_settings",
    mode="read",
    mcp_safe=True,
    description=(
        "Inspect current Satz News configuration: tracked topics, active and starter RSS sources, "
        "personal trust overrides (with 30% cap rule), and whether onboarding is needed."
    ),
    parameters={
        "type": "object",
        "properties": {
            "focus": {
                "type": "string",
                "enum": ["all", "topics", "sources", "feeds"],
                "description": "Which part of News Settings to inspect.",
            }
        },
        "required": [],
    },
)
def news_settings_get_summary(
    runtime: Any,
    session: Any = None,
    focus: str = "all",
) -> dict[str, Any]:
    snap = _collect_news_settings_state(runtime)
    card = build_news_settings_status_card(runtime, title="News settings summary")
    payload = {
        "ok": True,
        "focus": focus,
        "needs_onboarding": snap["topics_count"] == 0 or snap["enabled_feeds_count"] == 0,
        "topics_count": snap["topics_count"],
        "topics": snap["topics"],
        "enabled_feeds_count": snap["enabled_feeds_count"],
        "enabled_feeds": snap["enabled_feeds"],
        "personal_overrides": snap["personal_overrides"],
        "trust_rule": "effective = 0.7 * system + 0.3 * personal (hard 30% personal cap; scale 0..10)",
    }
    return {"model_payload": payload, "ui_cards": [card]}


@satz_tool(
    name="news_settings_list_sources",
    domain="news_settings",
    mode="read",
    mcp_safe=True,
    description=(
        "List and filter sources in the Satz News Trust Registry & RSS catalog by query, category, "
        "trust band (high/good/low/sceptical/unscored), RSS availability, or personal trust overrides."
    ),
    parameters={
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Optional domain, keyword, or category substring."},
            "category": {"type": "string", "description": "Optional category id (e.g. independent, news_eu, news_us_uk, science)."},
            "band": {"type": "string", "enum": ["", "high", "good", "low", "sceptical", "unscored"]},
            "with_rss_only": {"type": "boolean"},
            "personal_only": {"type": "boolean", "description": "Return only domains with user personal trust overrides."},
        },
        "required": [],
    },
)
def news_settings_list_sources(
    runtime: Any,
    session: Any = None,
    query: str = "",
    category: str = "",
    band: str = "",
    with_rss_only: bool = False,
    personal_only: bool = False,
) -> dict[str, Any]:
    res = runtime.news.list_sources(
        query=query,
        category=category,
        band_filter=band,
        with_rss_only=bool(with_rss_only),
    )
    srcs = res.get("sources") or []
    if personal_only:
        srcs = [s for s in srcs if s.get("personal") is not None]
    shown = srcs[:20]
    card = {
        "id": f"card_{secrets.token_hex(4)}",
        "kind": "news_source_suggestions_card",
        "title": f"News sources ({len(srcs)} matched)",
        "subtitle": "Click + Enable/Pause to manage RSS feeds or adjust personal trust (capped at 30%).",
        "data": {
            "sources": [
                {
                    "domain": s["domain"],
                    "title": (s["feeds"][0]["title"] if s.get("feeds") else s["domain"]),
                    "feed_id": (s["feeds"][0]["feed_id"] if s.get("feeds") else ""),
                    "feed_url": (s["feeds"][0]["feed_url"] if s.get("feeds") else ""),
                    "language": (s["feeds"][0]["language"] if s.get("feeds") else ""),
                    "category": s["category"],
                    "system": s["system"],
                    "personal": s["personal"],
                    "effective": s["effective"],
                    "band": s["band"],
                    "enabled": bool(s.get("feeds") and any(f.get("enabled") for f in s["feeds"])),
                    "has_starter_rss": bool(s.get("feeds")),
                }
                for s in shown[:10]
            ]
        },
    }
    return {
        "model_payload": {
            "ok": True,
            "total": len(srcs),
            "as_of": res.get("as_of"),
            "sources": [
                {
                    "domain": s["domain"],
                    "category": s["category"],
                    "system": s["system"],
                    "personal": s["personal"],
                    "effective": s["effective"],
                    "band": s["band"],
                    "conflict": bool(s.get("conflict")),
                    "feeds": [{"feed_id": f["feed_id"], "enabled": f["enabled"], "language": f["language"]} for f in (s.get("feeds") or [])],
                }
                for s in shown
            ],
        },
        "ui_cards": [card],
    }


@satz_tool(
    name="news_settings_suggest_sources",
    domain="news_settings",
    mode="read",
    mcp_safe=True,
    description=(
        "Suggest news sources for any interest: curated RSS starter feeds, trusted registry domains, AND live dynamic discovery "
        "of verified RSS/Atom feeds for niche beats (e.g. RPG & 4X gaming, scaleups & funding, cyberpunk, Japanese history, sci-fi film). "
        "Pass `topics` (one entry per beat) so each topic gets matching outlets. Returns an interactive 1-click enable card."
    ),
    parameters={
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "User request or interest description."},
            "topics": {"type": "array", "items": {"type": "string"}, "description": "Beats/topics to discover sources for."},
            "region_or_topic": {"type": "string", "description": "Optional region, country, or beat (e.g. europe, germany, tech, science)."},
            "language": {"type": "string", "description": "Optional 2-letter language preference (en, de, fr)."},
            "discover_live": {"type": "boolean", "description": "Run live web + RSS autodiscovery for niche topics (default true)."},
        },
        "required": [],
    },
)
def news_settings_suggest_sources(
    runtime: Any,
    session: Any = None,
    query: str = "",
    region_or_topic: str = "",
    language: str = "",
    topics: list[str] | None = None,
    discover_live: bool = True,
) -> dict[str, Any]:
    topic_list = [clean_topic_text(str(t)).strip() for t in (topics or []) if str(t or "").strip()][:8]
    if not topic_list and region_or_topic.strip() and not re.search(r"\b(?:europe|european|eu|germany|german|france|french|uk|us)\b", region_or_topic, re.I):
        topic_list = [clean_topic_text(region_or_topic)]
    dynamic: list[dict[str, Any]] = []
    if topic_list and getattr(runtime, "news", None) is not None and hasattr(runtime.news, "discover_sources_for_topics"):
        try:
            dynamic = runtime.news.discover_sources_for_topics(
                topic_list, language=language, limit=12, discover_live=bool(discover_live)
            )
        except Exception as exc:
            try:
                runtime.record_error("news_settings_discover_sources", exc)
            except Exception:
                pass
            dynamic = []
    static = (
        []
        if (topic_list and len(dynamic) >= 3)
        else _build_source_suggestions(runtime, query=query, region_or_topic=region_or_topic, language=language, limit=10)
    )
    seen: set[str] = set()
    suggs: list[dict[str, Any]] = []
    for rec in [*dynamic, *static]:
        dom = str(rec.get("domain") or "")
        if not dom or dom in seen:
            continue
        seen.add(dom)
        suggs.append({**rec, "matched_topics": list(rec.get("matched_topics") or [])})
        if len(suggs) >= 12:
            break
    card = {
        "id": f"card_{secrets.token_hex(4)}",
        "kind": "news_source_suggestions_card",
        "title": "Suggested sources for your topics" if topic_list else "Suggested news sources",
        "subtitle": (
            "Verified RSS feeds matched to your topics. Enable any with one click; personal trust stays capped at 30%."
            if topic_list
            else "Enable any curated RSS feed with one click, or ask to add a custom RSS URL."
        ),
        "data": {"sources": suggs, "topics": topic_list},
    }
    return {
        "model_payload": {
            "ok": True,
            "topics": topic_list,
            "suggestions": [
                {k: v for k, v in s.items() if k in ("domain", "title", "feed_url", "language", "effective", "band", "matched_topics", "source_origin", "enabled")}
                for s in suggs
            ],
            "dynamic_count": sum(1 for s in suggs if s.get("source_origin") in ("dynamic", "seed")),
            "categories_hint": ["European & Public", "Independent Investigative", "Science & Tech", "German / French", "US & UK"],
            "ui_card_emitted": "news_source_suggestions_card",
        },
        "ui_cards": [card],
    }


def _enable_feed_batch(runtime: Any, feeds: list[Any]) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    errors: list[str] = []
    for raw in (feeds or [])[:12]:
        if not isinstance(raw, dict):
            continue
        dom = _resolve_domain_alias(runtime, str(raw.get("domain") or ""))
        url = str(raw.get("feed_url") or "").strip()
        tags = [clean_topic_text(str(t)) for t in (raw.get("topic_tags") or []) if str(t).strip()]
        if not url and not dom:
            continue
        try:
            existing = None
            if not url and dom:
                snap = runtime.news.list_sources(query=dom).get("sources") or []
                existing = next((f for s in snap if s.get("domain") == dom for f in (s.get("feeds") or [])), None)
            if existing is not None:
                res = runtime.news.add_or_toggle_feed({"action": "toggle", "feed_id": existing["feed_id"], "enabled": True})
                res = {**res, "domain": dom, "feed_url": existing.get("feed_url")}
            else:
                res = runtime.news.add_or_toggle_feed(
                    {
                        "feed_url": url,
                        "domain": dom,
                        "title": str(raw.get("title") or ""),
                        "language": str(raw.get("language") or ""),
                        "topic_tags": tags,
                        "source_origin": "dynamic" if url else "",
                    }
                )
            if not res.get("feed_id") and not res.get("feed_url"):
                errors.append(f"{dom or url}: no RSS/Atom feed found")
                continue
            trec = _safe_store_trust(runtime, str(res.get("domain") or dom))
            results.append(
                {
                    "feed_id": res.get("feed_id"),
                    "domain": res.get("domain") or dom,
                    "feed_url": res.get("feed_url") or url,
                    "topic_tags": res.get("topic_tags") or tags,
                    "trust_effective": round(float(trec["effective"]), 2),
                    "band": trec["band"],
                }
            )
        except Exception as exc:
            errors.append(f"{dom or url}: {exc}")
    if results:
        trigger_news_refresh(runtime, recluster=False, wake=True, reason="feeds_enabled")
    return {"results": results, "errors": errors}


@satz_tool(
    name="news_settings_manage_source_feed",
    domain="news_settings",
    mode="staged_write",
    mcp_safe=False,
    description=(
        "Add, enable, pause, or request confirmation to remove a news source RSS feed. "
        "Starter outlets (dw.com, tagesschau.de, bbc.com, meduza.io, lemonde.fr, spiegel.de, euronews.com, arxiv.org, etc.) "
        "resolve automatically by domain/name without needing an explicit feed URL."
    ),
    parameters={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["add", "enable", "pause", "remove"],
                "description": "Feed action to perform.",
            },
            "domain": {"type": "string", "description": "Outlet name or domain (e.g. meduza.io, spiegel.de, bbc.com)."},
            "feed_url": {"type": "string", "description": "Explicit RSS/Atom feed URL when adding a custom feed."},
            "title": {"type": "string", "description": "Optional display label."},
            "language": {"type": "string", "description": "2-letter feed language code (default en)."},
            "feed_id": {"type": "string", "description": "Optional exact feed_id."},
            "feeds": {
                "type": "array",
                "description": "Batch add/enable several (dynamically discovered) feeds at once.",
                "items": {
                    "type": "object",
                    "properties": {
                        "domain": {"type": "string"},
                        "feed_url": {"type": "string"},
                        "title": {"type": "string"},
                        "language": {"type": "string"},
                        "topic_tags": {"type": "array", "items": {"type": "string"}},
                    },
                },
            },
        },
        "required": ["action"],
    },
)
def news_settings_manage_source_feed(
    runtime: Any,
    session: Any = None,
    action: str = "add",
    domain: str = "",
    feed_url: str = "",
    title: str = "",
    language: str = "en",
    feed_id: str = "",
    feeds: list[Any] | None = None,
) -> dict[str, Any]:
    act = (action or "add").strip().lower()
    if feeds and act in ("add", "enable"):
        batch = _enable_feed_batch(runtime, list(feeds))
        card = build_news_settings_status_card(
            runtime,
            title=f"Enabled {len(batch['results'])} news source(s)",
            note="Fetching new articles in the background",
        )
        return {
            "model_payload": {
                "ok": bool(batch["results"]),
                "action": "batch_enabled",
                "enabled": batch["results"],
                "errors": batch["errors"],
                "ui_card_emitted": "news_settings_status_card",
            },
            "ui_cards": [card],
        }
    dom = _resolve_domain_alias(runtime, domain)
    fid = (feed_id or "").strip()
    raw_url = (feed_url or "").strip()

    snap = _collect_news_settings_state(runtime)
    matched_feed = None
    for s in snap["all_sources"]:
        for f in s.get("feeds") or []:
            if fid and f["feed_id"] == fid:
                matched_feed = {**f, "domain": s["domain"]}
                break
            if dom and s["domain"] == dom:
                matched_feed = {**f, "domain": s["domain"]}
                break
        if matched_feed:
            break

    if act == "remove":
        target_fid = fid or (matched_feed["feed_id"] if matched_feed else "")
        target_label = (matched_feed.get("title") if matched_feed else "") or dom or target_fid
        if not target_fid:
            return {"model_payload": {"ok": False, "error": f"No configured feed found for '{domain or fid}'."}}
        summary = f"Permanently remove news feed '{target_label}' ({target_fid})"
        tok = create_confirm_gate(
            runtime,
            action_type="delete_news_feed",
            summary=summary,
            params={"feed_id": target_fid, "label": target_label},
        )
        card = {
            "id": f"card_{secrets.token_hex(4)}",
            "kind": "confirm_gate_card",
            "title": f"Remove news feed: {target_label}",
            "subtitle": summary,
            "confirm_token": tok,
            "data": {"action_type": "delete_news_feed", "feed_id": target_fid, "danger": True, "requires_pin": False},
        }
        return {
            "model_payload": {"ok": True, "confirm_required": True, "ui_card_emitted": "confirm_gate_card"},
            "ui_cards": [card],
        }

    if act == "pause":
        target_fid = fid or (matched_feed["feed_id"] if matched_feed else "")
        if not target_fid:
            return {"model_payload": {"ok": False, "error": f"No configured feed found to pause for '{domain or fid}'."}}
        res = runtime.news.add_or_toggle_feed({"action": "toggle", "feed_id": target_fid, "enabled": False})
        trec = _safe_store_trust(runtime, matched_feed["domain"] if matched_feed else dom)
        return {
            "model_payload": {
                "ok": bool(res.get("ok")),
                "action": "paused",
                "feed_id": target_fid,
                "domain": matched_feed["domain"] if matched_feed else dom,
                "trust_effective": round(float(trec["effective"]), 2),
            }
        }

    # Add or enable
    if matched_feed and not raw_url:
        res = runtime.news.add_or_toggle_feed({"action": "toggle", "feed_id": matched_feed["feed_id"], "enabled": True})
        dom = matched_feed["domain"]
        trec = _safe_store_trust(runtime, dom)
        return {
            "model_payload": {
                "ok": bool(res.get("ok")),
                "action": "enabled",
                "feed_id": matched_feed["feed_id"],
                "domain": dom,
                "title": matched_feed.get("title") or dom,
                "trust_system": round(float(trec["system"]), 2),
                "trust_effective": round(float(trec["effective"]), 2),
                "band": trec["band"],
            }
        }

    if raw_url:
        try:
            res = runtime.news.add_or_toggle_feed(
                {
                    "feed_url": raw_url,
                    "domain": dom,
                    "title": title or dom,
                    "language": (language or "en").strip().lower() or "en",
                }
            )
            eff_dom = str(res.get("domain") or dom)
            trec = _safe_store_trust(runtime, eff_dom)
            return {
                "model_payload": {
                    "ok": bool(res.get("ok")),
                    "action": "added",
                    "feed_id": res.get("feed_id"),
                    "domain": eff_dom,
                    "feed_url": raw_url,
                    "trust_system": round(float(trec["system"]), 2),
                    "trust_effective": round(float(trec["effective"]), 2),
                    "band": trec["band"],
                }
            }
        except Exception as exc:
            return {"model_payload": {"ok": False, "error": str(exc)}}

    # v0.22 N2: try SSRF-safe RSS/Atom autodiscovery on the domain / homepage before asking for a feed URL.
    if dom and "." in dom:
        try:
            disc = runtime.news.add_or_toggle_feed({"domain": dom, "title": title, "language": language or ""})
        except Exception:
            disc = {}
        if disc.get("feed_id"):
            trec = _safe_store_trust(runtime, str(disc.get("domain") or dom))
            return {
                "model_payload": {
                    "ok": True,
                    "action": "added",
                    "autodiscovered": True,
                    "feed_id": disc.get("feed_id"),
                    "domain": disc.get("domain") or dom,
                    "feed_url": disc.get("feed_url"),
                    "trust_system": round(float(trec["system"]), 2),
                    "trust_effective": round(float(trec["effective"]), 2),
                    "band": trec["band"],
                }
            }

    # No feed URL and not in starter catalog -> emit inline card so user can paste RSS URL or inspect suggestions
    trec = _safe_store_trust(runtime, dom) if dom else None
    suggs = _build_source_suggestions(runtime, query=domain, limit=6)
    card = {
        "id": f"card_{secrets.token_hex(4)}",
        "kind": "news_add_feed_card",
        "title": f"Add RSS feed{f' for {dom}' if dom else ''}",
        "subtitle": (
            f"{dom} has system score {trec['system']:.1f}/10 ({trec['band']}) in the registry, "
            "or pick a built-in feed below."
            if trec and dom
            else "Enter a public RSS or Atom feed URL to subscribe."
        ),
        "data": {"domain": dom, "title": title or dom, "suggestions": suggs},
    }
    return {
        "model_payload": {
            "ok": False,
            "needs_feed_url": True,
            "domain": dom,
            "suggestions": suggs,
            "ui_card_emitted": "news_add_feed_card",
        },
        "ui_cards": [card],
    }


@satz_tool(
    name="news_settings_set_source_trust",
    domain="news_settings",
    mode="staged_write",
    mcp_safe=False,
    description=(
        "View or update personal trust score (0..10) for a news domain, enforcing Satz's hard 30% cap rule "
        "(effective = 0.7 * system + 0.3 * personal; system score is never overwritten). Pass reset=true to revert to system-only."
    ),
    parameters={
        "type": "object",
        "properties": {
            "domain": {"type": "string", "description": "News domain or outlet name (e.g. bbc.com, tagesschau.de, rt.com)."},
            "personal_score": {
                "type": "number",
                "description": "Desired personal trust score 0..10. Omit only to inspect without changing.",
            },
            "reset": {"type": "boolean", "description": "Set true to clear personal override back to system-only."},
        },
        "required": ["domain"],
    },
)
def news_settings_set_source_trust(
    runtime: Any,
    session: Any = None,
    domain: str = "",
    personal_score: float | None = None,
    reset: bool = False,
) -> dict[str, Any]:
    dom = _resolve_domain_alias(runtime, domain)
    if not dom:
        return {"model_payload": {"ok": False, "error": "Provide a valid domain name (e.g. bbc.com)."}}

    if reset:
        res = runtime.set_domain_trust(dom, None)
        mode_note = "reset_to_system"
    elif personal_score is not None:
        raw_val = float(personal_score)
        clamped = max(0.0, min(10.0, raw_val))
        res = runtime.set_domain_trust(dom, clamped)
        mode_note = "updated"
    else:
        t_rec = _safe_store_trust(runtime, dom)
        res = {
            "ok": True,
            "domain": dom,
            "system": round(float(t_rec["system"]), 2),
            "personal": round(float(t_rec["personal"]), 2) if t_rec["personal"] is not None else None,
            "effective": round(float(t_rec["effective"]), 2),
            "band": str(t_rec["band"]),
            "band_label": str(t_rec["band_label"]),
            "category": str(t_rec.get("category") or ""),
            "why": str(t_rec.get("why") or ""),
            "conflict": bool(t_rec.get("conflict")),
        }
        mode_note = "inspected"

    card = {
        "id": f"card_{secrets.token_hex(4)}",
        "kind": "news_source_trust_card",
        "title": f"Source trust: {dom}",
        "subtitle": (
            f"System {res['system']:.1f} · Effective {res['effective']:.2f}/10 ({res['band']}) · "
            "Formula: 0.7 * system + 0.3 * personal"
        ),
        "data": res,
    }
    return {
        "model_payload": {
            **res,
            "status": mode_note,
            "rule": "effective = 0.7 * system + 0.3 * personal (hard 30% cap; system score unchanged)",
            "ui_card_emitted": "news_source_trust_card",
        },
        "ui_cards": [card],
    }


@satz_tool(
    name="news_settings_suggest_topics",
    domain="news_settings",
    mode="read",
    mcp_safe=True,
    description=(
        "Suggest concrete tracked news topics with keywords for broad, ambiguous, or initial onboarding requests "
        "(e.g. 'tech', 'what should I follow?', or when no topics exist yet)."
    ),
    parameters={
        "type": "object",
        "properties": {
            "interest_hint": {"type": "string", "description": "Optional topic area, region, or keyword hint."},
        },
        "required": [],
    },
)
def news_settings_suggest_topics(
    runtime: Any,
    session: Any = None,
    interest_hint: str = "",
) -> dict[str, Any]:
    suggs = _build_topic_suggestions(runtime, hint=interest_hint, limit=8)
    # v0.24: an empty result must say WHY instead of looking like a failure: either the matching topics are already
    # tracked, or nothing in the user's signals or the catalog matches (the model should offer to track the phrase).
    hint_terms = _hint_terms(interest_hint)
    already_tracked: list[str] = []
    if hint_terms:
        for t in _collect_news_settings_state(runtime)["topics"]:
            blob = " ".join([str(t.get("name") or ""), *[str(k) for k in (t.get("keywords") or [])]])
            if any(_word_hit(tok, blob) or _word_hit(tok.rstrip("s"), blob) for tok in hint_terms):
                already_tracked.append(str(t.get("name") or ""))
    payload: dict[str, Any] = {"ok": True, "suggestions": suggs, "ui_card_emitted": "news_topic_suggestions_card"}
    subtitle = "Click + Track to start hourly monitoring for a topic, or tell me which ones to follow."
    if already_tracked:
        payload["already_tracked_matches"] = already_tracked
    if not suggs:
        if already_tracked:
            payload["note"] = (
                "No new suggestions: the matching topics are already tracked (" + ", ".join(already_tracked) + "). "
                "Say so, and offer a narrower sub-topic or to track the user's own phrase."
            )
            subtitle = "You already track " + ", ".join(already_tracked[:4]) + "."
        else:
            payload["note"] = (
                "Nothing in the user's questions, Brain, feeds, or the starter catalog matches this request. "
                "Offer to track the user's phrase as a new topic (news_settings_manage_topic action=add)."
            )
            subtitle = "No matches yet. Ask me to track it as a new topic."
    card = {
        "id": f"card_{secrets.token_hex(4)}",
        "kind": "news_topic_suggestions_card",
        "title": "Suggested news topics",
        "subtitle": subtitle,
        "data": {"suggestions": suggs, "already_tracked": already_tracked},
    }
    return {"model_payload": payload, "ui_cards": [card]}


@satz_tool(
    name="news_settings_manage_topic",
    domain="news_settings",
    mode="staged_write",
    mcp_safe=False,
    description=(
        "List, add (follow), suppress, or request confirmation to delete tracked news topics. "
        "For multi-topic requests pass `topics: [{name, keywords[]}]` with rich per-topic keywords "
        "(e.g. {name: 'Strategy & 4X Games', keywords: ['4x', 'grand strategy', 'stellaris']}). "
        "Legacy single `name` / multiple `names` remain supported."
    ),
    parameters={
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["add", "list", "suppress", "remove"]},
            "topics": {
                "type": "array",
                "description": "Batch of topics to add, each with its own keywords.",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "description": "Clean topic name (fix obvious typos)."},
                        "keywords": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["name"],
                },
            },
            "name": {"type": "string", "description": "Topic name to add, suppress, or remove."},
            "names": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Optional list of multiple topic names to add at once (prefer `topics`).",
            },
            "keywords": {"type": "string", "description": "Optional comma-separated keywords (single-topic adds)."},
            "topic_id": {"type": "string", "description": "Optional exact topic_id when removing."},
        },
        "required": ["action"],
    },
)
def news_settings_manage_topic(
    runtime: Any,
    session: Any = None,
    action: str = "add",
    name: str = "",
    names: list[str] | None = None,
    keywords: Any = "",
    topic_id: str = "",
    topics: list[Any] | None = None,
) -> dict[str, Any]:
    act = (action or "add").strip().lower()
    if act == "list":
        res = runtime.news.list_topics()
        topics_rows = res.get("topics") or []
        return {"model_payload": {"ok": True, "total": len(topics_rows), "topics": topics_rows}}

    if act == "remove":
        topics_rows = runtime.news.list_topics().get("topics") or []
        tid = (topic_id or "").strip()
        target_row = next(
            (
                t
                for t in topics_rows
                if (tid and t["topic_id"] == tid)
                or (name and str(t["name"]).strip().lower() == name.strip().lower())
                or (name and name.strip().lower() in str(t["name"]).strip().lower())
            ),
            None,
        )
        if not target_row:
            return {"model_payload": {"ok": False, "error": f"Tracked topic '{name or tid}' not found."}}
        tok = create_confirm_gate(
            runtime,
            action_type="delete_news_topic",
            summary=f"Remove tracked topic '{target_row['name']}'",
            params={"topic_id": target_row["topic_id"], "name": target_row["name"]},
        )
        card = {
            "id": f"card_{secrets.token_hex(4)}",
            "kind": "confirm_gate_card",
            "title": f"Remove topic: {target_row['name']}",
            "subtitle": f"Stop tracking '{target_row['name']}' and remove its topic watch.",
            "confirm_token": tok,
            "data": {"action_type": "delete_news_topic", "topic_id": target_row["topic_id"], "danger": True, "requires_pin": False},
        }
        return {
            "model_payload": {"ok": True, "confirm_required": True, "ui_card_emitted": "confirm_gate_card"},
            "ui_cards": [card],
        }

    if act == "suppress":
        clean_n = (name or "").strip()
        if not clean_n:
            return {"model_payload": {"ok": False, "error": "Topic name is required to suppress."}}
        res = runtime.news.manage_topic({"action": "suppress", "name": clean_n, "recluster": False})
        trigger_news_refresh(runtime, reason="topic_suppressed")
        return {"model_payload": {"ok": True, "suppressed": res.get("suppressed")}}

    specs = _normalize_topic_specs(name=name, names=names, keywords=keywords, topics=topics)
    if not specs:
        return {"model_payload": {"ok": False, "error": "Provide at least one topic name to add."}}

    added: list[dict[str, Any]] = []
    errors: list[str] = []
    for spec in specs:
        kws = list(spec["keywords"])
        if not kws:
            cat = next((c for c in _TOPIC_CATALOG if c["name"].lower() == spec["name"].lower()), None) or match_catalog_topic(spec["name"])
            if cat:
                kws = list(cat["keywords"])
        try:
            res = runtime.news.manage_topic(
                {"action": "add", "name": spec["name"], "keywords": kws or None, "watch": True, "recluster": False}
            )
        except Exception as exc:
            errors.append(f"{spec['name']}: {exc}")
            continue
        added.append(
            {
                "topic_id": res.get("topic_id"),
                "name": res.get("name") or spec["name"],
                "keywords": kws,
                "watch_id": res.get("watch_id"),
            }
        )

    refresh = trigger_news_refresh(runtime, reason="topics_added") if added else {"scheduled": False}
    card = build_news_settings_status_card(
        runtime,
        title=f"Following {len(added)} new topic(s)" if added else "News settings summary",
        added_topics=added,
    )
    return {
        "model_payload": {
            "ok": bool(added),
            "action": "added",
            "added": added,
            "errors": errors,
            "total_topics": len(runtime.news.list_topics().get("topics") or []),
            "recluster_scheduled": bool(refresh.get("scheduled")),
            "ui_card_emitted": "news_settings_status_card",
        },
        "ui_cards": [card],
    }


def _find_followed_story(runtime: Any, *, story_id: str = "", title: str = "") -> dict[str, Any] | None:
    try:
        stories = (runtime.news.list_followed_stories(include_updates=False) or {}).get("stories") or []
    except Exception:
        return None
    sid = (story_id or "").strip()
    t_low = (title or "").strip().lower()
    for st in stories:
        if sid and str(st.get("story_id")) == sid:
            return st
    if t_low:
        for st in stories:
            if str(st.get("title") or "").strip().lower() == t_low:
                return st
        t_toks = _headline_tokens(t_low)
        best = max(stories, key=lambda st: _jaccard(t_toks, _headline_tokens(str(st.get("title") or ""))), default=None)
        if best is not None and _jaccard(t_toks, _headline_tokens(str(best.get("title") or ""))) >= 0.5:
            return best
    return None


@satz_tool(
    name="news_settings_manage_followed_story",
    domain="news_settings",
    mode="staged_write",
    mcp_safe=False,
    description=(
        "Follow (pin) a specific ongoing news story so Satz tracks every new development, list followed stories, "
        "refresh one immediately, or request confirmation to unfollow (unpin) it. "
        "Use for requests like 'follow the EU AI Act story' or 'stop following the Mars mission story'."
    ),
    parameters={
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["follow", "list", "unpin", "refresh"]},
            "title": {"type": "string", "description": "Story title / description (e.g. 'EU AI Act')."},
            "cluster_id": {"type": "string", "description": "Optional Satz News cluster id to seed the story."},
            "keywords": {"type": "array", "items": {"type": "string"}, "description": "Optional matching keywords."},
            "story_id": {"type": "string", "description": "Existing followed story id (unpin / refresh)."},
        },
        "required": ["action"],
    },
)
def news_settings_manage_followed_story(
    runtime: Any,
    session: Any = None,
    action: str = "list",
    title: str = "",
    cluster_id: str = "",
    keywords: list[str] | None = None,
    story_id: str = "",
) -> dict[str, Any]:
    act = (action or "list").strip().lower()
    news = runtime.news
    if act == "list":
        stories = _list_followed_stories_brief(runtime, limit=20)
        card = build_news_settings_status_card(runtime, title="Followed stories")
        return {"model_payload": {"ok": True, "total": len(stories), "followed_stories": stories}, "ui_cards": [card]}

    if act == "follow":
        clean_title = clean_topic_text(title).strip(" .,")
        if not clean_title and not (cluster_id or "").strip():
            return {"model_payload": {"ok": False, "error": "Provide a story title or cluster_id to follow."}}
        kws = [clean_topic_text(str(k)).strip() for k in (keywords or []) if str(k).strip()]
        if not kws and clean_title:
            kws = [w for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9'\-]{1,}", clean_title) if w.lower() not in _HEADLINE_STOPWORDS][:6]
        try:
            # pin_followed_story seeds matches and immediately runs sync_followed_stories(force_story_id=..., synthesize_new=True)
            res = news.pin_followed_story(cluster_id=(cluster_id or "").strip(), title=clean_title, keywords=kws or None)
        except Exception as exc:
            return {"model_payload": {"ok": False, "error": str(exc)}}
        story = res.get("story") or {}
        card = build_news_settings_status_card(
            runtime,
            title=f"Following story: {story.get('title') or clean_title}",
            note="Already followed" if res.get("already_pinned") else "Tracking new developments",
        )
        return {
            "model_payload": {
                "ok": bool(res.get("ok", True)),
                "action": "followed",
                "already_pinned": bool(res.get("already_pinned")),
                "story_id": story.get("story_id"),
                "title": story.get("title") or clean_title,
                "update_count": int(story.get("update_count") or 0),
                "ui_card_emitted": "news_settings_status_card",
            },
            "ui_cards": [card],
        }

    target = _find_followed_story(runtime, story_id=story_id, title=title)
    if target is None:
        return {"model_payload": {"ok": False, "error": f"Followed story '{story_id or title}' not found."}}
    sid = str(target["story_id"])

    if act == "refresh":
        try:
            sync = news.sync_followed_stories(force_story_id=sid, synthesize_new=True, allow_llm_in_bg=False) or {}
        except Exception as exc:
            return {"model_payload": {"ok": False, "error": str(exc)}}
        fresh = _find_followed_story(runtime, story_id=sid) or target
        return {
            "model_payload": {
                "ok": True,
                "action": "refreshed",
                "story_id": sid,
                "title": fresh.get("title"),
                "update_count": int(fresh.get("update_count") or 0),
                "sync": {k: v for k, v in sync.items() if isinstance(v, (int, float, str, bool))},
            },
            "ui_cards": [build_news_settings_status_card(runtime, title=f"Refreshed: {fresh.get('title')}")],
        }

    # unpin: destructive (removes the story timeline) -> single-use confirm gate
    tok = create_confirm_gate(
        runtime,
        action_type="delete_followed_story",
        summary=f"Stop following story '{target.get('title')}' and remove its update timeline",
        params={"story_id": sid, "title": str(target.get("title") or sid)},
    )
    card = {
        "id": f"card_{secrets.token_hex(4)}",
        "kind": "confirm_gate_card",
        "title": f"Unfollow story: {target.get('title')}",
        "subtitle": f"Stop tracking '{target.get('title')}' and remove its {int(target.get('update_count') or 0)} recorded update(s).",
        "confirm_token": tok,
        "data": {"action_type": "delete_followed_story", "story_id": sid, "danger": True, "requires_pin": False},
    }
    return {
        "model_payload": {"ok": True, "confirm_required": True, "ui_card_emitted": "confirm_gate_card"},
        "ui_cards": [card],
    }


@satz_tool(
    name="news_settings_compare_perspectives",
    domain="news_settings",
    mode="read",
    mcp_safe=True,
    description=(
        "Compare how independent source families cover a topic, cluster, or followed story (outlets, framing spread, "
        "blind spots), and offer a one-click jump into the Perspectives lane. Trust weights keep the 30% personal cap."
    ),
    parameters={
        "type": "object",
        "properties": {
            "topic": {"type": "string", "description": "Topic or story to compare (e.g. 'EU AI Act')."},
            "cluster_id": {"type": "string"},
            "story_id": {"type": "string", "description": "Followed story id (resolved from topic when omitted)."},
        },
        "required": [],
    },
)
def news_settings_compare_perspectives(
    runtime: Any,
    session: Any = None,
    topic: str = "",
    cluster_id: str = "",
    story_id: str = "",
) -> dict[str, Any]:
    clean_topic = clean_topic_text(topic).strip(" .,")
    sid = (story_id or "").strip()
    if not sid and clean_topic:
        match = _find_followed_story(runtime, title=clean_topic)
        if match is not None:
            sid = str(match["story_id"])
    if not clean_topic and not (cluster_id or "").strip() and not sid:
        return {"model_payload": {"ok": False, "error": "Provide a topic, cluster_id, or followed story to compare."}}
    try:
        res = runtime.news._collect_topic_perspective_articles(
            clean_topic, cluster_id=(cluster_id or "").strip(), followed_story_id=sid, limit_families=8
        )
    except Exception as exc:
        return {"model_payload": {"ok": False, "error": str(exc)}}
    fam_articles = list(res.get("fam_articles") or [])
    outlets = [
        {
            "domain": str(a.get("domain") or ""),
            "family": str(a.get("family") or a.get("domain") or ""),
            "title": str(a.get("title_tr") or a.get("title") or "")[:140],
            "trust_effective": float(a.get("trust_effective") or 0.0),
            "language": str(a.get("language") or ""),
        }
        for a in fam_articles[:8]
    ]
    label = str(res.get("topic_label") or clean_topic or "this story")
    families = sorted({o["family"] for o in outlets if o["family"]})
    card = {
        "id": f"card_{secrets.token_hex(4)}",
        "kind": "news_perspectives_preview_card",
        "title": f"Perspectives: {label}",
        "subtitle": (
            f"{len(families)} independent source famil{'y' if len(families) == 1 else 'ies'} covering this story"
            if outlets
            else "No independent coverage found yet. Satz will keep matching new articles as feeds sync."
        ),
        "data": {
            "topic": label,
            "cluster_id": str(res.get("cluster_id") or cluster_id or ""),
            "story_id": sid,
            "outlets": outlets,
            "blind_spots": list(res.get("blind_spots") or [])[:6],
            "open_lane": "perspectives",
        },
    }
    return {
        "model_payload": {
            "ok": True,
            "topic": label,
            "independent_families": len(families),
            "outlets": outlets,
            "blind_spots": list(res.get("blind_spots") or [])[:6],
            "trust_rule": "effective = 0.7 * system + 0.3 * personal (hard 30% personal cap)",
            "ui_card_emitted": "news_perspectives_preview_card",
        },
        "ui_cards": [card],
    }


@satz_tool(
    name="news_settings_capture_interest_sources",
    domain="news_settings",
    mode="staged_write",
    mcp_safe=False,
    description=(
        "Capture, enable, pause, or immediately sync RSS news feeds based on the user's tracked topics, "
        "browsing interests, or a category/query filter. `capture_interests` enables curated beat feeds and "
        "probes visited/registry domains; `enable_filtered` / `pause_filtered` batch-toggles feeds matching "
        "`query` or `category`; `sync_feeds` immediately refreshes enabled RSS feeds."
    ),
    parameters={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["capture_interests", "enable_filtered", "pause_filtered", "sync_feeds"],
                "description": "Batch action or immediate RSS sync to run on news feeds.",
            },
            "query": {"type": "string", "description": "Optional domain/keyword filter for batch enable or pause."},
            "category": {"type": "string", "description": "Optional Trust Registry category (e.g. science, independent)."},
            "eligible_only": {"type": "boolean", "description": "Only toggle feeds for eligible domains when filtering."},
            "discover_live": {"type": "boolean", "description": "Run live RSS probes during capture_interests (default true)."},
            "refresh": {"type": "boolean", "description": "Trigger background feed refresh after enabling feeds (default true)."},
        },
        "required": [],
    },
)
def news_settings_capture_interest_sources(
    runtime: Any,
    session: Any = None,
    action: str = "capture_interests",
    query: str = "",
    category: str = "",
    eligible_only: bool = False,
    discover_live: bool = True,
    refresh: bool = True,
) -> dict[str, Any]:
    act = str(action or "capture_interests").strip().lower()
    if act not in ("capture_interests", "enable_filtered", "pause_filtered", "sync_feeds"):
        act = "capture_interests"
    if getattr(runtime, "news", None) is None:
        return {"model_payload": {"ok": False, "error": "Satz News engine unavailable."}}

    if act == "sync_feeds":
        if hasattr(runtime.news, "refresh_news_feeds"):
            sync_res = runtime.news.refresh_news_feeds(
                force=True,
                include_topic_search=False,
                process_to_brain=False,
                translate_recent=False,
            ) or {}
            fetched_n = int(sync_res.get("fetched_feeds") or 0)
            new_n = int(sync_res.get("articles_ingested") or sync_res.get("new_articles") or 0)
            nm_n = int(sync_res.get("not_modified") or 0)
            note = f"Synced {fetched_n} feed(s) · {new_n} new article(s) · {nm_n} unchanged"
        else:
            sync_res = trigger_news_refresh(runtime, recluster=True, wake=True, reason="news_settings_sync_feeds")
            fetched_n = 0
            new_n = 0
            nm_n = 0
            note = "Triggered news feed refresh"
        card = build_news_settings_status_card(runtime, title="Synced news feeds", note=note)
        return {
            "model_payload": {
                "ok": bool(sync_res.get("ok", True)),
                "action": "sync_feeds",
                "fetched_feeds": fetched_n,
                "new_articles": new_n,
                "not_modified": nm_n,
                "errors": list(sync_res.get("errors") or [])[:10],
                "ui_card_emitted": "news_settings_status_card",
            },
            "ui_cards": [card],
        }

    if not hasattr(runtime.news, "bulk_manage_feeds"):
        return {"model_payload": {"ok": False, "error": "Satz News engine unavailable."}}

    res = runtime.news.bulk_manage_feeds(
        {
            "action": act,
            "query": str(query or "").strip(),
            "category": str(category or "").strip(),
            "eligible_only": bool(eligible_only),
            "discover_live": bool(discover_live),
            "refresh": bool(refresh),
        }
    )
    if act == "capture_interests":
        enabled_n = int(res.get("feeds_enabled") or 0)
        probed_n = int(res.get("probed") or 0)
        note = f"Matched interests: {enabled_n} feed(s) enabled · {probed_n} domain(s) probed"
        title = "Captured interest-based news sources"
    elif act == "enable_filtered":
        updated_n = int(res.get("updated") or 0)
        note = f"Batch enabled {updated_n} filtered feed(s)"
        title = "Enabled filtered news sources"
    else:
        updated_n = int(res.get("updated") or 0)
        note = f"Batch paused {updated_n} filtered feed(s)"
        title = "Paused filtered news sources"

    card = build_news_settings_status_card(runtime, title=title, note=note)
    payload = {
        "ok": bool(res.get("ok", True)),
        "action": act,
        "feeds_enabled": int(res.get("feeds_enabled") or res.get("updated") or 0),
        "updated": int(res.get("updated") or res.get("feeds_enabled") or 0),
        "probed": int(res.get("probed") or 0),
        "discovered": int(res.get("discovered") or 0),
        "domains": list(res.get("domains") or [])[:15],
        "ui_card_emitted": "news_settings_status_card",
    }
    return {"model_payload": payload, "ui_cards": [card]}
