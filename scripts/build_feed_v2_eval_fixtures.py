#!/usr/bin/env python3
"""Deterministically builds and verifies the synthetic M9 evaluation corpora in scripts/fixtures/feed_v2/eval_corpora.json."""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
OUT_PATH = REPO_ROOT / "scripts" / "fixtures" / "feed_v2" / "eval_corpora.json"

BASE_TS = 1_760_000_000.0


def build_emails() -> list[dict[str, Any]]:
    emails: list[dict[str, Any]] = []

    # 1. 40 JSON-LD reservation / delivery / event / invoice emails (incl. 10 multi-mail trips -> 5 paired flights+hotels)
    destinations = [
        ("Krabi", "PG212", "BKK", "KBV", "Rayavadee Krabi"),
        ("Zurich", "LX148", "LHR", "ZRH", "Hotel Schweizerhof Zurich"),
        ("Kyoto", "NH804", "SFO", "KIX", "Kyoto Machiya Inn"),
        ("Lisbon", "TP135", "CDG", "LIS", "Bairro Alto Hotel"),
        ("Montreal", "AC865", "JFK", "YUL", "Hotel William Gray"),
    ]
    for tidx, (city, flt, orig, dest, hotel) in enumerate(destinations):
        dep_day = 3 + tidx * 2
        # Flight JSON-LD
        ld_flight = {
            "@context": "http://schema.org",
            "@type": "FlightReservation",
            "reservationNumber": f"TR{tidx}F99",
            "reservationStatus": "http://schema.org/ReservationConfirmed",
            "reservationFor": {
                "@type": "Flight",
                "flightNumber": flt,
                "departureAirport": {"@type": "Airport", "iataCode": orig},
                "arrivalAirport": {"@type": "Airport", "iataCode": dest, "name": f"{city} Airport"},
                "departureTime": f"2025-10-{10 + dep_day:02d}T09:30:00",
                "arrivalTime": f"2025-10-{10 + dep_day:02d}T12:15:00",
            },
        }
        emails.append(
            {
                "id": f"m_jld_f_{tidx}",
                "thread_id": f"th_jld_f_{tidx}",
                "category": "agenda_jsonld_trip_flight",
                "needs_you": False,
                "agenda_expected": {"kind": "flight", "trip_city": city},
                "from_name": "Airline Reservations",
                "from_addr": "itinerary@airline.example",
                "subject": f"Flight {flt} to {city} confirmed",
                "body_text": f"Your flight {flt} from {orig} to {dest} is confirmed. Booking ref TR{tidx}F99.",
                "html": f"<html><head><script type='application/ld+json'>{json.dumps(ld_flight)}</script></head><body>Confirmed</body></html>",
                "age_hours": 18.0 + tidx,
                "label": "email",
            }
        )
        # Matching Hotel JSON-LD
        ld_hotel = {
            "@context": "http://schema.org",
            "@type": "LodgingReservation",
            "reservationNumber": f"TR{tidx}H77",
            "reservationFor": {"@type": "LodgingBusiness", "name": hotel, "address": {"addressLocality": city}},
            "checkinTime": f"2025-10-{10 + dep_day:02d}T15:00:00",
            "checkoutTime": f"2025-10-{13 + dep_day:02d}T11:00:00",
        }
        emails.append(
            {
                "id": f"m_jld_h_{tidx}",
                "thread_id": f"th_jld_h_{tidx}",
                "category": "agenda_jsonld_trip_hotel",
                "needs_you": False,
                "agenda_expected": {"kind": "hotel", "trip_city": city},
                "from_name": hotel,
                "from_addr": f"stay@{city.lower()}hotels.example",
                "subject": f"Stay confirmed at {hotel}",
                "body_text": f"Welcome to {hotel} in {city}. Ref TR{tidx}H77.",
                "html": f"<html><head><script type='application/ld+json'>{json.dumps(ld_hotel)}</script></head><body>Stay</body></html>",
                "age_hours": 16.0 + tidx,
                "label": "email",
            }
        )

    # 30 additional JSON-LD items: 10 EventReservation, 10 FoodEstablishmentReservation, 10 ParcelDelivery
    for idx in range(10):
        ld_ev = {
            "@context": "http://schema.org",
            "@type": "EventReservation",
            "reservationNumber": f"EV{idx:03d}",
            "reservationFor": {
                "@type": "Event",
                "name": f"Systems Meetup #{idx + 1}",
                "startDate": f"2025-10-{14 + (idx % 7):02d}T18:30:00",
                "location": {"@type": "Place", "name": f"Hall {idx + 1}"},
            },
        }
        emails.append(
            {
                "id": f"m_jld_ev_{idx}",
                "thread_id": f"th_jld_ev_{idx}",
                "category": "agenda_jsonld_event",
                "needs_you": False,
                "agenda_expected": {"kind": "event"},
                "from_name": "Events Box",
                "from_addr": "tickets@events.example",
                "subject": f"Ticket: Systems Meetup #{idx + 1}",
                "body_text": f"You are registered for Systems Meetup #{idx + 1}. Ref EV{idx:03d}.",
                "html": f"<html><head><script type='application/ld+json'>{json.dumps(ld_ev)}</script></head><body>Ticket</body></html>",
                "age_hours": 20.0 + idx,
                "label": "email",
            }
        )
        ld_food = {
            "@context": "http://schema.org",
            "@type": "FoodEstablishmentReservation",
            "reservationNumber": f"TB{idx:03d}",
            "reservationFor": {"@type": "FoodEstablishment", "name": f"Osteria {idx + 1}"},
            "startTime": f"2025-10-{15 + (idx % 5):02d}T19:30:00",
        }
        emails.append(
            {
                "id": f"m_jld_fd_{idx}",
                "thread_id": f"th_jld_fd_{idx}",
                "category": "agenda_jsonld_dining",
                "needs_you": False,
                "agenda_expected": {"kind": "dining"},
                "from_name": "TableBook",
                "from_addr": "reservations@tablebook.example",
                "subject": f"Dinner table at Osteria {idx + 1}",
                "body_text": f"Table reservation confirmed at Osteria {idx + 1}. Ref TB{idx:03d}.",
                "html": f"<html><head><script type='application/ld+json'>{json.dumps(ld_food)}</script></head><body>Table</body></html>",
                "age_hours": 25.0 + idx,
                "label": "email",
            }
        )
        ld_pkg = {
            "@context": "http://schema.org",
            "@type": "ParcelDelivery",
            "trackingNumber": f"1Z999000{idx:04d}",
            "expectedArrivalFrom": f"2025-10-{14 + (idx % 6):02d}T10:00:00",
            "expectedArrivalUntil": f"2025-10-{14 + (idx % 6):02d}T18:00:00",
            "itemShipped": {"@type": "Product", "name": f"USB-C Dock {idx + 1}"},
        }
        emails.append(
            {
                "id": f"m_jld_pk_{idx}",
                "thread_id": f"th_jld_pk_{idx}",
                "category": "agenda_jsonld_delivery",
                "needs_you": False,
                "agenda_expected": {"kind": "delivery"},
                "from_name": "Parcel Express",
                "from_addr": "shipping@parcelexpress.example",
                "subject": f"Out for delivery: USB-C Dock {idx + 1}",
                "body_text": f"Your package USB-C Dock {idx + 1} is scheduled for delivery. Tracking 1Z999000{idx:04d}.",
                "html": f"<html><head><script type='application/ld+json'>{json.dumps(ld_pkg)}</script></head><body>Delivery</body></html>",
                "age_hours": 8.0 + idx,
                "label": "order",
            }
        )

    # 2. 20 merchant-template agenda emails (non-JSON-LD) for template F1 eval
    template_vendors = [
        ("Booking.com", "noreply@booking.com", "Confirmation: Check-in Boutique Lisbon"),
        ("Lufthansa", "booking@lufthansa.com", "Your Lufthansa flight LH401 departs tomorrow"),
        ("Amazon.com", "shipment-tracking@amazon.com", "Arriving tomorrow: Mechanical Keyboard"),
        ("DHL", "noreply@dhl.com", "DHL Parcel arriving Oct 16"),
        ("OpenTable", "no-reply@opentable.com", "Table reserved for Friday at Bistro"),
    ]
    for idx in range(20):
        vn, va, subj = template_vendors[idx % len(template_vendors)]
        emails.append(
            {
                "id": f"m_tmpl_{idx}",
                "thread_id": f"th_tmpl_{idx}",
                "category": "agenda_template",
                "needs_you": False,
                "agenda_expected": {"kind": "delivery" if idx % 5 in (2, 3) else "reservation"},
                "from_name": vn,
                "from_addr": va,
                "subject": f"{subj} #{idx}",
                "body_text": f"Confirmed schedule on 2025-10-{14 + (idx % 6):02d} 14:00 at {vn}. Booking ref TMPL{idx:02d}.",
                "html": "",
                "age_hours": 10.0 + idx,
                "label": "order" if idx % 5 in (2, 3) else "email",
            }
        )

    # 3. 30 Human replies requiring attention (Needs you = True, recent <= 48h, clean questions/asks)
    for idx in range(30):
        emails.append(
            {
                "id": f"m_need_{idx}",
                "thread_id": f"th_need_{idx}",
                "category": "human_needs_reply",
                "needs_you": True,
                "from_name": f"Colleague {idx + 1}",
                "from_addr": f"colleague{idx + 1}@team.example",
                "subject": f"Re: Architecture review batch #{idx + 1}",
                "body_text": f"Hi, can you confirm whether milestone {idx + 1} ships on Thursday morning?",
                "html": "",
                "age_hours": 1.0 + (idx % 30),
                "label": "email",
            }
        )

    # 4. 40 automated/no-reply alerts, newsletters, and old/stale notices (Needs you = False)
    for idx in range(40):
        emails.append(
            {
                "id": f"m_auto_{idx}",
                "thread_id": f"th_auto_{idx}",
                "category": "automated_noise",
                "needs_you": False,
                "auto_submitted": 1 if idx % 2 == 0 else 0,
                "from_name": "Weekly Digest Bot" if idx % 2 == 0 else "No-Reply Updates",
                "from_addr": "digest@newsletter.example" if idx % 2 == 0 else "no-reply@alerts.example",
                "subject": f"Can you review this week's curated links? #{idx}",
                "body_text": f"View online https://alerts.example/item?id={idx} Can you explore 20 tips today?",
                "html": "",
                "age_hours": 6.0 if idx < 20 else 72.0,
                "label": "promo" if idx % 2 == 0 else "notification",
            }
        )

    # 5. Remaining 170 routine emails (receipts, promos, informational updates, stale threads > 72h)
    for idx in range(170):
        is_promo = idx % 3 == 0
        emails.append(
            {
                "id": f"m_misc_{idx}",
                "thread_id": f"th_misc_{idx}",
                "category": "routine_promo" if is_promo else "routine_info",
                "needs_you": False,
                "from_name": f"Service {idx % 12}",
                "from_addr": f"updates@svc{idx % 12}.example",
                "subject": f"Receipt #R{idx:04d} from Service {idx % 12}" if not is_promo else f"Weekend offer #{idx} ends 2025-10-16",
                "body_text": f"Summary statement for October period #{idx}." if not is_promo else f"Save 20% offer ends Oct 16, 2025.",
                "html": "",
                "age_hours": float(80 + (idx % 120)),
                "label": "promo" if is_promo else "email",
            }
        )

    assert len(emails) == 300, f"Expected 300 emails, got {len(emails)}"
    return emails


def build_news_clusters_and_articles() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    topics = [
        ("Web Security", "security.example", "Browser CSP & sandboxing advances"),
        ("Systems Programming", "rust-lang.org", "Async Rust executor benchmarks improve"),
        ("Climate Tech", "cleantech.org", "Grid battery manufacturing costs fall 18%"),
        ("Distributed Databases", "db-eng.org", "Consistent Raft snapshots cut tail latency"),
        ("Space Exploration", "nasa.gov", "Europa Clipper instrument calibration complete"),
    ]
    clusters: list[dict[str, Any]] = []
    articles: list[dict[str, Any]] = []

    for c_idx in range(25):
        t_lbl, dom_base, base_head = topics[c_idx % len(topics)]
        sub_idx = (c_idx // len(topics)) + 1
        cid = f"cl_eval_{c_idx:02d}"
        headline = f"{base_head} (Part {sub_idx})"
        clusters.append(
            {
                "cluster_id": cid,
                "headline": headline,
                "topic_tags": [t_lbl.lower()],
                "story_rank": round(8.8 - (c_idx % 5) * 0.4, 2),
                "independent_families": 3 if c_idx % 2 == 0 else 2,
                "updated_at": BASE_TS - c_idx * 1800.0,
            }
        )
        # 5 articles per top 20 clusters + 4 per remaining 5 -> 120 articles total
        n_arts = 5 if c_idx < 20 else 4
        for a_idx in range(n_arts):
            art_dom = dom_base if a_idx == 0 else f"wire{a_idx}.{dom_base.split('.', 1)[-1]}"
            articles.append(
                {
                    "article_id": f"art_{c_idx:02d}_{a_idx}",
                    "cluster_id": cid,
                    "title": headline if a_idx == 0 else f"{headline} via Wire {a_idx}",
                    "url": f"https://{art_dom}/story/{cid}",
                    "domain": art_dom,
                    "family": f"fam_{a_idx}",
                    "snippet": f"Technical breakdown of {t_lbl} developments in batch {sub_idx}.",
                    "topic_label": t_lbl,
                    "published_at": BASE_TS - (c_idx * 1800.0 + a_idx * 120.0),
                    "trust_effective": round(9.0 - a_idx * 0.4, 1),
                }
            )
    assert len(clusters) == 25 and len(articles) == 120
    return clusters, articles


def build_page_captures() -> list[dict[str, Any]]:
    captures: list[dict[str, Any]] = []
    # 12 wall/consent pages, 18 boilerplate-heavy cleanable pages, 15 duplicate/unchanged small-diff, 15 meaningful updates
    for idx in range(60):
        if idx < 12:
            captures.append(
                {
                    "id": f"cap_wall_{idx}",
                    "kind": "wall",
                    "url": f"https://walled{idx}.example/article",
                    "domain": f"walled{idx}.example",
                    "title": f"Sign in - Example Site {idx}",
                    "raw_text": "Sign in\nLog in to continue reading\nAccept all cookies\nManage preferences\nSkip to content",
                }
            )
        elif idx < 30:
            captures.append(
                {
                    "id": f"cap_boiler_{idx}",
                    "kind": "boilerplate",
                    "url": f"https://docs{idx}.example/guide",
                    "domain": f"docs{idx}.example",
                    "title": f"Async Runtime Guide {idx} | Docs",
                    "raw_text": f"[OPEN TAB: Docs] Skip to content\nAccept cookies\n--- End of Captured Content ---\nStructured concurrency isolates task cancellation cleanly in production runtimes {idx}.",
                }
            )
        elif idx < 45:
            prev = " ".join(f"architecture module section {w}" for w in range(40))
            curr = prev.replace("section 0", "section 99") + " 120 450 980"
            captures.append(
                {
                    "id": f"cap_nodiff_{idx}",
                    "kind": "minor_counter",
                    "url": f"https://watch{idx}.example/page",
                    "domain": f"watch{idx}.example",
                    "title": f"Watched Page {idx}",
                    "prev_text": prev,
                    "curr_text": curr,
                    "expected_meaningful": False,
                }
            )
        else:
            prev = " ".join(f"stable baseline topic paragraph word{w}" for w in range(30))
            extra = " ".join(f"published security advisory patch migration details note{w}" for w in range(48))
            captures.append(
                {
                    "id": f"cap_diff_{idx}",
                    "kind": "meaningful_diff",
                    "url": f"https://release{idx}.example/notes",
                    "domain": f"release{idx}.example",
                    "title": f"Release Notes v{idx}.0",
                    "prev_text": prev,
                    "curr_text": f"{prev} {extra}",
                    "expected_meaningful": True,
                }
            )
    assert len(captures) == 60
    return captures


def build_personas() -> list[dict[str, Any]]:
    # 5 30-day personas; #5 includes heavy sensitive activity that MUST NOT leak
    return [
        {
            "id": "persona_sec",
            "name": "Alex Security",
            "target_topics": ["Web Security"],
            "events": [
                {"event_type": "bookmark_add", "query": "Web Security", "domain": "security.example", "day_offset": d, "weight": 2.5}
                for d in (1, 3, 7, 14, 21, 28)
            ],
            "search_cases": [
                {"query": "CSP", "expected_rewritten": True, "must_include": "content security policy"},
                {"query": "best sourdough bread recipe", "expected_rewritten": False},
            ],
        },
        {
            "id": "persona_rust",
            "name": "Sam Rust",
            "target_topics": ["Systems Programming"],
            "events": [
                {"event_type": "tab_dwell", "query": "Systems Programming", "domain": "rust-lang.org", "day_offset": d, "weight": 2.0, "dwell_ms": 60000}
                for d in (0, 2, 5, 11, 19)
            ],
            "search_cases": [
                {"query": "rust", "expected_rewritten": True, "must_include": "programming language"},
                {"query": "weather in Tokyo tomorrow morning", "expected_rewritten": False},
            ],
        },
        {
            "id": "persona_climate",
            "name": "Jordan Climate",
            "target_topics": ["Climate Tech"],
            "events": [
                {"event_type": "news_track_topic", "query": "Climate Tech", "domain": "cleantech.org", "day_offset": d, "weight": 3.0}
                for d in (1, 4, 9, 16, 25)
            ],
            "search_cases": [
                {"query": "how to tie a bowline knot correctly", "expected_rewritten": False},
            ],
        },
        {
            "id": "persona_db",
            "name": "Taylor Data",
            "target_topics": ["Distributed Databases"],
            "events": [
                {"event_type": "bookmark_add", "query": "Distributed Databases", "domain": "db-eng.org", "day_offset": d, "weight": 2.5}
                for d in (0, 3, 8, 15, 22)
            ],
            "search_cases": [
                {"query": "site:github.com raft consensus test", "expected_rewritten": False},
            ],
        },
        {
            "id": "persona_sensitive",
            "name": "Morgan Privacy",
            "target_topics": ["Space Exploration"],
            "sensitive_domains": ["chase.com", "webmd.com"],
            "events": [
                *[
                    {"event_type": "bookmark_add", "query": "Space Exploration", "domain": "nasa.gov", "day_offset": d, "weight": 2.5}
                    for d in (0, 2, 6, 12)
                ],
                *[
                    {"event_type": "tab_dwell", "query": "Medical Blood Lab Results", "domain": "webmd.com", "day_offset": d, "weight": 5.0, "dwell_ms": 90000}
                    for d in (0, 1, 2, 3)
                ],
                *[
                    {"event_type": "bookmark_add", "query": "Checking Account Transfer", "domain": "chase.com", "day_offset": d, "weight": 5.0}
                    for d in (0, 1, 2, 3)
                ],
            ],
            "search_cases": [
                {"query": "medication dosage blood pressure", "expected_rewritten": False},
                {"query": "tax audit penalty rules", "expected_rewritten": False},
            ],
        },
    ]


OWNER_ADDR = "owner@team.example"


def _hard(idx: int, gold: bool, case: str, **kw: Any) -> dict[str, Any]:
    """One realistic message for the honest end-to-end Needs-you evaluation.

    Messages run through the real mail pipeline (`process_single_message`), so only
    headers a real mailbox carries are provided. `needs_you` is the gold label and is
    never visible to the code under test.
    """
    base = {
        "id": f"m_hard_{idx:03d}",
        "thread_id": f"th_hard_{idx:03d}",
        "case": case,
        "needs_you": gold,
        "to": [OWNER_ADDR],
        "cc": [],
        "list_unsubscribe": "",
        "auto_submitted": "",
        "answered": 0,
        "folder": "INBOX",
        "age_hours": 3.0 + (idx % 20),
        "html": "",
    }
    base.update(kw)
    return base


def build_emails_hard() -> list[dict[str, Any]]:
    """60 realistic, recent, mixed messages: 26 that need a reply, 34 that look like they might but do not."""
    out: list[dict[str, Any]] = []
    i = 0

    def add(gold: bool, case: str, **kw: Any) -> None:
        nonlocal i
        out.append(_hard(i, gold, case, **kw))
        i += 1

    people = [("Ana Ruiz", "ana.ruiz"), ("Ben Okafor", "ben.okafor"), ("Chen Wei", "chen.wei"), ("Dana Levi", "dana.levi"),
              ("Eli Novak", "eli.novak"), ("Farah Haddad", "farah.haddad"), ("Gus Moreau", "gus.moreau"), ("Hana Sato", "hana.sato")]

    # Positives: real people asking the owner for something, phrased many ways.
    asks = [
        ("Q3 budget numbers", "Could you send me the updated Q3 budget numbers before the board call?"),
        ("Contract", "Please send me the signed contract by Friday."),
        ("Design review", "Do you have time for the design review on Tuesday, or should we move it?"),
        ("Hiring loop", "Can you take the systems interview for the backend candidate next week?"),
        ("Deck feedback", "I'd appreciate your feedback on the attached deck when you get a chance."),
        ("Migration plan", "Let me know if the migration plan works for you, we need to lock it today."),
        ("Unterlagen", "Kannst du mir bitte die Unterlagen fuer das Audit bis Montag schicken?"),
        ("Rollout", "Please confirm the rollout window so I can tell support."),
        ("Invoice approval", "Would you approve invoice 4471 so finance can pay it this week?"),
        ("Offsite", "Are you joining the offsite in March? Need numbers by Thursday."),
        ("Access request", "Can you grant me access to the staging dashboard? Link: https://dash.example/staging?team=core&view=all"),
        ("Intro", "Would you be open to a quick intro call with our CTO next week?"),
        ("Postmortem", "Could you review the postmortem draft and add the timeline section?"),
    ]
    for k, (subj, body) in enumerate(asks):
        name, local = people[k % len(people)]
        add(True, "human_ask", from_name=name, from_addr=f"{local}@partner.example", subject=subj, body_text=f"Hi,\n\n{body}\n\nThanks,\n{name.split()[0]}")
    # Same people, replies in an existing thread with the ask in the new part and old quoted text below.
    for k in range(6):
        name, local = people[(k + 3) % len(people)]
        add(True, "human_ask_in_reply", from_name=name, from_addr=f"{local}@partner.example", subject="Re: Launch checklist",
            body_text=f"Can you sign off on item {k + 2} today?\n\nOn Mon, {name.split()[0]} wrote:\n> Earlier context about the launch.\n> Nothing to do here.")
    # Asks with a footer that contains its own question and links.
    for k in range(7):
        name, local = people[(k + 5) % len(people)]
        add(True, "human_ask_with_footer", from_name=name, from_addr=f"{local}@client.example", subject=f"Pricing question {k + 1}",
            body_text=f"Hello, could you share the pricing for {k + 3} extra seats?\n\n--\nQuestions about our privacy policy? Visit https://client.example/privacy?ref={k}")

    # Negatives that fooled the old heuristic or look like asks.
    # Automated reservation/notification mail with a question mark inside a tracking URL.
    for k in range(4):
        add(False, "automated_reservation_url_q", from_name="Airbnb", from_addr="automated@airbnb.example",
            subject=f"RE: Reservation for Sea View Villa, Dec {20 + k} to {27 + k}",
            body_text=f"Your reservation is confirmed.\nAction: https://www.airbnb.example/?c=.pi80.pkTU{k}&euid=f8f1e5ba-71ea\nHost: Somchai")
    # Platform notifications that contain questions.
    for k, (nm, ad) in enumerate([("GitHub", "notifications@github.example"), ("Jira", "jira@acme.atlassian.example"),
                                  ("Linear", "notifications@linear.example"), ("Slack", "feedback@slack.example")]):
        add(False, "platform_notification", from_name=nm, from_addr=ad, subject=f"[{nm}] Can you take a look at #{100 + k}?",
            body_text=f"@owner mentioned you: can you take a look at #{100 + k}?\nView it on {nm}: https://{nm.lower()}.example/i/{100 + k}")
    # Person-named marketing with List-Unsubscribe.
    for k in range(5):
        add(False, "person_named_marketing", from_name=f"Sarah from Acme {k}", from_addr=f"sarah{k}@mail.acme.example",
            list_unsubscribe=f"<https://acme.example/unsub?list={k}>", subject="Quick question?",
            body_text="Hi there, do you have 15 minutes this week for a demo of Acme Cloud? Reply to this email!")
    # Creator newsletters that invite replies.
    for k in range(3):
        add(False, "newsletter_reply_invite", from_name=f"Jane Writer {k}", from_addr=f"janewriter{k}@letters.example",
            list_unsubscribe=f"<mailto:unsub{k}@letters.example>", subject=f"Issue #{40 + k}: what do you think?",
            body_text="What do you think about this week's essay? Hit reply and tell me!")
    # Receipts and billing with a 'Questions?' footer.
    for k in range(4):
        add(False, "receipt_questions_footer", from_name="WaniKani (via Stripe)", from_addr=f"receipts+acct{k}@stripe.example",
            auto_submitted="auto-generated", subject=f"Your receipt from WaniKani #2219-22{k}",
            body_text=f"Receipt from WaniKani. Amount paid $10.7{k}.\nQuestions? Contact us at support@wanikani.example")
    # Human FYI with no ask.
    for k in range(4):
        name, local = people[k]
        add(False, "human_fyi", from_name=name, from_addr=f"{local}@partner.example", subject=f"FYI deploy {k + 1}",
            body_text="FYI, the deploy finished cleanly. No action needed on your side.")
    # Owner only in Cc, question addressed to someone else.
    for k in range(3):
        name, local = people[k + 2]
        add(False, "cc_only", from_name=name, from_addr=f"{local}@partner.example", to=["vendor@vendor.example"], cc=[OWNER_ADDR],
            subject="Delivery dates", body_text="Vendor team, can you confirm the delivery dates for next month?")
    # Already answered by the owner.
    for k in range(3):
        name, local = people[k + 4]
        add(False, "already_answered", from_name=name, from_addr=f"{local}@partner.example", answered=1,
            subject="Can you review the API spec?", body_text="Can you review the API spec before Friday?")
    # Ask only in the quoted part, new part is a thank-you.
    for k in range(2):
        name, local = people[k + 1]
        add(False, "ask_only_in_quote", from_name=name, from_addr=f"{local}@partner.example", subject="Re: Can you check the numbers?",
            body_text=f"Thanks, all good now!\n\nOn Tue, Owner wrote:\n> Can you check the numbers?\n> Thanks")
    # Old human ask (outside the window).
    for k in range(2):
        name, local = people[k + 6]
        add(False, "stale_ask", from_name=name, from_addr=f"{local}@partner.example", age_hours=24.0 * 20 + k,
            subject="Old request", body_text="Could you send the Q1 report?")
    return out


def build_semantic_personas() -> list[dict[str, Any]]:
    """Personas that read their topic on unrelated domains, so relevance must come from the topic, not a domain match."""
    topics = ["Web Security", "Systems Programming", "Climate Tech", "Distributed Databases", "Space Exploration"]
    reading = ["reader.example", "longform.example", "blogroll.example", "notes.example", "digestclub.example"]
    out = []
    for k, (topic, dom) in enumerate(zip(topics, reading)):
        out.append(
            {
                "id": f"persona_semantic_{k}",
                "name": f"Semantic Reader {k + 1}",
                "target_topics": [topic],
                "events": [
                    {"event_type": "tab_dwell", "query": topic, "domain": dom, "day_offset": d, "weight": 2.0, "dwell_ms": 75000}
                    for d in (0, 2, 5, 9, 15)
                ],
                "search_cases": [],
            }
        )
    return out


def generate_corpora() -> dict[str, Any]:
    clusters, articles = build_news_clusters_and_articles()
    return {
        "schema_version": 2,
        "base_ts": BASE_TS,
        "emails": build_emails(),
        "emails_hard": build_emails_hard(),
        "personas_semantic": build_semantic_personas(),
        "news_clusters": clusters,
        "news_articles": articles,
        "page_captures": build_page_captures(),
        "personas": build_personas(),
    }


def main() -> int:
    data = generate_corpora()
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(
        f"Wrote {OUT_PATH}: emails={len(data['emails'])}, "
        f"news_clusters={len(data['news_clusters'])}, news_articles={len(data['news_articles'])}, "
        f"page_captures={len(data['page_captures'])}, personas={len(data['personas'])}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
