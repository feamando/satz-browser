# Tasks: `v0.24-find-in-page-dynamic-topics`

- **Plan:** [v1.md](v1.md)
- **Status:** Implemented (see dev/versions/NOTES_v0.24.md)
- **Target Version:** `v0.5.8`

## Milestone F1 · Find-in-Page Bar
- [x] Route `Cmd/Ctrl+F`, `Cmd/Ctrl+G`, `F3` / `Shift+F3` from inside pages: macOS app-menu accelerators plus the WebView2 `AcceleratorKeyPressed` map; handle `Mod+F` in `src/keys.ts` when the shell UI has focus.
- [x] Build the find bar (`src/find_bar.ts`) docked in the site-tab toolbar row (webview bounds shift instead of overlap): input, `n of m`, previous / next, match case, close, `Enter` / `Shift+Enter` / `Esc`, last query per tab.
- [x] Add the `find_in_page` tab action on `execute_tab_action`: text-node walk, CSS Custom Highlight API with `<mark>` fallback, active-match scroll, `{ total, index }`, same-origin iframes, clear on navigation / tab switch / close, 2,000-match cap.

## Milestone F2 · Dynamic, Personal Topic Suggestions
- [x] Implement `collect_topic_interest_signals()` (searches via `store.interests/adjacent`, recurring chat and News prompts from `satz_behavior_events`, Brain entities, trending clusters near tracked topics, related-to-tracked entities). On-device and PII-scrubbed.
- [x] Rework `_build_topic_suggestions()` ranking with truthful reasons, dedupe against tracked and suppressed topics, and limit `_TOPIC_CATALOG` to neutral cold-start only.
- [x] Bug A: route status questions to `news_settings_get_summary`, and inject a compact current-state block (tracked topics, feeds, overrides, followed stories) into both News Settings harness addenda.
- [x] Bug B: verify the `used_source_ids` count on `news_settings` turns and stop tool payloads counting as page sources or showing "Read N sources".

## Milestone F3 · Tests & Closeout
- [x] Add `sidecar/test_topic_suggestions.py` and extend `test_news_orchestration` (signals, reasons, no tracked or person suggestions, cold-start, status routing, state block, 0 page sources).
- [~] Find bar tests (WebView2 key map unit test, engine fixture test) done; manual smoke on macOS and Windows pending (owner).
- [x] Run `unittest`, `cargo test`, i18n check, `npm run build`, security audit, and the release gate; write `dev/versions/NOTES_v0.24.md`; run `dev_brain.py reindex && monitor && eval`.
