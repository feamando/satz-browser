# Satz v0.24 Notes: Find in Page & Dynamic News Topic Suggestions

Plan: `dev/plans/v0.24-find-in-page-dynamic-topics/v1.md` · Release: `v0.5.8` · Platform verified: macOS (engine + build), Windows by CI only

## Milestone Log

### F1 · Find-in-Page Bar
- **Status:** Complete (live UI smoke pending, see below)
- **Files:** `src-tauri/src/find_in_page.js` (engine), `src-tauri/src/webview_manager.rs` (`build_find_in_page_js`, `find_in_tab_impl`, `webview2_shortcut_for`), `src-tauri/src/lib.rs` (`find_in_tab` command, macOS menu items), `src/find_bar.ts`, `src/keys.ts`, `src/main.ts`, `src/api.ts`, `src/design-system/components.css`, `src/i18n/catalog.ts`, `scripts/find_engine_check.mjs`
- **Shortcuts:** Cmd/Ctrl+F opens the bar on site tabs; Cmd/Ctrl+G and F3 → next; Shift+Cmd/Ctrl+G and Shift+F3 → previous; Enter / Shift+Enter in the bar → next / previous; Esc closes and clears. Work with focus inside the page: macOS app-menu accelerators, WebView2 `AcceleratorKeyPressed` map (now a pure, unit-tested `webview2_shortcut_for`).
- **UI:** slim strip docked above the site webview slot (input, `n of m`, Aa match case, previous / next, close). The slot shrinks, so the native page shifts down one row and nothing renders under it. Last query remembered per tab.
- **Engine:** fixed, namespaced script; op / query / case passed as JSON literals (`serde_json::to_string`), query capped at 256 chars, unknown ops collapse to `search`. Visible text nodes only (skips script, style, noscript, textarea, hidden), diacritic- and case-insensitive by default, matches across inline element boundaries, same-origin iframes searched (cross-origin skipped and counted in the counter tooltip), 2,000-match cap shown as `2000+`, starts at the first match in the viewport, active match scrolled to center. CSS Custom Highlight API, with `<mark data-satz-find>` fallback that `clear` removes completely (DOM restored byte-for-byte in tests).
- **Lifecycle:** clears on close and tab switch; after navigation the bar stays open and re-runs the query on the new document.

### F2 · Dynamic, Personal Topic Suggestions
- **Status:** Complete
- **Files:** `sidecar/satz_tools/topic_signals.py` (new `TopicSignalCollector`), `sidecar/satz_tools/news_settings.py`, `sidecar/satz_news.py`, `sidecar/satz_tools/fallback.py`, `sidecar/satz_web_harness.py`, `sidecar/satz_models.py`
- **Signals (all on-device):** your own questions (`chat_prompt`, `news_perspectives`, `news_briefing`), Brain topic/project/org/story/product entities, stories trending in your feeds (72h spike vs your own baseline, binomial p ≤ 0.01), stories related to a tracked topic (over-represented in its clusters, binomial p ≤ 0.01), pages read on 2+ days (strong names only). Each suggestion has a truthful reason ("You asked about this 2 times", "From your Brain (project)", "Related to K-pop", "Trending in your feeds (3 stories)", "From pages you read on N days").
- **Gates:** generic/UI vocabulary, site-UI titles (inbox counters, Re:/Fwd:), people (profile name, mail contacts, Brain persons/accounts, PII scrubber), newsworthiness (the phrase must appear in your feeds for weak sources), dedupe against tracked/suppressed topics and against stronger picks (fragments like "Jazz Festival" after "Seoul Jazz Festival").
- **Catalog:** reordered neutrally and used only for (a) hint matches, labelled "Matches your request", and (b) genuine cold start (< 3 personal suggestions), labelled "Starter suggestion (Satz learns from your reading)". "Popular news beat" is gone.
- **Empty results explain themselves:** `already_tracked_matches` + note ("you already track Gaming & RPGs") or "nothing matches, offer to track the phrase".
- **Cluster hygiene:** `recluster_and_rank` now deletes superseded clusters (no articles left) unless hidden by the user or seeding a followed story; readers ignore article-less clusters. `brain_slug` is not treated as a reference (auto Brain sync sets it on ~1/3 of clusters; the Brain page outlives the row).
- **Tagging fixes found while verifying:** search-history and Brain interest signals now use the full phrase only and must appear in your feeds. The v0.24-draft token split ("good chop funnel" → "good") had tagged unrelated stories. Semantic tagging uses a per-topic z ≥ 3 bar with a 0.50 floor and a 0.04 margin (v0.22's top-5% bar tagged Spanish election stories as "AI & Foundation Models").
- **Bug A:** status questions ("what topics am I tracking", "show my sources", "my current topics?") route to `news_settings_get_summary`; both News Settings addenda carry a compact `CURRENT NEWS SETTINGS` block (topics up to 15, suppressed, feeds, overrides, followed stories).
- **Bug B (root cause differs from the plan's guess):** tool payloads were not counted as sources. A settings prompt mentioning "this page / this tab" attached **every** open tab (5 tabs → "sources: 5"). Now it attaches only the active tab; only an explicit "my open tabs" attaches all. Fallback for "add the source from this page" suggests sources for that page's domain.

### F3 · Tests & Verification
- `sidecar/test_topic_suggestions.py` (18 tests, new): three synthetic profiles unrelated to the owner (cooking + cycling, law + EU policy, music + Korean culture) seeded through the real write paths; asserts every source family with its exact reason, no tracked/suppressed/person suggestions, no owner niche beats, no catalog when personal signals exist, hint word boundaries, cold start, empty-result notes, binomial behaviour, orphan cleanup, polluted history, Brain doc titles, status routing, state block in both addenda, active-tab-only sources, 0 sources on settings turns. Only stub: `_FakeBrain` for the encrypted Brain store's `list_entities()`.
- `sidecar/test_news_orchestration.py`: 3 tests updated where v0.24 deliberately changed behaviour (headline suggestions → subject phrases; semantic bar 0.42 → 0.50 with a labelled stub-vector plumbing test over 11 articles; rotation fixture now has real articles).
- `scripts/find_engine_check.mjs`: real engine in headless Chromium and WebKit, both with Highlights and with the `<mark>` fallback: 4/4 PASS. A negative control (wrong expected total) fails on all 4, so the check is live.
- Rust: `test_webview2_find_shortcuts_map`, `test_find_script_passes_query_as_json_literal`; `cargo test` 27 passed.

## Live verification on real data (owner profile, read-only copy)
Run with the real sidecar runtime on a temp profile holding a copy of `profiles/feamando/planck_store.sqlite`, then backfill + recluster.
- Orphan clusters 59 → 0. "AI & Foundation Models" tags 50 → 20, and the 20 are AI stories (OpenAI vs Apple, EU AI race, Nvidia KI-Boom, AI-enabled cyberattack). The Spanish-election mis-tags are gone.
- Still imperfect: "Science & Space" tags 7 clusters and 2 are wrong ("How permanent crisis fuels…", "Nvidia-Chef Huang…"). They come from that topic's generic catalog keywords ("research", "study"). Not tuned, by rule.
- Suggestions with no hint: **CK3** ("You asked about this 2 times") plus 5 labelled starter beats. The owner profile has only 4 recorded questions, the Brain couldn't be unlocked on the copy, and with 6 days of feed history nothing reaches the trending/related significance bar (Jensen Huang, shown in an earlier draft, no longer passes p ≤ 0.01). It's honest, but thin.
- Hints "gaming" / "strategy games": no suggestions, with an "already tracked: Gaming & RPGs / Strategy & 4X Games" note. "cooking": no suggestions, with an offer to track it.
- State block correctly lists the 10 tracked topics and 5 feeds.

## Not done / different from plan
- **Live find-bar smoke in the running app not done by me** on macOS or Windows: relaunching the app locks the profile and needs the owner's Touch ID. The engine is verified in WebKit and Chromium; shortcuts, docking and focus need the owner's manual check (Cmd/Ctrl+F inside a page and from the shell, Cmd+G/F3, Esc, tab switch).
- **Windows code paths compiled only by CI** (`#[cfg(windows)]` handler); its key map is unit-tested on macOS via the pure function.
- **Windows: Ctrl+F is consumed in every Satz webview**, including the shell (chat/mail), where it now does nothing (before it was left to WebView2). macOS: Cmd+F is an app-menu accelerator, so the same holds there.
- **`find_in_tab` is its own command**, not an action on `execute_tab_action` as the plan said: that path sleeps 1.3s and re-captures the DOM after every action, too slow for typing. Same eval primitive.
- **Engine test uses Playwright** (local-only, prints SKIP without `SATZ_PLAYWRIGHT_CORE`), not `npm run build`; CI does not run it.
- **Injected highlight colours** in third-party pages use CSS system colours (`Mark`/`MarkText`) and the named colour `orange`, not design tokens (tokens don't exist inside pages).
- **Find limitations:** no regex or whole-word mode; matches can join text across block boundaries; cross-origin iframes are not searched.
- **Topic suggestion limitations:** trending needs a feed of a few dozen clusters to reach significance (tiny feeds never show "trending"); `store.interests()/adjacent()` from the plan are used only through the gated search-history signal, because `queries` is polluted by tab titles; sidecar card strings (reasons, notes, subtitles) are English-only, as in v0.22.
- **Plan's "suppress Read N sources on settings turns"**: kept truthful instead. 0 sources unless the user references the page, then 1.
- **Independent review agent failed** (AI router budget exhausted); review was done in-session instead.
