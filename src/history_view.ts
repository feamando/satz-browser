/**
 * v0.41 M6: History view (Cmd+Y / Ctrl+H, rail menu "History", command alias `history`),
 * Clear browsing data dialog, Forget this site confirm, and the Settings > History section
 * (settings writes go through `POST /history/settings`, UI only).
 *
 * Locked: nothing renders. Guest: "Guest sessions do not keep history". History off: a banner
 * with a link to Settings; history that was kept stays listed until the user clears it.
 */
import {
  isHistoryRequestBlocked,
  sidecarHistoryClear,
  sidecarHistoryClearPreview,
  sidecarHistoryDelete,
  sidecarHistoryForgetSite,
  sidecarHistoryGetSettings,
  sidecarHistoryImport,
  sidecarHistoryImportSources,
  sidecarHistoryList,
  sidecarHistorySetSettings,
} from "./api";
import { icon } from "./design-system/icons";
import { bindFaviconFallbacks, renderSiteFaviconHtml } from "./favicon";
import { clearHistorySuggestCaches } from "./history_suggest";
import { getUiLocale, safeIntlLocale, t, tCount } from "./i18n";
import {
  escapeHtml,
  extractDomain,
  getSearchEngineLabel,
  isAppLocked,
  isGuestSession,
  isHistoryV1Enabled,
  SEARCH_ENGINE_IDS,
  signalOnboardingChecklist,
  state,
  type SearchEngineId,
} from "./state";
import type {
  HistoryClearCounts,
  HistoryClearKind,
  HistoryClearRange,
  HistoryImportSource,
  HistoryListItem,
  HistoryQueryRoute,
  HistorySegment,
  HistorySettings,
} from "./types";

export interface HistoryViewActions {
  onOpenUrl: (url: string, title: string, newTab: boolean) => void;
  onRerunQuery: (query: string, route: HistoryQueryRoute) => void;
  onReopenClosed: (item: HistoryListItem) => void;
  onOpenSettings: () => void;
  onWebviewSync: () => void;
  onToast?: (msg: string) => void;
}

interface HistoryViewModel {
  segment: HistorySegment;
  q: string;
  host: string;
  items: HistoryListItem[];
  nextBefore: number | null;
  loading: boolean;
  loaded: boolean;
  menuIdx: number | null;
  reqSeq: number;
}

const LAYER_ID = "history-view-layer";
const DIALOG_ID = "history-dialog-layer";
const PAGE_SIZE = 100;

let actionsRef: HistoryViewActions | null = null;
let searchTimer: number | null = null;
const vm: HistoryViewModel = {
  segment: "pages",
  q: "",
  host: "",
  items: [],
  nextBefore: null,
  loading: false,
  loaded: false,
  menuIdx: null,
  reqSeq: 0,
};

export function registerHistoryViewActions(actions: HistoryViewActions): void {
  actionsRef = actions;
}

// ---------------------------------------------------------------------------
// Settings data
// ---------------------------------------------------------------------------

/** Profile unlocked for history purposes. Some profile payloads carry only `active_profile_id`, not the object. */
function isHistorySettingsProfileUnlocked(): boolean {
  const prof = state.knowledge.profile;
  const activeId = prof?.active_profile?.id ?? (prof as { active_profile_id?: string | null } | null | undefined)?.active_profile_id;
  return Boolean(prof?.unlocked && activeId) && !isAppLocked();
}

let historySettingsLoadState: "idle" | "loading" | "failed" = "idle";

/** Settings > History loads its own data (it is cleared on lock and profile switch) and re-renders once it lands. */
async function ensureHistorySettingsLoaded(rerender: () => void): Promise<void> {
  if (historySettingsLoadState === "loading" || state.historySettings) return;
  historySettingsLoadState = "loading";
  const s = await loadHistorySettings();
  historySettingsLoadState = s ? "idle" : "failed";
  rerender();
}

/** Load `GET /history/settings` into `state.historySettings` (null while locked, guest or flag off). */
export async function loadHistorySettings(): Promise<HistorySettings | null> {
  if (isHistoryRequestBlocked()) {
    state.historySettings = null;
    return null;
  }
  const s = await sidecarHistoryGetSettings();
  state.historySettings = s;
  return s;
}

// ---------------------------------------------------------------------------
// View lifecycle
// ---------------------------------------------------------------------------

export function isHistoryViewOpen(): boolean {
  return state.historyViewOpen;
}

export function openHistoryView(opts?: { segment?: HistorySegment; host?: string }): void {
  // v0.42 ob.checklist "Find anything you visited": completes on the first History view open.
  signalOnboardingChecklist("history");
  if (!isHistoryV1Enabled() || isAppLocked()) return;
  state.historyViewOpen = true;
  state.commandBarOpen = false;
  vm.segment = opts?.segment ?? vm.segment;
  vm.host = opts?.host ?? "";
  vm.menuIdx = null;
  renderHistoryView();
  actionsRef?.onWebviewSync();
  void reloadHistoryList();
  void loadHistorySettings().then(() => renderHistoryView());
  window.setTimeout(() => {
    (document.getElementById("history-search-input") as HTMLInputElement | null)?.focus();
  }, 0);
}

/** Global Escape (src/keys.ts): close the row menu, then a dialog, then the view. True when handled. */
export function handleHistoryEscape(): boolean {
  if (document.getElementById(DIALOG_ID)) {
    closeHistoryDialog();
    return true;
  }
  if (!state.historyViewOpen) return false;
  if (vm.menuIdx !== null) {
    vm.menuIdx = null;
    renderHistoryView();
    return true;
  }
  closeHistoryView();
  return true;
}

export function closeHistoryView(): void {
  if (!state.historyViewOpen && !document.getElementById(LAYER_ID)) return;
  state.historyViewOpen = false;
  vm.menuIdx = null;
  document.getElementById(LAYER_ID)?.remove();
  closeHistoryDialog();
  actionsRef?.onWebviewSync();
}

/** Re-fetch the list (chat confirm gate `refresh_hints: ["history"]`, after clear/forget). */
export async function refreshHistoryView(): Promise<void> {
  clearHistorySuggestCaches();
  if (!state.historyViewOpen) return;
  await reloadHistoryList();
}

async function reloadHistoryList(append = false): Promise<void> {
  if (!state.historyViewOpen) return;
  if (isAppLocked() || isGuestSession() || isHistoryRequestBlocked()) {
    vm.items = [];
    vm.nextBefore = null;
    vm.loaded = true;
    renderHistoryView();
    return;
  }
  const seq = ++vm.reqSeq;
  vm.loading = true;
  renderHistoryView();
  const res = await sidecarHistoryList({
    segment: vm.segment,
    q: vm.q.trim() || undefined,
    host: vm.host || undefined,
    beforeTs: append ? vm.nextBefore : null,
    limit: PAGE_SIZE,
  });
  if (seq !== vm.reqSeq || !state.historyViewOpen) return;
  vm.items = append ? [...vm.items, ...res.items] : res.items;
  vm.nextBefore = res.items.length >= PAGE_SIZE ? res.next_before_ts : null;
  vm.loading = false;
  vm.loaded = true;
  renderHistoryView();
}

// ---------------------------------------------------------------------------
// Formatting
// ---------------------------------------------------------------------------

function locale(): string {
  return safeIntlLocale(getUiLocale());
}

function startOfDay(d: Date): number {
  return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
}

export function formatHistoryDayLabel(tsSec: number, now: Date = new Date()): string {
  const d = new Date(tsSec * 1000);
  const diffDays = Math.round((startOfDay(now) - startOfDay(d)) / 86_400_000);
  if (diffDays <= 0) return t("history.day_today");
  if (diffDays === 1) return t("history.day_yesterday");
  try {
    if (diffDays < 7) return d.toLocaleDateString(locale(), { weekday: "long" });
    return d.toLocaleDateString(locale(), {
      weekday: "long",
      day: "numeric",
      month: "long",
      ...(d.getFullYear() !== now.getFullYear() ? { year: "numeric" } : {}),
    });
  } catch {
    return d.toDateString();
  }
}

function formatTime(tsSec: number): string {
  try {
    return new Date(tsSec * 1000).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
  } catch {
    return "";
  }
}

function displayUrl(url: string): string {
  return (url || "").replace(/^https?:\/\//i, "").replace(/^www\./i, "");
}

function routeLabel(route?: HistoryQueryRoute): string {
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

// ---------------------------------------------------------------------------
// Rendering
// ---------------------------------------------------------------------------

function renderRowHtml(it: HistoryListItem, idx: number): string {
  const time = formatTime(it.ts);
  const isQuery = vm.segment === "queries";
  const title = isQuery ? it.query || it.title : it.title || displayUrl(it.url || "");
  const sub = isQuery ? routeLabel(it.route) : displayUrl(it.url || "");
  const lead = isQuery ? icon("search", "ico-sm") : renderSiteFaviconHtml(it.url || "", null, "globe", { cacheOnly: true });
  const menuOpen = vm.menuIdx === idx;
  const canSite = !isQuery && Boolean(it.url && /^https?:\/\//i.test(it.url));
  return `
    <div class="history-row" role="listitem" data-history-idx="${idx}">
      <span class="history-time">${escapeHtml(time)}</span>
      <span class="history-ico" aria-hidden="true">${lead}</span>
      <button type="button" class="history-row-main" data-history-act="open" data-history-idx="${idx}" title="${escapeHtml(isQuery ? t("history.rerun_title") : t("history.open_title"))}">
        <span class="history-title truncate">${escapeHtml(title)}</span>
        <span class="history-url truncate">${escapeHtml(sub)}</span>
      </button>
      <span class="history-row-acts">
        ${
          !isQuery
            ? `<button type="button" class="ibtn ibtn--s" data-history-act="new_tab" data-history-idx="${idx}" aria-label="${escapeHtml(t("history.open_new_tab"))}" title="${escapeHtml(t("history.open_new_tab"))}">${icon("external", "ico-sm")}</button>
               <button type="button" class="ibtn ibtn--s" data-history-act="copy" data-history-idx="${idx}" aria-label="${escapeHtml(t("history.copy_link"))}" title="${escapeHtml(t("history.copy_link"))}">${icon("share", "ico-sm")}</button>`
            : ""
        }
        <span class="history-menu-anchor">
          <button type="button" class="ibtn ibtn--s" data-history-act="menu" data-history-idx="${idx}" aria-haspopup="menu" aria-expanded="${menuOpen ? "true" : "false"}" aria-label="${escapeHtml(t("history.more_actions"))}" title="${escapeHtml(t("history.more_actions"))}">${icon("more", "ico-sm")}</button>
          ${
            menuOpen
              ? `<div class="menu history-row-menu" role="menu">
                   <button type="button" class="menu-item" role="menuitem" data-history-act="remove" data-history-idx="${idx}">${icon("trash", "ico-sm")}<span>${escapeHtml(t("history.remove"))}</span></button>
                   ${
                     canSite
                       ? `<button type="button" class="menu-item" role="menuitem" data-history-act="more_site" data-history-idx="${idx}">${icon("search", "ico-sm")}<span>${escapeHtml(t("history.more_from_site"))}</span></button>
                          <button type="button" class="menu-item danger" role="menuitem" data-history-act="forget" data-history-idx="${idx}">${icon("x", "ico-sm")}<span>${escapeHtml(t("history.forget_site"))}</span></button>`
                       : ""
                   }
                 </div>`
              : ""
          }
        </span>
      </span>
    </div>
  `;
}

function renderListHtml(): string {
  if (isGuestSession()) {
    return `<div class="history-empty" data-history-state="guest">${icon("lock", "ico-sm")}<span>${escapeHtml(t("history.guest_empty"))}</span></div>`;
  }
  if (!vm.loaded && vm.loading) {
    return `<div class="history-empty" data-history-state="loading"><span class="satz-spinner" aria-hidden="true"></span><span>${escapeHtml(t("history.loading"))}</span></div>`;
  }
  if (vm.items.length === 0) {
    const key =
      vm.q || vm.host
        ? t("history.no_results")
        : vm.segment === "queries"
          ? t("history.empty_queries")
          : vm.segment === "closed"
            ? t("history.empty_closed")
            : t("history.empty_pages");
    return `<div class="history-empty" data-history-state="empty">${icon("search", "ico-sm")}<span>${escapeHtml(key)}</span></div>`;
  }
  const groups: string[] = [];
  let curLabel = "";
  let curRows: string[] = [];
  const flush = () => {
    if (curRows.length > 0) {
      groups.push(`
        <section class="history-day" aria-label="${escapeHtml(curLabel)}">
          <h3 class="history-day-label">${escapeHtml(curLabel)}</h3>
          <div class="history-day-rows" role="list">${curRows.join("")}</div>
        </section>
      `);
    }
    curRows = [];
  };
  const now = new Date();
  vm.items.forEach((it, idx) => {
    const label = formatHistoryDayLabel(it.ts, now);
    if (label !== curLabel) {
      flush();
      curLabel = label;
    }
    curRows.push(renderRowHtml(it, idx));
  });
  flush();
  return groups.join("");
}

export function renderHistoryView(): void {
  let layer = document.getElementById(LAYER_ID);
  if (!state.historyViewOpen || isAppLocked() || !isHistoryV1Enabled()) {
    layer?.remove();
    if (state.historyViewOpen && isAppLocked()) state.historyViewOpen = false;
    return;
  }
  const searchEl = document.getElementById("history-search-input") as HTMLInputElement | null;
  const hadFocus = searchEl && document.activeElement === searchEl;
  const selStart = searchEl?.selectionStart ?? null;
  const prevScroll = (layer?.querySelector(".history-list") as HTMLElement | null)?.scrollTop ?? 0;
  if (!layer) {
    layer = document.createElement("div");
    layer.id = LAYER_ID;
    layer.className = "history-layer";
    document.body.appendChild(layer);
  }
  const guest = isGuestSession();
  const historyOff = Boolean(state.historySettings && state.historySettings.enabled === false);
  const segs: Array<[HistorySegment, string]> = [
    ["pages", t("history.segment_pages")],
    ["queries", t("history.segment_queries")],
    ["closed", t("history.segment_closed")],
  ];
  layer.innerHTML = `
    <section class="card history-view" role="dialog" aria-modal="true" aria-labelledby="history-view-title" data-history-segment="${escapeHtml(vm.segment)}">
      <div class="history-head">
        ${icon("clock", "ico-sm")}
        <b id="history-view-title">${escapeHtml(t("history.title"))}</b>
        <span class="history-head-acts">
          ${
            guest
              ? ""
              : `<button id="history-clear-btn" type="button" class="btn btn--s btn--secondary">${escapeHtml(t("history.clear_btn"))}</button>`
          }
          <button id="history-close-btn" type="button" class="ibtn ibtn--s" aria-label="${escapeHtml(t("common.close"))}" title="${escapeHtml(t("common.close"))}">${icon("x", "ico-sm")}</button>
        </span>
      </div>
      ${
        historyOff && !guest
          ? `<div class="banner warn history-off-banner" data-history-state="off">${icon("lock", "ico-sm")}<span>${escapeHtml(t("history.off_banner"))}</span><button id="history-open-settings-btn" type="button" class="btn btn--s">${escapeHtml(t("history.open_settings"))}</button></div>`
          : ""
      }
      ${
        guest
          ? ""
          : `
            <div class="history-tools">
              <div class="input-wrap history-search">
                ${icon("search", "ico-sm")}
                <input id="history-search-input" class="input" type="search" spellcheck="false" autocomplete="off" placeholder="${escapeHtml(t("history.search_ph"))}" aria-label="${escapeHtml(t("history.search_ph"))}" value="${escapeHtml(vm.q)}" />
              </div>
              <div class="seg seg-sm history-seg" role="tablist" aria-label="${escapeHtml(t("history.segments_label"))}">
                ${segs
                  .map(
                    ([id, label]) =>
                      `<button type="button" role="tab" data-history-seg="${id}" aria-selected="${vm.segment === id ? "true" : "false"}">${escapeHtml(label)}</button>`
                  )
                  .join("")}
              </div>
            </div>
            ${
              vm.host
                ? `<div class="history-filter"><span class="chip is-on">${escapeHtml(t("history.filter_site", { site: vm.host }))}</span><button id="history-filter-clear-btn" type="button" class="btn btn--ghost btn--s">${escapeHtml(t("history.filter_clear"))}</button></div>`
                : ""
            }
          `
      }
      <div class="history-list" role="region" aria-live="polite" aria-busy="${vm.loading ? "true" : "false"}">
        ${renderListHtml()}
      </div>
      ${
        vm.nextBefore && !guest
          ? `<div class="history-foot"><button id="history-more-btn" type="button" class="btn btn--ghost btn--s" ${vm.loading ? "disabled" : ""}>${escapeHtml(t("history.load_more"))}</button></div>`
          : ""
      }
    </section>
  `;
  const list = layer.querySelector(".history-list") as HTMLElement | null;
  if (list) list.scrollTop = prevScroll;
  bindFaviconFallbacks(layer);
  bindHistoryViewEvents(layer);
  if (hadFocus) {
    const el = document.getElementById("history-search-input") as HTMLInputElement | null;
    el?.focus();
    if (el && selStart !== null) el.setSelectionRange(selStart, selStart);
  }
}

function itemAt(idx: number): HistoryListItem | null {
  return vm.items[idx] ?? null;
}

function siteOf(url: string): string {
  return extractDomain(url).replace(/^www\./, "");
}

async function removeItem(it: HistoryListItem): Promise<void> {
  if (vm.segment === "queries") await sidecarHistoryDelete("query", [it.id]);
  else if (vm.segment === "closed") await sidecarHistoryDelete("closed", [it.id]);
  else if (typeof it.url_id === "number") await sidecarHistoryDelete("url", [it.url_id]);
  else await sidecarHistoryDelete("visit", [it.id]);
  clearHistorySuggestCaches();
  vm.items = vm.items.filter((x) => x !== it && !(vm.segment === "pages" && it.url_id && x.url_id === it.url_id));
  renderHistoryView();
  actionsRef?.onToast?.(t("history.removed_toast"));
}

function bindHistoryViewEvents(layer: HTMLElement): void {
  layer.onclick = (e) => {
    if (e.target === layer) closeHistoryView();
  };
  layer.querySelector("#history-close-btn")?.addEventListener("click", () => closeHistoryView());
  layer.querySelector("#history-clear-btn")?.addEventListener("click", () => openClearBrowsingDataDialog());
  layer.querySelector("#history-open-settings-btn")?.addEventListener("click", () => {
    closeHistoryView();
    actionsRef?.onOpenSettings();
  });
  layer.querySelector("#history-filter-clear-btn")?.addEventListener("click", () => {
    vm.host = "";
    void reloadHistoryList();
  });
  layer.querySelector("#history-more-btn")?.addEventListener("click", () => {
    void reloadHistoryList(true);
  });
  const search = layer.querySelector("#history-search-input") as HTMLInputElement | null;
  search?.addEventListener("input", () => {
    vm.q = search.value;
    if (searchTimer !== null) window.clearTimeout(searchTimer);
    searchTimer = window.setTimeout(() => {
      searchTimer = null;
      void reloadHistoryList();
    }, 120);
  });
  layer.querySelectorAll("[data-history-seg]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const seg = (btn as HTMLElement).getAttribute("data-history-seg") as HistorySegment | null;
      if (!seg || seg === vm.segment) return;
      vm.segment = seg;
      vm.menuIdx = null;
      vm.items = [];
      vm.loaded = false;
      void reloadHistoryList();
    });
  });
  layer.querySelectorAll("[data-history-act]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const el = btn as HTMLElement;
      const act = el.getAttribute("data-history-act") || "";
      const idx = Number(el.getAttribute("data-history-idx") ?? "-1");
      const it = itemAt(idx);
      if (!it) return;
      if (act === "menu") {
        vm.menuIdx = vm.menuIdx === idx ? null : idx;
        renderHistoryView();
        return;
      }
      vm.menuIdx = null;
      if (act === "open") {
        if (vm.segment === "queries") {
          closeHistoryView();
          actionsRef?.onRerunQuery(it.query || it.title, it.route ?? "ask");
        } else if (vm.segment === "closed") {
          closeHistoryView();
          actionsRef?.onReopenClosed(it);
        } else if (it.url) {
          closeHistoryView();
          actionsRef?.onOpenUrl(it.url, it.title, false);
        }
        return;
      }
      if (act === "new_tab" && it.url) {
        actionsRef?.onOpenUrl(it.url, it.title, true);
        return;
      }
      if (act === "copy" && it.url) {
        void navigator.clipboard?.writeText(it.url).then(
          () => actionsRef?.onToast?.(t("history.copied_toast")),
          () => {}
        );
        return;
      }
      if (act === "remove") {
        void removeItem(it);
        return;
      }
      if (act === "more_site" && it.url) {
        vm.host = siteOf(it.url);
        vm.segment = "pages";
        void reloadHistoryList();
        return;
      }
      if (act === "forget" && it.url) {
        openForgetSiteDialog(siteOf(it.url));
      }
    });
  });
}

// ---------------------------------------------------------------------------
// Dialogs (Clear browsing data, Forget this site)
// ---------------------------------------------------------------------------

function closeHistoryDialog(): void {
  document.getElementById(DIALOG_ID)?.remove();
}

function mountDialog(html: string): HTMLElement {
  closeHistoryDialog();
  const overlay = document.createElement("div");
  overlay.id = DIALOG_ID;
  overlay.className = "modal-backdrop history-dialog-layer";
  overlay.innerHTML = html;
  document.body.appendChild(overlay);
  overlay.addEventListener("click", (e) => {
    if (e.target === overlay) closeHistoryDialog();
  });
  return overlay;
}

function openForgetSiteDialog(site: string): void {
  if (isAppLocked() || !site) return;
  const overlay = mountDialog(`
    <div class="card history-dialog" role="alertdialog" aria-modal="true" aria-labelledby="history-forget-title">
      <div class="card-h">${icon("trash", "ico-sm")}<b id="history-forget-title">${escapeHtml(t("history.forget_title", { site }))}</b></div>
      <div class="muted">${escapeHtml(t("history.forget_body", { site }))}</div>
      <div class="form-row history-dialog-acts">
        <button id="history-forget-cancel-btn" type="button" class="btn btn--ghost">${escapeHtml(t("common.cancel"))}</button>
        <button id="history-forget-confirm-btn" type="button" class="btn btn--danger">${escapeHtml(t("history.forget_confirm"))}</button>
      </div>
    </div>
  `);
  overlay.querySelector("#history-forget-cancel-btn")?.addEventListener("click", () => closeHistoryDialog());
  const confirmBtn = overlay.querySelector("#history-forget-confirm-btn") as HTMLButtonElement | null;
  confirmBtn?.focus();
  confirmBtn?.addEventListener("click", async () => {
    confirmBtn.disabled = true;
    const res = await sidecarHistoryForgetSite(site);
    closeHistoryDialog();
    if (vm.host === site) vm.host = "";
    await refreshHistoryView();
    if (res.ok) actionsRef?.onToast?.(t("history.forgot_toast", { site: res.site || site }));
  });
}

const CLEAR_RANGES: Array<[HistoryClearRange, "history.range_hour" | "history.range_day" | "history.range_week" | "history.range_month" | "history.range_all"]> = [
  ["hour", "history.range_hour"],
  ["day", "history.range_day"],
  ["week", "history.range_week"],
  ["month", "history.range_month"],
  ["all", "history.range_all"],
];

function formatClearCounts(c: HistoryClearCounts | null, kinds: HistoryClearKind[]): string {
  if (!c) return t("history.clear_counting");
  const parts: string[] = [];
  if (kinds.includes("pages")) parts.push(tCount("history.clear_count_visits", c.visits));
  if (kinds.includes("queries")) parts.push(tCount("history.clear_count_queries", c.queries));
  if (kinds.includes("closed")) parts.push(tCount("history.clear_count_closed", c.closed));
  if (parts.length === 0) return t("history.clear_pick_kind");
  return t("history.clear_will_remove", { items: parts.join(", ") });
}

/** Clear browsing data dialog (ranges + kinds, counts from `/history/clear_preview`). */
export function openClearBrowsingDataDialog(opts?: { range?: HistoryClearRange; onDone?: () => void }): void {
  if (!isHistoryV1Enabled() || isAppLocked() || isGuestSession()) return;
  let range: HistoryClearRange = opts?.range ?? "hour";
  const kinds = new Set<HistoryClearKind>(["pages", "queries", "closed"]);
  let counts: HistoryClearCounts | null = null;
  let seq = 0;
  const overlay = mountDialog(`
    <div class="card history-dialog history-clear-dialog" role="dialog" aria-modal="true" aria-labelledby="history-clear-title">
      <div class="card-h">${icon("trash", "ico-sm")}<b id="history-clear-title">${escapeHtml(t("history.clear_title"))}</b></div>
      <label class="history-clear-field">
        <span class="label">${escapeHtml(t("history.clear_range_label"))}</span>
        <select id="history-clear-range" class="select">
          ${CLEAR_RANGES.map(([id, key]) => `<option value="${id}" ${id === range ? "selected" : ""}>${escapeHtml(t(key))}</option>`).join("")}
        </select>
      </label>
      <fieldset class="history-clear-kinds">
        <legend class="label">${escapeHtml(t("history.clear_kinds_label"))}</legend>
        <label class="kb-tel-toggle"><input type="checkbox" data-history-clear-kind="pages" checked /><span>${escapeHtml(t("history.kind_pages"))}</span></label>
        <label class="kb-tel-toggle"><input type="checkbox" data-history-clear-kind="queries" checked /><span>${escapeHtml(t("history.kind_queries"))}</span></label>
        <label class="kb-tel-toggle"><input type="checkbox" data-history-clear-kind="closed" checked /><span>${escapeHtml(t("history.kind_closed"))}</span></label>
      </fieldset>
      <div id="history-clear-counts" class="history-clear-counts" aria-live="polite">${escapeHtml(formatClearCounts(null, [...kinds]))}</div>
      <div class="muted history-clear-note">${escapeHtml(t("history.clear_scope_note"))}</div>
      <div class="form-row history-dialog-acts">
        <button id="history-clear-cancel-btn" type="button" class="btn btn--ghost">${escapeHtml(t("common.cancel"))}</button>
        <button id="history-clear-confirm-btn" type="button" class="btn btn--primary">${escapeHtml(t("history.clear_confirm"))}</button>
      </div>
    </div>
  `);
  const countsEl = overlay.querySelector("#history-clear-counts") as HTMLElement | null;
  const confirmBtn = overlay.querySelector("#history-clear-confirm-btn") as HTMLButtonElement | null;
  const refreshCounts = async () => {
    const my = ++seq;
    counts = null;
    if (countsEl) countsEl.textContent = formatClearCounts(null, [...kinds]);
    if (confirmBtn) confirmBtn.disabled = kinds.size === 0;
    if (kinds.size === 0) {
      if (countsEl) countsEl.textContent = formatClearCounts({ pages: 0, visits: 0, queries: 0, closed: 0 }, []);
      return;
    }
    const c = await sidecarHistoryClearPreview(range, [...kinds]);
    if (my !== seq) return;
    counts = c ?? { pages: 0, visits: 0, queries: 0, closed: 0 };
    if (countsEl) countsEl.textContent = formatClearCounts(counts, [...kinds]);
  };
  overlay.querySelector("#history-clear-range")?.addEventListener("change", (e) => {
    range = (e.target as HTMLSelectElement).value as HistoryClearRange;
    void refreshCounts();
  });
  overlay.querySelectorAll("[data-history-clear-kind]").forEach((el) => {
    el.addEventListener("change", () => {
      const k = (el as HTMLElement).getAttribute("data-history-clear-kind") as HistoryClearKind;
      if ((el as HTMLInputElement).checked) kinds.add(k);
      else kinds.delete(k);
      void refreshCounts();
    });
  });
  overlay.querySelector("#history-clear-cancel-btn")?.addEventListener("click", () => closeHistoryDialog());
  confirmBtn?.addEventListener("click", async () => {
    if (kinds.size === 0) return;
    confirmBtn.disabled = true;
    const res = await sidecarHistoryClear(range, [...kinds]);
    closeHistoryDialog();
    await refreshHistoryView();
    if (res.ok) actionsRef?.onToast?.(t("history.cleared_toast"));
    opts?.onDone?.();
  });
  (overlay.querySelector("#history-clear-range") as HTMLElement | null)?.focus();
  void refreshCounts();
}

// ---------------------------------------------------------------------------
// Settings > History section (src/knowledge.ts accordion)
// ---------------------------------------------------------------------------

interface ImportPanelState {
  open: boolean;
  loading: boolean;
  sources: HistoryImportSource[] | null;
  busyId: string | null;
  results: Record<string, string>;
  pickerBrowser: string;
  pickerPath: string;
}

const importPanel: ImportPanelState = {
  open: false,
  loading: false,
  sources: null,
  busyId: null,
  results: {},
  pickerBrowser: "safari",
  pickerPath: "",
};

const RETENTION_CHOICES: Array<[number, "settings.history.retention_30" | "settings.history.retention_90" | "settings.history.retention_365" | "settings.history.retention_forever"]> = [
  [30, "settings.history.retention_30"],
  [90, "settings.history.retention_90"],
  [365, "settings.history.retention_365"],
  [0, "settings.history.retention_forever"],
];

function renderImportPanelHtml(): string {
  if (!importPanel.open) return "";
  if (importPanel.loading || !importPanel.sources) {
    return `<div class="history-import-panel"><span class="satz-spinner" aria-hidden="true"></span><span class="muted">${escapeHtml(t("settings.history.import_detecting"))}</span></div>`;
  }
  const rows = importPanel.sources
    .map((src) => {
      const res = importPanel.results[src.id];
      const busy = importPanel.busyId === src.id;
      const canImport = src.readable && !src.needs_picker;
      return `
        <div class="history-import-row" data-history-import-source="${escapeHtml(src.id)}">
          <span class="history-import-name truncate"><b>${escapeHtml(src.browser)}</b> <span class="muted">${escapeHtml(src.profile)}</span></span>
          ${
            canImport
              ? `<button type="button" class="btn btn--s" data-history-import-id="${escapeHtml(src.id)}" ${busy || importPanel.busyId ? "disabled" : ""}>${escapeHtml(busy ? t("settings.history.importing") : t("settings.history.import_btn"))}</button>`
              : `<span class="muted">${escapeHtml(t("settings.history.import_needs_access"))}</span>`
          }
          ${res ? `<span class="history-import-result">${escapeHtml(res)}</span>` : ""}
        </div>
      `;
    })
    .join("");
  const pickerRes = importPanel.results.__picker;
  return `
    <div class="history-import-panel">
      ${rows || `<div class="muted">${escapeHtml(t("settings.history.import_none"))}</div>`}
      <div class="history-import-picker">
        <div class="label">${escapeHtml(t("settings.history.import_choose_file"))}</div>
        <div class="muted">${escapeHtml(t("settings.history.import_fda_hint"))}</div>
        <div class="form-row">
          <select id="kb-history-import-browser" class="select" aria-label="${escapeHtml(t("settings.history.import_browser_label"))}">
            ${["safari", "chrome", "edge", "brave", "arc", "vivaldi", "firefox"]
              .map((b) => `<option value="${b}" ${importPanel.pickerBrowser === b ? "selected" : ""}>${escapeHtml(b)}</option>`)
              .join("")}
          </select>
          <input id="kb-history-import-path" class="input" type="text" spellcheck="false" autocomplete="off" placeholder="${escapeHtml(t("settings.history.import_path_ph"))}" value="${escapeHtml(importPanel.pickerPath)}" />
          <button id="kb-history-import-path-btn" type="button" class="btn btn--s" ${importPanel.busyId ? "disabled" : ""}>${escapeHtml(t("settings.history.import_btn"))}</button>
        </div>
        ${pickerRes ? `<div class="history-import-result">${escapeHtml(pickerRes)}</div>` : ""}
      </div>
    </div>
  `;
}

/** Settings > History accordion card body + header (v1.md §2.6 table). */
export function renderHistorySettingsSectionHtml(
  accOpen: boolean,
  wrap: (opts: { open: boolean; title: string; subtitle?: string; count?: string; triggerAttrs: string; bodyInnerHtml: string }) => string
): string {
  if (!isHistoryV1Enabled()) return "";
  const s = state.historySettings;
  const unlocked = isHistorySettingsProfileUnlocked();
  const guest = isGuestSession();
  let body = "";
  if (!unlocked || guest) {
    body = `<div id="settings-history-acc" class="section"><div class="muted" data-history-state="${guest ? "guest" : "locked"}">${escapeHtml(guest ? t("history.guest_empty") : t("settings.history.unlock_hint"))}</div></div>`;
  } else if (!s) {
    // Unlocked but not loaded yet (settings are dropped on every lock and profile switch): never claim "locked".
    // bindHistorySettingsListeners starts the load and re-renders when it lands.
    body = historySettingsLoadState === "failed"
      ? `<div id="settings-history-acc" class="section"><div class="muted" data-history-state="load_failed">${escapeHtml(t("settings.history.load_failed"))}</div><button id="settings-history-retry" type="button" class="btn btn--s">${escapeHtml(t("common.retry"))}</button></div>`
      : `<div id="settings-history-acc" class="section"><div class="muted" data-history-state="loading">${escapeHtml(t("common.loading"))}</div></div>`;
  } else {
    const engine = (SEARCH_ENGINE_IDS as readonly string[]).includes(s.search_engine) ? (s.search_engine as SearchEngineId) : "duckduckgo";
    const engineLabel = getSearchEngineLabel(engine);
    body = `
      <div id="settings-history-acc" class="section history-settings">
        <label class="kb-tel-toggle"><input id="kb-history-enabled" type="checkbox" ${s.enabled ? "checked" : ""} /><span>${escapeHtml(t("settings.history.enabled"))}</span></label>
        ${
          !s.enabled
            ? `<div class="banner history-off-note"><span>${escapeHtml(t("settings.history.off_note"))}</span><button id="kb-history-clear-existing-btn" type="button" class="btn btn--s">${escapeHtml(t("settings.history.clear_existing"))}</button></div>`
            : ""
        }
        <div class="form-row">
          <span class="muted">${escapeHtml(t("settings.history.retention"))}</span>
          <select id="kb-history-retention" class="select">
            ${RETENTION_CHOICES.map(([d, key]) => `<option value="${d}" ${s.retention_days === d ? "selected" : ""}>${escapeHtml(t(key))}</option>`).join("")}
          </select>
        </div>
        <label class="kb-tel-toggle"><input id="kb-history-suggest-pages" type="checkbox" ${s.suggest_pages ? "checked" : ""} /><span>${escapeHtml(t("settings.history.suggest_pages"))}</span></label>
        <label class="kb-tel-toggle"><input id="kb-history-suggest-queries" type="checkbox" ${s.suggest_queries ? "checked" : ""} /><span>${escapeHtml(t("settings.history.suggest_queries"))}</span></label>
        <label class="kb-tel-toggle"><input id="kb-history-hide-sensitive" type="checkbox" ${s.hide_sensitive ? "checked" : ""} /><span>${escapeHtml(t("settings.history.hide_sensitive"))}</span></label>
        <div class="form-row">
          <span class="muted">${escapeHtml(t("search.engine_label"))}</span>
          <select id="kb-history-engine" class="select">
            ${SEARCH_ENGINE_IDS.map((id) => `<option value="${id}" ${engine === id ? "selected" : ""}>${escapeHtml(getSearchEngineLabel(id))}</option>`).join("")}
          </select>
        </div>
        <div class="label">${escapeHtml(t("settings.history.agent_search_label"))}</div>
        <div class="muted" data-agent-search-engine="${escapeHtml(engine)}">${escapeHtml(agentSearchLine(engine, Boolean(s.agent_kagi_session)))}</div>
        ${
          engine === "kagi"
            ? `<label class="kb-tel-toggle"><input id="kb-history-agent-kagi" type="checkbox" ${s.agent_kagi_session ? "checked" : ""} /><span>${escapeHtml(t("settings.history.agent_kagi_toggle"))}</span></label>
        <div class="muted">${escapeHtml(t("settings.history.agent_kagi_hint"))}</div>`
            : ""
        }
        <label class="kb-tel-toggle"><input id="kb-history-remote" type="checkbox" ${s.remote_suggest ? "checked" : ""} /><span>${escapeHtml(t("search.remote_toggle", { engine: engineLabel }))}</span></label>
        <div class="${s.remote_suggest ? "banner warn" : "muted"} history-remote-warning">${escapeHtml(t("search.remote_warning", { engine: engineLabel }))}</div>
        <div class="form-row">
          <button id="kb-history-clear-btn" type="button" class="btn">${escapeHtml(t("history.clear_btn"))}</button>
          <button id="kb-history-open-btn" type="button" class="btn btn--ghost">${escapeHtml(t("settings.history.open_view"))}</button>
          <button id="kb-history-import-btn" type="button" class="btn btn--ghost" aria-expanded="${importPanel.open ? "true" : "false"}">${escapeHtml(t("settings.history.import_title"))}</button>
        </div>
        ${renderImportPanelHtml()}
      </div>
    `;
  }
  return wrap({
    open: accOpen,
    title: t("settings.history.title"),
    subtitle: t("settings.history.subtitle"),
    count: s ? (s.enabled ? t("settings.history.on") : t("settings.history.off")) : undefined,
    triggerAttrs: `data-settings-accordion="history"`,
    bodyInnerHtml: body,
  });
}

/** v0.44: how agent web search uses the chosen engine (Settings > History; reused by onboarding `ob.privacy`). */
export function agentSearchLine(engine: SearchEngineId, kagiSession: boolean): string {
  if (engine === "kagi") {
    return kagiSession ? t("settings.history.agent_search_line_kagi_login") : t("settings.history.agent_search_line_kagi_off");
  }
  return t("settings.history.agent_search_line", { engine: getSearchEngineLabel(engine) });
}

/** v0.42 `ob.import`: the Settings > History import of one detected source, reused by onboarding. */
export async function importHistoryFromSource(sourceId: string): Promise<{ ok: boolean; message: string }> {
  const res = await sidecarHistoryImport({ source_id: sourceId });
  clearHistorySuggestCaches();
  return { ok: Boolean(res.ok), message: formatImportResult(res) };
}

function formatImportResult(res: { ok: boolean; imported?: { urls: number; visits: number; queries: number }; error?: string }): string {
  if (!res.ok) return t("settings.history.import_failed");
  const im = res.imported ?? { urls: 0, visits: 0, queries: 0 };
  return t("settings.history.import_done", { urls: im.urls, visits: im.visits, queries: im.queries });
}

/** Bind Settings > History controls; `rerender` repaints the Settings view. */
export function bindHistorySettingsListeners(container: HTMLElement, rerender: () => void): void {
  if (!isHistoryV1Enabled()) return;
  if (isHistorySettingsProfileUnlocked() && !isGuestSession() && !state.historySettings && historySettingsLoadState !== "loading") {
    if (historySettingsLoadState !== "failed") void ensureHistorySettingsLoaded(rerender);
    container.querySelector("#settings-history-retry")?.addEventListener("click", () => {
      historySettingsLoadState = "idle";
      void ensureHistorySettingsLoaded(rerender);
      rerender();
    });
  }
  const save = async (patch: Partial<HistorySettings>) => {
    const next = await sidecarHistorySetSettings(patch);
    if (next) state.historySettings = next;
    clearHistorySuggestCaches();
    rerender();
  };
  const bindToggle = (id: string, key: keyof HistorySettings) => {
    container.querySelector(id)?.addEventListener("change", (e) => {
      void save({ [key]: (e.target as HTMLInputElement).checked } as Partial<HistorySettings>);
    });
  };
  bindToggle("#kb-history-enabled", "enabled");
  bindToggle("#kb-history-suggest-pages", "suggest_pages");
  bindToggle("#kb-history-suggest-queries", "suggest_queries");
  bindToggle("#kb-history-hide-sensitive", "hide_sensitive");
  bindToggle("#kb-history-remote", "remote_suggest");
  bindToggle("#kb-history-agent-kagi", "agent_kagi_session");
  container.querySelector("#kb-history-retention")?.addEventListener("change", (e) => {
    void save({ retention_days: Number((e.target as HTMLSelectElement).value) });
  });
  container.querySelector("#kb-history-engine")?.addEventListener("change", (e) => {
    void save({ search_engine: (e.target as HTMLSelectElement).value });
  });
  container.querySelector("#kb-history-clear-btn")?.addEventListener("click", () => {
    openClearBrowsingDataDialog({ onDone: rerender });
  });
  container.querySelector("#kb-history-clear-existing-btn")?.addEventListener("click", () => {
    openClearBrowsingDataDialog({ range: "all", onDone: rerender });
  });
  container.querySelector("#kb-history-open-btn")?.addEventListener("click", () => {
    openHistoryView();
  });
  container.querySelector("#kb-history-import-btn")?.addEventListener("click", async () => {
    importPanel.open = !importPanel.open;
    if (importPanel.open && !importPanel.sources) {
      importPanel.loading = true;
      rerender();
      importPanel.sources = await sidecarHistoryImportSources();
      importPanel.loading = false;
    }
    rerender();
  });
  container.querySelectorAll("[data-history-import-id]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = (btn as HTMLElement).getAttribute("data-history-import-id") || "";
      if (!id || importPanel.busyId) return;
      importPanel.busyId = id;
      rerender();
      const res = await sidecarHistoryImport({ source_id: id });
      importPanel.busyId = null;
      importPanel.results[id] = formatImportResult(res);
      clearHistorySuggestCaches();
      rerender();
    });
  });
  container.querySelector("#kb-history-import-browser")?.addEventListener("change", (e) => {
    importPanel.pickerBrowser = (e.target as HTMLSelectElement).value;
  });
  container.querySelector("#kb-history-import-path")?.addEventListener("input", (e) => {
    importPanel.pickerPath = (e.target as HTMLInputElement).value;
  });
  container.querySelector("#kb-history-import-path-btn")?.addEventListener("click", async () => {
    const path = importPanel.pickerPath.trim();
    if (!path || importPanel.busyId) return;
    importPanel.busyId = "__picker";
    rerender();
    const res = await sidecarHistoryImport({ browser: importPanel.pickerBrowser, path });
    importPanel.busyId = null;
    importPanel.results.__picker = formatImportResult(res);
    clearHistorySuggestCaches();
    rerender();
  });
}

/** Lock / profile switch: drop view state and any open dialog. */
export function resetHistoryViewForLock(): void {
  state.historyViewOpen = false;
  state.historySettings = null;
  historySettingsLoadState = "idle";
  vm.items = [];
  vm.q = "";
  vm.host = "";
  vm.loaded = false;
  vm.menuIdx = null;
  importPanel.open = false;
  importPanel.sources = null;
  importPanel.results = {};
  importPanel.pickerPath = "";
  document.getElementById(LAYER_ID)?.remove();
  closeHistoryDialog();
}
