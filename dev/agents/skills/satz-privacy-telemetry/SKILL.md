---
name: satz-privacy-telemetry
description: >-
  Use this skill when modifying local telemetry storage, bug/feedback reporting,
  PII/secret scrubbing, security_audit.py patterns, log rotation, or opt-in hosted sync.
---

# Satz Privacy, Telemetry & Bug Feedback Skill

Telemetry Manager: [satz_telemetry.py](../../../../sidecar/satz_telemetry.py) · Feedback UI: [feedback.ts](../../../../src/feedback.ts) · Security Scanner: [security_audit.py](../../../../scripts/security_audit.py)

## Privacy & Scrubbing Invariants
1. **Runtime vs Repo Separation:** Desktop runtime telemetry writes strictly to `<app_data_dir>/dev/` (`telemetry.sqlite`, `events.jsonl`, `shell_events.jsonl`, `sidecar.log`); repo development metrics live under workspace `dev/` and must never contain real local home paths, API tokens, IBANs, or unallowlisted personal emails.
2. **Scrub Before Persist:** Route all telemetry properties, frontend breadcrumbs (`src/telemetry_client.ts`), and `build_bug_report_context` timelines through `_scrub_value()` (`API_SECRET_RE`, `URL_SECRET_PARAM_RE`, `IBAN_RE`, `EMAIL_RE`, `PATH_USER_RE`). Use `[REDACTED]` / `[redacted]` consistently.
3. **Send Gate on Bug Emails:** Feedback submitted via `Send with Satz` must pass the 2-step Mail Send Gate + Undo flow (`POST /mail/send/prepare` -> confirm -> `POST /mail/send`); `Send via another app` uses `open_external_mailto` with strict `mailto:` URI scheme validation and safe length capping (`~1800` chars before clipboard fallback).
4. **Hosted Sync Rules:** `SatzTelemetryManager.flush_hosted_sync()` only posts scrubbed batches when `hosted_sync_enabled` is opted in over `https://` (or loopback tests), advancing `mark_exported_through` solely on HTTP 2xx.

## Verification
```powershell
..\sgs\.venv\Scripts\python.exe scripts/security_audit.py scan --mode all
$env:SATZ_MEMORY_KEYRING="1"; ..\sgs\.venv\Scripts\python.exe -m unittest sidecar.test_telemetry sidecar.test_dev_brain -v
```
