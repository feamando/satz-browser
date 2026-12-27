# v0.45 notes: unlock animation, Direction A "dither disc" (ships with 0.7.11)

Plan: [dev/plans/v0.45-unlock-animation/v1.md](../plans/v0.45-unlock-animation/v1.md). Proposal:
[docs/design/v2/unlock-animation-proposal.html](../../docs/design/v2/unlock-animation-proposal.html),
[dev/docs/PROPOSAL_unlock_animation_v0.7.11.md](../docs/PROPOSAL_unlock_animation_v0.7.11.md).

## Decisions (owner chose A; open questions take the proposal's recommended answers)
1. Screen variant (lock screen, every reason, startup): full Direction A. Submit (PIN or Touch ID / Windows Hello
   accept) cross-fades the form into the 76 px ordered-dither disc with the S, one streamed status line and four rows.
2. Inline variant (Home card, first-run modal, Mail/News/Drive/Notes gates): compact A (30 px disc beside one status
   line), same fill rule, check and fade. `renderPostUnlockGlassOverlay`, its blur and `.glass-load-*` are retired
   (`deprecated.post_unlock_glass_overlay` in COMPONENTS.yaml).
3. Rows: `vault` (required), `brain` (required, done when `store done` and `brainCoreTask` resolved), `mail`
   (optional, real indexing count), `news` (optional), hidden `drives` and `digest`.
4. Grace window `UNLOCK_OPTIONAL_GRACE_MS = 1200`; `digestTask` leaves the critical path; rows still running after
   hand-off continue in one shell chip; locking again aborts the run and the chip.
5. Always show the list; the disc shows the S; no separate setting, reduced motion gives the no-movement version.
6. Drives stays a hidden row (chip only).

## How rows map to real events
| Event | Row update |
|---|---|
| submit / `vault running` (`verifying_pin`, `checking_keychain`, `decrypting_bundle`, `merging_profile`, `creating_vault`) | `vault` running with the mapped detail and headline |
| `vault done` | `vault` done, `brain` running "opening Brain store" |
| `store running` / `store done` | `brain` running; `store done` sets `storeDone` |
| accepted reply (`done: true, ok: true`) | `vault` done if the stream skipped it, `storeDone` |
| `brainCoreTask` resolved | `brain` done once `storeDone` |
| `mail running` / `mailTask` / 550 ms `/mail/status` poll | `mail` running (indexing `done/total`, `countDetail`), done or error |
| `newsTask`, `drivesTask`, `digestTask` | `news`, `drives`, `digest` |

A settled row never reopens (late poll replies). Slow: no event for 1.5 s. Share = settled visible rows weighted
0.3/0.3/0.2/0.2. Hand-off = required done and (optional settled or 1.2 s after the last required row).

## Motion (tokens only)
Proposal A table: form out `--dur-1`; disc, status, list in `--dur-2` after `--dur-1`; rows `--dur-2 --ease-emph`
60 ms stagger; dot pulse `--dur-pulse`; marks `--dur-1`; fill eases with time constant `--dur-3`/3; ripple period
`--dur-pulse`, only while a row runs; status swap `--dur-2` with blur 2 px; check `--dur-1`; dissolve outer rings
first over `--dur-3` from `--dur-1`; lock layer and card fade `--dur-2` from `--dur-1 + --dur-2`
(`--unlock-leave-delay`); Home cards rise `--dur-2`, 60 ms stagger. Wrong PIN: field back with one shake, disc fades
out unlit, focus to the field. Disc colours: `brand.ts` `DITHER_STOPS`, unlit dots the `--dot` token, S ink the
brand constants. One rAF loop only while a row runs, the fill eases or the disc dissolves; stopped at hand-off and
while the document is hidden. No backdrop blur on the lock screen.

## Accessibility
One `aria-live="polite"` region (`#unlock-announce`) announces outcomes ("Vault unlocked", "Mail continues in the
background", "Unlocked"), never counts. Disc canvas `aria-hidden`; the panel takes focus (`tabindex="-1"`,
`aria-busy="true"`) on submit; the chip is `aria-hidden`.

## Onboarding impact
`affects` `ob.profile.create`: the create button stays busy through the post-create hydration (the overlay that covered
it is retired). No new step, default or consent; schema unchanged; `dev/docs/ONBOARDING.md` rows updated.

## Corner cases (release checklist, added to `--check-lock-screen`)
- **Brain row fails** (mock: `/knowledge` answers 500 after an accepted PIN): the panel stays, the row shows failed,
  the status line says the Brain did not load, Try again is focused, no shake, the vault stays unlocked on the server.
  Try again re-runs only the Brain task (no new `/profile/unlock`, no mail, drives or digest restart) and hands off.
  Fixes: the Brain task now fails when the knowledge store does not answer and a panel can offer Try again (no panel:
  pre-v0.45 tolerance); the retry loop moved into the Brain task, so it no longer re-runs every row; with no panel
  `showUnlockRetry` gives up instead of retrying on every tick.
- **Lock again while the chip streams mail** (manual lock via `lock-imminent`, the `enterLockedState` path): the
  chip disappears at once, the lock panel is clean, the old mail reply never revives the chip, the next unlock starts
  with fresh rows and no stale "indexing n/40". Fixes: client tasks in `syncAfterProfileAuthChange` only feed the run
  that started them; an aborted run never calls `exitLockedState` on the lock that aborted it.
- **Touch ID cancel, then PIN on the same lock**: back to the field with focus, no shake, the PIN unlocks.

## Other changes
- The status poll no longer starts a second hydration while an unlock run streams (it replaced the live run).
- `design_probe.mjs --check-all-screens` screen 18 is now the lock panel's unlock progress.
- Old `profile.step_*` catalog keys removed; new `unlock.*` keys (plural `unlock.success_pending`, `unlock.tail_more`
  keep the same placeholders in both forms).

## Checks
- `npm run build`, `tsc --noEmit`, `i18n_extract --check`, `design_lint.py` (0 new, baseline unchanged),
  `validate_components_registry.py`, `unlock_panel_check.mjs` (mapping, share, hand-off, slow, late events, markup),
  `plan_onboarding_check.py --all`, `onboarding_surface_check.py --strict`, `security_audit.py scan`: pass.
- `design_probe.mjs --check-lock-screen` (extended): wrong PIN returns unlit with one shake and field focus; streamed
  frames (rows `vault,brain,mail,news`, status lines from the real events, fill monotonic, shares 0 / 0.3 / 0.8);
  slow mail (2.6 s lane) hands off before mail, the chip streams "indexing n/40" and fades; Touch ID accept streams
  the same block; reduced motion draws fill = share, app in the same frame; matrix (1200/390, light/dark, LTR/RTL)
  with a held streamed frame: card and progress fit, disc 76 px, details mirrored in RTL; inline guest Home unlock
  streams into the 30 px disc with no overlay. Plus `--check-onboarding --check-profile-avatar --check-passwords
  --check-all-screens --check-hardening --check-reduced-motion`.

## Timings (probe, headless Chrome, mock sidecar; not real hardware)
- `unlock_handoff_ms` (telemetry, submit to hand-off): about 190 ms on a fast mock unlock; 1,400 ms with the slow
  mail lane (required rows done at about 200 ms plus the 1,200 ms grace), with `unlock_optional_pending` = 1.
- Slow-mail run: check shown at about 1,420 ms, app visible at about 2,310 ms (success transition `--dur-1 + --dur-2 +
  max(--dur-2, --dur-3)` = 880 ms); fast PIN unlock to ready about 1,215 ms in the existing restore check (< 2,000).

## Not verified
Real Touch ID on macOS and Windows Hello on Windows (the probe mocks `device_unlock`), WebView2 disc performance on
low-end Windows hardware, the real sidecar's stream timing and a real Brain store failure (the probe simulates it with
a failing `/knowledge`).
