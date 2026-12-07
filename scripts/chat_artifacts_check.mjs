#!/usr/bin/env node
// M2 Frontend fixture tests for src/chat_artifacts/ registry, unknown fallback, escaping,
// referrerpolicy="no-referrer", Open-in-tab attributes, CSS token compliance, and zero em/en dashes.
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";
import * as esbuild from "esbuild";

const ROOT = path.resolve(import.meta.dirname, "..");
const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "satz-chat-artifacts-check-"));

try {
  const entryCode = `
    export {
      renderSingleChatArtifact,
      renderChatArtifactsHtml,
      filterProductsInMemory,
      safeHttpUrl,
    } from ${JSON.stringify(path.join(ROOT, "src/chat_artifacts/index.ts"))};
    export { renderMessageBlock } from ${JSON.stringify(path.join(ROOT, "src/chat.ts"))};
    export { setChatArtifactsEnabled, isChatArtifactsEnabled, state } from ${JSON.stringify(path.join(ROOT, "src/state.ts"))};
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
    renderSingleChatArtifact,
    renderChatArtifactsHtml,
    filterProductsInMemory,
    safeHttpUrl,
    renderMessageBlock,
    setChatArtifactsEnabled,
    isChatArtifactsEnabled,
    EN_CATALOG,
  } = mod;

  // 1. Copy check: zero em or en dashes anywhere in EN_CATALOG
  for (const [k, entry] of Object.entries(EN_CATALOG)) {
    const str = `${entry?.text ?? ""} ${entry?.one ?? ""}`;
    assert.ok(!str.includes("\u2014") && !str.includes("\u2013"), `Em/en dash in catalog key: ${k}`);
  }

  // 2. Design system check: components.css uses zero raw hex colors
  const cssText = fs.readFileSync(path.join(ROOT, "src/design-system/components.css"), "utf8");
  assert.equal(
    /#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})\b/.test(cssText),
    false,
    "Found raw hex color in components.css"
  );

  // 3. URL safety
  assert.equal(safeHttpUrl("javascript:alert(1)"), "");
  assert.equal(safeHttpUrl("data:text/html,<script>1</script>"), "");
  assert.equal(safeHttpUrl("https://shop.example/hat"), "https://shop.example/hat");

  const xss = `"><script>alert(1)</script><img src=x onerror="alert(2)">`;

  // 4. All 5 artifact types + escaping + referrerpolicy + Open tab hooks + states
  const clarifyHtml = renderSingleChatArtifact(
    {
      id: "art-clar",
      type: "clarify_card",
      schema_version: "1.0",
      state: "done",
      title: `Clarify ${xss}`,
      data: {
        intent: "shopping",
        questions: [
          {
            id: "q1",
            slot: "color",
            prompt: "Colour?",
            chips: [{ label: "Black", value: "black" }],
          },
        ],
        just_show_me_label: "Just show me",
      },
    },
    "msg-1"
  );
  assert.ok(!clarifyHtml.includes("<script>"));
  assert.ok(clarifyHtml.includes("data-sc-clarify-skip"));
  assert.ok(clarifyHtml.includes("data-sc-clarify-chip"));

  const ansHtml = renderSingleChatArtifact(
    {
      id: "art-ans",
      type: "answer_sources",
      schema_version: "1.0",
      state: "done",
      title: "Answer",
      data: {
        summary: "Lyon population [1].",
        sources: [
          {
            index: 1,
            domain: "census.example",
            title: "Census",
            url: "https://census.example/lyon",
            relevance: "Primary table",
            was_read: true,
          },
        ],
      },
    },
    "msg-2"
  );
  assert.ok(ansHtml.includes(`data-ca-open-url="https://census.example/lyon"`));
  assert.ok(ansHtml.includes(`data-ca-read-cite="1"`));

  const cmpHtml = renderSingleChatArtifact(
    {
      id: "art-cmp",
      type: "comparison_table",
      schema_version: "1.0",
      state: "partial",
      partial_warnings: ["spec-site.example"],
      title: "Compare",
      data: {
        is_vehicle: true,
        columns: [
          { name: "Car A", year: "2024", variant: "Hybrid" },
          { name: "Car B", year: "2024", variant: "Base" },
        ],
        rows: [
          {
            criterion: "Power",
            cells: [
              { value: "196", unit: "hp", source_index: 1, read_at: "2026-12-06" },
              { value: "unknown", reason: "not in read sources" },
            ],
          },
        ],
      },
    },
    "msg-3"
  );
  assert.ok(cmpHtml.includes("ca-cmp-table"));
  assert.ok(cmpHtml.includes("unknown"));
  assert.ok(cmpHtml.includes("spec-site.example"));

  const prodHtml = renderSingleChatArtifact(
    {
      id: "art-prod",
      type: "product_grid",
      schema_version: "1.0",
      state: "done",
      title: "Hats",
      data: {
        query: "black hats",
        products: [
          {
            title: `Wool Fedora ${xss}`,
            price_text: "EUR 49.00",
            price_amount: 49,
            currency: "EUR",
            image_url: "https://img.shop.example/hat.jpg",
            product_url: "https://shop.example/fedora",
            domain: "shop.example",
            source_url: "https://shop.example/s?q=hats",
            color: "black",
            size: "M",
            also_at_count: 2,
          },
          {
            title: "Straw Hat",
            price_text: "",
            image_url: "javascript:alert(1)",
            product_url: "https://shop2.example/straw",
            domain: "shop2.example",
            source_url: "https://shop2.example/s?q=hats",
            color: "tan",
          },
        ],
        sources: [
          { domain: "shop.example", status: "captured", product_count: 1 },
          { domain: "gate.example", status: "needs_user", product_count: 0, tab_id: "tab-g1" },
        ],
        refine_facets: { colors: ["black", "tan"], sizes: ["M"], currencies: ["EUR"], max_price: 80 },
      },
    },
    "msg-4"
  );
  assert.ok(!prodHtml.includes("<script>"));
  assert.ok(prodHtml.includes(`referrerpolicy="no-referrer"`), "Product images must include referrerpolicy=no-referrer");
  assert.ok(!prodHtml.includes("javascript:alert(1)"), "javascript: URL must be stripped");
  assert.ok(prodHtml.includes(`data-ca-open-url="https://shop.example/fedora"`));
  assert.ok(prodHtml.includes(`data-ca-select-tab="tab-g1"`));
  assert.ok(prodHtml.includes(`data-ca-search-again="black hats"`));
  assert.ok(prodHtml.includes("Also at 2 sites"));

  // In-memory refine filter preserves missing-price items and filters color cleanly
  const filteredBlack = filterProductsInMemory(
    [
      { title: "Wool", price_text: "49 EUR", price_amount: 49, color: "black", product_url: "https://a.example/1", source_url: "https://a.example" },
      { title: "Straw", price_text: "price on store page", color: "tan", product_url: "https://a.example/2", source_url: "https://a.example" },
    ],
    { color: "black", maxPrice: 60 }
  );
  assert.equal(filteredBlack.length, 1);

  const placeHtml = renderSingleChatArtifact(
    {
      id: "art-place",
      type: "place_list",
      schema_version: "1.0",
      state: "done",
      title: "Shops",
      data: {
        query: "boots",
        has_given_location: false,
        items: [
          {
            name: "Peak Boots",
            address: "Main St 1",
            distance_text: "SHOULD_NOT_SHOW",
            maps_url: "https://www.openstreetmap.org/search?query=Peak+Boots",
          },
        ],
      },
    },
    "msg-5"
  );
  assert.ok(!placeHtml.includes("SHOULD_NOT_SHOW"));
  assert.ok(!placeHtml.includes("<iframe"), "Place list must not embed map tiles");
  assert.ok(placeHtml.includes(`data-ca-open-url="https://www.openstreetmap.org/search?query=Peak+Boots"`));

  // Unknown artifact type renders cleanly as safe text fallback
  const unknownHtml = renderChatArtifactsHtml("msg-6", [
    {
      id: "art-unk",
      type: "future_widget",
      schema_version: "1.0",
      state: "done",
      title: `Future ${xss}`,
      data: { summary: "Plain fallback body" },
    },
  ]);
  assert.ok(unknownHtml.includes("ca-fallback"));
  assert.ok(!unknownHtml.includes("<script>"));
  assert.ok(unknownHtml.includes("Plain fallback body"));

  // M7 flag check: legacy page-preview grid suppressed when chat.artifacts.v1 is enabled
  assert.equal(isChatArtifactsEnabled(), true);
  const browsingMsgHtml = renderMessageBlock(
    "m-browsing",
    "assistant",
    "Answer text [1].",
    "planck3 (web)",
    JSON.stringify(["https://ex.example/1"]),
    [{ url: "https://ex.example/1", title: "Example" }],
    undefined,
    undefined,
    1,
    0,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    { kind: "page_previews", items: [{ url: "https://ex.example/1", title: "Example" }] },
    [
      {
        id: "art-ans-m7",
        type: "answer_sources",
        schema_version: "1.0",
        state: "done",
        title: "Sources",
        data: { summary: "Answer text [1].", sources: [{ index: 1, domain: "ex.example", title: "Example", url: "https://ex.example/1", was_read: true }] },
      },
    ]
  );
  assert.ok(!browsingMsgHtml.includes(`class="preview-grid"`), "Legacy preview-grid must be hidden when chat.artifacts.v1 is enabled");
  assert.ok(browsingMsgHtml.includes(`data-artifact-type="answer_sources"`));

  setChatArtifactsEnabled(false);
  const legacyMsgHtml = renderMessageBlock(
    "m-legacy",
    "assistant",
    "Answer text [1].",
    "planck3 (web)",
    JSON.stringify(["https://ex.example/1"]),
    [{ url: "https://ex.example/1", title: "Example" }]
  );
  assert.ok(legacyMsgHtml.includes(`class="preview-grid"`), "Legacy preview-grid remains available behind flag=false");

  console.log("chat_artifacts_check.mjs: PASS (all 5 artifact renderers, escaping, noreferrer, fallback, and M7 flag verified)");
} finally {
  fs.rmSync(tmpDir, { recursive: true, force: true });
}
