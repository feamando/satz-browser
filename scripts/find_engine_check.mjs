#!/usr/bin/env node
// v0.24 F1: runs the real find-in-page engine (src-tauri/src/find_in_page.js) in headless Chromium (WebView2's
// engine) and WebKit (WKWebView's engine) against a DOM fixture. Local check: needs playwright-core plus cached
// browsers. Set SATZ_PLAYWRIGHT_CORE=/path/to/node_modules/playwright-core, or it tries a normal import. When
// Playwright is unavailable it prints SKIP and exits 0, so it never pretends to have run.
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

const ROOT = path.resolve(import.meta.dirname, "..");
const ENGINE = fs.readFileSync(path.join(ROOT, "src-tauri", "src", "find_in_page.js"), "utf8");

async function loadPlaywright() {
  const p = process.env.SATZ_PLAYWRIGHT_CORE;
  try {
    return p ? await import(pathToFileURL(path.join(p, "index.mjs")).href) : await import("playwright-core");
  } catch {
    return null;
  }
}

const FIXTURE = `<!doctype html><html><body>
<h1>Café culture</h1>
<p id="a">The cafe on the corner serves CAFÉ au lait. Another cafe opened.</p>
<p>Split <b>wo</b>rd across nodes: word.</p>
<p style="display:none">cafe hidden should not match</p>
<script>var cafe = "script text never matches";</script>
<textarea>cafe in a textarea is skipped</textarea>
<div style="height:3000px"></div>
<p id="far">Last cafe far down the page.</p>
<iframe id="same" srcdoc="<p>cafe inside a same-origin frame</p>"></iframe>
</body></html>`;

function call(op, query, matchCase = false) {
  return ENGINE.replace("__SATZ_FIND_OP__", JSON.stringify(op))
    .replace("__SATZ_FIND_QUERY__", JSON.stringify(query))
    .replace("__SATZ_FIND_CASE__", matchCase ? "true" : "false");
}

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

async function runEngine(browserType, name, { noHighlights }) {
  const browser = await browserType.launch();
  const page = await browser.newPage();
  await page.setContent(FIXTURE);
  await page.waitForFunction(() => document.getElementById("same").contentDocument?.body?.textContent?.includes("cafe"));
  if (noHighlights) {
    await page.evaluate(() => {
      delete window.Highlight;
      try {
        Object.defineProperty(CSS, "highlights", { value: undefined, configurable: true });
      } catch {}
    });
  }
  const ev = async (op, q, mc) => JSON.parse(await page.evaluate(call(op, q, mc)));
  const before = await page.evaluate(() => document.body.innerHTML);

  let r = await ev("search", "cafe");
  // visible: Café(h1), cafe, CAFÉ, cafe (p#a), cafe (p#far), cafe (iframe) = 6 ; hidden/script/textarea skipped
  assert(r.ok && r.total === 6, `${name}: diacritic+case-insensitive total 6, got ${JSON.stringify(r)}`);
  assert(r.index === 1, `${name}: starts at first visible match, got ${r.index}`);
  r = await ev("next", "cafe");
  assert(r.index === 2, `${name}: next -> 2, got ${r.index}`);
  r = await ev("prev", "cafe");
  r = await ev("prev", "cafe");
  assert(r.index === 6, `${name}: prev wraps to last, got ${r.index}`);
  r = await ev("next", "cafe");
  assert(r.index === 1, `${name}: next wraps to first, got ${r.index}`);

  r = await ev("search", "CAFÉ", true);
  assert(r.total === 1, `${name}: match case finds only CAFÉ, got ${r.total}`);
  r = await ev("search", "word");
  assert(r.total === 2, `${name}: match across element boundary ("wo<b>rd") + plain word, got ${r.total}`);
  r = await ev("search", "zzzz-nothing");
  assert(r.total === 0 && r.index === 0, `${name}: no match -> 0/0`);
  r = await ev("search", '"); document.title="pwned"; ("');
  assert((await page.title()) !== "pwned", `${name}: query must never execute`);

  // far match scrolls into view
  await ev("search", "far down");
  const farTop = await page.evaluate(() => document.getElementById("far").getBoundingClientRect().top);
  assert(farTop >= 0 && farTop < 800, `${name}: active match scrolled into view (top=${farTop})`);

  if (!noHighlights) {
    const hlCount = await page.evaluate(() => (CSS.highlights.get("satz-find")?.size ?? 0) + (CSS.highlights.get("satz-find-active")?.size ?? 0));
    assert(hlCount === 1, `${name}: highlight registry holds the match, got ${hlCount}`);
  } else {
    const marks = await page.evaluate(() => document.querySelectorAll("mark[data-satz-find]").length);
    assert(marks >= 1, `${name}: <mark> fallback wraps matches`);
  }

  r = await ev("clear", "");
  assert(r.total === 0, `${name}: clear resets`);
  const after = await page.evaluate(() => document.body.innerHTML);
  assert(after.replace(/<style id="satz-find-style">.*?<\/style>/, "") === before, `${name}: page DOM is restored exactly after clear`);
  assert(!(await page.evaluate(() => document.getElementById("satz-find-style"))), `${name}: injected style removed`);
  if (!noHighlights) {
    const left = await page.evaluate(() => CSS.highlights.size);
    assert(left === 0, `${name}: highlights cleared, ${left} left`);
  }

  // 2,000-match cap on a huge page
  await page.setContent(`<p>${"ab ".repeat(5000)}</p>`);
  r = await ev("search", "ab");
  assert(r.total === 2000 && r.capped === true, `${name}: capped at 2000, got ${JSON.stringify(r)}`);
  await browser.close();
}

const pw = await loadPlaywright();
if (!pw) {
  console.log("SKIP find_engine_check: playwright-core not available (set SATZ_PLAYWRIGHT_CORE)");
  process.exit(0);
}
let failed = 0;
for (const [bt, name] of [
  [pw.chromium, "chromium"],
  [pw.webkit, "webkit"],
]) {
  for (const noHighlights of [false, true]) {
    const label = `${name}${noHighlights ? " (mark fallback)" : ""}`;
    try {
      await runEngine(bt, label, { noHighlights });
      console.log(`PASS ${label}`);
    } catch (e) {
      failed++;
      console.log(`FAIL ${label}: ${e.message}`);
    }
  }
}
process.exit(failed ? 1 : 0);
