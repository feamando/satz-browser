/**
 * Pure ProseMirror / Tiptap schema for Satz Notes v2 WYSIWYG body editor.
 * Zero DOM globals required at module load; runnable in both Node (fidelity checks) and Browser.
 */
import { Extension, Node, getSchema, mergeAttributes } from "@tiptap/core";
import Blockquote from "@tiptap/extension-blockquote";
import Bold from "@tiptap/extension-bold";
import BulletList from "@tiptap/extension-bullet-list";
import Code from "@tiptap/extension-code";
import CodeBlock from "@tiptap/extension-code-block";
import Document from "@tiptap/extension-document";
import HardBreak from "@tiptap/extension-hard-break";
import Heading from "@tiptap/extension-heading";
import HorizontalRule from "@tiptap/extension-horizontal-rule";
import Italic from "@tiptap/extension-italic";
import { Link } from "@tiptap/extension-link";
import ListItem from "@tiptap/extension-list-item";
import OrderedList from "@tiptap/extension-ordered-list";
import Paragraph from "@tiptap/extension-paragraph";
import Strike from "@tiptap/extension-strike";
import { Table } from "@tiptap/extension-table";
import { TableCell } from "@tiptap/extension-table-cell";
import { TableHeader } from "@tiptap/extension-table-header";
import { TableRow } from "@tiptap/extension-table-row";
import { TaskItem } from "@tiptap/extension-task-item";
import { TaskList } from "@tiptap/extension-task-list";
import Text from "@tiptap/extension-text";
import type { Schema } from "@tiptap/pm/model";

const CONTROL_OR_WS_RE = /[\u0000-\u0020\u007f]+/g;
const SCHEME_PREFIX_RE = /^([a-zA-Z][a-zA-Z0-9+.-]*):/;

export function isAllowedLinkHref(rawHref: string | null | undefined): boolean {
  const trimmed = String(rawHref ?? "").trim();
  if (!trimmed) return false;
  const compact = trimmed.replace(CONTROL_OR_WS_RE, "");
  if (!compact) return false;
  if (compact.startsWith("#")) return compact.length >= 1;
  if (compact.startsWith("//")) return false;
  const schemeMatch = SCHEME_PREFIX_RE.exec(compact);
  if (!schemeMatch) {
    // Allow internal relative note targets without explicit scheme as long as not dangerous
    return !compact.includes("\\") && !compact.toLowerCase().startsWith("javascript:");
  }
  const scheme = schemeMatch[1].toLowerCase();
  if (scheme === "http" || scheme === "https") {
    try {
      const u = new URL(trimmed);
      return (u.protocol === "http:" || u.protocol === "https:") && Boolean(u.host);
    } catch {
      return false;
    }
  }
  if (scheme === "mailto") {
    return /^mailto:[^\s@]+@[^\s@]+\.[^\s@]+/i.test(trimmed) || /^mailto:[^/?#]+@[^/?#]+/i.test(trimmed);
  }
  if (scheme === "satz" || scheme === "note") {
    return compact.startsWith("satz://note/") || compact.startsWith("note://");
  }
  return false;
}

export function inspectRemoteImageUrl(rawSrc: string | null | undefined): {
  safe: boolean;
  httpsOnly: boolean;
  isRelativeLocal: boolean;
  host: string;
} {
  const trimmed = String(rawSrc ?? "").trim();
  if (!trimmed) return { safe: false, httpsOnly: false, isRelativeLocal: false, host: "" };
  const compact = trimmed.replace(CONTROL_OR_WS_RE, "");
  if (compact.startsWith("//")) {
    return { safe: false, httpsOnly: false, isRelativeLocal: false, host: "" };
  }
  const schemeMatch = SCHEME_PREFIX_RE.exec(compact);
  if (!schemeMatch) {
    // Relative path such as Notes asset ref
    if (!compact.includes("\\") && !compact.startsWith("..//")) {
      return { safe: true, httpsOnly: false, isRelativeLocal: true, host: "local" };
    }
    return { safe: false, httpsOnly: false, isRelativeLocal: false, host: "" };
  }
  const scheme = schemeMatch[1].toLowerCase();
  if (scheme === "http" || scheme === "https") {
    try {
      const u = new URL(trimmed);
      if ((u.protocol === "http:" || u.protocol === "https:") && u.host) {
        return {
          safe: true,
          httpsOnly: u.protocol === "https:",
          isRelativeLocal: false,
          host: u.host,
        };
      }
    } catch {
      return { safe: false, httpsOnly: false, isRelativeLocal: false, host: "" };
    }
  }
  return { safe: false, httpsOnly: false, isRelativeLocal: false, host: "" };
}

function normalizeTableAlign(val: unknown): "left" | "center" | "right" | null {
  const s = String(val ?? "").trim().toLowerCase();
  if (s === "left" || s === "center" || s === "right") return s;
  return null;
}

const SOURCE_TRACKED_BLOCKS = [
  "paragraph",
  "heading",
  "blockquote",
  "codeBlock",
  "bulletList",
  "orderedList",
  "taskList",
  "horizontalRule",
  "table",
  "md_block",
];

const RTL_DIR_BLOCKS = [
  "paragraph",
  "heading",
  "blockquote",
  "bulletList",
  "orderedList",
  "taskList",
  "table",
];

const SourcePreservationExtension = Extension.create({
  name: "satzSourcePreservation",
  addGlobalAttributes() {
    return [
      {
        types: SOURCE_TRACKED_BLOCKS,
        attributes: {
          srcStart: {
            default: null,
            parseHTML: () => null,
            renderHTML: () => ({}),
          },
          srcEnd: {
            default: null,
            parseHTML: () => null,
            renderHTML: () => ({}),
          },
          srcHash: {
            default: null,
            parseHTML: () => null,
            renderHTML: () => ({}),
          },
          origIdx: {
            default: null,
            parseHTML: () => null,
            renderHTML: () => ({}),
          },
        },
      },
      {
        types: RTL_DIR_BLOCKS,
        attributes: {
          dir: {
            default: "auto",
            parseHTML: (element) => element.getAttribute("dir") || "auto",
            renderHTML: (attributes) => ({ dir: String(attributes.dir || "auto") }),
          },
        },
      },
    ];
  },
});

const SatzHeading = Heading.extend({
  addAttributes() {
    return {
      ...this.parent?.(),
      headingStyle: {
        default: "atx",
        parseHTML: () => "atx",
        renderHTML: () => ({}),
      },
      setextMarker: {
        default: null,
        parseHTML: () => null,
        renderHTML: () => ({}),
      },
      setextUnderlineLen: {
        default: null,
        parseHTML: () => null,
        renderHTML: () => ({}),
      },
    };
  },
}).configure({ levels: [1, 2, 3, 4, 5, 6] });

const SatzBold = Bold.extend({
  addAttributes() {
    return {
      ...this.parent?.(),
      marker: {
        default: "**",
        parseHTML: () => "**",
        renderHTML: () => ({}),
      },
    };
  },
});

const SatzItalic = Italic.extend({
  addAttributes() {
    return {
      ...this.parent?.(),
      marker: {
        default: "*",
        parseHTML: () => "*",
        renderHTML: () => ({}),
      },
    };
  },
});

const SatzCode = Code.extend({
  addAttributes() {
    return {
      ...this.parent?.(),
      fenceLen: {
        default: 1,
        parseHTML: () => 1,
        renderHTML: () => ({}),
      },
    };
  },
});

const SatzCodeBlock = CodeBlock.extend({
  addAttributes() {
    return {
      ...this.parent?.(),
      fenceChar: {
        default: "`",
        parseHTML: () => "`",
        renderHTML: () => ({}),
      },
      fenceLen: {
        default: 3,
        parseHTML: () => 3,
        renderHTML: () => ({}),
      },
      info: {
        default: "",
        parseHTML: () => "",
        renderHTML: () => ({}),
      },
    };
  },
  renderHTML({ node, HTMLAttributes }) {
    const lang = String(node.attrs.info || node.attrs.language || "").trim();
    return [
      "pre",
      mergeAttributes(this.options.HTMLAttributes, HTMLAttributes, {
        dir: "ltr",
        "data-language": lang || undefined,
      }),
      ["code", {}, 0],
    ];
  },
});

const SatzBulletList = BulletList.extend({
  addAttributes() {
    return {
      ...this.parent?.(),
      bulletMarker: {
        default: "-",
        parseHTML: () => "-",
        renderHTML: () => ({}),
      },
      tight: {
        default: true,
        parseHTML: () => true,
        renderHTML: () => ({}),
      },
    };
  },
});

const SatzOrderedList = OrderedList.extend({
  addAttributes() {
    return {
      ...this.parent?.(),
      orderedDelim: {
        default: ".",
        parseHTML: () => ".",
        renderHTML: () => ({}),
      },
      tight: {
        default: true,
        parseHTML: () => true,
        renderHTML: () => ({}),
      },
    };
  },
});

const SatzTaskList = TaskList.extend({
  addAttributes() {
    return {
      ...this.parent?.(),
      bulletMarker: {
        default: "-",
        parseHTML: () => "-",
        renderHTML: () => ({}),
      },
      tight: {
        default: true,
        parseHTML: () => true,
        renderHTML: () => ({}),
      },
    };
  },
});

const SatzTaskItem = TaskItem.extend({
  addAttributes() {
    return {
      ...this.parent?.(),
      checkChar: {
        default: null,
        parseHTML: () => null,
        renderHTML: () => ({}),
      },
    };
  },
}).configure({
  nested: true,
  HTMLAttributes: {
    "data-type": "taskItem",
  },
});

const SatzHorizontalRule = HorizontalRule.extend({
  addAttributes() {
    return {
      ...this.parent?.(),
      hrMarker: {
        default: "---",
        parseHTML: () => "---",
        renderHTML: () => ({}),
      },
    };
  },
});

const SatzHardBreak = HardBreak.extend({
  addAttributes() {
    return {
      ...this.parent?.(),
      breakStyle: {
        default: "spaces",
        parseHTML: () => "spaces",
        renderHTML: () => ({}),
      },
    };
  },
});

const SatzLink = Link.extend({
  addAttributes() {
    return {
      ...this.parent?.(),
      title: {
        default: null,
        parseHTML: (el) => el.getAttribute("title") || null,
        renderHTML: (attrs) => (attrs.title ? { title: String(attrs.title) } : {}),
      },
      linkStyle: {
        default: "inline",
        parseHTML: () => "inline",
        renderHTML: () => ({}),
      },
    };
  },
}).configure({
  openOnClick: false,
  autolink: false,
  linkOnPaste: false,
  protocols: ["http", "https", "mailto"],
  isAllowedUri: (url) => isAllowedLinkHref(url),
  HTMLAttributes: {
    class: "nv2-editor-link",
    rel: "noopener noreferrer nofollow",
  },
});

function createCellAlignAttr() {
  return {
    default: null,
    parseHTML: (element: HTMLElement) => {
      const dataAlign = normalizeTableAlign(element.getAttribute("data-align"));
      if (dataAlign) return dataAlign;
      const attrAlign = normalizeTableAlign(element.getAttribute("align"));
      if (attrAlign) return attrAlign;
      return normalizeTableAlign(element.style?.textAlign);
    },
    renderHTML: (attributes: Record<string, unknown>) => {
      const align = normalizeTableAlign(attributes.align);
      return align ? { "data-align": align } : {};
    },
  };
}

const SatzTable = Table.configure({
  resizable: false,
});

const SatzTableHeader = TableHeader.extend({
  content: "paragraph",
  addAttributes() {
    return {
      ...this.parent?.(),
      align: createCellAlignAttr(),
    };
  },
});

const SatzTableCell = TableCell.extend({
  content: "paragraph",
  addAttributes() {
    return {
      ...this.parent?.(),
      align: createCellAlignAttr(),
    };
  },
});

export const WikiLinkNode = Node.create({
  name: "wikilink",
  inline: true,
  group: "inline",
  atom: true,
  selectable: true,
  draggable: false,

  addAttributes() {
    return {
      target: {
        default: "",
        parseHTML: (el) => el.getAttribute("data-nv2-wikilink") || el.textContent || "",
        renderHTML: (attrs) => ({
          "data-nv2-wikilink": String(attrs.target || ""),
        }),
      },
      alias: {
        default: null,
        parseHTML: (el) => el.getAttribute("data-nv2-wikilink-alias") || null,
        renderHTML: (attrs) =>
          attrs.alias !== null && attrs.alias !== undefined
            ? { "data-nv2-wikilink-alias": String(attrs.alias) }
            : {},
      },
    };
  },

  parseHTML() {
    return [{ tag: "span[data-nv2-wikilink]" }];
  },

  renderHTML({ node, HTMLAttributes }) {
    const target = String(node.attrs.target || "");
    const alias = node.attrs.alias !== null && node.attrs.alias !== undefined ? String(node.attrs.alias) : null;
    const label = alias ?? target;
    return [
      "span",
      mergeAttributes(HTMLAttributes, {
        class: "nv2-chip-wikilink",
        role: "link",
        tabindex: "0",
      }),
      `[[${label}]]`,
    ];
  },

  renderText({ node }) {
    const target = String(node.attrs.target || "");
    const alias = node.attrs.alias !== null && node.attrs.alias !== undefined ? String(node.attrs.alias) : null;
    return alias !== null ? `[[${target}|${alias}]]` : `[[${target}]]`;
  },
});

export const TagNode = Node.create({
  name: "tag",
  inline: true,
  group: "inline",
  atom: true,
  selectable: true,
  draggable: false,

  addAttributes() {
    return {
      label: {
        default: "",
        parseHTML: (el) => el.getAttribute("data-nv2-tag") || String(el.textContent || "").replace(/^#/, ""),
        renderHTML: (attrs) => ({
          "data-nv2-tag": String(attrs.label || "").toLowerCase(),
        }),
      },
    };
  },

  parseHTML() {
    return [{ tag: "span[data-nv2-tag]" }];
  },

  renderHTML({ node, HTMLAttributes }) {
    const raw = String(node.attrs.label || "");
    return [
      "span",
      mergeAttributes(HTMLAttributes, {
        class: "nv2-chip-tag",
        role: "button",
        tabindex: "0",
      }),
      `#${raw}`,
    ];
  },

  renderText({ node }) {
    return `#${String(node.attrs.label || "")}`;
  },
});

export const MdBlockNode = Node.create({
  name: "md_block",
  group: "block",
  atom: true,
  selectable: true,
  draggable: false,

  addAttributes() {
    return {
      raw: {
        default: "",
        parseHTML: (el) => el.getAttribute("data-nv2-md-raw") || "",
        renderHTML: () => ({}),
      },
      kind: {
        default: "markdown",
        parseHTML: (el) => el.getAttribute("data-nv2-md-block") || "markdown",
        renderHTML: (attrs) => ({
          "data-nv2-md-block": String(attrs.kind || "markdown"),
        }),
      },
    };
  },

  parseHTML() {
    return [{ tag: "div[data-nv2-md-block]" }];
  },

  renderHTML({ node, HTMLAttributes }) {
    const raw = String(node.attrs.raw || "");
    const kind = String(node.attrs.kind || "markdown");
    return [
      "div",
      mergeAttributes(HTMLAttributes, {
        class: "nv2-md-block",
        dir: "ltr",
      }),
      ["div", { class: "nv2-md-block-head" }, kind],
      ["pre", { class: "nv2-md-block-src" }, raw],
    ];
  },

  renderText({ node }) {
    return String(node.attrs.raw || "");
  },
});

export const MdInlineNode = Node.create({
  name: "md_inline",
  inline: true,
  group: "inline",
  atom: true,
  selectable: true,
  draggable: false,

  addAttributes() {
    return {
      raw: {
        default: "",
        parseHTML: (el) => el.getAttribute("data-nv2-md-inline-raw") || el.textContent || "",
        renderHTML: () => ({}),
      },
      kind: {
        default: "markdown",
        parseHTML: (el) => el.getAttribute("data-nv2-md-inline") || "markdown",
        renderHTML: (attrs) => ({
          "data-nv2-md-inline": String(attrs.kind || "markdown"),
        }),
      },
    };
  },

  parseHTML() {
    return [{ tag: "span[data-nv2-md-inline]" }];
  },

  renderHTML({ node, HTMLAttributes }) {
    const raw = String(node.attrs.raw || "");
    return [
      "span",
      mergeAttributes(HTMLAttributes, {
        class: "nv2-md-inline",
      }),
      raw,
    ];
  },

  renderText({ node }) {
    return String(node.attrs.raw || "");
  },
});

export const RemoteImageNode = Node.create({
  name: "remote_image",
  inline: true,
  group: "inline",
  atom: true,
  selectable: true,
  draggable: false,

  addAttributes() {
    return {
      src: {
        default: "",
        parseHTML: (el) => el.getAttribute("data-remote-src") || "",
        renderHTML: (attrs) => ({ "data-remote-src": String(attrs.src || "") }),
      },
      alt: {
        default: "",
        parseHTML: (el) => el.getAttribute("data-remote-alt") || "",
        renderHTML: (attrs) => ({ "data-remote-alt": String(attrs.alt || "") }),
      },
      title: {
        default: null,
        parseHTML: (el) => el.getAttribute("data-remote-title") || null,
        renderHTML: (attrs) => (attrs.title ? { "data-remote-title": String(attrs.title) } : {}),
      },
      host: {
        default: "",
        parseHTML: (el) => el.getAttribute("data-remote-host") || "",
        renderHTML: (attrs) => ({ "data-remote-host": String(attrs.host || "") }),
      },
      rawMarkdown: {
        default: null,
        parseHTML: () => null,
        renderHTML: () => ({}),
      },
    };
  },

  parseHTML() {
    return [{ tag: "span[data-nv2-remote-img]" }];
  },

  renderHTML({ node, HTMLAttributes }) {
    const host = String(node.attrs.host || "");
    const alt = String(node.attrs.alt || "");
    return [
      "span",
      mergeAttributes(HTMLAttributes, {
        class: "nv2-remote-img",
        "data-nv2-remote-img": "1",
      }),
      ["span", { class: "nv2-remote-img-host" }, host || alt || "image"],
    ];
  },

  renderText({ node }) {
    const src = String(node.attrs.src || "");
    const alt = String(node.attrs.alt || "");
    return `![${alt}](${src})`;
  },
});

export function getNoteEditorCoreExtensions() {
  return [
    Document,
    Paragraph,
    Text,
    SatzHeading,
    SatzBold,
    SatzItalic,
    Strike,
    SatzCode,
    SatzCodeBlock,
    Blockquote,
    SatzBulletList,
    SatzOrderedList,
    ListItem,
    SatzTaskList,
    SatzTaskItem,
    SatzHorizontalRule,
    SatzHardBreak,
    SatzLink,
    SatzTable,
    TableRow,
    SatzTableHeader,
    SatzTableCell,
    WikiLinkNode,
    TagNode,
    MdBlockNode,
    MdInlineNode,
    RemoteImageNode,
    SourcePreservationExtension,
  ];
}

let cachedCoreSchema: Schema | null = null;

export function getNoteEditorSchema(): Schema {
  if (!cachedCoreSchema) {
    cachedCoreSchema = getSchema(getNoteEditorCoreExtensions());
  }
  return cachedCoreSchema;
}
