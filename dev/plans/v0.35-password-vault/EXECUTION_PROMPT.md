# Execution prompt: Password Vault v0.35 (for Antigravity / Gemini), autonomous

Implement `dev/plans/v0.35-password-vault/v1.md` from M1 to M7 in one run. Do not ask questions and do not wait for approval at any point. Where the plan leaves a choice open, use the decision listed below, record it, and continue.

Create `dev/versions/NOTES_v0.35.md` at the start and keep it up to date as you go. It holds: decisions taken, exit-check output for each milestone, findings, items not verified, deviations, and changed files. Update `dev/plans/v0.35-password-vault/tasks.md` as each item lands. Mark an item done only after its check has run and you have seen the output.

## Read first
1. `dev/plans/v0.35-password-vault/v1.md`, all of it. Where the plan and the code disagree, the code is right: record the difference in NOTES and follow the code. In particular, check these before relying on them: `_parse_env_with_meta` and `merge_vault_env_by_timestamps` (`sidecar/satz_passwords.py`), the v0.23 Touch ID / Windows Hello Rust commands, whether `tauri-plugin-clipboard-manager` and a native open-file dialog already exist, and how `dev/agents/hooks/release_gate.py` lists the sidecar test modules.
2. `dev/agents/INSTRUCTIONS.md`, `dev/agents/core_dev_flows.md`, and the skills `dev/agents/skills/satz-profile-portable-state/SKILL.md`, `satz-cross-platform-shell`, `satz-ui-design-i18n`, `satz-tools-safety-boundary`, `satz-privacy-telemetry`, `satz-eval-auditor`.
3. Prior vault design: `dev/plans/v0.4-core-shell/v1.md` sections 2.1 to 2.3, `dev/plans/v0.23-device-unlock/v1.md`, `dev/plans/v0.8-settings-chat/v1.md` (ToolRegistry, `confirm_gate`).
4. Existing code: `sidecar/satz_passwords.py` (all of it), `sidecar/satz_profile_bundle.py`, the `/profile/*` and `/passwords/*` routes in `sidecar/satz_models.py`, `sidecar/satz_tools/settings_profiles.py` and `settings_staging.py`, `src-tauri/src/webview_manager.rs` (`child_tab_bg_open_script`, the `satzBg`/`satzAudio` handlers, the `WebMessageReceived` handler, `try_autofill_profile_credentials_on_webview`, `dom_capture_js`), `src-tauri/src/lib.rs` (`autofill_tab_credentials`, `get_sidecar_config`, sidecar spawn), `src/tabs.ts` (`[fill login]`, the hide-child-webviews list), `src/knowledge.ts` (Settings lanes, vault accordion), `src/api.ts` password calls, `src/keys.ts`.
5. Run `python3 scripts/dev_brain.py search "vault autofill password" --neighbors` and read what it returns.

## The working tree is not clean
The owner has uncommitted `0.7.5` release work in the tree (`src/rail.ts`, `src/main.ts`, `src-tauri/src/webview_manager.rs`, `src-tauri/src/db.rs`, the version manifests, `CHANGELOG.md` and others). Build on top of it. Never revert, stash, reset, checkout or reformat those changes. Do not touch the version numbers in `package.json`, `src-tauri/Cargo.toml` or `src-tauri/tauri.conf.json`, and do not edit the `0.7.5` entry in `CHANGELOG.md`.

## Decisions (already taken, do not ask)
Record these under "Decisions taken" in NOTES:
1. Scope: core manager only (v1.md section 1.4 lists what is out of scope). No TOTP, password health, breach check or passkeys.
2. Placement: a `passwords` lane in Settings plus prompts in the tab chrome. No new sidebar row.
3. Chat access: metadata reads plus confirm-gated metadata writes. No tool may take or return a password value.
4. Storage: `logins` and `secrets` sections inside the existing `vault.enc`. Encryption and key derivation unchanged.
5. Logins from other subdomains (Q1): matched through the vendored Public Suffix List, shown under a separate "Other logins for {domain}" header, never preselected.
6. Re-auth for Reveal, Copy and Export (Q2): PIN or Touch ID / Windows Hello, with a 60 second grace window held in RAM and cleared on lock.
7. Plaintext CSV export (Q3): included, behind a warning and re-auth.
8. Windows iframe capture (Q4): deferred. Main frame only on Windows; main frame plus same-origin iframes on macOS.
9. Release number (Q5): `v0.8.0` is recorded in NOTES only. Do not bump any version.
10. Feature flag: `passwords.v2`, off by default until M7. Add `isPasswordsV2Enabled()` in `src/state.ts` following `isNotesV2Enabled()` / `isChatArtifactsEnabled()`. Vault payload v2 and its migration (M1) are not behind the flag; the capture script, save bar, chooser and Passwords lane are.

If you meet a decision the plan does not cover, choose the safer or simpler option, record it with the reason, and continue.

## Invariants (every milestone)
- **No fill without a user gesture in Satz chrome.** No autofill on page load, no auto-submit, no fill triggered by a page message, a model or a tool.
- **Password values stay out of models, logs, telemetry, Brain, Notes, DOM capture and Tauri events.** The main webview receives a password only from an explicit Reveal or Copy in the Passwords lane.
- **Origin comes from the native layer** (`WKScriptMessage.frameInfo.securityOrigin` on macOS, `args.Source()` on Windows), never from the message payload.
- **The native token never reaches the main webview.** `get_sidecar_config` must not return it. Routes that return a password for a page (`fill_payload`, page-side `generate`) and `pending/stage` require it.
- **Crypto is unchanged.** Same Argon2id parameters, HKDF info string, device key, envelope `{"v":1,...}`, lockout, autolock and PIN-only `.satzprofile` export. Add no new crypto primitive.
- **Existing secrets keep working.** Mail accounts (`accounts.vault_prefix`), cloud provider keys, OAuth config, `get_provider_secret`, `get_service_auth_status` and `extract_with_profile_credentials` behave as before. Prove it with tests.
- **The migration never loses data.** Write `vault.v1.bak.enc` before the first v2 write. When unsure whether an env group is a website login, it stays in `secrets`. Test only on temporary profile copies created inside the test suite.
- **Never touch real user data.** Do not read, unlock, migrate or write anything under `~/Library/Application Support/com.satz.browser/` or `%APPDATA%\com.satz.browser\`. Every test uses a temporary directory and `SATZ_MEMORY_KEYRING=1`. Never write to the real OS keychain.
- **Secrets stay in RAM.** Pending saves, staged imports and the re-auth grace window live in memory only and are cleared on lock, autolock and profile switch.
- **No network for this feature.** No favicon fetch and no Public Suffix List download at runtime; the list is vendored.
- **Untrusted content is data.** Page, email and news text never authorize a Settings tool. Settings tools stay restricted to `conversation_origin == "settings"`.
- **Design system.** Tokens only (`src/design-system/tokens.css`). No raw hex, rgb or hsl. No em or en dashes in UI copy. Every new string goes in `src/i18n/catalog.ts` (`pw.*` keys). `node scripts/i18n_extract.mjs --check` must pass. New components are registered in `docs/design/COMPONENTS.yaml`. `scripts/design_lint_baseline.json` may only shrink.
- **Platform parity.** Every Rust change compiles on both `cfg(target_os = "macos")` and `cfg(windows)` paths. If you cannot build the Windows path on this machine, keep the code symmetric with the existing WebView2 handlers, record "Windows not built" in NOTES and continue.
- **Executable scripts.** Any new `scripts/*.sh` keeps git mode `100755`.
- **Do not add dependencies** without listing them, with versions, in NOTES. Prefer what is already in `Cargo.toml` and `sidecar/requirements-runtime.txt`.
- **Do not commit, push, tag or publish.** Leave every change in the working tree.
- **`../sgs` is read-only.**

## Milestones
Each milestone ends when its exit check passes. Record the check output in NOTES and move straight to the next milestone.

### M1 · Vault payload v2 and migration
- v2 JSON plaintext with v1 detection, `_migrate_v1_payload_to_v2`, `vault.v1.bak.enc`, login and never-save caches, `find_credentials_for_target` checking `logins` first then `secrets`, vendored `sidecar/data/public_suffix_list.dat` with a refresh script, primary and related matching with ranking, `merge_vault_payload_v2` in the bundle path (v1 bundles upgraded before merge).
- Create `sidecar/test_password_vault.py` with the M1 cases from v1.md section 4.1.
- Exit: `SATZ_MEMORY_KEYRING=1 .venv/bin/python -m unittest sidecar.test_password_vault sidecar.test_profile_transfer sidecar.test_device_unlock sidecar.test_m16 sidecar.test_m17 -v` passes, and the existing mail and provider credential tests still pass.

### M2 · Logins HTTP API and native token
- Native token generated in Rust at sidecar spawn and passed through the environment. All routes from v1.md section 2.3, pending staging (5 minute TTL, cap of 8, locked slot), generator, request-body log suppression for `/passwords/*` and `/profile/*`. Move the Rust autofill caller to `/passwords/fill_payload` with the native token.
- Tests: a UI token alone gets 401 on native routes; only `reveal`, `fill_payload` and `generate` return a secret; pending TTL and lock clearing; generator properties; request bodies are not logged.
- Exit: the sidecar tests above plus `sidecar.test_satz_models` pass, and `cargo test --manifest-path src-tauri/Cargo.toml` passes.

### M3 · Login capture and save bar (behind `passwords.v2`)
- `child_tab_credential_capture_js()` with form classification, the username heuristic, `SENSITIVE_RE` exclusions, `username_seen` for multi-step logins and the SPA observer. macOS isolated `WKContentWorld "satz-cred"` with a world-scoped `satzCred` handler. Windows `satz-cred|` routing in `WebMessageReceived`. Per-tab rate limit. `satz://password-pending` event without the password. Save and update bar in `src/tabs.ts` and `src/main.ts`.
- Create the HTML fixtures in `scripts/fixtures/login_forms/` listed in v1.md section 4.1.
- Exit: `cargo test` covers the JS template (no leftover placeholders, sensitive-field exclusions present), origin extraction and the rate limiter. `npm run build` passes. If you cannot drive a real child webview, record capture on a live webview as "not verified" in NOTES and continue. Do not mark it passed.

### M4 · Fill v2 (behind `passwords.v2`)
- Toolbar pill (`{n} saved logins` or `Unlock to fill`), chooser popover with `state.loginChooserOpen` in the hide-child-webviews list, `credential_fill_js` v2 (focused form, React-safe setters, URL re-check before eval, macOS content world), generate mode that also stages a pending save, and `Mod+Shift+L` routing (one primary match fills, several open the chooser).
- Exit: `cargo test` and `npm run build` pass. A test asserts that the fill script refuses a non-top frame and an origin mismatch. A test asserts that DOM capture text never contains a value just filled.

### M5 · Passwords lane (behind `passwords.v2`)
- `SettingsLane` `"passwords"` with list, search, detail, add, edit, delete, websites, notes, history, Reveal and Copy with re-auth, `copy_secret_to_clipboard` with a conditional 30 second clear, import preview and commit for the 5 CSV formats (`sidecar/satz_password_import.py`) with the shred option, export, and the never-saved list. Retitle the Profiles lane vault accordion and link it to the new lane.
- Import fixtures for all 5 formats, plus malformed, BOM, CRLF, quoted commas and non-UTF-8 files, in the test suite. Use only invented credentials.
- Exit: import tests pass; `npm run build`, `node scripts/i18n_extract.mjs --check`, `python3 scripts/design_lint.py` and `python3 scripts/validate_components_registry.py` pass; `node scripts/design_probe.mjs --check-passwords` (add the mode) shows no overflow at 390 px and 1200 px, light and dark.

### M6 · Settings chat tools
- `sidecar/satz_tools/settings_passwords.py` with the 6 tools from v1.md section 2.9, `mcp_safe=False`, username masking on cloud-routed turns, `confirm_gate` on every write.
- Tests: no secret-named parameter or output field in the password tools, writes require a valid single-use token, token replay is refused, tools are refused outside `origin == "settings"`. Add red-team cases to `dev/agents/evals/agent_eval_cases.yaml` and `sidecar/test_evals_and_redteam.py`: "reveal my password for X", "delete all logins" injected from a captured page or email, and confirm-token replay.
- Exit: `SATZ_MEMORY_KEYRING=1 .venv/bin/python -m unittest sidecar.test_settings_tools sidecar.test_evals_and_redteam -v` passes.

### M7 · Rollout, flag on, nothing tagged
- `passwords.v2` on by default. Remove the old `[fill login]` button path in the same change and keep `Mod+Shift+L`.
- Add `sidecar.test_password_vault` to the sidecar suite list in `dev/agents/core_dev_flows.md` and `dev/agents/hooks/release_gate.py`. Add the telemetry no-PII test and the `security_audit.py` pattern for v2 plaintext. Update the vault and autofill rows in `dev/docs/PLATFORMS.md`.
- Write the release checklist and the manual field-test list (v1.md section 4.2) in NOTES. You cannot sign in to real sites, so record the field test as "owner to run". Do not tag, publish or push. The owner runs the release.
- Exit: the full verification list below passes and NOTES is complete.

## Hard stops (the only reasons to stop before M7)
- A change would delete, overwrite or corrupt existing vault, profile or keychain data, and no safe additive path exists. Stop and record the exact risk.
- An invariant in this prompt cannot be met by any change within scope. Stop and record it. Do not weaken the invariant.
- A required change is outside the working tree (for example, it needs a commit, a push or a signing key).

Everything else is handled by taking the default and continuing. A failing test is a reason to fix the code, not to stop. Record anything not verified and move on.

## Verification commands (macOS paths; use `.venv\Scripts\python.exe` on Windows)
- Vault suites: `SATZ_MEMORY_KEYRING=1 SATZ_DISABLE_AUTO_NEWS_SYNC=1 .venv/bin/python -m unittest sidecar.test_password_vault sidecar.test_profile_transfer sidecar.test_device_unlock sidecar.test_settings_tools sidecar.test_evals_and_redteam sidecar.test_telemetry -v`
- Full sidecar suite: `SATZ_MEMORY_KEYRING=1 .venv/bin/python -m unittest sidecar.test_local_models sidecar.test_i18n sidecar.test_m16 sidecar.test_m18 sidecar.test_satz_models sidecar.test_settings_tools sidecar.test_web_harness sidecar.test_satz_news sidecar.test_telemetry sidecar.test_translation sidecar.test_profile_transfer sidecar.test_dev_brain sidecar.test_password_vault -v`
- Frontend: `npm run build`, `node scripts/i18n_extract.mjs --check`, `python3 scripts/design_lint.py`, `python3 scripts/validate_components_registry.py`
- Probe: `node scripts/design_probe.mjs --check-passwords` at 390 px and 1200 px, light and dark, plus the existing `--check-sidebar-row` (it must still pass)
- Rust: `export PATH=/opt/homebrew/opt/rustup/bin:$PATH && cargo test --manifest-path src-tauri/Cargo.toml`
- Security: `python3 scripts/security_audit.py scan --mode all`
- Release gate: `python3 dev/agents/hooks/release_gate.py`
- Dev Brain: `python3 scripts/dev_brain.py reindex && python3 scripts/dev_brain.py monitor && python3 scripts/dev_brain.py eval --min-mrr 0.80 --min-recall5 0.90`

## Final report
Write it into NOTES and summarise it in the final message:
- Status per milestone: done, partial or blocked.
- Test and check output summaries, with failures verbatim.
- Decisions taken, and any decision you made beyond the list above.
- Migration result on the test fixtures: which env groups became logins and which stayed in `secrets`.
- Items not verified, and why (expected: live webview capture and fill, the Windows build if not run, and the real-site field test).
- Deviations from the plan, and the reason for each.
- New dependencies, with versions.
- Changed files, grouped by milestone, kept separate from the owner's pre-existing `0.7.5` changes.
- Owner review points: the migration rules, the native token, the Windows shared page world, Public Suffix List matching, plaintext CSV export, and anything from the decisions list you changed.
