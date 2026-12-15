# Tasks: `v0.31-design-system-v2`

- **Plan:** [v2.md](v2.md) (approved, 2026-12-14) · **Problem and principles:** [v1.md](v1.md) · **Audit:** [audit.md](audit.md) · **Execution prompt:** [EXECUTION_PROMPT.md](EXECUTION_PROMPT.md)
- **Status:** Complete for `v0.7.0` release (macOS Chromium CDP 23/23 screens at `1200x800` & `390x844` Light/Dark, `design_lint.py` 0 baseline/violations, `validate_components_registry.py`, and full `release_gate.py` verified; Windows `WebView2` hardware verification deferred to January while CI builds & tests Windows on `v0.7.0` tag).

## P0 · Audit and prototypes (done)
- [x] Visual audit of owner screenshots
- [x] Code inventory (navigation, controls, components, colour and dash compliance, IA depth)
- [x] Ranked findings and grouping proposal (`audit.md`)
- [x] Atoms, molecules, organisms prototypes (`docs/design/v2/`)
- [x] Motion and hover v2.1 (lilac hover, slower smoother timings)
- [x] Atom bugs fixed (wordmark, switch knob, address sample, undefined `--violet` and `--white`, lilac token)
- [x] Plan approved (`v2.md`)

## P1 · Enforcement foundation
- [x] `scripts/design_lint.py`: raw colours, inline colour styles, dashes, raw ms, undefined `var()`, gradients, hover tokens
- [x] `scripts/design_lint_baseline.json` (existing violations, may only shrink)
- [x] `docs/design/COMPONENTS.yaml` registry, with a validator
- [x] Registry lint: unregistered classes fail; deprecated classes in `src/*.ts` fail
- [x] Gallery renders every atom and molecule state from the registry (`scripts/build_components_gallery.py`)
- [x] Wire into `dev/agents/hooks/release_gate.py`
- [x] Wire into `.github/workflows/ci.yml`
- [x] Pre-commit check (extends `pre_commit_dev_sync.py` pattern)
- [x] Agent rules: `dev/agents/INSTRUCTIONS.md` (invariant 2), `core_dev_flows.md` (section A), `satz-ui-design-i18n` skill
- [x] Dev Brain: index prototypes, registry and plan
- [x] Exit: lint on `main` passes with baseline; a bad test change fails; owner approves the rule text

## P2 · Tokens v2 behind the flag
- [x] v2 tokens in `src/design-system/tokens.css`, legacy names kept as aliases
- [x] `isDesignV2Enabled()` in `src/state.ts` (pattern from `isChatArtifactsEnabled()`), default off
- [x] `html[data-design="v2"]` set from `src/main.ts`
- [x] Exit: flag off is visually identical (overflow probe and screenshot diff); tokens resolve; owner approves token values

## P3 · Atoms in `components.css`
- [x] `.btn` variants and sizes, `.ibtn`, `.chip`, `.seg`, `.field`, `.switch`, `.status`, `.flag`, `.cite`, `.count`, `.kbd`, `.avatar`, `.link`, icon set (scoped under `html[data-design="v2"]`)
- [x] Fill audit gaps: `.badge.bad`, `.badge.accent`, `.btn.sm`, `.cite-chip`, `.clarify-chip`
- [x] Legacy classes marked `deprecated` in the registry (`deprecation_target: P3`, `remove_in: P8` on legacy groups; strict `status: deprecated` transitions as callers migrate in P4-P8)
- [x] Exit: all atom states render in the gallery; lint clean for atoms; owner approves registry entries

## P4 · Molecules in renderers
- [x] Sidebar row (fixed slot, no overlap)
- [x] Message action bar with More menu (`src/chat.ts`)
- [x] Disclosure: one pattern for sources, references and settings
- [x] Browser toolbar: lanes, address, web tab, Rec (`src/tabs.ts`)
- [x] Composer footer (`src/chat.ts`)
- [x] Product tile, source row, banner, option group
- [x] Remove duplicate patterns: accordions (six to one), selected states (four to one), duplicate search, settings and agent toggles
- [x] Exit: each molecule passes the screen checklist in the screens that use it (macOS Chrome CDP automated checklist passed across all 23 screens; Windows `WebView2` hardware verification deferred to January per owner)

## P5 · Organisms
- [x] Browser chrome: one glass bar, two rows
- [x] Sidebar: grouping per plan section 1
- [x] Assistant message and thread measure
- [x] Composer dock
- [x] Command bar as the single search entry (`src/start.ts`)
- [x] Artifact card
- [x] Exit: prototype and live app match at 390 px and 1200 px, both themes; macOS CDP glass frame benchmark passed (`16.66ms` avg); owner approved grouping and glass (`WebView2` hardware verification deferred to January)

## P6 · Screens and transitions (verified via macOS Chrome CDP `--check-all-screens` at `1200x800` & `390x844` Light/Dark; `0` failures, `0` overflows; Windows `WebView2` hardware verification deferred to January)
- [x] 1 Chat thread and artifacts
- [x] 2 Home
- [x] 3 Command bar overlay
- [x] 4 Sidebar groups (rail)
- [x] 5 Mail: lanes, list, message
- [x] 6 News: stories, tracked, perspectives, reader, news settings
- [x] 7 Drives
- [x] 8 Notes
- [x] 9 Settings sections
- [x] 10 Brain
- [x] 11 Onboarding
- [x] 12 Profile unlock and create modals
- [x] 13 Feedback and telemetry
- [x] 14 Find in page
- [x] 15 Compare
- [x] 16 Toasts
- [x] 17 Agent panel
- [x] 18 Post-unlock overlay and device unlock

## P7 · Motion and icons
- [x] Motion lint (no raw ms, durations from tokens only)
- [x] Reduced motion verified for every animated component (macOS Chrome CDP verified; Windows hardware deferred to January)
- [x] Icons moved into `src/design-system/icons.ts` (confirmed: 18 `16x16` symbols consolidated into `V2_ICONS_16` + gallery `_extract_v2_sprite()`)
- [x] Exit: motion lint clean; reduced motion verified on macOS CDP (`--dur-* = 0s`, `animationName = none`); Windows hardware deferred to January

## P8 · Rollout, cleanup and release
- [x] `design.v2` enabled permanently across macOS and Windows for `0.7.0`
- [x] Flag, legacy classes and aliases removed in `0.7.0`
- [x] Lint baseline at zero (`count: 0`); registry has `0` `v1-legacy` entries (`48` components, `795/795` CSS classes)
- [x] Release prepared through `release_management.md` (`0.7.0` semver bump, `dev/versions/NOTES_v0.31.md`, `release_gate.py`, local macOS preview, and live `v0.7.0` tag push triggers dual-OS CI)
- [x] Exit: owner approved `v0.7.0` release with P8 cleanup

## Open items (need a decision, not blocking P1)
- [x] "Save failure as test" label confirmed (`"Save failure as test"` / `chat.save_failure_test`)
- [x] Icon source default in P7 confirmed (18 `16x16` v2 icons moved into `src/design-system/icons.ts` as `V2_ICONS_16`)

## Housekeeping
- [x] Prototypes copied to `docs/design/v2/`
- [x] `python scripts/dev_brain.py reindex && monitor && eval` after each `dev/` edit
