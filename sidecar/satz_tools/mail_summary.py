"""
M4 Mail Summary pipeline:
- Candidate window selection (default 7 days, overridable by query)
- Promotion and bulk-sender exclusion (label == 'promotion', List-Unsubscribe, Precedence: bulk/list/junk)
- Action-cue gate for automated notices
- Thread grouping by thread_id
- Bounded topic step using the configured mail chat model (no separate cloud path)
- Mandatory deterministic grounding validator (uncited sentences and ungrounded topics dropped)
"""
from __future__ import annotations

import json
import math
import re
import time
from datetime import datetime, timezone
from typing import Any

DEFAULT_SUMMARY_WINDOW_DAYS = 7
MAX_TOPICS = 6
MAX_BODY_CANDIDATES = 10
MAX_CANDIDATE_PROMPT_CHARS = 900

_PROMOTION_REQUEST_RE = re.compile(
    r"\b(?:promos?|promotions?|newsletters?|deals|discounts?|offers?|marketing|coupons?|sales?)\b",
    re.IGNORECASE,
)

_WINDOW_DAYS_RE = re.compile(
    r"\b(?:last|past|over\s+the\s+(?:last|past)|in\s+the\s+(?:last|past)|within)\s+(\d+|two|three|four|five|six|seven|ten|fourteen|thirty)\s+(days?|weeks?|months?)\b",
    re.IGNORECASE,
)

_WORD_NUMBERS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "ten": 10,
    "fourteen": 14,
    "thirty": 30,
}

_WEEKDAY_MAP = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}

_SINCE_WEEKDAY_RE = re.compile(
    r"\bsince\s+(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
    re.IGNORECASE,
)

_NOREPLY_SENDER_RE = re.compile(
    r"(?:no[-_.]?reply|do[-_.]?not[-_.]?reply|notifications?|mailer[-_.]?daemon|automated|auto[-_.]?confirm|postmaster)",
    re.IGNORECASE,
)

_BULK_PRECEDENCE_RE = re.compile(r"\bprecedence\s*:\s*(?:bulk|list|junk)\b", re.IGNORECASE)

_ACTION_CUES: list[tuple[str, re.Pattern[str]]] = [
    (
        "Payment",
        re.compile(
            r"\b(?:payment\s+(?:failed|declined|due|overdue|issue|required|pending)|"
            r"card\s+declined|billing\s+(?:failed|issue|error)|past\s+due|"
            r"unpaid\s+invoice|invoice\s+(?:overdue|due)|renewal\s+failed)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "Delivery",
        re.compile(
            r"\b(?:delivery\s+(?:failed|attempt(?:ed)?|exception|delayed|issue|problem)|"
            r"unable\s+to\s+deliver|failed\s+to\s+deliver|customs\s+(?:hold|clearance|fee)|"
            r"ready\s+for\s+pickup|pick\s*up\s+(?:before|by)|returned\s+to\s+sender|"
            r"address\s+(?:issue|incomplete))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "Deadline",
        re.compile(
            r"\b(?:due\s+(?:by|on|before|today|tomorrow)|respond\s+by|reply\s+by|"
            r"about\s+to\s+expire|expires?\s+(?:in|on|today|tomorrow|soon)|"
            r"expiring\s+(?:soon|today|in\s+\d+)|"
            r"deadline|last\s+day\s+to|rsvp\s+by|before\s+\w+\s+\d{1,2})\b",
            re.IGNORECASE,
        ),
    ),
    (
        "Approval",
        re.compile(
            r"\b(?:approval\s+(?:needed|required|requested|pending)|please\s+approve|"
            r"waiting\s+for\s+(?:your\s+)?approval|signature\s+required|"
            r"requires?\s+(?:your\s+)?(?:signature|confirmation|review)|sign\s+(?:and\s+return|here))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "Change",
        re.compile(
            r"\b(?:rescheduled|has\s+been\s+(?:cancelled|canceled|moved|changed|updated)|"
            r"gate\s+change|schedule\s+change|flight\s+(?:delayed|cancelled|canceled)|"
            r"appointment\s+(?:changed|cancelled|canceled|moved)|"
            r"policy\s+update|terms\s+change)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "Question",
        re.compile(
            r"\b(?:can\s+you|could\s+you|would\s+you|are\s+you\s+(?:able|available|free)|"
            r"please\s+(?:confirm|verify|let\s+me\s+know|send|reply|respond)|"
            r"did\s+you\s+(?:just|recently)\s+sign\s+in|"
            r"let\s+us\s+know|action\s+required|verify\s+your\s+(?:account|identity|email))\b",
            re.IGNORECASE,
        ),
    ),
]


def parse_summary_window_days(query: str, now_ts: float | None = None, default_days: int = DEFAULT_SUMMARY_WINDOW_DAYS) -> int:
    """Parse an explicit lookback window in days from a summary prompt, defaulting to 7."""
    raw = str(query or "").strip()
    if not raw:
        return default_days
    low = raw.lower()

    m_num = _WINDOW_DAYS_RE.search(low)
    if m_num:
        qty_raw = m_num.group(1).lower()
        unit = m_num.group(2).lower()
        qty = _WORD_NUMBERS.get(qty_raw)
        if qty is None:
            try:
                qty = int(qty_raw)
            except Exception:
                qty = default_days
        if unit.startswith("week"):
            days = qty * 7
        elif unit.startswith("month"):
            days = qty * 30
        else:
            days = qty
        return max(1, min(365, days))

    if re.search(r"\b(?:this\s+week|past\s+week|last\s+week)\b", low):
        return 7
    if re.search(r"\b(?:this\s+month|past\s+month|last\s+month)\b", low):
        return 30
    if re.search(r"\btoday\b", low):
        return 1
    if re.search(r"\byesterday\b", low):
        return 2

    m_wd = _SINCE_WEEKDAY_RE.search(low)
    if m_wd:
        target_wd = _WEEKDAY_MAP[m_wd.group(1).lower()]
        ref = datetime.fromtimestamp(now_ts if now_ts is not None else time.time(), tz=timezone.utc)
        delta = (ref.weekday() - target_wd) % 7
        return max(1, min(365, delta + 1))

    return default_days


def is_mail_summary_query(query: str, is_triage_query: bool = False) -> bool:
    """Return True when the user asks for an inbox/mail summary or triage digest rather than a specific search."""
    low = str(query or "").strip().lower()
    if not low:
        return bool(is_triage_query)
    if re.search(r"\[\d+\]", low):
        return False
    if re.search(
        r"\b(?:this|that|the(?:\s+[a-z0-9_-]+){0,3})\s+(?:email|mail|message|thread)\b",
        low,
    ):
        return False
    if is_triage_query:
        return True
    return bool(
        re.search(
            r"\b(?:summari[sz]e|summary|overview|digest|brief(?:ing)?|catch\s+(?:me\s+)?up|"
            r"triage|what(?:'s|\s+is|\s+do\s+i\s+need|\s+needs)\s+(?:in\s+my\s+inbox|action|attention|reply|dealing\s+with|important|urgent)|"
            r"anything\s+(?:urgent|important|i\s+missed)|missed\s+in\s+(?:my\s+)?(?:mail|email|inbox)|"
            r"inbox\s+(?:check|status|report|rundown))\b",
            low,
        )
    )


def detect_action_cue(subject: str, text: str, needs_reply: int = 0, due_date: str | None = None, ask: str = "") -> str | None:
    """Return a short cue label if the email carries an actionable signal, or None."""
    if needs_reply:
        return "Needs reply"
    if due_date and str(due_date).strip():
        return "Deadline"
    if ask and str(ask).strip():
        return "Action needed"
    haystack = f"{subject or ''}\n{text or ''}"
    for cue_label, pattern in _ACTION_CUES:
        if pattern.search(haystack):
            return cue_label
    return None


def classify_candidate_message(
    row: dict[str, Any],
    *,
    include_promotions: bool = False,
) -> tuple[str, str]:
    """
    Classify a window message into ('candidate' | 'hidden_promotion' | 'dropped', reason).
    Binding D3: promotions (label == 'promotion' or List-Unsubscribe / Precedence: bulk|list|junk)
    are excluded from candidate bodies and placed in hidden_promotions unless explicitly requested.
    """
    label = str(row.get("label") or "email").strip().lower()
    list_unsub = str(row.get("list_unsubscribe") or "").strip()
    list_unsub_post = str(row.get("list_unsubscribe_post") or "").strip()
    precedence = str(row.get("precedence") or "").strip()

    is_bulk = bool(
        list_unsub
        or list_unsub_post
        or (precedence and precedence.lower() in ("bulk", "list", "junk"))
        or (list_unsub and _BULK_PRECEDENCE_RE.search(list_unsub))
    )

    if not include_promotions:
        if label == "promotion":
            return ("hidden_promotion", "promotion_label")
        if is_bulk:
            return ("hidden_promotion", "bulk_sender")
        # v0.47: classifier said `email` but deterministic features say marketing (sender + wording)
        from satz_tools.mail_importance import is_promo_like

        if is_promo_like(row):
            return ("hidden_promotion", "promo_features")

    subj = str(row.get("subject") or "")
    from_addr = str(row.get("from_addr") or "").strip().lower()
    body = str(row.get("new_text") or row.get("body_text") or row.get("snippet") or "")
    needs_reply = int(row.get("needs_reply") or 0)
    due_date = str(row.get("due_date") or "").strip() or None
    ask = str(row.get("ask") or "").strip()

    is_noreply = bool(_NOREPLY_SENDER_RE.search(from_addr))
    is_automated = label == "information" or is_noreply
    eff_needs_reply = 0 if is_noreply else needs_reply
    cue = detect_action_cue(subj, body, needs_reply=eff_needs_reply, due_date=due_date, ask=ask)

    if is_automated and not cue:
        return ("dropped", "automated_no_action_cue")

    if cue:
        return ("candidate", cue)
    if label == "ping":
        return ("candidate", "Ping")
    return ("candidate", "Recent message")


def _clean_no_dashes(text: str) -> str:
    """Replace em/en dashes with ASCII hyphens in generated UI text."""
    return str(text or "").replace("\u2014", "-").replace("\u2013", "-").strip()


def _truncate_words(text: str, max_words: int = 10) -> str:
    words = _clean_no_dashes(text).split()
    if len(words) <= max_words:
        return " ".join(words)
    return " ".join(words[:max_words])


def validate_mail_summary(
    raw_topics: list[dict[str, Any]],
    valid_candidate_ids: set[str],
    *,
    excluded_ids: set[str] | None = None,
    max_topics: int = MAX_TOPICS,
) -> list[dict[str, Any]]:
    """
    Mandatory deterministic grounding validator (no bypass).
    - Every sentence must reference >= 1 ID inside valid_candidate_ids (and outside excluded_ids).
    - Sentences with 0 valid candidate IDs are dropped.
    - Topics left with 0 valid sentences are dropped.
    - Topic count capped at max_topics (6); titles capped at 10 words.
    """
    blocked = set(excluded_ids or ())
    allowed = {str(mid).strip() for mid in valid_candidate_ids if str(mid).strip()} - blocked
    validated: list[dict[str, Any]] = []

    for raw_t in raw_topics or []:
        if not isinstance(raw_t, dict):
            continue
        title = _truncate_words(str(raw_t.get("title") or ""), 10)
        if not title:
            continue
        cue = _clean_no_dashes(str(raw_t.get("cue") or "Info"))[:32] or "Info"

        topic_raw_ids = [
            str(x).strip()
            for x in (raw_t.get("message_ids") or [])
            if str(x).strip()
        ]

        raw_sentences = raw_t.get("sentences")
        clean_sentences: list[dict[str, Any]] = []

        if isinstance(raw_sentences, list):
            for s in raw_sentences:
                if isinstance(s, str):
                    s_text = _clean_no_dashes(s)
                    s_ids = [mid for mid in re.findall(r"\[([A-Za-z0-9_.:-]+)\]", s_text) if mid in allowed]
                    if not s_ids and len(topic_raw_ids) == 1 and topic_raw_ids[0] in allowed:
                        # Single-topic ID only accepted if explicitly attached as structured citation below;
                        # plain string sentences without inline/explicit citations remain ungrounded!
                        s_ids = []
                elif isinstance(s, dict):
                    s_text = _clean_no_dashes(str(s.get("text") or ""))
                    inline_ids = re.findall(r"\[([A-Za-z0-9_.:-]+)\]", s_text)
                    explicit_ids = [
                        str(x).strip()
                        for x in (s.get("message_ids") or [])
                        if str(x).strip()
                    ]
                    dedup_ids: list[str] = []
                    for mid in [*explicit_ids, *inline_ids]:
                        if mid in allowed and mid not in dedup_ids:
                            dedup_ids.append(mid)
                    s_ids = dedup_ids
                else:
                    continue

                if not s_text or not s_ids:
                    # Mandatory rule: drop any sentence without a valid candidate email citation
                    continue

                # Strip raw inline `[id]` tokens so prose stays clean for display chips
                display_text = re.sub(r"\s*\[[A-Za-z0-9_.:-]+\]", "", s_text).strip()
                if not display_text:
                    continue
                clean_sentences.append(
                    {
                        "text": display_text,
                        "message_ids": s_ids,
                    }
                )
                if len(clean_sentences) >= 2:
                    break

        if not clean_sentences:
            # Drop topics that have no grounded sentences
            continue

        used_ids: list[str] = []
        for s in clean_sentences:
            for mid in s["message_ids"]:
                if mid not in used_ids:
                    used_ids.append(mid)

        validated.append(
            {
                "topic_id": f"topic-{len(validated) + 1}",
                "title": title,
                "cue": cue,
                "sentences": clean_sentences,
                "message_ids": used_ids,
            }
        )
        if len(validated) >= max_topics:
            break

    return validated


def _format_window_date_range(now_ts: float, window_days: int) -> str:
    start_dt = datetime.fromtimestamp(now_ts - window_days * 86400, tz=timezone.utc)
    end_dt = datetime.fromtimestamp(now_ts, tz=timezone.utc)
    if start_dt.month == end_dt.month and start_dt.year == end_dt.year:
        return f"{start_dt.strftime('%b %d')} to {end_dt.strftime('%d')}"
    return f"{start_dt.strftime('%b %d')} to {end_dt.strftime('%b %d')}"


def _format_explicit_range(since_ts: float, until_ts: float) -> str:
    s_dt = datetime.fromtimestamp(since_ts)
    e_dt = datetime.fromtimestamp(until_ts)
    if s_dt.date() == e_dt.date():
        return s_dt.strftime("%b %d")
    if s_dt.month == e_dt.month and s_dt.year == e_dt.year:
        return f"{s_dt.strftime('%b %d')} to {e_dt.strftime('%d')}"
    return f"{s_dt.strftime('%b %d')} to {e_dt.strftime('%b %d')}"


def _candidate_priority_score(item: dict[str, Any]) -> tuple[int, int, int, int, int, float]:
    cue = str(item.get("reason") or "")
    from_addr = str(item.get("from_addr") or "").strip().lower()
    lbl = str(item.get("label") or "email").strip().lower()
    is_human = 1 if (lbl != "ping" and not _NOREPLY_SENDER_RE.search(from_addr)) else 0
    critical_cue = 1 if cue in ("Payment", "Delivery", "Deadline", "Approval") else 0
    strong_cue = 1 if cue in ("Payment", "Delivery", "Deadline", "Approval", "Change", "Question", "Needs reply") else 0
    human_reply = 1 if (is_human and (int(item.get("needs_reply") or 0) == 1 or cue == "Needs reply")) else 0
    unseen = 1 if int(item.get("seen") or 1) == 0 else 0
    dt = float(item.get("date") or 0.0)
    return (human_reply, 1 if (is_human and strong_cue) else 0, critical_cue, strong_cue, is_human, dt + (60.0 if unseen else 0.0))


def _heuristic_topics_from_threads(threads: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deterministic fallback topic synthesis when mail chat uses a non-generative reader model or offline test."""
    out: list[dict[str, Any]] = []
    for th in threads[:MAX_TOPICS]:
        rep = th["representative"]
        rep_id = str(rep["message_id"])
        sender = str(rep.get("from_name") or rep.get("from_addr") or "Sender")
        subj = _clean_no_dashes(str(rep.get("subject") or "(no subject)"))
        cue = str(rep.get("reason") or "Info")
        ask = _clean_no_dashes(str(rep.get("ask") or ""))
        snip = _clean_no_dashes(str(rep.get("snippet") or rep.get("body_text") or ""))
        snip_short = (snip[:140] + "...") if len(snip) > 140 else snip

        title = _truncate_words(subj or f"{sender} update", 10)
        count_in_thread = len(th["message_ids"])
        thread_note = f" ({count_in_thread} emails in thread)" if count_in_thread > 1 else ""
        if ask:
            sent_text = f"{sender} sent '{subj}'{thread_note}: {ask}."
        elif snip_short:
            sent_text = f"{sender} wrote about '{subj}'{thread_note}: {snip_short}"
        else:
            sent_text = f"{sender} sent '{subj}'{thread_note}."

        out.append(
            {
                "title": title,
                "cue": cue,
                "message_ids": [rep_id],
                "sentences": [
                    {
                        "text": _clean_no_dashes(sent_text),
                        "message_ids": [rep_id],
                    }
                ],
            }
        )
    return out


def _extract_json_block(raw_text: str) -> dict[str, Any] | None:
    txt = str(raw_text or "").strip()
    if not txt:
        return None
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", txt, re.DOTALL | re.IGNORECASE)
    if fenced:
        txt = fenced.group(1)
    else:
        brace_start = txt.find("{")
        brace_end = txt.rfind("}")
        if brace_start >= 0 and brace_end > brace_start:
            txt = txt[brace_start : brace_end + 1]
    try:
        parsed = json.loads(txt)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def _run_bounded_topic_llm(
    runtime: Any,
    model_id: str,
    window_days: int,
    threads: list[dict[str, Any]],
    coverage_line: str = "",
) -> list[dict[str, Any]] | None:
    if runtime is None or not threads:
        return None
    # Bound prompt: subjects + snippets for candidates, full bodies only for top 10
    top_body_ids = {
        str(th["representative"]["message_id"])
        for th in threads[:MAX_BODY_CANDIDATES]
    }
    prompt_items: list[dict[str, Any]] = []
    for th in threads[:24]:
        rep = th["representative"]
        mid = str(rep["message_id"])
        entry: dict[str, Any] = {
            "message_id": mid,
            "thread_count": len(th["message_ids"]),
            "from": str(rep.get("from_name") or rep.get("from_addr") or ""),
            "from_addr": str(rep.get("from_addr") or ""),
            "subject": str(rep.get("subject") or ""),
            "cue": str(rep.get("reason") or ""),
            "snippet": str(rep.get("snippet") or "")[:200],
        }
        if rep.get("due_date"):
            entry["due_date"] = str(rep["due_date"])
        if mid in top_body_ids:
            body_txt = str(rep.get("body_text") or rep.get("snippet") or "")[:MAX_CANDIDATE_PROMPT_CHARS]
            entry["body"] = body_txt
        prompt_items.append(entry)

    system_prompt = (
        "You summarize an email inbox window strictly from the provided candidate emails.\n"
        "Return ONLY valid JSON with key 'topics' (at most 6 items).\n"
        "Each topic object must have:\n"
        "- 'title': concise title, at most 10 words, plain punctuation (no em or en dashes)\n"
        "- 'cue': short label such as Payment, Delivery, Deadline, Approval, Change, Question, Needs reply, or Info\n"
        "- 'sentences': list of 1 to 2 objects, each with 'text' and 'message_ids' (non-empty list of exact message_id strings from the input)\n"
        "Never invent facts, senders, dates, or message_ids not present in the input."
    )
    profile_prefix = ""
    try:
        from satz_profile_context import build_profile_context

        is_cloud_mail = ":" in str(model_id or "")
        p_mail = build_profile_context(
            runtime,
            purpose="mail_summary",
            audience="cloud" if is_cloud_mail else "local",
            budget_chars=450,
            origin="mail",
        )
        if p_mail.get("local_only_blocked"):
            return None
        if p_mail.get("included") and p_mail.get("block"):
            profile_prefix = f"{p_mail['block']}\n\n"
    except Exception:
        profile_prefix = ""

    user_prompt = (
        f"{profile_prefix}"
        + (f"Coverage: {coverage_line.strip().lstrip('[').rstrip(']')}\n" if coverage_line else "")
        + f"Summarize actionable topics from the last {window_days} days across these {len(prompt_items)} threads:\n"
        f"{json.dumps(prompt_items, ensure_ascii=False)}"
    )

    try:
        raw_out = runtime._complete_role_prompt(
            model_id,
            system_prompt,
            user_prompt,
            temperature=0.1,
            max_tokens=720,
            thinking_budget=0,
        )
    except Exception:
        return None

    parsed = _extract_json_block(raw_out)
    if not parsed or not isinstance(parsed.get("topics"), list):
        return None
    return list(parsed["topics"])


def build_mail_summary(
    mail_store: Any,
    *,
    query: str = "",
    window_days: int | None = None,
    runtime: Any = None,
    model_id: str = "",
    now_ts: float | None = None,
    time_window: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Build the full grounded `mail_summary` payload + drop diagnostics for M4.
    v0.47: `time_window` (`{since_ts, until_ts, label, phrase}` from `analyze_search_query`) overrides the
    rolling day window so "today" / "yesterday" / "last 24 hours" select exactly that range in SQL.
    Strictly excludes promotions & bulk senders (unless explicitly requested),
    gates automated notices by action cues, groups threads by `thread_id`,
    runs bounded topic synthesis on the same configured mail model, and applies
    the mandatory grounding validator.
    """
    now = float(now_ts if now_ts is not None else time.time())
    eff_days = int(window_days) if window_days is not None else parse_summary_window_days(query, now_ts=now)
    eff_days = max(1, min(365, eff_days))
    since_ts = now - eff_days * 86400.0
    until_ts = now + 300.0
    if isinstance(time_window, dict) and time_window.get("since_ts") is not None:
        since_ts = float(time_window["since_ts"])
        until_ts = float(time_window.get("until_ts") or now) + 1.0
        eff_days = max(1, min(365, int(math.ceil(max(0.0, until_ts - since_ts) / 86400.0)) or 1))
    include_promos = bool(_PROMOTION_REQUEST_RE.search(str(query or "")))

    raw_rows: list[dict[str, Any]] = []
    settings_remote_senders: set[str] = set()
    if mail_store is not None:
        with mail_store.db_lock:
            conn = mail_store._ensure_connection()
            try:
                settings_remote_senders = {
                    s.strip().lower()
                    for s in (mail_store.get_mail_settings().get("remote_images_senders") or [])
                    if str(s).strip()
                }
            except Exception:
                settings_remote_senders = set()

            fetched = conn.execute(
                """
                SELECT
                    m.id, m.account_id, m.thread_id, m.from_addr, m.from_name,
                    m.subject, m.date, m.snippet, m.body_text, m.has_html, m.has_attachments,
                    m.list_unsubscribe, m.list_unsubscribe_post, m.seen, m.answered, m.flagged,
                    COALESCE(l.label, 'email') AS label,
                    COALESCE(a.needs_reply, 0) AS needs_reply,
                    COALESCE(a.due_date, '') AS due_date,
                    COALESCE(a.ask, '') AS ask,
                    COALESCE(pn.text, '') AS new_text,
                    COALESCE(pq.text, '') AS quote_text
                FROM messages m
                LEFT JOIN labels l ON l.message_id = m.id
                LEFT JOIN actions a ON a.message_id = m.id
                LEFT JOIN parts pn ON pn.message_id = m.id AND pn.kind = 'new'
                LEFT JOIN parts pq ON pq.message_id = m.id AND pq.kind = 'quote'
                WHERE m.hidden = 0 AND m.date >= ? AND m.date <= ?
                ORDER BY m.date DESC
                """,
                (since_ts, until_ts),
            ).fetchall()
            raw_rows = [dict(r) for r in fetched]

    candidate_items: list[dict[str, Any]] = []
    hidden_promotions: list[dict[str, Any]] = []
    dropped_items: list[dict[str, Any]] = []
    excluded_ids: set[str] = set()

    for r in raw_rows:
        mid = str(r.get("id") or "")
        kind, reason = classify_candidate_message(r, include_promotions=include_promos)
        if kind == "hidden_promotion":
            excluded_ids.add(mid)
            sender_disp = str(r.get("from_name") or r.get("from_addr") or "Sender")
            hidden_promotions.append(
                {
                    "message_id": mid,
                    "subject": _clean_no_dashes(str(r.get("subject") or "(no subject)")),
                    "sender": sender_disp,
                    "reason": reason,
                }
            )
            continue
        if kind == "dropped":
            excluded_ids.add(mid)
            dropped_items.append(
                {
                    "message_id": mid,
                    "subject": _clean_no_dashes(str(r.get("subject") or "(no subject)")),
                    "from_addr": str(r.get("from_addr") or ""),
                    "reason": reason,
                }
            )
            continue

        from_addr_low = str(r.get("from_addr") or "").strip().lower()
        body_clean = str(r.get("new_text") or r.get("body_text") or r.get("snippet") or "")
        atts: list[dict[str, Any]] = []
        if int(r.get("has_attachments") or 0) == 1 and mail_store is not None:
            try:
                with mail_store.db_lock:
                    att_rows = mail_store._ensure_connection().execute(
                        "SELECT filename, mime, size, part_id FROM attachments WHERE message_id = ? ORDER BY part_id ASC",
                        (mid,),
                    ).fetchall()
                    atts = [dict(ar) for ar in att_rows]
            except Exception:
                atts = []

        candidate_items.append(
            {
                "message_id": mid,
                "source_id": f"mail:{mid}",
                "thread_id": str(r.get("thread_id") or mid),
                "account_id": str(r.get("account_id") or ""),
                "subject": str(r.get("subject") or "(no subject)"),
                "from_name": str(r.get("from_name") or ""),
                "from_addr": str(r.get("from_addr") or ""),
                "date": float(r.get("date") or 0.0),
                "label": str(r.get("label") or "email"),
                "snippet": str(r.get("snippet") or "")[:200],
                "body_text": body_clean[:4000],
                "quoted_text": str(r.get("quote_text") or "")[:2000],
                "reason": reason,
                "needs_reply": bool(int(r.get("needs_reply") or 0) == 1),
                "due_date": str(r.get("due_date") or "").strip() or None,
                "ask": str(r.get("ask") or ""),
                "has_html": bool(int(r.get("has_html") or 0) == 1),
                "allow_remote_images": bool(from_addr_low and from_addr_low in settings_remote_senders),
                "attachments": atts,
                "can_unsubscribe": False,
                "unsubscribe_method": "",
                "seen": int(r.get("seen") or 0),
            }
        )

    # Group candidates by thread_id and prioritize representatives
    thread_map: dict[str, list[dict[str, Any]]] = {}
    for item in candidate_items:
        tid = str(item.get("thread_id") or item["message_id"])
        thread_map.setdefault(tid, []).append(item)

    grouped_threads: list[dict[str, Any]] = []
    for tid, members in thread_map.items():
        members_sorted = sorted(members, key=_candidate_priority_score, reverse=True)
        grouped_threads.append(
            {
                "thread_id": tid,
                "representative": members_sorted[0],
                "message_ids": [str(m["message_id"]) for m in members_sorted],
                "priority": _candidate_priority_score(members_sorted[0]),
            }
        )
    grouped_threads.sort(key=lambda t: t["priority"], reverse=True)

    ordered_messages: list[dict[str, Any]] = []
    seen_out_ids: set[str] = set()
    for th in grouped_threads:
        for item in candidate_items:
            if item["thread_id"] == th["thread_id"] and item["message_id"] not in seen_out_ids:
                seen_out_ids.add(item["message_id"])
                ordered_messages.append(item)

    valid_candidate_ids = {str(m["message_id"]) for m in ordered_messages}

    window_phrase = f"from the last {eff_days} day(s)"
    if isinstance(time_window, dict) and time_window.get("phrase"):
        window_phrase = str(time_window["phrase"])
    cov_window = (
        dict(time_window)
        if isinstance(time_window, dict) and time_window.get("since_ts") is not None
        else {"since_ts": since_ts, "until_ts": now, "phrase": window_phrase}
    )
    from satz_tools.mail_importance import format_mail_coverage_line

    coverage_line = format_mail_coverage_line(
        total_in_window=len(raw_rows),
        window=cov_window,
        shown=min(len(ordered_messages), MAX_BODY_CANDIDATES),
    )
    topics: list[dict[str, Any]] = []
    if grouped_threads:
        raw_llm_topics = _run_bounded_topic_llm(runtime, model_id, eff_days, grouped_threads, coverage_line)
        if raw_llm_topics is not None:
            topics = validate_mail_summary(
                raw_llm_topics,
                valid_candidate_ids,
                excluded_ids=excluded_ids,
                max_topics=MAX_TOPICS,
            )
        if not topics:
            heuristic_raw = _heuristic_topics_from_threads(grouped_threads)
            topics = validate_mail_summary(
                heuristic_raw,
                valid_candidate_ids,
                excluded_ids=excluded_ids,
                max_topics=MAX_TOPICS,
            )

    why_parts = [
        f"Included {len(ordered_messages)} non-promotional message(s) {window_phrase}"
        + (f" across {len(grouped_threads)} thread(s)" if grouped_threads else ""),
    ]
    if hidden_promotions:
        why_parts.append(
            f"Excluded {len(hidden_promotions)} promotional or bulk-sender email(s)"
        )
    if dropped_items:
        why_parts.append(
            f"Filtered {len(dropped_items)} automated notice(s) without an action cue"
        )
    why_these = ". ".join(why_parts) + "."

    empty_reason: str | None = None
    if not ordered_messages or not topics:
        empty_reason = "no_actionable_mail"

    summary_payload = {
        "kind": "mail_summary",
        "window_days": eff_days,
        "window_label": str((time_window or {}).get("label") or "") if isinstance(time_window, dict) else "",
        "window_phrase": window_phrase,
        "coverage": coverage_line,
        "date_range": (
            _format_window_date_range(now, eff_days)
            if not (isinstance(time_window, dict) and time_window.get("since_ts") is not None)
            else _format_explicit_range(float(time_window["since_ts"]), float(time_window.get("until_ts") or now))
        ),
        "counts": {
            "total_in_window": len(raw_rows),
            "candidates": len(ordered_messages),
            "threads": len(grouped_threads),
            "topics": len(topics),
            "hidden_promotions": len(hidden_promotions),
            "dropped_notices": len(dropped_items),
        },
        "topics": topics,
        "messages": ordered_messages[:25],
        "hidden_promotions": hidden_promotions,
        "why_these": why_these,
        "empty_reason": empty_reason,
    }
    return {
        "result_shape": summary_payload,
        "candidate_messages": ordered_messages,
        "hidden_promotions": hidden_promotions,
        "dropped_items": dropped_items,
    }
