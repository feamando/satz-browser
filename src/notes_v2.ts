import {
  apiValidateNotesPasteAsset,
  sidecarAskNotes,
  sidecarBulkNotesAction,
  sidecarDecideNoteAssistBlock,
  sidecarFetchNoteAssetUrl,
  sidecarFetchNoteConnections,
  sidecarFetchNoteVersions,
  sidecarGetNoteDetailV2,
  sidecarImportNoteAsset,
  sidecarParseNoteLink,
  sidecarPreviewNoteAssist,
  sidecarRestoreNoteVersion,
  sidecarRunNoteAssist,
  sidecarSaveNoteV2,
  sidecarSearchNotesV2,
  sidecarUndoDeleteNotes,
} from "./api";
import { renderDisclosureHtml } from "./design-system/disclosure";
import { icon } from "./design-system/icons";
import { t, tCount } from "./i18n";
import { bindInlineProfileGateEvents, renderInlineProfileGateHtml } from "./profile_prompt";
import {
  escapeHtml,
  formatClockSecs,
  formatRelativeTime,
  getNotesEditorMode,
  isNotesShareSheetEnabled,
  isNotesWysiwygEnabled,
  MOD_LABEL,
  setNotesEditorMode,
  state,
  unlockProgressHoldsPrompt,
} from "./state";
import type {
  NoteActionItem,
  NoteBlock,
  NoteDetail,
  NoteKind,
  NoteSearchHit,
  NoteTranscriptSegment,
} from "./types";
import type { NoteExportAction, NotesViewActions } from "./notes";

export interface NotesV2Deps {
  notesAssetUrlCache: Map<string, string>;
  arrayBufferToBase64: (buf: ArrayBuffer) => string;
  importDroppedPathsToActiveNote: (
    paths: string[],
    container: HTMLElement,
    actions: NotesViewActions
  ) => Promise<void>;
  ensureNotesNativeDropListener: (container: HTMLElement, actions: NotesViewActions) => void;
}

const MAX_NOTES_ASSET_BYTES = 25 * 1024 * 1024;
let v2SearchTimer: number | null = null;
let v2AutosaveTimer: number | null = null;
let v2UndoTimer: number | null = null;
let v2PendingSaveId = "";
let v2LoadedConnId = "";

type NotesEditorModule = typeof import("./notes_editor");
type MountedNotesEditorHandle = import("./notes_editor").MountedNotesEditorHandle;

let v2EditorModule: NotesEditorModule | null = null;
let v2EditorHandle: MountedNotesEditorHandle | null = null;

export interface PendingNoteSaveSnapshot {
  note_id: string;
  title: string;
  notes_body: string;
  blocks: NoteBlock[];
  tags: string[];
  kind?: NoteKind;
  schema_version: number;
  transcript?: NoteTranscriptSegment[];
}

let v2PendingPayload: PendingNoteSaveSnapshot | null = null;

export function updateNotesSaveStatusPill(label: string, isErr = false): void {
  updateV2SaveStatus(label, isErr);
}

export function capturePendingNoteSave(): PendingNoteSaveSnapshot | null {
  if (v2AutosaveTimer !== null) {
    window.clearTimeout(v2AutosaveTimer);
    v2AutosaveTimer = null;
  }
  const pendingId = v2PendingSaveId;
  v2PendingSaveId = "";
  const captured = v2PendingPayload;
  v2PendingPayload = null;
  if (!captured && !pendingId) {
    return null;
  }
  const active = state.notesActiveDetail;
  const titleEl = document.getElementById("notes-title-input") as HTMLInputElement | null;
  const bodyEl = document.getElementById("notes-body-editor") as HTMLTextAreaElement | null;
  const targetId = captured?.note_id || pendingId || active?.note_id || "";
  if (!targetId) return null;
  const liveTitle = titleEl?.value.trim() || captured?.title || active?.title || t("notes.untitled");
  const liveBody =
    typeof bodyEl?.value === "string"
      ? bodyEl.value
      : captured?.notes_body ?? active?.notes_body ?? "";
  if (active && active.note_id === targetId) {
    active.title = liveTitle;
    active.notes_body = liveBody;
  }
  return {
    note_id: targetId,
    title: liveTitle,
    notes_body: liveBody,
    blocks:
      captured?.blocks ??
      (active ? buildUpdatedBlocksFromDetail(active, { notes_body: liveBody }) : []),
    tags: captured?.tags ?? [...(active?.tags ?? [])],
    kind: captured?.kind ?? active?.kind ?? "note",
    schema_version: 2,
  };
}

export async function flushPendingNoteSaveV2(): Promise<void> {
  const snap = capturePendingNoteSave();
  if (!snap) return;
  const res = await sidecarSaveNoteV2(snap);
  if (res.ok && res.note && state.notesActiveDetail?.note_id === res.note.note_id) {
    state.notesActiveDetail = res.note;
  }
}

const SENSITIVE_REASON_KEY_MAP: Record<string, Parameters<typeof t>[0]> = {
  passport: "notes.export.reason_passport",
  national_id: "notes.export.reason_national_id",
  tax_id: "notes.export.reason_tax_id",
  iban: "notes.export.reason_iban",
  payment_card: "notes.export.reason_payment_card",
  secret: "notes.export.reason_secret",
  password: "notes.export.reason_password",
  mrz: "notes.export.reason_mrz",
  health: "notes.export.reason_health",
  banking: "notes.export.reason_banking",
  legal: "notes.export.reason_legal",
};

function formatSensitiveReasonWords(raw: string): string {
  const parts = String(raw || "")
    .split(",")
    .map((p) => p.trim().toLowerCase())
    .filter(Boolean);
  const out: string[] = [];
  const seen = new Set<string>();
  for (const code of parts) {
    const label = t(SENSITIVE_REASON_KEY_MAP[code] || "notes.export.reason_default");
    if (!seen.has(label)) {
      seen.add(label);
      out.push(label);
    }
  }
  return out.join(", ");
}
let v2EditorLoading = false;
let v2EditorLoadFailed = false;
let v2EditorHasMdBlocks = false;
let v2ForceReloadNoteId = "";
let v2MarkdownDirtyNoteId = "";

function bodyHasInlineDivider(body: string): boolean {
  return /(?:^|\n)\s*(?:---|\*\*\*|___)\s*(?:\n|$)/.test(body || "");
}

function isLegacyCardBlock(b: NoteBlock, body: string): boolean {
  if (b.type === "table") {
    return Array.isArray(b.headers) || Array.isArray(b.rows);
  }
  if (b.type === "divider") {
    return !bodyHasInlineDivider(body);
  }
  return false;
}

export function destroyNotesBodyEditorIfActive(): void {
  if (v2EditorHandle) {
    v2EditorHandle.destroy();
    v2EditorHandle = null;
  }
  v2EditorHasMdBlocks = false;
  v2ForceReloadNoteId = "";
  v2MarkdownDirtyNoteId = "";
}

function isRichEditorMountedForCurrentNote(): boolean {
  const detail = state.notesActiveDetail;
  return Boolean(
    isNotesWysiwygEnabled() &&
      getNotesEditorMode() === "rich" &&
      !v2EditorLoadFailed &&
      detail &&
      v2EditorHandle &&
      v2EditorHandle.noteId === detail.note_id
  );
}

function fallbackApplyBodyChange(nextBody: string, emitSave = true): void {
  const detail = state.notesActiveDetail;
  if (!detail) return;
  detail.notes_body = nextBody;
  const textarea = document.getElementById("notes-body-editor") as HTMLTextAreaElement | null;
  if (textarea && textarea.value !== nextBody) {
    textarea.value = nextBody;
  }
  if (emitSave) {
    const titleEl = document.getElementById("notes-title-input") as HTMLInputElement | null;
    const rawTitle = (titleEl?.value ?? "").trim();
    const derived =
      !rawTitle && (isDefaultAutoTitle(detail.title) || Boolean(deriveTitleFromBody(detail.notes_body)))
        ? deriveTitleFromBody(nextBody)
        : "";
    detail.title = rawTitle || derived || detail.title;
    scheduleV2Save(detail, { title: detail.title, notes_body: nextBody });
  }
}

export const notesEditorApi = {
  insertMarkdownAtCursor(md: string): void {
    const detail = state.notesActiveDetail;
    if (!detail) return;
    if (isRichEditorMountedForCurrentNote() && v2EditorHandle) {
      v2EditorHandle.insertMarkdownAtCursor(md);
      return;
    }
    const ta = document.getElementById("notes-body-editor") as HTMLTextAreaElement | null;
    const cur = ta ? ta.value : detail.notes_body || "";
    const start = ta?.selectionStart ?? cur.length;
    const end = ta?.selectionEnd ?? start;
    const nextBody = cur.slice(0, start) + md + cur.slice(end);
    fallbackApplyBodyChange(nextBody, true);
    if (ta) {
      ta.focus();
      const caret = start + md.length;
      ta.setSelectionRange(caret, caret);
    }
  },
  appendMarkdown(md: string): void {
    const detail = state.notesActiveDetail;
    if (!detail) return;
    if (isRichEditorMountedForCurrentNote() && v2EditorHandle) {
      v2EditorHandle.appendMarkdown(md);
      return;
    }
    const cur = (detail.notes_body || "").trim();
    const nextBody = cur ? `${cur}\n\n${md.trim()}` : md.trim();
    fallbackApplyBodyChange(nextBody, true);
  },
  replaceAll(md: string, opts?: { emitSave?: boolean; resetHistory?: boolean }): void {
    const detail = state.notesActiveDetail;
    if (!detail) return;
    detail.notes_body = md;
    if (isRichEditorMountedForCurrentNote() && v2EditorHandle) {
      v2EditorHandle.replaceAll(md, opts);
      return;
    }
    fallbackApplyBodyChange(md, Boolean(opts?.emitSave));
  },
  focusEnd(): void {
    if (isRichEditorMountedForCurrentNote() && v2EditorHandle) {
      v2EditorHandle.focusEnd();
      return;
    }
    const ta = document.getElementById("notes-body-editor") as HTMLTextAreaElement | null;
    if (ta) {
      ta.focus();
      const len = ta.value.length;
      ta.setSelectionRange(len, len);
    }
  },
  openInsertMenu(anchorEl: HTMLElement): void {
    if (isRichEditorMountedForCurrentNote() && v2EditorHandle) {
      v2EditorHandle.openInsertMenu(anchorEl);
    }
  },
  refreshKnownNotes(): void {
    if (isRichEditorMountedForCurrentNote() && v2EditorHandle) {
      v2EditorHandle.refreshKnownNotes();
    }
  },
};

function isDefaultAutoTitle(title: string): boolean {
  return /^Note \d{4}-\d{2}-\d{2}(?:-\d+)?$/i.test((title || "").trim());
}

function deriveTitleFromBody(body: string): string {
  for (const rawLine of (body || "").split("\n")) {
    const clean = rawLine.replace(/^#+\s*|^- \[[ x]\]\s*/i, "").trim();
    if (clean) return clean.slice(0, 80);
  }
  return "";
}

function kindLabel(kind: string): string {
  const k = (kind || "note").toLowerCase();
  if (k === "meeting") return t("notes.kind_meeting");
  if (k === "voice") return t("notes.kind_voice");
  if (k === "capture") return t("notes.kind_capture");
  return t("notes.kind_note");
}

function updateV2SaveStatus(label: string, isErr = false): void {
  state.notesSaveStatus = label;
  const el = document.getElementById("notes-save-status");
  if (el) {
    el.textContent = label;
    el.classList.toggle("is-err", isErr);
  }
}

export function renderV2TranscriptSegmentsHtml(
  segments: NoteTranscriptSegment[],
  isLiveRecording: boolean
): string {
  if (!segments || segments.length === 0) {
    return `<div class="muted">${escapeHtml(
      isLiveRecording ? t("notes.transcript_listening") : t("notes.transcript_empty")
    )}</div>`;
  }
  return segments
    .map((seg) => {
      const spk = seg.speaker || "You";
      const spkCls = spk.toLowerCase() === "meeting" ? "meeting" : "you";
      return `
        <div class="nv2-seg-row">
          <span class="nv2-seg-ts">${escapeHtml(seg.ts_label || formatClockSecs(seg.ts_secs))}</span>
          <span class="badge ${spkCls}">${escapeHtml(spk)}</span>
          <span class="nv2-seg-txt">${escapeHtml(seg.text)}</span>
        </div>
      `;
    })
    .join("");
}

export function appendLiveSegmentToNotesV2Dom(noteId: string, seg: NoteTranscriptSegment): void {
  const detail = state.notesActiveDetail;
  if (!detail || detail.note_id !== noteId) return;
  detail.transcript = [...(detail.transcript || []), seg];
  state.notesTranscriptOpen = true;
  const disc = document.getElementById("nv2-transcript");
  if (disc) {
    disc.classList.add("is-open");
    const trig = disc.querySelector(".disc-trigger");
    trig?.setAttribute("aria-expanded", "true");
  }
  const listEl = document.getElementById("nv2-transcript-list");
  if (!listEl) return;
  const isRec =
    Boolean(state.audioRecording) &&
    state.audioRecording?.note_id === noteId &&
    (state.audioRecording?.state === "recording" || state.audioRecording?.state === "paused");
  listEl.innerHTML = renderV2TranscriptSegmentsHtml(detail.transcript, isRec);
  listEl.scrollTop = listEl.scrollHeight;
}

function renderLinksHtml(detail: NoteDetail): string {
  const links = detail.links ?? [];
  if (links.length === 0) return "";
  return links
    .map((lnk) => {
      const isFailed = lnk.status === "failed";
      const isPending = lnk.status === "pending";
      const badgeCls = isFailed ? "danger" : isPending ? "warn" : "good";
      const badgeText = isFailed
        ? t("notes.link_failed")
        : isPending
          ? t("notes.link_reading")
          : t("notes.link_offline_badge");
      return `
        <div class="nv2-link-card" data-note-link-id="${escapeHtml(lnk.link_id || lnk.url)}">
          <div class="nv2-link-main">
            <div class="nv2-link-site">
              <span>${escapeHtml(lnk.site || lnk.url)}</span>
              <span class="badge ${badgeCls}">${escapeHtml(badgeText)}</span>
            </div>
            <div class="nv2-link-title">${escapeHtml(lnk.title || lnk.url)}</div>
            ${lnk.description ? `<div class="nv2-link-desc">${escapeHtml(lnk.description)}</div>` : ""}
            ${lnk.error ? `<div class="nv2-link-desc">${escapeHtml(lnk.error)}</div>` : ""}
            <div class="nv2-link-acts">
              <button type="button" class="btn btn--ghost btn--s" data-note-open-link="${escapeHtml(lnk.url)}" data-note-open-title="${escapeHtml(lnk.title || lnk.url)}">${escapeHtml(t("notes.link_open"))}</button>
              ${
                isFailed
                  ? `<button type="button" class="btn btn--secondary btn--s" data-note-retry-link="${escapeHtml(lnk.url)}">${escapeHtml(t("notes.link_retry"))}</button>`
                  : ""
              }
            </div>
          </div>
          <div class="nv2-link-thumb">${escapeHtml(lnk.image_rel_path ? "IMG" : "WEB")}</div>
        </div>
      `;
    })
    .join("");
}

function renderMediaHtml(detail: NoteDetail, deps: NotesV2Deps): string {
  const assets = detail.assets ?? [];
  if (assets.length === 0) return "";
  return `
    <div class="nv2-media-grid" id="notes-v2-assets-list">
      ${assets
        .map((ast) => {
          const cacheKey = `${detail.note_id}:${ast.asset_id}`;
          const blobUrl = deps.notesAssetUrlCache.get(cacheKey) || "";
          const kb = Math.max(1, Math.round((ast.bytes || 0) / 1024));
          const isImg = String(ast.mime || "").startsWith("image/");
          return `
            <div class="nv2-tile" data-note-asset-id="${escapeHtml(ast.asset_id)}">
              <div class="nv2-tile-thumb">
                ${
                  isImg && blobUrl
                    ? `<img class="nv2-tile-img" src="${escapeHtml(blobUrl)}" alt="${escapeHtml(ast.alt || ast.original_name)}" />`
                    : `<span>${escapeHtml(ast.mime)}</span>`
                }
              </div>
              <div class="nv2-tile-meta">
                <b title="${escapeHtml(ast.original_name || ast.rel_path)}">${escapeHtml(ast.original_name || ast.rel_path)}</b>
                <span>${escapeHtml(`${kb} KB`)}${isImg ? ` | ${escapeHtml(t("notes.asset_exif_stripped"))}` : ""}</span>
              </div>
            </div>
          `;
        })
        .join("")}
    </div>
  `;
}

function renderCapturesHtml(detail: NoteDetail): string {
  const captures = detail.captures ?? [];
  if (captures.length === 0) return "";
  return captures
    .map((cap) => {
      const originLbl =
        cap.origin === "chat"
          ? t("notes.capture_origin_chat")
          : cap.origin === "selection"
            ? t("notes.capture_origin_selection")
            : t("notes.capture_origin_tab");
      return `
        <blockquote class="nv2-capture-quote" data-capture-id="${escapeHtml(cap.capture_id)}">
          <p>${escapeHtml(cap.quote)}</p>
          <div class="nv2-capture-src">
            <span class="badge soft">${escapeHtml(originLbl)}</span>
            ${cap.source_title ? `<span>${escapeHtml(cap.source_title)}</span>` : ""}
            ${
              cap.source_url
                ? `<button type="button" class="btn btn--ghost btn--s" data-note-open-link="${escapeHtml(cap.source_url)}" data-note-open-title="${escapeHtml(cap.source_title || cap.source_url)}">${escapeHtml(t("notes.capture_open_source"))}</button>`
                : ""
            }
          </div>
        </blockquote>
      `;
    })
    .join("");
}

function renderGeneratedBlocksHtml(detail: NoteDetail): string {
  const genBlocks = (detail.blocks ?? []).filter((b) => b.type === "generated");
  if (genBlocks.length === 0) return "";
  return genBlocks
    .map((blk) => {
      const bid = String(blk.block_id || "");
      const model = String(blk.model || "local");
      const src = String(blk.source || "local");
      const act = String(blk.action || "summarize");
      const kept = Boolean(blk.kept);
      const bodyTxt = String(blk.content || blk.text || "");
      return `
        <section class="nv2-gen-block" data-gen-block-id="${escapeHtml(bid)}">
          <div class="nv2-gen-head">
            <span class="badge ${kept ? "good" : "soft"}">${escapeHtml(
              kept ? t("notes.assist_kept_badge") : t("notes.assist_gen_badge")
            )}</span>
            <span class="nv2-gen-prov">${escapeHtml(`${act} | ${model} (${src})`)}</span>
            <div class="nv2-gen-acts">
              ${
                !kept
                  ? `<button type="button" class="btn btn--s" data-nv2-gen-decide="keep" data-nv2-gen-id="${escapeHtml(bid)}">${escapeHtml(t("notes.assist_keep"))}</button>`
                  : ""
              }
              <button type="button" class="btn btn--ghost btn--s" data-nv2-gen-decide="discard" data-nv2-gen-id="${escapeHtml(bid)}">${escapeHtml(t("notes.assist_discard"))}</button>
              <button type="button" class="btn btn--ghost btn--s" data-nv2-gen-decide="undo" data-nv2-gen-id="${escapeHtml(bid)}">${escapeHtml(t("notes.assist_undo"))}</button>
            </div>
          </div>
          <div class="nv2-gen-body">${escapeHtml(bodyTxt)}</div>
        </section>
      `;
    })
    .join("");
}

function renderExtraStructuralBlocksHtml(detail: NoteDetail): string {
  const body = detail.notes_body || "";
  const extras = (detail.blocks ?? []).filter((b) => isLegacyCardBlock(b, body));
  if (extras.length === 0) return "";
  return extras
    .map((b) => {
      if (b.type === "divider") {
        return `<hr class="nv2-divider" />`;
      }
      const headers = Array.isArray(b.headers) ? (b.headers as unknown[]) : [];
      const rows = Array.isArray(b.rows) ? (b.rows as unknown[][]) : [];
      if (headers.length === 0 && rows.length === 0) return "";
      return `
        <div class="nv2-block-card">
          <div class="nv2-table-wrap">
            <table class="nv2-table">
              ${
                headers.length > 0
                  ? `<thead><tr>${headers.map((h) => `<th>${escapeHtml(String(h ?? ""))}</th>`).join("")}</tr></thead>`
                  : ""
              }
              <tbody>
                ${rows
                  .map(
                    (row) =>
                      `<tr>${(Array.isArray(row) ? row : []).map((cell) => `<td>${escapeHtml(String(cell ?? ""))}</td>`).join("")}</tr>`
                  )
                  .join("")}
              </tbody>
            </table>
          </div>
        </div>
      `;
    })
    .join("");
}

function renderActionItemsBlockHtml(detail: NoteDetail): string {
  const items = detail.action_items ?? [];
  const hasVisibleBlock = items.length > 0 || state.notesInsertMode === "tag";
  if (!hasVisibleBlock && !state.notesInsertBarOpen) return "";
  if (items.length === 0) return "";
  return `
    <div class="nv2-block-card" id="nv2-actions-block">
      <div class="nv2-task-list">
        ${items
          .map(
            (item, idx) => `
          <label class="nv2-task-row ${item.done ? "done" : ""}">
            <input type="checkbox" data-note-action-toggle="${idx}" ${item.done ? "checked" : ""} />
            <span>${escapeHtml(item.text)}</span>
            <button type="button" class="ibtn ibtn--s" data-note-action-remove="${idx}" aria-label="${escapeHtml(t("common.delete"))}">${icon("x", "ico-sm")}</button>
          </label>
        `
          )
          .join("")}
      </div>
      <div class="notes-action-add-row">
        <input id="notes-new-action-input" class="input" type="text" placeholder="${escapeHtml(t("notes.add_action_placeholder"))}" />
        <button id="notes-add-action-btn" type="button" class="btn btn--s">${escapeHtml(t("common.add"))}</button>
      </div>
    </div>
  `;
}

function renderCommandResultsHtml(): string {
  const q = state.notesSearchQuery.trim();
  const askRes = state.notesAskResult;
  const hits = state.notesSearchHits ?? [];

  if (!q && !askRes) return "";

  const askHtml = askRes?.ok && askRes.content
    ? `
      <div class="nv2-ask-ans" id="nv2-ask-ans">
        <div class="nv2-meta-bar">
          <span class="badge good">${escapeHtml(t("notes.cmd_answer_badge"))}</span>
          <span class="nv2-gen-prov">${escapeHtml(askRes.model || "local")}</span>
        </div>
        <div class="nv2-gen-body">${escapeHtml(askRes.content)}</div>
        ${
          (askRes.citations?.length ?? 0) > 0
            ? `<div class="nv2-tags-row">${(askRes.citations ?? [])
                .map(
                  (c) =>
                    `<button type="button" class="nv2-cmd-cite" data-nv2-jump-note="${escapeHtml(c.note_id || c.slug)}" title="${escapeHtml(c.title)}">[${c.index}] ${escapeHtml(c.title)}</button>`
                )
                .join("")}</div>`
            : ""
        }
      </div>
    `
    : "";

  const showHits: NoteSearchHit[] = q
    ? hits
        .filter((h) => state.notesTypeFilter === "all" || h.hit_type === state.notesTypeFilter)
        .slice(0, 12)
    : [];

  if (!askHtml && showHits.length === 0) return "";
  const activeIdx = Math.max(0, Math.min(state.notesCmdSelectedIdx, Math.max(0, showHits.length - 1)));

  return `
    <div class="nv2-cmd-results" id="nv2-cmd-results" role="listbox">
      ${askHtml}
      ${showHits
        .map(
          (h, idx) => `
        <button
          type="button"
          class="nv2-cmd-hit ${idx === activeIdx ? "is-active" : ""}"
          data-nv2-hit-idx="${idx}"
          data-nv2-hit-type="${escapeHtml(h.hit_type)}"
          data-nv2-hit-note="${escapeHtml(h.note_id || h.slug)}"
          data-nv2-hit-tag="${escapeHtml(h.tags?.[0] || "")}"
          data-nv2-hit-url="${escapeHtml(h.url || "")}"
        >
          <span class="badge soft">${escapeHtml(h.badge || h.hit_type)}</span>
          <span class="nv2-cmd-ttl">
            <strong>${escapeHtml(h.title)}</strong>
            ${h.excerpt ? `<span class="muted"> - ${escapeHtml(h.excerpt)}</span>` : ""}
          </span>
        </button>
      `
        )
        .join("")}
    </div>
  `;
}

function buildUpdatedBlocksFromDetail(
  detail: NoteDetail,
  overrides?: {
    notes_body?: string;
    appendBlocks?: NoteBlock[];
  }
): NoteBlock[] {
  const existing = [...(detail.blocks ?? [])];
  const body = (overrides?.notes_body ?? detail.notes_body ?? "").trim();
  const nonText = existing.filter((b) => {
    if (b.type === "text") return false;
    if (b.type === "table" || b.type === "divider") {
      return isLegacyCardBlock(b, body);
    }
    return true;
  });
  const nextBlocks: NoteBlock[] = body ? [{ type: "text", text: body }, ...nonText] : [...nonText];
  if (overrides?.appendBlocks?.length) {
    nextBlocks.push(...overrides.appendBlocks);
  }
  return nextBlocks;
}

function scheduleV2Save(
  detail: NoteDetail,
  overrides: { title?: string; notes_body?: string },
  onSaved?: (saved: NoteDetail) => void
): void {
  if (v2AutosaveTimer !== null) {
    window.clearTimeout(v2AutosaveTimer);
  }
  v2PendingSaveId = detail.note_id;
  const draftBody = overrides.notes_body ?? detail.notes_body;
  const draftTitle = overrides.title ?? detail.title;
  v2PendingPayload = {
    note_id: detail.note_id,
    title: draftTitle,
    notes_body: draftBody,
    blocks: buildUpdatedBlocksFromDetail(detail, { notes_body: draftBody }),
    tags: [...(detail.tags ?? [])],
    kind: detail.kind,
    schema_version: 2,
  };
  updateV2SaveStatus(t("notes.status_saving"));
  v2AutosaveTimer = window.setTimeout(() => {
    v2AutosaveTimer = null;
    const latest = state.notesActiveDetail;
    if (!latest || latest.note_id !== v2PendingSaveId) return;
    const newBody = overrides.notes_body ?? latest.notes_body;
    const newBlocks = buildUpdatedBlocksFromDetail(latest, { notes_body: newBody });
    const payload: PendingNoteSaveSnapshot = {
      note_id: latest.note_id,
      title: overrides.title ?? latest.title,
      notes_body: newBody,
      blocks: newBlocks,
      tags: [...(latest.tags ?? [])],
      kind: latest.kind,
      schema_version: 2,
    };
    v2PendingPayload = payload;
    void sidecarSaveNoteV2(payload).then((res) => {
      if (v2PendingPayload === payload) {
        v2PendingPayload = null;
        if (v2PendingSaveId === latest.note_id) {
          v2PendingSaveId = "";
        }
      }
      if (res.ok && res.note) {
        if (state.notesActiveDetail?.note_id === res.note.note_id) {
          state.notesActiveDetail = res.note;
        }
        state.notesList = state.notesList.map((n) =>
          n.note_id === res.note!.note_id ? { ...n, ...res.note! } : n
        );
        updateV2SaveStatus(t("notes.status_saved"));
        onSaved?.(res.note);
      } else {
        updateV2SaveStatus(t("notes.status_error"), true);
      }
    });
  }, 550);
}

export async function refreshNotesV2Workspace(preserveSelection = true): Promise<void> {
  state.notesLoading = true;
  const kindArg =
    state.notesKindFilter && state.notesKindFilter !== "all" && state.notesKindFilter !== "pinned"
      ? state.notesKindFilter
      : "";
  const scopeArg =
    state.notesTypeFilter !== "all" && state.notesTypeFilter !== "tag"
      ? [state.notesTypeFilter]
      : undefined;
  const res = await sidecarSearchNotesV2({
    query: state.notesSearchQuery,
    types: scopeArg,
    kind: kindArg,
    tag: state.notesTagFilter,
    pinned: state.notesKindFilter === "pinned" || state.notesFilterMode === "pinned",
    limit: 80,
    offset: 0,
  });
  state.notesLoading = false;
  state.notesList = res.notes ?? [];
  state.notesSearchHits = res.hits ?? [];
  state.notesSearchTypeCounts = res.type_counts ?? {};
  state.notesAvailableTags = res.tags ?? [];
  state.notesCounts = res.counts ?? { all: 0, meeting: 0, thought: 0, manual: 0, pinned: 0 };
  state.notesTotalCount = res.counts?.all ?? res.total ?? 0;

  if (res.locked) {
    state.notesActiveDetail = null;
    state.notesSelectedId = null;
    return;
  }

  const wantedId =
    preserveSelection && state.notesSelectedId
      ? state.notesSelectedId
      : state.notesList[0]?.note_id ?? null;

  if (wantedId) {
    state.notesSelectedId = wantedId;
    const detRes = await sidecarGetNoteDetailV2(wantedId);
    if (detRes.ok && detRes.note) {
      const prev = state.notesActiveDetail;
      if (
        prev &&
        prev.note_id === detRes.note.note_id &&
        prev.raw_markdown !== detRes.note.raw_markdown &&
        v2AutosaveTimer === null &&
        Math.abs((detRes.note.updated_at || 0) - (prev.updated_at || 0)) > 1
      ) {
        state.notesExternalEditBanner = detRes.note.md_rel_path || "disk";
      }
      state.notesActiveDetail = detRes.note;
    } else if (state.notesList[0]?.note_id) {
      state.notesSelectedId = state.notesList[0].note_id;
      const firstDet = await sidecarGetNoteDetailV2(state.notesList[0].note_id);
      state.notesActiveDetail = firstDet.ok ? (firstDet.note ?? null) : null;
    } else {
      state.notesActiveDetail = null;
    }
  } else {
    state.notesSelectedId = null;
    state.notesActiveDetail = null;
  }
}

export function renderNotesV2View(
  container: HTMLElement,
  actions: NotesViewActions,
  deps: NotesV2Deps
): void {
  const profile = state.knowledge.profile;
  // v0.45: the gate keeps streaming the unlock rows until the hand-off rule fires.
  const isUnlocked = Boolean(profile?.unlocked && profile?.active_profile) && !unlockProgressHoldsPrompt();

  if (!isUnlocked) {
    destroyNotesBodyEditorIfActive();
    container.innerHTML = `
      <div class="notes-shell">
        <div class="drives-head-bar">
          <div class="notes-title-wrap">
            ${icon("doc", "ico-sm")}
            <strong>${escapeHtml(t("common.notes"))}</strong>
          </div>
        </div>
        ${renderInlineProfileGateHtml({
          iconName: "doc",
          subtitle: t("notes.locked_desc"),
        })}
      </div>
    `;
    bindInlineProfileGateEvents(container, {
      onUnlockProfile: actions.onUnlockProfile,
      onUnlockProfileKeychain: actions.onUnlockProfileKeychain,
      onCreateProfile: actions.onCreateProfile,
      onImportProfileFile: actions.onImportProfileFile,
    });
    return;
  }

  const counts = state.notesCounts ?? { all: 0, meeting: 0, thought: 0, manual: 0, pinned: 0 };
  const kindFilters: Array<{ id: "all" | NoteKind | "pinned"; label: string; title?: string }> = [
    { id: "all", label: t("notes.kind_all") },
    { id: "note", label: t("notes.kind_note") },
    { id: "meeting", label: t("notes.kind_meeting") },
    { id: "voice", label: t("notes.kind_voice") },
    { id: "capture", label: t("notes.kind_capture"), title: t("notes.kind_capture_title") },
    { id: "pinned", label: t("notes.kind_pinned"), title: t("notes.kind_pinned_title") },
  ];

  const cmdScopes: Array<{ id: "all" | "note" | "link" | "capture" | "asset" | "transcript" | "brain"; label: string }> = [
    { id: "all", label: t("notes.cmd_scope_all") },
    { id: "note", label: t("notes.cmd_scope_note") },
    { id: "link", label: t("notes.cmd_scope_link") },
    { id: "capture", label: t("notes.cmd_scope_capture") },
    { id: "asset", label: t("notes.cmd_scope_asset") },
    { id: "transcript", label: t("notes.cmd_scope_transcript") },
    { id: "brain", label: t("notes.cmd_scope_brain") },
  ];

  const detail = state.notesActiveDetail;
  const wysiwygEnabled = isNotesWysiwygEnabled();
  const editorMode = getNotesEditorMode();
  const wantRichEditor = Boolean(wysiwygEnabled && editorMode === "rich" && detail && !v2EditorLoadFailed);

  // Preserve live EditorView DOM across container.innerHTML rebuilds, or destroy when switching/closing notes
  if (!detail || !wysiwygEnabled) {
    destroyNotesBodyEditorIfActive();
  } else if (v2EditorHandle && v2EditorHandle.noteId !== detail.note_id) {
    destroyNotesBodyEditorIfActive();
  } else if (v2EditorHandle) {
    v2EditorHandle.detach();
  }

  const isDetailRecording = Boolean(
    detail &&
      state.audioRecording &&
      state.audioRecording.note_id === detail.note_id &&
      (state.audioRecording.state === "recording" || state.audioRecording.state === "paused")
  );
  const selectedBulkSet = new Set(state.notesBulkSelectedIds ?? []);

  const listHtml = state.notesLoading && state.notesList.length === 0
    ? `<div class="muted notes-empty-pad">${escapeHtml(t("common.loading"))}</div>`
    : state.notesList.length === 0
      ? `<div class="muted notes-empty-pad">${escapeHtml(
          state.notesSearchQuery.trim() ? t("notes.empty_search") : t("notes.empty_list")
        )}</div>`
      : state.notesList
          .map((item) => {
            const isSel = detail?.note_id === item.note_id || state.notesSelectedId === item.note_id;
            const isChecked = selectedBulkSet.has(item.note_id);
            const itemRec =
              state.audioRecording?.note_id === item.note_id &&
              (state.audioRecording.state === "recording" || state.audioRecording.state === "paused");
            const rel = item.updated_iso ? formatRelativeTime(item.updated_iso) : "";
            const openTasks = item.action_items_count ?? 0;
            const tags = (item.tags ?? []).slice(0, 3);
            return `
              <button
                type="button"
                class="nv2-row ${isSel ? "is-selected" : ""} ${isChecked ? "is-checked" : ""}"
                data-note-select="${escapeHtml(item.note_id)}"
              >
                <div class="nv2-row-top">
                  ${
                    state.notesBulkMode
                      ? `<input type="checkbox" data-nv2-bulk-check="${escapeHtml(item.note_id)}" ${isChecked ? "checked" : ""} aria-label="${escapeHtml(item.title)}" />`
                      : ""
                  }
                  <span class="badge soft">${escapeHtml(kindLabel(item.kind || item.mode))}</span>
                  ${itemRec ? `<i class="dot rec" title="${escapeHtml(t("notes.rec_badge"))}"></i>` : ""}
                  ${item.pinned ? `<span class="notes-pin-mark" title="${escapeHtml(t("common.pinned"))}">${icon("star", "ico-sm")}</span>` : ""}
                  <span class="nv2-row-date">${escapeHtml(rel)}</span>
                </div>
                <div class="nv2-row-title">${escapeHtml(item.title || t("notes.untitled"))}</div>
                ${item.snippet ? `<div class="nv2-row-snip">${escapeHtml(item.snippet)}</div>` : ""}
                ${
                  openTasks > 0 || tags.length > 0 || item.duration_secs > 0
                    ? `<div class="nv2-row-foot">
                        ${item.duration_secs > 0 ? `<span class="badge soft">${escapeHtml(formatClockSecs(item.duration_secs))}</span>` : ""}
                        ${openTasks > 0 ? `<span class="badge soft">${escapeHtml(t("notes.action_count", { count: openTasks }))}</span>` : ""}
                        ${tags.map((tg) => `<span class="badge soft">#${escapeHtml(tg)}</span>`).join("")}
                      </div>`
                    : ""
                }
              </button>
            `;
          })
          .join("");

  const insertPromptHtml =
    state.notesInsertMode === "link"
      ? `
        <div class="nv2-inline-prompt" id="nv2-link-prompt">
          <input id="nv2-link-url-input" class="input" type="url" placeholder="${escapeHtml(t("notes.link_prompt_placeholder"))}" />
          <button id="nv2-link-add-confirm" type="button" class="btn btn--primary btn--s">${escapeHtml(t("notes.link_add_btn"))}</button>
          <button id="nv2-insert-cancel" type="button" class="btn btn--ghost btn--s">${escapeHtml(t("notes.assist_cancel"))}</button>
        </div>
      `
      : state.notesInsertMode === "assist"
        ? `
          <div class="nv2-inline-prompt" id="nv2-assist-prompt">
            <button type="button" class="btn btn--s" data-nv2-assist-run="summarize">${escapeHtml(t("notes.assist_summarize"))}</button>
            <button type="button" class="btn btn--s" data-nv2-assist-run="extract_actions">${escapeHtml(t("notes.assist_actions"))}</button>
            <button type="button" class="btn btn--s" data-nv2-assist-run="draft_email">${escapeHtml(t("notes.assist_draft_email"))}</button>
            <button type="button" class="btn btn--s" data-nv2-assist-run="rewrite" data-nv2-assist-style="shorter">${escapeHtml(t("notes.assist_rewrite_shorter"))}</button>
            <button type="button" class="btn btn--s" data-nv2-assist-run="rewrite" data-nv2-assist-style="clearer">${escapeHtml(t("notes.assist_rewrite_clearer"))}</button>
            <button type="button" class="btn btn--s" data-nv2-assist-run="expand">${escapeHtml(t("notes.assist_expand"))}</button>
            <button type="button" class="btn btn--s" data-nv2-assist-run="translate">${escapeHtml(t("notes.assist_translate"))}</button>
            <button type="button" class="btn btn--s" data-nv2-assist-run="checklist">${escapeHtml(t("notes.assist_checklist"))}</button>
            <button type="button" class="btn btn--secondary btn--s" data-nv2-assist-cloud-preview="summarize">${escapeHtml(t("notes.assist_use_cloud"))}</button>
            <button id="nv2-insert-cancel" type="button" class="btn btn--ghost btn--s">${escapeHtml(t("notes.assist_cancel"))}</button>
          </div>
        `
        : "";

  const recStripHtml = isDetailRecording && state.audioRecording
    ? `
      <div class="nv2-rec-strip">
        <i class="dot rec"></i>
        <strong>${escapeHtml(t("notes.rec_badge"))} <span id="nv2-rec-timer">${escapeHtml(formatClockSecs(state.audioRecording.elapsed_secs))}</span></strong>
        <span class="badge soft">${escapeHtml(state.audioRecording.mode === "meeting" ? t("notes.rec_meeting_title") : t("notes.rec_voice_title"))}</span>
        <button id="nv2-rec-pause-btn" type="button" class="btn btn--s">${escapeHtml(
          state.audioRecording.state === "paused" ? t("notes.rec_resume") : t("notes.rec_pause")
        )}</button>
        <button id="nv2-rec-stop-btn" type="button" class="btn btn--danger btn--s">${escapeHtml(t("notes.rec_stop"))}</button>
      </div>
    `
    : "";

  const transcriptHtml = detail && ((detail.transcript?.length ?? 0) > 0 || isDetailRecording)
    ? renderDisclosureHtml({
        open: isDetailRecording || state.notesTranscriptOpen,
        title: t("notes.transcript_title"),
        count: detail.transcript?.length ?? 0,
        subtitle: detail.duration_secs > 0 ? formatClockSecs(detail.duration_secs) : undefined,
        triggerAttrs: `data-nv2-toggle-disc="transcript"`,
        containerAttrs: `id="nv2-transcript"`,
        bodyHtml: `<div id="nv2-transcript-list">${renderV2TranscriptSegmentsHtml(
          detail.transcript ?? [],
          isDetailRecording
        )}</div>`,
      })
    : "";

  const versionsList = state.notesVersions ?? [];
  const historyHtml = detail
    ? renderDisclosureHtml({
        open: state.notesHistoryOpen,
        title: t("notes.history_title"),
        count: versionsList.length,
        subtitle: tCount("notes.history_sub", versionsList.length),
        triggerAttrs: `data-nv2-toggle-disc="history"`,
        containerAttrs: `id="nv2-history"`,
        bodyHtml: versionsList.length === 0
          ? `<div class="muted">${escapeHtml(t("notes.history_empty"))}</div>`
          : versionsList
              .map(
                (v) => `
              <div class="nv2-hist-row">
                <span class="nv2-hist-meta">${escapeHtml((v.saved_iso || "").slice(0, 16).replace("T", " "))}</span>
                <span>${escapeHtml(v.summary || v.version_id)}</span>
                <button type="button" class="btn btn--s" data-nv2-restore-ver="${escapeHtml(v.version_id)}">${escapeHtml(t("notes.history_restore"))}</button>
              </div>
            `
              )
              .join(""),
      })
    : "";

  const conn = state.notesBrainConnections;
  const brainRows = [
    ...(conn?.backlinks ?? []).map(
      (b) => `
        <div class="nv2-conn-row">
          <span class="badge soft">${escapeHtml(t("notes.brain_linked_from"))}</span>
          <span>${escapeHtml(b.title)}</span>
          <button type="button" class="btn btn--ghost btn--s" data-nv2-jump-note="${escapeHtml(b.note_id || b.slug)}">${escapeHtml(t("notes.brain_open_note"))}</button>
        </div>
      `
    ),
    ...(conn?.related ?? []).map(
      (r) => `
        <div class="nv2-conn-row">
          <span class="badge soft">${escapeHtml(t("notes.brain_related"))}</span>
          <span>${escapeHtml(r.title)}</span>
          <button type="button" class="btn btn--ghost btn--s" data-nv2-jump-note="${escapeHtml(r.note_id || r.slug)}">${escapeHtml(t("notes.brain_open_note"))}</button>
          <button type="button" class="btn btn--ghost btn--s" data-nv2-wikilink="${escapeHtml(r.title)}">${escapeHtml(t("notes.brain_link_note"))}</button>
        </div>
      `
    ),
  ];
  const brainHtml = detail
    ? renderDisclosureHtml({
        open: state.notesBrainOpen && brainRows.length > 0,
        title: t("notes.brain_title"),
        count: brainRows.length,
        triggerAttrs: `data-nv2-toggle-disc="brain"`,
        containerAttrs: `id="nv2-brain"`,
        bodyHtml:
          brainRows.length > 0
            ? brainRows.join("")
            : `<div class="muted">${escapeHtml(conn?.suppressed ? t("notes.brain_suppressed") : t("notes.brain_empty"))}</div>`,
      })
    : "";

  const editorHtml = !detail
    ? `
      <div class="notes-detail-empty">
        ${icon("doc", "ico-lg")}
        <div class="notes-detail-empty-title">${escapeHtml(t("notes.select_prompt"))}</div>
        <div class="muted">${escapeHtml(t("notes.select_sub"))}</div>
      </div>
    `
    : `
      <div class="nv2-inner">
        <div class="nv2-meta-bar">
          <span class="badge soft">${escapeHtml(kindLabel(detail.kind || detail.mode))}</span>
          ${
            wysiwygEnabled
              ? `
                <div class="nv2-editor-mode-toggle" role="tablist" aria-label="${escapeHtml(t("notes.editor.mode_switch_aria"))}">
                  <button type="button" class="nv2-mode-btn ${editorMode === "rich" ? "is-active" : ""}" data-nv2-editor-mode="rich" role="tab" aria-selected="${editorMode === "rich" ? "true" : "false"}">${escapeHtml(t("notes.editor.mode_rich"))}</button>
                  <button type="button" class="nv2-mode-btn ${editorMode === "markdown" ? "is-active" : ""}" data-nv2-editor-mode="markdown" role="tab" aria-selected="${editorMode === "markdown" ? "true" : "false"}">${escapeHtml(t("notes.editor.mode_markdown"))}</button>
                </div>
              `
              : ""
          }
          <span id="notes-save-status" class="nv2-save-pill">${escapeHtml(
            v2EditorLoadFailed ? t("notes.editor.basic_fallback") : state.notesSaveStatus || t("notes.status_saved")
          )}</span>
          <span class="muted">${escapeHtml(t("notes.words_count", { count: detail.word_count }))}</span>
          ${
            wysiwygEnabled && v2EditorHasMdBlocks
              ? `<span class="nv2-md-hint">${escapeHtml(t("notes.editor.md_blocks_hint"))}</span>`
              : ""
          }
          ${
            detail.private || detail.sensitive_reasons
              ? `<span class="badge warn" id="nv2-private-chip" title="${escapeHtml(t("notes.private_chip_hint"))}">${escapeHtml(
                  detail.private ? t("notes.private_chip") : t("notes.sensitive_chip")
                )}</span>`
              : ""
          }
          <div class="nv2-editor-acts">
            <div class="nv2-share-wrap">
              <button
                id="nv2-share-btn"
                type="button"
                class="btn btn--secondary btn--s"
                aria-haspopup="menu"
                aria-expanded="${state.notesShareMenuOpen ? "true" : "false"}"
                aria-label="${escapeHtml(t("notes.export.share_aria"))}"
              >${icon("share", "ico-sm")}<span>${escapeHtml(t("notes.export.share_btn"))}</span></button>
              <div id="nv2-share-menu" class="menu ${state.notesShareMenuOpen ? "is-open" : ""}" role="menu">
                <button type="button" class="menu-item" role="menuitem" data-nv2-share-act="save-md">${escapeHtml(t("notes.export.save_md"))}</button>
                ${
                  (detail.assets ?? []).length > 0
                    ? `<button type="button" class="menu-item" role="menuitem" data-nv2-share-act="save-zip">${escapeHtml(t("notes.export.save_zip"))}</button>`
                    : ""
                }
                <button type="button" class="menu-item" role="menuitem" data-nv2-share-act="copy-md">${escapeHtml(t("notes.export.copy_md"))}</button>
                ${
                  isNotesShareSheetEnabled()
                    ? `<button type="button" class="menu-item" role="menuitem" data-nv2-share-act="native-share">${escapeHtml(t("notes.export.native_share"))}</button>`
                    : ""
                }
              </div>
            </div>
            <button id="nv2-private-btn" type="button" class="btn btn--secondary btn--s ${detail.private ? "btn--primary" : ""}" aria-pressed="${detail.private ? "true" : "false"}">${escapeHtml(
              detail.private ? t("notes.private_on") : t("notes.make_private")
            )}</button>
            <button id="nv2-pin-chat-btn" type="button" class="btn btn--secondary btn--s ${detail.chat_pinned ? "btn--primary" : ""}">${escapeHtml(
              detail.chat_pinned ? t("notes.pinned_to_chat") : t("notes.pin_to_chat")
            )}</button>
            <button id="notes-pin-btn" type="button" class="btn btn--secondary btn--s">${escapeHtml(
              detail.pinned ? t("common.unpin") : t("common.pin")
            )}</button>
            <button id="nv2-history-btn" type="button" class="btn btn--secondary btn--s">${escapeHtml(t("notes.history_btn"))}</button>
            <button id="notes-delete-btn" type="button" class="btn btn--danger btn--s">${escapeHtml(t("common.delete"))}</button>
          </div>
        </div>

        ${
          state.notesExternalEditBanner
            ? `
              <div class="nv2-ext-banner" role="status">
                <span>${escapeHtml(t("notes.external_edit_notice"))}</span>
                <button id="nv2-ext-reload-btn" type="button" class="btn btn--s">${escapeHtml(t("notes.external_edit_reload"))}</button>
                <button id="nv2-ext-dismiss-btn" type="button" class="btn btn--ghost btn--s">${escapeHtml(t("notes.external_edit_dismiss"))}</button>
              </div>
            `
            : ""
        }

        ${recStripHtml}

        <input
          id="notes-title-input"
          class="nv2-title-input"
          type="text"
          value="${escapeHtml(
            isDefaultAutoTitle(detail.title) && !(detail.notes_body || "").trim() ? "" : detail.title
          )}"
          placeholder="${escapeHtml(t("notes.v2_title_placeholder"))}"
        />

        <div id="nv2-body-slot" class="nv2-body-slot">
          <textarea
            id="notes-body-editor"
            class="nv2-body-input"
            ${wantRichEditor ? "readonly" : ""}
            placeholder="${escapeHtml(t("notes.v2_body_placeholder"))}"
          >${escapeHtml(detail.notes_body)}</textarea>
        </div>

        <div class="nv2-tags-row">
          ${(detail.tags ?? [])
            .map(
              (tg) => `
            <span class="badge soft">
              #${escapeHtml(tg)}
              <button type="button" class="ibtn ibtn--s" data-nv2-remove-tag="${escapeHtml(tg)}" aria-label="${escapeHtml(t("common.delete"))}">${icon("x", "ico-sm")}</button>
            </span>
          `
            )
            .join("")}
          ${
            state.notesInsertMode === "tag"
              ? `<input id="nv2-new-tag-input" class="nv2-tag-input" type="text" placeholder="${escapeHtml(t("notes.bulk_tag_placeholder"))}" />`
              : `<button id="nv2-add-tag-btn" type="button" class="btn btn--ghost btn--s">${escapeHtml(t("notes.add_tag"))}</button>`
          }
        </div>

        <div class="nv2-insert-wrap" id="nv2-insert-wrap">
          <button id="nv2-insert-toggle" type="button" class="btn btn--secondary btn--s" aria-expanded="${state.notesInsertBarOpen ? "true" : "false"}">${escapeHtml(t("notes.insert_btn"))}</button>
          ${
            state.notesInsertBarOpen
              ? `
                <div class="nv2-insert-bar" role="toolbar">
                  <button type="button" class="btn btn--ghost btn--s" data-nv2-insert="link">${escapeHtml(t("notes.insert_link"))}</button>
                  <button type="button" class="btn btn--ghost btn--s" data-nv2-insert="media">${escapeHtml(t("notes.insert_media"))}</button>
                  <button type="button" class="btn btn--ghost btn--s" data-nv2-insert="capture_tab">${escapeHtml(t("notes.insert_capture_tab"))}</button>
                  <button type="button" class="btn btn--ghost btn--s" data-nv2-insert="assist">${escapeHtml(t("notes.insert_assist"))}</button>
                  <button type="button" class="btn btn--ghost btn--s" data-nv2-insert="action">${escapeHtml(t("notes.insert_action"))}</button>
                  <button type="button" class="btn btn--ghost btn--s" data-nv2-insert="transcript">${escapeHtml(t("notes.insert_transcript"))}</button>
                  <button type="button" class="btn btn--ghost btn--s" data-nv2-insert="table">${escapeHtml(t("notes.insert_table"))}</button>
                  <button type="button" class="btn btn--ghost btn--s" data-nv2-insert="divider">${escapeHtml(t("notes.insert_divider"))}</button>
                </div>
              `
              : ""
          }
        </div>
        <input id="nv2-media-file-input" type="file" hidden />
        ${insertPromptHtml}

        ${renderLinksHtml(detail)}
        ${renderMediaHtml(detail, deps)}
        ${renderCapturesHtml(detail)}
        ${renderGeneratedBlocksHtml(detail)}
        ${renderActionItemsBlockHtml(detail)}
        ${renderExtraStructuralBlocksHtml(detail)}
        ${transcriptHtml}
        ${historyHtml}
        ${brainHtml}
      </div>
    `;

  const undoVisible =
    state.notesUndoDeleteIds.length > 0 && Date.now() < state.notesUndoExpiresAt;

  const cloudPrev = state.notesCloudPreview;
  const cloudModalHtml = cloudPrev
    ? `
      <div class="modal-backdrop" id="nv2-cloud-modal">
        <div class="card nv2-cloud-modal" role="dialog" aria-modal="true">
          <strong>${escapeHtml(t("notes.assist_cloud_title"))}</strong>
          <div class="muted">${escapeHtml(
            t("notes.assist_cloud_desc", {
              count: cloudPrev.char_count,
              model: cloudPrev.model,
            })
          )}</div>
          <pre class="nv2-cloud-pre">${escapeHtml(cloudPrev.outgoing_text)}</pre>
          <div class="nv2-editor-acts">
            <button id="nv2-cloud-cancel-btn" type="button" class="btn btn--secondary btn--s">${escapeHtml(t("notes.assist_cancel"))}</button>
            <button id="nv2-cloud-confirm-btn" type="button" class="btn btn--primary btn--s">${escapeHtml(t("notes.assist_cloud_confirm"))}</button>
          </div>
        </div>
      </div>
    `
    : "";

  const expConf = state.notesExportConfirm;
  const exportConfirmModalHtml =
    expConf && detail && expConf.noteId === detail.note_id
      ? `
      <div class="modal-backdrop" id="nv2-export-confirm-modal">
        <div class="card nv2-cloud-modal" role="dialog" aria-modal="true" aria-label="${escapeHtml(t("notes.export.private_confirm_title"))}">
          <strong>${escapeHtml(t("notes.export.private_confirm_title"))}</strong>
          <div>${escapeHtml(t("notes.export.private_confirm_body"))}</div>
          ${
            expConf.reasons.trim()
              ? `<div class="nv2-export-reasons muted">${escapeHtml(
                  t("notes.export.sensitive_reasons_line", {
                    reasons: formatSensitiveReasonWords(expConf.reasons),
                  })
                )}</div>`
              : ""
          }
          <div class="nv2-editor-acts">
            <button id="nv2-export-cancel-btn" type="button" class="btn btn--ghost btn--s">${escapeHtml(t("common.cancel"))}</button>
            <button id="nv2-export-confirm-btn" type="button" class="btn btn--primary btn--s">${escapeHtml(t("notes.export.confirm_go"))}</button>
          </div>
        </div>
      </div>
    `
      : "";

  const phoneCls =
    state.notesPhonePane === "library" ? "is-phone-library" : "is-phone-editor";

  const availTags = [...(state.notesAvailableTags ?? [])];
  if (state.notesTagFilter && !availTags.some((x) => x.tag === state.notesTagFilter)) {
    availTags.unshift({ tag: state.notesTagFilter, count: 0 });
  }
  const showCmdScopes = Boolean(state.notesSearchQuery.trim() || state.notesAskResult);

  container.innerHTML = `
    <div class="nv2-phone-toggle" role="tablist">
      <button type="button" class="chip ${state.notesPhonePane === "library" ? "is-on" : ""}" data-nv2-phone-pane="library">${escapeHtml(t("notes.phone_library"))}</button>
      <button type="button" class="chip ${state.notesPhonePane === "editor" ? "is-on" : ""}" data-nv2-phone-pane="editor">${escapeHtml(t("notes.phone_editor"))}</button>
    </div>
    <div class="nv2-shell ${phoneCls}">
      <aside class="glass nv2-library" aria-label="${escapeHtml(t("common.notes"))}">
        <div class="nv2-rail-head">
          <strong>${escapeHtml(t("common.notes"))}</strong>
          <span class="count">${counts.all}</span>
          <div class="nv2-rail-acts">
            <button id="nv2-bulk-toggle" type="button" class="btn btn--ghost btn--s">${escapeHtml(
              state.notesBulkMode ? t("notes.bulk_done") : t("notes.bulk_toggle")
            )}</button>
          </div>
        </div>

        <div class="nv2-create-bar">
          <div class="nv2-rec-wrap">
            <button id="nv2-rec-menu-btn" type="button" class="nv2-rec-btn" aria-expanded="${state.notesRecMenuOpen ? "true" : "false"}" ${
              state.audioRecording ? "disabled" : ""
            }>
              <i class="dot rec"></i>
              <span>${escapeHtml(t("notes.rec_btn"))}</span>
            </button>
            <div class="menu ${state.notesRecMenuOpen ? "is-open" : ""}" role="menu">
              <button type="button" class="menu-item" role="menuitem" data-nv2-start-rec="meeting">${escapeHtml(t("notes.rec_meeting_title"))}</button>
              <button type="button" class="menu-item" role="menuitem" data-nv2-start-rec="thought">${escapeHtml(t("notes.rec_voice_title"))}</button>
            </div>
          </div>
          <button id="notes-new-manual-btn" type="button" class="btn btn--primary btn--s">${escapeHtml(t("notes.new_btn"))}</button>
        </div>

        <div class="nv2-filter-zone">
          <section class="nv2-cmd" aria-label="${escapeHtml(t("common.search"))}">
            <div class="nv2-cmd-row">
              ${icon("search", "ico-sm")}
              <input
                id="nv2-cmd-input"
                class="nv2-cmd-input"
                type="search"
                value="${escapeHtml(state.notesSearchQuery)}"
                placeholder="${escapeHtml(t("notes.cmd_placeholder"))}"
              />
              <button id="nv2-ask-btn" type="button" class="btn btn--primary btn--s">${escapeHtml(t("notes.cmd_ask_btn"))}</button>
            </div>
            ${
              showCmdScopes
                ? `<div class="nv2-cmd-scopes" role="group">
                    ${cmdScopes
                      .map(
                        (sc) => `
                      <button type="button" class="chip ${state.notesTypeFilter === sc.id ? "is-on" : ""}" data-nv2-scope="${sc.id}" aria-pressed="${state.notesTypeFilter === sc.id ? "true" : "false"}">${escapeHtml(sc.label)}</button>
                    `
                      )
                      .join("")}
                  </div>`
                : ""
            }
            ${renderCommandResultsHtml()}
          </section>

          <div class="nv2-tag-select-wrap">
            <select
              id="nv2-tag-select"
              class="select nv2-tag-select"
              aria-label="${escapeHtml(t("notes.tag_filter_aria"))}"
            >
              <option value="" ${!state.notesTagFilter ? "selected" : ""}>${escapeHtml(
                availTags.length > 0 ? t("notes.tag_all") : t("notes.tag_none")
              )}</option>
              ${availTags
                .map(
                  (tg) => `<option value="${escapeHtml(tg.tag)}" ${state.notesTagFilter === tg.tag ? "selected" : ""}>#${escapeHtml(tg.tag)}${tg.count > 0 ? ` (${tg.count})` : ""}</option>`
                )
                .join("")}
            </select>
          </div>

          <div class="nv2-filters" role="group">
            ${kindFilters
              .map(
                (f) => `
              <button type="button" class="chip ${state.notesKindFilter === f.id ? "is-on" : ""}" data-nv2-kind="${f.id}" aria-pressed="${state.notesKindFilter === f.id ? "true" : "false"}"${f.title ? ` title="${escapeHtml(f.title)}"` : ""}>
                <span>${escapeHtml(f.label)}</span>
              </button>
            `
              )
              .join("")}
          </div>
        </div>

        ${
          state.notesBulkMode && state.notesBulkSelectedIds.length > 0
            ? `<div class="nv2-bulk-bar">
                <span>${escapeHtml(t("notes.bulk_selected", { count: state.notesBulkSelectedIds.length }))}</span>
                <input id="nv2-bulk-tag-input" class="nv2-tag-input" type="text" placeholder="${escapeHtml(t("notes.bulk_tag_placeholder"))}" />
                <button id="nv2-bulk-tag-btn" type="button" class="btn btn--s">${escapeHtml(t("notes.bulk_tag"))}</button>
                <button id="nv2-bulk-pin-btn" type="button" class="btn btn--s">${escapeHtml(t("notes.bulk_pin"))}</button>
                <button id="nv2-bulk-del-btn" type="button" class="btn btn--danger btn--s">${escapeHtml(t("notes.bulk_delete"))}</button>
              </div>`
            : ""
        }

        <div class="nv2-list" role="list">${listHtml}</div>
      </aside>

      <main class="nv2-main">
        <article class="nv2-sheet" id="nv2-editor-sheet">
          ${editorHtml}
        </article>
      </main>
    </div>

    ${
      undoVisible
        ? `<div class="glass nv2-undo-toast" role="status">
            <span>${escapeHtml(tCount("notes.undo_deleted", state.notesUndoDeleteIds.length))}</span>
            <button id="nv2-undo-del-btn" type="button" class="btn btn--primary btn--s">${escapeHtml(t("notes.undo_btn"))}</button>
          </div>`
        : ""
    }
    ${cloudModalHtml}
    ${exportConfirmModalHtml}
  `;

  bindNotesV2Events(container, actions, deps);
  if (detail && wantRichEditor) {
    mountOrLazyLoadWysiwyg(container, detail, actions, deps);
  }
}

function updateMdHintInDom(container: HTMLElement, hasMd: boolean): void {
  v2EditorHasMdBlocks = hasMd;
  const metaBar = container.querySelector(".nv2-meta-bar");
  if (!metaBar) return;
  let hintEl = metaBar.querySelector(".nv2-md-hint") as HTMLElement | null;
  if (hasMd) {
    if (!hintEl) {
      hintEl = document.createElement("span");
      hintEl.className = "nv2-md-hint";
      hintEl.textContent = t("notes.editor.md_blocks_hint");
      const actsEl = metaBar.querySelector(".nv2-editor-acts");
      metaBar.insertBefore(hintEl, actsEl);
    }
  } else if (hintEl) {
    hintEl.remove();
  }
}

function handleLinkParseForNote(
  detail: NoteDetail,
  url: string,
  forceRefresh: boolean,
  container: HTMLElement,
  actions: NotesViewActions,
  deps: NotesV2Deps
): void {
  const cleanUrl = url.trim();
  if (!cleanUrl) return;
  const pendingCard = {
    link_id: `pending-${Date.now()}`,
    url: cleanUrl,
    canonical_url: cleanUrl,
    site: cleanUrl.replace(/^https?:\/\/(?:www\.)?/i, "").split("/")[0] || cleanUrl,
    title: cleanUrl,
    description: "",
    image_rel_path: "",
    status: "pending",
  };
  if (!forceRefresh) {
    detail.links = [...(detail.links ?? []).filter((l) => l.url !== cleanUrl), pendingCard];
    renderNotesV2View(container, actions, deps);
  }
  updateV2SaveStatus(t("notes.link_reading"));
  void sidecarParseNoteLink({ note_id: detail.note_id, url: cleanUrl, force_refresh: forceRefresh }).then(async (res) => {
    if (res.link) {
      detail.links = [
        ...(detail.links ?? []).filter((l) => l.link_id !== pendingCard.link_id && l.url !== cleanUrl),
        res.link,
      ];
      const nonDupBlocks = buildUpdatedBlocksFromDetail(detail).filter(
        (b) => !(b.type === "link" && String(b.url || "") === cleanUrl)
      );
      const saved = await sidecarSaveNoteV2({
        note_id: detail.note_id,
        blocks: [...nonDupBlocks, { type: "link", ...res.link }],
        schema_version: 2,
      });
      if (saved.ok && saved.note) {
        state.notesActiveDetail = saved.note;
      }
      const linkFailed = res.link.status === "failed";
      updateV2SaveStatus(linkFailed ? t("notes.link_failed") : t("notes.status_saved"), linkFailed);
    } else {
      detail.links = (detail.links ?? []).map((l) =>
        l.link_id === pendingCard.link_id || l.url === cleanUrl
          ? { ...l, status: "failed", error: res.error || t("notes.link_failed") }
          : l
      );
      updateV2SaveStatus(t("notes.link_failed"), true);
    }
    renderNotesV2View(container, actions, deps);
  });
}

function importNoteFilesForNote(
  detail: NoteDetail,
  files: File[],
  isPaste: boolean,
  container: HTMLElement,
  actions: NotesViewActions,
  deps: NotesV2Deps
): void {
  const hasTauri = typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
  for (const file of files) {
    if (file.size > MAX_NOTES_ASSET_BYTES) {
      actions.onToast?.(t("notes.asset_too_large"), "danger");
      continue;
    }
    void file.arrayBuffer().then(async (buf) => {
      const b64 = deps.arrayBufferToBase64(buf);
      const fallbackName = isPaste ? `pasted-${Date.now()}.png` : "attachment";
      const rawName = file.name || fallbackName;
      let validated: { filename: string; data_b64: string } = {
        filename: rawName,
        data_b64: b64,
      };
      if (isPaste && hasTauri) {
        try {
          const maybe = await apiValidateNotesPasteAsset(rawName, b64);
          if (maybe && typeof maybe.filename === "string" && typeof maybe.data_b64 === "string") {
            validated = maybe;
          }
        } catch (err) {
          actions.onToast?.(t("notes.asset_import_failed", { error: String(err) }), "danger");
          return;
        }
      }
      const res = await sidecarImportNoteAsset({
        note_id: detail.note_id,
        filename: validated.filename,
        data_b64: validated.data_b64,
        alt: validated.filename,
      });
      if (res.ok && res.note) {
        state.notesActiveDetail = res.note;
        state.notesInsertBarOpen = false;
        renderNotesV2View(container, actions, deps);
      } else {
        actions.onToast?.(
          t("notes.asset_import_failed", { error: res.error || "Import failed" }),
          "danger"
        );
      }
    });
  }
}

function triggerInsertAction(
  kind: string,
  container: HTMLElement,
  detail: NoteDetail,
  actions: NotesViewActions,
  deps: NotesV2Deps,
  fileInput: HTMLInputElement | null
): void {
  if (kind === "link") {
    state.notesInsertMode = "link";
    renderNotesV2View(container, actions, deps);
    (document.getElementById("nv2-link-url-input") as HTMLInputElement | null)?.focus();
  } else if (kind === "media") {
    fileInput?.click();
  } else if (kind === "capture_tab") {
    actions.onClipActivePageToNote?.(detail.note_id);
  } else if (kind === "assist") {
    state.notesInsertMode = "assist";
    renderNotesV2View(container, actions, deps);
  } else if (kind === "action") {
    const nextActions: NoteActionItem[] = [
      ...(detail.action_items ?? []),
      { text: t("notes.default_action_text"), done: false },
    ];
    void sidecarSaveNoteV2({ note_id: detail.note_id, action_items: nextActions }).then((res) => {
      if (res.ok && res.note) {
        state.notesActiveDetail = res.note;
        state.notesInsertBarOpen = false;
        renderNotesV2View(container, actions, deps);
      }
    });
  } else if (kind === "transcript") {
    state.notesTranscriptOpen = true;
    state.notesInsertBarOpen = false;
    renderNotesV2View(container, actions, deps);
  } else if (kind === "table") {
    if (isNotesWysiwygEnabled()) {
      state.notesInsertBarOpen = false;
      notesEditorApi.insertMarkdownAtCursor(
        `| ${t("notes.table_col_item")} | ${t("notes.table_col_status")} | Notes |\n| --- | --- | --- |\n| ${t("notes.table_sample_row")} | ${t("notes.table_sample_status")} | |\n| | | |`
      );
      renderNotesV2View(container, actions, deps);
      return;
    }
    const nextBlocks = buildUpdatedBlocksFromDetail(detail, {
      appendBlocks: [
        {
          type: "table",
          headers: [t("notes.table_col_item"), t("notes.table_col_status")],
          rows: [[t("notes.table_sample_row"), t("notes.table_sample_status")]],
        },
      ],
    });
    void sidecarSaveNoteV2({
      note_id: detail.note_id,
      blocks: nextBlocks,
      schema_version: 2,
    }).then((res) => {
      if (res.ok && res.note) {
        state.notesActiveDetail = res.note;
        state.notesInsertBarOpen = false;
        renderNotesV2View(container, actions, deps);
      }
    });
  } else if (kind === "divider") {
    if (isNotesWysiwygEnabled()) {
      state.notesInsertBarOpen = false;
      notesEditorApi.insertMarkdownAtCursor("\n---\n");
      renderNotesV2View(container, actions, deps);
      return;
    }
    const nextBlocks = buildUpdatedBlocksFromDetail(detail, {
      appendBlocks: [{ type: "divider" }],
    });
    void sidecarSaveNoteV2({
      note_id: detail.note_id,
      blocks: nextBlocks,
      schema_version: 2,
    }).then((res) => {
      if (res.ok && res.note) {
        state.notesActiveDetail = res.note;
        state.notesInsertBarOpen = false;
        renderNotesV2View(container, actions, deps);
      }
    });
  }
}

function mountOrLazyLoadWysiwyg(
  container: HTMLElement,
  detail: NoteDetail,
  actions: NotesViewActions,
  deps: NotesV2Deps
): void {
  const slot = container.querySelector("#nv2-body-slot") as HTMLElement | null;
  if (!slot) return;

  const performMount = (mod: NotesEditorModule): void => {
    const liveSlot = container.querySelector("#nv2-body-slot") as HTMLElement | null;
    if (!liveSlot || state.notesActiveDetail?.note_id !== detail.note_id || getNotesEditorMode() !== "rich") {
      return;
    }
    const forceReload =
      v2ForceReloadNoteId === detail.note_id || v2MarkdownDirtyNoteId === detail.note_id;
    if (v2ForceReloadNoteId === detail.note_id) v2ForceReloadNoteId = "";
    if (v2MarkdownDirtyNoteId === detail.note_id) v2MarkdownDirtyNoteId = "";

    const handle = mod.mountNotesBodyEditor({
      slot: liveSlot,
      noteId: detail.note_id,
      markdown: detail.notes_body,
      placeholder: t("notes.v2_body_placeholder"),
      forceReload,
      strings: {
        bodyAria: t("notes.editor.body_aria"),
        mdBlockEdit: t("notes.editor.md_block_edit"),
        mdBlockDone: t("notes.editor.md_block_done"),
        remoteImgLoad: t("notes.editor.remote_img_load"),
        remoteImgBlocked: t("notes.editor.remote_img_blocked"),
      },
      uiStrings: {
        toolbarAria: t("notes.editor.toolbar_aria"),
        bubbleAria: t("notes.editor.bubble_aria"),
        slashAria: t("notes.editor.slash_aria"),
        slashFilterPh: t("notes.editor.slash_filter_ph"),
        slashGroupBody: t("notes.editor.slash_group_body"),
        slashGroupInserts: t("notes.editor.slash_group_inserts"),
        aaBtn: t("notes.editor.aa_btn"),
        fmtP: t("notes.editor.fmt_p"),
        fmtH1: t("notes.editor.fmt_h1"),
        fmtH2: t("notes.editor.fmt_h2"),
        fmtH3: t("notes.editor.fmt_h3"),
        fmtBold: t("notes.editor.fmt_bold"),
        fmtItalic: t("notes.editor.fmt_italic"),
        fmtStrike: t("notes.editor.fmt_strike"),
        fmtCode: t("notes.editor.fmt_code"),
        fmtLink: t("notes.editor.fmt_link"),
        fmtBullet: t("notes.editor.fmt_bullet"),
        fmtOrdered: t("notes.editor.fmt_ordered"),
        fmtTask: t("notes.editor.fmt_task"),
        fmtQuote: t("notes.editor.fmt_quote"),
        fmtCodeblock: t("notes.editor.fmt_codeblock"),
        fmtTable: t("notes.editor.fmt_table"),
        fmtDivider: t("notes.editor.fmt_divider"),
        fmtClear: t("notes.editor.fmt_clear"),
        tblAria: t("notes.editor.tbl_aria"),
        tblAddRow: t("notes.editor.tbl_add_row"),
        tblDelRow: t("notes.editor.tbl_del_row"),
        tblAddCol: t("notes.editor.tbl_add_col"),
        tblDelCol: t("notes.editor.tbl_del_col"),
        tblAlignLeft: t("notes.editor.tbl_align_left"),
        tblAlignCenter: t("notes.editor.tbl_align_center"),
        tblAlignRight: t("notes.editor.tbl_align_right"),
        linkTextPh: t("notes.editor.link_text_ph"),
        linkUrlPh: t("notes.editor.link_url_ph"),
        linkApply: t("notes.editor.link_apply"),
        linkRemove: t("notes.editor.link_remove"),
        linkOpen: t("notes.editor.link_open"),
        linkInvalidScheme: t("notes.editor.link_invalid_scheme"),
        wikilinkCreateOffer: (title) => t("notes.editor.wikilink_create_offer", { title }),
        wikilinkCreateBtn: t("notes.editor.wikilink_create_btn"),
        pickerCreateTag: (tag) => t("notes.editor.picker_create_tag", { tag }),
        pickerCreateNote: (title) => t("notes.editor.picker_create_note", { title }),
        pickerEmpty: t("notes.editor.picker_empty"),
        insertLink: t("notes.insert_link"),
        insertMedia: t("notes.insert_media"),
        insertCaptureTab: t("notes.insert_capture_tab"),
        insertAssist: t("notes.insert_assist"),
        insertAction: t("notes.insert_action"),
        insertTranscript: t("notes.insert_transcript"),
        cancel: t("common.cancel"),
      },
      uiCallbacks: {
        getKnownNotes: () =>
          state.notesList.map((n) => ({
            note_id: n.note_id,
            title: n.title,
            slug: n.slug,
          })),
        getAvailableTags: () =>
          state.notesAvailableTags.map((tg) => ({ tag: tg.tag, count: tg.count })),
        onInsertAction: (kind) => {
          const cur = state.notesActiveDetail;
          if (!cur) return;
          const fileInput = container.querySelector("#nv2-media-file-input") as HTMLInputElement | null;
          triggerInsertAction(kind, container, cur, actions, deps, fileInput);
        },
        onJumpToNote: (noteIdOrTitle) => {
          const needle = noteIdOrTitle.trim().toLowerCase();
          const match = state.notesList.find(
            (n) =>
              n.note_id === noteIdOrTitle ||
              n.title.trim().toLowerCase() === needle ||
              n.slug.trim().toLowerCase() === needle
          );
          state.notesPhonePane = "editor";
          void actions.onSelectNote(match ? match.note_id : noteIdOrTitle);
        },
        onCreateNoteFromWikiLink: async (title) => {
          const clean = title.trim();
          if (!clean) return;
          const res = await sidecarSaveNoteV2({ title: clean, notes_body: `# ${clean}\n` });
          if (res.ok && res.note) {
            if (!state.notesList.some((n) => n.note_id === res.note!.note_id)) {
              state.notesList = [res.note, ...state.notesList];
            }
            v2EditorHandle?.refreshKnownNotes();
            void actions.onRefreshNotes(true);
            actions.onToast?.(t("notes.status_saved"));
          } else {
            actions.onToast?.(res.error || t("notes.status_error"), "danger");
          }
        },
        onFilterByTag: (tag) => {
          state.notesTagFilter = tag.toLowerCase();
          void actions.onRefreshNotes(true);
        },
        onOpenLinkUrl: (url, title) => {
          if (url.startsWith("#")) {
            const targetSlug = url.slice(1).toLowerCase();
            const heading = Array.from(container.querySelectorAll(".nv2-editor h1, .nv2-editor h2, .nv2-editor h3, .nv2-editor h4, .nv2-editor h5, .nv2-editor h6")).find(
              (el) =>
                (el.textContent || "")
                  .trim()
                  .toLowerCase()
                  .replace(/[^\w\s-]/g, "")
                  .replace(/\s+/g, "-") === targetSlug
            );
            heading?.scrollIntoView({ behavior: "smooth", block: "nearest" });
            return;
          }
          if (url.startsWith("note://")) {
            const idOrSlug = url.slice("note://".length).replace(/^\/+/, "");
            if (idOrSlug) {
              state.notesPhonePane = "editor";
              void actions.onSelectNote(idOrSlug);
            }
            return;
          }
          actions.onOpenSourceUrl(url, title || url);
        },
        onBareUrlPasted: (url) => {
          const cur = state.notesActiveDetail;
          if (!cur) return;
          handleLinkParseForNote(cur, url, false, container, actions, deps);
        },
        onFilesAttached: (files, isPaste = false) => {
          const cur = state.notesActiveDetail;
          if (!cur) return;
          importNoteFilesForNote(cur, files, isPaste, container, actions, deps);
        },
      },
      onHasMdBlocksChanged: (hasMd) => {
        updateMdHintInDom(container, hasMd);
      },
      onDocChanged: (nextMd, hasMd) => {
        updateMdHintInDom(container, hasMd);
        const curDetail = state.notesActiveDetail;
        if (!curDetail || curDetail.note_id !== detail.note_id) return;
        const titleEl = container.querySelector("#notes-title-input") as HTMLInputElement | null;
        const rawTitle = (titleEl?.value ?? "").trim();
        const derivedTitle =
          !rawTitle && (isDefaultAutoTitle(curDetail.title) || Boolean(deriveTitleFromBody(curDetail.notes_body)))
            ? deriveTitleFromBody(nextMd)
            : "";
        curDetail.title = rawTitle || derivedTitle || curDetail.title;
        if (!rawTitle && titleEl) {
          titleEl.placeholder = derivedTitle || t("notes.v2_title_placeholder");
        }
        curDetail.notes_body = nextMd;
        scheduleV2Save(
          curDetail,
          { title: curDetail.title, notes_body: nextMd },
          (saved) => {
            const cardTitle = container.querySelector(
              `[data-note-select="${CSS.escape(saved.note_id)}"] .nv2-row-title`
            );
            if (cardTitle) cardTitle.textContent = saved.title;
          }
        );
      },
    });
    v2EditorHandle = handle;
  };

  if (v2EditorModule) {
    performMount(v2EditorModule);
    return;
  }
  if (v2EditorLoading) return;
  v2EditorLoading = true;
  void import("./notes_editor")
    .then((mod) => {
      v2EditorModule = mod;
      v2EditorLoading = false;
      v2EditorLoadFailed = false;
      performMount(mod);
    })
    .catch(() => {
      v2EditorLoading = false;
      v2EditorLoadFailed = true;
      const ta = container.querySelector("#notes-body-editor") as HTMLTextAreaElement | null;
      if (ta) ta.readOnly = false;
      updateV2SaveStatus(t("notes.editor.basic_fallback"), true);
    });
}

function bindNotesV2Events(
  container: HTMLElement,
  actions: NotesViewActions,
  deps: NotesV2Deps
): void {
  const detail = state.notesActiveDetail;
  deps.ensureNotesNativeDropListener(container, actions);

  // Lazy load thumbnails for images and Brain connections for the opened note
  if (detail) {
    if (v2LoadedConnId !== detail.note_id) {
      v2LoadedConnId = detail.note_id;
      void loadBrainConnections(detail.note_id, container, actions, deps);
    }
    for (const ast of detail.assets ?? []) {
      const cacheKey = `${detail.note_id}:${ast.asset_id}`;
      if (String(ast.mime || "").startsWith("image/") && !deps.notesAssetUrlCache.has(cacheKey)) {
        void sidecarFetchNoteAssetUrl(detail.note_id, ast.asset_id, true).then((u) => {
          if (u) {
            deps.notesAssetUrlCache.set(cacheKey, u);
            if (state.notesActiveDetail?.note_id === detail.note_id) {
              renderNotesV2View(container, actions, deps);
            }
          }
        });
      }
    }
  }

  // Phone view switcher
  container.querySelectorAll("[data-nv2-phone-pane]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const pane = (btn as HTMLElement).getAttribute("data-nv2-phone-pane") as "library" | "editor";
      if (!pane) return;
      state.notesPhonePane = pane;
      renderNotesV2View(container, actions, deps);
    });
  });

  // Single Record menu toggle + items
  container.querySelector("#nv2-rec-menu-btn")?.addEventListener("click", (ev) => {
    ev.stopPropagation();
    state.notesRecMenuOpen = !state.notesRecMenuOpen;
    renderNotesV2View(container, actions, deps);
  });
  container.addEventListener("click", () => {
    if (state.notesRecMenuOpen || state.notesShareMenuOpen) {
      state.notesRecMenuOpen = false;
      state.notesShareMenuOpen = false;
      renderNotesV2View(container, actions, deps);
    }
  });
  container.querySelectorAll("[data-nv2-start-rec]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.notesRecMenuOpen = false;
      const mode = (btn as HTMLElement).getAttribute("data-nv2-start-rec") as "meeting" | "thought";
      void actions.onStartRecording(mode);
    });
  });

  container.querySelector("#nv2-rec-pause-btn")?.addEventListener("click", () => {
    actions.onPauseResumeRecording?.();
  });
  container.querySelector("#nv2-rec-stop-btn")?.addEventListener("click", () => {
    actions.onStopRecording?.();
  });

  container.querySelector("#notes-new-manual-btn")?.addEventListener("click", () => {
    state.notesPhonePane = "editor";
    void actions.onCreateManualNote();
  });

  // Kind filter pills + tag filter pills
  container.querySelectorAll("[data-nv2-kind]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const kind = (btn as HTMLElement).getAttribute("data-nv2-kind") as "all" | NoteKind | "pinned";
      if (!kind) return;
      state.notesKindFilter = kind;
      state.notesFilterMode = kind === "pinned" ? "pinned" : "all";
      void actions.onRefreshNotes(true);
    });
  });

  const tagSelect = container.querySelector("#nv2-tag-select") as HTMLSelectElement | null;
  tagSelect?.addEventListener("change", () => {
    state.notesTagFilter = tagSelect.value || "";
    void actions.onRefreshNotes(true);
  });

  // Bulk select & actions
  container.querySelector("#nv2-bulk-toggle")?.addEventListener("click", () => {
    state.notesBulkMode = !state.notesBulkMode;
    if (!state.notesBulkMode) state.notesBulkSelectedIds = [];
    renderNotesV2View(container, actions, deps);
  });
  container.querySelectorAll("[data-nv2-bulk-check]").forEach((chk) => {
    chk.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const nid = (chk as HTMLElement).getAttribute("data-nv2-bulk-check") ?? "";
      if (!nid) return;
      const cur = new Set(state.notesBulkSelectedIds);
      if (cur.has(nid)) cur.delete(nid);
      else cur.add(nid);
      state.notesBulkSelectedIds = [...cur];
      renderNotesV2View(container, actions, deps);
    });
  });

  const triggerBulkSoftDelete = (ids: string[]) => {
    if (ids.length === 0) return;
    void sidecarBulkNotesAction({ note_ids: ids, action: "soft_delete" }).then((res) => {
      if (res.ok) {
        state.notesUndoDeleteIds = res.affected_ids ?? ids;
        state.notesUndoExpiresAt = Date.now() + 10000;
        state.notesBulkSelectedIds = [];
        state.notesBulkMode = false;
        if (detail && ids.includes(detail.note_id)) {
          destroyNotesBodyEditorIfActive();
          state.notesSelectedId = null;
          state.notesActiveDetail = null;
        }
        if (v2UndoTimer !== null) window.clearTimeout(v2UndoTimer);
        v2UndoTimer = window.setTimeout(() => {
          state.notesUndoDeleteIds = [];
          state.notesUndoExpiresAt = 0;
          renderNotesV2View(container, actions, deps);
        }, 10000);
        void actions.onRefreshNotes(false);
      } else {
        actions.onToast?.(res.error || t("notes.status_error"), "danger");
      }
    });
  };

  container.querySelector("#nv2-bulk-tag-btn")?.addEventListener("click", () => {
    const val = (container.querySelector("#nv2-bulk-tag-input") as HTMLInputElement | null)?.value.trim() || "";
    if (!val) return;
    void sidecarBulkNotesAction({
      note_ids: state.notesBulkSelectedIds,
      action: "add_tag",
      value: val,
    }).then(() => {
      void actions.onRefreshNotes(true);
    });
  });
  container.querySelector("#nv2-bulk-pin-btn")?.addEventListener("click", () => {
    void sidecarBulkNotesAction({ note_ids: state.notesBulkSelectedIds, action: "pin" }).then(() => {
      void actions.onRefreshNotes(true);
    });
  });
  container.querySelector("#nv2-bulk-del-btn")?.addEventListener("click", () => {
    triggerBulkSoftDelete(state.notesBulkSelectedIds);
  });
  container.querySelector("#nv2-undo-del-btn")?.addEventListener("click", () => {
    const ids = [...state.notesUndoDeleteIds];
    state.notesUndoDeleteIds = [];
    state.notesUndoExpiresAt = 0;
    if (v2UndoTimer !== null) {
      window.clearTimeout(v2UndoTimer);
      v2UndoTimer = null;
    }
    void sidecarUndoDeleteNotes(ids).then(() => {
      if (ids[0]) state.notesSelectedId = ids[0];
      void actions.onRefreshNotes(true);
    });
  });

  // Note row selection
  container.querySelectorAll("[data-note-select]").forEach((row) => {
    row.addEventListener("click", () => {
      const nid = (row as HTMLElement).getAttribute("data-note-select") ?? "";
      if (!nid) return;
      state.notesPhonePane = "editor";
      state.notesHistoryOpen = false;
      state.notesBrainConnections = null;
      v2LoadedConnId = "";
      void actions.onSelectNote(nid);
    });
  });

  // Command / Search / Ask input + keyboard navigation
  const cmdInput = container.querySelector("#nv2-cmd-input") as HTMLInputElement | null;
  const runAskQuery = () => {
    const raw = (cmdInput?.value ?? state.notesSearchQuery).trim();
    if (!raw) return;
    const cleanAsk = raw.replace(/^ask:\s*/i, "").trim();
    if (!cleanAsk) return;
    void sidecarAskNotes({
      query: cleanAsk,
      note_id: detail?.note_id || "",
      scope: state.notesTypeFilter === "note" && detail ? "note" : "all",
    }).then((res) => {
      if (res.ok) {
        state.notesAskResult = res;
        renderNotesV2View(container, actions, deps);
      } else {
        actions.onToast?.(res.error || t("notes.status_error"), "danger");
      }
    });
  };

  container.querySelector("#nv2-ask-btn")?.addEventListener("click", runAskQuery);
  cmdInput?.addEventListener("input", () => {
    state.notesSearchQuery = cmdInput.value;
    state.notesCmdSelectedIdx = 0;
    if (!cmdInput.value.trim()) state.notesAskResult = null;
    if (v2SearchTimer !== null) window.clearTimeout(v2SearchTimer);
    v2SearchTimer = window.setTimeout(() => {
      v2SearchTimer = null;
      void refreshNotesV2Workspace(true).then(() => {
        renderNotesV2View(container, actions, deps);
        const inp = document.getElementById("nv2-cmd-input") as HTMLInputElement | null;
        if (inp) {
          inp.focus();
          const len = inp.value.length;
          inp.setSelectionRange(len, len);
        }
      });
    }, 180);
  });

  cmdInput?.addEventListener("keydown", (e) => {
    const filteredHits = (state.notesSearchHits ?? []).filter(
      (h) => state.notesTypeFilter === "all" || h.hit_type === state.notesTypeFilter
    );
    if (e.key === "ArrowDown" && filteredHits.length > 0) {
      e.preventDefault();
      state.notesCmdSelectedIdx = Math.min(filteredHits.length - 1, state.notesCmdSelectedIdx + 1);
      renderNotesV2View(container, actions, deps);
      (document.getElementById("nv2-cmd-input") as HTMLInputElement | null)?.focus();
      return;
    }
    if (e.key === "ArrowUp" && filteredHits.length > 0) {
      e.preventDefault();
      state.notesCmdSelectedIdx = Math.max(0, state.notesCmdSelectedIdx - 1);
      renderNotesV2View(container, actions, deps);
      (document.getElementById("nv2-cmd-input") as HTMLInputElement | null)?.focus();
      return;
    }
    if (e.key === "Escape") {
      state.notesAskResult = null;
      state.notesSearchQuery = "";
      void actions.onRefreshNotes(true);
      return;
    }
    if (e.key === "Enter") {
      e.preventDefault();
      const raw = cmdInput.value.trim();
      if (/^ask:/i.test(raw) || raw.endsWith("?")) {
        runAskQuery();
        return;
      }
      const chosen = filteredHits[state.notesCmdSelectedIdx];
      if (chosen) {
        if (chosen.hit_type === "tag" && chosen.tags?.[0]) {
          state.notesTagFilter = chosen.tags[0];
          state.notesSearchQuery = "";
          void actions.onRefreshNotes(true);
        } else if (chosen.note_id) {
          state.notesPhonePane = "editor";
          void actions.onSelectNote(chosen.note_id);
        } else if (chosen.url) {
          actions.onOpenSourceUrl(chosen.url, chosen.title);
        }
      } else {
        runAskQuery();
      }
    }
  });

  container.querySelectorAll("[data-nv2-scope]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const sc = (btn as HTMLElement).getAttribute("data-nv2-scope") as typeof state.notesTypeFilter;
      if (!sc) return;
      state.notesTypeFilter = sc;
      state.notesCmdSelectedIdx = 0;
      void actions.onRefreshNotes(true);
    });
  });

  container.querySelectorAll("[data-nv2-hit-idx]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const htype = el.getAttribute("data-nv2-hit-type") ?? "";
      const nid = el.getAttribute("data-nv2-hit-note") ?? "";
      const tg = el.getAttribute("data-nv2-hit-tag") ?? "";
      const url = el.getAttribute("data-nv2-hit-url") ?? "";
      if (htype === "tag" && tg) {
        state.notesTagFilter = tg;
        state.notesSearchQuery = "";
        void actions.onRefreshNotes(true);
      } else if (nid) {
        state.notesPhonePane = "editor";
        void actions.onSelectNote(nid);
      } else if (url) {
        actions.onOpenSourceUrl(url, url);
      }
    });
  });

  container.querySelectorAll("[data-nv2-jump-note]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const nid = (btn as HTMLElement).getAttribute("data-nv2-jump-note") ?? "";
      if (!nid) return;
      state.notesPhonePane = "editor";
      void actions.onSelectNote(nid);
    });
  });

  if (!detail) return;

  // Editor metadata actions
  container.querySelector("#nv2-share-btn")?.addEventListener("click", (ev) => {
    ev.stopPropagation();
    state.notesRecMenuOpen = false;
    state.notesShareMenuOpen = !state.notesShareMenuOpen;
    renderNotesV2View(container, actions, deps);
  });
  container.querySelectorAll("[data-nv2-share-act]").forEach((btn) => {
    btn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const act = (btn as HTMLElement).getAttribute("data-nv2-share-act") as NoteExportAction | null;
      if (!act) return;
      const shareBtnEl = container.querySelector("#nv2-share-btn") as HTMLElement | null;
      const r = shareBtnEl?.getBoundingClientRect();
      const anchor = r ? { x: r.left, y: r.top, w: r.width, h: r.height } : undefined;
      state.notesShareMenuOpen = false;
      const reasons = String(detail.sensitive_reasons || "");
      if (detail.private || reasons.trim()) {
        state.notesExportConfirm = {
          action: act,
          noteId: detail.note_id,
          privateFlag: Boolean(detail.private),
          reasons,
          anchor,
        };
        renderNotesV2View(container, actions, deps);
        return;
      }
      renderNotesV2View(container, actions, deps);
      void actions.onExportNote?.({
        note: detail,
        action: act,
        confirmedPrivate: false,
        anchor,
      });
    });
  });
  container.querySelector("#nv2-export-cancel-btn")?.addEventListener("click", () => {
    state.notesExportConfirm = null;
    renderNotesV2View(container, actions, deps);
  });
  container.querySelector("#nv2-export-confirm-modal")?.addEventListener("click", (ev) => {
    if (ev.target === ev.currentTarget) {
      state.notesExportConfirm = null;
      renderNotesV2View(container, actions, deps);
    }
  });
  container.querySelector("#nv2-export-confirm-btn")?.addEventListener("click", () => {
    const req = state.notesExportConfirm;
    if (!req) return;
    state.notesExportConfirm = null;
    renderNotesV2View(container, actions, deps);
    void actions.onExportNote?.({
      note: detail,
      action: req.action,
      confirmedPrivate: true,
      anchor: req.anchor,
    });
  });
  container.querySelector("#notes-pin-btn")?.addEventListener("click", () => {
    void sidecarSaveNoteV2({ note_id: detail.note_id, pinned: !detail.pinned }).then((res) => {
      if (res.ok && res.note) {
        state.notesActiveDetail = res.note;
        void actions.onRefreshNotes(true);
      }
    });
  });
  container.querySelector("#nv2-pin-chat-btn")?.addEventListener("click", () => {
    void sidecarSaveNoteV2({
      note_id: detail.note_id,
      chat_pinned: !detail.chat_pinned,
    } as Record<string, unknown> & { note_id: string }).then((res) => {
      if (res.ok && res.note) {
        state.notesActiveDetail = res.note;
        renderNotesV2View(container, actions, deps);
      }
    });
  });
  container.querySelector("#nv2-private-btn")?.addEventListener("click", () => {
    void sidecarSaveNoteV2({ note_id: detail.note_id, private: !detail.private }).then((res) => {
      if (res.ok && res.note) {
        state.notesActiveDetail = res.note;
        state.notesBrainConnections = null;
        renderNotesV2View(container, actions, deps);
        void loadBrainConnections(detail.note_id, container, actions, deps);
      }
    });
  });
  container.querySelector("#nv2-history-btn")?.addEventListener("click", () => {
    state.notesHistoryOpen = true;
    void sidecarFetchNoteVersions(detail.note_id).then((res) => {
      state.notesVersions = res.versions ?? [];
      renderNotesV2View(container, actions, deps);
      document.getElementById("nv2-history")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    });
  });
  container.querySelector("#notes-delete-btn")?.addEventListener("click", () => {
    triggerBulkSoftDelete([detail.note_id]);
  });

  container.querySelectorAll("[data-nv2-editor-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const nextMode = (btn as HTMLElement).getAttribute("data-nv2-editor-mode") as "rich" | "markdown";
      if (!nextMode || nextMode === getNotesEditorMode()) return;
      if (nextMode === "markdown" && isRichEditorMountedForCurrentNote() && v2EditorHandle) {
        const md = v2EditorHandle.getMarkdown();
        detail.notes_body = md;
      }
      setNotesEditorMode(nextMode);
      renderNotesV2View(container, actions, deps);
    });
  });

  container.querySelector("#nv2-ext-reload-btn")?.addEventListener("click", () => {
    state.notesExternalEditBanner = "";
    v2ForceReloadNoteId = detail.note_id;
    void actions.onSelectNote(detail.note_id);
  });
  container.querySelector("#nv2-ext-dismiss-btn")?.addEventListener("click", () => {
    state.notesExternalEditBanner = "";
    renderNotesV2View(container, actions, deps);
  });

  // Title & body autosave + slash insert bar + paste URL/file + drag-drop
  const titleEl = container.querySelector("#notes-title-input") as HTMLInputElement | null;
  const bodyEl = container.querySelector("#notes-body-editor") as HTMLTextAreaElement | null;
  let hasManualTitle = Boolean((titleEl?.value ?? "").trim());
  const triggerSave = () => {
    const rawBody = bodyEl?.value ?? detail.notes_body;
    const rawTitle = (titleEl?.value ?? "").trim();
    if (rawTitle) hasManualTitle = true;
    const derivedTitle =
      !hasManualTitle && (isDefaultAutoTitle(detail.title) || Boolean(deriveTitleFromBody(detail.notes_body)))
        ? deriveTitleFromBody(rawBody)
        : "";
    detail.title = rawTitle || derivedTitle || detail.title;
    if (!hasManualTitle && titleEl) {
      titleEl.placeholder = derivedTitle || t("notes.v2_title_placeholder");
    }
    detail.notes_body = rawBody;
    scheduleV2Save(
      detail,
      { title: detail.title, notes_body: detail.notes_body },
      (saved) => {
        const cardTitle = container.querySelector(
          `[data-note-select="${CSS.escape(saved.note_id)}"] .nv2-row-title`
        );
        if (cardTitle) cardTitle.textContent = saved.title;
      }
    );
  };
  titleEl?.addEventListener("input", triggerSave);
  bodyEl?.addEventListener("input", () => {
    if (bodyEl.readOnly) return;
    if (isNotesWysiwygEnabled() && getNotesEditorMode() === "markdown") {
      v2MarkdownDirtyNoteId = detail.note_id;
    }
    const val = bodyEl.value;
    const pos = bodyEl.selectionStart ?? val.length;
    const before = val.slice(0, pos);
    if (/(?:^|\n)\/$/.test(before) && !state.notesInsertBarOpen) {
      state.notesInsertBarOpen = true;
      detail.notes_body = val.slice(0, pos - 1) + val.slice(pos);
      renderNotesV2View(container, actions, deps);
      return;
    }
    triggerSave();
  });

  const handleLinkParse = (url: string, forceRefresh = false) => {
    handleLinkParseForNote(detail, url, forceRefresh, container, actions, deps);
  };

  bodyEl?.addEventListener("paste", (ev) => {
    const items = ev.clipboardData?.items;
    if (items) {
      const files: File[] = [];
      for (const item of Array.from(items)) {
        if (item.kind === "file") {
          const file = item.getAsFile();
          if (file) files.push(file);
        }
      }
      if (files.length > 0) {
        ev.preventDefault();
        importNoteFilesForNote(detail, files, true, container, actions, deps);
        return;
      }
    }
    const text = ev.clipboardData?.getData("text/plain")?.trim() || "";
    if (/^https?:\/\/\S+$/i.test(text)) {
      ev.preventDefault();
      handleLinkParse(text, false);
    }
  });

  const sheet = container.querySelector("#nv2-editor-sheet") as HTMLElement | null;
  sheet?.addEventListener("dragover", (e) => e.preventDefault());
  sheet?.addEventListener("drop", (ev) => {
    ev.preventDefault();
    const files = ev.dataTransfer?.files;
    if (!files || files.length === 0) return;
    importNoteFilesForNote(detail, Array.from(files), false, container, actions, deps);
  });

  // Inline tags
  container.querySelector("#nv2-add-tag-btn")?.addEventListener("click", () => {
    state.notesInsertMode = "tag";
    renderNotesV2View(container, actions, deps);
    (document.getElementById("nv2-new-tag-input") as HTMLInputElement | null)?.focus();
  });
  const tagInput = container.querySelector("#nv2-new-tag-input") as HTMLInputElement | null;
  tagInput?.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      state.notesInsertMode = "";
      renderNotesV2View(container, actions, deps);
      return;
    }
    if (e.key === "Enter") {
      e.preventDefault();
      const val = tagInput.value.trim().replace(/^#+/, "").toLowerCase();
      state.notesInsertMode = "";
      if (!val) {
        renderNotesV2View(container, actions, deps);
        return;
      }
      const merged = [...new Set([...(detail.tags ?? []), val])];
      void sidecarSaveNoteV2({ note_id: detail.note_id, tags: merged }).then((res) => {
        if (res.ok && res.note) {
          state.notesActiveDetail = res.note;
          void actions.onRefreshNotes(true);
        }
      });
    }
  });
  container.querySelectorAll("[data-nv2-remove-tag]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const rm = (btn as HTMLElement).getAttribute("data-nv2-remove-tag") ?? "";
      const nextTags = (detail.tags ?? []).filter((x) => x !== rm);
      void sidecarSaveNoteV2({ note_id: detail.note_id, tags: nextTags }).then((res) => {
        if (res.ok && res.note) {
          state.notesActiveDetail = res.note;
          void actions.onRefreshNotes(true);
        }
      });
    });
  });

  // + Insert bar
  container.querySelector("#nv2-insert-toggle")?.addEventListener("click", (ev) => {
    if (isRichEditorMountedForCurrentNote() && v2EditorHandle) {
      state.notesInsertBarOpen = false;
      v2EditorHandle.openInsertMenu(ev.currentTarget as HTMLElement);
      return;
    }
    state.notesInsertBarOpen = !state.notesInsertBarOpen;
    if (!state.notesInsertBarOpen) state.notesInsertMode = "";
    renderNotesV2View(container, actions, deps);
  });
  container.querySelector("#nv2-insert-cancel")?.addEventListener("click", () => {
    state.notesInsertMode = "";
    renderNotesV2View(container, actions, deps);
  });

  const fileInput = container.querySelector("#nv2-media-file-input") as HTMLInputElement | null;
  fileInput?.addEventListener("change", () => {
    const f = fileInput.files?.[0];
    if (!f) return;
    importNoteFilesForNote(detail, [f], false, container, actions, deps);
    fileInput.value = "";
  });

  container.querySelectorAll("[data-nv2-insert]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const kind = (btn as HTMLElement).getAttribute("data-nv2-insert") ?? "";
      triggerInsertAction(kind, container, detail, actions, deps, fileInput);
    });
  });

  // Inline link prompt submit
  container.querySelector("#nv2-link-add-confirm")?.addEventListener("click", () => {
    const url = (container.querySelector("#nv2-link-url-input") as HTMLInputElement | null)?.value.trim() || "";
    if (!url) return;
    state.notesInsertMode = "";
    state.notesInsertBarOpen = false;
    handleLinkParse(url, false);
  });

  // Assist actions & cloud preview confirmation
  container.querySelectorAll("[data-nv2-assist-run]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const act = el.getAttribute("data-nv2-assist-run") ?? "summarize";
      const style = el.getAttribute("data-nv2-assist-style") ?? "clearer";
      state.notesInsertMode = "";
      state.notesInsertBarOpen = false;
      void sidecarRunNoteAssist({
        action: act,
        note_id: detail.note_id,
        style,
        use_cloud: false,
      }).then((res) => {
        if (res.ok && res.note) {
          state.notesActiveDetail = res.note;
          renderNotesV2View(container, actions, deps);
        } else {
          actions.onToast?.(assistErrorText(res.error), "danger");
        }
      });
    });
  });

  container.querySelectorAll("[data-nv2-assist-cloud-preview]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const act = (btn as HTMLElement).getAttribute("data-nv2-assist-cloud-preview") ?? "summarize";
      void sidecarPreviewNoteAssist({
        action: act,
        note_id: detail.note_id,
        use_cloud: true,
      }).then((prev) => {
        if (!prev.ok) {
          actions.onToast?.(assistErrorText(prev.error), "danger");
          return;
        }
        state.notesCloudPreview = {
          ...prev,
          pending_payload: {
            action: act,
            note_id: detail.note_id,
            model_id: prev.model,
            insert_block: true,
          },
        };
        renderNotesV2View(container, actions, deps);
      });
    });
  });

  container.querySelector("#nv2-cloud-cancel-btn")?.addEventListener("click", () => {
    state.notesCloudPreview = null;
    renderNotesV2View(container, actions, deps);
  });
  container.querySelector("#nv2-cloud-confirm-btn")?.addEventListener("click", () => {
    const prev = state.notesCloudPreview;
    if (!prev || !prev.pending_payload) return;
    state.notesCloudPreview = null;
    state.notesInsertMode = "";
    state.notesInsertBarOpen = false;
    void sidecarRunNoteAssist({
      ...prev.pending_payload,
      use_cloud: true,
      cloud_confirmed: true,
      cloud_text_hash: prev.outgoing_hash,
    }).then((res) => {
      if (res.ok && res.note) {
        state.notesActiveDetail = res.note;
        renderNotesV2View(container, actions, deps);
      } else {
        actions.onToast?.(assistErrorText(res.error), "danger");
      }
    });
  });

  container.querySelectorAll("[data-nv2-gen-decide]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const decision = el.getAttribute("data-nv2-gen-decide") as "keep" | "discard" | "undo";
      const bid = el.getAttribute("data-nv2-gen-id") ?? "";
      if (!bid || !decision) return;
      void sidecarDecideNoteAssistBlock({
        note_id: detail.note_id,
        block_id: bid,
        decision,
      }).then((res) => {
        if (res.ok && res.note) {
          state.notesActiveDetail = res.note;
          renderNotesV2View(container, actions, deps);
        }
      });
    });
  });

  // Link card open & retry
  container.querySelectorAll("[data-note-open-link]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const url = el.getAttribute("data-note-open-link") ?? "";
      const title = el.getAttribute("data-note-open-title") ?? url;
      if (url) actions.onOpenSourceUrl(url, title);
    });
  });
  container.querySelectorAll("[data-note-retry-link]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const url = (btn as HTMLElement).getAttribute("data-note-retry-link") ?? "";
      if (!url) return;
      handleLinkParse(url, true);
    });
  });

  // Action items
  container.querySelectorAll("[data-note-action-toggle]").forEach((chk) => {
    chk.addEventListener("change", () => {
      const idx = Number((chk as HTMLElement).getAttribute("data-note-action-toggle"));
      const items = [...(detail.action_items ?? [])];
      if (!items[idx]) return;
      items[idx] = { ...items[idx], done: Boolean((chk as HTMLInputElement).checked) };
      detail.action_items = items;
      void sidecarSaveNoteV2({ note_id: detail.note_id, action_items: items }).then((res) => {
        if (res.ok && res.note) {
          state.notesActiveDetail = res.note;
          renderNotesV2View(container, actions, deps);
        }
      });
    });
  });
  container.querySelectorAll("[data-note-action-remove]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = Number((btn as HTMLElement).getAttribute("data-note-action-remove"));
      const items = (detail.action_items ?? []).filter((_, i) => i !== idx);
      detail.action_items = items;
      void sidecarSaveNoteV2({ note_id: detail.note_id, action_items: items }).then((res) => {
        if (res.ok && res.note) {
          state.notesActiveDetail = res.note;
          renderNotesV2View(container, actions, deps);
        }
      });
    });
  });
  const addActInput = container.querySelector("#notes-new-action-input") as HTMLInputElement | null;
  const submitNewAction = () => {
    const txt = (addActInput?.value ?? "").trim();
    if (!txt) return;
    const items = [...(detail.action_items ?? []), { text: txt, done: false }];
    detail.action_items = items;
    void sidecarSaveNoteV2({ note_id: detail.note_id, action_items: items }).then((res) => {
      if (res.ok && res.note) {
        state.notesActiveDetail = res.note;
        renderNotesV2View(container, actions, deps);
      }
    });
  };
  container.querySelector("#notes-add-action-btn")?.addEventListener("click", submitNewAction);
  addActInput?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      submitNewAction();
    }
  });

  // Disclosures & version restore & Brain links
  container.querySelectorAll("[data-nv2-toggle-disc]").forEach((trig) => {
    trig.addEventListener("click", () => {
      const key = (trig as HTMLElement).getAttribute("data-nv2-toggle-disc");
      if (key === "transcript") {
        state.notesTranscriptOpen = !state.notesTranscriptOpen;
        renderNotesV2View(container, actions, deps);
      } else if (key === "history") {
        state.notesHistoryOpen = !state.notesHistoryOpen;
        if (state.notesHistoryOpen) {
          void sidecarFetchNoteVersions(detail.note_id).then((res) => {
            state.notesVersions = res.versions ?? [];
            renderNotesV2View(container, actions, deps);
          });
        } else {
          renderNotesV2View(container, actions, deps);
        }
      } else if (key === "brain") {
        state.notesBrainOpen = !state.notesBrainOpen;
        if (state.notesBrainOpen && !state.notesBrainConnections) {
          void loadBrainConnections(detail.note_id, container, actions, deps);
        } else {
          renderNotesV2View(container, actions, deps);
        }
      }
    });
  });

  container.querySelectorAll("[data-nv2-restore-ver]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const vid = (btn as HTMLElement).getAttribute("data-nv2-restore-ver") ?? "";
      if (!vid) return;
      void sidecarRestoreNoteVersion(detail.note_id, vid).then((res) => {
        if (res.ok && res.note) {
          state.notesActiveDetail = res.note;
          v2ForceReloadNoteId = res.note.note_id;
          notesEditorApi.replaceAll(res.note.notes_body, { emitSave: false, resetHistory: true });
          void actions.onRefreshNotes(true);
        }
      });
    });
  });

  container.querySelectorAll("[data-nv2-wikilink]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const title = (btn as HTMLElement).getAttribute("data-nv2-wikilink") ?? "";
      if (!title) return;
      notesEditorApi.appendMarkdown(`[[${title}]]`);
      void loadBrainConnections(detail.note_id, container, actions, deps);
    });
  });
}

/** v0.48: maps sidecar assist error codes to copy (private and sensitive notes never go to cloud models). */
function assistErrorText(err: string | undefined): string {
  if (err && err.includes("private_note_cloud")) return t("notes.assist_private_cloud");
  return err || t("notes.status_error");
}

async function loadBrainConnections(
  noteId: string,
  container: HTMLElement,
  actions: NotesViewActions,
  deps: NotesV2Deps
): Promise<void> {
  const res = await sidecarFetchNoteConnections(noteId);
  if (state.notesActiveDetail?.note_id === noteId && res.ok) {
    state.notesBrainConnections = {
      backlinks: res.backlinks ?? [],
      related: res.related ?? [],
      suppressed: res.related_suppressed || "",
    };
    renderNotesV2View(container, actions, deps);
  }
}
