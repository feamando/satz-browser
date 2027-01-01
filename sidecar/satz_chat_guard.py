"""Chat turn guards (v0.46 E2 / E11).

- ``iter_with_stall_guard``: drives a chat event generator on a worker thread, sends SSE heartbeats
  while it is busy, and ends the turn cleanly when the generator produces nothing for ``stall_s``.
- ``is_empty_answer`` / ``next_effort_tier``: an empty final answer is never ``ok``; it is retried once
  on the next effort tier.
- ``is_client_disconnect`` / ``log_client_disconnect``: a client that goes away mid-stream is one log
  line, never a traceback.
"""
from __future__ import annotations

import os
import queue
import sys
import threading
from collections.abc import Callable, Iterator
from typing import Any

EFFORT_TIERS: tuple[str, ...] = ("minimal", "low", "medium", "high")

DEFAULT_CHAT_STALL_S = 25.0  # under the frontend's 30 s SSE watchdog
DEFAULT_HEARTBEAT_S = 5.0

EMPTY_ANSWER_CODE = "empty_answer"
STALLED_CODE = "stalled"
STOPPED_CODE = "stopped"
CLIENT_DISCONNECT_CODE = "client_disconnected"
EMPTY_ANSWER_ERROR = "The model returned no answer."
STALLED_ERROR = "The model stopped responding."

STALLED_MARKER = "__stalled"

# Done-event payloads that make a turn useful even with no answer text (cards, tab actions, tasks).
_NON_TEXT_RESULT_KEYS = (
    "ui_cards",
    "email_cards",
    "tasks",
    "chat_artifacts",
    "client_tab_commands",
    "findings",
    "proposals",
)

_DISCONNECT_ERRNOS = {32, 54, 104, 10053, 10054}  # EPIPE, ECONNRESET (mac/linux), WSAECONNABORTED/RESET


# Silence allowed before a turn counts as stalled, by effort. High effort models may think for a long time
# before the first token, and heartbeats now keep the frontend's 30 s SSE watchdog alive, so this server
# limit is the only cut-off. Unknown effort (auto routing decides later) gets the medium value.
STALL_S_BY_EFFORT = {"minimal": DEFAULT_CHAT_STALL_S, "low": DEFAULT_CHAT_STALL_S, "medium": 45.0, "high": 90.0, "max": 90.0}


def chat_stall_seconds(effort: str | None = None) -> float:
    raw = str(os.environ.get("SATZ_CHAT_STALL_S") or "").strip()
    if raw:
        try:
            return max(1.0, float(raw))
        except ValueError:
            pass
    return max(1.0, STALL_S_BY_EFFORT.get(str(effort or "").strip().lower(), STALL_S_BY_EFFORT["medium"]))


def next_effort_tier(level: str | None) -> str:
    """Next tier up; the top tier stays the same; unknown levels retry at ``medium``."""
    norm = str(level or "").strip().lower()
    if norm not in EFFORT_TIERS:
        return "medium"
    idx = EFFORT_TIERS.index(norm)
    return EFFORT_TIERS[min(idx + 1, len(EFFORT_TIERS) - 1)]


def is_empty_answer(text: str | None, done_ev: dict[str, Any] | None = None) -> bool:
    """True when the turn produced no visible answer and no card/tab/task result."""
    if str(text or "").strip():
        return False
    ev = done_ev or {}
    if ev.get("tab_list_updated"):
        return False
    for key in _NON_TEXT_RESULT_KEYS:
        val = ev.get(key)
        if isinstance(val, (list, tuple, dict)) and len(val) > 0:
            return False
    return True


def is_client_disconnect(exc: BaseException | None) -> bool:
    if exc is None:
        return False
    if isinstance(exc, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)):
        return True
    if isinstance(exc, OSError) and getattr(exc, "errno", None) in _DISCONNECT_ERRNOS:
        return True
    return False


def log_client_disconnect(where: str, exc: BaseException) -> None:
    """One line on stderr (the sidecar log) instead of a traceback."""
    try:
        print(f"[satz-sidecar] client disconnected during {where}: {type(exc).__name__}", file=sys.stderr, flush=True)
    except Exception:
        pass


def iter_with_stall_guard(
    make_iter: Callable[[], Iterator[Any]],
    *,
    stall_s: float,
    heartbeat_s: float = DEFAULT_HEARTBEAT_S,
    cancel_event: threading.Event | None = None,
) -> Iterator[Any]:
    """Yield events from ``make_iter()`` run on a worker thread.

    While the producer is busy, ``{"phase": "heartbeat"}`` is yielded every ``heartbeat_s`` so the client
    never trips its own watchdog. When the producer yields nothing at all (its own heartbeats count as
    progress) for ``stall_s``, ``{STALLED_MARKER: True}`` is yielded and the guard returns; the worker is
    told to stop at its next event. When ``cancel_event`` is set, stalls are never reported and the turn
    ends cleanly once the producer finishes or a short grace window elapses. Producer exceptions are
    re-raised here. Closing this generator (client disconnect) stops the worker too.
    """
    out_q: queue.Queue[tuple[str, Any]] = queue.Queue(maxsize=4)
    cancel = threading.Event()

    def _put(item: tuple[str, Any]) -> bool:
        while not cancel.is_set():
            try:
                out_q.put(item, timeout=0.25)
                return True
            except queue.Full:
                continue
        return False

    def _worker() -> None:
        it = None
        try:
            it = make_iter()
            for ev in it:
                if not _put(("ev", ev)):
                    break
        except BaseException as exc:  # noqa: BLE001 - re-raised on the consumer side
            _put(("err", exc))
            return
        finally:
            if cancel.is_set() and it is not None:
                close = getattr(it, "close", None)
                if callable(close):
                    try:
                        close()
                    except Exception:
                        pass
        _put(("end", None))

    worker = threading.Thread(target=_worker, daemon=True, name="satz-chat-turn")
    worker.start()
    hb = max(0.05, min(float(heartbeat_s), float(stall_s)))
    poll_s = min(hb, 0.2) if cancel_event is not None else hb
    cancel_grace_s = min(1.5, max(0.35, float(stall_s)))
    idle = 0.0
    hb_idle = 0.0
    cancel_idle = 0.0
    try:
        while True:
            try:
                kind, payload = out_q.get(timeout=poll_s)
            except queue.Empty:
                if cancel_event is not None and cancel_event.is_set():
                    cancel_idle += poll_s
                    if cancel_idle >= cancel_grace_s:
                        cancel.set()
                        return
                    continue
                idle += poll_s
                hb_idle += poll_s
                if idle >= stall_s:
                    cancel.set()
                    yield {STALLED_MARKER: True}
                    return
                if hb_idle >= hb:
                    hb_idle = 0.0
                    yield {"phase": "heartbeat"}
                continue
            idle = 0.0
            hb_idle = 0.0
            cancel_idle = 0.0
            if kind == "end":
                return
            if kind == "err":
                raise payload
            yield payload
    finally:
        cancel.set()
