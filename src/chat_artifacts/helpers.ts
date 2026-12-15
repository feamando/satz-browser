import { escapeHtml } from "../state";
import { t } from "../i18n";
import type { ChatArtifact, ChatArtifactState } from "./types";

export { escapeHtml };

export function safeHttpUrl(raw?: string | null): string {
  const s = String(raw ?? "").trim();
  if (!s) return "";
  if (/^(?:javascript|data|vbscript):/i.test(s) || /<\s*script/i.test(s)) {
    return "";
  }
  return /^https?:\/\//i.test(s) ? s : "";
}

export function renderNoReferrerImageHtml(
  imageUrl?: string | null,
  altText = "",
  cls = "ca-img"
): string {
  const safe = safeHttpUrl(imageUrl);
  if (!safe) {
    return `<div class="ca-img-placeholder" aria-hidden="true">${escapeHtml(t("chat.art_no_image"))}</div>`;
  }
  return `<img class="${escapeHtml(cls)}" src="${escapeHtml(safe)}" alt="${escapeHtml(altText)}" loading="lazy" referrerpolicy="no-referrer" />`;
}

export function renderArtifactStateHeaderHtml<T = Record<string, unknown>>(art: ChatArtifact<T>): string {
  const st: ChatArtifactState = art.state ?? "done";
  let badgeCls = "badge";
  let badgeTxt = "";
  if (st === "loading") {
    badgeCls = "badge soft";
    badgeTxt = t("chat.art_state_loading");
  } else if (st === "partial") {
    badgeCls = "badge warn";
    badgeTxt = t("chat.art_state_partial");
  } else if (st === "error") {
    badgeCls = "badge danger";
    badgeTxt = t("chat.art_state_error");
  }
  const titleHtml = art.title ? `<b class="ca-title">${escapeHtml(art.title)}</b>` : "";
  const subHtml = art.subtitle ? `<div class="ca-sub">${escapeHtml(art.subtitle)}</div>` : "";
  const warnList = Array.isArray(art.partial_warnings) ? art.partial_warnings.filter(Boolean) : [];
  const warnHtml =
    st === "partial" && warnList.length > 0
      ? `<div class="banner warn">${escapeHtml(t("chat.art_partial_sources", { sources: warnList.join(", ") }))}</div>`
      : "";
  const errHtml =
    st === "error" && art.error
      ? `<div class="banner danger">${escapeHtml(art.error)}</div>`
      : "";

  return `
    ${titleHtml || badgeTxt ? `<div class="card-h art-head">${titleHtml}${badgeTxt ? `<span class="${badgeCls} end">${escapeHtml(badgeTxt)}</span>` : ""}</div>` : ""}
    ${subHtml}
    ${warnHtml}
    ${errHtml}
  `;
}

export function renderArtifactTextFallbackHtml(raw: unknown): string {
  const obj = raw && typeof raw === "object" ? (raw as Record<string, unknown>) : {};
  const title = String(obj.title ?? obj.type ?? t("chat.art_fallback_label")).trim();
  const data = obj.data && typeof obj.data === "object" ? (obj.data as Record<string, unknown>) : {};
  const body = String(data.summary ?? obj.error ?? JSON.stringify(data)).slice(0, 800);
  return `
    <div class="card inset ca-card ca-fallback" data-artifact-type="${escapeHtml(String(obj.type ?? "unknown"))}">
      <div class="card-h">
        <b>${escapeHtml(title)}</b>
        <span class="badge soft end">${escapeHtml(t("chat.art_text_fallback"))}</span>
      </div>
      <div class="ca-sub">${escapeHtml(body)}</div>
    </div>
  `;
}
