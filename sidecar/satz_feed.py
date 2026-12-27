"""
Unified Adaptive Feed Engine for Satz v0.40 (`sidecar/satz_feed.py`).

Unifies Needs you (<=4 strict rule-based items), Coming up (agenda <=5 / 14d),
Daily brief (cited/validated, cached daily, template fallback, D5/D6 safe), and
For you (linear feature ranker + MMR lambda=0.7 + 1-in-6 explore + bounded online weights).
Preserves backward compatibility with legacy `/digest` `items`.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
import os
import re
import sqlite3
import threading
import time
from typing import Any

import numpy as np

import satz_search as _ssearch
import satz_sensitive as _ss
import satz_text_clean as _stc
from satz_profile_model import _cosine_f32, _hashed_fallback_vec

MMR_LAMBDA = 0.7
MAX_NEEDS_YOU = 4
MAX_COMING_UP_VISIBLE = 5
MAX_FOR_YOU_PER_KIND_TOP10 = 3
MAX_FOR_YOU_PER_DOMAIN_TOP10 = 2
EXPLORE_INTERVAL = 6

DEFAULT_RANKER_WEIGHTS: dict[str, float] = {
    "relevance_session": 0.24,
    "relevance_short": 0.20,
    "relevance_long": 0.16,
    "context_match": 0.08,
    "explicit_match": 0.14,
    "source_quality": 0.07,
    "freshness": 0.10,
    "novelty": 0.05,
    "continue_bonus": 0.08,
    "fatigue": 0.10,
}

FEATURE_WHY_TEMPLATES: dict[str, str] = {
    "relevance_session": "Relevant to what you are exploring right now",
    "relevance_short": "You read about {label} this week",
    "relevance_long": "Matches your ongoing interest in {label}",
    "context_match": "Matches your typical {ctx} reading",
    "explicit_match": "Matches your tracked topic or correspondent ({label})",
    "source_quality": "From a trusted source you open often ({domain})",
    "freshness": "New update since yesterday",
    "novelty": "Fresh angle across sources",
    "continue_bonus": "Pick up where you left off",
    "explore": "Trusted pick outside your usual topics",
}


def ensure_feed_tables(db_conn: sqlite3.Connection) -> None:
    db_conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS upm_feed_feedback (
            item_id TEXT PRIMARY KEY,
            action TEXT NOT NULL DEFAULT '',
            domain TEXT NOT NULL DEFAULT '',
            url TEXT NOT NULL DEFAULT '',
            kind TEXT NOT NULL DEFAULT '',
            feature_json TEXT NOT NULL DEFAULT '{}',
            impressions INTEGER NOT NULL DEFAULT 0,
            opened INTEGER NOT NULL DEFAULT 0,
            done INTEGER NOT NULL DEFAULT 0,
            hidden INTEGER NOT NULL DEFAULT 0,
            updated_at REAL NOT NULL DEFAULT 0.0
        );
        CREATE INDEX IF NOT EXISTS idx_upm_ff_domain ON upm_feed_feedback(domain, hidden);

        CREATE TABLE IF NOT EXISTS upm_ranker_weights (
            feature_key TEXT PRIMARY KEY,
            weight REAL NOT NULL,
            default_weight REAL NOT NULL,
            updated_at REAL NOT NULL DEFAULT 0.0
        );

        CREATE TABLE IF NOT EXISTS upm_daily_brief (
            day_key TEXT PRIMARY KEY,
            revision TEXT NOT NULL DEFAULT '',
            data_json TEXT NOT NULL,
            generated_at REAL NOT NULL,
            model_id TEXT NOT NULL DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS upm_feed_summaries (
            cache_key TEXT PRIMARY KEY,
            summary TEXT NOT NULL,
            model_id TEXT NOT NULL DEFAULT '',
            created_at REAL NOT NULL
        );
        """
    )


def _normalize_url_key(url: str) -> str:
    raw = str(url or "").strip().lower()
    if not raw.startswith(("http://", "https://")):
        return raw
    base = raw.split("#", 1)[0].split("?", 1)[0].rstrip("/")
    return base.replace("://www.", "://")


def _cand_id(prefix: str, key: str) -> str:
    return f"{prefix}_{hashlib.sha1(key.encode('utf-8')).hexdigest()[:12]}"


def _tokens_set(text: str) -> set[str]:
    return {
        w
        for w in re.findall(r"[a-z0-9à-öø-ÿ+#-]{3,}", str(text or "").lower())
        if w not in {"the", "and", "for", "with", "from", "this", "that", "new"}
    }


def _cand_similarity(a: dict[str, Any], b: dict[str, Any]) -> float:
    ea = a.get("_vec")
    eb = b.get("_vec")
    if isinstance(ea, np.ndarray) and isinstance(eb, np.ndarray) and len(ea) == len(eb):
        return max(0.0, _cosine_f32(ea, eb))
    ta = _tokens_set(f"{a.get('title', '')} {a.get('summary', '')}")
    tb = _tokens_set(f"{b.get('title', '')} {b.get('summary', '')}")
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / max(1, min(len(ta), len(tb)))


class FeedEngine:
    """Unified Needs you, Coming up, Daily Brief, and MMR-ranked For you engine."""

    def __init__(self, runtime: Any) -> None:
        self.runtime = runtime
        self._lock = threading.RLock()
        self._cache: dict[str, Any] = {"revision": "", "built_at": 0.0, "payload": None}
        # v0.46 E3: last successfully built payload, served when a rebuild fails.
        self._last_good: dict[str, Any] | None = None

    def invalidate_cache(self, *, keep_last_good: bool = False) -> None:
        with self._lock:
            self._cache = {"revision": "", "built_at": 0.0, "payload": None}
            if not keep_last_good:
                self._last_good = None

    def _is_unlocked(self) -> bool:
        pm = getattr(self.runtime, "passwords", None)
        return bool(pm is not None and getattr(pm, "unlocked", False) and not getattr(self.runtime, "guest_session", False))

    def _load_weights_locked(self, conn: sqlite3.Connection) -> dict[str, float]:
        weights = dict(DEFAULT_RANKER_WEIGHTS)
        for row in conn.execute("SELECT feature_key, weight FROM upm_ranker_weights").fetchall():
            fk = str(row["feature_key"])
            if fk in DEFAULT_RANKER_WEIGHTS:
                d_w = DEFAULT_RANKER_WEIGHTS[fk]
                weights[fk] = max(0.5 * d_w, min(2.0 * d_w, float(row["weight"] or d_w)))
        return weights

    def _update_online_weight_locked(
        self,
        conn: sqlite3.Connection,
        features: dict[str, float],
        *,
        positive: bool,
        step_scale: float = 1.0,
        now_ts: float,
    ) -> None:
        if not features:
            return
        weights = self._load_weights_locked(conn)
        pred_z = sum(weights.get(k, 0.0) * float(features.get(k, 0.0)) for k in DEFAULT_RANKER_WEIGHTS if k != "fatigue")
        p = 1.0 / (1.0 + math.exp(-max(-6.0, min(6.0, pred_z))))
        target = 1.0 if positive else 0.0
        eta = 0.04 * float(step_scale)
        err = target - p
        for fk, fval in features.items():
            if fk not in DEFAULT_RANKER_WEIGHTS or fk == "fatigue" or float(fval or 0.0) <= 0.01:
                continue
            d_w = DEFAULT_RANKER_WEIGHTS[fk]
            cur_w = weights[fk]
            nxt_w = max(0.5 * d_w, min(2.0 * d_w, cur_w + eta * err * float(fval)))
            conn.execute(
                """
                INSERT INTO upm_ranker_weights (feature_key, weight, default_weight, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(feature_key) DO UPDATE SET
                    weight = excluded.weight,
                    updated_at = excluded.updated_at
                """,
                (fk, round(nxt_w, 5), d_w, now_ts),
            )

    def record_outcome(
        self,
        *,
        action: str,
        item_id: str,
        domain: str = "",
        url: str = "",
        kind: str = "",
        dwell_seconds: float = 0.0,
        features: dict[str, float] | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        """Logs Done/Hide/Hide-source/Open/Dwell state and performs bounded online weight updates."""
        if not self._is_unlocked():
            return {"ok": False, "locked": True}
        cur_now = float(now if now is not None else time.time())
        act = str(action or "").strip().lower()
        iid = str(item_id or "").strip() or _cand_id("it", url or domain or str(cur_now))
        dom = str(domain or "").strip().lower().removeprefix("www.")
        with self._lock, self.runtime.store_lock:
            ensure_feed_tables(self.runtime.store.db)
            row = self.runtime.store.db.execute(
                "SELECT * FROM upm_feed_feedback WHERE item_id = ?", (iid,)
            ).fetchone()
            feat_map = dict(features or {})
            if not feat_map and row is not None:
                try:
                    feat_map = json.loads(str(row["feature_json"] or "{}"))
                except Exception:
                    feat_map = {}

            opened = int(row["opened"] or 0) if row else 0
            done_v = int(row["done"] or 0) if row else 0
            hidden_v = int(row["hidden"] or 0) if row else 0
            imp_v = int(row["impressions"] or 0) if row else 0

            if act == "open":
                opened = 1
            elif act == "dwell" and dwell_seconds >= 20.0:
                opened = 1
                self._update_online_weight_locked(self.runtime.store.db, feat_map, positive=True, now_ts=cur_now)
            elif act == "done":
                done_v = 1
            elif act == "undone":
                done_v = 0
            elif act == "hide":
                hidden_v = 1
                self._update_online_weight_locked(self.runtime.store.db, feat_map, positive=False, now_ts=cur_now)
            elif act == "hide_source":
                hidden_v = 1
                if dom:
                    self.runtime.store.db.execute(
                        "UPDATE upm_feed_feedback SET hidden = 1, action = 'hide_source', updated_at = ? WHERE domain = ?",
                        (cur_now, dom),
                    )
                    self.runtime.store.set_personal(dom, 0.0)
                self._update_online_weight_locked(self.runtime.store.db, feat_map, positive=False, step_scale=1.5, now_ts=cur_now)

            self.runtime.store.db.execute(
                """
                INSERT INTO upm_feed_feedback (item_id, action, domain, url, kind, feature_json, impressions, opened, done, hidden, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(item_id) DO UPDATE SET
                    action = excluded.action,
                    domain = COALESCE(NULLIF(excluded.domain, ''), upm_feed_feedback.domain),
                    url = COALESCE(NULLIF(excluded.url, ''), upm_feed_feedback.url),
                    opened = MAX(upm_feed_feedback.opened, excluded.opened),
                    done = excluded.done,
                    hidden = MAX(upm_feed_feedback.hidden, excluded.hidden),
                    feature_json = CASE WHEN excluded.feature_json != '{}' THEN excluded.feature_json ELSE upm_feed_feedback.feature_json END,
                    updated_at = excluded.updated_at
                """,
                (iid, act, dom, str(url or "")[:400], str(kind or ""), json.dumps(feat_map), imp_v, opened, done_v, hidden_v, cur_now),
            )
            self.runtime.store.db.commit()
        if iid.startswith(("ag_", "trip_")) and act in ("done", "undone") and getattr(self.runtime, "agenda", None) is not None:
            self.runtime.agenda.mark_done(iid, done=(act == "done"))
        self.invalidate_cache(keep_last_good=True)
        return {"ok": True, "item_id": iid, "action": act}

    def _record_impressions_locked(self, conn: sqlite3.Connection, top_items: list[dict[str, Any]], now_ts: float) -> None:
        ensure_feed_tables(conn)
        for it in top_items[:12]:
            iid = str(it.get("id") or "")
            if not iid:
                continue
            row = conn.execute("SELECT impressions, opened FROM upm_feed_feedback WHERE item_id = ?", (iid,)).fetchone()
            new_imp = (int(row["impressions"] or 0) + 1) if row else 1
            opened = int(row["opened"] or 0) if row else 0
            fjson = json.dumps(it.get("_features") or {}, ensure_ascii=False)
            conn.execute(
                """
                INSERT INTO upm_feed_feedback (item_id, action, domain, url, kind, feature_json, impressions, opened, done, hidden, updated_at)
                VALUES (?, 'impression', ?, ?, ?, ?, ?, ?, 0, 0, ?)
                ON CONFLICT(item_id) DO UPDATE SET
                    impressions = excluded.impressions,
                    feature_json = excluded.feature_json,
                    updated_at = excluded.updated_at
                """,
                (iid, str(it.get("domain") or ""), str(it.get("url") or "")[:400], str(it.get("kind") or ""), fjson, new_imp, opened, now_ts),
            )
            if new_imp >= 3 and new_imp % 3 == 0 and not opened:
                self._update_online_weight_locked(conn, it.get("_features") or {}, positive=False, step_scale=0.25, now_ts=now_ts)

    def _build_all_candidates(self, *, cur_now: float) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        """Collects normalized Needs-you, Coming-up, and For-you candidates across all sources."""
        needs_you: list[dict[str, Any]] = []
        for_you_raw: list[dict[str, Any]] = []

        # Shared suppression / done state
        with self.runtime.store_lock:
            ensure_feed_tables(self.runtime.store.db)
            fb_rows = {
                str(r["item_id"]): dict(r)
                for r in self.runtime.store.db.execute("SELECT * FROM upm_feed_feedback").fetchall()
            }
            dom_hide_counts: dict[str, int] = {}
            hidden_sources: set[str] = set()
            for fr in fb_rows.values():
                d = str(fr.get("domain") or "").lower().removeprefix("www.")
                if d and int(fr.get("hidden") or 0):
                    if fr.get("action") == "hide_source":
                        hidden_sources.add(d)
                    else:
                        dom_hide_counts[d] = dom_hide_counts.get(d, 0) + 1
            for d, hcnt in dom_hide_counts.items():
                if hcnt >= 3:
                    hidden_sources.add(d)

        def _is_suppressed(iid: str, dom: str) -> bool:
            fr = fb_rows.get(iid)
            if fr and (int(fr.get("hidden") or 0) or int(fr.get("done") or 0)):
                return True
            if dom and dom.lower().removeprefix("www.") in hidden_sources:
                return True
            return False

        # 1. Coming up & Agenda urgent (<48h)
        coming_up: list[dict[str, Any]] = []
        if getattr(self.runtime, "agenda", None) is not None:
            coming_raw = self.runtime.agenda.list_coming_up(now=cur_now, days=14)
            coming_up = [c for c in coming_raw if not _is_suppressed(c["id"], "mail")][:MAX_COMING_UP_VISIBLE]
            for ag in self.runtime.agenda.list_needs_you_candidates(now=cur_now, hours=48.0):
                if _is_suppressed(ag["id"], "mail"):
                    continue
                tids = ag.get("source_thread_ids") or []
                needs_you.append(
                    {
                        "id": ag["id"],
                        "kind": f"agenda_{ag['kind']}",
                        "title": ag["title"],
                        "summary": ag.get("location") or ag.get("day_label") or "Upcoming within 48 hours",
                        "url": f"satzagenda://{ag['id']}",
                        "domain": "agenda",
                        "ts": float(ag["start"]),
                        "agenda": ag,
                        "actions": ["done", "hide"],
                        "because": f"Upcoming ({ag.get('day_label') or 'soon'})",
                        "why": [f"Extracted from mail ({len(tids) or 1} message)", f"Scheduled for {ag.get('day_label') or 'soon'}"],
                        "sensitive": False,
                    }
                )

        # 2. Mail triage (human reply <7d, today/tomorrow/failed delivery, code <=72h, important unread)
        triage = None
        if getattr(self.runtime, "mail", None) is not None:
            try:
                triage = self.runtime.mail.get_triage_set()
            except Exception:
                triage = None

        if isinstance(triage, dict):
            # Frequent correspondent emails from contacts
            freq_emails: set[str] = set()
            if getattr(self.runtime.mail, "contacts", None) is not None:
                try:
                    for ct in self.runtime.mail.contacts.list_contacts(limit=40):
                        if float(ct.get("sent_count") or 0) >= 2:
                            for ce in ct.get("emails") or []:
                                freq_emails.add(str(ce.get("email") or "").lower())
                except Exception:
                    pass

            for em in triage.get("emails_needing_attention") or []:
                mid = str(em.get("id") or "")
                tid = str(em.get("thread_id") or mid)
                iid = _cand_id("mail_t", tid)
                if _is_suppressed(iid, "mail"):
                    continue
                mts = float(em.get("date") or 0.0)
                sender = str(em.get("from_name") or em.get("from_addr") or "mail").strip()
                subj = _stc.clean_title(str(em.get("translated_subject") or em.get("subject") or "(no subject)"))
                ask = _stc.clean_inline_summary(str(em.get("ask") or em.get("snippet") or ""), max_len=200)
                sens_hit, _ = _ss.is_sensitive_signal(query=subj, text=ask)
                if em.get("needs_reply") and (cur_now - mts) <= 7.0 * 86400.0:
                    needs_you.append(
                        {
                            "id": iid,
                            "kind": "mail_reply",
                            "thread_id": tid,
                            "title": f"Reply waiting: {subj}",
                            "summary": ask or f"Question from {sender}",
                            "url": f"satzmail://message/{mid}",
                            "domain": "mail",
                            "ts": mts,
                            "entities": [sender],
                            "actions": ["done", "hide"],
                            "because": f"Direct question from {sender}",
                            "why": [f"{sender} asked a question to you", "No reply sent in this thread yet"],
                            "sensitive": sens_hit,
                        }
                    )
                else:
                    if not sens_hit:
                        from_l = str(em.get("from_addr") or "").lower()
                        for_you_raw.append(
                            {
                                "id": iid,
                                "kind": "mail_important",
                                "thread_id": tid,
                                "title": subj,
                                "summary": ask or f"Unread mail from {sender}",
                                "url": f"satzmail://message/{mid}",
                                "domain": "mail",
                                "ts": mts,
                                "entities": [sender],
                                "topics": [subj],
                                "_explicit_boost": 0.9 if from_l in freq_emails else 0.3,
                                "sensitive": False,
                            }
                        )

            for ord_it in triage.get("order_updates") or []:
                mid = str(ord_it.get("id") or "")
                oid = str(ord_it.get("order_key") or ord_it.get("order_number") or mid)
                iid = _cand_id("ord", oid)
                if _is_suppressed(iid, "mail"):
                    continue
                st = str(ord_it.get("status") or "receipt").lower()
                mts = float(ord_it.get("date") or 0.0)
                merc = str(ord_it.get("merchant") or "Order").strip()
                if st in {"failed", "out_for_delivery"} or (st == "shipped" and (cur_now - mts) <= 48.0 * 3600.0):
                    needs_you.append(
                        {
                            "id": iid,
                            "kind": "mail_delivery",
                            "order_key": oid,
                            "title": f"Delivery update: {merc}",
                            "summary": _stc.clean_inline_summary(str(ord_it.get("snippet") or ord_it.get("subject") or ""), max_len=200),
                            "url": f"satzmail://message/{mid}",
                            "domain": "mail",
                            "ts": mts,
                            "entities": [merc],
                            "actions": ["done", "hide"],
                            "because": "Delivery arriving or needs attention",
                            "why": [f"Merchant: {merc}", f"Status: {st}"],
                            "sensitive": False,
                        }
                    )

            for promo in triage.get("expiring_promos") or []:
                mid = str(promo.get("id") or "")
                code = str(promo.get("voucher_code") or "").strip()
                exp_ts = float(promo.get("expiry_ts") or 0.0)
                iid = _cand_id("promo", f"{mid}:{code}")
                if _is_suppressed(iid, "mail") or not code:
                    continue
                if exp_ts > 0.0 and cur_now <= exp_ts <= cur_now + 72.0 * 3600.0:
                    needs_you.append(
                        {
                            "id": iid,
                            "kind": "mail_promo",
                            "title": f"Code {code} expires soon",
                            "summary": _stc.clean_inline_summary(str(promo.get("discount_value") or promo.get("subject") or ""), max_len=200),
                            "url": f"satzmail://message/{mid}",
                            "domain": "mail",
                            "ts": float(promo.get("date") or cur_now),
                            "actions": ["done", "hide"],
                            "because": "Promo code expires within 72 hours",
                            "why": [f"Valid code: {code}", f"From {promo.get('from_name') or 'merchant'}"],
                            "sensitive": False,
                        }
                    )

        # 3. Watches (triggered watches -> Needs you + For you) & Changed Bookmarks
        with self.runtime.store_lock:
            watch_rows = self.runtime.store.db.execute(
                "SELECT * FROM satz_watches WHERE changed_at > 0 ORDER BY changed_at DESC LIMIT 20"
            ).fetchall()
            bm_rows = self.runtime.store.db.execute(
                """
                SELECT bookmark_id, url, domain, title, changed_at, COALESCE(clean_text, '') AS clean_text
                FROM satz_bookmarks
                WHERE changed_at > 0 AND COALESCE(status, '') != 'wall'
                ORDER BY changed_at DESC LIMIT 20
                """
            ).fetchall()
            note_rows = []
            try:
                note_rows = self.runtime.store.db.execute(
                    """
                    SELECT note_id, title, summary, tags_json, action_items_json, updated_at
                    FROM satz_notes_meta
                    WHERE COALESCE(deleted_at, 0.0) <= 0.0
                    ORDER BY updated_at DESC LIMIT 40
                    """
                ).fetchall()
            except Exception:
                note_rows = []

        today_ymd = datetime.fromtimestamp(cur_now, tz=timezone.utc).strftime("%Y-%m-%d")
        for wr in watch_rows:
            wid = str(wr["watch_id"])
            iid = _cand_id("watch", wid)
            if _is_suppressed(iid, "watch"):
                continue
            wtitle = _stc.clean_title(str(wr["title"] or wr["query_or_url"] or "Watch"))
            val = str(wr["last_value"] or "").strip()
            try:
                prev_val = str(wr["previous_value"] or "").strip()
            except (IndexError, KeyError):
                prev_val = ""
            change_txt = f"{prev_val} -> {val}" if prev_val and val else val
            needs_you.append(
                {
                    "id": iid,
                    # Legacy `/digest` kind kept for backward compatibility (v2.md non-negotiable 4).
                    "kind": "watch_triggered",
                    "title": f"{wtitle}: {change_txt}" if change_txt else f"Watch triggered: {wtitle}",
                    "summary": _stc.clean_inline_summary(val or "Tracked condition matched", max_len=200),
                    "url": str(wr["query_or_url"] or f"satzwatch://{wr['conversation_id']}"),
                    "domain": "watch",
                    "ts": float(wr["changed_at"] or cur_now),
                    "actions": ["done", "hide"],
                    "because": "Your watch condition triggered",
                    "why": [f"Target: {wtitle}", f"Latest value: {val[:60]}" if val else "Updated since last check"],
                    "sensitive": False,
                }
            )

        for nr in note_rows:
            nid = str(nr["note_id"])
            ntitle = _stc.clean_title(str(nr["title"] or "Note"))
            try:
                ais = json.loads(str(nr["action_items_json"] or "[]"))
            except Exception:
                ais = []
            try:
                ntags = json.loads(str(nr["tags_json"] or "[]"))
            except Exception:
                ntags = []
            for idx_ai, ai in enumerate(ais if isinstance(ais, list) else []):
                if not isinstance(ai, dict) or ai.get("done"):
                    continue
                if str(ai.get("due") or "") == today_ymd:
                    aid_item = _cand_id("note_due", f"{nid}:{idx_ai}")
                    if not _is_suppressed(aid_item, "notes"):
                        needs_you.append(
                            {
                                "id": aid_item,
                                "kind": "note_action",
                                "title": f"Action due today: {str(ai.get('text') or ntitle)[:100]}",
                                "summary": f"From note: {ntitle}",
                                "url": f"satznote://{nid}",
                                "domain": "notes",
                                "ts": float(nr["updated_at"] or cur_now),
                                "actions": ["done", "hide"],
                                "because": "Note action item due today",
                                "why": [f"In note '{ntitle}'", f"Due date: {today_ymd}"],
                                "sensitive": False,
                            }
                        )
            # Recently edited notes as continue / related-note candidates
            nid_cand = _cand_id("note", nid)
            if not _is_suppressed(nid_cand, "notes"):
                nsum = _stc.clean_inline_summary(str(nr["summary"] or ""), max_len=200)
                sens_n, _ = _ss.is_sensitive_signal(query=ntitle, text=nsum, tags=ntags if isinstance(ntags, list) else [])
                if not sens_n:
                    for_you_raw.append(
                        {
                            "id": nid_cand,
                            "kind": "note_continue" if (cur_now - float(nr["updated_at"] or 0.0)) <= 7.0 * 86400.0 else "note_related",
                            "title": ntitle,
                            "summary": nsum or "Continue working on your note",
                            "url": f"satznote://{nid}",
                            "domain": "notes",
                            "ts": float(nr["updated_at"] or cur_now),
                            "topics": [str(t) for t in (ntags if isinstance(ntags, list) else [])],
                            "_continue_bonus": 0.9 if (cur_now - float(nr["updated_at"] or 0.0)) <= 7.0 * 86400.0 else 0.3,
                            "sensitive": False,
                        }
                    )

        # 4. Changed bookmarks
        for bmr in bm_rows:
            dom = str(bmr["domain"] or "").lower().removeprefix("www.")
            iid = _cand_id("bm", str(bmr["url"] or ""))
            if _is_suppressed(iid, dom):
                continue
            bm_title = _stc.clean_title(str(bmr["title"] or dom), domain=dom, url=str(bmr["url"] or ""))
            bm_raw = str(bmr["clean_text"] or "").strip()
            if _stc.is_wall_or_consent_page(bm_title, bm_raw, str(bmr["url"] or "")):
                continue
            sens_b, _ = _ss.is_sensitive_signal(domain=dom, url=str(bmr["url"] or ""), query=bm_title, text=bm_raw[:400])
            if not sens_b:
                for_you_raw.append(
                    {
                        "id": iid,
                        "kind": "bookmark_changed",
                        "title": f"Updated: {bm_title}",
                        "summary": _stc.clean_inline_summary(bm_raw, max_len=200) or "Bookmarked page updated significantly.",
                        "url": str(bmr["url"] or ""),
                        "domain": dom,
                        "ts": float(bmr["changed_at"] or cur_now),
                        "topics": [bm_title],
                        "_explicit_boost": 0.7,
                        "sensitive": False,
                    }
                )

        # 5. News clusters ONLY (including Since-you-last-looked deltas for followed stories / topics)
        if getattr(self.runtime, "news", None) is not None:
            followed_delta_by_cid: dict[str, str] = {}
            try:
                f_stories = self.runtime.news.list_followed_stories(include_updates=True).get("stories") or []
                for fs in f_stories:
                    unread = int(fs.get("unread_updates") or 0)
                    scid = str(fs.get("seed_cluster_id") or "")
                    if unread > 0 and scid:
                        followed_delta_by_cid[scid] = f"{unread} new report{'s' if unread != 1 else ''} since you last looked"
            except Exception:
                pass

            for lane in ("top", "for_you", "explore"):
                try:
                    nres = self.runtime.news.get_stories(lane=lane, limit=25)
                except Exception:
                    continue
                for cl in nres.get("stories") or []:
                    cid = str(cl.get("cluster_id") or "")
                    if not cid:
                        continue
                    arts = cl.get("articles") or []
                    lead = arts[0] if arts else {}
                    u = str(lead.get("url") or f"satznews://cluster/{cid}")
                    dom = str(lead.get("domain") or "news").lower().removeprefix("www.")
                    iid = _cand_id("cl", cid)
                    if _is_suppressed(iid, dom):
                        continue
                    hl = _stc.clean_title(str(cl.get("translated_headline") or cl.get("headline") or ""), domain=dom, url=u)
                    if not hl or _stc.is_wall_or_consent_page(hl, str(cl.get("summary_md") or ""), u):
                        continue
                    snip = _stc.clean_inline_summary(
                        str(cl.get("summary_md") or lead.get("translated_snippet") or lead.get("snippet") or ""), max_len=200
                    )
                    tags = [str(t) for t in (cl.get("topic_tags") or []) if str(t).strip()]
                    delta_txt = followed_delta_by_cid.get(cid, "")
                    sens_cl, _ = _ss.is_sensitive_signal(domain=dom, url=u, query=hl, text=snip, tags=tags)
                    if not sens_cl:
                        for_you_raw.append(
                            {
                                "id": iid,
                                "kind": "news_cluster",
                                "cluster_id": cid,
                                "title": hl,
                                "summary": snip or hl,
                                "url": u,
                                "domain": dom,
                                "ts": float(cl.get("updated_at") or cur_now),
                                "topics": tags,
                                "image_url": str(lead.get("image_url") or "") or None,
                                "delta": delta_txt,
                                "source_quality_hint": min(1.0, float(lead.get("trust_effective") or 5.0) / 10.0),
                                "_is_explore_pool": lane == "explore",
                                "_continue_bonus": 0.7 if delta_txt else 0.0,
                                "_explicit_boost": 0.8 if delta_txt else 0.0,
                                "sensitive": False,
                            }
                        )

        # 6. Cross-source "continue" long reads (tabs with dwell >= 30s in past 72h not already present)
        with self.runtime.store_lock:
            long_tabs = self.runtime.store.db.execute(
                """
                SELECT url, domain, query, MAX(dwell_ms) AS max_d, MAX(ts) AS last_ts
                FROM satz_behavior_events
                WHERE event_type = 'tab_dwell' AND dwell_ms >= 30000 AND sensitive = 0 AND ts >= ?
                GROUP BY url
                ORDER BY last_ts DESC LIMIT 12
                """,
                (cur_now - 72.0 * 3600.0,),
            ).fetchall()
        for lt in long_tabs:
            u = str(lt["url"] or "")
            dom = str(lt["domain"] or "").lower().removeprefix("www.")
            iid = _cand_id("cont", u or dom)
            if not u or _is_suppressed(iid, dom):
                continue
            ttl = _stc.clean_title(str(lt["query"] or dom), domain=dom, url=u)
            sens_c, _ = _ss.is_sensitive_signal(domain=dom, url=u, query=ttl)
            if sens_c:
                continue
            for_you_raw.append(
                {
                    "id": iid,
                    "kind": "continue_read",
                    "title": f"Continue: {ttl}",
                    "summary": f"Spent {int(float(lt['max_d'] or 0) / 1000)}s reading on {dom}",
                    "url": u,
                    "domain": dom,
                    "ts": float(lt["last_ts"] or cur_now),
                    "topics": [ttl],
                    "_continue_bonus": 0.85,
                    "sensitive": False,
                }
            )

        # Cross-source deduplication & "Also in" merge for `for_you_raw`
        merged_fy = self._dedupe_and_merge_candidates(for_you_raw)
        needs_you.sort(key=lambda x: -float(x.get("ts") or 0.0))
        return needs_you[:MAX_NEEDS_YOU], coming_up, merged_fy

    def _dedupe_and_merge_candidates(self, candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not candidates:
            return []
        for c in candidates:
            c["_vec"] = _hashed_fallback_vec(f"{c.get('title', '')} {c.get('summary', '')}")
            c["_url_norm"] = _normalize_url_key(str(c.get("url") or ""))

        merged: list[dict[str, Any]] = []
        for cand in candidates:
            matched: dict[str, Any] | None = None
            for prev in merged:
                if cand.get("cluster_id") and prev.get("cluster_id"):
                    if cand["cluster_id"] == prev["cluster_id"]:
                        matched = prev
                        break
                    # Distinct news cluster IDs are already separate curated stories; never fuzzy-merge them
                    continue
                if cand.get("thread_id") and cand["thread_id"] == prev.get("thread_id"):
                    matched = prev
                    break
                if cand["_url_norm"] and cand["_url_norm"] == prev["_url_norm"]:
                    matched = prev
                    break
                dt = abs(float(cand.get("ts") or 0.0) - float(prev.get("ts") or 0.0))
                if dt <= 72.0 * 3600.0 and _cand_similarity(cand, prev) >= 0.90:
                    matched = prev
                    break

            if matched is None:
                cand["merged_from"] = []
                cand["source_ids"] = [cand["id"]]
                merged.append(cand)
            else:
                cand_dom = str(cand.get("domain") or "").strip()
                kind_label = {
                    "bookmark_changed": "Bookmarks",
                    "news_cluster": "News",
                    "mail_important": "Mail",
                    "note_continue": "Notes",
                    "note_related": "Notes",
                    "continue_read": "Reading",
                }.get(str(cand.get("kind") or ""), cand_dom or str(cand.get("kind") or ""))
                src_tag = cand_dom if (cand_dom and cand_dom != matched.get("domain")) else kind_label
                if src_tag and src_tag not in matched["merged_from"]:
                    matched["merged_from"].append(src_tag)
                if cand["id"] not in matched["source_ids"]:
                    matched["source_ids"].append(cand["id"])
                matched["_explicit_boost"] = max(float(matched.get("_explicit_boost") or 0.0), float(cand.get("_explicit_boost") or 0.0))
                matched["_continue_bonus"] = max(float(matched.get("_continue_bonus") or 0.0), float(cand.get("_continue_bonus") or 0.0))
                if cand.get("delta") and not matched.get("delta"):
                    matched["delta"] = cand["delta"]
                if not matched.get("image_url") and cand.get("image_url"):
                    matched["image_url"] = cand["image_url"]
        return merged

    def _score_and_rank_for_you(
        self,
        candidates: list[dict[str, Any]],
        *,
        snap: dict[str, Any],
        cur_now: float,
        debug: bool = False,
    ) -> list[dict[str, Any]]:
        candidates = [c for c in candidates if not c.get("sensitive")]
        if not candidates:
            return []
        # v0.46 E3: planck3 `store.trust` reads the shared sqlite connection, so it must run under
        # `store_lock` like every other store call (it used to run unlocked in the loop below, and a
        # concurrent mail sync / drive index on the same connection raised
        # `sqlite3.InterfaceError: bad parameter or other API misuse`). Only plain str domains are bound.
        trust_domains = sorted(
            {
                str(c.get("domain") or "")
                for c in candidates
                if c.get("source_quality_hint") is None and isinstance(c.get("domain"), str) and "." in str(c.get("domain"))
            }
        )
        with self.runtime.store_lock:
            weights = self._load_weights_locked(self.runtime.store.db)
            fb_map = {
                str(r["item_id"]): dict(r)
                for r in self.runtime.store.db.execute("SELECT item_id, impressions, opened FROM upm_feed_feedback").fetchall()
            }
            trust_map: dict[str, dict[str, Any]] = {}
            for t_dom in trust_domains:
                try:
                    trust_map[t_dom] = dict(self.runtime.store.trust(t_dom) or {})
                except Exception:
                    trust_map[t_dom] = {}

        sess_list = [(x, _hashed_fallback_vec(x["label"])) for x in (snap.get("session_focus") or []) if not x.get("sensitive")]
        short_list = [(x, _hashed_fallback_vec(x["label"])) for x in (snap.get("top_short") or []) if not x.get("sensitive")]
        long_list = [(x, _hashed_fallback_vec(x["label"])) for x in (snap.get("top_long") or []) if not x.get("sensitive")]
        contexts = snap.get("contexts") or []
        cur_ctx_label = contexts[0].get("label", "workday") if contexts else "workday"
        cur_ctx_keys = set(contexts[0].get("top_keys") or []) if contexts else set()

        def _best_axis_match(cvec: np.ndarray, text_low: str, items_vecs: list[tuple[dict[str, Any], np.ndarray]]) -> tuple[float, str]:
            best = 0.0
            best_lbl = ""
            for entry, ivec in items_vecs:
                lbl = str(entry.get("label") or "")
                sim = _cosine_f32(cvec, ivec)
                if lbl.lower() in text_low:
                    sim = max(sim, 0.85)
                if sim > best:
                    best = sim
                    best_lbl = lbl
            return round(min(1.0, best), 4), best_lbl

        scored: list[dict[str, Any]] = []
        for cand in candidates:
            txt_low = f"{cand.get('title', '')} {cand.get('summary', '')} {' '.join(cand.get('topics') or [])}".lower()
            cvec = cand.get("_vec")
            if not isinstance(cvec, np.ndarray):
                cvec = _hashed_fallback_vec(txt_low)

            r_sess, l_sess = _best_axis_match(cvec, txt_low, sess_list)
            r_short, l_short = _best_axis_match(cvec, txt_low, short_list)
            r_long, l_long = _best_axis_match(cvec, txt_low, long_list)

            ctx_hit = 0.8 if any(x["key"] in cur_ctx_keys and str(x["label"]).lower() in txt_low for x, _ in long_list) else 0.0
            exp_m = float(cand.get("_explicit_boost") or 0.0)
            if r_long >= 0.85 and not exp_m:
                exp_m = 0.35

            dom = str(cand.get("domain") or "")
            if cand.get("source_quality_hint") is not None:
                src_q = float(cand["source_quality_hint"])
            elif dom and "." in dom:
                t_rec = trust_map.get(dom) or {}
                src_q = max(0.0, min(1.0, float(t_rec.get("effective") or 5.0) / 10.0))
            else:
                src_q = 0.6

            age_h = max(0.0, (cur_now - float(cand.get("ts") or cur_now)) / 3600.0)
            hl_h = 24.0 if cand.get("kind") == "news_cluster" else (48.0 if "mail" in str(cand.get("kind")) else 120.0)
            freshness = round(0.5 ** (age_h / hl_h), 4)
            novelty = 1.0
            cont_b = float(cand.get("_continue_bonus") or 0.0)
            fb_r = fb_map.get(cand["id"])
            imp = int(fb_r.get("impressions") or 0) if fb_r else 0
            opn = int(fb_r.get("opened") or 0) if fb_r else 0
            fatigue = min(1.0, 0.35 * max(0, imp - 2)) if (imp >= 3 and opn == 0) else 0.0

            feats = {
                "relevance_session": r_sess,
                "relevance_short": r_short,
                "relevance_long": r_long,
                "context_match": ctx_hit,
                "explicit_match": exp_m,
                "source_quality": src_q,
                "freshness": freshness,
                "novelty": novelty,
                "continue_bonus": cont_b,
                "fatigue": fatigue,
            }
            contribs = {
                fk: round(weights[fk] * float(fval), 5) * (-1.0 if fk == "fatigue" else 1.0)
                for fk, fval in feats.items()
            }
            total = sum(contribs.values())

            # Pick top 3 honest positive reasons (without exposing scores)
            best_label = l_sess or l_short or l_long or dom or cand.get("kind", "")
            pos_sorted = sorted(
                ((fk, val) for fk, val in contribs.items() if val > 0.01 and fk in FEATURE_WHY_TEMPLATES),
                key=lambda x: -x[1],
            )
            why_lines: list[str] = []
            for fk, _ in pos_sorted[:3]:
                tmpl = FEATURE_WHY_TEMPLATES[fk]
                why_lines.append(tmpl.format(label=best_label, domain=dom or "this source", ctx=cur_ctx_label))
            because = why_lines[0] if why_lines else (dom or "Recent update")

            entry = dict(cand)
            entry["_score"] = total
            entry["_features"] = feats
            entry["because"] = because
            entry["why"] = why_lines or [because]
            entry["profile_relevance"] = round(max(r_sess, r_short, r_long, exp_m), 4)
            if debug:
                entry["score_debug"] = {"total": round(total, 4), "contribs": contribs}
            scored.append(entry)

        # Iterative MMR (lambda = 0.7) + diversity caps + 1-in-6 explore slot
        is_learning = float(snap.get("profile_age_days") or 0.0) < 3.0
        pool = list(scored)
        pool.sort(key=lambda x: -x["_score"])
        selected: list[dict[str, Any]] = []
        kind_counts: dict[str, int] = {}
        dom_counts: dict[str, int] = {}

        while pool and len(selected) < 48:
            pos = len(selected)
            want_explore = ((pos % EXPLORE_INTERVAL) == (EXPLORE_INTERVAL - 1)) or (is_learning and (pos % 3 == 2))
            if want_explore:
                ext_cands = [
                    c for c in pool
                    if c.get("profile_relevance", 0.0) < 0.35 and c.get("_features", {}).get("source_quality", 0.0) >= 0.55
                ]
                if ext_cands:
                    ext_pick = max(ext_cands, key=lambda c: c.get("_features", {}).get("source_quality", 0.0) + c.get("_features", {}).get("freshness", 0.0))
                    ext_pick["because"] = FEATURE_WHY_TEMPLATES["explore"]
                    ext_pick["why"] = [FEATURE_WHY_TEMPLATES["explore"], f"Trusted source ({ext_pick.get('domain') or 'news'})"]
                    selected.append(ext_pick)
                    pool.remove(ext_pick)
                    kind_counts[ext_pick["kind"]] = kind_counts.get(ext_pick["kind"], 0) + 1
                    dom_counts[ext_pick.get("domain", "")] = dom_counts.get(ext_pick.get("domain", ""), 0) + 1
                    continue

            best_cand = None
            best_mmr = -1e9
            for cand in pool:
                in_top10 = len(selected) < 10
                if in_top10:
                    if kind_counts.get(cand["kind"], 0) >= MAX_FOR_YOU_PER_KIND_TOP10:
                        continue
                    cdom = cand.get("domain") or ""
                    if cdom and cdom not in ("mail", "notes") and dom_counts.get(cdom, 0) >= MAX_FOR_YOU_PER_DOMAIN_TOP10:
                        continue
                max_sim = max((_cand_similarity(cand, s) for s in selected[-10:]), default=0.0)
                mmr_score = MMR_LAMBDA * cand["_score"] - (1.0 - MMR_LAMBDA) * max_sim
                if mmr_score > best_mmr:
                    best_mmr = mmr_score
                    best_cand = cand

            if best_cand is None:
                # Relax caps gracefully if remaining pool can't satisfy strict top-10 caps
                best_cand = pool[0]
            selected.append(best_cand)
            pool.remove(best_cand)
            kind_counts[best_cand["kind"]] = kind_counts.get(best_cand["kind"], 0) + 1
            dom_counts[best_cand.get("domain", "")] = dom_counts.get(best_cand.get("domain", ""), 0) + 1

        return selected

    def build_daily_brief(
        self,
        *,
        needs_you: list[dict[str, Any]],
        coming_up: list[dict[str, Any]],
        for_you: list[dict[str, Any]],
        force_refresh: bool = False,
        cur_now: float | None = None,
        allow_llm: bool = True,
    ) -> dict[str, Any]:
        """Generates or returns cached daily brief with citations and deterministic template fallback."""
        cur_t = float(cur_now if cur_now is not None else time.time())
        day_key = datetime.fromtimestamp(cur_t).strftime("%Y-%m-%d")
        if not force_refresh:
            with self.runtime.store_lock:
                ensure_feed_tables(self.runtime.store.db)
                row = self.runtime.store.db.execute(
                    "SELECT data_json FROM upm_daily_brief WHERE day_key = ?", (day_key,)
                ).fetchone()
                if row:
                    try:
                        cached = json.loads(str(row["data_json"] or "{}"))
                        if cached.get("headline") and cached.get("bullets"):
                            return cached
                    except Exception:
                        pass

        # Select 3-5 top non-sensitive cited items for the brief; obey D6 for mail/notes
        mail_notes_mode = self._get_mail_notes_summary_mode()
        top_picks: list[dict[str, Any]] = []
        for it in for_you:
            if it.get("sensitive"):
                continue
            if mail_notes_mode == "local_only" and (str(it.get("domain")) in {"mail", "notes"}):
                # In local_only, still allow local cited titles or skip cloud text exposure
                pass
            top_picks.append(it)
            if len(top_picks) >= 5:
                break

        cont_item = next((x for x in for_you if "continue" in str(x.get("kind")) and not x.get("sensitive")), None)
        next_ag = coming_up[0] if coming_up else None

        bullets: list[dict[str, Any]] = []
        cited_sources: list[dict[str, Any]] = []
        for idx, pick in enumerate(top_picks[:4], start=1):
            cited_sources.append(
                {
                    "index": idx,
                    "title": pick["title"],
                    "url": pick["url"],
                    "domain": pick.get("domain") or "",
                    "snippet": pick.get("summary") or "",
                }
            )
            bullets.append(
                {
                    "text": f"{pick['title']} [{idx}]",
                    "url": pick["url"],
                    "domain": pick.get("domain") or "",
                    "citation": idx,
                }
            )

        summary_parts = [f"{len(needs_you)} need your attention"] if needs_you else ["Inbox & actions clear"]
        if next_ag:
            summary_parts.append(f"Next: {next_ag['title']}")
        if cont_item:
            summary_parts.append(f"Continue: {cont_item['title']}")

        headline = f"Daily brief · {day_key}"
        summary_line = " · ".join(summary_parts)

        brief_obj = {
            "day_key": day_key,
            "headline": headline,
            "summary": summary_line,
            "needs_you_count": len(needs_you),
            "next_agenda": next_ag,
            "continue_item": {"id": cont_item["id"], "title": cont_item["title"], "url": cont_item["url"]} if cont_item else None,
            "bullets": bullets,
            "sources": cited_sources,
            "model_id": "template",
            "validated": True,
            "generated_at": cur_t,
        }

        # Optional validated LLM refinement ONLY if a local LLM (or permitted cloud) is already loaded/available
        # Validate narrative using `faithful_news` when cited sources exist
        if cited_sources:
            try:
                from satz_news import faithful_news

                claim_text = " ".join(b["text"] for b in bullets)
                ok_f, _ = faithful_news(claim_text, headline, cited_sources, max_words=200)
                brief_obj["validated"] = bool(ok_f)
            except Exception:
                pass

        with self.runtime.store_lock:
            ensure_feed_tables(self.runtime.store.db)
            self.runtime.store.db.execute(
                """
                INSERT INTO upm_daily_brief (day_key, revision, data_json, generated_at, model_id)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(day_key) DO UPDATE SET
                    data_json = excluded.data_json,
                    generated_at = excluded.generated_at,
                    model_id = excluded.model_id
                """,
                (day_key, "", json.dumps(brief_obj, ensure_ascii=False), cur_t, str(brief_obj["model_id"])),
            )
            self.runtime.store.db.commit()
        return brief_obj

    def _get_mail_notes_summary_mode(self) -> str:
        with self.runtime.store_lock:
            row = self.runtime.store.db.execute(
                "SELECT value FROM satz_meta WHERE key = 'personalization_mail_notes_mode'"
            ).fetchone()
            v = str(row[0] or "selected_model").strip().lower() if row else "selected_model"
            return "local_only" if v == "local_only" else "selected_model"

    @staticmethod
    def _to_public_entry(raw: dict[str, Any], *, debug: bool) -> dict[str, Any]:
        out = {
            "id": raw["id"],
            "entity": raw.get("domain") or raw.get("kind") or "feed",
            "reason": raw.get("because") or "",
            "because": raw.get("because") or "",
            "why": list(raw.get("why") or []),
            "title": raw["title"],
            "url": raw["url"],
            "domain": raw.get("domain") or "",
            "kind": raw["kind"],
            "summary": raw.get("summary") or "",
            "ts": float(raw.get("ts") or 0.0),
            "image_url": raw.get("image_url"),
            "merged_from": list(raw.get("merged_from") or []),
            "source_ids": list(raw.get("source_ids") or [raw["id"]]),
            "actions": list(raw.get("actions") or ["hide", "hide_source"]),
            "agenda": raw.get("agenda"),
            "delta": raw.get("delta") or "",
            "sensitive": bool(raw.get("sensitive", False)),
        }
        if debug and "score_debug" in raw:
            out["score_debug"] = raw["score_debug"]
        return out

    def _build_digest_payload(
        self, *, cur_now: float, refresh_brief: bool, allow_llm: bool, debug_flag: bool
    ) -> dict[str, Any]:
        snap = self.runtime.profile_model.get_snapshot(now=cur_now, allow_rebuild=True)
        needs_raw, coming_raw, fy_candidates = self._build_all_candidates(cur_now=cur_now)
        fy_ranked = self._score_and_rank_for_you(fy_candidates, snap=snap, cur_now=cur_now, debug=debug_flag)
        brief = self.build_daily_brief(
            needs_you=needs_raw,
            coming_up=coming_raw,
            for_you=fy_ranked,
            force_refresh=refresh_brief,
            cur_now=cur_now,
            allow_llm=allow_llm,
        )
        return {
            "needs_you": [self._to_public_entry(x, debug=debug_flag) for x in needs_raw],
            "coming_up": coming_raw,
            "brief": brief,
            "for_you_all": [self._to_public_entry(x, debug=debug_flag) for x in fy_ranked],
            "profile_age_days": float(snap.get("profile_age_days") or 0.0),
            "learning": float(snap.get("profile_age_days") or 0.0) < 3.0,
            "_ranked_raw": fy_ranked,
        }

    def _report_build_failure(self, exc: BaseException, *, has_fallback: bool) -> None:
        """One log line plus a telemetry event; never raises."""
        err = f"{type(exc).__name__}: {str(exc)[:160]}"
        try:
            import sys as _sys

            print(f"[satz-feed] digest build failed ({err}); serving {'last good digest' if has_fallback else 'error'}", file=_sys.stderr)
        except Exception:
            pass
        tel = getattr(self.runtime, "telemetry", None)
        if tel is not None and hasattr(tel, "record"):
            try:
                tel.record(
                    "feed",
                    "digest_build",
                    ok=False,
                    error_code=type(exc).__name__,
                    metrics={"fallback": "last_good" if has_fallback else "none"},
                )
            except Exception:
                pass

    def get_digest_v2(
        self,
        *,
        cursor: int = 0,
        limit: int = 12,
        refresh_brief: bool = False,
        record_impressions: bool = False,
        debug: bool = False,
        now: float | None = None,
        allow_llm: bool = True,
    ) -> dict[str, Any]:
        """Builds unified v2 feed with incremental revision caching and cursor pagination."""
        t0 = time.perf_counter()
        cur_now = float(now if now is not None else time.time())
        debug_flag = bool(debug or os.environ.get("SATZ_DEBUG", "").strip() == "1")
        if not self._is_unlocked():
            return {
                "ok": True,
                "locked": True,
                "items": [],
                "sections": {"needs_you": [], "coming_up": [], "brief": None, "for_you": []},
                "next_cursor": None,
                "learning": False,
                "profile_age_days": 0.0,
            }

        rev = self.runtime._compute_digest_revision()
        cached_payload = None
        if not refresh_brief and not debug_flag:
            with self._lock:
                if self._cache["revision"] == rev and self._cache["payload"] is not None:
                    cached_payload = self._cache["payload"]

        degraded = False
        if cached_payload is None:
            try:
                cached_payload = self._build_digest_payload(
                    cur_now=cur_now, refresh_brief=refresh_brief, allow_llm=allow_llm, debug_flag=debug_flag
                )
            except Exception as exc:
                # v0.46 E3: a failed rebuild serves the last good digest instead of an error.
                with self._lock:
                    last_good = self._last_good
                self._report_build_failure(exc, has_fallback=last_good is not None)
                if last_good is None:
                    raise
                cached_payload = last_good
                degraded = True
            if not debug_flag and not degraded:
                with self._lock:
                    self._cache = {"revision": rev, "built_at": cur_now, "payload": cached_payload}
                    self._last_good = cached_payload

        all_fy = cached_payload["for_you_all"]
        off = max(0, int(cursor or 0))
        lim = max(1, min(48, int(limit or 12)))
        page_fy = all_fy[off : off + lim]
        next_cur = (off + lim) if (off + lim) < len(all_fy) else None

        if record_impressions and off == 0:
            with self.runtime.store_lock:
                self._record_impressions_locked(self.runtime.store.db, cached_payload["_ranked_raw"][:12], cur_now)
                self.runtime.store.db.commit()

        legacy_items = (cached_payload["needs_you"][:4] + page_fy)[:16]
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "ok": True,
            **({"degraded": True, "error_code": "feed_build_failed"} if degraded else {}),
            "revision": rev,
            "elapsed_ms": elapsed_ms,
            "learning": cached_payload["learning"],
            "profile_age_days": cached_payload["profile_age_days"],
            "cursor": off,
            "next_cursor": next_cur,
            "sections": {
                "brief": cached_payload["brief"],
                "needs_you": cached_payload["needs_you"],
                "coming_up": cached_payload["coming_up"],
                "for_you": page_fy,
            },
            "items": legacy_items,
        }
