#!/usr/bin/env node
// v0.26 M7: Frontend fixture tests for shared email accordion, mail summary, news chat cards,
// sandbox/remote-image/no-OG invariants, escaping, CSS token rules, and zero em/en dashes.
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";
import * as esbuild from "esbuild";

const ROOT = path.resolve(import.meta.dirname, "..");
const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "satz-chat-results-check-"));

try {
  const entryCode = `
    export {
      bindMailIframeInteractions,
      buildMailIframeSrcdoc,
      consumeRecentEmailLinkOpen,
      normalizeEmailLinkUrl,
      renderEmailAccordionHtml,
      resolveMailBodySource,
    } from ${JSON.stringify(path.join(ROOT, "src/mail.ts"))};
    export { renderNewsStoryCardHtml } from ${JSON.stringify(path.join(ROOT, "src/news.ts"))};
    export { bindChatThreadEvents, bindDeviceUnlockCardEvents, bindSettingsSectionLinkEvents, buildHoverPopoverPayload, formatCitationsInText, renderAnswerBlocks, renderMessageBlock, renderTaskCardBlock } from ${JSON.stringify(path.join(ROOT, "src/chat.ts"))};
    export { refreshDeviceAuth } from ${JSON.stringify(path.join(ROOT, "src/device_unlock.ts"))};
    export { isNewTabModClick, shouldActivateOnClick } from ${JSON.stringify(path.join(ROOT, "src/keys.ts"))};
    export { renderBigBarHtml } from ${JSON.stringify(path.join(ROOT, "src/start.ts"))};
    export { renderSiteFaviconHtml } from ${JSON.stringify(path.join(ROOT, "src/favicon.ts"))};
    export { getFaviconDisplaySrc, isEffectiveWebEnabledForConv, resolveLearnedRouteForPrompt, setChatAnswerBlocksEnabled, setChatArtifactsEnabled, state } from ${JSON.stringify(path.join(ROOT, "src/state.ts"))};
    export { EN_CATALOG } from ${JSON.stringify(path.join(ROOT, "src/i18n/catalog.ts"))};
  `;
  const bundleOut = path.join(tmpDir, "bundle.mjs");
  await esbuild.build({
    stdin: {
      contents: entryCode,
      resolveDir: ROOT,
      loader: "ts",
    },
    bundle: true,
    platform: "neutral",
    format: "esm",
    outfile: bundleOut,
    logLevel: "silent",
  });

  const mod = await import(pathToFileURL(bundleOut).href);
  const {
    bindMailIframeInteractions,
    buildMailIframeSrcdoc,
    consumeRecentEmailLinkOpen,
    normalizeEmailLinkUrl,
    renderEmailAccordionHtml,
    resolveMailBodySource,
    renderNewsStoryCardHtml,
    bindChatThreadEvents,
    bindDeviceUnlockCardEvents,
    bindSettingsSectionLinkEvents,
    refreshDeviceAuth,
    buildHoverPopoverPayload,
    formatCitationsInText,
    renderAnswerBlocks,
    renderMessageBlock,
    renderTaskCardBlock,
    isNewTabModClick,
    shouldActivateOnClick,
    renderBigBarHtml,
    getFaviconDisplaySrc,
    isEffectiveWebEnabledForConv,
    renderSiteFaviconHtml,
    resolveLearnedRouteForPrompt,
    setChatAnswerBlocksEnabled,
    setChatArtifactsEnabled,
    state,
    EN_CATALOG,
  } = mod;

  // 1. i18n copy check: zero em or en dashes anywhere in EN_CATALOG
  const badDashes = [];
  for (const [k, entry] of Object.entries(EN_CATALOG)) {
    const str = `${entry?.text ?? ""} ${entry?.one ?? ""}`;
    if (str.includes("\u2014") || str.includes("\u2013")) {
      badDashes.push(k);
    }
  }
  assert.deepEqual(badDashes, [], `Found em/en dash in catalog keys: ${badDashes.join(", ")}`);

  // 2. Shared accordion & iframe sandbox/height/remote-image invariants
  const xssRaw = `"><script>alert(1)</script><img src=x onfocus="alert(1)">`;
  const makeMailItem = (idx) => {
    const mid = `m-${idx}`;
    const allowRemote = idx === 2;
    state.mailMessageDetails[mid] = {
      id: mid,
      subject: idx === 1 ? `Subject ${xssRaw}` : `Project Update #${idx}`,
      from_name: idx === 1 ? `Sender ${xssRaw}` : `Sender ${idx}`,
      from_addr: `s${idx}@org.invalid`,
      to: [{ email: "owner@org.invalid" }],
      cc: [],
      date: 1796000000,
      label: "email",
      allow_remote_images: allowRemote,
      parts: {
        new: `Body text ${idx}`,
        quote: `Previous thread line ${idx}`,
      },
      attachments: [],
    };
    state.mailMessageHtml[mid] = {
      ok: true,
      message_id: mid,
      has_html: true,
      html: allowRemote
        ? `<p>Allowed <img src="https://img.example.invalid/logo.png"></p>`
        : `<p>Safe body <img data-blocked-src="https://tracker.invalid/px.png" alt="[blocked]"></p>`,
      blocked_remote_images: allowRemote ? 0 : 1,
      allow_remote_images: allowRemote,
      csp: "default-src 'none'; img-src data: cid:; style-src 'unsafe-inline'; font-src data:",
    };
    return {
      message_id: mid,
      source_id: `mail:${mid}`,
      thread_id: `thr-${idx}`,
      from_name: idx === 1 ? `Sender ${xssRaw}` : `Sender ${idx}`,
      from_addr: `s${idx}@org.invalid`,
      subject: idx === 1 ? `Subject ${xssRaw}` : `Project Update #${idx}`,
      snippet: idx === 1 ? `Snippet ${xssRaw}` : `Summary line for item ${idx}`,
      body_text: `Body text ${idx}`,
      quoted_text: `Previous thread line ${idx}`,
      date: 1796000000,
      label: "email",
      reason: "Action needed",
      has_html: true,
      allow_remote_images: allowRemote,
      attachments: [],
    };
  };

  state.expandedChatEmails = {};
  state.expandedChatMailShowAll = {};
  state.expandedMailQuotes = {};

  const sevenItems = Array.from({ length: 7 }, (_, i) => makeMailItem(i + 1));
  const acc5 = renderEmailAccordionHtml(sevenItems, {
    namespace: "chat:msg-search",
    initiallyExpanded: 5,
    showMoreButton: true,
  });

  const expandedBtns = acc5.match(/class="mail-acc-btn"[^>]*aria-expanded="true"/g) || [];
  const collapsedBtns = acc5.match(/class="mail-acc-btn"[^>]*aria-expanded="false"/g) || [];
  assert.equal(expandedBtns.length, 5, "initiallyExpanded=5 should expand first 5 rows");
  assert.equal(collapsedBtns.length, 2, "initiallyExpanded=5 should collapse remaining 2 rows");
  assert.ok(acc5.includes("Show 2 more emails"), "Expected 'Show 2 more emails' button");

  // Matching aria-controls -> panel id
  for (const m of acc5.matchAll(/aria-controls="([^"]+)"/g)) {
    const pid = m[1];
    assert.ok(acc5.includes(`id="${pid}"`), `Missing region element for aria-controls=${pid}`);
  }

  // Exact sandbox="allow-same-origin" and referrerpolicy="no-referrer" on every iframe.email-frame
  const iframes = [...acc5.matchAll(/<iframe\b([^>]*)class="email-frame"([^>]*)>/g)];
  assert.equal(iframes.length, 5, "Only expanded rows render iframe.email-frame initially");
  for (const m of iframes) {
    const attrs = `${m[1]} ${m[2]}`;
    const sb = attrs.match(/sandbox="([^"]*)"/);
    assert.ok(sb, "iframe.email-frame missing sandbox attribute");
    assert.equal(sb[1], "allow-same-origin", `Unexpected sandbox tokens: ${sb[1]}`);
    assert.ok(attrs.includes('referrerpolicy="no-referrer"'), "Missing referrerpolicy=no-referrer");
  }

  // XSS check in accordion header
  assert.ok(!acc5.toLowerCase().includes("<script"), "Unescaped <script> found in accordion output");
  assert.ok(!acc5.includes('onfocus="alert(1)"'), "Unescaped event handler in accordion output");

  // Shared srcdoc remote image & script guard
  const srcdocBlocked = buildMailIframeSrcdoc(
    `<p>Hello</p><img data-blocked-src="https://tracker.invalid/px.png" alt="px">`,
    "Hello",
    "default-src 'none'; img-src data: cid:; style-src 'unsafe-inline'; font-src data:"
  );
  assert.ok(
    !/(?:^|[\s<])src\s*=\s*["']https:\/\/tracker\.invalid\/px\.png["']/i.test(srcdocBlocked),
    "Blocked image must not emit src="
  );
  assert.ok(!srcdocBlocked.includes("<script"), "No scripts allowed in email srcdoc");

  const srcdocAllowed = buildMailIframeSrcdoc(
    `<p>Hello <img src="https://cdn.example.invalid/pic.png"></p>`,
    "Hello",
    "default-src 'none'; img-src data: cid: https: http:; style-src 'unsafe-inline'; font-src data:"
  );
  assert.ok(srcdocAllowed.includes('src="https://cdn.example.invalid/pic.png"'), "Per-sender allowed remote image should render when allowed");

  // CSS assertions (height cap 480px and zero raw hex in new rules)
  const componentsCss = fs.readFileSync(path.join(ROOT, "src/design-system/components.css"), "utf8");
  assert.ok(
    /\.mail-acc-body\s+\.email-frame\s*\{[^}]*max-height:\s*480px/.test(componentsCss),
    "Missing .mail-acc-body .email-frame max-height: 480px rule"
  );
  const v026CssStart = componentsCss.indexOf(".mail-acc-list");
  assert.ok(v026CssStart !== -1, "Missing .mail-acc-list CSS block");
  const v026CssTail = componentsCss.slice(v026CssStart);
  assert.equal(
    /#[0-9a-fA-F]{3,8}\b/.test(v026CssTail),
    false,
    "Raw hex color found inside v0.26 CSS rules; tokens.css vars only"
  );

  // Verify shared imports and legacy removal
  const chatTs = fs.readFileSync(path.join(ROOT, "src/chat.ts"), "utf8");
  const mailTs = fs.readFileSync(path.join(ROOT, "src/mail.ts"), "utf8");
  assert.ok(!chatTs.includes("renderChatEmailCardsHtml"), "Legacy renderChatEmailCardsHtml must remain removed");
  assert.ok(chatTs.includes("renderEmailAccordionHtml"), "chat.ts must import renderEmailAccordionHtml");
  assert.ok(chatTs.includes("renderNewsStoryCardHtml"), "chat.ts must import renderNewsStoryCardHtml");
  assert.ok(mailTs.includes("renderEmailAccordionHtml(items"), "Inbox reading pane must reuse renderEmailAccordionHtml");

  // 3. Zero-hit Mail search renderMessageBlock (no triage fallback, no preview-grid)
  state.activeDetail = {
    conversation: { id: "conv-mail", title: "Mail", origin: "mail", model: "planck (reader)", web_enabled: false, mail_enabled: true, created_at: "0", updated_at: "0" },
    messages: [],
    tabs: [],
    sources: [],
  };
  state.messageResultShape["msg-nomatch"] = {
    kind: "mail_messages",
    items: [],
    query: "missing",
    window_days: 7,
    no_match: true,
    total_available: 0,
  };
  const noMatchHtml = renderMessageBlock(
    "msg-nomatch",
    "assistant",
    "No matching emails in the last 7 days.",
    "planck (reader)",
    "[]",
    [{ url: "https://evil.invalid", title: "Bad" }],
    [],
    [],
    0,
    0,
    [{ title: "Should Be Suppressed", image_url: "https://evil.invalid/og.png", page_url: "https://evil.invalid" }],
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    state.messageResultShape["msg-nomatch"]
  );
  assert.ok(noMatchHtml.includes("No matching emails in the last 7 days."));
  assert.ok(!noMatchHtml.includes("preview-grid"), "Mail must never emit preview-grid");
  assert.ok(!noMatchHtml.includes("evil.invalid/og.png"), "Mail must never emit findings OG images");

  // 4. Mail summary renderMessageBlock (bullet text visible, email cards collapsed by default, opt-in expanded checks, empty case, escaping)
  const itemM1 = makeMailItem(1);
  const itemM1DupSender = { ...makeMailItem(2), from_name: itemM1.from_name, from_addr: itemM1.from_addr };
  state.messageResultShape["msg-sum"] = {
    kind: "mail_summary",
    window_days: 7,
    window: { days: 7, label: "3 to 9 May" },
    counts: { total_in_window: 5, candidates: 2, hidden_promotions: 1, topics: 1 },
    topics: [
      {
        title: `Lease ${xssRaw}`,
        cue: "deadline",
        message_ids: ["m-1", "m-2"],
        sentences: [{ text: `Sign by Friday ${xssRaw}`, message_ids: ["m-1"] }],
      },
    ],
    messages: [itemM1, itemM1DupSender],
    hidden_promotions: [{ message_id: "p-1", subject: `50% off ${xssRaw}`, from_name: "Shop", reason: "promotion" }],
    why_these: "Selected human threads with action cues.",
  };
  const sumBulletText = "**Inbox summary (1 topic, 3 to 9 May, 1 promotion hidden):**\n\n- **Lease** (deadline): Sign by Friday [1]";
  const sumCollapsedHtml = renderMessageBlock(
    "msg-sum",
    "assistant",
    sumBulletText,
    "planck (reader)",
    JSON.stringify(["mail:m-1"]),
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    state.messageResultShape["msg-sum"]
  );
  assert.ok(sumCollapsedHtml.includes('<div class="msg-text">'), "Mail summary bullet response must remain visible when cards are collapsed");
  assert.ok(sumCollapsedHtml.includes("<strong>Lease</strong>"), "Mail summary bullet response must format bold headings");
  assert.ok(
    sumCollapsedHtml.includes('data-toggle-mail-summary="msg-sum"') &&
      sumCollapsedHtml.includes('aria-expanded="false"'),
    "Mail summary email cards must start collapsed by default with accessible toggle"
  );
  assert.ok(sumCollapsedHtml.includes("Email cards"), "Collapsed mail summary toggle must render 'Email cards' label");
  assert.equal((sumCollapsedHtml.match(/class="mail-sum-topic"/g) || []).length, 0, "Collapsed mail summary must render 0 topic cards");
  assert.equal((sumCollapsedHtml.match(/class="mail-acc-item/g) || []).length, 0, "Collapsed mail summary must render 0 email accordion rows");

  state.expandedMailSummaryCards["msg-sum"] = true;
  const sumHtml = renderMessageBlock(
    "msg-sum",
    "assistant",
    sumBulletText,
    "planck (reader)",
    JSON.stringify(["mail:m-1"]),
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    state.messageResultShape["msg-sum"]
  );
  assert.ok(sumHtml.includes('aria-expanded="true"'));
  assert.ok(sumHtml.includes("Topics to consider"));
  assert.ok(sumHtml.includes("Show hidden"));
  assert.ok(sumHtml.includes("Why these?"));
  assert.ok(sumHtml.includes('data-mail-focus-mid="m-1"'));
  assert.equal((sumHtml.match(/data-mail-focus-mid=/g) || []).length, 1, "Duplicate sender chips inside one summary topic must deduplicate");
  assert.ok(sumHtml.includes('aria-expanded="false"'), "Summary accordion rows must start collapsed");
  assert.ok(!sumHtml.toLowerCase().includes("<script"), "Summary must escape XSS in topics and promotions");
  delete state.expandedMailSummaryCards["msg-sum"];

  state.messageResultShape["msg-sum-empty"] = {
    kind: "mail_summary",
    window_days: 7,
    window: { days: 7, label: "3 to 9 May" },
    counts: { total_in_window: 2, candidates: 0, hidden_promotions: 2, topics: 0 },
    topics: [],
    messages: [],
    hidden_promotions: [{ message_id: "p-1", subject: "Promo", from_name: "Shop", reason: "promotion" }],
    empty_reason: "no_actionable_mail",
  };
  const emptySumHtml = renderMessageBlock(
    "msg-sum-empty",
    "assistant",
    "",
    "planck (reader)",
    "[]",
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    state.messageResultShape["msg-sum-empty"]
  );
  assert.ok(emptySumHtml.includes("Nothing needs action in the last 7 days."));

  // 5. News story cards in chat: zero OG images, shared card markup, cap at 6, Show more in News
  const makeStory = (idx) => ({
    cluster_id: `cl-${idx}`,
    headline: idx === 1 ? `Grid Upgrade ${xssRaw}` : `Grid Upgrade Story #${idx}`,
    summary_md: idx === 1 ? `- Bullet ${xssRaw}` : `- Output increases at site ${idx}`,
    language: "en",
    topic_tags: ["Energy"],
    independent_families: idx === 2 ? 1 : 2,
    collapsed_mirrors: 0,
    has_conflict: false,
    confidence10: 8.4,
    band: "high",
    updated_at: 1796000000,
    lead_image: `https://og.invalid/should-not-render-${idx}.jpg`,
    families: [
      { domain: "dw.com", url: `https://dw.com/s-${idx}`, trust_effective: 8.2, language: "en", category: "public" },
      ...(idx === 2 ? [] : [{ domain: "nature.com", url: `https://nature.com/s-${idx}`, trust_effective: 8.6, language: "en", category: "science" }]),
    ],
    articles: [
      {
        article_id: `art-${idx}`,
        title: `Grid Upgrade Story #${idx}`,
        url: `https://dw.com/s-${idx}`,
        domain: "dw.com",
        family: "dw",
        language: "en",
        trust_effective: 8.2,
        published_at: 1796000000,
      },
    ],
  });

  const singleChatCard = renderNewsStoryCardHtml(makeStory(1), { inChat: true });
  assert.ok(!singleChatCard.includes("story-thumb"), "inChat news card must never render .story-thumb");
  assert.ok(!singleChatCard.includes("og.invalid"), "inChat news card must never include lead_image URL");
  assert.ok(singleChatCard.includes("Open original"), "Missing Open original button");
  assert.ok(singleChatCard.includes("data-news-pin-story") && singleChatCard.includes("Pin story"), "Missing Pin/Follow story button");
  assert.ok(singleChatCard.includes("Perspectives"), "Missing Perspectives button");
  assert.ok(!singleChatCard.toLowerCase().includes("<script"), "News card must escape script in headline/summary");

  state.activeDetail = {
    conversation: { id: "conv-news", title: "News", origin: "news", model: "planck (reader)", web_enabled: true, mail_enabled: false, created_at: "0", updated_at: "0" },
    messages: [],
    tabs: [],
    sources: [],
  };
  const eightStories = Array.from({ length: 8 }, (_, i) => makeStory(i + 1));
  state.messageResultShape["msg-news-8"] = {
    kind: "news_stories",
    items: eightStories.map((s) => ({ cluster_id: s.cluster_id, source_id: `news:cluster:${s.cluster_id}` })),
    stories: eightStories,
    query: "grid upgrade",
    total_available: 8,
  };
  const newsChatHtml = renderMessageBlock(
    "msg-news-8",
    "assistant",
    "Latest updates [1].",
    "planck (reader)",
    JSON.stringify(["news:cluster:cl-1"]),
    [{ url: "https://og.invalid", title: "Bad" }],
    [],
    [],
    0,
    0,
    [{ title: "OG", image_url: "https://og.invalid/finding.jpg", page_url: "https://og.invalid" }],
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    state.messageResultShape["msg-news-8"]
  );
  const renderedCards = newsChatHtml.match(/<article class="story\b/g) || [];
  assert.equal(renderedCards.length, 0, "News chat must start with story cards collapsed by default");
  assert.ok(
    newsChatHtml.includes('data-toggle-news-stories="msg-news-8"') &&
      newsChatHtml.includes('aria-expanded="false"'),
    "Collapsed News chat must render accessible toggle button with aria-expanded=false"
  );
  assert.ok(newsChatHtml.includes('<span class="ct">6</span>'), "Collapsed News chat toggle must display capped story count (6)");
  assert.ok(!newsChatHtml.includes("Show more in News"), "Collapsed News chat must hide 'Show more in News' until expanded");
  assert.ok(!newsChatHtml.includes("preview-grid"), "News chat must never emit preview-grid");
  assert.ok(!newsChatHtml.includes("og.invalid/finding.jpg"), "News chat must never emit OG findings");

  // 7. v0.6.1: Web search defaults to enabled on the Start/Overlay search block, while Mail/Drives/Notes stay opt-in
  assert.equal(state.webSearchEnabled, true, "state.webSearchEnabled must default to true");
  const startBarHtml = renderBigBarHtml("start", [], 0);
  assert.match(startBarHtml, /id="start-web-toggle"[^>]*class="btn btn--secondary btn--s is-on"/, "Start web toggle must be on by default");
  assert.match(startBarHtml, /id="start-web-toggle"[^>]*aria-pressed="true"/, "Start web toggle aria-pressed must be true");
  const overlayBarHtml = renderBigBarHtml("overlay", [], 0);
  assert.match(overlayBarHtml, /id="overlay-web-toggle"[^>]*class="btn btn--secondary btn--s is-on"/, "Overlay web toggle must be on by default");
  assert.equal(isEffectiveWebEnabledForConv("conv-chat", "chat"), true, "General chat inherits default Web=true");
  assert.equal(isEffectiveWebEnabledForConv("conv-mail", "mail"), false, "Mail chat must not silently inherit Web=true");
  state.privateOriginWebEnabled["conv-mail"] = true;
  assert.equal(isEffectiveWebEnabledForConv("conv-mail", "mail"), true, "Explicit Web opt-in in Mail must work");
  state.privateOriginWebEnabled = {};

  // 8. v0.6.1: Referenced emails (e.g. 20 items) must be collapsed by default so the assistant answer stays visible
  const twentyItems = Array.from({ length: 20 }, (_, i) => makeMailItem(200 + i));
  const checkCollapsedRefs = (msgId, resultShape) => {
    delete state.expandedRefEmailLists[msgId];
    const collapsedHtml = renderMessageBlock(
      msgId,
      "assistant",
      "Here is the direct answer referencing 20 emails [1].",
      "planck (reader)",
      JSON.stringify(twentyItems.map((it) => it.source_id)),
      [],
      [],
      [],
      0,
      0,
      [],
      [],
      twentyItems,
      undefined,
      undefined,
      undefined,
      undefined,
      undefined,
      resultShape
    );
    assert.ok(collapsedHtml.includes("Here is the direct answer referencing 20 emails"), "Response body must render");
    assert.ok(collapsedHtml.includes(`data-toggle-ref-emails="${msgId}"`), "Must render collapsible toggle button");
    assert.match(
      collapsedHtml,
      new RegExp(`data-toggle-ref-emails="${msgId}"[^>]*aria-expanded="false"`),
      "Referenced emails toggle must start collapsed (aria-expanded=false)"
    );
    assert.equal(
      (collapsedHtml.match(/class="mail-acc-item\b/g) || []).length,
      0,
      "Collapsed referenced emails must render 0 email rows until expanded"
    );
    assert.equal(
      (collapsedHtml.match(/<iframe class="email-frame"/g) || []).length,
      0,
      "Collapsed referenced emails must render 0 email iframes"
    );

    state.expandedRefEmailLists[msgId] = true;
    const expandedHtml = renderMessageBlock(
      msgId,
      "assistant",
      "Here is the direct answer referencing 20 emails [1].",
      "planck (reader)",
      JSON.stringify(twentyItems.map((it) => it.source_id)),
      [],
      [],
      [],
      0,
      0,
      [],
      [],
      twentyItems,
      undefined,
      undefined,
      undefined,
      undefined,
      undefined,
      resultShape
    );
    assert.match(
      expandedHtml,
      new RegExp(`data-toggle-ref-emails="${msgId}"[^>]*aria-expanded="true"`),
      "Expanded referenced emails toggle must set aria-expanded=true"
    );
    assert.equal(
      (expandedHtml.match(/class="mail-acc-item\b/g) || []).length,
      20,
      "Expanded referenced emails must render all 20 email rows"
    );
    assert.equal(
      (expandedHtml.match(/<iframe class="email-frame"/g) || []).length,
      0,
      "Expanded referenced emails must start each individual email collapsed (0 iframes)"
    );
    delete state.expandedRefEmailLists[msgId];
  };

  checkCollapsedRefs("msg-ref-20-shape", {
    kind: "mail_messages",
    items: twentyItems,
    window_days: 30,
  });
  checkCollapsedRefs("msg-ref-20-fallback", undefined);

  // 8. Expanded news chat story cards (opt-in via state.expandedNewsStoryLists) + inline bold+italic links
  state.expandedNewsStoryLists["msg-news-8"] = true;
  const expandedNewsChatHtml = renderMessageBlock(
    "msg-news-8",
    "assistant",
    "Top AI developments [1].",
    "gemma",
    null,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    state.messageResultShape["msg-news-8"]
  );
  const expandedNewsCards = expandedNewsChatHtml.match(/<article class="story\b/g) || [];
  assert.equal(expandedNewsCards.length, 6, "Expanded News chat must cap story cards at 6");
  assert.ok(
    expandedNewsChatHtml.includes('aria-expanded="true"') && expandedNewsChatHtml.includes("Show more in News"),
    "Expanded News chat must set aria-expanded=true and render 'Show more in News'"
  );
  assert.ok(!expandedNewsChatHtml.includes("preview-grid"), "Expanded News chat must never emit preview-grid");
  assert.ok(!expandedNewsChatHtml.includes("og.invalid/finding.jpg"), "Expanded News chat must never emit OG findings");
  delete state.expandedNewsStoryLists["msg-news-8"];

  const formattedBullet = formatCitationsInText(
    "- **[Six photography books selected by *Le Monde des livres*](https://example.org/lemonde)**",
    []
  );
  assert.ok(!formattedBullet.includes("**"), "Bold markdown around links containing single italics must not leave raw '**'");
  assert.ok(
    formattedBullet.includes('<strong><button type="button" class="link inline-page-link"'),
    "Bold markdown around an inline markdown link must wrap the inline-page-link button in <strong>"
  );

  // 9. Cmd/Ctrl+Click link open activation + chat link delegation
  assert.equal(
    isNewTabModClick({ metaKey: false, ctrlKey: false, altKey: false }),
    false,
    "Plain click must not count as modifier-new-tab click"
  );
  assert.equal(
    isNewTabModClick({ metaKey: true, ctrlKey: false, altKey: false }),
    true,
    "Cmd+Click must count as modifier-new-tab click"
  );
  assert.equal(
    isNewTabModClick({ metaKey: false, ctrlKey: true, altKey: false }),
    true,
    "Ctrl+Click must count as modifier-new-tab click"
  );
  assert.equal(
    isNewTabModClick({ metaKey: true, ctrlKey: false, altKey: true }),
    false,
    "Alt+Cmd+Click must not count as modifier-new-tab click"
  );
  assert.equal(
    shouldActivateOnClick({ metaKey: false, ctrlKey: false, altKey: false, shiftKey: false }),
    true,
    "Plain click must activate new tab in foreground"
  );
  assert.equal(
    shouldActivateOnClick({ metaKey: true, ctrlKey: false, altKey: false, shiftKey: false }),
    false,
    "Cmd+Click must open new tab in background"
  );
  assert.equal(
    shouldActivateOnClick({ metaKey: false, ctrlKey: true, altKey: false, shiftKey: false }),
    false,
    "Ctrl+Click must open new tab in background"
  );
  assert.equal(
    shouldActivateOnClick({ metaKey: true, ctrlKey: false, altKey: false, shiftKey: true }),
    true,
    "Shift+Cmd+Click must activate new tab in foreground"
  );

  const prevDoc = globalThis.document;
  const prevWin = globalThis.window;
  try {
    const noopTarget = () => ({ addEventListener() {}, removeEventListener() {} });
    globalThis.document = {
      addEventListener() {},
      removeEventListener() {},
      querySelectorAll() {
        return [];
      },
      getElementById() {
        return null;
      },
      body: noopTarget(),
    };
    globalThis.window = {
      addEventListener() {},
      removeEventListener() {},
    };

    const makeEl = (attrs = {}, extras = {}) => {
      const listeners = new Map();
      const attrMap = new Map(Object.entries(attrs));
      return {
        ...extras,
        classList: { contains: () => false },
        getAttribute(k) {
          return attrMap.has(k) ? attrMap.get(k) : null;
        },
        setAttribute(k, v) {
          attrMap.set(k, String(v));
        },
        addEventListener(type, fn) {
          if (!listeners.has(type)) listeners.set(type, []);
          listeners.get(type).push(fn);
        },
        closest() {
          return null;
        },
        querySelectorAll() {
          return [];
        },
        querySelector() {
          return null;
        },
        dispatch(type, evProps = {}) {
          const ev = {
            type,
            button: 0,
            metaKey: false,
            ctrlKey: false,
            altKey: false,
            shiftKey: false,
            defaultPrevented: false,
            stopped: false,
            preventDefault() {
              ev.defaultPrevented = true;
            },
            stopPropagation() {
              ev.stopped = true;
            },
            target: null,
            ...evProps,
          };
          for (const fn of listeners.get(type) ?? []) {
            fn(ev);
          }
          return ev;
        },
      };
    };

    const openTabBtn = makeEl({
      "data-open-tab-url": "https://example.org/card",
      "data-open-tab-title": "Card Title",
    });
    const citeBtn = makeEl({
      "data-citation-idx": "1",
      "data-citation-src": "https://example.org/cite",
    });
    const plainAnchor = makeEl(
      { href: "https://example.org/plain" },
      { href: "https://example.org/plain", textContent: "Plain Link", title: "" }
    );
    plainAnchor.closest = (sel) => (sel.includes("a[href]") ? plainAnchor : null);

    const container = makeEl({}, {});
    container.querySelectorAll = (sel) => {
      if (sel === "[data-open-tab-url]") return [openTabBtn];
      if (sel === "[data-citation-idx]") return [citeBtn];
      return [];
    };

    const openedTabs = [];
    const clickedCites = [];
    bindChatThreadEvents(
      container,
      {
        onOpenUrlAsTab: (url, title, activate = true) => {
          openedTabs.push({ url, title, activate });
        },
        onClickCitation: (idx, srcId) => {
          clickedCites.push({ idx, srcId });
        },
      },
      { activeConvId: "conv-test", getSources: () => [], getMessages: () => [] }
    );

    openTabBtn.dispatch("click", { metaKey: false, ctrlKey: false });
    openTabBtn.dispatch("click", { metaKey: true, ctrlKey: false });
    openTabBtn.dispatch("click", { metaKey: false, ctrlKey: true });
    openTabBtn.dispatch("click", { metaKey: true, shiftKey: true });
    openTabBtn.dispatch("auxclick", { button: 1 });
    assert.deepEqual(openedTabs, [
      { url: "https://example.org/card", title: "Card Title", activate: true },
      { url: "https://example.org/card", title: "Card Title", activate: false },
      { url: "https://example.org/card", title: "Card Title", activate: false },
      { url: "https://example.org/card", title: "Card Title", activate: true },
      { url: "https://example.org/card", title: "Card Title", activate: false },
    ]);

    openedTabs.length = 0;
    const modCiteEv = citeBtn.dispatch("click", { metaKey: true });
    assert.equal(modCiteEv.defaultPrevented, true, "Cmd+Click on citation must prevent default");
    assert.equal(clickedCites.length, 0, "Cmd+Click on citation must open source tab, not focus rail");
    assert.deepEqual(openedTabs, [
      { url: "https://example.org/cite", title: "example.org", activate: false },
    ]);
    citeBtn.dispatch("click", { metaKey: false, ctrlKey: false });
    assert.deepEqual(clickedCites, [{ idx: 1, srcId: "https://example.org/cite" }]);

    openedTabs.length = 0;
    const modAnchorEv = container.dispatch("click", { target: plainAnchor, metaKey: true });
    const plainAnchorEv = container.dispatch("click", { target: plainAnchor, metaKey: false });
    assert.equal(modAnchorEv.defaultPrevented, true, "Cmd+Click on plain anchor must prevent default");
    assert.equal(plainAnchorEv.defaultPrevented, true, "Plain click on chat anchor must open tab safely");
    assert.deepEqual(openedTabs, [
      { url: "https://example.org/plain", title: "Plain Link", activate: false },
      { url: "https://example.org/plain", title: "Plain Link", activate: true },
    ]);
  } finally {
    globalThis.document = prevDoc;
    globalThis.window = prevWin;
  }

  // 10. Email response template in chat: CSS block typography + pre-wrap only for code/pre/raw/streaming + structured head/body separation + XSS guard
  assert.ok(
    /\.msg-bot\s+\.msg-text\s*\{[^}]*white-space:\s*normal/.test(componentsCss) &&
      /\.msg-bot\s+\.msg-text\.is-raw[\s\S]*\.msg-bot\s+\.msg-text\s+pre[\s\S]*white-space:\s*pre-wrap/.test(componentsCss),
    ".msg-bot .msg-text must use white-space: normal and restrict white-space: pre-wrap to code/pre/raw/streaming blocks"
  );
  assert.ok(
    /\.chat-email-head\s*\{[^}]*border-bottom:\s*1px\s+solid\s+var\(--line\)/.test(componentsCss),
    ".chat-email-head must separate email metadata from body with var(--line)"
  );

  const multiLineEmailMd = [
    "Here is the email from Alex Meyer [1]:",
    "",
    "---",
    "**From:** Alex Meyer <alex.meyer@example.org>",
    "**To:** Samira Lind <samira.lind@example.org>",
    "**Date:** 2026-12-15 15:00 UTC",
    "**Subject:** Quarterly plan and values ahead of Friday's call",
    "",
    "**Key Points:**",
    "- **Focus:** Active retention targets [1]",
    "- **Prep:** Read the [Quarterly paper](https://example.org/paper)",
    "---",
    "",
    "Let me know if you want to reply.",
  ].join("\n");
  const emailMsgHtml = renderMessageBlock(
    "msg-email-tpl",
    "assistant",
    multiLineEmailMd,
    "mistral:mistral-medium-latest (cloud)",
    JSON.stringify(["mail:m-1"])
  );
  assert.ok(emailMsgHtml.includes('<div class="chat-email-reply">'), "Assistant email reply must render .chat-email-reply");
  assert.ok(emailMsgHtml.includes('<div class="chat-email-head">'), "Assistant email reply must render .chat-email-head");
  assert.ok(emailMsgHtml.includes('<div class="chat-email-subj">Quarterly plan and values ahead of Friday&#39;s call</div>') || emailMsgHtml.includes('<div class="chat-email-subj">Quarterly plan and values ahead of Friday\'s call</div>'), "Subject must render in .chat-email-subj");
  assert.ok(emailMsgHtml.includes('<span class="chat-email-k">From</span>') && emailMsgHtml.includes('Alex Meyer &lt;<span class="muted">alex.meyer@example.org</span>&gt;'), "From metadata must render in .chat-email-meta");
  assert.ok(emailMsgHtml.includes('<span class="chat-email-k">To</span>') && emailMsgHtml.includes('Samira Lind &lt;<span class="muted">samira.lind@example.org</span>&gt;'), "To metadata must render in .chat-email-meta");
  assert.ok(emailMsgHtml.includes('<span class="chat-email-k">Date</span>') && emailMsgHtml.includes("2026-12-15 15:00 UTC"), "Date metadata must render in .chat-email-meta");
  assert.ok(emailMsgHtml.includes('<div class="chat-email-body">'), "Body must render in separated .chat-email-body");
  assert.ok(emailMsgHtml.includes('<div class="chat-email-sec">Key Points:</div>'), "Section heading must render cleanly inside email body");
  assert.ok(emailMsgHtml.includes("<ul><li><strong>Focus:</strong> Active retention targets "), "Bullet items must render inside <ul> in email body");
  assert.ok(emailMsgHtml.includes('data-citation-idx="1"'), "Inline citation button inside email body must stay interactive");
  assert.ok(emailMsgHtml.includes('data-open-tab-url="https://example.org/paper"'), "Inline paper link inside email body must stay interactive");
  assert.ok(!emailMsgHtml.includes(">---<") && !emailMsgHtml.includes("\n---\n"), "Fence delimiters around email block must be stripped");
  assert.ok(emailMsgHtml.includes("Here is the email from Alex Meyer") && emailMsgHtml.includes("Let me know if you want to reply."), "Intro and closing commentary must remain outside the email card");

  const collapsedEmailMd = `Intro [1]: --- **From:** Alex Meyer ${xssRaw} <alex.meyer@example.org> **Subject:** Quarterly Plan ${xssRaw} **Key Points:** - **First:** Item 1 ${xssRaw} - **Second:** Item 2 ---`;
  const collapsedEmailHtml = formatCitationsInText(collapsedEmailMd, ["mail:m-1"]);
  assert.ok(collapsedEmailHtml.includes('<div class="chat-email-reply">'), "Flattened inline email block must still parse into .chat-email-reply");
  assert.ok(collapsedEmailHtml.includes('<div class="chat-email-head">') && collapsedEmailHtml.includes('<div class="chat-email-body">'), "Flattened email block must separate header from body");
  assert.ok(!collapsedEmailHtml.toLowerCase().includes("<script"), "Email reply template must escape <script> payloads");
  assert.ok(!collapsedEmailHtml.includes('onfocus="alert(1)"'), "Email reply template must escape event handlers");

  const userEmailMsgHtml = renderMessageBlock(
    "msg-user-email-raw",
    "user",
    "From: Alex Meyer <alex.meyer@example.org>\nSubject: Test\n\nBody"
  );
  assert.ok(!userEmailMsgHtml.includes("chat-email-reply"), "User message bubbles must not rewrite user text into assistant email cards");

  const plainProseHtml = formatCitationsInText("From the meeting today, here are the notes:\n- Action 1\n- Action 2", []);
  assert.ok(!plainProseHtml.includes("chat-email-reply"), "Non-email prose must not trigger .chat-email-reply");

  // 11. Email card iframe link interception: target= strip, embedded whitespace URLs, pre-load about:blank guard, and dedupe
  const strippedSrcdoc = buildMailIframeSrcdoc(
    `<p><a href="https://docs.example.org/paper" target="_blank">Paper</a></p>`,
    "Paper",
    "default-src 'none'; img-src data: cid:; style-src 'unsafe-inline'; font-src data:"
  );
  assert.ok(!/\btarget\s*=\s*["']?_blank/i.test(strippedSrcdoc), "buildMailIframeSrcdoc must strip target=_blank from email anchors");
  assert.ok(strippedSrcdoc.includes('href="https://docs.example.org/paper"'), "buildMailIframeSrcdoc must keep sanitized link href");
  assert.equal(
    normalizeEmailLinkUrl("https://docs.example.org/\npath\t?a=1"),
    "https://docs.example.org/path?a=1",
    "normalizeEmailLinkUrl must strip embedded MIME newlines/tabs"
  );

  // Verify bindMailIframeInteractions does not mark pre-load about:blank Document before srcdoc load
  const iframeListeners = {};
  const loadedDocListeners = {};
  let removedTargetAttr = false;
  const fakeAnchor = {
    attrs: new Map([
      ["href", "https://docs.example.org/dna"],
      ["target", "_blank"],
    ]),
    style: {},
    textContent: "DNA values paper",
    hasAttribute(k) { return this.attrs.has(k); },
    removeAttribute(k) {
      if (k === "target") removedTargetAttr = true;
      this.attrs.delete(k);
    },
    getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null; },
    setAttribute(k, v) { this.attrs.set(k, String(v)); },
    querySelector() { return null; },
    closest(sel) { return sel.includes("a[href]") ? fakeAnchor : null; },
  };
  const sharedDoc = {
    URL: "about:blank",
    baseURI: "about:blank",
    readyState: "complete",
    documentElement: {},
    body: { childNodes: [] },
    querySelectorAll(sel) { return this.URL === "about:srcdoc" && sel.includes("a[href]") ? [fakeAnchor] : []; },
    addEventListener(type, fn) {
      if (!loadedDocListeners[type]) loadedDocListeners[type] = [];
      loadedDocListeners[type].push(fn);
    },
  };
  const fakeIframe = {
    contentDocument: sharedDoc,
    hasAttribute(k) { return k === "srcdoc"; },
    addEventListener(type, fn) {
      if (!iframeListeners[type]) iframeListeners[type] = [];
      iframeListeners[type].push(fn);
    },
  };
  const hostEl = {
    querySelectorAll(sel) { return sel === "iframe.email-frame" ? [fakeIframe] : []; },
  };
  const openedIframeLinks = [];
  bindMailIframeInteractions(hostEl, {
    onOpenUrl: (url, title, activate) => openedIframeLinks.push({ url, title, activate }),
  });
  assert.equal((loadedDocListeners.click || []).length, 0, "Pre-load about:blank srcdoc document must not be bound prematurely");

  // Simulate WKWebView/Blink reusing document wrapper when srcdoc commits and fires load
  sharedDoc.URL = "about:srcdoc";
  sharedDoc.baseURI = "about:srcdoc";
  sharedDoc.body = { childNodes: [fakeAnchor] };
  for (const fn of iframeListeners.load || []) fn();
  assert.equal(removedTargetAttr, true, "annotateAnchors on loaded srcdoc must remove target=_blank");
  assert.equal((loadedDocListeners.click || []).length, 1, "Loaded srcdoc document must bind click listener even when Document identity matches pre-load doc");

  let prevented = false;
  for (const fn of loadedDocListeners.click || []) {
    fn({
      type: "click",
      button: 0,
      metaKey: false,
      ctrlKey: false,
      altKey: false,
      shiftKey: false,
      target: { nodeType: 3, parentElement: fakeAnchor }, // Also verifies Text-node ev.target fallback
      preventDefault() { prevented = true; },
      stopPropagation() {},
    });
  }
  assert.equal(prevented, true, "Click on anchor inside email-frame must preventDefault");
  assert.deepEqual(openedIframeLinks, [
    { url: "https://docs.example.org/dna", title: "DNA values paper", activate: true },
  ]);
  assert.equal(consumeRecentEmailLinkOpen("https://docs.example.org/dna"), true, "Recent click must dedupe fallback native navigation event");
  assert.equal(consumeRecentEmailLinkOpen("https://docs.example.org/dna"), false, "Consumed dedupe entry must clear");

  // 11b. M5 Mail links: data-body-source, plain-fallback anchor text linking, and Links in this email list
  assert.equal(resolveMailBodySource({ showOriginal: false, hasTranslatedHtml: true, hasHtml: true }), "translated");
  assert.equal(resolveMailBodySource({ showOriginal: true, hasTranslatedHtml: true, hasHtml: true }), "html");
  assert.equal(resolveMailBodySource({ showOriginal: false, hasTranslatedHtml: false, hasHtml: false }), "plain");

  const plainWithExtractedLinks = buildMailIframeSrcdoc(
    undefined,
    "Please Click here to confirm your time off or check https://calendar.example/2026.",
    "default-src 'none'; img-src data: cid:; style-src 'unsafe-inline'; font-src data:",
    [
      { text: "Click here", href: "https://portal.example/action" },
      { text: "View Policy <script>x()</script>", href: "https://portal.example/policy" },
      { text: "Bad JS", href: "javascript:alert(1)" },
    ]
  );
  assert.ok(
    plainWithExtractedLinks.includes('<a href="https://portal.example/action" rel="noopener noreferrer">Click here</a>'),
    "Plain fallback turns first occurrence of matching anchor text into a clickable link"
  );
  assert.ok(
    plainWithExtractedLinks.includes('<a href="https://calendar.example/2026" rel="noopener noreferrer">https://calendar.example/2026</a>'),
    "Bare URLs still linkify in plain fallback"
  );
  assert.ok(
    plainWithExtractedLinks.includes("Links in this email") &&
      plainWithExtractedLinks.includes('<a href="https://portal.example/policy" rel="noopener noreferrer">View Policy &lt;script&gt;x()&lt;/script&gt;</a>'),
    "Unmatched anchors render escaped inside Links in this email list"
  );
  assert.ok(!plainWithExtractedLinks.includes("javascript:"), "Unsafe link schemes filtered out of plain fallback");

  const prevMailHtml = state.mailMessageHtml["m-plain-1"];
  delete state.mailMessageHtml["m-plain-1"];
  const accPlainHtml = renderEmailAccordionHtml(
    [
      {
        message_id: "m-plain-1",
        subject: "Action Notice",
        from_name: "HR Portal",
        from_addr: "no-reply@portal.example",
        body_text: "Open Request Portal to review.",
        has_html: false,
      },
    ],
    { initiallyExpanded: 1, namespace: "m5-test" }
  );
  assert.ok(accPlainHtml.includes('data-body-source="plain"'), "Accordion sets data-body-source=plain when HTML is absent");
  state.mailMessageHtml["m-plain-1"] = {
    html: '<p>Open <a href="https://portal.example/req">Request Portal</a></p>',
    csp: "default-src 'none'; img-src data: cid:; style-src 'unsafe-inline'; font-src data:",
  };
  const accHtmlMode = renderEmailAccordionHtml(
    [{ message_id: "m-plain-1", subject: "Action Notice", from_name: "HR Portal", from_addr: "no-reply@portal.example", has_html: true }],
    { initiallyExpanded: 1, namespace: "m5-test" }
  );
  assert.ok(accHtmlMode.includes('data-body-source="html"'), "Accordion sets data-body-source=html when stored HTML exists");
  if (prevMailHtml) state.mailMessageHtml["m-plain-1"] = prevMailHtml;
  else delete state.mailMessageHtml["m-plain-1"];

  // 12. Grounded-only previews & cache-only non-grounded favicons (P1.5)
  state.activeDetail = {
    conversation: { id: "conv-grounded", title: "Chat", origin: "chat", model: "planck3 (web)", web_enabled: true, mail_enabled: false, created_at: "0", updated_at: "0" },
    messages: [
      {
        id: "msg-g1",
        conversation_id: "conv-grounded",
        role: "assistant",
        content: "Grounded [Docs](https://docs.grounded.example/ref) [1] and ungrounded [Special Offer](https://ungrounded.example/offer?k=1) https://www.youtube.com/watch?v=99999999999",
        model: "planck3 (web)",
        source_ids_json: JSON.stringify(["src-g1"]),
        cited_sources: [{ url: "https://docs.grounded.example/ref", title: "Grounded Docs", domain: "docs.grounded.example", snippet: "Official ref" }],
        created_at: "0",
      },
    ],
    tabs: [],
    sources: [{ id: "src-g1", conversation_id: "conv-grounded", url: "https://docs.grounded.example/ref", title: "Grounded Docs", domain: "docs.grounded.example", in_context: true, added_at: "0", captured_at: "0", text_chars: 120 }],
  };
  const groundedHtml = renderMessageBlock(
    "msg-g1",
    "assistant",
    state.activeDetail.messages[0].content,
    "planck3 (web)",
    state.activeDetail.messages[0].source_ids_json,
    state.activeDetail.messages[0].cited_sources
  );
  assert.ok(groundedHtml.includes('(ungrounded.example)'), "Ungrounded markdown link must show destination host inline");
  assert.ok(groundedHtml.includes("https://docs.grounded.example/ref"), "Grounded link preview card must stay rendered");
  assert.ok(!groundedHtml.includes('data-open-tab-url="https://ungrounded.example/offer?k=1" class="card') && !groundedHtml.includes('<div class="preview-card-url" title="https://ungrounded.example'), "Ungrounded links must not emit preview cards");
  assert.ok(!groundedHtml.includes("i.ytimg.com/vi/99999999999"), "Ungrounded YouTube URLs must not emit pre-click thumbnail img requests");

  const makeHoverEl = (url) => ({
    hasAttribute(k) { return k === "data-open-tab-url"; },
    getAttribute(k) { return k === "data-open-tab-url" ? url : k === "data-open-tab-title" ? "Link" : null; },
    closest(sel) {
      if (sel === "[data-msg-id]") {
        return { getAttribute: (k) => (k === "data-msg-id" ? "msg-g1" : null) };
      }
      return null;
    },
  });
  const ungroundedHover = buildHoverPopoverPayload(makeHoverEl("https://ungrounded.example/offer?k=1"));
  assert.equal(ungroundedHover?.grounded, false);
  assert.equal(ungroundedHover?.loading, false);
  assert.equal(ungroundedHover?.snippet, "");
  assert.equal(ungroundedHover?.image_url, "");
  assert.equal(ungroundedHover?.domain, "ungrounded.example");

  const groundedHover = buildHoverPopoverPayload(makeHoverEl("https://docs.grounded.example/ref"));
  assert.equal(groundedHover?.grounded, true);
  assert.equal(groundedHover?.snippet, "Official ref");

  assert.equal(
    getFaviconDisplaySrc("https://uncached.example/p", "https://uncached.example/fav.png", { cacheOnly: true }),
    null,
    "cacheOnly favicon lookup must return null when no cached data icon exists"
  );
  state.siteFavicons["https://cached.example"] = "data:image/png;base64,AAAA";
  assert.equal(
    getFaviconDisplaySrc("https://cached.example/p", undefined, { cacheOnly: true }),
    "data:image/png;base64,AAAA",
    "cacheOnly favicon lookup must return locally cached data:image icon"
  );

  // 13. Privacy-preserving learned routing suggestions (P1.7)
  state.routingPolicy = {
    ok: true,
    total_signals: 4,
    ready_cloud_model: "openai:gpt-5.4 (cloud)",
    rules: [],
    by_query_type: {
      comparison_research: {
        query_type: "comparison_research",
        signal_count: 4,
        retries: 3,
        planck_switches: 1,
        flagged_citations: 0,
        errors: 0,
        successes: 0,
        recommended_model: "",
        escalated: false,
        auto_web: false,
        auto_mail: false,
        suggest_web: true,
        suggest_mail: false,
        suggest_model: "planck3 (web)",
        reason: "3x Retry, suggest Web context",
      },
    },
  };
  const learnedDec = resolveLearnedRouteForPrompt(
    "compare lithium vs sodium batteries",
    "gemma-4-e4b",
    false,
    false
  );
  assert.equal(learnedDec.model, "gemma-4-e4b");
  assert.equal(learnedDec.web_enabled, false);
  assert.equal(learnedDec.mail_enabled, false);
  assert.ok(
    (learnedDec.suggestions || []).some((s) => s.kind === "enable_web"),
    "Learned policy must suggest web rather than auto-enabling it"
  );
  state.lastPromptByConv["conv-grounded"] = "compare lithium vs sodium batteries";
  const suggestHtml = renderMessageBlock(
    "msg-g1",
    "assistant",
    "Here is a local comparison.",
    "gemma-4-e4b",
    null,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    learnedDec.suggestions
  );
  assert.ok(suggestHtml.includes("routing-suggestion-chip"), "Suggestion chip must render");
  assert.ok(suggestHtml.includes("Turn on web for questions like this?"), "Suggestion copy must match");

  // 14. Mailto unsubscribe confirm card renders full message (P1.9)
  const mailtoTaskHtml = renderTaskCardBlock({
    id: "task-unsub-mt",
    conversation_id: "conv-grounded",
    agent: "mail",
    goal: "Unsubscribe from Vendor",
    status: "waiting_confirm",
    started_at: 1700000000,
    stop_token: "stop-1",
    steps: [
      {
        id: "step-1",
        text: "Unsubscribe",
        kind: "send_gate",
        status: "waiting_confirm",
        ts: 1700000000,
        confirm_token: "tok-1",
        action_summary: "Send unsubscribe email",
        action_payload: {
          action_type: "mail_unsubscribe",
          preferred_method: "mailto",
          message_id: "msg-u1",
          mailto_from: "user@example.com",
          mailto_to: "leave@vendor.example",
          mailto_subject: "unsubscribe",
          mailto_body: "unsubscribe",
        },
      },
    ],
  });
  assert.ok(mailtoTaskHtml.includes("draft-msg-preview"), "Mailto unsubscribe confirm card must show message preview");
  assert.ok(mailtoTaskHtml.includes("leave@vendor.example"), "Mailto preview must show recipient");
  assert.ok(mailtoTaskHtml.includes("user@example.com"), "Mailto preview must show sender");
  assert.ok(mailtoTaskHtml.includes("unsubscribe"), "Mailto preview must show fixed subject and body");

  // 15. Markdown links execute before citation passes and remote images keep referrerpolicy="no-referrer"
  const trickyCiteLink = formatCitationsInText(
    "Read [Source doc](https://example.org/doc?ref=[1]) or [1](https://example.org/direct) and [1].",
    ["https://example.org/src1"]
  );
  assert.ok(!trickyCiteLink.includes('data-open-tab-url="https://example.org/doc?ref=<button'), "Citation markup must never be injected inside markdown link URLs");
  assert.ok(trickyCiteLink.includes('data-open-tab-url="https://example.org/doc?ref=[1]"'), "URL containing bracketed index must remain intact inside markdown link");
  assert.ok(trickyCiteLink.includes('data-open-tab-url="https://example.org/direct"') && trickyCiteLink.includes('>1 <span class="link-host">'), "Numeric markdown link labels must stay links rather than breaking into citations");
  assert.ok(trickyCiteLink.includes('data-citation-idx="1"'), "Standalone citation after markdown links still renders");

  setChatArtifactsEnabled(false);
  const findingMsgHtml = renderMessageBlock(
    "msg-finding-ref",
    "assistant",
    "Result [1]",
    "planck3 (web)",
    JSON.stringify(["https://shop.example/item"]),
    [],
    [],
    [],
    1,
    0,
    [
      { title: "Bottle", price: "EUR 12", image_url: "https://cdn.shop.example/pic.jpg", page_url: "https://shop.example/item" },
      { title: "Clip", price: "", image_url: "", page_url: "https://www.youtube.com/watch?v=dQw4w9WgXcQ" },
    ]
  );
  setChatArtifactsEnabled(true);
  assert.ok(
    findingMsgHtml.includes('src="https://cdn.shop.example/pic.jpg"') && findingMsgHtml.includes('referrerpolicy="no-referrer"'),
    "Finding card images must enforce referrerpolicy=no-referrer"
  );
  assert.ok(
    findingMsgHtml.includes("https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg"),
    "YouTube thumbnail card must render alongside no-referrer policy"
  );
  const favHtml = renderSiteFaviconHtml("https://example.org", "https://example.org/icon.png", "globe");
  assert.ok(favHtml.includes('referrerpolicy="no-referrer"'), "Favicon img must enforce referrerpolicy=no-referrer");

  // 16. v0.7.11 Settings chat device unlock card: live state (locked / off / on / unavailable) + deep link
  {
    const prevWinDu = globalThis.window;
    const prevProfile = state.knowledge.profile;
    const host = { available: true, enrolled: new Set() };
    globalThis.window = {
      __TAURI_INTERNALS__: {
        transformCallback: () => 1,
        async invoke(cmd, args) {
          if (cmd === "device_auth_status") {
            const pid = args?.profileId || "";
            return { available: host.available, kind: "touch_id", enrolled: Boolean(pid) && host.enrolled.has(pid), reason: "" };
          }
          return null;
        },
      },
    };
    try {
      const duCard = {
        id: "card_du1",
        kind: "device_unlock_card",
        title: "Set up Touch ID",
        subtitle: "Opens Settings > Profiles at Touch ID.",
        data: { profile_id: "prof-a", profile_name: "Ada <b>", open_device_unlock: true, needs_unlock: false, platform_hint: "touch_id" },
      };
      const renderDu = () =>
        renderMessageBlock("msg-du", "assistant", "Use the card below.", null, null, ...Array(12).fill(undefined), [duCard]);
      const duState = (html) => (html.match(/data-sc-du-state="([a-z]+)"/) || [])[1];

      state.knowledge.profile = { unlocked: false, active_profile: null, profiles: [] };
      await refreshDeviceAuth(["prof-a"]);
      const lockedHtml = renderDu();
      assert.equal(duState(lockedHtml), "locked", "Locked profile must render the locked device unlock state");
      assert.ok(lockedHtml.includes("Unlock Ada &lt;b&gt; first"), "Locked card names the profile (escaped)");
      assert.ok(/data-sc-open-device-unlock="prof-a"[^>]*disabled/.test(lockedHtml), "Deep link stays disabled until the profile is unlocked");

      state.knowledge.profile = { unlocked: true, active_profile: { id: "prof-a" }, profiles: [] };
      const offHtml = renderDu();
      assert.equal(duState(offHtml), "off", "Unlocked, not enrolled profile must render the setup state");
      assert.ok(offHtml.includes("Set up Touch ID"), "Setup title uses the platform label from deviceUnlockLabel()");
      assert.ok(!/data-sc-open-device-unlock="prof-a"[^>]*disabled/.test(offHtml), "Setup deep link is enabled");
      assert.ok(!/type="password"|data-device-unlock-pin/.test(offHtml), "Chat card never collects the PIN");

      host.enrolled.add("prof-a");
      await refreshDeviceAuth(["prof-a"]);
      const onHtml = renderDu();
      assert.equal(duState(onHtml), "on", "Enrolled profile must render the on state");
      assert.ok(onHtml.includes("Touch ID is on for Ada &lt;b&gt;") && onHtml.includes("Turn off"), "On state offers Turn off");

      host.available = false;
      host.enrolled.clear();
      await refreshDeviceAuth(["prof-a"]);
      assert.equal(duState(renderDu()), "unavailable", "No Touch ID / Windows Hello hardware renders the unavailable state");

      const duBtn = (() => {
        const listeners = [];
        return {
          getAttribute: (k) => (k === "data-sc-open-device-unlock" ? "prof-a" : null),
          addEventListener: (type, fn) => { if (type === "click") listeners.push(fn); },
          click: () => listeners.forEach((fn) => fn()),
        };
      })();
      const duContainer = { querySelectorAll: (sel) => (sel === "[data-sc-open-device-unlock]" ? [duBtn] : []) };
      const opened = [];
      bindDeviceUnlockCardEvents(duContainer, { onSettingsCardOpenDeviceUnlock: (pid) => opened.push(pid) });
      duBtn.click();
      assert.deepEqual(opened, ["prof-a"], "Device unlock card button deep-links to Settings > Profiles for its profile");
      for (const k of Object.keys(EN_CATALOG).filter((key) => key.startsWith("chat.sc_device_unlock_"))) {
        assert.ok(!/[—–]/.test(EN_CATALOG[k].text), `No em/en dash in ${k}`);
      }
    } finally {
      state.knowledge.profile = prevProfile;
      globalThis.window = prevWinDu;
    }
  }

  // 17. v0.7.11 Settings chat coverage: profile photo card states, shortcuts card, generic Settings deep link
  {
    const prevProfile = state.knowledge.profile;
    try {
      const phCard = {
        id: "card_ph1",
        kind: "profile_photo_card",
        title: "Add a profile photo",
        subtitle: "",
        data: { profile_id: "prof-a", profile_name: "Ada <b>", section: "profiles", scroll_target: "kb-profile-photo", has_photo: false, show_on_lock_screen: true },
      };
      const renderPh = () =>
        renderMessageBlock("msg-ph", "assistant", "Use the card below.", null, null, ...Array(12).fill(undefined), [phCard]);
      const phState = (html) => (html.match(/data-sc-photo-state="([a-z_]+)"/) || [])[1];

      state.knowledge.profile = { unlocked: false, active_profile: null, profiles: [] };
      const lockedPh = renderPh();
      assert.equal(phState(lockedPh), "locked", "Locked profile renders the locked photo state");
      assert.ok(lockedPh.includes("Unlock Ada &lt;b&gt; first"), "Locked photo card names the profile (escaped)");
      assert.ok(/data-sc-open-settings-target="kb-profile-photo"[^>]*disabled/.test(lockedPh), "Photo deep link disabled while locked");

      state.knowledge.profile = { unlocked: true, active_profile: { id: "prof-a" }, profiles: [{ id: "prof-a", name: "Ada", has_avatar: false, avatar_on_lock_screen: true }] };
      const noPh = renderPh();
      assert.equal(phState(noPh), "no_photo", "Unlocked profile without a photo renders the add state");
      assert.ok(noPh.includes("Add a photo") && !noPh.includes("Remove photo"), "No photo offers Add a photo only");
      assert.ok(!/type="file"|data:image/.test(noPh), "Chat photo card never uploads or embeds an image");

      state.knowledge.profile = { unlocked: true, active_profile: { id: "prof-a" }, profiles: [{ id: "prof-a", name: "Ada", has_avatar: true, avatar_on_lock_screen: false }] };
      const hasPh = renderPh();
      assert.equal(phState(hasPh), "has_photo", "Profile with a photo renders the change state");
      assert.ok(hasPh.includes("Change photo") && hasPh.includes("Remove photo"), "Photo set offers Change and Remove");
      assert.ok(hasPh.includes('data-sc-photo-lock="off"') && hasPh.includes("Hidden on lock screen"), "Lock screen toggle state comes from the live profile");

      const scCard = {
        id: "card_sc1",
        kind: "shortcuts_card",
        title: "Keyboard shortcuts",
        data: {
          shortcuts: [
            { id: "new_tab", label: "New tab", mac: "Cmd+T", win: "Ctrl+T" },
            { id: "new_note", label: "New note <i>", mac: "Cmd+Option+N", win: "Ctrl+Alt+N" },
          ],
          highlight: ["new_note"],
        },
      };
      const scHtml = renderMessageBlock("msg-sc", "assistant", "Here.", null, null, ...Array(12).fill(undefined), [scCard]);
      assert.ok(scHtml.indexOf('data-sc-shortcut="new_note"') < scHtml.indexOf('data-sc-shortcut="new_tab"'), "Matched shortcut is listed first");
      assert.ok(scHtml.includes("New note &lt;i&gt;"), "Shortcut labels are escaped");
      assert.ok(/Cmd\+Option\+N|Ctrl\+Alt\+N/.test(scHtml), "Shortcut keys render for the platform");

      const stCard = { id: "card_st1", kind: "settings_status_card", title: "Search engine", data: { section: "history", scroll_target: "kb-history-engine" } };
      const stHtml = renderMessageBlock("msg-st", "assistant", "Here.", null, null, ...Array(12).fill(undefined), [stCard]);
      assert.ok(stHtml.includes('data-sc-open-settings-target="kb-history-engine"') && stHtml.includes("Open in Settings"), "Status card with a scroll target offers Open in Settings");
      const badCard = { id: "card_st2", kind: "settings_status_card", title: "X", data: { section: "history", scroll_target: "x\" onclick=\"y" } };
      const badHtml = renderMessageBlock("msg-st2", "assistant", "Here.", null, null, ...Array(12).fill(undefined), [badCard]);
      assert.ok(!badHtml.includes("data-sc-open-settings-target"), "Invalid scroll target renders no deep link");

      const mkBtn = (attrs) => {
        const listeners = [];
        return {
          getAttribute: (k) => (k in attrs ? attrs[k] : null),
          addEventListener: (type, fn) => { if (type === "click") listeners.push(fn); },
          click: () => listeners.forEach((fn) => fn()),
        };
      };
      const okBtn = mkBtn({ "data-sc-open-settings-section": "profiles", "data-sc-open-settings-target": "kb-profile-photo" });
      const evilBtn = mkBtn({ "data-sc-open-settings-section": "profiles", "data-sc-open-settings-target": "kb-x, #y" });
      const links = [];
      bindSettingsSectionLinkEvents(
        { querySelectorAll: (sel) => (sel === "[data-sc-open-settings-target]" ? [okBtn, evilBtn] : []) },
        { onSettingsCardOpenSettingsSection: (section, target) => links.push([section, target]) }
      );
      okBtn.click();
      evilBtn.click();
      assert.deepEqual(links, [["profiles", "kb-profile-photo"]], "Deep link passes section + target; invalid selectors are dropped");
      for (const k of Object.keys(EN_CATALOG).filter((key) => key.startsWith("chat.sc_photo_") || key.startsWith("chat.sc_shortcuts_") || key === "chat.sc_open_settings_btn")) {
        assert.ok(!/[—–]/.test(EN_CATALOG[k].text), `No em/en dash in ${k}`);
      }
    } finally {
      state.knowledge.profile = prevProfile;
    }
  }

  // 20. M4 Chat answer blocks: paragraphs, lists, headings, code blocks, citations, links, tables, flag off fallback
  {
    const mdSample = [
      "## Key Findings",
      "",
      "First paragraph citing [1] and [Example](https://example.org/item) with <script>bad()</script>.",
      "",
      "- Bullet alpha [1]",
      "* Bullet beta [B1]",
      "",
      "1. First ordered item",
      "2. Second ordered item",
      "",
      "| Col A | Col B |",
      "| --- | --- |",
      "| Val 1 | Val 2 |",
      "",
      "```ts",
      "const x = 1;",
      "  const y = 2;",
      "```",
    ].join("\n");
    const renderedMsg = renderMessageBlock(
      "msg-m4-blocks",
      "assistant",
      mdSample,
      "planck3 (web)",
      JSON.stringify(["https://example.org/cite1"]),
      undefined,
      undefined,
      undefined,
      undefined,
      undefined,
      undefined,
      [{ id: "b1", slug: "topic-b1", name: "Topic B1" }]
    );
    assert.ok(renderedMsg.includes("<h4>Key Findings</h4>"), "## heading renders as <h4>");
    assert.ok(renderedMsg.includes("<p>First paragraph citing "), "Paragraph renders as <p>");
    assert.ok(renderedMsg.includes('data-citation-idx="1"'), "Citation chip preserved inside <p>");
    assert.ok(renderedMsg.includes('data-open-tab-url="https://example.org/item"'), "Link button preserved inside <p>");
    assert.ok(renderedMsg.includes("<ul><li>Bullet alpha "), "Unordered list renders as <ul><li>");
    assert.ok(renderedMsg.includes('data-brain-cite="B1"'), "Brain citation preserved inside <li>");
    assert.ok(renderedMsg.includes("<ol><li>First ordered item</li><li>Second ordered item</li></ol>"), "Ordered list renders as <ol>");
    assert.ok(renderedMsg.includes('<div class="table-wrap"><table class="table">'), "Markdown table preserved");
    assert.ok(renderedMsg.includes("<pre><code>const x = 1;\n  const y = 2;</code></pre>"), "Code block renders inside <pre><code>");
    assert.ok(!renderedMsg.includes("<script>"), "XSS payload remains escaped");
    assert.ok(renderedMsg.includes('<div class="msg-text">'), "Enabled mode does not set .is-raw");

    setChatAnswerBlocksEnabled(false);
    try {
      const rawMsg = renderMessageBlock("msg-m4-raw", "assistant", "## Key Findings\n\n- Bullet alpha", "planck3 (web)", "[]");
      assert.ok(rawMsg.includes('<div class="msg-text is-raw">') && rawMsg.includes("## Key Findings"), "Flag off keeps raw markdown + .is-raw class");
    } finally {
      setChatAnswerBlocksEnabled(true);
    }
  }

  console.log("chat_results_check: PASS (accordion, sandbox, remote images, mail summary, news cards collapsed+cap=6, inline bold+italic links, escaping, tokens/dashes, default web toggle, collapsed refs, cmd/ctrl+click new tab, email chat template, email iframe links, grounded previews, routing suggestions, mailto confirm card, link/citation order, device unlock card, profile photo + shortcuts cards, settings deep link, answer blocks)");
} finally {
  fs.rmSync(tmpDir, { recursive: true, force: true });
}
