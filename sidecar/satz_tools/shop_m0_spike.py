"""
Minimal M0 In-App Capture Spike Harness (v0.27 Gate).

Strictly scoped to M0:
- Discovery via the live search backend (`WebSearchSessionHarness`, zero HTTP page fetches).
- Render-only capture exclusively through the desktop WebView bridge (`/tab/shop_capture` ->
  `execute_tab_action` with `action_kind="capture_products"`). Never falls back to HTTP/curl.
- Enforces G1 (challenge/consent/login stop, keep tab open, zero retries/alternate host requests),
  G2 (active request only, zero timers/schedulers), G3 (<= 6 sources per category), G6 (zero
  merchant/retailer literals in code).
"""
from __future__ import annotations

import platform
import time
import urllib.parse
from typing import Any

DEFAULT_M0_CATEGORIES: tuple[str, ...] = ("hats", "hiking boots", "cookware")
MAX_M0_SOURCES: int = 6
MAX_M0_WAIT_MS: int = 15_000

_TWO_PART_PUBLIC_SUFFIXES: frozenset[str] = frozenset(
    {
        "co.uk",
        "org.uk",
        "ac.uk",
        "co.jp",
        "ne.jp",
        "or.jp",
        "com.au",
        "net.au",
        "org.au",
        "co.nz",
        "co.kr",
        "com.br",
        "com.mx",
        "co.in",
        "co.za",
    }
)


def registrable_domain(url_or_host: str) -> str:
    raw = str(url_or_host or "").strip().lower()
    if not raw:
        return ""
    host = raw
    if "://" in raw:
        host = (urllib.parse.urlparse(raw).hostname or "").strip().lower()
    else:
        host = raw.split("/")[0].split(":")[0].strip().lower()
    host = host.strip(".")
    if not host:
        return ""
    parts = [p for p in host.split(".") if p]
    if parts and parts[0] in ("www", "m", "mobile", "shop"):
        parts = parts[1:]
    if len(parts) <= 2:
        return ".".join(parts)
    tail2 = ".".join(parts[-2:])
    if tail2 in _TWO_PART_PUBLIC_SUFFIXES and len(parts) >= 3:
        return ".".join(parts[-3:])
    return tail2


def discover_m0_sources(
    runtime: Any,
    conversation_id: str,
    query: str,
    *,
    max_sources: int = MAX_M0_SOURCES,
) -> dict[str, Any]:
    """Queries the active search backend with zero crawler fetches and deduplicates by domain."""
    from satz_web_harness import WebSearchSessionHarness

    cap_lim = max(1, min(int(max_sources or MAX_M0_SOURCES), MAX_M0_SOURCES))
    clean_q = str(query or "").strip()
    if not clean_q:
        return {"ok": False, "error": "Query is empty.", "candidates": [], "search_backend": ""}

    harness = WebSearchSessionHarness(
        runtime=runtime,
        combined_sources=[],
        hydrated_sources=[],
        used_source_ids=[],
        cited_web_sources=[],
        source_stats_list=[],
        conversation_id=conversation_id or "m0-spike",
        allow_web_tools=True,
        user_msg=clean_q,
    )
    res = harness.execute_web_search(
        clean_q,
        max_results=max(cap_lim * 2, 8),
        auto_fetch_limit=0,
    )
    raw_hits = list(res.get("results") or [])
    seen_domains: set[str] = set()
    candidates: list[dict[str, Any]] = []
    for hit in raw_hits:
        u = str(hit.get("url") or "").strip()
        if not u.startswith(("http://", "https://")):
            continue
        dom = registrable_domain(u) or str(hit.get("domain") or "").strip().lower()
        if not dom or dom in seen_domains:
            continue
        seen_domains.add(dom)
        candidates.append(
            {
                "domain": dom,
                "url": u,
                "title": str(hit.get("title") or dom).strip(),
                "snippet": str(hit.get("snippet") or "").strip()[:240],
            }
        )
        if len(candidates) >= cap_lim:
            break

    return {
        "ok": bool(res.get("ok", True)),
        "query": clean_q,
        "search_backend": str(res.get("search_backend") or ""),
        "candidates": candidates,
        "error": str(res.get("error") or ""),
        "failover_notes": list(res.get("failover_notes") or []),
    }


def _pct_str(num: int, den: int) -> str:
    if den <= 0:
        return "0/0 (0%)"
    pct = int(round((float(num) / float(den)) * 100.0))
    return f"{num}/{den} ({pct}%)"


def _run_webview_shop_capture(
    runtime: Any,
    *,
    conversation_id: str,
    url: str,
    wait_ms: int,
    focus_during_capture: bool,
    tab_id: str = "",
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "conversation_id": conversation_id,
        "url": url,
        "wait_ms": max(600, min(int(wait_ms), MAX_M0_WAIT_MS)),
        "focus_during_capture": bool(focus_during_capture),
    }
    if tab_id:
        payload["tab_id"] = tab_id
    return runtime.call_webview_bridge(
        "POST",
        "/tab/shop_capture",
        payload,
        timeout=max(10.0, float(payload["wait_ms"]) / 1000.0 + 10.0),
    )


def run_m0_category_spike(
    runtime: Any,
    *,
    conversation_id: str,
    category: str,
    wait_ms: int = MAX_M0_WAIT_MS,
    probe_focused_on_empty: bool = True,
    max_sources: int = MAX_M0_SOURCES,
    challenged_domains: set[str] | None = None,
) -> dict[str, Any]:
    disc = discover_m0_sources(runtime, conversation_id, category, max_sources=max_sources)
    candidates = list(disc.get("candidates") or [])[:MAX_M0_SOURCES]
    if challenged_domains is None:
        challenged_domains = set()
    rows: list[dict[str, Any]] = []
    bridge_unavailable = False

    for cand in candidates:
        dom = str(cand["domain"])
        url = str(cand["url"])

        # G1: Never send a second request to a host that already challenged/required login/consent.
        if dom in challenged_domains:
            rows.append(
                {
                    "domain": dom,
                    "url": url,
                    "tab_id": "",
                    "status": "needs_user",
                    "extractor_tier": "none",
                    "product_count": 0,
                    "price_count": 0,
                    "image_count": 0,
                    "price_coverage": "0/0 (0%)",
                    "image_coverage": "0/0 (0%)",
                    "time_to_capture_ms": 0,
                    "challenge_or_consent": "host_challenged_earlier",
                    "challenge_markers": [],
                    "background_rendered": False,
                    "focus_fallback_status": "",
                    "script_version": "",
                }
            )
            continue

        bg_res = _run_webview_shop_capture(
            runtime,
            conversation_id=conversation_id,
            url=url,
            wait_ms=wait_ms,
            focus_during_capture=False,
        )
        if bg_res.get("unavailable"):
            bridge_unavailable = True
            return {
                "ok": False,
                "unavailable": True,
                "category": category,
                "search_backend": disc.get("search_backend") or "",
                "error": str(bg_res.get("error") or "WebView bridge unavailable."),
                "sources": rows,
                "gate_passed": False,
            }

        status = str(bg_res.get("status") or "error")
        tier = str(bg_res.get("tier_used") or "none")
        p_cnt = int(bg_res.get("product_count") or len(bg_res.get("products") or []) or 0)
        pr_cnt = int(bg_res.get("price_count") or 0)
        im_cnt = int(bg_res.get("image_count") or 0)
        cap_ms = int(bg_res.get("time_to_capture_ms") or 0)
        ch_reason = str(bg_res.get("challenge_reason") or "").strip()
        ch_markers = list(bg_res.get("challenge_markers") or [])
        bg_ok = bool(bg_res.get("background_rendered"))
        tab_id = str(bg_res.get("tab_id") or "")
        script_ver = str(bg_res.get("script_version") or "")
        focus_fallback_status = ""

        # G1: Stop immediately on needs_user and keep tab open. Never retry in focused mode.
        if status == "needs_user":
            challenged_domains.add(dom)
        elif (
            probe_focused_on_empty
            and status in ("timeout", "no_products", "error")
            and p_cnt < 4
        ):
            fg_res = _run_webview_shop_capture(
                runtime,
                conversation_id=conversation_id,
                url=url,
                wait_ms=wait_ms,
                focus_during_capture=True,
                tab_id=tab_id,
            )
            fg_status = str(fg_res.get("status") or "error")
            focus_fallback_status = fg_status
            if fg_status == "needs_user":
                challenged_domains.add(dom)
                status = "needs_user"
                ch_reason = str(fg_res.get("challenge_reason") or "").strip() or ch_reason
                ch_markers = list(fg_res.get("challenge_markers") or [])
                p_cnt = 0
                pr_cnt = 0
                im_cnt = 0
                tier = "none"
            elif int(fg_res.get("product_count") or len(fg_res.get("products") or []) or 0) > p_cnt:
                status = fg_status
                tier = str(fg_res.get("tier_used") or "none")
                p_cnt = int(fg_res.get("product_count") or len(fg_res.get("products") or []) or 0)
                pr_cnt = int(fg_res.get("price_count") or 0)
                im_cnt = int(fg_res.get("image_count") or 0)
                cap_ms = int(fg_res.get("time_to_capture_ms") or cap_ms)
                script_ver = str(fg_res.get("script_version") or script_ver)

        rows.append(
            {
                "domain": dom,
                "url": str(bg_res.get("url") or url),
                "tab_id": tab_id,
                "status": status,
                "extractor_tier": tier,
                "product_count": p_cnt,
                "price_count": pr_cnt,
                "image_count": im_cnt,
                "price_coverage": _pct_str(pr_cnt, p_cnt),
                "image_coverage": _pct_str(im_cnt, p_cnt),
                "time_to_capture_ms": cap_ms,
                "challenge_or_consent": ch_reason or "none",
                "challenge_markers": ch_markers,
                "background_rendered": bg_ok,
                "focus_fallback_status": focus_fallback_status,
                "script_version": script_ver,
            }
        )

    captured_sources = [r for r in rows if r["status"] == "captured" and int(r["product_count"]) > 0]
    total_products = sum(int(r["product_count"]) for r in captured_sources)
    gate_passed = len(captured_sources) >= 2 and total_products >= 6

    return {
        "ok": not bridge_unavailable,
        "unavailable": bridge_unavailable,
        "category": category,
        "search_backend": str(disc.get("search_backend") or ""),
        "discovery_error": str(disc.get("error") or ""),
        "sources": rows,
        "captured_source_count": len(captured_sources),
        "total_captured_products": total_products,
        "gate_passed": gate_passed,
    }


def _platform_label() -> str:
    sys_name = platform.system().lower()
    if "darwin" in sys_name:
        return "macOS (WKWebView)"
    if "windows" in sys_name:
        return "Windows (WebView2)"
    return f"{platform.system() or 'unknown'} WebView"


def format_m0_markdown_report(report: dict[str, Any]) -> str:
    plat = str(report.get("platform") or _platform_label())
    lines: list[str] = [
        f"## M0 In-App Capture Spike Report - {plat}",
        "",
        f"- **Platform gate (>= 2/3 categories with >= 6 products across >= 2 sources):** `{'PASS' if report.get('platform_gate_passed') else 'FAIL / BLOCKED'}`",
        f"- **Recommended background-tab rule:** `{report.get('recommended_background_rule') or 'sequential_focused'}`",
        "",
    ]
    for cat_res in report.get("categories") or []:
        cat = str(cat_res.get("category") or "")
        verdict = "PASS" if cat_res.get("gate_passed") else "FAIL"
        lines.extend(
            [
                f"### Category: `{cat}` ({verdict} - {cat_res.get('total_captured_products', 0)} products across {cat_res.get('captured_source_count', 0)} sources; backend `{cat_res.get('search_backend') or 'unknown'}`)",
                "",
                "| Source | Status | Tier | Products | Price cov. | Image cov. | Time (ms) | Challenge/Consent | Bg rendered | Focus probe |",
                "| :--- | :--- | :--- | ---: | :--- | :--- | ---: | :--- | :--- | :--- |",
            ]
        )
        sources = list(cat_res.get("sources") or [])
        if not sources:
            lines.append("| (none) | error | none | 0 | 0/0 (0%) | 0/0 (0%) | 0 | none | false | |")
        for s in sources:
            lines.append(
                f"| {s.get('domain', '')} | {s.get('status', '')} | {s.get('extractor_tier', 'none')} | "
                f"{s.get('product_count', 0)} | {s.get('price_coverage', '0/0 (0%)')} | "
                f"{s.get('image_coverage', '0/0 (0%)')} | {s.get('time_to_capture_ms', 0)} | "
                f"{s.get('challenge_or_consent', 'none')} | {str(bool(s.get('background_rendered'))).lower()} | "
                f"{s.get('focus_fallback_status', '') or '-'} |"
            )
        lines.append("")
    return "\n".join(lines).strip()


def run_m0_spike(
    runtime: Any,
    *,
    conversation_id: str = "m0-spike",
    categories: list[str] | tuple[str, ...] | None = None,
    wait_ms: int = MAX_M0_WAIT_MS,
    probe_focused_on_empty: bool = True,
    max_sources: int = MAX_M0_SOURCES,
) -> dict[str, Any]:
    """
    Executes M0 in-app WebView capture spike sequentially during an active user request (G2).
    Never simulates capture over HTTP/curl.
    """
    cats = [str(c).strip() for c in (categories or DEFAULT_M0_CATEGORIES) if str(c).strip()][:5]
    if not cats:
        cats = list(DEFAULT_M0_CATEGORIES)

    started_at = time.time()
    challenged_domains: set[str] = set()
    cat_results: list[dict[str, Any]] = []
    for cat in cats:
        cat_res = run_m0_category_spike(
            runtime,
            conversation_id=conversation_id,
            category=cat,
            wait_ms=wait_ms,
            probe_focused_on_empty=probe_focused_on_empty,
            max_sources=max_sources,
            challenged_domains=challenged_domains,
        )
        cat_results.append(cat_res)
        if cat_res.get("unavailable"):
            return {
                "ok": False,
                "blocked": True,
                "platform": _platform_label(),
                "error": str(cat_res.get("error") or "Desktop WebView bridge is unavailable."),
                "categories": cat_results,
                "platform_gate_passed": False,
                "recommended_background_rule": "unknown",
                "elapsed_ms": int((time.time() - started_at) * 1000),
            }

    passed_cats = sum(1 for c in cat_results if c.get("gate_passed"))
    all_sources = [s for c in cat_results for s in (c.get("sources") or [])]
    non_challenged = [s for s in all_sources if s.get("status") != "needs_user"]
    bg_failed_but_fg_worked = any(
        (not s.get("background_rendered")) or (s.get("focus_fallback_status") == "captured")
        for s in non_challenged
    )
    all_bg_within_15s = bool(non_challenged) and all(
        bool(s.get("background_rendered")) and int(s.get("time_to_capture_ms") or 0) <= MAX_M0_WAIT_MS
        for s in non_challenged
    )
    bg_rule = "parallel_background" if (all_bg_within_15s and not bg_failed_but_fg_worked) else "sequential_focused"

    report = {
        "ok": True,
        "blocked": False,
        "platform": _platform_label(),
        "categories": cat_results,
        "passed_categories": passed_cats,
        "total_categories": len(cat_results),
        "platform_gate_passed": passed_cats >= 2,
        "recommended_background_rule": bg_rule,
        "elapsed_ms": int((time.time() - started_at) * 1000),
    }
    report["markdown"] = format_m0_markdown_report(report)
    return report
