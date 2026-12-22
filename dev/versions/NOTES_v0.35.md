# Release Notes — v0.35 Password Vault & Autofill (`v0.8.0` working notes)

> Note: Per `dev/plans/v0.35-password-vault/EXECUTION_PROMPT.md`, version manifests (`package.json`, `src-tauri/Cargo.toml`, `src-tauri/tauri.conf.json`, `CHANGELOG.md`) are NOT bumped here; `v0.8.0` is tracked in these working notes only. Pre-existing `0.7.5` edits in the working tree are tracked separately from v0.35 changes.

## Decisions Taken

- **D1 (Scope):** Core password manager only (no passkeys/WebAuthn, TOTP authenticator, dark-web breach checks, or security audit scoring).
- **D2 (UI Entry):** Dedicated `Passwords` settings lane (`SettingsLane = "passwords"`) plus tab-chrome prompts (save/update bar + Fill v2 chooser popover). No new sidebar icon.
- **D3 (Chat Agent Boundary):** Six declarative tools in `sidecar/satz_tools/settings_passwords.py` covering metadata queries (`list`, `search`, `status`) and confirm-gated mutations (`save_metadata`, `delete`, `generate_fill`). Password/secret values are never returned to any chat model.
- **D4 (Vault Layout & Crypto):** Both `logins` and `secrets` live inside `profiles/<pid>/vault.enc` encrypted with existing Argon2id + HKDF + AES-256-GCM crypto; payload envelope upgraded to `satz-vault/2` with automatic v1 -> v2 migration writing `vault.v1.bak.enc` before the first rewrite.
- **D5 (Platform Boundary):** PSL matching shows eTLD+1 subdomain siblings under `Other logins for {domain}` without preselecting them. Windows WebView2 credential capture targets the main frame (`iframe` capture deferred to a later release; recorded here and in `dev/docs/PLATFORMS.md`).
- **Q1–Q5 Defaults:** Re-auth via active PIN or OS `device_auth` (Touch ID / Windows Hello) grants a 60 s RAM-only grace window cleared on lock/autolock. Plaintext CSV export requires re-auth + warning confirmation. Password UI copy uses hyphens/commas/periods only (zero em/en dashes).

## Milestone Progress & Exit Checks

| Milestone | Status | Notes / Verification |
| --- | --- | --- |
| M1 — Vault Payload v2, PSL Matching, Merge & Migration | Done | `Ran 28 tests in 11.740s — OK` (`test_password_vault`, `test_profile_transfer`, `test_device_unlock`, `test_m16`, `test_m17`, `test_providers`, `test_google_auth`), PSL 13001 lines |
| M2 — Sidecar Native Token, HTTP Routes, Generator & Log Suppression | Done | `Ran 7 tests in 5.299s — OK` (M1+M2); `cargo test` `38 passed; 0 failed` |
| M3 — Child WebView Credential Capture & Save/Update Prompt | Done | `cargo test`: `39 passed`; `npm run build` + `i18n_extract` + `design_lint` + `validate_components_registry` PASS; live WKWebView / Windows interactive run unverified here |
| M4 — Fill v2 Chooser, Shortcut Routing & DOM-Capture Safety | Done | `cargo test` `40 passed`; `vite build` + `i18n_extract` + `design_lint` + `validate_components_registry` (51 components, 903/903 classes) PASS |
| M5 — Passwords Settings Lane, Re-Auth, Clipboard & 5-Format CSV Import/Export | Done | `vite build`, `i18n_extract` (2161 keys, 0 errors), `design_lint` (0 violations), `validate_components_registry` (52 components, 958/958 classes), `design_probe.mjs --check-passwords` PASS (`ok: true` Light/Dark 1200/390) |
| M6 — Agent Tools & Red-Team Eval Cases | Done | `Ran 31 tests in 20.633s — OK` (`test_settings_tools`, `test_evals_and_redteam`, `test_password_vault`); cloud username masking, zero secret schemas, single-use confirm gates |
| M7 — Enable `passwords.v2`, Docs, Security & Release Gates | Done | `release_gate.py` ALL GATES PASSED (`Ran 291 tests in 134.162s — OK`, `cargo test` `41 passed`, `vite build`, `i18n_extract`, `design_lint`, `validate_components_registry`, staged runtime `-I` smoke test); `security_audit.py` 0 findings (709 files); `design_probe.mjs --check-passwords` & `--check-sidebar-row` OK; Dev Brain `mrr=0.9265 recall@5=1.0`. Live GUI & Windows build field tests remain unverified locally. |

## Pre-Existing `0.7.5` Tree Separation

The following files had pre-existing uncommitted `0.7.5` edits before v0.35 work started and are NOT attributed to v0.35 except where explicitly modified for v0.35 (detailed in `v0.35 Files Changed` once edited):
`dev/agents/INSTRUCTIONS.md`, `dev/agents/core_dev_flows.md`, `dev/agents/release_management.md`, `dev/agents/skills/*`, `docs/design/COMPONENTS.yaml`, `scripts/chat_results_check.mjs`, `scripts/design_probe.mjs`, `sidecar/satz_mail.py`, `sidecar/satz_models.py`, `sidecar/satz_web_harness.py`, `sidecar/test_web_harness.py`, `src-tauri/src/lib.rs`, `src/chat.ts`, `src/design-system/components.css`, `src/i18n/catalog.ts`, `src/mail.ts`, `src/main.ts`, `src/notes_v2.ts`.

## v0.35 Files Changed

- `sidecar/data/public_suffix_list.dat` — Vendored Mozilla Public Suffix List (13,001 lines, ICANN + private domains).
- `scripts/update_psl.py` — Offline/online Mozilla PSL updater (`--url`, `--from-file`, `--from-gz`) with marker validation.
- `scripts/prepare_sidecar_bundle.py` — Added `"data"` to `_SIDECAR_SUBDIRS` so `sidecar/data/public_suffix_list.dat` is staged into bundles.
- `sidecar/satz_passwords.py` — v2 vault payload (`satz-vault/2`), `_migrate_v1_payload_to_v2` + `vault.v1.bak.enc` single backup, `_unlocked_logins_cache` / `_unlocked_never_save_cache` / 60s re-auth grace, PSL `etld_plus_1` matching + primary/related ranking, `merge_vault_payload_v2`.
- `sidecar/satz_profile_bundle.py` — v2 vault export/import + v1 bundle auto-upgrade on import.
- `sidecar/satz_password_import.py` — 5-format CSV importer (`chrome`, `firefox`, `safari`, `bitwarden`, `1password`), BOM + normalized headers, RAM staging manager with conflict policies & optional file shredding.
- `src-tauri/src/lib.rs` — Generated `SATZ_SIDECAR_NATIVE_TOKEN` at sidecar spawn (`SidecarState.native_token`, never exposed via `get_sidecar_config`), added `fill_generated_password_in_tab`, `copy_secret_to_clipboard` (macOS NSPasteboard concealed/transient markers + 30s conditional clear; Windows `GetClipboardSequenceNumber`), and `pick_password_import_csv_file`.
- `src-tauri/src/webview_manager.rs` — Moved `autofill_tab_credentials_impl` / `try_autofill_profile_credentials_on_webview` to `/passwords/fill_payload` (`X-Satz-Native-Token`), added `child_tab_credential_capture_js()` (`WKContentWorld "satz-cred"` + `satzCred` on macOS, `satz-cred|` + `args.Source()` main-frame on Windows), 5/10s rate limiter, multi-step `username_hint`, `satz://password-pending` event, `build_credential_fill_js` v2 with URL re-check & generate mode, plus M3/M4 Cargo unit tests.
- `sidecar/satz_models.py` — Enforced `X-Satz-Native-Token` + non-CORS gate on `/passwords/fill_payload` and `/passwords/pending/stage`, wired `/passwords/*` login CRUD/match/reauth/pending/generate/import/export routes, added `is_sensitive_vault_route` log suppression.
- `scripts/fixtures/login_forms/` — Added `standard_login.html`, `spa_multistep.html`, `change_password.html` test fixtures.
- `src/types.ts`, `src/state.ts`, `src/api.ts` — Enabled `isPasswordsV2Enabled()` by default (`true` in M7), added `SettingsLane` `"passwords"`, `LoginEntryMetadata` / `PendingLoginItem` / `PasswordMatchResult` / `PasswordImportPreview` types, and `/passwords/*` + clipboard/picker IPC helpers.
- `src/passwords_view.ts`, `src/knowledge.ts`, `src/tabs.ts`, `src/main.ts` — Added `#region-pw-bar` save/update/locked bar, Fill v2 toolbar pill & chooser popover (removed legacy `[data-autofill-tab]` fallback while keeping `Mod+Shift+L`), full `Passwords` settings lane (`renderPasswordsLaneHtml` + `bindPasswordsLaneEvents`), and retitled Profiles Vault accordion to `"API keys and app passwords"` with a link to Passwords.
- `src/i18n/catalog.ts`, `src/design-system/components.css`, `docs/design/COMPONENTS.yaml` — Added `top.passwords_lane`, `pw.bar.*`, `pw.fill.*`, `pw.vault.*`, and `pw.mgr.*` keys (zero em/en dashes), token-only styles for `.pw-*`, and registered `organism.pw_save_bar`, `organism.pw_chooser_popover`, and `organism.pw_manager`.
- `scripts/design_probe.mjs` — Added `--check-passwords` UI probe (master-detail, generator, import UI, Light/Dark, Desktop 1200x800 / Mobile 390x844).
- `sidecar/satz_tools/settings_passwords.py`, `sidecar/satz_tools/__init__.py`, `sidecar/satz_tools/settings_staging.py`, `sidecar/satz_web_harness.py` — Added 6 declarative password tools (`settings_list_logins`, `settings_open_passwords_lane`, `settings_prepare_delete_login`, `settings_prepare_update_login`, `settings_prepare_never_save`, `settings_prepare_import_passwords`), cloud username masking, single-use confirm gates, and CSV staging classification.
- `sidecar/satz_evals.py`, `dev/agents/evals/agent_eval_cases.yaml`, `sidecar/test_evals_and_redteam.py`, `sidecar/test_password_vault.py`, `sidecar/test_telemetry.py` — Added password prompt-injection red-team vectors/tests, M6 tool isolation & gate tests, security_audit v2 plaintext tests, and telemetry no-PII tests.
- `scripts/security_audit.py`, `dev/agents/core_dev_flows.md`, `dev/agents/hooks/release_gate.py`, `dev/docs/PLATFORMS.md` — Added `vault.v1.bak.enc` & `satz-vault/2` plaintext pattern checks, registered `sidecar.test_password_vault` in test suites/release gate, and updated macOS/Windows vault & autofill matrix.

## Unverified Items & Platform Gaps

- **Windows Build & Runtime:** Executed all automated checks on macOS `aarch64`; Windows (`WebView2`, `WebMessageReceived` / `args.Source()`, Win32 `GetOpenFileNameW`, `GetClipboardSequenceNumber`) was NOT compiled or executed locally and remains unverified until run on a Windows build box.
- **Interactive Live WebView / Section 4.2 Field Test:** Live WKWebView / WebView2 interactive sign-ins across external production websites (`GitHub`, `Google`, `Microsoft`, `Amazon`, `Netflix`, etc.) and physical Chrome/Safari CSV shredding field test were not executed interactively in the headless/sandboxed agent environment (automated verification used Cargo JS template / origin-extraction / no-leak tests, loopback sidecar HTTP tests, local HTML fixtures under `scripts/fixtures/login_forms/`, and headless Chrome UI probes).
- **Windows Same-Origin Iframe Capture:** Intentionally deferred (`webview_manager.rs` restricts Windows `satz-cred|` capture to main frame via `args.Source()`, while macOS `WKContentWorld "satz-cred"` supports main frame + same-origin iframes).
