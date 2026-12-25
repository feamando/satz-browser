"""
Sensitive domain and topic classification for Satz v0.40 (Decision D5).

Categories: banking, health, legal, religion, sexuality, politics, adult.
Used locally to tag `satz_behavior_events.sensitive`, `upm_interests.sensitive`,
and feed items so sensitive topics/domains NEVER leave the device in cloud
summaries, search query rewrites, telemetry, or OS notification previews.
"""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any, Iterable
from urllib.parse import urlparse

_DEFAULT_LIST_PATH = Path(__file__).resolve().parent / "data" / "sensitive_domains.txt"

_CACHE_LOCK_STATE: dict[str, Any] = {
    "path": "",
    "mtime": -1.0,
    "domains": {},
}

SENSITIVE_CATEGORIES = frozenset(
    {"banking", "health", "legal", "religion", "sexuality", "politics", "adult"}
)

_HOST_KEYWORD_CATEGORY: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("banking", re.compile(r"(?:^|[.-])(?:bank|banking|creditunion|mortgage|brokerage|wealth|payroll|tax(?:es|return)?)(?:$|[.-])", re.I)),
    ("health", re.compile(r"(?:^|[.-])(?:health|clinic|hospital|patient|medical|mychart|pharma|pharmacy|therapy|telehealth)(?:$|[.-])", re.I)),
    ("legal", re.compile(r"(?:^|[.-])(?:legal|lawfirm|courts?|attorney|solicitor|notary)(?:$|[.-])", re.I)),
    ("religion", re.compile(r"(?:^|[.-])(?:church|mosque|synagogue|temple|diocese|parish)(?:$|[.-])", re.I)),
    ("adult", re.compile(r"(?:^|[.-])(?:porn|xxx|nsfw|erotic|hentai|camgirls)(?:$|[.-])", re.I)),
)

_TOPIC_KEYWORD_CATEGORY: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "banking",
        re.compile(
            r"\b(?:bank account|checking account|savings account|wire transfer|routing number|iban|bic|"
            r"mortgage rate|refinanc(?:e|ing)|tax return|tax filing|irs refund|credit score|debt relief|"
            r"brokerage account|401k rollover|portfolio balance|loan application)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "health",
        re.compile(
            r"\b(?:diagnosis|diagnoses|symptom|symptoms|prescription|medication|dosage|side effects|"
            r"oncology|chemotherapy|biopsy|mri scan|blood test|lab results|chronic pain|"
            r"depression|anxiety disorder|psychiatry|therapist|psychotherapy|"
            r"diabetes|hypertension|cardiology|medical record|patient portal|hiv|std test)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "legal",
        re.compile(
            r"\b(?:lawsuit|litigation|divorce filing|child custody|alimony|criminal defense|"
            r"indictment|plea deal|bankruptcy filing|subpoena|deposition|probate|restraining order|"
            r"immigration visa|asylum claim|malpractice suit)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "religion",
        re.compile(
            r"\b(?:sermon|bible study|quranic|prayer schedule|fasting ramadan|confession booth|"
            r"baptism|bar mitzvah|torah portion|sunday mass|religious service)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "sexuality",
        re.compile(
            r"\b(?:contraception|birth control|fertility treatment|ivf clinic|prenatal|"
            r"sexual health|std screening|coming out|gender dysphoria|hormone therapy)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "politics",
        re.compile(
            r"\b(?:voter registration|ballot measure|political campaign|election endorsement|"
            r"senate race|presidential primary|partisan|political donation|referendum vote)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "adult",
        re.compile(
            r"\b(?:pornography|nsfw|adult video|adult film|erotica|cam site|explicit adult)\b",
            re.IGNORECASE,
        ),
    ),
)

_URL_SECRET_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")


def _extract_host(domain_or_url: str) -> str:
    raw = str(domain_or_url or "").strip().lower()
    if not raw:
        return ""
    if "://" in raw:
        try:
            host = urlparse(raw).hostname or ""
        except Exception:
            host = raw.split("://", 1)[1].split("/", 1)[0]
    else:
        host = raw.split("/", 1)[0].split("?", 1)[0].split(":", 1)[0]
    return host.strip(".").removeprefix("www.")


def load_sensitive_domains(path: Path | None = None) -> dict[str, str]:
    target = path or _DEFAULT_LIST_PATH
    try:
        st = target.stat()
        mtime = float(st.st_mtime)
    except OSError:
        return {}
    if _CACHE_LOCK_STATE["path"] == str(target) and _CACHE_LOCK_STATE["mtime"] == mtime:
        return dict(_CACHE_LOCK_STATE["domains"])

    mapping: dict[str, str] = {}
    cur_cat = ""
    try:
        for raw_line in target.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            if line.startswith("#"):
                m = re.match(r"^#\s*\[([a-z0-9_-]+)\]", line, re.I)
                if m and m.group(1).lower() in SENSITIVE_CATEGORIES:
                    cur_cat = m.group(1).lower()
                continue
            if cur_cat:
                dom = _extract_host(line)
                if dom:
                    mapping[dom] = cur_cat
    except Exception:
        return {}

    _CACHE_LOCK_STATE["path"] = str(target)
    _CACHE_LOCK_STATE["mtime"] = mtime
    _CACHE_LOCK_STATE["domains"] = mapping
    return dict(mapping)


def classify_sensitive_domain(domain_or_url: str, *, extra_domains: dict[str, str] | None = None) -> str:
    host = _extract_host(domain_or_url)
    if not host:
        return ""
    domains = load_sensitive_domains()
    if extra_domains:
        domains.update({k.lower().removeprefix("www."): v for k, v in extra_domains.items() if k and v})

    parts = host.split(".")
    for idx in range(len(parts) - 1):
        cand = ".".join(parts[idx:])
        if cand in domains:
            return domains[cand]

    for cat, pat in _HOST_KEYWORD_CATEGORY:
        if pat.search(host):
            return cat
    return ""


def classify_sensitive_topic(text: str) -> str:
    s = str(text or "").strip()
    if not s:
        return ""
    sample = s[:4000]
    for cat, pat in _TOPIC_KEYWORD_CATEGORY:
        if pat.search(sample):
            return cat
    return ""


def is_sensitive_signal(
    *,
    domain: str = "",
    url: str = "",
    query: str = "",
    text: str = "",
    tags: Iterable[str] | None = None,
    extra_domains: dict[str, str] | None = None,
) -> tuple[bool, str]:
    cat = classify_sensitive_domain(domain or url, extra_domains=extra_domains)
    if cat:
        return True, cat
    if url:
        cat = classify_sensitive_domain(url, extra_domains=extra_domains)
        if cat:
            return True, cat
    joined_tags = " ".join(str(t or "") for t in (tags or ()))
    combined = "\n".join(x for x in (query, joined_tags, str(text or "")[:1800]) if x)
    cat = classify_sensitive_topic(combined)
    if cat:
        return True, cat
    return False, ""


def scrub_context_dict(ctx: dict[str, Any] | None, *, sensitive: bool = False) -> dict[str, Any]:
    if not isinstance(ctx, dict) or not ctx:
        return {}
    out: dict[str, Any] = {}
    for raw_k, raw_v in list(ctx.items())[:12]:
        k = re.sub(r"[^a-zA-Z0-9_.-]+", "_", str(raw_k or "")).strip("_")[:32]
        if not k:
            continue
        if k.lower() in {"token", "password", "secret", "cookie", "authorization", "raw_body"}:
            continue
        if sensitive and k.lower() in {"query", "url", "title", "snippet", "email", "sender", "address"}:
            continue
        if isinstance(raw_v, bool):
            out[k] = raw_v
        elif isinstance(raw_v, (int, float)):
            out[k] = round(float(raw_v), 4) if isinstance(raw_v, float) else raw_v
        elif isinstance(raw_v, list):
            clean_list = []
            for el in raw_v[:8]:
                s = _EMAIL_RE.sub("", _URL_SECRET_RE.sub("", str(el or ""))).strip()[:48]
                if s and not (sensitive and classify_sensitive_topic(s)):
                    clean_list.append(s)
            if clean_list:
                out[k] = clean_list
        else:
            s = _EMAIL_RE.sub("", _URL_SECRET_RE.sub("", str(raw_v or ""))).strip()[:120]
            if s:
                out[k] = s
    return out
