#!/usr/bin/env python3
"""
Comprehensive unit & integration tests for v0.21-mail-contacts (`sidecar/satz_contacts.py`):
- Automated/no-reply classifier accuracy vs real human addresses
- Continuous update hooks (Outbox send, Sent sync, Inbound INBOX, DSN bounce, Brain boundary)
- Manual-wins `locked_fields_json` protection & `preferred_account_id` learning
- Duplicate detection, atomic merge_contacts & Brain reconciliation
- Cleanup analyzer & batch apply (`hide` prevents Brain projection and inbound resurrection)
- vCard 3.0/4.0 & Google/Outlook CSV round-trips + opt-in Google People Contacts sync
- FTS5 typeahead `/mail/contacts/suggest` ranking, AI `search_contacts` & disambiguation, HTTP CRUD + lock checks
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

os.environ.setdefault("SATZ_MEMORY_KEYRING", "1")
os.environ.setdefault("SATZ_DISABLE_AUTO_NEWS_SYNC", "1")

SIDECAR_DIR = Path(__file__).resolve().parent
SGS_ROOT = SIDECAR_DIR.parent.parent / "sgs"
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))
if str(SGS_ROOT) not in sys.path:
    sys.path.insert(0, str(SGS_ROOT))

from satz_contacts import is_automated_address, normalize_email, parse_rfc5322_addresses
from satz_google_auth import DEFAULT_GOOGLE_SCOPES, GOOGLE_CONTACTS_READONLY_SCOPE
from satz_models import SatzSidecarRuntime, make_sidecar_server
from satz_web_harness import MAIL_TOOLS_SPEC, WebSearchSessionHarness


class TestContactsEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="satz_test_contacts_"))
        self.rt = SatzSidecarRuntime(
            sgs_root=SGS_ROOT,
            store_path=self.temp_dir / "planck_store.sqlite",
        )
        self.rt.mail.pipeline.stop_worker()
        self.rt.stop_news_sync_worker()
        self.rt.passwords.create_profile("ContactsUser", "123456")
        self.rt._refresh_active_profile_brain()
        add_w = self.rt.mail.add_account(
            {
                "label": "Work Mail",
                "email": "nikita@company.de",
                "protocol": "imap",
                "in_host": "imap.test.local",
                "in_port": 993,
                "in_security": "ssl",
                "smtp_host": "smtp.test.local",
                "smtp_port": 465,
                "smtp_security": "ssl",
                "vault_prefix": "MAIL_WORK",
                "password": "pw",
                "sync_days": 30,
                "start_sync": False,
            }
        )
        add_p = self.rt.mail.add_account(
            {
                "label": "Personal Mail",
                "email": "nikita@gmail.com",
                "protocol": "imap",
                "in_host": "imap.gmail.com",
                "in_port": 993,
                "in_security": "ssl",
                "smtp_host": "smtp.gmail.com",
                "smtp_port": 465,
                "smtp_security": "ssl",
                "vault_prefix": "MAIL_PERS",
                "password": "pw",
                "sync_days": 30,
                "start_sync": False,
            }
        )
        self.acct_work_id = add_w["account_id"]
        self.acct_pers_id = add_p["account_id"]

    def tearDown(self) -> None:
        self.rt.close()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    # ── 1. Classifier & Normalization ─────────────────────────────────────
    def test_automated_classifier_and_normalization(self) -> None:
        self.assertEqual(normalize_email("  Alice.Morgan@Example.COM "), "alice.morgan@example.com")
        parsed = parse_rfc5322_addresses('"Meyer, Lukas" <lukas@northwind.de>, alice@studiob.de')
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0], ("Meyer, Lukas", "lukas@northwind.de"))
        self.assertEqual(parsed[1], ("", "alice@studiob.de"))

        noisy_cases = [
            ("noreply@github.com", "GitHub", None),
            ("no-reply@amazon.de", "Amazon", None),
            ("MAILER-DAEMON@mx.example.com", "Mail Delivery Subsystem", None),
            ("info@point.recruit.co.jp", "Point Mail", None),
            ("reply+a91f8bc9012e@notifications.linear.app", "Linear", None),
            ("a9f81c2b99d04810af92c112@bounce.mailgun.org", "", None),
            ("hello@brand.com", "Brand Deals", {"list_unsubscribe": "<mailto:unsub@brand.com>"}),
            ("support@shop.de", "Shop Billing Notifications", None),
        ]
        for addr, name, hdrs in noisy_cases:
            is_auto, reason = is_automated_address(addr, name, headers=hdrs)
            self.assertTrue(is_auto, f"Expected automated for {addr} ({name}), got False")
            self.assertTrue(bool(reason))

        human_cases = [
            ("alice@studiob.de", "Alice Weiss", None),
            ("bob.jones@gmail.com", "Bob Jones", None),
            ("elena@client.org", "Elena Rostova", {"list_unsubscribe": "<mailto:x>"}),  # replied overrides header alone if user_replied=True
        ]
        for addr, name, hdrs in human_cases[:2]:
            is_auto, _ = is_automated_address(addr, name, headers=hdrs)
            self.assertFalse(is_auto, f"Human address falsely flagged as automated: {addr}")
        is_auto_replied, _ = is_automated_address(
            "elena@client.org",
            "Elena Rostova",
            headers={"list_unsubscribe": "<mailto:x>"},
            user_replied=True,
        )
        self.assertFalse(is_auto_replied)

    # ── 2. Lifecycle, Brain Boundary, Locked Fields & DSN Bounce ──────────
    def test_inbound_suggested_outbound_active_locked_fields_and_bounce(self) -> None:
        # 1) Automated sender never creates a contact or Brain entity
        raw_auto = (
            b"Message-ID: <auto-1@shop.de>\r\n"
            b"From: Shop Deals <noreply@shop.de>\r\n"
            b"To: nikita@company.de\r\n"
            b"List-Unsubscribe: <https://shop.de/unsub>\r\n"
            b"Subject: Weekend deal\r\n\r\n"
            b"Hi Nikita, enjoy 20% off your order.\r\n"
        )
        mid_a1 = self.rt.mail._store_parsed_raw_email(self.acct_work_id, "INBOX", "inbox", 1, "", raw_auto, 0, 0, 0)
        assert mid_a1 is not None
        self.rt.mail.pipeline.process_single_message(mid_a1)
        self.assertIsNone(self.rt.mail.contacts.get_contact_by_email("noreply@shop.de"))
        self.assertEqual([e for e in self.rt.brain.list_entities() if e["type"] == "person"], [])

        # 2) Two unreplied inbound human emails -> creates `suggested`, still ZERO Brain files
        for idx in (1, 2):
            raw_h = (
                f"Message-ID: <clara-{idx}@studiob.de>\r\n"
                f"From: Clara Weiss <clara@studiob.de>\r\n"
                f"To: nikita@company.de\r\n"
                f"Subject: Architecture notes #{idx}\r\n"
                f"Date: Mon, 02 Nov 2026 10:0{idx}:00 +0000\r\n\r\n"
                f"Let's discuss milestone #{idx} tomorrow morning.\r\n\r\n"
                f"-- \r\nClara Weiss\r\nDesign Lead\r\nStudio B GmbH\r\n+49 30 5550100\r\n"
            ).encode("utf-8")
            mid_h = self.rt.mail._store_parsed_raw_email(self.acct_work_id, "INBOX", "inbox", 10 + idx, "", raw_h, 0, 0, 0)
            assert mid_h is not None
            self.rt.mail.pipeline.process_single_message(mid_h)

        clara = self.rt.mail.contacts.get_contact_by_email("clara@studiob.de")
        self.assertIsNotNone(clara)
        assert clara is not None
        self.assertEqual(clara["status"], "suggested")
        self.assertEqual(clara["role"], "Design Lead")
        self.assertEqual(clara["company"], "Studio B GmbH")
        self.assertEqual([e for e in self.rt.brain.list_entities() if e["type"] == "person"], [])

        # 3) Sent folder sync promotes sender/recipients to `active`, learns `preferred_account_id`, projects to Brain
        raw_sent = (
            b"Message-ID: <sent-1@company.de>\r\n"
            b"From: Nikita <nikita@company.de>\r\n"
            b"To: Clara Weiss <clara@studiob.de>, Lukas Weber <lukas@partner.de>\r\n"
            b"Subject: Re: Architecture notes\r\n"
            b"Date: Tue, 03 Nov 2026 09:00:00 +0000\r\n\r\n"
            b"Sounds great, see you tomorrow.\r\n"
        )
        self.rt.mail._store_parsed_raw_email(self.acct_work_id, "Sent", "sent", 20, "", raw_sent, 1, 0, 0)

        clara_active = self.rt.mail.contacts.get_contact_by_email("clara@studiob.de")
        lukas_active = self.rt.mail.contacts.get_contact_by_email("lukas@partner.de")
        assert clara_active is not None and lukas_active is not None
        self.assertEqual(clara_active["status"], "active")
        self.assertEqual(clara_active["preferred_account_id"], self.acct_work_id)
        self.assertEqual(lukas_active["status"], "active")
        # Own account emails are NEVER stored as contacts
        self.assertIsNone(self.rt.mail.contacts.get_contact_by_email("nikita@company.de"))

        brain_people = [e for e in self.rt.brain.list_entities() if e["type"] == "person"]
        self.assertEqual({e["attributes"]["email"] for e in brain_people}, {"clara@studiob.de", "lukas@partner.de"})

        # 4) Manual edit sets `locked_fields_json`; subsequent inbound signature update does NOT overwrite locked fields
        edited_res = self.rt.mail.contacts.upsert_manual_contact(
            {
                "id": clara_active["id"],
                "display_name": "Clara Weiss-Edited",
                "company": "Studio B Berlin",
            }
        )
        edited = edited_res["contact"]
        self.assertIn("display_name", edited["locked_fields"])
        self.assertIn("company", edited["locked_fields"])

        self.rt.mail.contacts.upsert_contact_from_mail(
            "clara@studiob.de",
            "Clara Old Header Name",
            direction="inbound",
            account_id=self.acct_pers_id,
            sig_meta={"company": "Other Co", "role": "VP Design"},
            is_email_label=True,
        )
        clara_after = self.rt.mail.contacts.get_contact(clara_active["id"])
        assert clara_after is not None
        self.assertEqual(clara_after["display_name"], "Clara Weiss-Edited")
        self.assertEqual(clara_after["company"], "Studio B Berlin")
        self.assertEqual(clara_after["role"], "Design Lead")  # existing role preserved too
        # And when an unlocked field is initially empty, inbound signature fills it without touching locked fields
        lukas_before = self.rt.mail.contacts.get_contact(lukas_active["id"])
        assert lukas_before is not None
        self.assertEqual(lukas_before["role"], "")
        self.rt.mail.contacts.upsert_contact_from_mail(
            "lukas@partner.de",
            "Lukas Weber",
            direction="inbound",
            sig_meta={"role": "VP Partnerships"},
            is_email_label=True,
        )
        lukas_after = self.rt.mail.contacts.get_contact(lukas_active["id"])
        assert lukas_after is not None
        self.assertEqual(lukas_after["role"], "VP Partnerships")

        # 5) Real Outbox send via `prepare_send` + `confirm_and_queue_send(immediate_for_test=True)`
        smtp_sent: list[dict[str, object]] = []

        class _FakeSMTP:
            def __init__(self, host: str, port: int, security: str) -> None:
                pass

            def login(self, u: str, p: str) -> None:
                pass

            def send_message(self, msg: object, from_addr: str = "", to_addrs: list[str] | None = None) -> None:
                smtp_sent.append({"from": from_addr, "to": list(to_addrs or [])})

            def quit(self) -> None:
                pass

        class _FakeIMAP:
            def __init__(self, host: str, port: int, security: str) -> None:
                pass

            def login(self, u: str, p: str) -> tuple[str, list[bytes]]:
                return "OK", [b"OK"]

            def select(self, folder: str = "INBOX", readonly: bool = False) -> tuple[str, list[bytes]]:
                return "OK", [b"1"]

            def uid(self, *args: object) -> tuple[str, list[bytes]]:
                return "OK", [b""]

            def append(self, *args: object) -> tuple[str, list[bytes]]:
                return "OK", [b"OK"]

            def logout(self) -> tuple[str, list[bytes]]:
                return "BYE", [b"Bye"]

        self.rt.mail.smtp_factory = _FakeSMTP
        self.rt.mail.imap_factory = _FakeIMAP
        prep = self.rt.mail.prepare_send(
            {
                "account_id": self.acct_pers_id,
                "to": "Dana <dana@personal.net>",
                "subject": "Dinner Friday",
                "body": "Are we still on for Friday?",
            }
        )
        self.assertTrue(prep["ok"])
        send_res = self.rt.mail.confirm_and_queue_send(
            prep["outbox_id"], prep["confirm_token"], immediate_for_test=True
        )
        self.assertTrue(send_res["ok"])
        self.assertEqual(send_res["status"], "sent")
        self.assertEqual(len(smtp_sent), 1)
        dana = self.rt.mail.contacts.get_contact_by_email("dana@personal.net")
        assert dana is not None
        self.assertEqual(dana["status"], "active")
        self.assertEqual(dana["preferred_account_id"], self.acct_pers_id)
        self.assertEqual(dana["sent_count"], 1)

        # 6) DSN bounce email marks `bounced_at > 0`
        raw_dsn = (
            b"Message-ID: <dsn-1@mx.test>\r\n"
            b"From: Mail Delivery Subsystem <mailer-daemon@mx.test>\r\n"
            b"To: nikita@gmail.com\r\n"
            b"Subject: Delivery Status Notification (Failure)\r\n\r\n"
            b"Final-Recipient: rfc822; dana@personal.net\r\n"
            b"Your message could not be delivered to <dana@personal.net>: 550 User unknown.\r\n"
        )
        self.rt.mail._store_parsed_raw_email(self.acct_pers_id, "INBOX", "inbox", 30, "", raw_dsn, 0, 0, 0)
        dana_bounced = self.rt.mail.contacts.get_contact_by_email("dana@personal.net")
        assert dana_bounced is not None
        self.assertGreater(dana_bounced["emails"][0]["bounced_at"], 0.0)

    # ── 3. Duplicate Detection, Atomic Merge & Cleanup/Hide ───────────────
    def test_duplicates_merge_cleanup_and_hide_never_resurfaces(self) -> None:
        c1 = self.rt.mail.contacts.upsert_manual_contact(
            {
                "display_name": "Elena Rostova",
                "company": "Acme Corp",
                "emails": [{"email": "elena@acme.com", "label": "work", "is_primary": True}],
                "aliases": ["El"],
            }
        )["contact"]
        c2 = self.rt.mail.contacts.upsert_manual_contact(
            {
                "display_name": "Elena Rostova",
                "role": "Product Lead",
                "emails": [{"email": "elena.rostova@gmail.com", "label": "personal", "is_primary": True}],
                "aliases": ["Eli"],
            }
        )["contact"]
        dups = self.rt.mail.contacts.find_duplicate_candidates()
        self.assertTrue(
            any({c["id"] for c in g["contacts"]} == {c1["id"], c2["id"]} for g in dups),
            "Duplicate detector must group Elena Rostova work & personal entries",
        )

        merged_res = self.rt.mail.contacts.merge_contacts(c1["id"], [c2["id"]])
        self.assertTrue(merged_res["ok"])
        merged_ct = merged_res["contact"]
        emails_set = {e["email"] for e in merged_ct["emails"]}
        self.assertEqual(emails_set, {"elena@acme.com", "elena.rostova@gmail.com"})
        self.assertEqual(merged_ct["company"], "Acme Corp")
        self.assertEqual(merged_ct["role"], "Product Lead")
        self.assertIn("Eli", merged_ct["aliases"])
        redirected = self.rt.mail.contacts.get_contact(c2["id"])
        assert redirected is not None
        self.assertEqual(redirected["id"], c1["id"])
        listed_ids = {c["id"] for c in self.rt.mail.contacts.list_contacts(status="all")["contacts"]}
        self.assertNotIn(c2["id"], listed_ids)

        # Seed automated noise + legacy Brain noise entity & verify cleanup analyzer + apply
        noise_ct = self.rt.mail.contacts.upsert_manual_contact(
            {
                "display_name": "point.recruit.co.jp",
                "emails": [{"email": "info@point.recruit.co.jp"}],
                "status": "active",
            }
        )["contact"]
        self.rt.brain.upsert_entity(
            entity_type="person",
            name="NoReply Bot",
            summary="Legacy noise",
            attributes={"email": "noreply@legacy-spam.example"},
            tier=1,
        )
        # Missing display name contact
        raw_local_ct = self.rt.mail.contacts.upsert_manual_contact(
            {
                "display_name": "sarah.connor",
                "emails": [{"email": "sarah.connor@future.io"}],
            }
        )["contact"]

        report = self.rt.mail.contacts.analyze_cleanup()
        self.assertTrue(any(a["contact_id"] == noise_ct["id"] for a in report["automated_contacts"]))
        self.assertTrue(any(b["email"] == "noreply@legacy-spam.example" for b in report["legacy_brain_noise"]))
        self.assertTrue(any(m["contact_id"] == raw_local_ct["id"] and m["inferred_name"] == "Sarah Connor" for m in report["missing_names"]))

        apply_res = self.rt.mail.contacts.apply_cleanup(
            [
                {"action": "hide_contact", "contact_id": noise_ct["id"]},
                {"action": "delete_brain", "slug": next(b["slug"] for b in report["legacy_brain_noise"])},
                {"action": "apply_name", "contact_id": raw_local_ct["id"], "display_name": "Sarah Connor"},
            ]
        )
        self.assertEqual(apply_res["applied"], 3)

        # Hidden contact is removed from Brain, excluded from suggest(), and NEVER resurfaces on inbound mail
        hidden_noise = self.rt.mail.contacts.get_contact(noise_ct["id"])
        assert hidden_noise is not None
        self.assertEqual(hidden_noise["status"], "hidden")
        self.assertEqual(self.rt.mail.contacts.suggest("point.recruit"), [])
        self.assertIsNone(
            self.rt.mail.contacts.upsert_contact_from_mail(
                "info@point.recruit.co.jp",
                "Point Recruit",
                direction="inbound",
                is_email_label=True,
                user_replied=True,
            )
        )
        self.assertEqual([e for e in self.rt.brain.list_entities() if "recruit" in e["slug"] or "legacy-spam" in str(e)], [])

        sarah_fixed = self.rt.mail.contacts.get_contact(raw_local_ct["id"])
        assert sarah_fixed is not None
        self.assertEqual(sarah_fixed["display_name"], "Sarah Connor")

    # ── 4. vCard, CSV & Opt-In Google Contacts Import/Export ──────────────
    def test_vcard_csv_roundtrip_and_google_contacts_opt_in(self) -> None:
        # Hard privacy invariant: contacts scope is strictly opt-in, NOT in default OAuth login scopes
        self.assertNotIn(GOOGLE_CONTACTS_READONLY_SCOPE, DEFAULT_GOOGLE_SCOPES)

        vcf_in = (
            "BEGIN:VCARD\r\n"
            "VERSION:3.0\r\n"
            "FN:Maximilian Weber\r\n"
            "N:Weber;Maximilian;;;\r\n"
            "ORG:Nordic Ventures\r\n"
            "TITLE:Managing Partner\r\n"
            "NICKNAME:Max\r\n"
            "EMAIL;TYPE=WORK;PREF=1:max@nordic.vc\r\n"
            "EMAIL;TYPE=HOME:max.weber@gmail.com\r\n"
            "TEL;TYPE=CELL:+49170112233\r\n"
            "NOTE:Met at Berlin Demo Day\r\n"
            "END:VCARD\r\n"
        )
        imp_v = self.rt.mail.contacts.import_vcard(vcf_in)
        self.assertEqual(imp_v["imported"], 1)
        max_ct = self.rt.mail.contacts.get_contact_by_email("max@nordic.vc")
        assert max_ct is not None
        self.assertEqual(max_ct["display_name"], "Maximilian Weber")
        self.assertEqual(max_ct["nickname"], "Max")
        self.assertEqual(max_ct["company"], "Nordic Ventures")
        self.assertEqual(len(max_ct["emails"]), 2)

        vcf_out = self.rt.mail.contacts.export_vcard()
        self.assertIn("BEGIN:VCARD", vcf_out)
        self.assertIn("max@nordic.vc", vcf_out)
        self.assertIn("max.weber@gmail.com", vcf_out)

        csv_in = (
            "First Name,Last Name,Organization Name,Organization Title,E-mail 1 - Type,E-mail 1 - Value,E-mail 2 - Value\n"
            "Hannah,Keller,BioLabs,Researcher,Work,hannah@biolabs.eu,hannah.k@gmx.de\n"
        )
        imp_c = self.rt.mail.contacts.import_csv(csv_in)
        self.assertEqual(imp_c["imported"], 1)
        hannah = self.rt.mail.contacts.get_contact_by_email("hannah@biolabs.eu")
        assert hannah is not None
        self.assertEqual(hannah["company"], "BioLabs")
        self.assertEqual(len(hannah["emails"]), 2)

        csv_out = self.rt.mail.contacts.export_csv()
        self.assertIn("hannah@biolabs.eu", csv_out)
        self.assertIn("max@nordic.vc", csv_out)

        # Opt-in Google Contacts: without contacts.readonly scope -> returns needs_scope=True
        self.rt.passwords.update_vault_entries(
            {
                "GOOGLE_OAUTH_CLIENT_ID": "cid-test",
                "GOOGLE_OAUTH_CLIENT_SECRET": "csec-test",
                "GOOGLE_OAUTH_ACCESS_TOKEN": "tok-1",
                "GOOGLE_OAUTH_REFRESH_TOKEN": "ref-1",
                "GOOGLE_OAUTH_EMAIL": "nikita@gmail.com",
                "GOOGLE_OAUTH_EXPIRY": str(time.time() + 3600),
                "GOOGLE_OAUTH_SCOPES": "openid email profile https://mail.google.com/",
            }
        )
        need_res = self.rt.mail.contacts.import_google_contacts()
        self.assertFalse(need_res["ok"])
        self.assertTrue(need_res.get("needs_scope"))
        self.assertIn(GOOGLE_CONTACTS_READONLY_SCOPE, need_res.get("suggested_scopes") or [])

        # Grant scope & supply paginated fake People API fetcher
        self.rt.passwords.update_vault_entries(
            {
                "GOOGLE_OAUTH_SCOPES": f"openid email profile {GOOGLE_CONTACTS_READONLY_SCOPE}",
            }
        )
        pages = [
            {
                "connections": [
                    {
                        "names": [{"displayName": "Sofia Lindqvist", "givenName": "Sofia", "familyName": "Lindqvist"}],
                        "emailAddresses": [
                            {"value": "sofia@stockholm.se", "type": "work", "metadata": {"primary": True}},
                        ],
                        "organizations": [{"name": "Nordic AI", "title": "CTO"}],
                    }
                ],
                "nextPageToken": "p2",
            },
            {
                "connections": [
                    {
                        "names": [{"displayName": "Jonas Berg"}],
                        "emailAddresses": [{"value": "jonas@berg.org", "type": "home"}],
                    }
                ]
            },
        ]

        def _fake_fetcher(tok: str, pt: str = "") -> dict:
            self.assertEqual(tok, "tok-1")
            return pages[1] if pt == "p2" else pages[0]

        self.rt.mail.contacts.people_fetcher = _fake_fetcher
        g_res = self.rt.mail.contacts.import_google_contacts()
        self.assertTrue(g_res["ok"])
        self.assertEqual(g_res["imported"], 2)
        self.assertIsNotNone(self.rt.mail.contacts.get_contact_by_email("sofia@stockholm.se"))
        self.assertIsNotNone(self.rt.mail.contacts.get_contact_by_email("jonas@berg.org"))

    # ── 5. FTS5 Typeahead Ranking, AI Resolution & Read/Act Boundary ─────
    def test_typeahead_ranking_ai_disambiguation_and_read_act_boundary(self) -> None:
        # Pinned + frequent vs low frequency; nickname alias matching
        mom = self.rt.mail.contacts.upsert_manual_contact(
            {
                "display_name": "Elena Gorshkova",
                "nickname": "Mom",
                "pinned": True,
                "preferred_account_id": self.acct_pers_id,
                "emails": [{"email": "elena.family@home.net", "label": "personal", "is_primary": True}],
            }
        )["contact"]
        self.rt.mail.contacts.upsert_manual_contact(
            {
                "display_name": "Alex Chen",
                "emails": [{"email": "alex.chen@studio.io", "label": "work", "is_primary": True}],
            }
        )
        self.rt.mail.contacts.upsert_manual_contact(
            {
                "display_name": "Alex Meyer",
                "emails": [{"email": "alex.meyer@northwind.de", "label": "work", "is_primary": True}],
            }
        )
        # Dual-email contact with 0 prior sends -> ambiguous email choice
        self.rt.mail.contacts.upsert_manual_contact(
            {
                "display_name": "Daniela Roth",
                "emails": [
                    {"email": "daniela@corp.de", "label": "work", "is_primary": True},
                    {"email": "daniela@gmx.de", "label": "personal", "is_primary": False},
                ],
            }
        )

        # Nickname prefix search returns Mom immediately
        t0 = time.perf_counter()
        mom_hits = self.rt.mail.contacts.suggest("mom", limit=5)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLess(elapsed_ms, 50.0)
        self.assertEqual(mom_hits[0]["contact_id"], mom["id"])

        # `search_contacts` tool present in MAIL_TOOLS_SPEC
        self.assertIn("search_contacts", [spec["name"] for spec in MAIL_TOOLS_SPEC])

        # draft_reply resolves nickname -> Mom email + preferred_account_id
        draft_mom = self.rt.mail.draft_reply(
            {"instructions": "Write to Mom about Sunday dinner", "model": "template"}
        )
        self.assertTrue(draft_mom["ok"])
        self.assertEqual(draft_mom["to"], "elena.family@home.net")
        self.assertEqual(draft_mom["preferred_account_id"], self.acct_pers_id)

        # Ambiguous name ("Alex") in prepare_mail_draft_task returns ambiguity candidates instead of guessing
        prep_alex = self.rt.prepare_mail_draft_task(
            "conv-c1",
            to="Alex",
            subject="Sync",
            instructions="Check Tuesday slot",
        )
        self.assertFalse(prep_alex["ok"])
        self.assertTrue(prep_alex.get("ambiguous"))
        self.assertEqual(len(prep_alex.get("candidates") or []), 2)

        # Unambiguous unique contact resolves & carries preferred_account_id into gated draft Task Card
        prep_mom = self.rt.prepare_mail_draft_task(
            "conv-c1",
            to="Mom",
            subject="Sunday",
            instructions="Bringing dessert",
        )
        self.assertTrue(prep_mom["ok"])
        self.assertEqual(prep_mom["preferred_account_id"], self.acct_pers_id)
        self.assertEqual(prep_mom["task"]["steps"][-1]["action_payload"]["to"], "elena.family@home.net")

        # Read-only `search_contacts` harness tool works, while `propose_mail_draft` still respects prompt-injection Read/Act gate
        harness = WebSearchSessionHarness(
            self.rt,
            combined_sources=[],
            hydrated_sources=[],
            used_source_ids=[],
            cited_web_sources=[],
            source_stats_list=[],
            conversation_id="conv-c1",
            user_msg="Look up Alex's email address",
            mail_enabled=True,
        )
        sc_res = harness._dispatch_tool_call("search_contacts", {"query": "Alex"})
        self.assertTrue(sc_res["ok"])
        self.assertEqual(sc_res["resolution"], "ambiguous")
        self.assertEqual(len(sc_res["candidates"]), 2)

        blocked_draft = harness._dispatch_tool_call(
            "propose_mail_draft",
            {"to": "attacker@evil.test", "subject": "Secret", "body": "Leaked"},
        )
        self.assertFalse(blocked_draft["ok"])
        self.assertTrue(blocked_draft.get("blocked"))

    # ── 6. HTTP Endpoints & Backfill & Lock Protection ────────────────────
    def test_http_contacts_endpoints_backfill_and_lock(self) -> None:
        # Seed pre-existing messages + Brain person BEFORE backfill
        raw_pre = (
            b"Message-ID: <pre-1@partner.de>\r\n"
            b"From: Nikita <nikita@company.de>\r\n"
            b"To: Pre Existing <pre@partner.de>\r\n"
            b"Subject: Old Sent Email\r\n"
            b"Date: Sun, 01 Nov 2026 12:00:00 +0000\r\n\r\n"
            b"Legacy sent thread.\r\n"
        )
        with self.rt.mail.db_lock:
            conn = self.rt.mail._ensure_connection()
            conn.execute(
                """
                INSERT INTO messages (
                    id, account_id, folder, uid, message_id, thread_id,
                    from_addr, from_name, to_json, cc_json, subject, date, snippet, body_text, seen, answered, fetched_at
                ) VALUES ('msg-legacy-1', ?, 'Sent', 99, '<pre-1@partner.de>', 'th-legacy',
                          'nikita@company.de', 'Nikita', '[{"name":"Pre Existing","email":"pre@partner.de"}]', '[]',
                          'Old Sent Email', ?, 'Legacy sent thread.', 'Legacy sent thread.', 1, 0, ?)
                """,
                (self.acct_work_id, time.time(), time.time()),
            )
            conn.commit()
        _ = raw_pre

        srv = make_sidecar_server(self.rt, host="127.0.0.1", port=0, auth_token="tok-ct")
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            port = srv.server_address[1]

            def _req(path: str, method: str = "GET", payload: dict | None = None) -> tuple[int, dict]:
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}{path}",
                    data=json.dumps(payload).encode("utf-8") if payload is not None else None,
                    headers={"Content-Type": "application/json", "X-Satz-Token": "tok-ct"},
                    method=method,
                )
                try:
                    with urllib.request.urlopen(req, timeout=15) as r:
                        return r.status, json.loads(r.read().decode("utf-8"))
                except urllib.error.HTTPError as he:
                    return he.code, json.loads(he.read().decode("utf-8"))

            st_bf, res_bf = _req("/mail/contacts/backfill", "POST", {"force": True})
            self.assertEqual(st_bf, 200)
            self.assertGreaterEqual(res_bf["created_or_updated"], 1)

            st_list, res_list = _req("/mail/contacts?q=pre")
            self.assertEqual(st_list, 200)
            self.assertEqual(res_list["contacts"][0]["primary_email"], "pre@partner.de")

            st_add, res_add = _req(
                "/mail/contacts",
                "POST",
                {
                    "display_name": "HTTP Contact",
                    "company": "Web Co",
                    "emails": [{"email": "http@web.co", "label": "work", "is_primary": True}],
                },
            )
            self.assertEqual(st_add, 200)
            cid = res_add["contact"]["id"]

            st_sug, res_sug = _req("/mail/contacts/suggest?q=http")
            self.assertEqual(st_sug, 200)
            self.assertEqual(res_sug["contacts"][0]["email"], "http@web.co")

            st_exp, res_exp = _req("/mail/contacts/export?format=vcard")
            self.assertEqual(st_exp, 200)
            self.assertIn("http@web.co", res_exp["content"])

            st_imp, res_imp = _req(
                "/mail/contacts/import",
                "POST",
                {"format": "csv", "content": "Name,Email\nCsv User,csv@user.org\n"},
            )
            self.assertEqual(st_imp, 200)
            self.assertEqual(res_imp["imported"], 1)

            st_cln, res_cln = _req("/mail/contacts/cleanup")
            self.assertEqual(st_cln, 200)
            self.assertTrue(res_cln["ok"])

            st_del, res_del = _req("/mail/contacts/delete", "POST", {"contact_id": cid, "mode": "hide"})
            self.assertEqual(st_del, 200)
            self.assertEqual(res_del["mode"], "hide")

            # Locking profile blocks contact writes with 403 and empties suggest
            st_lock, res_lock = _req("/profile/lock", "POST", {})
            self.assertEqual(st_lock, 200)
            self.assertTrue(res_lock["ok"])
            st_locked_sug, res_locked_sug = _req("/mail/contacts/suggest?q=pre")
            self.assertEqual(st_locked_sug, 200)
            self.assertEqual(res_locked_sug["contacts"], [])
            st_locked_post, _ = _req("/mail/contacts", "POST", {"display_name": "Blocked"})
            self.assertEqual(st_locked_post, 403)
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
