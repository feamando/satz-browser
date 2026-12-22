"""M5 Stage 2 Discover: live open tabs, search backend candidates, and locale data seeds (provider-agnostic)."""
from __future__ import annotations

import json
import sqlite3
import urllib.parse
from pathlib import Path
from typing import Any

from satz_tools.chat_intent import get_dismissed_domains
from satz_tools.shop_m0_spike import MAX_M0_SOURCES, registrable_domain

SEEDS_DATA_PATH = Path(__file__).resolve().parent / "data" / "shop_seeds.json"


def load_shop_seeds() -> list[dict[str, Any]]:
    try:
        raw = json.loads(SEEDS_DATA_PATH.read_text(encoding="utf-8"))
        seeds = raw.get("seeds") if isinstance(raw, dict) else []
        return [s for s in (seeds or []) if isinstance(s, dict) and s.get("domain") and s.get("url_template")]
    except Exception:
        return []


def _format_seed_url(url_template: str, query: str) -> str:
    clean_q = str(query or "").strip()
    enc = urllib.parse.quote_plus(clean_q)
    return str(url_template or "").replace("{query}", enc)


def _match_seed_keywords(seed: dict[str, Any], query_lower: str) -> int:
    kws = [str(k).lower() for k in (seed.get("keywords") or []) if k]
    return sum(1 for kw in kws if kw in query_lower)


def _classify_open_tab_dom(runtime: Any, tab: dict[str, Any]) -> dict[str, Any] | None:
    """Checks an already-open site tab via the read-only execute_tab_action path (no reload/navigation)."""
    tid = str(tab.get("tab_id") or tab.get("id") or "").strip()
    url = str(tab.get("url") or "").strip()
    if not tid or not url.startswith(("http://", "https://")):
        return None
    parsed_u = urllib.parse.urlsplit(url)
    expected_origin = f"{parsed_u.scheme}://{parsed_u.netloc}" if parsed_u.scheme and parsed_u.netloc else ""
    try:
        res = runtime.call_webview_bridge(
            "POST",
            "/tab/action",
            {
                "tab_id": tid,
                "expected_origin": expected_origin,
                "action_kind": "capture_products",
                "target": "",
                "value": "",
            },
            timeout=5.0,
        )
    except Exception:
        return None
    if not isinstance(res, dict) or not res.get("ok"):
        return None
    raw_res = res.get("result")
    parsed: dict[str, Any] = {}
    if isinstance(raw_res, str):
        try:
            parsed = json.loads(raw_res)
        except Exception:
            parsed = {}
    elif isinstance(raw_res, dict):
        parsed = raw_res
    if parsed.get("status") == "captured" and int(parsed.get("product_count") or 0) >= 4:
        return parsed
    return None


def discover_shop_sources(
    runtime: Any,
    *,
    query: str,
    conversation_id: str = "",
    db: sqlite3.Connection | None = None,
    open_tabs: list[dict[str, Any]] | None = None,
    locale: str = "en",
    max_sources: int = MAX_M0_SOURCES,
    inspect_open_tabs: bool = True,
) -> dict[str, Any]:
    """
    Discovers up to `max_sources` (<= 6) deduplicated candidate sources in Stage 2 order:
    1. Open tabs classified as live product listings on the current DOM
    2. Real search backend hits (`auto_fetch_limit=0`, candidates only)
    3. Seed templates loaded from `data/shop_seeds.json` for `locale` (never ranking above discovered hits)

    Enforces G6 (zero merchant rules in code), G3 (max 6 domains), and Privacy (only user query terms outbound).
    """
    from satz_web_harness import WebSearchSessionHarness

    clean_q = " ".join(str(query or "").strip().split())
    if not clean_q:
        return {"ok": False, "error": "Empty shopping query.", "candidates": [], "search_backend": ""}

    cap_lim = max(1, min(int(max_sources or MAX_M0_SOURCES), MAX_M0_SOURCES))
    dismissed = set(get_dismissed_domains(db, conversation_id)) if (db is not None and conversation_id) else set()
    seen_domains: set[str] = set()
    candidates: list[dict[str, Any]] = []

    def _add_candidate(dom: str, url: str, title: str, origin_kind: str, *, tab_id: str = "", pre_captured: dict[str, Any] | None = None) -> bool:
        d = registrable_domain(url) or str(dom or "").strip().lower().removeprefix("www.")
        if not d or d in dismissed or d in seen_domains:
            return False
        if not url.startswith(("http://", "https://")):
            return False
        seen_domains.add(d)
        cand: dict[str, Any] = {
            "domain": d,
            "url": url,
            "title": str(title or d).strip()[:160],
            "candidate_origin": origin_kind,
        }
        if tab_id:
            cand["tab_id"] = tab_id
        if pre_captured is not None:
            cand["pre_captured"] = pre_captured
        candidates.append(cand)
        return len(candidates) >= cap_lim

    # 1. Live open tabs classified via Stage 3 DOM classifier
    if inspect_open_tabs and open_tabs:
        for tab in open_tabs:
            u_t = str(tab.get("url") or "").strip()
            d_t = registrable_domain(u_t)
            if not u_t.startswith(("http://", "https://")) or not d_t or d_t in dismissed or d_t in seen_domains:
                continue
            cap_tab = _classify_open_tab_dom(runtime, tab)
            if cap_tab is not None:
                if _add_candidate(
                    d_t,
                    u_t,
                    str(tab.get("title") or d_t),
                    "open_tab",
                    tab_id=str(tab.get("tab_id") or tab.get("id") or ""),
                    pre_captured=cap_tab,
                ):
                    return {"ok": True, "query": clean_q, "search_backend": "open_tab", "candidates": candidates}

    # 2. Live search backend candidates (zero crawler fetches: auto_fetch_limit=0)
    search_backend = ""
    search_err = ""
    try:
        harness = WebSearchSessionHarness(
            runtime=runtime,
            combined_sources=[],
            hydrated_sources=[],
            used_source_ids=[],
            cited_web_sources=[],
            source_stats_list=[],
            conversation_id=conversation_id or "shop-discover",
            allow_web_tools=True,
            user_msg=clean_q,
        )
        res = harness.execute_web_search(
            clean_q,
            max_results=max(cap_lim * 2, 10),
            auto_fetch_limit=0,
        )
        search_backend = str(res.get("search_backend") or "")
        search_err = str(res.get("error") or "")
        for hit in list(res.get("results") or []):
            u = str(hit.get("url") or "").strip()
            dom = registrable_domain(u) or str(hit.get("domain") or "").strip().lower()
            if _add_candidate(dom, u, str(hit.get("title") or dom), "search_backend"):
                return {
                    "ok": True,
                    "query": clean_q,
                    "search_backend": search_backend,
                    "error": search_err,
                    "candidates": candidates,
                }
    except Exception as exc:
        search_err = str(exc)

    # 3. Data-driven locale seed candidates (only fill remaining slots, never rank above live hits)
    loc_low = str(locale or "en").strip().lower().split("-")[0]
    q_low = clean_q.lower()
    seeds = load_shop_seeds()
    scored_seeds: list[tuple[int, int, dict[str, Any]]] = []
    for idx_s, sd in enumerate(seeds):
        locs = [str(x).lower() for x in (sd.get("locales") or [])]
        if loc_low not in locs and "default" not in locs:
            continue
        loc_fit = 1 if loc_low in locs else 0
        kw_hits = _match_seed_keywords(sd, q_low)
        scored_seeds.append((kw_hits * 2 + loc_fit, -idx_s, sd))
    scored_seeds.sort(reverse=True)

    for _score, _neg_i, sd in scored_seeds:
        u_seed = _format_seed_url(str(sd.get("url_template") or ""), clean_q)
        dom_seed = registrable_domain(u_seed) or str(sd.get("domain") or "").lower()
        if _add_candidate(dom_seed, u_seed, dom_seed, "seed"):
            break

    return {
        "ok": True,
        "query": clean_q,
        "search_backend": search_backend,
        "error": search_err,
        "candidates": candidates[:cap_lim],
    }
