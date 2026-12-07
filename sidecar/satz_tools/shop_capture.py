"""M5 Stage 3 Render & Capture: bounded WebView capture, G1-G5 enforcement, and streaming updates."""
from __future__ import annotations

import datetime
import json
import re
import sqlite3
import time
from typing import Any, Generator
from urllib.parse import urlparse

from satz_tools.shop_m0_spike import registrable_domain

MAX_SOURCES = 6
MAX_PAGES_PER_SOURCE = 2
MAX_WAIT_MS = 15000
CACHE_TTL_SECONDS = 6 * 3600  # G5: 6-hour cache TTL

_DETAIL_PAGE_RE = re.compile(
    r"/(?:dp|gp/product|product|prod|item|itm|p/[a-z0-9]|sku|pd)/[^/?#]{2,}|"
    r"[?&](?:pid|product_id|sku|item_id)=",
    re.IGNORECASE,
)


def ensure_shop_cache_table(db: sqlite3.Connection) -> None:
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS shop_capture_cache (
            cache_key TEXT PRIMARY KEY,
            query_norm TEXT NOT NULL,
            locale TEXT NOT NULL DEFAULT 'en',
            payload_json TEXT NOT NULL,
            created_at REAL NOT NULL
        )
        """
    )
    db.commit()


def normalize_shop_cache_key(query: str, slots: dict[str, Any] | None = None, locale: str = "en") -> str:
    clean_q = " ".join(str(query or "").strip().lower().split())
    sl = slots or {}
    parts = [
        clean_q,
        str(sl.get("color") or "").strip().lower(),
        str(sl.get("size") or "").strip().lower(),
        str(sl.get("gender") or "").strip().lower(),
        str(sl.get("material") or "").strip().lower(),
        str(sl.get("budget_amount") or ""),
        str(sl.get("budget_currency") or "").strip().upper(),
        str(locale or "en").strip().lower(),
    ]
    return "|".join(parts)


def get_cached_shop_capture(
    db: sqlite3.Connection | None,
    cache_key: str,
    *,
    ttl_seconds: int = CACHE_TTL_SECONDS,
    now_ts: float | None = None,
) -> dict[str, Any] | None:
    if db is None or not cache_key:
        return None
    ensure_shop_cache_table(db)
    row = db.execute(
        "SELECT payload_json, created_at FROM shop_capture_cache WHERE cache_key = ?",
        (cache_key,),
    ).fetchone()
    if not row:
        return None
    ts_now = float(now_ts if now_ts is not None else time.time())
    if (ts_now - float(row[1] or 0.0)) > ttl_seconds:
        return None
    try:
        data = json.loads(row[0] or "{}")
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def put_cached_shop_capture(
    db: sqlite3.Connection | None,
    *,
    cache_key: str,
    query_norm: str,
    locale: str,
    payload: dict[str, Any],
    now_ts: float | None = None,
) -> None:
    if db is None or not cache_key:
        return
    ensure_shop_cache_table(db)
    ts_now = float(now_ts if now_ts is not None else time.time())
    db.execute(
        """
        INSERT INTO shop_capture_cache (cache_key, query_norm, locale, payload_json, created_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(cache_key) DO UPDATE SET
            payload_json = excluded.payload_json,
            created_at = excluded.created_at
        """,
        (cache_key, query_norm, locale, json.dumps(payload, ensure_ascii=False), ts_now),
    )
    db.commit()


def is_safe_listing_next_page(next_url: str, source_domain: str, first_page_url: str) -> bool:
    """Enforces G3 pagination guard: same registrable domain, different URL, never a product detail URL."""
    u = str(next_url or "").strip()
    if not u.startswith(("http://", "https://")) or u == str(first_page_url or "").strip():
        return False
    if registrable_domain(u) != str(source_domain or "").strip().lower():
        return False
    parsed = urlparse(u)
    if _DETAIL_PAGE_RE.search(f"{parsed.path}?{parsed.query}"):
        return False
    return True


def _iso_from_ts(raw_ts: Any) -> str:
    try:
        if isinstance(raw_ts, (int, float)) and raw_ts > 0:
            return datetime.datetime.fromtimestamp(float(raw_ts), tz=datetime.timezone.utc).strftime("%Y-%m-%d %H:%MZ")
    except Exception:
        pass
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%MZ")


def _normalize_captured_records(
    raw_products: list[Any],
    *,
    domain: str,
    source_url: str,
    tier: str,
    captured_at_iso: str,
    source_order: int,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for p in (raw_products or []):
        if not isinstance(p, dict):
            continue
        title = str(p.get("title") or "").strip()
        p_url = str(p.get("product_url") or "").strip()
        if not title or not p_url.startswith(("http://", "https://")):
            continue
        amt_raw = p.get("price_amount")
        amt = round(float(amt_raw), 2) if isinstance(amt_raw, (int, float)) and amt_raw > 0 else None
        out.append(
            {
                "title": title,
                "brand": str(p.get("brand") or "").strip(),
                "price_text": str(p.get("price_text") or "price on store page").strip() or "price on store page",
                "price_amount": amt,
                "currency": str(p.get("currency") or "").strip().upper(),
                "original_price_text": str(p.get("original_price_text") or "").strip(),
                "image_url": str(p.get("image_url") or "").strip(),
                "product_url": p_url,
                "availability": str(p.get("availability") or "").strip(),
                "color": str(p.get("color") or "").strip(),
                "size": str(p.get("size") or "").strip(),
                "domain": domain,
                "source_url": str(p.get("source_url") or source_url).strip(),
                "captured_at": captured_at_iso,
                "extractor_tier": str(p.get("tier") or tier or "generic_repeated_listing"),
                "source_order": source_order,
            }
        )
    return out


def _status_reason_hint(status: str, challenge_reason: str = "", error: str = "") -> tuple[str, str]:
    if status == "needs_user":
        reason_map = {
            "login_wall": "Sign in required on site",
            "bot_challenge": "Verification challenge shown by site",
            "consent_wall": "Cookie consent prompt blocks page",
        }
        return reason_map.get(challenge_reason, "Site requires interaction"), "Open tab to continue"
    if status == "no_products":
        return "Fewer than 4 product cards detected", "Try different terms or open site"
    if status == "timeout":
        return "Timed out waiting for page render", "Open tab or retry"
    if status == "error":
        return error[:120] or "Capture bridge error", "Check page in site tab"
    return "", ""


def stream_shop_capture(
    runtime: Any,
    *,
    conversation_id: str,
    query: str,
    candidates: list[dict[str, Any]],
    slots: dict[str, Any] | None = None,
    locale: str = "en",
    db: sqlite3.Connection | None = None,
    force_refresh: bool = False,
    wait_ms: int = MAX_WAIT_MS,
    focus_during_capture: bool = True,
) -> Generator[dict[str, Any], None, dict[str, Any]]:
    """
    Runs Stage 3 render & capture synchronously inside the active request (G2: zero timers/schedulers).
    Yields incremental source completion snapshots for streaming tiles and returns final summary.
    Enforces G1 (challenge stop + keep tab open), G3 (max 6 sources, max 2 pages/source, no PDP),
    G4 (user webview session), and G5 (6h cache + Search again bypass).
    """
    t_start = time.perf_counter()
    cache_key = normalize_shop_cache_key(query, slots=slots, locale=locale)

    if not force_refresh and db is not None:
        cached = get_cached_shop_capture(db, cache_key)
        if cached is not None:
            cached_out = {
                **cached,
                "cache_hit": True,
                "elapsed_ms": int((time.perf_counter() - t_start) * 1000),
            }
            yield {"event": "cache_hit", **cached_out}
            return cached_out

    bounded_candidates = list(candidates or [])[:MAX_SOURCES]
    challenged_domains: set[str] = set()
    captured_products: list[dict[str, Any]] = []
    source_rows: list[dict[str, Any]] = []
    page_wait_ms = max(600, min(int(wait_ms or MAX_WAIT_MS), MAX_WAIT_MS))

    for order_idx, cand in enumerate(bounded_candidates):
        url = str(cand.get("url") or "").strip()
        dom = (registrable_domain(url) or str(cand.get("domain") or "")).strip().lower().removeprefix("www.")
        if not dom or not url.startswith(("http://", "https://")):
            continue

        # G1: Never touch a host that previously challenged in this request
        if dom in challenged_domains:
            reason, hint = _status_reason_hint("needs_user", "bot_challenge")
            source_rows.append(
                {
                    "domain": dom,
                    "url": url,
                    "tab_id": "",
                    "status": "needs_user",
                    "extractor_tier": "none",
                    "product_count": 0,
                    "captured_at": _iso_from_ts(None),
                    "reason": reason,
                    "action_hint": hint,
                    "pages_captured": 0,
                }
            )
            yield {
                "event": "source_progress",
                "source_index": order_idx + 1,
                "total_sources": len(bounded_candidates),
                "latest_source": source_rows[-1],
                "products": list(captured_products),
                "sources": list(source_rows),
            }
            continue

        # Fast-path if Stage 2 already verified this candidate on an open tab's live DOM
        pre_cap = cand.get("pre_captured")
        if isinstance(pre_cap, dict) and pre_cap.get("status") == "captured":
            cap_iso = _iso_from_ts(pre_cap.get("captured_at"))
            tier = str(pre_cap.get("tier_used") or "structured_data")
            recs = _normalize_captured_records(
                pre_cap.get("products") or [],
                domain=dom,
                source_url=url,
                tier=tier,
                captured_at_iso=cap_iso,
                source_order=order_idx,
            )
            if len(recs) >= 4:
                captured_products.extend(recs)
                source_rows.append(
                    {
                        "domain": dom,
                        "url": url,
                        "tab_id": str(cand.get("tab_id") or ""),
                        "status": "captured",
                        "extractor_tier": tier,
                        "product_count": len(recs),
                        "captured_at": cap_iso,
                        "reason": "",
                        "action_hint": "",
                        "pages_captured": 1,
                    }
                )
                yield {
                    "event": "source_progress",
                    "source_index": order_idx + 1,
                    "total_sources": len(bounded_candidates),
                    "latest_source": source_rows[-1],
                    "products": list(captured_products),
                    "sources": list(source_rows),
                }
                continue

        # Page 1 render + capture inside Satz WebView via /tab/shop_capture (sequential_focused default)
        res1 = runtime.call_webview_bridge(
            "POST",
            "/tab/shop_capture",
            {
                "conversation_id": conversation_id or "shopping",
                "url": url,
                "wait_ms": page_wait_ms,
                "focus_during_capture": bool(focus_during_capture),
            },
            timeout=max(10.0, float(page_wait_ms) / 1000.0 + 10.0),
        )
        if not isinstance(res1, dict) or res1.get("unavailable"):
            reason, hint = _status_reason_hint("error", error=str((res1 or {}).get("error") or "WebView bridge unavailable"))
            source_rows.append(
                {
                    "domain": dom,
                    "url": url,
                    "tab_id": "",
                    "status": "error",
                    "extractor_tier": "none",
                    "product_count": 0,
                    "captured_at": _iso_from_ts(None),
                    "reason": reason,
                    "action_hint": hint,
                    "pages_captured": 0,
                }
            )
            yield {
                "event": "source_progress",
                "source_index": order_idx + 1,
                "total_sources": len(bounded_candidates),
                "latest_source": source_rows[-1],
                "products": list(captured_products),
                "sources": list(source_rows),
            }
            continue

        status = str(res1.get("status") or "error")
        tab_id = str(res1.get("tab_id") or cand.get("tab_id") or "")
        tier = str(res1.get("tier_used") or "none")
        cap_iso = _iso_from_ts(res1.get("captured_at"))
        ch_reason = str(res1.get("challenge_reason") or "").strip()
        pages_done = 1

        if status == "needs_user":
            # G1: Stop capture for this host and keep the tab open for user
            challenged_domains.add(dom)
            reason, hint = _status_reason_hint("needs_user", ch_reason)
            source_rows.append(
                {
                    "domain": dom,
                    "url": str(res1.get("url") or url),
                    "tab_id": tab_id,
                    "status": "needs_user",
                    "extractor_tier": "none",
                    "product_count": 0,
                    "captured_at": cap_iso,
                    "reason": reason,
                    "action_hint": hint,
                    "pages_captured": 1,
                    "challenge_reason": ch_reason,
                }
            )
            yield {
                "event": "source_progress",
                "source_index": order_idx + 1,
                "total_sources": len(bounded_candidates),
                "latest_source": source_rows[-1],
                "products": list(captured_products),
                "sources": list(source_rows),
            }
            continue

        src_recs = (
            _normalize_captured_records(
                res1.get("products") or [],
                domain=dom,
                source_url=str(res1.get("url") or url),
                tier=tier,
                captured_at_iso=cap_iso,
                source_order=order_idx,
            )
            if status == "captured"
            else []
        )

        # Page classifier: < 4 records -> no_products
        if status == "captured" and len(src_recs) < 4:
            status = "no_products"
            src_recs = []

        # G3: At most 2 pages per source (page 2 ONLY if page 1 yielded 4..5 products and safe listing next URL exists)
        next_u = str(res1.get("next_page_url") or "").strip()
        if (
            MAX_PAGES_PER_SOURCE >= 2
            and status == "captured"
            and 4 <= len(src_recs) < 6
            and bool(res1.get("has_next_page"))
            and is_safe_listing_next_page(next_u, dom, url)
        ):
            res2 = runtime.call_webview_bridge(
                "POST",
                "/tab/shop_capture",
                {
                    "conversation_id": conversation_id or "shopping",
                    "url": next_u,
                    "tab_id": tab_id,
                    "wait_ms": page_wait_ms,
                    "focus_during_capture": bool(focus_during_capture),
                },
                timeout=max(10.0, float(page_wait_ms) / 1000.0 + 10.0),
            )
            pages_done = 2
            if isinstance(res2, dict) and res2.get("status") == "needs_user":
                # Keep page 1 captures only if already clean? Per G1: challenge stops further host capture and flags tab
                challenged_domains.add(dom)
            elif isinstance(res2, dict) and res2.get("status") == "captured":
                recs2 = _normalize_captured_records(
                    res2.get("products") or [],
                    domain=dom,
                    source_url=str(res2.get("url") or next_u),
                    tier=str(res2.get("tier_used") or tier),
                    captured_at_iso=_iso_from_ts(res2.get("captured_at")),
                    source_order=order_idx,
                )
                seen_p = {r["product_url"] for r in src_recs}
                for r2 in recs2:
                    if r2["product_url"] not in seen_p:
                        seen_p.add(r2["product_url"])
                        src_recs.append(r2)

        captured_products.extend(src_recs)
        reason, hint = _status_reason_hint(status, ch_reason, str(res1.get("error") or ""))
        source_rows.append(
            {
                "domain": dom,
                "url": str(res1.get("url") or url),
                "tab_id": tab_id,
                "status": status,
                "extractor_tier": tier if status == "captured" else "none",
                "product_count": len(src_recs),
                "captured_at": cap_iso,
                "reason": reason,
                "action_hint": hint,
                "pages_captured": pages_done,
            }
        )
        yield {
            "event": "source_progress",
            "source_index": order_idx + 1,
            "total_sources": len(bounded_candidates),
            "latest_source": source_rows[-1],
            "products": list(captured_products),
            "sources": list(source_rows),
        }

    final_payload = {
        "query": query,
        "cache_hit": False,
        "products": captured_products,
        "sources": source_rows,
        "elapsed_ms": int((time.perf_counter() - t_start) * 1000),
    }
    # G5: Only cache when at least 1 source responded (avoid caching bridge offline states)
    if db is not None and any(s.get("status") != "error" for s in source_rows):
        put_cached_shop_capture(
            db,
            cache_key=cache_key,
            query_norm=" ".join(str(query or "").strip().lower().split()),
            locale=locale,
            payload=final_payload,
        )
    return final_payload


def execute_shopping_pipeline(
    runtime: Any,
    *,
    conversation_id: str,
    intent_analysis: dict[str, Any],
    db: sqlite3.Connection | None = None,
    open_tabs: list[dict[str, Any]] | None = None,
    locale: str = "en",
    wait_ms: int = MAX_WAIT_MS,
    focus_during_capture: bool = True,
) -> Generator[dict[str, Any], None, dict[str, Any]]:
    """
    Executes M5 Stages 2 -> 3 -> 4 -> 5 sequentially in active request context (G2),
    yielding incremental SSE progress + partial `product_grid` artifacts and returning final result.
    """
    from satz_tools.shop_discovery import discover_shop_sources
    from satz_tools.shop_merge import build_product_grid_artifact

    search_q = str(intent_analysis.get("search_query") or intent_analysis.get("original_query") or "").strip()
    slots = dict(intent_analysis.get("slots") or {})
    force_refresh = bool(intent_analysis.get("is_search_again", False))
    art_id = f"art-shop-{int(time.time() * 1000)}"
    norm_key = normalize_shop_cache_key(search_q, slots=slots, locale=locale)

    yield {
        "status": f"discovering stores for '{search_q[:40]}'...",
        "phase": "shop_discover",
    }
    disc = discover_shop_sources(
        runtime,
        query=search_q,
        conversation_id=conversation_id,
        db=db,
        open_tabs=open_tabs,
        locale=locale,
        max_sources=MAX_SOURCES,
    )
    candidates = list(disc.get("candidates") or [])[:MAX_SOURCES]

    yield {
        "status": f"capturing from {len(candidates)} source(s)...",
        "phase": "shop_capture",
        "chat_artifacts": [
            art
            for art in [
                build_product_grid_artifact(
                    query=search_q,
                    normalised_key=norm_key,
                    raw_products=[],
                    sources=[],
                    slots=slots,
                    state="loading",
                    artifact_id=art_id,
                )
            ]
            if art is not None
        ],
    }

    cap_gen = stream_shop_capture(
        runtime,
        conversation_id=conversation_id,
        query=search_q,
        candidates=candidates,
        slots=slots,
        locale=locale,
        db=db,
        force_refresh=force_refresh,
        wait_ms=wait_ms,
        focus_during_capture=focus_during_capture,
    )

    final_cap: dict[str, Any] = {"products": [], "sources": [], "cache_hit": False, "elapsed_ms": 0}
    try:
        while True:
            step = next(cap_gen)
            ev = str(step.get("event") or "")
            if ev == "source_progress":
                lat = step.get("latest_source") or {}
                part_art = build_product_grid_artifact(
                    query=search_q,
                    normalised_key=norm_key,
                    raw_products=list(step.get("products") or []),
                    sources=list(step.get("sources") or []),
                    slots=slots,
                    state="loading",
                    artifact_id=art_id,
                )
                yield {
                    "status": f"captured {lat.get('domain', 'source')} ({step.get('source_index', 0)}/{step.get('total_sources', 0)})",
                    "phase": "shop_capture",
                    "chat_artifacts": [part_art] if part_art is not None else [],
                }
            elif ev == "cache_hit":
                final_cap = step
                break
    except StopIteration as stop:
        if isinstance(stop.value, dict):
            final_cap = stop.value

    raw_prods = list(final_cap.get("products") or [])
    src_rows = list(final_cap.get("sources") or [])
    all_error = bool(src_rows) and all(s.get("status") == "error" for s in src_rows)
    grid_art = build_product_grid_artifact(
        query=search_q,
        normalised_key=norm_key,
        raw_products=raw_prods,
        sources=src_rows,
        slots=slots,
        cache_hit=bool(final_cap.get("cache_hit", False)),
        state="error" if (all_error and not raw_prods) else "done",
        artifact_id=art_id,
    )
    return {
        "ok": True,
        "query": search_q,
        "artifact": grid_art,
        "products": (grid_art or {}).get("data", {}).get("products") or [],
        "sources": src_rows,
        "cache_hit": bool(final_cap.get("cache_hit", False)),
        "elapsed_ms": int(final_cap.get("elapsed_ms") or 0),
    }
