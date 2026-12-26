"""Idle and power-aware background scheduler for profile model, agenda, and Daily Brief (M8)."""
from __future__ import annotations

import threading
import time
from typing import Any, Callable


IDLE_MIN_SECONDS = 30.0
BATTERY_MIN_INTERVAL_SECONDS = 600.0  # <= 1 job / 10 minutes on battery
AC_MIN_INTERVAL_SECONDS = 120.0      # responsive rebuild cadence on AC power


class SatzBackgroundScheduler:
    """Schedules low-priority UPM rebuild, agenda extraction, retention, and Daily Brief updates safely."""

    def __init__(
        self,
        runtime: Any,
        *,
        power_state_provider: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self.runtime = runtime
        self._power_provider = power_state_provider
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = False
        self._thread: threading.Thread | None = None
        self._host_state: dict[str, Any] = {
            "idle_seconds": 0.0,
            "on_ac_power": True,
            "window_focused": True,
            "locked": False,
            "updated_at": 0.0,
        }
        self._last_job_ts: float = 0.0
        self._battery_cursor: int = 0
        self._history: list[dict[str, Any]] = []

    def update_host_power_state(
        self,
        *,
        idle_seconds: float | None = None,
        on_ac_power: bool | None = None,
        window_focused: bool | None = None,
        locked: bool | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        t = float(now if now is not None else time.time())
        with self._lock:
            if idle_seconds is not None:
                self._host_state["idle_seconds"] = max(0.0, float(idle_seconds))
            if on_ac_power is not None:
                self._host_state["on_ac_power"] = bool(on_ac_power)
            if window_focused is not None:
                self._host_state["window_focused"] = bool(window_focused)
            if locked is not None:
                self._host_state["locked"] = bool(locked)
            self._host_state["updated_at"] = t
            return dict(self._host_state)

    def current_power_state(self) -> dict[str, Any]:
        if callable(self._power_provider):
            try:
                st = dict(self._power_provider() or {})
                return {
                    "idle_seconds": max(0.0, float(st.get("idle_seconds", 0.0) or 0.0)),
                    "on_ac_power": bool(st.get("on_ac_power", True)),
                    "window_focused": bool(st.get("window_focused", True)),
                    "locked": bool(st.get("locked", False)),
                }
            except Exception:
                pass
        with self._lock:
            return dict(self._host_state)

    def run_once(self, *, now: float | None = None) -> dict[str, Any]:
        """Executes eligible background jobs respecting lock, guest, idle>=30s, AC preference, and battery budgets."""
        cur_t = float(now if now is not None else time.time())
        pw = getattr(self.runtime, "passwords", None)
        if pw is not None and not getattr(pw, "unlocked", False):
            return {"ok": True, "ran": [], "skipped": "locked", "allow_llm": False}
        if getattr(self.runtime, "guest_session", False):
            return {"ok": True, "ran": [], "skipped": "guest", "allow_llm": False}

        pstate = self.current_power_state()
        if pstate.get("locked"):
            return {"ok": True, "ran": [], "skipped": "host_locked", "allow_llm": False}
        idle_s = float(pstate.get("idle_seconds") or 0.0)
        if idle_s < IDLE_MIN_SECONDS:
            return {"ok": True, "ran": [], "skipped": "not_idle", "idle_seconds": idle_s, "allow_llm": False}

        on_ac = bool(pstate.get("on_ac_power", True))
        with self._lock:
            elapsed = cur_t - self._last_job_ts
            min_gap = AC_MIN_INTERVAL_SECONDS if on_ac else BATTERY_MIN_INTERVAL_SECONDS
            if self._last_job_ts > 0.0 and elapsed < min_gap:
                return {
                    "ok": True,
                    "ran": [],
                    "skipped": "battery_cooldown" if not on_ac else "ac_cooldown",
                    "on_ac_power": on_ac,
                    "elapsed_seconds": round(elapsed, 2),
                    "allow_llm": False,
                }

        pause_learning = False
        try:
            from satz_profile_context import get_personalization_prefs

            pause_learning = bool(get_personalization_prefs(self.runtime).get("pause_learning"))
        except Exception:
            pause_learning = bool(getattr(self.runtime, "pause_learning", False))

        ran: list[str] = []
        allow_llm = bool(on_ac and not pause_learning)

        def _do_agenda() -> None:
            ag = getattr(self.runtime, "agenda", None)
            if ag is not None:
                ag.extract_and_sync_from_mail(now=cur_t, allow_llm=allow_llm)
                ran.append("agenda_sync")

        def _do_profile_and_retention() -> None:
            beh = getattr(self.runtime, "behavior", None)
            if beh is not None and hasattr(beh, "reduce_old_verbatim_queries"):
                beh.reduce_old_verbatim_queries(now=cur_t)
                beh.rollup_old_behavior_events(now=cur_t)
                ran.append("retention")
            # v0.41 history retention + frecency recompute (<= once / 24 h). Not gated by pause learning (D3).
            hist = getattr(self.runtime, "history", None)
            if hist is not None and hasattr(hist, "run_idle_maintenance"):
                try:
                    ran.extend(hist.run_idle_maintenance(now=cur_t))
                except Exception as exc:
                    try:
                        self.runtime.record_error("history_maintenance", exc)
                    except Exception:
                        pass
            pm = getattr(self.runtime, "profile_model", None)
            if pm is not None and not pause_learning:
                pm.rebuild(now=cur_t, bootstrap=False, allow_llm=allow_llm)
                ran.append("profile_rebuild")

        def _do_brief() -> None:
            fe = getattr(self.runtime, "feed_engine", None)
            if fe is not None:
                fe.get_digest_v2(cursor=0, limit=8, refresh_brief=False, allow_llm=allow_llm)
                ran.append("daily_brief_template" if not allow_llm else "daily_brief")

        try:
            if on_ac:
                _do_agenda()
                _do_profile_and_retention()
                _do_brief()
            else:
                # On battery: strictly <= 1 lightweight non-LLM job per 10 minutes
                with self._lock:
                    slot = self._battery_cursor % 3
                    self._battery_cursor += 1
                if slot == 0:
                    _do_agenda()
                elif slot == 1:
                    _do_profile_and_retention()
                else:
                    _do_brief()
        finally:
            if ran:
                with self._lock:
                    self._last_job_ts = cur_t
                    self._history.append(
                        {
                            "ts": cur_t,
                            "on_ac_power": on_ac,
                            "allow_llm": allow_llm,
                            "ran": list(ran),
                        }
                    )
                    if len(self._history) > 30:
                        self._history = self._history[-30:]

        return {
            "ok": True,
            "ran": ran,
            "on_ac_power": on_ac,
            "allow_llm": allow_llm,
            "idle_seconds": idle_s,
        }

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "last_job_ts": self._last_job_ts,
                "power_state": dict(self._host_state),
                "recent_runs": list(self._history[-5:]),
            }

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop = False
            self._wake.clear()
            self._thread = threading.Thread(target=self._loop, daemon=True, name="satz-bg-scheduler")
            self._thread.start()

    def stop(self, timeout: float = 1.5) -> None:
        self._stop = True
        self._wake.set()
        t = getattr(self, "_thread", None)
        if t is not None and t.is_alive() and threading.current_thread() is not t:
            t.join(timeout=max(0.0, float(timeout)))

    def _loop(self) -> None:
        self._wake.wait(timeout=15.0)
        while not self._stop and not getattr(self.runtime, "_closed", False):
            self._wake.clear()
            try:
                self.run_once()
            except Exception as exc:
                try:
                    self.runtime.record_error("scheduler_loop", exc)
                except Exception:
                    pass
            self._wake.wait(timeout=30.0)
