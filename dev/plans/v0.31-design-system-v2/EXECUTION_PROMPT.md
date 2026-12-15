# Execution prompt: Design System v2 (for Gemini / Antigravity, Hydrogen)

Implement `dev/plans/v0.31-design-system-v2/v2.md` in phase order, starting with P1 (enforcement foundation: lint, component registry, gallery, release gate and CI wiring, agent rules, Dev Brain). Update `dev/plans/v0.31-design-system-v2/tasks.md` as each item lands. Mark an item done only after its check has run and you have seen the output.

Reference material (approved, read before you start):
- Plan: `dev/plans/v0.31-design-system-v2/v2.md` (binding: sections 1 to 9)
- Problem and principles: `dev/plans/v0.31-design-system-v2/v1.md`
- Audit: `dev/plans/v0.31-design-system-v2/audit.md`
- Prototypes (visual and behavioural reference, not app code): `docs/design/v2/atoms-v1.html`, `molecules-v1.html`, `organisms-v1.html`, `glass-chrome-v5-1.html`
- Current tokens and components: `src/design-system/tokens.css`, `src/design-system/components.css`, `docs/design/DESIGN_SYSTEM.md`

## Invariants (strictly enforced in every phase)

- **Tokens only.** Colours, radii, sizes and timings come from `src/design-system/tokens.css`. No raw hex, rgb, hsl or named colours in `components.css` or `src/*.ts`. No inline colour styles. No raw millisecond timings in transitions or animations.
- **No gradients in the interface.** The brand wordmark (canvas dither disc) is the only exception and it stays in `brand.ts`.
- **Glass only on navigation.** Browser chrome, sidebar, composer dock and popovers. Content stays solid. Never glass on glass.
- **Selection is a thumb.** Accent is for the primary action and live state only.
- **One primary action per region.** Tier rule from v2 section 1 applies to every new control.
- **Copy.** No em or en dashes in UI strings or `src/i18n/catalog.ts`. Every new user-visible string goes through the catalog. `node scripts/i18n_extract.mjs --check` must pass.
- **Fonts unchanged.** Inter, Besley, JetBrains Mono.
- **Feature flag.** `design.v2` stays off by default until P8. Scope every v2 rule under `html[data-design="v2"]` until then, so the current UI does not change while the flag is off.
- **Lint baseline may only shrink.** `scripts/design_lint_baseline.json` is never extended to hide a new violation. If a new violation seems unavoidable, stop and report it.
- **Do not commit or push.** Leave all changes in the working tree for review.
- **`../sgs` is read-only** if you touch anything near it. Do not write to it.
- **Do not add dependencies** without noting them in the phase report.
- **Version numbers.** Before numbering anything new, check the latest number (`ls dev/plans dev/versions`, `git tag --sort=-v:refname`, `dev/versions/CHANGELOG.md`) and take the next one.

## Stage order and stop points

Each phase ends with a stop and a report. Do not start the next phase until the owner has approved the previous one. Stop earlier if you hit a stop condition below.

### P1 · Enforcement foundation (start here)

1. **`scripts/design_lint.py`.** Rules, each with a clear failure message and file:line:
   - raw hex, `rgb()`, `hsl()`, `oklch()` or named colours in `src/design-system/components.css` and `src/*.ts`. The token files `tokens.css` and `brand.ts` are the only exceptions.
   - inline colour styles in `src/*.ts` (`style="...color..."`, `style.color`, `style.background`).
   - em dash `—` and en dash `–` in `src/i18n/catalog.ts` and in string literals in `src/*.ts` that look like UI copy.
   - raw millisecond timings in `transition`, `animation` and `transition-duration` declarations. Must use `var(--dur-*)`.
   - `var(--x)` references where `--x` is not declared in `tokens.css` or in the same file. Declared-at-runtime names (`--d`, `--i`, `--lx`, `--ly`, `--scale`) are allowed.
   - gradients (`linear-gradient`, `radial-gradient`, `conic-gradient`) in `components.css`, except the wordmark.
   - interactive class selectors (`:hover`) whose background is not `var(--hover)`.
   - Output: human-readable list plus `--json` mode. Exit code 1 on any violation not in the baseline.
2. **`scripts/design_lint_baseline.json`.** Generate it once from the current `main`, recording each existing violation with file, rule and line. Add `--write-baseline` that refuses to grow the file (it may only remove entries). Commit nothing; record the baseline count in the phase report.
3. **`docs/design/COMPONENTS.yaml`.** Registry. One entry per component with: `id`, `layer` (atom, molecule, organism, screen), `classes` (CSS classes), `prototype` (path and anchor in `docs/design/v2/`), `owner`, `status` (`v1-legacy`, `v2-building`, `v2-done`, `deprecated`). Start with every atom and molecule in the prototypes, and every legacy class in `components.css` that the audit lists as deprecated, with status `v1-legacy`.
4. **Registry validator** (`scripts/validate_components_registry.py`). Fails when: a class in `components.css` is not in the registry; a class listed as `deprecated` appears in `src/*.ts`; an entry is missing a required field; an id is duplicated.
5. **Gallery.** Extend `scripts/build_components_gallery.py` so it renders every atom and molecule state listed in the registry. Output stays `docs/design/components.html`. Do not remove the existing gallery sections in this phase.
6. **Wiring.**
   - Add the lint and the registry validator as a new step in `dev/agents/hooks/release_gate.py`.
   - Add the same steps to `.github/workflows/ci.yml`.
   - Add a pre-commit check by extending the pattern in `dev/agents/hooks/pre_commit_dev_sync.py`.
7. **Agent rules.**
   - `dev/agents/INSTRUCTIONS.md`: add a "Design system v2" rule under hard invariant 2 pointing at this prompt, the plan and the registry.
   - `dev/agents/core_dev_flows.md`: add the same rule under section A.
   - `dev/agents/skills/satz-ui-design-i18n/SKILL.md`: before any UI edit, read `docs/design/v2/` and `docs/design/COMPONENTS.yaml`. Add the lint commands to the required verification list.
8. **Dev Brain.** Index the prototypes, `COMPONENTS.yaml` and this plan. Run `python3 scripts/dev_brain.py reindex && python3 scripts/dev_brain.py monitor && python3 scripts/dev_brain.py eval`.

P1 checks to run and report verbatim:
- `python3 scripts/design_lint.py` on `main` passes against the baseline.
- A throwaway test change (a raw `#ff0000` in a scratch copy, or a new em dash in a scratch string) fails the lint. Revert it and show the revert.
- `python3 scripts/validate_components_registry.py` passes.
- `python3 scripts/build_components_gallery.py` builds.
- `python3 dev/agents/hooks/release_gate.py` runs the new step.
- `node scripts/i18n_extract.mjs --check` and `npm run build` still pass.
- `python3 scripts/security_audit.py scan` passes.

Stop at the end of P1 and report. Owner approves the rule text before P2.

### P2 · Tokens v2 behind the flag
- Add v2 tokens to `src/design-system/tokens.css`: glass fill, rim, thumb, `--hover`, `--lilac`, radii 6/8/10/12/16/18, sizes 22/24/28/32, `--dur-1` 180 ms, `--dur-2` 280 ms, `--dur-3` 420 ms, `--ease-out` `cubic-bezier(.22, .61, .36, 1)`, `--ease-emph` `cubic-bezier(.4, 0, .2, 1)`. Keep every legacy name as an alias.
- Add `isDesignV2Enabled()` in `src/state.ts`, following `isChatArtifactsEnabled()` (localStorage key `design.v2`, default off).
- Set `html[data-design="v2"]` from `src/main.ts` on load when the flag is on.
- Check: with the flag off, the overflow probe and a screenshot diff against the pre-change build show no difference. Report the probe output.
- Stop. Owner approves token values.

### P3 · Atoms in `components.css`
- Build v2 atom classes from `docs/design/v2/atoms-v1.html`: `.btn` (variants and sizes), `.ibtn`, `.chip`, `.seg`, `.field`, `.switch`, `.status`, `.flag`, `.cite`, `.count`, `.kbd`, `.avatar`, `.link`, and the icon set. Every rule scoped under `html[data-design="v2"]`.
- Fill the audit gaps: `.badge.bad`, `.badge.accent`, `.btn.sm` (size s), `.cite-chip` (maps to `.cite`), `.clarify-chip` (maps to `.chip`).
- Mark legacy classes `deprecated` in the registry (`.btn-text`, `.pill`, old `.chip`, old `.seg`, `.acc-h`, `.quick-btn`, `.row-menu`, `.tile-nav-btn`, the ad-hoc 22 px and 24 px controls listed in the audit).
- Check: every atom state renders in the gallery; lint is clean for atoms; the registry validator passes.
- Stop. Owner approves registry entries.

### P4 · Molecules in renderers (behind the flag, one at a time)
Order: sidebar row (fixed slot, no overlap), message action bar with a More menu (`src/chat.ts`), disclosure (one pattern for sources, references and settings), browser toolbar (lanes, address, web tab, Rec in `src/tabs.ts`), composer footer (`src/chat.ts`), product tile, source row, banner, option group.

Also remove the duplicate patterns from the audit: six accordion variants to one, four selected-state treatments to the thumb, the duplicated search, settings and agent toggles.

- Check each molecule with the screen checklist (v2 section 6) in the screens that use it.
- Stop after each molecule group. Owner approves.

### P5 · Organisms
Browser chrome (one glass bar, two rows), sidebar grouping (v2 section 1), assistant message and thread measure, composer dock, command bar as the single search entry (`src/start.ts`), artifact card.
- Check: the live app matches the organisms prototype at 390 px and 1200 px in light and dark.
- Measure `backdrop-filter` cost on the chrome and sidebar. Report the numbers. Do not ship a glass change that you could not measure on Windows.
- Stop. Owner approves grouping and glass.

### P6 · Screens and transitions
One screen at a time, in the order in v2 section 4 P6 (1 chat thread through 18 post-unlock overlay and device unlock). For each screen:
- Use only registry components. No new classes outside the registry.
- Apply the motion spec (v2 section 5) to every transition on that screen. Use tokens only.
- Run the screen checklist (v2 section 6), including the overflow probe at 390 px and 1200 px in both themes and a reduced-motion check.
- Stop after each screen. Owner signs off before the next.

### P7 · Motion and icons
- Motion lint: every duration comes from a token.
- Reduced motion verified for every animated component.
- Move icons into `src/design-system/icons.ts`. The default (keep the sprite until this phase) was approved; confirm with the owner before moving them.
- Stop. Owner approves.

### P8 · Rollout, cleanup and release
- Turn `design.v2` on by default on macOS and Windows only after the owner has reviewed every screen.
- Remove the flag, the legacy classes and the aliases in the same release. Lint baseline goes to zero. No `v1-legacy` entries remain in the registry.
- Release through `dev/agents/*` release process (`release_management.md`). Version by the numbering rule. Write `dev/versions/NOTES_<version>.md`.
- Stop. Owner approves the release.

## Stop and report (do not push through) if
- a lint rule cannot be satisfied without raising the baseline;
- a token value the plan does not specify is needed;
- an approved prototype conflicts with real app behaviour;
- a guardrail conflicts with the code;
- you cannot run the app with a visible webview to check a visual result. Report it as not verified; do not mark it passed;
- you would need to change the approved decisions in v2 section 1. Those are not yours to reopen.

## Verification commands
- Lint: `python3 scripts/design_lint.py`
- Registry: `python3 scripts/validate_components_registry.py`
- Gallery: `python3 scripts/build_components_gallery.py`
- Frontend: `npm run build`, `node scripts/i18n_extract.mjs --check`
- Rust (when touched): `export PATH=/opt/homebrew/opt/rustup/bin:$PATH && cargo test --manifest-path src-tauri/Cargo.toml`
- Security: `python3 scripts/security_audit.py scan`
- Release gate: `python3 dev/agents/hooks/release_gate.py`
- Dev Brain: `python3 scripts/dev_brain.py reindex && python3 scripts/dev_brain.py monitor && python3 scripts/dev_brain.py eval`
- Overflow and undefined-variable probe: `scripts/design_probe.mjs` (created in P1 or P2 from the CDP harness used for the prototypes). Report the output per screen.

## Final report (per phase)
- Status: done, partial or blocked, per tasks item.
- Command output summaries, with failures verbatim.
- Lint baseline count before and after the phase.
- Probe output (overflow, undefined variables) and screenshot comparison results.
- Anything not verified, and why.
- Deviations from the plan, and the reason for each.
- Changed files, grouped by phase.
