import {
  apiActivateNotification,
  apiClearAllNotifications,
  apiDismissNotification,
  apiGetNotificationSettings,
  apiGetNotificationUnreadCount,
  apiGetSiteNotificationPermission,
  apiListNotifications,
  apiListSiteNotificationPermissions,
  apiMarkNotificationsRead,
  apiRemoveNotification,
  apiRemoveSiteNotificationPermission,
  apiResolveNotificationPermissionRequest,
  apiRestoreNotification,
  apiSetNotificationSettings,
  apiSetSiteNotificationPermission,
} from "./api";
import { icon } from "./design-system/icons";
import { bindFaviconFallbacks } from "./favicon";
import { t } from "./i18n";
import {
  escapeHtml,
  extractDomain,
  formatRelativeTime,
  isAppLocked,
  isNotifDndCurrentlyActive,
  isNotificationsV1Enabled,
  isPasswordsV2Enabled,
  state,
} from "./state";
import type {
  NotificationActivateResult,
  NotificationAddedEvent,
  NotificationItem,
  NotificationSettings,
  PendingNotificationPermRequest,
  SitePermissionState,
} from "./types";

const BANNER_LIFETIME_MS = 6000;

export interface NotificationsUiCallbacks {
  onSelectConversation: (conversationId: string, targetTabId?: string | null) => Promise<void> | void;
  onRefreshActiveDetail: (conversationId: string) => Promise<void> | void;
  onOpenSettings: (section?: "notifications" | "updates" | "models") => Promise<void> | void;
  onFocusTab: (tabId: string) => void;
  onOpenMailMessage: (messageId: string, title: string) => Promise<void> | void;
  onOpenMailLane: (lane: "inbox" | "pings") => Promise<void> | void;
  onRenderRail: () => void;
  onToast: (msg: string, variant?: "info" | "danger") => void;
}

let registeredCallbacks: NotificationsUiCallbacks | null = null;
let bannerTickIntervalId: number | null = null;
let undoTimerId: number | null = null;

export function registerNotificationCallbacks(cb: NotificationsUiCallbacks): void {
  registeredCallbacks = cb;
}

export function formatNotifBadgeCount(count: number): string {
  if (count <= 0) return "";
  if (count > 9) return "9+";
  return String(count);
}

export function syncNotifBellBadgeDom(): void {
  const btn = document.getElementById("rail-notifications-btn");
  if (!btn) return;
  const dndOn = isNotifDndCurrentlyActive();
  const unread = Math.max(0, state.notifUnreadCount || 0);
  const badgeText = formatNotifBadgeCount(unread);
  btn.classList.toggle("active", state.notifFeedOpen);
  btn.classList.toggle("on", state.notifFeedOpen);
  btn.setAttribute("aria-expanded", state.notifFeedOpen ? "true" : "false");
  btn.setAttribute("aria-label", t("notif.bell_aria", { count: unread }));
  btn.setAttribute("title", t("notif.bell_title"));
  btn.innerHTML = `
    ${icon(dndOn ? "bell-off" : "bell")}
    ${badgeText ? `<span class="notif-badge-count">${escapeHtml(badgeText)}</span>` : ""}
  `;
}

function defaultNotifSettings(): NotificationSettings {
  return {
    master_enabled: true,
    banners_enabled: true,
    os_enabled: true,
    badge_enabled: true,
    dnd_enabled: false,
    dnd_until: null,
    dnd_schedule_enabled: false,
    dnd_schedule_start: "22:00",
    dnd_schedule_end: "08:00",
    mail_enabled: true,
    mail_include_subject: true,
    system_enabled: true,
    retention_days: 30,
    os_permission_hint_dismissed: false,
  };
}

function getSourceDisplayName(item: NotificationItem): string {
  if (item.source_kind === "mail") return t("notif.source_mail");
  if (item.source_kind === "system") return t("notif.source_system");
  if (item.origin) return extractDomain(item.origin);
  if (item.page_url) return extractDomain(item.page_url);
  return t("notif.bell_title");
}

function getConversationLabel(convId: string | null | undefined): string {
  if (!convId) return "";
  const conv = state.conversations.find((c) => c.id === convId);
  return conv?.title?.trim() || "";
}

function renderNotifAvatarHtml(item: NotificationItem): string {
  // Never issue remote HTTP fetches for icons; use already cached data-URL favicon or a letter avatar.
  const candUrls = [item.page_url, item.origin].filter(Boolean);
  for (const url of candUrls) {
    const cached = state.siteFavicons[url] || state.siteFavicons[url.replace(/\/+$/, "")];
    if (cached && cached.startsWith("data:image/") && !state.failedFaviconSrcs[cached]) {
      return `<img class="favicon notif-avatar-img" src="${escapeHtml(cached)}" alt="" referrerpolicy="no-referrer" /><span class="favicon-fallback notif-avatar hidden">${escapeHtml((getSourceDisplayName(item)[0] || "N").toUpperCase())}</span>`;
    }
  }
  const ch = (getSourceDisplayName(item)[0] || "N").toUpperCase();
  return `<span class="notif-avatar" aria-hidden="true">${escapeHtml(ch)}</span>`;
}

function formatNotifTimestamp(isoOrEpoch: string): string {
  const parsedMs = Date.parse(isoOrEpoch);
  if (Number.isFinite(parsedMs) && parsedMs > 0) {
    return formatRelativeTime(String(Math.floor(parsedMs / 1000)));
  }
  return formatRelativeTime(isoOrEpoch);
}

function dayBucketForItem(isoOrEpoch: string): "today" | "yesterday" | "earlier" {
  const parsedMs = Date.parse(isoOrEpoch);
  const tsMs = Number.isFinite(parsedMs)
    ? parsedMs
    : Number.isFinite(Number(isoOrEpoch))
      ? Number(isoOrEpoch) * 1000
      : Date.now();
  const d = new Date(tsMs);
  const now = new Date();
  const todayStart = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const yestStart = todayStart - 86_400_000;
  const itemDayStart = new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  if (itemDayStart >= todayStart) return "today";
  if (itemDayStart >= yestStart) return "yesterday";
  return "earlier";
}

function ensureBannerTicker(): void {
  const hasTimedBanner = state.notifBanners.some((b) => !b.item.require_interaction);
  if (!hasTimedBanner) {
    if (bannerTickIntervalId !== null) {
      window.clearInterval(bannerTickIntervalId);
      bannerTickIntervalId = null;
    }
    return;
  }
  if (bannerTickIntervalId !== null) return;
  bannerTickIntervalId = window.setInterval(() => {
    const now = Date.now();
    let removedAny = false;
    const next: typeof state.notifBanners = [];
    for (const b of state.notifBanners) {
      if (b.item.require_interaction) {
        next.push(b);
        continue;
      }
      if (!b.paused) {
        const dt = Math.max(0, now - b.lastTickMs);
        b.remainingMs -= dt;
      }
      b.lastTickMs = now;
      if (b.remainingMs <= 0) {
        removedAny = true;
      } else {
        next.push(b);
      }
    }
    if (removedAny) {
      state.notifBanners = next;
      renderNotifBanners();
    }
    if (!state.notifBanners.some((b) => !b.item.require_interaction)) {
      if (bannerTickIntervalId !== null) {
        window.clearInterval(bannerTickIntervalId);
        bannerTickIntervalId = null;
      }
    }
  }, 250);
}

export function getVisibleBannerCap(): number {
  if (typeof window !== "undefined" && window.innerHeight > 0 && window.innerHeight < 560) {
    return 1;
  }
  return 3;
}

export function renderNotifBanners(): void {
  const host = document.getElementById("region-notif-banners");
  if (!host) return;
  if (
    isAppLocked() ||
    !isNotificationsV1Enabled() ||
    state.notifFeedOpen ||
    state.profileMenuOpen ||
    state.notifBanners.length === 0
  ) {
    host.classList.add("hidden");
    host.innerHTML = "";
    ensureBannerTicker();
    return;
  }

  host.classList.remove("hidden");
  const cap = getVisibleBannerCap();
  const visible = state.notifBanners.slice(-cap); // newest nearest bottom (.side-foot)
  const overflowCount = Math.max(0, state.notifBanners.length - visible.length);
  const allSilent = visible.every((b) => b.item.silent);
  host.setAttribute("aria-live", allSilent ? "off" : "polite");

  const moreBtnHtml =
    overflowCount > 0
      ? `<button type="button" id="notif-banners-more-btn" class="btn btn--secondary btn--s notif-more-btn">${escapeHtml(t("notif.more_banners", { count: overflowCount }))}</button>`
      : "";

  const cardsHtml = visible
    .map((entry) => {
      const it = entry.item;
      const source = getSourceDisplayName(it);
      const convTitle = getConversationLabel(it.conversation_id);
      const relTime = formatNotifTimestamp(it.created_at);
      return `
        <div
          class="notif-banner ${entry.closedNotice ? "is-closed-notice" : ""}"
          tabindex="0"
          role="button"
          data-notif-banner-id="${escapeHtml(it.id)}"
        >
          ${renderNotifAvatarHtml(it)}
          <div class="notif-main">
            <div class="notif-meta-row">
              <span class="notif-source">${escapeHtml(source)}</span>
              ${convTitle ? `<span class="notif-conv">${escapeHtml(convTitle)}</span>` : ""}
              <span class="notif-time">${escapeHtml(relTime)}</span>
            </div>
            <div class="notif-title">${escapeHtml(entry.closedNotice ? t("notif.tab_closed_notice") : it.title)}</div>
            ${
              it.body && !entry.closedNotice
                ? `<div class="notif-body">${escapeHtml(it.body)}</div>`
                : ""
            }
            ${
              it.require_interaction && !entry.closedNotice
                ? `<div class="notif-badges"><span class="notif-pin-tag">${escapeHtml(t("notif.pinned_tag"))}</span></div>`
                : ""
            }
          </div>
          <button
            class="notif-close"
            type="button"
            data-notif-dismiss-id="${escapeHtml(it.id)}"
            aria-label="${escapeHtml(t("notif.dismiss_banner"))}"
            title="${escapeHtml(t("notif.dismiss_banner"))}"
          >${icon("x", "ico-xs")}</button>
        </div>
      `;
    })
    .join("");

  host.innerHTML = `${moreBtnHtml}${cardsHtml}`;
  bindFaviconFallbacks(host);

  host.querySelector("#notif-banners-more-btn")?.addEventListener("click", (e) => {
    e.stopPropagation();
    void openNotifFeed();
  });

  host.querySelectorAll<HTMLElement>("[data-notif-banner-id]").forEach((el) => {
    const nid = el.getAttribute("data-notif-banner-id") || "";
    const entry = state.notifBanners.find((b) => b.item.id === nid);
    if (!entry) return;

    const pause = () => {
      const now = Date.now();
      if (!entry.paused) {
        entry.remainingMs -= Math.max(0, now - entry.lastTickMs);
      }
      entry.paused = true;
      entry.lastTickMs = now;
    };
    const resume = () => {
      entry.paused = false;
      entry.lastTickMs = Date.now();
    };
    el.addEventListener("mouseenter", pause);
    el.addEventListener("focusin", pause);
    el.addEventListener("mouseleave", resume);
    el.addEventListener("focusout", resume);

    el.addEventListener("click", (e) => {
      const target = e.target as HTMLElement | null;
      if (target?.closest("[data-notif-dismiss-id]")) return;
      e.stopPropagation();
      void activateNotificationById(nid);
    });

    el.addEventListener("contextmenu", (e) => {
      e.preventDefault();
      e.stopPropagation();
      void dismissBannerById(nid);
    });

    el.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && e.target === el) {
        e.preventDefault();
        void activateNotificationById(nid);
      } else if (e.key === "Delete" || e.key === "Backspace") {
        e.preventDefault();
        void dismissBannerById(nid);
      }
    });
  });

  host.querySelectorAll<HTMLButtonElement>("[data-notif-dismiss-id]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const nid = btn.getAttribute("data-notif-dismiss-id") || "";
      if (nid) void dismissBannerById(nid);
    });
  });

  ensureBannerTicker();
}

function upsertFeedItemLocal(item: NotificationItem): void {
  const without = state.notifFeedItems.filter((x) => x.id !== item.id);
  state.notifFeedItems = [item, ...without];
}

function markItemReadLocal(id: string): void {
  const nowIso = new Date().toISOString();
  state.notifFeedItems = state.notifFeedItems.map((it) =>
    it.id === id ? { ...it, read_at: it.read_at || nowIso } : it
  );
  if (state.notifFeedFilter === "unread") {
    state.notifFeedItems = state.notifFeedItems.filter((it) => !it.read_at);
  }
}

export async function dismissBannerById(id: string): Promise<void> {
  state.notifBanners = state.notifBanners.filter((b) => b.item.id !== id);
  markItemReadLocal(id);
  renderNotifBanners();
  if (state.notifFeedOpen) renderNotifFeed();
  const nextUnread = await apiDismissNotification(id);
  state.notifUnreadCount = nextUnread;
  syncNotifBellBadgeDom();
}

async function applyNotificationNavigation(res: NotificationActivateResult): Promise<void> {
  const cb = registeredCallbacks;
  if (!cb) return;
  if (res.source_kind === "system") {
    if (res.source_id === "update") {
      await cb.onOpenSettings("updates");
      return;
    }
    if (res.source_id === "model_download" || res.source_id === "voice_download") {
      await cb.onOpenSettings("models");
      return;
    }
  }
  if (res.source_kind === "mail") {
    // Mail notifications point at a message (`mail:<id>`) or a lane (grouped "N new emails").
    const pageUrl = String(res.page_url || "");
    const sid = String(res.source_id || "");
    const mid = pageUrl.startsWith("satzmail://message/")
      ? pageUrl.slice("satzmail://message/".length).split("/")[0].trim()
      : sid.startsWith("mail:")
        ? sid.slice("mail:".length).trim()
        : "";
    if (mid) {
      await cb.onOpenMailMessage(mid, res.item?.body || res.item?.title || "mail");
      return;
    }
    await cb.onOpenMailLane(res.tab_id === "lane:pings" ? "pings" : "inbox");
    return;
  }
  if (res.conversation_missing || !res.conversation_id) {
    return;
  }
  await cb.onSelectConversation(res.conversation_id, res.tab_id ?? null);
  if (res.reopened_tab && res.tab_id) {
    await cb.onRefreshActiveDetail(res.conversation_id);
    cb.onFocusTab(res.tab_id);
  } else if (res.tab_id && !res.tab_id.startsWith("lane:")) {
    cb.onFocusTab(res.tab_id);
  }
}

export async function activateNotificationById(id: string): Promise<void> {
  const res = await apiActivateNotification(id);
  if (!res) {
    state.notifBanners = state.notifBanners.filter((b) => b.item.id !== id);
    renderNotifBanners();
    return;
  }
  state.notifUnreadCount = res.unread_count;
  markItemReadLocal(id);
  syncNotifBellBadgeDom();

  if (res.conversation_missing && res.source_kind !== "system") {
    const existing = state.notifBanners.find((b) => b.item.id === id);
    if (existing) {
      existing.closedNotice = true;
      existing.paused = false;
      existing.remainingMs = 2400;
      existing.lastTickMs = Date.now();
      renderNotifBanners();
    } else {
      registeredCallbacks?.onToast(t("notif.tab_closed_notice"), "info");
    }
    if (state.notifFeedOpen) renderNotifFeed();
    return;
  }

  state.notifBanners = state.notifBanners.filter((b) => b.item.id !== id);
  if (state.notifFeedOpen) {
    state.notifFeedOpen = false;
    state.notifFeedMenuOpen = false;
  }
  renderNotifBanners();
  renderNotifFeed();
  await applyNotificationNavigation(res);
}

export async function loadInitialNotifFeed(filter: "all" | "unread" = state.notifFeedFilter): Promise<void> {
  state.notifFeedFilter = filter;
  state.notifFeedLoading = true;
  renderNotifFeed();
  const res = await apiListNotifications(null, 50, filter);
  state.notifFeedItems = res.items;
  state.notifFeedCursor = res.next_cursor;
  state.notifFeedHasMore = res.has_more;
  state.notifUnreadCount = res.unread_count;
  state.notifFeedLoading = false;
  syncNotifBellBadgeDom();
  renderNotifFeed();
}

export async function loadMoreNotifFeed(): Promise<void> {
  if (state.notifFeedLoading || !state.notifFeedHasMore || !state.notifFeedCursor) return;
  state.notifFeedLoading = true;
  const listEl = document.getElementById("notif-feed-scroll-list");
  const prevScrollTop = listEl?.scrollTop ?? 0;
  const res = await apiListNotifications(state.notifFeedCursor, 50, state.notifFeedFilter);
  const seen = new Set(state.notifFeedItems.map((x) => x.id));
  const extra = res.items.filter((x) => !seen.has(x.id));
  state.notifFeedItems = [...state.notifFeedItems, ...extra];
  state.notifFeedCursor = res.next_cursor;
  state.notifFeedHasMore = res.has_more;
  state.notifUnreadCount = res.unread_count;
  state.notifFeedLoading = false;
  syncNotifBellBadgeDom();
  renderNotifFeed();
  const nextListEl = document.getElementById("notif-feed-scroll-list");
  if (nextListEl && prevScrollTop > 0) {
    nextListEl.scrollTop = prevScrollTop;
  }
}

export async function openNotifFeed(): Promise<void> {
  if (!isNotificationsV1Enabled()) return;
  state.profileMenuOpen = false;
  state.telemetryOpen = false;
  state.notifFeedOpen = true;
  state.notifFeedMenuOpen = false;
  syncNotifBellBadgeDom();
  renderNotifBanners();
  await loadInitialNotifFeed(state.notifFeedFilter);
  // Opening the feed means the user has seen what is in it: the bell counts only unseen items.
  // Rows keep their "new" dot for this opening (local items are left as loaded).
  if (state.notifUnreadCount > 0) {
    state.notifUnreadCount = await apiMarkNotificationsRead({ all: true });
    syncNotifBellBadgeDom();
  }
}

export function closeNotifFeed(): void {
  if (!state.notifFeedOpen && !state.notifFeedMenuOpen) return;
  state.notifFeedOpen = false;
  state.notifFeedMenuOpen = false;
  syncNotifBellBadgeDom();
  renderNotifFeed();
  renderNotifBanners();
}

export async function toggleNotifFeed(): Promise<void> {
  if (state.notifFeedOpen) {
    closeNotifFeed();
  } else {
    await openNotifFeed();
  }
}

async function removeFeedRowWithUndo(id: string): Promise<void> {
  const removedItem = state.notifFeedItems.find((x) => x.id === id) ?? null;
  state.notifFeedItems = state.notifFeedItems.filter((x) => x.id !== id);
  state.notifBanners = state.notifBanners.filter((b) => b.item.id !== id);
  if (undoTimerId !== null) {
    window.clearTimeout(undoTimerId);
    undoTimerId = null;
  }
  if (removedItem) {
    state.notifUndoRemove = {
      item: removedItem,
      expiresAtMs: Date.now() + 5000,
    };
    undoTimerId = window.setTimeout(() => {
      state.notifUndoRemove = null;
      undoTimerId = null;
      renderNotifFeed();
    }, 5000);
  }
  const unread = await apiRemoveNotification(id);
  state.notifUnreadCount = unread;
  syncNotifBellBadgeDom();
  renderNotifBanners();
  renderNotifFeed();
}

async function undoLastFeedRemove(): Promise<void> {
  const pending = state.notifUndoRemove;
  if (!pending) return;
  if (undoTimerId !== null) {
    window.clearTimeout(undoTimerId);
    undoTimerId = null;
  }
  state.notifUndoRemove = null;
  const { item, unreadCount } = await apiRestoreNotification(pending.item.id);
  state.notifUnreadCount = unreadCount;
  if (item) {
    upsertFeedItemLocal(item);
  } else {
    upsertFeedItemLocal(pending.item);
  }
  syncNotifBellBadgeDom();
  renderNotifFeed();
}

async function setDndPreset(mode: "1h" | "morning" | "forever" | "off"): Promise<void> {
  const cur = state.notifSettings ?? (await apiGetNotificationSettings()) ?? defaultNotifSettings();
  let dndEnabled = false;
  let dndUntil: string | null = null;
  if (mode === "1h") {
    dndEnabled = true;
    dndUntil = new Date(Date.now() + 3_600_000).toISOString();
  } else if (mode === "morning") {
    dndEnabled = true;
    const target = new Date();
    target.setDate(target.getDate() + 1);
    target.setHours(8, 0, 0, 0);
    dndUntil = target.toISOString();
  } else if (mode === "forever") {
    dndEnabled = true;
    dndUntil = null;
  }
  const saved = await apiSetNotificationSettings({
    ...cur,
    dnd_enabled: dndEnabled,
    dnd_until: dndUntil,
  });
  if (saved) state.notifSettings = saved;
  state.notifFeedMenuOpen = false;
  syncNotifBellBadgeDom();
  renderNotifFeed();
}

export function renderNotifFeed(): void {
  const host = document.getElementById("region-notif-feed-host");
  if (!host) return;
  if (isAppLocked() || !isNotificationsV1Enabled() || !state.notifFeedOpen) {
    host.classList.add("hidden");
    host.innerHTML = "";
    return;
  }

  host.classList.remove("hidden");
  const dndActive = isNotifDndCurrentlyActive();
  const visibleItems =
    state.notifFeedFilter === "unread"
      ? state.notifFeedItems.filter((x) => !x.read_at)
      : state.notifFeedItems;

  const grouped: Record<"today" | "yesterday" | "earlier", NotificationItem[]> = {
    today: [],
    yesterday: [],
    earlier: [],
  };
  for (const it of visibleItems) {
    grouped[dayBucketForItem(it.created_at)].push(it);
  }

  const renderGroupHtml = (bucket: "today" | "yesterday" | "earlier", label: string) => {
    const list = grouped[bucket];
    if (list.length === 0) return "";
    return `
      <div class="notif-group-hdr">${escapeHtml(label)}</div>
      ${list
        .map((it) => {
          const isUnread = !it.read_at;
          const source = getSourceDisplayName(it);
          const convTitle = getConversationLabel(it.conversation_id);
          const relTime = formatNotifTimestamp(it.created_at);
          return `
            <div
              class="notif-row ${isUnread ? "is-unread" : ""}"
              tabindex="0"
              role="button"
              data-notif-row-id="${escapeHtml(it.id)}"
            >
              ${renderNotifAvatarHtml(it)}
              <div class="notif-main">
                <div class="notif-meta-row">
                  ${isUnread ? `<span class="dot dot--accent" aria-hidden="true"></span>` : ""}
                  <span class="notif-source">${escapeHtml(source)}</span>
                  ${convTitle ? `<span class="notif-conv">${escapeHtml(convTitle)}</span>` : ""}
                  <span class="notif-time">${escapeHtml(relTime)}</span>
                </div>
                <div class="notif-title">${escapeHtml(it.title)}</div>
                ${it.body ? `<div class="notif-body">${escapeHtml(it.body)}</div>` : ""}
                ${
                  it.source_kind === "web" && it.origin
                    ? `<div class="notif-row-acts">
                         <button type="button" class="btn btn--ghost btn--s" data-notif-mute-origin="${escapeHtml(it.origin)}">${escapeHtml(t("notif.mute_site", { site: source }))}</button>
                       </div>`
                    : ""
                }
              </div>
              <button
                type="button"
                class="notif-close"
                data-notif-remove-id="${escapeHtml(it.id)}"
                aria-label="${escapeHtml(t("notif.remove_row"))}"
                title="${escapeHtml(t("notif.remove_row"))}"
              >${icon("x", "ico-xs")}</button>
            </div>
          `;
        })
        .join("")}
    `;
  };

  const listInnerHtml =
    visibleItems.length === 0 && !state.notifFeedLoading
      ? `
        <div class="notif-empty">
          <strong>${escapeHtml(t("notif.empty_title"))}</strong>
          <div>${escapeHtml(t("notif.empty_hint"))}</div>
        </div>
      `
      : `
        ${renderGroupHtml("today", t("notif.group_today"))}
        ${renderGroupHtml("yesterday", t("notif.group_yesterday"))}
        ${renderGroupHtml("earlier", t("notif.group_earlier"))}
        ${state.notifFeedLoading ? `<div class="notif-group-hdr">${escapeHtml(t("notif.loading_more"))}</div>` : ""}
      `;

  const undoHtml = state.notifUndoRemove
    ? `
      <div class="notif-undo-row" role="status">
        <span>${escapeHtml(t("notif.removed_undo_label"))}</span>
        <button id="notif-undo-remove-btn" type="button" class="btn btn--primary btn--s">${escapeHtml(t("notif.undo"))}</button>
      </div>
    `
    : "";

  const menuHtml = state.notifFeedMenuOpen
    ? `
      <div class="notif-menu-pop" id="notif-feed-menu-pop" role="menu">
        <button type="button" class="menu-item" role="menuitem" data-notif-menu-act="mark-all-read">${icon("check", "ico-sm")}<span>${escapeHtml(t("notif.mark_all_read"))}</span></button>
        ${
          dndActive
            ? `<button type="button" class="menu-item" role="menuitem" data-notif-menu-act="dnd-off">${icon("bell", "ico-sm")}<span>${escapeHtml(t("notif.dnd_turn_off"))}</span></button>`
            : `
              <button type="button" class="menu-item" role="menuitem" data-notif-menu-act="dnd-1h">${icon("bell-off", "ico-sm")}<span>${escapeHtml(t("notif.dnd_for_1h"))}</span></button>
              <button type="button" class="menu-item" role="menuitem" data-notif-menu-act="dnd-morning">${icon("bell-off", "ico-sm")}<span>${escapeHtml(t("notif.dnd_until_morning"))}</span></button>
              <button type="button" class="menu-item" role="menuitem" data-notif-menu-act="dnd-forever">${icon("bell-off", "ico-sm")}<span>${escapeHtml(t("notif.dnd_until_off"))}</span></button>
            `
        }
        <button type="button" class="menu-item" role="menuitem" data-notif-menu-act="open-settings">${icon("settings", "ico-sm")}<span>${escapeHtml(t("notif.open_settings"))}</span></button>
        <button type="button" class="menu-item danger" role="menuitem" data-notif-menu-act="clear-all">${icon("trash", "ico-sm")}<span>${escapeHtml(t("notif.clear_all"))}</span></button>
      </div>
    `
    : "";

  host.innerHTML = `
    <div id="notif-feed-popover" class="notif-feed" role="dialog" aria-label="${escapeHtml(t("notif.feed_title"))}">
      <div class="notif-feed-head">
        <strong>${escapeHtml(t("notif.feed_title"))}</strong>
        ${dndActive ? `<span class="badge soft">${escapeHtml(t("notif.dnd_active_badge"))}</span>` : ""}
        <button
          id="notif-feed-overflow-btn"
          class="ibtn ibtn--s"
          type="button"
          aria-label="${escapeHtml(t("notif.menu_title"))}"
          aria-expanded="${state.notifFeedMenuOpen ? "true" : "false"}"
          title="${escapeHtml(t("notif.menu_title"))}"
        >${icon("more", "ico-sm")}</button>
      </div>
      <div class="notif-feed-filters">
        <button type="button" class="chip ${state.notifFeedFilter === "all" ? "is-on" : ""}" data-notif-filter="all">${escapeHtml(t("notif.filter_all"))}</button>
        <button type="button" class="chip ${state.notifFeedFilter === "unread" ? "is-on" : ""}" data-notif-filter="unread">${escapeHtml(t("notif.filter_unread"))}</button>
      </div>
      ${undoHtml}
      ${menuHtml}
      <div id="notif-feed-scroll-list" class="notif-feed-list">
        ${listInnerHtml}
      </div>
    </div>
  `;

  bindFaviconFallbacks(host);

  const popEl = host.querySelector("#notif-feed-popover");
  popEl?.addEventListener("click", (e) => {
    e.stopPropagation();
  });

  host.querySelector("#notif-feed-overflow-btn")?.addEventListener("click", (e) => {
    e.stopPropagation();
    state.notifFeedMenuOpen = !state.notifFeedMenuOpen;
    renderNotifFeed();
  });

  host.querySelectorAll<HTMLButtonElement>("[data-notif-filter]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const f = btn.getAttribute("data-notif-filter") === "unread" ? "unread" : "all";
      void loadInitialNotifFeed(f);
    });
  });

  host.querySelector("#notif-undo-remove-btn")?.addEventListener("click", (e) => {
    e.stopPropagation();
    void undoLastFeedRemove();
  });

  host.querySelectorAll<HTMLButtonElement>("[data-notif-menu-act]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const act = btn.getAttribute("data-notif-menu-act");
      if (act === "mark-all-read") {
        void (async () => {
          const unread = await apiMarkNotificationsRead({ all: true });
          state.notifUnreadCount = unread;
          const nowIso = new Date().toISOString();
          state.notifFeedItems =
            state.notifFeedFilter === "unread"
              ? []
              : state.notifFeedItems.map((it) => ({ ...it, read_at: it.read_at || nowIso }));
          state.notifFeedMenuOpen = false;
          syncNotifBellBadgeDom();
          renderNotifFeed();
        })();
      } else if (act === "clear-all") {
        void (async () => {
          const unread = await apiClearAllNotifications();
          state.notifUnreadCount = unread;
          state.notifFeedItems = [];
          state.notifFeedCursor = null;
          state.notifFeedHasMore = false;
          state.notifBanners = [];
          state.notifFeedMenuOpen = false;
          syncNotifBellBadgeDom();
          renderNotifBanners();
          renderNotifFeed();
        })();
      } else if (act === "dnd-1h") {
        void setDndPreset("1h");
      } else if (act === "dnd-morning") {
        void setDndPreset("morning");
      } else if (act === "dnd-forever") {
        void setDndPreset("forever");
      } else if (act === "dnd-off") {
        void setDndPreset("off");
      } else if (act === "open-settings") {
        closeNotifFeed();
        void registeredCallbacks?.onOpenSettings("notifications");
      }
    });
  });

  const scrollEl = host.querySelector("#notif-feed-scroll-list") as HTMLElement | null;
  scrollEl?.addEventListener("scroll", () => {
    if (
      state.notifFeedHasMore &&
      !state.notifFeedLoading &&
      scrollEl.scrollTop + scrollEl.clientHeight >= scrollEl.scrollHeight - 60
    ) {
      void loadMoreNotifFeed();
    }
  });

  host.querySelectorAll<HTMLElement>("[data-notif-row-id]").forEach((rowEl) => {
    const nid = rowEl.getAttribute("data-notif-row-id") || "";
    rowEl.addEventListener("click", (e) => {
      const target = e.target as HTMLElement | null;
      if (target?.closest("[data-notif-remove-id]") || target?.closest("[data-notif-mute-origin]")) {
        return;
      }
      e.stopPropagation();
      void activateNotificationById(nid);
    });
    rowEl.addEventListener("contextmenu", (e) => {
      e.preventDefault();
      e.stopPropagation();
      void removeFeedRowWithUndo(nid);
    });
    rowEl.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && e.target === rowEl) {
        e.preventDefault();
        void activateNotificationById(nid);
      } else if (e.key === "Delete" || e.key === "Backspace") {
        e.preventDefault();
        void removeFeedRowWithUndo(nid);
      }
    });
  });

  host.querySelectorAll<HTMLButtonElement>("[data-notif-remove-id]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const nid = btn.getAttribute("data-notif-remove-id") || "";
      if (nid) void removeFeedRowWithUndo(nid);
    });
  });

  host.querySelectorAll<HTMLButtonElement>("[data-notif-mute-origin]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const origin = btn.getAttribute("data-notif-mute-origin") || "";
      if (!origin) return;
      void (async () => {
        await apiSetSiteNotificationPermission(origin, "block");
        registeredCallbacks?.onToast(
          t("notif.muted_site_toast", { site: extractDomain(origin) }),
          "info"
        );
      })();
    });
  });
}

export function handleNotificationAddedEvent(payload: NotificationAddedEvent): void {
  if (!payload || !payload.item) return;
  state.notifUnreadCount = Math.max(0, Number(payload.unread_count ?? 0));
  if (!isNotificationsV1Enabled()) return;

  const item = payload.item;
  const activeConvId = state.activeDetail?.conversation.id ?? null;
  const isViewingSender =
    activeConvId !== null &&
    item.conversation_id === activeConvId &&
    (!item.tab_id || state.activeTabId === item.tab_id);
  if (
    item.source_kind === "web" &&
    item.conversation_id &&
    !isViewingSender &&
    !state.notifBadgeConvIds.includes(item.conversation_id)
  ) {
    state.notifBadgeConvIds = [...state.notifBadgeConvIds, item.conversation_id];
    registeredCallbacks?.onRenderRail();
  }

  if (state.notifFeedOpen) {
    upsertFeedItemLocal(item);
    renderNotifFeed();
  }

  if (payload.show_banner) {
    const now = Date.now();
    const existingIdx = state.notifBanners.findIndex((b) => b.item.id === item.id);
    const entry = {
      item,
      remainingMs: BANNER_LIFETIME_MS,
      paused: false,
      lastTickMs: now,
      closedNotice: false,
    };
    if (existingIdx >= 0) {
      state.notifBanners[existingIdx] = entry;
    } else {
      state.notifBanners = [...state.notifBanners, entry];
    }
    renderNotifBanners();
  }

  syncNotifBellBadgeDom();
}

export async function handleNotificationActivatedEvent(
  res: NotificationActivateResult
): Promise<void> {
  if (!res) return;
  state.notifUnreadCount = Math.max(0, Number(res.unread_count ?? 0));
  if (res.item) {
    markItemReadLocal(res.item.id);
    state.notifBanners = state.notifBanners.filter((b) => b.item.id !== res.item!.id);
  }
  syncNotifBellBadgeDom();
  renderNotifBanners();
  if (state.notifFeedOpen) {
    state.notifFeedOpen = false;
    state.notifFeedMenuOpen = false;
    renderNotifFeed();
  }
  await applyNotificationNavigation(res);
}

export async function refreshNotificationSettingsAndPerms(): Promise<void> {
  if (!isNotificationsV1Enabled()) return;
  const [settings, perms] = await Promise.all([
    apiGetNotificationSettings(),
    apiListSiteNotificationPermissions(),
  ]);
  if (settings) state.notifSettings = settings;
  state.notifSitePermissions = perms;
  syncNotifBellBadgeDom();
}

export function normalizeNotifSiteOriginFromUrl(rawUrl: string | null | undefined): string | null {
  const s = String(rawUrl || "").trim();
  if (!s) return null;
  try {
    const u = new URL(s);
    const scheme = u.protocol.toLowerCase();
    const host = u.hostname.toLowerCase();
    if (!host) return null;
    if (scheme === "https:") {
      return u.origin;
    }
    if (scheme === "http:" && (host === "localhost" || host === "127.0.0.1" || host === "::1" || host === "[::1]")) {
      return u.origin;
    }
    return null;
  } catch {
    return null;
  }
}

export async function syncTabNotificationPermission(tabId: string, rawUrl: string): Promise<SitePermissionState | null> {
  if (!isNotificationsV1Enabled()) return null;
  const normOrigin = normalizeNotifSiteOriginFromUrl(rawUrl);
  if (!normOrigin) {
    delete state.tabNotifPermByTab[tabId];
    return null;
  }
  const perm = await apiGetSiteNotificationPermission(normOrigin);
  state.tabNotifPermByTab[tabId] = { origin: normOrigin, state: perm };
  if (perm === "allow" && state.notifQuietBlockedByTab[tabId] === normOrigin) {
    delete state.notifQuietBlockedByTab[tabId];
  }
  return perm;
}

export function handleNotificationDismissedEvent(id: string, unreadCount: number): void {
  state.notifUnreadCount = Math.max(0, Number(unreadCount ?? 0));
  if (!isNotificationsV1Enabled()) return;
  markItemReadLocal(id);
  state.notifBanners = state.notifBanners.filter((b) => b.item.id !== id);
  syncNotifBellBadgeDom();
  renderNotifBanners();
  if (state.notifFeedOpen) {
    renderNotifFeed();
  }
}

export function handleNotificationPermissionRequested(
  req: PendingNotificationPermRequest,
  onUiChange?: () => void
): void {
  if (!isNotificationsV1Enabled() || !req?.request_id || !req?.tab_id) return;
  state.notifPermQueue = [
    req,
    ...state.notifPermQueue.filter((p) => p.request_id !== req.request_id && !(p.tab_id === req.tab_id && p.origin === req.origin)),
  ];
  onUiChange?.();
}

export function handleNotificationPermissionCleared(
  tabId: string,
  onUiChange?: () => void
): void {
  const prevLen = state.notifPermQueue.length;
  state.notifPermQueue = state.notifPermQueue.filter((p) => p.tab_id !== tabId);
  if (state.notifQuietBlockedByTab[tabId]) {
    delete state.notifQuietBlockedByTab[tabId];
  }
  if (state.notifPermQueue.length !== prevLen) {
    onUiChange?.();
  }
}

export function renderNotifPermBar(callbacks?: {
  onAfterResolve?: (tabId: string, origin: string, decision: "allow" | "block" | "not_now") => void;
  onSyncChrome?: () => void;
}): void {
  const bar = document.getElementById("region-notif-perm-bar");
  if (!bar) return;

  const pwBarShowing = isPasswordsV2Enabled() && state.pendingPasswords.length > 0;
  const activeTab =
    state.activeDetail?.tabs.find((tb) => tb.id === state.activeTabId && tb.is_open && tb.kind === "site") ??
    null;
  const pending = activeTab
    ? state.notifPermQueue.find((p) => p.tab_id === activeTab.id)
    : undefined;

  if (
    isAppLocked() ||
    !isNotificationsV1Enabled() ||
    pwBarShowing ||
    state.showKnowledgeView ||
    state.showBrainView ||
    state.compareMode ||
    !pending
  ) {
    bar.classList.add("hidden");
    bar.innerHTML = "";
    callbacks?.onSyncChrome?.();
    return;
  }

  bar.classList.remove("hidden");
  bar.innerHTML = `
    <div class="notif-perm-lead">
      ${icon("bell", "ico-sm")}
      <span class="notif-perm-title">${escapeHtml(t("notif.perm_prompt", { host: pending.host || pending.origin }))}</span>
    </div>
    <div class="notif-perm-acts">
      <button id="notif-perm-allow-btn" class="btn btn--primary btn--s" type="button">${escapeHtml(t("notif.perm_allow"))}</button>
      <button id="notif-perm-block-btn" class="btn btn--secondary btn--s" type="button">${escapeHtml(t("notif.perm_block"))}</button>
      <button id="notif-perm-not-now-btn" class="btn btn--ghost btn--s" type="button">${escapeHtml(t("notif.perm_not_now"))}</button>
    </div>
  `;

  const resolveWith = (decision: "allow" | "block" | "not_now") => {
    state.notifPermQueue = state.notifPermQueue.filter((p) => p.request_id !== pending.request_id);
    if (decision === "allow" || decision === "block") {
      delete state.notifQuietBlockedByTab[pending.tab_id];
      state.tabNotifPermByTab[pending.tab_id] = { origin: pending.origin, state: decision };
    } else {
      state.notifQuietBlockedByTab[pending.tab_id] = pending.origin;
    }
    void (async () => {
      await apiResolveNotificationPermissionRequest(pending.request_id, decision);
      await refreshNotificationSettingsAndPerms();
      renderNotifPermBar(callbacks);
      callbacks?.onAfterResolve?.(pending.tab_id, pending.origin, decision);
    })();
    renderNotifPermBar(callbacks);
  };

  bar.querySelector("#notif-perm-allow-btn")?.addEventListener("click", () => resolveWith("allow"));
  bar.querySelector("#notif-perm-block-btn")?.addEventListener("click", () => resolveWith("block"));
  bar.querySelector("#notif-perm-not-now-btn")?.addEventListener("click", () => resolveWith("not_now"));
  callbacks?.onSyncChrome?.();
}

export async function applySiteNotificationPermissionChange(
  origin: string,
  perm: SitePermissionState
): Promise<SitePermissionState> {
  if (perm === "ask") {
    await apiRemoveSiteNotificationPermission(origin);
  } else {
    await apiSetSiteNotificationPermission(origin, perm);
  }
  await refreshNotificationSettingsAndPerms();
  for (const [tid, entry] of Object.entries(state.tabNotifPermByTab)) {
    if (entry.origin === origin) {
      state.tabNotifPermByTab[tid] = { origin, state: perm };
    }
  }
  for (const [tid, qOrig] of Object.entries(state.notifQuietBlockedByTab)) {
    if (qOrig === origin && (perm === "allow" || perm === "block")) {
      delete state.notifQuietBlockedByTab[tid];
    }
  }
  return perm;
}

export async function bootstrapNotificationsState(): Promise<void> {
  if (!isNotificationsV1Enabled()) return;
  const [unread, settings, perms] = await Promise.all([
    apiGetNotificationUnreadCount(),
    apiGetNotificationSettings(),
    apiListSiteNotificationPermissions(),
  ]);
  state.notifUnreadCount = unread;
  if (settings) state.notifSettings = settings;
  state.notifSitePermissions = perms;
  syncNotifBellBadgeDom();
  renderNotifBanners();
  renderNotifFeed();
}
