"""
v0.47 deterministic, explainable mail importance scoring.

Used by window-restricted mail retrieval (chat context) and the mail summary candidate gate.
The Gemma lane label is only one signal: promotional features (List-Unsubscribe, marketing
sender patterns, bulk/marketing wording) are penalised even when the label is `email`, and
people signals (known contacts, replied-to threads, direct recipient, questions to you) boost.
This never relabels user-visible lanes; it only affects ranking and the reasons shown to the model.
"""
from __future__ import annotations

import json
import math
import re
import time
from typing import Any

_MARKETING_SENDER_RE = re.compile(
    r"(?:^|[._+\-@])(?:no[-_.]?reply|do[-_.]?not[-_.]?reply|newsletters?|news|marketing|promos?|promotions?|"
    r"offers?|deals?|sales?|shop|store|campaigns?|mailer|bulk|e?mailings?|hello|info|team|updates?|notifications?|orders?|billing|receipts?|support|service)"
    r"\d*(?:[._+\-@]|$)",
    re.IGNORECASE,
)
_MARKETING_PHRASE_RE = re.compile(
    r"(?:free\s+shipping|\b\d{1,2}\s?%\s*off\b|\bup\s+to\s+\d{1,2}\s?%|\bsale\b|\bdeals?\b|final\s+hours|last\s+chance|"
    r"expires?\s+(?:in|soon|today|tonight|at\s+midnight)|ends?\s+(?:tonight|today|soon|at\s+midnight)|\bdiscount|"
    r"\bcoupon|promo\s*code|use\s+code|\bvoucher|limited[-\s]time|shop\s+now|buy\s+now|black\s+friday|cyber\s+monday|"
    r"exclusive\s+offer|special\s+offer|don'?t\s+miss|\bunsubscribe\b|view\s+(?:this|it)\s+in\s+(?:your\s+)?browser|"
    r"\b24/[57]\b|gratis\s+versand|rabatt|angebot|gutschein|nur\s+noch\s+heute)",
    re.IGNORECASE,
)
# Listing / alert digests ("8 properties: ...", "new matches", "price alert") are bulk mail.
_ALERT_DIGEST_RE = re.compile(
    r"(?:\b\d+\s+(?:new\s+)?(?:properties|listings|homes|apartments|flats|rooms|matches|jobs|results|offers|deals)\b|"
    r"\bnew\s+(?:matches|listings|properties|jobs)\b|\bprice\s+(?:alert|drop|change)s?\b|\bsaved\s+search\b|"
    r"\bjob\s+alerts?\b|\brecommended\s+for\s+you\b|\bsearch\s+alert\b|\bwohnungen?\s+gefunden\b|\bsuchauftrag\b)",
    re.IGNORECASE,
)
# Transactional mail: important to know about, but not a question to the user.
_TRAVEL_RE = re.compile(
    r"(?:\bitinerar(?:y|ies)\b|\bbooking\s+(?:confirm\w*|details|reference|update|change\w*)|"
    r"\breservation\s+(?:confirm\w*|details|update|change\w*)|\b(?:your|the)\s+(?:booking|reservation|stay|trip|flight)\b|"
    r"\be-?ticket\b|\bboarding\s+pass\b|\bcheck[-\s]?in\b|\bflight\s+(?:\w+\s+)?(?:confirm\w*|delay\w*|cancel\w*|change\w*)|"
    r"\bgate\s+change\b|\b(?:car\s+)?rental\s+(?:return|pick[-\s]?up|confirm\w*|agreement)|\breturn\s+(?:the|your)\s+(?:rental\s+|hire\s+)?(?:car|vehicle)\b|"
    r"\bbuchungsbest\u00e4tigung\b|\breisebest\u00e4tigung\b)",
    re.IGNORECASE,
)
_ORDER_PAY_RE = re.compile(
    r"(?:\border\s+(?:#?\w*\d\w*\s+)?(?:confirm\w*|shipped|dispatched|delivered|has\s+shipped|is\s+on\s+the\s+way)|"
    r"\b(?:out\s+for|attempted)\s+delivery\b|\bdelivery\s+(?:today|tomorrow|update|scheduled|failed|attempt\w*)|"
    r"\byour\s+(?:order|parcel|package|delivery|receipt|invoice|payment|refund)\b|\breceipt\s+for\b|"
    r"\binvoice\s+(?:due|overdue|attached|\#?\d+)|\bpayment\s+(?:due|received|failed|declined|confirm\w*|reminder)|"
    r"\brefund\s+(?:issued|processed)|\brechnung\b|\bzahlung\b|\blieferung\b|\bbestellung\s+(?:best\u00e4tigt|versandt))",
    re.IGNORECASE,
)
# Brand-style display names: "Anna from Rentco", "Rentco Team", "Skyways Itinerary", "Shop Notifications"
_BRAND_DISPLAY_RE = re.compile(
    r"(?:\b(?:from|at|von|bei)\s+[A-Z0-9][\w&.\-]*|"
    r"(?:^|\s)(?:team|itinerary|itineraries|support|notifications?|service|customer\s+(?:care|service)|reservations?|"
    r"bookings?|newsletter|alerts?|updates?|news|info|billing|accounts?|crew|concierge|travel|care|help|hq|official|"
    r"no[-\s]?reply|marketing|deals|offers|shop|store)\s*$)",
    re.IGNORECASE,
)
_ROLE_LOCAL_RE = re.compile(
    r"^(?:reservations?|bookings?|travel|itinerary|alerts?|help|contact|admin|accounts?|care|customer[-_.]?(?:service|care)?|"
    r"members?|concierge|system|mail|web|confirm(?:ation)?s?|tickets?|bounce\w*)\d*(?:[._+\-]|$)",
    re.IGNORECASE,
)
_QUESTION_TO_YOU_RE = re.compile(
    r"(?:\b(?:can|could|would|will)\s+you\b|\bare\s+you\s+(?:able|available|free|ok)|\bdo\s+you\b|"
    r"please\s+(?:confirm|let\s+me\s+know|review|reply|respond|send|approve|check)|let\s+me\s+know|"
    r"\bwhat\s+do\s+you\s+think\b|\bany\s+thoughts\b|\bkannst\s+du\b|\bkönnten\s+sie\b|\bbitte\s+(?:bestätige|antworte))",
    re.IGNORECASE,
)


_SUBJ_PREFIX_RE = re.compile(r"^\s*(?:(?:re|aw|antw|sv|fwd?|wg|ответ|отв)\s*(?:\[\d+\])?\s*:\s*)+", re.IGNORECASE)
_DEADLINE_RE = re.compile(
    r"(?:\b(?:return|drop\s+off|pay|renew|respond|reply|check\s+in|pick\s+up)\s+(?:it\s+)?(?:by|before|until)\b|"
    r"\btime\s+to\s+return\b|\bdue\s+(?:today|tomorrow|by|on|in)\b|\bexpir(?:es|ing|y)\s+(?:on|today|tomorrow|in|soon)\b|"
    r"\b(?:by|before|until)\s+(?:today|tonight|tomorrow|\d{1,2}[:.]\d{2}|\d{1,2}\s*(?:am|pm)\b|"
    r"(?:mon|tues|wednes|thurs|fri|satur|sun)day|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*\s+\d{1,2})|"
    r"\b(?:failed|declined|unsuccessful|overdue|past\s+due|action\s+required)\b|"
    r"\bbis\s+(?:heute|morgen|\d{1,2}[:.]\d{2}|zum)\b|\bfällig\b|\bfehlgeschlagen\b|\bablauf\w*\b|"
    r"\bдо\s+\d{1,2}[:.]\d{2}|\bистека\w*|\bне\s+удалось\b|\bпросроч\w*)",
    re.IGNORECASE,
)
_MEETING_RE = re.compile(
    r"(?:\b(?:meeting|call|appointment|sync|1:1|interview|termin|besprechung|встреч\w*|созвон\w*)\b.{0,60}"
    r"\b(?:today|tomorrow|at\s+\d{1,2}|\d{1,2}[:.]\d{2}|heute|morgen|um\s+\d|сегодня|завтра)|"
    r"\breminder\b.{0,40}\b(?:meeting|call|appointment|termin))",
    re.IGNORECASE,
)


def normalize_subject(subject: str) -> str:
    """Lowercased subject without reply/forward prefixes and extra whitespace."""
    return re.sub(r"\s+", " ", _SUBJ_PREFIX_RE.sub("", str(subject or ""))).strip().lower()


def _addr_list(raw_json: Any) -> list[str]:
    try:
        vals = json.loads(raw_json) if isinstance(raw_json, str) else (raw_json or [])
    except Exception:
        return []
    out: list[str] = []
    for v in vals if isinstance(vals, list) else []:
        if isinstance(v, dict):
            em = str(v.get("email") or v.get("addr") or v.get("address") or "").strip().lower()
        else:
            em_m = re.search(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+", str(v or ""))
            em = em_m.group(0).lower() if em_m else ""
        if em:
            out.append(em)
    return out


def promo_signals(row: dict[str, Any]) -> list[str]:
    """Deterministic promotional/bulk features of a message row (label-independent)."""
    sig: list[str] = []
    if str(row.get("label") or "").strip().lower() == "promotion":
        sig.append("promotion lane")
    if str(row.get("list_unsubscribe") or "").strip() or str(row.get("list_unsubscribe_post") or "").strip():
        sig.append("unsubscribe header")
    from_addr = str(row.get("from_addr") or "").strip().lower()
    local = from_addr.split("@", 1)[0]
    if local and _MARKETING_SENDER_RE.search(local + "@"):
        sig.append("bulk sender address")
    hay = " ".join(
        str(row.get(k) or "")
        for k in ("subject", "snippet", "new_text", "body_text", "_body_head")
    )[:3000]
    phrase_hits = {m.group(0).lower() for m in _MARKETING_PHRASE_RE.finditer(hay)}
    if phrase_hits:
        sig.append("marketing wording")
    if len(phrase_hits) >= 3:
        sig.append("heavy marketing wording")
    if _ALERT_DIGEST_RE.search(" ".join(str(row.get(k) or "") for k in ("subject", "snippet"))[:600]):
        sig.append("listing or alert digest")
    return sig


def _hay(row: dict[str, Any], n: int = 1500) -> str:
    return " ".join(str(row.get(k) or "") for k in ("subject", "snippet", "new_text", "body_text", "_body_head"))[:n]


_TRANSACTIONAL_STRONG_SUBJ_RE = re.compile(
    r"(?:\bconfirm(?:ed|ation)\b|\bitinerar(?:y|ies)\b|\be-?ticket\b|\bboarding\s+pass\b|\bcheck[-\s]?in\b|"
    r"\breceipt\b|\border\s+(?:#?\w*\d\w*\s+)?(?:confirm\w*|shipped|dispatched|delivered)|\bout\s+for\s+delivery\b|"
    r"\bpayment\s+(?:received|due|failed|declined)|\brefund\s+(?:issued|processed))",
    re.IGNORECASE,
)


# Multilingual transactional vocabulary (data, matched as case-insensitive stems inside words).
# "strong" stems mark a subject as transactional even from a plausible person sender.
_TRANSACTIONAL_TERMS: dict[str, dict[str, tuple[str, ...]]] = {
    "travel": {
        "de": ("buchungsbestätigung", "reisebestätigung", "reservierung", "reiseplan", "bordkarte", "mietwagen", "flugbuchung"),
        "ru": ("бронировани", "подтверждение брони", "маршрутная квитанция", "посадочный талон", "авиабилет", "аренда автомобил"),
        "es": ("confirmación de reserva", "tu reserva", "su reserva", "itinerario", "tarjeta de embarque"),
        "fr": ("confirmation de réservation", "votre réservation", "carte d'embarquement", "itinéraire de voyage"),
    },
    "order_payment": {
        "en": ("renewal", "auto-renew", "renew your", "could not renew", "top-up", "top up", "card declined",
               "billing statement", "account balance"),
        "de": ("rechnung", "zahlungsbestätigung", "zahlungserinnerung", "zahlungseingang", "verlängerung", "lieferung",
               "ihre bestellung", "bestellbestätigung", "versandbestätigung", "abbuchung", "lastschrift", "quittung", "gutschrift"),
        "ru": ("автоматическое продление", "продление домена", "продлени", "пополнени", "подтверждение оплаты", "оплат",
               "счёт", "счет на", "счета", "квитанц", "ваш заказ", "заказ №", "доставк", "списани", "платеж", "платёж"),
        "es": ("factura", "confirmación de pago", "pago recibido", "tu pedido", "su pedido", "envío", "renovación", "recibo"),
        "fr": ("facture", "confirmation de paiement", "paiement reçu", "votre commande", "livraison", "renouvellement", "reçu"),
    },
    "strong": {
        "de": ("buchungsbestätigung", "zahlungsbestätigung", "bestellbestätigung", "versandbestätigung", "verlängerung"),
        "ru": ("подтверждение", "продлени", "пополнени", "квитанц"),
        "es": ("confirmación", "renovación"),
        "fr": ("confirmation", "renouvellement"),
    },
}


def _terms_re(kind: str) -> re.Pattern[str]:
    stems = sorted({t for lang in _TRANSACTIONAL_TERMS[kind].values() for t in lang}, key=len, reverse=True)
    return re.compile("|".join(re.escape(t) for t in stems), re.IGNORECASE)


_TRAVEL_INTL_RE = _terms_re("travel")
_ORDER_PAY_INTL_RE = _terms_re("order_payment")
_STRONG_INTL_RE = _terms_re("strong")


def _is_travel(text: str) -> bool:
    return bool(_TRAVEL_RE.search(text) or _TRAVEL_INTL_RE.search(text))


def _is_order_pay(text: str) -> bool:
    return bool(_ORDER_PAY_RE.search(text) or _ORDER_PAY_INTL_RE.search(text))


def transactional_kind(row: dict[str, Any]) -> str:
    """`"booking or travel update"`, `"order or payment update"` or `""` (deterministic, subject-first).
    Applies to brand/role/automated senders and the info lane; a plausible person only with a strongly
    transactional subject (so "photos from the trip" from a friend stays a person's email)."""
    subj = str(row.get("subject") or "")
    label = str(row.get("label") or "email").strip().lower()
    non_person = bool(
        label in ("information", "ping")
        or is_brand_sender(row)
        or str(row.get("list_unsubscribe") or "").strip()
        or str(row.get("auto_submitted") or "").strip().lower() not in ("", "no")
    )
    if not non_person and not (_TRANSACTIONAL_STRONG_SUBJ_RE.search(subj) or _STRONG_INTL_RE.search(subj)):
        return ""
    hay = f"{subj}\n{_hay(row, 1200)}"
    if _is_travel(subj) or (_is_travel(hay) and not _is_order_pay(subj)):
        return "booking or travel update"
    if _is_order_pay(hay):
        return "order or payment update"
    return ""


_DOMAIN_LIKE_NAME_RE = re.compile(r"(?:^\.|[A-Za-z0-9-]\.(?:[a-z]{2,6}|[A-Za-z]{2,6}\b)(?:\s|$))")
_CAMEL_BRAND_RE = re.compile(r"^[A-Z]?[a-z0-9]+(?:[A-Z][a-z0-9]*)+$")
_ALLCAPS_BRAND_RE = re.compile(r"^[A-Z0-9&+.\-]{2,}(?:\s+[A-Z0-9&+.\-]{2,})*$")
_GENERIC_DOMAIN_LABELS = frozenset({"mail", "email", "www", "web", "com", "net", "org", "co", "example", "gmail", "googlemail",
                                    "outlook", "hotmail", "yahoo", "icloud", "proton", "protonmail", "gmx", "web", "mx", "smtp"})


def is_brand_sender(row: dict[str, Any]) -> bool:
    """Brand/role senders: "X from Company", "Company Team/Itinerary/Support", domain-like or brand-token
    display names (".brand", "brand.com", "FlatFinder", "IKEA", name == domain label) and role local parts.
    Person relays ("Name via Platform") stay people."""
    name = str(row.get("from_name") or "").strip().strip('"').strip()
    addr = str(row.get("from_addr") or "").strip().lower()
    local, _, domain = addr.partition("@")
    if name and re.search(r"\bvia\b", name, re.IGNORECASE) and len(name.split()) >= 3:
        return False
    if name:
        if _BRAND_DISPLAY_RE.search(name) or _DOMAIN_LIKE_NAME_RE.search(name):
            return True
        if " " not in name and (_CAMEL_BRAND_RE.match(name) or _ALLCAPS_BRAND_RE.match(name)):
            return True
        if " " in name and _ALLCAPS_BRAND_RE.match(name) and len(name) >= 4:
            return True
        norm_name = re.sub(r"[^0-9a-zа-яё]+", "", name.lower())
        labels = {lb for lb in re.split(r"[.\-]", domain) if lb and lb not in _GENERIC_DOMAIN_LABELS}
        if norm_name and (norm_name in labels or norm_name == re.sub(r"[^0-9a-z]+", "", domain.rsplit(".", 1)[0])):
            return True
    return bool(local and (_ROLE_LOCAL_RE.search(local) or _MARKETING_SENDER_RE.search(local + "@")))


def _is_promo_from_signals(sig: list[str], transactional: str) -> bool:
    if "promotion lane" in sig or "listing or alert digest" in sig:
        return True
    if transactional:
        # Transactional mail often carries an unsubscribe footer; only heavy marketing makes it a promo
        return "heavy marketing wording" in sig
    return len(sig) >= 2


def is_promo_like(row: dict[str, Any]) -> bool:
    """Promo-like: promotion lane, a listing/alert digest, or two or more independent promotional features
    (transactional mail needs heavy marketing wording)."""
    return _is_promo_from_signals(promo_signals(row), transactional_kind(row))


def score_mail_importance(
    row: dict[str, Any],
    *,
    account_emails: set[str] | None = None,
    known_contacts: set[str] | None = None,
    replied_threads: set[str] | None = None,
    contacted_addrs: set[str] | None = None,
    replied_subjects: set[tuple[str, str]] | None = None,
    now_ts: float | None = None,
) -> tuple[float, list[str]]:
    """Return `(score, reasons)`; reasons are short human-readable phrases, most significant first."""
    now = float(now_ts if now_ts is not None else time.time())
    acct = {a.strip().lower() for a in (account_emails or set()) if a}
    contacts = {c.strip().lower() for c in (known_contacts or set()) if c}
    replied = replied_threads or set()
    contacted = {c.strip().lower() for c in (contacted_addrs or set()) if c}
    label = str(row.get("label") or "email").strip().lower()
    from_addr = str(row.get("from_addr") or "").strip().lower()
    body = str(row.get("new_text") or row.get("_body_head") or row.get("body_text") or row.get("snippet") or "")
    subj = str(row.get("subject") or "")

    plus: list[tuple[float, str]] = []
    minus: list[tuple[float, str]] = []

    psig = promo_signals(row)
    trans = "" if label == "promotion" else transactional_kind(row)
    brand = is_brand_sender(row)
    tid = str(row.get("thread_id") or "").strip()
    from_domain = from_addr.partition("@")[2]
    is_reply_subj = bool(_SUBJ_PREFIX_RE.match(subj))
    subj_match = bool(
        is_reply_subj
        and from_domain
        and any(
            ns == normalize_subject(subj) and (d == from_domain or d.endswith("." + from_domain) or from_domain.endswith("." + d))
            for ns, d in (replied_subjects or set())
        )
    )
    in_user_thread = bool((tid and tid in replied) or int(row.get("answered") or 0) == 1 or subj_match)
    # A conversation the user takes part in (support ticket, platform host relay) stays a person even when
    # the display name is a brand token and the text mentions a booking; only digests/promo lane override.
    conversation = bool(
        in_user_thread
        and (is_reply_subj or brand)
        and "listing or alert digest" not in psig
        and "promotion lane" not in psig
        and "heavy marketing wording" not in psig
    )
    if conversation:
        trans = ""
        psig = [p_s for p_s in psig if p_s not in ("bulk sender address", "marketing wording", "unsubscribe header")]
    promo_like = _is_promo_from_signals(psig, trans)
    bulk_features = bool({"unsubscribe header", "listing or alert digest"} & set(psig))
    brand_reply_ok = bool(brand and in_user_thread and not bulk_features and not trans)
    automated = bool(
        (brand and not brand_reply_ok)
        or "unsubscribe header" in psig
        or ("bulk sender address" in psig and not brand_reply_ok)
        or "listing or alert digest" in psig
        or str(row.get("auto_submitted") or "").strip().lower() not in ("", "no")
    )
    if promo_like:
        minus.append((4.0, "promotional (" + ", ".join(psig[:2]) + ")"))
    elif psig and not trans:
        minus.append((1.0, psig[0]))
    if label == "ping" or int(row.get("is_calendar") or 0) == 1:
        minus.append((1.2, "automated ping" if label == "ping" else "calendar notice"))
    elif label == "information" and not trans and not conversation:
        minus.append((0.6, "order/info update"))

    is_person = bool(
        not automated
        and not promo_like
        and not trans
        and (label not in ("ping", "promotion", "information") or (conversation and label == "information"))
    )
    if is_person:
        plus.append((1.0, "from a person"))
    if trans and not promo_like:
        # Important to know, ranked above newsletters/promos and below a person's direct question
        plus.append((1.4, trans))
        if _DEADLINE_RE.search(f"{subj}\n{body[:1500]}") or str(row.get("due_date") or "").strip():
            # Deadline-bearing reminders (return by 18:00, renewal failed) outrank undated confirmations
            plus.append((0.6, "has a deadline"))
    if is_person and _MEETING_RE.search(f"{subj}\n{body[:800]}"):
        plus.append((0.6, "upcoming meeting"))
    if from_addr and from_addr in contacts and not promo_like and not automated:
        plus.append((0.8, "known contact"))
    user_wrote = bool(in_user_thread or (from_addr and from_addr in contacted))
    if user_wrote and not automated:
        plus.append((1.0, "thread you replied to" if in_user_thread else "someone you have written to"))
    to_list = _addr_list(row.get("to_json") or "[]")
    cc_list = _addr_list(row.get("cc_json") or "[]")
    direct_to_you = bool(acct and len(to_list) + len(cc_list) <= 6 and any(a in acct for a in to_list))
    if acct and len(to_list) + len(cc_list) <= 6:
        if direct_to_you:
            plus.append((0.5, "sent directly to you"))
        elif any(a in acct for a in cc_list):
            plus.append((0.25, "cc'd to you"))
    asks_question = bool(
        is_person and ("?" in body[:1500] or _QUESTION_TO_YOU_RE.search(f"{subj}\n{body[:1500]}"))
    )
    if asks_question:
        plus.append((1.2, "asks you a question"))
    # Classifier `needs_reply` only counts for a human writing directly to you in a conversation you are part of
    if int(row.get("needs_reply") or 0) == 1 and is_person and direct_to_you and (user_wrote or asks_question):
        plus.append((1.6, "waiting for your reply"))
    if str(row.get("ask") or "").strip() and is_person:
        plus.append((1.0, "asks you to act"))
    if str(row.get("due_date") or "").strip() and not promo_like and not trans:
        plus.append((0.7, "has a deadline"))
    if not promo_like and not trans:
        try:
            from satz_tools.mail_summary import detect_action_cue

            cue = detect_action_cue(subj, body[:1500])
        except Exception:
            cue = None
        if cue in ("Payment", "Delivery", "Approval", "Deadline", "Change"):
            plus.append((0.6, f"{cue.lower()} notice"))
    if int(row.get("flagged") or 0) == 1:
        plus.append((1.0, "flagged"))
    if int(row.get("seen") or 0) == 0:
        plus.append((0.2, "unread"))

    age_h = max(0.0, (now - float(row.get("date") or now)) / 3600.0)
    recency = 0.3 * math.exp(-age_h / 24.0)
    score = sum(w for w, _ in plus) - sum(w for w, _ in minus) + recency
    ordered = [r for _, r in sorted(plus, key=lambda x: -x[0])] + [r for _, r in sorted(minus, key=lambda x: -x[0])]
    if not ordered:
        ordered = ["recent message"]
    return round(score, 4), ordered


def format_mail_coverage_line(
    *,
    total_in_window: int,
    window: dict[str, Any],
    shown: int,
    mode: str = "importance",
    terms: list[str] | None = None,
    matched: int | None = None,
    threads: int | None = None,
) -> str:
    """`[MAIL: 78 messages in the last 24 hours (Dec 26 14:05 to Dec 27 14:05); showing the 8 most important]`."""
    from satz_search import format_time_window_range

    phrase = str(window.get("phrase") or window.get("label") or "in the selected window").strip()
    rng = format_time_window_range(window)
    n = int(total_in_window or 0)
    head = f"{n} message{'s' if n != 1 else ''} {phrase}" + (f" ({rng})" if rng else "")
    if n == 0:
        return f"[MAIL: 0 messages {phrase}" + (f" ({rng})" if rng else "") + "; there is nothing in this window to rank.]"
    if mode == "search":
        term_txt = ", ".join((terms or [])[:6])
        m_cnt = int(matched if matched is not None else shown)
        if m_cnt == 0:
            return f"[MAIL: {head}; none of them match '{term_txt}'.]"
        return f"[MAIL: {head}; {m_cnt} match '{term_txt}'; showing {min(shown, m_cnt)}, most relevant first]"
    if mode == "search_importance":
        term_txt = ", ".join((terms or [])[:6])
        return f"[MAIL: {head}; {int(matched or shown)} match '{term_txt}'; showing the {shown} most important of those]"
    t_cnt = int(threads) if threads else 0
    if t_cnt and t_cnt < n:
        head = f"{head}, {t_cnt} thread{'s' if t_cnt != 1 else ''}"
        if shown >= t_cnt:
            return f"[MAIL: {head}; showing all {t_cnt} threads, most important first]"
        return f"[MAIL: {head}; showing the {shown} most important threads]"
    if shown >= n:
        return f"[MAIL: {head}; showing all {n}, most important first]"
    return f"[MAIL: {head}; showing the {shown} most important]"
