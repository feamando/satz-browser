"""M8 Declarative tool registrations for `shopping` and `locate` origins (strictly isolated from page content)."""
from __future__ import annotations

from typing import Any

from satz_tools.registry import satz_tool


@satz_tool(
    name="shopping_search_products",
    domain="shopping",
    description=(
        "Discover candidates and render-capture product listings inside Satz site tabs "
        "(enforcing G1-G7: no login automation, max 6 sources, max 2 pages/source, 6h cache)."
    ),
    parameters={
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Normalised product search query."},
            "locale": {"type": "string", "description": "Active UI locale (e.g. en, de)."},
            "force_refresh": {"type": "boolean", "description": "Bypass 6h capture cache (Search again)."},
        },
        "required": ["query"],
    },
    mode="read",
    mcp_safe=False,
)
def tool_shopping_search_products(
    runtime: Any,
    session: Any = None,
    *,
    query: str = "",
    locale: str = "en",
    force_refresh: bool = False,
    **_: Any,
) -> dict[str, Any]:
    origin_now = str(getattr(session, "conversation_origin", "chat") if session is not None else "shopping").strip().lower()
    if origin_now != "shopping":
        return {"ok": False, "blocked": True, "error": "Shopping tools cannot be invoked from page or untrusted context."}

    from satz_tools.chat_intent import analyze_turn_intent
    from satz_tools.shop_capture import execute_shopping_pipeline

    conv_id = str(getattr(session, "conversation_id", "") or "shopping")
    db = runtime.store.db if hasattr(runtime, "store") and runtime.store is not None else None
    analysis = analyze_turn_intent(query, db=db, conversation_id=conv_id, persist_state=False)
    analysis["intent"] = "shopping"
    analysis["readiness"] = "ready"
    if force_refresh:
        analysis["is_search_again"] = True

    gen = execute_shopping_pipeline(
        runtime,
        conversation_id=conv_id,
        intent_analysis=analysis,
        db=db,
        locale=locale,
    )
    final_res: dict[str, Any] = {}
    try:
        while True:
            next(gen)
    except StopIteration as stop:
        if isinstance(stop.value, dict):
            final_res = stop.value
    return final_res


@satz_tool(
    name="locate_find_places",
    domain="locate",
    description="Look up local stores or places using explicit/saved location and resolve Open in Maps links.",
    parameters={
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Place or store lookup query."},
            "location": {"type": "string", "description": "Explicit or saved location."},
        },
        "required": ["query"],
    },
    mode="read",
    mcp_safe=False,
)
def tool_locate_find_places(
    runtime: Any,
    session: Any = None,
    *,
    query: str = "",
    location: str = "",
    **_: Any,
) -> dict[str, Any]:
    origin_now = str(getattr(session, "conversation_origin", "chat") if session is not None else "locate").strip().lower()
    if origin_now != "locate":
        return {"ok": False, "blocked": True, "error": "Locate tools cannot be invoked from page or untrusted context."}

    from satz_tools.locate_places import lookup_places_and_build_artifact

    return lookup_places_and_build_artifact(
        runtime,
        intent_analysis={
            "intent": "locate",
            "readiness": "ready" if location else "ready_with_assumptions",
            "search_query": f"{query} in {location}".strip() if location else query,
            "original_query": query,
            "slots": {"location": location},
        },
    )
