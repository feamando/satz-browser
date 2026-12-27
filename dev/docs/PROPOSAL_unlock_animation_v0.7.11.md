# Proposal: unlock animation with streamed real steps (v0.7.11)

Status: proposal for the owner, no app code changed. Interactive page with three playable directions:
[docs/design/v2/unlock-animation-proposal.html](../../docs/design/v2/unlock-animation-proposal.html)
(self-contained, zero network requests, light/dark, LTR/RTL, reduced motion, 1x and 0.25x).

Owner report: "unlock lacks logo animation, streaming steps of unlocking etc. that was present in 0.7.7 and before."

## 1. Old behaviour (0.7.7 and earlier)

- `renderPostUnlockGlassOverlay()` (`v0.7.7:src/start.ts` line 1035) showed `#post-unlock-glass-overlay` over the
  app after the PIN was accepted: a blurred backdrop (blur 22 px, saturate 1.35), a 368 px panel with the animated logo,
  the profile name (display face), one mono status line and a five-row step list (`.glass-load-*` in
  `v0.7.7:src/design-system/components.css` line 968).
- Logo: `startDitherLoaderAnimation()` (`v0.7.7:src/design-system/brand.ts` line 148), a 76 px canvas with the ordered
  dither disc and the S. The ramp angle rotated at 1.45 rad/s, and a radial ripple (phase 2.4/s) pulsed the dot sizes.
  Reduced motion drew one still frame.
- Rows, in order (`createUnlockSteps`, `v0.7.7:src/main.ts` line 788): **Vault & Brain**, **Mail**, **News**,
  **Drives**, **For you**. Each row had a detail on the right. The running dot pulsed (`satz-step-pulse`, `--dur-pulse`),
  done showed a check in `--good`, and an error showed a `--warn` dot. The status line showed the headline of the
  highest-priority running row (mail, news, drives, vault_brain, digest; `UNLOCK_HEADLINE_PRIORITY` line 779).
- What each row really waited on:
  - Server phase (SSE from `POST /profile/unlock` with `stream: true`, mapped by `applySidecarUnlockStreamEvent`):
    `vault running` (`verifying_pin`, `checking_keychain`, `decrypting_bundle`, `merging_profile`, `creating_vault`),
    then `vault done`, `store running opening_store`, `store done` (all on the Vault & Brain row), then
    `mail running opening_mail_db` / `repairing_calendar` and `drives running opening_drives_db`.
  - Client phase (`syncAfterProfileAuthChange(true)`, `v0.7.7:src/main.ts` line 2100 onwards), five parallel tasks:
    `brainCoreTask` (knowledge, model config, health, translation config, lists, routing policy, providers),
    `digestTask` (`refreshDigest`), `mailTask` (`refreshMailState` plus a 550 ms poll for indexing `done/total`),
    `newsTask`, `drivesTask`. The overlay closed when brain core, mail accounts, Google OAuth status and the digest had
    resolved, and mail/news/drives had either settled or hit a 4,500 ms `Promise.race` cap.

## 2. Why it disappeared, and the current behaviour (0.7.10)

- 0.7.8 (`9efa9a2`) made the v0.39 lock screen the surface for every unlock, startup included, and gated the overlay:
  `if (!lockedScreenActive)` in `performProfileUnlockOrCreate` (`src/main.ts` about line 1562) and an `isAppLocked()`
  early return in `renderPostUnlockGlassOverlay` (`src/start.ts` about line 1793).
- The sidecar still streams every step, but `updateUnlockStep` returns at once because `postUnlockLoading` is false,
  so the events are dropped. The lock panel shows a spinner and "Unlocking..." for the whole of
  `syncAfterProfileAuthChange(true)` (brain core plus digest plus up to the 4.5 s cap). Then it plays the 0.7.10 success
  transition from `src/unlock_panel.ts` (check `--dur-1`, then fade and scale `--dur-2`, about 460 ms; reduced motion
  makes it instant).
- The overlay and the dither loader are still in the tree and still run for non-lock prompts (Home card, inline
  gates), so the unlock paths look different again.
- Server wall time is recorded as `unlock_to_ready_ms` (v0.39 target under 2,000 ms warm, about 600 ms measured in the
  0.7.10 probe).

## 3. Shared model (all directions)

- There are four visible rows, grouped from the real events. **Unlocking vault** (required: `vault` events) and
  **Loading your notes and Brain** (required: `store` events plus `brainCoreTask`) gate the hand-off. **Opening your
  mail** and **Catching up news** are optional. Drives and For you run hidden and show only as a chip if they are
  still running after hand-off.
- Hand-off rule (pure, testable): hand off when every required row is done, and either every optional row has settled
  or `UNLOCK_OPTIONAL_GRACE_MS` (proposed 1,200 ms) has passed since the last required row finished. The remaining rows
  keep streaming into one shell chip. This replaces the 4.5 s cap on the lock path and takes `digestTask` off the
  critical path.
- A row is slow when it has had no event for 1.5 s. The row then says "continues after unlock" (optional rows) or
  "Still working" (required rows). A failed optional row shows a warn mark and "will retry", and never blocks. A wrong
  PIN plays one shake. A required Brain failure keeps the panel open with Try again and no shake.
- On-screen progress is the share of settled rows (weights 0.3/0.3/0.2/0.2), never a timer.

## 4. Directions

- **A. Dither disc.** On submit the PIN form cross-fades into the brand disc with the S, a status line and the list.
  Dots light up in Bayer order, centre first, by the settled share. The old ripple runs only while a row is running.
  On success the disc dissolves, outer rings first, into the shell dot grid. Canvas only for the disc.
- **B. Dot grid wake.** The lock screen gets the dot grid. The buttons cross-fade into a compact checklist under the
  PIN field. Each settled row sends one dotted ripple out from the avatar (transform/opacity), and a violet dot layer
  brightens with progress. A final sweep lands the app on the same grid. Highest WebView2 cost.
- **C. Quiet progress.** The layout stays the same. A four-segment ring around the avatar (SVG arcs, opacity only,
  mirrored in RTL) and the existing `aria-live` subtitle stream one line plus "n of 4 ready".

Every direction keeps the 0.7.10 enter, shake and success motion. Under reduced motion there is no movement, and the
status text and rows still stream. Accessibility is the same for all three: polite announcements of status changes
only, focus moves to the panel (`tabindex="-1"`, `aria-busy`) on submit and back to the field after a wrong PIN, and
nothing flashes.

API: `UnlockPanelModel.progress = { style: "disc" | "wake" | "quiet", steps }`, `syncUnlockProgress(prefix,
steps)` (patches in place, no re-render), pure `unlockHandoffDue(...)`, `playUnlockSuccess(prefix, leaveEl, {
pending })`, and `UnlockProgressStep.required/slow`. Drop the `!lockedScreenActive` gate. No sidecar change is
required; an optional `notes` event could be added. New client telemetry: `unlock_handoff_ms` and
`unlock_optional_pending` (counts and times only).

Estimates: shared plumbing 1.5 days; A +1.5, B +1.5 (plus a WebView2 performance pass), C +0.5.

## 5. Recommendation

**A for the screen variant** (lock screen, all reasons, startup). It brings back the logo animation and the streamed
steps inside the 0.7.10 panel, and the progress is tied to real events. **C for the inline variant** (Home card,
first-run modal, Mail/News/Drive/Notes gates). This retires the separate glass overlay. Total is about 3.5 days. Keep
B's seamless landing on the dot grid as A's dissolve.

## 6. Open questions for the owner

1. Grace window for optional rows after vault and Brain are ready: 0 ms, 1,200 ms (proposed), or the old 4.5 s?
2. On a fast warm unlock (about 600 ms), show the list always, or only when the unlock takes longer than `--dur-3`?
3. Disc with the S (as in 0.7.7), or disc behind the profile photo or initial?
4. May the For you digest leave the critical path?
5. Where do rows still running after hand-off go: shell chip (as in the prototype), status bar, or the notifications popover?
6. Calm unlock (C everywhere) as a user setting, or only through reduced motion?
7. A visible Drives row when a drive is connected, or always in the background tail?
