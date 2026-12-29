#!/usr/bin/env python3
"""Owner check for v0.48 (plan v2 §4): migrates a TEMPORARY COPY of a real profile Brain and prints counts only.

Never modifies the source folder, never prints names, slugs, titles, paths or content, and deletes the copy at the
end. Usage: .venv/bin/python scripts/check_real_brain_copy.py "<profile brain dir>"
"""
from __future__ import annotations

import shutil
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(REPO_ROOT / "sidecar"), str(REPO_ROOT / "sidecar" / "planck_vendor"), str(REPO_ROOT.parent / "sgs")]


def main() -> int:
    src = Path(sys.argv[1]).expanduser()
    if not (src / "registry.yaml").exists():
        print("no registry.yaml in the given folder")
        return 2
    import satz_brain_migration as mig
    import satz_brain_store as bstore
    from satz_brain import SatzBrain

    tmp = Path(tempfile.mkdtemp(prefix="satz_owner_check_"))
    copy = tmp / "brain"
    try:
        t = time.perf_counter()
        shutil.copytree(src, copy, ignore=shutil.ignore_patterns("brain_graph.sqlite*", ".backup-0.48-*", ".migrate.lock"))
        print(f"copied in {time.perf_counter() - t:.2f}s")
        legacy = SatzBrain(copy, locked=False, backend="legacy")
        n_legacy = len(legacy._load_registry().get("entities") or {})
        t = time.perf_counter()
        res = mig.migrate(copy)
        secs = time.perf_counter() - t
        d = res.to_dict()
        print(f"migration outcome={d['outcome']} source={d['source']} check={d['failed_check'] or '-'} seconds={secs:.2f}")
        print(f"legacy entities={n_legacy} counts={d['counts']} yaml_c_loader={d['yaml_c_loader']}")
        if d["outcome"] != "done":
            return 1
        sb = SatzBrain(copy, locked=False, backend="store", sgs_root=REPO_ROOT.parent / "sgs")
        print(f"store entities={sb._store.count_entities()} relationships={sb._store.count_relationships()}")
        scan = sb.scan_external_edits()
        print("first scan:", {k: v for k, v in scan.items() if isinstance(v, int)})
        audit = sb.run_audit()
        print("audit:", {k: v for k, v in audit.items() if k not in ("at",)})
        t = time.perf_counter()
        for q in ("passport", "my orders", "meeting notes", "travel plans", "invoice"):
            sb.build_model_context_with_citations(q)
        print(f"5 Brain context builds (lexical, encoder not loaded): {(time.perf_counter() - t) * 1000:.0f}ms; "
              f"sensitive withheld={sb.sensitive_withheld_count}")
        t = time.perf_counter()
        md = sb.regenerate_brain_md()
        print(f"BRAIN.md rebuild {(time.perf_counter() - t) * 1000:.0f}ms, {len(md.splitlines())} lines")
        bstore.BrainStore.close_dir(copy)
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        print("temporary copy deleted:", not tmp.exists())


if __name__ == "__main__":
    raise SystemExit(main())
