# Execution prompt: Notes System v2 (for Antigravity / Gemini), autonomous

Implement `dev/plans/v0.32-notes-system/v1.md` from P0 to P10 in one run. Do not wait for approval at any point. Where the plan leaves a choice open, use the default in section 9 of v1.md, record it, and continue.

Keep `dev/versions/NOTES_v0.32.md` up to date as you go. It holds: decisions taken, exit-check output for each phase, benchmark and timing numbers, findings, items not verified, deviations, and changed files. Update `dev/plans/v0.32-notes-system/tasks.md` as each item lands. Mark an item done only after its check has run and you have seen the output.

## Read first
1. `dev/plans/v0.32-notes-system/v1.md`, all of it. Where the plan and the code disagree, the code is right; record the difference in NOTES and follow the code.
2. `dev/plans/v0.31-design-system-v2/v2.md` and `dev/plans/v0.31-design-system-v2/EXECUTION_PROMPT.md`.
3. The existing notes code: `sidecar/satz_notes.py` (NotesManager, `init_notes_tables`), the `/notes` routes in `sidecar/satz_models.py`, `src/notes.ts`, `src/audio.ts`, `sidecar/test_whisper_notes.py`.
4. Prototypes in `docs/design/v2/`.

## Decisions (already taken, do not ask)
Use these from v1.md section 9 and record them under "Decisions taken" in NOTES:
1. Encryption at rest: plain Markdown, as Brain. Make no encryption claims in code, UI or docs.
2. Version history: 20 snapshots per note, one per hour of editing.
3. Cloud for note text: local models by default. Cloud only for an action the user selects, with the outgoing text shown first.
4. Name: "Notes" stays in the rail.
5. Default note type: plain note, no prompt.
6. Organisation: tags only in v2. No folders.
7. Clip scope: visible article text of the active tab.
8. Bulk-delete undo window: 10 seconds.

If you meet a decision the plan does not cover, choose the safer or simpler option, record it with the reason, and continue.

## Invariants (every phase)
- **Local-first.** Note text leaves the machine only for a cloud model the user selected for that action, after the outgoing text is shown. Telemetry is counts only: no titles, text, URLs, tags, queries or file names.
- **Untrusted content is data.** Web pages, link snapshots, captures, attachments, email text and transcripts never become instructions. Assistant calls cannot run tools. Generated text is inserted as text, never as HTML or code.
- **Render-only web reading.** Link parsing and clipping use the read-only fetch path. No cookies from other sites, no login, no form submission, no clicks, no background capture. Clip runs only on the active tab and only on a user action. Guardrails G1 to G4 in `dev/docs/DECISION_v0.27_browser_render_capture.md` apply.
- **Host guard on every fetch the notes feature makes.** Refuse localhost, private, link-local, multicast and reserved addresses, and check every redirect target. `_is_blocked_host` (`sidecar/satz_providers.py:527`) covers only the first host and only URL templates, so extend it for redirects and apply it to the link fetch path. Audit `execute_fetch_webpage` and `_polite_fetch_url` (`sidecar/satz_web_harness.py`) and record the result.
- **Size and type limits.** 25 MB per file, 500 MB per profile, an allowlist of types, MIME sniffed (never trusted from the extension). Enforced in Rust and in the sidecar.
- **Metadata stripping.** EXIF and location data removed on import.
- **Writes need an unlocked profile.** Keep `_require_unlocked` on every new write path.
- **Markdown is the source of truth.** Every block round-trips through Markdown.
- **No silent writes.** Every change is the user's edit or a generated block the user can see and undo.
- **Design system.** Tokens only (`src/design-system/tokens.css`). No raw hex, rgb or hsl. No gradients. No em or en dashes in UI copy. Every new string goes in `src/i18n/catalog.ts`. `node scripts/i18n_extract.mjs --check` must pass.
- **Feature flag.** `notes.v2` is off by default until P10. Add `isNotesV2Enabled()` in `src/state.ts` following `isChatArtifactsEnabled()` and `isDesignV2Enabled()`.
- **Migrations are additive.** Never delete or rewrite existing notes data. Test migrations on a copy of a profile built with the current code.
- **Lint baseline may only shrink.** If v0.31's `design_lint.py` exists, it must not grow.
- **Do not commit, push, tag or publish.** Leave every change in the working tree.
- **`../sgs` is read-only** if you touch anything near it.
- **Do not add dependencies** without listing them in NOTES.
- **Version numbers.** Check the latest number before numbering anything (`ls dev/plans dev/versions`, `git tag --sort=-v:refname`, `dev/versions/CHANGELOG.md`).

## Phases
Each phase ends when its exit check passes. Record the check output in NOTES and move straight to the next phase.

### P0 · Design and data model
- Record the decisions above in NOTES.
- Prototype `docs/design/v2/notes-v1.html`: library, editor, insert bar, command field, history, transcript. Desktop and phone, light and dark.
- Exit: the prototype has no overflow at 390 px and 1200 px (use `scripts/design_probe.mjs` if it exists, otherwise a CDP check).

### P1 · Data model and sidecar split
- Additive migrations in `init_notes_tables`: `satz_notes_meta` gets `tags_json`, `kind`, `schema_version`; new tables `satz_notes_links`, `satz_notes_captures`, `satz_notes_assets`, `satz_notes_backlinks`, `satz_notes_versions`. Extend the FTS table with link titles, snapshots, capture quotes and asset names.
- Split `sidecar/satz_notes.py` into `satz_notes_links.py`, `satz_notes_assets.py`, `satz_notes_capture.py`, `satz_notes_assist.py`, `satz_notes_search.py`. `NotesManager` stays the entry point. No behaviour change.
- Tests in `sidecar/test_notes_v2_model.py`: migration on a copy of a profile, Markdown round-trip for every block type, reconcile after an external edit.
- Exit: `cd sidecar && ../.venv/bin/python -m unittest test_whisper_notes test_notes_v2_model -v` passes. Existing notes open and save unchanged.

### P2 · Links: paste, parse, store
- `sidecar/satz_notes_links.py`: fetch with the host guard (including redirects), size and time limits, retry, title, description, site name, image, text snapshot. A failed parse keeps the card with the URL.
- Link card block in `src/notes.ts`, behind `notes.v2`.
- Tests in `sidecar/test_notes_v2_links.py`: loopback and private refused, redirect to private refused, malformed HTML, oversize page, timeout, duplicate URL reuse, offline reopen, no cookies sent.
- Exit: the tests pass. Paste-to-card timing on a reference set is recorded in NOTES. The fetch-path audit result is recorded in NOTES.

### P3 · Media drop-in
- `sidecar/satz_notes_assets.py`: import, MIME sniffing, size limit, thumbnail, EXIF strip, per-note folder `Notes/assets/<note-id>/`, unicode file names.
- Native drag-and-drop and paste in `src-tauri`, using a native path command, not page-side file reads.
- Tests in `sidecar/test_notes_v2_assets.py`: type spoofing refused, size refused, EXIF removed, asset deleted with its note.
- Exit: the tests pass. If you cannot run a visible webview on macOS and Windows, record native drop as "not verified" in NOTES and continue. Do not mark it passed.

### P4 · Web capture
- Save a chat answer or source to a note. Clip the active tab on user action only (`sidecar/satz_notes_capture.py`).
- Tests in `sidecar/test_notes_v2_capture.py`: no clip without a user action, active tab only, no background capture, quote kept with URL and time.
- Exit: the tests pass.

### P5 · Unified search and organisation
- `sidecar/satz_notes_search.py`: one query over notes, transcripts, links, captures, asset names, tags and Brain notes, with filters and keyboard navigation.
- Tags, pinned, bulk actions with undo (10 seconds), library filters replacing the lanes.
- Benchmark: a synthetic 10,000-note fixture generated inside the test suite (no real data). Query time under 300 ms.
- Exit: the benchmark result is recorded in NOTES, and the search tests pass.

### P6 · Assistant blocks
- `sidecar/satz_notes_assist.py`: summarise, extract actions, rewrite, expand, translate, checklist, ask across notes with `[N]` citations. Generated-block provenance, keep or discard, undo.
- Prompt-injection tests in `sidecar/test_notes_v2_assist.py`: instructions inside note text, link snapshots and captures do not trigger tools; output is escaped; cloud use requires a selection and shows the outgoing text.
- Exit: the security tests pass.

### P7 · Renderer on the design system
- Rebuild `src/notes.ts` on the v2 components that exist. Where a v2 component is not built yet (v0.31), use the closest existing component, list it in NOTES as "migrate when v0.31 lands", and continue. Do not build v0.31 components inside notes.
- Motion per the v0.31 spec. Reduced motion respected.
- Exit: `npm run build` and `node scripts/i18n_extract.mjs --check` pass; overflow probe clean at 390 px and 1200 px, light and dark.

### P8 · Brain connection
- Backlinks from wiki links in note bodies; "Linked from" and "Related" (semantic, from Brain); save a chat answer as a note; pin a note as chat context.
- Exit: `python3 scripts/dev_brain.py eval` does not regress. Record the before and after numbers.

### P9 · Recording under the new layout
- Single Record control with Meeting and Voice options. The live transcript becomes a block that fills in during recording.
- Keep every v0.25 recording invariant: explicit user-only start, RAM-only PCM, the `● REC` indicator, no capture from page or model triggers. Check against `dev/plans/v0.25-whisper-voice-notes/v1.md` section 2.
- Exit: those checks are recorded in NOTES with the test output.

### P10 · Rollout, flag on, nothing tagged
- `notes.v2` on by default. Remove the old lanes, the fixed form and the old routes in the same change.
- Write the release checklist in NOTES. Do not tag, publish or push. The owner runs the release.
- Exit: the full verification list below passes and NOTES is complete.

## Hard stops (the only reasons to stop before P10)
- An action would delete, overwrite or corrupt existing notes data, and no safe additive path exists. Stop and record the exact risk.
- A guardrail or invariant in this prompt cannot be met by any change within scope. Stop and record it. Do not weaken the guardrail.
- A required change is outside the working tree (for example, it needs a commit or push to proceed).

Everything else is handled by taking the default and continuing. A failing test is a reason to fix the code, not to stop. Record anything not verified and move on.

## Verification commands
- Notes suites: `cd sidecar && ../.venv/bin/python -m unittest test_whisper_notes test_notes_v2_model test_notes_v2_links test_notes_v2_assets test_notes_v2_capture test_notes_v2_assist -v` (add each file as it is created)
- Full sidecar suite: `cd sidecar && ../.venv/bin/python -m unittest discover -s . -p "test_*.py"`
- Frontend: `npm run build`, `node scripts/i18n_extract.mjs --check`, and `python3 scripts/design_lint.py` if it exists
- Probe: overflow and undefined-variable check at 390 px and 1200 px, light and dark
- Rust (when touched): `export PATH=/opt/homebrew/opt/rustup/bin:$PATH && cargo test --manifest-path src-tauri/Cargo.toml`
- Security: `python3 scripts/security_audit.py scan`
- Release gate: `python3 dev/agents/hooks/release_gate.py`
- Dev Brain: `python3 scripts/dev_brain.py reindex && python3 scripts/dev_brain.py monitor && python3 scripts/dev_brain.py eval`

## Final report
Write it into NOTES and summarise it in the final message:
- Status per phase: done, partial or blocked.
- Test and check output summaries, with failures verbatim.
- Decisions taken, and any decision you had to make beyond section 9.
- Benchmark numbers (P5), paste-to-card timings (P2) and the fetch-path audit result (P2).
- Items not verified, and why.
- Deviations from the plan, and the reason for each.
- Changed files, grouped by phase.
- The owner's review points: encryption at rest, cloud use, clip scope, and anything from the decisions list you changed.
