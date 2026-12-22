# Execution prompt: WYSIWYG Notes Body Editor v0.38 (for Antigravity / Gemini), autonomous

> Owner note: start this run only after the current v0.37 run has finished, so two agents never edit the tree at the same time.

Implement `dev/plans/v0.38-notes-wysiwyg/v1.md` from M0b to M6 in one run. Do not ask questions and do not wait for approval at any point. Where the plan leaves a choice open, use the decisions below, record them, and continue.

Create `dev/versions/NOTES_v0.38.md` at the start and keep it current. It holds: decisions taken, exit-check output per milestone, fidelity corpus results, bundle size, performance numbers, findings, items not verified, deviations and changed files. Update `dev/plans/v0.38-notes-wysiwyg/tasks.md` as each item lands. Mark an item done only after its check has run and you have seen the output.

## Read first
1. `dev/plans/v0.38-notes-wysiwyg/v1.md`, all of it. Where the plan and the code disagree, the code is right: record the difference in NOTES and follow the code.
2. `dev/agents/INSTRUCTIONS.md` (all invariants, including 6), `dev/agents/core_dev_flows.md`, and the skills `satz-ui-design-i18n`, `satz-feature-planner`, `satz-eval-auditor`.
3. `dev/plans/v0.32-notes-system/v1.md` and `dev/versions/NOTES_v0.32.md` (Notes v2 model and invariants), `dev/plans/v0.31-design-system-v2/v2.md`, `docs/design/COMPONENTS.yaml`, `docs/design/v2/notes-v1.html`.
4. Existing code:
   - `src/notes_v2.ts`, all of it, especially:
     - `renderNotesV2View`
     - `triggerSave` / `scheduleV2Save` / `buildUpdatedBlocksFromDetail`
     - the `/` slash hack and the `data-nv2-insert` handlers
     - `handleLinkParse`, media paste/drop, `data-nv2-wikilink`
     - the external-edit banner, history restore
   - `src/notes.ts`, `src/state.ts` (feature-flag helpers, `notesAvailableTags`), `src/keys.ts`, `src/api.ts` notes calls.
   - `sidecar/satz_notes.py`: `_parse_frontmatter_and_body`, the block render functions, `extract_inline_tags`, `extract_wiki_links`, `_INLINE_TAG_RE`, `_WIKI_LINK_RE`.
   - `sidecar/test_notes_v2_*.py`, `scripts/design_probe.mjs`, `vite.config.*`, `package.json`.
5. Run `python3 scripts/dev_brain.py search "notes editor markdown body textarea" --neighbors` and read what it returns.

## The working tree is not clean
The tree holds uncommitted work from earlier runs and the owner. Build on top of it:
- Never revert, stash, reset, checkout or reformat existing changes.
- Do not change version numbers in `package.json`, `src-tauri/Cargo.toml` or `src-tauri/tauri.conf.json`.
- Do not edit existing `CHANGELOG.md` entries.
- Do not touch `security-private/`, and never write security-vulnerability details anywhere (INSTRUCTIONS.md invariant 6).

## Decisions (already taken, do not ask)
Record these under "Decisions taken" in NOTES:
1. **Editing style:** true WYSIWYG on Tiptap (ProseMirror), parsing and serialising with `markdown-it` + `prosemirror-markdown`.
2. **Tables and dividers:** inline in the body as GFM. Existing structured `table` / `divider` blocks keep rendering as cards; no automatic migration. The insert bar's Table and Divider insert into the body.
3. **Raw Markdown:** a Rich/Markdown toggle in `.nv2-meta-bar`, remembered in `localStorage` key `satz.notes.editorMode` (every access in try/catch, default Rich).
4. **`Mod+K` inside the editor:** inserts or edits a link. The editor handles the event and stops propagation. Outside the editor the global shortcut is unchanged.
5. **Remote images in the body:** a placeholder showing the host with a "Load image" button, never loaded automatically. Local note assets render as today.
6. **Code blocks:** no syntax highlighting in v1. The language info string is kept and round-trips.
7. **Toolbar headings:** H1 to H3. H4 to H6 still parse, render and round-trip.
8. **Feature flag:** `notes.wysiwyg`, `isNotesWysiwygEnabled()` in `src/state.ts` following the existing flag helpers. Off until M6, then on.
9. **Dependencies:** pin exact versions (no `^` or `~`), all Tiptap packages from the same version, each released at least 2 weeks ago. Load them only in a lazy chunk (`src/notes_editor/`, dynamic `import()`). Added size must be 180 KB gzipped or less. List every package, version, license and size in NOTES.
10. **Security policy:** if `src-tauri/tauri.conf.json` already has a non-null `csp`, the editor must pass under it. If it is still `null`, run the probe with this target policy injected and require zero violations:
    `default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' https: data: blob:; connect-src 'self' ipc: http://ipc.localhost http://127.0.0.1:*; frame-src 'self' satzmail:; object-src 'none'; base-uri 'none'`
    Do not change `tauri.conf.json` in this run.

If you meet a decision the plan does not cover, choose the option that changes the user's notes least and keeps existing behavior, record it with the reason, and continue.

## Invariants (every milestone)
- **No silent rewrites.** Opening a note, focusing it, selecting, scrolling, re-rendering, switching Rich/Markdown or toggling the flag never triggers a save or changes a file. The probe asserts zero save requests for these actions.
- **Byte-exact round-trip.** `serialize(parse(md)) === md` for every corpus fixture. A single-block edit changes only that block's bytes. Line endings (LF or CRLF), blank-line separators, list markers, emphasis markers, fence style and heading style are preserved.
- **Lossless fallback.** Unsupported syntax becomes `md_block` / `md_inline` atoms holding the exact source. Nothing is dropped.
- **Server contract.** `notes_body` stays Markdown. `#tags` and `[[wikilinks]]` are never escaped. Editor-detected tags and links equal the Python `extract_inline_tags` / `extract_wiki_links` output on the shared fixtures. No sidecar storage or API change.
- **Existing behavior kept.** All of these must keep working, routed through `notesEditorApi` where they write the body:
  - autosave cadence, auto-title
  - the `/` insert items, link cards from bare-URL paste, media paste and drop (native drop path flow)
  - capture tab, assist, action items, transcript
  - history restore, external-edit Reload
  - tag filter, wikilink jump, Brain panel, phone pane toggle, recording strip
- **Safety:**
  - No `innerHTML` or `insertAdjacentHTML` with note content anywhere in `src/notes_editor/`.
  - Link schemes are limited to `http`, `https`, `mailto` and internal note links.
  - Pasted HTML is reduced to the schema (no `script`, `style`, event attributes, `iframe`, `object` or remote `img`).
  - No network request on hover.
- **Startup unaffected.** The editor chunk is not in the main bundle. Verify with the Vite build output and record the chunk sizes.
- **Load failure fallback.** If the chunk fails to load, the textarea stays editable and the status pill reads "Basic editor".
- **Design system.** Tokens only (`src/design-system/tokens.css`). No raw hex, rgb or hsl. No gradients. No em or en dashes in UI copy. Every string goes in `src/i18n/catalog.ts` under `notes.editor.*`, and `node scripts/i18n_extract.mjs --check` must pass. New components (`.nv2-editor`, `.nv2-editor-format-bar`, `.nv2-editor-bubble`, `.nv2-slash-menu`, `.nv2-chip-wikilink`, `.nv2-chip-tag`, `.nv2-md-block`, `.nv2-editor-mode-toggle`, `.nv2-remote-img`) are registered in `docs/design/COMPONENTS.yaml`. `scripts/design_lint_baseline.json` may only shrink. Respect `prefers-reduced-motion`, RTL (`dir="auto"` per block) and the 390 px phone layout.
- **Tests on copies only.** Never read or write real user notes in the app data directory. Fixtures are generated inside the test suite or under `scripts/fixtures/notes_editor/`, with invented content only.
- **Do not commit, push, tag or publish.** Leave every change in the working tree.
- **`../sgs` is read-only.**

## Milestones
Each milestone ends when its exit check passes. Record the check output in NOTES and move straight to the next.

### M0b · Prototype
- `docs/design/v2/notes-wysiwyg-v1.html` contains:
  - the format bar, selection toolbar and slash menu (body items plus existing inserts);
  - wikilink and tag chips (including an unknown-wikilink dashed chip);
  - an inline table with row/column controls;
  - a Markdown block chip, the remote-image placeholder and the Rich/Markdown toggle;
  - the phone "Aa" sheet.
- Light and dark, LTR and RTL.
- Exit: `scripts/design_probe.mjs` (or a CDP check) shows no overflow at 390 px and 1200 px, light and dark.

### M1 · Markdown core
- `src/notes_editor/schema.ts` and `src/notes_editor/markdown.ts` (pure, Node-runnable): parser, Satz inline nodes, style memory, block source preservation, minimal escaping, plus the `parseNoteMarkdown` / `serializeNoteDoc` / `isRoundTripIdentical` / `insertMarkdownSnippet` API.
- `scripts/notes_editor_check.mjs` with at least 80 fixtures, covering every edge case listed in v1.md section 4.1. Generate the "shapes Satz writes today" fixtures by running `sidecar/satz_notes.py` render paths in a temporary profile.
- Write the shared tag/wikilink fixture JSON in `scripts/fixtures/notes_editor/`, consumed by both the Node check and a new Python test.
- Exit:
  - `node scripts/notes_editor_check.mjs` reports 100% byte-exact round-trip, 100% single-block edit locality, tag/wikilink parity, and the pasted-HTML sanitisation fixtures clean.
  - `SATZ_MEMORY_KEYRING=1 .venv/bin/python -m unittest sidecar.test_notes_v2_model -v` passes, including the new parity and save/reload tests.

### M2 · Integration behind `notes.wysiwyg`
- `src/notes_editor/editor.ts`:
  - `#nv2-body-slot` with a persistent editor root re-attached after every `renderNotesV2View`;
  - lifecycle per `note_id`;
  - lazy load with a read-only textarea placeholder and the "Basic editor" fallback;
  - save on `docChanged` only, through `triggerSave` / `scheduleV2Save`;
  - `notesEditorApi`, with "Link note", history restore and external-edit Reload moved onto it (string fallbacks kept);
  - the Rich/Markdown toggle and the Markdown-block hint.
- Exit:
  - `npm run build` passes, and the editor code is in a separate chunk (record sizes).
  - With the flag on, the probe confirms: zero save requests on open, focus, selection, toggle and re-render; typing saves; selection and undo survive a forced library re-render; Reload replaces content.

### M3 · Formatting UX
- Input rules, keyboard shortcuts (with the `src/keys.ts` audit table in NOTES), selection toolbar, format bar (phone sheet), and the slash menu merged with the Insert button.
- Inline tables and dividers; the link popover with the scheme allowlist and open-in-tab; wikilink and tag chips with pickers and click behavior.
- Exit: `node scripts/design_probe.mjs --check-notes-editor` (add the mode) passes for:
  - each input rule and shortcut;
  - the slash menu, both body items and existing insert handlers;
  - table insert, edit, Tab navigation, row/column add and remove, alignment;
  - link create, edit, and rejection of a `javascript:` URL;
  - the wikilink picker and jump, the unknown-wikilink create offer;
  - the tag picker and filter;
  - Rich/Markdown toggle content identical.

### M4 · Paste, drop, copy
- Implement the v1.md section 2.5 table, the remote-image placeholder and copy-out (Markdown `text/plain` + schema `text/html`).
- Exit:
  - Probe cases pass: bare URL creates a link card; URL over a selection creates a link; Markdown text is parsed; pasted HTML fixtures from Docs, Word, a news article and a web table are sanitised; a file paste goes through the asset flow.
  - Zero `securitypolicyviolation` events under the policy from decision 10.

### M5 · Accessibility, i18n, layout, performance
- Roles, labels, roving tabindex, `dir="auto"`, RTL mirroring, reduced motion, component registration, `notes.editor.*` strings.
- Exit:
  - The probe passes at 390 px and 1200 px, light and dark, LTR and RTL, with no overflow.
  - A 20,000-word note opens in under 150 ms after the chunk loads, and typing latency p95 is under 16 ms (record numbers).
  - i18n check, design lint and the components registry pass.

### M6 · Verification and rollout
- `notes.wysiwyg` on by default.
- Run the full verification list below.
- Complete NOTES with the release checklist and the owner's manual checks (v1.md section 4.3), recorded as "owner to run".
- Do not tag, publish or push.
- Exit: the full verification list passes and NOTES is complete.

## Hard stops (the only reasons to stop before M6)
- Byte-exact round-trip or single-block locality cannot reach 100% on the corpus with any design within scope. Stop, record the failing fixtures and the closest result, and leave the flag off.
- A change would rewrite, corrupt or lose existing note content, and no safe path exists. Stop and record the exact risk.
- A required change is outside the working tree (commit, push, CI).

Everything else is handled by taking the default and continuing. A failing test is a reason to fix the code, not to stop. Record anything not verified and move on.

## Verification commands (macOS paths; use `.venv\Scripts\python.exe` on Windows)
- **Editor core:** `node scripts/notes_editor_check.mjs`
- **Notes suites:**
  ```
  SATZ_MEMORY_KEYRING=1 SATZ_DISABLE_AUTO_NEWS_SYNC=1 .venv/bin/python -m unittest \
    sidecar.test_notes_v2_model sidecar.test_notes_v2_links sidecar.test_notes_v2_assets \
    sidecar.test_notes_v2_capture sidecar.test_notes_v2_assist sidecar.test_notes_v2_search \
    sidecar.test_notes_v2_brain sidecar.test_whisper_notes -v
  ```
- **Full sidecar suite:** the list in `dev/agents/core_dev_flows.md`
- **Frontend:** `npm run build`, `node scripts/i18n_extract.mjs --check`, `python3 scripts/design_lint.py`, `python3 scripts/validate_components_registry.py`
- **Probes:** `node scripts/design_probe.mjs --check-notes-editor`, plus every existing mode the script supports (it must still pass)
- **Rust (only if touched):** `export PATH=/opt/homebrew/opt/rustup/bin:$PATH && cargo test --manifest-path src-tauri/Cargo.toml`
- **Security scan:** `python3 scripts/security_audit.py scan --mode all`
- **Release gate:** `python3 dev/agents/hooks/release_gate.py`
- **Dev Brain:** `python3 scripts/dev_brain.py reindex && python3 scripts/dev_brain.py monitor && python3 scripts/dev_brain.py eval --min-mrr 0.80 --min-recall5 0.90`

## Final report
Write it into NOTES and summarise it in the final message:
- Status per milestone: done, partial or blocked.
- Fidelity corpus: fixture count, round-trip and locality pass rates, and any `md_block` fallbacks (which syntax).
- Bundle: main chunk before and after, editor chunk size gzipped, packages with versions and licenses.
- Performance: open time and typing p95 on the 20k-word note.
- Shortcut audit table and any conflicts resolved.
- Test and check output summaries, with failures verbatim.
- Decisions taken, and any decision you made beyond the list above.
- Items not verified, and why (expected: the owner's manual checks on macOS and Windows).
- Deviations from the plan, and the reason for each.
- Changed files, grouped by milestone, kept separate from earlier uncommitted work.
- Owner review points: the `Mod+K` override in the editor, remote-image placeholder behavior, the Rich/Markdown default, and any syntax that falls back to Markdown blocks.
