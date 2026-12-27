# Execution prompt · v0.45 Unlock animation (Direction A)

Implement [v1.md](v1.md) in `satz-browser` (Tauri 2, TS `src/`, design system v2). Work through [tasks.md](tasks.md)
milestone by milestone; do not commit, push or tag.

1. Read the proposal page `docs/design/v2/unlock-animation-proposal.html` (sections 1 to 3, 6, 8; Direction A demo,
   step model, hand-off rule, motion table) and `dev/docs/PROPOSAL_unlock_animation_v0.7.11.md`.
2. Read `src/unlock_panel.ts`, `src/lock_screen.ts`, `src/lock.ts`, `src/start.ts`, `src/main.ts`
   (`performProfileUnlockOrCreate`, `updateUnlockStep`, `syncAfterProfileAuthChange`), `src/design-system/brand.ts`.
3. Follow the plan's **Onboarding impact** section (§4, verdict `affects`, step `ob.profile.create`): keep the create
   button busy through hydration and update the `dev/docs/ONBOARDING.md` rows. Run
   `python3 dev/agents/hooks/plan_onboarding_check.py --all` and `python3 scripts/onboarding_surface_check.py --strict`.
4. Rules: tokens only, `brand.ts` constants and `--dot` for disc colours, no new gradients or blur, no em or en dashes,
   every string in `src/i18n/catalog.ts`, `docs/design/COMPONENTS.yaml` updated, `scripts/design_lint_baseline.json`
   may only shrink, RTL, 390/1200 px, light/dark, reduced motion.
5. Verify: `npm run build`, `node_modules/.bin/tsc --noEmit`, `node scripts/i18n_extract.mjs --check`,
   `python3 scripts/design_lint.py`, `python3 scripts/validate_components_registry.py`,
   `node scripts/unlock_panel_check.mjs`, `node scripts/design_probe.mjs --check-lock-screen` plus
   `--check-onboarding --check-profile-avatar --check-passwords --check-all-screens --check-hardening
   --check-reduced-motion`, `python3 scripts/security_audit.py scan`.
6. Record decisions, checks and the probe's `unlock_handoff_ms` in `dev/versions/NOTES_v0.45.md`.
