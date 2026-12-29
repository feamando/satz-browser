#!/usr/bin/env python3
"""Brain graph store benchmarks (v0.48 M8, plan v2 §4): synthetic 2k and 10k Brains; prints numbers only.

Measures on the store backend: upsert p50/p95 (through SatzBrain), entity search p95, hot entities p95 with persisted
vectors, vector backfill time, migration time from a generated legacy Brain, and the bundle snapshot size.
Usage: .venv/bin/python scripts/bench_brain_store.py [--sizes 2000 10000] [--skip-vectors]
"""
from __future__ import annotations

import argparse
import os
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(REPO_ROOT / "sidecar"), str(REPO_ROOT / "sidecar" / "planck_vendor"), str(REPO_ROOT.parent / "sgs")]
os.environ.setdefault("SATZ_MEMORY_KEYRING", "1")


def pct(vals: list[float], q: float) -> float:
    s = sorted(vals)
    return s[min(len(s) - 1, int(round(q * (len(s) - 1))))] if s else 0.0


def bench_size(n: int, *, vectors: bool) -> None:
    import satz_brain_migration as mig
    import satz_brain_store as bstore
    from satz_brain import SatzBrain

    tmp = Path(tempfile.mkdtemp(prefix=f"satz_bench_store_{n}_"))
    try:
        d = tmp / "brain"
        d.mkdir()
        b = SatzBrain(d, locked=False, backend="store", sgs_root=REPO_ROOT.parent / "sgs")
        up: list[float] = []
        for i in range(n):
            t = time.perf_counter()
            b.upsert_entity(
                entity_type=("person", "organization", "topic", "place")[i % 4],
                name=f"Bench entity {i:05d}",
                summary=f"Synthetic entity {i} about area {i % 37}, region {i % 11} and hobby {i % 5}.",
                relationships=[{"type": "knows", "target": f"[[Bench entity {(i + 1) % n:05d}]]"}] if i % 3 == 0 else None,
                actor="bench",
            )
            up.append((time.perf_counter() - t) * 1000.0)
        print(f"[{n}] upsert p50={statistics.median(up):.2f}ms p95={pct(up, 0.95):.2f}ms (through SatzBrain, incl. .md write)")

        sq: list[float] = []
        for i in range(50):
            t = time.perf_counter()
            b.search_entities(f"area {i % 37}", limit=20)
            sq.append((time.perf_counter() - t) * 1000.0)
        print(f"[{n}] search_entities p95={pct(sq, 0.95):.1f}ms")

        if vectors:
            enc = b._get_encoder()
            if enc is None or "hash" in type(enc).__name__.lower():
                print(f"[{n}] vectors skipped: Planck13 encoder not available")
            else:
                t = time.perf_counter()
                res = b.backfill_vectors(batch=128)
                print(f"[{n}] vector backfill {res.get('written')} vectors in {time.perf_counter() - t:.1f}s")
                fresh = SatzBrain(d, locked=False, backend="store", sgs_root=REPO_ROOT.parent / "sgs")
                fresh.encoder_if_ready()
                hot: list[float] = []
                for i in range(30):
                    t = time.perf_counter()
                    fresh.load_hot_entities(f"hobby {i % 5} in area {i % 37}", limit=5)
                    hot.append((time.perf_counter() - t) * 1000.0)
                print(f"[{n}] hot entities p50={statistics.median(hot):.1f}ms p95={pct(hot, 0.95):.1f}ms (persisted vectors)")

        snap = tmp / "snapshot.sqlite"
        b._store.backup_to(snap, strip_vectors=True)
        print(f"[{n}] bundle snapshot without vectors: {snap.stat().st_size / (1024 * 1024):.1f} MiB")
        bstore.BrainStore.close_dir(d)

        # Migration from a generated legacy Brain of the same size.
        from test_brain_migration import _generated_brain  # noqa: E402

        ld = tmp / "legacy"
        ld.mkdir()
        _generated_brain(ld, n)
        t = time.perf_counter()
        res = mig.migrate(ld)
        print(f"[{n}] migration {res.outcome} in {time.perf_counter() - t:.2f}s")
        bstore.BrainStore.close_dir(ld)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sizes", nargs="*", type=int, default=[2000, 10000])
    ap.add_argument("--skip-vectors", action="store_true")
    args = ap.parse_args()
    for n in args.sizes:
        bench_size(n, vectors=not args.skip_vectors)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
