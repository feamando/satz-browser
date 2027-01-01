"""
Tests for M4 Mail Summary (`sidecar/satz_tools/mail_summary.py` & `stream_chat` integration).
Uses 3 completely unrelated synthetic mailboxes (culinary studio, legal practice, indie record label).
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

from satz_models import SatzSidecarRuntime  # noqa: E402
from satz_tools.mail_summary import (  # noqa: E402
    build_mail_summary,
    is_mail_summary_query,
    parse_summary_window_days,
    validate_mail_summary,
)


SYNTHETIC_MAILBOX_CULINARY = [
    {
        "id": "cook-1",
        "thread_id": "thr-cook-oven",
        "from_name": "Clara Pastry",
        "from_addr": "clara@flourmill.example",
        "subject": "Sourdough oven calibration schedule",
        "snippet": "Can you confirm Tuesday 07:00 works for the technician?",
        "body_text": "Hi chef, can you confirm Tuesday 07:00 works for the deck oven technician?",
        "label": "email",
        "needs_reply": 1,
        "age_hours": 5,
    },
    {
        "id": "cook-1b",
        "thread_id": "thr-cook-oven",
        "from_name": "Oven Tech",
        "from_addr": "tech@bakefix.example",
        "subject": "Re: Sourdough oven calibration schedule",
        "snippet": "Bringing replacement thermostat probe",
        "body_text": "I will also inspect the steam valve on Tuesday morning.",
        "label": "email",
        "age_hours": 3,
    },
    {
        "id": "cook-info-fail",
        "thread_id": "thr-cook-deliv",
        "from_name": "ColdChain Freight",
        "from_addr": "noreply@coldchain.example",
        "subject": "Delivery failed: Cultured butter pallet",
        "snippet": "Unable to deliver at loading dock B",
        "body_text": "Delivery failed at loading dock B; reschedule before Friday noon.",
        "label": "information",
        "age_hours": 4,
    },
    {
        "id": "cook-info-noise",
        "thread_id": "thr-cook-ok",
        "from_name": "ColdChain Freight",
        "from_addr": "noreply@coldchain.example",
        "subject": "Shipment departed warehouse",
        "snippet": "Standard transit tracking update",
        "body_text": "Your pallet left the depot and is on schedule.",
        "label": "information",
        "age_hours": 6,
    },
    {
        "id": "cook-promo-1",
        "thread_id": "thr-cook-promo",
        "from_name": "KnifeOutlet",
        "from_addr": "deals@knifeoutlet.example",
        "subject": "Flash 40% off chef knives today!",
        "snippet": "Use code BLADE40",
        "body_text": "Big discounts on paring knives this weekend.",
        "label": "promotion",
        "age_hours": 2,
    },
    {
        "id": "cook-bulk-1",
        "thread_id": "thr-cook-bulk",
        "from_name": "Hospitality Digest",
        "from_addr": "digest@hospdigest.example",
        "subject": "Weekly culinary newsletter issue #88",
        "snippet": "Ten plating trends for spring menus",
        "body_text": "Read all ten trends on our blog.",
        "label": "email",
        "list_unsubscribe": "<mailto:unsub@hospdigest.example>",
        "age_hours": 2,
    },
    {
        "id": "cook-prec-bulk",
        "thread_id": "thr-cook-prec",
        "from_name": "Supply Catalog",
        "from_addr": "catalog@aprons.example",
        "subject": "Spring apron catalog",
        "snippet": "Browse new linen colors",
        "body_text": "Check out our spring catalog.",
        "label": "email",
        "list_unsubscribe": "Precedence: bulk",
        "age_hours": 3,
    },
    {
        "id": "cook-old-1",
        "thread_id": "thr-cook-old",
        "from_name": "Old Flour Vendor",
        "from_addr": "sales@grain.example",
        "subject": "Rye quote from last month",
        "snippet": "Price list valid until last month",
        "body_text": "Please find our historical price sheet.",
        "label": "email",
        "needs_reply": 1,
        "age_hours": 24 * 12,
    },
]

SYNTHETIC_MAILBOX_LEGAL = [
    {
        "id": "law-1",
        "thread_id": "thr-law-filing",
        "from_name": "Clerk Office",
        "from_addr": "clerk@court.example",
        "subject": "Filing deadline: Form I-140 RFE response due Friday",
        "snippet": "Respond by 17:00 EST",
        "body_text": "Response brief for petitioner case #9942 is due by Friday.",
        "label": "email",
        "due_date": "2026-12-11",
        "age_hours": 8,
    },
    {
        "id": "law-pay-fail",
        "thread_id": "thr-law-pay",
        "from_name": "LegalDatabase",
        "from_addr": "no-reply@legaldb.example",
        "subject": "Payment failed for firm seat renewal",
        "snippet": "Card declined on invoice #7721",
        "body_text": "Your automatic renewal payment failed. Update billing method to keep access.",
        "label": "information",
        "age_hours": 6,
    },
    {
        "id": "law-info-login",
        "thread_id": "thr-law-sec",
        "from_name": "LegalDatabase",
        "from_addr": "no-reply@legaldb.example",
        "subject": "Monthly usage statement ready",
        "snippet": "View your PDF usage summary",
        "body_text": "Your routine monthly usage summary is archived.",
        "label": "information",
        "age_hours": 7,
    },
    {
        "id": "law-promo-cle",
        "thread_id": "thr-law-cle",
        "from_name": "Bar Seminar Co",
        "from_addr": "events@barseminar.example",
        "subject": "Save $200 on CLE Ethics Webinar",
        "snippet": "Early bird pricing ends tonight",
        "body_text": "Sign up now for discounted credits.",
        "label": "promotion",
        "age_hours": 1,
    },
]

SYNTHETIC_MAILBOX_MUSIC = [
    {
        "id": "mus-approve",
        "thread_id": "thr-mus-mix",
        "from_name": "Studio Mastering",
        "from_addr": "engineer@vinylcut.example",
        "subject": "Approval needed for side B test pressing",
        "snippet": "Waiting for your approval before lathe cut",
        "body_text": "Please approve the test pressing reference before Thursday lathe slot.",
        "label": "email",
        "needs_reply": 1,
        "age_hours": 5,
    },
    {
        "id": "mus-bulk-gear",
        "thread_id": "thr-mus-gear",
        "from_name": "SynthWorld",
        "from_addr": "news@synthworld.example",
        "subject": "Analog synth roundup + 15% off cables",
        "snippet": "Subscribe to weekly synth gear",
        "body_text": "Weekend flash sale on patch cables.",
        "label": "email",
        "list_unsubscribe": "https://synthworld.example/unsub",
        "age_hours": 3,
    },
    {
        "id": "mus-routine",
        "thread_id": "thr-mus-royalty",
        "from_name": "Streaming Distro",
        "from_addr": "notifications@distro.example",
        "subject": "Track catalog heartbeat confirmed",
        "snippet": "No action needed",
        "body_text": "Your scheduled metadata heartbeat succeeded cleanly.",
        "label": "information",
        "age_hours": 4,
    },
]


class TestMailSummaryM4(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="satz_test_msum_"))
        self.store_path = self.temp_dir / "planck_store.sqlite"
        self.rt = SatzSidecarRuntime(sgs_root=SGS_ROOT, store_path=self.store_path)
        self.rt.mail.pipeline.stop_worker()
        self.rt.stop_news_sync_worker()
        self.rt.passwords.create_profile("Mail Summary Tester", "135790")
        self.rt._refresh_active_profile_brain()
        self.rt.mail.rebind_profile()

    def tearDown(self) -> None:
        try:
            self.rt.close()
        except Exception:
            pass
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _seed_docs(self, docs: list[dict], account_email: str = "owner@studio.invalid") -> None:
        now = time.time()
        with self.rt.mail.db_lock:
            conn = self.rt.mail._ensure_connection()
            conn.executescript(
                """
                DELETE FROM attachments;
                DELETE FROM mail_embeddings;
                DELETE FROM messages_fts;
                DELETE FROM message_translations;
                DELETE FROM parts;
                DELETE FROM labels;
                DELETE FROM actions;
                DELETE FROM messages;
                DELETE FROM accounts;
                """
            )
            conn.execute(
                """
                INSERT INTO accounts (
                    id, email, label, protocol, in_host, in_port, in_security,
                    smtp_host, smtp_port, smtp_security, vault_prefix, sync_days
                ) VALUES ('a1', ?, 'Work', 'imap', 'imap.invalid', 993, 'ssl', 'smtp.invalid', 587, 'starttls', 'V1', 30)
                """,
                (account_email,),
            )
            for idx, d in enumerate(docs, start=1):
                mid = str(d["id"])
                ts_val = now - float(d.get("age_hours", idx)) * 3600.0
                conn.execute(
                    """
                    INSERT INTO messages (
                        id, account_id, folder, uid, thread_id, from_name, from_addr,
                        subject, snippet, body_text, date, list_unsubscribe,
                        list_unsubscribe_post, seen, hidden
                    ) VALUES (?, 'a1', 'INBOX', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0)
                    """,
                    (
                        mid,
                        idx,
                        str(d.get("thread_id") or f"thr-{idx}"),
                        str(d.get("from_name") or ""),
                        str(d.get("from_addr") or f"u{idx}@example.invalid"),
                        str(d.get("subject") or ""),
                        str(d.get("snippet") or ""),
                        str(d.get("body_text") or ""),
                        ts_val,
                        str(d.get("list_unsubscribe") or ""),
                        str(d.get("list_unsubscribe_post") or ""),
                    ),
                )
                conn.execute(
                    "INSERT INTO parts (message_id, kind, text) VALUES (?, 'new', ?)",
                    (mid, str(d.get("body_text") or d.get("snippet") or "")),
                )
                conn.execute(
                    "INSERT INTO labels (message_id, label, confidence, source) VALUES (?, ?, 0.95, 'rule')",
                    (mid, str(d.get("label") or "email")),
                )
                if d.get("needs_reply") or d.get("due_date") or d.get("ask"):
                    conn.execute(
                        "INSERT INTO actions (message_id, needs_reply, due_date, ask) VALUES (?, ?, ?, ?)",
                        (
                            mid,
                            int(bool(d.get("needs_reply"))),
                            d.get("due_date"),
                            str(d.get("ask") or ""),
                        ),
                    )
            conn.commit()

    def test_window_parsing_and_intent_detection(self) -> None:
        self.assertEqual(parse_summary_window_days("Summarize my inbox"), 7)
        self.assertEqual(parse_summary_window_days("Summarize emails from the last 14 days"), 14)
        self.assertEqual(parse_summary_window_days("What happened in the past 2 weeks?"), 14)
        self.assertEqual(parse_summary_window_days("Catch me up on this month's emails"), 30)
        self.assertEqual(parse_summary_window_days("What needs attention today?"), 1)

        self.assertTrue(is_mail_summary_query("Summarize my inbox", False))
        self.assertTrue(is_mail_summary_query("What do I need to deal with?", True))
        self.assertFalse(is_mail_summary_query("Summarize this email", False))
        self.assertFalse(is_mail_summary_query("Did I hear back from Clara about the oven?", False))

    def test_three_synthetic_mailboxes_filtering_grouping_and_window(self) -> None:
        # 1. Culinary mailbox
        self._seed_docs(SYNTHETIC_MAILBOX_CULINARY, "chef@bakery.invalid")
        res_cook = build_mail_summary(self.rt.mail, query="What do I need to deal with?")
        shape_c = res_cook["result_shape"]
        cand_ids_c = {m["message_id"] for m in shape_c["messages"]}
        hidden_ids_c = {p["message_id"] for p in shape_c["hidden_promotions"]}
        dropped_ids_c = {d["message_id"] for d in res_cook["dropped_items"]}

        # Human thread + automated notice with action cue are kept; old (>7d) excluded
        self.assertIn("cook-1", cand_ids_c)
        self.assertIn("cook-1b", cand_ids_c)
        self.assertIn("cook-info-fail", cand_ids_c)
        self.assertNotIn("cook-old-1", cand_ids_c)
        # Routine automated notice without action cue dropped
        self.assertIn("cook-info-noise", dropped_ids_c)
        self.assertNotIn("cook-info-noise", cand_ids_c)
        # Promotions and bulk senders excluded from candidates and put into hidden_promotions
        self.assertEqual(hidden_ids_c, {"cook-promo-1", "cook-bulk-1", "cook-prec-bulk"})
        self.assertFalse(cand_ids_c & hidden_ids_c)
        # Window thread grouping avoids duplicate topics for thr-cook-oven (cook-1 & cook-1b)
        self.assertEqual(shape_c["counts"]["threads"], 2)
        self.assertEqual(len(shape_c["topics"]), 2)

        # Override window to 14 days brings cook-old-1 into candidates
        res_cook_14 = build_mail_summary(self.rt.mail, query="Summarize emails from the last 14 days")
        self.assertEqual(res_cook_14["result_shape"]["window_days"], 14)
        self.assertIn("cook-old-1", {m["message_id"] for m in res_cook_14["result_shape"]["messages"]})

        # 2. Legal mailbox
        self._seed_docs(SYNTHETIC_MAILBOX_LEGAL, "counsel@lawfirm.invalid")
        res_law = build_mail_summary(self.rt.mail, query="What needs action?")
        shape_l = res_law["result_shape"]
        cand_ids_l = {m["message_id"] for m in shape_l["messages"]}
        self.assertEqual(cand_ids_l, {"law-1", "law-pay-fail"})
        self.assertEqual({p["message_id"] for p in shape_l["hidden_promotions"]}, {"law-promo-cle"})
        self.assertIn("law-info-login", {d["message_id"] for d in res_law["dropped_items"]})

        # 3. Indie music mailbox
        self._seed_docs(SYNTHETIC_MAILBOX_MUSIC, "label@indiepress.invalid")
        res_mus = build_mail_summary(self.rt.mail, query="Inbox summary")
        shape_m = res_mus["result_shape"]
        cand_ids_m = {m["message_id"] for m in shape_m["messages"]}
        self.assertEqual(cand_ids_m, {"mus-approve"})
        self.assertEqual({p["message_id"] for p in shape_m["hidden_promotions"]}, {"mus-bulk-gear"})
        self.assertIn("mus-routine", {d["message_id"] for d in res_mus["dropped_items"]})

    def test_grounding_validator_drops_uncited_invalid_and_promo_citations(self) -> None:
        raw_topics = [
            {
                "title": "Oven service and bogus claim",
                "cue": "Deadline",
                "sentences": [
                    {"text": "Technician needs confirmation for Tuesday.", "message_ids": ["cook-1"]},
                    {"text": "You won a free toaster!", "message_ids": ["cook-promo-1"]},
                    {"text": "Hallucinated sentence with missing ID.", "message_ids": ["does-not-exist"]},
                    {"text": "Uncited claim without ids.", "message_ids": []},
                ],
                "message_ids": ["cook-1", "cook-promo-1"],
            },
            {
                "title": "Topic whose every sentence fails grounding",
                "cue": "Info",
                "sentences": [
                    {"text": "Promotional teaser only.", "message_ids": ["cook-promo-1"]},
                    {"text": "Another ungrounded claim.", "message_ids": []},
                ],
                "message_ids": ["cook-promo-1"],
            },
        ]
        validated = validate_mail_summary(
            raw_topics,
            valid_candidate_ids={"cook-1", "cook-info-fail"},
            excluded_ids={"cook-promo-1", "cook-bulk-1"},
        )
        self.assertEqual(len(validated), 1)
        self.assertEqual(len(validated[0]["sentences"]), 1)
        self.assertEqual(validated[0]["sentences"][0]["text"], "Technician needs confirmation for Tuesday.")
        self.assertEqual(validated[0]["message_ids"], ["cook-1"])

    def test_bounded_body_prompt_adds_bodies_only_for_top_10_and_uses_mail_model(self) -> None:
        many_docs = [
            {
                "id": f"m-item-{i}",
                "thread_id": f"thr-{i}",
                "from_name": f"Sender {i}",
                "from_addr": f"s{i}@vendor.invalid",
                "subject": f"Action item #{i}",
                "snippet": f"Snippet {i}",
                "body_text": f"Full body token BODY_MARKER_{i}",
                "label": "email",
                "needs_reply": 1 if i <= 5 else 0,
                "age_hours": i,
            }
            for i in range(1, 16)
        ]
        self._seed_docs(many_docs)
        captured_calls: list[tuple[str, str]] = []

        def fake_complete(model_id: str, system_prompt: str, user_prompt: str, **_kwargs):
            captured_calls.append((model_id, user_prompt))
            return json.dumps(
                {
                    "topics": [
                        {
                            "title": "Pending vendor replies",
                            "cue": "Needs reply",
                            "sentences": [
                                {"text": "Five threads need a direct reply.", "message_ids": ["m-item-1", "m-item-2"]}
                            ],
                        }
                    ]
                }
            )

        with mock.patch.object(self.rt, "_complete_role_prompt", side_effect=fake_complete):
            res = build_mail_summary(
                self.rt.mail,
                query="Summarize my inbox",
                runtime=self.rt,
                model_id="gemma-4-e4b",
            )
        self.assertEqual(len(captured_calls), 1)
        self.assertEqual(captured_calls[0][0], "gemma-4-e4b")
        # Extract JSON array passed into user_prompt and check at most 10 entries have "body"
        prompt_str = captured_calls[0][1]
        arr_start = prompt_str.find("[")
        sent_items = json.loads(prompt_str[arr_start:])
        with_body = [it for it in sent_items if "body" in it]
        self.assertLessEqual(len(with_body), 10)
        self.assertEqual(len(with_body), 10)
        self.assertEqual(len(res["result_shape"]["topics"]), 1)

    def test_empty_case_when_only_promotions_and_routine_notices_exist(self) -> None:
        only_noise = [d for d in SYNTHETIC_MAILBOX_CULINARY if d["id"] in ("cook-info-noise", "cook-promo-1", "cook-bulk-1")]
        self._seed_docs(only_noise)
        res = build_mail_summary(self.rt.mail, query="What do I need to deal with?")
        shape = res["result_shape"]
        self.assertEqual(shape["empty_reason"], "no_actionable_mail")
        self.assertEqual(shape["topics"], [])
        self.assertEqual(shape["counts"]["hidden_promotions"], 2)

        evs = list(
            self.rt.stream_chat(
                messages=[{"role": "user", "content": "What do I need to deal with?"}],
                sources=[],
                web_enabled=False,
                mail_enabled=True,
                model_id="hertz (reader)",
                conversation_id="conv-mail-empty-sum",
                origin="mail",
            )
        )
        done_ev = [e for e in evs if e.get("done")][-1]
        self.assertEqual(done_ev["result_shape"]["kind"], "mail_summary")
        self.assertEqual(done_ev["result_shape"]["empty_reason"], "no_actionable_mail")
        self.assertIsNone(done_ev.get("cited_sources"))
        ans = "".join(e.get("delta") or "" for e in evs)
        self.assertIn("Nothing needs action in the last 7 days.", ans)

    def test_stream_chat_routing_triage_summary_vs_specific_search(self) -> None:
        self._seed_docs(SYNTHETIC_MAILBOX_CULINARY, "chef@bakery.invalid")
        with mock.patch.object(self.rt, "enrich_url_previews", side_effect=AssertionError("No web/OG hydration for mail!")):
            # 1. Triage / summary query emits mail_summary and zero page_previews
            sum_evs = list(
                self.rt.stream_chat(
                    messages=[{"role": "user", "content": "Summarize my inbox from the last 7 days"}],
                    sources=[{"id": "t-open", "url": "https://example.org/ignored-tab", "title": "Random Tab"}],
                    web_enabled=False,
                    mail_enabled=True,
                    model_id="planck (reader)",
                    conversation_id="conv-mail-sum-1",
                    origin="mail",
                )
            )
            sum_done = [e for e in sum_evs if e.get("done")][-1]
            self.assertEqual(sum_done["result_shape"]["kind"], "mail_summary")
            self.assertNotIn("cited_sources", sum_done)
            self.assertNotIn("findings", sum_done)
            sum_ans = "".join(e.get("delta") or "" for e in sum_evs)
            self.assertIn("**Inbox summary", sum_ans)
            self.assertIn("\n- **", sum_ans)
            self.assertRegex(sum_ans, r"\[\d+\]")
            self.assertNotIn("\u2014", sum_ans)
            self.assertNotIn("\u2013", sum_ans)
            promo_ids = {p["message_id"] for p in sum_done["result_shape"]["hidden_promotions"]}
            for sid in sum_done["source_ids"]:
                self.assertNotIn(sid.replace("mail:", ""), promo_ids)

            # 2. Specific topic query emits mail_messages (not mail_summary)
            search_evs = list(
                self.rt.stream_chat(
                    messages=[{"role": "user", "content": "oven calibration schedule Clara"}],
                    sources=[],
                    web_enabled=False,
                    mail_enabled=True,
                    model_id="planck (reader)",
                    conversation_id="conv-mail-search-1",
                    origin="mail",
                )
            )
            search_done = [e for e in search_evs if e.get("done")][-1]
            self.assertEqual(search_done["result_shape"]["kind"], "mail_messages")
            self.assertFalse(search_done["result_shape"]["no_match"])
            self.assertNotIn("cited_sources", search_done)

    def test_m6_mail_notifications_filtering_grouping_and_profile_gating(self) -> None:
        from satz_mail_pipeline import SatzMailPipeline

        # 1. Filters strictly to `email` and `ping` in non-sent folders; excludes promotions/information/sent
        sample_records = [
            {
                "message_id": "m1",
                "label": "email",
                "folder": "INBOX",
                "from_name": "Alice",
                "from_addr": "alice@example.org",
                "subject": "Contract review",
            },
            {
                "message_id": "m2",
                "label": "promotion",
                "folder": "INBOX",
                "from_name": "Shop",
                "from_addr": "deals@shop.example",
                "subject": "50% off sale!",
            },
            {
                "message_id": "m3",
                "label": "information",
                "folder": "INBOX",
                "from_name": "Airline",
                "from_addr": "updates@air.example",
                "subject": "Receipt #992",
            },
            {
                "message_id": "m4",
                "label": "ping",
                "folder": "INBOX",
                "from_name": "Google Calendar",
                "from_addr": "calendar@google.com",
                "subject": "Standup in 10m",
            },
            {
                "message_id": "m5",
                "label": "email",
                "folder": "Sent",
                "from_name": "Me",
                "from_addr": "me@example.org",
                "subject": "Re: Hello",
            },
        ]
        single_pair = SatzMailPipeline.build_mail_notification_payloads(
            sample_records,
            profile_id="prof-1",
            batch_id="b1",
        )
        self.assertEqual(len(single_pair), 2)
        self.assertEqual(single_pair[0]["tab_id"], "lane:inbox")
        self.assertEqual(single_pair[0]["profile_id"], "prof-1")
        self.assertEqual(single_pair[0]["body"], "Contract review")
        self.assertEqual(single_pair[1]["tab_id"], "lane:pings")

        # 2. Batches > 2 eligible (`email`/`ping`) items group into one summary alert
        many = [
            {
                "message_id": f"bulk_{i}",
                "label": "email" if i < 2 else "ping",
                "folder": "INBOX",
                "from_name": f"Sender {i}",
                "from_addr": f"s{i}@example.org",
                "subject": f"Subject {i}",
            }
            for i in range(4)
        ] + [
            {
                "message_id": "promo_skip",
                "label": "promotion",
                "folder": "INBOX",
                "from_name": "Ad",
                "from_addr": "ad@example.org",
                "subject": "Ignored",
            }
        ]
        grouped = SatzMailPipeline.build_mail_notification_payloads(
            many,
            profile_id="prof-1",
            batch_id="b2",
        )
        self.assertEqual(len(grouped), 1)
        self.assertEqual(grouped[0]["title"], "4 new emails")
        self.assertEqual(grouped[0]["profile_id"], "prof-1")

        # 3. Profile gating blocks emission when profile locked or mismatched
        bridge_posts: list[tuple[str, dict | None]] = []

        def hook(method: str, path: str, payload: dict | None = None):
            bridge_posts.append((path, payload))
            return {"ok": True}

        self.rt.webview_bridge_hook = hook
        try:
            active_pid = self.rt.passwords.active_profile_id
            emitted_ok = self.rt.mail.pipeline.emit_mail_notifications(
                sample_records[:1],
                profile_id=active_pid,
                batch_id="b3",
            )
            self.assertEqual(len(emitted_ok), 1)
            self.assertEqual(len(bridge_posts), 1)
            self.assertEqual(bridge_posts[0][0], "/notifications/ingest_internal")

            # Wrong profile ID is dropped
            emitted_wrong = self.rt.mail.pipeline.emit_mail_notifications(
                sample_records[:1],
                profile_id="wrong-profile",
                batch_id="b4",
            )
            self.assertEqual(emitted_wrong, [])
            self.assertEqual(len(bridge_posts), 1)

            # Locked profile is dropped
            self.rt.passwords.lock_profile()
            emitted_locked = self.rt.mail.pipeline.emit_mail_notifications(
                sample_records[:1],
                profile_id=active_pid,
                batch_id="b5",
            )
            self.assertEqual(emitted_locked, [])
            self.assertEqual(len(bridge_posts), 1)
        finally:
            if hasattr(self.rt, "webview_bridge_hook"):
                delattr(self.rt, "webview_bridge_hook")


class TestEmailSanitizerAndPipelineBudget(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="satz_test_msan_"))
        self.store_path = self.temp_dir / "planck_store.sqlite"
        self.rt = SatzSidecarRuntime(sgs_root=SGS_ROOT, store_path=self.store_path)
        self.rt.mail.pipeline.stop_worker()
        self.rt.stop_news_sync_worker()
        self.rt.passwords.create_profile("Sanitizer Tester", "246810")
        self.rt._refresh_active_profile_brain()
        self.rt.mail.rebind_profile()

    def tearDown(self) -> None:
        try:
            self.rt.close()
        except Exception:
            pass
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_nh3_strips_active_tags_events_css_urls_and_unsafe_schemes(self) -> None:
        from satz_mail import sanitize_email_html

        dirty = (
            "<div style='position:fixed;background:url(https://trk.example/x.png);color:#000000;padding:8px'>"
            "<script>alert(1)</script>"
            "<svg onload='alert(2)'><circle/></svg>"
            "<math><mtext><img src=x onerror=alert(3)></mtext></math>"
            "<iframe src='https://frame.example'></iframe>"
            "<form action='https://post.example'><input name='tok'></form>"
            "<base href='https://evil.example/'><meta http-equiv='refresh' content='0'>"
            "<p onclick='alert(4)'>Readable <a href='javascript:alert(5)'>bad1</a> "
            "<a href='java\nscript:alert(6)'>bad2</a> "
            "<a href='data:text/html,hi'>bad3</a> "
            "<a href='https://safe.example.org/doc'>good</a></p>"
            "<img src='cid:logo-1' alt='cid'>"
            "<img src='data:image/svg+xml;base64,PHN2Zz4=' alt='svgimg'>"
            "<img src='data:image/png;base64,iVBORw0KGgo=' alt='pngimg'>"
            "<font color='#000000'>Dark font text</font>"
            "</div>"
        )
        out = sanitize_email_html(dirty, allow_remote_images=False)
        low = out.lower()
        for banned in (
            "<script",
            "<svg",
            "<math",
            "<iframe",
            "<form",
            "<input",
            "<base",
            "<meta",
            "onload=",
            "onerror=",
            "onclick=",
            "javascript:",
            "data:text/html",
            "data:image/svg+xml",
            "position:",
            "background:url",
            "trk.example",
        ):
            self.assertNotIn(banned, low)
        self.assertIn("readable", low)
        self.assertIn('href="https://safe.example.org/doc"', out)
        self.assertIn('src="cid:logo-1"', out)
        self.assertIn("data:image/png;base64,iVBORw0KGgo=", out)
        self.assertIn("#e8e8e8", out)

    def test_remote_image_policy_and_translated_html_sanitized(self) -> None:
        from satz_mail import _EMAIL_REMOTE_PLACEHOLDER_SRC, sanitize_email_html

        raw = "<p>Hi<img src='https://cdn.example.org/pic.png'><img src='http://cleartext.example.org/a.png'></p>"
        blocked = sanitize_email_html(raw, allow_remote_images=False)
        self.assertNotIn("https://cdn.example.org/pic.png", blocked)
        self.assertNotIn("http://cleartext.example.org/a.png", blocked)
        self.assertIn(_EMAIL_REMOTE_PLACEHOLDER_SRC, blocked)

        allowed = sanitize_email_html(raw, allow_remote_images=True)
        self.assertIn("https://cdn.example.org/pic.png", allowed)
        self.assertNotIn("http://cleartext.example.org/a.png", allowed)

        # Stored translated HTML also passes through nh3 sanitization
        with self.rt.mail.db_lock:
            conn = self.rt.mail._ensure_connection()
            conn.execute(
                """
                INSERT INTO accounts (
                    id, email, label, protocol, in_host, in_port, in_security,
                    smtp_host, smtp_port, smtp_security, vault_prefix, sync_days
                ) VALUES ('a1', 'me@example.org', 'Work', 'imap', 'imap.invalid', 993, 'ssl', 'smtp.invalid', 587, 'starttls', 'V1', 30)
                """
            )
            conn.execute(
                """
                INSERT INTO messages (
                    id, account_id, folder, uid, thread_id, from_name, from_addr,
                    subject, snippet, body_text, has_html, date, seen, hidden
                ) VALUES ('msg-tr-san', 'a1', 'INBOX', 1, 't1', 'Sender', 'sender@example.org',
                          'Hallo', 'Hallo', 'Hallo Welt', 0, ?, 0, 0)
                """,
                (time.time(),),
            )
            target_lang = self.rt.mail._primary_translation_target()
            conn.execute(
                """
                INSERT INTO message_translations (message_id, target_lang, source_lang, html_tr, new_text_tr, created_at)
                VALUES ('msg-tr-san', ?, 'de', '<p onclick=alert(1)>Hello</p><script>bad()</script>', 'Hello', ?)
                """,
                (target_lang, time.time()),
            )
            conn.commit()
        res = self.rt.mail.get_sanitized_message_html("msg-tr-san")
        self.assertTrue(res["ok"])
        self.assertIn("hello", res["translated_html"].lower())
        self.assertNotIn("<script", res["translated_html"].lower())
        self.assertNotIn("onclick=", res["translated_html"].lower())

    def test_strip_html_tags_parser_and_64kb_regex_caps(self) -> None:
        from satz_mail import MAX_MAIL_REGEX_CHARS as MAIL_CAP, strip_html_tags
        from satz_mail_pipeline import (
            MAX_MAIL_REGEX_CHARS as PIPE_CAP,
            detect_email_action_heuristic,
            extract_html_quote_blocks,
            extract_information_fields,
            extract_promotion_fields,
            split_email_parts,
        )

        self.assertEqual(MAIL_CAP, 65536)
        self.assertEqual(PIPE_CAP, 65536)

        stripped = strip_html_tags(
            "<head><title>HiddenTitle</title><style>.x{color:red}</style></head>"
            "<p>Total &lt; 100 and a < 50</p><script>ignoredFn()</script><p>Line two</p>"
        )
        self.assertIn("Total < 100 and a < 50", stripped)
        self.assertIn("Line two", stripped)
        self.assertNotIn("HiddenTitle", stripped)
        self.assertNotIn("ignoredFn", stripped)

        padding = "A" * (PIPE_CAP + 4096)
        t0 = time.monotonic()
        _, q_txt = extract_html_quote_blocks(f"<p>lead</p>{padding}<div class='gmail_quote'>after_cap</div>")
        self.assertEqual(q_txt, "")
        split_res = split_email_parts(f"Hi Alice,\n\nStatus update.\n{padding}\nOn Mon wrote:\n> tail")
        self.assertIn("Status update.", split_res["new"])
        info_ext = extract_information_fields("Receipt", "Shop", "shop@example.org", f"{padding}\nOrder #Z999888")
        self.assertNotIn("order_number", info_ext)
        promo_ext = extract_promotion_fields("News", "Brand", "news@example.org", f"{padding}\nPromo code: TAIL999")
        self.assertNotIn("voucher_code", promo_ext)
        act_res = detect_email_action_heuristic("Update", f"{padding}\nCould you confirm 2027-05-01?")
        self.assertFalse(act_res["needs_reply"])
        self.assertLess(time.monotonic() - t0, 1.0)

    def test_pipeline_per_message_budget_isolates_slow_message(self) -> None:
        now = time.time()
        with self.rt.mail.db_lock:
            conn = self.rt.mail._ensure_connection()
            conn.execute(
                """
                INSERT INTO accounts (
                    id, email, label, protocol, in_host, in_port, in_security,
                    smtp_host, smtp_port, smtp_security, vault_prefix, sync_days
                ) VALUES ('a1', 'me@example.org', 'Work', 'imap', 'imap.invalid', 993, 'ssl', 'smtp.invalid', 587, 'starttls', 'V1', 30)
                """
            )
            for uid, mid, subj, body in (
                (1, "msg-slow-1", "Slow one", "First message body"),
                (2, "msg-fast-2", "Fast two", "Second normal email message?"),
            ):
                conn.execute(
                    """
                    INSERT INTO messages (
                        id, account_id, folder, uid, thread_id, from_name, from_addr,
                        subject, snippet, body_text, date, seen, hidden
                    ) VALUES (?, 'a1', 'INBOX', ?, ?, 'Sender', 'sender@example.org',
                              ?, ?, ?, ?, 0, 0)
                    """,
                    (mid, uid, f"thr-{uid}", subj, body, body, now),
                )
            conn.commit()

        pipe = self.rt.mail.pipeline
        orig_classify = pipe.classify_message
        pipe._per_message_budget_sec = 0.05

        def slow_first_classify(**kwargs):
            if "Slow one" in str(kwargs.get("subject") or ""):
                time.sleep(0.10)
                pipe._per_message_budget_sec = 5.0
            return orig_classify(**kwargs)

        with mock.patch.object(pipe, "classify_message", side_effect=slow_first_classify):
            pipe.enqueue_messages(["msg-slow-1", "msg-fast-2"])
            pipe.process_all_queued_sync()

        with self.rt.mail.db_lock:
            conn = self.rt.mail._ensure_connection()
            r1 = conn.execute("SELECT label, source FROM labels WHERE message_id = 'msg-slow-1'").fetchone()
            r2 = conn.execute("SELECT label, source FROM labels WHERE message_id = 'msg-fast-2'").fetchone()
        self.assertIsNotNone(r1)
        self.assertEqual(r1["label"], "email")
        self.assertEqual(r1["source"], "budget_fallback")
        self.assertIsNotNone(r2)
        self.assertEqual(r2["label"], "email")
        self.assertNotEqual(r2["source"], "budget_fallback")
        self.assertTrue(
            any(
                err.get("scope") == "mail_pipeline_budget" and "msg-slow-1" in str(err.get("message", ""))
                for err in self.rt.get_errors()
            )
        )

    def test_mail_security_allowlist_sent_folder_trust_and_header_sanitization(self) -> None:
        # 1. Fail-closed TLS security allowlist across IMAP, POP3, SMTP, test_account, and add_account
        for bad_sec in ("none", "plain", "insecure", "sslv3"):
            with self.assertRaises(ValueError):
                self.rt.mail._open_imap_client("imap.example.com", 993, bad_sec)
            with self.assertRaises(ValueError):
                self.rt.mail._open_pop3_client("pop.example.com", 995, bad_sec)
            with self.assertRaises(ValueError):
                self.rt.mail._open_smtp_client("smtp.example.com", 587, bad_sec)
            res_test = self.rt.mail.test_account(
                {
                    "email": "user@example.com",
                    "password": "app-password",
                    "in_host": "imap.example.com",
                    "smtp_host": "smtp.example.com",
                    "in_security": bad_sec,
                    "smtp_security": "starttls",
                }
            )
            self.assertFalse(res_test["ok"])
            with self.assertRaises(ValueError):
                self.rt.mail.add_account(
                    {
                        "email": "user@example.com",
                        "password": "app-password",
                        "in_host": "imap.example.com",
                        "smtp_host": "smtp.example.com",
                        "in_security": "ssl",
                        "smtp_security": bad_sec,
                    }
                )

        # 2. Spoofed From: header in INBOX never promotes recipients into active contacts or suppresses [new]
        with self.rt.mail.db_lock:
            conn = self.rt.mail._ensure_connection()
            conn.execute(
                """
                INSERT OR REPLACE INTO accounts (
                    id, email, label, protocol, in_host, in_port, in_security,
                    smtp_host, smtp_port, smtp_security, vault_prefix, sync_days
                ) VALUES ('acct-sec', 'me@example.com', 'Me', 'imap', 'imap.example.com', 993, 'ssl',
                          'smtp.example.com', 587, 'starttls', 'MAIL_SEC', 30)
                """
            )
            conn.commit()

        spoofed_inbox_raw = (
            b"Message-ID: <spoof-1@attacker.example>\r\n"
            b"From: me@example.com\r\n"
            b"To: spoofed-target@example.com\r\n"
            b"Subject: Forged inbound message\r\n"
            b"Date: Tue, 01 Dec 2026 10:00:00 +0000\r\n\r\n"
            b"Hello\r\n"
        )
        self.rt.mail._store_parsed_raw_email("acct-sec", "INBOX", "inbox", 10, "", spoofed_inbox_raw, 1, 0, 0)
        self.assertIsNone(self.rt.mail.contacts.get_contact_by_email("spoofed-target@example.com"))

        prep_spoof = self.rt.mail.prepare_send(
            {
                "account_id": "acct-sec",
                "to": ["spoofed-target@example.com"],
                "subject": "Check new",
                "body": "Test",
            }
        )
        self.assertTrue(prep_spoof["ok"])
        self.assertIn("spoofed-target@example.com", prep_spoof["new_recipients"])

        # Genuine Sent folder record suppresses [new] only for exact email match, not substring superstrings
        real_sent_raw = (
            b"Message-ID: <real-sent-1@example.com>\r\n"
            b"From: me@example.com\r\n"
            b"To: alice@org.example\r\n"
            b"Subject: Real sent\r\n"
            b"Date: Tue, 01 Dec 2026 11:00:00 +0000\r\n\r\n"
            b"Real sent body\r\n"
        )
        self.rt.mail._store_parsed_raw_email("acct-sec", "Sent", "sent", 11, "", real_sent_raw, 1, 0, 0)
        prep_exact = self.rt.mail.prepare_send(
            {
                "account_id": "acct-sec",
                "to": ["alice@org.example"],
                "cc": ["alice@org.example.attacker.test", "notalice@org.example"],
                "subject": "Check substring",
                "body": "Test",
            }
        )
        self.assertTrue(prep_exact["ok"])
        self.assertNotIn("alice@org.example", prep_exact["new_recipients"])
        self.assertIn("alice@org.example.attacker.test", prep_exact["new_recipients"])
        self.assertIn("notalice@org.example", prep_exact["new_recipients"])

        # 3. SMTP header CRLF sanitization & in-try failure handling
        self.rt.passwords.upsert_service_credential("MAIL_SEC", username="me@example.com", password="app-password")
        captured_msgs: list[object] = []

        class _CaptureSMTP:
            def auth(self, *a, **kw):
                return (235, b"OK")

            def login(self, u, p):
                pass

            def send_message(self, msg, from_addr="", to_addrs=None):
                captured_msgs.append(msg)

            def quit(self):
                pass

        self.rt.mail.smtp_factory = lambda _h, _p, _s: _CaptureSMTP()
        prep_hdr = self.rt.mail.prepare_send(
            {
                "account_id": "acct-sec",
                "to": ["alice@org.example"],
                "subject": "Clean\r\nBcc: evil@attacker.test",
                "body": "Body text",
                "in_reply_to": "<msg1@example.com>\r\nBcc: evil@attacker.test",
                "references": "<ref0@example.com>\nX-Injected: yes",
            }
        )
        send_ok = self.rt.mail.confirm_and_queue_send(
            prep_hdr["outbox_id"], prep_hdr["confirm_token"], immediate_for_test=True
        )
        self.assertTrue(send_ok["ok"], send_ok)
        self.assertEqual(len(captured_msgs), 1)
        sent_msg = captured_msgs[0]
        self.assertIsNone(sent_msg["X-Injected"])
        self.assertNotIn("\r", str(sent_msg["In-Reply-To"]))
        self.assertNotIn("\n", str(sent_msg["In-Reply-To"]))
        self.assertNotIn("\r", str(sent_msg["References"]))
        self.assertNotIn("\n", str(sent_msg["References"]))

    def test_m5_workday_like_mime_named_html_inline_cid_links_and_pre_linkify(self) -> None:
        from email.mime.image import MIMEImage
        from email.mime.multipart import MIMEMultipart
        from email.mime.application import MIMEApplication
        from email.mime.text import MIMEText

        with self.rt.mail.db_lock:
            conn = self.rt.mail._ensure_connection()
            conn.execute(
                """
                INSERT OR IGNORE INTO accounts(
                    id, label, email, protocol, in_host, in_port, in_security,
                    smtp_host, smtp_port, smtp_security, vault_prefix, sync_days
                ) VALUES ('acct-wd', 'Work', 'emp@org.example', 'imap', 'imap.org.example', 993, 'ssl', 'smtp.org.example', 587, 'starttls', 'v_wd', 30)
                """
            )
            conn.commit()

        root = MIMEMultipart("related")
        alt = MIMEMultipart("alternative")
        plain = MIMEText(
            "Hello Employee,\n\nPlease Approve Request in the portal.\n\nSupport: https://support.portal.example/help",
            "plain",
            "utf-8",
        )
        # M5 2d: text/html carrying name= and Content-Disposition: inline (Workday pattern) MUST stay body HTML
        html_part = MIMEText(
            '<html><body><img src="cid:wd-logo-1"><p>Please <a href="https://portal.example/approve">Approve Request</a> '
            'or <a href="https://portal.example/history">View Audit Log</a> and '
            '<a href="javascript:alert(1)">Bad Link</a>.</p></body></html>',
            "html",
            "utf-8",
        )
        html_part.add_header("Content-Type", "text/html", charset="utf-8", name="workday-body.html")
        html_part.add_header("Content-Disposition", "inline", filename="workday-body.html")
        alt.attach(plain)
        alt.attach(html_part)
        root.attach(alt)

        # Inline cid: image referenced in HTML must be excluded from user attachments list
        cid_img = MIMEImage(b"\x89PNG\r\n\x1a\n", _subtype="png", name="logo.png")
        cid_img.add_header("Content-ID", "<wd-logo-1>")
        cid_img.add_header("Content-Disposition", "inline", filename="logo.png")
        root.attach(cid_img)

        # Real attachment MUST stay an attachment (including explicit attachment HTML or PDF)
        real_att = MIMEApplication(b"%PDF-1.4\n", _subtype="pdf")
        real_att.add_header("Content-Disposition", "attachment", filename="statement.pdf")
        root.attach(real_att)
        att_html = MIMEText("<p>Archived copy</p>", "html", "utf-8")
        att_html.add_header("Content-Disposition", "attachment", filename="archived-copy.html")
        root.attach(att_html)

        root["Message-ID"] = "<wd-synth-1@portal.example>"
        root["From"] = "Workday Notify <noreply@portal.example>"
        root["To"] = "emp@org.example"
        root["Subject"] = "Task awaiting action"

        mid = self.rt.mail._store_parsed_raw_email(
            account_id="acct-wd",
            folder_name="INBOX",
            role="inbox",
            uid=901,
            pop_uidl="uidl-901",
            raw_bytes=root.as_bytes(),
            seen=0,
            answered=0,
            flagged=0,
        )
        self.assertIsNotNone(mid)

        det = self.rt.mail.get_message_detail(str(mid), fetch_remote=False)
        self.assertTrue(det["ok"])
        msg_d = det["message"]
        self.assertEqual(int(msg_d["has_html"]), 1)

        # Inline named text/html was treated as body (not attachment), cid logo excluded, real PDF + attached html kept
        att_names = [a["filename"] for a in msg_d["attachments"]]
        self.assertIn("statement.pdf", att_names)
        self.assertIn("archived-copy.html", att_names)
        self.assertNotIn("workday-body.html", att_names)
        self.assertNotIn("logo.png", att_names)

        # Extracted safe links preserved on detail
        links = msg_d["links"]
        hrefs = [lk["href"] for lk in links]
        self.assertIn("https://portal.example/approve", hrefs)
        self.assertIn("https://portal.example/history", hrefs)
        self.assertFalse(any("javascript:" in h.lower() for h in hrefs))

        # <pre> branch in get_sanitized_message_html linkifies bare URLs and mailto safely (no stored HTML case)
        plain_msg = MIMEText(
            "Visit https://docs.portal.example/guide?a=1&b=2 or write mailto:help@portal.example for <script>x</script>",
            "plain",
            "utf-8",
        )
        plain_msg["Message-ID"] = "<wd-plain-1@portal.example>"
        plain_msg["From"] = "Ops <ops@portal.example>"
        plain_msg["To"] = "emp@org.example"
        plain_msg["Subject"] = "Plain link test"
        mid_plain = self.rt.mail._store_parsed_raw_email(
            account_id="acct-wd",
            folder_name="INBOX",
            role="inbox",
            uid=902,
            pop_uidl="uidl-902",
            raw_bytes=plain_msg.as_bytes(),
            seen=0,
            answered=0,
            flagged=0,
        )
        self.assertIsNotNone(mid_plain)
        pre_res = self.rt.mail.get_sanitized_message_html(str(mid_plain))
        self.assertTrue(pre_res["ok"])
        self.assertIn('<a href="https://docs.portal.example/guide?a=1&amp;b=2" rel="noopener noreferrer">https://docs.portal.example/guide?a=1&amp;b=2</a>', pre_res["html"])
        self.assertIn('<a href="mailto:help@portal.example" rel="noopener noreferrer">mailto:help@portal.example</a>', pre_res["html"])
        self.assertNotIn("<script>", pre_res["html"])


if __name__ == "__main__":
    unittest.main()
