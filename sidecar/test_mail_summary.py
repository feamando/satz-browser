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


if __name__ == "__main__":
    unittest.main()
