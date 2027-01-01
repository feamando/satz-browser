# Onboarding Surface Map

Canonical list of first-run onboarding steps, their ids, and which product features each one sets up or surfaces. Plans from v0.41 on must name these ids in their `## Onboarding impact` section (gate: [plan_onboarding_check.py](../agents/hooks/plan_onboarding_check.py)). When a plan with verdict `affects` or `discovery` ships, update the rows below in the same change.

- **Audit:** [v0.42 AUDIT.md](../plans/v0.42-onboarding-refresh/AUDIT.md) (state as of `0.7.8`).
- **Plan:** [v0.42 v1.md](../plans/v0.42-onboarding-refresh/v1.md).
- **Code:** `src/onboarding_steps.ts` (registry), `src/onboarding_v2.ts` (v2 flow, checklist, whatsnew), `src/onboarding.ts` (v1 modal, shared pieces and tour), `src/main.ts` (`openProfileGateOrOnboarding`, `enterOnboardingDemoMode`, `fromOnboarding` handling), `src/lock.ts` (`exitStartupLockForOnboarding`), `src/lock_screen.ts` (startup Create / Import / Guest links), `src/start.ts` (Home demo card), `src/rail.ts` (tour anchors).

## 1. Verdicts
| Verdict | Meaning | Plan must also |
|---|---|---|
| `affects` | Adds, changes or removes an onboarding step, a first-run default, a consent, or step copy. | Name the step ids, the default, the skip behavior, and the i18n keys. |
| `discovery` | No setup step, but a new user should learn the feature exists. | Name where it is surfaced: `ob.checklist` item, `ob.tour` stop, or an empty state. |
| `none` | No first-run setup or discovery need. | Give the reason on the Verdict line. |

Questions to answer before choosing:
1. Does a new user need to choose, connect, import or consent to something before it works well?
2. Is a new default on (data collection, cloud use, notifications, updates)? Then it must be disclosed in `ob.privacy`.
3. Does it rename or move a sidebar or Settings surface that a tour stop or copy points at?
4. Does it change what a guest, demo or locked session can see?
5. Does it have per-profile state that a second profile also needs set up?

## 2. Steps (status after v0.42, frontend pass)
Status `shipped` means the step is registered in `src/onboarding_steps.ts` and rendered. The v0.42 flow is behind the flag `onboarding.v2` (`isOnboardingV2Enabled()` in `src/state.ts`, default off until the owner turns it on); the v0.42 M1 fixes to the v1 flow are unflagged.

| Id | Step | Status | What it does / writes |
|---|---|---|---|
| `ob.gate` | Entry gate | shipped | 0 profiles: `ob.welcome`. Profiles exist + lock screen on: startup lock with Create / Import / Guest links; onboarding entered from there keeps the shell in "no profile unlocked" mode (no saved conversations or bookmarks) until a profile is unlocked (SATZ-54). |
| `ob.welcome` | Welcome | shipped | Tabs Create a profile / Import / Try without a profile (ARIA tablist + tabpanels, `aria-labelledby`, focus trap, focus returns to the trigger). Escape = guest session with 0 profiles, back to the startup lock when profiles exist. |
| `ob.profile.create` | Create profile | shipped | Name + 6-digit PIN (+ repeat in v2). Creates the vault; no longer resets other profiles' tour flag (A11). The PIN stays in module memory only until `ob.unlock` ends. Clears sidecar guest mode when started from the startup lock or a guest session (A3). Guest session: "Keep the N chats from this session" (`keep_ephemeral_conversations`). Optional photo (v0.43), posted after create; lock-screen option shown with it (a refused photo never blocks creation; same field in the Settings create row that opens the second-profile sheet). The create button stays busy ("Creating...") through the post-create hydration (v0.45: the post-unlock glass overlay that covered it is retired; hydration uses the unlock hand-off rule). |
| `ob.profile.import` | Import `.satzprofile` | shipped | Imports a bundle; v2 then runs only the per-profile steps the bundle has not done (`/profile/onboarding`). Brings the profile photo (v0.43). |
| `ob.demo` | Try without a profile | shipped | Always a guest session (ephemeral), with 0 profiles too (A12). |
| `ob.models` | Models | shipped | v2: On this device / Cloud / Decide later cards. Cloud selects the sidecar's `recommended_model` (fallback: cheapest price tier, then first), the model select is visible before Continue (A8), the disclosure is `settings.cloud_disclosure` (A6). Tab copy "Download a local model" (A7). |
| `ob.tour` | Tour | shipped | Re-anchored stops: `feed`, `mail`, `news`, `notes`, `saved`, `command_bar`, `settings` (`ONBOARDING_TOUR_STOPS`). Missing anchors are skipped; webviews are hidden only while a popover shows (A1). v2: offered from `ob.checklist`, never automatic; per-profile `tour` state. |
| `ob.replay` | Set up again | shipped | v2: Settings "Set up again" (`kb-setup-again-btn`, resets the per-profile steps and runs them as a sheet) and "Take the tour"; flag off: "Replay guided tour". Home demo card and rail "Quick tour" (0 profiles) start the tour. |
| `ob.language` | Language | shipped | Select at the top of Welcome, preselected from `navigator.languages` (first supported tag). System detection switches locally without background translation; an explicit choice is install-wide (`satz.ui.locale` and `language_done` in `localStorage["satz.ui.onboarding"]`). |
| `ob.unlock` | Device unlock | shipped (v2) | Shown when device auth is available and the profile is not enrolled. Enrolls via `deviceAuthEnroll(profileId, pin)` while the PIN is in memory (or asks for the PIN again after a lock), then drops it. Lock defaults line (30 min, sleep, `Cmd+Option+L` / `Ctrl+Alt+L`) with a Change link to Settings > Lock; the line moves to `ob.privacy` when device auth is unavailable. |
| `ob.privacy` | Your defaults | shipped (v2) | One screen of `DEFAULT_ON_DATA_SETTINGS` rows (`data-ob-setting="<key>"`) using the Settings label and warning keys: learning (`settings.pers_learn_*`), cloud interest summary, mail/notes summary model and search personalization (`settings.pers_*`, only with a cloud chat model), history (`history.onboard_privacy_row`, `history.onboard_privacy_detail`, retention `settings.history.retention_*`, `history.onboard_privacy_remote_off` + `search.remote_warning`), agent search (`settings.history.agent_search_label` + `settings.history.agent_search_line`, stated engine, v0.44), notifications (`notif.settings_master`), updates (`settings.app_auto_check_label`, `settings.app_auto_download_label`), local diagnostics (stated). Writes the same settings as Settings. "Keep these" keeps every default. |
| `ob.import` | Bring your stuff | shipped (v2) | Per detected browser: Passwords (per-browser CSV export guide `onboard.import.pw_guide.<browser>` + the v0.35 importer through the Rust CSV picker), Bookmarks (`POST /bookmarks/import/parse`, written through the Rust bookmark commands, idempotent by URL), History (v0.41 `importHistoryFromSource`). A bookmarks file path row covers Safari without access and HTML exports. Every item needs a click. |
| `ob.interests` | Interests | shipped (v2) | 24 chips from `GET /onboarding/topics` (`onboard.topic.<id>`) plus up to 10 custom topics; `POST /onboarding/interests` creates news topic follows (D3). |
| `ob.checklist` | Get started checklist | shipped (v2) | Home card for v2 profiles: Finish setting up (skipped steps, Resume), Connect your mail, Write a note, Record a voice note, Try the command bar, Allow notifications, Find anything you visited (`history.onboard_checklist_item`), Take the tour. Items complete from real events (`signalOnboardingChecklist` in `history_view.ts`, `executeHistorySuggestRoute`, `handleToggleCommandBar`, the audio recorder) or real state (mail accounts, notes count, OS permission); each can be dismissed. Hidden while locked, in a guest session or while the flow is open. |
| `ob.whatsnew` | New to set up | shipped (v2) | Home card for existing profiles listing registered per-profile steps with `introducedIn` greater than the profile's `onboarding.version`; "Set up N things" runs them as a sheet, "Not now" records them as skipped and bumps the version. |

### 2.1 Registry and versioning (v0.42)
- **Registry:** `src/onboarding_steps.ts` (`ONBOARDING_STEPS`): `id`, `scope` (`install` / `profile`), `introducedIn` (schema version that added the step; v0.14 = 1, v0.42 = 2), `optional`, `perProfileSetup`, `isAvailable(ctx)`, `render`, `bind`. Renderers are registered by `src/onboarding_v2.ts`.
- **State:** install-wide `localStorage["satz.ui.onboarding"] = {version, language_done}`; per profile `satz_meta.onboarding` through `GET/POST /profile/onboarding` (`completed`, `skipped`, `checklist`, `tour`, `version`, `completed_at`). The first read of an older profile migrates it and sends `legacy_tour_done` from `satz.ui.onboardingTourDone` once.
- **Future plans:** a plan with verdict `affects` registers its step with the next `introducedIn` value and bumps `ONBOARDING_SCHEMA_VERSION` (`src/state.ts`); existing profiles then see it in `ob.whatsnew`. A plan with verdict `discovery` adds an `ob.checklist` item.
- **Default-on data settings rule:** a plan that turns on a setting that collects data or uses the cloud adds it to `DEFAULT_ON_DATA_SETTINGS` and gives it an `ob.privacy` row with the Settings label/warning key. `node scripts/onboarding_privacy_check.mjs` fails otherwise; `design_probe.mjs --check-onboarding` asserts every key renders.
- **Gates:** `scripts/onboarding_surface_check.py --strict` (registry, this table, tour anchors as static `data-onboard-anchor="<id>"` in `src/rail.ts` / `src/start.ts`).

## 3. Feature coverage
| Feature (plan) | Step ids | Status |
|---|---|---|
| Profiles, PIN, vault (v0.4) | `ob.profile.create`, `ob.profile.import` | covered |
| Language (v0.9) | `ob.language` | covered |
| Local telemetry, hosted sync opt-in (v0.13) | `ob.privacy` | covered (stated: local only, sending off) |
| Local / cloud models, effort routing (v0.15, v0.18, v0.19) | `ob.models` | covered (recommended model, localized disclosure) |
| Auto-updater (v0.16) | `ob.privacy` | covered |
| Mail accounts and contacts (v0.20, v0.21) | `ob.checklist`, `ob.tour` | covered |
| News sources, interests (v0.22, v0.28, v0.30, v0.34) | `ob.interests`, `ob.tour` | covered |
| Touch ID / Windows Hello (v0.23) | `ob.unlock` | covered |
| Whisper voice notes (v0.25) | `ob.checklist` | covered (discovery; first-use modal stays) |
| Notes (v0.32, v0.38) | `ob.tour`, `ob.checklist` | covered |
| Sidebar, Saved, Pinned (v0.33) | `ob.tour` | covered ("Saved" stop) |
| Password vault, CSV import (v0.35) | `ob.import` | covered |
| Notifications, site permissions (v0.36) | `ob.privacy`, `ob.checklist` | covered |
| Locked state, inactivity lock (v0.39) | `ob.gate`, `ob.unlock` | covered |
| Adaptive profile, cloud summary, search personalization (v0.40) | `ob.privacy`, `ob.interests` | covered |
| Browsing history and autosuggest (v0.41) | `ob.privacy`, `ob.import`, `ob.checklist` | covered (history row, history import, checklist item) |
| Profile pictures (v0.43) | `ob.profile.create`, `ob.profile.import` | covered |
| Browser search capture (v0.44) | `ob.privacy` | covered (agent search row, stated engine) |
| Unlock animation, streamed steps (v0.45) | `ob.profile.create` | covered (no new step: create keeps its busy state through hydration; the first lock-screen unlock shows the disc and rows) |
| News articles, inline perspectives, note export, stop (v0.50) | `ob.tour` | covered (`onboard.tour_news_body` updated; Perspectives runs inside stories) |

## 4. Rules for onboarding changes
- Every step after `ob.profile.create` is skippable and has a default that is safe to keep.
- A default that collects data or sends data to the cloud is shown in `ob.privacy` with the same warning text as Settings (same i18n key).
- Steps are per profile where the setting is per profile. A profile created from Settings gets the per-profile steps too.
- Nothing in onboarding renders while locked, and a demo or guest path never lists saved conversations or bookmarks.
- Strings live under `onboard.*` in `src/i18n/catalog.ts`; tokens only; no em or en dashes.
