# Tasks: `v0.27-chat-generative-artifacts`

- **Plan:** [v3.md](v3.md) (v2 and v1 superseded)
- **Decision:** [DECISION_v0.27_browser_render_capture.md](../../docs/DECISION_v0.27_browser_render_capture.md)
- **Status:** M1-M8 complete on Windows (`sequential_focused`, `chat.artifacts.v1` active; M0 macOS wait waived by owner `2026-12-06`)
- **Target Version:** v0.6.0

## M0 · In-app capture spike (gate; owner present)
- *Harness landed (`v0.27-m0.1`):* `src-tauri/src/shop_capture.js`, `execute_tab_action` (`action_kind="capture_products"`) + `POST /tab/shop_capture` in `src-tauri/src/webview_manager.rs`, `sidecar/satz_tools/shop_m0_spike.py`, `POST /shop/m0_spike`, `/m0-spike` chat trigger (`src/main.ts`, `src/api.ts`, `src/i18n/catalog.ts`), `scripts/shop_capture_check.mjs`, `sidecar/test_shop_m0_spike.py`, and `dev/versions/NOTES_v0.27.md`.
- [x] Test set: hats, hiking boots, cookware. Discovery from the real search backend. Named stores included as test inputs when discovered. *(Windows run complete: `hats` and `cookware` via `ddgs`; `hiking boots` returned 0 results / `backend none`; macOS wait waived by owner.)*
- [ ] Run the capture on this Mac (WKWebView) and on Windows (WebView2). Record status, tier, product count, price and image coverage, time, challenges (recorded, not bypassed), background-tab render result. *(Windows `WebView2` complete in `NOTES_v0.27.md`; macOS `WKWebView` deferred to post-M5 parity check per owner `2026-12-06`.)*
- [x] Choose the background-tab rule (parallel vs sequential focus) from the measured result; write it in NOTES. *(Chosen `sequential_focused` conservatively in `NOTES_v0.27.md` due to `lids.com` focus fallback + waived macOS run.)*
- [x] Gate: per platform, at least 2 of 3 categories yield at least 6 products across at least 2 sources. If it fails, stop and report to the owner. No site-specific recipes to pass it. *(Windows raw PASS recorded honestly with `0%`-price Tier 3 caveats; owner waived macOS gate wait `2026-12-06`.)*
- [x] Write `dev/versions/NOTES_v0.27.md` with the per-platform tables. *(Windows per-source tables recorded; macOS marked deferred.)*

## M1 · Understand (intent & clarity)
- [x] `sidecar/satz_tools/chat_intent.py`: intents, slot specs, readiness (`ready`, `ask`, `ready_with_assumptions`).
- [x] Deterministic extraction first; model only for ambiguous intents.
- [x] At most 2 clarifying questions per turn; "Just show me" always available; answers stored on the conversation.
- [x] `clarify_card` interactive kind, dispatched like `renderSettingsUiCardsHtml` (`src/chat.ts:1740`).
- [x] Hook into `stream_chat` before the answer pipeline (`sidecar/satz_models.py`).

## M2 · Artifact schema & renderer registry
- [x] `sidecar/satz_artifacts.py`: schemas for `product_grid`, `answer_sources`, `comparison_table`, `place_list`, `clarify_card`; validate; text fallback.
- [x] `src/chat_artifacts/` registry keyed by `artifact.type`; unknown types render as text.
- [x] States `loading`, `partial`, `done`, `error`; tokens only.

## M5 · Product grid: stage 2 · Discover (sub-tasks of M5)
- [x] `sidecar/satz_tools/shop_discovery.py`: open tabs (classified on live DOM), search backend results (candidates only), seeds.
- [x] `sidecar/satz_tools/data/shop_seeds.json`: retailer search-URL templates derived from `commerce.*` in `sidecar/satz_providers.py`, per locale. Seeds never gate or rank by rule.
- [x] Max 6 sources per request; dedupe by registrable domain; skip sources dismissed in this conversation.

## M5 · Product grid: stage 3 · Capture (sub-tasks of M5)
- [x] `sidecar/satz_tools/shop_capture.py` plus a fixed, versioned, read-only capture script injected through `execute_tab_action` (`src-tauri/src/lib.rs:341`, `webview_manager.rs:3189`).
- [x] Tiers in order: structured data (JSON-LD, Open Graph product, microdata), product markup, generic repeated-listing detector with locale-aware price parsing.
- [x] Per-product record: title, brand, price text and amount, currency, original price, image reference, absolute product URL, availability, colour and size text, source URL, captured-at, tier.
- [x] Page classifier: 4 or more records makes a product source; otherwise `no_products`.
- [x] Bounds: 2 pages per source, 15 s per page, no product detail pages, no form or click actions.
- [x] Statuses `captured`, `no_products`, `needs_user`, `timeout`, `error`. `needs_user` keeps the tab open (G1).

## M5 · Product grid: stage 4 · Merge (sub-tasks of M5)
- [x] `sidecar/satz_tools/shop_merge.py`: currency preserved, no conversion without a rate source; attribute and budget filter (missing fields never exclude unless required); dedupe by title, brand, image reference; "Also at N sites"; ranking by attribute match, then price, then source order.

## M5 · Product grid: stage 5 · Offer, grid and sources strip (examples A and B)
- [x] Tiles: image (`referrerpolicy="no-referrer"`), title, price with currency, site, availability, "Also at N sites", Open (site tab).
- [x] Sources strip: domain, status, count, captured-at; failed sources say why and what to do.
- [x] Refine chips (colour, size, price range) filter in memory.
- [x] "Search again" bypasses cache (G5). Cache of 6 hours per normalised request.
- [x] Stream tiles as each source completes.
- [x] Empty state with sources strip and refine suggestions.

## M3 · Answer artifact (example C)
- [x] Answer artifact: `[n]` citations mapped to read sources; uncited claims marked "not verified".

## M4 · Comparison artifact (example D)
- [x] Comparison artifact: 2 to 4 columns; sourced cells; "unknown" with reason; vehicle year and variant required.

## M6 · Place list (example E)
- [x] Place list: name, address, distance (given location only), open-now if shown, rating with source, Open in Maps (`sidecar/satz_providers.py:296`). No embedded map tiles. *(`sidecar/satz_tools/locate_places.py`, `sidecar/test_locate_places.py`, hooked into `stream_chat`.)*

## M7 · Replace browsing page-preview grid
- [x] Ship behind `chat.artifacts.v1`. *(`src/state.ts` `isChatArtifactsEnabled()` / `setChatArtifactsEnabled()`, defaulting ON; `src/chat.ts` gates browsing `pagePreviewCardsHtml`, `applyCachedPreviewsToChatDom`, and `patchPreviewCardsInContainer` behind `!isChatArtifactsEnabled()`.)*
- [ ] Parity on both platforms, then remove `patchPreviewCardsInContainer` and `resolveRichCitedPreview` usage for browsing. *(Pending macOS `WKWebView` parity check + live Windows GUI walkthrough.)*
- [x] Mail and News origins unchanged here (v0.26).

## M8 · Tools, safety & telemetry
- [x] Register `shopping` and `locate` origins in `sidecar/satz_tools/registry.py`; page content cannot call them. *(`sidecar/satz_tools/shop_locate_tools.py`, `sidecar/satz_tools/__init__.py`, isolated in `sidecar/satz_web_harness.py`.)*
- [x] Capture script is a fixed resource; pages cannot inject or modify it. *(`include_str!("shop_capture.js")` in `webview_manager.rs`, verified by `test_shop_m8_safety_telemetry.py`.)*
- [x] Telemetry counts only (readiness, source counts, status and tier counts, render time, cache hits, challenge stops). *(`sidecar/satz_tools/artifact_telemetry.py` -> subsystem `chat_artifacts`, wired across M1/M3/M4/M5/M6.)*
- [x] Clarification outcomes feed effort-routing signals. *(`clarify_asked`, `clarify_answered`, `clarify_just_show_me` in `satz_models.py` `record_harness_signal` & `get_routing_policy`.)*

## Tests, guards, evals & closeout
- [x] `sidecar/test_chat_intent.py`: worked examples plus 3 unrelated synthetic domains.
- [x] `sidecar/test_shop_capture.py`: fixtures for each tier, 2 layouts per category across 3 categories, EU, UK, US price formats, no-price listing.
- [x] G1 test: challenge, consent, and login fixtures give `needs_user` with no further navigation to that host.
- [x] G2/G3 test: never more than 6 sources or 2 pages per source; no product detail visits; no timer or scheduler entry point.
- [x] G5 test: cache hit within 6 h; "Search again" bypasses.
- [x] `sidecar/test_shop_merge.py`: dedupe, "Also at N sites", currency preserved.
- [x] `sidecar/test_shop_agnostic.py`: build fails if a shopping module outside `data/` contains a merchant or retailer domain or name literal.
- [x] `sidecar/test_artifacts.py`: schema validation and text fallback.
- [x] Frontend fixtures: renderer output per type, escaping, product links open in site tab, image `referrerpolicy` is `no-referrer`. *(`scripts/chat_artifacts_check.mjs`, `scripts/shop_capture_check.mjs`, `scripts/chat_results_check.mjs`.)*
- [x] `dev/agents/evals/chat_artifacts_eval_cases.json`: artifact type, clarify, source statuses, empty states.
- [ ] Live check on both platforms after M5: hats (with and without clarify answers), hiking boots, cookware, car comparison, factual question, near-me. Report every source status. *(Automated harness verified; owner live GUI walkthrough on Windows + macOS parity pending.)*
- [ ] Click-through: Open lands on the store page in a site tab. *(Automated in `scripts/chat_artifacts_check.mjs`; manual live GUI click-through pending owner verification.)*
- [x] Run `unittest`, `npm run build`, i18n check, `cargo test`, `security_audit.py scan`, `release_gate.py`. *(See `NOTES_v0.27.md` and `v0.6.0` release gate ledger.)*
- [x] Write `dev/versions/NOTES_v0.27.md` (including "Not done / different from plan"); run `dev_brain.py reindex && monitor && eval`.
