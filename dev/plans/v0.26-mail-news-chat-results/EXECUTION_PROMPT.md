# Execution prompt: v0.26 Mail & News Chat Results (for Hydrogen)

Implement `dev/plans/v0.26-mail-news-chat-results/v2.md` milestone by milestone (M1 -> M7), updating `dev/plans/v0.26-mail-news-chat-results/tasks.md` as each step lands. Strictly enforce all Section 2 invariants:

- Mail bodies render only through the Inbox reader pipeline: `sanitize_email_html` (sidecar) plus the shared srcdoc builder (`src/mail.ts`), in `iframe.email-frame` with `sandbox="allow-same-origin"` exactly. No scripts, no second renderer.
- Remote images stay blocked unless the existing per-sender setting allows them. Add no path around it.
- No OG images, page screenshots or site iframes in mail or news chat. Favicon and domain text only.
- No new network egress to render results. A summary sends email text only to the model mail chat already uses.
- Every summary sentence is grounded in an email id that exists in the candidate set. Uncited sentences and topics are dropped by the validator. The validator is mandatory.
- Shared components are imported, never copied: the email accordion from `src/mail.ts`, the news card from `src/news.ts`.
- `tokens.css` variables only. Zero raw hex. Zero em or en dashes in UI copy. Every new string goes into `src/i18n/catalog.ts`, and `node scripts/i18n_extract.mjs --check` must pass.

Also follow Section 2b (no-shortcut rules): no owner-tuned logic; tests use at least 3 synthetic mailboxes or feed sets with unrelated topics; the live check on the owner's real mailbox and feeds is read-only and reported honestly, including misses; anything deferred or different per platform goes in `dev/versions/NOTES_v0.26.md` under "Not done / different from plan".

## Binding decisions
Section 6 (D1 to D6) of v2.md is binding. Do not reopen it. If a decision conflicts with the code, stop and report instead of working around it.

## Before M1
1. Check whether `dev/plans/v0.25-*` has landed in this repo. If it touches mail chat rendering, the chat message payload or the email reader, stop and report the overlap. Do not merge silently.
2. Read: `v2.md`, `tasks.md`, `sidecar/satz_models.py` (`stream_chat`, the triage gate around `is_triage_query`, roughly lines 6360 to 6375), `src/chat.ts` (`renderMessageBlock` at ~2636, `renderChatEmailCardsHtml` at ~3244, the page-preview grid), `src/mail.ts` (srcdoc builder ~386, reader ~1331), `src/news.ts` (`renderStoryCardsHtml` ~161), `sidecar/satz_mail.py` (`sanitize_email_html` ~196), `sidecar/satz_mail_pipeline.py` (classifier labels and bulk-sender detection).
3. Keep the triage gate as it is. A non-triage query must never return triage mail.

## Milestones
- **M1** Result shapes: `ChatResultShape` on the message payload (`mail_messages`, `mail_summary`, `news_stories`, `page_previews`), set in `stream_chat`. Mail and News never emit `page_previews`.
- **M2** Shared email accordion: `renderEmailAccordionHtml(items, { initiallyExpanded })` in `src/mail.ts`, used by the Inbox and chat. Keyboard and ARIA as specified in v2 section 3 M2.
- **M3** Search results as bodies: first 5 expanded, rest collapsed. Zero hits say so, with no fallback. Remove `renderChatEmailCardsHtml` once the new path passes.
- **M4** Mail summary: `sidecar/satz_tools/mail_summary.py` (candidate window, promotion and bulk-sender exclusion, action cues for automated notices, thread grouping, bounded topic step, mandatory grounding validator), plus the renderer described in v2 M4.
- **M5** News cards: extract `renderNewsStoryCardHtml(story)` from `renderStoryCardsHtml` and import it into `chat.ts`. Replace the News preview grid. Cap at 6, then "Show more in News".
- **M6** Browsing parity note in `dev/versions/NOTES_v0.26.md`. Keep the browsing preview functions working.
- **M7** Tests, evals and closeout (below).

Update `tasks.md` as each step lands. Mark a step done only when its test or check has run.

## Verification
- Per milestone, run the suites you touched:
  `cd sidecar && ../.venv/bin/python -m unittest discover -s . -p "test_<name>.py"`
- Full run at the end:
  `cd sidecar && ../.venv/bin/python -m unittest discover -s . -p "test_*.py"`
- Frontend: `npm run build` and `node scripts/i18n_extract.mjs --check`.
- Rust: `export PATH=/opt/homebrew/opt/rustup/bin:$PATH && cargo test --manifest-path src-tauri/Cargo.toml`.
- Security: `python3 scripts/security_audit.py scan`.
- Release gate: `.venv/bin/python dev/agents/hooks/release_gate.py`.
- Dev Brain: `python3 scripts/dev_brain.py reindex && python3 scripts/dev_brain.py monitor && python3 scripts/dev_brain.py eval`.
- Manual smoke on macOS (WKWebView) and Windows (WebView2). If you cannot run the app with a visible webview, record these as pending and do not mark them done.
- Live check: run the real sidecar read-only against the owner's mailbox and feeds. Report each summary as produced, the dropped items with reasons, and misses.

## Constraints
- Do not commit or push. Leave changes in the working tree for review.
- `../sgs` is read-only if you touch anything near it. Do not write to it.
- Do not add dependencies without noting them in NOTES.

## Stop and report (do not push through) if
- an invariant or binding decision conflicts with the code;
- the v0.25 overlap check finds a conflict;
- a gate fails and the fix is outside this plan's scope;
- you need the owner's accounts, credentials or mailbox access beyond the read-only live check.

## Final report
For each milestone: status (done, partial, blocked), the test and check output summaries (counts and any failures verbatim), the live-check results, the list of deviations (also in NOTES), and the path to `dev/versions/NOTES_v0.26.md`.
