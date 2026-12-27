# v0.46 Eval & Error Hardening Tasks (ships in 0.7.11)

- **Plan:** [v1.md](v1.md)
- **Status:** Complete (ships in 0.7.11)

## Checklist
- [x] **E1 - Real app version** (Rust `SATZ_APP_VERSION`, sidecar fallback, telemetry, settings status, updater card, bump script + parity check).
- [x] **E2 - Empty answers never `ok`** (one retry, visible error, `status: empty`, stalled stream code).
- [x] **E3 - Feed store thread safety** (serialize planck3 store use, last-good fallback, concurrency test).
- [x] **E4/E5 - Settings chat routing and claims** (typo-tolerant device-unlock intents, no unlock card for the unlocked profile, real mode in status header, prompt facts, model roles all applied, evals with typos).
- [x] **E6 - Drive permanent errors back off.** (`satz_drives.py`, `test_bg_job_hardening`, `err-drives-permanent-http-retry`)
- [x] **E7 - Bookmark indexer per-host backoff and login-host skip.** (`satz_bookmark_hosts.py`, `satz_models.run_bookmark_index_pass`, `err-bookmark-host-retry`)
- [x] **E8 - Translation batch retry/split.** (`satz_translate.py`, `err-translation-batch-timeouts`)
- [x] **E9 - Mail sync reconnect after timeout; foreign key fix.** (`satz_mail.py`, `err-mail-imap-timed-out-reuse`, `err-mail-sync-fk-account-gone`)
- [x] **E10 - Mail pipeline budget guard.** (`satz_mail_pipeline.py`, `err-mail-pipeline-budget-tail`)
- [x] **E11 - Quiet client disconnects.**
- [x] **E12 - Settings > History false "locked"** (`src/history_view.ts`, `err-history-settings-false-locked`).
- [x] **E13 - Settings chat coverage gate + profile photo card.** (`dev/versions/NOTES_v0.7.11_settings_coverage.md`)
- [x] **E14 - SMTP send: reconnect on timeout, never resend after DATA** (`satz_mail.py`, `TestE14SmtpNoDuplicateSend`, `err-mail-smtp-timeout-duplicate-risk`).
- [x] **E15 - Mail upserts keep child rows** (`messages`/`accounts` `ON CONFLICT DO UPDATE`, `TestE15UpsertKeepsChildren`, `err-mail-replace-cascade-wipe`).
- [x] **Release verification + corner cases (v1.md §4)**, then the 0.7.11 release. (Full suite 601 tests, cargo 94, all gates, 14 probe modes; corner cases mapped to probes/tests, Settings > History after unlock added to `--check-history-suggest`; see NOTES_v0.46.md.)
