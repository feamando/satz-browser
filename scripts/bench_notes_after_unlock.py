#!/usr/bin/env python3
"""Benchmarks notes latency right after unlock while background Brain work runs (v0.48 M0, plan v2 O1).

Builds a synthetic profile (default 1,700 Brain entities, 300 notes), unlocks it, then measures `list_notes` and a
notes search while the home digest, a notes reconcile and a burst of Brain upserts run concurrently, the way they do
after a real unlock. Synthetic data only; prints counts and timings only.

Usage: .venv/bin/python scripts/bench_notes_after_unlock.py [--sidecar <path to a sidecar/ dir>] [--entities N]
Pass `--sidecar` pointing at another checkout's `sidecar/` (for example a `git worktree` of HEAD) for a baseline.
"""
from __future__ import annotations

import argparse
import os
import shutil
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sidecar", default=str(REPO_ROOT / "sidecar"))
    ap.add_argument("--entities", type=int, default=1700)
    ap.add_argument("--notes", type=int, default=300)
    ap.add_argument("--samples", type=int, default=30)
    args = ap.parse_args()

    sidecar = Path(args.sidecar).resolve()
    sgs = REPO_ROOT.parent / "sgs"
    sys.path[:0] = [str(sidecar), str(sgs)]
    os.environ.setdefault("SATZ_MEMORY_KEYRING", "1")
    os.environ["SATZ_DISABLE_AUTO_NEWS_SYNC"] = "1"

    from satz_models import SatzSidecarRuntime  # noqa: E402

    tmp = Path(tempfile.mkdtemp(prefix="satz_bench_m0_"))
    try:
        rt = SatzSidecarRuntime(sgs_root=sgs, store_path=tmp / "planck_store.sqlite", evals_dir=tmp / "evals")
        rt.mail.pipeline.stop_worker()
        rt.passwords.create_profile("Bench", "123456")
        rt._refresh_active_profile_brain(defer_heavy=False)

        # Seed the Brain: legacy writes the registry once (upserting would rewrite it N times); the store backend
        # upserts rows directly (single-row writes).
        t0 = time.perf_counter()
        if getattr(rt.brain, "backend", "legacy") == "store":
            for i in range(args.entities):
                rt.brain.upsert_entity(
                    entity_type=("person", "organization", "topic", "place")[i % 4],
                    name=f"Synthetic entity {i:05d}",
                    summary=f"Synthetic summary number {i} about project area {i % 37} and region {i % 11}.",
                    attributes={"area": f"area{i % 37}", "region": f"region{i % 11}"},
                    aliases=[f"Entity {i}"],
                    actor="bench",
                )
        else:
            with rt.brain.lock:
                reg = rt.brain._load_registry(copy_for_write=True)
                ents = reg.setdefault("entities", {})
                today = time.strftime("%Y-%m-%d")
                for i in range(args.entities):
                    ents[f"synthetic-entity-{i:05d}"] = {
                        "$type": ("person", "organization", "topic", "place")[i % 4],
                        "name": f"Synthetic entity {i:05d}",
                        "summary": f"Synthetic summary number {i} about project area {i % 37} and region {i % 11}.",
                        "attributes": {"area": f"area{i % 37}", "region": f"region{i % 11}"},
                        "aliases": [f"Entity {i}"],
                        "updated": today,
                    }
                rt.brain._save_registry(reg)
        seed_s = time.perf_counter() - t0
        reg_kb = rt.brain.registry_path.stat().st_size // 1024 if rt.brain.registry_path.exists() else 0
        for i in range(args.notes):
            rt.notes.create_note(
                title=f"Note {i:04d} about area {i % 37}",
                kind="note",
                schema_version=2,
                tags=[f"area{i % 37}"],
                blocks=[{"type": "text", "text": f"Body of synthetic note {i} covering area {i % 37} and region {i % 11}."}],
            )

        # Simulate a fresh unlock: drop in-memory caches and the loaded encoder state of this Brain instance.
        rt._refresh_active_profile_brain(defer_heavy=False)

        stop = threading.Event()

        def background() -> None:
            n = 0
            while not stop.is_set():
                try:
                    if n % 3 == 0:
                        rt.get_digest()
                    elif n % 3 == 1:
                        rt.notes.reconcile_from_disk(rebuild_brain_md=True)
                    else:
                        rt.brain.upsert_entity(
                            entity_type="organization", name=f"Mail sender {n}", summary="Synthetic sender.", actor="bench"
                        )
                except Exception:
                    pass
                n += 1

        workers = [threading.Thread(target=background, daemon=True) for _ in range(2)]
        for w in workers:
            w.start()
        time.sleep(0.2)
        list_ms: list[float] = []
        search_ms: list[float] = []
        for i in range(args.samples):
            t = time.perf_counter()
            rt.notes.list_notes(limit=40)
            list_ms.append((time.perf_counter() - t) * 1000.0)
            t = time.perf_counter()
            rt.notes.list_notes(query=f"area {i % 37}", limit=20)
            search_ms.append((time.perf_counter() - t) * 1000.0)
        stop.set()
        for w in workers:
            w.join(10)

        def p95(v: list[float]) -> float:
            s = sorted(v)
            return s[min(len(s) - 1, int(round(0.95 * (len(s) - 1))))]

        print(f"sidecar={sidecar} backend={getattr(rt.brain, 'backend', 'legacy')}")
        print(f"entities={args.entities} notes={args.notes} registry_kb={reg_kb} seed_s={seed_s:.1f}")
        print(f"list_notes   p50={statistics.median(list_ms):.0f}ms p95={p95(list_ms):.0f}ms max={max(list_ms):.0f}ms")
        print(f"notes_search p50={statistics.median(search_ms):.0f}ms p95={p95(search_ms):.0f}ms max={max(search_ms):.0f}ms")
        try:
            import satz_lock_metrics as lm

            rows = [r for r in lm.STATS.snapshot(top=40)["keys"] if r["lock"] == "store_lock"]
            for r in rows[:6]:
                print(f"store_lock label={r['label']} n={r['count']} wait_p95={r['wait_p95_ms']}ms hold_p95={r['hold_p95_ms']}ms")
        except Exception:
            pass
        rt.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
