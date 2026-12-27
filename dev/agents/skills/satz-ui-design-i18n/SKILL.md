---
name: satz-ui-design-i18n
description: >-
  Use this skill for any edit to src/*.ts, src/design-system/*, CSS components,
  UI copy, localization strings, or RTL layout in satz-browser.
---

# Satz UI Design System & Localization Skill

Specs: [tokens.css](../../../../src/design-system/tokens.css) · [components.css](../../../../src/design-system/components.css) · [DESIGN_SYSTEM.md](../../../../docs/design/DESIGN_SYSTEM.md) · [catalog.ts](../../../../src/i18n/catalog.ts)

## Hard Rules
1. **Design System v2 References First:** Before any UI edit, read the prototypes under `docs/design/v2/` (`atoms-v1.html`, `molecules-v1.html`, `organisms-v1.html`), `docs/design/COMPONENTS.yaml`, `dev/plans/v0.31-design-system-v2/v2.md`, and `dev/plans/v0.31-design-system-v2/EXECUTION_PROMPT.md`. Register every new or modified CSS class in `docs/design/COMPONENTS.yaml` and never grow `scripts/design_lint_baseline.json`.
2. **CSS Tokens Only:** Reference CSS custom properties from `src/design-system/tokens.css` only. Never put hardcoded colors (hex, `rgb()`, `hsl()`, `oklch()`, or named colors), inline color styles, raw millisecond transition/animation timings, CSS gradients outside `src/design-system/brand.ts`, or non-`var(--hover)` `:hover` backgrounds in `src/design-system/components.css` or component renderers.
3. **Copy Hygiene:** Zero em dashes (`\u2014`) or en dashes (`\u2013`) anywhere in UI strings or `EN_CATALOG`. Use `-`, `,`, or `:` instead.
4. **Localization Wrapping:** Every user-visible UI string belongs in `src/i18n/catalog.ts` (`EN_CATALOG`) accessed via `t()`, `tCount()`, or `tDynamic()`, wrapped in `escapeHtml(...)` for innerHTML templates.
   - **Plural entries keep the same placeholders in every form.** If `text` uses `{count}` (or any `{name}`), the `one` form must use it too: `{ text: "Keep {count} chats", one: "Keep {count} chat" }`, never `one: "Keep this chat"`. `i18n_extract.mjs --check` fails with "Plural placeholder mismatch" otherwise (six v0.42 keys hit this at once; see `err-i18n-plural-placeholder`).
5. **RTL & Layout Classes:** Preserve `[dir="rtl"]` mirroring and prefer `components.css` utility classes over non-computed inline `style=` attributes.

## Required Verification Commands
```powershell
node scripts/i18n_extract.mjs --check
python3 scripts/design_lint.py
python3 scripts/validate_components_registry.py
npm run build
..\sgs\.venv\Scripts\python.exe -m unittest sidecar.test_i18n -v
```
