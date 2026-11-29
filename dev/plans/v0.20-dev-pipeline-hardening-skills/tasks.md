# Tasks: `v0.20-dev-pipeline-hardening-skills`

- **Plan:** [v1.md](v1.md)
- **Status:** Complete

## Checklist
- [x] Audit recent CI, `error_log.jsonl`, `auto_eval_cases.yaml`, `rule_candidates.json`, and `raw_events.sqlite` telemetry
- [x] Author plan `v1.md` and task checklist `tasks.md`
- [x] De-noise `behavior_eval_store.py`, `post_edit_brain_sync.py`, `stop_gate_check.py`, `agent_background_worker.py`, and prune historical noise in `error_log.jsonl` / `auto_eval_cases.yaml` / `rule_candidates.json`
- [x] Add `[redacted]` audit parity (`security_audit.py`), Windows `.sh` `chmod +x` hook, `py_compile` stop check, and `--tag` WIP-plan guard (`git_sync.py`)
- [x] Add `satz-llm-routing-eval`, `satz-privacy-telemetry`, and `satz-profile-portable-state` skills and update `roles.yaml` & `INSTRUCTIONS.md`
- [x] Add regression tests in `sidecar/test_dev_brain.py` and verify `test_dev_brain`, `security_audit`, and `dev_brain.py monitor && eval`
