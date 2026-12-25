#!/usr/bin/env python3
"""
Refreshes and validates sidecar/data/sensitive_domains.txt for Satz v0.40 (Decision D5).

Usage:
    python scripts/refresh_sensitive_domains.py [--check] [--extra-file PATH]
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from pathlib import Path
import re
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LIST_PATH = REPO_ROOT / "sidecar" / "data" / "sensitive_domains.txt"

VALID_CATEGORIES = (
    "banking",
    "health",
    "legal",
    "religion",
    "sexuality",
    "politics",
    "adult",
)

_DOMAIN_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9-]{1,63})+$")


def normalize_domain(raw: str) -> str:
    dom = str(raw or "").strip().lower()
    if "://" in dom:
        dom = dom.split("://", 1)[1]
    dom = dom.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0].split(":", 1)[0]
    dom = dom.strip(".").removeprefix("www.")
    if not dom or not _DOMAIN_RE.match(dom):
        return ""
    return dom


def parse_sensitive_file(path: Path) -> dict[str, set[str]]:
    by_cat: dict[str, set[str]] = defaultdict(set)
    cur_cat = ""
    if not path.exists():
        return by_cat
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#"):
            m = re.match(r"^#\s*\[([a-z0-9_-]+)\]", line, re.IGNORECASE)
            if m:
                cand = m.group(1).strip().lower()
                if cand in VALID_CATEGORIES:
                    cur_cat = cand
            continue
        if cur_cat:
            dom = normalize_domain(line)
            if dom:
                by_cat[cur_cat].add(dom)
    return by_cat


def render_sensitive_file(by_cat: dict[str, set[str]]) -> str:
    lines = [
        "# Curated domain sensitivity categories for Satz v0.40 (Decision D5)",
        "# Categories: banking, health, legal, religion, sexuality, politics, adult",
        "# Refreshed and validated by scripts/refresh_sensitive_domains.py",
    ]
    seen_global: set[str] = set()
    for cat in VALID_CATEGORIES:
        lines.append("")
        lines.append(f"# [{cat}]")
        for dom in sorted(by_cat.get(cat, set())):
            if dom in seen_global:
                continue
            seen_global.add(dom)
            lines.append(dom)
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Refresh or validate sensitive_domains.txt")
    parser.add_argument("--path", type=Path, default=DEFAULT_LIST_PATH)
    parser.add_argument("--extra-file", action="append", default=[], help="Extra category=file or TSV/CSV path")
    parser.add_argument("--check", action="store_true", help="Exit non-zero if file is invalid or non-canonical")
    args = parser.parse_args(argv)

    by_cat = parse_sensitive_file(args.path)
    for spec in args.extra_file:
        if "=" in spec:
            cat, fpath = spec.split("=", 1)
            cat_l = cat.strip().lower()
            if cat_l not in VALID_CATEGORIES:
                print(f"Unsupported category: {cat_l}", file=sys.stderr)
                return 2
            p = Path(fpath)
            if p.exists():
                for line in p.read_text(encoding="utf-8").splitlines():
                    s = line.strip()
                    if not s or s.startswith("#"):
                        continue
                    dom = normalize_domain(s.split()[0])
                    if dom:
                        by_cat[cat_l].add(dom)

    rendered = render_sensitive_file(by_cat)
    if args.check:
        if not args.path.exists():
            print(f"Missing sensitive domains file: {args.path}", file=sys.stderr)
            return 1
        current = args.path.read_text(encoding="utf-8")
        if current != rendered:
            print(f"Non-canonical sensitive domains file: {args.path}", file=sys.stderr)
            return 1
        total = sum(len(v) for v in by_cat.values())
        print(f"OK: {total} sensitive domains across {len(VALID_CATEGORIES)} categories")
        return 0

    args.path.parent.mkdir(parents=True, exist_ok=True)
    tmp = args.path.with_suffix(".txt.tmp")
    tmp.write_text(rendered, encoding="utf-8")
    tmp.replace(args.path)
    total = sum(len(v) for v in by_cat.values())
    print(f"Updated {args.path}: {total} sensitive domains across {len(VALID_CATEGORIES)} categories")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
