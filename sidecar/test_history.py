#!/usr/bin/env python3
"""v0.41 browsing history sidecar tests (v1.md §4.2). Synthetic data only, temp dirs only, SATZ_MEMORY_KEYRING=1."""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

SIDECAR_DIR = Path(__file__).resolve().parent
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))
os.environ.setdefault("SATZ_MEMORY_KEYRING", "1")

import satz_history  # noqa: E402
from satz_history import (  # noqa: E402
    DAY,
    TRANSITION_BONUS,
    canonicalize_url,
    compute_frecency,
    compute_query_frecency,
    normalize_query,
)
from satz_models import SatzSidecarRuntime, make_sidecar_server  # noqa: E402

NOW = 1_800_000_000.0


class _HistoryBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="satz_hist_test_")).resolve()
        self.rt = SatzSidecarRuntime(
            sgs_root=SIDECAR_DIR.parent.parent / "sgs",
            store_path=self.tmp / "store.sqlite",
            start_background_workers=False,
        )
        self.rt.mail.pipeline.stop_worker()
        self.rt.passwords.create_profile("History Tester", "123456")
        self.rt._refresh_active_profile_brain()
        self.rt.history_v1_enabled = True
        self.h = self.rt.history
        self.clock = {"t": NOW}
        self.h.clock = lambda: self.clock["t"]

    def tearDown(self) -> None:
        try:
            self.rt.close()
        except Exception:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    # helpers
    def visit(self, url: str, title: str = "", *, transition: str = "link", ts: float | None = None, tab: str = "", **kw):
        return self.h.record_visit(url, title, tab_id=tab, transition=transition, ts=ts or self.clock["t"], **kw)

    def count(self, table: str) -> int:
        return int(self.rt.store.db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])

    def url_row(self, url: str):
        c = canonicalize_url(url)
        return self.rt.store.db.execute("SELECT * FROM hist_urls WHERE url_norm = ?", (c["url_norm"],)).fetchone()


class RecordTests(_HistoryBase):
    def test_visit_canonicalizes_strips_tracking_and_scrubs_secrets(self) -> None:
        res = self.visit("HTTPS://user:pass@WWW.Example.COM:443/Path/x?utm_source=n&fbclid=1&q=tauri&token=s3cr3t#frag", "Example")
        self.assertTrue(res["ok"])
        row = self.rt.store.db.execute("SELECT * FROM hist_urls").fetchone()
        self.assertEqual(row["url_norm"], "https://www.example.com/Path/x?q=tauri&token=REDACTED")
        self.assertNotIn("user:pass", row["url"])
        self.assertNotIn("s3cr3t", row["url"])
        self.assertNotIn("frag", row["url"])
        self.assertEqual(row["host"], "example.com")
        self.assertEqual(row["etld1"], "example.com")
        self.assertEqual(self.count("hist_visits"), 1)
        sub = canonicalize_url("http://docs.example.co.uk:80/a")
        self.assertEqual(sub["url_norm"], "http://docs.example.co.uk/a")
        self.assertEqual(sub["etld1"], "example.co.uk")

    def test_excluded_schemes_are_never_stored(self) -> None:
        for u in ("data:text/html,hi", "blob:https://example.com/1", "about:blank", "satzmail://msg/1",
                  "file:///tmp/x.html", "javascript:alert(1)", "ftp://example.com/"):
            self.assertEqual(self.visit(u, "x")["skipped"], "excluded_scheme", u)
        self.assertEqual(self.count("hist_urls"), 0)
        self.assertEqual(self.count("hist_visits"), 0)

    def test_title_update_never_creates_a_visit(self) -> None:
        self.assertFalse(self.h.record_title("https://new.example.com/", "Nope")["updated"])
        self.assertEqual(self.count("hist_urls"), 0)
        self.visit("https://a.example.com/doc", "Draft")
        self.assertTrue(self.h.record_title("https://a.example.com/doc#x", "Final title")["updated"])
        self.assertEqual(self.url_row("https://a.example.com/doc")["title"], "Final title")
        self.assertEqual(self.count("hist_visits"), 1)
        hits = self.h.suggest("final", context="command")["items"]
        self.assertTrue(any(i["kind"] == "history_url" for i in hits))

    def test_query_normalization_counts_and_scrubbing(self) -> None:
        self.h.record_query("  Tauri   WebView2 ", "web_search")
        self.h.record_query("tauri webview2", "web_search")
        self.h.record_query("ＴＡＵＲＩ webview2", "web_search")
        self.h.record_query("tauri webview2", "ask")
        rows = self.rt.store.db.execute("SELECT * FROM hist_queries ORDER BY route").fetchall()
        self.assertEqual([(r["route"], r["use_count"]) for r in rows], [("ask", 1), ("web_search", 3)])
        self.assertEqual(rows[1]["query_norm"], "tauri webview2")
        self.h.record_query("my password is hunter2bad", "ask")
        self.assertNotIn("hunter2bad", json.dumps([dict(r) for r in self.rt.store.db.execute("SELECT query, query_norm FROM hist_queries")]))
        self.assertFalse(self.h.record_query("x", "bogus_route")["ok"])
        self.assertEqual(self.h.record_query("   ", "ask")["skipped"], "empty")

    def test_redirect_chain_records_final_and_hides_intermediates(self) -> None:
        self.visit("https://final.example.com/landing", "Landing", redirect_from=["http://short.example.org/x", "https://hop.example.net/y"])
        self.assertEqual(self.url_row("https://final.example.com/landing")["hidden"], 0)
        self.assertEqual(self.url_row("http://short.example.org/x")["hidden"], 1)
        trs = [r[0] for r in self.rt.store.db.execute("SELECT transition FROM hist_visits ORDER BY id")]
        self.assertEqual(trs, ["redirect", "redirect", "link"])
        self.assertEqual(self.url_row("http://short.example.org/x")["visit_count"], 0)
        self.assertEqual(self.h.suggest("short", context="address")["items"], [])

    def test_double_page_load_is_deduped_and_from_visit_chains(self) -> None:
        self.visit("https://a.example.com/", "A", tab="t1", ts=NOW)
        self.assertEqual(self.visit("https://a.example.com/", "A", tab="t1", ts=NOW + 0.3)["skipped"], "duplicate")
        self.visit("https://a.example.com/next", "Next", tab="t1", ts=NOW + 5)
        rows = self.rt.store.db.execute("SELECT id, from_visit_id FROM hist_visits ORDER BY id").fetchall()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1]["from_visit_id"], rows[0]["id"])

    def test_closed_tabs_cap_kind_and_pop(self) -> None:
        for i in range(55):
            self.h.record_closed_tab(tab_id=f"t{i}", conversation_id="c1", url=f"https://s{i}.example.com/", title=f"S{i}", closed_ts=NOW + i)
        self.assertEqual(self.h.record_closed_tab(tab_id="n", url="https://x.example.com/", kind="note")["skipped"], "not_site_tab")
        self.assertEqual(self.count("hist_closed_tabs"), 50)
        item = self.h.pop_closed_tab()["item"]
        self.assertEqual(item["tab_id"], "t54")
        self.assertEqual(item["conversation_id"], "c1")
        self.assertEqual(self.count("hist_closed_tabs"), 49)

    def test_dwell_from_ingest_lands_on_latest_visit(self) -> None:
        self.visit("https://read.example.com/article", "Article", ts=time.time())
        self.rt.ingest_page("conv", "tab-1", "https://read.example.com/article", "Article", None,
                            dwell_seconds=20.0, capture_mode="dwell")
        self.rt.ingest_page("conv", "tab-1", "https://read.example.com/article", "Article", None,
                            dwell_seconds=15.0, capture_mode="dwell")
        dwell = self.rt.store.db.execute("SELECT dwell_ms FROM hist_visits").fetchone()[0]
        self.assertEqual(dwell, 35000)

    def test_http_routes_round_trip(self) -> None:
        srv = make_sidecar_server(self.rt, host="127.0.0.1", port=0, auth_token="tok-hist")
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()

        def call(method: str, path: str, body: dict | None = None) -> dict:
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}{path}",
                data=json.dumps(body).encode() if body is not None else None,
                headers={"X-Satz-Token": "tok-hist", "Content-Type": "application/json"},
                method=method,
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                return json.loads(resp.read().decode())

        try:
            self.h.clock = time.time
            r = call("POST", "/history/visit", {"url": "https://github.com/satz/issues", "title": "Issues", "tab_id": "t1",
                                                 "conversation_id": "c1", "transition": "typed", "ts": time.time(),
                                                 "origin": "chat", "ephemeral": False, "incognito": False})
            self.assertTrue(r["ok"])
            self.assertEqual(call("POST", "/history/visit", {"url": "https://x.example.com/", "ephemeral": True})["skipped"], "ephemeral")
            call("POST", "/history/query", {"query": "satz release", "route": "command"})
            s = call("GET", "/history/suggest?q=git&context=address")
            self.assertEqual(s["inline"]["completion"], "github.com/")
            self.assertIn("took_ms", s)
            self.assertEqual(call("GET", "/history/top?limit=5")["items"][0]["url"], "https://github.com/satz/issues")
            lst = call("GET", "/history/list?segment=pages")
            self.assertEqual(len(lst["items"]), 1)
            self.assertEqual(call("GET", "/history/settings")["retention_days"], 90)
            st = call("POST", "/history/settings", {"retention_days": 30})
            self.assertEqual(st["settings"]["retention_days"], 30)
            self.assertEqual(call("GET", "/history/clear_preview?range=all&kinds=pages,queries")["counts"]["queries"], 1)
            self.assertEqual(call("POST", "/history/clear", {"range": "all", "kinds": ["pages", "queries", "closed"]})["removed"]["visits"], 1)
            self.assertEqual(call("GET", "/history/remote_suggest?q=satz")["skipped"], "off")
            self.assertTrue(call("GET", "/history/bootstrap_status")["pending"])
        finally:
            srv.shutdown()
            srv.server_close()


class GuardsTests(_HistoryBase):
    def _assert_nothing_recorded(self) -> None:
        self.assertEqual(self.count("hist_urls"), 0)
        self.assertEqual(self.count("hist_visits"), 0)
        self.assertEqual(self.count("hist_queries"), 0)
        self.assertEqual(self.count("hist_closed_tabs"), 0)

    def _try_all(self, **kw) -> list[str]:
        out = [
            self.h.record_visit("https://g.example.com/", "G", **kw).get("skipped", ""),
            self.h.record_query("guarded query", "ask", **{k: v for k, v in kw.items() if k in ("origin", "ephemeral")}).get("skipped", ""),
            self.h.record_closed_tab(tab_id="t", url="https://g.example.com/", **kw).get("skipped", ""),
        ]
        return out

    def test_locked_records_nothing_and_reads_are_empty(self) -> None:
        pid = self.rt.passwords.active_profile_id
        self.visit("https://kept.example.com/", "Kept")
        self.rt.passwords.lock_profile()
        self.assertEqual(self._try_all(), ["locked"] * 3)
        self.assertEqual(self.h.suggest("kept")["skipped"], "locked")
        self.assertEqual(self.h.list_items("pages")["items"], [])
        self.assertEqual(self.h.top()["items"], [])
        self.rt.passwords.unlock_profile(profile_id=pid, pin="123456")
        self.rt._refresh_active_profile_brain()
        self.assertEqual(self.count("hist_urls"), 1)
        self.assertEqual(self.count("hist_queries"), 0)

    def test_guest_ephemeral_incognito_settings_origin(self) -> None:
        self.rt.guest_session = True
        self.assertEqual(self._try_all(), ["guest"] * 3)
        self.assertEqual(self.h.suggest("g")["skipped"], "guest")
        self.assertEqual(self.h.remote_suggest("guest text")["skipped"], "guest")
        self.rt.guest_session = False
        self.assertEqual(self._try_all(ephemeral=True), ["ephemeral"] * 3)
        self.assertEqual(self.h.record_visit("https://g.example.com/", incognito=True)["skipped"], "ephemeral")
        for origin in ("settings", "news_settings", "passwords"):
            self.assertEqual(self._try_all(origin=origin), ["settings_origin"] * 3)
        self.assertFalse(self.h.add_dwell("https://g.example.com/", 5000, guest=True))
        self._assert_nothing_recorded()

    def test_history_disabled_stops_recording_and_suggestions_but_keeps_rows(self) -> None:
        self.visit("https://old.example.com/", "Old", transition="typed")
        self.h.set_settings({"enabled": False})
        self.assertEqual(self.visit("https://new.example.com/", "New")["skipped"], "disabled")
        self.assertEqual(self.h.record_query("q", "ask")["skipped"], "disabled")
        self.assertEqual(self.h.suggest("old")["skipped"], "disabled")
        self.assertEqual(self.h.top()["skipped"], "disabled")
        self.assertEqual(len(self.h.list_items("pages")["items"]), 1)
        self.assertEqual(self.count("hist_urls"), 1)

    def test_flag_on_by_default_and_env(self) -> None:
        # M10 (2026-12-26): history.v1 is on by default; env or the runtime override can turn it off.
        del self.rt.history_v1_enabled
        with mock.patch.dict(os.environ, {"SATZ_HISTORY_V1": ""}):
            self.assertTrue(satz_history.HISTORY_V1_DEFAULT)
            self.assertNotIn("skipped", self.visit("https://f.example.com/"))
        with mock.patch.dict(os.environ, {"SATZ_HISTORY_V1": "0"}):
            self.assertEqual(self.visit("https://f.example.com/1")["skipped"], "flag_off")
            self.assertEqual(self.h.suggest("f")["skipped"], "flag_off")
        with mock.patch.dict(os.environ, {"SATZ_HISTORY_V1": "1"}):
            self.assertTrue(self.visit("https://f.example.com/")["ok"])
            self.assertNotIn("skipped", self.visit("https://f.example.com/2"))
        self.rt.history_v1_enabled = False
        with mock.patch.dict(os.environ, {"SATZ_HISTORY_V1": "1"}):
            self.assertEqual(self.visit("https://f.example.com/3")["skipped"], "flag_off")

    def test_pause_learning_is_not_a_guard(self) -> None:
        self.rt.set_pause_learning(True)
        self.assertNotIn("skipped", self.visit("https://paused.example.com/", "Paused"))
        self.assertNotIn("skipped", self.h.record_query("still kept", "web_search"))
        self.assertEqual(self.count("satz_behavior_events"), 0)

    def test_profile_isolation(self) -> None:
        self.visit("https://alpha.example.com/", "Alpha private page", transition="typed")
        pid_a = self.rt.passwords.active_profile_id
        self.rt.passwords.create_profile("Second", "654321")
        self.rt._refresh_active_profile_brain()
        self.assertNotEqual(self.rt.passwords.active_profile_id, pid_a)
        self.assertEqual(self.h.suggest("alpha", context="address")["items"], [])
        self.assertIsNone(self.h.suggest("alpha", context="address")["inline"])
        self.assertEqual(self.h.list_items("pages")["items"], [])
        self.rt.passwords.unlock_profile(profile_id=pid_a, pin="123456")
        self.rt._refresh_active_profile_brain()
        self.assertEqual(len(self.h.list_items("pages")["items"]), 1)

    def test_d3_history_never_read_by_profile_model_feed_or_cloud_block(self) -> None:
        for mod in ("satz_profile_model.py", "satz_feed.py", "satz_profile_context.py", "satz_skills.py"):
            src = (SIDECAR_DIR / mod).read_text(encoding="utf-8")
            self.assertNotIn("hist_", src, mod)


class FrecencyTests(_HistoryBase):
    def test_buckets_bonuses_dwell_and_bookmark(self) -> None:
        now = NOW
        tb = TRANSITION_BONUS
        self.assertAlmostEqual(compute_frecency([(now - 1 * DAY, "typed", 0)], 1, now=now), 100 * tb["typed"])
        self.assertAlmostEqual(compute_frecency([(now - 10 * DAY, "link", 0)], 1, now=now), 70 * tb["link"])
        self.assertAlmostEqual(compute_frecency([(now - 20 * DAY, "link", 0)], 1, now=now), 50 * tb["link"])
        self.assertAlmostEqual(compute_frecency([(now - 60 * DAY, "bookmark", 0)], 1, now=now), 42.0)
        self.assertAlmostEqual(compute_frecency([(now - 200 * DAY, "link", 0)], 1, now=now), 10 * tb["link"])
        self.assertEqual(compute_frecency([(now, "redirect", 0)], 1, now=now), 0.0)
        two = compute_frecency([(now, "bookmark", 0), (now - 10 * DAY, "reload", 0)], 2, now=now)
        self.assertAlmostEqual(two, 2 * (140 + 14) / 2)
        self.assertAlmostEqual(compute_frecency([(now, "bookmark", 31_000)], 1, now=now), 154.0)
        self.assertAlmostEqual(compute_frecency([(now, "bookmark", 0)], 1, now=now, bookmarked=True), 168.0)
        vis = [(now - i, "bookmark", 0) for i in range(30)]
        self.assertAlmostEqual(compute_frecency(vis, 30, now=now), 4200.0)  # only 10 visits sampled
        self.assertEqual(tb["import"], 0.8)
        self.assertGreater(tb["typed"], tb["suggestion"])
        self.assertAlmostEqual(compute_query_frecency(2, now - DAY, "command", now=now), 240.0)
        self.assertAlmostEqual(compute_query_frecency(2, now - DAY, "mail", now=now), 120.0)

    def test_typed_outranks_link_and_idle_recompute_ages_rows(self) -> None:
        self.visit("https://typed.example.com/", "Site", transition="typed", ts=NOW - 3600)
        self.visit("https://tlink.example.com/", "Site", transition="link", ts=NOW - 3600)
        items = self.h.suggest("t", context="command")["items"]
        urls = [i["url"] for i in items if i["kind"] == "history_url"]
        self.assertEqual(urls[0], "https://typed.example.com/")
        before = self.url_row("https://typed.example.com/")["frecency"]
        self.clock["t"] = NOW + 20 * DAY
        self.h.run_idle_maintenance(force=True)
        after = self.url_row("https://typed.example.com/")["frecency"]
        self.assertAlmostEqual(before, 100 * TRANSITION_BONUS["typed"])
        self.assertAlmostEqual(after, 50 * TRANSITION_BONUS["typed"])
        self.assertEqual(self.h.run_idle_maintenance(), [])  # at most once / 24 h

    def test_bookmarked_urls_get_bonus(self) -> None:
        self.rt.store.db.execute(
            "INSERT INTO satz_bookmarks (bookmark_id, url, domain, title) VALUES ('b1', 'https://bm.example.com/', 'bm.example.com', 'BM')"
        )
        self.rt.store.db.commit()
        self.h._bm_cache = (0.0, 0, set())
        self.visit("https://bm.example.com/", "BM", transition="bookmark")
        self.assertAlmostEqual(self.url_row("https://bm.example.com/")["frecency"], 168.0)


class SuggestTests(_HistoryBase):
    def test_inline_host_completion_thresholds(self) -> None:
        for i in range(2):
            self.visit(f"https://linky.example.com/p{i}", "Linky", ts=NOW - 100 + i)
        self.assertIsNone(self.h.suggest("lin", context="address")["inline"])  # 2 link visits, 0 typed
        self.visit("https://linky.example.com/p2", "Linky", ts=NOW - 50)
        inl = self.h.suggest("lin", context="address")["inline"]
        self.assertEqual(inl["completion"], "linky.example.com/")  # visit_count >= 3
        self.visit("https://typer.example.org/", "Typer", transition="typed")
        inl = self.h.suggest("typ", context="command")["inline"]
        self.assertEqual(inl["completion"], "typer.example.org/")
        self.assertEqual(inl["url"], "https://typer.example.org/")
        self.assertIsNotNone(inl["url_id"])
        self.assertIsNone(self.h.suggest("t", context="start")["inline"])  # never the start bar's first keystroke
        self.assertIsNone(self.h.suggest("typer org", context="address")["inline"])  # spaces never inline

    def test_inline_full_url_needs_two_typed_visits(self) -> None:
        self.visit("https://code.example.com/", "Code", transition="typed", ts=NOW - 300)
        self.visit("https://code.example.com/team/repo", "Repo", transition="typed", ts=NOW - 200)
        self.assertIsNone(self.h.suggest("code.example.com/te", context="address")["inline"])
        self.visit("https://code.example.com/team/repo", "Repo", transition="typed", ts=NOW - 100)
        inl = self.h.suggest("code.example.com/te", context="address")["inline"]
        self.assertEqual(inl["completion"], "code.example.com/team/repo")
        self.assertEqual(self.h.suggest("cod", context="address")["inline"]["completion"], "code.example.com/")

    def test_sensitive_hosts_never_inline_and_need_four_chars(self) -> None:
        for i in range(6):
            self.visit("https://www.chase.com/", "Chase Online", transition="typed", ts=NOW - 1000 + i * 10)
        self.assertEqual(self.url_row("https://www.chase.com/")["sensitive"], 1)
        for q in ("c", "ch", "cha", "chas", "chase", "chase.com"):
            self.assertIsNone(self.h.suggest(q, context="address")["inline"], q)
        self.assertEqual(self.h.suggest("cha", context="address")["items"], [])
        hit = self.h.suggest("chas", context="address")["items"]
        self.assertEqual(len(hit), 1)
        self.assertTrue(hit[0]["sensitive"])
        self.assertEqual(self.h.top()["items"], [])  # snapshot excludes sensitive while hidden
        self.h.set_settings({"hide_sensitive": False})
        self.assertEqual(len(self.h.suggest("c", context="address")["items"]), 1)
        self.assertIsNone(self.h.suggest("c", context="address")["inline"])

    def test_shift_delete_hides_from_every_surface(self) -> None:
        self.visit("https://gone.example.com/", "Gone page", transition="typed")
        self.h.record_query("gone search", "web_search")
        uid = self.url_row("https://gone.example.com/")["id"]
        qid = self.rt.store.db.execute("SELECT id FROM hist_queries").fetchone()[0]
        self.assertTrue(self.h.suggest("gon", context="command")["items"])
        self.h.hide("url", uid)
        self.h.hide("query", qid)
        for q in ("g", "gon", "gone", "gone page", "gone search", "gone.example.com/"):
            for ctx in ("command", "address", "start"):
                res = self.h.suggest(q, context=ctx)
                self.assertEqual(res["items"], [], (q, ctx))
                self.assertIsNone(res["inline"], (q, ctx))
        self.assertEqual(self.h.top()["items"], [])
        self.assertEqual(self.rt.store.db.execute("SELECT COUNT(*) FROM hist_fts").fetchone()[0], 0)
        self.visit("https://gone.example.com/", "Gone page", transition="typed", ts=NOW + 10)
        self.assertEqual(self.h.suggest("gon", context="address")["items"], [])  # user hide is sticky

    def test_sections_caps_routes_and_contexts(self) -> None:
        for i in range(10):
            self.visit(f"https://alpha{i}.example.com/", f"Alpha page {i}", transition="typed", ts=NOW - i)
        for i, route in enumerate(("web_search", "ask", "brain", "notes", "command", "mail")):
            self.h.record_query(f"alpha question {i}", route)
        res = self.h.suggest("alpha", context="command", limit=20)
        sections = [i["section"] for i in res["items"]]
        self.assertEqual(sections.count("top_hit"), 1)
        self.assertLessEqual(sections.count("queries"), 3)
        self.assertLessEqual(sections.count("pages"), 4)
        self.assertNotIn("mail", [i.get("route") for i in res["items"]])
        mail = self.h.suggest("alpha question 5", context="command", mail_context=True)
        self.assertIn("mail", [i.get("route") for i in mail["items"]])
        addr = self.h.suggest("alpha", context="address", limit=20)
        self.assertLessEqual(len(addr["items"]), 8)
        self.assertTrue(all(i.get("route") in (None, "web_search") for i in addr["items"]))
        self.h.set_settings({"suggest_queries": False})
        self.assertFalse(any(i["kind"] == "history_query" for i in self.h.suggest("alpha")["items"]))
        self.h.set_settings({"suggest_pages": False, "suggest_queries": True})
        self.assertFalse(any(i["kind"] == "history_url" for i in self.h.suggest("alpha")["items"]))
        self.assertEqual(self.h.top()["items"], [])

    def test_fts_tokens_match_ranges_and_url_prefix(self) -> None:
        self.visit("https://github.com/satz/browser/issues/12", "Crash on unlock", transition="link")
        res = self.h.suggest("hub iss", context="command")
        self.assertEqual(res["items"][0]["url"], "https://github.com/satz/browser/issues/12")
        hit = self.h.suggest("crash unl", context="command")["items"][0]
        self.assertEqual(hit["field"], "title")
        self.assertEqual(hit["match_ranges"], [[0, 5], [9, 12]])
        self.assertTrue(self.h.suggest("github.com/satz/br", context="address")["items"])
        self.assertEqual(self.h.suggest("zzzz", context="address")["items"], [])
        self.assertEqual(self.h.suggest("", context="address")["items"], [])
        self.assertLess(self.h.suggest("hub", context="address")["took_ms"], 250)


class ClearTests(_HistoryBase):
    def _seed(self) -> None:
        self.visit("https://keep.example.com/", "Keep", transition="typed", ts=NOW - 3 * DAY)
        self.visit("https://keep.example.com/", "Keep", ts=NOW - 600)
        self.visit("https://fresh.example.com/", "Fresh", ts=NOW - 300)
        self.h.record_query("old query", "web_search", ts=NOW - 3 * DAY)
        self.h.record_query("new query", "ask", ts=NOW - 60)
        self.h.record_closed_tab(tab_id="t", url="https://fresh.example.com/", title="Fresh", closed_ts=NOW - 30)

    def test_clear_last_hour_exact_window_and_orphans(self) -> None:
        self._seed()
        preview = self.h.clear_preview("hour", ["pages", "queries", "closed"])["counts"]
        self.assertEqual(preview, {"pages": 1, "visits": 2, "queries": 1, "closed": 1})
        res = self.h.clear("hour", ["pages", "queries", "closed"])
        self.assertEqual(res["removed"], {"pages": 1, "visits": 2, "queries": 1, "closed": 1})
        self.assertIsNone(self.url_row("https://fresh.example.com/"))
        keep = self.url_row("https://keep.example.com/")
        self.assertEqual((keep["visit_count"], keep["typed_count"]), (1, 1))
        self.assertAlmostEqual(keep["last_visit_ts"], NOW - 3 * DAY)
        self.assertEqual([r[0] for r in self.rt.store.db.execute("SELECT query FROM hist_queries")], ["old query"])
        self.assertEqual(self.count("hist_closed_tabs"), 0)
        self.assertFalse(self.h.clear("decade", ["pages"])["ok"])

    def test_clear_all_and_kind_selection(self) -> None:
        self._seed()
        self.h.clear("all", ["queries"])
        self.assertEqual(self.count("hist_queries"), 0)
        self.assertEqual(self.count("hist_urls"), 2)
        self.h.clear("all", ["pages", "closed"])
        self.assertEqual(self.count("hist_urls") + self.count("hist_visits") + self.count("hist_closed_tabs"), 0)
        self.assertEqual(self.rt.store.db.execute("SELECT COUNT(*) FROM hist_fts").fetchone()[0], 0)

    def test_forget_site_removes_whole_etld1(self) -> None:
        self.visit("https://docs.example.com/a", "Docs A")
        self.visit("https://www.example.com/", "Home", transition="typed")
        self.visit("https://api.example.com/v1", "API")
        self.visit("https://other.example.org/", "Other")
        self.h.record_query("example.com pricing", "web_search")
        self.h.record_query("unrelated thing", "web_search")
        self.h.record_closed_tab(tab_id="t", url="https://docs.example.com/a", title="Docs")
        res = self.h.forget_site("docs.example.com")
        self.assertEqual(res["site"], "example.com")
        self.assertEqual(res["removed"]["urls"], 3)
        self.assertEqual(res["removed"]["visits"], 3)
        self.assertEqual(res["removed"]["queries"], 1)
        self.assertEqual([r[0] for r in self.rt.store.db.execute("SELECT host FROM hist_urls")], ["other.example.org"])
        self.assertEqual(self.count("hist_closed_tabs"), 0)
        self.assertEqual(self.h.suggest("docs", context="address")["items"], [])

    def test_delete_visit_url_query_closed(self) -> None:
        self._seed()
        vid = self.rt.store.db.execute("SELECT v.id FROM hist_visits v JOIN hist_urls u ON u.id = v.url_id WHERE u.host = 'fresh.example.com'").fetchone()[0]
        self.assertEqual(self.h.delete_items("visit", [vid])["removed"], 1)
        self.assertIsNone(self.url_row("https://fresh.example.com/"))
        uid = self.url_row("https://keep.example.com/")["id"]
        self.assertEqual(self.h.delete_items("url", [uid])["removed"], 1)
        self.assertEqual(self.count("hist_visits"), 0)
        qids = [r[0] for r in self.rt.store.db.execute("SELECT id FROM hist_queries")]
        self.assertEqual(self.h.delete_items("query", qids)["removed"], 2)
        cid = self.rt.store.db.execute("SELECT id FROM hist_closed_tabs").fetchone()[0]
        self.assertEqual(self.h.delete_items("closed", [cid])["removed"], 1)
        self.assertFalse(self.h.delete_items("everything", [1])["ok"])

    def test_list_segments_search_paging_and_host_filter(self) -> None:
        for i in range(5):
            self.visit(f"https://page{i}.example.com/doc", f"Report number {i}", ts=NOW - i * 60)
        self.h.record_query("weekly report", "ask")
        page1 = self.h.list_items("pages", limit=3)
        self.assertEqual(len(page1["items"]), 3)
        page2 = self.h.list_items("pages", limit=3, before_ts=page1["next_before_ts"])
        self.assertEqual(len(page2["items"]), 2)
        self.assertIsNone(page2["next_before_ts"])
        self.assertEqual(len(self.h.list_items("pages", q="report")["items"]), 5)
        self.assertEqual(len(self.h.list_items("pages", host="page2.example.com")["items"]), 1)
        self.assertEqual(len(self.h.list_items("pages", host="example.com")["items"]), 5)
        self.assertEqual(self.h.list_items("queries", q="weekly")["items"][0]["route"], "ask")
        self.assertEqual(self.h.list_items("closed")["items"], [])


class RetentionTests(_HistoryBase):
    def _seed_old(self) -> None:
        self.visit("https://ancient.example.com/", "Ancient", ts=NOW - 120 * DAY)
        self.visit("https://bookmarked.example.com/", "Bookmarked", ts=NOW - 120 * DAY)
        self.visit("https://mixed.example.com/", "Mixed", ts=NOW - 120 * DAY)
        self.visit("https://mixed.example.com/", "Mixed", ts=NOW - DAY)
        self.h.record_query("ancient query", "web_search", ts=NOW - 120 * DAY)
        self.h.record_query("recent query", "web_search", ts=NOW - DAY)
        self.rt.store.db.execute(
            "INSERT INTO satz_bookmarks (bookmark_id, url, domain, title) VALUES ('b', 'https://bookmarked.example.com/', 'bookmarked.example.com', 'B')"
        )
        self.rt.store.db.commit()

    def test_default_90_days_keeps_bookmarks(self) -> None:
        self._seed_old()
        res = self.h.apply_retention()
        self.assertEqual(res["retention_days"], 90)
        self.assertEqual(res["visits"], 3)
        self.assertIsNone(self.url_row("https://ancient.example.com/"))
        self.assertIsNotNone(self.url_row("https://bookmarked.example.com/"))
        self.assertEqual(self.url_row("https://mixed.example.com/")["visit_count"], 1)
        self.assertEqual([r[0] for r in self.rt.store.db.execute("SELECT query FROM hist_queries")], ["recent query"])

    def test_forever_and_short_windows(self) -> None:
        self._seed_old()
        self.h.set_settings({"retention_days": 0})
        self.assertEqual(self.h.apply_retention()["visits"], 0)
        self.assertEqual(self.count("hist_visits"), 4)
        with self.assertRaises(ValueError):
            self.h.set_settings({"retention_days": 45})
        self.h.set_settings({"retention_days": 30})  # applies immediately
        self.assertEqual(self.count("hist_visits"), 1)

    def test_retention_runs_on_unlock_and_from_scheduler_even_when_learning_paused(self) -> None:
        self._seed_old()
        pid = self.rt.passwords.active_profile_id
        self.rt.passwords.lock_profile()
        self.rt.passwords.unlock_profile(profile_id=pid, pin="123456")
        self.rt._refresh_active_profile_brain()
        self.assertIsNone(self.url_row("https://ancient.example.com/"))
        self.visit("https://later.example.com/", "Later", ts=NOW - 100 * DAY)
        self.rt.set_pause_learning(True)
        from satz_scheduler import SatzBackgroundScheduler

        sched = SatzBackgroundScheduler(self.rt, power_state_provider=lambda: {"idle_seconds": 60.0, "on_ac_power": True})
        ran = sched.run_once(now=NOW)["ran"]
        self.assertIn("history_maintenance", ran)
        self.assertIsNone(self.url_row("https://later.example.com/"))


class _FakeResp:
    def __init__(self, body: str) -> None:
        self._body = body

    def text(self, errors: str = "replace") -> str:
        return self._body


class RemoteSuggestTests(_HistoryBase):
    def setUp(self) -> None:
        super().setUp()
        self.calls: list[tuple[str, dict]] = []

        def fake_fetch(url, **kw):
            self.calls.append((url, kw))
            return _FakeResp(json.dumps(["q", ["night trains europe", "night trains\u0007 map", 5]]))

        self.patch = mock.patch.object(satz_history, "safe_fetch", side_effect=fake_fetch)
        self.patch.start()
        self.h._remote_last_ts = 0.0

    def tearDown(self) -> None:
        self.patch.stop()
        super().tearDown()

    def _ok(self, q: str, **kw) -> dict:
        self.h._remote_last_ts = 0.0
        return self.h.remote_suggest(q, **kw)

    def test_off_by_default_and_every_exclusion(self) -> None:
        self.assertEqual(self._ok("night trains")["skipped"], "off")
        self.h.set_settings({"remote_suggest": True})
        cases = {
            "ni": "too_short",
            "github.com/satz": "url_like",
            "https://x.example.com": "url_like",
            "mail someone": "mail_context",
            "write to anna@example.com": "email",
            "my password is hunter22": "scrubbable",
            "token AIzaSyA1234567890abcdefghijk": "scrubbable",
            "chase.com login help": "sensitive",
        }
        for q, why in cases.items():
            self.assertEqual(self._ok(q)["skipped"], why, q)
        self.assertEqual(self._ok("night trains", mail_context=True)["skipped"], "mail_context")
        self.assertEqual(self.calls, [])
        self.rt.guest_session = True
        self.assertEqual(self._ok("night trains")["skipped"], "guest")
        self.rt.guest_session = False
        self.h.set_settings({"search_engine": "kagi"})
        self.assertEqual(self._ok("night trains")["skipped"], "unsupported_engine")
        self.assertEqual(self.calls, [])

    def test_sends_only_typed_text_no_cookies_rate_limit_cache_and_lock_clear(self) -> None:
        self.h.set_settings({"remote_suggest": True})
        res = self._ok("night trains")
        self.assertEqual(res["items"], ["night trains europe", "night trains map"])
        url, kw = self.calls[0]
        self.assertTrue(url.startswith("https://duckduckgo.com/ac/?q=night%20trains"))
        self.assertTrue(kw["require_https"])
        self.assertEqual({k.lower() for k in kw["headers"]}, {"accept", "user-agent"})
        self.assertEqual(self._ok("night trains")["cached"], True)
        self.assertEqual(len(self.calls), 1)
        self.h._remote_last_ts = time.monotonic()
        self.assertEqual(self.h.remote_suggest("sleeper cars")["skipped"], "rate_limited")
        self.assertEqual(len(self.calls), 1)
        pid = self.rt.passwords.active_profile_id
        self.rt.passwords.lock_profile()
        self.assertEqual(self._ok("night trains")["skipped"], "locked")
        self.rt.passwords.unlock_profile(profile_id=pid, pin="123456")
        self.rt._refresh_active_profile_brain()
        self.assertNotIn("cached", self._ok("night trains"))
        self.assertEqual(len(self.calls), 2)
        self.h.set_settings({"search_engine": "google"})
        self._ok("night trains")
        self.assertIn("suggestqueries.google.com", self.calls[-1][0])


class TelemetryTests(_HistoryBase):
    def test_no_url_host_title_or_query_text_in_any_payload(self) -> None:
        secrets_seen = ["zebrafinch.example.com", "Zebrafinch Secret Title", "zebra quokka query", "https://zebrafinch"]
        self.visit("https://zebrafinch.example.com/path", "Zebrafinch Secret Title", transition="typed")
        self.h.record_query("zebra quokka query", "web_search")
        for q in ("zeb", "zebra quokka", "zebrafinch.example.com/"):
            self.h.suggest(q, context="address")
            self.h.suggest(q, context="command")
        self.h.clear_preview("all", None)
        self.h.import_visits([{"url": "https://zebrafinch.example.com/imp", "title": "Zebrafinch Secret Title", "ts": NOW - 50}],
                             [{"query": "zebra quokka query", "route": "web_search", "ts": NOW - 40}], family="chromium")
        self.h.run_idle_maintenance(force=True)
        self.h.clear("all", None)
        self.h.flush_telemetry()
        batch = self.rt.telemetry.export_pending_batch(limit=1000)
        blob = json.dumps(batch).lower()
        hist_events = [e for e in batch.get("events", []) if e.get("subsystem") == "history"]
        self.assertGreaterEqual(len(hist_events), 3)
        for s in secrets_seen:
            self.assertNotIn(s.lower(), blob)
        for e in hist_events:
            for k, v in (e.get("metrics") or {}).items():
                self.assertTrue(isinstance(v, (int, float, bool)) or k in ("range", "family", "context"), (k, v))


class ToolsTests(_HistoryBase):
    def _harness(self, *, origin: str = "chat", user_msg: str = "", ephemeral: bool = False):
        from satz_web_harness import WebSearchSessionHarness

        return WebSearchSessionHarness(
            self.rt, combined_sources=[], hydrated_sources=[], used_source_ids=[], cited_web_sources=[],
            source_stats_list=[], conversation_id="conv-h", conversation_origin=origin, user_msg=user_msg,
            ephemeral=ephemeral, fence_nonce="nonceHIST01",
        )

    def test_settings_read_tool_card(self) -> None:
        h = self._harness(origin="settings", user_msg="show my history settings")
        names = {s["name"] for s in h._active_tools_spec(allow_web_tools=False)}
        self.assertTrue({"settings_get_history_settings", "settings_prepare_clear_history"} <= names)
        self.assertNotIn("history_search", names)  # Settings chat declares Settings tools only (v0.34 invariant)
        self.assertTrue(h._dispatch_tool_call("history_search", {"query": "x"})["blocked"])
        res = h._dispatch_tool_call("settings_get_history_settings", {})
        self.assertTrue(res["ok"])
        self.assertEqual(res["history_settings"]["retention_days"], 90)
        self.assertEqual(h.ui_cards[-1]["data"]["section"], "history")

    def test_history_search_fenced_private_and_sensitive_rules(self) -> None:
        self.h.clock = time.time
        self.visit("https://trains.example.com/sleeper", "Night train guide", ts=time.time())
        self.visit("https://www.chase.com/statement", "Night train fare statement", ts=time.time())
        h = self._harness(user_msg="what was that page about night trains I visited?")
        names = {s["name"] for s in h._active_tools_spec(allow_web_tools=False)}
        self.assertIn("history_search", names)
        self.assertNotIn("settings_prepare_clear_history", names)
        res = h._dispatch_tool_call("history_search", {"query": "night train"})
        self.assertTrue(res["ok"])
        self.assertEqual(res["count"], 1)
        self.assertTrue(res["results"].startswith("<<<SATZ_DATA:nonceHIST01 history_search>>>"))
        self.assertIn("trains.example.com", res["results"])
        self.assertNotIn("chase.com", res["results"])
        self.assertTrue(h.is_private_turn)
        self.assertIn("history", h.private_source_kinds)
        h2 = self._harness(user_msg="which page on chase about the night train fare did I open?")
        self.assertEqual(h2._dispatch_tool_call("history_search", {"query": "night train"})["count"], 2)
        # No history tools without a cue, in private chats or outside chat/settings.
        self.assertNotIn("history_search", {s["name"] for s in self._harness(user_msg="weather tomorrow")._active_tools_spec(allow_web_tools=False)})
        self.assertTrue(self._harness(user_msg="that page I visited", ephemeral=True)._dispatch_tool_call("history_search", {"query": "x"})["blocked"])
        self.assertTrue(self._harness(origin="shopping", user_msg="that page I visited")._dispatch_tool_call("history_search", {"query": "x"})["blocked"])
        self.assertTrue(self._harness(user_msg="clear my history")._dispatch_tool_call("settings_prepare_clear_history", {"range": "all"})["blocked"])

    def test_clear_confirm_gate_runs_only_on_confirm(self) -> None:
        from satz_tools.settings_staging import execute_confirm_gate

        self.h.clock = time.time
        self.visit("https://a.example.com/", "A", ts=time.time() - 60)
        self.h.record_query("q one", "ask")
        h = self._harness(origin="settings", user_msg="clear my history from the last hour")
        res = h._dispatch_tool_call("settings_prepare_clear_history", {"range": "hour"})
        self.assertTrue(res["confirm_required"])
        card = h.ui_cards[-1]
        self.assertEqual(card["kind"], "confirm_gate_card")
        self.assertEqual(card["data"]["counts"]["visits"], 1)
        self.assertEqual(self.count("hist_visits"), 1)
        out = execute_confirm_gate(self.rt, confirm_token=card["confirm_token"])
        self.assertTrue(out["ok"])
        self.assertEqual(out["refresh_hints"], ["history"])
        self.assertEqual(self.count("hist_visits") + self.count("hist_queries"), 0)
        self.assertFalse(execute_confirm_gate(self.rt, confirm_token=card["confirm_token"])["ok"])  # single use

    def test_registry_no_tool_writes_history_or_search_settings(self) -> None:
        from satz_tools import REGISTRY

        forbidden = ("history.enabled", "retention_days", "suggest_pages", "suggest_queries", "hide_sensitive",
                     "search_engine", "search.engine", "remote_suggest", "search.remote_suggest", "history.v1")
        for td in REGISTRY.list_tools():
            if td.mode == "read":
                continue
            blob = json.dumps({"name": td.name, "desc": td.description, "params": td.parameters}).lower()
            for tok in forbidden:
                self.assertNotIn(tok, blob, f"{td.name} must not touch {tok}")
        before = {k: v for k, v in self.rt.store.db.execute("SELECT key, value FROM satz_meta WHERE key LIKE 'history.%' OR key LIKE 'search.%'")}
        h = self._harness(origin="settings", user_msg="turn off history and switch the search engine to google")
        for spec in h._active_tools_spec(allow_web_tools=False):
            if "history" in spec["name"]:
                props = (spec.get("parameters") or {}).get("properties") or {}
                args = {k: v for k, v in {"range": "hour", "query": "x"}.items() if k in props}
                h._dispatch_tool_call(spec["name"], args)
        after = {k: v for k, v in self.rt.store.db.execute("SELECT key, value FROM satz_meta WHERE key LIKE 'history.%' OR key LIKE 'search.%'")}
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
