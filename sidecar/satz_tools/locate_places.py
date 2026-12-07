"""M6 Place list builder: resolves configured maps.navigation provider and builds validated place_list artifacts."""
from __future__ import annotations

import math
import re
import urllib.parse
from typing import Any

from satz_artifacts import validate_artifact

_COORD_RE = re.compile(r"\((?:lat\s*)?(-?\d+(?:\.\d+)?)\s*,\s*(?:lon\s*)?(-?\d+(?:\.\d+)?)\)", re.IGNORECASE)
_OPEN_NOW_RE = re.compile(r"\b(open\s+now|open\s+until\s+\d{1,2}(?::\d{2})?(?:\s*[ap]m)?|open\s+24\s+hours?|closed\s+now)\b", re.IGNORECASE)
_RATING_RE = re.compile(r"\b(\d\.\d)\s*(?:/\s*5|stars?)\b", re.IGNORECASE)


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def _resolve_maps_template(runtime: Any, query: str) -> tuple[str, str, str]:
    """Resolves active `maps.navigation` provider (name, url_template, api_driver) via satz_providers."""
    prov_mgr = getattr(runtime, "providers", None)
    if prov_mgr is not None:
        try:
            res = prov_mgr.resolve_for_intent(category="maps.navigation", intent=query, query=query)
            provs = list(res.get("providers") or []) + list(res.get("curated_presets") or [])
            if provs:
                p0 = provs[0]
                return (
                    str(p0.get("display_name") or "OpenStreetMap / Nominatim"),
                    str(p0.get("url_template") or "https://www.openstreetmap.org/search?query={query}"),
                    str(p0.get("api_driver") or ""),
                )
        except Exception:
            pass
    return ("OpenStreetMap / Nominatim", "https://www.openstreetmap.org/search?query={query}", "nominatim")


def _format_maps_url(template: str, place_query: str) -> str:
    enc = urllib.parse.quote_plus(place_query.strip())
    if "{query}" in template:
        return template.replace("{query}", enc)
    return f"https://www.openstreetmap.org/search?query={enc}"


def _split_display_name(raw_title: str) -> tuple[str, str]:
    parts = [p.strip() for p in str(raw_title or "").split(",") if p.strip()]
    if not parts:
        return "", ""
    name = parts[0]
    addr = ", ".join(parts[1:4])
    return name[:120], addr[:180]


def lookup_places_and_build_artifact(
    runtime: Any,
    *,
    intent_analysis: dict[str, Any],
    artifact_id: str = "art-places-1",
    limit: int = 8,
) -> dict[str, Any]:
    """
    Executes M6 place search using ONLY explicitly provided or saved location.
    Enforces: no distance without given location, open-now & rating strictly from source text,
    Open in Maps via `maps.navigation` provider, zero embedded map tiles.
    """
    from satz_web_harness import WebSearchSessionHarness

    slots = dict(intent_analysis.get("slots") or {})
    location = str(slots.get("location") or "").strip()
    has_given_location = bool(location)
    search_q = str(intent_analysis.get("search_query") or intent_analysis.get("original_query") or "").strip()
    maps_name, maps_tpl, api_drv = _resolve_maps_template(runtime, search_q)

    harness = WebSearchSessionHarness(
        runtime=runtime,
        combined_sources=[],
        hydrated_sources=[],
        used_source_ids=[],
        cited_web_sources=[],
        source_stats_list=[],
        conversation_id="locate-places",
        allow_web_tools=True,
        user_msg=search_q,
    )

    # Resolve center coordinates for distance calculation ONLY when explicit location exists
    ref_coords: tuple[float, float] | None = None
    if has_given_location and hasattr(harness, "_run_search_api_driver"):
        try:
            loc_hits = harness._run_search_api_driver(api_drv or "nominatim", location, "", 1) or []
            if loc_hits:
                m_c = _COORD_RE.search(str(loc_hits[0].get("snippet") or ""))
                if m_c:
                    ref_coords = (float(m_c.group(1)), float(m_c.group(2)))
        except Exception:
            ref_coords = None

    raw_hits: list[dict[str, Any]] = []
    # Query maps driver (Nominatim/Mapbox) first if available, then supplement with web search snippets for hours/ratings
    if hasattr(harness, "_run_search_api_driver"):
        try:
            raw_hits.extend(harness._run_search_api_driver(api_drv or "nominatim", search_q, "", limit) or [])
        except Exception:
            pass
    try:
        web_res = harness.execute_web_search(search_q, max_results=6, auto_fetch_limit=0)
        for wr in list(web_res.get("results") or []):
            if wr.get("url") and not any(r.get("url") == wr.get("url") for r in raw_hits):
                raw_hits.append(wr)
    except Exception:
        pass

    items: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for hit in raw_hits:
        raw_t = str(hit.get("title") or "").strip()
        snip = str(hit.get("snippet") or "").strip()
        url = str(hit.get("url") or "").strip()
        dom = str(hit.get("domain") or "").strip().removeprefix("www.")
        name, addr = _split_display_name(raw_t)
        if not name or name.lower() in seen_names:
            continue
        seen_names.add(name.lower())

        dist_txt = ""
        if has_given_location and ref_coords is not None:
            m_hc = _COORD_RE.search(snip)
            if m_hc:
                km = _haversine_km(ref_coords[0], ref_coords[1], float(m_hc.group(1)), float(m_hc.group(2)))
                dist_txt = f"{km:.1f} km" if km >= 1.0 else f"{int(round(km * 1000))} m"

        open_m = _OPEN_NOW_RE.search(snip)
        open_now = open_m.group(1) if open_m else ""

        rate_m = _RATING_RE.search(snip)
        rating_val = float(rate_m.group(1)) if rate_m else None
        rating_src = dom if rating_val is not None else ""

        maps_q = f"{name} {addr or location}".strip()
        maps_u = url if ("openstreetmap.org" in url or "maps.google." in url or "maps.apple." in url) else _format_maps_url(maps_tpl, maps_q)

        items.append(
            {
                "name": name,
                "address": addr,
                "distance_text": dist_txt,
                "open_now": open_now,
                "rating": rating_val,
                "rating_source": rating_src,
                "maps_url": maps_u,
                "source_url": url,
                "maps_provider_name": maps_name,
            }
        )
        if len(items) >= limit:
            break

    payload = {
        "id": artifact_id,
        "type": "place_list",
        "schema_version": "1.0",
        "state": "done",
        "title": search_q[:140] if search_q else "Nearby places",
        "data": {
            "query": search_q,
            "location": location if has_given_location else "",
            "has_given_location": has_given_location,
            "embed_map_tiles": False,
            "maps_provider": maps_name,
            "items": items,
        },
    }
    ok, clean, _err = validate_artifact(payload)
    return {"ok": ok, "artifact": clean, "items": (clean or {}).get("data", {}).get("items") or []}
