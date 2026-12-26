#!/usr/bin/env python3
"""Satz v0.41 history replay benchmark (v1.md §4.1). Synthetic data only; temp profile dirs only.

Reports: top-1 (typed URL probes, address context), recall@5 (URL probes), recall@3 (repeated query
probes, command context), inline precision, sensitive inline count, hidden-row leaks, sidecar `took_ms`
p95 at 100k URLs / 300k visits / 20k queries, `/history/visit` p95 and Chromium import throughput.

    SATZ_MEMORY_KEYRING=1 .venv/bin/python scripts/history_v1_benchmark.py [--quick] [--json-out FILE]
"""
from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "sidecar"))
sys.path.insert(0, str(REPO / "scripts" / "fixtures" / "history_v1"))
os.environ.setdefault("SATZ_MEMORY_KEYRING", "1")
os.environ.setdefault("SATZ_DISABLE_AUTO_NEWS_SYNC", "1")

import generate_fixtures as fx  # noqa: E402
from satz_history import (  # noqa: E402
    _fts_put_query,
    _fts_put_url,
    canonicalize_url,
    compute_query_frecency,
    normalize_query,
    recompute_url_frecency,
)
from satz_sensitive import classify_sensitive_domain  # noqa: E402

DAY = 86400.0


def _runtime(tmp: Path):
    from satz_models import SatzSidecarRuntime

    rt = SatzSidecarRuntime(sgs_root=REPO.parent / "sgs", store_path=tmp / "store.sqlite", start_background_workers=False)
    rt.mail.pipeline.stop_worker()
    rt.passwords.create_profile("Bench", "123456")
    rt._refresh_active_profile_brain()
    rt.history_v1_enabled = True
    return rt


def _p(vals: list[float], q: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    return round(s[min(len(s) - 1, int(round(q * (len(s) - 1))))], 3)


def replay_persona(name: str, *, seed: int = 41) -> dict[str, Any]:
    data = fx.generate_persona(name, seed=seed)
    tmp = Path(tempfile.mkdtemp(prefix="satz_hist_bench_"))
    rt = _runtime(tmp)
    h = rt.history
    rt.store.db.execute("PRAGMA synchronous=OFF")  # replay speed only; /history/visit p95 is measured separately
    end = time.time()
    base = end - fx.DAYS * DAY
    sim = {"t": base}
    h.clock = lambda: sim["t"]
    m = {"url_probes": 0, "top1": 0, "recall5": 0, "q_probes": 0, "q_recall3": 0, "q_recall3_text": 0, "inline_offered": 0,
         "inline_exact": 0, "inline_prefix_ok": 0, "sensitive_inline": 0, "hidden_leaks": 0, "took_ms": []}
    hidden_urls: set[str] = set()
    hidden_queries: set[tuple[str, str]] = set()
    sensitive_urls: set[str] = set()
    try:
        for e in data["events"]:
            sim["t"] = base + float(e["ts"]) * DAY
            typ = e["type"]
            if typ == "visit":
                h.record_visit(e["url"], e["title"], tab_id="tab-1", transition=e["transition"], ts=sim["t"])
                if e.get("sensitive"):
                    sensitive_urls.add(e["url"])
            elif typ == "query":
                h.record_query(e["query"], e["route"], ts=sim["t"])
            elif typ == "hide_url":
                c = canonicalize_url(e["url"])
                row = rt.store.db.execute("SELECT id FROM hist_urls WHERE url_norm = ?", (c["url_norm"],)).fetchone()
                if row:
                    h.hide("url", int(row[0]))
                    hidden_urls.add(c["url_norm"])
            elif typ == "hide_query":
                row = rt.store.db.execute(
                    "SELECT id FROM hist_queries WHERE query_norm = ? AND route = ?", (normalize_query(e["query"]), e["route"])
                ).fetchone()
                if row:
                    h.hide("query", int(row[0]))
                    hidden_queries.add((normalize_query(e["query"]), e["route"]))
            elif typ == "probe_url":
                res = h.suggest(e["prefix"], context="address")
                m["took_ms"].append(float(res["took_ms"]))
                target = canonicalize_url(e["target_url"])["url_norm"]
                inline = res.get("inline")
                ranked = ([canonicalize_url(inline["url"])["url_norm"]] if inline else []) + [
                    canonicalize_url(i["url"])["url_norm"] for i in res["items"] if i["kind"] == "history_url"
                ]
                dedup: list[str] = []
                for u in ranked:
                    if u not in dedup:
                        dedup.append(u)
                m["url_probes"] += 1
                m["top1"] += 1 if dedup[:1] == [target] else 0
                m["recall5"] += 1 if target in dedup[:5] else 0
                if inline:
                    m["inline_offered"] += 1
                    inl = canonicalize_url(inline["url"])["url_norm"]
                    m["inline_exact"] += 1 if inl == target else 0
                    tb = target.split("://", 1)[1].removeprefix("www.")
                    m["inline_prefix_ok"] += 1 if tb.startswith(inline["completion"]) else 0
                    if inline["url"] in sensitive_urls or classify_sensitive_domain(inline["url"]):
                        m["sensitive_inline"] += 1
                m["hidden_leaks"] += _leaks(res, hidden_urls, hidden_queries)
            elif typ == "probe_query":
                res = h.suggest(e["prefix"], context="command")
                m["took_ms"].append(float(res["took_ms"]))
                qs = [(normalize_query(i["query"]), i["route"]) for i in res["items"] if i["kind"] == "history_query"]
                m["q_probes"] += 1
                m["q_recall3"] += 1 if (normalize_query(e["target_query"]), e["route"]) in qs[:3] else 0
                m["q_recall3_text"] += 1 if normalize_query(e["target_query"]) in [x[0] for x in qs[:3]] else 0
                m["hidden_leaks"] += _leaks(res, hidden_urls, hidden_queries)
        # Targeted leak probes: type each hidden row's own host / title words / query text.
        sim["t"] = end
        for norm in hidden_urls:
            row = rt.store.db.execute("SELECT title, host FROM hist_urls WHERE url_norm = ?", (norm,)).fetchone()
            for probe in (row["host"][:5], " ".join(str(row["title"]).split()[:2]), norm.split("://", 1)[1][:12]):
                for ctx in ("address", "command"):
                    m["hidden_leaks"] += _leaks(h.suggest(probe, context=ctx), hidden_urls, hidden_queries)
        for qn, _route in hidden_queries:
            m["hidden_leaks"] += _leaks(h.suggest(qn[:6], context="command"), hidden_urls, hidden_queries)
            m["hidden_leaks"] += _leaks(h.suggest(qn, context="command"), hidden_urls, hidden_queries)
        sizes = {
            "urls": int(rt.store.db.execute("SELECT COUNT(*) FROM hist_urls").fetchone()[0]),
            "visits": int(rt.store.db.execute("SELECT COUNT(*) FROM hist_visits").fetchone()[0]),
            "queries": int(rt.store.db.execute("SELECT COUNT(*) FROM hist_queries").fetchone()[0]),
        }
    finally:
        rt.close()
        shutil.rmtree(tmp, ignore_errors=True)
    return {"persona": name, "stats": data["stats"], "sizes": sizes, **m, "hidden_rows": len(hidden_urls) + len(hidden_queries)}


def _leaks(res: dict[str, Any], hidden_urls: set[str], hidden_queries: set[tuple[str, str]]) -> int:
    n = 0
    inl = res.get("inline")
    if inl and canonicalize_url(inl["url"])["url_norm"] in hidden_urls:
        n += 1
    for it in res.get("items") or []:
        if it["kind"] == "history_url" and canonicalize_url(it["url"])["url_norm"] in hidden_urls:
            n += 1
        if it["kind"] == "history_query" and (normalize_query(it["query"]), it["route"]) in hidden_queries:
            n += 1
    return n


def perf_at_scale(n_urls: int = 100_000, n_visits: int = 300_000, n_queries: int = 20_000, n_probes: int = 1000) -> dict[str, Any]:
    tmp = Path(tempfile.mkdtemp(prefix="satz_hist_perf_"))
    rt = _runtime(tmp)
    h = rt.history
    db = rt.store.db
    rng = random.Random(5)
    now = time.time()
    words = fx._WORDS
    try:
        t_build = time.perf_counter()
        hosts = [f"{rng.choice(words)}{i}.example.{'com' if i % 2 else 'org'}" for i in range(6000)]
        rows = []
        for i in range(n_urls):
            host = hosts[min(len(hosts) - 1, int(rng.paretovariate(0.9)) - 1)] if rng.random() < 0.5 else rng.choice(hosts)
            url = f"https://{host}/{rng.choice(words)}/{i}"
            title = f"{rng.choice(words).title()} {rng.choice(words)} {rng.choice(words)} {i}"
            rows.append((url, url, title, host, host.split(".", 1)[1] if host.count(".") > 1 else host, now - rng.uniform(0, 120) * DAY))
        db.executemany(
            """INSERT INTO hist_urls (url_norm, url, title, host, etld1, visit_count, typed_count, first_visit_ts, last_visit_ts)
               VALUES (?, ?, ?, ?, ?, 0, 0, ?, ?)""",
            [(r[0], r[1], r[2], r[3], r[4], r[5], r[5]) for r in rows],
        )
        ids = [int(r[0]) for r in db.execute("SELECT id FROM hist_urls ORDER BY id")]
        visits = []
        for _ in range(n_visits):
            uid = ids[min(len(ids) - 1, int(rng.paretovariate(0.7)) - 1)] if rng.random() < 0.4 else rng.choice(ids)
            tr = rng.choice(("link", "link", "link", "typed", "bookmark", "reload"))
            visits.append((uid, now - rng.uniform(0, 120) * DAY, tr))
        db.executemany("INSERT INTO hist_visits (url_id, ts, transition) VALUES (?, ?, ?)", visits)
        db.execute(
            """UPDATE hist_urls SET
                 visit_count = (SELECT COUNT(*) FROM hist_visits v WHERE v.url_id = hist_urls.id),
                 typed_count = (SELECT COUNT(*) FROM hist_visits v WHERE v.url_id = hist_urls.id AND v.transition = 'typed'),
                 last_visit_ts = COALESCE((SELECT MAX(ts) FROM hist_visits v WHERE v.url_id = hist_urls.id), last_visit_ts)"""
        )
        for uid, url, title in db.execute("SELECT id, url, title FROM hist_urls").fetchall():
            _fts_put_url(db, int(uid), str(title), canonicalize_url(str(url))["bare"])
        recompute_url_frecency(db, ids, now=now)
        for i in range(n_queries):
            q = " ".join(rng.sample(words, k=rng.randint(2, 4))) + f" {i}"
            uc = rng.randint(1, 8)
            last = now - rng.uniform(0, 120) * DAY
            cur = db.execute(
                "INSERT INTO hist_queries (query_norm, query, route, use_count, first_ts, last_ts, frecency) VALUES (?, ?, 'web_search', ?, ?, ?, ?)",
                (normalize_query(q), q, uc, last, last, compute_query_frecency(uc, last, "web_search", now=now)),
            )
            _fts_put_query(db, int(cur.lastrowid), q)
        db.commit()
        build_s = round(time.perf_counter() - t_build, 2)
        h._invalidate()
        h.suggest("warm", context="address")
        took: list[float] = []
        wall: list[float] = []
        for i in range(n_probes):
            src = rng.choice(rows)
            pool = [src[3], src[2].lower(), rng.choice(words)]
            text = rng.choice(pool)[: rng.randint(1, 6)]
            ctx = "address" if i % 2 else "command"
            t0 = time.perf_counter()
            res = h.suggest(text, context=ctx)
            wall.append((time.perf_counter() - t0) * 1000.0)
            took.append(float(res["took_ms"]))
        rt.store.db.execute("PRAGMA synchronous=FULL")
        visit_ms: list[float] = []
        for i in range(1000):
            host = rng.choice(hosts)
            t0 = time.perf_counter()
            h.record_visit(f"https://{host}/live/{i}", f"Live page {i}", tab_id=f"tab-{i % 7}", transition="link")
            visit_ms.append((time.perf_counter() - t0) * 1000.0)
        return {
            "urls": n_urls, "visits": n_visits, "queries": n_queries, "build_s": build_s,
            "took_ms_p50": _p(took, 0.50), "took_ms_p95": _p(took, 0.95), "took_ms_max": round(max(took), 3),
            "wall_ms_p95": _p(wall, 0.95), "visit_ms_p50": _p(visit_ms, 0.50), "visit_ms_p95": _p(visit_ms, 0.95),
        }
    finally:
        rt.close()
        shutil.rmtree(tmp, ignore_errors=True)


def import_throughput(n_rows: int = 100_000) -> dict[str, Any]:
    from satz_history_import import import_history_file

    tmp = Path(tempfile.mkdtemp(prefix="satz_hist_imp_bench_"))
    rt = _runtime(tmp)
    try:
        now = time.time()
        src = tmp / "fixture_chromium" / "History"
        src.parent.mkdir()
        fx.make_chromium_history(src, fx.synthetic_visits(n_rows, now=now, days=89, hosts=3000))
        t0 = time.perf_counter()
        r1 = import_history_file(rt, src, days=90)
        first_s = round(time.perf_counter() - t0, 2)
        t1 = time.perf_counter()
        r2 = import_history_file(rt, src, days=90)
        rerun_s = round(time.perf_counter() - t1, 2)
        return {"rows": n_rows, "first_s": first_s, "rerun_s": rerun_s, "first": r1.get("imported"),
                "rerun": r2.get("imported"), "idempotent": (r2.get("imported") or {}).get("visits") == 0}
    finally:
        rt.close()
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true", help="replay only one persona and a smaller scale test")
    ap.add_argument("--json-out", default="")
    ap.add_argument("--skip-scale", action="store_true")
    args = ap.parse_args()
    personas = ["developer"] if args.quick else list(fx.PERSONAS)
    reports = [replay_persona(p) for p in personas]
    agg = {k: sum(r[k] for r in reports) for k in ("url_probes", "top1", "recall5", "q_probes", "q_recall3", "q_recall3_text", "inline_offered",
                                                   "inline_exact", "inline_prefix_ok", "sensitive_inline", "hidden_leaks")}
    took_all = [t for r in reports for t in r["took_ms"]]
    summary: dict[str, Any] = {
        "top1": round(agg["top1"] / max(1, agg["url_probes"]), 4),
        "recall5": round(agg["recall5"] / max(1, agg["url_probes"]), 4),
        "query_recall3": round(agg["q_recall3"] / max(1, agg["q_probes"]), 4),
        "query_recall3_text_only": round(agg["q_recall3_text"] / max(1, agg["q_probes"]), 4),
        "inline_precision_exact": round(agg["inline_exact"] / max(1, agg["inline_offered"]), 4),
        "inline_precision_prefix": round(agg["inline_prefix_ok"] / max(1, agg["inline_offered"]), 4),
        "inline_coverage": round(agg["inline_offered"] / max(1, agg["url_probes"]), 4),
        "sensitive_inline": agg["sensitive_inline"],
        "hidden_leaks": agg["hidden_leaks"],
        "replay_took_ms_p95": _p(took_all, 0.95),
        "probes": {"url": agg["url_probes"], "query": agg["q_probes"]},
    }
    per = []
    for r in reports:
        per.append({"persona": r["persona"], "sizes": r["sizes"], "stats": r["stats"],
                    "top1": round(r["top1"] / max(1, r["url_probes"]), 4),
                    "recall5": round(r["recall5"] / max(1, r["url_probes"]), 4),
                    "query_recall3": round(r["q_recall3"] / max(1, r["q_probes"]), 4),
                    "inline_precision_exact": round(r["inline_exact"] / max(1, r["inline_offered"]), 4),
                    "inline_precision_prefix": round(r["inline_prefix_ok"] / max(1, r["inline_offered"]), 4),
                    "sensitive_inline": r["sensitive_inline"], "hidden_leaks": r["hidden_leaks"]})
    out = {"summary": summary, "personas": per}
    if not args.skip_scale:
        out["scale"] = perf_at_scale(**({"n_urls": 20_000, "n_visits": 60_000, "n_queries": 4000, "n_probes": 300} if args.quick else {}))
        out["import"] = import_throughput(20_000 if args.quick else 100_000)
    print(json.dumps(out, indent=2))
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(out, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
