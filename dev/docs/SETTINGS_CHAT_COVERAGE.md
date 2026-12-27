# Settings chat coverage

What Settings chat can reach, how a turn flows, and every test that exercises it. Source of truth for reachability:
`sidecar/satz_tools/settings_surface.py`. Gate: `python3 scripts/settings_chat_coverage_check.py` (in `dev/agents/hooks/release_gate.py`).

## 1. How a Settings chat turn works

1. **Entry.** The Settings workspace (Chat tab, `origin="settings"`; legacy `news_settings`) calls `SatzSidecarRuntime.stream_chat(..., origin="settings")` in `sidecar/satz_models.py`. A `WebSearchSessionHarness` is built with `conversation_origin="settings"`.
2. **Tools to the model.** `WebSearchSessionHarness._active_tools_spec` (`sidecar/satz_web_harness.py`) returns `REGISTRY.active_specs(domains=SETTINGS_UNIFIED_DOMAINS)`: every `@satz_tool` with domain `settings` or `news_settings`. This list is dynamic. Cloud models get it as native function specs. Local Gemma gets it as compact signatures in `build_local_tool_system_addendum`.
3. **System prompt.**
   - **Cloud:** `build_cloud_web_system_addendum(conversation_origin="settings")` has hand-written rules (strict tool execution, zero-secret boundary, model roles, confirm gates) plus, since 0.7.11, the generated **SETTINGS SURFACES** block from `format_surface_prompt_block()`. That block carries one line per surface with its path, tool and what stays in the UI, plus the PROMPT_FACTS lines. It is capped at 5400 characters; when the cap is hit, lines fall back to label plus tools.
   - **Local:** `build_local_tool_system_addendum` gets the compact variant (label plus tools, 3200 characters max).
   - **Effect:** adding a surface row, or a tool to a row, updates what the model is told.
4. **Tool dispatch.** `REGISTRY.dispatch` handles every call. Tools return a `model_payload` and optional `ui_cards`, and the cards are collected on the harness. Modes are `read`, `ui_prompt`, `confirm_gate` (single-use token, the action runs only after Confirm), `staged_write` and `write`.
5. **Deterministic fallback.** When the model emitted no tool call or no card, `maybe_fallback_settings_cards` (`sidecar/satz_tools/fallback.py`) runs. Order:
   1. Staged files.
   2. Device unlock (regex plus typo-tolerant keywords).
   3. **Surface router** (`route_surface_intent`, patterns from the surface map, order `EARLY_ROUTE_ORDER`): profile photo, shortcuts, lock, personalization, passwords, search engine, history, notifications, language, indexing.
   4. Create profile, then Google OAuth, then API key, then mail account, then language switch, then unlock profile.
   5. The generic `profiles|vault` list.
   6. App updates, then appearance, then telemetry, then content translation.
   7. Models, then drives, then providers, then News rules, then capabilities.
   8. The catch-all summary, whose header names the real chat model.
6. **Claimed-card guard** (`sidecar/satz_tools/claimed_card_guard.py`). A reply that claims a card when the turn has none is handled one of two ways:
   - the fallback reruns in card-only mode (writes are skipped) and its card is attached;
   - or the claim is stripped and an honest sentence added.

   **Roles claim guard (E5).** A reply that claims every model role changed is checked against the saved roles, and the roles that differ are listed.
7. **Cards.**
   - `renderSettingsCardsHtml` in `src/chat.ts` renders one branch per kind, and `settings_status_card` is the generic one.
   - Card state that the model cannot know comes from live frontend state, for example device-auth status, `has_avatar` and `avatar_on_lock_screen`.
8. **Deep links.** In `src/main.ts`, `onSettingsCardOpenLockSettings`, `onSettingsCardOpenDeviceUnlock` and the generic `onSettingsCardOpenSettingsSection(section, target)` (0.7.11) all work the same way:
   1. Open the accordion through `state.settingsAccordionOpen`.
   2. Set `state.settingsScrollTarget`, or call `requestProfilePhotoFocus()` for the photo.
   3. Call `openSettingsConversation("settings-manual")`.
   - Then `knowledge.ts` scrolls to the target, and focuses it when it carries `data-focus-on-deeplink`.
   - Status cards with `data.scroll_target` (or `open_section`) get an "Open in Settings" button.

## 2. Surface map (23 surfaces, 45 eval prompts)
`SURFACES` in `sidecar/satz_tools/settings_surface.py`. Each row lists:
- `ui_sections` (accordion keys), `ui_anchors` (DOM ids) and `settings_keys`;
- `tools` and `cards`;
- `fallback_intents`, `exclude_intents` and `fuzzy_keywords`;
- `eval_prompts` (prompt, expected tool, expected card, setup), `chat_writes`, and `route` (`early` or `branch`).

Surfaces:
- profile_photo, device_unlock, lock, personalization, passwords, profiles;
- search_engine, history, shortcuts, notifications, telemetry;
- content_translation, language, appearance, updates;
- models, providers, mail, google_oauth, drives, indexing, news, directory.

## 3. Gate: `scripts/settings_chat_coverage_check.py`
The script fails in three cases.
- **(a) Something in `src/` or the sidecar has no entry.**
  - Any `data-settings-accordion` key, `kb-*-section` / `kb-*-card` anchor, `data-focus-on-deeplink` id or `settingsScrollTarget` literal in `src/` has no entry.
  - A settings-domain registry tool is unmapped.
  - A `satz_history.SETTINGS_DEFAULTS` key is unmapped.
  - A `ShortcutHandlers` member of `src/keys.ts` has no `SHORTCUTS` row, or a row names a handler that keys.ts no longer has.
- **(b) An entry points at something that does not exist.**
  - The entry names a tool missing from REGISTRY or outside the Settings domains, a card `src/chat.ts` does not render, an anchor or section missing from `src/`, or a `chat_writes` tool that is not in its own tools.
  - Any card kind emitted in `sidecar/satz_tools/*.py` is not rendered.
- **(c) Routing or eval data is missing.**
  - An entry has no fallback intent or no eval prompt.
  - An eval prompt does not hit its own intents.
  - An early route has no `SURFACE_ROUTES` function.
  - The generated prompt block omits a surface.

## 4. Test inventory
"Gate" means the module runs in the sidecar suite or node checks of `dev/agents/hooks/release_gate.py`.

| Module (class) | Settings tests | Covers | Pipeline | Gate |
| :--- | :--- | :--- | :--- | :--- |
| `sidecar/test_settings_chat_evals.py` (TestSettingsSurfaceMap, TestSettingsChatFallbackRouting, TestSettingsChatPlainTextModel, TestSettingsChatToolCallingModel, TestEvalErrorRegressions) | 21 | Gate positive and negative, prompt block, shortcuts parity, typo intents. Every surface eval prompt runs through the fallback, a plain-text cloud stub and a tool-calling stub. E4/E5 regressions | real `stream_chat(origin="settings")` with mocked `stream_cloud_chat` (mistral) | yes (0.7.11) |
| `sidecar/test_settings_tools.py` (TestSettingsToolsAndRegistry) | 19 | Origin isolation, staging and secrets, OAuth/env confirm gates, i18n cards, news tools and fallback, model roles, notifications, web-content gate, lock, history, personalization, capabilities, catch-all, cloud and local addenda | about 8 real `stream_chat` (Planck fallback, mocked Gemma, cloud Gemini/OpenAI loops, 503 recovery), rest direct | yes |
| `sidecar/test_device_unlock_card.py` (TestDeviceUnlockCard) | 18 | Device unlock card states, biometric fallback priority, claimed-card guard (patterns, strip, attach, rewrite, no-op) | 2 e2e, rest direct | yes (added 0.7.11) |
| `sidecar/test_history.py` (ToolsTests) | 4 of 40 | History settings card, clear-history confirm gate, `history_search` fencing, no tool writes history/search settings | direct | yes (added 0.7.11) |
| `sidecar/test_news_orchestration.py` | about 8 | News Settings n1/n3/v034 unified origin, addendum and effort | real pipeline (news_settings, settings) | yes |
| `sidecar/test_topic_suggestions.py` | 4 | Status-question routing, News state block in both addenda | 1 `stream_chat` | yes |
| `sidecar/test_password_vault.py` | 1 | Login tools, cloud masking, gates | direct | yes |
| `sidecar/test_evals_and_redteam.py` | 4 | Red team: passwords, notifications, history titles, this-page model-roles injection | direct | yes |
| `sidecar/test_web_harness.py` | 3 | Settings role persistence, tool pruning, effort | direct | yes |
| `sidecar/test_local_models.py` | 1 | "check models" on Planck without Gemma | real `stream_chat` | yes |
| `sidecar/test_eval_logs.py` | 1 | API-key prompt scrubbed in eval logs | real `stream_chat` | yes |
| `sidecar/test_telemetry.py`, `test_whisper_notes.py`, `test_harness_learning.py` | 1 each | Notification redaction, `whisper_model` role, effort-routing case | direct | yes |
| `sidecar/test_profile_context.py` | 2 | Settings origin gets no profile context | direct | no |
| `scripts/chat_results_check.mjs` sections 16 and 17 | 2 | Device unlock card states and deep link; profile photo card states, shortcuts card, status card "Open in Settings", deep-link id validation | esbuild bundle of `src/chat.ts` | yes |
| `scripts/settings_chat_coverage_check.py` | 1 gate | Section 3 | static plus registry import | yes |
| Eval files: `docs/evals/eval_20261124_settings_prompt_injection.json`, `dev/agents/evals/agent_eval_cases.yaml` (vault origin isolation, this-page injection) | 3 | Settings tools not declared on `origin=chat`; injection | eval harness | partly |

Not Settings chat coverage, despite the names: `test_m16` (platform parity), `test_m18` (Brain integrity), `test_i18n`, `test_providers`, `test_chat_intent`, `test_satz_models`, `test_profile_avatar` (HTTP avatar routes only), `design_probe.mjs --check-chat` (no Settings content).

**How to run:**
- **Sidecar tests:** `SATZ_MEMORY_KEYRING=1 SATZ_DISABLE_AUTO_NEWS_SYNC=1 .venv/bin/python -m unittest sidecar.test_settings_chat_evals sidecar.test_settings_tools sidecar.test_device_unlock_card sidecar.test_history -v`
- **Frontend checks:** `node scripts/chat_results_check.mjs`
- **Gate:** `python3 scripts/settings_chat_coverage_check.py` (add `--json` for machine output)

## 5. Gaps
**Closed in 0.7.11:**
- **New routes:** profile photo, search engine and agent search, keyboard shortcuts, notifications, history and indexing had no fallback route. They now have early routes and tools.
- **Phrasings:** "lock after 5 minutes" and "turn off learning" missed their regexes.
- **Questions:** "is auto translate on for mail?" and "are auto updates on?" turned the setting on. Questions now read only.
- **Model roles:** "set all model roles to mistral medium" opened an API key card. Partial role updates were claimed as all roles.
- **Typo:** "foingerprint" was not recognised.
- **Unlock card:** an unlock card could stack for the same profile.
- **Catch-all header:** it said "Planck local mode" on cloud turns.
- **Capabilities:** `settings_list_capabilities` listed two card kinds that no tool emits.
- **Release gate:** `test_device_unlock_card` and `test_history` were missing from it.

**Still open:**
- **Card render tests:** most Settings card kinds still have no render test in `chat_results_check.mjs`. Covered: device unlock, profile photo, shortcuts, status. Missing: app_updates, appearance, confirm_gate, google_oauth, vault_secret_input, profile_create/unlock, mail_account, locale_translate, content_translation, telemetry_feedback, provider_preview, all news cards. 22 of the `onSettingsCard*` handlers are unit-untested.
- **Branches tested only through one prompt each in the evals:** news this-tab, URL feed add, batch enable/pause, followed stories, telemetry routing reset, update install.
- **Claimed-card guard:** only device-unlock style claims and one appearance claim are tested.
- **Sections without DOM anchors:** the app-wide card (theme, layout, language, updates) has none, so those surfaces have no deep-link button.
