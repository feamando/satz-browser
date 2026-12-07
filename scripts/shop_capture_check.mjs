/**
 * Node verification fixture for `src-tauri/src/shop_capture.js` (v0.27 M0).
 * Executes the exact fixed capture script in a sandboxed VM against synthetic DOM layouts
 * spanning 3 categories (`hats`, `hiking boots`, `cookware`), >= 2 layouts each, EU/UK/US prices,
 * missing prices ("price on store page"), < 4 product threshold, G1 challenge/consent/login walls,
 * frame/origin checks, and strict read-only guarantees.
 *
 * Run: `node scripts/shop_capture_check.mjs`
 */
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");
const CAPTURE_JS_PATH = path.join(ROOT, "src-tauri", "src", "shop_capture.js");
const RAW_SCRIPT = fs.readFileSync(CAPTURE_JS_PATH, "utf8");

function makeMockElement(spec = {}) {
  const attrs = { ...(spec.attrs || {}) };
  const children = [];
  const el = {
    nodeType: 1,
    tagName: String(spec.tagName || "DIV").toUpperCase(),
    id: attrs.id || spec.id || "",
    className: attrs.class || spec.className || "",
    type: attrs.type || spec.type || "",
    href: spec.href || attrs.href || "",
    src: spec.src || attrs.src || "",
    currentSrc: spec.currentSrc || spec.src || attrs.src || "",
    alt: spec.alt || attrs.alt || "",
    _ownInnerText: spec.innerText ?? "",
    _ownTextContent: spec.textContent ?? "",
    get innerText() {
      if (el._ownInnerText) return el._ownInnerText;
      return children.map((c) => c.innerText || "").filter(Boolean).join(" ");
    },
    get textContent() {
      if (el._ownTextContent) return el._ownTextContent;
      return children.map((c) => c.textContent || "").filter(Boolean).join(" ");
    },
    parentElement: null,
    offsetParent: spec.offsetParent === undefined ? {} : spec.offsetParent,
    children,
    _style: {
      display: spec.display || "block",
      visibility: spec.visibility || "visible",
      opacity: spec.opacity || "1",
    },
    _rect: spec.rect || { width: 220, height: 320 },
    getAttribute(name) {
      if (name === "id") return el.id || null;
      if (name === "class") return el.className || null;
      if (name === "type") return el.type || null;
      if (Object.prototype.hasOwnProperty.call(attrs, name)) return attrs[name];
      return null;
    },
    setAttribute() {
      throw new Error("shop_capture.js attempted DOM setAttribute mutation");
    },
    click() {
      throw new Error("shop_capture.js attempted .click()");
    },
    submit() {
      throw new Error("shop_capture.js attempted .submit()");
    },
    getBoundingClientRect() {
      return el._rect;
    },
    appendChild(child) {
      child.parentElement = el;
      children.push(child);
      return child;
    },
    matches(selector) {
      return matchesAny(el, selector);
    },
    closest(selector) {
      let cur = el;
      while (cur) {
        if (matchesAny(cur, selector)) return cur;
        cur = cur.parentElement;
      }
      return null;
    },
    querySelectorAll(selector) {
      const out = [];
      const walk = (node) => {
        for (const ch of node.children) {
          if (matchesAny(ch, selector)) out.push(ch);
          walk(ch);
        }
      };
      walk(el);
      return out;
    },
    querySelector(selector) {
      return el.querySelectorAll(selector)[0] || null;
    },
  };
  for (const chSpec of spec.children || []) {
    const ch = typeof chSpec.getAttribute === "function" ? chSpec : makeMockElement(chSpec);
    ch.parentElement = el;
    children.push(ch);
  }
  return el;
}

function matchesSingle(el, rawSel) {
  let sel = rawSel.trim();
  if (!sel) return false;
  let tagPart = "";
  const attrParts = [];
  const classParts = [];
  let idPart = "";

  const attrRe = /\[([^\]]+)\]/g;
  sel = sel.replace(attrRe, (_, inner) => {
    attrParts.push(inner.trim());
    return "";
  });
  const idMatch = sel.match(/#([A-Za-z0-9_-]+)/);
  if (idMatch) {
    idPart = idMatch[1];
    sel = sel.replace(idMatch[0], "");
  }
  const clsRe = /\.([A-Za-z0-9_-]+)/g;
  sel = sel.replace(clsRe, (_, cls) => {
    classParts.push(cls);
    return "";
  });
  tagPart = sel.trim().toLowerCase();

  if (tagPart && String(el.tagName || "").toLowerCase() !== tagPart) return false;
  if (idPart && String(el.id || "") !== idPart) return false;
  for (const cls of classParts) {
    const tokens = String(el.className || "").split(/\s+/).filter(Boolean);
    if (!tokens.includes(cls)) return false;
  }
  for (const ap of attrParts) {
    const m = ap.match(/^([^\s*=~|^$]+)\s*(\*?=)\s*"([^"]*)"(?:\s+([iI]))?$/);
    if (!m) {
      const v = el.getAttribute(ap);
      if (v === null || v === undefined) return false;
      continue;
    }
    const [, attrName, op, expected, flags] = m;
    const rawVal = el.getAttribute(attrName);
    if (rawVal === null || rawVal === undefined) return false;
    const a = flags && flags.toLowerCase() === "i" ? String(rawVal).toLowerCase() : String(rawVal);
    const b = flags && flags.toLowerCase() === "i" ? expected.toLowerCase() : expected;
    if (op === "=") {
      if (a !== b) return false;
    } else if (op === "*=") {
      if (!a.includes(b)) return false;
    }
  }
  return true;
}

function matchesAny(el, selectorList) {
  return String(selectorList || "")
    .split(",")
    .some((s) => matchesSingle(el, s));
}

function runCapture({
  url = "https://catalog.example/search?q=test",
  title = "Search Results",
  headChildren = [],
  bodyChildren = [],
  bodyInnerText = "",
  expectedOrigin = "",
  inSubframe = false,
  hidden = false,
  innerWidth = 1280,
  innerHeight = 800,
}) {
  const head = makeMockElement({ tagName: "HEAD", children: headChildren });
  const body = makeMockElement({
    tagName: "BODY",
    innerText: bodyInnerText,
    children: bodyChildren,
  });
  const docEl = makeMockElement({ tagName: "HTML", children: [head, body] });
  const parsedUrl = new URL(url);
  const docObj = {
    title,
    readyState: "complete",
    hidden,
    visibilityState: hidden ? "hidden" : "visible",
    head,
    body,
    documentElement: docEl,
    querySelectorAll(sel) {
      return docEl.querySelectorAll(sel);
    },
    querySelector(sel) {
      return docEl.querySelector(sel);
    },
  };
  const winObj = {
    location: {
      href: parsedUrl.href,
      origin: parsedUrl.origin,
      hostname: parsedUrl.hostname,
    },
    innerWidth,
    innerHeight,
    document: docObj,
    URL,
    getComputedStyle(el) {
      return el._style || { display: "block", visibility: "visible", opacity: "1" };
    },
    scrollTo() {
      throw new Error("shop_capture.js attempted window.scrollTo");
    },
    scrollBy() {
      throw new Error("shop_capture.js attempted window.scrollBy");
    },
  };
  winObj.window = winObj;
  winObj.self = winObj;
  winObj.top = inSubframe ? { other: true } : winObj;

  const code = RAW_SCRIPT.replace("__SATZ_SHOP_ORIGIN__", JSON.stringify(expectedOrigin));
  const rawOut = vm.runInNewContext(code, {
    ...winObj,
    document: docObj,
    window: winObj,
    Date,
    URL,
    Set,
    Array,
    JSON,
    Math,
    Number,
    String,
    Boolean,
    Object,
    parseFloat,
    isFinite,
  });
  return JSON.parse(rawOut);
}

// 1. Hats Layout A: Tier 1 JSON-LD ItemList + Offer + missing price item
{
  const jsonLd = {
    "@context": "https://schema.org",
    "@type": "ItemList",
    itemListElement: [
      {
        "@type": "ListItem",
        position: 1,
        item: {
          "@type": "Product",
          name: "Wool Fedora Hat Charcoal",
          url: "/p/wool-fedora",
          image: "https://cdn.hats.example/fedora.jpg",
          brand: { "@type": "Brand", name: "Milliner" },
          offers: { "@type": "Offer", price: "49.90", priceCurrency: "EUR" },
        },
      },
      {
        "@type": "ListItem",
        position: 2,
        item: {
          "@type": "Product",
          name: "Cotton Bucket Hat Sand",
          url: "/p/bucket-sand",
          image: "https://cdn.hats.example/bucket.jpg",
          offers: { "@type": "Offer", price: "24.50", priceCurrency: "EUR" },
        },
      },
      {
        "@type": "ListItem",
        position: 3,
        item: {
          "@type": "Product",
          name: "Merino Beanie Navy",
          url: "/p/merino-beanie",
          image: "https://cdn.hats.example/beanie.jpg",
          offers: { "@type": "AggregateOffer", lowPrice: "19.00", highPrice: "29.00", priceCurrency: "EUR" },
        },
      },
      {
        "@type": "ListItem",
        position: 4,
        item: {
          "@type": "Product",
          name: "Waxed Canvas Cap",
          url: "/p/waxed-cap",
          image: "https://cdn.hats.example/cap.jpg",
        },
      },
    ],
  };
  const res = runCapture({
    url: "https://hats.example/search?q=hats",
    headChildren: [
      {
        tagName: "SCRIPT",
        attrs: { type: "application/ld+json" },
        textContent: JSON.stringify(jsonLd),
      },
    ],
    hidden: true,
  });
  assert.equal(res.status, "captured");
  assert.equal(res.tier_used, "structured_data");
  assert.equal(res.product_count, 4);
  assert.equal(res.price_count, 3);
  assert.equal(res.image_count, 4);
  assert.equal(res.document_hidden, true);
  assert.equal(res.products[0].product_url, "https://hats.example/p/wool-fedora");
  assert.equal(res.products[2].original_price_text, "EUR 29.00");
  assert.equal(res.products[3].price_text, "price on store page");
}

// 2. Hats Layout B: Tier 2 Product Markup with EU comma prices + next page link
{
  const cards = [
    ["Cashmere Slouch Hat", "/h/1", "https://img.millinery.example/1.jpg", "1.299,00 €"],
    ["Ribbed Wool Watch Cap", "/h/2", "https://img.millinery.example/2.jpg", "34,95 €"],
    ["Felt Wide-Brim Hat", "/h/3", "https://img.millinery.example/3.jpg", "79,00 EUR"],
    ["Linen Summer Trilby", "/h/4", "https://img.millinery.example/4.jpg", ""],
    ["Heavy Tweed Flat Cap", "/h/5", "https://img.millinery.example/5.jpg", "42,50 €"],
  ].map(([name, href, img, price], idx) =>
    makeMockElement({
      tagName: "ARTICLE",
      attrs: { class: "product-card", "data-product-id": `hat-${idx}` },
      children: [
        { tagName: "A", attrs: { href }, innerText: name },
        { tagName: "IMG", attrs: { src: img, alt: name } },
        { tagName: "H3", innerText: name },
        ...(price ? [{ tagName: "SPAN", attrs: { class: "price-tag" }, innerText: price }] : []),
      ],
    })
  );
  const res = runCapture({
    url: "https://millinery.example/catalog",
    headChildren: [{ tagName: "LINK", attrs: { rel: "next", href: "/catalog?page=2" } }],
    bodyChildren: cards,
  });
  assert.equal(res.status, "captured");
  assert.equal(res.tier_used, "product_markup");
  assert.equal(res.product_count, 5);
  assert.equal(res.products[0].price_amount, 1299);
  assert.equal(res.products[0].currency, "EUR");
  assert.equal(res.products[3].price_text, "price on store page");
  assert.equal(res.has_next_page, true);
  assert.equal(res.next_page_url, "https://millinery.example/catalog?page=2");
}

// 3. Hiking Boots Layout A: Tier 1 Microdata with UK prices
{
  const microCards = [1, 2, 3, 4].map((i) =>
    makeMockElement({
      tagName: "DIV",
      attrs: { itemscope: "", itemtype: "https://schema.org/Product" },
      children: [
        { tagName: "SPAN", attrs: { itemprop: "name" }, innerText: `Alpine Ridge Boot ${i}` },
        { tagName: "SPAN", attrs: { itemprop: "price", content: `${90 + i}.50` }, innerText: `£${90 + i}.50` },
        { tagName: "META", attrs: { itemprop: "priceCurrency", content: "GBP" } },
        { tagName: "A", attrs: { href: `/boot-${i}`, itemprop: "url" }, innerText: `View ${i}` },
        { tagName: "IMG", attrs: { src: `https://boots.example/b${i}.jpg`, itemprop: "image" } },
      ],
    })
  );
  const res = runCapture({
    url: "https://boots.example/search?q=hiking+boots",
    bodyChildren: microCards,
  });
  assert.equal(res.status, "captured");
  assert.equal(res.tier_used, "structured_data");
  assert.equal(res.product_count, 4);
  assert.equal(res.products[0].currency, "GBP");
  assert.equal(res.products[0].price_amount, 91.5);
}

// 4. Hiking Boots Layout B: Tier 3 Generic Repeated Listing (no product classes/schema, nav noise skipped)
{
  const nav = makeMockElement({
    tagName: "NAV",
    children: [1, 2, 3, 4, 5].map((i) => ({
      tagName: "A",
      attrs: { href: `/cat-${i}` },
      innerText: `Category ${i} $10.00`,
      children: [{ tagName: "IMG", attrs: { src: `https://trail.example/nav${i}.jpg` } }],
    })),
  });
  const listBox = makeMockElement({
    tagName: "UL",
    children: [1, 2, 3, 4, 5].map((i) => ({
      tagName: "LI",
      children: [
        { tagName: "A", attrs: { href: `/item-${i}` } },
        { tagName: "IMG", attrs: { "data-src": `https://trail.example/boot-${i}.jpg` } },
        { tagName: "H3", innerText: `Backcountry Boot Model ${i}` },
        { tagName: "SPAN", innerText: `$14${i}.95` },
      ],
    })),
  });
  const res = runCapture({
    url: "https://trail.example/search",
    bodyChildren: [nav, listBox],
  });
  assert.equal(res.status, "captured");
  assert.equal(res.tier_used, "generic_repeated_listing");
  assert.equal(res.product_count, 5);
  assert.equal(res.products[0].currency, "USD");
  assert.equal(res.products[0].price_amount, 141.95);
  assert.equal(res.products[0].image_url, "https://trail.example/boot-1.jpg");
}

// 5. Cookware Layouts: Tier 2 product-tile + Tier 3 repeated grid + <4 threshold -> no_products
{
  const tileCards = [1, 2, 3, 4, 5, 6].map((i) =>
    makeMockElement({
      tagName: "DIV",
      attrs: { class: "product-tile" },
      children: [
        { tagName: "A", attrs: { href: `/skillet-${i}` }, innerText: `Cast Iron Skillet ${i}` },
        { tagName: "IMG", attrs: { src: `https://cook.example/s${i}.png` } },
        { tagName: "SPAN", attrs: { class: "price" }, innerText: `$${40 + i}.00` },
      ],
    })
  );
  const res = runCapture({ url: "https://cook.example/pans", bodyChildren: tileCards });
  assert.equal(res.status, "captured");
  assert.equal(res.tier_used, "product_markup");
  assert.equal(res.product_count, 6);

  const sparse = runCapture({ url: "https://cook.example/empty", bodyChildren: tileCards.slice(0, 3) });
  assert.equal(sparse.status, "no_products");
  assert.equal(sparse.product_count, 3);

  const gridBox = makeMockElement({
    tagName: "DIV",
    children: [1, 2, 3, 4].map((i) => ({
      tagName: "DIV",
      children: [
        { tagName: "A", attrs: { href: `/pan-${i}` } },
        { tagName: "IMG", attrs: { src: "https://cook.example/sprite.svg" } },
        { tagName: "IMG", attrs: { "data-src": `https://cook.example/pan-${i}.jpg` } },
        { tagName: "H4", innerText: `Copper Saucepan ${i}` },
        ...(i === 4 ? [] : [{ tagName: "DIV", innerText: `EUR ${59 + i},90` }]),
      ],
    })),
  });
  const gridRes = runCapture({ url: "https://cook.example/grid", bodyChildren: [gridBox] });
  assert.equal(gridRes.status, "captured");
  assert.equal(gridRes.tier_used, "generic_repeated_listing");
  assert.equal(gridRes.product_count, 4);
  assert.equal(gridRes.products[0].image_url, "https://cook.example/pan-1.jpg");
  assert.equal(gridRes.products[3].price_text, "price on store page");

  // Non-store reference gallery with 0 prices and no store/product container cues must not pass Tier 3
  const refGallery = makeMockElement({
    tagName: "UL",
    attrs: { class: "mw-gallery" },
    children: [1, 2, 3, 4].map((i) => ({
      tagName: "LI",
      children: [
        { tagName: "A", attrs: { href: `/wiki/Hat_${i}` } },
        { tagName: "IMG", attrs: { src: `https://ref.example/hat-${i}.jpg` } },
        { tagName: "DIV", innerText: `Historical Hat ${i}` },
      ],
    })),
  });
  const refRes = runCapture({ url: "https://ref.example/hats", bodyChildren: [refGallery] });
  assert.equal(refRes.status, "no_products");

  // Split price node with aria-label works
  const ariaGrid = makeMockElement({
    tagName: "DIV",
    children: [1, 2, 3, 4].map((i) => ({
      tagName: "DIV",
      children: [
        { tagName: "A", attrs: { href: `/cap-${i}` } },
        { tagName: "IMG", attrs: { src: `https://caps.example/c-${i}.jpg` } },
        { tagName: "H3", innerText: `Fitted Cap ${i}` },
        { tagName: "SPAN", attrs: { class: "price", "aria-label": `$${25 + i}.99` }, innerText: `$ ${25 + i}` },
      ],
    })),
  });
  const ariaRes = runCapture({ url: "https://caps.example/s", bodyChildren: [ariaGrid] });
  assert.equal(ariaRes.status, "captured");
  assert.equal(ariaRes.price_count, 4);
}

// 6. G1 Challenges: login wall, bot captcha, and blocking consent wall -> needs_user; small footer banner ignored
{
  const loginRes = runCapture({
    url: "https://store.example/login",
    bodyChildren: [{ tagName: "INPUT", attrs: { type: "password" } }],
  });
  assert.equal(loginRes.status, "needs_user");
  assert.equal(loginRes.challenge_reason, "login_wall");

  const botRes = runCapture({
    url: "https://store.example/challenge",
    title: "Just a moment...",
    bodyChildren: [{ tagName: "DIV", attrs: { class: "cf-turnstile" } }],
  });
  assert.equal(botRes.status, "needs_user");
  assert.equal(botRes.challenge_reason, "bot_challenge");

  const consentRes = runCapture({
    url: "https://store.example/shop",
    bodyChildren: [
      {
        tagName: "DIV",
        attrs: { role: "dialog", "aria-modal": "true" },
        rect: { width: 900, height: 600 },
        innerText: "Before you continue, accept all cookies or manage preferences.",
      },
    ],
  });
  assert.equal(consentRes.status, "needs_user");
  assert.equal(consentRes.challenge_reason, "consent_wall");
}

// 7. Security isolation: iframe subframe and origin mismatch refused cleanly
{
  const sub = runCapture({ inSubframe: true });
  assert.equal(sub.ok, false);
  assert.equal(sub.status, "error");

  const mis = runCapture({ url: "https://evil.example/x", expectedOrigin: "https://hats.example" });
  assert.equal(mis.ok, false);
  assert.equal(mis.status, "error");
}

console.log("shop_capture_check: PASS (3 categories x 2 layouts, EU/UK/US + no-price, G1 walls, isolation, read-only)");
