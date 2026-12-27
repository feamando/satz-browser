import { drawWordmark, fontsReady } from "./design-system/brand";
import { icon } from "./design-system/icons";
import { bindFaviconFallbacks, renderSiteFaviconHtml } from "./favicon";
import {
  formatNotifBadgeCount,
  renderNotifBanners,
  renderNotifFeed,
  syncNotifBellBadgeDom,
  toggleNotifFeed,
} from "./notifications";
import { t } from "./i18n";
import {
  escapeHtml,
  extractDomain,
  formatRelativeTime,
  getResolvedTheme,
  isAppLocked,
  isConvStreaming,
  isGuestSession,
  isNoProfileUnlockedShell,
  isNotifDndCurrentlyActive,
  isNotificationsV1Enabled,
  MOD_LABEL,
  IS_MAC,
  isHistoryV1Enabled,
  normalizePreviewUrlKey,
  setRailAccordionPref,
  state,
  type RailAccordionKey,
} from "./state";
import { renderProfileAvatar } from "./profile_avatar";
import { renderStatusLine } from "./status";
import { scheduleWebviewLayoutSync } from "./tabs";
import type { BookmarkItem, Conversation } from "./types";

export interface RailActions {
  onOpenHome?: () => void;
  onSelectConversation: (id: string) => void;
  onSelectMailAccount?: (convId: string, accountId: string | null) => void;
  onNewConversation: () => void;
  onTogglePin: (id: string) => void;
  onPinBookmark?: (bookmark: BookmarkItem) => void;
  onBookmarkConversation?: (id: string) => void;
  onRenameConversation: (id: string, newTitle: string) => void;
  onRenameBookmark?: (id: string, newTitle: string) => void;
  onToggleArchive: (id: string, archived: boolean) => void;
  onDeleteConversation: (id: string) => void;
  onOpenBookmark: (url: string) => void;
  onOpenBookmarkInNewTab?: (url: string, title: string) => void;
  onBookmarkCurrent: () => void;
  onRemoveBookmark: (id: string) => void;
  onReorderBookmarks?: (bookmarkIds: string[]) => void;
  onOpenKnowledgeView: () => void;
  onOpenBrainView?: () => void;
  /** v0.41: rail menu item "History". */
  onOpenHistoryView?: () => void;
  /** v0.43: opens Settings > Profiles at the photo control. */
  onOpenProfilePhotoSettings?: () => void;
  onOpenCommandBar?: () => void;
  onOpenProfileUnlock?: () => void;
  onLockProfile?: () => void;
  onReplayOnboardingTour?: () => void;
  onOpenFeedbackModal?: () => void;
  onInstallAppUpdate?: () => void;
  onChangeAppearance?: () => void;
}

const SYSTEM_ORIGIN_SET = new Set([
  "mail",
  "news",
  "drives",
  "notes",
  "settings",
  "news_settings",
  "news_perspectives",
]);

function normalizeRailUrlKey(raw: string | null | undefined): string {
  const clean = (raw || "").trim();
  if (!/^https?:\/\//i.test(clean)) return "";
  return normalizePreviewUrlKey(clean).replace(/\/+$/, "").toLowerCase();
}

function getConversationPrimaryUrl(c: Conversation): string | null {
  if (state.activeDetail?.conversation.id === c.id) {
    const activeTab = state.activeDetail.tabs.find(
      (tb) => tb.id === state.activeTabId && tb.is_open && /^https?:\/\//i.test(tb.url)
    );
    const openSite = state.activeDetail.tabs.find(
      (tb) => tb.is_open && tb.kind === "site" && /^https?:\/\//i.test(tb.url)
    );
    const anySite = state.activeDetail.tabs.find(
      (tb) => tb.kind === "site" && /^https?:\/\//i.test(tb.url)
    );
    const firstSrc = state.activeDetail.sources.find((s) => /^https?:\/\//i.test(s.url));
    const live = activeTab?.url ?? openSite?.url ?? anySite?.url ?? firstSrc?.url;
    if (live) return live;
  }
  return c.primary_url ?? null;
}

function findBookmarkForUrl(rawUrl: string | null | undefined): BookmarkItem | undefined {
  const key = normalizeRailUrlKey(rawUrl);
  if (!key) return undefined;
  return state.bookmarks.find((b) => normalizeRailUrlKey(b.url) === key);
}

/** Find a user conversation whose active/primary URL matches a saved bookmark URL. */
export function findConversationForBookmarkUrl(rawUrl: string): Conversation | undefined {
  const key = normalizeRailUrlKey(rawUrl);
  if (!key) return undefined;
  const matches = state.conversations.filter(
    (c) => !SYSTEM_ORIGIN_SET.has(c.origin) && normalizeRailUrlKey(getConversationPrimaryUrl(c)) === key
  );
  if (matches.length === 0) return undefined;
  return (
    matches.find((c) => c.status === "active" && c.pinned) ??
    matches.find((c) => c.status === "active") ??
    matches[0]
  );
}

function paintWordmark(): void {
  const cv = document.getElementById("rail-wordmark-canvas") as HTMLCanvasElement | null;
  if (!cv) return;
  const theme = getResolvedTheme();
  const draw = () => {
    const live = document.getElementById("rail-wordmark-canvas") as HTMLCanvasElement | null;
    if (live) {
      drawWordmark(live, { height: 22, theme: getResolvedTheme(), variant: "backdrop" });
    }
  };
  if (typeof document !== "undefined" && document.fonts?.check("700 16px Besley")) {
    draw();
  } else {
    void fontsReady().then(draw);
  }
  void theme;
}

export function renderRail(actions: RailActions): void {
  const container = document.getElementById("region-rail");
  if (!container) return;
  if (isAppLocked()) {
    container.innerHTML = "";
    return;
  }

  const q = state.railFilter.trim().toLowerCase();
  const guestActive = isGuestSession();
  // v0.42 SATZ-54: with no profile unlocked (Welcome, startup-lock onboarding, guest) nothing saved is drawn.
  const noProfileShell = guestActive || isNoProfileUnlockedShell();
  const visibleConvs = state.conversations.filter((c) => {
    if (noProfileShell && !c.ephemeral) {
      return false;
    }
    // Settings & sub-workspaces are opened from dedicated buttons rather than duplicating in the rail.
    if (
      c.origin === "settings" ||
      c.origin === "news_settings" ||
      c.origin === "news_perspectives"
    ) {
      return false;
    }
    if (!q) return true;
    return (
      c.title.toLowerCase().includes(q) ||
      (c.summary ?? "").toLowerCase().includes(q)
    );
  });

  const pinned = visibleConvs.filter((c) => c.pinned && c.status === "active");
  const systemPinned = pinned.filter(
    (c) =>
      c.origin === "mail" ||
      c.origin === "news" ||
      c.origin === "drives" ||
      c.origin === "notes"
  );
  const userPinned = pinned.filter(
    (c) =>
      c.origin !== "mail" &&
      c.origin !== "news" &&
      c.origin !== "drives" &&
      c.origin !== "notes"
  );
  const recent = visibleConvs.filter((c) => !c.pinned && c.status === "active");
  const archived = visibleConvs.filter((c) => c.status === "archived");

  const activeId = state.activeDetail?.conversation.id ?? null;
  const activeOrigin = state.conversations.find((x) => x.id === activeId)?.origin;

  const acc = state.railAccordion;
  const profile = state.knowledge.profile;
  const hasProfiles = (profile?.profiles.length ?? 0) > 0;
  const isUnlocked = Boolean(profile?.unlocked && profile?.active_profile);
  const profileName = isUnlocked
    ? profile?.active_profile?.name || t("rail.profile_title", { name: "" }).trim()
    : guestActive
      ? t("rail.guest_badge")
      : !hasProfiles
        ? t("onboard.demo_rail_label")
        : t("rail.locked");
  const avatarInitial = isUnlocked
    ? (profileName.trim()[0] || "S").toUpperCase()
    : guestActive
      ? "G"
      : !hasProfiles
        ? "D"
        : "L";
  // v0.43: the rail button goes through the shared renderer (photo when the active profile has one, else the initial).
  const activeProfileItem = isUnlocked
    ? profile?.profiles.find((p) => p.id === profile?.active_profile?.id) ?? profile?.active_profile ?? null
    : null;
  const railAvatarHtml = activeProfileItem
    ? renderProfileAvatar(activeProfileItem, "s", { fallbackName: avatarInitial, extraClass: "prof-avatar" })
    : renderProfileAvatar(null, "s", { fallbackName: avatarInitial, extraClass: "prof-avatar" });
  const canEditPhoto = isUnlocked && !guestActive;

  const totalMailUnread =
    state.mailAccounts.length > 0
      ? state.mailAccounts.reduce((a, acct) => a + (acct.inbox_unread ?? 0), 0) ||
        state.mailCounts.inbox_unread ||
        state.sidecar.mail?.inbox_unread ||
        0
      : state.mailCounts.inbox_unread || state.sidecar.mail?.inbox_unread || 0;
  const newsStoriesCount =
    state.newsStories.length || state.sidecar.news?.clusters || 0;
  const drivesTotalCount =
    state.drivesStatus?.total_files ?? state.sidecar.drives?.total_files ?? 0;
  const notesTotalCount =
    state.notesTotalCount || (state.sidecar.notes?.total_notes ?? 0);
  const isNotesLiveRec =
    Boolean(
      state.audioRecording &&
        (state.audioRecording.mode === "meeting" || state.audioRecording.mode === "thought") &&
        (state.audioRecording.state === "recording" || state.audioRecording.state === "paused")
    ) || Boolean(state.sidecar.notes?.recording);

  const renderV2WorkNavRow = (c: Conversation): string => {
    const isMail = c.origin === "mail";
    const isNews = c.origin === "news";
    const isDrives = c.origin === "drives";
    const isNotes = c.origin === "notes";
    const isMailActive =
      isMail &&
      !state.showKnowledgeView &&
      !state.showBrainView &&
      c.id === activeId &&
      state.mailActiveAccountId === null;
    const rowActive = isMail
      ? isMailActive
      : !state.showKnowledgeView &&
        !state.showBrainView &&
        (c.id === activeId ||
          (isNews &&
            (activeOrigin === "news_settings" || activeOrigin === "news_perspectives")));
    const rowTitle = isMail
      ? state.mailAccounts.length > 1
        ? t("rail.all_mail")
        : t("common.mail")
      : isNews
        ? t("common.news")
        : isDrives
          ? t("common.drives")
          : isNotes
            ? t("common.notes")
            : c.title;
    const rowIcon = isMail
      ? icon("mail", "ico-sm")
      : isNews
        ? icon("news", "ico-sm")
        : isDrives
          ? icon("drive", "ico-sm")
          : icon("doc", "ico-sm");
    const ctNum = isMail
      ? totalMailUnread
      : isNews
        ? newsStoriesCount
        : isDrives
          ? drivesTotalCount
          : isNotes
            ? notesTotalCount
            : 0;
    const badgeHtml =
      isNotes && isNotesLiveRec
        ? `<i class="dot rec" title="${escapeHtml(t("rail.notes_recording"))}"></i>`
        : ctNum > 0
          ? `<span class="ct">${ctNum}</span>`
          : "";
    const mailSubrowsHtml =
      isMail && state.mailAccounts.length > 0
        ? state.mailAccounts
            .map((acct) => {
              const acctActive =
                !state.showKnowledgeView &&
                !state.showBrainView &&
                c.id === activeId &&
                state.mailActiveAccountId === acct.id;
              const acctUnread = acct.inbox_unread ?? 0;
              const acctName = acct.email || acct.label;
              const acctCount = acctUnread > 0 ? acctUnread : acct.message_count ?? 0;
              return `
                <div
                  class="nav-item sub ${acctActive ? "active on" : ""}"
                  role="button"
                  tabindex="0"
                  data-mail-rail-conv="${escapeHtml(c.id)}"
                  data-mail-rail-acct="${escapeHtml(acct.id)}"
                  title="${escapeHtml(t("rail.messages_count_title", { name: acctName, count: acct.message_count ?? 0 }))}"
                >
                  <span class="lbl">${escapeHtml(acctName)}</span>
                  ${acctCount > 0 ? `<span class="ct">${acctCount}</span>` : ""}
                </div>
              `;
            })
            .join("")
        : "";
    return `
      <div
        class="nav-item ${rowActive ? "active on" : ""}"
        role="button"
        tabindex="0"
        data-conv-id="${escapeHtml(c.id)}"
        ${isMail ? 'data-mail-rail-all="1" data-onboard-anchor="mail"' : isNews ? 'data-onboard-anchor="news"' : isNotes ? 'data-onboard-anchor="notes"' : ""}
        title="${escapeHtml(rowTitle)}"
      >
        <span class="dot-ic">${rowIcon}</span>
        <span class="lbl">${escapeHtml(rowTitle)}</span>
        ${badgeHtml}
      </div>
      ${mailSubrowsHtml}
    `;
  };

  const renderBookmarksRowsHtml = () =>
    state.bookmarks.length === 0
      ? `<div class="muted">${escapeHtml(t("rail.no_bookmarks"))}</div>`
      : state.bookmarks
          .map((b) => {
            const idxEntry = state.knowledge.bookmarks_indexed?.find(
              (bi) => bi.id === b.id || bi.url === b.url
            );
            const synced = idxEntry && idxEntry.status === "indexed";
            const rawLabel = b.title || extractDomain(b.url);
            const bmLabel = escapeHtml(rawLabel);
            const bmMeta = escapeHtml(synced ? t("rail.synced") : t("rail.index"));
            const linkedConv = findConversationForBookmarkUrl(b.url);
            const isEffectivelyPinned = Boolean(
              linkedConv && linkedConv.pinned && linkedConv.status === "active"
            );
            const pinLabel = isEffectivelyPinned
              ? t("common.unpin_tab")
              : t("common.pin_tab");
            const menuOpen = state.openMenuBookmarkId === b.id;
            const isRenaming = state.renamingBookmarkId === b.id;
            const bIdEsc = escapeHtml(b.id);
            const rowCls = `conv-row ${menuOpen ? "is-hover" : ""}`.trim();
            const titleHtml = isRenaming
              ? `<input id="rail-rename-bm-input-${bIdEsc}" class="input row-rename-input" type="text" value="${bmLabel}" />`
              : `<span class="lbl row-title">${bmLabel}</span>`;
            const archiveBtnHtml = linkedConv
              ? `
                <button
                  class="menu-item"
                  type="button"
                  role="menuitem"
                  data-bookmark-action-archive="${bIdEsc}"
                  data-conv-id="${escapeHtml(linkedConv.id)}"
                  data-archived="${linkedConv.status === "archived" ? "1" : "0"}"
                  title="${escapeHtml(linkedConv.status === "archived" ? t("rail.restore_title") : t("rail.archive_title", { mod: MOD_LABEL.toUpperCase() }))}"
                >
                  ${icon(linkedConv.status === "archived" ? "reload" : "archive", "ico-sm")}
                  <span>${escapeHtml(linkedConv.status === "archived" ? t("common.restore") : t("common.archive"))}</span>
                </button>
              `
              : "";
            return `
              <div class="row-wrap">
                <div
                  class="${rowCls}"
                  ${!isRenaming ? 'tabindex="0"' : ""}
                  data-bookmark-id="${bIdEsc}"
                  data-bookmark-url="${escapeHtml(b.url)}"
                  title="${escapeHtml(t("rail.bookmark_url_title", { url: b.url }))}"
                >
                  ${renderSiteFaviconHtml(b.url, b.favicon_url, "globe")}
                  ${titleHtml}
                  <span class="row-slot">
                    <span class="row-meta">${bmMeta}</span>
                    <span class="row-acts">
                      <button class="ibtn ibtn--s" type="button" data-action-pin-bookmark="${bIdEsc}" aria-label="${escapeHtml(pinLabel)}" title="${escapeHtml(pinLabel)}">${icon("pin", "ico-sm")}</button>
                      <button class="ibtn ibtn--s" type="button" data-menu-bookmark-id="${bIdEsc}" aria-label="${escapeHtml(t("rail.actions"))}" aria-expanded="${menuOpen ? "true" : "false"}" title="${escapeHtml(t("rail.actions"))}">${icon("more", "ico-sm")}</button>
                    </span>
                  </span>
                </div>
                ${
                  menuOpen
                    ? `
                      <div class="menu row-menu-pop" role="menu">
                        <button class="menu-item" type="button" role="menuitem" data-action-pin-bookmark="${bIdEsc}">${icon("pin", "ico-sm")}<span>${escapeHtml(pinLabel)}</span></button>
                        <button class="menu-item" type="button" role="menuitem" data-bookmark-action-open="${bIdEsc}">${icon("globe", "ico-sm")}<span>${escapeHtml(t("rail.open_in_new_tab"))}</span></button>
                        ${archiveBtnHtml}
                        <button class="menu-item" type="button" role="menuitem" data-bookmark-action-rename="${bIdEsc}">${icon("compose", "ico-sm")}<span>${escapeHtml(t("common.rename"))}</span></button>
                        <button class="menu-item danger" type="button" role="menuitem" data-remove-bookmark="${bIdEsc}">${icon("trash", "ico-sm")}<span>${escapeHtml(t("rail.remove_bookmark"))}</span></button>
                      </div>
                    `
                    : ""
                }
              </div>
            `;
          })
          .join("");

  container.innerHTML = `
    <div class="side-top">
        <div class="brand">
          <button id="rail-brand-home-btn" class="brand-btn" type="button" title="${escapeHtml(t("rail.home_title", { mod: MOD_LABEL }))}">
            <canvas id="rail-wordmark-canvas" aria-label="satz"></canvas>
          </button>
        </div>
        <div class="side-actions">
          <button
            id="rail-new-conv-btn"
            class="btn btn--secondary btn--s"
            type="button"
            title="${escapeHtml(t("rail.new_title", { mod: MOD_LABEL }))}"
          >
            ${icon("compose", "ico-sm")}
            <span>${escapeHtml(t("rail.new"))}</span>
          </button>
        </div>
      </div>

      <div class="rail-scroll">
        <div class="group-label">${escapeHtml(t("rail.work_group"))}</div>
        ${systemPinned.map((c) => renderV2WorkNavRow(c)).join("")}

        <section class="sec-block disc ${acc.pinned ? "is-open" : ""}" data-acc="pinned">
          <div class="sec-head-row">
            <button class="disc-trigger" type="button" data-acc-toggle="pinned" aria-expanded="${acc.pinned ? "true" : "false"}">
              <span class="sec-label">${escapeHtml(t("rail.pinned"))}</span>
              <span class="sec-count">${userPinned.length}</span>
              <span class="chev" aria-hidden="true">${icon("chev", "ico-sm")}</span>
            </button>
          </div>
          <div class="disc-body">
            <div class="disc-inner">
              <div class="disc-list">
                ${
                  userPinned.length === 0
                    ? `<div class="muted">${escapeHtml(t("common.none"))}</div>`
                    : userPinned.map((c) => renderConversationRow(c, c.id === activeId)).join("")
                }
              </div>
            </div>
          </div>
        </section>

        ${
          noProfileShell
            ? ""
            : `<section class="sec-block disc ${acc.sources ? "is-open" : ""}" data-acc="sources">
          <div class="sec-head-row">
            <button class="disc-trigger" type="button" data-acc-toggle="sources" data-onboard-anchor="saved" aria-expanded="${acc.sources ? "true" : "false"}" title="${escapeHtml(t("rail.bookmarks_title"))}">
              <span class="sec-label">${escapeHtml(t("rail.saved"))}</span>
              <span class="sec-count">${state.bookmarks.length}</span>
              <span class="chev" aria-hidden="true">${icon("chev", "ico-sm")}</span>
            </button>
          </div>
          <div class="disc-body">
            <div class="disc-inner">
              <div class="disc-list">
                ${renderBookmarksRowsHtml()}
                <button
                  id="rail-bookmark-current-btn"
                  class="btn btn--secondary btn--s rail-bm-action"
                  type="button"
                  title="${escapeHtml(t("rail.bookmark_current_title", { mod: MOD_LABEL }))}"
                >
                  ${icon("plus", "ico-sm")}
                  <span>${escapeHtml(t("rail.bookmark_current"))}</span>
                </button>
                ${
                  state.bookmarkTooltipNotice
                    ? `<div class="muted">${escapeHtml(state.bookmarkTooltipNotice)}</div>`
                    : ""
                }
              </div>
            </div>
          </div>
        </section>`
        }

        <section class="sec-block disc ${acc.conversations ? "is-open" : ""}" data-acc="conversations">
          <div class="sec-head-row">
            <button class="disc-trigger" type="button" data-acc-toggle="conversations" data-onboard-anchor="conversations" aria-expanded="${acc.conversations ? "true" : "false"}" title="${escapeHtml(t("rail.your_conversations_title"))}">
              <span class="sec-label">${escapeHtml(t("rail.conversations"))}</span>
              <span class="sec-count">${recent.length}</span>
              <span class="chev" aria-hidden="true">${icon("chev", "ico-sm")}</span>
            </button>
          </div>
          <div class="disc-body">
            <div class="disc-inner">
              <div class="disc-list">
                ${
                  recent.length === 0
                    ? `<div class="muted" id="rail-empty-recent">${escapeHtml(t("common.none"))}</div>`
                    : recent.map((c) => renderConversationRow(c, c.id === activeId)).join("")
                }
              </div>
            </div>
          </div>
        </section>

        <section class="sec-block disc ${acc.archived ? "is-open" : ""}" data-acc="archived">
          <div class="sec-head-row">
            <button class="disc-trigger" id="rail-toggle-archived" type="button" data-acc-toggle="archived" aria-expanded="${acc.archived ? "true" : "false"}">
              <span class="sec-label">${escapeHtml(t("rail.archived"))}</span>
              <span class="sec-count">${archived.length}</span>
              <span class="chev" aria-hidden="true">${icon("chev", "ico-sm")}</span>
            </button>
          </div>
          <div class="disc-body">
            <div class="disc-inner">
              <div class="disc-list">
                ${
                  archived.length === 0
                    ? `<div class="muted">${escapeHtml(t("common.none"))}</div>`
                    : archived.map((c) => renderConversationRow(c, c.id === activeId)).join("")
                }
              </div>
            </div>
          </div>
        </section>
      </div>

      ${
        state.profileMenuOpen
          ? `
            <div class="menu prof-menu" id="rail-profile-menu" role="menu">
              <div class="row">
                <span class="row-title">${escapeHtml(profileName)}</span>
                ${
                  state.profileUnlocking
                    ? `<span class="badge soft"><span class="satz-spinner" aria-hidden="true"></span><span>${escapeHtml(t("profile.unlocking_short"))}</span></span>`
                    : `<span class="badge ${isUnlocked ?"good" : "warn"}">${escapeHtml(isUnlocked ? t("rail.unlocked") : t("rail.locked"))}</span>`
                }
              </div>
              <div class="sep"></div>
              ${
                state.appUpdateStatus.downloadedVersion
                  ? `
                    <button class="menu-item" type="button" data-prof-action="install-update" ${state.appUpdateStatus.installing ? "disabled" : ""}>
                      ${icon("spark", "ico-sm")}
                      <span>${escapeHtml(t("rail.update_ready_menu", { version: state.appUpdateStatus.downloadedVersion }))}</span>
                      <span class="badge soft end">${escapeHtml(t("rail.update_ready_badge"))}</span>
                    </button>
                  `
                  : ""
              }
              ${
                !isUnlocked && !hasProfiles
                  ? `
                    <button class="menu-item" type="button" data-prof-action="replay-tour">
                      ${icon("spark", "ico-sm")}
                      <span>${escapeHtml(t("onboard.demo_tour_btn"))}</span>
                    </button>
                  `
                  : ""
              }
              ${
                isHistoryV1Enabled() && actions.onOpenHistoryView
                  ? `
                    <button class="menu-item" type="button" data-prof-action="history">
                      ${icon("clock", "ico-sm")}
                      <span>${escapeHtml(t("history.title"))}</span>
                      <span class="end">${escapeHtml(IS_MAC ? "cmd+Y" : "ctrl+H")}</span>
                    </button>
                  `
                  : ""
              }
              ${
                canEditPhoto && actions.onOpenProfilePhotoSettings
                  ? `
                    <button class="menu-item" type="button" data-prof-action="change-photo">
                      ${icon("image", "ico-sm")}
                      <span>${escapeHtml(activeProfileItem?.has_avatar ? t("profile.avatar.change_photo") : t("profile.avatar.add_photo"))}</span>
                    </button>
                  `
                  : ""
              }
              <button class="menu-item" type="button" data-prof-action="toggle-lock" ${state.profileUnlocking ? "disabled" : ""}>
                ${icon("lock", "ico-sm")}
                <span>${escapeHtml(state.profileUnlocking ? t("profile.unlocking_short") : isUnlocked ? t("rail.lock_profile") : !hasProfiles ? t("settings.setup_profile_btn") : t("rail.unlock_profile"))}</span>
              </button>
            </div>
          `
          : ""
      }

      <div class="side-foot">
        ${
          isNotificationsV1Enabled()
            ? `<div id="region-notif-banners" class="notif-stack hidden" aria-live="polite"></div>
               <div id="region-notif-feed-host" class="notif-feed-host hidden"></div>`
            : ""
        }
        <div class="foot-actions">
          <button
            id="rail-open-brain-btn"
            class="ibtn ibtn--s ${state.showBrainView ?"active on" : ""}"
            type="button"
            title="${escapeHtml(t("rail.brain_title", { mod: MOD_LABEL }))}"
          >
            ${icon("brain")}
          </button>
          ${
            isNotificationsV1Enabled()
              ? (() => {
                  const notifUnread = Math.max(0, state.notifUnreadCount || 0);
                  const notifBadge = formatNotifBadgeCount(notifUnread);
                  const dndOn = isNotifDndCurrentlyActive();
                  return `
                    <button
                      id="rail-notifications-btn"
                      class="ibtn ibtn--s notif-bell ${state.notifFeedOpen ?"active on" : ""}"
                      type="button"
                      aria-label="${escapeHtml(t("notif.bell_aria", { count: notifUnread }))}"
                      aria-expanded="${state.notifFeedOpen ? "true" : "false"}"
                      title="${escapeHtml(t("notif.bell_title"))}"
                    >
                      ${icon(dndOn ? "bell-off" : "bell")}
                      ${notifBadge ? `<span class="notif-badge-count">${escapeHtml(notifBadge)}</span>` : ""}
                    </button>
                  `;
                })()
              : ""
          }
          <button
            id="rail-open-knowledge-btn"
            data-onboard-anchor="settings"
            class="ibtn ibtn--s ${state.showKnowledgeView || state.activeDetail?.conversation.origin ==="settings" ? "active on" : ""}"
            type="button"
            title="${escapeHtml(
              state.appUpdateStatus.downloadedVersion
                ? `${t("rail.settings_title")} - ${t("settings.app_update_ready", { version: state.appUpdateStatus.downloadedVersion })}`
                : state.appUpdateStatus.availableVersion
                  ? `${t("rail.settings_title")} - ${t("settings.app_update_available", { version: state.appUpdateStatus.availableVersion })}`
                  : t("rail.settings_title")
            )}"
          >
            ${icon("settings")}
            ${
              state.appUpdateStatus.downloadedVersion
                ? `<i class="dot accent" aria-hidden="true"></i>`
                : state.appUpdateStatus.availableVersion
                  ? `<i class="dot warn" aria-hidden="true"></i>`
                  : ""
            }
          </button>
          <button
            id="rail-telemetry-btn"
            class="ibtn ibtn--s ${state.telemetryOpen ?"active on" : ""}"
            type="button"
            title="${escapeHtml(t("rail.telemetry_title"))}"
            aria-expanded="${state.telemetryOpen ? "true" : "false"}"
          >
            ${icon("pulse")}
            <i id="rail-telemetry-dot" class="dot"></i>
          </button>
          <button
            id="rail-feedback-btn"
            class="ibtn ibtn--s ${state.feedbackModalOpen ?"active on" : ""}"
            type="button"
            title="${escapeHtml(t("rail.feedback_title"))}"
            aria-label="${escapeHtml(t("rail.feedback_title"))}"
            aria-expanded="${state.feedbackModalOpen ? "true" : "false"}"
          >
            ${icon("feedback")}
          </button>
        </div>
        ${
          guestActive
            ? `<button id="rail-guest-signin-btn" class="btn btn--s btn--secondary" type="button">${escapeHtml(t("rail.guest_signin"))}</button>`
            : ""
        }
        <button
          id="rail-profile-btn"
          class="prof ${state.profileUnlocking ? "unlocking" : ""}"
          type="button"
          aria-label="${escapeHtml(state.profileUnlocking ? (state.profileUnlockLabel || t("profile.unlocking_progress")) : t("rail.profile_title", { name: profileName }))}"
          title="${escapeHtml(state.profileUnlocking ? (state.profileUnlockLabel || t("profile.unlocking_progress")) : t("rail.profile_title", { name: profileName }))}"
          aria-expanded="${state.profileMenuOpen ? "true" : "false"}"
        >
          ${state.profileUnlocking ? `<span class="satz-spinner" aria-hidden="true"></span>` : railAvatarHtml}
        </button>
      </div>
    `;
  paintWordmark();
  bindRailEvents(container, actions);
  renderStatusLine();
  renderNotifBanners();
  renderNotifFeed();
  syncNotifBellBadgeDom();
}

function renderConversationRow(c: Conversation, isActive: boolean): string {
  const isMail = c.origin === "mail";
  const isNews = c.origin === "news";
  const isDrives = c.origin === "drives";
  const isNotes = c.origin === "notes";
  const isSettings = c.origin === "settings";
  const isPinnedSystem = isMail || isNews || isDrives || isNotes || isSettings;
  const srcCount = c.source_count ?? 0;
  const relTime = formatRelativeTime(c.last_active_at || c.created_at);
  const menuOpen = !isPinnedSystem && state.openMenuConvId === c.id;
  const isRenaming = !isPinnedSystem && state.renamingConvId === c.id;

  const totalUnread =
    state.mailAccounts.length > 0
      ? state.mailAccounts.reduce((acc, a) => acc + (a.inbox_unread ?? 0), 0) ||
        state.mailCounts.inbox_unread ||
        state.sidecar.mail?.inbox_unread ||
        0
      : state.mailCounts.inbox_unread || state.sidecar.mail?.inbox_unread || 0;
  const newsCount =
    state.newsStories.length || state.sidecar.news?.clusters || 0;
  const drivesCount =
    state.drivesStatus?.total_files ?? state.sidecar.drives?.total_files ?? 0;
  const notesCount = state.notesTotalCount || (state.sidecar.notes?.total_notes ?? 0);
  const isNotesRecording =
    Boolean(
      state.audioRecording &&
        (state.audioRecording.mode === "meeting" || state.audioRecording.mode === "thought") &&
        (state.audioRecording.state === "recording" || state.audioRecording.state === "paused")
    ) || Boolean(state.sidecar.notes?.recording);
  const settingsUnlocked = Boolean(
    state.knowledge.profile?.unlocked && state.knowledge.profile?.active_profile
  );

  const displayTitle = isMail
    ? state.mailAccounts.length > 0
      ? t("rail.all_mail")
      : t("common.mail")
    : isNews
      ? t("common.news")
      : isDrives
        ? t("common.drives")
        : isNotes
          ? t("common.notes")
          : isSettings
            ? t("common.settings")
            : c.title;

  const countLabel = isMail
    ? String(totalUnread)
    : isNews
      ? String(newsCount)
      : isDrives
        ? String(drivesCount)
        : isNotes
          ? String(notesCount)
          : isSettings
            ? settingsUnlocked
              ? state.knowledge.profile?.active_profile?.name || t("rail.unlocked")
              : t("rail.locked")
            : srcCount > 0
              ? t("rail.src_count", { count: srcCount })
              : relTime;

  const hasWatchBadge =
    state.watchBadgeConvIds.includes(c.id) ||
    Boolean(state.sidecar.watch_badges?.includes(c.id));
  const hasNotifBadge =
    isNotificationsV1Enabled() && state.notifBadgeConvIds.includes(c.id);

  const isCommonMailActive =
    isMail &&
    isActive &&
    !state.showKnowledgeView &&
    !state.showBrainView &&
    state.mailActiveAccountId === null;
  const isNormalConvActive =
    !isMail && isActive && !state.showKnowledgeView && !state.showBrainView;

  const convRunning = isConvStreaming(c.id);
  const isAudible = state.audibleConvIds.includes(c.id);
  const leadIcon = isMail
    ? icon("mail", "ico-sm")
    : isNews
      ? icon("news", "ico-sm")
      : isDrives
        ? icon("drive", "ico-sm")
        : isNotes
          ? icon("doc", "ico-sm")
          : isSettings
            ? icon("settings", "ico-sm")
            : "";

  const mailAccountSubrowsHtml =
    isMail && state.mailAccounts.length > 0
      ? state.mailAccounts
          .map((acct) => {
            const acctActive =
              isActive &&
              !state.showKnowledgeView &&
              !state.showBrainView &&
              state.mailActiveAccountId === acct.id;
            const acctUnread = acct.inbox_unread ?? 0;
            const acctName = acct.email || acct.label;
            const acctCount = acctUnread > 0 ? acctUnread : acct.message_count ?? 0;
            return `
              <div
                class="conv-row sub ${acctActive ?"on" : ""}"
                tabindex="0"
                data-mail-rail-conv="${escapeHtml(c.id)}"
                data-mail-rail-acct="${escapeHtml(acct.id)}"
                title="${escapeHtml(t("rail.messages_count_title", { name: acctName, count: acct.message_count ?? 0 }))}"
              >
                <span class="lbl row-title">${escapeHtml(acctName)}</span>
                <span class="row-slot"><span class="row-meta">${acctCount}</span></span>
              </div>
            `;
          })
          .join("")
      : "";

  const isRowSelected = isCommonMailActive || isNormalConvActive;
  const rowCls = `conv-row ${isRowSelected ? "on" : ""} ${menuOpen ? "is-hover" : ""}`.trim();
  const isEffectivelyPinned = c.pinned && c.status === "active";
  const pinLabel = isEffectivelyPinned ? t("common.unpin_tab") : t("common.pin_tab");
  const matchedBookmark = !isPinnedSystem
    ? findBookmarkForUrl(getConversationPrimaryUrl(c))
    : undefined;
  const bookmarkMenuLabel = matchedBookmark
    ? t("rail.remove_bookmark")
    : t("common.bookmark");
  const titleHtml = isRenaming
    ? `<input id="rail-rename-input-${escapeHtml(c.id)}" class="input row-rename-input" type="text" value="${escapeHtml(c.title)}" />`
    : `<span class="lbl row-title">${escapeHtml(displayTitle)}</span>`;
  const rightSlotHtml = isPinnedSystem
    ? `<span class="row-slot"><span class="row-meta">${escapeHtml(countLabel)}</span></span>`
    : `
      <span class="row-slot">
        <span class="row-meta">${escapeHtml(countLabel)}</span>
        <span class="row-acts">
          <button class="ibtn ibtn--s" type="button" data-action-pin="${escapeHtml(c.id)}" aria-label="${escapeHtml(pinLabel)}" title="${escapeHtml(pinLabel)}">${icon("pin", "ico-sm")}</button>
          <button class="ibtn ibtn--s" type="button" data-menu-conv-id="${escapeHtml(c.id)}" aria-label="${escapeHtml(t("rail.actions"))}" aria-expanded="${menuOpen ? "true" : "false"}" title="${escapeHtml(t("rail.actions"))}">${icon("more", "ico-sm")}</button>
        </span>
      </span>
    `;

  return `
    <div class="row-wrap">
      <div
        class="${rowCls}"
        ${!isRenaming ? 'tabindex="0"' : ""}
        data-conv-id="${escapeHtml(c.id)}"
        ${isMail ? 'data-mail-rail-all="1" data-onboard-anchor="mail"' : isNews ? 'data-onboard-anchor="news"' : ""}
        title="${escapeHtml(displayTitle)}"
      >
        ${leadIcon}
        ${isNotes && isNotesRecording ? `<i class="dot rec" title="${escapeHtml(t("rail.notes_recording"))}"></i>` : ""}
        ${convRunning ? `<i class="dot live" title="${escapeHtml(t("rail.generating"))}"></i>` : ""}
        ${hasWatchBadge ? `<i class="dot warn" title="${escapeHtml(t("rail.watched_changed"))}"></i>` : ""}
        ${hasNotifBadge ? `<i class="dot dot--accent notif-conv-dot" title="${escapeHtml(t("notif.conv_dot_title"))}"></i>` : ""}
        ${isSettings && !settingsUnlocked ? `<i class="dot warn" title="${escapeHtml(t("rail.locked"))}"></i>` : ""}
        ${titleHtml}
        ${isAudible ? `<span class="conv-audio-ico" title="${escapeHtml(t("rail.playing_audio"))}">${icon("sound", "ico-sm")}</span>` : ""}
        ${rightSlotHtml}
      </div>
      ${
        menuOpen
          ? `
            <div class="menu row-menu-pop" role="menu">
              <button class="menu-item" type="button" role="menuitem" data-action-pin="${escapeHtml(c.id)}">${icon("pin", "ico-sm")}<span>${escapeHtml(pinLabel)}</span></button>
              <button class="menu-item" type="button" role="menuitem" data-action-bookmark="${escapeHtml(c.id)}"${matchedBookmark ? ` data-bookmark-remove-id="${escapeHtml(matchedBookmark.id)}"` : ""}>${icon("star", "ico-sm")}<span>${escapeHtml(bookmarkMenuLabel)}</span></button>
              <button class="menu-item" type="button" role="menuitem" data-action-archive="${escapeHtml(c.id)}" data-archived="${c.status === "archived" ? "1" : "0"}" title="${escapeHtml(c.status === "archived" ? t("rail.restore_title") : t("rail.archive_title", { mod: MOD_LABEL.toUpperCase() }))}">${icon(c.status === "archived" ? "reload" : "archive", "ico-sm")}<span>${escapeHtml(c.status === "archived" ? t("common.restore") : t("common.archive"))}</span>${c.status === "archived" ? "" : `<span class="end">${escapeHtml(MOD_LABEL.toUpperCase())}+W</span>`}</button>
              <button class="menu-item" type="button" role="menuitem" data-action-rename="${escapeHtml(c.id)}">${icon("compose", "ico-sm")}<span>${escapeHtml(t("common.rename"))}</span></button>
              <button class="menu-item danger" type="button" role="menuitem" data-action-delete="${escapeHtml(c.id)}">${icon("trash", "ico-sm")}<span>${escapeHtml(t("common.delete"))}</span></button>
            </div>
          `
          : ""
      }
      ${mailAccountSubrowsHtml}
    </div>
  `;
}

function bindRailEvents(container: HTMLElement, actions: RailActions): void {
  bindFaviconFallbacks(container);
  const filterInput = container.querySelector(
    "#rail-filter-input"
  ) as HTMLInputElement | null;
  filterInput?.addEventListener("input", () => {
    const pos = filterInput.selectionStart ?? filterInput.value.length;
    state.railFilter = filterInput.value;
    renderRail(actions);
    const next = document.getElementById(
      "rail-filter-input"
    ) as HTMLInputElement | null;
    if (next) {
      next.focus();
      next.setSelectionRange(pos, pos);
    }
  });

  container.querySelectorAll("[data-acc-toggle]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const key = (btn as HTMLElement).getAttribute("data-acc-toggle") as RailAccordionKey | null;
      if (!key) return;
      state.railAccordion[key] = !state.railAccordion[key];
      if (key === "archived") {
        state.showArchived = state.railAccordion.archived;
      }
      setRailAccordionPref(state.railAccordion);
      renderRail(actions);
    });
  });

  container
    .querySelector("#rail-brand-home-btn")
    ?.addEventListener("click", () => {
      (actions.onOpenHome ?? actions.onNewConversation)();
    });

  container
    .querySelector("#rail-open-command-bar-btn")
    ?.addEventListener("click", () => {
      actions.onOpenCommandBar?.();
    });

  container
    .querySelector("#rail-new-conv-btn")
    ?.addEventListener("click", () => {
      actions.onNewConversation();
    });

  container
    .querySelector("#rail-bookmark-current-btn")
    ?.addEventListener("click", () => {
      actions.onBookmarkCurrent();
    });

  container
    .querySelector("#rail-open-brain-btn")
    ?.addEventListener("click", () => {
      if (actions.onOpenBrainView) {
        actions.onOpenBrainView();
      } else {
        actions.onOpenKnowledgeView();
      }
    });

  container
    .querySelector("#rail-notifications-btn")
    ?.addEventListener("click", (e) => {
      e.stopPropagation();
      state.profileMenuOpen = false;
      state.telemetryOpen = false;
      void toggleNotifFeed();
    });

  container
    .querySelector("#rail-open-knowledge-btn")
    ?.addEventListener("click", () => {
      actions.onOpenKnowledgeView();
    });

  container
    .querySelector("#rail-telemetry-btn")
    ?.addEventListener("click", (e) => {
      e.stopPropagation();
      state.profileMenuOpen = false;
      state.notifFeedOpen = false;
      state.notifFeedMenuOpen = false;
      state.telemetryOpen = !state.telemetryOpen;
      renderRail(actions);
      scheduleWebviewLayoutSync();
    });

  container
    .querySelector("#rail-feedback-btn")
    ?.addEventListener("click", (e) => {
      e.stopPropagation();
      state.profileMenuOpen = false;
      state.telemetryOpen = false;
      state.notifFeedOpen = false;
      state.notifFeedMenuOpen = false;
      actions.onOpenFeedbackModal?.();
      scheduleWebviewLayoutSync();
    });

  container
    .querySelector("#rail-guest-signin-btn")
    ?.addEventListener("click", (e) => {
      e.stopPropagation();
      state.profileMenuOpen = false;
      actions.onOpenProfileUnlock?.();
    });

  container
    .querySelector("#rail-profile-btn")
    ?.addEventListener("click", (e) => {
      e.stopPropagation();
      const hadTelemetry = state.telemetryOpen;
      state.telemetryOpen = false;
      state.notifFeedOpen = false;
      state.notifFeedMenuOpen = false;
      state.profileMenuOpen = !state.profileMenuOpen;
      renderRail(actions);
      if (hadTelemetry) scheduleWebviewLayoutSync();
    });

  container.querySelectorAll("[data-prof-action]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const action = (btn as HTMLElement).getAttribute("data-prof-action");
      state.profileMenuOpen = false;
      if (action === "settings") {
        actions.onOpenKnowledgeView();
      } else if (action === "install-update") {
        actions.onInstallAppUpdate?.();
      } else if (action === "history") {
        actions.onOpenHistoryView?.();
      } else if (action === "change-photo") {
        actions.onOpenProfilePhotoSettings?.();
      } else if (action === "replay-tour") {
        actions.onReplayOnboardingTour?.();
      } else if (action === "toggle-lock") {
        const isUnlocked = Boolean(
          state.knowledge.profile?.unlocked && state.knowledge.profile?.active_profile
        );
        if (isUnlocked) {
          actions.onLockProfile?.();
        } else {
          actions.onOpenProfileUnlock?.();
        }
      }
    });
  });

  container.querySelectorAll("[data-conv-id]").forEach((row) => {
    row.addEventListener("click", (e) => {
      const target = e.target as HTMLElement;
      if (
        target.closest(".row-acts") ||
        target.closest("[data-menu-conv-id]") ||
        target.closest("[data-action-pin]") ||
        target.tagName.toLowerCase() === "input"
      ) {
        return;
      }
      const el = row as HTMLElement;
      const id = el.getAttribute("data-conv-id");
      const isMailAll = el.getAttribute("data-mail-rail-all") === "1";
      if (id) {
        state.openMenuConvId = null;
        if (isMailAll && actions.onSelectMailAccount) {
          actions.onSelectMailAccount(id, null);
        } else {
          actions.onSelectConversation(id);
        }
      }
    });

    row.addEventListener("keydown", (e) => {
      const ke = e as KeyboardEvent;
      if ((ke.key === "Enter" || ke.key === " ") && ke.target === row) {
        ke.preventDefault();
        (row as HTMLElement).click();
      }
    });

    row.addEventListener("contextmenu", (e) => {
      e.preventDefault();
      const id = (row as HTMLElement).getAttribute("data-conv-id");
      if (id) {
        state.openMenuBookmarkId = null;
        state.renamingBookmarkId = null;
        state.openMenuConvId = state.openMenuConvId === id ? null : id;
        renderRail(actions);
        if (state.openMenuConvId) {
          const pop = document.querySelector("#region-rail .row-menu-pop") as HTMLElement | null;
          pop?.scrollIntoView?.({ block: "nearest" });
        }
      }
    });
  });

  container.querySelectorAll("[data-mail-rail-acct]").forEach((row) => {
    row.addEventListener("click", () => {
      const el = row as HTMLElement;
      const convId = el.getAttribute("data-mail-rail-conv") ?? "";
      const acctId = el.getAttribute("data-mail-rail-acct") ?? "";
      if (convId && acctId) {
        state.openMenuConvId = null;
        state.openMenuBookmarkId = null;
        if (actions.onSelectMailAccount) {
          actions.onSelectMailAccount(convId, acctId);
        } else {
          state.mailActiveAccountId = acctId;
          actions.onSelectConversation(convId);
        }
      }
    });

    row.addEventListener("keydown", (e) => {
      const ke = e as KeyboardEvent;
      if ((ke.key === "Enter" || ke.key === " ") && ke.target === row) {
        ke.preventDefault();
        (row as HTMLElement).click();
      }
    });
  });

  container.querySelectorAll(".row-acts button, .row-menu-pop, .row-menu-pop button").forEach((el) => {
    el.addEventListener("pointerdown", (e) => {
      e.stopPropagation();
    });
  });

  const scrollOpenMenuIntoView = () => {
    const pop = document.querySelector("#region-rail .row-menu-pop") as HTMLElement | null;
    if (pop && typeof pop.scrollIntoView === "function") {
      pop.scrollIntoView({ block: "nearest" });
    }
  };

  const bindInlineRenameInput = (
    inputId: string,
    clearFn: () => void,
    onCommit: (val: string) => void
  ) => {
    const renameInput = document.getElementById(inputId) as HTMLInputElement | null;
    if (!renameInput) return;
    let settled = false;
    const commit = () => {
      if (settled) return;
      settled = true;
      const val = renameInput.value.trim();
      clearFn();
      if (val) {
        onCommit(val);
      } else {
        renderRail(actions);
      }
    };
    renameInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter") commit();
      if (e.key === "Escape") {
        settled = true;
        clearFn();
        renderRail(actions);
      }
    });
    renameInput.addEventListener("blur", commit);
  };

  container.querySelectorAll("[data-menu-conv-id]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const id = (btn as HTMLElement).getAttribute("data-menu-conv-id");
      if (!id) return;
      state.openMenuBookmarkId = null;
      state.renamingBookmarkId = null;
      state.openMenuConvId = state.openMenuConvId === id ? null : id;
      renderRail(actions);
      if (state.openMenuConvId) {
        scrollOpenMenuIntoView();
      }
    });
  });

  container.querySelectorAll("[data-menu-bookmark-id]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const bid = (btn as HTMLElement).getAttribute("data-menu-bookmark-id");
      if (!bid) return;
      state.openMenuConvId = null;
      state.renamingConvId = null;
      state.renamingBookmarkId = null;
      state.openMenuBookmarkId = state.openMenuBookmarkId === bid ? null : bid;
      renderRail(actions);
      if (state.openMenuBookmarkId) {
        scrollOpenMenuIntoView();
      }
    });
  });

  container.querySelectorAll("[data-action-pin]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const id = (btn as HTMLElement).getAttribute("data-action-pin");
      state.openMenuConvId = null;
      state.openMenuBookmarkId = null;
      if (id) actions.onTogglePin(id);
    });
  });

  container.querySelectorAll("[data-action-pin-bookmark]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const bid = (btn as HTMLElement).getAttribute("data-action-pin-bookmark");
      state.openMenuConvId = null;
      state.openMenuBookmarkId = null;
      const bm = bid ? state.bookmarks.find((x) => x.id === bid) : undefined;
      if (bm && actions.onPinBookmark) {
        actions.onPinBookmark(bm);
      } else {
        renderRail(actions);
      }
    });
  });

  container.querySelectorAll("[data-action-bookmark]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const el = btn as HTMLElement;
      const id = el.getAttribute("data-action-bookmark");
      const removeId = el.getAttribute("data-bookmark-remove-id");
      state.openMenuConvId = null;
      state.openMenuBookmarkId = null;
      if (removeId) {
        actions.onRemoveBookmark(removeId);
      } else if (id && actions.onBookmarkConversation) {
        actions.onBookmarkConversation(id);
      } else {
        renderRail(actions);
      }
    });
  });

  container.querySelectorAll("[data-bookmark-action-open]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const bid = (btn as HTMLElement).getAttribute("data-bookmark-action-open");
      state.openMenuConvId = null;
      state.openMenuBookmarkId = null;
      const bm = bid ? state.bookmarks.find((x) => x.id === bid) : undefined;
      if (bm) {
        const title = bm.title || extractDomain(bm.url);
        if (actions.onOpenBookmarkInNewTab) {
          actions.onOpenBookmarkInNewTab(bm.url, title);
        } else {
          actions.onOpenBookmark(bm.url);
        }
      } else {
        renderRail(actions);
      }
    });
  });

  container.querySelectorAll("[data-bookmark-action-archive]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const el = btn as HTMLElement;
      const convId = el.getAttribute("data-conv-id");
      const isArchived = el.getAttribute("data-archived") === "1";
      state.openMenuConvId = null;
      state.openMenuBookmarkId = null;
      if (convId) {
        actions.onToggleArchive(convId, !isArchived);
      } else {
        renderRail(actions);
      }
    });
  });

  container.querySelectorAll("[data-action-rename]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const id = (btn as HTMLElement).getAttribute("data-action-rename");
      state.openMenuConvId = null;
      state.openMenuBookmarkId = null;
      state.renamingBookmarkId = null;
      state.renamingConvId = id;
      renderRail(actions);
      if (id) {
        const input = document.getElementById(
          `rail-rename-input-${id}`
        ) as HTMLInputElement | null;
        input?.focus();
        input?.select();
      }
    });
  });

  container.querySelectorAll("[data-bookmark-action-rename]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const bid = (btn as HTMLElement).getAttribute("data-bookmark-action-rename");
      state.openMenuConvId = null;
      state.openMenuBookmarkId = null;
      state.renamingConvId = null;
      state.renamingBookmarkId = bid;
      renderRail(actions);
      if (bid) {
        const input = document.getElementById(
          `rail-rename-bm-input-${bid}`
        ) as HTMLInputElement | null;
        input?.focus();
        input?.select();
      }
    });
  });

  if (state.renamingConvId) {
    const rid = state.renamingConvId;
    bindInlineRenameInput(
      `rail-rename-input-${rid}`,
      () => {
        state.renamingConvId = null;
      },
      (val) => actions.onRenameConversation(rid, val)
    );
  }

  if (state.renamingBookmarkId) {
    const rbid = state.renamingBookmarkId;
    bindInlineRenameInput(
      `rail-rename-bm-input-${rbid}`,
      () => {
        state.renamingBookmarkId = null;
      },
      (val) => {
        if (actions.onRenameBookmark) {
          actions.onRenameBookmark(rbid, val);
        } else {
          renderRail(actions);
        }
      }
    );
  }

  container.querySelectorAll("[data-action-archive]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const el = btn as HTMLElement;
      const id = el.getAttribute("data-action-archive");
      const isArchived = el.getAttribute("data-archived") === "1";
      state.openMenuConvId = null;
      state.openMenuBookmarkId = null;
      if (id) actions.onToggleArchive(id, !isArchived);
    });
  });

  container.querySelectorAll("[data-action-delete]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const id = (btn as HTMLElement).getAttribute("data-action-delete");
      state.openMenuConvId = null;
      state.openMenuBookmarkId = null;
      if (id) actions.onDeleteConversation(id);
    });
  });

  let suppressBookmarkClickUntil = 0;

  container.querySelectorAll("[data-bookmark-url]").forEach((row) => {
    const el = row as HTMLElement;
    el.addEventListener("click", (e) => {
      if (Date.now() < suppressBookmarkClickUntil) {
        e.preventDefault();
        e.stopPropagation();
        return;
      }
      const target = e.target as HTMLElement;
      if (
        target.closest(".row-acts") ||
        target.closest(".row-menu-pop") ||
        target.closest("[data-menu-bookmark-id]") ||
        target.closest("[data-action-pin-bookmark]") ||
        target.closest("[data-remove-bookmark]") ||
        target.tagName.toLowerCase() === "input"
      ) {
        return;
      }
      const url = el.getAttribute("data-bookmark-url");
      if (url) {
        state.openMenuConvId = null;
        state.openMenuBookmarkId = null;
        actions.onOpenBookmark(url);
      }
    });
    el.addEventListener("keydown", (e) => {
      const ke = e as KeyboardEvent;
      if ((ke.key === "Enter" || ke.key === " ") && ke.target === el) {
        ke.preventDefault();
        el.click();
      }
    });
    el.addEventListener("contextmenu", (e) => {
      e.preventDefault();
      const bid = el.getAttribute("data-bookmark-id");
      if (bid) {
        state.openMenuConvId = null;
        state.renamingConvId = null;
        state.renamingBookmarkId = null;
        state.openMenuBookmarkId = state.openMenuBookmarkId === bid ? null : bid;
        renderRail(actions);
        if (state.openMenuBookmarkId) {
          scrollOpenMenuIntoView();
        }
      }
    });
    el.addEventListener("mousedown", (e) => {
      if ((e as MouseEvent).button === 1) e.preventDefault();
    });
    el.addEventListener("auxclick", (e) => {
      const me = e as MouseEvent;
      if (me.button !== 1) return;
      const target = e.target as HTMLElement;
      if (
        target.closest(".row-acts") ||
        target.closest(".row-menu-pop") ||
        target.closest("[data-remove-bookmark]")
      ) {
        return;
      }
      me.preventDefault();
      me.stopPropagation();
      const url = el.getAttribute("data-bookmark-url");
      const title =
        el.querySelector(".row-title")?.textContent?.trim() ?? "";
      if (url) {
        state.openMenuConvId = null;
        state.openMenuBookmarkId = null;
        if (actions.onOpenBookmarkInNewTab) {
          actions.onOpenBookmarkInNewTab(url, title);
        } else {
          actions.onOpenBookmark(url);
        }
      }
    });

    el.addEventListener("pointerdown", (e) => {
      const pe = e as PointerEvent;
      if (pe.button !== 0 || !pe.isPrimary) return;
      if (
        (pe.target as HTMLElement)?.closest(
          ".row-acts, .row-menu-pop, [data-remove-bookmark], input"
        )
      ) {
        return;
      }
      const dragId = el.getAttribute("data-bookmark-id");
      if (!dragId || state.bookmarks.length < 2 || state.renamingBookmarkId === dragId) return;

      const startX = pe.clientX;
      const startY = pe.clientY;
      let dragging = false;
      let targetId: string | null = null;
      let placeAfter = false;

      const clearDropClasses = () => {
        container.querySelectorAll("[data-bookmark-id]").forEach((n) => {
          n.classList.remove(
            "bookmark-dragging",
            "bookmark-drop-before",
            "bookmark-drop-after"
          );
        });
      };

      const onMove = (mv: PointerEvent) => {
        if (!dragging) {
          const dist = Math.hypot(mv.clientX - startX, mv.clientY - startY);
          if (dist < 5) return;
          dragging = true;
          el.classList.add("bookmark-dragging");
        }
        mv.preventDefault();
        const rows = Array.from(
          container.querySelectorAll("[data-bookmark-id]")
        ) as HTMLElement[];
        let bestRow: HTMLElement | null = null;
        let bestAfter = false;
        for (const cand of rows) {
          const rect = cand.getBoundingClientRect();
          if (mv.clientY <= rect.top + rect.height / 2) {
            bestRow = cand;
            bestAfter = false;
            break;
          }
          bestRow = cand;
          bestAfter = true;
        }
        rows.forEach((n) =>
          n.classList.remove("bookmark-drop-before", "bookmark-drop-after")
        );
        if (bestRow) {
          const bid = bestRow.getAttribute("data-bookmark-id");
          targetId = bid;
          placeAfter = bestAfter;
          if (bid && bid !== dragId) {
            bestRow.classList.add(
              bestAfter ? "bookmark-drop-after" : "bookmark-drop-before"
            );
          }
        }
      };

      const finish = (commit: boolean) => {
        window.removeEventListener("pointermove", onMove, true);
        window.removeEventListener("pointerup", onUp, true);
        window.removeEventListener("pointercancel", onCancel, true);
        clearDropClasses();
        if (!dragging) return;
        suppressBookmarkClickUntil = Date.now() + 260;
        if (!commit || !targetId || targetId === dragId) return;

        const fromIdx = state.bookmarks.findIndex((b) => b.id === dragId);
        const toRawIdx = state.bookmarks.findIndex((b) => b.id === targetId);
        if (fromIdx < 0 || toRawIdx < 0) return;

        const nextList = [...state.bookmarks];
        const [moved] = nextList.splice(fromIdx, 1);
        const adjTargetIdx = nextList.findIndex((b) => b.id === targetId);
        if (adjTargetIdx < 0) return;
        const insertIdx = placeAfter ? adjTargetIdx + 1 : adjTargetIdx;
        nextList.splice(insertIdx, 0, moved);
        const changed = nextList.some((b, i) => b.id !== state.bookmarks[i]?.id);
        if (!changed) return;

        state.bookmarks = nextList.map((b, i) => ({ ...b, position: i }));
        const orderedIds = state.bookmarks.map((b) => b.id);
        actions.onReorderBookmarks?.(orderedIds);
      };

      const onUp = () => finish(true);
      const onCancel = () => finish(false);

      window.addEventListener("pointermove", onMove, true);
      window.addEventListener("pointerup", onUp, true);
      window.addEventListener("pointercancel", onCancel, true);
    });
  });

  container.querySelectorAll("[data-remove-bookmark]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const id = (btn as HTMLElement).getAttribute("data-remove-bookmark");
      state.openMenuConvId = null;
      state.openMenuBookmarkId = null;
      if (id) actions.onRemoveBookmark(id);
    });
  });
}
