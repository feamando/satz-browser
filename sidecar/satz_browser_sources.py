"""Detects other browsers' profiles on macOS and Windows (v0.41 history import; v0.42 reuses it for bookmarks).

Read-only discovery: lists files, never opens or modifies them. Each source is
``{id, browser, family, profile, profile_dir, paths: {history?, bookmarks?}, logins_export_hint}``.
``logins_export_hint`` is an i18n key for "how to export your passwords as CSV" (v0.42 `ob.import`); Satz never
reads another browser's encrypted login store.
Path tables are documented in `dev/docs/PLATFORMS.md`.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

#: Chromium-family user-data roots, relative to `~/Library/Application Support` (macOS) or `%LOCALAPPDATA%` (Windows).
CHROMIUM_ROOTS: dict[str, dict[str, str]] = {
    "chrome": {"darwin": "Google/Chrome", "win32": "Google/Chrome/User Data", "label": "Google Chrome"},
    "edge": {"darwin": "Microsoft Edge", "win32": "Microsoft/Edge/User Data", "label": "Microsoft Edge"},
    "brave": {"darwin": "BraveSoftware/Brave-Browser", "win32": "BraveSoftware/Brave-Browser/User Data", "label": "Brave"},
    "arc": {"darwin": "Arc/User Data", "win32": "", "label": "Arc"},
    "vivaldi": {"darwin": "Vivaldi", "win32": "Vivaldi/User Data", "label": "Vivaldi"},
    "chromium": {"darwin": "Chromium", "win32": "Chromium/User Data", "label": "Chromium"},
}
#: Arc on Windows is a packaged app: `%LOCALAPPDATA%/Packages/TheBrowserCompany.Arc_*/LocalCache/Local/Arc/User Data`.
ARC_WIN_PACKAGE_GLOB = "TheBrowserCompany.Arc_*"
FIREFOX_ROOTS = {"darwin": "Firefox/Profiles", "win32": "Mozilla/Firefox/Profiles"}  # macOS: App Support; Windows: %APPDATA%
SAFARI_DIR_DARWIN = "Library/Safari"


#: v0.42 `ob.import`: i18n keys explaining how to export a passwords CSV per browser, and the v0.35 importer
#: format each export produces (`satz_password_import.py`). No file access.
PASSWORD_EXPORT_GUIDES: dict[str, dict[str, str]] = {
    "chrome": {"i18n_key": "onboard.import.pw_guide.chrome", "csv_format": "chrome"},
    "edge": {"i18n_key": "onboard.import.pw_guide.edge", "csv_format": "chrome"},
    "brave": {"i18n_key": "onboard.import.pw_guide.brave", "csv_format": "chrome"},
    "arc": {"i18n_key": "onboard.import.pw_guide.arc", "csv_format": "chrome"},
    "vivaldi": {"i18n_key": "onboard.import.pw_guide.vivaldi", "csv_format": "chrome"},
    "chromium": {"i18n_key": "onboard.import.pw_guide.chromium", "csv_format": "chrome"},
    "firefox": {"i18n_key": "onboard.import.pw_guide.firefox", "csv_format": "firefox"},
    "safari": {"i18n_key": "onboard.import.pw_guide.safari", "csv_format": "safari"},
}
GENERIC_PASSWORD_GUIDE = {"i18n_key": "onboard.import.pw_guide.other", "csv_format": "auto"}


def _with_hint(src: dict[str, Any]) -> dict[str, Any]:
    src["logins_export_hint"] = PASSWORD_EXPORT_GUIDES.get(src.get("browser", ""), GENERIC_PASSWORD_GUIDE)["i18n_key"]
    return src


def password_export_guides(
    *,
    home: str | os.PathLike[str] | None = None,
    platform: str | None = None,
    env: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """`GET /passwords/import/guide`: one entry per detected browser (no profile names, no paths), plus "other"."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for s in detect_browser_sources(home=home, platform=platform, env=env):
        b = str(s.get("browser") or "")
        if not b or b in seen:
            continue
        seen.add(b)
        g = PASSWORD_EXPORT_GUIDES.get(b, GENERIC_PASSWORD_GUIDE)
        out.append({"browser": b, "label": s.get("label") or b, **g})
    out.append({"browser": "other", "label": "", **GENERIC_PASSWORD_GUIDE})
    return out


def _platform(platform: str | None) -> str:
    p = platform or sys.platform
    return "win32" if p.startswith("win") else ("darwin" if p == "darwin" else p)


def _chromium_profile_names(root: Path) -> dict[str, str]:
    try:
        data = json.loads((root / "Local State").read_text(encoding="utf-8"))
        cache = (data.get("profile") or {}).get("info_cache") or {}
        return {str(k): str((v or {}).get("name") or k) for k, v in cache.items() if isinstance(v, dict)}
    except Exception:
        return {}


def _chromium_profiles(browser: str, root: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not root.is_dir():
        return out
    names = _chromium_profile_names(root)
    try:
        entries = sorted(root.iterdir())
    except OSError:
        return out
    for d in entries:
        if not d.is_dir() or not (d.name == "Default" or d.name.startswith("Profile ")):
            continue
        paths: dict[str, str] = {}
        if (d / "History").is_file():
            paths["history"] = str(d / "History")
        if (d / "Bookmarks").is_file():
            paths["bookmarks"] = str(d / "Bookmarks")
        if not paths:
            continue
        out.append(
            {
                "id": f"{browser}:{d.name}",
                "browser": browser,
                "family": "chromium",
                "label": CHROMIUM_ROOTS[browser]["label"],
                "profile": names.get(d.name, d.name),
                "profile_dir": d.name,
                "paths": paths,
            }
        )
    return out


def detect_browser_sources(
    *,
    home: str | os.PathLike[str] | None = None,
    platform: str | None = None,
    env: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Lists browser profiles. `home` / `env` are injectable so tests never touch the real profile folders."""
    plat = _platform(platform)
    h = Path(home) if home is not None else Path.home()
    e = env if env is not None else dict(os.environ)
    out: list[dict[str, Any]] = []
    if plat == "darwin":
        app_support = h / "Library" / "Application Support"
        for browser, spec in CHROMIUM_ROOTS.items():
            if spec["darwin"]:
                out.extend(_chromium_profiles(browser, app_support / spec["darwin"]))
        ff_root = app_support / FIREFOX_ROOTS["darwin"]
        out.extend(_firefox_profiles(ff_root))
        safari = h / SAFARI_DIR_DARWIN
        hist = safari / "History.db"
        paths: dict[str, str] = {}
        if hist.exists():
            paths["history"] = str(hist)
        if (safari / "Bookmarks.plist").exists():
            paths["bookmarks"] = str(safari / "Bookmarks.plist")
        if paths or safari.exists():
            out.append({"id": "safari:default", "browser": "safari", "family": "safari", "label": "Safari",
                        "profile": "Safari", "profile_dir": "default", "paths": paths or {"history": str(hist)}})
    elif plat == "win32":
        local = Path(e.get("LOCALAPPDATA") or (h / "AppData" / "Local"))
        roaming = Path(e.get("APPDATA") or (h / "AppData" / "Roaming"))
        for browser, spec in CHROMIUM_ROOTS.items():
            if spec["win32"]:
                out.extend(_chromium_profiles(browser, local / spec["win32"]))
        pkgs = local / "Packages"
        if pkgs.is_dir():
            for pkg in sorted(pkgs.glob(ARC_WIN_PACKAGE_GLOB)):
                out.extend(_chromium_profiles("arc", pkg / "LocalCache" / "Local" / "Arc" / "User Data"))
        out.extend(_firefox_profiles(roaming / FIREFOX_ROOTS["win32"]))
    return [_with_hint(src) for src in out]


def _firefox_profiles(root: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not root.is_dir():
        return out
    try:
        entries = sorted(root.iterdir())
    except OSError:
        return out
    for d in entries:
        places = d / "places.sqlite"
        if d.is_dir() and places.is_file():
            name = d.name.split(".", 1)[1] if "." in d.name else d.name
            out.append({"id": f"firefox:{d.name}", "browser": "firefox", "family": "firefox", "label": "Firefox",
                        "profile": name, "profile_dir": d.name,
                        "paths": {"history": str(places), "bookmarks": str(places)}})
    return out


def is_readable(path: str | os.PathLike[str]) -> bool:
    """True when the file can be opened for reading (Safari without Full Disk Access raises PermissionError)."""
    try:
        with open(path, "rb") as fh:
            fh.read(16)
        return True
    except OSError:
        return False
