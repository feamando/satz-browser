# v0.43 Profile Pictures · Notes

- **Plan:** [v1.md](../plans/v0.43-profile-pictures/v1.md) · **Contract:** [CONTRACT.md](../plans/v0.43-profile-pictures/CONTRACT.md) · **Tasks:** [tasks.md](../plans/v0.43-profile-pictures/tasks.md)
- **Status:** backend pass and frontend pass (M2 to M5) done (2026-12-26). Release, tag and manual checks pending.

## Audit (before the change)
- No profile picture code, route or file anywhere. Every profile avatar was the initial letter (`src/rail.ts` `avatarInitial`, `src/lock_screen.ts` `.lock-avatar`; `src/profile_avatar.ts` `renderProfileAvatar` added by the unlock-component pass as the single extension point).
- Profiles: `profiles/registry.json` (plaintext, read while locked by `GET /profile/status` for names), `profiles/<id>/vault.enc` (encrypted), per-profile stores that become `:memory:` while locked. The lock screen therefore can only show data kept in the registry or the profile folder.
- `delete_profile` already `rmtree`s `profiles/<id>/`.
- CSP allows `data:` and `blob:` images and `http://127.0.0.1:*` connections; Notes v2 already uses `<input type="file">`. No Rust needed.
- Pillow 13.0.0 (runtime lock) with WebP and LittleCMS.

## Decisions taken
1. **D1 storage:** `profiles/<id>/avatar.webp` (256) and `avatar_64.webp` (64), 0600, outside the vault and the locked store; registry `avatar = {version, updated_at, show_on_lock_screen, settings_updated_at}`. Privacy trade-off: the photo is not encrypted; the option only controls what Satz shows before unlock.
2. **D2 option:** "Show my photo on the lock screen", default on. Off: hidden while locked, in guest sessions and from other unlocked profiles; `has_avatar` / `avatar_version` then read as "no photo".
3. **D3 formats and limits:** PNG, JPEG, WebP by magic bytes; GIF, animated PNG/WebP, SVG, HEIC/AVIF refused; 10 MB input (also checked on `Content-Length`), 12,000 px per side, 40 MP, 32 px minimum; `DecompressionBombWarning` treated as an error; the sniffed decoder only (`Image.open(formats=[...])`).
4. **D4 output:** EXIF orientation applied, ICC converted to sRGB (best effort), square crop (centre or client `crop`), Lanczos resize, re-encoded from `Image.frombytes` (no `info` reaches the encoder) as WebP q 86.
5. **D5 transport:** base64 JSON in, data URLs out. Delete is `POST /profile/avatar/delete` (server routes GET/POST only).
6. **D6 picker:** `<input type="file">` in the main webview; no Tauri command.
7. **D7 bundle:** additive `avatar` key (bundle_version unchanged), merged after `finalize_profile_import`; picture and option merge separately by timestamp, newest wins, tombstones respected, future timestamps clamped, incoming bytes re-validated.
8. **D8 telemetry:** subsystem `profile_avatar`, events with enum metrics only.
9. **No `on_profile_change` call** on photo changes (it reloads the profile brain); POST responses return the profile list instead.

## M1 exit checks (backend pass)
- `SATZ_MEMORY_KEYRING=1 SATZ_DISABLE_AUTO_NEWS_SYNC=1 .venv/bin/python -m unittest sidecar.test_profile_avatar sidecar.test_profile_transfer sidecar.test_password_vault sidecar.test_satz_models sidecar.test_onboarding_state sidecar.test_dev_brain`: see "Check output" below.
- `python3 dev/agents/hooks/plan_onboarding_check.py --all`, `python3 scripts/security_audit.py scan`, Dev Brain reindex and monitor: see "Check output".

## Check output
- Unit tests (the six modules above): `Ran 105 tests in 65.648s`, `OK` (`sidecar.test_profile_avatar` alone: 20 tests, OK).
- `plan_onboarding_check.py --all`: `[onboarding-gate] OK (6 gated plan file(s) checked)`.
- `security_audit.py scan`: `[security-audit] OK (828 files scanned in mode=all, 0 findings)`.
- `dev_brain.py reindex` then `monitor`: reindex OK; monitor `recall_at_5 1.0`, `mrr 0.9235`, `term_accuracy 1.0`, passed.
- Rust: no change, so no `cargo test` run.

## Not verified
- Windows file ACLs on the avatar files (0600 applies on macOS/Linux only; Windows inherits the profile folder ACL).
- Real camera JPEGs and Display P3 photos (tests use synthetic images; the sRGB conversion is best effort).
- Everything in the frontend pass.

## Deviations
- None from v1.md.

## Changed files (backend pass)
- `sidecar/satz_profile_avatar.py` (new)
- `sidecar/test_profile_avatar.py` (new)
- `sidecar/satz_passwords.py` (`AVATAR_FILENAMES`, `_avatar_public_fields`, `has_profile`, `get_profile_avatar_meta`, `update_profile_avatar_meta`, `list_profiles` fields)
- `sidecar/satz_models.py` (import, GET/POST dispatch, early 413)
- `sidecar/satz_profile_bundle.py` (export `avatar`, merge, `avatar_action`)
- `dev/plans/v0.43-profile-pictures/` (`v1.md`, `tasks.md`, `EXECUTION_PROMPT.md`, `CONTRACT.md`)
- `dev/versions/NOTES_v0.43.md` (this file)

## Frontend pass
Status: M2, M3, M4, M5 done. No sidecar, Rust or contract shape change.

### What shipped
- **Renderer and cache (M2):** `src/profile_avatar.ts` `renderProfileAvatar` renders `<img class="profile-avatar__img" alt="" draggable="false" decoding="async">` inside the same `span.profile-avatar` (keeps `aria-hidden`, `data-profile-avatar`, plus `data-avatar-version` / `data-avatar-px`). The initial stays in the span (`.has-photo` makes it transparent); an image `error` (one capture listener) removes the image, shows the initial and never refetches that version. Size `s` uses 64 px, `m`/`l` 256 px. In-memory `Map` keyed by profile id + size with the `avatar_version`; lists batch-load with `GET /profile/avatars?size=64` (more than one pending), single photos with `GET /profile/avatar`. Fetched photos are swapped into avatars already on screen (no re-render, no layout shift). Visibility is enforced again in the renderer: locked or guest shows only photos whose option is on; the unlocked owner always sees their own. On lock (`enterLockedState`) the cache drops every profile whose option is off or that reports no photo, and pending create photos are dropped. Nothing goes to localStorage, sessionStorage or IndexedDB.
- **Surfaces:** rail profile button (now `profile-avatar--s`, 24 px round, was the square `.avatar`), lock screen + unlock panel (`lock_screen.ts` and `unlock_panel.ts` pass the photo fields through `toUnlockPanelProfile`), switch lists, Home / first-run / Mail, News, Drive, Notes gates (shared panel), Settings > Profiles list rows and photo card, `ob.profile.create`, the Settings create row. `src/api.ts`: `/knowledge` normalizer keeps `has_avatar` / `avatar_version` / `avatar_on_lock_screen`; helpers `sidecarGetProfileAvatar`, `sidecarGetProfileAvatars`, `sidecarSetProfileAvatar`, `sidecarRemoveProfileAvatar`, `sidecarSetProfileAvatarLockScreen`. `src/types.ts` `UserProfileItem` gains the three fields.
- **Settings > Profiles and rail menu (M3):** `src/profile_photo_ui.ts`. Photo card (`#kb-profile-photo`): preview, "Add a photo" / "Change photo", "Remove photo" with an inline confirm, "Show my photo on the lock screen" (`role="switch"`, hint `profile.avatar.show_on_lock_hint` via `aria-describedby`), spinner over the avatar while saving, the old photo stays until the new one is saved, `role="alert"` error with the localized `reason`, `role="status"` result. Client 10 MB check before reading. Square crop dialog (dialog pattern: `aria-modal`, labelled title, focus moves in and is trapped, Escape cancels, focus returns; drag or arrow keys move the photo; labelled zoom slider 1x to 4x) sends `crop {x, y, size}`; files the webview cannot preview (HEIC, SVG, damaged) are posted without a crop so the sidecar answers with its reason. Rail profile menu: "Add a photo" / "Change photo" (unlocked, non-guest) opens Settings > Profiles, scrolls to and focuses the photo control.
- **Onboarding (M4):** optional "Photo (optional)" field under the name in `ob.profile.create`, with the lock-screen switch and hint once a photo is picked. The image stays in module memory; main posts it once with `show_on_lock_screen` right after `/profile/create` succeeds (before the post-create sync, so the fresh profile list carries the photo). A refusal keeps the profile, shows a danger toast ("Your profile was created, but the photo was not saved: ...") and the same reason in the Settings photo card. `dev/docs/ONBOARDING.md` rows updated per v1.md §4; no new step, `ONBOARDING_SCHEMA_VERSION` unchanged.
- **Notes editor (item 7):** dark-mode active format chip ("Text") was accent on `--thumb`; now `--ink` on `--thumb` like the segment control (one token change in `.nv2-fmt-btn.is-active`).
- **Design system:** `.profile-avatar__img`, `.has-photo` added to `atom.profile_avatar`; new `molecule.profile_photo` and `molecule.profile_photo_crop` in `docs/design/COMPONENTS.yaml` with prototype `docs/design/v2/profile-photo-v1.html`. Tokens only, no gradients, no dashes in copy, 34 new i18n keys (CONTRACT.md §5 plus `remove_confirm`, `crop_hint`, `crop_area`, `error_after_create`).

### Decisions beyond the list
1. The second-profile sheet has no name field (it runs the per-profile steps after creation), so its photo field lives in the Settings > Profiles create row that opens the sheet (same `armCreatePhoto` / post-after-create path). The inline create form in `profile_prompt.ts` has no photo field.
2. The photo POST is awaited right after `/profile/create` (label "Saving photo…"), not fired in parallel, so a racing `/knowledge` refresh cannot overwrite the new `has_avatar`. Creation itself is never undone or blocked by a refusal.
3. The crop dialog shipped (drag + arrow keys + zoom); the client preview in the create field is a 128 px canvas copy of the chosen square and is never cached or posted.
4. A failed fetch or decode marks that profile, size and version as failed for the session (initial shown, no retry loop).

### Check output (frontend pass)
- `npm run build`: OK (existing chunk-size warning only). `node_modules/.bin/tsc --noEmit`: OK.
- `node scripts/i18n_extract.mjs --check`: `Catalog keys: 2753, call sites: 3502, unused: 230, errors: 0`.
- `python3 scripts/design_lint.py`: `PASS: 0 new violations`; `scripts/design_lint_baseline.json` unchanged.
- `python3 scripts/validate_components_registry.py`: `PASS: 72 components, 1267/1267 CSS classes registered`.
- `python3 scripts/onboarding_surface_check.py --strict`: `OK (15 doc steps, 15 shipped, 15 registered, 7 tour anchors)`. `python3 dev/agents/hooks/plan_onboarding_check.py --all`: `OK (6 gated plan file(s) checked)`.
- `node scripts/unlock_panel_check.mjs`: PASS.
- `node scripts/design_probe.mjs --check-profile-avatar`: ok true (rail photo 24 px from the 64 px file; Settings card, switch and hint; client too-large error with no request; HEIC refusal posted without crop and shown; crop dialog a11y and crop `size 0.5`; Escape cancels with no POST; remove with confirm; option off + lock: initial on the lock screen, no request for that photo, other profile's photo in the switch list, image-error fallback to the initial; unlock, option on, lock: photo in the unlock panel; matrix 390/1200 x light/dark x LTR/RTL all ok; reduced motion 0 ms; `ob.profile.create` photo posted after create with `show_on_lock_screen`; a `too_small` refusal still creates the profile and shows the toast; no CSP violations).
- Existing probe modes, all exit 0: `--check-onboarding --check-history-suggest --check-lock-screen --check-feed-v2 --check-chat --check-notifications --check-passwords --check-sidebar-row --check-v2-tokens --check-notes-editor --check-reduced-motion --check-hardening --check-all-screens` (onboarding and lock screen re-run after the last main.ts change).
- `SATZ_MEMORY_KEYRING=1 SATZ_DISABLE_AUTO_NEWS_SYNC=1 .venv/bin/python -m unittest sidecar.test_profile_avatar`: `Ran 20 tests`, OK.
- `python3 scripts/security_audit.py scan`: `OK (833 files scanned in mode=all, 0 findings)`.

### Not verified (frontend pass)
- Real Tauri webview runtime on macOS and Windows (probe runs headless Chrome against a mock sidecar); the real Pillow pipeline end to end from the UI.
- Real phone photos (HEIC from the macOS picker, large camera JPEGs) and the crop on touch screens.
- The Settings create-row photo path (same code as `ob.profile.create`, not probed separately).
- Screen-reader announcement wording of the crop dialog and switch.

### Changed files (frontend pass)
- `src/profile_avatar.ts`, `src/profile_photo_ui.ts` (new), `src/api.ts`, `src/types.ts`, `src/unlock_panel.ts`, `src/lock_screen.ts`, `src/lock.ts`, `src/rail.ts`, `src/knowledge.ts`, `src/onboarding_v2.ts`, `src/main.ts`, `src/i18n/catalog.ts`, `src/design-system/components.css`
- `docs/design/COMPONENTS.yaml`, `docs/design/v2/profile-photo-v1.html` (new), `dev/docs/ONBOARDING.md`, `scripts/design_probe.mjs` (`--check-profile-avatar`)
- `dev/plans/v0.43-profile-pictures/tasks.md`, `dev/versions/NOTES_v0.43.md`
