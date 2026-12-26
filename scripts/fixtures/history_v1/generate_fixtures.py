#!/usr/bin/env python3
"""Synthetic fixtures for Satz v0.41 browsing history (v1.md §4.1, §4.2). Synthetic data only.

1. Replay logs: 3 personas x 120 days (~25k visits, ~2k queries, 300 "what the user typed next" probes
   each), invented `*.example.com` / `*.example.org` hosts plus a few well-known public hosts and two
   hosts from `sidecar/data/sensitive_domains.txt` (to prove D5).
2. Browser history databases in each schema the importer reads (Chromium `History`, Firefox
   `places.sqlite`, Safari `History.db`) with invented URLs and titles.

Deterministic (seeded). Usage:
    python3 scripts/fixtures/history_v1/generate_fixtures.py --out <dir>          # writes replay_*.json
    python3 scripts/fixtures/history_v1/generate_fixtures.py --out <dir> --browser-dbs
"""
from __future__ import annotations

import argparse
import json
import random
import sqlite3
from pathlib import Path
from typing import Any

DAYS = 120
DAY = 86400.0
URL_PROBE_WINDOW_DAYS = 40  # typed-URL probes come from the last 40 days (enough repeat typed visits for 200 probes)
QUERY_PROBE_WINDOW_DAYS = 20
HIDE_AT_DAYS_BEFORE_END = 45  # Shift+Delete happens before every probe
PRIMARY_ROUTE_SHARE = 0.85

# (host, display name, weight, typed_affinity, deep pages, sensitive, favourite deep page typed directly)
PERSONAS: dict[str, dict[str, Any]] = {
    "developer": {
        "sites": [
            ("github.com", "GitHub", 30, 0.55, 60, False, "satz-labs/satz-browser"),
            ("docs.example.com", "Example Docs", 18, 0.45, 80, False, ""),
            ("en.wikipedia.org", "Wikipedia", 8, 0.20, 120, False, ""),
            ("stackoverflow.com", "Stack Overflow", 10, 0.10, 150, False, ""),
            ("ci.example.org", "Example CI", 9, 0.60, 30, False, "pipelines/main"),
            ("tracker.example.com", "Tracker", 12, 0.50, 70, False, "board/sprint"),
            ("mail.example.org", "Example Mail", 14, 0.70, 10, False, ""),
            ("crates.example.org", "Crates Index", 5, 0.30, 50, False, ""),
            ("news.ycombinator.com", "Hacker News", 7, 0.65, 40, False, ""),
            ("gist.example.com", "Gists", 3, 0.25, 20, False, ""),
            ("chase.com", "Chase", 3, 0.80, 6, True, ""),
            ("cloud.example.com", "Cloud Console", 6, 0.40, 40, False, "projects/satz"),
            ("blog.example.org", "Engineering Blog", 4, 0.15, 60, False, ""),
            ("youtube.com", "YouTube", 5, 0.50, 80, False, ""),
            ("translate.example.com", "Translate", 3, 0.55, 2, False, ""),
        ],
        "queries": [
            "tauri webview2 history changed", "wkwebview kvo url", "rust objc2 block2 example", "sqlite fts5 prefix index",
            "python unittest mock patch", "frecency algorithm firefox", "cargo test single test", "webview2 capture preview",
            "github actions cache rust", "typescript abort controller debounce", "aria combobox pattern", "public suffix list",
        ],
    },
    "student": {
        "sites": [
            ("en.wikipedia.org", "Wikipedia", 25, 0.35, 300, False, ""),
            ("campus.example.edu", "Campus Portal", 15, 0.70, 30, False, "courses/current"),
            ("library.example.org", "Library", 9, 0.50, 60, False, ""),
            ("scholar.example.com", "Scholar Search", 12, 0.40, 120, False, ""),
            ("notes.example.com", "Course Notes", 10, 0.30, 90, False, ""),
            ("video.example.org", "Lecture Video", 10, 0.20, 80, False, ""),
            ("youtube.com", "YouTube", 12, 0.45, 150, False, ""),
            ("reddit.com", "Reddit", 8, 0.60, 120, False, ""),
            ("mail.example.org", "Example Mail", 9, 0.75, 8, False, ""),
            ("jobs.example.com", "Job Board", 4, 0.30, 50, False, ""),
            ("monzo.com", "Monzo", 3, 0.80, 5, True, ""),
            ("housing.example.org", "Housing", 3, 0.40, 20, False, ""),
            ("maps.example.com", "Maps", 5, 0.50, 40, False, ""),
            ("dictionary.example.com", "Dictionary", 6, 0.55, 100, False, ""),
        ],
        "queries": [
            "photosynthesis light reactions", "apa citation website", "linear algebra eigenvalues", "cheap flights december",
            "library opening hours", "thesis template latex", "how to write an abstract", "student discount laptop",
            "french revolution causes", "statistics p value meaning", "part time jobs campus", "rent split calculator",
        ],
    },
    "shopper": {
        "sites": [
            ("shop.example.com", "Example Shop", 20, 0.50, 200, False, "cart"),
            ("news.example.org", "Example News", 18, 0.65, 150, False, ""),
            ("deals.example.com", "Deals", 10, 0.45, 100, False, ""),
            ("recipes.example.org", "Recipes", 9, 0.35, 120, False, ""),
            ("weather.example.com", "Weather", 8, 0.80, 5, False, ""),
            ("youtube.com", "YouTube", 10, 0.50, 120, False, ""),
            ("en.wikipedia.org", "Wikipedia", 5, 0.20, 80, False, ""),
            ("mail.example.org", "Example Mail", 12, 0.70, 10, False, ""),
            ("bank.example.com", "Example Bank", 4, 0.75, 8, False, ""),
            ("travel.example.org", "Travel", 6, 0.40, 70, False, ""),
            ("chase.com", "Chase", 3, 0.85, 6, True, ""),
            ("sports.example.com", "Sports", 7, 0.55, 90, False, "scores/live"),
            ("garden.example.org", "Garden Shop", 3, 0.30, 50, False, ""),
            ("stream.example.com", "Streaming", 6, 0.60, 60, False, ""),
        ],
        "queries": [
            "winter boots waterproof", "pasta recipe quick", "weather weekend", "best robot vacuum",
            "train tickets berlin", "gift ideas for dad", "air fryer chicken", "black friday tv deals",
            "how long to boil eggs", "garden tools sale", "flight status lh400", "christmas markets near me",
        ],
    },
}
_WORDS = ("guide overview release notes setup intro advanced faq pricing team roadmap issue review report summary "
          "chapter lecture week project config install update tips history schedule results gallery archive").split()
_QUERY_ROUTES = (("web_search", 0.62), ("ask", 0.22), ("brain", 0.05), ("notes", 0.05), ("command", 0.06))
_SLUG_CHARS = "abcdefghijklmnopqrstuvwxyz"


def _pick(rng: random.Random, items: list[tuple[Any, float]]) -> Any:
    total = sum(w for _, w in items)
    x = rng.random() * total
    for it, w in items:
        x -= w
        if x <= 0:
            return it
    return items[-1][0]


def _deep_pages(rng: random.Random, host: str, name: str, n: int) -> list[tuple[str, str]]:
    pages = []
    for i in range(n):
        w1, w2 = rng.choice(_WORDS), rng.choice(_WORDS)
        slug = f"{w1}-{w2}-{i}"
        section = rng.choice(("docs", "wiki", "item", "post", "page", "article"))
        pages.append((f"https://{host}/{section}/{slug}", f"{w1.title()} {w2} | {name}"))
    return pages


_SYLLABLES = ("ka", "lo", "mi", "ten", "ra", "vo", "sel", "du", "fin", "ga", "por", "ne", "sti", "bu", "rek", "ma",
              "lin", "to", "zar", "ve", "kul", "pa", "dor", "si", "mon", "tre", "ha", "bel", "qui", "nor")


def _lexicon(rng: random.Random, n: int = 420) -> list[str]:
    """Invented words (2-3 syllables) so synthetic queries collide on prefixes about as often as natural text.

    Fixture v1 composed every query from the 30 page words above, so even 6-character prefixes matched
    dozens of queries; see NOTES_v0.41 "Findings" for before/after numbers.
    """
    words: list[str] = []
    seen: set[str] = set()
    while len(words) < n:
        w = "".join(rng.choice(_SYLLABLES) for _ in range(rng.randint(2, 3)))
        if w not in seen:
            seen.add(w)
            words.append(w)
    return words


def _query_vocab(rng: random.Random, seeds: list[str], n: int = 260) -> list[str]:
    lex = _lexicon(rng)
    lex_w = [(w, 1.0 / (i + 1) ** 0.6) for i, w in enumerate(lex)]
    out = list(seeds)
    seen = set(out)
    while len(out) < n:
        q = " ".join(_pick(rng, lex_w) for _ in range(rng.randint(2, 4)))
        if q not in seen:
            seen.add(q)
            out.append(q)
    return out


def generate_persona(name: str, *, seed: int = 41) -> dict[str, Any]:
    """Returns {"persona", "events": [...], "stats"}; event ts are day offsets in [0, 120)."""
    spec = PERSONAS[name]
    rng = random.Random(f"{seed}:{name}")
    sites = []
    for host, label, weight, typed_aff, n_deep, sens, fav in spec["sites"]:
        root = (f"https://{'www.' if host in ('youtube.com', 'reddit.com', 'chase.com', 'monzo.com') else ''}{host}/", label)
        fav_url = (f"https://{host}/{fav}", f"{fav.split('/')[-1].replace('-', ' ').title()} | {label}") if fav else None
        sites.append({"host": host, "label": label, "weight": float(weight), "typed": typed_aff, "root": root,
                      "fav": fav_url, "deep": _deep_pages(rng, host, label, n_deep), "sensitive": sens})
    # Drift: two low-weight sites appear only in the last 30 days, one site fades after day 60.
    late = {sites[-1]["host"], sites[-2]["host"]}
    fade = sites[3]["host"]
    vocab = _query_vocab(rng, spec["queries"])
    q_weights = [(q, 1.0 / (i + 1) ** 0.9) for i, q in enumerate(vocab)]
    # Fixture v2: a query's route is mostly a property of the text (asking a model vs searching the web).
    primary_route = {q: _pick(rng, list(_QUERY_ROUTES)) for q in vocab}
    events: list[dict[str, Any]] = []
    typed_hist: dict[str, int] = {}
    query_hist: dict[tuple[str, str], int] = {}
    n_visits = n_queries = 0
    for day in range(DAYS):
        active = [s for s in sites if not (s["host"] in late and day < DAYS - 30) and not (s["host"] == fade and day > 60)]
        site_w = [(s, s["weight"]) for s in active]
        n_sessions = rng.randint(9, 15)
        for _s in range(n_sessions):
            t = day + rng.uniform(0.30, 0.95)
            site = _pick(rng, site_w)
            entry_typed = rng.random() < site["typed"]
            if entry_typed:
                dest = site["fav"] if (site["fav"] and rng.random() < 0.35) else site["root"]
                events.append({"type": "visit", "url": dest[0], "title": dest[1], "transition": "typed", "ts": t,
                               "sensitive": site["sensitive"]})
                typed_hist[dest[0]] = typed_hist.get(dest[0], 0) + 1
            else:
                tr = _pick(rng, [("bookmark", 0.25), ("link", 0.55), ("agent", 0.08), ("suggestion", 0.12)])
                dest = site["root"] if rng.random() < 0.4 else rng.choice(site["deep"])
                events.append({"type": "visit", "url": dest[0], "title": dest[1], "transition": tr, "ts": t,
                               "sensitive": site["sensitive"]})
            n_visits += 1
            for _v in range(rng.randint(9, 25)):
                t += rng.uniform(0.0005, 0.004)
                if rng.random() < 0.82:
                    page = rng.choice(site["deep"][: max(5, int(len(site["deep"]) * rng.uniform(0.2, 1.0)))])
                    tr = _pick(rng, [("link", 0.80), ("back_forward", 0.10), ("reload", 0.05), ("spa", 0.05)])
                else:
                    site = _pick(rng, site_w)
                    page = rng.choice(site["deep"])
                    tr = "link"
                events.append({"type": "visit", "url": page[0], "title": page[1], "transition": tr, "ts": t,
                               "sensitive": site["sensitive"]})
                n_visits += 1
        for _q in range(rng.randint(12, 22)):
            q = _pick(rng, q_weights)
            route = primary_route[q] if rng.random() < PRIMARY_ROUTE_SHARE else _pick(rng, list(_QUERY_ROUTES))
            events.append({"type": "query", "query": q, "route": route, "ts": day + rng.uniform(0.3, 0.95)})
            query_hist[(q, route)] = query_hist.get((q, route), 0) + 1
            n_queries += 1
    events.sort(key=lambda e: e["ts"])

    # Probes: repeated typed destinations and repeated queries in the last 20 days, with the history before them.
    probe_rng = random.Random(f"{seed}:{name}:probes")
    seen_typed: dict[str, int] = {}
    seen_q: dict[tuple[str, str], int] = {}
    url_cands: list[int] = []
    q_cands: list[int] = []
    for i, e in enumerate(events):
        if e["type"] == "visit" and e["transition"] == "typed":
            if e["ts"] >= DAYS - URL_PROBE_WINDOW_DAYS and seen_typed.get(e["url"], 0) >= 1:
                url_cands.append(i)
            seen_typed[e["url"]] = seen_typed.get(e["url"], 0) + 1
        elif e["type"] == "query":
            key = (e["query"], e["route"])
            if e["ts"] >= DAYS - QUERY_PROBE_WINDOW_DAYS and seen_q.get(key, 0) >= 1 and e["route"] in ("web_search", "ask", "command"):
                q_cands.append(i)
            seen_q[key] = seen_q.get(key, 0) + 1
    url_probe_idx = set(probe_rng.sample(url_cands, k=min(200, len(url_cands))))
    q_probe_idx = set(probe_rng.sample(q_cands, k=min(100, len(q_cands))))
    probe_targets = {events[i]["url"] for i in url_probe_idx}
    out_events: list[dict[str, Any]] = []
    hide_done = False
    for i, e in enumerate(events):
        if not hide_done and e["ts"] >= DAYS - HIDE_AT_DAYS_BEFORE_END:
            # Shift+Delete a few rows the user will never see again (never a probe target).
            pool = sorted({x["url"] for x in events[:i] if x["type"] == "visit" and x["url"] not in probe_targets
                           and x["transition"] != "typed"})
            for u in probe_rng.sample(pool, k=min(10, len(pool))):
                out_events.append({"type": "hide_url", "url": u, "ts": e["ts"]})
            qpool = sorted({(x["query"], x["route"]) for x in events[:i] if x["type"] == "query"
                            and x["route"] not in ("web_search", "ask", "command")})
            for q, r in probe_rng.sample(qpool, k=min(5, len(qpool))):
                out_events.append({"type": "hide_query", "query": q, "route": r, "ts": e["ts"]})
            hide_done = True
        if i in url_probe_idx:
            bare = e["url"].split("://", 1)[1].removeprefix("www.")
            out_events.append({"type": "probe_url", "prefix": bare[: probe_rng.randint(1, 6)], "target_url": e["url"],
                               "sensitive": e["sensitive"], "ts": e["ts"] - 0.00001})
        if i in q_probe_idx:
            out_events.append({"type": "probe_query", "prefix": e["query"][: probe_rng.randint(1, 6)],
                               "target_query": e["query"], "route": e["route"], "ts": e["ts"] - 0.00001})
        out_events.append(e)
    return {
        "persona": name,
        "events": out_events,
        "stats": {"visits": n_visits, "queries": n_queries, "url_probes": len(url_probe_idx), "query_probes": len(q_probe_idx)},
    }


# ---------------------------------------------------------------------------
# Browser history databases (importer fixtures)
# ---------------------------------------------------------------------------

CHROMIUM_EPOCH_OFFSET = 11644473600.0
SAFARI_EPOCH_OFFSET = 978307200.0


def synthetic_visits(n: int, *, now: float, days: int = 120, seed: int = 7, hosts: int = 400) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    host_list = [f"site{h}.example.{'com' if h % 2 else 'org'}" for h in range(hosts)]
    out = []
    for i in range(n):
        h = host_list[min(hosts - 1, int(rng.paretovariate(1.2)) - 1)] if rng.random() < 0.7 else rng.choice(host_list)
        path = "" if rng.random() < 0.3 else f"page/{rng.randint(0, 300)}"
        out.append({"url": f"https://{h}/{path}", "title": f"Synthetic page {path or 'home'} on {h}",
                    "ts": now - rng.uniform(0, days) * DAY, "typed": rng.random() < 0.15})
    return out


def make_chromium_history(path: Path, visits: list[dict[str, Any]], *, searches: list[tuple[str, str]] = ()) -> None:
    conn = sqlite3.connect(str(path))
    conn.executescript(
        """
        CREATE TABLE urls(id INTEGER PRIMARY KEY AUTOINCREMENT, url LONGVARCHAR, title LONGVARCHAR,
          visit_count INTEGER DEFAULT 0 NOT NULL, typed_count INTEGER DEFAULT 0 NOT NULL,
          last_visit_time INTEGER NOT NULL, hidden INTEGER DEFAULT 0 NOT NULL);
        CREATE TABLE visits(id INTEGER PRIMARY KEY, url INTEGER NOT NULL, visit_time INTEGER NOT NULL,
          from_visit INTEGER, transition INTEGER DEFAULT 0 NOT NULL, segment_id INTEGER, visit_duration INTEGER DEFAULT 0 NOT NULL);
        CREATE TABLE keyword_search_terms (keyword_id INTEGER NOT NULL, url_id INTEGER NOT NULL, term LONGVARCHAR NOT NULL,
          normalized_term LONGVARCHAR NOT NULL);
        """
    )
    ids: dict[str, int] = {}
    for v in visits:
        vt = int((v["ts"] + CHROMIUM_EPOCH_OFFSET) * 1_000_000)
        if v["url"] not in ids:
            cur = conn.execute("INSERT INTO urls(url, title, last_visit_time) VALUES (?, ?, ?)", (v["url"], v["title"], vt))
            ids[v["url"]] = int(cur.lastrowid)
        uid = ids[v["url"]]
        core = 1 if v.get("typed") else 0
        conn.execute("INSERT INTO visits(url, visit_time, transition) VALUES (?, ?, ?)", (uid, vt, core | 0x30000000))
        conn.execute("UPDATE urls SET visit_count = visit_count + 1, typed_count = typed_count + ?, last_visit_time = MAX(last_visit_time, ?) WHERE id = ?",
                     (core, vt, uid))
    for term, url in searches:
        uid = ids.get(url)
        if uid:
            conn.execute("INSERT INTO keyword_search_terms VALUES (2, ?, ?, ?)", (uid, term, term.lower()))
    conn.commit()
    conn.close()


def make_firefox_places(path: Path, visits: list[dict[str, Any]]) -> None:
    conn = sqlite3.connect(str(path))
    conn.executescript(
        """
        PRAGMA journal_mode=WAL;
        CREATE TABLE moz_places (id INTEGER PRIMARY KEY, url LONGVARCHAR, title LONGVARCHAR, rev_host LONGVARCHAR,
          visit_count INTEGER DEFAULT 0, hidden INTEGER DEFAULT 0 NOT NULL, typed INTEGER DEFAULT 0 NOT NULL,
          frecency INTEGER DEFAULT -1 NOT NULL, last_visit_date INTEGER, guid TEXT);
        CREATE TABLE moz_historyvisits (id INTEGER PRIMARY KEY, from_visit INTEGER, place_id INTEGER,
          visit_date INTEGER, visit_type INTEGER, session INTEGER);
        """
    )
    ids: dict[str, int] = {}
    for v in visits:
        vd = int(v["ts"] * 1_000_000)
        if v["url"] not in ids:
            cur = conn.execute("INSERT INTO moz_places(url, title, last_visit_date) VALUES (?, ?, ?)", (v["url"], v["title"], vd))
            ids[v["url"]] = int(cur.lastrowid)
        conn.execute("INSERT INTO moz_historyvisits(place_id, visit_date, visit_type) VALUES (?, ?, ?)",
                     (ids[v["url"]], vd, 2 if v.get("typed") else 1))
    conn.commit()
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.execute("PRAGMA journal_mode=DELETE")
    conn.close()


def make_safari_history(path: Path, visits: list[dict[str, Any]]) -> None:
    conn = sqlite3.connect(str(path))
    conn.executescript(
        """
        CREATE TABLE history_items (id INTEGER PRIMARY KEY AUTOINCREMENT, url TEXT NOT NULL UNIQUE, domain_expansion TEXT NULL,
          visit_count INTEGER NOT NULL);
        CREATE TABLE history_visits (id INTEGER PRIMARY KEY AUTOINCREMENT, history_item INTEGER NOT NULL, visit_time REAL NOT NULL,
          title TEXT NULL, load_successful BOOLEAN NOT NULL DEFAULT 1, http_non_get BOOLEAN NOT NULL DEFAULT 0,
          redirect_source INTEGER NULL UNIQUE, redirect_destination INTEGER NULL UNIQUE);
        """
    )
    ids: dict[str, int] = {}
    for v in visits:
        if v["url"] not in ids:
            cur = conn.execute("INSERT INTO history_items(url, visit_count) VALUES (?, 0)", (v["url"],))
            ids[v["url"]] = int(cur.lastrowid)
        conn.execute("INSERT INTO history_visits(history_item, visit_time, title) VALUES (?, ?, ?)",
                     (ids[v["url"]], v["ts"] - SAFARI_EPOCH_OFFSET, v["title"]))
    conn.commit()
    conn.close()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", required=True)
    ap.add_argument("--browser-dbs", action="store_true")
    ap.add_argument("--seed", type=int, default=41)
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for name in PERSONAS:
        data = generate_persona(name, seed=args.seed)
        (out / f"replay_{name}.json").write_text(json.dumps(data), encoding="utf-8")
        print(name, data["stats"])
    if args.browser_dbs:
        import time as _t

        vis = synthetic_visits(2000, now=_t.time())
        make_chromium_history(out / "History", vis)
        make_firefox_places(out / "places.sqlite", vis)
        make_safari_history(out / "History.db", vis)
        print("browser dbs written")


if __name__ == "__main__":
    main()
