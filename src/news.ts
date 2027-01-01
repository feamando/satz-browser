import {
  sidecarFetchFollowedStories,
  sidecarFetchNewsSources,
  sidecarFetchNewsStories,
  sidecarFetchNewsTopics,
  sidecarFetchStoryArticle,
  sidecarHideNewsCluster,
  sidecarBulkManageNewsFeeds,
  sidecarManageNewsFeed,
  sidecarManageNewsTopic,
  sidecarMarkFollowedStoryRead,
  sidecarMarkNewsArticleRead,
  sidecarMatchNewsTopicFeeds,
  sidecarPinFollowedStory,
  sidecarRefreshFollowedStories,
  sidecarRefreshNews,
  sidecarRefreshStoryArticle,
  sidecarSaveNewsClusterToBrain,
  sidecarSetDomainTrust,
  sidecarStreamStoryPerspectives,
  sidecarTranslateNewsArticle,
  sidecarUnpinFollowedStory,
} from "./api";
import { type ChatActions } from "./chat";
import { drawWordmark, fontsReady } from "./design-system/brand";
import { icon } from "./design-system/icons";
import { renderDisclosureHtml } from "./design-system/disclosure";
import { bindFaviconFallbacks, renderSiteFaviconHtml } from "./favicon";
import { t, tCount } from "./i18n";
import { shouldActivateOnClick } from "./keys";
import {
  renderArticleHtml,
  renderPerspectivesSubViewHtml,
  renderTimelineHtml,
  type ArticleDoc,
  type ArticleRef,
  type ArticleSourceBodyState,
} from "./news_article";
import {
  escapeHtml,
  formatRelativeTime,
  getResolvedTheme,
  isContentLanguageAllowed,
  isOnboardingNetworkHold,
  state,
  unlockProgressHoldsPrompt,
} from "./state";
import type { NewsFollowedStory, NewsLane, NewsStoryCluster } from "./types";
import {
  bindInlineProfileGateEvents,
  renderInlineProfileGateHtml,
} from "./profile_prompt";

export interface NewsViewActions {
  onOpenSiteUrl: (url: string, title: string, activate?: boolean) => void;
  onCompareUrls: (urls: Array<{ url: string; title: string }>) => Promise<void>;
  onAskInNewsChat: (prompt: string) => Promise<void>;
  onUnlockProfile?: (profileId: string, pin: string) => void | Promise<void>;
  onUnlockProfileKeychain?: (profileId: string) => void | Promise<void>;
  onCreateProfile?: (name: string, pin: string) => void | Promise<void>;
  onImportProfileFile?: (bundleB64: string, pin: string, localPin?: string) => void | Promise<void>;
  onOpenNewsSettings?: (targetTab?: string) => void;
  onOpenNewsHome?: () => void;
  onSendPerspectivesTopic?: (
    topic: string,
    clusterId?: string,
    followedStoryId?: string
  ) => Promise<void>;
  perspChatActions?: ChatActions;
  onRefreshShell: () => void;
}

let newsAutoWarmedThisSession = false;
const expandedStoryFamilyPills = new Set<string>();
const pendingStoryReads = new Set<string>();

export async function refreshNewsState(
  lane?: NewsLane | "topics" | "sources" | "settings",
  onProgress?: (detail: string, statusLine?: string) => void
): Promise<void> {
  const rawTarget = lane ?? state.newsActiveLane ?? "stories";
  const target = rawTarget === ("perspectives" as string) ? "stories" : rawTarget;
  onProgress?.(t("profile.detail_news_fetch"), t("profile.status_loading_news"));
  if (target === "stories") {
    const queryFilter = (state.newsStoriesFilterQuery || "").trim();
    const fetchLane = async () => {
      const [storiesRes, topicsRes, followedRes] = await Promise.all([
        sidecarFetchNewsStories("top", queryFilter, false, 30),
        sidecarFetchNewsTopics(),
        sidecarFetchFollowedStories(true),
      ]);
      state.newsStories = storiesRes.stories;
      state.newsTopics = topicsRes.topics;
      if (followedRes.ok) {
        state.newsFollowedStories = followedRes.stories;
      }
      return storiesRes.stories;
    };

    const initial = await fetchLane();
    if (initial.length === 0 && !newsAutoWarmedThisSession && !isOnboardingNetworkHold()) {
      newsAutoWarmedThisSession = true;
      onProgress?.(t("profile.detail_news_update"), t("profile.status_updating_news"));
      await sidecarRefreshNews(false, false);
      await fetchLane();
    }
  } else if (target === "tracked") {
    const res = await sidecarFetchFollowedStories(true);
    if (res.ok) {
      state.newsFollowedStories = res.stories;
    }
  } else if (target === "topics") {
    const res = await sidecarFetchNewsTopics();
    state.newsTopics = res.topics;
  } else if (target === "sources") {
    const res = await sidecarFetchNewsSources({
      q: state.newsSourcesFilterQuery,
      category: state.newsSourcesFilterCategory,
      band: state.newsSourcesFilterBand,
      conflicted: state.newsSourcesConflictedOnly,
      withRss: state.newsSourcesRssOnly,
    });
    state.newsSources = res.sources;
    state.newsCategories = res.categories;
    state.newsSourcesAsOf = res.as_of;
  } else if (target === "settings") {
    const [topicsRes, sourcesRes] = await Promise.all([
      sidecarFetchNewsTopics(),
      sidecarFetchNewsSources({
        q: state.newsSourcesFilterQuery,
        category: state.newsSourcesFilterCategory,
        band: state.newsSourcesFilterBand,
        conflicted: state.newsSourcesConflictedOnly,
        withRss: state.newsSourcesRssOnly,
      }),
    ]);
    state.newsTopics = topicsRes.topics;
    state.newsSources = sourcesRes.sources;
    state.newsCategories = sourcesRes.categories;
    state.newsSourcesAsOf = sourcesRes.as_of;
  }
}

function renderStatusBannerHtml(msg: string): string {
  const low = msg.toLowerCase();
  const variant =
    low.startsWith("error") || msg.startsWith(t("common.error_prefix"))
      ? "banner danger"
      : "banner";
  return `<div class="${variant}">${escapeHtml(msg)}</div>`;
}

function renderBandPillHtml(band: string, conf10: number): string {
  const num = Number(conf10 || 0);
  const pct = Math.max(0, Math.min(100, Math.round(num * 10)));
  const isLow = band === "low" || band === "sceptical" || band === "contested";
  const tip = `${(band || "low").toUpperCase()} · ${num.toFixed(1)}/10`;
  return `<span class="conf ${isLow ? "low" : ""}" style="--c:${pct}%" title="${escapeHtml(tip)}"><i></i>${num.toFixed(1)}</span>`;
}

export interface RenderNewsStoryCardOptions {
  inChat?: boolean;
  pinnedByCluster?: Map<string, string>;
  primaryLang?: string;
}

/** Shared news story cluster card kept for chat news answers (`inChat: true`). */
export function renderNewsStoryCardHtml(
  s: NewsStoryCluster,
  opts?: RenderNewsStoryCardOptions
): string {
  const inChat = Boolean(opts?.inChat);
  let pinnedByCluster = opts?.pinnedByCluster;
  if (!pinnedByCluster) {
    pinnedByCluster = new Map<string, string>();
    for (const fs of state.newsFollowedStories) {
      if (fs.seed_cluster_id) {
        pinnedByCluster.set(fs.seed_cluster_id, fs.story_id);
      }
    }
  }
  const primaryLang =
    opts?.primaryLang || state.contentTranslationConfig?.primary_language || "en";

  const showOrig = Boolean(state.newsStoryShowOriginal[s.cluster_id]);
  const hasClusterTr = Boolean(s.translated_headline || s.translated_summary_md);
  const dispHeadline = !showOrig && s.translated_headline ? s.translated_headline : s.headline;
  const dispSummaryMd =
    !showOrig && s.translated_summary_md ? s.translated_summary_md : s.summary_md;
  const bulletLines = dispSummaryMd
    .split("\n")
    .map((ln) => ln.replace(/^[-*•]\s+/, "").trim())
    .filter(Boolean)
    .slice(0, 3);
  const bulletsHtml =
    bulletLines.length > 0
      ? `<ul>${bulletLines.map((ln) => `<li>${escapeHtml(ln)}</li>`).join("")}</ul>`
      : "";

  const fams = s.families ?? [];
  const isExpanded = expandedStoryFamilyPills.has(s.cluster_id);
  const shownFams = isExpanded ? fams : fams.slice(0, 2);
  const hiddenFams = isExpanded ? [] : fams.slice(2);
  const famHtml = shownFams
    .map((f) => {
      const confMark = f.conflict ? " · !" : "";
      const langTag =
        f.language && !isContentLanguageAllowed(f.language) ? ` (${f.language})` : "";
      const favHtml = inChat ? renderSiteFaviconHtml(f.url, undefined, "globe") : "";
      return `<button type="button" class="chip" data-news-open-url="${escapeHtml(f.url)}" data-news-open-title="${escapeHtml(dispHeadline)}" title="${escapeHtml(t("news.trust_title", { trust: f.trust_effective.toFixed(1), category: f.category, langTag }))}">${favHtml}${escapeHtml(f.domain)} · ${f.trust_effective.toFixed(1)}${escapeHtml(confMark)}${escapeHtml(langTag)}</button>`;
    })
    .join("");
  const moreFamsTooltip = hiddenFams
    .map((f) => `${f.domain} (${f.trust_effective.toFixed(1)})`)
    .join(", ");
  const moreFamsPill =
    hiddenFams.length > 0
      ? `<button type="button" class="chip" data-news-expand-fams="${escapeHtml(s.cluster_id)}" title="${escapeHtml(moreFamsTooltip)}">+${hiddenFams.length}</button>`
      : isExpanded && fams.length > 2
        ? `<button type="button" class="chip" data-news-expand-fams="${escapeHtml(s.cluster_id)}" title="${escapeHtml(t("news.collapse_sources"))}">${escapeHtml(t("news.less"))}</button>`
        : "";

  const reasonsParts = s.brain_match_reasons ?? [];
  const reasonsHtml =
    reasonsParts.length > 0 || s.outside_usual
      ? `<div class="story-match">
          ${reasonsParts.length > 0 ? `<span>${escapeHtml(t("news.match_prefix", { reasons: reasonsParts.join(" · ") }))}</span>` : ""}
          ${s.outside_usual ? `<span class="flag">${escapeHtml(t("news.outside_usual"))}</span>` : ""}
        </div>`
      : "";

  const leadArt = s.articles?.[0];
  const leadUrl = fams[0]?.url || leadArt?.url || "";
  const artLang = leadArt?.language || s.language || "";
  const hasUnsupportedLang = Boolean(artLang && !isContentLanguageAllowed(artLang));
  const trSrc = s.translation_source_lang || artLang || "?";
  const trTgt = s.translation_target_lang || primaryLang;
  const compareUrls = fams
    .slice(0, 3)
    .map((f) => `${f.url}|||${dispHeadline}`)
    .join(";;;");

  const relAge = formatRelativeTime(String(Math.floor(s.updated_at)));
  const statusHtml = s.has_conflict
    ? `<span class="live">${escapeHtml(t("news.contested_age", { age: relAge }))}</span>`
    : `<span>${escapeHtml(t("news.fam_age", { count: s.independent_families, age: relAge }))}</span>`;
  const primaryTopic = s.topic_tags?.[0] ?? "";
  const secondActionKind: "perspectives" | "translate" | "ask" =
    fams.length >= 2
      ? "perspectives"
      : hasUnsupportedLang && leadArt && !hasClusterTr
        ? "translate"
        : inChat
          ? "perspectives"
          : "ask";

  const secondActionHtml =
    secondActionKind === "perspectives"
      ? `<button type="button" class="btn btn--ghost btn--s" data-news-open-perspectives="${escapeHtml(s.cluster_id)}">${escapeHtml(t("news.perspectives_n", { count: Math.max(1, fams.length) }))}</button>`
      : secondActionKind === "translate" && leadArt
        ? `<button type="button" class="btn btn--ghost btn--s" data-news-translate="${escapeHtml(leadArt.article_id)}">${escapeHtml(t("news.translate_arrow", { lang: artLang, target: primaryLang }))}</button>`
        : `<button type="button" class="btn btn--ghost btn--s" data-news-ask-chat="${escapeHtml(dispHeadline)}">${escapeHtml(t("news.ask_in_chat"))}</button>`;

  const menuOpen = state.newsStoryMenuId === s.cluster_id;
  const pinnedStoryId = pinnedByCluster.get(s.cluster_id) ?? "";

  const thumbHtml =
    !inChat && s.lead_image
      ? `<img class="story-thumb" src="${escapeHtml(s.lead_image)}" alt="" loading="lazy" referrerpolicy="no-referrer" />`
      : "";

  return `
    <article class="story ${thumbHtml ? "" : "no-thumb"}" data-news-cluster="${escapeHtml(s.cluster_id)}">
      ${thumbHtml}
      <div class="story-c">
        <div class="story-meta">
          ${statusHtml}
          ${primaryTopic ? `<span>${escapeHtml(primaryTopic)}</span>` : ""}
          ${s.collapsed_mirrors > 0 ? `<span>${escapeHtml(t("news.plus_wire", { count: s.collapsed_mirrors }))}</span>` : ""}
          ${
            hasClusterTr && !showOrig
              ? `<span class="badge soft">${escapeHtml(t("news.tr_pill", { src: trSrc, tgt: trTgt }))}</span>`
              : ""
          }
          ${renderBandPillHtml(s.has_conflict ? "contested" : s.band, s.confidence10)}
        </div>
        <h3 class="story-title">${escapeHtml(dispHeadline)}</h3>
        ${bulletsHtml}
        ${reasonsHtml}
        <div class="story-foot">
          <div class="pills ${isExpanded ? "expanded" : ""}">
            ${famHtml}${moreFamsPill}
          </div>
          <div class="acts">
            ${
              !inChat && leadArt
                ? `<button type="button" class="link" data-news-open-reader="${escapeHtml(leadArt.article_id)}">${escapeHtml(t("news.read_here"))}</button>`
                : ""
            }
            ${
              inChat && leadUrl
                ? `<button type="button" class="link" data-news-open-url="${escapeHtml(leadUrl)}" data-news-open-title="${escapeHtml(dispHeadline)}">${escapeHtml(t("news.open_original"))}</button>`
                : ""
            }
            ${
              inChat && leadArt
                ? `<button type="button" class="btn btn--ghost btn--s" data-news-open-reader="${escapeHtml(leadArt.article_id)}">${escapeHtml(t("news.read_here"))}</button>`
                : ""
            }
            ${
              hasClusterTr
                ? `<button type="button" class="btn btn--ghost btn--s" data-news-toggle-orig="${escapeHtml(s.cluster_id)}">${escapeHtml(
                    showOrig
                      ? t("news.tr_show_tr", { src: trSrc, tgt: trTgt })
                      : t("news.tr_show_orig", { src: trSrc })
                  )}</button>`
                : ""
            }
            ${secondActionHtml}
            <button
              type="button"
              class="btn btn--ghost btn--s ${pinnedStoryId ? "on" : ""}"
              data-news-pin-story="${escapeHtml(s.cluster_id)}"
              data-news-pinned-id="${escapeHtml(pinnedStoryId)}"
            >${icon("pin", "ico-sm")}<span>${escapeHtml(
                pinnedStoryId ? t("news.pinned_story") : t("news.pin_story")
              )}</span></button>
            <button type="button" class="btn btn--ghost btn--s" data-news-save-brain="${escapeHtml(s.cluster_id)}">${escapeHtml(t("common.save"))}</button>
            <div class="story-more-anchor">
              <button
                type="button"
                class="ibtn"
                data-news-story-menu="${escapeHtml(s.cluster_id)}"
                title="${escapeHtml(t("news.more_actions"))}"
                aria-expanded="${menuOpen ? "true" : "false"}"
              >${icon("more", "ico-sm")}</button>
              ${
                menuOpen
                  ? `<div class="menu story-more-menu" role="menu">
                      ${
                        fams.length >= 2
                          ? `<button type="button" class="menu-item" data-news-compare-urls="${escapeHtml(compareUrls)}">${icon("compare", "ico-sm")}<span>${escapeHtml(t("news.compare_n", { count: Math.min(3, fams.length) }))}</span></button>`
                          : ""
                      }
                      ${
                        hasUnsupportedLang && leadArt && secondActionKind !== "translate"
                          ? `<button type="button" class="menu-item" data-news-translate="${escapeHtml(leadArt.article_id)}">${icon("translate", "ico-sm")}<span>${escapeHtml(t("news.translate_arrow", { lang: artLang, target: primaryLang }))}</span></button>`
                          : ""
                      }
                      ${
                        secondActionKind !== "ask"
                          ? `<button type="button" class="menu-item" data-news-ask-chat="${escapeHtml(s.headline)}">${icon("chat", "ico-sm")}<span>${escapeHtml(t("news.ask_in_chat"))}</span></button>`
                          : ""
                      }
                      <button type="button" class="menu-item danger" data-news-hide-cluster="${escapeHtml(s.cluster_id)}">${icon("trash", "ico-sm")}<span>${escapeHtml(t("news.hide"))}</span></button>
                    </div>`
                  : ""
              }
            </div>
          </div>
        </div>
      </div>
    </article>
  `;
}

function cleanClusterSummaryLine(raw: string): string {
  return raw
    .replace(/^#{1,6}\s+/, "")
    .replace(/^[-*•]\s+/, "")
    .replace(/\*\*/g, "")
    .replace(/\[(\d+(?:\s*,\s*\d+)*)\]/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

function extractClusterProseSummary(s: NewsStoryCluster, showOrig: boolean): string {
  const rawMd = !showOrig && s.translated_summary_md ? s.translated_summary_md : s.summary_md;
  const cleanedLines = String(rawMd || "")
    .split("\n")
    .map(cleanClusterSummaryLine)
    .filter(Boolean);
  if (cleanedLines.length > 0) {
    return cleanedLines.slice(0, 3).join(" ");
  }
  const lead = s.articles?.[0];
  const snip = cleanClusterSummaryLine(
    String((!showOrig && lead?.translated_text ? lead.translated_text : lead?.snippet) || "")
  );
  if (!snip) return "";
  const sentences = snip.split(/(?<=[.!?])\s+/).filter(Boolean);
  return sentences.slice(0, 2).join(" ");
}

function extractClusterDek(s: NewsStoryCluster, showOrig: boolean): string {
  const summary = extractClusterProseSummary(s, showOrig);
  if (!summary) return "";
  const first = summary.split(/(?<=[.!?])\s+/)[0] || summary;
  return first.length > 140 ? `${first.slice(0, 137)}...` : first;
}

function formatQuietDomainsSummary(domains: readonly string[]): string {
  const clean: string[] = [];
  for (const raw of domains) {
    const d = String(raw || "").trim();
    if (d && !clean.includes(d)) clean.push(d);
  }
  if (clean.length === 0) return "";
  if (clean.length <= 2) return clean.join(" · ");
  return `${clean[0]} · ${clean[1]} · +${clean.length - 2}`;
}

function buildSourceBodyMapForRefs(refs: readonly ArticleRef[]): Record<string, ArticleSourceBodyState> {
  const primaryLang = state.contentTranslationConfig?.primary_language || "en";
  const allClusterArts = state.newsStories.flatMap((s) => s.articles ?? []);
  const allUpdates = state.newsFollowedStories.flatMap((fs) => fs.updates ?? []);
  const map: Record<string, ArticleSourceBodyState> = {};

  for (const ref of refs) {
    const aid = String(ref.article_id || "").trim();
    const url = String(ref.url || "").trim();
    const art = aid
      ? allClusterArts.find((a) => a.article_id === aid)
      : url
        ? allClusterArts.find((a) => a.url === url)
        : undefined;
    if (art) {
      const hasTr = Boolean(art.translated_text || art.snippet_tr);
      const rawBody = (art.body_text || art.snippet || "").trim();
      map[ref.id] = {
        text: hasTr ? (art.translated_text || art.snippet_tr || rawBody) : rawBody,
        translated: hasTr,
        lang: art.language,
        primaryLang,
      };
      continue;
    }
    const upd = aid
      ? allUpdates.find((u) => u.article_id === aid)
      : url
        ? allUpdates.find((u) => u.url === url)
        : undefined;
    if (upd) {
      const hasTr = Boolean(upd.translated_text || upd.snippet_tr);
      const rawBody = (upd.body_text || upd.snippet || "").trim();
      map[ref.id] = {
        text: hasTr ? (upd.translated_text || upd.snippet_tr || rawBody) : rawBody,
        translated: hasTr,
        lang: upd.language,
        primaryLang,
      };
    }
  }
  return map;
}

function renderArticleSkeletonHtml(): string {
  return `
    <div class="art-skeleton" aria-busy="true">
      <div class="art-skel-label">${escapeHtml(t("news.writing_full_story"))}</div>
      <div class="art-skel-line"></div>
      <div class="art-skel-line"></div>
      <div class="art-skel-line short"></div>
    </div>
  `;
}

function renderPerspectivesSubViewHostHtml(key: string, includeSources: boolean): string {
  const cache = state.newsPerspectivesCache[key];
  let innerHtml = "";
  if (cache?.error) {
    innerHtml = `
      <div class="art-persp-err">
        <span>${escapeHtml(cache.error)}</span>
        <button type="button" class="btn btn--s" data-news-retry-persp="${escapeHtml(key)}">${escapeHtml(t("common.retry"))}</button>
      </div>
    `;
  } else if (cache?.data) {
    const refs = cache.data.refs ?? [];
    innerHtml = renderPerspectivesSubViewHtml(cache.data, {
      sourcesExpanded: Boolean(state.newsSourcesExpanded[key]),
      expandedSourceIds: state.newsExpandedSourceIds[key],
      sourceBodies: buildSourceBodyMapForRefs(refs),
      instanceId: `p-${key}`,
      includeSources,
    });
  } else {
    innerHtml = `
      <div class="art-persp-head">
        <span class="art-eyebrow">${escapeHtml(t("top.news_perspectives"))}</span>
        <p class="art-persp-status">${escapeHtml(cache?.status || t("news.perspectives_subview_loading"))}</p>
      </div>
      <div class="art-skeleton" aria-busy="true">
        <div class="art-skel-line"></div>
        <div class="art-skel-line"></div>
        <div class="art-skel-line short"></div>
      </div>
    `;
  }
  return `<div class="art-persp-host" data-art-persp-panel="${escapeHtml(key)}">${innerHtml}</div>`;
}

export function triggerLoadStoryPerspectives(key: string, force = false): void {
  if (!key) return;
  const existing = state.newsPerspectivesCache[key];
  if (!force && (existing?.loading || existing?.data)) {
    return;
  }
  const clusterId = key.startsWith("c:") ? key.slice(2) : undefined;
  const storyId = key.startsWith("s:") ? key.slice(2) : undefined;
  if (!clusterId && !storyId) return;

  state.newsPerspectivesCache[key] = {
    ...existing,
    loading: true,
    error: undefined,
    status: t("news.perspectives_subview_loading"),
  };

  const reRenderIfVisible = () => {
    const viewport = document.getElementById("region-viewport");
    if (
      viewport &&
      (state.activeTabId === "news-lane:stories" || state.activeTabId === "news-lane:tracked")
    ) {
      renderNewsLaneView(viewport, getActiveNewsActionsFallback());
    }
  };

  void (async () => {
    const res = await sidecarStreamStoryPerspectives(
      { clusterId, storyId, force },
      {
        onStatus: (status) => {
          const cur = state.newsPerspectivesCache[key];
          if (cur?.loading) {
            state.newsPerspectivesCache[key] = { ...cur, status };
            reRenderIfVisible();
          }
        },
      }
    );
    state.newsPerspectivesCache[key] =
      res.ok && res.perspectives
        ? { loading: false, data: res.perspectives }
        : { loading: false, error: res.error || t("news.persp_failed") };
    reRenderIfVisible();
  })();
}

function renderLoadedArticleViewHtml(
  key: string,
  doc: ArticleDoc,
  eyebrowText: string
): string {
  const mode = state.newsArticleViewMode[key] === "timeline" ? "timeline" : "article";
  const sourcesExpanded = Boolean(state.newsSourcesExpanded[key]);
  const expandedSourceIds = state.newsExpandedSourceIds[key];
  const sourceBodies = buildSourceBodyMapForRefs(doc.refs ?? []);

  const toolbarHtml = `
    <div class="art-acc-toolbar">
      <div class="seg art-mode-seg" role="tablist" aria-label="${escapeHtml(t("news.art_mode_article"))}">
        <button type="button" class="btn btn--ghost btn--s ${mode === "article" ? "is-active" : ""}" role="tab" aria-selected="${mode === "article" ? "true" : "false"}" data-art-view-key="${escapeHtml(key)}" data-art-mode="article">${escapeHtml(t("news.art_mode_article"))}</button>
        <button type="button" class="btn btn--ghost btn--s ${mode === "timeline" ? "is-active" : ""}" role="tab" aria-selected="${mode === "timeline" ? "true" : "false"}" data-art-view-key="${escapeHtml(key)}" data-art-mode="timeline">${escapeHtml(t("news.art_mode_timeline"))}</button>
      </div>
    </div>
  `;
  const renderOpts = {
    eyebrow: eyebrowText,
    sourcesExpanded,
    expandedSourceIds,
    sourceBodies,
    instanceId: key,
  };
  const body =
    mode === "timeline"
      ? renderTimelineHtml(doc, renderOpts)
      : renderArticleHtml(doc, renderOpts);

  return `<div class="art-instance" data-art-key="${escapeHtml(key)}">${toolbarHtml}${body}</div>`;
}

function triggerLoadClusterArticle(cid: string, force = false): void {
  if (!cid) return;
  if (!force && (state.newsClusterArticles[cid]?.loading || state.newsClusterArticles[cid]?.article)) {
    return;
  }
  state.newsClusterArticles[cid] = {
    ...state.newsClusterArticles[cid],
    loading: true,
    error: undefined,
  };
  void (async () => {
    const res = force
      ? await sidecarRefreshStoryArticle({ clusterId: cid })
      : await sidecarFetchStoryArticle({ clusterId: cid });
    state.newsClusterArticles[cid] =
      res.ok && res.article
        ? { loading: false, article: res.article, cached: res.cached, stale: res.stale }
        : { loading: false, error: res.error || t("main.err_news_query") };
    const viewport = document.getElementById("region-viewport");
    if (viewport && state.activeTabId === "news-lane:stories") {
      renderNewsLaneView(viewport, getActiveNewsActionsFallback());
    }
  })();
}

function triggerLoadFollowedArticle(sid: string, force = false): void {
  if (!sid) return;
  if (!force && (state.newsFollowedArticles[sid]?.loading || state.newsFollowedArticles[sid]?.article)) {
    return;
  }
  state.newsFollowedArticles[sid] = {
    ...state.newsFollowedArticles[sid],
    loading: true,
    error: undefined,
  };
  void (async () => {
    const res = force
      ? await sidecarRefreshStoryArticle({ storyId: sid })
      : await sidecarFetchStoryArticle({ storyId: sid });
    state.newsFollowedArticles[sid] =
      res.ok && res.article
        ? { loading: false, article: res.article, cached: res.cached, stale: res.stale }
        : { loading: false, error: res.error || t("main.err_news_query") };
    if (res.ok) {
      const target = state.newsFollowedStories.find((s) => s.story_id === sid);
      if (target) target.unread_updates = 0;
    }
    const viewport = document.getElementById("region-viewport");
    if (viewport && state.activeTabId === "news-lane:tracked") {
      renderNewsLaneView(viewport, getActiveNewsActionsFallback());
    }
  })();
}

let lastBoundNewsActions: NewsViewActions | null = null;
function getActiveNewsActionsFallback(): NewsViewActions {
  return (
    lastBoundNewsActions ?? {
      onOpenSiteUrl: () => {},
      onCompareUrls: async () => {},
      onAskInNewsChat: async () => {},
      onRefreshShell: () => {},
    }
  );
}

function renderTopStoriesAccordionHtml(stories: NewsStoryCluster[]): string {
  if (stories.length === 0) {
    return `
      <div class="card">
        <div class="card-h">
          <b>${escapeHtml(t("news.empty_title"))}</b>
        </div>
        <div class="muted">
          ${escapeHtml(t("news.empty_hint"))}
        </div>
      </div>
    `;
  }

  const pinnedByCluster = new Map<string, string>();
  for (const fs of state.newsFollowedStories) {
    if (fs.seed_cluster_id) {
      pinnedByCluster.set(fs.seed_cluster_id, fs.story_id);
    }
  }

  return `<div class="art-acc-list" role="region" aria-label="${escapeHtml(t("top.news_stories"))}">${stories
    .map((s) => {
      const cid = s.cluster_id;
      const key = `c:${cid}`;
      const isOpen = state.newsExpandedClusterIds.has(cid);
      const showOrig = Boolean(state.newsStoryShowOriginal[cid]);
      const dispHeadline = !showOrig && s.translated_headline ? s.translated_headline : s.headline;
      const dekText = extractClusterDek(s, showOrig);
      const relAge = formatRelativeTime(String(Math.floor(s.updated_at)));
      const srcList = (s.articles && s.articles.length > 0 ? s.articles.map((a) => a.domain) : (s.families ?? []).map((f) => f.domain));
      const srcCount = Math.max(srcList.length, (s.families ?? []).length, 1);
      const metaText = `${tCount("news.art_sources_n", srcCount)} · ${relAge}`;
      const quietSrcs = formatQuietDomainsSummary(srcList);
      const pinnedStoryId = pinnedByCluster.get(cid) ?? "";
      const safeCid = cid.replace(/[^a-zA-Z0-9_-]/g, "_");
      const bodyId = `news-top-body-${safeCid}`;
      const headId = `news-top-head-${safeCid}`;

      const showArticle = Boolean(state.newsClusterShowArticle[cid]);
      const cache = state.newsClusterArticles[cid];
      const perspOpen = state.newsPerspectivesOpenKey === key;
      const menuOpen = state.newsStoryMenuId === key;

      let expandedContentHtml = "";
      if (isOpen) {
        if (showArticle) {
          if (cache?.loading) {
            expandedContentHtml = renderArticleSkeletonHtml();
          } else if (cache?.error) {
            expandedContentHtml = `
              <div class="art-error-row">
                <span>${escapeHtml(cache.error)}</span>
                <button type="button" class="btn btn--s" data-news-retry-cluster="${escapeHtml(cid)}">${escapeHtml(t("common.retry"))}</button>
              </div>
            `;
          } else if (cache?.article) {
            const countLabel = tCount("news.art_sources_n", Math.max(srcCount, cache.article.refs.length));
            expandedContentHtml = renderLoadedArticleViewHtml(
              key,
              cache.article,
              t("news.cluster_article_eyebrow", { sourcesLabel: countLabel })
            );
          } else {
            expandedContentHtml = renderArticleSkeletonHtml();
          }
        } else {
          const summaryText = extractClusterProseSummary(s, showOrig);
          expandedContentHtml = summaryText
            ? `<p class="art-acc-summary">${escapeHtml(summaryText)}</p>`
            : "";
        }
      }

      const menuItemsHtml = [
        showArticle
          ? `<button type="button" class="menu-item" data-news-refresh-article-cluster="${escapeHtml(cid)}">${icon("reload", "ico-sm")}<span>${escapeHtml(t("news.refresh_article"))}</span></button>`
          : "",
        showArticle
          ? `<button type="button" class="menu-item" data-art-open-all-key="${escapeHtml(key)}">${icon("external", "ico-sm")}<span>${escapeHtml(t("news.open_all_sources"))}</span></button>`
          : "",
        showArticle
          ? `<button type="button" class="menu-item" data-news-show-summary="${escapeHtml(cid)}">${escapeHtml(t("news.show_summary"))}</button>`
          : "",
        `<button type="button" class="menu-item" data-news-save-brain="${escapeHtml(cid)}">${escapeHtml(t("common.save"))}</button>`,
        `<button type="button" class="menu-item" data-news-ask-chat="${escapeHtml(s.headline)}">${icon("chat", "ico-sm")}<span>${escapeHtml(t("news.ask_in_chat"))}</span></button>`,
        `<button type="button" class="menu-item danger" data-news-hide-cluster="${escapeHtml(cid)}">${icon("trash", "ico-sm")}<span>${escapeHtml(t("news.hide"))}</span></button>`,
      ]
        .filter(Boolean)
        .join("");

      const footHtml = isOpen
        ? `
          <div class="art-acc-foot">
            <div class="art-acc-foot-acts">
              ${
                !showArticle
                  ? `<button type="button" class="btn btn--primary btn--s" data-news-read-full="${escapeHtml(cid)}">${escapeHtml(t("news.read_full_story"))}</button>`
                  : ""
              }
              <button type="button" class="btn ${showArticle ? "btn--primary" : "btn--ghost"} btn--s" data-art-open-persp="${escapeHtml(key)}" aria-expanded="${perspOpen ? "true" : "false"}">${escapeHtml(
                perspOpen ? t("news.hide_perspectives") : t("news.see_perspectives")
              )}</button>
              <button
                type="button"
                class="btn btn--ghost btn--s ${pinnedStoryId ? "on" : ""}"
                data-news-pin-story="${escapeHtml(cid)}"
                data-news-pinned-id="${escapeHtml(pinnedStoryId)}"
              >${icon("pin", "ico-sm")}<span>${escapeHtml(
                pinnedStoryId ? t("news.pinned_story") : t("news.pin_story")
              )}</span></button>
              <div class="art-acc-menu-anchor">
                <button
                  type="button"
                  class="ibtn ibtn--s"
                  data-news-story-menu="${escapeHtml(key)}"
                  title="${escapeHtml(t("news.more_actions"))}"
                  aria-expanded="${menuOpen ? "true" : "false"}"
                >${icon("more", "ico-sm")}</button>
                ${menuOpen ? `<div class="menu art-acc-menu" role="menu">${menuItemsHtml}</div>` : ""}
              </div>
            </div>
            ${!showArticle && quietSrcs ? `<span class="art-acc-srcs">${escapeHtml(quietSrcs)}</span>` : ""}
          </div>
          ${perspOpen ? renderPerspectivesSubViewHostHtml(key, !showArticle) : ""}
        `
        : "";

      return `
        <article class="art-acc-item" data-open="${isOpen ? "true" : "false"}" data-news-cluster="${escapeHtml(cid)}">
          <button
            type="button"
            class="art-acc-head"
            id="${escapeHtml(headId)}"
            aria-expanded="${isOpen ? "true" : "false"}"
            aria-controls="${escapeHtml(bodyId)}"
            data-news-top-toggle="${escapeHtml(cid)}"
          >
            <span class="art-acc-head-main">
              <span class="art-acc-title">${escapeHtml(dispHeadline)}</span>
              ${dekText ? `<span class="art-acc-dek">${escapeHtml(dekText)}</span>` : ""}
            </span>
            <span class="art-acc-meta">${escapeHtml(metaText)}</span>
          </button>
          <div class="art-acc-body" id="${escapeHtml(bodyId)}" data-art-key="${escapeHtml(key)}"${isOpen ? "" : " hidden"}>
            ${expandedContentHtml}
            ${footHtml}
          </div>
        </article>
      `;
    })
    .join("")}</div>`;
}

function renderTrackedStoriesLaneHtml(): string {
  const stories: NewsFollowedStory[] = state.newsFollowedStories;
  if (stories.length === 0) {
    return `
      <div class="card inset">
        <div class="card-h">
          <b>${escapeHtml(t("news.story_empty_title"))}</b>
          <button type="button" class="btn btn--primary btn--s" data-news-goto-top="1">${escapeHtml(t("news.story_goto_top"))}</button>
        </div>
        <div class="settings-card-note">${escapeHtml(t("news.story_empty_sub"))}</div>
      </div>
    `;
  }

  return `<div class="art-acc-list" role="region" aria-label="${escapeHtml(t("top.news_tracked"))}">${stories
    .map((st) => {
      const sid = st.story_id;
      const key = `s:${sid}`;
      const isOpen = state.newsExpandedStoryIds.has(sid);
      const relAge = formatRelativeTime(String(Math.floor(st.updated_at || st.created_at)));
      const updatesLabel = tCount("news.story_updates_n", st.update_count || st.updates.length || 1);
      const metaText = t("news.pinned_meta", { updatesLabel, age: relAge });
      const safeSid = sid.replace(/[^a-zA-Z0-9_-]/g, "_");
      const bodyId = `news-pin-body-${safeSid}`;
      const headId = `news-pin-head-${safeSid}`;
      const unreadBadge =
        st.unread_updates > 0
          ? `<span class="badge accent">${escapeHtml(tCount("news.story_unread_n", st.unread_updates))}</span>`
          : "";

      const cache = state.newsFollowedArticles[sid];
      const perspOpen = state.newsPerspectivesOpenKey === key;
      const menuOpen = state.newsStoryMenuId === key;

      let expandedContentHtml = "";
      if (isOpen) {
        if (cache?.loading || (!cache?.article && !cache?.error)) {
          expandedContentHtml = renderArticleSkeletonHtml();
        } else if (cache?.error) {
          expandedContentHtml = `
            <div class="art-error-row">
              <span>${escapeHtml(cache.error)}</span>
              <button type="button" class="btn btn--s" data-news-retry-story="${escapeHtml(sid)}">${escapeHtml(t("common.retry"))}</button>
            </div>
          `;
        } else if (cache?.article) {
          const srcCountLabel = tCount("news.art_sources_n", Math.max(1, cache.article.refs.length));
          expandedContentHtml = renderLoadedArticleViewHtml(
            key,
            cache.article,
            t("news.pinned_article_eyebrow", { sourcesLabel: srcCountLabel })
          );
        }
      }

      const menuItemsHtml = `
        <button type="button" class="menu-item" data-news-refresh-article-story="${escapeHtml(sid)}">${icon("reload", "ico-sm")}<span>${escapeHtml(t("news.refresh_article"))}</span></button>
        <button type="button" class="menu-item" data-art-open-all-key="${escapeHtml(key)}">${icon("external", "ico-sm")}<span>${escapeHtml(t("news.open_all_sources"))}</span></button>
      `;

      const footHtml = isOpen
        ? `
          <div class="art-acc-foot">
            <div class="art-acc-foot-acts">
              <button type="button" class="btn btn--primary btn--s" data-art-open-persp="${escapeHtml(key)}" aria-expanded="${perspOpen ? "true" : "false"}">${escapeHtml(
                perspOpen ? t("news.hide_perspectives") : t("news.see_perspectives")
              )}</button>
              <button type="button" class="btn btn--ghost btn--s" data-tracked-unpin="${escapeHtml(sid)}">${icon("pin", "ico-sm")}<span>${escapeHtml(t("news.unpin_story"))}</span></button>
              <div class="art-acc-menu-anchor">
                <button
                  type="button"
                  class="ibtn ibtn--s"
                  data-news-story-menu="${escapeHtml(key)}"
                  title="${escapeHtml(t("news.more_actions"))}"
                  aria-expanded="${menuOpen ? "true" : "false"}"
                >${icon("more", "ico-sm")}</button>
                ${menuOpen ? `<div class="menu art-acc-menu" role="menu">${menuItemsHtml}</div>` : ""}
              </div>
            </div>
          </div>
          ${perspOpen ? renderPerspectivesSubViewHostHtml(key, !cache?.article) : ""}
        `
        : "";

      return `
        <article class="art-acc-item" data-open="${isOpen ? "true" : "false"}" data-tracked-story-id="${escapeHtml(sid)}">
          <button
            type="button"
            class="art-acc-head"
            id="${escapeHtml(headId)}"
            aria-expanded="${isOpen ? "true" : "false"}"
            aria-controls="${escapeHtml(bodyId)}"
            data-news-tracked-toggle="${escapeHtml(sid)}"
          >
            <span class="art-acc-head-main">
              <span class="art-acc-title">${escapeHtml(st.title)}</span>
            </span>
            <span class="art-acc-meta">${unreadBadge}<span>${escapeHtml(metaText)}</span></span>
          </button>
          <div class="art-acc-body" id="${escapeHtml(bodyId)}" data-art-key="${escapeHtml(key)}"${isOpen ? "" : " hidden"}>
            ${expandedContentHtml}
            ${footHtml}
          </div>
        </article>
      `;
    })
    .join("")}</div>`;
}

function renderTopicsLaneHtml(): string {
  const topics = state.newsTopics;
  const queryTextForTopic = (tp: (typeof topics)[number]): string => {
    const nameLow = tp.name.trim().toLowerCase();
    const extraKws = (tp.keywords ?? [])
      .map((k) => String(k || "").trim())
      .filter((k) => k && !nameLow.includes(k.toLowerCase()))
      .slice(0, 2);
    const subj = extraKws.length > 0 ? `${tp.name} ${extraKws.join(" ")}` : tp.name;
    return t("news.latest_news_query", { name: subj });
  };
  return `
    <div class="card">
      <div class="card-h">
        <b>${escapeHtml(t("news.tracked_topics_title"))}</b>
        ${
          topics.length > 0
            ? `<button id="news-match-topic-feeds-btn" type="button" class="btn btn--ghost btn--s">${icon("reload", "ico-sm")}<span>${escapeHtml(t("news.match_topic_feeds_btn"))}</span></button>`
            : ""
        }
        <span class="end muted">${escapeHtml(t("news.topics_scrubber_note"))}</span>
      </div>
      <div class="form-row">
        <input id="news-topic-name-input" class="input" placeholder="${escapeHtml(t("news.topic_name_placeholder"))}" />
        <input id="news-topic-kw-input" class="input" placeholder="${escapeHtml(t("news.topic_kw_placeholder"))}" />
        <button id="news-topic-add-btn" type="button" class="btn btn--primary">${icon("plus", "ico-sm")}<span>${escapeHtml(t("news.track_topic"))}</span></button>
      </div>
    </div>
    ${
      topics.length === 0
        ? `<div class="card"><span class="muted">${escapeHtml(t("news.no_topics"))}</span></div>`
        : `<div class="card news-card-list">
            ${topics
              .map(
                (tp) => `
              <div class="source-row">
                <div class="source-row-top">
                  <span class="t">
                    <b>${escapeHtml(tp.name)}</b>
                    ${tp.suppressed ? ` <span class="flag">${escapeHtml(t("news.suppressed"))}</span>` : ""}
                    ${tp.badge_unread ? ` <span class="badge">${escapeHtml(t("news.watch_badge"))}</span>` : ""}
                  </span>
                  <button type="button" class="btn btn--ghost btn--s" data-news-ask-chat="${escapeHtml(queryTextForTopic(tp))}">${escapeHtml(t("news.query_now"))}</button>
                  <button type="button" class="btn btn--ghost btn--s" data-news-topic-del="${escapeHtml(tp.topic_id)}">${escapeHtml(t("news.remove"))}</button>
                </div>
                <div class="source-row-meta">
                  ${escapeHtml(t("news.topic_meta", {
                    keywords: tp.keywords.join(", ") || tp.name,
                    checked: tp.last_checked_at > 0
                      ? formatRelativeTime(String(Math.floor(tp.last_checked_at)))
                      : t("common.pending"),
                  }))}
                </div>
              </div>`
              )
              .join("")}
          </div>`
    }
  `;
}

function renderSourcesLaneHtml(): string {
  const cats = state.newsCategories ?? [];
  const allSrcs = state.newsSources ?? [];
  const srcs = state.newsSourcesEligibleOnly
    ? allSrcs.filter((s) => s.feed_eligible !== false || (s.feeds?.length ?? 0) > 0)
    : allSrcs;
  const shownFeedCount = srcs.reduce((acc, s) => acc + (s.feeds?.length ?? 0), 0);

  return `
    <div class="card">
      <div class="card-h">
        <b>${escapeHtml(t("news.trust_registry_title"))}</b>
        <span class="badge soft">${srcs.length}</span>
        <span class="muted">${escapeHtml(t("news.as_of", { date: state.newsSourcesAsOf || "2026-10-09" }))}</span>
        <span class="end muted">${escapeHtml(t("news.trust_cap_note"))}</span>
      </div>
      <div class="form-row">
        <div class="input-wrap">
          ${icon("search", "ico-sm")}
          <input id="news-src-search-input" class="input" value="${escapeHtml(state.newsSourcesFilterQuery)}" placeholder="${escapeHtml(t("news.filter_sources_placeholder"))}" />
        </div>
        <select id="news-src-cat-select" class="select">
          <option value="">${escapeHtml(t("news.all_categories", { count: cats.length }))}</option>
          ${cats
            .map(
              (c) =>
                `<option value="${escapeHtml(c.id)}" ${state.newsSourcesFilterCategory === c.id ? "selected" : ""}>${escapeHtml(c.id)} (${c.score ?? "-"})</option>`
            )
            .join("")}
        </select>
        <select id="news-src-band-select" class="select">
          <option value="">${escapeHtml(t("news.all_bands"))}</option>
          <option value="high" ${state.newsSourcesFilterBand === "high" ? "selected" : ""}>${escapeHtml(t("news.band_high"))}</option>
          <option value="good" ${state.newsSourcesFilterBand === "good" ? "selected" : ""}>${escapeHtml(t("news.band_good"))}</option>
          <option value="low" ${state.newsSourcesFilterBand === "low" ? "selected" : ""}>${escapeHtml(t("news.band_low"))}</option>
          <option value="sceptical" ${state.newsSourcesFilterBand === "sceptical" ? "selected" : ""}>${escapeHtml(t("news.band_sceptical"))}</option>
          <option value="unscored" ${state.newsSourcesFilterBand === "unscored" ? "selected" : ""}>${escapeHtml(t("news.band_unscored"))}</option>
        </select>
        <div class="news-src-checks">
          <label><input type="checkbox" id="news-src-rss-chk" ${state.newsSourcesRssOnly ? "checked" : ""} /> ${escapeHtml(t("news.with_rss"))}</label>
          <label><input type="checkbox" id="news-src-eligible-chk" ${state.newsSourcesEligibleOnly ? "checked" : ""} /> ${escapeHtml(t("news.eligible_only"))}</label>
          <label><input type="checkbox" id="news-src-conf-chk" ${state.newsSourcesConflictedOnly ? "checked" : ""} /> ${escapeHtml(t("news.conflicts"))}</label>
        </div>
      </div>
      <div class="form-row">
        <input id="news-add-feed-url" class="input" placeholder="${escapeHtml(t("news.add_feed_placeholder"))}" />
        <input id="news-add-feed-title" class="input" placeholder="${escapeHtml(t("news.optional_label"))}" />
        <button id="news-add-feed-btn" type="button" class="btn">${icon("plus", "ico-sm")}<span>${escapeHtml(t("news.add_feed_btn"))}</span></button>
        <button id="news-capture-interests-btn" type="button" class="btn btn--ghost btn--s">${icon("reload", "ico-sm")}<span>${escapeHtml(t("news.capture_interests_btn"))}</span></button>
        ${
          shownFeedCount > 0
            ? `<button id="news-sync-shown-btn" type="button" class="btn btn--ghost btn--s">${escapeHtml(t("news.sync_shown_btn"))}</button>
               <button id="news-pause-shown-btn" type="button" class="btn btn--ghost btn--s">${escapeHtml(t("news.pause_shown_btn"))}</button>`
            : ""
        }
      </div>
    </div>

    <div class="table-wrap">
      <table class="table">
        <thead>
          <tr>
            <th>${escapeHtml(t("news.col_domain_feeds"))}</th>
            <th>${escapeHtml(t("news.col_category"))}</th>
            <th class="num">${escapeHtml(t("news.col_system"))}</th>
            <th>${escapeHtml(t("news.col_personal_trust"))}</th>
            <th class="num">${escapeHtml(t("news.col_effective"))}</th>
          </tr>
        </thead>
        <tbody>
          ${
            srcs.length === 0
              ? `<tr><td colspan="5" class="muted">${escapeHtml(t("news.no_sources_matched"))}</td></tr>`
              : srcs
                  .map((d) => {
                    const personalVal = d.personal ?? d.system;
                    const confBadge = d.conflict
                      ? ` <span class="badge soft" title="${escapeHtml(t("news.conflict_title"))}">${escapeHtml(t("news.conflict_badge"))}</span>`
                      : "";
                    const rubricTag = d.rubric ? ` · rubric: ${d.rubric}` : "";
                    const feedsHtml = (d.feeds ?? [])
                      .map((f) => {
                        const topicHint = (f.topic_tags ?? []).join(", ");
                        const badgeText = !f.enabled
                          ? f.user_paused
                            ? t("common.paused")
                            : t("news.available")
                          : f.last_fetched_at > 0
                            ? t("news.synced_age", { age: formatRelativeTime(String(Math.floor(f.last_fetched_at))) })
                            : t("common.pending");
                        const autoBadge =
                          f.source_origin === "dynamic" && topicHint
                            ? `<span class="badge soft" title="${escapeHtml(topicHint)}">${escapeHtml(t("news.auto_captured_badge"))}</span>`
                            : "";
                        return `
                      <div class="news-src-rss-row"${topicHint ? ` title="${escapeHtml(topicHint)}"` : ""}>
                        <span class="truncate">RSS (${escapeHtml(f.language)}): ${escapeHtml(f.feed_url)}</span>
                        ${autoBadge}
                        <span class="badge ${f.enabled && f.last_fetched_at > 0 ? "good" : "soft"}">${escapeHtml(badgeText)}</span>
                        <button type="button" class="btn btn--ghost btn--s" data-news-toggle-feed="${escapeHtml(f.feed_id)}" data-enabled="${f.enabled ? "0" : "1"}">${escapeHtml(f.enabled ? t("news.pause") : t("news.sync"))}</button>
                      </div>`;
                      })
                      .join("");
                    return `
                      <tr>
                        <td>
                          <div><b>${escapeHtml(d.domain)}</b></div>
                          <div class="muted">${escapeHtml(t("news.family_line", { family: d.family, rubric: rubricTag }))}</div>
                          ${feedsHtml}
                        </td>
                        <td>${escapeHtml(d.category || "unscored")}</td>
                        <td class="num" title="${escapeHtml(d.why || t("news.system_rubric"))}">${d.system.toFixed(1)}</td>
                        <td>
                          <div class="slider-row">
                            <input class="slider" type="range" min="0" max="10" step="0.5" value="${personalVal}" data-news-src-slider="${escapeHtml(d.domain)}" />
                            <span class="slider-val" data-news-src-slider-val="${escapeHtml(d.domain)}">${personalVal.toFixed(1)}</span>
                            ${
                              d.personal !== null
                                ? `<button type="button" class="btn btn--ghost btn--s" data-news-src-reset="${escapeHtml(d.domain)}">${escapeHtml(t("common.reset"))}</button>`
                                : ""
                            }
                          </div>
                        </td>
                        <td class="num">
                          <span>${d.effective.toFixed(2)}/10 · ${escapeHtml(d.band)}</span>${confBadge}
                        </td>
                      </tr>`;
                  })
                  .join("")
          }
        </tbody>
      </table>
    </div>
  `;
}

function getNewsLaneSubtitle(lane: NewsLane): string {
  switch (lane) {
    case "stories":
      return t("news.sub_stories");
    case "tracked":
      return t("news.sub_tracked");
  }
}

export function paintNewsWordmark(): void {
  const cv = document.getElementById("news-wordmark-canvas") as HTMLCanvasElement | null;
  if (!cv) return;
  const draw = () => {
    const live = document.getElementById("news-wordmark-canvas") as HTMLCanvasElement | null;
    if (live) {
      drawWordmark(live, { height: 24, theme: getResolvedTheme(), variant: "backdrop" });
    }
  };
  if (typeof document !== "undefined" && document.fonts?.check("700 16px Besley")) {
    draw();
  } else {
    void fontsReady().then(draw);
  }
}

export function renderNewsLaneView(
  container: HTMLElement,
  actions: NewsViewActions
): void {
  lastBoundNewsActions = actions;
  const prof = state.knowledge.profile;
  const isUnlocked = Boolean(prof?.unlocked && prof?.active_profile) && !unlockProgressHoldsPrompt();
  const hasProfiles = (prof?.profiles.length ?? 0) > 0;
  if (!isUnlocked || !hasProfiles) {
    container.innerHTML = `
      <div class="news-view">
        ${renderInlineProfileGateHtml({
          iconName: "news",
          subtitle: t("news.locked_subtitle"),
        })}
      </div>
    `;
    bindInlineProfileGateEvents(container, {
      onUnlockProfile: actions.onUnlockProfile,
      onUnlockProfileKeychain: actions.onUnlockProfileKeychain,
      onCreateProfile: actions.onCreateProfile,
      onImportProfileFile: actions.onImportProfileFile,
    });
    return;
  }

  const lane: NewsLane = state.newsActiveLane === "tracked" ? "tracked" : "stories";
  if (lane === "tracked") {
    for (const sid of state.newsExpandedStoryIds) {
      const c = state.newsFollowedArticles[sid];
      if (!c?.article && !c?.loading && !c?.error) {
        triggerLoadFollowedArticle(sid);
      }
    }
  } else {
    for (const cid of state.newsExpandedClusterIds) {
      if (state.newsClusterShowArticle[cid]) {
        const c = state.newsClusterArticles[cid];
        if (!c?.article && !c?.loading && !c?.error) {
          triggerLoadClusterArticle(cid);
        }
      }
    }
  }

  const bodyHtml =
    lane === "tracked"
      ? renderTrackedStoriesLaneHtml()
      : renderTopStoriesAccordionHtml(state.newsStories);

  const onboardBannerHtml =
    lane === "stories" && state.newsTopics.length === 0
      ? `
      <div class="card inset news-onboard-banner">
        <div class="card-h">
          <b>${escapeHtml(t("news.empty_onboard_banner_title"))}</b>
          <button type="button" class="btn btn--primary btn--s" data-news-open-settings="chat">${escapeHtml(t("news.open_settings_btn"))}</button>
        </div>
        <div class="settings-card-note">${escapeHtml(t("news.empty_onboard_banner_sub"))}</div>
      </div>
    `
      : "";

  const nStat = state.sidecar.news;
  const syncAge =
    nStat?.last_sync_at && nStat.last_sync_at > 0
      ? formatRelativeTime(String(Math.floor(nStat.last_sync_at)))
      : "";
  const syncMetaText = nStat
    ? `${tCount("news.hourly_sync", nStat.feeds_enabled)}${
        syncAge ? ` · ${t("news.synced_short", { age: syncAge })}` : ""
      }${nStat.brain_stories ? ` · ${t("news.in_brain_n", { count: nStat.brain_stories })}` : ""}`
    : "";

  const filterBannerHtml =
    lane === "stories" && state.newsStoriesFilterQuery
      ? `
      <div class="banner news-filter-bar">
        <span>${escapeHtml(t("news.filtered_by", { query: state.newsStoriesFilterQuery }))}</span>
        <button id="news-clear-filter-btn" type="button" class="btn btn--s">${escapeHtml(t("news.clear_filter"))}</button>
      </div>
    `
      : "";

  container.innerHTML = `
    <div class="news-view">
      <div class="view-h">
        <div>
          <h1 class="news-brand-lockup" aria-label="Satz News">
            <canvas id="news-wordmark-canvas" aria-hidden="true"></canvas>
            <span class="display news-brand-sub">${escapeHtml(t("common.news"))}</span>
            ${state.newsLoading || nStat?.syncing ? `<span class="badge soft">${escapeHtml(t("common.syncing"))}</span>` : ""}
          </h1>
          <p>${escapeHtml(getNewsLaneSubtitle(lane))}${
            syncMetaText ? ` · ${escapeHtml(syncMetaText)}` : ""
          }</p>
        </div>
        <div class="end news-head-actions">
          <button class="btn" type="button" data-news-open-settings="news-settings-manual">
            ${icon("settings", "ico-sm")}
            <span>${escapeHtml(t("top.news_settings"))}</span>
          </button>
          <button id="news-refresh-feeds-btn" class="btn" type="button">
            ${icon("reload", "ico-sm")}
            <span>${escapeHtml(t("news.sync_feeds_btn"))}</span>
          </button>
          <button id="news-refresh-search-btn" class="btn btn--primary" type="button">
            ${icon("search", "ico-sm")}
            <span>${escapeHtml(t("news.refresh_web_btn"))}</span>
          </button>
        </div>
      </div>
      ${
        state.newsStatusMessage
          ? renderStatusBannerHtml(state.newsStatusMessage)
          : ""
      }
      ${filterBannerHtml}
      ${onboardBannerHtml}
      ${bodyHtml}
    </div>
  `;

  paintNewsWordmark();
  bindNewsViewEvents(container, actions, () => renderNewsLaneView(container, actions));
}

export function renderNewsSettingsManualView(
  container: HTMLElement,
  actions: NewsViewActions
): void {
  lastBoundNewsActions = actions;
  const prof = state.knowledge.profile;
  const isUnlocked = Boolean(prof?.unlocked && prof?.active_profile) && !unlockProgressHoldsPrompt();
  const hasProfiles = (prof?.profiles.length ?? 0) > 0;
  if (!isUnlocked || !hasProfiles) {
    container.innerHTML = `
      <div class="news-view">
        ${renderInlineProfileGateHtml({
          iconName: "news",
          subtitle: t("news.locked_subtitle"),
        })}
      </div>
    `;
    bindInlineProfileGateEvents(container, {
      onUnlockProfile: actions.onUnlockProfile,
      onUnlockProfileKeychain: actions.onUnlockProfileKeychain,
      onCreateProfile: actions.onCreateProfile,
      onImportProfileFile: actions.onImportProfileFile,
    });
    return;
  }

  const acc = state.newsSettingsManualAcc;
  const enabledFeeds = state.newsSources.filter((s) => s.feeds?.some((f) => f.enabled)).length;
  const totalScored = state.newsSources.length;
  const nStat = state.sidecar.news;

  container.innerHTML = `
    <div class="news-view">
      <div class="view-h">
        <div>
          <h1>${escapeHtml(t("news.manual_title"))}</h1>
          <p>${escapeHtml(t("news.manual_sub"))}</p>
        </div>
        <div class="end news-head-actions">
          <button id="ns-manual-open-chat-btn" class="btn" type="button">
            ${icon("chat", "ico-sm")}
            <span>${escapeHtml(t("news.manual_chat_btn"))}</span>
          </button>
          <button id="news-refresh-feeds-btn" class="btn" type="button">
            ${icon("reload", "ico-sm")}
            <span>${escapeHtml(t("news.sync_feeds_btn"))}</span>
          </button>
          <button id="news-refresh-search-btn" class="btn btn--primary" type="button">
            ${icon("search", "ico-sm")}
            <span>${escapeHtml(t("news.refresh_web_btn"))}</span>
          </button>
          ${state.newsLoading || nStat?.syncing ? `<span class="badge soft">${escapeHtml(t("common.syncing"))}</span>` : ""}
          <button id="ns-manual-back-news-btn" class="btn" type="button">
            ${icon("news", "ico-sm")}
            <span>${escapeHtml(t("top.back_to_news"))}</span>
          </button>
        </div>
      </div>

      ${
        state.newsStatusMessage
          ? renderStatusBannerHtml(state.newsStatusMessage)
          : ""
      }

      ${renderDisclosureHtml({
        open: acc.topics,
        title: t("news.manual_topics_head"),
        subtitle: tCount("news.manual_topics_count", state.newsTopics.length),
        triggerAttrs: `data-ns-acc-toggle="topics"`,
        bodyHtml: acc.topics ? renderTopicsLaneHtml() : "",
        extraClass: "news-manual-acc",
        containerAttrs: `data-ns-acc="topics"`,
      })}
      ${renderDisclosureHtml({
        open: acc.sources,
        title: t("news.manual_sources_head"),
        subtitle: t("news.manual_sources_count", { enabled: enabledFeeds, total: totalScored }),
        triggerAttrs: `data-ns-acc-toggle="sources"`,
        bodyHtml: acc.sources ? renderSourcesLaneHtml() : "",
        extraClass: "news-manual-acc",
        containerAttrs: `data-ns-acc="sources"`,
      })}
    </div>
  `;

  container.querySelectorAll("[data-ns-acc-toggle]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const k = (btn as HTMLElement).getAttribute("data-ns-acc-toggle") as "topics" | "sources" | null;
      if (!k) return;
      state.newsSettingsManualAcc[k] = !state.newsSettingsManualAcc[k];
      renderNewsSettingsManualView(container, actions);
    });
  });

  container.querySelector("#ns-manual-open-chat-btn")?.addEventListener("click", () => {
    actions.onOpenNewsSettings?.("chat");
  });

  container.querySelector("#ns-manual-back-news-btn")?.addEventListener("click", () => {
    actions.onOpenNewsHome?.();
  });

  bindNewsViewEvents(container, actions, () => renderNewsSettingsManualView(container, actions));
}

export interface BindNewsStoryCardEventsOptions {
  onOpenSiteUrl: (url: string, title: string, activate?: boolean) => void;
  onCompareUrls?: (urls: Array<{ url: string; title: string }>) => Promise<void>;
  onAskInNewsChat?: (prompt: string) => Promise<void>;
  onSendPerspectivesTopic?: (
    topic: string,
    clusterId?: string,
    followedStoryId?: string
  ) => Promise<void>;
  onOpenNewsReader?: (articleId: string, clusterId?: string) => void;
  onRerender: () => void;
  onRefreshShell: () => void;
  onStatusToast?: (msg: string, variant?: "info" | "danger") => void;
  refreshLaneOnMutate?: NewsLane;
  getExtraClusters?: () => NewsStoryCluster[];
  skipInChat?: boolean;
}

export function bindNewsStoryCardEvents(
  container: HTMLElement,
  opts: BindNewsStoryCardEventsOptions
): void {
  const reRender = opts.onRerender;
  const setStatus = (msg: string, variant: "info" | "danger" = "info") => {
    state.newsStatusMessage = msg;
    opts.onStatusToast?.(msg, variant);
  };
  const allKnownClusters = (): NewsStoryCluster[] => [
    ...state.newsStories,
    ...(opts.getExtraClusters?.() ?? []),
  ];
  const eachTarget = (sel: string, fn: (el: HTMLElement) => void): void => {
    container.querySelectorAll(sel).forEach((el) => {
      if (opts.skipInChat && el.closest(".news-chat-stories")) return;
      fn(el as HTMLElement);
    });
  };

  bindFaviconFallbacks(container);

  eachTarget("img.story-thumb", (imgEl) => {
    imgEl.addEventListener("error", () => {
      const card = imgEl.closest(".story");
      imgEl.remove();
      card?.classList.add("no-thumb");
    });
  });

  eachTarget("[data-news-expand-fams]", (btn) => {
    btn.addEventListener("click", () => {
      const cid = btn.getAttribute("data-news-expand-fams") ?? "";
      if (!cid) return;
      if (expandedStoryFamilyPills.has(cid)) {
        expandedStoryFamilyPills.delete(cid);
      } else {
        expandedStoryFamilyPills.add(cid);
      }
      reRender();
    });
  });

  eachTarget("[data-news-story-menu]", (btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const cid = btn.getAttribute("data-news-story-menu") ?? "";
      if (!cid) return;
      state.newsStoryMenuId = state.newsStoryMenuId === cid ? null : cid;
      reRender();
    });
  });

  eachTarget("[data-news-open-url]", (btn) => {
    const readNewsTarget = () => ({
      url: btn.getAttribute("data-news-open-url") ?? "",
      title: btn.getAttribute("data-news-open-title") ?? "",
    });
    btn.addEventListener("click", (e) => {
      const { url, title } = readNewsTarget();
      if (url) {
        void sidecarMarkNewsArticleRead({ url, title });
        opts.onOpenSiteUrl(url, title, shouldActivateOnClick(e as MouseEvent));
      }
    });
    btn.addEventListener("mousedown", (e) => {
      if ((e as MouseEvent).button === 1) e.preventDefault();
    });
    btn.addEventListener("auxclick", (e) => {
      const me = e as MouseEvent;
      if (me.button !== 1) return;
      me.preventDefault();
      me.stopPropagation();
      const { url, title } = readNewsTarget();
      if (url) {
        void sidecarMarkNewsArticleRead({ url, title });
        opts.onOpenSiteUrl(url, title, false);
      }
    });
  });

  eachTarget("[data-news-compare-urls]", (btn) => {
    btn.addEventListener("click", () => {
      state.newsStoryMenuId = null;
      const raw = btn.getAttribute("data-news-compare-urls") ?? "";
      const pairs = raw
        .split(";;;")
        .filter(Boolean)
        .map((p) => {
          const [url, title] = p.split("|||");
          return { url, title: title || url };
        });
      if (pairs.length >= 2 && opts.onCompareUrls) {
        void opts.onCompareUrls(pairs);
      }
    });
  });

  eachTarget("[data-news-ask-chat]", (btn) => {
    btn.addEventListener("click", () => {
      state.newsStoryMenuId = null;
      const prompt = btn.getAttribute("data-news-ask-chat") ?? "";
      if (prompt && opts.onAskInNewsChat) void opts.onAskInNewsChat(prompt);
    });
  });

  eachTarget("[data-news-open-perspectives]", (btn) => {
    btn.addEventListener("click", () => {
      const cid = btn.getAttribute("data-news-open-perspectives") ?? "";
      if (!cid) return;
      state.newsStoryMenuId = null;
      const cl = allKnownClusters().find((s) => s.cluster_id === cid);
      if (cl && !state.newsStories.some((s) => s.cluster_id === cid)) {
        state.newsStories = [cl, ...state.newsStories];
      }
      state.newsExpandedClusterIds.add(cid);
      state.newsPerspectivesOpenKey = `c:${cid}`;
      const fallbackTitle = (btn.closest(".story")?.querySelector(".story-title")?.textContent ?? "").trim();
      const topicPrompt = cl?.translated_headline || cl?.headline || fallbackTitle;
      if (topicPrompt && opts.onSendPerspectivesTopic) {
        void opts.onSendPerspectivesTopic(topicPrompt, cid);
        return;
      }
      state.newsActiveLane = "stories";
      state.activeTabId = "news-lane:stories";
      opts.onRefreshShell();
    });
  });

  eachTarget("[data-news-pin-story]", (btn) => {
    btn.addEventListener("click", () => {
      const cid = btn.getAttribute("data-news-pin-story") ?? "";
      const pinnedId = btn.getAttribute("data-news-pinned-id") ?? "";
      if (!cid) return;
      void (async () => {
        if (pinnedId) {
          const r = await sidecarUnpinFollowedStory(pinnedId);
          setStatus(
            r.ok
              ? t("news.unpinned_story_toast")
              : `${t("common.error_prefix")} ${r.error ?? ""}`,
            r.ok ? "info" : "danger"
          );
        } else {
          const r = await sidecarPinFollowedStory({ cluster_id: cid });
          setStatus(
            r.ok
              ? t("news.pinned_story_toast")
              : `${t("common.error_prefix")} ${r.error ?? ""}`,
            r.ok ? "info" : "danger"
          );
        }
        await refreshNewsState("stories");
        reRender();
        opts.onRefreshShell();
      })();
    });
  });

  eachTarget("[data-news-save-brain]", (btn) => {
    btn.addEventListener("click", () => {
      state.newsStoryMenuId = null;
      const cid = btn.getAttribute("data-news-save-brain") ?? "";
      if (!cid) return;
      void sidecarSaveNewsClusterToBrain(cid).then((r) => {
        setStatus(
          r.ok
            ? t("news.saved_brain_status")
            : `${t("common.error_prefix")} ${r.error ?? t("news.unlock_to_save_brain")}`,
          r.ok ? "info" : "danger"
        );
        reRender();
      });
    });
  });

  eachTarget("[data-news-hide-cluster]", (btn) => {
    btn.addEventListener("click", () => {
      state.newsStoryMenuId = null;
      const cid = btn.getAttribute("data-news-hide-cluster") ?? "";
      if (!cid) return;
      state.newsExpandedClusterIds.delete(cid);
      void sidecarHideNewsCluster(cid).then(async () => {
        await refreshNewsState(opts.refreshLaneOnMutate ?? state.newsActiveLane);
        reRender();
      });
    });
  });

  eachTarget("[data-news-less-topic]", (btn) => {
    btn.addEventListener("click", () => {
      state.newsStoryMenuId = null;
      const name = btn.getAttribute("data-news-less-topic") ?? "";
      if (!name) return;
      void sidecarManageNewsTopic({ action: "suppress", name }).then(async () => {
        setStatus(t("news.reduced_topic_status", { name }), "info");
        await refreshNewsState("stories");
        reRender();
      });
    });
  });

  eachTarget("[data-news-open-reader]", (btn) => {
    btn.addEventListener("click", () => {
      const aid = btn.getAttribute("data-news-open-reader") ?? "";
      if (!aid) return;
      const cid = btn.closest("[data-news-cluster]")?.getAttribute("data-news-cluster") ?? "";
      opts.onOpenNewsReader?.(aid, cid || undefined);
    });
  });

  eachTarget("[data-news-toggle-orig]", (btn) => {
    btn.addEventListener("click", () => {
      const cid = btn.getAttribute("data-news-toggle-orig") ?? "";
      if (!cid) return;
      state.newsStoryShowOriginal[cid] = !state.newsStoryShowOriginal[cid];
      reRender();
    });
  });

  eachTarget("[data-news-translate]", (btn) => {
    btn.addEventListener("click", () => {
      state.newsStoryMenuId = null;
      const aid = btn.getAttribute("data-news-translate") ?? "";
      if (!aid) return;
      setStatus(t("news.translating_article"), "info");
      reRender();
      const targetLang = state.contentTranslationConfig?.primary_language || "";
      void sidecarTranslateNewsArticle(aid, targetLang).then(async (r) => {
        if (r.ok && (r.translated_text || r.title_tr || r.snippet_tr)) {
          for (const s of allKnownClusters()) {
            for (const a of s.articles) {
              if (a.article_id === aid) {
                if (r.translated_text) a.translated_text = r.translated_text;
                if (r.title_tr) a.title_tr = r.title_tr;
                if (r.snippet_tr) a.snippet_tr = r.snippet_tr;
                if (!s.translated_headline && r.title_tr) s.translated_headline = r.title_tr;
                if (!s.translated_summary_md && r.snippet_tr) s.translated_summary_md = r.snippet_tr;
              }
            }
          }
          for (const fs of state.newsFollowedStories) {
            for (const u of fs.updates) {
              if (u.article_id === aid) {
                if (r.translated_text) u.translated_text = r.translated_text;
                if (r.title_tr) u.title_tr = r.title_tr;
                if (r.snippet_tr) u.snippet_tr = r.snippet_tr;
              }
            }
          }
          setStatus(t("news.translated_article"), "info");
        } else {
          setStatus(
            `${t("common.error_prefix")} ${r.error ?? t("news.translation_failed")}`,
            "danger"
          );
        }
        reRender();
      });
    });
  });
}

function bindNewsViewEvents(
  container: HTMLElement,
  actions: NewsViewActions,
  onReRender?: () => void
): void {
  const reRender = onReRender ?? (() => renderNewsLaneView(container, actions));

  bindNewsStoryCardEvents(container, {
    onOpenSiteUrl: actions.onOpenSiteUrl,
    onCompareUrls: actions.onCompareUrls,
    onAskInNewsChat: actions.onAskInNewsChat,
    onSendPerspectivesTopic: actions.onSendPerspectivesTopic,
    onRerender: reRender,
    onRefreshShell: actions.onRefreshShell,
    skipInChat: true,
  });

  // Top stories & Pinned accordion expand/collapse + ArrowUp/ArrowDown keyboard focus movement
  const accHeadButtons = Array.from(container.querySelectorAll(".art-acc-head")) as HTMLButtonElement[];
  accHeadButtons.forEach((headBtn, idx) => {
    headBtn.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        const delta = e.key === "ArrowDown" ? 1 : -1;
        const nextIdx = (idx + delta + accHeadButtons.length) % accHeadButtons.length;
        accHeadButtons[nextIdx]?.focus();
      }
    });
  });

  container.querySelectorAll("[data-news-top-toggle]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const cid = el.getAttribute("data-news-top-toggle") ?? "";
      const btnId = el.id;
      if (!cid) return;
      state.newsStoryMenuId = null;
      if (state.newsExpandedClusterIds.has(cid)) {
        state.newsExpandedClusterIds.delete(cid);
        if (state.newsPerspectivesOpenKey === `c:${cid}`) {
          state.newsPerspectivesOpenKey = null;
        }
      } else {
        state.newsExpandedClusterIds.add(cid);
      }
      reRender();
      if (btnId) (container.querySelector(`#${CSS.escape(btnId)}`) as HTMLElement | null)?.focus();
    });
  });

  container.querySelectorAll("[data-news-tracked-toggle]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const sid = el.getAttribute("data-news-tracked-toggle") ?? "";
      const btnId = el.id;
      if (!sid) return;
      state.newsStoryMenuId = null;
      if (state.newsExpandedStoryIds.has(sid)) {
        state.newsExpandedStoryIds.delete(sid);
        if (state.newsPerspectivesOpenKey === `s:${sid}`) {
          state.newsPerspectivesOpenKey = null;
        }
      } else {
        state.newsExpandedStoryIds.add(sid);
        triggerLoadFollowedArticle(sid);
        if (!pendingStoryReads.has(sid)) {
          pendingStoryReads.add(sid);
          const targetStory = state.newsFollowedStories.find((s) => s.story_id === sid);
          if (targetStory && targetStory.unread_updates > 0) {
            targetStory.unread_updates = 0;
            void sidecarMarkFollowedStoryRead(sid).finally(() => pendingStoryReads.delete(sid));
          } else {
            pendingStoryReads.delete(sid);
          }
        }
      }
      reRender();
      if (btnId) (container.querySelector(`#${CSS.escape(btnId)}`) as HTMLElement | null)?.focus();
    });
  });

  container.querySelectorAll("[data-news-read-full]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const cid = (btn as HTMLElement).getAttribute("data-news-read-full") ?? "";
      if (!cid) return;
      state.newsExpandedClusterIds.add(cid);
      state.newsClusterShowArticle[cid] = true;
      triggerLoadClusterArticle(cid);
      reRender();
    });
  });

  container.querySelectorAll("[data-news-show-summary]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.newsStoryMenuId = null;
      const cid = (btn as HTMLElement).getAttribute("data-news-show-summary") ?? "";
      if (!cid) return;
      state.newsClusterShowArticle[cid] = false;
      reRender();
    });
  });

  container.querySelectorAll("[data-news-retry-cluster]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const cid = (btn as HTMLElement).getAttribute("data-news-retry-cluster") ?? "";
      if (!cid) return;
      triggerLoadClusterArticle(cid, true);
      reRender();
    });
  });

  container.querySelectorAll("[data-news-retry-story]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const sid = (btn as HTMLElement).getAttribute("data-news-retry-story") ?? "";
      if (!sid) return;
      triggerLoadFollowedArticle(sid, true);
      reRender();
    });
  });

  container.querySelectorAll("[data-news-refresh-article-cluster]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.newsStoryMenuId = null;
      const cid = (btn as HTMLElement).getAttribute("data-news-refresh-article-cluster") ?? "";
      if (!cid) return;
      triggerLoadClusterArticle(cid, true);
      reRender();
    });
  });

  container.querySelectorAll("[data-news-refresh-article-story]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.newsStoryMenuId = null;
      const sid = (btn as HTMLElement).getAttribute("data-news-refresh-article-story") ?? "";
      if (!sid) return;
      triggerLoadFollowedArticle(sid, true);
      reRender();
    });
  });

  container.querySelectorAll("[data-art-open-all-key]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.newsStoryMenuId = null;
      const key = (btn as HTMLElement).getAttribute("data-art-open-all-key") ?? "";
      const doc = key.startsWith("c:")
        ? state.newsClusterArticles[key.slice(2)]?.article
        : key.startsWith("s:")
          ? state.newsFollowedArticles[key.slice(2)]?.article
          : undefined;
      for (const ref of doc?.refs ?? []) {
        if (ref.url) {
          actions.onOpenSiteUrl(ref.url, ref.title, false);
        }
      }
      reRender();
    });
  });

  container.querySelectorAll("[data-art-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const key = el.getAttribute("data-art-view-key") ?? "";
      const mode = el.getAttribute("data-art-mode") === "timeline" ? "timeline" : "article";
      if (!key) return;
      state.newsArticleViewMode[key] = mode;
      reRender();
    });
  });

  container.querySelectorAll("[data-art-open-persp]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const key = (btn as HTMLElement).getAttribute("data-art-open-persp") ?? "";
      if (!key) return;
      if (state.newsPerspectivesOpenKey === key) {
        state.newsPerspectivesOpenKey = null;
      } else {
        state.newsPerspectivesOpenKey = key;
        triggerLoadStoryPerspectives(key);
      }
      reRender();
    });
  });

  container.querySelectorAll("[data-news-retry-persp]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const key = (btn as HTMLElement).getAttribute("data-news-retry-persp") ?? "";
      if (!key) return;
      triggerLoadStoryPerspectives(key, true);
      reRender();
    });
  });

  // Shared .art interactions: toggle Sources list, Read here inline, Open original from ref pop-over/row
  container.querySelectorAll("[data-art-sources-toggle]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const key = (btn as HTMLElement).closest("[data-art-key]")?.getAttribute("data-art-key") ?? "";
      if (!key) return;
      state.newsSourcesExpanded[key] = !state.newsSourcesExpanded[key];
      reRender();
    });
  });

  container.querySelectorAll("[data-art-read-here]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const refId = el.getAttribute("data-art-read-here") ?? "";
      const aid = el.getAttribute("data-art-article-id") ?? "";
      const key = el.closest("[data-art-key]")?.getAttribute("data-art-key") ?? "";
      if (!refId || !key) return;
      const fromRow = Boolean(el.closest(".art-source-row"));
      state.newsSourcesExpanded[key] = true;
      if (!state.newsExpandedSourceIds[key]) {
        state.newsExpandedSourceIds[key] = new Set<string>();
      }
      if (fromRow && state.newsExpandedSourceIds[key].has(refId)) {
        state.newsExpandedSourceIds[key].delete(refId);
      } else {
        state.newsExpandedSourceIds[key].add(refId);
        if (aid) void sidecarMarkNewsArticleRead({ article_id: aid });
      }
      reRender();
    });
  });

  container.querySelectorAll("[data-art-open-url]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      const el = btn as HTMLElement;
      const url = el.getAttribute("data-art-open-url") ?? "";
      const title = el.getAttribute("data-art-open-title") ?? "";
      if (!url) return;
      void sidecarMarkNewsArticleRead({ url, title });
      actions.onOpenSiteUrl(url, title, shouldActivateOnClick(e as MouseEvent));
    });
  });

  container.querySelectorAll(".art-ref").forEach((supEl) => {
    supEl.addEventListener("keydown", (e) => {
      if ((e as KeyboardEvent).key === "Escape") {
        (document.activeElement as HTMLElement | null)?.blur?.();
      }
    });
  });

  container.querySelector("#news-clear-filter-btn")?.addEventListener("click", () => {
    state.newsStoriesFilterQuery = "";
    void refreshNewsState("stories").then(() => {
      reRender();
      actions.onRefreshShell();
    });
  });

  container.querySelector("#news-refresh-feeds-btn")?.addEventListener("click", () => {
    void (async () => {
      state.newsLoading = true;
      state.newsStatusMessage = t("news.syncing_feeds_status");
      reRender();
      const res = await sidecarRefreshNews(true, false, true);
      state.newsLoading = false;
      state.newsStatusMessage = res.ok
        ? t("news.feeds_synced_status", {
            fetched: res.fetched_feeds ?? 0,
            unchanged: res.not_modified ?? 0,
            articles: res.articles_ingested ?? 0,
            clusters: res.clusters ?? 0,
            brain: res.brain_synced ?? 0,
          })
        : `${t("common.error_prefix")} ${res.error ?? t("news.feed_refresh_failed")}`;
      await refreshNewsState(onReRender ? "settings" : state.newsActiveLane);
      reRender();
      actions.onRefreshShell();
    })();
  });

  container.querySelector("#news-refresh-search-btn")?.addEventListener("click", () => {
    void (async () => {
      state.newsLoading = true;
      state.newsStatusMessage = t("news.polling_web_status");
      reRender();
      const res = await sidecarRefreshNews(true, true, true);
      state.newsLoading = false;
      state.newsStatusMessage = res.ok
        ? t("news.feeds_web_synced_status", {
            articles: res.articles_ingested ?? 0,
            clusters: res.clusters ?? 0,
            brain: res.brain_synced ?? 0,
          })
        : `${t("common.error_prefix")} ${res.error ?? t("news.refresh_failed")}`;
      await refreshNewsState(onReRender ? "settings" : state.newsActiveLane);
      reRender();
      actions.onRefreshShell();
    })();
  });

  container.querySelectorAll("[data-news-open-settings]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const tab = (btn as HTMLElement).getAttribute("data-news-open-settings") ?? "chat";
      actions.onOpenNewsSettings?.(tab);
    });
  });

  container.querySelectorAll("[data-news-goto-top]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.newsActiveLane = "stories";
      state.activeTabId = "news-lane:stories";
      void refreshNewsState("stories").then(() => {
        actions.onRefreshShell();
      });
    });
  });

  container.querySelectorAll("[data-tracked-unpin]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const sid = (btn as HTMLElement).getAttribute("data-tracked-unpin") ?? "";
      if (!sid) return;
      state.newsExpandedStoryIds.delete(sid);
      delete state.newsFollowedArticles[sid];
      void sidecarUnpinFollowedStory(sid).then(async () => {
        state.newsStatusMessage = t("news.unpinned_story_toast");
        await refreshNewsState("tracked");
        reRender();
        actions.onRefreshShell();
      });
    });
  });

  // Topics events
  const matchFeedsBtn = container.querySelector("#news-match-topic-feeds-btn") as HTMLButtonElement | null;
  matchFeedsBtn?.addEventListener("click", () => {
    if (matchFeedsBtn.disabled) return;
    matchFeedsBtn.disabled = true;
    void sidecarMatchNewsTopicFeeds(true)
      .then(async (r) => {
        const cnt = Number(r.feeds_enabled ?? 0);
        state.newsStatusMessage = r.ok
          ? t("news.match_topic_feeds_done", { count: cnt })
          : `${t("common.error_prefix")} ${r.error ?? ""}`;
        if (cnt > 0) {
          await sidecarRefreshNews(true).catch(() => {});
        }
        await refreshNewsState(onReRender ? "settings" : "topics");
      })
      .catch((err) => {
        state.newsStatusMessage = `${t("common.error_prefix")} ${String(err)}`;
      })
      .finally(() => {
        reRender();
        actions.onRefreshShell();
      });
  });

  const addTopicBtn = container.querySelector("#news-topic-add-btn") as HTMLButtonElement | null;
  addTopicBtn?.addEventListener("click", () => {
    const nameEl = container.querySelector("#news-topic-name-input") as HTMLInputElement | null;
    const kwEl = container.querySelector("#news-topic-kw-input") as HTMLInputElement | null;
    const name = nameEl?.value.trim() ?? "";
    if (!name || addTopicBtn.disabled) {
      if (!name) nameEl?.focus();
      return;
    }
    addTopicBtn.disabled = true;
    void sidecarManageNewsTopic({
      action: "add",
      name,
      keywords: kwEl?.value.trim() ?? "",
      watch: true,
    })
      .then(async (r) => {
        state.newsStatusMessage = r.ok ? t("news.tracked_topic_added", { name }) : `${t("common.error_prefix")} ${r.error}`;
        await refreshNewsState(onReRender ? "settings" : "topics");
      })
      .catch((err) => {
        state.newsStatusMessage = `${t("common.error_prefix")} ${String(err)}`;
      })
      .finally(() => {
        reRender();
        actions.onRefreshShell();
      });
  });

  container.querySelectorAll("[data-news-topic-del]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLButtonElement;
      const tid = el.getAttribute("data-news-topic-del") ?? "";
      if (!tid || el.disabled) return;
      el.disabled = true;
      void sidecarManageNewsTopic({ action: "delete", topic_id: tid })
        .then(async () => {
          await refreshNewsState(onReRender ? "settings" : "topics");
        })
        .catch((err) => {
          state.newsStatusMessage = `${t("common.error_prefix")} ${String(err)}`;
        })
        .finally(() => {
          reRender();
          actions.onRefreshShell();
        });
    });
  });

  // Sources events
  const reloadSources = () => {
    void refreshNewsState(onReRender ? "settings" : "sources").then(() => {
      reRender();
      actions.onRefreshShell();
    });
  };
  const srcQ = container.querySelector("#news-src-search-input") as HTMLInputElement | null;
  srcQ?.addEventListener("change", () => {
    state.newsSourcesFilterQuery = srcQ.value.trim();
    reloadSources();
  });
  const srcCat = container.querySelector("#news-src-cat-select") as HTMLSelectElement | null;
  srcCat?.addEventListener("change", () => {
    state.newsSourcesFilterCategory = srcCat.value;
    reloadSources();
  });
  const srcBand = container.querySelector("#news-src-band-select") as HTMLSelectElement | null;
  srcBand?.addEventListener("change", () => {
    state.newsSourcesFilterBand = srcBand.value;
    reloadSources();
  });
  const rssChk = container.querySelector("#news-src-rss-chk") as HTMLInputElement | null;
  rssChk?.addEventListener("change", () => {
    state.newsSourcesRssOnly = rssChk.checked;
    reloadSources();
  });
  const eligibleChk = container.querySelector("#news-src-eligible-chk") as HTMLInputElement | null;
  eligibleChk?.addEventListener("change", () => {
    state.newsSourcesEligibleOnly = eligibleChk.checked;
    reRender();
  });
  const confChk = container.querySelector("#news-src-conf-chk") as HTMLInputElement | null;
  confChk?.addEventListener("change", () => {
    state.newsSourcesConflictedOnly = confChk.checked;
    reloadSources();
  });

  const runBulkSourcesAction = (
    btn: HTMLButtonElement | null,
    action: "capture_interests" | "enable_filtered" | "pause_filtered"
  ) => {
    if (!btn || btn.disabled) return;
    btn.disabled = true;
    void sidecarBulkManageNewsFeeds({
      action,
      query: state.newsSourcesFilterQuery,
      category: state.newsSourcesFilterCategory,
      band: state.newsSourcesFilterBand,
      conflicted_only: state.newsSourcesConflictedOnly,
      with_rss_only: state.newsSourcesRssOnly,
      eligible_only: state.newsSourcesEligibleOnly,
      refresh: true,
    })
      .then((r) => {
        if (!r.ok) {
          state.newsStatusMessage = `${t("common.error_prefix")} ${r.error ?? ""}`;
        } else if (action === "capture_interests") {
          state.newsStatusMessage = t("news.capture_interests_done", {
            enabled: Number(r.feeds_enabled ?? 0),
            probed: Number(r.probed ?? 0),
          });
        } else {
          state.newsStatusMessage = t("news.bulk_updated", {
            count: Number(r.updated ?? 0),
          });
        }
      })
      .catch((err) => {
        state.newsStatusMessage = `${t("common.error_prefix")} ${String(err)}`;
      })
      .finally(() => {
        reloadSources();
      });
  };

  const captureInterestsBtn = container.querySelector(
    "#news-capture-interests-btn"
  ) as HTMLButtonElement | null;
  captureInterestsBtn?.addEventListener("click", () => {
    runBulkSourcesAction(captureInterestsBtn, "capture_interests");
  });
  const syncShownBtn = container.querySelector("#news-sync-shown-btn") as HTMLButtonElement | null;
  syncShownBtn?.addEventListener("click", () => {
    runBulkSourcesAction(syncShownBtn, "enable_filtered");
  });
  const pauseShownBtn = container.querySelector("#news-pause-shown-btn") as HTMLButtonElement | null;
  pauseShownBtn?.addEventListener("click", () => {
    runBulkSourcesAction(pauseShownBtn, "pause_filtered");
  });

  const addFeedBtn = container.querySelector("#news-add-feed-btn") as HTMLButtonElement | null;
  addFeedBtn?.addEventListener("click", () => {
    const urlEl = container.querySelector("#news-add-feed-url") as HTMLInputElement | null;
    const titleEl = container.querySelector("#news-add-feed-title") as HTMLInputElement | null;
    const val = urlEl?.value.trim() ?? "";
    if (!val || addFeedBtn.disabled) {
      if (!val) urlEl?.focus();
      return;
    }
    addFeedBtn.disabled = true;
    const isUrl = val.startsWith("http://") || val.startsWith("https://");
    void sidecarManageNewsFeed(
      isUrl
        ? { feed_url: val, title: titleEl?.value.trim() ?? "" }
        : { domain: val, title: titleEl?.value.trim() ?? "" }
    )
      .then((r) => {
        state.newsStatusMessage = r.ok ? t("news.added_item", { item: val }) : `${t("common.error_prefix")} ${r.error}`;
      })
      .catch((err) => {
        state.newsStatusMessage = `${t("common.error_prefix")} ${String(err)}`;
      })
      .finally(() => {
        reloadSources();
      });
  });

  container.querySelectorAll("[data-news-toggle-feed]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLButtonElement;
      if (el.disabled) return;
      const fid = el.getAttribute("data-news-toggle-feed") ?? "";
      const en = el.getAttribute("data-enabled") === "1";
      el.disabled = true;
      void sidecarManageNewsFeed({ action: "toggle", feed_id: fid, enabled: en })
        .catch((err) => {
          state.newsStatusMessage = `${t("common.error_prefix")} ${String(err)}`;
        })
        .finally(() => {
          reloadSources();
        });
    });
  });

  container.querySelectorAll("[data-news-src-slider]").forEach((el) => {
    const inp = el as HTMLInputElement;
    const dom = inp.getAttribute("data-news-src-slider") ?? "";
    inp.addEventListener("input", () => {
      const valEl = container.querySelector(`[data-news-src-slider-val="${dom}"]`);
      if (valEl) valEl.textContent = Number(inp.value).toFixed(1);
    });
    inp.addEventListener("change", () => {
      if (!dom) return;
      void sidecarSetDomainTrust(dom, Number(inp.value)).then(() => {
        reloadSources();
      });
    });
  });

  container.querySelectorAll("[data-news-src-reset]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const dom = (btn as HTMLElement).getAttribute("data-news-src-reset") ?? "";
      if (!dom) return;
      void sidecarSetDomainTrust(dom, null).then(() => {
        reloadSources();
      });
    });
  });
}
