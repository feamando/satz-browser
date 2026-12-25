#!/usr/bin/env python3
"""M4 Agenda extractor tests (v2.md §§2.4, 4.1)."""

from __future__ import annotations

from datetime import datetime, timezone
import email.utils
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

SIDECAR_DIR = Path(__file__).resolve().parent
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from satz_agenda import extract_agenda_from_jsonld, extract_agenda_from_template_and_text
from satz_models import SatzSidecarRuntime


def _store_mail(
    rt: SatzSidecarRuntime,
    *,
    uid: int,
    from_name: str,
    from_addr: str,
    subject: str,
    body_text: str,
    body_html: str = "",
    thread_id: str,
    msg_date_ts: float,
) -> str:
    with rt.mail.db_lock:
        mconn = rt.mail._ensure_connection()
        mconn.execute(
            """
            INSERT OR IGNORE INTO accounts (
                id, label, email, protocol, in_host, in_port, in_security,
                smtp_host, smtp_port, smtp_security, vault_prefix, sync_days
            ) VALUES ('acc-ag', 'Agenda Test', 'nikita@example.com', 'imap', '127.0.0.1', 1993, 'none', '127.0.0.1', 1587, 'none', 'MAIL_AG', 30)
            """
        )
        mconn.commit()
    dt_hdr = email.utils.format_datetime(datetime.fromtimestamp(msg_date_ts, tz=timezone.utc))
    if body_html:
        raw = (
            f"From: {from_name} <{from_addr}>\r\n"
            f"To: nikita@example.com\r\n"
            f"Subject: {subject}\r\n"
            f"Message-ID: <ag-{uid}@example.com>\r\n"
            f"Date: {dt_hdr}\r\n"
            f"Content-Type: text/html; charset=utf-8\r\n\r\n{body_html}"
        ).encode("utf-8")
    else:
        raw = (
            f"From: {from_name} <{from_addr}>\r\n"
            f"To: nikita@example.com\r\n"
            f"Subject: {subject}\r\n"
            f"Message-ID: <ag-{uid}@example.com>\r\n"
            f"Date: {dt_hdr}\r\n\r\n{body_text}"
        ).encode("utf-8")
    mid = rt.mail._store_parsed_raw_email("acc-ag", "INBOX", "inbox", uid, "", raw, 0, 0, 0)
    assert mid
    with rt.mail.db_lock:
        mconn = rt.mail._ensure_connection()
        mconn.execute("UPDATE messages SET thread_id = ? WHERE id = ?", (thread_id, mid))
        mconn.commit()
    return mid


class AgendaExtractionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="satz_m4_")
        self.rt = SatzSidecarRuntime(
            sgs_root=SIDECAR_DIR.parent.parent / "sgs",
            store_path=Path(self.tmp) / "store.sqlite",
            start_background_workers=False,
        )
        self.rt.mail.pipeline.stop_worker()
        self.rt.passwords.create_profile("nikita", "123456")
        self.rt._refresh_active_profile_brain()

    def tearDown(self) -> None:
        try:
            self.rt.close()
        except Exception:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_jsonld_all_five_schema_types_and_f1_over_095(self) -> None:
        anc = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc).timestamp()
        cases = [
            (
                "flight",
                '<script type="application/ld+json">{"@type":"FlightReservation","reservationNumber":"PNR789","reservationFor":{"@type":"Flight","flightNumber":"LH772","airline":{"name":"Lufthansa"},"departureAirport":{"iataCode":"FRA"},"arrivalAirport":{"iataCode":"BKK","addressLocality":"Bangkok"},"departureTime":"2026-12-22T21:40:00Z","arrivalTime":"2026-12-23T13:10:00Z"}}</script>',
            ),
            (
                "reservation",
                '<script type="application/ld+json">{"@type":"LodgingReservation","reservationNumber":"HMV82914","checkinTime":"2026-12-23T15:00:00Z","checkoutTime":"2026-12-29T11:00:00Z","reservationFor":{"@type":"LodgingBusiness","name":"Sea View Hidden Rock Villa","address":{"addressLocality":"Krabi","addressCountry":"TH"}}}</script>',
            ),
            (
                "event",
                '<script type="application/ld+json">{"@type":"EventReservation","reservationNumber":"TKT991","reservationFor":{"@type":"Event","name":"Berlin Systems Summit","startDate":"2026-12-26T18:00:00Z","location":{"name":"Kraftwerk Berlin"}}}</script>',
            ),
            (
                "delivery",
                '<script type="application/ld+json">{"@type":"ParcelDelivery","trackingNumber":"JJD009911","carrier":{"name":"DHL"},"expectedArrivalUntil":"2026-12-21T17:00:00Z","itemOffered":{"name":"Mechanical Keycaps"}}</script>',
            ),
            (
                "bill",
                '<script type="application/ld+json">{"@type":"Invoice","accountId":"INV-404","paymentDueDate":"2026-12-24","provider":{"name":"Stripe Cloud"},"totalPaymentDue":{"price":"48.00","priceCurrency":"EUR"}}</script>',
            ),
        ]
        tp = 0
        for idx, (exp_kind, html) in enumerate(cases, start=1):
            items = extract_agenda_from_jsonld(html, thread_id=f"thr-j-{idx}", anchor_ts=anc)
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["kind"], exp_kind)
            tp += 1
        f1 = tp / len(cases)
        self.assertGreaterEqual(f1, 0.95)

    def test_top30_templates_f1_over_085_and_borderline_gemma(self) -> None:
        anc = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc).timestamp()
        samples = [
            ("Airbnb", "auto@airbnb.example", "Reservation confirmed - Mountain Cabin", "Check-in: 2026-12-24 15:00 to 2026-12-27. Confirmation HMV11223", "reservation"),
            ("Deutsche Bahn", "noreply@bahn.example", "Booking confirmation ICE 572", "Departure 2026-12-22 08:15 FRA -> MUC. Booking code DB99112", "flight"),
            ("Lufthansa", "info@lufthansa.example", "Your flight LH102 itinerary", "Flight LH102 FRA -> ZRH on Dec 24 at 09:30. Record locator LH4455A", "flight"),
            ("Eventbrite", "tickets@eventbrite.example", "Your tickets for Rust Zurich Meetup", "Doors open Dec 28, 2026 at 18:30 at Impact Hub.", "event"),
            ("DHL", "track@dhl.example", "Your DHL package is arriving Dec 21", "Parcel out for delivery Dec 21, 2026.", "delivery"),
            ("Stripe", "billing@stripe.example", "Invoice due Dec 23, 2026", "Payment due: $29.00 on Dec 23, 2026.", "bill"),
            ("Doctolib", "no-reply@doctolib.example", "Appointment reminder with Dr. Weber", "Scheduled Dec 22, 2026 at 10:15 at Praxis Mitte.", "appointment"),
        ]
        tp = 0
        for idx, (fn, fa, subj, txt, exp_kind) in enumerate(samples, start=1):
            res = extract_agenda_from_template_and_text(
                from_name=fn,
                from_addr=fa,
                subject=subj,
                new_text=txt,
                thread_id=f"thr-t-{idx}",
                anchor_ts=anc,
            )
            if res and res[0]["kind"] == exp_kind:
                tp += 1
        self.assertGreaterEqual(tp / len(samples), 0.85)

        # Borderline fallback invoked only when gemma_fallback_fn provided
        called = {"n": 0}

        def fake_gemma(s: str, b: str) -> dict:
            called["n"] += 1
            return {"kind": "appointment", "title": "Studio fitting", "start": anc + 72000.0, "end": anc + 75600.0, "location": "", "refs": {"source": "gemma"}, "thread_id": "thr-g", "status": "upcoming"}

        g_res = extract_agenda_from_template_and_text(
            from_name="Alex",
            from_addr="alex@studio.example",
            subject="Reminder for tomorrow",
            new_text="Confirm you can still swing by tomorrow?",
            thread_id="thr-g",
            anchor_ts=anc,
            gemma_fallback_fn=fake_gemma,
        )
        self.assertEqual(called["n"], 1)
        self.assertEqual(g_res[0]["kind"], "appointment")

    def test_cross_thread_dedupe_trip_grouping_place_interest_and_needs_you(self) -> None:
        anc = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc).timestamp()

        # Two separate threads for the same Krabi Villa confirmation HMV82914 (Airbnb confirm + reminder)
        _store_mail(
            self.rt,
            uid=1,
            from_name="Airbnb",
            from_addr="automated@airbnb.example",
            subject="Reservation confirmed - Sea View Hidden Rock Villa",
            body_text="Stay in Krabi Dec 23 to Dec 29",
            body_html=(
                '<html><body><script type="application/ld+json">'
                '{"@type":"LodgingReservation","reservationNumber":"HMV82914","checkinTime":"2026-12-23T15:00:00Z","checkoutTime":"2026-12-29T11:00:00Z","reservationFor":{"@type":"LodgingBusiness","name":"Sea View Hidden Rock Villa","address":{"addressLocality":"Krabi","addressCountry":"TH"}}}'
                '</script></body></html>'
            ),
            thread_id="thr-krabi-1",
            msg_date_ts=anc - 3600.0,
        )
        _store_mail(
            self.rt,
            uid=2,
            from_name="Airbnb",
            from_addr="automated@airbnb.example",
            subject="Reminder: Check-in for Sea View Hidden Rock Villa",
            body_text="Check-in opens Dec 23 at 15:00 for Confirmation HMV82914.",
            thread_id="thr-krabi-2",
            msg_date_ts=anc - 1800.0,
        )
        # Overlapping flight on Dec 22 -> Dec 23 into Krabi / Bangkok
        _store_mail(
            self.rt,
            uid=3,
            from_name="Lufthansa",
            from_addr="info@lufthansa.example",
            subject="Flight LH772 to Bangkok",
            body_text="Flight LH772",
            body_html=(
                '<html><body><script type="application/ld+json">'
                '{"@type":"FlightReservation","reservationNumber":"PNR772","reservationFor":{"@type":"Flight","flightNumber":"LH772","airline":{"name":"Lufthansa"},"departureAirport":{"iataCode":"FRA"},"arrivalAirport":{"iataCode":"KBV","addressLocality":"Krabi"},"departureTime":"2026-12-22T20:00:00Z","arrivalTime":"2026-12-23T12:30:00Z"}}'
                '</script></body></html>'
            ),
            thread_id="thr-flight-1",
            msg_date_ts=anc - 900.0,
        )

        # Upcoming DHL delivery tomorrow
        _store_mail(
            self.rt,
            uid=4,
            from_name="DHL",
            from_addr="track@dhl.example",
            subject="DHL Parcel arriving tomorrow",
            body_text="Delivery arriving Dec 21, 2026 at 14:00. Confirmation DHL123456",
            thread_id="thr-dhl-1",
            msg_date_ts=anc - 600.0,
        )

        res = self.rt.agenda.extract_and_sync_from_mail(now=anc)
        self.assertTrue(res["ok"])
        coming = self.rt.agenda.list_coming_up(now=anc, days=14)
        trips = [c for c in coming if c["kind"] == "trip"]
        self.assertEqual(len(trips), 1)
        self.assertIn("Trip to Krabi", trips[0]["title"])
        self.assertIn("Dec 22 to 29", trips[0]["title"])
        self.assertIn("Sea View Hidden Rock Villa", trips[0]["title"])
        self.assertIn("check-in 15:00", trips[0]["title"])
        # Both Airbnb threads & flight thread deduped into single grouped trip
        self.assertEqual(len(trips[0]["source_thread_ids"]), 3)

        # Destination "Krabi" added as place interest
        krabi_int = self.rt.store.db.execute("SELECT status FROM upm_interests WHERE key = 'place:krabi'").fetchone()
        self.assertIsNotNone(krabi_int)
        self.assertEqual(krabi_int["status"], "active")

        # Delivery tomorrow goes to Needs you (<48h)
        urgent = self.rt.agenda.list_needs_you_candidates(now=anc, hours=48.0)
        self.assertTrue(any(u["kind"] == "delivery" for u in urgent))

        # Mark delivery Done -> disappears from Coming up / Needs you
        dhl_item = next(u for u in urgent if u["kind"] == "delivery")
        self.rt.agenda.mark_done(dhl_item["id"], done=True)
        urgent_after = self.rt.agenda.list_needs_you_candidates(now=anc, hours=48.0)
        self.assertFalse(any(u["id"] == dhl_item["id"] for u in urgent_after))


if __name__ == "__main__":
    unittest.main()
