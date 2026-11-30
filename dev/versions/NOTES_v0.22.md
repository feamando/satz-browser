# Satz v0.22 Notes: News Settings Orchestration, Dynamic Sources & News Search/Indexing Audit

Plan: `dev/plans/v0.22-news-orchestration-dynamic-sources/v1.md` · Checklist: `dev/plans/v0.22-news-orchestration-dynamic-sources/tasks.md` · Target: `v0.5.6`

## Scope & Preserved Invariants
- Planck 3.0 trust rules unchanged: trust-blind reader, independent source-family deduplication, and the hard `30%` personal cap (`effective = 0.7 * system + 0.3 * personal`). `set_domain_trust` math is untouched; it now only shares the immediate recluster with other Settings changes.
- `news_settings_*` tools stay isolated to `origin == "news_settings"` (registry domain + dispatch-time guard in `WebSearchSessionHarness._dispatch_tool_call`). Destructive topic/feed removals keep `confirm_gate_card`, and the new followed-story unpin uses a new single-use `delete_followed_story` confirm action.
- Every dynamically discovered URL passes `_is_safe_http_url` plus fail-closed public DNS (`_host_resolves_public`) and safe-redirect re-validation. Per-probe cap `4.0s`, batch cap `5.5s`, HTML read cap `300 KB`, real XML validation via `parse_feed_xml`, and `brain.scrub_pii_for_external_query()` on every external discovery search.
- Sibling `../sgs` untouched. UI uses `tokens.css` variables only (zero raw hex), zero em/en dashes in UI copy, and `src/i18n/catalog.ts` stays synced (`node scripts/i18n_extract.mjs --check`: 1667 keys, 0 errors).

## Milestone Log

### N1 · News Settings Isolation, Error Clarity, Multi-Topic Batching & Clean Suggestions
- **Files:** `src/main.ts`, `sidecar/satz_models.py`, `sidecar/satz_tools/news_settings.py`, `sidecar/satz_tools/fallback.py`, `sidecar/satz_news.py`
- **Notes:**
  - Settings and News Settings turns drop unrelated open tabs, in both `handleSendChatMessage` (`initialSources = []`, empty `openTabsMeta`) and `stream_chat` (`sources = []`, `open_tabs = None`). The exception is a prompt that explicitly refers to a tab (`settings_turn_references_open_tab`, `\b(this\s+(?:tab|page|site|article)|open\s+tabs?)\b`).
  - `settings_cloud_fallback` now reports `describe_cloud_error()` (for example `HTTP 503 overloaded`, `HTTP 429 rate limit`, `request timed out`, scrubbed) instead of `(RuntimeError)`.
  - `_resolve_ready_cloud_model` prefers the live `cloud_models_<pid>` listing over the stale `cloud_models_cache_<pid>` snapshot. Alphabetical `ORDER BY key` used to pick the cache first, and only then would it fall back to a hardcoded slug.
  - `news_settings_manage_topic` accepts batch `topics: [{name, keywords[]}]`; legacy `name` / `names` / `keywords` still work.
    - Typos are cleaned conservatively (`hitstory` and `hiustory` become `history`; proper nouns stay untouched).
    - Each batch schedules one coalesced, non-blocking `recluster_and_rank()` via `trigger_news_refresh`, plus a news-sync wake.
    - It returns a `news_settings_status_card`.
    - The engine's `manage_topic` honours `recluster=False`, so a 6-topic batch reclusters once instead of six synchronous times.
  - `_TOPIC_CATALOG` grew from 8 to 15 beats (Gaming & RPGs, Strategy & 4X, Startups & Scaleups, Cyberpunk & Sci-Fi Culture, Japan Culture & History, World History, Cinema & Sci-Fi Film, Science & Space, and others), and no item carries a `"general"` tag any more.
    - Matching uses word boundaries via `satz_search.analyze_search_query` plus `_word_boundary_match`, so `"in"` no longer matches Spain or Philippine.
    - The head term is weighted 2x, and ties go to the more specific beat, so "History in general" maps to World History.
    - Cluster headlines are trimmed to <= 78 chars at punctuation or word boundaries, deduplicated at Jaccard >= 0.55, and stopwords are filtered from their keywords.
  - New deterministic fallback, `maybe_fallback_news_settings_multi_intent` / `parse_multi_topic_request`:
    - It normalizes abbreviations first (`e.g.`, `esp.`, parentheses), splits clauses, strips filler ("please add ... into topics I follow"), maps each clause to a beat, and keeps clause examples as per-topic keywords.
    - It then runs topics, dynamic source suggestions, trust, story follow, and perspectives in one turn.
    - Suggestion asks ("Suggest topics to follow") still route to `news_settings_suggest_topics`.

### N2 · Dynamic Source Discovery & Live RSS/Atom Autodiscovery
- **Files:** `sidecar/satz_news.py`, `sidecar/satz_tools/news_settings.py`
- **Notes:**
  - **SSRF hardening:** `_is_safe_http_url` previously blocked only `localhost`, `127.0.0.1` and `.local`. It now also rejects:
    - literal private, loopback, link-local (`169.254.169.254` metadata), CGNAT, reserved, multicast and unspecified IPs;
    - odd numeric host forms (`2130706433`) and embedded credentials;
    - `.internal`, `.lan`, `.localhost` and `.home.arpa` hosts, plus cloud metadata hostnames.
    - Discovery fetches add fail-closed DNS checks (DNS-rebinding safe) and `_SafeRedirectHandler`, which re-validates every redirect hop.
  - `discover_rss_feeds_for_url()` tries, in order: the direct feed, then `<link rel="alternate">` extraction (relative URLs resolved), then `/feed`, `/rss`, `/rss.xml`. Each candidate is validated with `parse_feed_xml` (>= 1 item), its language detected, and it is scored against the Trust Registry. Everything runs inside one 4s budget.
  - Live smoke results on this Mac: `historyextra.com` found its RSS and Atom feeds in 1.19s; the `livescience.com` homepage resolved in 0.68s; a direct RPS feed resolved in 0.27s. The metadata IP and an `.invalid` host were rejected immediately.
  - `discover_sources_for_topics()` has two layers:
    - **Layer 1:** a beat seed directory of 27 outlets, each RSS URL verified live on 2026-11-30, plus already-configured topic-tagged feeds.
    - **Layer 2:** runs for topics with < 3 matches. It does a scrubbed web search (`"<topic> news rss blog"`), filters social, spam and low-trust results (`system < 4.5`), and runs parallel autodiscovery (4 workers, hard 5.5s budget, non-blocking executor shutdown).
    - Results are ranked per topic (beat specificity, then trust) and filled round-robin, so each requested beat gets its own specialists instead of multi-topic generalists crowding the list.
  - `satz_news_feeds` gains `topic_tags_json` and `source_origin` (`starter | dynamic | manual`) through an idempotent migration. `add_or_toggle_feed()` autodiscovers homepage URLs and bare domains, merges topic tags, and rejects pages with no feed ("No RSS/Atom feed found at ..."). Explicit feed-like URLs keep their offline behaviour.
  - `news_settings_suggest_sources` supports `topics[]` and `discover_live`. `news_settings_manage_source_feed` supports batch `feeds[]` with a background fetch wake, and single-domain adds try autodiscovery before asking for a URL.

### N3 · Followed Stories, Perspective Comparison & Multi-Intent Prompt Orchestration
- **Files:** `sidecar/satz_tools/news_settings.py`, `sidecar/satz_tools/settings_staging.py`, `sidecar/satz_web_harness.py`, `sidecar/satz_models.py`
- **Notes:**
  - New `news_settings_manage_followed_story` with actions `follow`, `list`, `refresh` and `unpin`. `follow` uses `pin_followed_story`, which already runs `sync_followed_stories(force_story_id=..., synthesize_new=True)` right away. `unpin` goes through the `delete_followed_story` confirm gate.
  - New `news_settings_compare_perspectives`, built on `_collect_topic_perspective_articles`. Its `news_perspectives_preview_card` lists outlets and blind spots, with `open_lane: "perspectives"`.
  - Both News Settings harness addenda (cloud `build_cloud_web_system_addendum` and local ReAct `build_local_tool_system_addendum`) now carry multi-intent planning across the four levers: topics with per-topic keywords, dynamic sources, trust within the 30% cap, and followed stories / perspectives.
  - Multi-clause News Settings prompts (`news_settings_is_multi_intent`: >= 20 words or >= 3 clauses) route at `"low"` effort instead of `"minimal"`, in `resolve_effort_level` and in the pinned settings route inside `stream_chat`. Core `settings` stays `"minimal"`.

### N4 · Satz News Search, Indexing & Major Functionality Audit
- **Files:** `sidecar/satz_news.py`
- **Notes:**
  - `refresh_news_feeds()` order is now ingest, then translate, then `backfill_news_search_indexes(batch_limit=120)` (FTS rows + Planck13 embeddings), then `recluster_and_rank()`, which includes `sync_followed_stories`. The trailing post-cluster backfill is removed.
  - `recluster_and_rank()`:
    - The window grows from `LIMIT 250` to `LIMIT 500`.
    - Raw substring matching is replaced by word-boundary matching (`_signal_lexical_hit`), so `"ai"` no longer matches `"said"`.
    - Semantic matching (`_topic_signal_vectors`, topic vectors cached per hash) compares each topic's `"<name>: <keywords>"` vector with the leading articles' `satz_news_embeddings`, at cosine `>= 0.42`.
    - Semantic matching runs only with a real `PlanckEncoder`, never the hash fallback.
  - `sync_followed_stories()` takes its candidates from `hybrid_search_articles(story_query, start_ts=cutoff, limit=20)` (FTS5 + acronyms + Planck13, RRF-gated) plus the seed cluster's members, instead of the `LIMIT 400` token-overlap scan. A candidate needs `relevance_score >= 0.30` or same-cluster membership. Downstream update insertion is unchanged.
  - `_build_scrubbed_topic_queries()`: the default rises from 4 to 6 queries. Tracked topics with zero matched clusters go first; the rest rotate through `satz_meta["news_topic_query_cursor"]`.
  - Freshness: topic add and suppress (non-blocking refresh), topic delete (now reclusters), and `set_domain_trust` all recluster right away.
- **Live-verification fix (release 0.5.6):** a real-network run on macOS (8 beat feeds plus the starter feeds, 135+ articles) showed that Planck13 cosines are dominated by source style: every techcrunch.com story scored 0.60 to 0.80 against both "Startups" and "Gaming", and per-topic medians ranged from 0.13 to 0.35. With the plan's fixed `0.42` cutoff, For You tagged German pension and Spanish politics stories as "Startups & Scaleups". Semantic-only matches now need three things: the topic's own top-5% cosine in the current window (with `0.42` as the floor), the topic being the best match for that cluster, and a margin of at least `0.03` over the runner-up topic. After the fix, 42 of 164 clusters were tagged, almost all from beat outlets, with one remaining starter-feed false positive (a BBC cyber-attack story tagged "Startups"). Lexical word-boundary matches are unchanged.
  - All 6 subsystems audited end-to-end: Top / For You, Dynamic Sources & RSS Sync, Trust Registry & 30% cap, Followed Stories, Perspectives, and News Chat & Translation (the pre-generation hybrid search path is unchanged and indexes before clustering).

### N5 · Frontend Card Wiring, Tests & Closeout
- **Files:** `src/chat.ts`, `src/main.ts`, `src/types.ts`, `src/i18n/catalog.ts`, `src/design-system/components.css`, `sidecar/test_news_orchestration.py`
- **Notes:**
  - `news_source_suggestions_card` shows `matched_topics` tags and a "Discovered" badge. One-click enable passes `feed_url`, `domain`, `title`, `language` and `topic_tags` through to `/news/sources/feed`.
  - `news_settings_status_card` adds "Just added" topics (with keywords), a followed-stories section, and pluralized i18n counts in place of the hardcoded English "feeds" / "trust overrides".
  - The new `news_perspectives_preview_card` has an `[Open Perspectives]` action (`onOpenTopicPerspectives`) that opens `news-lane:perspectives` and streams the comparison for that topic or followed story.
  - 10 new i18n keys. New CSS classes (`.ns-section-label`, `.ns-matched-topics`, `.ns-matched-label`, `.ns-topic-tag`) use tokens only.
  - New `sidecar/test_news_orchestration.py` (18 tests) covers:
    - the exact screenshot prompt in cloud-unavailable fallback mode (real `stream_chat` with mocked HTTP 503): 6 clean topics with per-topic keywords, zero Climate / EU / Kim Jong Un / Duterte pollution, verified gaming / tech / Japan / history / sci-fi feeds, zero Wikipedia tab leakage, and `HTTP 503 overloaded` in the status line;
    - the same prompt in the cloud tool-call path (harness `_dispatch_tool_call`, which cloud function calls also use);
    - the trust + follow + compare prompt;
    - SSRF (private, metadata, rebinding, credentials);
    - autodiscovery (link-alternate, path probe, XML validation);
    - the live discovery layer (spam/social/LAN filtering, scrubbed queries, 5.5s budget with hanging probes);
    - batch feeds, followed-story tool + confirm gate, perspectives + origin isolation, effort routing;
    - index-before-cluster ordering, word-boundary + semantic topic matching, hybrid followed stories (0.30 gate), fair rotation across 9 topics, and immediate reclusters.
- **Verification Summary (macOS, 2026-11-30):**
  - `python -m unittest sidecar.test_news_orchestration sidecar.test_settings_tools sidecar.test_satz_news sidecar.test_mail_news_search sidecar.test_web_harness sidecar.test_satz_models sidecar.test_evals_and_redteam`: `89` tests passed in `59.986s`.
  - `python scripts/security_audit.py scan`: OK (`555` files, `0` findings).
  - `node scripts/i18n_extract.mjs --check` (1667 keys, 0 errors) and `npm run build`: clean.
  - `cargo test --manifest-path src-tauri/Cargo.toml`: `22` passed, `0` failed.
  - Dev Brain `reindex`, `monitor` and `eval` run at closeout (see `dev/analytics/dev_brain_eval_history.jsonl`).
- **Not yet done:** the live Windows smoke test from plan Section 5.4 (the exact screenshot prompt in the running app with a Wikipedia tab open, then the trust/follow/compare prompt) still needs to run on the Windows build host.
