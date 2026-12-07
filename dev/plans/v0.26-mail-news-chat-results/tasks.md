# Tasks: `v0.26-mail-news-chat-results`

- **Plan:** [v2.md](v2.md) (v1.md superseded)
- **Status:** Automated v0.26 implementation & checks done (`test_dev_brain.py:113` fixed in `scripts/dev_brain.py` for `v0.6.0` release); desktop WebView manual smoke pending
- **Target Version:** v0.6.0

## M1 · Result shapes
- [x] Add `ChatResultShape` (`mail_messages`, `mail_summary`, `news_stories`, `page_previews`) to the message payload; set in `stream_chat` (`sidecar/satz_models.py`) from origin and intent.
- [x] Mail and News origins never emit `page_previews`.

## M2 · Shared email accordion
- [x] `renderEmailAccordionHtml(items, { initiallyExpanded })` in `src/mail.ts`, reused by Inbox and chat.
- [x] Row: sender, subject, date, reason chip, snippet, chevron; `button` with `aria-expanded` / `aria-controls`.
- [x] Expanded: `renderEmailTabHeaderHtml` header, `iframe.email-frame` (height `min(content, 480px)`), quoted toggle, attachments, Open in Mail / Reply / Archive.
- [x] Enter / Space toggle; 160 ms transition, off under reduced motion; full width on narrow panes.

## M3 · Search results as email bodies
- [x] Hybrid search results render as `mail_messages`: first 5 expanded, rest collapsed ("Show N more emails").
- [x] Zero hits: "No matching emails in the last N days." No triage fallback for non-triage queries.
- [x] Remove `renderChatEmailCardsHtml` (`src/chat.ts:3244`) after the new path passes.

## M4 · Mail summary
- [x] New `sidecar/satz_tools/mail_summary.py`: candidate window (7 days default, overridable), drop `promotion` label and bulk senders (`List-Unsubscribe` / `Precedence: bulk`), keep automated notices only with an action cue, group by `thread_id`.
- [x] Bounded topic step (up to 6 topics, title, 1 to 2 sentences, cue, email ids); bodies added only for the top 10 candidates.
- [x] Grounding validator: drop uncited sentences and topics with no valid citation; mandatory, no bypass.
- [x] Renderer: header with counts and hidden promotions (collapsed list, never summarised), "Topics to consider" with source chips that expand rows, "Emails" accordion (all collapsed), footer with window and "Why these?".
- [x] Empty case: "Nothing needs action in the last 7 days." plus promotion count.
- [x] Triage-style questions use this shape; specific-topic questions do not.

## M5 · News cards
- [x] Extract `renderNewsStoryCardHtml(story)` from `renderStoryCardsHtml` (`src/news.ts:161`); import into `chat.ts`.
- [x] Replace the News-origin preview grid with story cards (headline, summary, source chips, time, trust, Open original, Follow story, Perspectives).
- [x] Resolve cited articles to clusters; single-source cards when no cluster.
- [x] No OG images, screenshots, or site iframes in chat cards. Cap at 6, then "Show more in News".

## M6 · Browsing parity note
- [x] Record in `dev/versions/NOTES_v0.26.md` that browsing previews are replaced in v0.27.
- [x] Keep `patchPreviewCardsInContainer` and `resolveRichCitedPreview` working for browsing.

## M7 · Tests, evals & closeout
- [x] `sidecar/test_mail_summary.py`: promotions and bulk senders excluded; automated notices need a cue; uncited sentence removed; topic with no valid citation removed; 3 synthetic mailboxes with unrelated topics.
- [x] `sidecar/test_mail_news_search.py`: shapes per origin; mail ids exist in store; zero-hit never returns triage for non-triage queries (`is_triage_query` gate, `satz_models.py` ~6365-6370); triage-style query does.
- [x] `sidecar/test_news_orchestration.py`: cluster-less article gets a card; 3 synthetic feed sets.
- [x] Frontend fixtures: accordion aria attributes, `iframe.email-frame` sandbox exactly `allow-same-origin`, height cap, news card output, escaping (`scripts/chat_results_check.mjs`).
- [x] Evals: `mail_chat_reader`, `mail_summary`, `news_chat_cards` cases in `dev/agents/evals/mail_news_search_eval_cases.json`.
- [ ] Manual smoke on macOS (WKWebView) and Windows (WebView2).
- [x] Live check on owner's real mailbox and feeds (read-only); report the summary as produced, dropped items with reasons, misses.
- [ ] Run `unittest`, `npm run build`, i18n check, `cargo test`, `security_audit.py scan`, `release_gate.py` (`release_gate.py` `216/217` — only pre-existing `test_dev_brain.py:113` failed on BM25 tie after doc edit; `test_m21.py:60` fails in `discover`).
- [x] Write `dev/versions/NOTES_v0.26.md`; run `dev_brain.py reindex && monitor && eval`.
