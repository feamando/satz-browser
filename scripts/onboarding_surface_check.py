#!/usr/bin/env python3
"""Onboarding surface parity check (v0.42 M2).

Compares three sources so onboarding cannot drift silently again:
  (a) the `ob.*` step table in dev/docs/ONBOARDING.md (id + status column),
  (b) the frontend step registry src/onboarding_steps.ts (`id: "ob.x"` entries and
      `tourAnchor: "<anchor>"` fields),
  (c) static `data-onboard-anchor="<anchor>"` attributes emitted by src/**/*.ts.

Fails when:
  - a step whose doc status starts with `shipped` is missing from the registry;
  - a registry id is not in the doc step table at all;
  - a registry id is declared twice;
  - a registry `tourAnchor` is not emitted by any renderer in src/ (attribute selectors
    such as `[data-onboard-anchor="mail"]` do not count, and dynamic `${...}` values cannot).
Warns (fails only with --strict) when a registry id is in the doc with a non-shipped status,
which is expected while the `onboarding.v2` flag is off; set it to shipped at release.

While src/onboarding_steps.ts does not exist the registry parity is skipped and the check
exits 0. Plan references to `ob.*` ids are checked by dev/agents/hooks/plan_onboarding_check.py.

CLI: python3 scripts/onboarding_surface_check.py [--json] [--strict] [--repo-root PATH]
Wired into: dev/agents/hooks/release_gate.py.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
HOOKS_DIR = REPO_ROOT / "dev" / "agents" / "hooks"
if str(HOOKS_DIR) not in sys.path:
    sys.path.insert(0, str(HOOKS_DIR))

import plan_onboarding_check as poc  # noqa: E402

DOC_REL = poc.SURFACE_MAP  # dev/docs/ONBOARDING.md
REGISTRY_REL = "src/onboarding_steps.ts"

# Same row shape as plan_onboarding_check.known_step_ids: `| `ob.x` | ... |`.
RE_DOC_ROW = re.compile(r"^\|\s*`(ob\.[a-z0-9_.-]+)`\s*\|")
RE_REGISTRY_ID = re.compile(r"""\bid\s*:\s*["'`](ob\.[a-z0-9_.-]+)["'`]""")
RE_TOUR_ANCHOR = re.compile(r"""\btourAnchor\s*:\s*["'`]([A-Za-z0-9_.:-]+)["'`]""")
RE_EMITTED_ANCHOR = re.compile(r"""(?<!\[)\bdata-onboard-anchor\s*=\s*\\?["']([A-Za-z0-9_.:-]+)\\?["']""")


def _strip_ts_comments(text: str) -> str:
    """Blank `//` comments and `/* */` blocks that start a line, keeping line breaks."""
    blank = lambda m: re.sub(r"[^\n]", " ", m.group(0))  # noqa: E731
    out = re.sub(r"(?m)^[ \t]*/\*.*?\*/", blank, text, flags=re.S)
    return re.sub(r"(?m)^[ \t]*//[^\n]*", blank, out)


def parse_doc_steps(text: str) -> dict[str, str]:
    """Return {step_id: status} from the surface map step table (status lower-cased)."""
    steps: dict[str, str] = {}
    for line in text.splitlines():
        if not RE_DOC_ROW.match(line):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        sid = cells[0].strip("`")
        status = cells[2].lower() if len(cells) > 2 else ""
        steps.setdefault(sid, status)
    return steps


def is_shipped(status: str) -> bool:
    return bool(re.match(r"^shipped\b", status.strip().lower()))


def parse_registry(text: str) -> tuple[list[str], list[str]]:
    """Return (step ids in declaration order, tour anchors) from src/onboarding_steps.ts."""
    code = _strip_ts_comments(text)
    ids = RE_REGISTRY_ID.findall(code)
    anchors: list[str] = []
    for a in RE_TOUR_ANCHOR.findall(code):
        if a not in anchors:
            anchors.append(a)
    return ids, anchors


def emitted_anchors(src_dir: Path, exclude: set[Path] | None = None) -> dict[str, list[str]]:
    """Return {anchor: [repo-relative files]} for static data-onboard-anchor attributes."""
    found: dict[str, list[str]] = {}
    if not src_dir.is_dir():
        return found
    skip = {p.resolve() for p in (exclude or set())}
    for ts in sorted(src_dir.rglob("*.ts")):
        if ts.resolve() in skip:
            continue
        code = _strip_ts_comments(ts.read_text(encoding="utf-8", errors="ignore"))
        rel = ts.relative_to(src_dir.parent).as_posix()
        for anchor in RE_EMITTED_ANCHOR.findall(code):
            files = found.setdefault(anchor, [])
            if rel not in files:
                files.append(rel)
    return found


def run_check(repo_root: Path = REPO_ROOT) -> dict[str, object]:
    doc_path = repo_root / DOC_REL
    registry_path = repo_root / REGISTRY_REL
    src_dir = repo_root / "src"
    errors: list[str] = []
    warnings: list[str] = []

    doc_steps = parse_doc_steps(doc_path.read_text(encoding="utf-8", errors="ignore")) if doc_path.is_file() else {}
    if repo_root.resolve() == REPO_ROOT.resolve():
        # Keep the id set identical to the planning gate's reading of the same table.
        gate_ids = poc.known_step_ids()
        for sid in sorted(gate_ids - set(doc_steps)):
            doc_steps[sid] = ""
    if not doc_steps:
        errors.append(f"{DOC_REL}: no `ob.*` step rows found")
    shipped = sorted(sid for sid, st in doc_steps.items() if is_shipped(st))

    anchors_emitted = emitted_anchors(src_dir, exclude={registry_path})
    report: dict[str, object] = {
        "doc": DOC_REL,
        "registry": REGISTRY_REL,
        "registry_present": registry_path.is_file(),
        "doc_ids": sorted(doc_steps),
        "shipped_ids": shipped,
        "registry_ids": [],
        "tour_anchors": [],
        "emitted_anchors": {k: anchors_emitted[k] for k in sorted(anchors_emitted)},
        "skipped": [],
        "errors": errors,
        "warnings": warnings,
    }

    if not registry_path.is_file():
        report["skipped"] = [f"registry not present yet ({REGISTRY_REL}), skipping registry parity"]
        report["ok"] = not errors
        return report

    reg_ids, tour_anchors = parse_registry(registry_path.read_text(encoding="utf-8", errors="ignore"))
    report["registry_ids"] = reg_ids
    report["tour_anchors"] = tour_anchors
    if not reg_ids:
        errors.append(f"{REGISTRY_REL}: no `id: \"ob.*\"` entries found")

    seen: set[str] = set()
    for sid in reg_ids:
        if sid in seen:
            errors.append(f"{REGISTRY_REL}: step id {sid} is declared more than once")
        seen.add(sid)

    for sid in shipped:
        if sid not in seen:
            errors.append(f"{DOC_REL} marks {sid} as shipped but {REGISTRY_REL} does not register it")
    for sid in sorted(seen):
        if sid not in doc_steps:
            errors.append(f"{REGISTRY_REL} registers {sid} but it is not in the {DOC_REL} step table")
        elif not is_shipped(doc_steps[sid]):
            warnings.append(
                f"{sid} is registered but {DOC_REL} lists it as '{doc_steps[sid] or 'no status'}'; "
                "set it to shipped when the step ships"
            )
    for anchor in tour_anchors:
        if anchor not in anchors_emitted:
            errors.append(
                f"{REGISTRY_REL} tour anchor '{anchor}' is not emitted by any src/*.ts renderer "
                f"(expected a static data-onboard-anchor=\"{anchor}\")"
            )

    report["ok"] = not errors
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check onboarding registry, surface map and tour anchor parity.")
    parser.add_argument("--json", action="store_true", help="Emit a JSON report")
    parser.add_argument("--strict", action="store_true", help="Treat warnings as failures")
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    report = run_check(args.repo_root)
    ok = bool(report["ok"]) and not (args.strict and report["warnings"])
    report["ok"] = ok
    if args.json:
        print(json.dumps(report, indent=2))
        return 0 if ok else 1

    for msg in report["skipped"]:  # type: ignore[union-attr]
        print(f"[onboarding-surface] SKIP {msg}")
    for msg in report["warnings"]:  # type: ignore[union-attr]
        print(f"[onboarding-surface] WARN {msg}")
    for msg in report["errors"]:  # type: ignore[union-attr]
        print(f"[onboarding-surface] FAIL {msg}")
    if ok:
        print(
            f"[onboarding-surface] OK ({len(report['doc_ids'])} doc steps, "  # type: ignore[arg-type]
            f"{len(report['shipped_ids'])} shipped, {len(report['registry_ids'])} registered, "  # type: ignore[arg-type]
            f"{len(report['tour_anchors'])} tour anchors)"  # type: ignore[arg-type]
        )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
