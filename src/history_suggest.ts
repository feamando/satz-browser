/**
 * v0.41 Browsing History & Autosuggest: client side suggestion engine.
 *
 * - Command bar / start bar: sections Top hit (1), Requests and searches (<=3), Pages (<=4),
 *   Search suggestions (remote, opt-in), then today's routes in their existing order.
 * - Address bar: ARIA combobox with a flat `molecule.suggest_listbox` (<=8 rows) and inline completion.
 *
 * Everything sits behind `history.v1`. Nothing renders and no request is made while locked;
 * guest sessions only see their own open tabs. Caches live in JS memory and are cleared on lock
 * and profile switch (`clearHistorySuggestCaches`).
 */
import {
  apiCaptureTabSnapshot,
  isHistoryRequestBlocked,
  sidecarHistoryGetSettings,
  sidecarHistoryHide,
  sidecarHistoryRemoteSuggest,
  sidecarHistorySuggest,
  sidecarHistoryTop,
} from "./api";
import { icon } from "./design-system/icons";
import { bindFaviconFallbacks, renderSiteFaviconHtml } from "./favicon";
import { t } from "./i18n";
import {
  escapeHtml,
  extractDomain,
  getSearchEngineLabel,
  isAppLocked,
  isGuestSession,
  isHistoryV1Enabled,
  isLikelyUrlToken,
  state,
} from "./state";
import type {
  CommandBarRoute,
  HistoryInlineCompletion,
  HistoryQueryRoute,
  HistorySuggestItem,
  HistorySuggestResponse,
  NavSource,
} from "./types";

export type SuggestContext = "command" | "start" | "address";

/** D11 numbers (v1.md §2.4). */
export const SUGGEST_DEBOUNCE_MS = 40;
const CAP_TOP_HIT = 1;
const CAP_QUERIES = 3;
const CAP_PAGES = 4;
const CAP_ADDRESS = 8;
const CAP_REMOTE = 4;
const BOOKMARK_BOOST = 1.2;
const OPEN_TAB_BOOST = 1.5;
const LOCAL_BASE_FRECENCY = 30;
const TOP_SNAPSHOT_TTL_MS = 60_000;

interface LiveResult {
  q: string;
  resp: HistorySuggestResponse;
  remote: string[];
}

const live: Record<SuggestContext, LiveResult | null> = { command: null, start: null, address: null };
const timers: Partial<Record<SuggestContext, number>> = {};
const aborts: Partial<Record<SuggestContext, AbortController>> = {};
const remoteCache = new Map<string, string[]>();
const hiddenKeys = new Set<string>();
let topSnapshot: HistorySuggestItem[] | null = null;
let topSnapshotAt = 0;
let topSnapshotPromise: Promise<void> | null = null;
let cacheEpoch = 0;

export function isHistorySuggestActive(): boolean {
  return isHistoryV1Enabled() && !isAppLocked() && !state.lock.locked;
}

// ---------------------------------------------------------------------------
// Caches
// ---------------------------------------------------------------------------

/** Prefetch the top-50-by-frecency snapshot so the first keystroke needs no request. */
export function prefetchHistoryTopSnapshot(force = false): Promise<void> {
  if (isHistoryRequestBlocked()) return Promise.resolve();
  if (!force && topSnapshot && Date.now() - topSnapshotAt < TOP_SNAPSHOT_TTL_MS) return Promise.resolve();
  if (topSnapshotPromise) return topSnapshotPromise;
  const epoch = cacheEpoch;
  topSnapshotPromise = (async () => {
    const [items, settings] = await Promise.all([
      sidecarHistoryTop(50),
      state.historySettings ? Promise.resolve(null) : sidecarHistoryGetSettings(),
    ]);
    if (settings && epoch === cacheEpoch && !isHistoryRequestBlocked()) state.historySettings = settings;
    if (epoch === cacheEpoch && !isHistoryRequestBlocked()) {
      topSnapshot = items;
      topSnapshotAt = Date.now();
    }
  })().finally(() => {
    topSnapshotPromise = null;
  });
  return topSnapshotPromise;
}

/** Drop every in-memory history cache (lock, profile switch, guest switch). */
export function clearHistorySuggestCaches(): void {
  cacheEpoch += 1;
  topSnapshot = null;
  topSnapshotAt = 0;
  live.command = null;
  live.start = null;
  live.address = null;
  remoteCache.clear();
  hiddenKeys.clear();
  for (const ctx of Object.keys(timers) as SuggestContext[]) {
    const id = timers[ctx];
    if (id !== undefined) window.clearTimeout(id);
    delete timers[ctx];
  }
  for (const ctx of Object.keys(aborts) as SuggestContext[]) {
    aborts[ctx]?.abort();
    delete aborts[ctx];
  }
  closeAddressSuggest({ silent: true });
}

/** Test/probe helper: true when the top snapshot is loaded. */
export function hasHistoryTopSnapshot(): boolean {
  return Array.isArray(topSnapshot);
}

function hideKey(kind: string, id: number | undefined): string {
  return `${kind}:${id ?? ""}`;
}

function isHiddenItem(it: HistorySuggestItem): boolean {
  return hiddenKeys.has(hideKey(it.kind === "history_query" ? "query" : "url", it.id));
}

function shouldFetchRemote(q: string, context: SuggestContext): boolean {
  if (!state.historySettings?.remote_suggest) return false;
  if (q.length <= 2 || q.includes("@")) return false;
  if (context !== "address" && context !== "command" && context !== "start") return false;
  if (!q.includes(" ") && isLikelyUrlToken(q)) return false;
  return true;
}

/** Debounced (40 ms) fetch with AbortController; `onUpdate(q)` fires when live results for `q` land. */
export function scheduleHistorySuggest(context: SuggestContext, rawQ: string, onUpdate: (q: string) => void): void {
  const prev = timers[context];
  if (prev !== undefined) window.clearTimeout(prev);
  delete timers[context];
  const q = rawQ.trim();
  if (!q || isHistoryRequestBlocked()) return;
  if (live[context]?.q === q) return;
  const epoch = cacheEpoch;
  void prefetchHistoryTopSnapshot();
  timers[context] = window.setTimeout(() => {
    delete timers[context];
    aborts[context]?.abort();
    const ctrl = new AbortController();
    aborts[context] = ctrl;
    const mailContext = /^mail\b/i.test(q);
    const wantRemote = shouldFetchRemote(q, context);
    const cachedRemote = remoteCache.get(q);
    void (async () => {
      const [resp, remote] = await Promise.all([
        sidecarHistorySuggest(q, context, {
          limit: CAP_ADDRESS,
          conversationId: state.activeDetail?.conversation.id,
          mailContext,
          signal: ctrl.signal,
        }),
        wantRemote
          ? cachedRemote
            ? Promise.resolve(cachedRemote)
            : sidecarHistoryRemoteSuggest(q, { signal: ctrl.signal, mailContext }).then((r) => r.items)
          : Promise.resolve([] as string[]),
      ]);
      if (ctrl.signal.aborted || epoch !== cacheEpoch || isHistoryRequestBlocked()) return;
      if (wantRemote && !cachedRemote) remoteCache.set(q, remote);
      live[context] = { q, resp, remote };
      onUpdate(q);
    })();
  }, SUGGEST_DEBOUNCE_MS);
}

// ---------------------------------------------------------------------------
// Local matching (snapshot, open tabs, bookmarks)
// ---------------------------------------------------------------------------

export function suggestUrlKey(raw: string): string {
  return String(raw || "")
    .trim()
    .toLowerCase()
    .replace(/#.*$/, "")
    .replace(/^[a-z][a-z0-9+.-]*:\/\//, "")
    .replace(/^www\./, "")
    .replace(/\/+$/, "");
}

/** Display form of a URL (scheme and `www.` dropped) plus the number of characters removed. */
function displayUrl(raw: string): { text: string; offset: number } {
  const m = /^(?:https?:\/\/)?(?:www\.)?/i.exec(raw || "");
  const offset = m ? m[0].length : 0;
  return { text: (raw || "").slice(offset), offset };
}

interface LocalMatch {
  quality: number;
  field: "title" | "url";
  ranges: Array<[number, number]>;
}

function localMatch(q: string, title: string, url: string): LocalMatch | null {
  const qn = q.trim().toLowerCase();
  if (!qn) return null;
  const titleL = (title || "").toLowerCase();
  const urlL = (url || "").toLowerCase();
  const disp = displayUrl(url).text.toLowerCase();
  const dispOffset = displayUrl(url).offset;
  if (qn.includes(" ")) {
    const toks = qn.split(/\s+/).filter(Boolean);
    if (!toks.every((tk) => titleL.includes(tk) || urlL.includes(tk))) return null;
    const ranges: Array<[number, number]> = [];
    for (const tk of toks) {
      const i = titleL.indexOf(tk);
      if (i >= 0) ranges.push([i, i + tk.length]);
    }
    return { quality: 0.5, field: "title", ranges };
  }
  if (disp.startsWith(qn)) return { quality: 1.0, field: "url", ranges: [[dispOffset, dispOffset + qn.length]] };
  const wordStart = new RegExp(`(?:^|[^\\p{L}\\p{N}])${qn.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}`, "u").exec(titleL);
  if (wordStart) {
    const s = wordStart.index + (wordStart[0].length - qn.length);
    return { quality: 0.8, field: "title", ranges: [[s, s + qn.length]] };
  }
  const ui = urlL.indexOf(qn);
  if (ui >= 0) return { quality: 0.6, field: "url", ranges: [[ui, ui + qn.length]] };
  const ti = titleL.indexOf(qn);
  if (ti >= 0) return { quality: 0.3, field: "title", ranges: [[ti, ti + qn.length]] };
  return null;
}

function suggestFromSnapshot(q: string, context: SuggestContext): HistorySuggestResponse {
  const snap = topSnapshot ?? [];
  const qn = q.trim().toLowerCase();
  const scored: HistorySuggestItem[] = [];
  for (const it of snap) {
    if (!it.url || isHiddenItem(it)) continue;
    const m = localMatch(qn, it.title || "", it.url);
    if (!m) continue;
    scored.push({
      ...it,
      score: m.quality * Math.log1p(Math.max(1, Number(it.score) || LOCAL_BASE_FRECENCY)),
      match_ranges: m.ranges,
      field: m.field,
      section: "pages",
    });
  }
  scored.sort((a, b) => b.score - a.score);
  if (context !== "address" && scored[0] && scored[0].field === "url" && scored[0].match_ranges.length > 0) {
    scored[0] = { ...scored[0], section: "top_hit" };
  }
  let inline: HistoryInlineCompletion | null = null;
  const allowInline = !qn.includes(" ") && !qn.includes("/") && !(context === "start" && qn.length < 2);
  if (allowInline) {
    for (const it of snap) {
      if (!it.url || it.sensitive || isHiddenItem(it)) continue;
      const host = extractDomain(it.url).replace(/^www\./, "");
      if (!host.startsWith(qn)) continue;
      if ((it.typed_count ?? 0) < 1 && (it.visit_count ?? 0) < 3) continue;
      inline = { completion: `${host}/`, url: `https://${host}/`, url_id: it.id };
      break;
    }
  }
  return { inline, items: scored.slice(0, CAP_ADDRESS) };
}

function getResultsFor(context: SuggestContext, q: string): { resp: HistorySuggestResponse; remote: string[]; source: "live" | "snapshot" } {
  const qq = q.trim();
  const l = live[context];
  if (l && l.q === qq) {
    return {
      resp: { ...l.resp, items: l.resp.items.filter((it) => !isHiddenItem(it)) },
      remote: l.remote,
      source: "live",
    };
  }
  return { resp: suggestFromSnapshot(qq, context), remote: remoteCache.get(qq) ?? [], source: "snapshot" };
}

// ---------------------------------------------------------------------------
// Route building
// ---------------------------------------------------------------------------

function queryRouteHint(route?: HistoryQueryRoute): string {
  switch (route) {
    case "web_search":
      return t("suggest.route_web_search", { engine: getSearchEngineLabel() });
    case "brain":
      return t("suggest.route_brain");
    case "news":
      return t("suggest.route_news");
    case "mail":
      return t("suggest.route_mail");
    case "notes":
      return t("suggest.route_notes");
    case "command":
      return t("suggest.route_command");
    default:
      return t("suggest.route_ask");
  }
}

function historyItemToRoute(it: HistorySuggestItem, section: CommandBarRoute["section"]): CommandBarRoute {
  if (it.kind === "history_query") {
    const q = it.query || it.title || "";
    return {
      kind: "history_query",
      label: q,
      title: q,
      destination: queryRouteHint(it.route),
      privacy: t("privacy.local_only"),
      leaves_machine: false,
      query: q,
      question: q,
      history_id: it.id,
      history_route: it.route ?? "ask",
      match_ranges: it.match_ranges ?? [],
      match_field: "query",
      section,
    };
  }
  const url = it.url || "";
  const dom = extractDomain(url);
  return {
    kind: "history_url",
    label: it.title || displayUrl(url).text,
    title: it.title || "",
    destination: url,
    privacy: t("privacy.loads_domain", { domain: dom }),
    leaves_machine: true,
    url,
    history_id: it.id,
    match_ranges: it.match_ranges ?? [],
    match_field: it.field === "url" ? "url" : "title",
    favicon_origin: it.favicon_origin,
    section,
  };
}

interface PageCandidate {
  route: CommandBarRoute;
  score: number;
  rank: number; // open tab 3, bookmark 2, history 1
}

function localOpenTabCandidates(q: string): PageCandidate[] {
  const detail = state.activeDetail;
  if (!detail) return [];
  const out: PageCandidate[] = [];
  for (const tab of detail.tabs) {
    if (!tab.is_open || tab.kind !== "site" || !/^https?:\/\//i.test(tab.url)) continue;
    const m = localMatch(q, tab.title || "", tab.url);
    if (!m) continue;
    out.push({
      rank: 3,
      score: m.quality * OPEN_TAB_BOOST * Math.log1p(LOCAL_BASE_FRECENCY),
      route: {
        kind: "open_tab",
        label: tab.title || displayUrl(tab.url).text,
        title: tab.title || "",
        destination: tab.url,
        privacy: t("privacy.local_only"),
        leaves_machine: false,
        url: tab.url,
        tab_id: tab.id,
        conversation_id: detail.conversation.id,
        match_ranges: m.ranges,
        match_field: m.field,
        section: "pages",
      },
    });
  }
  return out;
}

function localBookmarkCandidates(q: string): PageCandidate[] {
  const out: PageCandidate[] = [];
  for (const b of state.bookmarks) {
    if (!/^https?:\/\//i.test(b.url)) continue;
    const m = localMatch(q, b.title || "", b.url);
    if (!m) continue;
    out.push({
      rank: 2,
      score: m.quality * BOOKMARK_BOOST * Math.log1p(LOCAL_BASE_FRECENCY),
      route: {
        kind: "bookmark",
        label: b.title || displayUrl(b.url).text,
        title: b.title || "",
        destination: b.url,
        privacy: t("privacy.loads_domain", { domain: extractDomain(b.url) }),
        leaves_machine: true,
        url: b.url,
        match_ranges: m.ranges,
        match_field: m.field,
        section: "pages",
      },
    });
  }
  return out;
}

/** Dedupe by URL key keeping open tab > bookmark > history; bookmark rows inherit the history score x 1.2. */
function mergePages(cands: PageCandidate[]): PageCandidate[] {
  const byKey = new Map<string, PageCandidate>();
  for (const c of cands) {
    const key = suggestUrlKey(c.route.url || "");
    if (!key) continue;
    const prev = byKey.get(key);
    if (!prev) {
      byKey.set(key, c);
      continue;
    }
    const best = c.rank > prev.rank ? c : prev;
    const other = best === c ? prev : c;
    const boost = best.rank === 2 ? BOOKMARK_BOOST : best.rank === 3 ? OPEN_TAB_BOOST : 1;
    byKey.set(key, { ...best, score: Math.max(best.score, other.score * boost) });
  }
  return [...byKey.values()].sort((a, b) => b.score - a.score || b.rank - a.rank);
}

function remoteRoutes(remote: string[], q: string, exclude: Set<string>, section: CommandBarRoute["section"]): CommandBarRoute[] {
  const qn = q.trim().toLowerCase();
  const out: CommandBarRoute[] = [];
  const engine = getSearchEngineLabel();
  for (const s of remote) {
    const sn = s.trim().toLowerCase();
    if (!sn || sn === qn || exclude.has(sn)) continue;
    exclude.add(sn);
    const start = sn.indexOf(qn);
    out.push({
      kind: "remote_suggestion",
      label: s,
      title: s,
      destination: t("suggest.route_web_search", { engine }),
      privacy: t("privacy.loads_domain", { domain: engine }),
      leaves_machine: true,
      query: s,
      history_route: "web_search",
      match_ranges: start >= 0 ? [[start, start + qn.length]] : [],
      match_field: "query",
      section,
    });
    if (out.length >= CAP_REMOTE) break;
  }
  return out;
}

export interface CommandSuggestBuild {
  routes: CommandBarRoute[];
  inline: HistoryInlineCompletion | null;
  source: "live" | "snapshot" | "none";
}

/**
 * Command bar / start bar list: history sections first, then `baseRoutes` unchanged (section "routes").
 * Returns `baseRoutes` untouched while the flag is off, locked, or the input is empty.
 */
export function buildCommandSuggestions(rawQ: string, context: "command" | "start", baseRoutes: CommandBarRoute[]): CommandSuggestBuild {
  const q = rawQ.trim();
  if (!isHistorySuggestActive() || !q) return { routes: baseRoutes, inline: null, source: "none" };
  const guest = isGuestSession();
  const res = guest
    ? { resp: { inline: null, items: [] } as HistorySuggestResponse, remote: [] as string[], source: "snapshot" as const }
    : getResultsFor(context, q);
  const items = res.resp.items;

  const tabCands = localOpenTabCandidates(q);
  const bmCands = guest ? [] : localBookmarkCandidates(q);
  const histPageCands: PageCandidate[] = items
    .filter((it) => it.kind === "history_url" && it.url)
    .map((it) => ({ rank: 1, score: Number(it.score) || 0, route: historyItemToRoute(it, "pages") }));
  const pages = mergePages([...tabCands, ...bmCands, ...histPageCands]);

  // Top hit: an open tab whose URL matches exactly, else the sidecar top hit (merged to the best kind).
  let top: CommandBarRoute | null = null;
  const typedKey = suggestUrlKey(q);
  const exactTab = pages.find((c) => c.rank === 3 && suggestUrlKey(c.route.url || "") === typedKey);
  if (exactTab) {
    top = exactTab.route;
  } else {
    const sideTop = items.find((it) => it.section === "top_hit");
    if (sideTop) {
      if (sideTop.kind === "history_query") {
        top = historyItemToRoute(sideTop, "top_hit");
      } else {
        const key = suggestUrlKey(sideTop.url || "");
        const merged = pages.find((c) => suggestUrlKey(c.route.url || "") === key);
        top = merged ? merged.route : historyItemToRoute(sideTop, "top_hit");
      }
    }
  }
  const inline = guest ? null : res.resp.inline;
  if (inline && inline.url && (!top || suggestUrlKey(top.url || "") !== suggestUrlKey(inline.url))) {
    const key = suggestUrlKey(inline.url);
    const merged = pages.find((c) => suggestUrlKey(c.route.url || "") === key);
    top = merged
      ? merged.route
      : {
          kind: "history_url",
          label: inline.completion,
          title: "",
          destination: inline.url,
          privacy: t("privacy.loads_domain", { domain: extractDomain(inline.url) }),
          leaves_machine: true,
          url: inline.url,
          history_id: inline.url_id,
          match_ranges: [],
          match_field: "url",
          section: "top_hit",
        };
  }
  const out: CommandBarRoute[] = [];
  const topKey = top?.url ? suggestUrlKey(top.url) : "";
  const topQueryId = top?.kind === "history_query" ? top.history_id : undefined;
  if (top) out.push({ ...top, section: "top_hit" });

  const queries = items
    .filter((it) => it.kind === "history_query" && it.id !== topQueryId)
    .slice(0, CAP_QUERIES)
    .map((it) => historyItemToRoute(it, "queries"));
  out.push(...queries);

  out.push(
    ...pages
      .filter((c) => !topKey || suggestUrlKey(c.route.url || "") !== topKey)
      .slice(0, CAP_PAGES)
      .map((c) => ({ ...c.route, section: "pages" as const }))
  );

  const seenQueries = new Set(queries.map((r) => (r.query || "").trim().toLowerCase()));
  out.push(...remoteRoutes(res.remote, q, seenQueries, "remote"));

  if (out.length === 0) return { routes: baseRoutes, inline, source: res.source };
  void CAP_TOP_HIT;
  return {
    routes: [...out, ...baseRoutes.map((r) => ({ ...r, section: "routes" as const }))],
    inline,
    source: res.source,
  };
}

/** Address bar list: flat, at most 8 rows, no route section. */
export function buildAddressSuggestions(rawQ: string): { rows: CommandBarRoute[]; inline: HistoryInlineCompletion | null; source: "live" | "snapshot" | "none" } {
  const q = rawQ.trim();
  if (!isHistorySuggestActive() || !q) return { rows: [], inline: null, source: "none" };
  const guest = isGuestSession();
  const res = guest
    ? { resp: { inline: null, items: [] } as HistorySuggestResponse, remote: [] as string[], source: "snapshot" as const }
    : getResultsFor("address", q);
  const tabCands = localOpenTabCandidates(q);
  const bmCands = guest ? [] : localBookmarkCandidates(q);
  const histPageCands: PageCandidate[] = res.resp.items
    .filter((it) => it.kind === "history_url" && it.url)
    .map((it) => ({ rank: 1, score: Number(it.score) || 0, route: historyItemToRoute(it, "pages") }));
  const pages = mergePages([...tabCands, ...bmCands, ...histPageCands]).map((c) => c.route);
  const queries = res.resp.items
    .filter((it) => it.kind === "history_query" && (it.route ?? "web_search") === "web_search")
    .map((it) => historyItemToRoute(it, "queries"));
  const seen = new Set(queries.map((r) => (r.query || "").trim().toLowerCase()));
  const remote = remoteRoutes(res.remote, q, seen, "remote");
  const rows: CommandBarRoute[] = [];
  // Interleave: pages first (best destination), then queries, then remote suggestions.
  for (const r of [...pages, ...queries, ...remote]) {
    if (rows.length >= CAP_ADDRESS) break;
    rows.push(r);
  }
  return { rows, inline: guest ? null : res.resp.inline, source: res.source };
}

/**
 * Default selected row: the Top hit when there is one, else the first of today's routes, so Enter
 * never silently runs a past query or a remote suggestion the user did not pick.
 */
export function defaultSuggestIndex(routes: CommandBarRoute[]): number {
  if (routes.length === 0 || !routes.some((r) => r.section)) return 0;
  if (routes[0]?.section === "top_hit") return 0;
  const i = routes.findIndex((r) => r.section === "routes");
  return i >= 0 ? i : 0;
}

/** Shift+Delete / remove button: hide a history row (`POST /history/hide`). */
export function hideSuggestRoute(route: CommandBarRoute): boolean {
  if ((route.kind !== "history_url" && route.kind !== "history_query") || typeof route.history_id !== "number") {
    return false;
  }
  const kind = route.kind === "history_query" ? "query" : "url";
  hiddenKeys.add(hideKey(kind, route.history_id));
  if (topSnapshot) {
    topSnapshot = topSnapshot.filter((it) => !(it.id === route.history_id && (it.kind === "history_query") === (kind === "query")));
  }
  void sidecarHistoryHide(kind, route.history_id);
  return true;
}

export function isRemovableSuggestRoute(route: CommandBarRoute): boolean {
  return (route.kind === "history_url" || route.kind === "history_query") && typeof route.history_id === "number";
}

export function isHistorySuggestKind(kind: CommandBarRoute["kind"]): boolean {
  return kind === "history_url" || kind === "history_query" || kind === "open_tab" || kind === "bookmark" || kind === "remote_suggestion";
}

// ---------------------------------------------------------------------------
// Rendering
// ---------------------------------------------------------------------------

/** Escape `text` and wrap `ranges` in <mark>. Ranges are clamped, sorted and merged. */
export function highlightMatchHtml(text: string, ranges: Array<[number, number]> | undefined, offset = 0): string {
  const src = String(text ?? "");
  if (!ranges || ranges.length === 0) return escapeHtml(src);
  const norm = ranges
    .map(([a, b]) => [Math.max(0, Math.min(src.length, Number(a) - offset)), Math.max(0, Math.min(src.length, Number(b) - offset))] as [number, number])
    .filter(([a, b]) => b > a)
    .sort((x, y) => x[0] - y[0]);
  const merged: Array<[number, number]> = [];
  for (const r of norm) {
    const last = merged[merged.length - 1];
    if (last && r[0] <= last[1]) last[1] = Math.max(last[1], r[1]);
    else merged.push([r[0], r[1]]);
  }
  let out = "";
  let pos = 0;
  for (const [a, b] of merged) {
    out += escapeHtml(src.slice(pos, a));
    out += `<mark class="suggest-mark">${escapeHtml(src.slice(a, b))}</mark>`;
    pos = b;
  }
  out += escapeHtml(src.slice(pos));
  return out;
}

function sectionLabel(section: CommandBarRoute["section"]): string {
  switch (section) {
    case "top_hit":
      return t("suggest.section_top_hit");
    case "queries":
      return t("suggest.section_queries");
    case "pages":
      return t("suggest.section_pages");
    case "remote":
      return t("suggest.section_remote");
    default:
      return t("suggest.section_routes");
  }
}

function routeIconHtml(route: CommandBarRoute): string {
  if (route.kind === "history_query") {
    switch (route.history_route) {
      case "web_search":
        return icon("search", "ico-sm");
      case "brain":
        return icon("brain", "ico-sm");
      case "news":
        return icon("news", "ico-sm");
      case "mail":
        return icon("mail", "ico-sm");
      case "notes":
        return icon("doc", "ico-sm");
      case "command":
        return icon("cmd", "ico-sm");
      default:
        return icon("spark", "ico-sm");
    }
  }
  if (route.kind === "remote_suggestion") return icon("search", "ico-sm");
  if (route.url) return renderSiteFaviconHtml(route.url, null, "globe", { cacheOnly: true });
  return icon("globe", "ico-sm");
}

function rowHint(route: CommandBarRoute): string {
  switch (route.kind) {
    case "open_tab":
      return t("suggest.switch_to_tab");
    case "bookmark":
      return t("suggest.hint_bookmark");
    case "history_query":
    case "remote_suggestion":
      return route.destination;
    default:
      return t("suggest.hint_history");
  }
}

/** One suggestion row (div role=option; the remove button is a real button inside it). */
export function renderSuggestRowHtml(
  route: CommandBarRoute,
  idx: number,
  selected: boolean,
  opts: { idPrefix: string; idxAttr: string }
): string {
  const isQuery = route.kind === "history_query" || route.kind === "remote_suggestion";
  const titleText = isQuery ? route.query || route.label : route.title || route.label;
  const titleRanges = route.match_field === "title" || route.match_field === "query" ? route.match_ranges : undefined;
  const titleHtml =
    isQuery || route.title
      ? highlightMatchHtml(titleText, titleRanges)
      : highlightMatchHtml(displayUrl(route.url || route.label).text, route.match_ranges, displayUrl(route.url || "").offset);
  let urlHtml = "";
  if (!isQuery && route.url && route.title) {
    const disp = displayUrl(route.url);
    urlHtml = highlightMatchHtml(disp.text, route.match_field === "url" ? route.match_ranges : undefined, disp.offset);
  }
  const removable = isRemovableSuggestRoute(route);
  return `
    <div
      class="menu-item suggest-row"
      role="option"
      id="${escapeHtml(opts.idPrefix)}-opt-${idx}"
      ${opts.idxAttr}="${idx}"
      data-suggest-kind="${escapeHtml(route.kind)}"
      aria-selected="${selected ? "true" : "false"}"
    >
      <span class="suggest-ico" aria-hidden="true">${routeIconHtml(route)}</span>
      <span class="suggest-row-main">
        <span class="suggest-title truncate">${titleHtml}</span>
        ${urlHtml ? `<span class="suggest-url truncate">${urlHtml}</span>` : ""}
      </span>
      <span class="suggest-hint">${escapeHtml(rowHint(route))}</span>
      ${
        removable
          ? `<button type="button" class="ibtn ibtn--s suggest-remove" data-suggest-remove-idx="${idx}" tabindex="-1" aria-label="${escapeHtml(t("suggest.remove"))}" title="${escapeHtml(t("suggest.remove_title"))}">${icon("x", "ico-sm")}</button>`
          : ""
      }
    </div>
  `;
}

/** Section header row (presentation only). */
export function renderSuggestSectionHtml(section: CommandBarRoute["section"]): string {
  return `<div class="suggest-section" role="presentation">${escapeHtml(sectionLabel(section))}</div>`;
}

export function bindSuggestFavicons(root: HTMLElement): void {
  bindFaviconFallbacks(root);
}

// ---------------------------------------------------------------------------
// Inline completion helpers (shared by the command bar and the address bar)
// ---------------------------------------------------------------------------

/** Suffix to append to `typed` for `inline`, or "" when it does not apply. */
export function inlineSuffixFor(typed: string, inline: HistoryInlineCompletion | null): string {
  if (!inline || !typed) return "";
  if (/\s/.test(typed)) return "";
  const comp = inline.completion || "";
  if (comp.length <= typed.length) return "";
  if (!comp.toLowerCase().startsWith(typed.toLowerCase())) return "";
  return comp.slice(typed.length);
}

/** Show `suffix` as selected text after the caret (typing replaces it, Backspace removes it). */
export function applyInlineSuffix(input: HTMLInputElement, typed: string, suffix: string): void {
  if (!suffix) return;
  input.value = typed + suffix;
  try {
    input.setSelectionRange(typed.length, input.value.length, "forward");
  } catch {
    // Ignore inputs without selection support
  }
}

// ---------------------------------------------------------------------------
// Address bar combobox (M5)
// ---------------------------------------------------------------------------

interface AddressSuggestState {
  tabId: string;
  typed: string;
  inline: string;
  inlineUrl: string;
  allowInline: boolean;
  composing: boolean;
  rows: CommandBarRoute[];
  selected: number;
  source: "live" | "snapshot" | "none";
}

export interface AddressComboboxActions {
  onNavigate: (tabId: string, value: string, navSource: NavSource) => void;
  onSwitchToTab?: (tabId: string) => void;
  onWebviewSync: () => void;
}

let addr: AddressSuggestState | null = null;
let addrActions: AddressComboboxActions | null = null;
let addrSnapshotUrl: string | null = null;
let addrSnapshotTabId: string | null = null;
let addrOpening = false;

const ADDR_LISTBOX_ID = "addr-suggest-listbox";

function getAddrInput(tabId: string): HTMLInputElement | null {
  return document.getElementById(`address-input-${tabId}`) as HTMLInputElement | null;
}

function unmountAddrSnapshot(): void {
  document.querySelectorAll(".addr-snapshot").forEach((el) => el.remove());
  document.querySelectorAll(".webview-slot.has-addr-snapshot").forEach((el) => el.classList.remove("has-addr-snapshot"));
}

function mountAddrSnapshot(tabId: string): void {
  unmountAddrSnapshot();
  const slot = document.getElementById(`webview-slot-${tabId}`);
  if (!slot) return;
  slot.classList.add("has-addr-snapshot");
  const holder = document.createElement("div");
  holder.className = "addr-snapshot";
  holder.setAttribute("aria-hidden", "true");
  if (addrSnapshotUrl && addrSnapshotTabId === tabId) {
    const img = document.createElement("img");
    img.className = "addr-snapshot-img";
    img.alt = "";
    img.src = addrSnapshotUrl;
    holder.appendChild(img);
  }
  slot.appendChild(holder);
}

/** True while the dropdown placeholder holds a snapshot image (probe helper). */
export function hasAddressSnapshot(): boolean {
  return Boolean(addrSnapshotUrl);
}

export function closeAddressSuggest(opts?: { silent?: boolean; revertInline?: boolean }): void {
  const wasOpen = state.addressSuggestOpen;
  const tabId = addr?.tabId ?? null;
  if (opts?.revertInline && addr?.inline) {
    const inp = getAddrInput(addr.tabId);
    if (inp && inp.value === addr.typed + addr.inline) inp.value = addr.typed;
  }
  addr = null;
  addrSnapshotUrl = null;
  addrSnapshotTabId = null;
  addrOpening = false;
  state.addressSuggestOpen = false;
  document.getElementById(ADDR_LISTBOX_ID)?.remove();
  unmountAddrSnapshot();
  if (tabId) {
    const input = getAddrInput(tabId);
    input?.setAttribute("aria-expanded", "false");
    input?.removeAttribute("aria-activedescendant");
  }
  // `silent` callers (lock, profile switch) sync webviews themselves.
  if (wasOpen && !opts?.silent) addrActions?.onWebviewSync();
}

async function openAddressSuggest(tabId: string): Promise<void> {
  if (state.addressSuggestOpen || addrOpening) return;
  addrOpening = true;
  // Capture while the tab is still visible, before the flag hides the native webview.
  const shot = await apiCaptureTabSnapshot(tabId);
  addrOpening = false;
  if (!addr || addr.tabId !== tabId || !addr.typed.trim() || !isHistorySuggestActive()) return;
  addrSnapshotUrl = shot;
  addrSnapshotTabId = shot ? tabId : null;
  mountAddrSnapshot(tabId);
  state.addressSuggestOpen = true;
  renderAddressListbox();
  addrActions?.onWebviewSync();
}

function renderAddressListbox(): void {
  if (!addr) return;
  const input = getAddrInput(addr.tabId);
  const host = input?.closest(".addr") as HTMLElement | null;
  if (!input || !host) return;
  let box = document.getElementById(ADDR_LISTBOX_ID);
  if (addr.rows.length === 0) {
    box?.remove();
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
    return;
  }
  if (!box || box.parentElement !== host) {
    box?.remove();
    box = document.createElement("div");
    box.id = ADDR_LISTBOX_ID;
    box.className = "menu suggest-listbox addr-suggest";
    box.setAttribute("role", "listbox");
    box.setAttribute("aria-label", t("suggest.listbox_label"));
    box.addEventListener("mousedown", (e) => {
      // Keep focus in the input so blur does not close the list before the click lands.
      e.preventDefault();
    });
    box.addEventListener("click", (e) => {
      const target = e.target as HTMLElement;
      const rm = target.closest("[data-suggest-remove-idx]") as HTMLElement | null;
      if (rm) {
        e.stopPropagation();
        removeAddressRow(Number(rm.getAttribute("data-suggest-remove-idx") ?? "-1"));
        return;
      }
      const row = target.closest("[data-addr-suggest-idx]") as HTMLElement | null;
      if (row) pickAddressRow(Number(row.getAttribute("data-addr-suggest-idx") ?? "-1"));
    });
    host.classList.add("addr-combobox");
    host.appendChild(box);
  }
  box.setAttribute("data-suggest-q", addr.typed.trim());
  box.setAttribute("data-suggest-source", addr.source);
  box.innerHTML = addr.rows
    .map((r, i) => renderSuggestRowHtml(r, i, i === addr!.selected, { idPrefix: "addr-sugg", idxAttr: "data-addr-suggest-idx" }))
    .join("");
  bindFaviconFallbacks(box);
  input.setAttribute("aria-expanded", state.addressSuggestOpen ? "true" : "false");
  if (addr.selected >= 0) input.setAttribute("aria-activedescendant", `addr-sugg-opt-${addr.selected}`);
  else input.removeAttribute("aria-activedescendant");
}

function refreshAddressRows(applyInline: boolean): void {
  if (!addr) return;
  const input = getAddrInput(addr.tabId);
  const built = buildAddressSuggestions(addr.typed);
  addr.rows = built.rows;
  addr.source = built.source;
  if (addr.selected >= addr.rows.length) addr.selected = -1;
  if (input && applyInline && addr.allowInline && !addr.composing) {
    const caretAtEnd = (input.selectionEnd ?? input.value.length) === input.value.length;
    const unchanged = input.value === addr.typed + addr.inline;
    const suffix = inlineSuffixFor(addr.typed, built.inline);
    if (caretAtEnd && unchanged && suffix && suffix !== addr.inline) {
      addr.inline = suffix;
      addr.inlineUrl = built.inline?.url ?? "";
      applyInlineSuffix(input, addr.typed, suffix);
    }
  }
  if (addr.rows.length > 0 && !state.addressSuggestOpen) void openAddressSuggest(addr.tabId);
  renderAddressListbox();
}

function removeAddressRow(idx: number): void {
  if (!addr) return;
  const route = addr.rows[idx];
  if (!route || !hideSuggestRoute(route)) return;
  addr.selected = -1;
  refreshAddressRows(false);
}

function pickAddressRow(idx: number): void {
  if (!addr || !addrActions) return;
  const route = addr.rows[idx];
  if (!route) return;
  const tabId = addr.tabId;
  const input = getAddrInput(tabId);
  closeAddressSuggest();
  if (route.kind === "open_tab" && route.tab_id && addrActions.onSwitchToTab) {
    if (input && route.url) input.value = route.url;
    addrActions.onSwitchToTab(route.tab_id);
    return;
  }
  if (route.kind === "history_query" || route.kind === "remote_suggestion") {
    const q = route.query || route.label;
    if (input) input.value = q;
    addrActions.onNavigate(tabId, q, "suggestion");
    return;
  }
  const url = route.url || "";
  if (!url) return;
  if (input) input.value = url;
  addrActions.onNavigate(tabId, url, route.kind === "bookmark" ? "bookmark" : "suggestion");
}

/**
 * Wire the in-tab address input as an ARIA combobox. Called after every top bar render while
 * `history.v1` is on; re-mounts the open dropdown when the input was re-rendered.
 */
export function bindAddressCombobox(input: HTMLInputElement, tabId: string, actions: AddressComboboxActions): void {
  addrActions = actions;
  input.setAttribute("role", "combobox");
  input.setAttribute("aria-autocomplete", "both");
  input.setAttribute("aria-controls", ADDR_LISTBOX_ID);
  input.setAttribute("aria-expanded", state.addressSuggestOpen && addr?.tabId === tabId ? "true" : "false");
  input.setAttribute("autocomplete", "off");

  if (addr && addr.tabId !== tabId) closeAddressSuggest();
  if (addr && addr.tabId === tabId) {
    renderAddressListbox();
    if (state.addressSuggestOpen) mountAddrSnapshot(tabId);
  }

  input.addEventListener("focus", () => {
    if (isHistorySuggestActive()) void prefetchHistoryTopSnapshot();
  });

  input.addEventListener("compositionstart", () => {
    if (addr) addr.composing = true;
    else
      addr = { tabId, typed: input.value, inline: "", inlineUrl: "", allowInline: false, composing: true, rows: [], selected: -1, source: "none" };
  });
  input.addEventListener("compositionend", () => {
    if (addr) addr.composing = false;
    onAddrInput(input, tabId, false);
  });

  input.addEventListener("input", (e) => {
    const ie = e as InputEvent;
    if (ie.isComposing || addr?.composing) return;
    const deletion = typeof ie.inputType === "string" && ie.inputType.startsWith("delete");
    onAddrInput(input, tabId, !deletion);
  });

  input.addEventListener("keydown", (e) => {
    if (!isHistorySuggestActive()) return;
    if (e.isComposing || addr?.composing) return;
    const cur = addr && addr.tabId === tabId ? addr : null;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      if (!cur || cur.rows.length === 0) return;
      e.preventDefault();
      const n = cur.rows.length;
      if (e.key === "ArrowDown") cur.selected = cur.selected + 1 >= n ? -1 : cur.selected + 1;
      else cur.selected = cur.selected - 1 < -1 ? n - 1 : cur.selected - 1;
      renderAddressListbox();
      return;
    }
    if (e.key === "Tab" && !e.shiftKey && cur && cur.inline) {
      e.preventDefault();
      cur.typed = input.value;
      cur.inline = "";
      try {
        input.setSelectionRange(input.value.length, input.value.length);
      } catch {
        // ignore
      }
      refreshAddressRows(false);
      scheduleHistorySuggest("address", cur.typed, (q) => {
        if (addr && addr.typed.trim() === q) refreshAddressRows(false);
      });
      return;
    }
    if (e.key === "Delete" && e.shiftKey && cur && cur.selected >= 0) {
      const route = cur.rows[cur.selected];
      if (route && isRemovableSuggestRoute(route)) {
        e.preventDefault();
        removeAddressRow(cur.selected);
      }
      return;
    }
    if (e.key === "Escape" && cur) {
      e.preventDefault();
      if (cur.inline) {
        input.value = cur.typed;
        cur.inline = "";
        cur.allowInline = false;
        return;
      }
      closeAddressSuggest();
      return;
    }
    if (e.key === "Enter" && cur && cur.selected >= 0) {
      e.preventDefault();
      e.stopImmediatePropagation();
      pickAddressRow(cur.selected);
      return;
    }
    if (e.key === "Enter") {
      // Plain Enter: navigate the input text (inline completion included) as typed.
      closeAddressSuggest();
    }
  });

  input.addEventListener("blur", () => {
    window.setTimeout(() => {
      const active = document.activeElement as HTMLElement | null;
      if (active && active.id === `address-input-${tabId}`) return;
      if (addr && addr.tabId === tabId) closeAddressSuggest();
    }, 0);
  });
}

function onAddrInput(input: HTMLInputElement, tabId: string, allowInline: boolean): void {
  if (!isHistorySuggestActive()) return;
  const typed = input.value;
  if (!typed.trim()) {
    closeAddressSuggest();
    return;
  }
  if (!addr || addr.tabId !== tabId) {
    addr = { tabId, typed, inline: "", inlineUrl: "", allowInline, composing: false, rows: [], selected: -1, source: "none" };
  } else {
    addr.typed = typed;
    addr.inline = "";
    addr.inlineUrl = "";
    addr.allowInline = allowInline;
    addr.selected = -1;
  }
  refreshAddressRows(true);
  scheduleHistorySuggest("address", typed, (q) => {
    if (addr && addr.tabId === tabId && addr.typed.trim() === q) refreshAddressRows(true);
  });
}
