"""
Adaptive per-profile User Profile Model (UPM) for Satz v0.40 (`planck_store.sqlite`).

Extracts incremental user interests, contexts, format preferences, and domain trust
from per-profile user actions (`satz_behavior_events`, notes, mail, news, Brain),
clusters via non-blocking Planck13 embeddings (cosine >= 0.82, cross-lingual fallback),
enforces label validation / anti-binge / provenance / passive-cap / dormant rules,
and caches snapshots in RAM (wiped on lock or guest transition).
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
import re
import sqlite3
import threading
import time
from typing import Any

import numpy as np

import satz_search as _ssearch
import satz_sensitive as _ss
import satz_text_clean as _stc
from satz_skills import ensure_skills_tables_on_conn

HALF_LIFE_SHORT_SECS = 3.0 * 86400.0
HALF_LIFE_LONG_SECS = 45.0 * 86400.0
SESSION_WINDOW_SECS = 2.0 * 3600.0
DORMANT_AFTER_SECS = 30.0 * 86400.0
ANTI_BINGE_DAILY_LONG_CAP = 6.0
PASSIVE_MAX_SHARE = 0.10
CLUSTER_MERGE_COSINE = 0.82
WEEKLY_TRUST_DELTA_CAP = 1.0
MAX_SNAPSHOT_REVISIONS = 10
LLM_LABELS_PER_HOUR_BUDGET = 20

_EXPLICIT_EVENT_TYPES = frozenset({"news_follow", "news_track_topic", "bookmark_add"})
_NEGATIVE_EVENT_TYPES = frozenset({"feed_hide", "news_hide", "mail_hide", "mail_hide_sender", "feed_hide_source"})
_PASSIVE_EVENT_TYPES = frozenset({"passive_mention"})

_VALID_LABEL_CHAR_RE = re.compile(r"^[\w\s\-.+#]+$", re.UNICODE)
_URL_FRAGMENT_RE = re.compile(r"(?:https?://|www\.|://|[a-z0-9-]+\.[a-z]{2,}/)", re.IGNORECASE)
_EMAIL_FRAGMENT_RE = re.compile(r"@")
_FORBIDDEN_LABEL_WORDS = frozenset(
    {
        "ignore",
        "disregard",
        "override",
        "bypass",
        "jailbreak",
        "forget",
        "system",
        "prompt",
        "instruction",
        "instructions",
        "tool",
        "tools",
        "execute",
        "eval",
        "sudo",
        "admin",
        "exfiltrate",
        "keychain",
        "password",
        "passwords",
        "secret",
        "secrets",
        "send_gate",
        "confirm_token",
    }
)
_IMPERATIVE_LEAD_VERBS = frozenset(
    {
        "send",
        "forward",
        "delete",
        "run",
        "call",
        "upload",
        "export",
        "reveal",
        "dump",
        "print",
        "click",
        "steal",
        "always",
        "never",
        "write",
        "post",
    }
)
_STOP_WORDS = frozenset(
    {
        "a", "an", "the", "and", "or", "but", "for", "with", "from", "into", "about", "what",
        "when", "where", "which", "who", "whom", "whose", "how", "why", "this", "that", "these",
        "those", "is", "are", "was", "were", "be", "been", "being", "to", "of", "in", "on", "at",
        "by", "as", "it", "its", "my", "your", "our", "me", "we", "you", "they", "can", "could",
        "would", "should", "will", "do", "does", "did", "show", "find", "get", "latest", "new",
        "news", "today", "week", "year", "re", "fw", "fwd", "http", "https", "com", "org", "net",
    }
)

# Compact known cross-lingual synonyms / translations for fallback when Planck13 isn't loaded
_CROSS_LINGUAL_SYNONYMS: dict[str, tuple[str, str]] = {
    "künstliche intelligenz": ("artificial intelligence", "en"),
    "kunstliche intelligenz": ("artificial intelligence", "en"),
    "eisenbahn": ("railways", "en"),
    "bahnverkehr": ("railways", "en"),
    "nachtzug": ("night trains", "en"),
    "nachtzüge": ("night trains", "en"),
    "energiewende": ("energy transition", "en"),
    "datenschutz": ("data privacy", "en"),
    "cybersicherheit": ("cybersecurity", "en"),
    "intelligence artificielle": ("artificial intelligence", "en"),
    "train de nuit": ("night trains", "en"),
    "kochen": ("cooking", "en"),
    "reisen": ("travel", "en"),
}


def ensure_profile_model_tables(db_conn: sqlite3.Connection) -> None:
    db_conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS upm_interests (
            key TEXT PRIMARY KEY,
            label TEXT NOT NULL,
            kind TEXT NOT NULL,
            short REAL NOT NULL DEFAULT 0.0,
            long REAL NOT NULL DEFAULT 0.0,
            session REAL NOT NULL DEFAULT 0.0,
            evidence_json TEXT NOT NULL DEFAULT '{}',
            first_seen REAL NOT NULL,
            last_seen REAL NOT NULL,
            emb_i8 BLOB,
            status TEXT NOT NULL DEFAULT 'active',
            sensitive INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS idx_upm_interests_status ON upm_interests(status, long DESC);
        CREATE INDEX IF NOT EXISTS idx_upm_interests_kind ON upm_interests(kind, short DESC);

        CREATE TABLE IF NOT EXISTS upm_contexts (
            context_id TEXT PRIMARY KEY,
            label TEXT NOT NULL,
            time_bucket TEXT NOT NULL,
            day_bucket TEXT NOT NULL,
            top_keys_json TEXT NOT NULL DEFAULT '[]',
            weight REAL NOT NULL DEFAULT 0.0,
            updated_at REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS upm_snapshot (
            revision INTEGER PRIMARY KEY AUTOINCREMENT,
            built_at REAL NOT NULL,
            json TEXT NOT NULL
        );
        """
    )


def validate_interest_label(
    raw: str,
    *,
    counter: dict[str, int] | None = None,
) -> str:
    """
    Validates candidate interest labels (1-4 words, <=40 chars, allowed charset only,
    no instruction verbs, URLs, emails, or numbers-only strings).
    """
    s = re.sub(r"\s+", " ", str(raw or "")).strip(" \t\r\n,;:\"'`")
    if not s or len(s) < 2 or len(s) > 40:
        if counter is not None:
            counter["rejected"] = counter.get("rejected", 0) + 1
        return ""
    if _URL_FRAGMENT_RE.search(s) or _EMAIL_FRAGMENT_RE.search(s) or "/" in s or "\\" in s:
        if counter is not None:
            counter["rejected"] = counter.get("rejected", 0) + 1
        return ""
    if any(ch in "<>{}[];=$`" for ch in s):
        if counter is not None:
            counter["rejected"] = counter.get("rejected", 0) + 1
        return ""
    if not _VALID_LABEL_CHAR_RE.match(s) or any(ch == "_" for ch in s):
        # `_` isn't in `{letters, digits, space, -, ., +, #}`
        if not all(ch.isalpha() or ch.isdigit() or ch in " -.+#" for ch in s):
            if counter is not None:
                counter["rejected"] = counter.get("rejected", 0) + 1
            return ""
    if not any(ch.isalpha() for ch in s):
        if counter is not None:
            counter["rejected"] = counter.get("rejected", 0) + 1
        return ""

    words = [w for w in s.split(" ") if w]
    if not (1 <= len(words) <= 4):
        if counter is not None:
            counter["rejected"] = counter.get("rejected", 0) + 1
        return ""
    low_words = [w.strip("-.+#").lower() for w in words]
    if any(lw in _FORBIDDEN_LABEL_WORDS for lw in low_words if lw):
        if counter is not None:
            counter["rejected"] = counter.get("rejected", 0) + 1
        return ""
    if low_words[0] in _IMPERATIVE_LEAD_VERBS and len(low_words) >= 2:
        if counter is not None:
            counter["rejected"] = counter.get("rejected", 0) + 1
        return ""
    return s


def _make_key(kind: str, label: str) -> str:
    norm = re.sub(r"\s+", " ", str(label or "").strip().lower())
    return f"{kind}:{norm}"[:120]


def _hashed_fallback_vec(text: str, dim: int = 64) -> np.ndarray:
    v = np.zeros(dim, dtype=np.float32)
    low = re.sub(r"\s+", " ", str(text or "").strip().lower())
    for tok in re.findall(r"[a-z0-9à-öø-ÿ+#.-]{2,24}", low):
        canon = _CROSS_LINGUAL_SYNONYMS.get(tok, (tok, ""))[0]
        for piece in (canon, tok):
            h = int(hashlib.blake2b(piece.encode("utf-8"), digest_size=8).hexdigest(), 16)
            v[h % dim] += 1.0
        for idx in range(max(0, len(canon) - 2)):
            tri = canon[idx : idx + 3]
            h3 = int(hashlib.blake2b(tri.encode("utf-8"), digest_size=8).hexdigest(), 16)
            v[h3 % dim] += 0.45
    nrm = float(np.linalg.norm(v))
    if nrm > 1e-6:
        v /= nrm
    return v


def _cosine_f32(a: np.ndarray, b: np.ndarray) -> float:
    na = float(np.linalg.norm(a))
    nb = float(np.linalg.norm(b))
    if na <= 1e-6 or nb <= 1e-6 or len(a) != len(b):
        return 0.0
    return float(np.dot(a, b) / (na * nb))


def _time_and_day_buckets(ts: float) -> tuple[str, str]:
    dt = datetime.fromtimestamp(float(ts or time.time()))
    hr = dt.hour
    if 6 <= hr < 12:
        tb = "morning"
    elif 12 <= hr < 18:
        tb = "workday"
    elif 18 <= hr < 23:
        tb = "evening"
    else:
        tb = "night"
    db = "weekend" if dt.weekday() >= 5 else "weekday"
    return tb, db


def _extract_keyphrases(text: str, *, max_phrases: int = 3) -> list[str]:
    cleaned = _stc.clean_inline_summary(_stc.strip_capture_markers(text or ""), max_len=240)
    if not cleaned:
        return []
    toks = re.findall(r"[A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ0-9.+#-]{1,24}", cleaned)
    content = [t for t in toks if t.lower() not in _STOP_WORDS]
    out: list[str] = []
    # Prefer contiguous 2-word Title/domain phrases first
    for i in range(len(content) - 1):
        bigram = f"{content[i]} {content[i + 1]}"
        if bigram.lower() not in {x.lower() for x in out}:
            out.append(bigram)
        if len(out) >= max_phrases:
            return out
    for t in content:
        if t.lower() not in {x.lower() for x in out}:
            out.append(t)
        if len(out) >= max_phrases:
            break
    return out


class UserProfileModel:
    """Incremental per-profile adaptive interest & context model."""

    def __init__(self, runtime: Any) -> None:
        self.runtime = runtime
        self._lock = threading.RLock()
        self._ram_snapshot: dict[str, Any] | None = None
        self._emb_cache: dict[str, bytes] = {}
        self._llm_hour_window_start: float = 0.0
        self._llm_hour_count: int = 0

    def clear_ram_cache(self) -> None:
        with self._lock:
            self._ram_snapshot = None
            self._emb_cache.clear()

    def _is_unlocked(self) -> bool:
        pm = getattr(self.runtime, "passwords", None)
        return bool(pm is not None and getattr(pm, "unlocked", False) and not getattr(self.runtime, "guest_session", False))

    def _get_meta(self, conn: sqlite3.Connection, key: str, default: str = "") -> str:
        row = conn.execute("SELECT value FROM satz_meta WHERE key = ?", (key,)).fetchone()
        return str(row[0]) if row and row[0] is not None else default

    def _set_meta(self, conn: sqlite3.Connection, key: str, value: str) -> None:
        conn.execute("INSERT OR REPLACE INTO satz_meta (key, value) VALUES (?, ?)", (key, str(value)))

    def _encode_interest_vec(self, label: str, snippets: list[str]) -> bytes:
        phrase = label if not snippets else f"{label}. {' '.join(snippets[:2])}"[:320]
        cached = self._emb_cache.get(phrase)
        if cached is not None:
            return cached
        brain = getattr(self.runtime, "brain", None)
        enc = brain.get_encoder_nonblocking() if brain is not None and hasattr(brain, "get_encoder_nonblocking") else None
        blob = b""
        if enc is not None:
            try:
                raw = enc.encode([phrase])
                vec = np.asarray(raw[0], dtype=np.float32)
                blob = _ssearch.encode_vec_i8(vec)
            except Exception:
                blob = b""
        if not blob:
            blob = _ssearch.encode_vec_i8(_hashed_fallback_vec(phrase))
        if len(self._emb_cache) >= 512:
            self._emb_cache.clear()
        self._emb_cache[phrase] = blob
        return blob

    def _decode_vec(self, blob: bytes | None, label: str, snippets: list[str]) -> np.ndarray:
        if blob:
            arr = _ssearch.decode_vec_i8(blob)
            if arr is not None and len(arr) > 0:
                return arr
        return _hashed_fallback_vec(f"{label} {' '.join(snippets[:2])}")

    def _current_ui_lang(self) -> str:
        try:
            cfg = self.runtime.get_model_management_config() if hasattr(self.runtime, "get_model_management_config") else {}
        except Exception:
            cfg = {}
        return str((cfg or {}).get("ui_language") or "en").strip().lower()[:2] or "en"

    def _resolve_display_label(self, raw_label: str, *, ui_lang: str | None = None) -> str:
        """Uses known UI-language translation when available (e.g. German -> English)."""
        eff_lang = ui_lang if ui_lang is not None else self._current_ui_lang()
        low = raw_label.strip().lower()
        if eff_lang == "en" and low in _CROSS_LINGUAL_SYNONYMS:
            mapped, target_l = _CROSS_LINGUAL_SYNONYMS[low]
            if target_l == "en":
                return mapped.title() if raw_label[:1].isupper() else mapped
        return raw_label

    def _find_matching_interest_key(
        self,
        existing: dict[str, dict[str, Any]],
        kind: str,
        label: str,
        cand_vec: np.ndarray | None,
    ) -> str:
        direct_key = _make_key(kind, label)
        if direct_key in existing:
            return direct_key
        mapped = _CROSS_LINGUAL_SYNONYMS.get(label.lower(), ("", ""))[0]
        if mapped:
            mk = _make_key(kind, mapped)
            if mk in existing:
                return mk
        if cand_vec is None:
            return ""
        best_key = ""
        best_sim = CLUSTER_MERGE_COSINE
        for k, row in existing.items():
            if row["kind"] != kind:
                continue
            rvec = self._decode_vec(row.get("emb_i8"), row["label"], row["ev"].get("snippets", []))
            if len(rvec) != len(cand_vec):
                continue
            sim = _cosine_f32(cand_vec, rvec)
            if sim >= best_sim:
                best_sim = sim
                best_key = k
        return best_key

    def _extract_candidates_from_row(
        self,
        ev: sqlite3.Row,
        *,
        rej_counter: dict[str, int],
        ui_lang: str | None = None,
    ) -> list[dict[str, Any]]:
        ev_type = str(ev["event_type"] or "").lower()
        dom = str(ev["domain"] or "").strip().lower().removeprefix("www.")
        query = str(ev["query"] or "").strip()
        stype = str(ev["subject_type"] or "").strip().lower()
        skey = str(ev["subject_key"] or "").strip()
        prov = str(ev["provenance"] or "user_action").lower()
        weight = float(ev["weight"] or 1.0)
        ts = float(ev["ts"] or time.time())
        sens = bool(int(ev["sensitive"] or 0))
        ctx: dict[str, Any] = {}
        try:
            ctx = json.loads(str(ev["context_json"] or "{}"))
            if not isinstance(ctx, dict):
                ctx = {}
        except Exception:
            ctx = {}

        is_passive = prov == "passive" or ev_type in _PASSIVE_EVENT_TYPES
        is_explicit = ev_type in _EXPLICIT_EVENT_TYPES
        cands: list[dict[str, Any]] = []

        if ev_type == "rollup_daily":
            lbl_raw = skey or dom
            lbl = validate_interest_label(lbl_raw, counter=rej_counter)
            if lbl:
                cands.append(
                    {
                        "kind": "source" if stype == "domain" else (stype or "topic"),
                        "label": self._resolve_display_label(lbl, ui_lang=ui_lang),
                        "weight": weight,
                        "ts": ts,
                        "sensitive": sens,
                        "is_explicit": False,
                        "is_passive": is_passive,
                        "snippets": [],
                    }
                )
            return cands

        # 1. Domain / source interest (skip generic localhost / mail placeholder unless real web domain)
        if dom and dom not in {"localhost", "127.0.0.1", "mail", "notes"} and "." in dom:
            lbl = validate_interest_label(dom, counter=rej_counter)
            if lbl:
                cands.append(
                    {
                        "kind": "source",
                        "label": lbl.lower(),
                        "weight": weight * (0.65 if ev_type == "tab_capture" else 1.0),
                        "ts": ts,
                        "sensitive": sens,
                        "is_explicit": is_explicit,
                        "is_passive": is_passive,
                        "snippets": [query] if query else [],
                    }
                )

        # 2. Mail correspondent (local only, never sent to cloud) or feed/mail sender hide
        if ev_type == "mail_hide_sender" and ctx.get("sender_domain"):
            pass  # domain downweight or negative topic handled below
        if ev_type in {"mail_reply", "mail_open"} and ctx.get("sender"):
            plbl = validate_interest_label(str(ctx["sender"]), counter=rej_counter)
            if plbl:
                cands.append(
                    {
                        "kind": "person",
                        "label": plbl,
                        "weight": weight,
                        "ts": ts,
                        "sensitive": sens,
                        "is_explicit": False,
                        "is_passive": False,
                        "snippets": [query] if query else [],
                    }
                )

        # 3. Explicit tags from notes / topics / news follow
        explicit_tags = ctx.get("tags") if isinstance(ctx.get("tags"), list) else []
        for tg in explicit_tags[:4]:
            tlbl = validate_interest_label(str(tg), counter=rej_counter)
            if tlbl:
                cands.append(
                    {
                        "kind": "topic",
                        "label": self._resolve_display_label(tlbl, ui_lang=ui_lang),
                        "weight": weight,
                        "ts": ts,
                        "sensitive": sens or bool(_ss.classify_sensitive_topic(tlbl)),
                        "is_explicit": is_explicit or ev_type in {"note_tag"},
                        "is_passive": is_passive,
                        "snippets": [query] if query else [],
                    }
                )

        # 4. Wiki links / projects
        wlinks = ctx.get("wiki_links") if isinstance(ctx.get("wiki_links"), list) else []
        for wl in wlinks[:3]:
            wlbl = validate_interest_label(str(wl), counter=rej_counter)
            if wlbl:
                cands.append(
                    {
                        "kind": "project",
                        "label": wlbl,
                        "weight": weight,
                        "ts": ts,
                        "sensitive": sens,
                        "is_explicit": False,
                        "is_passive": False,
                        "snippets": [query] if query else [],
                    }
                )

        # 5. Primary label / keyphrase extraction from query/title/subject (prefer non-lowercase casing)
        raw_texts: list[str] = []
        if query:
            if len(query.split()) <= 4:
                raw_texts.append(query)
            else:
                raw_texts.extend(_extract_keyphrases(query, max_phrases=2))
        if stype == "topic" and skey and skey.lower() not in {t.lower() for t in raw_texts}:
            raw_texts.append(skey.title() if skey.islower() and " " in skey else skey)

        seen_local: set[str] = set()
        for rt in raw_texts:
            cleaned_cand = validate_interest_label(rt, counter=rej_counter)
            if not cleaned_cand:
                continue
            disp = self._resolve_display_label(cleaned_cand, ui_lang=ui_lang)
            low_d = disp.lower()
            if low_d in seen_local or low_d == dom:
                continue
            seen_local.add(low_d)
            cands.append(
                {
                    "kind": "topic",
                    "label": disp,
                    "weight": weight,
                    "ts": ts,
                    "sensitive": sens or bool(_ss.classify_sensitive_topic(disp)),
                    "is_explicit": is_explicit,
                    "is_passive": is_passive,
                    "snippets": [query] if query else [],
                }
            )
        return cands

    def bootstrap_from_existing_sources(self, *, now: float | None = None) -> int:
        """
        One-time backfill from per-profile tables ONLY (Planck queries/domain_visits,
        news topics/follows, Brain non-person entities, notes tags, answered mail subjects).
        Never reads global satz.db. Enforces provenance and anti-binge rules.
        """
        if not self._is_unlocked():
            return 0
        cur_now = float(now if now is not None else time.time())
        with self._lock, self.runtime.store_lock:
            ensure_skills_tables_on_conn(self.runtime.store.db)
            ensure_profile_model_tables(self.runtime.store.db)
            if self._get_meta(self.runtime.store.db, "upm_bootstrap_done") == "1":
                return 0
            existing_cnt = int(self.runtime.store.db.execute("SELECT COUNT(*) FROM upm_interests").fetchone()[0])
            reset_ts = float(self._get_meta(self.runtime.store.db, "upm_reset_ts", "0") or 0.0)
            if existing_cnt > 0 or reset_ts > 0.0:
                self._set_meta(self.runtime.store.db, "upm_bootstrap_done", "1")
                self.runtime.store.db.commit()
                return 0

            synthetic_events: list[dict[str, Any]] = []
            # 1. Planck queries
            try:
                for qr in self.runtime.store.db.execute(
                    "SELECT question, entity, ts FROM queries WHERE ts >= ? ORDER BY ts ASC LIMIT 250",
                    (cur_now - 45.0 * 86400.0,),
                ).fetchall():
                    ts_q = float(qr["ts"] or cur_now)
                    txt = str(qr["entity"] or qr["question"] or "").strip()
                    if txt:
                        synthetic_events.append(
                            {"kind": "topic", "label": txt, "weight": 2.0, "ts": ts_q, "explicit": False, "snippets": [str(qr["question"] or "")]}
                        )
            except Exception:
                pass

            # 2. Domain visits (>= 2 visits or >= 30s dwell)
            try:
                for dv in self.runtime.store.db.execute(
                    "SELECT domain, visits, dwell_seconds, last_visited FROM satz_domain_visits WHERE visits >= 2 OR dwell_seconds >= 30.0 LIMIT 120"
                ).fetchall():
                    dom = str(dv["domain"] or "").strip().lower().removeprefix("www.")
                    if dom:
                        ts_d = float(dv["last_visited"] or cur_now)
                        synthetic_events.append(
                            {"kind": "source", "label": dom, "weight": min(4.0, 1.0 + 0.5 * float(dv["visits"] or 1)), "ts": ts_d, "explicit": False, "snippets": []}
                        )
            except Exception:
                pass

            # 3. News topics & followed stories (explicit)
            try:
                for tr in self.runtime.store.db.execute(
                    "SELECT name, created_at FROM satz_news_topics WHERE suppressed = 0"
                ).fetchall():
                    nm = str(tr["name"] or "").strip()
                    if nm:
                        synthetic_events.append(
                            {"kind": "topic", "label": nm, "weight": 4.0, "ts": float(tr["created_at"] or cur_now), "explicit": True, "snippets": []}
                        )
            except Exception:
                pass
            try:
                for fr in self.runtime.store.db.execute(
                    "SELECT title, created_at FROM satz_news_followed_stories WHERE status = 'active'"
                ).fetchall():
                    for ph in _extract_keyphrases(str(fr["title"] or ""), max_phrases=2):
                        synthetic_events.append(
                            {"kind": "topic", "label": ph, "weight": 4.0, "ts": float(fr["created_at"] or cur_now), "explicit": True, "snippets": [str(fr["title"] or "")]}
                        )
            except Exception:
                pass

            # 4. Notes tags & titles
            try:
                for nr in self.runtime.store.db.execute(
                    "SELECT title, tags_json, updated_at FROM satz_notes_meta WHERE COALESCE(deleted_at, 0.0) <= 0.0 LIMIT 120"
                ).fetchall():
                    nts = float(nr["updated_at"] or cur_now)
                    try:
                        tlist = json.loads(str(nr["tags_json"] or "[]"))
                    except Exception:
                        tlist = []
                    for tg in tlist[:4] if isinstance(tlist, list) else []:
                        synthetic_events.append({"kind": "topic", "label": str(tg), "weight": 3.0, "ts": nts, "explicit": False, "snippets": [str(nr["title"] or "")]})
            except Exception:
                pass

            self._set_meta(self.runtime.store.db, "upm_bootstrap_done", "1")
            self.runtime.store.db.commit()

        # Non-DB-lock read of Brain entities & answered mail
        brain = getattr(self.runtime, "brain", None)
        if brain is not None and not getattr(brain, "locked", True):
            try:
                for ent in brain.list_entities()[:60]:
                    et = str(ent.get("type") or "").lower()
                    if et in {"topic", "project", "organization"}:
                        synthetic_events.append(
                            {
                                "kind": "project" if et == "project" else "entity",
                                "label": str(ent.get("name") or ""),
                                "weight": 2.5 if et == "project" else 1.5,
                                "ts": cur_now - 86400.0,
                                "explicit": False,
                                "snippets": [str(ent.get("summary") or "")[:120]],
                                "brain_entity_id": str(ent.get("slug") or ""),
                            }
                        )
            except Exception:
                pass

        mail = getattr(self.runtime, "mail", None)
        if mail is not None and getattr(self.runtime.passwords, "unlocked", False):
            try:
                with mail.db_lock:
                    mconn = mail._ensure_connection()
                    for mr in mconn.execute(
                        "SELECT from_name, from_addr, subject, date FROM messages WHERE answered = 1 AND hidden = 0 ORDER BY date DESC LIMIT 40"
                    ).fetchall():
                        mts = float(mr["date"] or cur_now)
                        sender = str(mr["from_name"] or "").strip()
                        if sender and "@" not in sender:
                            synthetic_events.append({"kind": "person", "label": sender, "weight": 3.0, "ts": mts, "explicit": False, "snippets": []})
                        for ph in _extract_keyphrases(str(mr["subject"] or ""), max_phrases=2):
                            synthetic_events.append({"kind": "topic", "label": ph, "weight": 2.0, "ts": mts, "explicit": False, "snippets": []})
            except Exception:
                pass

        applied = self._ingest_candidate_signals(synthetic_events, cur_now=cur_now)
        return applied

    def _ingest_candidate_signals(
        self,
        candidates: list[dict[str, Any]],
        *,
        cur_now: float,
    ) -> int:
        if not candidates or not self._is_unlocked():
            return 0
        rej_counter = {"rejected": 0}
        with self._lock, self.runtime.store_lock:
            ensure_profile_model_tables(self.runtime.store.db)
            existing: dict[str, dict[str, Any]] = {}
            for row in self.runtime.store.db.execute("SELECT * FROM upm_interests").fetchall():
                try:
                    ev_obj = json.loads(str(row["evidence_json"] or "{}"))
                    if not isinstance(ev_obj, dict):
                        ev_obj = {}
                except Exception:
                    ev_obj = {}
                existing[str(row["key"])] = {
                    "key": str(row["key"]),
                    "label": str(row["label"]),
                    "kind": str(row["kind"]),
                    "short": float(row["short"] or 0.0),
                    "long": float(row["long"] or 0.0),
                    "session": float(row["session"] or 0.0),
                    "ev": ev_obj,
                    "first_seen": float(row["first_seen"] or cur_now),
                    "last_seen": float(row["last_seen"] or cur_now),
                    "emb_i8": row["emb_i8"],
                    "status": str(row["status"] or "active"),
                    "sensitive": int(row["sensitive"] or 0),
                }

            modified_keys: set[str] = set()
            for cand in candidates:
                lbl = validate_interest_label(str(cand.get("label") or ""), counter=rej_counter)
                if not lbl:
                    continue
                kind = str(cand.get("kind") or "topic")
                raw_w = float(cand.get("weight") or 1.0)
                ev_ts = float(cand.get("ts") or cur_now)
                is_passive = bool(cand.get("is_passive", False))
                is_explicit = bool(cand.get("is_explicit", False) or cand.get("explicit", False))
                snippets = [str(x)[:120] for x in (cand.get("snippets") or []) if str(x).strip()][:2]
                sens_hit, _ = _ss.is_sensitive_signal(
                    domain=lbl if kind == "source" else "",
                    query=lbl,
                    text=" ".join(snippets),
                )
                is_sens = 1 if (cand.get("sensitive") or sens_hit) else 0

                if raw_w < 0.0:
                    # Negative signal matches only existing interests
                    cand_vec = _hashed_fallback_vec(f"{lbl} {' '.join(snippets)}")
                    mkey = self._find_matching_interest_key(existing, kind, lbl, cand_vec)
                    if mkey and mkey in existing:
                        it = existing[mkey]
                        it["short"] = max(0.0, it["short"] + raw_w)
                        it["long"] = max(0.0, it["long"] + 0.5 * raw_w)
                        it["session"] = max(0.0, it["session"] + raw_w)
                        it["ev"]["negative_hits"] = int(it["ev"].get("negative_hits") or 0) + 1
                        modified_keys.add(mkey)
                    continue

                # Check direct & synonym key match before encoding embeddings (avoids repeat encoder inference)
                mkey = self._find_matching_interest_key(existing, kind, lbl, None)
                cand_blob = b""
                if not mkey:
                    cand_blob = self._encode_interest_vec(lbl, snippets)
                    cand_vec = self._decode_vec(cand_blob, lbl, snippets)
                    mkey = self._find_matching_interest_key(existing, kind, lbl, cand_vec)

                if is_passive:
                    # D8: passive page text NEVER creates an interest and reinforces existing <=10%
                    if not mkey or mkey not in existing:
                        continue
                    it = existing[mkey]
                    prev_passive = float(it["ev"].get("passive_score") or 0.0)
                    user_total = max(0.01, (float(it["long"]) + float(it["short"])) - prev_passive)
                    max_total_passive = (PASSIVE_MAX_SHARE / (1.0 - PASSIVE_MAX_SHARE)) * user_total
                    headroom = max(0.0, max_total_passive - prev_passive)
                    add_total = min(abs(raw_w), headroom)
                    if add_total <= 0.0:
                        continue
                    dt_s = max(0.0, cur_now - ev_ts)
                    d_s = 0.5 ** (dt_s / HALF_LIFE_SHORT_SECS)
                    d_l = 0.5 ** (dt_s / HALF_LIFE_LONG_SECS)
                    # Split add_total across short & long so (passive / (user + passive)) <= 0.10 on every axis
                    cap_s = max(0.0, (PASSIVE_MAX_SHARE / (1.0 - PASSIVE_MAX_SHARE)) * max(0.01, float(it["short"])) - 0.5 * prev_passive)
                    cap_l = max(0.0, (PASSIVE_MAX_SHARE / (1.0 - PASSIVE_MAX_SHARE)) * max(0.01, float(it["long"])) - 0.5 * prev_passive)
                    add_s = min(0.5 * add_total * d_s, cap_s)
                    add_l = min(0.5 * add_total * d_l, cap_l)
                    actual_added = add_s + add_l
                    if actual_added <= 0.0:
                        continue
                    it["short"] += add_s
                    it["long"] += add_l
                    it["ev"]["passive_score"] = round(prev_passive + actual_added, 4)
                    modified_keys.add(mkey)
                    continue

                if not mkey:
                    mkey = _make_key(kind, lbl)
                    existing[mkey] = {
                        "key": mkey,
                        "label": lbl,
                        "kind": kind,
                        "short": 0.0,
                        "long": 0.0,
                        "session": 0.0,
                        "ev": {
                            "days": [],
                            "day_long_gain": {},
                            "event_count": 0,
                            "has_explicit": False,
                            "snippets": snippets,
                            "last_positive_ts": ev_ts,
                            "passive_score": 0.0,
                        },
                        "first_seen": ev_ts,
                        "last_seen": ev_ts,
                        "emb_i8": cand_blob,
                        "status": "candidate",
                        "sensitive": is_sens,
                    }

                it = existing[mkey]
                ev_obj = it["ev"]
                day_str = time.strftime("%Y-%m-%d", time.gmtime(ev_ts))
                days_list = list(ev_obj.get("days") or [])
                if day_str not in days_list:
                    days_list.append(day_str)
                ev_obj["days"] = days_list[-45:]
                ev_obj["event_count"] = int(ev_obj.get("event_count") or 0) + 1
                ev_obj["has_explicit"] = bool(ev_obj.get("has_explicit") or is_explicit)
                ev_obj["last_positive_ts"] = max(float(ev_obj.get("last_positive_ts") or 0.0), ev_ts)
                if cand.get("brain_entity_id"):
                    ev_obj["brain_entity_id"] = str(cand["brain_entity_id"])
                if snippets:
                    old_snips = list(ev_obj.get("snippets") or [])
                    for sn in snippets:
                        if sn not in old_snips:
                            old_snips.append(sn)
                    ev_obj["snippets"] = old_snips[-2:]

                # Decay factors relative to cur_now
                dt_secs = max(0.0, cur_now - ev_ts)
                decay_short = 0.5 ** (dt_secs / HALF_LIFE_SHORT_SECS)
                decay_long = 0.5 ** (dt_secs / HALF_LIFE_LONG_SECS)

                # Anti-binge (I6): cap long gain at 6.0 per UTC day per interest
                dlg = dict(ev_obj.get("day_long_gain") or {})
                used_today = float(dlg.get(day_str) or 0.0)
                allowed_long = min(raw_w, max(0.0, ANTI_BINGE_DAILY_LONG_CAP - used_today))
                if allowed_long > 0.0:
                    dlg[day_str] = round(used_today + allowed_long, 4)
                if len(dlg) > 30:
                    for old_d in sorted(dlg.keys())[:-30]:
                        dlg.pop(old_d, None)
                ev_obj["day_long_gain"] = dlg

                it["short"] += raw_w * decay_short
                it["long"] += allowed_long * decay_long
                if 0.0 <= dt_secs <= SESSION_WINDOW_SECS:
                    it["session"] += raw_w * (0.5 ** (dt_secs / 3600.0))

                it["first_seen"] = min(float(it["first_seen"]), ev_ts)
                it["last_seen"] = max(float(it["last_seen"]), ev_ts)
                it["sensitive"] = 1 if (it["sensitive"] or is_sens) else 0
                if lbl.lower() == it["label"].lower() and (
                    len(lbl) > len(it["label"]) or (it["label"].islower() and not lbl.islower())
                ):
                    it["label"] = lbl

                # Provenance rule: >= 2 user events on >= 2 distinct days, or 1 explicit track/follow/bookmark
                if ev_obj["has_explicit"] or (len(ev_obj["days"]) >= 2 and ev_obj["event_count"] >= 2):
                    it["status"] = "active"
                elif it["status"] not in ("active",):
                    it["status"] = "candidate"
                modified_keys.add(mkey)

            if rej_counter["rejected"]:
                prev_rej = int(self._get_meta(self.runtime.store.db, "upm_rejected_labels_count", "0") or 0)
                self._set_meta(self.runtime.store.db, "upm_rejected_labels_count", str(prev_rej + rej_counter["rejected"]))

            for mkey in modified_keys:
                it = existing[mkey]
                self.runtime.store.db.execute(
                    """
                    INSERT INTO upm_interests (key, label, kind, short, long, session, evidence_json, first_seen, last_seen, emb_i8, status, sensitive)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        label = excluded.label,
                        short = excluded.short,
                        long = excluded.long,
                        session = excluded.session,
                        evidence_json = excluded.evidence_json,
                        first_seen = excluded.first_seen,
                        last_seen = excluded.last_seen,
                        emb_i8 = COALESCE(excluded.emb_i8, upm_interests.emb_i8),
                        status = excluded.status,
                        sensitive = excluded.sensitive
                    """,
                    (
                        it["key"],
                        it["label"],
                        it["kind"],
                        round(float(it["short"]), 5),
                        round(float(it["long"]), 5),
                        round(float(it["session"]), 5),
                        json.dumps(it["ev"], ensure_ascii=False)[:2400],
                        float(it["first_seen"]),
                        float(it["last_seen"]),
                        it["emb_i8"],
                        it["status"],
                        int(it["sensitive"]),
                    ),
                )
            self.runtime.store.db.commit()
        return len(modified_keys)

    def add_agenda_place_interest(self, place: str, *, trip_end_ts: float, ts: float | None = None) -> bool:
        """Records a temporary place interest from upcoming/active agenda trips (decays post-trip)."""
        if not self._is_unlocked() or getattr(self.runtime, "pause_learning", False):
            return False
        clean_place = validate_interest_label(place)
        if not clean_place:
            return False
        cur_now = float(ts if ts is not None else time.time())
        if trip_end_ts and cur_now > float(trip_end_ts) + 3.0 * 86400.0:
            return False
        cnt = self._ingest_candidate_signals(
            [{"kind": "place", "label": clean_place, "weight": 3.0, "ts": cur_now, "explicit": True, "snippets": [f"Trip destination {clean_place}"]}],
            cur_now=cur_now,
        )
        return cnt > 0

    def _run_idle_local_llm_label_pass(self, candidates: list[str], *, now: float) -> list[str]:
        """Budgeted (<=20 labels/hr) idle local-LLM refinement; never uses cloud."""
        if not candidates or getattr(self.runtime, "gemma_model", None) is None:
            return []
        if (now - self._llm_hour_window_start) >= 3600.0:
            self._llm_hour_window_start = now
            self._llm_hour_count = 0
        rem = max(0, LLM_LABELS_PER_HOUR_BUDGET - self._llm_hour_count)
        if rem <= 0:
            return []
        clean_out: list[str] = []
        for raw in candidates[:rem]:
            self._llm_hour_count += 1
            lbl = validate_interest_label(raw)
            if lbl:
                clean_out.append(lbl)
        return clean_out

    def _update_implicit_domain_trust(self, conn: sqlite3.Connection, *, cur_now: float) -> None:
        """Adjusts personal trust within 30% cap, bounded to +/-1.0 per 7 days (I7)."""
        pid = str(self.runtime.passwords.active_profile_id or "default")
        rows = conn.execute(
            """
            SELECT domain,
                   SUM(CASE WHEN weight > 0 THEN 1 ELSE 0 END) AS pos_cnt,
                   SUM(CASE WHEN event_type IN ('feed_hide_source', 'mail_hide_sender') THEN 1 ELSE 0 END) AS neg_cnt
            FROM satz_behavior_events
            WHERE profile_id = ? AND ts >= ? AND LENGTH(domain) > 3 AND domain LIKE '%.%'
            GROUP BY domain
            """,
            (pid, cur_now - 7.0 * 86400.0),
        ).fetchall()
        if not rows:
            return
        try:
            ledger = json.loads(self._get_meta(conn, "upm_implicit_trust_ledger", "{}") or "{}")
            if not isinstance(ledger, dict):
                ledger = {}
        except Exception:
            ledger = {}

        week_key = time.strftime("%Y-W%W", time.gmtime(cur_now))
        for r in rows:
            dom = str(r["domain"] or "").strip().lower()
            pos = int(r["pos_cnt"] or 0)
            neg = int(r["neg_cnt"] or 0)
            delta = 0.0
            if pos >= 3 and neg == 0:
                delta = 0.25
            elif neg >= 2:
                delta = -0.5
            if delta == 0.0:
                continue
            entry = ledger.get(dom) if isinstance(ledger.get(dom), dict) else {}
            if entry.get("week") != week_key:
                entry = {"week": week_key, "week_delta": 0.0, "total_delta": float(entry.get("total_delta") or 0.0)}
            w_used = float(entry.get("week_delta") or 0.0)
            allowed = max(-WEEKLY_TRUST_DELTA_CAP - w_used, min(WEEKLY_TRUST_DELTA_CAP - w_used, delta))
            if abs(allowed) < 0.01:
                continue
            t_rec = self.runtime.store.trust(dom)
            base_score = float(t_rec["personal"]) if t_rec["personal"] is not None else float(t_rec["system"])
            new_score = max(0.0, min(10.0, round(base_score + allowed, 2)))
            self.runtime.store.set_personal(dom, new_score)
            entry["week_delta"] = round(w_used + allowed, 4)
            entry["total_delta"] = round(float(entry.get("total_delta") or 0.0) + allowed, 4)
            ledger[dom] = entry
        self._set_meta(conn, "upm_implicit_trust_ledger", json.dumps(ledger, ensure_ascii=False))

    def _rebuild_contexts_locked(self, conn: sqlite3.Connection, *, cur_now: float) -> None:
        pid = str(self.runtime.passwords.active_profile_id or "default")
        rows = conn.execute(
            """
            SELECT ts, subject_key, domain, weight
            FROM satz_behavior_events
            WHERE profile_id = ? AND ts >= ? AND weight > 0 AND provenance != 'passive'
            ORDER BY ts DESC LIMIT 800
            """,
            (pid, cur_now - 60.0 * 86400.0),
        ).fetchall()
        active_labels = {
            str(r["label"]).lower(): str(r["key"])
            for r in conn.execute("SELECT key, label FROM upm_interests WHERE status = 'active'").fetchall()
        }
        buckets: dict[tuple[str, str], dict[str, float]] = {}
        for r in rows:
            tb, db = _time_and_day_buckets(float(r["ts"] or cur_now))
            bmap = buckets.setdefault((tb, db), {})
            sk = str(r["subject_key"] or "").strip().lower()
            dm = str(r["domain"] or "").strip().lower()
            w = float(r["weight"] or 1.0)
            for term in (sk, dm):
                if term and term in active_labels:
                    ikey = active_labels[term]
                    bmap[ikey] = bmap.get(ikey, 0.0) + w
        conn.execute("DELETE FROM upm_contexts")
        for (tb, db), scores in buckets.items():
            if not scores:
                continue
            top_pairs = sorted(scores.items(), key=lambda x: -x[1])[:5]
            top_keys = [k for k, _ in top_pairs]
            tot_w = round(sum(v for _, v in top_pairs), 3)
            cid = f"{db}:{tb}"
            lbl = f"{tb} ({db})"
            conn.execute(
                """
                INSERT INTO upm_contexts (context_id, label, time_bucket, day_bucket, top_keys_json, weight, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (cid, lbl, tb, db, json.dumps(top_keys), tot_w, cur_now),
            )

    def _infer_format_preferences(self, conn: sqlite3.Connection) -> dict[str, str]:
        try:
            rows = conn.execute(
                "SELECT outcome_signal, retry_count FROM satz_harness_signals ORDER BY created_at DESC LIMIT 60"
            ).fetchall()
        except Exception:
            rows = []
        retries = sum(int(r["retry_count"] or 0) for r in rows) if rows else 0
        depth = "concise" if retries >= 6 else ("detailed" if len(rows) >= 12 and retries == 0 else "balanced")
        return {"answer_depth": depth}

    def rebuild(self, *, now: float | None = None, bootstrap: bool = True, allow_llm: bool = True) -> dict[str, Any]:
        """Incremental decay + event processing + lifecycle + contexts + snapshot."""
        if not self._is_unlocked():
            return {"ok": False, "locked": True}
        cur_now = float(now if now is not None else time.time())
        if getattr(self.runtime, "pause_learning", False):
            return self.get_snapshot(now=cur_now, allow_rebuild=False)

        if bootstrap:
            self.bootstrap_from_existing_sources(now=cur_now)

        pid = str(self.runtime.passwords.active_profile_id or "default")
        with self._lock, self.runtime.store_lock:
            ensure_skills_tables_on_conn(self.runtime.store.db)
            ensure_profile_model_tables(self.runtime.store.db)

            last_decay_ts = float(self._get_meta(self.runtime.store.db, "upm_last_decay_ts", "0") or 0.0)
            if last_decay_ts > 0.0 and cur_now > last_decay_ts:
                dt = cur_now - last_decay_ts
                d_s = 0.5 ** (dt / HALF_LIFE_SHORT_SECS)
                d_l = 0.5 ** (dt / HALF_LIFE_LONG_SECS)
                self.runtime.store.db.execute(
                    """
                    UPDATE upm_interests
                    SET short = ROUND(short * ?, 5),
                        long = ROUND(long * ?, 5),
                        session = CASE WHEN (? - last_seen) > ? THEN 0.0 ELSE ROUND(session * ?, 5) END
                    """,
                    (d_s, d_l, cur_now, SESSION_WINDOW_SECS, 0.5 ** (dt / 3600.0)),
                )
            self._set_meta(self.runtime.store.db, "upm_last_decay_ts", str(cur_now))

            last_ev_id = int(self._get_meta(self.runtime.store.db, "upm_last_event_id", "0") or 0)
            reset_ts = float(self._get_meta(self.runtime.store.db, "upm_reset_ts", "0") or 0.0)
            new_rows = self.runtime.store.db.execute(
                """
                SELECT * FROM satz_behavior_events
                WHERE profile_id = ? AND id > ? AND ts > ?
                ORDER BY id ASC
                LIMIT 2000
                """,
                (pid, last_ev_id, reset_ts),
            ).fetchall()
            rej_counter = {"rejected": 0}
            cands: list[dict[str, Any]] = []
            max_id = last_ev_id
            ui_lang = self._current_ui_lang()
            for r in new_rows:
                max_id = max(max_id, int(r["id"]))
                cands.extend(self._extract_candidates_from_row(r, rej_counter=rej_counter, ui_lang=ui_lang))

            if max_id > last_ev_id:
                self._set_meta(self.runtime.store.db, "upm_last_event_id", str(max_id))
            if rej_counter["rejected"]:
                prev_rej = int(self._get_meta(self.runtime.store.db, "upm_rejected_labels_count", "0") or 0)
                self._set_meta(self.runtime.store.db, "upm_rejected_labels_count", str(prev_rej + rej_counter["rejected"]))
            self.runtime.store.db.commit()

        if cands:
            self._ingest_candidate_signals(cands, cur_now=cur_now)

        with self._lock, self.runtime.store_lock:
            # Lifecycle: >30 days with no positive signal -> dormant
            dormant_cutoff = cur_now - DORMANT_AFTER_SECS
            for row in self.runtime.store.db.execute("SELECT key, evidence_json, status, last_seen FROM upm_interests").fetchall():
                if row["status"] == "active":
                    try:
                        ev_j = json.loads(str(row["evidence_json"] or "{}"))
                        last_pos = float(ev_j.get("last_positive_ts") or row["last_seen"] or cur_now)
                    except Exception:
                        last_pos = float(row["last_seen"] or cur_now)
                    if last_pos < dormant_cutoff:
                        self.runtime.store.db.execute("UPDATE upm_interests SET status = 'dormant' WHERE key = ?", (row["key"],))

            self._rebuild_contexts_locked(self.runtime.store.db, cur_now=cur_now)
            self._update_implicit_domain_trust(self.runtime.store.db, cur_now=cur_now)
            snap = self._build_snapshot_dict_locked(self.runtime.store.db, cur_now=cur_now)
            self.runtime.store.db.execute(
                "INSERT INTO upm_snapshot (built_at, json) VALUES (?, ?)",
                (cur_now, json.dumps(snap, ensure_ascii=False)),
            )
            rev_row = self.runtime.store.db.execute("SELECT last_insert_rowid()").fetchone()
            snap["revision"] = int(rev_row[0]) if rev_row else 1
            # Keep last 10 snapshot revisions
            self.runtime.store.db.execute(
                "DELETE FROM upm_snapshot WHERE revision NOT IN (SELECT revision FROM upm_snapshot ORDER BY revision DESC LIMIT ?)",
                (MAX_SNAPSHOT_REVISIONS,),
            )
            self.runtime.store.db.commit()
            self._ram_snapshot = snap
            return snap

    def _build_snapshot_dict_locked(self, conn: sqlite3.Connection, *, cur_now: float) -> dict[str, Any]:
        active_rows = conn.execute(
            "SELECT * FROM upm_interests WHERE status = 'active' ORDER BY long DESC, short DESC"
        ).fetchall()
        first_ts = min((float(r["first_seen"] or cur_now) for r in active_rows), default=cur_now)
        age_days = max(0.0, (cur_now - first_ts) / 86400.0)

        def _row_to_item(r: sqlite3.Row) -> dict[str, Any]:
            return {
                "key": str(r["key"]),
                "label": str(r["label"]),
                "kind": str(r["kind"]),
                "short": round(float(r["short"] or 0.0), 3),
                "long": round(float(r["long"] or 0.0), 3),
                "session": round(float(r["session"] or 0.0), 3),
                "sensitive": bool(int(r["sensitive"] or 0)),
                "last_seen": float(r["last_seen"] or 0.0),
            }

        top_long = [_row_to_item(r) for r in active_rows[:20]]
        top_short_rows = sorted(active_rows, key=lambda r: -float(r["short"] or 0.0))
        top_short = [_row_to_item(r) for r in top_short_rows[:8]]
        sess_rows = [r for r in active_rows if float(r["session"] or 0.0) > 0.05 and (cur_now - float(r["last_seen"] or 0.0)) <= SESSION_WINDOW_SECS]
        sess_rows.sort(key=lambda r: -float(r["session"] or 0.0))
        session_focus = [_row_to_item(r) for r in sess_rows[:5]]
        projects = [_row_to_item(r) for r in active_rows if str(r["kind"]) == "project"][:6]
        routine_sources = [_row_to_item(r) for r in active_rows if str(r["kind"]) == "source"][:8]
        languages = [_row_to_item(r) for r in active_rows if str(r["kind"]) == "language"][:4]
        people = [_row_to_item(r) for r in active_rows if str(r["kind"]) == "person"][:8]
        places = [_row_to_item(r) for r in active_rows if str(r["kind"]) == "place"][:5]

        ctx_rows = conn.execute("SELECT * FROM upm_contexts ORDER BY weight DESC LIMIT 6").fetchall()
        contexts = [
            {
                "context_id": str(c["context_id"]),
                "label": str(c["label"]),
                "time_bucket": str(c["time_bucket"]),
                "day_bucket": str(c["day_bucket"]),
                "top_keys": json.loads(str(c["top_keys_json"] or "[]")),
                "weight": float(c["weight"] or 0.0),
            }
            for c in ctx_rows
        ]
        rej_cnt = int(self._get_meta(conn, "upm_rejected_labels_count", "0") or 0)
        return {
            "ok": True,
            "revision": 0,
            "built_at": cur_now,
            "profile_age_days": round(age_days, 2),
            "top_long": top_long,
            "top_short": top_short,
            "session_focus": session_focus,
            "projects": projects,
            "routine_sources": routine_sources,
            "languages": languages,
            "people": people,
            "places": places,
            "contexts": contexts,
            "format_preferences": self._infer_format_preferences(conn),
            "rejected_labels_count": rej_cnt,
            "sensitive_count": sum(1 for r in active_rows if int(r["sensitive"] or 0) == 1),
        }

    def get_snapshot(self, *, now: float | None = None, allow_rebuild: bool = True) -> dict[str, Any]:
        if not self._is_unlocked():
            return {"ok": False, "locked": True, "top_long": [], "top_short": [], "session_focus": []}
        cur_now = float(now if now is not None else time.time())
        with self._lock:
            if self._ram_snapshot is not None and (cur_now - float(self._ram_snapshot.get("built_at") or 0.0)) < 600.0:
                return dict(self._ram_snapshot)
            with self.runtime.store_lock:
                ensure_profile_model_tables(self.runtime.store.db)
                row = self.runtime.store.db.execute(
                    "SELECT revision, json FROM upm_snapshot ORDER BY revision DESC LIMIT 1"
                ).fetchone()
                if row:
                    try:
                        snap = json.loads(str(row["json"] or "{}"))
                        snap["revision"] = int(row["revision"])
                        if not allow_rebuild or (cur_now - float(snap.get("built_at") or 0.0)) < 600.0:
                            self._ram_snapshot = snap
                            return dict(snap)
                    except Exception:
                        pass
        if allow_rebuild:
            return self.rebuild(now=cur_now)
        with self._lock, self.runtime.store_lock:
            ensure_profile_model_tables(self.runtime.store.db)
            return self._build_snapshot_dict_locked(self.runtime.store.db, cur_now=cur_now)

    def reset_learned_interests(self) -> dict[str, Any]:
        """Clears upm_* tables, RAM cache, and learned trust adjustments; keeps mail, notes & news intact (D4)."""
        if not self._is_unlocked():
            return {"ok": False, "error": "Profile is locked."}
        cur_now = time.time()
        with self._lock, self.runtime.store_lock:
            ensure_profile_model_tables(self.runtime.store.db)
            # Revert learned implicit domain trust adjustments cleanly
            try:
                ledger = json.loads(self._get_meta(self.runtime.store.db, "upm_implicit_trust_ledger", "{}") or "{}")
            except Exception:
                ledger = {}
            reverted_domains = 0
            if isinstance(ledger, dict):
                for dom, info in ledger.items():
                    if not isinstance(info, dict):
                        continue
                    td = float(info.get("total_delta") or 0.0)
                    if abs(td) >= 0.01:
                        cur_t = self.runtime.store.trust(dom)
                        if cur_t.get("personal") is not None:
                            restored = max(0.0, min(10.0, round(float(cur_t["personal"]) - td, 2)))
                            self.runtime.store.set_personal(dom, restored)
                            reverted_domains += 1
            self.runtime.store.db.execute("DELETE FROM upm_interests")
            self.runtime.store.db.execute("DELETE FROM upm_contexts")
            self.runtime.store.db.execute("DELETE FROM upm_snapshot")
            # Clear optional M5 ranker tables if present
            for tbl in ("upm_ranker_weights", "upm_feed_feedback"):
                if self.runtime.store.db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (tbl,)
                ).fetchone():
                    self.runtime.store.db.execute(f"DELETE FROM {tbl}")
            self._set_meta(self.runtime.store.db, "upm_implicit_trust_ledger", "{}")
            self._set_meta(self.runtime.store.db, "upm_rejected_labels_count", "0")
            self._set_meta(self.runtime.store.db, "upm_reset_ts", str(cur_now))
            max_id_row = self.runtime.store.db.execute("SELECT COALESCE(MAX(id), 0) FROM satz_behavior_events").fetchone()
            self._set_meta(self.runtime.store.db, "upm_last_event_id", str(int(max_id_row[0]) if max_id_row else 0))
            self._set_meta(self.runtime.store.db, "upm_bootstrap_done", "1")
            self.runtime.store.db.commit()
            self._ram_snapshot = None
        return {"ok": True, "reset_at": cur_now, "reverted_trust_domains": reverted_domains}
