import { t } from "../i18n";
import { renderSiteFaviconHtml } from "../favicon";
import { escapeHtml, renderArtifactStateHeaderHtml, safeHttpUrl } from "./helpers";
import type { AnswerSourcesArtifactData, ArtifactRenderContext, ChatArtifact } from "./types";

export function renderAnswerSourcesArtifactHtml(
  art: ChatArtifact<AnswerSourcesArtifactData>,
  _ctx: ArtifactRenderContext
): string {
  const d = art.data ?? ({ summary: "", sources: [] } as AnswerSourcesArtifactData);
  const srcs = Array.isArray(d.sources) ? d.sources.slice(0, 12) : [];
  const unverified = Array.isArray(d.unverified_claims) ? d.unverified_claims.filter(Boolean) : [];

  const summaryHtml = d.summary
    ? `<div class="ca-answer-summary">${escapeHtml(d.summary)}</div>`
    : "";

  const unverifiedHtml =
    unverified.length > 0
      ? `<div class="banner warn">${escapeHtml(t("chat.art_unverified_note", { count: unverified.length }))}</div>`
      : "";

  const stripHtml =
    srcs.length > 0
      ? `<div class="ca-source-strip">${srcs
          .map((s) => {
            const url = safeHttpUrl(s.url);
            const dom = escapeHtml(s.domain || "");
            const title = escapeHtml(s.title || s.domain || url);
            const rel = s.relevance ? `<div class="ca-source-rel">${escapeHtml(s.relevance)}</div>` : "";
            const readBadge = s.was_read
              ? `<span class="badge soft">${escapeHtml(t("chat.art_read_badge"))}</span>`
              : "";
            const openBtn = url
              ? `<button type="button" class="btn btn--ghost btn--s" data-ca-open-url="${escapeHtml(url)}" data-ca-open-title="${title}">${escapeHtml(t("mail.open_tab"))}</button>`
              : "";
            const readBtn = `<button type="button" class="btn btn--ghost btn--s" data-ca-read-cite="${Number(s.index || 1)}" data-ca-source-id="${escapeHtml(s.source_id || "")}" data-ca-open-url="${escapeHtml(url)}" data-ca-open-title="${title}">${escapeHtml(t("chat.art_read_btn"))}</button>`;
            const quoteText = escapeHtml(s.relevance || s.title || s.domain || url);
            const saveNoteBtn = `<button type="button" class="btn btn--ghost btn--s" data-ca-save-note="1" data-ca-open-url="${escapeHtml(url)}" data-ca-open-title="${title}" data-ca-note-quote="${quoteText}">${escapeHtml(t("chat.art_save_note_btn"))}</button>`;
            return `
              <div class="ca-source-row src-row">
                <div class="ca-source-head">
                  <span class="preview-card-idx">${Number(s.index || 1)}</span>
                  ${renderSiteFaviconHtml(url || s.domain, safeHttpUrl(s.favicon_url) || undefined, "globe")}
                  <span class="ca-source-dom">${dom}</span>
                  ${readBadge}
                  <div class="ca-source-btns end">${openBtn}${readBtn}${saveNoteBtn}</div>
                </div>
                <div class="ca-source-title" title="${title}">${title}</div>
                ${rel}
              </div>
            `;
          })
          .join("")}</div>`
      : "";

  return `
    <div class="card inset ca-card ca-answer artifact" data-artifact-id="${escapeHtml(art.id)}" data-artifact-type="answer_sources">
      ${renderArtifactStateHeaderHtml(art)}
      ${summaryHtml}
      ${unverifiedHtml}
      ${stripHtml}
    </div>
  `;
}
