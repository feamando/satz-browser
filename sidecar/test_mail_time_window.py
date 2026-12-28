#!/usr/bin/env python3
"""
v0.47 mail time windows + importance ranking (synthetic data only).

Regression for: "whats the most importatn email from the last 24 hours" answered with a promo because
the turn ran a global keyword search for 'whats', 'last', 'hours' instead of ranking the 24 h window.

- Unit: `parse_time_window` / `analyze_search_query` with a fixed clock and pinned TZ (DST-safe).
- Unit: typo-tolerant importance intents and deterministic promo features.
- Eval: a ~90 message synthetic mailbox over 60 days (example.com / example.org senders) with
  lure promos ("final hours", "expires in 24 HOURS", "24/5") in old and recent mail.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("SATZ_MEMORY_KEYRING", "1")
os.environ.setdefault("SATZ_DISABLE_AUTO_NEWS_SYNC", "1")

SIDECAR_DIR = Path(__file__).resolve().parent
REPO_ROOT = SIDECAR_DIR.parent
SGS_ROOT = REPO_ROOT.parent / "sgs"
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))
if str(SGS_ROOT) not in sys.path:
    sys.path.insert(0, str(SGS_ROOT))

from satz_search import analyze_search_query, detect_importance_intent, parse_time_window  # noqa: E402
from satz_tools.mail_importance import is_promo_like, score_mail_importance  # noqa: E402
from satz_tools.mail_summary import build_mail_summary  # noqa: E402

_TEST_TZ = "Europe/Berlin"


class _PinnedTZ:
    """Pin the process timezone for local-calendar windows."""

    def __enter__(self):
        self._old = os.environ.get("TZ")
        os.environ["TZ"] = _TEST_TZ
        time.tzset()
        return self

    def __exit__(self, *_a):
        if self._old is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = self._old
        time.tzset()
        return False


def _local_ts(y: int, mo: int, d: int, h: int = 0, mi: int = 0) -> float:
    return float(time.mktime((y, mo, d, h, mi, 0, 0, 0, -1)))


class TestTimeWindowParsing(unittest.TestCase):
    def setUp(self) -> None:
        self._tz = _PinnedTZ().__enter__()
        # Sunday Dec 27 2026 14:05 local
        self.now = _local_ts(2026, 12, 27, 14, 5)

    def tearDown(self) -> None:
        self._tz.__exit__()

    def _win(self, q: str) -> dict:
        tw, _rest = parse_time_window(q, now_ts=self.now)
        self.assertIsNotNone(tw, q)
        return tw

    def test_relative_windows(self) -> None:
        for q in (
            "whats the most importatn email from the last 24 hours",
            "anything in the past 24 hours",
            "mails last 24h",
            "in the last day",
        ):
            tw = self._win(q)
            self.assertAlmostEqual(tw["until_ts"] - tw["since_ts"], 86400.0, delta=1.0, msg=q)
            self.assertEqual(tw["label"], "last 24 hours" if "24" in q or "day" in q else tw["label"])
        self.assertAlmostEqual(self.now - self._win("last 3 days")["since_ts"], 3 * 86400.0, delta=1.0)
        self.assertAlmostEqual(self.now - self._win("past two weeks")["since_ts"], 14 * 86400.0, delta=1.0)
        self.assertAlmostEqual(self.now - self._win("in den letzten 24 Stunden")["since_ts"], 86400.0, delta=1.0)
        self.assertAlmostEqual(self.now - self._win("letzte 3 Tage")["since_ts"], 3 * 86400.0, delta=1.0)

    def test_calendar_windows_local_time(self) -> None:
        today = self._win("what's important today")
        self.assertEqual(today["since_ts"], _local_ts(2026, 12, 27))
        self.assertEqual(today["until_ts"], self.now)
        self.assertEqual(self._win("wichtige Mails heute")["since_ts"], _local_ts(2026, 12, 27))
        yday = self._win("anything urgent from yesterday")
        self.assertEqual((yday["since_ts"], yday["until_ts"]), (_local_ts(2026, 12, 26), _local_ts(2026, 12, 27)))
        self.assertEqual(self._win("gestern")["since_ts"], _local_ts(2026, 12, 26))
        morning = self._win("this morning")
        self.assertEqual((morning["since_ts"], morning["until_ts"]), (_local_ts(2026, 12, 27), _local_ts(2026, 12, 27, 12)))
        # Dec 27 2026 is a Sunday: "this week" starts Monday Dec 21, "last week" is Dec 14 to Dec 21
        self.assertEqual(self._win("emails about invoices this week")["since_ts"], _local_ts(2026, 12, 21))
        self.assertEqual(self._win("diese Woche")["since_ts"], _local_ts(2026, 12, 21))
        lw = self._win("last week")
        self.assertEqual((lw["since_ts"], lw["until_ts"]), (_local_ts(2026, 12, 14), _local_ts(2026, 12, 21)))
        self.assertEqual(self._win("since Thursday")["since_ts"], _local_ts(2026, 12, 24))
        self.assertEqual(self._win("since Sunday")["since_ts"], _local_ts(2026, 12, 27))
        recent = self._win("recent emails")
        self.assertTrue(recent["soft"])
        self.assertIsNone(parse_time_window("did Sarah email me back?", now_ts=self.now)[0])

    def test_dst_transitions_are_safe(self) -> None:
        # Spring forward: Mar 29 2026 02:00 -> 03:00 in Europe/Berlin (23 hour day)
        spring_now = _local_ts(2026, 3, 29, 10, 0)
        tw_today, _ = parse_time_window("today", now_ts=spring_now)
        self.assertEqual(time.localtime(tw_today["since_ts"])[3:5], (0, 0))
        self.assertAlmostEqual(spring_now - tw_today["since_ts"], 9 * 3600.0, delta=1.0)
        tw_y, _ = parse_time_window("yesterday", now_ts=_local_ts(2026, 3, 30, 9, 0))
        self.assertAlmostEqual(tw_y["until_ts"] - tw_y["since_ts"], 23 * 3600.0, delta=1.0)
        # Fall back: Oct 25 2026 has 25 hours
        tw_fb, _ = parse_time_window("yesterday", now_ts=_local_ts(2026, 10, 26, 9, 0))
        self.assertAlmostEqual(tw_fb["until_ts"] - tw_fb["since_ts"], 25 * 3600.0, delta=1.0)
        self.assertEqual(time.localtime(tw_fb["since_ts"])[3:5], (0, 0))
        # Rolling hours stay absolute across DST
        tw_h, _ = parse_time_window("last 24 hours", now_ts=spring_now)
        self.assertAlmostEqual(spring_now - tw_h["since_ts"], 86400.0, delta=1.0)

    def test_filler_and_time_tokens_never_become_terms(self) -> None:
        for q in (
            "whats the most importatn email from the last 24 hours",
            "what's the most important email from the last 24 hours",
            "whats' the most important email from the last 24 hours",
            "show me my emails from the past 3 days",
            "important emails today",
            "wichtige Mails heute",
        ):
            qa = analyze_search_query(q, domain="mail", now_ts=self.now)
            self.assertEqual(qa["all_search_terms"], [], q)
            self.assertEqual(qa["sender_hints"], [], q)
            self.assertTrue(qa["is_triage_query"], q)
            self.assertIsNotNone(qa["time_window"], q)
        qa_inv = analyze_search_query("emails about invoices this week", domain="mail", now_ts=self.now)
        self.assertEqual(qa_inv["all_search_terms"], ["invoices"])
        self.assertFalse(qa_inv["is_triage_query"])
        # Pre-existing behaviour unchanged for topical queries
        qa_it = analyze_search_query("did I get an answert from IT re: a hardware request?", domain="mail")
        self.assertIsNone(qa_it["time_window"])
        self.assertIn("hardware", qa_it["all_search_terms"])
        # News domain never extracts mail windows
        self.assertIsNone(analyze_search_query("news from today", domain="news")["time_window"])

    def test_importance_intents_typo_tolerant(self) -> None:
        top = [
            "whats the most importatn email from the last 24 hours",
            "what's the most imporant mail",
            "what should I reply to first?",
            "top priorities in my inbox",
            "anything I need to act on?",
        ]
        digest = [
            "anything urgnet from yesterday",
            "anything urgent",
            "what needs my attention",
            "what did I miss",
            "wichtige Mails heute",
            "etwas Dringendes?",
        ]
        for q in top:
            self.assertEqual(detect_importance_intent(q), "top", q)
        for q in digest:
            self.assertEqual(detect_importance_intent(q), "digest", q)
        for q in ("did Sarah email me back?", "lease contract renewal", "my shippment delay alert", "current invoice"):
            self.assertEqual(detect_importance_intent(q), "", q)


class TestPromoFeatures(unittest.TestCase):
    def test_promo_labelled_email_is_still_promo_like(self) -> None:
        promo = {
            "label": "email",
            "from_addr": "news@shop.example.com",
            "subject": "Final hours for free shipping",
            "snippet": "Free shipping ends tonight",
        }
        self.assertTrue(is_promo_like(promo))
        person = {
            "label": "email",
            "from_addr": "dana@example.org",
            "subject": "Venue for Saturday",
            "new_text": "Could you confirm the venue booking for Saturday?",
            "to_json": json.dumps(["me@example.com"]),
        }
        self.assertFalse(is_promo_like(person))
        p_sc, p_why = score_mail_importance(promo, account_emails={"me@example.com"})
        h_sc, h_why = score_mail_importance(person, account_emails={"me@example.com"})
        self.assertGreater(h_sc, p_sc)
        self.assertIn("asks you a question", h_why)
        self.assertTrue(p_why[-1].startswith("promotional"))
        # A person mentioning a sale is not demoted to promo
        house = dict(person, subject="House sale paperwork", new_text="The sale closes Friday, can you sign?")
        self.assertFalse(is_promo_like(house))


# ---------------------------------------------------------------------------
# Synthetic mailbox
# ---------------------------------------------------------------------------

ME = "me@example.com"


def _build_mailbox() -> list[dict]:
    """~90 invented messages over 60 days. `age_h` is hours before the fixed clock."""
    docs: list[dict] = [
        # People in the last 24 h (one asks a direct question)
        {"id": "p-question", "age_h": 3, "from_name": "Dana Example", "from_addr": "dana@example.org", "to": [ME],
         "subject": "Venue for Saturday", "body": "Hi, could you confirm whether we keep the venue booking for Saturday? I need to tell them by tonight."},
        {"id": "p-photos", "age_h": 6, "from_name": "Lee Example", "from_addr": "lee@example.org", "to": [ME],
         "subject": "Photos from the trip", "body": "Uploaded the photos to the shared album. Enjoy."},
        {"id": "p-kim", "age_h": 9, "from_name": "Kim Example", "from_addr": "kim@example.org", "to": [ME], "thread": "thr-kim",
         "subject": "Re: Dinner plan", "body": "Sounds good, see you then."},
        {"id": "p-invoice", "age_h": 20, "from_name": "Sam Example", "from_addr": "sam@example.org", "to": [ME],
         "subject": "Invoice 2291 for the workshop", "body": "Attached the invoice for the workshop. Thanks again."},
        # Yesterday (outside the 24 h window), urgent person ask
        {"id": "p-lease", "age_h": 26, "from_name": "Alex Example", "from_addr": "alex@example.org", "to": [ME],
         "subject": "Urgent: lease form", "body": "Can you sign the lease form before Monday? The office closes early."},
        # Recent promos and bulk mail, several mislabelled as `email`
        {"id": "x-final-hours", "age_h": 5, "from_name": "Shop Example", "from_addr": "news@shop.example.com", "label": "email",
         "subject": "Final hours for free shipping", "body": "Final hours! Free shipping on all orders ends tonight. 24 hours left."},
        {"id": "x-expires", "age_h": 2, "from_name": "Store Example", "from_addr": "deals@store.example.com", "label": "email",
         "subject": "Your 20% discount expires in 24 HOURS", "body": "Use code SAVE20 before it expires in 24 hours.",
         "unsub": "<mailto:unsub@store.example.com>"},
        {"id": "x-24-5", "age_h": 8, "from_name": "Trade Example", "from_addr": "hello@trade.example.org", "label": "promotion",
         "subject": "Trade 24/5 with zero fees", "body": "Markets open 24/5. Limited time offer for new accounts."},
        {"id": "x-newsletter", "age_h": 12, "from_name": "Weekly Digest", "from_addr": "newsletter@news.example.org", "label": "email",
         "subject": "Weekly digest: 10 stories", "body": "The ten best stories from the last 24 hours. Unsubscribe any time.",
         "unsub": "<https://news.example.org/unsub>"},
        {"id": "x-otp", "age_h": 1, "from_name": "Bank Example", "from_addr": "noreply@bank.example.com", "label": "ping",
         "subject": "Your verification code", "body": "Your one-time code is 112233. It expires in 10 minutes."},
        {"id": "x-order", "age_h": 15, "from_name": "Shop Example", "from_addr": "orders@shop.example.com", "label": "information",
         "subject": "Your order has shipped", "body": "Your order is on the way."},
        # Invoice earlier this week (inside "this week") and one 10 days ago (outside)
        {"id": "inv-hosting", "age_h": 72, "from_name": "Host Example", "from_addr": "billing@host.example.com", "label": "information",
         "subject": "Invoice for December hosting", "body": "Your invoice for December hosting is attached."},
        {"id": "inv-old", "age_h": 240, "from_name": "Host Example", "from_addr": "billing@host.example.com", "label": "information",
         "subject": "Invoice for November hosting", "body": "Your invoice for November hosting is attached."},
        # A booking host conversation relayed by a platform: 4 messages of one thread in the last 24 h
        *[
            {"id": f"h-host-{i}", "age_h": 4 + i * 3, "from_name": "Mia via Stays Example", "from_addr": "relay-7f3a@stays.example.com",
             "to": [ME], "thread": "thr-host", "subject": "Re: Your stay in Porto", "body": f"Thanks, all set for the keys. Note {i}."}
            for i in range(4)
        ],
        # Transactional mail that a classifier flagged needs_reply, with a "can you" line
        {"id": "t-itinerary", "age_h": 2.5, "from_name": "Skyways Itinerary", "from_addr": "itinerary@skyways.example.com",
         "to": [ME], "needs_reply": 1, "unsub": "<mailto:unsub@skyways.example.com>",
         "subject": "Your itinerary SKY123: Porto", "body": "Your booking is confirmed. Can you check in online 24 hours before departure?"},
        {"id": "t-rental", "age_h": 11, "from_name": "Rentco Support", "from_addr": "support@rentco.example.com", "label": "information",
         "to": [ME], "subject": "Rental return reminder: drop off by 18:00", "body": "Please return the car to the airport desk by 18:00."},
        {"id": "t-delivery", "age_h": 0.5, "from_name": "Parcel Service", "from_addr": "tracking@parcel.example.com", "label": "information",
         "to": [ME], "subject": "Your parcel is out for delivery", "body": "Your parcel arrives today between 14:00 and 18:00."},
        # Listing alert with a "<Firstname> from <Company>" display name, flagged needs_reply, labelled email
        {"id": "x-listing", "age_h": 3.5, "from_name": "Lena from Flatfinder", "from_addr": "lena@flatfinder.example.com",
         "to": [ME], "needs_reply": 1, "label": "email",
         "subject": "8 properties: 2-room apartment in Porto", "body": "New matches for your saved search. Would you like to book a viewing?"},
        # Multilingual automated billing / booking mail (40 to 60 h old: inside "last 3 days", outside "yesterday")
        {"id": "ml-ru-renewal", "age_h": 40, "from_name": "Hostico", "from_addr": "billing@hostico.example.net", "to": [ME],
         "subject": "Автоматическое продление домена example-site.example", "body": "Домен будет продлен автоматически. Вопросы?"},
        {"id": "ml-ru-topup", "age_h": 42, "from_name": ".hostico", "from_addr": "robot@hostico.example.net", "to": [ME],
         "subject": "Подтверждение пополнения лицевого счета", "body": "Счет пополнен на 500 руб."},
        {"id": "ml-de-invoice", "age_h": 44, "from_name": "STADTWERKE", "from_addr": "kundenservice@stadtwerke.example.de", "to": [ME],
         "subject": "Ihre Rechnung für Dezember", "body": "Im Anhang finden Sie Ihre Rechnung. Haben Sie Fragen?"},
        {"id": "ml-de-payment", "age_h": 46, "from_name": "PayFlow", "from_addr": "kontakt@payflow.example.com", "to": [ME],
         "subject": "Zahlungsbestätigung", "body": "Wir haben Ihre Zahlung erhalten."},
        {"id": "ml-de-booking", "age_h": 48, "from_name": "hotel-am-see.example", "from_addr": "kontakt@hotel-am-see.example.de", "to": [ME],
         "subject": "Buchungsbestätigung Nr. 4411", "body": "Vielen Dank für Ihre Reservierung. Können Sie die Ankunftszeit bestätigen?"},
        {"id": "ml-fr-order", "age_h": 50, "from_name": "Boutique.fr", "from_addr": "commandes@boutique.example.fr", "to": [ME],
         "subject": "Votre commande est en cours de livraison", "body": "Votre colis arrive demain."},
        {"id": "ml-es-invoice", "age_h": 52, "from_name": "Telco Example", "from_addr": "billing@telco.example.es", "to": [ME],
         "subject": "Factura de diciembre", "body": "Su factura ya está disponible. ¿Alguna pregunta?"},
        # Brand-token display names / role local parts that used to count as people
        {"id": "b-domain-label", "age_h": 54, "from_name": "Gardena", "from_addr": "kontakt@gardena.example.com", "to": [ME],
         "subject": "Neuigkeiten zum Frühling", "body": "Was gibt es Neues im Garten?"},
        {"id": "b-allcaps", "age_h": 55, "from_name": "IKEA", "from_addr": "kontakt@moebel.example.com", "to": [ME],
         "subject": "Your thoughts?", "body": "How was your visit? Can you rate it?"},
        {"id": "b-role-info", "age_h": 56, "from_name": "Anna Baker", "from_addr": "info@bakery.example.org", "to": [ME],
         "subject": "Opening hours", "body": "Could you share this with friends?"},
        # A role address replying in a thread the user wrote in stays a person
        {"id": "b-support-reply", "age_h": 58, "from_name": "Chris Rentco", "from_addr": "support@rentco.example.com", "to": [ME],
         "thread": "thr-ticket", "subject": "Re: Ticket 5521 broken seat", "body": "Thanks, we have logged the broken seat for repair."},
        {"id": "me-sent-ticket", "age_h": 70, "from_name": "Me", "from_addr": ME, "to": ["support@rentco.example.com"],
         "thread": "thr-ticket", "folder": "Sent", "subject": "Ticket 5521 broken seat", "body": "The seat is broken."},
        # Own sent reply in Kim's thread (2 days ago)
        {"id": "me-sent-kim", "age_h": 48, "from_name": "Me", "from_addr": ME, "to": ["kim@example.org"], "thread": "thr-kim",
         "folder": "Sent", "subject": "Dinner plan", "body": "Shall we do dinner on Sunday?"},
    ]
    promo_subjects = [
        "Final hours: 30% off everything", "Expires in 24 HOURS: your coupon", "24/5 support for traders",
        "Last chance: free shipping weekend", "Flash sale ends tonight", "Your exclusive offer expires soon",
    ]
    for i in range(6):
        docs.append({
            "id": f"x-recent-{i}", "age_h": 4 + i * 3.1, "from_name": "Deals Example", "from_addr": f"offers{i}@deals.example.com",
            "label": "promotion" if i % 2 else "email", "subject": promo_subjects[i],
            "body": f"{promo_subjects[i]}. Shop now. Unsubscribe here.",
        })
    # Older lure mail across 60 days: matches "hours", "24", "final hours" lexically
    old_ages = [25.6, 8 * 24, 10 * 24, 12 * 24, 24 * 24, 26 * 24, 48 * 24]
    for i, age in enumerate(old_ages):
        docs.append({
            "id": f"x-old-lure-{i}", "age_h": age, "from_name": "Shop Example", "from_addr": "news@shop.example.com",
            "label": "email", "subject": f"Final hours: 24 HOURS left ({i})", "body": "Only 24 hours left. Final hours for free shipping.",
        })
    for i in range(30):
        docs.append({
            "id": f"old-promo-{i}", "age_h": 36 + i * 45, "from_name": "Store Example", "from_addr": "deals@store.example.com",
            "label": "promotion", "subject": f"Weekend deal {i}: 15% off", "body": "Discount code inside. Expires in 24 HOURS.",
            "unsub": "<mailto:unsub@store.example.com>",
        })
    for i in range(20):
        docs.append({
            "id": f"old-news-{i}", "age_h": 50 + i * 70, "from_name": "Weekly Digest", "from_addr": "newsletter@news.example.org",
            "label": "information", "subject": f"Weekly digest issue {i}", "body": "Stories of the week.",
            "unsub": "<https://news.example.org/unsub>",
        })
    for i in range(10):
        docs.append({
            "id": f"old-person-{i}", "age_h": 40 + i * 130, "from_name": f"Friend {i} Example", "from_addr": f"friend{i}@example.org",
            "to": [ME], "subject": f"Catching up {i}", "body": "Could you send me the notes from last time?",
        })
    return docs


MAILBOX = _build_mailbox()
PROMO_IDS = {
    d["id"] for d in MAILBOX
    if d["id"].startswith(("x-", "old-promo-", "old-news-")) and d["id"] not in ("x-order", "x-otp")
}


class _MailboxFixture(unittest.TestCase):
    """Temp profile + synthetic mailbox seeded at a fixed, ticking clock (no tests of its own)."""

    MAILBOX_DOCS: list[dict] = []

    @classmethod
    def setUpClass(cls) -> None:
        cls._tz = _PinnedTZ().__enter__()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tz.__exit__()

    def setUp(self) -> None:
        from satz_models import SatzSidecarRuntime

        self.temp_dir = Path(tempfile.mkdtemp(prefix="satz_test_mtw_"))
        self.rt = SatzSidecarRuntime(sgs_root=SGS_ROOT, store_path=self.temp_dir / "planck_store.sqlite")
        self.rt.mail.pipeline.stop_worker()
        self.rt.stop_news_sync_worker()
        self.rt.passwords.create_profile("Window Tester", "246810")
        self.rt._refresh_active_profile_brain()
        self.rt.mail.rebind_profile()
        # Fixed clock: Sunday Dec 27 2026 14:05 local; the clock keeps ticking so no wait loop can stall
        self.fixed_now = _local_ts(2026, 12, 27, 14, 5)
        real_time = time.time
        offset = self.fixed_now - real_time()
        self._clock = mock.patch("time.time", side_effect=lambda: real_time() + offset)
        self._clock.start()
        self._seed()

    def tearDown(self) -> None:
        self._clock.stop()
        try:
            self.rt.close()
        except Exception:
            pass
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _seed(self) -> None:
        now = self.fixed_now
        with self.rt.mail.db_lock:
            conn = self.rt.mail._ensure_connection()
            conn.executescript(
                "DELETE FROM mail_embeddings; DELETE FROM messages_fts; DELETE FROM parts; DELETE FROM labels;"
                " DELETE FROM actions; DELETE FROM messages; DELETE FROM accounts;"
            )
            conn.execute(
                """
                INSERT INTO accounts (
                    id, email, label, protocol, in_host, in_port, in_security,
                    smtp_host, smtp_port, smtp_security, vault_prefix, sync_days
                ) VALUES ('a1', ?, 'Home', 'imap', 'imap.invalid', 993, 'ssl', 'smtp.invalid', 587, 'starttls', 'V1', 60)
                """,
                (ME,),
            )
            for idx, d in enumerate(self.MAILBOX_DOCS, start=1):
                ts = now - float(d["age_h"]) * 3600.0
                conn.execute(
                    """
                    INSERT INTO messages (
                        id, account_id, folder, uid, thread_id, from_name, from_addr, to_json,
                        subject, snippet, body_text, date, list_unsubscribe, seen, hidden
                    ) VALUES (?, 'a1', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0)
                    """,
                    (
                        d["id"], d.get("folder", "INBOX"), idx, d.get("thread", f"thr-{d['id']}"), d["from_name"],
                        d["from_addr"], json.dumps(d.get("to") or []), d["subject"], d["body"][:120], d["body"], ts,
                        d.get("unsub", ""),
                    ),
                )
                conn.execute("INSERT INTO parts (message_id, kind, text) VALUES (?, 'new', ?)", (d["id"], d["body"]))
                if d.get("needs_reply"):
                    conn.execute(
                        "INSERT INTO actions (message_id, needs_reply, due_date, ask) VALUES (?, 1, NULL, '')", (d["id"],)
                    )
                conn.execute(
                    "INSERT INTO labels (message_id, label, confidence, source) VALUES (?, ?, 0.9, 'rule')",
                    (d["id"], d.get("label", "email")),
                )
                conn.execute(
                    "INSERT INTO messages_fts (message_id, subject, from_name, from_addr, new_text) VALUES (?, ?, ?, ?, ?)",
                    (d["id"], d["subject"], d["from_name"], d["from_addr"], d["body"]),
                )
            conn.commit()
        self.rt.mail.backfill_embeddings(batch_limit=200)


class TestMailTimeWindowEvals(_MailboxFixture):
    MAILBOX_DOCS = MAILBOX

    def _received_between(self, since: float, until: float) -> list[dict]:
        return [
            d for d in MAILBOX
            if d["from_addr"] != ME and since <= self.fixed_now - d["age_h"] * 3600.0 <= until + 1.0
        ]

    def _date_of(self, mid: str) -> float:
        d = next(x for x in MAILBOX if x["id"] == mid)
        return self.fixed_now - d["age_h"] * 3600.0

    def _assert_window_context(self, query: str, *, top_id: str, expect_terms: list[str] | None = None) -> tuple[list, dict]:
        rows, meta = self.rt.mail.query_mail_for_chat_context(query, limit=20, return_meta=True)
        self.assertTrue(meta.get("ranked_window"), query)
        tw = meta["time_window"]
        self.assertTrue(rows, query)
        for r in rows:
            self.assertGreaterEqual(float(r["date"]), tw["since_ts"] - 1.0, f"{query}: {r['id']} before window")
            self.assertLessEqual(float(r["date"]), tw["until_ts"] + 1.0, f"{query}: {r['id']} after window")
        self.assertEqual(rows[0]["id"], top_id, f"{query}: got {[r['id'] for r in rows]}")
        self.assertFalse(PROMO_IDS & {r["id"] for r in rows[:3]}, f"{query}: promo in top 3 {[r['id'] for r in rows[:3]]}")
        expected_total = len(self._received_between(tw["since_ts"], tw["until_ts"]))
        self.assertEqual(meta["total_in_window"], expected_total, query)
        self.assertIn(f"[MAIL: {expected_total} messages", meta["coverage_line"], query)
        self.assertEqual(list(meta["query_analysis"]["all_search_terms"]), expect_terms or [], query)
        return rows, meta

    def test_owner_query_typo_and_correct_spelling(self) -> None:
        for q in (
            "whats the most importatn email from the last 24 hours",
            "what's the most important email from the last 24 hours",
        ):
            with self.subTest(q=q):
                rows, meta = self._assert_window_context(q, top_id="p-question")
                self.assertFalse(meta["is_triage_query"])  # top intent -> chat model answers from ranked context
                self.assertEqual(meta["ranking_mode"], "importance")
                in_24h = self._received_between(self.fixed_now - 86400.0, self.fixed_now)
                self.assertIn(f"[MAIL: {len(in_24h)} messages in the last 24 hours (Dec 26 14:05 to Dec 27 14:05)", meta["coverage_line"])
                self.assertIn("showing the 8 most important", meta["coverage_line"])
                self.assertEqual(len(rows), 8)
                self.assertIn("asks you a question", rows[0]["importance_reason"])
                ids = [r["id"] for r in rows]
                self.assertNotIn("p-lease", ids)  # 26 h old: outside the window
                self.assertFalse({i for i in ids if i.startswith("x-old-lure")})
                # People rank above every promo / bulk / ping item
                person_pos = max(ids.index(p) for p in ("p-question", "p-photos", "p-kim", "p-invoice"))
                promo_pos = [ids.index(i) for i in ids if i in PROMO_IDS]
                self.assertTrue(all(person_pos < p for p in promo_pos), ids)

    def test_thread_collapse_brand_senders_and_transactional_ranking(self) -> None:
        rows, meta = self._assert_window_context("whats the most importatn email from the last 24 hours", top_id="p-question")
        ids = [r["id"] for r in rows]
        by_id = {r["id"]: r for r in rows}
        # 1) one slot per thread: the newest message, with the thread note
        host_ids = [i for i in ids if i.startswith("h-host-")]
        self.assertEqual(host_ids, ["h-host-0"], ids)
        self.assertEqual(by_id["h-host-0"]["thread_count"], 4)
        self.assertIn("4 messages in this thread", by_id["h-host-0"]["importance_reason"])
        in_24h = self._received_between(self.fixed_now - 86400.0, self.fixed_now)
        n_threads = len({d.get("thread", f"thr-{d['id']}") for d in in_24h})
        self.assertEqual(n_threads, len(in_24h) - 3)
        self.assertIn(f", {n_threads} threads", meta["coverage_line"])
        self.assertIn("most important threads", meta["coverage_line"])
        # 2) brand / transactional / listing senders are never "a person" and never "waiting for your reply"
        for mid in ("t-itinerary", "t-rental", "t-delivery", "x-listing"):
            d = next(x for x in MAILBOX if x["id"] == mid)
            row = dict(d, from_addr=d["from_addr"], subject=d["subject"], new_text=d["body"], label=d.get("label", "email"),
                       list_unsubscribe=d.get("unsub", ""), needs_reply=d.get("needs_reply", 0), to_json=json.dumps(d.get("to") or []))
            _sc, why = score_mail_importance(row, account_emails={ME})
            for bad in ("from a person", "waiting for your reply", "asks you a question"):
                self.assertNotIn(bad, why, f"{mid}: {why}")
        _sc, why_listing = score_mail_importance(
            {"label": "email", "from_name": "Lena from Flatfinder", "from_addr": "lena@flatfinder.example.com",
             "subject": "8 properties: 2-room apartment in Porto", "needs_reply": 1}, account_emails={ME})
        self.assertTrue(why_listing[-1].startswith("promotional"), why_listing)
        # needs_reply from a person with no question and no prior contact does not become "waiting for your reply"
        _sc, why_lee = score_mail_importance(
            {"label": "email", "from_name": "Lee Example", "from_addr": "lee@example.org", "subject": "Photos from the trip",
             "new_text": "Uploaded the photos.", "needs_reply": 1, "to_json": json.dumps([ME])}, account_emails={ME})
        self.assertIn("from a person", why_lee)
        self.assertNotIn("waiting for your reply", why_lee)
        # 3) transactional: below the person's question, above every newsletter / promo
        self.assertIn("booking or travel update", by_id["t-itinerary"]["importance_reason"])
        self.assertIn("order or payment update", by_id["t-delivery"]["importance_reason"])
        self.assertLess(ids.index("p-question"), ids.index("t-itinerary"))
        promo_pos = [ids.index(i) for i in ids if i in PROMO_IDS]
        for mid in ("t-itinerary", "t-delivery"):
            self.assertTrue(all(ids.index(mid) < p for p in promo_pos), ids)
        self.assertNotIn("x-listing", ids[:6])

    def test_multilingual_transactional_and_brand_token_senders(self) -> None:
        rows, meta = self.rt.mail.query_mail_for_chat_context("emails from the last 3 days", limit=25, return_meta=True)
        self.assertTrue(meta.get("ranked_window"))
        _ = rows
        tw = meta["time_window"]
        full = self.rt.mail.rank_mail_window(since_ts=tw["since_ts"], until_ts=tw["until_ts"], limit=50)
        by_id = {r["id"]: r for r in full["items"]}
        expect = {
            "ml-ru-renewal": "order or payment update",
            "ml-ru-topup": "order or payment update",
            "ml-de-invoice": "order or payment update",
            "ml-de-payment": "order or payment update",
            "ml-de-booking": "booking or travel update",
            "ml-fr-order": "order or payment update",
            "ml-es-invoice": "order or payment update",
        }
        for mid, kind in expect.items():
            why = by_id[mid]["importance_reason"]
            self.assertIn(kind, why, f"{mid}: {why}")
            self.assertNotIn("from a person", why, f"{mid}: {why}")
            self.assertNotIn("asks you a question", why, f"{mid}: {why}")
        for mid in ("b-domain-label", "b-allcaps", "b-role-info"):
            why = by_id[mid]["importance_reason"]
            self.assertNotIn("from a person", why, f"{mid}: {why}")
            self.assertNotIn("asks you a question", why, f"{mid}: {why}")
        support = by_id["b-support-reply"]["importance_reason"]
        self.assertIn("from a person", support)
        self.assertIn("thread you replied to", support)
        self.assertIn("from a person", by_id["h-host-0"]["importance_reason"])  # "Name via Platform" relay

    def test_brand_sender_heuristics(self) -> None:
        from satz_tools.mail_importance import is_brand_sender

        brand = [
            ("FlatFinder", "lena@flatfinder.example.com"), (".hostico", "robot@hostico.example.net"),
            ("shop.example.com", "orders@shop.example.com"), ("IKEA", "a@moebel.example.com"),
            ("Gardena", "kontakt@gardena.example.com"), ("Anna Baker", "info@bakery.example.org"),
            ("Ben Example", "noreply@example.org"), ("Ben Example", "notifications@example.org"),
            ("Ben Example", "alerts@example.org"), ("Ben Example", "reservations@example.org"),
            ("Ben Example", "booking@example.org"), ("Ben Example", "billing@example.org"),
        ]
        people = [
            ("Dana Example", "dana@example.org"), ("Mia via Stays Example", "relay-7f3a@stays.example.com"),
            ("Dana", "dana@example.org"), ("J. Smith", "js@example.org"), ("Анна Иванова", "anna@example.ru"),
        ]
        for name, addr in brand:
            self.assertTrue(is_brand_sender({"from_name": name, "from_addr": addr}), name + " " + addr)
        for name, addr in people:
            self.assertFalse(is_brand_sender({"from_name": name, "from_addr": addr}), name + " " + addr)

    def test_whats_important_today(self) -> None:
        self._assert_window_context("what's important today", top_id="p-question")

    def test_anything_urgent_from_yesterday(self) -> None:
        rows, meta = self._assert_window_context("anything urgent from yesterday", top_id="p-lease")
        self.assertEqual(meta["time_window"]["label"], "yesterday")
        self.assertNotIn("p-question", [r["id"] for r in rows])

    def test_wichtige_mails_heute(self) -> None:
        self._assert_window_context("wichtige Mails heute", top_id="p-question")

    def test_what_did_i_miss_defaults_to_last_7_days(self) -> None:
        rows, meta = self._assert_window_context("what did I miss", top_id="p-question")
        self.assertEqual(meta["time_window"]["label"], "last 7 days")

    def test_invoices_this_week_searches_inside_window(self) -> None:
        rows, meta = self.rt.mail.query_mail_for_chat_context("emails about invoices this week", limit=20, return_meta=True)
        self.assertTrue(meta.get("ranked_window"))
        self.assertEqual(meta["ranking_mode"], "search")
        ids = [r["id"] for r in rows]
        self.assertIn("p-invoice", ids)
        self.assertIn("inv-hosting", ids)
        self.assertNotIn("inv-old", ids)
        for r in rows:
            self.assertGreaterEqual(float(r["date"]), meta["time_window"]["since_ts"] - 1.0)
        self.assertIn("match 'invoices'", meta["coverage_line"])
        self.assertEqual(meta["query_analysis"]["all_search_terms"], ["invoices"])

    def test_zero_messages_in_window_coverage(self) -> None:
        with self.rt.mail.db_lock:
            conn = self.rt.mail._ensure_connection()
            conn.execute("UPDATE messages SET date = date - 3 * 86400")
            conn.commit()
        rows, meta = self.rt.mail.query_mail_for_chat_context("whats the most importatn email from the last 24 hours", limit=20, return_meta=True)
        self.assertEqual(rows, [])
        self.assertEqual(meta["total_in_window"], 0)
        self.assertIn("[MAIL: 0 messages in the last 24 hours", meta["coverage_line"])

    def test_summary_path_uses_window_and_hides_mislabelled_promos(self) -> None:
        qa = analyze_search_query("what's important today", domain="mail")
        res = build_mail_summary(self.rt.mail, query="what's important today", time_window=qa["time_window"])
        shape = res["result_shape"]
        tw = qa["time_window"]
        msgs = shape["messages"]
        self.assertTrue(msgs)
        for m in msgs:
            self.assertGreaterEqual(m["date"], tw["since_ts"] - 1.0)
        self.assertEqual(msgs[0]["message_id"], "p-question")
        self.assertFalse(PROMO_IDS & {m["message_id"] for m in msgs[:3]})
        hidden = {p["message_id"] for p in shape["hidden_promotions"]}
        self.assertIn("x-final-hours", hidden)  # labelled `email`, hidden by deterministic promo features
        expected_total = len([d for d in MAILBOX if tw["since_ts"] <= self.fixed_now - d["age_h"] * 3600.0])
        self.assertEqual(shape["counts"]["total_in_window"], expected_total)
        self.assertIn(f"[MAIL: {expected_total} messages today", shape["coverage"])
        # Lanes are untouched: the mislabelled promo keeps its `email` label in the labels table
        with self.rt.mail.db_lock:
            lbl = self.rt.mail._ensure_connection().execute(
                "SELECT label FROM labels WHERE message_id = 'x-final-hours'"
            ).fetchone()["label"]
        self.assertEqual(lbl, "email")

    def test_owner_query_end_to_end_context_has_coverage_and_only_window_mail(self) -> None:
        captured: list[str] = []
        orig_builder = self.rt.build_ordered_chat_messages

        def capture_msgs(**kw):
            captured.append(str(kw.get("context_str") or ""))
            return orig_builder(**kw)

        def fake_cloud(*_a, **_kw):
            yield {"delta": "The most important one is the venue question [1]."}
            yield {"__full_raw": "The most important one is the venue question [1]."}

        with mock.patch.object(self.rt, "build_ordered_chat_messages", side_effect=capture_msgs), mock.patch(
            "satz_web_harness.stream_cloud_chat", side_effect=fake_cloud
        ), mock.patch.object(self.rt, "_parse_cloud_model_id", return_value=("mistral", "mistral-medium-latest")):
            events = list(
                self.rt.stream_chat(
                    [{"role": "user", "content": "whats the most importatn email from the last 24 hours"}],
                    sources=[],
                    web_enabled=False,
                    mail_enabled=True,
                    model_id="mistral:mistral-medium-latest",
                    conversation_id="conv-mail",
                    origin="mail",
                    effort_override="low",
                )
            )
        done = [e for e in events if e.get("done")][-1]
        self.assertNotEqual((done.get("result_shape") or {}).get("kind"), "mail_summary")
        self.assertTrue(captured)
        ctx = captured[-1]
        n24 = len(self._received_between(self.fixed_now - 86400.0, self.fixed_now))
        self.assertIn(f"[MAIL: {n24} messages in the last 24 hours", ctx)
        self.assertIn("1. Dana Example: Venue for Saturday", ctx)
        for lure in ("Final hours: 24 HOURS left (0)", "Final hours: 24 HOURS left (2)", "Urgent: lease form"):
            self.assertNotIn(lure, ctx)
        self.assertTrue(any("ranked" in str(e.get("status") or "") for e in events))


def _build_recheck_mailbox() -> list[dict]:
    """Mirrors the third real-mailbox check (generic, invented data)."""
    return [
        {"id": "r-meeting", "age_h": 2, "from_name": "Olga Example", "from_addr": "olga@example.org", "to": [ME],
         "subject": "Reminder: planning meeting tomorrow at 10:00", "body": "See you tomorrow at 10:00 in room 2."},
        {"id": "me-to-olga", "age_h": 50, "from_name": "Me", "from_addr": ME, "to": ["olga@example.org"], "folder": "Sent",
         "subject": "Planning", "body": "Let us meet this week."},
        # Platform host conversation: brand-only display name, relay address and thread id vary per message
        {"id": "me-host-0", "age_h": 30, "from_name": "Me", "from_addr": ME, "to": ["relay-0@reply.stays.example.com"],
         "folder": "Sent", "thread": "thr-r0", "subject": "Reservation for Porto, Jan 3-5", "body": "Hi, is early check-in possible?"},
        *[
            {"id": f"r-host-{i}", "age_h": 1 + i * 2, "from_name": "StaysPlatform", "from_addr": f"relay-{i + 1}@reply.stays.example.com",
             "to": [ME], "thread": f"thr-r{i + 1}", "label": "information" if i % 2 else "email",
             "subject": "RE: Reservation for Porto, Jan 3-5",
             "body": "Your booking is set. Could you tell me your arrival time?" if i == 0 else f"Check-in after 15:00 works. Note {i}."}
            for i in range(7)
        ],
        # One automated billing sender, four separate threads
        {"id": "r-bill-renewal", "age_h": 6, "from_name": "HostCo", "from_addr": "billing@hostco.example.net", "to": [ME], "label": "information",
         "subject": "Renewal failed: domain expires on Dec 30", "body": "We could not renew your domain. Update your card before Dec 30."},
        {"id": "r-bill-inv1", "age_h": 8, "from_name": "HostCo", "from_addr": "billing@hostco.example.net", "to": [ME], "label": "information",
         "subject": "Invoice 1001 for hosting", "body": "Your invoice is attached."},
        {"id": "r-bill-inv2", "age_h": 9, "from_name": "HostCo", "from_addr": "billing@hostco.example.net", "to": [ME], "label": "information",
         "subject": "Invoice 1002 for hosting", "body": "Your invoice is attached."},
        {"id": "r-bill-paid", "age_h": 10, "from_name": "HostCo", "from_addr": "billing@hostco.example.net", "to": [ME], "label": "information",
         "subject": "Payment received", "body": "Thank you, your payment was received."},
        # Deadline reminder vs undated confirmations
        {"id": "r-rental", "age_h": 3, "from_name": "Rentco", "from_addr": "noreply@rentco.example.com", "to": [ME],
         "subject": "Time to return your car", "body": "Please return your car by 18:00 today at the airport desk."},
        {"id": "r-flight", "age_h": 5, "from_name": "Skyways", "from_addr": "itinerary@skyways.example.com", "to": [ME],
         "subject": "Your booking is confirmed: SKY77", "body": "Your flight booking is confirmed."},
        {"id": "r-hotel", "age_h": 7, "from_name": "Hotel Seaside", "from_addr": "reservations@seaside.example.com", "to": [ME],
         "subject": "Reservation confirmed", "body": "Your reservation is confirmed."},
        {"id": "r-photos", "age_h": 4, "from_name": "Lee Example", "from_addr": "lee@example.org", "to": [ME],
         "subject": "Photos", "body": "Uploaded the photos."},
        # Promos and a newsletter
        {"id": "rx-final", "age_h": 2.5, "from_name": "Shop Example", "from_addr": "news@shop.example.com",
         "subject": "Final hours for free shipping", "body": "Final hours! Free shipping ends tonight."},
        {"id": "rx-sale", "age_h": 11, "from_name": "Deals Example", "from_addr": "offers@deals.example.com", "label": "promotion",
         "subject": "Flash sale: 40% off", "body": "Shop now."},
        {"id": "rx-news", "age_h": 12, "from_name": "Weekly Digest", "from_addr": "newsletter@news.example.org",
         "subject": "Weekly digest", "body": "Stories of the week.", "unsub": "<https://news.example.org/unsub>"},
    ]


def _build_owner_recheck_2_mailbox() -> list[dict]:
    """Mirrors the fourth real-mailbox check (0.7.12, generic invented data): an organisation sending
    billing mail from two addresses, two people on one shared domain, a platform host thread the user
    answered only in the platform's app (no sent mail), and "return your rental car" wording."""
    return [
        {"id": "s-meeting", "age_h": 2, "from_name": "Olga Example", "from_addr": "olga@example.org", "to": [ME],
         "subject": "Reminder: planning meeting tomorrow at 10:00", "body": "See you tomorrow at 10:00 in room 2."},
        {"id": "me-to-olga2", "age_h": 50, "from_name": "Me", "from_addr": ME, "to": ["olga@example.org"], "folder": "Sent",
         "subject": "Planning", "body": "Let us meet this week."},
        # Host thread with no mail from the user at all
        *[
            {"id": f"s-host-{i}", "age_h": 1 + i * 3, "from_name": "StaysPlatform", "from_addr": f"relay-{i}@reply.stays.example.com",
             "to": [ME], "thread": f"thr-s{i}", "subject": "RE: Reservation for Lisbon, Feb 2-6",
             "body": "Could you share your arrival time?" if i == 0 else f"Parking is available. Note {i}."}
            for i in range(4)
        ],
        # One organisation, two sender addresses, four threads
        {"id": "s-bill-fail", "age_h": 5, "from_name": "HostCo", "from_addr": "billing@hostco.example.net", "to": [ME],
         "subject": "Renewal failed: domain expires on Dec 30", "body": "We could not renew your domain. Update your card before Dec 30."},
        {"id": "s-bill-req", "age_h": 6, "from_name": "HostCo", "from_addr": "noreply@hostco.example.net", "to": [ME],
         "subject": "Renewal request submitted", "body": "Your renewal request was submitted."},
        {"id": "s-bill-auto", "age_h": 7, "from_name": "HostCo", "from_addr": "noreply@hostco.example.net", "to": [ME],
         "subject": "Automatic renewal of your domain", "body": "Your domain will be renewed automatically."},
        {"id": "s-bill-topup", "age_h": 8, "from_name": "HostCo", "from_addr": "billing@hostco.example.net", "to": [ME],
         "subject": "Payment confirmation for your account", "body": "Your top-up was received."},
        # Two different people on the same shared mail domain must not fold together
        {"id": "s-ann", "age_h": 3, "from_name": "Ann Example", "from_addr": "ann@mail.example.com", "to": [ME],
         "subject": "Lunch on Friday?", "body": "Are you free for lunch on Friday?"},
        {"id": "s-ben", "age_h": 4, "from_name": "Ben Example", "from_addr": "ben@mail.example.com", "to": [ME],
         "subject": "Can you review my draft?", "body": "Could you take a look at my draft today?"},
        {"id": "s-cara", "age_h": 9, "from_name": "Cara Example", "from_addr": "cara@mail.example.com", "to": [ME],
         "subject": "Question about the trip", "body": "Do you still have the booking number for the trip?"},
        # Rental car wording seen in the real mailbox
        {"id": "s-rental", "age_h": 3.5, "from_name": "Rentco", "from_addr": "noreply@rentco.example.com", "to": [ME],
         "subject": "It's almost time to return your rental car", "body": "Please return your rental car by 18:00 today."},
        {"id": "sx-final", "age_h": 2.5, "from_name": "Shop Example", "from_addr": "news@shop.example.com",
         "subject": "Final hours for free shipping", "body": "Final hours! Free shipping ends tonight."},
    ]


class TestOwnerMailboxRecheck2Mirror(_MailboxFixture):
    MAILBOX_DOCS = _build_owner_recheck_2_mailbox()

    def test_org_fold_people_kept_platform_conversation_and_rental(self) -> None:
        rows, meta = self.rt.mail.query_mail_for_chat_context(
            "whats the most importatn email from the last 24 hours", limit=20, return_meta=True
        )
        ids = [r["id"] for r in rows]
        by_id = {r["id"]: r for r in rows}
        # The organisation's four mails from two addresses count as one sender: at most 2 slots.
        org_items = [i for i in ids if i.startswith("s-bill-")]
        self.assertLessEqual(len(org_items), 2, ids)
        self.assertIn("s-bill-fail", ids)
        # Three people on one shared domain are three senders, never folded into each other.
        for pid in ("s-ann", "s-ben", "s-cara"):
            self.assertIn(pid, ids, ids)
            self.assertNotIn("more from", by_id[pid].get("importance_reason") or "")
        # A live platform conversation the user answered elsewhere still ranks high.
        host = [i for i in ids if i.startswith("s-host-")]
        self.assertEqual(len(host), 1, ids)
        self.assertIn("active conversation", by_id[host[0]]["importance_reason"])
        # Below people's direct questions and deadlines, above routine automated mail.
        for routine in ("s-bill-req", "s-bill-auto", "s-bill-topup"):
            if routine in ids:
                self.assertLess(ids.index(host[0]), ids.index(routine), ids)
        # "Return your rental car" is a travel update with a deadline.
        self.assertIn("s-rental", ids)
        self.assertIn("booking or travel update", by_id["s-rental"]["importance_reason"])
        self.assertNotIn("sx-final", ids[:5])
        self.assertIn("[MAIL: ", meta["coverage_line"])


class TestRealMailboxRecheckMirror(_MailboxFixture):
    MAILBOX_DOCS = _build_recheck_mailbox()

    def test_known_contact_first_host_thread_top3_deadlines_and_sender_diversity(self) -> None:
        ct_mgr = getattr(self.rt.mail, "contacts", None) or getattr(self.rt, "contacts", None)
        self.assertIsNotNone(ct_mgr)

        def fake_contact(addr: str):
            return {"status": "active", "source": "manual", "pinned": 0} if addr == "olga@example.org" else None

        with mock.patch.object(ct_mgr, "get_contact_by_email", side_effect=fake_contact):
            rows, meta = self.rt.mail.query_mail_for_chat_context(
                "whats the most importatn email from the last 24 hours", limit=20, return_meta=True
            )
        ids = [r["id"] for r in rows]
        by_id = {r["id"]: r for r in rows}
        self.assertEqual(len(rows), 8, ids)
        self.assertEqual(ids[0], "r-meeting", ids)
        self.assertIn("known contact", by_id["r-meeting"]["importance_reason"])
        host = [i for i in ids if i.startswith("r-host-")]
        self.assertEqual(len(host), 1, ids)
        self.assertLess(ids.index(host[0]), 3, ids)
        self.assertEqual(by_id[host[0]]["thread_count"], 7)
        self.assertIn("from a person", by_id[host[0]]["importance_reason"])
        # Deadline reminders above plain confirmations
        for dl in ("r-rental", "r-bill-renewal"):
            for plain in ("r-flight", "r-hotel", "r-bill-inv1"):
                if plain in ids:
                    self.assertLess(ids.index(dl), ids.index(plain), ids)
        # No sender more than twice; the failed renewal represents the billing sender
        senders = [str(r["from_addr"]).lower() for r in rows]
        self.assertTrue(all(senders.count(x) <= 2 for x in senders), senders)
        self.assertIn("r-bill-renewal", ids)
        self.assertIn("and 2 more from HostCo", by_id["r-bill-renewal"]["importance_reason"])
        self.assertFalse({"rx-final", "rx-sale", "rx-news"} & set(ids), ids)
        self.assertIn("[MAIL: ", meta["coverage_line"])


if __name__ == "__main__":
    unittest.main()
