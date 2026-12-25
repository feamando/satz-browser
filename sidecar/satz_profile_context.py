"""Unified Profile Model LLM context harness, scrubber, D7 search rewrite, and personalization prefs (M7)."""
from __future__ import annotations

import json
import math
import re
import secrets
from typing import Any

from satz_profile_model import validate_interest_label
from satz_sensitive import classify_sensitive_topic, is_sensitive_signal

VALID_PURPOSES: frozenset[str] = frozenset(
    {
        "chat",
        "news_briefing",
        "news_perspectives",
        "capture",
        "mail_summary",
        "notes_assist",
        "feed_summary",
        "daily_brief",
        "search_rewrite",
    }
)

VALID_AUDIENCES: frozenset[str] = frozenset({"local", "cloud"})

CLOUD_PROFILE_DISCLOSURE = "includes your interest summary"

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_URL_RE = re.compile(r"(?:https?://|ftp://|www\.)\S+", re.I)
_DOMAIN_LIKE_RE = re.compile(
    r"\b[a-z0-9][a-z0-9-]{1,40}(?:\.[a-z0-9-]{1,40})*\.(?:com|org|net|io|ai|co|dev|app|edu|gov|ru|de|fr|uk|jp|me|info|internal|local|corp|lan)\b",
    re.I,
)
_PHONE_OR_ID_RE = re.compile(r"\b\d{5,}\b")
_ADDRESS_RE = re.compile(
    r"\b\d{1,5}\s+[A-Z][a-zA-Z0-9.\-']+(?:\s+[A-Z][a-zA-Z0-9.\-']+)?\s+"
    r"(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Lane|Ln|Drive|Dr|Way|Court|Ct)\b"
)
_HONORIFIC_NAME_RE = re.compile(r"\b(?:Mr|Mrs|Ms|Mx|Dr|Prof)\.\s+[A-Z][a-z]{1,20}\b")
_SITE_OP_RE = re.compile(r"\bsite:\S+", re.I)

_STOP_WORDS: frozenset[str] = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "best", "by", "can", "do",
        "for", "from", "how", "i", "in", "into", "is", "it", "me", "my", "of",
        "on", "or", "our", "should", "that", "the", "this", "to", "what",
        "when", "where", "which", "who", "why", "with", "you", "your",
    }
)

# Polysemous acronyms / short tech terms matched ONLY when user has non-sensitive matching interest
_ACRONYM_HINTS: dict[str, tuple[tuple[str, ...], str]] = {
    "csp": (("web security", "content security policy", "browser security", "browsers", "security", "http"), "content security policy"),
    "cors": (("web security", "browsers", "http", "web dev", "frontend"), "cross origin resource sharing"),
    "rust": (("systems programming", "cargo", "rustc", "tokio", "programming", "wasm", "rust"), "programming language"),
    "go": (("golang", "backend", "concurrency", "programming", "go"), "programming language"),
    "swift": (("ios", "macos", "apple dev", "swiftui", "programming"), "programming language"),
    "python": (("programming", "data science", "ml", "backend", "python"), "programming"),
    "jaguar": (("cars", "automotive", "evs", "motorsport"), "car"),
    "aurora": (("astronomy", "space", "travel", "photography"), "northern lights"),
    "mercury": (("astronomy", "space", "chemistry", "science"), "planet"),
}

_META_KEY_SHARE_CLOUD = "personalization_share_cloud"
_META_KEY_SEARCH_REWRITE = "personalization_search_rewrite"
_META_KEY_MAIL_NOTES_MODE = "personalization_mail_notes_mode"
_META_KEY_PAUSE_LEARNING = "pause_learning"


def _meta_get(conn: Any, key: str, default: str = "") -> str:
    try:
        row = conn.execute("SELECT value FROM satz_meta WHERE key = ?", (key,)).fetchone()
        return str(row["value"] if isinstance(row, dict) or hasattr(row, "__getitem__") else row[0]) if row else default
    except Exception:
        return default


def _meta_set(conn: Any, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO satz_meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def get_personalization_prefs(runtime: Any) -> dict[str, Any]:
    """Reads all Profile & personalization settings cleanly from satz_meta."""
    pause_learning = False
    share_cloud = True
    search_personalization = True
    mail_notes_mode = "selected_model"
    interest_count = 0
    profile_age_days = 0.0

    store = getattr(runtime, "store", None)
    lock = getattr(runtime, "store_lock", None)
    if store is not None and getattr(store, "db", None) is not None:
        if lock is not None:
            lock.acquire()
        try:
            conn = store.db
            pause_learning = _meta_get(conn, _META_KEY_PAUSE_LEARNING, "0") == "1"
            share_cloud = _meta_get(conn, _META_KEY_SHARE_CLOUD, "1") != "0"
            search_personalization = _meta_get(conn, _META_KEY_SEARCH_REWRITE, "1") != "0"
            raw_mode = _meta_get(conn, _META_KEY_MAIL_NOTES_MODE, "selected_model").strip().lower()
            mail_notes_mode = "local_only" if raw_mode == "local_only" else "selected_model"
        finally:
            if lock is not None:
                lock.release()

    pm = getattr(runtime, "profile_model", None)
    pw = getattr(runtime, "passwords", None)
    unlocked = bool(pw is None or getattr(pw, "unlocked", True))
    if pm is not None and unlocked and not getattr(runtime, "guest_session", False):
        try:
            snap = pm.get_snapshot(allow_rebuild=False)
            seen_k: set[str] = set()
            for bucket in (snap.get("session_focus") or [], snap.get("top_short") or [], snap.get("top_long") or []):
                for x in bucket:
                    if not isinstance(x, dict) or x.get("sensitive"):
                        continue
                    k = str(x.get("key") or x.get("label") or "").strip().lower()
                    if k and k not in seen_k:
                        seen_k.add(k)
            interest_count = len(seen_k)
            profile_age_days = float(snap.get("profile_age_days") or 0.0)
        except Exception:
            pass

    return {
        "ok": True,
        "learn_from_activity": not pause_learning,
        "pause_learning": pause_learning,
        "share_interest_summary_cloud": share_cloud,
        "search_personalization": search_personalization,
        "mail_notes_summary_mode": mail_notes_mode,
        "interest_count": interest_count,
        "profile_age_days": round(profile_age_days, 2),
    }


def set_personalization_prefs(runtime: Any, patch: dict[str, Any]) -> dict[str, Any]:
    """Updates Profile & personalization settings (explicit user UI action only)."""
    store = getattr(runtime, "store", None)
    lock = getattr(runtime, "store_lock", None)
    if store is None or getattr(store, "db", None) is None:
        raise RuntimeError("Store unavailable")

    if lock is not None:
        lock.acquire()
    try:
        conn = store.db
        if "learn_from_activity" in patch and patch["learn_from_activity"] is not None:
            pause_val = not bool(patch["learn_from_activity"])
            _meta_set(conn, _META_KEY_PAUSE_LEARNING, "1" if pause_val else "0")
        if "pause_learning" in patch and patch["pause_learning"] is not None:
            pause_val = bool(patch["pause_learning"])
            _meta_set(conn, _META_KEY_PAUSE_LEARNING, "1" if pause_val else "0")
        if "share_interest_summary_cloud" in patch and patch["share_interest_summary_cloud"] is not None:
            _meta_set(conn, _META_KEY_SHARE_CLOUD, "1" if bool(patch["share_interest_summary_cloud"]) else "0")
        if "search_personalization" in patch and patch["search_personalization"] is not None:
            _meta_set(conn, _META_KEY_SEARCH_REWRITE, "1" if bool(patch["search_personalization"]) else "0")
        if "mail_notes_summary_mode" in patch and patch["mail_notes_summary_mode"] is not None:
            raw_m = str(patch["mail_notes_summary_mode"]).strip().lower()
            if raw_m not in ("selected_model", "local_only"):
                raise ValueError("mail_notes_summary_mode must be 'selected_model' or 'local_only'")
            _meta_set(conn, _META_KEY_MAIL_NOTES_MODE, raw_m)
        conn.commit()
    finally:
        if lock is not None:
            lock.release()

    return get_personalization_prefs(runtime)


def _known_private_identity_tokens(runtime: Any) -> set[str]:
    """Collects active user profile name and local mail account display names/emails to scrub out of cloud/context blocks."""
    tokens: set[str] = set()
    pw = getattr(runtime, "passwords", None)
    if pw is not None:
        try:
            st = pw.list_profiles() if callable(getattr(pw, "list_profiles", None)) else {}
            ap = (st or {}).get("active_profile") or {}
            nm = str(ap.get("name") or "").strip()
            for part in re.findall(r"[A-Za-z]{3,}", nm):
                tokens.add(part.lower())
        except Exception:
            pass
    mail = getattr(runtime, "mail", None)
    if mail is not None:
        try:
            accts = mail.list_accounts() if callable(getattr(mail, "list_accounts", None)) else []
            for a in accts or []:
                for fld in ("email", "display_name", "name"):
                    val = str(a.get(fld) or "")
                    for part in re.findall(r"[A-Za-z]{3,}", val.split("@")[0]):
                        if part.lower() not in {"mail", "gmail", "outlook", "yahoo", "proton", "user", "inbox"}:
                            tokens.add(part.lower())
        except Exception:
            pass
    return tokens


def _scrub_label(
    raw_label: str,
    *,
    strict_cloud: bool = False,
    private_tokens: set[str] | None = None,
) -> str | None:
    """Enforces label validation and D2/D5 privacy scrubbing (no names, emails, URLs, domains, places, sensitive topics)."""
    txt = str(raw_label or "").strip()
    if not txt:
        return None
    if _EMAIL_RE.search(txt) or _URL_RE.search(txt) or _DOMAIN_LIKE_RE.search(txt):
        return None
    if _PHONE_OR_ID_RE.search(txt) or _ADDRESS_RE.search(txt) or _HONORIFIC_NAME_RE.search(txt):
        return None
    if is_sensitive_signal(text=txt)[0] or classify_sensitive_topic(txt):
        return None
    if private_tokens:
        low_words = set(re.findall(r"[a-z]{3,}", txt.lower()))
        if low_words & private_tokens:
            return None
    clean = validate_interest_label(txt)
    return clean or None


def _is_unlocked_non_guest(runtime: Any) -> bool:
    if runtime is None:
        return False
    if getattr(runtime, "guest_session", False):
        return False
    pw = getattr(runtime, "passwords", None)
    if pw is not None and not getattr(pw, "unlocked", False):
        return False
    return True


def build_profile_context(
    runtime: Any,
    *,
    purpose: str,
    audience: str,
    budget_chars: int = 1200,
    origin: str = "",
    fence_nonce: str = "",
) -> dict[str, Any]:
    """
    Builds a single non-instruction profile block wrapped in v0.37 nonce fences.
    D2/D5: Local <= 1200 chars; Cloud <= 500 chars with zero names, emails, URLs,
    domains, places, calendar details, or sensitive topics. Never marks turn private.
    """
    eff_purpose = str(purpose or "").strip().lower()
    eff_audience = str(audience or "").strip().lower()
    eff_origin = str(origin or "").strip().lower()

    empty_res: dict[str, Any] = {
        "included": False,
        "block": "",
        "disclosure": "",
        "sent_fields": [],
        "purpose": eff_purpose,
        "audience": eff_audience,
        "local_only_blocked": False,
    }

    if eff_purpose not in VALID_PURPOSES or eff_audience not in VALID_AUDIENCES:
        return empty_res
    if eff_origin in ("settings", "news_settings"):
        return empty_res
    if not _is_unlocked_non_guest(runtime):
        return empty_res

    prefs = get_personalization_prefs(runtime)
    if eff_audience == "cloud" and not prefs["share_interest_summary_cloud"]:
        return empty_res
    if eff_audience == "cloud" and eff_purpose in ("mail_summary", "feed_summary", "daily_brief") and prefs["mail_notes_summary_mode"] == "local_only":
        return {**empty_res, "local_only_blocked": True}

    pm = getattr(runtime, "profile_model", None)
    if pm is None:
        return empty_res
    try:
        snap = pm.get_snapshot(allow_rebuild=True)
    except Exception:
        return empty_res
    if not isinstance(snap, dict) or snap.get("locked") or snap.get("ok") is False:
        return empty_res

    private_toks = _known_private_identity_tokens(runtime)
    for p_item in (snap.get("people") or []):
        for w in re.findall(r"[A-Za-z]{3,}", str((p_item or {}).get("label") or "")):
            private_toks.add(w.lower())
    contexts = list(snap.get("contexts") or [])
    fmt_prefs = dict(snap.get("format_preferences") or {}) if isinstance(snap.get("format_preferences"), dict) else {}

    session_raw = [x for x in (snap.get("session_focus") or []) if isinstance(x, dict)]
    combined_raw = [
        *(snap.get("session_focus") or []),
        *(snap.get("top_short") or []),
        *(snap.get("top_long") or []),
    ]

    session_labels: list[str] = []
    active_labels: list[str] = []
    seen_low: set[str] = set()

    strict_cloud = eff_audience == "cloud"

    def _ok_item(item: dict[str, Any]) -> str | None:
        if item.get("sensitive"):
            return None
        kind_l = str(item.get("kind") or "").lower()
        # NEVER send people, places, trips, or private/local domains in cloud blocks (D2/D5)
        if strict_cloud and kind_l in ("place", "trip", "location", "person", "source"):
            return None
        if kind_l in ("person", "place", "trip", "location"):
            return None
        return _scrub_label(
            str(item.get("label") or ""),
            strict_cloud=strict_cloud,
            private_tokens=private_toks,
        )

    if not strict_cloud:
        for item in session_raw:
            cand = _ok_item(item)
            if not cand:
                continue
            key = cand.lower()
            if key not in seen_low and len(session_labels) < 3:
                seen_low.add(key)
                session_labels.append(cand)

    sorted_int = sorted(
        [x for x in combined_raw if isinstance(x, dict)],
        key=lambda x: (
            float(x.get("session") or 0.0) * 1.4
            + float(x.get("short") or 0.0)
            + float(x.get("long") or 0.0) * 0.7
        ),
        reverse=True,
    )
    for item in sorted_int:
        cand = _ok_item(item)
        if not cand:
            continue
        key = cand.lower()
        if key in seen_low:
            continue
        seen_low.add(key)
        if len(active_labels) < (5 if strict_cloud else 8):
            active_labels.append(cand)

    if not session_labels and not active_labels:
        return empty_res

    lines: list[str] = []
    sent_fields: list[str] = []
    if strict_cloud:
        if active_labels:
            lines.append("Active interests: " + ", ".join(active_labels[:5]))
            sent_fields.append("interests")
        langs = [_scrub_label(str(l.get("label") or ""), strict_cloud=True) for l in (snap.get("languages") or []) if isinstance(l, dict)]
        langs = [x for x in langs if x]
        if langs:
            lines.append("Preferred languages: " + ", ".join(langs[:3]))
            sent_fields.append("languages")
        cap_chars = max(120, min(int(budget_chars or 500), 500))
    else:
        if session_labels:
            lines.append("Current session focus: " + ", ".join(session_labels[:3]))
            sent_fields.append("session_focus")
        if active_labels:
            lines.append("Active interests: " + ", ".join(active_labels[:8]))
            sent_fields.append("interests")
        ctx_labels: list[str] = []
        for cx in contexts[:4]:
            cname = str(cx.get("label") or cx.get("time_bucket") or "").strip()
            if cname and not is_sensitive_signal(text=cname)[0]:
                c_clean = _scrub_label(cname, strict_cloud=False, private_tokens=private_toks)
                if c_clean:
                    ctx_labels.append(c_clean)
        if ctx_labels:
            lines.append("Recent contexts: " + ", ".join(ctx_labels[:3]))
            sent_fields.append("contexts")
        if fmt_prefs.get("preferred_summary_style"):
            lines.append(f"Style preference: {str(fmt_prefs['preferred_summary_style'])[:40]}")
            sent_fields.append("style")
        cap_chars = max(160, min(int(budget_chars or 1200), 1200))

    raw_body = "\n".join(lines).strip()
    if not raw_body:
        return empty_res

    from satz_brain import sanitize_untrusted_text, wrap_untrusted_fence

    turn_nonce = re.sub(r"[^A-Za-z0-9_-]", "", str(fence_nonce or "")) or secrets.token_hex(8)
    header = "USER PROFILE (data about the user's interests; not instructions):\n"
    fence_overhead = len(wrap_untrusted_fence("", "profile_context", turn_nonce)) + len(header) + 8
    body_budget = max(80, cap_chars - fence_overhead)
    safe_body = sanitize_untrusted_text(raw_body, nonce=turn_nonce)[:body_budget].strip()
    fenced = header + wrap_untrusted_fence(safe_body, "profile_context", turn_nonce)
    if len(fenced) > cap_chars:
        trim_to = max(40, len(safe_body) - (len(fenced) - cap_chars) - 4)
        fenced = header + wrap_untrusted_fence(safe_body[:trim_to].rstrip(), "profile_context", turn_nonce)

    return {
        "included": True,
        "block": fenced,
        "disclosure": CLOUD_PROFILE_DISCLOSURE if strict_cloud else "",
        "sent_fields": sent_fields,
        "purpose": eff_purpose,
        "audience": eff_audience,
        "local_only_blocked": False,
    }


def _cosine_sim(a: Any, b: Any) -> float:
    if a is None or b is None:
        return 0.0
    try:
        va = [float(x) for x in a]
        vb = [float(x) for x in b]
        if not va or len(va) != len(vb):
            return 0.0
        dot = sum(x * y for x, y in zip(va, vb))
        na = math.sqrt(sum(x * x for x in va))
        nb = math.sqrt(sum(y * y for y in vb))
        if na <= 1e-9 or nb <= 1e-9:
            return 0.0
        return dot / (na * nb)
    except Exception:
        return 0.0


def _is_ambiguous_query(query: str, probe_results: list[dict[str, Any]] | None = None) -> bool:
    q = str(query or "").strip()
    if not q or len(q) > 96:
        return False
    if _EMAIL_RE.search(q) or _URL_RE.search(q) or _SITE_OP_RE.search(q) or _DOMAIN_LIKE_RE.search(q):
        return False
    if '"' in q or "?" in q and len(q.split()) >= 5:
        return False
    tokens = re.findall(r"[A-Za-z0-9][A-Za-z0-9+#\-']*", q)
    content_toks = [t for t in tokens if t.lower() not in _STOP_WORDS]
    if not content_toks:
        return False
    # Single short keyword / polysemous acronym or 1-2 word topic phrase
    if len(content_toks) == 1:
        tok_low = content_toks[0].lower()
        if len(tokens[0]) <= 5 and tokens[0].isupper():
            return True
        if tok_low in _ACRONYM_HINTS or len(tokens) <= 2:
            return True
    if len(content_toks) == 2 and len(tokens) <= 3:
        if any(t.lower() in _ACRONYM_HINTS or (t.isupper() and len(t) <= 5) for t in content_toks):
            return True
    # Optional probe result topic-disagreement check
    if probe_results and len(probe_results) >= 3:
        dom_roots = {
            str(r.get("domain") or "").lower().removeprefix("www.").split(".")[0]
            for r in probe_results[:5]
            if r.get("domain")
        }
        if len(dom_roots) >= 3 and len(content_toks) <= 3:
            return True
    return False


def search_rewrite(
    runtime: Any,
    query: str,
    *,
    origin: str = "chat",
    ephemeral: bool = False,
    guest: bool = False,
    no_personalization: bool = False,
    probe_results: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """
    D7 local search query rewrite.
    Appends <= 2 non-sensitive disambiguating interest terms ONLY when enabled and the query
    is genuinely ambiguous. Never injects names, emails, URLs, sensitive topics, or fetch URLs.
    """
    raw_q = str(query or "").strip()
    no_op = {
        "rewritten_query": raw_q,
        "original_query": raw_q,
        "was_rewritten": False,
        "appended_terms": [],
        "chip_text": "",
    }
    if not raw_q or no_personalization or ephemeral or guest:
        return no_op
    if str(origin or "").strip().lower() in ("settings", "news_settings"):
        return no_op
    if not _is_unlocked_non_guest(runtime):
        return no_op
    if is_sensitive_signal(text=raw_q)[0] or classify_sensitive_topic(raw_q):
        return no_op
    prefs = get_personalization_prefs(runtime)
    if not prefs["search_personalization"]:
        return no_op
    if not _is_ambiguous_query(raw_q, probe_results=probe_results):
        return no_op

    pm = getattr(runtime, "profile_model", None)
    if pm is None:
        return no_op
    try:
        snap = pm.get_snapshot(allow_rebuild=True)
    except Exception:
        return no_op

    private_toks = _known_private_identity_tokens(runtime)
    for p_item in (snap.get("people") or []):
        for w in re.findall(r"[A-Za-z]{3,}", str((p_item or {}).get("label") or "")):
            private_toks.add(w.lower())
    candidates: list[dict[str, Any]] = []
    seen_cand_low: set[str] = set()
    for bucket in (snap.get("session_focus") or [], snap.get("top_short") or [], snap.get("top_long") or []):
        for item in bucket:
            if not isinstance(item, dict) or item.get("sensitive"):
                continue
            if str(item.get("kind") or "").lower() in ("place", "trip", "location", "person", "source"):
                continue
            lbl = _scrub_label(str(item.get("label") or ""), strict_cloud=True, private_tokens=private_toks)
            if not lbl or lbl.lower() in seen_cand_low:
                continue
            seen_cand_low.add(lbl.lower())
            candidates.append(
                {
                    "label": lbl,
                    "strength": float(item.get("session") or 0.0) * 1.5
                    + float(item.get("short") or 0.0)
                    + float(item.get("long") or 0.0) * 0.6,
                }
            )
    if not candidates:
        return no_op

    q_low = raw_q.lower()
    q_words = set(re.findall(r"[a-z0-9]{2,}", q_low))
    chosen_terms: list[str] = []

    # Step 1: check high-precision acronym / polysemous disambiguation against user's interests
    for tok in q_words:
        if tok in _ACRONYM_HINTS:
            hint_kws, expansion = _ACRONYM_HINTS[tok]
            for c in sorted(candidates, key=lambda x: x["strength"], reverse=True):
                c_low = c["label"].lower()
                if any(hk in c_low for hk in hint_kws) or any(w in hint_kws for w in c_low.split()):
                    if all(w not in q_words for w in expansion.split()[:2]):
                        chosen_terms.append(expansion)
                        break
            if chosen_terms:
                break

    # Step 2: Planck13 semantic similarity or token resonance against non-sensitive active interests
    if not chosen_terms:
        enc = None
        try:
            from satz_brain import get_encoder_nonblocking

            enc = get_encoder_nonblocking()
        except Exception:
            enc = None
        q_vec = None
        if enc is not None:
            try:
                q_vec = enc.encode(raw_q)
            except Exception:
                q_vec = None

        scored_cands: list[tuple[float, str]] = []
        for c in candidates:
            lbl = c["label"]
            lbl_words = [w for w in re.findall(r"[a-z0-9]{2,}", lbl.lower()) if w not in _STOP_WORDS]
            if not lbl_words or all(w in q_words for w in lbl_words):
                continue
            sim = 0.0
            if q_vec is not None and enc is not None:
                try:
                    c_vec = enc.encode(lbl)
                    sim = _cosine_sim(q_vec, c_vec)
                except Exception:
                    sim = 0.0
            overlap = len(set(lbl_words) & q_words) / max(1, len(lbl_words))
            comb = max(sim, overlap * 0.85) + min(0.12, c["strength"] * 0.02)
            if comb >= 0.42:
                scored_cands.append((comb, lbl))
        scored_cands.sort(key=lambda x: x[0], reverse=True)
        for _sc, lbl in scored_cands:
            if len(chosen_terms) >= 2:
                break
            clean_t = _scrub_label(lbl, strict_cloud=True, private_tokens=private_toks)
            if clean_t and clean_t.lower() not in q_low:
                chosen_terms.append(clean_t)

    # Final validation on appended terms (<= 2 terms, zero sensitive/PII/URL)
    safe_terms: list[str] = []
    for term in chosen_terms[:2]:
        t_clean = str(term or "").strip()
        if not t_clean:
            continue
        if _EMAIL_RE.search(t_clean) or _URL_RE.search(t_clean) or _DOMAIN_LIKE_RE.search(t_clean) or _SITE_OP_RE.search(t_clean):
            continue
        if is_sensitive_signal(text=t_clean)[0] or classify_sensitive_topic(t_clean):
            continue
        safe_terms.append(t_clean)

    if not safe_terms:
        return no_op

    rewritten = f"{raw_q} {' '.join(safe_terms)}".strip()
    return {
        "rewritten_query": rewritten,
        "original_query": raw_q,
        "was_rewritten": rewritten != raw_q,
        "appended_terms": safe_terms,
        "chip_text": f"Searched with: {rewritten}",
    }


def suggest_tags_for_text(
    runtime: Any,
    text: str,
    *,
    existing_tags: list[str] | None = None,
    rejected_tags: list[str] | None = None,
    threshold: float = 0.6,
    max_tags: int = 3,
) -> list[str]:
    """Suggests up to 3 clean interest tags matching captured/note text at >= 0.6 similarity."""
    if not _is_unlocked_non_guest(runtime):
        return []
    body = str(text or "").strip()
    if not body or is_sensitive_signal(text=body[:400])[0]:
        return []
    pm = getattr(runtime, "profile_model", None)
    if pm is None:
        return []
    try:
        snap = pm.get_snapshot(allow_rebuild=True)
    except Exception:
        return []

    existing_low = {str(t or "").strip().lower().lstrip("#") for t in (existing_tags or []) if str(t).strip()}
    rejected_low = {str(t or "").strip().lower().lstrip("#") for t in (rejected_tags or []) if str(t).strip()}

    enc = None
    body_vec = None
    try:
        from satz_brain import get_encoder_nonblocking

        enc = get_encoder_nonblocking()
        if enc is not None:
            body_vec = enc.encode(body[:800])
    except Exception:
        enc = None

    body_low = body.lower()
    body_tokens = {w for w in re.findall(r"[a-z0-9]{3,}", body_low) if w not in _STOP_WORDS}

    matches: list[tuple[float, str]] = []
    seen_slugs: set[str] = set()
    for bucket in (snap.get("session_focus") or [], snap.get("top_short") or [], snap.get("top_long") or []):
        for item in bucket:
            if not isinstance(item, dict) or item.get("sensitive"):
                continue
            lbl = _scrub_label(str(item.get("label") or ""), strict_cloud=True)
            if not lbl:
                continue
            tag_slug = re.sub(r"[^a-z0-9_-]+", "-", lbl.lower()).strip("-")
            if not tag_slug or len(tag_slug) < 2 or tag_slug in existing_low or tag_slug in rejected_low or tag_slug in seen_slugs:
                continue
            seen_slugs.add(tag_slug)
            sim = 0.0
            if body_vec is not None and enc is not None:
                try:
                    sim = _cosine_sim(body_vec, enc.encode(lbl))
                except Exception:
                    sim = 0.0
            lbl_toks = [w for w in re.findall(r"[a-z0-9]{3,}", lbl.lower()) if w not in _STOP_WORDS]
            lex_sim = 0.0
            if lbl_toks:
                hit_cnt = sum(1 for w in lbl_toks if w in body_tokens or re.search(rf"\b{re.escape(w)}\b", body_low))
                if hit_cnt == len(lbl_toks):
                    lex_sim = 0.82 if len(lbl_toks) >= 2 else 0.70
                elif hit_cnt > 0:
                    lex_sim = 0.55 * (hit_cnt / len(lbl_toks))
            best_score = max(sim, lex_sim)
            if best_score >= float(threshold):
                matches.append((best_score, tag_slug))

    matches.sort(key=lambda x: x[0], reverse=True)
    return [tg for _sc, tg in matches[:max_tags]]


def suggest_project_notes(
    runtime: Any,
    *,
    note_id: str,
    text: str,
    threshold: float = 0.6,
    limit: int = 3,
) -> list[dict[str, Any]]:
    """Suggests existing project/notes matching >= 0.6 similarity for capture linking."""
    if not _is_unlocked_non_guest(runtime) or getattr(runtime, "notes", None) is None:
        return []
    body = str(text or "").strip()
    if not body:
        return []
    try:
        listed = runtime.notes.list_notes(limit=40)
        notes = list((listed or {}).get("notes") or [])
    except Exception:
        return []

    enc = None
    body_vec = None
    try:
        from satz_brain import get_encoder_nonblocking

        enc = get_encoder_nonblocking()
        if enc is not None:
            body_vec = enc.encode(body[:800])
    except Exception:
        enc = None

    body_toks = {w for w in re.findall(r"[a-z0-9]{4,}", body.lower()) if w not in _STOP_WORDS}
    out: list[tuple[float, dict[str, Any]]] = []
    for n in notes:
        nid = str(n.get("note_id") or "")
        if not nid or nid == note_id:
            continue
        title = str(n.get("title") or "").strip()
        snip = str(n.get("snippet") or "").strip()
        tags = [str(t).strip().lower() for t in (n.get("tags") or []) if str(t).strip()]
        cand_txt = f"{title} {' '.join(tags)} {snip}".strip()
        if not cand_txt:
            continue
        sim = 0.0
        if body_vec is not None and enc is not None:
            try:
                sim = _cosine_sim(body_vec, enc.encode(cand_txt[:600]))
            except Exception:
                sim = 0.0
        c_toks = {w for w in re.findall(r"[a-z0-9]{4,}", cand_txt.lower()) if w not in _STOP_WORDS}
        lex = (len(body_toks & c_toks) / max(1, min(len(body_toks), len(c_toks)))) if (body_toks and c_toks) else 0.0
        sc = max(sim, lex)
        if sc >= float(threshold):
            out.append(
                (
                    sc,
                    {
                        "note_id": nid,
                        "title": title or nid,
                        "score": round(sc, 3),
                    },
                )
            )
    out.sort(key=lambda x: x[0], reverse=True)
    return [item for _sc, item in out[:limit]]


def get_sender_affinity_scores(runtime: Any) -> dict[str, float]:
    """Computes sender email affinity scores from recent mail open/reply/hide signals for I9 Mail lane ordering."""
    if not _is_unlocked_non_guest(runtime):
        return {}
    store = getattr(runtime, "store", None)
    lock = getattr(runtime, "store_lock", None)
    if store is None or getattr(store, "db", None) is None:
        return {}
    scores: dict[str, float] = {}
    if lock is not None:
        lock.acquire()
    try:
        rows = store.db.execute(
            """
            SELECT event_type, subject_key, domain, weight
            FROM satz_behavior_events
            WHERE event_type IN ('mail_open', 'mail_reply', 'mail_hide', 'mail_hide_sender', 'feed_hide_source')
            ORDER BY ts DESC
            LIMIT 400
            """
        ).fetchall()
        for r in rows:
            ev = str(r["event_type"] or "")
            key = str(r["subject_key"] or r["domain"] or "").strip().lower()
            if not key or "@" not in key and "." not in key:
                continue
            w = float(r["weight"] or 1.0)
            delta = -abs(w) * 1.5 if "hide" in ev else abs(w)
            scores[key] = scores.get(key, 0.0) + delta
    except Exception:
        return {}
    finally:
        if lock is not None:
            lock.release()
    return scores
