# Execution prompt: v0.27 Chat Generative Artifacts & Shopping Harness (for Hydrogen)

Implement `dev/plans/v0.27-chat-generative-artifacts/v3.md` in this order: M0 (gate) first, then M1 -> M8, updating `dev/plans/v0.27-chat-generative-artifacts/tasks.md` as each step lands. Strictly enforce all Section 2 invariants:

- **Render-only capture.** Capture reads the page that a user's request opened in a site tab: the DOM, structured data and image references. It runs only while a user request is active. No background jobs, schedulers or timers that render pages.
- **Guardrails G1 to G7** from `dev/docs/DECISION_v0.27_browser_render_capture.md` are binding and each has a test:
  - G1 challenge stop: on a challenge, consent wall or login wall, stop capture for that source and keep the tab open for the user. No retry, no bypass, no alternative requests to that host.
  - G2 active request only.
  - G3 at most 6 sources per request and 2 pages per source. No product detail pages in v0.27. Products without a listed price show "price on store page".
  - G4 no login automation. Use the user's existing webview session. Never fill in credentials, accept consent or accept terms on the user's behalf.
  - G5 cache a capture for 6 hours per normalised request. "Search again" bypasses the cache.
  - G6 no merchant or retailer names or domains in shopping code. They may appear only in data files under `sidecar/satz_tools/data/` and in test fixtures.
  - G7 product images load in the chat with `referrerpolicy="no-referrer"`. No sidecar image proxy.
- **Structured output only.** The model emits typed JSON validated against a schema. It never emits HTML, CSS or JavaScript for the chat. Invalid output degrades to text.
- **Fixed capture script.** The capture script is a versioned, read-only resource injected through `execute_tab_action`. It does not submit forms, click, scroll beyond the first page, or change page state. Pages cannot inject or modify it.
- **Handoff, not checkout.** Product Open opens the store page in a site tab. No cart, checkout, or login.
- **Privacy.** Only the query terms the user typed go to the search backend and to store search pages. Size, budget and location are used only when given this turn or saved in settings. Telemetry is counts only: no queries, titles, prices or domains.
- **Design system.** `tokens.css` variables only. Zero raw hex. Zero em or en dashes in UI copy. Every new string goes into `src/i18n/catalog.ts`, and `node scripts/i18n_extract.mjs --check` must pass.
- **Platform parity.** WKWebView (macOS) and WebView2 (Windows) run the same capture script. Record any difference in NOTES.

Also follow Section 2b: generic before specific (structured data, then product markup, then the generic repeated-listing detector); no site-specific recipe unless a generic-path failure is recorded in NOTES with the failing example; no logic tuned to the owner's searches; tests use at least 3 unrelated categories (hats, hiking boots, cookware) and at least 2 layouts per category; live results reported honestly, including challenges and misses.

## Binding decisions
Section 3 (stages) and section 4 (milestones) of v3.md are binding. The decision record in `dev/docs/DECISION_v0.27_browser_render_capture.md` is binding. Do not reopen either. If the code makes one impossible, stop and report.

## M0: in-app capture spike (gate, owner present)
- This spike must run in Satz's own webview on both macOS (WKWebView) and Windows (WebView2), because the webview and the owner's session are what is under test.
- **Do not simulate M0** with HTTP requests, headless browsers or curl. Those are not the render path under test, and an earlier network check does not count toward this gate.
- If you cannot run the app with a visible webview in your environment, stop after writing the minimal M0 harness, list exactly what the owner needs to run, and report M0 as blocked. Do not mark it passed.
- Test set: hats, hiking boots, cookware. Discovery comes from the real search backend. Include named stores only when discovery returns them. They are test inputs, not hardcoded logic.
- Measure per source: status, extractor tier, product count, price coverage, image coverage, time to capture, whether a challenge or consent wall appeared (record it, don't bypass it), and whether a background tab rendered.
- Background-tab rule: if background tabs complete capture within 15 seconds on both platforms, render in parallel in the background. Otherwise render sequentially, focusing each tab only while it captures, then return focus to the chat. Record the chosen rule in NOTES.
- **Gate:** on each platform, at least 2 of the 3 categories yield at least 6 captured products across at least 2 sources. If the gate fails, stop and report the per-source statuses to the owner. Do not add site-specific recipes to pass it.
- Output: `dev/versions/NOTES_v0.27.md` with per-platform, per-category tables.

## Milestones after the gate
- **M1** Understand: `sidecar/satz_tools/chat_intent.py` (intents, slot specs, readiness `ready` / `ask` / `ready_with_assumptions`). At most 2 clarifying questions per turn, with "Just show me" always available. A `clarify_card` interactive kind, dispatched like `renderSettingsUiCardsHtml` (`src/chat.ts`). Hook into `stream_chat` before the answer pipeline.
- **M2** Artifact schema and renderer registry: `sidecar/satz_artifacts.py` (`product_grid`, `answer_sources`, `comparison_table`, `place_list`, `clarify_card`) with validation and text fallback. `src/chat_artifacts/` registry keyed by `artifact.type`.
- **M3** Answer artifact (example C): `[n]` citations mapped to sources the harness read. Uncited claims marked "not verified".
- **M4** Comparison artifact (example D): 2 to 4 columns, sourced cells, "unknown" with reason, vehicle year and variant required.
- **M5** Product grid (examples A and B). Stages, in order, from v3 section 3:
  - Discover: `sidecar/satz_tools/shop_discovery.py`. Open tabs, then search-backend results as candidates only, then seeds from `sidecar/satz_tools/data/shop_seeds.json` (derived from `commerce.*` in `sidecar/satz_providers.py`, never gating or ranking by rule). Max 6 sources, deduplicated by registrable domain.
  - Capture: `sidecar/satz_tools/shop_capture.py` plus the fixed script via `execute_tab_action` (`src-tauri/src/lib.rs:341`, `webview_manager.rs:3189`). Tiers in order: structured data, product markup, generic repeated-listing detector with locale-aware price parsing. Page classifier: 4 or more records makes a product source. Statuses: `captured`, `no_products`, `needs_user`, `timeout`, `error`.
  - Merge: `sidecar/satz_tools/shop_merge.py`. Currency preserved, no conversion without a rate source. Missing fields never exclude a product unless the user required that attribute. Dedupe, "Also at N sites", ranking by attribute match, then price, then source order.
  - Offer: tiles, sources strip, refine chips filtering in memory, "Search again", cache per G5, streaming tiles, empty state.
- **M6** Place list (example E): name, address, distance (only with a given location), open-now if shown, rating with source, Open in Maps. No embedded map tiles by default.
- **M7** Browsing replacement: behind flag `chat.artifacts.v1`. Remove `patchPreviewCardsInContainer` and `resolveRichCitedPreview` usage for browsing only after parity passes on both platforms. Mail and News origins are unchanged here.
- **M8** Tools, safety and telemetry: register `shopping` and `locate` origins in `sidecar/satz_tools/registry.py`. Page content cannot call them. Counts-only telemetry. Clarification outcomes feed effort-routing signals.

Update `tasks.md` as each step lands. Mark a step done only when its test or check has run.

## Verification
- Per milestone, run the suites you touched:
  `cd sidecar && ../.venv/bin/python -m unittest discover -s . -p "test_<name>.py"`
- Guard tests that must pass before closeout: `test_shop_agnostic.py` (no merchant literals outside `data/` and fixtures), the G1 challenge test, the G2/G3 bounds test (no detail visits, no timers), and the G5 cache test.
- Full run: `cd sidecar && ../.venv/bin/python -m unittest discover -s . -p "test_*.py"`.
- Frontend: `npm run build`, `node scripts/i18n_extract.mjs --check`, and renderer fixtures (escaping, `referrerpolicy="no-referrer"`, product links open in a site tab).
- Rust: `export PATH=/opt/homebrew/opt/rustup/bin:$PATH && cargo test --manifest-path src-tauri/Cargo.toml`.
- Security: `python3 scripts/security_audit.py scan`.
- Release gate: `.venv/bin/python dev/agents/hooks/release_gate.py`.
- Dev Brain: `python3 scripts/dev_brain.py reindex && python3 scripts/dev_brain.py monitor && python3 scripts/dev_brain.py eval`.
- In-app live check after M5, on both platforms: hats with and without clarify answers, hiking boots, cookware, the car comparison, one factual question, one near-me request. Report every source status, including challenges and misses. Confirm that Open lands on the store page in a site tab.

## Constraints
- Do not commit or push. Leave changes in the working tree for review.
- `../sgs` is read-only if you touch anything near it. Do not write to it.
- Do not add dependencies without noting them in NOTES.
- Do not tune any ranking or threshold to the owner's searches or sites.

## Stop and report (do not push through) if
- M0 fails its gate, or cannot be run in the app;
- a challenge appears and the only way forward would be to bypass it;
- a guardrail conflicts with the code;
- you need the owner's accounts, credentials, or a login to a store.

## Final report
For each milestone: status (done, partial, blocked), the M0 tables per platform, the test and check output summaries (counts, failures verbatim), the live-check results per source, the list of deviations (also in NOTES), and the path to `dev/versions/NOTES_v0.27.md`.
