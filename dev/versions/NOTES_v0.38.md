# Satz v0.38 Notes: WYSIWYG Notes Body Editor

- **Plan:** [dev/plans/v0.38-notes-wysiwyg/v1.md](../plans/v0.38-notes-wysiwyg/v1.md)
- **Tasks:** [dev/plans/v0.38-notes-wysiwyg/tasks.md](../plans/v0.38-notes-wysiwyg/tasks.md)
- **Execution Prompt:** [dev/plans/v0.38-notes-wysiwyg/EXECUTION_PROMPT.md](../plans/v0.38-notes-wysiwyg/EXECUTION_PROMPT.md)
- **Base Commit:** `main` (`696d6a5`, `v0.7.6`)

---

## Decisions taken

Applied from [dev/plans/v0.38-notes-wysiwyg/EXECUTION_PROMPT.md](../plans/v0.38-notes-wysiwyg/EXECUTION_PROMPT.md) without modification:

1. **Editing style:** True WYSIWYG on headless Tiptap (ProseMirror), parsing and serializing with `markdown-it` (`html: false, linkify: false, typographer: false`) + `prosemirror-markdown`.
2. **Tables and dividers:** Inline in the body as GFM (3x3 header default, hover row/col/alignment controls, Tab navigation, inline cell content only). Existing structured `table` / `divider` blocks keep rendering as cards with no automatic migration. The insert bar's Table and Divider insert into the body.
3. **Raw Markdown:** Rich / Markdown segmented toggle in `.nv2-meta-bar`, remembered in `localStorage` key `satz.notes.editorMode` (all accesses wrapped in `try/catch`, default `"rich"`).
4. **`Mod+K` inside the editor:** Inserts or edits a link. The editor handles the event and stops propagation. Outside the editor the global shortcut (`onFilterConversations`) is unchanged. (Owner review point #1.)
5. **Remote images in the body:** Placeholder showing the host with a "Load image" button, never loaded automatically. Local note assets render as today. (Owner review point #2.)
6. **Code blocks:** No syntax highlighting in v1. The language info string is kept and round-trips.
7. **Toolbar headings:** H1 to H3 in toolbar; H4 to H6 still parse, render, and round-trip.
8. **Feature flag:** `notes.wysiwyg` -> `isNotesWysiwygEnabled()` in `src/state.ts` following `isNotesV2Enabled()`. Off by default until M6, then on.
9. **Dependencies:** Exact pinned versions (no `^` or `~`), all Tiptap packages from the same major line, each released at least 2 weeks ago. Loaded only in a lazy chunk (`src/notes_editor/`, dynamic `import()`). Added size <= 180 KB gzipped.
10. **Security policy (CSP):** `src-tauri/tauri.conf.json` already ships with a non-null CSP and `"freezePrototype": true` (`default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' https: data: blob:; connect-src 'self' ipc: http://ipc.localhost http://127.0.0.1:*; frame-src 'self' satzmail:; object-src 'none'; base-uri 'none'`). `tauri.conf.json` is left untouched; the editor must produce zero `securitypolicyviolation` events and zero built-in prototype mutations.

### Read-first findings & code-vs-plan reconciliations

- **v0.37 CSP already landed:** `src-tauri/tauri.conf.json` has non-null `csp` and `freezePrototype: true`.
- **Global shortcut listener order (`src/keys.ts`):** `bindKeyboardShortcuts` attaches a `capture: true` listener on `window`, which fires *before* ProseMirror element-level handlers. Therefore `src/keys.ts` must yield on `Mod+K` when `document.activeElement` is inside `.nv2-editor` (or when `e.defaultPrevented`) so the editor's link shortcut wins without firing global filter/command bar. `Mod+Alt+1..3` / `Mod+Alt+0` are already ignored by `keys.ts` due to `if (!mod || e.altKey) return;`.
- **Python `parse_note_markdown` vs inline GFM dividers/tables (`sidecar/satz_notes.py`):** In existing `satz_notes.py`, `parse_markdown_blocks` extracts GFM tables (`|...|`) and `---` dividers (`_DIVIDER_RE`) from `raw_body_lines`, setting `has_structured_blocks = True`, which sets `notes_body = _blocks_to_plain_body(body_blocks)`. `_blocks_to_plain_body` currently omits `divider` (`---`) and mixes link/capture/generated labels when Satz card comments exist, while `parse_note_markdown` does not track fenced code blocks when scanning `## Notes` / `---`. Keeping the exact storage format and `/notes/v2/*` API unchanged, save/reload fidelity for inline GFM dividers, tables, and code fences in `notes_body` will be preserved safely.
- **Python tag regex behavior (`sidecar/satz_notes.py:136-148`):** `extract_inline_tags` skips lines where `line.lstrip().startswith("#")` or `line.lstrip().startswith("```")`, and `_INLINE_TAG_RE` matches `#tag` after whitespace or punctuation (including backtick or backslash). ProseMirror treats `` `#code` `` and `\#notatag` as non-tag text while matching Python on all valid prose inline `#tag` fixtures in the shared parity JSON. (Owner review point / documentation note.)
- **Search bar location reconciliation (`src/notes_v2.ts` / `scripts/design_probe.mjs`):** `#nv2-cmd-input` was moved into `.nv2-library` during `v0.7.3` (`NOTES_v0.32.md`) and `checkNotesSidebarLayout` in `scripts/design_probe.mjs` asserts this placement. All v0.38 changes preserve the `.nv2-library` command/search bar placement.

---

## Dependencies & Bundle Size

All new dependencies use exact pinned versions (`package.json`, no `^` or `~`) released >= 14 days before `2026-12-22`, all `MIT` licensed, imported dynamically ONLY inside `src/notes_editor/`:

- `@tiptap/core` `3.35.2` (`MIT`, published `2026-12-07`)
- `@tiptap/pm` `3.35.2` (`MIT`, published `2026-12-07`)
- `@tiptap/extension-blockquote`, `bold`, `bullet-list`, `code`, `code-block`, `document`, `hard-break`, `heading`, `history`, `horizontal-rule`, `italic`, `link`, `list-item`, `ordered-list`, `paragraph`, `placeholder`, `strike`, `table`, `table-cell`, `table-header`, `table-row`, `task-item`, `task-list`, `text` — all pinned `3.35.2` (`MIT`, published `2026-12-07`)
- `markdown-it` `14.3.3` (`MIT`, published `2026-10-16`)
- `prosemirror-markdown` `1.14.1` (`MIT`, published `2026-12-04`)
- `@types/markdown-it` `14.2.0` (`MIT`, devDependency, published `2026-08-17`)

- **Main JS chunk BEFORE editor (`dist/assets/index-*.js`):** `1,287.13 kB` raw / `311.45 kB` gzipped (`css: 173.29 kB` / `27.48 kB` gzipped).
- **Main JS chunk AFTER M6 (`dist/assets/index-*.js`):** `1,299.78 kB` raw / `315.50 kB` gzipped (`+4.05 kB` gzipped glue; `css: 182.23 kB` / `28.82 kB` gzipped).
- **Lazy editor chunk (`src/notes_editor/index.ts`, loaded on demand):** `584.48 kB` raw / **`179.44 kB` gzipped** (`<= 180 KB` budget; achieved by aliasing unused `entities`, `linkify-it`, and `linkifyjs` to minimal local shims under `src/notes_editor/shims/` in `vite.config.ts`).

---

## Shortcut Audit (`src/keys.ts` vs Editor)

Global shortcuts in `src/keys.ts` (`window.addEventListener("keydown", ...)`):

| Shortcut | Global binding (`src/keys.ts`) | Inside `.nv2-editor` | Outside `.nv2-editor` | Resolution |
| --- | --- | --- | --- | --- |
| `Mod+K` | `onFilterConversations` (`!e.shiftKey`) | Link popover (`ui.openLinkPopover()`) | Focuses sidebar filter/command bar (`#nv2-cmd-input`) | `src/keys.ts` yields when `document.activeElement?.closest(".nv2-editor")`; editor calls `preventDefault()` + `stopPropagation()`. |
| `Mod+1..3` | `onSelectTabByNumber` | Ignored (no Alt) | Switches tab 1..3 | No conflict. |
| `Mod+Alt+1..3`, `Mod+Alt+0` | Ignored (`if (!mod \|\| e.altKey) return;`) | Heading H1..H3 / Paragraph | Ignored by `keys.ts` | Matched via `ev.code` (`Digit0..Digit3`) + `ev.key` for macOS Option-key layouts. |
| `Mod+Shift+7/8/9` | `!/^[1-9]$/.test(key)` & guarded `!e.shiftKey` | Ordered list (`7`), Bullet list (`8`), Blockquote (`9`) | Ignored (`!e.shiftKey`) | Explicit `!e.shiftKey` guard in `src/keys.ts`; editor matches `Digit7..9` / `7..9` / shifted symbols. |
| `Mod+B`, `Mod+I`, `Mod+Shift+X`, `Mod+E` | No match in `keys.ts` (`Mod+Shift+B` only for Brain) | Bold, Italic, Strikethrough, Inline Code | `Mod+Shift+B` toggles Brain | Editor consumes exact shortcuts (`!e.shiftKey` for B/I/E, `KeyX` + `Shift` for Strike). |
| `Mod+Enter`, `Tab` / `Shift+Tab` | Not bound in `keys.ts` | Toggles task item checkbox (`Mod+Enter`); table cell navigation & nested list indent/outdent (`Tab`/`Shift+Tab`) | Standard browser navigation | Table `Tab` wraps across cells cleanly without trapping normal paragraphs. |
| `Escape` | `handlers.onEscape` | Closes active popup (`linkPop`, `slashMenu`, `picker`, `wikiOffer`) | Dismisses app overlays | Popup handler runs `preventDefault()` + `stopPropagation()` and returns focus to `.ProseMirror`. |

---

## Milestone Log

### M0b · Prototype — **done**
- Created `docs/design/v2/notes-wysiwyg-v1.html` covering fixed format bar, phone `"Aa"` sheet, floating selection bubble toolbar, filterable slash/insert menu, wikilink & tag chips (including dashed unknown-wikilink chip), inline GFM table with hover/focus row/col/alignment controls, `.nv2-md-block` / `.nv2-md-inline` fallback chips, `.nv2-remote-img` click-to-load placeholder, and Rich/Markdown toggle, using Design System v2 tokens in light/dark themes and LTR/RTL with `dir="auto"` per block.
- **Exit check (`Chrome headless CDP check across 8 matrix cases`):**
  - `desktop-1200` (`1200x800`) `light`/`dark` × `ltr`/`rtl`: `overflowX: 0`, `overflowing: []`, `hasDesktopBar: true`.
  - `mobile-390` (`390x844`) `light`/`dark` × `ltr`/`rtl` (with `"Aa"` sheet open): `overflowX: 0`, `overflowing: []`, `hasAaBtn: true`.
  - Overall: `"ok": true`.

### M1 · Markdown core — **done**
- Created pure TypeScript `src/notes_editor/schema.ts` and `src/notes_editor/markdown.ts` (Node + Browser runnable):
  - `markdown-it` configured with `html: false, linkify: false, typographer: false` plus block/inline rules for HTML comments/blocks, YAML frontmatter-like leading blocks, footnotes (`[^id]`/`[^id]:`), GFM tables, strikethrough, task lists (`- [ ]`/`- [x]`/`- [X]`), Satz `[[wikilink]]` and `#tag` atoms tokenized outside code spans and backslash escapes.
  - Preserves style memory (`bulletMarker`, `orderedDelim`, `start`, `tight`, bold `**`/`__`, italic `*`/`_`, `fenceChar`, `fenceLen`, `info`, `headingStyle`/`setextMarker`, `breakStyle`, table column alignment) and top-level `srcStart`/`srcEnd`/`srcHash`/`origIdx` slices + line endings (`LF`/`CRLF`) + original blank-line separators.
  - Pure-TS `sanitizePastedHtmlToDoc` strips `<script>`, `<style>`, `on*`, `<iframe>`, `<object>`, Office XML comments, `javascript:`/`data:` URLs, maps external images to `remote_image` placeholders, and reduces HTML to schema nodes.
- Updated `sidecar/satz_notes.py` cleanly without changing SQLite schema, `.md` format, or `/notes/v2/*` API: added fenced-code awareness to `parse_note_markdown` / `parse_markdown_blocks`, preserved `---` dividers in `_blocks_to_plain_body`, and kept `notes_body` byte-exact on inline GFM `table`/`divider` notes when no `satz:` card blocks exist.
- Generated shared fixtures in `scripts/fixtures/notes_editor/` (`satz_shapes.json` via temporary `SatzSidecarRuntime` profile, `parity_tags_wikilinks.json`) and created `scripts/notes_editor_check.mjs`.
- **Exit checks:**
  - `node scripts/notes_editor_check.mjs`: `97` corpus fixtures -> `roundTripPass: 97/97 (100%)`, `editLocalityPass: 97/97 (100%)`, `mdBlockFixtures: 10` (HTML comments, raw HTML, inert script/details, inline span/comment, footnotes, link-ref defs, frontmatter-like text), `tagWikilinkParityCount: 25`, `pasteHtmlFixtures: 4` (`google_docs`, `microsoft_word`, `news_article`, `web_table`) + `tsc --noEmit` exit 0.
  - `SATZ_MEMORY_KEYRING=1 SATZ_DISABLE_AUTO_NEWS_SYNC=1 .venv/bin/python -m unittest sidecar.test_notes_v2_model sidecar.test_notes_v2_links sidecar.test_notes_v2_assets sidecar.test_notes_v2_capture sidecar.test_notes_v2_assist sidecar.test_notes_v2_search sidecar.test_notes_v2_brain sidecar.test_whisper_notes -v`: `Ran 20 tests in 13.537s` — `OK`.

### M2 · Integration behind `notes.wysiwyg` — **done**
- Added `isNotesWysiwygEnabled()` / `setNotesWysiwygEnabled()` (default `false` until M6) and `getNotesEditorMode()` / `setNotesEditorMode()` (`satz.notes.editorMode`, `try/catch`, default `"rich"`) in `src/state.ts`.
- Created lazy-loaded `src/notes_editor/index.ts` and `src/notes_editor/editor.ts` (dynamically imported only inside `src/notes_v2.ts`), with persistent `#nv2-body-slot` re-attachment preserving DOM focus (`preventScroll: true`), selection (`TextSelection` restore across `detach()`), scroll position, and Undo/Redo history across `renderNotesV2View` rebuilds; `destroyNotesBodyEditorIfActive()` cleans up on note switch, delete, profile lock, and leaving Notes (`src/main.ts`, `src/notes_v2.ts`).
- Implemented read-only textarea placeholder while chunk resolves, editable textarea + `"Basic editor"` status fallback on load failure, Rich/Markdown segmented toggle in `.nv2-meta-bar`, `.nv2-md-hint` (`"Some parts of this note are shown as Markdown."`), `docChanged`-only saving through `scheduleV2Save` + auto-title, `notesEditorApi` (`insertMarkdownAtCursor`, `appendMarkdown`, `replaceAll`, `focusEnd`) wired to `"Link note"`, version restore, external-edit Reload, and Insert Table/Divider.
- Added NodeViews (via DOM `createElement` + `textContent`, zero `innerHTML`) for editable `md_block` chips and `.nv2-remote-img` click-to-load HTTPS placeholders.
- Added `src/notes_editor/shims/{entities,linkify_it,linkifyjs}.ts` via `vite.config.ts` so `markdown-it` (`html: false, linkify: false`) and `@tiptap/extension-link` (`autolink: false`) omit ~112 KB of unused tables/regexes (`170.51 kB` gzipped <= 180 KB).
- **Exit checks:**
  - `npm run build` (`tsc && vite build`, `1.22s`): main chunk `313.80 kB` gzipped (`+2.35 kB` vs before), separate lazy editor chunk `170.51 kB` gzipped (`<= 180 KB`).
  - `node scripts/i18n_extract.mjs --check`: `2302` keys, `0` errors.
  - `python3 scripts/design_lint.py`: `0` new violations.
  - `python3 scripts/validate_components_registry.py`: `56` components, `1035/1035` CSS classes registered, `0` deprecated usages.
  - `node scripts/design_probe.mjs --check-notes-editor --vp desktop-1200 --theme light` (with `notes.wysiwyg=true` and `TARGET_MAIN_UI_CSP`): `"ok": true`, `mounted: true`, `afterOpenCalls: 0`, `afterNoEditCalls: 0`, `savedTyped: true`, `selSurvives: { before: "Typed", after: "Typed", active: true, same: true }`, `undoWorked: true`, `bannerShown: true`, `reloadMatched: true`, `callsBeforeReload: 2`, `callsAfterReload: 2`, `fallbackCheck: { tested: true, editable: true, statusText: "Basic editor", ok: true }`, `cspViolations: []`, `probeErrors: []`.

### M3 · Formatting UX — **done**
- Added `src/notes_editor/ui.ts` (`NotesEditorUiController`) and wired it into `src/notes_editor/editor.ts` & `src/notes_v2.ts` (zero `innerHTML`, DOM `createElement` + `textContent` only):
  - Fixed format bar above the editor collapsing to `"Aa"` inline toggle sheet at `<= 760 px` with roving tabindex (`ArrowLeft`/`ArrowRight` RTL-mirrored, `Home`/`End`).
  - Floating selection bubble toolbar (`Bold`, `Italic`, `Strike`, `Code`, `Link`, `H2`, `Quote`, `Clear`).
  - Unified Slash (`/`) + `+Insert` button menu (`#nv2-insert-toggle` opens the same menu in Rich mode) combining Body formatting items (`H1..H3`, `List`, `1.`, `Checklist`, `Quote`, `Code block`, `Table`, `Divider`) and Note inserts (`Link`, `Attach media`, `Capture tab`, `Ask / Assist`, `Action item`, `Transcript`).
  - Wikilink (`[[`) and Tag (`#letter...`) InputRules + autocomplete pickers and live-refreshed `.nv2-chip-wikilink` / `.nv2-chip-tag` NodeViews; clicking known wikilink jumps to the note, clicking `.is-unknown` dashed wikilink offers Create note, clicking `#tag` sets `#nv2-tag-select` filter; `[[...]]` & `#tag` skipped inside code blocks, inline code, URLs, and escaped prefixes (and `#tag` skipped in headings).
  - Inline GFM tables (`3x3` header default), `Tab`/`Shift+Tab` cell navigation, hover/focus `.nv2-table-ctrls` (`+Row`, `-Row`, `+Col`, `-Col`, Left/Center/Right alignment -> `:---`, `:---:`, `---:`), and `---` dividers.
  - Inline link popover (`Mod+K` & toolbar) validating `isAllowedLinkHref`, click opens in tab via `actions.onOpenSourceUrl` (plus `#heading` / `note://`), zero hover fetch.
  - Fixed `SatzTaskItem` (`HTMLAttributes: { "data-type": "taskItem" }` in `src/notes_editor/schema.ts`), initial `parseNoteMarkdown(..., editor.state.schema)` schema alignment in `editor.ts`, `- [ ] ` bullet-to-task InputRule, and `Mod+Shift+7/8/9` / `Mod+Alt+1..3/0` / `Mod+K` / `Mod+Shift+X` / `Mod+Enter` shortcuts (`src/keys.ts` updated cleanly).
- Registered all M3 classes in `src/design-system/components.css` & `docs/design/COMPONENTS.yaml`; added `43` `notes.editor.*` strings in `src/i18n/catalog.ts`.
- **Exit checks:**
  - `npx tsc --noEmit && npm run build`: main chunk `1,300.24 kB` raw / `315.56 kB` gzipped; lazy editor chunk `580.15 kB` raw / **`178.25 kB` gzipped** (`<= 180 KB` budget).
  - `node scripts/i18n_extract.mjs --check`: `Catalog keys: 2345, call sites: 3089, errors: 0`.
  - `python3 scripts/design_lint.py`: `0 new violations`.
  - `python3 scripts/validate_components_registry.py`: `56 components, 1053/1053 CSS classes registered, 0 deprecated usages`.
  - `node scripts/design_probe.mjs --check-notes-editor --vp desktop-1200 --theme light` & `--vp mobile-390 --theme dark`: `"ok": true` on both (`overflowX: 0`, `phoneSheetOk: true`, all InputRules, shortcuts, slash/`+Insert` merge, 3x3 -> 4x4 table & `:---:` round-trip, invalid link scheme rejection, wikilink offer + tag filter, `cspViolations: []`, `probeErrors: []`).

### M4 · Paste, drop, copy — **done**
- Deduplicated link parsing (`handleLinkParseForNote`) and file asset upload/paste validation (`importNoteFilesForNote` + `apiValidateNotesPasteAsset`) in `src/notes_v2.ts` across rich editor, fallback textarea, sheet drop, and file input.
- Added ProseMirror `handlePaste`, `handleDrop`, and `clipboardTextSerializer` in `src/notes_editor/editor.ts`:
  - Files in clipboard or OS drop route cleanly through `importNoteFilesForNote` (`25 MB` limit, EXIF strip, `validate_notes_paste_asset`).
  - Bare HTTP/HTTPS URL over non-empty selection wraps the selection in a validated `link` mark; bare URL on an empty block creates a link card via `handleLinkParseForNote`; inside `codeBlock`, paste stays literal plain text.
  - Plain text matching `looksLikeMarkdown` is parsed cleanly into schema nodes via `insertMarkdownSnippet`; pasted HTML goes through the pure-TypeScript `sanitizePastedHtmlToDoc` serializer (`html: false`-equivalent tokenization without DOMParser execution), stripping scripts/styles/event handlers/`javascript:` hrefs, normalizing Google Docs spurious `<b style="font-weight:normal">`, and mapping external images to `.nv2-remote-img` placeholders (HTTPS click-to-load with `referrerPolicy="no-referrer"`, non-HTTPS blocked/disabled).
  - Copy (`clipboardTextSerializer`) writes Markdown via `serializeSliceToMarkdown` to `text/plain` and schema-safe DOM HTML to `text/html`.
- **Exit checks:**
  - `npx tsc --noEmit && npm run build`: main chunk `1,299.78 kB` raw / `315.50 kB` gzipped; lazy editor chunk `583.31 kB` raw / **`179.24 kB` gzipped** (`<= 180 KB` budget).
  - `node scripts/i18n_extract.mjs --check`, `python3 scripts/design_lint.py`, `python3 scripts/validate_components_registry.py`: all `0` errors / violations.
  - `node scripts/design_probe.mjs --check-notes-editor` (full 4-case matrix: `desktop-1200` light/dark, `mobile-390` light/dark under `TARGET_MAIN_UI_CSP`): `"ok": true`, all M2+M3+M4 assertions passing (`m4Html`, `urlWrappedOk`, `copyOut.ok`, `bareUrlCardOk`, `filePastedOk`, `dropOk`, `droppedRendered`, `cspViolations: []`, `probeErrors: []`).

### M5 · Accessibility, i18n, layout, performance — **done**
- Completed ARIA & keyboard polish in `src/notes_editor/ui.ts`: added `aria-label` to slash filter & link inputs, `aria-pressed` state syncing across all formatting toggle buttons, and `Escape`-to-close returning focus to the `"Aa"` button on the mobile formatting sheet; verified roving tabindex (`ArrowLeft`/`ArrowRight` mirrored in `[dir="rtl"]`, `Home`/`End`) and `dir="auto"` per block (`pre` / `.nv2-md-block` `dir="ltr"`).
- Optimized high-volume editing in `src/notes_editor/editor.ts`: deferred `serializeNoteDoc` / `hasMdBlocks` / `onDocChanged` via an `80 ms` trailing timer (`flushPendingSerialize`) with synchronous flush inside `getMarkdown()`, `detach()`, and before `destroy()`, eliminating synchronous full-document Markdown serialization on every keystroke while keeping debounced autosave and mode-switching byte-exact.
- **Exit checks:**
  - `npx tsc --noEmit && npm run build`: main chunk `1,299.78 kB` raw / `315.50 kB` gzipped; lazy editor chunk `584.48 kB` raw / **`179.44 kB` gzipped** (`<= 180 KB` budget).
  - `node scripts/i18n_extract.mjs --check`, `python3 scripts/design_lint.py`, `python3 scripts/validate_components_registry.py`: all `0` errors / violations.
  - `node scripts/design_probe.mjs --check-notes-editor` (all 4 matrix cases: `desktop-1200` light/dark, `mobile-390` light/dark): `"ok": true` across all 4 cases (`overflowX: 0`, `rtlOverflow: 0`, `dur1Reduced: "0ms"`, `roleOk: true`, `labeledInputs: true`, `rovingInitOk: true`, `rtlRovingOk: true`, `dirAutoCount: 40`, `ltrCodeCount: 1`, `cspViolations: []`, `probeErrors: []`).
  - **20,000-word note benchmark (`21,411` words):**
    - Open latency (after lazy chunk loaded): **`30.6 ms`** (desktop-1200) / **`32.4 ms`** (mobile-390) (`< 150 ms` budget).
    - Typing latency p95 (30+ keystrokes): **`0.2 ms`** in-page / `2.01 ms` CDP desktop, **`0.2 ms`** in-page / `2.61 ms` CDP mobile (`< 16 ms` budget).

### M6 · Verification and rollout — **done**
- Enabled `notes.wysiwyg` by default (`isNotesWysiwygEnabled()` returns `true` in `src/state.ts`).
- Aligned `scripts/notes_editor_check.mjs` `esbuild` resolution with `vite.config.ts` local shims (`entities`, `linkify-it`, `linkifyjs`) and ensured `--check-all-screens` awaits `.nv2-editor .ProseMirror` mount in `scripts/design_probe.mjs`.
- **Full verification results:**
  - `node scripts/notes_editor_check.mjs`: `97` corpus fixtures (`roundTripPass: "97/97 (100%)"`, `editLocalityPass: "97/97 (100%)"`, `mdBlockFixtures: 10`, `tagWikilinkParityCount: 25`, `pasteHtmlFixtures: 4`), exit `0`.
  - `npx tsc --noEmit && npm run build`: exit `0` (`dist/assets/index-CtVyx_OY.js` `1,299.78 kB` / `315.50 kB` gzipped; lazy `dist/assets/index-CXUWfPdH.js` `584.48 kB` / **`179.44 kB` gzipped**).
  - `node scripts/i18n_extract.mjs --check`: `Catalog keys: 2345, call sites: 3085, unused: 120, errors: 0`.
  - `python3 scripts/design_lint.py`: `[design_lint] PASS: 0 new violations (0 matched in baseline of 0).`
  - `python3 scripts/validate_components_registry.py`: `[components_registry] PASS: 56 components, 1053/1053 CSS classes registered, 0 deprecated usages in src/.`
  - `python3 scripts/security_audit.py scan --mode all`: `[security-audit] OK (754 files scanned in mode=all, 0 findings)`.
  - `cargo test --manifest-path src-tauri/Cargo.toml`: `test result: ok. 65 passed; 0 failed; 0 ignored; 0 measured`.
  - Notes Python suites (`sidecar.test_notes_v2_model`, `test_notes_v2_links`, `test_notes_v2_assets`, `test_notes_v2_capture`, `test_notes_v2_assist`, `test_notes_v2_search`, `test_notes_v2_brain`, `test_whisper_notes`): `Ran 20 tests in 13.456s — OK`.
  - Full `core_dev_flows.md` sidecar suites (`13` modules): `Ran 160 tests in 134.900s — OK`.
  - `node scripts/design_probe.mjs --check-notes-editor` (4 matrix cases, default flag ON): `"ok": true` across all 4 (`21,411` words, open `28.5 ms` mobile-dark / `30.6 ms` desktop-light, `0.2 ms` in-page / `2.01-2.61 ms` CDP typing p95, `cspViolations: []`, `probeErrors: []`).
  - `node scripts/design_probe.mjs --check-v2-tokens`, `--check-sidebar-row`, `--check-chat`, `--check-passwords`, `--check-notifications`, `--check-reduced-motion`, `--bench-glass`, `--check-all-screens` (`23/23` screens incl. `08_notes`), `--check-hardening` (`prototypeFrozen: true, cspViolationCount: 0`): all `"ok": true`.
  - `dev/agents/hooks/release_gate.py`: `Ran 331 tests in 211.042s — OK`, `[release-gate] Isolated staged python-runtime` pass, `[release-gate] Dev Brain eval: hit@1=0.882 recall@5=1.000 mrr=0.926`, `[release-gate] ALL GATES PASSED`.

---

## Owner Review Points

1. **`Mod+K` inside the editor:** Intentionally overridden inside `.nv2-editor` (to open/edit inline links and reject disallowed URL schemes) while `src/keys.ts` still triggers global conversation/notes filter when focus is anywhere else.
2. **Remote images (`![alt](https://...)`):** Never auto-fetched on render, paste, or hover. Renders an interactive placeholder displaying the hostname (`nv2-remote-img`) with click-to-load (`https:` only, `referrerPolicy="no-referrer"`) and disables non-HTTPS external URLs. Local note asset images render unchanged via `/notes/v2/assets/file`.
3. **Rich/Markdown toggle default:** Defaults to `"rich"` and persists in `localStorage` (`satz.notes.editorMode`, `try/catch`-wrapped); toggles cleanly with zero unsaved mutations.
4. **Syntax falling back to `md_block` / `md_inline`:** Multi-line HTML comments (`<!-- ... -->`), raw HTML blocks (`<details>`, inert `<script>`, `<div>`, etc.), YAML frontmatter-like opening `---` blocks, footnote definitions (`[^id]:`), unreferenced Markdown link definition blocks when left standalone, and raw inline HTML spans/comments (`<span>`, `<!-- c -->`). Edited fallback blocks remain plain text and save back as literal Markdown.
5. **Engineering decisions beyond defaults:** Local Vite shims (`src/notes_editor/shims/`) keep the lazy editor bundle at `179.44 kB` gzipped (`<= 180 KB`) while leaving `html: false, linkify: false` intact; an `80 ms` trailing serialization debounce (`flushPendingSerialize` on `getMarkdown`, `detach`, `destroy`) eliminates keystroke serialization overhead on `20k+`-word notes.

---

## Owner Manual Checks (`v1.md` sec 4.3 — macOS & Windows)

Not run automatically (requires interactive human check on both OSes):
- [ ] Write a real meeting note using only the keyboard.
- [ ] Paste from Google Docs and from a web article.
- [ ] Open the same note in an external editor, edit both sides, and use Reload.
- [ ] Switch Rich/Markdown mid-note.
- [ ] Use the phone width (`<= 760 px`).
- [ ] Check an Arabic or Hebrew paragraph.

---

## Changed Files Grouped by Milestone

*(Excludes pre-existing unrelated working-tree modifications in `src/notifications.ts` and `docs/design/v2/notifications-v1.html`.)*

- **M0b · Prototype:** `docs/design/v2/notes-wysiwyg-v1.html`
- **M1 · Markdown Core & Fixtures:** `package.json`, `package-lock.json`, `src/notes_editor/schema.ts`, `src/notes_editor/markdown.ts`, `sidecar/satz_notes.py`, `sidecar/test_notes_v2_model.py`, `scripts/notes_editor_check.mjs`, `scripts/fixtures/notes_editor/satz_shapes.json`, `scripts/fixtures/notes_editor/parity_tags_wikilinks.json`
- **M2 · Lazy Integration & Shims:** `vite.config.ts`, `src/state.ts`, `src/main.ts`, `src/notes_v2.ts`, `src/notes_editor/index.ts`, `src/notes_editor/editor.ts`, `src/notes_editor/shims/entities.ts`, `src/notes_editor/shims/linkify_it.ts`, `src/notes_editor/shims/linkifyjs.ts`, `src/i18n/catalog.ts`, `src/design-system/components.css`, `docs/design/COMPONENTS.yaml`, `scripts/design_probe.mjs`
- **M3 · Formatting UX & Shortcuts:** `src/notes_editor/ui.ts`, `src/keys.ts`, `src/notes_editor/editor.ts`, `src/notes_editor/index.ts`, `src/notes_editor/schema.ts`, `src/notes_v2.ts`, `src/i18n/catalog.ts`, `src/design-system/components.css`, `docs/design/COMPONENTS.yaml`, `scripts/design_probe.mjs`
- **M4 · Paste, Drop, Copy:** `src/notes_editor/editor.ts`, `src/notes_editor/ui.ts`, `src/notes_v2.ts`, `scripts/design_probe.mjs`
- **M5 · Accessibility, RTL, Performance:** `src/notes_editor/ui.ts`, `src/notes_editor/editor.ts`, `scripts/design_probe.mjs`
- **M6 · Rollout, Docs & Verification:** `src/state.ts`, `scripts/notes_editor_check.mjs`, `scripts/design_probe.mjs`, `dev/plans/v0.38-notes-wysiwyg/tasks.md`, `dev/versions/NOTES_v0.38.md` (plus Dev Brain index artifacts under `dev/brain/`, `dev/agents/behavior/`, `dev/agents/evals/`)
