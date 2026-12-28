"""Single source of truth for the Satz app version inside the sidecar (v0.46 E1).

Precedence:
1. ``SATZ_APP_VERSION`` env var, set by the Tauri shell from ``app.package_info().version``.
2. The repo ``package.json`` next to ``sidecar/`` (dev checkout run without the shell).
3. ``SATZ_FALLBACK_VERSION``, kept equal to ``package.json`` by ``scripts/release_version.py bump``
   and guarded by the release parity check.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

SATZ_FALLBACK_VERSION = "0.7.12"

_SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.\-]+)?$")
_REPO_PACKAGE_JSON = Path(__file__).resolve().parent.parent / "package.json"


def _clean(value: object) -> str:
    text = str(value or "").strip().lstrip("v")
    return text if _SEMVER_RE.match(text) else ""


def _package_json_version(path: Path) -> str:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return ""
    if not isinstance(data, dict) or data.get("name") != "satz-browser":
        return ""
    return _clean(data.get("version"))


def resolve_app_version(
    env: dict[str, str] | None = None,
    package_json: Path | None = None,
) -> str:
    """Return the running app version: env, then dev ``package.json``, then the fallback constant."""
    source = os.environ if env is None else env
    from_env = _clean(source.get("SATZ_APP_VERSION"))
    if from_env:
        return from_env
    from_pkg = _package_json_version(package_json or _REPO_PACKAGE_JSON)
    if from_pkg:
        return from_pkg
    return SATZ_FALLBACK_VERSION
