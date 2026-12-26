#!/usr/bin/env python3
"""Onboarding-impact gate for feature plans.

Every feature or improvement plan from v0.41 on must say how it changes first-run onboarding,
so onboarding never drifts behind the product again (the v0.42 audit found 25 releases of drift).

Rules (enforced for `dev/plans/v<major>.<minor>-<slug>/` with version >= MIN_PLAN_VERSION):
- Each `v<N>.md` plan holds a heading `## Onboarding impact` (numbering allowed, e.g. `## 6. Onboarding impact`).
- The section holds a `**Verdict:**` line whose value starts with one of VERDICTS:
  - `affects`        the plan adds, changes or removes an onboarding step, default, or copy;
  - `discovery`      no setup step, but onboarding (or the post-onboarding checklist) should surface it;
  - `none`           no onboarding change; the rest of the line must give the reason (>= 20 chars).
- `affects` and `discovery` sections must name at least one step id from dev/docs/ONBOARDING.md
  (backticked, for example `ob.models`) or the literal `new step`. Without `new step`, every named
  id must exist in the surface map's step table.
- `EXECUTION_PROMPT.md` in such a plan folder must mention "Onboarding impact" so the executing
  agent implements it.

Wired into: pre_invocation_context (reminder on planning prompts), stop_gate_check (blocks once on
changed plans), release_gate (`--all`). CLI: `python dev/agents/hooks/plan_onboarding_check.py --changed|--all|<paths>`.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
PLANS_DIR = REPO_ROOT / "dev" / "plans"
SURFACE_MAP = "dev/docs/ONBOARDING.md"
MIN_PLAN_VERSION = (0, 41)
VERDICTS = ("affects", "discovery", "none")

PLAN_DIR_RE = re.compile(r"^v(\d+)\.(\d+)[a-z]?-")
PLAN_FILE_RE = re.compile(r"^v\d+\.md$")
SECTION_RE = re.compile(r"^(#{2,3})\s+(?:\d+(?:\.\d+)*\.?\s+)?Onboarding impact\b.*$", re.IGNORECASE | re.MULTILINE)
VERDICT_RE = re.compile(r"\*\*Verdict:\*\*\s*`?([A-Za-z-]+)`?\s*(.*)$", re.MULTILINE)
STEP_REF_RE = re.compile(r"`ob\.[a-z0-9_.-]+`|\bnew step\b", re.IGNORECASE)
STEP_ID_RE = re.compile(r"`(ob\.[a-z0-9_.-]+)`")

PLANNING_PROMPT_RE = re.compile(
    r"\b(plan(?:s|ning)?|feature|improvement|initiative|roadmap|execution prompt|milestone|redesign|new (?:setting|screen|view|lane))\b",
    re.IGNORECASE,
)


def _plan_version(plan_dir_name: str) -> tuple[int, int] | None:
    m = PLAN_DIR_RE.match(plan_dir_name)
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))


def is_gated_plan_path(rel_path: str) -> bool:
    """True when rel_path is a plan v<N>.md or EXECUTION_PROMPT.md under a gated plan folder."""
    parts = Path(rel_path.replace("\\", "/")).parts
    if len(parts) != 4 or parts[0] != "dev" or parts[1] != "plans":
        return False
    version = _plan_version(parts[2])
    if version is None or version < MIN_PLAN_VERSION:
        return False
    return bool(PLAN_FILE_RE.match(parts[3])) or parts[3] == "EXECUTION_PROMPT.md"


def _section_body(text: str) -> str | None:
    m = SECTION_RE.search(text)
    if not m:
        return None
    level = len(m.group(1))
    rest = text[m.end():]
    stop = re.search(rf"^#{{1,{level}}}\s", rest, re.MULTILINE)
    return rest[: stop.start()] if stop else rest


def known_step_ids() -> set[str]:
    """Step ids declared in the surface map's step table (first column of `| `ob.x` |` rows)."""
    path = REPO_ROOT / SURFACE_MAP
    if not path.is_file():
        return set()
    ids: set[str] = set()
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        m = re.match(r"^\|\s*`(ob\.[a-z0-9_.-]+)`\s*\|", line)
        if m:
            ids.add(m.group(1))
    return ids


def check_plan_text(rel_path: str, text: str, *, known_ids: set[str] | None = None) -> str | None:
    """Return a problem description, or None when the file satisfies the onboarding gate."""
    name = Path(rel_path).name
    if name == "EXECUTION_PROMPT.md":
        if "onboarding impact" not in text.lower():
            return f"{rel_path}: execution prompt never mentions the plan's 'Onboarding impact' section"
        return None

    body = _section_body(text)
    if body is None:
        return f"{rel_path}: missing '## Onboarding impact' section (see {SURFACE_MAP})"
    vm = VERDICT_RE.search(body)
    if not vm:
        return f"{rel_path}: 'Onboarding impact' has no '**Verdict:** affects|discovery|none' line"
    verdict = vm.group(1).strip().lower()
    reason = vm.group(2).strip(" -:.,")
    if verdict not in VERDICTS:
        return f"{rel_path}: unknown onboarding verdict '{verdict}' (use affects, discovery or none)"
    if verdict == "none" and len(reason) < 20:
        return f"{rel_path}: onboarding verdict 'none' needs a reason on the same line (at least 20 characters)"
    if verdict in ("affects", "discovery") and not STEP_REF_RE.search(body):
        return (
            f"{rel_path}: onboarding verdict '{verdict}' must name the step ids it touches "
            f"(for example `ob.models`, from {SURFACE_MAP}) or 'new step'"
        )
    ids = known_step_ids() if known_ids is None else known_ids
    if ids and "new step" not in body.lower():
        unknown = sorted({sid for sid in STEP_ID_RE.findall(body) if sid not in ids})
        if unknown:
            return (
                f"{rel_path}: onboarding step id(s) {', '.join(unknown)} are not in {SURFACE_MAP}; "
                "add them to its step table or mark them 'new step'"
            )
    return None


def check_paths(rel_paths: list[str]) -> list[str]:
    problems: list[str] = []
    for rel in rel_paths:
        rel_norm = rel.replace("\\", "/")
        if not is_gated_plan_path(rel_norm):
            continue
        path = REPO_ROOT / rel_norm
        if not path.is_file():
            continue
        problem = check_plan_text(rel_norm, path.read_text(encoding="utf-8", errors="ignore"))
        if problem:
            problems.append(problem)
    return problems


def changed_plan_paths() -> list[str]:
    """Plan files that are modified, staged or untracked (untracked folders expanded)."""
    try:
        res = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=all", "--", "dev/plans"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=3,
        )
    except Exception:
        return []
    if res.returncode != 0:
        return []
    paths: list[str] = []
    for line in res.stdout.splitlines():
        if len(line) < 4 or line[:2].strip() == "D":
            continue
        entry = line[3:].strip()
        if " -> " in entry:
            entry = entry.split(" -> ", 1)[1]
        paths.append(entry.strip('"'))
    return paths


def all_plan_paths() -> list[str]:
    if not PLANS_DIR.is_dir():
        return []
    out: list[str] = []
    for f in sorted(PLANS_DIR.glob("*/*.md")):
        rel = f.relative_to(REPO_ROOT).as_posix()
        if is_gated_plan_path(rel):
            out.append(rel)
    return out


def check_changed() -> list[str]:
    return check_paths(changed_plan_paths())


def check_all() -> list[str]:
    return check_paths(all_plan_paths())


def is_planning_prompt(prompt: str) -> bool:
    return bool(PLANNING_PROMPT_RE.search(prompt or ""))


def planning_reminder() -> str:
    return (
        "[Onboarding Check] This looks like feature planning. Every plan from v0.41 on needs a "
        "`## Onboarding impact` section with `**Verdict:** affects|discovery|none` (none needs a reason; "
        f"affects/discovery name step ids such as `ob.models` from {SURFACE_MAP} or 'new step'), and its "
        "EXECUTION_PROMPT.md must carry it into a milestone. Ask: does this need first-run setup, a default, "
        "a consent, or discovery for a new user? Enforced by the Stop gate and "
        "`python dev/agents/hooks/plan_onboarding_check.py --changed`."
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check that feature plans declare their onboarding impact.")
    parser.add_argument("paths", nargs="*", help="Repo-relative plan files to check")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--changed", action="store_true", help="Check modified/untracked plan files (default)")
    group.add_argument("--all", action="store_true", help="Check every gated plan file")
    args = parser.parse_args(argv)

    if args.paths:
        targets = [p for p in args.paths]
    elif args.all:
        targets = all_plan_paths()
    else:
        targets = changed_plan_paths()
    problems = check_paths(targets)
    checked = [t for t in targets if is_gated_plan_path(t.replace("\\", "/"))]
    if problems:
        for p in problems:
            print(f"[onboarding-gate] FAIL {p}")
        return 1
    print(f"[onboarding-gate] OK ({len(checked)} gated plan file(s) checked)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
