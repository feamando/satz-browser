import { sidecarGetNoteDetail, sidecarListNotes, sidecarSaveNote, sidecarSummarizeNote } from "./api";
import { icon } from "./design-system/icons";
import { t } from "./i18n";
import { bindInlineProfileGateEvents, renderInlineProfileGateHtml } from "./profile_prompt";
import { escapeHtml, formatClockSecs, formatRelativeTime, state } from "./state";
import type { NoteActionItem, NoteDetail, NoteFilterMode, NoteMode, NoteTranscriptSegment } from "./types";

export interface NotesViewActions {
  onRefreshNotes: (preserveSelection?: boolean) => Promise<void>;
  onCreateManualNote: () => Promise<void>;
  onStartRecording: (mode: "meeting" | "thought") => Promise<void>;
  onSelectNote: (noteId: string) => Promise<void>;
  onDeleteNote: (noteId: string) => Promise<void>;
  onDraftFollowUpEmail: (note: NoteDetail) => void;
  onOpenSourceUrl: (url: string, title: string) => void;
  onUnlockProfile?: (profileId: string, pin: string) => void | Promise<void>;
  onUnlockProfileKeychain?: (profileId: string) => void | Promise<void>;
  onCreateProfile?: (name: string, pin: string) => void | Promise<void>;
  onImportProfileFile?: (bundleB64: string, pin: string, localPin?: string) => void | Promise<void>;
  onToast?: (msg: string, variant?: "info" | "danger") => void;
}

let notesSearchTimer: number | null = null;
let notesAutosaveTimer: number | null = null;
let pendingSaveNoteId = "";

function modeBadgeLabel(mode: NoteMode): string {
  if (mode === "meeting") return t("notes.mode_meeting");
  if (mode === "thought") return t("notes.mode_thought");
  return t("notes.mode_manual");
}

function updateSaveStatusDom(label: string): void {
  state.notesSaveStatus = label;
  const el = document.getElementById("notes-save-status");
  if (el) {
    el.textContent = label;
  }
}

function renderTranscriptSegmentsHtml(
  segments: NoteTranscriptSegment[],
  isLiveRecording: boolean
): string {
  if (!segments || segments.length === 0) {
    return `<div class="muted notes-empty-sec">${escapeHtml(
      isLiveRecording ? t("notes.transcript_listening") : t("notes.transcript_empty")
    )}</div>`;
  }
  return segments
    .map((seg) => {
      const spk = seg.speaker || "You";
      const spkCls = spk.toLowerCase() === "meeting" ? "meeting" : "you";
      return `
        <div class="note-seg-row">
          <span class="note-seg-ts">${escapeHtml(seg.ts_label || formatClockSecs(seg.ts_secs))}</span>
          <span class="badge soft note-seg-spk ${spkCls}">${escapeHtml(spk)}</span>
          <span class="note-seg-txt">${escapeHtml(seg.text)}</span>
        </div>
      `;
    })
    .join("");
}

export function appendLiveSegmentToNotesDom(noteId: string, seg: NoteTranscriptSegment): void {
  const detail = state.notesActiveDetail;
  if (!detail || detail.note_id !== noteId) return;
  detail.transcript = [...(detail.transcript || []), seg];
  const listEl = document.getElementById("notes-transcript-list");
  if (!listEl) return;
  const isRec =
    Boolean(state.audioRecording) &&
    (state.audioRecording?.note_id === noteId) &&
    (state.audioRecording?.state === "recording" || state.audioRecording?.state === "paused");
  listEl.innerHTML = renderTranscriptSegmentsHtml(detail.transcript, isRec);
  listEl.scrollTop = listEl.scrollHeight;
}

function scheduleDebouncedNoteSave(
  noteId: string,
  patchBuilder: () => {
    title?: string;
    summary?: string;
    notes_body?: string;
    action_items?: NoteActionItem[];
  },
  onSaved?: (note: NoteDetail) => void
): void {
  if (notesAutosaveTimer !== null) {
    window.clearTimeout(notesAutosaveTimer);
  }
  pendingSaveNoteId = noteId;
  updateSaveStatusDom(t("notes.status_saving"));
  notesAutosaveTimer = window.setTimeout(() => {
    notesAutosaveTimer = null;
    const patch = patchBuilder();
    void sidecarSaveNote({ note_id: pendingSaveNoteId, ...patch }).then((res) => {
      if (res.ok && res.note) {
        if (state.notesActiveDetail?.note_id === res.note.note_id) {
          state.notesActiveDetail = res.note;
        }
        state.notesList = state.notesList.map((n) =>
          n.note_id === res.note!.note_id ? { ...n, ...res.note! } : n
        );
        updateSaveStatusDom(t("notes.status_saved"));
        onSaved?.(res.note);
      } else {
        updateSaveStatusDom(t("notes.status_error"));
      }
    });
  }, 600);
}

export function renderNotesView(container: HTMLElement, actions: NotesViewActions): void {
  const profile = state.knowledge.profile;
  const isUnlocked = Boolean(profile?.unlocked && profile?.active_profile);

  if (!isUnlocked) {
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
  const filters: Array<{ id: NoteFilterMode; label: string; count: number }> = [
    { id: "all", label: t("notes.filter_all"), count: counts.all },
    { id: "meeting", label: t("notes.filter_meetings"), count: counts.meeting },
    { id: "thought", label: t("notes.filter_thoughts"), count: counts.thought },
    { id: "manual", label: t("notes.filter_manual"), count: counts.manual },
    { id: "pinned", label: t("notes.filter_pinned"), count: counts.pinned },
  ];

  const detail = state.notesActiveDetail;
  const isDetailRecording = Boolean(
    detail &&
      state.audioRecording &&
      state.audioRecording.note_id === detail.note_id &&
      (state.audioRecording.state === "recording" || state.audioRecording.state === "paused")
  );
  const confirmDelete = Boolean(detail && state.notesDeleteConfirmId === detail.note_id);

  const listHtml = state.notesLoading && state.notesList.length === 0
    ? `<div class="muted notes-empty-pad">${escapeHtml(t("common.loading"))}</div>`
    : state.notesList.length === 0
      ? `<div class="muted notes-empty-pad">${escapeHtml(
          state.notesSearchQuery.trim() ? t("notes.empty_search") : t("notes.empty_list")
        )}</div>`
      : state.notesList
          .map((item) => {
            const isActive = detail?.note_id === item.note_id || state.notesSelectedId === item.note_id;
            const itemRec =
              state.audioRecording?.note_id === item.note_id &&
              (state.audioRecording.state === "recording" || state.audioRecording.state === "paused");
            const rel = item.updated_iso ? formatRelativeTime(item.updated_iso) : "";
            return `
              <button
                type="button"
                class="notes-list-card ${isActive ? "active" : ""}"
                data-note-select="${escapeHtml(item.note_id)}"
              >
                <div class="notes-card-top">
                  <span class="badge soft">${escapeHtml(modeBadgeLabel(item.mode))}</span>
                  ${itemRec ? `<i class="dot rec" title="${escapeHtml(t("rail.notes_recording"))}"></i>` : ""}
                  ${item.pinned ? `<span class="notes-pin-mark" title="${escapeHtml(t("common.pinned"))}">${icon("star", "ico-sm")}</span>` : ""}
                  <span class="notes-card-date">${escapeHtml(rel)}</span>
                </div>
                <div class="notes-card-title">${escapeHtml(item.title || t("notes.untitled"))}</div>
                <div class="notes-card-meta">
                  ${item.duration_secs > 0 ? `<span>${escapeHtml(formatClockSecs(item.duration_secs))}</span>` : ""}
                  ${item.action_items_count > 0 ? `<span>${escapeHtml(t("notes.action_count", { count: item.action_items_count }))}</span>` : ""}
                </div>
                ${item.snippet ? `<div class="notes-card-snip">${escapeHtml(item.snippet)}</div>` : ""}
              </button>
            `;
          })
          .join("");

  const actionItems = detail?.action_items ?? [];
  const detailHtml = !detail
    ? `
      <div class="notes-detail-empty">
        ${icon("doc", "ico-lg")}
        <div class="notes-detail-empty-title">${escapeHtml(t("notes.select_prompt"))}</div>
        <div class="muted">${escapeHtml(t("notes.select_sub"))}</div>
      </div>
    `
    : `
      <div class="notes-detail-head">
        <input
          id="notes-title-input"
          class="input notes-title-input"
          type="text"
          value="${escapeHtml(detail.title)}"
          placeholder="${escapeHtml(t("notes.title_placeholder"))}"
        />
        <div class="notes-detail-actions">
          <span id="notes-save-status" class="muted notes-save-status">${escapeHtml(state.notesSaveStatus || t("notes.status_saved"))}</span>
          <button
            id="notes-pin-btn"
            class="icon-btn ${detail.pinned ? "active on" : ""}"
            type="button"
            title="${escapeHtml(detail.pinned ? t("common.unpin") : t("common.pin"))}"
          >
            ${icon("star", "ico-sm")}
          </button>
          <button
            id="notes-summarize-btn"
            class="btn"
            type="button"
            ${state.notesSummarizing ? "disabled" : ""}
            title="${escapeHtml(t("notes.summarize_title"))}"
          >
            ${icon("spark", "ico-sm")}
            <span>${escapeHtml(state.notesSummarizing ? t("notes.summarizing") : t("notes.summarize_btn"))}</span>
          </button>
          <button
            id="notes-draft-email-btn"
            class="btn"
            type="button"
            title="${escapeHtml(t("notes.draft_email_title"))}"
          >
            ${icon("mail", "ico-sm")}
            <span>${escapeHtml(t("notes.draft_email_btn"))}</span>
          </button>
          ${
            detail.source_url
              ? `<button id="notes-open-source-btn" class="btn" type="button" title="${escapeHtml(detail.source_url)}">${icon("external", "ico-sm")}<span>${escapeHtml(t("notes.open_source"))}</span></button>`
              : ""
          }
          <button
            id="notes-delete-btn"
            class="btn ${confirmDelete ? "danger" : ""}"
            type="button"
            title="${escapeHtml(t("common.delete"))}"
          >
            ${icon("trash", "ico-sm")}
            <span>${escapeHtml(confirmDelete ? t("notes.confirm_delete") : t("common.delete"))}</span>
          </button>
        </div>
      </div>

      <div class="notes-detail-meta">
        <span class="badge soft">${escapeHtml(modeBadgeLabel(detail.mode))}</span>
        ${isDetailRecording ? `<span class="badge danger">${escapeHtml(t("rail.notes_recording"))}</span>` : ""}
        ${detail.duration_secs > 0 ? `<span class="muted">${escapeHtml(formatClockSecs(detail.duration_secs))}</span>` : ""}
        <span class="muted">${escapeHtml(t("notes.words_count", { count: detail.word_count }))}</span>
        <span class="muted notes-md-path" title="${escapeHtml(detail.abs_path || detail.md_rel_path)}">${escapeHtml(detail.md_rel_path)}</span>
      </div>

      <div class="notes-detail-scroll">
        <section class="notes-section">
          <div class="notes-sec-head">${escapeHtml(t("notes.sec_summary"))}</div>
          <textarea
            id="notes-summary-editor"
            class="input notes-summary-editor"
            rows="3"
            placeholder="${escapeHtml(t("notes.summary_placeholder"))}"
          >${escapeHtml(detail.summary)}</textarea>
        </section>

        <section class="notes-section">
          <div class="notes-sec-head">${escapeHtml(t("notes.sec_actions"))}</div>
          <div id="notes-action-items-list" class="notes-actions-list">
            ${
              actionItems.length === 0
                ? `<div class="muted notes-empty-sec">${escapeHtml(t("notes.actions_empty"))}</div>`
                : actionItems
                    .map(
                      (ai, idx) => `
                  <div class="notes-action-row">
                    <label class="notes-action-check">
                      <input type="checkbox" data-note-action-toggle="${idx}" ${ai.done ? "checked" : ""} />
                      <span class="${ai.done ? "done" : ""}">${escapeHtml(ai.text)}</span>
                    </label>
                    <button type="button" class="icon-btn notes-action-del" data-note-action-remove="${idx}" title="${escapeHtml(t("common.remove"))}">${icon("x", "ico-sm")}</button>
                  </div>
                `
                    )
                    .join("")
            }
          </div>
          <div class="notes-action-add-row">
            <input
              id="notes-new-action-input"
              class="input"
              type="text"
              placeholder="${escapeHtml(t("notes.add_action_placeholder"))}"
            />
            <button id="notes-add-action-btn" class="btn" type="button">${escapeHtml(t("common.add"))}</button>
          </div>
        </section>

        <section class="notes-section">
          <div class="notes-sec-head">${escapeHtml(t("notes.sec_notes"))}</div>
          <textarea
            id="notes-body-editor"
            class="input notes-body-editor"
            rows="8"
            placeholder="${escapeHtml(t("notes.body_placeholder"))}"
          >${escapeHtml(detail.notes_body)}</textarea>
        </section>

        <section class="notes-section">
          <div class="notes-sec-head">
            <span>${escapeHtml(t("notes.sec_transcript"))}</span>
            <span class="muted">${escapeHtml(String((detail.transcript ?? []).length))}</span>
          </div>
          <div id="notes-transcript-list" class="notes-transcript-list">
            ${renderTranscriptSegmentsHtml(detail.transcript ?? [], isDetailRecording)}
          </div>
        </section>
      </div>
    `;

  container.innerHTML = `
    <div class="notes-shell">
      <div class="notes-toolbar">
        <div class="notes-filter-group" role="group" aria-label="${escapeHtml(t("common.notes"))}">
          ${filters
            .map(
              (f) => `
            <button
              type="button"
              class="chip ${state.notesFilterMode === f.id ? "on" : ""}"
              data-notes-filter="${f.id}"
            >
              <span>${escapeHtml(f.label)}</span>
              ${f.count > 0 ? `<span class="count">${f.count}</span>` : ""}
            </button>
          `
            )
            .join("")}
        </div>
        <div class="notes-search-wrap">
          ${icon("search", "ico-sm")}
          <input
            id="notes-search-input"
            class="input notes-search-input"
            type="search"
            value="${escapeHtml(state.notesSearchQuery)}"
            placeholder="${escapeHtml(t("notes.search_placeholder"))}"
          />
        </div>
        <div class="notes-toolbar-btns">
          <button id="notes-rec-meeting-btn" class="btn" type="button">
            ${icon("rec", "ico-sm")}
            <span>${escapeHtml(t("voice.record_meeting"))}</span>
          </button>
          <button id="notes-rec-thought-btn" class="btn" type="button">
            ${icon("mic", "ico-sm")}
            <span>${escapeHtml(t("voice.record_thought"))}</span>
          </button>
          <button id="notes-new-manual-btn" class="btn primary" type="button">
            ${icon("plus", "ico-sm")}
            <span>${escapeHtml(t("notes.new_btn"))}</span>
          </button>
        </div>
      </div>

      <div class="notes-split">
        <aside class="notes-list-pane">
          ${listHtml}
        </aside>
        <section class="notes-detail-pane">
          ${detailHtml}
        </section>
      </div>
    </div>
  `;

  bindNotesEvents(container, actions);
}

function bindNotesEvents(container: HTMLElement, actions: NotesViewActions): void {
  container.querySelectorAll("[data-notes-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const f = (btn as HTMLElement).getAttribute("data-notes-filter") as NoteFilterMode | null;
      if (!f || f === state.notesFilterMode) return;
      state.notesFilterMode = f;
      void actions.onRefreshNotes(true);
    });
  });

  const searchInput = container.querySelector("#notes-search-input") as HTMLInputElement | null;
  searchInput?.addEventListener("input", () => {
    state.notesSearchQuery = searchInput.value;
    if (notesSearchTimer !== null) {
      window.clearTimeout(notesSearchTimer);
    }
    notesSearchTimer = window.setTimeout(() => {
      notesSearchTimer = null;
      void actions.onRefreshNotes(true);
    }, 180);
  });

  container.querySelector("#notes-new-manual-btn")?.addEventListener("click", () => {
    void actions.onCreateManualNote();
  });
  container.querySelector("#notes-rec-meeting-btn")?.addEventListener("click", () => {
    void actions.onStartRecording("meeting");
  });
  container.querySelector("#notes-rec-thought-btn")?.addEventListener("click", () => {
    void actions.onStartRecording("thought");
  });

  container.querySelectorAll("[data-note-select]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const nid = (btn as HTMLElement).getAttribute("data-note-select");
      if (nid) {
        state.notesDeleteConfirmId = null;
        void actions.onSelectNote(nid);
      }
    });
  });

  const detail = state.notesActiveDetail;
  if (!detail) return;

  const titleEl = container.querySelector("#notes-title-input") as HTMLInputElement | null;
  const summaryEl = container.querySelector("#notes-summary-editor") as HTMLTextAreaElement | null;
  const bodyEl = container.querySelector("#notes-body-editor") as HTMLTextAreaElement | null;

  const triggerEditorAutoSave = () => {
    const curTitle = titleEl?.value ?? detail.title;
    const curSummary = summaryEl?.value ?? detail.summary;
    const curBody = bodyEl?.value ?? detail.notes_body;
    detail.title = curTitle;
    detail.summary = curSummary;
    detail.notes_body = curBody;
    scheduleDebouncedNoteSave(
      detail.note_id,
      () => ({
        title: titleEl?.value ?? detail.title,
        summary: summaryEl?.value ?? detail.summary,
        notes_body: bodyEl?.value ?? detail.notes_body,
      }),
      (saved) => {
        const cardTitle = container.querySelector(
          `[data-note-select="${CSS.escape(saved.note_id)}"] .notes-card-title`
        );
        if (cardTitle) cardTitle.textContent = saved.title;
      }
    );
  };

  titleEl?.addEventListener("input", triggerEditorAutoSave);
  summaryEl?.addEventListener("input", triggerEditorAutoSave);
  bodyEl?.addEventListener("input", triggerEditorAutoSave);

  container.querySelector("#notes-pin-btn")?.addEventListener("click", () => {
    const nextPin = !detail.pinned;
    detail.pinned = nextPin;
    void sidecarSaveNote({ note_id: detail.note_id, pinned: nextPin }).then((res) => {
      if (res.ok && res.note) {
        state.notesActiveDetail = res.note;
        void actions.onRefreshNotes(true);
      }
    });
  });

  container.querySelector("#notes-summarize-btn")?.addEventListener("click", () => {
    state.notesSummarizing = true;
    renderNotesView(container, actions);
    void sidecarSummarizeNote(detail.note_id, true).then((res) => {
      state.notesSummarizing = false;
      if (res.ok && res.note) {
        state.notesActiveDetail = res.note;
        void actions.onRefreshNotes(true);
      } else {
        actions.onToast?.(res.error || t("notes.summarize_failed"), "danger");
        renderNotesView(container, actions);
      }
    });
  });

  container.querySelector("#notes-draft-email-btn")?.addEventListener("click", () => {
    actions.onDraftFollowUpEmail(detail);
  });

  container.querySelector("#notes-open-source-btn")?.addEventListener("click", () => {
    if (detail.source_url) {
      actions.onOpenSourceUrl(detail.source_url, detail.source_title || detail.title);
    }
  });

  container.querySelector("#notes-delete-btn")?.addEventListener("click", () => {
    if (state.notesDeleteConfirmId !== detail.note_id) {
      state.notesDeleteConfirmId = detail.note_id;
      renderNotesView(container, actions);
      return;
    }
    state.notesDeleteConfirmId = null;
    void actions.onDeleteNote(detail.note_id);
  });

  container.querySelectorAll("[data-note-action-toggle]").forEach((el) => {
    el.addEventListener("change", () => {
      const idx = Number((el as HTMLElement).getAttribute("data-note-action-toggle"));
      if (!Number.isFinite(idx) || !detail.action_items[idx]) return;
      const updated = detail.action_items.map((a, i) =>
        i === idx ? { ...a, done: (el as HTMLInputElement).checked } : a
      );
      detail.action_items = updated;
      void sidecarSaveNote({ note_id: detail.note_id, action_items: updated }).then((res) => {
        if (res.ok && res.note) {
          state.notesActiveDetail = res.note;
          renderNotesView(container, actions);
        }
      });
    });
  });

  container.querySelectorAll("[data-note-action-remove]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = Number((btn as HTMLElement).getAttribute("data-note-action-remove"));
      if (!Number.isFinite(idx)) return;
      const updated = detail.action_items.filter((_, i) => i !== idx);
      detail.action_items = updated;
      void sidecarSaveNote({ note_id: detail.note_id, action_items: updated }).then((res) => {
        if (res.ok && res.note) {
          state.notesActiveDetail = res.note;
          renderNotesView(container, actions);
        }
      });
    });
  });

  const addActionInput = container.querySelector("#notes-new-action-input") as HTMLInputElement | null;
  const addAction = () => {
    const txt = (addActionInput?.value ?? "").trim();
    if (!txt) return;
    const updated = [...(detail.action_items ?? []), { text: txt, done: false }];
    detail.action_items = updated;
    if (addActionInput) addActionInput.value = "";
    void sidecarSaveNote({ note_id: detail.note_id, action_items: updated }).then((res) => {
      if (res.ok && res.note) {
        state.notesActiveDetail = res.note;
        renderNotesView(container, actions);
      }
    });
  };
  container.querySelector("#notes-add-action-btn")?.addEventListener("click", addAction);
  addActionInput?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      addAction();
    }
  });
}

export async function refreshNotesWorkspace(preserveSelection = true): Promise<void> {
  state.notesLoading = true;
  const res = await sidecarListNotes({
    query: state.notesSearchQuery,
    mode: state.notesFilterMode,
    limit: 80,
    offset: 0,
  });
  state.notesLoading = false;
  state.notesList = res.notes ?? [];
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
    const detRes = await sidecarGetNoteDetail(wantedId);
    if (detRes.ok && detRes.note) {
      state.notesActiveDetail = detRes.note;
    } else if (state.notesList[0]?.note_id) {
      state.notesSelectedId = state.notesList[0].note_id;
      const firstDet = await sidecarGetNoteDetail(state.notesList[0].note_id);
      state.notesActiveDetail = firstDet.ok ? (firstDet.note ?? null) : null;
    } else {
      state.notesActiveDetail = null;
    }
  } else {
    state.notesSelectedId = null;
    state.notesActiveDetail = null;
  }
}
