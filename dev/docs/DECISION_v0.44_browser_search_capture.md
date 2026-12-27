# Decision: Agent Web Search Reads the User's Search Engine in a Private Tab (v0.44)

- **Date:** 2026-12-27
- **Decided by:** the owner
- **Recorded by:** planning agent, with the risk assessment below so the decision is informed
- **Builds on:** [DECISION_v0.27_browser_render_capture.md](DECISION_v0.27_browser_render_capture.md) (guardrail model), [v0.41 plan](../plans/v0.41-browsing-history-autosuggest/v1.md) §2.5 (`search.engine` setting)
- **Plan:** [v0.44 v1](../plans/v0.44-browser-search-capture/v1.md)

## 1. Decision
The owner's question: Brave API key usage versus web usage, and how agent search can use the search engines the user already uses through web capture rather than only through an API.

1. **D1 order.** Agent web search renders the user's chosen search engine in a hidden browser tab and reads the results page first. When capture fails (challenge, consent wall, login wall, timeout, zero results), the configured search API (Brave or Kagi, when a key is set) is the fallback. The existing `ddgs` HTTP scraper stays as the last fallback. The chat shows which backend answered (`search_backend = browser:<engine>`).
2. **D2 engines.** Any engine the user picked in the v0.41 `search.engine` setting: DuckDuckGo (default), Google, Bing, Brave Search, Startpage, Ecosia, Kagi. With no choice, DuckDuckGo is used through its plain results page `html.duckduckgo.com/html/`. The owner accepts the terms of service risk recorded in section 2, as in v0.27, with the guardrails in section 3.
3. **D3 session.** The capture tab uses an ephemeral, cookie-free session for every engine (private, unpersonalized). Kagi needs the user's login, so it can opt in to the user's real webview session through the Settings toggle "Use my Kagi login for agent search" (default off). Without the toggle, Kagi capture is skipped and search falls through to the Kagi API key, then `ddgs`. Ephemeral (private) chats and guest sessions never use the real session, whatever the toggle says.

## 2. Risk assessment (recorded, accepted by the owner)
Rules below are summarised, not legal advice. robots.txt rules were checked on 2026-12-27 for `User-agent: *`; terms were read from public summaries and excerpts, not in full.

| Engine (results page) | robots.txt rule for result pages | Terms exposure | Typical challenge or consent behaviour |
| :--- | :--- | :--- | :--- |
| DuckDuckGo (`html.duckduckgo.com/html/`) | Allowed: `/html/` is not disallowed | Terms ask users not to use automated means in ways that harm the service; low exposure at one page per query | Anomaly modal ("unusual traffic") with a challenge form |
| Google (`www.google.com/search`) | `Disallow: /search` | Terms prohibit automated access that violates machine-readable instructions such as robots.txt. Highest residual risk, as in v0.27 | `/sorry/` page with reCAPTCHA; EU consent interstitial on `consent.google.com` ("Before you continue") |
| Bing (`www.bing.com/search`) | `Disallow: /search` | Microsoft services terms prohibit scraping and automated access to results | CAPTCHA (`#b_captcha`); a cookie banner that does not block results |
| Brave Search (`search.brave.com/search`) | `/search` disallowed | Terms restrict automated querying outside the paid API | Proof-of-work or CAPTCHA page |
| Startpage (`www.startpage.com/sp/search`) | `/sp/` disallowed (and `/do/`) | Terms restrict automated and bulk queries | `/sp/captcha` page |
| Ecosia (`www.ecosia.org/search`) | `/search` disallowed | Terms restrict automated access | Cloudflare challenge ("Verify you are human", turnstile) |
| Kagi (`kagi.com/search`) | Result pages allowed | Paid account; the user's own session, used only with the opt-in | Login wall (`/signin`) without a session |

**Why the private tab framing does not remove the risk:** the robots.txt rules and terms name the automated mechanism and the result pages, not the client. A hidden tab that a program reads is still automated access to those pages. The guardrails keep the volume to what one person asking one question would produce.

**Accepted by the owner** with these product guardrails, which are part of the decision.

## 3. Guardrails (binding)
These are product safety rules, not optional. Changing one requires a new decision in this file.
- **G1 Challenge stop.** If the results page shows a challenge, consent wall or login wall, capture stops for that engine for this query. No retry, no bypass, no alternate URL or mirror. Search falls through to the API (when a key is set), then `ddgs`, and that engine is backed off for 10 minutes. Wall markers (selectors, URL markers, page text) are data per engine plus generic markers (reCAPTCHA, hCaptcha, Cloudflare challenge, consent hosts, password fields).
  - A non-blocking cookie banner is not a wall: only listed wall markers stop capture, and banners are not listed.
  - Page-text markers ("unusual traffic", "verify you are human") apply only when zero results were extracted, so a result snippet about CAPTCHAs does not trigger G1.
- **G2 Active request only.** Capture runs only inside an agent turn that the user started (the per-turn search harness). No scheduler, watch, timer or background job renders a results page.
- **G3 Bounded.** One results page per query. Captures count against the harness's existing per-turn search budget (4 searches). Search never clicks result links; any later page read is a separate, existing tool call with its own budget.
- **G4 No interaction.** Satz never logs in, fills forms, accepts consent or terms, or solves CAPTCHAs in the capture tab. The injected script is read-only.
- **G5 Cache.** Results are cached in memory for 30 minutes per normalized query, engine and session mode. The cache is never written to disk and is not used by ephemeral chats.
- **G6 Rules are data.** Extraction rules (per-engine selectors plus a generic headline-anchor fallback) and wall markers live as data in `sidecar/satz_search_capture.py` (`ENGINE_RULES`, `GENERIC_RULE`). No engine-specific logic in ranking: the engine's own order is kept, and results enter the same pipeline as API results.
- **G7 Same scrubbing.** The query is scrubbed exactly as for API search (`scrub_pii_for_external_query`, then the search rewrite) before it leaves the device.
- **G8 Invisible.** The capture webview is hidden and offscreen, is never added to the tab strip or history, never takes focus, and is closed after every capture, on success and on failure.

## 4. What is not decided here
- A full reading of each engine's terms: the owner may read them and tighten G1 to G8 at any time.
- Regional Google domains (`google.de` and others): v0.44 uses `www.google.com` only.
- A Settings switch that turns browser capture off entirely (today: choosing an API-only setup still tries capture first).
- Paging beyond the first results page.
- Session isolation nuance on Windows: InPrivate WebView2 instances in one environment can share an InPrivate session while any of them is alive, so two captures close together may share cookies. Each macOS capture uses a fresh `nonPersistentDataStore`.
