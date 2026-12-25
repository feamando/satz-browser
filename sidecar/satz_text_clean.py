"""
Content hygiene helpers for Satz v0.40 feeds, captures, bookmarks, and mail triage.

Deterministic text cleaning that removes capture section markers, consent/cookie/login
walls, boilerplate footer/nav runs, raw URLs, opaque tokens, and notification counters
from titles and summaries while preserving full capture context for chat tools.
"""

from __future__ import annotations

import html
import re
from urllib.parse import urlparse

_BLOCK_MARKER_RE = re.compile(r"^\[([A-Z0-9 /(),:&+_.-]{3,80})\]\s*(.*)$")
_OPEN_TAB_MARKER_RE = re.compile(r"^\[(?:OPEN\s+TAB|CAPTURED\s+PAGE)\b[^\]]*\]\s*(.*)$", re.IGNORECASE)
_CAPTURED_BOUNDARY_RE = re.compile(r"^-{2,}\s*(?:Start|End)\s+of\s+Captured(?:\s+Content|\s+Page)?\s*-{2,}$", re.IGNORECASE)
_ITEM_MARKER_RE = re.compile(
    r"^\[ITEM\s+\d+\]\s*.*?(?:\|\s*link:\s*\S+|\|\s*image:\s*\S+|$)",
    re.IGNORECASE,
)
_NUMBERED_ROW_RE = re.compile(r"^\[\d+\]\s+.{12,}$")
_MD_LINK_BULLET_RE = re.compile(r"^[-*]\s+\[[^\]]+\]\(https?://[^)]+\)\s*$", re.IGNORECASE)
_RAW_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_MAILTO_RE = re.compile(r"mailto:\S+", re.IGNORECASE)
_LONG_TOKEN_RE = re.compile(r"\b(?:[A-Za-z0-9_-]{36,}|[0-9a-f]{24,})\b")
_LEADING_COUNTER_RE = re.compile(r"^(?:\(\d+\)|\[\d+\]|\d{1,4}\+)\s+")
_SITE_SUFFIX_SPLIT_RE = re.compile(r"^(.+?)\s+(?:\||::)\s+([^|:]{2,40})$")
_DASH_SITE_SPLIT_RE = re.compile(r"^(.+?)\s+[-]\s+([A-Z][A-Za-z0-9.& ]{1,30})$")

_BOILERPLATE_LINE_RE = re.compile(
    r"^(?:"
    r"skip to (?:main )?content|skip navigation|"
    r"accept (?:all )?cookies?|reject all|customize cookies?|manage (?:cookie )?preferences?|"
    r"use necessary cookies only|we use cookies\b|"
    r"before you continue to\b|linkedin respects your privacy|"
    r"by clicking (?:continue|agree|accept|sign in|join)\b|"
    r"(?:user agreement|privacy policy|cookie policy|terms of service|terms & conditions|legal notices?)(?:\s*[,|·]\s*(?:user agreement|privacy policy|cookie policy|terms of service|accessibility|copyright))*|"
    r"(?:sign in|log in|login|create an? account|join now) to (?:continue|view|access|read|save)\b|"
    r"sign in|log in|subscribe now|sign up for our newsletter|"
    r"already a subscriber\?|unlock full access|subscribe to read\b|"
    r"verify you are human|complete the (?:security )?captcha|are you a robot|i am not a robot|"
    r"just a moment\.{0,3}|checking your browser before accessing|"
    r"all rights reserved\.?|copyright \d{4}|"
    r"advertisement|sponsored content|loading\.\.\.|"
    r"follow us on\b|share this article"
    r")\.?$",
    re.IGNORECASE,
)

_BOILERPLATE_SUBSTR_RE = re.compile(
    r"(?:"
    r"before you continue to (?:google|youtube)|"
    r"linkedin respects your privacy|"
    r"user agreement,\s*privacy policy,\s*and\s*cookie policy|"
    r"accept cookies to continue|"
    r"verify you are human|"
    r"checking your browser before accessing|"
    r"/cdn-cgi/challenge-platform"
    r")",
    re.IGNORECASE,
)

_WALL_SIGNATURES = (
    ("consent_wall", re.compile(r"before you continue to (?:google|youtube)|accept cookies to continue|respects your privacy.*user agreement.*cookie policy|manage (?:your )?privacy preferences", re.IGNORECASE | re.DOTALL)),
    ("captcha_gate", re.compile(r"just a moment\.{0,3}|checking your browser before accessing|verify you are human|complete the (?:security )?captcha|are you a robot|/cdn-cgi/challenge-platform|cloudflare", re.IGNORECASE)),
    ("login_wall", re.compile(r"(?:^|\n)\s*(?:sign in|log in|login) to (?:continue|view more content|view|access|read)\b|join or sign in to view", re.IGNORECASE)),
    ("paywall", re.compile(r"subscribe to continue reading|already a subscriber\? sign in|this content is for subscribers only", re.IGNORECASE)),
)

_KNOWN_SITE_SUFFIXES = {
    "linkedin",
    "youtube",
    "google",
    "google search",
    "facebook",
    "instagram",
    "reddit",
    "twitter",
    "x",
    "wikipedia",
    "medium",
    "substack",
    "github",
}

_RHETORICAL_QUESTION_RE = re.compile(
    r"^(?:"
    r"questions?\s+(?:about|regarding)\b|"
    r"need\s+help\b|"
    r"having\s+trouble\s+viewing\b|"
    r"can['’]?t\s+(?:see|read|view)\s+(?:this|images?)\b|"
    r"did(?:n['’]?t|\s+not)\s+(?:request|make|expect)\s+this\b|"
    r"not\s+you\??|"
    r"how\s+(?:did|was)\s+(?:we\s+do|your\s+(?:stay|experience|delivery|visit))\b|"
    r"did\s+you\s+know\b|"
    r"want\s+to\s+(?:unsubscribe|change|update|stop\s+receiving)\b|"
    r"why\s+(?:did\s+you|am\s+i)\s+receiv(?:e|ing)\b"
    r")",
    re.IGNORECASE,
)


def extract_main_capture_text(raw_text: str) -> str:
    """Extracts the primary page content section when structured DOM capture markers exist."""
    text = str(raw_text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return ""
    main_tag = "[MAIN VIEWPORT CONTENT]"
    idx = text.find(main_tag)
    if idx >= 0:
        rest = text[idx + len(main_tag) :]
        full_tag_idx = rest.find("\n[FULL PAGE VISIBLE TEXT]")
        if full_tag_idx >= 0:
            rest = rest[:full_tag_idx]
        return rest.strip()

    full_tag = "[FULL PAGE VISIBLE TEXT]"
    full_idx = text.find(full_tag)
    if full_idx >= 0:
        return text[full_idx + len(full_tag) :].strip()

    # No explicit [MAIN VIEWPORT CONTENT] header: strip preamble structured blocks cleanly
    kept_lines: list[str] = []
    skip_section = False
    for raw_ln in text.splitlines():
        s = raw_ln.strip()
        m_blk = _BLOCK_MARKER_RE.match(s)
        if m_blk:
            hdr = m_blk.group(1).strip().upper()
            skip_section = hdr in {
                "AUTHENTICATED ACCOUNT",
                "VISIBLE LIST / INBOX ROWS (TOP = LATEST)",
                "EXTRACTED PAGE ITEMS & IMAGES",
                "KEY LINKS ON PAGE",
            }
            continue
        if skip_section:
            if _ITEM_MARKER_RE.match(s) or _NUMBERED_ROW_RE.match(s) or _MD_LINK_BULLET_RE.match(s):
                continue
            if s:
                skip_section = False
        kept_lines.append(raw_ln)
    return "\n".join(kept_lines).strip()


def strip_capture_markers(text: str) -> str:
    """Removes DOM capture section headers, `[ITEM n] ... | link:` rows, and markdown key-link bullets."""
    raw = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    out: list[str] = []
    for raw_ln in raw.splitlines():
        s = raw_ln.strip()
        if not s:
            if out and out[-1] != "":
                out.append("")
            continue
        if _ITEM_MARKER_RE.match(s):
            continue
        if _MD_LINK_BULLET_RE.match(s):
            continue
        if _CAPTURED_BOUNDARY_RE.match(s):
            continue
        m_tab = _OPEN_TAB_MARKER_RE.match(s)
        if m_tab:
            tail = m_tab.group(1).strip()
            if tail:
                out.append(tail)
            continue
        m_blk = _BLOCK_MARKER_RE.match(s)
        if m_blk:
            tail = m_blk.group(2).strip()
            hdr = m_blk.group(1).strip().upper()
            if hdr in {
                "SELECTED TEXT",
                "AUTHENTICATED ACCOUNT",
                "VISIBLE LIST / INBOX ROWS (TOP = LATEST)",
                "EXTRACTED PAGE ITEMS & IMAGES",
                "KEY LINKS ON PAGE",
                "MAIN VIEWPORT CONTENT",
                "FULL PAGE VISIBLE TEXT",
                "BOOKMARK",
                "PASSAGES",
            } or hdr.startswith("CONV:"):
                if tail and hdr not in {"AUTHENTICATED ACCOUNT"}:
                    # Wait: strip `[Bookmark]` prefix when inline on title lines, keep non-header tail only if clean prose
                    out.append(tail)
                continue
        out.append(s)
    return "\n".join(out).strip()


def _is_nav_link_run(line: str) -> bool:
    """Detects pipe/dot navigation link runs such as `Home | About | Privacy | Terms`."""
    for sep in ("|", "·", "•"):
        if line.count(sep) >= 3:
            parts = [p.strip() for p in line.split(sep) if p.strip()]
            if len(parts) >= 4 and all(len(p.split()) <= 3 and len(p) <= 28 for p in parts):
                return True
    return False


def strip_boilerplate_lines(text: str) -> str:
    """Strips cookie consent, login/paywall banners, nav link runs, raw URLs, and long opaque tokens."""
    raw = html.unescape(str(text or "")).replace("\r\n", "\n").replace("\r", "\n")
    cleaned: list[str] = []
    seen_low: set[str] = set()
    for raw_ln in raw.splitlines():
        s = re.sub(r"[ \t]+", " ", raw_ln).strip()
        if not s:
            continue
        if _BOILERPLATE_LINE_RE.match(s):
            continue
        if _BOILERPLATE_SUBSTR_RE.search(s) and len(s) < 260:
            continue
        if _is_nav_link_run(s):
            continue
        # Remove raw URLs and long opaque tokens
        no_url = _RAW_URL_RE.sub("", s)
        no_tok = _LONG_TOKEN_RE.sub("", no_url)
        no_tok = re.sub(r"\s+", " ", no_tok).strip(" |·•-,;:")
        if not no_tok or len(no_tok) < 3:
            continue
        # Skip single leading-counter chrome lines like `(783) YouTube`
        if _LEADING_COUNTER_RE.match(no_tok) and len(no_tok.split()) <= 3:
            continue
        if no_tok.lower() in seen_low:
            continue
        seen_low.add(no_tok.lower())
        cleaned.append(no_tok)
    return "\n".join(cleaned).strip()


def clean_capture_for_summary(raw_text: str, *, max_len: int = 0) -> str:
    """Full hygiene pipeline for summaries, passages, and change detection."""
    main_t = extract_main_capture_text(raw_text)
    unmarked = strip_capture_markers(main_t)
    clean_t = strip_boilerplate_lines(unmarked)
    if max_len > 0:
        return clean_inline_summary(clean_t, max_len=max_len)
    return clean_t


def clean_inline_summary(raw_text: str, *, max_len: int = 260) -> str:
    """Cleans a feed snippet or summary into single-paragraph display text with zero raw URLs or markers."""
    s = strip_capture_markers(str(raw_text or ""))
    s = strip_boilerplate_lines(s)
    s = re.sub(r"^\s*[-*•]+\s+", "", s, flags=re.MULTILINE)
    s = _RAW_URL_RE.sub("", s)
    s = _LONG_TOKEN_RE.sub("", s)
    s = re.sub(r"\s+", " ", s).strip()
    if not s:
        return ""
    if len(s) <= max_len:
        return s
    cut = s[:max_len].rsplit(" ", 1)[0].strip()
    return (cut or s[:max_len].strip()) + "..."


def _domain_stem(domain_or_url: str) -> str:
    val = str(domain_or_url or "").strip().lower()
    if "://" in val:
        try:
            val = (urlparse(val).hostname or "").lower()
        except Exception:
            pass
    val = val.removeprefix("www.")
    if "." in val:
        return val.split(".", 1)[0]
    return val


def clean_title(title: str, *, domain: str = "", url: str = "") -> str:
    """Strips notification counters, bookmark tags, and trailing site suffixes cleanly."""
    t = html.unescape(str(title or ""))
    t = re.sub(r"^\s*\[bookmark\]\s*", "", t, flags=re.IGNORECASE)
    t = re.sub(r"\s+", " ", t).strip()
    if not t:
        return ""
    # Drop leading notification counters: `(783) YouTube`, `[3] Inbox`, `99+ LinkedIn`
    t = _LEADING_COUNTER_RE.sub("", t).strip()
    # Strip trailing site suffix only if a non-empty main title precedes it and suffix is site name
    stem = _domain_stem(domain or url)
    m_pipe = _SITE_SUFFIX_SPLIT_RE.match(t)
    if m_pipe:
        left, right = m_pipe.group(1).strip(), m_pipe.group(2).strip()
        right_low = re.sub(r"[^a-z0-9 ]+", "", right.lower()).strip()
        if left and (
            (stem and len(stem) >= 2 and stem in right_low)
            or right_low in _KNOWN_SITE_SUFFIXES
        ):
            t = left
    else:
        m_dash = _DASH_SITE_SPLIT_RE.match(t)
        if m_dash and stem and len(stem) >= 3:
            left, right = m_dash.group(1).strip(), m_dash.group(2).strip()
            right_low = re.sub(r"[^a-z0-9]+", "", right.lower())
            if left and (stem in right_low or right_low in _KNOWN_SITE_SUFFIXES):
                t = left
    return t.strip()


def is_wall_or_consent_page(title: str = "", text: str = "", url: str = "") -> str:
    """Returns wall reason when page/capture is a consent, cookie, login, captcha, or paywall gate."""
    t_str = str(title or "").strip()
    raw_text = str(text or "").strip()
    low_url = str(url or "").strip().lower()
    if any(tok in low_url for tok in ("/cdn-cgi/challenge", "challenges.cloudflare.com", "consent.google.", "consent.youtube.")):
        return "consent_wall"

    # Strip HTML tags/scripts/styles and boilerplate first to see how much genuine non-wall content exists
    plain_text = re.sub(r"<(script|style|noscript)\b[^>]*>.*?</\1>", " ", raw_text, flags=re.I | re.S)
    plain_text = re.sub(r"<[^>]+>", " ", plain_text)
    cleaned_body = clean_capture_for_summary(plain_text)
    cleaned_words = [w for w in re.findall(r"[A-Za-zÀ-ÖØ-öø-ÿ0-9]+", cleaned_body) if not w.isdigit()]

    head = f"{t_str}\n{plain_text[:2000]}"
    for reason, pat in _WALL_SIGNATURES:
        if pat.search(t_str):
            return reason
        if len(cleaned_words) < 40 and pat.search(head):
            return reason

    if raw_text and len(raw_text) >= 60 and len(cleaned_words) == 0:
        return "consent_wall"
    return ""


def compute_meaningful_diff(old_text: str, new_text: str) -> dict[str, float | int | bool]:
    """
    Checks whether cleaned content changed meaningfully (`>= 15%` and `>= 40` non-numeric words).
    Pure numbers/nav counters are ignored so unread badge counts never trigger false updates.
    """
    def _tokens(txt: str) -> list[str]:
        cleaned = clean_capture_for_summary(txt)
        return [
            tok.lower()
            for tok in re.findall(r"[A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ0-9'-]*", cleaned)
            if not tok.isdigit()
        ]

    old_toks = _tokens(old_text)
    new_toks = _tokens(new_text)
    if not old_toks or not new_toks:
        return {
            "meaningful": False,
            "changed_words": len(new_toks) if new_toks else 0,
            "change_ratio": 0.0,
        }

    from collections import Counter

    c_old = Counter(old_toks)
    c_new = Counter(new_toks)
    all_keys = set(c_old) | set(c_new)
    symmetric_diff = sum(abs(c_old[k] - c_new[k]) for k in all_keys)
    # Each substitution contributes 2 to symmetric diff; count distinct changed word operations
    changed_words = max(abs(len(new_toks) - len(old_toks)), (symmetric_diff + 1) // 2)
    denom = max(len(old_toks), len(new_toks), 1)
    ratio = changed_words / denom
    return {
        "meaningful": bool(changed_words >= 40 and ratio >= 0.15),
        "changed_words": int(changed_words),
        "change_ratio": round(ratio, 4),
    }


def strip_urls_for_action_check(text: str) -> str:
    """Strips URLs and mailto links so query params like `?code=` never look like human questions."""
    s = _RAW_URL_RE.sub(" ", str(text or ""))
    s = _MAILTO_RE.sub(" ", s)
    return s


def extract_clean_human_ask(subject: str, new_text: str) -> tuple[bool, str, bool]:
    """
    Checks for an authentic question or request in non-URL lines of the new mail part.
    Returns `(needs_reply, cleaned_ask, is_borderline)`.
    """
    cleaned_body = strip_urls_for_action_check(new_text)
    cleaned_subj = strip_urls_for_action_check(subject)

    # Only the sender's new text counts: stop at the first reply/forward header and skip quoted lines,
    # even if the upstream part split missed them.
    reply_header_re = re.compile(
        r"^\s*(?:on\s.+\bwrote:|am\s.+\bschrieb.*:|le\s.+\ba\s+écrit\s*:|-{2,}\s*original message\s*-{2,}|"
        r"-{2,}\s*forwarded message\s*-{2,}|from:\s.+\bsent:)",
        re.IGNORECASE,
    )
    body_lines: list[str] = []
    for raw_ln in cleaned_body.splitlines():
        if reply_header_re.match(raw_ln):
            break
        if raw_ln.lstrip().startswith(">"):
            continue
        body_lines.append(raw_ln)
    cleaned_body = "\n".join(body_lines)
    # A question in a reply/forward subject belongs to the earlier message, not to this one.
    subject_is_reply = bool(re.match(r"^\s*(?:re|aw|sv|antw|fwd?|wg)\s*(?:\[\d+\])?\s*:", subject or "", re.IGNORECASE))

    request_re = re.compile(
        r"\b(?:can\s+you|could\s+you|would\s+you|will\s+you|please\s+let\s+me\s+know|"
        r"please\s+confirm|let\s+me\s+know|please\s+reply|please\s+send|please\s+review|please\s+share|"
        r"please\s+approve|please\s+sign|please\s+take\s+a\s+look|i(?:'d|\s+would)\s+appreciate|"
        r"would\s+appreciate|when\s+you\s+get\s+a\s+chance|need\s+your\s+(?:input|feedback|approval|sign-?off|help)|"
        r"kannst\s+du|könntest\s+du|können\s+sie|könnten\s+sie|bitte\s+um\s+rückmeldung|bitte\s+bestätigen|"
        r"bitte\s+schick)\b",
        re.IGNORECASE,
    )
    weak_imperative_re = re.compile(
        r"\b(?:let\s+us\s+know|confirm\s+(?:your|the)|rsvp|respond\s+by)\b",
        re.IGNORECASE,
    )

    candidate_asks: list[tuple[str, bool]] = []
    for raw_ln in cleaned_body.splitlines():
        ln = re.sub(r"[ \t]+", " ", raw_ln).strip()
        if not ln or len(ln) < 4:
            continue
        if _BOILERPLATE_LINE_RE.match(ln) or _RHETORICAL_QUESTION_RE.match(ln):
            continue
        if "?" in ln:
            # Split into sentences to avoid picking an unrelated URL prefix or signature
            for sent in re.split(r"(?<=[?!.])\s+", ln):
                st = sent.strip()
                if not st or _RHETORICAL_QUESTION_RE.match(st):
                    continue
                if "?" in st:
                    candidate_asks.append((st, False))
                    break
        elif request_re.search(ln):
            candidate_asks.append((ln, False))
        elif weak_imperative_re.search(ln):
            candidate_asks.append((ln, True))

    if not candidate_asks and cleaned_subj and not subject_is_reply:
        if _RHETORICAL_QUESTION_RE.match(cleaned_subj):
            return False, "", False
        if "?" in cleaned_subj or request_re.search(cleaned_subj):
            clean_s = re.sub(r"\s+", " ", cleaned_subj).strip()[:140]
            return True, clean_s, "?" not in cleaned_subj

    if not candidate_asks:
        return False, "", False

    best_ask, is_borderline = candidate_asks[0]
    best_ask = _RAW_URL_RE.sub("", best_ask)
    best_ask = re.sub(r"\s+", " ", best_ask).strip(" -|·")
    if len(best_ask) > 140:
        best_ask = best_ask[:137].rsplit(" ", 1)[0].strip() + "..."
    return bool(best_ask), best_ask, is_borderline
