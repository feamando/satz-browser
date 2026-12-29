"""
Unified FTS5 + Planck13 semantic search over notes, transcripts, links, captures, assets, tags, and Brain.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import time
from typing import Any

from satz_search import (
    analyze_search_query,
    cosine_top_k,
    encode_texts_normalized,
    encode_vec_i8,
    fuse_hybrid_candidates,
    score_lexical_idf,
)

_FTS_TOKEN_RE = re.compile(r"[0-9A-Za-zÀ-ÖØ-öø-ÿ_]{2,}")
ALL_SEARCH_TYPES = ("note", "transcript", "link", "capture", "asset", "tag", "brain")


def build_fts_match_query(raw_query: str, extra_terms: list[str] | None = None) -> str:
    tokens: list[str] = []
    seen: set[str] = set()
    for tok in _FTS_TOKEN_RE.findall(str(raw_query or "").lower()):
        if tok not in seen:
            seen.add(tok)
            tokens.append(f"{tok}*")
    for term in extra_terms or []:
        for tok in _FTS_TOKEN_RE.findall(str(term or "").lower()):
            if tok not in seen:
                seen.add(tok)
                tokens.append(f"{tok}*")
            if len(tokens) >= 12:
                break
        if len(tokens) >= 12:
            break
    if not tokens:
        return ""
    if len(tokens) == 1:
        return tokens[0]
    return " OR ".join(tokens[:12])


def _excerpt_around(text: str, query: str, max_len: int = 180) -> str:
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if not clean:
        return ""
    if len(clean) <= max_len:
        return clean
    q_low = str(query or "").strip().lower()
    idx = clean.lower().find(q_low) if q_low else -1
    if idx < 0 and q_low:
        for tok in _FTS_TOKEN_RE.findall(q_low):
            idx = clean.lower().find(tok)
            if idx >= 0:
                break
    if idx < 0 or idx < max_len // 2:
        return clean[:max_len].rstrip() + "..."
    start = max(0, idx - 50)
    end = min(len(clean), start + max_len)
    prefix = "..." if start > 0 else ""
    suffix = "..." if end < len(clean) else ""
    return f"{prefix}{clean[start:end].strip()}{suffix}"


class NotesSearchManager:
    """Executes fast FTS5 + lexical + Planck13 hybrid search across Notes v2 tables."""

    def __init__(self, notes_manager: Any) -> None:
        self.notes = notes_manager

    @property
    def runtime(self) -> Any:
        return self.notes.runtime

    def _compute_counts_and_tags_locked(self, db: sqlite3.Connection) -> tuple[dict[str, Any], dict[str, int], list[dict[str, Any]]]:
        count_rows = db.execute(
            """
            SELECT mode, kind, COUNT(*) AS cnt,
                   SUM(CASE WHEN pinned != 0 THEN 1 ELSE 0 END) AS pinned_cnt
            FROM satz_notes_meta
            WHERE deleted_at <= 0.0
            GROUP BY mode, kind
            """
        ).fetchall()
        counts: dict[str, Any] = {"all": 0, "meeting": 0, "thought": 0, "manual": 0, "pinned": 0}
        kind_counts: dict[str, int] = {"all": 0, "note": 0, "meeting": 0, "voice": 0, "capture": 0, "pinned": 0}
        for cr in count_rows:
            m_key = str(cr["mode"] or "manual")
            k_key = str(cr["kind"] or "note")
            c_val = int(cr["cnt"] or 0)
            p_val = int(cr["pinned_cnt"] or 0)
            counts["all"] += c_val
            kind_counts["all"] += c_val
            if m_key in counts:
                counts[m_key] += c_val
            if k_key in kind_counts:
                kind_counts[k_key] += c_val
            counts["pinned"] += p_val
            kind_counts["pinned"] += p_val

        tag_rows = db.execute(
            """
            SELECT tags_json FROM satz_notes_meta
            WHERE deleted_at <= 0.0 AND tags_json != '[]' AND tags_json != ''
            ORDER BY updated_at DESC
            LIMIT 400
            """
        ).fetchall()
        tag_freq: dict[str, int] = {}
        for tr in tag_rows:
            try:
                arr = json.loads(str(tr["tags_json"] or "[]"))
                if isinstance(arr, list):
                    for t in arr:
                        tl = str(t or "").strip().lstrip("#").lower()
                        if tl:
                            tag_freq[tl] = tag_freq.get(tl, 0) + 1
            except Exception:
                continue
        top_tags = [
            {"tag": k, "count": v}
            for k, v in sorted(tag_freq.items(), key=lambda item: (-item[1], item[0]))[:40]
        ]
        return counts, kind_counts, top_tags

    def _build_filter_sql(
        self,
        *,
        norm_mode: str,
        norm_kind: str,
        norm_tag: str,
        pinned_only: bool,
    ) -> tuple[str, list[Any]]:
        where_clauses: list[str] = ["m.deleted_at <= 0.0"]
        params: list[Any] = []
        if norm_mode in self.notes.valid_modes:
            where_clauses.append("m.mode = ?")
            params.append(norm_mode)
        elif norm_mode == "pinned" or pinned_only:
            where_clauses.append("m.pinned != 0")

        if norm_kind == "pinned":
            where_clauses.append("m.pinned != 0")
        elif norm_kind and norm_kind != "all":
            where_clauses.append("m.kind = ?")
            params.append(norm_kind)

        if norm_tag:
            where_clauses.append("LOWER(COALESCE(m.tags_json, '[]')) LIKE ?")
            params.append(f'%"{norm_tag}"%')

        return f"WHERE {' AND '.join(where_clauses)}", params

    def list_notes(
        self,
        *,
        query: str = "",
        mode: str = "all",
        kind: str = "",
        tag: str = "",
        pinned_only: bool = False,
        limit: int = 40,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Fast FTS5 + lexical + bounded semantic note search supporting 10k+ notes under 300ms."""
        if not self.notes._is_unlocked():
            return {
                "notes": [],
                "total": 0,
                "counts": {"all": 0, "meeting": 0, "thought": 0, "manual": 0, "pinned": 0},
                "kind_counts": {"all": 0, "note": 0, "meeting": 0, "voice": 0, "capture": 0, "pinned": 0},
                "tags": [],
                "locked": True,
            }

        # Clean up expired (>10s) soft deletes lazily with an O(1) indexed existence probe.
        now = time.time()
        needs_purge = False
        with self.runtime.store_lock:
            db = self.runtime.store.db
            self.notes.ensure_tables(db)
            row_exp = db.execute(
                "SELECT 1 FROM satz_notes_meta WHERE deleted_at > 0.0 AND deleted_at <= ? LIMIT 1",
                (now - 10.0,),
            ).fetchone()
            needs_purge = row_exp is not None
        if needs_purge:
            self.notes.purge_expired_deletes(max_age_secs=10.0)

        norm_mode = str(mode or "all").strip().lower()
        norm_kind = str(kind or "").strip().lower()
        norm_tag = str(tag or "").strip().lstrip("#").lower()
        clean_q = str(query or "").strip()
        if clean_q.startswith("#") and " " not in clean_q and not norm_tag:
            norm_tag = clean_q.lstrip("#").lower()
            clean_q = ""
        lim = max(1, min(200, int(limit or 40)))
        off = max(0, int(offset or 0))

        with self.runtime.store_lock:
            db = self.runtime.store.db
            counts, kind_counts, top_tags = self._compute_counts_and_tags_locked(db)
            where_sql, params = self._build_filter_sql(
                norm_mode=norm_mode,
                norm_kind=norm_kind,
                norm_tag=norm_tag,
                pinned_only=pinned_only,
            )

            if not clean_q:
                rows = db.execute(
                    f"""
                    SELECT m.*
                    FROM satz_notes_meta m
                    {where_sql}
                    ORDER BY m.pinned DESC, m.updated_at DESC
                    LIMIT ? OFFSET ?
                    """,
                    (*params, lim, off),
                ).fetchall()
                total_filtered = db.execute(
                    f"SELECT COUNT(*) AS cnt FROM satz_notes_meta m {where_sql}",
                    params,
                ).fetchone()["cnt"]
                notes_out: list[dict[str, Any]] = []
                for r in rows:
                    rd = dict(r)
                    snip_src = str(rd.get("summary") or rd.get("snippet_preview") or rd.get("transcript_preview") or "").strip()
                    snip = re.sub(r"\s+", " ", snip_src)[:180]
                    notes_out.append(
                        self.notes._row_to_summary(rd, snippet=snip, score=1.0 if rd.get("pinned") else 0.5)
                    )
                return {
                    "notes": notes_out,
                    "total": int(total_filtered),
                    "counts": counts,
                    "kind_counts": kind_counts,
                    "tags": top_tags,
                    "locked": False,
                }

            q_info = analyze_search_query(clean_q, domain="notes")
            fts_expr = build_fts_match_query(clean_q, q_info.get("expanded_terms"))
            fts_ranks: dict[str, tuple[int, float]] = {}
            candidate_rows_map: dict[str, sqlite3.Row] = {}

            if fts_expr:
                try:
                    fts_rows = db.execute(
                        f"""
                        SELECT m.*,
                               COALESCE(f.action_items, '') AS action_plain,
                               COALESCE(f.notes_body, '') AS notes_body,
                               COALESCE(f.transcript_body, '') AS transcript_body,
                               COALESCE(f.tags, '') AS tags_plain,
                               COALESCE(f.link_titles, '') AS link_titles,
                               COALESCE(f.link_snapshots, '') AS link_snapshots,
                               COALESCE(f.capture_quotes, '') AS capture_quotes,
                               COALESCE(f.asset_names, '') AS asset_names,
                               bm25(satz_notes_fts, 3.0, 2.0, 1.5, 1.2, 1.0, 1.8, 1.6, 0.9, 1.3, 1.4) AS bm25_rank
                        FROM satz_notes_fts f
                        JOIN satz_notes_meta m ON m.note_id = f.note_id
                        {where_sql} AND satz_notes_fts MATCH ?
                        ORDER BY bm25_rank ASC
                        LIMIT 200
                        """,
                        (*params, fts_expr),
                    ).fetchall()
                    for idx, fr in enumerate(fts_rows, start=1):
                        nid = str(fr["note_id"])
                        fts_ranks[nid] = (idx, float(fr["bm25_rank"] or 0.0))
                        candidate_rows_map[nid] = fr
                except sqlite3.OperationalError:
                    fts_ranks = {}

            # Supplement small result sets from satz_notes_meta directly (never full-join unindexed FTS)
            if len(candidate_rows_map) < 80:
                like_q = f"%{clean_q.lower()}%"
                sub_rows = db.execute(
                    f"""
                    SELECT m.*,
                           m.action_items_json AS action_plain,
                           m.snippet_preview AS notes_body,
                           m.transcript_preview AS transcript_body,
                           m.tags_json AS tags_plain,
                           '' AS link_titles,
                           '' AS link_snapshots,
                           '' AS capture_quotes,
                           '' AS asset_names
                    FROM satz_notes_meta m
                    {where_sql}
                      AND (
                        LOWER(m.title) LIKE ?
                        OR LOWER(m.summary) LIKE ?
                        OR LOWER(COALESCE(m.tags_json, '')) LIKE ?
                        OR LOWER(COALESCE(m.snippet_preview, '')) LIKE ?
                      )
                    ORDER BY m.updated_at DESC
                    LIMIT 80
                    """,
                    (*params, like_q, like_q, like_q, like_q),
                ).fetchall()
                for sr in sub_rows:
                    nid = str(sr["note_id"])
                    if nid not in candidate_rows_map:
                        candidate_rows_map[nid] = sr

            # Include small-library semantic scan only when total library <= 250 notes so 10k libraries stay sub-300ms
            if counts["all"] <= 250 and len(candidate_rows_map) < counts["all"]:
                extra_rows = db.execute(
                    f"""
                    SELECT m.*,
                           m.action_items_json AS action_plain,
                           m.snippet_preview AS notes_body,
                           m.transcript_preview AS transcript_body,
                           m.tags_json AS tags_plain,
                           '' AS link_titles,
                           '' AS link_snapshots,
                           '' AS capture_quotes,
                           '' AS asset_names
                    FROM satz_notes_meta m
                    {where_sql}
                    ORDER BY m.updated_at DESC
                    LIMIT 250
                    """,
                    params,
                ).fetchall()
                for er in extra_rows:
                    nid = str(er["note_id"])
                    if nid not in candidate_rows_map:
                        candidate_rows_map[nid] = er

            all_rows = list(candidate_rows_map.values())

        if not all_rows:
            return {
                "notes": [],
                "total": 0,
                "counts": counts,
                "kind_counts": kind_counts,
                "tags": top_tags,
                "locked": False,
            }

        sem_scores: dict[str, float] = {}
        sem_ranks: dict[str, int] = {}
        brain = getattr(self.runtime, "brain", None)
        allow_encode = counts["all"] <= 250
        if brain is not None and not getattr(brain, "locked", True):
            try:
                enc = brain.encoder_if_ready() if hasattr(brain, "encoder_if_ready") else None
                if enc is not None:
                    q_vec_arr = encode_texts_normalized(enc, [clean_q])
                    if q_vec_arr is not None and len(q_vec_arr) > 0:
                        q_vec = q_vec_arr[0]
                        id_blobs: list[tuple[str, bytes]] = []
                        missing_rows: list[tuple[str, float, str]] = []
                        for r in all_rows[:60]:
                            nid = str(r["note_id"])
                            upd = float(r["updated_at"] or 0.0)
                            cached = self.notes._note_vec_cache.get(nid)
                            if cached and cached[0] == upd:
                                id_blobs.append((nid, cached[1]))
                            elif allow_encode or len(all_rows) <= 30:
                                blob_txt = "\n".join(
                                    filter(
                                        None,
                                        [
                                            str(r["title"] or ""),
                                            str(r["summary"] or ""),
                                            str(r["action_plain"] or "")[:400],
                                            str(r["notes_body"] or "")[:700],
                                            str(r["transcript_body"] or "")[:900],
                                            str(r["link_titles"] or "")[:300],
                                            str(r["capture_quotes"] or "")[:400],
                                            str(r["tags_plain"] or "")[:200],
                                        ],
                                    )
                                )[:2200]
                                missing_rows.append((nid, upd, blob_txt))
                        if missing_rows:
                            vecs = encode_texts_normalized(enc, [x[2] for x in missing_rows])
                            if vecs is not None:
                                for (nid, upd, _), v in zip(missing_rows, vecs):
                                    packed = encode_vec_i8(v)
                                    self.notes._note_vec_cache[nid] = (upd, packed)
                                    id_blobs.append((nid, packed))
                        if id_blobs:
                            top_sem = cosine_top_k(q_vec, id_blobs, top_k=60, min_sim=0.14)
                            for idx, (nid, sim_val) in enumerate(top_sem, start=1):
                                sem_scores[nid] = float(sim_val)
                                sem_ranks[nid] = idx
            except Exception:
                sem_scores = {}

        lex_ranked: list[tuple[float, str]] = []
        lex_details: dict[str, dict[str, Any]] = {}
        row_by_id: dict[str, dict[str, Any]] = {}
        for r in all_rows:
            rd = dict(r)
            nid = str(rd["note_id"])
            row_by_id[nid] = rd
            doc_fields = {
                "title": str(rd.get("title") or ""),
                "subject": str(rd.get("summary") or ""),
                "body": "\n".join(
                    filter(
                        None,
                        [
                            str(rd.get("action_plain") or ""),
                            str(rd.get("notes_body") or ""),
                            str(rd.get("transcript_body") or ""),
                            str(rd.get("tags_plain") or ""),
                            str(rd.get("link_titles") or ""),
                            str(rd.get("link_snapshots") or ""),
                            str(rd.get("capture_quotes") or ""),
                            str(rd.get("asset_names") or ""),
                        ],
                    )
                ),
            }
            lex_res = score_lexical_idf(doc_fields, q_info, total_docs=max(10, counts["all"]))
            fts_info = fts_ranks.get(nid)
            eff_lex = float(lex_res["lex_score"])
            if fts_info is not None:
                eff_lex = min(1.0, max(eff_lex, 0.45) + 0.12)
            lex_res["eff_lex"] = eff_lex
            lex_details[nid] = lex_res
            if eff_lex > 0.05 or fts_info is not None:
                lex_ranked.append((eff_lex, nid))

        lex_ranked.sort(key=lambda item: item[0], reverse=True)
        lex_rank_map = {nid: idx for idx, (_, nid) in enumerate(lex_ranked, start=1)}

        candidates: list[dict[str, Any]] = []
        for nid, rd in row_by_id.items():
            lr = lex_details[nid]
            fts_info = fts_ranks.get(nid)
            eff_lex = float(lr["eff_lex"])
            sem_val = float(sem_scores.get(nid, 0.0))
            if eff_lex <= 0.01 and sem_val <= 0.14 and fts_info is None:
                continue
            age_days = max(0.0, (now - float(rd.get("updated_at") or 0.0)) / 86400.0)
            extra = (0.06 if rd.get("pinned") else 0.0) + 0.05 * math.exp(-age_days / 14.0)
            if fts_info is not None:
                extra += 0.04
            candidates.append(
                {
                    "id": nid,
                    "lex_rank": lex_rank_map.get(nid) or (fts_info[0] if fts_info else None),
                    "sem_rank": sem_ranks.get(nid),
                    "lex_score": eff_lex,
                    "sem_score": sem_val,
                    "has_strong_match": bool(lr["has_strong_match"] or fts_info is not None),
                    "primary_hits": int(lr["primary_hits"]) + (1 if fts_info is not None and int(lr["primary_hits"]) == 0 else 0),
                    "acronym_hits": int(lr["acronym_hits"]),
                    "synonym_hits": int(lr["synonym_hits"]),
                    "extra_boost": extra,
                    "penalty": 0.0,
                    "date": float(rd.get("updated_at") or 0.0),
                    "allow_sem_only": True,
                }
            )

        fused = fuse_hybrid_candidates(candidates, limit=max(20, lim + off), min_relevance=0.20, min_sem_only=0.58)
        sliced = fused[off : off + lim]
        notes_out = []
        for item in sliced:
            nid = str(item["id"])
            rd = row_by_id[nid]
            snip_src = str(rd.get("summary") or rd.get("notes_body") or rd.get("transcript_body") or "").strip()
            snip = _excerpt_around(snip_src, clean_q, max_len=180)
            notes_out.append(self.notes._row_to_summary(rd, snippet=snip, score=float(item.get("relevance_score") or 0.0)))

        return {
            "notes": notes_out,
            "total": len(fused),
            "counts": counts,
            "kind_counts": kind_counts,
            "tags": top_tags,
            "locked": False,
        }

    def unified_search(
        self,
        *,
        query: str = "",
        types: list[str] | None = None,
        mode: str = "all",
        kind: str = "",
        tag: str = "",
        pinned_only: bool = False,
        sort: str = "relevance",
        limit: int = 40,
        offset: int = 0,
        include_brain: bool = True,
    ) -> dict[str, Any]:
        """Single unified search across notes, transcripts, links, captures, assets, tags, and Brain."""
        t0 = time.perf_counter()
        enabled_types = {
            str(x).strip().lower()
            for x in (types or [])
            if str(x).strip().lower() in ALL_SEARCH_TYPES
        }
        if not enabled_types:
            enabled_types = set(ALL_SEARCH_TYPES)

        clean_q = str(query or "").strip()
        base = self.list_notes(
            query=clean_q,
            mode=mode,
            kind=kind,
            tag=tag,
            pinned_only=pinned_only,
            limit=limit,
            offset=offset,
        )
        if base.get("locked"):
            return {
                "ok": True,
                **base,
                "hits": [],
                "type_counts": {k: 0 for k in ALL_SEARCH_TYPES},
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }

        hits: list[dict[str, Any]] = []
        type_counts: dict[str, int] = {k: 0 for k in ALL_SEARCH_TYPES}
        matched_notes = list(base.get("notes") or [])

        # 1. Note & transcript hits from matched notes
        note_ids_matched = [str(n["note_id"]) for n in matched_notes]
        if "note" in enabled_types:
            for n in matched_notes:
                type_counts["note"] += 1
                hits.append(
                    {
                        "hit_id": f"note:{n['note_id']}",
                        "hit_type": "note",
                        "note_id": n["note_id"],
                        "slug": n["slug"],
                        "title": n["title"],
                        "excerpt": n.get("snippet") or n.get("summary") or "",
                        "badge": str(n.get("kind") or n.get("mode") or "note"),
                        "url": "",
                        "tags": n.get("tags") or [],
                        "kind": n.get("kind") or "note",
                        "pinned": bool(n.get("pinned")),
                        "updated_at": float(n.get("updated_at") or 0.0),
                        "score": float(n.get("score") or 0.5),
                    }
                )

        q_low = clean_q.lower()
        like_pat = f"%{q_low}%" if q_low else ""

        with self.runtime.store_lock:
            db = self.runtime.store.db
            # 2. Transcript hits (drive via FTS5 MATCH or metadata index — never unindexed FTS join!)
            if "transcript" in enabled_types:
                if clean_q:
                    t_fts_expr = build_fts_match_query(clean_q)
                    if t_fts_expr:
                        try:
                            t_rows = db.execute(
                                """
                                SELECT m.note_id, m.slug, m.title, m.kind, m.pinned, m.updated_at, f.transcript_body
                                FROM satz_notes_fts f
                                JOIN satz_notes_meta m ON m.note_id = f.note_id
                                WHERE f.satz_notes_fts MATCH ? AND m.deleted_at <= 0.0 AND LENGTH(f.transcript_body) > 0
                                LIMIT 40
                                """,
                                (f"transcript_body : ({t_fts_expr})",),
                            ).fetchall()
                        except sqlite3.OperationalError:
                            t_rows = []
                    else:
                        t_rows = []
                else:
                    t_rows = db.execute(
                        """
                        SELECT m.note_id, m.slug, m.title, m.kind, m.pinned, m.updated_at, m.transcript_preview AS transcript_body
                        FROM satz_notes_meta m
                        WHERE m.deleted_at <= 0.0 AND m.transcript_preview != ''
                        ORDER BY m.updated_at DESC
                        LIMIT 20
                        """
                    ).fetchall()
                for tr in t_rows:
                    tbody = str(tr["transcript_body"] or "")
                    if not clean_q or q_low in tbody.lower() or any(tok in tbody.lower() for tok in _FTS_TOKEN_RE.findall(q_low)):
                        type_counts["transcript"] += 1
                        hits.append(
                            {
                                "hit_id": f"transcript:{tr['note_id']}",
                                "hit_type": "transcript",
                                "note_id": str(tr["note_id"]),
                                "slug": str(tr["slug"]),
                                "title": str(tr["title"]),
                                "excerpt": _excerpt_around(tbody, clean_q),
                                "badge": "transcript",
                                "url": "",
                                "tags": [],
                                "kind": str(tr["kind"] or "meeting"),
                                "pinned": bool(tr["pinned"]),
                                "updated_at": float(tr["updated_at"] or 0.0),
                                "score": 0.82,
                            }
                        )

            # 3. Link hits
            if "link" in enabled_types:
                if clean_q:
                    l_rows = db.execute(
                        """
                        SELECT l.*, m.slug, m.title AS note_title, m.kind, m.pinned, m.updated_at
                        FROM satz_notes_links l
                        JOIN satz_notes_meta m ON m.note_id = l.note_id
                        WHERE m.deleted_at <= 0.0
                          AND (LOWER(l.url) LIKE ? OR LOWER(l.title) LIKE ? OR LOWER(l.site) LIKE ? OR LOWER(l.description) LIKE ? OR LOWER(l.snapshot_text) LIKE ?)
                        ORDER BY m.updated_at DESC
                        LIMIT 40
                        """,
                        (like_pat, like_pat, like_pat, like_pat, like_pat),
                    ).fetchall()
                else:
                    l_rows = db.execute(
                        """
                        SELECT l.*, m.slug, m.title AS note_title, m.kind, m.pinned, m.updated_at
                        FROM satz_notes_links l
                        JOIN satz_notes_meta m ON m.note_id = l.note_id
                        WHERE m.deleted_at <= 0.0
                        ORDER BY m.updated_at DESC
                        LIMIT 30
                        """
                    ).fetchall()
                for lr in l_rows:
                    type_counts["link"] += 1
                    hits.append(
                        {
                            "hit_id": f"link:{lr['link_id']}",
                            "hit_type": "link",
                            "note_id": str(lr["note_id"]),
                            "slug": str(lr["slug"]),
                            "title": str(lr["title"] or lr["url"]),
                            "excerpt": _excerpt_around(str(lr["snapshot_text"] or lr["description"] or lr["note_title"] or lr["url"]), clean_q),
                            "badge": str(lr["site"] or "link"),
                            "url": str(lr["url"]),
                            "tags": [],
                            "kind": str(lr["kind"] or "note"),
                            "pinned": bool(lr["pinned"]),
                            "updated_at": float(lr["updated_at"] or 0.0),
                            "score": 0.84,
                        }
                    )

            # 4. Capture hits
            if "capture" in enabled_types:
                if clean_q:
                    c_rows = db.execute(
                        """
                        SELECT c.*, m.slug, m.title AS note_title, m.kind, m.pinned, m.updated_at
                        FROM satz_notes_captures c
                        JOIN satz_notes_meta m ON m.note_id = c.note_id
                        WHERE m.deleted_at <= 0.0
                          AND (LOWER(c.quote) LIKE ? OR LOWER(c.source_title) LIKE ? OR LOWER(c.source_url) LIKE ?)
                        ORDER BY c.captured_at DESC
                        LIMIT 40
                        """,
                        (like_pat, like_pat, like_pat),
                    ).fetchall()
                else:
                    c_rows = db.execute(
                        """
                        SELECT c.*, m.slug, m.title AS note_title, m.kind, m.pinned, m.updated_at
                        FROM satz_notes_captures c
                        JOIN satz_notes_meta m ON m.note_id = c.note_id
                        WHERE m.deleted_at <= 0.0
                        ORDER BY c.captured_at DESC
                        LIMIT 30
                        """
                    ).fetchall()
                for cr in c_rows:
                    type_counts["capture"] += 1
                    hits.append(
                        {
                            "hit_id": f"capture:{cr['capture_id']}",
                            "hit_type": "capture",
                            "note_id": str(cr["note_id"]),
                            "slug": str(cr["slug"]),
                            "title": str(cr["source_title"] or cr["note_title"] or "Capture"),
                            "excerpt": _excerpt_around(str(cr["quote"] or ""), clean_q),
                            "badge": str(cr["origin"] or "capture"),
                            "url": str(cr["source_url"] or ""),
                            "tags": [],
                            "kind": str(cr["kind"] or "capture"),
                            "pinned": bool(cr["pinned"]),
                            "updated_at": float(cr["captured_at"] or cr["updated_at"] or 0.0),
                            "score": 0.83,
                        }
                    )

            # 5. Asset hits
            if "asset" in enabled_types:
                if clean_q:
                    a_rows = db.execute(
                        """
                        SELECT a.*, m.slug, m.title AS note_title, m.kind, m.pinned, m.updated_at
                        FROM satz_notes_assets a
                        JOIN satz_notes_meta m ON m.note_id = a.note_id
                        WHERE m.deleted_at <= 0.0
                          AND (LOWER(a.original_name) LIKE ? OR LOWER(a.alt) LIKE ? OR LOWER(a.mime) LIKE ?)
                        ORDER BY a.created_at DESC
                        LIMIT 40
                        """,
                        (like_pat, like_pat, like_pat),
                    ).fetchall()
                else:
                    a_rows = db.execute(
                        """
                        SELECT a.*, m.slug, m.title AS note_title, m.kind, m.pinned, m.updated_at
                        FROM satz_notes_assets a
                        JOIN satz_notes_meta m ON m.note_id = a.note_id
                        WHERE m.deleted_at <= 0.0
                        ORDER BY a.created_at DESC
                        LIMIT 30
                        """
                    ).fetchall()
                for ar in a_rows:
                    type_counts["asset"] += 1
                    hits.append(
                        {
                            "hit_id": f"asset:{ar['asset_id']}",
                            "hit_type": "asset",
                            "note_id": str(ar["note_id"]),
                            "slug": str(ar["slug"]),
                            "title": str(ar["original_name"]),
                            "excerpt": f"{ar['alt'] + ' ' if ar['alt'] else ''}in {ar['note_title']} ({ar['mime']})",
                            "badge": str(ar["mime"] or "asset"),
                            "url": "",
                            "tags": [],
                            "kind": str(ar["kind"] or "note"),
                            "pinned": bool(ar["pinned"]),
                            "updated_at": float(ar["created_at"] or ar["updated_at"] or 0.0),
                            "score": 0.8,
                        }
                    )

        # 6. Tag hits
        if "tag" in enabled_types:
            tag_q = q_low.lstrip("#")
            for tg in base.get("tags") or []:
                t_name = str(tg.get("tag") or "")
                if not tag_q or tag_q in t_name.lower():
                    type_counts["tag"] += 1
                    hits.append(
                        {
                            "hit_id": f"tag:{t_name}",
                            "hit_type": "tag",
                            "note_id": "",
                            "slug": "",
                            "title": f"#{t_name}",
                            "excerpt": f"{int(tg.get('count') or 0)} tagged notes",
                            "badge": f"{int(tg.get('count') or 0)}",
                            "url": "",
                            "tags": [t_name],
                            "kind": "tag",
                            "pinned": False,
                            "updated_at": 0.0,
                            "score": 0.78,
                        }
                    )

        # 7. Brain hits (excluding duplicate note slugs when query matches brain knowledge entities)
        brain = getattr(self.runtime, "brain", None)
        if include_brain and "brain" in enabled_types and brain is not None and not getattr(brain, "locked", True):
            try:
                known_note_slugs = {str(n.get("slug") or "") for n in matched_notes}
                brain_ents = brain.search_entities(clean_q, limit=25) if clean_q else []
                for ent in brain_ents:
                    eslug = str(ent.get("slug") or "")
                    etype = str(ent.get("type") or "fact")
                    if eslug in known_note_slugs and etype in ("note", "meeting_note"):
                        continue
                    type_counts["brain"] += 1
                    hits.append(
                        {
                            "hit_id": f"brain:{eslug}",
                            "hit_type": "brain",
                            "note_id": str((ent.get("attributes") or {}).get("note_id") or ""),
                            "slug": eslug,
                            "title": str(ent.get("name") or eslug),
                            "excerpt": _excerpt_around(str(ent.get("summary") or ent.get("body") or ""), clean_q),
                            "badge": f"Brain: {etype}",
                            "url": "",
                            "tags": [],
                            "kind": etype,
                            "pinned": False,
                            "updated_at": float(ent.get("timestamp_ts") or 0.0),
                            "score": 0.76,
                        }
                    )
            except Exception:
                pass

        if str(sort or "relevance").strip().lower() == "recent":
            hits.sort(key=lambda h: (-float(h.get("updated_at") or 0.0), -float(h.get("score") or 0.0)))
        else:
            hits.sort(key=lambda h: (-float(h.get("score") or 0.0), -float(h.get("updated_at") or 0.0)))

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "ok": True,
            **base,
            "hits": hits[: max(40, int(limit or 40) * 2)],
            "type_counts": type_counts,
            "elapsed_ms": elapsed_ms,
        }
