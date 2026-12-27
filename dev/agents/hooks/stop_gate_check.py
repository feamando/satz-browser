#!/usr/bin/env python3
"""Stop hook: capture stop/error telemetry, spawn background analyzer, auto-sync Dev Brain, and check integrity."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pre_commit_dev_sync
from hook_common import (
    REPO_ROOT,
    append_behavior_log,
    emit_noop,
    emit_stop_block,
    get_conversation_id,
    is_claude_payload,
    read_payload,
)


def _git_dirty_paths(pathspecs: list[str]) -> list[str]:
    try:
        res = subprocess.run(
            ["git", "status", "--porcelain", "--", *pathspecs],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=3,
        )
        if res.returncode != 0:
            return []
        return [line[3:].strip() for line in res.stdout.splitlines() if line.strip()]
    except Exception:
        return []


# Repo-wide checks (tsc, i18n, Dev Brain links) also see files that a background agent is still writing
# (error_log: err-stop-gate-midedit-false-block). Attribution rule:
#   1. a failure in a file this session edited during the current turn always blocks (it is ours);
#   2. otherwise, if any changed file in that check's area was modified within ACTIVE_WINDOW_S, someone else is
#      still working: report it as "in progress" (logged, not blocking);
#   3. otherwise (settled breakage) block.
# Without a readable transcript (other hosts) only the short IN_PROGRESS_WINDOW_S mtime rule applies.
IN_PROGRESS_WINDOW_S = 120.0
ACTIVE_WINDOW_S = 900.0
_EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit", "write_file", "edit_file", "write_to_file",
               "replace_file_content", "multi_replace_file_content"}


def _session_turn_edits(payload: dict[str, Any]) -> set[str] | None:
    """Repo-relative paths this session edited since the user's latest prompt, or None when unknown."""
    tp = str(payload.get("transcript_path") or payload.get("transcriptPath") or "").strip()
    if not tp:
        return None
    try:
        path = Path(tp)
        size = path.stat().st_size
        with path.open("rb") as fh:
            fh.seek(max(0, size - 4_000_000))
            raw = fh.read().decode("utf-8", errors="ignore")
    except OSError:
        return None
    edits: set[str] = set()
    root = str(REPO_ROOT.resolve())
    for line in raw.splitlines():
        try:
            entry = json.loads(line)
        except Exception:
            continue
        msg = entry.get("message") if isinstance(entry, dict) else None
        content = msg.get("content") if isinstance(msg, dict) else None
        if entry.get("type") == "user":
            genuine = isinstance(content, str) or (
                isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "text" for b in content)
            )
            if genuine:
                edits = set()
            continue
        if entry.get("type") != "assistant" or not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "tool_use" or block.get("name") not in _EDIT_TOOLS:
                continue
            inp = block.get("input") or {}
            fp = str(inp.get("file_path") or inp.get("notebook_path") or inp.get("TargetFile") or inp.get("path") or "")
            if fp.startswith(root):
                edits.add(fp[len(root):].lstrip("/\\").replace("\\", "/"))
    return edits


def _classify_failure(
    error_files: list[str], area_paths: list[str], turn_edits: set[str] | None
) -> str:
    """'block' or 'in_progress' for one failing check (see the attribution rule above)."""
    if turn_edits is None:
        return "in_progress" if _recently_modified(area_paths or error_files) else "block"
    if any(f in turn_edits for f in error_files):
        return "block"
    if _recently_modified(area_paths or error_files, window_s=ACTIVE_WINDOW_S):
        return "in_progress"
    return "block"


def _recently_modified(rel_paths: list[str], window_s: float = IN_PROGRESS_WINDOW_S) -> bool:
    import time

    now = time.time()
    for rel in rel_paths:
        try:
            if now - (REPO_ROOT / rel).stat().st_mtime < window_s:
                return True
        except OSError:
            continue
    return False


def _capture_turn_telemetry(payload: dict[str, Any]) -> None:
    try:
        import behavior_eval_store
    except Exception:
        return

    term_reason = str(payload.get("terminationReason") or "")
    stop_error = str(payload.get("error") or "").strip()
    transcript_path = str(payload.get("transcriptPath") or payload.get("transcript_path") or "").strip()
    transcript_err = ""

    if transcript_path:
        try:
            tp = Path(transcript_path)
            if tp.is_file():
                lines = tp.read_text(encoding="utf-8", errors="ignore").splitlines()[-25:]
                for raw in reversed(lines):
                    if not raw.strip():
                        continue
                    step = json.loads(raw)
                    if str(step.get("status") or "").upper() == "ERROR":
                        transcript_err = str(step.get("content") or step.get("type") or "step ERROR")[:300]
                        break
        except Exception:
            pass

    combined_err = stop_error or transcript_err or (term_reason if term_reason in ("ERROR", "MAX_INVOCATIONS", "MAX_FORCED_INVOCATIONS") else "")
    has_err = bool(combined_err)
    is_transient = behavior_eval_store.is_transient_edit_retry(combined_err)
    try:
        behavior_eval_store.record_event(
            harness="claude" if is_claude_payload(payload) else "antigravity",
            conv_id=get_conversation_id(payload),
            event_type="stop_error" if has_err else "stop",
            prompt_text=str(payload.get("lastUserInput") or "")[:400],
            ok=not has_err,
            error_text=combined_err,
            termination_reason=term_reason,
            transcript_path=transcript_path,
        )
        if combined_err and term_reason != "USER_CANCELED" and not is_transient:
            behavior_eval_store.record_error_incident(
                scope=f"agent:{term_reason or 'stop'}",
                summary=f"Agent turn ended with error ({term_reason or 'ERROR'}): {combined_err[:220]}",
                root_cause="Captured automatically by Stop telemetry hook.",
                fix_ref="dev/agents/evals/error_log.jsonl",
                severity="high" if term_reason == "ERROR" else "medium",
            )
        if behavior_eval_store.should_spawn_worker(has_errors=(has_err and not is_transient)):
            behavior_eval_store.spawn_background_worker()
    except Exception:
        pass


def evaluate_stop(payload: dict[str, Any]) -> str | None:
    _capture_turn_telemetry(payload)

    # Infinite-loop prevention: never block again once continuation is active.
    if bool(payload.get("continuationActive") or payload.get("stop_hook_active")):
        return None

    # In Antigravity, only block natural completions (NO_TOOL_CALL), not cancels/errors.
    if not is_claude_payload(payload):
        term_reason = payload.get("terminationReason")
        if term_reason is not None and term_reason != "NO_TOOL_CALL":
            return None

    issues: list[str] = []
    in_progress: list[str] = []
    turn_edits = _session_turn_edits(payload) if is_claude_payload(payload) else None

    try:
        from dev_brain import DevBrain

        brain = DevBrain(REPO_ROOT)
        health = brain.monitor()
        if int(health.get("stale_count") or 0) > 0:
            brain.reindex()
            health = brain.monitor()

        broken_count = int(health.get("broken_edge_count") or 0)
        if broken_count > 0:
            broken_links = health.get("broken_links") or []
            preview = ", ".join(
                f"{b.get('source')} -> {b.get('target')}" for b in broken_links[:4]
            )
            msg = f"Dev Brain detected {broken_count} broken graph link(s) in dev/ ({preview}). Fix broken references before finishing."
            sources = [str(b.get("source") or "") for b in broken_links if b.get("source")]
            if _classify_failure(sources, sources, turn_edits) == "in_progress":
                in_progress.append(msg)
            else:
                issues.append(msg)
    except Exception:
        pass

    dirty_sidecar_py = [
        p for p in _git_dirty_paths(["sidecar"]) if p.endswith(".py") and (REPO_ROOT / p).is_file()
    ]
    if dirty_sidecar_py:
        try:
            py_res = subprocess.run(
                [sys.executable, "-m", "py_compile", *dirty_sidecar_py[:20]],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=4,
            )
            if py_res.returncode != 0:
                detail = (py_res.stderr or py_res.stdout or "syntax error").strip().splitlines()
                issues.append(f"Python syntax check failed (`py_compile`): {' '.join(detail[-2:])}")
        except Exception:
            pass

    dirty_src = _git_dirty_paths(["src"])
    if dirty_src:
        try:
            i18n_res = subprocess.run(
                ["node", "scripts/i18n_extract.mjs", "--check"],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=5,
            )
            if i18n_res.returncode != 0:
                detail = (i18n_res.stdout or i18n_res.stderr or "").strip().splitlines()
                msg = detail[-1] if detail else "i18n catalog out of sync"
                i18n_files = sorted(set(re.findall(r"(src/[\w./-]+\.ts)", i18n_res.stdout or "")))
                kind = _classify_failure(i18n_files or ["src/i18n/catalog.ts"], dirty_src, turn_edits)
                (in_progress if kind == "in_progress" else issues).append(
                    f"i18n check failed (`node scripts/i18n_extract.mjs --check`): {msg}"
                )
        except Exception:
            pass

        tsc_bin = REPO_ROOT / "node_modules" / ".bin" / ("tsc.cmd" if sys.platform == "win32" else "tsc")
        if tsc_bin.is_file():
            try:
                tsc_res = subprocess.run(
                    [str(tsc_bin), "--noEmit"],
                    cwd=str(REPO_ROOT),
                    capture_output=True,
                    text=True,
                    timeout=6,
                )
                if tsc_res.returncode != 0:
                    detail = (tsc_res.stdout or tsc_res.stderr or "").strip().splitlines()
                    tsc_files = sorted(set(re.findall(r"^(src/[^\s(]+)\(", tsc_res.stdout or "", flags=re.MULTILINE)))
                    kind = _classify_failure(tsc_files, dirty_src, turn_edits)
                    (in_progress if kind == "in_progress" else issues).append(
                        f"TypeScript check failed (`tsc --noEmit`): {detail[0] if detail else 'errors'}"
                    )
            except Exception:
                pass

    try:
        import plan_onboarding_check

        plan_problems = plan_onboarding_check.check_changed()
        if plan_problems:
            issues.append(
                "Plan onboarding gate failed: "
                + "; ".join(plan_problems[:3])
                + ". Add the 'Onboarding impact' section (dev/plans/_template/v1.md, dev/docs/ONBOARDING.md)."
            )
    except Exception:
        pass

    if _git_dirty_paths(["package.json", "src-tauri/Cargo.toml", "src-tauri/tauri.conf.json"]):
        try:
            pre_commit_dev_sync.check_version_parity()
        except AssertionError as exc:
            issues.append(
                f"Release manifest version mismatch ({exc}). Sync package.json, src-tauri/Cargo.toml, and src-tauri/tauri.conf.json."
            )

    if in_progress:
        append_behavior_log(
            {"event": "stop_gate_in_progress", "category": "stop_gate", "reason": " | ".join(in_progress)[:400]}
        )
    if issues:
        return " | ".join(issues)
    return None


def main() -> None:
    payload: dict[str, Any] = read_payload()
    try:
        block_reason = evaluate_stop(payload)
        if block_reason:
            append_behavior_log({"event": "stop_gate_block", "category": "stop_gate", "reason": block_reason})
            emit_stop_block(block_reason, payload=payload)
            return
    except Exception:
        pass
    emit_noop()


if __name__ == "__main__":
    main()
