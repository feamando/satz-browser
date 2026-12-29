from __future__ import annotations

import datetime
import json
import os
import queue
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Callable


LABELS = ["email", "ping", "information", "promotion"]
LABEL_TO_ID = {lbl: idx for idx, lbl in enumerate(LABELS)}
ID_TO_LABEL = {idx: lbl for idx, lbl in enumerate(LABELS)}

CONFIDENCE_THRESHOLD = 0.75
PROMOTION_THRESHOLD = 0.90
MIN_TRAINING_SAMPLES = 50
RETRAIN_THRESHOLD = 20

MAX_SEQ_LENGTH = 256
MAX_MAIL_REGEX_CHARS = 65536
DEFAULT_MESSAGE_BUDGET_SECONDS = 5.0
# v0.46 E10: text handed to the heavy per-message steps (classify incl. local Gemma, extract,
# Brain/passage linking) is capped; parts/FTS still store the full split text.
MAIL_HEAVY_STEP_MAX_CHARS = 16_000
BATCH_SIZE = 16


def _cap_mail_regex_input(text: str | None, limit: int = MAX_MAIL_REGEX_CHARS) -> str:
    """Caps text before regex matching to bound per-message CPU work."""
    if not text:
        return ""
    return text[:limit] if len(text) > limit else text


class _MessageBudgetExceeded(TimeoutError):
    """Internal signal raised when processing a single email exceeds its time budget."""
LEARNING_RATE = 2e-5
NUM_EPOCHS = 3

# Appendix A.2: Ping platform map (sender domain -> platform, parent-domain fallback)
PING_PLATFORM_MAP: dict[str, str] = {
    "linkedin.com": "LinkedIn",
    "slack.com": "Slack",
    "twitter.com": "Twitter",
    "x.com": "X",
    "github.com": "GitHub",
    "discord.com": "Discord",
    "discordapp.com": "Discord",
    "facebook.com": "Facebook",
    "facebookmail.com": "Facebook",
    "instagram.com": "Instagram",
    "notion.so": "Notion",
    "figma.com": "Figma",
    "asana.com": "Asana",
    "trello.com": "Trello",
    "atlassian.com": "Atlassian",
    "atlassian.net": "Atlassian",
    "jira.com": "Jira",
    "whatsapp.com": "WhatsApp",
    "telegram.org": "Telegram",
    "zoom.us": "Zoom",
    "teams.microsoft.com": "Microsoft Teams",
    "microsoft.com": "Microsoft",
    "google.com": "Google",
    "youtube.com": "YouTube",
    "reddit.com": "Reddit",
    "redditmail.com": "Reddit",
    "medium.com": "Medium",
    "pinterest.com": "Pinterest",
    "tiktok.com": "TikTok",
    "snapchat.com": "Snapchat",
    "quora.com": "Quora",
    "stackoverflow.com": "Stack Overflow",
    "bitbucket.org": "Bitbucket",
    "gitlab.com": "GitLab",
    "linear.app": "Linear",
    "xing.com": "XING",
    "meetup.com": "Meetup",
    "calendly.com": "Calendly",
}

# Appendix A.3: Extraction rules
ORDER_NUMBER_PATTERNS = [
    re.compile(r"order\s*#?\s*([A-Z0-9]*\d[A-Z0-9-]{2,})", re.IGNORECASE),
    re.compile(r"order\s+number[:\s#]*([A-Z0-9]*\d[A-Z0-9-]{2,})", re.IGNORECASE),
    re.compile(r"#?(\d{3}-\d{7}-\d{7})"),  # Amazon
    re.compile(r"confirmation\s*#?\s*:?\s*(?=[A-Z0-9-]{6,}\b)([A-Z0-9]*\d[A-Z0-9-]{3,})", re.IGNORECASE),
    re.compile(r"receipt\s+#?\s*(?=[A-Z0-9-]{6,}\b)([A-Z0-9]*\d[A-Z0-9-]{3,})", re.IGNORECASE),
    re.compile(r"bestell(?:nummer|nr\.?)[:\s#]*(?=[A-Z0-9-]{5,}\b)([A-Z0-9]*\d[A-Z0-9-]{3,})", re.IGNORECASE),  # German
    re.compile(r"auftrags(?:nummer|nr\.?)[:\s#]*(?=[A-Z0-9-]{5,}\b)([A-Z0-9]*\d[A-Z0-9-]{3,})", re.IGNORECASE),  # German
]

EXPLICIT_TRACKING_PATTERNS = [
    re.compile(r"(1Z[A-Z0-9]{16})"),  # UPS (case-sensitive)
    re.compile(r"(JJD\d{18})", re.IGNORECASE),  # DHL
    re.compile(r"tracking\s*#?\s*:?\s*(?=[A-Z0-9]{10,}\b)([A-Z0-9]*\d[A-Z0-9]*)", re.IGNORECASE),
    re.compile(r"track(?:ing)?\s+number[:\s#]*(?=[A-Z0-9]{10,}\b)([A-Z0-9]*\d[A-Z0-9]*)", re.IGNORECASE),
    re.compile(r"sendungsnummer[:\s#]*(?=[A-Z0-9]{10,}\b)([A-Z0-9]*\d[A-Z0-9]*)", re.IGNORECASE),  # German
]

BARE_DIGIT_TRACKING_PATTERNS = [
    re.compile(r"(?<![+\d-])\b(\d{20,22})\b(?![\d-])"),
    re.compile(r"(?<![+\d-])\b(\d{12,15})\b(?![\d-])"),
]

TRACKING_NUMBER_PATTERNS = EXPLICIT_TRACKING_PATTERNS + BARE_DIGIT_TRACKING_PATTERNS

SHIPPING_CONTEXT_RE = re.compile(
    r"\b(?:dhl|ups|fedex|hermes|dpd|gls|parcel|paket|delivery|shipment|shipped|order|bestellung|lieferung|sendung|tracking|zugestellt|versandt)\b",
    re.IGNORECASE,
)

PHONE_OR_MEETING_PREFIX_RE = re.compile(
    r"(?:tel|phone|telefon|fax|mobil|mobile|call|dial[\s-]?in|meeting\s+id|conference\s+id|passcode|pin)\s*[:#]?\s*\+?\s*$",
    re.IGNORECASE,
)

TRACKING_URL_PATTERNS = [
    re.compile(r"(https?://\S*(?:track|sendungsverfolgung|piececode|dhl\.de|ups\.com|fedex\.com|myhermes\.de|dpd\.de)\S*)", re.IGNORECASE),
]

MERCHANTS = [
    "Amazon",
    "eBay",
    "Apple",
    "Uber",
    "DoorDash",
    "Walmart",
    "Target",
    "Zalando",
    "Otto",
    "MediaMarkt",
    "IKEA",
    "HelloFresh",
    "Lieferando",
    "DHL",
    "UPS",
    "FedEx",
    "Hermes",
    "DPD",
    "Shopify",
    "Stripe",
    "PayPal",
]

_PAYMENT_PROCESSORS = {
    "stripe",
    "paypal",
    "adyen",
    "klarna",
    "square",
    "paddle",
    "fastspring",
    "braintree",
    "shopify",
}

STATUS_RULES: list[tuple[str, list[str]]] = [
    ("delivered", ["delivered", "zugestellt"]),
    ("out for delivery", ["out for delivery", "in zustellung"]),
    ("shipped", ["shipped", "on its way", "versandt", "unterwegs"]),
    ("cancelled", ["cancelled", "canceled", "storniert"]),
    ("refunded", ["refund", "refunded", "erstattung"]),
    (
        "ordered",
        [
            "order confirmed",
            "bestellbestätigung",
            "thank you for your order",
            "vielen dank für ihre bestellung",
        ],
    ),
    (
        "receipt",
        [
            "your receipt",
            "receipt from",
            "payment receipt",
            "amount paid",
            "payment received",
            "invoice #",
            "rechnungsbeleg",
            "zahlung erhalten",
        ],
    ),
]

VOUCHER_CODE_PATTERNS = [
    re.compile(r"(?:promo\s+code|gutscheincode|rabattcode|coupon\s+code|code|coupon|gutschein)[:\s]+([A-Z0-9-]{4,20})\b", re.IGNORECASE),
    re.compile(r"\buse\s+(?:code\s+)?([A-Z0-9-]{4,20})\s+(?:at|for|to|and)\b", re.IGNORECASE),
]

DISCOUNT_VALUE_PATTERNS = [
    re.compile(r"(\d{1,3}\s?%)\s*(?:off|rabatt|discount)", re.IGNORECASE),
    re.compile(r"save\s+(\d{1,3}%)", re.IGNORECASE),
    re.compile(r"([$€£]\s?\d+(?:[.,]\d{2})?)\s*(?:off|rabatt)", re.IGNORECASE),
    re.compile(r"(\d+(?:[.,]\d{2})?\s?€)\s*(?:off|rabatt)", re.IGNORECASE),
    re.compile(r"\b(\d{1,2}\s?%)\b", re.IGNORECASE),
]

EXPIRY_PATTERNS = [
    re.compile(
        r"(?:valid|expires?|ends?|gültig)\s+(?:until|till|bis|on|through)?\s*:?\s*(\d{4}-\d{2}-\d{2})",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:valid|expires?|ends?|gültig)\s+(?:until|till|bis|on|through)?\s*:?\s*([0-9]{1,2}[./-][0-9]{1,2}(?:[./-][0-9]{2,4})?)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:valid|expires?|ends?|gültig)?\s*(?:until|till|bis|through)\s+([A-ZÄÖÜ][a-zäöüß]+\s+\d{1,2}(?:,?\s*\d{4})?|\d{1,2}\.?\s+[A-ZÄÖÜ][a-zäöüß]+(?:\s+\d{4})?)",
        re.IGNORECASE,
    ),
]

TOTAL_PATTERNS = [
    re.compile(
        r"(?:total|gesamtbetrag|gesamtsumme|summe|amount\s+paid|betrag)[:\s]*((?:[$€£]|EUR|USD|GBP)\s?\d+(?:[.,]\d{2})?|\d+(?:[.,]\d{2})?\s?(?:[$€£]|EUR|USD|GBP))",
        re.IGNORECASE,
    ),
]

REJECTED_CODES = {
    "ORDER",
    "NUMBER",
    "CODE",
    "COUPON",
    "PROMO",
    "HTTPS",
    "HTTP",
    "EMAIL",
    "CLICK",
    "HERE",
    "GUTSCHEIN",
    "GUTSCHEINCODE",
    "RABATT",
    "VALID",
    "UNTIL",
    "TOTAL",
    "TRACKING",
    "STATUS",
    "BESTELLNUMMER",
    "AUFTRAGSNUMMER",
    "SENDUNGSNUMMER",
    "YOUR",
    "THIS",
    "THAT",
    "WITH",
    "FROM",
    "SHOP",
    "FREE",
    "REVIEW",
    "EDITOR",
    "BEFORE",
    "SYSTEM",
    "DOCKER",
    "PYTHON",
    "ONLINE",
    "ORDERS",
    "SHIPPING",
    "ACCOUNT",
    "SUPPORT",
    "CHANGE",
    "UPDATE",
    "POLICY",
    "PRIVACY",
    "SERVER",
    "ACCESS",
    "SOURCE",
    "SAMPLE",
    "VERIFY",
}

# Appendix A.4: Free-mail domains (no organisation entity)
FREE_MAIL_DOMAINS = {
    "gmail.com",
    "googlemail.com",
    "yahoo.com",
    "hotmail.com",
    "outlook.com",
    "live.com",
    "icloud.com",
    "me.com",
    "aol.com",
    "protonmail.com",
    "proton.me",
    "mail.com",
    "yandex.com",
    "gmx.com",
    "gmx.de",
    "gmx.net",
    "web.de",
    "t-online.de",
    "zoho.com",
}

AUTOMATED_LOCAL_PARTS = (
    "noreply",
    "no-reply",
    "donotreply",
    "do-not-reply",
    "notifications",
    "notification",
    "alerts",
    "alert",
    "mailer-daemon",
    "postmaster",
    "bounce",
    "automated",
    "booking",
    "bookings",
    "reservation",
    "reservations",
    "receipt",
    "receipts",
    "billing",
    "newsletter",
    "digest",
)

_AUTOMATED_PLATFORM_DOMAIN_STEMS = (
    "airbnb",
    "booking",
    "stripe",
    "paypal",
    "linkedin",
    "github",
    "gitlab",
    "linear",
    "slack",
    "figma",
    "notion",
    "jira",
    "atlassian",
    "trello",
    "asana",
    "facebookmail",
    "mailchimp",
    "sendgrid",
)


def detect_automated_sender(
    from_name: str,
    from_addr: str,
    list_unsubscribe: str = "",
    auto_submitted: str = "",
    sender_header: str = "",
) -> bool:
    """Checks sender address, automation headers, List-Unsubscribe, and known platform domains."""
    unsub = str(list_unsubscribe or "").strip()
    if unsub:
        return True
    auto_hdr = str(auto_submitted or "").strip().lower()
    if auto_hdr and auto_hdr != "no":
        return True
    addr = str(from_addr or "").strip().lower()
    snd = str(sender_header or "").strip().lower()
    for check_addr in (addr, snd):
        if not check_addr:
            continue
        local = check_addr.split("@", 1)[0].strip("<> ")
        if local in AUTOMATED_LOCAL_PARTS or any(
            local.startswith(p + "+") or local.startswith(p + ".") or local.startswith(p + "-")
            for p in AUTOMATED_LOCAL_PARTS
        ):
            return True
        dom = check_addr.split("@", 1)[1].strip("<> ") if "@" in check_addr else ""
        if dom:
            if match_ping_platform(check_addr):
                return True
            dom_labels = set(dom.split("."))
            if any(stem in dom_labels for stem in _AUTOMATED_PLATFORM_DOMAIN_STEMS):
                return True
    name_low = str(from_name or "").strip().lower()
    if any(tok in name_low for tok in ("no-reply", "noreply", "do not reply", "automated")):
        return True
    return False


def is_valid_extracted_code(code: str) -> bool:
    """
    Validates extracted voucher, order, or tracking codes:
    - Rejects common dictionary words and HTML/URL words.
    - Requires at least one digit OR an explicit multi-segment hyphenated code (`SAVE-NOW`).
    """
    c = (code or "").strip().strip(".,;:!?)(")
    if len(c) < 4:
        return False
    c_up = c.upper()
    if c_up in REJECTED_CODES:
        return False
    has_digit = any(ch.isdigit() for ch in c)
    if has_digit:
        return True
    if "-" in c:
        parts = [p for p in c.split("-") if p]
        return len(parts) >= 2 and all(len(p) >= 2 for p in parts)
    return False


def match_ping_platform(from_addr: str) -> str | None:
    """
    Appendix A.2: Maps sender domain to platform with parent-domain fallback.
    """
    addr = (from_addr or "").strip().lower()
    dom = addr.split("@")[-1] if "@" in addr else addr
    dom = dom.strip("<> ")
    if not dom:
        return None
    if dom in PING_PLATFORM_MAP:
        return PING_PLATFORM_MAP[dom]
    parts = dom.split(".")
    for i in range(1, len(parts) - 1):
        parent = ".".join(parts[i:])
        if parent in PING_PLATFORM_MAP:
            return PING_PLATFORM_MAP[parent]
    return None


CALENDAR_SUBJECT_PREFIX_RE = re.compile(
    r"^\s*(?:(?:re|fw|fwd|aw|wg)\s*:\s*)*"
    r"(?:"
    r"(?:updated\s+)?invitation(?:\s+with\s+note)?|"
    r"canceled\s+event(?:\s+with\s+note)?|cancelled\s+event(?:\s+with\s+note)?|"
    r"(?:accepted|declined|tentative|tentatively\s+accepted|proposed\s+new\s+time)(?:\s+with\s+note)?|"
    r"(?:aktualisierte\s+)?einladung(?:\s+mit\s+hinweis)?|"
    r"abgesagter\s+termin(?:\s+mit\s+hinweis)?|"
    r"angenommen|abgelehnt|vorl[äa]ufig|unter\s+vorbehalt|besprechungseinladung"
    r")\s*:\s*",
    re.IGNORECASE,
)

CALENDAR_RSVP_SUBJECT_PREFIX_RE = re.compile(
    r"^\s*(?:(?:re|fw|fwd|aw|wg)\s*:\s*)*"
    r"(?:accepted|declined|tentative|tentatively\s+accepted|proposed\s+new\s+time|angenommen|abgelehnt|vorl[äa]ufig|unter\s+vorbehalt)\s*:\s*",
    re.IGNORECASE,
)

CALENDAR_SUBJECT_AT_RE = re.compile(
    r"@\s*(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun|Mo|Di|Mi|Do|Fr|Sa|So)\b",
    re.IGNORECASE,
)

CALENDAR_SENDER_RE = re.compile(
    r"(?:calendar-notification@google\.com|(?:^|[<\s])(?:calendar|calendar-noreply|noreply-calendar|termine|invites?)@|@calendar\.google\.com)",
    re.IGNORECASE,
)

CALENDAR_BODY_STRONG_RE = re.compile(
    r"(?:"
    r"calendar\.google\.com/calendar|"
    r"invitation\s+from\s+google\s+calendar|"
    r"this\s+event\s+has\s+been\s+(?:updated|canceled|cancelled)|"
    r"you\s+have\s+been\s+invited\s+to\s+the\s+following\s+event|"
    r"has\s+(?:accepted|declined|tentatively\s+accepted)\s+this\s+invitation|"
    r"hat\s+diese\s+einladung\s+(?:angenommen|abgelehnt|vorl[äa]ufig\s+zugesagt)|"
    r"view\s+all\s+guest\s+info|"
    r"going\?\s*(?:yes|no|maybe)"
    r")",
    re.IGNORECASE,
)

CALENDAR_BODY_SUPPORT_RE = re.compile(
    r"(?:"
    r"(?:^|\n)\s*(?:when|where|organizer|who|required|optional|wann|wo|organisator|erforderlich)\s*:\s*\S|"
    r"meet\.google\.com/|teams\.microsoft\.com/l/meetup-join|zoom\.us/j/|"
    r"more\s+options|changed\s*:\s*(?:time|location|title|guests|description)"
    r")",
    re.IGNORECASE,
)


def detect_calendar_notification(
    from_addr: str = "",
    subject: str = "",
    body_text: str = "",
    *,
    sender_header: str = "",
    has_calendar_part: bool = False,
    is_calendar_mime: bool = False,
) -> str | None:
    """
    Detects calendar invites, updates, cancellations, and RSVPs (Google Calendar,
    Outlook/Exchange, Apple Calendar) even when `From:` carries the organizer or
    attendee's email address rather than `calendar-notification@google.com`.
    Returns a ping platform name (`"Google Calendar"`, `"Microsoft Calendar"`, or
    `"Calendar"`), or `None` when not a calendar notification.
    """
    hdr_str = f"{from_addr or ''} {sender_header or ''}".strip().lower()
    subj_str = (subject or "").strip()
    body_snip = (body_text or "")[:3000]
    body_low = body_snip.lower()

    is_cal = False
    if is_calendar_mime or CALENDAR_SENDER_RE.search(hdr_str):
        is_cal = True
    elif CALENDAR_BODY_STRONG_RE.search(body_snip):
        is_cal = True
    elif has_calendar_part and (
        CALENDAR_SUBJECT_PREFIX_RE.match(subj_str)
        or CALENDAR_BODY_SUPPORT_RE.search(body_snip)
        or not body_snip.strip()
    ):
        is_cal = True
    elif CALENDAR_SUBJECT_PREFIX_RE.match(subj_str) and (
        CALENDAR_SUBJECT_AT_RE.search(subj_str)
        or CALENDAR_BODY_SUPPORT_RE.search(body_snip)
        or (CALENDAR_RSVP_SUBJECT_PREFIX_RE.match(subj_str) and not body_snip.strip())
        or any(
            d in hdr_str
            for d in ("google.com", "outlook.com", "microsoft.com", "office365.com", "icloud.com", "calendly.com")
        )
    ):
        is_cal = True

    if not is_cal:
        return None

    if (
        "google.com" in hdr_str
        or "calendar.google.com" in body_low
        or "google calendar" in body_low
        or CALENDAR_SUBJECT_AT_RE.search(subj_str)
    ):
        return "Google Calendar"
    if any(k in hdr_str or k in body_low for k in ("outlook.com", "microsoft.com", "office365.com", "teams.microsoft.com")):
        return "Microsoft Calendar"
    return "Calendar"


# ── Section 4.5.2: Split into `new`, `quote`, `signature`, `footer` (EN & DE) ──

QUOTE_HEADER_LINE_RE = re.compile(
    r"^(?:"
    r"On\s+.+?\bwrote:\s*$|"
    r"Am\s+.+?\bschrieb\s+.+?:\s*$|"
    r"-{2,}\s*(?:Original Message|Ursprüngliche Nachricht|Forwarded message|Weitergeleitete Nachricht)\s*-{2,}|"
    r"_{5,}\s*$|"
    r"(?:From|Von):\s+.+"
    r")",
    re.IGNORECASE,
)

SECOND_HEADER_FOLLOWUP_RE = re.compile(
    r"^(?:Sent|Gesendet|Date|Datum|To|An|Subject|Betreff):\s+",
    re.IGNORECASE,
)

SIGNATURE_CLOSING_RE = re.compile(
    r"^(?:"
    r"Best(?:\s+regards|\s+wishes)?|"
    r"Kind\s+regards|Warm\s+regards|Regards|"
    r"Many\s+thanks|Thanks(?:\s+a\s+lot|\s+so\s+much|\s+again)?|Thank\s+you|"
    r"Cheers|Sincerely|Yours(?:\s+truly|\s+sincerely)?|"
    r"Viele\s+Grüße|Beste\s+Grüße|Mit\s+freundlichen\s+Grüßen|"
    r"Herzliche\s+Grüße|Liebe\s+Grüße|Schöne\s+Grüße|"
    r"Freundliche\s+Grüße|LG|VG|MfG"
    r")\b[,!.]?\s*$",
    re.IGNORECASE,
)

DEVICE_SIG_RE = re.compile(
    r"^(?:"
    r"Sent\s+from\s+my\s+(?:iPhone|iPad|Galaxy|Android|BlackBerry).*|"
    r"Von\s+meinem\s+(?:iPhone|iPad|Galaxy|Samsung|Smartphone)\s+gesendet.*|"
    r"Get\s+Outlook\s+for\s+(?:iOS|Android).*"
    r")$",
    re.IGNORECASE,
)

FOOTER_LINE_RE = re.compile(
    r"(?:"
    r"\bunsubscribe\b|\babmelden\b|\bnewsletter\s+abbestellen\b|"
    r"\bview\s+in\s+browser\b|\bim\s+browser\s+ansehen\b|"
    r"\bprivacy\s+policy\b|\bdatenschutzerklärung\b|\bdatenschutz\b|"
    r"\bimpressum\b|\bmanage\s+preferences\b|\beinstellungen\s+verwalten\b|"
    r"\byou\s+are\s+receiving\s+this\s+email\s+because\b|"
    r"\bsie\s+erhalten\s+diese\s+e-mail\b|"
    r"\bhandelsregister\b|\bregistergericht\b|\bust-idnr\b"
    r")",
    re.IGNORECASE,
)

GREETING_LINE_RE = re.compile(
    r"^\s*(?:Hi|Hello|Dear|Hey|Good\s+(?:morning|afternoon|evening)|Hallo|Guten\s+Tag|Liebe[r]?|Sehr\s+geehrte[r]?|Moin)\b",
    re.IGNORECASE,
)


def extract_html_quote_blocks(raw_html: str) -> tuple[str, str]:
    """
    Extracts Gmail (`div.gmail_quote`) and Outlook (`div#divRplyFwdMsg`, `#appendonsend`)
    quote blocks from HTML when present.
    Returns `(html_without_quotes, extracted_quote_text)`.
    """
    if not raw_html:
        return "", ""
    from satz_mail import strip_html_tags

    quote_chunks: list[str] = []
    cleaned = _cap_mail_regex_input(raw_html)
    patterns = [
        re.compile(r'(<div\b[^>]*class=["\'][^"\']*gmail_quote[^"\']*["\'][^>]*>.*)', re.IGNORECASE | re.DOTALL),
        re.compile(r'(<div\b[^>]*id=["\'](?:divRplyFwdMsg|appendonsend)["\'][^>]*>.*)', re.IGNORECASE | re.DOTALL),
    ]
    for pat in patterns:
        m = pat.search(cleaned)
        if m:
            q_html = m.group(1)
            q_txt = strip_html_tags(q_html)
            if q_txt:
                quote_chunks.append(q_txt)
            cleaned = cleaned[: m.start(1)]
    return cleaned, "\n\n".join(quote_chunks).strip()


def split_email_parts(
    body_text: str,
    raw_html: str | None = None,
    gemma_split_fn: Callable[[str], int | None] | None = None,
) -> dict[str, str]:
    """
    Section 4.5.2 (M12): Splits an email into `new`, `quote`, `signature`, `footer`
    supporting English and German rules, Gmail/Outlook HTML reply containers,
    and Gemma fallback for ambiguous >4,000-character bodies with a second greeting.
    """
    html_quote = ""
    working_text = _cap_mail_regex_input(body_text).replace("\r\n", "\n").replace("\r", "\n")

    if raw_html:
        capped_raw_html = _cap_mail_regex_input(raw_html)
        if "gmail_quote" in capped_raw_html or "divRplyFwdMsg" in capped_raw_html or "appendonsend" in capped_raw_html:
            from satz_mail import strip_html_tags

            cleaned_html, html_quote = extract_html_quote_blocks(capped_raw_html)
            if html_quote:
                stripped_main = strip_html_tags(cleaned_html)
                if stripped_main:
                    working_text = _cap_mail_regex_input(stripped_main)

    raw_lines = working_text.split("\n")

    # Join wrapped "On ... \n wrote:" or "Am ... \n schrieb ...:" lines
    lines: list[str] = []
    i = 0
    while i < len(raw_lines):
        cur = raw_lines[i]
        if (
            i + 1 < len(raw_lines)
            and re.match(r"^\s*(?:On|Am)\s+.+$", cur)
            and not cur.rstrip().endswith(":")
            and re.search(r"\b(?:wrote|schrieb)\b.*:\s*$", raw_lines[i + 1], re.IGNORECASE)
        ):
            lines.append(cur.rstrip() + " " + raw_lines[i + 1].lstrip())
            i += 2
            continue
        lines.append(cur)
        i += 1

    # 1. Separate Quote block and `>` quoted lines
    pre_quote_lines: list[str] = []
    quote_lines: list[str] = []
    in_quote_block = False

    idx = 0
    while idx < len(lines):
        ln = lines[idx]
        stripped = ln.strip()

        if in_quote_block:
            quote_lines.append(ln)
            idx += 1
            continue

        # Check `From:` / `Von:` header block (requires follow-up Sent/To/Subject within next 4 lines)
        if re.match(r"^(?:From|Von):\s+.+", stripped, re.IGNORECASE):
            lookahead = [lines[j].strip() for j in range(idx + 1, min(len(lines), idx + 5))]
            if any(SECOND_HEADER_FOLLOWUP_RE.match(la) for la in lookahead):
                in_quote_block = True
                quote_lines.append(ln)
                idx += 1
                continue

        if QUOTE_HEADER_LINE_RE.match(stripped) and not re.match(r"^(?:From|Von):", stripped, re.IGNORECASE):
            in_quote_block = True
            quote_lines.append(ln)
            idx += 1
            continue

        if stripped.startswith(">"):
            quote_lines.append(ln)
            idx += 1
            continue

        pre_quote_lines.append(ln)
        idx += 1

    # Ambiguous long body check (> 4,000 chars, no quote found yet, contains a second greeting)
    joined_pre_quote = "\n".join(pre_quote_lines)
    if not quote_lines and not html_quote and len(joined_pre_quote) > 4000:
        greeting_indices = [
            li for li, line_val in enumerate(pre_quote_lines) if GREETING_LINE_RE.match(line_val.strip())
        ]
        if len(greeting_indices) >= 2:
            split_line_idx: int | None = None
            if gemma_split_fn is not None:
                try:
                    split_line_idx = gemma_split_fn(joined_pre_quote)
                except Exception:
                    split_line_idx = None
            if split_line_idx is None or not (0 < split_line_idx < len(pre_quote_lines)):
                split_line_idx = greeting_indices[1]
            quote_lines = pre_quote_lines[split_line_idx:]
            pre_quote_lines = pre_quote_lines[:split_line_idx]

    if html_quote:
        if quote_lines:
            quote_lines.append(html_quote)
        else:
            quote_lines = [html_quote]

    # 2. Separate Footer block from `pre_quote_lines`
    # Scan from the bottom or first footer block after the opening body line
    footer_start: int | None = None
    for li, ln in enumerate(pre_quote_lines):
        if li > 0 and FOOTER_LINE_RE.search(ln):
            # Treat from this line onward as footer
            footer_start = li
            break

    if footer_start is not None:
        footer_lines = pre_quote_lines[footer_start:]
        body_and_sig_lines = pre_quote_lines[:footer_start]
    else:
        footer_lines = []
        body_and_sig_lines = pre_quote_lines

    # Trim trailing blank lines on body_and_sig_lines
    while body_and_sig_lines and not body_and_sig_lines[-1].strip():
        body_and_sig_lines.pop()

    # 3. Separate Signature from the tail of `body_and_sig_lines`
    sig_start: int | None = None
    n_lines = len(body_and_sig_lines)
    search_floor = max(0, n_lines - 10)

    for li in range(search_floor, n_lines):
        s_ln = body_and_sig_lines[li].strip()
        if body_and_sig_lines[li] == "-- " or s_ln == "--":
            sig_start = li
            break
        if DEVICE_SIG_RE.match(s_ln):
            sig_start = li
            break
        if SIGNATURE_CLOSING_RE.match(s_ln):
            tail = [x.strip() for x in body_and_sig_lines[li + 1 :] if x.strip()]
            if len(tail) <= 8 and all(len(x) <= 95 for x in tail):
                sig_start = li
                break

    if sig_start is not None:
        sig_lines = body_and_sig_lines[sig_start:]
        new_lines = body_and_sig_lines[:sig_start]
    else:
        sig_lines = []
        new_lines = body_and_sig_lines

    new_text = "\n".join(new_lines).strip()
    quote_text = "\n".join(quote_lines).strip()
    sig_text = "\n".join(sig_lines).strip()
    footer_text = "\n".join(footer_lines).strip()

    return {
        "new": new_text,
        "quote": quote_text,
        "signature": sig_text,
        "footer": footer_text,
    }


def extract_signature_metadata(signature_text: str) -> dict[str, str]:
    """
    Section 4.5.2 & 4.5.5: Extracts `role`, `company`, and `phone` from signature lines.
    """
    if not signature_text:
        return {}
    signature_text = _cap_mail_regex_input(signature_text)
    meta: dict[str, str] = {}
    phone_m = re.search(r"(?:tel\.?|phone|mobil|mobile|fon|t)?[:\s]*(\+?\d[\d\s().\-/]{7,}\d)", signature_text, re.IGNORECASE)
    if phone_m:
        meta["phone"] = re.sub(r"\s+", " ", phone_m.group(1)).strip()

    lines = [
        ln.strip()
        for ln in signature_text.splitlines()
        if ln.strip()
        and ln.strip() != "--"
        and not SIGNATURE_CLOSING_RE.match(ln.strip())
        and not DEVICE_SIG_RE.match(ln.strip())
    ]

    role_keywords = (
        "vp",
        "director",
        "manager",
        "engineer",
        "developer",
        "founder",
        "ceo",
        "cto",
        "cpo",
        "head of",
        "lead",
        "designer",
        "consultant",
        "partner",
        "professor",
        "geschäftsführer",
        "leiter",
        "entwickler",
        "berater",
    )
    for ln in lines[:5]:
        ln_low = ln.lower()
        if "@" in ln or "http://" in ln_low or "https://" in ln_low:
            continue
        if " | " in ln or " · " in ln or " at " in ln_low or " bei " in ln_low:
            sep_parts = re.split(r"\s+(?:\||·|at|bei|-)\s+", ln, maxsplit=1, flags=re.IGNORECASE)
            if len(sep_parts) == 2:
                meta.setdefault("role", sep_parts[0].strip())
                meta.setdefault("company", sep_parts[1].strip())
                continue
        if any(rk in ln_low for rk in role_keywords) and "role" not in meta:
            meta["role"] = ln
        elif any(corp in ln for corp in ("GmbH", "AG", "Inc", "Ltd", "LLC", "SE", "Corp", "UG")) and "company" not in meta:
            meta["company"] = ln

    return meta


# ── Section 4.5.4 & Appendix A.3: Rule-Based + Hertz Extraction ──────────

def extract_information_fields(
    subject: str,
    from_name: str,
    from_addr: str,
    new_text: str,
    reader_fn: Callable[[str, str], tuple[str, float]] | None = None,
) -> dict[str, tuple[str, str, float]]:
    """
    Returns `{field: (value, source, confidence)}` for `information` emails:
    `order_number`, `tracking_number`, `tracking_url`, `merchant`, `status`, `total`.
    Calls `reader_fn` (Hertz) if `order_number` or `status` is missing, accepting confidence >= 0.6.
    """
    combined = _cap_mail_regex_input(f"{subject}\n{new_text}".strip())
    out: dict[str, tuple[str, str, float]] = {}

    # 1. Order number
    for pat in ORDER_NUMBER_PATTERNS:
        for m in pat.finditer(combined):
            cand = m.group(1).strip().strip(".,;:!?)(")
            if is_valid_extracted_code(cand):
                out["order_number"] = (cand, "rule", 1.0)
                break
        if "order_number" in out:
            break

    # 2. Tracking number
    for pat in EXPLICIT_TRACKING_PATTERNS:
        for m in pat.finditer(combined):
            cand = m.group(1).strip().strip(".,;:!?)(")
            if is_valid_extracted_code(cand) and cand != out.get("order_number", ("", "", 0.0))[0]:
                out["tracking_number"] = (cand, "rule", 1.0)
                break
        if "tracking_number" in out:
            break
    if "tracking_number" not in out:
        for pat in BARE_DIGIT_TRACKING_PATTERNS:
            for m in pat.finditer(combined):
                line_start = combined.rfind("\n", 0, m.start()) + 1
                prefix = combined[line_start : m.start()]
                if PHONE_OR_MEETING_PREFIX_RE.search(prefix):
                    continue
                cand = m.group(1).strip().strip(".,;:!?)(")
                if is_valid_extracted_code(cand) and cand != out.get("order_number", ("", "", 0.0))[0]:
                    out["tracking_number"] = (cand, "rule", 1.0)
                    break
            if "tracking_number" in out:
                break

    # 3. Tracking URL
    for pat in TRACKING_URL_PATTERNS:
        m = pat.search(combined)
        if m:
            out["tracking_url"] = (m.group(1).rstrip(").,;\"'>"), "rule", 1.0)
            break

    # 4. Merchant (explicit seller phrase -> cleaned sender display name -> non-processor MERCHANTS -> domain -> processor fallback)
    haystack_merchant = f"{from_name} {from_addr} {subject} {new_text[:600]}"
    explicit_seller_m = re.search(
        r"(?:your\s+receipt\s+from|receipt\s+from|payment\s+to|statement\s+from)\s+([A-Z][A-Za-z0-9.&' -]{1,40}?)(?:\s+#|\s*$|\s*\(|\n|\.|,|!)",
        f"{subject}\n{new_text[:400]}",
    )
    if explicit_seller_m:
        cand_seller = explicit_seller_m.group(1).strip()
        if cand_seller and cand_seller.lower() not in _PAYMENT_PROCESSORS:
            out["merchant"] = (cand_seller, "rule", 1.0)

    if "merchant" not in out and from_name:
        cleaned_sender_name = re.sub(
            r"\s*\((?:via\s+[^)]+|powered\s+by\s+[^)]+)\)\s*",
            "",
            from_name.strip(),
            flags=re.IGNORECASE,
        )
        cleaned_sender_name = re.sub(
            r"\s+(?:via\s+(?:Stripe|PayPal|Shopify|Adyen|Klarna|Square))\s*$",
            "",
            cleaned_sender_name,
            flags=re.IGNORECASE,
        ).strip()
        if cleaned_sender_name and cleaned_sender_name.lower() not in _PAYMENT_PROCESSORS and not any(
            tok in cleaned_sender_name.lower() for tok in ("receipts", "noreply", "no-reply")
        ):
            out["merchant"] = (cleaned_sender_name, "rule", 0.95)

    if "merchant" not in out:
        for merch in MERCHANTS:
            if merch.lower() in _PAYMENT_PROCESSORS:
                continue
            if re.search(rf"\b{re.escape(merch)}\b", haystack_merchant, re.IGNORECASE):
                out["merchant"] = (merch, "rule", 1.0)
                break

    if "merchant" not in out and "@" in str(from_addr or ""):
        addr_dom = str(from_addr).strip().lower().split("@")[-1].strip("<> ")
        if addr_dom and addr_dom not in FREE_MAIL_DOMAINS:
            dom_stem = addr_dom.split(".", 1)[0]
            if dom_stem and dom_stem not in _PAYMENT_PROCESSORS and len(dom_stem) >= 2:
                out["merchant"] = (dom_stem.capitalize(), "rule", 0.8)

    if "merchant" not in out:
        for merch in MERCHANTS:
            if re.search(rf"\b{re.escape(merch)}\b", haystack_merchant, re.IGNORECASE):
                out["merchant"] = (merch, "rule", 0.85)
                break
    if "merchant" not in out and from_name:
        out["merchant"] = (from_name.strip(), "rule", 0.8)

    # 5. Delivery status
    comb_low = combined.lower()
    for status_name, keywords in STATUS_RULES:
        if any(kw in comb_low for kw in keywords):
            out["status"] = (status_name, "rule", 1.0)
            break

    # 6. Total
    for pat in TOTAL_PATTERNS:
        m = pat.search(combined)
        if m:
            out["total"] = (m.group(1).strip(), "rule", 1.0)
            break

    if "status" not in out and "total" in out and "tracking_number" not in out and "tracking_url" not in out:
        out["status"] = ("receipt", "rule", 0.9)

    # 7. Hertz fallback for missing order_number or status (confidence >= 0.6)
    if reader_fn is not None and new_text.strip():
        if "order_number" not in out:
            try:
                ans, conf = reader_fn("What is the order number?", new_text)
                clean_ans = ans.strip().strip(".,;:")
                if conf >= 0.6 and is_valid_extracted_code(clean_ans):
                    out["order_number"] = (clean_ans, "hertz", float(conf))
            except Exception:
                pass
        if "status" not in out:
            try:
                ans, conf = reader_fn("What is the delivery status?", new_text)
                ans_low = ans.lower()
                if conf >= 0.6:
                    for status_name, keywords in STATUS_RULES:
                        if status_name in ans_low or any(kw in ans_low for kw in keywords):
                            out["status"] = (status_name, "hertz", float(conf))
                            break
            except Exception:
                pass

    return out


def extract_promotion_fields(
    subject: str,
    from_name: str,
    from_addr: str,
    new_text: str,
    reader_fn: Callable[[str, str], tuple[str, float]] | None = None,
) -> dict[str, tuple[str, str, float]]:
    """
    Returns `{field: (value, source, confidence)}` for `promotion` emails:
    `voucher_code`, `discount_value`, `expiry`, `company`.
    Calls `reader_fn` (Hertz) if `expiry` is missing, accepting confidence >= 0.6.
    """
    combined = _cap_mail_regex_input(f"{subject}\n{new_text}".strip())
    out: dict[str, tuple[str, str, float]] = {}

    for pat in VOUCHER_CODE_PATTERNS:
        for m in pat.finditer(combined):
            cand = m.group(1).strip().strip(".,;:!?)(")
            if cand == cand.lower():
                continue
            if is_valid_extracted_code(cand):
                out["voucher_code"] = (cand.upper(), "rule", 1.0)
                break
        if "voucher_code" in out:
            break

    for pat in DISCOUNT_VALUE_PATTERNS:
        m = pat.search(combined)
        if m:
            out["discount_value"] = (re.sub(r"\s+", "", m.group(1)), "rule", 1.0)
            break

    for pat in EXPIRY_PATTERNS:
        m = pat.search(combined)
        if m:
            raw_exp = m.group(1).strip().rstrip(".,;")
            norm_exp = raw_exp
            m_dmy = re.match(r"^(\d{1,2})[./-](\d{1,2})[./-](\d{4})$", raw_exp)
            if m_dmy:
                d_val, m_val, y_val = int(m_dmy.group(1)), int(m_dmy.group(2)), int(m_dmy.group(3))
                if 1 <= m_val <= 12 and 1 <= d_val <= 31:
                    norm_exp = f"{y_val:04d}-{m_val:02d}-{d_val:02d}"
            out["expiry"] = (norm_exp, "rule", 1.0)
            break

    haystack_comp = f"{from_name} {from_addr} {subject}"
    for merch in MERCHANTS:
        if re.search(rf"\b{re.escape(merch)}\b", haystack_comp, re.IGNORECASE):
            out["company"] = (merch, "rule", 1.0)
            break
    if "company" not in out:
        if from_name:
            out["company"] = (from_name.strip(), "rule", 0.9)
        elif "@" in from_addr:
            dom = from_addr.split("@")[-1].split(".")[0].capitalize()
            out["company"] = (dom, "rule", 0.7)

    if "expiry" not in out and reader_fn is not None and new_text.strip():
        try:
            ans, conf = reader_fn("Until when is the offer valid?", new_text)
            if conf >= 0.6 and ans.strip():
                out["expiry"] = (ans.strip()[:40], "hertz", float(conf))
        except Exception:
            pass

    return out


def detect_email_action_heuristic(
    subject: str,
    new_text: str,
    *,
    borderline_fn: Callable[[str, str], bool] | None = None,
) -> dict[str, Any]:
    """
    Deterministic fallback for `{needs_reply, due_date, ask}` when Gemma is not loaded.
    Ignores URLs (`https://...`), rhetorical/footer questions, and returns a cleaned ask.
    Calls `borderline_fn` (when a local LLM is already loaded) on borderline imperatives only.
    """
    import satz_text_clean as stc

    capped_new_text = _cap_mail_regex_input(new_text)
    combined = _cap_mail_regex_input(f"{subject}\n{capped_new_text}".strip())
    needs_reply, ask_line, is_borderline = stc.extract_clean_human_ask(subject, capped_new_text)
    if needs_reply and is_borderline and borderline_fn is not None:
        try:
            if not bool(borderline_fn(subject, new_text)):
                needs_reply = False
                ask_line = ""
        except Exception:
            pass

    due_date: str | None = None
    iso_m = re.search(r"\b(202\d-\d{2}-\d{2})\b", stc.strip_urls_for_action_check(combined))
    if iso_m:
        due_date = iso_m.group(1)

    return {
        "needs_reply": bool(needs_reply),
        "due_date": due_date,
        "ask": ask_line if needs_reply else "",
    }


def apply_classification_thresholds(pred_label: str, confidence: float) -> tuple[str, bool]:
    """
    Section 4.5.3:
    - Accept model label if confidence >= 0.75.
    - Exception for `promotion`: require >= 0.90, otherwise label `email`!
    Returns `(accepted_label, accepted_from_model)`.
    """
    lbl = (pred_label or "").strip().lower()
    if lbl not in LABELS:
        return "email", False
    conf = float(confidence or 0.0)
    if lbl == "promotion":
        if conf >= PROMOTION_THRESHOLD:
            return "promotion", True
        if conf >= CONFIDENCE_THRESHOLD:
            # Unsure promotion (0.75 <= conf < 0.90) stays in the inbox as `email`!
            return "email", True
        return "email", False
    if conf >= CONFIDENCE_THRESHOLD:
        return lbl, True
    return "email", False


class _TimedBrainUpserts:
    """Thin proxy that times `upsert_entity` calls for brain_link diagnostics; everything else passes through."""

    def __init__(self, brain: Any, stats: dict[str, Any]) -> None:
        self._brain = brain
        self._stats = stats

    def upsert_entity(self, *args: Any, **kwargs: Any) -> Any:
        t0 = time.monotonic()
        try:
            return self._brain.upsert_entity(*args, **kwargs)
        finally:
            ms = (time.monotonic() - t0) * 1000.0
            self._stats["upserts"] += 1
            self._stats["upsert_ms_total"] += ms
            if ms > self._stats["upsert_ms_max"]:
                self._stats["upsert_ms_max"] = ms

    def __getattr__(self, name: str) -> Any:
        return getattr(self._brain, name)


class SatzMailPipeline:
    """
    Section 4.5 (M12): Background mail processing pipeline:
    1. Parse & Split (`new`, `quote`, `signature`, `footer`)
    2. 4-label Classifier (`email`, `ping`, `information`, `promotion`) with Gemma cold-start,
       training at >= 50 samples, retraining after 20 corrections, and 0.90 promotion threshold.
    3. Rule + Hertz extraction & Gemma action extraction.
    4. Brain entity linking (`person` only after reply or >= 2 `email` messages, `organization`,
       `order`, `promotion`) and Planck `Store` passage indexing.
    """

    def __init__(
        self,
        runtime: Any,
        mail_manager: Any,
        gemma_label_fn: Callable[[str, str, str, str], str] | None = None,
        model_predict_fn: Callable[[str], tuple[str, float]] | None = None,
        trainer_fn: Callable[[list[tuple[str, str]], Path, str], None] | None = None,
        start_worker: bool = True,
    ) -> None:
        self.runtime = runtime
        self.mail = mail_manager
        self.gemma_label_fn = gemma_label_fn
        self.model_predict_fn = model_predict_fn
        self.trainer_fn = trainer_fn
        self.auto_wake = start_worker

        self.lock = threading.RLock()
        self._queue: list[Any] = []
        self._translation_queue: list[dict[str, Any]] = []
        self._sync_batches: dict[str, dict[str, Any]] = {}
        self._wake_event = threading.Event()
        self.processing_done = 0
        self.processing_total = 0
        self.translating_done = 0
        self.translating_total = 0
        self.is_processing = False
        self.model_version = "cold"
        self.last_retrain_at = 0.0

        self._distilbert_tok: Any = None
        self._distilbert_model: Any = None
        self._loaded_model_dir: Path | None = None
        self._model_load_lock = threading.Lock()
        self._load_active_model_if_exists(load_weights=False)

        self._stop_event = threading.Event()
        self._worker_thread: threading.Thread | None = None
        if start_worker:
            self._worker_thread = threading.Thread(
                target=self._pipeline_worker_loop,
                daemon=True,
                name="satz-mail-pipeline",
            )
            self._worker_thread.start()

    def stop_worker(self) -> None:
        self.auto_wake = False
        self._stop_event.set()
        self._wake_event.set()
        if self._worker_thread is not None and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=2.0)

    def _active_model_dir(self) -> Path:
        db_path = self.mail._current_mail_db_path()
        return db_path.parent / "mail_model" / "active"

    def _load_active_model_if_exists(self, load_weights: bool = False) -> None:
        mdir = self._active_model_dir()
        if self._loaded_model_dir is not None and self._loaded_model_dir != mdir:
            self._distilbert_tok = None
            self._distilbert_model = None
            self._loaded_model_dir = None

        vfile = mdir / "version.txt"
        if vfile.exists():
            try:
                self.model_version = vfile.read_text(encoding="utf-8").strip() or "v1"
            except Exception:
                self.model_version = "v1"
            if load_weights:
                self._ensure_active_model_loaded()
        else:
            self.model_version = "cold"
            self._distilbert_tok = None
            self._distilbert_model = None
            self._loaded_model_dir = None

    def _ensure_active_model_loaded(self) -> None:
        """Lazily loads DistilBERT classifier weights onto CPU on first inference."""
        mdir = self._active_model_dir()
        with self._model_load_lock:
            if (
                self._loaded_model_dir == mdir
                and self._distilbert_model is not None
                and self._distilbert_tok is not None
            ):
                return
            if not (mdir / "version.txt").exists() or not (mdir / "config.json").exists():
                return
            try:
                from satz_local_models import build_safe_from_pretrained_kwargs
                from transformers import AutoModelForSequenceClassification, AutoTokenizer

                self._distilbert_tok = AutoTokenizer.from_pretrained(str(mdir), trust_remote_code=False)
                self._distilbert_model = AutoModelForSequenceClassification.from_pretrained(
                    str(mdir),
                    **build_safe_from_pretrained_kwargs(mdir),
                )
                self._distilbert_model.to("cpu")
                self._distilbert_model.eval()
                self._loaded_model_dir = mdir
            except Exception:
                pass

    def get_status(self) -> dict[str, Any]:
        with self.lock:
            return {
                "processing_done": self.processing_done,
                "processing_total": self.processing_total,
                "translating_done": self.translating_done,
                "translating_total": self.translating_total,
                "is_processing": self.is_processing,
                "model_version": self.model_version,
                "last_retrain_at": self.last_retrain_at,
            }

    def enqueue_sync_batch(
        self,
        message_ids: list[str],
        *,
        account_id: str = "",
        profile_id: str | None = None,
    ) -> str | None:
        """Queues newly synced messages as a tracked batch so `email`/`ping` alerts fire on completion."""
        if not message_ids:
            return None
        pm = getattr(self.runtime, "passwords", None)
        bound_profile_id = (
            profile_id
            if profile_id is not None
            else (pm.active_profile_id if pm is not None and pm.unlocked else None)
        )
        if not bound_profile_id:
            self.enqueue_messages(message_ids, profile_id=None)
            return None
        with self.mail.db_lock:
            conn = self.mail._ensure_connection()
            placeholders = ",".join("?" for _ in message_ids)
            rows = conn.execute(
                f"SELECT id, date FROM messages WHERE id IN ({placeholders}) ORDER BY date DESC",
                tuple(message_ids),
            ).fetchall()
            ordered_ids = [r["id"] for r in rows]
        if not ordered_ids:
            return None

        import secrets as _sec

        batch_id = f"mbatch_{_sec.token_hex(6)}"
        with self.lock:
            existing = {
                (item["message_id"] if isinstance(item, dict) else str(item))
                for item in self._queue
            }
            added = [
                {
                    "message_id": mid,
                    "profile_id": bound_profile_id,
                    "sync_batch_id": batch_id,
                }
                for mid in ordered_ids
                if mid not in existing
            ]
            if added:
                self._sync_batches[batch_id] = {
                    "profile_id": bound_profile_id,
                    "account_id": account_id,
                    "remaining": len(added),
                    "records": [],
                }
                self._queue.extend(added)
                self.processing_total += len(added)
                self.is_processing = True
        if self.auto_wake:
            self._wake_event.set()
        return batch_id if added else None

    def _record_sync_batch_result(
        self,
        batch_id: str | None,
        res: dict[str, Any] | None,
    ) -> None:
        if not batch_id:
            return
        done_batch: dict[str, Any] | None = None
        with self.lock:
            batch = self._sync_batches.get(batch_id)
            if not batch:
                return
            if isinstance(res, dict):
                batch["records"].append(res)
            batch["remaining"] = int(batch.get("remaining", 0)) - 1
            if batch["remaining"] <= 0:
                done_batch = self._sync_batches.pop(batch_id, None)
        if done_batch:
            self.emit_mail_notifications(
                done_batch.get("records") or [],
                profile_id=done_batch.get("profile_id"),
                batch_id=batch_id,
            )

    @staticmethod
    def build_mail_notification_payloads(
        records: list[dict[str, Any]],
        *,
        profile_id: str | None,
        batch_id: str = "",
    ) -> list[dict[str, Any]]:
        """
        Formats mail notification payloads strictly for `email` and `ping` items in incoming folders.
        Never emits `promotion` or `information`. Groups batches > 2 items into one summary.
        """
        if not profile_id:
            return []
        ignored_folders = {"sent", "[gmail]/sent mail", "drafts", "spam", "trash", "junk"}
        eligible: list[dict[str, Any]] = []
        for rec in records or []:
            if not isinstance(rec, dict):
                continue
            label = str(rec.get("label") or "").strip().lower()
            folder = str(rec.get("folder") or "").strip().lower()
            if label not in {"email", "ping"}:
                continue
            if folder in ignored_folders:
                continue
            eligible.append(rec)

        if not eligible:
            return []

        if len(eligible) > 2:
            subj = str(eligible[0].get("subject") or "").strip()
            tag_val = f"mail_batch:{batch_id}" if batch_id else f"mail_batch:{eligible[0].get('message_id') or len(eligible)}"
            return [
                {
                    "kind": "mail",
                    "source_id": tag_val,
                    "tab_id": "lane:inbox",
                    "profile_id": profile_id,
                    "title": f"{len(eligible)} new emails",
                    "body": subj,
                    "tag": tag_val,
                }
            ]

        out: list[dict[str, Any]] = []
        for rec in eligible:
            mid = str(rec.get("message_id") or "").strip()
            label = str(rec.get("label") or "email").strip().lower()
            sender = (
                str(rec.get("from_name") or "").strip()
                or str(rec.get("from_addr") or "").strip()
                or "Mail"
            )
            subj = str(rec.get("subject") or "").strip()
            title = f"New ping from {sender}" if label == "ping" else f"New email from {sender}"
            out.append(
                {
                    "kind": "mail",
                    "source_id": f"mail:{mid}" if mid else "mail",
                    "tab_id": "lane:pings" if label == "ping" else "lane:inbox",
                    "profile_id": profile_id,
                    "title": title,
                    "body": subj,
                    "tag": f"mail:{mid}" if mid else "",
                }
            )
        return out

    def emit_mail_notifications(
        self,
        records: list[dict[str, Any]],
        *,
        profile_id: str | None,
        batch_id: str = "",
    ) -> list[dict[str, Any]]:
        pm = getattr(self.runtime, "passwords", None)
        if not profile_id or pm is None or not pm.unlocked or pm.active_profile_id != profile_id:
            return []
        payloads = self.build_mail_notification_payloads(
            records, profile_id=profile_id, batch_id=batch_id
        )
        if not payloads:
            return []
        bridge_fn = getattr(self.runtime, "call_webview_bridge", None)
        if callable(bridge_fn):
            for p in payloads:
                try:
                    bridge_fn("POST", "/notifications/ingest_internal", p)
                except Exception:
                    pass
        return payloads

    def enqueue_messages(self, message_ids: list[str], profile_id: str | None = None) -> None:
        """
        Section 4.5 & M18 §4: Runs on a queue in priority order: newest 300 first, then the rest.
        Each queued job carries `profile_id` bound at enqueue time.
        """
        if not message_ids:
            return
        bound_profile_id = (
            profile_id
            if profile_id is not None
            else (
                self.runtime.passwords.active_profile_id
                if getattr(self.runtime, "passwords", None) and self.runtime.passwords.unlocked
                else None
            )
        )
        with self.mail.db_lock:
            conn = self.mail._ensure_connection()
            placeholders = ",".join("?" for _ in message_ids)
            rows = conn.execute(
                f"SELECT id, date FROM messages WHERE id IN ({placeholders}) ORDER BY date DESC",
                tuple(message_ids),
            ).fetchall()
            ordered_ids = [r["id"] for r in rows]

        newest_300 = ordered_ids[:300]
        rest = ordered_ids[300:]
        prioritized = newest_300 + rest

        with self.lock:
            existing = {
                (item["message_id"] if isinstance(item, dict) else str(item))
                for item in self._queue
            }
            added = [
                {"message_id": mid, "profile_id": bound_profile_id}
                for mid in prioritized
                if mid not in existing
            ]
            if added:
                self._queue.extend(added)
                self.processing_total += len(added)
                self.is_processing = True
        if self.auto_wake:
            self._wake_event.set()

    def _run_translation_job(self, job: dict[str, Any]) -> bool:
        from contextlib import nullcontext

        mid = str(job.get("message_id") or "")
        pid = job.get("profile_id")
        tgt = str(job.get("target_lang") or "")
        pm = getattr(self.runtime, "passwords", None)
        translator = getattr(self.runtime, "translator", None)
        if not mid or pm is None or not pm.unlocked or translator is None:
            return False
        if pid is not None and pm.active_profile_id != pid:
            return False
        resolved = translator.resolve_translation_model()
        is_mocked = "_complete_role_prompt" in getattr(self.runtime, "__dict__", {})
        if not resolved.get("is_cloud") and getattr(self.runtime, "gemma_model", None) is None and not is_mocked:
            return False
        bg_scope_fn = getattr(self.runtime, "background_cloud_scope", None)
        ctx = bg_scope_fn() if callable(bg_scope_fn) else nullcontext()
        with ctx:
            res = self.mail.translate_message(mid, target_lang=tgt, force=False)
        return bool(res.get("ok") and not res.get("skipped_allowed"))

    def _maybe_enqueue_message_translation(
        self,
        *,
        msg: dict[str, Any],
        label: str,
        new_text: str,
        profile_id: str | None,
    ) -> bool:
        translator = getattr(self.runtime, "translator", None)
        pm = getattr(self.runtime, "passwords", None)
        if translator is None or pm is None or not pm.unlocked:
            return False
        if profile_id is not None and pm.active_profile_id != profile_id:
            return False
        prefs = translator.get_preferences()
        if not prefs.get("auto_translate_mail", True):
            return False
        if label not in ("email", "information") and not prefs.get("mail_include_promos_pings", False):
            return False
        max_age_secs = float(prefs.get("mail_max_age_days", 90)) * 86400.0
        msg_ts = float(msg.get("date") or 0.0)
        if msg_ts > 0 and (time.time() - msg_ts) > max_age_secs:
            return False

        from satz_translate import detect_language

        subj = str(msg.get("subject") or "")
        src_lang = detect_language(f"{subj}\n{new_text[:2000]}")
        if translator.is_language_allowed(src_lang, prefs=prefs):
            return False

        mid = str(msg.get("id") or "")
        tgt = prefs["primary_language"]
        with self.mail.db_lock:
            conn = self.mail._ensure_connection()
            exists = conn.execute(
                "SELECT 1 FROM message_translations WHERE message_id = ? AND target_lang = ?",
                (mid, tgt),
            ).fetchone()
            if exists:
                return False

        with self.lock:
            if any(j.get("message_id") == mid and j.get("target_lang") == tgt for j in self._translation_queue):
                return False
            self._translation_queue.append(
                {
                    "message_id": mid,
                    "profile_id": profile_id or pm.active_profile_id,
                    "target_lang": tgt,
                    "date": msg_ts,
                }
            )
            self._translation_queue.sort(key=lambda j: -float(j.get("date") or 0.0))
            if len(self._translation_queue) > int(prefs.get("mail_max_recent", 200)):
                self._translation_queue = self._translation_queue[: int(prefs.get("mail_max_recent", 200))]
            self.translating_total += 1
        if self.auto_wake:
            self._wake_event.set()
        return True

    def enqueue_untranslated_recent(self, *, profile_id: str | None = None) -> int:
        """Queues eligible recent non-allowed emails that lack a translation for the current primary language."""
        pm = getattr(self.runtime, "passwords", None)
        translator = getattr(self.runtime, "translator", None)
        if pm is None or not pm.unlocked:
            raise PermissionError("Unlock a profile with its 6-digit PIN before translating mail.")
        if translator is None:
            return 0
        prefs = translator.get_preferences()
        tgt = prefs["primary_language"]
        cutoff = time.time() - float(prefs.get("mail_max_age_days", 90)) * 86400.0
        lim = int(prefs.get("mail_max_recent", 200))
        allowed_labels = ("email", "information", "ping", "promotion") if prefs.get("mail_include_promos_pings") else ("email", "information")
        ph = ",".join("?" for _ in allowed_labels)

        with self.mail.db_lock:
            conn = self.mail._ensure_connection()
            rows = conn.execute(
                f"""
                SELECT m.id, m.subject, m.body_text, m.date, COALESCE(p.text, '') AS new_text, COALESCE(l.label, 'email') AS label
                FROM messages m
                LEFT JOIN parts p ON p.message_id = m.id AND p.kind = 'new'
                LEFT JOIN labels l ON l.message_id = m.id
                LEFT JOIN message_translations mt ON mt.message_id = m.id AND mt.target_lang = ?
                WHERE m.hidden = 0
                  AND m.date >= ?
                  AND COALESCE(l.label, 'email') IN ({ph})
                  AND mt.message_id IS NULL
                ORDER BY m.date DESC
                LIMIT ?
                """,
                (tgt, cutoff, *allowed_labels, lim),
            ).fetchall()

        from satz_translate import detect_language

        added = 0
        eff_pid = profile_id or pm.active_profile_id
        for r in rows:
            txt = str(r["new_text"] or r["body_text"] or "")
            src_lang = detect_language(f"{r['subject'] or ''}\n{txt[:2000]}")
            if translator.is_language_allowed(src_lang, prefs=prefs):
                continue
            mid = str(r["id"])
            with self.lock:
                if any(j.get("message_id") == mid and j.get("target_lang") == tgt for j in self._translation_queue):
                    continue
                self._translation_queue.append(
                    {
                        "message_id": mid,
                        "profile_id": eff_pid,
                        "target_lang": tgt,
                        "date": float(r["date"] or 0.0),
                    }
                )
                self.translating_total += 1
                added += 1
        if added and self.auto_wake:
            self._wake_event.set()
        return added

    def process_all_queued_sync(self) -> int:
        """
        Synchronously drains the current classification + translation queues
        (used in deterministic tests and manual sync).
        """
        processed = 0
        while True:
            job = None
            tr_job = None
            with self.lock:
                if self._queue:
                    job = self._queue.pop(0)
                    self.is_processing = True
                elif self._translation_queue:
                    tr_job = self._translation_queue.pop(0)
                    self.is_processing = True
                else:
                    self.is_processing = False
                    break
            if job is not None:
                res_obj: dict[str, Any] | None = None
                batch_id = job.get("sync_batch_id") if isinstance(job, dict) else None
                try:
                    if isinstance(job, dict):
                        res_obj = self.process_single_message(job["message_id"], profile_id=job.get("profile_id"))
                    else:
                        res_obj = self.process_single_message(str(job))
                    if res_obj is not None:
                        processed += 1
                finally:
                    self._record_sync_batch_result(batch_id, res_obj)
                    with self.lock:
                        self.processing_done += 1
                        if not self._queue and not self._translation_queue:
                            self.is_processing = False
            elif tr_job is not None:
                try:
                    if self._run_translation_job(tr_job):
                        processed += 1
                except Exception as exc:
                    self.runtime.record_error("mail_bg_translate", f"{tr_job.get('message_id')}: {exc}")
                finally:
                    with self.lock:
                        self.translating_done += 1
                        if not self._queue and not self._translation_queue:
                            self.is_processing = False
        return processed

    def _pipeline_worker_loop(self) -> None:
        while not self._stop_event.is_set():
            self._wake_event.wait(timeout=5.0)
            self._wake_event.clear()
            if self._stop_event.is_set() or not self.auto_wake:
                continue
            # v0.48 M8: backlog processing (incl. Brain linking) waits for the post-unlock quiet window.
            quiet_wait = getattr(self.runtime, "wait_post_unlock_quiet", None)
            if callable(quiet_wait):
                quiet_wait(stop_event=self._stop_event)
            while not self._stop_event.is_set() and self.auto_wake:
                job = None
                tr_job = None
                cooldown_wait = 0.0
                with self.lock:
                    if self._queue:
                        job = self._queue.pop(0)
                        self.is_processing = True
                    elif self._translation_queue:
                        translator = getattr(self.runtime, "translator", None)
                        cd_fn = getattr(self.runtime, "cloud_cooldown_remaining", None)
                        is_mocked = "_complete_role_prompt" in getattr(self.runtime, "__dict__", {})
                        if translator is not None and callable(cd_fn) and not is_mocked:
                            try:
                                res_m = translator.resolve_translation_model()
                                if res_m.get("is_cloud"):
                                    rem = float(cd_fn(str(res_m.get("provider") or "")) or 0.0)
                                    if rem > 0.0:
                                        cooldown_wait = min(rem, 15.0)
                            except Exception:
                                cooldown_wait = 0.0
                        if cooldown_wait > 0.0:
                            self.is_processing = False
                        else:
                            tr_job = self._translation_queue.pop(0)
                            self.is_processing = True
                    else:
                        self.is_processing = False
                        if self.mail.passwords.unlocked:
                            try:
                                self.mail.backfill_embeddings(batch_limit=40)
                            except Exception:
                                pass
                        break
                if cooldown_wait > 0.0:
                    self._stop_event.wait(timeout=cooldown_wait)
                    continue
                if job is not None:
                    mid = job["message_id"] if isinstance(job, dict) else str(job)
                    pid = job.get("profile_id") if isinstance(job, dict) else None
                    batch_id = job.get("sync_batch_id") if isinstance(job, dict) else None
                    res_obj: dict[str, Any] | None = None
                    try:
                        res_obj = self.process_single_message(mid, profile_id=pid)
                    except Exception as exc:
                        self.runtime.record_error("mail_pipeline", f"{mid}: {exc}")
                    finally:
                        self._record_sync_batch_result(batch_id, res_obj)
                        with self.lock:
                            self.processing_done += 1
                            if not self._queue and not self._translation_queue:
                                self.is_processing = False
                elif tr_job is not None:
                    tr_was_cloud = False
                    try:
                        translator = getattr(self.runtime, "translator", None)
                        is_mocked = "_complete_role_prompt" in getattr(self.runtime, "__dict__", {})
                        if translator is not None and not is_mocked:
                            tr_was_cloud = bool(translator.resolve_translation_model().get("is_cloud"))
                        self._run_translation_job(tr_job)
                    except Exception as exc:
                        self.runtime.record_error("mail_bg_translate", f"{tr_job.get('message_id')}: {exc}")
                    finally:
                        with self.lock:
                            self.translating_done += 1
                            has_more_tr = bool(self._translation_queue) and not self._queue
                            if not self._queue and not self._translation_queue:
                                self.is_processing = False
                    if tr_was_cloud and has_more_tr:
                        self._stop_event.wait(timeout=1.5)

    def format_classifier_input(self, from_str: str, subject: str, new_text: str) -> str:
        return f"[FROM] {from_str} [SUBJECT] {subject} [BODY] {(new_text or '')[:1000]}"

    def _predict_with_active_model(self, input_text: str) -> tuple[str, float] | None:
        if self.model_predict_fn is not None:
            return self.model_predict_fn(input_text)
        self._ensure_active_model_loaded()
        if self._distilbert_model is not None and self._distilbert_tok is not None:
            import torch

            inputs = self._distilbert_tok(
                input_text,
                truncation=True,
                max_length=MAX_SEQ_LENGTH,
                return_tensors="pt",
            )
            with torch.no_grad():
                logits = self._distilbert_model(**inputs).logits
                probs = torch.softmax(logits, dim=-1)[0]
                best_idx = int(torch.argmax(probs).item())
                best_conf = float(probs[best_idx].item())
                return ID_TO_LABEL.get(best_idx, "email"), best_conf

        # Check lightweight active weights file if saved by local fallback trainer
        weights_file = self._active_model_dir() / "token_weights.json"
        if weights_file.exists():
            try:
                data = json.loads(weights_file.read_text(encoding="utf-8"))
                class_scores: dict[str, float] = {lbl: 0.0 for lbl in LABELS}
                tokens = set(re.findall(r"[a-z0-9äöüß@._-]{2,}", input_text.lower()))
                vocab: dict[str, dict[str, float]] = data.get("vocab", {})
                for tok in tokens:
                    if tok in vocab:
                        for lbl, w in vocab[tok].items():
                            class_scores[lbl] = class_scores.get(lbl, 0.0) + float(w)
                import math

                exps = {lbl: math.exp(min(20.0, s)) for lbl, s in class_scores.items()}
                total_e = sum(exps.values()) or 1.0
                best_lbl = max(LABELS, key=lambda l: exps[l])
                best_conf = exps[best_lbl] / total_e
                return best_lbl, float(best_conf)
            except Exception:
                return None
        return None

    @staticmethod
    def count_promo_heuristic_signals(
        from_str: str,
        subject: str,
        body_text: str,
    ) -> tuple[int, list[str]]:
        """
        Section 5 (M19): Promo cold-start heuristic without `List-Unsubscribe`.
        Evaluates the 4 promo signals:
        1) `code_pattern`: `[A-Z0-9]{5,}` next to code/gutschein/voucher/rabattcode/coupon
        2) `discount_pattern`: `\\d+\\s?%` (with off/rabatt/discount/sparen/save) or `\\d+\\s?(EUR|€|$) off`
        3) `unsubscribe_body`: unsubscribe / abbestellen / opt-out / marketing preferences text in body
        4) `sender_local_part`: sender local-part in (`newsletter`, `news`, `deals`, `promo`, `marketing`, `angebote`, `offers`, or `noreply` + discount)
        """
        combined = _cap_mail_regex_input(f"{subject or ''}\n{body_text or ''}")
        signals: list[str] = []

        # 1. Code pattern: [A-Z0-9]{5,} next to code / gutschein / voucher
        has_code = False
        code_re = re.compile(
            r"\b(?:promo\s*code|gutscheincode|rabattcode|coupon\s*code|voucher\s*code|voucher|gutschein|code|coupon)\b[\s:=\-#]*([A-Z0-9_-]{5,20})\b",
            re.IGNORECASE,
        )
        for m in code_re.finditer(combined):
            cand = m.group(1).strip().strip(".,;:!?)(")
            if len(cand) >= 5 and is_valid_extracted_code(cand):
                has_code = True
                break
        if not has_code:
            for pat in VOUCHER_CODE_PATTERNS:
                for m in pat.finditer(combined):
                    cand = m.group(1).strip().strip(".,;:!?)(")
                    if len(cand) >= 5 and is_valid_extracted_code(cand):
                        has_code = True
                        break
                if has_code:
                    break
        if has_code:
            signals.append("code_pattern")

        # 2. Discount pattern: `\d+\s?%` or `\d+\s?(EUR|€) off`
        discount_re = re.compile(
            r"(?:"
            r"\b\d{1,3}\s?%\s*(?:off|rabatt|discount|sparen)\b|"
            r"\b(?:save|sparen(?:\s+sie)?|special)\s+\d{1,3}\s?%|"
            r"\b(?:\d{1,3}(?:[.,]\d{1,2})?\s?(?:EUR|USD|GBP|€|\$|£)|(?:EUR|USD|GBP|€|\$|£)\s?\d{1,3}(?:[.,]\d{1,2})?)\s*(?:off|rabatt|gutschein|discount|voucher)\b"
            r")",
            re.IGNORECASE,
        )
        has_discount = bool(discount_re.search(combined))
        if has_discount:
            signals.append("discount_pattern")

        # 3. Unsubscribe text in body
        unsub_re = re.compile(
            r"\b(?:unsubscribe|abbestellen|newsletter\s+abmelden|abmelden|opt[\s-]?out|marketing\s+preferences|manage\s+preferences|stop\s+receiving\s+marketing)\b",
            re.IGNORECASE,
        )
        if unsub_re.search(_cap_mail_regex_input(body_text)):
            signals.append("unsubscribe_body")

        # 4. Sender local-part in (`newsletter`, `news`, `deals`, `promo`, `marketing`, `angebote`, `offers`, `noreply` + discount)
        email_m = re.search(r"([A-Za-z0-9._%+-]+)@([A-Za-z0-9.-]+)", from_str or "")
        local_part = email_m.group(1).lower() if email_m else (from_str or "").strip().lower().split("@")[0]
        promo_locals = {
            "newsletter",
            "news",
            "deals",
            "promo",
            "promotions",
            "marketing",
            "angebote",
            "offers",
        }
        noreply_locals = {"noreply", "no-reply", "no_reply", "donotreply", "do-not-reply"}
        if local_part in promo_locals or any(local_part.startswith(f"{p}.") or local_part.startswith(f"{p}-") or local_part.startswith(f"{p}_") for p in promo_locals):
            signals.append("sender_local_part")
        elif local_part in noreply_locals and has_discount:
            signals.append("sender_local_part")

        return len(signals), signals

    @staticmethod
    def compute_gemma_label_from_logits(
        label_logits: dict[str, float],
    ) -> tuple[str, float, str]:
        """
        Section 5 (M19): Computes probability distribution over the 4 label token logits
        (`email`, `ping`, `information`, `promotion`).
        If the winning probability is below `CONFIDENCE_THRESHOLD` (`0.75`), falls back to
        `email` (safe direction).
        Returns `(final_label, confidence, raw_argmax_label)`.
        """
        import math

        clean_logits = {lbl: float(label_logits.get(lbl, -100.0)) for lbl in LABELS}
        max_l = max(clean_logits.values())
        exps = {lbl: math.exp(max(-60.0, clean_logits[lbl] - max_l)) for lbl in LABELS}
        total = sum(exps.values()) or 1.0
        probs = {lbl: exps[lbl] / total for lbl in LABELS}
        raw_best = max(LABELS, key=lambda l: probs[l])
        conf = float(probs[raw_best])
        if conf < CONFIDENCE_THRESHOLD:
            return "email", conf, raw_best
        return raw_best, conf, raw_best

    def _label_with_gemma(
        self,
        from_str: str,
        subject: str,
        new_text: str,
        header_hints: str,
        full_body_text: str = "",
        *,
        sender_header: str = "",
        has_calendar_part: bool = False,
        is_calendar_mime: bool = False,
    ) -> tuple[str, float]:
        """
        Section 4.5.3 & M19 §5: Cold start or below threshold:
        Gemma labels return a confidence from the logits of the four label tokens instead of
        the fixed `0.85`. Below `0.75` -> `email` (safe direction).
        Without `List-Unsubscribe`, classifies as `promotion` when >= 2 of the 4 promo heuristic
        signals hold.
        """
        body_for_rules = full_body_text or new_text or ""

        if self.gemma_label_fn is not None:
            raw_out = self.gemma_label_fn(from_str, subject, new_text, header_hints)
            if isinstance(raw_out, dict):
                final_lbl, conf, _ = self.compute_gemma_label_from_logits(raw_out)
                return final_lbl, conf
            if isinstance(raw_out, tuple) and len(raw_out) >= 2:
                raw_w = str(raw_out[0] or "").strip().lower()
                conf = float(raw_out[1])
                word = raw_w if raw_w in LABELS else "email"
                if conf < CONFIDENCE_THRESHOLD:
                    return "email", conf
                return word, conf
            word = (str(raw_out or "")).strip().lower().split()[0] if (str(raw_out or "")).strip() else ""
            word = re.sub(r"[^a-z]", "", word)
            return (word if word in LABELS else "email"), 0.85

        # Deterministic cold-start rules (Calendar invites/RSVPs -> ping, Ping platform, Promo heuristic, Order patterns)
        plat = match_ping_platform(from_str)
        if plat:
            return "ping", 0.92

        cal_plat = detect_calendar_notification(
            from_addr=from_str,
            subject=subject,
            body_text=body_for_rules,
            sender_header=sender_header,
            has_calendar_part=has_calendar_part,
            is_calendar_mime=is_calendar_mime,
        )
        if cal_plat:
            return "ping", 0.96

        comb_full = f"{subject}\n{body_for_rules[:2000]}"
        comb_low = comb_full.lower()

        promo_sig_count, _promo_sigs = self.count_promo_heuristic_signals(
            from_str=from_str,
            subject=subject,
            body_text=body_for_rules,
        )
        has_list_unsub = (
            "list-unsubscribe" in (header_hints or "").lower()
            or "precedence: bulk" in (header_hints or "").lower()
        )
        has_order_pat = (
            any(m.search(comb_full) for m in (ORDER_NUMBER_PATTERNS + EXPLICIT_TRACKING_PATTERNS))
            or (
                bool(SHIPPING_CONTEXT_RE.search(comb_full))
                and any(m.search(comb_full) for m in BARE_DIGIT_TRACKING_PATTERNS)
            )
            or any(
                w in comb_low
                for w in (
                    "order confirmed",
                    "bestellbestätigung",
                    "versandt",
                    "has shipped",
                    "was delivered",
                    "processing your order",
                    "invoice",
                    "rechnung",
                )
            )
        )

        if not has_order_pat and (
            promo_sig_count >= 2
            or (
                has_list_unsub
                and any(
                    w in comb_low
                    for w in ("% off", "rabatt", "gutschein", "promo", "sale", "deal", "newsletter", "angebot", "voucher", "discount")
                )
            )
        ):
            return "promotion", 0.92

        if has_order_pat:
            return "information", 0.90

        # If Gemma is loaded in runtime, score the 4 label token logits directly
        if getattr(self.runtime, "gemma_model", None) is not None:
            try:
                prompt = (
                    "Classify this email into exactly one of these 4 labels:\n"
                    "- email: a real message from a person that may need attention\n"
                    "- ping: a notification from a platform or calendar about activity (comments, mentions, invites, calendar responses, PR reviews)\n"
                    "- information: orders, shipping, receipts, invoices, hotel/travel bookings, account or security notices\n"
                    "- promotion: marketing, newsletters, offers, discount codes\n\n"
                    f"Hints: {header_hints or 'none'}\n"
                    f"[FROM] {from_str}\n"
                    f"[SUBJECT] {subject}\n"
                    f"[BODY] {new_text[:1000]}\n\n"
                    "Output one word only (email, ping, information, or promotion):"
                )
                if hasattr(self.runtime, "_score_gemma_mail_labels"):
                    logits_map = self.runtime._score_gemma_mail_labels(prompt)
                    if logits_map:
                        final_lbl, conf, _ = self.compute_gemma_label_from_logits(logits_map)
                        return final_lbl, conf
                raw = self.runtime._generate_gemma_short(prompt, max_new_tokens=6)
                word = (raw or "").strip().lower().split()[0] if (raw or "").strip() else ""
                word = re.sub(r"[^a-z]", "", word)
                if word in LABELS:
                    return word, 0.80
            except Exception:
                pass

        return "email", 0.80

    def classify_message(
        self,
        from_name: str,
        from_addr: str,
        subject: str,
        new_text: str,
        list_unsubscribe: str = "",
        full_body_text: str = "",
        *,
        sender_header: str = "",
        has_calendar_part: bool = False,
        is_calendar_mime: bool = False,
    ) -> tuple[str, float, str, str]:
        """
        Returns `(label, confidence, source, model_version)`.
        """
        from_str = f"{from_name} <{from_addr}>".strip() if from_name else from_addr
        input_text = self.format_classifier_input(from_str, subject, new_text)

        hints: list[str] = []
        if list_unsubscribe:
            hints.append("List-Unsubscribe/bulk present")
        plat = match_ping_platform(from_addr)
        if plat:
            hints.append(f"platform_domain={plat}")
        cal_plat = detect_calendar_notification(
            from_addr=from_addr,
            subject=subject,
            body_text=full_body_text or new_text,
            sender_header=sender_header,
            has_calendar_part=has_calendar_part,
            is_calendar_mime=is_calendar_mime,
        )
        if cal_plat:
            hints.append(f"calendar_platform={cal_plat}")
        sig_cnt, sig_names = self.count_promo_heuristic_signals(
            from_str=from_str,
            subject=subject,
            body_text=full_body_text or new_text,
        )
        if sig_cnt >= 2:
            hints.append(f"promo_signals={','.join(sig_names)}")
        header_hints = ", ".join(hints)

        # Calendar invites/updates/RSVPs always belong in `ping`, even when a trained model
        # previously learned to route them to `information` or `From:` names a colleague.
        if cal_plat and self.model_predict_fn is None and self.gemma_label_fn is None:
            return "ping", 0.96, "rule", self.model_version

        pred = self._predict_with_active_model(input_text)
        if pred is not None and self.model_version != "cold":
            pred_label, pred_conf = pred
            accepted_label, accepted = apply_classification_thresholds(pred_label, pred_conf)
            if accepted:
                return accepted_label, float(pred_conf), "model", self.model_version

        # Cold start or confidence below threshold -> Gemma / cold-start heuristic labels it
        gemma_lbl, gemma_conf = self._label_with_gemma(
            from_str,
            subject,
            new_text,
            header_hints,
            full_body_text=full_body_text or new_text,
            sender_header=sender_header,
            has_calendar_part=has_calendar_part,
            is_calendar_mime=is_calendar_mime,
        )
        return gemma_lbl, float(gemma_conf), "gemma", self.model_version

    def _get_training_samples(self, conn: sqlite3.Connection) -> list[tuple[str, str]]:
        """
        Section 4.5.3 & 4.9: Every Gemma label and every user correction is training data.
        Eval labels (`eval_labels` table) are NEVER used for training.
        """
        rows = conn.execute(
            """
            SELECT m.id, m.from_name, m.from_addr, m.subject,
                   COALESCE(p.text, m.body_text) AS new_text,
                   l.label
            FROM labels l
            JOIN messages m ON m.id = l.message_id
            LEFT JOIN parts p ON p.message_id = m.id AND p.kind = 'new'
            WHERE l.source IN ('gemma', 'user')
              AND m.id NOT IN (SELECT message_id FROM eval_labels)
            """
        ).fetchall()
        samples: list[tuple[str, str]] = []
        for r in rows:
            from_str = f"{r['from_name']} <{r['from_addr']}>".strip() if r["from_name"] else r["from_addr"]
            inp = self.format_classifier_input(from_str, r["subject"], r["new_text"])
            lbl = str(r["label"] or "email").lower()
            if lbl in LABEL_TO_ID:
                samples.append((inp, lbl))
        return samples

    def maybe_trigger_training(self, force_retrain: bool = False) -> bool:
        with self.mail.db_lock:
            conn = self.mail._ensure_connection()
            unused_corr = conn.execute(
                "SELECT COUNT(*) AS c FROM corrections WHERE used_in_training = 0"
            ).fetchone()["c"]
            samples = self._get_training_samples(conn)

        should_train_initial = self.model_version == "cold" and len(samples) >= MIN_TRAINING_SAMPLES
        should_retrain = int(unused_corr) >= RETRAIN_THRESHOLD or force_retrain

        if not should_train_initial and not should_retrain:
            return False
        if len(samples) < MIN_TRAINING_SAMPLES and not force_retrain:
            return False

        self.train_classifier(samples)
        with self.mail.db_lock:
            conn = self.mail._ensure_connection()
            conn.execute("UPDATE corrections SET used_in_training = 1 WHERE used_in_training = 0")
            conn.commit()
        return True

    def train_classifier(self, samples: list[tuple[str, str]]) -> str:
        """
        Section 4.5.3 & Appendix A.1:
        Trains `distilbert-base-uncased` (or injected `trainer_fn` / local weights) on `samples`,
        writes the new model to `profiles/<id>/mail_model/active` with `version.txt`, and hot-reloads.
        """
        mdir = self._active_model_dir()
        mdir.mkdir(parents=True, exist_ok=True)

        # Increment version
        cur_num = 0
        if self.model_version.startswith("v") and self.model_version[1:].isdigit():
            cur_num = int(self.model_version[1:])
        next_version = f"v{cur_num + 1}"

        if self.trainer_fn is not None:
            self.trainer_fn(samples, mdir, next_version)
        else:
            trained_hf = False
            # Use DistilBERT fine-tuning when offline cache exists and SATZ_SKIP_HF_TRAIN is not set
            if not os.environ.get("SATZ_FAST_TEST_TRAIN"):
                try:
                    import torch
                    from satz_local_models import build_safe_from_pretrained_kwargs
                    from transformers import AutoModelForSequenceClassification, AutoTokenizer

                    tok = AutoTokenizer.from_pretrained("distilbert-base-uncased", local_files_only=True, trust_remote_code=False)
                    model = AutoModelForSequenceClassification.from_pretrained(
                        "distilbert-base-uncased",
                        **build_safe_from_pretrained_kwargs(
                            "distilbert-base-uncased",
                            num_labels=4,
                            local_files_only=True,
                        ),
                    )
                    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
                    model.to(device)
                    model.train()
                    optimizer = torch.optim.AdamW(model.parameters(), lr=LEARNING_RATE)

                    for _epoch in range(NUM_EPOCHS):
                        for i in range(0, len(samples), BATCH_SIZE):
                            batch = samples[i : i + BATCH_SIZE]
                            texts = [b[0] for b in batch]
                            y = torch.tensor([LABEL_TO_ID[b[1]] for b in batch], dtype=torch.long, device=device)
                            enc = tok(
                                texts,
                                padding=True,
                                truncation=True,
                                max_length=MAX_SEQ_LENGTH,
                                return_tensors="pt",
                            ).to(device)
                            optimizer.zero_grad()
                            out = model(**enc, labels=y)
                            out.loss.backward()
                            optimizer.step()

                    model.to("cpu")
                    model.eval()
                    model.save_pretrained(str(mdir))
                    tok.save_pretrained(str(mdir))
                    self._distilbert_tok = tok
                    self._distilbert_model = model
                    self._loaded_model_dir = mdir
                    trained_hf = True
                except Exception:
                    trained_hf = False

            if not trained_hf:
                # Save lightweight token Naive-Bayes/log-odds weights in active dir so CPU inference works offline
                vocab: dict[str, dict[str, float]] = {}
                for text_inp, lbl in samples:
                    for tok_w in set(re.findall(r"[a-z0-9äöüß@._-]{2,}", text_inp.lower())):
                        entry = vocab.setdefault(tok_w, {})
                        entry[lbl] = entry.get(lbl, 0.0) + 0.35
                (mdir / "token_weights.json").write_text(
                    json.dumps({"version": next_version, "samples": len(samples), "vocab": vocab}),
                    encoding="utf-8",
                )

        (mdir / "version.txt").write_text(next_version + "\n", encoding="utf-8")
        self.model_version = next_version
        self.last_retrain_at = time.time()
        return next_version

    def record_user_correction(self, message_id: str, new_label: str) -> dict[str, Any]:
        """
        Section 4.5.3, 4.8 & M19 §5 (`POST /mail/message/<id>/label`):
        A user correction always overrides a Gemma/model label for that message,
        is stored in `corrections` with `used_in_training = 0`, re-runs extraction and
        Brain linking for the message under the new label, and triggers retraining at 20 corrections.
        """
        lbl = (new_label or "").strip().lower()
        if lbl not in LABELS:
            raise ValueError(f"Invalid mail label: {new_label}")

        now = time.time()
        with self.mail.db_lock:
            conn = self.mail._ensure_connection()
            old_row = conn.execute("SELECT label FROM labels WHERE message_id = ?", (message_id,)).fetchone()
            old_label = str(old_row["label"]) if old_row else "email"

            conn.execute(
                """
                INSERT OR REPLACE INTO labels (message_id, label, confidence, source, model_version, at)
                VALUES (?, ?, 1.0, 'user', ?, ?)
                """,
                (message_id, lbl, self.model_version, now),
            )
            conn.execute(
                """
                INSERT INTO corrections (message_id, old_label, new_label, at, used_in_training)
                VALUES (?, ?, ?, ?, 0)
                """,
                (message_id, old_label, lbl, now),
            )
            conn.commit()

        # M19 §5: Re-run extraction and Brain linking for the newly assigned label
        proc_res = self.process_single_message(message_id)
        retrained = bool((proc_res or {}).get("retrained")) or self.maybe_trigger_training()
        return {
            "ok": True,
            "message_id": message_id,
            "old_label": old_label,
            "new_label": lbl,
            "extracts": (proc_res or {}).get("extracts", {}),
            "retrained": retrained,
            "model_version": self.model_version,
        }

    def _reader_fallback(self, question: str, new_text: str) -> tuple[str, float]:
        """
        Calls Hertz (or shipped Planck reader fallback) over `new_text` as a single source.
        """
        reader_id = "hertz (reader)"
        if (
            hasattr(self.runtime, "_hertz_reader_ckpt")
            and self.runtime._hertz_reader_ckpt() is None
            and hasattr(self.runtime, "_planck_reader_ckpt")
            and self.runtime._planck_reader_ckpt() is not None
        ):
            reader_id = "planck (reader)"
        try:
            res = self.runtime.run_read(
                reader_id,
                question,
                [{"id": "mail-inline", "url": "https://mail.local", "title": "Email", "full_text": new_text}],
            )
            return str(res.get("answer") or ""), float(res.get("confidence") or 0.7)
        except Exception:
            return "", 0.0

    def _get_message_budget_seconds(self) -> float:
        try:
            val = float(getattr(self, "_per_message_budget_sec", DEFAULT_MESSAGE_BUDGET_SECONDS))
            return val if val > 0.0 else DEFAULT_MESSAGE_BUDGET_SECONDS
        except Exception:
            return DEFAULT_MESSAGE_BUDGET_SECONDS

    def _persist_budget_fallback_label(self, message_id: str) -> None:
        try:
            with self.mail.db_lock:
                conn = self.mail._ensure_connection()
                conn.execute(
                    """
                    INSERT OR IGNORE INTO labels (message_id, label, confidence, source, model_version, at)
                    VALUES (?, 'email', 0.0, 'budget_fallback', ?, ?)
                    """,
                    (message_id, getattr(self, "model_version", "v1"), time.time()),
                )
                conn.commit()
        except Exception:
            pass

    def process_single_message(
        self,
        message_id: str,
        profile_id: str | None = "__UNSET__",
    ) -> dict[str, Any] | None:
        budget_sec = self._get_message_budget_seconds()
        deadline = time.monotonic() + budget_sec
        t0 = time.monotonic()
        step_ms: dict[str, float] = {}
        try:
            res_obj = self._process_single_message_impl(
                message_id,
                profile_id=profile_id,
                deadline=deadline,
                budget_sec=budget_sec,
                step_ms=step_ms,
            )
        except _MessageBudgetExceeded as exc:
            slow = self._note_budget_overrun(step_ms)
            self.runtime.record_error("mail_pipeline_budget", f"{message_id}: {exc}{slow}")
            self._persist_budget_fallback_label(message_id)
            return {
                "ok": False,
                "message_id": message_id,
                "label": "email",
                "budget_exceeded": True,
            }
        elapsed = time.monotonic() - t0
        if elapsed > budget_sec:
            slow = self._note_budget_overrun(step_ms)
            self.runtime.record_error(
                "mail_pipeline_budget",
                f"{message_id}: exceeded per-message budget ({elapsed:.2f}s > {budget_sec:.2f}s){slow}",
            )
        return res_obj

    def _brain_link_stats(self) -> dict[str, Any]:
        st = getattr(self, "brain_link_stats", None)
        if not isinstance(st, dict):
            st = {
                "messages": 0,
                "instance_builds": 0,
                "instance_build_ms_total": 0.0,
                "upserts": 0,
                "upsert_ms_total": 0.0,
                "upsert_ms_max": 0.0,
            }
            self.brain_link_stats = st
        return st

    def brain_link_stats_summary(self) -> dict[str, Any]:
        """Counts and averages for `/health` (no message ids, names or addresses)."""
        st = dict(self._brain_link_stats())
        ups = max(1, int(st["upserts"]))
        builds = max(1, int(st["instance_builds"]))
        return {
            "messages": int(st["messages"]),
            "upserts": int(st["upserts"]),
            "upserts_per_message": round(st["upserts"] / max(1, st["messages"]), 2),
            "upsert_ms_avg": round(st["upsert_ms_total"] / ups, 1),
            "upsert_ms_max": round(st["upsert_ms_max"], 1),
            "instance_builds": int(st["instance_builds"]),
            "instance_build_ms_avg": round(st["instance_build_ms_total"] / builds, 1),
        }

    def _note_budget_overrun(self, step_ms: dict[str, float]) -> str:
        """v0.46 E10: count which step was slowest when a message overran (step names and counts only)."""
        timed = {k: v for k, v in step_ms.items() if not k.startswith("skipped_")}
        if not timed:
            return ""
        slowest = max(timed, key=lambda k: timed[k])
        counts = getattr(self, "budget_overrun_steps", None)
        if not isinstance(counts, dict):
            counts = {}
            self.budget_overrun_steps = counts
        counts[slowest] = int(counts.get(slowest, 0)) + 1
        skipped = sorted(k[len("skipped_"):] for k in step_ms if k.startswith("skipped_"))
        skipped_txt = f", skipped={'+'.join(skipped)}" if skipped else ""
        return f" [slowest step={slowest} {int(timed[slowest])}ms{skipped_txt}]"

    @staticmethod
    def _over_budget(deadline: float) -> bool:
        return time.monotonic() > deadline

    def _check_message_deadline(self, message_id: str, stage: str, deadline: float, budget_sec: float) -> None:
        if time.monotonic() > deadline:
            raise _MessageBudgetExceeded(
                f"exceeded per-message budget ({budget_sec:.2f}s) at stage={stage}"
            )

    def _process_single_message_impl(
        self,
        message_id: str,
        *,
        profile_id: str | None = "__UNSET__",
        deadline: float = float("inf"),
        budget_sec: float = DEFAULT_MESSAGE_BUDGET_SECONDS,
        step_ms: dict[str, float] | None = None,
    ) -> dict[str, Any] | None:
        steps: dict[str, float] = step_ms if step_ms is not None else {}
        t_step = time.monotonic()

        def _lap(name: str) -> None:
            nonlocal t_step
            now_m = time.monotonic()
            steps[name] = steps.get(name, 0.0) + (now_m - t_step) * 1000.0
            t_step = now_m

        pm = getattr(self.runtime, "passwords", None)
        if profile_id != "__UNSET__":
            # Section 4 (M18): Pipeline binds the Brain at enqueue.
            # If the profile is locked, switched, or deleted, drop the job immediately.
            if not profile_id or pm is None or not pm.unlocked or pm.active_profile_id != profile_id:
                return None
            profile_vault = pm.get_profile_vault_path(profile_id)
            if not profile_vault or not profile_vault.exists():
                return None
            bound_profile_id: str | None = profile_id
        else:
            bound_profile_id = pm.active_profile_id if (pm is not None and pm.unlocked) else None

        with self.mail.db_lock:
            conn = self.mail._ensure_connection()
            row = conn.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()
            if not row:
                return None
            msg = dict(row)
            acct_row = conn.execute("SELECT email, label FROM accounts WHERE id = ?", (msg["account_id"],)).fetchone()
            account_email = str(acct_row["email"] or "").lower() if acct_row else ""
            account_label = str(acct_row["label"] or account_email).strip() if acct_row else account_email

            existing_lbl = conn.execute(
                "SELECT label, source FROM labels WHERE message_id = ?",
                (message_id,),
            ).fetchone()
            has_cal_att = conn.execute(
                """
                SELECT 1 FROM attachments
                WHERE message_id = ?
                  AND (LOWER(mime) IN ('text/calendar', 'application/ics') OR LOWER(filename) LIKE '%.ics')
                LIMIT 1
                """,
                (message_id,),
            ).fetchone()

        sender_header = str(msg.get("sender_header") or "")
        is_calendar_mime = bool(msg.get("is_calendar"))
        has_calendar_part = is_calendar_mime or (has_cal_att is not None)
        prev_label = str(existing_lbl["label"]).lower() if existing_lbl else ""

        html_path = self.mail._current_mail_html_dir() / f"{message_id}.html"
        raw_html = html_path.read_text(encoding="utf-8", errors="replace") if html_path.exists() else None

        # 1. Split into `new`, `quote`, `signature`, `footer`
        _lap("load")
        split_res = split_email_parts(msg["body_text"] or "", raw_html=raw_html)
        _lap("split")
        self._check_message_deadline(message_id, "split", deadline, budget_sec)
        new_text = split_res["new"] or (msg["body_text"] or "").strip()
        full_body_for_extract = "\n".join(filter(None, [new_text, split_res.get("footer", "")])).strip() or (msg["body_text"] or "").strip()
        # v0.46 E10: heavy steps see a bounded slice of very large bodies.
        heavy_new_text = new_text[:MAIL_HEAVY_STEP_MAX_CHARS]
        heavy_full_body = full_body_for_extract[:MAIL_HEAVY_STEP_MAX_CHARS]
        sig_meta = extract_signature_metadata(split_res["signature"])

        # 2. Classify (preserving user correction if already corrected by user)
        if existing_lbl and existing_lbl["source"] == "user":
            label = str(existing_lbl["label"])
            confidence = 1.0
            lbl_source = "user"
            lbl_version = self.model_version
        else:
            label, confidence, lbl_source, lbl_version = self.classify_message(
                from_name=msg["from_name"],
                from_addr=msg["from_addr"],
                subject=msg["subject"],
                new_text=heavy_new_text,
                list_unsubscribe=msg["list_unsubscribe"] or "",
                full_body_text=heavy_full_body,
                sender_header=sender_header,
                has_calendar_part=has_calendar_part,
                is_calendar_mime=is_calendar_mime,
            )
        _lap("classify")
        self._check_message_deadline(message_id, "classify", deadline, budget_sec)

        # 3. Extract per label
        extracts_map: dict[str, tuple[str, str, float]] = {}
        action_data: dict[str, Any] | None = None

        if label == "ping":
            plat = (
                detect_calendar_notification(
                    from_addr=msg["from_addr"],
                    subject=msg["subject"],
                    body_text=heavy_full_body,
                    sender_header=sender_header,
                    has_calendar_part=has_calendar_part,
                    is_calendar_mime=is_calendar_mime,
                )
                or match_ping_platform(msg["from_addr"])
                or "Other"
            )
            extracts_map["platform"] = (plat, "rule", 1.0)
        elif label == "information":
            extracts_map = extract_information_fields(
                subject=msg["subject"],
                from_name=msg["from_name"],
                from_addr=msg["from_addr"],
                new_text=heavy_full_body,
                reader_fn=None,
            )
        elif label == "promotion":
            extracts_map = extract_promotion_fields(
                subject=msg["subject"],
                from_name=msg["from_name"],
                from_addr=msg["from_addr"],
                new_text=heavy_full_body,
                reader_fn=None,
            )
        elif label == "email":
            # Check if from last 14 days, user is in To, not an automated sender, and user hasn't replied yet
            age_days = (time.time() - float(msg["date"] or time.time())) / 86400.0
            to_list = json.loads(msg["to_json"] or "[]")
            to_emails = {str(x.get("email") or "").lower() for x in to_list if isinstance(x, dict)}
            user_in_to = not account_email or account_email in to_emails or not to_emails
            is_automated = detect_automated_sender(
                from_name=str(msg.get("from_name") or ""),
                from_addr=str(msg.get("from_addr") or ""),
                list_unsubscribe=str(msg.get("list_unsubscribe") or ""),
                auto_submitted=str(msg.get("auto_submitted") or ""),
                sender_header=sender_header,
            )
            already_replied = bool(msg["answered"]) or (
                bool(account_email) and str(msg.get("from_addr") or "").strip().lower() == account_email
            )
            if not already_replied and msg["thread_id"]:
                with self.mail.db_lock:
                    conn = self.mail._ensure_connection()
                    sent_reply = conn.execute(
                        """
                        SELECT 1 FROM messages
                        WHERE thread_id = ? AND date >= ? AND (LOWER(from_addr) = ? OR UPPER(folder) != 'INBOX')
                          AND id != ?
                        LIMIT 1
                        """,
                        (msg["thread_id"], msg["date"], account_email, message_id),
                    ).fetchone()
                    if sent_reply:
                        already_replied = True

            if not is_automated and age_days <= 14.0 and user_in_to and not already_replied:
                action_data = detect_email_action_heuristic(msg["subject"], heavy_new_text)

        # 4. Save parts, labels, extracts, actions, and update FTS5 (`new` text only)
        _lap("extract")
        self._check_message_deadline(message_id, "extract", deadline, budget_sec)
        now = time.time()
        snippet_new = re.sub(r"\s+", " ", new_text).strip()[:220]
        with self.mail.db_lock:
            conn = self.mail._ensure_connection()
            conn.execute("DELETE FROM parts WHERE message_id = ?", (message_id,))
            for kind, txt in split_res.items():
                if txt:
                    conn.execute(
                        "INSERT INTO parts (message_id, kind, text) VALUES (?, ?, ?)",
                        (message_id, kind, txt),
                    )
            if not split_res["new"] and new_text:
                conn.execute(
                    "INSERT INTO parts (message_id, kind, text) VALUES (?, 'new', ?)",
                    (message_id, new_text),
                )

            if snippet_new:
                conn.execute("UPDATE messages SET snippet = ? WHERE id = ?", (snippet_new, message_id))

            conn.execute("DELETE FROM messages_fts WHERE message_id = ?", (message_id,))
            conn.execute(
                "INSERT INTO messages_fts (message_id, subject, from_name, from_addr, new_text) VALUES (?, ?, ?, ?, ?)",
                (message_id, msg["subject"], msg["from_name"], msg["from_addr"], new_text),
            )

            conn.execute(
                """
                INSERT OR REPLACE INTO labels (message_id, label, confidence, source, model_version, at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (message_id, label, confidence, lbl_source, lbl_version, now),
            )

            conn.execute("DELETE FROM extracts WHERE message_id = ?", (message_id,))
            for fld, (val, src_kind, conf) in extracts_map.items():
                if val:
                    conn.execute(
                        "INSERT INTO extracts (message_id, field, value, source, confidence) VALUES (?, ?, ?, ?, ?)",
                        (message_id, fld, val, src_kind, conf),
                    )

            conn.execute("DELETE FROM actions WHERE message_id = ?", (message_id,))
            if action_data is not None:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO actions (message_id, needs_reply, due_date, ask)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        message_id,
                        1 if action_data.get("needs_reply") else 0,
                        action_data.get("due_date"),
                        str(action_data.get("ask") or ""),
                    ),
                )
            conn.commit()
        _lap("save")

        # Check if we now have >= 50 labelled samples to train the classifier
        # (optional here: once this message's budget is spent, a later message triggers it)
        retrained_in_proc = False
        if self._over_budget(deadline):
            steps["skipped_training"] = 1.0
        else:
            retrained_in_proc = self.maybe_trigger_training()
            _lap("training")

        # 5. Store and link in Brain & Knowledge Store (Section 4.5.5)
        self._check_message_deadline(message_id, "brain_link", deadline, budget_sec)
        self._store_and_link_brain_and_passages(
            msg=msg,
            new_text=heavy_new_text,
            label=label,
            extracts_map=extracts_map,
            sig_meta=sig_meta,
            account_email=account_email,
            account_label=account_label,
            profile_id=bound_profile_id,
            prev_label=prev_label,
        )
        _lap("brain_link")

        # 6. Enqueue non-blocking background translation when unsupported language
        self._maybe_enqueue_message_translation(
            msg=msg,
            label=label,
            new_text=new_text,
            profile_id=bound_profile_id,
        )
        _lap("translation_enqueue")

        # 6.5 Encode vector into `mail_embeddings` incrementally (optional: the idle worker's
        # `backfill_embeddings(batch_limit=40)` picks it up when this message is over budget)
        if self._over_budget(deadline):
            steps["skipped_embeddings"] = 1.0
        else:
            try:
                self.mail.backfill_embeddings(batch_limit=4, message_ids=[message_id])
            except Exception:
                pass
            _lap("embeddings")

        return {
            "message_id": message_id,
            "label": label,
            "confidence": confidence,
            "retrained": retrained_in_proc,
            "subject": str(msg.get("subject") or ""),
            "from_name": str(msg.get("from_name") or ""),
            "from_addr": str(msg.get("from_addr") or ""),
            "folder": str(msg.get("folder") or ""),
            "extracts": {k: v[0] for k, v in extracts_map.items()},
        }

    def _store_and_link_brain_and_passages(
        self,
        msg: dict[str, Any],
        new_text: str,
        label: str,
        extracts_map: dict[str, tuple[str, str, float]],
        sig_meta: dict[str, str],
        account_email: str,
        account_label: str = "",
        profile_id: str | None = None,
        prev_label: str = "",
    ) -> None:
        """
        Section 4.5.5 & M18 §4:
        - Brain (`$source: mail:<message_id>`):
          - Binds to `profile_id` and drops if the profile is locked or deleted.
          - Records the email profile (`account_email` / `account_label` / `user_profile`) on every stored entity with an explicit note.
          - Create `person` ONLY for senders the user has replied to OR received at least 2 `email`-labelled messages from.
          - Create `organization` from sender domain, skipping `FREE_MAIL_DOMAINS` and `noreply@` / `no-reply@` / `notifications@`.
          - Add `order` (`Entities/Orders`) and `promotion` (`Entities/Promotions`) entities.
          - Link `person works_for organization`, `organization has_order order`, `organization has_promotion promotion`.
        - Knowledge store:
          - `add_passages` for `email` and `information` new text (`conversation_id = 'mail'`).
          - Promotions and pings are NOT added to the knowledge store.
        """
        pm = getattr(self.runtime, "passwords", None)
        target_pid = profile_id or (pm.active_profile_id if (pm is not None and pm.unlocked) else None)
        if not target_pid or pm is None or not pm.unlocked or pm.active_profile_id != target_pid:
            return
        profile_vault = pm.get_profile_vault_path(target_pid)
        if not profile_vault or not profile_vault.exists():
            return

        from satz_brain import SatzBrain

        active_brain = getattr(self.runtime, "brain", None)
        t_build = time.monotonic()
        built_new = False
        if active_brain is not None and not getattr(active_brain, "locked", False) and pm.active_profile_id == target_pid:
            brain = active_brain
        else:
            brain = SatzBrain(
                pm.get_profile_brain_dir(target_pid),
                sgs_root=getattr(self.runtime, "sgs_root", None),
                locked=False,
            )
            built_new = True
        # v0.48 M0 (plan v2 R21): time the brain_link sub-steps (counts and milliseconds only).
        stats = self._brain_link_stats()
        stats["messages"] += 1
        if built_new:
            stats["instance_builds"] += 1
            stats["instance_build_ms_total"] += (time.monotonic() - t_build) * 1000.0
        brain = _TimedBrainUpserts(brain, stats)

        message_id = msg["id"]
        acct_id = str(msg.get("account_id") or "")
        from_addr = (msg["from_addr"] or "").strip().lower()
        from_name = (msg["from_name"] or "").strip()
        local_part = from_addr.split("@")[0] if "@" in from_addr else from_addr
        domain = from_addr.split("@")[-1] if "@" in from_addr else ""
        source_tag = f"mail:{message_id}"
        eff_email_prof = (account_email or "").strip().lower() or "mail"
        eff_acct_lbl = (account_label or eff_email_prof).strip()
        email_profile_note = (
            f"\n\n[Note: Indexed from email profile {eff_email_prof} ({eff_acct_lbl}) in user profile '{target_pid}'.]"
        )
        email_profile_rel = (
            [{"type": "from_email_profile", "target": f"[[{eff_email_prof}]]"}]
            if eff_email_prof and "@" in eff_email_prof
            else []
        )

        # Ensure the email profile account itself is recorded in the Brain
        if eff_email_prof and "@" in eff_email_prof:
            brain.upsert_entity(
                entity_type="account",
                name=eff_email_prof,
                summary=f"Email profile {eff_email_prof} ({eff_acct_lbl}) under user profile {target_pid}.",
                attributes={
                    "email": eff_email_prof,
                    "email_profile": eff_email_prof,
                    "account_label": eff_acct_lbl,
                    "user_profile": target_pid,
                    "$source": f"mail_account:{acct_id}",
                },
                content=f"Note: Email profile {eff_email_prof} ({eff_acct_lbl}) stored in user profile '{target_pid}'.",
                aliases=[eff_email_prof],
                source_url=f"mail_account:{acct_id}",
                tier=1,
                actor="mail/pipeline",
            )

        org_name: str | None = None
        is_free_domain = domain in FREE_MAIL_DOMAINS
        is_automated_sender = any(local_part.startswith(p) for p in AUTOMATED_LOCAL_PARTS)

        # Organization creation from sender domain (skipping free-mail and automated senders)
        if domain and not is_free_domain and not is_automated_sender:
            org_name = sig_meta.get("company") or domain.split(".")[0].capitalize()
            brain.upsert_entity(
                entity_type="organization",
                name=org_name,
                summary=f"Organization associated with domain {domain} (email profile: {eff_email_prof}).",
                attributes={
                    "domain": domain,
                    "email_profile": eff_email_prof,
                    "user_profile": target_pid,
                    "$source": source_tag,
                },
                content=f"Organization {org_name} ({domain}).{email_profile_note}",
                relationships=list(email_profile_rel),
                aliases=[domain],
                source_url=source_tag,
                tier=2,
                actor="mail/pipeline",
            )

        # Person / contact routing: human contacts enter `contacts` (`suggested` after >=2 unreplied
        # inbound emails; `active` when replied or sent), and ONLY `status='active'` non-automated
        # humans project into SatzBrain (`Entities/People`).
        person_created_name: str | None = None
        if from_addr and from_addr != account_email and not is_automated_sender:
            with self.mail.db_lock:
                conn = self.mail._ensure_connection()
                email_cnt_row = conn.execute(
                    """
                    SELECT COUNT(*) AS c
                    FROM messages m
                    JOIN labels l ON l.message_id = m.id
                    WHERE LOWER(m.from_addr) = ? AND l.label = 'email'
                    """,
                    (from_addr,),
                ).fetchone()
                email_msg_count = int(email_cnt_row["c"] if email_cnt_row else 0)

                replied_row = conn.execute(
                    """
                    SELECT 1 FROM messages
                    WHERE (LOWER(from_addr) = ? AND answered = 1)
                       OR (UPPER(folder) != 'INBOX' AND LOWER(to_json) LIKE ?)
                    LIMIT 1
                    """,
                    (from_addr, f"%{from_addr}%"),
                ).fetchone()
                user_replied = replied_row is not None

            contacts_mgr = getattr(self.mail, "contacts", None)
            if contacts_mgr is not None:
                ct = contacts_mgr.upsert_contact_from_mail(
                    from_addr,
                    from_name,
                    direction="inbound",
                    account_id=acct_id,
                    sig_meta=sig_meta,
                    headers={
                        "list_unsubscribe": str(msg.get("list_unsubscribe") or ""),
                        "sender": str(msg.get("sender_header") or ""),
                    },
                    is_email_label=(label == "email"),
                    user_replied=user_replied,
                    message_count_hint=email_msg_count,
                    timestamp=float(msg["date"] or time.time()),
                    project_brain=True,
                )
                if ct and ct.get("status") == "active":
                    person_created_name = str(ct.get("display_name") or from_name or local_part)
            elif user_replied or email_msg_count >= 2:
                person_name = from_name or local_part
                person_created_name = person_name
                last_contact_iso = datetime.datetime.fromtimestamp(
                    float(msg["date"] or time.time()), tz=datetime.timezone.utc
                ).strftime("%Y-%m-%d")
                attrs: dict[str, Any] = {
                    "email": from_addr,
                    "last_contact": last_contact_iso,
                    "message_count": email_msg_count,
                    "email_profile": eff_email_prof,
                    "user_profile": target_pid,
                    "$source": source_tag,
                }
                if sig_meta.get("role"):
                    attrs["role"] = sig_meta["role"]
                if sig_meta.get("company") or org_name:
                    attrs["company"] = sig_meta.get("company") or org_name
                if sig_meta.get("phone"):
                    attrs["phone"] = sig_meta["phone"]
                rels = ([{"type": "works_for", "target": f"[[{org_name}]]"}] if org_name else []) + list(email_profile_rel)
                brain.upsert_entity(
                    entity_type="person",
                    name=person_name,
                    summary=f"Mail contact ({from_addr}), {email_msg_count} email messages (email profile: {eff_email_prof}).",
                    attributes=attrs,
                    content=f"Contact {person_name} <{from_addr}>.{email_profile_note}",
                    relationships=rels,
                    aliases=[from_addr],
                    source_url=source_tag,
                    tier=1,
                    actor="mail/pipeline",
                )

        # Order entity (`Entities/Orders`) for `information` emails with an order or tracking number
        if label == "information":
            order_no = extracts_map.get("order_number", ("", "", 0.0))[0]
            tracking_no = extracts_map.get("tracking_number", ("", "", 0.0))[0]
            merchant = extracts_map.get("merchant", ("", "", 0.0))[0] or org_name or from_name or domain
            status_val = extracts_map.get("status", ("ordered", "", 0.0))[0]
            if order_no or tracking_no:
                order_title = f"{merchant} Order {order_no or tracking_no}".strip()
                order_attrs: dict[str, Any] = {
                    "merchant": merchant,
                    "order_number": order_no,
                    "tracking_number": tracking_no,
                    "status": status_val,
                    "total": extracts_map.get("total", ("", "", 0.0))[0],
                    "tracking_url": extracts_map.get("tracking_url", ("", "", 0.0))[0],
                    "email_profile": eff_email_prof,
                    "user_profile": target_pid,
                    "$source": source_tag,
                }
                brain.upsert_entity(
                    entity_type="order",
                    name=order_title,
                    summary=f"Order {order_no or tracking_no} from {merchant} ({status_val} · email profile: {eff_email_prof}).",
                    attributes=order_attrs,
                    content=f"{new_text[:1100]}{email_profile_note}",
                    relationships=list(email_profile_rel),
                    source_url=source_tag,
                    tier=1,
                    actor="mail/pipeline",
                )
                if merchant and not is_free_domain:
                    brain.upsert_entity(
                        entity_type="organization",
                        name=merchant,
                        summary=f"Merchant {merchant} (email profile: {eff_email_prof}).",
                        attributes={
                            "domain": domain,
                            "email_profile": eff_email_prof,
                            "user_profile": target_pid,
                            "$source": source_tag,
                        },
                        relationships=[{"type": "has_order", "target": f"[[{order_title}]]"}, *email_profile_rel],
                        source_url=source_tag,
                        tier=2,
                        actor="mail/pipeline",
                    )

        # Promotion entity (`Entities/Promotions`) for `promotion` emails with a voucher code
        if label == "promotion":
            code = extracts_map.get("voucher_code", ("", "", 0.0))[0]
            company = extracts_map.get("company", ("", "", 0.0))[0] or org_name or from_name or domain
            if code:
                promo_title = f"{company} Promo {code}".strip()
                promo_attrs: dict[str, Any] = {
                    "company": company,
                    "domain": domain,
                    "voucher_code": code,
                    "discount_value": extracts_map.get("discount_value", ("", "", 0.0))[0],
                    "expiry": extracts_map.get("expiry", ("", "", 0.0))[0],
                    "email_profile": eff_email_prof,
                    "user_profile": target_pid,
                    "$source": source_tag,
                }
                brain.upsert_entity(
                    entity_type="promotion",
                    name=promo_title,
                    summary=f"Promo code {code} for {company} (email profile: {eff_email_prof}).",
                    attributes=promo_attrs,
                    content=f"{new_text[:1100]}{email_profile_note}",
                    relationships=list(email_profile_rel),
                    source_url=source_tag,
                    tier=2,
                    actor="mail/pipeline",
                )
                if company and not is_free_domain:
                    brain.upsert_entity(
                        entity_type="organization",
                        name=company,
                        summary=f"Company {company} (email profile: {eff_email_prof}).",
                        attributes={
                            "domain": domain,
                            "email_profile": eff_email_prof,
                            "user_profile": target_pid,
                            "$source": source_tag,
                        },
                        relationships=[{"type": "has_promotion", "target": f"[[{promo_title}]]"}, *email_profile_rel],
                        source_url=source_tag,
                        tier=2,
                        actor="mail/pipeline",
                    )

        # Knowledge store passages: ONLY for `email` and `information` new text (conversation_id = 'mail')
        if prev_label == "information" and label != "information":
            try:
                brain.delete_entities_by_source({source_tag}, entity_type="order")
            except Exception:
                pass
        if (
            prev_label in ("email", "information")
            and label in ("ping", "promotion")
            and hasattr(self.runtime, "store")
            and self.runtime.store is not None
        ):
            mail_url = f"satzmail://message/{message_id}"
            with self.runtime.store_lock:
                try:
                    self.runtime.store.db.execute("DELETE FROM satz_sources WHERE source_id = ?", (source_tag,))
                    self.runtime.store.db.execute("DELETE FROM local_passages WHERE url = ?", (mail_url,))
                    self.runtime.store.db.commit()
                except Exception:
                    pass
        if label in ("email", "information") and new_text and len(new_text.strip()) >= 15:
            entity_name = person_created_name or org_name or from_name or from_addr or "mail"
            mail_url = f"satzmail://message/{message_id}"
            annotated_text = f"[email profile: {eff_email_prof}]\n{new_text}"
            extra_meta = json.dumps({"email_profile": eff_email_prof, "user_profile": target_pid, "account_id": acct_id})
            with self.runtime.store_lock:
                self.runtime.store.db.execute(
                    """
                    INSERT OR REPLACE INTO satz_sources
                    (source_id, conversation_id, url, domain, title, text, extra_json, capture_mode, updated_at)
                    VALUES (?, 'mail', ?, 'mail', ?, ?, ?, 'mail', ?)
                    """,
                    (source_tag, mail_url, f"[{eff_email_prof}] {msg['subject']}", annotated_text, extra_meta, time.time()),
                )
                if getattr(self.runtime, "ingest_queue", None) is not None and not getattr(self.runtime, "pause_learning", False):
                    self.runtime.ingest_queue.put(
                        {
                            "conversation_id": "mail",
                            "source_id": source_tag,
                            "url": mail_url,
                            "domain": domain or "mail",
                            "title": f"[{eff_email_prof}] {msg['subject']}",
                            "text": annotated_text[:4000],
                            "profile_id": target_pid,
                        }
                    )
                try:
                    from src.planck3.util import norm_text

                    self.runtime.store.db.execute(
                        "INSERT OR IGNORE INTO satz_conv_passages (conversation_id, text_norm, url) VALUES ('mail', ?, ?)",
                        (norm_text(annotated_text[:4000]), mail_url),
                    )
                except Exception:
                    pass
                self.runtime.store.db.commit()
