# Tasks: `v0.27-chat-generative-artifacts`

- **Plan:** [v3.md](v3.md) (v2 and v1 superseded)
- **Decision:** [DECISION_v0.27_browser_render_capture.md](../../docs/DECISION_v0.27_browser_render_capture.md)
- **Status:** Draft (not started)
- **Target Version:** TBD (after v0.26)

## M0 · In-app capture spike (gate; owner present)
- [ ] Test set: hats, hiking boots, cookware. Discovery from the real search backend. Named stores included as test inputs when discovered.
- [ ] Run the capture on this Mac (WKWebView) and on Windows (WebView2). Record status, tier, product count, price and image coverage, time, challenges (recorded, not bypassed), background-tab render result.
- [ ] Choose the background-tab rule (parallel vs sequential focus) from the measured result; write it in NOTES.
- [ ] Gate: per platform, at least 2 of 3 categories yield at least 6 products across at least 2 sources. If it fails, stop and report to the owner. No site-specific recipes to pass it.
- [ ] Write `dev/versions/NOTES_v0.27.md` with the per-platform tables.

## M1 · Understand (intent & clarity)
- [ ] `sidecar/satz_tools/chat_intent.py`: intents, slot specs, readiness (`ready`, `ask`, `ready_with_assumptions`).
- [ ] Deterministic extraction first; model only for ambiguous intents.
- [ ] At most 2 clarifying questions per turn; "Just show me" always available; answers stored on the conversation.
- [ ] `clarify_card` interactive kind, dispatched like `renderSettingsUiCardsHtml` (`src/chat.ts:1740`).
- [ ] Hook into `stream_chat` before the answer pipeline (`sidecar/satz_models.py`).

## M2 · Artifact schema & renderer registry
- [ ] `sidecar/satz_artifacts.py`: schemas for `product_grid`, `answer_sources`, `comparison_table`, `place_list`, `clarify_card`; validate; text fallback.
- [ ] `src/chat_artifacts/` registry keyed by `artifact.type`; unknown types render as text.
- [ ] States `loading`, `partial`, `done`, `error`; tokens only.

## M5 · Product grid: stage 2 · Discover (sub-tasks of M5)
- [ ] `sidecar/satz_tools/shop_discovery.py`: open tabs (classified on live DOM), search backend results (candidates only), seeds.
- [ ] `sidecar/satz_tools/data/shop_seeds.json`: retailer search-URL templates derived from `commerce.*` in `sidecar/satz_providers.py`, per locale. Seeds never gate or rank by rule.
- [ ] Max 6 sources per request; dedupe by registrable domain; skip sources dismissed in this conversation.

## M5 · Product grid: stage 3 · Capture (sub-tasks of M5)
- [ ] `sidecar/satz_tools/shop_capture.py` plus a fixed, versioned, read-only capture script injected through `execute_tab_action` (`src-tauri/src/lib.rs:341`, `webview_manager.rs:3189`).
- [ ] Tiers in order: structured data (JSON-LD, Open Graph product, microdata), product markup, generic repeated-listing detector with locale-aware price parsing.
- [ ] Per-product record: title, brand, price text and amount, currency, original price, image reference, absolute product URL, availability, colour and size text, source URL, captured-at, tier.
- [ ] Page classifier: 4 or more records makes a product source; otherwise `no_products`.
- [ ] Bounds: 2 pages per source, 15 s per page, no product detail pages, no form or click actions.
- [ ] Statuses `captured`, `no_products`, `needs_user`, `timeout`, `error`. `needs_user` keeps the tab open (G1).

## M5 · Product grid: stage 4 · Merge (sub-tasks of M5)
- [ ] `sidecar/satz_tools/shop_merge.py`: currency preserved, no conversion without a rate source; attribute and budget filter (missing fields never exclude unless required); dedupe by title, brand, image reference; "Also at N sites"; ranking by attribute match, then price, then source order.

## M5 · Product grid: stage 5 · Offer, grid and sources strip (examples A and B)
- [ ] Tiles: image (`referrerpolicy="no-referrer"`), title, price with currency, site, availability, "Also at N sites", Open (site tab).
- [ ] Sources strip: domain, status, count, captured-at; failed sources say why and what to do.
- [ ] Refine chips (colour, size, price range) filter in memory.
- [ ] "Search again" bypasses cache (G5). Cache of 6 hours per normalised request.
- [ ] Stream tiles as each source completes.
- [ ] Empty state with sources strip and refine suggestions.

## M3 · Answer artifact (example C)
- [ ] Answer artifact: `[n]` citations mapped to read sources; uncited claims marked "not verified".

## M4 · Comparison artifact (example D)
- [ ] Comparison artifact: 2 to 4 columns; sourced cells; "unknown" with reason; vehicle year and variant required.

## M6 · Place list (example E)
- [ ] Place list: name, address, distance (given location only), open-now if shown, rating with source, Open in Maps (`sidecar/satz_providers.py:296`). No embedded map tiles.

## M7 · Replace browsing page-preview grid
- [ ] Ship behind `chat.artifacts.v1`.
- [ ] Parity on both platforms, then remove `patchPreviewCardsInContainer` and `resolveRichCitedPreview` usage for browsing.
- [ ] Mail and News origins unchanged here (v0.26).

## M8 · Tools, safety & telemetry
- [ ] Register `shopping` and `locate` origins in `sidecar/satz_tools/registry.py`; page content cannot call them.
- [ ] Capture script is a fixed resource; pages cannot inject or modify it.
- [ ] Telemetry counts only (readiness, source counts, status and tier counts, render time, cache hits, challenge stops).
- [ ] Clarification outcomes feed effort-routing signals.

## Tests, guards, evals & closeout
- [ ] `sidecar/test_chat_intent.py`: worked examples plus 3 unrelated synthetic domains.
- [ ] `sidecar/test_shop_capture.py`: fixtures for each tier, 2 layouts per category across 3 categories, EU, UK, US price formats, no-price listing.
- [ ] G1 test: challenge, consent, and login fixtures give `needs_user` with no further navigation to that host.
- [ ] G2/G3 test: never more than 6 sources or 2 pages per source; no product detail visits; no timer or scheduler entry point.
- [ ] G5 test: cache hit within 6 h; "Search again" bypasses.
- [ ] `sidecar/test_shop_merge.py`: dedupe, "Also at N sites", currency preserved.
- [ ] `sidecar/test_shop_agnostic.py`: build fails if a shopping module outside `data/` contains a merchant or retailer domain or name literal.
- [ ] `sidecar/test_artifacts.py`: schema validation and text fallback.
- [ ] Frontend fixtures: renderer output per type, escaping, product links open in site tab, image `referrerpolicy` is `no-referrer`.
- [ ] `dev/agents/evals/chat_artifacts_eval_cases.json`: artifact type, clarify, source statuses, empty states.
- [ ] Live check on both platforms after M5: hats (with and without clarify answers), hiking boots, cookware, car comparison, factual question, near-me. Report every source status.
- [ ] Click-through: Open lands on the store page in a site tab.
- [ ] Run `unittest`, `npm run build`, i18n check, `cargo test`, `security_audit.py scan`, `release_gate.py`.
- [ ] Write `dev/versions/NOTES_v0.27.md` (including "Not done / different from plan"); run `dev_brain.py reindex && monitor && eval`.
