import { t } from "../i18n";
import { escapeHtml, renderArtifactStateHeaderHtml, safeHttpUrl } from "./helpers";
import type { ArtifactRenderContext, ChatArtifact, ComparisonTableArtifactData } from "./types";

export function renderComparisonTableArtifactHtml(
  art: ChatArtifact<ComparisonTableArtifactData>,
  _ctx: ArtifactRenderContext
): string {
  const d = art.data ?? ({ columns: [], rows: [] } as ComparisonTableArtifactData);
  const cols = Array.isArray(d.columns) ? d.columns.slice(0, 4) : [];
  const rows = Array.isArray(d.rows) ? d.rows : [];
  const srcs = Array.isArray(d.sources) ? d.sources : [];

  const headerCells = cols
    .map((c) => {
      const yv = [c.year, c.variant].filter(Boolean).join(" ");
      const sub = yv || c.subtitle || "";
      return `<th><div class="ca-cmp-col-name">${escapeHtml(c.name)}</div>${sub ? `<div class="ca-cmp-col-sub">${escapeHtml(sub)}</div>` : ""}</th>`;
    })
    .join("");

  const bodyRows = rows
    .map((r) => {
      const cells = cols
        .map((_c, idx) => {
          const cell = r.cells?.[idx];
          if (!cell) {
            return `<td class="ca-cmp-unknown">${escapeHtml(t("chat.art_unknown"))}</td>`;
          }
          const isUnknown = cell.value.toLowerCase() === "unknown";
          const valLine = isUnknown
            ? `<span class="ca-cmp-unknown-val">${escapeHtml(t("chat.art_unknown"))}</span>`
            : `<span>${escapeHtml(cell.value)}${cell.unit ? ` ${escapeHtml(cell.unit)}` : ""}</span>`;
          const citeHtml =
            !isUnknown && typeof cell.source_index === "number"
              ? `<span class="cite" data-ca-read-cite="${cell.source_index}" title="${escapeHtml(cell.read_at ? t("chat.art_read_at", { date: cell.read_at }) : "")}">[${cell.source_index}]</span>`
              : "";
          const reasonHtml = cell.reason
            ? `<div class="ca-cmp-reason">${escapeHtml(cell.reason)}</div>`
            : "";
          const metaHtml =
            !isUnknown && cell.read_at
              ? `<div class="ca-cmp-meta">${escapeHtml(t("chat.art_read_at", { date: cell.read_at }))}</div>`
              : "";
          return `<td class="${isUnknown ?"ca-cmp-unknown" : ""}">${valLine} ${citeHtml}${reasonHtml}${metaHtml}</td>`;
        })
        .join("");
      return `<tr><th scope="row">${escapeHtml(r.criterion)}</th>${cells}</tr>`;
    })
    .join("");

  const tableHtml =
    cols.length > 0
      ? `<div class="ca-table-wrap tbl-scroll"><table class="ca-cmp-table cmp"><thead><tr><th>${escapeHtml(t("chat.art_criterion"))}</th>${headerCells}</tr></thead><tbody>${bodyRows}</tbody></table></div>`
      : "";

  const srcFooter =
    srcs.length > 0
      ? `<div class="ca-cmp-sources">${srcs
          .map((s) => {
            const url = safeHttpUrl(s.url);
            const label = `[${Number(s.index || 1)}] ${s.domain || s.title}`;
            return url
              ? `<button type="button" class="btn btn--ghost btn--s ca-cmp-src-btn" data-ca-open-url="${escapeHtml(url)}" data-ca-open-title="${escapeHtml(s.title || s.domain)}">${escapeHtml(label)}</button>`
              : `<span class="badge soft">${escapeHtml(label)}</span>`;
          })
          .join("")}</div>`
      : "";

  return `
    <div class="card inset ca-card ca-compare artifact" data-artifact-id="${escapeHtml(art.id)}" data-artifact-type="comparison_table">
      ${renderArtifactStateHeaderHtml(art)}
      ${tableHtml}
      ${srcFooter}
    </div>
  `;
}
