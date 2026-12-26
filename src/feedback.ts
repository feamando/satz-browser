import {
  openExternalMailtoViaTauri,
  sidecarConfirmMailSend,
  sidecarExportEvalLogs,
  sidecarFetchEvalLogsSummary,
  sidecarFetchTelemetryBugContext,
  sidecarGetMailOutboxStatus,
  sidecarPrepareMailSend,
  sidecarUndoMailSend,
} from "./api";
import { icon } from "./design-system/icons";
import { t, tCount } from "./i18n";
import { startOutboxStatusWatcher, type OutboxStatusWatcher } from "./mail";
import { escapeHtml, isAppLocked, state } from "./state";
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
  getLocalDateString,
  getLocalTzOffsetMinutes,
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
  onSaveReportTxt?: (
    filename: string,
    content: string,
    opts?: { extension?: string; mimeType?: string; filterName?: string }
  ) => Promise<void> | void;
}

let evalFetchSeq = 0;

function shiftLocalDateStr(daysDelta: number): string {
  const d = new Date();
  d.setDate(d.getDate() + daysDelta);
  return getLocalDateString(d);
}

async function refreshEvalDraftExport(onLoaded?: () => void): Promise<void> {
  const draft = state.feedbackDraft;
  const today = getLocalDateString();
  if (!draft.evalStartDate) draft.evalStartDate = today;
  if (!draft.evalEndDate) draft.evalEndDate = draft.evalStartDate;
  if (draft.evalStartDate > draft.evalEndDate) {
    draft.evalEndDate = draft.evalStartDate;
  }
  if (!state.sidecar.online) {
    draft.evalLoading = false;
    onLoaded?.();
    return;
  }

  const seq = ++evalFetchSeq;
  draft.evalLoading = true;
  const tzOffsetMin = getLocalTzOffsetMinutes();
  try {
    const [sumRes, expRes] = await Promise.all([
      sidecarFetchEvalLogsSummary({
        startDate: draft.evalStartDate,
        endDate: draft.evalEndDate,
        tzOffsetMin,
        includePreunlock: draft.evalIncludePreunlock,
      }),
      sidecarExportEvalLogs({
        start_date: draft.evalStartDate,
        end_date: draft.evalEndDate,
        tz_offset_min: tzOffsetMin,
        include_preunlock: draft.evalIncludePreunlock,
        scrub_pii: draft.evalScrubPii,
        include_context: draft.evalIncludeContext,
        format: "jsonl",
      }),
    ]);
    if (seq !== evalFetchSeq) return;
    if (sumRes && sumRes.ok) {
      draft.evalSummary = sumRes;
      state.evalLogsSummary = sumRes;
    }
    if (expRes && expRes.ok) {
      draft.evalExport = expRes;
    } else {
      draft.evalExport = null;
    }
  } finally {
    if (seq === evalFetchSeq) {
      draft.evalLoading = false;
      onLoaded?.();
    }
  }
}

let outboxWatcher: OutboxStatusWatcher | null = null;

function stopOutboxPolling(): void {
  if (outboxWatcher) {
    outboxWatcher.cancel();
    outboxWatcher = null;
  }
}

function startOutboxPolling(
  outboxId: string,
  recipient: string,
  actions: FeedbackModalActions
): void {
  stopOutboxPolling();
  const draft = state.feedbackDraft;
  const watcher = startOutboxStatusWatcher(outboxId, {
    maxAttempts: 35,
    onQueuedTick: (rem) => {
      if (!state.feedbackModalOpen) return;
      const countdownEl = document.getElementById("feedback-undo-countdown");
      if (countdownEl) {
        countdownEl.textContent = t("feedback.sent_queued_countdown", {
          seconds: rem,
        });
      }
    },
    onSent: () => {
      if (outboxWatcher === watcher) outboxWatcher = null;
      if (draft.queuedOutboxId === outboxId) {
        draft.queuedOutboxId = undefined;
      }
      const okMsg = t("feedback.sent_delivered_ok", { to: recipient });
      draft.statusMsg = okMsg;
      draft.statusTone = "info";
      actions.onToast?.(okMsg, "info");
      if (state.feedbackModalOpen) renderFeedbackModalOverlay(actions);
    },
    onFailed: (detail) => {
      if (outboxWatcher === watcher) outboxWatcher = null;
      if (draft.queuedOutboxId === outboxId) {
        draft.queuedOutboxId = undefined;
      }
      const errMsg = t("feedback.send_failed_detail", { error: detail });
      draft.statusMsg = errMsg;
      draft.statusTone = "danger";
      draft.externalPanelOpen = true;
      actions.onToast?.(errMsg, "danger");
      if (state.feedbackModalOpen) renderFeedbackModalOverlay(actions);
    },
    onUndone: () => {
      if (outboxWatcher === watcher) outboxWatcher = null;
      if (draft.queuedOutboxId === outboxId) {
        draft.queuedOutboxId = undefined;
      }
      if (state.feedbackModalOpen) renderFeedbackModalOverlay(actions);
    },
    onMissing: () => {
      if (outboxWatcher === watcher) outboxWatcher = null;
      if (draft.queuedOutboxId === outboxId) {
        draft.queuedOutboxId = undefined;
      }
      if (state.feedbackModalOpen) renderFeedbackModalOverlay(actions);
    },
  });
  outboxWatcher = watcher;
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

  if (!draft.evalStartDate || !draft.evalEndDate || opts?.kind === "eval") {
    const today = getLocalDateString();
    draft.evalStartDate = today;
    draft.evalEndDate = today;
  }
  draft.sending = false;
  draft.confirmOutboxId = undefined;
  draft.confirmToken = undefined;
  draft.confirmLine = undefined;
  draft.statusMsg = "";
  draft.statusTone = "info";
  draft.telemetryLoading = state.sidecar.online;
  draft.evalLoading = state.sidecar.online && draft.kind === "eval";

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

  if (draft.kind === "eval") {
    void refreshEvalDraftExport(() => {
      if (state.feedbackModalOpen) {
        onLoaded?.();
      }
    });
  }

  if (draft.queuedOutboxId && state.sidecar.online) {
    const prevQueuedId = draft.queuedOutboxId;
    void sidecarGetMailOutboxStatus(prevQueuedId).then((st) => {
      if (draft.queuedOutboxId !== prevQueuedId) return;
      if (!st.ok || st.status !== "queued") {
        draft.queuedOutboxId = undefined;
        if (st.ok && st.status === "sent") {
          draft.statusMsg = t("feedback.sent_delivered_ok", { to: resolveFeedbackRecipient() });
          draft.statusTone = "info";
        } else if (st.ok && (st.status === "failed" || (st.status === "draft" && st.error))) {
          draft.statusMsg = t("feedback.send_failed_detail", { error: st.error || t("mail.err_failed") });
          draft.statusTone = "danger";
          draft.externalPanelOpen = true;
        }
        if (state.feedbackModalOpen) {
          onLoaded?.();
        }
      }
    });
  } else if (draft.queuedOutboxId && !state.sidecar.online) {
    draft.queuedOutboxId = undefined;
  }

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
  state.feedbackModalOpen = false;
  const overlay = document.getElementById("feedback-modal-overlay");
  if (overlay) {
    overlay.remove();
  }
  scheduleWebviewLayoutSync();
}

export function renderFeedbackModalOverlay(actions: FeedbackModalActions): void {
  let overlay = document.getElementById("feedback-modal-overlay");
  if (!state.feedbackModalOpen || isAppLocked()) {
    if (overlay) {
      overlay.remove();
    }
    return;
  }

  const prevDetailsOpen = Boolean(
    (overlay?.querySelector("#feedback-tel-preview-details") as HTMLDetailsElement | null)?.open
  );
  const existingModal = overlay?.querySelector(".feedback-modal") as HTMLElement | null;
  const prevScrollTop = existingModal ? existingModal.scrollTop : 0;
  const hadConfirmBox = Boolean(overlay?.querySelector(".feedback-confirm-box"));
  const hadQueuedBanner = Boolean(overlay?.querySelector("#feedback-undo-send-btn"));
  const hadDangerBanner = Boolean(overlay?.querySelector(".banner.danger"));

  const existingSubjInput = overlay?.querySelector("#feedback-subject-input") as HTMLInputElement | null;
  const existingDescInput = overlay?.querySelector("#feedback-description-input") as HTMLTextAreaElement | null;
  if (existingSubjInput) state.feedbackDraft.subject = existingSubjInput.value;
  if (existingDescInput) state.feedbackDraft.description = existingDescInput.value;

  const activeEl = document.activeElement as (HTMLInputElement | HTMLTextAreaElement | null);
  const prevActiveId =
    overlay && activeEl && overlay.contains(activeEl) && activeEl.id ? activeEl.id : "";
  const prevSelStart =
    prevActiveId && "selectionStart" in activeEl! ? activeEl.selectionStart : null;
  const prevSelEnd =
    prevActiveId && "selectionEnd" in activeEl! ? activeEl.selectionEnd : null;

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
  const fullBody = assembleFeedbackEmailBody(draft, {
    activeTabDomain: activeDomain,
    includeInlineEvalContent: false,
  });
  const externalBody = assembleFeedbackEmailBody(draft, {
    activeTabDomain: activeDomain,
    includeInlineEvalContent: true,
  });
  const completeExternalText = assembleCompleteExternalEmailText(
    recipient,
    fullSubject,
    externalBody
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
        : draft.kind === "eval"
          ? t("feedback.desc_ph_eval")
          : t("feedback.desc_ph_support");

  const subjectPlaceholder =
    draft.kind === "bug"
      ? t("feedback.subject_ph_bug")
      : draft.kind === "feature"
        ? t("feedback.subject_ph_feature")
        : draft.kind === "eval"
          ? t("feedback.subject_ph_eval")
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
        ? `<span class="badge soft">${escapeHtml(t("feedback.from_badge", { email: accounts[0].email }))}</span>`
        : "";

  const satzMailHintHtml = hasSatzMail
    ? ""
    : !isUnlocked
      ? `<div class="feedback-mail-hint">
           <span class="muted">${escapeHtml(t("feedback.satz_locked_hint"))}</span>
           ${
             actions.onOpenProfileUnlock
               ? `<button id="feedback-unlock-btn" type="button" class="link">${escapeHtml(t("rail.unlock_profile"))}</button>`
               : ""
           }
         </div>`
      : `<div class="feedback-mail-hint">
           <span class="muted">${escapeHtml(t("feedback.satz_nomail_hint"))}</span>
           ${
             actions.onOpenMailSettings
               ? `<button id="feedback-setup-mail-btn" type="button" class="link">${escapeHtml(t("feedback.setup_mail_btn"))}</button>`
               : ""
           }
         </div>`;

  const confirmGateHtml =
    draft.confirmOutboxId && draft.confirmToken
      ? `<div class="draft feedback-confirm-box">
           <div><b>${escapeHtml(t("mail.confirm_send_heading"))}</b></div>
           <div class="gate">${escapeHtml(draft.confirmLine ?? "")}</div>
           <div class="acts">
             <button id="feedback-confirm-send-btn" type="button" class="btn btn--primary">${escapeHtml(t("mail.confirm_send_btn"))}</button>
             <button id="feedback-cancel-send-btn" type="button" class="btn">${escapeHtml(t("common.cancel"))}</button>
           </div>
         </div>`
      : "";

  const undoBannerHtml = draft.queuedOutboxId
    ? `<div class="banner">
         ${icon("mail", "ico-sm")}
         <span id="feedback-undo-countdown">${escapeHtml(t("mail.status_sending_10s"))}</span>
         <button id="feedback-undo-send-btn" type="button" class="btn">${escapeHtml(t("mail.undo_send_btn"))}</button>
       </div>`
    : "";

  const todayStr = getLocalDateString();
  const yesterdayStr = shiftLocalDateStr(-1);
  const threeDaysStr = shiftLocalDateStr(-2);
  const sevenDaysStr = shiftLocalDateStr(-6);
  const evalStart = draft.evalStartDate || todayStr;
  const evalEnd = draft.evalEndDate || evalStart;
  const evalSummary = draft.evalSummary;
  const evalExport = draft.evalExport;
  const evalCount = evalExport?.included_count ?? evalSummary?.count ?? 0;
  const evalBytes = evalExport?.size_bytes ?? evalSummary?.estimated_bytes ?? 0;
  const evalKb = Math.max(1, Math.round(evalBytes / 1024));
  const evalEmpty = draft.kind === "eval" && !draft.evalLoading && evalCount === 0;
  const evalShowPreunlock = Boolean(
    evalSummary &&
      evalSummary.scope === "profile" &&
      (evalSummary.preunlock_count > 0 || evalSummary.preunlock_total_stored > 0)
  );
  const evalPreviewBody = evalExport
    ? `${evalExport.summary_text}\n\n${evalExport.preview_sample || ""}`.trim()
    : "";

  const optionsBlockHtml =
    draft.kind === "eval"
      ? `<div class="feedback-eval-box">
           <div class="feedback-eval-head">
             <span class="label">${escapeHtml(t("feedback.eval_range_label"))}</span>
             <span class="badge soft">${escapeHtml(
               draft.evalLoading
                 ? t("feedback.eval_loading")
                 : evalCount > 0
                   ? tCount("feedback.eval_count_badge", evalCount, { kb: evalKb })
                   : t("feedback.eval_empty_range")
             )}</span>
           </div>
           <div class="feedback-eval-presets">
             <button type="button" class="btn ${evalStart === todayStr && evalEnd === todayStr ?"active" : ""}" data-eval-preset="today">${escapeHtml(t("feedback.eval_preset_today"))}</button>
             <button type="button" class="btn ${evalStart === yesterdayStr && evalEnd === yesterdayStr ?"active" : ""}" data-eval-preset="yesterday">${escapeHtml(t("feedback.eval_preset_yesterday"))}</button>
             <button type="button" class="btn ${evalStart === threeDaysStr && evalEnd === todayStr ?"active" : ""}" data-eval-preset="3d">${escapeHtml(t("feedback.eval_preset_3d"))}</button>
             <button type="button" class="btn ${evalStart === sevenDaysStr && evalEnd === todayStr ?"active" : ""}" data-eval-preset="7d">${escapeHtml(t("feedback.eval_preset_7d"))}</button>
           </div>
           <div class="feedback-eval-dates">
             <label class="feedback-eval-date-field">
               <span class="label">${escapeHtml(t("feedback.eval_from_label"))}</span>
               <input id="feedback-eval-start" class="input" type="date" value="${escapeHtml(evalStart)}" max="${escapeHtml(todayStr)}" />
             </label>
             <label class="feedback-eval-date-field">
               <span class="label">${escapeHtml(t("feedback.eval_to_label"))}</span>
               <input id="feedback-eval-end" class="input" type="date" value="${escapeHtml(evalEnd)}" min="${escapeHtml(evalStart)}" max="${escapeHtml(todayStr)}" />
             </label>
           </div>
           <label class="kb-tel-toggle">
             <input id="feedback-eval-scrub" type="checkbox" ${draft.evalScrubPii ? "checked" : ""} />
             <span>${escapeHtml(t("feedback.eval_scrub_label"))}</span>
           </label>
           <label class="kb-tel-toggle">
             <input id="feedback-eval-context" type="checkbox" ${draft.evalIncludeContext ? "checked" : ""} />
             <span>${escapeHtml(t("feedback.eval_context_label"))}</span>
           </label>
           ${
             evalShowPreunlock
               ? `<label class="kb-tel-toggle">
                    <input id="feedback-eval-preunlock" type="checkbox" ${draft.evalIncludePreunlock ? "checked" : ""} />
                    <span>${escapeHtml(t("feedback.eval_preunlock_label", { count: evalSummary?.preunlock_count || evalSummary?.preunlock_total_stored || 0 }))}</span>
                  </label>`
               : ""
           }
           ${
             evalExport?.truncated
               ? `<div class="feedback-eval-warn">${escapeHtml(
                   t("feedback.eval_truncated_warn", {
                     included: evalExport.included_count,
                     total: evalExport.total_count,
                   })
                 )}</div>`
               : ""
           }
           ${
             evalExport && evalExport.included_count > 0
               ? `<details id="feedback-tel-preview-details" class="feedback-tel-details" ${prevDetailsOpen ? "open" : ""}>
                    <summary class="btn btn--ghost btn--s">${escapeHtml(t("feedback.eval_preview_toggle", { filename: evalExport.filename }))}</summary>
                    <pre class="feedback-tel-pre mono">${escapeHtml(evalPreviewBody)}</pre>
                  </details>`
               : ""
           }
         </div>`
      : `<div class="feedback-options-col">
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
                    <summary class="btn btn--ghost btn--s">${escapeHtml(draft.telemetryLoading ? t("feedback.tel_loading") : t("feedback.tel_preview_toggle"))}</summary>
                    <pre class="feedback-tel-pre mono">${escapeHtml(telPreviewText)}</pre>
                  </details>`
               : ""
           }
         </div>`;

  const saveExtLabel =
    draft.kind === "eval" && evalExport?.content
      ? t("feedback.eval_save_jsonl_btn")
      : t("feedback.ext_save_txt_btn");

  const externalPanelHtml = draft.externalPanelOpen
    ? `<div class="card inset feedback-external-panel">
         <div class="card-h">
           <b>${escapeHtml(t("feedback.ext_panel_title"))}</b>
           <span class="end muted">${escapeHtml(t("feedback.ext_panel_sub"))}</span>
         </div>
         <div class="feedback-ext-actions">
           <button id="feedback-open-mailto-btn" type="button" class="btn btn--primary">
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
             <span>${escapeHtml(saveExtLabel)}</span>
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
    <div class="card feedback-modal" role="dialog" aria-modal="true" aria-label="${escapeHtml(t("feedback.modal_title"))}">
      <div class="card-h">
        ${icon("feedback", "ico-sm")}
        <b>${escapeHtml(t("feedback.modal_title"))}</b>
        <span class="badge soft feedback-to-pill" title="${escapeHtml(recipient)}">
          <span>${escapeHtml(t("feedback.to_label"))}</span>
          <strong>${escapeHtml(recipient)}</strong>
        </span>
        <button id="feedback-close-btn" type="button" class="ibtn ibtn--s end" title="${escapeHtml(t("common.close"))}" aria-label="${escapeHtml(t("common.close"))}">
          ${icon("x", "ico-sm")}
        </button>
      </div>

      <div class="feedback-type-row">
        <div class="seg" role="group" aria-label="${escapeHtml(t("feedback.type_aria"))}">
          <button type="button" data-feedback-kind="bug" aria-pressed="${draft.kind === "bug"}">${escapeHtml(t("feedback.kind_bug"))}</button>
          <button type="button" data-feedback-kind="feature" aria-pressed="${draft.kind === "feature"}">${escapeHtml(t("feedback.kind_feature"))}</button>
          <button type="button" data-feedback-kind="support" aria-pressed="${draft.kind === "support"}">${escapeHtml(t("feedback.kind_support"))}</button>
          <button type="button" data-feedback-kind="eval" aria-pressed="${draft.kind === "eval"}">${escapeHtml(t("feedback.kind_eval"))}</button>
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
          rows="${draft.kind === "eval" ? "3" : "5"}"
          placeholder="${escapeHtml(descPlaceholder)}"
        >${escapeHtml(draft.description)}</textarea>
      </div>

      ${optionsBlockHtml}

      ${
        draft.statusMsg
          ? `<div class="banner ${draft.statusTone ==="danger" ? "danger" : ""}">${escapeHtml(draft.statusMsg)}</div>`
          : ""
      }

      <div class="feedback-footer">
        ${confirmGateHtml}
        ${undoBannerHtml}
        <div class="feedback-footer-primary">
          ${accountPickerHtml}
          <button
            id="feedback-send-satz-btn"
            type="button"
            class="btn ${hasSatzMail && !draft.confirmOutboxId ?"btn--primary" : ""}"
            ${!hasSatzMail || draft.sending || draft.evalLoading || evalEmpty || Boolean(draft.confirmOutboxId) || Boolean(draft.queuedOutboxId) ? "disabled" : ""}
          >
            ${icon("mail", "ico-sm")}
            <span>${escapeHtml(
              draft.sending
                ? t("feedback.preparing_send")
                : draft.confirmOutboxId
                  ? t("feedback.awaiting_confirm")
                  : t("feedback.send_satz_btn")
            )}</span>
          </button>
          <button
            id="feedback-send-other-btn"
            type="button"
            class="btn ${!hasSatzMail ?"btn--primary" : ""}"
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

  const modalEl = overlay.querySelector(".feedback-modal") as HTMLElement | null;
  if (modalEl) {
    modalEl.scrollTop = prevScrollTop;
  }

  const confirmBoxEl = overlay.querySelector(".feedback-confirm-box") as HTMLElement | null;
  const confirmBtnEl = overlay.querySelector("#feedback-confirm-send-btn") as HTMLElement | null;
  const undoBtnEl = overlay.querySelector("#feedback-undo-send-btn") as HTMLElement | null;
  const dangerBannerEl = overlay.querySelector(".banner.danger") as HTMLElement | null;

  if (!hadConfirmBox && confirmBoxEl) {
    confirmBoxEl.scrollIntoView({ block: "nearest", behavior: "smooth" });
    confirmBtnEl?.focus();
  } else if (!hadQueuedBanner && undoBtnEl) {
    undoBtnEl.closest(".banner")?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  } else if (!hadDangerBanner && dangerBannerEl) {
    dangerBannerEl.scrollIntoView({ block: "nearest", behavior: "smooth" });
  } else if (prevActiveId && (prevActiveId === "feedback-subject-input" || prevActiveId === "feedback-description-input")) {
    const restoreEl = overlay.querySelector(`#${prevActiveId}`) as (HTMLInputElement | HTMLTextAreaElement | null);
    if (restoreEl) {
      restoreEl.focus();
      if (prevSelStart !== null && prevSelEnd !== null && typeof restoreEl.setSelectionRange === "function") {
        try {
          restoreEl.setSelectionRange(prevSelStart, prevSelEnd);
        } catch {
          // ignore selection restoration errors
        }
      }
    }
  }

  if (draft.queuedOutboxId && outboxWatcher === null) {
    startOutboxPolling(draft.queuedOutboxId, recipient, actions);
  }

  let pointerDownInsideModal = false;
  overlay.onmousedown = (e) => {
    pointerDownInsideModal = e.target !== overlay;
  };
  overlay.onclick = (e) => {
    const startedInside = pointerDownInsideModal;
    pointerDownInsideModal = false;
    if (e.target === overlay && !startedInside) {
      syncTextInputs();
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
      const nextBody = assembleFeedbackEmailBody(draft, {
        activeTabDomain: activeDomain,
        includeInlineEvalContent: true,
      });
      extPreview.value = assembleCompleteExternalEmailText(recipient, nextSubj, nextBody);
    }
  };

  const invalidatePendingConfirm = () => {
    if (!draft.confirmOutboxId) return;
    draft.confirmOutboxId = undefined;
    draft.confirmToken = undefined;
    draft.confirmLine = undefined;
  };

  subjInput?.addEventListener("input", () => {
    syncTextInputs();
    if (draft.confirmOutboxId) {
      invalidatePendingConfirm();
      renderFeedbackModalOverlay(actions);
    }
  });
  descInput?.addEventListener("input", () => {
    syncTextInputs();
    if (draft.confirmOutboxId) {
      invalidatePendingConfirm();
      renderFeedbackModalOverlay(actions);
    }
  });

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
      invalidatePendingConfirm();
      draft.statusMsg = "";
      if (nextKind === "eval") {
        void refreshEvalDraftExport(() => {
          if (state.feedbackModalOpen) renderFeedbackModalOverlay(actions);
        });
      }
      renderFeedbackModalOverlay(actions);
    });
  });

  const triggerEvalReload = () => {
    invalidatePendingConfirm();
    draft.statusMsg = "";
    renderFeedbackModalOverlay(actions);
    void refreshEvalDraftExport(() => {
      if (state.feedbackModalOpen) renderFeedbackModalOverlay(actions);
    });
  };

  overlay.querySelectorAll("[data-eval-preset]").forEach((btn) => {
    btn.addEventListener("click", () => {
      syncTextInputs();
      const preset = (btn as HTMLElement).getAttribute("data-eval-preset");
      const today = getLocalDateString();
      if (preset === "today") {
        draft.evalStartDate = today;
        draft.evalEndDate = today;
      } else if (preset === "yesterday") {
        const y = shiftLocalDateStr(-1);
        draft.evalStartDate = y;
        draft.evalEndDate = y;
      } else if (preset === "3d") {
        draft.evalStartDate = shiftLocalDateStr(-2);
        draft.evalEndDate = today;
      } else if (preset === "7d") {
        draft.evalStartDate = shiftLocalDateStr(-6);
        draft.evalEndDate = today;
      }
      triggerEvalReload();
    });
  });

  overlay.querySelector("#feedback-eval-start")?.addEventListener("change", (ev) => {
    syncTextInputs();
    const val = (ev.currentTarget as HTMLInputElement).value;
    if (!val) return;
    draft.evalStartDate = val;
    if (!draft.evalEndDate || draft.evalEndDate < val) {
      draft.evalEndDate = val;
    }
    triggerEvalReload();
  });

  overlay.querySelector("#feedback-eval-end")?.addEventListener("change", (ev) => {
    syncTextInputs();
    const val = (ev.currentTarget as HTMLInputElement).value;
    if (!val) return;
    draft.evalEndDate = val;
    if (!draft.evalStartDate || draft.evalStartDate > val) {
      draft.evalStartDate = val;
    }
    triggerEvalReload();
  });

  overlay.querySelector("#feedback-eval-scrub")?.addEventListener("change", (ev) => {
    syncTextInputs();
    draft.evalScrubPii = (ev.currentTarget as HTMLInputElement).checked;
    triggerEvalReload();
  });

  overlay.querySelector("#feedback-eval-context")?.addEventListener("change", (ev) => {
    syncTextInputs();
    draft.evalIncludeContext = (ev.currentTarget as HTMLInputElement).checked;
    triggerEvalReload();
  });

  overlay.querySelector("#feedback-eval-preunlock")?.addEventListener("change", (ev) => {
    syncTextInputs();
    draft.evalIncludePreunlock = (ev.currentTarget as HTMLInputElement).checked;
    triggerEvalReload();
  });

  overlay.querySelector("#feedback-include-tel")?.addEventListener("change", (ev) => {
    syncTextInputs();
    draft.includeTelemetry = (ev.currentTarget as HTMLInputElement).checked;
    invalidatePendingConfirm();
    renderFeedbackModalOverlay(actions);
  });

  overlay.querySelector("#feedback-include-domain")?.addEventListener("change", (ev) => {
    syncTextInputs();
    draft.includeCurrentDomain = (ev.currentTarget as HTMLInputElement).checked;
    invalidatePendingConfirm();
    renderFeedbackModalOverlay(actions);
  });

  overlay.querySelector("#feedback-from-account")?.addEventListener("change", (ev) => {
    draft.selectedAccountId = (ev.currentTarget as HTMLSelectElement).value;
    if (draft.confirmOutboxId) {
      invalidatePendingConfirm();
      renderFeedbackModalOverlay(actions);
    }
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
    if (draft.kind === "eval") {
      if (!draft.evalExport?.content || (draft.evalExport.included_count ?? 0) === 0) {
        draft.statusMsg = t("feedback.eval_err_empty_range");
        draft.statusTone = "danger";
        renderFeedbackModalOverlay(actions);
        return;
      }
    } else if (!draft.description.trim() && !draft.subject.trim()) {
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
    const curBody = assembleFeedbackEmailBody(draft, {
      activeTabDomain: activeDomain,
      includeInlineEvalContent: false,
    });
    const attachments =
      draft.kind === "eval" && draft.evalExport?.content
        ? [
            {
              filename: draft.evalExport.filename,
              mime_type: draft.evalExport.mime_type,
              content: draft.evalExport.content,
            },
          ]
        : undefined;
    try {
      const res = await sidecarPrepareMailSend({
        account_id: acctId,
        to: recipient,
        subject: curSubj,
        body: curBody,
        ...(attachments ? { attachments } : {}),
      });
      if (res.ok && res.outbox_id && res.confirm_token) {
        draft.confirmOutboxId = res.outbox_id;
        draft.confirmToken = res.confirm_token;
        draft.confirmLine = res.confirm_line;
        draft.statusMsg = t("feedback.confirm_step_hint");
        draft.statusTone = "info";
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

  overlay.querySelector("#feedback-confirm-send-btn")?.addEventListener("click", async (ev) => {
    if (!draft.confirmOutboxId || !draft.confirmToken) return;
    const btnEl = ev.currentTarget as HTMLButtonElement | null;
    if (btnEl) btnEl.disabled = true;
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
      startOutboxPolling(outboxId, recipient, actions);
    } else {
      draft.statusMsg = t("mail.err_send_rejected", {
        error: res.error ?? t("mail.err_failed"),
      });
      draft.statusTone = "danger";
      draft.externalPanelOpen = true;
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
    stopOutboxPolling();
    const res = await sidecarUndoMailSend(draft.queuedOutboxId);
    if (res.ok) {
      draft.queuedOutboxId = undefined;
      draft.statusMsg = t("mail.status_send_undone");
      draft.statusTone = "info";
    } else {
      const st = await sidecarGetMailOutboxStatus(draft.queuedOutboxId);
      if (st.ok && st.status === "sent") {
        draft.queuedOutboxId = undefined;
        draft.statusMsg = t("feedback.sent_delivered_ok", { to: recipient });
        draft.statusTone = "info";
      } else {
        draft.queuedOutboxId = undefined;
        draft.statusMsg = t("mail.err_undo_failed", {
          error: (st.ok && st.error) || res.error || t("mail.err_already_sent"),
        });
        draft.statusTone = "danger";
      }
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
    const curBody = assembleFeedbackEmailBody(draft, {
      activeTabDomain: activeDomain,
      includeInlineEvalContent: true,
    });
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
    const curBody = assembleFeedbackEmailBody(draft, {
      activeTabDomain: activeDomain,
      includeInlineEvalContent: true,
    });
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
    const curBody = assembleFeedbackEmailBody(draft, {
      activeTabDomain: activeDomain,
      includeInlineEvalContent: true,
    });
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
    if (draft.kind === "eval" && draft.evalExport?.content) {
      await actions.onSaveReportTxt?.(draft.evalExport.filename, draft.evalExport.content, {
        extension: draft.evalExport.format === "json" ? "json" : "jsonl",
        mimeType: draft.evalExport.mime_type || "application/x-ndjson",
        filterName: "Satz Eval Logs",
      });
      return;
    }
    const curSubj = buildFeedbackEmailSubject(draft.kind, draft.subject);
    const curBody = assembleFeedbackEmailBody(draft, {
      activeTabDomain: activeDomain,
      includeInlineEvalContent: true,
    });
    const fullText = assembleCompleteExternalEmailText(recipient, curSubj, curBody);
    const stamp = getLocalDateString();
    await actions.onSaveReportTxt?.(`satz-${draft.kind}-${stamp}.txt`, fullText);
  });
}
