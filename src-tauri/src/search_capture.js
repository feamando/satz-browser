// Satz fixed read-only search results capture (v0.44 Browser Search Capture).
// Injected into the hidden, private search-capture webview by `run_search_capture_impl`.
// The only inputs are two JSON literals substituted by the shell: the selector data sent by the sidecar
// (`satz_search_capture.bridge_rules`) and an include-html flag. Strictly read-only: it never clicks, submits,
// scrolls, focuses, types, mutates the DOM, accepts consent or follows links (guardrails G3, G4).
(function (rules, includeHtml) {
  "use strict";
  var SCRIPT_VERSION = "v0.44-1";
  var TITLE_MAX = 200;
  var SNIPPET_MAX = 400;
  var HTML_MAX = 600000;
  rules = rules && typeof rules === "object" ? rules : {};
  var maxItems = Math.max(1, Math.min(40, Number(rules.max_items) || 20));

  function q(root, sel) {
    if (!root || !sel) return [];
    try {
      return Array.prototype.slice.call(root.querySelectorAll(String(sel)));
    } catch (_) {
      return [];
    }
  }
  function first(root, sel) {
    var all = q(root, sel);
    return all.length ? all[0] : null;
  }
  function txt(el, cap) {
    return el ? String(el.textContent || "").replace(/\s+/g, " ").trim().slice(0, cap) : "";
  }
  function anchorFor(el) {
    if (!el) return null;
    if (String(el.tagName || "").toLowerCase() === "a") return el;
    var up = el.closest ? el.closest("a[href]") : null;
    if (up) return up;
    return el.querySelector ? el.querySelector("a[href]") : null;
  }
  function hrefOf(a) {
    if (!a) return "";
    var h = "";
    try {
      h = String(a.href || a.getAttribute("href") || "");
    } catch (_) {
      h = "";
    }
    return /^https?:\/\//i.test(h) ? h : "";
  }
  function inSkip(el, skip) {
    for (var i = 0; i < skip.length; i++) {
      if (skip[i] === el || (skip[i].contains && skip[i].contains(el))) return true;
    }
    return false;
  }

  function extract(rule) {
    var items = [];
    var skip = q(document, rule.skip);
    if (rule.result) {
      var boxes = q(document, rule.result);
      boxes = boxes.filter(function (b) {
        for (var i = 0; i < boxes.length; i++) {
          if (boxes[i] !== b && boxes[i].contains(b)) return false;
        }
        return true;
      });
      for (var i = 0; i < boxes.length && items.length < maxItems; i++) {
        var box = boxes[i];
        if (inSkip(box, skip)) continue;
        var tEl = first(box, rule.title);
        var lEl = rule.link ? first(box, rule.link) : null;
        if (!lEl && (rule.link_from_title || !rule.link)) lEl = anchorFor(tEl);
        var href = hrefOf(lEl);
        if (!href) continue;
        items.push({
          title: txt(tEl || lEl, TITLE_MAX),
          url: href,
          snippet: txt(first(box, rule.snippet), SNIPPET_MAX),
        });
      }
      return items;
    }
    var heads = q(document, rule.title);
    for (var j = 0; j < heads.length && items.length < maxItems; j++) {
      var h = heads[j];
      if (inSkip(h, skip)) continue;
      var a = anchorFor(h);
      var u = hrefOf(a);
      if (!u) continue;
      var block = h.parentElement;
      if (block && String(block.tagName || "").toLowerCase() === "a") block = block.parentElement;
      var full = txt(block, 2000);
      var head = txt(h, 2000);
      items.push({ title: head.slice(0, TITLE_MAX), url: u, snippet: full.replace(head, "").trim().slice(0, SNIPPET_MAX) });
    }
    return items;
  }

  function detectWall(hasResults) {
    var walls = rules.walls || {};
    var href = String(location.href || "").toLowerCase();
    var bodyText = "";
    if (!hasResults) {
      try {
        bodyText = String((document.body && document.body.innerText) || "").slice(0, 20000).toLowerCase();
      } catch (_) {
        bodyText = "";
      }
    }
    var kinds = ["challenge", "consent", "login"];
    for (var k = 0; k < kinds.length; k++) {
      var spec = walls[kinds[k]] || {};
      var urls = spec.url || [];
      for (var a = 0; a < urls.length; a++) if (urls[a] && href.indexOf(String(urls[a]).toLowerCase()) >= 0) return kinds[k];
      var sels = spec.selectors || [];
      for (var b = 0; b < sels.length; b++) {
        if (first(document, sels[b])) {
          if (kinds[k] === "login" && hasResults) continue;
          return kinds[k];
        }
      }
      if (!hasResults) {
        var texts = spec.text || [];
        for (var c = 0; c < texts.length; c++) if (texts[c] && bodyText.indexOf(String(texts[c]).toLowerCase()) >= 0) return kinds[k];
      }
    }
    return "";
  }

  var out = {
    v: SCRIPT_VERSION,
    ready_state: String(document.readyState || ""),
    href: String(location.href || ""),
    title: String(document.title || "").slice(0, 300),
    ready: false,
    status: "pending",
    items: [],
  };
  try {
    out.ready = rules.ready ? !!first(document, rules.ready) : false;
    var items = extract(rules);
    if (!items.length && rules.generic) items = extract(rules.generic);
    var wall = detectWall(items.length > 0);
    if (wall) {
      out.status = wall;
    } else if (items.length) {
      out.status = "ok";
      out.items = items;
    }
    if (includeHtml) {
      out.html = String((document.documentElement && document.documentElement.outerHTML) || "").slice(0, HTML_MAX);
    }
  } catch (_) {
    out.status = "pending";
  }
  return JSON.stringify(out);
})(__SATZ_SEARCH_RULES__, __SATZ_SEARCH_INCLUDE_HTML__);
