#!/usr/bin/env node
// v0.50 M0: unit checks for the shared news article renderer (`src/news_article.ts`) and CSS/RTL contract:
//   1. HTML and <script>/<img> payloads in every ArticleDoc & ArticleRef field are escaped.
//   2. Refs are numbered sequentially by first appearance in rendered text (even if refs array order differs).
//   3. Unknown ref markers are dropped from output and counted in `data-art-dropped-refs`.
//   4. Sources list is collapsed by default (`hidden`, `aria-expanded="false"`, compact domain summary).
//   5. No raw `- ` bullet prefixes or `**` bold markers reach the rendered output.
//   6. No em dashes or en dashes appear in rendered UI copy.
//   7. Briefing (option B) and Timeline (option C) render from the exact same ArticleDoc.
//   8. `markdownToArticleDoc` converts bulleted overviews with `[n]` into paragraphs with refs.
//   9. RTL mode (`.art-rtl` class + `[dir="rtl"] .art-ref-pop` CSS rule) is present.
//  10. Lock-restore helpers normalize deprecated `"perspectives"` lane/tab IDs to Top stories.
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";
import * as esbuild from "esbuild";

const ROOT = path.resolve(import.meta.dirname, "..");
const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "satz-news-article-check-"));

globalThis.window = globalThis.window ?? globalThis;

try {
  const entryCode = `
    export * from ${JSON.stringify(path.join(ROOT, "src/news_article.ts"))};
  `;
  const bundleOut = path.join(tmpDir, "bundle.mjs");
  await esbuild.build({
    stdin: { contents: entryCode, resolveDir: ROOT, loader: "ts" },
    bundle: true,
    platform: "neutral",
    format: "esm",
    outfile: bundleOut,
    logLevel: "silent",
  });
  const m = await import(pathToFileURL(bundleOut).href);

  // ---------- 1. Escaping in every field + pop-over markup ----------
  const xssDoc = {
    kind: "article",
    eyebrow: '<script>alert("eyebrow")</script>',
    headline: '<img src=x onerror="alert(1)"> Headline',
    dek: 'Dek with <script>alert("dek")</script> payload',
    status: "developing",
    updated_label: '<svg onload="alert(2)"> Updated 10m ago',
    lede: 'Lede with <b>boldTag</b> and **real bold** and [[ref:u2]] <script>bad()</script>',
    sections: [
      {
        title: '<script>secTitle()</script>',
        time_label: '<img onerror="alert(3)"> 5m ago',
        paragraphs: [
          '- Leading bullet with **double stars** and unmatched ** tail and <script>para()</script> [[ref:u1]] [[ref:missing-id]]',
        ],
      },
    ],
    disagreements: 'Sources split <script>disagree()</script> [[ref:u2]]',
    refs: [
      {
        id: "u1",
        n: 1,
        title: '<script>ref1Title()</script>',
        domain: 'news.example<script>',
        ago: '1h<img src=x>',
        url: 'javascript:alert("xss")',
        article_id: 'a1"',
      },
      {
        id: "u2",
        n: 2,
        title: 'Safe Title & "Quotes"',
        domain: "example.org",
        ago: "5m ago",
        url: "https://example.org/story?x=1&y=2",
        article_id: "a2",
      },
    ],
  };

  const artHtml = m.renderArticleHtml(xssDoc, {
    metaParts: ['<script>meta()</script>'],
    instanceId: "t1",
  });
  assert.ok(!artHtml.includes("<script>"), "no raw <script> tag in output");
  assert.ok(!artHtml.includes("<svg "), "no raw <svg tag in output");
  assert.ok(!artHtml.includes("<img "), "no raw <img tag in output");
  assert.ok(!artHtml.includes("javascript:"), "javascript: URL is rejected");
  assert.ok(artHtml.includes("&lt;script&gt;alert(&quot;eyebrow&quot;)&lt;/script&gt;"));
  assert.ok(artHtml.includes("<strong>real bold</strong>"), "**bold** renders as <strong>");
  assert.ok(artHtml.includes("<strong>double stars</strong>"), "**double stars** renders as <strong>");
  assert.ok(!artHtml.includes("**"), "no raw ** reaches output");
  assert.ok(!/>[\s]*-\s+Leading bullet/.test(artHtml), "no raw leading '- ' reaches paragraph output");
  assert.ok(!/[–—]/.test(artHtml), "no em or en dashes in rendered UI copy");

  // ---------- 2 & 3. First-appearance ref numbering + dropping unknown refs ----------
  // `u2` appears in the lede first -> gets number 1! `u1` appears later -> gets number 2!
  assert.match(
    artHtml,
    /<sup class="art-ref"><button type="button" data-art-ref="u2" aria-describedby="t1-pop-1-u2">1<\/button>/,
    "first-appearing ref u2 is numbered 1"
  );
  assert.match(
    artHtml,
    /<sup class="art-ref"><button type="button" data-art-ref="u1" aria-describedby="t1-pop-2-u1">2<\/button>/,
    "second-appearing ref u1 is numbered 2"
  );
  // Third occurrence (u2 in disagreements) reuses number 1.
  assert.match(
    artHtml,
    /<div class="art-callout">.*?<button type="button" data-art-ref="u2" aria-describedby="t1-pop-3-u2">1<\/button>/s,
    "repeated ref u2 reuses number 1"
  );
  assert.ok(!artHtml.includes("missing-id"), "unknown ref id is dropped");
  assert.ok(artHtml.includes('data-art-dropped-refs="1"'), "dropped unknown ref count recorded");
  assert.ok(artHtml.includes("Open original") && artHtml.includes("Read here"), "pop-over includes Open original and Read here");

  // ---------- 4. Sources collapsed by default ----------
  assert.match(
    artHtml,
    /<button type="button" class="art-sources-toggle"[^>]*aria-expanded="false"/,
    "sources toggle has aria-expanded=false by default"
  );
  assert.match(
    artHtml,
    /<ol class="art-sources-list"[^>]*hidden>/,
    "sources list has hidden attribute by default"
  );
  // Ordered sources list starts with value="1" for u2, value="2" for u1.
  const idxU2 = artHtml.indexOf('data-art-source-id="u2"');
  const idxU1 = artHtml.indexOf('data-art-source-id="u1"');
  assert.ok(idxU2 > 0 && idxU1 > idxU2, "sources list follows first-appearance order");

  // Expanded sources state check
  const expandedHtml = m.renderArticleHtml(xssDoc, {
    sourcesExpanded: true,
    expandedSourceIds: ["u2"],
    sourceBodies: { u2: { text: 'Body <script>x()</script>\n\nSecond paragraph.' } },
  });
  assert.match(expandedHtml, /aria-expanded="true"/, "expanded sources sets aria-expanded=true");
  assert.ok(expandedHtml.includes("Body &lt;script&gt;x()&lt;/script&gt;"), "expanded source body escaped");

  // ---------- 7. Briefing (B) and Timeline (C) render from the same doc ----------
  const multiDoc = {
    kind: "article",
    headline: "Multi-source coverage update",
    dek: "Short deck explaining the update.",
    status: "settled",
    updated_label: "Updated 30m ago",
    lede: "Lead sentence citing first report [[ref:u10]].",
    sections: [
      {
        title: "Latest",
        time_label: "30m ago",
        paragraphs: ["Follow-up detail citing second report [[ref:u20]]."],
      },
      {
        title: "Background",
        time_label: "2h ago",
        paragraphs: ["Earlier report [[ref:u10]]."],
      },
    ],
    disagreements: "Outlets emphasize different causes [[ref:u20]].",
    refs: [
      { id: "u10", n: 1, title: "First title", domain: "one.example", ago: "2h", url: "https://one.example/1" },
      { id: "u20", n: 2, title: "Second title", domain: "two.example", ago: "30m", url: "https://two.example/2" },
    ],
  };

  const briefHtml = m.renderBriefingHtml(multiDoc);
  const tlHtml = m.renderTimelineHtml(multiDoc);
  assert.ok(briefHtml.includes('class="art art-brief"') && briefHtml.includes('class="art-brief-row"'), "B renders briefing rows");
  assert.ok(briefHtml.includes("Multi-source coverage update") && briefHtml.includes("Where sources disagree"));
  assert.ok(tlHtml.includes('class="art art-timeline"') && tlHtml.includes('class="art-tl"'), "C renders timeline rows");
  assert.ok(tlHtml.includes("<time>30m ago</time>") && tlHtml.includes("two.example"), "C shows time and source domain");
  assert.ok(!/[–—]/.test(briefHtml) && !/[–—]/.test(tlHtml), "no em/en dashes in briefing or timeline");

  // ---------- 8. markdownToArticleDoc ----------
  const legacyOverview = [
    "### Latest developments",
    "- Lawmakers criticized the operation [2] following earlier sanctions [1].",
    "- Allies called the situation volatile [1, 3].",
    "",
    "### Background",
    "Previous diplomatic talks stalled last month [99].",
  ].join("\n");
  const legacyRefs = [
    { id: "a1", n: 1, title: "Reuters piece", domain: "reuters.com", ago: "2h", url: "https://reuters.com/a1" },
    { id: "a2", n: 2, title: "Guardian piece", domain: "theguardian.com", ago: "1h", url: "https://theguardian.com/a2" },
    { id: "a3", n: 3, title: "Canada release", domain: "canada.ca", ago: "3h", url: "https://canada.ca/a3" },
  ];
  const converted = m.markdownToArticleDoc(legacyOverview, legacyRefs, { headline: "Converted overview" });
  assert.equal(converted.sections.length, 2, "two markdown sections created");
  assert.equal(converted.sections[0].title, "Latest developments");
  assert.equal(converted.sections[0].paragraphs.length, 2, "each bullet becomes its own paragraph");
  assert.ok(converted.sections[0].paragraphs[0].includes("[[ref:a2]]") && converted.sections[0].paragraphs[0].includes("[[ref:a1]]"));
  assert.ok(!converted.sections[0].paragraphs[0].startsWith("- "), "bullet prefix stripped");
  assert.ok(!converted.sections[1].paragraphs[0].includes("99"), "out-of-range [99] dropped cleanly");

  const renderedConverted = m.renderArticleHtml(converted);
  assert.ok(!renderedConverted.includes("- Lawmakers"), "no raw '- ' in converted render");
  assert.match(renderedConverted, /data-art-ref="a2"[^>]*>1</, "a2 cited first in converted doc -> ref 1");
  assert.match(renderedConverted, /data-art-ref="a1"[^>]*>2</, "a1 cited second in converted doc -> ref 2");

  // ---------- 9. RTL support ----------
  const rtlHtml = m.renderArticleHtml(multiDoc, { rtl: true });
  assert.ok(rtlHtml.includes("art-rtl"), "RTL class present when rtl option is enabled");
  const componentsCss = fs.readFileSync(path.join(ROOT, "src/design-system/components.css"), "utf8");
  assert.ok(componentsCss.includes('[dir="rtl"] .art-ref-pop'), "RTL popover rule exists in components.css");
  assert.ok(componentsCss.includes(".art.art-rtl"), ".art-rtl rule exists in components.css");

  // ---------- 10. Deprecated Perspectives lane restores to Top stories ----------
  assert.equal(m.normalizeRestoredNewsLane("perspectives"), "stories", "perspectives lane normalizes to stories");
  assert.equal(m.normalizeRestoredNewsLane("tracked"), "tracked", "tracked lane preserved");
  assert.equal(m.normalizeRestoredNewsLane("stories"), "stories", "stories lane preserved");
  assert.equal(m.normalizeRestoredTabId("news-lane:perspectives"), "news-lane:stories", "news-lane:perspectives normalizes to news-lane:stories");
  assert.equal(m.normalizeRestoredTabId("news-lane:tracked"), "news-lane:tracked", "news-lane:tracked preserved");

  // ---------- 11. Unboxed Perspectives sub-view + topic prompt matcher ----------
  const perspHtml = m.renderPerspectivesSubViewHtml({
    v: 2,
    headline: '<script>badH()</script>',
    source_count: 3,
    framings: [
      {
        id: "f1",
        label: 'Technical rollout <script>x()</script>',
        summary: 'Engineers highlighted subsea links [[ref:u2]].',
        source_ref_ids: ["u2", "u3"],
        headline_ref_ids: ["u2"],
        headlines: [{ ref_id: "u2", title: 'Copied title <img src=x>', domain: "example.org", ago: "5m ago" }],
        share: 67,
        color_slot: 1,
      },
      {
        id: "f2",
        label: "Tariff rules",
        summary: "Ministers discussed cost splits [[ref:u1]].",
        source_ref_ids: ["u1"],
        headline_ref_ids: ["u1"],
        headlines: [{ ref_id: "u1", title: "Cost split plan", domain: "dw.com", ago: "1h ago" }],
        share: 33,
        color_slot: 2,
      },
    ],
    agreed: ["Operators met in Brussels [[ref:u2]]."],
    blindspot: "",
    refs: [
      { id: "u1", n: 1, title: "Cost split plan", domain: "dw.com", ago: "1h ago", url: "https://dw.com/1" },
      { id: "u2", n: 2, title: "Subsea link", domain: "example.org", ago: "5m ago", url: "https://example.org/2" },
    ],
  }, { instanceId: "p1", includeSources: true });

  assert.ok(!perspHtml.includes("<script>") && !perspHtml.includes("<img "), "perspectives escapes HTML payloads");
  assert.ok(perspHtml.includes('class="art-persp"') && !perspHtml.includes("persp-grid") && !perspHtml.includes("persp-card"), "unboxed perspectives classes used");
  assert.ok(perspHtml.includes("width:67%") && perspHtml.includes("width:33%"), "coverage bar widths reflect shares");
  assert.ok(perspHtml.includes("What every source agrees on"), "agreed heading rendered");
  assert.ok(perspHtml.includes("<q>Copied title &lt;img src=x&gt;</q>"), "headlines rendered cleanly inside <q>");
  assert.ok(!perspHtml.includes("art-persp-blind"), "empty blindspot is omitted cleanly");
  assert.ok(!/[–—]/.test(perspHtml), "no em/en dashes in perspectives output");
  assert.equal(m.parsePerspectivesTopicPrompt("perspectives on North Sea HVDC!"), "North Sea HVDC");
  assert.equal(m.parsePerspectivesTopicPrompt("Compare perspectives on energy grid"), "energy grid");
  assert.equal(m.parsePerspectivesTopicPrompt("What are the historical perspectives on trade?"), null);

  console.log("[news_article_check] PASS (all 11 M0/M2/M3 assertions passed).");
} finally {
  fs.rmSync(tmpDir, { recursive: true, force: true });
}
