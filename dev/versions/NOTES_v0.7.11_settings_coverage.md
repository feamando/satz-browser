# v0.7.11 Settings chat coverage (surface map, gate, chat-level evals) + v0.46 E4 / E5 / E13

## Bug
Settings chat (cloud mistral-medium): "can I add a profile picture?" got only the fallback "Existing profiles: ..."
list. Profile pictures shipped in 0.7.10 but no Settings tool, card, prompt line or fallback intent knew about them.
The same thing happened with Touch ID (fixed by `NOTES_v0.7.11_settings_card.md`). Nothing caught a Settings feature
that chat could not reach.

Owner eval export (plan `dev/plans/v0.46-eval-error-hardening/`):
- **E4:** "add foingerprint to unlock" gave unlock cards and a status dump headed "Planck local mode" on a cloud turn. A
  create-profile card was pitched as the way to get fingerprint unlock, with an invented profile name.
- **E5:** "All model roles are now set to Mistral Medium", while some roles were unchanged.

## What shipped
- **Surface map** in `sidecar/satz_tools/settings_surface.py` (data only). It has 23 surfaces and 45 eval prompts; each
  row maps:
  - Settings sections and anchors, and stored setting keys;
  - tools and cards;
  - fallback intents, exclusions and typo-tolerant keywords;
  - eval prompts and the writes chat may make.

  It also holds `EARLY_ROUTE_ORDER`, `PROMPT_FACTS` and `format_surface_prompt_block()`.
- **Gate:** `scripts/settings_chat_coverage_check.py` (checks a / b / c in `dev/docs/SETTINGS_CHAT_COVERAGE.md`). It
  runs in `dev/agents/hooks/release_gate.py` after the onboarding gates.
- **Template:** a "Settings chat impact" bullet in `dev/plans/_template/v1.md`.
- **Generated prompt:** the SETTINGS SURFACES block replaces the hand-written DEVICE UNLOCK line in the cloud Settings
  prompt. The local prompt gets the compact variant. Caps are 5400 and 3200 characters; when the cap is hit, lines
  fall back to label plus tools.
- **Capabilities:** `settings_list_capabilities` takes `ui_card_kinds` and `surfaces` from the map. The old list named
  `api_key_stage_card` and `language_translation_card`, which nothing emits.
- **New read-only tools** (`sidecar/satz_tools/settings_surface_tools.py`, all `mcp_safe`):
  - **`settings_get_profile_photo`:**
    - No profile: create card.
    - Locked or inactive profile: unlock card first.
    - Otherwise `profile_photo_card` with `has_photo`, `show_on_lock_screen` and the deep link `kb-profile-photo`.
    - Extra args (data URL, toggle) are ignored. Nothing writes the photo.
  - **`settings_get_search_settings`:** engine, the agent web search line (same wording as Settings > History), engine
    suggestions and the Kagi login opt-in, with a status card linking to `kb-history-engine`. A locked profile gets an
    unlock card.
  - **`settings_list_shortcuts(query)`:** `SHORTCUTS` holds one row per `ShortcutHandlers` member of `src/keys.ts`,
    with macOS and Windows keys. The gate and a test fail on drift. Emits `shortcuts_card`, with the matched row first.
  - **`settings_open_section(surface)`:** a generic deep link for any surface with a section, for example indexing.
- **Fallback** (`sidecar/satz_tools/fallback.py`):
  - **Surface router:** `route_surface_intent` runs after device unlock and before the create / unlock / generic
    profile branches. It covers profile photo, shortcuts, lock, personalization, passwords, search engine, history
    (clear with a parsed range, otherwise settings), notifications, language status and indexing. The old lock and
    personalization branches moved into it with the same text.
  - **Questions read, never write:** `is_settings_question` stops "is auto translate on for mail?" and "are auto
    updates on?" from flipping the setting.
  - **API key branch:** it no longer catches role changes ("set all model roles to mistral medium").
  - **Catch-all header:** it names the real chat model (`session.active_model_id`, set in `stream_chat`).
- **E4:**
  - **Typo-tolerant keywords:** device-unlock intents also match by edit distance on words and joined word pairs
    ("foingerprint", "tuch id", "windows helo", "biometrc", "keychain unlok"), with a stopword list ("touched").
  - **No unlock card for the unlocked profile:** `settings_prepare_unlock_or_switch_profile` returns
    `already_unlocked`. A quick-unlock ask (`use_keychain` or a device-unlock intent) gets the device unlock card,
    only once per turn.
  - **No stacking:** one unlock card per profile per turn.
  - **Prompt facts:** device unlock is per profile, after unlock; creating a profile does not enable it; never invent
    profile names.
- **E5:**
  - **Promotion to all roles:** `settings_set_model_roles` promotes a single-target call to all seven roles when the
    user asked for all roles or "everywhere" (`ALL_ROLES_ASK_RE`). It reports `all_roles_target` and
    `roles_not_matching`, checked against the saved state.
  - **Fallback:** "all roles" / "everywhere" uses `all_roles_model` (it used to set 4 of 7 roles). It also parses
    "use X everywhere".
  - **Roles guard:** `apply_roles_claim_guard` (`claimed_card_guard.py`, wired after the claimed-card guard in
    `satz_models.py`). When a reply claims all roles changed but the saved roles differ, it appends the roles that
    differ. Telemetry is counts only.
- **Frontend:**
  - **`src/chat.ts`:**
    - `profile_photo_card` (states locked / no_photo / has_photo from the live profile list; buttons Add a photo, or
      Change photo / Remove photo, with the lock-screen badge).
    - `shortcuts_card`.
    - An "Open in Settings" button on status cards with `scroll_target` or `open_section`.
    - `bindSettingsSectionLinkEvents` (ids validated).
  - **`src/main.ts`:** one handler, `onSettingsCardOpenSettingsSection`, next to the device unlock handler. It reuses
    the accordion, scroll-target and `requestProfilePhotoFocus` mechanism.
  - **Other files:** two kinds added to the `SettingsUiCard` union in `src/types.ts`; 12 i18n keys; no new CSS classes.
- **Status cards:** the personalization, history and notification cards now carry `scroll_target`.
- **Release gate:** adds `sidecar.test_settings_chat_evals`, `sidecar.test_device_unlock_card` and
  `sidecar.test_history` to the sidecar suite.

## Tests
- **`sidecar/test_settings_chat_evals.py` (21 tests):**
  - Gate positive and negative (drop a surface; unknown tool, unrendered card, missing intent or eval).
  - Shortcuts against keys.ts, prompt block bounds and wiring, capabilities, typo intents, question detection.
  - All 45 eval prompts through the fallback, through `stream_chat` with a plain-text mistral stub, and through a
    stub that calls the tool. Each turn asserts:
    - the expected card or tool;
    - no "Existing profiles" for other questions;
    - no unlock card for the unlocked profile;
    - writes only from `chat_writes`;
    - an unchanged settings snapshot for read-only surfaces and questions.
  - E4/E5 regressions.
- **`scripts/chat_results_check.mjs` section 17:**
  - Photo card states and escaping, with no file input.
  - Shortcuts order and escaping.
  - The status-card deep link, with invalid targets dropped.

## Not verified
- The real app (Tauri): deep-link scroll and focus to `kb-profile-photo` / `kb-history-engine` and the card visuals.
  Only fixture renders and tsc / vite build ran.
- Real cloud models with the new prompt block (only stubs). The root cause of the two unlock cards in E4 could not be
  reproduced from the export. The fix is defensive: no card for an unlocked profile, plus deduplication.
- `design_probe.mjs` modes were not run (machine load, per coordinator).
