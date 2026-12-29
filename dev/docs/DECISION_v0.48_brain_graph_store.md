# Decision: The User Brain Moves to a Bundled SQLite Graph Store (v0.48)

- **Date:** 2026-12-28
- **Decided by:** the owner ("Plan it. Make sure the brain improvements are bundled within the app and that the migration happens easily for existing users.")
- **Recorded by:** planning agent
- **Reference design:** PM-OS Brain v3 (public: `github.com/feamando/brain`)
- **Plan:** [v0.48 v2](../plans/v0.48-brain-graph-store/v2.md) (supersedes [v1](../plans/v0.48-brain-graph-store/v1.md))

## 1. Context
In `0.7.12` the user Brain is a single `registry.yaml` (1.8 MB, about 1,700 entities on the owner's profile) plus one Markdown file per entity. Every write re-parses and rewrites the whole registry and rebuilds `BRAIN.md`, about 5 times per incoming email, under a per-instance lock. Several `SatzBrain` instances point at the same folder without coordinating. Relationships exist only in frontmatter, and mail's typed links end up as stringified Python dicts. Notes slow down right after unlock (cold encoder, plus queuing behind the mail backlog), and a note full of passport numbers was linked to "Movies to Watch" because the similarity floor is 0.18 and no sensitivity check exists.

## 2. Decision
1. **D1 Engine: stdlib SQLite.** `profiles/<id>/brain/brain_graph.sqlite` with WAL, FTS5 and JSON1, through Python's bundled `sqlite3`. No new package, native binary, service or network call.
   - **Rejected:** Kuzu, DuckDB, Neo4j, Chroma (HNSW). Each adds a native dependency or a service to the sidecar bundle and the Windows build, and the scale (10k to 100k entities) does not need them. Vectors live in a SQLite table and are searched with the numpy code Satz already has.
2. **D2 Source of truth: the store.** Markdown entity files stay as a human-readable, editable mirror in the PM-OS layout (frontmatter plus body). Edits made outside Satz are imported at the next unlock.
3. **D3 Compatibility mirrors.** `registry.yaml` is regenerated in the background (debounced, atomic, full `brain://registry/v2` shape) so a downgrade to `0.7.12`, old `.satzprofile` importers and existing tools keep working. `BRAIN.md` is regenerated in the background and never inside a write.
4. **D4 No `pmos-brain` dependency.** Same author and MIT-licensed, but it would be an extra dependency inside the bundled sidecar. The store schema maps one to one onto PM-OS Brain v3 fields (`$id`, `$type`, `$aliases`, `$tags`, `$relationships`, `$events`, ...), so a PM-OS export can be added later.
5. **D5 Migration: automatic, once, on first unlock after the update.** Shown as a required row in the unlock panel with a live count. Backup first (kept 30 days, newest always kept), full verification, atomic commit, automatic rollback on any failure with the legacy Brain left byte-identical, and a retry at the next unlock. No user action is needed.
6. **D6 Privacy by construction.** Entities and notes that match ID, passport, IBAN, card, secret or password patterns, sensitive topics, or that the user marks Private are never linked in Brain Connections, never sent to a cloud model and never written to `BRAIN.md`. They are used locally only on explicit user action. Detection stores reason codes, never the matched text.
7. **D7 Quick fixes ship first.** M0 ships as `0.7.13` on the current code, unflagged, before the store lands: store-lock hygiene (the main cause of slow notes is slow work done while holding the profile store lock: the home digest, notes reconcile, Brain search and news clustering), encoder warm-up after unlock, lock-wait instrumentation, raised connection thresholds, and sensitivity exclusions on every model path, including the chat notes path that sends note bodies directly.
8. **D8 Opt-in backend.** `SatzBrain(backend="store")` is used only for unlocked user profiles. The Dev Brain (`scripts/dev_brain.py`, git-tracked `dev/brain/registry.yaml`) and the locked Brain stay on the legacy backend.
9. **D9 Slugs.** Existing slugs never change. New entities get Unicode-aware slugs (today's ASCII-only `slugify` collapses every Cyrillic or CJK name into `entity`). Collapsed legacy entities are counted and reported, not split automatically.
10. **D10 Diagnostics without content.** Brain health is visible in `/health`, `/doctor`, the Settings diagnostics card and the bug-report context, and through an allowlisted set of telemetry events. All of it is counts, buckets and stable codes; no entity names, slugs, titles, paths or exception text, and the Brain files are never attached to a report.

11. **D11 PM-OS file shape (owner chose option A on 2026-12-28).** Entity files carry the PM-OS Brain v3 `$`-keys (`$id`, `$type`, `$status`, `$aliases`, `$tags`, `$confidence`, `$source`, typed `$relationships`) alongside today's keys. Files then read as PM-OS entities while `0.7.12` can still read them after a downgrade. The legacy keys can be dropped in a later release.

Added on 2026-12-28 after the plan reviews ([v2](../plans/v0.48-brain-graph-store/v2.md), "What changed from v1").

## 3. Consequences
- **Good:** single-row writes instead of a 1.8 MB rewrite; readers never wait for writers; a queryable typed graph; persisted proposals and embeddings; atomic files; one coordinated store per brain folder.
- **Cost:** a migration path to maintain and test (synthetic 2k and 10k Brains, injected failures), two mirrors kept in sync, and a schema version to manage from now on.
- **Risk:** Windows Python build missing FTS5, the `trigram` tokenizer or JSON1. Mitigation: the build fails in `prepare_sidecar_bundle._verify_staged_python`; at runtime a failed capability check keeps that profile on the legacy path.
- **Risk:** two sidecars on one profile (dev build plus installed app share the app data folder). Mitigation: a cross-process migration lock and `busy_timeout` on every connection.

## 4. Out of scope
Encryption at rest of Brain files (a separate initiative), a PM-OS export, multi-device sync, splitting legacy collapsed `entity` slugs, telemetry retention (a pre-existing gap: `telemetry.sqlite` and `events.jsonl` are never pruned).
