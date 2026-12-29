# Execution prompt · v0.48 Brain Graph Store

Implement [v2.md](v2.md) (it supersedes v1.md) in `satz-browser` (Python sidecar `sidecar/`, Tauri 2, TS `src/`). Work
through [tasks.md](tasks.md) milestone by milestone in the order of v2 §2.9, M0 first; do not commit, push or tag.
Decision record: [DECISION_v0.48_brain_graph_store.md](../../docs/DECISION_v0.48_brain_graph_store.md).

1. Read skills `satz-profile-portable-state`, `satz-privacy-telemetry`, `satz-sidecar-models-boundary`,
   `satz-eval-auditor`, `satz-ui-design-i18n`, `satz-tools-safety-boundary`, `satz-cross-platform-shell`,
   `satz-dev-brain` under `dev/agents/skills/`. Run `python3 scripts/dev_brain.py search "satz brain registry" --neighbors`.
2. Read v2's "Objectives check" and "What changed from v1" tables first; each row names the code it rests on. M0's
   main fix for slow notes is store-lock hygiene (R19), not the graph store. Then read:
   - `sidecar/satz_brain.py` (whole file; `slugify`, `upsert_entity`, `_save_registry`, `list_entities`,
     `load_hot_entities`, `_get_encoder`, `get_encoder_nonblocking`, `_get_pii_scrub_rules`, proposals,
     `register_note_file`, `build_model_context_with_citations`);
   - `sidecar/satz_models.py`: `emit_unlock_progress`, `record_error`, `_refresh_active_profile_brain`,
     `_run_post_unlock_warmup`, `get_health`, `/doctor`, `/telemetry/bug-context`, the digest revision signature;
   - `sidecar/satz_telemetry.py` (`record`, `_scrub_value`, `build_bug_report_context`), `sidecar/satz_scheduler.py`;
   - `sidecar/satz_notes.py` (`get_connections`, `reconcile_from_disk`), `sidecar/satz_mail_pipeline.py` brain_link and
     `_note_budget_overrun`, `sidecar/satz_profile_bundle.py` (export, import, `_merge_brain_directory`),
     `sidecar/satz_passwords.py` (`atomic_write_text`, `_locked_brain`, `delete_profile`), `sidecar/satz_profile_context.py`,
     `sidecar/satz_sensitive.py`, `sidecar/satz_scrubber.py`;
   - `scripts/dev_brain.py` (must keep working on the legacy backend), `scripts/prepare_sidecar_bundle.py`
     `_verify_staged_python`, `.github/workflows/ci.yml` (unittest module list);
   - `src/unlock_panel.ts`, `src/feedback.ts`, `src/knowledge.ts` diagnostics card;
   - every `SatzBrain(` construction (`grep -rn "SatzBrain(" sidecar scripts`).
   Line numbers in v2 are from 2026-12-28; re-check them.
3. Rules:
   - stdlib `sqlite3` only, no new dependency; WAL, short `BEGIN IMMEDIATE` writes, `busy_timeout`, encoding outside any lock;
   - `backend="store"` only for unlocked user profiles; the Dev Brain and the locked Brain stay legacy; legacy `slugify` unchanged;
   - the migration runs outside `store_lock`, in the existing `brain` unlock row (no new step id);
   - every public `SatzBrain` signature and endpoint shape unchanged (additive only); record each intended output change and each ported private caller;
   - synthetic Brains only in tests and fixtures; the owner's real Brain is checked on a temporary copy, printing counts
     and timings only, never content;
   - never `eval` legacy relationship strings; strict literal parser only;
   - diagnostics carry counts, buckets and codes only: no names, slugs, titles, paths, matched text or `str(exc)` in
     telemetry, logs, `/health`, `/doctor` or bug reports; Brain events only from `BRAIN_TELEMETRY_EVENTS`;
   - UI: tokens only, no em or en dashes, every string in `src/i18n/catalog.ts`, RTL, light and dark.
4. Follow the plan's **Onboarding impact** section (v2 §5, verdict `none`): new profiles start on the graph store,
   existing ones migrate inside the `brain` unlock row; no first-run step changes. Run
   `python3 dev/agents/hooks/plan_onboarding_check.py --changed`. If M3 or M6 adds a Settings Brain section key, add the
   `sidecar/satz_tools/settings_surface.py` row and run `python3 scripts/settings_chat_coverage_check.py`.
5. Verify per milestone (exit checks in v2 §3):
   - `.venv/bin/python -m pytest sidecar -q`, and the CI form `python -m unittest sidecar.test_brain_store
     sidecar.test_brain_migration sidecar.test_brain_privacy sidecar.test_brain_connections sidecar.test_brain_observability
     sidecar.test_profile_transfer sidecar.test_telemetry sidecar.test_notes_v2_brain sidecar.test_evals_and_redteam
     sidecar.test_dev_brain` (add the new modules to `.github/workflows/ci.yml`);
   - `npm run build`, `node_modules/.bin/tsc --noEmit`, `node scripts/i18n_extract.mjs --check`, `python3 scripts/design_lint.py`;
   - `node scripts/unlock_panel_check.mjs`, `node scripts/design_probe.mjs --check-lock-screen --check-notes-editor`
     (plus the new `--check-brain`);
   - `python3 scripts/security_audit.py scan`, `python3 dev/agents/hooks/release_gate.py`;
   - Windows: standalone preview build with the capability check, profile delete after use, two-process migration lock.
6. Record decisions, deviations, ported callers and benchmark numbers (upsert, search, hot entities, connections,
   migration at 2k, 10k and the 50k smoke run, snapshot size, notes list after unlock, lock-wait p95) in
   `dev/versions/NOTES_v0.48.md`; root-cause lessons in `dev/agents/evals/error_log.jsonl`; then
   `python3 scripts/dev_brain.py reindex && python3 scripts/dev_brain.py monitor`.
