// Satz find-in-page engine (v0.24 F1). Injected by `find_in_tab` with three JSON literals substituted for the
// markers below: the operation ("search" | "next" | "prev" | "clear"), the query string and the match-case flag.
// Read-only on page data: highlights use the CSS Custom Highlight API (no DOM mutation). Engines without it get
// temporary <mark data-satz-find> wrappers that "clear" removes completely. The page cannot call this code.
(function (op, query, matchCase) {
  "use strict";
  var MAX = 2000;
  var NS = "__satzFind";
  var SKIP = { SCRIPT: 1, STYLE: 1, NOSCRIPT: 1, TEXTAREA: 1, TEMPLATE: 1, SVG: 1, IFRAME: 1, OBJECT: 1, SELECT: 1, OPTION: 1 };
  var st = window[NS] || (window[NS] = { matches: [], index: -1, query: "", matchCase: false, marks: [], docs: [] });

  function out(extra) {
    var r = { ok: true, total: st.matches.length, index: st.matches.length ? st.index + 1 : 0, capped: st.matches.length >= MAX };
    for (var k in extra) r[k] = extra[k];
    return JSON.stringify(r);
  }

  function hasHighlights(win) {
    try {
      return !!(win.CSS && win.CSS.highlights && typeof win.Highlight === "function");
    } catch (e) {
      return false;
    }
  }

  function ensureStyle(doc) {
    if (doc.getElementById("satz-find-style")) return;
    var s = doc.createElement("style");
    s.id = "satz-find-style";
    s.textContent =
      "::highlight(satz-find){background-color:Mark;color:MarkText}" +
      "::highlight(satz-find-active){background-color:orange;color:black}" +
      "mark[data-satz-find]{background-color:Mark;color:MarkText;padding:0;margin:0}" +
      "mark[data-satz-find-active]{background-color:orange;color:black}";
    (doc.head || doc.documentElement).appendChild(s);
  }

  function clearAll() {
    for (var i = 0; i < st.docs.length; i++) {
      var d = st.docs[i];
      try {
        var w = d.defaultView;
        if (hasHighlights(w)) {
          w.CSS.highlights.delete("satz-find");
          w.CSS.highlights.delete("satz-find-active");
        }
        var sty = d.getElementById("satz-find-style");
        if (sty) sty.remove();
      } catch (e) {}
    }
    for (var j = st.marks.length - 1; j >= 0; j--) {
      var m = st.marks[j];
      var p = m.parentNode;
      if (!p) continue;
      while (m.firstChild) p.insertBefore(m.firstChild, m);
      p.removeChild(m);
      try {
        p.normalize();
      } catch (e) {}
    }
    st.matches = [];
    st.marks = [];
    st.docs = [];
    st.index = -1;
  }

  function visible(el, win) {
    for (var e = el; e && e.nodeType === 1; e = e.parentElement) {
      if (SKIP[e.tagName.toUpperCase()]) return false;
      if (e.hidden) return false;
    }
    try {
      var cs = win.getComputedStyle(el);
      if (cs.display === "none" || cs.visibility === "hidden" || cs.visibility === "collapse") return false;
    } catch (e) {}
    return el.getClientRects().length > 0;
  }

  // Fold for matching: strip diacritics (NFD + combining marks), lowercase unless match-case. Returns the folded
  // string and, per folded char, the offset in the original string it came from.
  function fold(s) {
    var f = "";
    var map = [];
    for (var i = 0; i < s.length; i++) {
      var ch = s.charAt(i);
      var code = s.charCodeAt(i);
      if (code >= 0xd800 && code <= 0xdbff && i + 1 < s.length) {
        ch = s.substr(i, 2);
      }
      var g = ch.normalize("NFD").replace(/[̀-ͯ]/g, "");
      if (!matchCase) g = g.toLowerCase();
      for (var k = 0; k < g.length; k++) {
        f += g.charAt(k);
        map.push(i);
      }
      if (ch.length === 2) i++;
    }
    return { s: f, map: map };
  }

  function collectDocs() {
    var docs = [document];
    var skipped = 0;
    var frames = document.querySelectorAll("iframe, frame");
    for (var i = 0; i < frames.length; i++) {
      try {
        var d = frames[i].contentDocument;
        if (d && d.body) docs.push(d);
        else skipped++;
      } catch (e) {
        skipped++; // cross-origin: not readable, by design
      }
    }
    return { docs: docs, skipped: skipped };
  }

  function search() {
    clearAll();
    st.query = query;
    st.matchCase = !!matchCase;
    var needle = fold(query).s;
    if (!needle.trim()) return out({ skipped_frames: 0 });
    var cd = collectDocs();
    var firstBelowViewport = -1;
    for (var di = 0; di < cd.docs.length && st.matches.length < MAX; di++) {
      var doc = cd.docs[di];
      var win = doc.defaultView || window;
      var root = doc.body || doc.documentElement;
      if (!root) continue;
      var walker = doc.createTreeWalker(root, 4 /* SHOW_TEXT */, null);
      var nodes = [];
      var starts = [];
      var text = "";
      var visCache = new Map();
      for (var n = walker.nextNode(); n; n = walker.nextNode()) {
        var pe = n.parentElement;
        if (!pe || !n.nodeValue) continue;
        var v = visCache.get(pe);
        if (v === undefined) {
          v = visible(pe, win);
          visCache.set(pe, v);
        }
        if (!v) continue;
        nodes.push(n);
        starts.push(text.length);
        text += n.nodeValue;
      }
      if (!nodes.length) continue;
      var folded = fold(text);
      var hay = folded.s;
      var map = folded.map;
      var from = 0;
      var docMatches = [];
      while (st.matches.length + docMatches.length < MAX) {
        var at = hay.indexOf(needle, from);
        if (at < 0) break;
        var oStart = map[at];
        var oEnd = map[at + needle.length - 1] + 1;
        var r = locate(nodes, starts, oStart, oEnd, doc);
        if (r) docMatches.push(r);
        from = at + Math.max(1, needle.length);
      }
      if (!docMatches.length) continue;
      st.docs.push(doc);
      ensureStyle(doc);
      for (var mi = 0; mi < docMatches.length; mi++) {
        st.matches.push(docMatches[mi]);
      }
    }
    if (!hasHighlights(window)) {
      wrapMarks();
    }
    if (st.matches.length) {
      for (var q = 0; q < st.matches.length; q++) {
        try {
          var rect = st.matches[q].range.getBoundingClientRect();
          if (st.matches[q].doc === document && rect.bottom >= 0) {
            firstBelowViewport = q;
            break;
          }
        } catch (e) {}
      }
      st.index = firstBelowViewport >= 0 ? firstBelowViewport : 0;
      paint();
    }
    return out({ skipped_frames: cd.skipped });
  }

  function locate(nodes, starts, oStart, oEnd, doc) {
    var lo = 0;
    var hi = nodes.length - 1;
    while (lo < hi) {
      var mid = (lo + hi + 1) >> 1;
      if (starts[mid] <= oStart) lo = mid;
      else hi = mid - 1;
    }
    var si = lo;
    var ei = si;
    while (ei + 1 < nodes.length && starts[ei + 1] < oEnd) ei++;
    try {
      var range = doc.createRange();
      range.setStart(nodes[si], oStart - starts[si]);
      range.setEnd(nodes[ei], oEnd - starts[ei]);
      return { range: range, doc: doc, segs: segments(nodes, starts, si, ei, oStart, oEnd) };
    } catch (e) {
      return null;
    }
  }

  function segments(nodes, starts, si, ei, oStart, oEnd) {
    var segs = [];
    for (var i = si; i <= ei; i++) {
      var a = Math.max(0, oStart - starts[i]);
      var b = Math.min(nodes[i].nodeValue.length, oEnd - starts[i]);
      if (b > a) segs.push({ node: nodes[i], start: a, end: b });
    }
    return segs;
  }

  // Fallback for engines without CSS Custom Highlights: wrap each segment in a temporary <mark>. Processed in
  // reverse document order so earlier offsets stay valid while text nodes are split.
  function wrapMarks() {
    var all = [];
    for (var i = 0; i < st.matches.length; i++) {
      for (var j = 0; j < st.matches[i].segs.length; j++) all.push({ m: i, seg: st.matches[i].segs[j], ord: j });
    }
    all.reverse();
    var perMatch = st.matches.map(function () {
      return [];
    });
    for (var k = 0; k < all.length; k++) {
      var seg = all[k].seg;
      try {
        var node = seg.node;
        if (seg.end < node.nodeValue.length) node.splitText(seg.end);
        var mid = seg.start > 0 ? node.splitText(seg.start) : node;
        var mark = mid.ownerDocument.createElement("mark");
        mark.setAttribute("data-satz-find", "");
        mid.parentNode.insertBefore(mark, mid);
        mark.appendChild(mid);
        st.marks.push(mark);
        perMatch[all[k].m].unshift(mark);
      } catch (e) {}
    }
    for (var q = 0; q < st.matches.length; q++) st.matches[q].markEls = perMatch[q];
  }

  function paint() {
    var useHl = hasHighlights(window);
    if (useHl) {
      var byDoc = new Map();
      for (var i = 0; i < st.matches.length; i++) {
        var m = st.matches[i];
        if (!byDoc.has(m.doc)) byDoc.set(m.doc, { all: [], active: [] });
        var bucket = byDoc.get(m.doc);
        if (i === st.index) bucket.active.push(m.range);
        else bucket.all.push(m.range);
      }
      byDoc.forEach(function (b, d) {
        var w = d.defaultView;
        if (!hasHighlights(w)) return;
        var hAll = new w.Highlight();
        for (var x = 0; x < b.all.length; x++) hAll.add(b.all[x]);
        var hAct = new w.Highlight();
        for (var y = 0; y < b.active.length; y++) hAct.add(b.active[y]);
        hAct.priority = 1;
        w.CSS.highlights.set("satz-find", hAll);
        w.CSS.highlights.set("satz-find-active", hAct);
      });
    } else {
      for (var j = 0; j < st.matches.length; j++) {
        var els = st.matches[j].markEls || [];
        for (var e = 0; e < els.length; e++) {
          if (j === st.index) els[e].setAttribute("data-satz-find-active", "");
          else els[e].removeAttribute("data-satz-find-active");
        }
      }
    }
    var cur = st.matches[st.index];
    if (!cur) return;
    try {
      var target = cur.range.startContainer.parentElement;
      if (target && target.scrollIntoView) target.scrollIntoView({ block: "center", inline: "nearest" });
    } catch (e) {}
  }

  function stale() {
    if (!st.matches.length) return true;
    var c = st.matches[Math.max(0, st.index)];
    return !c || !c.range.startContainer.isConnected;
  }

  try {
    if (op === "clear") {
      clearAll();
      return out({});
    }
    if (op === "search" || st.query !== query || st.matchCase !== !!matchCase || stale()) {
      var res = search();
      if (op === "prev" && st.matches.length) {
        st.index = (st.index - 1 + st.matches.length) % st.matches.length;
        paint();
        return out({});
      }
      return res;
    }
    if (!st.matches.length) return out({});
    st.index = op === "prev" ? (st.index - 1 + st.matches.length) % st.matches.length : (st.index + 1) % st.matches.length;
    paint();
    return out({});
  } catch (err) {
    return JSON.stringify({ ok: false, error: String((err && err.message) || err), total: 0, index: 0 });
  }
})(__SATZ_FIND_OP__, __SATZ_FIND_QUERY__, __SATZ_FIND_CASE__);
