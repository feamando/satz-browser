# Satz v0.31 Notes: Design System v2 Rollout & Cleanup (Shipped in v0.7.0)

- **Release:** `v0.7.0`
- **Plan:** [dev/plans/v0.31-design-system-v2/v2.md](../plans/v0.31-design-system-v2/v2.md)
- **Tasks:** [dev/plans/v0.31-design-system-v2/tasks.md](../plans/v0.31-design-system-v2/tasks.md)

## Summary of Changes

1. **Enforcement Foundation (P1):**
   - Added static design linter (`scripts/design_lint.py`), component registry (`docs/design/COMPONENTS.yaml`) and validator (`scripts/validate_components_registry.py`), gallery generator (`scripts/build_components_gallery.py` -> `docs/design/components.html`), headless Chromium CDP verifier (`scripts/design_probe.mjs`), pre-commit hook checks (`dev/agents/hooks/pre_commit_dev_sync.py`), release gate wiring (`dev/agents/hooks/release_gate.py`), and CI enforcement (`.github/workflows/ci.yml`).

2. **Tokens, Atoms, Molecules & Organisms (P2-P5):**
   - Consolidated semantic design tokens in `src/design-system/tokens.css` (`--ground`, `--solid`, `--field`, `--hover`, `--lilac`, `--thumb`, `--glass-*`, `--rim-*`, `--r-6`..`--r-18`, `--sz-22`..`--sz-32`, `--dur-1`..`--dur-3`, `--dur-pulse`, `--ease-out`, `--ease-emph`, `--measure`) across Light, Dark, and Reduced-Motion themes.
   - Built unified atoms and molecules in `src/design-system/components.css` and renderers: `.btn` (`--primary`, `--secondary`, `--ghost`, `--danger`, `--s`, `--l`), `.ibtn`, `.chip`, `.seg` with sliding thumb indicator, `.field`, `.switch`, `.status`, `.flag`, `.badge`, `.cite`, `.avatar`, `.link`, fixed-slot sidebar `.conv-row`, message `.asst-head` action bar, unified disclosure (`src/design-system/disclosure.ts`), floating glass `.chrome` toolbar, floating glass `.composer` dock, Command K global `.cmd` palette, and `.tile` / `.artifact` cards.
   - Updated macOS `.icns` / squircle app icon (`src-tauri/icons/`) to match macOS dock proportions with the ordered-dither container and white centered `S`.

3. **Screens, Reduced Motion & Icons (P6-P7):**
   - Migrated all 23 screens and overlays to v2 primitives and surfaces (`src/main.ts`, `src/rail.ts`, `src/tabs.ts`, `src/start.ts`, `src/chat.ts`, `src/chat_artifacts/*.ts`, `src/mail.ts`, `src/news.ts`, `src/notes.ts`, `src/drives.ts`, `src/knowledge.ts`, `src/sources.ts`, `src/feedback.ts`, `src/onboarding.ts`, `src/profile_prompt.ts`, `src/find_bar.ts`).
   - Consolidated 18 `16x16` UI icons (`V2_ICONS_16`) into `src/design-system/icons.ts` and shared sprite generation with `scripts/build_components_gallery.py`.
   - Fixed telemetry popover horizontal scrollbar clipping (`components.css`) and News Settings mobile card button wrapping (`src/news.ts`, `components.css`).

4. **Permanent v2 Rollout & P8 Cleanup (`0.7.0`):**
   - Removed the `design.v2` feature flag (`isDesignV2Enabled`, `setDesignV2Enabled`, `data-design="v2"`) from `src/state.ts`, `src/main.ts`, `src/design-system/icons.ts`, and all feature modules.
   - Migrated all remaining TypeScript and CSS callers away from deprecated classes (`.btn-text`, `.icon-btn`, `.pill`, `.clarify-chip`, `.cite-chip`, `.acc-h`, `.acc-b`, `.quick-btn`, `.tile-nav-btn`, `.addr-clear-btn`, `.src-ctx-btn`, `.notes-action-del`, `.tab-close-btn`, `.composer-img-remove`, `.btn.primary`/`.danger`/`.sm`) and removed legacy token aliases (`--canvas`, `--panel`, `--sunk`, `--glass`, `--focus`, `--r-xs`..`--r-pill`, `--row-h`, `--icon-btn`, `--ease`, `--dur-fast`, `--dur`).
   - Zeroed `scripts/design_lint_baseline.json` (`0` baseline entries, `0` violations) and removed all `v1-legacy` entries from `docs/design/COMPONENTS.yaml` (`48` components, `795/795` CSS classes registered, `0` deprecated usages).
   - Updated `scripts/design_probe.mjs` and `scripts/chat_results_check.mjs` for permanent v2 semantics.

## Verification Scope & Platform Notes
- **macOS (`aarch64`):** Verified via `release_gate.py` (`npm run build`, `i18n_extract.mjs --check`, `design_lint.py`, `validate_components_registry.py`, `shop_capture_check.mjs`, `chat_artifacts_check.mjs`, `chat_results_check.mjs`, `cargo test` `34` Rust tests, `259` Python sidecar tests, isolated `python-runtime -I` smoke check, Dev Brain eval `hit@1=0.882` / `mrr=0.926`) and headless Chromium CDP (`scripts/design_probe.mjs` across `1200x800` & `390x844` Light/Dark, `23/23` screens `ok`, `0` unresolved tokens, `0` undefined DOM vars, `0` runtime errors, reduced-motion checks passed).
- **Windows:** Local Windows `WebView2` hardware verification is deferred until January per owner direction; tagging `v0.7.0` triggers `.github/workflows/release.yml` CI (`windows-latest` + `macos-latest`) for dual-OS signed installers and `latest.json` updater publication.
