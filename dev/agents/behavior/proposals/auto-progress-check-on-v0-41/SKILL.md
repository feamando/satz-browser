---
name: auto-progress-check-on-v0-41
description: >-
  Workflow skill synthesized from 18 structured developer session(s) covering topic 'auto-progress-check-on-v0-41'.
---

# Synthesized Workflow: `auto-progress-check-on-v0-41`

- **Captured:** 2026-12-27T03:34:41Z
- **Evidence Count:** 18 prompt(s) across 1 session(s)
- **Status:** Proposal (Pending Review)

## Topic Keywords
- Keywords: `11_settings_card, 11_settings_coverage, 20-minute, 44_browser_search_capture, agent, agents, all, animation, api, are`

## Frequently Touched Files / Scopes
- `README.md`
- `dev/agents/INSTRUCTIONS.md`
- `dev/agents/core_dev_flows.md`
- `dev/agents/hooks/README.md`
- `dev/agents/hooks/pre_commit_dev_sync.py`
- `dev/agents/hooks/pre_invocation_context.py`
- `dev/agents/hooks/release_gate.py`
- `dev/agents/hooks/session_start_context.py`

## Typical Tool Chain
- Tools observed: `Bash, Edit, Write`

## Standard Verification Checklist
1. Search Dev Brain before changes: `python scripts/dev_brain.py search "<topic>" --neighbors`
2. Validate relevant unit tests, i18n (`node scripts/i18n_extract.mjs --check`), or release gate.
3. Keep `dev/brain/brain_index.sqlite` synced (`python scripts/dev_brain.py reindex`) if modifying `dev/`.
