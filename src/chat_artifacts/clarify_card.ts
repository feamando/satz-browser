import { t } from "../i18n";
import { escapeHtml, renderArtifactStateHeaderHtml } from "./helpers";
import type { ArtifactRenderContext, ChatArtifact, ClarifyCardArtifactData } from "./types";

export function renderClarifyCardArtifactHtml(
  art: ChatArtifact<ClarifyCardArtifactData>,
  ctx: ArtifactRenderContext
): string {
  const d = art.data ?? ({} as ClarifyCardArtifactData);
  const questions = Array.isArray(d.questions) ? d.questions.slice(0, 2) : [];
  const justShow = String(d.just_show_me_label ?? t("chat.clarify_just_show_me"));

  const qsHtml = questions
    .map((q) => {
      const promptTxt = String(q?.prompt ?? "").trim();
      const chips = Array.isArray(q?.chips) ? q.chips.slice(0, 6) : [];
      const chipsHtml =
        chips.length > 0
          ? `<div class="chips clarify-chips">${chips
              .map((ch) => {
                const lbl = String(ch?.label ?? ch?.value ?? "").trim();
                const val = String(ch?.value ?? lbl).trim();
                if (!lbl) return "";
                return `<button type="button" class="chip" data-sc-clarify-chip="${escapeHtml(art.id)}" data-sc-msg="${escapeHtml(ctx.msgId)}" data-sc-choice-val="${escapeHtml(val)}" data-sc-choice-lbl="${escapeHtml(lbl)}">${escapeHtml(lbl)}</button>`;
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
    <div class="card inset ca-card ca-clarify artifact clarify" data-artifact-id="${escapeHtml(art.id)}" data-artifact-type="clarify_card" data-settings-card-id="${escapeHtml(art.id)}" data-settings-card-msg="${escapeHtml(ctx.msgId)}" data-settings-card-kind="clarify_card">
      ${renderArtifactStateHeaderHtml(art)}
      ${qsHtml ? `<div class="clarify-card-qs">${qsHtml}</div>` : ""}
      <div class="clarify-actions">
        <button type="button" class="btn" data-sc-clarify-skip="${escapeHtml(art.id)}" data-sc-msg="${escapeHtml(ctx.msgId)}" data-sc-choice-val="Just show me" data-sc-choice-lbl="${escapeHtml(justShow)}">${escapeHtml(justShow)}</button>
        <span class="settings-card-note">${escapeHtml(t("chat.clarify_reply_hint"))}</span>
      </div>
    </div>
  `;
}
