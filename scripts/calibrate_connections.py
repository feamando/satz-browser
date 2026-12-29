#!/usr/bin/env python3
"""Calibrates Brain Connections thresholds on the labelled synthetic fixture (v0.48 M8, plan v2 §2.5).

Loads `sidecar/fixtures/connections_fixture.json` into a temporary profile, loads the shipped Planck encoder, then
evaluates precision and recall of `get_connections` for a small grid of (semantic floor, strong threshold, token
evidence). Pairs within a group are relevant; the `noise` and `sensitive` groups must never be linked. Prints
numbers only. Usage: `.venv/bin/python scripts/calibrate_connections.py [--current-only]`.
"""
from __future__ import annotations

import argparse
import itertools
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SIDECAR = REPO_ROOT / "sidecar"
FIXTURE = SIDECAR / "fixtures" / "connections_fixture.json"


def evaluate(rt, notes: list[dict], ids: dict[str, str]) -> dict[str, float]:
    by_nid = {ids[n["id"]]: n for n in notes}
    tp = fp = fn = forbidden = 0
    for n in notes:
        res = rt.notes.get_connections(ids[n["id"]], limit=6)
        got = {r["note_id"] for r in res["related"]}
        if n["group"] in ("noise", "sensitive"):
            forbidden += len(got)
            continue
        want = {ids[m["id"]] for m in notes if m["group"] == n["group"] and m["id"] != n["id"]}
        for g in got:
            if by_nid[g]["group"] in ("noise", "sensitive"):
                forbidden += 1
        tp += len(got & want)
        fp += len(got - want)
        fn += len(want - got)
    precision = tp / max(1, tp + fp)
    recall = tp / max(1, tp + fn)
    return {"precision": round(precision, 3), "recall": round(recall, 3), "tp": tp, "fp": fp, "fn": fn, "forbidden_links": forbidden}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--current-only", action="store_true")
    args = ap.parse_args()
    sys.path[:0] = [str(SIDECAR), str(REPO_ROOT.parent / "sgs")]
    os.environ.setdefault("SATZ_MEMORY_KEYRING", "1")
    os.environ["SATZ_DISABLE_AUTO_NEWS_SYNC"] = "1"
    import satz_notes
    from satz_models import SatzSidecarRuntime

    from connections_fixture import load_fixture_notes

    notes = load_fixture_notes()
    tmp = Path(tempfile.mkdtemp(prefix="satz_calib_"))
    try:
        rt = SatzSidecarRuntime(sgs_root=REPO_ROOT.parent / "sgs", store_path=tmp / "s.sqlite", evals_dir=tmp / "e")
        rt.mail.pipeline.stop_worker()
        rt.passwords.create_profile("Calib", "123456")
        rt._refresh_active_profile_brain()
        enc = rt.brain._get_encoder()
        print(f"encoder={type(enc).__name__}")
        ids: dict[str, str] = {}
        for n in notes:
            created = rt.notes.create_note(
                title=n["title"], kind="note", schema_version=2, tags=n["tags"], blocks=[{"type": "text", "text": n["text"]}]
            )
            ids[n["id"]] = created["note_id"]

        current = (satz_notes.CONNECTIONS_SEMANTIC_FLOOR, satz_notes.CONNECTIONS_SEMANTIC_STRONG, satz_notes.CONNECTIONS_TOKEN_EVIDENCE)
        grid = [current] if args.current_only else list(
            itertools.product((0.35, 0.45, 0.55), (0.62, 0.70, 0.75, 0.80, 0.90), (0.06, 0.08, 0.12))
        )
        rows = []
        for floor, strong, tok in grid:
            if strong <= floor:
                continue
            satz_notes.CONNECTIONS_SEMANTIC_FLOOR, satz_notes.CONNECTIONS_SEMANTIC_STRONG, satz_notes.CONNECTIONS_TOKEN_EVIDENCE = floor, strong, tok
            m = evaluate(rt, notes, ids)
            rows.append(((floor, strong, tok), m))
            print(f"floor={floor:.2f} strong={strong:.2f} token={tok:.2f} -> {m}")
        satz_notes.CONNECTIONS_SEMANTIC_FLOOR, satz_notes.CONNECTIONS_SEMANTIC_STRONG, satz_notes.CONNECTIONS_TOKEN_EVIDENCE = current
        ok = [r for r in rows if r[1]["precision"] >= 0.9 and r[1]["forbidden_links"] == 0]
        if ok:
            best = max(ok, key=lambda r: (r[1]["recall"], r[1]["precision"]))
            print(f"best (precision >= 0.9, no forbidden links, max recall): {best[0]} {best[1]}")
        else:
            print("no setting met precision >= 0.9 with zero forbidden links")
        rt.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
