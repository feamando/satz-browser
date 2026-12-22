import { devicePromptForPin, deviceUnlockLabel, deviceUnlockReady } from "./device_unlock";
import { icon } from "./design-system/icons";
import { t, tCount } from "./i18n";
import { escapeHtml, extractDomain, state } from "./state";
import type { LoginEntryMetadata } from "./types";

export interface PasswordsLaneActions {
  onRefresh: () => Promise<void> | void;
  onUnlockProfile: () => void;
  onOpenOriginUrl: (url: string, title?: string) => void;
  onCreateLogin: (payload: {
    title: string;
    origins: string[];
    username: string;
    password: string;
    notes: string;
  }) => Promise<boolean>;
  onUpdateLogin: (payload: {
    id: string;
    title: string;
    origins: string[];
    username: string;
    password?: string;
    notes: string;
  }) => Promise<boolean>;
  onDeleteLogin: (id: string) => Promise<boolean>;
  onRevealLogin: (id: string, pin?: string) => Promise<{ ok: boolean; reauthRequired?: boolean; error?: string }>;
  onReauthWithPin: (pin: string) => Promise<{ ok: boolean; error?: string }>;
  onCopyText: (loginId: string, field: "username" | "password", pin?: string) => Promise<{ ok: boolean; reauthRequired?: boolean; error?: string }>;
  onGeneratePassword: (opts: {
    mode: "random" | "passphrase";
    length: number;
    wordCount: number;
    digits: boolean;
    symbols: boolean;
    avoidAmbiguous: boolean;
  }) => Promise<void>;
  onPickAndPreviewCsv: () => Promise<void>;
  onPreviewCsvText: (csvText: string) => Promise<void>;
  onCommitCsvImport: (previewId: string, policy: "skip" | "overwrite" | "keep_both", shred: boolean) => Promise<void>;
  onDiscardCsvImport: (previewId: string) => Promise<void>;
  onExportCsv: (pin?: string) => Promise<{ ok: boolean; reauthRequired?: boolean; error?: string }>;
  onRemoveNeverSave: (origin: string) => Promise<void>;
}

function formatEpochDate(ts: number): string {
  if (!ts || ts <= 0) return t("pw.mgr.never_used");
  try {
    return new Date(ts * 1000).toLocaleDateString();
  } catch {
    return "";
  }
}

function avatarLetter(entry: LoginEntryMetadata): string {
  const src = (entry.title || extractDomain(entry.origins[0] || "") || entry.username || "L").trim();
  const ch = src.charAt(0).toUpperCase();
  return /[A-Z0-9]/.test(ch) ? ch : "L";
}

function filteredLogins(): LoginEntryMetadata[] {
  const q = state.passwordsQuery.trim().toLowerCase();
  const items = state.passwordsList.filter((item) => {
    if (!q) return true;
    const hay = [item.title, item.username, ...(item.origins || [])].join(" ").toLowerCase();
    return hay.includes(q);
  });
  return items;
}

function renderReauthPromptHtml(): string {
  const req = state.passwordsReauthPromptFor;
  if (!req) return "";
  const activePid = state.knowledge.profile?.active_profile_id ?? "";
  const canDevice = activePid && deviceUnlockReady(activePid);
  return `
    <div class="pw-reauth-card" role="dialog" aria-label="${escapeHtml(t("pw.mgr.reauth_title"))}">
      <div class="pw-reauth-head">
        <strong>${escapeHtml(t("pw.mgr.reauth_title"))}</strong>
        <button id="pw-reauth-cancel-btn" type="button" class="btn btn--ghost btn--s">${escapeHtml(t("common.cancel"))}</button>
      </div>
      <p class="pw-muted">${escapeHtml(t("pw.mgr.reauth_desc"))}</p>
      ${
        req.pinError
          ? `<div class="pw-err-banner">${escapeHtml(req.pinError)}</div>`
          : ""
      }
      <div class="form-row">
        <input id="pw-reauth-pin-input" class="input pin" type="password" inputmode="numeric" maxlength="6" autocomplete="off" placeholder="${escapeHtml(t("settings.reveal_pin_ph"))}" />
        <button id="pw-reauth-submit-btn" type="button" class="btn btn--primary btn--s">${escapeHtml(t("pw.mgr.verify_btn"))}</button>
        ${
          canDevice
            ? `<button id="pw-reauth-device-btn" type="button" class="btn btn--secondary btn--s">${escapeHtml(deviceUnlockLabel())}</button>`
            : ""
        }
      </div>
    </div>
  `;
}

function renderGeneratorBlockHtml(targetInputId: string): string {
  const gen = state.passwordsGenDraft;
  const mode = gen?.mode ?? "random";
  const len = gen?.length ?? 20;
  const wc = gen?.wordCount ?? 4;
  const digits = gen?.digits ?? true;
  const symbols = gen?.symbols ?? true;
  const avoidAmb = gen?.avoidAmbiguous ?? false;
  const score = gen?.score ?? 3;
  const strengthCls = score <= 1 ? "is-weak" : score === 2 ? "is-good" : "is-strong";

  return `
    <div class="pw-gen-box">
      <div class="pw-gen-row">
        <span class="pw-section-label">${escapeHtml(t("pw.mgr.generator_title"))}</span>
        <div class="seg" role="group">
          <button type="button" data-pw-gen-mode="random" aria-pressed="${mode === "random"}">${escapeHtml(t("pw.mgr.gen_random"))}</button>
          <button type="button" data-pw-gen-mode="passphrase" aria-pressed="${mode === "passphrase"}">${escapeHtml(t("pw.mgr.gen_passphrase"))}</button>
        </div>
        <button id="pw-gen-run-btn" type="button" class="btn btn--secondary btn--s" data-gen-target="${escapeHtml(targetInputId)}">${escapeHtml(t("pw.mgr.gen_btn"))}</button>
      </div>
      ${
        mode === "random"
          ? `
            <div class="pw-gen-controls">
              <label class="pw-gen-len">
                <span>${escapeHtml(t("pw.mgr.gen_length", { len }))}</span>
                <input id="pw-gen-len-range" type="range" min="8" max="64" value="${len}" />
              </label>
              <label class="pw-check"><input id="pw-gen-digits" type="checkbox" ${digits ? "checked" : ""} /><span>${escapeHtml(t("pw.mgr.gen_digits"))}</span></label>
              <label class="pw-check"><input id="pw-gen-symbols" type="checkbox" ${symbols ? "checked" : ""} /><span>${escapeHtml(t("pw.mgr.gen_symbols"))}</span></label>
              <label class="pw-check"><input id="pw-gen-ambig" type="checkbox" ${avoidAmb ? "checked" : ""} /><span>${escapeHtml(t("pw.mgr.gen_no_ambig"))}</span></label>
            </div>
          `
          : `
            <div class="pw-gen-controls">
              <label class="pw-gen-len">
                <span>${escapeHtml(t("pw.mgr.gen_words", { count: wc }))}</span>
                <input id="pw-gen-words-range" type="range" min="3" max="8" value="${wc}" />
              </label>
            </div>
          `
      }
      ${
        gen?.password
          ? `
            <div class="pw-gen-preview">
              <code class="pw-mono">${escapeHtml(gen.password)}</code>
              <span class="badge soft ${strengthCls}">${escapeHtml(gen.label)} (${gen.entropyBits}b)</span>
            </div>
          `
          : ""
      }
    </div>
  `;
}

export function renderPasswordsLaneHtml(): string {
  const prof = state.knowledge.profile;
  const isUnlocked = Boolean(prof?.unlocked && prof?.active_profile);

  if (!isUnlocked) {
    return `
      <div class="kb-page">
        <div class="kb-page-inner">
          <div class="pw-empty-card">
            <div class="pw-empty-icon">${icon("lock", "ico")}</div>
            <h2>${escapeHtml(t("pw.mgr.locked_title"))}</h2>
            <p class="pw-muted">${escapeHtml(t("pw.mgr.locked_desc"))}</p>
            <button id="pw-unlock-vault-btn" type="button" class="btn btn--primary">${escapeHtml(t("pw.bar.unlock"))}</button>
          </div>
        </div>
      </div>
    `;
  }

  const items = filteredLogins();
  const activeId =
    state.passwordsSelectedId && items.some((x) => x.id === state.passwordsSelectedId)
      ? state.passwordsSelectedId
      : items[0]?.id ?? null;
  const selected = items.find((x) => x.id === activeId) ?? null;

  let rightPaneHtml = "";
  if (state.passwordsMode === "add" || (state.passwordsMode === "edit" && selected)) {
    const isEdit = state.passwordsMode === "edit" && selected !== null;
    const revealed = isEdit && selected ? state.passwordsRevealedById[selected.id] : undefined;
    const initTitle = isEdit && selected ? selected.title : "";
    const initOrigins = isEdit && selected ? selected.origins.join(", ") : "";
    const initUser = isEdit && selected ? selected.username : "";
    const initNotes = isEdit && selected ? selected.notes : "";
    const initPw = state.passwordsGenDraft?.password || (isEdit ? revealed?.password || "" : "");

    rightPaneHtml = `
      <div class="pw-detail-card">
        <div class="pw-detail-head">
          <h2>${escapeHtml(isEdit ? t("pw.mgr.edit_title") : t("pw.mgr.add_title"))}</h2>
          <button id="pw-form-cancel-btn" type="button" class="btn btn--ghost btn--s">${escapeHtml(t("common.cancel"))}</button>
        </div>
        <div class="pw-form">
          <label class="pw-field">
            <span>${escapeHtml(t("pw.mgr.field_title"))}</span>
            <input id="pw-form-title" class="input" type="text" value="${escapeHtml(initTitle)}" placeholder="${escapeHtml(t("pw.mgr.title_ph"))}" />
          </label>
          <label class="pw-field">
            <span>${escapeHtml(t("pw.mgr.field_origins"))}</span>
            <input id="pw-form-origins" class="input" type="text" spellcheck="false" value="${escapeHtml(initOrigins)}" placeholder="${escapeHtml(t("pw.mgr.origins_ph"))}" />
          </label>
          <label class="pw-field">
            <span>${escapeHtml(t("pw.mgr.field_username"))}</span>
            <input id="pw-form-username" class="input" type="text" spellcheck="false" autocomplete="off" value="${escapeHtml(initUser)}" placeholder="${escapeHtml(t("pw.bar.username_ph"))}" />
          </label>
          <label class="pw-field">
            <span>${escapeHtml(t("pw.mgr.field_password"))}</span>
            <input id="pw-form-password" class="input pw-mono" type="password" autocomplete="new-password" value="${escapeHtml(initPw)}" placeholder="${escapeHtml(isEdit && !revealed ? t("pw.mgr.password_unchanged_ph") : t("pw.mgr.password_ph"))}" />
          </label>
          ${renderGeneratorBlockHtml("pw-form-password")}
          <label class="pw-field">
            <span>${escapeHtml(t("pw.mgr.field_notes"))}</span>
            <textarea id="pw-form-notes" class="textarea" rows="3" placeholder="${escapeHtml(t("pw.mgr.notes_ph"))}">${escapeHtml(initNotes)}</textarea>
          </label>
          <div class="pw-form-acts">
            <button id="pw-form-save-btn" type="button" class="btn btn--primary" data-edit-id="${escapeHtml(isEdit && selected ? selected.id : "")}">${escapeHtml(t("common.save"))}</button>
            <button id="pw-form-cancel-btn-2" type="button" class="btn btn--secondary">${escapeHtml(t("common.cancel"))}</button>
          </div>
        </div>
      </div>
    `;
  } else if (state.passwordsMode === "import") {
    const prev = state.passwordsImportPreview;
    rightPaneHtml = `
      <div class="pw-detail-card">
        <div class="pw-detail-head">
          <h2>${escapeHtml(t("pw.mgr.import_title"))}</h2>
          <button id="pw-mode-back-btn" type="button" class="btn btn--ghost btn--s">${escapeHtml(t("common.close"))}</button>
        </div>
        <p class="pw-muted">${escapeHtml(t("pw.mgr.import_desc"))}</p>
        <div class="form-row">
          <button id="pw-import-pick-btn" type="button" class="btn btn--primary">${escapeHtml(t("pw.mgr.import_choose_file"))}</button>
          <label class="btn btn--secondary" for="pw-import-web-file">${escapeHtml(t("pw.mgr.import_browse_web"))}</label>
          <input id="pw-import-web-file" type="file" accept=".csv,text/csv" class="hidden" />
        </div>
        ${
          !prev
            ? `
              <div class="pw-field pw-mt-3">
                <span>${escapeHtml(t("pw.mgr.import_paste_label"))}</span>
                <textarea id="pw-import-paste-input" class="textarea pw-mono" rows="4" placeholder="name,url,username,password"></textarea>
                <div><button id="pw-import-preview-text-btn" type="button" class="btn btn--secondary btn--s">${escapeHtml(t("pw.mgr.import_preview_btn"))}</button></div>
              </div>
            `
            : `
              <div class="pw-import-summary">
                <div class="pw-import-badges">
                  <span class="badge accent">${escapeHtml(t("pw.mgr.import_format_badge", { fmt: prev.format }))}</span>
                  <span class="badge ok">${escapeHtml(t("pw.mgr.import_new_count", { count: prev.counts.new }))}</span>
                  <span class="badge soft">${escapeHtml(t("pw.mgr.import_conflict_count", { count: prev.counts.conflicts }))}</span>
                  <span class="badge soft">${escapeHtml(t("pw.mgr.import_dup_count", { count: prev.counts.duplicates }))}</span>
                </div>
                <div class="pw-import-policy">
                  <span class="pw-section-label">${escapeHtml(t("pw.mgr.import_policy_label"))}</span>
                  <label class="pw-check"><input type="radio" name="pw-imp-policy" value="skip" ${state.passwordsImportConflictPolicy === "skip" ? "checked" : ""} /><span>${escapeHtml(t("pw.mgr.import_policy_skip"))}</span></label>
                  <label class="pw-check"><input type="radio" name="pw-imp-policy" value="overwrite" ${state.passwordsImportConflictPolicy === "overwrite" ? "checked" : ""} /><span>${escapeHtml(t("pw.mgr.import_policy_overwrite"))}</span></label>
                  <label class="pw-check"><input type="radio" name="pw-imp-policy" value="keep_both" ${state.passwordsImportConflictPolicy === "keep_both" ? "checked" : ""} /><span>${escapeHtml(t("pw.mgr.import_policy_both"))}</span></label>
                </div>
                ${
                  prev.has_source_file
                    ? `<label class="pw-check"><input id="pw-import-shred-check" type="checkbox" ${state.passwordsImportShred ? "checked" : ""} /><span>${escapeHtml(t("pw.mgr.import_shred_csv"))}</span></label>`
                    : ""
                }
                <div class="table-wrap">
                  <table class="table">
                    <thead><tr><th>${escapeHtml(t("pw.mgr.field_title"))}</th><th>${escapeHtml(t("pw.mgr.col_site"))}</th><th>${escapeHtml(t("pw.mgr.field_username"))}</th><th>${escapeHtml(t("pw.mgr.col_status"))}</th></tr></thead>
                    <tbody>
                      ${prev.rows
                        .slice(0, 30)
                        .map(
                          (r) =>
                            `<tr><td>${escapeHtml(r.title)}</td><td>${escapeHtml(r.origins[0] || "")}</td><td>${escapeHtml(r.username)}</td><td>${escapeHtml(r.status)}</td></tr>`
                        )
                        .join("")}
                    </tbody>
                  </table>
                </div>
                <div class="pw-form-acts">
                  <button id="pw-import-commit-btn" type="button" class="btn btn--primary" data-preview-id="${escapeHtml(prev.preview_id)}">${escapeHtml(t("pw.mgr.import_commit_btn"))}</button>
                  <button id="pw-import-discard-btn" type="button" class="btn btn--secondary" data-preview-id="${escapeHtml(prev.preview_id)}">${escapeHtml(t("common.cancel"))}</button>
                </div>
              </div>
            `
        }
      </div>
    `;
  } else if (state.passwordsMode === "export") {
    const activePid = state.knowledge.profile?.active_profile_id ?? "";
    const canDevice = activePid && deviceUnlockReady(activePid);
    rightPaneHtml = `
      <div class="pw-detail-card">
        <div class="pw-detail-head">
          <h2>${escapeHtml(t("pw.mgr.export_title"))}</h2>
          <button id="pw-mode-back-btn" type="button" class="btn btn--ghost btn--s">${escapeHtml(t("common.close"))}</button>
        </div>
        <div class="pw-warn-banner">${escapeHtml(t("pw.mgr.export_warning"))}</div>
        <div class="form-row pw-mt-3">
          <input id="pw-export-pin-input" class="input pin" type="password" inputmode="numeric" maxlength="6" autocomplete="off" placeholder="${escapeHtml(t("settings.reveal_pin_ph"))}" />
          <button id="pw-export-confirm-btn" type="button" class="btn btn--danger">${escapeHtml(t("pw.mgr.export_btn"))}</button>
          ${
            canDevice
              ? `<button id="pw-export-device-btn" type="button" class="btn btn--secondary">${escapeHtml(deviceUnlockLabel())}</button>`
              : ""
          }
        </div>
      </div>
    `;
  } else if (state.passwordsMode === "never_save") {
    rightPaneHtml = `
      <div class="pw-detail-card">
        <div class="pw-detail-head">
          <h2>${escapeHtml(t("pw.mgr.never_save_title"))}</h2>
          <button id="pw-mode-back-btn" type="button" class="btn btn--ghost btn--s">${escapeHtml(t("common.close"))}</button>
        </div>
        <p class="pw-muted">${escapeHtml(t("pw.mgr.never_save_desc"))}</p>
        ${
          state.passwordsNeverSave.length === 0
            ? `<div class="pw-muted">${escapeHtml(t("pw.mgr.never_save_empty"))}</div>`
            : `<div class="pw-never-list">
                ${state.passwordsNeverSave
                  .map(
                    (host) => `
                      <div class="pw-never-row">
                        <span class="pw-mono">${escapeHtml(host)}</span>
                        <button type="button" class="btn btn--ghost btn--s" data-remove-never-save="${escapeHtml(host)}">${escapeHtml(t("common.remove"))}</button>
                      </div>
                    `
                  )
                  .join("")}
              </div>`
        }
      </div>
    `;
  } else if (selected) {
    const revealed = state.passwordsRevealedById[selected.id];
    const copyCd =
      state.passwordsCopyCountdown && state.passwordsCopyCountdown.loginId === selected.id
        ? state.passwordsCopyCountdown
        : null;
    const isDelConfirm = state.passwordsDeleteConfirmId === selected.id;
    rightPaneHtml = `
      <div class="pw-detail-card">
        <div class="pw-detail-head">
          <div class="pw-detail-title-wrap">
            <span class="pw-avatar lg">${escapeHtml(avatarLetter(selected))}</span>
            <div>
              <h2>${escapeHtml(selected.title)}</h2>
              <div class="pw-muted">${escapeHtml(
                t("pw.mgr.used_meta", {
                  count: selected.times_used,
                  last: formatEpochDate(selected.last_used_at),
                })
              )}</div>
            </div>
          </div>
          <div class="pw-detail-acts">
            <button id="pw-detail-edit-btn" type="button" class="btn btn--secondary btn--s">${escapeHtml(t("pw.mgr.edit_btn"))}</button>
            <button id="pw-detail-delete-btn" type="button" class="btn ${isDelConfirm ? "btn--danger" : "btn--ghost"} btn--s" data-delete-login-id="${escapeHtml(selected.id)}">
              ${escapeHtml(isDelConfirm ? t("pw.mgr.confirm_delete") : t("common.delete"))}
            </button>
          </div>
        </div>
        ${selected.needs_review ? `<div class="pw-warn-banner">${escapeHtml(t("pw.mgr.needs_review_banner"))}</div>` : ""}
        ${renderReauthPromptHtml()}
        <div class="pw-detail-fields">
          <div class="pw-detail-row">
            <span class="pw-detail-lbl">${escapeHtml(t("pw.mgr.field_origins"))}</span>
            <div class="pw-origin-chips">
              ${selected.origins
                .map(
                  (orig) =>
                    `<button type="button" class="chip" data-pw-open-origin="${escapeHtml(orig)}">${escapeHtml(orig)}</button>`
                )
                .join("")}
            </div>
          </div>
          <div class="pw-detail-row">
            <span class="pw-detail-lbl">${escapeHtml(t("pw.mgr.field_username"))}</span>
            <div class="pw-secret-line">
              <span class="pw-mono">${escapeHtml(selected.username || "-")}</span>
              <button id="pw-copy-user-btn" type="button" class="btn btn--ghost btn--s" data-login-id="${escapeHtml(selected.id)}">
                ${escapeHtml(copyCd?.field === "username" ? t("common.copied") : t("common.copy"))}
              </button>
            </div>
          </div>
          <div class="pw-detail-row">
            <span class="pw-detail-lbl">${escapeHtml(t("pw.mgr.field_password"))}</span>
            <div class="pw-secret-line">
              <span class="pw-mono">${escapeHtml(revealed ? revealed.password : "••••••••••••")}</span>
              <button id="pw-reveal-pw-btn" type="button" class="btn btn--ghost btn--s" data-login-id="${escapeHtml(selected.id)}">
                ${escapeHtml(revealed ? t("pw.mgr.hide_btn") : t("pw.mgr.reveal_btn"))}
              </button>
              <button id="pw-copy-pw-btn" type="button" class="btn btn--secondary btn--s" data-login-id="${escapeHtml(selected.id)}">
                ${escapeHtml(
                  copyCd?.field === "password"
                    ? t("pw.mgr.copied_clears_in", { secs: copyCd.remainingSecs })
                    : t("pw.mgr.copy_pw_btn")
                )}
              </button>
            </div>
          </div>
          ${
            selected.notes
              ? `
                <div class="pw-detail-row">
                  <span class="pw-detail-lbl">${escapeHtml(t("pw.mgr.field_notes"))}</span>
                  <div class="pw-notes-text">${escapeHtml(selected.notes)}</div>
                </div>
              `
              : ""
          }
          <div class="pw-detail-row">
            <span class="pw-detail-lbl">${escapeHtml(t("pw.mgr.history_title", { count: selected.history_count }))}</span>
            ${
              selected.history_count === 0
                ? `<div class="pw-muted">${escapeHtml(t("pw.mgr.history_empty"))}</div>`
                : revealed && revealed.history.length > 0
                  ? `<div class="pw-hist-list">${revealed.history
                      .map(
                        (h) =>
                          `<div class="pw-hist-item"><code class="pw-mono">${escapeHtml(h.password)}</code><span class="pw-muted">${escapeHtml(formatEpochDate(h.changed_at))}</span></div>`
                      )
                      .join("")}</div>`
                  : `<div class="pw-muted">${escapeHtml(t("pw.mgr.history_reveal_hint"))}</div>`
            }
          </div>
        </div>
      </div>
    `;
  } else {
    rightPaneHtml = `
      <div class="pw-empty-card">
        <div class="pw-empty-icon">${icon("lock", "ico")}</div>
        <h2>${escapeHtml(t("pw.mgr.empty_title"))}</h2>
        <p class="pw-muted">${escapeHtml(t("pw.mgr.empty_desc"))}</p>
        <button id="pw-empty-add-btn" type="button" class="btn btn--primary">${escapeHtml(t("pw.mgr.add_btn"))}</button>
      </div>
    `;
  }

  return `
    <div class="kb-page pw-page">
      <div class="pw-shell">
        <div class="pw-toolbar">
          <div class="pw-toolbar-left">
            <input id="pw-search-input" class="input" type="search" value="${escapeHtml(state.passwordsQuery)}" placeholder="${escapeHtml(t("pw.mgr.search_ph"))}" />
            <select id="pw-sort-select" class="input pw-sort-select">
              <option value="recent"${state.passwordsSort === "recent" ? " selected" : ""}>${escapeHtml(t("pw.mgr.sort_recent"))}</option>
              <option value="alpha"${state.passwordsSort === "alpha" ? " selected" : ""}>${escapeHtml(t("pw.mgr.sort_alpha"))}</option>
              <option value="most_used"${state.passwordsSort === "most_used" ? " selected" : ""}>${escapeHtml(t("pw.mgr.sort_most_used"))}</option>
            </select>
          </div>
          <div class="pw-toolbar-acts">
            <button id="pw-add-btn" type="button" class="btn btn--primary btn--s">${escapeHtml(t("pw.mgr.add_btn"))}</button>
            <button id="pw-import-open-btn" type="button" class="btn btn--secondary btn--s">${escapeHtml(t("pw.mgr.import_btn"))}</button>
            <button id="pw-export-open-btn" type="button" class="btn btn--secondary btn--s">${escapeHtml(t("pw.mgr.export_open_btn"))}</button>
            <button id="pw-never-open-btn" type="button" class="btn btn--ghost btn--s">${escapeHtml(t("pw.mgr.never_btn", { count: state.passwordsNeverSave.length }))}</button>
          </div>
        </div>
        ${state.passwordsStatusMsg ? `<div class="pw-status-banner">${escapeHtml(state.passwordsStatusMsg)}</div>` : ""}
        <div class="pw-split">
          <div class="pw-list" role="listbox" aria-label="${escapeHtml(t("pw.mgr.list_aria"))}">
            ${
              items.length === 0
                ? `<div class="pw-list-empty">${escapeHtml(tCount("pw.mgr.count_items", 0))}</div>`
                : items
                    .map((entry) => {
                      const isSel = entry.id === activeId && state.passwordsMode === "view";
                      return `
                        <button type="button" class="pw-list-item ${isSel ? "is-selected" : ""}" data-select-login-id="${escapeHtml(entry.id)}" role="option" aria-selected="${isSel}">
                          <span class="pw-avatar">${escapeHtml(avatarLetter(entry))}</span>
                          <span class="pw-list-meta">
                            <span class="pw-list-title">${escapeHtml(entry.title)}</span>
                            <span class="pw-list-sub">${escapeHtml(entry.username || entry.origins[0] || "")}</span>
                          </span>
                          ${entry.needs_review ? `<span class="badge soft">${escapeHtml(t("pw.mgr.review_short"))}</span>` : ""}
                        </button>
                      `;
                    })
                    .join("")
            }
          </div>
          <div class="pw-detail-pane">
            ${rightPaneHtml}
          </div>
        </div>
      </div>
    </div>
  `;
}

export function bindPasswordsLaneEvents(
  container: HTMLElement,
  actions: PasswordsLaneActions,
  rerender: () => void
): void {
  container.querySelector("#pw-unlock-vault-btn")?.addEventListener("click", () => {
    actions.onUnlockProfile();
  });

  const searchInp = container.querySelector("#pw-search-input") as HTMLInputElement | null;
  searchInp?.addEventListener("input", () => {
    const pos = searchInp.selectionStart ?? searchInp.value.length;
    state.passwordsQuery = searchInp.value;
    rerender();
    const nextInp = container.querySelector("#pw-search-input") as HTMLInputElement | null;
    if (nextInp) {
      nextInp.focus();
      try {
        nextInp.setSelectionRange(pos, pos);
      } catch {
        // Ignore selection error on input types that disallow it
      }
    }
  });

  const sortSel = container.querySelector("#pw-sort-select") as HTMLSelectElement | null;
  sortSel?.addEventListener("change", () => {
    state.passwordsSort = (sortSel.value as "recent" | "alpha" | "most_used") || "recent";
    void actions.onRefresh();
  });

  container.querySelector("#pw-add-btn")?.addEventListener("click", () => {
    state.passwordsMode = "add";
    state.passwordsGenDraft = null;
    state.passwordsReauthPromptFor = null;
    state.passwordsDeleteConfirmId = null;
    rerender();
  });
  container.querySelector("#pw-empty-add-btn")?.addEventListener("click", () => {
    state.passwordsMode = "add";
    state.passwordsGenDraft = null;
    rerender();
  });
  container.querySelector("#pw-import-open-btn")?.addEventListener("click", () => {
    state.passwordsMode = "import";
    state.passwordsReauthPromptFor = null;
    rerender();
  });
  container.querySelector("#pw-export-open-btn")?.addEventListener("click", () => {
    state.passwordsMode = "export";
    state.passwordsReauthPromptFor = null;
    rerender();
  });
  container.querySelector("#pw-never-open-btn")?.addEventListener("click", () => {
    state.passwordsMode = "never_save";
    state.passwordsReauthPromptFor = null;
    rerender();
  });
  container.querySelector("#pw-mode-back-btn")?.addEventListener("click", () => {
    state.passwordsMode = "view";
    rerender();
  });

  container.querySelectorAll("[data-select-login-id]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = (btn as HTMLElement).getAttribute("data-select-login-id") || "";
      if (!id) return;
      state.passwordsSelectedId = id;
      state.passwordsMode = "view";
      state.passwordsReauthPromptFor = null;
      state.passwordsDeleteConfirmId = null;
      rerender();
    });
  });

  container.querySelectorAll("[data-pw-open-origin]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const u = (btn as HTMLElement).getAttribute("data-pw-open-origin") || "";
      if (u) actions.onOpenOriginUrl(u, extractDomain(u));
    });
  });

  container.querySelector("#pw-detail-edit-btn")?.addEventListener("click", () => {
    state.passwordsMode = "edit";
    state.passwordsGenDraft = null;
    state.passwordsDeleteConfirmId = null;
    rerender();
  });

  container.querySelector("#pw-detail-delete-btn")?.addEventListener("click", () => {
    const id = (container.querySelector("#pw-detail-delete-btn") as HTMLElement | null)?.getAttribute("data-delete-login-id") || "";
    if (!id) return;
    if (state.passwordsDeleteConfirmId !== id) {
      state.passwordsDeleteConfirmId = id;
      rerender();
      return;
    }
    state.passwordsDeleteConfirmId = null;
    void actions.onDeleteLogin(id);
  });

  container.querySelector("#pw-reveal-pw-btn")?.addEventListener("click", () => {
    const id = (container.querySelector("#pw-reveal-pw-btn") as HTMLElement | null)?.getAttribute("data-login-id") || "";
    if (!id) return;
    if (state.passwordsRevealedById[id]) {
      delete state.passwordsRevealedById[id];
      rerender();
      return;
    }
    void actions.onRevealLogin(id).then((res) => {
      if (res.reauthRequired) {
        state.passwordsReauthPromptFor = { action: "reveal", loginId: id };
      } else if (res.error) {
        state.passwordsStatusMsg = res.error;
      }
      rerender();
    });
  });

  container.querySelector("#pw-copy-user-btn")?.addEventListener("click", () => {
    const id = (container.querySelector("#pw-copy-user-btn") as HTMLElement | null)?.getAttribute("data-login-id") || "";
    if (id) void actions.onCopyText(id, "username");
  });

  container.querySelector("#pw-copy-pw-btn")?.addEventListener("click", () => {
    const id = (container.querySelector("#pw-copy-pw-btn") as HTMLElement | null)?.getAttribute("data-login-id") || "";
    if (!id) return;
    void actions.onCopyText(id, "password").then((res) => {
      if (res.reauthRequired) {
        state.passwordsReauthPromptFor = { action: "copy", loginId: id };
        rerender();
      } else if (res.error) {
        state.passwordsStatusMsg = res.error;
        rerender();
      }
    });
  });

  // Re-auth prompt handlers
  container.querySelector("#pw-reauth-cancel-btn")?.addEventListener("click", () => {
    state.passwordsReauthPromptFor = null;
    rerender();
  });
  const completeReauth = async (pin: string) => {
    const req = state.passwordsReauthPromptFor;
    const authRes = await actions.onReauthWithPin(pin);
    if (!authRes.ok) {
      if (state.passwordsReauthPromptFor) {
        state.passwordsReauthPromptFor.pinError = authRes.error || t("pw.mgr.reauth_failed");
      }
      rerender();
      return;
    }
    state.passwordsReauthPromptFor = null;
    if (req?.action === "reveal" && req.loginId) {
      await actions.onRevealLogin(req.loginId, pin);
    } else if (req?.action === "copy" && req.loginId) {
      await actions.onCopyText(req.loginId, "password", pin);
    }
    rerender();
  };
  container.querySelector("#pw-reauth-submit-btn")?.addEventListener("click", () => {
    const pin = (container.querySelector("#pw-reauth-pin-input") as HTMLInputElement | null)?.value.trim() || "";
    if (pin) void completeReauth(pin);
  });
  container.querySelector("#pw-reauth-device-btn")?.addEventListener("click", () => {
    const activePid = state.knowledge.profile?.active_profile_id ?? "";
    if (!activePid) return;
    void devicePromptForPin(activePid).then((res) => {
      if (res.ok) {
        void completeReauth(res.pin);
      } else if (state.passwordsReauthPromptFor) {
        state.passwordsReauthPromptFor.pinError = t("pw.mgr.reauth_failed");
        rerender();
      }
    });
  });

  // Add/Edit form handlers
  container.querySelector("#pw-form-cancel-btn")?.addEventListener("click", () => {
    state.passwordsMode = "view";
    state.passwordsGenDraft = null;
    rerender();
  });
  container.querySelector("#pw-form-cancel-btn-2")?.addEventListener("click", () => {
    state.passwordsMode = "view";
    state.passwordsGenDraft = null;
    rerender();
  });
  container.querySelector("#pw-form-save-btn")?.addEventListener("click", () => {
    const saveBtn = container.querySelector("#pw-form-save-btn") as HTMLElement | null;
    const editId = saveBtn?.getAttribute("data-edit-id") || "";
    const title = (container.querySelector("#pw-form-title") as HTMLInputElement | null)?.value.trim() || "";
    const originsRaw = (container.querySelector("#pw-form-origins") as HTMLInputElement | null)?.value || "";
    const origins = originsRaw
      .split(/[,\n]+/)
      .map((s) => s.trim())
      .filter(Boolean);
    const username = (container.querySelector("#pw-form-username") as HTMLInputElement | null)?.value.trim() || "";
    const password = (container.querySelector("#pw-form-password") as HTMLInputElement | null)?.value || "";
    const notes = (container.querySelector("#pw-form-notes") as HTMLTextAreaElement | null)?.value || "";
    if (editId) {
      void actions.onUpdateLogin({
        id: editId,
        title,
        origins,
        username,
        ...(password ? { password } : {}),
        notes,
      });
    } else {
      void actions.onCreateLogin({ title, origins, username, password, notes });
    }
  });

  // Generator controls
  const readGenOpts = () => {
    const mode = state.passwordsGenDraft?.mode ?? "random";
    const lenEl = container.querySelector("#pw-gen-len-range") as HTMLInputElement | null;
    const wordsEl = container.querySelector("#pw-gen-words-range") as HTMLInputElement | null;
    const digitsEl = container.querySelector("#pw-gen-digits") as HTMLInputElement | null;
    const symbolsEl = container.querySelector("#pw-gen-symbols") as HTMLInputElement | null;
    const ambigEl = container.querySelector("#pw-gen-ambig") as HTMLInputElement | null;
    return {
      mode,
      length: Number(lenEl?.value ?? state.passwordsGenDraft?.length ?? 20),
      wordCount: Number(wordsEl?.value ?? state.passwordsGenDraft?.wordCount ?? 4),
      digits: digitsEl ? digitsEl.checked : (state.passwordsGenDraft?.digits ?? true),
      symbols: symbolsEl ? symbolsEl.checked : (state.passwordsGenDraft?.symbols ?? true),
      avoidAmbiguous: ambigEl ? ambigEl.checked : (state.passwordsGenDraft?.avoidAmbiguous ?? false),
    };
  };
  container.querySelectorAll("[data-pw-gen-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const m = ((btn as HTMLElement).getAttribute("data-pw-gen-mode") || "random") as "random" | "passphrase";
      const cur = readGenOpts();
      void actions.onGeneratePassword({ ...cur, mode: m });
    });
  });
  container.querySelector("#pw-gen-run-btn")?.addEventListener("click", () => {
    void actions.onGeneratePassword(readGenOpts());
  });

  // CSV Import controls
  container.querySelector("#pw-import-pick-btn")?.addEventListener("click", () => {
    void actions.onPickAndPreviewCsv();
  });
  container.querySelector("#pw-import-web-file")?.addEventListener("change", (ev) => {
    const f = (ev.target as HTMLInputElement).files?.[0];
    if (f) {
      void f.text().then((txt) => actions.onPreviewCsvText(txt));
    }
  });
  container.querySelector("#pw-import-preview-text-btn")?.addEventListener("click", () => {
    const txt = (container.querySelector("#pw-import-paste-input") as HTMLTextAreaElement | null)?.value || "";
    if (txt.trim()) void actions.onPreviewCsvText(txt);
  });
  container.querySelectorAll('input[name="pw-imp-policy"]').forEach((inp) => {
    inp.addEventListener("change", () => {
      const el = inp as HTMLInputElement;
      if (el.checked) {
        state.passwordsImportConflictPolicy = (el.value as "skip" | "overwrite" | "keep_both") || "skip";
      }
    });
  });
  const shredChk = container.querySelector("#pw-import-shred-check") as HTMLInputElement | null;
  shredChk?.addEventListener("change", () => {
    state.passwordsImportShred = shredChk.checked;
  });
  container.querySelector("#pw-import-commit-btn")?.addEventListener("click", () => {
    const pid = (container.querySelector("#pw-import-commit-btn") as HTMLElement | null)?.getAttribute("data-preview-id") || "";
    if (pid) void actions.onCommitCsvImport(pid, state.passwordsImportConflictPolicy, state.passwordsImportShred);
  });
  container.querySelector("#pw-import-discard-btn")?.addEventListener("click", () => {
    const pid = (container.querySelector("#pw-import-discard-btn") as HTMLElement | null)?.getAttribute("data-preview-id") || "";
    if (pid) void actions.onDiscardCsvImport(pid);
  });

  // Export CSV controls
  container.querySelector("#pw-export-confirm-btn")?.addEventListener("click", () => {
    const pin = (container.querySelector("#pw-export-pin-input") as HTMLInputElement | null)?.value.trim() || "";
    void actions.onExportCsv(pin);
  });
  container.querySelector("#pw-export-device-btn")?.addEventListener("click", () => {
    const activePid = state.knowledge.profile?.active_profile_id ?? "";
    if (!activePid) return;
    void devicePromptForPin(activePid).then((res) => {
      if (res.ok) {
        void actions.onExportCsv(res.pin);
      } else {
        state.passwordsStatusMsg = t("pw.mgr.reauth_failed");
        rerender();
      }
    });
  });

  // Never save list remove
  container.querySelectorAll("[data-remove-never-save]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const host = (btn as HTMLElement).getAttribute("data-remove-never-save") || "";
      if (host) void actions.onRemoveNeverSave(host);
    });
  });
}
