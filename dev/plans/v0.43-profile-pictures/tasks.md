# v0.43 Profile Pictures Tasks

- **Plan:** [v1.md](v1.md) · **Contract:** [CONTRACT.md](CONTRACT.md) · **Execution prompt:** [EXECUTION_PROMPT.md](EXECUTION_PROMPT.md)
- **Status:** Complete (backend and frontend passes done 2026-12-26; shipped in `0.7.10`; see [NOTES_v0.43.md](../../versions/NOTES_v0.43.md))

## Checklist
- [x] **M0 - Plan & contract:** `v1.md`, `tasks.md`, `EXECUTION_PROMPT.md`, `CONTRACT.md`; onboarding impact declared (`plan_onboarding_check.py --all` OK).
- [x] **M1 - Sidecar:**
  - [x] `sidecar/satz_profile_avatar.py`: sniffing, size / pixel / animation limits, crop, 256 + 64 px WebP re-encode without metadata, routes, bundle helpers. (`sidecar.test_profile_avatar` AvatarPipelineTests)
  - [x] `sidecar/satz_passwords.py`: `AVATAR_FILENAMES`, `has_profile`, `get_profile_avatar_meta`, `update_profile_avatar_meta`, `has_avatar` / `avatar_version` / `avatar_on_lock_screen` in `list_profiles`. (`sidecar.test_profile_avatar` AvatarAccessTests)
  - [x] `sidecar/satz_models.py`: `GET /profile/avatar`, `GET /profile/avatars`, `POST /profile/avatar`, `POST /profile/avatar/delete`, `POST /profile/avatar/settings`; early 413 on `Content-Length`. (`sidecar.test_profile_avatar` AvatarRuntimeTests)
  - [x] `sidecar/satz_profile_bundle.py`: export `avatar`, merge after `finalize_profile_import`, `avatar_action`. (`sidecar.test_profile_avatar` bundle tests; `sidecar.test_profile_transfer` unchanged and green)
  - [x] Delete profile removes the files (existing `rmtree`). (`test_delete_profile_removes_the_picture`)
- [x] **M2 - Renderer & cache:** `src/profile_avatar.ts` image path, in-memory cache, `src/api.ts` helpers, rail button and remaining initial spots through the helper, `.profile-avatar__img` CSS.
- [x] **M3 - Settings > Profiles & rail menu:** picker, optional crop, change, remove, "Show my photo on the lock screen", inline errors.
- [x] **M4 - Onboarding impact (v1.md §4):** optional photo in `ob.profile.create` and the second-profile sheet (posted after create); `dev/docs/ONBOARDING.md` rows.
- [x] **M5 - Probe, docs, notes:** `design_probe.mjs --check-profile-avatar`; `npm run build`, `i18n_extract --check`, `design_lint`; NOTES final report.
- [x] Release notes / snapshot recorded in `dev/versions/` (`CHANGELOG.md` `[0.7.10]`; snapshot captured by the release bump).
- [x] Re-indexed in `dev/brain/` (`dev_brain.py reindex && dev_brain.py monitor`) after the backend pass.
