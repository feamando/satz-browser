# v0.47 Mail time windows & importance ranking: tasks

- **Plan:** [v1.md](v1.md)
- **Status:** Complete (ships in 0.7.12; owner approved the release on 2026-12-28)

## Checklist
- [x] Root cause from the owner's eval record (counts and ages only; no personal data in the repo)
- [x] `satz_search.parse_time_window` + `detect_importance_intent`; `analyze_search_query` returns `time_window` and `importance_kind` and drops filler and time terms
- [x] `satz_tools/mail_importance.py`: promo features, importance score with reasons, coverage line
- [x] `satz_mail.search_messages` window in SQL; `rank_mail_window`; `_query_mail_window_for_chat`
- [x] `satz_models` mail turn: coverage note + importance list in context, no global triage fallback for windowed turns, top intent answered by the chat model
- [x] `mail_summary.build_mail_summary(time_window=...)`, promo-like rows hidden from summary candidates (lanes untouched), coverage in result shape and topic prompt
- [x] `sidecar/test_mail_time_window.py` (parser incl. DST, intents, promo features, 7 synthetic evals, end to end)
- [x] Regression suites + security scan + Dev Brain reindex/monitor
- [x] Notes in `dev/versions/NOTES_v0.47.md`; postmortem in `dev/agents/evals/error_log.jsonl`
- [x] Follow-up from the real-mailbox check: thread collapse (one item per thread with "N messages in this thread"), brand/role/bulk senders never "from a person", gated "waiting for your reply", listing digests as promo, transactional category ("booking or travel update" / "order or payment update") ranked below a person's question and above promos
- [x] Second check: RU/DE/ES/FR transactional terms as data; brand-token display names and role local parts never "from a person" (except replies in the user's own threads); relays stay people
- [x] Third check: sender diversity (max 2 per sender, "and N more from"), host relay threads by thread id or RE: subject + domain keep person status, deadline transactional above confirmations; remaining gaps recorded in NOTES_v0.47.md
- [x] Owner review and release (approved 2026-12-28; verified against a temporary copy of the owner's mailbox, see NOTES_v0.47.md)
