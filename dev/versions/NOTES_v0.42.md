# Satz v0.42 Notes: Onboarding Refresh

- **Plan:** [v1.md](../plans/v0.42-onboarding-refresh/v1.md) · **Audit:** [AUDIT.md](../plans/v0.42-onboarding-refresh/AUDIT.md) · **Tasks:** [tasks.md](../plans/v0.42-onboarding-refresh/tasks.md) · **Execution prompt:** [EXECUTION_PROMPT.md](../plans/v0.42-onboarding-refresh/EXECUTION_PROMPT.md)
- **Base state:** uncommitted work on top of `0.7.8` plus the uncommitted v0.41 passes (version numbers untouched).
- **Passes:** sidecar (this section's author), frontend (`src/`, separate pass), tooling and design (`scripts/*.py`, `docs/design/`, separate pass). Each pass records its own milestones below.
- **Status (final, M9, 2026-12-26):** all milestones done; `onboarding.v2` is **on by default** (`ONBOARDING_V2_DEFAULT = true` in `src/state.ts`). See "Tooling pass" and "M9 rollout" at the end.
- **Status (sidecar pass):** sidecar parts of M2 (state, migration, bundle merge), M1 A3 (guest flag), M4 (recommended model, i18n disclosure), M6 (bookmark parser, sources, password guides), M7 (interests) and the §2.7 telemetry are done and tested. The `onboarding.v2` flag is frontend-owned and not touched here.

---

## Decisions taken

Recorded from EXECUTION_PROMPT.md (v1.md §6). D2 was confirmed by the owner on 2026-12-25: the cloud interest summary and cloud mail and notes summaries stay enabled by default.

1. **D1 order:** `ob.language` (in Welcome), `ob.profile.create`, `ob.unlock`, `ob.models`, `ob.privacy`, `ob.import`, `ob.interests`, then Home with `ob.checklist`.
2. **D2 defaults:** onboarding discloses and lets the user change the v0.40, v0.41, updater, notification and telemetry defaults; it changes none of them.
3. **D3 interests:** chips create news topic follows through `news.manage_topic` (a v0.40 D8 user-action source). No new profile-model path.
4. **D4 demo:** always a guest session; keep-chats on create (frontend/Rust).
5. **D5 tour:** re-anchored, offered from `ob.checklist`, never automatic.
6. **D6 mail:** a checklist item, not a step.
7. **D7 imports:** explicit per item; passwords only from CSV exports (v0.35 importer); bookmarks from Chromium JSON, Firefox `places.sqlite`, Safari `Bookmarks.plist` (picker fallback) and Netscape HTML; sources copied to temp and opened read-only and immutable; Full Disk Access is never requested.
8. **D8 versioning:** schema version 2; per-profile `satz_meta.onboarding`; install-wide `localStorage["satz.ui.onboarding"]` (frontend); migration per v1.md §2.6.
9. **D9 flag:** `onboarding.v2` (frontend).
10. **D10 recommended cloud model:** `recommended: true` on exactly one model per provider; fallback cheapest general chat model by price tier, then the first entry.
11. **D11 topics:** 24 chips in `sidecar/data/onboarding_topics.json`.

### Sidecar decisions beyond the list (more private / self-explaining / backward compatible)
- **S1 new vs existing profiles:** `/profile/create` writes a version-2 record (`completed: ["ob.profile.create"]`) right after the profile exists. A profile without a record (created before v0.42, or imported from an older bundle) is an existing profile: GET returns a migration preview (`exists: false`, version 1) without writing, and the first POST writes it, applying `legacy_tour_done` once. Later POSTs ignore `legacy_tour_done`.
- **S2 migration rules:** `ob.profile.create` always; `ob.models` when `model_role_chat` is set or a provider has a cached model list; `ob.privacy` when any personalization key differs from its default (`pause_learning=1`, `personalization_share_cloud=0`, `personalization_search_rewrite=0`, `personalization_mail_notes_mode=local_only`) or a v0.41 `history.enabled` / `history.retention_days` / `search.remote_suggest` value differs from `satz_history.SETTINGS_DEFAULTS`; `ob.interests` when the profile has a non-suppressed news topic. `ob.unlock` is not inferred (device enrollment lives in the Rust host): the frontend posts `completed: ["ob.unlock"]` when `deviceAuthIsEnrolled` is true. `ob.import` has no reliable signal and stays open.
- **S3 gating:** `/profile/onboarding`, `/onboarding/interests`, `/bookmarks/import/*` and `/passwords/import/guide` answer only for the unlocked, non-guest profile whose store is bound (`reason: "locked" | "guest"`). `/onboarding/topics` (static list) and `/onboarding/event` (counts only) also work before a profile exists, because `ob.welcome` and `ob.profile.create` run then.
- **S4 interests without network:** follows are created with `watch: false` (no web watch, so no polling request) and `recluster: false`; feeds matching the topic are enabled for the next regular sync. Localized chip labels (`labels: {id: text}`) become the follow name, so a German user follows "KI", not "AI". Custom topics: at most 10, 60 characters each.
- **S5 telemetry allowlist:** `/onboarding/event` maps every field to a closed list (step ids, checklist ids, tour stop ids, import kinds, time buckets). Any other field is dropped; an unknown value rejects the event (400). The `interests_saved` event carries only counts.
- **S6 bookmark split:** bookmarks live in the Rust `satz.db`, so the sidecar only parses: `POST /bookmarks/import/parse` returns normalized items and the frontend writes them through the existing Rust bookmark commands, idempotent by URL plus folder. Items without folders get the `default_folder` hint (`onboard.import.from_browser` with `{browser}`, or `onboard.import.from_file`). The parser already drops duplicates by URL plus folder, so a second parse is identical.
- **S7 root containers:** Chromium `bookmark_bar` / `other` / `synced`, Firefox `menu` / `toolbar` / `unfiled` / `mobile`, Safari `BookmarksBar` / `BookmarksMenu` and the Netscape toolbar / unfiled `H3` are containers, not folders: their direct children get `folder_path: []`. Firefox tag pseudo-folders and Safari `History` are skipped; the Safari Reading List becomes the folder `Reading List`. Only `http` / `https` URLs are kept (bookmarklets and `place:` queries are skipped and counted).
- **S8 credential stores:** the parser refuses `Login Data`, `logins.json`, `key3.db` / `key4.db`, `signons.sqlite`, cookie stores, `Web Data`, `Local State`, `cert9.db` and keychain files by name, even when picked by hand.
- **S9 recommended model:** cloud models are discovered live per provider (there is no static model catalog in the sidecar), so the "catalog" is `CLOUD_RECOMMENDED_PATTERNS` in `satz_models.py`: slug patterns in preference order (Gemini `gemini-3.5-flash`, Anthropic `claude-haiku-*`, OpenAI `gpt-*-mini`, Mistral `mistral-small-latest`), the newest matching slug wins. The fallback price tier comes from slug tokens (`lite`, `nano`, `mini`, `haiku`, `small` = 1; `pro`, `opus`, `large`, `ultra`, `max` = 3; else 2). "General chat" excludes embedding, audio, image, code, OCR, search and o-series reasoning models.
- **S10 `/profile/guest`:** the existing `{"guest": false}` already cleared the flag without a lock; `{"enabled": false}` is now accepted as an alias. The frontend's `sidecarSetGuestMode(false)` sends `{"guest": false}` and needs no change.

## Routes and payloads (sidecar, for the frontend)
- `GET /profile/onboarding` -> `{ok, available, reason?, exists, schema_version: 2, onboarding: {version, completed[], skipped[], checklist{}, tour, completed_at}, step_ids[], checklist_ids[]}`; locked or guest: `{ok: true, available: false, reason, onboarding: null}`.
- `POST /profile/onboarding` body (all optional): `{completed: [ids], skipped: [ids], checklist: {item: "done" | "dismissed" | null}, tour: "offered" | "done" | "dismissed", version: 1 | 2, finished: true, reset: true, legacy_tour_done: bool}` -> `{ok, migrated, onboarding}`; 400 on an unknown id or value; 403 while locked or guest. `completed` and `skipped` add (completed wins); `reset` ("Set up again") keeps only `ob.profile.create` / `ob.profile.import`.
- Checklist ids: `finish_setup`, `mail`, `notes`, `voice`, `command_bar`, `notifications`, `history`, `tour`. Tour stop ids (telemetry): `feed`, `mail`, `news`, `notes`, `saved`, `command_bar`, `settings`.
- `POST /profile/guest` `{"guest": false}` or `{"enabled": false}` -> `{ok, guest_session: false}` (no lock).
- `GET /models/config` (existing payload; also the `model_config` block of `/health` and the POST `/models/config` replies) -> each `cloud_providers[]` entry adds `recommended_model` (model id or ""), `disclosure_key: "settings.cloud_disclosure"`, `disclosure_params: {host, provider}`, and each model adds `price_tier`; exactly one model has `recommended: true`. `privacy_disclosure` (English) is kept.
- `GET /bookmarks/import/sources` -> `{ok, sources: [{id, browser, label, profile, kind, kinds: ["bookmarks"], readable, needs_picker}]}` (no paths).
- `POST /bookmarks/import/parse` `{source_id}` or `{path, kind?: "chromium" | "firefox" | "safari" | "html", browser_label?}` -> `{ok, kind, items: [{title, url, folder_path: [names]}], count, folders, has_folders, skipped, truncated, default_folder: {i18n_key, params}, browser?}`; unreadable: `{ok: false, error: "not_readable", needs_picker: true}`.
- `GET /passwords/import/guide` -> `{ok, guides: [{browser, label, i18n_key: "onboard.import.pw_guide.<browser>", csv_format}]}` with a final `other` entry (`onboard.import.pw_guide.other`). Then the existing `/passwords/import/preview` and `/commit`.
- `GET /onboarding/topics` -> `{ok, topics: [{id, i18n_key: "onboard.topic.<id>", en, query}]}` (24).
- `POST /onboarding/interests` `{topic_ids: [id], labels?: {id: localized}, custom?: [text]}` -> `{ok, followed: [{id, topic_id}], count}`; 403 while locked or guest.
- `POST /onboarding/event` `{event, step?, ms?, kind?, ok?, item?, state?, stop?}`; events `step_shown`, `step_completed`, `step_skipped`, `step_back`, `import_started`, `import_completed`, `checklist_item`, `tour_stop_shown`; kinds `passwords`, `bookmarks`, `history`, `profile`; time buckets `lt_5s`, `5_15s`, `15_30s`, `30_60s`, `1_3m`, `gt_3m`.
- i18n keys the frontend must add: `onboard.topic.<id>` (24), `onboard.import.pw_guide.{chrome,edge,brave,arc,vivaldi,chromium,firefox,safari,other}`, `onboard.import.from_browser` (`{browser}`), `onboard.import.from_file`.

## Exit checks (sidecar pass)
- **M2 state:** `sidecar.test_onboarding_state` (read/write only when unlocked, guest blocked, new profile at v2, migration rules, legacy tour flag once, bundle carry + merge, step ids equal the `ONBOARDING.md` table, no chat tool writes the state).
- **A3:** `sidecar.test_onboarding_state.OnboardingRouteTests.test_guest_flag_clears_without_lock`.
- **M4:** `sidecar.test_satz_models.TestRecommendedCloudModel` (pattern, fallback tier, ties, payload, i18n disclosure).
- **M6:** `sidecar.test_bookmark_import` on synthetic Chromium / Firefox / Safari / Netscape fixtures from `scripts/fixtures/onboarding_v2/bookmark_fixtures_v2.py`: same 4 items from every format, source SHA-256 and mtime unchanged, temp copy deleted, idempotent, credential stores refused, macOS + Windows source layouts, routes gated.
- **M7 interests:** `test_interests_create_follows_only_when_unlocked` (follows created, no web watch, idempotent, nothing written while locked or guest).
- **Telemetry:** `test_onboarding_telemetry_has_no_names_paths_profiles_or_topic_text`.
- **Regression run:** see "Checks" below.

## Checks
- `SATZ_MEMORY_KEYRING=1 SATZ_DISABLE_AUTO_NEWS_SYNC=1 .venv/bin/python -m unittest sidecar.test_onboarding_state sidecar.test_bookmark_import sidecar.test_settings_tools sidecar.test_profile_transfer sidecar.test_password_vault sidecar.test_telemetry sidecar.test_satz_models sidecar.test_satz_news sidecar.test_history sidecar.test_history_import sidecar.test_i18n sidecar.test_dev_brain -v`: 194 tests; one failure before the Dev Brain reindex, verbatim: `FAIL: test_dev_brain_monitor_integrity_and_readonly_queries ... 'stale_files': ['dev/versions/NOTES_v0.42.md']` (this new file was not yet indexed). After `dev_brain.py reindex`, `sidecar.test_dev_brain` was rerun on its own: 27 tests OK. All other modules passed.
- `python3 scripts/security_audit.py scan`: `OK (814 files scanned in mode=all, 0 findings)`.
- `dev_brain.py reindex && monitor`: `ok: true`. Note: system `python3` reindexes with the `hash-256` fallback encoder; the index was re-run with `.venv/bin/python` so it keeps the `planck` encoder used by the last eval.
- New suites: `sidecar.test_onboarding_state` 12 tests OK; `sidecar.test_bookmark_import` 8 tests OK; `sidecar.test_satz_models.TestRecommendedCloudModel` 2 tests OK.

## Findings
- The v0.41 history fixture module is `scripts/fixtures/history_v1/generate_fixtures.py`; a second module with the same name on `sys.path` shadows it in a combined unittest run. The v0.42 fixture module is named `bookmark_fixtures_v2.py` for that reason.
- `_resolve_ready_cloud_model` (the effective chat model when no role is set) still takes the first cached model of the first keyed provider. Left unchanged so existing users keep their model; onboarding sets the role explicitly from `recommended_model`.
- Firefox keeps recent bookmark writes in `places.sqlite-wal` while it runs. Like the v0.41 history importer, only the main file is copied and opened `immutable=1`, so very recent bookmarks may be missing until Firefox checkpoints. Copying the WAL would need a non-immutable open of the copy; left as is.
- The profile switch copies `cloud_*` / `model_role_*` keys from the previous profile into a profile that lacks them (`_refresh_active_profile_brain`), so the `ob.models` migration rule can count a copied role as completed. Harmless (the step is optional), recorded.

## Not verified (sidecar pass)
- Real browser profiles (by rule): only synthetic fixtures and injected homes were read.
- Real Safari without Full Disk Access: covered by a mocked `is_readable`; `Path.exists()` on a TCC-protected folder is expected to return False, which makes the source `needs_picker`.
- Windows runtime: Windows source layouts are tested with injected `LOCALAPPDATA` / `APPDATA` on macOS; Windows not run.
- The localization review of the 24 topic chips (owner).

## Deviations
- **Catalog flag:** v1.md says "`recommended` flag in the cloud provider catalog". The sidecar has no static model list (models come live from each provider), so the flag is computed on the discovered list from slug patterns (S9). The payload shape is what the plan asks for.
- **Bookmark write path:** the plan has the importer write into `satz.db` through Rust commands; the sidecar cannot reach `satz.db`, so it parses and the frontend writes (S6).

## Changed files (sidecar pass)
- New: `sidecar/satz_onboarding.py`, `sidecar/satz_bookmark_import.py`, `sidecar/data/onboarding_topics.json`, `sidecar/test_onboarding_state.py`, `sidecar/test_bookmark_import.py`, `scripts/fixtures/onboarding_v2/bookmark_fixtures_v2.py`, `dev/versions/NOTES_v0.42.md`.
- Changed: `sidecar/satz_models.py` (route dispatch, `/profile/create` record, `/profile/guest` alias, recommended model helpers and payload fields), `sidecar/satz_browser_sources.py` (`logins_export_hint`, `password_export_guides`), `sidecar/satz_profile_bundle.py` (onboarding merge in `_merge_satz_meta`), `sidecar/test_satz_models.py` (`TestRecommendedCloudModel`), `dev/plans/v0.42-onboarding-refresh/tasks.md`.

---

## Frontend pass (`src/`, probe, Rust "keep chats")

- **Status:** M1 done (unflagged); M2 to M8 frontend done behind `onboarding.v2` (`isOnboardingV2Enabled()`, `src/state.ts`, **default off**; the main session flips it after verifying, M9). Not committed.
- **Flag on for testing:** `localStorage["onboarding.v2"] = "true"` (the probe does this per scenario).

### Defects (A1 to A12)
- **A1 tour:** static anchors `mail` / `news` / `notes` in `renderV2WorkNavRow`, `saved` on the Saved header, `feed` and `command_bar` on Home, `settings` on the rail; stops from `ONBOARDING_TOUR_STOPS`; a missing anchor is skipped and the tour ends when none is left; `syncWebviewsNow` hides webviews only while a popover exists. Probe `m1.tour.shown` = all 7 stops (before: `[]`).
- **A2 primary:** the models Continue is always `btn--primary` (before: secondary). `design_lint.py` PASS.
- **A3 guest flag:** after a create or import that started from the startup lock or a guest session, `sidecarSetGuestMode(false)` runs before the profile rebinds; Escape from that path back to the lock also clears it. Probe `guestCalls: [true, false]` (before: `[true]`).
- **A4:** SATZ-54 hardened, probe green.
- **A5 lock:** `enterLockedState` saves `{step, mode, tab, tourStep, flow}` in RAM for the unlocked profile, clears it, and `exitLockedState` restores it for the same profile. Probe `m1.lockDuringModels.resumed`, `v2.lockDuringUnlock.resumed` (before: false).
- **A6 English:** preset notes, provider labels, the gated suffix, the profile fallback, the download/link errors moved to `onboard.*`; the cloud disclosure is `settings.cloud_disclosure` from `disclosure_key` / `disclosure_params`.
- **A7 copy:** "Download a local model"; tour "Saved"; tour titles shortened.
- **A8 model:** `pickRecommendedCloudModel()` (sidecar `recommended_model`, then `recommended`, then cheapest `price_tier`, then first) for the auto-selected role and the preselected option; the select shows once connected, before Continue. Probe: `role_chat` = recommended, never `models[0]`.
- **A9 a11y:** tablist/tab/tabpanel with `aria-controls` / `aria-labelledby`, roving tabindex + arrow keys (mirrored in RTL), dialog `aria-labelledby`, Tab focus trap, focus returns to the trigger on close; model cards are a radiogroup.
- **A10 language:** `#onboard-lang-select` in Welcome preselected from `navigator.languages`; system detection switches locally once (no background translation), an explicit choice sets `language_done`.
- **A11 per profile:** creating a profile no longer resets the install-wide tour flag; v2: profiles created from Settings / Home / rail run the per-profile steps as a sheet; per-profile tour and checklist state in `/profile/onboarding`.
- **A12 demo:** "Try without a profile" is always a guest session (0 profiles too); Create from the guest session offers "Keep the N chats" (`keep_ephemeral_conversations`, run before the ephemeral cleanup).
- **Also:** `onboardingDemoMode` removed (dead); stale probe key `satz.onboard_dismissed` replaced in `--check-all-screens`; profile delete error `class="muted danger"` (no DS v2 style) is now `banner danger` with `role="alert"`.

### What shipped per milestone
- **M1:** above, unflagged.
- **M2:** `src/onboarding_steps.ts` (15 ids equal to the `ONBOARDING.md` table, `introducedIn`, `perProfileSetup`, `isAvailable`, render/bind through `registerOnboardingStepRenderers`, `ONBOARDING_TOUR_STOPS`, `DEFAULT_ON_DATA_SETTINGS`); `src/onboarding_v2.ts` (flow, steps, Home cards); install-wide `localStorage["satz.ui.onboarding"] = {version: 2, language_done}`; per-profile record loaded after every unlock; first read of an older profile POSTs the migration with `legacy_tour_done` (from `satz.ui.onboardingTourDone`) and `completed: ["ob.unlock"]` when `deviceUnlockEnrolled`.
- **M3:** Welcome (language, Create / Import / Try), `ob.profile.create` (name, PIN, repeat PIN, keep chats), `ob.unlock` (enrolls with the in-memory PIN, or asks for it again after a lock; lock defaults line with the platform shortcut and a Change link to Settings > Lock).
- **M4:** `ob.models` cards (On this device / Cloud / Decide later) reusing the v1 cloud and local bodies.
- **M5:** `ob.privacy` rows for every `DEFAULT_ON_DATA_SETTINGS` key (`data-ob-setting`), Settings label and warning keys, the same writes as Settings (personalization handler, `/history/settings`, Rust notification settings, updater prefs); cloud rows only with a cloud chat model; lock line when device unlock is unavailable. `scripts/onboarding_privacy_check.mjs` fails when a listed key has no row (checked by removing a row locally: FAIL, restored).
- **M6:** `ob.import` per detected browser: password CSV guide + Rust CSV picker + v0.35 preview/commit (skip conflicts, source kept); bookmarks via `/bookmarks/import/parse` written with `add_bookmark` (idempotent by URL); v0.41 history via `importHistoryFromSource()` (extracted from `history_view.ts`); a file path row for HTML exports and Safari without access.
- **M7:** `ob.interests` (24 chips + 10 custom, localized labels sent as `labels`); guest demo + keep chats; second-profile sheet.
- **M8:** `ob.checklist` (items complete from `signalOnboardingChecklist` events in `openHistoryView`, `executeHistorySuggestRoute`, `handleToggleCommandBar`, the audio recorder, the tour end, or from real state: mail accounts, notes count, OS permission), `ob.whatsnew` (steps with `introducedIn` > profile version), tour offered from the checklist, Settings "Set up again" + "Take the tour" (flag on) instead of "Replay guided tour". Counts-only `/onboarding/event` from every step, import and tour stop.

### Decisions beyond the list (frontend)
- **F1 no network while the flow runs:** the first automatic news warm-up after creating a profile (`triggerStartupSyncIfNeeded`, `refreshNewsState` warm) is held while a v2 creation and its flow run (`setOnboardingNetworkHold`) and runs when the flow closes. Turning on "check for updates" in `ob.privacy` writes the pref but does not start a check (Settings does).
- **F2 no profile unlocked:** with the lock screen on and profile state known, the rail, the Saved section and Home "Resume" list only ephemeral conversations until a profile is unlocked (0 profiles included: the install-wide store can hold chats from an older demo). Profile state not known yet (sidecar offline, browser preview) keeps the old listing.
- **F3 bookmarks are flat:** Satz bookmarks have no folders or tags, so imported folders are not represented; dedupe is by normalized URL (the Rust command also dedupes).
- **F4 language auto-apply:** detected language is applied once per install with `sync_missing: false` and no translation job; picking a language explicitly may start the usual background translation.
- **F5 Close vs Escape:** Escape on a per-profile step = Skip this step (plan); the header close button saves progress and leaves the rest for "Finish setting up".
- **F6 checklist while the flow is open:** Home cards are hidden while the v2 flow is open.

### Checks (frontend pass)
- `npm run build`: OK. `node_modules/.bin/tsc --noEmit`: OK.
- `node scripts/i18n_extract.mjs --check`: 0 errors (2718 keys; 218 unused includes the dynamic `onboard.topic.*`, `onboard.import.pw_guide.*`, `onboard.v2.whatsnew_*` and the retired v1 tour keys). The plural `one` forms carry `{count}`.
- `python3 scripts/design_lint.py`: PASS (0 new, baseline unchanged). `python3 scripts/validate_components_registry.py`: PASS (67 components, 1231/1231 classes; new `organism.onboard_step_shell`, `molecule.onboard_privacy_row_group`, `molecule.onboard_import_source_row`, `organism.onboard_checklist_card`, `organism.onboard_whatsnew_card`).
- `python3 scripts/onboarding_surface_check.py --strict`: OK (15 doc steps, 15 shipped, 15 registered, 7 tour anchors). `python3 dev/agents/hooks/plan_onboarding_check.py --all`: OK (4 plans). `node scripts/onboarding_privacy_check.mjs`: OK (11 settings); seeded missing row: FAIL as expected, restored.
- `node scripts/design_probe.mjs --check-onboarding`: ok (`m1` and `v2`). Written first: against the pre-change build the `m1` assertions failed for A1 (`tour.shown: []`), A2 (`finishPrimary: false`), A3 (`guestCalls: [true]`), A4 (the startup-lock assertions), A5 (`resumed: false`), plus A6/A8/A9/A10/A11/A12 assertions. `v2` covers Welcome, Back/Escape on create, PIN mismatch, PIN scans (not in localStorage or inputs after create and after unlock), lock during `ob.unlock`, enrollment, models (recommended, localized disclosure), privacy (all 11 keys, Settings strings, toggle writes `learn_from_activity`), the 390/1200 x light/dark x LTR/RTL matrix with reduced motion (8/8), Escape skips privacy, import Back + bookmarks (2 written) + password guide, interests (24 chips, follows posted with labels), record (`finished`, completed ids), telemetry (26 events, no names / PINs / paths / profile names / hosts), no unrequested sidecar network routes and 0 external requests while the flow ran, checklist from a real History view open, tour from the checklist (7 stops, `tour: done`), defaults run, second-profile sheet from Settings (no language step, Escape/Back per step), whatsnew for an unmigrated profile (exactly `ob.unlock`, `ob.privacy`, `ob.import`, `ob.interests`; `legacy_tour_done` sent once), startup lock Create -> Try and Import -> Escape with v2 (no saved conversations or bookmarks). 0 CSP violations.
- Existing probe modes, all exit 0 after the final change set: `--check-history-suggest --check-lock-screen --check-feed-v2 --check-chat --check-notifications --check-passwords --check-sidebar-row --check-v2-tokens --check-notes-editor --check-reduced-motion --check-hardening --check-all-screens`. (`--check-sidebar-row` failed once mid-pass, verbatim `sidebarV33Check.bookmarkAdded: false`, because the new "no profile unlocked" rule also hid bookmarks while profile state was unknown; fixed by F2's "state not known yet" clause.)
- `node scripts/chat_results_check.mjs`: PASS.
- `export PATH=/opt/homebrew/opt/rustup/bin:$HOME/.cargo/bin:$PATH && cargo test --manifest-path src-tauri/Cargo.toml`: 90 passed (new `test_v042_keep_ephemeral_conversations_makes_them_saved`).
- `python3 scripts/security_audit.py scan`: OK (0 findings).
- `SATZ_MEMORY_KEYRING=1 SATZ_DISABLE_AUTO_NEWS_SYNC=1 .venv/bin/python -m unittest sidecar.test_onboarding_state sidecar.test_bookmark_import sidecar.test_dev_brain -v`: 47 tests OK after `.venv/bin/python scripts/dev_brain.py reindex` (before the reindex, verbatim: `stale_files: ['dev/docs/ONBOARDING.md', 'docs/design/COMPONENTS.yaml']`). No `sidecar/` file was changed in this pass.

### Timing
- **Time to Home with defaults** (probe `v2.defaults`, scripted: name + PIN, then the primary button on each step, device unlock unavailable so 5 steps): 1.57 s in the page, 2.2 s wall including app boot. Target < 60 s: met. Full flow with every step used (language, Back/Escape checks, lock and unlock, enrollment, cloud key, privacy toggle, layout matrix, imports, 3 topics): 1.1 s wall including boot. These are scripted timings against a mock sidecar, not human timings (owner check in v1.md §4.3).

### Not verified (frontend pass)
- Real Touch ID / Windows Hello enrollment (mocked `device_auth_enroll` in the probe).
- A real `.satzprofile` import from v2 Welcome (the probe covers the startup-lock Import path and Escape; the success branch shares the v1 code and then calls `onboardingV2AfterProfileImported`).
- Lock during every step: probed during `ob.models` (v1) and `ob.unlock` (v2); the other steps use the same save/restore.
- A real RTL language switch (the probe toggles `dir="rtl"`; no Arabic bundle in the mock sidecar).
- Windows runtime (not built here; no platform-specific frontend code beyond the shortcut labels).
- Rust: `cargo test` passed (90), the app was not run with the new command.

### Changed files (frontend pass)
- New: `src/onboarding_steps.ts`, `src/onboarding_v2.ts`, `scripts/onboarding_privacy_check.mjs`.
- Changed: `src/onboarding.ts`, `src/main.ts`, `src/lock.ts`, `src/state.ts`, `src/types.ts`, `src/api.ts`, `src/rail.ts`, `src/start.ts`, `src/tabs.ts`, `src/knowledge.ts`, `src/history_view.ts`, `src/audio.ts`, `src/news.ts`, `src/i18n/catalog.ts`, `src/design-system/components.css`, `docs/design/COMPONENTS.yaml`, `scripts/design_probe.mjs` (`--check-onboarding`, stale key), `src-tauri/src/db.rs` + `src-tauri/src/lib.rs` + `src-tauri/permissions/app-commands.toml` (`keep_ephemeral_conversations` + test), `dev/docs/ONBOARDING.md` (statuses shipped, registry, rules), `dev/plans/v0.42-onboarding-refresh/tasks.md`.

---

## Tooling and design pass (recorded by the main session from the pass report)
- **M0 prototype:** `docs/design/v2/onboarding-v2.html` (every step, second-profile sheet, checklist, whatsnew, tour; Arabic RTL sections). It links the real `tokens.css` and `components.css`, with no raw colours, gradients or em/en dashes. Overflow check with a one-off headless Chrome checker: 390 and 1200 px × light/dark × LTR/RTL, 8 of 8 pass, and the checker catches a seeded 2000 px element.
- **`scripts/onboarding_surface_check.py`** (in `release_gate.py` after the plan gate):
  - **Fails when:**
    - a doc step marked `shipped` is not registered;
    - a registered id is not in the doc or is duplicated;
    - a `tourAnchor` has no literal `data-onboard-anchor` in `src/**/*.ts`.
  - **Warns** (fails only under `--strict`) on a registered step the doc still lists as planned.
  - **Options:** `--json`, `--strict`.
- **A2 lint rule `legacy-class`** (`scripts/design_lint.py`) flags bare `primary` / `ghost` / `danger` in `class="..."`, including inside `${...}`. `danger` is flagged only next to `btn`, because `.banner.danger` and `.badge.danger` still exist.
  - **Hits fixed (10):**
    - `onboarding.ts:546`
    - `mail.ts:1361`, `1364`, `3649`
    - `chat.ts:2285` (×2), `3234`
    - `feedback.ts:664`, `679`
    - `profile_prompt.ts:329`
  - **Effect:** these buttons now render as primary or danger buttons, as intended.
  - **Baseline:** unchanged at 0.
- **Tests:** `TestOnboardingSurfaceCheck`, `TestDesignLintLegacyClass` in `sidecar/test_dev_brain.py`.

## M9 rollout (main session, 2026-12-26)
- **Flag on:** `ONBOARDING_V2_DEFAULT = true` (`src/state.ts`). There is no sidecar flag; the sidecar routes are always available for an unlocked profile.
- **Bug found by the full run with the flag on, and fixed:**
  - **Symptom:** `refreshDeviceAuth` (`src/device_unlock.ts`) read `.available` from a `null` `device_auth_status` reply, and the v2 flow calls it on more paths. Four probe modes failed with `TypeError: Cannot read properties of null (reading 'available')`: `--check-passwords`, `--check-notes-editor`, `--check-hardening`, `--check-all-screens`.
  - **Fix:** `fetchStatus` now normalizes a missing or malformed reply to "not available".
  - **Proof:** all four modes, plus `--check-onboarding`, `--check-lock-screen` and `--check-history-suggest`, pass after the fix.
- **Full verification with both flags on (`history.v1`, `onboarding.v2`):**
  - Python `unittest discover -s sidecar`: **462 tests OK**.
  - `cargo test`: **90 passed**.
  - `npm run build`, `tsc --noEmit`, i18n (0 errors), design lint (0 new, baseline 0) and the components registry all pass.
  - `onboarding_surface_check.py --strict` and `plan_onboarding_check.py --all` pass.
  - `chat_results_check`, `chat_artifacts_check`, `shop_capture_check`, `notes_editor_check` and `onboarding_privacy_check` pass.
  - All 13 probe modes exit 0 (`--check-onboarding --check-history-suggest --check-lock-screen --check-feed-v2 --check-chat --check-notifications --check-passwords --check-sidebar-row --check-v2-tokens --check-notes-editor --check-reduced-motion --check-hardening --check-all-screens`).
  - `security_audit.py scan`: 0 findings.
- **Behaviour changes for owner review** (from the frontend pass):
  - With the lock screen on and no profile unlocked, the rail, Saved and Home "Resume" show no saved items, including at 0 profiles.
  - The first automatic news sync waits until a v2 setup flow closes.
  - Turning update checks on in `ob.privacy` writes the setting without starting a check.
  - Imported bookmark folders are flattened (Satz bookmarks are flat), and duplicates are skipped by URL.
- **Owner to run (v1.md §4.3):**
  1. Fresh install: onboard in German, enroll Touch ID / Windows Hello, keep the defaults, import Chrome bookmarks and a password CSV, follow 3 topics.
  2. An existing `0.7.8` profile shows "New to set up" with the right steps, not the full flow.
  3. Lock during `ob.privacy`, unlock, and check that the flow resumes.
- **Still not verified:**
  - real Touch ID / Windows Hello enrollment;
  - a real `.satzprofile` import from the v2 Welcome;
  - locking during every step;
  - a real Arabic language switch;
  - the Windows runtime;
  - real Safari Full Disk Access;
  - localization review of the topic chips.

