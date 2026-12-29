# v0.48 Brain Graph Store: tasks

- **Plan:** [v2.md](v2.md) (supersedes [v1.md](v1.md)) · **Decision:** [DECISION_v0.48_brain_graph_store.md](../../docs/DECISION_v0.48_brain_graph_store.md) · **Execution prompt:** [EXECUTION_PROMPT.md](EXECUTION_PROMPT.md)
- **Status:** Implemented M0 to M9, verification complete, not committed or released (plan approved 2026-12-28; v2 review the same day; numbered at release on the `0.7.x` line)
- **Order:** M0 alone; M1 → M2 → M3 → M7; M2 → M4; M1 → M5; M0 + M2 → M6; M0 → M8; all → M9 (v2 §2.9)

## Checklist
- [x] Design & plan approval (`v1.md`, decision record)
- [x] v2 review: dependencies, corner cases, monitoring, observability, bug reporting (R1 to R18)
- [x] v2 objectives check (O1 to O6; R19 to R22)
- [x] Owner confirmed D11 option A on 2026-12-28 (PM-OS `$`-keys alongside legacy keys in entity files)
- [x] **M0 quick fixes (shippable alone, unflagged)**: implemented and verified 2026-12-28, not committed or released (details and numbers in `dev/versions/NOTES_v0.48.md`)
  - [x] Instrumented `store_lock` (`satz_lock_metrics.py`): per-route wait and hold stats, `/health` `perf.locks`, `perf.lock_wait` every 5 min (renamed from `brain.lock_wait`, see NOTES)
  - [x] Store-lock hygiene (v2 R19) in `get_digest` (Brain prefetch), `search_brain`, `get_knowledge_summary`, notes `reconcile_from_disk`, Brain open at unlock, notes search; `SATZ_LOCK_GUARD=1` guard (107 tests, zero violations). `recluster_and_rank` needed no change (it encodes between its lock blocks); `hybrid_search_articles` now uses the non-blocking encoder
  - [x] Sensitive-note filter on the chat notes path, chat-pinned notes (cloud only), Brain context and `BRAIN.md` (v2 R20)
  - [x] `brain_link` upsert timing in `/health` (R21 corrected: the active profile reuses the runtime Brain)
  - [x] Encoder warm-up right after the Brain opens; `encoder_if_ready()` on request paths; `/health` `brain.encoder`
  - [x] Connections thresholds (0.45 floor, evidence below 0.62, Unicode letter tokens, low-information rule, no semantic links under the hash encoder, sensitive notes excluded both ways)
  - [x] Sensitivity detector `satz_brain_sensitivity.py`; notes columns `sensitive_reasons`, `low_info`
  - [x] `get_encoder_nonblocking` fixed (method never loads; module-level function for `satz_profile_context.py`)
  - [x] Mail `budget_overrun_steps` and `brain_link` timing in `/health`; `record_error_code`; Brain section in the bug report
  - [x] Tests `test_brain_m0.py` (14) and `test_brain_privacy.py` (23), both in the CI list; benchmark `scripts/bench_notes_after_unlock.py` (notes list p95 642 to 277 ms)
  - [ ] Follow-ups: digest near-duplicate encoding still under `store_lock` (small batch); `Store.local_passages` Python scan under the lock; owner's real-profile check; version bump and release on the owner's go
- [x] **M1 store:** schema (v2 §2.1: `tier_base`/`pinned`, unique `ref`, int8 `scale`, two FTS tables incl. `trigram`, `write_counter`); writer lock, thread-local readers, `busy_timeout`, `for_dir`/`close_dir`, `BrainLocked`; journal-mode safety on remote drives; `quick_check` at open; build-time check in `prepare_sidecar_bundle._verify_staged_python` (FTS5, trigram, JSON1, WAL, SQLite 3.38+, `CSafeLoader`); runtime capability check; new modules added to the `ci.yml` unittest list; `sidecar/test_brain_store.py`
- [x] **M2 API on the store:** `SatzBrain(backend="store")`; PM-OS `$`-keys in entity files (D11); Dev Brain stays legacy; atomic `.md` with ownership check and normcase/NFC collisions; maintenance worker with dirty-flag mirrors flushed at start, unlock, lock and switch; external-edit scan with skip list (`Notes/versions`, `Notes/assets`, backups, tmp, `.trash`, `note_id` files); downgrade detection via `mirror_registry_sha256`; `iter_entities` / `count_entities`; ported private callers (`_load_registry`, `_parse_entity_file`, `_encoder`, digest signature); PII scrub cache on `write_counter`; note-slug conflict rule; `slugify_unicode` for new entities; existing Brain tests and `test_dev_brain` green; upsert p95 under 10 ms at 10k
- [x] **M3 migration:** in the unlock worker, outside `store_lock`, generation-checked; existing `brain` row with "Upgrading your Brain (one time)" and count; preflight (disk, capability); `.migrate.lock`; backup with manifest and pruning; strict literal parser; `.md`-scan fallback for an unparseable registry; anomaly counts (collapsed slugs, shared refs, duplicate aliases); verify incl. `integrity_check`; commit; rollback reports `done` plus `notice_pending`; retry policy (stop after 3 identical failures); corrupt-store recovery; Settings > Brain line, "Retry upgrade", "Restore previous Brain"; `/health`, `/doctor` and bug-report Brain block; post-hand-off notice with "Report a problem"; `test_brain_migration.py` and `test_brain_observability.py`; owner's Brain on a temp copy under 3 s (counts and timings only)
- [x] **M4 typed relationships end to end:** mail, contacts, news and drives write typed rows; `get_relationships`; `/brain/entity/<slug>/relationships`; auditor in the maintenance worker (orphans, missing inverses, duplicates, shared refs); `integrity_audit` event
- [x] **M5 persisted embeddings:** `model_id` with checkpoint sha, hash fallback never stored; backfill with power budgets; `load_hot_entities` and connections on cached vectors; connections p95 under 60 ms, hot entities p95 under 80 ms at 10k
- [x] **M6 privacy on the store:** `sensitive` / `private` / `sensitive_override` with events, plus the same flags on the notes table; notes-assist refusal for cloud models on private notes; Private toggle (notes header, Brain view); pinned-note chip; enforcement across chat, news, notes assist, feed and Settings chat; red-team note; i18n strings; `--check-brain` probe
- [x] **M7 portability:** `brain_graph` snapshot via online backup with vectors emptied; exclusions (live db, `-wal`, `-shm`, `.migrating`, `.corrupt-*`, backups, lock); loud failure over 24 MiB; clock-skew clamp; row-level merge into a live store through `BrainStore`; old ↔ new bundles; `test_profile_transfer` extended
- [x] **M8 post-unlock quiet gate and perf:** `post_unlock_quiet_until` checked by mail backlog linking, drives, bookmark loop, history maintenance and news-to-Brain; thresholds calibrated; benchmarks recorded
- [x] **M9 rollout:** `brain.graph_store` on by default; `SYSTEM_OVERVIEW`, `PLATFORMS`, README Brain bullet; support note on reading the bug-report Brain section; settings-chat coverage row if a Brain section key was added
- [x] Onboarding impact confirmed (`none`; `python3 dev/agents/hooks/plan_onboarding_check.py --changed`)
- [ ] Cross-platform build & smoke verification (macOS and Windows standalone previews; Windows: capability check, `close_dir` before profile delete, migration lock)
- [x] Release notes in `dev/versions/NOTES_v0.48.md` with all benchmark numbers and every ported caller; postmortems in `dev/agents/evals/error_log.jsonl`
- [ ] Security scan, release gate, Dev Brain `reindex && monitor && eval`
- [x] Owner checks (temporary copy, counts only; see NOTES): real-Brain migration on the owner's machine, passport-style note gets no links, notes list fast right after unlock, bug-report preview shows the Brain section with no content
- [ ] Follow-ups recorded (not in scope): split legacy collapsed `entity` slugs; telemetry retention

- [ ] Remaining follow-ups (recorded in NOTES_v0.48.md): entity search p95 95 ms at 10k; soft deletions not carried in bundle merges; merge into a legacy target with local data keeps the file path; digest near-duplicate encoding under `store_lock`; `Store.local_passages` scan under the lock; splitting legacy collapsed `entity` slugs; telemetry retention
