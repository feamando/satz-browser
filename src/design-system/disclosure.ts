import { escapeHtml } from "../state";
import { icon } from "./icons";

export interface DisclosureOptions {
  open: boolean;
  title: string;
  subtitle?: string;
  count?: number | string;
  triggerAttrs: string;
  bodyHtml: string;
  headerActionsHtml?: string;
  extraClass?: string;
  containerAttrs?: string;
  triggerClass?: string;
}

/**
 * Renders the unified v2 disclosure / accordion container for sources, references, and settings.
 */
export function renderDisclosureHtml(opts: DisclosureOptions): string {
  const cls = ["disc", opts.open ? "is-open" : "", opts.extraClass ?? ""]
    .filter(Boolean)
    .join(" ");
  const triggerCls = ["disc-trigger", opts.triggerClass ?? ""]
    .filter(Boolean)
    .join(" ");
  const countHtml =
    opts.count !== undefined && opts.count !== ""
      ? `<span class="ct">${escapeHtml(String(opts.count))}</span>`
      : "";
  const subHtml = opts.subtitle
    ? `<span class="sub">${escapeHtml(opts.subtitle)}</span>`
    : "";
  const triggerHtml = `<button type="button" class="${triggerCls}" ${opts.triggerAttrs} aria-expanded="${opts.open ? "true" : "false"}">
    <span class="disc-title">${escapeHtml(opts.title)}</span>
    ${countHtml}
    ${subHtml}
    <span class="chev" aria-hidden="true">${icon("chev", "ico-sm")}</span>
  </button>`;
  const headHtml = opts.headerActionsHtml
    ? `<div class="disc-head">${triggerHtml}${opts.headerActionsHtml}</div>`
    : triggerHtml;
  return `<div class="${cls}"${opts.containerAttrs ? ` ${opts.containerAttrs}` : ""}>
    ${headHtml}
    <div class="disc-body">
      <div class="disc-inner">
        <div class="disc-list">${opts.bodyHtml}</div>
      </div>
    </div>
  </div>`;
}
