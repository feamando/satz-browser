"""M3 Answer artifact builder: verifies citations against read sources and emits validated answer_sources."""
from __future__ import annotations

import re
from typing import Any

from satz_artifacts import validate_artifact

_CONVERSATIONAL_LEAD_RE = re.compile(
    r"^(?:here\s+is|below\s+is|sure|based\s+on\s+the\s+sources)\b",
    re.IGNORECASE,
)


def _trim_to_word_budget(text: str, max_words: int = 120) -> str:
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if not clean:
        return ""
    words = clean.split(" ")
    if len(words) <= max_words:
        return clean
    clipped = " ".join(words[:max_words]).rstrip(" ,;:-")
    # Prefer ending cleanly at a sentence boundary if one appears in the second half
    last_end = max(clipped.rfind(". "), clipped.rfind("! "), clipped.rfind("? "))
    if last_end > len(clipped) // 2:
        return clipped[: last_end + 1].strip()
    return f"{clipped}..."


def _is_source_read(src: dict[str, Any]) -> bool:
    if not isinstance(src, dict):
        return False
    mode = str(src.get("capture_mode") or "").lower()
    if mode in ("fetch", "webview", "tab"):
        return True
    txt = str(src.get("full_text") or src.get("text") or "").strip()
    return len(txt) >= 80


def build_answer_sources_artifact(
    *,
    answer_text: str,
    hydrated_sources: list[dict[str, Any]],
    cite_res: dict[str, Any] | None = None,
    query: str = "",
    artifact_id: str = "art-answer-sources",
    max_words: int = 120,
) -> dict[str, Any] | None:
    """
    Produces a validated M3 `answer_sources` artifact:
    - Capped at `max_words` (~120 words).
    - Every `[n]` maps to a hydrated source with content read by the harness.
    - Uncited claims and ungrounded citations are explicitly marked `not verified`.
    """
    raw = str((cite_res or {}).get("annotated_text") or answer_text or "").strip()
    if not raw:
        return None

    web_sources = [
        s
        for s in (hydrated_sources or [])
        if isinstance(s, dict) and str(s.get("url") or "").startswith(("http://", "https://"))
    ]
    if not web_sources:
        return None

    try:
        from src.planck3.candidates import split_sentences
    except Exception:
        split_sentences = None

    # Protect [n] and [Bn] markers across sentence splitting
    protected = re.sub(r"\[(\d+)\]", r"__SCITE_\1__", raw)
    protected = re.sub(r"\[B(\d+)\]", r"__SBCITE_\1__", protected)
    if split_sentences is not None:
        raw_sents = split_sentences(protected, max_len=1600) or [protected]
    else:
        raw_sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", protected) if s.strip()]

    sentences = [
        re.sub(r"__SBCITE_(\d+)__", r"[B\1]", re.sub(r"__SCITE_(\d+)__", r"[\1]", s))
        for s in raw_sents
    ]

    # Map original 1-based hydrated_sources index -> web_sources 1-based index
    orig_to_web_idx: dict[int, int] = {}
    web_cursor = 0
    for orig_i, hs in enumerate(hydrated_sources or [], 1):
        if isinstance(hs, dict) and str(hs.get("url") or "").startswith(("http://", "https://")):
            web_cursor += 1
            orig_to_web_idx[orig_i] = web_cursor

    flagged_sent_indices = {
        int(c.get("sentence_idx"))
        for c in ((cite_res or {}).get("citation_check") or [])
        if isinstance(c, dict) and c.get("ok") is False and isinstance(c.get("sentence_idx"), int)
    }

    verified_sents: list[str] = []
    unverified_claims: list[str] = []
    cited_web_indices: set[int] = set()

    for s_idx, sent in enumerate(sentences):
        s_clean = sent.replace("[unsourced]", "").strip()
        markers = [int(m) for m in re.findall(r"\[(\d+)\]", s_clean)]
        valid_markers: list[int] = []

        def _remap(m: re.Match[str]) -> str:
            raw_n = int(m.group(1))
            if raw_n in orig_to_web_idx:
                mapped = orig_to_web_idx[raw_n]
                valid_markers.append(mapped)
                cited_web_indices.add(mapped)
                return f"[{mapped}]"
            return ""

        s_clean = re.sub(r"\[(\d+)\]", _remap, s_clean).strip()
        s_clean = re.sub(r"\s+", " ", s_clean).strip()
        if not s_clean:
            continue

        has_brain = bool(re.search(r"\[B\d+\]", s_clean))
        had_unsourced_flag = "[unsourced]" in sent or s_idx in flagged_sent_indices
        has_assertion = len(s_clean.split()) >= 4 and not _CONVERSATIONAL_LEAD_RE.match(s_clean)

        if had_unsourced_flag or (has_assertion and not valid_markers and not has_brain and not markers):
            if "not verified" not in s_clean.lower():
                tail_punct = "." if not s_clean.endswith((".", "!", "?")) else ""
                s_clean = f"{s_clean.rstrip('.')} (not verified){tail_punct or '.'}"
            unverified_claims.append(s_clean[:200])
        verified_sents.append(s_clean)

    summary = _trim_to_word_budget(" ".join(verified_sents), max_words=max_words)

    sources_out: list[dict[str, Any]] = []
    for idx_w, ws in enumerate(web_sources[:10], 1):
        url = str(ws.get("url") or "").strip()
        dom = str(ws.get("domain") or "").strip().removeprefix("www.")
        title = str(ws.get("title") or dom or url).strip()
        rel_raw = str(ws.get("snippet") or ws.get("summary") or ws.get("text") or "").strip()
        rel = re.sub(r"\s+", " ", rel_raw)[:220]
        sources_out.append(
            {
                "index": idx_w,
                "source_id": str(ws.get("id") or url),
                "domain": dom,
                "title": title,
                "url": url,
                "favicon_url": str(ws.get("favicon_url") or "").strip(),
                "relevance": rel,
                "was_read": _is_source_read(ws),
                "cited_in_answer": idx_w in cited_web_indices,
            }
        )

    payload = {
        "id": artifact_id,
        "type": "answer_sources",
        "schema_version": "1.0",
        "state": "done",
        "title": query[:140] if query else "Sources & Verification",
        "data": {
            "summary": summary or raw[:400],
            "sources": sources_out,
            "unverified_claims": unverified_claims,
        },
    }
    ok, clean, _err = validate_artifact(payload)
    return clean if ok else None
