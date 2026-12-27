# Execution prompt: Profile Pictures v0.43 (for Antigravity / Gemini / Claude Code), autonomous

> Owner note: the sidecar part (M0, M1) is done. This prompt runs the frontend pass (M2 to M5). Start it after the shared unlock component (`src/profile_avatar.ts`, `renderProfileAvatar`) has landed, or build on whatever version of that file is in the tree.

Implement `dev/plans/v0.43-profile-pictures/v1.md` M2 to M5 in one run, against `dev/plans/v0.43-profile-pictures/CONTRACT.md`. Do not ask questions and do not wait for approval. Where the plan leaves a choice open, take the default below, record it, and continue.

Keep `dev/versions/NOTES_v0.43.md` current: decisions, exit-check output per milestone, findings, items not verified, deviations, changed files. Update `tasks.md` as each item lands; mark an item done only after its check ran and you saw the output.

## Read first
1. `dev/plans/v0.43-profile-pictures/v1.md` and `CONTRACT.md`, all of both. Where the plan and the code disagree, the code is right: record the difference in NOTES and follow the code.
2. `dev/versions/NOTES_v0.43.md` (backend pass results and decisions).
3. `dev/agents/INSTRUCTIONS.md`, `dev/agents/core_dev_flows.md`, and the skills `satz-ui-design-i18n`, `satz-profile-portable-state`, `satz-privacy-telemetry`.
4. `dev/docs/ONBOARDING.md` (step ids for M4).
5. Code: `src/profile_avatar.ts`, `src/rail.ts` (`avatarInitial`, the profile button), `src/lock_screen.ts`, `src/lock.ts`, the profile switcher lists, Settings > Profiles in `src/knowledge.ts`, `src/onboarding_v2.ts` and `src/onboarding_steps.ts` (`ob.profile.create`, second-profile sheet), `src/api.ts`, `src/notes_v2.ts` (existing `<input type="file">` pattern), `src/design-system/components.css` (`.profile-avatar`, `.avatar`, `.lock-avatar`).
6. Sidecar reference (do not change shapes without updating CONTRACT.md): `sidecar/satz_profile_avatar.py`.

## The working tree may not be clean
- Never revert, stash, reset, checkout or reformat existing changes.
- Do not change version numbers. Do not edit existing `CHANGELOG.md` entries. Do not touch `security-private/`.
- Never write absolute paths containing the OS username into any file.
- No new dependencies. No new Rust or Tauri commands (v1.md D6).

## Decisions (already taken, do not ask)
Record under "Decisions taken" in NOTES (v1.md §6): D1 storage next to the vault with the stated trade-off; D2 "Show my photo on the lock screen" default on; D3 formats PNG / JPEG / WebP, up to 10 MB; D4 256 + 64 px WebP; D5 base64 JSON and data URLs; D6 `<input type="file">`, no Rust; D7 bundle merge newest wins; D8 counts-only telemetry (sidecar only); D9 in-memory cache keyed by `avatar_version`.
Frontend defaults: crop UI is optional; if it does not fit the run, ship without it (the sidecar centre-crops) and record it. The avatar `<img>` is decorative (`alt=""`), because the name is always next to it.

## Milestones
- **M2 · Renderer and cache:** CONTRACT.md §4. Every avatar surface goes through `renderProfileAvatar`; the initial stays as the fallback; no layout shift.
- **M3 · Settings > Profiles and rail menu:** preview, "Change photo", "Remove photo", "Show my photo on the lock screen" with `profile.avatar.show_on_lock_hint`, inline errors from `reason`.
- **M4 · Onboarding impact (v1.md §4 "Onboarding impact"):**
  - `ob.profile.create` (v2 flow) and the second-profile sheet: optional "Add a photo" under the name; when a photo is chosen, show the lock-screen switch with its hint. Keep the image in memory, post it with `POST /profile/avatar` (with `show_on_lock_screen`) right after `/profile/create` succeeds. A refused image never blocks profile creation.
  - `ob.gate` / `ob.unlock`: they render through the helper, so the photo shows when its option is on. No copy change.
  - No new step: `ONBOARDING_SCHEMA_VERSION` unchanged; no `ob.checklist` item.
  - Update `dev/docs/ONBOARDING.md` exactly as v1.md §4 "Surface map update" says.
  - Exit: `python3 dev/agents/hooks/plan_onboarding_check.py --all` and `python3 scripts/onboarding_surface_check.py --strict` pass.
- **M5 · Probe, docs, notes:** a `design_probe.mjs --check-profile-avatar` mode (rail, lock screen, switcher, Settings render the `<img>` when `has_avatar`; initial when hidden; no request for a hidden photo; refused file shows the error), every existing probe mode still green, NOTES final report. Do not tag, publish or push.

## Hard stops
- A rule in v1.md §2.3 (visibility) cannot be met in the UI: leave the photo off the lock screen (initial only) and record the gap.
- A required change is outside the working tree (commit, push, CI).

## Verification commands (macOS paths; `.venv\Scripts\python.exe` on Windows)
- **Sidecar:** `SATZ_MEMORY_KEYRING=1 SATZ_DISABLE_AUTO_NEWS_SYNC=1 .venv/bin/python -m unittest sidecar.test_profile_avatar sidecar.test_profile_transfer sidecar.test_password_vault sidecar.test_satz_models sidecar.test_onboarding_state sidecar.test_dev_brain -v`
- **Frontend:** `npm run build`, `node scripts/i18n_extract.mjs --check`, `python3 scripts/design_lint.py`, `python3 scripts/validate_components_registry.py`
- **Probes:** `node scripts/design_probe.mjs --check-profile-avatar`, `--check-lock-screen`, `--check-onboarding`
- **Gates:** `python3 dev/agents/hooks/plan_onboarding_check.py --all`, `python3 scripts/onboarding_surface_check.py --strict`, `python3 scripts/security_audit.py scan`
- **Dev Brain:** `python3 scripts/dev_brain.py reindex && python3 scripts/dev_brain.py monitor && python3 scripts/dev_brain.py eval`

## Final report
In NOTES and the final message: status per milestone; surfaces covered; probe and test output (failures verbatim); decisions beyond the list above; not verified (expected: Windows runtime, real phone HEIC photos); deviations; changed files.
