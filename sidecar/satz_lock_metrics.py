"""Lock-wait instrumentation and the store-lock guard (v0.48 M0, plan v2 §2.8).

`InstrumentedRLock` is a drop-in `threading.RLock` replacement. On the outermost acquire it measures how long the
caller waited and, on the outermost release, how long the lock was held. Samples are keyed by a privacy-safe label:
the current HTTP route (first two path segments, ids replaced) or the thread name. No slugs, ids, titles or query
strings are ever recorded.

`assert_not_holding_guarded_locks(where)` marks slow work (encoder loads, encoding, Brain writes, registry parses).
If the current thread holds a guarded lock it counts a violation, and raises when `SATZ_LOCK_GUARD=1` (tests and
debug runs), so slow work under `store_lock` cannot creep back in.
"""
from __future__ import annotations

import os
import re
import threading
import time
import weakref
from collections import deque
from contextlib import contextmanager
from typing import Any, Callable, Iterator

# Waits shorter than this are counted but never reported as "slow"; holders are sampled only above it.
SLOW_WAIT_MS = 50.0
_SAMPLES_PER_KEY = 256
_MAX_KEYS = 200
_BUCKETS_MS = (0, 5, 10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000)
_SAFE_SEGMENT_RE = re.compile(r"^(?:[a-z][a-z_\-]{0,31}|v\d{1,2})$")
_GENERIC_THREAD_RE = re.compile(r"^(Thread-\d+.*|Dummy-\d+|MainThread)$")
_THREAD_SUFFIX_RE = re.compile(r"([-_]\d+)+$")

_tls = threading.local()


class SlowWorkUnderLockError(AssertionError):
    """Raised in guard mode when slow work runs while a guarded lock is held. The message carries codes only."""


def bucket_ms(value_ms: float) -> int:
    """Returns the largest bucket boundary not above `value_ms` (counts-only telemetry)."""
    v = max(0.0, float(value_ms))
    out = 0
    for b in _BUCKETS_MS:
        if v >= b:
            out = b
    return out


def route_label(method: str, path: str) -> str:
    """Builds `GET /notes/list`-style labels; segments that could carry ids, slugs or names become `:id`."""
    raw = str(path or "").split("?", 1)[0].split("#", 1)[0]
    segs = [s for s in raw.strip("/").split("/") if s][:2]
    safe = [s if _SAFE_SEGMENT_RE.match(s.lower()) and s == s.lower() else ":id" for s in segs]
    return f"{str(method or '').upper()[:6]} /{'/'.join(safe)}".strip()


def set_request_label(label: str | None) -> None:
    _tls.label = label or None


def current_label() -> str:
    lbl = getattr(_tls, "label", None)
    if lbl:
        return str(lbl)
    name = threading.current_thread().name or ""
    if _GENERIC_THREAD_RE.match(name):
        return "thread"
    # Pool threads (`ThreadPoolExecutor-35_1`, `satz-preview_0`) share one label so stats keys stay bounded.
    return _THREAD_SUFFIX_RE.sub("", name)[:48] or "thread"


@contextmanager
def lock_label(label: str) -> Iterator[None]:
    """Temporarily labels lock samples on this thread (for background jobs without a route)."""
    prev = getattr(_tls, "label", None)
    _tls.label = label
    try:
        yield
    finally:
        _tls.label = prev


def _pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(round(q * (len(s) - 1)))))
    return s[idx]


class _KeyStats:
    __slots__ = ("count", "waits", "holds", "max_wait", "slow_holders", "win_count", "win_waits", "win_holders")

    def __init__(self) -> None:
        self.count = 0
        self.waits: deque[float] = deque(maxlen=_SAMPLES_PER_KEY)
        self.holds: deque[float] = deque(maxlen=_SAMPLES_PER_KEY)
        self.max_wait = 0.0
        self.slow_holders: dict[str, int] = {}
        self.win_count = 0
        self.win_waits: list[float] = []
        self.win_holders: dict[str, int] = {}


class LockStats:
    """Thread-safe aggregation of wait and hold samples per (lock, label)."""

    def __init__(self) -> None:
        self._mu = threading.Lock()
        self._keys: dict[tuple[str, str], _KeyStats] = {}
        self._violations: dict[str, int] = {}

    def _get(self, key: tuple[str, str]) -> _KeyStats | None:
        ks = self._keys.get(key)
        if ks is None:
            if len(self._keys) >= _MAX_KEYS:
                return None
            ks = _KeyStats()
            self._keys[key] = ks
        return ks

    def record_wait(self, lock_name: str, label: str, wait_ms: float, holder: str | None) -> None:
        with self._mu:
            ks = self._get((lock_name, label))
            if ks is None:
                return
            ks.count += 1
            ks.waits.append(wait_ms)
            ks.max_wait = max(ks.max_wait, wait_ms)
            ks.win_count += 1
            if len(ks.win_waits) < 4096:
                ks.win_waits.append(wait_ms)
            if wait_ms >= SLOW_WAIT_MS and holder:
                ks.slow_holders[holder] = ks.slow_holders.get(holder, 0) + 1
                ks.win_holders[holder] = ks.win_holders.get(holder, 0) + 1

    def record_hold(self, lock_name: str, label: str, hold_ms: float) -> None:
        with self._mu:
            ks = self._get((lock_name, label))
            if ks is not None:
                ks.holds.append(hold_ms)

    def record_violation(self, where: str) -> None:
        with self._mu:
            self._violations[where] = self._violations.get(where, 0) + 1

    def snapshot(self, *, top: int = 12) -> dict[str, Any]:
        """Lifetime view for `/health`: the keys with the worst p95 wait, plus guard violations."""
        with self._mu:
            rows = []
            for (lock_name, label), ks in self._keys.items():
                waits = list(ks.waits)
                holds = list(ks.holds)
                rows.append(
                    {
                        "lock": lock_name,
                        "label": label,
                        "count": ks.count,
                        "wait_p50_ms": round(_pct(waits, 0.5), 1),
                        "wait_p95_ms": round(_pct(waits, 0.95), 1),
                        "wait_max_ms": round(ks.max_wait, 1),
                        "hold_p95_ms": round(_pct(holds, 0.95), 1),
                        "slow_holders": dict(sorted(ks.slow_holders.items(), key=lambda kv: -kv[1])[:3]),
                    }
                )
            violations = dict(self._violations)
        rows.sort(key=lambda r: (-r["wait_p95_ms"], -r["count"]))
        return {"slow_wait_ms": SLOW_WAIT_MS, "keys": rows[:top], "guard_violations": violations}

    def drain_window(self) -> list[dict[str, Any]]:
        """Per-window rows for counts-only telemetry, then resets the window. Only keys with samples are returned."""
        out: list[dict[str, Any]] = []
        with self._mu:
            for (lock_name, label), ks in self._keys.items():
                if ks.win_count <= 0:
                    continue
                p95 = _pct(ks.win_waits, 0.95)
                holder = max(ks.win_holders.items(), key=lambda kv: kv[1])[0] if ks.win_holders else ""
                out.append(
                    {
                        "lock": lock_name,
                        "label": label,
                        "count_bucket": bucket_ms(ks.win_count),
                        "wait_p50_ms": bucket_ms(_pct(ks.win_waits, 0.5)),
                        "wait_p95_ms": bucket_ms(p95),
                        "wait_p95_raw": p95,
                        "holder": holder,
                    }
                )
                ks.win_count = 0
                ks.win_waits = []
                ks.win_holders = {}
        return out

    def reset(self) -> None:
        with self._mu:
            self._keys.clear()
            self._violations.clear()


STATS = LockStats()
_GUARDED: "weakref.WeakSet[InstrumentedRLock]" = weakref.WeakSet()


class InstrumentedRLock:
    """Re-entrant lock that records outermost wait and hold times into `STATS`."""

    def __init__(self, name: str, *, guarded: bool = False, stats: LockStats | None = None) -> None:
        self.name = str(name)
        self._lock = threading.RLock()
        self._depth = threading.local()
        self._holder: str | None = None
        self._stats = stats or STATS
        if guarded:
            _GUARDED.add(self)

    def _d(self) -> int:
        return int(getattr(self._depth, "n", 0))

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        if self._d() > 0:
            ok = self._lock.acquire(blocking, timeout)
            if ok:
                self._depth.n = self._d() + 1
            return ok
        holder_at_start = self._holder
        t0 = time.perf_counter()
        ok = self._lock.acquire(blocking, timeout)
        if not ok:
            return False
        t1 = time.perf_counter()
        label = current_label()
        self._depth.n = 1
        self._depth.t_acq = t1
        self._depth.label = label
        self._holder = label
        try:
            self._stats.record_wait(self.name, label, (t1 - t0) * 1000.0, holder_at_start)
        except Exception:
            pass
        return True

    def release(self) -> None:
        n = self._d()
        if n <= 0:
            raise RuntimeError("cannot release un-acquired lock")
        if n == 1:
            hold_ms = (time.perf_counter() - float(getattr(self._depth, "t_acq", time.perf_counter()))) * 1000.0
            label = str(getattr(self._depth, "label", "") or current_label())
            self._depth.n = 0
            self._holder = None
            try:
                self._stats.record_hold(self.name, label, hold_ms)
            except Exception:
                pass
        else:
            self._depth.n = n - 1
        self._lock.release()

    def _is_owned(self) -> bool:
        return self._d() > 0

    def locked_by_me(self) -> bool:
        return self._d() > 0

    __enter__ = acquire

    def __exit__(self, *exc: Any) -> None:
        self.release()


def assert_not_holding_guarded_locks(where: str) -> None:
    """Marks slow work. Counts a violation when a guarded lock is held; raises in guard mode (`SATZ_LOCK_GUARD=1`)."""
    held = [lk.name for lk in list(_GUARDED) if lk.locked_by_me()]
    if not held:
        return
    code = f"{where}@{held[0]}"
    try:
        STATS.record_violation(code)
    except Exception:
        pass
    if os.environ.get("SATZ_LOCK_GUARD", "") == "1":
        raise SlowWorkUnderLockError(f"slow work under lock: {code}")


class WindowEmitter:
    """Calls `emit(rows)` with `STATS.drain_window()` every `interval_s` on a daemon thread."""

    def __init__(self, emit: Callable[[list[dict[str, Any]]], None], *, interval_s: float = 300.0) -> None:
        self._emit = emit
        self._interval = max(5.0, float(interval_s))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="satz-lock-metrics")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def flush(self) -> None:
        rows = STATS.drain_window()
        if rows:
            self._emit(rows)

    def _loop(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                self.flush()
            except Exception:
                pass
