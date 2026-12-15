/*
  v0.24 F1: find-in-page bar for site tabs.

  A slim strip docked at the top of the active site tab's viewport, above the webview slot. Child webviews are
  native views layered over the shell DOM, so nothing may render on top of a page: the strip pushes the slot (and
  with it the measured webview bounds) down by one row instead. The in-page work runs in the fixed engine behind
  the `find_in_tab` command (CSS Custom Highlight API, `<mark>` fallback).
*/
import { icon } from "./design-system/icons";
import { apiFindInTab, apiFocusWebview, type FindInTabResult } from "./api";
import { t } from "./i18n";
import { state } from "./state";
import { scheduleWebviewLayoutSync } from "./tabs";

interface FindState {
  tabId: string;
  url: string;
  total: number;
  index: number;
  capped: boolean;
  skippedFrames: number;
  matchCase: boolean;
}

const BAR_ID = "satz-find-bar";
const lastQueryByTab = new Map<string, string>();
let open: FindState | null = null;
let debounce: number | null = null;
let seq = 0;

function escapeAttr(s: string): string {
  return s.replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function activeSiteTab(): { id: string; url: string } | null {
  const detail = state.activeDetail;
  if (!detail || state.compareMode) return null;
  const tab = detail.tabs.find((tb) => tb.id === state.activeTabId && tb.is_open);
  if (!tab || tab.kind === "compose" || tab.kind === "mail" || tab.url.startsWith("satzmail://")) return null;
  if (!/^https?:\/\//i.test(tab.url)) return null;
  return { id: tab.id, url: tab.url };
}

export function isFindBarOpen(): boolean {
  return open !== null;
}

function barEl(): HTMLElement | null {
  return document.getElementById(BAR_ID);
}

function inputEl(): HTMLInputElement | null {
  return document.getElementById(`${BAR_ID}-input`) as HTMLInputElement | null;
}

function countText(): string {
  if (!open) return "";
  const q = inputEl()?.value ?? "";
  if (!q.trim()) return "";
  if (open.total === 0) return t("find.no_results");
  const total = open.capped ? t("find.capped_total", { total: open.total }) : String(open.total);
  return t("find.count", { index: open.index, total });
}

function updateCount(): void {
  const el = document.getElementById(`${BAR_ID}-count`);
  if (el) {
    el.textContent = countText();
    el.classList.toggle("miss", Boolean(open && open.total === 0 && (inputEl()?.value ?? "").trim()));
    el.title = open && open.skippedFrames > 0 ? t("find.frames_skipped", { count: open.skippedFrames }) : "";
  }
  const caseBtn = document.getElementById(`${BAR_ID}-case`);
  caseBtn?.classList.toggle("on", Boolean(open?.matchCase));
  caseBtn?.setAttribute("aria-pressed", open?.matchCase ? "true" : "false");
}

function barHtml(query: string): string {
  return `
    <div class="find-bar-inner" role="search">
      ${icon("search", "ico-sm")}
      <input id="${BAR_ID}-input" class="find-input" type="text" spellcheck="false" autocomplete="off"
        placeholder="${escapeAttr(t("find.placeholder"))}" aria-label="${escapeAttr(t("find.placeholder"))}"
        value="${escapeAttr(query)}" />
      <span id="${BAR_ID}-count" class="find-count" aria-live="polite"></span>
      <button id="${BAR_ID}-case" type="button" class="ibtn ibtn--s find-case" title="${escapeAttr(t("find.match_case"))}" aria-pressed="false">Aa</button>
      <button id="${BAR_ID}-prev" type="button" class="ibtn ibtn--s" title="${escapeAttr(t("find.previous"))}">${icon("up", "ico-sm")}</button>
      <button id="${BAR_ID}-next" type="button" class="ibtn ibtn--s" title="${escapeAttr(t("find.next"))}">${icon("chev", "ico-sm")}</button>
      <button id="${BAR_ID}-close" type="button" class="ibtn ibtn--s" title="${escapeAttr(t("find.close"))}">${icon("x", "ico-sm")}</button>
    </div>
  `;
}

/** Inserts (or re-inserts after a viewport re-render) the bar above the active tab's webview slot. */
function mountBar(tabId: string, query: string): boolean {
  const slot = document.getElementById(`webview-slot-${tabId}`);
  if (!slot || !slot.parentElement) return false;
  let bar = barEl();
  if (bar && bar.nextElementSibling === slot) return true;
  bar?.remove();
  bar = document.createElement("div");
  bar.id = BAR_ID;
  bar.className = "find-bar";
  bar.innerHTML = barHtml(query);
  slot.parentElement.insertBefore(bar, slot);
  bindBar(bar);
  updateCount();
  scheduleWebviewLayoutSync();
  return true;
}

function bindBar(bar: HTMLElement): void {
  const input = inputEl();
  input?.addEventListener("input", () => {
    if (!open) return;
    lastQueryByTab.set(open.tabId, input.value);
    if (debounce !== null) window.clearTimeout(debounce);
    debounce = window.setTimeout(() => void run("search"), 120);
  });
  input?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      void run(e.shiftKey ? "prev" : "next");
    } else if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      closeFindBar();
    }
  });
  bar.querySelector(`#${BAR_ID}-prev`)?.addEventListener("click", () => void run("prev"));
  bar.querySelector(`#${BAR_ID}-next`)?.addEventListener("click", () => void run("next"));
  bar.querySelector(`#${BAR_ID}-close`)?.addEventListener("click", () => closeFindBar());
  bar.querySelector(`#${BAR_ID}-case`)?.addEventListener("click", () => {
    if (!open) return;
    open.matchCase = !open.matchCase;
    updateCount();
    void run("search");
  });
}

async function run(op: "search" | "next" | "prev"): Promise<void> {
  if (!open) return;
  const st = open;
  const query = inputEl()?.value ?? lastQueryByTab.get(st.tabId) ?? "";
  if (!query.trim()) {
    const res = await apiFindInTab(st.tabId, "clear", "", false);
    applyResult(st, res, ++seq);
    return;
  }
  const mySeq = ++seq;
  const res = await apiFindInTab(st.tabId, op, query, st.matchCase);
  applyResult(st, res, mySeq);
}

function applyResult(st: FindState, res: FindInTabResult, mySeq: number): void {
  if (open !== st || mySeq !== seq) return; // a newer keystroke or a close superseded this response
  st.total = Number(res.total ?? 0);
  st.index = Number(res.index ?? 0);
  st.capped = Boolean(res.capped);
  st.skippedFrames = Number(res.skipped_frames ?? 0);
  updateCount();
}

/** Cmd/Ctrl+F: opens (or refocuses) the bar on the active site tab. Returns false when there is no site tab. */
export function openFindBar(): boolean {
  const tab = activeSiteTab();
  if (!tab) return false;
  if (open && open.tabId !== tab.id) closeFindBar({ refocusPage: false });
  const query = lastQueryByTab.get(tab.id) ?? "";
  if (!open) {
    open = { tabId: tab.id, url: tab.url, total: 0, index: 0, capped: false, skippedFrames: 0, matchCase: false };
  }
  if (!mountBar(tab.id, query)) {
    open = null;
    return false;
  }
  void apiFocusWebview(null);
  window.setTimeout(() => {
    const input = inputEl();
    input?.focus();
    input?.select();
  }, 30);
  if (query.trim()) void run("search");
  return true;
}

/** Cmd/Ctrl+G, F3 (and the Shift variants). Opens the bar first when it is closed. */
export function findStep(direction: "next" | "prev"): void {
  if (!open) {
    if (!openFindBar()) return;
    if (!(lastQueryByTab.get(open!.tabId) ?? "").trim()) return;
  }
  void run(direction);
}

export function closeFindBar(opts: { refocusPage?: boolean } = {}): void {
  if (!open) return;
  const st = open;
  open = null;
  seq++;
  if (debounce !== null) {
    window.clearTimeout(debounce);
    debounce = null;
  }
  barEl()?.remove();
  void apiFindInTab(st.tabId, "clear", "", false);
  scheduleWebviewLayoutSync();
  if (opts.refocusPage !== false && state.activeTabId === st.tabId) void apiFocusWebview(st.tabId);
}

/**
 * Call after the workspace viewport re-renders. Keeps the bar on its tab, closes it (clearing highlights) when the
 * user switched tabs, and re-runs the search after the page navigated (the new document has no highlights).
 */
export function syncFindBarAfterRender(): void {
  if (!open) return;
  const tab = activeSiteTab();
  if (!tab || tab.id !== open.tabId) {
    closeFindBar({ refocusPage: false });
    return;
  }
  const query = lastQueryByTab.get(tab.id) ?? "";
  if (!mountBar(tab.id, query)) return;
  if (tab.url !== open.url) {
    open.url = tab.url;
    open.total = 0;
    open.index = 0;
    updateCount();
    if (query.trim()) window.setTimeout(() => void run("search"), 600);
  }
}
