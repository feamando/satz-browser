"""Bookmark indexer host policy (v0.46 E7).

Data plus two small helpers used by ``SatzSidecarRuntime.run_bookmark_index_pass``:

- ``LOGIN_REQUIRED_HOSTS``: web apps whose pages only make sense with a signed-in
  session (calendar and mail web apps). A session-less background fetch of these
  hosts only ever returns a login wall or a timeout, so the indexer skips the
  network fetch and uses a DOM capture from a real tab when one exists.
- ``bookmark_host_backoff_secs``: per-host backoff schedule. The first two
  consecutive failures keep the short retry (60 s, 120 s); from the third failure
  the host is skipped for 6 h, doubling per further failure, capped at 7 days.
"""

from __future__ import annotations

import urllib.parse

# Hosts (and their subdomains) that need a login. Keep this list as data: add a
# host here rather than special-casing it in the indexer.
LOGIN_REQUIRED_HOSTS: tuple[str, ...] = (
    "calendar.google.com",
    "mail.google.com",
    "inbox.google.com",
    "outlook.live.com",
    "outlook.office.com",
    "outlook.office365.com",
    "outlook.cloud.microsoft",
    "mail.yahoo.com",
    "calendar.yahoo.com",
    "mail.proton.me",
    "calendar.proton.me",
    "app.fastmail.com",
    "mail.zoho.com",
    "calendar.zoho.com",
    "mail.aol.com",
    "mail.gmx.net",
    "navigator.gmx.net",
    "navigator.web.de",
    "email.t-online.de",
)

BOOKMARK_HOST_FAIL_THRESHOLD = 3
BOOKMARK_SHORT_BACKOFF_BASE_SECS = 60.0
BOOKMARK_SHORT_BACKOFF_MAX_SECS = 21_600.0
BOOKMARK_HOST_BACKOFF_BASE_SECS = 6 * 3_600.0
BOOKMARK_HOST_BACKOFF_MAX_SECS = 7 * 86_400.0


def _host_of(url: str) -> str:
    try:
        host = (urllib.parse.urlsplit(str(url or "")).hostname or "").strip().lower().rstrip(".")
    except ValueError:
        return ""
    return host


def needs_login_host(url: str) -> bool:
    """True when ``url`` belongs to a calendar/mail web app that needs a signed-in session."""
    host = _host_of(url)
    if not host:
        return False
    for entry in LOGIN_REQUIRED_HOSTS:
        if host == entry or host.endswith("." + entry):
            return True
    return False


def bookmark_host_backoff_secs(consecutive_errors: int) -> float:
    """Backoff after the Nth consecutive failure for one host (1-based)."""
    n = max(1, int(consecutive_errors))
    if n < BOOKMARK_HOST_FAIL_THRESHOLD:
        return min(BOOKMARK_SHORT_BACKOFF_MAX_SECS, BOOKMARK_SHORT_BACKOFF_BASE_SECS * (2 ** (n - 1)))
    exp = min(n - BOOKMARK_HOST_FAIL_THRESHOLD, 16)
    return min(BOOKMARK_HOST_BACKOFF_MAX_SECS, BOOKMARK_HOST_BACKOFF_BASE_SECS * (2**exp))
