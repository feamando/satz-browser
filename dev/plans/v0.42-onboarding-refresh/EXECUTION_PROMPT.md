# Execution prompt: Onboarding Refresh v0.42 (for Antigravity / Gemini / Claude Code), autonomous

> Owner note: start this run only when no other agent run is editing the tree. It can run before or after v0.41 (browsing history). The `ob.privacy` history rows and the history import depend on v0.41: include them if v0.41 has shipped, and otherwise leave the registry hooks for v0.41's M9.

Implement `dev/plans/v0.42-onboarding-refresh/v1.md` from M0 to M9 in one run. Do not ask questions and do not wait for approval at any point. Where the plan leaves a choice open, use the decisions below, record them, and continue.

Create `dev/versions/NOTES_v0.42.md` at the start and keep it current. It holds:
- decisions taken;
- exit-check output per milestone;
- the A1 to A12 fix status;
- timing numbers;
- findings;
- items not verified;
- deviations;
- changed files.

Update `dev/plans/v0.42-onboarding-refresh/tasks.md` as each item lands. Mark an item done only after its check has run and you have seen the output.

## Read first
1. `dev/plans/v0.42-onboarding-refresh/AUDIT.md` and `v1.md`, all of both. Where the plan and the code disagree, the code is right: record the difference in NOTES and follow the code.
2. `dev/docs/ONBOARDING.md`, the surface map you will keep in sync, and `dev/agents/hooks/plan_onboarding_check.py`, the planning gate your registry must agree with.
3. `dev/agents/INSTRUCTIONS.md` (all invariants, including 6 and 7), `dev/agents/core_dev_flows.md`, and these skills:
   - `satz-ui-design-i18n`
   - `satz-profile-portable-state`
   - `satz-privacy-telemetry`
   - `satz-cross-platform-shell`
   - `satz-eval-auditor`
4. Plans to read:
   - `dev/plans/v0.14-first-run-onboarding/v1.md` (original design);
   - `dev/plans/v0.39-locked-state/v1.md` and `dev/versions/NOTES_v0.39.md` (lock, guest, startup lock);
   - `dev/plans/v0.40-profile-harness-unified-feed/v2.md` §2.8 (personalization settings and warnings);
   - `dev/plans/v0.35-password-vault/v1.md` (CSV importer);
   - `dev/plans/v0.23-device-unlock/v1.md`;
   - `dev/plans/v0.41-browsing-history-autosuggest/v1.md` §2.8 and §5.
5. Existing code:
   - **Onboarding:**
     - `src/onboarding.ts`, entire file.
     - `src/main.ts`: `openProfileGateOrOnboarding`, `enterOnboardingDemoMode`, the `fromOnboarding` handling, the onboarding Escape handling, `maybeAutoOfferDeviceUnlock`, `performProfileUnlockOrCreate`.
   - **Lock, guest and device unlock:**
     - `src/lock.ts`: `exitStartupLockForOnboarding`, `enterGuestSessionFromStartupLock`, `enterLockedState`.
     - `src/lock_screen.ts`, `src/device_unlock.ts`.
   - **Surfaces that anchor or show onboarding:**
     - `src/rail.ts`: `renderV2WorkNavRow`, `renderConversationRow`, the tour anchors.
     - `src/start.ts` (demo card), `src/tabs.ts` (`syncWebviewsNow`), `src/knowledge.ts` (Settings profiles, lock, personalization).
     - `src/state.ts`: onboarding state, `hasAnyGenerativeModelConfigured`, updater defaults.
     - `src/i18n/index.ts` (`normalizeLangTag`, bootstrap).
   - **Sidecar:**
     - `sidecar/satz_models.py`: cloud providers catalog, cloud disclosure, `/profile/guest`, `/profile/lock`, the profile switch copy of `cloud_*`.
     - `sidecar/satz_profile_bundle.py`, `sidecar/satz_password_import.py`.
   - **Probes and lint:** `scripts/design_probe.mjs` (the onboarding and lock probes), `scripts/design_lint.py`.
6. `security-private/ONBOARDING_FINDINGS_2026-12-25.md` (SATZ-54 fix direction). It is read-only for you: do not edit it, and never copy its details into any public file, commit text or NOTES. In public files, write only "harden the onboarding entry from the startup lock (SATZ-54)".
7. Run `python3 scripts/dev_brain.py search "onboarding first run tour profile setup" --neighbors` and read what it returns.

## The working tree may not be clean
Build on top of whatever is there:
- Never revert, stash, reset, checkout or reformat existing changes.
- Do not change version numbers in `package.json`, `src-tauri/Cargo.toml` or `src-tauri/tauri.conf.json`.
- Do not edit existing `CHANGELOG.md` entries.
- Do not write to `security-private/`, and never write security-vulnerability details anywhere public (INSTRUCTIONS.md invariant 6).
- Never write absolute paths containing the OS username into any file.

## Decisions (already taken, do not ask)
Record these under "Decisions taken" in NOTES (v1.md §6):
1. **D1 order:** `ob.language` (inside Welcome), `ob.profile.create`, `ob.unlock`, `ob.models`, `ob.privacy`, `ob.import`, `ob.interests`, then Home with `ob.checklist`.
2. **D2 defaults:** onboarding discloses and lets the user change the v0.40, v0.41, updater, notification and telemetry defaults, but changes none of them. It reuses the Settings i18n keys and controls.
3. **D3 interests:** chips create news topic follows through the existing follow API. There is no new profile-model input path and no interests screen.
4. **D4 demo:** "Try without a profile" is always a guest session (ephemeral). Creating a profile from it offers to keep the session's chats.
5. **D5 tour:** re-anchored, offered from `ob.checklist`, never automatic. A missing anchor skips that stop.
6. **D6 mail:** connecting mail is a checklist item, not a step.
7. **D7 imports:**
   - Explicit per item.
   - Passwords come only from CSV exports, through the v0.35 importer.
   - Bookmarks come from Chromium JSON, Firefox `places.sqlite`, Safari `Bookmarks.plist` (with a file picker fallback) and Netscape HTML.
   - Source files are copied to temp and opened read-only and immutable. Never request Full Disk Access programmatically.
8. **D8 versioning:**
   - Onboarding schema version 2.
   - Per-profile `satz_meta.onboarding`, and install-wide `localStorage["satz.ui.onboarding"]`.
   - Migration from `satz.ui.onboardingTourDone` per v1.md §2.6.
   - Existing profiles get `ob.whatsnew`, not the full flow.
9. **D9 flag:** `onboarding.v2` (`isOnboardingV2Enabled()`). The M1 fixes are unflagged. The flag is on at M9.
10. **D10 recommended cloud model:**
    - Add a `recommended: true` flag to one general chat model per provider in the sidecar catalog.
    - Fallback: the cheapest general chat model by catalog price tier, then the first entry.
    - The select is always visible before Continue.
11. **D11 topics:** 24 chips in `sidecar/data/onboarding_topics.json`, as i18n keys with English text. Cover broad areas (technology, science, business, design, health, sports, travel, food, music, film, gaming, climate, politics, finance, education, parenting, books, art, cars, space, programming, AI, startups, local news).

If you meet a decision the plan does not cover, choose the option that is more private, explains itself, keeps existing behavior working, and keeps the flow short. Record it with the reason and continue.

## Invariants (every milestone)
- **Lock and guest:**
  - Nothing in onboarding renders while locked.
  - A lock during any step saves and clears the onboarding UI state, and it resumes after unlocking the same profile.
  - No Demo, guest or startup-lock path ever renders saved conversations or bookmarks. Probe-assert this on every branch.
  - The sidecar guest flag is off after any successful create or import.
- **PIN handling:** the PIN lives only in the create step's memory until `ob.unlock` finishes or is skipped, then it is cleared. It is never written to `localStorage`, `satz_meta`, telemetry or logs.
- **Network:** no request during onboarding that the user did not start (a model download, a cloud key test, an import). The probe records requests and asserts this.
- **Same keys as Settings:** `ob.privacy` rows write exactly the keys Settings writes, and show the Settings warning strings.
  - **Default-on constant:** add a `DEFAULT_ON_DATA_SETTINGS` constant (TS + test) listing every default-on data or cloud setting.
  - **Test:** a test fails if a Settings control for a key in that list is not reachable from `ob.privacy`.
- **Registry and surface map parity:**
  - `src/onboarding_steps.ts` and the `dev/docs/ONBOARDING.md` step table agree.
  - Every tour anchor id exists in the renderers.
  - `scripts/onboarding_surface_check.py` enforces both and runs in `dev/agents/hooks/release_gate.py`.
- **Backward compatibility:**
  - `.satzprofile` import from onboarding works.
  - Existing profiles are never forced through the full flow.
  - The old tour flag migrates.
  - Settings profile creation keeps working, and now also shows the per-profile sheet.
- **Design system:**
  - Tokens only: no raw hex, rgb or hsl, no gradients, no em or en dashes in UI copy.
  - Strings go under `onboard.*` in `src/i18n/catalog.ts`, and `node scripts/i18n_extract.mjs --check` must pass.
  - New components (step shell, privacy row group, checklist card, whatsnew card, import source row) are registered in `docs/design/COMPONENTS.yaml`.
  - `scripts/design_lint_baseline.json` may only shrink.
  - Respect reduced motion and RTL, at 390 px and 1200 px.
  - Follow the ARIA tabs and dialog patterns.
- **Telemetry:** counts only (v1.md §2.7). Assert that no names, paths, browser profile names or topic text appear.
- **Tests use synthetic data only.**
  - Fixture bookmark files (Chromium JSON, Firefox `places.sqlite`, Safari plist, Netscape HTML) are generated under `scripts/fixtures/onboarding_v2/`, with invented sites.
  - Never read real browser profiles or the app data directory in tests.
  - Use `SATZ_MEMORY_KEYRING=1`.
- **Platform parity:**
  - Browser detection paths cover macOS and Windows.
  - Device unlock uses the existing macOS and Windows paths.
  - If Windows cannot be run here, keep it symmetric and record "Windows not built".
- **Dependencies:** prefer none (`plistlib` is stdlib). If one is needed, pin it exactly, at least 2 weeks old, and list it in NOTES with its license.
- **Do not commit, push, tag or publish.** Leave every change in the working tree.
- **`../sgs` is read-only.**

## Milestones
Each milestone ends when its exit check (v1.md §3) passes. Record the check output in NOTES and move straight to the next.

- **M0 · Prototype:** `docs/design/v2/onboarding-v2.html`.
- **M1 · Fixes:**
  - v1.md §2.3 in full, on the current flow and unflagged.
  - Build the `--check-onboarding` probe mode first, with failing assertions for A1, A2, A3, A4 and A5. Then fix the code until they pass.
- **M2 · Registry and state:** v1.md §2.5 and §2.6, plus `scripts/onboarding_surface_check.py` wired into the release gate.
- **M3 · Language, welcome, profile, unlock.**
- **M4 · Models refresh.**
- **M5 · Privacy:**
  - Include the v0.41 history rows only if v0.41 has shipped (the `history.enabled` setting exists). Otherwise register the row slot and record it.
  - Exit: `python3 dev/agents/hooks/plan_onboarding_check.py --all` passes, together with the `DEFAULT_ON_DATA_SETTINGS` test.
- **M6 · Import:** include the v0.41 history import when `sidecar/satz_history_import.py` exists. If v0.41 created `satz_browser_sources.py`, reuse and extend it; otherwise create it here.
- **M7 · Interests, demo and second profile.**
- **M8 · Checklist, what's new and tour.**
- **M9 · Eval and rollout:**
  - Turn `onboarding.v2` on.
  - Measure time-to-Home with defaults (probe, scripted input) and record it.
  - Rewrite `dev/docs/ONBOARDING.md` (shipped statuses, registry, `introducedIn`, the `DEFAULT_ON_DATA_SETTINGS` rule), and update `dev/docs/SYSTEM_OVERVIEW.md`.
  - Implement the plan's §5 "Onboarding impact" surface-map update exactly.
  - Write the owner checks (v1.md §4.3) in NOTES as "owner to run".
  - Do not tag, publish or push.

## Hard stops (the only reasons to stop before M9)
- **A safety invariant cannot be met:** the guest/demo/startup-lock assertions, the PIN handling, or no unrequested network. Leave `onboarding.v2` **off**, keep the M1 fixes, and record the gap.
- **Data at risk:** a change would delete or corrupt existing profiles, vaults, conversations or bookmarks, and no additive path exists. Stop and record the exact risk.
- **Outside the working tree:** a required change is outside it (commit, push, CI).

Everything else is handled by taking the default and continuing. A failing test is a reason to fix the code, not to stop. Record anything not verified and move on.

## Verification commands (macOS paths; use `.venv\Scripts\python.exe` on Windows)
- **Onboarding:**
  ```
  SATZ_MEMORY_KEYRING=1 SATZ_DISABLE_AUTO_NEWS_SYNC=1 .venv/bin/python -m unittest \
    sidecar.test_onboarding_state sidecar.test_bookmark_import -v
  ```
- **Regression:**
  ```
  SATZ_MEMORY_KEYRING=1 SATZ_DISABLE_AUTO_NEWS_SYNC=1 .venv/bin/python -m unittest \
    sidecar.test_settings_tools sidecar.test_profile_transfer sidecar.test_password_vault \
    sidecar.test_telemetry sidecar.test_satz_models sidecar.test_i18n sidecar.test_dev_brain -v
  ```
  Then the full list in `dev/agents/core_dev_flows.md`.
- **Rust:** `export PATH=/opt/homebrew/opt/rustup/bin:$PATH && cargo test --manifest-path src-tauri/Cargo.toml`
- **Frontend:** `npm run build`, `node scripts/i18n_extract.mjs --check`, `python3 scripts/design_lint.py`, `python3 scripts/validate_components_registry.py`
- **Probes:** `node scripts/design_probe.mjs --check-onboarding`, plus every existing mode the script supports (it must still pass), including `--check-lock-screen` and `--check-feed-v2`.
- **Surface and planning gates:** `python3 scripts/onboarding_surface_check.py`, `python3 dev/agents/hooks/plan_onboarding_check.py --all`
- **Security scan:** `python3 scripts/security_audit.py scan --mode all`
- **Release gate:** `python3 dev/agents/hooks/release_gate.py`
- **Dev Brain:** `python3 scripts/dev_brain.py reindex && python3 scripts/dev_brain.py monitor && python3 scripts/dev_brain.py eval --min-mrr 0.80 --min-recall5 0.90`

## Final report
Write it into NOTES and summarise it in the final message:
- **Status:** done, partial or blocked per milestone, and whether `onboarding.v2` is on.
- **Defects:** A1 to A12, one line each with the proving probe or test. For A4, write only "SATZ-54 hardened, probe green".
- **Coverage:** the AUDIT.md §4 coverage table rerun, showing each gap closed or still open.
- **Timing:** time-to-Home with defaults, and time per step.
- **Safety:** the probe assertions (guest/demo/startup lock, PIN, no unrequested network), the import read-only proof, and the telemetry assertion.
- **Additions:** new files, components, settings keys, endpoints and dependencies (with versions and licenses).
- **v0.41 interplay:** whether the history rows and history import were included.
- **Checks:** test and check output summaries, with failures verbatim.
- **Decisions:** the decisions taken, and any decision beyond the list above.
- **Not verified:** each item and why (expected: real Touch ID / Windows Hello enrollment, real Safari Full Disk Access, the Windows runtime, the localization review of the topic chips).
- **Deviations** from the plan, with the reason for each.
- **Changed files:** grouped by milestone, kept separate from earlier uncommitted work.
- **Owner review points:** the topic list, the hosted telemetry row, and the time-to-Home result. (D2 was confirmed by the owner on 2026-12-25: cloud summary defaults stay enabled.)
