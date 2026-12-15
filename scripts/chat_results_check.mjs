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
    export { buildMailIframeSrcdoc, renderEmailAccordionHtml } from ${JSON.stringify(path.join(ROOT, "src/mail.ts"))};
    export { renderNewsStoryCardHtml } from ${JSON.stringify(path.join(ROOT, "src/news.ts"))};
    export { bindChatThreadEvents, formatCitationsInText, renderMessageBlock } from ${JSON.stringify(path.join(ROOT, "src/chat.ts"))};
    export { isNewTabModClick, shouldActivateOnClick } from ${JSON.stringify(path.join(ROOT, "src/keys.ts"))};
    export { renderBigBarHtml } from ${JSON.stringify(path.join(ROOT, "src/start.ts"))};
    export { isEffectiveWebEnabledForConv, state } from ${JSON.stringify(path.join(ROOT, "src/state.ts"))};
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
    buildMailIframeSrcdoc,
    renderEmailAccordionHtml,
    renderNewsStoryCardHtml,
    bindChatThreadEvents,
    formatCitationsInText,
    renderMessageBlock,
    isNewTabModClick,
    shouldActivateOnClick,
    renderBigBarHtml,
    isEffectiveWebEnabledForConv,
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

  console.log("chat_results_check: PASS (accordion, sandbox, remote images, mail summary, news cards collapsed+cap=6, inline bold+italic links, escaping, tokens/dashes, default web toggle, collapsed refs, cmd/ctrl+click new tab)");
} finally {
  fs.rmSync(tmpDir, { recursive: true, force: true });
}
