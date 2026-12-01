"""
v0.24 F2: dynamic, personal News topic suggestions built from the user's own on-device signals.

Signals (all local, all per-profile):
  * asks       explicit questions (`satz_behavior_events`: chat_prompt, news_perspectives, news_briefing)
  * browsing   captured page titles in the Planck `queries` log (weighted low; email/inbox titles dropped)
  * brain      SatzBrain topic / project / org / story / product entities
  * trending   subjects recurring across recent story clusters in the user's own feeds
  * related    subjects co-occurring with the user's tracked topics in their matching clusters

Guards (see dev/plans/v0.24-find-in-page-dynamic-topics/v1.md, "No-Shortcut Rules"):
  * People gate: the profile name, mail contacts, Brain person/account entities, emails and anything the PII
    scrubber alters are never suggested.
  * Newsworthy gate: search/browsing-derived phrases must also appear in articles from the user's feeds (or be a
    Brain topic), which filters inbox subjects, shopping promos and app/site names without any hardcoded lists of
    the owner's data.
  * Never suggests tracked or suppressed topics (normalized + fuzzy match against names and keywords).
"""
from __future__ import annotations

import json
import math
import re
import time
from collections import Counter, defaultdict
from typing import Any

# Generic web / UI vocabulary that is never a news topic on its own (language-generic, not user-specific).
_GENERIC_TERMS: set[str] = {
    "home", "page", "new", "news", "latest", "update", "updates", "today", "week", "inbox", "mail", "email",
    "account", "accounts", "login", "log", "sign", "signin", "settings", "search", "results", "your", "you",
    "our", "the", "this", "that", "here", "there", "what", "which", "who", "how", "why", "when", "please", "thanks",
    "hello", "hi", "re", "fwd", "fw", "unsubscribe", "subscribe", "view", "online", "browser", "click", "free",
    "sale", "deal", "deals", "offer", "offers", "order", "orders", "shipping", "delivery", "service", "support",
    "help", "get", "got", "set", "now", "just", "more", "all", "best", "top", "video", "videos", "watch", "live",
    "share", "comments", "reviews", "review", "summary", "report", "daily", "weekly", "monthly", "status", "task",
    "tasks", "approval", "request", "requests", "document", "file", "files", "untitled", "tab", "tabs", "a", "an",
    "and", "or", "of", "for", "to", "in", "on", "at", "by", "with", "from", "is", "are", "was", "be", "it", "i",
    "me", "my", "we", "us", "they", "them", "he", "she", "his", "her", "its", "about", "after", "before", "over",
    "into", "says", "said", "will", "can", "could", "would", "should", "may", "might", "also", "not", "no", "yes",
    "january", "february", "march", "april", "june", "july", "august", "september", "october", "november",
    "december", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "year", "years",
}
# Role / title words split names ("Former Philippine President Duterte" -> "Philippine", "Duterte").
_ROLE_WORDS: set[str] = {
    "former", "president", "minister", "prime", "chancellor", "ceo", "cfo", "cto", "chief", "leader", "king",
    "queen", "prince", "princess", "pope", "general", "senator", "governor", "mayor", "secretary", "spokesperson",
    "founder", "chairman", "chair", "director", "head", "judge", "mr", "mrs", "ms", "dr", "sir", "lord",
}
_SITE_UI_TITLE_RE = re.compile(r"^\(\d+\)\s|^\[[^\]]*\]|@|\b(?:re|fwd?|aw|wg)\s*:", re.I)
_DOMAIN_RE = re.compile(r"^[a-z0-9-]+(?:\.[a-z0-9-]+)+$", re.I)
_TOKEN_RE = re.compile(r"[A-Za-z0-9À-ɏ][A-Za-z0-9À-ɏ'’&.\-]*")
_ASK_EVENT_TYPES = ("chat_prompt", "news_perspectives", "news_briefing")

SOURCE_WEIGHT = {"asks": 1.6, "related": 1.35, "brain": 1.25, "trending": 1.0, "browsing": 0.55}


def clean_display(text: str) -> str:
    """Display form: possessive suffix dropped ("Spain's" -> "Spain"), whitespace collapsed."""
    t = str(text or "").replace("’", "'").strip()
    t = re.sub(r"'s$", "", t)  # only a trailing possessive ("Spain's" -> "Spain"); keep "Baldur's Gate"
    return re.sub(r"\s+", " ", t).strip(" .-'")


def norm_phrase(text: str) -> str:
    t = str(text or "").replace("’", "'").strip().lower()
    t = re.sub(r"'s$", "", t)  # trailing possessive only; internal apostrophes become spaces (FTS tokenization)
    t = re.sub(r"[^\w\s&+\-]", " ", t, flags=re.UNICODE)
    return re.sub(r"\s+", " ", t).strip()


def _tokens(text: str) -> list[str]:
    return [w for w in norm_phrase(text).split() if w]


def is_generic_phrase(phrase: str) -> bool:
    toks = _tokens(phrase)
    if not toks or len(" ".join(toks)) < 3:
        return True
    if all(t in _GENERIC_TERMS or t.isdigit() for t in toks):
        return True
    if len(toks) == 1 and (len(toks[0]) < 3 or toks[0].isdigit()):
        return True
    if _DOMAIN_RE.match(phrase.strip()):
        return True
    return False


def extract_subject_phrases(text: str, *, lowercase_ngrams: bool = False, max_len: int = 4) -> list[str]:
    """
    Subject phrases from a headline / title / question:
      * capitalized spans (1-4 tokens; joiners of/the/de/& allowed inside), sentence-initial single words only when
        they are acronyms or not generic;
      * optionally (for the user's own questions, often typed lowercase) content-word bigrams/trigrams.
    """
    raw = str(text or "")
    toks = _TOKEN_RE.findall(raw)
    out: list[str] = []
    cur: list[str] = []
    start = [0]

    def _flush() -> None:
        if not cur:
            return
        span = cur[:max_len]
        # A single capitalized word at the very start of a title / sentence is grammatical capitalization, not a
        # proper noun ("Important: ...", "European ..."), unless it is an acronym or a code with digits.
        if len(span) == 1 and start[0] == 0 and not (span[0].isupper() and len(span[0]) >= 2) and not re.search(r"\d", span[0]):
            cur.clear()
            return
        while span and span[-1].lower() in {"of", "the", "de", "&", "and"}:
            span = span[:-1]
        # Split at an interior short all-caps token ("Nvidia CEO Jensen Huang" -> "Nvidia", "Jensen Huang").
        parts: list[list[str]] = [[]]
        for j, w in enumerate(span):
            if (0 < j < len(span) - 1 and w.isupper() and 2 <= len(w) <= 4 and len(span) > 2) or w.lower() in _ROLE_WORDS:
                parts.append([])
            else:
                parts[-1].append(w)
        for part in parts:
            if part:
                ph = " ".join(part).strip(".-")
                if not is_generic_phrase(ph):
                    out.append(ph)
        cur.clear()

    for i, tok in enumerate(toks):
        t = tok.strip(".-'’")
        if not t:
            _flush()
            continue
        is_cap = t[:1].isupper() or (t.isupper() and len(t) >= 2)
        joiner = t.lower() in {"of", "the", "de", "&", "and"} and cur and i + 1 < len(toks) and toks[i + 1][:1].isupper()
        # Sequel / edition numbers belong to the name they follow ("Baldur's Gate 3", "Witcher 4", "Crusader Kings III").
        if cur and (re.fullmatch(r"\d{1,4}", t) or re.fullmatch(r"[IVX]{1,4}", t)):
            cur.append(t)
            continue
        if is_cap and not (i == 0 and not cur and t.lower() in _GENERIC_TERMS and not t.isupper()):
            if not cur:
                start[0] = i
            cur.append(t)
        elif joiner:
            cur.append(t)
        else:
            _flush()
    _flush()

    if lowercase_ngrams:
        words = [w for w in _tokens(raw) if w not in _GENERIC_TERMS and not w.isdigit() and len(w) >= 3]
        for n in (3, 2):
            for i in range(len(words) - n + 1):
                ph = " ".join(words[i : i + n])
                if not is_generic_phrase(ph):
                    out.append(ph)
    seen: set[str] = set()
    uniq: list[str] = []
    for ph in out:
        k = norm_phrase(ph)
        if k and k not in seen:
            seen.add(k)
            uniq.append(ph)
    return uniq


def binom_sf(x: int, n: int, p: float) -> float:
    """P(X >= x) for X ~ Binomial(n, p). Exact sum; n here is a cluster count (hundreds at most)."""
    if x <= 0:
        return 1.0
    if n <= 0 or x > n:
        return 0.0
    p = min(max(p, 1e-9), 1.0 - 1e-9)
    total = 0.0
    log_p, log_q = math.log(p), math.log(1.0 - p)
    for k in range(x, n + 1):
        total += math.exp(math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1) + k * log_p + (n - k) * log_q)
    return min(1.0, total)


# Over-representation must be statistically surprising, not just a ratio: on small samples (a topic with 6 tagged
# clusters) a broad word like "Europe" in 3 of them has lift >= 2 by chance.
SIGNIFICANCE_P = 0.01


def _jaccard(a: set[str], b: set[str]) -> float:
    return len(a & b) / float(len(a | b)) if a and b else 0.0


def covered_by(phrase: str, existing: list[tuple[str, list[str]]]) -> bool:
    """True when `phrase` duplicates a tracked / suppressed topic (name or keyword, normalized + fuzzy)."""
    p = norm_phrase(phrase)
    if not p:
        return True
    p_toks = set(p.split())
    for name, kws in existing:
        for ref in [name, *kws]:
            r = norm_phrase(ref)
            if not r:
                continue
            if p == r or re.search(rf"(?<!\w){re.escape(p)}(?!\w)", r) or (
                len(r.split()) >= 1 and re.search(rf"(?<!\w){re.escape(r)}(?!\w)", p) and len(r) >= 4
            ):
                return True
            if _jaccard(p_toks, set(r.split())) >= 0.6:
                return True
    return False


class TopicSignalCollector:
    """Collects candidate topics from the user's on-device signals. Construct per request (cheap)."""

    def __init__(self, runtime: Any, *, now: float | None = None) -> None:
        self.rt = runtime
        self.now = float(now if now is not None else time.time())
        self._people: set[str] | None = None

    # ── guards ────────────────────────────────────────────────────────────
    def people_names(self) -> set[str]:
        if self._people is not None:
            return self._people
        names: set[str] = set()
        pm = getattr(self.rt, "passwords", None)
        try:
            prof = (pm.list_profiles() or {}).get("active_profile") if pm is not None else None
            if prof and prof.get("name"):
                names.add(norm_phrase(str(prof["name"])))
                names.update(t for t in _tokens(str(prof["name"])) if len(t) >= 3)
        except Exception:
            pass
        contacts = getattr(getattr(self.rt, "mail", None), "contacts", None)
        if contacts is not None:
            try:
                for c in (contacts.list_contacts(limit=500) or {}).get("contacts") or []:
                    dn = norm_phrase(str(c.get("display_name") or ""))
                    if dn and "@" not in dn:
                        names.add(dn)
            except Exception:
                pass
        brain = getattr(self.rt, "brain", None)
        if brain is not None and not getattr(brain, "locked", True):
            try:
                for ent in brain.list_entities()[:400]:
                    if str(ent.get("type") or "").lower() in ("person", "account"):
                        nm = norm_phrase(str(ent.get("name") or ""))
                        if nm:
                            names.add(nm)
            except Exception:
                pass
        self._people = {n for n in names if n}
        return self._people

    def passes_people_gate(self, phrase: str) -> bool:
        p = norm_phrase(phrase)
        if not p or "@" in phrase or re.search(r"\d{5,}", phrase):
            return False
        people = self.people_names()
        if p in people:
            return False
        if any(p == n or re.search(rf"(?<!\w){re.escape(n)}(?!\w)", p) for n in people if len(n) >= 4 and " " in n):
            return False
        brain = getattr(self.rt, "brain", None)
        if brain is not None:
            try:
                scrubbed = norm_phrase(brain.scrub_pii_for_external_query(phrase) or "")
                if scrubbed != p:
                    return False
            except Exception:
                return False
        return True

    def newsworthy_counts(self, phrases: list[str]) -> dict[str, int]:
        """How many articles in the user's own feeds mention each phrase (FTS5 phrase query, all indexed fields)."""
        out: dict[str, int] = {}
        store = getattr(self.rt, "store", None)
        if store is None:
            return out
        lock = getattr(self.rt, "store_lock", None)

        def _run() -> None:
            for ph in phrases:
                q = norm_phrase(ph)
                if not q:
                    continue
                fts_q = '"' + q.replace('"', " ") + '"'
                try:
                    row = store.db.execute(
                        "SELECT COUNT(*) FROM satz_news_fts WHERE satz_news_fts MATCH ?", (fts_q,)
                    ).fetchone()
                    out[ph] = int(row[0] if row else 0)
                except Exception:
                    out[ph] = 0

        if lock is not None:
            with lock:
                _run()
        else:
            _run()
        return out

    def _db_rows(self, sql: str, params: tuple = ()) -> list[Any]:
        store = getattr(self.rt, "store", None)
        if store is None:
            return []
        lock = getattr(self.rt, "store_lock", None)
        try:
            if lock is not None:
                with lock:
                    return store.db.execute(sql, params).fetchall()
            return store.db.execute(sql, params).fetchall()
        except Exception:
            return []

    # ── signal sources ────────────────────────────────────────────────────
    def from_asks(self, days: float = 60.0) -> list[dict[str, Any]]:
        """
        Subjects of the user's own questions. Capitalized spans (proper nouns) and code-like tokens with digits
        ("ck3", "gpt5", "ps5") count directly; lowercase multi-word fragments are kept only as `ngram=True`
        candidates that must later prove feed coverage (they are often pieces of one question, not subjects).
        """
        cutoff = self.now - days * 86400.0
        ph = ",".join("?" for _ in _ASK_EVENT_TYPES)
        rows = self._db_rows(
            f"SELECT query, ts FROM satz_behavior_events WHERE event_type IN ({ph}) AND ts >= ? AND LENGTH(query) > 0 ORDER BY ts DESC LIMIT 400",
            (*_ASK_EVENT_TYPES, cutoff),
        )
        counts: Counter[str] = Counter()
        recency: dict[str, float] = defaultdict(float)
        display: dict[str, str] = {}
        ngram_keys: set[str] = set()
        for r in rows:
            q = str(r["query"] or "")
            age_d = max(0.0, (self.now - float(r["ts"] or self.now)) / 86400.0)
            w = math.exp(-age_d * math.log(2) / 14.0)
            found: dict[str, tuple[str, bool]] = {}
            for p in extract_subject_phrases(q):
                found[norm_phrase(p)] = (p, False)
            for tok in _tokens(q):
                if re.search(r"[a-z]", tok) and re.search(r"\d", tok) and 2 <= len(tok) <= 12 and tok not in _GENERIC_TERMS:
                    found.setdefault(tok, (tok.upper(), False))
            for p in extract_subject_phrases(q, lowercase_ngrams=True):
                k = norm_phrase(p)
                if k not in found:
                    found[k] = (p, True)
            for k, (p, is_ngram) in found.items():
                if not k:
                    continue
                counts[k] += 1
                recency[k] += w
                if is_ngram:
                    ngram_keys.add(k)
                if k not in display or (p[:1].isupper() and not display[k][:1].isupper()):
                    display[k] = p
        out = []
        for k, c in counts.items():
            out.append({"key": k, "name": display[k], "source": "asks", "count": c, "weight": recency[k], "ngram": k in ngram_keys})
        # Drop fragments subsumed by a stronger candidate with the same support ("ck3 console" when "CK3" holds it).
        strong = [o for o in out if not o["ngram"]]
        return [
            o
            for o in out
            if not o["ngram"]
            or not any(
                (set(st["key"].split()) <= set(o["key"].split()) or set(o["key"].split()) < set(st["key"].split()))
                and st["count"] >= o["count"]
                for st in strong
            )
        ]

    def from_browsing(self, days: float = 30.0) -> list[dict[str, Any]]:
        cutoff = self.now - days * 86400.0
        rows = self._db_rows(
            "SELECT question, ts FROM queries WHERE ts >= ? AND question IS NOT NULL ORDER BY ts DESC LIMIT 3000",
            (cutoff,),
        )
        days_seen: dict[str, set[int]] = defaultdict(set)
        display: dict[str, str] = {}
        for r in rows:
            title = str(r["question"] or "").strip()
            if not title or _SITE_UI_TITLE_RE.search(title):
                continue  # inbox / email subjects, "(3) Site" counters, replies & forwards
            day = int(float(r["ts"] or 0) // 86400)
            for p in extract_subject_phrases(title):
                k = norm_phrase(p)
                days_seen[k].add(day)
                display.setdefault(k, p)
        def _strong_name(nm: str) -> bool:
            toks = nm.split()
            return len(toks) >= 2 or (len(toks) == 1 and ((toks[0].isupper() and len(toks[0]) >= 2) or bool(re.search(r"\d", toks[0]))))

        return [
            {"key": k, "name": display[k], "source": "browsing", "count": len(d), "weight": float(len(d))}
            for k, d in days_seen.items()
            if len(d) >= 2 and _strong_name(display[k])  # page-title evidence is weak: single plain words never qualify
        ]

    def from_brain(self) -> list[dict[str, Any]]:
        brain = getattr(self.rt, "brain", None)
        if brain is None or getattr(brain, "locked", True):
            return []
        out: list[dict[str, Any]] = []
        try:
            ents = brain.list_entities()[:300]
        except Exception:
            return []
        for ent in ents:
            et = str(ent.get("type") or ent.get("entity_type") or "").lower()
            if et not in ("topic", "project", "org", "organization", "story", "product"):
                continue
            nm = str(ent.get("name") or "").strip()
            if not nm or is_generic_phrase(nm):
                continue
            out.append({"key": norm_phrase(nm), "name": nm, "source": "brain", "count": 1, "weight": 1.0, "entity_type": et})
        return out

    def _clusters(self, days: float = 14.0) -> list[dict[str, Any]]:
        cutoff = self.now - days * 86400.0
        rows = self._db_rows(
            """
            SELECT cluster_id, headline, independent_families, COALESCE(topic_tags_json, '[]') AS tags,
                   COALESCE(first_seen_at, updated_at) AS first_seen
            FROM satz_news_clusters c
            WHERE is_hidden = 0 AND COALESCE(first_seen_at, updated_at) >= ? AND LENGTH(TRIM(headline)) > 0
              AND EXISTS (SELECT 1 FROM satz_news_articles a WHERE a.cluster_id = c.cluster_id)
            ORDER BY first_seen DESC
            LIMIT 1500
            """,
            (cutoff,),
        )
        out = []
        for r in rows:
            try:
                tags = [str(t) for t in json.loads(str(r["tags"] or "[]"))]
            except Exception:
                tags = []
            out.append(
                {
                    "cluster_id": str(r["cluster_id"]),
                    "headline": str(r["headline"] or ""),
                    "families": int(r["independent_families"] or 1),
                    "tags": tags,
                    "first_seen": float(r["first_seen"] or 0.0),
                }
            )
        return out

    def from_feeds(self, tracked_names: list[str], recent_hours: float = 72.0) -> list[dict[str, Any]]:
        """
        trending: phrases SPIKING in the last 72h against the user's own 14-day baseline (lift >= 2), not merely
                  frequent ones ("Europe", "China" appear every day and are skipped).
        related:  phrases over-represented in a tracked topic's clusters vs all clusters (lift >= 2, >= 2 clusters,
                  binomial p <= 0.01 against the base rate). Trending uses the same significance check.
        Ubiquitous phrases (in > 20% of clusters) never qualify.
        """
        clusters = self._clusters()
        if not clusters:
            return []
        recent_cut = self.now - recent_hours * 3600.0
        n_all = len(clusters)
        recent = [c for c in clusters if c["first_seen"] >= recent_cut]
        base = [c for c in clusters if c["first_seen"] < recent_cut]
        n_recent, n_base = max(1, len(recent)), len(base)
        phrase_clusters: dict[str, set[str]] = defaultdict(set)
        recent_hits: dict[str, set[str]] = defaultdict(set)
        base_hits: dict[str, set[str]] = defaultdict(set)
        fams: Counter[str] = Counter()
        display: dict[str, str] = {}
        tracked_low = {norm_phrase(t): t for t in tracked_names}
        topic_clusters: dict[str, set[str]] = defaultdict(set)
        topic_phrase: dict[tuple[str, str], set[str]] = defaultdict(set)
        for cl in clusters:
            keys = {}
            for p in extract_subject_phrases(cl["headline"]):
                k = norm_phrase(p)
                if k:
                    keys[k] = p
            parents = {tracked_low[norm_phrase(t)] for t in cl["tags"] if norm_phrase(t) in tracked_low}
            for parent in parents:
                topic_clusters[parent].add(cl["cluster_id"])
            for k, p in keys.items():
                display.setdefault(k, clean_display(p))
                phrase_clusters[k].add(cl["cluster_id"])
                (recent_hits if cl["first_seen"] >= recent_cut else base_hits)[k].add(cl["cluster_id"])
                if cl["first_seen"] >= recent_cut:
                    fams[k] += cl["families"]
                for parent in parents:
                    topic_phrase[(parent, k)].add(cl["cluster_id"])
        out: list[dict[str, Any]] = []
        for k, cids in phrase_clusters.items():
            if len(cids) / float(n_all) > 0.20:
                continue  # ubiquitous in this user's feeds: background noise, not a topic signal
            r_n, b_n = len(recent_hits.get(k, ())), len(base_hits.get(k, ()))
            if r_n < 2:
                continue
            r_rate = r_n / float(n_recent)
            b_rate = (b_n + 1.0) / float(n_base + 2.0) if n_base else None
            lift = (r_rate / b_rate) if b_rate else None
            if lift is None and n_all < 40:
                continue  # too little history to call anything a spike
            if lift is not None and lift < 2.0:
                continue
            if b_rate is not None and binom_sf(r_n, n_recent, b_rate) > SIGNIFICANCE_P:
                continue
            out.append({"key": k, "name": display[k], "source": "trending", "count": r_n, "weight": float(fams[k]), "lift": lift or 0.0})
        for (parent, k), cids in topic_phrase.items():
            t_n = len(topic_clusters.get(parent, ()))
            if len(cids) < 2 or t_n < 2 or len(phrase_clusters[k]) / float(n_all) > 0.20:
                continue
            lift = (len(cids) / float(t_n)) / (len(phrase_clusters[k]) / float(n_all))
            if lift < 2.0:
                continue
            outside = len(phrase_clusters[k]) - len(cids)
            p0 = (outside + 1.0) / float(max(1, n_all - t_n) + 2.0)  # base rate among the topic's non-clusters
            if binom_sf(len(cids), t_n, p0) > SIGNIFICANCE_P:
                continue
            out.append({"key": k, "name": display[k], "source": "related", "count": len(cids), "weight": lift, "parent_topic": parent, "lift": lift})
        return out

    # ── assembly ──────────────────────────────────────────────────────────
    def collect(
        self,
        *,
        tracked: list[tuple[str, list[str]]],
        hint_terms: list[str] | None = None,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        from satz_search import _word_boundary_match

        tracked_names = [n for n, _ in tracked]
        raw = [*self.from_asks(), *self.from_brain(), *self.from_feeds(tracked_names), *self.from_browsing()]
        # Merge by key keeping the strongest source evidence per phrase.
        by_key: dict[str, dict[str, Any]] = {}
        for c in raw:
            k = c["key"]
            if not k or is_generic_phrase(c["name"]) or covered_by(c["name"], tracked):
                continue
            score = SOURCE_WEIGHT.get(c["source"], 1.0) * (1.0 + math.log1p(float(c.get("weight") or 0.0))) * (1.0 + 0.25 * min(6, int(c.get("count") or 1)))
            name_toks = str(c["name"]).split()
            if len(name_toks) == 1 and not (name_toks[0].isupper() and len(name_toks[0]) >= 2) and not re.search(r"\d", name_toks[0]):
                score *= 0.55  # single plain words ("European", "Spain") are weaker subjects than "Jensen Huang" / "CK3"
            prev = by_key.get(k)
            if prev is None or score > prev["score"]:
                by_key[k] = {**c, "score": score, "sources": sorted({c["source"], *(prev.get("sources", []) if prev else [])})}
            else:
                prev["sources"] = sorted({c["source"], *prev.get("sources", [])})
                prev["score"] += 0.2 * score
            if c["source"] != "asks" or not c.get("ngram"):
                by_key[k]["ngram"] = False
        cands = list(by_key.values())
        if hint_terms:
            terms = [t for t in hint_terms if len(t) >= 2]
            cands = [c for c in cands if any(_word_boundary_match(c["name"], c["name"].lower(), t) for t in terms)]
        cands.sort(key=lambda c: -c["score"])
        cands = cands[:80]

        # Newsworthy gate for search/browsing-derived candidates; boost everything that is actually in the user's feeds.
        nw = self.newsworthy_counts([c["name"] for c in cands])
        gated: list[dict[str, Any]] = []
        for c in cands:
            n_art = int(nw.get(c["name"], 0))
            c["article_count"] = n_art
            srcs = set(c.get("sources") or [c["source"]])
            if srcs <= {"browsing"} and n_art < 2:
                continue
            if srcs <= {"asks"} and (c.get("ngram") and n_art < 1 or (not c.get("ngram") and n_art < 1 and int(c.get("count") or 0) < 2)):
                continue
            if not self.passes_people_gate(c["name"]):
                continue
            c["score"] *= 1.0 + 0.15 * min(8, n_art)
            gated.append(c)
        gated.sort(key=lambda c: -c["score"])

        # Diversity: at most 3 per primary source and 2 per parent topic.
        picked: list[dict[str, Any]] = []
        per_src: Counter[str] = Counter()
        per_parent: Counter[str] = Counter()
        for c in gated:
            if per_src[c["source"]] >= 3:
                continue
            parent = str(c.get("parent_topic") or "")
            if parent and per_parent[parent] >= 2:
                continue
            if covered_by(c["name"], [(p["name"], [p["key"]]) for p in picked]):
                continue  # near-duplicate of a stronger pick ("Jazz Festival" after "Seoul Jazz Festival")
            per_src[c["source"]] += 1
            if parent:
                per_parent[parent] += 1
            picked.append(c)
            if len(picked) >= limit:
                break
        return [self._finalize(c) for c in picked]

    @staticmethod
    def reason_for(c: dict[str, Any]) -> str:
        src = c["source"]
        n = int(c.get("count") or 1)
        if src == "asks":
            return f"You asked about this {n} times" if n >= 2 else "From your recent questions"
        if src == "brain":
            return f"From your Brain ({c.get('entity_type') or 'topic'})"
        if src == "related":
            return f"Related to {c.get('parent_topic')}"
        if src == "trending":
            return f"Trending in your feeds ({n} {'story' if n == 1 else 'stories'})"
        if src == "browsing":
            return f"From pages you read on {n} days"
        return "From your activity"

    def _finalize(self, c: dict[str, Any]) -> dict[str, Any]:
        name = clean_display(str(c["name"]))[:80]
        if name.islower():
            name = " ".join(w[:1].upper() + w[1:] if w not in {"of", "and", "the", "de"} else w for w in name.split())
        return {
            "name": name,
            "keywords": [norm_phrase(name)],
            "reason": self.reason_for(c),
            "source": c["source"],
            "parent_topic": c.get("parent_topic") or "",
            "article_count": int(c.get("article_count") or 0),
        }
