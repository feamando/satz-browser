#!/usr/bin/env python3
"""Shared helpers for Satz-Browser lifecycle hooks (Antigravity & Claude Code)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HOOK_DIR = Path(__file__).resolve().parent
REPO_ROOT = HOOK_DIR.parents[2]
SCRIPTS_DIR = REPO_ROOT / "scripts"
for _sys_dir in (str(SCRIPTS_DIR), str(HOOK_DIR)):
    if _sys_dir not in sys.path:
        sys.path.insert(0, _sys_dir)

BEHAVIOR_LOG = REPO_ROOT / "dev" / "agents" / "behavior" / "behavior_log.jsonl"
LOCAL_BEHAVIOR_DIR = REPO_ROOT / "dev" / "agents" / "behavior" / "local"
LOCAL_BEHAVIOR_LOG = LOCAL_BEHAVIOR_DIR / "behavior_log.jsonl"
LOCAL_ERROR_LOG = LOCAL_BEHAVIOR_DIR / "error_log.jsonl"
ERROR_LOG = REPO_ROOT / "dev" / "agents" / "evals" / "error_log.jsonl"
BRAIN_DB_PATH = REPO_ROOT / "dev" / "brain" / "brain_index.sqlite"

PATH_ARG_KEYS = (
    "Path",
    "TargetFile",
    "path",
    "file_path",
    "target_file",
    "ScriptPath",
    "Cwd",
    "notebook_path",
)


def read_payload() -> dict[str, Any]:
    """Parse JSON hook payload from stdin cleanly, returning {} on invalid/empty input."""
    try:
        raw = sys.stdin.read().strip()
        if not raw:
            return {}
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def is_claude_payload(payload: dict[str, Any]) -> bool:
    """Detect Claude Code snake_case hook payloads vs Antigravity camelCase payloads."""
    if any(k in payload for k in ("hook_event_name", "tool_name", "tool_input", "stop_hook_active")):
        return True
    if "prompt" in payload and "lastUserInput" not in payload and "hookEventName" not in payload:
        return True
    return False


def get_event_name(payload: dict[str, Any], default: str = "") -> str:
    return str(payload.get("hookEventName") or payload.get("hook_event_name") or default)


def get_conversation_id(payload: dict[str, Any]) -> str:
    return str(
        payload.get("conversationId")
        or payload.get("session_id")
        or payload.get("sessionId")
        or "default"
    )


def extract_tool_info(payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Return normalized (tool_name, tool_args) across Antigravity and Claude Code payloads."""
    tool_call = payload.get("toolCall")
    if isinstance(tool_call, dict):
        name = str(tool_call.get("name") or "")
        args = tool_call.get("args")
        return name, args if isinstance(args, dict) else {}

    name = str(payload.get("tool_name") or payload.get("toolName") or "")
    args = payload.get("tool_input") or payload.get("toolInput") or payload.get("input") or {}
    return name, args if isinstance(args, dict) else {}


def extract_candidate_paths(payload: dict[str, Any]) -> list[str]:
    """Extract all candidate file paths referenced by a hook tool payload."""
    _, args = extract_tool_info(payload)
    paths: list[str] = []
    for key in PATH_ARG_KEYS:
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            paths.append(val.strip())

    for key in ("paths", "Paths"):
        val = args.get(key)
        if isinstance(val, list):
            for item in val:
                if isinstance(item, str) and item.strip():
                    paths.append(item.strip())

    return paths


def resolve_against_repo(raw_path: str, *, repo_root: Path | None = None) -> Path | None:
    """Resolve raw_path safely relative to repo_root if not already absolute."""
    if not raw_path:
        return None
    root = (repo_root or REPO_ROOT).resolve()
    try:
        candidate = Path(raw_path)
        if not candidate.is_absolute():
            candidate = root / candidate
        return candidate.resolve()
    except Exception:
        return None


def to_repo_relative(raw_path: str, *, repo_root: Path | None = None) -> str:
    """Return POSIX path relative to repo_root (or ../... if outside repo)."""
    root = (repo_root or REPO_ROOT).resolve()
    resolved = resolve_against_repo(raw_path, repo_root=root)
    if resolved is None:
        return raw_path.replace("\\", "/")
    try:
        return resolved.relative_to(root).as_posix()
    except ValueError:
        try:
            return os.path.relpath(resolved, root).replace("\\", "/")
        except Exception:
            return resolved.as_posix()


def filter_tracked_repo_paths(
    raw_paths: list[str],
    *,
    repo_root: Path | None = None,
) -> list[str]:
    """
    Keep strictly repo-relative POSIX paths inside `repo_root` (excluding `security-private/`)
    that exist in git (or on disk inside `repo_root` when no `.git` index exists, such as temp tests).
    """
    root = (repo_root or REPO_ROOT).resolve()
    candidates: list[str] = []
    seen: set[str] = set()
    for raw in raw_paths or []:
        if not isinstance(raw, str):
            continue
        s = raw.strip().replace("\\", "/")
        if not s or (len(s) >= 2 and s[1] == ":"):
            continue
        resolved = resolve_against_repo(s, repo_root=root)
        if resolved is None:
            continue
        try:
            rel = resolved.relative_to(root).as_posix()
        except ValueError:
            continue
        if not rel or rel in (".", "..") or rel.startswith("../"):
            continue
        if rel == "security-private" or rel.startswith("security-private/"):
            continue
        if rel in seen:
            continue
        seen.add(rel)
        candidates.append(rel)

    if not candidates:
        return []

    git_dir = root / ".git"
    if git_dir.exists():
        try:
            proc = subprocess.run(
                ["git", "ls-files", "-z", "--", *candidates],
                cwd=str(root),
                capture_output=True,
                timeout=3,
            )
            if proc.returncode == 0:
                tracked = {
                    part.decode("utf-8", errors="ignore").strip()
                    for part in proc.stdout.split(b"\0")
                    if part
                }
                return [c for c in candidates if c in tracked]
        except Exception:
            pass
        return []

    return [c for c in candidates if (root / c).exists()]


def is_sgs_repo_path(raw_path: str) -> bool:
    """True when raw_path targets sibling ../sgs repository (must stay read-only)."""
    resolved = resolve_against_repo(raw_path)
    sgs_root = (REPO_ROOT.parent / "sgs").resolve()
    if resolved is None:
        normalized = raw_path.replace("\\", "/").lower()
        return "/sgs/" in normalized or normalized.startswith("../sgs")
    try:
        resolved.relative_to(sgs_root)
        return True
    except ValueError:
        return False


def extract_user_prompt(payload: dict[str, Any]) -> str:
    """Extract the user prompt across Antigravity PreInvocation and Claude UserPromptSubmit."""
    for key in ("lastUserInput", "prompt", "user_prompt", "userInput"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def emit_json(data: dict[str, Any]) -> None:
    print(json.dumps(data, ensure_ascii=True))


def emit_noop() -> None:
    print("{}")


def emit_context(
    text: str,
    *,
    payload: dict[str, Any],
    antigravity_event: str,
    claude_event: str,
) -> None:
    """Emit injected system/additional context using host-native schema."""
    cleaned = text.strip()
    if not cleaned:
        emit_noop()
        return

    if is_claude_payload(payload):
        emit_json(
            {
                "hookSpecificOutput": {
                    "hookEventName": claude_event,
                    "additionalContext": cleaned,
                }
            }
        )
        return

    out: dict[str, Any] = {
        "injectSteps": [{"systemMessage": {"systemMessage": cleaned}}],
    }
    if antigravity_event == "PreInvocation":
        out["terminationBehavior"] = ""
    emit_json(out)


def emit_tool_deny(reason: str, *, payload: dict[str, Any]) -> None:
    """Emit a host-native PreToolUse deny response."""
    if is_claude_payload(payload):
        emit_json(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason,
                }
            }
        )
        return

    emit_json({"decision": "deny", "reason": reason})


def emit_tool_pass(*, payload: dict[str, Any]) -> None:
    """Emit a host-native PreToolUse pass-through respecting host confirmation gates."""
    if is_claude_payload(payload):
        emit_noop()
        return

    # Antigravity requires decision on PreToolUse; 'ask' preserves Always Allow / confirmation gates.
    emit_json({"decision": "ask"})


def emit_stop_block(reason: str, *, payload: dict[str, Any]) -> None:
    """Emit a host-native Stop continuation/block response."""
    if is_claude_payload(payload):
        emit_json({"decision": "block", "reason": reason})
        return

    emit_json({"decision": "continue", "reason": reason})


_TRACKED_BEHAVIOR_KEYS = (
    "event",
    "tool",
    "category",
    "version",
    "count",
    "auto_promote",
    "skills",
    "paths",
    "nodes",
    "edges",
)


def append_behavior_log(entry: dict[str, Any]) -> None:
    """
    Record full redacted telemetry into gitignored local log and write only structured
    non-free-text fields into tracked `behavior_log.jsonl`.
    """
    ts_val = datetime.now(timezone.utc).isoformat()
    try:
        local_dir = BEHAVIOR_LOG.parent / "local"
        local_dir.mkdir(parents=True, exist_ok=True)
        local_rec = {"ts": ts_val, **entry}
        with (local_dir / "behavior_log.jsonl").open("a", encoding="utf-8") as lfh:
            lfh.write(json.dumps(local_rec, ensure_ascii=True) + "\n")
    except Exception:
        pass
    try:
        BEHAVIOR_LOG.parent.mkdir(parents=True, exist_ok=True)
        structured: dict[str, Any] = {"ts": ts_val}
        for key in _TRACKED_BEHAVIOR_KEYS:
            if key not in entry:
                continue
            val = entry[key]
            if key == "paths" and isinstance(val, list):
                val = filter_tracked_repo_paths([str(p) for p in val])
            structured[key] = val
        with BEHAVIOR_LOG.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(structured, ensure_ascii=True) + "\n")
    except Exception:
        pass
