# v0.45 Unlock animation · tasks

Status: Approved. Plan: [v1.md](v1.md). Notes: [NOTES_v0.45.md](../../versions/NOTES_v0.45.md).

## M1 · Step model and hand-off rule
- [x] `UnlockStepId` = `vault | brain | mail | news | drives | digest`; `UnlockProgressStep.required/hidden/updatedAt/countDetail` (`src/state.ts`).
- [x] Pure helpers and constants in `src/unlock_panel.ts` (`unlockHandoffDue`, `UNLOCK_OPTIONAL_GRACE_MS`, `UNLOCK_STEP_SLOW_MS`, SSE mapping, settled share).
- [x] Unit checks in `scripts/unlock_panel_check.mjs` (mapping, share, hand-off, slow, late events, markup).

## M2 · Disc and panel
- [x] `startDitherProgress` in `src/design-system/brand.ts` (fill, ripple, dissolve, one rAF loop, hidden-document stop); `startDitherLoaderAnimation` removed.
- [x] Panel progress block, `syncUnlockProgress`, return after wrong PIN, Try again, success with dissolve, `announceUnlock`, tail chip.
- [x] `.unlock-*` progress CSS (tokens only, reduced motion, RTL logical properties); `.glass-load-*` removed.
- [x] i18n keys (`unlock.*`), old `profile.step_*` keys removed; `docs/design/COMPONENTS.yaml` (new classes, `molecule.unlock_tail_chip`, `deprecated.post_unlock_glass_overlay`).

## M3 · Flow
- [x] Drop the `!lockedScreenActive` gate; unlock run in `src/main.ts`; accepted reply marks the server phase done.
- [x] Hand-off replaces the 4.5 s race; `digestTask` off the critical path; mail poll until the mail row settles.
- [x] Lock path success and chip; inline hold (`unlockProgressHoldsPrompt`) for Home, modal, Mail/News/Drive/Notes; `renderPostUnlockGlassOverlay` removed.
- [x] Lock entry aborts the run and the tail (`src/lock.ts`).
- [x] Telemetry `unlock_handoff_ms`, `unlock_optional_pending`.

## M4 · Checks
- [x] `design_probe.mjs --check-lock-screen`: wrong PIN unlit, streamed frames, fill progression, slow mail chip after hand-off, Touch ID path, reduced motion, matrix with a held streamed frame (light/dark, LTR/RTL, 390/1200).
- [x] `--check-all-screens` screen 18 is now the unlock progress.

## M5 · Onboarding and notes
- [x] `ob.profile.create` busy through hydration; `dev/docs/ONBOARDING.md` rows.
- [x] `dev/versions/NOTES_v0.45.md`.
- **Owner to verify on real hardware (not possible in CI or the probe):** Touch ID accept on macOS, Windows Hello on Windows, WebView2 disc performance. Recorded in `dev/versions/NOTES_v0.45.md`.
