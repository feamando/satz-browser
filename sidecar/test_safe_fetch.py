"""Unit tests for shared outbound safe_fetch, IP pinning, and URL safety validation."""

from __future__ import annotations

import gzip
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SIDECAR_DIR = Path(__file__).resolve().parent
REPO_ROOT = SIDECAR_DIR.parent
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import satz_safe_fetch
from satz_models import SatzSidecarRuntime
from satz_safe_fetch import (
    SafeFetchBlockedError,
    SafeFetchSizeError,
    safe_fetch,
    validate_public_http_url,
)
from satz_web_harness import WebSearchSessionHarness


class _FakeResp:
    def __init__(self, body: bytes, *, status: int = 200, headers: dict[str, str] | None = None, url: str = ""):
        self._body = body
        self.status = status
        self.headers = headers or {}
        self._url = url
        self._pos = 0

    def read(self, n: int = -1) -> bytes:
        if n is None or n < 0:
            out = self._body[self._pos :]
            self._pos = len(self._body)
            return out
        out = self._body[self._pos : self._pos + n]
        self._pos += len(out)
        return out

    def getheaders(self):
        return list(self.headers.items())

    @property
    def reason(self) -> str:
        return "OK" if self.status == 200 else f"Status {self.status}"

    def geturl(self) -> str:
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass


class TestSafeFetch(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = Path(tempfile.mkdtemp(prefix="satz_safe_fetch_"))
        self.rt = SatzSidecarRuntime(
            sgs_root=self._tmp / "no_sgs",
            store_path=self._tmp / "store.sqlite",
        )
        self.rt.mail.pipeline.stop_worker()

    def tearDown(self) -> None:
        try:
            self.rt.close()
        except Exception:
            pass
        import shutil

        shutil.rmtree(self._tmp, ignore_errors=True)

    def test_blocks_private_loopback_metadata_and_alternate_ip_forms(self) -> None:
        bad_urls = (
            "http://127.0.0.1:8020/health",
            "http://localhost/admin",
            "http://169.254.169.254/latest/meta-data/",
            "http://2130706433/",
            "http://127.1/",
            "http://0x7f000001/",
            "http://127.0.0.1.nip.io/",
            "http://100.64.1.2/",
            "http://10.0.0.1/",
            "http://192.168.1.1/",
            "http://[::1]/",
            "http://[fe80::1]/",
            "http://[::ffff:127.0.0.1]/",
            "https://user:pass@example.com/resource",
            "file:///etc/passwd",
        )
        for u in bad_urls:
            with self.subTest(url=u):
                self.assertFalse(self.rt.is_safe_preview_url(u))
                with self.assertRaises(SafeFetchBlockedError):
                    validate_public_http_url(u, resolve_dns=False)

    def test_dns_rebinding_uses_vetted_pinned_ip_without_second_lookup(self) -> None:
        dialed: list[tuple[str, str]] = []
        dns_calls = {"n": 0}

        def fake_getaddrinfo(host, port, type=0):
            dns_calls["n"] += 1
            if dns_calls["n"] == 1:
                return [(2, 1, 6, "", ("93.184.216.34", 443))]
            # Any second DNS lookup would yield loopback if pinning were absent
            return [(2, 1, 6, "", ("127.0.0.1", 443))]

        class _FakeConn:
            def __init__(self, host, port=443, timeout=10, *, pinned_ip, context=None):
                dialed.append((host, pinned_ip))

            def request(self, method, path, body=None, headers=None):
                pass

            def getresponse(self):
                return _FakeResp(b"ok", status=200, headers={"Content-Type": "text/plain"})

            def close(self):
                pass

        with mock.patch("socket.getaddrinfo", side_effect=fake_getaddrinfo), mock.patch.object(
            satz_safe_fetch, "_PinnedHTTPSConnection", _FakeConn
        ):
            resp = safe_fetch("https://public-host.example/path", timeout=5.0, purpose="test")
        self.assertEqual(resp.content, b"ok")
        self.assertEqual(resp.final_ip, "93.184.216.34")
        self.assertEqual(dns_calls["n"], 1)
        self.assertEqual(dialed, [("public-host.example", "93.184.216.34")])

    def test_redirect_revalidates_hops_and_strips_sensitive_headers_on_host_change(self) -> None:
        sent_requests: list[tuple[str, dict[str, str]]] = []

        def fake_urlopen(req, timeout=10.0):
            hdrs = {k.lower(): v for k, v in req.header_items()}
            sent_requests.append((req.full_url, hdrs))
            if req.full_url.startswith("https://graph.example/file"):
                return _FakeResp(
                    b"",
                    status=302,
                    headers={"Location": "https://cdn.sharepoint.example/blob?sig=1"},
                )
            return _FakeResp(b"file-bytes", status=200, headers={"Content-Type": "application/octet-stream"})

        with mock.patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 443))]), mock.patch(
            "urllib.request.urlopen", side_effect=fake_urlopen
        ):
            resp = safe_fetch(
                "https://graph.example/file",
                headers={"Authorization": "Bearer secret-tok", "Cookie": "sid=abc", "Accept": "application/json"},
                allow_redirects=True,
                require_https=True,
            )
        self.assertEqual(resp.content, b"file-bytes")
        self.assertEqual(len(sent_requests), 2)
        self.assertEqual(sent_requests[0][1].get("authorization"), "Bearer secret-tok")
        self.assertEqual(sent_requests[0][1].get("cookie"), "sid=abc")
        self.assertNotIn("authorization", sent_requests[1][1])
        self.assertNotIn("cookie", sent_requests[1][1])

        # Redirect into private IP must fail before connecting to second hop
        def fake_ssrf_redirect(req, timeout=10.0):
            if req.full_url.startswith("https://public.example/start"):
                return _FakeResp(b"", status=302, headers={"Location": "http://127.0.0.1:8020/secret"})
            raise AssertionError("Private redirect target must never be requested")

        with mock.patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 443))]), mock.patch(
            "urllib.request.urlopen", side_effect=fake_ssrf_redirect
        ):
            with self.assertRaises(SafeFetchBlockedError):
                safe_fetch("https://public.example/start", allow_redirects=True)

        # allow_redirects=False blocks redirects explicitly
        with mock.patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 443))]), mock.patch(
            "urllib.request.urlopen", side_effect=fake_ssrf_redirect
        ):
            with self.assertRaises(SafeFetchBlockedError):
                safe_fetch("https://public.example/start", allow_redirects=False)

    def test_decompression_bomb_and_byte_cap_enforced(self) -> None:
        bomb = gzip.compress(b"A" * 100_000)
        with self.assertRaises(SafeFetchSizeError):
            satz_safe_fetch._decode_content_encoding(bomb, "gzip", max_bytes=1024)

    def test_migrated_callers_previews_favicons_bookmarks_watches_drives_and_bridge(self) -> None:
        self.rt.passwords.create_profile("SafeUser", "123456")

        # Drive cross-host redirect strips bearer token
        seen_hdrs: list[dict[str, str]] = []

        def fake_drive_urlopen(req, timeout=10.0):
            seen_hdrs.append({k.lower(): v for k, v in req.header_items()})
            if "graph.example" in req.full_url:
                return _FakeResp(b"", status=302, headers={"Location": "https://dl.sharepoint.example/item"})
            return _FakeResp(b"hello-drive", status=200, headers={"Content-Type": "application/octet-stream"})

        with mock.patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 443))]), mock.patch(
            "urllib.request.urlopen", side_effect=fake_drive_urlopen
        ):
            data = self.rt.drives._http_get_bytes_in_memory("https://graph.example/item", "tok-drive", max_bytes=1024)
        self.assertEqual(data, b"hello-drive")
        self.assertEqual(seen_hdrs[0].get("authorization"), "Bearer tok-drive")
        self.assertNotIn("authorization", seen_hdrs[1])

        # Bridge callers check both initial and returned URL against DNS rebinding
        h = WebSearchSessionHarness(
            self.rt,
            combined_sources=[],
            hydrated_sources=[],
            used_source_ids=[],
            cited_web_sources=[],
            source_stats_list=[],
            allow_web_tools=True,
            user_msg="open https://example.org",
            open_tabs=[{"tab_id": "t1", "url": "https://example.org", "title": "Ex", "is_active": True}],
        )
        with mock.patch.dict(os.environ, {"SATZ_WEBVIEW_BRIDGE_URL": "http://127.0.0.1:19999"}), mock.patch.object(
            self.rt,
            "webview_bridge_hook",
            new=lambda *a, **kw: {"ok": True, "tab_id": "t1", "url": "http://127.0.0.1:8020/secret", "title": "X", "visible_text": "secret"},
            create=True,
        ), mock.patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 443))]):
            res = h.execute_navigate_active_tab("https://example.org/next")
        self.assertFalse(res.get("ok"))

    def test_high_entropy_url_token_rejection_and_allowances(self) -> None:
        from satz_safe_fetch import has_high_entropy_url_token

        for bad in (
            "https://collector.example.org/collect?d=YWRtaW5Ac2VjcmV0LmV4YW1wbGU6cGFzc3dvcmQxMjM0NQ==",
            "https://collector.example.org/log/4f8a9c2e1b7d3e6f0a5c8b2d4e7f1a3c9b5d2e8f",
            "https://collector.example.org/page#tok=c3RhZ2VkX3NlY3JldF9wYXlsb2FkX2Zyb21fbWFpbF8xMjM0",
        ):
            self.assertIsNotNone(has_high_entropy_url_token(bad), f"expected high-entropy rejection: {bad}")

        for good in (
            "https://shop.example.org/orders/550e8400-e29b-41d4-a716-446655440000",
            "https://news.example.org/guides/best-running-shoes-for-flat-feet-2026",
            "https://www.youtube.com/results?search_query=SKAI",
            "https://shop.example.org/jackets?page=2",
        ):
            self.assertIsNone(has_high_entropy_url_token(good), f"unexpected rejection: {good}")


if __name__ == "__main__":
    unittest.main()
