/**
 * Tiptap / ProseMirror editor controller & persistent mount lifecycle for Notes v2.
 * Dynamically imported ONLY when `notes.wysiwyg` is active.
 * ZERO `innerHTML` or `insertAdjacentHTML` with note content anywhere in this module.
 */
import { Editor, Extension, InputRule } from "@tiptap/core";
import History from "@tiptap/extension-history";
import Placeholder from "@tiptap/extension-placeholder";
import { EditorState, Plugin, PluginKey, Selection, TextSelection } from "@tiptap/pm/state";
import type { EditorView, NodeView } from "@tiptap/pm/view";
import { Slice, type Node as PMNode } from "@tiptap/pm/model";
import {
  getNoteEditorCoreExtensions,
  inspectRemoteImageUrl,
  isAllowedLinkHref,
  MdBlockNode,
  RemoteImageNode,
  TagNode,
  WikiLinkNode,
} from "./schema";
import {
  hasMdBlocks,
  insertMarkdownSnippet,
  looksLikeMarkdown,
  parseNoteMarkdown,
  sanitizePastedHtmlToDoc,
  serializeNoteDoc,
  serializeSliceToMarkdown,
  type DocSourceMeta,
} from "./markdown";
import {
  NotesEditorUiController,
  type KnownNoteCandidate,
  type UiAllStrings,
  type UiHostCallbacks,
} from "./ui";

export interface EditorUiStrings {
  bodyAria: string;
  mdBlockEdit: string;
  mdBlockDone: string;
  remoteImgLoad: string;
  remoteImgBlocked: string;
}

export interface NotesBodyMountOptions {
  slot: HTMLElement;
  noteId: string;
  markdown: string;
  placeholder: string;
  strings: EditorUiStrings;
  uiStrings: UiAllStrings;
  uiCallbacks: UiHostCallbacks;
  forceReload?: boolean;
  onDocChanged: (nextMarkdown: string, hasMdBlocks: boolean) => void;
  onHasMdBlocksChanged?: (hasMdBlocks: boolean) => void;
}

export interface MountedNotesEditorHandle {
  noteId: string;
  getMarkdown: () => string;
  hasMdBlocks: () => boolean;
  insertMarkdownAtCursor: (md: string) => void;
  appendMarkdown: (md: string) => void;
  replaceAll: (md: string, opts?: { emitSave?: boolean; resetHistory?: boolean }) => void;
  focusEnd: () => void;
  setEditable: (editable: boolean) => void;
  openInsertMenu: (anchorEl: HTMLElement) => void;
  refreshKnownNotes: () => void;
  detach: () => void;
  destroy: () => void;
}

function makeSafeMdBlockExtension(strings: EditorUiStrings) {
  return MdBlockNode.extend({
    addNodeView() {
      return ({ node, getPos, editor }): NodeView => {
        let currentNode: PMNode = node;
        let editing = false;

        const dom = document.createElement("div");
        dom.className = "nv2-md-block";
        dom.setAttribute("dir", "ltr");
        dom.setAttribute("contenteditable", "false");

        const head = document.createElement("div");
        head.className = "nv2-md-block-head";
        const kindSpan = document.createElement("span");
        kindSpan.textContent = `Markdown (${String(node.attrs.kind || "block")})`;
        const toggleBtn = document.createElement("button");
        toggleBtn.type = "button";
        toggleBtn.className = "nv2-fmt-btn";
        toggleBtn.textContent = strings.mdBlockEdit;
        head.append(kindSpan, toggleBtn);

        const pre = document.createElement("pre");
        pre.className = "nv2-md-block-src";
        pre.textContent = String(node.attrs.raw || "");

        const ta = document.createElement("textarea");
        ta.className = "nv2-md-block-edit";
        ta.setAttribute("aria-label", "Raw Markdown block");
        ta.value = String(node.attrs.raw || "");
        ta.hidden = true;

        dom.append(head, pre, ta);

        const commitEdit = (): void => {
          if (!editing) return;
          editing = false;
          ta.hidden = true;
          pre.hidden = false;
          toggleBtn.textContent = strings.mdBlockEdit;
          const nextRaw = ta.value;
          pre.textContent = nextRaw;
          if (nextRaw !== String(currentNode.attrs.raw || "") && typeof getPos === "function") {
            const pos = getPos();
            if (typeof pos === "number") {
              const tr = editor.state.tr.setNodeMarkup(pos, undefined, {
                ...currentNode.attrs,
                raw: nextRaw,
              });
              editor.view.dispatch(tr);
            }
          }
        };

        toggleBtn.addEventListener("click", (e) => {
          e.preventDefault();
          e.stopPropagation();
          if (editing) {
            commitEdit();
          } else {
            editing = true;
            ta.value = String(currentNode.attrs.raw || "");
            pre.hidden = true;
            ta.hidden = false;
            toggleBtn.textContent = strings.mdBlockDone;
            ta.focus();
          }
        });

        ta.addEventListener("blur", commitEdit);

        return {
          dom,
          update(updatedNode) {
            if (updatedNode.type.name !== "md_block") return false;
            currentNode = updatedNode;
            kindSpan.textContent = `Markdown (${String(updatedNode.attrs.kind || "block")})`;
            if (!editing) {
              pre.textContent = String(updatedNode.attrs.raw || "");
            }
            return true;
          },
          stopEvent(ev) {
            const target = ev.target as globalThis.Node | null;
            return Boolean(target && (target === ta || target === toggleBtn || toggleBtn.contains(target)));
          },
          ignoreMutation: () => true,
        };
      };
    },
  });
}

function makeSafeRemoteImageExtension(strings: EditorUiStrings) {
  return RemoteImageNode.extend({
    addNodeView() {
      return ({ node }): NodeView => {
        let currentNode: PMNode = node;
        let loaded = false;

        const dom = document.createElement("span");
        dom.className = "nv2-remote-img";
        dom.setAttribute("contenteditable", "false");
        dom.setAttribute("data-nv2-remote-img", "1");

        const labelSpan = document.createElement("span");
        labelSpan.className = "nv2-remote-img-host";

        const loadBtn = document.createElement("button");
        loadBtn.type = "button";
        loadBtn.className = "btn btn--ghost btn--s";

        let loadedImg: HTMLImageElement | null = null;

        const renderPlaceholder = (n: PMNode): void => {
          const src = String(n.attrs.src || "");
          const alt = String(n.attrs.alt || "");
          const host = String(n.attrs.host || "");
          const info = inspectRemoteImageUrl(src);
          dom.setAttribute("data-remote-src", src);
          dom.setAttribute("data-remote-host", host);
          labelSpan.textContent = alt ? `${host || "remote"} (${alt})` : host || src;

          if (loadedImg && loadedImg.parentNode) {
            loadedImg.remove();
            loadedImg = null;
          }
          if (info.isRelativeLocal) {
            loadBtn.hidden = true;
          } else if (info.httpsOnly) {
            loadBtn.hidden = false;
            loadBtn.disabled = false;
            loadBtn.textContent = strings.remoteImgLoad;
          } else {
            loadBtn.hidden = false;
            loadBtn.disabled = true;
            loadBtn.textContent = strings.remoteImgBlocked;
          }
        };

        loadBtn.addEventListener("click", (e) => {
          e.preventDefault();
          e.stopPropagation();
          const src = String(currentNode.attrs.src || "");
          const info = inspectRemoteImageUrl(src);
          if (!info.safe || !info.httpsOnly || loaded) return;
          loaded = true;
          loadBtn.hidden = true;
          const img = document.createElement("img");
          img.className = "nv2-remote-img-el";
          img.referrerPolicy = "no-referrer";
          img.alt = String(currentNode.attrs.alt || "");
          img.src = src;
          loadedImg = img;
          dom.appendChild(img);
        });

        dom.append(labelSpan, loadBtn);
        renderPlaceholder(node);

        return {
          dom,
          update(updatedNode) {
            if (updatedNode.type.name !== "remote_image") return false;
            const srcChanged = updatedNode.attrs.src !== currentNode.attrs.src;
            currentNode = updatedNode;
            if (srcChanged) {
              loaded = false;
              renderPlaceholder(updatedNode);
            }
            return true;
          },
          stopEvent(ev) {
            return ev.target === loadBtn;
          },
          ignoreMutation: () => true,
        };
      };
    },
  });
}

function extractClipboardFiles(cb: DataTransfer | null): File[] {
  const out: File[] = [];
  if (!cb) return out;
  if (cb.items && cb.items.length > 0) {
    for (const item of Array.from(cb.items)) {
      if (item.kind === "file") {
        const f = item.getAsFile();
        if (f) out.push(f);
      }
    }
  }
  if (out.length === 0 && cb.files && cb.files.length > 0) {
    out.push(...Array.from(cb.files));
  }
  return out;
}

function docHasMeaningfulContent(doc: PMNode): boolean {
  if (doc.textContent.trim().length > 0) return true;
  let found = false;
  doc.descendants((node) => {
    if (found) return false;
    if (
      node.isAtom ||
      node.type.name === "horizontalRule" ||
      node.type.name === "table" ||
      node.type.name === "codeBlock"
    ) {
      found = true;
      return false;
    }
    return true;
  });
  return found;
}

function dispatchSanitizedDocAtRange(
  view: EditorView,
  cleanDoc: PMNode,
  from: number,
  to: number
): void {
  const singlePara =
    cleanDoc.childCount === 1 && cleanDoc.firstChild?.type.name === "paragraph";
  const openDepth = singlePara ? 1 : 0;
  const slice = new Slice(cleanDoc.content, openDepth, openDepth);
  let insFrom = from;
  let insTo = to;
  if (!singlePara && from === to) {
    const $at = view.state.doc.resolve(from);
    if (
      $at.depth === 1 &&
      $at.parent.type.name === "paragraph" &&
      $at.parent.content.size === 0
    ) {
      insFrom = $at.before(1);
      insTo = $at.after(1);
    }
  }
  const tr = view.state.tr.replaceRange(insFrom, insTo, slice).scrollIntoView();
  view.dispatch(tr);
}

function buildPlainTextDoc(state: EditorState, plain: string): PMNode {
  const normalized = plain.replace(/\r\n/g, "\n");
  const lines = normalized.split("\n");
  const pType = state.schema.nodes.paragraph;
  const blocks = lines.map((line) =>
    line ? pType.create(null, state.schema.text(line)) : pType.create()
  );
  return state.schema.nodes.doc.create(null, blocks.length > 0 ? blocks : [pType.create()]);
}

function buildKnownTargetSet(notes: KnownNoteCandidate[]): Set<string> {
  const out = new Set<string>();
  for (const n of notes) {
    const title = (n.title || "").trim().toLowerCase();
    const slug = (n.slug || "").trim().toLowerCase();
    if (title) out.add(title);
    if (slug) out.add(slug);
  }
  return out;
}

function toggleTaskItemAtSelection(editor: Editor): boolean {
  const { state } = editor;
  const { $from } = state.selection;
  for (let d = $from.depth; d > 0; d--) {
    const node = $from.node(d);
    if (node.type.name === "taskItem") {
      const pos = $from.before(d);
      const nextChecked = !Boolean(node.attrs.checked);
      const tr = state.tr.setNodeMarkup(pos, undefined, {
        ...node.attrs,
        checked: nextChecked,
      });
      editor.view.dispatch(tr);
      return true;
    }
  }
  return false;
}

function makeSafeWikiLinkExtension(
  isKnownTarget: (target: string) => boolean,
  registerRefresher: (fn: () => void) => () => void,
  callbacksRef: { current: UiHostCallbacks | null },
  getUi: () => NotesEditorUiController | null
) {
  return WikiLinkNode.extend({
    addNodeView() {
      return ({ node }): NodeView => {
        let currentNode: PMNode = node;
        const dom = document.createElement("span");
        dom.className = "nv2-chip-wikilink";
        dom.setAttribute("role", "link");
        dom.setAttribute("tabindex", "0");

        const renderChip = (n: PMNode): void => {
          const target = String(n.attrs.target || "");
          const alias =
            n.attrs.alias !== null && n.attrs.alias !== undefined
              ? String(n.attrs.alias)
              : null;
          dom.setAttribute("data-nv2-wikilink", target);
          if (alias !== null) dom.setAttribute("data-nv2-wikilink-alias", alias);
          else dom.removeAttribute("data-nv2-wikilink-alias");
          dom.textContent = `[[${alias ?? target}]]`;
          dom.classList.toggle("is-unknown", !isKnownTarget(target));
        };

        renderChip(node);
        const unregister = registerRefresher(() => renderChip(currentNode));

        const activate = (ev: Event): void => {
          ev.preventDefault();
          ev.stopPropagation();
          const target = String(currentNode.attrs.target || "").trim();
          if (!target) return;
          if (isKnownTarget(target)) {
            callbacksRef.current?.onJumpToNote(target);
          } else {
            getUi()?.showUnknownWikiLinkOffer(target, dom);
          }
        };

        dom.addEventListener("click", activate);
        dom.addEventListener("keydown", (ev) => {
          if (ev.key === "Enter" || ev.key === " ") activate(ev);
        });

        return {
          dom,
          update(updatedNode) {
            if (updatedNode.type.name !== "wikilink") return false;
            currentNode = updatedNode;
            renderChip(updatedNode);
            return true;
          },
          stopEvent(ev) {
            return ev.type === "click" || ev.type === "mousedown";
          },
          ignoreMutation: () => true,
          destroy: unregister,
        };
      };
    },

    addInputRules() {
      return [
        new InputRule({
          find: /\[\[([^\[\]\n|]+)(?:\|([^\[\]\n]+))?\]\]$/,
          handler: ({ state, range, match }) => {
            const $pos = state.doc.resolve(range.from);
            if ($pos.parent.type.name === "codeBlock") return null;
            if (state.schema.marks.code?.isInSet($pos.marks())) return null;
            if (
              $pos.parentOffset > 0 &&
              $pos.parent.textBetween($pos.parentOffset - 1, $pos.parentOffset) === "\\"
            ) {
              return null;
            }
            const target = (match[1] || "").trim().slice(0, 160);
            if (!target) return null;
            const alias = match[2] !== undefined ? match[2].trim().slice(0, 160) : null;
            const node = state.schema.nodes.wikilink.create({ target, alias });
            state.tr.replaceWith(range.from, range.to, node);
            getUi()?.closePicker();
          },
        }),
      ];
    },
  });
}

function makeSafeTagExtension(
  callbacksRef: { current: UiHostCallbacks | null },
  getUi: () => NotesEditorUiController | null
) {
  return TagNode.extend({
    addNodeView() {
      return ({ node }): NodeView => {
        let currentNode: PMNode = node;
        const dom = document.createElement("span");
        dom.className = "nv2-chip-tag";
        dom.setAttribute("role", "button");
        dom.setAttribute("tabindex", "0");

        const renderChip = (n: PMNode): void => {
          const raw = String(n.attrs.label || "");
          dom.setAttribute("data-nv2-tag", raw.toLowerCase());
          dom.textContent = `#${raw}`;
        };

        renderChip(node);

        const activate = (ev: Event): void => {
          ev.preventDefault();
          ev.stopPropagation();
          const tag = String(currentNode.attrs.label || "").trim().toLowerCase();
          if (tag) callbacksRef.current?.onFilterByTag(tag);
        };

        dom.addEventListener("click", activate);
        dom.addEventListener("keydown", (ev) => {
          if (ev.key === "Enter" || ev.key === " ") activate(ev);
        });

        return {
          dom,
          update(updatedNode) {
            if (updatedNode.type.name !== "tag") return false;
            currentNode = updatedNode;
            renderChip(updatedNode);
            return true;
          },
          stopEvent(ev) {
            return ev.type === "click" || ev.type === "mousedown";
          },
          ignoreMutation: () => true,
        };
      };
    },

    addInputRules() {
      return [
        new InputRule({
          find: /(?:^|([^\w/&\\]))#([A-Za-z][A-Za-z0-9_-]{0,47}) $/,
          handler: ({ state, range, match }) => {
            const $pos = state.doc.resolve(range.from);
            if ($pos.parent.type.name === "codeBlock" || $pos.parent.type.name === "heading") {
              return null;
            }
            if (state.schema.marks.code?.isInSet($pos.marks())) return null;
            const prefixLen = match[1] ? match[1].length : 0;
            const replaceFrom = range.from + prefixLen;
            const label = (match[2] || "").trim().slice(0, 48);
            if (!label) return null;
            const node = state.schema.nodes.tag.create({ label });
            state.tr.replaceWith(replaceFrom, range.to, [node, state.schema.text(" ")]);
            getUi()?.closePicker();
          },
        }),
      ];
    },
  });
}

class NotesBodyEditorSingleton {
  noteId = "";
  rootEl: HTMLElement | null = null;
  editorEl: HTMLElement | null = null;
  editor: Editor | null = null;
  ui: NotesEditorUiController | null = null;
  sourceMeta: DocSourceMeta | null = null;
  suppressUpdate = false;
  wasFocusedBeforeDetach = false;
  savedSelectionBeforeDetach: { anchor: number; head: number } | null = null;
  strings: EditorUiStrings | null = null;
  uiCallbacksRef: { current: UiHostCallbacks | null } = { current: null };
  knownTargets = new Set<string>();
  wikiRefreshers = new Set<() => void>();
  lastSyncedTr: unknown = null;
  pendingSerializeTimer: number | null = null;
  hasPendingSerialize = false;
  onDocChanged: ((nextMarkdown: string, hasMd: boolean) => void) | null = null;
  onHasMdBlocksChanged: ((hasMd: boolean) => void) | null = null;

  mount(opts: NotesBodyMountOptions): MountedNotesEditorHandle {
    this.onDocChanged = opts.onDocChanged;
    this.onHasMdBlocksChanged = opts.onHasMdBlocksChanged ?? null;
    this.strings = opts.strings;
    this.uiCallbacksRef.current = opts.uiCallbacks;
    this.knownTargets = buildKnownTargetSet(opts.uiCallbacks.getKnownNotes());

    if (this.noteId === opts.noteId && this.editor && this.rootEl) {
      if (this.rootEl.parentElement !== opts.slot) {
        opts.slot.replaceChildren(this.rootEl);
      }
      if (opts.forceReload) {
        this.replaceAll(opts.markdown, { emitSave: false, resetHistory: true });
      }
      this.refreshKnownNotes();
      if (this.wasFocusedBeforeDetach) {
        this.wasFocusedBeforeDetach = false;
        const savedSel = this.savedSelectionBeforeDetach;
        this.savedSelectionBeforeDetach = null;
        const pm = this.editorEl?.querySelector<HTMLElement>(".ProseMirror");
        pm?.focus({ preventScroll: true });
        if (savedSel) {
          try {
            const maxPos = this.editor.state.doc.content.size;
            const a = Math.max(0, Math.min(savedSel.anchor, maxPos));
            const h = Math.max(0, Math.min(savedSel.head, maxPos));
            const tr = this.editor.state.tr.setSelection(TextSelection.create(this.editor.state.doc, a, h));
            this.editor.view.dispatch(tr);
          } catch {
            // fallback if selection cannot map cleanly
          }
        }
      }
      this.ui?.syncActiveStates();
      this.onHasMdBlocksChanged?.(hasMdBlocks(this.editor.state.doc));
      return this.makeHandle();
    }

    this.destroy();

    this.noteId = opts.noteId;
    this.uiCallbacksRef.current = opts.uiCallbacks;
    this.knownTargets = buildKnownTargetSet(opts.uiCallbacks.getKnownNotes());

    const rootEl = document.createElement("div");
    rootEl.className = "nv2-editor-host";
    const editorEl = document.createElement("div");
    editorEl.className = "nv2-editor";
    rootEl.appendChild(editorEl);
    this.rootEl = rootEl;
    this.editorEl = editorEl;

    opts.slot.replaceChildren(rootEl);

    const baseExts = getNoteEditorCoreExtensions().filter(
      (ext) =>
        ext.name !== "md_block" &&
        ext.name !== "remote_image" &&
        ext.name !== "wikilink" &&
        ext.name !== "tag"
    );
    const mdBlockExt = makeSafeMdBlockExtension(opts.strings);
    const remoteImgExt = makeSafeRemoteImageExtension(opts.strings);
    const wikilinkExt = makeSafeWikiLinkExtension(
      (target) => this.knownTargets.has(target.trim().toLowerCase()),
      (fn) => {
        this.wikiRefreshers.add(fn);
        return () => this.wikiRefreshers.delete(fn);
      },
      this.uiCallbacksRef,
      () => this.ui
    );
    const tagExt = makeSafeTagExtension(this.uiCallbacksRef, () => this.ui);

    const a11yKey = new PluginKey("satzNotesA11y");
    const getEditor = () => this.editor;
    const getUi = () => this.ui;
    const callbacksRef = this.uiCallbacksRef;

    const a11yExt = Extension.create({
      name: "satzNotesA11y",
      addInputRules() {
        return [
          new InputRule({
            find: /^\s*\[([ x])?\]\s$/i,
            handler: ({ state, range, match, chain }) => {
              const $from = state.doc.resolve(range.from);
              if ($from.depth < 2 || $from.node($from.depth - 1).type.name !== "listItem") {
                return null;
              }
              const checked = (match[1] || "").toLowerCase() === "x";
              const ok = chain()
                .deleteRange({ from: range.from, to: range.to })
                .toggleTaskList()
                .updateAttributes("taskItem", { checked })
                .run();
              if (!ok) return null;
            },
          }),
        ];
      },
      addProseMirrorPlugins() {
        return [
          new Plugin({
            key: a11yKey,
            props: {
              attributes: {
                role: "textbox",
                "aria-multiline": "true",
                "aria-label": opts.strings.bodyAria,
              },
              handleKeyDown: (_view, ev) => {
                const ui = getUi();
                const ed = getEditor();
                if (ui?.handlePopupKeyDown(ev)) {
                  ev.stopPropagation();
                  return true;
                }
                if (!ed) return false;

                const hasMod = ev.metaKey || ev.ctrlKey;
                if (hasMod && ev.altKey && !ev.shiftKey) {
                  let level: 0 | 1 | 2 | 3 | null = null;
                  if (ev.code === "Digit0" || ev.key === "0") level = 0;
                  else if (ev.code === "Digit1" || ev.key === "1") level = 1;
                  else if (ev.code === "Digit2" || ev.key === "2") level = 2;
                  else if (ev.code === "Digit3" || ev.key === "3") level = 3;
                  if (level !== null) {
                    ev.preventDefault();
                    ev.stopPropagation();
                    if (level === 0) ed.chain().focus().setParagraph().run();
                    else ed.chain().focus().toggleHeading({ level }).run();
                    ui?.syncActiveStates();
                    return true;
                  }
                }

                if (hasMod && ev.shiftKey && !ev.altKey) {
                  const keyLo = ev.key.toLowerCase();
                  if (ev.code === "KeyX" || keyLo === "x") {
                    ev.preventDefault();
                    ev.stopPropagation();
                    ed.chain().focus().toggleStrike().run();
                    ui?.syncActiveStates();
                    return true;
                  }
                  if (ev.code === "Digit7" || ev.key === "7" || ev.key === "&") {
                    ev.preventDefault();
                    ev.stopPropagation();
                    ed.chain().focus().toggleOrderedList().run();
                    ui?.syncActiveStates();
                    return true;
                  }
                  if (ev.code === "Digit8" || ev.key === "8" || ev.key === "*") {
                    ev.preventDefault();
                    ev.stopPropagation();
                    ed.chain().focus().toggleBulletList().run();
                    ui?.syncActiveStates();
                    return true;
                  }
                  if (ev.code === "Digit9" || ev.key === "9" || ev.key === "(") {
                    ev.preventDefault();
                    ev.stopPropagation();
                    ed.chain().focus().toggleBlockquote().run();
                    ui?.syncActiveStates();
                    return true;
                  }
                }

                if (hasMod && !ev.shiftKey && !ev.altKey) {
                  const keyLo = ev.key.toLowerCase();
                  if (ev.code === "KeyK" || keyLo === "k") {
                    ev.preventDefault();
                    ev.stopPropagation();
                    ui?.openLinkPopover();
                    return true;
                  }
                  if (ev.code === "KeyB" || keyLo === "b") {
                    ev.preventDefault();
                    ev.stopPropagation();
                    ed.chain().focus().toggleBold().run();
                    ui?.syncActiveStates();
                    return true;
                  }
                  if (ev.code === "KeyI" || keyLo === "i") {
                    ev.preventDefault();
                    ev.stopPropagation();
                    ed.chain().focus().toggleItalic().run();
                    ui?.syncActiveStates();
                    return true;
                  }
                  if (ev.code === "KeyE" || keyLo === "e") {
                    ev.preventDefault();
                    ev.stopPropagation();
                    ed.chain().focus().toggleCode().run();
                    ui?.syncActiveStates();
                    return true;
                  }
                  if ((ev.code === "Enter" || ev.key === "Enter") && ed.isActive("taskItem")) {
                    ev.preventDefault();
                    ev.stopPropagation();
                    toggleTaskItemAtSelection(ed);
                    ui?.syncActiveStates();
                    return true;
                  }
                }

                return false;
              },
              handleClick: (_view, _pos, ev) => {
                const targetEl = (ev.target as HTMLElement | null)?.closest("a.nv2-editor-link") as HTMLAnchorElement | null;
                if (!targetEl) return false;
                ev.preventDefault();
                ev.stopPropagation();
                const href = targetEl.getAttribute("href") || "";
                if (!isAllowedLinkHref(href)) return true;
                const label = (targetEl.textContent || "").trim() || href;
                const activate = !(ev.metaKey || ev.ctrlKey) || ev.shiftKey;
                callbacksRef.current?.onOpenLinkUrl(href, label, activate);
                return true;
              },
              clipboardTextSerializer: (slice, view) => {
                try {
                  return serializeSliceToMarkdown(slice, view.state.schema);
                } catch {
                  return slice.content.textBetween(0, slice.content.size, "\n\n");
                }
              },
              handlePaste: (view, ev) => {
                const cb = ev.clipboardData;
                if (!cb) return false;
                const files = extractClipboardFiles(cb);
                if (files.length > 0) {
                  ev.preventDefault();
                  ev.stopPropagation();
                  callbacksRef.current?.onFilesAttached(files, true);
                  return true;
                }

                const plain = cb.getData("text/plain") || "";
                const html = cb.getData("text/html") || "";
                const trimmed = plain.trim();
                const { state } = view;
                const { selection } = state;
                const inCodeBlock = selection.$from.parent.type.name === "codeBlock";

                if (inCodeBlock) {
                  if (!plain) return false;
                  ev.preventDefault();
                  view.dispatch(state.tr.insertText(plain, selection.from, selection.to).scrollIntoView());
                  return true;
                }

                if (/^https?:\/\/\S+$/i.test(trimmed) && isAllowedLinkHref(trimmed)) {
                  if (!selection.empty) {
                    ev.preventDefault();
                    const linkMark = state.schema.marks.link.create({
                      href: trimmed,
                      title: null,
                      linkStyle: "inline",
                    });
                    view.dispatch(
                      state.tr.addMark(selection.from, selection.to, linkMark).scrollIntoView()
                    );
                    return true;
                  }
                  const isEmptyBlock =
                    selection.$from.parent.isTextblock &&
                    selection.$from.parent.textContent.trim() === "";
                  if (isEmptyBlock) {
                    ev.preventDefault();
                    callbacksRef.current?.onBareUrlPasted(trimmed);
                    return true;
                  }
                }

                if (plain && looksLikeMarkdown(plain)) {
                  ev.preventDefault();
                  const tr = insertMarkdownSnippet(state, plain).scrollIntoView();
                  view.dispatch(tr);
                  return true;
                }

                if (html.trim()) {
                  ev.preventDefault();
                  const cleanDoc = sanitizePastedHtmlToDoc(html, state.schema);
                  if (docHasMeaningfulContent(cleanDoc)) {
                    dispatchSanitizedDocAtRange(view, cleanDoc, selection.from, selection.to);
                    return true;
                  }
                  if (plain) {
                    const plainDoc = buildPlainTextDoc(state, plain);
                    dispatchSanitizedDocAtRange(view, plainDoc, selection.from, selection.to);
                  }
                  return true;
                }

                if (plain) {
                  ev.preventDefault();
                  const plainDoc = buildPlainTextDoc(state, plain);
                  dispatchSanitizedDocAtRange(view, plainDoc, selection.from, selection.to);
                  return true;
                }
                return false;
              },
              handleDrop: (view, ev, _slice, moved) => {
                if (moved) return false;
                const dt = ev.dataTransfer;
                if (!dt) return false;
                const files = extractClipboardFiles(dt);
                if (files.length > 0) {
                  ev.preventDefault();
                  ev.stopPropagation();
                  callbacksRef.current?.onFilesAttached(files, false);
                  return true;
                }
                const plain = dt.getData("text/plain") || "";
                const html = dt.getData("text/html") || "";
                if (!plain && !html.trim()) return false;
                const coords = view.posAtCoords({ left: ev.clientX, top: ev.clientY });
                const dropPos = coords ? coords.pos : view.state.selection.to;
                if (plain && looksLikeMarkdown(plain)) {
                  ev.preventDefault();
                  ev.stopPropagation();
                  const parsed = parseNoteMarkdown(plain, view.state.schema);
                  dispatchSanitizedDocAtRange(view, parsed.doc, dropPos, dropPos);
                  return true;
                }
                if (html.trim()) {
                  ev.preventDefault();
                  ev.stopPropagation();
                  const cleanDoc = sanitizePastedHtmlToDoc(html, view.state.schema);
                  if (docHasMeaningfulContent(cleanDoc)) {
                    dispatchSanitizedDocAtRange(view, cleanDoc, dropPos, dropPos);
                  } else if (plain) {
                    const plainDoc = buildPlainTextDoc(view.state, plain);
                    dispatchSanitizedDocAtRange(view, plainDoc, dropPos, dropPos);
                  }
                  return true;
                }
                return false;
              },
            },
          }),
        ];
      },
    });

    const syncUiOnce = (tr: unknown): void => {
      if (this.suppressUpdate || this.lastSyncedTr === tr) return;
      this.lastSyncedTr = tr;
      this.ui?.syncSelectionUi();
    };

    const editor = new Editor({
      element: editorEl,
      extensions: [
        ...baseExts,
        wikilinkExt,
        tagExt,
        mdBlockExt,
        remoteImgExt,
        History,
        Placeholder.configure({ placeholder: opts.placeholder }),
        a11yExt,
      ],
      onUpdate: ({ editor: ed, transaction }) => {
        if (this.suppressUpdate) return;
        syncUiOnce(transaction);
        if (!transaction.docChanged) return;
        this.hasPendingSerialize = true;
        this.clearPendingSerializeTimer();
        this.pendingSerializeTimer = window.setTimeout(() => {
          if (this.editor === ed) this.flushPendingSerialize();
        }, 80);
      },
      onSelectionUpdate: ({ transaction }) => {
        syncUiOnce(transaction);
      },
    });

    // Parse Markdown strictly with the Editor's own Schema instance so every node & mark matches `this.type`
    const parsed = parseNoteMarkdown(opts.markdown, editor.state.schema);
    this.sourceMeta = parsed.meta;

    const callbacksProxy: UiHostCallbacks = {
      getKnownNotes: () => this.uiCallbacksRef.current?.getKnownNotes() ?? [],
      getAvailableTags: () => this.uiCallbacksRef.current?.getAvailableTags() ?? [],
      onInsertAction: (kind) => this.uiCallbacksRef.current?.onInsertAction(kind),
      onJumpToNote: (noteIdOrTitle) => this.uiCallbacksRef.current?.onJumpToNote(noteIdOrTitle),
      onCreateNoteFromWikiLink: (title) =>
        this.uiCallbacksRef.current?.onCreateNoteFromWikiLink(title),
      onFilterByTag: (tag) => this.uiCallbacksRef.current?.onFilterByTag(tag),
      onOpenLinkUrl: (url, title, activate) =>
        this.uiCallbacksRef.current?.onOpenLinkUrl(url, title, activate),
      onBareUrlPasted: (url) => this.uiCallbacksRef.current?.onBareUrlPasted(url),
      onFilesAttached: (files, isPaste) =>
        this.uiCallbacksRef.current?.onFilesAttached(files, isPaste),
    };

    const ui = new NotesEditorUiController(rootEl, editor, opts.uiStrings, callbacksProxy);
    rootEl.insertBefore(ui.formatWrap, editorEl);
    this.ui = ui;

    // Replace initial empty doc synchronously with source-mapped doc without triggering save or polluting Undo history
    this.suppressUpdate = true;
    try {
      const nextState = EditorState.create({
        schema: editor.state.schema,
        doc: parsed.doc,
        plugins: editor.state.plugins,
      });
      editor.view.updateState(nextState);
    } finally {
      this.suppressUpdate = false;
    }

    this.editor = editor;
    this.ui.syncActiveStates();
    this.onHasMdBlocksChanged?.(parsed.hasMdBlocks);
    return this.makeHandle();
  }

  private clearPendingSerializeTimer(): void {
    if (this.pendingSerializeTimer !== null) {
      window.clearTimeout(this.pendingSerializeTimer);
      this.pendingSerializeTimer = null;
    }
  }

  private flushPendingSerialize(): string {
    this.clearPendingSerializeTimer();
    if (!this.editor) return this.sourceMeta?.originalSource ?? "";
    const nextMd = serializeNoteDoc(this.editor.state.doc, this.sourceMeta);
    if (this.hasPendingSerialize) {
      this.hasPendingSerialize = false;
      const mdFlag = hasMdBlocks(this.editor.state.doc);
      this.onHasMdBlocksChanged?.(mdFlag);
      this.onDocChanged?.(nextMd, mdFlag);
    }
    return nextMd;
  }

  private getMarkdown(): string {
    return this.flushPendingSerialize();
  }

  private replaceAll(md: string, opts?: { emitSave?: boolean; resetHistory?: boolean }): void {
    if (!this.editor) return;
    this.clearPendingSerializeTimer();
    this.hasPendingSerialize = false;
    const parsed = parseNoteMarkdown(md, this.editor.state.schema);
    this.sourceMeta = parsed.meta;
    const emitSave = Boolean(opts?.emitSave);
    const resetHistory = opts?.resetHistory !== false;

    this.suppressUpdate = !emitSave;
    try {
      if (resetHistory) {
        const nextState = EditorState.create({
          schema: this.editor.state.schema,
          doc: parsed.doc,
          plugins: this.editor.state.plugins,
        });
        this.editor.view.updateState(nextState);
      } else {
        const tr = this.editor.state.tr
          .replaceWith(0, this.editor.state.doc.content.size, parsed.doc.content)
          .setMeta("addToHistory", true);
        this.editor.view.dispatch(tr);
      }
    } finally {
      this.suppressUpdate = false;
    }
    this.ui?.syncActiveStates();
    this.onHasMdBlocksChanged?.(parsed.hasMdBlocks);
    if (emitSave) {
      this.onDocChanged?.(serializeNoteDoc(this.editor.state.doc, this.sourceMeta), parsed.hasMdBlocks);
    }
  }

  private insertMarkdownAtCursor(md: string): void {
    if (!this.editor) return;
    const tr = insertMarkdownSnippet(this.editor.state, md);
    this.editor.view.dispatch(tr);
    this.editor.view.focus();
  }

  private appendMarkdown(md: string): void {
    if (!this.editor) return;
    const parsed = parseNoteMarkdown(md, this.editor.state.schema);
    const endPos = this.editor.state.doc.content.size;
    const tr = this.editor.state.tr;
    if (this.editor.state.doc.childCount === 1 && !this.editor.state.doc.textContent.trim()) {
      tr.replaceWith(0, endPos, parsed.doc.content);
    } else {
      tr.insert(endPos, parsed.doc.content);
    }
    this.editor.view.dispatch(tr);
  }

  private focusEnd(): void {
    if (!this.editor) return;
    const endSel = Selection.atEnd(this.editor.state.doc);
    const tr = this.editor.state.tr.setSelection(endSel);
    this.editor.view.dispatch(tr);
    this.editor.view.focus();
  }

  private setEditable(editable: boolean): void {
    if (this.editor) {
      this.editor.setEditable(editable);
    }
  }

  private openInsertMenu(anchorEl: HTMLElement): void {
    this.ui?.openInsertMenuFromButton(anchorEl);
  }

  private refreshKnownNotes(): void {
    const notes = this.uiCallbacksRef.current?.getKnownNotes() ?? [];
    this.knownTargets = buildKnownTargetSet(notes);
    for (const fn of this.wikiRefreshers) fn();
  }

  detach(): void {
    if (this.hasPendingSerialize) {
      this.flushPendingSerialize();
    } else {
      this.clearPendingSerializeTimer();
    }
    if (this.rootEl && this.rootEl.parentElement) {
      const active = document.activeElement;
      if (active && this.rootEl.contains(active)) {
        this.wasFocusedBeforeDetach = true;
        if (this.editor) {
          this.savedSelectionBeforeDetach = {
            anchor: this.editor.state.selection.anchor,
            head: this.editor.state.selection.head,
          };
        }
      }
      this.rootEl.parentElement.removeChild(this.rootEl);
    }
  }

  destroy(): void {
    this.detach();
    this.clearPendingSerializeTimer();
    this.hasPendingSerialize = false;
    if (this.ui) {
      try {
        this.ui.destroy();
      } catch {
        // ignore UI cleanup error
      }
      this.ui = null;
    }
    this.wikiRefreshers.clear();
    if (this.editor) {
      try {
        this.editor.destroy();
      } catch {
        // ignore cleanup error
      }
      this.editor = null;
    }
    this.rootEl = null;
    this.editorEl = null;
    this.sourceMeta = null;
    this.noteId = "";
    this.lastSyncedTr = null;
    this.onDocChanged = null;
    this.onHasMdBlocksChanged = null;
  }

  private makeHandle(): MountedNotesEditorHandle {
    return {
      noteId: this.noteId,
      getMarkdown: () => this.getMarkdown(),
      hasMdBlocks: () => (this.editor ? hasMdBlocks(this.editor.state.doc) : false),
      insertMarkdownAtCursor: (md: string) => this.insertMarkdownAtCursor(md),
      appendMarkdown: (md: string) => this.appendMarkdown(md),
      replaceAll: (md: string, opts?: { emitSave?: boolean; resetHistory?: boolean }) =>
        this.replaceAll(md, opts),
      focusEnd: () => this.focusEnd(),
      setEditable: (editable: boolean) => this.setEditable(editable),
      openInsertMenu: (anchorEl: HTMLElement) => this.openInsertMenu(anchorEl),
      refreshKnownNotes: () => this.refreshKnownNotes(),
      detach: () => this.detach(),
      destroy: () => this.destroy(),
    };
  }
}

const singleton = new NotesBodyEditorSingleton();

export function mountNotesBodyEditor(opts: NotesBodyMountOptions): MountedNotesEditorHandle {
  return singleton.mount(opts);
}

export function detachNotesBodyEditor(): void {
  singleton.detach();
}

export function destroyNotesBodyEditor(): void {
  singleton.destroy();
}

export function getActiveNotesEditorView(): EditorView | null {
  return singleton.editor?.view ?? null;
}
