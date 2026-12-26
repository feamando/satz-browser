"""v0.42 onboarding state, interests and counts-only telemetry (plan v1.md §2.6, §2.7, D3, D8).

- Per-profile record in `satz_meta` key ``onboarding``; read and written only for the unlocked, non-guest profile.
- Profiles created through ``/profile/create`` get a version-2 record at once; a profile without a record
  (created before v0.42, or imported from an older bundle) is migrated to version 1 on its first POST.
- ``.satzprofile`` merge: union of completed and skipped, maximum version (`merge_onboarding_records`).
- No chat tool writes this state (registry test in `test_onboarding_state.py`).
- Telemetry carries only allowlisted ids and buckets: never names, paths, browser profile names or topic text.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

ONBOARDING_SCHEMA_VERSION = 2
ONBOARDING_META_KEY = "onboarding"

#: Must equal the step table ids in `dev/docs/ONBOARDING.md` §2 (asserted by `test_onboarding_state`).
ONBOARDING_STEP_IDS: tuple[str, ...] = (
    "ob.gate",
    "ob.welcome",
    "ob.profile.create",
    "ob.profile.import",
    "ob.demo",
    "ob.models",
    "ob.tour",
    "ob.replay",
    "ob.language",
    "ob.unlock",
    "ob.privacy",
    "ob.import",
    "ob.interests",
    "ob.checklist",
    "ob.whatsnew",
)
#: Steps a "Set up again" reset keeps (the profile itself exists).
_RESET_KEEPS = ("ob.profile.create", "ob.profile.import")
#: `ob.checklist` item ids (v1.md §2.2), shared with the frontend.
CHECKLIST_ITEM_IDS: tuple[str, ...] = (
    "finish_setup",
    "mail",
    "notes",
    "voice",
    "command_bar",
    "notifications",
    "history",
    "tour",
)
CHECKLIST_STATES = ("done", "dismissed")
TOUR_STATES = ("offered", "done", "dismissed")
#: `ob.tour` stop ids (v1.md §2.2), for telemetry.
TOUR_STOP_IDS: tuple[str, ...] = ("feed", "mail", "news", "notes", "saved", "command_bar", "settings")
IMPORT_KINDS: tuple[str, ...] = ("passwords", "bookmarks", "history", "profile")
TELEMETRY_EVENTS: tuple[str, ...] = (
    "step_shown",
    "step_completed",
    "step_skipped",
    "step_back",
    "import_started",
    "import_completed",
    "checklist_item",
    "tour_stop_shown",
    "interests_saved",
)
#: Time-on-step buckets (upper bound in ms, label).
TIME_BUCKETS: tuple[tuple[float, str], ...] = (
    (5_000.0, "lt_5s"),
    (15_000.0, "5_15s"),
    (30_000.0, "15_30s"),
    (60_000.0, "30_60s"),
    (180_000.0, "1_3m"),
)
TIME_BUCKET_MAX = "gt_3m"

TOPICS_PATH = Path(__file__).resolve().parent / "data" / "onboarding_topics.json"
MAX_CUSTOM_TOPICS = 10
MAX_TOPIC_LABEL = 60

GET_ROUTES = frozenset({"/profile/onboarding", "/onboarding/topics", "/bookmarks/import/sources", "/passwords/import/guide"})
POST_ROUTES = frozenset({"/profile/onboarding", "/onboarding/interests", "/onboarding/event", "/bookmarks/import/parse"})

# Personalization and history defaults (`satz_profile_context.py`, `satz_history.py`): a stored value that differs
# from the default means the user already chose in Settings, so migration counts `ob.privacy` as completed.
_PRIVACY_NON_DEFAULT: tuple[tuple[str, str], ...] = (
    ("pause_learning", "1"),
    ("personalization_share_cloud", "0"),
    ("personalization_search_rewrite", "0"),
    ("personalization_mail_notes_mode", "local_only"),
)
#: v0.41 history fields shown in `ob.privacy` (compared with `satz_history.SETTINGS_DEFAULTS`).
_HISTORY_PRIVACY_FIELDS: tuple[str, ...] = ("enabled", "retention_days", "remote_suggest")


# ---------------------------------------------------------------------------
# Gating
# ---------------------------------------------------------------------------


def profile_gate(runtime: Any) -> str:
    """Returns "" when the active profile may be read and written, else "locked" or "guest"."""
    pw = getattr(runtime, "passwords", None)
    if pw is None or not getattr(pw, "unlocked", False) or not getattr(pw, "active_profile_id", None):
        return "locked"
    if getattr(runtime, "guest_session", False):
        return "guest"
    if getattr(runtime, "_current_store_key", None) not in (None, "__INIT__", pw.active_profile_id):
        return "locked"
    return ""


# ---------------------------------------------------------------------------
# Record shape
# ---------------------------------------------------------------------------


def empty_record(version: int = ONBOARDING_SCHEMA_VERSION) -> dict[str, Any]:
    return {"version": int(version), "completed": [], "skipped": [], "checklist": {}, "tour": "offered", "completed_at": 0}


def _ordered(ids: set[str]) -> list[str]:
    return [s for s in ONBOARDING_STEP_IDS if s in ids]


def normalize_record(raw: Any) -> dict[str, Any]:
    """Drops unknown ids and values; never raises."""
    rec = empty_record()
    if not isinstance(raw, dict):
        return rec
    try:
        rec["version"] = max(1, min(ONBOARDING_SCHEMA_VERSION, int(raw.get("version") or 1)))
    except (TypeError, ValueError):
        rec["version"] = 1
    comp = {str(s) for s in (raw.get("completed") or []) if str(s) in ONBOARDING_STEP_IDS}
    skip = {str(s) for s in (raw.get("skipped") or []) if str(s) in ONBOARDING_STEP_IDS} - comp
    rec["completed"] = _ordered(comp)
    rec["skipped"] = _ordered(skip)
    cl = raw.get("checklist") if isinstance(raw.get("checklist"), dict) else {}
    rec["checklist"] = {k: str(v) for k, v in cl.items() if k in CHECKLIST_ITEM_IDS and str(v) in CHECKLIST_STATES}
    tour = str(raw.get("tour") or "offered")
    rec["tour"] = tour if tour in TOUR_STATES else "offered"
    try:
        rec["completed_at"] = max(0.0, float(raw.get("completed_at") or 0))
    except (TypeError, ValueError):
        rec["completed_at"] = 0
    return rec


def _validate_ids(values: Any, field: str) -> list[str]:
    if values is None:
        return []
    if not isinstance(values, (list, tuple)):
        raise ValueError(f"{field} must be a list of step ids")
    out: list[str] = []
    for v in values:
        s = str(v)
        if s not in ONBOARDING_STEP_IDS:
            raise ValueError(f"unknown step id in {field}")
        out.append(s)
    return out


_CHECKLIST_RANK = {"dismissed": 1, "done": 2}
_TOUR_RANK = {"offered": 0, "dismissed": 1, "done": 2}


def merge_onboarding_records(local: Any, incoming: Any) -> dict[str, Any]:
    """Bundle merge: union of completed and skipped, max version, strongest checklist/tour state."""
    a, b = normalize_record(local), normalize_record(incoming)
    comp = set(a["completed"]) | set(b["completed"])
    skip = (set(a["skipped"]) | set(b["skipped"])) - comp
    cl: dict[str, str] = dict(a["checklist"])
    for k, v in b["checklist"].items():
        if _CHECKLIST_RANK.get(v, 0) > _CHECKLIST_RANK.get(cl.get(k, ""), 0):
            cl[k] = v
    tour = a["tour"] if _TOUR_RANK[a["tour"]] >= _TOUR_RANK[b["tour"]] else b["tour"]
    stamps = [float(x) for x in (a["completed_at"], b["completed_at"]) if float(x or 0) > 0]
    return {
        "version": max(a["version"], b["version"]),
        "completed": _ordered(comp),
        "skipped": _ordered(skip),
        "checklist": cl,
        "tour": tour,
        "completed_at": min(stamps) if stamps else 0,
    }


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------


def _meta_get(runtime: Any, key: str) -> str | None:
    with runtime.store_lock:
        row = runtime.store.db.execute("SELECT value FROM satz_meta WHERE key = ?", (key,)).fetchone()
    if not row:
        return None
    return str(row["value"] if hasattr(row, "keys") else row[0])


def read_record(runtime: Any) -> dict[str, Any] | None:
    raw = _meta_get(runtime, ONBOARDING_META_KEY)
    if raw is None:
        return None
    try:
        return normalize_record(json.loads(raw))
    except Exception:
        return None


def write_record(runtime: Any, rec: dict[str, Any]) -> dict[str, Any]:
    clean = normalize_record(rec)
    with runtime.store_lock:
        runtime.store.db.execute(
            "INSERT INTO satz_meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (ONBOARDING_META_KEY, json.dumps(clean, ensure_ascii=False, sort_keys=True)),
        )
        runtime.store.db.commit()
    return clean


def init_new_profile_record(runtime: Any) -> dict[str, Any] | None:
    """Called after `/profile/create`: a new profile starts at the current schema version."""
    if profile_gate(runtime):
        return None
    existing = read_record(runtime)
    if existing is not None:
        return existing
    rec = empty_record()
    rec["completed"] = ["ob.profile.create"]
    return write_record(runtime, rec)


def migrate_existing_profile(runtime: Any, legacy_tour_done: bool = False) -> dict[str, Any]:
    """v1.md §2.6: version 1; steps whose settings already differ from the defaults count as completed."""
    rec = empty_record(version=1)
    done: set[str] = {"ob.profile.create"}
    with runtime.store_lock:
        db = runtime.store.db
        meta = {
            str(r["key"]): str(r["value"])
            for r in db.execute(
                "SELECT key, value FROM satz_meta WHERE key = 'model_role_chat' OR key LIKE 'cloud_models_%' "
                "OR key LIKE 'personalization_%' OR key = 'pause_learning' OR key LIKE 'history.%' OR key LIKE 'search.%'"
            ).fetchall()
        }
        try:
            follows = int(db.execute("SELECT COUNT(*) FROM satz_news_topics WHERE suppressed = 0").fetchone()[0])
        except Exception:
            follows = 0
    if meta.get("model_role_chat", "").strip():
        done.add("ob.models")
    else:
        for k, v in meta.items():
            if k.startswith("cloud_models_"):
                try:
                    if json.loads(v):
                        done.add("ob.models")
                        break
                except Exception:
                    pass
    for k, non_default in _PRIVACY_NON_DEFAULT:
        if meta.get(k, "").strip().lower() == non_default:
            done.add("ob.privacy")
    try:
        from satz_history import SETTINGS_DEFAULTS, SETTINGS_META_KEYS, SatzHistory

        coerce = SatzHistory._coerce_setting
        for field in _HISTORY_PRIVACY_FIELDS:
            raw = meta.get(SETTINGS_META_KEYS[field])
            if raw is not None and coerce(field, raw, SETTINGS_DEFAULTS[field]) != SETTINGS_DEFAULTS[field]:
                done.add("ob.privacy")
    except Exception:
        pass
    if follows > 0:
        done.add("ob.interests")
    rec["completed"] = _ordered(done)
    rec["tour"] = "done" if legacy_tour_done else "offered"
    return rec


def get_state(runtime: Any) -> tuple[dict[str, Any], int]:
    gate = profile_gate(runtime)
    if gate:
        return {"ok": True, "available": False, "reason": gate, "onboarding": None}, 200
    rec = read_record(runtime)
    exists = rec is not None
    if rec is None:
        rec = migrate_existing_profile(runtime, legacy_tour_done=False)
    return {
        "ok": True,
        "available": True,
        "exists": exists,
        "schema_version": ONBOARDING_SCHEMA_VERSION,
        "onboarding": rec,
        "step_ids": list(ONBOARDING_STEP_IDS),
        "checklist_ids": list(CHECKLIST_ITEM_IDS),
    }, 200


def apply_patch(rec: dict[str, Any], data: dict[str, Any], *, now: float | None = None) -> dict[str, Any]:
    """Validates and applies a POST body. Raises ValueError on unknown ids or values."""
    out = normalize_record(rec)
    if data.get("reset"):
        out["completed"] = [s for s in out["completed"] if s in _RESET_KEEPS]
        out["skipped"] = []
        out["checklist"] = {}
        out["tour"] = "offered"
        out["completed_at"] = 0
    comp = set(out["completed"])
    skip = set(out["skipped"])
    for s in _validate_ids(data.get("completed"), "completed"):
        comp.add(s)
        skip.discard(s)
    for s in _validate_ids(data.get("skipped"), "skipped"):
        if s not in comp:
            skip.add(s)
    out["completed"], out["skipped"] = _ordered(comp), _ordered(skip)
    if "checklist" in data:
        cl = data.get("checklist")
        if not isinstance(cl, dict):
            raise ValueError("checklist must be an object")
        for k, v in cl.items():
            if k not in CHECKLIST_ITEM_IDS:
                raise ValueError("unknown checklist item")
            if v is None:
                out["checklist"].pop(k, None)
                continue
            if str(v) not in CHECKLIST_STATES:
                raise ValueError("checklist state must be done or dismissed")
            out["checklist"][k] = str(v)
    if "tour" in data and data.get("tour") is not None:
        t = str(data.get("tour"))
        if t not in TOUR_STATES:
            raise ValueError("tour must be offered, done or dismissed")
        out["tour"] = t
    if "version" in data and data.get("version") is not None:
        try:
            v = int(data.get("version"))
        except (TypeError, ValueError):
            raise ValueError("version must be an integer") from None
        if v < 1 or v > ONBOARDING_SCHEMA_VERSION:
            raise ValueError("unsupported onboarding version")
        out["version"] = max(out["version"], v)
    if data.get("finished") and not out["completed_at"]:
        out["completed_at"] = round(float(now if now is not None else time.time()), 3)
    return out


def post_state(runtime: Any, data: dict[str, Any]) -> tuple[dict[str, Any], int]:
    gate = profile_gate(runtime)
    if gate:
        return {"ok": False, "available": False, "reason": gate, "error": f"onboarding state unavailable ({gate})"}, 403
    rec = read_record(runtime)
    migrated = rec is None
    if rec is None:
        rec = migrate_existing_profile(runtime, legacy_tour_done=bool(data.get("legacy_tour_done")))
    try:
        new_rec = apply_patch(rec, data)
    except ValueError as ve:
        return {"ok": False, "error": str(ve)}, 400
    saved = write_record(runtime, new_rec)
    return {"ok": True, "available": True, "migrated": migrated, "onboarding": saved}, 200


# ---------------------------------------------------------------------------
# Interests (ob.interests, D3 / D11)
# ---------------------------------------------------------------------------


def load_topics() -> list[dict[str, str]]:
    try:
        data = json.loads(TOPICS_PATH.read_text(encoding="utf-8"))
        return [dict(t) for t in (data.get("topics") or []) if isinstance(t, dict) and t.get("id")]
    except Exception:
        return []


_WS_RE = re.compile(r"\s+")


def _clean_label(raw: Any) -> str:
    s = _WS_RE.sub(" ", str(raw or "")).strip()
    s = "".join(ch for ch in s if ch.isprintable())
    return s[:MAX_TOPIC_LABEL].strip()


def save_interests(runtime: Any, data: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """`POST /onboarding/interests` -> news topic follows through `news.manage_topic` (a user-action source).

    Body: ``{topic_ids: [id], labels?: {id: localized label}, custom?: [text]}``. No web watch is created and no
    refresh runs (no network during onboarding); feeds matching the topic are enabled for the next regular sync.
    """
    gate = profile_gate(runtime)
    if gate:
        return {"ok": False, "reason": gate, "error": f"interests unavailable ({gate})"}, 403
    news = getattr(runtime, "news", None)
    if news is None:
        return {"ok": False, "error": "news unavailable"}, 503
    catalog = {t["id"]: t for t in load_topics()}
    ids = data.get("topic_ids") or []
    if not isinstance(ids, list):
        return {"ok": False, "error": "topic_ids must be a list"}, 400
    labels = data.get("labels") if isinstance(data.get("labels"), dict) else {}
    custom = data.get("custom") or []
    if not isinstance(custom, list):
        return {"ok": False, "error": "custom must be a list"}, 400
    wanted: list[tuple[str, str, list[str]]] = []
    for tid in ids:
        t = catalog.get(str(tid))
        if t is None:
            return {"ok": False, "error": "unknown topic id"}, 400
        name = _clean_label(labels.get(t["id"])) or t["en"]
        kws = sorted({w for w in (str(t.get("query") or "") + " " + t["en"] + " " + name).lower().split() if len(w) > 1})
        wanted.append((t["id"], name, kws))
    n_custom = 0
    for raw in custom[:MAX_CUSTOM_TOPICS]:
        name = _clean_label(raw)
        if name:
            wanted.append(("custom", name, []))
            n_custom += 1
    followed: list[dict[str, str]] = []
    for cid, name, kws in wanted:
        payload: dict[str, Any] = {"action": "add", "name": name, "watch": False, "recluster": False, "auto_enable_feeds": True}
        if kws:
            payload["keywords"] = kws
        try:
            res = news.manage_topic(payload)
            followed.append({"id": cid, "topic_id": str(res.get("topic_id") or "")})
        except Exception:
            continue
    record_event(runtime, {"event": "interests_saved", "curated": len(wanted) - n_custom, "custom": n_custom})
    return {"ok": True, "followed": followed, "count": len(followed)}, 200


# ---------------------------------------------------------------------------
# Telemetry (counts only, v1.md §2.7)
# ---------------------------------------------------------------------------


def time_bucket(ms: Any) -> str:
    try:
        v = float(ms)
    except (TypeError, ValueError):
        return ""
    if v < 0:
        return ""
    for upper, label in TIME_BUCKETS:
        if v < upper:
            return label
    return TIME_BUCKET_MAX


def build_event_metrics(data: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    """Maps a frontend event to `(event_name, metrics)` with allowlisted values only; None when invalid."""
    ev = str(data.get("event") or "")
    if ev not in TELEMETRY_EVENTS:
        return None
    m: dict[str, Any] = {"count": 1}
    if ev.startswith("step_"):
        step = str(data.get("step") or "")
        if step not in ONBOARDING_STEP_IDS:
            return None
        m["step"] = step
        b = time_bucket(data.get("ms")) if data.get("ms") is not None else ""
        if b:
            m["time_bucket"] = b
    elif ev.startswith("import_"):
        kind = str(data.get("kind") or "")
        if kind not in IMPORT_KINDS:
            return None
        m["kind"] = kind
        if ev == "import_completed":
            m["ok"] = bool(data.get("ok", True))
    elif ev == "checklist_item":
        item = str(data.get("item") or "")
        state = str(data.get("state") or "done")
        if item not in CHECKLIST_ITEM_IDS or state not in CHECKLIST_STATES:
            return None
        m["item"], m["state"] = item, state
    elif ev == "tour_stop_shown":
        stop = str(data.get("stop") or "")
        if stop not in TOUR_STOP_IDS:
            return None
        m["stop"] = stop
    elif ev == "interests_saved":
        m["curated"] = max(0, min(64, int(data.get("curated") or 0)))
        m["custom"] = max(0, min(MAX_CUSTOM_TOPICS, int(data.get("custom") or 0)))
    return ev, m


def record_event(runtime: Any, data: dict[str, Any]) -> tuple[dict[str, Any], int]:
    built = build_event_metrics(data if isinstance(data, dict) else {})
    if built is None:
        return {"ok": False, "error": "unknown onboarding event"}, 400
    ev, metrics = built
    tel = getattr(runtime, "telemetry", None)
    if tel is not None:
        try:
            tel.record("onboarding", ev, metrics=metrics)
        except Exception:
            pass
    return {"ok": True, "event": ev, "metrics": metrics}, 200


# ---------------------------------------------------------------------------
# HTTP dispatch (wired in `satz_models.make_sidecar_server`)
# ---------------------------------------------------------------------------


def handle_get(runtime: Any, route: str, query: dict[str, str]) -> tuple[dict[str, Any], int]:
    if route == "/profile/onboarding":
        return get_state(runtime)
    if route == "/onboarding/topics":
        return {"ok": True, "topics": load_topics()}, 200
    gate = profile_gate(runtime)
    if gate:
        return {"ok": False, "reason": gate, "error": f"unavailable ({gate})"}, 403
    if route == "/bookmarks/import/sources":
        from satz_bookmark_import import list_bookmark_import_sources

        return {"ok": True, "sources": list_bookmark_import_sources()}, 200
    if route == "/passwords/import/guide":
        from satz_browser_sources import password_export_guides

        return {"ok": True, "guides": password_export_guides()}, 200
    return {"ok": False, "error": "not found"}, 404


def handle_post(runtime: Any, route: str, data: dict[str, Any]) -> tuple[dict[str, Any], int]:
    if route == "/onboarding/event":
        return record_event(runtime, data)
    if route == "/profile/onboarding":
        return post_state(runtime, data)
    if route == "/onboarding/interests":
        return save_interests(runtime, data)
    if route == "/bookmarks/import/parse":
        gate = profile_gate(runtime)
        if gate:
            return {"ok": False, "reason": gate, "error": f"unavailable ({gate})"}, 403
        from satz_bookmark_import import parse_from_request

        res = parse_from_request(data)
        return res, (200 if res.get("ok") else 400)
    return {"ok": False, "error": "not found"}, 404
