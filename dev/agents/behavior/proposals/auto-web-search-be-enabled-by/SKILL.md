---
name: auto-web-search-be-enabled-by
description: >-
  Workflow skill distilled from 3 developer prompt(s) covering: Web search should be enabled by default on the new search block. We just updated to 0.6.0 so pull, understand the change
---

# Synthesized Workflow: `auto-web-search-be-enabled-by`

- **Captured:** 2026-12-21T05:03:55Z
- **Evidence Count:** 3 prompt(s) across 1 session(s)
- **Status:** Proposal (Pending Review)

## Triggering Developer Requests
- Web search should be enabled by default on the new search block. We just updated to 0.6.0 so pull, understand the changes and make this small improvement (target version 0.6.1)
- We just updated to 0.6.0 so pull, understand the changes and make this small improvement (target version 0.6.1) - Web search should be enabled by default on the new search block. -
- We just updated to 0.6.0 so pull, understand the changes and make this small improvement (target version 0.6.1) - Web search should be enabled by default on the new search block. -

## Frequently Touched Files / Scopes
- `../../../../../private/tmp/gdocs_probe.swift`
- `../../../../../private/tmp/gdocs_ua_sweep.swift`
- `../../../.gemini/antigravity/brain/c8608d8e-333c-4563-a513-cb2f59cdbeb5/scratch/eval_after.py`
- `../../../.gemini/antigravity/brain/c8608d8e-333c-4563-a513-cb2f59cdbeb5/scratch/probe_corridor.swift`
- `dev/agents/evals/error_log.jsonl`
- `dev/analytics/build_telemetry.jsonl`
- `dev/plans/v0.28-interest-driven-source-capture/tasks.md`
- `dev/plans/v0.28-interest-driven-source-capture/v1.md`

## Typical Tool Chain
- Tools observed: `edit_file, run_command, write_file`

## Standard Verification Checklist
1. Search Dev Brain before changes: `python scripts/dev_brain.py search "<topic>" --neighbors`
2. Validate relevant unit tests, i18n (`node scripts/i18n_extract.mjs --check`), or release gate.
3. Keep `dev/brain/brain_index.sqlite` synced (`python scripts/dev_brain.py reindex`) if modifying `dev/`.
