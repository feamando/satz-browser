# Tasks: `v.0.30-local-model-eval-capture`

- **Plan:** [v1.md](v1.md)
- **Status:** Implemented (Desktop Rust `cargo test` not run locally; `cargo` unavailable in environment)

## Checklist
- [x] Design & plan approval (`v1.md`)
- [x] Implement local `eval_exchanges` store (`profiles/<id>/eval_exchanges.sqlite` + separate `dev/evals/preunlock/` buffer) with secret stripping and retention pruning (`sidecar/satz_eval_store.py`)
- [x] Wire model request/response & tool-call capture hooks (`sidecar/satz_models.py`, `sidecar/satz_web_harness.py`, `sidecar/satz_news.py`, `sidecar/satz_mail.py`)
- [x] Add local-timezone date-range summary, plaintext export, and clear endpoints (`/evals/logs/*`)
- [x] Add attachment support + `confirm_line` size reporting to Mail Send Gate (`sidecar/satz_mail.py`)
- [x] Add date-range picker (defaulting to local today) & eval export flow in Feedback modal + Settings/Brain entrypoints (`src/feedback.ts`, `src/telemetry_client.ts`, `src/knowledge.ts`, `src/i18n/catalog.ts`)
- [x] Automated unit & integration tests (`sidecar/test_eval_logs.py`, `npm run build`, `i18n_extract.mjs --check`, `security_audit.py`)
- [x] `release_gate.py --quick` + `dev_brain.py reindex && eval` verification (full `cargo test` pending environment with Rust toolchain)
