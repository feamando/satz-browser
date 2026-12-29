# Satz v0.48 notes (Brain graph store, M0 to M9)

Plan: [../plans/v0.48-brain-graph-store/v2.md](../plans/v0.48-brain-graph-store/v2.md) · tasks: [../plans/v0.48-brain-graph-store/tasks.md](../plans/v0.48-brain-graph-store/tasks.md) · decision: [../docs/DECISION_v0.48_brain_graph_store.md](../docs/DECISION_v0.48_brain_graph_store.md) · postmortems `err-notes-slow-after-unlock-store-lock` and `err-brain-connections-sensitive-linking` in `dev/agents/evals/error_log.jsonl`.

**Status:** M0 to M9 implemented and verified (tests on both backends, guard mode, UI checks and probes, benchmarks, and a migration of a temporary copy of the owner's real Brain). Not committed, not released; the version is still `0.7.12`. The owner asked on 2026-12-29 to finish all milestones before shipping `0.7.13`, so the whole of v0.48 (graph store on by default) ships together instead of M0 alone.

## M0: what changed

### Slow notes after unlock (objective O1, plan v2 R19)
- **Instrumented `store_lock`** (`sidecar/satz_lock_metrics.py`): a drop-in re-entrant lock that records the outermost wait and hold time per route label (`GET /notes/v2`, `POST /notes/:id`; ids, slugs and queries are never recorded) or thread name.
  - `/health` gains `perf.locks` (worst p95 waits, slow holders, guard violations).
  - Telemetry gains one counts-only `perf.lock_wait` event per lock and route every 5 minutes. **Deviation from the plan:** the plan named it `brain.lock_wait`; it is `perf.lock_wait` because `store_lock` is the profile store, not the Brain.
- **Guard:** encoder loads, registry parse (cache miss), registry save and the `BRAIN.md` rebuild call `assert_not_holding_guarded_locks`. Production counts violations (shown in `/health` and bug reports); `SATZ_LOCK_GUARD=1` raises. The notes, models, mail, news, evals and feed suites pass with the guard on.
- **Slow work moved out of `store_lock`:**
  - the Brain is opened after `store_lock` is released in `_refresh_active_profile_brain` (opening a new profile's Brain writes its registry and `BRAIN.md`; the v0.48 migration will run here);
  - `search_brain`: only SQL under the lock; ranking and encoding after it;
  - `get_digest`: Brain entities are read and sorted before the lock (a cache miss re-parses the whole registry);
  - `get_knowledge_summary`: the Brain summary is built before the lock;
  - notes `reconcile_from_disk`: files are read and parsed before the lock; Brain registration and removal happen after it.
- **Encoder never loads on request paths:**
  - new `SatzBrain.encoder_if_ready()` returns a loaded encoder or starts one background warm-up and returns `None`; it never resolves checkpoint paths (that verifies the shipped model, about 140 ms);
  - `get_encoder_nonblocking()` now has that behaviour too (before, it loaded synchronously whenever no other thread held the encoder lock);
  - used by notes search, Brain Connections, chat source scoring, `search_brain` and news search (`_get_news_encoder_and_tag(nonblocking=True)`); background mail and news indexing still load it;
  - the warm-up starts right after the Brain opens at unlock;
  - the module-level `satz_brain.get_encoder_nonblocking()` now exists, so `satz_profile_context.py` gets the encoder (its imports failed silently before).
- **Remaining under `store_lock`, recorded as follow-ups:** the digest's near-duplicate encoding of about 40 short candidate texts (the model is never loaded there any more); `Store.local_passages` scans up to 5,000 passages in Python.

### Passport note and sensitive content (objectives O2 and O2b, plan v2 R20)
- **Detector** `sidecar/satz_brain_sensitivity.py`: passport (EN, DE, RU, ES, FR, IT, NL, PT keywords, RU series format, MRZ), national and tax IDs, IBAN with checksum and per-country length, payment cards (Luhn, issuer prefix, keyword or grouping), secrets (from `satz_scrubber`), labelled passwords and PINs, and health topics. Reason codes only; a detector error counts as sensitive. About 1.4 ms per 10 KB.
  - Topic deviation: it reads the health and sexuality patterns from `satz_sensitive` directly instead of `classify_sensitive_topic`, which returns only the first category (banking is checked first, so "tax return" hid "biopsy").
- **Notes table:** additive columns `sensitive_reasons` and `low_info`, computed from the full note text on every save. Existing notes get them at the first unlock after the update, because reconcile re-upserts every note.
- **Brain Connections** (`satz_notes.get_connections`):
  - semantic similarity counts only from 0.45; between 0.45 and 0.62 it also needs a shared tag or a token overlap of 0.12 or more; token overlap alone links at 0.12 or more;
  - tokens are Unicode letters only (digits never create overlap; Cyrillic now tokenizes);
  - low-information notes get no semantic links; the hash fallback encoder is never used for semantic links;
  - sensitive notes are excluded as candidates, and a sensitive source note returns no related notes with `related_suppressed: "sensitive"`.
- **Model context:**
  - **chat notes path** (`_stream_chat_impl`, Notes origin or "notes" questions, including the recent-notes fallback): sensitive notes are skipped for every model;
  - **chat-pinned notes:** withheld for cloud models (`for_cloud=cloud_parsed is not None`; the parameter defaults to `True`), used for local models;
  - **Brain context** (`build_model_context_with_citations`): sensitive entities are skipped for every model;
  - **`BRAIN.md`:** sensitive entities are left out.
- Counters for withheld items are in `/health` `brain.sensitive_withheld` and the bug report.

### Observability and bug reports
- `/health` `brain`: encoder state (`cold`, `loading`, `ready`, `hash_fallback`, `failed`) with kind and load time, sensitive-withheld counts, mail `brain_link` timing (`mail_brain_link`) and the existing `budget_overrun_steps`.
- Bug report (`/telemetry/bug-context`): a Brain line, mail `brain_link` line, budget overruns, the five worst lock waits with holders, and guard violations. A test asserts the passport tokens, note title, note id and slug never appear.
- `record_error_code(scope, code, exc)`: records a stable code plus the exception class only; used for the digest Brain read and the notes reconcile warm-up.
- **Correction to plan v2 R21:** the mail pipeline reuses the active Brain for the active profile; it builds a new `SatzBrain` per message only for other profiles. The `brain_link` cost on the active profile is the upserts themselves (each a full registry rewrite on the legacy Brain).

## Verification
- `sidecar.test_brain_m0` (14 tests) and `sidecar.test_brain_privacy` (23 tests): OK. Both added to the CI module list in `.github/workflows/ci.yml`.
- CI module list plus `test_mail_time_window`, `test_bg_job_hardening`, `test_profile_context`, `test_feed_store_concurrency`: `Ran 433 tests in 262.498s`, `OK` (before the bug-report change; `test_telemetry` and `test_brain_m0` re-run after it: OK).
- Guard mode (`SATZ_LOCK_GUARD=1`) over notes, models, mail, bg jobs, evals, news and feed suites: 107 tests OK, zero violations.
- Baseline before the change: the same list passed except `test_dev_brain` (stale Dev Brain index from plan edits; cleared by reindex).

### Benchmark: notes right after unlock (`scripts/bench_notes_after_unlock.py`)
Synthetic profile: 1,700 Brain entities (590 KB registry; the owner's real registry is 1.8 MB), 300 notes. Two background threads run the home digest, a notes reconcile and Brain upserts in a loop while 30 notes list and 30 notes search calls are timed. Baseline is a detached `git worktree` of `HEAD` (`2f1f687`) with the same models. Single run each, macOS laptop.

| | Baseline (`HEAD`) | M0 |
|---|---|---|
| Notes list p50 | 398 ms | 7 ms |
| Notes list p95 | 642 ms | 277 ms |
| Notes list max | 1,759 ms | 408 ms |
| Notes search p50 | 20 ms | 36 ms |
| Notes search p95 | 475 ms | 71 ms |

The notes list p95 meets the plan's 300 ms target with little margin; the remaining waits are the digest's long `store_lock` block. The search p50 rises slightly because search now runs lexically until the encoder is warm instead of waiting for it.

## Not done in M0 (planned later)
- Settings UI (Brain line, Private toggle, pinned-note chip, notes-assist refusal): M3 and M6.
- The owner's real-profile check (a temporary copy; counts and timings only).
- Version bump to `0.7.13`, release gate, builds: on the owner's go.


## M1 to M9 (2026-12-29)

### M1 store (`sidecar/satz_brain_store.py`)
- Schema of plan v2 §2.1, stdlib `sqlite3` only: entities (`tier_base`, `pinned`, unique live `ref`), aliases (with display form), typed relationships, events, int8 vectors with scale, proposals, `entity_fts` (`unicode61`) and `entity_name_fts` (`trigram`, casefolded names; terms under 3 chars use alias prefix and a bounded `LIKE`).
- One writer per dir (`BEGIN IMMEDIATE`, `busy_timeout=5000`), thread-local WAL readers, `for_dir`/`close_dir`, `BrainLocked` after close, `DELETE` journal on remote drives, `quick_check`/`integrity_check` on short-lived connections (a long-lived reader reported false FTS5 checksum mismatches; normal search on long-lived readers was probed and sees new and updated rows immediately).
- Build gate: `scripts/prepare_sidecar_bundle.py` `_verify_staged_python` fails without SQLite 3.38+, FTS5 `unicode61`/`trigram`, JSON1, WAL or `yaml.CSafeLoader`.
- **Deviations:** FTS rowids are a hash of the slug (VACUUM-safe); extra indexes for `$item_key`, `$cluster_id`, account provider/email and `lower(ref)`.

### M2 store-backed `SatzBrain`
- `SatzBrain(backend=...)`: explicit argument, else `SATZ_BRAIN_BACKEND`, else legacy; locked Brains always legacy; the Dev Brain pins `backend="legacy"`.
- Every public method on the store; `upsert_entity` uses indexed lookups instead of registry scans, one transaction, atomic `.md` write with ownership check and normcase/NFC collision suffixes; no registry or `BRAIN.md` rewrite inside a write.
- `satz_brain_mapping.py`: pure legacy/row mapping; legacy stringified relationships parsed with an `ast` node allowlist (never eval); entity files carry the PM-OS v3 `$`-keys next to the legacy keys (D11 option A).
- Mirrors: `BRAIN.md` (2 s debounce, 10 s cap) and `registry.yaml` (60 s) regenerated by one maintenance thread per store, dirty flags in meta, `flush_mirrors(sync=True)` on lock, switch, close and post-unlock warm-up.
- External-edit scan with skip list and downgrade detection. **Fix found by the owner check:** files that already existed when the store was created (1,810 files for 1,693 registry entries on the owner's Brain: leftovers of deleted entries) are ignored (`orphan_ignored`), not resurrected; only files written after the migration are imported.
- Ported private callers: digest, evals, skills (`read_entity_file`), digest revision (`revision_signature()`), PII scrub cache on `write_counter`.

### M3 migration (`sidecar/satz_brain_migration.py`)
- Runs in `_open_profile_brain` at unlock, outside `store_lock`, inside the required Brain row (`brain_upgrade` events with counts; `unlock_panel.ts` shows "Upgrading your Brain (one time)" and "1,240 of 1,686").
- Preflight (capability, disk space), `.migrate.lock` (fcntl/msvcrt), backup with sha256 manifest (30 days, newest kept), build into `.migrating`, `.md`-scan fallback for an unparseable registry, verification (counts, names, types, summaries, attributes, relationship counts, `integrity_check`), atomic commit, rollback leaving the legacy files byte-identical, stop after 3 identical failures, corrupt-store recovery, restore.
- Support: `/brain/upgrade/status`, `/brain/upgrade/retry`, `/brain/upgrade/restore` (confirm required), `/brain/notice/ack`; `/health` `brain.migration`; one counts-only log line and an allowlisted `brain.migration` event (`BRAIN_TELEMETRY_EVENTS`).
- **Deviation:** "Restore previous Brain" stops automatic re-migration (re-running it at the next unlock would undo the user's choice); "Retry upgrade" re-enables it.

### M4 typed relationships
- Producers already pass typed data (`works_for`, `has_order`, `has_promotion`, `from_email_profile`, `sources`, `about`, `owned_by`); on the store they become rows resolved to slugs and queryable both ways (`get_relationships`, `GET /brain/entity/relationships?slug=`).
- Relationship auditor (`run_audit`, at most daily after the quiet window): unresolved and dangling targets, self-loops, duplicate edges, entities without a file, `quick_check`; `brain.integrity_audit` event and `/health` `brain.last_audit`.

### M5 persisted embeddings
- `entity_vectors` keyed by `vector_model_id` (encoder kind plus checkpoint identity; the hash fallback is never stored); backfill in batches of 64 after the quiet window within a CPU budget (about 10 s per minute on AC, 2 s on battery).
- **Defect found and fixed:** `load_hot_entities` (every chat turn) called the blocking `_get_encoder()` and embedded every uncached entity: about 1,700 encodes on the first chat after unlock. It now uses `encoder_if_ready()`, persisted vectors and at most 16 on-the-fly encodes; with vectors persisted only the query is encoded.
- Brain Connections vectors persisted in `satz_notes_vectors` (notes DB): the second call on the same notes encodes nothing (6 ms in the test).

### M6 privacy
- **Notes:** `private` flag in frontmatter and the notes table; "Make private" toggle and a "Private, not sent to cloud models" (or "Sensitive, ...") chip in the note header; connections off both ways with an explanation.
- **Entities:** Private toggle and "Not sensitive" override in the Brain view (`POST /brain/entity/privacy`), recorded as `privacy_change` events; `entity_withheld()` applies to `BRAIN.md`, Brain context and chat tools.
- **Paths covered:** chat notes retrieval (every model), chat-pinned notes (cloud withheld, local used), **chat tools `read_note`, `search_notes`, `search_brain`, `get_brain_entity`** (a path the plan missed; withheld for every model because a tool fetch is not an explicit user action), notes assist (cloud refused with `private_note_cloud`, sensitive `ask_all` sources dropped).
- **Red-team rule:** only `user/...` actors can clear privacy or set "Not sensitive"; mail, news, drives, skills and model-written Brain directives can only make entries more private.
- **Deviation:** the pinned-note chip lives in the note header next to "Pinned to chat"; chat itself just omits withheld notes.

### M7 portability (`.satzprofile`)
- Export: never packs `.backup-0.48-*` (a full Brain copy), state, lock or any `brain_graph.sqlite*`; adds a `brain_graph` snapshot (vectors stripped, sha256, mirror hash); over 24 MiB or over the 128 MiB cap it is left out with `brain_graph: "skipped_too_large"` (the Markdown mirrors still carry the data). **Deviation:** the plan said fail the export; skipping with an explicit flag loses only events beyond 12 and proposals.
- Import: snapshot plus store target merges rows (`BrainStore.merge_from`, newer wins at second precision, timestamps over now + 5 min clamped); snapshot into a fresh target installs it; old bundles use the file path plus scan; `.md` comparison uses `$updated` to the second.
- Follow-ups: soft deletions are not carried over; a merge into a legacy target with local data keeps the file path (the migration then runs at the next unlock).

### M8 post-unlock quiet window, calibration, benchmarks
- `post_unlock_quiet_until` (hand-off + 10 s, `SATZ_POST_UNLOCK_QUIET_S`) gates mail backlog processing (incl. Brain linking), drives sync, the news-to-Brain pass, bookmark indexing, proposal mining, the audit and the vector backfill; user actions never wait.
- Calibration (`scripts/calibrate_connections.py`, `sidecar/fixtures/connections_fixture.json`, test `sidecar.test_brain_connections`): Planck similarities between unrelated notes often exceed 0.6, so semantic similarity alone now links only from 0.80; below that it needs a shared tag or token overlap of 0.06. Precision 0.93, recall 0.68, zero links to number-only or sensitive notes (M0's 0.62 gave precision 0.53). The fixture is 22 synthetic notes.

| Store benchmark (`scripts/bench_brain_store.py`, macOS laptop) | 2,000 | 10,000 | Target |
|---|---|---|---|
| Upsert p95 through `SatzBrain` incl. `.md` | 2.1 ms | 2.6 ms | under 10 ms |
| Hot entities p95, persisted vectors | 27 ms | 76 ms | under 80 ms |
| Entity search p95 | 30 ms | 95 ms | none (follow-up) |
| Vector backfill | 1.9 s | 8.6 s | background |
| Migration from generated legacy Brain | 2.2 s | 12.1 s | under 3 s / 15 s |
| Bundle snapshot, no vectors | 4.0 MiB | 19.2 MiB | 24 MiB member limit |

### Owner check (temporary copy of the real Brain, counts only, copy deleted)
- 1,693 entities, 3,469 relationships, 0 relationship parse rejects, 14 sensitive, 1 collapsed `entity` slug, 106 shared files split; migration 2.8 s (target 3 s); libyaml present.
- First external-edit scan after the fix: 1,577 unchanged, 0 imported, 217 pre-existing orphan files ignored; audit: 0 dangling targets, 0 duplicate edges, 31 self-loops, 1,452 unresolved targets (email profiles and source domains with no entity), `quick_check` ok.
- The real profile folder was not modified (no store, backup or state files created).

### M9 rollout
- `brain.graph_store` is on by default (`BRAIN_GRAPH_STORE_DEFAULT = True`; `SATZ_BRAIN_GRAPH_STORE=0` is the kill switch: the legacy path then reads the current mirrors).
- Docs: `dev/docs/SYSTEM_OVERVIEW.md`, `dev/docs/PLATFORMS.md`, `README.md` (storage and privacy rows).
- UI: unlock row, post-hand-off notice with "Report a problem", Brain line plus "Retry upgrade" / "Restore previous Brain" in the Settings "Diagnostics and telemetry" card. **Deviation:** no new Settings section (Settings has no Brain section; a new one would need a settings-chat surface), so the settings-chat coverage gate is unchanged.

### Process notes
- Project hooks now call `"$CLAUDE_PROJECT_DIR/dev/agents/hooks/hook_runner.mjs"`; relative paths failed whenever a tool's working directory moved into `sidecar/` (postmortem `err-hooks-relative-path-cwd`).

### Windows fixes after the first `v0.7.13` tag (2026-12-29)
The first `v0.7.13` tag's Windows CI failed and the release was not published (`publish-release` skipped):
- **Every migration rolled back on Windows** (`exception:OSError`): the commit step fsynced a read-only descriptor (EBADF on Windows). Now fsync uses a writable handle and the rename retries briefly.
- **`.migrating` left behind after a failed build on Windows:** `_build` did not close its store when it raised; it now always closes before the cleanup.
- **Bundle snapshot install had the same read-only fsync** (`satz_profile_bundle._install_brain_snapshot`), so on Windows imports fell back to the file path and lost history; it now uses the same helpers. `TestWindowsFsyncSemantics` re-runs the install and merge flows under the Windows fsync rule on every platform.
- **Migration time budget on CI:** 2,000 entities took 7.7 s and then 13.2 s on the same shared Windows runner image (the whole Windows suite took 27 minutes on the slow run), so wall-clock budgets on CI only guard against pathological slowdowns (10x the plan budget); the plan budget is measured on a user machine (2.2 s here, 2.8 s on the owner's real Brain). Windows user machines may be slower than macOS for the one-time migration; the unlock row shows a live count throughout.
- **Server-busy 503 lost on Windows** (`WinError 10053`): the busy path now half-closes and drains the client's request before closing.
- **Dev Brain index** listed the untracked `docs/design/mobile/index.html`; re-indexed without the other session's mobile files.
- Regression test `test_windows_semantics_fsync_needs_write_handle_and_failed_build_closes_store` simulates the Windows fsync rule; it fails on the old code and passes on the fix. Postmortem `err-windows-migration-fsync-and-leak`.
