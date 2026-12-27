# Satz v0.46 notes (eval & error hardening, ships in 0.7.11)

## Runtime defects (E1, E2, E3, E11)

- **E1 Real app version** (`sidecar/satz_version.py`, `src-tauri/src/lib.rs`, `scripts/release_version.py`, `dev/agents/hooks/pre_commit_dev_sync.py`):
  - **Root cause:** the sidecar hardcoded `SATZ_SIDECAR_VERSION = "0.5.0"` and telemetry defaulted to it, so `/health`, `/doctor`, the ready line, every telemetry event and the Settings chat updates tool (`app_version` from `instance.json`) said 0.5.0.
  - **Fix:** the shell stores `app.package_info().version` in `setup` and sets `SATZ_APP_VERSION` on the sidecar process (next to the existing `PYTHON*` env; secrets stay on stdin). `resolve_app_version()` reads the env, then the repo `package.json` (dev checkout, name `satz-browser` only), then `SATZ_FALLBACK_VERSION`. `SATZ_SIDECAR_VERSION` and `SatzTelemetryManager` use it; `get_app_preferences` reports the live version over a stale `instance.json`.
  - **Guard:** `release_version.py bump` rewrites `SATZ_FALLBACK_VERSION`; `check_version_parity` (used by `status`, `bump`, the release gate and git sync) and `ci-preflight` fail when it differs from `package.json`. Set to `0.7.10` now; the 0.7.11 bump moves it.
  - **Not changed:** frontend fallback literals used only when `getVersion()` throws (`src/updater.ts`, `src/state.ts`, `src/telemetry_client.ts`, `src/knowledge.ts`, `src/chat.ts`).
- **E2 Empty answers never `ok`** (`sidecar/satz_chat_guard.py`, `SatzSidecarRuntime.stream_chat`, `sidecar/satz_eval_store.py`, `src/api.ts`, `src/main.ts`):
  - **Root cause (inferred from telemetry and code):** a part of the turn ran for more than 30 s without sending any SSE event. The frontend watchdog gave up ("turn_done stalled") and cancelled the stream. The next server write raised `BrokenPipeError`, and closing the `stream_chat` generator (`GeneratorExit`, not an `Exception`) reached the eval capture with no error, so it recorded `status: ok` with an empty `model_response`.
  - **Fix:** `stream_chat` drives `_stream_chat_impl` on a worker thread (`iter_with_stall_guard`). It sends a heartbeat every 5 s while the turn is busy, and ends the turn cleanly when the impl yields nothing for `SATZ_CHAT_STALL_S` (25 s, under the 30 s watchdog). The done event is held back until the answer is known. An empty or whitespace answer with no cards, tasks or tab actions is retried once on the next effort tier (the same tier at `high`). A second empty answer, or a stall, sends a done event with `error_code` `empty_answer` or `stalled`. The frontend shows `err.empty_answer` / `err.model_stalled` through the existing `[err]` bubble with Retry.
  - **Records:** eval `status: empty` (new, no longer collapsed to `ok`) with `error_code` `empty_answer` / `stalled`; a client disconnect records `client_disconnected` and is never `ok`; telemetry `chat/turn_outcome` carries the code.
- **E3 For you feed crash** (`sidecar/satz_feed.py`):
  - **Root cause:** `_score_and_rank_for_you` called planck3 `store.trust(dom)` (which runs `store.personal`, a query on the shared `check_same_thread=False` connection) outside `runtime.store_lock`, while mail sync, the drive index or chat used the same connection under the lock. Concurrent statements on one sqlite3 connection raise `InterfaceError: bad parameter or other API misuse` (reproduced, plus `another row available` / `IndexError` variants). `planck_vendor` is unchanged.
  - **Fix:** trust records for the candidate domains are read once under `store_lock`, and only `str` domains are bound. A failed rebuild serves the last good digest (`degraded: true`, `error_code: feed_build_failed`), with one log line and `feed/digest_build` telemetry. Lock and guest invalidation drop the fallback; feedback invalidation keeps it.
- **E11 Quiet client disconnects** (`sidecar/satz_models.py`): the `/chat` handler catches `BrokenPipeError` / `ConnectionResetError`, logs one line and closes the generator so the turn is not `ok`. The error-reply write is guarded too. `ExclusiveThreadingHTTPServer.handle_error` logs one line for disconnects on any endpoint instead of the socketserver traceback.
- **Tests:** `sidecar/test_satz_version.py` (12), `sidecar/test_chat_turn_guard.py` (11, stub providers), `sidecar/test_feed_store_concurrency.py` (5; the lock-ownership and race tests fail on the pre-fix `satz_feed.py`), `cargo test` `test_sidecar_app_version_prefers_package_info_then_crate_version`; `sidecar/test_m16.py` now expects the `package.json` version.

## Background jobs (E6 to E10)

- **E6 Drive items on permanent errors** (`sidecar/satz_drives.py`): HTTP 401, 403, 404 and 410 from the core index pass now mark the item unavailable instead of retrying it every pass. Re-check after 1 h, 6 h, 24 h, then weekly. The state lives in three additive `drive_items` columns (`unavailable_code`, `unavailable_strikes`, `recheck_after`), so it survives restarts. Telemetry `drives/core_index_item_unavailable` and `core_index_item_available` fire once per state change and carry codes and counts only. Timeouts, 429 and 5xx keep the old per-pass retry.
- **E7 Bookmark indexer hosts** (`sidecar/satz_bookmark_hosts.py`, `run_bookmark_index_pass`): the first two failures keep the 60 s and 120 s retry. From the third failure the host is skipped for 6 h, doubling up to 7 days, and the state persists in `satz_bookmarks`. Calendar and mail web apps (`LOGIN_REQUIRED_HOSTS`, kept as data) are never fetched without a session. They only use a DOM capture from a real tab, and are otherwise marked `login_required`. An error plus `bookmarks/indexer_host_backoff` is recorded once when a host enters backoff, and `indexer_host_recovered` once when it comes back. Single failures only write a log line.
- **E8 Translation batches** (`sidecar/satz_translate.py`): on a timeout or disconnect a batch gets 2 attempts with backoff. If both fail it is split in half once, and a half that succeeds is kept. Keys from a failed half are not re-sent in the same pass. 429/cooldown handling is unchanged. One `translation/batch_outcomes` event per call counts `ok`, `retried_ok`, `split_ok`, `partial`, `failed` and `transient_errors`.
- **E9 Mail sync** (`sidecar/satz_mail.py`):
  - **Timed-out connections:** "cannot read from timed out object" came from `_imap_authenticate` retrying XOAUTH2 on the same connection after a socket timeout. It now retries only on a server rejection. After a timeout or EOF the sync drops the socket (`shutdown`, no LOGOUT) and the next attempt opens a new connection. POP3 closes its socket when QUIT fails.
  - **Foreign key failure:** a sync that is already running keeps writing after `remove_account` deletes the account (or after a profile switch rebinds `mail.sqlite`). Before each child write the parent account row is now checked under `db_lock`, and the sync stops cleanly (`account_gone`) instead. An FK failure in the message store now names its table.
- **E10 Mail pipeline budget** (`sidecar/satz_mail_pipeline.py`):
  - **Text cap:** classify (including local Gemma), extract and Brain linking get at most 16,000 chars. `parts` and FTS still store the full text.
  - **Optional steps:** once the 5 s budget is spent, the inline classifier-training check and the per-message embeddings backfill are skipped. The idle worker's backfill picks up the embeddings.
  - **Which step overran:** each step is timed, and an overrun error names the slowest step and the skipped steps. `pipeline.budget_overrun_steps` counts overruns per step.
- **Tests:** `sidecar/test_bg_job_hardening.py` has 14 tests on synthetic data: fake drive HTTP errors, a fake IMAP server, stubbed models and a temp profile.

## Main session review (2026-12-27)
- **E2 stall limit by effort:** the runtime pass ended a turn after 25 s with no chat events. The new guard sends SSE heartbeats, so the frontend's 30 s watchdog no longer cuts long turns, and this server limit is the only cut-off. A fixed 25 s would end legitimate high-effort turns, where the model thinks before its first token.
  - **Limits now:** `chat_stall_seconds(effort)` gives 25 s for minimal/low, 45 s for medium or unknown (auto routing), and 90 s for high/max. `SATZ_CHAT_STALL_S` still overrides.
  - **Test:** `sidecar.test_chat_turn_guard.TestStalledTurn.test_stall_limit_depends_on_effort_and_env`.

## Mail send and store (E14, E15)

- **E14 SMTP send without duplicates** (`sidecar/satz_mail.py`, `_execute_outbox_send`, `_smtp_deliver`):
  - **Auth retry:** the XOAUTH2 retry no longer runs on a connection that timed out or dropped.
  - **Before DATA:** a timeout or disconnect closes the connection and reconnects once.
  - **After the body was handed over:** nothing is resent automatically. The outbox goes to `failed` with "may have been sent, check your Sent folder", and the existing status poll (`onFailed`) shows it. `failed` is never picked up by the send timer.
  - **Error classes:** `smtplib.SMTPException` subclasses `OSError`, so server replies (auth rejected, recipients refused, data rejected) are classified separately from transport errors.
- **E15 Upserts instead of `INSERT OR REPLACE`:**
  - **`messages`:** re-storing a message used to delete the row, and the cascade removed its labels (including user corrections), extracts, actions, parts, attachments, translations and embeddings. It is now `INSERT ... ON CONFLICT(id) DO UPDATE`.
  - **`accounts`:** `add_account` with an existing id (OAuth re-link) cascade-deleted all of the account's folders and messages. It is now an upsert too.
  - **Other tables:** no other `INSERT OR REPLACE` targets a cascade parent. That includes `contacts` and `hist_urls` in `satz_contacts.py` and `satz_history.py`; the remaining `INSERT OR REPLACE` uses are on child or leaf tables. Several tests still seed `accounts` and `messages` with `INSERT OR REPLACE`, which is harmless there.
- **Tests:** 4 more tests in `sidecar/test_bg_job_hardening.py` (fake SMTP server; re-store and re-link keep child rows), 18 in total.
- **Release verification findings (2026-12-27):**
  - **Full run:** 601 sidecar tests (1 failure), `cargo test` 94, build, tsc, i18n, design lint, registry, onboarding/plan/settings-chat gates, 6 JS checks, 14 probe modes (no hangs) and the security scan.
  - **The one failure:** `test_harness_learning` used a `MagicMock` SMTP client whose `mail()/rcpt()/data()` return mocks, while E14 now checks real `(code, message)` replies. The fake now returns 250 replies, like `smtplib`; production code unchanged.
  - **Corner case 2 (Settings > History right after unlock) had no test:** added step 7 to `--check-history-suggest`: unlocked fresh page, open Settings, the History section must load its controls and never show the locked state.
  - **Two Settings render crashes the new step exposed:** a non-array site-permission reply (`.map is not a function`) and a missing telemetry `dev_dir` (`escapeHtml(undefined)`) each broke the whole Settings view. Both are guarded in `src/knowledge.ts`. The real host sends both fields, so this was mock-only, but one malformed reply must not blank every section.
  - **Probe page errors now include the first stack frames.**
