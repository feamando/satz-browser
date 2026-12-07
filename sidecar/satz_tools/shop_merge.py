"""M5 Stages 4 & 5 Normalise, Merge & Product Grid Artifact builder (G6 provider-agnostic)."""
from __future__ import annotations

import re
from typing import Any

from satz_artifacts import validate_artifact

_STOP_TITLE_WORDS = {
    "the", "and", "with", "for", "of", "in", "by", "from", "mens", "men",
    "womens", "women", "unisex", "size", "color", "new", "a", "an",
}


def _norm_dedupe_key(prod: dict[str, Any]) -> str:
    img = str(prod.get("image_url") or "").strip().split("?")[0].lower()
    title = re.sub(r"[^\w\s]", " ", str(prod.get("title") or "").lower())
    toks = [t for t in title.split() if t and t not in _STOP_TITLE_WORDS]
    tok_key = " ".join(toks[:6])
    brand = re.sub(r"[^\w]", "", str(prod.get("brand") or "").lower())
    if brand and tok_key:
        return f"tb:{brand}|{tok_key}"
    if tok_key and img:
        # Image filename helps match exact visual item across domains when title aligns
        img_tail = img.rsplit("/", 1)[-1][:36]
        return f"ti:{tok_key}|{img_tail}"
    return f"t:{tok_key or title.strip()}"


def _attribute_match_score(prod: dict[str, Any], slots: dict[str, Any]) -> tuple[int, bool]:
    """
    Computes (match_score, excluded_by_requirement).
    Invariant: a missing field NEVER excludes a product unless explicitly in `required_attributes`.
    """
    req = set(str(x).lower() for x in (slots.get("required_attributes") or []))
    text_blob = " ".join(
        str(prod.get(k) or "")
        for k in ("title", "brand", "color", "size", "availability")
    ).lower()
    score = 0

    for key in ("color", "size", "gender", "material", "style_or_use"):
        want = str(slots.get(key) or "").strip().lower()
        if not want:
            continue
        prod_field = str(prod.get(key if key != "style_or_use" else "title") or "").strip().lower()
        if want in prod_field or want in text_blob:
            score += 1
        elif prod_field and key in ("color", "size"):
            # Field IS explicitly present and contradicts requested attribute -> exclude if required
            if key in req:
                return 0, True
        elif key in req:
            # Missing field excludes ONLY when explicitly required
            return 0, True

    # Budget check (keep currency strict unless explicit rates supplied later)
    budget_amt = slots.get("budget_amount")
    budget_cur = str(slots.get("budget_currency") or "").strip().upper()
    p_amt = prod.get("price_amount")
    p_cur = str(prod.get("currency") or "").strip().upper()
    if isinstance(budget_amt, (int, float)) and budget_amt > 0:
        if isinstance(p_amt, (int, float)) and p_amt > 0:
            if not budget_cur or not p_cur or budget_cur == p_cur:
                if p_amt > float(budget_amt):
                    return 0, True
                score += 1
        elif "budget" in req or "price" in req:
            return 0, True

    return score, False


def _comparable_price(prod: dict[str, Any], target_currency: str, rates: dict[str, float] | None) -> float | None:
    amt = prod.get("price_amount")
    if not isinstance(amt, (int, float)) or amt <= 0:
        return None
    p_cur = str(prod.get("currency") or "").strip().upper()
    if not p_cur or not target_currency or p_cur == target_currency:
        return float(amt)
    if rates and p_cur in rates and target_currency in rates and rates[p_cur] > 0:
        # Convert using caller-supplied rate table only (never invent rates)
        return round(float(amt) * (rates[target_currency] / rates[p_cur]), 2)
    return float(amt)


def merge_shop_products(
    raw_products: list[dict[str, Any]],
    *,
    slots: dict[str, Any] | None = None,
    rates: dict[str, float] | None = None,
) -> dict[str, Any]:
    """
    Stage 4 Normalise & Merge:
    - Preserves original currency (never converts without an explicit `rates` dict).
    - Applies attribute/budget filter (missing fields never exclude unless in `required_attributes`).
    - Deduplicates identical products across sources into one tile with `also_at_count` + `also_at_offers`.
    - Ranks by attribute match desc, then price asc (known prices before missing), then source order.
    """
    sl = dict(slots or {})
    filtered: list[tuple[int, dict[str, Any]]] = []
    for prod in raw_products or []:
        if not isinstance(prod, dict):
            continue
        p_copy = dict(prod)
        # Preserve original currency; optionally attach converted display ONLY if explicit rates provided
        score, excluded = _attribute_match_score(p_copy, sl)
        if excluded:
            continue
        filtered.append((score, p_copy))

    target_cur = str(sl.get("budget_currency") or "").strip().upper()

    def _sort_key(item: tuple[int, dict[str, Any]]) -> tuple[int, int, float, int]:
        sc, p = item
        comp = _comparable_price(p, target_cur, rates)
        has_price = 1 if comp is not None else 0
        price_val = comp if comp is not None else 1e12
        src_ord = int(p.get("source_order") or 0)
        return (-sc, -has_price, price_val, src_ord)

    filtered.sort(key=_sort_key)

    grouped: dict[str, dict[str, Any]] = {}
    ordered_keys: list[str] = []
    for _sc, prod in filtered:
        dkey = _norm_dedupe_key(prod)
        if dkey not in grouped:
            base = dict(prod)
            base["also_at_offers"] = []
            base["also_at_count"] = 0
            grouped[dkey] = base
            ordered_keys.append(dkey)
        else:
            primary = grouped[dkey]
            alt_dom = str(prod.get("domain") or "").strip()
            alt_url = str(prod.get("product_url") or "").strip()
            existing_doms = {str(primary.get("domain") or "").strip()} | {
                str(o.get("domain") or "") for o in primary["also_at_offers"]
            }
            if alt_dom and alt_url and alt_dom not in existing_doms:
                primary["also_at_offers"].append(
                    {
                        "domain": alt_dom,
                        "product_url": alt_url,
                        "price_text": str(prod.get("price_text") or "price on store page"),
                    }
                )
                primary["also_at_count"] = len(primary["also_at_offers"])
                # Fill missing image/price on primary if secondary offer has one cleanly
                if not primary.get("image_url") and prod.get("image_url"):
                    primary["image_url"] = prod["image_url"]

    merged = [grouped[k] for k in ordered_keys]

    # Build refine facets strictly from merged products
    colors: list[str] = []
    sizes: list[str] = []
    currencies: list[str] = []
    max_p: float | None = None
    for p in merged:
        c = str(p.get("color") or "").strip().lower()
        if c and c not in colors:
            colors.append(c)
        sz = str(p.get("size") or "").strip().upper()
        if sz and sz not in sizes:
            sizes.append(sz)
        cur = str(p.get("currency") or "").strip().upper()
        if cur and cur not in currencies:
            currencies.append(cur)
        amt = p.get("price_amount")
        if isinstance(amt, (int, float)) and amt > 0:
            max_p = max(max_p or 0.0, float(amt))

    return {
        "products": merged,
        "refine_facets": {
            "colors": colors[:8],
            "sizes": sizes[:8],
            "currencies": currencies[:4],
            "max_price": max_p,
        },
    }


def build_product_grid_artifact(
    *,
    query: str,
    normalised_key: str,
    raw_products: list[dict[str, Any]],
    sources: list[dict[str, Any]],
    slots: dict[str, Any] | None = None,
    cache_hit: bool = False,
    state: str = "done",
    artifact_id: str = "art-shop-grid",
    rates: dict[str, float] | None = None,
) -> dict[str, Any] | None:
    """Builds and validates a Stage 5 `product_grid` ChatArtifact."""
    merged_res = merge_shop_products(raw_products, slots=slots, rates=rates)
    prods = merged_res["products"]
    clean_sources = list(sources or [])
    partial_warnings = [
        f"{s.get('domain')} ({s.get('status')})"
        for s in clean_sources
        if s.get("status") not in ("captured", "")
    ]
    eff_state = state
    if eff_state == "done" and prods and any(s.get("status") in ("needs_user", "timeout", "error") for s in clean_sources):
        eff_state = "partial"

    suggestions: list[str] = []
    if not prods and query:
        suggestions = [f"{query} reviews", f"{query} deals"]

    payload = {
        "id": artifact_id,
        "type": "product_grid",
        "schema_version": "1.0",
        "state": eff_state,
        "title": query or "Shopping results",
        "partial_warnings": partial_warnings if eff_state == "partial" else [],
        "data": {
            "query": query,
            "normalised_key": normalised_key,
            "cache_hit": bool(cache_hit),
            "products": prods,
            "sources": clean_sources,
            "refine_facets": merged_res["refine_facets"],
            "empty_suggestions": suggestions,
        },
    }
    ok, clean, _err = validate_artifact(payload)
    return clean if ok else None
