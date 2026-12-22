#!/usr/bin/env python3
"""Refresh vendored Mozilla Public Suffix List (`sidecar/data/public_suffix_list.dat`)."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import os
import sys
import tempfile
import urllib.request
from pathlib import Path

PSL_URL = "https://publicsuffix.org/list/public_suffix_list.dat"
REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = REPO_ROOT / "sidecar" / "data" / "public_suffix_list.dat"


def _validate_psl(raw_bytes: bytes) -> None:
    text = raw_bytes.decode("utf-8", errors="strict")
    if "// ===BEGIN ICANN DOMAINS===" not in text:
        raise ValueError("PSL file missing '// ===BEGIN ICANN DOMAINS===' marker.")
    if "// ===BEGIN PRIVATE DOMAINS===" not in text:
        raise ValueError("PSL file missing '// ===BEGIN PRIVATE DOMAINS===' marker.")
    if "// ===END PRIVATE DOMAINS===" not in text:
        raise ValueError("PSL file missing '// ===END PRIVATE DOMAINS===' marker.")


def update_psl(
    *,
    url: str = PSL_URL,
    from_file: str = "",
    from_gz: str = "",
    out_path: Path = DEFAULT_OUT,
) -> dict[str, str | int]:
    """Download or import the Mozilla Public Suffix List and write atomically."""
    if from_file:
        raw_bytes = Path(from_file).expanduser().resolve().read_bytes()
    elif from_gz:
        raw_bytes = gzip.decompress(Path(from_gz).expanduser().resolve().read_bytes())
    else:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "satz-browser-psl-updater/1.0"},
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw_bytes = resp.read()

    _validate_psl(raw_bytes)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".psl_", dir=str(out_path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw_bytes)
        os.replace(tmp_name, out_path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)

    sha256 = hashlib.sha256(raw_bytes).hexdigest()
    lines = len(raw_bytes.splitlines())
    return {"path": str(out_path), "bytes": len(raw_bytes), "lines": lines, "sha256": sha256}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Update vendored Mozilla Public Suffix List.")
    parser.add_argument("--url", default=PSL_URL, help="Source URL for public_suffix_list.dat")
    parser.add_argument("--from-file", default="", help="Copy and validate from a local .dat file")
    parser.add_argument("--from-gz", default="", help="Extract and validate from a local .dat.gz file")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="Output file path")
    args = parser.parse_args(argv)
    info = update_psl(
        url=args.url,
        from_file=args.from_file,
        from_gz=args.from_gz,
        out_path=Path(args.out),
    )
    print(f"Updated PSL: {info['path']} ({info['lines']} lines, {info['bytes']} bytes, sha256={info['sha256']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
