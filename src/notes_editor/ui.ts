/**
 * UI overlays and toolbars for the Notes v2 WYSIWYG body editor:
 * - Fixed Format Bar (collapses to "Aa" bottom/inline sheet <= 760px)
 * - Floating Selection Bubble Toolbar
 * - Unified Slash / +Insert Menu (`/` trigger + Insert button)
 * - Wikilink (`[[`) and Tag (`#`) Pickers + Unknown Wikilink Create Offer
 * - Inline Link Popover with strict scheme validation
 * - Inline GFM Table Hover/Focus Controls (row/col/alignment)
 *
 * ZERO `innerHTML` or `insertAdjacentHTML`; strictly DOM APIs + `textContent`.
 */
import type { Editor } from "@tiptap/core";
import { TextSelection } from "@tiptap/pm/state";
import { isAllowedLinkHref } from "./schema";

export interface UiAllStrings {
  toolbarAria: string;
  bubbleAria: string;
  slashAria: string;
  slashFilterPh: string;
  slashGroupBody: string;
  slashGroupInserts: string;
  aaBtn: string;
  fmtP: string;
  fmtH1: string;
  fmtH2: string;
  fmtH3: string;
  fmtBold: string;
  fmtItalic: string;
  fmtStrike: string;
  fmtCode: string;
  fmtLink: string;
  fmtBullet: string;
  fmtOrdered: string;
  fmtTask: string;
  fmtQuote: string;
  fmtCodeblock: string;
  fmtTable: string;
  fmtDivider: string;
  fmtClear: string;
  tblAria: string;
  tblAddRow: string;
  tblDelRow: string;
  tblAddCol: string;
  tblDelCol: string;
  tblAlignLeft: string;
  tblAlignCenter: string;
  tblAlignRight: string;
  linkTextPh: string;
  linkUrlPh: string;
  linkApply: string;
  linkRemove: string;
  linkOpen: string;
  linkInvalidScheme: string;
  wikilinkCreateOffer: (title: string) => string;
  wikilinkCreateBtn: string;
  pickerCreateTag: (tag: string) => string;
  pickerCreateNote: (title: string) => string;
  pickerEmpty: string;
  insertLink: string;
  insertMedia: string;
  insertCaptureTab: string;
  insertAssist: string;
  insertAction: string;
  insertTranscript: string;
  cancel: string;
}

export interface KnownNoteCandidate {
  note_id: string;
  title: string;
  slug: string;
}

export interface KnownTagCandidate {
  tag: string;
  count: number;
}

export interface UiHostCallbacks {
  getKnownNotes: () => KnownNoteCandidate[];
  getAvailableTags: () => KnownTagCandidate[];
  onInsertAction: (kind: "link" | "media" | "capture_tab" | "assist" | "action" | "transcript") => void;
  onJumpToNote: (noteIdOrTitle: string) => void;
  onCreateNoteFromWikiLink: (title: string) => Promise<void> | void;
  onFilterByTag: (tag: string) => void;
  onOpenLinkUrl: (url: string, title: string, activate: boolean) => void;
  onBareUrlPasted: (url: string) => void;
  onFilesAttached: (files: File[], isPaste?: boolean) => void;
}

interface SlashAction {
  id: string;
  group: "body" | "insert";
  label: string;
  hint: string;
  run: (editor: Editor) => void;
}

function makeEl<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className?: string,
  text?: string
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function installRovingTabindex(toolbar: HTMLElement): void {
  const getButtons = (): HTMLButtonElement[] =>
    Array.from(toolbar.querySelectorAll<HTMLButtonElement>("button:not([hidden]):not(:disabled)"));

  const sync = (activeIdx = 0): void => {
    const btns = getButtons();
    btns.forEach((b, i) => {
      b.tabIndex = i === activeIdx ? 0 : -1;
    });
  };
  sync(0);

  toolbar.addEventListener("focusin", (e) => {
    const btns = getButtons();
    const target = e.target as HTMLButtonElement | null;
    const idx = target ? btns.indexOf(target) : -1;
    if (idx >= 0) sync(idx);
  });

  toolbar.addEventListener("keydown", (e) => {
    const btns = getButtons();
    if (btns.length === 0) return;
    const cur = btns.indexOf(document.activeElement as HTMLButtonElement);
    if (cur < 0) return;
    const isRtl = document.documentElement.getAttribute("dir") === "rtl";
    let next = -1;
    if (e.key === "ArrowRight") next = isRtl ? cur - 1 : cur + 1;
    else if (e.key === "ArrowLeft") next = isRtl ? cur + 1 : cur - 1;
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = btns.length - 1;
    if (next !== -1) {
      e.preventDefault();
      const wrapped = ((next % btns.length) + btns.length) % btns.length;
      sync(wrapped);
      btns[wrapped].focus();
    }
  });
}

function positionBoxInHost(
  box: HTMLElement,
  host: HTMLElement,
  anchorRect: { left: number; top: number; bottom: number; right: number },
  preferAbove: boolean
): void {
  const hostRect = host.getBoundingClientRect();
  const boxW = box.offsetWidth || 260;
  const boxH = box.offsetHeight || 40;
  const isRtl = document.documentElement.getAttribute("dir") === "rtl";
  let relLeft = (isRtl ? anchorRect.right - boxW : anchorRect.left) - hostRect.left;
  relLeft = Math.max(0, Math.min(relLeft, Math.max(0, hostRect.width - boxW)));

  const spaceAbove = anchorRect.top - hostRect.top;
  let relTop: number;
  if (preferAbove && spaceAbove >= boxH + 8) {
    relTop = spaceAbove - boxH - 6;
  } else {
    relTop = anchorRect.bottom - hostRect.top + 6;
  }
  box.style.left = `${Math.round(relLeft)}px`;
  box.style.top = `${Math.max(0, Math.round(relTop))}px`;
}

export class NotesEditorUiController {
  private hostEl: HTMLElement;
  private editor: Editor;
  private strings: UiAllStrings;
  private callbacks: UiHostCallbacks;

  readonly formatWrap: HTMLElement;
  private formatBar: HTMLElement;
  private aaBtn: HTMLButtonElement;
  private formatSheet: HTMLElement;
  private bubbleEl: HTMLElement;
  private slashMenuEl: HTMLElement;
  private slashFilterEl: HTMLInputElement;
  private slashListEl: HTMLElement;
  private pickerEl: HTMLElement;
  private linkPopEl: HTMLElement;
  private linkLabelInput: HTMLInputElement;
  private linkUrlInput: HTMLInputElement;
  private linkErrEl: HTMLElement;
  private linkOpenBtn: HTMLButtonElement;
  private linkRemoveBtn: HTMLButtonElement;
  private tableCtrlsEl: HTMLElement;
  private wikiOfferEl: HTMLElement;

  private fmtButtons = new Map<string, HTMLButtonElement[]>();
  private hoveredTableEl: HTMLElement | null = null;
  private activeTrigger: { kind: "slash" | "wikilink" | "tag"; from: number; to: number; query: string } | null = null;
  private slashSelectedIdx = 0;
  private slashViaButton = false;
  private visibleSlashActions: SlashAction[] = [];
  private pickerItems: Array<{ label: string; run: () => void }> = [];
  private pickerSelectedIdx = 0;
  private linkRange: { from: number; to: number } | null = null;
  private docMouseDownHandler: (ev: MouseEvent) => void;

  constructor(
    hostEl: HTMLElement,
    editor: Editor,
    strings: UiAllStrings,
    callbacks: UiHostCallbacks
  ) {
    this.hostEl = hostEl;
    this.editor = editor;
    this.strings = strings;
    this.callbacks = callbacks;

    this.formatWrap = makeEl("div", "nv2-format-wrap");
    this.formatBar = makeEl("div", "nv2-editor-format-bar");
    this.formatBar.setAttribute("role", "toolbar");
    this.formatBar.setAttribute("aria-label", strings.toolbarAria);

    this.aaBtn = makeEl("button", "btn btn--s nv2-format-aa-btn", strings.aaBtn);
    this.aaBtn.type = "button";
    this.aaBtn.setAttribute("aria-expanded", "false");

    this.formatSheet = makeEl("div", "nv2-format-sheet");
    this.formatSheet.setAttribute("role", "toolbar");
    this.formatSheet.setAttribute("aria-label", strings.toolbarAria);

    this.aaBtn.addEventListener("click", (e) => {
      e.preventDefault();
      const open = this.formatSheet.classList.toggle("is-open");
      this.aaBtn.setAttribute("aria-expanded", open ? "true" : "false");
    });
    this.formatSheet.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        this.formatSheet.classList.remove("is-open");
        this.aaBtn.setAttribute("aria-expanded", "false");
        this.aaBtn.focus();
      }
    });

    this.populateFormatToolbar(this.formatBar, false);
    this.populateFormatToolbar(this.formatSheet, true);
    installRovingTabindex(this.formatBar);
    installRovingTabindex(this.formatSheet);
    this.formatWrap.append(this.formatBar, this.aaBtn, this.formatSheet);

    // Floating Selection Bubble Toolbar
    this.bubbleEl = makeEl("div", "nv2-editor-bubble");
    this.bubbleEl.setAttribute("role", "toolbar");
    this.bubbleEl.setAttribute("aria-label", strings.bubbleAria);
    this.bubbleEl.hidden = true;
    this.populateBubbleToolbar();
    installRovingTabindex(this.bubbleEl);

    // Unified Slash / Insert Menu
    this.slashMenuEl = makeEl("div", "nv2-slash-menu");
    this.slashMenuEl.setAttribute("role", "listbox");
    this.slashMenuEl.setAttribute("aria-label", strings.slashAria);
    this.slashMenuEl.hidden = true;
    this.slashFilterEl = makeEl("input", "nv2-slash-filter");
    this.slashFilterEl.type = "text";
    this.slashFilterEl.placeholder = strings.slashFilterPh;
    this.slashFilterEl.setAttribute("aria-label", strings.slashFilterPh);
    this.slashFilterEl.hidden = true;
    this.slashListEl = makeEl("div");
    this.slashMenuEl.append(this.slashFilterEl, this.slashListEl);
    this.slashFilterEl.addEventListener("input", () => {
      this.slashSelectedIdx = 0;
      this.renderSlashItems(this.slashFilterEl.value);
    });
    this.slashFilterEl.addEventListener("keydown", (e) => {
      if (this.handlePopupKeyDown(e)) e.stopPropagation();
    });

    // Wikilink / Tag Picker Popover
    this.pickerEl = makeEl("div", "nv2-editor-picker");
    this.pickerEl.setAttribute("role", "listbox");
    this.pickerEl.hidden = true;

    // Link Popover
    this.linkPopEl = makeEl("div", "nv2-link-pop");
    this.linkPopEl.hidden = true;
    const lblRow = makeEl("div", "nv2-link-pop-row");
    this.linkLabelInput = makeEl("input", "nv2-slash-filter");
    this.linkLabelInput.type = "text";
    this.linkLabelInput.placeholder = strings.linkTextPh;
    this.linkLabelInput.setAttribute("aria-label", strings.linkTextPh);
    this.linkUrlInput = makeEl("input", "nv2-slash-filter");
    this.linkUrlInput.type = "text";
    this.linkUrlInput.placeholder = strings.linkUrlPh;
    this.linkUrlInput.setAttribute("aria-label", strings.linkUrlPh);
    lblRow.append(this.linkLabelInput, this.linkUrlInput);
    this.linkErrEl = makeEl("div", "nv2-link-pop-err");
    this.linkErrEl.hidden = true;
    const linkActs = makeEl("div", "nv2-link-pop-acts");
    const applyBtn = makeEl("button", "btn btn--primary btn--s", strings.linkApply);
    applyBtn.type = "button";
    this.linkRemoveBtn = makeEl("button", "btn btn--ghost btn--s", strings.linkRemove);
    this.linkRemoveBtn.type = "button";
    this.linkOpenBtn = makeEl("button", "btn btn--secondary btn--s", strings.linkOpen);
    this.linkOpenBtn.type = "button";
    const cancelLinkBtn = makeEl("button", "btn btn--ghost btn--s", strings.cancel);
    cancelLinkBtn.type = "button";
    linkActs.append(applyBtn, this.linkOpenBtn, this.linkRemoveBtn, cancelLinkBtn);
    this.linkPopEl.append(lblRow, this.linkErrEl, linkActs);

    applyBtn.addEventListener("click", () => this.applyLinkPopover());
    this.linkRemoveBtn.addEventListener("click", () => this.removeLinkFromPopover());
    this.linkOpenBtn.addEventListener("click", () => {
      const href = this.linkUrlInput.value.trim();
      if (isAllowedLinkHref(href)) {
        this.callbacks.onOpenLinkUrl(href, this.linkLabelInput.value.trim() || href, true);
        this.closeLinkPopover();
      }
    });
    cancelLinkBtn.addEventListener("click", () => this.closeLinkPopover());
    const onLinkKey = (e: KeyboardEvent): void => {
      if (e.key === "Enter") {
        e.preventDefault();
        this.applyLinkPopover();
      } else if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        this.closeLinkPopover();
        this.editor.commands.focus();
      }
    };
    this.linkLabelInput.addEventListener("keydown", onLinkKey);
    this.linkUrlInput.addEventListener("keydown", onLinkKey);

    // Table Floating Hover/Focus Controls
    this.tableCtrlsEl = makeEl("div", "nv2-table-ctrls");
    this.tableCtrlsEl.setAttribute("role", "toolbar");
    this.tableCtrlsEl.setAttribute("aria-label", strings.tblAria);
    this.tableCtrlsEl.hidden = true;
    this.populateTableControls();
    installRovingTabindex(this.tableCtrlsEl);

    // Unknown Wikilink Offer Popover
    this.wikiOfferEl = makeEl("div", "nv2-wikilink-offer");
    this.wikiOfferEl.hidden = true;

    this.hostEl.append(
      this.bubbleEl,
      this.slashMenuEl,
      this.pickerEl,
      this.linkPopEl,
      this.tableCtrlsEl,
      this.wikiOfferEl
    );

    // Keep table hover responsive cleanly without stealing editor focus
    this.hostEl.addEventListener("mousemove", (ev) => {
      const tbl = (ev.target as HTMLElement | null)?.closest("table") as HTMLElement | null;
      if (tbl !== this.hoveredTableEl) {
        this.hoveredTableEl = tbl;
        this.updateTableControls();
      }
    });
    this.hostEl.addEventListener("mouseleave", () => {
      this.hoveredTableEl = null;
      this.updateTableControls();
    });

    this.docMouseDownHandler = (ev: MouseEvent) => {
      const t = ev.target as globalThis.Node | null;
      if (!t) return;
      if (!this.slashMenuEl.hidden && !this.slashMenuEl.contains(t) && !(t instanceof Element && t.closest("#nv2-insert-toggle"))) {
        this.closeSlashMenu();
      }
      if (!this.pickerEl.hidden && !this.pickerEl.contains(t) && !this.hostEl.contains(t)) {
        this.closePicker();
      }
      if (!this.linkPopEl.hidden && !this.linkPopEl.contains(t)) {
        this.closeLinkPopover();
      }
      if (!this.wikiOfferEl.hidden && !this.wikiOfferEl.contains(t)) {
        this.wikiOfferEl.hidden = true;
      }
    };
    document.addEventListener("mousedown", this.docMouseDownHandler);
  }

  private addFmtBtn(parent: HTMLElement, id: string, label: string, onClick: () => void, isBubble = false): void {
    const btn = makeEl("button", "nv2-fmt-btn", label);
    btn.type = "button";
    btn.setAttribute("data-nv2-fmt", id);
    btn.addEventListener("mousedown", (e) => {
      // Preserve editor selection while clicking formatting controls
      e.preventDefault();
    });
    btn.addEventListener("click", (e) => {
      e.preventDefault();
      onClick();
      if (isBubble) this.syncSelectionUi();
      else this.syncActiveStates();
    });
    parent.appendChild(btn);
    const list = this.fmtButtons.get(id) ?? [];
    list.push(btn);
    this.fmtButtons.set(id, list);
  }

  private populateFormatToolbar(bar: HTMLElement, closeSheetOnClick: boolean): void {
    const wrapClose = (fn: () => void) => () => {
      fn();
      if (closeSheetOnClick) {
        this.formatSheet.classList.remove("is-open");
        this.aaBtn.setAttribute("aria-expanded", "false");
      }
    };
    const items: Array<{ id: string; label: string; run: () => void } | "sep"> = [
      { id: "p", label: this.strings.fmtP, run: () => this.editor.chain().focus().setParagraph().run() },
      { id: "h1", label: this.strings.fmtH1, run: () => this.editor.chain().focus().toggleHeading({ level: 1 }).run() },
      { id: "h2", label: this.strings.fmtH2, run: () => this.editor.chain().focus().toggleHeading({ level: 2 }).run() },
      { id: "h3", label: this.strings.fmtH3, run: () => this.editor.chain().focus().toggleHeading({ level: 3 }).run() },
      "sep",
      { id: "bullet", label: this.strings.fmtBullet, run: () => this.editor.chain().focus().toggleBulletList().run() },
      { id: "ordered", label: this.strings.fmtOrdered, run: () => this.editor.chain().focus().toggleOrderedList().run() },
      { id: "task", label: this.strings.fmtTask, run: () => this.editor.chain().focus().toggleTaskList().run() },
      { id: "quote", label: this.strings.fmtQuote, run: () => this.editor.chain().focus().toggleBlockquote().run() },
      { id: "codeblock", label: this.strings.fmtCodeblock, run: () => this.editor.chain().focus().toggleCodeBlock().run() },
      {
        id: "table",
        label: this.strings.fmtTable,
        run: () => this.editor.chain().focus().insertTable({ rows: 3, cols: 3, withHeaderRow: true }).run(),
      },
      { id: "divider", label: this.strings.fmtDivider, run: () => this.editor.chain().focus().setHorizontalRule().run() },
    ];
    for (const item of items) {
      if (item === "sep") {
        bar.appendChild(makeEl("span", "nv2-fmt-sep"));
      } else {
        this.addFmtBtn(bar, item.id, item.label, wrapClose(item.run));
      }
    }
  }

  private populateBubbleToolbar(): void {
    this.addFmtBtn(this.bubbleEl, "bold", this.strings.fmtBold, () => this.editor.chain().focus().toggleBold().run(), true);
    this.addFmtBtn(this.bubbleEl, "italic", this.strings.fmtItalic, () => this.editor.chain().focus().toggleItalic().run(), true);
    this.addFmtBtn(this.bubbleEl, "strike", this.strings.fmtStrike, () => this.editor.chain().focus().toggleStrike().run(), true);
    this.addFmtBtn(this.bubbleEl, "code", this.strings.fmtCode, () => this.editor.chain().focus().toggleCode().run(), true);
    this.addFmtBtn(this.bubbleEl, "link", this.strings.fmtLink, () => this.openLinkPopover(), true);
    this.addFmtBtn(this.bubbleEl, "h2", this.strings.fmtH2, () => this.editor.chain().focus().toggleHeading({ level: 2 }).run(), true);
    this.addFmtBtn(this.bubbleEl, "quote", this.strings.fmtQuote, () => this.editor.chain().focus().toggleBlockquote().run(), true);
    this.addFmtBtn(this.bubbleEl, "clear", this.strings.fmtClear, () => this.editor.chain().focus().unsetAllMarks().run(), true);
  }

  private populateTableControls(): void {
    const addTBtn = (id: string, label: string, run: () => void): void => {
      const btn = makeEl("button", "nv2-fmt-btn", label);
      btn.type = "button";
      btn.setAttribute("data-nv2-tbl-act", id);
      btn.addEventListener("mousedown", (e) => e.preventDefault());
      btn.addEventListener("click", (e) => {
        e.preventDefault();
        run();
        this.updateTableControls();
      });
      this.tableCtrlsEl.appendChild(btn);
    };
    addTBtn("add_row", this.strings.tblAddRow, () => this.editor.chain().focus().addRowAfter().run());
    addTBtn("del_row", this.strings.tblDelRow, () => this.editor.chain().focus().deleteRow().run());
    addTBtn("add_col", this.strings.tblAddCol, () => this.editor.chain().focus().addColumnAfter().run());
    addTBtn("del_col", this.strings.tblDelCol, () => this.editor.chain().focus().deleteColumn().run());
    this.tableCtrlsEl.appendChild(makeEl("span", "nv2-fmt-sep"));
    addTBtn("align_left", this.strings.tblAlignLeft, () => this.setTableColumnAlignment("left"));
    addTBtn("align_center", this.strings.tblAlignCenter, () => this.setTableColumnAlignment("center"));
    addTBtn("align_right", this.strings.tblAlignRight, () => this.setTableColumnAlignment("right"));
  }

  private setTableColumnAlignment(align: "left" | "center" | "right"): void {
    const { state } = this.editor;
    const { $from } = state.selection;
    let tablePos = -1;
    let colIdx = -1;
    let rowNode = null;
    for (let d = $from.depth; d > 0; d--) {
      const n = $from.node(d);
      if (n.type.name === "table") {
        tablePos = $from.before(d);
        break;
      }
      if (n.type.name === "tableRow") rowNode = n;
    }
    if (tablePos < 0 || !rowNode) return;
    // Find current column index in row
    let curCellPos = -1;
    for (let d = $from.depth; d > 0; d--) {
      const n = $from.node(d);
      if (n.type.name === "tableCell" || n.type.name === "tableHeader") {
        curCellPos = $from.before(d);
        break;
      }
    }
    const tableNode = state.doc.nodeAt(tablePos);
    if (!tableNode || curCellPos < 0) return;

    let trPos = tablePos + 1;
    for (let r = 0; r < tableNode.childCount; r++) {
      const rNode = tableNode.child(r);
      let cPos = trPos + 1;
      for (let c = 0; c < rNode.childCount; c++) {
        const cell = rNode.child(c);
        if (cPos === curCellPos) {
          colIdx = c;
          break;
        }
        cPos += cell.nodeSize;
      }
      if (colIdx >= 0) break;
      trPos += rNode.nodeSize;
    }
    if (colIdx < 0) return;

    const tr = state.tr;
    let scanRowPos = tablePos + 1;
    for (let r = 0; r < tableNode.childCount; r++) {
      const rNode = tableNode.child(r);
      let cPos = scanRowPos + 1;
      for (let c = 0; c < rNode.childCount; c++) {
        const cell = rNode.child(c);
        if (c === colIdx) {
          tr.setNodeMarkup(cPos, undefined, { ...cell.attrs, align });
        }
        cPos += cell.nodeSize;
      }
      scanRowPos += rNode.nodeSize;
    }
    this.editor.view.dispatch(tr);
  }

  private allSlashActions(): SlashAction[] {
    return [
      { id: "h1", group: "body", label: this.strings.fmtH1, hint: "#", run: (ed) => ed.chain().focus().toggleHeading({ level: 1 }).run() },
      { id: "h2", group: "body", label: this.strings.fmtH2, hint: "##", run: (ed) => ed.chain().focus().toggleHeading({ level: 2 }).run() },
      { id: "h3", group: "body", label: this.strings.fmtH3, hint: "###", run: (ed) => ed.chain().focus().toggleHeading({ level: 3 }).run() },
      { id: "bullet", group: "body", label: this.strings.fmtBullet, hint: "-", run: (ed) => ed.chain().focus().toggleBulletList().run() },
      { id: "ordered", group: "body", label: this.strings.fmtOrdered, hint: "1.", run: (ed) => ed.chain().focus().toggleOrderedList().run() },
      { id: "task", group: "body", label: this.strings.fmtTask, hint: "[]", run: (ed) => ed.chain().focus().toggleTaskList().run() },
      { id: "quote", group: "body", label: this.strings.fmtQuote, hint: ">", run: (ed) => ed.chain().focus().toggleBlockquote().run() },
      { id: "codeblock", group: "body", label: this.strings.fmtCodeblock, hint: "```", run: (ed) => ed.chain().focus().toggleCodeBlock().run() },
      { id: "table", group: "body", label: this.strings.fmtTable, hint: "| |", run: (ed) => ed.chain().focus().insertTable({ rows: 3, cols: 3, withHeaderRow: true }).run() },
      { id: "divider", group: "body", label: this.strings.fmtDivider, hint: "---", run: (ed) => ed.chain().focus().setHorizontalRule().run() },
      { id: "link", group: "insert", label: this.strings.insertLink, hint: "URL", run: () => this.callbacks.onInsertAction("link") },
      { id: "media", group: "insert", label: this.strings.insertMedia, hint: "File", run: () => this.callbacks.onInsertAction("media") },
      { id: "capture_tab", group: "insert", label: this.strings.insertCaptureTab, hint: "Tab", run: () => this.callbacks.onInsertAction("capture_tab") },
      { id: "assist", group: "insert", label: this.strings.insertAssist, hint: "AI", run: () => this.callbacks.onInsertAction("assist") },
      { id: "action", group: "insert", label: this.strings.insertAction, hint: "Task", run: () => this.callbacks.onInsertAction("action") },
      { id: "transcript", group: "insert", label: this.strings.insertTranscript, hint: "Audio", run: () => this.callbacks.onInsertAction("transcript") },
    ];
  }

  private renderSlashItems(filterQuery: string): void {
    const q = filterQuery.trim().toLowerCase();
    const filtered = this.allSlashActions().filter(
      (a) => !q || a.label.toLowerCase().includes(q) || a.id.toLowerCase().includes(q) || a.hint.toLowerCase().includes(q)
    );
    this.visibleSlashActions = filtered;
    this.slashSelectedIdx = Math.max(0, Math.min(this.slashSelectedIdx, Math.max(0, filtered.length - 1)));
    this.slashListEl.replaceChildren();

    const groups: Array<{ key: "body" | "insert"; title: string }> = [
      { key: "body", title: this.strings.slashGroupBody },
      { key: "insert", title: this.strings.slashGroupInserts },
    ];
    let globalIdx = 0;
    for (const grp of groups) {
      const items = filtered.filter((a) => a.group === grp.key);
      if (items.length === 0) continue;
      this.slashListEl.appendChild(makeEl("div", "nv2-slash-group", grp.title));
      for (const act of items) {
        const idx = globalIdx++;
        const btn = makeEl("button", `nv2-slash-item${idx === this.slashSelectedIdx ? " is-active" : ""}`);
        btn.type = "button";
        btn.setAttribute("role", "option");
        btn.setAttribute("aria-selected", idx === this.slashSelectedIdx ? "true" : "false");
        btn.setAttribute("data-nv2-slash-id", act.id);
        const lblSpan = makeEl("span", undefined, act.label);
        const hintSpan = makeEl("span", "nv2-slash-hint", act.hint);
        btn.append(lblSpan, hintSpan);
        btn.addEventListener("mousedown", (e) => e.preventDefault());
        btn.addEventListener("click", (e) => {
          e.preventDefault();
          this.executeSlashAction(act);
        });
        this.slashListEl.appendChild(btn);
      }
    }
    if (filtered.length === 0) {
      this.slashListEl.appendChild(makeEl("div", "nv2-slash-group", this.strings.pickerEmpty));
    }
  }

  private executeSlashAction(act: SlashAction): void {
    const trig = this.activeTrigger;
    this.closeSlashMenu();
    if (trig && trig.kind === "slash") {
      this.editor.chain().focus().deleteRange({ from: trig.from, to: trig.to }).run();
    }
    act.run(this.editor);
    this.syncActiveStates();
  }

  openInsertMenuFromButton(anchorEl: HTMLElement): void {
    if (!this.slashMenuEl.hidden && this.slashViaButton) {
      this.closeSlashMenu();
      return;
    }
    this.activeTrigger = null;
    this.slashViaButton = true;
    this.slashSelectedIdx = 0;
    this.slashFilterEl.hidden = false;
    this.slashFilterEl.value = "";
    this.renderSlashItems("");
    this.slashMenuEl.hidden = false;
    positionBoxInHost(this.slashMenuEl, this.hostEl, anchorEl.getBoundingClientRect(), false);
    this.slashFilterEl.focus();
  }

  closeSlashMenu(): void {
    this.slashMenuEl.hidden = true;
    this.slashViaButton = false;
    if (this.activeTrigger?.kind === "slash") this.activeTrigger = null;
  }

  closePicker(): void {
    this.pickerEl.hidden = true;
    this.pickerItems = [];
    if (this.activeTrigger && this.activeTrigger.kind !== "slash") {
      this.activeTrigger = null;
    }
  }

  openLinkPopover(): void {
    const { state } = this.editor;
    const { from, to } = state.selection;
    let expandFrom = from;
    let expandTo = to;
    let existingHref = "";
    let existingTitle = "";

    const linkMark = state.schema.marks.link;
    const $from = state.selection.$from;
    const markAtCursor = $from.marks().find((m) => m.type === linkMark) || this.editor.getAttributes("link");
    if (this.editor.isActive("link")) {
      const attrs = this.editor.getAttributes("link");
      existingHref = String(attrs.href || "");
      existingTitle = String(attrs.title || "");
      // Find full extent of active link mark around cursor
      const parentStart = $from.start();
      const parent = $from.parent;
      let offset = 0;
      for (let i = 0; i < parent.childCount; i++) {
        const ch = parent.child(i);
        const cStart = parentStart + offset;
        const cEnd = cStart + ch.nodeSize;
        const m = ch.marks.find((x) => x.type === linkMark && x.attrs.href === existingHref);
        if (m && cEnd >= from && cStart <= to) {
          expandFrom = Math.min(expandFrom, cStart);
          expandTo = Math.max(expandTo, cEnd);
        }
        offset += ch.nodeSize;
      }
    } else if (markAtCursor && "attrs" in markAtCursor && markAtCursor.attrs?.href) {
      existingHref = String(markAtCursor.attrs.href);
    }

    this.linkRange = { from: expandFrom, to: expandTo };
    const selectedText = state.doc.textBetween(expandFrom, expandTo, " ");
    this.linkLabelInput.value = selectedText || existingTitle;
    this.linkUrlInput.value = existingHref;
    this.linkErrEl.hidden = true;
    this.linkErrEl.textContent = "";
    this.linkRemoveBtn.hidden = !existingHref;
    this.linkOpenBtn.hidden = !existingHref;

    this.linkPopEl.hidden = false;
    const coords = this.editor.view.coordsAtPos(from);
    positionBoxInHost(
      this.linkPopEl,
      this.hostEl,
      { left: coords.left, right: coords.right, top: coords.top, bottom: coords.bottom },
      false
    );
    this.linkUrlInput.focus();
    this.linkUrlInput.select();
  }

  private applyLinkPopover(): void {
    const rawUrl = this.linkUrlInput.value.trim();
    const label = this.linkLabelInput.value.trim() || rawUrl;
    if (!isAllowedLinkHref(rawUrl)) {
      this.linkErrEl.textContent = this.strings.linkInvalidScheme;
      this.linkErrEl.hidden = false;
      return;
    }
    const range = this.linkRange ?? { from: this.editor.state.selection.from, to: this.editor.state.selection.to };
    const { state } = this.editor;
    const linkMark = state.schema.marks.link.create({ href: rawUrl, title: null, linkStyle: "inline" });
    const tr = state.tr;
    if (range.from === range.to || state.doc.textBetween(range.from, range.to) !== label) {
      tr.replaceWith(range.from, range.to, state.schema.text(label, [linkMark]));
    } else {
      tr.addMark(range.from, range.to, linkMark);
    }
    tr.setSelection(TextSelection.create(tr.doc, Math.min(tr.doc.content.size, range.from + label.length)));
    this.editor.view.dispatch(tr);
    this.closeLinkPopover();
    this.editor.view.focus();
  }

  private removeLinkFromPopover(): void {
    const range = this.linkRange ?? { from: this.editor.state.selection.from, to: this.editor.state.selection.to };
    const tr = this.editor.state.tr.removeMark(range.from, range.to, this.editor.state.schema.marks.link);
    this.editor.view.dispatch(tr);
    this.closeLinkPopover();
    this.editor.view.focus();
  }

  closeLinkPopover(): void {
    this.linkPopEl.hidden = true;
    this.linkErrEl.hidden = true;
    this.linkRange = null;
  }

  showUnknownWikiLinkOffer(targetTitle: string, anchorEl: HTMLElement): void {
    this.wikiOfferEl.replaceChildren();
    const msg = makeEl("div", "nv2-slash-hint", this.strings.wikilinkCreateOffer(targetTitle));
    const acts = makeEl("div", "nv2-link-pop-acts");
    const createBtn = makeEl("button", "btn btn--primary btn--s", this.strings.wikilinkCreateBtn);
    createBtn.type = "button";
    const cancelBtn = makeEl("button", "btn btn--ghost btn--s", this.strings.cancel);
    cancelBtn.type = "button";
    createBtn.addEventListener("click", () => {
      this.wikiOfferEl.hidden = true;
      void this.callbacks.onCreateNoteFromWikiLink(targetTitle);
    });
    cancelBtn.addEventListener("click", () => {
      this.wikiOfferEl.hidden = true;
    });
    acts.append(createBtn, cancelBtn);
    this.wikiOfferEl.append(msg, acts);
    this.wikiOfferEl.hidden = false;
    positionBoxInHost(this.wikiOfferEl, this.hostEl, anchorEl.getBoundingClientRect(), false);
  }

  syncActiveStates(): void {
    const map: Record<string, boolean> = {
      p: this.editor.isActive("paragraph") && !this.editor.isActive("heading"),
      h1: this.editor.isActive("heading", { level: 1 }),
      h2: this.editor.isActive("heading", { level: 2 }),
      h3: this.editor.isActive("heading", { level: 3 }),
      bold: this.editor.isActive("bold"),
      italic: this.editor.isActive("italic"),
      strike: this.editor.isActive("strike"),
      code: this.editor.isActive("code"),
      link: this.editor.isActive("link"),
      bullet: this.editor.isActive("bulletList"),
      ordered: this.editor.isActive("orderedList"),
      task: this.editor.isActive("taskList"),
      quote: this.editor.isActive("blockquote"),
      codeblock: this.editor.isActive("codeBlock"),
      table: this.editor.isActive("table"),
    };
    for (const [id, btns] of this.fmtButtons.entries()) {
      const on = Boolean(map[id]);
      for (const b of btns) {
        b.classList.toggle("is-active", on);
        b.setAttribute("aria-pressed", on ? "true" : "false");
      }
    }
  }

  syncSelectionUi(): void {
    this.syncActiveStates();
    this.updateTableControls();
    this.checkInlineTriggers();

    const { selection } = this.editor.state;
    const isCode = this.editor.isActive("codeBlock");
    if (
      selection.empty ||
      isCode ||
      !this.linkPopEl.hidden ||
      !this.slashMenuEl.hidden ||
      !this.pickerEl.hidden
    ) {
      this.bubbleEl.hidden = true;
      return;
    }
    const textSel = this.editor.state.doc.textBetween(selection.from, selection.to, "");
    if (!textSel.trim()) {
      this.bubbleEl.hidden = true;
      return;
    }
    this.bubbleEl.hidden = false;
    const startCoords = this.editor.view.coordsAtPos(selection.from);
    const endCoords = this.editor.view.coordsAtPos(selection.to);
    positionBoxInHost(
      this.bubbleEl,
      this.hostEl,
      {
        left: Math.min(startCoords.left, endCoords.left),
        right: Math.max(startCoords.right, endCoords.right),
        top: Math.min(startCoords.top, endCoords.top),
        bottom: Math.max(startCoords.bottom, endCoords.bottom),
      },
      true
    );
  }

  private updateTableControls(): void {
    let targetTbl: HTMLElement | null = this.hoveredTableEl;
    if (this.editor.isActive("table")) {
      const domAt = this.editor.view.domAtPos(this.editor.state.selection.from);
      const node = domAt.node instanceof Element ? domAt.node : domAt.node.parentElement;
      targetTbl = node?.closest("table") ?? targetTbl;
    }
    if (!targetTbl || !this.hostEl.contains(targetTbl)) {
      this.tableCtrlsEl.hidden = true;
      return;
    }
    this.tableCtrlsEl.hidden = false;
    positionBoxInHost(this.tableCtrlsEl, this.hostEl, targetTbl.getBoundingClientRect(), true);
  }

  private checkInlineTriggers(): void {
    const { selection, doc } = this.editor.state;
    if (!selection.empty) {
      if (!this.slashViaButton) this.closeSlashMenu();
      this.closePicker();
      return;
    }
    const $from = selection.$from;
    if (
      $from.parent.type.name === "codeBlock" ||
      this.editor.isActive("code")
    ) {
      if (!this.slashViaButton) this.closeSlashMenu();
      this.closePicker();
      return;
    }
    const textBefore = $from.parent.textBetween(0, $from.parentOffset, "\0", "\0");

    // 1. Slash menu at start of an empty/slash-only textblock (`/query`)
    const blockText = $from.parent.textContent;
    const slashM = /^\/([^\s\0]*)$/.exec(textBefore);
    if (slashM && blockText === textBefore) {
      const from = $from.pos - textBefore.length;
      const to = $from.pos;
      this.activeTrigger = { kind: "slash", from, to, query: slashM[1] };
      this.slashViaButton = false;
      this.slashFilterEl.hidden = true;
      this.closePicker();
      this.renderSlashItems(slashM[1]);
      this.slashMenuEl.hidden = false;
      const coords = this.editor.view.coordsAtPos($from.pos);
      positionBoxInHost(this.slashMenuEl, this.hostEl, { left: coords.left, right: coords.right, top: coords.top, bottom: coords.bottom }, false);
      return;
    }
    if (this.activeTrigger?.kind === "slash") {
      this.closeSlashMenu();
    }

    // 2. Wikilink picker (`[[query`)
    const wikiM = /\[\[([^\[\]\n\0]{0,40})$/.exec(textBefore);
    if (wikiM) {
      const query = wikiM[1];
      const from = $from.pos - query.length - 2;
      const to = $from.pos;
      this.activeTrigger = { kind: "wikilink", from, to, query };
      this.openWikiPicker(query, from, to);
      return;
    }

    // 3. Tag picker (`#letter...`) outside headings
    if ($from.parent.type.name !== "heading") {
      const tagM = /(?:^|[^\w/&\0\\])#([A-Za-z][A-Za-z0-9_-]{0,40})$/.exec(textBefore);
      if (tagM) {
        const label = tagM[1];
        const from = $from.pos - label.length - 1;
        const to = $from.pos;
        this.activeTrigger = { kind: "tag", from, to, query: label };
        this.openTagPicker(label, from, to);
        return;
      }
    }

    this.closePicker();
  }

  private openWikiPicker(query: string, from: number, to: number): void {
    const q = query.trim().toLowerCase();
    const notes = this.callbacks
      .getKnownNotes()
      .filter((n) => !q || n.title.toLowerCase().includes(q) || n.slug.toLowerCase().includes(q))
      .slice(0, 8);
    const items: Array<{ label: string; run: () => void }> = notes.map((n) => ({
      label: n.title,
      run: () => this.insertWikiLinkAtom(from, to, n.title),
    }));
    const trimmed = query.trim();
    if (trimmed && !notes.some((n) => n.title.toLowerCase() === trimmed.toLowerCase())) {
      items.push({
        label: this.strings.pickerCreateNote(trimmed),
        run: () => this.insertWikiLinkAtom(from, to, trimmed),
      });
    }
    this.renderPicker(items);
  }

  private openTagPicker(query: string, from: number, to: number): void {
    const q = query.trim().toLowerCase();
    const tags = this.callbacks
      .getAvailableTags()
      .filter((t) => !q || t.tag.toLowerCase().includes(q))
      .slice(0, 8);
    const items: Array<{ label: string; run: () => void }> = tags.map((t) => ({
      label: `#${t.tag} (${t.count})`,
      run: () => this.insertTagAtom(from, to, t.tag),
    }));
    if (query && !tags.some((t) => t.tag.toLowerCase() === q)) {
      items.unshift({
        label: this.strings.pickerCreateTag(query),
        run: () => this.insertTagAtom(from, to, query),
      });
    }
    this.renderPicker(items);
  }

  private renderPicker(items: Array<{ label: string; run: () => void }>): void {
    this.pickerItems = items;
    this.pickerSelectedIdx = 0;
    this.pickerEl.replaceChildren();
    if (items.length === 0) {
      this.pickerEl.appendChild(makeEl("div", "nv2-slash-group", this.strings.pickerEmpty));
    } else {
      items.forEach((it, idx) => {
        const btn = makeEl("button", `nv2-picker-item${idx === 0 ? " is-active" : ""}`, it.label);
        btn.type = "button";
        btn.setAttribute("role", "option");
        btn.setAttribute("aria-selected", idx === 0 ? "true" : "false");
        btn.addEventListener("mousedown", (e) => e.preventDefault());
        btn.addEventListener("click", (e) => {
          e.preventDefault();
          it.run();
        });
        this.pickerEl.appendChild(btn);
      });
    }
    this.pickerEl.hidden = false;
    const coords = this.editor.view.coordsAtPos(this.editor.state.selection.from);
    positionBoxInHost(this.pickerEl, this.hostEl, { left: coords.left, right: coords.right, top: coords.top, bottom: coords.bottom }, false);
  }

  private insertWikiLinkAtom(from: number, to: number, target: string): void {
    const clean = target.trim().slice(0, 160);
    if (!clean) return;
    this.closePicker();
    const { state } = this.editor;
    const node = state.schema.nodes.wikilink.create({ target: clean, alias: null });
    const tr = state.tr.replaceWith(from, to, [node, state.schema.text(" ")]);
    this.editor.view.dispatch(tr);
    this.editor.view.focus();
  }

  private insertTagAtom(from: number, to: number, label: string): void {
    const clean = label.trim().replace(/^#/, "").slice(0, 48);
    if (!clean) return;
    this.closePicker();
    const { state } = this.editor;
    const node = state.schema.nodes.tag.create({ label: clean });
    const tr = state.tr.replaceWith(from, to, [node, state.schema.text(" ")]);
    this.editor.view.dispatch(tr);
    this.editor.view.focus();
  }

  handlePopupKeyDown(ev: KeyboardEvent): boolean {
    if (!this.linkPopEl.hidden) {
      if (ev.key === "Escape") {
        ev.preventDefault();
        this.closeLinkPopover();
        this.editor.view.focus();
        return true;
      }
      return false;
    }

    if (!this.wikiOfferEl.hidden && ev.key === "Escape") {
      ev.preventDefault();
      this.wikiOfferEl.hidden = true;
      return true;
    }

    if (!this.slashMenuEl.hidden) {
      if (ev.key === "Escape") {
        ev.preventDefault();
        this.closeSlashMenu();
        this.editor.view.focus();
        return true;
      }
      if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
        ev.preventDefault();
        if (this.visibleSlashActions.length === 0) return true;
        const delta = ev.key === "ArrowDown" ? 1 : -1;
        this.slashSelectedIdx = (this.slashSelectedIdx + delta + this.visibleSlashActions.length) % this.visibleSlashActions.length;
        const q = this.slashFilterEl.hidden ? (this.activeTrigger?.query ?? "") : this.slashFilterEl.value;
        this.renderSlashItems(q);
        return true;
      }
      if (ev.key === "Enter" || ev.key === "Tab") {
        const chosen = this.visibleSlashActions[this.slashSelectedIdx];
        if (chosen) {
          ev.preventDefault();
          this.executeSlashAction(chosen);
          return true;
        }
      }
    }

    if (!this.pickerEl.hidden) {
      if (ev.key === "Escape") {
        ev.preventDefault();
        this.closePicker();
        this.editor.view.focus();
        return true;
      }
      if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
        ev.preventDefault();
        if (this.pickerItems.length === 0) return true;
        const delta = ev.key === "ArrowDown" ? 1 : -1;
        this.pickerSelectedIdx = (this.pickerSelectedIdx + delta + this.pickerItems.length) % this.pickerItems.length;
        Array.from(this.pickerEl.children).forEach((ch, idx) => {
          ch.classList.toggle("is-active", idx === this.pickerSelectedIdx);
          ch.setAttribute("aria-selected", idx === this.pickerSelectedIdx ? "true" : "false");
        });
        return true;
      }
      if (ev.key === "Enter") {
        const item = this.pickerItems[this.pickerSelectedIdx];
        if (item) {
          ev.preventDefault();
          item.run();
          return true;
        }
      }
    }

    return false;
  }

  destroy(): void {
    document.removeEventListener("mousedown", this.docMouseDownHandler);
  }
}
