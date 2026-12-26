import { startDitherLoaderAnimation } from "./design-system/brand";
import { icon, type IconName } from "./design-system/icons";
import { deviceUnlockLabel, deviceUnlockReady } from "./device_unlock";
import { formatLocaleDateLine, t, tCount } from "./i18n";
import { bindOnboardingHomeCards, renderOnboardingHomeCardsHtml } from "./onboarding_v2";
import {
  bindProfileUploadSectionEvents,
  renderProfileUploadSectionHtml,
} from "./profile_prompt";
import {
  escapeHtml,
  formatRelativeTime,
  getAvailableModelsForPicker,
  getModelPrivacySummary,
  getResolvedTheme,
  isAppLocked,
  isFeedV2Enabled,
  isGuestSession,
  isNoProfileUnlockedShell,
  isLockScreenEnabled,
  MOD_LABEL,
  isHistoryV1Enabled,
  rankCommandBarRoutes,
  state,
} from "./state";
import type { CommandBarRoute, DigestEntry, FeedAgendaItem, FeedDailyBrief, LocalModelId } from "./types";
import {
  applyInlineSuffix,
  bindSuggestFavicons,
  buildCommandSuggestions,
  defaultSuggestIndex,
  hideSuggestRoute,
  inlineSuffixFor,
  isHistorySuggestKind,
  isRemovableSuggestRoute,
  prefetchHistoryTopSnapshot,
  renderSuggestRowHtml,
  renderSuggestSectionHtml,
  scheduleHistorySuggest,
} from "./history_suggest";

export interface StartScreenActions {
  onSubmitStartInput: (raw: string) => void;
  onExecuteCommandRoute?: (route: CommandBarRoute, raw: string) => void;
  onSelectConversation: (id: string) => void;
  onOpenDigestUrl: (
    url: string,
    title: string,
    convId?: string,
    meta?: { kind?: string; domain?: string; id?: string }
  ) => void;
  onChangeModel: (model: LocalModelId) => void;
  onToggleWeb: () => void;
  onCloseCommandBar?: () => void;
  onGoHome?: () => void;
  onRefreshDigest?: () => void;
  onRefreshBrief?: () => void;
  onLoadMoreDigest?: () => void;
  onFeedFeedback?: (payload: {
    action: "open" | "dwell" | "hide" | "hide_source" | "done" | "undone";
    item_id?: string;
    kind?: string;
    domain?: string;
    url?: string;
    title?: string;
  }) => void;
  onToggleVoicePrompt?: (target: "command_start" | "command_overlay") => void;
  onUnlockProfile?: (profileId: string, pin: string) => void;
  onUnlockProfileKeychain?: (profileId: string) => void;
  onCreateProfile?: (name: string, pin: string) => void;
  onImportProfileFile?: (bundleB64: string, pin: string, localPin?: string) => void;
  onOpenOnboarding?: () => void;
  onStartTour?: () => void;
}

function digestKindMeta(kind?: string): { ico: IconName; label: string } {
  const k = (kind || "").toLowerCase();
  if (k.startsWith("agenda_")) {
    return { ico: "cal", label: t("feed.agenda_kind") };
  }
  switch (k) {
    case "watch_triggered":
    case "watch_changed":
      return { ico: "watch", label: t("start.digest_watch") };
    case "bookmark_changed":
      return { ico: "star", label: t("start.digest_changed") };
    case "mail_reply":
      return { ico: "reply", label: t("start.digest_reply") };
    case "mail_recent":
    case "mail_important":
    case "mail_ping":
      return { ico: "mail", label: k === "mail_ping" ? t("start.digest_ping") : t("common.mail") };
    case "mail_order":
    case "mail_delivery":
      return { ico: "box", label: t("start.digest_order") };
    case "mail_promo":
      return { ico: "spark", label: t("start.digest_promo") };
    case "news_story":
    case "news_cluster":
      return { ico: "news", label: t("common.news") };
    case "note_action":
    case "note_continue":
    case "note_related":
      return { ico: "doc", label: t("feed.note_kind") };
    case "continue_read":
      return { ico: "globe", label: t("feed.continue_kind") };
    case "brain_entity":
      return { ico: "brain", label: t("start.digest_brain") };
    case "digest_adjacent":
      return { ico: "globe", label: t("start.digest_related") };
    case "source_capture":
      return { ico: "doc", label: t("start.digest_captured") };
    default:
      return { ico: "globe", label: t("common.web") };
  }
}

function routeKindIcon(kind: CommandBarRoute["kind"]): string {
  switch (kind) {
    case "open_url":
      return icon("globe", "ico-sm");
    case "ask_model":
      return icon("spark", "ico-sm");
    case "search_mail":
      return icon("mail", "ico-sm");
    case "search_drives":
      return icon("drive", "ico-sm");
    case "search_brain":
      return icon("brain", "ico-sm");
    case "search_news":
      return icon("news", "ico-sm");
    default:
      return icon("cmd", "ico-sm");
  }
}

function convOriginIcon(origin?: string): string {
  switch (origin) {
    case "mail":
      return icon("mail", "ico-sm");
    case "news":
      return icon("news", "ico-sm");
    case "drives":
      return icon("drive", "ico-sm");
    default:
      return icon("chat", "ico-sm");
  }
}

function formatDigestTime(ts?: number): string {
  if (!ts || !Number.isFinite(ts) || ts <= 0) return "";
  return formatRelativeTime(String(Math.floor(ts)));
}

function formatHomeDateLine(): string {
  return formatLocaleDateLine();
}

function formatHomeGreeting(): string {
  const profileInfo = state.knowledge.profile;
  const activeName = profileInfo?.unlocked
    ? profileInfo.active_profile?.name?.trim()
    : "";
  const hour = new Date().getHours();
  if (activeName) {
    return hour < 12
      ? t("start.greeting_morning", { name: activeName })
      : hour < 18
        ? t("start.greeting_afternoon", { name: activeName })
        : t("start.greeting_evening", { name: activeName });
  }
  return t("start.greeting_default");
}

function formatPlainPrivacyNote(rawPrivacy: string): string {
  return rawPrivacy.replace(/^\[|\]$/g, "").trim();
}

function renderBannerClass(msg: string): string {
  return msg.toLowerCase().startsWith("error") ? "banner danger" : "banner warn";
}

function isFeedHiddenForSecurity(): boolean {
  return (
    isAppLocked() ||
    isGuestSession() ||
    state.knowledge.profile?.unlocked === false
  );
}

function feedEntryKey(item: { id?: string; url?: string }): string {
  return (item.id || item.url || "").trim();
}

function isDigestEntryVisible(item: DigestEntry): boolean {
  const k = feedEntryKey(item);
  if (k && (state.digestHiddenIds[k] || state.digestDoneIds[k])) return false;
  return true;
}

function agendaItemUrl(ag: FeedAgendaItem): string {
  const msgId =
    ag.refs && typeof ag.refs.message_id === "string"
      ? ag.refs.message_id.trim()
      : "";
  if (msgId) return `satzmail://message/${msgId}`;
  const tid = ag.source_thread_ids?.[0]?.trim() || "";
  if (tid) return `satzmail://thread/${tid}`;
  return "";
}

function formatAgendaTimeLabel(startSec: number): string {
  if (!startSec || !Number.isFinite(startSec) || startSec <= 0) return "";
  try {
    return new Date(startSec * 1000).toLocaleTimeString(undefined, {
      hour: "numeric",
      minute: "2-digit",
    });
  } catch {
    return "";
  }
}

function agendaRefText(ag: FeedAgendaItem): string {
  if (!ag.refs) return "";
  const parts: string[] = [];
  for (const key of ["confirmation", "code", "order_no", "flight", "seat"]) {
    const val = ag.refs[key];
    if (typeof val === "string" && val.trim()) {
      parts.push(val.trim());
    }
  }
  return parts.slice(0, 2).join(" · ");
}

function getVisibleV2FeedCounts(): { total: number; forYou: DigestEntry[]; needsYou: DigestEntry[]; comingUp: FeedAgendaItem[] } {
  const sec = state.digestSections;
  if (!sec) {
    return { total: state.digestItems.length, forYou: state.digestItems, needsYou: [], comingUp: [] };
  }
  const needsYou = (sec.needs_you ?? []).filter(isDigestEntryVisible);
  const comingUp = (sec.coming_up ?? []).filter((ag) => !state.digestDoneIds[ag.id]);
  const forYou = (sec.for_you ?? []).filter(isDigestEntryVisible);
  return {
    total: needsYou.length + comingUp.length + forYou.length,
    forYou,
    needsYou,
    comingUp,
  };
}

function renderFeedV2BriefHtml(brief: FeedDailyBrief | null): string {
  if (!brief) return "";
  const collapsed = Boolean(state.feedBriefCollapsed);
  const bullets = Array.isArray(brief.bullets) ? brief.bullets : [];
  return `
    <article class="feed-brief ${collapsed ? "is-collapsed" : ""}" id="start-feed-brief-card">
      <div class="feed-brief-head">
        <div class="feed-brief-title">${escapeHtml(brief.headline || t("feed.daily_brief_title"))}</div>
        <div class="feed-brief-acts">
          <button
            id="start-feed-brief-refresh-btn"
            class="btn btn--ghost btn--s"
            type="button"
            title="${escapeHtml(t("start.refresh_digest_title"))}"
          >
            ${icon("reload", "ico-sm")}
            <span>${escapeHtml(t("common.refresh"))}</span>
          </button>
          <button
            id="start-feed-brief-collapse-btn"
            class="btn btn--ghost btn--s"
            type="button"
            aria-expanded="${collapsed ? "false" : "true"}"
          >
            ${escapeHtml(collapsed ? t("feed.expand") : t("feed.collapse"))}
          </button>
        </div>
      </div>
      <div class="feed-brief-body">
        ${brief.summary ? `<p class="feed-sub">${escapeHtml(brief.summary)}</p>` : ""}
        ${
          bullets.length > 0
            ? `<ul class="feed-brief-list">
                ${bullets
                  .map(
                    (b) => `
                  <li class="feed-brief-item">
                    <button
                      type="button"
                      class="feed-brief-link"
                      data-digest-url="${escapeHtml(b.url)}"
                      data-digest-title="${escapeHtml(b.text)}"
                      data-digest-domain="${escapeHtml(b.domain || "")}"
                    >
                      ${escapeHtml(b.text)}
                    </button>
                  </li>
                `
                  )
                  .join("")}
              </ul>`
            : ""
        }
      </div>
    </article>
  `;
}

function renderFeedV2NeedsHtml(items: DigestEntry[]): string {
  if (items.length === 0) return "";
  return `
    <section class="feed-section">
      <div class="feed-sec-head">
        <h2 class="feed-sec-title">${escapeHtml(t("feed.needs_you_title"))}</h2>
        <span class="ct">${items.length}</span>
      </div>
      <div class="feed-needs">
        ${items
          .slice(0, 4)
          .map((item) => {
            const key = feedEntryKey(item);
            const kind = digestKindMeta(item.kind);
            const rel = formatDigestTime(item.ts);
            const sub = item.summary || [kind.label, item.domain, rel].filter(Boolean).join(" · ");
            return `
              <article
                class="feed-need-card"
                data-feed-item-id="${escapeHtml(key)}"
                data-digest-url="${escapeHtml(item.url)}"
                data-digest-title="${escapeHtml(item.title)}"
                data-digest-kind="${escapeHtml(item.kind || "")}"
                data-digest-domain="${escapeHtml(item.domain || "")}"
                data-digest-id="${escapeHtml(key)}"
                ${item.conversation_id ? `data-digest-conv-id="${escapeHtml(item.conversation_id)}"` : ""}
              >
                <div class="feed-item-kind" title="${escapeHtml(kind.label)}">
                  ${icon(kind.ico)}
                </div>
                <div class="feed-need-copy">
                  <div class="feed-need-title">${escapeHtml(item.title)}</div>
                  ${sub ? `<div class="feed-need-sub">${escapeHtml(sub)}</div>` : ""}
                </div>
                <button
                  type="button"
                  class="btn btn--secondary btn--s"
                  data-feed-done="${escapeHtml(key)}"
                  data-feed-kind="${escapeHtml(item.kind || "")}"
                  data-feed-domain="${escapeHtml(item.domain || "")}"
                  data-feed-url="${escapeHtml(item.url)}"
                  data-feed-title="${escapeHtml(item.title)}"
                >
                  ${icon("check", "ico-sm")}
                  <span>${escapeHtml(t("feed.done"))}</span>
                </button>
              </article>
            `;
          })
          .join("")}
      </div>
    </section>
  `;
}

function renderFeedV2ComingUpHtml(items: FeedAgendaItem[]): string {
  if (items.length === 0) return "";
  const groups = new Map<string, FeedAgendaItem[]>();
  for (const ag of items.slice(0, 5)) {
    const dayKey = (ag.day_label || "").trim() || formatHomeDateLine();
    const list = groups.get(dayKey) ?? [];
    list.push(ag);
    groups.set(dayKey, list);
  }
  return `
    <section class="feed-section">
      <div class="feed-sec-head">
        <h2 class="feed-sec-title">${escapeHtml(t("feed.coming_up_title"))}</h2>
        <span class="ct">${items.length}</span>
      </div>
      <div class="feed-agenda">
        ${Array.from(groups.entries())
          .map(
            ([dayLabel, groupItems]) => `
          <div class="feed-agenda-day">
            <div class="feed-agenda-day-label">${escapeHtml(dayLabel)}</div>
            ${groupItems
              .map((ag) => {
                const isTrip = ag.kind === "trip";
                const timeStr = formatAgendaTimeLabel(ag.start);
                const subParts = [timeStr, ag.location || ""].filter(Boolean);
                const refTxt = agendaRefText(ag);
                const openUrl = agendaItemUrl(ag);
                return `
                  <article
                    class="feed-agenda-card ${isTrip ? "feed-agenda-trip" : ""}"
                    data-feed-agenda-id="${escapeHtml(ag.id)}"
                    ${openUrl ? `data-digest-url="${escapeHtml(openUrl)}"` : ""}
                    data-digest-title="${escapeHtml(ag.title)}"
                    data-digest-kind="${escapeHtml(`agenda_${ag.kind}`)}"
                    data-digest-domain="mail"
                    data-digest-id="${escapeHtml(ag.id)}"
                  >
                    <div class="feed-item-kind">
                      ${icon("cal")}
                    </div>
                    <div class="feed-agenda-main">
                      <div class="feed-agenda-title">
                        ${isTrip ? `<span class="chip">${escapeHtml(t("feed.trip_badge"))}</span> ` : ""}
                        <span>${escapeHtml(ag.title)}</span>
                      </div>
                      ${
                        subParts.length > 0 || refTxt
                          ? `<div class="feed-agenda-sub">
                              ${escapeHtml(subParts.join(" · "))}
                              ${refTxt ? ` <span class="feed-agenda-ref">${escapeHtml(refTxt)}</span>` : ""}
                            </div>`
                          : ""
                      }
                    </div>
                    <button
                      type="button"
                      class="btn btn--ghost btn--s"
                      data-feed-done="${escapeHtml(ag.id)}"
                      data-feed-kind="${escapeHtml(`agenda_${ag.kind}`)}"
                      data-feed-domain="mail"
                      data-feed-url="${escapeHtml(openUrl)}"
                      data-feed-title="${escapeHtml(ag.title)}"
                    >
                      ${icon("check", "ico-sm")}
                      <span>${escapeHtml(t("feed.done"))}</span>
                    </button>
                  </article>
                `;
              })
              .join("")}
          </div>
        `
          )
          .join("")}
      </div>
    </section>
  `;
}

function renderFeedV2ItemCardHtml(item: DigestEntry): string {
  const key = feedEntryKey(item);
  const kind = digestKindMeta(item.kind);
  const relTime = formatDigestTime(item.ts);
  const domainText = (item.domain || "").trim();
  const becauseText = (item.because || item.reason || "").trim();
  const alsoList = (item.merged_from ?? []).filter(Boolean);
  const metaParts = [kind.label, domainText, relTime].filter(Boolean);
  const leadImg = (item.image_url || "").trim();
  const menuOpen = state.feedMenuOpenId === key;
  const whyOpen = state.feedWhyOpenId === key;
  const whyBullets =
    Array.isArray(item.why) && item.why.length > 0
      ? item.why
      : becauseText
        ? [becauseText]
        : [t("feed.learning_note")];

  return `
    <article
      class="feed-item"
      data-feed-id="${escapeHtml(key)}"
      data-digest-url="${escapeHtml(item.url)}"
      data-digest-title="${escapeHtml(item.title)}"
      data-digest-kind="${escapeHtml(item.kind || "")}"
      data-digest-domain="${escapeHtml(domainText)}"
      data-digest-id="${escapeHtml(key)}"
      ${item.conversation_id ? `data-digest-conv-id="${escapeHtml(item.conversation_id)}"` : ""}
    >
      <div class="feed-item-kind" title="${escapeHtml(kind.label)}">
        ${icon(kind.ico)}
      </div>
      <div class="feed-item-body">
        <div class="feed-item-top">
          <div class="feed-item-title">${escapeHtml(item.title)}</div>
          <div class="feed-item-meta">
            <span>${escapeHtml(metaParts.join(" · "))}</span>
            ${becauseText ? `<span class="feed-because">${escapeHtml(t("feed.because_prefix", { reason: becauseText }))}</span>` : ""}
          </div>
        </div>
        ${item.summary ? `<div class="feed-item-summary">${escapeHtml(item.summary)}</div>` : ""}
        ${item.delta ? `<div class="feed-delta">${escapeHtml(item.delta)}</div>` : ""}
        ${
          alsoList.length > 0
            ? `<div class="feed-also">${escapeHtml(t("feed.also_in", { sources: alsoList.join(", ") }))}</div>`
            : ""
        }
        ${
          whyOpen
            ? `
              <div class="feed-why" id="why-${escapeHtml(key)}">
                <div class="feed-why-title">${escapeHtml(t("feed.why"))}</div>
                <ul class="feed-why-list">
                  ${whyBullets.map((w) => `<li>${escapeHtml(w)}</li>`).join("")}
                </ul>
              </div>
            `
            : ""
        }
      </div>
      ${
        leadImg
          ? `<img class="digest-thumb" src="${escapeHtml(leadImg)}" alt="" loading="lazy" referrerpolicy="no-referrer" />`
          : ""
      }
      <div class="feed-item-menu-anchor">
        <button
          type="button"
          class="feed-menu-btn"
          aria-expanded="${menuOpen ? "true" : "false"}"
          title="${escapeHtml(t("feed.menu_label"))}"
          data-feed-menu-toggle="${escapeHtml(key)}"
        >
          ${icon("more", "ico-sm")}
        </button>
        ${
          menuOpen
            ? `
              <div class="feed-item-menu" role="menu">
                <button
                  type="button"
                  class="menu-item"
                  role="menuitem"
                  data-feed-hide="${escapeHtml(key)}"
                  data-feed-kind="${escapeHtml(item.kind || "")}"
                  data-feed-domain="${escapeHtml(domainText)}"
                  data-feed-url="${escapeHtml(item.url)}"
                  data-feed-title="${escapeHtml(item.title)}"
                >
                  ${icon("x", "ico-sm")}
                  <span>${escapeHtml(t("feed.hide"))}</span>
                </button>
                ${
                  domainText
                    ? `
                      <button
                        type="button"
                        class="menu-item"
                        role="menuitem"
                        data-feed-hide-source="${escapeHtml(key)}"
                        data-feed-kind="${escapeHtml(item.kind || "")}"
                        data-feed-domain="${escapeHtml(domainText)}"
                        data-feed-url="${escapeHtml(item.url)}"
                        data-feed-title="${escapeHtml(item.title)}"
                      >
                        ${icon("archive", "ico-sm")}
                        <span>${escapeHtml(t("feed.hide_source", { source: domainText }))}</span>
                      </button>
                    `
                    : ""
                }
                <button
                  type="button"
                  class="menu-item"
                  role="menuitem"
                  data-feed-why-toggle="${escapeHtml(key)}"
                >
                  ${icon("spark", "ico-sm")}
                  <span>${escapeHtml(t("feed.why"))}</span>
                </button>
              </div>
            `
            : ""
        }
      </div>
    </article>
  `;
}

function renderFeedV2StartHtml(): string {
  if (isFeedHiddenForSecurity()) return "";
  const counts = getVisibleV2FeedCounts();
  const briefHtml = renderFeedV2BriefHtml(state.digestSections?.brief ?? null);
  const needsHtml = renderFeedV2NeedsHtml(counts.needsYou);
  const comingHtml = renderFeedV2ComingUpHtml(counts.comingUp);
  const hasAny =
    Boolean(state.digestSections?.brief) ||
    counts.needsYou.length > 0 ||
    counts.comingUp.length > 0 ||
    counts.forYou.length > 0;
  if (!hasAny) {
    return `<div class="feed-empty">${escapeHtml(t("feed.empty_subtitle"))}</div>`;
  }
  const hasMore = state.digestNextCursor !== null;
  const forYouListHtml =
    counts.forYou.length > 0
      ? `
        <section class="feed-section">
          <div class="feed-list">
            ${counts.forYou.map((item) => renderFeedV2ItemCardHtml(item)).join("")}
          </div>
          ${
            hasMore
              ? `<div class="feed-load-more" id="start-feed-load-more-sentinel">
                  <button
                    id="start-feed-load-more-btn"
                    type="button"
                    class="btn btn--secondary btn--s"
                    ${state.digestLoadingMore ? "disabled" : ""}
                  >
                    ${escapeHtml(state.digestLoadingMore ? t("feed.loading_more") : t("feed.load_more"))}
                  </button>
                </div>`
              : ""
          }
        </section>
      `
      : "";
  return `${briefHtml}${needsHtml}${comingHtml}${forYouListHtml}`;
}

function renderDigestItemsHtml(
  items: DigestEntry[],
  mode: "start" | "overlay"
): string {
  if (isFeedV2Enabled()) {
    if (isFeedHiddenForSecurity()) return "";
    if (mode === "start") {
      return renderFeedV2StartHtml();
    }
    const counts = getVisibleV2FeedCounts();
    const combined = [...counts.needsYou, ...counts.forYou].slice(0, 6);
    if (combined.length === 0) {
      return `<div class="feed-empty">${escapeHtml(t("feed.empty_subtitle"))}</div>`;
    }
    items = combined;
  }
  if (items.length === 0) {
    return `<div class="home-empty">${escapeHtml(t("start.digest_empty"))}</div>`;
  }
  const visible = mode === "overlay" ? items.slice(0, 6) : items;
  return visible
    .map((item) => {
      const kind = digestKindMeta(item.kind);
      const relTime = formatDigestTime(item.ts);
      const leadImg = (item.image_url || "").trim();
      const extraImgs =
        mode === "start" && Array.isArray(item.images)
          ? item.images.filter((u) => u && u !== leadImg).slice(0, 2)
          : [];
      const snippetText = (item.summary || "").trim();
      const reasonText = (item.because || item.reason || "").trim();
      const metaParts = [
        kind.label,
        item.domain,
        relTime,
        mode === "start" ? reasonText : "",
      ].filter((p) => Boolean(p && p.trim()));
      const entryId = feedEntryKey(item);

      return `
        <div
          class="digest ${mode ==="overlay" ? "compact" : ""}"
          data-digest-url="${escapeHtml(item.url)}"
          data-digest-title="${escapeHtml(item.title)}"
          ${entryId ? `data-digest-id="${escapeHtml(entryId)}"` : ""}
          ${item.kind ? `data-digest-kind="${escapeHtml(item.kind)}"` : ""}
          ${item.domain ? `data-digest-domain="${escapeHtml(item.domain)}"` : ""}
          ${item.conversation_id ? `data-digest-conv-id="${escapeHtml(item.conversation_id)}"` : ""}
        >
          <div class="digest-src" title="${escapeHtml(kind.label)}">
            ${icon(kind.ico)}
          </div>
          <div class="digest-body">
            <b>${escapeHtml(item.title)}</b>
            <small>${escapeHtml(metaParts.join(" · "))}</small>
            ${
              mode === "start" && snippetText
                ? `<div class="digest-snippet">${escapeHtml(snippetText)}</div>`
                : ""
            }
            ${
              extraImgs.length > 0
                ? `<div class="digest-thumbs">${extraImgs
                    .map(
                      (iu) =>
                        `<img src="${escapeHtml(iu)}" alt="" loading="lazy" referrerpolicy="no-referrer" />`
                    )
                    .join("")}</div>`
                : ""
            }
          </div>
          ${
            leadImg
              ? `<img class="digest-thumb ${mode ==="overlay" ? "compact" : ""}" src="${escapeHtml(leadImg)}" alt="" loading="lazy" referrerpolicy="no-referrer" />`
              : ""
          }
        </div>
      `;
    })
    .join("");
}

let feedLoadMoreObserver: IntersectionObserver | null = null;

function bindDigestItemEvents(
  root: HTMLElement,
  actions: StartScreenActions,
  closeCommandBarOnClick = false
): void {
  if (feedLoadMoreObserver) {
    feedLoadMoreObserver.disconnect();
    feedLoadMoreObserver = null;
  }

  root.querySelectorAll("[data-digest-url]").forEach((el) => {
    el.addEventListener("click", (ev) => {
      const target = ev.target as HTMLElement | null;
      if (
        target?.closest(
          "[data-feed-done], [data-feed-menu-toggle], .feed-item-menu, .feed-why, button"
        ) &&
        !(el as HTMLElement).classList.contains("feed-brief-link")
      ) {
        return;
      }
      const node = el as HTMLElement;
      const url = node.getAttribute("data-digest-url");
      const title = node.getAttribute("data-digest-title") ?? url ?? "";
      const convId = node.getAttribute("data-digest-conv-id") ?? undefined;
      const kind = node.getAttribute("data-digest-kind") ?? undefined;
      const domain = node.getAttribute("data-digest-domain") ?? undefined;
      const id = node.getAttribute("data-digest-id") ?? undefined;
      state.commandModelMenuOpen = null;
      if (closeCommandBarOnClick) {
        actions.onCloseCommandBar?.();
      }
      if (url) actions.onOpenDigestUrl(url, title, convId, { kind, domain, id });
    });
  });

  root
    .querySelectorAll("img.digest-thumb, .digest-thumbs img")
    .forEach((imgEl) => {
      imgEl.addEventListener("error", () => {
        imgEl.remove();
      });
    });

  if (closeCommandBarOnClick || !isFeedV2Enabled()) {
    return;
  }

  root
    .querySelector("#start-feed-brief-collapse-btn")
    ?.addEventListener("click", (ev) => {
      ev.stopPropagation();
      state.feedBriefCollapsed = !state.feedBriefCollapsed;
      updateStartDigestInPlace(actions);
    });

  root
    .querySelector("#start-feed-brief-refresh-btn")
    ?.addEventListener("click", (ev) => {
      ev.stopPropagation();
      actions.onRefreshBrief?.();
    });

  root.querySelectorAll("[data-feed-done]").forEach((btn) => {
    btn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const el = btn as HTMLElement;
      const itemId = el.getAttribute("data-feed-done") || "";
      actions.onFeedFeedback?.({
        action: "done",
        item_id: itemId,
        kind: el.getAttribute("data-feed-kind") || "",
        domain: el.getAttribute("data-feed-domain") || "",
        url: el.getAttribute("data-feed-url") || "",
        title: el.getAttribute("data-feed-title") || "",
      });
    });
  });

  root.querySelectorAll("[data-feed-menu-toggle]").forEach((btn) => {
    btn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const key = (btn as HTMLElement).getAttribute("data-feed-menu-toggle") || "";
      state.feedMenuOpenId = state.feedMenuOpenId === key ? null : key;
      updateStartDigestInPlace(actions);
    });
  });

  root.querySelectorAll("[data-feed-hide]").forEach((btn) => {
    btn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const el = btn as HTMLElement;
      const itemId = el.getAttribute("data-feed-hide") || "";
      actions.onFeedFeedback?.({
        action: "hide",
        item_id: itemId,
        kind: el.getAttribute("data-feed-kind") || "",
        domain: el.getAttribute("data-feed-domain") || "",
        url: el.getAttribute("data-feed-url") || "",
        title: el.getAttribute("data-feed-title") || "",
      });
    });
  });

  root.querySelectorAll("[data-feed-hide-source]").forEach((btn) => {
    btn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const el = btn as HTMLElement;
      const itemId = el.getAttribute("data-feed-hide-source") || "";
      actions.onFeedFeedback?.({
        action: "hide_source",
        item_id: itemId,
        kind: el.getAttribute("data-feed-kind") || "",
        domain: el.getAttribute("data-feed-domain") || "",
        url: el.getAttribute("data-feed-url") || "",
        title: el.getAttribute("data-feed-title") || "",
      });
    });
  });

  root.querySelectorAll("[data-feed-why-toggle]").forEach((btn) => {
    btn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const key = (btn as HTMLElement).getAttribute("data-feed-why-toggle") || "";
      state.feedWhyOpenId = state.feedWhyOpenId === key ? null : key;
      state.feedMenuOpenId = null;
      updateStartDigestInPlace(actions);
    });
  });

  root.querySelector("#start-feed-load-more-btn")?.addEventListener("click", (ev) => {
    ev.stopPropagation();
    actions.onLoadMoreDigest?.();
  });

  const sentinel = root.querySelector("#start-feed-load-more-sentinel");
  if (
    sentinel &&
    typeof IntersectionObserver !== "undefined" &&
    state.digestNextCursor !== null &&
    !state.digestLoadingMore
  ) {
    feedLoadMoreObserver = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting) && !state.digestLoadingMore && state.digestNextCursor !== null) {
          actions.onLoadMoreDigest?.();
        }
      },
      { rootMargin: "120px" }
    );
    feedLoadMoreObserver.observe(sentinel);
  }
}

export function updateStartDigestInPlace(actions: StartScreenActions): boolean {
  const sec = document.getElementById("start-foryou-section");
  const slot = document.getElementById("start-foryou-slot");
  if (isFeedV2Enabled() && isFeedHiddenForSecurity()) {
    if (sec) sec.classList.add("hidden");
    if (slot) slot.innerHTML = "";
    return true;
  }
  if (!slot) return false;
  if (sec) sec.classList.remove("hidden");
  slot.innerHTML = renderDigestItemsHtml(state.digestItems, "start");
  const meta = document.getElementById("start-foryou-meta");
  if (meta) {
    const countVal = isFeedV2Enabled() ? getVisibleV2FeedCounts().total : state.digestItems.length;
    const updatedLbl = state.digestUpdatedAt
      ? t("start.updated_rel", { rel: formatRelativeTime(String(Math.floor(state.digestUpdatedAt / 1000))) })
      : "";
    const learningNote = isFeedV2Enabled() && state.feedLearning ? ` · ${t("feed.learning_note")}` : "";
    meta.textContent = `${tCount("start.item_count", countVal)}${learningNote}${state.digestRefreshing ? ` · ${t("start.updating")}` : updatedLbl ? ` · ${updatedLbl}` : ""}`;
  }
  bindDigestItemEvents(slot, actions, false);
  return true;
}

export function updateOverlayDigestInPlace(actions: StartScreenActions): boolean {
  const head = document.getElementById("overlay-foryou-head");
  const sep = document.getElementById("overlay-foryou-sep");
  const slot = document.getElementById("overlay-foryou-slot");
  if (isFeedV2Enabled() && isFeedHiddenForSecurity()) {
    if (head) head.classList.add("hidden");
    if (sep) sep.classList.add("hidden");
    if (slot) slot.innerHTML = "";
    return true;
  }
  if (!slot) return false;
  if (head) head.classList.remove("hidden");
  if (sep) sep.classList.remove("hidden");
  slot.innerHTML = renderDigestItemsHtml(state.digestItems, "overlay");
  const countEl = document.getElementById("overlay-foryou-count");
  if (countEl) {
    const countVal = isFeedV2Enabled() ? getVisibleV2FeedCounts().total : state.digestItems.length;
    countEl.textContent = `(${countVal}${state.digestRefreshing ? ` · ${t("start.updating")}` : ""})`;
  }
  bindDigestItemEvents(slot, actions, true);
  return true;
}

/** v0.41: command bar routes with history sections when `history.v1` is on (base order kept). */
function getBigBarRoutes(prefixId: "start" | "overlay"): CommandBarRoute[] {
  const base = rankCommandBarRoutes(state.commandBarInput);
  if (!isHistoryV1Enabled()) return base;
  return buildCommandSuggestions(state.commandBarInput, prefixId === "start" ? "start" : "command", base).routes;
}

function renderSectionedRoutesListHtml(
  routes: CommandBarRoute[],
  selectedIdx: number,
  prefixId: string
): string {
  let lastSection: string | undefined;
  const rows: string[] = [];
  routes.forEach((r, idx) => {
    if (r.section && r.section !== lastSection) {
      rows.push(renderSuggestSectionHtml(r.section));
      lastSection = r.section;
    }
    if (isHistorySuggestKind(r.kind)) {
      rows.push(renderSuggestRowHtml(r, idx, idx === selectedIdx, { idPrefix: `${prefixId}-sugg`, idxAttr: "data-cmd-route-idx" }));
      return;
    }
    const isSelected = idx === selectedIdx;
    rows.push(`
            <button
              type="button"
              class="menu-item"
              role="option"
              id="${escapeHtml(prefixId)}-sugg-opt-${idx}"
              data-cmd-route-idx="${idx}"
              aria-selected="${isSelected ? "true" : "false"}"
            >
              ${routeKindIcon(r.kind)}
              <span class="truncate">${escapeHtml(r.label)}</span>
              <span class="end">${escapeHtml(formatPlainPrivacyNote(r.privacy))}</span>
            </button>
          `);
  });
  return `
    <div id="${escapeHtml(prefixId)}-routes" class="cmd-results suggest-listbox" role="listbox" aria-label="${escapeHtml(t("suggest.listbox_label"))}" data-suggest-q="${escapeHtml(state.commandBarInput.trim())}">
      ${rows.join("")}
    </div>
  `;
}

function renderRoutesListHtml(
  routes: CommandBarRoute[],
  selectedIdx: number,
  prefixId: string
): string {
  if (routes.some((r) => r.section)) {
    return renderSectionedRoutesListHtml(routes, selectedIdx, prefixId);
  }
  return `
    <div id="${escapeHtml(prefixId)}-routes" class="cmd-results">
      ${routes
        .map((r, idx) => {
          const isSelected = idx === selectedIdx;
          const privacyText = formatPlainPrivacyNote(r.privacy);
          return `
            <button
              type="button"
              class="menu-item"
              data-cmd-route-idx="${idx}"
              aria-selected="${isSelected ? "true" : "false"}"
            >
              ${routeKindIcon(r.kind)}
              <span class="truncate">${escapeHtml(r.label)}</span>
              <span class="end">${escapeHtml(privacyText)}</span>
            </button>
          `;
        })
        .join("")}
    </div>
  `;
}

function renderCommandModelSelectorHtml(mode: "start" | "overlay"): string {
  const models = getAvailableModelsForPicker();
  const cur = models.find((m) => m.id === state.selectedModel);
  const curLabel = cur?.label || state.selectedModel;
  const privacyNote = formatPlainPrivacyNote(
    getModelPrivacySummary(state.selectedModel)
  );
  const menuOpen = state.commandModelMenuOpen === mode;
  const isLocalModel = !state.selectedModel.includes(":");
  return `
    <div class="model-chip-anchor">
      <button
        id="${mode}-model-chip"
        class="status ${isLocalModel ?"status--good" : ""}"
        type="button"
        title="${escapeHtml(privacyNote)}"
        aria-expanded="${menuOpen ? "true" : "false"}"
      >
        <i></i>
        <span class="truncate">${escapeHtml(curLabel)}</span>
        ${icon("chev", "ico-sm")}
      </button>
      ${
        menuOpen
          ? `
            <div class="menu model-menu-pop" id="${mode}-model-menu" role="menu">
              <div class="model-menu-note">${escapeHtml(privacyNote)}</div>
              ${models
                .map(
                  (m) => `
                <button
                  type="button"
                  class="menu-item ${state.selectedModel === m.id ?"active" : ""}"
                  data-select-cmd-model="${escapeHtml(m.id)}"
                >
                  <span class="truncate">${escapeHtml(m.label)}</span>
                  ${state.selectedModel === m.id ? icon("check", "ico-sm") : ""}
                </button>
              `
                )
                .join("")}
            </div>
          `
          : ""
      }
    </div>
  `;
}

export function renderBigBarHtml(
  mode: "start" | "overlay",
  routes: CommandBarRoute[],
  selectedIdx: number
): string {
  const boxId = mode === "start" ? "start-command-bar-box" : "command-bar-modal";
  const inputId = mode === "start" ? "start-main-input" : "command-bar-input";
  const routesSlotId =
    mode === "start" ? "start-routes-slot" : "overlay-routes-slot";

  return `
    <div id="${boxId}" class="cmd glass ${mode ==="overlay" ? "cmd-bigbar" : ""}" data-tier="2">
      <div class="cmd-field" ${mode === "start" ? 'data-onboard-anchor="command_bar"' : ""}>
          ${icon("cmd", "ico-sm")}
          <input
            id="${inputId}"
  
            type="text"
            spellcheck="false"
            autocorrect="off"
            autocapitalize="off"
            placeholder="${escapeHtml(t("start.cmd_placeholder"))}"
            value="${escapeHtml(state.commandBarInput)}"
          />
          ${
            mode === "start"
              ? `<span class="kbd">${escapeHtml(MOD_LABEL)}+K</span>`
              : `<button id="command-bar-close-btn" class="ibtn ibtn--s" type="button" title="${escapeHtml(t("start.cmd_close_title"))}">${icon("x", "ico-sm")}</button>`
          }
        </div>

        <div class="cmd-foot">
          <div class="chips">
            ${renderCommandModelSelectorHtml(mode)}
            <button
              id="${mode}-web-toggle"
              type="button"
              class="btn btn--secondary btn--s ${state.webSearchEnabled ?"is-on" : ""}"
              aria-pressed="${state.webSearchEnabled ? "true" : "false"}"
              title="${escapeHtml(t("start.toggle_web_title"))}"
            >
              ${icon("globe", "ico-sm")}
              <span>${escapeHtml(t("common.web"))}</span>
            </button>
            ${
              mode === "overlay"
                ? `
                  <button id="command-bar-home-btn" class="btn btn--secondary btn--s" type="button" title="${escapeHtml(t("start.go_home_title"))}">
                    ${icon("home", "ico-sm")}
                    <span>${escapeHtml(t("rail.home"))}</span>
                  </button>
                  <button id="command-bar-refresh-btn" class="btn btn--secondary btn--s" type="button" title="${escapeHtml(t("start.refresh_digest_title"))}">
                    ${icon("reload", "ico-sm")}
                    <span>${escapeHtml(t("common.refresh"))}</span>
                  </button>
                `
                : ""
            }
            <button
              id="${mode}-mic-btn"
              class="btn btn--ghost btn--s mic-btn ${
                state.audioRecording &&
                (state.audioRecording.mode === "command_prompt" ||
                  state.audioVoiceTarget?.target ===
                    (mode === "overlay" ? "command_overlay" : "command_start"))
                  ? "is-on active rec"
                  : ""
              }"
              type="button"
              title="${escapeHtml(t("voice.cmd_mic_title", { mod: MOD_LABEL }))}"
            >
              ${icon("mic", "ico-sm")}
            </button>
          </div>
          <button
            id="${mode}-submit-btn"
            class="btn btn--primary btn--s send"
            type="button"
            title="${escapeHtml(t("start.run_route_title"))}"
          >
            ${icon("send", "ico-sm")}
            <span>${escapeHtml(t("common.send"))}</span>
          </button>
        </div>

        <div id="${routesSlotId}">
          ${renderRoutesListHtml(routes, selectedIdx, mode)}
        </div>

        ${
          mode === "overlay" && !(isFeedV2Enabled() && isFeedHiddenForSecurity())
            ? `
              <div class="sep cmd-sep" id="overlay-foryou-sep"></div>
              <div class="cmd-foryou-head" id="overlay-foryou-head">
                <div class="label">
                  <span>${escapeHtml(t("start.foryou"))}</span>
                  <span class="ct" id="overlay-foryou-count">(${isFeedV2Enabled() ? getVisibleV2FeedCounts().total : state.digestItems.length}${state.digestRefreshing ? ` · ${escapeHtml(t("start.updating"))}` : ""})</span>
                  <button id="overlay-open-home-foryou-btn" class="btn btn--ghost btn--s end" type="button">${escapeHtml(t("start.view_all"))}</button>
          </div>
        </div>
        <div id="overlay-foryou-slot" class="cmd-foryou-list">
          ${renderDigestItemsHtml(state.digestItems, "overlay")}
        </div>
      `
      : ""
  }
</div>
  `;
}

// v0.23 device unlock: preferred profile (an enrolled one first) and a Touch ID / Windows Hello button bound to a
// profile <select>, hidden whenever the selected profile has no device enrollment.
function preferredUnlockProfileId(profiles: Array<{ id: string }>): string {
  const active = state.knowledge.profile?.active_profile_id ?? "";
  const enrolled = profiles.find((p) => deviceUnlockReady(p.id));
  return enrolled?.id || (profiles.some((p) => p.id === active) ? active : profiles[0]?.id || "");
}

function deviceUnlockButtonHtml(btnId: string, pid: string, disabledAttr: string): string {
  return `<button id="${btnId}" class="btn" type="button" ${deviceUnlockReady(pid) ? "" : "hidden"} ${disabledAttr}>${escapeHtml(deviceUnlockLabel())}</button>`;
}

function bindDeviceUnlockButton(
  root: ParentNode,
  selectId: string,
  btnId: string,
  onUnlock: ((profileId: string) => void) | undefined
): void {
  const sel = root.querySelector(`#${selectId}`) as HTMLSelectElement | null;
  const btn = root.querySelector(`#${btnId}`) as HTMLButtonElement | null;
  if (!btn) return;
  sel?.addEventListener("change", () => {
    btn.hidden = !deviceUnlockReady(sel.value);
  });
  btn.addEventListener("click", () => {
    if (state.profileUnlocking) return;
    const pid = sel?.value || "";
    if (pid && onUnlock) onUnlock(pid);
  });
}

export function renderStartScreen(
  container: HTMLElement,
  actions: StartScreenActions,
  autoFocusInput = true
): void {
  const noProfileShell = isGuestSession() || isNoProfileUnlockedShell();
  const resumeConvs = state.conversations
    .filter((c) => c.status === "active" && c.origin !== "settings" && (!noProfileShell || c.ephemeral))
    .slice(0, 6);

  const initialRoutes = getBigBarRoutes("start");
  const clampedIdx = Math.max(
    0,
    Math.min(state.commandBarSelectedIdx, Math.max(0, initialRoutes.length - 1))
  );

  const profileInfo = state.knowledge.profile;
  const profilesList = profileInfo?.profiles ?? [];
  const startUnlockDefaultPid = preferredUnlockProfileId(profilesList);
  const isUnlocked = Boolean(
    profileInfo?.unlocked && profileInfo?.active_profile
  );

  const unlockBusy = Boolean(state.profileUnlocking);
  const unlockDisabledAttr = unlockBusy ? "disabled" : "";
  const unlockPromptHtml = !isUnlocked
    ? profilesList.length === 0
      ? `
      <div class="card start-unlock-card" id="start-demo-profile-card">
        <div class="card-h">
          ${icon("spark", "ico-sm")}
          <b>${escapeHtml(t("onboard.demo_banner_title"))}</b>
          <span class="end badge soft">${escapeHtml(t("onboard.demo_rail_label"))}</span>
        </div>
        <div class="muted">${escapeHtml(t("onboard.demo_banner_sub"))}</div>
        ${
          !unlockBusy && state.profileStatusMessage
            ? `<div class="${renderBannerClass(state.profileStatusMessage)}">${escapeHtml(state.profileStatusMessage)}</div>`
            : ""
        }
        <div class="form-row">
          <button id="start-open-onboard-btn" class="btn btn--primary" type="button" ${unlockDisabledAttr}>${escapeHtml(t("onboard.demo_setup_btn"))}</button>
          <button id="start-start-tour-btn" class="btn" type="button" ${unlockDisabledAttr}>${escapeHtml(t("onboard.demo_tour_btn"))}</button>
        </div>
        ${renderProfileUploadSectionHtml("start")}
      </div>
    `
      : `
      <div class="card start-unlock-card" id="start-profile-unlock-card">
        <div class="card-h">
          ${icon("lock", "ico-sm")}
          <b>${escapeHtml(t("profile.locked_title"))}</b>
          <span class="end muted">${escapeHtml(unlockBusy ? t("profile.unlocking_short") : t("profile.unlock_subtitle"))}</span>
        </div>
        ${
          unlockBusy
            ? `<div class="unlock-loading-row" role="status" aria-live="polite"><span class="satz-spinner" aria-hidden="true"></span><span>${escapeHtml(state.profileUnlockLabel || t("profile.unlocking_long"))}</span></div>`
            : ""
        }
        ${
          !unlockBusy && state.profileStatusMessage
            ? `<div class="${renderBannerClass(state.profileStatusMessage)}">${escapeHtml(state.profileStatusMessage)}</div>`
            : ""
        }
        <div class="form-row">
          <select id="start-unlock-profile-select" class="select" ${unlockDisabledAttr}>
            ${profilesList
              .map(
                (p) =>
                  `<option value="${escapeHtml(p.id)}" ${p.id === startUnlockDefaultPid ? "selected" : ""}>${escapeHtml(p.name)} (${escapeHtml(p.id)})</option>`
              )
              .join("")}
          </select>
          <input
            id="start-unlock-pin-input"
            class="input pin"
            type="password"
            inputmode="numeric"
            maxlength="6"
            spellcheck="false"
            autocorrect="off"
            autocapitalize="off"
            placeholder="${escapeHtml(t("profile.pin_placeholder"))}"
            ${unlockDisabledAttr}
          />
          <button id="start-unlock-profile-btn" class="btn btn--primary" type="button" ${unlockDisabledAttr}>${escapeHtml(unlockBusy ? t("profile.unlocking_short") : t("profile.unlock_btn"))}</button>
          ${deviceUnlockButtonHtml("start-unlock-device-btn", startUnlockDefaultPid, unlockDisabledAttr)}
        </div>
        <div class="sep"></div>
        <div class="section">
          <div class="muted">${escapeHtml(t("profile.or_create_new"))}</div>
          <div class="form-row">
            <input
              id="start-create-profile-name"
              class="input"
              type="text"
              spellcheck="false"
              autocorrect="off"
              autocapitalize="off"
              placeholder="${escapeHtml(t("profile.name_placeholder"))}"
              ${unlockDisabledAttr}
            />
            <input
              id="start-create-profile-pin"
              class="input pin"
              type="password"
              inputmode="numeric"
              maxlength="6"
              spellcheck="false"
              autocorrect="off"
              autocapitalize="off"
              placeholder="${escapeHtml(t("profile.pin6_placeholder"))}"
              ${unlockDisabledAttr}
            />
            <button id="start-create-profile-btn" class="btn" type="button" ${unlockDisabledAttr}>${escapeHtml(unlockBusy ? t("profile.creating") : t("profile.create_unlock"))}</button>
          </div>
        </div>
        ${renderProfileUploadSectionHtml("start")}
      </div>
    `
    : "";

  const updatedLabel = state.digestUpdatedAt
    ? ` · ${t("start.updated_rel", { rel: formatRelativeTime(String(Math.floor(state.digestUpdatedAt / 1000))) })}`
    : "";
  const v2Hidden = isFeedV2Enabled() && isFeedHiddenForSecurity();
  const countVal = isFeedV2Enabled() ? getVisibleV2FeedCounts().total : state.digestItems.length;
  const learningNote = isFeedV2Enabled() && state.feedLearning ? ` · ${t("feed.learning_note")}` : "";
  const foryouMeta = `${tCount("start.item_count", countVal)}${learningNote}${state.digestRefreshing ? ` · ${t("start.updating")}` : updatedLabel}`;

  container.innerHTML = `
    <div class="home">
      <div class="home-hello">
        <div class="home-date">${escapeHtml(formatHomeDateLine())}</div>
        <h1 class="home-greet">${escapeHtml(formatHomeGreeting())}</h1>
      </div>

      ${renderBigBarHtml("start", initialRoutes, clampedIdx)}

      ${unlockPromptHtml}

      ${renderOnboardingHomeCardsHtml()}

      <div class="home-cols">
        <div id="start-foryou-section" class="${v2Hidden ? "hidden" : ""}" data-onboard-anchor="feed">
          <div class="label home-section-head">
            <span>${escapeHtml(t("start.foryou"))}</span>
            <span class="ct" id="start-foryou-meta">${escapeHtml(foryouMeta)}</span>
            <button id="start-refresh-digest-btn" class="btn btn--ghost btn--s end" type="button">${escapeHtml(t("common.refresh"))}</button>
          </div>
          <div id="start-foryou-slot">
            ${v2Hidden ? "" : renderDigestItemsHtml(state.digestItems, "start")}
          </div>
        </div>

        <div>
          <div class="label home-section-head">
            <span>${escapeHtml(t("start.resume"))}</span>
            <span class="end">${escapeHtml(tCount("start.conversation_count", resumeConvs.length))}</span>
          </div>
          ${
            resumeConvs.length === 0
              ? `<div class="home-empty">${escapeHtml(t("start.no_recent_convs"))}</div>`
              : resumeConvs
                  .map(
                    (c) => `
                <div class="row" data-resume-id="${escapeHtml(c.id)}">
                  ${convOriginIcon(c.origin)}
                  <span class="t">${escapeHtml(c.title)}</span>
                  <span class="meta">${escapeHtml(t("rail.src_count", { count: c.source_count ?? 0 }))} · ${escapeHtml(formatRelativeTime(c.last_active_at))}</span>
                </div>
              `
                  )
                  .join("")
          }
        </div>
      </div>
    </div>
  `;

  bindBigBarEvents(
    container,
    "#start-main-input",
    "#start-routes-slot",
    "start",
    actions,
    false,
    autoFocusInput && isUnlocked && !state.commandModelMenuOpen,
    () => renderStartScreen(container, actions, false)
  );

  const startPinInput = container.querySelector(
    "#start-unlock-pin-input"
  ) as HTMLInputElement | null;
  if (autoFocusInput && !isUnlocked && startPinInput) {
    startPinInput.focus();
  }

  const triggerStartUnlock = () => {
    if (state.profileUnlocking) return;
    const sel = container.querySelector(
      "#start-unlock-profile-select"
    ) as HTMLSelectElement | null;
    const pid = sel?.value || profilesList[0]?.id || "";
    const pin = startPinInput?.value.trim() ?? "";
    if (pid && pin && actions.onUnlockProfile) {
      actions.onUnlockProfile(pid, pin);
    }
  };

  container
    .querySelector("#start-unlock-profile-btn")
    ?.addEventListener("click", triggerStartUnlock);
  bindDeviceUnlockButton(container, "start-unlock-profile-select", "start-unlock-device-btn", actions.onUnlockProfileKeychain);
  startPinInput?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      triggerStartUnlock();
    }
  });

  const triggerStartCreate = () => {
    if (state.profileUnlocking) return;
    const nameEl = container.querySelector(
      "#start-create-profile-name"
    ) as HTMLInputElement | null;
    const pinEl = container.querySelector(
      "#start-create-profile-pin"
    ) as HTMLInputElement | null;
    const name = nameEl?.value.trim() ?? "";
    const pin = pinEl?.value.trim() ?? "";
    if (name && pin && actions.onCreateProfile) {
      actions.onCreateProfile(name, pin);
    }
  };

  container
    .querySelector("#start-create-profile-btn")
    ?.addEventListener("click", triggerStartCreate);
  container
    .querySelector("#start-create-profile-pin")
    ?.addEventListener("keydown", (e) => {
      if ((e as KeyboardEvent).key === "Enter") {
        e.preventDefault();
        triggerStartCreate();
      }
    });

  container
    .querySelector("#start-open-onboard-btn")
    ?.addEventListener("click", () => {
      actions.onOpenOnboarding?.();
    });
  container
    .querySelector("#start-start-tour-btn")
    ?.addEventListener("click", () => {
      actions.onStartTour?.();
    });

  bindProfileUploadSectionEvents(container, "start", actions.onImportProfileFile);
  bindOnboardingHomeCards(container, () => renderStartScreen(container, actions, false));

  container
    .querySelector("#start-refresh-digest-btn")
    ?.addEventListener("click", () => {
      actions.onRefreshDigest?.();
    });

  container.querySelectorAll("[data-resume-id]").forEach((el) => {
    el.addEventListener("click", () => {
      const id = (el as HTMLElement).getAttribute("data-resume-id");
      state.commandModelMenuOpen = null;
      if (id) actions.onSelectConversation(id);
    });
  });

  bindDigestItemEvents(container, actions, false);
}

export function renderCommandBarOverlay(
  actions: StartScreenActions,
  autoFocusInput = true
): void {
  let overlay = document.getElementById("command-bar-overlay");
  if (!state.commandBarOpen || isAppLocked()) {
    state.commandModelMenuOpen = null;
    if (overlay) {
      overlay.remove();
    }
    return;
  }

  if (!overlay) {
    overlay = document.createElement("div");
    overlay.id = "command-bar-overlay";
    overlay.className = "cmd-backdrop";
    document.body.appendChild(overlay);
  } else {
    overlay.className = "cmd-backdrop";
  }

  const routes = getBigBarRoutes("overlay");
  const clampedIdx = Math.max(
    0,
    Math.min(state.commandBarSelectedIdx, Math.max(0, routes.length - 1))
  );

  overlay.innerHTML = renderBigBarHtml("overlay", routes, clampedIdx);

  overlay.onclick = (e) => {
    if (e.target === overlay) {
      state.commandModelMenuOpen = null;
      actions.onCloseCommandBar?.();
    }
  };

  overlay
    .querySelector("#command-bar-home-btn")
    ?.addEventListener("click", () => {
      state.commandModelMenuOpen = null;
      actions.onCloseCommandBar?.();
      actions.onGoHome?.();
    });

  overlay
    .querySelector("#overlay-open-home-foryou-btn")
    ?.addEventListener("click", () => {
      state.commandModelMenuOpen = null;
      actions.onCloseCommandBar?.();
      actions.onGoHome?.();
    });

  overlay
    .querySelector("#command-bar-refresh-btn")
    ?.addEventListener("click", () => {
      actions.onRefreshDigest?.();
    });

  overlay
    .querySelector("#command-bar-close-btn")
    ?.addEventListener("click", () => {
      state.commandModelMenuOpen = null;
      actions.onCloseCommandBar?.();
    });

  bindDigestItemEvents(overlay, actions, true);

  bindBigBarEvents(
    overlay,
    "#command-bar-input",
    "#overlay-routes-slot",
    "overlay",
    actions,
    true,
    autoFocusInput && !state.commandModelMenuOpen,
    () => renderCommandBarOverlay(actions, false)
  );
}

function bindBigBarEvents(
  root: HTMLElement,
  inputSelector: string,
  slotSelector: string,
  prefixId: "start" | "overlay",
  actions: StartScreenActions,
  isOverlay: boolean,
  autoFocusInput: boolean,
  onRefreshSelf: () => void
): void {
  const input = root.querySelector(inputSelector) as HTMLInputElement | null;
  const slot = root.querySelector(slotSelector) as HTMLElement | null;
  if (!input || !slot) return;

  if (autoFocusInput) {
    input.focus();
    const len = input.value.length;
    input.setSelectionRange(len, len);
  }

  const historyOn = isHistoryV1Enabled();
  const suggestCtx: "start" | "command" = prefixId === "start" ? "start" : "command";
  // v0.41: inline completion suffix currently shown as selected text after the typed input.
  let inlineSuffix = "";
  let allowInline = true;
  let composing = false;

  const refreshSlot = () => {
    const routes = getBigBarRoutes(prefixId);
    if (state.commandBarSelectedIdx >= routes.length) {
      state.commandBarSelectedIdx = 0;
    }
    slot.innerHTML = renderRoutesListHtml(
      routes,
      state.commandBarSelectedIdx,
      prefixId
    );
    if (historyOn) {
      const list = slot.querySelector(".cmd-results") as HTMLElement | null;
      if (list) {
        list.setAttribute("data-suggest-q", state.commandBarInput.trim());
        list.setAttribute(
          "data-suggest-source",
          buildCommandSuggestions(state.commandBarInput, suggestCtx, []).source
        );
      }
      bindSuggestFavicons(slot);
      const sel = routes[state.commandBarSelectedIdx];
      if (sel && routes.some((r) => r.section)) {
        input.setAttribute("aria-activedescendant", `${prefixId}-sugg-opt-${state.commandBarSelectedIdx}`);
      } else {
        input.removeAttribute("aria-activedescendant");
      }
      input.setAttribute("aria-expanded", routes.length > 0 ? "true" : "false");
    }
    bindRouteClicks();
  };

  const applyInline = () => {
    if (!historyOn || !allowInline || composing) return;
    const typed = state.commandBarInput;
    const caretAtEnd = (input.selectionEnd ?? input.value.length) === input.value.length;
    if (!caretAtEnd || input.value !== typed + inlineSuffix) return;
    const built = buildCommandSuggestions(typed, suggestCtx, []);
    const suffix = inlineSuffixFor(typed, built.inline);
    if (suffix && suffix !== inlineSuffix) {
      inlineSuffix = suffix;
      applyInlineSuffix(input, typed, suffix);
    }
  };

  let userMovedSelection = false;
  const onLiveSuggest = (q: string) => {
    if (state.commandBarInput.trim() !== q || !input.isConnected) return;
    if (!userMovedSelection) state.commandBarSelectedIdx = defaultSuggestIndex(getBigBarRoutes(prefixId));
    refreshSlot();
    applyInline();
  };

  const executeRouteAt = (idx: number) => {
    const routes = getBigBarRoutes(prefixId);
    const chosen = routes[idx] ?? routes[0];
    if (!chosen) return;
    const raw = state.commandBarInput.trim();
    state.commandBarInput = "";
    state.commandBarSelectedIdx = 0;
    state.commandModelMenuOpen = null;
    if (actions.onExecuteCommandRoute) {
      actions.onExecuteCommandRoute(chosen, raw);
    } else if (raw) {
      actions.onSubmitStartInput(raw);
    }
  };

  const bindRouteClicks = () => {
    slot.querySelectorAll("[data-cmd-route-idx]").forEach((el) => {
      el.addEventListener("click", (ev) => {
        const rm = (ev.target as HTMLElement).closest("[data-suggest-remove-idx]");
        if (rm) {
          ev.stopPropagation();
          removeRouteAt(Number(rm.getAttribute("data-suggest-remove-idx") ?? "-1"));
          return;
        }
        const idx = Number(
          (el as HTMLElement).getAttribute("data-cmd-route-idx") ?? "0"
        );
        executeRouteAt(idx);
      });
    });
  };

  const removeRouteAt = (idx: number): boolean => {
    const routes = getBigBarRoutes(prefixId);
    const route = routes[idx];
    if (!route || !hideSuggestRoute(route)) return false;
    const next = getBigBarRoutes(prefixId);
    state.commandBarSelectedIdx = Math.max(0, Math.min(idx, next.length - 1));
    refreshSlot();
    input.focus();
    return true;
  };

  bindRouteClicks();

  root.querySelector(`#${prefixId}-submit-btn`)?.addEventListener("click", () => {
    executeRouteAt(state.commandBarSelectedIdx);
  });

  root
    .querySelector(`#${prefixId}-model-chip`)
    ?.addEventListener("click", (e) => {
      e.stopPropagation();
      state.commandModelMenuOpen =
        state.commandModelMenuOpen === prefixId ? null : prefixId;
      onRefreshSelf();
    });

  root.querySelectorAll("[data-select-cmd-model]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const mId = (btn as HTMLElement).getAttribute("data-select-cmd-model");
      state.commandModelMenuOpen = null;
      if (mId) {
        actions.onChangeModel(mId as LocalModelId);
        if (isOverlay) {
          renderCommandBarOverlay(actions, false);
        }
      } else {
        onRefreshSelf();
      }
    });
  });

  root
    .querySelector(`#${prefixId}-web-toggle`)
    ?.addEventListener("click", () => {
      actions.onToggleWeb();
      if (isOverlay) {
        renderCommandBarOverlay(actions, false);
      }
    });

  root
    .querySelector(`#${prefixId}-mic-btn`)
    ?.addEventListener("click", () => {
      actions.onToggleVoicePrompt?.(isOverlay ? "command_overlay" : "command_start");
    });

  if (historyOn) {
    input.setAttribute("role", "combobox");
    input.setAttribute("aria-autocomplete", "both");
    input.setAttribute("aria-controls", `${prefixId}-routes`);
    input.setAttribute("aria-expanded", "true");
    input.addEventListener("focus", () => {
      void prefetchHistoryTopSnapshot();
    });
    input.addEventListener("compositionstart", () => {
      composing = true;
    });
    input.addEventListener("compositionend", () => {
      composing = false;
    });
    void prefetchHistoryTopSnapshot();
  }

  input.addEventListener("input", (e) => {
    const ie = e as InputEvent;
    if (historyOn) {
      allowInline = !(typeof ie.inputType === "string" && ie.inputType.startsWith("delete")) && !ie.isComposing;
      inlineSuffix = "";
    }
    state.commandBarInput = input.value;
    state.commandBarSelectedIdx = historyOn ? defaultSuggestIndex(getBigBarRoutes(prefixId)) : 0;
    userMovedSelection = false;
    refreshSlot();
    if (historyOn) {
      applyInline();
      scheduleHistorySuggest(suggestCtx, state.commandBarInput, onLiveSuggest);
    }
  });

  input.addEventListener("keydown", (e) => {
    const routes = getBigBarRoutes(prefixId);
    if (historyOn && !e.isComposing && !composing) {
      if (e.key === "Tab" && !e.shiftKey && inlineSuffix) {
        e.preventDefault();
        state.commandBarInput = input.value;
        inlineSuffix = "";
        try {
          input.setSelectionRange(input.value.length, input.value.length);
        } catch {
          // ignore
        }
        refreshSlot();
        scheduleHistorySuggest(suggestCtx, state.commandBarInput, onLiveSuggest);
        return;
      }
      if (e.key === "Delete" && e.shiftKey) {
        const sel = routes[state.commandBarSelectedIdx];
        if (sel && isRemovableSuggestRoute(sel)) {
          e.preventDefault();
          removeRouteAt(state.commandBarSelectedIdx);
          return;
        }
      }
      if (e.key === "Escape" && inlineSuffix) {
        e.preventDefault();
        e.stopPropagation();
        input.value = state.commandBarInput;
        inlineSuffix = "";
        allowInline = false;
        return;
      }
    }
    if (e.key === "ArrowDown" || e.key === "ArrowUp") userMovedSelection = true;
    if (e.key === "ArrowDown") {
      e.preventDefault();
      state.commandBarSelectedIdx =
        routes.length > 0
          ? (state.commandBarSelectedIdx + 1) % routes.length
          : 0;
      refreshSlot();
      return;
    }
    if (e.key === "ArrowUp") {
      e.preventDefault();
      state.commandBarSelectedIdx =
        routes.length > 0
          ? (state.commandBarSelectedIdx - 1 + routes.length) % routes.length
          : 0;
      refreshSlot();
      return;
    }
    if (e.key === "Enter") {
      e.preventDefault();
      executeRouteAt(state.commandBarSelectedIdx);
      return;
    }
    if (e.key === "Escape") {
      if (state.commandModelMenuOpen === prefixId) {
        e.preventDefault();
        state.commandModelMenuOpen = null;
        onRefreshSelf();
        return;
      }
      if (isOverlay) {
        e.preventDefault();
        actions.onCloseCommandBar?.();
      } else {
        input.value = "";
        state.commandBarInput = "";
        state.commandBarSelectedIdx = 0;
        refreshSlot();
      }
    }
  });
}

let stopPostUnlockDither: (() => void) | null = null;

function syncGlassLoadStepList(listEl: HTMLElement): void {
  const steps = state.unlockSteps ?? [];
  const existingRows = Array.from(listEl.children) as HTMLElement[];
  const needsRebuild =
    existingRows.length !== steps.length ||
    steps.some((st, idx) => existingRows[idx]?.getAttribute("data-step-id") !== st.id);

  if (needsRebuild) {
    listEl.innerHTML = steps
      .map((st) => {
        const markHtml =
          st.status === "done"
            ? icon("check", "ico-sm")
            : `<span class="glass-step-dot" aria-hidden="true"></span>`;
        return `
          <li class="glass-load-step" data-step-id="${escapeHtml(st.id)}" data-status="${escapeHtml(st.status)}">
            <span class="glass-step-mark" aria-hidden="true">${markHtml}</span>
            <span class="glass-step-label">${escapeHtml(st.label)}</span>
            <span class="glass-step-detail">${escapeHtml(st.detail ?? "")}</span>
          </li>
        `;
      })
      .join("");
    return;
  }

  for (let i = 0; i < steps.length; i++) {
    const st = steps[i];
    const li = existingRows[i];
    const prevStatus = li.getAttribute("data-status");
    if (prevStatus !== st.status) {
      li.setAttribute("data-status", st.status);
      const markEl = li.querySelector(".glass-step-mark");
      if (markEl && (prevStatus === "done" || st.status === "done")) {
        markEl.innerHTML =
          st.status === "done"
            ? icon("check", "ico-sm")
            : `<span class="glass-step-dot" aria-hidden="true"></span>`;
      }
    }
    const lblEl = li.querySelector(".glass-step-label");
    if (lblEl && lblEl.textContent !== st.label) {
      lblEl.textContent = st.label;
    }
    const detEl = li.querySelector(".glass-step-detail");
    const nextDetail = st.detail ?? "";
    if (detEl && detEl.textContent !== nextDetail) {
      detEl.textContent = nextDetail;
    }
  }
}

export function renderPostUnlockGlassOverlay(): void {
  const existing = document.getElementById("post-unlock-glass-overlay");
  if (!state.postUnlockLoading || isAppLocked()) {
    if (stopPostUnlockDither) {
      stopPostUnlockDither();
      stopPostUnlockDither = null;
    }
    existing?.remove();
    return;
  }

  const labelText = state.postUnlockLabel || t("profile.syncing_vault");
  const activeName =
    state.knowledge.profile?.active_profile?.name ||
    state.postUnlockTitle ||
    state.knowledge.profile?.active_profile_id ||
    t("profile.unlocking_short");

  if (existing) {
    const statusEl = document.getElementById("post-unlock-status-text");
    if (statusEl && statusEl.textContent !== labelText) {
      statusEl.textContent = labelText;
    }
    const titleEl = document.getElementById("post-unlock-profile-title");
    if (titleEl && titleEl.textContent !== activeName) {
      titleEl.textContent = activeName;
    }
    const listEl = document.getElementById("post-unlock-step-list");
    if (listEl) {
      syncGlassLoadStepList(listEl);
    }
    return;
  }

  if (stopPostUnlockDither) {
    stopPostUnlockDither();
    stopPostUnlockDither = null;
  }

  const overlay = document.createElement("div");
  overlay.id = "post-unlock-glass-overlay";
  overlay.className = "glass-load-backdrop";
  overlay.innerHTML = `
    <div class="glass-load-panel" role="status" aria-live="polite">
      <canvas id="post-unlock-dither-canvas" aria-hidden="true"></canvas>
      <div id="post-unlock-profile-title" class="glass-load-title">${escapeHtml(activeName)}</div>
      <div id="post-unlock-status-text" class="glass-load-status">${escapeHtml(labelText)}</div>
      <ul id="post-unlock-step-list" class="glass-load-steps"></ul>
    </div>
  `;
  document.body.appendChild(overlay);

  const listEl = document.getElementById("post-unlock-step-list");
  if (listEl) {
    syncGlassLoadStepList(listEl);
  }

  const cv = document.getElementById("post-unlock-dither-canvas") as HTMLCanvasElement | null;
  if (cv) {
    stopPostUnlockDither = startDitherLoaderAnimation(cv, {
      size: 76,
      theme: getResolvedTheme(),
    });
  }
}

export function renderProfileUnlockOverlay(actions: {
  onUnlockProfile?: (profileId: string, pin: string) => void;
  onUnlockProfileKeychain?: (profileId: string) => void;
  onCreateProfile?: (name: string, pin: string) => void;
  onImportProfileFile?: (bundleB64: string, pin: string, localPin?: string) => void;
  onDismissProfilePrompt?: () => void;
}): void {
  let overlay = document.getElementById("profile-unlock-overlay");
  const profileInfo = state.knowledge.profile;
  const isUnlocked = Boolean(
    profileInfo?.unlocked && profileInfo?.active_profile
  );

  const profilesList = profileInfo?.profiles ?? [];
  const suppressedExistingProfileModal =
    isLockScreenEnabled() && profilesList.length > 0 && state.onboardingStep === null;
  if (
    !state.profilePromptOpen ||
    isUnlocked ||
    state.onboardingStep !== null ||
    isAppLocked() ||
    suppressedExistingProfileModal
  ) {
    if (overlay) {
      overlay.remove();
    }
    return;
  }

  if (!overlay) {
    overlay = document.createElement("div");
    overlay.id = "profile-unlock-overlay";
    overlay.className = "modal-backdrop";
    document.body.appendChild(overlay);
  } else {
    overlay.className = "modal-backdrop";
  }

  const modalUnlockDefaultPid = preferredUnlockProfileId(profilesList);
  const unlockBusy = Boolean(state.profileUnlocking);
  const disabledAttr = unlockBusy ? "disabled" : "";

  overlay.innerHTML = `
    <div id="profile-unlock-modal" class="card profile-modal">
      <div class="card-h">
        ${icon("lock", "ico-sm")}
        <b>${escapeHtml(t("profile.unlock_modal_title"))}</b>
        <button id="profile-modal-dismiss-btn" class="btn btn--ghost btn--s end" type="button" ${disabledAttr}>${escapeHtml(t("profile.skip"))}</button>
      </div>
      ${
        unlockBusy
          ? `<div class="unlock-loading-row" role="status" aria-live="polite"><span class="satz-spinner" aria-hidden="true"></span><span>${escapeHtml(state.profileUnlockLabel || t("profile.unlocking_long"))}</span></div>`
          : ""
      }
      ${
        !unlockBusy && state.profileStatusMessage
          ? `<div class="${renderBannerClass(state.profileStatusMessage)}">${escapeHtml(state.profileStatusMessage)}</div>`
          : ""
      }
      ${
        profilesList.length > 0
          ? `
            <div class="section">
              <div class="muted">${escapeHtml(t("profile.unlock_modal_hint"))}</div>
              <div class="form-row">
                <select id="profile-modal-select" class="select" ${disabledAttr}>
                  ${profilesList
                    .map(
                      (p) =>
                        `<option value="${escapeHtml(p.id)}" ${p.id === modalUnlockDefaultPid ? "selected" : ""}>${escapeHtml(p.name)} (${escapeHtml(p.id)})</option>`
                    )
                    .join("")}
                </select>
                <input
                  id="profile-modal-pin"
                  class="input pin"
                  type="password"
                  inputmode="numeric"
                  maxlength="6"
                  spellcheck="false"
                  autocorrect="off"
                  autocapitalize="off"
                  placeholder="${escapeHtml(t("profile.pin_placeholder"))}"
                  ${disabledAttr}
                />
                <button id="profile-modal-unlock-btn" class="btn btn--primary" type="button" ${disabledAttr}>${escapeHtml(unlockBusy ? t("profile.unlocking_short") : t("profile.unlock_btn"))}</button>
                ${deviceUnlockButtonHtml("profile-modal-device-btn", modalUnlockDefaultPid, disabledAttr)}
              </div>
            </div>
            <div class="sep"></div>
          `
          : ""
      }
      <div class="section">
        <div class="muted">${escapeHtml(profilesList.length > 0 ? t("profile.or_create_new") : t("profile.create_new_hint"))}</div>
        <div class="form-row">
          <input
            id="profile-modal-create-name"
            class="input"
            type="text"
            spellcheck="false"
            autocorrect="off"
            autocapitalize="off"
            placeholder="${escapeHtml(t("profile.name_placeholder"))}"
            ${disabledAttr}
          />
          <input
            id="profile-modal-create-pin"
            class="input pin"
            type="password"
            inputmode="numeric"
            maxlength="6"
            spellcheck="false"
            autocorrect="off"
            autocapitalize="off"
            placeholder="${escapeHtml(t("profile.pin6_placeholder"))}"
            ${disabledAttr}
          />
          <button id="profile-modal-create-btn" class="btn" type="button" ${disabledAttr}>${escapeHtml(unlockBusy ? t("profile.creating") : t("profile.create_unlock"))}</button>
        </div>
      </div>
      ${renderProfileUploadSectionHtml("modal")}
    </div>
  `;

  const pinEl = overlay.querySelector(
    "#profile-modal-pin"
  ) as HTMLInputElement | null;
  const createNameEl = overlay.querySelector(
    "#profile-modal-create-name"
  ) as HTMLInputElement | null;
  if (!unlockBusy) {
    if (pinEl) {
      pinEl.focus();
    } else {
      createNameEl?.focus();
    }
  }

  overlay
    .querySelector("#profile-modal-dismiss-btn")
    ?.addEventListener("click", () => {
      if (state.profileUnlocking) return;
      actions.onDismissProfilePrompt?.();
    });

  const doUnlock = () => {
    if (state.profileUnlocking) return;
    const sel = overlay?.querySelector(
      "#profile-modal-select"
    ) as HTMLSelectElement | null;
    const pid = sel?.value || profilesList[0]?.id || "";
    const pin = pinEl?.value.trim() ?? "";
    if (pid && pin && actions.onUnlockProfile) {
      actions.onUnlockProfile(pid, pin);
    }
  };

  overlay
    .querySelector("#profile-modal-unlock-btn")
    ?.addEventListener("click", doUnlock);
  bindDeviceUnlockButton(overlay, "profile-modal-select", "profile-modal-device-btn", actions.onUnlockProfileKeychain);
  pinEl?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      doUnlock();
    } else if (e.key === "Escape") {
      e.preventDefault();
      if (!state.profileUnlocking) {
        actions.onDismissProfilePrompt?.();
      }
    }
  });

  const doCreate = () => {
    if (state.profileUnlocking) return;
    const cPinEl = overlay?.querySelector(
      "#profile-modal-create-pin"
    ) as HTMLInputElement | null;
    const name = createNameEl?.value.trim() ?? "";
    const pin = cPinEl?.value.trim() ?? "";
    if (name && pin && actions.onCreateProfile) {
      actions.onCreateProfile(name, pin);
    }
  };

  overlay
    .querySelector("#profile-modal-create-btn")
    ?.addEventListener("click", doCreate);
  overlay
    .querySelector("#profile-modal-create-pin")
    ?.addEventListener("keydown", (e) => {
      if ((e as KeyboardEvent).key === "Enter") {
        e.preventDefault();
        doCreate();
      }
    });

  bindProfileUploadSectionEvents(overlay, "modal", actions.onImportProfileFile);
}
