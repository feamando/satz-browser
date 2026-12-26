#!/usr/bin/env python3
"""v0.42 `ob.import` bookmark parser tests (v1.md §2.4, M6). Synthetic fixtures only, temp dirs only."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

SIDECAR_DIR = Path(__file__).resolve().parent
FIXTURE_DIR = SIDECAR_DIR.parent / "scripts" / "fixtures" / "onboarding_v2"
for p in (SIDECAR_DIR, FIXTURE_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
os.environ.setdefault("SATZ_MEMORY_KEYRING", "1")

import bookmark_fixtures_v2 as generate_fixtures  # noqa: E402  (unique name: history_v1 also has generate_fixtures)
import satz_bookmark_import as sbi  # noqa: E402
from satz_browser_sources import detect_browser_sources, password_export_guides  # noqa: E402

EXPECTED = {
    ("https://quillmoor.example/daily", ()),
    ("https://tessaract.example/board", ("Work",)),
    ("https://docs.brindle.example/api", ("Work", "Docs")),
    ("https://saffron-salt.example/soup?x=1&y=2", ("Recipes",)),
}


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


class BookmarkParserTests(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Path(tempfile.mkdtemp(prefix="satz_bm_home_")).resolve()
        self.fx = generate_fixtures.build_all(self.home)

    def tearDown(self) -> None:
        shutil.rmtree(self.home, ignore_errors=True)

    def _parse_tracking_temp(self, path: Path, **kw):
        made: list[str] = []
        real = tempfile.mkdtemp

        def _rec(*a, **k):
            d = real(*a, **k)
            made.append(d)
            return d

        with mock.patch.object(sbi.tempfile, "mkdtemp", side_effect=_rec):
            res = sbi.parse_bookmarks_file(path, **kw)
        return res, made

    def test_every_format_parses_same_items_source_unchanged_and_temp_deleted(self) -> None:
        for kind, path in self.fx.items():
            with self.subTest(kind=kind):
                before = _sha(path)
                mtime = path.stat().st_mtime_ns
                res, made = self._parse_tracking_temp(path)
                self.assertTrue(res["ok"], res)
                self.assertEqual(res["kind"], kind)
                got = {(i["url"], tuple(i["folder_path"])) for i in res["items"]}
                self.assertEqual(got, EXPECTED)
                self.assertEqual(res["count"], generate_fixtures.UNIQUE_COUNT)
                self.assertEqual(res["skipped"], 1)  # the javascript: bookmarklet
                self.assertTrue(res["has_folders"])
                self.assertEqual(_sha(path), before, "source must never change")
                self.assertEqual(path.stat().st_mtime_ns, mtime)
                self.assertEqual(len(made), 1)
                self.assertFalse(Path(made[0]).exists(), "temp copy must be deleted")
                titles = {i["title"] for i in res["items"]}
                self.assertIn("Saffron & Salt", titles)

    def test_parse_is_idempotent_and_kind_mismatch_rejected(self) -> None:
        a = sbi.parse_bookmarks_file(self.fx["chromium"])
        b = sbi.parse_bookmarks_file(self.fx["chromium"])
        self.assertEqual(a["items"], b["items"])
        bad = sbi.parse_bookmarks_file(self.fx["chromium"], kind="firefox")
        self.assertFalse(bad["ok"])

    def test_firefox_tag_folders_are_not_bookmarks_and_wal_free_copy(self) -> None:
        res = sbi.parse_bookmarks_file(self.fx["firefox"])
        self.assertNotIn("fixture-tag", json.dumps(res))
        self.assertFalse(Path(str(self.fx["firefox"]) + "-wal").exists())

    def test_credential_stores_and_unknown_files_refused(self) -> None:
        for name in ("Login Data", "logins.json", "key4.db", "Cookies", "Local State"):
            p = self.home / name
            p.write_text("{}", encoding="utf-8")
            res = sbi.parse_bookmarks_file(p)
            self.assertFalse(res["ok"], name)
            self.assertIn("refused", res["error"])
        txt = self.home / "notes.txt"
        txt.write_text("hello", encoding="utf-8")
        self.assertEqual(sbi.parse_bookmarks_file(txt)["error"], "unsupported file")
        self.assertEqual(sbi.parse_bookmarks_file(self.home / "missing.html")["error"], "file not found")
        garbage = self.home / "junk.json"
        garbage.write_text("{not json", encoding="utf-8")
        self.assertFalse(sbi.parse_bookmarks_file(garbage)["ok"])

    def test_unreadable_source_reports_picker(self) -> None:
        with mock.patch.object(sbi, "is_readable", return_value=False):
            res = sbi.parse_bookmarks_file(self.fx["safari"])
        self.assertEqual(res, {"ok": False, "error": "not_readable", "needs_picker": True})

    def test_sources_macos_and_windows_and_parse_by_source_id(self) -> None:
        mac = sbi.list_bookmark_import_sources(home=str(self.home), platform="darwin")
        by_browser = {s["browser"]: s for s in mac}
        self.assertEqual(set(by_browser), {"chrome", "firefox", "safari"})
        self.assertTrue(all(s["readable"] for s in mac))
        self.assertNotIn(str(self.home), json.dumps(mac), "sources payload carries no paths")
        res = sbi.parse_from_request({"source_id": by_browser["chrome"]["id"]}, home=str(self.home), platform="darwin")
        self.assertTrue(res["ok"])
        self.assertEqual(res["default_folder"]["i18n_key"], "onboard.import.from_browser")
        self.assertEqual(sbi.parse_from_request({"source_id": "nope"}, home=str(self.home))["error"], "unknown source")
        # Windows layout (LOCALAPPDATA / APPDATA injected; no real profile is touched).
        win = self.home / "win"
        local, roaming = win / "Local", win / "Roaming"
        dst = local / "Google/Chrome/User Data/Default/Bookmarks"
        dst.parent.mkdir(parents=True)
        shutil.copyfile(self.fx["chromium"], dst)
        ff = roaming / "Mozilla/Firefox/Profiles/zz.default/places.sqlite"
        ff.parent.mkdir(parents=True)
        shutil.copyfile(self.fx["firefox"], ff)
        env = {"LOCALAPPDATA": str(local), "APPDATA": str(roaming)}
        ws = sbi.list_bookmark_import_sources(home=str(win), platform="win32", env=env)
        self.assertEqual({s["browser"] for s in ws}, {"chrome", "firefox"})
        srcs = detect_browser_sources(home=str(win), platform="win32", env=env)
        self.assertTrue(all(s.get("logins_export_hint", "").startswith("onboard.import.pw_guide.") for s in srcs))

    def test_password_guides_are_keys_only(self) -> None:
        guides = password_export_guides(home=str(self.home), platform="darwin")
        self.assertEqual([g["browser"] for g in guides], ["chrome", "firefox", "safari", "other"])
        blob = json.dumps(guides)
        self.assertNotIn(str(self.home), blob)
        self.assertNotIn("Fixture Person", blob)
        for g in guides:
            self.assertTrue(g["i18n_key"].startswith("onboard.import.pw_guide."))
            self.assertIn(g["csv_format"], ("chrome", "firefox", "safari", "auto"))


class BookmarkRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        from satz_models import SatzSidecarRuntime, make_sidecar_server

        self.tmp = Path(tempfile.mkdtemp(prefix="satz_bm_route_")).resolve()
        self.fx = generate_fixtures.build_all(self.tmp / "home")
        self.rt = SatzSidecarRuntime(
            sgs_root=SIDECAR_DIR.parent.parent / "sgs", store_path=self.tmp / "store.sqlite", start_background_workers=False
        )
        self.rt.mail.pipeline.stop_worker()
        self.srv = make_sidecar_server(self.rt, host="127.0.0.1", port=0, auth_token="tok-bm")
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()
        try:
            self.rt.close()
        except Exception:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def call(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(body).encode() if body is not None else None,
            headers={"X-Satz-Token": "tok-bm", "Content-Type": "application/json"},
            method=method,
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode())

    def test_parse_route_locked_guest_and_unlocked(self) -> None:
        body = {"path": str(self.fx["html"]), "kind": "html"}
        code, res = self.call("POST", "/bookmarks/import/parse", body)
        self.assertEqual(code, 403)
        self.assertEqual(res["reason"], "locked")
        self.assertEqual(self.call("GET", "/bookmarks/import/sources")[0], 403)
        self.rt.passwords.create_profile("Bookmark Tester", "123456")
        self.rt._refresh_active_profile_brain()
        self.rt.guest_session = True
        self.assertEqual(self.call("POST", "/bookmarks/import/parse", body)[1]["reason"], "guest")
        self.rt.guest_session = False
        code, res = self.call("POST", "/bookmarks/import/parse", body)
        self.assertEqual(code, 200, res)
        self.assertEqual(res["count"], generate_fixtures.UNIQUE_COUNT)
        self.assertEqual(res["default_folder"]["i18n_key"], "onboard.import.from_file")
        code, res = self.call("POST", "/bookmarks/import/parse", {"path": str(self.tmp / "home" / "Login Data")})
        self.assertEqual(code, 400)
        import satz_browser_sources as sbs

        fake_home = str(self.tmp / "home")
        real_detect = sbs.detect_browser_sources
        with mock.patch.object(sbs, "detect_browser_sources", lambda **kw: real_detect(home=fake_home, platform="darwin")):
            code, res = self.call("GET", "/passwords/import/guide")
        self.assertEqual(code, 200)
        self.assertEqual([g["browser"] for g in res["guides"]], ["chrome", "firefox", "safari", "other"])
        self.assertEqual(res["guides"][-1]["browser"], "other")


if __name__ == "__main__":
    unittest.main()
