/**
 * Lazy-loaded entry point for the Satz Notes v2 WYSIWYG body editor (`import("./notes_editor")`).
 */
export {
  destroyNotesBodyEditor,
  detachNotesBodyEditor,
  getActiveNotesEditorView,
  mountNotesBodyEditor,
  type EditorUiStrings,
  type MountedNotesEditorHandle,
  type NotesBodyMountOptions,
} from "./editor";
export type {
  KnownNoteCandidate,
  KnownTagCandidate,
  UiAllStrings,
  UiHostCallbacks,
} from "./ui";
export {
  extractTagsAndWikiLinksFromDoc,
  hasMdBlocks,
  isRoundTripIdentical,
  looksLikeMarkdown,
  parseNoteMarkdown,
  sanitizePastedHtmlToDoc,
  serializeNoteDoc,
  serializeSliceToMarkdown,
} from "./markdown";
export { inspectRemoteImageUrl, isAllowedLinkHref } from "./schema";
