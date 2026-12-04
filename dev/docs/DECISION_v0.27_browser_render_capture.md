# Decision: Shopping Capture Is Browser Rendering (v0.27)

- **Date:** 2026-12-03
- **Decided by:** Nikita Gorshkov (owner)
- **Recorded by:** planning agent, with the risk assessment below so the decision is informed
- **Supersedes:** [RESEARCH_shopping_sources.md](RESEARCH_shopping_sources.md) section 3, decisions D1, D2, D3, D4, D6, and the feed-only premise of D8
- **Plan:** [v0.27 v3](../plans/v0.27-chat-generative-artifacts/v3.md)

## 1. Decision
1. **Product capture uses the rendered page, not a separate crawler.** Satz opens a source in a site tab, lets the page render as it would for the user, and reads the DOM (structured data, product markup, visible listing elements) and the page's own image references. The owner's framing: this is a browser render one layer above the store. If the user likes a product, they go to the store.
2. **Satz does not lock into merchants.** Sources are discovered for each request. Named stores (Zalando, ASOS, Google Shopping) are test inputs, not product logic.
3. **Capture is automatic** once a shopping request is ready. Store search pages open as tabs without a confirmation step.
4. **Store links are not the only output.** Captured products are shown in a Satz grid, and clicking one opens the store page.

## 2. Risk assessment (recorded, accepted by the owner)
The render framing is a real product argument, and it reduces some exposure. It does not remove the following, which the owner has accepted:

| Source | What the record says | Why it still matters under the render framing |
| :--- | :--- | :--- |
| ASOS | US terms: users may not use "any scraper, robot, spider, or other automated mechanism to access the Website or download content"; and commercial "screen scraping" is prohibited without a licence. AU terms have the same commercial scraping prohibition. (Read from search excerpts; full UK terms not retrieved.) | The clauses name the mechanism and the purpose (commercial extraction), not the client. Rendering in a tab is still extraction for a commercial product. |
| Google Shopping | `robots.txt` has `Disallow: /search` under `User-agent: *`. Google's terms prohibit automated means that violate machine-readable instructions such as robots.txt. | Shopping results are served from `/search`. Rendering the user's own search does not change what the rule covers. This is the highest residual risk. |
| Zalando | Listing pages return an Akamai block page to non-browser clients. Consumer terms not retrieved. `/katalog` is not in robots.txt disallows. | Challenge pages must not be bypassed. Terms unverified. |

**Accepted by the owner** with these product guardrails, which are part of the decision (see section 3).

## 3. Guardrails (binding)
These are product safety rules, not optional. Changing one requires a new decision in this file.
- **G1 Challenge stop.** If a page shows a challenge, consent wall, or login wall, capture stops for that source and the tab stays open for the user. No retries, no bypass, no alternative requests to the same host.
- **G2 Active request only.** Rendering happens only while a user request is in progress. No background jobs, schedulers, or timers that render pages.
- **G3 Bounded.** At most 6 sources per request and at most 2 pages per source. No visits to product detail pages in v0.27. Products without a price on the listing show "price on store page".
- **G4 No login automation.** The render uses the user's existing webview session. Satz never fills in credentials and never accepts terms or consent on the user's behalf.
- **G5 Cache.** A capture is reused for 6 hours for the same normalised request. "Search again" bypasses the cache.
- **G6 Provider-agnostic.** No merchant domain or merchant-specific rule in product logic. Seeds are data (see the plan) and never gate or order results.
- **G7 Images.** Product images load in the chat from the image URL the store page references, with no referrer, the same resource a store page would load. No sidecar image proxy in v0.27.

## 4. What is not decided here
- Full UK terms (ASOS) and consumer terms (Zalando): the owner may read them and tighten G1 to G7 at any time.
- Whether a feed or affiliate programme is added later. That is an addition, not a replacement, and needs its own record.
- Third-party search-result APIs that return Google Shopping data: not used in v0.27.
