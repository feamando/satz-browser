# Research: Shopping Sources for Chat Product Grids (v0.27 M0 spike)

- **Status:** Spike complete (desk + network check). Decision recorded below.
- **Date:** 2026-12-03
- **Feeds:** [[../plans/v0.27-chat-generative-artifacts/v1.md]]
- **Method:** plain HTTP requests from a non-browser client with an honest user agent (`SatzFeasibilitySpike/0.1`), `robots.txt` reads, and terms-of-service lookups. No bot challenge was bypassed, no retries against challenge pages, no login, no headless-browser scraping.

## 1. Results

| Source | Search page (HTTP) | robots.txt | Terms of service | Verdict |
| :--- | :--- | :--- | :--- | :--- |
| **Google Shopping** (`google.com/search?tbm=shop`) | 200, but the response is a redirect/consent-style page with no product data | `User-agent: *` group contains `Disallow: /search` (file read on 2026-12-03). The `/search` path is what Shopping results are served from. | Current Google Terms prohibit using automated means to access content in violation of robots.txt. | **No-go for any automated extraction.** Handoff link only. |
| **ASOS** (`asos.com/search/?q=hat`) | Connection reset (HTTP/2 INTERNAL_ERROR) from a non-browser client. Consistent with edge bot protection. | Not readable (request timed out in both direct and WebFetch attempts). | US and AU T&Cs (read from search excerpts, full page not retrieved) prohibit using any scraper, robot, spider or automated mechanism, and prohibit commercial screen scraping without a licence. | **No-go for extraction.** Handoff link only. Full UK terms still to be read by the owner. |
| **Zalando** (`zalando.de/katalog/?q=hut`) | 403 with an Akamai-branded block page (165 KB HTML, not a listing) | Readable. `/katalog` is **not** disallowed. Disallowed: `/cart/*`, `/myaccount/*`, `/api/*` (with `/api/navigation` allowed), `/checkout/partner/*`, `/assistant`, `/reco-catalog/`, and others. | Consumer Terms of Use not retrieved. Search gave secondary sources saying they restrict automated access; no primary quote found. | **No-go for automated extraction** (bot-protected for non-browser clients, consumer ToS unverified). Handoff link only. |

## 2. Findings that change the design
1. **None of the three named sources can be scraped legitimately for a product grid.** Google Shopping is disallowed by robots and its terms. ASOS's terms prohibit it. Zalando blocks automated clients and its consumer terms are unverified.
2. **The "scrape the logged-out listing in the user's own tab" option does not change this.** The restriction is on automated access to the site, whether the client is a script or a webview reading the DOM. Reading the DOM of a tab the user opened is still the same extraction, so it is excluded too.
3. **Merchant-authorised data is the only legitimate product feed path.** Affiliate networks (Awin, and FlexOffers or Rakuten for some merchants) distribute product feeds to approved publishers. Feed columns follow the Google product feed spec (`id`, `title`, `link`, `image_link`, `availability`, `price`, `sale_price`, `google_product_category`, and optional `brand`, `color`, `size` shown only in examples). Awin adds tracked deep links on top.
4. **Feed availability is unconfirmed per merchant.** Sources say ASOS runs on Awin/Rakuten/FlexOffers with product feeds, but no ASOS-owned page confirmed the feed. Zalando's publisher programmes are on Awin or FlexOffers, and the Awin listings found cover **Zalando Lounge** and **Privé by Zalando** (outlet and premium brands), not the main Zalando catalogue. Whether the main catalogue has a publisher feed is unknown.
5. **Affiliate tracking carries obligations:** disclosure on the tile, tracked links kept intact, and no cookie-stuffing.

## 3. Decision (SUPERSEDED on 2026-12-03 by [DECISION_v0.27_browser_render_capture.md](DECISION_v0.27_browser_render_capture.md))

The owner overruled D1 to D4, D6 and D8 below: capture is browser rendering, not bot extraction, and the product harness is provider-agnostic. The section is kept as the record of the original analysis.

Original decisions:
- **D1. No DOM or HTML extraction of any shopping site** (Google Shopping, ASOS, Zalando, or any other merchant) in v0.27. This is enforced in code: no shop adapter may issue requests or run tab scripts against a merchant search or listing page.
- **D2. Product grid is built only from merchant-authorised feeds**, ingested as files or URLs the owner configures. Feed adapter: Google product feed spec (see section 2.3). Required columns: `id`, `title`, `link`, `image_link`, `price`, `availability`. Optional: `sale_price`, `brand`, `color`, `size`. Rows missing a required column are dropped and counted.
- **D3. Handoff cards for the three named sources always ship**, independent of feed access. A handoff card is a store link: store name, a search link for the request, and "Open in tab". It shows **no prices, no product images, and no product titles** from the store, because those would be scraped data.
- **D4. Google Shopping is never a grid source.** It appears only as a handoff card.
- **D5. Affiliate links are tracked links from the feed.** Tiles carry a visible "Affiliate link" disclosure. Nothing is injected into links.
- **D6. Images are not fetched from merchant CDNs by the UI.** Feed `image_link` values are cached by the sidecar with no referrer header. If a feed image is missing, the tile uses a neutral placeholder.
- **D7. Feed credentials are stored in the sidecar vault**, like provider keys, and never in plain settings.

## 4. What the owner must do to get a real grid (not a builder task)
- Apply for publisher access on the relevant affiliate networks (Awin, Rakuten, FlexOffers) and obtain approval per merchant.
- Read the full UK and DE terms for each merchant before enabling its feed.
- Provide feed URLs or files for the feed adapter.

Until then, the grid runs on whatever feeds are configured (possibly none). The handoff cards still ship. The feature must not claim a consolidated store grid when only handoff cards exist.

## 5. Open items for re-verification
- ASOS UK terms (full text not retrieved).
- Zalando consumer Terms of Use (full text not retrieved).
- Whether ASOS and the main Zalando catalogue offer feeds to approved publishers.
- Awin `search_price` column: not in the Google-format spec, so it is not used.
