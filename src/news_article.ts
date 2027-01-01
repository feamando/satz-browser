import { t, tCount } from "./i18n";
import { escapeHtml } from "./state";
import type { NewsLane, StoryPerspectivesV2 } from "./types";

const _PERSPECTIVES_TOPIC_RE =
  /^(?:(?:compare|show|open|see|view)\s+)?perspectives\s*(?::|\s+(?:on|about)\b)\s*(.+)$/i;

export function parsePerspectivesTopicPrompt(raw: string): string | null {
  const m = String(raw ?? "").trim().match(_PERSPECTIVES_TOPIC_RE);
  if (!m) return null;
  const topic = m[1].trim().replace(/[?!.]+$/, "").trim();
  return topic || null;
}

export function normalizeRestoredNewsLane(raw: unknown): NewsLane {
  return raw === "tracked" ? "tracked" : "stories";
}

export function normalizeRestoredTabId(tabId: string): string {
  return tabId === "news-lane:perspectives" ? "news-lane:stories" : tabId;
}

export interface ArticleRef {
  id: string;
  n: number;
  title: string;
  domain: string;
  ago: string;
  url?: string;
  article_id?: string;
}

export interface ArticleSection {
  title: string;
  time_label?: string;
  paragraphs: string[];
}

export interface ArticleDoc {
  kind: "article" | "briefing" | "timeline";
  eyebrow?: string;
  headline: string;
  dek?: string;
  status?: "developing" | "settled";
  updated_label?: string;
  lede?: string;
  sections: ArticleSection[];
  disagreements?: string;
  refs: ArticleRef[];
}

export interface ArticleSourceBodyState {
  text?: string;
  loading?: boolean;
  error?: string;
  translated?: boolean;
  lang?: string;
  primaryLang?: string;
}

export interface ArticleRenderOptions {
  eyebrow?: string;
  updated_label?: string;
  metaParts?: string[];
  sourcesExpanded?: boolean;
  expandedSourceIds?: ReadonlySet<string> | readonly string[];
  sourceBodies?: Record<string, ArticleSourceBodyState>;
  rtl?: boolean;
  instanceId?: string;
}

interface RefTracker {
  byId: Map<string, ArticleRef>;
  assignedNumber: Map<string, number>;
  orderedRefs: ArticleRef[];
  droppedCount: number;
  popSeq: number;
  instancePrefix: string;
}

const _RE_REF_MARKER = /\[\[ref:([^\]]+)\]\]/g;
const _RE_BOLD = /\*\*([^*\n]+?)\*\*/g;
const _RE_LEADING_BULLET = /(?:^|\n)\s*[-*]\s+/g;

function esc(value: string): string {
  return escapeHtml(String(value ?? "")).replace(/'/g, "&#39;");
}

function safeRefUrl(raw?: string): string {
  const s = String(raw ?? "").trim();
  if (!s) return "";
  try {
    const parsed = new URL(s);
    if (parsed.protocol === "http:" || parsed.protocol === "https:") {
      return s;
    }
  } catch {
    // ignore invalid URL
  }
  return "";
}

function safeDomToken(raw: string): string {
  const cleaned = String(raw ?? "").replace(/[^a-zA-Z0-9_-]/g, "_");
  return cleaned || "ref";
}

function stripRawBulletsAndDoubleStars(raw: string, stripLeadingBullets: boolean): string {
  let out = String(raw ?? "").replace(/\r\n?/g, "\n");
  if (stripLeadingBullets) {
    out = out.replace(_RE_LEADING_BULLET, (_m, offset: number) => (offset === 0 ? "" : "\n"));
  }
  return out;
}

function formatPlainChunkHtml(chunk: string): string {
  if (!chunk) return "";
  let out = "";
  let last = 0;
  _RE_BOLD.lastIndex = 0;
  let m: RegExpExecArray | null;
  while ((m = _RE_BOLD.exec(chunk)) !== null) {
    if (m.index > last) {
      out += esc(chunk.slice(last, m.index).replace(/\*\*/g, ""));
    }
    const inner = m[1].replace(/\*\*/g, "");
    out += `<strong>${esc(inner)}</strong>`;
    last = m.index + m[0].length;
  }
  if (last < chunk.length) {
    out += esc(chunk.slice(last).replace(/\*\*/g, ""));
  }
  return out;
}

function formatInlinePlain(raw: string): string {
  return formatPlainChunkHtml(stripRawBulletsAndDoubleStars(raw, true));
}

function createRefTrackerFromRefs(
  refs: readonly ArticleRef[] | undefined,
  opts: ArticleRenderOptions
): RefTracker {
  const byId = new Map<string, ArticleRef>();
  for (const r of refs ?? []) {
    if (r && typeof r.id === "string" && r.id.trim()) {
      const id = r.id.trim();
      if (!byId.has(id)) {
        byId.set(id, { ...r, id });
      }
    }
  }
  return {
    byId,
    assignedNumber: new Map<string, number>(),
    orderedRefs: [],
    droppedCount: 0,
    popSeq: 0,
    instancePrefix: safeDomToken(opts.instanceId || "art"),
  };
}

function createRefTracker(doc: ArticleDoc, opts: ArticleRenderOptions): RefTracker {
  return createRefTrackerFromRefs(doc.refs, opts);
}

function resolveRef(tracker: RefTracker, rawId: string): { ref: ArticleRef; n: number } | null {
  const id = String(rawId ?? "").trim();
  const base = tracker.byId.get(id);
  if (!base) {
    tracker.droppedCount += 1;
    return null;
  }
  let n = tracker.assignedNumber.get(id);
  if (n === undefined) {
    n = tracker.orderedRefs.length + 1;
    tracker.assignedNumber.set(id, n);
    tracker.orderedRefs.push({ ...base, n });
  }
  return { ref: base, n };
}

function finalizeOrderedRefsFromList(
  refs: readonly ArticleRef[] | undefined,
  tracker: RefTracker
): ArticleRef[] {
  for (const r of refs ?? []) {
    if (!r || typeof r.id !== "string") continue;
    const id = r.id.trim();
    if (!id || tracker.assignedNumber.has(id)) continue;
    const n = tracker.orderedRefs.length + 1;
    tracker.assignedNumber.set(id, n);
    tracker.orderedRefs.push({ ...r, id, n });
  }
  return tracker.orderedRefs;
}

function finalizeOrderedRefs(doc: ArticleDoc, tracker: RefTracker): ArticleRef[] {
  return finalizeOrderedRefsFromList(doc.refs, tracker);
}

function renderRefChipHtml(resolved: { ref: ArticleRef; n: number }, tracker: RefTracker): string {
  tracker.popSeq += 1;
  const popId = `${tracker.instancePrefix}-pop-${tracker.popSeq}-${safeDomToken(resolved.ref.id)}`;
  const refIdEsc = esc(resolved.ref.id);
  const safeUrl = safeRefUrl(resolved.ref.url);
  const domain = String(resolved.ref.domain || "").trim();
  const ago = String(resolved.ref.ago || "").trim();
  const title = String(resolved.ref.title || domain || resolved.ref.id).trim();
  const metaText = ago && domain ? `${domain} · ${ago}` : domain || ago;

  const readHereBtn = `<button type="button" class="art-ref-act" data-art-read-here="${refIdEsc}" data-art-article-id="${esc(resolved.ref.article_id ?? "")}">${esc(t("news.read_here"))}</button>`;
  const openOrigBtn = `<button type="button" class="art-ref-act" data-art-open-url="${esc(safeUrl)}" data-art-open-title="${esc(title)}"${safeUrl ? "" : " disabled"}>${esc(t("news.open_original"))}</button>`;

  const popHtml = `<span class="art-ref-pop" id="${esc(popId)}" role="tooltip">`
    + (metaText ? `<span class="art-ref-meta">${esc(metaText)}</span>` : "")
    + `<span class="art-ref-title">${esc(title)}</span>`
    + `<span class="art-ref-acts">${readHereBtn}${openOrigBtn}</span>`
    + `</span>`;

  return `<sup class="art-ref"><button type="button" data-art-ref="${refIdEsc}" aria-describedby="${esc(popId)}">${resolved.n}</button>${popHtml}</sup>`;
}

function renderTextWithRefs(raw: string, tracker: RefTracker): string {
  const cleaned = stripRawBulletsAndDoubleStars(raw, true);
  if (!cleaned) return "";
  let out = "";
  let last = 0;
  _RE_REF_MARKER.lastIndex = 0;
  let m: RegExpExecArray | null;
  while ((m = _RE_REF_MARKER.exec(cleaned)) !== null) {
    if (m.index > last) {
      out += formatPlainChunkHtml(cleaned.slice(last, m.index));
    }
    const resolved = resolveRef(tracker, m[1]);
    if (resolved) {
      out += renderRefChipHtml(resolved, tracker);
    }
    last = m.index + m[0].length;
  }
  if (last < cleaned.length) {
    out += formatPlainChunkHtml(cleaned.slice(last));
  }
  return out;
}

function collectSectionRefDomains(raw: string, doc: ArticleDoc): string[] {
  const byId = new Map<string, ArticleRef>();
  for (const r of doc.refs ?? []) {
    if (r?.id) byId.set(r.id.trim(), r);
  }
  const seen = new Set<string>();
  const out: string[] = [];
  _RE_REF_MARKER.lastIndex = 0;
  let m: RegExpExecArray | null;
  while ((m = _RE_REF_MARKER.exec(raw)) !== null) {
    const ref = byId.get(m[1].trim());
    if (ref?.domain && !seen.has(ref.domain)) {
      seen.add(ref.domain);
      out.push(ref.domain);
    }
  }
  return out;
}

function normalizeExpandedIds(input?: ReadonlySet<string> | readonly string[]): Set<string> {
  if (!input) return new Set<string>();
  return input instanceof Set ? new Set(input) : new Set(input);
}

function renderSourceRowBodyHtml(ref: ArticleRef, bodyState?: ArticleSourceBodyState): string {
  if (!bodyState || bodyState.loading) {
    return `<div class="art-source-body">${esc(t("common.loading"))}</div>`;
  }
  if (bodyState.error) {
    return `<div class="art-source-body">${esc(bodyState.error)}</div>`;
  }
  const text = String(bodyState.text ?? "").trim();
  const paragraphs = text
    ? text.split(/\n{2,}/).map((p) => p.trim()).filter(Boolean)
    : [];
  const paragraphsHtml = paragraphs.length > 0
    ? paragraphs.map((p) => `<p>${esc(p)}</p>`).join("")
    : `<p>${esc(t("news.art_no_source_body"))}</p>`;

  const articleId = String(ref.article_id ?? "").trim();
  const canTranslate = Boolean(articleId && bodyState.lang && bodyState.primaryLang && bodyState.lang !== bodyState.primaryLang);
  const translateBtn = canTranslate
    ? `<div class="art-ref-acts"><button type="button" class="art-ref-act" data-news-translate="${esc(articleId)}">${esc(t("news.translate_arrow", { lang: bodyState.lang!.toUpperCase(), target: bodyState.primaryLang!.toUpperCase() }))}</button></div>`
    : "";

  return `<div class="art-source-body">${paragraphsHtml}${translateBtn}</div>`;
}

export function renderArticleRefsHtml(
  refs: readonly ArticleRef[],
  opts: ArticleRenderOptions = {}
): string {
  if (!refs || refs.length === 0) return "";
  const expanded = opts.sourcesExpanded === true;
  const expandedIds = normalizeExpandedIds(opts.expandedSourceIds);
  const listId = `${safeDomToken(opts.instanceId || "art")}-sources`;

  const distinctDomains: string[] = [];
  for (const r of refs) {
    const dom = String(r.domain || "").trim();
    if (dom && !distinctDomains.includes(dom)) {
      distinctDomains.push(dom);
      if (distinctDomains.length === 2) break;
    }
  }
  const countLabel = tCount("news.art_sources_n", refs.length);
  const extraCount = refs.length - distinctDomains.length;
  let domainsSummary = distinctDomains.join(", ");
  if (extraCount > 0 && domainsSummary) {
    domainsSummary = `${domainsSummary}, ${tCount("news.art_more_sources_n", extraCount)}`;
  }
  const toggleText = domainsSummary
    ? t("news.art_sources_line", { countLabel, domains: domainsSummary })
    : countLabel;

  const rowsHtml = refs
    .map((ref, idx) => {
      const idEsc = esc(ref.id);
      const isRowOpen = expandedIds.has(ref.id);
      const safeUrl = safeRefUrl(ref.url);
      const domain = String(ref.domain || "").trim();
      const ago = String(ref.ago || "").trim();
      const title = String(ref.title || domain || ref.id).trim();
      const meta = domain && ago ? `${domain} · ${ago}` : domain || ago;
      const bodyId = `${listId}-body-${safeDomToken(ref.id)}`;
      const readLabel = isRowOpen ? t("news.hide_source_text") : t("news.read_here");

      return `<li class="art-source-row" value="${idx + 1}" data-art-source-id="${idEsc}">`
        + `<div class="art-source-main">`
        + `<span class="art-source-meta">${esc(meta)}</span>`
        + `<span>${esc(title)}</span>`
        + `<span class="art-source-acts">`
        + `<button type="button" class="art-ref-act" data-art-read-here="${idEsc}" data-art-article-id="${esc(ref.article_id ?? "")}" aria-expanded="${isRowOpen ? "true" : "false"}" aria-controls="${esc(bodyId)}">${esc(readLabel)}</button>`
        + `<button type="button" class="art-ref-act" data-art-open-url="${esc(safeUrl)}" data-art-open-title="${esc(title)}"${safeUrl ? "" : " disabled"}>${esc(t("news.open_original"))}</button>`
        + `</span>`
        + `</div>`
        + (isRowOpen ? `<div id="${esc(bodyId)}">${renderSourceRowBodyHtml(ref, opts.sourceBodies?.[ref.id])}</div>` : "")
        + `</li>`;
    })
    .join("");

  return `<div class="art-sources${expanded ? " is-open" : ""}">`
    + `<button type="button" class="art-sources-toggle" data-art-sources-toggle aria-expanded="${expanded ? "true" : "false"}" aria-controls="${esc(listId)}">${esc(toggleText)}</button>`
    + `<ol class="art-sources-list" id="${esc(listId)}"${expanded ? "" : " hidden"}>${rowsHtml}</ol>`
    + `</div>`;
}

export function renderArticleHtml(doc: ArticleDoc, opts: ArticleRenderOptions = {}): string {
  const tracker = createRefTracker(doc, opts);
  const eyebrow = (opts.eyebrow ?? doc.eyebrow ?? "").trim();
  const headline = (doc.headline ?? "").trim();
  const dek = (doc.dek ?? "").trim();
  const updatedLabel = (opts.updated_label ?? doc.updated_label ?? "").trim();
  const ledeHtml = doc.lede?.trim() ? `<p class="art-lede">${renderTextWithRefs(doc.lede.trim(), tracker)}</p>` : "";

  const sectionsHtml = (doc.sections ?? [])
    .map((sec) => {
      const title = (sec.title ?? "").trim();
      const time = (sec.time_label ?? "").trim();
      const paragraphsHtml = (sec.paragraphs ?? [])
        .map((p) => String(p ?? "").trim())
        .filter(Boolean)
        .map((p) => `<p>${renderTextWithRefs(p, tracker)}</p>`)
        .join("");
      if (!title && !paragraphsHtml) return "";
      const headingHtml = title
        ? `<h4>${formatInlinePlain(title)}${time ? ` <time>${esc(time)}</time>` : ""}</h4>`
        : "";
      return `<section class="art-section">${headingHtml}${paragraphsHtml}</section>`;
    })
    .join("");

  const disagreeRaw = (doc.disagreements ?? "").trim();
  const calloutHtml = disagreeRaw
    ? `<div class="art-callout"><h5>${esc(t("news.art_disagree_heading"))}</h5><p>${renderTextWithRefs(disagreeRaw, tracker)}</p></div>`
    : "";

  const bylineParts: string[] = [];
  if (doc.status === "developing") {
    bylineParts.push(`<span class="art-status-live">${esc(t("news.art_developing"))}</span>`);
  } else if (doc.status === "settled") {
    bylineParts.push(`<span class="art-status-settled">${esc(t("news.art_settled"))}</span>`);
  }
  if (updatedLabel) {
    bylineParts.push(`<span>${esc(updatedLabel)}</span>`);
  }
  for (const part of opts.metaParts ?? []) {
    const cleanPart = String(part ?? "").trim();
    if (cleanPart) bylineParts.push(`<span>${esc(cleanPart)}</span>`);
  }
  const bylineHtml = bylineParts.length > 0 ? `<div class="art-byline">${bylineParts.join("")}</div>` : "";

  const orderedRefs = finalizeOrderedRefs(doc, tracker);
  const sourcesHtml = renderArticleRefsHtml(orderedRefs, opts);
  const rtlAttr = opts.rtl ? " art-rtl" : "";

  return `<article class="art${rtlAttr}" data-art-kind="article" data-art-dropped-refs="${tracker.droppedCount}">`
    + (eyebrow ? `<span class="art-eyebrow">${esc(eyebrow)}</span>` : "")
    + (headline ? `<h3 class="art-headline">${formatInlinePlain(headline)}</h3>` : "")
    + (dek ? `<p class="art-dek">${formatInlinePlain(dek)}</p>` : "")
    + bylineHtml
    + ledeHtml
    + sectionsHtml
    + calloutHtml
    + sourcesHtml
    + `</article>`;
}

export function renderBriefingHtml(doc: ArticleDoc, opts: ArticleRenderOptions = {}): string {
  const tracker = createRefTracker(doc, opts);
  const sourceCount = (doc.refs ?? []).length;
  const countLabel = sourceCount > 0 ? tCount("news.art_sources_n", sourceCount) : "";
  const eyebrow = (opts.eyebrow ?? (countLabel ? t("news.art_brief_eyebrow", { countLabel }) : doc.eyebrow ?? "")).trim();
  const headline = (doc.headline ?? "").trim();

  const rows: string[] = [];
  if (doc.lede?.trim()) {
    rows.push(`<div class="art-brief-row"><h5>${esc(t("news.art_brief_lead"))}</h5><p>${renderTextWithRefs(doc.lede.trim(), tracker)}</p></div>`);
  }
  for (const sec of doc.sections ?? []) {
    const title = (sec.title ?? "").trim() || t("news.art_brief_lead");
    const joined = (sec.paragraphs ?? []).map((p) => String(p ?? "").trim()).filter(Boolean).join(" ");
    if (!joined) continue;
    rows.push(`<div class="art-brief-row"><h5>${formatInlinePlain(title)}</h5><p>${renderTextWithRefs(joined, tracker)}</p></div>`);
  }
  if (doc.disagreements?.trim()) {
    rows.push(`<div class="art-brief-row"><h5>${esc(t("news.art_disagree_heading"))}</h5><p>${renderTextWithRefs(doc.disagreements.trim(), tracker)}</p></div>`);
  }

  const orderedRefs = finalizeOrderedRefs(doc, tracker);
  const sourcesHtml = renderArticleRefsHtml(orderedRefs, opts);
  const rtlAttr = opts.rtl ? " art-rtl" : "";

  return `<article class="art art-brief${rtlAttr}" data-art-kind="briefing" data-art-dropped-refs="${tracker.droppedCount}">`
    + (eyebrow ? `<span class="art-eyebrow">${esc(eyebrow)}</span>` : "")
    + (headline ? `<h3 class="art-headline">${formatInlinePlain(headline)}</h3>` : "")
    + rows.join("")
    + sourcesHtml
    + `</article>`;
}

export function renderTimelineHtml(doc: ArticleDoc, opts: ArticleRenderOptions = {}): string {
  const tracker = createRefTracker(doc, opts);
  const eyebrow = (opts.eyebrow ?? t("news.art_timeline_eyebrow")).trim();
  const headline = (doc.headline ?? "").trim();
  const summarySource = (doc.dek || doc.lede || "").trim();
  const summaryHtml = summarySource ? `<p class="art-lede">${renderTextWithRefs(summarySource, tracker)}</p>` : "";

  const tlItems: string[] = [];
  for (const sec of doc.sections ?? []) {
    const joined = (sec.paragraphs ?? []).map((p) => String(p ?? "").trim()).filter(Boolean).join(" ");
    if (!joined) continue;
    const timeLabel = (sec.time_label || doc.updated_label || sec.title || "").trim();
    const rowDomains = collectSectionRefDomains(joined, doc);
    const srcHtml = rowDomains.length > 0 ? `<span class="art-tl-src">${esc(rowDomains.join(" · "))}</span>` : "";
    tlItems.push(`<li><time>${esc(timeLabel)}</time><div><p>${renderTextWithRefs(joined, tracker)}</p>${srcHtml}</div></li>`);
  }
  if (tlItems.length === 0 && doc.lede?.trim() && doc.dek?.trim()) {
    tlItems.push(`<li><time>${esc((doc.updated_label ?? "").trim())}</time><div><p>${renderTextWithRefs(doc.lede.trim(), tracker)}</p></div></li>`);
  }

  const orderedRefs = finalizeOrderedRefs(doc, tracker);
  const sourcesHtml = renderArticleRefsHtml(orderedRefs, opts);
  const rtlAttr = opts.rtl ? " art-rtl" : "";

  return `<article class="art art-timeline${rtlAttr}" data-art-kind="timeline" data-art-dropped-refs="${tracker.droppedCount}">`
    + (eyebrow ? `<span class="art-eyebrow">${esc(eyebrow)}</span>` : "")
    + (headline ? `<h3 class="art-headline">${formatInlinePlain(headline)}</h3>` : "")
    + summaryHtml
    + (tlItems.length > 0 ? `<ol class="art-tl">${tlItems.join("")}</ol>` : "")
    + sourcesHtml
    + `</article>`;
}

function convertNumericBracketsToRefMarkers(line: string, refs: readonly ArticleRef[]): string {
  const preserved: string[] = [];
  const clean = line.replace(/\[\[ref:[^\]]+\]\]/g, (m) => {
    preserved.push(m);
    return `\u0000PRESERVED_REF_${preserved.length - 1}\u0000`;
  });
  const replaced = clean.replace(/(?<!\[)\[(\d+(?:\s*,\s*\d+)*)\](?!\()/g, (_full, inner: string) => {
    const nums = inner
      .split(",")
      .map((s) => Number(s.trim()))
      .filter((n) => Number.isInteger(n) && n >= 1);
    if (nums.length === 0) return "";
    return nums
      .map((num) => {
        const ref = refs[num - 1] ?? refs.find((r) => r.n === num);
        return ref?.id ? `[[ref:${ref.id}]]` : "";
      })
      .join("");
  });
  return replaced.replace(/\u0000PRESERVED_REF_(\d+)\u0000/g, (_m, idx) => preserved[Number(idx)] ?? "");
}

export function markdownToArticleDoc(
  text: string,
  refs: readonly ArticleRef[] = [],
  meta: Partial<ArticleDoc> = {}
): ArticleDoc {
  const normalizedRefs = (refs ?? []).map((r, idx) => ({
    ...r,
    n: r.n > 0 ? r.n : idx + 1,
  }));
  const lines = String(text ?? "").replace(/\r\n?/g, "\n").split("\n");

  let headline = String(meta.headline ?? "").trim();
  const introParagraphs: string[] = [];
  const sections: ArticleSection[] = [];
  const disagreementParagraphs: string[] = [];
  let currentSection: ArticleSection | null = null;
  let inDisagreements = false;
  let proseBuf: string[] = [];

  const flushProse = () => {
    if (proseBuf.length === 0) return;
    const joined = proseBuf.join(" ").trim();
    proseBuf = [];
    if (!joined) return;
    if (inDisagreements) {
      disagreementParagraphs.push(joined);
    } else if (currentSection) {
      currentSection.paragraphs.push(joined);
    } else {
      introParagraphs.push(joined);
    }
  };

  for (const rawLine of lines) {
    const trimmed = rawLine.trim();
    if (!trimmed) {
      flushProse();
      continue;
    }

    const h1 = trimmed.match(/^#\s+(.+)$/);
    if (h1 && !headline && sections.length === 0 && introParagraphs.length === 0 && proseBuf.length === 0) {
      headline = h1[1].trim().replace(/\*\*/g, "");
      continue;
    }

    const heading = trimmed.match(/^#{1,4}\s+(.+)$/);
    if (heading) {
      flushProse();
      const rawTitle = heading[1].trim().replace(/\*\*/g, "");
      if (!meta.disagreements && /^where sources disagree$/i.test(rawTitle)) {
        inDisagreements = true;
        currentSection = null;
      } else {
        inDisagreements = false;
        currentSection = { title: rawTitle, paragraphs: [] };
        sections.push(currentSection);
      }
      continue;
    }

    const bullet = rawLine.match(/^\s*(?:[-*•]|\d+[.)])\s+(.+)$/);
    if (bullet) {
      flushProse();
      const converted = convertNumericBracketsToRefMarkers(bullet[1].trim(), normalizedRefs).trim();
      if (converted) {
        if (inDisagreements) {
          disagreementParagraphs.push(converted);
        } else if (currentSection) {
          currentSection.paragraphs.push(converted);
        } else {
          introParagraphs.push(converted);
        }
      }
      continue;
    }

    proseBuf.push(convertNumericBracketsToRefMarkers(trimmed, normalizedRefs));
  }
  flushProse();

  const cleanedSections = sections.filter((s) => s.paragraphs.length > 0 || s.title.trim().length > 0);
  let lede = meta.lede?.trim();

  if (cleanedSections.length === 0 && introParagraphs.length > 0) {
    cleanedSections.push({ title: "", paragraphs: introParagraphs });
  } else if (introParagraphs.length > 0 && !lede) {
    lede = introParagraphs.join(" ");
  }

  return {
    kind: meta.kind ?? "article",
    eyebrow: meta.eyebrow,
    headline,
    dek: meta.dek,
    status: meta.status,
    updated_label: meta.updated_label,
    lede,
    sections: cleanedSections,
    disagreements: meta.disagreements ?? (disagreementParagraphs.length > 0 ? disagreementParagraphs.join(" ") : undefined),
    refs: normalizedRefs,
  };
}

export function renderPerspectivesSubViewHtml(
  persp: StoryPerspectivesV2,
  opts: ArticleRenderOptions & { includeSources?: boolean } = {}
): string {
  const rtlAttr = opts.rtl ? " art-rtl" : "";
  const tracker = createRefTrackerFromRefs(persp.refs, {
    ...opts,
    instanceId: opts.instanceId || "persp",
  });
  const framings = (persp.framings ?? []).slice(0, 4);
  const srcCount = Math.max(1, Number(persp.source_count || (persp.refs ?? []).length || 1));

  const barSegsHtml = framings
    .map((f, idx) => {
      const slot = Math.min(4, Math.max(1, Number(f.color_slot || idx + 1)));
      const share = Math.max(0, Math.min(100, Math.round(Number(f.share || 0))));
      return `<span class="art-persp-bar-seg art-persp-f${slot}" style="width:${share}%"></span>`;
    })
    .join("");

  const keyItemsHtml = framings
    .map((f, idx) => {
      const slot = Math.min(4, Math.max(1, Number(f.color_slot || idx + 1)));
      const nSrc = Math.max(0, (f.source_ref_ids ?? []).length);
      const countLbl = tCount("news.art_sources_n", nSrc);
      return `<span class="art-persp-key-item art-persp-f${slot}"><i class="art-persp-dot" aria-hidden="true"></i><span>${formatInlinePlain(f.label)}</span><b class="art-persp-count">${esc(countLbl)}</b></span>`;
    })
    .join("");

  const covHtml = framings.length > 0
    ? `<div class="art-persp-cov" aria-label="${esc(t("news.persp_cov_aria"))}">`
      + `<div class="art-persp-bar">${barSegsHtml}</div>`
      + `<div class="art-persp-key">${keyItemsHtml}</div>`
      + `</div>`
    : "";

  const agreedItems = (persp.agreed ?? [])
    .map((item) => String(item ?? "").trim())
    .filter(Boolean)
    .map((item) => `<li>${renderTextWithRefs(item, tracker)}</li>`)
    .join("");
  const agreeHtml = agreedItems
    ? `<div class="art-persp-agree"><h5>${esc(t("news.persp_agreed_heading"))}</h5><ul>${agreedItems}</ul></div>`
    : "";

  const framesHtml = framings
    .map((f, idx) => {
      const slot = Math.min(4, Math.max(1, Number(f.color_slot || idx + 1)));
      const share = Math.max(0, Math.min(100, Math.round(Number(f.share || 0))));
      const shareText = idx === 0
        ? t("news.persp_share_of_cov", { share })
        : t("news.persp_share_pct", { share });
      const sumText = String(f.summary ?? "").trim();
      const summaryHtml = sumText ? `<p>${renderTextWithRefs(sumText, tracker)}</p>` : "";

      const headsItems = (f.headlines ?? [])
        .slice(0, 3)
        .map((hl) => {
          const hlTitle = String(hl.title ?? "").trim();
          if (!hlTitle) return "";
          const domAgo = hl.domain && hl.ago
            ? `${hl.domain} · ${hl.ago}`
            : (hl.domain || hl.ago || "");
          return `<li><q>${formatInlinePlain(hlTitle)}</q>${domAgo ? `<span class="art-persp-dom">${esc(domAgo)}</span>` : ""}</li>`;
        })
        .filter(Boolean)
        .join("");
      const headsHtml = headsItems ? `<ul class="art-persp-heads">${headsItems}</ul>` : "";

      return `<section class="art-persp-frame">`
        + `<h5><span class="art-persp-f${slot}"><i class="art-persp-dot" aria-hidden="true"></i></span><span>${formatInlinePlain(f.label)}</span><span class="art-persp-share">${esc(shareText)}</span></h5>`
        + summaryHtml
        + headsHtml
        + `</section>`;
    })
    .join("");

  const blindRaw = String(persp.blindspot ?? "").trim();
  const blindHtml = blindRaw
    ? `<div class="art-persp-blind"><h5>${esc(t("news.persp_blindspot_heading"))}</h5><p>${formatInlinePlain(blindRaw)}</p></div>`
    : "";

  const orderedRefs = finalizeOrderedRefsFromList(persp.refs, tracker);
  const sourcesHtml = opts.includeSources && orderedRefs.length > 0
    ? renderArticleRefsHtml(orderedRefs, { ...opts, instanceId: opts.instanceId || "persp" })
    : "";

  return `<section class="art-persp${rtlAttr}" data-art-persp-v2="true" data-art-dropped-refs="${tracker.droppedCount}">`
    + `<div class="art-persp-head">`
    + `<span class="art-eyebrow">${esc(t("top.news_perspectives"))}</span>`
    + `<h4>${esc(tCount("news.persp_heading_n", srcCount))}</h4>`
    + `<p class="art-persp-sub">${esc(t("news.persp_subview_sub"))}</p>`
    + `</div>`
    + covHtml
    + agreeHtml
    + framesHtml
    + blindHtml
    + sourcesHtml
    + `</section>`;
}
