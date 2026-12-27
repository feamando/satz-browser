"""v0.44 Browser Search Capture: agent web search through the user's chosen engine in a hidden private tab.

Decision record: ``dev/docs/DECISION_v0.44_browser_search_capture.md`` (D1 to D3, guardrails G1 to G8).

- Extraction rules are data (G6): ``ENGINE_RULES`` holds per-engine selectors and wall markers, ``GENERIC_RULE`` is
  the fallback. The same selector strings drive the injected read-only script in the shell
  (``src-tauri/src/search_capture.js``) and the Python extractor below (a small CSS subset translated to XPath).
- No engine-specific logic in ranking: results keep the engine's own order; the harness applies its usual filters.
- Walls stop capture (G1): a challenge, consent or login marker ends capture for that engine and query, backs the
  engine off for ``BACKOFF_SECS`` and returns so the harness falls through to the API driver, then ddgs.
- Cache (G5): in memory only, ``CACHE_TTL_SECS`` per normalized query, engine and session mode; never for
  ephemeral chats.
- Telemetry is counts only: engine id, outcome enum, latency bucket, result count. Never the query or URLs.
"""

from __future__ import annotations

import base64
import re
import threading
import time
import urllib.parse
from typing import Any

#: G1: back an engine off for 10 minutes after a challenge, consent or login wall.
BACKOFF_SECS = 600.0
#: G5: reuse a capture for 30 minutes.
CACHE_TTL_SECS = 1800.0
CACHE_MAX_ENTRIES = 128
#: Hard capture timeout handed to the shell (the shell clamps to 2000..8000 ms).
CAPTURE_TIMEOUT_MS = 8000
MAX_ITEMS = 10
MAX_HTML_CHARS = 600_000
TITLE_MAX = 200
SNIPPET_MAX = 400

DEFAULT_ENGINE = "duckduckgo"

#: Outcome enum recorded in telemetry and returned to the harness.
OUTCOMES = (
    "ok",
    "cache_hit",
    "challenge",
    "consent",
    "login",
    "timeout",
    "empty",
    "backoff",
    "unavailable",
    "skipped",
    "error",
    "blocked",
)
WALL_OUTCOMES = frozenset({"challenge", "consent", "login"})

# ---------------------------------------------------------------------------
# Rules (data only)
# ---------------------------------------------------------------------------

#: Wall markers shared by every engine. Selectors and URL markers always apply; text markers only apply when a page
#: yields zero results, so a result snippet that merely mentions CAPTCHAs never trips G1.
COMMON_WALLS: dict[str, dict[str, list[str]]] = {
    "challenge": {
        "selectors": [
            "iframe[src*=\"recaptcha\"]",
            "iframe[src*=\"hcaptcha\"]",
            "iframe[src*=\"challenges.cloudflare.com\"]",
            "div.g-recaptcha",
            "div.h-captcha",
            "div.cf-turnstile",
            "form#challenge-form",
            "#cf-challenge-running",
            "form#captcha-form",
        ],
        "url": ["/sorry/", "/captcha", "/challenge"],
        "text": [
            "unusual traffic from your computer network",
            "verify you are human",
            "checking your browser",
            "are you a robot",
            "complete the captcha",
            "confirm you are not a robot",
        ],
    },
    "consent": {
        "selectors": ["form[action*=\"consent.\"]"],
        "url": ["consent.google.", "consent.yahoo.", "/consent?"],
        "text": ["before you continue", "we use cookies and data to"],
    },
    "login": {
        "selectors": ["form input[type=\"password\"]"],
        "url": ["/signin", "/login", "/welcome"],
        "text": ["sign in to continue", "log in to continue"],
    },
}

ENGINE_RULES: dict[str, dict[str, Any]] = {
    "duckduckgo": {
        "label": "DuckDuckGo",
        "results_url": "https://html.duckduckgo.com/html/?q={q}",
        "host": "html.duckduckgo.com",
        "result": "div.result",
        "skip": "div.result--ad",
        "title": "a.result__a",
        "link": "a.result__a",
        "snippet": ".result__snippet",
        "ready": "div.result, div.no-results",
        "walls": {
            "challenge": {"selectors": ["div.anomaly-modal__mask", "form#challenge-form"], "url": [], "text": ["if this error persists"]},
        },
        "redirects": [{"host": "duckduckgo.com", "path": "/l/", "param": "uddg", "decode": "plain"}],
        "own_hosts": ["duckduckgo.com"],
    },
    "google": {
        "label": "Google",
        "results_url": "https://www.google.com/search?q={q}&hl=en",
        "host": "www.google.com",
        "result": "div.g, div.MjjYud",
        "skip": "div[data-text-ad], div.commercial-unit-desktop-top",
        "title": "h3",
        "link": "",
        "link_from_title": True,
        "snippet": "div.VwiC3b, div[data-sncf], span.aCOpRe",
        "ready": "div#search, div#rso, form#captcha-form",
        "walls": {},
        "redirects": [
            {"host": "google.com", "path": "/url", "param": "q", "decode": "plain"},
            {"host": "google.com", "path": "/url", "param": "url", "decode": "plain"},
        ],
        "own_hosts": ["google.com", "googleusercontent.com", "gstatic.com"],
    },
    "bing": {
        "label": "Bing",
        "results_url": "https://www.bing.com/search?q={q}",
        "host": "www.bing.com",
        "result": "li.b_algo",
        "skip": "li.b_ad",
        "title": "h2 a",
        "link": "h2 a",
        "snippet": "div.b_caption p, p.b_lineclamp2, p.b_lineclamp3, div.b_algoSlug",
        "ready": "ol#b_results, div#b_captcha",
        "walls": {"challenge": {"selectors": ["div#b_captcha"], "url": [], "text": []}},
        "redirects": [{"host": "bing.com", "path": "/ck/a", "param": "u", "decode": "bing_a1"}],
        "own_hosts": ["bing.com"],
    },
    "brave": {
        "label": "Brave Search",
        "results_url": "https://search.brave.com/search?q={q}&source=web",
        "host": "search.brave.com",
        "result": "div.snippet[data-type=\"web\"]",
        "skip": "div.snippet[data-type=\"ad\"]",
        "title": ".title, .snippet-title",
        "link": "a[href]",
        "snippet": ".snippet-description, .snippet-content, .generic-snippet .content",
        "ready": "div#results, div.snippet",
        "walls": {"challenge": {"selectors": ["div#captcha", "form[action*=\"captcha\"]"], "url": [], "text": ["prove you are not a robot"]}},
        "redirects": [],
        "own_hosts": ["search.brave.com", "brave.com"],
    },
    "startpage": {
        "label": "Startpage",
        "results_url": "https://www.startpage.com/sp/search?query={q}",
        "host": "www.startpage.com",
        "result": "div.result, div.w-gl__result",
        "skip": "div.result--ad",
        "title": "h2, h3, a.result-title",
        "link": "a.result-link, a.result-title, a.w-gl__result-title",
        "snippet": "p.description, p.w-gl__description",
        "ready": "div.w-gl, section#main, div.result",
        "walls": {"challenge": {"selectors": ["form[action*=\"captcha\"]"], "url": ["/sp/captcha"], "text": []}},
        "redirects": [],
        "own_hosts": ["startpage.com"],
    },
    "ecosia": {
        "label": "Ecosia",
        "results_url": "https://www.ecosia.org/search?q={q}&method=index",
        "host": "www.ecosia.org",
        "result": "article[data-test-id=\"organic-result\"], div.result[data-test-id=\"mainline-result-web\"]",
        "skip": "article[data-test-id=\"ad-result\"]",
        "title": "[data-test-id=\"result-title\"], h2",
        "link": "a[data-test-id=\"result-link\"], a.result__link",
        "snippet": "[data-test-id=\"result-description\"], p.result__description",
        "ready": "section.mainline, article[data-test-id=\"organic-result\"], form#challenge-form",
        "walls": {},
        "redirects": [],
        "own_hosts": ["ecosia.org"],
    },
    "kagi": {
        "label": "Kagi",
        "results_url": "https://kagi.com/search?q={q}",
        "host": "kagi.com",
        "result": "div.search-result, div._0_SRI",
        "skip": "",
        "title": "a.__sri_title_link, h3",
        "link": "a.__sri_title_link, a[href]",
        "snippet": "div.__sri-desc, div._0_DESC",
        "ready": "div#main, div.search-result, form input[type=\"password\"]",
        "walls": {"login": {"selectors": ["form[action*=\"signin\"]"], "url": [], "text": []}},
        "redirects": [],
        "own_hosts": ["kagi.com"],
        "needs_session": True,
    },
}

#: Generic fallback: headline anchors (h2 or h3 inside or around a link) in page order.
GENERIC_RULE: dict[str, Any] = {
    "result": "",
    "title": "h3, h2",
    "link": "",
    "link_from_title": True,
    "snippet": "",
}


def engine_ids() -> tuple[str, ...]:
    return tuple(ENGINE_RULES.keys())


def normalize_engine(raw: Any) -> str:
    v = str(raw or "").strip().lower()
    return v if v in ENGINE_RULES else DEFAULT_ENGINE


def engine_label(engine: str) -> str:
    return str(ENGINE_RULES.get(normalize_engine(engine), {}).get("label") or engine)


def engine_results_url(engine: str, query: str) -> str:
    """One results page per query (G3); the query is URL-encoded, never spliced raw."""
    rule = ENGINE_RULES[normalize_engine(engine)]
    return str(rule["results_url"]).format(q=urllib.parse.quote_plus(str(query or "").strip()))


def merged_walls(engine: str) -> dict[str, dict[str, list[str]]]:
    rule = ENGINE_RULES.get(normalize_engine(engine), {})
    out: dict[str, dict[str, list[str]]] = {}
    for kind, base in COMMON_WALLS.items():
        extra = (rule.get("walls") or {}).get(kind) or {}
        out[kind] = {
            key: list(base.get(key) or []) + [x for x in (extra.get(key) or []) if x not in (base.get(key) or [])]
            for key in ("selectors", "url", "text")
        }
    return out


def bridge_rules(engine: str) -> dict[str, Any]:
    """The selector data handed to the shell's read-only capture script (JSON only, never code)."""
    eng = normalize_engine(engine)
    rule = ENGINE_RULES[eng]
    return {
        "engine": eng,
        "result": rule.get("result") or "",
        "skip": rule.get("skip") or "",
        "title": rule.get("title") or "",
        "link": rule.get("link") or "",
        "link_from_title": bool(rule.get("link_from_title")),
        "snippet": rule.get("snippet") or "",
        "ready": rule.get("ready") or "",
        "walls": merged_walls(eng),
        "generic": dict(GENERIC_RULE),
        "max_items": MAX_ITEMS * 2,
    }


def normalize_query(query: str) -> str:
    return re.sub(r"\s+", " ", str(query or "").strip().lower())


def latency_bucket(ms: float) -> str:
    if ms < 1000:
        return "lt1s"
    if ms < 3000:
        return "1to3s"
    if ms <= 8000:
        return "3to8s"
    return "gt8s"


# ---------------------------------------------------------------------------
# CSS subset -> XPath (shared selector data for lxml)
# ---------------------------------------------------------------------------

_COMPOUND_RE = re.compile(
    r"""^(?P<tag>[a-zA-Z][a-zA-Z0-9-]*|\*)?(?P<rest>(?:[#.][A-Za-z0-9_-]+|\[[^\]]+\])*)$"""
)
_PART_RE = re.compile(r"""([#.])([A-Za-z0-9_-]+)|\[([A-Za-z0-9_:-]+)\s*(?:([\^$*~]?=)\s*"([^"]*)")?\s*\]""")


def _xp_literal(val: str) -> str:
    if "'" not in val:
        return f"'{val}'"
    if '"' not in val:
        return f'"{val}"'
    parts = val.split("'")
    return "concat(" + ", \"'\", ".join(f"'{p}'" for p in parts) + ")"


def _compound_to_xpath(comp: str) -> str:
    m = _COMPOUND_RE.match(comp)
    if not m:
        raise ValueError(f"unsupported selector: {comp}")
    tag = m.group("tag") or "*"
    preds: list[str] = []
    for pm in _PART_RE.finditer(m.group("rest") or ""):
        if pm.group(1) == "#":
            preds.append(f"@id={_xp_literal(pm.group(2))}")
        elif pm.group(1) == ".":
            preds.append(f"contains(concat(' ', normalize-space(@class), ' '), {_xp_literal(' ' + pm.group(2) + ' ')})")
        else:
            attr, op, val = pm.group(3), pm.group(4), pm.group(5)
            if not op:
                preds.append(f"@{attr}")
            elif op == "=":
                preds.append(f"@{attr}={_xp_literal(val)}")
            elif op == "^=":
                preds.append(f"starts-with(@{attr}, {_xp_literal(val)})")
            elif op == "*=":
                preds.append(f"contains(@{attr}, {_xp_literal(val)})")
            elif op == "$=":
                lit = _xp_literal(val)
                preds.append(f"substring(@{attr}, string-length(@{attr}) - string-length({lit}) + 1) = {lit}")
            elif op == "~=":
                preds.append(f"contains(concat(' ', normalize-space(@{attr}), ' '), {_xp_literal(' ' + val + ' ')})")
    return tag + "".join(f"[{p}]" for p in preds)


def _split_compounds(branch: str) -> tuple[list[str], list[str]]:
    """Splits one selector branch into compounds and the combinators between them (" " or ">")."""
    compounds: list[str] = []
    combinators: list[str] = []
    buf = ""
    depth = 0
    quote = ""
    pending = ""
    for ch in branch:
        if quote:
            buf += ch
            if ch == quote:
                quote = ""
            continue
        if depth and ch in "\"'":
            quote = ch
            buf += ch
            continue
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth = max(0, depth - 1)
        elif depth == 0 and (ch.isspace() or ch == ">"):
            if buf:
                compounds.append(buf)
                buf = ""
                pending = pending or " "
            if ch == ">":
                pending = ">"
            continue
        if not buf and compounds:
            combinators.append(pending or " ")
            pending = ""
        buf += ch
    if buf:
        compounds.append(buf)
    return compounds, combinators


def css_to_xpath(selector: str) -> str:
    """Translates the selector subset used in ``ENGINE_RULES`` (tag, #id, .class, [attr op "v"], descendant and
    child combinators, comma lists) into a relative XPath. Raises ValueError on anything else."""
    branches: list[str] = []
    for branch in str(selector or "").split(","):
        branch = branch.strip()
        if not branch:
            continue
        compounds, combinators = _split_compounds(branch)
        xp = ""
        for i, comp in enumerate(compounds):
            step = _compound_to_xpath(comp)
            if i == 0:
                xp = f".//{step}"
            else:
                xp += ("/" if combinators[i - 1] == ">" else "//") + step
        if xp:
            branches.append(xp)
    if not branches:
        raise ValueError("empty selector")
    return " | ".join(branches)


# ---------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------


def _host_of(url: str) -> str:
    try:
        return (urllib.parse.urlsplit(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def _host_matches(host: str, suffix: str) -> bool:
    suffix = suffix.split("/", 1)[0].lower()
    return host == suffix or host.endswith("." + suffix)


def _decode_bing_a1(val: str) -> str:
    v = str(val or "")
    if not v.startswith("a1"):
        return v
    raw = v[2:]
    try:
        return base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8", errors="strict")
    except Exception:
        return ""


def unwrap_redirect(href: str, engine: str, base_url: str = "") -> str:
    """Resolves an engine redirect wrapper (data in ``ENGINE_RULES[engine]['redirects']``) to the real target.

    Returns an absolute URL (possibly still the engine's own host, which the caller drops), or "" when the href is
    not http(s)."""
    raw = str(href or "").strip()
    if not raw or raw.startswith(("javascript:", "#", "mailto:", "data:")):
        return ""
    base = base_url or ENGINE_RULES[normalize_engine(engine)]["results_url"].format(q="")
    try:
        absu = urllib.parse.urljoin(base, raw)
        parts = urllib.parse.urlsplit(absu)
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https"):
        return ""
    host = (parts.hostname or "").lower()
    for rd in ENGINE_RULES[normalize_engine(engine)].get("redirects") or []:
        if not _host_matches(host, str(rd.get("host") or "")):
            continue
        if not parts.path.startswith(str(rd.get("path") or "/")):
            continue
        vals = urllib.parse.parse_qs(parts.query).get(str(rd.get("param") or ""), [])
        if not vals:
            continue
        target = vals[0]
        if rd.get("decode") == "bing_a1":
            target = _decode_bing_a1(target)
        target = target.strip()
        if target.startswith(("http://", "https://")):
            return target
        return ""
    return absu


def _is_own_host(url: str, engine: str) -> bool:
    host = _host_of(url)
    if not host:
        return True
    return any(_host_matches(host, h) for h in ENGINE_RULES[normalize_engine(engine)].get("own_hosts") or [])


def _norm_text(s: str, cap: int) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()[:cap]


def _dedupe_key(url: str) -> str:
    try:
        p = urllib.parse.urlsplit(url)
    except ValueError:
        return url
    host = (p.hostname or "").lower().removeprefix("www.")
    path = p.path.rstrip("/") or "/"
    return f"{host}{path}?{p.query}"


def finalize_items(raw_items: list[dict[str, Any]], engine: str, base_url: str = "", limit: int = MAX_ITEMS) -> list[dict[str, str]]:
    """Unwraps redirects, drops the engine's own links and unsafe URLs, dedupes, keeps engine order (G6)."""
    try:
        from satz_providers import validate_safe_url
    except Exception:  # pragma: no cover - providers always importable in the sidecar
        validate_safe_url = None  # type: ignore[assignment]
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for it in raw_items or []:
        if not isinstance(it, dict):
            continue
        url = unwrap_redirect(str(it.get("url") or ""), engine, base_url)
        if not url or _is_own_host(url, engine):
            continue
        if validate_safe_url is not None:
            try:
                validate_safe_url(url, resolve_dns=False)
            except ValueError:
                continue
        key = _dedupe_key(url)
        if key in seen:
            continue
        seen.add(key)
        title = _norm_text(str(it.get("title") or ""), TITLE_MAX) or _host_of(url)
        out.append(
            {
                "url": url,
                "title": title,
                "domain": _host_of(url).removeprefix("www."),
                "snippet": _norm_text(str(it.get("snippet") or ""), SNIPPET_MAX),
            }
        )
        if len(out) >= limit:
            break
    return out


def _xp(doc: Any, selector: str) -> list[Any]:
    if not selector:
        return []
    try:
        return list(doc.xpath(css_to_xpath(selector)))
    except Exception:
        return []


def _elements_in_doc_order(doc: Any, selector: str) -> list[Any]:
    found = _xp(doc, selector)
    if not found:
        return []
    order = {el: i for i, el in enumerate(doc.iter())}
    uniq = list(dict.fromkeys(found))
    uniq.sort(key=lambda e: order.get(e, 0))
    return uniq


def _anchor_for(title_el: Any) -> Any:
    if title_el is None:
        return None
    if str(getattr(title_el, "tag", "")).lower() == "a":
        return title_el
    for anc in title_el.iterancestors():
        if str(anc.tag).lower() == "a":
            return anc
    inner = title_el.xpath(".//a[@href]")
    return inner[0] if inner else None


def _extract_with_rule(doc: Any, rule: dict[str, Any]) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    skip_set = set(_xp(doc, str(rule.get("skip") or "")))
    if rule.get("result"):
        containers = _elements_in_doc_order(doc, str(rule.get("result") or ""))
        # Drop containers nested in another container so one result is not counted twice.
        cset = set(containers)
        containers = [c for c in containers if not any(a in cset for a in c.iterancestors())]
        for box in containers:
            if box in skip_set or any(a in skip_set for a in box.iterancestors()):
                continue
            t_el = (_xp(box, str(rule.get("title") or "")) or [None])[0]
            link_el = None
            if rule.get("link"):
                link_el = (_xp(box, str(rule["link"])) or [None])[0]
            if link_el is None and (rule.get("link_from_title") or not rule.get("link")):
                link_el = _anchor_for(t_el)
            href = str(link_el.get("href") or "") if link_el is not None else ""
            if not href:
                continue
            title = t_el.text_content() if t_el is not None else link_el.text_content()
            s_el = (_xp(box, str(rule.get("snippet") or "")) or [None])[0]
            snippet = s_el.text_content() if s_el is not None else ""
            items.append({"title": title, "url": href, "snippet": snippet})
        return items
    # Container-less rule (generic fallback): headline elements in document order.
    for t_el in _elements_in_doc_order(doc, str(rule.get("title") or "")):
        if t_el in skip_set:
            continue
        a_el = _anchor_for(t_el)
        if a_el is None:
            continue
        href = str(a_el.get("href") or "")
        if not href:
            continue
        block = t_el.getparent()
        if block is not None and str(block.tag).lower() == "a":
            block = block.getparent()
        snippet = ""
        if block is not None:
            full = _norm_text(block.text_content(), 2000)
            head = _norm_text(t_el.text_content(), 2000)
            snippet = full.replace(head, "", 1).strip() if head else full
        items.append({"title": t_el.text_content(), "url": href, "snippet": snippet})
    return items


def detect_wall(doc: Any, final_url: str, engine: str, *, has_results: bool, visible_text: str = "") -> str:
    """Returns "challenge", "consent", "login" or "". Text markers only count when the page has no results."""
    walls = merged_walls(engine)
    url_low = str(final_url or "").lower()
    text_low = (visible_text or "").lower()
    if not text_low and doc is not None and not has_results:
        try:
            text_low = _norm_text(doc.text_content(), 20000).lower()
        except Exception:
            text_low = ""
    for kind in ("challenge", "consent", "login"):
        spec = walls[kind]
        if any(marker in url_low for marker in spec["url"]):
            return kind
        if doc is not None and any(_xp(doc, sel) for sel in spec["selectors"]):
            if kind == "login" and has_results:
                continue
            return kind
        if not has_results and any(marker in text_low for marker in spec["text"]):
            return kind
    return ""


def extract_results_from_html(html: str, engine: str, final_url: str = "", limit: int = MAX_ITEMS) -> dict[str, Any]:
    """Parses a captured results page. Returns ``{items, wall, used_rule}``; ``used_rule`` is ``engine`` or
    ``generic``. A page with a wall marker returns no items (G1: stop, never read around the wall)."""
    eng = normalize_engine(engine)
    try:
        from lxml import html as lxml_html

        doc = lxml_html.fromstring(str(html or "") or "<html></html>")
    except Exception:
        return {"items": [], "wall": "", "used_rule": ""}
    for bad in doc.xpath(".//script | .//style | .//noscript | .//template"):
        bad.drop_tree()
    rule = ENGINE_RULES[eng]
    items = finalize_items(_extract_with_rule(doc, rule), eng, final_url, limit)
    used = eng
    if not items:
        items = finalize_items(_extract_with_rule(doc, GENERIC_RULE), eng, final_url, limit)
        used = "generic" if items else ""
    wall = detect_wall(doc, final_url, eng, has_results=bool(items))
    if wall:
        return {"items": [], "wall": wall, "used_rule": ""}
    return {"items": items, "wall": "", "used_rule": used}


# ---------------------------------------------------------------------------
# Driver
# ---------------------------------------------------------------------------


class BrowserSearchCapture:
    """Runs one browser capture through the shell bridge with cache (G5), backoff (G1) and counts-only telemetry."""

    def __init__(self, runtime: Any) -> None:
        self.runtime = runtime
        st = getattr(runtime, "_search_capture_state", None)
        if not isinstance(st, dict):
            st = {"cache": {}, "backoff": {}, "lock": threading.Lock()}
            try:
                setattr(runtime, "_search_capture_state", st)
            except Exception:
                pass
        self._state = st

    # -- state helpers -------------------------------------------------------
    @staticmethod
    def _now() -> float:
        return time.monotonic()

    def _profile_key(self) -> str:
        hist = getattr(self.runtime, "history", None)
        try:
            return str(hist._active_pid() or "") if hist is not None else ""
        except Exception:
            return ""

    def cache_key(self, engine: str, query: str, use_user_session: bool) -> tuple[str, str, str, str]:
        return (self._profile_key(), normalize_engine(engine), normalize_query(query), "user" if use_user_session else "private")

    def backoff_until(self, engine: str) -> float:
        with self._state["lock"]:
            return float(self._state["backoff"].get(normalize_engine(engine), 0.0) or 0.0)

    def in_backoff(self, engine: str) -> bool:
        return self.backoff_until(engine) > self._now()

    def set_backoff(self, engine: str) -> None:
        with self._state["lock"]:
            self._state["backoff"][normalize_engine(engine)] = self._now() + BACKOFF_SECS

    def _cache_get(self, key: tuple[str, str, str, str]) -> list[dict[str, str]] | None:
        with self._state["lock"]:
            hit = self._state["cache"].get(key)
            if not hit:
                return None
            ts, items = hit
            if self._now() - ts > CACHE_TTL_SECS:
                self._state["cache"].pop(key, None)
                return None
            return [dict(x) for x in items]

    def _cache_put(self, key: tuple[str, str, str, str], items: list[dict[str, str]]) -> None:
        with self._state["lock"]:
            cache = self._state["cache"]
            cache[key] = (self._now(), [dict(x) for x in items])
            if len(cache) > CACHE_MAX_ENTRIES:
                oldest = sorted(cache.items(), key=lambda kv: kv[1][0])[: len(cache) - CACHE_MAX_ENTRIES]
                for k, _ in oldest:
                    cache.pop(k, None)

    def _record(self, engine: str, outcome: str, started: float, count: int) -> None:
        tel = getattr(self.runtime, "telemetry", None)
        if tel is None:
            return
        ms = (self._now() - started) * 1000.0
        try:
            tel.record(
                "search_capture",
                "capture",
                ok=outcome in ("ok", "cache_hit"),
                metrics={
                    "engine": normalize_engine(engine),
                    "outcome": outcome if outcome in OUTCOMES else "error",
                    "latency_bucket": latency_bucket(ms),
                    "result_count": int(count),
                },
            )
        except Exception:
            pass

    # -- main entry ----------------------------------------------------------
    def run(
        self,
        query: str,
        engine: str,
        *,
        limit: int = MAX_ITEMS,
        use_user_session: bool = False,
        allow_cache: bool = True,
        active_request: bool = True,
    ) -> dict[str, Any]:
        """``query`` must already be scrubbed by the caller (G7). Returns ``{outcome, items, engine, backend}``."""
        eng = normalize_engine(engine)
        started = self._now()
        out: dict[str, Any] = {"outcome": "error", "items": [], "engine": eng, "backend": f"browser:{eng}"}

        def done(outcome: str, items: list[dict[str, str]] | None = None) -> dict[str, Any]:
            out["outcome"] = outcome
            out["items"] = list(items or [])
            self._record(eng, outcome, started, len(out["items"]))
            return out

        q = str(query or "").strip()
        if not q or not active_request:
            return done("skipped")
        rule = ENGINE_RULES[eng]
        if rule.get("needs_session") and not use_user_session:
            return done("skipped")
        if not rule.get("needs_session"):
            use_user_session = False  # D3: every engine but an opted-in Kagi runs cookie-free.
        has_bridge = getattr(self.runtime, "has_webview_bridge", None)
        if not callable(getattr(self.runtime, "call_webview_bridge", None)) or not (callable(has_bridge) and has_bridge()):
            return done("unavailable")
        if self.in_backoff(eng):
            return done("backoff")
        key = self.cache_key(eng, q, use_user_session)
        if allow_cache:
            cached = self._cache_get(key)
            if cached is not None:
                return done("cache_hit", cached[:limit])

        url = engine_results_url(eng, q)
        try:
            br = self.runtime.call_webview_bridge(
                "POST",
                "/search/capture",
                payload={
                    "url": url,
                    "engine": eng,
                    "rules": bridge_rules(eng),
                    "use_user_session": bool(use_user_session),
                    "timeout_ms": CAPTURE_TIMEOUT_MS,
                },
                timeout=(CAPTURE_TIMEOUT_MS / 1000.0) + 6.0,
            )
        except Exception:
            return done("error")
        if not isinstance(br, dict):
            return done("error")
        if br.get("unavailable"):
            return done("unavailable")
        if br.get("blocked"):
            return done("blocked")
        status = str(br.get("status") or "").strip().lower()
        final_url = str(br.get("final_url") or br.get("url") or url)
        html = str(br.get("html") or "")[:MAX_HTML_CHARS]

        wall = status if status in WALL_OUTCOMES else ""
        items: list[dict[str, str]] = []
        if not wall:
            js_items = br.get("items") if isinstance(br.get("items"), list) else []
            items = finalize_items(js_items, eng, final_url, limit)
            if html:
                parsed = extract_results_from_html(html, eng, final_url, limit)
                if parsed["wall"]:
                    wall = parsed["wall"]
                    items = []
                elif not items:
                    items = parsed["items"]
            elif not items:
                wall = detect_wall(None, final_url, eng, has_results=False, visible_text=str(br.get("visible_text") or ""))
        if wall:
            # G1: stop for this engine and query, no retry or alternate URL; back off 10 minutes.
            self.set_backoff(eng)
            return done(wall)
        if not items:
            if status == "timeout":
                return done("timeout")
            if not br.get("ok") and status not in ("ok", "empty"):
                return done("error")
            return done("empty")
        if allow_cache:
            self._cache_put(key, items)
        return done("ok", items)
