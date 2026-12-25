"""
Local structured Agenda extractor for Satz v0.40 (`upm_agenda` in `planck_store.sqlite`).

Extracts upcoming reservations (lodging/restaurant), flights & trains, events/tickets,
parcel deliveries, bills/subscriptions due, and appointments from mail:
1. `schema.org` JSON-LD scripts in mail HTML (`FlightReservation`, `LodgingReservation`,
   `EventReservation`, `FoodEstablishmentReservation`, `ParcelDelivery`, `Invoice`).
2. Top-30 merchant templates + deterministic date/time parsing on the new part.
3. Optional already-loaded idle Gemma fallback for ambiguous/borderline agenda cues.

Deduplicates across threads (same confirmation/PNR/tracking or same event window)
and groups overlapping reservations/flights/multi-day stays into unified Trip entries.
Also feeds trip destination place interests into `UserProfileModel`.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import html as _html
import json
import re
import sqlite3
import threading
import time
from typing import Any

import satz_sensitive as _ss
import satz_text_clean as _stc

_JSONLD_SCRIPT_RE = re.compile(
    r"<script\b[^>]*type=['\"]application/ld\+json['\"][^>]*>(.*?)</script>",
    re.IGNORECASE | re.DOTALL,
)

_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6,
    "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}

# Top-30 sender domain/brand agenda templates
_TOP30_MERCHANT_TEMPLATES: tuple[tuple[str, str, str], ...] = (
    ("airbnb", "Airbnb", "reservation"),
    ("booking.com", "Booking.com", "reservation"),
    ("expedia", "Expedia", "reservation"),
    ("hotels.com", "Hotels.com", "reservation"),
    ("marriott", "Marriott", "reservation"),
    ("hilton", "Hilton", "reservation"),
    ("hyatt", "Hyatt", "reservation"),
    ("opentable", "OpenTable", "reservation"),
    ("resy", "Resy", "reservation"),
    ("lufthansa", "Lufthansa", "flight"),
    ("united", "United Airlines", "flight"),
    ("delta", "Delta Air Lines", "flight"),
    ("aa.com", "American Airlines", "flight"),
    ("britishairways", "British Airways", "flight"),
    ("airfrance", "Air France", "flight"),
    ("klm", "KLM", "flight"),
    ("swiss", "SWISS", "flight"),
    ("easyjet", "easyJet", "flight"),
    ("ryanair", "Ryanair", "flight"),
    ("bahn", "Deutsche Bahn", "flight"),
    ("eurostar", "Eurostar", "flight"),
    ("sbb", "SBB", "flight"),
    ("sncf", "SNCF", "flight"),
    ("amtrak", "Amtrak", "flight"),
    ("ticketmaster", "Ticketmaster", "event"),
    ("eventbrite", "Eventbrite", "event"),
    ("lu.ma", "Luma", "event"),
    ("luma-mail", "Luma", "event"),
    ("meetup", "Meetup", "event"),
    ("dhl", "DHL", "delivery"),
    ("ups", "UPS", "delivery"),
    ("fedex", "FedEx", "delivery"),
    ("usps", "USPS", "delivery"),
    ("dpd", "DPD", "delivery"),
    ("hermes", "Hermes", "delivery"),
    ("amazon", "Amazon", "delivery"),
    ("stripe", "Stripe", "bill"),
    ("paypal", "PayPal", "bill"),
    ("doctolib", "Doctolib", "appointment"),
    ("calendly", "Calendly", "appointment"),
    ("cal.com", "Cal.com", "appointment"),
)

_CONF_CODE_RE = re.compile(
    r"\b(?:confirmation(?:\s*(?:code|no\.?|number|#))?|booking\s*(?:ref|code|id|#)|"
    r"pnr|record\s*locator|reservation\s*(?:#|id|code))[\s:#-]*([A-Z0-9]{5,12})\b",
    re.IGNORECASE,
)
_FLIGHT_NUM_RE = re.compile(r"\b([A-Z]{2}\s?\d{2,4})\b")
_ROUTE_RE = re.compile(r"\b([A-Z]{3})\s*(?:->|to|–|-|✈)\s*([A-Z]{3})\b")
_AMOUNT_RE = re.compile(r"([€$£¥]\s?\d+(?:[.,]\d{2})?|\d+(?:[.,]\d{2})?\s?(?:EUR|USD|GBP|CHF))", re.IGNORECASE)
_ISO_DATETIME_RE = re.compile(
    r"\b(20\d{2}-\d{2}-\d{2})(?:[T\s](\d{1,2}:\d{2})(?::\d{2})?(?:Z|[+-]\d{2}:?\d{2})?)?\b"
)
_MONTH_DAY_RE = re.compile(
    r"\b(" + "|".join(_MONTHS.keys()) + r")\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(20\d{2}))?"
    r"(?:\s*(?:to|until|through|-|–)\s*(?:(" + "|".join(_MONTHS.keys()) + r")\.?\s+)?(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(20\d{2}))?)?\b",
    re.IGNORECASE,
)
_DAY_MONTH_RE = re.compile(
    r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(" + "|".join(_MONTHS.keys()) + r")\.?(?:\s+(20\d{2}))?"
    r"(?:\s*(?:to|until|through|-|–)\s*(\d{1,2})(?:st|nd|rd|th)?\s*(?:(" + "|".join(_MONTHS.keys()) + r")\.?)?(?:\s+(20\d{2}))?)?\b",
    re.IGNORECASE,
)
_TIME_HM_RE = re.compile(r"\b(?:check[-\s]?in(?:\s+opens)?|at|departs?|departure|starts?|from|eta)?\s*(\d{1,2}:\d{2})\b", re.IGNORECASE)


def ensure_agenda_tables(db_conn: sqlite3.Connection) -> None:
    db_conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS upm_agenda (
            id TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            title TEXT NOT NULL,
            start REAL NOT NULL,
            end REAL NOT NULL DEFAULT 0.0,
            location TEXT NOT NULL DEFAULT '',
            refs_json TEXT NOT NULL DEFAULT '{}',
            source_thread_ids TEXT NOT NULL DEFAULT '[]',
            status TEXT NOT NULL DEFAULT 'upcoming',
            trip_group_id TEXT NOT NULL DEFAULT '',
            updated_at REAL NOT NULL DEFAULT 0.0
        );
        CREATE INDEX IF NOT EXISTS idx_upm_agenda_start ON upm_agenda(start ASC);
        CREATE INDEX IF NOT EXISTS idx_upm_agenda_status ON upm_agenda(status, start ASC);
        """
    )


def _parse_iso_ts(raw: str, *, default_hour: int = 12) -> float:
    s = str(raw or "").strip()
    if not s:
        return 0.0
    try:
        iso = s[:-1] + "+00:00" if s.endswith("Z") else s
        if len(iso) == 10 and re.match(r"^\d{4}-\d{2}-\d{2}$", iso):
            dt = datetime.fromisoformat(iso).replace(hour=default_hour, tzinfo=timezone.utc)
        else:
            dt = datetime.fromisoformat(iso)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        return float(dt.timestamp())
    except Exception:
        return 0.0


def parse_date_window(text: str, *, anchor_ts: float | None = None) -> tuple[float, float, str]:
    """
    Deterministically parses start/end UTC timestamps and optional HH:MM string from email text.
    Uses `anchor_ts` (email Date) to infer missing year cleanly across Dec->Jan year boundaries.
    """
    s = str(text or "")
    if not s:
        return 0.0, 0.0, ""
    anc_dt = datetime.fromtimestamp(float(anchor_ts if anchor_ts else time.time()), tz=timezone.utc)
    default_yr = anc_dt.year

    time_str = ""
    tm = _TIME_HM_RE.search(s)
    hour_val, min_val = 12, 0
    if tm:
        time_str = tm.group(1)
        try:
            hp, mp = time_str.split(":", 1)
            if 0 <= int(hp) <= 23 and 0 <= int(mp) <= 59:
                hour_val, min_val = int(hp), int(mp)
        except Exception:
            time_str = ""

    # 1. Explicit ISO YYYY-MM-DD (optionally two dates for range)
    iso_matches = _ISO_DATETIME_RE.findall(s)
    if iso_matches:
        d0, t0 = iso_matches[0]
        ts0 = _parse_iso_ts(f"{d0}T{t0}:00Z" if t0 else d0, default_hour=hour_val)
        if not t0 and time_str:
            dt0 = datetime.fromtimestamp(ts0, tz=timezone.utc).replace(hour=hour_val, minute=min_val)
            ts0 = dt0.timestamp()
        else:
            time_str = time_str or t0
        ts1 = ts0
        if len(iso_matches) >= 2:
            d1, t1 = iso_matches[1]
            cand1 = _parse_iso_ts(f"{d1}T{t1}:00Z" if t1 else d1, default_hour=11)
            if cand1 >= ts0:
                ts1 = cand1
        return ts0, ts1, time_str

    # 2. Month Day [to [Month] Day] (e.g. "Dec 23 to Dec 29")
    md = _MONTH_DAY_RE.search(s)
    if md:
        m1 = _MONTHS[md.group(1).lower()]
        d1 = int(md.group(2))
        y1 = int(md.group(3)) if md.group(3) else default_yr
        if not md.group(3) and m1 < anc_dt.month - 2:
            y1 += 1
        try:
            dt_start = datetime(y1, m1, d1, hour_val, min_val, tzinfo=timezone.utc)
        except ValueError:
            return 0.0, 0.0, ""
        dt_end = dt_start
        if md.group(5):
            m2 = _MONTHS[md.group(4).lower()] if md.group(4) else m1
            d2 = int(md.group(5))
            y2 = int(md.group(6)) if md.group(6) else (y1 + 1 if m2 < m1 else y1)
            try:
                dt_end = datetime(y2, m2, d2, 11, 0, tzinfo=timezone.utc)
            except ValueError:
                dt_end = dt_start
        return float(dt_start.timestamp()), float(max(dt_start.timestamp(), dt_end.timestamp())), time_str

    # 3. Day Month [to Day [Month]]
    dm = _DAY_MONTH_RE.search(s)
    if dm:
        d1 = int(dm.group(1))
        m1 = _MONTHS[dm.group(2).lower()]
        y1 = int(dm.group(3)) if dm.group(3) else default_yr
        if not dm.group(3) and m1 < anc_dt.month - 2:
            y1 += 1
        try:
            dt_start = datetime(y1, m1, d1, hour_val, min_val, tzinfo=timezone.utc)
        except ValueError:
            return 0.0, 0.0, ""
        dt_end = dt_start
        if dm.group(4):
            d2 = int(dm.group(4))
            m2 = _MONTHS[dm.group(5).lower()] if dm.group(5) else m1
            y2 = int(dm.group(6)) if dm.group(6) else (y1 + 1 if m2 < m1 else y1)
            try:
                dt_end = datetime(y2, m2, d2, 11, 0, tzinfo=timezone.utc)
            except ValueError:
                dt_end = dt_start
        return float(dt_start.timestamp()), float(max(dt_start.timestamp(), dt_end.timestamp())), time_str

    # 4. Relative "today" / "tomorrow"
    low = s.lower()
    if "tomorrow" in low:
        dt = (anc_dt + timedelta(days=1)).replace(hour=hour_val, minute=min_val, second=0, microsecond=0)
        return float(dt.timestamp()), float(dt.timestamp()), time_str
    if "arriving today" in low or "delivery today" in low or "due today" in low:
        dt = anc_dt.replace(hour=hour_val, minute=min_val, second=0, microsecond=0)
        return float(dt.timestamp()), float(dt.timestamp()), time_str
    return 0.0, 0.0, ""


def _fmt_date_range(start_ts: float, end_ts: float) -> str:
    if start_ts <= 0.0:
        return ""
    d0 = datetime.fromtimestamp(start_ts, tz=timezone.utc)
    if end_ts <= start_ts + 43200.0:
        return d0.strftime("%b %d").replace(" 0", " ")
    d1 = datetime.fromtimestamp(end_ts, tz=timezone.utc)
    if d0.month == d1.month and d0.year == d1.year:
        return f"{d0.strftime('%b')} {d0.day} to {d1.day}"
    return f"{d0.strftime('%b')} {d0.day} to {d1.strftime('%b')} {d1.day}"


def _extract_jsonld_objects(html_str: str) -> list[dict[str, Any]]:
    objs: list[dict[str, Any]] = []
    if not html_str or "ld+json" not in html_str.lower():
        return objs
    for m in _JSONLD_SCRIPT_RE.finditer(html_str[:300000]):
        raw_json = _html.unescape(m.group(1)).strip()
        if not raw_json:
            continue
        try:
            parsed = json.loads(raw_json)
        except Exception:
            continue
        stack = [parsed]
        while stack:
            cur = stack.pop(0)
            if isinstance(cur, list):
                stack.extend(cur[:20])
            elif isinstance(cur, dict):
                if isinstance(cur.get("@graph"), list):
                    stack.extend(cur["@graph"][:20])
                if "@type" in cur:
                    objs.append(cur)
    return objs


def _norm_schema_type(raw_t: Any) -> str:
    if isinstance(raw_t, list):
        raw_t = raw_t[0] if raw_t else ""
    s = str(raw_t or "").strip()
    if "/" in s:
        s = s.rsplit("/", 1)[-1]
    return s.lower()


def _address_to_str(addr: Any) -> str:
    if isinstance(addr, str):
        return re.sub(r"\s+", " ", addr).strip()[:120]
    if isinstance(addr, dict):
        parts = [
            addr.get("addressLocality"),
            addr.get("addressRegion"),
            addr.get("addressCountry"),
        ]
        if not any(parts):
            parts = [addr.get("streetAddress"), addr.get("name")]
        return ", ".join(str(p).strip() for p in parts if p and str(p).strip())[:120]
    return ""


def extract_agenda_from_jsonld(
    html_str: str,
    *,
    thread_id: str,
    anchor_ts: float,
) -> list[dict[str, Any]]:
    """Extracts structured schema.org agenda entries from mail HTML."""
    out: list[dict[str, Any]] = []
    for obj in _extract_jsonld_objects(html_str):
        stype = _norm_schema_type(obj.get("@type"))
        res_status = str(obj.get("reservationStatus") or obj.get("deliveryStatus") or "").lower()
        status = "cancelled" if "cancel" in res_status else "upcoming"
        conf = str(obj.get("reservationNumber") or obj.get("confirmationNumber") or obj.get("trackingNumber") or "").strip()

        if stype == "flightreservation":
            rf = obj.get("reservationFor") if isinstance(obj.get("reservationFor"), dict) else {}
            airline = (rf.get("airline") or {}).get("name") if isinstance(rf.get("airline"), dict) else ""
            fnum = str(rf.get("flightNumber") or "").strip()
            dep = (rf.get("departureAirport") or {}) if isinstance(rf.get("departureAirport"), dict) else {}
            arr = (rf.get("arrivalAirport") or {}) if isinstance(rf.get("arrivalAirport"), dict) else {}
            dep_code = str(dep.get("iataCode") or dep.get("name") or "").strip()
            arr_code = str(arr.get("iataCode") or arr.get("name") or "").strip()
            arr_city = str(arr.get("addressLocality") or _address_to_str(arr.get("address")) or arr_code).strip()
            start_ts = _parse_iso_ts(str(rf.get("departureTime") or ""))
            end_ts = _parse_iso_ts(str(rf.get("arrivalTime") or "")) or start_ts
            if start_ts <= 0.0:
                continue
            code_part = f"{airline} {fnum}".strip() or "Flight"
            route_part = f"{dep_code} -> {arr_code}" if (dep_code and arr_code) else (arr_city or dep_code)
            title = f"{code_part} ({route_part})" if route_part else code_part
            out.append(
                {
                    "kind": "flight",
                    "title": title[:140],
                    "start": start_ts,
                    "end": max(start_ts, end_ts),
                    "location": arr_city or arr_code,
                    "refs": {"confirmation": conf, "flight_number": fnum, "carrier": airline, "destination": arr_city or arr_code, "source": "jsonld"},
                    "thread_id": thread_id,
                    "status": status,
                }
            )
        elif stype in {"lodgingreservation", "foodestablishmentreservation"}:
            rf = obj.get("reservationFor") if isinstance(obj.get("reservationFor"), dict) else {}
            name = str(rf.get("name") or obj.get("name") or "").strip()
            loc = _address_to_str(rf.get("address"))
            start_raw = str(obj.get("checkinTime") or obj.get("checkinDate") or obj.get("startTime") or "")
            end_raw = str(obj.get("checkoutTime") or obj.get("checkoutDate") or obj.get("endTime") or "")
            start_ts = _parse_iso_ts(start_raw, default_hour=15)
            end_ts = _parse_iso_ts(end_raw, default_hour=11) or start_ts
            if start_ts <= 0.0 or not name:
                continue
            checkin_hhmm = ""
            if "T" in start_raw:
                tpart = start_raw.split("T", 1)[1][:5]
                if re.match(r"^\d{2}:\d{2}$", tpart):
                    checkin_hhmm = tpart
            out.append(
                {
                    "kind": "reservation",
                    "title": name[:140],
                    "start": start_ts,
                    "end": max(start_ts, end_ts),
                    "location": loc,
                    "refs": {"confirmation": conf, "checkin_time": checkin_hhmm, "destination": loc, "source": "jsonld"},
                    "thread_id": thread_id,
                    "status": status,
                }
            )
        elif stype == "eventreservation":
            rf = obj.get("reservationFor") if isinstance(obj.get("reservationFor"), dict) else {}
            name = str(rf.get("name") or obj.get("name") or "").strip()
            loc_obj = rf.get("location")
            loc = loc_obj.get("name", "") if isinstance(loc_obj, dict) else _address_to_str(loc_obj)
            if isinstance(loc_obj, dict) and not loc:
                loc = _address_to_str(loc_obj.get("address"))
            start_ts = _parse_iso_ts(str(rf.get("startDate") or obj.get("startTime") or ""))
            end_ts = _parse_iso_ts(str(rf.get("endDate") or "")) or start_ts
            if start_ts <= 0.0 or not name:
                continue
            out.append(
                {
                    "kind": "event",
                    "title": name[:140],
                    "start": start_ts,
                    "end": max(start_ts, end_ts),
                    "location": str(loc or ""),
                    "refs": {"confirmation": conf, "source": "jsonld"},
                    "thread_id": thread_id,
                    "status": status,
                }
            )
        elif stype == "parceldelivery":
            carrier = (obj.get("carrier") or {}).get("name") if isinstance(obj.get("carrier"), dict) else "Package"
            item_name = ""
            it_obj = obj.get("itemOffered")
            if isinstance(it_obj, dict):
                item_name = str(it_obj.get("name") or "").strip()
            elif isinstance(it_obj, list) and it_obj and isinstance(it_obj[0], dict):
                item_name = str(it_obj[0].get("name") or "").strip()
            eta_raw = str(obj.get("expectedArrivalUntil") or obj.get("expectedArrivalFrom") or "")
            start_ts = _parse_iso_ts(eta_raw, default_hour=12) or anchor_ts + 86400.0
            loc = _address_to_str(obj.get("deliveryAddress"))
            title = f"{carrier} delivery" + (f": {item_name}" if item_name else "")
            out.append(
                {
                    "kind": "delivery",
                    "title": title[:140],
                    "start": start_ts,
                    "end": start_ts,
                    "location": loc,
                    "refs": {"tracking": conf, "carrier": str(carrier or ""), "source": "jsonld"},
                    "thread_id": thread_id,
                    "status": status,
                }
            )
        elif stype == "invoice":
            prov = (obj.get("provider") or {}).get("name") if isinstance(obj.get("provider"), dict) else str(obj.get("accountId") or "Bill")
            due_raw = str(obj.get("paymentDueDate") or obj.get("paymentDue") or "")
            start_ts = _parse_iso_ts(due_raw, default_hour=9)
            if start_ts <= 0.0:
                continue
            tot_obj = obj.get("totalPaymentDue") or obj.get("minimumPaymentDue") or {}
            amt = ""
            if isinstance(tot_obj, dict) and tot_obj.get("price"):
                cur = str(tot_obj.get("priceCurrency") or "").strip()
                amt = f"{cur} {tot_obj['price']}".strip()
            inv_id = str(obj.get("accountId") or conf or "")
            title = f"{prov} invoice" + (f" ({amt})" if amt else "")
            out.append(
                {
                    "kind": "bill",
                    "title": title[:140],
                    "start": start_ts,
                    "end": start_ts,
                    "location": "",
                    "refs": {"confirmation": inv_id, "amount": amt, "vendor": str(prov), "source": "jsonld"},
                    "thread_id": thread_id,
                    "status": status,
                }
            )
    return out


def _detect_template_vendor(from_name: str, from_addr: str, subject: str, body: str) -> tuple[str, str]:
    hay = f"{from_name} {from_addr} {subject} {body[:400]}".lower()
    for pat, brand, kind in _TOP30_MERCHANT_TEMPLATES:
        if pat in hay:
            return brand, kind
    return "", ""


def extract_agenda_from_template_and_text(
    *,
    from_name: str,
    from_addr: str,
    subject: str,
    new_text: str,
    thread_id: str,
    anchor_ts: float,
    gemma_fallback_fn: Any = None,
) -> list[dict[str, Any]]:
    """Deterministic merchant-template + regex/date extraction with optional loaded Gemma borderline fallback."""
    clean_subj = _stc.clean_title(subject) or subject.strip()
    clean_body = _stc.strip_urls_for_action_check(new_text[:4000])
    combined = f"{clean_subj}\n{clean_body}".strip()
    if not combined:
        return []

    brand, tmpl_kind = _detect_template_vendor(from_name, from_addr, clean_subj, clean_body)
    low = combined.lower()

    # Determine specific agenda kind from cues if not forced by merchant template
    kind = tmpl_kind
    if not kind:
        if any(k in low for k in ("flight", "boarding", "pnr", "departure", "train", "rail", "itinerary")):
            kind = "flight"
        elif any(k in low for k in ("check-in", "check in", "checkout", "reservation confirmed", "hotel", "villa", "host")):
            kind = "reservation"
        elif any(k in low for k in ("ticket", "concert", "conference", "rsvp", "doors open", "event pass")):
            kind = "event"
        elif any(k in low for k in ("out for delivery", "arriving", "tracking", "parcel", "shipment", "carrier")):
            kind = "delivery"
        elif any(k in low for k in ("invoice due", "payment due", "bill due", "auto-pay", "subscription renews")):
            kind = "bill"
        elif any(k in low for k in ("appointment", "consultation", "scheduled with", "booking with")):
            kind = "appointment"

    if not kind:
        if callable(gemma_fallback_fn) and any(k in low for k in ("scheduled", "confirm", "tomorrow", "reminder")):
            try:
                g_res = gemma_fallback_fn(clean_subj, clean_body)
                if isinstance(g_res, dict) and g_res.get("kind") and float(g_res.get("start") or 0.0) > 0.0:
                    return [g_res]
            except Exception:
                pass
        return []

    start_ts, end_ts, time_str = parse_date_window(combined, anchor_ts=anchor_ts)
    if start_ts <= 0.0:
        return []

    conf_m = _CONF_CODE_RE.search(combined)
    conf_code = conf_m.group(1).upper() if conf_m else ""
    amt_m = _AMOUNT_RE.search(combined)
    amt_str = amt_m.group(1).strip() if amt_m else ""
    fnum_m = _FLIGHT_NUM_RE.search(combined) if kind == "flight" else None
    route_m = _ROUTE_RE.search(combined) if kind == "flight" else None

    # Clean entity / venue title without "Reservation confirmed - " prefixes
    title = re.sub(
        r"^(?:re:\s*|fwd:\s*|reminder:\s*|reservation confirmed\s*[-–:]\s*|booking confirmed\s*[-–:]\s*|your\s+receipt\s+from\s+)",
        "",
        clean_subj,
        flags=re.IGNORECASE,
    ).strip() or clean_subj

    loc = ""
    loc_m = re.search(r"\bat\s+([A-Z][A-Za-z0-9'& -]{2,48}?)(?:[.,\n]|$)", combined)
    if loc_m:
        loc = loc_m.group(1).strip()
    if route_m:
        loc = f"{route_m.group(1)} -> {route_m.group(2)}"
        if fnum_m:
            title = f"{brand or 'Flight'} {fnum_m.group(1).replace(' ', '')} ({loc})"
    elif kind == "bill" and amt_str and amt_str not in title:
        title = f"{brand or title} ({amt_str})"

    dest_guess = ""
    dest_m = re.search(r"\b(?:to|in)\s+([A-Z][a-zA-Z]{2,20})\b", title + " " + loc)
    if dest_m and dest_m.group(1).lower() not in {"dec", "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov"}:
        dest_guess = dest_m.group(1)

    return [
        {
            "kind": kind,
            "title": title[:140],
            "start": start_ts,
            "end": max(start_ts, end_ts),
            "location": loc[:120],
            "refs": {
                "confirmation": conf_code,
                "checkin_time": time_str,
                "amount": amt_str,
                "brand": brand,
                "destination": dest_guess or loc[:60],
                "source": "template" if brand else "parser",
            },
            "thread_id": thread_id,
            "status": "cancelled" if "cancelled" in low or "canceled" in low else "upcoming",
        }
    ]


class AgendaExtractor:
    """Extracts, deduplicates, groups trips, and persists mail agenda entries into `upm_agenda`."""

    def __init__(self, runtime: Any) -> None:
        self.runtime = runtime
        self._lock = threading.RLock()

    def _is_unlocked(self) -> bool:
        pm = getattr(self.runtime, "passwords", None)
        return bool(pm is not None and getattr(pm, "unlocked", False) and not getattr(self.runtime, "guest_session", False))

    def _dedupe_key(self, item: dict[str, Any]) -> str:
        refs = item.get("refs") or {}
        ref_id = str(refs.get("confirmation") or refs.get("tracking") or refs.get("flight_number") or "").strip().upper()
        day_bucket = int(float(item.get("start") or 0.0) // 86400.0)
        if ref_id:
            return f"{item['kind']}:ref:{ref_id}"
        norm_title = re.sub(r"[^a-z0-9]+", " ", str(item.get("title") or "").lower()).strip()[:48]
        return f"{item['kind']}:t:{norm_title}:{day_bucket}"

    def extract_and_sync_from_mail(self, *, now: float | None = None, limit: int = 250, allow_llm: bool = True) -> dict[str, Any]:
        if not self._is_unlocked():
            return {"ok": False, "locked": True, "items": []}
        mail = getattr(self.runtime, "mail", None)
        if mail is None:
            return {"ok": True, "items": []}

        cur_now = float(now if now is not None else time.time())
        html_dir = mail._current_mail_html_dir()
        raw_items: list[dict[str, Any]] = []

        with mail.db_lock:
            mconn = mail._ensure_connection()
            rows = mconn.execute(
                """
                SELECT m.id, m.thread_id, m.from_name, m.from_addr, m.subject, m.date,
                       m.body_text, m.has_html, COALESCE(p.text, m.body_text) AS new_text
                FROM messages m
                LEFT JOIN parts p ON p.message_id = m.id AND p.kind = 'new'
                WHERE m.hidden = 0 AND m.date >= ?
                ORDER BY m.date ASC
                LIMIT ?
                """,
                (cur_now - 45.0 * 86400.0, limit),
            ).fetchall()

        for r in rows:
            mid = str(r["id"])
            tid = str(r["thread_id"] or mid)
            m_date = float(r["date"] or cur_now)
            html_str = ""
            if int(r["has_html"] or 0):
                hp = html_dir / f"{mid}.html"
                if hp.exists():
                    try:
                        html_str = hp.read_text(encoding="utf-8", errors="ignore")
                    except Exception:
                        html_str = ""

            found = extract_agenda_from_jsonld(html_str, thread_id=tid, anchor_ts=m_date) if html_str else []
            if not found:
                found = extract_agenda_from_template_and_text(
                    from_name=str(r["from_name"] or ""),
                    from_addr=str(r["from_addr"] or ""),
                    subject=str(r["subject"] or ""),
                    new_text=str(r["new_text"] or r["body_text"] or ""),
                    thread_id=tid,
                    anchor_ts=m_date,
                    gemma_fallback_fn=None if not allow_llm else None,
                )
            raw_items.extend(found)

        # Dedupe across threads
        deduped: dict[str, dict[str, Any]] = {}
        for it in raw_items:
            dk = self._dedupe_key(it)
            if dk not in deduped:
                deduped[dk] = {
                    **it,
                    "id": "ag_" + hashlib.sha1(dk.encode("utf-8")).hexdigest()[:12],
                    "threads": [it["thread_id"]],
                }
            else:
                prev = deduped[dk]
                if it["thread_id"] not in prev["threads"]:
                    prev["threads"].append(it["thread_id"])
                if it.get("status") == "cancelled":
                    prev["status"] = "cancelled"
                # Prefer JSON-LD / richer refs / longer location
                if (it.get("refs") or {}).get("source") == "jsonld" and (prev.get("refs") or {}).get("source") != "jsonld":
                    prev["title"] = it["title"]
                    prev["start"] = it["start"]
                    prev["end"] = it["end"]
                elif it.get("end", 0.0) > prev.get("end", 0.0):
                    prev["end"] = it["end"]
                prev_refs = dict(prev.get("refs") or {})
                for rk, rv in (it.get("refs") or {}).items():
                    if rv and not prev_refs.get(rk):
                        prev_refs[rk] = rv
                prev["refs"] = prev_refs
                if it.get("location") and len(it["location"]) > len(prev.get("location") or ""):
                    prev["location"] = it["location"]

        items = sorted(deduped.values(), key=lambda x: (float(x["start"]), x["kind"]))

        # Group overlapping travel items or multi-day stays into unified Trip entries
        travel = [x for x in items if x["kind"] in ("reservation", "flight") and x["status"] != "cancelled"]
        trip_items: list[dict[str, Any]] = []
        used_in_trip: set[str] = set()
        for idx, anchor in enumerate(travel):
            if anchor["id"] in used_in_trip:
                continue
            group = [anchor]
            g_start = float(anchor["start"])
            g_end = float(anchor["end"] or anchor["start"])
            for cand in travel[idx + 1 :]:
                if cand["id"] in used_in_trip:
                    continue
                cs = float(cand["start"])
                ce = float(cand["end"] or cs)
                if cs <= g_end + 36.0 * 3600.0 and ce >= g_start - 36.0 * 3600.0:
                    group.append(cand)
                    g_start = min(g_start, cs)
                    g_end = max(g_end, ce)

            # Create a Trip item if 2+ overlapping travel items OR multi-day reservation (>= 36h)
            if len(group) >= 2 or (anchor["kind"] == "reservation" and (g_end - g_start) >= 36.0 * 3600.0):
                for g in group:
                    used_in_trip.add(g["id"])
                trip_id = "trip_" + hashlib.sha1("|".join(sorted(g["id"] for g in group)).encode("utf-8")).hexdigest()[:12]
                for g in group:
                    g["trip_group_id"] = trip_id
                dest = next(
                    (
                        str((g.get("refs") or {}).get("destination") or g.get("location") or "")
                        for g in group
                        if str((g.get("refs") or {}).get("destination") or g.get("location") or "").strip()
                    ),
                    "",
                )
                primary_stay = next((g for g in group if g["kind"] == "reservation"), group[0])
                checkin = str((primary_stay.get("refs") or {}).get("checkin_time") or "")
                date_span = _fmt_date_range(g_start, g_end)
                detail_tail = primary_stay["title"] + (f", check-in {checkin}" if checkin else "")
                trip_prefix = f"Trip to {dest}" if dest else "Trip"
                trip_title = f"{trip_prefix} · {date_span}: {detail_tail}" if date_span else f"{trip_prefix}: {detail_tail}"
                trip_threads: list[str] = []
                for g in group:
                    for th in g["threads"]:
                        if th not in trip_threads:
                            trip_threads.append(th)
                trip_items.append(
                    {
                        "id": trip_id,
                        "kind": "trip",
                        "title": trip_title[:160],
                        "start": g_start,
                        "end": g_end,
                        "location": dest,
                        "refs": {
                            "child_ids": [g["id"] for g in group],
                            "checkin_time": checkin,
                            "destination": dest,
                            "confirmation": str((primary_stay.get("refs") or {}).get("confirmation") or ""),
                        },
                        "threads": trip_threads,
                        "status": "upcoming",
                        "trip_group_id": trip_id,
                    }
                )
                # Feed trip destination as temporary place interest into UserProfileModel
                pm = getattr(self.runtime, "profile_model", None)
                if pm is not None and dest:
                    pm.add_agenda_place_interest(dest, trip_end_ts=g_end, ts=cur_now)

        all_to_persist = [x for x in items if x["id"] not in used_in_trip] + trip_items

        with self._lock, self.runtime.store_lock:
            ensure_agenda_tables(self.runtime.store.db)
            existing_done = {
                str(r["id"]): str(r["status"])
                for r in self.runtime.store.db.execute("SELECT id, status FROM upm_agenda WHERE status = 'done'").fetchall()
            }
            for row_it in all_to_persist:
                st = existing_done.get(row_it["id"], row_it["status"])
                self.runtime.store.db.execute(
                    """
                    INSERT INTO upm_agenda (id, kind, title, start, end, location, refs_json, source_thread_ids, status, trip_group_id, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        kind = excluded.kind,
                        title = excluded.title,
                        start = excluded.start,
                        end = excluded.end,
                        location = excluded.location,
                        refs_json = excluded.refs_json,
                        source_thread_ids = excluded.source_thread_ids,
                        status = CASE WHEN upm_agenda.status = 'done' THEN 'done' ELSE excluded.status END,
                        trip_group_id = excluded.trip_group_id,
                        updated_at = excluded.updated_at
                    """,
                    (
                        row_it["id"],
                        row_it["kind"],
                        row_it["title"],
                        float(row_it["start"]),
                        float(row_it["end"]),
                        row_it.get("location") or "",
                        json.dumps(row_it.get("refs") or {}, ensure_ascii=False)[:1500],
                        json.dumps(row_it.get("threads") or [], ensure_ascii=False)[:1000],
                        st,
                        row_it.get("trip_group_id") or "",
                        cur_now,
                    ),
                )
            self.runtime.store.db.commit()

        return {"ok": True, "count": len(all_to_persist), "items": all_to_persist}

    def list_coming_up(self, *, now: float | None = None, days: int = 14) -> list[dict[str, Any]]:
        if not self._is_unlocked():
            return []
        cur_now = float(now if now is not None else time.time())
        end_win = cur_now + float(days) * 86400.0
        with self._lock, self.runtime.store_lock:
            ensure_agenda_tables(self.runtime.store.db)
            rows = self.runtime.store.db.execute(
                """
                SELECT * FROM upm_agenda
                WHERE status = 'upcoming' AND (start <= ? AND COALESCE(NULLIF(end, 0.0), start) >= ?)
                ORDER BY start ASC
                LIMIT 20
                """,
                (end_win, cur_now - 12.0 * 3600.0),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            try:
                refs = json.loads(str(r["refs_json"] or "{}"))
            except Exception:
                refs = {}
            try:
                tids = json.loads(str(r["source_thread_ids"] or "[]"))
            except Exception:
                tids = []
            st_ts = float(r["start"] or 0.0)
            out.append(
                {
                    "id": str(r["id"]),
                    "kind": str(r["kind"]),
                    "title": str(r["title"]),
                    "start": st_ts,
                    "end": float(r["end"] or st_ts),
                    "day_label": datetime.fromtimestamp(st_ts, tz=timezone.utc).strftime("%a, %b %d").replace(" 0", " "),
                    "location": str(r["location"] or ""),
                    "refs": refs,
                    "source_thread_ids": tids,
                    "status": str(r["status"]),
                }
            )
        return out

    def list_needs_you_candidates(self, *, now: float | None = None, hours: float = 48.0) -> list[dict[str, Any]]:
        """Returns upcoming actionable agenda items within 48h (check-in tomorrow, bill due, delivery today)."""
        if not self._is_unlocked():
            return []
        cur_now = float(now if now is not None else time.time())
        horizon = cur_now + hours * 3600.0
        items = self.list_coming_up(now=cur_now, days=3)
        urgent: list[dict[str, Any]] = []
        for it in items:
            if it["start"] <= horizon and it["kind"] in {"trip", "reservation", "flight", "delivery", "bill", "appointment"}:
                urgent.append(it)
        return urgent

    def mark_done(self, agenda_id: str, *, done: bool = True) -> dict[str, Any]:
        if not self._is_unlocked():
            return {"ok": False, "error": "Profile is locked."}
        status_val = "done" if done else "upcoming"
        with self._lock, self.runtime.store_lock:
            ensure_agenda_tables(self.runtime.store.db)
            self.runtime.store.db.execute(
                "UPDATE upm_agenda SET status = ?, updated_at = ? WHERE id = ?",
                (status_val, time.time(), str(agenda_id or "").strip()),
            )
            self.runtime.store.db.commit()
        return {"ok": True, "id": agenda_id, "status": status_val}
