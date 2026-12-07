// Satz fixed read-only shop capture engine (v0.27 M0).
// Versioned resource injected via `execute_tab_action` (`action_kind = "capture_products"`).
// Strictly read-only on page state: never clicks, submits forms, scrolls, mutates DOM,
// fills credentials, or accepts consent walls. Pages cannot call or override it.
(function (expectedOrigin) {
  "use strict";
  var SCRIPT_VERSION = "v0.27-m5.1";
  var MAX_RECORDS = 48;
  var CAPTURED_AT = Math.floor(Date.now() / 1000);

  function normSpace(s) {
    return String(s || "").replace(/\s+/g, " ").trim();
  }

  function absUrl(raw) {
    var val = String(raw || "").trim();
    if (!val || val.indexOf("javascript:") === 0 || val.indexOf("#") === 0) return "";
    try {
      var u = new URL(val, String(window.location.href || ""));
      if (u.protocol === "http:" || u.protocol === "https:") return u.href;
    } catch (_) {}
    return "";
  }

  function firstSrcFromSrcset(ss) {
    var raw = String(ss || "").trim();
    if (!raw) return "";
    var first = raw.split(",")[0] || "";
    var parts = first.trim().split(/\s+/);
    return parts[0] ? absUrl(parts[0]) : "";
  }

  function extractImageUrl(root) {
    if (!root || !root.querySelectorAll) return "";
    var imgs = root.querySelectorAll("img, picture source");
    for (var i = 0; i < imgs.length; i++) {
      var el = imgs[i];
      var tag = String(el.tagName || "").toLowerCase();
      var candidates = [];
      if (tag === "source") {
        candidates.push(firstSrcFromSrcset(el.getAttribute && el.getAttribute("srcset")));
      } else {
        candidates.push(el.currentSrc || "");
        candidates.push((el.getAttribute && el.getAttribute("src")) || "");
        candidates.push((el.getAttribute && el.getAttribute("data-src")) || "");
        candidates.push((el.getAttribute && el.getAttribute("data-original")) || "");
        candidates.push(firstSrcFromSrcset(el.getAttribute && el.getAttribute("srcset")));
        candidates.push(firstSrcFromSrcset(el.getAttribute && el.getAttribute("data-srcset")));
      }
      for (var k = 0; k < candidates.length; k++) {
        var resolved = absUrl(candidates[k]);
        if (!resolved) continue;
        var low = resolved.toLowerCase();
        if (
          low.indexOf("data:image/") === 0 ||
          low.indexOf("/sprite") !== -1 ||
          low.indexOf("pixel") !== -1 ||
          low.indexOf("spacer") !== -1 ||
          /\.svg(\?|$)/i.test(low)
        ) {
          continue;
        }
        return resolved;
      }
    }
    return "";
  }

  var PRICE_SYM_RE = /(?:€|\$|£|¥|₹|CHF|EUR|USD|GBP|CAD|AUD|SEK|NOK|DKK|PLN|CZK)\s*\d[\d.,\s]*|\d[\d.,\s]*\s*(?:€|\$|£|¥|₹|EUR|USD|GBP|CHF|CAD|AUD|kr|zł|Kč)/i;

  function normalizeNumberToken(numRaw) {
    var cleaned = String(numRaw || "").replace(/\s+/g, "").replace(/[^\d.,]/g, "");
    if (!cleaned) return null;
    var lastComma = cleaned.lastIndexOf(",");
    var lastDot = cleaned.lastIndexOf(".");
    var decSep = "";
    if (lastComma !== -1 && lastDot !== -1) {
      decSep = lastComma > lastDot ? "," : ".";
    } else if (lastComma !== -1) {
      var afterComma = cleaned.length - lastComma - 1;
      decSep = afterComma <= 2 ? "," : "";
    } else if (lastDot !== -1) {
      var afterDot = cleaned.length - lastDot - 1;
      decSep = afterDot <= 2 ? "." : "";
    }
    var normalized = "";
    for (var i = 0; i < cleaned.length; i++) {
      var ch = cleaned.charAt(i);
      if (ch === "," || ch === ".") {
        var isDec = (ch === "," && decSep === "," && i === lastComma) || (ch === "." && decSep === "." && i === lastDot);
        if (isDec) normalized += ".";
      } else {
        normalized += ch;
      }
    }
    var val = parseFloat(normalized);
    return isFinite(val) && val > 0 ? Math.round(val * 100) / 100 : null;
  }

  function detectCurrency(txt) {
    var s = String(txt || "");
    if (/€|\bEUR\b/i.test(s)) return "EUR";
    if (/£|\bGBP\b/i.test(s)) return "GBP";
    if (/\bCHF\b/i.test(s)) return "CHF";
    if (/\bCAD\b|C\$/i.test(s)) return "CAD";
    if (/\bAUD\b|A\$/i.test(s)) return "AUD";
    if (/\$|\bUSD\b/i.test(s)) return "USD";
    if (/¥|\bJPY\b/i.test(s)) return "JPY";
    if (/\b(?:kr|SEK|NOK|DKK)\b/i.test(s)) return "SEK";
    if (/\bzł|\bPLN\b/i.test(s)) return "PLN";
    if (/\bKč|\bCZK\b/i.test(s)) return "CZK";
    return "";
  }

  function parsePrice(raw) {
    var txt = normSpace(raw);
    if (!txt) return { price_text: "price on store page", price_amount: null, currency: "" };
    var m = txt.match(PRICE_SYM_RE);
    var snippet = m ? normSpace(m[0]) : txt;
    var amt = normalizeNumberToken(snippet);
    var cur = detectCurrency(snippet) || detectCurrency(txt);
    if (amt === null) {
      return { price_text: "price on store page", price_amount: null, currency: "" };
    }
    return { price_text: snippet.slice(0, 48), price_amount: amt, currency: cur };
  }

  function buildRecord(fields, tier) {
    var title = normSpace(fields.title).slice(0, 220);
    if (!title) return null;
    var priceInfo = fields.price_amount !== undefined && fields.price_amount !== null
      ? {
          price_text: normSpace(fields.price_text) || (fields.currency ? fields.currency + " " + fields.price_amount : String(fields.price_amount)),
          price_amount: Number(fields.price_amount),
          currency: normSpace(fields.currency || ""),
        }
      : parsePrice(fields.price_text || "");
    return {
      title: title,
      brand: normSpace(fields.brand || "").slice(0, 80),
      price_text: priceInfo.price_text || "price on store page",
      price_amount: priceInfo.price_amount,
      currency: priceInfo.currency || "",
      original_price_text: normSpace(fields.original_price_text || "").slice(0, 48),
      image_url: absUrl(fields.image_url || ""),
      product_url: absUrl(fields.product_url || "") || String(window.location.href || ""),
      availability: normSpace(fields.availability || "").slice(0, 64),
      color: normSpace(fields.color || "").slice(0, 48),
      size: normSpace(fields.size || "").slice(0, 48),
      source_url: String(window.location.href || ""),
      captured_at: CAPTURED_AT,
      tier: tier,
    };
  }

  function isElementVisible(el) {
    if (!el || el.nodeType !== 1) return false;
    try {
      var st = window.getComputedStyle ? window.getComputedStyle(el) : null;
      if (st && (st.display === "none" || st.visibility === "hidden" || st.opacity === "0")) return false;
      var rect = el.getBoundingClientRect ? el.getBoundingClientRect() : null;
      if (rect && rect.width === 0 && rect.height === 0 && el.offsetParent === null) return false;
    } catch (_) {}
    return true;
  }

  function detectNextPageUrl() {
    try {
      var lnk = document.querySelector('link[rel="next"]');
      if (lnk) {
        var u1 = absUrl(lnk.getAttribute("href"));
        if (u1) return u1;
      }
      var nextA = document.querySelector('a[rel="next"], a[aria-label*="next" i], a[class*="next" i][href]');
      if (nextA) {
        var u2 = absUrl(nextA.getAttribute("href") || nextA.href);
        if (u2 && u2 !== String(window.location.href || "")) return u2;
      }
    } catch (_) {}
    return "";
  }

  // Tier 1: Structured Data (JSON-LD Product / ItemList / Offer, Microdata, Open Graph)
  function extractStructuredData() {
    var out = [];
    var pushLdOffer = function (obj, fallbackName, fallbackUrl, fallbackImg, fallbackBrand, fallbackColor, fallbackSize) {
      if (!obj || typeof obj !== "object") return;
      var typ = obj["@type"];
      var typeList = Array.isArray(typ) ? typ.map(function (t) { return String(t).toLowerCase(); }) : [String(typ || "").toLowerCase()];

      if (typeList.indexOf("itemlist") !== -1 && Array.isArray(obj.itemListElement)) {
        for (var i = 0; i < obj.itemListElement.length && out.length < MAX_RECORDS; i++) {
          var item = obj.itemListElement[i];
          var target = item && typeof item === "object" && item.item && typeof item.item === "object" ? item.item : item;
          if (target && typeof target === "object") {
            pushLdOffer(
              target,
              target.name || (item && item.name) || "",
              target.url || (item && item.url) || "",
              "",
              "",
              "",
              ""
            );
          }
        }
        return;
      }

      if (typeList.indexOf("productgroup") !== -1 && Array.isArray(obj.hasVariant)) {
        for (var v = 0; v < obj.hasVariant.length && out.length < MAX_RECORDS; v++) {
          pushLdOffer(obj.hasVariant[v], obj.name, obj.url, obj.image, obj.brand, obj.color, obj.size);
        }
        return;
      }

      var isProduct = typeList.indexOf("product") !== -1;
      if (!isProduct && !obj.offers && !(obj.name && (obj.url || obj["@id"]) && (obj.price !== undefined || obj.image))) {
        return;
      }

      var title = normSpace(obj.name || fallbackName || "");
      var prodUrl = obj.url || obj["@id"] || fallbackUrl || "";
      var imgVal = obj.image !== undefined ? obj.image : fallbackImg;
      if (Array.isArray(imgVal)) imgVal = imgVal[0];
      if (imgVal && typeof imgVal === "object") imgVal = imgVal.url || imgVal.contentUrl || "";

      var brandRaw = obj.brand !== undefined ? obj.brand : fallbackBrand;
      if (brandRaw && typeof brandRaw === "object") brandRaw = brandRaw.name || "";

      var offersRaw = obj.offers;
      var offer = Array.isArray(offersRaw) ? offersRaw[0] : offersRaw;
      var priceNum = null;
      var currency = "";
      var priceTxt = "";
      var origPriceTxt = "";
      var avail = "";
      if (offer && typeof offer === "object") {
        var priceSpec = Array.isArray(offer.priceSpecification) ? offer.priceSpecification[0] : offer.priceSpecification;
        var pRaw = offer.price !== undefined ? offer.price : offer.lowPrice;
        if ((pRaw === undefined || pRaw === null || String(pRaw).trim() === "") && priceSpec && typeof priceSpec === "object") {
          pRaw = priceSpec.price !== undefined ? priceSpec.price : priceSpec.minPrice;
        }
        currency = normSpace(offer.priceCurrency || (priceSpec && priceSpec.priceCurrency) || "");
        if (pRaw !== undefined && pRaw !== null && String(pRaw).trim() !== "") {
          var parsedNum = parseFloat(String(pRaw).replace(",", "."));
          if (isFinite(parsedNum) && parsedNum > 0) {
            priceNum = Math.round(parsedNum * 100) / 100;
            priceTxt = currency ? currency + " " + String(pRaw).trim() : String(pRaw).trim();
          } else {
            priceTxt = currency ? currency + " " + String(pRaw) : String(pRaw);
          }
        }
        if (offer.highPrice !== undefined && offer.lowPrice !== undefined && String(offer.highPrice) !== String(offer.lowPrice)) {
          origPriceTxt = (currency ? currency + " " : "") + String(offer.highPrice);
        }
        if (!prodUrl && offer.url) prodUrl = offer.url;
        avail = String(offer.availability || "").split("/").pop() || "";
      }

      var rec = buildRecord(
        {
          title: title,
          brand: brandRaw || "",
          price_text: priceTxt,
          price_amount: priceNum,
          currency: currency,
          original_price_text: origPriceTxt,
          image_url: imgVal || "",
          product_url: prodUrl,
          availability: avail,
          color: normSpace(obj.color || fallbackColor || ""),
          size: normSpace(obj.size || fallbackSize || ""),
        },
        "structured_data"
      );
      if (rec) out.push(rec);
    };

    var walkJsonLd = function (node) {
      if (!node || out.length >= MAX_RECORDS) return;
      if (Array.isArray(node)) {
        for (var i = 0; i < node.length; i++) walkJsonLd(node[i]);
        return;
      }
      if (typeof node !== "object") return;
      if (Array.isArray(node["@graph"])) {
        walkJsonLd(node["@graph"]);
      }
      if (node.mainEntity) {
        walkJsonLd(node.mainEntity);
      }
      pushLdOffer(node, "", "", "", "", "", "");
    };

    var ldScripts = document.querySelectorAll('script[type="application/ld+json"]');
    for (var s = 0; s < ldScripts.length; s++) {
      var rawJson = String(ldScripts[s].textContent || "").trim();
      if (!rawJson) continue;
      try {
        walkJsonLd(JSON.parse(rawJson));
      } catch (_) {}
    }
    if (out.length >= 4) return out;

    // Microdata Schema.org/Product
    var microEls = document.querySelectorAll('[itemscope][itemtype*="schema.org/Product" i]');
    for (var m = 0; m < microEls.length && out.length < MAX_RECORDS; m++) {
      var root = microEls[m];
      if (root.parentElement && root.parentElement.closest && root.parentElement.closest('[itemscope][itemtype*="schema.org/Product" i]')) {
        continue;
      }
      var getProp = function (name) {
        var el = root.querySelector('[itemprop="' + name + '"]');
        if (!el) return "";
        return el.getAttribute("content") || el.getAttribute("href") || el.getAttribute("src") || el.innerText || el.textContent || "";
      };
      var mTitle = getProp("name");
      var mPrice = getProp("price");
      var mCur = getProp("priceCurrency");
      var mImg = getProp("image") || extractImageUrl(root);
      var mUrl = getProp("url");
      if (!mUrl) {
        var aEl = root.querySelector("a[href]");
        if (aEl) mUrl = aEl.getAttribute("href") || aEl.href || "";
      }
      var mRec = buildRecord(
        {
          title: mTitle,
          brand: getProp("brand"),
          price_text: mCur && mPrice ? mCur + " " + mPrice : mPrice,
          image_url: mImg,
          product_url: mUrl,
          availability: (getProp("availability").split("/").pop() || ""),
          color: getProp("color"),
          size: getProp("size"),
        },
        "structured_data"
      );
      if (mRec) out.push(mRec);
    }

    if (out.length === 0) {
      var ogType = document.querySelector('meta[property="og:type"]');
      var ogTitle = document.querySelector('meta[property="og:title"]');
      var ogPrice = document.querySelector('meta[property="product:price:amount"], meta[property="og:price:amount"]');
      if (ogType && /product/i.test(ogType.getAttribute("content") || "") && ogTitle) {
        var ogCur = document.querySelector('meta[property="product:price:currency"], meta[property="og:price:currency"]');
        var ogImg = document.querySelector('meta[property="og:image"]');
        var ogUrl = document.querySelector('meta[property="og:url"]');
        var single = buildRecord(
          {
            title: ogTitle.getAttribute("content") || "",
            price_text: (ogCur ? (ogCur.getAttribute("content") || "") + " " : "") + (ogPrice ? (ogPrice.getAttribute("content") || "") : ""),
            image_url: ogImg ? ogImg.getAttribute("content") || "" : "",
            product_url: ogUrl ? ogUrl.getAttribute("content") || "" : String(window.location.href || ""),
          },
          "structured_data"
        );
        if (single) out.push(single);
      }
    }

    return out;
  }

  function extractTitleFromCard(card) {
    var headingSelectors = [
      '[itemprop="name"]',
      '[data-testid*="title" i]',
      '[data-testid*="name" i]',
      '[class*="product-title" i]',
      '[class*="product-name" i]',
      '[class*="title" i]',
      "h2",
      "h3",
      "h4",
    ];
    for (var i = 0; i < headingSelectors.length; i++) {
      var el = card.querySelector(headingSelectors[i]);
      if (el) {
        var txt = normSpace(el.innerText || el.textContent || "");
        if (txt.length >= 4 && !PRICE_SYM_RE.test(txt)) return txt;
        if (txt.length >= 6) return txt.replace(PRICE_SYM_RE, "").trim() || txt;
      }
    }
    var aEl = card.matches && card.matches("a[href]") ? card : card.querySelector("a[href]");
    if (aEl) {
      var attrTitle = normSpace(
        aEl.getAttribute("aria-label") ||
          aEl.getAttribute("title") ||
          normSpace(aEl.innerText || aEl.textContent || "").replace(PRICE_SYM_RE, "")
      );
      if (attrTitle.length >= 4) return attrTitle;
    }
    var img = card.querySelector("img[alt]");
    if (img) {
      var alt = normSpace(img.getAttribute("alt") || "");
      if (alt.length >= 4) return alt;
    }
    var raw = normSpace(card.innerText || card.textContent || "");
    if (!raw) return "";
    return normSpace(raw.replace(PRICE_SYM_RE, "")).slice(0, 140);
  }

  function extractPriceTextFromCard(card) {
    var priceEls = card.querySelectorAll('[itemprop="price"], [data-testid*="price" i], [class*="price" i], [aria-label*="€"], [aria-label*="$"], [aria-label*="£"], strong, b, span');
    for (var i = 0; i < priceEls.length; i++) {
      var node = priceEls[i];
      var aria = normSpace((node.getAttribute && node.getAttribute("aria-label")) || "");
      if (aria && aria.length <= 64 && PRICE_SYM_RE.test(aria)) {
        var mAria = aria.match(PRICE_SYM_RE);
        if (mAria) return normSpace(mAria[0]);
      }
      var txt = normSpace(node.innerText || node.textContent || "");
      if (!txt || txt.length > 64) continue;
      if (PRICE_SYM_RE.test(txt)) {
        var m = txt.match(PRICE_SYM_RE);
        if (m) return normSpace(m[0]);
      }
    }
    var full = normSpace(card.innerText || card.textContent || "");
    var mFull = full.match(PRICE_SYM_RE);
    return mFull ? normSpace(mFull[0]) : "";
  }

  function extractCardExtras(card) {
    var origEl = card.querySelector('del, s, [class*="strike" i], [class*="compare" i], [class*="was-price" i], [class*="original-price" i]');
    var origTxt = origEl ? normSpace(origEl.innerText || origEl.textContent || "") : "";
    if (origTxt && !PRICE_SYM_RE.test(origTxt)) origTxt = "";
    var colAttr = card.getAttribute && (card.getAttribute("data-color") || card.getAttribute("data-colour"));
    var colEl = !colAttr ? card.querySelector('[data-color], [class*="swatch" i], [class*="color" i]') : null;
    var colorVal = normSpace(colAttr || (colEl && (colEl.getAttribute("data-color") || colEl.getAttribute("aria-label") || colEl.getAttribute("title") || "")) || "");
    var szAttr = card.getAttribute && card.getAttribute("data-size");
    var szEl = !szAttr ? card.querySelector('[data-size], [class*="size" i]') : null;
    var sizeVal = normSpace(szAttr || (szEl && (szEl.getAttribute("data-size") || szEl.innerText || szEl.textContent || "")) || "");
    return {
      original_price_text: origTxt.slice(0, 48),
      color: colorVal.slice(0, 40),
      size: sizeVal.slice(0, 32),
    };
  }

  function extractCardLink(card) {
    if (card.matches && card.matches("a[href]")) {
      return absUrl(card.getAttribute("href") || card.href);
    }
    var anchors = card.querySelectorAll("a[href]");
    for (var i = 0; i < anchors.length; i++) {
      var u = absUrl(anchors[i].getAttribute("href") || anchors[i].href);
      if (u) return u;
    }
    return "";
  }

  // Tier 2: Product markup (generic attributes and generic product-card classes, zero site names)
  function extractProductMarkup() {
    var sel = [
      '[itemtype*="Product" i]',
      "[data-product-id]",
      "[data-item-id]",
      "[data-sku]",
      '[data-testid*="product" i]',
      '[data-component*="product" i]',
      '[class*="product-card" i]',
      '[class*="product-tile" i]',
      '[class*="product-item" i]',
      '[class*="productCard" i]',
      '[class*="productTile" i]',
      'article[class*="product" i]',
      'li[class*="product" i]',
    ].join(", ");
    var nodes = Array.from(document.querySelectorAll(sel));
    var out = [];
    var seenCards = new Set();
    for (var i = 0; i < nodes.length && out.length < MAX_RECORDS; i++) {
      var node = nodes[i];
      if (!node || (node.closest && node.closest("header, nav, footer"))) continue;
      var hasMatchingAncestor = false;
      var p = node.parentElement;
      while (p && p !== document.body) {
        if (seenCards.has(p)) {
          hasMatchingAncestor = true;
          break;
        }
        p = p.parentElement;
      }
      if (hasMatchingAncestor) continue;
      var linkUrl = extractCardLink(node);
      var title = extractTitleFromCard(node);
      var imgUrl = extractImageUrl(node);
      var pTxt = extractPriceTextFromCard(node);
      if (!title || (!linkUrl && !imgUrl)) continue;
      seenCards.add(node);

      var brandEl = node.querySelector('[class*="brand" i], [data-testid*="brand" i]');
      var availEl = node.querySelector('[class*="stock" i], [class*="availability" i]');
      var extras = extractCardExtras(node);
      var rec = buildRecord(
        {
          title: title,
          brand: brandEl ? brandEl.innerText || brandEl.textContent || "" : "",
          price_text: pTxt,
          original_price_text: extras.original_price_text,
          image_url: imgUrl,
          product_url: linkUrl,
          availability: availEl ? availEl.innerText || availEl.textContent || "" : "",
          color: extras.color,
          size: extras.size,
        },
        "product_markup"
      );
      if (rec) out.push(rec);
    }
    return out;
  }

  // Tier 3: Generic repeated sibling-listing detector
  function extractRepeatedListings() {
    var containers = Array.from(document.querySelectorAll("ul, ol, div, section, main"));
    var bestCluster = [];
    var bestScore = 0;
    var checked = 0;
    var shopCueRe = /\b(?:product|catalog|catalogue|search-result|grid|merchant|store|shop|item-list|listing|add-to-cart)\b/i;
    for (var i = 0; i < containers.length && checked < 260; i++) {
      var box = containers[i];
      if (!box || !box.children || box.children.length < 4) continue;
      if (box.closest && box.closest("header, nav, footer")) continue;
      checked++;
      var boxMeta = String((box.className || "") + " " + (box.id || "") + " " + (box.getAttribute && (box.getAttribute("data-testid") || "") || ""));
      var hasContainerShopCue = shopCueRe.test(boxMeta);
      var candList = [];
      var withPrice = 0;
      var seenUrls = new Set();
      for (var c = 0; c < box.children.length && candList.length < MAX_RECORDS; c++) {
        var child = box.children[c];
        if (!child || child.nodeType !== 1) continue;
        var tag = String(child.tagName || "").toLowerCase();
        if (tag === "script" || tag === "style" || tag === "header" || tag === "nav" || tag === "footer") continue;
        var url = extractCardLink(child);
        var imgUrl = extractImageUrl(child);
        var title = extractTitleFromCard(child);
        if (!url || !imgUrl || !title || title.length < 4) continue;
        if (seenUrls.has(url)) continue;
        seenUrls.add(url);
        var pTxt = extractPriceTextFromCard(child);
        if (pTxt) withPrice++;
        var extras = extractCardExtras(child);
        var rec = buildRecord(
          {
            title: title,
            price_text: pTxt,
            original_price_text: extras.original_price_text,
            image_url: imgUrl,
            product_url: url,
            color: extras.color,
            size: extras.size,
          },
          "generic_repeated_listing"
        );
        if (rec) candList.push(rec);
      }
      if (candList.length >= 4 && (withPrice >= 1 || hasContainerShopCue)) {
        var score = candList.length + withPrice * 2;
        if (score > bestScore) {
          bestScore = score;
          bestCluster = candList;
        }
      }
    }
    return bestCluster;
  }

  function dedupeProducts(records) {
    var out = [];
    var seen = new Set();
    for (var i = 0; i < records.length && out.length < MAX_RECORDS; i++) {
      var r = records[i];
      var key = (r.product_url && r.product_url !== r.source_url ? r.product_url : r.title.toLowerCase() + "|" + r.price_text);
      if (seen.has(key)) continue;
      seen.add(key);
      out.push(r);
    }
    return out;
  }

  // G1 Challenge / Consent / Login Wall detection (read-only)
  function detectGate(candidateCount) {
    var markers = [];
    var lowTitle = normSpace(document.title || "").toLowerCase();
    var bodyRaw = document.body ? (document.body.innerText || document.body.textContent || "") : "";
    var lowBody = normSpace(bodyRaw).toLowerCase().slice(0, 6000);
    var hostLow = String(window.location.hostname || "").toLowerCase();

    var passInputs = document.querySelectorAll('input[type="password"]');
    for (var p = 0; p < passInputs.length; p++) {
      if (isElementVisible(passInputs[p])) {
        markers.push("visible_password_input");
        return { reason: "login_wall", markers: markers };
      }
    }

    var captchaNodes = document.querySelectorAll(
      'iframe[src*="recaptcha" i], iframe[src*="hcaptcha" i], iframe[src*="challenges.cloudflare.com" i], .cf-turnstile, [data-sitekey], #px-captcha'
    );
    if (captchaNodes.length > 0) {
      markers.push("captcha_widget");
      return { reason: "bot_challenge", markers: markers };
    }

    if (/(just a moment|access denied|attention required|security check|robot check)/i.test(lowTitle)) {
      markers.push("challenge_title");
      return { reason: "bot_challenge", markers: markers };
    }

    if (
      /(verify you are human|complete the captcha|i am not a robot|unusual traffic from your computer|checking your browser before accessing|enable javascript and cookies to continue)/i.test(lowBody) &&
      candidateCount < 4
    ) {
      markers.push("challenge_body_text");
      return { reason: "bot_challenge", markers: markers };
    }

    if (hostLow.indexOf("consent.") === 0) {
      markers.push("consent_subdomain");
      return { reason: "consent_wall", markers: markers };
    }

    var vw = window.innerWidth || 0;
    var vh = window.innerHeight || 0;
    var consentDialogs = document.querySelectorAll(
      '[role="dialog"], [aria-modal="true"], [id*="consent" i], [class*="consent" i], [id*="sp_message" i], [class*="cookie-wall" i]'
    );
    for (var c = 0; c < consentDialogs.length; c++) {
      var dlg = consentDialogs[c];
      if (!isElementVisible(dlg)) continue;
      var dlgTxt = normSpace(dlg.innerText || dlg.textContent || "").toLowerCase();
      if (!/(before you continue|accept all|alle akzeptieren|agree|consent|zustimmen|cookie settings|datenschutzeinstellungen|manage preferences)/i.test(dlgTxt)) {
        continue;
      }
      var rect = dlg.getBoundingClientRect ? dlg.getBoundingClientRect() : null;
      var coversLargeArea = rect && vw >= 100 && vh >= 100 && rect.width >= vw * 0.45 && rect.height >= vh * 0.35;
      if (coversLargeArea || (candidateCount < 4 && dlgTxt.indexOf("before you continue") !== -1)) {
        markers.push("blocking_consent_dialog");
        return { reason: "consent_wall", markers: markers };
      }
    }

    if (
      candidateCount < 4 &&
      lowBody.length > 0 &&
      lowBody.length < 3200 &&
      /(before you continue to|accept all and continue|consent to cookies)/i.test(lowBody)
    ) {
      markers.push("consent_fullpage_text");
      return { reason: "consent_wall", markers: markers };
    }

    return null;
  }

  try {
    if (window.top !== window.self) {
      return JSON.stringify({
        ok: false,
        script_version: SCRIPT_VERSION,
        status: "error",
        error: "Top-frame required.",
        url: String(window.location.href || ""),
      });
    }
    if (expectedOrigin && String(window.location.origin || "") !== String(expectedOrigin)) {
      return JSON.stringify({
        ok: false,
        script_version: SCRIPT_VERSION,
        status: "error",
        error: "Origin mismatch.",
        url: String(window.location.href || ""),
      });
    }

    var t1 = dedupeProducts(extractStructuredData());
    var t2 = t1.length >= 4 ? [] : dedupeProducts(extractProductMarkup());
    var t3 = t1.length >= 4 || t2.length >= 4 ? [] : dedupeProducts(extractRepeatedListings());

    var chosen = [];
    var tierUsed = "none";
    if (t1.length >= 4) {
      chosen = t1;
      tierUsed = "structured_data";
    } else if (t2.length >= 4) {
      chosen = t2;
      tierUsed = "product_markup";
    } else if (t3.length >= 4) {
      chosen = t3;
      tierUsed = "generic_repeated_listing";
    } else if (t1.length > 0 || t2.length > 0 || t3.length > 0) {
      var bestSmall = t1;
      var bestTier = "structured_data";
      if (t2.length > bestSmall.length) {
        bestSmall = t2;
        bestTier = "product_markup";
      }
      if (t3.length > bestSmall.length) {
        bestSmall = t3;
        bestTier = "generic_repeated_listing";
      }
      chosen = bestSmall;
      tierUsed = bestSmall.length > 0 ? bestTier : "none";
    }

    var gate = detectGate(chosen.length);
    if (gate) {
      return JSON.stringify({
        ok: true,
        script_version: SCRIPT_VERSION,
        url: String(window.location.href || ""),
        title: String(document.title || ""),
        captured_at: CAPTURED_AT,
        status: "needs_user",
        challenge_reason: gate.reason,
        challenge_markers: gate.markers,
        tier_used: "none",
        products: [],
        product_count: 0,
        price_count: 0,
        image_count: 0,
        has_next_page: false,
        next_page_url: "",
        document_hidden: Boolean(document.hidden),
        visibility_state: String(document.visibilityState || ""),
        ready_state: String(document.readyState || ""),
      });
    }

    var priceCount = 0;
    var imageCount = 0;
    for (var idx = 0; idx < chosen.length; idx++) {
      if (chosen[idx].price_amount !== null) priceCount++;
      if (chosen[idx].image_url) imageCount++;
    }
    var nextUrl = detectNextPageUrl();
    var status = chosen.length >= 4 ? "captured" : "no_products";

    return JSON.stringify({
      ok: true,
      script_version: SCRIPT_VERSION,
      url: String(window.location.href || ""),
      title: String(document.title || ""),
      captured_at: CAPTURED_AT,
      status: status,
      challenge_reason: "",
      challenge_markers: [],
      tier_used: tierUsed,
      products: chosen,
      product_count: chosen.length,
      price_count: priceCount,
      image_count: imageCount,
      has_next_page: Boolean(nextUrl),
      next_page_url: nextUrl,
      document_hidden: Boolean(document.hidden),
      visibility_state: String(document.visibilityState || ""),
      ready_state: String(document.readyState || ""),
    });
  } catch (e) {
    return JSON.stringify({
      ok: false,
      script_version: SCRIPT_VERSION,
      status: "error",
      error: String(e),
      url: String(window.location.href || ""),
    });
  }
})(__SATZ_SHOP_ORIGIN__);
