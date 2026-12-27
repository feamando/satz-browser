"""Claimed-card guard for Settings / News Settings chat replies (v0.7.11).

A cloud model can say "an inline card is now displayed below, click ..." without having called a tool that emitted a
card. When the finished turn has no `ui_cards` but the reply claims one, the guard:

1. reruns the deterministic Settings (or News Settings) fallback for the user's message in card-only mode (direct
   writes are skipped by the registry) and attaches any card it yields, or
2. removes the false claim sentences and appends an honest sentence,

and records a counts-only telemetry event (no user text, no reply text).
"""
from __future__ import annotations

import re
from typing import Any

# Phrases that claim a card / button is visible in the chat. Kept as data and deliberately conservative: each pattern
# needs an explicit card/button/form noun plus a "shown / below / click" cue.
CLAIMED_CARD_PATTERNS: tuple[str, ...] = (
    r"\b(?:card|button|form|panel)\s+(?:is\s+|has\s+been\s+)?(?:now\s+)?(?:shown|displayed|rendered|visible)\b",
    r"\b(?:card|button|form|panel)\s+(?:is\s+)?(?:now\s+)?(?:ready\s+|shown\s+|displayed\s+|available\s+)?below\b",
    r"\bbelow\s+(?:is|you(?:'ll|\s+will)\s+(?:see|find))\s+(?:an?|the)\s+(?:\w+\s+){0,3}(?:card|button|form)\b",
    r"\bclick(?:ing)?\b[^.\n]{0,80}\b(?:below|in\s+the\s+card|on\s+the\s+card)\b",
    r"\b(?:use|see|open|check)\s+the\s+(?:inline\s+)?(?:\w+\s+){0,2}card\b",
)
# Follow-up sentences that only make sense with the claimed card ("Click 'Unlock with Touch ID'"). They never trigger
# the guard on their own (a reply may point at a real app button); they are only dropped together with a claim.
CLAIMED_CARD_FOLLOWUP_PATTERNS: tuple[str, ...] = (
    r"\b(?:click|tap|press)(?:ing)?\s+(?:on\s+)?(?:the\s+)?(?:\*\*|[\"'“‘])[^\"'”’*\n]{2,60}(?:\*\*|[\"'”’])",
)
_CLAIM_RES = tuple(re.compile(p, re.IGNORECASE) for p in CLAIMED_CARD_PATTERNS)
_STRIP_RES = _CLAIM_RES + tuple(re.compile(p, re.IGNORECASE) for p in CLAIMED_CARD_FOLLOWUP_PATTERNS)

HONEST_NO_CARD_TEXT = (
    "No card was shown for this request, so there is nothing to click here yet. "
    "Open **Manual Browser Settings** to make this change, or ask again with the exact setting."
)

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
# Bare acknowledgements ("Done.", "All set!") claim success; once a false card claim is removed they are false too.
_BARE_ACK_RE = re.compile(r"^\W*(?:done|all\s+set|ok(?:ay)?|sure|got\s+it|there\s+you\s+go)\W*$", re.IGNORECASE)


def count_card_claims(text: str) -> int:
    """Number of sentences in `text` that claim a card or button is shown."""
    n = 0
    for line in (text or "").splitlines():
        for sent in _SENTENCE_SPLIT_RE.split(line):
            if sent.strip() and any(rx.search(sent) for rx in _CLAIM_RES):
                n += 1
    return n


def reply_claims_card(text: str) -> bool:
    return count_card_claims(text) > 0


def strip_card_claims(text: str) -> str:
    """Drops sentences that claim a card is shown; keeps every other sentence and line structure."""
    out_lines: list[str] = []
    removed_claim = False
    for line in (text or "").splitlines():
        sents = _SENTENCE_SPLIT_RE.split(line)
        kept = [s for s in sents if not any(rx.search(s) for rx in _STRIP_RES)]
        if len(kept) != len(sents):
            removed_claim = True
        if len(kept) != len(sents) and not any(k.strip() for k in kept):
            continue
        out_lines.append(" ".join(kept) if len(kept) != len(sents) else line)
    if removed_claim:
        # Drop bare "Done." style acknowledgements anywhere in the reply: nothing was done.
        filtered: list[str] = []
        for line in out_lines:
            sents = [s for s in _SENTENCE_SPLIT_RE.split(line) if not _BARE_ACK_RE.match(s.strip())]
            if line.strip() and not any(s.strip() for s in sents):
                continue
            filtered.append(" ".join(sents) if line.strip() else line)
        out_lines = filtered
    cleaned = "\n".join(out_lines)
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


def apply_claimed_card_guard(
    runtime: Any,
    session: Any,
    *,
    user_msg: str,
    reply_text: str,
    news_settings: bool = False,
    staged_files: list[dict[str, Any]] | None = None,
    fallback_already_ran: bool = False,
) -> dict[str, Any]:
    """
    Returns {"action": "none" | "attached" | "rewritten", "text": <final reply text>, "cards": [...]}.
    Only acts when the reply claims a card and the session has no `ui_cards`.
    """
    text = reply_text or ""
    if getattr(session, "ui_cards", None):
        return {"action": "none", "text": text, "cards": []}
    claims = count_card_claims(text)
    if claims <= 0:
        return {"action": "none", "text": text, "cards": []}

    trace_before = len(getattr(session, "tool_trace", None) or [])
    cards: list[dict[str, Any]] = []
    if not fallback_already_ran:
        prev_fb_text = getattr(session, "fallback_reply_text", "")
        prev_card_only = getattr(session, "fallback_card_only", False)
        try:
            session.fallback_card_only = True
            if news_settings:
                from satz_tools.fallback import maybe_fallback_news_settings_cards

                cards = maybe_fallback_news_settings_cards(
                    runtime, session, user_msg=user_msg, ignore_prior_tools=True
                )
            else:
                from satz_tools.fallback import maybe_fallback_settings_cards

                cards = maybe_fallback_settings_cards(
                    runtime,
                    session,
                    user_msg=user_msg,
                    staged_files=staged_files,
                    ignore_prior_tools=True,
                )
        except Exception:
            cards = []
        finally:
            try:
                session.fallback_card_only = prev_card_only
                session.fallback_reply_text = prev_fb_text
            except Exception:
                pass
        cards = [c for c in (cards or []) if isinstance(c, dict)]

    if cards:
        card0 = cards[0]
        note = f"Prepared **{card0.get('title') or 'Settings card'}** below."
        sub = str(card0.get("subtitle") or "").strip()
        if sub:
            note = f"{note} {sub}"
        base = strip_card_claims(text)
        final = f"{base}\n\n{note}".strip() if base else note
        action = "attached"
    else:
        base = strip_card_claims(text)
        final = f"{base}\n\n{HONEST_NO_CARD_TEXT}".strip() if base else HONEST_NO_CARD_TEXT
        action = "rewritten"

    tel = getattr(runtime, "telemetry", None)
    if tel is not None:
        try:
            tel.record(
                "settings_chat",
                "claimed_card_guard",
                ok=action == "attached",
                metrics={
                    "claims": int(claims),
                    "cards_attached": len(cards),
                    "rewritten": 1 if action == "rewritten" else 0,
                    "tool_calls": int(trace_before),
                    "news_settings": 1 if news_settings else 0,
                },
            )
        except Exception:
            pass
    return {"action": action, "text": final, "cards": cards}


# ---------------------------------------------------------------------------------------------------------------------
# v0.7.11 (E5): claimed model-role changes. "Done. All model roles are now set to Mistral Medium" while some roles still
# use another model. When a Settings reply claims an all-roles change, compare it with the saved roles and append the
# roles that differ. Counts-only telemetry.
# ---------------------------------------------------------------------------------------------------------------------
ROLES_CLAIM_PATTERNS: tuple[str, ...] = (
    r"\ball\b[^.\n]{0,40}\b(?:model\s+)?roles?\b[^.\n]{0,80}\b(?:set|updated|switched|changed|now\s+use|now\s+using|use)\b",
    r"\b(?:every|each)\s+(?:model\s+)?role\b[^.\n]{0,80}\b(?:set|updated|switched|changed|now)\b",
    r"\b(?:set|updated|switched|changed)\b[^.\n]{0,60}\b(?:all|every)\s+(?:of\s+)?(?:your\s+|the\s+)?(?:model\s+)?roles\b",
    r"\b(?:now\s+)?(?:used|set)\s+everywhere\b",
)
_ROLES_CLAIM_RES = tuple(re.compile(p, re.IGNORECASE) for p in ROLES_CLAIM_PATTERNS)
_ROLE_LABELS = {
    "chat": "Chat",
    "web_answer": "Web answer",
    "reader": "Reader",
    "news_planner": "News planner",
    "news_capture": "News capture",
    "news_reader": "News reader",
    "news_analyzer": "News analyzer",
}


def reply_claims_all_roles(text: str) -> bool:
    return any(rx.search(text or "") for rx in _ROLES_CLAIM_RES)


def apply_roles_claim_guard(runtime: Any, session: Any, *, reply_text: str) -> dict[str, Any]:
    """Returns {"action": "none" | "corrected", "text": ...}. Acts only when the reply claims an all-roles change."""
    text = reply_text or ""
    if not reply_claims_all_roles(text):
        return {"action": "none", "text": text}
    try:
        roles = (runtime.get_model_management_config() or {}).get("roles") or {}
    except Exception:
        return {"action": "none", "text": text}
    vals = {k: str(roles.get(k) or "") for k in _ROLE_LABELS}
    distinct = {v for v in vals.values() if v}
    if len(distinct) <= 1:
        return {"action": "none", "text": text}
    counts: dict[str, int] = {}
    for v in vals.values():
        counts[v] = counts.get(v, 0) + 1
    majority = max(counts, key=lambda v: counts[v])
    differ = [f"{_ROLE_LABELS[k]} (`{v}`)" for k, v in vals.items() if v != majority]
    note = (
        "**Check:** not every model role uses the same model yet. Still different: "
        + ", ".join(differ)
        + ". Open **Settings > Models**, or say **use <model> for all roles**."
    )
    tel = getattr(runtime, "telemetry", None)
    if tel is not None:
        try:
            tel.record(
                "settings_chat",
                "roles_claim_guard",
                ok=False,
                metrics={"roles_differ": len(differ), "tool_calls": len(getattr(session, "tool_trace", None) or [])},
            )
        except Exception:
            pass
    return {"action": "corrected", "text": f"{text.rstrip()}\n\n{note}"}
