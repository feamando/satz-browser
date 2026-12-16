# Tasks: `v0.32-notes-system`

- **Plan:** [v1.md](v1.md) · **Depends on:** [v0.31 design system v2](../v0.31-design-system-v2/v2.md)
- **Status:** P0-P10 implemented, verified, and merged with `v0.33` for the `0.7.3` release. Decisions are the defaults in v1 section 9. Live desktop `WKWebView`/`WebView2` drag-and-drop, live active-tab clip click, and live mic/loopback desktop audio remain unverified outside unit/HTTP/Rust tests.
- **Execution prompt:** [EXECUTION_PROMPT.md](EXECUTION_PROMPT.md)

## P0 · Design and data model
- [x] Defaults from v1 section 9 recorded in `dev/versions/NOTES_v0.32.md` under "Decisions taken"
- [x] Use v0.31 components where they exist, otherwise the prototypes in `docs/design/v2/`
- [x] `docs/design/v2/notes-v1.html` prototype: library, editor, insert bar, command field, history, transcript (desktop and phone, light and dark)
- [x] Block model and Markdown mapping reviewed
- [x] Exit: CDP overflow probe clean at 390 px and 1200 px, light and dark (exit check recorded in NOTES)

## P1 · Data model and sidecar split
- [x] Additive migrations: `satz_notes_meta` (`tags_json`, `kind`, `schema_version`), `satz_notes_links`, `satz_notes_captures`, `satz_notes_assets`, `satz_notes_backlinks`, `satz_notes_versions`
- [x] FTS extended with link titles, snapshots, capture quotes, asset names
- [x] Split `sidecar/satz_notes.py` into links, assets, capture, assist and search modules with no behaviour change
- [x] Round-trip Markdown tests for every block type
- [x] Migration test on an existing profile
- [x] Reconcile test after external edit
- [x] Exit: sidecar suite passes; existing notes open and save; (exit check recorded in NOTES)

## P2 · Links
- [x] Audit `execute_fetch_webpage` and `_polite_fetch_url` for the private-host gap and record the result in NOTES
- [x] Link parser with SSRF guard (`_is_blocked_host`, `satz_providers.py:527`, applied to the link fetch path, including every redirect), limits and retry
- [x] Title, site, image and snapshot extraction
- [x] Link card block (behind `notes.v2`)
- [x] Tests: loopback and private refused, private redirect refused, malformed HTML, oversize, timeout, duplicate reuse
- [x] Exit: paste to card under 3 s on reference set; offline reopen works; (exit check recorded in NOTES)

## P3 · Media
- [x] Asset import with MIME sniff, size limit, thumbnail, EXIF strip, per-note folder
- [x] Native drag-and-drop and paste (`src-tauri`) on WKWebView and WebView2
- [x] Tests: type spoofing, size, EXIF, delete with note, unicode file names
- [ ] Exit: drop works on both platforms (unit/Rust/HTTP tests pass; visible WKWebView & WebView2 interactive drop recorded as not verified in NOTES)

## P4 · Web capture
- [x] Save chat answer or source to a note
- [x] Clip active tab on user action only
- [x] Tests: no clip without action, active tab only, no background capture, quote keeps URL and time
- [x] Exit: Chat answer/source Save-to-note + Tauri/sidecar active-tab clip with G1 stop guard passing (`12 tests in 7.981s OK`, 36 Rust tests OK, frontend build/lint clean; live WKWebView/WebView2 click not verified without desktop app launch) (exit check recorded in NOTES)

## P5 · Search and organisation
- [x] Unified search over notes, transcripts, links, captures, assets, tags, Brain notes
- [x] Filters and keyboard navigation (keyboard nav UI completed with P7 renderer; API & search facets shipped)
- [x] Tags, pinned, bulk actions with undo
- [x] Library filters replace the lanes (`kind`, `tag`, `pinned`, `types` filters ready in API; old lane removed in P10)
- [x] Benchmark: 10,000 notes under 300 ms, recorded in NOTES (`7.54 ms` browse, `33.42 ms` needle unified search, `27.68 ms` common filtered, `9.03 ms` `#tag` lookup)
- [x] Exit: `14 tests in 8.719s OK` (exit check recorded in NOTES)

## P6 · Assistant blocks
- [x] Summarize, extract actions, rewrite, expand, translate, checklist, ask across notes with `[N]` citations (plus `draft_email` via `/notes/v2/assist/*` and `/notes/v2/ask`)
- [x] Generated-block provenance, keep or discard, undo
- [x] Prompt-injection tests: note text cannot trigger tools; output escaped
- [x] Cloud use only when selected, outgoing text shown first (`preview` hash + explicit confirmation required, 403 otherwise)
- [x] Exit: `17 tests in 10.707s OK` (exit check recorded in NOTES)

## P7 · Renderer on the design system
- [x] Library, editor blocks, insert bar, command field, history and transcript disclosures on v2 components (`src/notes_v2.ts` behind `notes.v2`, `src/design-system/components.css`, `docs/design/COMPONENTS.yaml`)
- [x] Phone layout and keyboard navigation (`390px` library/editor toggle, `ArrowUp`/`ArrowDown`/`Enter`/`Escape` command hits, `Cmd/Ctrl+K`, `/` insert bar)
- [x] Overflow probe clean at 390 px and 1200 px, light and dark (`0` overflow, `0` glass-on-glass, `0` undefined CSS tokens across all 4 matrix cases)
- [x] Motion per v0.31 section 5 (`--dur-1`/`--dur-2`/`--dur-3`/`--dur-pulse`, `--ease-out`/`--ease-emph`, reduced-motion overrides verified)
- [x] Exit: `npm run build`, `i18n_extract.mjs --check`, `design_lint.py` (`0` violations), `validate_components_registry.py` (`877/877`), and `design_probe.mjs --notes-v2 --check-all-screens --check-v2-tokens --check-reduced-motion` (`ok: true`) (exit check recorded in NOTES)

## P8 · Brain connection
- [x] Backlinks from `[[...]]`, "Linked from", "Related" (`NotesManager.get_connections`, out-of-order `_refresh_incoming_backlinks_locked`, `GET /notes/v2/connections`, auto-loaded inside `#nv2-brain`)
- [x] Save chat answer as note; pin note as chat context (`chat_pinned` merged into `_build_chat_brain_context_with_pinned_notes` + `[B...]` citation click opens note)
- [x] Exit: `18 tests in 11.298s OK`, frontend build/lint clean, Dev Brain eval before & after zero regression (`hit@1=0.8824, recall@3=0.9412, recall@5=1.0, mrr=0.9265, passed=True`) (exit check recorded in NOTES)

## P9 · Recording under the new layout
- [x] Single Record control with Meeting and Voice options (`#nv2-rec-menu-btn` dropdown in `.nv2-library`, disabled while recording active, outside-click dismiss)
- [x] Live transcript as a block that fills in while recording (`#nv2-transcript` auto-opens via `appendLiveSegmentToNotesV2Dom` + live `#nv2-rec-timer` + `.nv2-rec-strip` Pause/Stop)
- [x] v0.25 recording invariants still hold (`explicit user click/OS shortcut only`, zero Whisper weights in git, RAM-only PCM, locked check, `test_notes_and_audio_prompt_injection_read_act_boundary`)
- [x] Exit: `9 tests in 8.205s OK`, frontend build/lint clean, `NO_WEIGHTS_AND_NO_AGENT_AUDIO_TRIGGER` (exit check recorded in NOTES)

## P10 · Rollout and cleanup
- [x] `notes.v2` on by default after review
- [x] Old lanes, fixed form and old routes removed in the same release
- [x] Release via `release_management.md`, with `dev/versions/NOTES_<version>.md` (merged into `0.7.3` alongside `v0.33`)
- [x] Exit: `release_gate.py` ALL GATES PASSED (259 sidecar tests + 36 Rust tests + build/lint/registry/i18n/JS fixtures/staged runtime/dev_brain eval); Chrome CDP design probe `ok: true` across 23 desktop / 24 mobile cases light & dark + reduced motion; P3 live WKWebView/WebView2 drop & P4 live active-tab clip click labeled not verified in [NOTES_v0.32.md](../../versions/NOTES_v0.32.md)

## Review log
- [x] 2026-12-15 plan checked against the code: encryption claim corrected, SSRF claim corrected, line references verified (see v1 section 10)
- [x] Antigravity execution prompt written: [EXECUTION_PROMPT.md](EXECUTION_PROMPT.md)

## Owner review points (after the run, not blocking)
- [ ] Encryption at rest: default is plain Markdown (v1 section 9, item 1)
- [ ] Cloud use for note text: default is local only, cloud per action (item 3)
- [ ] Clip scope: default is visible article text (item 7)
- [ ] Any other decision recorded in NOTES under "Decisions taken"
- [ ] Release: tag and publish are run by the owner

## Housekeeping
- [x] `python scripts/dev_brain.py reindex && monitor && eval` after each `dev/` edit
