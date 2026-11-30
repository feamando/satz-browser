# Satz v0.21 Notes: Intelligent Profile-Scoped Mail Contacts Engine

Plan: [v1.md](../plans/v0.21-mail-contacts/v1.md) · Checklist: [tasks.md](../plans/v0.21-mail-contacts/tasks.md)

## Scope & Preserved Invariants
- Stored contacts exclusively inside the active unlocked profile's `mail.sqlite` (`contacts`, `contact_emails`, `contact_aliases`, `contacts_fts`), closing/clearing state on `/profile/lock` and rejecting locked writes with HTTP 403.
- Enforced strict human-first SatzBrain projection: only `status='active'` non-automated human contacts write/sync `Entities/People/*.md`; automated/noreply/bulk senders, single unreplied emails, unreplied `suggested` senders (`>= 2` emails), and `hidden` contacts never pollute Brain or resurface after hiding.
- Preserved `locked_fields_json` manual-wins protection so automated signature metadata or mail headers never overwrite user-edited fields.
- Preserved strict Read/Act boundary (`confirm_token` + 10s Undo Send): AI `search_contacts` is read-only and recipient disambiguation (`prepare_mail_draft_task` / `draft_reply`) returns ambiguity candidates rather than guessing or sending autonomously.
- Kept sibling `../sgs` completely read-only, used `src/design-system/tokens.css` variables exclusively (zero raw hex colors), zero em/en dashes (`\u2014`/`\u2013`) in UI copy, and synced `src/i18n/catalog.ts`.

## Milestone Log

### C1 · Contacts Schema, Automated-Sender Filter & Continuous Update Hooks
- **Files:** `sidecar/satz_contacts.py`, `sidecar/satz_mail.py`, `sidecar/satz_mail_pipeline.py`, `sidecar/test_m18.py`, `sidecar/test_satz_models.py`
- **Notes:** Created `ContactsManager` owning `contacts`, `contact_emails`, `contact_aliases`, `contacts_fts` (FTS5), and delete tombstone triggers in `mail.sqlite`. Implemented `is_automated_address()` classifier, RFC 5322 normalization, `mark_bounced_if_dsn()`, `record_sent_recipients()`, `upsert_contact_from_mail()` (`suggested` vs `active`, `locked_fields_json`, `preferred_account_id`), and idempotent `backfill_contacts_from_mail()`. Hooked `_execute_outbox_send()`, Sent-folder `_store_parsed_raw_email()`, and `satz_mail_pipeline.py` person routing (`status='active'` only -> SatzBrain).

### C2 · Maintain & Cleanup Engine + `.satzprofile` Portability
- **Files:** `sidecar/satz_contacts.py`, `sidecar/satz_profile_bundle.py`, `sidecar/test_profile_transfer.py`
- **Notes:** Implemented `find_duplicate_candidates()`, atomic `merge_contacts()` (transferring emails, aliases, counts, and Brain reconciliation), `analyze_cleanup()`, and `apply_cleanup()` covering automated noise, legacy Brain noise, duplicates, bounced addresses, stale suggestions, and inferred missing names. Extended `_collect_mail_snapshot()` and `_merge_mail_snapshot()` in `sidecar/satz_profile_bundle.py` with cross-device email deduplication, LWW conflict resolution, transitive `mail_sync_tombstones` propagation for `contacts`/`contact_emails`/`contact_aliases`, and `contacts_fts` rebuild.

### C3 · Expand Contacts (vCard, CSV & Opt-In Google Contacts)
- **Files:** `sidecar/satz_contacts.py`, `sidecar/satz_google_auth.py`
- **Notes:** Implemented stdlib-only vCard 3.0/4.0 (`import_vcard`, `export_vcard`) and Google/Outlook/generic CSV (`import_csv`, `export_csv`). Added opt-in `GOOGLE_CONTACTS_READONLY_SCOPE` to `sidecar/satz_google_auth.py` (excluded from `DEFAULT_GOOGLE_SCOPES` until explicitly consented) and paginated `import_google_contacts()` over the People API.

### C4 · Sidecar API, Compose Autocomplete, Contacts Panel & AI Resolution
- **Files:** `sidecar/satz_models.py`, `sidecar/satz_web_harness.py`, `sidecar/satz_mail.py`, `src/types.ts`, `src/api.ts`, `src/state.ts`, `src/mail.ts`, `src/main.ts`, `src/design-system/icons.ts`, `src/design-system/components.css`, `src/i18n/catalog.ts`
- **Notes:** Exposed all 11 `/mail/contacts*` GET/POST routes. Added read-only `search_contacts` tool to `MAIL_TOOLS_SPEC` and upgraded `draft_reply()` / `prepare_mail_draft_task()` to use `ContactsManager.resolve_recipient()` with clean candidate ambiguity reporting. Built recipient chips + 90ms debounced FTS5 typeahead popover (`ArrowUp`/`ArrowDown`/`Enter`/`Tab`/`,`/`Backspace`/`Escape`, bounce badges, and `preferred_account_id` auto-selection on fresh compose) across full-tab, modal, and inline chat compose. Built the tokenized `[Contacts]` management sub-view (`Active`/`Pinned`/`Suggested`/`Cleanup`, inline multi-email editor, merge, `.vcf`/`.csv` import/export, Sync from Mail, opt-in Google import, 1-click `[Email]`) plus `[Save contact]` / `[View contact]` pill in the reading pane.

### C5 · Verification Summary
- **Python Test Suite (`sidecar.test_contacts`, `sidecar.test_profile_transfer`, `sidecar.test_m18`, `sidecar.test_web_harness`, `sidecar.test_satz_models`, `sidecar.test_mail_news_search`, `sidecar.test_unsubscribe_actor`, `sidecar.test_evals_and_redteam`):** `64` tests ran and passed (`OK` in `123.530s`).
- **Rust Shell Tests (`cargo test --manifest-path src-tauri/Cargo.toml`):** `22` tests passed (`0` failed, `0` ignored).
- **Frontend i18n & Production Build (`node scripts/i18n_extract.mjs --check && npm run build`):** `1657` catalog keys, `2246` call sites, `0` errors; `tsc && vite build` transformed `35` modules in `1.15s`.
- **Security Audit (`scripts/security_audit.py scan`):** `0` findings across `550` scanned files.
