# Tasks: `v0.21-mail-contacts`

- **Plan:** [v1.md](v1.md)
- **Status:** Implemented (C1–C5 Verified)
- **Target Version:** `v0.5.5`

## Milestone C1 · Contacts Schema, Automated-Sender Filter & Continuous Update Hooks
- [x] Create `sidecar/satz_contacts.py` with `contacts`, `contact_emails`, `contact_aliases`, and `contacts_fts` (FTS5) schema + `ContactsManager`.
- [x] Implement `is_automated_address()` classifier (noreply, mailer-daemon, notifications, bulk/hash addresses) and RFC 5322 address/name normalization.
- [x] Implement `upsert_contact_from_mail()` with `active`/`suggested`/`hidden` states, `locked_fields_json` manual-wins protection, `preferred_account_id` learning, and DSN bounce detection (`bounced_at`).
- [x] Wire automatic update hooks into `MailManager._execute_outbox_send()`, IMAP `Sent` folder sync, and `satz_mail_pipeline.py` (projecting ONLY `status='active'` human contacts into `SatzBrain` `Entities/People`).
- [x] Implement idempotent background `backfill_contacts_from_mail()` scanning existing `messages`, `outbox`, and `SatzBrain` `Entities/People`.

## Milestone C2 · Maintain & Cleanup Engine + `.satzprofile` Portability
- [x] Implement `find_duplicate_candidates()` and atomic `merge_contacts(target_id, source_ids)` (transferring emails, aliases, counts, and reconciling Brain).
- [x] Implement `analyze_cleanup()` and `apply_cleanup()` covering automated noise (including legacy Brain noise), duplicate groups, bounced addresses, stale unreplied suggestions, and missing names.
- [x] Extend `sidecar/satz_profile_bundle.py` to export, import, and tombstone-merge `contacts`, `contact_emails`, and `contact_aliases`.

## Milestone C3 · Expand Contacts (vCard, CSV & Opt-In Google Contacts)
- [x] Implement stdlib-only vCard 3.0/4.0 importer and exporter (`import_vcard`, `export_vcard`).
- [x] Implement Google/Outlook/generic CSV importer and exporter (`import_csv`, `export_csv`).
- [x] Add opt-in `GOOGLE_CONTACTS_READONLY_SCOPE` in `sidecar/satz_google_auth.py` and `import_google_contacts()` via Google People API (explicit user trigger only).

## Milestone C4 · Sidecar API, Compose Autocomplete, Contacts Panel & AI Resolution
- [x] Expose `/mail/contacts`, `/mail/contacts/suggest`, `/mail/contacts/delete`, `/mail/contacts/merge`, `/mail/contacts/cleanup`, `/mail/contacts/cleanup/apply`, `/mail/contacts/backfill`, `/mail/contacts/import`, `/mail/contacts/export`, and `/mail/contacts/import/google` in `sidecar/satz_models.py`.
- [x] Add typed API wrappers in `src/api.ts`, types in `src/types.ts`, and state slices in `src/state.ts`.
- [x] Upgrade `To` / `Cc` / `Bcc` in `src/mail.ts` (`renderComposeEditorHtml` & `bindComposeEditorEvents`) with recipient chips, debounced FTS5 typeahead dropdown, keyboard navigation, bounce badges, and auto-selecting `preferred_account_id`.
- [x] Build the tokenized `[Contacts]` management sub-view in `src/mail.ts` (`Active` / `Pinned` / `Suggested` / `Cleanup` tabs, inline edit, merge, import/export, 1-click `[Email]` launch) + `[Save contact]` pill in the reading pane.
- [x] Add all new `mail.contacts_*` i18n keys to `src/i18n/catalog.ts` and tokenized styles to `src/design-system/components.css` (zero raw hex, zero em/en dashes).
- [x] Add `search_contacts` tool to `MAIL_TOOLS_SPEC` in `sidecar/satz_web_harness.py` and upgrade `draft_reply` / `prepare_mail_draft_task` to use `ContactsManager.resolve_recipient()` with clean ambiguity handling.

## Milestone C5 · Tests, Verification & Closeout
- [x] Add `sidecar/test_contacts.py` and extend `sidecar/test_profile_transfer.py` covering C1–C4 end-to-end.
- [x] Run `python -m unittest sidecar.test_contacts sidecar.test_profile_transfer sidecar.test_m18 sidecar.test_web_harness sidecar.test_satz_models sidecar.test_mail_news_search sidecar.test_unsubscribe_actor sidecar.test_evals_and_redteam`.
- [x] Run `python scripts/security_audit.py scan`, `node scripts/i18n_extract.mjs --check`, `npm run build`, and `cargo test --manifest-path src-tauri/Cargo.toml`.
- [x] Record milestone notes in `dev/versions/NOTES_v0.21.md` and run `python scripts/dev_brain.py reindex && python scripts/dev_brain.py monitor && python scripts/dev_brain.py eval`.
