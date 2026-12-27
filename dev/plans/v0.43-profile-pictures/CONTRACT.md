# v0.43 Interface Contract (sidecar, frontend)

Companion to [v1.md](v1.md). The sidecar side is implemented (`sidecar/satz_profile_avatar.py`, `sidecar/satz_passwords.py`, `sidecar/satz_models.py`, `sidecar/satz_profile_bundle.py`, tested by `sidecar/test_profile_avatar.py`). The frontend pass builds against these shapes. If an implementation must change a shape, update this file in the same change and record it in `dev/versions/NOTES_v0.43.md`.

All routes are JSON on the existing authenticated sidecar server (`X-Satz-Token`, through the `src/api.ts` helpers). There is no Rust change and no new Tauri command.

## 1. Profile list fields (`GET /profile/status`, and every response that embeds `list_profiles()`)
Each item of `profiles[]` (and `active_profile`) gains:

| Field | Type | Meaning |
|---|---|---|
| `has_avatar` | bool | A photo exists **and** may be shown now (option on, or this is the unlocked active profile). A hidden photo reads exactly like no photo. |
| `avatar_version` | string \| null | 16 hex chars, changes with every new photo. Use it as the cache key. `null` when `has_avatar` is false. |
| `avatar_on_lock_screen` | bool | The profile's "Show my photo on the lock screen" option (default `true`). |

## 2. Reads (allowed while locked)
| Route | Query | Response (200) |
|---|---|---|
| `GET /profile/avatar` | `profile_id` (optional when unlocked: defaults to the active profile), `size` = `256` (default) or `64` | `{ok: true, profile_id, has_avatar, avatar_version, show_on_lock_screen, size, mime: "image/webp", data_url}`; `data_url` is `"data:image/webp;base64,..."` or `null` |
| `GET /profile/avatars` | `size` = `64` (default) or `256` | `{ok: true, size, avatars: {"<profile_id>": {avatar_version, data_url}}}`; only visible photos are listed |

Errors: `400 {ok: false, error}` when `profile_id` is missing while locked; `404` for an unknown or malformed id; `401` without the token.

## 3. Writes (unlocked, non-guest active profile only)
| Route | Body | Response (200) |
|---|---|---|
| `POST /profile/avatar` | `{data_url: "data:image/...;base64,..."}` or `{image_b64: "..."}`; optional `crop: {x, y, size}` (fractions 0..1: top-left of the square relative to width and height, side relative to the short side); optional `show_on_lock_screen: bool` | `{ok: true, profile_id, has_avatar: true, avatar_version, show_on_lock_screen, size: 256, mime, data_url, avatar_updated_at, profiles: <list_profiles()>}` |
| `POST /profile/avatar/delete` | `{}` | `{ok: true, profile_id, has_avatar: false, avatar_version: null, show_on_lock_screen, size, mime, data_url: null, profiles}` |
| `POST /profile/avatar/settings` | `{show_on_lock_screen: bool}` (required, boolean) | same shape as a read for the active profile, plus `profiles` |

Errors:
- `403 {ok: false, reason: "locked" | "guest", error}` when no profile is unlocked or a guest session is active.
- `413 {ok: false, reason: "too_large", error}` above 10 MB (checked on `Content-Length` before the body is read, and again on the decoded bytes).
- `400 {ok: false, reason, error}` with `reason` one of: `empty`, `unsupported_format`, `heic_unsupported`, `svg_unsupported`, `animated_unsupported` (also GIF), `too_many_pixels` (over 12,000 px per side or 40 MP), `too_small` (under 32 px, or a crop under 32 px), `decode_failed` (corrupt, truncated or not base64), `invalid_crop`.
- `400 {ok: false, error}` for `/profile/avatar/settings` without a boolean.

Notes:
- The sidecar ignores the declared MIME type and file name; it sniffs the bytes.
- POST responses carry `profiles`, so the caller can refresh the rail, switcher and Settings without another `/profile/status` call. There is no push event for avatar changes.
- Onboarding and the second-profile sheet: keep the picked image in memory, call `/profile/create`, then `POST /profile/avatar` with `show_on_lock_screen` from the switch. A failure there must not undo the created profile; show the error inline and let the person continue.

## 4. Frontend rules
- **Renderer:** `renderProfileAvatar(profile, size)` in `src/profile_avatar.ts` (owned by the unlock-component pass) is the only place that draws a profile avatar. Extend `ProfileAvatarSource` with `has_avatar?: boolean` and `avatar_version?: string | null`. When `has_avatar` and the cache has that version for the needed size, render `<img class="profile-avatar__img" src="<data_url>" alt="" draggable="false" decoding="async">` inside the existing `span.profile-avatar` (keep the `aria-hidden` and `data-profile-avatar` attributes; keep the initial as the fallback text so a failed image shows the initial, for example by rendering the initial and the image and hiding the initial on `load`). Size `s` uses `size=64`, `m` and `l` use `size=256`.
- **Cache:** in-memory `Map<profileId, {version, size, dataUrl}>`. Fill it from `GET /profile/avatars?size=64` when the lock screen or a switcher opens, and `GET /profile/avatar?size=256` for larger sizes. Fetch again only when `avatar_version` differs. On lock, drop entries whose profile reports `has_avatar: false`. Never store photos in `localStorage` or IndexedDB.
- **Surfaces:** rail profile button (`src/rail.ts` ~201 and ~675), lock screen and unlock panel (`src/lock_screen.ts` ~415, through the helper), profile switcher lists, Settings > Profiles (preview, "Change photo", "Remove photo", "Show my photo on the lock screen" + hint), rail profile menu ("Add a photo" / "Change photo"), `ob.profile.create` (optional "Add a photo"), second-profile sheet.
- **Picker:** `<input type="file" accept="image/png,image/jpeg,image/webp" hidden>`, `FileReader.readAsDataURL`, client check of 10 MB before posting (same copy as `too_large`). An optional square crop UI sends `crop`; without it the sidecar centre-crops.
- **States:** a spinner on the avatar while uploading, the initial while loading, the inline error from `reason` after a refusal; the old photo stays until the new one is saved.

## 5. i18n key suggestions (`src/i18n/catalog.ts`)
| Key | English |
|---|---|
| `profile.avatar.add_photo` | Add a photo |
| `profile.avatar.change_photo` | Change photo |
| `profile.avatar.remove_photo` | Remove photo |
| `profile.avatar.photo_head` | Photo |
| `profile.avatar.formats_hint` | PNG, JPEG or WebP, up to 10 MB. |
| `profile.avatar.show_on_lock` | Show my photo on the lock screen |
| `profile.avatar.show_on_lock_hint` | Anyone who can see this screen sees your photo before you unlock. When this is off, your initial is shown until you unlock. The photo is stored on this device without encryption. |
| `profile.avatar.saving` | Saving photo… |
| `profile.avatar.saved` | Photo updated |
| `profile.avatar.removed` | Photo removed |
| `profile.avatar.crop_title` | Adjust your photo |
| `profile.avatar.crop_zoom` | Zoom |
| `profile.avatar.crop_apply` | Use this photo |
| `profile.avatar.error_empty` | Choose an image file. |
| `profile.avatar.error_too_large` | This image is larger than 10 MB. Choose a smaller one. |
| `profile.avatar.error_unsupported_format` | This file type is not supported. Use PNG, JPEG or WebP. |
| `profile.avatar.error_heic_unsupported` | HEIC photos are not supported yet. Export it as JPEG and try again. |
| `profile.avatar.error_svg_unsupported` | SVG images are not supported. Use PNG, JPEG or WebP. |
| `profile.avatar.error_animated_unsupported` | Animated images and GIFs are not supported. Use a still image. |
| `profile.avatar.error_too_many_pixels` | This image is too large to process. Choose one under 40 megapixels. |
| `profile.avatar.error_too_small` | This image is too small. Use one at least 32 by 32 pixels. |
| `profile.avatar.error_decode_failed` | This image could not be read. It may be damaged. |
| `profile.avatar.error_invalid_crop` | That crop does not fit the image. Try again. |
| `profile.avatar.error_locked` | Unlock your profile to change its photo. |
| `profile.avatar.error_guest` | Photos cannot be changed in a guest session. |
| `profile.avatar.error_generic` | The photo could not be saved. Try again. |
| `onboard.profile.photo_label` | Photo (optional) |
| `onboard.profile.photo_add` | Add a photo |
| `onboard.profile.photo_change` | Change |
| `onboard.profile.photo_remove` | Remove |

## 6. Bundle (`.satzprofile`, sidecar only)
- Export adds `avatar: {image_b64: "<256 px WebP>" | null, updated_at, show_on_lock_screen, settings_updated_at}` to the encrypted bundle payload; `bundle_version` stays 1.
- Import returns `avatar_action`: `set`, `removed`, `kept_local` or `none`. The frontend needs no change; it refreshes the profile list as it already does after import.

## 7. Telemetry (sidecar only)
Subsystem `profile_avatar`: `avatar_set {source_format}`, `avatar_removed`, `avatar_rejected {reason}`, `avatar_lock_screen_toggled {show}`. The frontend sends no avatar telemetry.
