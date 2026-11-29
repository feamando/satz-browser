import {
  openExternalMailtoViaTauri,
  sidecarConfirmMailSend,
  sidecarFetchTelemetryBugContext,
  sidecarPrepareMailSend,
  sidecarUndoMailSend,
} from "./api";
import { icon } from "./design-system/icons";
import { t, tCount } from "./i18n";
import { escapeHtml, state } from "./state";
import { scheduleWebviewLayoutSync } from "./tabs";
import {
  assembleCompleteExternalEmailText,
  assembleFeedbackEmailBody,
  assembleTelemetryPreviewText,
  buildFeedbackEmailSubject,
  buildSafeMailtoUri,
  buildWebmailComposeUrl,
  getActiveHttpTabDomain,
  getClientBreadcrumbs,
  recordClientTelemetry,
  resolveFeedbackRecipient,
} from "./telemetry_client";
import type { FeedbackKind } from "./types";

export interface FeedbackModalActions {
  onChanged: () => void;
  onClose: () => void;
  onToast?: (msg: string, tone?: "info" | "danger") => void;
  onOpenProfileUnlock?: () => void;
  onOpenMailSettings?: () => void;
  onOpenWebmailTab?: (url: string, title: string) => Promise<void> | void;
  onSaveReportTxt?: (filename: string, content: string) => Promise<void> | void;
}

async function copyTextToClipboard(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // Fallback below
  }
  try {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "true");
    ta.className = "sr-only-copy";
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    ta.remove();
    return ok;
  } catch {
    return false;
  }
}

export function openFeedbackModal(
  opts?: {
    kind?: FeedbackKind;
    subject?: string;
    description?: string;
    includeTelemetry?: boolean;
    openExternal?: boolean;
  },
  onLoaded?: () => void
): void {
  const draft = state.feedbackDraft;
  if (opts?.kind) {
    draft.kind = opts.kind;
    if (opts.includeTelemetry === undefined) {
      draft.includeTelemetry = opts.kind === "bug";
    }
  }
  if (opts?.includeTelemetry !== undefined) {
    draft.includeTelemetry = opts.includeTelemetry;
  }
  if (opts?.subject !== undefined) {
    draft.subject = opts.subject;
  }
  if (opts?.description !== undefined) {
    draft.description = opts.description;
  }
  if (opts?.openExternal !== undefined) {
    draft.externalPanelOpen = opts.openExternal;
  }

  draft.confirmOutboxId = undefined;
  draft.confirmToken = undefined;
  draft.confirmLine = undefined;
  draft.statusMsg = "";
  draft.statusTone = "info";
  draft.telemetryLoading = state.sidecar.online;

  if (!draft.selectedAccountId && state.mailAccounts.length > 0) {
    draft.selectedAccountId = state.mailAccounts[0].id;
  }

  state.telemetryOpen = false;
  state.profileMenuOpen = false;
  state.showErrorLog = false;
  state.feedbackModalOpen = true;
  recordClientTelemetry("feedback", "open_modal", {
    metrics: { kind: draft.kind, has_mail: state.mailAccounts.length > 0 },
  });
  scheduleWebviewLayoutSync();

  if (state.sidecar.online) {
    void sidecarFetchTelemetryBugContext(30, 40).then((ctx) => {
      if (ctx && ctx.ok) {
        draft.telemetryContext = ctx;
      }
      draft.telemetryLoading = false;
      if (state.feedbackModalOpen) {
        onLoaded?.();
      }
    });
  } else {
    draft.telemetryLoading = false;
  }
}

export function closeFeedbackModal(): void {
  if (!state.feedbackModalOpen) return;
  state.feedbackModalOpen = false;
  scheduleWebviewLayoutSync();
}

export function renderFeedbackModalOverlay(actions: FeedbackModalActions): void {
  let overlay = document.getElementById("feedback-modal-overlay");
  if (!state.feedbackModalOpen) {
    if (overlay) {
      overlay.remove();
    }
    return;
  }

  const prevDetailsOpen = Boolean(
    (overlay?.querySelector("#feedback-tel-preview-details") as HTMLDetailsElement | null)?.open
  );

  if (!overlay) {
    overlay = document.createElement("div");
    overlay.id = "feedback-modal-overlay";
    overlay.className = "modal-backdrop compose-backdrop";
    document.body.appendChild(overlay);
  } else {
    overlay.className = "modal-backdrop compose-backdrop";
  }

  const draft = state.feedbackDraft;
  const recipient = resolveFeedbackRecipient(draft.telemetryContext);
  const isUnlocked = Boolean(
    state.knowledge.profile?.unlocked && state.knowledge.profile?.active_profile
  );
  const accounts = state.mailAccounts ?? [];
  const hasSatzMail = isUnlocked && accounts.length > 0;
  if (!draft.selectedAccountId && accounts.length > 0) {
    draft.selectedAccountId = accounts[0].id;
  }
  const activeDomain = getActiveHttpTabDomain();

  const fullSubject = buildFeedbackEmailSubject(draft.kind, draft.subject);
  const fullBody = assembleFeedbackEmailBody(draft, { activeTabDomain: activeDomain });
  const completeExternalText = assembleCompleteExternalEmailText(
    recipient,
    fullSubject,
    fullBody
  );
  const telPreviewText = assembleTelemetryPreviewText(draft, {
    activeTabDomain: activeDomain,
  });

  const sidecarEventCt =
    draft.telemetryContext?.timeline_count ??
    getClientBreadcrumbs().length;
  const sidecarErrCt =
    (draft.telemetryContext?.error_count ?? 0) + state.uiErrors.length;

  const descPlaceholder =
    draft.kind === "bug"
      ? t("feedback.desc_ph_bug")
      : draft.kind === "feature"
        ? t("feedback.desc_ph_feature")
        : t("feedback.desc_ph_support");

  const subjectPlaceholder =
    draft.kind === "bug"
      ? t("feedback.subject_ph_bug")
      : draft.kind === "feature"
        ? t("feedback.subject_ph_feature")
        : t("feedback.subject_ph_support");

  const accountPickerHtml =
    hasSatzMail && accounts.length > 1
      ? `<select id="feedback-from-account" class="select feedback-from-select" aria-label="${escapeHtml(t("feedback.from_account_aria"))}">
          ${accounts
            .map(
              (a) =>
                `<option value="${escapeHtml(a.id)}" ${draft.selectedAccountId === a.id ? "selected" : ""}>${escapeHtml(a.label ? `${a.label} (${a.email})` : a.email)}</option>`
            )
            .join("")}
        </select>`
      : hasSatzMail && accounts.length === 1
        ? `<span class="pill">${escapeHtml(t("feedback.from_badge", { email: accounts[0].email }))}</span>`
        : "";

  const satzMailHintHtml = hasSatzMail
    ? ""
    : !isUnlocked
      ? `<div class="feedback-mail-hint">
           <span class="muted">${escapeHtml(t("feedback.satz_locked_hint"))}</span>
           ${
             actions.onOpenProfileUnlock
               ? `<button id="feedback-unlock-btn" type="button" class="btn-text pri">${escapeHtml(t("rail.unlock_profile"))}</button>`
               : ""
           }
         </div>`
      : `<div class="feedback-mail-hint">
           <span class="muted">${escapeHtml(t("feedback.satz_nomail_hint"))}</span>
           ${
             actions.onOpenMailSettings
               ? `<button id="feedback-setup-mail-btn" type="button" class="btn-text pri">${escapeHtml(t("feedback.setup_mail_btn"))}</button>`
               : ""
           }
         </div>`;

  const confirmGateHtml =
    draft.confirmOutboxId && draft.confirmToken
      ? `<div class="draft feedback-confirm-box">
           <div><b>${escapeHtml(t("mail.confirm_send_heading"))}</b></div>
           <div class="gate">${escapeHtml(draft.confirmLine ?? "")}</div>
           <div class="acts">
             <button id="feedback-confirm-send-btn" type="button" class="btn primary">${escapeHtml(t("mail.confirm_send_btn"))}</button>
             <button id="feedback-cancel-send-btn" type="button" class="btn">${escapeHtml(t("common.cancel"))}</button>
           </div>
         </div>`
      : "";

  const undoBannerHtml = draft.queuedOutboxId
    ? `<div class="banner">
         ${icon("mail", "ico-sm")}
         <span>${escapeHtml(t("mail.status_sending_10s"))}</span>
         <button id="feedback-undo-send-btn" type="button" class="btn">${escapeHtml(t("mail.undo_send_btn"))}</button>
       </div>`
    : "";

  const externalPanelHtml = draft.externalPanelOpen
    ? `<div class="card inset feedback-external-panel">
         <div class="card-h">
           <b>${escapeHtml(t("feedback.ext_panel_title"))}</b>
           <span class="end muted">${escapeHtml(t("feedback.ext_panel_sub"))}</span>
         </div>
         <div class="feedback-ext-actions">
           <button id="feedback-open-mailto-btn" type="button" class="btn primary">
             ${icon("external", "ico-sm")}
             <span>${escapeHtml(t("feedback.ext_mailto_btn"))}</span>
           </button>
           <button id="feedback-copy-full-btn" type="button" class="btn">
             <span>${escapeHtml(t("feedback.ext_copy_all_btn"))}</span>
           </button>
           <button id="feedback-open-gmail-btn" type="button" class="btn">
             <span>${escapeHtml(t("feedback.ext_gmail_btn"))}</span>
           </button>
           <button id="feedback-open-outlook-btn" type="button" class="btn">
             <span>${escapeHtml(t("feedback.ext_outlook_btn"))}</span>
           </button>
           <button id="feedback-save-txt-btn" type="button" class="btn">
             <span>${escapeHtml(t("feedback.ext_save_txt_btn"))}</span>
           </button>
         </div>
         <label class="label" for="feedback-full-email-preview">${escapeHtml(t("feedback.ext_preview_label"))}</label>
         <textarea
           id="feedback-full-email-preview"
           class="textarea mono feedback-full-preview"
           rows="8"
           readonly
           spellcheck="false"
         >${escapeHtml(completeExternalText)}</textarea>
       </div>`
    : "";

  overlay.innerHTML = `
    <div class="card glass feedback-modal" role="dialog" aria-modal="true" aria-label="${escapeHtml(t("feedback.modal_title"))}">
      <div class="card-h">
        ${icon("feedback", "ico-sm")}
        <b>${escapeHtml(t("feedback.modal_title"))}</b>
        <span class="pill feedback-to-pill" title="${escapeHtml(recipient)}">
          <span>${escapeHtml(t("feedback.to_label"))}</span>
          <strong>${escapeHtml(recipient)}</strong>
        </span>
        <button id="feedback-close-btn" type="button" class="icon-btn end" title="${escapeHtml(t("common.close"))}" aria-label="${escapeHtml(t("common.close"))}">
          ${icon("x", "ico-sm")}
        </button>
      </div>

      <div class="feedback-type-row">
        <div class="seg" role="group" aria-label="${escapeHtml(t("feedback.type_aria"))}">
          <button type="button" data-feedback-kind="bug" aria-pressed="${draft.kind === "bug"}">${escapeHtml(t("feedback.kind_bug"))}</button>
          <button type="button" data-feedback-kind="feature" aria-pressed="${draft.kind === "feature"}">${escapeHtml(t("feedback.kind_feature"))}</button>
          <button type="button" data-feedback-kind="support" aria-pressed="${draft.kind === "support"}">${escapeHtml(t("feedback.kind_support"))}</button>
        </div>
        <span class="muted feedback-subj-preview truncate" title="${escapeHtml(fullSubject)}">${escapeHtml(fullSubject)}</span>
      </div>

      <div class="section">
        <input
          id="feedback-subject-input"
          class="input"
          type="text"
          value="${escapeHtml(draft.subject)}"
          placeholder="${escapeHtml(subjectPlaceholder)}"
        />
        <textarea
          id="feedback-description-input"
          class="textarea feedback-desc-textarea"
          rows="5"
          placeholder="${escapeHtml(descPlaceholder)}"
        >${escapeHtml(draft.description)}</textarea>
      </div>

      <div class="feedback-options-col">
        <label class="kb-tel-toggle">
          <input id="feedback-include-tel" type="checkbox" ${draft.includeTelemetry ? "checked" : ""} />
          <span>${escapeHtml(t("feedback.include_tel_label"))}</span>
          <span class="badge soft">${escapeHtml(tCount("feedback.tel_badge", sidecarEventCt, { errors: sidecarErrCt }))}</span>
        </label>
        ${
          activeDomain
            ? `<label class="kb-tel-toggle">
                 <input id="feedback-include-domain" type="checkbox" ${draft.includeCurrentDomain ? "checked" : ""} />
                 <span>${escapeHtml(t("feedback.include_domain_label", { domain: activeDomain }))}</span>
               </label>`
            : ""
        }
        ${
          draft.includeTelemetry
            ? `<details id="feedback-tel-preview-details" class="feedback-tel-details" ${prevDetailsOpen ? "open" : ""}>
                 <summary class="btn-text">${escapeHtml(draft.telemetryLoading ? t("feedback.tel_loading") : t("feedback.tel_preview_toggle"))}</summary>
                 <pre class="feedback-tel-pre mono">${escapeHtml(telPreviewText)}</pre>
               </details>`
            : ""
        }
      </div>

      ${
        draft.statusMsg
          ? `<div class="banner ${draft.statusTone === "danger" ? "danger" : ""}">${escapeHtml(draft.statusMsg)}</div>`
          : ""
      }
      ${confirmGateHtml}
      ${undoBannerHtml}

      <div class="feedback-footer">
        <div class="feedback-footer-primary">
          ${accountPickerHtml}
          <button
            id="feedback-send-satz-btn"
            type="button"
            class="btn ${hasSatzMail ? "primary" : ""}"
            ${!hasSatzMail || draft.sending || Boolean(draft.queuedOutboxId) ? "disabled" : ""}
          >
            ${icon("mail", "ico-sm")}
            <span>${escapeHtml(draft.sending ? t("feedback.preparing_send") : t("feedback.send_satz_btn"))}</span>
          </button>
          <button
            id="feedback-send-other-btn"
            type="button"
            class="btn ${!hasSatzMail ? "primary" : ""}"
            aria-expanded="${draft.externalPanelOpen ? "true" : "false"}"
          >
            ${icon("external", "ico-sm")}
            <span>${escapeHtml(t("feedback.send_other_btn"))}</span>
          </button>
        </div>
        ${satzMailHintHtml}
      </div>

      ${externalPanelHtml}
    </div>
  `;

  overlay.onclick = (e) => {
    if (e.target === overlay) {
      closeFeedbackModal();
      actions.onClose();
    }
  };

  const subjInput = overlay.querySelector("#feedback-subject-input") as HTMLInputElement | null;
  const descInput = overlay.querySelector("#feedback-description-input") as HTMLTextAreaElement | null;
  const syncTextInputs = () => {
    if (subjInput) draft.subject = subjInput.value;
    if (descInput) draft.description = descInput.value;
    const prevEl = overlay?.querySelector(".feedback-subj-preview") as HTMLElement | null;
    if (prevEl) {
      const nextSubj = buildFeedbackEmailSubject(draft.kind, draft.subject);
      prevEl.textContent = nextSubj;
      prevEl.setAttribute("title", nextSubj);
    }
    const extPreview = overlay?.querySelector("#feedback-full-email-preview") as HTMLTextAreaElement | null;
    if (extPreview) {
      const nextSubj = buildFeedbackEmailSubject(draft.kind, draft.subject);
      const nextBody = assembleFeedbackEmailBody(draft, { activeTabDomain: activeDomain });
      extPreview.value = assembleCompleteExternalEmailText(recipient, nextSubj, nextBody);
    }
  };

  subjInput?.addEventListener("input", syncTextInputs);
  descInput?.addEventListener("input", syncTextInputs);

  overlay.querySelector("#feedback-close-btn")?.addEventListener("click", () => {
    syncTextInputs();
    closeFeedbackModal();
    actions.onClose();
  });

  overlay.querySelectorAll("[data-feedback-kind]").forEach((btn) => {
    btn.addEventListener("click", () => {
      syncTextInputs();
      const nextKind = (btn as HTMLElement).getAttribute("data-feedback-kind") as FeedbackKind | null;
      if (!nextKind || nextKind === draft.kind) return;
      draft.kind = nextKind;
      draft.includeTelemetry = nextKind === "bug";
      draft.confirmOutboxId = undefined;
      draft.confirmToken = undefined;
      draft.confirmLine = undefined;
      draft.statusMsg = "";
      renderFeedbackModalOverlay(actions);
    });
  });

  overlay.querySelector("#feedback-include-tel")?.addEventListener("change", (ev) => {
    syncTextInputs();
    draft.includeTelemetry = (ev.currentTarget as HTMLInputElement).checked;
    renderFeedbackModalOverlay(actions);
  });

  overlay.querySelector("#feedback-include-domain")?.addEventListener("change", (ev) => {
    syncTextInputs();
    draft.includeCurrentDomain = (ev.currentTarget as HTMLInputElement).checked;
    renderFeedbackModalOverlay(actions);
  });

  overlay.querySelector("#feedback-from-account")?.addEventListener("change", (ev) => {
    draft.selectedAccountId = (ev.currentTarget as HTMLSelectElement).value;
  });

  overlay.querySelector("#feedback-unlock-btn")?.addEventListener("click", () => {
    syncTextInputs();
    closeFeedbackModal();
    actions.onOpenProfileUnlock?.();
  });

  overlay.querySelector("#feedback-setup-mail-btn")?.addEventListener("click", () => {
    syncTextInputs();
    closeFeedbackModal();
    actions.onOpenMailSettings?.();
  });

  const handlePrepareSatzSend = async () => {
    syncTextInputs();
    if (!hasSatzMail || draft.sending) return;
    if (!draft.description.trim() && !draft.subject.trim()) {
      draft.statusMsg = t("feedback.err_empty_message");
      draft.statusTone = "danger";
      renderFeedbackModalOverlay(actions);
      return;
    }
    draft.sending = true;
    draft.statusMsg = "";
    draft.statusTone = "info";
    renderFeedbackModalOverlay(actions);

    const acctId = draft.selectedAccountId || accounts[0]?.id || "";
    const curSubj = buildFeedbackEmailSubject(draft.kind, draft.subject);
    const curBody = assembleFeedbackEmailBody(draft, { activeTabDomain: activeDomain });
    try {
      const res = await sidecarPrepareMailSend({
        account_id: acctId,
        to: recipient,
        subject: curSubj,
        body: curBody,
      });
      if (res.ok && res.outbox_id && res.confirm_token) {
        draft.confirmOutboxId = res.outbox_id;
        draft.confirmToken = res.confirm_token;
        draft.confirmLine = res.confirm_line;
        draft.statusMsg = "";
      } else {
        draft.statusMsg = t("mail.err_send_prepare", {
          error: res.error ?? t("mail.err_failed"),
        });
        draft.statusTone = "danger";
      }
    } finally {
      draft.sending = false;
      renderFeedbackModalOverlay(actions);
    }
  };

  overlay.querySelector("#feedback-send-satz-btn")?.addEventListener("click", () => {
    void handlePrepareSatzSend();
  });

  overlay.querySelector("#feedback-confirm-send-btn")?.addEventListener("click", async () => {
    if (!draft.confirmOutboxId || !draft.confirmToken) return;
    const outboxId = draft.confirmOutboxId;
    const tok = draft.confirmToken;
    draft.confirmOutboxId = undefined;
    draft.confirmToken = undefined;
    draft.confirmLine = undefined;
    const res = await sidecarConfirmMailSend(outboxId, tok);
    if (res.ok) {
      draft.queuedOutboxId = outboxId;
      draft.statusMsg = t("feedback.sent_queued_ok");
      draft.statusTone = "info";
      recordClientTelemetry("feedback", "send_with_satz", {
        metrics: { kind: draft.kind, include_telemetry: draft.includeTelemetry },
      });
      actions.onToast?.(t("feedback.sent_queued_ok"));
    } else {
      draft.statusMsg = t("mail.err_send_rejected", {
        error: res.error ?? t("mail.err_failed"),
      });
      draft.statusTone = "danger";
    }
    renderFeedbackModalOverlay(actions);
  });

  overlay.querySelector("#feedback-cancel-send-btn")?.addEventListener("click", () => {
    draft.confirmOutboxId = undefined;
    draft.confirmToken = undefined;
    draft.confirmLine = undefined;
    draft.statusMsg = t("mail.status_send_cancelled");
    draft.statusTone = "info";
    renderFeedbackModalOverlay(actions);
  });

  overlay.querySelector("#feedback-undo-send-btn")?.addEventListener("click", async () => {
    if (!draft.queuedOutboxId) return;
    const res = await sidecarUndoMailSend(draft.queuedOutboxId);
    if (res.ok) {
      draft.queuedOutboxId = undefined;
      draft.statusMsg = t("mail.status_send_undone");
      draft.statusTone = "info";
    } else {
      draft.statusMsg = t("mail.err_undo_failed", {
        error: res.error ?? t("mail.err_already_sent"),
      });
      draft.statusTone = "danger";
    }
    renderFeedbackModalOverlay(actions);
  });

  overlay.querySelector("#feedback-send-other-btn")?.addEventListener("click", () => {
    syncTextInputs();
    draft.externalPanelOpen = !draft.externalPanelOpen;
    if (draft.externalPanelOpen) {
      recordClientTelemetry("feedback", "open_external_panel", {
        metrics: { kind: draft.kind, include_telemetry: draft.includeTelemetry },
      });
    }
    renderFeedbackModalOverlay(actions);
  });

  overlay.querySelector("#feedback-copy-full-btn")?.addEventListener("click", async () => {
    syncTextInputs();
    const curSubj = buildFeedbackEmailSubject(draft.kind, draft.subject);
    const curBody = assembleFeedbackEmailBody(draft, { activeTabDomain: activeDomain });
    const fullText = assembleCompleteExternalEmailText(recipient, curSubj, curBody);
    const copied = await copyTextToClipboard(fullText);
    const msg = copied ? t("feedback.copied_all_ok") : t("feedback.copy_failed");
    draft.statusMsg = msg;
    draft.statusTone = copied ? "info" : "danger";
    actions.onToast?.(msg, draft.statusTone);
    renderFeedbackModalOverlay(actions);
  });

  overlay.querySelector("#feedback-open-mailto-btn")?.addEventListener("click", async () => {
    syncTextInputs();
    const curSubj = buildFeedbackEmailSubject(draft.kind, draft.subject);
    const curBody = assembleFeedbackEmailBody(draft, { activeTabDomain: activeDomain });
    const pasteHint = t("feedback.clipboard_paste_body_hint");
    const { uri, truncated } = buildSafeMailtoUri(recipient, curSubj, curBody, pasteHint);
    if (truncated) {
      await copyTextToClipboard(curBody);
    }
    const res = await openExternalMailtoViaTauri(uri);
    if (res.available && !res.ok) {
      await copyTextToClipboard(assembleCompleteExternalEmailText(recipient, curSubj, curBody));
      draft.statusMsg = t("feedback.mailto_failed_copied", {
        error: res.error ?? "no handler",
      });
      draft.statusTone = "danger";
      actions.onToast?.(draft.statusMsg, "danger");
      renderFeedbackModalOverlay(actions);
      return;
    }
    if (!res.available) {
      window.location.href = uri;
    }
    recordClientTelemetry("feedback", "open_mailto", {
      metrics: { kind: draft.kind, truncated },
    });
    draft.statusMsg = truncated
      ? t("feedback.mailto_opened_copied")
      : t("feedback.mailto_opened");
    draft.statusTone = "info";
    actions.onToast?.(draft.statusMsg);
    renderFeedbackModalOverlay(actions);
  });

  const openWebmailProvider = async (provider: "gmail" | "outlook") => {
    syncTextInputs();
    const curSubj = buildFeedbackEmailSubject(draft.kind, draft.subject);
    const curBody = assembleFeedbackEmailBody(draft, { activeTabDomain: activeDomain });
    const pasteHint = t("feedback.clipboard_paste_body_hint");
    const { url, truncated } = buildWebmailComposeUrl(
      provider,
      recipient,
      curSubj,
      curBody,
      pasteHint
    );
    await copyTextToClipboard(curBody);
    recordClientTelemetry("feedback", `open_webmail_${provider}`, {
      metrics: { kind: draft.kind, truncated },
    });
    actions.onToast?.(
      truncated ? t("feedback.webmail_copied_toast") : t("feedback.webmail_opened_toast")
    );
    closeFeedbackModal();
    await actions.onOpenWebmailTab?.(
      url,
      provider === "gmail" ? "Gmail Compose" : "Outlook Compose"
    );
  };

  overlay.querySelector("#feedback-open-gmail-btn")?.addEventListener("click", () => {
    void openWebmailProvider("gmail");
  });

  overlay.querySelector("#feedback-open-outlook-btn")?.addEventListener("click", () => {
    void openWebmailProvider("outlook");
  });

  overlay.querySelector("#feedback-save-txt-btn")?.addEventListener("click", async () => {
    syncTextInputs();
    const curSubj = buildFeedbackEmailSubject(draft.kind, draft.subject);
    const curBody = assembleFeedbackEmailBody(draft, { activeTabDomain: activeDomain });
    const fullText = assembleCompleteExternalEmailText(recipient, curSubj, curBody);
    const stamp = new Date().toISOString().slice(0, 10);
    await actions.onSaveReportTxt?.(`satz-${draft.kind}-${stamp}.txt`, fullText);
  });
}
