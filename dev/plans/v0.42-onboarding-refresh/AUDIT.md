# Onboarding Audit (state at `0.7.8`, 2026-12-25)

- **Scope:** first-run onboarding as implemented today, compared with the v0.14 plan and with every user-facing feature shipped since (v0.15 to v0.40).
- **Feeds:** [v1.md](v1.md) (the v0.42 refresh plan) · [[../../docs/ONBOARDING.md]] (step ids and coverage map) · [[../v0.14-first-run-onboarding/v1.md]] (original plan).
- **Method:** a code read of `src/onboarding.ts`, `src/main.ts`, `src/lock.ts`, `src/lock_screen.ts`, `src/rail.ts`, `src/start.ts`, `src/knowledge.ts`, `src/state.ts` and `src/tabs.ts`, plus the sidecar profile and model paths, `CHANGELOG.md`, the `NOTES_v*.md` files and the probes. Line numbers are as of commit `89b9482`.

**Bottom line:**
- The onboarding is still the v0.14 two-step modal (profile, then optional model) plus a 5-stop sidebar tour.
- No feature shipped after v0.14 added itself to onboarding. The only onboarding edit since then is the v0.39 `isAppLocked()` gate.
- The tour has not shown at all since the v0.31 sidebar renderer.
- The largest gap is consent and disclosure: v0.40 turned on learning, a cloud interest summary, cloud mail and notes summaries, and search personalization by default. Onboarding can turn a cloud model on without showing any of them.

## 1. What exists today
| Step | Code | Behavior |
|---|---|---|
| Gate | `openProfileGateOrOnboarding` (`src/main.ts:1119`) | 0 profiles and nothing unlocked: Welcome in Create mode. Profiles exist and the lock screen is on: startup lock with Create / Import / Guest links (`src/lock_screen.ts:452-456, 536-548`). |
| 1 Welcome | `src/onboarding.ts` | Tabs Create / Upload / Demo. Create asks for a name and a 6-digit PIN (validated at `onboarding.ts:622-633`), then `sidecarCreateProfile` creates the vault, the tour flag is cleared, and the flow goes to step 2 (`main.ts:1458-1463`). Upload uses `renderProfileUploadSectionHtml("onboard")`, skips step 2 and sets the tour as done (`main.ts:1467-1470`). Demo calls `enterOnboardingDemoMode` (`main.ts:1145`). Escape means Demo, or back to the lock when profiles exist (`main.ts:3897-3907`). |
| 2 Models | `onboarding.ts`, `main.ts:1200-1311` | Cloud: pick a provider, paste a key, `sidecarUpdateModelConfig`, which auto-selects the provider's first listed model as the chat model (`main.ts:1217-1224`). Local: 4 hardcoded presets merged with `hf_catalog`, downloaded with `use_as_chat`; or link an existing folder after the trust checkpoint dialog. Skip / Continue / Continue while downloading. |
| Tour | `onboarding.ts:76-110, 831-870` | 5 popovers: mail, news, conversations, bookmarks, settings. Done flag `localStorage["satz.ui.onboardingTourDone"]`. |
| Replay | `knowledge.ts:1773`, `start.ts:1128-1147`, `rail.ts:543-550` | Settings "Replay guided tour", the Home demo card, and the rail "Quick tour" (0 profiles only). |

- **Completion state:** only the tour has a flag, and it is install-wide `localStorage`. Welcome and Models have no completion record; they appear whenever there are 0 profiles.
- **Strings:** 52 `onboard.*` keys (`src/i18n/catalog.ts:1811-1862`), plus the `settings.replay_tour_btn`, `settings.setup_profile_btn` and `lock.*` keys.
- **Styling:** CSS is token-based (`components.css:2856-2958`) and registered (`COMPONENTS.yaml:1187-1204`).
- **Tests:** none at unit level. `scripts/design_probe.mjs:2886-2897` screenshots the modal using a stale key (`satz.onboard_dismissed`, which no longer exists in `src/`). The v0.39 lock probe checks that the modal shows with 0 profiles. Nothing covers the model step, the tour or Demo.

## 2. Plan vs implementation (v0.14)
- **As planned:**
  - the 3 modes, the 2 steps, the 5 tour anchors, and replay in Settings;
  - the demo UI in Home and the rail;
  - profile upload parity in mail, news and drives;
  - the `conv-mail` startup row, the `sgs_root` guard, and the Planck fallback.
- **Missing:**
  - onboarding unit tests (the fallback with no `sgs_root`);
  - RTL beyond popover positioning;
  - `onboardingDemoMode`, which is written (`main.ts:1157, 1173, 1456`) but never read.
- **Unplanned additions:**
  - entry from the v0.39 startup lock, and Demo becoming a guest session when profiles exist;
  - `isAppLocked()` gating;
  - the trust checkpoint for linked folders;
  - the HF catalog merge;
  - "Continue while downloading";
  - the automatic pick of the first cloud model.

## 3. Defects
| Id | Defect | Evidence | Effect |
|---|---|---|---|
| A1 | **Tour never shows** | The v0.31 sidebar renders Mail and News through `renderV2WorkNavRow` (`src/rail.ts:222-315`), which has no `data-onboard-anchor`. The anchors survive only in `renderConversationRow` (`rail.ts:821`), which never draws Mail or News (`rail.ts:163-175`). Step 0 finds no anchor and removes the popover (`onboarding.ts:854-857`). | `onboardingTourStep` stays 0, which keeps every site webview hidden (`src/tabs.ts:1245`) until Escape. The Bookmarks anchor is also missing in guest mode (`rail.ts:443`). |
| A2 | Finish button never primary | `class="btn ${…?"primary":""}"` (`onboarding.ts:546`). `.btn.primary` was removed in DS v2, where the class is now `.btn--primary` (`components.css:4666`). Same pattern at `src/mail.ts:1361`. | The main action looks secondary. Design lint does not catch conditional legacy classes. |
| A3 | Sidecar guest mode sticks after create or import from the startup lock | `exitStartupLockForOnboarding` sets sidecar guest mode (`src/lock.ts:471`). After a successful create, only the UI flag resets (`main.ts:1490`), and the sidecar clears `guest_session` only on `/profile/lock`. | Learning, the feed, the agenda and the profile summary stay suppressed until the next lock. |
| A4 | Startup-lock hardening needed on the onboarding path | Tracked privately as **SATZ-54**. | Fix in v0.42 M1 (neutral public wording until shipped). |
| A5 | Locking during onboarding leaves stale state | `enterLockedState` (`lock.ts:474-560`) does not reset `onboardingStep` or `onboardingTourStep`. | An inactivity lock during step 2 leaves the step stuck on "models", which disables the lock branch in `openProfileGateOrOnboarding` (`main.ts:1125`) and the `start.ts:1748` check. |
| A6 | Hardcoded English | Preset labels and notes (`onboarding.ts:45-69`), provider labels (`:125-176`), `" · gated"` (`:470`), the `"profile"` fallback (`:363`), `"download failed"` (`main.ts:1258`), `"failed to link model"` (`main.ts:1300`), and the English sidecar cloud disclosure (`satz_models.py:2404`) replacing `settings.cloud_disclosure`. | Non-English users see mixed-language steps. |
| A7 | Stale copy | The tour says "Bookmarks" while the sidebar says "Saved" (`catalog.ts:128`). The local tab says "Download Gemma locally" but also lists Qwen and SmolLM. | Confusing. |
| A8 | Cloud model auto-pick | The first entry of `cloud_providers[].models` becomes the chat model. | The order of the catalog decides which model, and cost, a new user gets. |
| A9 | Accessibility | Tabs have `role="tab"` but no `tabpanel`; the modal has no `aria-labelledby`. | Screen reader users get no structure. |
| A10 | Language | The UI starts as `"en"` with no system detection (`src/i18n/index.ts:166`), and there is no picker before Settings. | Non-English users onboard in English. |
| A11 | Per-install vs per-profile | The welcome step depends on the install-wide profile count, and the tour flag is install-wide. A second profile created from Settings (`main.ts:6652, 7822`) passes no `fromOnboarding`, so it gets no model step, no privacy defaults and no tour. The same action from the lock-screen "Create profile" gets both and resets the tour flag for everyone. On profile switch, `cloud_*` and `model_role_*` settings are copied into the new profile's store (`satz_models.py:1310-1337`). | Inconsistent setup between profiles. |
| A12 | Demo with 0 profiles persists chats | Plain Demo is not a guest session, so its conversations are saved (`ephemeral=0`) and appear in the profile created later. | The user did not choose to keep them. |

## 4. Coverage gaps (features since v0.14)
Sorted by impact on a new user.
| Rank | Feature | Gap | Proposed step |
|---|---|---|---|
| 1 | v0.40 learning, cloud interest summary, cloud mail/notes summaries, search personalization (all on by default "with warning") | Never shown. The onboarding cloud step turns a cloud model on without any of the `settings.pers_*` warnings (`catalog.ts:2445-2457`). | `ob.privacy` |
| 2 | v0.9 language | No picker or detection | `ob.language` |
| 3 | v0.23 Touch ID / Windows Hello | Never offered after PIN creation (Settings > Profiles only, `src/device_unlock.ts:114`). `deviceAuthEnroll(profileId, pin)` exists. | `ob.unlock` |
| 4 | v0.35 password vault, CSV import | Not mentioned; importing from another browser is a natural first-run action | `ob.import` |
| 5 | v0.22 to v0.34 news sources and interests | Only tour copy. Interests are captured later in the News Settings chat (`main.ts:7073`). | `ob.interests` (topic follows) |
| 6 | v0.39 inactivity lock | Defaults (30 min, lock on sleep, `Cmd+Option+L` / `Ctrl+Alt+L`) never shown | One line in `ob.unlock` |
| 7 | v0.16 auto-update, v0.13 local diagnostics | Auto-check and auto-download are on by default (`src/state.ts:474-496`) and not disclosed | `ob.privacy` |
| 8 | v0.36 notifications and site permissions | OS notifications are on with a lazy OS prompt; site permission bars are not explained | `ob.privacy` line, `ob.checklist` |
| 9 | v0.20/21 mail and contacts | No connect step; the mail cold-start cards appear only later | `ob.checklist` |
| 10 | v0.32/v0.38 notes, v0.25 voice | No tour stop | `ob.tour`, `ob.checklist` |
| 11 | v0.33 sidebar (Saved, Pinned, Archived) | Tour copy is stale | `ob.tour` |
| 12 | v0.41 browsing history (planned) | New default (history on, 90 days) | `ob.privacy`, `ob.import`, `ob.checklist` |

## 5. Why it drifted
- No plan after v0.14 had to say what it changes for a first-run user. Since 2026-12-25 every plan from v0.41 on must, through `dev/agents/hooks/plan_onboarding_check.py`, which is wired into the prompt hook, the Stop gate and `release_gate.py`.
- Tour anchors are plain attributes with no test. A renderer swap removed them silently. v0.42 adds an anchor-presence probe.
- Completion is not versioned. There is no way to show existing users only the steps added later. v0.42 adds a per-profile record with versioned steps.
