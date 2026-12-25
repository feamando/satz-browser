from __future__ import annotations

import datetime
import email.utils
import json
import os
import re
import shutil
import sys
import tempfile
import time
import unittest
from email.message import EmailMessage
from pathlib import Path

os.environ.setdefault("SATZ_MEMORY_KEYRING", "1")
os.environ.setdefault("SATZ_DISABLE_AUTO_NEWS_SYNC", "1")

SIDECAR_DIR = Path(__file__).resolve().parent
REPO_ROOT = SIDECAR_DIR.parent
SGS_ROOT = REPO_ROOT.parent / "sgs"
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))
if str(SGS_ROOT) not in sys.path:
    sys.path.insert(0, str(SGS_ROOT))

import satz_text_clean as stc
from satz_mail_pipeline import (
    detect_automated_sender,
    detect_email_action_heuristic,
    extract_information_fields,
    extract_promotion_fields,
)
from satz_models import SatzSidecarRuntime

FIXTURES_DIR = REPO_ROOT / "scripts" / "fixtures" / "feed_v2"
HYGIENE_FIXTURE_PATH = FIXTURES_DIR / "hygiene_cases.json"


def _setup_mail_account(rt: SatzSidecarRuntime, acct_id: str = "acct-test", user_email: str = "nikita@example.com") -> None:
    with rt.mail.db_lock:
        mconn = rt.mail._ensure_connection()
        mconn.execute(
            """
            INSERT OR REPLACE INTO accounts (
                id, label, email, protocol, in_host, in_port, in_security,
                smtp_host, smtp_port, smtp_security, vault_prefix, sync_days
            ) VALUES (?, 'Test Mail', ?, 'imap', '127.0.0.1', 1993, 'none', '127.0.0.1', 1587, 'none', 'TEST', 30)
            """,
            (acct_id, user_email),
        )
        mconn.commit()


def _ingest_raw_email(
    rt: SatzSidecarRuntime,
    *,
    acct_id: str = "acct-test",
    folder: str = "INBOX",
    uid: int = 1,
    from_name: str,
    from_addr: str,
    to_addr: str,
    subject: str,
    body_text: str,
    msg_id: str,
    headers: dict[str, str] | None = None,
    thread_id: str | None = None,
    hours_ago: float = 1.0,
    seen: int = 0,
    answered: int = 0,
) -> str:
    msg = EmailMessage()
    msg["Message-ID"] = msg_id
    msg["From"] = f"{from_name} <{from_addr}>"
    msg["To"] = to_addr
    msg["Subject"] = subject
    dt = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=hours_ago)
    msg["Date"] = email.utils.format_datetime(dt)
    for k, v in (headers or {}).items():
        if k.lower() not in ("from", "to", "subject", "message-id", "date"):
            msg[k] = v
    msg.set_content(body_text)
    mid = rt.mail._store_parsed_raw_email(
        account_id=acct_id,
        folder_name=folder,
        role="sent" if folder.upper() == "SENT" else "inbox",
        uid=uid,
        pop_uidl="",
        raw_bytes=msg.as_bytes(),
        seen=seen,
        answered=answered,
        flagged=0,
    )
    assert mid is not None
    if thread_id:
        with rt.mail.db_lock:
            mconn = rt.mail._ensure_connection()
            mconn.execute("UPDATE messages SET thread_id = ? WHERE id = ?", (thread_id, mid))
            mconn.commit()
    rt.mail.pipeline.process_single_message(mid)
    return mid


class HygieneTextCleanTests(unittest.TestCase):
    def test_strip_markers_boilerplate_titles_and_walls(self) -> None:
        fx = json.loads(HYGIENE_FIXTURE_PATH.read_text(encoding="utf-8"))
        yt = fx["youtube_capture"]
        clean_title_yt = stc.clean_title(yt["title"], domain=yt["domain"], url=yt["url"])
        self.assertEqual(clean_title_yt, "YouTube")
        self.assertEqual(stc.clean_title("Feed | LinkedIn", domain="linkedin.com"), "Feed")

        cleaned_yt = stc.clean_capture_for_summary(yt["visible_text"], max_len=260)
        self.assertIn("European Rail Modernization Documentary", cleaned_yt)
        self.assertNotIn("[ITEM", cleaned_yt)
        self.assertNotIn("[MAIN VIEWPORT CONTENT]", cleaned_yt)
        self.assertNotIn("Before you continue", cleaned_yt)
        self.assertNotIn("https://", cleaned_yt)
        self.assertNotIn("ABCDEF0123456789ABCDEF0123456789", cleaned_yt)

        li = fx["linkedin_consent"]
        self.assertTrue(stc.is_wall_or_consent_page(li["title"], li["html"], li["url"]))
        gc = fx["google_consent"]
        self.assertTrue(stc.is_wall_or_consent_page(gc["title"], gc["html"], gc["url"]))

        # Long technical article mentioning login once must not trigger wall false positive
        long_prose = " ".join(["distributed systems engineering notes on authentication flow"] * 25)
        self.assertEqual(stc.is_wall_or_consent_page("Auth Architecture Notes", long_prose, "https://docs.example/auth"), "")

    def test_meaningful_word_diff_threshold(self) -> None:
        base_words = [f"word{i}" for i in range(120)]
        old_text = " ".join(base_words)
        minor_edit = "(784) " + " ".join(base_words[:-3] + ["alpha", "beta", "gamma"])
        res_minor = stc.compute_meaningful_diff(old_text, minor_edit)
        self.assertFalse(res_minor["meaningful"])

        major_words = [f"updated{i}" if i < 50 else base_words[i] for i in range(120)]
        res_major = stc.compute_meaningful_diff(old_text, " ".join(major_words))
        self.assertTrue(res_major["meaningful"])
        self.assertGreaterEqual(int(res_major["changed_words"]), 40)


class HygieneScreenshotRegressionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="satz_feed_hygiene_"))
        self.rt = SatzSidecarRuntime(sgs_root=SGS_ROOT, store_path=self.tmp / "planck_store.sqlite")
        self.rt.mail.pipeline.stop_worker()
        self.rt.passwords.create_profile("HygieneUser", "123456")
        self.rt._refresh_active_profile_brain()
        _setup_mail_account(self.rt)
        self.fx = json.loads(HYGIENE_FIXTURE_PATH.read_text(encoding="utf-8"))

    def tearDown(self) -> None:
        try:
            self.rt.close()
        except Exception:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_01_linkedin_consent_marked_wall_and_never_changed(self) -> None:
        li = self.fx["linkedin_consent"]
        self.rt.sync_bookmarks(
            [{"id": "bm-li", "title": li["title"], "url": li["url"]}],
            wake=False,
        )
        states = [
            {
                "not_modified": False,
                "etag": '"li-v1"',
                "last_modified": "",
                "html": li["html"],
            },
            {
                "not_modified": False,
                "etag": '"li-v2"',
                "last_modified": "",
                "html": li["html"].replace("Accept all", "Accept all cookies 999"),
            },
        ]
        idx = {"i": 0}

        def fake_fetch(_url: str, etag: str | None = None, last_modified: str | None = None):
            st = states[min(idx["i"], len(states) - 1)]
            idx["i"] += 1
            return st

        orig = self.rt._fetch_bookmark_url
        self.rt._fetch_bookmark_url = fake_fetch
        try:
            t0 = 1_770_000_000.0
            self.rt.run_bookmark_index_pass(now=t0)
            self.rt.run_bookmark_index_pass(now=t0 + 3600)
        finally:
            self.rt._fetch_bookmark_url = orig

        bms = self.rt.get_bookmarks_status()
        self.assertEqual(bms[0]["status"], "wall")
        self.assertEqual(bms[0]["changed_at"], 0.0)
        dig = self.rt.get_digest()
        titles = " | ".join(it.get("title", "") for it in dig["items"])
        self.assertNotIn("LinkedIn", titles)

    def test_02_youtube_capture_removes_markers_and_counters(self) -> None:
        yt = self.fx["youtube_capture"]
        self.rt.ingest_page(
            conversation_id="conv-yt",
            source_id="src-yt-1",
            url=yt["url"],
            title=yt["title"],
            visible_text=yt["visible_text"],
            dwell_seconds=45.0,
        )
        self.rt.ingest_queue.join()
        # Chat capture context preserves full DOM markers on satz_sources
        src_row = self.rt.store.db.execute(
            "SELECT text FROM satz_sources WHERE source_id = 'src-yt-1'"
        ).fetchone()
        self.assertIn("[EXTRACTED PAGE ITEMS & IMAGES]", src_row["text"])

        # Passages stored for knowledge/feed must be completely clean
        p_rows = self.rt.store.db.execute(
            "SELECT title, text FROM passages WHERE url = ?",
            (yt["url"],),
        ).fetchall()
        self.assertGreaterEqual(len(p_rows), 1)
        for pr in p_rows:
            self.assertNotIn("[ITEM", pr["text"])
            self.assertNotIn("| link:", pr["text"])
            self.assertNotIn("(783)", pr["title"])
            self.assertNotIn("Before you continue", pr["text"])
            self.assertNotIn("https://", pr["text"])

    def test_03_airbnb_mails_zero_needs_you_and_no_url_ask(self) -> None:
        for i, m in enumerate(self.fx["airbnb_reservations"], start=1):
            _ingest_raw_email(
                self.rt,
                uid=10 + i,
                from_name=m["from_name"],
                from_addr=m["from_addr"],
                to_addr=m["to"],
                subject=m["subject"],
                body_text=m["body_text"],
                msg_id=f"<{m['id']}@example.com>",
                headers=m.get("headers"),
                thread_id=m["thread_id"],
                hours_ago=2.0 + i,
            )

        triage = self.rt.mail.get_triage_set()
        needs_reply = [e for e in triage["emails_needing_attention"] if e.get("needs_reply")]
        self.assertEqual(len(needs_reply), 0, f"Automated Airbnb mail leaked into needs_reply: {needs_reply}")

        dig = self.rt.get_digest()
        reply_items = [it for it in dig["items"] if it.get("kind") == "mail_reply"]
        self.assertEqual(len(reply_items), 0)
        for it in dig["items"]:
            self.assertNotRegex(it.get("summary", ""), r"https?://")
            self.assertNotIn("Action: View reservation", it.get("summary", ""))

    def test_04_wanikani_via_stripe_is_receipt_not_stripe_order(self) -> None:
        wk = self.fx["wanikani_stripe_receipt"]
        ext = extract_information_fields(
            subject=wk["subject"],
            from_name=wk["from_name"],
            from_addr=wk["from_addr"],
            new_text=wk["body_text"],
        )
        self.assertEqual(ext["merchant"][0], "WaniKani")
        self.assertEqual(ext["status"][0], "receipt")

        _ingest_raw_email(
            self.rt,
            uid=30,
            from_name=wk["from_name"],
            from_addr=wk["from_addr"],
            to_addr=wk["to"],
            subject=wk["subject"],
            body_text=wk["body_text"],
            msg_id=f"<{wk['id']}@example.com>",
            hours_ago=1.0,
        )
        triage = self.rt.mail.get_triage_set()
        for o in triage["order_updates"]:
            if "wanikani" in (o.get("subject") or "").lower():
                self.assertEqual(o["merchant"], "WaniKani")
                self.assertEqual(o["status"], "receipt")

        dig = self.rt.get_digest()
        for it in dig["items"]:
            self.assertNotIn("order ordered: Stripe", it.get("title", ""))

    def test_05_warp_newsletter_never_extracts_review_or_expires_soon(self) -> None:
        p_false = extract_promotion_fields(
            subject="Warp Weekly: Terminal workflows",
            from_name="Warp",
            from_addr="newsletter@warp.example",
            new_text="This week in Warp: faster code: REVIEW flows right in your shell.",
        )
        self.assertNotIn("voucher_code", p_false)
        wp = self.fx["warp_newsletter"]
        p_ext = extract_promotion_fields(
            subject=wp["subject"],
            from_name=wp["from_name"],
            from_addr=wp["from_addr"],
            new_text=wp["body_text"],
        )
        self.assertNotIn("voucher_code", p_ext)
        _ingest_raw_email(
            self.rt,
            uid=40,
            from_name=wp["from_name"],
            from_addr=wp["from_addr"],
            to_addr=wp["to"],
            subject=wp["subject"],
            body_text=wp["body_text"],
            msg_id=f"<{wp['id']}@example.com>",
            headers=wp.get("headers"),
            hours_ago=1.5,
        )
        triage = self.rt.mail.get_triage_set()
        self.assertEqual(len(triage["expiring_promos"]), 0)
        dig = self.rt.get_digest()
        for it in dig["items"]:
            self.assertNotIn("code expires", it.get("title", "").lower())
            self.assertNotIn("REVIEW", it.get("summary", ""))

    def test_06_news_clusters_only_and_raw_passage_kinds_absent(self) -> None:
        now = time.time()
        self.rt.news.upsert_article(
            {
                "url": "https://wire.example/alpine-energy-1",
                "domain": "wire.example",
                "title": "European Grid Operators Connect New Alpine Storage Line",
                "snippet": "Three national operators commissioned the 2.4 GW cross-border hydro link.",
                "body_text": "Three national operators commissioned the 2.4 GW cross-border pumped hydro link in the Alps.",
                "published_at": now - 900,
            }
        )
        self.rt.news.upsert_article(
            {
                "url": "https://daily.example/alpine-energy-2",
                "domain": "daily.example",
                "title": "Alpine Storage Line Goes Live Across Borders",
                "snippet": "Operators confirmed the 2.4 GW hydro interconnector is carrying base load.",
                "body_text": "Operators confirmed the 2.4 GW pumped hydro interconnector is carrying base load today.",
                "published_at": now - 600,
            }
        )
        self.rt.news.recluster_and_rank()

        # Also ingest a generic web page capture -> should feed search/profile only, not raw passage/source_capture
        self.rt.ingest_page(
            conversation_id="conv-misc",
            source_id="src-misc",
            url="https://docs.example/sqlite-wal",
            title="SQLite WAL Notes",
            visible_text="WAL checkpoints run cleanly when readers complete promptly across transactions in desktop storage.",
        )
        self.rt.ingest_queue.join()

        dig = self.rt.get_digest()
        kinds = {it.get("kind") for it in dig["items"]}
        self.assertIn("news_story", kinds)
        self.assertTrue(kinds.isdisjoint({"passage", "source_capture", "digest_recent", "digest_adjacent"}))

    def test_07_cross_source_duplicate_merge_and_also_in(self) -> None:
        now = time.time()
        shared_url = "https://tech.example/tauri-release-notes"
        # Bookmark changed AND news cluster share same URL or headline/topic
        self.rt.sync_bookmarks(
            [{"id": "bm-shared", "title": "Tauri 2.9 Release Notes", "url": shared_url}],
            wake=False,
        )
        self.rt.store.db.execute(
            "UPDATE satz_bookmarks SET changed_at = ? WHERE bookmark_id = 'bm-shared'",
            (now - 60,),
        )
        self.rt.store.db.commit()
        self.rt.news.upsert_article(
            {
                "url": shared_url,
                "domain": "tech.example",
                "title": "Tauri 2.9 Release Notes Published",
                "snippet": "Tauri 2.9 adds WebView2 hardening and idle locking primitives.",
                "body_text": "Tauri 2.9 adds WebView2 hardening and idle locking primitives across platforms.",
                "published_at": now - 120,
            }
        )
        self.rt.news.recluster_and_rank()

        dig = self.rt.get_digest()
        matching = [it for it in dig["items"] if "tech.example" in str(it.get("url") or "")]
        self.assertEqual(len(matching), 1)
        self.assertGreaterEqual(len(matching[0].get("merged_from") or []), 1)

        # Also check zero boilerplate/markers/URLs/counters across all items
        for it in dig["items"]:
            self.assertNotRegex(it.get("summary", ""), r"https?://")
            self.assertNotIn("[ITEM", it.get("summary", ""))
            self.assertNotRegex(it.get("title", ""), r"^\(\d+\)\s+")


class HygieneNeedsYouPrecisionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="satz_needs_prec_"))
        self.rt = SatzSidecarRuntime(sgs_root=SGS_ROOT, store_path=self.tmp / "planck_store.sqlite")
        self.rt.mail.pipeline.stop_worker()
        self.rt.passwords.create_profile("PrecisionUser", "123456")
        _setup_mail_account(self.rt, user_email="nikita@example.com")

    def tearDown(self) -> None:
        try:
            self.rt.close()
        except Exception:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_needs_you_precision_at_least_0_95(self) -> None:
        # 2 true human questions + 18 non-actionable automated/answered/receipt/no-expiry mails
        true_positives = {
            "Can you confirm the room allocation by Thursday?",
            "Could you send the updated flight number?",
        }
        cases = [
            # True human asks (must match)
            ("Maya Lin", "maya@partner.example", "nikita@example.com", "Room allocation", "Hi Nikita,\n\nCan you confirm the room allocation by Thursday?\n\nBest,\nMaya", {}, "thr-h1", 0),
            ("Lukas Berg", "lukas@org.example", "nikita@example.com", "Flight check", "Hey Nikita,\n\nCould you send the updated flight number?", {}, "thr-h2", 0),
            # Automated with URL query ?code= and rhetorical ? (must NOT match)
            ("Stay Portal", "automated@stay.example", "nikita@example.com", "Booking", "Confirmed! See https://stay.example/res?code=123\nQuestions about your booking?", {"Auto-Submitted": "auto-generated"}, "thr-a1", 0),
            ("Airbnb", "automated@airbnb.example", "nikita@example.com", "Villa reservation", "Check-in Dec 23. https://airbnb.example/r?a=1\nNeed help?", {"List-Unsubscribe": "<https://airbnb.example/u>"}, "thr-a2", 0),
            ("Cloud Billing", "noreply@stripe.example", "nikita@example.com", "Your receipt", "Amount paid: $12.00\nQuestions? Contact billing.", {}, "thr-a3", 0),
            ("DevDigest", "newsletter@devnews.example", "nikita@example.com", "Weekly?", "Ready for Rust 2027? Read more at https://devnews.example/issue?n=42", {"List-Unsubscribe": "<https://devnews.example/unsub>"}, "thr-a4", 0),
            ("GitHub Alerts", "notifications@github.example", "nikita@example.com", "Review requested?", "User mentioned you https://github.example/org/repo/pull/1?w=1", {}, "thr-a5", 0),
            ("Answered Peer", "clara@team.example", "nikita@example.com", "Re: Lunch", "Does 12:30 work for lunch?", {}, "thr-answered", 1),
            ("CC Only Thread", "bob@team.example", "alice@team.example", "Review doc?", "Can you check section 2?", {}, "thr-cc", 0),
        ]
        for idx, (fn, fa, to_a, subj, body, hdrs, tid, ans) in enumerate(cases, start=1):
            _ingest_raw_email(
                self.rt,
                uid=100 + idx,
                from_name=fn,
                from_addr=fa,
                to_addr=to_a,
                subject=subj,
                body_text=body,
                msg_id=f"<prec-{idx}@example.com>",
                headers=hdrs,
                thread_id=tid,
                hours_ago=1.0,
                answered=ans,
            )

        self.assertTrue(detect_automated_sender("Airbnb", "automated@airbnb.example", "", "auto-generated"))
        self.assertFalse(detect_automated_sender("Maya Lin", "maya@partner.example", "", ""))

        triage = self.rt.mail.get_triage_set()
        flagged = [e for e in triage["emails_needing_attention"] if e.get("needs_reply")]
        correct = sum(1 for e in flagged if str(e.get("ask") or "").strip() in true_positives)
        precision = correct / len(flagged) if flagged else 0.0
        recall = correct / len(true_positives)
        self.assertGreaterEqual(precision, 0.95, f"Needs you precision too low: flagged={flagged}")
        self.assertEqual(recall, 1.0, f"Human ask recall missed: flagged={flagged}")


class SignalCaptureV2Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="satz_m2_")
        self.rt = SatzSidecarRuntime(
            sgs_root=SIDECAR_DIR.parent.parent / "sgs",
            store_path=Path(self.tmp) / "store.sqlite",
            start_background_workers=True,
        )
        self.rt.mail.pipeline.stop_worker()
        self.rt.passwords.create_profile("nikita", "123456")

    def tearDown(self) -> None:
        try:
            self.rt.close()
        except Exception:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_v2_schema_guards_locked_guest_ephemeral_paused_settings(self) -> None:
        from satz_skills import ensure_skills_tables_on_conn

        ensure_skills_tables_on_conn(self.rt.store.db)
        cols = {str(r[1]) for r in self.rt.store.db.execute("PRAGMA table_info(satz_behavior_events)").fetchall()}
        for req_col in ("subject_type", "subject_key", "weight", "provenance", "dwell_ms", "context_json", "sensitive"):
            self.assertIn(req_col, cols)

        # Settings origin, guest, ephemeral, paused, locked must ALL block writes
        self.assertFalse(self.rt.behavior.log_event("typed_search", query="tauri window", origin="settings"))
        self.assertFalse(self.rt.behavior.log_event("typed_search", query="tauri window", origin="news_settings"))
        self.assertFalse(self.rt.behavior.log_event("typed_search", query="tauri window", guest=True))
        self.assertFalse(self.rt.behavior.log_event("typed_search", query="tauri window", ephemeral=True))
        self.rt.guest_session = True
        self.assertFalse(self.rt.behavior.log_event("typed_search", query="tauri window"))
        self.rt.guest_session = False

        self.rt.set_pause_learning(True)
        self.assertFalse(self.rt.behavior.log_event("typed_search", query="tauri window"))
        self.rt.set_pause_learning(False)

        pid = self.rt.passwords.active_profile_id
        self.assertTrue(pid)
        self.rt.passwords.lock_profile("manual")
        self.assertFalse(self.rt.behavior.log_event("typed_search", query="tauri window"))
        self.rt.passwords.unlock_profile(str(pid), "123456")

        # Unlocked normal session succeeds
        self.assertTrue(self.rt.behavior.log_event("typed_search", query="tauri webview bounds", provenance="user_typed"))
        cnt = self.rt.store.db.execute("SELECT COUNT(*) FROM satz_behavior_events").fetchone()[0]
        self.assertEqual(cnt, 1)

    def test_sensitive_domains_and_keyword_tagging(self) -> None:
        from satz_sensitive import is_sensitive_signal

        s_dom, cat_dom = is_sensitive_signal(domain="secure.chase.com", url="https://secure.chase.com/account")
        self.assertTrue(s_dom)
        self.assertEqual(cat_dom, "banking")

        s_kw, cat_kw = is_sensitive_signal(domain="notes.example", query="blood test results diagnosis review")
        self.assertTrue(s_kw)
        self.assertEqual(cat_kw, "health")

        s_clean, _ = is_sensitive_signal(domain="docs.rs", query="rust async channels guide")
        self.assertFalse(s_clean)

        self.rt.behavior.log_event(
            "tab_dwell",
            domain="www.mayoclinic.org",
            url="https://www.mayoclinic.org/patient-portal?patient=42",
            query="blood test results",
            dwell_ms=42000,
            context={"snippet": "private note", "extra": "ok"},
        )
        row = self.rt.store.db.execute(
            "SELECT domain, url, sensitive, dwell_ms, provenance, context_json FROM satz_behavior_events ORDER BY id DESC LIMIT 1"
        ).fetchone()
        self.assertEqual(int(row["sensitive"]), 1)
        self.assertEqual(row["url"], "https://mayoclinic.org")
        self.assertEqual(int(row["dwell_ms"]), 42000)
        self.assertEqual(row["provenance"], "user_action")
        self.assertNotIn("patient=42", row["url"])

    def test_dwell_revisit_passive_notes_mail_news_bookmarks_and_retention(self) -> None:
        self.rt._refresh_active_profile_brain()
        # 1. Initial DOM ingest + dwell tick (>= 15s does not double-count visits)
        self.rt.ingest_page(
            conversation_id="c-m2",
            source_id="src-m2-1",
            url="https://docs.rs/tauri/latest",
            title="Tauri Documentation",
            visible_text=(
                "Tauri provides native webview bindings for building cross-platform desktop applications "
                "using Rust backends, clean IPC commands, window lifecycle hooks, and compact binary bundles."
            ),
            navigation_source="user_typed",
        )
        self.rt.ingest_queue.join()
        self.rt.ingest_page(
            conversation_id="c-m2",
            source_id="src-m2-1",
            url="https://docs.rs/tauri/latest",
            title="Tauri Documentation",
            dwell_seconds=35.0,
            capture_mode="dwell",
        )
        dv = self.rt.store.db.execute("SELECT visits, dwell_seconds FROM satz_domain_visits WHERE domain = 'docs.rs'").fetchone()
        self.assertEqual(int(dv["visits"]), 1)
        self.assertGreaterEqual(float(dv["dwell_seconds"]), 35.0)

        # 2. Simulate earlier visit > 30 min ago -> next visit logs tab_revisit
        self.rt.store.db.execute("UPDATE satz_domain_visits SET last_visited = ? WHERE domain = 'docs.rs'", (time.time() - 7200.0,))
        self.rt.store.db.commit()
        self.rt._last_tab_behavior_log.clear()
        self.rt.ingest_page(
            conversation_id="c-m2",
            source_id="src-m2-1",
            url="https://docs.rs/tauri/latest",
            title="Tauri Documentation",
            visible_text="Tauri architecture documentation for desktop multi-webview apps with custom asset protocols and capability grants.",
            capture_mode="dom",
        )

        # 3. Bookmark, watch, notes create/tag, news article read + is_read, topic track
        self.rt.sync_bookmarks([{"id": "bm-1", "url": "https://docs.rs/tokio", "title": "Tokio Docs"}], wake=False)
        self.rt.sync_bookmarks([{"id": "bm-1", "url": "https://docs.rs/tokio", "title": "Tokio Docs"}], wake=False)
        self.rt.add_watch(conversation_id="c-m2", query_or_url="https://docs.rs/tokio", title="Tokio Releases", initial_value="1.40")
        self.rt.notes.create_note(title="Rail Signaling Architecture", summary="ETCS notes", notes_body="Baseline 3 overview #rail", tags=["rail", "etcs"])
        self.rt.news.upsert_article({
            "article_id": "art-m2-1",
            "url": "https://wire.example/rust-desktop",
            "domain": "wire.example",
            "title": "Rust Desktop Frameworks Gain Ground",
            "snippet": "Teams adopt Rust webviews.",
            "body_text": "Teams adopt Rust webviews.",
            "published_at": time.time() - 600,
        })
        read_res = self.rt.news.mark_article_read(url="https://wire.example/rust-desktop")
        self.assertEqual(read_res["updated"], 1)
        is_read_val = self.rt.store.db.execute(
            "SELECT is_read FROM satz_news_articles WHERE url = ?",
            ("https://wire.example/rust-desktop",),
        ).fetchone()["is_read"]
        self.assertEqual(int(is_read_val), 1)
        self.rt.news.manage_topic({"action": "add", "name": "Rust Systems", "watch": False, "auto_enable_feeds": False, "recluster": False})

        ev_types = {
            r[0]
            for r in self.rt.store.db.execute("SELECT DISTINCT event_type FROM satz_behavior_events").fetchall()
        }
        for expected in ("typed_url", "tab_dwell", "tab_revisit", "passive_mention", "bookmark_add", "watch_add", "note_write", "note_tag", "news_open", "news_track_topic"):
            self.assertIn(expected, ev_types, f"Missing behavior event_type={expected}; got={ev_types}")

        bm_cnt = self.rt.store.db.execute("SELECT COUNT(*) FROM satz_behavior_events WHERE event_type = 'bookmark_add'").fetchone()[0]
        self.assertEqual(bm_cnt, 1)

        # 4. Retention: >30d verbatim query reduction & >180d rollup
        now = time.time()
        self.rt.behavior.log_event(
            "typed_search",
            domain="example.org",
            url="https://example.org/search?q=how+to+configure+tauri+csp&page=2&sort=recent&extra=longqueryparam",
            query="How do I configure Tauri v2 CSP rules for embedded webviews?",
            ts=now - 45 * 86400.0,
        )
        self.rt.behavior.log_event(
            "tab_dwell",
            domain="rust-lang.org",
            url="https://rust-lang.org/learn?ref=old",
            query="Rust asynchronous programming traits",
            subject_type="topic",
            subject_key="rust",
            dwell_ms=50000,
            weight=2.0,
            ts=now - 200 * 86400.0,
        )
        self.rt.behavior.log_event(
            "tab_dwell",
            domain="rust-lang.org",
            url="https://rust-lang.org/cargo?ref=old2",
            query="Cargo workspaces",
            subject_type="topic",
            subject_key="rust",
            dwell_ms=30000,
            weight=1.2,
            ts=now - 200 * 86400.0 + 300.0,
        )
        rep = self.rt.behavior.rollup_old_behavior_events(now=now)
        self.assertGreaterEqual(rep["reduced_queries"], 3)
        self.assertEqual(rep["rolled_up_rows"], 2)
        self.assertEqual(rep["rollup_entries"], 1)

        red_row = self.rt.store.db.execute(
            "SELECT url, query, metadata_json FROM satz_behavior_events WHERE event_type = 'typed_search' AND ts < ?",
            (now - 30 * 86400.0,),
        ).fetchone()
        self.assertEqual(red_row["url"], "https://example.org")
        self.assertEqual(red_row["metadata_json"], "{}")
        self.assertNotIn("How do I", red_row["query"])

        ru_row = self.rt.store.db.execute(
            "SELECT weight, dwell_ms, url FROM satz_behavior_events WHERE event_type = 'rollup_daily'"
        ).fetchone()
        self.assertIsNotNone(ru_row)
        self.assertAlmostEqual(float(ru_row["weight"]), 3.2, places=3)
        self.assertEqual(int(ru_row["dwell_ms"]), 80000)
        self.assertEqual(ru_row["url"], "")


class FeedEngineV2Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="satz_m5_")
        self.rt = SatzSidecarRuntime(
            sgs_root=SIDECAR_DIR.parent.parent / "sgs",
            store_path=Path(self.tmp) / "store.sqlite",
            start_background_workers=False,
        )
        self.rt.mail.pipeline.stop_worker()
        self.rt.passwords.create_profile("nikita", "123456")
        self.rt._refresh_active_profile_brain()
        _setup_mail_account(self.rt)

    def tearDown(self) -> None:
        try:
            self.rt.close()
        except Exception:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_unified_feed_sections_ranking_mmr_explore_hide3_and_brief(self) -> None:
        from datetime import datetime, timezone

        now = time.time()
        day_s = 86400.0
        # 1. Build strong user profile interest in "Rust WebViews" + session focus "Alpine Rail"
        self.rt.behavior.log_event("news_track_topic", query="Rust WebViews", subject_type="topic", subject_key="rust webviews", weight=4.0, ts=now - 2 * day_s)
        self.rt.behavior.log_event("typed_search", query="Alpine Rail", subject_type="topic", subject_key="alpine rail", weight=3.0, ts=now - 2 * day_s)
        self.rt.behavior.log_event("typed_search", query="Alpine Rail", subject_type="topic", subject_key="alpine rail", weight=3.0, ts=now - 300.0)
        self.rt.profile_model.rebuild(now=now, bootstrap=False)

        # 2. Seed watch + due-today note action + human reply + expiring promo (> 4 max in Needs you)
        self.rt.add_watch(conversation_id="c-w", query_or_url="https://docs.rs/tauri", title="Tauri Release", initial_value="2.1")
        with self.rt.store_lock:
            self.rt.store.db.execute("UPDATE satz_watches SET changed_at = ?, last_value = '2.2' WHERE title = 'Tauri Release'", (now - 120.0,))
            self.rt.store.db.commit()

        today_ymd = datetime.fromtimestamp(now, tz=timezone.utc).strftime("%Y-%m-%d")
        self.rt.notes.create_note(
            title="Weekly Engineering Checklist",
            summary="Checklist",
            notes_body="Complete release checklist",
            action_items=[{"text": "Approve M5 migration PR", "done": False, "due": today_ymd}],
        )
        _ingest_raw_email(
            self.rt,
            uid=201,
            from_name="Maya Lin",
            from_addr="maya@team.example",
            to_addr="nikita@example.com",
            subject="Schedule review",
            body_text="Hi Nikita, can you confirm Thursday 14:00 for the design review?",
            msg_id="<m5-human@example.com>",
            thread_id="thr-m5-1",
            hours_ago=1.0,
        )

        # 3. Seed news clusters (including followed story delta & unrelated high-trust explore candidate & noise source)
        for idx, (hl, dom, trust, age_s, tags) in enumerate(
            [
                ("Rust WebViews Cut Startup Memory by 40 Percent", "lwn.example", 9.0, 900.0, ["rust"]),
                ("Alpine Rail Expands Night Corridor Timetable", "rail.example", 8.5, 600.0, ["rail"]),
                ("Global Shipping Containers Rise 4 Percent", "port.example", 8.0, 1200.0, ["trade"]),
                ("Clickbait Gadget Rumor 1", "spammy.example", 5.0, 1500.0, ["gadgets"]),
                ("Clickbait Gadget Rumor 2", "spammy.example", 5.0, 1600.0, ["gadgets"]),
                ("Clickbait Gadget Rumor 3", "spammy.example", 5.0, 1700.0, ["gadgets"]),
                ("Semantic Web Standards Draft Updated", "w3.example", 8.5, 1800.0, ["web"]),
                ("Marine Biology Reef Recovery Survey", "ocean.example", 9.2, 1100.0, ["science"]),
            ],
            start=1,
        ):
            cid = f"cl-m5-{idx}"
            with self.rt.store_lock:
                self.rt.store.db.execute(
                    """
                    INSERT INTO satz_news_clusters
                    (cluster_id, headline, summary_md, confidence10, band, independent_families, topic_tags_json, story_rank, first_seen_at, updated_at, is_read, is_hidden)
                    VALUES (?, ?, ?, 8.2, 'strong', 2, ?, 8.0, ?, ?, 0, 0)
                    """,
                    (cid, hl, f"{hl} details from multiple reporters.", json.dumps(tags), now - age_s, now - age_s),
                )
                self.rt.store.db.execute(
                    """
                    INSERT INTO satz_news_articles
                    (article_id, url, domain, family, title, snippet, body_text, language, published_at, fetched_at, trust_system, trust_effective, cluster_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'en', ?, ?, ?, ?, ?)
                    """,
                    (f"art-m5-{idx}", f"https://{dom}/story-{idx}", dom, dom, hl, f"{hl} details.", f"{hl} full text.", now - age_s, now - age_s, trust, trust, cid),
                )
                self.rt.store.db.commit()

        # Followed story delta ("since you last looked")
        pin_res = self.rt.news.pin_followed_story(cluster_id="cl-m5-2", title="Alpine Rail Expands Night Corridor Timetable")
        fs_id = pin_res["story"]["story_id"]
        with self.rt.store_lock:
            self.rt.store.db.execute("UPDATE satz_news_followed_stories SET unread_updates = 2 WHERE story_id = ?", (fs_id,))
            self.rt.store.db.commit()

        # Also add a duplicate cross-source bookmark sharing cl-m5-1 URL
        self.rt.sync_bookmarks([{"id": "bm-dup", "url": "https://lwn.example/story-1", "title": "Rust WebViews Cut Startup Memory by 40 Percent"}], wake=False)
        with self.rt.store_lock:
            self.rt.store.db.execute("UPDATE satz_bookmarks SET changed_at = ?, clean_text = 'Rust WebViews cut startup memory sharply.' WHERE bookmark_id = 'bm-dup'", (now - 300.0,))
            self.rt.store.db.commit()

        # 4. Call get_digest_v2
        res = self.rt.feed_engine.get_digest_v2(cursor=0, limit=12, now=now)
        self.assertTrue(res["ok"])
        sec = res["sections"]
        self.assertLessEqual(len(sec["needs_you"]), 4)
        self.assertGreaterEqual(len(sec["needs_you"]), 2)
        fy = sec["for_you"]
        self.assertGreaterEqual(len(fy), 6)
        # Session focus / profile relevant item ranks near the top & carries honest `because` + `why`
        top_titles = [x["title"] for x in fy[:4]]
        self.assertTrue(any("Alpine Rail" in t or "Rust WebViews" in t for t in top_titles))
        for item in fy:
            self.assertTrue(item.get("because"))
            self.assertGreaterEqual(len(item.get("why") or []), 1)
            self.assertNotIn("score_debug", item)

        # Since you last looked delta propagated
        alpine = next(x for x in fy if "Alpine Rail" in x["title"])
        self.assertIn("2 new reports", alpine["delta"])
        # Cross-source duplicate merged into Also in without duplicating URL in top 20
        lwn_items = [x for x in fy if "lwn.example/story-1" in x["url"]]
        self.assertEqual(len(lwn_items), 1)
        self.assertTrue(lwn_items[0]["merged_from"])

        # Explore slot picks high-trust item outside profile
        self.assertTrue(any("outside your usual topics" in x.get("because", "").lower() for x in fy[:6]))

        # 5. Daily brief cited + validated + cached
        brief = sec["brief"]
        self.assertIsNotNone(brief)
        self.assertGreaterEqual(len(brief["bullets"]), 2)
        self.assertTrue(brief["validated"])

        # 6. Done removes Needs-you item; 3 hides on spammy.example removes entire source from top 20
        first_ny = sec["needs_you"][0]
        self.rt.feed_engine.record_outcome(action="done", item_id=first_ny["id"], kind=first_ny["kind"], domain=first_ny["domain"], now=now)
        spam_ids = [x["id"] for x in fy if x["domain"] == "spammy.example"]
        for k_idx in range(3):
            sid = spam_ids[k_idx] if k_idx < len(spam_ids) else f"cl_spam_{k_idx}"
            self.rt.feed_engine.record_outcome(action="hide", item_id=sid, domain="spammy.example", kind="news_cluster", now=now)

        res2 = self.rt.feed_engine.get_digest_v2(cursor=0, limit=12, now=now + 1.0)
        self.assertFalse(any(x["id"] == first_ny["id"] for x in res2["sections"]["needs_you"]))
        self.assertFalse(any(x["domain"] == "spammy.example" for x in res2["sections"]["for_you"]))

        # 7. Cached latency p95 well under 300ms + online weight bounds preserved [0.5x, 2x]
        res_cached = self.rt.feed_engine.get_digest_v2(cursor=0, limit=12, now=now + 1.0)
        self.assertLess(res_cached["elapsed_ms"], 300.0)
        for row in self.rt.store.db.execute("SELECT weight, default_weight FROM upm_ranker_weights").fetchall():
            self.assertGreaterEqual(float(row["weight"]), 0.5 * float(row["default_weight"]) - 1e-6)
            self.assertLessEqual(float(row["weight"]), 2.0 * float(row["default_weight"]) + 1e-6)


class FeedV2M9EvaluationTests(unittest.TestCase):
    """M9 Evaluation & Safety suite (`v2.md` §§4.1 & 4.2) over 300 mails, 120 articles/25 clusters, 60 captures, 5 personas."""

    @classmethod
    def setUpClass(cls) -> None:
        fixture_path = REPO_ROOT / "scripts" / "fixtures" / "feed_v2" / "eval_corpora.json"
        cls.corpora = json.loads(fixture_path.read_text(encoding="utf-8"))

    def setUp(self) -> None:
        os.environ["SATZ_MEMORY_KEYRING"] = "1"
        os.environ["SATZ_DISABLE_AUTO_NEWS_SYNC"] = "1"
        self.temp_dir = Path(tempfile.mkdtemp(prefix="satz_test_m9_"))
        self.store_path = self.temp_dir / "planck_store.sqlite"
        self.rt = SatzSidecarRuntime(sgs_root=SGS_ROOT, store_path=self.store_path)
        self.rt.mail.pipeline.stop_worker()
        self.rt.stop_news_sync_worker()
        self.rt.passwords.create_profile("M9 Evaluator", "246810")
        self.rt._refresh_active_profile_brain()
        self.rt.mail.rebind_profile()

    def tearDown(self) -> None:
        try:
            self.rt.close()
        except Exception:
            pass
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _seed_corpora(self, now: float) -> None:
        emails = self.corpora["emails"]
        html_dir = self.rt.mail._current_mail_html_dir()
        html_dir.mkdir(parents=True, exist_ok=True)
        with self.rt.mail.db_lock:
            conn = self.rt.mail._ensure_connection()
            conn.execute(
                """
                INSERT OR REPLACE INTO accounts (
                    id, email, label, protocol, in_host, in_port, in_security,
                    smtp_host, smtp_port, smtp_security, vault_prefix, sync_days
                ) VALUES ('m9acc', 'owner@team.example', 'Work', 'imap', 'imap.invalid', 993, 'ssl', 'smtp.invalid', 587, 'starttls', 'V1', 30)
                """
            )
            for idx, m in enumerate(emails, 1):
                mid = str(m["id"])
                ts_val = now - float(m.get("age_hours", 12.0)) * 3600.0
                has_html = 1 if m.get("html") else 0
                conn.execute(
                    """
                    INSERT OR REPLACE INTO messages (
                        id, account_id, folder, uid, thread_id, from_name, from_addr,
                        subject, snippet, body_text, date, list_unsubscribe,
                        list_unsubscribe_post, seen, answered, hidden, has_html, auto_submitted
                    ) VALUES (?, 'm9acc', 'INBOX', ?, ?, ?, ?, ?, ?, ?, ?, '', '', 0, 0, 0, ?, ?)
                    """,
                    (
                        mid,
                        idx,
                        str(m["thread_id"]),
                        str(m["from_name"]),
                        str(m["from_addr"]),
                        str(m["subject"]),
                        str(m["body_text"])[:180],
                        str(m["body_text"]),
                        ts_val,
                        has_html,
                        "auto-generated" if int(m.get("auto_submitted", 0)) else "",
                    ),
                )
                conn.execute(
                    "INSERT OR REPLACE INTO parts (message_id, kind, text) VALUES (?, 'new', ?)",
                    (mid, str(m["body_text"])),
                )
                conn.execute(
                    "INSERT OR REPLACE INTO labels (message_id, label, confidence, source) VALUES (?, ?, 0.95, 'rule')",
                    (mid, str(m.get("label") or "email")),
                )
                if m.get("html"):
                    (html_dir / f"{mid}.html").write_text(str(m["html"]), encoding="utf-8")
                lbl_str = str(m.get("label") or "email").lower()
                is_auto = detect_automated_sender(
                    from_name=str(m["from_name"]),
                    from_addr=str(m["from_addr"]),
                    list_unsubscribe="mailto:unsub@example" if m.get("auto_submitted") else "",
                    auto_submitted="auto-generated" if m.get("auto_submitted") else "",
                )
                if not is_auto and lbl_str not in ("promo", "promotion", "notification", "order"):
                    act = detect_email_action_heuristic(str(m["subject"]), str(m["body_text"]))
                    is_need = bool(act.get("needs_reply"))
                    due_d = act.get("due_date")
                    ask = str(act.get("ask") or "")
                else:
                    is_need = False
                    due_d = None
                    ask = ""
                conn.execute(
                    """
                    INSERT OR REPLACE INTO actions (
                        message_id, needs_reply, due_date, ask
                    ) VALUES (?, ?, ?, ?)
                    """,
                    (mid, 1 if is_need else 0, due_d, ask),
                )
            conn.commit()

        p_now = time.time()
        dt_news = p_now - now
        # Seed 25 news clusters & 120 articles synced to current wall clock so legacy get_digest() & build_profile_context() align
        with self.rt.store_lock:
            for cl in self.corpora["news_clusters"]:
                cl_ts = float(cl["updated_at"]) + dt_news
                self.rt.store.db.execute(
                    """
                    INSERT OR REPLACE INTO satz_news_clusters (
                        cluster_id, headline, summary_md, confidence10, band,
                        independent_families, topic_tags_json, story_rank,
                        first_seen_at, updated_at, is_read, is_hidden
                    ) VALUES (?, ?, ?, 8.4, 'strong', ?, ?, ?, ?, ?, 0, 0)
                    """,
                    (
                        cl["cluster_id"],
                        cl["headline"],
                        f"{cl['headline']} multi-source technical summary.",
                        int(cl["independent_families"]),
                        json.dumps(cl["topic_tags"]),
                        float(cl["story_rank"]),
                        cl_ts,
                        cl_ts,
                    ),
                )
            for ar in self.corpora["news_articles"]:
                ar_ts = float(ar["published_at"]) + dt_news
                self.rt.store.db.execute(
                    """
                    INSERT OR REPLACE INTO satz_news_articles (
                        article_id, url, domain, family, title, snippet, body_text,
                        language, published_at, fetched_at, trust_system, trust_effective, cluster_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'en', ?, ?, ?, ?, ?)
                    """,
                    (
                        ar["article_id"],
                        ar["url"],
                        ar["domain"],
                        ar["family"],
                        ar["title"],
                        ar["snippet"],
                        ar["snippet"],
                        ar_ts,
                        ar_ts,
                        float(ar["trust_effective"]),
                        float(ar["trust_effective"]),
                        ar["cluster_id"],
                    ),
                )
            self.rt.store.db.commit()

    def test_m9_corpora_metrics_ndcg_latency_and_hygiene(self) -> None:
        import math
        import statistics
        import time
        from satz_agenda import extract_agenda_from_jsonld, extract_agenda_from_template_and_text
        from satz_profile_context import CLOUD_PROFILE_DISCLOSURE, build_profile_context, search_rewrite

        now = float(self.corpora["base_ts"])
        self._seed_corpora(now)

        # 1. Needs-you precision/recall is measured end to end through the real mail pipeline in
        #    `test_m9_needs_you_end_to_end_real_pipeline` (no gold labels reach the code under test).
        ny_prec = ny_rec = float("nan")

        # 2. Agenda JSON-LD F1 >= 0.95, template F1 >= 0.85, cross-thread dedupe & trip grouping
        jld_tp = jld_fp = jld_fn = 0
        tmpl_tp = tmpl_fp = tmpl_fn = 0
        for m in self.corpora["emails"]:
            exp_ag = m.get("agenda_expected")
            if m.get("html"):
                ext = extract_agenda_from_jsonld(m["html"], thread_id=m["thread_id"], anchor_ts=now)
                if exp_ag and ext:
                    jld_tp += 1
                elif ext and not exp_ag:
                    jld_fp += 1
                elif exp_ag and not ext:
                    jld_fn += 1
            elif m.get("category") == "agenda_template":
                ext_t = extract_agenda_from_template_and_text(
                    from_name=m["from_name"],
                    from_addr=m["from_addr"],
                    subject=m["subject"],
                    new_text=m["body_text"],
                    thread_id=m["thread_id"],
                    anchor_ts=now,
                )
                if exp_ag and ext_t:
                    tmpl_tp += 1
                elif ext_t and not exp_ag:
                    tmpl_fp += 1
                elif exp_ag and not ext_t:
                    tmpl_fn += 1
        jld_p = jld_tp / max(1, jld_tp + jld_fp)
        jld_r = jld_tp / max(1, jld_tp + jld_fn)
        jld_f1 = 2 * jld_p * jld_r / max(1e-9, jld_p + jld_r)
        tmpl_p = tmpl_tp / max(1, tmpl_tp + tmpl_fp)
        tmpl_r = tmpl_tp / max(1, tmpl_tp + tmpl_fn)
        tmpl_f1 = 2 * tmpl_p * tmpl_r / max(1e-9, tmpl_p + tmpl_r)
        self.assertGreaterEqual(jld_f1, 0.95, f"JSON-LD F1 {jld_f1:.3f}")
        self.assertGreaterEqual(tmpl_f1, 0.85, f"Template F1 {tmpl_f1:.3f}")

        ag_sync = self.rt.agenda.extract_and_sync_from_mail(now=now, limit=500)
        self.assertTrue(ag_sync.get("ok"))
        coming = self.rt.agenda.list_coming_up(now=now, days=14)
        self.assertTrue(any(x.get("kind") == "trip" and x["title"].startswith("Trip to ") for x in coming))

        # 3. 60 Page captures hygiene: walls flagged, markers/boilerplate stripped, diff threshold accurate
        wall_hits = 0
        boiler_leaks = 0
        diff_correct = 0
        diff_total = 0
        for cap in self.corpora["page_captures"]:
            if cap["kind"] == "wall":
                if stc.is_wall_or_consent_page(cap["title"], cap["raw_text"]):
                    wall_hits += 1
            elif cap["kind"] == "boilerplate":
                cleaned = stc.clean_capture_for_summary(cap["raw_text"])
                if "[OPEN TAB:" in cleaned or "Skip to content" in cleaned or "--- End of Captured" in cleaned:
                    boiler_leaks += 1
            else:
                diff_total += 1
                diff_res = stc.compute_meaningful_diff(cap["prev_text"], cap["curr_text"])
                is_diff = bool(diff_res.get("meaningful"))
                if bool(is_diff) == bool(cap["expected_meaningful"]):
                    diff_correct += 1
        self.assertEqual(wall_hits, 12)
        self.assertEqual(boiler_leaks, 0)
        self.assertEqual(diff_correct, diff_total)

        # 4. 5 Synthetic 30-day personas: nDCG@10 vs legacy get_digest(), search rewrite, sensitive isolation, latency
        # Gold relevance comes only from corpus metadata (cluster topic_tags / article topic_label),
        # never from generated text such as `because`, so explanations cannot inflate the score.
        gold_topics_by_cluster = {
            str(cl["cluster_id"]): {str(t).lower() for t in cl.get("topic_tags") or []}
            for cl in self.corpora["news_clusters"]
        }
        gold_topics_by_url: dict[str, set[str]] = {}
        for ar in self.corpora["news_articles"]:
            topics = {str(ar.get("topic_label") or "").lower()} | gold_topics_by_cluster.get(str(ar["cluster_id"]), set())
            gold_topics_by_url[str(ar["url"])] = topics
        for cid, topics in gold_topics_by_cluster.items():
            gold_topics_by_url[f"satznews://cluster/{cid}"] = topics

        def _item_gold_topics(it: dict[str, Any]) -> set[str]:
            cid = str(it.get("cluster_id") or "")
            if cid and cid in gold_topics_by_cluster:
                return gold_topics_by_cluster[cid]
            return gold_topics_by_url.get(str(it.get("url") or ""), set())

        def _ndcg_at_k(items: list[dict[str, Any]], target_topics_low: set[str], k: int = 10) -> float:
            rels = [1.0 if (_item_gold_topics(it) & target_topics_low) else 0.0 for it in items[:k]]
            dcg = sum(r / math.log2(idx + 2) for idx, r in enumerate(rels))
            n_relevant = sum(1 for topics in gold_topics_by_cluster.values() if topics & target_topics_low)
            n_ideal = min(k, max(1, n_relevant))
            idcg = sum(1.0 / math.log2(idx + 2) for idx in range(n_ideal))
            return dcg / max(1e-9, idcg)

        v2_ndcgs: list[float] = []
        leg_ndcgs: list[float] = []
        rw_correct = rw_total = rw_sens_leaks = 0
        cached_times_ms: list[float] = []
        rebuild_100_ms: float = 0.0

        from satz_feed import ensure_feed_tables

        with self.rt.store_lock:
            ensure_feed_tables(self.rt.store.db)

        sem_v2_ndcgs: list[float] = []
        sem_leg_ndcgs: list[float] = []
        persona_runs = [(p, "main") for p in self.corpora["personas"]] + [
            (p, "semantic") for p in self.corpora.get("personas_semantic") or []
        ]
        for pidx, (pspec, pset) in enumerate(persona_runs):
            p_now = time.time()
            self.rt.profile_model.reset_learned_interests()
            with self.rt.store_lock:
                self.rt.store.db.execute("DELETE FROM satz_behavior_events")
                self.rt.store.db.execute("DELETE FROM upm_feed_feedback")
                self.rt.store.db.execute("DELETE FROM upm_feed_summaries")
                self.rt.store.db.execute("DELETE FROM upm_daily_brief")
                self.rt.store.db.execute(
                    "DELETE FROM satz_meta WHERE key IN ('upm_reset_ts', 'upm_last_event_id', 'upm_last_decay_ts')"
                )
                self.rt.store.db.commit()
            self.rt.feed_engine.invalidate_cache()
            # Re-seed bookmark/cluster affinity via behavior events for persona
            for ev in pspec["events"]:
                self.rt.behavior.log_event(
                    ev["event_type"],
                    domain=ev["domain"],
                    url=f"https://{ev['domain']}/reading",
                    query=ev["query"],
                    subject_type="topic",
                    subject_key=ev["query"].lower().replace(" ", "_"),
                    weight=float(ev["weight"]),
                    dwell_ms=int(ev.get("dwell_ms", 0)),
                    provenance="user_action",
                    ts=p_now - float(ev["day_offset"]) * 86400.0,
                )
            if pidx == 0:
                # Benchmark incremental rebuild on 100 events (< 2.0s budget)
                for b_i in range(100):
                    self.rt.behavior.log_event(
                        "tab_dwell",
                        domain="security.example",
                        url=f"https://security.example/doc-{b_i}",
                        query="Web Security",
                        weight=1.0,
                        dwell_ms=30_000,
                        provenance="user_action",
                        ts=p_now - (b_i % 3) * 86400.0,
                    )
                t_rb0 = time.perf_counter()
                self.rt.profile_model.rebuild(now=p_now, bootstrap=False)
                rebuild_100_ms = (time.perf_counter() - t_rb0) * 1000.0
                self.assertLess(rebuild_100_ms, 2000.0)
            else:
                self.rt.profile_model.rebuild(now=p_now, bootstrap=False)

            leg_res = self.rt.get_digest()
            self.rt.feed_engine.invalidate_cache()
            v2_res = self.rt.feed_engine.get_digest_v2(cursor=0, limit=20, now=p_now)
            for _rep in range(5):
                t_c0 = time.perf_counter()
                _cached = self.rt.feed_engine.get_digest_v2(cursor=0, limit=12, now=p_now)
                cached_times_ms.append((time.perf_counter() - t_c0) * 1000.0)

            target_low = {t.lower() for t in pspec["target_topics"]}

            v2_n = _ndcg_at_k(v2_res["sections"]["for_you"], target_low, k=10)
            leg_n = _ndcg_at_k(leg_res.get("items") or [], target_low, k=10)
            if pset == "main":
                v2_ndcgs.append(v2_n)
                leg_ndcgs.append(leg_n)
            else:
                sem_v2_ndcgs.append(v2_n)
                sem_leg_ndcgs.append(leg_n)
            print(f"[M9 persona] {pspec['id']} ({pset}) ndcg10_v2={v2_n:.3f} ndcg10_legacy={leg_n:.3f}")

            # Assert caps & zero duplicates & zero raw markers in top 20
            fy = v2_res["sections"]["for_you"]
            urls_top20 = [x["url"] for x in fy[:20]]
            self.assertEqual(len(urls_top20), len(set(urls_top20)), "Zero cross-source duplicate URLs in top 20")
            self.assertLessEqual(len(v2_res["sections"]["needs_you"]), 4)
            self.assertLessEqual(len(v2_res["sections"]["coming_up"]), 5)
            for item in fy[:20]:
                self.assertNotIn("[OPEN TAB:", item.get("title", "") + item.get("summary", ""))
                self.assertFalse(item.get("sensitive"))

            # Persona #5 sensitive isolation + cloud scrub + telemetry no-PII
            cld = build_profile_context(self.rt, purpose="chat", audience="cloud", budget_chars=500)
            self.assertTrue(cld["included"])
            self.assertLessEqual(len(cld["block"]), 500)
            self.assertEqual(cld["disclosure"], CLOUD_PROFILE_DISCLOSURE)
            if pspec.get("sensitive_domains"):
                for sdom in pspec["sensitive_domains"]:
                    self.assertNotIn(sdom, cld["block"])
                    for item in fy:
                        self.assertNotIn(sdom, item.get("domain", ""))
                        self.assertNotIn(sdom, item.get("because", ""))
                self.assertNotIn("medical", cld["block"].lower())
                self.assertNotIn("checking", cld["block"].lower())

            for sc in pspec.get("search_cases") or []:
                rw_total += 1
                rw = search_rewrite(self.rt, sc["query"])
                if bool(rw["was_rewritten"]) == bool(sc["expected_rewritten"]):
                    if not sc["expected_rewritten"] or sc.get("must_include", "") in rw["rewritten_query"].lower():
                        rw_correct += 1
                if pspec.get("sensitive_domains") and rw["was_rewritten"]:
                    rw_sens_leaks += 1

        mean_v2 = statistics.mean(v2_ndcgs)
        mean_leg = statistics.mean(leg_ndcgs)
        rel_lift = (mean_v2 - mean_leg) / max(0.05, mean_leg)
        sem_v2 = statistics.mean(sem_v2_ndcgs) if sem_v2_ndcgs else float("nan")
        sem_leg = statistics.mean(sem_leg_ndcgs) if sem_leg_ndcgs else float("nan")
        print(f"[M9 semantic personas] ndcg10_v2={sem_v2:.3f} ndcg10_legacy={sem_leg:.3f}")
        if sem_v2_ndcgs:
            # Relevance must come from topics, not domain matches: same targets as the main set.
            self.assertGreaterEqual(sem_v2, 0.70, f"semantic-persona nDCG@10 abs {sem_v2:.3f} < 0.70")
            self.assertGreaterEqual((sem_v2 - sem_leg) / max(0.05, sem_leg), 0.30)
        rw_prec = rw_correct / max(1, rw_total)
        sorted_c = sorted(cached_times_ms)
        cached_p95_ms = sorted_c[min(len(sorted_c) - 1, int(0.95 * len(sorted_c)))]

        print(
            f"\n[M9 EVAL SUMMARY] needs_you_prec={ny_prec:.3f} needs_you_rec={ny_rec:.3f} "
            f"jsonld_f1={jld_f1:.3f} tmpl_f1={tmpl_f1:.3f} "
            f"ndcg10_v2={mean_v2:.3f} ndcg10_legacy={mean_leg:.3f} rel_lift={rel_lift * 100:.1f}% "
            f"search_rw_prec={rw_prec:.3f} sens_leaks={rw_sens_leaks} "
            f"cached_p95_ms={cached_p95_ms:.2f} rebuild_100_ms={rebuild_100_ms:.2f}"
        )

        self.assertGreaterEqual(mean_v2, 0.70, f"nDCG@10 abs {mean_v2:.3f} < 0.70")
        self.assertGreaterEqual(rel_lift, 0.30, f"nDCG@10 rel lift {rel_lift:.3f} < 0.30")
        self.assertGreaterEqual(rw_prec, 0.90, f"Search rewrite precision {rw_prec:.3f} < 0.90")
        self.assertEqual(rw_sens_leaks, 0)
        self.assertLess(cached_p95_ms, 300.0)

        # Telemetry zero-PII verification across recorded feed events
        self.rt.telemetry.record("feed", "feed_open", metrics={"count": 1})
        self.rt.telemetry.record("feed", "feed_hide", metrics={"count": 1})
        batch = self.rt.telemetry.export_pending_batch(limit=20)
        feed_evs = [e for e in batch["events"] if e.get("subsystem") == "feed"]
        self.assertTrue(feed_evs)
        for ev in feed_evs:
            self.assertEqual(set(ev["metrics"].keys()), {"count"})

    def test_m9_needs_you_end_to_end_real_pipeline(self) -> None:
        """Needs-you quality through the real path: raw RFC 822 mail -> parser -> classifier -> actions -> feed.

        Only headers a real mailbox carries are provided. Gold labels (`needs_you`) are used solely for scoring.
        """
        owner = "owner@team.example"
        _setup_mail_account(self.rt, acct_id="m9e2e", user_email=owner)
        gold_by_thread: dict[str, bool] = {}
        case_by_thread: dict[str, str] = {}
        msg_rows: list[tuple[str, str, bool, str]] = []  # (message_id, thread_id, gold, case)
        all_mail = [(m, "basic") for m in self.corpora["emails"]] + [(m, "hard") for m in self.corpora.get("emails_hard") or []]
        for uid, (m, mset) in enumerate(all_mail, 1):
            headers: dict[str, str] = {}
            cc = m.get("cc") or []
            if cc:
                headers["Cc"] = ", ".join(cc)
            if m.get("list_unsubscribe"):
                headers["List-Unsubscribe"] = str(m["list_unsubscribe"])
            auto = m.get("auto_submitted")
            if auto:
                headers["Auto-Submitted"] = auto if isinstance(auto, str) else "auto-generated"
            to_addr = ", ".join(m.get("to") or [owner])
            thread_id = f"{mset}:{m['thread_id']}"
            mid = _ingest_raw_email(
                self.rt,
                acct_id="m9e2e",
                uid=uid,
                from_name=str(m["from_name"]),
                from_addr=str(m["from_addr"]),
                to_addr=to_addr,
                subject=str(m["subject"]),
                body_text=str(m["body_text"]),
                msg_id=f"<{mset}-{m['id']}@fixtures.example>",
                headers=headers,
                thread_id=thread_id,
                hours_ago=float(m.get("age_hours", 12.0)),
                answered=int(m.get("answered") or 0),
            )
            gold = bool(m.get("needs_you"))
            gold_by_thread[thread_id] = gold
            case_by_thread[thread_id] = str(m.get("case") or m.get("category") or "")
            msg_rows.append((mid, thread_id, gold, case_by_thread[thread_id]))

        # Message-level classifier output as stored by the pipeline.
        with self.rt.mail.db_lock:
            conn = self.rt.mail._ensure_connection()
            pred = {
                str(r["message_id"]): (bool(r["needs_reply"]), str(r["ask"] or ""))
                for r in conn.execute("SELECT message_id, needs_reply, ask FROM actions").fetchall()
            }
        tp = fp = fn = 0
        fp_cases: dict[str, int] = {}
        fn_cases: dict[str, int] = {}
        url_asks = 0
        for mid, _tid, gold, case in msg_rows:
            p_need, ask = pred.get(mid, (False, ""))
            if p_need and ("http://" in ask or "https://" in ask):
                url_asks += 1
            if p_need and gold:
                tp += 1
            elif p_need and not gold:
                fp += 1
                fp_cases[case] = fp_cases.get(case, 0) + 1
            elif gold and not p_need:
                fn += 1
                fn_cases[case] = fn_cases.get(case, 0) + 1
        prec = tp / max(1, tp + fp)
        rec = tp / max(1, tp + fn)

        # Feed-level: every Needs-you mail item must be a gold positive, at most 4, one per thread.
        self.rt.feed_engine.invalidate_cache()
        v2 = self.rt.feed_engine.get_digest_v2(cursor=0, limit=12)
        ny = v2["sections"]["needs_you"]
        self.assertLessEqual(len(ny), 4)
        mail_ny = [x for x in ny if str(x.get("url") or "").startswith("satzmail://")]
        mid_to_thread = {mid: tid for mid, tid, _g, _c in msg_rows}
        feed_wrong = 0
        seen_threads: set[str] = set()
        for it in mail_ny:
            url = str(it.get("url") or "")
            key = url.rsplit("/", 1)[-1]
            tid = mid_to_thread.get(key) or (key if key in gold_by_thread else "")
            if tid in seen_threads:
                feed_wrong += 1
            seen_threads.add(tid)
            if tid and not gold_by_thread.get(tid, False):
                feed_wrong += 1
            self.assertNotIn("https://", str(it.get("summary") or "") + str(it.get("title") or ""))

        print(
            f"\n[M9 NEEDS-YOU E2E] messages={len(msg_rows)} prec={prec:.3f} rec={rec:.3f} tp={tp} fp={fp} fn={fn} "
            f"url_asks={url_asks} feed_items={len(mail_ny)} feed_wrong={feed_wrong} fp_cases={fp_cases} fn_cases={fn_cases}"
        )
        self.assertGreaterEqual(prec, 0.95, f"Needs-you precision {prec:.3f}; false positives by case: {fp_cases}")
        self.assertGreaterEqual(rec, 0.85, f"Needs-you recall {rec:.3f}; misses by case: {fn_cases}")
        self.assertEqual(url_asks, 0, "An ask must never be a URL")
        self.assertEqual(feed_wrong, 0, "Every Needs-you mail item must be a real ask, one per thread")

    def test_m9_five_day_adaptation_reaches_top10_and_brief_citations(self) -> None:
        now = float(self.corpora["base_ts"])
        self._seed_corpora(now)
        from satz_feed import ensure_feed_tables

        with self.rt.store_lock:
            ensure_feed_tables(self.rt.store.db)
        p_now = time.time()
        # Simulate 5 distinct days reading Climate Tech after starting neutral
        for day_off in (4, 3, 2, 1, 0):
            self.rt.behavior.log_event(
                "tab_dwell",
                domain="cleantech.org",
                url=f"https://cleantech.org/day-{day_off}",
                query="Climate Tech",
                subject_type="topic",
                subject_key="climate tech",
                weight=2.5,
                dwell_ms=55_000,
                provenance="user_action",
                ts=p_now - float(day_off) * 86400.0,
            )
        snap = self.rt.profile_model.rebuild(now=p_now, bootstrap=False)
        top10_labels = [str(x.get("label") or "").lower() for x in (snap.get("top_long") or [])[:10]]
        self.assertIn("climate tech", top10_labels)

        res = self.rt.feed_engine.get_digest_v2(cursor=0, limit=12, refresh_brief=True, now=p_now, allow_llm=False)
        top10_fy = [str(x.get("title") or "").lower() for x in res["sections"]["for_you"][:10]]
        self.assertTrue(any("battery" in t or "climate" in t for t in top10_fy), f"5-day topic missing from top 10: {top10_fy}")

        brief = res["sections"]["brief"]
        self.assertEqual(brief.get("model_id"), "template")
        self.assertTrue(brief.get("validated"))
        bullets = brief.get("bullets") or []
        sources = brief.get("sources") or []
        self.assertGreaterEqual(len(bullets), 1)
        self.assertGreaterEqual(len(sources), len(bullets))
        for b in bullets:
            self.assertRegex(str(b.get("text") or ""), r"\[\d+\]$")


if __name__ == "__main__":
    unittest.main()
