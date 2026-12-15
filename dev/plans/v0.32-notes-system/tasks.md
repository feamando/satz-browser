# Tasks: `v0.32-notes-system`

- **Plan:** [v1.md](v1.md) · **Depends on:** [v0.31 design system v2](../v0.31-design-system-v2/v2.md)
- **Status:** Draft, reviewed. P0 (design and open questions) is the next gate. Nothing is built yet.
- **Execution prompt:** [EXECUTION_PROMPT.md](EXECUTION_PROMPT.md)

## P0 · Design and data model
- [ ] Owner answers the eight open questions in v1 section 9, including encryption at rest (section 5.6, question 1), recorded under a Decisions heading in v1.md
- [ ] Confirm the v0.31 components the prototype needs exist (or use the prototypes in `docs/design/v2/`)
- [ ] `docs/design/v2/notes-v1.html` prototype: library, editor, insert bar, command field, history, transcript (desktop and phone, light and dark)
- [ ] Block model and Markdown mapping reviewed
- [ ] Exit: owner approves layout, block model and answers

## P1 · Data model and sidecar split
- [ ] Additive migrations: `satz_notes_meta` (`tags_json`, `kind`, `schema_version`), `satz_notes_links`, `satz_notes_captures`, `satz_notes_assets`, `satz_notes_backlinks`, `satz_notes_versions`
- [ ] FTS extended with link titles, snapshots, capture quotes, asset names
- [ ] Split `sidecar/satz_notes.py` into links, assets, capture, assist and search modules with no behaviour change
- [ ] Round-trip Markdown tests for every block type
- [ ] Migration test on an existing profile
- [ ] Reconcile test after external edit
- [ ] Exit: sidecar suite passes; existing notes open and save; owner approves schema

## P2 · Links
- [ ] Audit `execute_fetch_webpage` and `_polite_fetch_url` for the private-host gap and record the result in NOTES
- [ ] Link parser with SSRF guard (`_is_blocked_host`, `satz_providers.py:527`, applied to the link fetch path, including every redirect), limits and retry
- [ ] Title, site, image and snapshot extraction
- [ ] Link card block (behind `notes.v2`)
- [ ] Tests: loopback and private refused, private redirect refused, malformed HTML, oversize, timeout, duplicate reuse
- [ ] Exit: paste to card under 3 s on reference set; offline reopen works; owner approves

## P3 · Media
- [ ] Asset import with MIME sniff, size limit, thumbnail, EXIF strip, per-note folder
- [ ] Native drag-and-drop and paste (`src-tauri`) on WKWebView and WebView2
- [ ] Tests: type spoofing, size, EXIF, delete with note, unicode file names
- [ ] Exit: drop works on both platforms; owner approves

## P4 · Web capture
- [ ] Save chat answer or source to a note
- [ ] Clip active tab on user action only
- [ ] Tests: no clip without action, active tab only, no background capture, quote keeps URL and time
- [ ] Exit: owner approves clip action and source line format

## P5 · Search and organisation
- [ ] Unified search over notes, transcripts, links, captures, assets, tags, Brain notes
- [ ] Filters and keyboard navigation
- [ ] Tags, pinned, bulk actions with undo
- [ ] Library filters replace the lanes
- [ ] Benchmark: 10,000 notes under 300 ms, recorded in NOTES
- [ ] Exit: owner approves library

## P6 · Assistant blocks
- [ ] Summarize, extract actions, rewrite, expand, translate, checklist, ask across notes with `[N]` citations
- [ ] Generated-block provenance, keep or discard, undo
- [ ] Prompt-injection tests: note text cannot trigger tools; output escaped
- [ ] Cloud use only when selected, outgoing text shown first
- [ ] Exit: owner approves action list and wording; security tests pass

## P7 · Renderer on the design system
- [ ] Library, editor blocks, insert bar, command field, history and transcript disclosures on v2 components
- [ ] Phone layout and keyboard navigation
- [ ] Overflow probe clean at 390 px and 1200 px, light and dark
- [ ] Motion per v0.31 section 5
- [ ] Exit: owner signs off the screen

## P8 · Brain connection
- [ ] Backlinks from `[[...]]`, "Linked from", "Related"
- [ ] Save chat answer as note; pin note as chat context
- [ ] Exit: owner approves; `dev_brain.py eval` does not regress

## P9 · Recording under the new layout
- [ ] Single Record control with Meeting and Voice options
- [ ] Live transcript as a block that fills in while recording
- [ ] v0.25 recording invariants still hold
- [ ] Exit: owner approves

## P10 · Rollout and cleanup
- [ ] `notes.v2` on by default after review
- [ ] Old lanes, fixed form and old routes removed in the same release
- [ ] Release via `release_management.md`, with `dev/versions/NOTES_<version>.md`
- [ ] Exit: owner approves release

## Review log
- [x] 2026-12-15 plan checked against the code: encryption claim corrected, SSRF claim corrected, line references verified (see v1 section 10)
- [x] Antigravity execution prompt written: [EXECUTION_PROMPT.md](EXECUTION_PROMPT.md)

## Housekeeping
- [ ] `python scripts/dev_brain.py reindex && monitor && eval` after each `dev/` edit
