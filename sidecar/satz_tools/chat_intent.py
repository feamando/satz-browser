"""M1 Understand engine: deterministic intent classification, slot extraction, and clarify state."""
from __future__ import annotations

import json
import re
import sqlite3
import time
from typing import Any, Callable

INTENTS: tuple[str, ...] = ("shopping", "answer", "comparison", "locate", "other")
READINESS_STATES: tuple[str, ...] = ("ready", "ask", "ready_with_assumptions")

_JUST_SHOW_ME_RE = re.compile(
    r"^\s*(?:just\s+show\s+me|show\s+me(?:\s+all|\s+options|\s+results)?|"
    r"skip(?:\s+questions)?|any(?:\s+is\s+fine)?|doesn'?t\s+matter|no\s+preference)\s*[.!]?\s*$",
    re.IGNORECASE,
)
_SEARCH_AGAIN_RE = re.compile(
    r"^\s*(?:search\s+again|refresh\s+results?|re-?search)\b[:\s-]*(.*)$",
    re.IGNORECASE,
)
_LOCATE_RE = re.compile(
    r"\b(?:near\s+me|around\s+here|close\s+to\s+me|nearby|nearest|closest|"
    r"where\s+(?:can\s+i|to)\s+(?:buy|get|find|fix|repair|service)|"
    r"(?:stores?|shops?|cafes?|restaurants?|bars?|pharmacies|repair\s+shops?)\s+(?:near|in|around)\b|"
    r"directions\s+to)\b",
    re.IGNORECASE,
)
_COMPARISON_RE = re.compile(
    r"\b(?:compare|comparison|versus|vs\.?|difference\s+between|pros\s+and\s+cons\s+of|"
    r"which\s+(?:one\s+)?is\s+better)\b",
    re.IGNORECASE,
)
_VEHICLE_RE = re.compile(
    r"\b(?:cars?|vehicle|vehicles|suvs?|sedans?|trucks?|hatchbacks?|wagons?|minivans?|"
    r"coupes?|evs?|electric\s+cars?|motorcycles?|hybrids?|mpg|horsepower|torque|trim|drivetrain)\b",
    re.IGNORECASE,
)
_FACTUAL_START_RE = re.compile(
    r"^\s*(?:who|what|when|why|how|where\s+is\s+(?:the\s+)?(?:capital|largest|tallest|longest)|"
    r"explain|define|summarize|summary\s+of|tell\s+me\s+about|history\s+of|what'?s\s+the\s+(?:capital|population|distance|date))\b",
    re.IGNORECASE,
)
_SHOPPING_ACTION_RE = re.compile(
    r"\b(?:buy|shop(?:\s+for|ping)?|order|purchase|find\s+me\s+(?:some|a|an)?|"
    r"get\s+me\s+(?:some|a|an)?|looking\s+(?:to\s+buy|for)|need\s+(?:new\s+|good\s+|some\s+)?|"
    r"recommend\s+(?:some|a|an|good)?|best\s+(?:budget\s+|cheap\s+|affordable\s+)?|"
    r"under\s+\d+|below\s+\d+|less\s+than\s+\d+|cheapest|affordable)\b",
    re.IGNORECASE,
)
_FACTUAL_DISQUALIFIER_RE = re.compile(
    r"\b(?:who\s+invented|history\s+of|how\s+are\s+made|meaning\s+of|etymology|"
    r"population\s+of|capital\s+of|what\s+year\s+was|who\s+wrote|photosynthesis|"
    r"how\s+does\s+.+\s+work)\b",
    re.IGNORECASE,
)
_PERSONAL_QUERY_RE = re.compile(
    r"^\s*(?:hi|hello|hey|thanks|thank\s+you|ok|okay|help)\s*[!?.]*\s*$|"
    r"\b(?:write\s+(?:a|an)\s+(?:email|function|script|poem|code|unit\s+test)|"
    r"debug\s+this|refactor|my\s+(?:inbox|email|emails|mail|calendar|notes))\b",
    re.IGNORECASE,
)

_COLORS = (
    "black", "white", "grey", "gray", "blue", "navy", "red", "green", "olive",
    "brown", "tan", "beige", "cream", "yellow", "orange", "pink", "purple",
    "silver", "gold", "charcoal", "burgundy", "khaki", "teal",
)
_COLOR_RE = re.compile(r"\b(" + "|".join(_COLORS) + r")\b", re.IGNORECASE)

_GENDERS = {
    "men": "men",
    "mens": "men",
    "men's": "men",
    "male": "men",
    "women": "women",
    "womens": "women",
    "women's": "women",
    "female": "women",
    "ladies": "women",
    "unisex": "unisex",
    "kids": "kids",
    "child": "kids",
    "children": "kids",
}
_GENDER_RE = re.compile(
    r"\b(men'?s|women'?s|mens|womens|men|women|male|female|ladies|unisex|kids|children|child)\b",
    re.IGNORECASE,
)

_MATERIALS = (
    "wool", "merino", "cotton", "linen", "leather", "suede", "felt", "straw",
    "fleece", "nylon", "polyester", "gore-tex", "waterproof", "stainless steel",
    "cast iron", "titanium", "ceramic", "nonstick", "non-stick", "aluminum",
    "copper", "carbon steel", "enameled", "canvas", "mesh", "down",
)
_MATERIAL_RE = re.compile(r"\b(" + "|".join(re.escape(m) for m in _MATERIALS) + r")\b", re.IGNORECASE)

_STYLES = (
    "beanie", "fedora", "baseball cap", "cap", "bucket hat", "sun hat", "sun",
    "winter", "summer", "running", "trail", "hiking", "casual", "formal",
    "dress", "insulated", "lightweight", "backpacking", "induction", "skillet",
    "saucepan", "dutch oven", "stockpot", "frying pan", "pan set", "rechargeable",
    "solar", "wireless", "wired", "mechanical", "tactile", "linear", "compact",
    "waterproof", "breathable", "collapsible", "ergonomic",
)
_STYLE_RE = re.compile(r"\b(" + "|".join(re.escape(s) for s in _STYLES) + r")\b", re.IGNORECASE)

_SIZE_ALPHA_RE = re.compile(r"\b(?:size\s*[:=]?\s*)(xxs|xs|s|m|l|xl|xxl|xxxl)\b", re.IGNORECASE)
_SIZE_NUM_RE = re.compile(r"\b(?:size|eu|us|uk)\s*[:=]?\s*(\d{1,2}(?:\.\d)?)\b", re.IGNORECASE)

_CURRENCY_MAP = {
    "€": "EUR",
    "eur": "EUR",
    "euro": "EUR",
    "euros": "EUR",
    "$": "USD",
    "usd": "USD",
    "dollar": "USD",
    "dollars": "USD",
    "£": "GBP",
    "gbp": "GBP",
    "chf": "CHF",
}
_BUDGET_RE = re.compile(
    r"(?:under|below|max(?:imum)?|up\s+to|less\s+than|at\s+most|around|budget\s*(?:is|of)?|<=\s*)\s*"
    r"(?:([€$£]|eur|usd|gbp|chf)\s*(\d+(?:[.,]\d{1,2})?)|(\d+(?:[.,]\d{1,2})?)\s*([€$£]|eur|usd|gbp|chf|euros?|dollars?)\b)",
    re.IGNORECASE,
)
_BARE_PRICE_RE = re.compile(
    r"(?:([€$£]|eur|usd|gbp|chf)\s*(\d+(?:[.,]\d{1,2})?)|(\d+(?:[.,]\d{1,2})?)\s*([€$£]|eur|usd|gbp|chf)\b)",
    re.IGNORECASE,
)

_LOCATION_PREPOSITIONS_RE = re.compile(
    r"\b(?:in|near|around|close\s+to|at)\s+([a-zA-Z0-9][a-zA-Z0-9\s,.'-]{1,48}?)(?:[?.!]|$)",
    re.IGNORECASE,
)
_DEICTIC_LOCATION_TOKENS = {"me", "here", "nearby", "my location", "current location", "home", "work", "town"}

_YEAR_RE = re.compile(r"\b(?:19\d{2}|20[0-3]\d)\b")
_VARIANT_RE = re.compile(
    r"\b(?:hybrid|phev|plug-in|ev|electric|awd|4wd|fwd|rwd|gt|gti|r|rs|si|type\s*r|"
    r"se|sel|le|xle|limited|touring|sport|base|standard|long\s*range|performance|"
    r"pro|plus|ultra|max|tdi|tsi|ecoboost|v6|v8|turbo|diesel|petrol)\b",
    re.IGNORECASE,
)

_STOP_NOUN_WORDS = {
    "find", "me", "some", "good", "best", "great", "nice", "new", "cheap",
    "affordable", "the", "a", "an", "on", "internet", "online", "web", "that",
    "i", "would", "want", "to", "get", "buy", "looking", "for", "need", "recommend",
    "please", "suggest", "show", "where", "can", "shops", "stores", "store", "shop",
    "near", "around", "here", "under", "below", "less", "than", "with", "size",
    "sized", "budget", "in", "about", "could", "you", "help", "options",
}


def ensure_intent_table(db: sqlite3.Connection) -> None:
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS chat_intent_state (
            conversation_id TEXT PRIMARY KEY,
            intent TEXT NOT NULL DEFAULT 'other',
            base_query TEXT NOT NULL DEFAULT '',
            noun TEXT NOT NULL DEFAULT '',
            slots_json TEXT NOT NULL DEFAULT '{}',
            asked_slots_json TEXT NOT NULL DEFAULT '[]',
            pending_clarify INTEGER NOT NULL DEFAULT 0,
            just_show_me INTEGER NOT NULL DEFAULT 0,
            saved_location TEXT NOT NULL DEFAULT '',
            dismissed_domains_json TEXT NOT NULL DEFAULT '[]',
            clarify_round INTEGER NOT NULL DEFAULT 0,
            updated_at REAL NOT NULL DEFAULT 0
        )
        """
    )
    db.commit()


def load_conversation_intent_state(db: sqlite3.Connection | None, conversation_id: str) -> dict[str, Any]:
    cid = str(conversation_id or "").strip()
    if db is None or not cid:
        return {}
    ensure_intent_table(db)
    row = db.execute(
        """
        SELECT intent, base_query, noun, slots_json, asked_slots_json,
               pending_clarify, just_show_me, saved_location,
               dismissed_domains_json, clarify_round, updated_at
        FROM chat_intent_state WHERE conversation_id = ?
        """,
        (cid,),
    ).fetchone()
    if not row:
        return {}
    try:
        slots = json.loads(row[3] or "{}")
    except Exception:
        slots = {}
    try:
        asked = json.loads(row[4] or "[]")
    except Exception:
        asked = []
    try:
        dismissed = json.loads(row[8] or "[]")
    except Exception:
        dismissed = []
    return {
        "conversation_id": cid,
        "intent": str(row[0] or "other"),
        "base_query": str(row[1] or ""),
        "noun": str(row[2] or ""),
        "slots": slots if isinstance(slots, dict) else {},
        "asked_slots": [str(x) for x in asked] if isinstance(asked, list) else [],
        "pending_clarify": bool(row[5]),
        "just_show_me": bool(row[6]),
        "saved_location": str(row[7] or ""),
        "dismissed_domains": [str(x).lower() for x in dismissed if x] if isinstance(dismissed, list) else [],
        "clarify_round": int(row[9] or 0),
        "updated_at": float(row[10] or 0.0),
    }


def save_conversation_intent_state(
    db: sqlite3.Connection | None,
    conversation_id: str,
    state: dict[str, Any],
) -> None:
    cid = str(conversation_id or "").strip()
    if db is None or not cid:
        return
    ensure_intent_table(db)
    existing = load_conversation_intent_state(db, cid)
    dismissed = state.get("dismissed_domains")
    if dismissed is None:
        dismissed = existing.get("dismissed_domains", [])
    saved_loc = state.get("saved_location")
    if saved_loc is None:
        saved_loc = existing.get("saved_location", "")
    db.execute(
        """
        INSERT INTO chat_intent_state (
            conversation_id, intent, base_query, noun, slots_json, asked_slots_json,
            pending_clarify, just_show_me, saved_location, dismissed_domains_json,
            clarify_round, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(conversation_id) DO UPDATE SET
            intent = excluded.intent,
            base_query = excluded.base_query,
            noun = excluded.noun,
            slots_json = excluded.slots_json,
            asked_slots_json = excluded.asked_slots_json,
            pending_clarify = excluded.pending_clarify,
            just_show_me = excluded.just_show_me,
            saved_location = excluded.saved_location,
            dismissed_domains_json = excluded.dismissed_domains_json,
            clarify_round = excluded.clarify_round,
            updated_at = excluded.updated_at
        """,
        (
            cid,
            str(state.get("intent") or "other"),
            str(state.get("base_query") or ""),
            str(state.get("noun") or ""),
            json.dumps(state.get("slots") or {}, ensure_ascii=False),
            json.dumps(state.get("asked_slots") or [], ensure_ascii=False),
            1 if state.get("pending_clarify") else 0,
            1 if state.get("just_show_me") else 0,
            str(saved_loc or ""),
            json.dumps(list(dict.fromkeys(str(d).lower() for d in dismissed if d)), ensure_ascii=False),
            int(state.get("clarify_round") or 0),
            time.time(),
        ),
    )
    db.commit()


def dismiss_source_domain(db: sqlite3.Connection | None, conversation_id: str, domain: str) -> list[str]:
    dom = str(domain or "").strip().lower().lstrip("www.")
    if db is None or not conversation_id or not dom:
        return []
    st = load_conversation_intent_state(db, conversation_id)
    curr = list(st.get("dismissed_domains") or [])
    if dom not in curr:
        curr.append(dom)
    save_conversation_intent_state(db, conversation_id, {**st, "dismissed_domains": curr})
    return curr


def get_dismissed_domains(db: sqlite3.Connection | None, conversation_id: str) -> list[str]:
    return list(load_conversation_intent_state(db, conversation_id).get("dismissed_domains") or [])


def _extract_budget(text: str) -> tuple[float | None, str]:
    m = _BUDGET_RE.search(text or "") or _BARE_PRICE_RE.search(text or "")
    if not m:
        return None, ""
    cur_raw = (m.group(1) or m.group(4) or "").strip().lower()
    amt_raw = (m.group(2) or m.group(3) or "").strip().replace(",", ".")
    try:
        amt = round(float(amt_raw), 2)
    except Exception:
        return None, ""
    if amt <= 0:
        return None, ""
    cur = _CURRENCY_MAP.get(cur_raw, cur_raw.upper())
    return amt, cur


def _extract_shopping_slots(text: str) -> dict[str, Any]:
    clean = str(text or "").strip()
    slots: dict[str, Any] = {}
    if not clean:
        return slots

    c_m = _COLOR_RE.search(clean)
    if c_m:
        col = c_m.group(1).lower()
        slots["color"] = "gray" if col == "grey" else col

    g_m = _GENDER_RE.search(clean)
    if g_m:
        slots["gender"] = _GENDERS.get(g_m.group(1).lower(), g_m.group(1).lower())

    m_m = _MATERIAL_RE.search(clean)
    if m_m:
        slots["material"] = m_m.group(1).lower().replace("non-stick", "nonstick")

    st_m = _STYLE_RE.search(clean)
    if st_m:
        slots["style_or_use"] = st_m.group(1).lower()

    sa_m = _SIZE_ALPHA_RE.search(clean)
    if sa_m:
        slots["size"] = sa_m.group(1).upper()
    else:
        sn_m = _SIZE_NUM_RE.search(clean)
        if sn_m:
            slots["size"] = sn_m.group(1)

    amt, cur = _extract_budget(clean)
    if amt is not None:
        slots["budget_amount"] = amt
        if cur:
            slots["budget_currency"] = cur
    return slots


def _extract_product_noun(text: str) -> str:
    stripped = _BUDGET_RE.sub(" ", text or "")
    stripped = _BARE_PRICE_RE.sub(" ", stripped)
    stripped = _SIZE_ALPHA_RE.sub(" ", stripped)
    stripped = _SIZE_NUM_RE.sub(" ", stripped)
    stripped = _LOCATION_PREPOSITIONS_RE.sub(" ", stripped)
    stripped = re.sub(r"[^\w\s-]", " ", stripped)
    tokens: list[str] = []
    for tok in stripped.split():
        low = tok.lower()
        if low in _STOP_NOUN_WORDS:
            continue
        if low in _COLORS or low in _GENDERS or low in _MATERIALS or low in _STYLES:
            continue
        tokens.append(low)
    # Keep a concise 1-3 word noun phrase when possible
    return " ".join(tokens[:4]).strip()


def _extract_location(text: str, saved_location: str = "") -> str:
    for m in _LOCATION_PREPOSITIONS_RE.finditer(text or ""):
        cand = re.sub(r"\s+", " ", m.group(1)).strip(" ,.")
        low = cand.lower()
        if not cand or low in _DEICTIC_LOCATION_TOKENS:
            continue
        if low.startswith(("internet", "web", "budget", "size", "color", "colour")):
            continue
        return cand
    return str(saved_location or "").strip()


def _extract_comparison_entities(text: str) -> list[str]:
    clean = str(text or "").strip()
    clean = re.sub(r"\s+(?:for|on|regarding|by|based\s+on)\s+[a-z0-9\s,&-]+$", "", clean, flags=re.IGNORECASE).strip()
    clean = re.sub(
        r"^(?:please\s+)?(?:compare|comparison\s+of|difference\s+between|which\s+(?:one\s+)?is\s+better\s*:?)\s+",
        "",
        clean,
        flags=re.IGNORECASE,
    ).strip()
    clean = clean.rstrip("?.!")
    # Ignore pure placeholder phrasing like "two cars", "3 laptops", "them"
    if re.match(r"^(?:two|three|four|\d+|these|those|them)\s+\w+$", clean, re.IGNORECASE) or not clean:
        return []
    parts = re.split(r"\s+(?:vs\.?|versus|and|or)\s+|,\s*", clean, flags=re.IGNORECASE)
    out: list[str] = []
    for p in parts:
        item = re.sub(r"^(?:the|a|an)\s+", "", p.strip(), flags=re.IGNORECASE).strip()
        if item and not re.match(r"^(?:two|three|four|\d+|models?|options?)$", item, re.IGNORECASE):
            out.append(item[:80])
    return out[:4]


def _extract_comparison_criteria(text: str) -> list[str]:
    m = re.search(r"\b(?:for|on|based\s+on|criteria\s*:?)\s+([a-z0-9\s,&-]+)$", text or "", re.IGNORECASE)
    if not m:
        return []
    raw = re.split(r"\s+and\s+|,\s*|&", m.group(1), flags=re.IGNORECASE)
    return [c.strip(" .?!") for c in raw if len(c.strip(" .?!")) >= 2][:5]


def _build_shopping_questions(noun: str, slots: dict[str, Any]) -> list[dict[str, Any]]:
    questions: list[dict[str, Any]] = []
    low = (noun or "").lower()
    is_footwear = bool(re.search(r"\b(?:boots?|shoes?|sneakers?|trainers?|sandals?)\b", low))
    is_wearable = is_footwear or bool(
        re.search(r"\b(?:hats?|caps?|beanies?|jackets?|coats?|shirts?|pants?|jeans?|gloves?|apparel)\b", low)
    )

    if is_wearable and not slots.get("style_or_use"):
        chips = (
            [
                {"label": "Trail / day hike", "value": "trail", "slot": "style_or_use"},
                {"label": "Waterproof backpacking", "value": "waterproof", "slot": "style_or_use"},
                {"label": "Winter insulated", "value": "insulated", "slot": "style_or_use"},
            ]
            if is_footwear
            else [
                {"label": "Casual / everyday", "value": "casual", "slot": "style_or_use"},
                {"label": "Baseball cap", "value": "baseball cap", "slot": "style_or_use"},
                {"label": "Winter / beanie", "value": "beanie", "slot": "style_or_use"},
                {"label": "Sun / outdoor", "value": "sun", "slot": "style_or_use"},
            ]
        )
        questions.append(
            {
                "id": "q_style_or_use",
                "slot": "style_or_use",
                "prompt": "What style or use are you looking for?",
                "multi": False,
                "chips": chips,
            }
        )
    elif not is_wearable and not slots.get("material") and not slots.get("style_or_use"):
        questions.append(
            {
                "id": "q_material",
                "slot": "material",
                "prompt": f"Preferred material or type for {noun or 'this item'}?",
                "multi": False,
                "chips": [
                    {"label": "Stainless steel", "value": "stainless steel", "slot": "material"},
                    {"label": "Cast iron", "value": "cast iron", "slot": "material"},
                    {"label": "Nonstick", "value": "nonstick", "slot": "material"},
                    {"label": "Lightweight / compact", "value": "lightweight", "slot": "style_or_use"},
                ],
            }
        )

    if len(questions) < 2:
        if is_footwear and not slots.get("size"):
            questions.append(
                {
                    "id": "q_size",
                    "slot": "size",
                    "prompt": "Which size or fit do you need?",
                    "multi": False,
                    "chips": [
                        {"label": "EU 39 / US 7", "value": "size EU 39", "slot": "size"},
                        {"label": "EU 42 / US 9", "value": "size EU 42", "slot": "size"},
                        {"label": "EU 44 / US 11", "value": "size EU 44", "slot": "size"},
                    ],
                }
            )
        elif is_wearable and (not slots.get("color") or not slots.get("gender")):
            questions.append(
                {
                    "id": "q_fit_color",
                    "slot": "color",
                    "prompt": "Any preferred colour or fit?",
                    "multi": False,
                    "chips": [
                        {"label": "Black", "value": "black", "slot": "color"},
                        {"label": "Navy", "value": "navy", "slot": "color"},
                        {"label": "Olive / neutral", "value": "olive", "slot": "color"},
                        {"label": "Unisex", "value": "unisex", "slot": "gender"},
                    ],
                }
            )
        elif slots.get("budget_amount") is None:
            questions.append(
                {
                    "id": "q_budget",
                    "slot": "budget_amount",
                    "prompt": "Do you have a price cap?",
                    "multi": False,
                    "chips": [
                        {"label": "Under 50 EUR", "value": "under 50 EUR", "slot": "budget"},
                        {"label": "Under 100 EUR", "value": "under 100 EUR", "slot": "budget"},
                        {"label": "Under 200 EUR", "value": "under 200 EUR", "slot": "budget"},
                    ],
                }
            )
    return questions[:2]


def _build_outbound_query(noun: str, slots: dict[str, Any], raw_query: str) -> str:
    """Builds a minimal external search query using ONLY user-supplied query/attribute terms."""
    parts: list[str] = []
    if slots.get("gender"):
        parts.append(str(slots["gender"]))
    if slots.get("color"):
        parts.append(str(slots["color"]))
    if slots.get("material"):
        parts.append(str(slots["material"]))
    if slots.get("style_or_use"):
        st = str(slots["style_or_use"])
        if st not in (noun or "").lower():
            parts.append(st)
    if noun:
        for word in noun.split():
            if word.lower() not in " ".join(parts).lower():
                parts.append(word)
    combined = " ".join(parts).strip()
    return combined or re.sub(r"\s+", " ", str(raw_query or "").strip())


def build_clarify_card_payload(
    analysis: dict[str, Any],
    *,
    card_id: str = "clarify-turn",
) -> dict[str, Any]:
    """Builds a typed interactive `clarify_card` payload compatible with SettingsUiCard & satz_artifacts."""
    questions = list(analysis.get("questions") or [])[:2]
    intent = str(analysis.get("intent") or "shopping")
    noun = str(analysis.get("noun") or "").strip()
    title_map = {
        "shopping": f"Clarify your {noun} search" if noun else "Quick shopping preferences",
        "comparison": "Clarify items to compare",
        "locate": f"Where should Satz look for {noun}?" if noun else "Clarify location",
    }
    subtitle = (
        "Pick an option below, reply in chat, or choose Just show me to search immediately."
    )
    card_data = {
        "intent": intent,
        "noun": noun,
        "original_query": str(analysis.get("original_query") or ""),
        "questions": questions,
        "just_show_me_label": str(analysis.get("just_show_me_label") or "Just show me"),
        "slots": dict(analysis.get("slots") or {}),
    }
    return {
        "id": card_id,
        "kind": "clarify_card",
        "title": title_map.get(intent, "Clarify request"),
        "subtitle": subtitle,
        "data": card_data,
        "resolved": False,
    }


def _looks_like_fresh_unrelated_turn(text: str) -> bool:
    clean = str(text or "").strip()
    if not clean:
        return False
    return bool(
        _FACTUAL_START_RE.search(clean)
        or _FACTUAL_DISQUALIFIER_RE.search(clean)
        or _COMPARISON_RE.search(clean)
        or _LOCATE_RE.search(clean)
        or _JUST_SHOW_ME_RE.match(clean)
    )


def analyze_turn_intent(
    user_msg: str,
    *,
    db: sqlite3.Connection | None = None,
    conversation_id: str = "",
    saved_location: str = "",
    model_classifier_fn: Callable[[str], str] | None = None,
    persist_state: bool = True,
) -> dict[str, Any]:
    """
    Deterministic-first M1 intent classification & slot readiness.

    Uses optional `model_classifier_fn` ONLY when deterministic confidence < 0.65.
    Persists pending clarification state keyed by `conversation_id` when `db` is supplied.
    """
    raw = str(user_msg or "").strip()
    is_search_again = False
    m_again = _SEARCH_AGAIN_RE.match(raw)
    if m_again:
        is_search_again = True
        raw = str(m_again.group(1) or "").strip()

    prev = load_conversation_intent_state(db, conversation_id) if conversation_id else {}
    pending_clarify = bool(prev.get("pending_clarify"))
    eff_saved_loc = str(saved_location or prev.get("saved_location") or "").strip()

    # Check if the user is answering or skipping a pending clarify prompt
    if pending_clarify and (_JUST_SHOW_ME_RE.match(raw) or (raw and not _looks_like_fresh_unrelated_turn(raw))):
        prev_intent = str(prev.get("intent") or "shopping")
        prev_base = str(prev.get("base_query") or "")
        prev_noun = str(prev.get("noun") or "")
        merged_slots = dict(prev.get("slots") or {})
        asked_slots = list(prev.get("asked_slots") or [])
        clarify_round = int(prev.get("clarify_round") or 1)

        if _JUST_SHOW_ME_RE.match(raw):
            assumptions = ["user_chose_just_show_me"]
            if prev_intent == "locate" and not merged_slots.get("location"):
                assumptions.append("no_location_distance_unknown")
            if prev_intent == "comparison" and merged_slots.get("is_vehicle") and not merged_slots.get("vehicle_year_variant_present"):
                assumptions.append("latest_base_variant_assumed")
            search_q = (
                prev_base
                if prev_intent in ("comparison", "locate")
                else _build_outbound_query(prev_noun, merged_slots, prev_base)
            )
            out = {
                "intent": prev_intent,
                "readiness": "ready_with_assumptions",
                "confidence": 0.92,
                "noun": prev_noun,
                "original_query": prev_base or raw,
                "search_query": search_q,
                "effective_prompt": search_q or prev_base,
                "slots": merged_slots,
                "assumptions": assumptions,
                "questions": [],
                "just_show_me_label": "Just show me",
                "clarify_outcome": "just_show_me",
                "used_model_classifier": False,
                "is_search_again": is_search_again,
                "clarify_round": clarify_round,
            }
            if persist_state and db is not None and conversation_id:
                save_conversation_intent_state(
                    db,
                    conversation_id,
                    {**prev, "slots": merged_slots, "pending_clarify": False, "just_show_me": True},
                )
            return out

        # User supplied an answer to the clarification
        if prev_intent == "shopping":
            new_slots = _extract_shopping_slots(raw)
            if not new_slots and len(raw.split()) <= 6:
                new_slots["style_or_use"] = raw.strip(" ,.")
            merged_slots.update({k: v for k, v in new_slots.items() if v not in ("", None)})
            search_q = _build_outbound_query(prev_noun, merged_slots, f"{prev_noun} {raw}".strip())
            out = {
                "intent": "shopping",
                "readiness": "ready",
                "confidence": 0.94,
                "noun": prev_noun,
                "original_query": prev_base,
                "search_query": search_q,
                "effective_prompt": search_q,
                "slots": merged_slots,
                "assumptions": [],
                "questions": [],
                "just_show_me_label": "Just show me",
                "clarify_outcome": "answered",
                "used_model_classifier": False,
                "is_search_again": is_search_again,
                "clarify_round": clarify_round,
            }
            if persist_state and db is not None and conversation_id:
                save_conversation_intent_state(
                    db,
                    conversation_id,
                    {**prev, "slots": merged_slots, "pending_clarify": False, "just_show_me": False},
                )
            return out

        if prev_intent == "locate":
            loc_ans = _extract_location(f"in {raw}", "") or re.sub(r"\s+", " ", raw).strip(" .?!")
            if loc_ans and loc_ans.lower() not in _DEICTIC_LOCATION_TOKENS:
                merged_slots["location"] = loc_ans
            has_loc = bool(merged_slots.get("location"))
            search_q = f"{prev_noun} in {merged_slots['location']}".strip() if has_loc and prev_noun else (merged_slots.get("location") or prev_base)
            out = {
                "intent": "locate",
                "readiness": "ready" if has_loc else "ready_with_assumptions",
                "confidence": 0.93 if has_loc else 0.78,
                "noun": prev_noun,
                "original_query": prev_base,
                "search_query": search_q,
                "effective_prompt": search_q,
                "slots": merged_slots,
                "assumptions": [] if has_loc else ["no_location_distance_unknown"],
                "questions": [],
                "just_show_me_label": "Just show me",
                "clarify_outcome": "answered",
                "used_model_classifier": False,
                "is_search_again": is_search_again,
                "clarify_round": clarify_round,
            }
            if persist_state and db is not None and conversation_id:
                save_conversation_intent_state(
                    db,
                    conversation_id,
                    {**prev, "slots": merged_slots, "pending_clarify": False, "just_show_me": not has_loc},
                )
            return out

        if prev_intent == "comparison":
            ents = _extract_comparison_entities(raw)
            if not ents:
                ents = list(merged_slots.get("entities") or [])
            if not ents and "," in raw:
                ents = [p.strip() for p in raw.split(",") if p.strip()][:4]
            crits = _extract_comparison_criteria(raw) or list(merged_slots.get("criteria") or [])
            if ents:
                merged_slots["entities"] = ents
            if crits:
                merged_slots["criteria"] = crits
            is_veh = bool(merged_slots.get("is_vehicle") or _VEHICLE_RE.search(raw))
            if is_veh and ents:
                has_yv = all(bool(_YEAR_RE.search(e)) and (bool(_VARIANT_RE.search(e)) or len(e.split()) >= 3) for e in ents)
                merged_slots["vehicle_year_variant_present"] = has_yv
            # If user just supplied named vehicles without year/variant on their first entity answer, ask once for year & variant
            prev_ents = list((prev.get("slots") or {}).get("entities") or [])
            ask_qs: list[dict[str, Any]] = []
            if is_veh and len(ents) >= 2 and not merged_slots.get("vehicle_year_variant_present") and not prev_ents and clarify_round <= 1:
                readiness = "ask"
                ask_qs.append(
                    {
                        "id": "q_vehicle_year_variant",
                        "slot": "entities",
                        "prompt": "Which model year and trim/variant for each vehicle (e.g. 2024 base vs hybrid)?",
                        "multi": False,
                        "chips": [
                            {"label": "Latest base models", "value": "Just show me", "slot": "entities"},
                        ],
                    }
                )
            else:
                readiness = "ready" if (len(ents) >= 2 and (not is_veh or merged_slots.get("vehicle_year_variant_present"))) else "ready_with_assumptions"
            joined_e = " vs ".join(ents)
            eff_p = f"Compare {joined_e}" + (f" for {', '.join(crits)}" if crits else "") if joined_e else prev_base
            assumptions = ["latest_base_variant_assumed"] if (readiness == "ready_with_assumptions" and is_veh) else []
            out = {
                "intent": "comparison",
                "readiness": readiness,
                "confidence": 0.92,
                "noun": "",
                "original_query": prev_base,
                "search_query": eff_p,
                "effective_prompt": eff_p,
                "slots": merged_slots,
                "assumptions": assumptions,
                "questions": ask_qs[:2],
                "just_show_me_label": "Just show me",
                "clarify_outcome": "asked" if readiness == "ask" else "answered",
                "used_model_classifier": False,
                "is_search_again": is_search_again,
                "clarify_round": clarify_round + (1 if readiness == "ask" else 0),
            }
            if persist_state and db is not None and conversation_id:
                save_conversation_intent_state(
                    db,
                    conversation_id,
                    {
                        **prev,
                        "slots": merged_slots,
                        "pending_clarify": readiness == "ask",
                        "clarify_round": out["clarify_round"],
                    },
                )
            return out

    # Search again on an empty prompt re-uses last conversation shopping/locate/comparison state if present
    if is_search_again and not raw and prev.get("base_query"):
        raw = str(prev.get("base_query") or "")

    # 1. Locate intent (Worked Example E + synthetic place queries)
    if _LOCATE_RE.search(raw):
        loc = _extract_location(raw, eff_saved_loc)
        noun_raw = re.sub(r"^where\s+(?:can\s+i|to)\s+(?:buy|get|find|fix|repair|service)\s+", "", raw, flags=re.IGNORECASE)
        noun_clean = _extract_product_noun(noun_raw) or re.sub(r"\s+", " ", noun_raw).strip(" .?!")[:40]
        slots = {"location": loc, "target": noun_clean}
        questions: list[dict[str, Any]] = []
        readiness = "ready" if loc else "ask"
        if not loc:
            chips: list[dict[str, Any]] = []
            if eff_saved_loc:
                chips.append({"label": f"Use {eff_saved_loc}", "value": eff_saved_loc, "slot": "location"})
            questions.append(
                {
                    "id": "q_location",
                    "slot": "location",
                    "prompt": "Which city or neighborhood should Satz search near?",
                    "multi": False,
                    "chips": chips,
                }
            )
        search_q = f"{noun_clean} in {loc}".strip() if (loc and noun_clean) else raw
        out = {
            "intent": "locate",
            "readiness": readiness,
            "confidence": 0.94,
            "noun": noun_clean,
            "original_query": raw,
            "search_query": search_q,
            "effective_prompt": search_q,
            "slots": slots,
            "assumptions": [],
            "questions": questions[:2],
            "just_show_me_label": "Just show me",
            "clarify_outcome": "asked" if readiness == "ask" else "",
            "used_model_classifier": False,
            "is_search_again": is_search_again,
            "clarify_round": 1 if readiness == "ask" else 0,
        }
        if persist_state and db is not None and conversation_id:
            save_conversation_intent_state(
                db,
                conversation_id,
                {
                    "intent": "locate",
                    "base_query": raw,
                    "noun": noun_clean,
                    "slots": slots,
                    "asked_slots": ["location"] if questions else [],
                    "pending_clarify": readiness == "ask",
                    "clarify_round": 1 if readiness == "ask" else 0,
                },
            )
        return out

    # 2. Comparison intent (Worked Example D + vehicle year/variant rule)
    if _COMPARISON_RE.search(raw):
        entities = _extract_comparison_entities(raw)
        criteria = _extract_comparison_criteria(raw)
        is_veh = bool(_VEHICLE_RE.search(raw))
        if not is_veh and any(
            re.search(r"\b(sedan|suv|hatchback|coupe|wagon|minivan|pickup|crossover|hybrid|phev|awd|4wd|roadster)\b", e, re.I)
            for e in entities
        ):
            is_veh = True
        has_yv = (
            bool(entities)
            and all(bool(_YEAR_RE.search(e)) and (bool(_VARIANT_RE.search(e)) or len(e.split()) >= 3) for e in entities)
            if is_veh
            else True
        )
        questions = []
        if len(entities) < 2:
            if is_veh:
                questions.append(
                    {
                        "id": "q_entities",
                        "slot": "entities",
                        "prompt": "Which 2 to 4 vehicles (with model year and variant/trim) should be compared?",
                        "multi": False,
                        "chips": [],
                    }
                )
            else:
                questions.append(
                    {
                        "id": "q_entities",
                        "slot": "entities",
                        "prompt": "Which 2 to 4 items or models should be compared?",
                        "multi": False,
                        "chips": [],
                    }
                )
        elif is_veh and not has_yv:
            questions.append(
                {
                    "id": "q_vehicle_year_variant",
                    "slot": "entities",
                    "prompt": "Which model year and trim/variant for each vehicle (e.g. 2024 base vs hybrid)?",
                    "multi": False,
                    "chips": [
                        {"label": "Latest base models", "value": "Just show me", "slot": "entities"},
                    ],
                }
            )
        if (len(entities) < 2 or not has_yv) and not criteria and len(questions) < 2:
            questions.append(
                {
                    "id": "q_criteria",
                    "slot": "criteria",
                    "prompt": "What matters most in the comparison?",
                    "multi": False,
                    "chips": (
                        [
                            {"label": "Price & running cost", "value": "price and fuel economy", "slot": "criteria"},
                            {"label": "Power & reliability", "value": "horsepower and reliability", "slot": "criteria"},
                            {"label": "Safety & cargo space", "value": "safety and cargo space", "slot": "criteria"},
                        ]
                        if is_veh
                        else [
                            {"label": "Price & value", "value": "price and value", "slot": "criteria"},
                            {"label": "Specs & durability", "value": "specs and durability", "slot": "criteria"},
                        ]
                    ),
                }
            )
        readiness = "ask" if questions else "ready"
        slots = {
            "entities": entities,
            "criteria": criteria,
            "is_vehicle": is_veh,
            "vehicle_year_variant_present": has_yv if is_veh else True,
        }
        out = {
            "intent": "comparison",
            "readiness": readiness,
            "confidence": 0.93,
            "noun": "",
            "original_query": raw,
            "search_query": raw,
            "effective_prompt": raw,
            "slots": slots,
            "assumptions": [],
            "questions": questions[:2],
            "just_show_me_label": "Just show me",
            "clarify_outcome": "asked" if readiness == "ask" else "",
            "used_model_classifier": False,
            "is_search_again": is_search_again,
            "clarify_round": 1 if readiness == "ask" else 0,
        }
        if persist_state and db is not None and conversation_id:
            save_conversation_intent_state(
                db,
                conversation_id,
                {
                    "intent": "comparison",
                    "base_query": raw,
                    "noun": "",
                    "slots": slots,
                    "asked_slots": [q["slot"] for q in questions],
                    "pending_clarify": readiness == "ask",
                    "clarify_round": 1 if readiness == "ask" else 0,
                },
            )
        return out

    # 3. Factual question vs shopping guard (Worked Example C vs Examples A/B)
    is_factual = bool(_FACTUAL_DISQUALIFIER_RE.search(raw)) or (
        bool(_FACTUAL_START_RE.search(raw))
        and not _BUDGET_RE.search(raw)
        and not re.search(r"\b(?:buy|shop|size\s+\w+)\b", raw, re.IGNORECASE)
    )
    if is_factual:
        out = {
            "intent": "answer",
            "readiness": "ready",
            "confidence": 0.90,
            "noun": "",
            "original_query": raw,
            "search_query": raw,
            "effective_prompt": raw,
            "slots": {},
            "assumptions": [],
            "questions": [],
            "just_show_me_label": "Just show me",
            "clarify_outcome": "",
            "used_model_classifier": False,
            "is_search_again": is_search_again,
            "clarify_round": 0,
        }
        if persist_state and db is not None and conversation_id:
            save_conversation_intent_state(db, conversation_id, {"intent": "answer", "base_query": raw, "pending_clarify": False})
        return out

    # 4. Non-browsing / utility / chitchat
    if _PERSONAL_QUERY_RE.search(raw):
        return {
            "intent": "other",
            "readiness": "ready",
            "confidence": 0.90,
            "noun": "",
            "original_query": raw,
            "search_query": raw,
            "effective_prompt": raw,
            "slots": {},
            "assumptions": [],
            "questions": [],
            "just_show_me_label": "Just show me",
            "clarify_outcome": "",
            "used_model_classifier": False,
            "is_search_again": is_search_again,
            "clarify_round": 0,
        }

    # 5. Shopping detection (Worked Examples A and B + category queries)
    slots = _extract_shopping_slots(raw)
    noun = _extract_product_noun(raw)
    has_shop_cue = bool(_SHOPPING_ACTION_RE.search(raw))
    has_spec_cue = any(slots.get(k) for k in ("color", "size", "gender", "material", "style_or_use", "budget_amount"))
    looks_short_product = bool(
        noun
        and 1 <= len(raw.split()) <= 5
        and not raw.endswith("?")
        and re.search(
            r"\b(?:hats?|caps?|beanies?|boots?|shoes?|cookware|pans?|skillets?|pots?|"
            r"lanterns?|tents?|backpacks?|keyboards?|mice|headphones?|cameras?|mugs?|jackets?|coats?)\b",
            raw,
            re.IGNORECASE,
        )
    )
    if has_shop_cue or has_spec_cue or looks_short_product:
        has_enough_spec = bool(
            slots.get("budget_amount") is not None
            or slots.get("size")
            or slots.get("color")
            or slots.get("material")
            or slots.get("style_or_use")
        )
        # Broad ask ("Find me some good hats on the internet...", "I need cookware", "good hiking boots") -> ask <=2 slots
        questions = [] if has_enough_spec else _build_shopping_questions(noun, slots)
        readiness = "ask" if questions else "ready"
        search_q = _build_outbound_query(noun, slots, raw)
        out = {
            "intent": "shopping",
            "readiness": readiness,
            "confidence": 0.91 if (has_shop_cue or has_spec_cue) else 0.78,
            "noun": noun,
            "original_query": raw,
            "search_query": search_q,
            "effective_prompt": raw if readiness == "ask" else search_q,
            "slots": slots,
            "assumptions": [],
            "questions": questions[:2],
            "just_show_me_label": "Just show me",
            "clarify_outcome": "asked" if readiness == "ask" else "",
            "used_model_classifier": False,
            "is_search_again": is_search_again,
            "clarify_round": 1 if readiness == "ask" else 0,
        }
        if persist_state and db is not None and conversation_id:
            save_conversation_intent_state(
                db,
                conversation_id,
                {
                    "intent": "shopping",
                    "base_query": raw,
                    "noun": noun,
                    "slots": slots,
                    "asked_slots": [q["slot"] for q in questions],
                    "pending_clarify": readiness == "ask",
                    "clarify_round": 1 if readiness == "ask" else 0,
                },
            )
        return out

    # 6. Ambiguous turn fallback: call lightweight model classifier ONLY if ambiguity remains
    used_model = False
    chosen_intent = "answer" if raw.endswith("?") or len(raw.split()) >= 5 else "other"
    if model_classifier_fn is not None and raw:
        try:
            label = str(model_classifier_fn(raw) or "").strip().lower()
            if label in INTENTS:
                chosen_intent = label
                used_model = True
        except Exception:
            pass

    if chosen_intent == "shopping":
        questions = _build_shopping_questions(noun or raw, slots)
        readiness = "ask" if questions else "ready"
        return {
            "intent": "shopping",
            "readiness": readiness,
            "confidence": 0.68,
            "noun": noun or raw,
            "original_query": raw,
            "search_query": raw,
            "effective_prompt": raw,
            "slots": slots,
            "assumptions": [],
            "questions": questions[:2],
            "just_show_me_label": "Just show me",
            "clarify_outcome": "asked" if readiness == "ask" else "",
            "used_model_classifier": used_model,
            "is_search_again": is_search_again,
            "clarify_round": 1 if readiness == "ask" else 0,
        }

    return {
        "intent": chosen_intent,
        "readiness": "ready",
        "confidence": 0.64 if not used_model else 0.72,
        "noun": "",
        "original_query": raw,
        "search_query": raw,
        "effective_prompt": raw,
        "slots": {},
        "assumptions": [],
        "questions": [],
        "just_show_me_label": "Just show me",
        "clarify_outcome": "",
        "used_model_classifier": used_model,
        "is_search_again": is_search_again,
        "clarify_round": 0,
    }
