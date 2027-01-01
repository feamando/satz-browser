import { deviceAuthAvailable, deviceUnlockEnrolled, deviceUnlockLabel, deviceUnlockReady } from "./device_unlock";
import { sidecarEnrichUrlPreviews } from "./api";
import { icon } from "./design-system/icons";
import { renderDisclosureHtml } from "./design-system/disclosure";
import { getConfiguredDriveProviders } from "./drives";
import { bindFaviconFallbacks, renderSiteFaviconHtml } from "./favicon";
import { t, tCount, tDynamic } from "./i18n";
import { isNewTabModClick, shouldActivateOnClick } from "./keys";
import {
  bindComposeEditorEvents,
  bindEmailAccordionEvents,
  renderComposeEditorHtml,
  renderEmailAccordionHtml,
  type EmailAccordionItem,
} from "./mail";
import {
  bindNewsStoryCardEvents,
  renderNewsStoryCardHtml,
} from "./news";
import {
  bindChatArtifactsEvents,
  renderChatArtifactsHtml,
  type ChatArtifact,
} from "./chat_artifacts";
import { scheduleWebviewLayoutSync } from "./tabs";
import {
  cacheUrlPreviews,
  escapeHtml,
  extractDomain,
  formatPlainErrorMessage,
  formatRelativeTime,
  getActiveStream,
  getActiveTabSources,
  getAutoUpdateCheckPref,
  getAutoUpdateDownloadPref,
  getAvailableModelsForPicker,
  getCachedUrlPreview,
  getModelPrivacySummary,
  getUiLayoutPref,
  getUiThemePref,
  IS_MAC,
  isAppLocked,
  isChatAnswerBlocksEnabled,
  isChatArtifactsEnabled,
  isConvStreaming,
  isEffectiveWebEnabledForConv,
  MOD_LABEL,
  normalizePreviewUrlKey,
  state,
  type UiLayoutPref,
  type UiThemePref,
  getSearchEngineLabel,
  SEARCH_ENGINE_IDS,
  type SearchEngineId,
} from "./state";
import type {
  AgentTaskCard,
  AnswerMeta,
  BrainCitationItem,
  BrainProposalItem,
  ChatEmailCard,
  ChatImageAttachment,
  ChatMessage,
  ChatResultShape,
  CitationCheckEntry,
  CitedSourcePreview,
  FindingItem,
  LocalModelId,
  MailComposeDraft,
  NewsStoryCluster,
  RoutingSuggestionItem,
  SettingsUiCard,
  SourceItem,
  StagedSettingsFile,
} from "./types";

const MAX_CHAT_IMAGES = 6;
const MAX_CHAT_IMAGE_DIM = 1600;
const MAX_CHAT_IMAGE_BYTES = 1_200_000;
const SUPPORTED_DIRECT_IMAGE_MIMES = new Set([
  "image/png",
  "image/jpeg",
  "image/webp",
  "image/gif",
]);
const CHAT_IMAGE_PREVIEW_OVERLAY_ID = "chat-image-preview-overlay";
let pendingChatScrollRestore: { convId: string; scrollTop: number } | null = null;

export function setPendingChatScrollRestore(
  convId: string,
  scrollTop: number | null | undefined
): void {
  if (typeof scrollTop === "number" && Number.isFinite(scrollTop) && scrollTop >= 0) {
    pendingChatScrollRestore = { convId, scrollTop };
  } else {
    pendingChatScrollRestore = null;
  }
}
const LINK_PREVIEW_POPOVER_ID = "chat-link-preview-popover";

interface ResolvedSourcePreview {
  url: string;
  domain: string;
  title: string;
  snippet: string;
  image_url: string;
  favicon_url?: string;
  trust: number | null;
}

function formatPreviewDisplayPath(rawUrl: string): string {
  try {
    const u = new URL(rawUrl);
    const host = u.hostname.replace(/^www\./, "");
    const path = u.pathname === "/" ? "" : u.pathname;
    const out = `${host}${path}${u.search}`;
    return out.length > 72 ? `${out.slice(0, 69)}...` : out;
  } catch {
    return rawUrl.length > 72 ? `${rawUrl.slice(0, 69)}...` : rawUrl;
  }
}

function resolveRichCitedPreview(
  raw: CitedSourcePreview,
  answerMeta?: AnswerMeta,
  findings?: FindingItem[]
): ResolvedSourcePreview {
  const cleanUrl = (raw.url || "").trim();
  const normKey = normalizePreviewUrlKey(cleanUrl);
  const cached = getCachedUrlPreview(cleanUrl);
  const metaSrc = answerMeta?.sources?.find(
    (s) => s.url === cleanUrl || normalizePreviewUrlKey(s.url) === normKey
  );
  const findingMatch = (findings ?? []).find(
    (f) =>
      f.image_url &&
      (f.page_url === cleanUrl || normalizePreviewUrlKey(f.page_url || "") === normKey)
  );
  const dom =
    (raw.domain || metaSrc?.domain || cached?.domain || extractDomain(cleanUrl) || "")
      .trim()
      .replace(/^www\./, "");
  const bestTitle =
    (raw.title && raw.title !== cleanUrl ? raw.title : "") ||
    (metaSrc?.title && metaSrc.title !== cleanUrl ? metaSrc.title : "") ||
    (cached?.title && cached.title !== cleanUrl ? cached.title : "") ||
    findingMatch?.title ||
    raw.title ||
    dom ||
    cleanUrl;
  const snippet = (
    raw.snippet ||
    metaSrc?.snippet ||
    cached?.snippet ||
    ""
  ).trim();
  const imageUrl = (
    raw.image_url ||
    metaSrc?.image_url ||
    cached?.image_url ||
    findingMatch?.image_url ||
    ""
  ).trim();
  const trust =
    typeof raw.trust === "number"
      ? raw.trust
      : typeof metaSrc?.trust?.effective === "number"
        ? metaSrc.trust.effective
        : typeof cached?.trust === "number"
          ? cached.trust
          : null;
  return {
    url: cleanUrl,
    domain: dom,
    title: bestTitle,
    snippet,
    image_url: /^https?:\/\//i.test(imageUrl) ? imageUrl : "",
    favicon_url: raw.favicon_url || cached?.favicon_url,
    trust,
  };
}

let linkPreviewOpenTimer: number | null = null;
let linkPreviewCloseTimer: number | null = null;
let activeHoverTrigger: HTMLElement | null = null;
let activeHoverKey: string | null = null;
let activeHoverActions: ChatActions | null = null;
let hoverGlobalListenersBound = false;
const hoverEnrichAttempted = new Set<string>();
const hoverContainerActions = new WeakMap<HTMLElement, ChatActions>();

export function applyCachedPreviewsToChatDom(previews: CitedSourcePreview[]): void {
  if (!previews || previews.length === 0) return;
  const orig = state.activeDetail?.conversation.origin ?? "chat";
  if (isChatArtifactsEnabled() && orig !== "mail" && orig !== "news" && orig !== "news_perspectives") {
    return;
  }
  for (const pv of previews) {
    patchPreviewCardsInContainer(document.body, pv);
  }
}

interface HoverPopoverPayload {
  kind: "url" | "citation" | "brain";
  url?: string;
  domain: string;
  title: string;
  snippet: string;
  image_url: string;
  favicon_url?: string;
  badge?: string;
  displayUrl: string;
  hint: string;
  loading?: boolean;
  grounded?: boolean;
  citationIndex?: number;
  sourceId?: string | null;
  brainSlug?: string;
  brainLabel?: string;
}

function collectGroundedMessageUrls(
  _msgId: string,
  msg: ChatMessage | undefined,
  citedSources: CitedSourcePreview[],
  answerMeta: AnswerMeta | undefined,
  findings: FindingItem[] | undefined
): Set<string> {
  const out = new Set<string>();
  const addU = (raw?: string | null) => {
    const clean = (raw || "").trim();
    if (!/^https?:\/\//i.test(clean)) return;
    out.add(normalizePreviewUrlKey(clean));
  };
  for (const cs of citedSources) addU(cs.url);
  for (const ms of answerMeta?.sources ?? []) addU(ms.url);
  for (const fd of findings ?? []) addU(fd.page_url);
  let sourceIds: string[] = [];
  if (msg?.source_ids_json) {
    try {
      sourceIds = JSON.parse(msg.source_ids_json) as string[];
    } catch {
      sourceIds = [];
    }
  }
  if (!Array.isArray(sourceIds)) sourceIds = [];
  for (const sid of sourceIds) {
    const dbSrc = findSourceAcrossDetails(sid);
    addU(dbSrc?.url || (sid.startsWith("http") ? sid : ""));
  }
  return out;
}

export function closeChatLinkPreviewPopover(): void {
  if (linkPreviewOpenTimer !== null) {
    window.clearTimeout(linkPreviewOpenTimer);
    linkPreviewOpenTimer = null;
  }
  if (linkPreviewCloseTimer !== null) {
    window.clearTimeout(linkPreviewCloseTimer);
    linkPreviewCloseTimer = null;
  }
  activeHoverTrigger = null;
  activeHoverKey = null;
  document.getElementById(LINK_PREVIEW_POPOVER_ID)?.remove();
}

function scheduleCloseLinkPreviewPopover(delayMs = 130): void {
  if (linkPreviewOpenTimer !== null) {
    window.clearTimeout(linkPreviewOpenTimer);
    linkPreviewOpenTimer = null;
  }
  if (linkPreviewCloseTimer !== null) {
    window.clearTimeout(linkPreviewCloseTimer);
  }
  linkPreviewCloseTimer = window.setTimeout(() => {
    linkPreviewCloseTimer = null;
    closeChatLinkPreviewPopover();
  }, delayMs);
}

function ensureGlobalHoverPreviewListeners(): void {
  if (hoverGlobalListenersBound) return;
  hoverGlobalListenersBound = true;
  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      closeChatLinkPreviewPopover();
    }
  });
  window.addEventListener(
    "scroll",
    (e) => {
      const pop = document.getElementById(LINK_PREVIEW_POPOVER_ID);
      if (!pop) return;
      const target = e.target as Node | null;
      if (target && pop.contains(target)) return;
      closeChatLinkPreviewPopover();
    },
    true
  );
  window.addEventListener("resize", () => {
    if (document.getElementById(LINK_PREVIEW_POPOVER_ID)) {
      closeChatLinkPreviewPopover();
    }
  });
  window.addEventListener("blur", () => {
    closeChatLinkPreviewPopover();
  });
  document.addEventListener(
    "pointerdown",
    (e) => {
      const pop = document.getElementById(LINK_PREVIEW_POPOVER_ID);
      if (!pop) return;
      if (e.target instanceof Node && pop.contains(e.target)) return;
      closeChatLinkPreviewPopover();
    },
    true
  );
}

function positionPopoverAroundTrigger(
  pop: HTMLElement,
  anchor: HTMLElement
): void {
  const rect = anchor.getBoundingClientRect();
  if (rect.width === 0 && rect.height === 0) {
    closeChatLinkPreviewPopover();
    return;
  }
  const margin = 12;
  const gap = 8;
  const popW = pop.offsetWidth || 320;
  const popH = pop.offsetHeight || 180;
  let left = rect.left;
  if (left + popW > window.innerWidth - margin) {
    left = window.innerWidth - margin - popW;
  }
  left = Math.max(margin, left);

  const spaceBelow = window.innerHeight - rect.bottom - margin;
  const spaceAbove = rect.top - margin;
  let top =
    spaceBelow >= popH + gap || spaceBelow >= spaceAbove
      ? rect.bottom + gap
      : rect.top - popH - gap;
  top = Math.max(margin, Math.min(window.innerHeight - margin - popH, top));
  pop.style.left = `${Math.round(left)}px`;
  pop.style.top = `${Math.round(top)}px`;
}

function findMessageAcrossDetails(msgId: string): ChatMessage | undefined {
  if (!msgId) return undefined;
  return (
    state.activeDetail?.messages.find((m) => m.id === msgId) ??
    state.newsPerspectivesDetail?.messages.find((m) => m.id === msgId)
  );
}

function findSourceAcrossDetails(sourceId: string): SourceItem | undefined {
  if (!sourceId) return undefined;
  return (
    state.activeDetail?.sources.find((s) => s.id === sourceId) ??
    state.newsPerspectivesDetail?.sources.find((s) => s.id === sourceId)
  );
}

export function buildHoverPopoverPayload(trigger: HTMLElement): HoverPopoverPayload | null {
  const msgEl = trigger.closest("[data-msg-id]") as HTMLElement | null;
  const msgId = msgEl?.getAttribute("data-msg-id") ?? "";
  const msg = findMessageAcrossDetails(msgId);
  const answerMeta =
    msg?.answer_meta ?? (msgId ? state.messageAnswerMeta[msgId] : undefined);
  const citedSources =
    msg?.cited_sources ?? (msgId ? state.messageCitedSources[msgId] : undefined) ?? [];
  const findings =
    msg?.findings ?? (msgId ? state.messageFindings[msgId] : undefined) ?? [];
  const brainSources =
    msg?.brain_sources ?? (msgId ? state.messageBrainSources[msgId] : undefined) ?? [];

  const brainKey = trigger.getAttribute("data-brain-cite");
  if (brainKey) {
    const slug = trigger.getAttribute("data-brain-slug") || "";
    const bIdx = Number(brainKey.replace(/^B/i, "")) || 0;
    const bs =
      brainSources.find((b) => slug && b.slug === slug) ??
      (bIdx > 0 ? brainSources[bIdx - 1] : undefined);
    const title = bs?.name || brainKey;
    const attrPairs = Object.entries(bs?.attributes ?? {})
      .slice(0, 3)
      .map(([k, v]) => `${k}: ${String(v)}`)
      .join(" · ");
    return {
      kind: "brain",
      domain: t("chat.preview_brain_entity"),
      title,
      snippet: attrPairs || bs?.aliases?.slice(0, 3).join(", ") || "",
      image_url: "",
      badge: bs?.entity_type || brainKey,
      displayUrl: bs?.path || bs?.slug || brainKey,
      hint: t("chat.open_brain_card", { name: title }),
      grounded: true,
      brainSlug: bs?.slug || slug,
      brainLabel: brainKey,
    };
  }

  const citeAttr = trigger.getAttribute("data-citation-idx");
  if (citeAttr) {
    const idx = Number(citeAttr);
    const srcId = trigger.getAttribute("data-citation-src") || null;
    let sourceIds: string[] = [];
    if (msg?.source_ids_json) {
      try {
        sourceIds = JSON.parse(msg.source_ids_json) as string[];
      } catch {
        sourceIds = [];
      }
    }
    const metaSrc =
      answerMeta?.sources?.find((s) => s.idx === idx) ??
      (idx > 0 ? answerMeta?.sources?.[idx - 1] : undefined);
    const citedMatch =
      (srcId && /^https?:\/\//i.test(srcId)
        ? citedSources.find((cs) => cs.url === srcId)
        : undefined) ?? (idx > 0 ? citedSources[idx - 1] : undefined);
    const rawSid = srcId ?? (idx > 0 ? sourceIds[idx - 1] : "") ?? "";
    const targetUrl =
      metaSrc?.url || citedMatch?.url || (/^https?:\/\//i.test(rawSid) ? rawSid : "");

    if (targetUrl && /^https?:\/\//i.test(targetUrl)) {
      const pv = resolveRichCitedPreview(
        {
          url: targetUrl,
          title: metaSrc?.title || citedMatch?.title || targetUrl,
          domain: metaSrc?.domain || citedMatch?.domain,
          snippet: metaSrc?.snippet || citedMatch?.snippet,
          image_url: metaSrc?.image_url || citedMatch?.image_url,
          favicon_url: citedMatch?.favicon_url,
        },
        answerMeta,
        findings
      );
      const needsEnrich =
        (!pv.image_url || !pv.snippet) &&
        !hoverEnrichAttempted.has(normalizePreviewUrlKey(pv.url));
      return {
        kind: "citation",
        url: pv.url,
        domain: pv.domain || extractDomain(pv.url),
        title: pv.title,
        snippet: pv.snippet,
        image_url: pv.image_url,
        favicon_url: pv.favicon_url,
        badge:
          pv.trust !== null
            ? `[${idx}] · ${pv.trust.toFixed(1)}/10`
            : `[${idx}]`,
        displayUrl: formatPreviewDisplayPath(pv.url),
        hint: t("chat.preview_open_tab"),
        loading: needsEnrich && !pv.snippet,
        grounded: true,
        citationIndex: idx,
        sourceId: rawSid || null,
      };
    }

    const openTab = state.activeDetail?.tabs.find(
      (tb) => tb.id === rawSid || tb.url === rawSid
    );
    const title = openTab?.title || rawSid || `[${idx}]`;
    const tabUrl = openTab?.url || rawSid;
    return {
      kind: "citation",
      domain: extractDomain(tabUrl) || "source",
      title,
      snippet: openTab?.last_summary || "",
      image_url: "",
      badge: `[${idx}]`,
      displayUrl: formatPreviewDisplayPath(tabUrl),
      hint: t("chat.preview_open_tab"),
      citationIndex: idx,
      sourceId: rawSid || null,
    };
  }

  const openUrl =
    trigger.getAttribute("data-open-tab-url") ||
    (trigger instanceof HTMLAnchorElement && /^https?:\/\//i.test(trigger.href)
      ? trigger.href
      : "");
  if (!openUrl || !/^https?:\/\//i.test(openUrl)) return null;

  const fallbackTitle =
    trigger.getAttribute("data-open-tab-title") ||
    (trigger.textContent || "").replace(/↗\s*$/, "").trim() ||
    openUrl;
  const normKey = normalizePreviewUrlKey(openUrl);
  const groundedUrls = collectGroundedMessageUrls(
    msgId,
    msg,
    citedSources,
    answerMeta,
    findings
  );
  const isGrounded = groundedUrls.has(normKey);
  if (!isGrounded) {
    const hostOnly = extractDomain(openUrl) || openUrl;
    return {
      kind: "url",
      url: openUrl,
      domain: hostOnly,
      title: hostOnly,
      snippet: "",
      image_url: "",
      favicon_url: undefined,
      badge: undefined,
      displayUrl: formatPreviewDisplayPath(openUrl),
      hint: t("chat.preview_open_tab"),
      loading: false,
      grounded: false,
    };
  }
  const citedMatch = citedSources.find(
    (cs) => cs.url === openUrl || normalizePreviewUrlKey(cs.url) === normKey
  );
  const pv = resolveRichCitedPreview(
    {
      url: openUrl,
      title: citedMatch?.title || fallbackTitle,
      domain: citedMatch?.domain,
      snippet: citedMatch?.snippet,
      image_url: citedMatch?.image_url,
      favicon_url: citedMatch?.favicon_url,
    },
    answerMeta,
    findings
  );
  const needsEnrich =
    (!pv.image_url || !pv.snippet) && !hoverEnrichAttempted.has(normKey);
  return {
    kind: "url",
    url: pv.url,
    domain: pv.domain || extractDomain(pv.url),
    title: pv.title,
    snippet: pv.snippet,
    image_url: pv.image_url,
    favicon_url: pv.favicon_url,
    badge: pv.trust !== null ? `${pv.trust.toFixed(1)}/10` : undefined,
    displayUrl: formatPreviewDisplayPath(pv.url),
    hint: t("chat.preview_open_tab"),
    loading: needsEnrich && !pv.snippet,
    grounded: true,
  };
}

function patchPreviewCardsInContainer(
  container: HTMLElement,
  pv: CitedSourcePreview
): void {
  const normTarget = normalizePreviewUrlKey(pv.url);
  container.querySelectorAll(".card.preview-card[data-open-tab-url]").forEach((cardEl) => {
    const el = cardEl as HTMLElement;
    const cardUrl = el.getAttribute("data-open-tab-url") || "";
    if (!cardUrl || (cardUrl !== pv.url && normalizePreviewUrlKey(cardUrl) !== normTarget)) {
      return;
    }
    const body = el.querySelector(".preview-card-body") as HTMLElement | null;
    if (!body) return;
    if (pv.image_url && !el.querySelector(".preview-card-media")) {
      const media = document.createElement("div");
      media.className = "preview-card-media";
      const img = document.createElement("img");
      img.className = "preview-card-thumb";
      img.src = pv.image_url;
      img.alt = "";
      img.loading = "lazy";
      img.setAttribute("referrerpolicy", "no-referrer");
      img.addEventListener("error", () => media.remove(), { once: true });
      media.appendChild(img);
      el.prepend(media);
    }
    if (pv.snippet && !body.querySelector(".preview-card-snippet")) {
      const snip = document.createElement("div");
      snip.className = "preview-card-snippet";
      snip.textContent = pv.snippet;
      const urlLine = body.querySelector(".preview-card-url");
      if (urlLine) {
        body.insertBefore(snip, urlLine);
      } else {
        body.appendChild(snip);
      }
    }
  });
}

function renderLinkPreviewPopoverDom(
  anchor: HTMLElement,
  payload: HoverPopoverPayload,
  container: HTMLElement,
  actions: ChatActions
): void {
  if (!anchor.isConnected) {
    closeChatLinkPreviewPopover();
    return;
  }
  activeHoverActions = actions;
  let pop = document.getElementById(LINK_PREVIEW_POPOVER_ID) as HTMLElement | null;
  if (!pop) {
    pop = document.createElement("div");
    pop.id = LINK_PREVIEW_POPOVER_ID;
    pop.className = "link-preview-popover cite-pop glass";
    pop.setAttribute("role", "tooltip");
    pop.addEventListener("mouseenter", () => {
      if (linkPreviewCloseTimer !== null) {
        window.clearTimeout(linkPreviewCloseTimer);
        linkPreviewCloseTimer = null;
      }
    });
    pop.addEventListener("mouseleave", () => {
      scheduleCloseLinkPreviewPopover(130);
    });
    document.body.appendChild(pop);
  }

  const headIconHtml =
    payload.kind === "brain"
      ? icon("brain", "ico-sm")
      : payload.url
        ? renderSiteFaviconHtml(
            payload.url,
            payload.grounded === false ? undefined : payload.favicon_url,
            "globe",
            payload.grounded === false ? { cacheOnly: true } : undefined
          )
        : icon("globe", "ico-sm");

  const mediaHtml = payload.image_url
    ? `<div class="link-preview-media"><img class="link-preview-thumb" src="${escapeHtml(payload.image_url)}" alt="" referrerpolicy="no-referrer" /></div>`
    : "";
  const snippetHtml = payload.snippet
    ? `<div class="link-preview-snippet">${escapeHtml(payload.snippet)}</div>`
    : payload.loading
      ? `<div class="link-preview-snippet">${escapeHtml(t("chat.preview_loading"))}</div>`
      : "";

  pop.innerHTML = `
    ${mediaHtml}
    <div class="link-preview-body">
      <div class="link-preview-head">
        ${headIconHtml}
        <span class="link-preview-dom">${escapeHtml(payload.domain)}</span>
        ${payload.badge ? `<span class="link-preview-badge">${escapeHtml(payload.badge)}</span>` : ""}
      </div>
      <div class="link-preview-title">${escapeHtml(payload.title)}</div>
      ${snippetHtml}
      <div class="link-preview-foot">
        <span class="link-preview-url">${escapeHtml(payload.displayUrl)}</span>
        <span>${escapeHtml(payload.hint)}</span>
      </div>
    </div>
  `;

  bindFaviconFallbacks(pop);
  const thumb = pop.querySelector("img.link-preview-thumb") as HTMLImageElement | null;
  if (thumb) {
    thumb.addEventListener(
      "error",
      () => {
        thumb.closest(".link-preview-media")?.remove();
        if (pop && anchor.isConnected) {
          positionPopoverAroundTrigger(pop, anchor);
        }
      },
      { once: true }
    );
  }

  pop.onclick = (e) => {
    if (payload.url) {
      activeHoverActions?.onOpenUrlAsTab(payload.url, payload.title, shouldActivateOnClick(e));
    } else if (payload.kind === "brain" && payload.brainSlug) {
      activeHoverActions?.onClickBrainCitation?.(payload.brainSlug, payload.brainLabel || "");
    } else if (typeof payload.citationIndex === "number") {
      activeHoverActions?.onClickCitation(payload.citationIndex, payload.sourceId ?? null);
    }
    closeChatLinkPreviewPopover();
  };

  pop.style.visibility = "hidden";
  positionPopoverAroundTrigger(pop, anchor);
  pop.style.visibility = "visible";

  if (payload.url && payload.grounded === true && (!payload.image_url || !payload.snippet)) {
    const urlKey = normalizePreviewUrlKey(payload.url);
    if (!hoverEnrichAttempted.has(urlKey)) {
      hoverEnrichAttempted.add(urlKey);
      const reqUrl = payload.url;
      void sidecarEnrichUrlPreviews(
        [{ url: reqUrl, title: payload.title, domain: payload.domain }],
        true
      ).then((previews) => {
        const values = Object.values(previews);
        if (values.length === 0) {
          const curPop = document.getElementById(LINK_PREVIEW_POPOVER_ID);
          if (curPop && activeHoverKey === urlKey) {
            const updated = buildHoverPopoverPayload(anchor);
            if (updated) {
              updated.loading = false;
              renderLinkPreviewPopoverDom(anchor, updated, container, actions);
            }
          }
          return;
        }
        cacheUrlPreviews(values);
        const origNow = state.activeDetail?.conversation.origin ?? "chat";
        if (!isChatArtifactsEnabled() || origNow === "mail" || origNow === "news" || origNow === "news_perspectives") {
          for (const pv of values) {
            patchPreviewCardsInContainer(container, pv);
          }
        }
        if (
          document.getElementById(LINK_PREVIEW_POPOVER_ID) &&
          activeHoverKey === urlKey &&
          anchor.isConnected
        ) {
          const refreshed = buildHoverPopoverPayload(anchor);
          if (refreshed) {
            refreshed.loading = false;
            renderLinkPreviewPopoverDom(anchor, refreshed, container, actions);
          }
        }
      });
    }
  }
}

function makeChatImageId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `img-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

export function extractImageFilesFromDataTransfer(
  dt: DataTransfer | null
): File[] {
  if (!dt) return [];
  const files: File[] = [];
  const seen = new Set<string>();
  const pushIfImage = (file: File | null | undefined) => {
    if (!file) return;
    const isImageMime = file.type.startsWith("image/");
    const hasImageExt = /\.(png|jpe?g|webp|gif|bmp|ico|svg)$/i.test(
      file.name || ""
    );
    if (!isImageMime && !hasImageExt) return;
    const sig = `${file.name}:${file.size}:${file.type}:${file.lastModified}`;
    if (seen.has(sig)) return;
    seen.add(sig);
    files.push(file);
  };
  if (dt.items) {
    for (let i = 0; i < dt.items.length; i += 1) {
      const item = dt.items[i];
      if (item.kind === "file") {
        pushIfImage(item.getAsFile());
      }
    }
  }
  if (dt.files) {
    for (let i = 0; i < dt.files.length; i += 1) {
      pushIfImage(dt.files[i]);
    }
  }
  return files;
}

export function isSupportedSettingsConfigFile(file: File | null | undefined): boolean {
  if (!file) return false;
  const name = (file.name || "").toLowerCase();
  const base = name.split(/[\\/]/).pop() ?? name;
  return (
    base === ".env" ||
    base.startsWith(".env.") ||
    /\.(json|env|txt|toml|conf|cfg|ini)$/i.test(base)
  );
}

export function extractSettingsConfigFilesFromDataTransfer(
  dt: DataTransfer | null
): File[] {
  if (!dt) return [];
  const files: File[] = [];
  const seen = new Set<string>();
  const pushIfConfig = (file: File | null | undefined) => {
    if (!file || !isSupportedSettingsConfigFile(file)) return;
    const sig = `${file.name}:${file.size}:${file.type}:${file.lastModified}`;
    if (seen.has(sig)) return;
    seen.add(sig);
    files.push(file);
  };
  if (dt.items) {
    for (let i = 0; i < dt.items.length; i += 1) {
      const item = dt.items[i];
      if (item.kind === "file") {
        pushIfConfig(item.getAsFile());
      }
    }
  }
  if (dt.files) {
    for (let i = 0; i < dt.files.length; i += 1) {
      pushIfConfig(dt.files[i]);
    }
  }
  return files;
}

function readBlobAsDataUrl(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result === "string") {
        resolve(reader.result);
      } else {
        reject(new Error("Could not read image data."));
      }
    };
    reader.onerror = () => {
      reject(reader.error ?? new Error("Could not read image file."));
    };
    reader.readAsDataURL(blob);
  });
}

function loadImageElement(src: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error("Could not decode image."));
    img.src = src;
  });
}

export async function readAndNormalizeImageFile(
  file: File
): Promise<ChatImageAttachment> {
  const rawDataUrl = await readBlobAsDataUrl(file);
  const rawMime = file.type || "image/png";
  const name = file.name?.trim() || "pasted-image.png";

  const img = await loadImageElement(rawDataUrl);
  const width = img.naturalWidth || img.width || 0;
  const height = img.naturalHeight || img.height || 0;

  const needsResize =
    width > MAX_CHAT_IMAGE_DIM || height > MAX_CHAT_IMAGE_DIM;
  const needsFormatNorm = !SUPPORTED_DIRECT_IMAGE_MIMES.has(rawMime);
  const needsSizeCompress = file.size > MAX_CHAT_IMAGE_BYTES;

  if (
    (needsResize || needsFormatNorm || needsSizeCompress) &&
    width > 0 &&
    height > 0
  ) {
    const scale = Math.min(1, MAX_CHAT_IMAGE_DIM / Math.max(width, height));
    const targetW = Math.max(1, Math.round(width * scale));
    const targetH = Math.max(1, Math.round(height * scale));
    const canvas = document.createElement("canvas");
    canvas.width = targetW;
    canvas.height = targetH;
    const ctx = canvas.getContext("2d");
    if (ctx) {
      ctx.drawImage(img, 0, 0, targetW, targetH);
      const outMime =
        rawMime === "image/png" && !needsSizeCompress
          ? "image/png"
          : rawMime === "image/webp"
            ? "image/webp"
            : needsFormatNorm && !needsSizeCompress
              ? "image/png"
              : "image/jpeg";
      const quality = outMime === "image/png" ? undefined : 0.88;
      let outUrl = canvas.toDataURL(outMime, quality);
      if (
        outMime === "image/png" &&
        outUrl.length > MAX_CHAT_IMAGE_BYTES * 1.4
      ) {
        outUrl = canvas.toDataURL("image/jpeg", 0.86);
      }
      const approxBytes = Math.round(
        (outUrl.split(",")[1]?.length ?? 0) * 0.75
      );
      const semiIdx = outUrl.indexOf(";");
      const finalMime = semiIdx > 5 ? outUrl.slice(5, semiIdx) : outMime;
      return {
        id: makeChatImageId(),
        name,
        mime: finalMime,
        data_url: outUrl,
        width: targetW,
        height: targetH,
        size: approxBytes || file.size,
      };
    }
  }

  return {
    id: makeChatImageId(),
    name,
    mime: rawMime,
    data_url: rawDataUrl,
    width: width || undefined,
    height: height || undefined,
    size: file.size || undefined,
  };
}

function reRenderPreservingDraft(
  container?: HTMLElement | null,
  actions?: ChatActions,
  focusInput = true
): void {
  const target =
    container ??
    (document
      .getElementById("chat-composer-input")
      ?.closest(
        "#chat-main-container, #site-tab-agent-rail, #compare-agent-rail"
      ) as HTMLElement | null);
  if (!target || !actions) return;

  const prevInput = target.querySelector(
    "#chat-composer-input"
  ) as HTMLTextAreaElement | null;
  const draftText = prevInput ? prevInput.value : "";
  const selStart = prevInput?.selectionStart ?? draftText.length;
  const selEnd = prevInput?.selectionEnd ?? draftText.length;
  const wasFocused = Boolean(prevInput && document.activeElement === prevInput);

  renderChatPanel(target, actions);

  const nextInput = target.querySelector(
    "#chat-composer-input"
  ) as HTMLTextAreaElement | null;
  if (nextInput) {
    if (draftText && !nextInput.value) {
      nextInput.value = draftText;
    }
    if (nextInput.value) {
      nextInput.style.height = "auto";
      nextInput.style.height = `${Math.min(140, nextInput.scrollHeight)}px`;
    }
    if (focusInput || wasFocused) {
      nextInput.focus();
      try {
        nextInput.setSelectionRange(selStart, selEnd);
      } catch {
        // Ignore selection errors if not focusable.
      }
    }
  }
}

export async function addChatImageFiles(
  files: File[],
  convId: string,
  container?: HTMLElement | null,
  actions?: ChatActions
): Promise<void> {
  if (!convId || files.length === 0) return;

  const existing = state.pendingChatImagesByConv[convId] ?? [];
  const remaining = Math.max(0, MAX_CHAT_IMAGES - existing.length);
  if (remaining === 0) {
    state.chatImageNotice = t("chat.err_max_images", { max: MAX_CHAT_IMAGES });
    reRenderPreservingDraft(container, actions);
    return;
  }

  const toProcess = files.slice(0, remaining);
  const droppedCount = files.length - toProcess.length;
  const added: ChatImageAttachment[] = [];
  let failedCount = 0;

  for (const file of toProcess) {
    try {
      added.push(await readAndNormalizeImageFile(file));
    } catch {
      failedCount += 1;
    }
  }

  if (added.length > 0) {
    state.pendingChatImagesByConv[convId] = [...existing, ...added];
  }

  if (droppedCount > 0 && failedCount > 0) {
    state.chatImageNotice = t("chat.err_attached_skipped", {
      max: MAX_CHAT_IMAGES,
      count: failedCount,
    });
  } else if (droppedCount > 0) {
    state.chatImageNotice = t("chat.err_max_images_dropped", {
      max: MAX_CHAT_IMAGES,
      dropped: droppedCount,
    });
  } else if (failedCount > 0) {
    state.chatImageNotice = t("chat.err_unreadable_images", {
      count: failedCount,
    });
  } else {
    state.chatImageNotice = "";
  }

  reRenderPreservingDraft(container, actions);
}

export function renderChatImagePreviewOverlay(): void {
  const existing = document.getElementById(CHAT_IMAGE_PREVIEW_OVERLAY_ID);
  const img = state.chatImagePreview;
  if (!img || isAppLocked()) {
    existing?.remove();
    scheduleWebviewLayoutSync();
    return;
  }

  let overlay = existing as HTMLDivElement | null;
  if (!overlay) {
    overlay = document.createElement("div");
    overlay.id = CHAT_IMAGE_PREVIEW_OVERLAY_ID;
    overlay.className = "modal-backdrop";
    document.body.appendChild(overlay);
  }

  const metaParts: string[] = [];
  if (img.width && img.height) metaParts.push(`${img.width}x${img.height}`);
  if (img.size) {
    metaParts.push(t("mail.att_kb", { size: Math.max(1, Math.round(img.size / 1024)) }));
  }
  const metaLabel = metaParts.length > 0 ? ` (${metaParts.join(", ")})` : "";
  const imgName = img.name || t("chat.img_attached_fallback");

  overlay.innerHTML = `
    <div class="card img-preview-modal" role="dialog" aria-modal="true" aria-label="${escapeHtml(t("chat.img_preview_aria"))}">
      <div class="card-h">
        ${icon("image", "ico-sm")}
        <b class="truncate">${escapeHtml(imgName + metaLabel)}</b>
        <button
          id="chat-image-preview-close"
          class="ibtn end"
          type="button"
          title="${escapeHtml(t("chat.img_close_preview_esc"))}"
          aria-label="${escapeHtml(t("chat.img_close_preview"))}"
        >
          ${icon("x", "ico-sm")}
        </button>
      </div>
      <div class="img-preview-stage">
        <img class="img-preview-full" src="${escapeHtml(img.data_url)}" alt="${escapeHtml(imgName)}" />
      </div>
    </div>
  `;

  overlay.onclick = (e) => {
    if (e.target === overlay) {
      state.chatImagePreview = null;
      renderChatImagePreviewOverlay();
    }
  };
  overlay
    .querySelector("#chat-image-preview-close")
    ?.addEventListener("click", () => {
      state.chatImagePreview = null;
      renderChatImagePreviewOverlay();
    });

  scheduleWebviewLayoutSync();
}

export interface ChatActions {
  onSendMessage: (
    text: string,
    images?: ChatImageAttachment[],
    stagedFiles?: StagedSettingsFile[]
  ) => void;
  onStopStreaming?: (convId?: string) => void;
  onRetryMessage?: (text: string, images?: ChatImageAttachment[], msgId?: string) => void;
  onRerunNoPersonalization?: (text: string, msgId?: string) => void;
  onClarifyCardChoice?: (
    msgId: string,
    cardId: string,
    choiceValue: string,
    choiceLabel?: string
  ) => void;
  onSearchAgainShopping?: (query: string) => void;
  onDismissShopSource?: (msgId: string, artifactId: string, domain: string) => void;
  onStageConfigFiles?: (files: File[], convId: string) => Promise<void>;
  onSettingsCardCreateProfile?: (msgId: string, cardId: string, name: string, pin: string) => Promise<void>;
  onSettingsCardUnlockProfile?: (msgId: string, cardId: string, profileId: string, pin: string, useKeychain?: boolean) => Promise<void>;
  onSettingsCardGoogleSaveJson?: (msgId: string, cardId: string, rawJson: string) => Promise<void>;
  onSettingsCardGoogleStartLogin?: (msgId: string, cardId: string, existing?: { session_id?: string; auth_url?: string }) => Promise<void>;
  onSettingsCardGoogleConnectGmail?: (msgId: string, cardId: string) => Promise<void>;
  onSettingsCardGoogleRefresh?: (msgId: string, cardId: string) => Promise<void>;
  onSettingsCardSaveApiKey?: (msgId: string, cardId: string, providerId: string, apiKey: string) => Promise<void>;
  onSettingsCardAddMail?: (msgId: string, cardId: string, payload: Record<string, unknown>) => Promise<void>;
  onSettingsCardSaveProvider?: (msgId: string, cardId: string, payload: Record<string, unknown>) => Promise<void>;
  onSettingsCardConfirmGate?: (msgId: string, cardId: string, confirmToken: string, pin?: string, alwaysAllow?: boolean) => Promise<void>;
  onSettingsCardCancelGate?: (msgId: string, cardId: string) => void;
  onSettingsCardTranslateLanguage?: (msgId: string, cardId: string, lang: string, force?: boolean) => Promise<void>;
  onSettingsCardSwitchLanguage?: (msgId: string, cardId: string, lang: string) => Promise<void>;
  onSettingsCardCancelLanguage?: (msgId: string, cardId: string, lang: string) => Promise<void>;
  onSettingsCardToggleAutoCheck?: (msgId: string, cardId: string, enabled: boolean) => Promise<void> | void;
  onSettingsCardToggleAutoDownload?: (msgId: string, cardId: string, enabled: boolean) => Promise<void> | void;
  onSettingsCardCheckUpdate?: (msgId: string, cardId: string) => Promise<void> | void;
  onSettingsCardInstallUpdate?: (msgId: string, cardId: string) => Promise<void> | void;
  onSettingsCardSetAppearance?: (msgId: string, cardId: string, patch: { theme?: UiThemePref; layout?: UiLayoutPref }) => Promise<void> | void;
  onSettingsCardOpenFeedback?: (kind?: "bug" | "feature" | "support", subject?: string) => void;
  onSettingsCardTelemetrySync?: (msgId: string, cardId: string, action: "refresh" | "sync" | "disable") => Promise<void> | void;
  onSettingsCardUpdateContentTranslation?: (msgId: string, cardId: string, patch: { auto_translate_mail?: boolean; mail_include_promos_pings?: boolean; auto_translate_news?: boolean }) => Promise<void> | void;
  onSettingsCardOpenLockSettings?: () => void;
  onSettingsCardOpenDeviceUnlock?: (profileId: string) => void;
  /** v0.7.11: generic Settings deep link (accordion key + scroll / focus target id) for chat cards. */
  onSettingsCardOpenSettingsSection?: (section: string, target: string) => void;
  onChangeModel: (model: LocalModelId) => void;
  onUsePlanckInstead?: (text: string, msgId?: string) => void;
  onApplyRoutingSuggestion?: (
    kind: "enable_web" | "enable_mail" | "switch_model",
    model: string,
    prompt: string,
    msgId?: string
  ) => void;
  onOpenModelsSettings?: () => void;
  onFlaggedCitationClick?: (
    citeLabel: string,
    kind: "src" | "brain" | "unsourced",
    msgId?: string
  ) => void;
  onToggleWeb: () => void;
  onToggleMail?: () => void;
  onToggleDrives?: () => void;
  onOpenDrivesFiles?: () => void;
  onOpenNotesList?: () => void;
  onToggleVoicePrompt?: () => void;
  onStartInlineCompose?: () => void;
  onPopoutInlineCompose?: (draft: MailComposeDraft) => void;
  onComposeDraftUpdated?: (msgId: string, draft: MailComposeDraft) => void;
  onComposeSent?: (draft: MailComposeDraft) => void;
  onToast?: (msg: string, variant?: "info" | "danger") => void;
  onNewsTrustDelta?: (msgId: string, domain: string, delta: number) => void;
  onOpenNewsLane?: (lane: string) => void;
  onShowMoreInNews?: (query: string) => void;
  onCompareNewsUrls?: (urls: Array<{ url: string; title: string }>) => Promise<void>;
  onOpenNewsReader?: (articleId: string, clusterId?: string) => void;
  onAskInNewsChat?: (prompt: string) => Promise<void>;
  onOpenNewsSettings?: (targetTab?: string) => void;
  onNewsSettingsToggleFeed?: (
    msgId: string,
    cardId: string,
    domain: string,
    enabled: boolean,
    feedUrl?: string,
    title?: string,
    language?: string,
    topicTags?: string[]
  ) => Promise<void>;
  onOpenTopicPerspectives?: (topic: string, clusterId?: string, followedStoryId?: string) => Promise<void>;
  onNewsSettingsTrackTopic?: (
    msgId: string,
    cardId: string,
    name: string,
    keywords: string[]
  ) => Promise<void>;
  onNewsSettingsSetTrust?: (
    msgId: string,
    cardId: string,
    domain: string,
    personalScore: number | null
  ) => Promise<void>;
  onNewsSettingsAddFeedUrl?: (
    msgId: string,
    cardId: string,
    feedUrl: string,
    title?: string,
    domain?: string
  ) => Promise<void>;
  onNewsSettingsSyncFeeds?: (msgId: string, cardId: string) => Promise<void>;
  onClickCitation: (citationIndex: number, sourceId: string | null) => void;
  onClickBrainCitation?: (slug: string, citeLabel: string) => void;
  onOpenUrlAsTab: (url: string, title: string, activate?: boolean) => void;
  onSelectTab?: (tabId: string) => void;
  onCloseTab?: (tabId: string) => void;
  onNewTab?: () => void;
  onRecaptureTab?: (tabId: string) => void;
  onRecaptureAllTabs?: () => void;
  onAcceptProposal?: (proposalId: string, msgId: string) => void;
  onRejectProposal?: (proposalId: string, msgId: string) => void;
  onRunComparer?: () => void;
  onWatchAnswer?: (msgId: string, content: string) => void;
  onSaveMsgToNote?: (msgId: string) => void;
  onSaveSourceToNote?: (payload: { url: string; title: string; quote: string }) => void;
  onSaveAsSkill?: (payload: { taskId?: string; msgId?: string }) => void;
  onSaveFailureAsEval?: (msgId: string) => void;
  onStopTask?: (taskId: string, stopToken: string) => void;
  onConfirmTaskStep?: (taskId: string, stepId: string, confirmToken: string) => void;
  onCancelTaskStep?: (taskId: string, stepId: string) => void;
  onOpenEmailTab?: (messageId: string, subject: string) => void;
  onOpenComposeTab?: (seed?: {
    account_id?: string;
    to?: string;
    cc?: string;
    subject?: string;
    body?: string;
    in_reply_to?: string;
    references?: string;
    reply_to_message_id?: string;
  }) => void;
  onBindEmailReader?: (
    messageId: string,
    detailObj: Record<string, unknown> | undefined,
    scopeEl?: HTMLElement
  ) => void;
  onPrepareUnsubscribe?: (messageId: string, senderName: string) => void;
  onArchiveSenderFromTask?: (taskId: string, senderEmail: string) => void;
  onPreviewMailAttachment?: (messageId: string, partId: string) => void;
  onDownloadMailAttachment?: (messageId: string, partId: string) => void;
}

export function renderChatPanel(
  container: HTMLElement,
  actions: ChatActions
): void {
  const detail = state.activeDetail;
  if (!detail) {
    container.innerHTML = "";
    return;
  }

  const convId = detail.conversation.id;
  const convStream = getActiveStream(convId);
  const isStreamingHere = Boolean(convStream);

  const prevListEl = container.querySelector(
    "#chat-messages-list"
  ) as HTMLElement | null;
  const isSameConv = state.chatLastRenderedConvId === convId;
  const prevScrollTop = prevListEl?.scrollTop ?? 0;
  const prevWasNearBottom =
    !prevListEl ||
    prevListEl.scrollHeight - prevListEl.scrollTop - prevListEl.clientHeight <=
      140;
  const restoredForConv =
    pendingChatScrollRestore &&
    pendingChatScrollRestore.convId === convId &&
    !state.chatPinToBottom
      ? pendingChatScrollRestore.scrollTop
      : null;
  if (restoredForConv !== null) {
    pendingChatScrollRestore = null;
  }
  const shouldStickToBottom =
    restoredForConv === null &&
    (!isSameConv || !prevListEl || isStreamingHere || state.chatPinToBottom || prevWasNearBottom);
  state.chatLastRenderedConvId = convId;

  const existingInput = container.querySelector(
    "#chat-composer-input"
  ) as HTMLTextAreaElement | HTMLInputElement | null;
  const wasFocused =
    Boolean(existingInput) && document.activeElement === existingInput;
  const preservedValue = existingInput?.value ?? "";
  const preservedSelection =
    existingInput?.selectionStart ?? preservedValue.length;

  const messages = detail.messages;
  const activeTabSources = getActiveTabSources(detail);
  const elapsedSec =
    convStream && convStream.startedAt > 0
      ? ((Date.now() - convStream.startedAt) / 1000).toFixed(1)
      : "0.0";
  const phaseLabel = convStream?.phase || t("chat.phase_processing");
  const statusLineText =
    convStream?.status || t("chat.status_in_progress");

  const pendingImages = state.pendingChatImagesByConv[convId] ?? [];
  const pendingStagedFiles = state.pendingStagedFilesByConv[convId] ?? [];
  const isSettingsOrigin = detail.conversation.origin === "settings";
  const isNewsSettingsConv = detail.conversation.origin === "news_settings";
  const isSettingsConv = isSettingsOrigin || isNewsSettingsConv;
  const pendingImagesHtml =
    pendingImages.length > 0
      ? `<div class="composer-images" aria-label="${escapeHtml(t("chat.attached_images_aria"))}">${pendingImages
          .map(
            (img, idx) => `
              <div class="composer-img-item">
                <button
                  type="button"
                  class="composer-img-thumb"
                  data-preview-pending-img="${escapeHtml(img.id)}"
                  title="${escapeHtml(t("chat.preview_img_title", { name: img.name || t("chat.img_indexed", { idx: idx + 1 }) }))}"
                  aria-label="${escapeHtml(t("chat.preview_img_title", { name: img.name || t("chat.img_indexed", { idx: idx + 1 }) }))}"
                >
                  <img src="${escapeHtml(img.data_url)}" alt="${escapeHtml(img.name || t("chat.img_attached_indexed", { idx: idx + 1 }))}" />
                </button>
                <button
                  type="button"
                  class="ibtn ibtn--s"
                  data-remove-pending-img="${escapeHtml(img.id)}"
                  title="${escapeHtml(t("chat.remove_img"))}"
                  aria-label="${escapeHtml(t("chat.remove_img"))}"
                >
                  ${icon("x", "ico-xs")}
                </button>
              </div>`
          )
          .join("")}</div>`
      : "";
  const imageNoticeHtml = state.chatImageNotice
    ? `<div class="composer-img-notice">${escapeHtml(state.chatImageNotice)}</div>`
    : "";

  const offlineNotice = !state.sidecar.online
    ? t("chat.offline_notice")
    : isStreamingHere
      ? statusLineText
      : pendingStagedFiles.length > 0
        ? tCount("chat.ph_staged_files", pendingStagedFiles.length)
        : pendingImages.length > 0
          ? tCount("chat.ph_attached_images", pendingImages.length)
          : isNewsSettingsConv
            ? t("chat.ph_news_settings")
            : isSettingsOrigin
              ? t("chat.ph_settings")
            : activeTabSources.length > 0
              ? tCount("chat.ph_tabs", activeTabSources.length)
              : t("chat.ph_default");

  const chatWebEnabled = isEffectiveWebEnabledForConv(
    convId,
    detail.conversation.origin
  );
  const readableTabSources = activeTabSources.filter((s) => s.textChars > 0);
  const allOpenTabsEmpty =
    activeTabSources.length > 0 && readableTabSources.length === 0;

  const emptyContextBannerHtml =
    allOpenTabsEmpty && !chatWebEnabled && !isStreamingHere
      ? `
        <div class="composer-ctx-warn">
          <span>${escapeHtml(t("chat.ctx_empty_warn"))}</span>
          <button id="chat-recapture-all-btn" class="btn btn--ghost btn--s" type="button">${escapeHtml(t("sources.recapture"))}</button>
          <button id="chat-enable-web-banner-btn" class="btn btn--ghost btn--s" type="button">${escapeHtml(t("chat.enable_web_search"))}</button>
        </div>
      `
      : "";

  const visibleContextSources =
    state.composerContextExpanded || activeTabSources.length <= 2
      ? activeTabSources
      : activeTabSources.slice(0, 2);
  const collapsedExtraCount =
    !state.composerContextExpanded && activeTabSources.length > 2
      ? activeTabSources.length - 2
      : 0;

  const renderContextPillHtml = (item: (typeof activeTabSources)[number]) => {
    const stat = state.sourceStats[item.sourceId];
    const charsCaptured = stat?.chars_captured ?? item.textChars;
    const captureMode = stat?.capture_mode ?? item.captureMode;
    const isEmpty = charsCaptured === 0;
    const isActive = state.activeTabId === item.tab.id;
    const modeLabel = captureMode === "fetch" ? t("sources.public_fetch") : "";
    const cutLabel = stat?.was_cut ? t("chat.cut_suffix") : "";
    const tooltipText = isEmpty
      ? t("chat.pill_empty_title", { title: item.title, url: item.url })
      : captureMode === "fetch"
        ? t("chat.pill_fetch_title", {
            chars: charsCaptured.toLocaleString(),
            mode: modeLabel,
            cut: cutLabel,
          })
        : t("chat.pill_tab_title", {
            title: item.title,
            url: item.url,
            chars: charsCaptured.toLocaleString(),
            mode: modeLabel,
            cut: cutLabel,
          });

    return `
      <div
        class="chip ${isActive ?"is-on" : ""} ${isEmpty ? "muted" : ""}"
        data-pill-tab-id="${escapeHtml(item.tab.id)}"
        title="${escapeHtml(tooltipText)}"
      >
        <span>${isEmpty ? "-" : `[${item.citeIndex ?? item.index}]`}</span>
        <span class="truncate">${escapeHtml(item.domain)}${isEmpty ? escapeHtml(t("chat.pill_empty_suffix")) : ""}</span>
        ${
          isEmpty
            ? `<button class="btn btn--ghost btn--s" type="button" data-pill-recapture-tab-id="${escapeHtml(item.tab.id)}" title="${escapeHtml(t("chat.recapture_page"))}">${escapeHtml(t("common.retry"))}</button>`
            : ""
        }
        <button
          class="composer-pill-close"
          type="button"
          data-pill-close-tab-id="${escapeHtml(item.tab.id)}"
          title="${escapeHtml(t("chat.close_tab_ctx"))}"
        >${icon("x", "ico-sm")}</button>
      </div>
    `;
  };

  const stagedFilePillsHtml = pendingStagedFiles
    .map(
      (sf) => `
      <div
        class="chip is-on"
        data-staged-id="${escapeHtml(sf.staging_id)}"
        title="${escapeHtml(t("chat.staged_file_title", { filename: sf.filename, kind: sf.detected_kind }))}"
      >
        ${icon("doc", "ico-sm")}
        <span class="truncate">${escapeHtml(sf.filename)} · ${escapeHtml(sf.summary)}</span>
        <button
          class="composer-pill-close"
          type="button"
          data-remove-staged-file="${escapeHtml(sf.staging_id)}"
          title="${escapeHtml(t("chat.remove_staged_file"))}"
        >${icon("x", "ico-sm")}</button>
      </div>
    `
    )
    .join("");

  const visibleSourcesInComposer = isSettingsConv ? [] : visibleContextSources;
  const ctxActionBtnCls = "btn btn--secondary btn--s";
  const contextPillsHtml =
    (isSettingsConv ? 0 : activeTabSources.length) === 0 && pendingStagedFiles.length === 0
      ? ""
      : `
        <div class="composer-ctx">
          ${stagedFilePillsHtml}
          ${visibleSourcesInComposer.map(renderContextPillHtml).join("")}
          ${
            !isSettingsConv && collapsedExtraCount > 0
              ? `<button id="chat-context-expand-btn" class="${ctxActionBtnCls}" type="button">${escapeHtml(t("chat.ctx_more", { count: collapsedExtraCount }))}</button>`
              : !isSettingsConv && activeTabSources.length > 2
                ? `<button id="chat-context-expand-btn" class="${ctxActionBtnCls}" type="button">${escapeHtml(t("chat.ctx_fewer"))}</button>`
                : ""
          }
          ${
            !isSettingsConv
              ? `<button id="chat-context-add-tab-btn" class="${ctxActionBtnCls}" type="button" title="${escapeHtml(t("chat.ctx_add_tab_title"))}">${icon("plus", "ico-sm")}<span>${escapeHtml(t("chat.tab_label"))}</span></button>`
              : ""
          }
          ${
            !isSettingsConv && activeTabSources.length >= 2
              ? `<button id="chat-compare-these-btn" class="${ctxActionBtnCls}" type="button" title="${escapeHtml(t("top.compare_these_title"))}">${icon("compare", "ico-sm")}<span>${escapeHtml(t("common.compare"))}</span></button>`
              : ""
          }
        </div>
        ${emptyContextBannerHtml}
      `;

  const stepsHtml = (convStream?.steps ?? [])
    .map(
      (step, idx) =>
        `<div class="stream-step">${escapeHtml(idx === (convStream?.steps.length ?? 0) - 1 ? t("chat.step_now") : t("chat.step_done"))} · ${escapeHtml(step)}</div>`
    )
    .join("");

  const isMailConv = detail.conversation.origin === "mail";
  const isNewsConv = detail.conversation.origin === "news";
  const isDrivesConv = detail.conversation.origin === "drives";
  const isNotesConv = detail.conversation.origin === "notes";
  const mailEffectiveOn = isMailConv || state.mailContextEnabled;
  const drivesEffectiveOn = isDrivesConv || state.drivesContextEnabled;
  const triageSourceIds = state.mailTriageSources.map((s) => s.id);
  const mailSuggestionsHtml =
    isMailConv && !isStreamingHere
      ? `
        <div class="sugg">
          <button class="${ctxActionBtnCls}" type="button" data-chat-suggest="what do I need to deal with today?">${escapeHtml(t("chat.sugg_mail_today"))}</button>
          <button class="${ctxActionBtnCls}" type="button" data-chat-suggest="summarize unread">${escapeHtml(t("chat.sugg_mail_unread"))}</button>
          <button class="${ctxActionBtnCls}" type="button" data-chat-suggest="draft a reply to [1]">${escapeHtml(t("chat.sugg_mail_reply"))}</button>
          <button class="${ctxActionBtnCls}" type="button" data-chat-compose-inline="1">${icon("compose", "ico-sm")}<span>${escapeHtml(t("mail.compose_heading"))}</span></button>
        </div>
      `
      : isNewsConv && !isStreamingHere
        ? `
        <div class="sugg">
          <button class="${ctxActionBtnCls}" type="button" data-chat-suggest="What are today's top corroborated European news stories?">${escapeHtml(t("chat.sugg_news_eu"))}</button>
          <button class="${ctxActionBtnCls}" type="button" data-chat-suggest="Compare perspectives on current global energy &amp; grid policy news">${escapeHtml(t("chat.sugg_news_persp"))}</button>
          <button class="${ctxActionBtnCls}" type="button" data-news-jump-lane="stories">${escapeHtml(t("chat.sugg_news_stories"))}</button>
          <button class="${ctxActionBtnCls}" type="button" data-news-jump-lane="tracked">${escapeHtml(t("chat.sugg_news_tracked"))}</button>
          <button class="${ctxActionBtnCls}" type="button" data-open-news-settings="chat">${escapeHtml(t("chat.sugg_news_settings"))}</button>
        </div>
      `
        : isDrivesConv && !isStreamingHere
          ? (() => {
              const dp = getConfiguredDriveProviders();
              const sheetPrompt =
                dp.gdrive && dp.onedrive
                  ? "List spreadsheets across Google Drive and OneDrive"
                  : dp.onedrive
                    ? "List spreadsheets in OneDrive"
                    : "List spreadsheets in Google Drive";
              const sheetLabel =
                dp.gdrive && dp.onedrive
                  ? t("chat.sugg_drives_sheets")
                  : t("chat.sugg_drives_sheets_single", {
                      provider: t(
                        dp.onedrive
                          ? "drives.filter_provider_onedrive"
                          : "drives.filter_provider_gdrive"
                      ),
                    });
              return `
        <div class="sugg">
          <button class="${ctxActionBtnCls}" type="button" data-chat-suggest="Summarize my most recent documents">${escapeHtml(t("chat.sugg_drives_recent"))}</button>
          <button class="${ctxActionBtnCls}" type="button" data-chat-suggest="What documents were shared with me recently?">${escapeHtml(t("chat.sugg_drives_shared"))}</button>
          <button class="${ctxActionBtnCls}" type="button" data-chat-suggest="${escapeHtml(sheetPrompt)}">${escapeHtml(sheetLabel)}</button>
          <button class="${ctxActionBtnCls}" type="button" data-drives-jump-files="1">${icon("folder", "ico-sm")}<span>${escapeHtml(t("chat.sugg_drives_browse"))}</span></button>
        </div>
      `;
            })()
          : isNotesConv && !isStreamingHere
            ? `
        <div class="sugg">
          <button class="${ctxActionBtnCls}" type="button" data-chat-suggest="Summarize my recent meeting notes">${escapeHtml(t("chat.sugg_notes_recent"))}</button>
          <button class="${ctxActionBtnCls}" type="button" data-chat-suggest="What open action items do I have across my notes?">${escapeHtml(t("chat.sugg_notes_actions"))}</button>
          <button class="${ctxActionBtnCls}" type="button" data-chat-suggest="Search my voice notes">${escapeHtml(t("chat.sugg_notes_search"))}</button>
          <button class="${ctxActionBtnCls}" type="button" data-notes-jump-list="1">${icon("doc", "ico-sm")}<span>${escapeHtml(t("chat.sugg_notes_browse"))}</span></button>
        </div>
      `
            : isNewsSettingsConv && !isStreamingHere
            ? `
        <div class="sugg">
          <button class="${ctxActionBtnCls}" type="button" data-chat-suggest="Suggest news topics to follow">${escapeHtml(t("chat.sugg_ns_topics"))}</button>
          <button class="${ctxActionBtnCls}" type="button" data-chat-suggest="Suggest trusted news sources and feeds">${escapeHtml(t("chat.sugg_ns_sources"))}</button>
          <button class="${ctxActionBtnCls}" type="button" data-chat-suggest="Suggest German and European news sources">${escapeHtml(t("chat.sugg_ns_de_eu"))}</button>
          <button class="${ctxActionBtnCls}" type="button" data-chat-suggest="Show my current news topics and sources">${escapeHtml(t("chat.sugg_ns_status"))}</button>
          <button class="${ctxActionBtnCls}" type="button" data-open-news-settings="news-settings-manual">${escapeHtml(t("chat.ns_open_manual"))}</button>
        </div>
      `
            : isSettingsOrigin && !isStreamingHere
          ? `
        <div class="sugg">
          <button class="${ctxActionBtnCls}" type="button" data-chat-suggest="Suggest news topics to follow">${escapeHtml(t("chat.sugg_ns_topics"))}</button>
          <button class="${ctxActionBtnCls}" type="button" data-chat-suggest="Suggest trusted news sources and feeds">${escapeHtml(t("chat.sugg_ns_sources"))}</button>
          <button class="${ctxActionBtnCls}" type="button" data-chat-suggest="Show my current news topics and sources">${escapeHtml(t("chat.sugg_ns_status"))}</button>
          <button class="${ctxActionBtnCls}" type="button" data-chat-suggest="Connect a Google account">${escapeHtml(t("chat.sugg_settings_google"))}</button>
          <button class="${ctxActionBtnCls}" type="button" data-chat-suggest="Check Cloud Drives configuration status">${escapeHtml(t("chat.sugg_settings_drives"))}</button>
          <button class="${ctxActionBtnCls}" type="button" data-chat-suggest="Create a new profile">${escapeHtml(t("chat.sugg_settings_profile"))}</button>
          <button class="${ctxActionBtnCls}" type="button" data-chat-suggest="Add an API key for cloud models">${escapeHtml(t("chat.sugg_settings_apikey"))}</button>
          <button class="${ctxActionBtnCls}" type="button" data-chat-suggest="Configure a mail account">${escapeHtml(t("chat.sugg_settings_mail"))}</button>
          <button class="${ctxActionBtnCls}" type="button" data-open-news-settings="news-settings-manual">${escapeHtml(t("chat.ns_open_manual"))}</button>
        </div>
      `
          : "";

  const convTasks = state.conversationTasks[detail.conversation.id] ?? [];
  const taskCardsHtml = convTasks
    .map((task) => renderTaskCardBlock(task))
    .join("");
  const watchNoticeHtml = state.watchStatusNotice
    ? `<div class="banner">${escapeHtml(state.watchStatusNotice)}</div>`
    : "";

  container.innerHTML = `
    <div class="chat-stage stage">
      <div class="thread-scroll" id="chat-messages-list">
        <div class="thread ${isSettingsConv ?"settings-thread" : ""} enter-stack">
          ${watchNoticeHtml}
          ${
            isMailConv && state.mailTriageOverview
              ? renderMessageBlock(
                  "mail-triage-overview",
                  "assistant",
                  state.mailTriageOverview,
                  t("chat.triage_model"),
                  JSON.stringify(triageSourceIds)
                )
              : ""
          }
          ${
            messages.length === 0 &&
            convTasks.length === 0 &&
            !isStreamingHere &&
            !(isMailConv && state.mailTriageOverview)
              ? `${
                  isNewsConv && state.newsTopics.length === 0
                    ? `<div class="card inset news-onboard-banner">
                        <div class="card-h">
                          <b>${escapeHtml(t("news.empty_onboard_banner_title"))}</b>
                          <button type="button" class="btn btn--primary btn--s" data-open-news-settings="chat">${escapeHtml(t("news.open_settings_btn"))}</button>
                        </div>
                        <div class="settings-card-note">${escapeHtml(t("news.empty_onboard_banner_sub"))}</div>
                      </div>`
                    : ""
                }<div class="chat-empty">${escapeHtml(t("chat.empty_conv"))}</div>`
              : messages
                  .map((m) =>
                    renderMessageBlock(
                      m.id,
                      m.role,
                      m.content,
                      m.model,
                      m.source_ids_json,
                      m.cited_sources ?? state.messageCitedSources[m.id],
                      state.messageProposals[m.id] ?? m.proposals,
                      m.citation_check,
                      m.citations_ok,
                      m.citations_flagged,
                      m.findings ?? state.messageFindings[m.id],
                      m.brain_sources ?? state.messageBrainSources[m.id],
                      m.email_cards ?? state.messageEmailCards[m.id],
                      m.answer_meta ?? state.messageAnswerMeta[m.id],
                      m.email_draft,
                      m.images,
                      m.staged_files,
                      m.ui_cards ?? state.messageUiCards[m.id],
                      m.result_shape ?? state.messageResultShape[m.id],
                      m.chat_artifacts ?? state.messageArtifacts[m.id],
                      m.cloud_private_disclosure ?? state.messageCloudDisclosures[m.id],
                      m.routing_suggestions ?? state.messageRoutingSuggestions[m.id],
                      m.search_rewrites ?? state.messageSearchRewrites[m.id],
                      m.search_backends ?? state.messageSearchBackends[m.id]
                    )
                  )
                  .join("")
          }
          ${taskCardsHtml}
          ${
            isStreamingHere && convStream
              ? `
            <div class="msg msg-bot asst stream-box" id="streaming-msg-block" data-streaming-conv-id="${escapeHtml(convId)}">
              <div class="asst-head">
                <span class="mark" aria-hidden="true"></span><span class="meta">${escapeHtml(convStream.model)} · <span id="streaming-phase-badge">${escapeHtml(phaseLabel)}</span> · <span id="streaming-elapsed-timer">${escapeHtml(t("chat.elapsed_s", { sec: elapsedSec }))}</span></span>
              </div>
              <div class="stream stream-live" id="streaming-status-box">
                <div class="stream-now">
                  <span class="dot live"></span>
                  <span id="streaming-status-current" class="truncate">${escapeHtml(statusLineText)}</span>
                </div>
                <div id="streaming-steps-list">${stepsHtml}</div>
              </div>
              <div class="msg-text" id="streaming-msg-text">${escapeHtml(convStream.text)}</div>
              <div id="streaming-artifacts-list">${renderChatArtifactsHtml(`stream-${convId}`, convStream.artifacts)}</div>
            </div>
          `
              : ""
          }
        </div>
      </div>

      ${(() => {
        const models = getAvailableModelsForPicker();
              const cur = models.find((m) => m.id === state.selectedModel);
              const curLabel = cur?.label || state.selectedModel;
              const privacyNote = getModelPrivacySummary(state.selectedModel);
              const isLocalModel = !state.selectedModel.includes(":");
              const isRecordingChat = Boolean(
                state.audioRecording && state.audioVoiceTarget?.target === "chat"
              );
              return `
      <div class="dock">
        <div class="dock-inner">
          ${mailSuggestionsHtml}
          <div id="chat-composer-box" class="composer glass" data-tier="2">
            ${contextPillsHtml}
            ${pendingImagesHtml}
            ${imageNoticeHtml}
            <input
              id="chat-image-file-input"
              type="file"
              accept="${isSettingsConv ? "image/*,.json,.env,.txt,.toml,.conf" : "image/*"}"
              multiple
              class="hidden"
            />
            <textarea
              id="chat-composer-input"
              class="composer-text"
              rows="1"
              spellcheck="false"
              autocorrect="off"
              autocapitalize="off"
              placeholder="${escapeHtml(offlineNotice)}"
              ${isStreamingHere ? "disabled" : ""}
            ></textarea>
            <div class="composer-foot">
              <div class="chips">
                ${
                  !isSettingsConv && activeTabSources.length === 0
                    ? `<button id="chat-context-add-tab-btn" type="button" class="btn btn--secondary btn--s" title="${escapeHtml(t("chat.add_tab_ctx_title"))}">${icon("plus", "ico-sm")}<span>${escapeHtml(t("chat.tab_label"))}</span></button>`
                    : ""
                }
                ${
                  !isSettingsConv
                    ? `
                <button
                  id="chat-web-toggle"
                  type="button"
                  class="btn btn--secondary btn--s ${chatWebEnabled ?"is-on" : ""}"
                  aria-pressed="${chatWebEnabled ? "true" : "false"}"
                  title="${escapeHtml(t("chat.web_toggle_title"))}"
                >
                  ${icon("globe", "ico-sm")}
                  <span>${escapeHtml(t("common.web"))}</span>
                </button>
                <button
                  id="chat-mail-toggle"
                  type="button"
                  class="btn btn--secondary btn--s ${mailEffectiveOn ?"is-on" : ""}"
                  aria-pressed="${mailEffectiveOn ? "true" : "false"}"
                  title="${escapeHtml(t("chat.mail_toggle_title"))}"
                >
                  ${icon("mail", "ico-sm")}
                  <span>${escapeHtml(t("common.mail"))}</span>
                </button>
                <button
                  id="chat-drives-toggle"
                  type="button"
                  class="btn btn--secondary btn--s ${drivesEffectiveOn ?"is-on" : ""}"
                  aria-pressed="${drivesEffectiveOn ? "true" : "false"}"
                  title="${escapeHtml(t("chat.drives_toggle_title"))}"
                >
                  ${icon("drive", "ico-sm")}
                  <span>${escapeHtml(t("common.drives"))}</span>
                </button>
                ${
                  mailEffectiveOn
                    ? `<button id="chat-compose-inline-btn" type="button" class="btn btn--secondary btn--s" title="${escapeHtml(t("chat.compose_inline_title"))}">${icon("compose", "ico-sm")}<span>${escapeHtml(t("mail.compose_btn"))}</span></button>`
                    : ""
                }
                    `
                    : ""
                }
                <button
                  id="chat-add-image-btn"
                  type="button"
                  class="btn btn--secondary btn--s ${pendingImages.length > 0 || pendingStagedFiles.length > 0 ?"is-on" : ""}"
                  ${isStreamingHere ? "disabled" : ""}
                  title="${escapeHtml(isSettingsConv ? t("chat.attach_cfg_title") : t("chat.add_img_title", { mod: MOD_LABEL }))}"
                  aria-label="${escapeHtml(isSettingsConv ? t("chat.attach_cfg_aria") : t("chat.add_img_aria"))}"
                >
                  ${icon(isSettingsConv ? "attach" : "image", "ico-sm")}
                  <span>${escapeHtml(
                    isSettingsConv
                      ? pendingStagedFiles.length + pendingImages.length > 0
                        ? t("chat.attach_n", { count: pendingStagedFiles.length + pendingImages.length })
                        : t("chat.attach")
                      : pendingImages.length > 0
                        ? t("chat.image_n", { count: pendingImages.length })
                        : t("chat.image")
                  )}</span>
                </button>
                <button
                  id="chat-mic-btn"
                  type="button"
                  class="btn btn--ghost btn--s mic-btn ${isRecordingChat ?"is-on active rec" : ""}"
                  ${isStreamingHere ? "disabled" : ""}
                  title="${escapeHtml(t("voice.chat_mic_title", { mod: MOD_LABEL }))}"
                  aria-label="${escapeHtml(t("voice.chat_mic_aria"))}"
                >
                  ${icon("mic", "ico-sm")}
                </button>
              </div>
              <div class="composer-end-btns">
                <div class="model-chip-anchor">
                  <button
                    id="chat-model-chip"
                    class="status ${isLocalModel ?"status--good" : ""}"
                    type="button"
                    title="${escapeHtml(privacyNote)}"
                    aria-expanded="${state.composerModelMenuOpen ? "true" : "false"}"
                  >
                    <i></i>
                    <span class="truncate">${escapeHtml(curLabel)}</span>
                    ${icon("chev", "ico-sm")}
                  </button>
                  ${
                    state.composerModelMenuOpen
                      ? `
                        <div class="menu" id="chat-model-menu" role="menu">
                          <div class="model-menu-note">${escapeHtml(privacyNote)}</div>
                          ${models
                            .map(
                              (m) => `
                            <button
                              type="button"
                              class="menu-item ${state.selectedModel === m.id ?"active" : ""}"
                              data-select-model="${escapeHtml(m.id)}"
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
                <span class="hint">${escapeHtml(t("chat.enter_to_send"))}</span>
                <button
                  id="chat-send-btn"
                  type="button"
                  class="btn btn--primary btn--s send ${isStreamingHere ?"stop" : ""}"
                  title="${escapeHtml(isStreamingHere ? t("chat.stop_generating") : t("chat.send_msg_title"))}"
                  aria-label="${escapeHtml(isStreamingHere ? t("chat.stop_generating") : t("chat.send_msg_aria"))}"
                >
                  ${isStreamingHere ? `<span class="stop-sq"></span><span>${escapeHtml(t("chat.stop"))}</span>` : `${icon("send", "ico-sm")}<span>${escapeHtml(t("common.send"))}</span>`}
                </button>
              </div>
            </div>
          </div>
        </div>
      </div>
              `;
      })()}
    </div>
  `;

  bindChatEvents(container, actions);

  const listEl = container.querySelector(
    "#chat-messages-list"
  ) as HTMLElement | null;
  if (listEl) {
    if (restoredForConv !== null) {
      listEl.scrollTop = restoredForConv;
      window.requestAnimationFrame(() => {
        listEl.scrollTop = restoredForConv;
      });
    } else if (shouldStickToBottom) {
      listEl.scrollTop = listEl.scrollHeight;
      window.requestAnimationFrame(() => {
        listEl.scrollTop = listEl.scrollHeight;
      });
    } else if (isSameConv) {
      listEl.scrollTop = prevScrollTop;
    }
    listEl.addEventListener("scroll", () => {
      const distFromBottom =
        listEl.scrollHeight - listEl.scrollTop - listEl.clientHeight;
      state.chatPinToBottom = distFromBottom <= 140;
    });
  }

  if (preservedValue || wasFocused) {
    const nextInput = container.querySelector(
      "#chat-composer-input"
    ) as HTMLTextAreaElement | HTMLInputElement | null;
    if (nextInput) {
      nextInput.value = preservedValue;
      if (wasFocused) {
        nextInput.focus();
        nextInput.setSelectionRange(preservedSelection, preservedSelection);
      }
    }
  }
}

export function appendStreamingDelta(convId: string, delta: string): void {
  const s = state.streamsByConv[convId];
  if (!s) return;
  s.text += delta;
  const blockEl = document.getElementById("streaming-msg-block");
  if (blockEl?.getAttribute("data-streaming-conv-id") !== convId) return;
  const el = document.getElementById("streaming-msg-text");
  if (el) {
    el.textContent = s.text;
    const list = document.getElementById("chat-messages-list");
    if (list) {
      list.scrollTop = list.scrollHeight;
    }
  }
}

export function replaceStreamingText(convId: string, text: string): void {
  const s = state.streamsByConv[convId];
  if (!s) return;
  s.text = text;
  const blockEl = document.getElementById("streaming-msg-block");
  if (blockEl?.getAttribute("data-streaming-conv-id") !== convId) return;
  const el = document.getElementById("streaming-msg-text");
  if (el) {
    el.textContent = s.text;
    const list = document.getElementById("chat-messages-list");
    if (list) {
      list.scrollTop = list.scrollHeight;
    }
  }
}

export function updateStreamingStatus(
  convId: string,
  status: string,
  phase?: string
): void {
  const s = state.streamsByConv[convId];
  if (!s) return;
  s.status = status;
  if (phase) {
    s.phase = phase;
  }
  if (status && s.steps[s.steps.length - 1] !== status) {
    s.steps = [...s.steps.slice(-4), status];
  }

  const blockEl = document.getElementById("streaming-msg-block");
  if (blockEl?.getAttribute("data-streaming-conv-id") !== convId) return;

  const phaseEl = document.getElementById("streaming-phase-badge");
  if (phaseEl && s.phase) {
    phaseEl.textContent = s.phase;
  }
  const curEl = document.getElementById("streaming-status-current");
  if (curEl) {
    curEl.textContent = status;
  }
  const stepsEl = document.getElementById("streaming-steps-list");
  if (stepsEl) {
    stepsEl.innerHTML = s.steps
      .map(
        (step, idx) =>
          `<div class="stream-step">${escapeHtml(idx === s.steps.length - 1 ? t("chat.step_now") : t("chat.step_done"))} · ${escapeHtml(step)}</div>`
      )
      .join("");
  }
  const inputEl = document.getElementById(
    "chat-composer-input"
  ) as HTMLInputElement | null;
  if (inputEl && state.activeDetail?.conversation.id === convId) {
    inputEl.placeholder = t("chat.in_progress_ph", { status });
  }
  const list = document.getElementById("chat-messages-list");
  if (list) {
    list.scrollTop = list.scrollHeight;
  }
}

export function updateStreamingArtifacts(
  convId: string,
  artifacts: ChatArtifact[]
): void {
  const s = state.streamsByConv[convId];
  if (!s) return;
  s.artifacts = artifacts;
  const blockEl = document.getElementById("streaming-msg-block");
  if (blockEl?.getAttribute("data-streaming-conv-id") !== convId) return;
  const box = document.getElementById("streaming-artifacts-list");
  if (box) {
    box.innerHTML = renderChatArtifactsHtml(`stream-${convId}`, artifacts);
    const list = document.getElementById("chat-messages-list");
    if (list) {
      list.scrollTop = list.scrollHeight;
    }
  }
}

export function tickStreamingElapsed(): void {
  const blockEl = document.getElementById("streaming-msg-block");
  const domConvId = blockEl?.getAttribute("data-streaming-conv-id") ?? "";
  const s = domConvId ? state.streamsByConv[domConvId] : null;
  if (!s || s.startedAt <= 0) return;
  const elapsedSec = ((Date.now() - s.startedAt) / 1000).toFixed(1);
  const timerEl = document.getElementById("streaming-elapsed-timer");
  if (timerEl) {
    timerEl.textContent = t("chat.elapsed_s", { sec: elapsedSec });
  }
}

function renderSettingsUiCardsHtml(
  msgId: string,
  cards?: SettingsUiCard[]
): string {
  if (!cards || cards.length === 0) return "";
  const liveGoogle = state.googleOAuthStatus;
  const activeProfileId = state.knowledge.profile?.active_profile?.id ?? "";

  const renderCard = (c: SettingsUiCard): string => {
    const d = c.data ?? {};
    const isCardBusy = Boolean(state.pendingSettingsCardIds[c.id]);
    const cardTitle = tDynamic(c.title_key, c.title, c.title_vars);
    const cardSub = c.subtitle || c.subtitle_key
      ? tDynamic(c.subtitle_key, c.subtitle ?? "", c.subtitle_vars)
      : "";
    const cardErrHtml = c.error ? `<div class="banner danger">${escapeHtml(c.error)}</div>` : "";
    const cardNote = c.resolution_note || c.resolution_note_key
      ? tDynamic(c.resolution_note_key, c.resolution_note ?? "", c.resolution_note_vars)
      : "";

    if (c.resolved) {
      return `
        <div class="card inset" data-settings-card-id="${escapeHtml(c.id)}" data-settings-card-kind="${escapeHtml(c.kind)}">
          <div class="card-h">
            <b>${escapeHtml(cardTitle)}</b>
            <span class="badge good end">${escapeHtml(t("chat.step_done"))}</span>
          </div>
          ${cardNote ? `<div class="banner good">${escapeHtml(cardNote)}</div>` : ""}
        </div>
      `;
    }

    if (c.kind === "profile_create_card") {
      const defName = String(d.profile_name ?? "");
      const profBusy = state.profileUnlocking || isCardBusy;
      return `
        <div class="card inset" data-settings-card-id="${escapeHtml(c.id)}" data-settings-card-msg="${escapeHtml(msgId)}" data-settings-card-kind="profile_create_card">
          <div class="card-h">
            <b>${escapeHtml(cardTitle)}</b>
            <span class="badge soft end">vault.enc</span>
          </div>
          ${cardSub ? `<div class="settings-card-note">${escapeHtml(cardSub)}</div>` : ""}
          ${cardErrHtml}
          <div class="form-row">
            <input type="text" class="input" data-sc-prof-name="${escapeHtml(c.id)}" value="${escapeHtml(defName)}" placeholder="${escapeHtml(t("profile.name_placeholder"))}" spellcheck="false" ${profBusy ? "disabled" : ""} />
            <input type="password" class="input pin" data-sc-prof-pin1="${escapeHtml(c.id)}" inputmode="numeric" maxlength="6" placeholder="${escapeHtml(t("profile.pin6_placeholder"))}" ${profBusy ? "disabled" : ""} />
            <input type="password" class="input pin" data-sc-prof-pin2="${escapeHtml(c.id)}" inputmode="numeric" maxlength="6" placeholder="${escapeHtml(t("chat.sc_pin_confirm_ph"))}" ${profBusy ? "disabled" : ""} />
            <button type="button" class="btn btn--primary" data-sc-create-profile="${escapeHtml(c.id)}" data-sc-msg="${escapeHtml(msgId)}" ${profBusy ? "disabled" : ""}>${escapeHtml(profBusy ? t("profile.creating") : t("profile.create_unlock"))}</button>
          </div>
          <div class="settings-card-note">${escapeHtml(t("chat.sc_argon_note"))}</div>
        </div>
      `;
    }

    if (c.kind === "profile_unlock_card") {
      const pid = String(d.profile_id ?? "");
      const pname = String(d.profile_name ?? pid);
      const isAlreadyUnlockedHere = Boolean(pid && activeProfileId === pid && state.knowledge.profile?.unlocked);
      const profBusy = state.profileUnlocking || isCardBusy;
      if (isAlreadyUnlockedHere) {
        return `
          <div class="card inset" data-settings-card-id="${escapeHtml(c.id)}" data-settings-card-kind="profile_unlock_card">
            <div class="card-h">
              <b>${escapeHtml(t("chat.sc_profile_label", { name: pname }))}</b>
              <span class="badge good end">${escapeHtml(t("chat.sc_unlocked"))}</span>
            </div>
          </div>
        `;
      }
      return `
        <div class="card inset" data-settings-card-id="${escapeHtml(c.id)}" data-settings-card-msg="${escapeHtml(msgId)}" data-settings-card-kind="profile_unlock_card">
          <div class="card-h">
            <b>${escapeHtml(cardTitle)}</b>
            <span class="badge soft end">${escapeHtml(pid || t("settings.locked_lower"))}</span>
          </div>
          ${cardSub ? `<div class="settings-card-note">${escapeHtml(cardSub)}</div>` : ""}
          ${cardErrHtml}
          <div class="form-row">
            <input type="password" class="input pin" data-sc-unlock-pin="${escapeHtml(c.id)}" inputmode="numeric" maxlength="6" placeholder="${escapeHtml(t("profile.pin6_placeholder"))}" ${profBusy ? "disabled" : ""} />
            <button type="button" class="btn btn--primary" data-sc-unlock-btn="${escapeHtml(c.id)}" data-sc-prof-id="${escapeHtml(pid)}" data-sc-msg="${escapeHtml(msgId)}" ${profBusy ? "disabled" : ""}>${escapeHtml(t("profile.unlock_btn"))}</button>
            ${
              deviceUnlockReady(pid)
                ? `<button type="button" class="btn" data-sc-keychain-btn="${escapeHtml(c.id)}" data-sc-prof-id="${escapeHtml(pid)}" data-sc-msg="${escapeHtml(msgId)}" ${profBusy ? "disabled" : ""}>${escapeHtml(deviceUnlockLabel())}</button>`
                : ""
            }
          </div>
        </div>
      `;
    }

    if (c.kind === "device_unlock_card") {
      // v0.7.11: state comes from the live device-auth cache (Rust host), never from the model. Enrollment itself
      // happens in Settings > Profiles with the PIN and the OS prompt; this card only deep-links there.
      const pid = String(d.profile_id ?? "");
      const pname = String(d.profile_name ?? pid);
      const method = deviceUnlockLabel();
      const isUnlockedHere = Boolean(pid && activeProfileId === pid && state.knowledge.profile?.unlocked);
      const available = deviceAuthAvailable();
      const enrolled = isUnlockedHere && deviceUnlockEnrolled(pid);
      const duTitle = !isUnlockedHere
        ? t("chat.sc_device_unlock_locked_title", { name: pname })
        : !available
          ? t("chat.sc_device_unlock_unavailable_title")
          : enrolled
            ? t("chat.sc_device_unlock_on_title", { method, name: pname })
            : t("chat.sc_device_unlock_setup_title", { method });
      const duNote = !isUnlockedHere
        ? t("chat.sc_device_unlock_locked_note", { method })
        : !available
          ? t("chat.sc_device_unlock_unavailable_note")
          : enrolled
            ? t("chat.sc_device_unlock_on_note", { method })
            : t("chat.sc_device_unlock_setup_note", { method });
      const duBtn = enrolled
        ? t("chat.sc_device_unlock_off_btn")
        : available && isUnlockedHere
          ? t("chat.sc_device_unlock_setup_btn", { method })
          : t("chat.sc_device_unlock_open_btn");
      return `
        <div class="card inset" data-settings-card-id="${escapeHtml(c.id)}" data-settings-card-msg="${escapeHtml(msgId)}" data-settings-card-kind="device_unlock_card" data-sc-du-state="${!isUnlockedHere ? "locked" : !available ? "unavailable" : enrolled ? "on" : "off"}">
          <div class="card-h">
            <b>${escapeHtml(duTitle)}</b>
            ${enrolled ? `<span class="badge good end">${escapeHtml(t("chat.sc_device_unlock_on_badge"))}</span>` : ""}
          </div>
          <div class="settings-card-note">${escapeHtml(duNote)}</div>
          <div class="clarify-actions"><button type="button" class="btn btn--s" data-sc-open-device-unlock="${escapeHtml(pid)}" ${isUnlockedHere ? "" : "disabled"}>${escapeHtml(duBtn)}</button></div>
        </div>
      `;
    }

    if (c.kind === "profile_photo_card") {
      // v0.7.11: state comes from the live profile list (`has_avatar`, `avatar_on_lock_screen`), never from the model.
      // Adding, changing or removing the photo happens in Settings > Profiles (file picker and crop dialog).
      const pid = String(d.profile_id ?? "");
      const pname = String(d.profile_name ?? pid);
      const isUnlockedHere = Boolean(pid && activeProfileId === pid && state.knowledge.profile?.unlocked);
      const liveProf = (state.knowledge.profile?.profiles ?? []).find((p) => p.id === pid);
      const hasPhoto = isUnlockedHere && Boolean(liveProf?.has_avatar ?? d.has_photo);
      const onLock = (liveProf?.avatar_on_lock_screen ?? d.show_on_lock_screen) !== false;
      const phState = !isUnlockedHere ? "locked" : hasPhoto ? "has_photo" : "no_photo";
      const phTitle =
        phState === "locked"
          ? t("chat.sc_photo_locked_title", { name: pname })
          : phState === "has_photo"
            ? t("chat.sc_photo_has_title", { name: pname })
            : t("chat.sc_photo_add_title");
      const phNote =
        phState === "locked"
          ? t("chat.sc_photo_locked_note")
          : phState === "has_photo"
            ? onLock
              ? t("chat.sc_photo_lock_on_note")
              : t("chat.sc_photo_lock_off_note")
            : t("chat.sc_photo_add_note");
      const linkAttrs = `data-sc-open-settings-section="profiles" data-sc-open-settings-target="kb-profile-photo"`;
      const phButtons =
        phState === "locked"
          ? `<button type="button" class="btn btn--s" ${linkAttrs} disabled>${escapeHtml(t("chat.sc_device_unlock_open_btn"))}</button>`
          : phState === "has_photo"
            ? `<button type="button" class="btn btn--s" ${linkAttrs}>${escapeHtml(t("profile.avatar.change_photo"))}</button><button type="button" class="btn btn--s btn--ghost" ${linkAttrs}>${escapeHtml(t("profile.avatar.remove_photo"))}</button>`
            : `<button type="button" class="btn btn--s" ${linkAttrs}>${escapeHtml(t("profile.avatar.add_photo"))}</button>`;
      return `
        <div class="card inset" data-settings-card-id="${escapeHtml(c.id)}" data-settings-card-msg="${escapeHtml(msgId)}" data-settings-card-kind="profile_photo_card" data-sc-photo-state="${phState}">
          <div class="card-h">
            <b>${escapeHtml(phTitle)}</b>
            ${phState === "locked" ? "" : `<span class="badge soft end" data-sc-photo-lock="${onLock ? "on" : "off"}">${escapeHtml(onLock ? t("chat.sc_photo_on_lock_badge") : t("chat.sc_photo_off_lock_badge"))}</span>`}
          </div>
          <div class="settings-card-note">${escapeHtml(phNote)}</div>
          <div class="clarify-actions">${phButtons}</div>
        </div>
      `;
    }

    if (c.kind === "shortcuts_card") {
      // v0.7.11: shortcut rows come from the sidecar list (checked against src/keys.ts handlers by the coverage gate).
      const rows = Array.isArray(d.shortcuts) ? (d.shortcuts as Array<Record<string, unknown>>) : [];
      const hl = new Set(Array.isArray(d.highlight) ? (d.highlight as unknown[]).map((x) => String(x)) : []);
      const ordered = [...rows.filter((r) => hl.has(String(r.id))), ...rows.filter((r) => !hl.has(String(r.id)))];
      const rowsHtml = ordered
        .map((r) => {
          const keysTxt = String((IS_MAC ? r.mac : r.win) ?? "");
          const isHl = hl.has(String(r.id));
          return `<div class="kb-kv-row" data-sc-shortcut="${escapeHtml(String(r.id ?? ""))}"><span>${escapeHtml(String(r.label ?? ""))}</span><span class="${isHl ? "badge good" : "muted"}">${escapeHtml(keysTxt)}</span></div>`;
        })
        .join("");
      return `
        <div class="card inset" data-settings-card-id="${escapeHtml(c.id)}" data-settings-card-kind="shortcuts_card">
          <div class="card-h"><b>${escapeHtml(t("chat.sc_shortcuts_title"))}</b></div>
          ${rowsHtml}
          <div class="settings-card-note">${escapeHtml(t("chat.sc_shortcuts_note"))}</div>
        </div>
      `;
    }

    if (c.kind === "google_oauth_connect_card") {
      const configured = Boolean(liveGoogle?.configured ?? d.configured);
      const signedIn = Boolean(liveGoogle?.signed_in ?? d.signed_in);
      const email = String(liveGoogle?.email ?? d.email ?? "");
      const maskedCid = String(liveGoogle?.masked_client_id ?? d.masked_client_id ?? "");
      const authUrl = String(d.auth_url ?? "");
      const sessionId = String(d.session_id ?? "");
      return `
        <div class="card inset" data-settings-card-id="${escapeHtml(c.id)}" data-settings-card-msg="${escapeHtml(msgId)}" data-settings-card-kind="google_oauth_connect_card">
          <div class="card-h">
            <b>${escapeHtml(cardTitle)}</b>
            <span class="end">
              ${
                signedIn
                  ? `<span class="badge soft"><i class="dot"></i><span>${escapeHtml(email || t("chat.sc_signed_in"))}</span></span>`
                  : configured
                    ? `<span class="badge soft"><i class="dot"></i><span>${escapeHtml(t("chat.sc_client_ready"))}</span></span>`
                    : `<span class="badge soft"><i class="dot warn"></i><span>${escapeHtml(t("chat.sc_needs_secret"))}</span></span>`
              }
            </span>
          </div>
          ${cardSub ? `<div class="settings-card-note">${escapeHtml(cardSub)}</div>` : ""}
          ${cardErrHtml}
          ${
            maskedCid
              ? `<div class="kb-kv-row"><span>${escapeHtml(t("chat.sc_client_id"))}</span><span class="mono muted">${escapeHtml(maskedCid)}</span></div>`
              : ""
          }
          ${
            !configured
              ? `
                <div class="form-row">
                  <label class="btn settings-card-file-btn">
                    ${icon("attach", "ico-sm")}
                    <span>${escapeHtml(t("chat.sc_select_json"))}</span>
                    <input type="file" accept=".json" class="hidden" data-sc-google-file="${escapeHtml(c.id)}" data-sc-msg="${escapeHtml(msgId)}" ${isCardBusy ? "disabled" : ""} />
                  </label>
                </div>
                <div class="settings-card-note">${escapeHtml(t("chat.sc_json_vault_note"))}</div>
              `
              : signedIn
                ? `
                  <div class="settings-card-actions">
                    <button type="button" class="btn btn--primary" data-sc-google-gmail="${escapeHtml(c.id)}" data-sc-msg="${escapeHtml(msgId)}" ${isCardBusy ? "disabled" : ""}>${escapeHtml(t("settings.google_connect_gmail_btn"))}</button>
                    <button type="button" class="btn" data-sc-google-refresh="${escapeHtml(c.id)}" data-sc-msg="${escapeHtml(msgId)}" ${isCardBusy ? "disabled" : ""}>${escapeHtml(t("settings.google_refresh_btn"))}</button>
                  </div>
                `
                : `
                  <div class="settings-card-actions">
                    <button
                      type="button"
                      class="btn btn--primary"
                      data-sc-google-signin="${escapeHtml(c.id)}"
                      data-sc-msg="${escapeHtml(msgId)}"
                      data-sc-auth-url="${escapeHtml(authUrl)}"
                      data-sc-session-id="${escapeHtml(sessionId)}"
                      ${isCardBusy ? "disabled" : ""}
                    >${escapeHtml(t("chat.sc_open_signin"))}</button>
                    <label class="btn settings-card-file-btn">
                      <span>${escapeHtml(t("chat.sc_replace_json"))}</span>
                      <input type="file" accept=".json" class="hidden" data-sc-google-file="${escapeHtml(c.id)}" data-sc-msg="${escapeHtml(msgId)}" ${isCardBusy ? "disabled" : ""} />
                    </label>
                  </div>
                `
          }
        </div>
      `;
    }

    if (c.kind === "vault_secret_input_card") {
      const prov = String(d.provider_id ?? "gemini");
      return `
        <div class="card inset" data-settings-card-id="${escapeHtml(c.id)}" data-settings-card-msg="${escapeHtml(msgId)}" data-settings-card-kind="vault_secret_input_card">
          <div class="card-h">
            <b>${escapeHtml(cardTitle)}</b>
            <span class="badge soft end">vault.enc</span>
          </div>
          ${cardSub ? `<div class="settings-card-note">${escapeHtml(cardSub)}</div>` : ""}
          ${cardErrHtml}
          <div class="form-row">
            <select class="select" data-sc-apikey-prov="${escapeHtml(c.id)}" ${isCardBusy ? "disabled" : ""}>
              <option value="gemini" ${prov === "gemini" ? "selected" : ""}>${escapeHtml(t("chat.sc_prov_gemini"))}</option>
              <option value="anthropic" ${prov === "anthropic" ? "selected" : ""}>${escapeHtml(t("chat.sc_prov_anthropic"))}</option>
              <option value="openai" ${prov === "openai" ? "selected" : ""}>${escapeHtml(t("chat.sc_prov_openai"))}</option>
              <option value="mistral" ${prov === "mistral" ? "selected" : ""}>${escapeHtml(t("chat.sc_prov_mistral"))}</option>
            </select>
            <input type="password" class="input" data-sc-apikey-val="${escapeHtml(c.id)}" placeholder="${escapeHtml(t("chat.sc_paste_apikey_ph"))}" autocomplete="off" spellcheck="false" ${isCardBusy ? "disabled" : ""} />
            <button type="button" class="btn btn--primary" data-sc-save-apikey="${escapeHtml(c.id)}" data-sc-msg="${escapeHtml(msgId)}" ${isCardBusy ? "disabled" : ""}>${escapeHtml(t("chat.sc_save_vault"))}</button>
          </div>
        </div>
      `;
    }

    if (c.kind === "mail_account_card") {
      const em = String(d.email ?? "");
      const lbl = String(d.label ?? "");
      const rawHint = String(d.provider_hint ?? "custom_imap");
      const hint = rawHint === "imap" ? "custom_imap" : rawHint;
      const presets = Array.isArray(d.presets) && d.presets.length > 0
        ? (d.presets as Array<{ id?: string; label?: string }>)
        : [
            { id: "gmail", label: "Gmail" },
            { id: "outlook", label: "Outlook / Hotmail" },
            { id: "icloud", label: "iCloud" },
            { id: "gmx", label: "GMX" },
            { id: "webde", label: "WEB.DE" },
            { id: "custom_imap", label: t("chat.sc_mail_custom_imap") },
          ];
      const googleSignedIn = Boolean(d.google_signed_in || liveGoogle?.signed_in);
      const googleEmail = String(d.google_email || liveGoogle?.email || "");
      return `
        <div class="card inset" data-settings-card-id="${escapeHtml(c.id)}" data-settings-card-msg="${escapeHtml(msgId)}" data-settings-card-kind="mail_account_card">
          <div class="card-h">
            <b>${escapeHtml(cardTitle)}</b>
            <span class="badge soft end">${escapeHtml(hint.replace(/_/g, " ").toUpperCase())}</span>
          </div>
          ${cardSub ? `<div class="settings-card-note">${escapeHtml(cardSub)}</div>` : ""}
          ${cardErrHtml}
          ${
            googleSignedIn && hint === "gmail"
              ? `
                <div class="banner">
                  <span>${escapeHtml(t("chat.sc_google_ready", { target: googleEmail || t("chat.sc_google_auth_fallback") }))}</span>
                  <button type="button" class="btn btn--primary" data-sc-google-gmail="${escapeHtml(c.id)}" data-sc-msg="${escapeHtml(msgId)}" ${isCardBusy ? "disabled" : ""}>${escapeHtml(t("chat.sc_connect_xoauth2"))}</button>
                </div>
              `
              : ""
          }
          <div class="form-row">
            <select class="select" data-sc-mail-preset="${escapeHtml(c.id)}" ${isCardBusy ? "disabled" : ""}>
              ${presets
                .map(
                  (pr) =>
                    `<option value="${escapeHtml(pr.id || "")}" ${hint === pr.id ? "selected" : ""}>${escapeHtml(pr.label || pr.id || "")}</option>`
                )
                .join("")}
            </select>
            <input type="text" class="input" data-sc-mail-email="${escapeHtml(c.id)}" value="${escapeHtml(em)}" placeholder="${escapeHtml(t("chat.sc_email_ph"))}" spellcheck="false" ${isCardBusy ? "disabled" : ""} />
            <input type="text" class="input" data-sc-mail-label="${escapeHtml(c.id)}" value="${escapeHtml(lbl)}" placeholder="${escapeHtml(t("chat.sc_label_opt_ph"))}" spellcheck="false" ${isCardBusy ? "disabled" : ""} />
            <input type="password" class="input" data-sc-mail-pass="${escapeHtml(c.id)}" placeholder="${escapeHtml(t("chat.sc_app_pass_ph"))}" autocomplete="off" ${isCardBusy ? "disabled" : ""} />
          </div>
          <div class="form-row">
            <input type="text" class="input" data-sc-mail-inhost="${escapeHtml(c.id)}" placeholder="${escapeHtml(t("chat.sc_imap_opt_ph"))}" spellcheck="false" ${isCardBusy ? "disabled" : ""} />
            <input type="text" class="input" data-sc-mail-smtphost="${escapeHtml(c.id)}" placeholder="${escapeHtml(t("chat.sc_smtp_opt_ph"))}" spellcheck="false" ${isCardBusy ? "disabled" : ""} />
            <button type="button" class="btn btn--primary" data-sc-add-mail="${escapeHtml(c.id)}" data-sc-msg="${escapeHtml(msgId)}" ${isCardBusy ? "disabled" : ""}>${escapeHtml(t("chat.sc_test_add_mail"))}</button>
          </div>
        </div>
      `;
    }

    if (c.kind === "provider_preview_card") {
      const cats = Array.isArray(d.categories)
        ? (d.categories as Array<{ id?: string; label?: string }>)
        : [];
      const chosenCat = String(d.category_id ?? "");
      const dispName = String(d.display_name ?? "");
      const tpl = String(d.url_template ?? "");
      const modeVal = String(d.mode ?? "web_account");
      const doms = Array.isArray(d.domains) ? (d.domains as string[]) : [];
      return `
        <div class="card inset" data-settings-card-id="${escapeHtml(c.id)}" data-settings-card-msg="${escapeHtml(msgId)}" data-settings-card-kind="provider_preview_card">
          <div class="card-h">
            <b>${escapeHtml(cardTitle)}</b>
            <span class="badge soft end">${escapeHtml(modeVal)}</span>
          </div>
          ${cardSub ? `<div class="settings-card-note">${escapeHtml(cardSub)}</div>` : ""}
          ${cardErrHtml}
          <div class="kb-kv-row"><span>${escapeHtml(t("chat.sc_domains"))}</span><span class="mono muted">${escapeHtml(doms.join(", "))}</span></div>
          <div class="kb-kv-row"><span>${escapeHtml(t("chat.sc_url_template"))}</span><span class="mono muted truncate">${escapeHtml(tpl)}</span></div>
          <div class="form-row">
            <select class="select" data-sc-prov-cat="${escapeHtml(c.id)}" ${isCardBusy ? "disabled" : ""}>
              ${cats
                .map(
                  (ct) =>
                    `<option value="${escapeHtml(ct.id || "")}" ${chosenCat === ct.id ? "selected" : ""}>${escapeHtml(ct.label || ct.id || "")}</option>`
                )
                .join("")}
            </select>
            <input type="text" class="input" data-sc-prov-name="${escapeHtml(c.id)}" value="${escapeHtml(dispName)}" placeholder="${escapeHtml(t("chat.sc_provider_name_ph"))}" ${isCardBusy ? "disabled" : ""} />
            <button type="button" class="btn btn--primary" data-sc-save-prov="${escapeHtml(c.id)}" data-sc-tpl="${escapeHtml(tpl)}" data-sc-mode="${escapeHtml(modeVal)}" data-sc-dom="${escapeHtml(doms.join(","))}" data-sc-msg="${escapeHtml(msgId)}" ${isCardBusy ? "disabled" : ""}>${escapeHtml(t("chat.sc_save_provider"))}</button>
          </div>
        </div>
      `;
    }

    if (c.kind === "confirm_gate_card") {
      const isDanger = Boolean(d.danger);
      const requiresPin = Boolean(d.requires_pin);
      const maskedPreviews =
        d.masked_previews && typeof d.masked_previews === "object"
          ? Object.entries(d.masked_previews as Record<string, string>)
          : [];
      return `
        <div class="draft" data-settings-card-id="${escapeHtml(c.id)}" data-settings-card-msg="${escapeHtml(msgId)}" data-settings-card-kind="confirm_gate_card">
          <div class="draft-note">${escapeHtml(t("chat.sc_review_gate"))}</div>
          <div class="card-h">
            <b>${escapeHtml(cardTitle)}</b>
          </div>
          ${
            isDanger
              ? `<div class="banner danger">${icon("settings", "ico-sm")}<span>${escapeHtml(cardSub || t("chat.sc_perm_change"))}</span></div>`
              : cardSub
                ? `<div class="settings-card-note">${escapeHtml(cardSub)}</div>`
                : ""
          }
          ${cardErrHtml}
          ${
            maskedPreviews.length > 0
              ? `<div class="settings-card-keys">${maskedPreviews
                  .slice(0, 12)
                  .map(
                    ([k, v]) =>
                      `<span class="badge soft"><b>${escapeHtml(k)}</b><span>${escapeHtml(v)}</span></span>`
                  )
                  .join("")}</div>`
              : ""
          }
          ${
            d.allow_always_site && d.site
              ? `<label class="sc-gate-always"><input type="checkbox" data-sc-gate-always-allow="${escapeHtml(c.id)}" ${isCardBusy ? "disabled" : ""} /><span>${escapeHtml(t("chat.egress_always_allow", { site: String(d.site) }))}</span></label>`
              : ""
          }
          <div class="form-row">
            ${
              requiresPin
                ? `<input type="password" class="input pin" data-sc-gate-pin="${escapeHtml(c.id)}" inputmode="numeric" maxlength="6" placeholder="${escapeHtml(t("profile.pin6_placeholder"))}" ${isCardBusy ? "disabled" : ""} />`
                : ""
            }
            <button type="button" class="btn ${isDanger ?"btn--danger" : "btn--primary"}" data-sc-gate-confirm="${escapeHtml(c.id)}" data-sc-gate-token="${escapeHtml(c.confirm_token || "")}" data-sc-msg="${escapeHtml(msgId)}" ${isCardBusy ? "disabled" : ""}>${escapeHtml(t("common.confirm"))}</button>
            <button type="button" class="btn" data-sc-gate-cancel="${escapeHtml(c.id)}" data-sc-msg="${escapeHtml(msgId)}" ${isCardBusy ? "disabled" : ""}>${escapeHtml(t("common.cancel"))}</button>
          </div>
        </div>
      `;
    }

    if (c.kind === "locale_translate_card") {
      const targetLang = String(d.lang ?? "en");
      const targetLabel = String(d.label ?? targetLang);
      const targetDir = String(d.dir ?? "ltr");
      const modelId = String(d.model ?? "gemma-4-e4b");
      const privacyDesc = String(d.privacy ?? "");
      const missingCt = Number(d.missing ?? 0);
      const totalCt = Math.max(1, Number(d.total ?? 1));
      const translatedCt = Number(d.translated ?? 0);
      const isTranslatingHere = Boolean(
        state.i18nTranslating &&
          (state.i18nTranslatingLang === targetLang || state.i18nStatus?.job?.lang === targetLang)
      );
      const doneCt = isTranslatingHere ? state.i18nTranslateCompleted : translatedCt;
      const goalCt = isTranslatingHere ? Math.max(1, state.i18nTranslateTotal || totalCt) : totalCt;
      const pct = Math.min(100, Math.max(0, Math.round((doneCt / goalCt) * 100)));

      return `
        <div class="card inset" data-settings-card-id="${escapeHtml(c.id)}" data-settings-card-msg="${escapeHtml(msgId)}" data-settings-card-kind="locale_translate_card">
          <div class="card-h">
            <b>${escapeHtml(cardTitle)}</b>
            <span class="badge soft end">${escapeHtml(targetLang)}${targetDir === "rtl" ? ` · ${escapeHtml(t("i18n.rtl_badge"))}` : ""}</span>
          </div>
          ${cardSub ? `<div class="settings-card-note">${escapeHtml(cardSub)}</div>` : ""}
          ${privacyDesc ? `<div class="settings-card-note">${escapeHtml(privacyDesc)}</div>` : ""}
          ${cardErrHtml}
          ${
            isTranslatingHere
              ? `
                <div class="kb-app-lang-progress">
                  <div class="meter" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${pct}">
                    <b style="--v:${pct}%"></b>
                  </div>
                  <span class="badge soft">${escapeHtml(t("i18n.translating_pct", { done: doneCt, total: goalCt }))}</span>
                </div>
              `
              : ""
          }
          <div class="settings-card-actions mt-2">
            ${
              targetLang !== "en" && !isTranslatingHere
                ? `<button type="button" class="btn btn--primary" data-sc-translate-lang="${escapeHtml(c.id)}" data-sc-lang="${escapeHtml(targetLang)}" data-sc-msg="${escapeHtml(msgId)}">${escapeHtml(missingCt > 0 && translatedCt > 0 ? t("i18n.sync_missing_n", { count: missingCt }) : t("i18n.translate_apply"))}</button>`
                : ""
            }
            ${
              (targetLang === "en" || translatedCt > 0) && !isTranslatingHere
                ? `<button type="button" class="btn" data-sc-switch-lang="${escapeHtml(c.id)}" data-sc-lang="${escapeHtml(targetLang)}" data-sc-msg="${escapeHtml(msgId)}">${escapeHtml(targetLabel)}</button>`
                : ""
            }
            ${
              isTranslatingHere
                ? `<button type="button" class="btn" data-sc-cancel-lang="${escapeHtml(c.id)}" data-sc-lang="${escapeHtml(targetLang)}" data-sc-msg="${escapeHtml(msgId)}">${escapeHtml(t("common.cancel"))}</button>`
                : ""
            }
          </div>
        </div>
      `;
    }

    if (c.kind === "news_settings_status_card") {
      const d = (c.data ?? {}) as Record<string, unknown>;
      const rawTopics = Array.isArray(d.topics) ? (d.topics as Array<Record<string, unknown>>) : [];
      const rawFeeds = Array.isArray(d.enabled_feeds)
        ? (d.enabled_feeds as Array<Record<string, unknown>>)
        : [];
      const rawOverrides = Array.isArray(d.personal_overrides)
        ? (d.personal_overrides as Array<Record<string, unknown>>)
        : [];
      const addedTopics = Array.isArray(d.added_topics) ? (d.added_topics as Array<Record<string, unknown>>) : [];
      const followedStories = Array.isArray(d.followed_stories)
        ? (d.followed_stories as Array<Record<string, unknown>>)
        : [];
      const liveTopics = state.newsTopics.length > 0 ? state.newsTopics : rawTopics;
      const liveEnabledFeeds: Array<Record<string, unknown>> =
        state.newsSources.length > 0
          ? state.newsSources
              .flatMap((s) =>
                (s.feeds ?? [])
                  .filter((f) => f.enabled)
                  .map((f) => ({
                    feed_id: f.feed_id,
                    domain: s.domain,
                    title: f.title || s.domain,
                    feed_url: f.feed_url,
                    language: f.language,
                    effective: s.effective,
                    band: s.band,
                    category: s.category,
                  }))
              )
          : rawFeeds;
      const liveOverrides: Array<Record<string, unknown>> =
        state.newsSources.length > 0
          ? state.newsSources
              .filter((s) => s.personal !== null && s.personal !== undefined)
              .map((s) => ({
                domain: s.domain,
                system: s.system,
                personal: s.personal,
                effective: s.effective,
                band: s.band,
                category: s.category,
              }))
          : rawOverrides;
      const liveFeedsCount = liveEnabledFeeds.length;
      const overridesCount = liveOverrides.length;
      const lastSyncEpoch = Number(d.last_sync_at ?? state.sidecar.news?.last_sync_at ?? 0);
      const syncAge =
        lastSyncEpoch > 0 ? formatRelativeTime(String(Math.floor(lastSyncEpoch))) : "";
      const autoTranslateNews = Boolean(
        d.auto_translate_news ?? state.contentTranslationConfig?.auto_translate_news
      );
      return `
        <div class="card inset" data-settings-card-id="${escapeHtml(c.id)}" data-settings-card-kind="${escapeHtml(c.kind)}">
          <div class="card-h">
            <b>${escapeHtml(cardTitle)}</b>
            <div class="ns-row-acts">
              <button type="button" class="btn btn--s" data-ns-sync-feeds="${escapeHtml(c.id)}" data-ns-msg="${escapeHtml(msgId)}" ${state.newsLoading ? "disabled" : ""}>${escapeHtml(
                state.newsLoading ? t("chat.ns_syncing_feeds") : t("chat.ns_sync_feeds")
              )}</button>
              <button type="button" class="btn btn--s" data-open-news-settings="news-settings-manual">${escapeHtml(t("chat.ns_open_manual"))}</button>
            </div>
          </div>
          ${cardSub ? `<div class="settings-card-note">${escapeHtml(cardSub)}</div>` : ""}
          <div class="ns-card-stats">
            <span class="badge">${escapeHtml(tCount("news.manual_topics_count", liveTopics.length))}</span>
            <span class="badge soft">${escapeHtml(tCount("chat.ns_feeds_count", liveFeedsCount))}</span>
            <span class="badge">${escapeHtml(tCount("chat.ns_trust_overrides_count", overridesCount))}</span>
            ${followedStories.length > 0 ? `<span class="badge soft">${escapeHtml(`${followedStories.length} ${t("chat.ns_followed_stories")}`)}</span>` : ""}
            ${syncAge ? `<span class="badge soft">${escapeHtml(t("chat.ns_synced_rel", { age: syncAge }))}</span>` : ""}
            ${autoTranslateNews ? `<span class="badge ok">${escapeHtml(t("chat.ns_auto_translate_on"))}</span>` : ""}
          </div>
          ${
            addedTopics.length > 0
              ? `<div class="ns-section-label">${escapeHtml(t("chat.ns_added_topics"))}</div>
                <div class="ns-list">${addedTopics
                  .slice(0, 12)
                  .map((tp) => {
                    const kws = Array.isArray(tp.keywords)
                      ? (tp.keywords as unknown[]).map((k) => String(k ?? "").trim()).filter(Boolean)
                      : [];
                    return `<div class="ns-row"><div class="ns-row-main"><div class="ns-row-title">${escapeHtml(
                      String(tp.name ?? "")
                    )}</div>${
                      kws.length > 0 ? `<div class="ns-row-meta">${escapeHtml(kws.slice(0, 5).join(", "))}</div>` : ""
                    }</div><div class="ns-row-acts"><span class="badge ok">${escapeHtml(t("chat.ns_tracked_badge"))}</span></div></div>`;
                  })
                  .join("")}</div>`
              : ""
          }
          ${
            followedStories.length > 0
              ? `<div class="ns-section-label">${escapeHtml(t("chat.ns_followed_stories"))}</div>
                <div class="ns-list">${followedStories
                  .slice(0, 8)
                  .map(
                    (st) =>
                      `<div class="ns-row"><div class="ns-row-main"><div class="ns-row-title">${escapeHtml(
                        String(st.title ?? "")
                      )}</div><div class="ns-row-meta">${escapeHtml(
                        tCount("chat.ns_story_updates", Number(st.update_count ?? 0))
                      )}</div></div><div class="ns-row-acts"><button type="button" class="btn btn--s" data-ns-open-persp="${escapeHtml(
                        String(st.title ?? "")
                      )}" data-ns-persp-story="${escapeHtml(String(st.story_id ?? ""))}">${escapeHtml(
                        t("chat.ns_open_perspectives")
                      )}</button></div></div>`
                  )
                  .join("")}</div>`
              : ""
          }
          ${
            rawTopics.length > 0 && addedTopics.length === 0
              ? `<div class="ns-chip-list">${rawTopics
                  .slice(0, 8)
                  .map((tp) => `<span class="badge">${escapeHtml(String(tp.name ?? ""))}</span>`)
                  .join("")}</div>`
              : ""
          }
          ${
            liveEnabledFeeds.length > 0
              ? `<div class="ns-section-label">${escapeHtml(t("chat.ns_active_feeds_head"))}</div>
                <div class="ns-list">${liveEnabledFeeds
                  .slice(0, 6)
                  .map((fd) => {
                    const dom = String(fd.domain ?? "").trim();
                    const domKey = dom.toLowerCase().replace(/^www\./, "");
                    const feedTitle = String(fd.title || dom);
                    const feedUrl = String(fd.feed_url ?? "");
                    const lang = String(fd.language ?? "");
                    const eff = Number(fd.effective ?? 0);
                    const band = String(fd.band ?? "");
                    const isPending = Boolean(state.newsPendingFeedKeys[domKey]);
                    return `<div class="ns-row"><div class="ns-row-main"><div class="ns-row-title"><span>${escapeHtml(
                      feedTitle
                    )}</span>${feedTitle !== dom ? `<span class="ns-row-dom">${escapeHtml(dom)}</span>` : ""}</div><div class="ns-row-meta">${escapeHtml(
                      [eff > 0 ? `${eff.toFixed(1)}/10 (${band})` : "", lang ? lang.toUpperCase() : ""]
                        .filter(Boolean)
                        .join(" · ")
                    )}</div></div><div class="ns-row-acts">${
                      dom
                        ? `<button type="button" class="btn btn--s" data-ns-toggle-feed="${escapeHtml(dom)}" data-ns-feed-enable="0" data-ns-feed-url="${escapeHtml(feedUrl)}" data-ns-feed-title="${escapeHtml(feedTitle)}" data-ns-feed-lang="${escapeHtml(lang)}" data-ns-card="${escapeHtml(c.id)}" data-ns-msg="${escapeHtml(msgId)}" ${isPending ? "disabled" : ""}>${escapeHtml(
                            isPending ? t("chat.ns_saving") : t("chat.ns_disable_feed")
                          )}</button>`
                        : ""
                    }</div></div>`;
                  })
                  .join("")}</div>`
              : ""
          }
          ${
            liveOverrides.length > 0
              ? `<div class="ns-section-label">${escapeHtml(t("chat.ns_trust_overrides_head"))}</div>
                <div class="ns-list">${liveOverrides
                  .slice(0, 6)
                  .map((ov) => {
                    const dom = String(ov.domain ?? "").trim();
                    const domKey = dom.toLowerCase().replace(/^www\./, "");
                    const eff = Number(ov.effective ?? 0);
                    const pers = Number(ov.personal ?? 0);
                    const sys = Number(ov.system ?? 0);
                    const isPending = Boolean(state.newsPendingTrustDomains[domKey]);
                    return `<div class="ns-row"><div class="ns-row-main"><div class="ns-row-title"><span>${escapeHtml(
                      dom
                    )}</span></div><div class="ns-row-meta">${escapeHtml(
                      `${t("chat.col_eff")} ${eff.toFixed(1)}/10 · ${t("chat.ns_personal_score")} ${pers.toFixed(1)} · ${t("chat.ns_system_score")} ${sys.toFixed(1)}`
                    )}</div></div><div class="ns-row-acts"><button type="button" class="btn btn--s" data-ns-reset-trust="${escapeHtml(c.id)}" data-ns-domain="${escapeHtml(dom)}" data-ns-msg="${escapeHtml(msgId)}" ${isPending ? "disabled" : ""}>${escapeHtml(
                      t("chat.ns_reset_short")
                    )}</button></div></div>`;
                  })
                  .join("")}</div>`
              : ""
          }
        </div>
      `;
    }

    if (c.kind === "news_topic_suggestions_card") {
      const d = (c.data ?? {}) as Record<string, unknown>;
      const suggestions = Array.isArray(d.suggestions)
        ? (d.suggestions as Array<Record<string, unknown>>)
        : [];
      const trackedNames = new Set(state.newsTopics.map((tp) => tp.name.trim().toLowerCase()));
      return `
        <div class="card inset" data-settings-card-id="${escapeHtml(c.id)}" data-settings-card-kind="${escapeHtml(c.kind)}">
          <div class="card-h">
            <b>${escapeHtml(cardTitle)}</b>
          </div>
          ${cardSub ? `<div class="settings-card-note">${escapeHtml(cardSub)}</div>` : ""}
          <div class="ns-list">
            ${suggestions
              .map((sg) => {
                const name = String(sg.name ?? "").trim();
                const normName = name.toLowerCase();
                const keywords = Array.isArray(sg.keywords)
                  ? sg.keywords.map((k) => String(k ?? "").trim()).filter(Boolean)
                  : [];
                const reason = String(sg.reason ?? "");
                const isTracked = trackedNames.has(normName);
                const isPending = Boolean(state.newsPendingTopicKeys[normName]);
                return `
                  <div class="ns-row">
                    <div class="ns-row-main">
                      <div class="ns-row-title">${escapeHtml(name)}</div>
                      <div class="ns-row-meta">${escapeHtml(
                        [reason, keywords.slice(0, 3).join(", ")].filter(Boolean).join(" · ")
                      )}</div>
                    </div>
                    <div class="ns-row-acts">
                      ${
                        isTracked
                          ? `<span class="badge ok">${escapeHtml(t("chat.ns_tracked_badge"))}</span>`
                          : `<button type="button" class="btn btn--s btn--primary" data-ns-track-topic="${escapeHtml(name)}" data-ns-topic-kw="${escapeHtml(keywords.join(","))}" data-ns-card="${escapeHtml(c.id)}" data-ns-msg="${escapeHtml(msgId)}" ${isPending ? "disabled" : ""}>${escapeHtml(isPending ? t("chat.ns_tracking_pending") : t("chat.ns_track_topic"))}</button>`
                      }
                    </div>
                  </div>
                `;
              })
              .join("")}
          </div>
        </div>
      `;
    }

    if (c.kind === "news_source_suggestions_card") {
      const d = (c.data ?? {}) as Record<string, unknown>;
      const sourcesList = Array.isArray(d.sources)
        ? (d.sources as Array<Record<string, unknown>>)
        : [];
      const normDom = (val: string) => val.trim().toLowerCase().replace(/^www\./, "");
      const liveByDom = new Map(state.newsSources.map((s) => [normDom(s.domain), s]));
      return `
        <div class="card inset" data-settings-card-id="${escapeHtml(c.id)}" data-settings-card-kind="${escapeHtml(c.kind)}">
          <div class="card-h">
            <b>${escapeHtml(cardTitle)}</b>
          </div>
          ${cardSub ? `<div class="settings-card-note">${escapeHtml(cardSub)}</div>` : ""}
          <div class="ns-list">
            ${sourcesList
              .map((src) => {
                const dom = String(src.domain ?? "").trim();
                const domKey = normDom(dom);
                const live = liveByDom.get(domKey);
                const title = String(src.title || dom);
                const feedUrl = String(src.feed_url ?? live?.feeds?.[0]?.feed_url ?? "");
                const category = String(src.category ?? live?.category ?? "");
                const lang = String(src.language ?? live?.feeds?.[0]?.language ?? "");
                const eff = Number(live?.effective ?? src.effective ?? 0);
                const band = String(live?.band ?? src.band ?? "");
                const hasRss = Boolean(src.has_starter_rss || feedUrl || (live?.feeds?.length ?? 0) > 0);
                const isEnabled = live
                  ? Boolean(live.feeds?.some((f) => f.enabled))
                  : Boolean(src.enabled);
                const isPending = Boolean(state.newsPendingFeedKeys[domKey]);
                const matchedTopics = Array.isArray(src.matched_topics)
                  ? (src.matched_topics as unknown[]).map((x) => String(x ?? "").trim()).filter(Boolean)
                  : [];
                const isDynamic = src.source_origin === "dynamic";
                return `
                  <div class="ns-row">
                    <div class="ns-row-main">
                      <div class="ns-row-title">
                        <span>${escapeHtml(title)}</span>
                        ${title !== dom ? `<span class="ns-row-dom">${escapeHtml(dom)}</span>` : ""}
                        ${isDynamic ? `<span class="badge soft">${escapeHtml(t("chat.ns_dynamic_source_badge"))}</span>` : ""}
                      </div>
                      <div class="ns-row-meta">${escapeHtml(
                        [`${eff.toFixed(1)}/10 (${band})`, category, lang ? lang.toUpperCase() : ""]
                          .filter(Boolean)
                          .join(" · ")
                      )}</div>
                      ${
                        matchedTopics.length > 0
                          ? `<div class="ns-chip-list ns-matched-topics"><span class="ns-matched-label">${escapeHtml(
                              t("chat.ns_matched_topics")
                            )}</span>${matchedTopics
                              .slice(0, 4)
                              .map((mt) => `<span class="badge ns-topic-tag">${escapeHtml(mt)}</span>`)
                              .join("")}</div>`
                          : ""
                      }
                    </div>
                    <div class="ns-row-acts">
                      ${
                        hasRss
                          ? `<button type="button" class="btn btn--s ${isEnabled ?"" : "btn--primary"}" data-ns-toggle-feed="${escapeHtml(dom)}" data-ns-feed-enable="${isEnabled ? "0" : "1"}" data-ns-feed-url="${escapeHtml(feedUrl)}" data-ns-feed-title="${escapeHtml(title)}" data-ns-feed-lang="${escapeHtml(lang)}" data-ns-feed-topics="${escapeHtml(matchedTopics.join("|"))}" data-ns-card="${escapeHtml(c.id)}" data-ns-msg="${escapeHtml(msgId)}" ${isPending ? "disabled" : ""}>${escapeHtml(
                              isPending ? t("chat.ns_saving") : isEnabled ? t("chat.ns_disable_feed") : t("chat.ns_add_enable_feed")
                            )}</button>`
                          : `<span class="badge soft">${escapeHtml(`${eff.toFixed(1)}/10`)}</span>`
                      }
                    </div>
                  </div>
                `;
              })
              .join("")}
          </div>
        </div>
      `;
    }

    if (c.kind === "news_perspectives_preview_card") {
      const d = (c.data ?? {}) as Record<string, unknown>;
      const topic = String(d.topic ?? "").trim();
      const outlets = Array.isArray(d.outlets) ? (d.outlets as Array<Record<string, unknown>>) : [];
      const blindSpots = Array.isArray(d.blind_spots)
        ? (d.blind_spots as unknown[]).map((b) => (typeof b === "string" ? b : String((b as Record<string, unknown>)?.label ?? (b as Record<string, unknown>)?.family ?? ""))).filter(Boolean)
        : [];
      return `
        <div class="card inset" data-settings-card-id="${escapeHtml(c.id)}" data-settings-card-kind="${escapeHtml(c.kind)}">
          <div class="card-h">
            <b>${escapeHtml(cardTitle)}</b>
            ${
              topic
                ? `<button type="button" class="btn btn--s btn--primary" data-ns-open-persp="${escapeHtml(topic)}" data-ns-persp-cluster="${escapeHtml(
                    String(d.cluster_id ?? "")
                  )}" data-ns-persp-story="${escapeHtml(String(d.story_id ?? ""))}">${escapeHtml(t("chat.ns_open_perspectives"))}</button>`
                : ""
            }
          </div>
          ${cardSub ? `<div class="settings-card-note">${escapeHtml(cardSub)}</div>` : ""}
          ${
            outlets.length > 0
              ? `<div class="ns-section-label">${escapeHtml(t("chat.ns_persp_outlets"))}</div>
                <div class="ns-list">${outlets
                  .slice(0, 8)
                  .map(
                    (o) =>
                      `<div class="ns-row"><div class="ns-row-main"><div class="ns-row-title"><span>${escapeHtml(
                        String(o.domain ?? "")
                      )}</span></div><div class="ns-row-meta">${escapeHtml(String(o.title ?? ""))}</div></div><div class="ns-row-acts"><span class="badge soft">${escapeHtml(
                        `${Number(o.trust_effective ?? 0).toFixed(1)}/10`
                      )}</span></div></div>`
                  )
                  .join("")}</div>`
              : ""
          }
          ${
            blindSpots.length > 0
              ? `<div class="ns-section-label">${escapeHtml(t("chat.ns_persp_blind_spots"))}</div>
                <div class="ns-chip-list">${blindSpots
                  .slice(0, 6)
                  .map((b) => `<span class="badge soft">${escapeHtml(b)}</span>`)
                  .join("")}</div>`
              : ""
          }
        </div>
      `;
    }

    if (c.kind === "news_source_trust_card") {
      const d = (c.data ?? {}) as Record<string, unknown>;
      const dom = String(d.domain ?? "").trim();
      const domKey = dom.toLowerCase().replace(/^www\./, "");
      const live = state.newsSources.find((s) => s.domain.toLowerCase().replace(/^www\./, "") === domKey);
      const sysVal = Number(live?.system ?? d.system ?? 5.0);
      const rawPers = live?.personal ?? d.personal;
      const hasPers = rawPers !== null && rawPers !== undefined;
      const persVal = hasPers ? Number(rawPers) : sysVal;
      const effVal = hasPers ? 0.7 * sysVal + 0.3 * persVal : sysVal;
      const isPending = Boolean(state.newsPendingTrustDomains[domKey]);
      return `
        <div class="card inset" data-settings-card-id="${escapeHtml(c.id)}" data-settings-card-kind="${escapeHtml(c.kind)}">
          <div class="card-h">
            <b>${escapeHtml(cardTitle)}</b>
            <span class="badge">${escapeHtml(dom)}</span>
          </div>
          ${cardSub ? `<div class="settings-card-note">${escapeHtml(cardSub)}</div>` : ""}
          <div class="ns-trust-grid">
            <div class="ns-trust-readout">
              <span>${escapeHtml(t("chat.ns_system_score"))}: <b>${sysVal.toFixed(1)}</b></span>
              <span data-ns-trust-pers-label="${escapeHtml(c.id)}">${escapeHtml(t("chat.ns_personal_score"))}: <b>${hasPers ? persVal.toFixed(1) : "system"}</b></span>
              <span data-ns-trust-eff-label="${escapeHtml(c.id)}">${escapeHtml(t("chat.ns_effective_score"))}: <b>${effVal.toFixed(2)}/10</b></span>
            </div>
            <input
              type="range"
              min="0"
              max="10"
              step="0.5"
              value="${persVal.toFixed(1)}"
              class="ns-trust-slider"
              data-ns-trust-range="${escapeHtml(c.id)}"
              data-ns-trust-sys="${sysVal.toFixed(2)}"
              ${isPending ? "disabled" : ""}
            />
            <div class="chat-audit-row">
              <button type="button" class="btn btn--primary btn--s" data-ns-save-trust="${escapeHtml(c.id)}" data-ns-domain="${escapeHtml(dom)}" data-ns-msg="${escapeHtml(msgId)}" ${isPending ? "disabled" : ""}>${escapeHtml(isPending ? t("chat.ns_saving") : t("chat.ns_apply_trust"))}</button>
              <button type="button" class="btn btn--s" data-ns-reset-trust="${escapeHtml(c.id)}" data-ns-domain="${escapeHtml(dom)}" data-ns-msg="${escapeHtml(msgId)}" ${isPending ? "disabled" : ""}>${escapeHtml(t("chat.ns_reset_trust"))}</button>
            </div>
          </div>
        </div>
      `;
    }

    if (c.kind === "news_add_feed_card") {
      const d = (c.data ?? {}) as Record<string, unknown>;
      const dom = String(d.domain ?? "").trim();
      const domKey = dom.toLowerCase().replace(/^www\./, "");
      const titleVal = String(d.title ?? dom);
      const isPending = Boolean(state.newsPendingFeedKeys[`add:${c.id}`] || (domKey && state.newsPendingFeedKeys[domKey]));
      const suggs = Array.isArray(d.suggestions)
        ? (d.suggestions as Array<Record<string, unknown>>).filter(
            (sg) => Boolean(sg.has_starter_rss || sg.feed_url)
          )
        : [];
      return `
        <div class="card inset" data-settings-card-id="${escapeHtml(c.id)}" data-settings-card-kind="${escapeHtml(c.kind)}">
          <div class="card-h">
            <b>${escapeHtml(cardTitle)}</b>
          </div>
          ${cardSub ? `<div class="settings-card-note">${escapeHtml(cardSub)}</div>` : ""}
          <div class="ns-add-feed-form">
            <input type="url" class="settings-card-input" placeholder="https://example.com/rss.xml" data-ns-feed-url-input="${escapeHtml(c.id)}" ${isPending ? "disabled" : ""} />
            <input type="text" class="settings-card-input" placeholder="Source title (optional)" value="${escapeHtml(titleVal)}" data-ns-feed-title-input="${escapeHtml(c.id)}" ${isPending ? "disabled" : ""} />
            <button type="button" class="btn btn--primary btn--s" data-ns-submit-feed="${escapeHtml(c.id)}" data-ns-domain="${escapeHtml(dom)}" data-ns-msg="${escapeHtml(msgId)}" ${isPending ? "disabled" : ""}>${escapeHtml(isPending ? t("chat.ns_saving") : t("chat.ns_add_enable_feed"))}</button>
          </div>
          ${
            suggs.length > 0
              ? `<div class="ns-chip-list">${suggs
                  .slice(0, 6)
                  .map(
                    (sg) => {
                      const sgDom = String(sg.domain ?? "");
                      const sgKey = sgDom.trim().toLowerCase().replace(/^www\./, "");
                      const sgPending = Boolean(state.newsPendingFeedKeys[sgKey]);
                      return `<button type="button" class="chip" data-ns-toggle-feed="${escapeHtml(sgDom)}" data-ns-feed-enable="1" data-ns-feed-url="${escapeHtml(String(sg.feed_url ?? ""))}" data-ns-feed-title="${escapeHtml(String(sg.title || sgDom || ""))}" data-ns-card="${escapeHtml(c.id)}" data-ns-msg="${escapeHtml(msgId)}" ${sgPending ? "disabled" : ""}>${escapeHtml(String(sg.title || sgDom || ""))}</button>`;
                    }
                  )
                  .join("")}</div>`
              : ""
          }
        </div>
      `;
    }

    if (c.kind === "app_updates_card") {
      const up = state.appUpdateStatus;
      const autoCheck = getAutoUpdateCheckPref();
      const autoDownload = getAutoUpdateDownloadPref();
      const targetVer = up.downloadedVersion || up.availableVersion;
      const statusText = up.error || up.message;
      const showProgress = up.downloading || up.installing;
      const installLabel = up.installing
        ? t("settings.app_installing_update")
        : up.downloadedVersion
          ? t("settings.app_restart_install_btn", { version: up.downloadedVersion })
          : targetVer
            ? t("settings.app_install_update_btn", { version: targetVer })
            : "";
      return `
        <div class="card inset" data-settings-card-id="${escapeHtml(c.id)}" data-settings-card-msg="${escapeHtml(msgId)}" data-settings-card-kind="app_updates_card">
          <div class="card-h">
            <b>${escapeHtml(cardTitle)}</b>
            <span class="badge soft end">${escapeHtml(t("settings.app_version_label", { version: up.currentVersion || String(d.app_version || "0.5.4") }))}</span>
            ${
              up.downloadedVersion
                ? `<span class="badge accent">${escapeHtml(t("settings.app_update_ready_badge", { version: up.downloadedVersion }))}</span>`
                : ""
            }
          </div>
          ${statusText ? `<div class="settings-card-note" data-sc-update-status="${escapeHtml(c.id)}">${escapeHtml(statusText)}</div>` : cardSub ? `<div class="settings-card-note" data-sc-update-status="${escapeHtml(c.id)}">${escapeHtml(cardSub)}</div>` : ""}
          ${
            showProgress
              ? `<div class="lm-progress-track" data-sc-update-track="${escapeHtml(c.id)}"><div class="lm-progress-fill" data-sc-update-progress="${escapeHtml(c.id)}" style="width:${Math.max(0, Math.min(100, up.progressPct))}%"></div></div>`
              : ""
          }
          <div class="kb-update-toggles">
            <label class="kb-tel-toggle">
              <input type="checkbox" data-sc-update-auto-check="${escapeHtml(c.id)}" data-sc-msg="${escapeHtml(msgId)}" ${autoCheck ? "checked" : ""} />
              <span>${escapeHtml(t("settings.app_auto_check_label"))}</span>
            </label>
            <label class="kb-tel-toggle ${!autoCheck ?"muted" : ""}">
              <input type="checkbox" data-sc-update-auto-download="${escapeHtml(c.id)}" data-sc-msg="${escapeHtml(msgId)}" ${autoDownload ? "checked" : ""} ${!autoCheck ? "disabled" : ""} />
              <span>${escapeHtml(t("settings.app_auto_download_label"))}</span>
            </label>
          </div>
          <div class="settings-card-actions mt-2">
            <button type="button" class="btn" data-sc-update-check="${escapeHtml(c.id)}" data-sc-msg="${escapeHtml(msgId)}" ${up.checking || up.installing ? "disabled" : ""}>${escapeHtml(up.checking ? t("settings.app_checking_update") : t("settings.app_check_update_btn"))}</button>
            ${
              targetVer
                ? `<button type="button" class="btn btn--primary" data-sc-update-install="${escapeHtml(c.id)}" data-sc-msg="${escapeHtml(msgId)}" ${up.installing ? "disabled" : ""}>${escapeHtml(installLabel)}</button>`
                : ""
            }
          </div>
        </div>
      `;
    }

    if (c.kind === "appearance_card") {
      const themeNow = getUiThemePref();
      const layoutNow = getUiLayoutPref();
      return `
        <div class="card inset" data-settings-card-id="${escapeHtml(c.id)}" data-settings-card-msg="${escapeHtml(msgId)}" data-settings-card-kind="appearance_card">
          <div class="card-h">
            <b>${escapeHtml(cardTitle)}</b>
          </div>
          <div class="form-row">
            <span class="muted">${escapeHtml(t("settings.theme"))}</span>
            <div class="seg" role="group" aria-label="${escapeHtml(t("settings.theme"))}">
              <button type="button" data-sc-app-theme="system" data-sc-card="${escapeHtml(c.id)}" data-sc-msg="${escapeHtml(msgId)}" aria-pressed="${themeNow === "system"}">${escapeHtml(t("settings.theme_system"))}</button>
              <button type="button" data-sc-app-theme="light" data-sc-card="${escapeHtml(c.id)}" data-sc-msg="${escapeHtml(msgId)}" aria-pressed="${themeNow === "light"}">${escapeHtml(t("settings.theme_light"))}</button>
              <button type="button" data-sc-app-theme="dark" data-sc-card="${escapeHtml(c.id)}" data-sc-msg="${escapeHtml(msgId)}" aria-pressed="${themeNow === "dark"}">${escapeHtml(t("settings.theme_dark"))}</button>
            </div>
            <span class="muted">${escapeHtml(t("settings.layout"))}</span>
            <div class="seg" role="group" aria-label="${escapeHtml(t("settings.layout"))}">
              <button type="button" data-sc-app-layout="floating" data-sc-card="${escapeHtml(c.id)}" data-sc-msg="${escapeHtml(msgId)}" aria-pressed="${layoutNow === "floating"}">${escapeHtml(t("settings.layout_floating"))}</button>
              <button type="button" data-sc-app-layout="flush" data-sc-card="${escapeHtml(c.id)}" data-sc-msg="${escapeHtml(msgId)}" aria-pressed="${layoutNow === "flush"}">${escapeHtml(t("settings.layout_flush"))}</button>
            </div>
          </div>
        </div>
      `;
    }

    if (c.kind === "telemetry_feedback_card") {
      const sum = state.telemetrySummary;
      const totalEv = sum ? Number(sum.totals.total_events || 0) : Number(d.total_events ?? 0);
      const errEv = sum ? Number(sum.totals.error_events || 0) : Number(d.error_events ?? 0);
      const pendingEv = sum ? Number(sum.totals.unexported_events || 0) : Number(d.unexported_events ?? 0);
      const hostedOn = sum ? Boolean(sum.instance?.hosted_sync_enabled) : Boolean(d.hosted_sync_enabled);
      const routingSigs = state.routingPolicy ? Number(state.routingPolicy.total_signals || 0) : Number(d.routing_signals ?? 0);
      const routingRules = state.routingPolicy ? state.routingPolicy.rules.length : Number(d.routing_rules_count ?? 0);
      const fbKind = (String(d.feedback_kind ?? "bug") as "bug" | "feature" | "support");
      const fbSubj = String(d.feedback_subject ?? "");
      return `
        <div class="card inset" data-settings-card-id="${escapeHtml(c.id)}" data-settings-card-msg="${escapeHtml(msgId)}" data-settings-card-kind="telemetry_feedback_card">
          <div class="card-h">
            <b>${escapeHtml(cardTitle)}</b>
            <span class="badge ${hostedOn ?"good" : "soft"} end">${escapeHtml(hostedOn ? t("chat.sc_telemetry_hosted_on") : t("chat.sc_telemetry_hosted_off"))}</span>
          </div>
          <div class="kb-tel-meta-row">
            <span class="badge soft">${escapeHtml(t("settings.telemetry_total"))}: ${totalEv}</span>
            <span class="badge ${errEv > 0 ?"warn" : "soft"}">${escapeHtml(t("settings.telemetry_errors"))}: ${errEv}</span>
            <span class="badge soft">${escapeHtml(t("settings.telemetry_pending"))}: ${pendingEv}</span>
            <span>${escapeHtml(t("chat.sc_telemetry_routing_line", { signals: routingSigs, rules: routingRules }))}</span>
          </div>
          <div class="settings-card-actions mt-2">
            <button type="button" class="btn btn--primary" data-sc-open-feedback="${escapeHtml(c.id)}" data-sc-fb-kind="${escapeHtml(fbKind)}" data-sc-fb-subj="${escapeHtml(fbSubj)}">${escapeHtml(t("settings.telemetry_feedback_btn"))}</button>
            <button type="button" class="btn" data-sc-tel-action="refresh" data-sc-card="${escapeHtml(c.id)}" data-sc-msg="${escapeHtml(msgId)}" ${state.telemetryBusy ? "disabled" : ""}>${escapeHtml(t("settings.telemetry_refresh_btn"))}</button>
            ${
              hostedOn
                ? `<button type="button" class="btn" data-sc-tel-action="sync" data-sc-card="${escapeHtml(c.id)}" data-sc-msg="${escapeHtml(msgId)}" ${state.telemetryBusy ? "disabled" : ""}>${escapeHtml(t("settings.telemetry_sync_btn"))}</button>`
                : ""
            }
          </div>
        </div>
      `;
    }

    if (c.kind === "content_translation_card") {
      const tr = state.contentTranslationConfig;
      const primLang = tr ? tr.primary_language : String(d.primary_language ?? "en");
      const knownLangs = tr ? tr.known_languages : (Array.isArray(d.known_languages) ? d.known_languages.map(String) : ["en"]);
      const autoMail = tr ? Boolean(tr.auto_translate_mail) : Boolean(d.auto_translate_mail);
      const autoPromos = tr ? Boolean(tr.mail_include_promos_pings) : Boolean(d.mail_include_promos_pings);
      const autoNews = tr ? Boolean(tr.auto_translate_news) : Boolean(d.auto_translate_news);
      const unlocked = tr ? Boolean(tr.unlocked) : Boolean(d.unlocked);
      return `
        <div class="card inset" data-settings-card-id="${escapeHtml(c.id)}" data-settings-card-msg="${escapeHtml(msgId)}" data-settings-card-kind="content_translation_card">
          <div class="card-h">
            <b>${escapeHtml(cardTitle)}</b>
            <span class="badge soft end">${escapeHtml(t("chat.sc_tr_primary_badge", { lang: primLang.toUpperCase() }))}</span>
          </div>
          <div class="kb-tel-meta-row">
            <span>${escapeHtml(t("chat.sc_tr_known_badge", { langs: knownLangs.map((k) => k.toUpperCase()).join(", ") }))}</span>
          </div>
          <div class="kb-update-toggles mt-2">
            <label class="kb-tel-toggle ${!unlocked ?"muted" : ""}">
              <input type="checkbox" data-sc-ctr-field="auto_translate_mail" data-sc-card="${escapeHtml(c.id)}" data-sc-msg="${escapeHtml(msgId)}" ${autoMail ? "checked" : ""} ${!unlocked ? "disabled" : ""} />
              <span>${escapeHtml(t("settings.tr_mail_auto"))}</span>
            </label>
            <label class="kb-tel-toggle ${!unlocked ?"muted" : ""}">
              <input type="checkbox" data-sc-ctr-field="mail_include_promos_pings" data-sc-card="${escapeHtml(c.id)}" data-sc-msg="${escapeHtml(msgId)}" ${autoPromos ? "checked" : ""} ${!unlocked ? "disabled" : ""} />
              <span>${escapeHtml(t("settings.tr_mail_promos"))}</span>
            </label>
            <label class="kb-tel-toggle ${!unlocked ?"muted" : ""}">
              <input type="checkbox" data-sc-ctr-field="auto_translate_news" data-sc-card="${escapeHtml(c.id)}" data-sc-msg="${escapeHtml(msgId)}" ${autoNews ? "checked" : ""} ${!unlocked ? "disabled" : ""} />
              <span>${escapeHtml(t("settings.tr_news_auto"))}</span>
            </label>
          </div>
        </div>
      `;
    }

    if (c.kind === "clarify_card") {
      const questions = Array.isArray(d.questions)
        ? (d.questions as Array<{
            id?: string;
            slot?: string;
            prompt?: string;
            chips?: Array<{ label?: string; value?: string }>;
          }>).slice(0, 2)
        : [];
      const justShowLabel = String(d.just_show_me_label ?? t("chat.clarify_just_show_me"));
      const qsHtml = questions
        .map((q) => {
          const promptTxt = String(q?.prompt ?? "").trim();
          const chips = Array.isArray(q?.chips) ? q.chips.slice(0, 6) : [];
          const chipsHtml =
            chips.length > 0
              ? `<div class="clarify-chips">${chips
                  .map((ch) => {
                    const lbl = String(ch?.label ?? ch?.value ?? "").trim();
                    const val = String(ch?.value ?? lbl).trim();
                    if (!lbl) return "";
                    return `<button type="button" class="chip" data-sc-clarify-chip="${escapeHtml(c.id)}" data-sc-msg="${escapeHtml(msgId)}" data-sc-choice-val="${escapeHtml(val)}" data-sc-choice-lbl="${escapeHtml(lbl)}" ${isCardBusy ? "disabled" : ""}>${escapeHtml(lbl)}</button>`;
                  })
                  .join("")}</div>`
              : "";
          return promptTxt || chipsHtml
            ? `<div class="clarify-q-block">${promptTxt ? `<div class="clarify-q-prompt">${escapeHtml(promptTxt)}</div>` : ""}${chipsHtml}</div>`
            : "";
        })
        .filter(Boolean)
        .join("");

      return `
        <div class="card inset" data-settings-card-id="${escapeHtml(c.id)}" data-settings-card-msg="${escapeHtml(msgId)}" data-settings-card-kind="clarify_card">
          <div class="card-h">
            <b>${escapeHtml(cardTitle)}</b>
          </div>
          ${cardSub ? `<div class="settings-card-note">${escapeHtml(cardSub)}</div>` : ""}
          ${cardErrHtml}
          ${qsHtml ? `<div class="clarify-card-qs">${qsHtml}</div>` : ""}
          <div class="clarify-actions">
            <button type="button" class="btn" data-sc-clarify-skip="${escapeHtml(c.id)}" data-sc-msg="${escapeHtml(msgId)}" data-sc-choice-val="Just show me" data-sc-choice-lbl="${escapeHtml(justShowLabel)}" ${isCardBusy ? "disabled" : ""}>${escapeHtml(justShowLabel)}</button>
            <span class="settings-card-note">${escapeHtml(t("chat.clarify_reply_hint"))}</span>
          </div>
        </div>
      `;
    }

    return `
      <div class="card inset" data-settings-card-id="${escapeHtml(c.id)}" data-settings-card-kind="${escapeHtml(c.kind)}">
        <div class="card-h">
          <b>${escapeHtml(cardTitle)}</b>
        </div>
        ${cardSub ? `<div class="settings-card-note">${escapeHtml(cardSub)}</div>` : ""}
        ${
          c.kind === "settings_status_card" && Boolean(d.open_lock_settings)
            ? `<div class="clarify-actions"><button type="button" class="btn btn--s" data-sc-open-lock-settings="1">${escapeHtml(t("settings.open_lock_settings_btn"))}</button></div>`
            : c.kind === "settings_status_card" &&
                ((typeof d.scroll_target === "string" && SETTINGS_LINK_ID_RE.test(d.scroll_target)) ||
                  (Boolean(d.open_section) && SETTINGS_LINK_ID_RE.test(String(d.section ?? ""))))
              ? `<div class="clarify-actions"><button type="button" class="btn btn--s" data-sc-open-settings-section="${escapeHtml(String(d.section ?? ""))}" data-sc-open-settings-target="${escapeHtml(String(d.scroll_target ?? ""))}">${escapeHtml(t("chat.sc_open_settings_btn"))}</button></div>`
              : ""
        }
      </div>
    `;
  };

  return `
    <div class="chat-section-block" data-settings-cards-msg="${escapeHtml(msgId)}">
      ${cards.map(renderCard).join("")}
    </div>
  `;
}

function renderChatNewsStoriesSectionHtml(
  msgId: string,
  resultShape: ChatResultShape | undefined
): string {
  if (resultShape?.kind !== "news_stories" || !(resultShape.stories?.length ?? 0)) {
    return "";
  }
  const allStories = resultShape.stories ?? [];
  const shown = allStories.slice(0, 6);
  const totalAvail = Math.max(
    shown.length,
    resultShape.total_available ?? shown.length
  );
  const isOpen = Boolean(msgId && state.expandedNewsStoryLists[msgId]);
  const showMoreBtn =
    totalAvail > 6 || shown.length >= 6
      ? `<div class="news-chat-more-row">
          <button type="button" class="btn" data-chat-show-more-news="${escapeHtml(resultShape.query ?? "")}">${escapeHtml(t("news.show_more_in_news"))}</button>
        </div>`
      : "";
  const bodyHtml = isOpen
    ? `<div class="news-story-list">
        ${shown
          .map((st) => renderNewsStoryCardHtml(st, { inChat: true }))
          .join("")}
      </div>
      ${showMoreBtn}`
    : "";
  return renderDisclosureHtml({
    open: isOpen,
    title: t("news.chat_stories_label"),
    count: shown.length,
    triggerAttrs: `data-toggle-news-stories="${escapeHtml(msgId)}"`,
    bodyHtml,
    extraClass: "chat-section-block news-chat-stories chat-news-stories",
  });
}

/** v0.44: readable name for a `search_backend` value ("browser:google" -> "Google (private tab)"). */
export function formatSearchBackendLabel(backend: string): string {
  const b = String(backend || "").trim().toLowerCase();
  if (b.startsWith("browser:")) {
    const id = b.slice("browser:".length);
    const engine = (SEARCH_ENGINE_IDS as readonly string[]).includes(id) ? getSearchEngineLabel(id as SearchEngineId) : id;
    return t("chat.search_backend_browser", { engine });
  }
  const apiNames: Record<string, string> = {
    brave: "Brave Search API",
    kagi: "Kagi API",
    serper: "Serper API",
    wikipedia_api: "Wikipedia",
    wikipedia: "Wikipedia",
    nominatim: "OpenStreetMap",
    mapbox: "Mapbox",
  };
  if (!b || b === "ddgs" || b === "none" || b === "duckduckgo") return t("chat.search_backend_basic");
  return apiNames[b] ?? b;
}

export function renderMessageBlock(
  msgId: string,
  role: string,
  content: string,
  model: string | null,
  sourceIdsJson: string | null,
  citedSources?: CitedSourcePreview[],
  proposals?: BrainProposalItem[],
  citationCheck?: CitationCheckEntry[],
  citationsOk?: number | null,
  citationsFlagged?: number | null,
  findings?: FindingItem[],
  brainSources?: BrainCitationItem[],
  emailCards?: ChatEmailCard[],
  answerMeta?: AnswerMeta,
  emailDraft?: MailComposeDraft,
  images?: ChatImageAttachment[],
  stagedFiles?: StagedSettingsFile[],
  uiCards?: SettingsUiCard[],
  resultShape?: ChatResultShape,
  chatArtifacts?: ChatArtifact[],
  cloudDisclosure?: import("./types").CloudPrivateDisclosure,
  routingSuggestions?: RoutingSuggestionItem[],
  searchRewrites?: import("./types").SearchRewriteEntry[],
  searchBackends?: string[]
): string {
  let sourceIds: string[] = [];
  if (sourceIdsJson) {
    try {
      sourceIds = JSON.parse(sourceIdsJson) as string[];
    } catch {
      sourceIds = [];
    }
  }

  const trimmed = content.trim();
  const lockStoppedText = t("lock.stream_stopped");
  const isLockStoppedMsg =
    role === "assistant" &&
    (trimmed === lockStoppedText ||
      trimmed.endsWith(lockStoppedText) ||
      trimmed.endsWith("Stopped when Satz locked."));
  const userStoppedText = t("chat.stopped_by_user");
  const isUserStoppedMsg =
    role === "assistant" &&
    (trimmed === userStoppedText ||
      trimmed.endsWith(`\n${userStoppedText}`) ||
      trimmed.endsWith("\nStopped"));
  const isStoppedMsg = isLockStoppedMsg || isUserStoppedMsg;
  const isErrorMsg =
    role === "assistant" &&
    !isStoppedMsg &&
    (trimmed === "(no response)" ||
      trimmed.startsWith("[err]") ||
      trimmed.startsWith("[error:") ||
      trimmed.startsWith("gemma stopped responding after 30 s.") ||
      trimmed.startsWith("model stopped responding after 30 s.") ||
      trimmed.startsWith("models [offline]"));

  const plainErr = isErrorMsg ? formatPlainErrorMessage(content) : null;
  const debugExpanded = Boolean(state.expandedDebugMessages[msgId]);
  const rawFormattedBody = plainErr
    ? escapeHtml(plainErr.summary)
    : formatCitationsInText(content, sourceIds, citationCheck, brainSources, {
        formatEmailBlocks: role !== "user",
      });
  const answerBlocksOn = role !== "user" && !plainErr && isChatAnswerBlocksEnabled();
  const formattedBody = answerBlocksOn ? renderAnswerBlocks(rawFormattedBody) : rawFormattedBody;

  if (role === "user") {
    const attached = Array.isArray(images) ? images : [];
    const attachedStaged = Array.isArray(stagedFiles) ? stagedFiles : [];
    if (attached.length === 0 && attachedStaged.length === 0) {
      return `<div class="msg user"><div class="bubble">${formattedBody}</div></div>`;
    }
    const stagedBadgesHtml =
      attachedStaged.length > 0
        ? `<div class="composer-ctx">${attachedStaged
            .map(
              (sf) =>
                `<span class="badge accent">${icon("doc", "ico-sm")}<span class="truncate">${escapeHtml(sf.filename)} · ${escapeHtml(sf.summary)}</span></span>`
            )
            .join("")}</div>`
        : "";
    const imgsHtml =
      attached.length > 0
        ? `<div class="msg-you-images">${attached
            .map(
              (img, idx) => `
          <button
            type="button"
            class="msg-you-img-btn"
            data-preview-msg-id="${escapeHtml(msgId)}"
            data-preview-msg-img="${idx}"
            title="${escapeHtml(t("chat.preview_img_title", { name: img.name || t("chat.img_indexed", { idx: idx + 1 }) }))}"
            aria-label="${escapeHtml(t("chat.preview_img_title", { name: img.name || t("chat.img_indexed", { idx: idx + 1 }) }))}"
          >
            <img class="msg-you-img" src="${escapeHtml(img.data_url)}" alt="${escapeHtml(img.name || t("chat.img_attached_indexed", { idx: idx + 1 }))}" />
          </button>`
            )
            .join("")}</div>`
        : "";
    const trimmedContent = content.trim();
    const textHtml = trimmedContent
      ? `<div class="msg-you-text">${formattedBody}</div>`
      : "";
    return `<div class="msg user"><div class="bubble msg-you ${attached.length > 0 ?"has-images" : ""}">${stagedBadgesHtml}${imgsHtml}${textHtml}</div></div>`;
  }

  const modelLabel = model ? escapeHtml(model) : "";
  const srcCountLabel =
    sourceIds.length > 0 ? ` · ${t("rail.src_count", { count: sourceIds.length })}` : "";
  const citeStatsLabel =
    typeof citationsOk === "number" || typeof citationsFlagged === "number"
      ? (citationsFlagged ?? 0) > 0
        ? t("chat.cite_stats_flagged", { ok: citationsOk ?? 0, flagged: citationsFlagged ?? 0 })
        : (citationsOk ?? 0) > 0
          ? t("chat.cite_stats", { ok: citationsOk })
          : ""
      : "";

  let readFooterHtml = "";
  if (role === "assistant" && !isErrorMsg && sourceIds.length > 0) {
    let totalSent = 0;
    let cutCount = 0;
    let manifestCount = 0;
    let expandedCount = 0;
    for (const sid of sourceIds) {
      const st = state.sourceStats[sid];
      if (st) {
        totalSent += st.chars_sent || st.chars_captured || 0;
        if (st.context_tier === "manifest") {
          manifestCount += 1;
        } else if (st.context_tier === "expanded") {
          expandedCount += 1;
          if (st.was_cut) cutCount += 1;
        } else if (st.was_cut) {
          cutCount += 1;
        }
      } else {
        const dbSrc = findSourceAcrossDetails(sid);
        const chars = dbSrc?.text_chars ?? 0;
        totalSent += Math.min(6000, chars);
        if (chars > 6000) cutCount += 1;
      }
    }
    const tierNotes: string[] = [];
    if (manifestCount > 0) tierNotes.push(t("chat.tier_manifest", { count: manifestCount }));
    if (expandedCount > 0) tierNotes.push(t("chat.tier_expanded", { count: expandedCount }));
    if (cutCount > 0 || (manifestCount === 0 && expandedCount === 0)) {
      tierNotes.push(t("chat.tier_cut", { count: cutCount }));
    }
    const sourceRowsHtml = sourceIds
      .map((sid, idx) => {
        const st = state.sourceStats[sid];
        const dbSrc = findSourceAcrossDetails(sid);
        const url = (dbSrc?.url || (sid.startsWith("http") ? sid : "")).trim();
        const label = (dbSrc?.title || dbSrc?.domain || url || sid).trim();
        const sentChars = st ? st.chars_sent || st.chars_captured || 0 : dbSrc?.text_chars ?? 0;
        const stText =
          sentChars > 0
            ? t("chat.chars_count", { count: sentChars.toLocaleString() })
            : "";
        const inner = `<span class="n">${idx + 1}</span><span class="u">${escapeHtml(label)}</span>${stText ? `<span class="st">${escapeHtml(stText)}</span>` : ""}`;
        return url.startsWith("http")
          ? `<button type="button" class="src-row" data-open-tab-url="${escapeHtml(url)}" data-open-tab-title="${escapeHtml(label)}">${inner}</button>`
          : `<div class="src-row">${inner}</div>`;
      })
      .join("");
    readFooterHtml = renderDisclosureHtml({
      open: Boolean(msgId && state.expandedReadSourcesByMsg[msgId]),
      title: tCount("chat.read_sources_head", sourceIds.length),
      subtitle: `${t("chat.chars_count", { count: totalSent.toLocaleString() })}${tierNotes.length > 0 ? ` · ${tierNotes.join(" · ")}` : ""}`,
      triggerAttrs: `data-toggle-read-sources="${escapeHtml(msgId)}"`,
      bodyHtml: sourceRowsHtml,
      extraClass: "msg-sources",
    });
  }

  const originNow = state.activeDetail?.conversation.origin ?? "chat";
  const isSettingsConv = originNow === "settings" || originNow === "news_settings";
  let lastPromptHere =
    state.lastPromptByConv[state.activeDetail?.conversation.id ?? ""] ?? "";
  if (!lastPromptHere && msgId) {
    const msgsList =
      state.activeDetail?.messages ?? state.newsPerspectivesDetail?.messages ?? [];
    const curIdx = msgsList.findIndex((m) => m.id === msgId);
    const searchEnd = curIdx >= 0 ? curIdx : msgsList.length;
    for (let i = searchEnd - 1; i >= 0; i -= 1) {
      if (msgsList[i]?.role === "user" && msgsList[i]?.content.trim()) {
        lastPromptHere = msgsList[i].content.trim();
        break;
      }
    }
  }
  const showFlaggedRecovery =
    !isErrorMsg && !isStoppedMsg && (citationsFlagged ?? 0) > 0 && Boolean(lastPromptHere);
  const retryButtonHtml =
    isErrorMsg || isStoppedMsg || showFlaggedRecovery
      ? `
      <div class="chat-audit-row">
        ${
          lastPromptHere
            ? `<button type="button" class="btn ${isErrorMsg || isStoppedMsg ? "btn--primary" : ""}" data-retry-prompt="${escapeHtml(lastPromptHere)}" data-msg-id="${escapeHtml(msgId)}">${escapeHtml(t("common.retry"))}</button>
               ${!isSettingsConv ? `<button type="button" class="btn" data-use-planck-prompt="${escapeHtml(lastPromptHere)}" data-msg-id="${escapeHtml(msgId)}">${escapeHtml(t("chat.use_planck"))}</button>` : ""}`
            : ""
        }
        ${
          isErrorMsg
            ? `<button type="button" class="btn" data-open-models-settings>${escapeHtml(t("chat.open_models_settings"))}</button>`
            : ""
        }
        ${
          plainErr && plainErr.rawDetail && plainErr.rawDetail !== plainErr.summary
            ? `<button type="button" class="btn" data-toggle-debug-msg="${escapeHtml(msgId)}">${escapeHtml(t("chat.debug"))}</button>`
            : ""
        }
      </div>
      ${
        debugExpanded && plainErr
          ? `<div class="card inset muted">${escapeHtml(plainErr.rawDetail)}</div>`
          : ""
      }
    `
      : "";

  const ytVideos: Array<{ videoId: string; title: string; url: string }> = [];
  const seenVidIds = new Set<string>();
  const addYtIfMatch = (rawUrl: string, rawTitle: string) => {
    const m = rawUrl.match(
      /(?:youtube\.com\/watch\?v=|youtu\.be\/|youtube\.com\/embed\/)([A-Za-z0-9_-]{11})/
    );
    if (m && !seenVidIds.has(m[1])) {
      seenVidIds.add(m[1]);
      ytVideos.push({
        videoId: m[1],
        title: rawTitle || t("chat.yt_video", { id: m[1] }),
        url: `https://www.youtube.com/watch?v=${m[1]}`,
      });
    }
  };
  for (const f of findings ?? []) {
    addYtIfMatch(f.page_url || f.image_url, f.title);
  }
  for (const cs of citedSources ?? []) {
    addYtIfMatch(cs.url, cs.title);
  }
  for (const sid of sourceIds) {
    const dbSrc = findSourceAcrossDetails(sid);
    const candUrl = (dbSrc?.url || (sid.startsWith("http") ? sid : "")).trim();
    if (candUrl) {
      addYtIfMatch(candUrl, dbSrc?.title || t("chat.yt_video", { id: candUrl }));
    }
  }

  const embeddedVideosHtml =
    ytVideos.length > 0
      ? `
      <div class="chat-section-block">
        <div class="label">${escapeHtml(t("chat.videos"))} <span class="ct">${ytVideos.length}</span></div>
        <div class="video-grid">
          ${ytVideos
            .slice(0, 4)
            .map(
              (v) => `
            <div class="card chat-video-card">
              <button
                type="button"
                class="chat-video-thumb"
                data-open-tab-url="${escapeHtml(v.url)}"
                data-open-tab-title="${escapeHtml(v.title)}"
                title="${escapeHtml(v.title)}"
              >
                <img src="https://i.ytimg.com/vi/${escapeHtml(v.videoId)}/hqdefault.jpg" alt="${escapeHtml(v.title)}" loading="lazy" referrerpolicy="no-referrer" />
                <span class="badge accent chat-video-play">${icon("external", "ico-sm")}</span>
              </button>
              <div class="card-h">
                <span class="truncate" title="${escapeHtml(v.title)}">${escapeHtml(v.title)}</span>
                <button type="button" class="btn btn--ghost btn--s end" data-open-tab-url="${escapeHtml(v.url)}" data-open-tab-title="${escapeHtml(v.title)}">${escapeHtml(t("mail.open_tab"))}</button>
              </div>
            </div>
          `
            )
            .join("")}
        </div>
      </div>
    `
      : "";

  const nonVideoFindings = (findings ?? []).filter(
    (f) =>
      !/(?:youtube\.com\/watch\?v=|youtu\.be\/)/.test(
        f.page_url || f.image_url || ""
      )
  );

  const isNonBrowsingArtifactOrigin =
    originNow === "mail" ||
    originNow === "news" ||
    originNow === "news_perspectives";
  const allowPagePreviewCards =
    !isNonBrowsingArtifactOrigin &&
    !isChatArtifactsEnabled() &&
    (!resultShape || resultShape.kind === "page_previews");

  const effectiveCitedSources: CitedSourcePreview[] = allowPagePreviewCards
    ? [...(citedSources ?? [])]
    : [];
  const seenPreviewUrls = new Set(
    effectiveCitedSources.map((cs) => cs.url.trim()).filter(Boolean)
  );
  if (allowPagePreviewCards && role === "assistant" && !isErrorMsg) {
    // 1. Hydrate from grounded AnswerMeta sources when present
    for (const ms of answerMeta?.sources ?? []) {
      const mUrl = (ms.url || "").trim();
      if (
        mUrl.startsWith("http") &&
        !seenPreviewUrls.has(mUrl) &&
        !/(?:youtube\.com\/watch\?v=|youtu\.be\/)/.test(mUrl)
      ) {
        seenPreviewUrls.add(mUrl);
        effectiveCitedSources.push({
          url: mUrl,
          title: ms.title || mUrl,
          domain: ms.domain,
          snippet: ms.snippet,
          image_url: ms.image_url,
          trust: ms.trust?.effective ?? null,
        });
      }
    }
    // 2. Hydrate from HTTP(S) `sourceIds` or matching `state.activeDetail.sources`
    for (const sid of sourceIds) {
      if (effectiveCitedSources.length >= 6) break;
      const dbSrc = findSourceAcrossDetails(sid);
      const candUrl = (
        dbSrc?.url || (sid.startsWith("http") ? sid : "")
      ).trim();
      const candTitle = (dbSrc?.title || candUrl).trim();
      if (
        candUrl.startsWith("http") &&
        !seenPreviewUrls.has(candUrl) &&
        !/(?:youtube\.com\/watch\?v=|youtu\.be\/)/.test(candUrl)
      ) {
        seenPreviewUrls.add(candUrl);
        effectiveCitedSources.push({ url: candUrl, title: candTitle || candUrl });
      }
    }
  }

  const pagePreviewCardsHtml =
    allowPagePreviewCards && effectiveCitedSources.length > 0
      ? `
      <div class="chat-section-block">
        <div class="label">${escapeHtml(t("chat.page_previews"))} <span class="ct">${effectiveCitedSources.length}</span></div>
        <div class="preview-grid">
          ${effectiveCitedSources
            .slice(0, 6)
            .map((cs, idx) => {
              const pv = resolveRichCitedPreview(cs, answerMeta, findings);
              const dom = pv.domain || extractDomain(cs.url);
              const mediaHtml = pv.image_url
                ? `<div class="preview-card-media"><img class="preview-card-thumb" src="${escapeHtml(pv.image_url)}" alt="" loading="lazy" referrerpolicy="no-referrer" /></div>`
                : "";
              const snippetHtml = pv.snippet
                ? `<div class="preview-card-snippet">${escapeHtml(pv.snippet)}</div>`
                : "";
              const trustHtml =
                pv.trust !== null
                  ? `<span class="preview-card-trust">${pv.trust.toFixed(1)}/10</span>`
                  : "";
              return `
              <div class="card link preview-card" data-open-tab-url="${escapeHtml(cs.url)}" data-open-tab-title="${escapeHtml(pv.title)}">
                ${mediaHtml}
                <div class="preview-card-body">
                  <div class="preview-card-head">
                    <span class="preview-card-idx">${idx + 1}</span>
                    ${renderSiteFaviconHtml(cs.url, pv.favicon_url, "globe")}
                    <span class="preview-card-dom">${escapeHtml(dom)}</span>
                    ${trustHtml}
                    <button type="button" class="btn btn--ghost btn--s end" data-open-tab-url="${escapeHtml(cs.url)}" data-open-tab-title="${escapeHtml(pv.title)}">${escapeHtml(t("mail.open_tab"))}</button>
                  </div>
                  <div class="preview-card-title" title="${escapeHtml(pv.title)}">${escapeHtml(pv.title)}</div>
                  ${snippetHtml}
                  <div class="preview-card-url" title="${escapeHtml(cs.url)}">${escapeHtml(formatPreviewDisplayPath(cs.url))}</div>
                </div>
              </div>
            `;
            })
            .join("")}
        </div>
      </div>
    `
      : "";

  const proposalsHtml =
    proposals && proposals.length > 0
      ? `
      <div class="chat-section-block">
        ${proposals
          .map((p) => {
            const summaryPart = p.summary ? `, ${escapeHtml(p.summary.slice(0, 80))}` : "";
            const status = p.status ?? "pending";
            if (status === "accepted") {
              return `<div class="banner"><span>${escapeHtml(t("chat.stored_proposal", { type: p.type }))}<b>${escapeHtml(p.name)}</b>${summaryPart}</span><span class="badge">${escapeHtml(t("chat.accepted"))}</span></div>`;
            }
            if (status === "rejected") {
              return `<div class="banner"><span class="muted">${escapeHtml(t("chat.skipped_proposal", { type: p.type, name: p.name, summary: p.summary ? `, ${p.summary.slice(0, 80)}` : "" }))}</span><span class="badge soft">${escapeHtml(t("chat.rejected"))}</span></div>`;
            }
            return `
              <div class="card inset">
                <div class="card-h">
                  <span class="badge soft">${escapeHtml(t("chat.store_badge"))}</span>
                  <b>${escapeHtml(p.type)}: ${escapeHtml(p.name)}</b>
                  <span class="end">
                    <button type="button" class="btn btn--primary" data-accept-proposal="${escapeHtml(p.proposal_id)}" data-proposal-msg="${escapeHtml(msgId)}">${escapeHtml(t("brain.accept"))}</button>
                    <button type="button" class="btn" data-reject-proposal="${escapeHtml(p.proposal_id)}" data-proposal-msg="${escapeHtml(msgId)}">${escapeHtml(t("brain.reject"))}</button>
                  </span>
                </div>
                ${summaryPart ? `<div class="muted">${escapeHtml(p.summary)}</div>` : ""}
              </div>
            `;
          })
          .join("")}
      </div>
    `
      : "";

  const findingsHtml =
    allowPagePreviewCards && nonVideoFindings.length > 0
      ? `
      <div class="chat-section-block">
        <div class="label">${escapeHtml(t("chat.findings"))} <span class="ct">${nonVideoFindings.length}</span></div>
        <div class="findings">
          ${nonVideoFindings
            .map(
              (f) => `
            <div
              class="finding"
              data-open-tab-url="${escapeHtml(f.page_url || f.image_url)}"
              data-open-tab-title="${escapeHtml(f.title)}"
              title="${escapeHtml(f.title)}${f.price ? ` · ${escapeHtml(f.price)}` : ""}"
            >
              <img
                src="${escapeHtml(f.image_url)}"
                alt="${escapeHtml(f.title)}"
                loading="lazy"
                referrerpolicy="no-referrer"
              />
              <div>
                <div class="truncate">${escapeHtml(f.title)}</div>
                ${f.price ? `<div class="price">${escapeHtml(f.price)}</div>` : ""}
              </div>
            </div>
          `
            )
            .join("")}
        </div>
      </div>
    `
      : "";

  const emailCardsHtml = renderChatMailResultHtml(
    msgId,
    emailCards,
    sourceIds,
    resultShape
  );
  const newsStoriesHtml = renderChatNewsStoriesSectionHtml(msgId, resultShape);
  const inlineComposeHtml =
    emailDraft && !isErrorMsg
      ? (() => {
          const liveDraft = (state.inlineChatDrafts[msgId] ??= {
            ...emailDraft,
          });
          return `
            <div class="chat-section-block">
              <div class="card inset chat-inline-compose">
                ${renderComposeEditorHtml(liveDraft, `chat-${msgId}`, {
                  mode: "inline",
                  title: t("mail.compose_heading"),
                })}
              </div>
            </div>
          `;
        })()
      : "";

  const citedBrainItems =
    role === "assistant" && !isErrorMsg && brainSources && brainSources.length > 0
      ? brainSources.filter(
          (bs) =>
            content.includes(`[${bs.cite_label}]`) ||
            (sourceIds.length === 0 && bs.b_index === 1)
        )
      : [];
  const brainCitationsListHtml =
    citedBrainItems.length > 0
      ? `
      <div class="msg-cite-row">
        <span>${escapeHtml(t("chat.brain_memory"))}</span>
        ${citedBrainItems
          .map(
            (bs) => `
          <button
            type="button"
            class="cite"
            data-brain-cite="${escapeHtml(bs.cite_label)}"
            data-brain-slug="${escapeHtml(bs.slug)}"
            title="${escapeHtml(t("chat.open_brain_card", { name: bs.name }))}"
          >${escapeHtml(bs.cite_label)} · ${escapeHtml(bs.name)}</button>
        `
          )
          .join("")}
      </div>
    `
      : "";

  const isMultiStepTurn =
    role === "assistant" &&
    !isErrorMsg &&
    msgId !== "mail-triage-overview" &&
    (sourceIds.length >= 2 || (emailCards && emailCards.length > 0) || Boolean(answerMeta));
  const savedEvalId = state.savedEvalByMsgId[msgId] ?? "";
  const saveEvalBtnHtml =
    role === "assistant" && msgId !== "mail-triage-overview"
      ? savedEvalId
        ? `<span class="badge soft" title="${escapeHtml(t("chat.saved_eval_title", { id: savedEvalId }))}">${escapeHtml(t("chat.saved_eval"))}</span>`
        : `<button type="button" class="btn btn--ghost btn--s" data-save-failure-eval="${escapeHtml(msgId)}" title="${escapeHtml(t("chat.save_failure_eval_title"))}">${escapeHtml(t("chat.save_failure_eval"))}</button>`
      : "";

  const answerAuditHtml = renderAnswerMetaSectionHtml(msgId, answerMeta);

  if (isErrorMsg) {
    return `
      <div class="msg-bot msg-error">
        <div class="msg-meta">
          <span>${escapeHtml(t("chat.assistant"))}</span>
          ${modelLabel ? `<span>· ${modelLabel}</span>` : ""}
          ${saveEvalBtnHtml ? `<span class="msg-meta-acts">${saveEvalBtnHtml}</span>` : ""}
        </div>
        <div class="banner danger">
          <span>${formattedBody}</span>
        </div>
        ${retryButtonHtml}
      </div>
    `;
  }

  const hideSummaryEmptyText =
    resultShape?.kind === "mail_summary" &&
    (resultShape.empty_reason === "no_actionable_mail" ||
      ((resultShape.topics?.length ?? 0) === 0 &&
        (resultShape.messages?.length ?? 0) === 0));

  const msgsList = state.activeDetail?.messages ?? [];
  const curIdx = msgsList.findIndex((m) => m.id === msgId);
  let regenPrompt = "";
  if (curIdx > 0) {
    for (let i = curIdx - 1; i >= 0; i--) {
      if (msgsList[i].role === "user" && msgsList[i].content.trim()) {
        regenPrompt = msgsList[i].content;
        break;
      }
    }
  }
  if (!regenPrompt) regenPrompt = lastPromptHere;

  const searchedWithLabel =
    role === "assistant" && searchBackends && searchBackends.length > 0
      ? t("chat.searched_with", {
          backends: Array.from(new Set(searchBackends.slice(0, 4).map(formatSearchBackendLabel))).join(", "),
        })
      : "";
  const metaParts = [
    escapeHtml(modelLabel || t("chat.assistant")),
    srcCountLabel ? escapeHtml(srcCountLabel) : "",
    citeStatsLabel ? escapeHtml(citeStatsLabel) : "",
    searchedWithLabel ? `<span data-search-backends="${escapeHtml(searchBackends?.join(",") ?? "")}">${escapeHtml(searchedWithLabel)}</span>` : "",
  ].filter(Boolean);

  const moreOpen = state.openMsgMoreId === msgId;
  const moreSkillBtn = isMultiStepTurn
    ? `<button class="menu-item" role="menuitem" type="button" data-save-msg-skill="${escapeHtml(msgId)}" title="${escapeHtml(t("chat.save_as_skill_title"))}">${escapeHtml(t("chat.save_as_skill"))}</button>`
    : "";
  const moreEvalBtn =
    role === "assistant" && msgId !== "mail-triage-overview"
      ? savedEvalId
        ? `<div class="menu-item" role="menuitem" aria-disabled="true" title="${escapeHtml(t("chat.saved_eval_title", { id: savedEvalId }))}">${escapeHtml(t("chat.saved_eval"))}<span class="meta">${escapeHtml(savedEvalId)}</span></div>`
        : `<button class="menu-item" role="menuitem" type="button" data-save-failure-eval="${escapeHtml(msgId)}" title="${escapeHtml(t("chat.save_failure_eval_title"))}">${escapeHtml(t("chat.save_failure_test"))}</button>`
      : "";
  const moreWatchBtn =
    role === "assistant" &&
    !isErrorMsg &&
    !isSettingsConv &&
    originNow !== "news_perspectives" &&
    msgId !== "mail-triage-overview"
      ? `<button class="menu-item" role="menuitem" type="button" data-watch-msg="${escapeHtml(msgId)}" title="${escapeHtml(t("chat.watch_title"))}">${escapeHtml(t("chat.watch_topic"))}</button>`
      : "";
  const moreSaveNoteBtn =
    role === "assistant" && !isErrorMsg && msgId !== "mail-triage-overview"
      ? `<button class="menu-item" role="menuitem" type="button" data-save-msg-note="${escapeHtml(msgId)}" title="${escapeHtml(t("chat.save_to_note_title"))}">${escapeHtml(t("chat.save_to_note"))}</button>`
      : "";
  const topMoreItems = [moreSaveNoteBtn, moreSkillBtn, moreEvalBtn].filter(Boolean).join("");
  const hasMoreMenu = Boolean(topMoreItems || moreWatchBtn);

  const v2ActionsBarHtml =
    role === "assistant" && msgId !== "mail-triage-overview"
      ? `
        <div class="msg-actions">
          <button class="act" type="button" data-copy-msg="${escapeHtml(msgId)}">${escapeHtml(t("common.copy"))}</button>
          ${regenPrompt ? `<button class="act" type="button" data-retry-prompt="${escapeHtml(regenPrompt)}" data-msg-id="${escapeHtml(msgId)}">${escapeHtml(t("chat.regenerate"))}</button>` : ""}
          ${
            hasMoreMenu
              ? `<div class="more-wrap">
                  <button class="act act-icon" type="button" data-toggle-msg-more="${escapeHtml(msgId)}" aria-haspopup="menu" aria-expanded="${moreOpen ? "true" : "false"}" aria-label="${escapeHtml(t("common.more_actions"))}" title="${escapeHtml(t("common.more_actions"))}">${icon("more", "ico-sm")}</button>
                  <div class="menu glass${moreOpen ?" is-open" : ""}" role="menu" data-msg-more-menu="${escapeHtml(msgId)}">
                    ${topMoreItems}
                    ${topMoreItems && moreWatchBtn ? `<div class="menu-sep"></div>` : ""}
                    ${moreWatchBtn}
                  </div>
                </div>`
              : ""
          }
        </div>
      `
      : "";

  const privKindLabelMap: Record<string, string> = {
    mail: t("chat.priv_src_mail"),
    brain: t("chat.priv_src_brain"),
    notes: t("chat.priv_src_notes"),
    drive: t("chat.priv_src_drive"),
    credential: t("chat.priv_src_credential"),
    profile: t("chat.priv_src_profile"),
  };
  const nonProfileKinds = (cloudDisclosure?.source_kinds ?? []).filter((k) => k !== "profile");
  const hasInterestSummary = Boolean(
    cloudDisclosure?.interest_disclosure ||
      (cloudDisclosure?.source_kinds ?? []).includes("profile")
  );
  const cloudDisclosureText = cloudDisclosure?.host
    ? nonProfileKinds.length > 0
      ? `${t("chat.cloud_private_disclosure", {
          host: cloudDisclosure.host,
          sources: nonProfileKinds.map((k) => privKindLabelMap[k] ?? k).join(", "),
        })}${hasInterestSummary ? ` (${t("chat.cloud_interest_disclosure")})` : ""}`
      : hasInterestSummary
        ? `${t("chat.cloud_interest_host", { host: cloudDisclosure.host })} (${t("chat.cloud_interest_disclosure")})`
        : t("chat.cloud_private_disclosure", {
            host: cloudDisclosure.host,
            sources: t("chat.priv_src_mail"),
          })
    : "";
  const cloudDisclosureHtml =
    role === "assistant" && !isErrorMsg && cloudDisclosureText
      ? `<div class="cloud-disclosure-chip"><span class="badge soft">${escapeHtml(cloudDisclosureText)}</span></div>`
      : "";

  const searchRewritesHtml =
    role === "assistant" && !isErrorMsg && searchRewrites && searchRewrites.length > 0 && regenPrompt
      ? `<div class="routing-suggestion-row">${searchRewrites
          .slice(0, 2)
          .map(
            (rw) =>
              `<span class="badge soft">${escapeHtml(rw.chip_text)}</span>` +
              `<button type="button" class="routing-suggestion-chip" data-rerun-no-pers-prompt="${escapeHtml(regenPrompt)}" data-msg-id="${escapeHtml(msgId)}">${escapeHtml(t("chat.rerun_without_personalization"))}</button>`
          )
          .join("")}</div>`
      : "";

  const routingSuggestHtml =
    role === "assistant" &&
    !isErrorMsg &&
    !isSettingsConv &&
    regenPrompt &&
    routingSuggestions &&
    routingSuggestions.length > 0
      ? `<div class="routing-suggestion-row">${routingSuggestions
          .slice(0, 2)
          .map((sug) => {
            const label =
              sug.kind === "enable_web"
                ? t("chat.suggest_enable_web")
                : sug.kind === "enable_mail"
                  ? t("chat.suggest_enable_mail")
                  : sug.scope === "cloud"
                    ? t("chat.suggest_switch_cloud", { model: sug.model || "" })
                    : t("chat.suggest_switch_model", { model: sug.model || "" });
            return `<button type="button" class="routing-suggestion-chip" data-routing-suggest-kind="${escapeHtml(sug.kind)}" data-routing-suggest-model="${escapeHtml(sug.model || "")}" data-routing-suggest-prompt="${escapeHtml(regenPrompt)}" data-msg-id="${escapeHtml(msgId)}">${escapeHtml(label)}</button>`;
          })
          .join("")}</div>`
      : "";

  return `
    <div class="msg msg-bot asst" data-msg-id="${escapeHtml(msgId)}" data-more-open="${moreOpen ? "true" : "false"}">
      <div class="asst-head">
        <span class="mark" aria-hidden="true"></span>
        <span class="meta">${metaParts.join(" · ")}</span>
        ${v2ActionsBarHtml}
      </div>
      <div class="asst-body">
        ${cloudDisclosureHtml}
        ${searchRewritesHtml}
        ${formattedBody.trim() && !hideSummaryEmptyText ? `<div class="msg-text${answerBlocksOn ? "" : " is-raw"}">${formattedBody}</div>` : ""}
        ${routingSuggestHtml}
        ${answerAuditHtml}
        ${readFooterHtml}
        ${brainCitationsListHtml}
        ${embeddedVideosHtml}
        ${emailCardsHtml}
        ${newsStoriesHtml}
        ${inlineComposeHtml}
        ${renderSettingsUiCardsHtml(msgId, uiCards)}
        ${renderChatArtifactsHtml(msgId, chatArtifacts)}
        ${findingsHtml}
        ${pagePreviewCardsHtml}
        ${proposalsHtml}
      </div>
    </div>
  `;
}

function renderAnswerMetaSectionHtml(
  msgId: string,
  meta?: AnswerMeta
): string {
  if (!meta) return "";
  const conf10 = meta.confidence10 ?? 0;
  const pct = Math.max(0, Math.min(100, Math.round(conf10 * 10)));
  const isLowBand =
    meta.band === "low" || meta.band === "sceptical" || (meta.conflicts?.length ?? 0) > 0;
  const rolesLine = meta.models_used
    ? t("chat.meta_roles", {
        planner: meta.models_used.planner,
        reader: meta.models_used.reader,
        analyzer: meta.models_used.analyzer,
      })
    : "";

  const divHtml = meta.divergence
    ? `<div class="banner warn">${escapeHtml(
        t("chat.meta_divergence", {
          value: String(meta.divergence.system_value ?? "n/a"),
          conf: meta.divergence.system_confidence.toFixed(1),
          band: meta.divergence.system_band,
        })
      )}</div>`
    : "";

  const defaultOpenExplain =
    meta.band === "low" || meta.band === "sceptical" || (meta.conflicts?.length ?? 0) > 0;
  const explainOpen = state.expandedExplainMessages[msgId] ?? defaultOpenExplain;
  const inDepthOpen = Boolean(state.expandedInDepthMessages[msgId]);

  const explainBodyHtml = explainOpen
    ? `
      <div class="card inset">
        <div class="muted">${escapeHtml(t("chat.meta_steps", { steps: meta.steps.join(" -> ") }))}</div>
        ${
          meta.items && meta.items.length > 0
            ? `<div class="table-wrap"><table class="table"><thead><tr><th class="num">${escapeHtml(t("chat.col_delta"))}</th><th>${escapeHtml(t("chat.col_reason"))}</th></tr></thead><tbody>${meta.items
                .map(
                  ([lbl, val]) =>
                    `<tr><td class="num">${val >= 0 ? `+${val.toFixed(1)}` : val.toFixed(1)}</td><td>${escapeHtml(lbl)}</td></tr>`
                )
                .join("")}</tbody></table></div>`
            : ""
        }
        ${
          meta.sources && meta.sources.length > 0
            ? `<div class="table-wrap"><table class="table"><thead><tr><th>${escapeHtml(t("chat.col_role"))}</th><th>${escapeHtml(t("brain.col_domain"))}</th><th>${escapeHtml(t("chat.col_family"))}</th><th class="num">${escapeHtml(t("chat.col_sys"))}</th><th class="num">${escapeHtml(t("chat.col_you"))}</th><th class="num">${escapeHtml(t("chat.col_eff"))}</th><th>${escapeHtml(t("news.col_category"))}</th><th>${escapeHtml(t("chat.col_trust"))}</th></tr></thead><tbody>${meta.sources
                .map((s) => {
                  const st = s.trust;
                  const youStr = st.personal !== null && st.personal !== undefined ? st.personal.toFixed(1) : "-";
                  const confFlag = st.conflict ? ` <span class="badge soft">${escapeHtml(t("news.conflict_badge"))}</span>` : "";
                  return `<tr><td>${escapeHtml(s.role)}</td><td><button type="button" class="btn btn--ghost btn--s" data-open-tab-url="${escapeHtml(s.url)}" data-open-tab-title="${escapeHtml(s.title)}">${escapeHtml(s.domain)}</button>${confFlag}</td><td>${escapeHtml(st.family)}</td><td class="num">${st.system.toFixed(0)}</td><td class="num">${escapeHtml(youStr)}</td><td class="num"><b>${st.effective.toFixed(1)}</b></td><td>${escapeHtml(st.category)}</td><td><button type="button" class="btn btn--ghost btn--s" data-news-trust-msg="${escapeHtml(msgId)}" data-news-trust-dom="${escapeHtml(s.domain)}" data-news-trust-delta="2">+</button> <button type="button" class="btn btn--ghost btn--s" data-news-trust-msg="${escapeHtml(msgId)}" data-news-trust-dom="${escapeHtml(s.domain)}" data-news-trust-delta="-2">-</button></td></tr>`;
                })
                .join("")}</tbody></table></div>`
            : ""
        }
      </div>
    `
    : "";

  const inDepthBodyHtml =
    inDepthOpen && meta.passages && meta.passages.length > 0
      ? `
      <div class="card inset">
        ${meta.passages
          .map(
            (p) => `
          <div class="source-row">
            <div class="source-row-top">
              <b class="t">${escapeHtml(p.domain)}</b>
              <button type="button" class="btn btn--ghost btn--s" data-open-tab-url="${escapeHtml(p.url)}" data-open-tab-title="${escapeHtml(p.title || p.domain)}">${escapeHtml(t("mail.open_tab"))}</button>
            </div>
            <div class="muted">${escapeHtml(p.text)}</div>
          </div>`
          )
          .join("")}
      </div>
    `
      : "";

  return `
    <div class="chat-audit">
      <div class="chat-audit-row">
        <span class="conf ${isLowBand ?"low" : ""}" style="--c:${pct}%"><i></i>${conf10.toFixed(1)}/10 · ${escapeHtml(meta.band_label)}</span>
        ${rolesLine ? `<span>${escapeHtml(rolesLine)}</span>` : ""}
      </div>
      ${divHtml}
      ${meta.privacy_disclosure ? `<div class="muted">${escapeHtml(meta.privacy_disclosure)}</div>` : ""}
      <div class="chat-audit-row">
        <button type="button" class="btn btn--ghost btn--s" data-toggle-explain-msg="${escapeHtml(msgId)}">${escapeHtml(explainOpen ? t("chat.hide_how") : t("chat.show_how"))}</button>
        ${
          meta.passages && meta.passages.length > 0
            ? `<button type="button" class="btn btn--ghost btn--s" data-toggle-indepth-msg="${escapeHtml(msgId)}">${escapeHtml(inDepthOpen ? tCount("chat.hide_in_depth", meta.passages.length) : tCount("chat.show_in_depth", meta.passages.length))}</button>`
            : ""
        }
      </div>
      ${explainBodyHtml}
      ${inDepthBodyHtml}
    </div>
  `;
}

function collectChatEmailAccordionItems(
  rawCards: ChatEmailCard[] | EmailAccordionItem[] | undefined,
  sourceIds: string[]
): EmailAccordionItem[] {
  const items: EmailAccordionItem[] = [...(rawCards ?? [])];
  const seenIds = new Set(items.map((c) => c.message_id).filter(Boolean));

  for (const sid of sourceIds) {
    if (!sid.startsWith("mail:")) continue;
    const mid = sid.slice(5).trim();
    if (!mid || seenIds.has(mid)) continue;
    const cached = state.mailMessageDetails[mid];
    const mObj = (cached?.message ?? cached) as Record<string, unknown> | undefined;
    if (mObj && (mObj.id || mObj.subject)) {
      seenIds.add(mid);
      const parts = (mObj.parts ?? {}) as Record<string, string>;
      items.push({
        message_id: mid,
        source_id: sid,
        thread_id: String(mObj.thread_id ?? ""),
        account_id: String(mObj.account_id ?? ""),
        subject: String(mObj.subject ?? t("brain.no_subject")),
        from_name: String(mObj.from_name ?? ""),
        from_addr: String(mObj.from_addr ?? ""),
        date: Number(mObj.date ?? 0),
        label: String(mObj.label ?? "email"),
        snippet: String(mObj.snippet ?? ""),
        body_text: String(parts.new || mObj.body_text || ""),
        quoted_text: String(parts.quote || ""),
        has_html: Boolean(mObj.has_html),
        allow_remote_images: Boolean(mObj.allow_remote_images),
        attachments: (mObj.attachments as ChatEmailCard["attachments"]) ?? [],
      });
    }
  }
  return items;
}

/** Renders a compact collapsible Referenced emails section collapsed by default so answers remain visible. */
function renderReferencedEmailsSectionHtml(
  msgId: string,
  items: EmailAccordionItem[]
): string {
  if (items.length === 0) return "";
  const isOpen = Boolean(state.expandedRefEmailLists[msgId]);
  const accordionHtml = isOpen
    ? renderEmailAccordionHtml(items, {
        initiallyExpanded: 0,
        namespace: msgId,
        includeOpenTabBtn: true,
        openTabLabel: t("mail.open_in_mail"),
        showMoreButton: false,
      })
    : "";
  return renderDisclosureHtml({
    open: isOpen,
    title: t("chat.referenced_emails"),
    count: items.length,
    triggerAttrs: `data-toggle-ref-emails="${escapeHtml(msgId)}"`,
    bodyHtml: accordionHtml,
    extraClass: "chat-section-block chat-ref-emails",
  });
}

function renderChatMailResultHtml(
  msgId: string,
  emailCards: ChatEmailCard[] | undefined,
  sourceIds: string[],
  resultShape?: ChatResultShape
): string {
  if (resultShape?.kind === "mail_messages") {
    const days = Math.max(1, Number(resultShape.window_days || 7));
    if (resultShape.no_match) {
      return `
        <div class="chat-section-block">
          <div class="mail-empty">${escapeHtml(tCount("mail.no_matching_emails_days", days, { days }))}</div>
        </div>
      `;
    }
    const items = collectChatEmailAccordionItems(
      resultShape.items?.length ? resultShape.items : emailCards,
      sourceIds
    );
    if (items.length === 0) {
      return `
        <div class="chat-section-block">
          <div class="mail-empty">${escapeHtml(tCount("mail.no_matching_emails_days", days, { days }))}</div>
        </div>
      `;
    }
    return renderReferencedEmailsSectionHtml(msgId, items);
  }

  if (resultShape?.kind === "mail_summary") {
    const days = Math.max(
      1,
      Number(resultShape.window_days ?? resultShape.window?.days ?? 7)
    );
    const dateRange =
      resultShape.date_range ?? resultShape.window?.label ?? "";
    const summaryMsgs = collectChatEmailAccordionItems(
      resultShape.messages?.length ? resultShape.messages : emailCards,
      []
    );
    const msgById = new Map(summaryMsgs.map((m) => [m.message_id, m]));
    const topics = resultShape.topics ?? [];
    const hiddenPromos = resultShape.hidden_promotions ?? [];
    const counts = resultShape.counts;
    const candCount =
      counts?.candidates ?? counts?.candidate_count ?? summaryMsgs.length;
    const hiddenCount =
      hiddenPromos.length ||
      counts?.hidden_promotions ||
      counts?.hidden_promotions_count ||
      0;
    const whyThese = String(resultShape.why_these || "").trim();
    const showHidden = Boolean(state.expandedSummaryHiddenPromos[msgId]);
    const showWhy = Boolean(state.expandedSummaryWhy[msgId]);

    const headHtml = `
      <div class="mail-sum-head">
        <div class="mail-sum-head-meta">
          <b>${escapeHtml(tCount("mail.sum_header_counts", candCount))}</b>
          ${dateRange ? `<span>· ${escapeHtml(dateRange)}</span>` : ""}
          ${hiddenCount > 0 ? `<span>· ${escapeHtml(tCount("mail.sum_promos_hidden", hiddenCount))}</span>` : ""}
        </div>
        <div class="mail-sum-head-acts">
          ${
            hiddenPromos.length > 0
              ? `<button type="button" class="btn btn--ghost btn--s" data-mail-sum-toggle-hidden="${escapeHtml(msgId)}" aria-expanded="${showHidden ? "true" : "false"}">${escapeHtml(showHidden ? t("mail.sum_hide_hidden") : t("mail.sum_show_hidden"))}</button>`
              : ""
          }
          ${
            whyThese
              ? `<button type="button" class="btn btn--ghost btn--s" data-mail-sum-toggle-why="${escapeHtml(msgId)}" aria-expanded="${showWhy ? "true" : "false"}">${escapeHtml(t("mail.sum_why_these"))}</button>`
              : ""
          }
        </div>
      </div>
    `;

    const hiddenListHtml =
      showHidden && hiddenPromos.length > 0
        ? `
      <div class="mail-sum-hidden-list">
        ${hiddenPromos
          .map((hp) => {
            const who = hp.sender || hp.from_name || hp.from_addr || "";
            const rLabel =
              hp.reason === "bulk_sender" || hp.reason === "bulk"
                ? t("mail.sum_promo_reason_bulk")
                : t("mail.sum_promo_reason_label");
            return `
              <div class="mail-sum-hidden-row">
                <span class="mail-sum-hidden-subj" title="${escapeHtml(hp.subject)}">${escapeHtml(hp.subject)}</span>
                <span class="mail-sum-hidden-sender">${escapeHtml(who)}${rLabel ? ` · ${escapeHtml(rLabel)}` : ""}</span>
              </div>
            `;
          })
          .join("")}
      </div>
    `
        : "";

    const isEmptySummary =
      resultShape.empty_reason === "no_actionable_mail" ||
      (topics.length === 0 && summaryMsgs.length === 0);

    if (isEmptySummary) {
      return `
        <div class="chat-section-block mail-sum-card">
          ${headHtml}
          ${hiddenListHtml}
          <div class="mail-empty">
            ${escapeHtml(tCount("mail.sum_empty_days", days, { days }))}${
              hiddenCount > 0
                ? ` (${escapeHtml(tCount("mail.sum_promos_hidden", hiddenCount))})`
                : ""
            }
          </div>
          ${showWhy && whyThese ? `<div class="banner">${escapeHtml(whyThese)}</div>` : ""}
        </div>
      `;
    }

    const topicsHtml =
      topics.length > 0
        ? `
      <div class="label">${escapeHtml(t("mail.sum_topics_heading"))} <span class="ct">${topics.length}</span></div>
      <div class="mail-sum-topics">
        ${topics
          .map((tp) => {
            const sentText = (tp.sentences ?? [])
              .map((s) => s.text)
              .filter(Boolean)
              .join(" ");
            const uniqMids = Array.from(new Set(tp.message_ids ?? [])).filter(
              (mid) => Boolean(mid)
            );
            const seenSenders = new Set<string>();
            const chipsHtml = uniqMids
              .map((mid) => {
                const m = msgById.get(mid);
                const senderLabel =
                  m?.from_name || m?.from_addr || mid;
                const senderKey = senderLabel.trim().toLowerCase();
                if (seenSenders.has(senderKey)) return "";
                seenSenders.add(senderKey);
                return `<button type="button" class="chip mail-sum-chip" data-mail-focus-msg="${escapeHtml(msgId)}" data-mail-focus-mid="${escapeHtml(mid)}">${escapeHtml(t("mail.sum_from_chip", { sender: senderLabel }))}</button>`;
              })
              .filter(Boolean)
              .join("");
            return `
              <div class="mail-sum-topic">
                <div class="mail-sum-topic-h">
                  <h4 class="mail-sum-topic-title">${escapeHtml(tp.title)}</h4>
                  <span class="badge soft">${escapeHtml(tp.cue)}</span>
                </div>
                <p class="mail-sum-topic-body">${escapeHtml(sentText)}</p>
                ${chipsHtml ? `<div class="mail-sum-chips">${chipsHtml}</div>` : ""}
              </div>
            `;
          })
          .join("")}
      </div>
    `
        : "";

    const emailsHtml =
      summaryMsgs.length > 0
        ? `
      <div class="label">${escapeHtml(t("mail.sum_emails_heading"))} <span class="ct">${summaryMsgs.length}</span></div>
      ${renderEmailAccordionHtml(summaryMsgs, {
        initiallyExpanded: 0,
        namespace: msgId,
        includeOpenTabBtn: true,
        openTabLabel: t("mail.open_in_mail"),
        showMoreButton: false,
      })}
    `
        : "";

    const footerHtml = `
      <div class="mail-sum-footer">
        <span>${escapeHtml(
          tCount("mail.sum_footer", summaryMsgs.length, {
            count: summaryMsgs.length,
            days,
          })
        )}</span>
        ${
          whyThese
            ? `<button type="button" class="btn btn--ghost btn--s" data-mail-sum-toggle-why="${escapeHtml(msgId)}" aria-expanded="${showWhy ? "true" : "false"}">${escapeHtml(t("mail.sum_why_these"))}</button>`
            : ""
        }
      </div>
      ${showWhy && whyThese ? `<div class="banner">${escapeHtml(whyThese)}</div>` : ""}
    `;

    const isCardsOpen = Boolean(msgId && state.expandedMailSummaryCards[msgId]);
    const cardsCount = summaryMsgs.length || topics.length;
    const cardBodyHtml = isCardsOpen
      ? `
      <div class="mail-sum-card">
        ${headHtml}
        ${hiddenListHtml}
        ${topicsHtml}
        ${emailsHtml}
        ${footerHtml}
      </div>
    `
      : "";

    return renderDisclosureHtml({
      open: isCardsOpen,
      title: t("mail.sum_cards_label"),
      count: cardsCount,
      triggerAttrs: `data-toggle-mail-summary="${escapeHtml(msgId)}"`,
      bodyHtml: cardBodyHtml,
      extraClass: "chat-section-block chat-mail-summary",
    });
  }

  if (msgId === "mail-triage-overview") return "";
  const cards = collectChatEmailAccordionItems(emailCards, sourceIds);
  return renderReferencedEmailsSectionHtml(msgId, cards);
}

export function renderTaskCardBlock(task: AgentTaskCard): string {
  const isBusy = Boolean(state.pendingTaskIds[task.id]);
  const isRunning =
    task.status === "running" || task.status === "waiting_confirm";
  const stopBtnHtml = isRunning
    ? `<button type="button" class="btn" data-task-stop="${escapeHtml(task.id)}" data-stop-token="${escapeHtml(task.stop_token)}" ${isBusy ? "disabled" : ""}>${escapeHtml(t("chat.stop"))}</button>`
    : "";

  const stepsHtml = (task.steps ?? [])
    .map((step) => {
      if (step.kind === "send_gate") {
        const summary = step.action_summary || step.text;
        const ap = (step.action_payload ?? {}) as Record<string, unknown>;
        const apUrl = typeof ap.url === "string" && ap.url.startsWith("http") ? ap.url : "";
        const apMid = typeof ap.message_id === "string" ? ap.message_id : "";
        const apSubj = typeof ap.subject === "string" ? ap.subject : t("common.mail");
        const isMailtoUnsub =
          ap.action_type === "mail_unsubscribe" &&
          ap.preferred_method === "mailto" &&
          typeof ap.mailto_to === "string" &&
          ap.mailto_to.length > 0;
        const mailtoPreviewHtml = isMailtoUnsub
          ? `<div class="draft-msg-preview">
               ${ap.mailto_from ? `<div><strong>${escapeHtml(t("chat.unsub_msg_from"))}</strong> ${escapeHtml(String(ap.mailto_from))}</div>` : ""}
               <div><strong>${escapeHtml(t("chat.unsub_msg_to"))}</strong> ${escapeHtml(String(ap.mailto_to))}</div>
               <div><strong>${escapeHtml(t("chat.unsub_msg_subject"))}</strong> ${escapeHtml(String(ap.mailto_subject || "unsubscribe"))}</div>
               <div><strong>${escapeHtml(t("chat.unsub_msg_body"))}</strong> ${escapeHtml(String(ap.mailto_body || "unsubscribe"))}</div>
             </div>`
          : "";
        if (step.status === "waiting_confirm") {
          return `
            <div class="draft">
              <div class="gate">${escapeHtml(t("chat.send_gate_req"))}</div>
              <div>${escapeHtml(summary)}</div>
              ${mailtoPreviewHtml}
              <div class="acts">
                <button
                  type="button"
                  class="btn btn--primary"
                  data-task-confirm="${escapeHtml(task.id)}"
                  data-step-id="${escapeHtml(step.id)}"
                  data-confirm-token="${escapeHtml(step.confirm_token ?? "")}"
                  ${isBusy ? "disabled" : ""}
                >${escapeHtml(t("common.confirm"))}</button>
                ${
                  apUrl
                    ? `<button type="button" class="btn" data-open-tab-url="${escapeHtml(apUrl)}" data-open-tab-title="${escapeHtml(String(ap.label || ap.element_label || t("chat.open_url_fallback")))}">${escapeHtml(t("chat.open_link"))}</button>`
                    : ""
                }
                ${
                  apMid
                    ? `<button type="button" class="btn btn--ghost btn--s" data-chat-open-email-tab="${escapeHtml(apMid)}" data-email-subj="${escapeHtml(apSubj)}">${escapeHtml(t("chat.open_email"))}</button>`
                    : ""
                }
                <button
                  type="button"
                  class="btn"
                  data-task-cancel="${escapeHtml(task.id)}"
                  data-step-id="${escapeHtml(step.id)}"
                  ${isBusy ? "disabled" : ""}
                >${escapeHtml(t("common.cancel"))}</button>
              </div>
            </div>
          `;
        }
        return `<div class="stream-step">${escapeHtml(t("chat.send_gate_status", { status: step.status, summary }))}</div>`;
      }
      const prefix = step.status === "running" ? t("chat.step_now") : t("chat.step_done");
      return `<div class="stream-step">${escapeHtml(prefix)} · ${escapeHtml(step.text)}</div>`;
    })
    .join("");

  const activeSourceIds = (state.activeDetail?.sources ?? []).map((s) => s.id);
  const resultBodyHtml = task.result_md
    ? formatCitationsInText(task.result_md, activeSourceIds)
    : "";
  const resultHtml = task.result_md
    ? `<div class="msg-text${isChatAnswerBlocksEnabled() ? "" : " is-raw"}">${isChatAnswerBlocksEnabled() ? renderAnswerBlocks(resultBodyHtml) : resultBodyHtml}</div>`
    : "";

  const unsubStep = (task.steps ?? []).find(
    (s) =>
      s.kind === "send_gate" &&
      (s.action_payload as Record<string, unknown> | undefined)?.action_type === "mail_unsubscribe" &&
      typeof (s.action_payload as Record<string, unknown> | undefined)?.sender === "string"
  );
  const completedSenderEmail =
    task.status === "completed" && unsubStep
      ? String((unsubStep.action_payload as Record<string, unknown>).sender ?? "")
      : "";
  const archiveFollowupHtml = completedSenderEmail
    ? `<button type="button" class="btn" data-task-archive-sender="${escapeHtml(task.id)}" data-archive-sender-email="${escapeHtml(completedSenderEmail)}" ${isBusy ? "disabled" : ""}>${escapeHtml(t("chat.archive_from_sender", { sender: completedSenderEmail }))}</button>`
    : "";
  const saveTaskSkillBtnHtml =
    task.status === "completed"
      ? `<button type="button" class="btn" data-save-task-skill="${escapeHtml(task.id)}">${escapeHtml(t("chat.save_as_skill"))}</button>`
      : "";
  const taskFooterActsHtml =
    archiveFollowupHtml || saveTaskSkillBtnHtml
      ? `<div class="acts mt-2">${archiveFollowupHtml}${saveTaskSkillBtnHtml}</div>`
      : "";

  const taskStatusCls =
    task.status === "completed"
      ? "badge good"
      : task.status === "stopped" || task.status === "cancelled"
        ? "badge warn"
        : "badge soft";
  const liveDot = task.status === "running" ? `<i class="dot live"></i> ` : "";

  return `
    <div class="card" data-task-card="${escapeHtml(task.id)}">
      <div class="card-h">
        <b>${escapeHtml(t("chat.task_header", { agent: task.agent }))}</b>
        <span class="${taskStatusCls}">${liveDot}${escapeHtml(task.status)}</span>
        <span class="end muted truncate">${escapeHtml(task.goal)}</span>
        ${stopBtnHtml}
      </div>
      <div class="stream">${stepsHtml}</div>
      ${resultHtml}
      ${taskFooterActsHtml}
    </div>
  `;
}

function renderMarkdownTablesInHtml(escapedWithCites: string): string {
  const lines = escapedWithCites.split("\n");
  const out: string[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i].trim();
    const nextLine = (lines[i + 1] ?? "").trim();
    if (
      line.startsWith("|") &&
      line.endsWith("|") &&
      nextLine.startsWith("|") &&
      nextLine.includes("---")
    ) {
      const parseRow = (r: string) =>
        r
          .slice(1, -1)
          .split("|")
          .map((c) => c.trim().replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>"));
      const headers = parseRow(line);
      i += 2;
      const bodyRows: string[][] = [];
      while (i < lines.length && lines[i].trim().startsWith("|") && lines[i].trim().endsWith("|")) {
        bodyRows.push(parseRow(lines[i].trim()));
        i += 1;
      }
      const thead = `<thead><tr>${headers.map((h) => `<th>${h}</th>`).join("")}</tr></thead>`;
      const tbody = `<tbody>${bodyRows
        .map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`)
        .join("")}</tbody>`;
      out.push(`<div class="table-wrap"><table class="table">${thead}${tbody}</table></div>`);
      continue;
    }
    out.push(lines[i]);
    i += 1;
  }
  return out.join("\n");
}

type EmailHeaderKey =
  | "from"
  | "to"
  | "cc"
  | "bcc"
  | "reply_to"
  | "date"
  | "subject"
  | "attachments";

interface ParsedEmailHeaderRow {
  key: EmailHeaderKey;
  valueHtml: string;
}

const EMAIL_HEADER_ORDER: readonly EmailHeaderKey[] = [
  "from",
  "to",
  "cc",
  "bcc",
  "reply_to",
  "date",
  "attachments",
];

function isEmailRuleFence(line: string): boolean {
  return /^\s*(?:---|[*]{3}|_{3})\s*$/.test(line);
}

function parseEmailHeaderLine(line: string): ParsedEmailHeaderRow | null {
  const trimmed = line.trim().replace(/^[-*•]\s+/, "");
  if (!trimmed || trimmed.startsWith("<div ") || trimmed.startsWith("<table")) return null;
  const m = trimmed.match(
    /^(?:<strong>\s*)?(From|To|Cc|Bcc|Reply-To|Date|Sent|Received|Subject|Attachments)(?:\s*:\s*<\/strong>|<\/strong>\s*:|\s*:)\s*(.+)$/i
  );
  if (!m) return null;
  const keyMap: Record<string, EmailHeaderKey> = {
    from: "from",
    to: "to",
    cc: "cc",
    bcc: "bcc",
    "reply-to": "reply_to",
    date: "date",
    sent: "date",
    received: "date",
    subject: "subject",
    attachments: "attachments",
  };
  const key = keyMap[m[1].toLowerCase()];
  if (!key) return null;
  let val = m[2].trim();
  const opens = (val.match(/<strong>/g) ?? []).length;
  const closes = (val.match(/<\/strong>/g) ?? []).length;
  if (closes > opens && val.endsWith("</strong>")) {
    val = val.slice(0, -"</strong>".length).trim();
  } else if (val.startsWith("<strong>") && val.endsWith("</strong>")) {
    const inner = val.slice("<strong>".length, -"</strong>".length);
    if (!inner.includes("<strong>") && !inner.includes("</strong>")) {
      val = inner.trim();
    }
  }
  if (!val) return null;
  return { key, valueHtml: val };
}

function getEmailHeaderLabel(key: EmailHeaderKey): string {
  switch (key) {
    case "from":
      return t("chat.email_hdr_from");
    case "to":
      return t("chat.email_hdr_to");
    case "cc":
      return t("chat.email_hdr_cc");
    case "bcc":
      return t("chat.email_hdr_bcc");
    case "reply_to":
      return t("chat.email_hdr_reply_to");
    case "date":
      return t("chat.email_hdr_date");
    case "subject":
      return t("chat.email_hdr_subject");
    case "attachments":
      return t("chat.email_hdr_attachments");
  }
}

function formatEmailHeaderValueHtml(key: EmailHeaderKey, valueHtml: string): string {
  if (key === "from" || key === "to" || key === "cc" || key === "bcc" || key === "reply_to") {
    return valueHtml.replace(
      /&lt;([^&<>\s]+@[^&<>\s]+)&gt;/g,
      '&lt;<span class="muted">$1</span>&gt;'
    );
  }
  return valueHtml;
}

function normalizeFlattenedEmailLines(textWithTokens: string): string {
  return textWithTokens
    .split("\n")
    .map((line) => {
      const hasCollapsedFromAndPeer =
        /(?:^|[\s:])(?:<strong>)?From(?::?<\/strong>|:)\s+\S.+?\s+(?:<strong>)?(?:Subject|To)(?::?<\/strong>|:)\s+/i.test(
          line
        );
      if (!hasCollapsedFromAndPeer) return line;
      let out = line.replace(
        /\s+(---|[*]{3})\s+(?=(?:<strong>)?From(?::?<\/strong>|:))/gi,
        "\n$1\n"
      );
      out = out.replace(/\s+(---|[*]{3})\s*$/g, "\n$1");
      out = out.replace(
        /\s+(?=(?:<strong>)?(?:From|To|Cc|Bcc|Reply-To|Date|Sent|Received|Subject|Attachments)(?::?<\/strong>|:)\s+\S)/gi,
        "\n"
      );
      out = out.replace(
        /\s+(?=<strong>(?:Key Points|Summary|Overview|Highlights|Details|Body|Message|Action Items|Next Steps|Timeline):?<\/strong>)/gi,
        "\n\n"
      );
      out = out.replace(/\s+-\s+(?=(?:<strong>|[^-\n:]{2,40}:|\uE000))/g, "\n- ");
      out = out.replace(/\s+(?=\d+[.)]\s+<strong>)/g, "\n");
      return out;
    })
    .join("\n");
}

function tryReadEmailHeaderBlock(
  lines: string[],
  startIdx: number
): { rows: ParsedEmailHeaderRow[]; hasOpeningFence: boolean; nextIdx: number } | null {
  let idx = startIdx;
  let hasOpeningFence = false;
  if (isEmailRuleFence(lines[idx] ?? "")) {
    hasOpeningFence = true;
    idx += 1;
    while (idx < lines.length && lines[idx].trim() === "") idx += 1;
  }
  const rows: ParsedEmailHeaderRow[] = [];
  const seenKeys = new Set<EmailHeaderKey>();
  let cur = idx;
  while (cur < lines.length) {
    const trimmed = lines[cur].trim();
    if (!trimmed) {
      let probe = cur + 1;
      while (probe < lines.length && lines[probe].trim() === "") probe += 1;
      const peek = probe < lines.length ? parseEmailHeaderLine(lines[probe]) : null;
      if (peek && rows.length > 0 && !(peek.key === "from" || peek.key === "subject" ? seenKeys.has(peek.key) : false)) {
        cur = probe;
        continue;
      }
      break;
    }
    const parsed = parseEmailHeaderLine(trimmed);
    if (!parsed) break;
    if ((parsed.key === "from" || parsed.key === "subject") && seenKeys.has(parsed.key)) {
      break;
    }
    rows.push(parsed);
    seenKeys.add(parsed.key);
    cur += 1;
  }
  if (
    rows.length < 2 ||
    seenKeys.size < 2 ||
    !(seenKeys.has("subject") || seenKeys.has("from") || seenKeys.has("to"))
  ) {
    return null;
  }
  return { rows, hasOpeningFence, nextIdx: cur };
}

function renderEmailBodyLinesHtml(bodyLines: string[]): string {
  const blocks: string[] = [];
  let paraLines: string[] = [];
  let listKind: "ul" | "ol" | null = null;
  let listItems: string[] = [];

  const flushPara = () => {
    if (paraLines.length === 0) return;
    blocks.push(`<p>${paraLines.join("\n")}</p>`);
    paraLines = [];
  };
  const flushList = () => {
    if (!listKind || listItems.length === 0) {
      listKind = null;
      listItems = [];
      return;
    }
    blocks.push(`<${listKind}>${listItems.map((it) => `<li>${it}</li>`).join("")}</${listKind}>`);
    listKind = null;
    listItems = [];
  };

  for (const rawLine of bodyLines) {
    const trimmed = rawLine.trim();
    if (!trimmed) {
      flushPara();
      flushList();
      continue;
    }
    if (trimmed.startsWith("<div class=\"table-wrap\">")) {
      flushPara();
      flushList();
      blocks.push(trimmed);
      continue;
    }
    const mdHeading = trimmed.match(/^#{1,4}\s+(.+)$/);
    if (mdHeading) {
      flushPara();
      flushList();
      blocks.push(`<div class="chat-email-sec">${mdHeading[1].trim()}</div>`);
      continue;
    }
    const boldSec = trimmed.match(/^<strong>([^<\n]{2,72}:?)<\/strong>$/);
    if (boldSec && listKind === null && paraLines.length === 0) {
      flushList();
      blocks.push(`<div class="chat-email-sec">${boldSec[1].trim()}</div>`);
      continue;
    }
    const ulMatch = rawLine.match(/^\s*[-*•]\s+(.+)$/);
    if (ulMatch) {
      flushPara();
      if (listKind && listKind !== "ul") flushList();
      listKind = "ul";
      listItems.push(ulMatch[1].trim());
      continue;
    }
    const olMatch = rawLine.match(/^\s*\d+[.)]\s+(.+)$/);
    if (olMatch) {
      flushPara();
      if (listKind && listKind !== "ol") flushList();
      listKind = "ol";
      listItems.push(olMatch[1].trim());
      continue;
    }
    if (listKind) flushList();
    paraLines.push(trimmed);
  }
  flushPara();
  flushList();
  return blocks.join("");
}

function buildChatEmailReplyCardHtml(
  rows: ParsedEmailHeaderRow[],
  bodyLines: string[]
): string {
  const subjRow = rows.find((r) => r.key === "subject");
  const metaRows = EMAIL_HEADER_ORDER.flatMap((key) =>
    rows.filter((r) => r.key === key)
  );
  const subjHtml = subjRow
    ? `<div class="chat-email-subj">${subjRow.valueHtml}</div>`
    : "";
  const metaHtml =
    metaRows.length > 0
      ? `<div class="chat-email-meta">${metaRows
          .map(
            (r) =>
              `<span class="chat-email-k">${escapeHtml(getEmailHeaderLabel(r.key))}</span><span class="chat-email-v">${formatEmailHeaderValueHtml(r.key, r.valueHtml)}</span>`
          )
          .join("")}</div>`
      : "";
  const bodyInner = renderEmailBodyLinesHtml(bodyLines);
  const bodyHtml = bodyInner
    ? `<div class="chat-email-body">${bodyInner}</div>`
    : "";
  return `<div class="chat-email-reply"><div class="chat-email-head">${subjHtml}${metaHtml}</div>${bodyHtml}</div>`;
}

function formatStructuredEmailRepliesInHtml(html: string): string {
  const tokens: string[] = [];
  const hold = (segment: string) => {
    const id = tokens.length;
    tokens.push(segment);
    return `\uE000${id}\uE001`;
  };
  let work = html
    .replace(/<div class="table-wrap">.*?<\/div>/g, hold)
    .replace(/<button\b[^>]*>.*?<\/button>/g, hold);
  work = normalizeFlattenedEmailLines(work);

  const lines = work.split("\n");
  const chunks: Array<{ kind: "text"; text: string } | { kind: "card"; html: string }> = [];
  let i = 0;
  let foundAnyEmail = false;

  while (i < lines.length) {
    const headerBlock = tryReadEmailHeaderBlock(lines, i);
    if (!headerBlock) {
      chunks.push({ kind: "text", text: lines[i] });
      i += 1;
      continue;
    }
    foundAnyEmail = true;
    let bodyStart = headerBlock.nextIdx;
    while (bodyStart < lines.length && lines[bodyStart].trim() === "") {
      bodyStart += 1;
    }
    const bodyLines: string[] = [];
    let j = bodyStart;
    while (j < lines.length) {
      if (isEmailRuleFence(lines[j])) {
        j += 1;
        break;
      }
      if (
        j > bodyStart &&
        lines[j - 1].trim() === "" &&
        tryReadEmailHeaderBlock(lines, j) !== null
      ) {
        break;
      }
      bodyLines.push(lines[j]);
      j += 1;
    }
    while (bodyLines.length > 0 && bodyLines[bodyLines.length - 1].trim() === "") {
      bodyLines.pop();
    }
    while (chunks.length > 0) {
      const lastChunk = chunks[chunks.length - 1];
      if (lastChunk.kind !== "text" || lastChunk.text.trim() !== "") break;
      chunks.pop();
    }
    chunks.push({
      kind: "card",
      html: buildChatEmailReplyCardHtml(headerBlock.rows, bodyLines),
    });
    while (j < lines.length && lines[j].trim() === "") {
      j += 1;
    }
    i = j;
  }

  if (!foundAnyEmail) return html;
  let rebuilt = "";
  let textBuf: string[] = [];
  const flushTextBuf = () => {
    if (textBuf.length === 0) return;
    const joined = textBuf.join("\n");
    textBuf = [];
    if (joined.trim()) {
      rebuilt += `<span>${joined}</span>`;
    }
  };
  for (let idx = 0; idx < chunks.length; idx += 1) {
    const ch = chunks[idx];
    if (ch.kind === "card") {
      flushTextBuf();
      rebuilt += ch.html;
    } else {
      textBuf.push(ch.text);
    }
  }
  flushTextBuf();
  return rebuilt.replace(/\uE000(\d+)\uE001/g, (_m, n) => tokens[Number(n)] ?? "");
}

export function formatCitationsInText(
  text: string,
  sourceIds: string[],
  citationCheck?: CitationCheckEntry[],
  brainSources?: BrainCitationItem[],
  opts?: { formatEmailBlocks?: boolean }
): string {
  const unsourcedLbl = escapeHtml(t("chat.cite_unsourced"));
  const linkTokens: string[] = [];
  const escapedWithLinksTokenized = escapeHtml(text)
    .replace(/[\uE002\uE003]/g, "")
    .replace(
      /\[([^\][]+)\]\((satzmail:\/\/message\/([A-Za-z0-9_.-]+)[^\s)]*)\)/g,
      (_m, labelTxt, _fullUrl, mid) => {
        const idxTok =
          linkTokens.push(
            `<button type="button" class="link inline-page-link" data-chat-open-email-tab="${mid}" data-email-subj="${labelTxt}" title="${escapeHtml(t("chat.open_email_tab_title"))}">${labelTxt} ↗</button>`
          ) - 1;
        return `\uE002${idxTok}\uE003`;
      }
    )
    .replace(
      /\[([^\][]+)\]\((https?:\/\/[^\s)]+)\)/g,
      (_m, labelTxt, urlTxt) => {
        const hostDisp = extractDomain(urlTxt);
        const labelLow = labelTxt.toLowerCase();
        const hostHtml =
          hostDisp && !labelLow.includes(hostDisp.toLowerCase())
            ? ` <span class="link-host">(${escapeHtml(hostDisp)})</span>`
            : "";
        const idxTok =
          linkTokens.push(
            `<button type="button" class="link inline-page-link" data-open-tab-url="${urlTxt}" data-open-tab-title="${labelTxt}" title="${escapeHtml(hostDisp || urlTxt)}" aria-label="${escapeHtml(t("chat.open_url_tab_title", { url: urlTxt }))}">${labelTxt}${hostHtml} ↗</button>`
          ) - 1;
        return `\uE002${idxTok}\uE003`;
      }
    );

  const escaped = escapedWithLinksTokenized.replace(
    /\[unsourced\]/g,
    `<button type="button" class="cite flagged" data-flagged-unsourced="1" title="${escapeHtml(t("chat.cite_outside"))}">${unsourcedLbl}</button>`
  );
  const withSrcCites = escaped.replace(/\[(\d+)\]/g, (_match, digits) => {
    const idx = Number(digits);
    const outOfRangeCheck = citationCheck?.find(
      (c) => c.n === idx && c.out_of_range
    );
    if (
      idx < 1 ||
      (sourceIds.length > 0 && idx > sourceIds.length) ||
      outOfRangeCheck
    ) {
      return `<button type="button" class="cite flagged" data-flagged-unsourced="1" title="${escapeHtml(t("chat.cite_idx_outside", { idx, total: sourceIds.length }))}">${unsourcedLbl}</button>`;
    }
    const sourceId = sourceIds[idx - 1] ?? "";
    const flaggedEntries = (citationCheck ?? []).filter(
      (c) => c.n === idx && !c.ok
    );
    if (flaggedEntries.length > 0) {
      const missingItems = Array.from(
        new Set(flaggedEntries.flatMap((e) => e.missing ?? []))
      );
      const tooltip = t("chat.cite_missing", { idx, missing: missingItems.join(", ") });
      return `<button type="button" class="cite flagged" data-citation-idx="${idx}" data-citation-src="${escapeHtml(sourceId)}" title="${escapeHtml(tooltip)}">${idx}?</button>`;
    }
    return `<button type="button" class="cite" data-citation-idx="${idx}" data-citation-src="${escapeHtml(sourceId)}">${idx}</button>`;
  });

  const withBrainCites = withSrcCites.replace(/\[B(\d+)\]/g, (_match, digits) => {
    const bIdx = Number(digits);
    const bKey = `B${bIdx}`;
    const outOfRangeCheck = citationCheck?.find(
      (c) => String(c.n) === bKey && c.out_of_range
    );
    const maxB = brainSources?.length ?? 0;
    if (bIdx < 1 || (maxB > 0 && bIdx > maxB) || outOfRangeCheck) {
      return `<button type="button" class="cite flagged" data-flagged-unsourced="1" title="${escapeHtml(t("chat.cite_brain_outside", { key: bKey, total: maxB }))}">${unsourcedLbl}</button>`;
    }
    const bs = brainSources?.[bIdx - 1];
    const slug = bs?.slug ?? "";
    const labelName = bs?.name ?? bKey;
    const flaggedEntries = (citationCheck ?? []).filter(
      (c) => String(c.n) === bKey && !c.ok
    );
    if (flaggedEntries.length > 0) {
      const missingItems = Array.from(
        new Set(flaggedEntries.flatMap((e) => e.missing ?? []))
      );
      const tooltip = t("chat.cite_brain_missing", {
        key: bKey,
        name: labelName,
        missing: missingItems.join(", "),
      });
      return `<button type="button" class="cite flagged" data-brain-cite="${escapeHtml(bKey)}" data-brain-slug="${escapeHtml(slug)}" aria-label="${escapeHtml(tooltip)}" title="${escapeHtml(tooltip)}">${escapeHtml(bKey)}?</button>`;
    }
    return `<button type="button" class="cite" data-brain-cite="${escapeHtml(bKey)}" data-brain-slug="${escapeHtml(slug)}" aria-label="${escapeHtml(t("chat.open_brain_card", { name: labelName }))}">${escapeHtml(bKey)}</button>`;
  });
  const withMdLinksAndBold = withBrainCites
    .replace(/\*\*((?:[^*\n]|\*(?!\*))+?)\*\*/g, "<strong>$1</strong>")
    .replace(/\uE002(\d+)\uE003/g, (_m, n) => linkTokens[Number(n)] ?? "");
  const withTables = renderMarkdownTablesInHtml(withMdLinksAndBold);
  if (opts?.formatEmailBlocks === false) {
    return withTables;
  }
  return formatStructuredEmailRepliesInHtml(withTables);
}

function tokenizeBalancedDivBlocks(
  html: string,
  classMarker: string,
  hold: (segment: string) => string
): string {
  const openTag = `<div class="${classMarker}">`;
  let out = "";
  let pos = 0;
  while (pos < html.length) {
    const start = html.indexOf(openTag, pos);
    if (start === -1) {
      out += html.slice(pos);
      break;
    }
    out += html.slice(pos, start);
    let depth = 0;
    let cursor = start;
    let end = -1;
    while (cursor < html.length) {
      const nextOpen = html.indexOf("<div", cursor);
      const nextClose = html.indexOf("</div>", cursor);
      if (nextClose === -1) break;
      if (nextOpen !== -1 && nextOpen < nextClose) {
        depth += 1;
        cursor = nextOpen + 4;
      } else {
        depth -= 1;
        cursor = nextClose + 6;
        if (depth === 0) {
          end = cursor;
          break;
        }
      }
    }
    if (end === -1) {
      out += html.slice(start);
      break;
    }
    out += hold(html.slice(start, end));
    pos = end;
  }
  return out;
}

/** v0.50 M4: Converts formatted assistant HTML into structured block elements (<p>, <ul>, <ol>, <h4>, <pre>) while preserving tables, email cards, links, and citation chips. */
export function renderAnswerBlocks(formattedHtml: string): string {
  const input = String(formattedHtml ?? "");
  if (!input.trim()) return input;

  const heldBlocks: string[] = [];
  const holdBlock = (segment: string): string => {
    const idx = heldBlocks.length;
    heldBlocks.push(segment);
    return `\n\uE004${idx}\uE005\n`;
  };

  let work = input.replace(/[\uE004\uE005]/g, "");
  work = work.replace(/<span>([\s\S]*?)<\/span>/g, "$1");
  work = work.replace(
    /```[a-zA-Z0-9_-]*[ \t]*\n([\s\S]*?)```/g,
    (_m, codeInner: string) => holdBlock(`<pre><code>${codeInner.replace(/\n$/, "")}</code></pre>`)
  );
  work = tokenizeBalancedDivBlocks(work, "table-wrap", holdBlock);
  work = tokenizeBalancedDivBlocks(work, "chat-email-reply", holdBlock);

  const lines = work.replace(/\r\n?/g, "\n").split("\n");
  const out: string[] = [];
  let paraBuf: string[] = [];
  let listKind: "ul" | "ol" | null = null;
  let listItems: string[] = [];

  const flushPara = () => {
    if (paraBuf.length === 0) return;
    const joined = paraBuf.join(" ").trim();
    paraBuf = [];
    if (joined) out.push(`<p>${joined}</p>`);
  };
  const flushList = () => {
    if (!listKind || listItems.length === 0) {
      listKind = null;
      listItems = [];
      return;
    }
    out.push(`<${listKind}>${listItems.map((it) => `<li>${it}</li>`).join("")}</${listKind}>`);
    listKind = null;
    listItems = [];
  };

  for (const rawLine of lines) {
    const trimmed = rawLine.trim();
    if (!trimmed) {
      flushPara();
      flushList();
      continue;
    }
    const tokOnly = trimmed.match(/^\uE004(\d+)\uE005$/);
    if (tokOnly) {
      flushPara();
      flushList();
      out.push(heldBlocks[Number(tokOnly[1])] ?? "");
      continue;
    }
    const headingMatch = trimmed.match(/^#{2,3}\s+(.+)$/);
    if (headingMatch) {
      flushPara();
      flushList();
      out.push(`<h4>${headingMatch[1].trim()}</h4>`);
      continue;
    }
    const ulMatch = rawLine.match(/^\s*[-*]\s+(.+)$/);
    if (ulMatch && !/^---+$/.test(trimmed)) {
      flushPara();
      if (listKind && listKind !== "ul") flushList();
      listKind = "ul";
      listItems.push(ulMatch[1].trim());
      continue;
    }
    const olMatch = rawLine.match(/^\s*\d+[.)]\s+(.+)$/);
    if (olMatch) {
      flushPara();
      if (listKind && listKind !== "ol") flushList();
      listKind = "ol";
      listItems.push(olMatch[1].trim());
      continue;
    }
    flushList();
    paraBuf.push(trimmed);
  }
  flushPara();
  flushList();

  return out.join("").replace(/\uE004(\d+)\uE005/g, (_m, n) => heldBlocks[Number(n)] ?? "");
}

/** v0.7.11: Settings deep-link ids and accordion keys allowed from chat cards (letters, digits, dash, underscore). */
const SETTINGS_LINK_ID_RE = /^[a-z][a-z0-9_-]{0,63}$/;

/** v0.7.11: generic Settings deep link used by profile photo and status cards (exported for `scripts/chat_results_check.mjs`). */
export function bindSettingsSectionLinkEvents(
  container: ParentNode,
  actions: Pick<ChatActions, "onSettingsCardOpenSettingsSection">
): void {
  container.querySelectorAll("[data-sc-open-settings-target]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const section = el.getAttribute("data-sc-open-settings-section") ?? "";
      const target = el.getAttribute("data-sc-open-settings-target") ?? "";
      const targetOk = target ? SETTINGS_LINK_ID_RE.test(target) : SETTINGS_LINK_ID_RE.test(section);
      if (!targetOk || (section && !SETTINGS_LINK_ID_RE.test(section))) return;
      actions.onSettingsCardOpenSettingsSection?.(section, target);
    });
  });
}

/** v0.7.11: device unlock card deep link (exported for `scripts/chat_results_check.mjs`). */
export function bindDeviceUnlockCardEvents(
  container: ParentNode,
  actions: Pick<ChatActions, "onSettingsCardOpenDeviceUnlock">
): void {
  container.querySelectorAll("[data-sc-open-device-unlock]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const pid = (btn as HTMLElement).getAttribute("data-sc-open-device-unlock") ?? "";
      actions.onSettingsCardOpenDeviceUnlock?.(pid);
    });
  });
}

function bindChatEvents(container: HTMLElement, actions: ChatActions): void {
  const activeConvId = state.activeDetail?.conversation.id ?? "";
  const originNow = state.activeDetail?.conversation.origin ?? "chat";
  const isSettingsConv = originNow === "settings" || originNow === "news_settings";
  const input = container.querySelector(
    "#chat-composer-input"
  ) as HTMLTextAreaElement | HTMLInputElement | null;
  const submit = () => {
    const val = input?.value.trim() ?? "";
    const pendingImages = activeConvId
      ? (state.pendingChatImagesByConv[activeConvId] ?? [])
      : [];
    const pendingStaged = activeConvId
      ? (state.pendingStagedFilesByConv[activeConvId] ?? [])
      : [];
    if (
      (!val && pendingImages.length === 0 && pendingStaged.length === 0) ||
      isConvStreaming(activeConvId)
    ) {
      return;
    }
    if (input) {
      input.value = "";
      input.style.height = "";
    }
    if (activeConvId && pendingImages.length > 0) {
      delete state.pendingChatImagesByConv[activeConvId];
    }
    if (activeConvId && pendingStaged.length > 0) {
      delete state.pendingStagedFilesByConv[activeConvId];
    }
    state.chatImageNotice = "";
    state.composerModelMenuOpen = false;
    actions.onSendMessage(val, pendingImages, pendingStaged);
  };

  input?.addEventListener("keydown", (e) => {
    const ke = e as KeyboardEvent;
    if (ke.key === "Escape" && isConvStreaming(activeConvId)) {
      ke.preventDefault();
      ke.stopPropagation();
      actions.onStopStreaming?.(activeConvId);
      return;
    }
    if (ke.key === "Enter" && !ke.shiftKey) {
      ke.preventDefault();
      submit();
    }
  });

  const composerBox = container.querySelector(
    "#chat-composer-box"
  ) as HTMLElement | null;
  composerBox?.addEventListener("keydown", (e) => {
    const ke = e as KeyboardEvent;
    if (ke.key === "Escape" && isConvStreaming(activeConvId)) {
      ke.preventDefault();
      ke.stopPropagation();
      actions.onStopStreaming?.(activeConvId);
    }
  });
  const fileInput = container.querySelector(
    "#chat-image-file-input"
  ) as HTMLInputElement | null;

  container
    .querySelector("#chat-add-image-btn")
    ?.addEventListener("click", () => {
      if (isConvStreaming(activeConvId)) return;
      state.chatImageNotice = "";
      fileInput?.click();
    });

  fileInput?.addEventListener("change", () => {
    const files = Array.from(fileInput.files ?? []);
    fileInput.value = "";
    if (!activeConvId || files.length === 0) return;
    const cfgFiles = isSettingsConv
      ? files.filter((f) => isSupportedSettingsConfigFile(f))
      : [];
    const imgFiles = files.filter((f) => !cfgFiles.includes(f));
    if (imgFiles.length > 0) {
      void addChatImageFiles(imgFiles, activeConvId, container, actions);
    }
    if (cfgFiles.length > 0 && actions.onStageConfigFiles) {
      void actions.onStageConfigFiles(cfgFiles, activeConvId);
    }
  });

  (composerBox ?? input)?.addEventListener("paste", (e) => {
    const ce = e as ClipboardEvent;
    const files = extractImageFilesFromDataTransfer(ce.clipboardData);
    const cfgFiles = isSettingsConv
      ? extractSettingsConfigFilesFromDataTransfer(ce.clipboardData)
      : [];
    if (
      (files.length === 0 && cfgFiles.length === 0) ||
      !activeConvId ||
      isConvStreaming(activeConvId)
    ) {
      return;
    }
    const plainText = ce.clipboardData?.getData("text/plain") ?? "";
    if (!plainText.trim()) {
      ce.preventDefault();
    }
    ce.stopPropagation();
    if (files.length > 0) {
      void addChatImageFiles(files, activeConvId, container, actions);
    }
    if (cfgFiles.length > 0 && actions.onStageConfigFiles) {
      void actions.onStageConfigFiles(cfgFiles, activeConvId);
    }
  });

  const dropTarget =
    (container.querySelector(".chat-stage") as HTMLElement | null) ??
    composerBox;
  let dragDepth = 0;
  const hasDraggedFiles = (de: DragEvent): boolean => {
    const types = de.dataTransfer?.types;
    if (!types) return false;
    return Array.from(types).includes("Files");
  };

  dropTarget?.addEventListener("dragenter", (e) => {
    const de = e as DragEvent;
    if (!hasDraggedFiles(de) || isConvStreaming(activeConvId)) return;
    de.preventDefault();
    dragDepth += 1;
    composerBox?.classList.add("drag-over");
  });

  dropTarget?.addEventListener("dragover", (e) => {
    const de = e as DragEvent;
    if (!hasDraggedFiles(de) || isConvStreaming(activeConvId)) return;
    de.preventDefault();
    if (de.dataTransfer) de.dataTransfer.dropEffect = "copy";
    composerBox?.classList.add("drag-over");
  });

  dropTarget?.addEventListener("dragleave", (e) => {
    const de = e as DragEvent;
    if (!hasDraggedFiles(de)) return;
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) {
      composerBox?.classList.remove("drag-over");
    }
  });

  dropTarget?.addEventListener("drop", (e) => {
    const de = e as DragEvent;
    dragDepth = 0;
    composerBox?.classList.remove("drag-over");
    if (!activeConvId || isConvStreaming(activeConvId)) return;
    const files = extractImageFilesFromDataTransfer(de.dataTransfer ?? null);
    const cfgFiles = isSettingsConv
      ? extractSettingsConfigFilesFromDataTransfer(de.dataTransfer ?? null)
      : [];
    if (files.length === 0 && cfgFiles.length === 0) return;
    de.preventDefault();
    if (files.length > 0) {
      void addChatImageFiles(files, activeConvId, container, actions);
    }
    if (cfgFiles.length > 0 && actions.onStageConfigFiles) {
      void actions.onStageConfigFiles(cfgFiles, activeConvId);
    }
  });

  container.querySelectorAll("[data-remove-staged-file]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      if (!activeConvId || isConvStreaming(activeConvId)) return;
      const stId = (btn as HTMLElement).getAttribute("data-remove-staged-file");
      if (!stId) return;
      const next = (state.pendingStagedFilesByConv[activeConvId] ?? []).filter(
        (sf) => sf.staging_id !== stId
      );
      if (next.length > 0) {
        state.pendingStagedFilesByConv[activeConvId] = next;
      } else {
        delete state.pendingStagedFilesByConv[activeConvId];
      }
      reRenderPreservingDraft(container, actions, false);
    });
  });

  container.querySelectorAll("[data-remove-pending-img]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      if (!activeConvId || isConvStreaming(activeConvId)) return;
      const imgId = (btn as HTMLElement).getAttribute(
        "data-remove-pending-img"
      );
      if (!imgId) return;
      const next = (state.pendingChatImagesByConv[activeConvId] ?? []).filter(
        (img) => img.id !== imgId
      );
      if (next.length > 0) {
        state.pendingChatImagesByConv[activeConvId] = next;
      } else {
        delete state.pendingChatImagesByConv[activeConvId];
      }
      state.chatImageNotice = "";
      reRenderPreservingDraft(container, actions, false);
    });
  });

  container.querySelectorAll("[data-preview-pending-img]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (!activeConvId) return;
      const imgId = (btn as HTMLElement).getAttribute(
        "data-preview-pending-img"
      );
      const found = (state.pendingChatImagesByConv[activeConvId] ?? []).find(
        (img) => img.id === imgId
      );
      if (!found) return;
      state.chatImagePreview = found;
      renderChatImagePreviewOverlay();
    });
  });

  container.querySelectorAll("[data-preview-msg-img]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const msgId =
        (btn as HTMLElement).getAttribute("data-preview-msg-id") ?? "";
      const idxStr =
        (btn as HTMLElement).getAttribute("data-preview-msg-img") ?? "";
      const idx = Number.parseInt(idxStr, 10);
      const msg = state.activeDetail?.messages.find((m) => m.id === msgId);
      const found = Number.isFinite(idx) ? msg?.images?.[idx] : undefined;
      if (!found) return;
      state.chatImagePreview = found;
      renderChatImagePreviewOverlay();
    });
  });

  if (input && input.tagName.toLowerCase() === "textarea") {
    const resizeTa = () => {
      input.style.height = "auto";
      input.style.height = `${Math.min(140, input.scrollHeight)}px`;
    };
    resizeTa();
    input.addEventListener("input", resizeTa);
  }

  container.querySelector("#chat-send-btn")?.addEventListener("click", () => {
    if (isConvStreaming(activeConvId)) {
      actions.onStopStreaming?.(activeConvId);
      return;
    }
    submit();
  });
  container.querySelector("#chat-mic-btn")?.addEventListener("click", () => {
    actions.onToggleVoicePrompt?.();
  });

  container
    .querySelector("#chat-context-expand-btn")
    ?.addEventListener("click", () => {
      state.composerContextExpanded = !state.composerContextExpanded;
      renderChatPanel(container, actions);
    });

  container
    .querySelector("#chat-model-chip")
    ?.addEventListener("click", (e) => {
      e.stopPropagation();
      state.composerModelMenuOpen = !state.composerModelMenuOpen;
      renderChatPanel(container, actions);
    });

  container.querySelectorAll("[data-select-model]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const mId = (btn as HTMLElement).getAttribute("data-select-model");
      state.composerModelMenuOpen = false;
      if (mId) {
        actions.onChangeModel(mId as LocalModelId);
      }
    });
  });

  container
    .querySelector("#chat-web-toggle")
    ?.addEventListener("click", () => {
      actions.onToggleWeb();
    });

  container
    .querySelector("#chat-mail-toggle")
    ?.addEventListener("click", () => {
      if (actions.onToggleMail) {
        actions.onToggleMail();
      }
    });

  container
    .querySelector("#chat-drives-toggle")
    ?.addEventListener("click", () => {
      if (actions.onToggleDrives) {
        actions.onToggleDrives();
      }
    });

  container
    .querySelectorAll("[data-drives-jump-files]")
    .forEach((btn) => {
      btn.addEventListener("click", () => {
        actions.onOpenDrivesFiles?.();
      });
    });

  container
    .querySelectorAll("[data-notes-jump-list]")
    .forEach((btn) => {
      btn.addEventListener("click", () => {
        actions.onOpenNotesList?.();
      });
    });

  container.querySelectorAll("[data-chat-suggest]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (isConvStreaming(state.activeDetail?.conversation.id)) return;
      const prompt = (btn as HTMLElement).getAttribute("data-chat-suggest");
      if (prompt) {
        actions.onSendMessage(prompt);
      }
    });
  });

  container.querySelectorAll("[data-pill-tab-id]").forEach((pill) => {
    pill.addEventListener("click", (e) => {
      const target = e.target as HTMLElement;
      if (
        target.closest("[data-pill-close-tab-id]") ||
        target.closest("[data-pill-recapture-tab-id]")
      ) {
        return;
      }
      const tabId = (pill as HTMLElement).getAttribute("data-pill-tab-id");
      if (tabId && actions.onSelectTab) {
        actions.onSelectTab(tabId);
      }
    });
    pill.addEventListener("mousedown", (e) => {
      if ((e as MouseEvent).button === 1) e.preventDefault();
    });
    pill.addEventListener("auxclick", (e) => {
      const me = e as MouseEvent;
      if (me.button !== 1) return;
      me.preventDefault();
      me.stopPropagation();
      const tabId = (pill as HTMLElement).getAttribute("data-pill-tab-id");
      if (tabId && actions.onCloseTab) {
        actions.onCloseTab(tabId);
      }
    });
  });

  container.querySelectorAll("[data-pill-recapture-tab-id]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const tabId = (btn as HTMLElement).getAttribute(
        "data-pill-recapture-tab-id"
      );
      if (tabId && actions.onRecaptureTab) {
        actions.onRecaptureTab(tabId);
      }
    });
  });

  container
    .querySelector("#chat-recapture-all-btn")
    ?.addEventListener("click", () => {
      if (actions.onRecaptureAllTabs) {
        actions.onRecaptureAllTabs();
      }
    });

  container
    .querySelector("#chat-enable-web-banner-btn")
    ?.addEventListener("click", () => {
      actions.onToggleWeb();
    });

  container.querySelectorAll("[data-pill-close-tab-id]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const tabId = (btn as HTMLElement).getAttribute("data-pill-close-tab-id");
      if (tabId && actions.onCloseTab) {
        actions.onCloseTab(tabId);
      }
    });
  });

  container
    .querySelector("#chat-context-add-tab-btn")
    ?.addEventListener("click", () => {
      if (actions.onNewTab) {
        actions.onNewTab();
      }
    });

  container.querySelectorAll("[data-task-stop]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const taskId = el.getAttribute("data-task-stop") ?? "";
      const stopToken = el.getAttribute("data-stop-token") ?? "";
      if (taskId && actions.onStopTask) {
        actions.onStopTask(taskId, stopToken);
      }
    });
  });

  container.querySelectorAll("[data-task-confirm]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const taskId = el.getAttribute("data-task-confirm") ?? "";
      const stepId = el.getAttribute("data-step-id") ?? "";
      const token = el.getAttribute("data-confirm-token") ?? "";
      if (taskId && actions.onConfirmTaskStep) {
        actions.onConfirmTaskStep(taskId, stepId, token);
      }
    });
  });

  container.querySelectorAll("[data-task-cancel]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const taskId = el.getAttribute("data-task-cancel") ?? "";
      const stepId = el.getAttribute("data-step-id") ?? "";
      if (taskId && actions.onCancelTaskStep) {
        actions.onCancelTaskStep(taskId, stepId);
      }
    });
  });

  bindEmailAccordionEvents(container, {
    onRerender: () => {
      renderChatPanel(container, actions);
    },
    onOpenEmailTab: (mid, subj) => {
      actions.onOpenEmailTab?.(mid, subj);
    },
    onOpenSiteUrl: (url, title, activate = true) => {
      actions.onOpenUrlAsTab(url, title, activate);
    },
    onOpenComposeTab: actions.onOpenComposeTab,
    onBindEmailReader: actions.onBindEmailReader,
  });

  container.querySelectorAll("[data-mail-sum-toggle-hidden]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const msgId = (btn as HTMLElement).getAttribute("data-mail-sum-toggle-hidden") ?? "";
      if (!msgId) return;
      state.expandedSummaryHiddenPromos[msgId] = !state.expandedSummaryHiddenPromos[msgId];
      renderChatPanel(container, actions);
    });
  });

  container.querySelectorAll("[data-mail-sum-toggle-why]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const msgId = (btn as HTMLElement).getAttribute("data-mail-sum-toggle-why") ?? "";
      if (!msgId) return;
      state.expandedSummaryWhy[msgId] = !state.expandedSummaryWhy[msgId];
      renderChatPanel(container, actions);
    });
  });

  container.querySelectorAll("[data-toggle-ref-emails]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const msgId = (btn as HTMLElement).getAttribute("data-toggle-ref-emails") ?? "";
      if (!msgId) return;
      state.expandedRefEmailLists[msgId] = !state.expandedRefEmailLists[msgId];
      renderChatPanel(container, actions);
    });
  });

  container.querySelectorAll("[data-mail-focus-mid]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const el = btn as HTMLElement;
      const msgId = el.getAttribute("data-mail-focus-msg") ?? "";
      const mid = el.getAttribute("data-mail-focus-mid") ?? "";
      if (!msgId || !mid) return;
      state.expandedMailSummaryCards[msgId] = true;
      state.expandedRefEmailLists[msgId] = true;
      state.expandedChatEmails[`${msgId}:${mid}`] = true;
      renderChatPanel(container, actions);
      const targetRow = container.querySelector(
        `[data-msg-id="${CSS.escape(msgId)}"] .mail-acc-item[data-mail-acc-item="${CSS.escape(mid)}"]`
      ) as HTMLElement | null;
      if (targetRow) {
        targetRow.scrollIntoView({ behavior: "smooth", block: "nearest" });
        const toggleBtn = targetRow.querySelector(".mail-acc-btn") as HTMLElement | null;
        toggleBtn?.focus({ preventScroll: true });
      }
    });
  });

  container.querySelectorAll("[data-chat-open-email-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const mid = el.getAttribute("data-chat-open-email-tab") ?? "";
      const subj = el.getAttribute("data-email-subj") ?? "mail";
      if (mid && actions.onOpenEmailTab) {
        actions.onOpenEmailTab(mid, subj);
      }
    });
  });

  container.querySelectorAll("[data-chat-unsub-email]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const mid = el.getAttribute("data-chat-unsub-email") ?? "";
      const sender = el.getAttribute("data-unsub-sender") ?? "";
      if (mid && actions.onPrepareUnsubscribe) {
        actions.onPrepareUnsubscribe(mid, sender);
      }
    });
  });

  container.querySelectorAll("[data-task-archive-sender]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const tid = el.getAttribute("data-task-archive-sender") ?? "";
      const sender = el.getAttribute("data-archive-sender-email") ?? "";
      if (tid && sender && actions.onArchiveSenderFromTask) {
        actions.onArchiveSenderFromTask(tid, sender);
      }
    });
  });

  container.querySelectorAll("[data-save-task-skill]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const tid = el.getAttribute("data-save-task-skill") ?? "";
      if (tid && actions.onSaveAsSkill) {
        el.textContent = t("chat.saved_skill_btn");
        actions.onSaveAsSkill({ taskId: tid });
      }
    });
  });

  container.querySelectorAll("[data-chat-compose-inline], #chat-compose-inline-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (isConvStreaming(state.activeDetail?.conversation.id)) return;
      actions.onStartInlineCompose?.();
    });
  });

  container.querySelectorAll('[data-compose-scope^="chat-"]').forEach((el) => {
    const scopeId = (el as HTMLElement).getAttribute("data-compose-scope") ?? "";
    const msgId = scopeId.slice(5);
    const draft = msgId ? state.inlineChatDrafts[msgId] : undefined;
    if (scopeId && draft) {
      bindComposeEditorEvents(container, draft, scopeId, {
        onChanged: () => renderChatPanel(container, actions),
        onPopout: actions.onPopoutInlineCompose,
        onToast: actions.onToast,
        onSent: actions.onComposeSent,
        onDraftUpdated: (updated) => {
          if (msgId) actions.onComposeDraftUpdated?.(msgId, updated);
        },
      });
    }
  });

  // Settings inline UI card actions (execute out-of-band directly via sidecar IPC)
  container.querySelectorAll("[data-sc-create-profile]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const cid = el.getAttribute("data-sc-create-profile") ?? "";
      const mid = el.getAttribute("data-sc-msg") ?? "";
      const nameEl = container.querySelector(`[data-sc-prof-name="${cid}"]`) as HTMLInputElement | null;
      const p1El = container.querySelector(`[data-sc-prof-pin1="${cid}"]`) as HTMLInputElement | null;
      const p2El = container.querySelector(`[data-sc-prof-pin2="${cid}"]`) as HTMLInputElement | null;
      const name = (nameEl?.value ?? "").trim();
      const pin1 = (p1El?.value ?? "").trim();
      const pin2 = (p2El?.value ?? "").trim();
      if (!name || !/^\d{6}$/.test(pin1)) {
        state.profileStatusMessage = t("chat.sc_err_pin6");
        renderChatPanel(container, actions);
        return;
      }
      if (pin2 && pin1 !== pin2) {
        state.profileStatusMessage = t("chat.sc_err_pin_mismatch");
        renderChatPanel(container, actions);
        return;
      }
      void actions.onSettingsCardCreateProfile?.(mid, cid, name, pin1);
    });
  });

  container.querySelectorAll("[data-sc-unlock-btn]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const cid = el.getAttribute("data-sc-unlock-btn") ?? "";
      const pid = el.getAttribute("data-sc-prof-id") ?? "";
      const mid = el.getAttribute("data-sc-msg") ?? "";
      const pinEl = container.querySelector(`[data-sc-unlock-pin="${cid}"]`) as HTMLInputElement | null;
      const pin = (pinEl?.value ?? "").trim();
      void actions.onSettingsCardUnlockProfile?.(mid, cid, pid, pin, false);
    });
  });

  container.querySelectorAll("[data-sc-keychain-btn]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const cid = el.getAttribute("data-sc-keychain-btn") ?? "";
      const pid = el.getAttribute("data-sc-prof-id") ?? "";
      const mid = el.getAttribute("data-sc-msg") ?? "";
      void actions.onSettingsCardUnlockProfile?.(mid, cid, pid, "", true);
    });
  });

  container.querySelectorAll("[data-sc-google-file]").forEach((inp) => {
    inp.addEventListener("change", () => {
      const el = inp as HTMLInputElement;
      const cid = el.getAttribute("data-sc-google-file") ?? "";
      const mid = el.getAttribute("data-sc-msg") ?? "";
      const f = el.files?.[0];
      el.value = "";
      if (!f) return;
      void f.text().then((txt) => {
        void actions.onSettingsCardGoogleSaveJson?.(mid, cid, txt);
      });
    });
  });

  container.querySelectorAll("[data-sc-google-signin]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const cid = el.getAttribute("data-sc-google-signin") ?? "";
      const mid = el.getAttribute("data-sc-msg") ?? "";
      const authUrl = el.getAttribute("data-sc-auth-url") ?? "";
      const sessId = el.getAttribute("data-sc-session-id") ?? "";
      void actions.onSettingsCardGoogleStartLogin?.(
        mid,
        cid,
        authUrl || sessId ? { auth_url: authUrl, session_id: sessId } : undefined
      );
    });
  });

  container.querySelectorAll("[data-sc-google-gmail]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const cid = el.getAttribute("data-sc-google-gmail") ?? "";
      const mid = el.getAttribute("data-sc-msg") ?? "";
      void actions.onSettingsCardGoogleConnectGmail?.(mid, cid);
    });
  });

  container.querySelectorAll("[data-sc-google-refresh]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const cid = el.getAttribute("data-sc-google-refresh") ?? "";
      const mid = el.getAttribute("data-sc-msg") ?? "";
      void actions.onSettingsCardGoogleRefresh?.(mid, cid);
    });
  });

  container.querySelectorAll("[data-sc-save-apikey]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const cid = el.getAttribute("data-sc-save-apikey") ?? "";
      const mid = el.getAttribute("data-sc-msg") ?? "";
      const provEl = container.querySelector(`[data-sc-apikey-prov="${cid}"]`) as HTMLSelectElement | null;
      const keyEl = container.querySelector(`[data-sc-apikey-val="${cid}"]`) as HTMLInputElement | null;
      const provId = (provEl?.value ?? "gemini").trim();
      const apiKey = (keyEl?.value ?? "").trim();
      if (!apiKey) return;
      void actions.onSettingsCardSaveApiKey?.(mid, cid, provId, apiKey);
    });
  });

  container.querySelectorAll("[data-sc-add-mail]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const cid = el.getAttribute("data-sc-add-mail") ?? "";
      const mid = el.getAttribute("data-sc-msg") ?? "";
      const presetEl = container.querySelector(`[data-sc-mail-preset="${cid}"]`) as HTMLSelectElement | null;
      const emailEl = container.querySelector(`[data-sc-mail-email="${cid}"]`) as HTMLInputElement | null;
      const labelEl = container.querySelector(`[data-sc-mail-label="${cid}"]`) as HTMLInputElement | null;
      const passEl = container.querySelector(`[data-sc-mail-pass="${cid}"]`) as HTMLInputElement | null;
      const inHostEl = container.querySelector(`[data-sc-mail-inhost="${cid}"]`) as HTMLInputElement | null;
      const smtpHostEl = container.querySelector(`[data-sc-mail-smtphost="${cid}"]`) as HTMLInputElement | null;
      const emailVal = (emailEl?.value ?? "").trim();
      const passVal = passEl?.value ?? "";
      if (!emailVal || !passVal) return;
      void actions.onSettingsCardAddMail?.(mid, cid, {
        preset: presetEl?.value || "custom_imap",
        email: emailVal,
        label: (labelEl?.value ?? "").trim(),
        password: passVal,
        in_host: (inHostEl?.value ?? "").trim() || undefined,
        smtp_host: (smtpHostEl?.value ?? "").trim() || undefined,
      });
    });
  });

  container.querySelectorAll("[data-sc-save-prov]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const cid = el.getAttribute("data-sc-save-prov") ?? "";
      const mid = el.getAttribute("data-sc-msg") ?? "";
      const catEl = container.querySelector(`[data-sc-prov-cat="${cid}"]`) as HTMLSelectElement | null;
      const nameEl = container.querySelector(`[data-sc-prov-name="${cid}"]`) as HTMLInputElement | null;
      const tpl = el.getAttribute("data-sc-tpl") ?? "";
      const mode = el.getAttribute("data-sc-mode") ?? "web_account";
      const doms = (el.getAttribute("data-sc-dom") ?? "").split(",").filter(Boolean);
      void actions.onSettingsCardSaveProvider?.(mid, cid, {
        category_id: catEl?.value || "custom",
        display_name: (nameEl?.value ?? "").trim(),
        url_template: tpl,
        mode,
        domains: doms,
      });
    });
  });

  container.querySelectorAll("[data-sc-gate-confirm]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const cid = el.getAttribute("data-sc-gate-confirm") ?? "";
      const tok = el.getAttribute("data-sc-gate-token") ?? "";
      const mid = el.getAttribute("data-sc-msg") ?? "";
      const pinEl = container.querySelector(`[data-sc-gate-pin="${cid}"]`) as HTMLInputElement | null;
      const pin = (pinEl?.value ?? "").trim() || undefined;
      const alwaysEl = container.querySelector(`[data-sc-gate-always-allow="${cid}"]`) as HTMLInputElement | null;
      const alwaysAllow = Boolean(alwaysEl?.checked);
      void actions.onSettingsCardConfirmGate?.(mid, cid, tok, pin, alwaysAllow);
    });
  });

  container.querySelectorAll("[data-sc-gate-cancel]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const cid = el.getAttribute("data-sc-gate-cancel") ?? "";
      const mid = el.getAttribute("data-sc-msg") ?? "";
      actions.onSettingsCardCancelGate?.(mid, cid);
    });
  });

  container.querySelectorAll("[data-sc-translate-lang]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const cid = el.getAttribute("data-sc-translate-lang") ?? "";
      const lang = el.getAttribute("data-sc-lang") ?? "";
      const mid = el.getAttribute("data-sc-msg") ?? "";
      if (lang) {
        void actions.onSettingsCardTranslateLanguage?.(mid, cid, lang, false);
      }
    });
  });

  container.querySelectorAll("[data-sc-switch-lang]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const cid = el.getAttribute("data-sc-switch-lang") ?? "";
      const lang = el.getAttribute("data-sc-lang") ?? "";
      const mid = el.getAttribute("data-sc-msg") ?? "";
      if (lang) {
        void actions.onSettingsCardSwitchLanguage?.(mid, cid, lang);
      }
    });
  });

  container.querySelectorAll("[data-sc-cancel-lang]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const cid = el.getAttribute("data-sc-cancel-lang") ?? "";
      const lang = el.getAttribute("data-sc-lang") ?? "";
      const mid = el.getAttribute("data-sc-msg") ?? "";
      void actions.onSettingsCardCancelLanguage?.(mid, cid, lang);
    });
  });

  container.querySelectorAll("[data-sc-update-auto-check]").forEach((inp) => {
    inp.addEventListener("change", () => {
      const el = inp as HTMLInputElement;
      const cid = el.getAttribute("data-sc-update-auto-check") ?? "";
      const mid = el.getAttribute("data-sc-msg") ?? "";
      void actions.onSettingsCardToggleAutoCheck?.(mid, cid, el.checked);
    });
  });

  container.querySelectorAll("[data-sc-update-auto-download]").forEach((inp) => {
    inp.addEventListener("change", () => {
      const el = inp as HTMLInputElement;
      const cid = el.getAttribute("data-sc-update-auto-download") ?? "";
      const mid = el.getAttribute("data-sc-msg") ?? "";
      void actions.onSettingsCardToggleAutoDownload?.(mid, cid, el.checked);
    });
  });

  container.querySelectorAll("[data-sc-update-check]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const cid = el.getAttribute("data-sc-update-check") ?? "";
      const mid = el.getAttribute("data-sc-msg") ?? "";
      void actions.onSettingsCardCheckUpdate?.(mid, cid);
    });
  });

  container.querySelectorAll("[data-sc-update-install]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const cid = el.getAttribute("data-sc-update-install") ?? "";
      const mid = el.getAttribute("data-sc-msg") ?? "";
      void actions.onSettingsCardInstallUpdate?.(mid, cid);
    });
  });

  container.querySelectorAll("[data-sc-app-theme]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const theme = el.getAttribute("data-sc-app-theme") as UiThemePref | null;
      const cid = el.getAttribute("data-sc-card") ?? "";
      const mid = el.getAttribute("data-sc-msg") ?? "";
      if (theme) void actions.onSettingsCardSetAppearance?.(mid, cid, { theme });
    });
  });

  container.querySelectorAll("[data-sc-app-layout]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const layout = el.getAttribute("data-sc-app-layout") as UiLayoutPref | null;
      const cid = el.getAttribute("data-sc-card") ?? "";
      const mid = el.getAttribute("data-sc-msg") ?? "";
      if (layout) void actions.onSettingsCardSetAppearance?.(mid, cid, { layout });
    });
  });

  container.querySelectorAll("[data-sc-open-feedback]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const k = (el.getAttribute("data-sc-fb-kind") || "bug") as "bug" | "feature" | "support";
      const subj = el.getAttribute("data-sc-fb-subj") || "";
      actions.onSettingsCardOpenFeedback?.(k, subj || undefined);
    });
  });

  container.querySelectorAll("[data-sc-open-lock-settings]").forEach((btn) => {
    btn.addEventListener("click", () => {
      actions.onSettingsCardOpenLockSettings?.();
    });
  });

  bindDeviceUnlockCardEvents(container, actions);
  bindSettingsSectionLinkEvents(container, actions);

  container.querySelectorAll("[data-sc-tel-action]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const act = el.getAttribute("data-sc-tel-action") as "refresh" | "sync" | "disable" | null;
      const cid = el.getAttribute("data-sc-card") ?? "";
      const mid = el.getAttribute("data-sc-msg") ?? "";
      if (act) void actions.onSettingsCardTelemetrySync?.(mid, cid, act);
    });
  });

  container.querySelectorAll("[data-sc-ctr-field]").forEach((inp) => {
    inp.addEventListener("change", () => {
      const el = inp as HTMLInputElement;
      const field = el.getAttribute("data-sc-ctr-field") ?? "";
      const cid = el.getAttribute("data-sc-card") ?? "";
      const mid = el.getAttribute("data-sc-msg") ?? "";
      if (!field) return;
      void actions.onSettingsCardUpdateContentTranslation?.(mid, cid, { [field]: el.checked });
    });
  });

  container.querySelectorAll("[data-ns-track-topic]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const name = el.getAttribute("data-ns-track-topic") ?? "";
      const kws = (el.getAttribute("data-ns-topic-kw") ?? "")
        .split(",")
        .map((k) => k.trim())
        .filter(Boolean);
      const cid = el.getAttribute("data-ns-card") ?? "";
      const mid = el.getAttribute("data-ns-msg") ?? "";
      if (name) {
        void actions.onNewsSettingsTrackTopic?.(mid, cid, name, kws);
      }
    });
  });

  container.querySelectorAll("[data-ns-toggle-feed]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const dom = el.getAttribute("data-ns-toggle-feed") ?? "";
      const enable = el.getAttribute("data-ns-feed-enable") === "1";
      const feedUrl = el.getAttribute("data-ns-feed-url") ?? "";
      const title = el.getAttribute("data-ns-feed-title") ?? "";
      const lang = el.getAttribute("data-ns-feed-lang") ?? "";
      const topicTags = (el.getAttribute("data-ns-feed-topics") ?? "")
        .split("|")
        .map((x) => x.trim())
        .filter(Boolean);
      const cid = el.getAttribute("data-ns-card") ?? "";
      const mid = el.getAttribute("data-ns-msg") ?? "";
      if (dom) {
        void actions.onNewsSettingsToggleFeed?.(
          mid,
          cid,
          dom,
          enable,
          feedUrl || undefined,
          title || undefined,
          lang || undefined,
          topicTags.length > 0 ? topicTags : undefined
        );
      }
    });
  });

  container.querySelectorAll("[data-ns-open-persp]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const topic = el.getAttribute("data-ns-open-persp") ?? "";
      const clusterId = el.getAttribute("data-ns-persp-cluster") ?? "";
      const storyId = el.getAttribute("data-ns-persp-story") ?? "";
      if (topic) {
        void actions.onOpenTopicPerspectives?.(topic, clusterId || undefined, storyId || undefined);
      }
    });
  });

  container.querySelectorAll("[data-ns-trust-range]").forEach((slider) => {
    slider.addEventListener("input", () => {
      const inputEl = slider as HTMLInputElement;
      const cid = inputEl.getAttribute("data-ns-trust-range") ?? "";
      const sysVal = Number(inputEl.getAttribute("data-ns-trust-sys") ?? "5");
      const persVal = Number(inputEl.value);
      const effVal = 0.7 * sysVal + 0.3 * persVal;
      const persLbl = container.querySelector(`[data-ns-trust-pers-label="${cid}"]`);
      const effLbl = container.querySelector(`[data-ns-trust-eff-label="${cid}"]`);
      if (persLbl) {
        persLbl.innerHTML = `${escapeHtml(t("chat.ns_personal_score"))}: <b>${persVal.toFixed(1)}</b>`;
      }
      if (effLbl) {
        effLbl.innerHTML = `${escapeHtml(t("chat.ns_effective_score"))}: <b>${effVal.toFixed(2)}/10</b>`;
      }
    });
  });

  container.querySelectorAll("[data-ns-save-trust]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const cid = el.getAttribute("data-ns-save-trust") ?? "";
      const dom = el.getAttribute("data-ns-domain") ?? "";
      const mid = el.getAttribute("data-ns-msg") ?? "";
      const slider = container.querySelector(`[data-ns-trust-range="${cid}"]`) as HTMLInputElement | null;
      const val = slider ? Number(slider.value) : 5.0;
      if (dom) {
        void actions.onNewsSettingsSetTrust?.(mid, cid, dom, val);
      }
    });
  });

  container.querySelectorAll("[data-ns-reset-trust]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const cid = el.getAttribute("data-ns-reset-trust") ?? "";
      const dom = el.getAttribute("data-ns-domain") ?? "";
      const mid = el.getAttribute("data-ns-msg") ?? "";
      if (dom) {
        void actions.onNewsSettingsSetTrust?.(mid, cid, dom, null);
      }
    });
  });

  container.querySelectorAll("[data-ns-sync-feeds]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const cid = el.getAttribute("data-ns-sync-feeds") ?? "";
      const mid = el.getAttribute("data-ns-msg") ?? "";
      if (cid) {
        void actions.onNewsSettingsSyncFeeds?.(mid, cid);
      }
    });
  });

  container.querySelectorAll("[data-ns-submit-feed]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const cid = el.getAttribute("data-ns-submit-feed") ?? "";
      const dom = el.getAttribute("data-ns-domain") ?? "";
      const mid = el.getAttribute("data-ns-msg") ?? "";
      const urlEl = container.querySelector(`[data-ns-feed-url-input="${cid}"]`) as HTMLInputElement | null;
      const titleEl = container.querySelector(`[data-ns-feed-title-input="${cid}"]`) as HTMLInputElement | null;
      const urlVal = (urlEl?.value ?? "").trim();
      const titleVal = (titleEl?.value ?? "").trim();
      if (urlVal) {
        void actions.onNewsSettingsAddFeedUrl?.(mid, cid, urlVal, titleVal || undefined, dom || undefined);
      } else {
        urlEl?.focus();
      }
    });
  });

  container.querySelectorAll("[data-sc-clarify-chip], [data-sc-clarify-skip]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const cid =
        el.getAttribute("data-sc-clarify-chip") ??
        el.getAttribute("data-sc-clarify-skip") ??
        "";
      const mid = el.getAttribute("data-sc-msg") ?? "";
      const val = el.getAttribute("data-sc-choice-val") ?? "";
      const lbl = el.getAttribute("data-sc-choice-lbl") ?? "";
      if (cid && val) {
        actions.onClarifyCardChoice?.(mid, cid, val, lbl || undefined);
      }
    });
  });

  bindChatThreadEvents(container, actions);
}

export function bindChatThreadEvents(
  container: HTMLElement,
  actions: ChatActions,
  opts?: {
    onStateChange?: () => void;
    activeConvId?: string;
    getSources?: () => SourceItem[];
    getMessages?: () => ChatMessage[];
  }
): void {
  const activeConvId = opts?.activeConvId ?? state.activeDetail?.conversation.id ?? "";
  const reRender = () => {
    if (opts?.onStateChange) {
      opts.onStateChange();
    } else {
      renderChatPanel(container, actions);
    }
  };
  const getSources = () => opts?.getSources?.() ?? state.activeDetail?.sources ?? [];
  const getMessages = () => opts?.getMessages?.() ?? state.activeDetail?.messages ?? [];

  bindChatArtifactsEvents(container, {
    onOpenUrlAsTab: (url, title, activate = true) => {
      actions.onOpenUrlAsTab(url, title, activate);
    },
    onSelectTab: (tabId) => {
      actions.onSelectTab?.(tabId);
    },
    onClickCitation: (idx, sid) => {
      actions.onClickCitation(idx, sid);
    },
    onClarifyChoice: (msgId, cardId, choiceVal, choiceLbl) => {
      actions.onClarifyCardChoice?.(msgId, cardId, choiceVal, choiceLbl);
    },
    onSearchAgainShopping: (query) => {
      actions.onSearchAgainShopping?.(query);
    },
    onDismissShopSource: (msgId, artifactId, domain) => {
      actions.onDismissShopSource?.(msgId, artifactId, domain);
    },
    onSaveSourceToNote: (payload) => {
      actions.onSaveSourceToNote?.(payload);
    },
  });

  container.querySelectorAll("[data-citation-idx]").forEach((btn) => {
    const openCitationInNewTab = (el: HTMLElement, activate: boolean): boolean => {
      const srcId = el.getAttribute("data-citation-src") || "";
      const matched =
        getSources().find((s) => s.id === srcId) ??
        findSourceAcrossDetails(srcId) ??
        (srcId && /^https?:\/\//i.test(srcId)
          ? { url: srcId, title: extractDomain(srcId) }
          : null);
      if (matched && /^https?:\/\//i.test(matched.url)) {
        actions.onOpenUrlAsTab(matched.url, matched.title || "", activate);
        return true;
      }
      return false;
    };
    btn.addEventListener("click", (e) => {
      const el = btn as HTMLElement;
      const me = e as MouseEvent;
      if (isNewTabModClick(me) && openCitationInNewTab(el, shouldActivateOnClick(me))) {
        me.preventDefault();
        me.stopPropagation();
        return;
      }
      const idx = Number(el.getAttribute("data-citation-idx"));
      const srcId = el.getAttribute("data-citation-src") || null;
      if (el.classList.contains("flagged") && actions.onFlaggedCitationClick) {
        const msgId = el.closest("[data-msg-id]")?.getAttribute("data-msg-id") ?? undefined;
        actions.onFlaggedCitationClick(`[${idx}?]`, "src", msgId);
      }
      actions.onClickCitation(idx, srcId);
    });
    btn.addEventListener("mousedown", (e) => {
      if ((e as MouseEvent).button === 1) e.preventDefault();
    });
    btn.addEventListener("auxclick", (e) => {
      const me = e as MouseEvent;
      if (me.button !== 1) return;
      me.preventDefault();
      me.stopPropagation();
      openCitationInNewTab(btn as HTMLElement, false);
    });
  });

  container.querySelectorAll("[data-brain-slug]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const slug = el.getAttribute("data-brain-slug") || "";
      const citeLabel = el.getAttribute("data-brain-cite") || "B1";
      if (el.classList.contains("flagged") && actions.onFlaggedCitationClick) {
        const msgId = el.closest("[data-msg-id]")?.getAttribute("data-msg-id") ?? undefined;
        actions.onFlaggedCitationClick(`[${citeLabel}?]`, "brain", msgId);
      }
      if (actions.onClickBrainCitation) {
        actions.onClickBrainCitation(slug, citeLabel);
      }
    });
  });

  container.querySelectorAll("[data-flagged-unsourced]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const msgId = el.closest("[data-msg-id]")?.getAttribute("data-msg-id") ?? undefined;
      actions.onFlaggedCitationClick?.("[unsourced]", "unsourced", msgId);
    });
  });

  container.querySelectorAll("[data-open-tab-url]").forEach((btn) => {
    const getUrlTitle = () => {
      const el = btn as HTMLElement;
      return {
        url: el.getAttribute("data-open-tab-url"),
        title: el.getAttribute("data-open-tab-title") ?? "",
      };
    };
    btn.addEventListener("click", (e) => {
      closeChatLinkPreviewPopover();
      const { url, title } = getUrlTitle();
      if (url) actions.onOpenUrlAsTab(url, title, shouldActivateOnClick(e as MouseEvent));
    });
    btn.addEventListener("mousedown", (e) => {
      if ((e as MouseEvent).button === 1) e.preventDefault();
    });
    btn.addEventListener("auxclick", (e) => {
      const me = e as MouseEvent;
      if (me.button !== 1) return;
      me.preventDefault();
      me.stopPropagation();
      const { url, title } = getUrlTitle();
      if (url) actions.onOpenUrlAsTab(url, title, false);
    });
  });

  container.querySelectorAll("[data-retry-prompt]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (isConvStreaming(activeConvId)) return;
      const el = btn as HTMLElement;
      const prompt = el.getAttribute("data-retry-prompt") ?? "";
      const msgId = el.getAttribute("data-msg-id") ?? undefined;
      const retryImages = activeConvId ? state.lastImagesByConv[activeConvId] : undefined;
      if (prompt || (retryImages && retryImages.length > 0)) {
        if (actions.onRetryMessage) {
          actions.onRetryMessage(prompt, retryImages, msgId);
        } else {
          actions.onSendMessage(prompt, retryImages);
        }
      }
    });
  });

  container.querySelectorAll("[data-rerun-no-pers-prompt]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (isConvStreaming(activeConvId)) return;
      const el = btn as HTMLElement;
      const prompt = el.getAttribute("data-rerun-no-pers-prompt") ?? "";
      const msgId = el.getAttribute("data-msg-id") ?? undefined;
      if (prompt) {
        actions.onRerunNoPersonalization?.(prompt, msgId);
      }
    });
  });

  container.querySelectorAll("[data-use-planck-prompt]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (isConvStreaming(activeConvId)) return;
      const el = btn as HTMLElement;
      const prompt = el.getAttribute("data-use-planck-prompt");
      const msgId = el.getAttribute("data-msg-id") ?? undefined;
      if (!prompt) return;
      if (actions.onUsePlanckInstead) {
        actions.onUsePlanckInstead(prompt, msgId);
      } else {
        actions.onChangeModel("planck3 (web)");
        actions.onSendMessage(prompt);
      }
    });
  });

  container.querySelectorAll("[data-routing-suggest-kind]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (isConvStreaming(activeConvId)) return;
      const el = btn as HTMLElement;
      const kind = (el.getAttribute("data-routing-suggest-kind") ?? "") as
        | "enable_web"
        | "enable_mail"
        | "switch_model";
      const model = el.getAttribute("data-routing-suggest-model") ?? "";
      const prompt = el.getAttribute("data-routing-suggest-prompt") ?? "";
      const msgId = el.getAttribute("data-msg-id") ?? undefined;
      if (!kind || !prompt) return;
      actions.onApplyRoutingSuggestion?.(kind, model, prompt, msgId);
    });
  });

  container.querySelectorAll("[data-open-models-settings]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (actions.onOpenModelsSettings) {
        actions.onOpenModelsSettings();
      }
    });
  });

  container.querySelectorAll("[data-toggle-debug-msg]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const mid = (btn as HTMLElement).getAttribute("data-toggle-debug-msg");
      if (!mid) return;
      state.expandedDebugMessages[mid] = !state.expandedDebugMessages[mid];
      reRender();
    });
  });

  container.querySelectorAll("[data-accept-proposal]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const pid = el.getAttribute("data-accept-proposal") ?? "";
      const mid = el.getAttribute("data-proposal-msg") ?? "";
      if (pid && actions.onAcceptProposal) {
        actions.onAcceptProposal(pid, mid);
      }
    });
  });

  container.querySelectorAll("[data-reject-proposal]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const pid = el.getAttribute("data-reject-proposal") ?? "";
      const mid = el.getAttribute("data-proposal-msg") ?? "";
      if (pid && actions.onRejectProposal) {
        actions.onRejectProposal(pid, mid);
      }
    });
  });

  container
    .querySelector("#chat-compare-these-btn")
    ?.addEventListener("click", () => {
      actions.onRunComparer?.();
    });

  container.querySelectorAll("[data-copy-msg]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const mid = (btn as HTMLElement).getAttribute("data-copy-msg") ?? "";
      const msgObj = getMessages().find((m) => m.id === mid);
      const rawText = (msgObj?.content ?? "").replace(/\[cite:[^\]]+\]/g, "").trim();
      if (!rawText) return;
      void navigator.clipboard?.writeText(rawText).catch(() => {});
      const el = btn as HTMLElement;
      const orig = t("common.copy");
      el.textContent = t("common.copied");
      window.setTimeout(() => {
        if (el.isConnected) el.textContent = orig;
      }, 1500);
    });
  });

  container.querySelectorAll("[data-toggle-msg-more]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const el = btn as HTMLElement;
      const mid = el.getAttribute("data-toggle-msg-more") ?? "";
      if (!mid) return;
      const nextOpen = state.openMsgMoreId !== mid;
      state.openMsgMoreId = nextOpen ? mid : null;
      container.querySelectorAll(".msg-bot.asst").forEach((card) => {
        const isTarget = (card as HTMLElement).getAttribute("data-msg-id") === mid && nextOpen;
        (card as HTMLElement).setAttribute("data-more-open", isTarget ? "true" : "false");
        const menu = card.querySelector("[data-msg-more-menu]");
        const toggle = card.querySelector("[data-toggle-msg-more]");
        menu?.classList.toggle("is-open", isTarget);
        toggle?.setAttribute("aria-expanded", isTarget ? "true" : "false");
      });
    });
  });

  container.querySelectorAll("[data-watch-msg]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.openMsgMoreId = null;
      const mid = (btn as HTMLElement).getAttribute("data-watch-msg") ?? "";
      const msgObj = getMessages().find((m) => m.id === mid);
      if (mid && actions.onWatchAnswer) {
        actions.onWatchAnswer(mid, msgObj?.content ?? "");
      }
    });
  });

  container.querySelectorAll("[data-save-msg-note]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.openMsgMoreId = null;
      const el = btn as HTMLElement;
      const mid = el.getAttribute("data-save-msg-note") ?? "";
      if (mid && actions.onSaveMsgToNote) {
        actions.onSaveMsgToNote(mid);
      }
    });
  });

  container.querySelectorAll("[data-save-msg-skill]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.openMsgMoreId = null;
      const el = btn as HTMLElement;
      const mid = el.getAttribute("data-save-msg-skill") ?? "";
      if (mid && actions.onSaveAsSkill) {
        el.textContent = t("chat.saved_skill_btn");
        actions.onSaveAsSkill({ msgId: mid });
      }
    });
  });

  container.querySelectorAll("[data-save-failure-eval]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.openMsgMoreId = null;
      const el = btn as HTMLElement;
      const mid = el.getAttribute("data-save-failure-eval") ?? "";
      if (mid && actions.onSaveFailureAsEval) {
        el.textContent = t("chat.saving_eval_btn");
        (el as HTMLButtonElement).disabled = true;
        actions.onSaveFailureAsEval(mid);
      }
    });
  });

  container.querySelectorAll("[data-toggle-explain-msg]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const mid = (btn as HTMLElement).getAttribute("data-toggle-explain-msg") ?? "";
      if (!mid) return;
      state.expandedExplainMessages[mid] = !state.expandedExplainMessages[mid];
      reRender();
    });
  });

  container.querySelectorAll("[data-toggle-indepth-msg]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const mid = (btn as HTMLElement).getAttribute("data-toggle-indepth-msg") ?? "";
      if (!mid) return;
      state.expandedInDepthMessages[mid] = !state.expandedInDepthMessages[mid];
      reRender();
    });
  });

  container.querySelectorAll("[data-news-trust-dom]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const mid = el.getAttribute("data-news-trust-msg") ?? "";
      const dom = el.getAttribute("data-news-trust-dom") ?? "";
      const delta = Number(el.getAttribute("data-news-trust-delta") ?? "0");
      if (mid && dom && actions.onNewsTrustDelta) {
        actions.onNewsTrustDelta(mid, dom, delta);
      }
    });
  });

  container.querySelectorAll("[data-news-jump-lane]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const lane = (btn as HTMLElement).getAttribute("data-news-jump-lane") ?? "";
      if (lane && actions.onOpenNewsLane) {
        actions.onOpenNewsLane(lane);
      }
    });
  });

  container.querySelectorAll("[data-open-news-settings]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const tab = (btn as HTMLElement).getAttribute("data-open-news-settings") ?? "chat";
      actions.onOpenNewsSettings?.(tab);
    });
  });

  bindFaviconFallbacks(container);
  container.querySelectorAll("img.preview-card-thumb").forEach((imgEl) => {
    imgEl.addEventListener(
      "error",
      () => {
        imgEl.closest(".preview-card-media")?.remove();
      },
      { once: true }
    );
  });

  ensureGlobalHoverPreviewListeners();
  hoverContainerActions.set(container, actions);
  const alreadyBound = container.getAttribute("data-hover-preview-bound") === "1";
  if (alreadyBound) {
    return;
  }
  container.setAttribute("data-hover-preview-bound", "1");
  const openPlainAnchor = (e: MouseEvent, activate: boolean) => {
    const target = e.target as HTMLElement | null;
    if (target?.closest("[data-open-tab-url]")) return;
    const anchor = target?.closest("a[href]") as HTMLAnchorElement | null;
    if (!anchor) return;
    const rawHref = (anchor.getAttribute("href") ?? "").trim();
    if (!rawHref || rawHref.startsWith("#") || !/^https?:\/\//i.test(anchor.href)) return;
    e.preventDefault();
    e.stopPropagation();
    const label = (anchor.textContent || anchor.title || "").replace(/\s+/g, " ").trim().slice(0, 80);
    const curActions = hoverContainerActions.get(container) ?? actions;
    curActions.onOpenUrlAsTab(anchor.href, label, activate);
  };
  container.addEventListener("mousedown", (e) => {
    if (e.button !== 1) return;
    const anchor = (e.target as HTMLElement | null)?.closest("a[href]") as HTMLAnchorElement | null;
    const rawHref = (anchor?.getAttribute("href") ?? "").trim();
    if (anchor && rawHref && !rawHref.startsWith("#") && /^https?:\/\//i.test(anchor.href)) {
      e.preventDefault();
    }
  });
  container.addEventListener("click", (e) => {
    openPlainAnchor(e, shouldActivateOnClick(e));
  });
  container.addEventListener("auxclick", (e) => {
    if (e.button !== 1) return;
    openPlainAnchor(e, false);
  });
  const findHoverTarget = (rawTarget: EventTarget | null): HTMLElement | null => {
    if (!(rawTarget instanceof HTMLElement)) return null;
    const match = rawTarget.closest(
      ".msg-bot .inline-page-link[data-open-tab-url], .msg-bot button.cite[data-citation-idx], .msg-bot button.cite[data-brain-cite], .msg-bot .msg-text a[href]"
    ) as HTMLElement | null;
    if (!match) return null;
    if (match instanceof HTMLAnchorElement && !/^https?:\/\//i.test(match.href)) {
      return null;
    }
    return match;
  };
  const openHoverForTarget = (trigger: HTMLElement) => {
    const curActions = hoverContainerActions.get(container) ?? actions;
    if (linkPreviewCloseTimer !== null) {
      window.clearTimeout(linkPreviewCloseTimer);
      linkPreviewCloseTimer = null;
    }
    const payload = buildHoverPopoverPayload(trigger);
    if (!payload) return;
    const hoverKey = payload.url
      ? normalizePreviewUrlKey(payload.url)
      : payload.kind === "brain"
        ? `brain:${payload.brainSlug || payload.title}`
        : `cite:${payload.citationIndex}:${payload.sourceId || ""}`;
    if (
      activeHoverTrigger === trigger &&
      activeHoverKey === hoverKey &&
      document.getElementById(LINK_PREVIEW_POPOVER_ID)
    ) {
      return;
    }
    if (linkPreviewOpenTimer !== null) {
      window.clearTimeout(linkPreviewOpenTimer);
    }
    activeHoverTrigger = trigger;
    activeHoverKey = hoverKey;
    linkPreviewOpenTimer = window.setTimeout(() => {
      linkPreviewOpenTimer = null;
      if (activeHoverTrigger !== trigger || !trigger.isConnected) return;
      const latest = buildHoverPopoverPayload(trigger);
      if (!latest) return;
      renderLinkPreviewPopoverDom(trigger, latest, container, curActions);
    }, 120);
  };
  container.addEventListener("mouseover", (e) => {
    const trigger = findHoverTarget(e.target);
    if (!trigger) return;
    const related = e.relatedTarget as Node | null;
    if (related && trigger.contains(related)) return;
    openHoverForTarget(trigger);
  });
  container.addEventListener("mouseout", (e) => {
    const trigger = findHoverTarget(e.target);
    if (!trigger) return;
    const related = e.relatedTarget as Node | null;
    if (related && trigger.contains(related)) return;
    if (activeHoverTrigger === trigger) {
      scheduleCloseLinkPreviewPopover(130);
    }
  });
  container.addEventListener("focusin", (e) => {
    const trigger = findHoverTarget(e.target);
    if (trigger) openHoverForTarget(trigger);
  });
  container.addEventListener("focusout", (e) => {
    const trigger = findHoverTarget(e.target);
    if (!trigger) return;
    if (activeHoverTrigger === trigger) {
      scheduleCloseLinkPreviewPopover(130);
    }
  });

  container.querySelectorAll("[data-toggle-read-sources]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const msgId = (btn as HTMLElement).getAttribute("data-toggle-read-sources") ?? "";
      if (!msgId) return;
      const nextOpen = !state.expandedReadSourcesByMsg[msgId];
      state.expandedReadSourcesByMsg[msgId] = nextOpen;
      const disc = (btn as HTMLElement).closest(".disc");
      if (disc) {
        disc.classList.toggle("is-open", nextOpen);
        (btn as HTMLElement).setAttribute("aria-expanded", nextOpen ? "true" : "false");
      } else {
        reRender();
      }
    });
  });

  container.querySelectorAll("[data-toggle-mail-summary]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const msgId = (btn as HTMLElement).getAttribute("data-toggle-mail-summary") ?? "";
      if (!msgId) return;
      state.expandedMailSummaryCards[msgId] = !state.expandedMailSummaryCards[msgId];
      reRender();
    });
  });

  container.querySelectorAll("[data-toggle-news-stories]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const msgId = (btn as HTMLElement).getAttribute("data-toggle-news-stories") ?? "";
      if (!msgId) return;
      state.expandedNewsStoryLists[msgId] = !state.expandedNewsStoryLists[msgId];
      reRender();
    });
  });

  container.querySelectorAll("[data-chat-show-more-news]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const q = (btn as HTMLElement).getAttribute("data-chat-show-more-news") ?? "";
      actions.onShowMoreInNews?.(q);
    });
  });

  container
    .querySelectorAll<HTMLElement>(".news-chat-stories")
    .forEach((blockEl) => {
      bindNewsStoryCardEvents(blockEl, {
        onOpenSiteUrl: (url, title, activate) => {
          actions.onOpenUrlAsTab(url, title, activate);
        },
        onCompareUrls: actions.onCompareNewsUrls,
        onAskInNewsChat:
          actions.onAskInNewsChat ??
          (async (prompt) => {
            actions.onSendMessage(prompt);
          }),
        onSendPerspectivesTopic: actions.onOpenTopicPerspectives,
        onOpenNewsReader: actions.onOpenNewsReader,
        onRerender: reRender,
        onRefreshShell: reRender,
        onStatusToast: actions.onToast,
        getExtraClusters: () => {
          const clusters: NewsStoryCluster[] = [];
          for (const m of getMessages()) {
            const sh = state.messageResultShape[m.id] ?? m.result_shape;
            if (sh?.kind === "news_stories" && sh.stories) {
              clusters.push(...sh.stories);
            }
          }
          return clusters;
        },
      });
    });

  container.querySelectorAll<HTMLImageElement>(".chat-video-thumb > img").forEach((img) => {
    img.addEventListener(
      "error",
      () => {
        img.style.display = "none";
      },
      { once: true }
    );
  });
}
