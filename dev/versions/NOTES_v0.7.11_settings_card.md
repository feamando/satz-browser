# v0.7.11 Settings chat: device unlock card and claimed-card guard

## Bug
Settings chat (cloud `mistral-medium`): "set up fingerprint unlock for my existing profile" got a reply claiming
"an inline unlock card is now displayed below. Click 'Unlock with Touch ID / Keychain'", but no card rendered, followed
by the keyword fallback's generic "Existing profiles: ... Say create profile / unlock profile" text.

## Root causes (confirmed)
1. No Settings tool covered device unlock (Touch ID / Windows Hello). Enrollment lives in the Rust host
   (`src-tauri/src/device_auth.rs`) and the UI (`src/device_unlock.ts`, Settings > Profiles in `src/knowledge.ts`).
   The sidecar's `list_profiles()` carries no keychain/enrollment fields at all.
2. The model claimed a card it never emitted; nothing checked the claim.
3. `maybe_fallback_settings_cards` matched the bare keyword "profile" and listed profiles.

## Fix
- `settings_get_device_unlock` (`sidecar/satz_tools/settings_profiles.py`, domain `settings`, mode `read`,
  `mcp_safe`). Picks the requested / active / most recently used profile; locked or non-active profile gets the
  existing `profile_unlock_card` first; no profiles gets `profile_create_card`. Always emits `device_unlock_card`
  (`data.open_device_unlock`, `profile_id`, `needs_unlock`, `platform_hint` from `sys.platform`). Availability and
  enrollment are reported as `checked_by_app`: the sidecar cannot know them. Extra args (`pin`, `enroll`) are ignored.
- Frontend `device_unlock_card` (`src/chat.ts`): live state from the device-auth cache, label from
  `deviceUnlockLabel()`: locked ("Unlock X first", button disabled), unavailable, off ("Set up Touch ID"), on
  ("Touch ID is on for X", "Turn off"). Button deep-links via `onSettingsCardOpenDeviceUnlock` (`src/main.ts`) to
  Settings > Profiles, scrolls to and focuses `#kb-device-unlock` (PIN input or Turn off button, `src/knowledge.ts`).
  Card arrival refreshes the device-auth status. PIN never enters the chat card.
- Fallback (`sidecar/satz_tools/fallback.py`): `DEVICE_UNLOCK_INTENT_PATTERNS` (fingerprint, Touch ID, Face ID,
  Windows Hello, biometric, keychain unlock, device/quick unlock, DE/FR/ES/IT/RU basics) run first, before create /
  unlock / generic profile branches.
- Claimed-card guard (`sidecar/satz_tools/claimed_card_guard.py`, wired after the Settings fallback block in
  `sidecar/satz_models.py`): when a Settings / News Settings reply matches `CLAIMED_CARD_PATTERNS` and the turn has no
  `ui_cards`, rerun the deterministic fallback in card-only mode (registry skips `write` / `staged_write` tools while
  `session.fallback_card_only` is set) and attach the card, else strip the claim sentences and append
  `HONEST_NO_CARD_TEXT`. Counts-only telemetry `settings_chat / claimed_card_guard`.
- Cloud Settings prompt: one DEVICE UNLOCK line (call the tool; only claim a card when `ui_card_emitted`).
- `device_unlock_card` added to `settings_list_capabilities` card kinds and `SettingsUiCard.kind`. No new CSS classes.

## Tests
- `sidecar/test_device_unlock_card.py` (17): tool registration/read-only, unlocked / locked / no-profile cards,
  enrollment left to the app, intent detection, fallback ordering vs the generic list, registry-wide no-write
  invariant, red team (injected page + `pin`/`enroll` args never unlock or echo the PIN), guard attach / rewrite /
  write-skip / no-op, two end-to-end cloud turns reproducing the screenshot.
- `scripts/chat_results_check.mjs` section 16: card states via a fake Tauri host, escaping, no PIN input, deep link.
