import { listen, type UnlistenFn } from "@tauri-apps/api/event";
import { apiReadNotesDropAsset, sidecarImportNoteAsset } from "./api";
import { t } from "./i18n";
import {
  appendLiveSegmentToNotesV2Dom,
  refreshNotesV2Workspace,
  renderNotesV2View,
} from "./notes_v2";
import { state } from "./state";
import type { NoteDetail, NoteTranscriptSegment } from "./types";

export type NoteExportAction = "save-md" | "save-zip" | "copy-md" | "native-share";

export interface NotesViewActions {
  onRefreshNotes: (preserveSelection?: boolean) => Promise<void>;
  onCreateManualNote: () => Promise<void>;
  onStartRecording: (mode: "meeting" | "thought") => Promise<void>;
  onPauseResumeRecording?: () => void;
  onStopRecording?: () => void;
  onClipActivePageToNote?: (noteId: string) => void;
  onSelectNote: (noteId: string) => Promise<void>;
  onDeleteNote: (noteId: string) => Promise<void>;
  onExportNote?: (opts: {
    note: NoteDetail;
    action: NoteExportAction;
    confirmedPrivate?: boolean;
    anchor?: { x: number; y: number; w: number; h: number };
  }) => Promise<void>;
  onDraftFollowUpEmail: (note: NoteDetail) => void;
  onOpenSourceUrl: (url: string, title: string) => void;
  onUnlockProfile?: (profileId: string, pin: string) => void | Promise<void>;
  onUnlockProfileKeychain?: (profileId: string) => void | Promise<void>;
  onCreateProfile?: (name: string, pin: string) => void | Promise<void>;
  onImportProfileFile?: (bundleB64: string, pin: string, localPin?: string) => void | Promise<void>;
  onToast?: (msg: string, variant?: "info" | "danger") => void;
}

let notesNativeDropUnlisten: UnlistenFn | null = null;
const notesAssetUrlCache = new Map<string, string>();

async function importDroppedPathsToActiveNote(
  paths: string[],
  container: HTMLElement,
  actions: NotesViewActions
): Promise<void> {
  const detail = state.notesActiveDetail;
  if (!detail) return;
  for (const rawPath of paths) {
    try {
      const payload = await apiReadNotesDropAsset(rawPath);
      const res = await sidecarImportNoteAsset({
        note_id: detail.note_id,
        filename: payload.filename,
        data_b64: payload.data_b64,
        alt: payload.filename,
      });
      if (res.ok && res.note) {
        state.notesActiveDetail = res.note;
        renderNotesView(container, actions);
      } else {
        actions.onToast?.(t("notes.asset_import_failed", { error: res.error || "Import failed" }), "danger");
      }
    } catch (err) {
      actions.onToast?.(t("notes.asset_import_failed", { error: String(err) }), "danger");
    }
  }
}

function arrayBufferToBase64(buf: ArrayBuffer): string {
  const bytes = new Uint8Array(buf);
  let bin = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    bin += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  return btoa(bin);
}

function ensureNotesNativeDropListener(container: HTMLElement, actions: NotesViewActions): void {
  if (notesNativeDropUnlisten) return;
  void listen<{ kind: string; paths: string[] }>("satz://notes-file-drop", (ev) => {
    const activeConv = state.activeDetail?.conversation;
    if (!activeConv || activeConv.origin !== "notes" || !state.notesActiveDetail) return;
    if (ev.payload?.kind === "drop" && Array.isArray(ev.payload.paths) && ev.payload.paths.length > 0) {
      void importDroppedPathsToActiveNote(ev.payload.paths, container, actions);
    }
  })
    .then((unlisten) => {
      notesNativeDropUnlisten = unlisten;
    })
    .catch(() => {
      // Non-Tauri browser preview ignores native event registration
    });
}

export function appendLiveSegmentToNotesDom(noteId: string, seg: NoteTranscriptSegment): void {
  appendLiveSegmentToNotesV2Dom(noteId, seg);
}

export function renderNotesView(container: HTMLElement, actions: NotesViewActions): void {
  renderNotesV2View(container, actions, {
    notesAssetUrlCache,
    arrayBufferToBase64,
    importDroppedPathsToActiveNote,
    ensureNotesNativeDropListener,
  });
}

export async function refreshNotesWorkspace(preserveSelection = true): Promise<void> {
  await refreshNotesV2Workspace(preserveSelection);
}
