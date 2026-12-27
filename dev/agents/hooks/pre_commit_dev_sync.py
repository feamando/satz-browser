#!/usr/bin/env python3
"""Pre-commit / dev-sync validator:
1. Verifies version parity across package.json, src-tauri/Cargo.toml, tauri.conf.json and the
   sidecar fallback constant in sidecar/satz_version.py.
2. Ensures no em/en dashes in src/i18n/catalog.ts UI text and all model chunks < 90 MB.
3. Re-indexes dev/brain/ cleanly with SQLite journal_mode=DELETE (no leftover WAL/SHM).
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))

import security_audit  # noqa: E402


SIDECAR_VERSION_FILE = Path("sidecar") / "satz_version.py"
SIDECAR_FALLBACK_RE = re.compile(r'(?m)^SATZ_FALLBACK_VERSION\s*=\s*"([^"]*)"')


def read_sidecar_fallback_version(repo_root: Path | None = None) -> str:
    """Return the sidecar fallback version constant (v0.46 E1), or '' when the file is missing."""
    path = (repo_root or REPO_ROOT) / SIDECAR_VERSION_FILE
    if not path.is_file():
        return ""
    m = SIDECAR_FALLBACK_RE.search(path.read_text(encoding="utf-8"))
    return m.group(1).strip() if m else ""


def check_version_parity(repo_root: Path | None = None) -> str:
    root = repo_root or REPO_ROOT
    pkg = json.loads((root / "package.json").read_text(encoding="utf-8"))["version"].strip()
    tauri_cfg = json.loads((root / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))["version"].strip()
    cargo_raw = (root / "src-tauri" / "Cargo.toml").read_text(encoding="utf-8")
    m = re.search(r'(?m)^version\s*=\s*"([^"]+)"', cargo_raw)
    cargo_ver = m.group(1).strip() if m else ""
    if not (pkg == tauri_cfg == cargo_ver):
        raise AssertionError(
            f"Version mismatch: package.json={pkg!r}, Cargo.toml={cargo_ver!r}, tauri.conf.json={tauri_cfg!r}"
        )
    sidecar_ver = read_sidecar_fallback_version(root)
    if sidecar_ver != pkg:
        raise AssertionError(
            f"Version mismatch: package.json={pkg!r}, sidecar/satz_version.py SATZ_FALLBACK_VERSION={sidecar_ver!r}"
        )
    return pkg


def check_ui_and_weight_limits() -> None:
    cat_path = REPO_ROOT / "src" / "i18n" / "catalog.ts"
    cat_txt = cat_path.read_text(encoding="utf-8")
    if "\u2014" in cat_txt or "\u2013" in cat_txt:
        raise AssertionError("Found disallowed em/en dash inside src/i18n/catalog.ts")

    planck_dir = REPO_ROOT / "sidecar" / "models" / "planck"
    limit = 90 * 1024 * 1024
    if planck_dir.is_dir():
        for f in planck_dir.rglob("*"):
            if f.is_file() and f.stat().st_size > limit:
                raise AssertionError(f"Model file exceeds 90 MB GitHub limit: {f}")

    if (REPO_ROOT / ".git").exists():
        sh_proc = subprocess.run(
            ["git", "ls-files", "--stage", "--", "scripts/*.sh"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
        )
        if sh_proc.returncode == 0:
            for line in sh_proc.stdout.splitlines():
                parts = line.split()
                if len(parts) >= 4 and parts[0] != "100755":
                    raise AssertionError(
                        f"Shell script {parts[-1]} lacks executable git mode 100755 (got {parts[0]}). Run: git update-index --chmod=+x {parts[-1]}"
                    )


def check_privacy_and_secrets(*, mode: str = "all") -> None:
    res = security_audit.run_audit(mode=mode, repo_root=REPO_ROOT)
    if not res["ok"]:
        preview = "; ".join(
            f"{f['category']}@{f['path']}:{f['line']}" for f in res["findings"][:5]
        )
        raise AssertionError(
            f"Privacy/security audit failed ({res['finding_count']} finding(s)): {preview}"
        )


def check_design_system() -> None:
    import design_lint
    import validate_components_registry

    violations = design_lint.collect_violations(REPO_ROOT)
    baseline = design_lint.load_baseline(design_lint.DEFAULT_BASELINE)
    new_violations, _ = design_lint.filter_new_violations(violations, baseline)
    if new_violations:
        preview = "; ".join(f"{v.file}:{v.line}[{v.rule}]" for v in new_violations[:5])
        raise AssertionError(
            f"Design lint failed ({len(new_violations)} new violation(s)): {preview}"
        )

    reg = validate_components_registry.validate_registry(REPO_ROOT)
    if not reg["ok"]:
        errs = reg["errors"]
        preview = "; ".join(str(e) for e in errs[:5])
        raise AssertionError(
            f"Component registry validation failed ({len(errs)} error(s)): {preview}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Satz pre-commit/pre-push validator")
    parser.add_argument("--check-only", action="store_true", help="Validate without modifying brain_index.sqlite")
    parser.add_argument("--design-only", action="store_true", help="Run fast design lint and component registry checks only")
    args, _ = parser.parse_known_args()

    if args.design_only:
        check_design_system()
        print("[pre_commit_dev_sync] design_lint=ok components_registry=ok")
        return 0

    ver = check_version_parity()
    check_ui_and_weight_limits()
    check_design_system()
    check_privacy_and_secrets(mode="all")

    from dev_brain import DevBrain

    brain = DevBrain(REPO_ROOT)
    if args.check_only:
        mon = brain.monitor()
        stats = {"nodes": mon.get("nodes", 0), "edges": mon.get("edges", 0)}
    else:
        stats = brain.reindex()
        mon = brain.monitor()
    print(
        f"[pre_commit_dev_sync] version={ver} nodes={stats['nodes']} edges={stats['edges']} "
        f"stale={mon['stale_count']} broken_edges={mon['broken_edge_count']}"
    )
    if mon["broken_edge_count"] > 0:
        print(f"[pre_commit_dev_sync] warning: {mon['broken_edge_count']} broken dev/ links", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
