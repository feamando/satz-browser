"""M8 Counts-only telemetry helper for chat artifacts, shopping capture, and clarification routing."""
from __future__ import annotations

from collections import Counter
from typing import Any


def build_counts_only_artifact_metrics(
    *,
    intent: str = "other",
    readiness: str = "ready",
    clarify_outcome: str = "",
    artifact_type: str = "none",
    sources: list[dict[str, Any]] | None = None,
    product_count: int = 0,
    render_time_ms: int = 0,
    cache_hit: bool = False,
) -> dict[str, Any]:
    """
    Produces a strict counts/enum-only metrics dictionary for telemetry.
    Never includes user queries, product titles, prices, URLs, or domains.
    """
    src_list = list(sources or [])
    status_counts = dict(Counter(str(s.get("status") or "unknown") for s in src_list if isinstance(s, dict)))
    tier_counts = dict(
        Counter(
            str(s.get("extractor_tier") or "none")
            for s in src_list
            if isinstance(s, dict) and s.get("status") == "captured"
        )
    )
    challenge_stops = sum(1 for s in src_list if isinstance(s, dict) and s.get("status") == "needs_user")
    return {
        "intent": str(intent or "other"),
        "readiness": str(readiness or "ready"),
        "clarify_outcome": str(clarify_outcome or "none"),
        "artifact_type": str(artifact_type or "none"),
        "source_count": len(src_list),
        "product_count": max(0, int(product_count or 0)),
        "status_counts": status_counts,
        "tier_counts": tier_counts,
        "render_time_ms": max(0, int(render_time_ms or 0)),
        "cache_hit": 1 if cache_hit else 0,
        "challenge_stops": challenge_stops,
    }


def record_artifact_telemetry(runtime: Any, **kwargs: Any) -> dict[str, Any]:
    metrics = build_counts_only_artifact_metrics(**kwargs)
    tel = getattr(runtime, "telemetry", None)
    if tel is not None:
        try:
            tel.record(
                "chat_artifacts",
                "artifact_turn",
                ok=metrics["artifact_type"] != "error",
                duration_ms=float(metrics["render_time_ms"]),
                metrics=metrics,
            )
        except Exception:
            pass
    return metrics
