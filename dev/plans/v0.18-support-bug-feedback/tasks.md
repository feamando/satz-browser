# Tasks: `v0.18-support-bug-feedback`

- **Plan:** [v1.md](v1.md)
- **Status:** Implemented (Automated Gates & Release Binary Verified)

## Checklist
- [x] Confirm target `SATZ_FEEDBACK_EMAIL` address (`ngorshkov@proton.me`) and security-audit configuration
- [x] Add `feedback` icon (`src/design-system/icons.ts`), rail footer button (`src/rail.ts`), and contextual shortcuts (`src/status.ts`, `src/knowledge.ts`)
- [x] Implement frontend breadcrumb ring, `error`/`unhandledrejection` capture, and queued `/telemetry/event` forwarding (`src/telemetry_client.ts`, `src/main.ts`)
- [x] Wire `record_error()`, subsystem timings, exception hooks, enhanced scrubbing, and `GET /telemetry/bug-context` (`sidecar/satz_telemetry.py`, `sidecar/satz_models.py`, `sidecar/satz_mail.py`)
- [x] Add `open_external_mailto` command, `sidecar.log` rotation, and watchdog crash capture (`src-tauri/src/lib.rs`)
- [x] Build Feedback / Bug Report glass popup with `Send with Satz` (2-step Send Gate + 10s Undo) and `Send via another app` (`mailto:`, copy full email, Gmail/Outlook webmail tab, `.txt` export) (`src/feedback.ts`, `src/tabs.ts`, `src/state.ts`, `src/api.ts`, `src/design-system/components.css`, `src/i18n/catalog.ts`)
- [x] Add automated Rust and Python tests (`src-tauri/src/lib.rs`, `sidecar/test_telemetry.py`)
- [x] Run `i18n_extract.mjs --check`, `npm run build`, `cargo test`, `release_gate.py`, `security_audit.py`, and Windows `tauri build --no-bundle`
- [ ] Run interactive UI check on newly built `satz-browser.exe` (kept installed instance PID 28756 undisturbed)
- [x] Sync `dev_brain.py reindex && monitor && eval`
