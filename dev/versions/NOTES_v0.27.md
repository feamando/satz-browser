# Satz v0.27 Notes: Chat Generative Artifacts & Shopping Harness (`M0 -> M8`)

Plan: [v3.md](../plans/v0.27-chat-generative-artifacts/v3.md) · Decision: [DECISION_v0.27_browser_render_capture.md](../docs/DECISION_v0.27_browser_render_capture.md) · Status: **M1-M8 Implemented & Verified Headlessly on Windows (`chat.artifacts.v1` active; M0 macOS `WKWebView` gate waived by owner `2026-12-06` and deferred to post-M5 cross-platform parity)**

---

## M0 · Minimal In-App Capture Harness

Implemented strictly within M0 scope (no M1-M8 code added ahead of the gate):

- **Fixed, Versioned, Read-Only Capture Script:** `src-tauri/src/shop_capture.js` (`v0.27-m0.1`, bundled via `include_str!`). Runs read-only in the top frame (`window.top === window.self`), enforces optional `expectedOrigin`, detects `G1` challenges/bot walls/login walls/blocking consent dialogs (`status: "needs_user"`), and runs 3 extraction tiers in order:
  1. `structured_data` (JSON-LD `ItemList` / `Product` / `ProductGroup` / `Offer`, Schema.org Microdata, Open Graph fallback)
  2. `product_markup` (generic product card attributes/patterns, zero site-specific class names or domains)
  3. `generic_repeated_listing` (repeated non-nav sibling blocks with link, image, title, locale-aware EU/UK/US/CHF price parser; missing prices keep `"price on store page"`)
- **Cross-Platform Shell Bridge (`src-tauri/src/webview_manager.rs`):**
  - Extended `run_tab_action_impl` (`execute_tab_action` path) with read-only `action_kind: "capture_products"`. Executes via `eval_webview_script_string` (Windows `WebView2` `ExecuteScript` and macOS `WKWebView` `evaluateJavaScript_completionHandler`).
  - Added loopback-token-authenticated `POST /tab/shop_capture` (`navigate_and_run_shop_capture_impl`) with 15 s max settle wait (`600..=15000 ms`), supporting hidden background-tab capture (`focus_during_capture: false`) and temporary focused-tab capture (`focus_during_capture: true`, returning focus to `main` unless `status == "needs_user"` so challenged tabs stay open per `G1`).
- **Live Search Discovery & Orchestration (`sidecar/satz_tools/shop_m0_spike.py`, `sidecar/satz_models.py`):**
  - `discover_m0_sources` uses `WebSearchSessionHarness(..., allow_web_tools=True).execute_web_search(..., auto_fetch_limit=0)` with zero crawler HTTP fetches and caps at `6` deduplicated registrable domains (`G3`).
  - `run_m0_spike` enforces `G1` across the entire request (if a host triggers `needs_user`, no retry or focus probe is attempted and subsequent URLs on that host are skipped), `G2` (active request only, zero timers/schedulers), and `G6` (zero merchant domains/names in shopping code).
  - Exposed on `POST /shop/m0_spike` and triggered in-app via `/m0-spike` in any Tab Chat (`src/main.ts`, `src/api.ts`, `src/i18n/catalog.ts`).

---

## M0 Live In-App Spike Tables

> Gate rule: On **each** platform, at least `2` of `3` categories (`hats`, `hiking boots`, `cookware`) must yield at least `6` captured products across at least `2` sources.
> Background-tab rule: If background tabs complete capture within `15 s` on both platforms, set `parallel_background`; otherwise set `sequential_focused` (focus each tab only while capturing, then return focus to chat).

### Windows (`WebView2`) - Live Owner Run (`2026-12-06`)

- **Raw gate verdict (by M0 count rule):** `PASS` (`2/3` categories passed raw capture threshold: `hats` 113 products across 6 sources, `cookware` 75 products across 3 sources; `hiking boots` failed discovery).
- **Script-emitted background rule:** `parallel_background` (however see **lids.com** focus-probe nuance below).

#### Category summary (`WebView2`)

| Category | Status | Search Backend | Captured Sources | Captured Products | Notes |
| :--- | :--- | :--- | ---: | ---: | :--- |
| `hats` | `PASS` | `ddgs` | 6 | 113 | 5/6 captured in hidden bg tab (`1.9s-6.9s`); `lids.com` captured only on focus probe; `wikipedia.org` had `0%` price (Tier 3 false positive) |
| `hiking boots` | `FAIL` | `none` | 0 | 0 | Live discovery returned 0 results (`backend none`, no failover key active); 0 sources opened |
| `cookware` | `PASS` (raw counts) | `ddgs` | 3 | 75 | `bing.com` stopped cleanly at `G1` (`needs_user` / `bot_challenge`); only `amazon.com` had priced listings (`90%`); `consumerreports.org` and `cookware-co.com` had `0%` price; `foodnetwork.com` and `williams-sonoma.com` returned `no_products` |

#### Per-source details (`WebView2`)

**`hats` (`PASS - 113 products across 6 sources; backend ddgs`)**

| Source | Status | Tier | Products | Price cov. | Image cov. | Time (ms) | Challenge/Consent | Bg rendered | Focus probe |
| :--- | :--- | :--- | ---: | :--- | :--- | ---: | :--- | :--- | :--- |
| `wikipedia.org` | `captured` | `generic_repeated_listing` | 12 | `0/12 (0%)` | `12/12 (100%)` | 1919 | `none` | `true` | `-` |
| `bing.com` | `captured` | `generic_repeated_listing` | 10 | `10/10 (100%)` | `10/10 (100%)` | 6919 | `none` | `true` | `-` |
| `lids.com` | `captured` | `generic_repeated_listing` | 11 | `0/11 (0%)` | `11/11 (100%)` | 3382 | `none` | `true` | `captured` |
| `amazon.com` | `captured` | `generic_repeated_listing` | 48 | `41/48 (85%)` | `48/48 (100%)` | 3824 | `none` | `true` | `-` |
| `hats.com` | `captured` | `generic_repeated_listing` | 12 | `12/12 (100%)` | `12/12 (100%)` | 2440 | `none` | `true` | `-` |
| `villagehatshop.com` | `captured` | `product_markup` | 20 | `20/20 (100%)` | `20/20 (100%)` | 3542 | `none` | `true` | `-` |

**`hiking boots` (`FAIL - 0 products across 0 sources; backend none`)**

| Source | Status | Tier | Products | Price cov. | Image cov. | Time (ms) | Challenge/Consent | Bg rendered | Focus probe |
| :--- | :--- | :--- | ---: | :--- | :--- | ---: | :--- | :--- | :--- |
| `(none)` | `error` | `none` | 0 | `0/0 (0%)` | `0/0 (0%)` | 0 | `none` | `false` | `-` |

**`cookware` (`PASS - 75 products across 3 sources; backend ddgs`)**

| Source | Status | Tier | Products | Price cov. | Image cov. | Time (ms) | Challenge/Consent | Bg rendered | Focus probe |
| :--- | :--- | :--- | ---: | :--- | :--- | ---: | :--- | :--- | :--- |
| `bing.com` | `needs_user` | `none` | 0 | `0/0 (0%)` | `0/0 (0%)` | 2691 | `bot_challenge` | `true` | `-` |
| `amazon.com` | `captured` | `generic_repeated_listing` | 48 | `43/48 (90%)` | `48/48 (100%)` | 2650 | `none` | `true` | `-` |
| `consumerreports.org` | `captured` | `generic_repeated_listing` | 12 | `0/12 (0%)` | `12/12 (100%)` | 3658 | `none` | `true` | `-` |
| `foodnetwork.com` | `no_products` | `none` | 0 | `0/0 (0%)` | `0/0 (0%)` | 2923 | `none` | `true` | `no_products` |
| `cookware-co.com` | `captured` | `generic_repeated_listing` | 15 | `0/15 (0%)` | `15/15 (100%)` | 1862 | `none` | `true` | `-` |
| `williams-sonoma.com` | `no_products` | `none` | 0 | `0/0 (0%)` | `0/0 (0%)` | 2213 | `none` | `true` | `no_products` |

#### Honest Windows M0 Observations & Findings
1. **`WebView2` background rendering works fast (`1.86s - 6.92s`), with one lazy focus case:** 8 of 9 `captured` source loads completed in hidden child tabs well under 15 s (`1862-6919 ms`). One store (`lids.com`) returned `< 4` items (`no_products`) in the hidden background tab and yielded `11` items when the focus probe ran (`focus_fallback_status: captured`). A bug in `sidecar/satz_tools/shop_m0_spike.py:404` (`s.get("background_rendered") is False`) masked that focus fallback because hidden DOM load had completed (`background_rendered: true`). Fixed `shop_m0_spike.py` so `focus_fallback_status == "captured"` always flags `bg_failed_but_fg_worked = True`.
2. **`G1` challenge detection verified live:** `bing.com` during `cookware` hit `bot_challenge`, immediately stopped with `needs_user`, recorded 0 retries, and preserved tab state.
3. **Tier 3 false-positive / `0%` price gap surfaced honestly:** `wikipedia.org` (`hats`, `12` items) and `consumerreports.org` (`cookware`, `12` items) are reference/editorial pages whose link + thumbnail clusters passed `extractRepeatedListings` with `0/12 (0%)` prices (`withPrice == 0`). Counting strictly priced product stores (`> 0%` price coverage), `hats` still clears with 4 stores (`bing.com`, `amazon.com`, `hats.com`, `villagehatshop.com`, `90` items), whereas `cookware` only had `1` priced store (`amazon.com`, `48` items) while `williams-sonoma.com` and `foodnetwork.com` returned `no_products`. Kept `shop_capture.js` unchanged pending owner review & macOS M0 run (no tuning for gate passing).
4. **Search discovery resilience (`hiking boots` `backend none`):** Real `ddgs` returned 0 results for `hiking boots` between two successful queries without another active search API key (Brave/Tavily/Serper). Later M5 discovery intentionally adds `shop_seeds.json` alongside search candidates, whereas M0 uses raw search discovery only.

### macOS (`WKWebView`) - Waived at Gate by Owner (`2026-12-06`)

| Category | Status | Captured Sources | Captured Products | Recommendation Notes |
| :--- | :--- | ---: | ---: | :--- |
| `hats` | Deferred (waived) | - | - | Owner instructed to stop waiting for macOS M0 and proceed with `M1 -> M8` (`2026-12-06`) |
| `hiking boots` | Deferred (waived) | - | - | Defer live macOS `WKWebView` parity check to post-M5 cross-platform pass |
| `cookware` | Deferred (waived) | - | - | Defer live macOS `WKWebView` parity check to post-M5 cross-platform pass |

- **Chosen Background-Tab Rule:** `sequential_focused` (focus each capture tab transiently while capturing, then immediately return focus to chat, keeping `needs_user` tabs open per `G1`). Chosen conservatively per Section 4 rule because `lids.com` on Windows `WebView2` returned `no_products` hidden and succeeded only under focus fallback (`focus_fallback_status: captured`), and macOS `WKWebView` background capture was waived/unmeasured.

## M1 -> M8 · Generative Artifacts & Guardrails

### M1 · Understand (Intent & Clarify Card)
- **Files:** `sidecar/satz_tools/chat_intent.py`, `sidecar/satz_models.py`, `src/types.ts`, `src/i18n/catalog.ts`, `src/design-system/components.css`, `src/chat.ts`, `src/main.ts`, `sidecar/test_chat_intent.py`
- Deterministic-first intent classification (`shopping`, `answer`, `comparison`, `locate`, `other`), attribute/slot extraction (`color`, `gender`, `size`, `material`, `style`/`use`, `budget` + currency, vehicle `year` + `variant`, explicit/saved location), and readiness (`ready`, `ask`, `ready_with_assumptions`) hooked into `stream_chat` before answer/search pipelines; optional `model_classifier_fn` invoked only on ambiguous prompts.
- Caps at `<= 2` questions per turn with `"Just show me"` always available; conversation clarify state and per-conversation source dismissals persisted in SQLite (`chat_intent_state`, `dismiss_source_domain`, `get_dismissed_domains`), plus `"Search again"` prefix detection (`G5`). Interactive `clarify_card` wired through `renderSettingsUiCardsHtml` / `onClarifyCardChoice`.

### M2 · Versioned Artifact Schema & Frontend Registry
- **Files:** `sidecar/satz_artifacts.py`, `src/chat_artifacts/{types.ts, helpers.ts, clarify_card.ts, answer_sources.ts, comparison_table.ts, product_grid.ts, place_list.ts, registry.ts, index.ts}`, `src/state.ts`, `src/api.ts`, `src/chat.ts`, `src/main.ts`, `src/design-system/components.css`, `sidecar/test_artifacts.py`, `scripts/chat_artifacts_check.mjs`
- Versioned (`1.0`) backend/frontend schemas and validators for `product_grid`, `answer_sources`, `comparison_table`, `place_list`, and `clarify_card`, covering `loading`, `partial`, `done`, and `error` states, plain-text fallback (`artifact_to_text_fallback`, `validate_or_fallback_text`), unknown-type text rendering in `src/chat_artifacts/registry.ts`, persisted `chat_artifacts` in message `extras_json`, streaming updates in `#streaming-artifacts-list`, strict HTML/XSS and `javascript:` URI stripping, `referrerpolicy="no-referrer"`, and CSS token variables only (`tokens.css`).

### M3 · Answer Artifact
- **Files:** `sidecar/satz_tools/answer_artifacts.py`, `sidecar/satz_models.py`, `sidecar/test_answer_artifacts.py`
- Builds concise `answer_sources` (~120-word cap) with `[n]` badges mapped strictly to read `hydrated_sources`; uncited or unverified claims are tagged `"not verified"`.

### M4 · Comparison Artifact
- **Files:** `sidecar/satz_tools/compare_artifacts.py`, `sidecar/satz_models.py`, `sidecar/test_compare_artifacts.py`
- Builds 2 to 4 column `comparison_table` artifacts with sourced cell values (`[n]` + `read_at`) and explicit `"unknown"` + reason when unverified; requires vehicle year and variant when comparing vehicles. Preserves `auto_fetch_lim = 2` for `comparison_research` in `stream_chat`.

### M5 · Product Grid Pipeline (`discover -> capture -> merge -> offer`)
- **Files:** `src-tauri/src/shop_capture.js` (`v0.27-m5.1`), `src-tauri/src/webview_manager.rs`, `sidecar/satz_tools/data/shop_seeds.json`, `sidecar/satz_tools/shop_discovery.py`, `sidecar/satz_tools/shop_capture.py`, `sidecar/satz_tools/shop_merge.py`, `sidecar/satz_models.py`, `src/api.ts`, `src/main.ts`, `src/chat_artifacts/product_grid.ts`, `sidecar/test_shop_capture.py`, `sidecar/test_shop_merge.py`, `sidecar/test_shop_agnostic.py`, `scripts/shop_capture_check.mjs`
- **Hardening over M0:** `shop_capture.js` bumped to `v0.27-m5.1` adding `aria-label` split price extraction, `original_price_text`/`color`/`size` extraction, and a zero-price Tier 3 editorial gallery guard (`withPrice >= 1 || hasContainerShopCue`) while keeping `"price on store page"` on commerce containers.
- **Discovery & Capture (`G1-G7`):** `shop_discovery.py` collects candidates in order (live open tabs -> search backend with `auto_fetch_limit=0` -> locale templates in `shop_seeds.json` derived from `commerce.*` in `sidecar/satz_providers.py`), capped at `6` deduplicated registrable domains and skipping dismissed domains (`POST /shop/dismiss_source`). `shop_capture.py` uses conservative `sequential_focused` capture with 6h SQLite cache (`shop_capture_cache`) bypassed on `"Search again"`, `<= 2` pages per source, `15 s` timeout, zero PDP traversal, zero timers/schedulers (`G2`), and immediate `needs_user` halt keeping challenged host tabs open (`G1`).
- **Merge & UI (`G6` agnostic):** `shop_merge.py` preserves original currencies without ungrounded conversion, ranks by attribute match -> price -> source order, deduplicates across sources into `"Also at N sites"`, streams tiles per completed source, renders per-source status strip and actionable empty states, and supports in-memory refine chips in `product_grid.ts`.

### M6 · Place List
- **Files:** `sidecar/satz_tools/locate_places.py`, `sidecar/satz_models.py`, `src/chat_artifacts/place_list.ts`, `sidecar/test_locate_places.py`
- Resolves the active `maps.navigation` provider (`OpenStreetMap / Nominatim`, `Google Maps`, `Mapbox`, `Apple Maps`) via `runtime.providers` to render Open in Maps links (`no-referrer`), includes distance **only** when explicit location is given, extracts hours/ratings strictly from source text, and renders zero embedded map tiles.

### M7 · Feature Flag & Browsing Preview Gating
- **Files:** `src/state.ts`, `src/chat.ts`, `scripts/chat_artifacts_check.mjs`
- Shipped behind `chat.artifacts.v1` (`isChatArtifactsEnabled()` / `setChatArtifactsEnabled()`, defaulting ON). When enabled, general browsing turns suppress legacy `pagePreviewCardsHtml`, `applyCachedPreviewsToChatDom`, and `patchPreviewCardsInContainer` preview grids; Mail and News chat origins (`v0.26`) remain untouched. Legacy browsing preview code is retained behind the flag until macOS parity + owner live check complete.

### M8 · Tool Isolation, Safety, Telemetry & Evals
- **Files:** `sidecar/satz_tools/shop_locate_tools.py`, `sidecar/satz_tools/__init__.py`, `sidecar/satz_web_harness.py`, `sidecar/satz_tools/artifact_telemetry.py`, `sidecar/satz_models.py`, `dev/agents/evals/chat_artifacts_eval_cases.json`, `dev/agents/hooks/release_gate.py`, `sidecar/test_shop_m8_safety_telemetry.py`
- Registered `shopping_search_products` (`domain="shopping"`) and `locate_find_places` (`domain="locate"`), guarded against untrusted page/mail/news origins and hidden from `_active_tools_spec` / `_dispatch_tool_call_inner` on non-shopping/non-locate turns.
- Added counts-only telemetry under subsystem `chat_artifacts` (zero queries, titles, prices, URLs, or domains) and fed `clarify_asked`, `clarify_answered`, and `clarify_just_show_me` outcomes into `record_harness_signal` / `get_routing_policy`.

---

## Remaining Owner Action (Live Windows GUI + macOS `WKWebView` Parity)

1. Launch desktop `satz-browser` on Windows and run the post-M5 live walkthrough (`hats` with and without clarify answers, `hiking boots`, `cookware`, vehicle comparison, factual answer, near-me locate, and clicking `Open` / `Open in Maps` into a site tab), recording observed source statuses above.
2. Pull/sync changes to the macOS host and run: `python3 scripts/prepare_sidecar_bundle.py --sidecar-only && npm run build && export PATH=/opt/homebrew/opt/rustup/bin:$PATH && cargo test --manifest-path src-tauri/Cargo.toml`, followed by the M0 + post-M5 live `WKWebView` parity walkthrough before removing `patchPreviewCardsInContainer` / `resolveRichCitedPreview` browsing fallback paths.

---

## Not Done / Different from Plan
- **M0 Gate Waiver (`2026-12-06`):** Windows (`WebView2`) live `/m0-spike` ran (`hats` + `cookware` passed raw counts; `hiking boots` failed `ddgs` discovery). macOS (`WKWebView`) M0 wait was explicitly waived by the owner (`"Stop waiting for the MacOS, execute on the rest of the milestones"`), so `M1 -> M8` proceeded on the conservative `sequential_focused` capture rule. Live `WKWebView` parity and visible desktop GUI live checks remain open for the owner.
- **M7 Legacy Code Retained Behind Flag:** `patchPreviewCardsInContainer` and `resolveRichCitedPreview` are gated behind `!isChatArtifactsEnabled()` (`chat.artifacts.v1`) and not yet deleted pending cross-platform parity verification.
- **Owner First-Run Diagnosis (`2026-12-06`):** First `/m0-spike` trial on `src-tauri/target/release/satz-browser.exe` failed with `not found` because stale `target/release/sidecar/satz_models.py` shadowed repo `sidecar/`; fixed in `resolve_repo_root_with_paths` (`src-tauri/src/lib.rs`).
- **`shop_m0_spike.py` Measurement Fix (`2026-12-06`):** Fixed `bg_failed_but_fg_worked` in `sidecar/satz_tools/shop_m0_spike.py` to flag `focus_fallback_status == "captured"` even when hidden DOM load completed (`background_rendered=True`).
- **Dev Brain Search Demotion Fix (`2026-12-07`):** Updated `scripts/dev_brain.py` (`DevBrain.search`) to demote `*_eval_cases.{json,yaml}` fixture manifests in general searches (`kind != "eval"`), resolving the pre-existing `sidecar/test_dev_brain.py:113` failure so `release_gate.py` and CI `test_dev_brain` pass `17/17`.
- **Other Baseline Suites Outside `release_gate.py` / `.github/workflows/ci.yml`:**
  - `sidecar/test_m21.py:60` fails pre-existing on `HEAD` (`'loads dw.com · web search · duckduckgo' != 'loads dw.com · local model'`).
  - `sidecar/test_local_models.py:110` passes standalone (and inside `release_gate.py`), but can raise `UnpicklingError` on `manifest.json` if an earlier module in a combined `unittest discover` process imports `../sgs/src/planck3/xreader.py` ahead of it.
- **Zero New Dependencies Added:** JS fixture scripts (`scripts/shop_capture_check.mjs`, `scripts/chat_artifacts_check.mjs`, `scripts/chat_results_check.mjs`) use Node built-ins (`node:vm`, `node:assert/strict`) + existing `esbuild` from `vite`.

