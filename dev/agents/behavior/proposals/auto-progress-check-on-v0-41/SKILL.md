---
name: auto-progress-check-on-v0-41
description: >-
  Workflow skill synthesized from 3 structured developer session(s) covering topic 'auto-progress-check-on-v0-41'.
---

# Synthesized Workflow: `auto-progress-check-on-v0-41`

- **Captured:** 2026-12-26T10:02:40Z
- **Evidence Count:** 3 prompt(s) across 1 session(s)
- **Status:** Proposal (Pending Review)

## Topic Keywords
- Keywords: `20-minute, agent, api, call, changed, check, checks, compare, continue, crondelete`

## Frequently Touched Files / Scopes
- `dev/agents/INSTRUCTIONS.md`
- `dev/agents/core_dev_flows.md`
- `dev/agents/hooks/README.md`
- `dev/agents/hooks/pre_invocation_context.py`
- `dev/agents/hooks/release_gate.py`
- `dev/agents/hooks/session_start_context.py`
- `dev/agents/hooks/stop_gate_check.py`
- `dev/agents/skills/satz-feature-planner/SKILL.md`

## Typical Tool Chain
- Tools observed: `Bash, Edit, Write`

## Standard Verification Checklist
1. Search Dev Brain before changes: `python scripts/dev_brain.py search "<topic>" --neighbors`
2. Validate relevant unit tests, i18n (`node scripts/i18n_extract.mjs --check`), or release gate.
3. Keep `dev/brain/brain_index.sqlite` synced (`python scripts/dev_brain.py reindex`) if modifying `dev/`.
