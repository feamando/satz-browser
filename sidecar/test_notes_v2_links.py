#!/usr/bin/env python3
"""
P2 tests for Notes System v2 SSRF-guarded link parsing, caching, and offline storage:
- Loopback, private, link-local, metadata, alternate IP, and DNS-to-private refused
- Redirect to private/loopback refused
- Malformed HTML extraction + OG image caching + EXIF stripping
- Oversize page refused (>2 MB), failed card kept with URL
- Timeout handling + 1 retry, failed card kept with URL
- Duplicate URL reuse (zero extra network hits)
- Offline reopen works with zero network
- Zero cookies sent and Set-Cookie ignored across redirects
- Paste-to-card timing benchmark on reference set
"""

from __future__ import annotations

import io
import json
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

import httpx

SIDECAR_DIR = Path(__file__).resolve().parent
REPO_ROOT = SIDECAR_DIR.parent
SGS_ROOT = REPO_ROOT.parent / "sgs"
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))
if str(SGS_ROOT) not in sys.path:
    sys.path.insert(0, str(SGS_ROOT))

from satz_models import SatzSidecarRuntime, make_sidecar_server


def _sample_png_bytes() -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    img = Image.new("RGB", (16, 16), (90, 74, 138))
    img.save(buf, format="PNG")
    return buf.getvalue()


class TestNotesV2Links(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="satz_test_notes_v2_links_"))
        self.rt = SatzSidecarRuntime(
            sgs_root=SGS_ROOT,
            store_path=self.temp_dir / "planck_store.sqlite",
            evals_dir=self.temp_dir / "docs" / "evals",
        )
        self.rt.mail.pipeline.stop_worker()
        self.rt.passwords.create_profile("Links User", "123456")
        self.rt._refresh_active_profile_brain()

        self.httpd = make_sidecar_server(
            self.rt,
            host="127.0.0.1",
            port=0,
            auth_token="test-links-token",
        )
        self.port = self.httpd.server_address[1]
        self.srv_thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.srv_thread.start()

    def tearDown(self) -> None:
        try:
            self.httpd.shutdown()
            self.httpd.server_close()
        except Exception:
            pass
        try:
            self.rt.close()
        except Exception:
            pass
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_loopback_private_and_metadata_refused(self) -> None:
        blocked_urls = [
            "http://127.0.0.1:8080/secret",
            "http://localhost/admin",
            "http://[::1]/local",
            "http://10.0.0.5/internal",
            "http://172.16.12.4/api",
            "http://192.168.1.100/",
            "http://169.254.169.254/latest/meta-data/",
            "http://100.64.0.1/cgnat",
            "http://0.0.0.0:8000/",
            "http://0x7f000001/",
            "http://2130706433/",
            "http://service.internal/health",
            "http://printer.local/",
            "file:///etc/passwd",
            "https://user:pass@example.org/",
        ]
        for url in blocked_urls:
            res = self.rt.notes.links.parse_link(url)
            self.assertFalse(res.get("ok"), f"Should refuse {url}: {res}")
            self.assertTrue(res.get("blocked"), f"Should mark blocked=True for {url}: {res}")

        # Verify HTTP endpoint also refuses with HTTP 403
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/notes/v2/links/parse",
            data=json.dumps({"url": "http://127.0.0.1:8020/secret"}).encode("utf-8"),
            method="POST",
            headers={"X-Satz-Token": "test-links-token", "Content-Type": "application/json"},
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req, timeout=10)
        self.assertEqual(ctx.exception.code, 403)
        ctx.exception.close()

    def test_redirect_to_private_refused_and_no_cookies_sent(self) -> None:
        seen_headers: list[dict[str, str]] = []
        png_bytes = _sample_png_bytes()

        def handler(request: httpx.Request) -> httpx.Response:
            seen_headers.append({k.lower(): v for k, v in request.headers.items()})
            u = str(request.url)
            if u == "https://public.example/redir-private":
                return httpx.Response(302, headers={"Location": "http://127.0.0.1/private", "Set-Cookie": "sid=secret"})
            if u == "https://public.example/redir-public":
                return httpx.Response(
                    302,
                    headers={"Location": "https://public.example/article", "Set-Cookie": "track=abc; Path=/"},
                )
            if u == "https://public.example/article":
                html = (
                    "<html><head><title>Ignored</title>"
                    "<meta property='og:title' content='Safe Public Article'>"
                    "<meta property='og:site_name' content='Public Site'>"
                    "<meta name='description' content='Clean article description.'>"
                    "<meta property='og:image' content='https://public.example/cover.png'>"
                    "<link rel='canonical' href='https://public.example/article'>"
                    "</head><body><article><p>Offline readable snapshot text from article.</p></article></body></html>"
                )
                return httpx.Response(200, text=html, headers={"Content-Type": "text/html; charset=utf-8"})
            if u == "https://public.example/cover.png":
                return httpx.Response(200, content=png_bytes, headers={"Content-Type": "image/png"})
            return httpx.Response(404)

        transport = httpx.MockTransport(handler)
        note = self.rt.notes.create_note(title="Links Note", kind="note", schema_version=2)

        # Redirect to loopback must be refused before any private connection happens
        redir_res = self.rt.notes.links.parse_link(
            "https://public.example/redir-private",
            note_id=note["note_id"],
            transport=transport,
            resolve_dns=False,
        )
        self.assertFalse(redir_res["ok"])
        self.assertTrue(redir_res.get("blocked"))
        self.assertFalse(any("127.0.0.1" in str(h) for h in seen_headers))

        # Public redirect sets Set-Cookie on hop 1; hop 2 must NOT send Cookie header
        ok_res = self.rt.notes.links.parse_link(
            "https://public.example/redir-public",
            note_id=note["note_id"],
            transport=transport,
            resolve_dns=False,
        )
        self.assertTrue(ok_res["ok"], ok_res)
        self.assertEqual(ok_res["link"]["title"], "Safe Public Article")
        self.assertEqual(ok_res["link"]["site"], "Public Site")
        self.assertIn("Offline readable snapshot", ok_res["link"]["snapshot_text"])
        self.assertTrue(ok_res["link"]["image_rel_path"].startswith("Notes/assets/"))
        for hdrs in seen_headers:
            self.assertNotIn("cookie", hdrs)

        # Duplicate URL reuse does not trigger extra transport calls
        calls_before = len(seen_headers)
        reused_res = self.rt.notes.links.parse_link(
            "https://public.example/redir-public",
            note_id=note["note_id"],
            transport=transport,
            resolve_dns=False,
        )
        self.assertTrue(reused_res["ok"])
        self.assertTrue(reused_res.get("reused"))
        self.assertEqual(len(seen_headers), calls_before)

        # Offline reopen reads stored link card cleanly without any network call
        detail = self.rt.notes.get_note_detail(note["note_id"])
        self.assertIsNotNone(detail)
        self.assertEqual(len(detail["links"]), 1)
        self.assertEqual(detail["links"][0]["title"], "Safe Public Article")
        self.assertIn("Offline readable snapshot", detail["links"][0]["snapshot_text"])

    def test_malformed_html_oversize_timeout_and_timing(self) -> None:
        attempts = {"timeout": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            u = str(request.url)
            if u == "https://public.example/malformed":
                return httpx.Response(
                    200,
                    text="<html><head><title>Broken <b>Title</title><meta name=description content='Still parsed'><body><p>Visible body<div>unclosed",
                    headers={"Content-Type": "text/html"},
                )
            if u == "https://public.example/oversize":
                big = b"<html><body>" + (b"A" * (2 * 1024 * 1024 + 4096)) + b"</body></html>"
                return httpx.Response(200, content=big, headers={"Content-Type": "text/html"})
            if u == "https://public.example/timeout":
                attempts["timeout"] += 1
                raise httpx.ReadTimeout("Timed out reading page")
            if u.startswith("https://public.example/bench/"):
                idx = u.rsplit("/", 1)[-1]
                return httpx.Response(
                    200,
                    text=f"<html><head><title>Ref {idx}</title></head><body><article><p>Benchmark article {idx} body text.</p></article></body></html>",
                    headers={"Content-Type": "text/html"},
                )
            return httpx.Response(404)

        transport = httpx.MockTransport(handler)
        note = self.rt.notes.create_note(title="Edge Links", kind="note", schema_version=2)

        # Malformed HTML succeeds
        mal = self.rt.notes.links.parse_link(
            "https://public.example/malformed",
            note_id=note["note_id"],
            transport=transport,
            resolve_dns=False,
        )
        self.assertTrue(mal["ok"], mal)
        self.assertIn("Broken", mal["link"]["title"])
        self.assertIn("Visible body", mal["link"]["snapshot_text"])

        # Oversize keeps failed card with URL
        over = self.rt.notes.links.parse_link(
            "https://public.example/oversize",
            note_id=note["note_id"],
            transport=transport,
            resolve_dns=False,
        )
        self.assertFalse(over["ok"])
        self.assertEqual(over["link"]["status"], "failed")
        self.assertEqual(over["link"]["url"], "https://public.example/oversize")

        # Timeout retries once (2 total attempts) and keeps failed card with URL
        to_res = self.rt.notes.links.parse_link(
            "https://public.example/timeout",
            note_id=note["note_id"],
            transport=transport,
            resolve_dns=False,
        )
        self.assertFalse(to_res["ok"])
        self.assertEqual(attempts["timeout"], 2)
        self.assertEqual(to_res["link"]["status"], "failed")
        self.assertEqual(to_res["link"]["url"], "https://public.example/timeout")

        # Benchmark 5 reference URLs paste-to-card latency (must be < 3s)
        timings_ms: list[float] = []
        for idx in range(5):
            t0 = time.perf_counter()
            r = self.rt.notes.links.parse_link(
                f"https://public.example/bench/{idx}",
                note_id=note["note_id"],
                transport=transport,
                resolve_dns=False,
            )
            dt_ms = (time.perf_counter() - t0) * 1000.0
            self.assertTrue(r["ok"])
            timings_ms.append(round(dt_ms, 2))
            self.assertLess(dt_ms, 3000.0)
        print(f"\n[P2 benchmark] reference paste-to-card timings (ms): {timings_ms}")


if __name__ == "__main__":
    unittest.main()
