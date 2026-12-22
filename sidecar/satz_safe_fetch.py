"""Shared outbound HTTP fetch helper with strict public-IP validation and connect-time IP pinning."""

from __future__ import annotations

import gzip
import http.client
import io
import ipaddress
import math
import re
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import dataclass, field
from email.message import Message
from typing import Any

from satz_providers import _BLOCKED_HOSTS, _is_blocked_ip


_ORIG_URLOPEN = urllib.request.urlopen
_SENSITIVE_REDIRECT_HEADERS = frozenset({"authorization", "cookie", "proxy-authorization"})
_REDIRECT_CODES = frozenset({301, 302, 303, 307, 308})
_DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_BLOCKED_HOST_SUFFIXES = (
    ".localhost",
    ".local",
    ".internal",
    ".lan",
    ".home.arpa",
    ".arpa",
    ".nip.io",
    ".sslip.io",
    ".xip.io",
    ".localtest.me",
    ".lvh.me",
    ".vcap.me",
)


class SafeFetchBlockedError(ValueError):
    """Raised when an outbound URL, redirect target, or resolved IP violates public-network checks."""


class SafeFetchSizeError(ValueError):
    """Raised when an outbound response exceeds the configured decoded byte limit."""


@dataclass
class SafeFetchResponse:
    url: str
    status: int
    headers: dict[str, str]
    content: bytes
    final_ip: str = ""
    redirects: list[str] = field(default_factory=list)
    truncated: bool = False
    _lower_headers: dict[str, str] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._lower_headers = {str(k).lower(): str(v) for k, v in (self.headers or {}).items()}

    def geturl(self) -> str:
        return self.url

    def header(self, name: str, default: str = "") -> str:
        return self._lower_headers.get(str(name or "").lower(), default)

    @property
    def content_type(self) -> str:
        return self.header("content-type", "")

    @property
    def charset(self) -> str:
        ct = self.content_type
        m = re.search(r"charset\s*=\s*[\"']?([A-Za-z0-9._-]+)", ct, re.I)
        return m.group(1).strip() if m else "utf-8"

    def text(self, errors: str = "replace") -> str:
        return self.content.decode(self.charset, errors=errors)


def is_blocked_hostname(host: str) -> bool:
    h = (host or "").strip().lower().rstrip(".").strip("[]")
    if not h or h in _BLOCKED_HOSTS:
        return True
    if any(c.isspace() or c in "@/\\" for c in h):
        return True
    if h.endswith(_BLOCKED_HOST_SUFFIXES):
        return True
    try:
        return _is_blocked_ip(ipaddress.ip_address(h))
    except ValueError:
        pass
    try:
        packed = socket.inet_aton(h)
        return _is_blocked_ip(ipaddress.IPv4Address(packed))
    except OSError:
        pass
    if h.isdigit():
        try:
            n = int(h, 10)
            if 0 <= n <= 0xFFFFFFFF:
                return _is_blocked_ip(ipaddress.IPv4Address(n))
        except Exception:
            return True
    return "." not in h


def validate_public_http_url(
    raw_url: str,
    *,
    require_https: bool = False,
    resolve_dns: bool = True,
) -> tuple[str, list[str]]:
    """
    Validates that `raw_url` is a public HTTP(S) URL with no credentials or private/special host,
    and optionally resolves all A/AAAA addresses verifying every resolved IP is public.
    Returns `(cleaned_url, vetted_ips)`.
    """
    u = str(raw_url or "").strip()
    if not u:
        raise SafeFetchBlockedError("URL is empty")
    try:
        parsed = urllib.parse.urlsplit(u)
    except Exception as exc:
        raise SafeFetchBlockedError("Invalid URL syntax") from exc
    scheme = parsed.scheme.lower()
    allowed_schemes = ("https",) if require_https else ("http", "https")
    if scheme not in allowed_schemes or not parsed.netloc:
        raise SafeFetchBlockedError(f"Unsupported URL scheme: {scheme or 'none'}")
    if parsed.username or parsed.password:
        raise SafeFetchBlockedError("Embedded credentials in URL are not allowed")
    host = (parsed.hostname or "").strip().lower().rstrip(".").strip("[]")
    if is_blocked_hostname(host):
        raise SafeFetchBlockedError(f"Blocked host: {host or u}")
    try:
        port = parsed.port
    except ValueError as exc:
        raise SafeFetchBlockedError("Invalid URL port") from exc

    vetted_ips: list[str] = []
    if resolve_dns:
        try:
            infos = socket.getaddrinfo(host, port or None, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise SafeFetchBlockedError(f"Could not resolve host {host}: {exc}") from exc
        seen: set[str] = set()
        for info in infos:
            if not info or not info[4]:
                continue
            raw_addr = str(info[4][0]).split("%", 1)[0]
            try:
                ip = ipaddress.ip_address(raw_addr)
            except ValueError as exc:
                raise SafeFetchBlockedError(f"Invalid resolved IP for {host}: {raw_addr}") from exc
            if _is_blocked_ip(ip):
                raise SafeFetchBlockedError(f"Host {host} resolves to blocked IP {raw_addr}")
            clean_ip = str(ip)
            if clean_ip not in seen:
                seen.add(clean_ip)
                vetted_ips.append(clean_ip)
        if not vetted_ips:
            raise SafeFetchBlockedError(f"Host {host} resolved to no addresses")
    return u, vetted_ips


_DASHED_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)


def _shannon_entropy(text: str) -> float:
    if not text:
        return 0.0
    n = len(text)
    counts: dict[str, int] = {}
    for ch in text:
        counts[ch] = counts.get(ch, 0) + 1
    return -sum((c / n) * math.log2(c / n) for c in counts.values())


def _is_natural_slug(token: str) -> bool:
    for sep in ("-", "_"):
        if token.count(sep) >= 2:
            parts = [p for p in token.split(sep) if p]
            if (
                len(parts) >= 3
                and len(token) < 200
                and all(re.match(r"^[A-Za-z0-9]{1,24}$", p) for p in parts)
                and sum(1 for p in parts if p.isalpha() and len(p) >= 2) >= max(2, len(parts) // 2)
            ):
                # Mixed case + numbers mixed inside individual segments still looks encoded
                mixed_segments = sum(
                    1
                    for p in parts
                    if any(c.isdigit() for c in p) and any(c.isupper() for c in p) and any(c.islower() for c in p)
                )
                if mixed_segments == 0:
                    return True
    return False


def has_high_entropy_url_token(raw_url: str) -> str | None:
    """
    Detects path segments, query parameters, or fragments containing long high-entropy
    or encoded payloads suitable for covert outbound exfiltration.
    Returns a concise reason string if flagged, or `None` when the URL looks normal.
    """
    u = str(raw_url or "").strip()
    if not u:
        return None
    try:
        parsed = urllib.parse.urlsplit(u)
    except Exception:
        return "invalid URL syntax"

    candidates: list[str] = []
    for seg in (parsed.path or "").split("/"):
        if seg:
            candidates.append(seg)
    if parsed.query:
        for _k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True):
            if v:
                candidates.append(v)
        for part in re.split(r"[&=]", parsed.query):
            if part:
                candidates.append(part)
    if parsed.fragment:
        for part in re.split(r"[&=/]", parsed.fragment):
            if part:
                candidates.append(part)

    for raw_tok in candidates:
        for tok in (raw_tok, urllib.parse.unquote(raw_tok)):
            t = tok.strip()
            if len(t) < 32 or _DASHED_UUID_RE.match(t) or _is_natural_slug(t):
                continue
            if re.match(r"^[0-9a-fA-F]+$", t):
                if len(set(t.lower())) >= 8 and _shannon_entropy(t.lower()) >= 3.2:
                    return "high-entropy hex token"
                continue
            has_ws = any(c.isspace() for c in t)
            if not has_ws:
                ent = _shannon_entropy(t)
                has_digit = any(c.isdigit() for c in t)
                has_upper = any(c.isupper() for c in t)
                has_lower = any(c.islower() for c in t)
                if len(t) >= 36 and ent >= 3.85 and (has_digit or t.endswith("=") or (has_upper and has_lower)):
                    return "high-entropy URL token"
                if len(t) >= 48 and ent >= 4.0:
                    return "high-entropy URL token"
            if len(t) >= 180:
                return "oversized URL payload"
    return None


def is_safe_public_url(
    raw_url: str,
    *,
    require_https: bool = False,
    resolve_dns: bool = False,
) -> bool:
    try:
        validate_public_http_url(raw_url, require_https=require_https, resolve_dns=resolve_dns)
        return True
    except SafeFetchBlockedError:
        return False


def _using_patched_urlopen() -> bool:
    cur = urllib.request.urlopen
    return cur is not _ORIG_URLOPEN or getattr(cur, "__module__", "") != "urllib.request"


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(
        self,
        host: str,
        port: int | None = None,
        timeout: float | None = None,
        *,
        pinned_ip: str,
    ) -> None:
        super().__init__(host, port=port, timeout=timeout)
        self._pinned_ip = pinned_ip

    def connect(self) -> None:
        self.sock = socket.create_connection((self._pinned_ip, self.port), self.timeout, self.source_address)
        try:
            self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(
        self,
        host: str,
        port: int | None = None,
        timeout: float | None = None,
        *,
        pinned_ip: str,
        context: ssl.SSLContext | None = None,
    ) -> None:
        super().__init__(host, port=port, timeout=timeout, context=context)
        self._pinned_ip = pinned_ip

    def connect(self) -> None:
        raw_sock = socket.create_connection((self._pinned_ip, self.port), self.timeout, self.source_address)
        try:
            raw_sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        try:
            server_hostname = self._tunnel_host if getattr(self, "_tunnel_host", None) else self.host
            self.sock = self._context.wrap_socket(raw_sock, server_hostname=server_hostname)
        except Exception:
            try:
                raw_sock.close()
            except Exception:
                pass
            raise


def _read_bounded_stream(reader: Any, max_bytes: int, deadline: float) -> tuple[bytes, bool]:
    cap = max(1, int(max_bytes))
    buf = io.BytesIO()
    total = 0
    truncated = False
    chunk_sz = min(65_536, max(1024, cap))
    try:
        while total < cap:
            if time.monotonic() > deadline:
                raise TimeoutError("safe_fetch read deadline exceeded")
            want = min(chunk_sz, cap - total)
            chunk = reader.read(want)
            if not chunk:
                break
            buf.write(chunk)
            total += len(chunk)
        if total >= cap:
            extra = reader.read(1)
            if extra:
                truncated = True
        return buf.getvalue(), truncated
    finally:
        buf.close()


def _decode_content_encoding(raw: bytes, encoding_hdr: str, max_bytes: int) -> bytes:
    enc = (encoding_hdr or "").strip().lower()
    if not enc or enc == "identity":
        return raw
    if enc == "gzip":
        dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
    elif enc == "deflate":
        dec = zlib.decompressobj()
    else:
        return raw
    out = dec.decompress(raw, max_bytes + 1)
    if len(out) > max_bytes or dec.unconsumed_tail:
        raise SafeFetchSizeError("Decompressed response exceeds max_bytes limit")
    return out


def _single_hop_pinned(
    url: str,
    *,
    method: str,
    data: bytes | None,
    headers: dict[str, str],
    vetted_ips: list[str],
    max_bytes: int,
    deadline: float,
) -> tuple[int, str, dict[str, str], bytes, str, bool]:
    parsed = urllib.parse.urlsplit(url)
    scheme = parsed.scheme.lower()
    orig_host = parsed.hostname or ""
    default_port = 443 if scheme == "https" else 80
    port = parsed.port or default_port
    req_path = urllib.parse.urlunsplit(("", "", parsed.path or "/", parsed.query, ""))

    send_headers = {str(k): str(v) for k, v in (headers or {}).items()}
    has_ae = any(k.lower() == "accept-encoding" for k in send_headers)
    if not has_ae:
        send_headers["Accept-Encoding"] = "identity"
    has_ua = any(k.lower() == "user-agent" for k in send_headers)
    if not has_ua:
        send_headers["User-Agent"] = _DEFAULT_USER_AGENT
    host_hdr = f"[{orig_host}]" if ":" in orig_host else orig_host
    if parsed.port is not None:
        host_hdr = f"{host_hdr}:{parsed.port}"
    send_headers.setdefault("Host", host_hdr)
    send_headers.setdefault("Connection", "close")

    last_err: Exception | None = None
    ssl_ctx = ssl.create_default_context() if scheme == "https" else None
    for pinned_ip in vetted_ips:
        rem = deadline - time.monotonic()
        if rem <= 0:
            raise TimeoutError("safe_fetch timeout exceeded")
        conn: http.client.HTTPConnection | None = None
        try:
            if scheme == "https":
                conn = _PinnedHTTPSConnection(orig_host, port=port, timeout=rem, pinned_ip=pinned_ip, context=ssl_ctx)
            else:
                conn = _PinnedHTTPConnection(orig_host, port=port, timeout=rem, pinned_ip=pinned_ip)
            conn.request(method.upper(), req_path, body=data, headers=send_headers)
            resp = conn.getresponse()
            hdr_dict = {str(k): str(v) for k, v in resp.getheaders()}
            status = int(resp.status)
            reason = str(resp.reason or "")
            if status in _REDIRECT_CODES or status == 304 or status >= 400:
                err_cap = min(8192, max_bytes)
                raw_body, truncated = _read_bounded_stream(resp, err_cap, deadline)
            else:
                raw_body, truncated = _read_bounded_stream(resp, max_bytes, deadline)
                raw_body = _decode_content_encoding(raw_body, hdr_dict.get("Content-Encoding", ""), max_bytes)
            return status, reason, hdr_dict, raw_body, pinned_ip, truncated
        except OSError as exc:
            last_err = exc
            continue
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
    if last_err is not None:
        raise last_err
    raise OSError(f"No reachable vetted IPs for {orig_host}")


def _single_hop_mocked_urlopen(
    url: str,
    *,
    method: str,
    data: bytes | None,
    headers: dict[str, str],
    max_bytes: int,
    deadline: float,
) -> tuple[int, str, dict[str, str], bytes, str, bool]:
    rem = max(0.05, deadline - time.monotonic())
    send_headers = dict(headers or {})
    if not any(k.lower() == "user-agent" for k in send_headers):
        send_headers["User-Agent"] = _DEFAULT_USER_AGENT
    req = urllib.request.Request(url, data=data, headers=send_headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=rem) as resp:
            hdr_obj = getattr(resp, "headers", None)
            hdr_dict = {str(k): str(v) for k, v in hdr_obj.items()} if hdr_obj is not None else {}
            status = int(getattr(resp, "status", 200) or 200)
            raw = resp.read(max_bytes)
            return status, "OK", hdr_dict, raw, "", False
    except urllib.error.HTTPError as he:
        hdr_dict = {str(k): str(v) for k, v in he.headers.items()} if he.headers is not None else {}
        err_bytes = b""
        try:
            err_bytes = he.read(min(8192, max_bytes))
        except Exception:
            pass
        return int(he.code), str(getattr(he, "reason", "") or ""), hdr_dict, err_bytes, "", False


def _origin_key(url: str) -> tuple[str, str, int]:
    p = urllib.parse.urlsplit(url)
    s = p.scheme.lower()
    h = (p.hostname or "").lower().rstrip(".")
    port = p.port or (443 if s == "https" else 80)
    return s, h, port


def safe_fetch(
    url: str,
    *,
    method: str = "GET",
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
    max_bytes: int = 2_000_000,
    timeout: float = 10.0,
    allow_redirects: bool = True,
    max_redirects: int = 5,
    require_https: bool = False,
    resolve_dns: bool = True,
    purpose: str = "generic",
    raise_on_http_error: bool = True,
) -> SafeFetchResponse:
    """
    Executes an SSRF-safe outbound HTTP(S) request:
    - Validates public HTTP(S) URL and resolves DNS before connecting (unless `resolve_dns=False`).
    - Pins TCP connections to the vetted IP address while preserving SNI and `Host`.
    - Validates every redirect hop individually; strips `Authorization` and `Cookie` on host/scheme/port changes.
    - Enforces total timeout across hops and maximum decoded byte limit.
    """
    del purpose
    deadline = time.monotonic() + max(0.1, float(timeout or 10.0))
    cur_url = str(url or "").strip()
    cur_method = str(method or "GET").strip().upper() or "GET"
    cur_data = data
    cur_headers = dict(headers or {})
    init_origin = _origin_key(cur_url)
    redirects: list[str] = []
    max_hops = max(0, int(max_redirects)) if allow_redirects else 0

    for _hop in range(max_hops + 1):
        clean_url, vetted_ips = validate_public_http_url(
            cur_url,
            require_https=require_https,
            resolve_dns=resolve_dns,
        )
        hop_origin = _origin_key(clean_url)
        if _hop > 0 and hop_origin != init_origin:
            cur_headers = {
                k: v
                for k, v in cur_headers.items()
                if str(k).lower() not in _SENSITIVE_REDIRECT_HEADERS
            }

        if _using_patched_urlopen():
            status, reason, resp_hdrs, raw_body, final_ip, truncated = _single_hop_mocked_urlopen(
                clean_url,
                method=cur_method,
                data=cur_data,
                headers=cur_headers,
                max_bytes=max_bytes,
                deadline=deadline,
            )
        else:
            status, reason, resp_hdrs, raw_body, final_ip, truncated = _single_hop_pinned(
                clean_url,
                method=cur_method,
                data=cur_data,
                headers=cur_headers,
                vetted_ips=vetted_ips,
                max_bytes=max_bytes,
                deadline=deadline,
            )

        lower_hdrs = {k.lower(): v for k, v in resp_hdrs.items()}
        loc = lower_hdrs.get("location", "").strip()
        if status in _REDIRECT_CODES and loc:
            if not allow_redirects:
                raise SafeFetchBlockedError("Redirects are not allowed for this request.")
            if len(redirects) >= max_hops:
                raise SafeFetchBlockedError("Too many HTTP redirects.")
            next_url = urllib.parse.urljoin(clean_url, loc)
            redirects.append(next_url)
            if status in (301, 302, 303) and cur_method not in ("GET", "HEAD"):
                cur_method = "GET"
                cur_data = None
            cur_url = next_url
            continue

        if status == 304 or (status >= 400 and raise_on_http_error):
            msg = Message()
            for k, v in resp_hdrs.items():
                msg[k] = v
            raise urllib.error.HTTPError(
                clean_url,
                status,
                reason or f"HTTP {status}",
                msg,
                io.BytesIO(raw_body),
            )

        return SafeFetchResponse(
            url=clean_url,
            status=status,
            headers=resp_hdrs,
            content=raw_body,
            final_ip=final_ip,
            redirects=redirects,
            truncated=truncated,
        )

    raise SafeFetchBlockedError("Too many HTTP redirects.")
