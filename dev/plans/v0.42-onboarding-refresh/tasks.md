# v0.42 Onboarding Refresh Tasks

- **Plan:** [v1.md](v1.md) · **Audit:** [AUDIT.md](AUDIT.md) · **Execution prompt:** [EXECUTION_PROMPT.md](EXECUTION_PROMPT.md)
- **Status:** Complete (sidecar, tooling and frontend passes done; `onboarding.v2` on by default since M9, 2026-12-26; see [NOTES_v0.42.md](../../versions/NOTES_v0.42.md)). Not verified: real device enrollment, Windows runtime, real Safari Full Disk Access.

## Checklist
- [x] **M0a - Audit, plan & spec:** `AUDIT.md`, `v1.md`, `tasks.md`, `EXECUTION_PROMPT.md`; `dev/docs/ONBOARDING.md` surface map; planning gate `dev/agents/hooks/plan_onboarding_check.py` (prompt hook, Stop gate, release gate, tests); Dev Brain reindex/monitor/eval.
- [x] **M0 - Prototype:** `docs/design/v2/onboarding-v2.html` (every step, second-profile sheet, checklist, whatsnew, tour; light/dark; LTR/RTL; 390/1200 px).
- [x] **M1 - Fixes on the current flow (A1 to A12):** frontend pass; `design_probe.mjs --check-onboarding` (`m1`) green, written first with failing A1/A2/A3/A4/A5 assertions.
  - [x] Tour anchors in `renderV2WorkNavRow` + skip-missing-anchor + clear the webview-hide flag (A1). (probe `m1.tour`: 7 of 7 stops)
  - [x] `btn--primary` in `onboarding.ts` and `mail.ts`; design lint rule for legacy DS v1 classes (A2). (frontend: Continue always primary, probe `m1.create.finishPrimary`; `design_lint.py` PASS)
  - [x] Sidecar guest mode off after create/import from the startup lock (A3). (probe `m1.startupCreate.guestClearedAfterCreate`)
    - [x] Sidecar: `/profile/guest` `{"guest": false}` (or `{"enabled": false}`) clears `guest_session` without a lock. (`sidecar.test_onboarding_state` test_guest_flag_clears_without_lock)
  - [x] Startup-lock onboarding hardening, SATZ-54 (A4). (probe: 0 saved conversations / bookmarks on every startup-lock path, v1 and v2)
  - [x] Lock saves and restores onboarding state (A5). (probe `m1.lockDuringModels`, `v2.lockDuringUnlock`)
  - [x] Hardcoded English to `onboard.*`; localized cloud disclosure (A6); stale copy (A7). (`i18n_extract --check` 0 errors; probe `disclosureLocalized`)
    - [x] Sidecar: provider payload adds `disclosure_key: "settings.cloud_disclosure"` + `disclosure_params {host, provider}`; English text kept. (`sidecar.test_satz_models` TestRecommendedCloudModel)
  - [x] Recommended cloud model (A8); a11y (A9); system language (A10). (probe `m1.cloud`, `m1.welcome`, `m1.focusTrap`)
    - [x] Sidecar A8: `recommended: true` on one model per provider, `recommended_model`, `price_tier`, `recommended_model_for()`, fallback rule. (`sidecar.test_satz_models` TestRecommendedCloudModel)
  - [x] Probe key fix, `--check-onboarding` mode, dead `onboardingDemoMode` state (removed).
- [x] **M2 - Registry & state:** (frontend: `src/onboarding_steps.ts`, `localStorage["satz.ui.onboarding"]`, `/profile/onboarding` client + migration with `legacy_tour_done`, flag `onboarding.v2` default off; `onboarding_surface_check.py --strict` OK) `src/onboarding_steps.ts`, `/profile/onboarding`, migration from the tour flag, bundle merge, `scripts/onboarding_surface_check.py` in `release_gate.py`.
  - [x] Sidecar: `satz_meta.onboarding` record, `GET/POST /profile/onboarding` (unlocked only; locked/guest blocked), v2 record on `/profile/create`, migration to v1 with non-default settings + one-time `legacy_tour_done`, `ONBOARDING_STEP_IDS` equal to the `ONBOARDING.md` table, bundle carry + merge (union, max version), no chat tool writes the state. (`sidecar.test_onboarding_state`)
- [x] **M3 - `ob.language`, `ob.welcome`, `ob.profile.create`, `ob.unlock`.** (probe `v2.welcome`, `v2.create`, `v2.enroll`, PIN scans)
- [x] **M4 - `ob.models` refresh.** (probe `v2.models`)
  - [x] Sidecar: recommended model rule + i18n disclosure fields (see A6/A8 above). (`sidecar.test_satz_models` TestRecommendedCloudModel)
- [x] **M5 - `ob.privacy`** + "default-on data settings" constant and test. (`DEFAULT_ON_DATA_SETTINGS`; `node scripts/onboarding_privacy_check.mjs` OK; probe `v2.privacy`)
- [x] **M6 - `ob.import`:** (frontend: probe `v2.import`, bookmarks written through `add_bookmark`) `satz_browser_sources.py`, `satz_bookmark_import.py`, password CSV guidance, v0.41 history import when present.
  - [x] Sidecar: `satz_bookmark_import.py` (Chromium JSON, Firefox `places.sqlite`, Safari plist, Netscape HTML; temp copy, read-only + immutable, copy deleted; credential stores refused), `GET /bookmarks/import/sources`, `POST /bookmarks/import/parse` (frontend writes via Rust bookmark commands), `satz_browser_sources.py` `logins_export_hint`, `GET /passwords/import/guide`; fixtures `scripts/fixtures/onboarding_v2/`. (`sidecar.test_bookmark_import`)
  - [x] v0.41 history import present (`/history/import/sources`, `/history/import`); reused as is. (`sidecar.test_history_import`)
- [x] **M7 - `ob.interests`, `ob.demo` (guest + keep chats), second-profile sheet.** (probe `v2.interests`, `m1.demo`, `v2.sheet`; Rust `keep_ephemeral_conversations` + cargo test)
  - [x] Sidecar: `sidecar/data/onboarding_topics.json` (24 chips), `GET /onboarding/topics`, `POST /onboarding/interests` (news topic follows via `manage_topic`, no web watch; nothing written while locked/guest). (`sidecar.test_onboarding_state` test_interests_*)
- [x] **M8 - `ob.checklist`, `ob.whatsnew`, re-anchored `ob.tour`, Settings "Set up again".** (probe `v2.checklistEvents`, `v2.whatsnew`, `v2.tour`, `v2.sheet.setupAgain`)
- [x] **M9 - Eval & rollout:** time-to-Home under 60 s, full verification, `onboarding.v2` on, `dev/docs/ONBOARDING.md` statuses, `dev/versions/NOTES_v0.42.md`.
- [x] **Telemetry (v1.md §2.7):** (frontend: counts-only events from the flow, probe `v2.telemetry.clean`)
  - [x] Sidecar: `POST /onboarding/event` counts only (allowlisted step / checklist / tour / import ids, time buckets); no names, paths, browser profile names or topic text. (`sidecar.test_onboarding_state` test_onboarding_telemetry_*)
