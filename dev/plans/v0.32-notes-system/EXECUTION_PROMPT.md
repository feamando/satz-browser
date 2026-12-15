# Execution prompt: Notes System v2 (for Antigravity / Gemini)

Implement `dev/plans/v0.32-notes-system/v1.md` in phase order, starting with the gate below. Update `dev/plans/v0.32-notes-system/tasks.md` as each item lands. Mark an item done only after its check has run and you have seen the output.

Read first, in this order:
1. `dev/plans/v0.32-notes-system/v1.md`, all of it, including section 10 (review log). Where the plan and the code disagree, the code wins and you report the difference.
2. `dev/plans/v0.31-design-system-v2/v2.md` and `dev/plans/v0.31-design-system-v2/EXECUTION_PROMPT.md`. Notes uses the v2 design system.
3. The existing notes code: `sidecar/satz_notes.py` (NotesManager, schema in `init_notes_tables`, routes in `satz_models.py` around `/notes`), `src/notes.ts`, `src/audio.ts`, and `sidecar/test_whisper_notes.py`.
4. Prototypes: `docs/design/v2/` (atoms, molecules, organisms).

## Gate 0: owner decisions (must pass before P1)

Section 9 of v1.md has eight open questions. Encryption at rest (question 1, section 5.6) is required before P1 because it changes the storage format.

- Look for a `## Decisions` heading in v1.md that records an answer to each question.
- If any answer is missing, do only P0: prototype `docs/design/v2/notes-v1.html` (library, editor, insert bar, command field, history, transcript; desktop and phone; light and dark). Then stop and report which questions are unanswered.
- Do not choose the encryption option yourself. Do not build any encryption before it is decided.

## Invariants (strictly enforced in every phase)

- **Local-first.** Note text leaves the machine only for a cloud model the user selected for that specific action, after the outgoing text is shown. Telemetry is counts only: no titles, text, URLs, tags, queries or file names.
- **Untrusted content is data.** Web pages, link snapshots, captures, attachments, email text and transcripts never become instructions. Assistant calls cannot run tools. Generated text is inserted as text, never as HTML or code.
- **Render-only web reading.** Link parsing and clipping use the read-only fetch path. No cookies from other sites, no login, no form submission, no clicks, no background captures. Clip works only on the active tab and only on a user action. Guardrails G1 to G4 from `dev/docs/DECISION_v0.27_browser_render_capture.md` apply.
- **Host guard on every fetch the notes feature makes.** Refuse localhost, private, link-local, multicast and reserved addresses, and check every redirect target. Reuse `_is_blocked_host` (`sidecar/satz_providers.py:527`) and extend it for redirects. Do not rely on it for the page-fetch path until you have verified that path.
- **Size and type limits.** 25 MB per file, 500 MB per profile, an allowlist of types, MIME sniffed (never trusted from the extension). Limits enforced in both Rust and the sidecar.
- **Metadata stripping.** EXIF and location data removed from images on import.
- **Writes need an unlocked profile.** Keep the `_require_unlocked` guard on every new write path.
- **Markdown is the source of truth.** Every block round-trips through Markdown. Notes stay readable outside the app.
- **No silent writes.** Every change is the user's edit or a generated block the user can see and undo.
- **Design system.** Tokens only (`src/design-system/tokens.css`). No raw hex, rgb or hsl. No gradients. No em or en dashes in UI copy. Every new string goes in `src/i18n/catalog.ts`. `node scripts/i18n_extract.mjs --check` must pass.
- **Feature flag.** `notes.v2` stays off by default until P10. Add `isNotesV2Enabled()` in `src/state.ts` following `isChatArtifactsEnabled()` and `isDesignV2Enabled()`.
- **Do not commit or push.** Leave all changes in the working tree.
- **`../sgs` is read-only** if you touch anything near it.
- **Do not add dependencies** without noting them in the phase report.
- **Do not rename or delete existing notes data.** Migrations are additive. Existing notes must open and save unchanged.
- **Version numbers.** Check the latest number before numbering anything (`ls dev/plans dev/versions`, `git tag --sort=-v:refname`, `dev/versions/CHANGELOG.md`). The plan is v0.32; any release number is set at P10 under the same rule.

## Stage order and stop points

Each phase ends with a stop and a report. Do not start the next phase until the owner approves the previous one. Stop earlier if you hit a stop condition.

### P0 · Design and data model (gate, prototype only)
- Gate 0 above.
- Prototype `docs/design/v2/notes-v1.html`.
- Stop. Owner approves layout, block model and decisions.

### P1 · Data model and sidecar split
- Additive migrations in `init_notes_tables`: `satz_notes_meta` gets `tags_json`, `kind`, `schema_version`; new tables `satz_notes_links`, `satz_notes_captures`, `satz_notes_assets`, `satz_notes_backlinks`, `satz_notes_versions`. Extend the FTS table with link titles, snapshots, capture quotes and asset names.
- Split `sidecar/satz_notes.py` into `satz_notes_links.py`, `satz_notes_assets.py`, `satz_notes_capture.py`, `satz_notes_assist.py`, `satz_notes_search.py`. `NotesManager` stays the public entry point. No behaviour change in this phase.
- Tests (new file `sidecar/test_notes_v2_model.py`): migration on a copy of an existing profile, Markdown round-trip for every block type, reconcile after an external edit, existing `test_whisper_notes.py` still passes.
- Check: `cd sidecar && ../.venv/bin/python -m unittest test_whisper_notes test_notes_v2_model -v`
- Stop. Owner approves the schema.

### P2 · Links: paste, parse, store
- `sidecar/satz_notes_links.py`: fetch with the host guard (including redirects), size and time limits, retry, title, description, site name, image, text snapshot. Failed parse keeps the card with the URL.
- Audit `execute_fetch_webpage` and `_polite_fetch_url` (`sidecar/satz_web_harness.py`). Record in NOTES whether they refuse private and loopback hosts and redirects. If they do not, record it as a finding and do not change their behaviour in this phase unless the owner approves.
- Link card block in `src/notes.ts` behind `notes.v2`.
- Tests (`sidecar/test_notes_v2_links.py`): loopback and private refused, redirect to private refused, malformed HTML, oversize page, timeout, duplicate URL reuse, offline reopen, no cookies sent.
- Check: the suite above; paste to card under 3 seconds on the reference set (list the set in NOTES).
- Stop. Owner approves.

### P3 · Media drop-in
- `sidecar/satz_notes_assets.py`: import, MIME sniff, size limit, thumbnail, EXIF strip, per-note folder `Notes/assets/<note-id>/`. Unicode file names.
- Native drag-and-drop and paste in `src-tauri`. Use a native path command, not page-side file reads.
- Tests (`sidecar/test_notes_v2_assets.py`): type spoofing refused, size refused, EXIF removed, asset deleted with its note, unicode names.
- Stop. Owner approves. If you cannot run a visible webview on macOS and Windows, report native drop as not verified.

### P4 · Web capture
- Save a chat answer or source to a note. Clip the active tab on user action only (`sidecar/satz_notes_capture.py`).
- Tests (`sidecar/test_notes_v2_capture.py`): clip refused without a user action, active tab only, no background capture, quote kept with URL and time.
- Stop. Owner approves the clip action and source-line format.

### P5 · Unified search and organisation
- `sidecar/satz_notes_search.py`: one query over notes, transcripts, links, captures, asset names, tags and Brain notes. Filters and keyboard navigation.
- Tags, pinned, bulk actions with undo (window per owner's decision), library filters that replace the lanes.
- Benchmark: generate a synthetic 10,000-note fixture in the test suite (no real user data). Query time under 300 ms. Record the number in NOTES.
- Stop. Owner approves the library.

### P6 · Assistant blocks
- `sidecar/satz_notes_assist.py`: summarize, extract actions, rewrite, expand, translate, checklist, ask across notes with `[N]` citations. Generated-block provenance, keep or discard, undo.
- Prompt-injection tests (`sidecar/test_notes_v2_assist.py`): instructions inside note text, link snapshots and captures do not trigger tools; output is escaped; cloud use requires a selection and shows the outgoing text.
- Stop. Owner approves the action list and wording. Security tests must pass before the stop.

### P7 · Renderer on the design system
- Rebuild `src/notes.ts` on v2 components: library (sidebar row molecule), editor blocks, insert bar, command field, history and transcript disclosures (`src/design-system/disclosure.ts`). No new classes outside the v0.31 registry.
- Motion per the v0.31 spec (`dev/plans/v0.31-design-system-v2/v2.md` section 5). Reduced motion respected.
- Checks: `npm run build`; `node scripts/i18n_extract.mjs --check`; `python3 scripts/design_lint.py` (from v0.31 P1); overflow probe at 390 px and 1200 px, light and dark.
- If v0.31 P1 to P3 are not yet done, stop before P7 and report it. Do not build the v2 components inside notes.
- Stop. Owner signs off the screen.

### P8 · Brain connection
- Backlinks from wiki links in note bodies; "Linked from" and "Related" (semantic, from Brain); save a chat answer as a note; pin a note as chat context.
- Check: `python3 scripts/dev_brain.py eval` does not regress.
- Stop. Owner approves.

### P9 · Recording under the new layout
- Single Record control with Meeting and Voice options. Live transcript becomes a block that fills in during recording.
- Keep every v0.25 recording invariant: explicit user-only start, RAM-only PCM, the `● REC` indicator, and no capture from page or model triggers. Check against `dev/plans/v0.25-whisper-voice-notes/v1.md` section 2.
- Stop. Owner approves.

### P10 · Rollout and cleanup
- `notes.v2` on by default after owner review. Remove the old lanes, fixed form and old routes in the same release. Release through `dev/agents/release_management.md` with `dev/versions/NOTES_<version>.md`.
- Stop. Owner approves the release.

## Verification commands
- Notes suites: `cd sidecar && ../.venv/bin/python -m unittest test_whisper_notes test_notes_v2_model test_notes_v2_links test_notes_v2_assets test_notes_v2_capture test_notes_v2_assist -v` (add each file as it is created)
- Full sidecar suite: `cd sidecar && ../.venv/bin/python -m unittest discover -s . -p "test_*.py"`
- Frontend: `npm run build`, `node scripts/i18n_extract.mjs --check`, `python3 scripts/design_lint.py`
- Probe: overflow and undefined-variable probe at 390 px and 1200 px, light and dark (`scripts/design_probe.mjs`)
- Rust (when touched): `export PATH=/opt/homebrew/opt/rustup/bin:$PATH && cargo test --manifest-path src-tauri/Cargo.toml`
- Security: `python3 scripts/security_audit.py scan`
- Release gate: `python3 dev/agents/hooks/release_gate.py`
- Dev Brain: `python3 scripts/dev_brain.py reindex && python3 scripts/dev_brain.py monitor && python3 scripts/dev_brain.py eval`

## Stop and report (do not push through) if
- Gate 0 is not passed, and you are asked to build beyond P0;
- a host-guard or redirect gap is found in a path you need, and the owner has not approved a fix;
- an encryption option is needed that the owner has not chosen;
- a migration would change or lose existing notes;
- you cannot run a visible webview to check drag-drop, paste or clip. Report it as not verified; do not mark it passed;
- a guardrail conflicts with the code.

## Final report (per phase)
- Status per tasks item: done, partial or blocked.
- Test and check output summaries, with failures verbatim.
- Probe output and screenshot results.
- Benchmark numbers (P5) and paste-to-card timings (P2).
- Findings from the fetch-path audit (P2).
- Anything not verified, and why.
- Deviations from the plan, and the reason for each.
- Changed files, grouped by phase.
