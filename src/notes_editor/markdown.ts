/**
 * Pure Markdown <-> ProseMirror document core for Satz Notes v2 WYSIWYG body editor.
 *
 * Guarantees:
 * - CommonMark + GFM (tables, strikethrough) + task-list parsing via `markdown-it` (`html: false`).
 * - Satz inline `#tag` and `[[wikilink]]` atoms tokenized outside code spans and backslash escapes.
 * - Style memory (list markers, ordered delims, strong/em markers, fences, headings, alignments, hard breaks).
 * - Block-level source preservation using top-level `srcStart`/`srcEnd` slices + structural hashes.
 * - Context-aware minimal escaping that never escapes `#tag` or `[[...]]`.
 * - Lossless fallback to opaque `md_block` / `md_inline` atoms for HTML, comments, footnotes, link refs.
 */
import MarkdownIt from "markdown-it";
import { MarkdownSerializer, type MarkdownSerializerState } from "prosemirror-markdown";
import { Mark, type Node as PMNode, type Schema, type Slice } from "@tiptap/pm/model";
import type { EditorState, Transaction } from "@tiptap/pm/state";
import {
  getNoteEditorSchema,
  inspectRemoteImageUrl,
  isAllowedLinkHref,
} from "./schema";

type Token = ReturnType<MarkdownIt["parse"]>[number];

export interface BlockSourceSlice {
  start: number;
  end: number;
  hash: string;
}

export interface DocSourceMeta {
  originalSource: string;
  eol: "\r\n" | "\n";
  docHash: string;
  blocks: BlockSourceSlice[];
}

export interface ParseNoteMarkdownResult {
  doc: PMNode;
  meta: DocSourceMeta;
  hasMdBlocks: boolean;
}

interface LineIndex {
  lines: string[];
  lineStarts: number[];
  lineEndsNoEol: number[];
}

const SKIP_HASH_ATTRS = new Set(["srcStart", "srcEnd", "srcHash", "origIdx"]);

// Matches Python sidecar/satz_notes.py _INLINE_TAG_RE & _WIKI_LINK_RE
const PY_TAG_BODY_RE = /^#([A-Za-z][A-Za-z0-9_-]{0,47})\b/;
const PROSE_ESCAPABLE_TAG_RE = /(^|[^\w/&\x5c])#([A-Za-z][A-Za-z0-9_-]{0,47})\b/g;
const LINE_START_TRIGGER_RE = /^([ \t]{0,3})(?:(#{1,6})(?=[ \t]|$)|([-*+])(?=[ \t])|(\d{1,9})([.)])(?=[ \t])|(>)|(`{3,}|~{3,}))/;

function buildLineIndex(source: string): LineIndex {
  const lines: string[] = [];
  const lineStarts: number[] = [];
  const lineEndsNoEol: number[] = [];
  let pos = 0;
  const len = source.length;
  while (pos <= len) {
    lineStarts.push(pos);
    const nlIdx = source.indexOf("\n", pos);
    if (nlIdx === -1) {
      let end = len;
      if (end > pos && source.charCodeAt(end - 1) === 13) end -= 1;
      lineEndsNoEol.push(end);
      lines.push(source.slice(pos, end));
      break;
    }
    const endNoEol = nlIdx > pos && source.charCodeAt(nlIdx - 1) === 13 ? nlIdx - 1 : nlIdx;
    lineEndsNoEol.push(endNoEol);
    lines.push(source.slice(pos, endNoEol));
    pos = nlIdx + 1;
    if (pos === len) {
      lineStarts.push(len);
      lineEndsNoEol.push(len);
      lines.push("");
      break;
    }
  }
  return { lines, lineStarts, lineEndsNoEol };
}

function fnv1aHash(str: string): string {
  let h1 = 0x811c9dc5;
  let h2 = 0x811c9dc5;
  for (let i = 0; i < str.length; i++) {
    const c = str.charCodeAt(i);
    h1 ^= c;
    h1 = Math.imul(h1, 0x01000193);
    h2 ^= c ^ ((i + 1) & 0xff);
    h2 = Math.imul(h2, 0x01000193);
  }
  return `${(h1 >>> 0).toString(16).padStart(8, "0")}${(h2 >>> 0).toString(16).padStart(8, "0")}`;
}

function canonicalAttrsJson(attrs: Record<string, unknown>, skipKeys?: Set<string>): string {
  const keys = Object.keys(attrs)
    .filter((k) => (!skipKeys || !skipKeys.has(k)) && attrs[k] !== undefined)
    .sort();
  const obj: Record<string, unknown> = {};
  for (const k of keys) obj[k] = attrs[k];
  return JSON.stringify(obj);
}

export function computeNodeStructuralHash(node: PMNode): string {
  const parts: string[] = [];
  const walk = (n: PMNode, isTop: boolean): void => {
    parts.push("N:", n.type.name, "|", canonicalAttrsJson(n.attrs as Record<string, unknown>, isTop ? SKIP_HASH_ATTRS : undefined));
    if (n.marks.length > 0) {
      parts.push("|M:[");
      for (const m of n.marks) {
        parts.push(m.type.name, ":", canonicalAttrsJson(m.attrs as Record<string, unknown>), ";");
      }
      parts.push("]");
    }
    if (n.isText) {
      parts.push("|T:", JSON.stringify(n.text ?? ""));
    } else if (n.childCount > 0) {
      parts.push("|C:[");
      for (let i = 0; i < n.childCount; i++) {
        walk(n.child(i), false);
      }
      parts.push("]");
    }
    parts.push(";");
  };
  walk(node, true);
  return fnv1aHash(parts.join(""));
}

function computeDocHash(doc: PMNode): string {
  const parts: string[] = [];
  for (let i = 0; i < doc.childCount; i++) {
    parts.push(computeNodeStructuralHash(doc.child(i)));
  }
  return fnv1aHash(parts.join("|"));
}

/**
 * Configures markdown-it with `html: false, linkify: false, typographer: false` plus:
 * - Block rules capturing YAML frontmatter-like blocks at line 0, HTML comments/blocks, and footnotes as `satz_md_block`
 * - Inline rules capturing `[[wikilink]]`, `#tag`, inline HTML/comments, and inline footnotes outside code spans and escapes
 */
function createMarkdownTokenizer(): MarkdownIt {
  const md = new MarkdownIt("default", {
    html: false,
    linkify: false,
    typographer: false,
  });

  md.block.ruler.before(
    "hr",
    "satz_md_block",
    (state, startLine, endLine, silent): boolean => {
      const pos = state.bMarks[startLine] + state.tShift[startLine];
      const max = state.eMarks[startLine];
      if (state.sCount[startLine] - state.blkIndent >= 4) return false;
      const line = state.src.slice(pos, max);

      // 1. Frontmatter-like `--- ... ---` ONLY at line 0 with key: value body
      if (startLine === 0 && line.trim() === "---") {
        let nextLine = startLine + 1;
        let hasKeyVal = false;
        let foundClose = false;
        while (nextLine < endLine) {
          const nPos = state.bMarks[nextLine] + state.tShift[nextLine];
          const nMax = state.eMarks[nextLine];
          const nLine = state.src.slice(nPos, nMax);
          if (nLine.trim() === "---" || nLine.trim() === "...") {
            foundClose = true;
            nextLine += 1;
            break;
          }
          if (/^[A-Za-z0-9_$-]+\s*:/.test(nLine.trim())) hasKeyVal = true;
          nextLine += 1;
        }
        if (foundClose && hasKeyVal) {
          if (silent) return true;
          const token = state.push("satz_md_block", "", 0);
          token.map = [startLine, nextLine];
          token.meta = { kind: "frontmatter" };
          state.line = nextLine;
          return true;
        }
      }

      // 2. HTML comment block `<!-- ... -->`
      if (line.startsWith("<!--")) {
        let nextLine = startLine;
        while (nextLine < endLine) {
          const nLine = state.src.slice(state.bMarks[nextLine], state.eMarks[nextLine]);
          nextLine += 1;
          if (nLine.includes("-->")) break;
        }
        if (silent) return true;
        const token = state.push("satz_md_block", "", 0);
        token.map = [startLine, nextLine];
        token.meta = { kind: "comment" };
        state.line = nextLine;
        return true;
      }

      // 3. Raw HTML block `<tag ...>` (strictly inert `md_block`, never executed)
      const htmlMatch = /^<(\/?[A-Za-z][A-Za-z0-9-]*)(?=[\s/>]|$)/.exec(line);
      if (htmlMatch) {
        const tagLower = htmlMatch[1].replace(/^\//, "").toLowerCase();
        // Exclude valid CommonMark autolinks like `<https://foo>` or `<a@b.c>`
        if (!/^<[A-Za-z][A-Za-z0-9+.-]*:|^<[^\s@]+@[^\s@]+\./.test(line)) {
          const isContainerTag = ["script", "style", "pre", "div", "section", "article", "details", "table", "blockquote", "figure"].includes(tagLower);
          let nextLine = startLine + 1;
          if (isContainerTag && !line.includes(`</${tagLower}>`) && !/\/>\s*$/.test(line)) {
            while (nextLine < endLine) {
              const nLine = state.src.slice(state.bMarks[nextLine], state.eMarks[nextLine]);
              if (!nLine.trim()) break;
              nextLine += 1;
              if (nLine.toLowerCase().includes(`</${tagLower}>`)) break;
            }
          } else {
            while (nextLine < endLine) {
              const nPos = state.bMarks[nextLine] + state.tShift[nextLine];
              const nMax = state.eMarks[nextLine];
              const nLine = state.src.slice(nPos, nMax);
              if (!nLine.trim()) break;
              if (line.includes(">") && line.includes(`</${tagLower}>`)) break;
              nextLine += 1;
            }
          }
          if (silent) return true;
          const token = state.push("satz_md_block", "", 0);
          token.map = [startLine, nextLine];
          token.meta = { kind: "html" };
          state.line = nextLine;
          return true;
        }
      }

      // 4. Footnote definition `[^id]: ...`
      if (/^\[\^[^\s\]]+\]:/.test(line)) {
        let nextLine = startLine + 1;
        while (nextLine < endLine) {
          const rawLine = state.src.slice(state.bMarks[nextLine], state.eMarks[nextLine]);
          if (!rawLine.trim()) {
            // Check if followed by indented continuation
            if (nextLine + 1 < endLine) {
              const peek = state.src.slice(state.bMarks[nextLine + 1], state.eMarks[nextLine + 1]);
              if (/^(?: {2,}|\t)/.test(peek) && !/^\s*\[\^[^\s\]]+\]:/.test(peek)) {
                nextLine += 1;
                continue;
              }
            }
            break;
          }
          if (/^\[\^[^\s\]]+\]:/.test(rawLine.trim())) break;
          if (/^(?: {2,}|\t)/.test(rawLine) || !LINE_START_TRIGGER_RE.test(rawLine)) {
            nextLine += 1;
          } else {
            break;
          }
        }
        if (silent) return true;
        const token = state.push("satz_md_block", "", 0);
        token.map = [startLine, nextLine];
        token.meta = { kind: "footnote" };
        state.line = nextLine;
        return true;
      }

      return false;
    },
    { alt: ["paragraph", "reference", "blockquote", "list"] }
  );

  // Register inline Satz & opaque syntax rules AFTER escape/backticks and BEFORE link/autolink
  md.inline.ruler.before("link", "satz_inline_ext", (state, silent): boolean => {
    const pos = state.pos;
    const max = state.posMax;
    const src = state.src;
    const ch = src.charCodeAt(pos);

    // A. Wikilink: [[Target]] or [[Target|Alias]]
    if (ch === 91 /* [ */ && pos + 1 < max && src.charCodeAt(pos + 1) === 91) {
      // Footnote `[^id]` starts with `[^` after single `[`, whereas wikilink is `[[`
      const closeIdx = src.indexOf("]]", pos + 2);
      if (closeIdx !== -1) {
        const inner = src.slice(pos + 2, closeIdx);
        if (inner.length > 0 && !inner.includes("[") && !inner.includes("]") && !inner.includes("\n")) {
          if (!silent) {
            const barIdx = inner.indexOf("|");
            const target = (barIdx === -1 ? inner : inner.slice(0, barIdx)).trim();
            const alias = barIdx === -1 ? null : inner.slice(barIdx + 1);
            if (!target) return false;
            const token = state.push("satz_wikilink", "", 0);
            token.meta = { target: target.slice(0, 160), alias };
            token.markup = inner;
          }
          state.pos = closeIdx + 2;
          return true;
        }
      }
    }

    // B. Inline footnote `[^id]`
    if (ch === 91 /* [ */ && pos + 1 < max && src.charCodeAt(pos + 1) === 94 /* ^ */) {
      const m = /^\[\^([^\s\]\n]+)\]/.exec(src.slice(pos, max));
      if (m) {
        if (!silent) {
          const token = state.push("satz_md_inline", "", 0);
          token.content = m[0];
          token.meta = { kind: "footnote" };
        }
        state.pos = pos + m[0].length;
        return true;
      }
    }

    // C. Inline HTML comment or inline HTML tag `<!--...-->` / `<span>`
    if (ch === 60 /* < */) {
      const rest = src.slice(pos, max);
      if (rest.startsWith("<!--")) {
        const endC = rest.indexOf("-->", 4);
        if (endC !== -1) {
          const raw = rest.slice(0, endC + 3);
          if (!silent) {
            const token = state.push("satz_md_inline", "", 0);
            token.content = raw;
            token.meta = { kind: "comment" };
          }
          state.pos = pos + raw.length;
          return true;
        }
      }
      const tagM = /^<(?:\/[A-Za-z][A-Za-z0-9-]*\s*>|[A-Za-z][A-Za-z0-9-]*(?:\s+[^>\n]*)?\/?>)/.exec(rest);
      if (tagM) {
        const raw = tagM[0];
        if (!/^<[A-Za-z][A-Za-z0-9+.-]*:|^<[^\s@]+@[^\s@]+\./.test(raw)) {
          if (!silent) {
            const token = state.push("satz_md_inline", "", 0);
            token.content = raw;
            token.meta = { kind: "html" };
          }
          state.pos = pos + raw.length;
          return true;
        }
      }
    }

    // D. Inline `#tag` matching Python _INLINE_TAG_RE = (?<![\w/&])#([A-Za-z][A-Za-z0-9_-]{0,47})\b
    if (ch === 35 /* # */) {
      const prevChar = pos > 0 ? src[pos - 1] : "";
      if (!prevChar || !/[\w/&]/.test(prevChar)) {
        const rest = src.slice(pos, max);
        const m = PY_TAG_BODY_RE.exec(rest);
        if (m) {
          if (!silent) {
            const token = state.push("satz_tag", "", 0);
            token.meta = { label: m[1] };
            token.content = `#${m[1]}`;
          }
          state.pos = pos + m[0].length;
          return true;
        }
      }
    }

    return false;
  });

  // Override `text` termination characters cleanly? Note: markdown-it stops `text` at `[` and `<`,
  // and does NOT stop `text` at `#`! We must register `#` in `text` terminator or split `text` in core rule!
  // Splitting plain `text` tokens in a core rule guarantees `#` never gets swallowed inside a preceding text run!
  md.core.ruler.after("inline", "satz_split_hash_tags", (state) => {
    const splitInline = (tokens: Token[]): Token[] => {
      const out: Token[] = [];
      for (const tok of tokens) {
        if (tok.type === "text" && tok.content.includes("#")) {
          const text = tok.content;
          let lastIdx = 0;
          const tagScanRe = /(^|[^\w/&])#([A-Za-z][A-Za-z0-9_-]{0,47})\b/g;
          let m: RegExpExecArray | null;
          while ((m = tagScanRe.exec(text)) !== null) {
            const prefixLen = m[1].length;
            const hashOffset = m.index + prefixLen;
            // Ensure preceding char wasn't backslash
            if (hashOffset > 0 && text[hashOffset - 1] === "\\") continue;
            if (hashOffset > lastIdx) {
              const tBefore = new state.Token("text", "", 0);
              tBefore.content = text.slice(lastIdx, hashOffset);
              out.push(tBefore);
            }
            const tTag = new state.Token("satz_tag", "", 0);
            tTag.meta = { label: m[2] };
            tTag.content = `#${m[2]}`;
            out.push(tTag);
            lastIdx = hashOffset + 1 + m[2].length;
          }
          if (lastIdx === 0) {
            out.push(tok);
          } else if (lastIdx < text.length) {
            const tTail = new state.Token("text", "", 0);
            tTail.content = text.slice(lastIdx);
            out.push(tTail);
          }
        } else {
          out.push(tok);
        }
      }
      return out;
    };

    let inHeading = false;
    let linkDepth = 0;
    for (const tok of state.tokens) {
      if (tok.type === "heading_open") inHeading = true;
      else if (tok.type === "heading_close") inHeading = false;
      if (tok.type === "inline" && tok.children && tok.children.length > 0 && !inHeading) {
        // Only split tags outside active link tokens
        const rebuilt: Token[] = [];
        for (const chTok of tok.children) {
          if (chTok.type === "link_open") {
            linkDepth++;
            rebuilt.push(chTok);
          } else if (chTok.type === "link_close") {
            linkDepth = Math.max(0, linkDepth - 1);
            rebuilt.push(chTok);
          } else if (chTok.type === "text" && linkDepth === 0) {
            rebuilt.push(...splitInline([chTok]));
          } else if (chTok.type === "satz_tag" && (inHeading || linkDepth > 0)) {
            const plain = new state.Token("text", "", 0);
            plain.content = chTok.content || `#${String(chTok.meta?.label ?? "")}`;
            rebuilt.push(plain);
          } else {
            rebuilt.push(chTok);
          }
        }
        tok.children = rebuilt;
      } else if (tok.type === "inline" && tok.children && inHeading) {
        // Convert any satz_tag parsed directly inside headings back to literal text
        tok.children = tok.children.map((chTok) => {
          if (chTok.type !== "satz_tag") return chTok;
          const plain = new state.Token("text", "", 0);
          plain.content = chTok.content || `#${String(chTok.meta?.label ?? "")}`;
          return plain;
        });
      }
    }
  });

  return md;
}

const SHARED_TOKENIZER = createMarkdownTokenizer();

function escapeMarkToggleCleanly(marks: readonly Mark[], targetName: string): readonly Mark[] {
  return marks.filter((m) => m.type.name !== targetName);
}

function buildInlineContentFromTokens(
  children: Token[] | null,
  schema: Schema,
  rawReferences?: Record<string, { href: string; title?: string }>
): PMNode[] {
  if (!children || children.length === 0) return [];
  const nodes: PMNode[] = [];
  let activeMarks: readonly Mark[] = [];

  const pushText = (txt: string, marks: readonly Mark[]): void => {
    if (!txt) return;
    const last = nodes[nodes.length - 1];
    if (last && last.isText && Mark.sameSet(last.marks, marks)) {
      nodes[nodes.length - 1] = schema.text((last.text ?? "") + txt, marks);
    } else {
      nodes.push(schema.text(txt, marks));
    }
  };

  for (let i = 0; i < children.length; i++) {
    const tok = children[i];
    switch (tok.type) {
      case "text":
        pushText(tok.content, activeMarks);
        break;
      case "softbreak":
        pushText("\n", activeMarks);
        break;
      case "hardbreak": {
        nodes.push(schema.nodes.hardBreak.create({ breakStyle: "spaces" }, null, activeMarks));
        break;
      }
      case "code_inline": {
        const fenceLen = tok.markup ? tok.markup.length : 1;
        const codeMark = schema.marks.code.create({ fenceLen });
        pushText(tok.content, codeMark.addToSet(activeMarks));
        break;
      }
      case "em_open": {
        const marker = tok.markup === "_" ? "_" : "*";
        const mark = schema.marks.italic.create({ marker });
        activeMarks = mark.addToSet(activeMarks);
        break;
      }
      case "em_close":
        activeMarks = escapeMarkToggleCleanly(activeMarks, "italic");
        break;
      case "strong_open": {
        const marker = tok.markup === "__" ? "__" : "**";
        const mark = schema.marks.bold.create({ marker });
        activeMarks = mark.addToSet(activeMarks);
        break;
      }
      case "strong_close":
        activeMarks = escapeMarkToggleCleanly(activeMarks, "bold");
        break;
      case "s_open": {
        const mark = schema.marks.strike.create();
        activeMarks = mark.addToSet(activeMarks);
        break;
      }
      case "s_close":
        activeMarks = escapeMarkToggleCleanly(activeMarks, "strike");
        break;
      case "link_open": {
        const href = tok.attrGet("href") ?? "";
        const title = tok.attrGet("title") ?? null;
        if (!isAllowedLinkHref(href)) {
          // Unsafe link scheme rendered harmlessly as plain text
          const closeIdx = children.findIndex((t, idx) => idx > i && t.type === "link_close");
          if (closeIdx > i) {
            const innerText = children
              .slice(i + 1, closeIdx)
              .map((t) => t.content || "")
              .join("");
            pushText(`[${innerText}](${href})`, activeMarks);
            i = closeIdx;
          }
          break;
        }
        const linkStyle = tok.markup === "autolink" ? "autolink" : "inline";
        const mark = schema.marks.link.create({
          href,
          title: title || null,
          linkStyle,
        });
        activeMarks = mark.addToSet(activeMarks);
        break;
      }
      case "link_close":
        activeMarks = escapeMarkToggleCleanly(activeMarks, "link");
        break;
      case "image": {
        const src = tok.attrGet("src") ?? "";
        const title = tok.attrGet("title") ?? null;
        const alt = tok.children?.map((c) => c.content).join("") ?? tok.content ?? "";
        const info = inspectRemoteImageUrl(src);
        if (info.safe) {
          nodes.push(
            schema.nodes.remote_image.create(
              { src, alt, title, host: info.host },
              null,
              activeMarks
            )
          );
        } else {
          nodes.push(
            schema.nodes.md_inline.create(
              { raw: `![${alt}](${src})`, kind: "image" },
              null,
              activeMarks
            )
          );
        }
        break;
      }
      case "satz_wikilink": {
        nodes.push(
          schema.nodes.wikilink.create(
            {
              target: String(tok.meta?.target ?? ""),
              alias: tok.meta?.alias ?? null,
            },
            null,
            activeMarks
          )
        );
        break;
      }
      case "satz_tag": {
        nodes.push(
          schema.nodes.tag.create(
            { label: String(tok.meta?.label ?? "") },
            null,
            activeMarks
          )
        );
        break;
      }
      case "satz_md_inline":
      case "html_inline": {
        nodes.push(
          schema.nodes.md_inline.create(
            {
              raw: tok.content ?? "",
              kind: String(tok.meta?.kind ?? "html"),
            },
            null,
            activeMarks
          )
        );
        break;
      }
      default: {
        if (tok.content) pushText(tok.content, activeMarks);
        break;
      }
    }
  }
  void rawReferences;
  return nodes;
}

function trimTrailingBlankLinesFromRange(lines: string[], startLine: number, endLine: number): number {
  let e = endLine;
  while (e > startLine && lines[e - 1] !== undefined && lines[e - 1].trim() === "") {
    e -= 1;
  }
  return Math.max(startLine + 1, e);
}

function sliceLines(rawSource: string, idx: LineIndex, startLine: number, endLine: number): { start: number; end: number; text: string } {
  const safeStart = Math.max(0, Math.min(startLine, idx.lines.length - 1));
  const safeEnd = Math.max(safeStart + 1, Math.min(endLine, idx.lines.length));
  const start = idx.lineStarts[safeStart] ?? 0;
  const end = idx.lineEndsNoEol[safeEnd - 1] ?? rawSource.length;
  return { start, end, text: rawSource.slice(start, end) };
}

function refineHardBreakStyles(inlineParentNodes: PMNode[], rawSlice: string): PMNode[] {
  // Detect backslash vs trailing-two-spaces hard breaks from raw line endings in block
  const hasBackslashBreak = /\\\r?\n/.test(rawSlice);
  const hasSpaceBreak = / {2,}\r?\n/.test(rawSlice);
  if (!hasBackslashBreak || hasSpaceBreak) return inlineParentNodes;
  return inlineParentNodes.map((n) =>
    n.type.name === "hardBreak" ? n.type.create({ ...n.attrs, breakStyle: "backslash" }, null, n.marks) : n
  );
}

interface ParsedBlockItem {
  node: PMNode;
  startLine: number;
  endLine: number;
}

function extractMatchingCloseIndex(tokens: Token[], openIndex: number, openType: string, closeType: string): number {
  let depth = 0;
  for (let i = openIndex; i < tokens.length; i++) {
    if (tokens[i].type === openType) depth++;
    else if (tokens[i].type === closeType) {
      depth--;
      if (depth === 0) return i;
    }
  }
  return tokens.length - 1;
}

function parseBulletOrTaskList(
  tokens: Token[],
  openIdx: number,
  closeIdx: number,
  schema: Schema,
  rawSource: string,
  idx: LineIndex
): PMNode {
  const openTok = tokens[openIdx];
  const bulletMarker = (openTok.markup === "*" || openTok.markup === "+") ? openTok.markup : "-";
  const itemGroups: Array<{ openTok: Token; inner: Token[]; tight: boolean; checkChar: string | null }> = [];

  let i = openIdx + 1;
  let allTasks = true;
  let anyTask = false;
  let tightList = true;

  while (i < closeIdx) {
    if (tokens[i].type !== "list_item_open") {
      i++;
      continue;
    }
    const itemClose = extractMatchingCloseIndex(tokens, i, "list_item_open", "list_item_close");
    const inner = tokens.slice(i + 1, itemClose);
    let checkChar: string | null = null;
    // Detect loose item: first paragraph_open not hidden OR multiple blocks separated by blank lines
    for (const t of inner) {
      if (t.type === "paragraph_open" && t.hidden === false) {
        tightList = false;
      }
    }
    if (inner.length >= 2 && inner[0].type === "paragraph_open" && inner[1].type === "inline") {
      const firstInline = inner[1];
      const mTask = /^\[([ xX])\](?:\s+(.*))?$/.exec(firstInline.content);
      if (mTask) {
        anyTask = true;
        checkChar = mTask[1];
        // Clone children and strip `[ ] ` / `[x] ` prefix from leading text token
        if (firstInline.children && firstInline.children.length > 0 && firstInline.children[0].type === "text") {
          const origTxt = firstInline.children[0].content;
          const stripped = origTxt.replace(/^\[([ xX])\](?:\s+)?/, "");
          const clonedKids = firstInline.children.map((c, ci) =>
            ci === 0 ? Object.assign(Object.create(Object.getPrototypeOf(c)), c, { content: stripped }) : c
          );
          inner[1] = Object.assign(Object.create(Object.getPrototypeOf(firstInline)), firstInline, {
            children: clonedKids.filter((c, ci) => ci > 0 || c.content.length > 0),
          });
        }
      } else {
        allTasks = false;
      }
    } else {
      allTasks = false;
    }
    itemGroups.push({ openTok: tokens[i], inner, tight: tightList, checkChar });
    i = itemClose + 1;
  }

  const isTaskList = anyTask && allTasks && itemGroups.length > 0;
  const listItems: PMNode[] = [];
  for (const grp of itemGroups) {
    const blocks = parseTokenSliceToBlocks(grp.inner, schema, rawSource, idx);
    const nonEmptyBlocks = blocks.length > 0 ? blocks : [schema.nodes.paragraph.create()];
    // TaskItem/ListItem expect paragraph as first block
    const normalizedBlocks =
      nonEmptyBlocks[0].type.name === "paragraph"
        ? nonEmptyBlocks
        : [schema.nodes.paragraph.create(), ...nonEmptyBlocks];
    if (isTaskList) {
      const ch = grp.checkChar ?? " ";
      listItems.push(
        schema.nodes.taskItem.create(
          { checked: ch === "x" || ch === "X", checkChar: ch },
          normalizedBlocks
        )
      );
    } else {
      listItems.push(schema.nodes.listItem.create(null, normalizedBlocks));
    }
  }

  if (isTaskList) {
    return schema.nodes.taskList.create({ bulletMarker, tight: tightList }, listItems);
  }
  return schema.nodes.bulletList.create({ bulletMarker, tight: tightList }, listItems);
}

function parseOrderedList(
  tokens: Token[],
  openIdx: number,
  closeIdx: number,
  schema: Schema,
  rawSource: string,
  idx: LineIndex
): PMNode {
  const openTok = tokens[openIdx];
  const delim = openTok.markup === ")" ? ")" : ".";
  const startAttr = openTok.attrGet("start");
  const start = startAttr ? Math.max(1, parseInt(startAttr, 10) || 1) : 1;
  const items: PMNode[] = [];
  let tightList = true;
  let i = openIdx + 1;
  while (i < closeIdx) {
    if (tokens[i].type !== "list_item_open") {
      i++;
      continue;
    }
    const itemClose = extractMatchingCloseIndex(tokens, i, "list_item_open", "list_item_close");
    const inner = tokens.slice(i + 1, itemClose);
    for (const t of inner) {
      if (t.type === "paragraph_open" && t.hidden === false) {
        tightList = false;
      }
    }
    const blocks = parseTokenSliceToBlocks(inner, schema, rawSource, idx);
    const nonEmpty = blocks.length > 0 ? blocks : [schema.nodes.paragraph.create()];
    const normalized =
      nonEmpty[0].type.name === "paragraph" ? nonEmpty : [schema.nodes.paragraph.create(), ...nonEmpty];
    items.push(schema.nodes.listItem.create(null, normalized));
    i = itemClose + 1;
  }
  return schema.nodes.orderedList.create({ start, orderedDelim: delim, tight: tightList }, items);
}

function parseTable(tokens: Token[], openIdx: number, closeIdx: number, schema: Schema): PMNode {
  const rows: PMNode[] = [];
  let i = openIdx + 1;
  while (i < closeIdx) {
    if (tokens[i].type === "tr_open") {
      const trClose = extractMatchingCloseIndex(tokens, i, "tr_open", "tr_close");
      const cells: PMNode[] = [];
      let j = i + 1;
      while (j < trClose) {
        const cellTok = tokens[j];
        if (cellTok.type === "th_open" || cellTok.type === "td_open") {
          const closeName = cellTok.type === "th_open" ? "th_close" : "td_close";
          const cClose = extractMatchingCloseIndex(tokens, j, cellTok.type, closeName);
          const styleStr = cellTok.attrGet("style") ?? "";
          let align: "left" | "center" | "right" | null = null;
          if (/text-align:\s*left/i.test(styleStr)) align = "left";
          else if (/text-align:\s*center/i.test(styleStr)) align = "center";
          else if (/text-align:\s*right/i.test(styleStr)) align = "right";

          const inlineTok = tokens.slice(j + 1, cClose).find((t) => t.type === "inline") ?? null;
          const inlineNodes = inlineTok ? buildInlineContentFromTokens(inlineTok.children, schema) : [];
          const cellPara = schema.nodes.paragraph.create(null, inlineNodes);
          const cellType = cellTok.type === "th_open" ? schema.nodes.tableHeader : schema.nodes.tableCell;
          cells.push(cellType.create({ align }, [cellPara]));
          j = cClose + 1;
          continue;
        }
        j++;
      }
      if (cells.length > 0) {
        rows.push(schema.nodes.tableRow.create(null, cells));
      }
      i = trClose + 1;
      continue;
    }
    i++;
  }
  return schema.nodes.table.create(null, rows);
}

function parseTokenSliceToBlocks(
  tokens: Token[],
  schema: Schema,
  rawSource: string,
  idx: LineIndex
): PMNode[] {
  const blocks: PMNode[] = [];
  for (let i = 0; i < tokens.length; i++) {
    const tok = tokens[i];
    if (tok.type === "paragraph_open") {
      const inlineTok = tokens[i + 1];
      const map = tok.map ?? inlineTok?.map;
      const sliceText = map ? sliceLines(rawSource, idx, map[0], map[1]).text : "";
      const inlineNodes = refineHardBreakStyles(
        buildInlineContentFromTokens(inlineTok?.children ?? null, schema),
        sliceText
      );
      blocks.push(schema.nodes.paragraph.create(null, inlineNodes));
      i += 2;
      continue;
    }
    if (tok.type === "heading_open") {
      const inlineTok = tokens[i + 1];
      const level = Math.min(6, Math.max(1, parseInt(tok.tag.slice(1) || "1", 10)));
      const isSetext = tok.markup === "=" || tok.markup === "-";
      let setextLen: number | null = null;
      if (isSetext && tok.map && tok.map[1] > tok.map[0]) {
        const underlineLine = idx.lines[tok.map[1] - 1] ?? "";
        setextLen = underlineLine.trim().length || 3;
      }
      const inlineNodes = buildInlineContentFromTokens(inlineTok?.children ?? null, schema);
      blocks.push(
        schema.nodes.heading.create(
          {
            level,
            headingStyle: isSetext ? "setext" : "atx",
            setextMarker: isSetext ? tok.markup : null,
            setextUnderlineLen: setextLen,
          },
          inlineNodes
        )
      );
      i += 2;
      continue;
    }
    if (tok.type === "blockquote_open") {
      const closeIdx = extractMatchingCloseIndex(tokens, i, "blockquote_open", "blockquote_close");
      const inner = parseTokenSliceToBlocks(tokens.slice(i + 1, closeIdx), schema, rawSource, idx);
      blocks.push(
        schema.nodes.blockquote.create(
          null,
          inner.length > 0 ? inner : [schema.nodes.paragraph.create()]
        )
      );
      i = closeIdx;
      continue;
    }
    if (tok.type === "bullet_list_open") {
      const closeIdx = extractMatchingCloseIndex(tokens, i, "bullet_list_open", "bullet_list_close");
      blocks.push(parseBulletOrTaskList(tokens, i, closeIdx, schema, rawSource, idx));
      i = closeIdx;
      continue;
    }
    if (tok.type === "ordered_list_open") {
      const closeIdx = extractMatchingCloseIndex(tokens, i, "ordered_list_open", "ordered_list_close");
      blocks.push(parseOrderedList(tokens, i, closeIdx, schema, rawSource, idx));
      i = closeIdx;
      continue;
    }
    if (tok.type === "fence") {
      const fenceMarkup = tok.markup || "```";
      const fenceChar = fenceMarkup.startsWith("~") ? "~" : "`";
      const fenceLen = Math.max(3, fenceMarkup.length);
      const info = String(tok.info ?? "").trim();
      const lang = info.split(/\s+/)[0] || null;
      const content = tok.content.endsWith("\n") ? tok.content.slice(0, -1) : tok.content;
      blocks.push(
        schema.nodes.codeBlock.create(
          { language: lang, fenceChar, fenceLen, info },
          content ? schema.text(content) : undefined
        )
      );
      continue;
    }
    if (tok.type === "code_block") {
      const content = tok.content.endsWith("\n") ? tok.content.slice(0, -1) : tok.content;
      blocks.push(
        schema.nodes.codeBlock.create(
          { language: null, fenceChar: "indent", fenceLen: 4, info: "" },
          content ? schema.text(content) : undefined
        )
      );
      continue;
    }
    if (tok.type === "hr") {
      const marker = tok.markup || "---";
      blocks.push(schema.nodes.horizontalRule.create({ hrMarker: marker }));
      continue;
    }
    if (tok.type === "table_open") {
      const closeIdx = extractMatchingCloseIndex(tokens, i, "table_open", "table_close");
      blocks.push(parseTable(tokens, i, closeIdx, schema));
      i = closeIdx;
      continue;
    }
    if (tok.type === "satz_md_block" || tok.type === "html_block") {
      const raw = tok.map
        ? sliceLines(rawSource, idx, tok.map[0], trimTrailingBlankLinesFromRange(idx.lines, tok.map[0], tok.map[1])).text
        : tok.content;
      blocks.push(
        schema.nodes.md_block.create({
          raw,
          kind: String(tok.meta?.kind ?? "html"),
        })
      );
      continue;
    }
  }
  return blocks;
}

export function parseNoteMarkdown(md: string, schemaArg?: Schema): ParseNoteMarkdownResult {
  const schema = schemaArg ?? getNoteEditorSchema();
  const originalSource = String(md ?? "");
  const eol: "\r\n" | "\n" = originalSource.includes("\r\n") ? "\r\n" : "\n";
  const lineIndex = buildLineIndex(originalSource);
  const env: { references?: Record<string, { href: string; title?: string }> } = {};
  const tokens = SHARED_TOKENIZER.parse(originalSource, env);

  const topItems: ParsedBlockItem[] = [];
  let i = 0;
  while (i < tokens.length) {
    const tok = tokens[i];
    if (tok.type === "paragraph_open") {
      const map = tok.map ?? tokens[i + 1]?.map ?? [0, 1];
      const endLine = trimTrailingBlankLinesFromRange(lineIndex.lines, map[0], map[1]);
      const built = parseTokenSliceToBlocks(tokens.slice(i, i + 3), schema, originalSource, lineIndex);
      if (built[0]) topItems.push({ node: built[0], startLine: map[0], endLine });
      i += 3;
      continue;
    }
    if (tok.type === "heading_open") {
      const map = tok.map ?? tokens[i + 1]?.map ?? [0, 1];
      const endLine = trimTrailingBlankLinesFromRange(lineIndex.lines, map[0], map[1]);
      const built = parseTokenSliceToBlocks(tokens.slice(i, i + 3), schema, originalSource, lineIndex);
      if (built[0]) topItems.push({ node: built[0], startLine: map[0], endLine });
      i += 3;
      continue;
    }
    if (
      tok.type === "blockquote_open" ||
      tok.type === "bullet_list_open" ||
      tok.type === "ordered_list_open" ||
      tok.type === "table_open"
    ) {
      const closeType = tok.type.replace(/_open$/, "_close");
      const closeIdx = extractMatchingCloseIndex(tokens, i, tok.type, closeType);
      const map = tok.map ?? [0, lineIndex.lines.length];
      const endLine = trimTrailingBlankLinesFromRange(lineIndex.lines, map[0], map[1]);
      const built = parseTokenSliceToBlocks(tokens.slice(i, closeIdx + 1), schema, originalSource, lineIndex);
      if (built[0]) topItems.push({ node: built[0], startLine: map[0], endLine });
      i = closeIdx + 1;
      continue;
    }
    if (tok.type === "fence" || tok.type === "code_block" || tok.type === "hr" || tok.type === "satz_md_block" || tok.type === "html_block") {
      const map = tok.map ?? [0, 1];
      const endLine = tok.type === "fence" ? map[1] : trimTrailingBlankLinesFromRange(lineIndex.lines, map[0], map[1]);
      const built = parseTokenSliceToBlocks([tok], schema, originalSource, lineIndex);
      if (built[0]) topItems.push({ node: built[0], startLine: map[0], endLine });
      i += 1;
      continue;
    }
    i += 1;
  }

  // Recover any uncovered non-blank top-level line ranges (e.g. `[ref]: url` link reference definitions)
  const sorted = [...topItems].sort((a, b) => a.startLine - b.startLine);
  const allItems: ParsedBlockItem[] = [];
  let cursorLine = 0;

  const emitUncovered = (fromLine: number, toLine: number): void => {
    let segStart: number | null = null;
    for (let l = fromLine; l < toLine; l++) {
      const isBlank = lineIndex.lines[l] === undefined || lineIndex.lines[l].trim() === "";
      if (!isBlank && segStart === null) {
        segStart = l;
      } else if (isBlank && segStart !== null) {
        const rawSeg = sliceLines(originalSource, lineIndex, segStart, l).text;
        const kind = /^ {0,3}\[[^\]]+\]:/.test(rawSeg.trimStart()) ? "linkref" : "markdown";
        allItems.push({
          node: schema.nodes.md_block.create({ raw: rawSeg, kind }),
          startLine: segStart,
          endLine: l,
        });
        segStart = null;
      }
    }
    if (segStart !== null) {
      const rawSeg = sliceLines(originalSource, lineIndex, segStart, toLine).text;
      const kind = /^ {0,3}\[[^\]]+\]:/.test(rawSeg.trimStart()) ? "linkref" : "markdown";
      allItems.push({
        node: schema.nodes.md_block.create({ raw: rawSeg, kind }),
        startLine: segStart,
        endLine: toLine,
      });
    }
  };

  for (const item of sorted) {
    if (item.startLine > cursorLine) {
      emitUncovered(cursorLine, item.startLine);
    }
    allItems.push(item);
    cursorLine = Math.max(cursorLine, item.endLine);
  }
  if (cursorLine < lineIndex.lines.length) {
    emitUncovered(cursorLine, lineIndex.lines.length);
  }

  const finalNodes: PMNode[] = [];
  const metaBlocks: BlockSourceSlice[] = [];
  if (allItems.length === 0) {
    finalNodes.push(schema.nodes.paragraph.create());
  } else {
    for (let bi = 0; bi < allItems.length; bi++) {
      const item = allItems[bi];
      const sl = sliceLines(originalSource, lineIndex, item.startLine, item.endLine);
      const structHash = computeNodeStructuralHash(item.node);
      const stamped = item.node.type.create(
        {
          ...item.node.attrs,
          srcStart: sl.start,
          srcEnd: sl.end,
          srcHash: structHash,
          origIdx: bi,
        },
        item.node.content,
        item.node.marks
      );
      finalNodes.push(stamped);
      metaBlocks.push({ start: sl.start, end: sl.end, hash: structHash });
    }
  }

  const doc = schema.nodes.doc.create(null, finalNodes);
  const meta: DocSourceMeta = {
    originalSource,
    eol,
    docHash: computeDocHash(doc),
    blocks: metaBlocks,
  };
  return {
    doc,
    meta,
    hasMdBlocks: hasMdBlocks(doc),
  };
}

/**
 * Context-aware minimal Markdown text escaper:
 * - Escapes line-start block triggers (`# `, `- `, `* `, `+ `, `1. `, `> `, triple fence) only at start of line
 * - Escapes `*` / `_` / `` ` `` / `~~` ambiguity
 * - Escapes `[` when followed by `[` or when matching link syntax `](`
 * - Escapes unescaped `#tag` prose patterns in plain text so they never silently turn into real `#tag` atoms
 * - Escapes `|` inside GFM table cells
 */
function escapeMinimalText(
  text: string,
  opts: { atLineStart: boolean; inHeading: boolean; inTableCell: boolean; inAutolink: boolean }
): string {
  if (!text) return "";
  if (opts.inAutolink) return text;
  let out = text;
  // Escape existing backslashes before ASCII punctuation so literal `\x` doesn't vanish
  out = out.replace(/\\(?=[!"#$%&'()*+,\-./:;<=>?@[\\\]^_`{|}~])/g, "\\\\");
  if (opts.atLineStart) {
    out = out.replace(LINE_START_TRIGGER_RE, (full, indent: string, hashes?: string, bullet?: string, digits?: string, delim?: string, quote?: string, fence?: string) => {
      if (hashes) return `${indent}\\${hashes}`;
      if (bullet) return `${indent}\\${bullet}`;
      if (digits && delim) return `${indent}${digits}\\${delim}`;
      if (quote) return `${indent}\\${quote}`;
      if (fence) return `${indent}\\${fence}`;
      return full;
    });
  }
  out = out.replace(/([*_`])/g, "\\$1");
  out = out.replace(/~~/g, "\\~~");
  out = out.replace(/\[\[/g, "\\[[");
  out = out.replace(/\[(?=[^\]]*\]\()/g, "\\[");
  if (!opts.inHeading) {
    out = out.replace(PROSE_ESCAPABLE_TAG_RE, (_m, pfx: string, name: string) => `${pfx}\\#${name}`);
  }
  if (opts.inTableCell) {
    out = out.replace(/\|/g, "\\|");
  }
  return out;
}

function serializeTableCellInline(cell: PMNode): string {
  // Each cell contains one inline paragraph
  const pieces: string[] = [];
  const serializer = createNodeMarkdownSerializer("\n", true);
  for (let i = 0; i < cell.childCount; i++) {
    const child = cell.child(i);
    if (child.type.name === "paragraph") {
      pieces.push(serializer.serialize(child.type.create(null, child.content)).replace(/\r?\n/g, " "));
    }
  }
  return pieces.join(" ").trim();
}

function createNodeMarkdownSerializer(eol: "\r\n" | "\n", inTableCell = false): MarkdownSerializer {
  let headingDepth = 0;
  let tableCellDepth = inTableCell ? 1 : 0;

  return new MarkdownSerializer(
    {
      paragraph(state, node) {
        state.renderInline(node);
        state.closeBlock(node);
      },
      heading(state, node) {
        headingDepth++;
        const level = Number(node.attrs.level || 1);
        if (node.attrs.headingStyle === "setext" && (level === 1 || level === 2)) {
          const ch = level === 1 ? "=" : "-";
          const uLen = Math.max(3, Number(node.attrs.setextUnderlineLen || 3));
          state.renderInline(node);
          state.ensureNewLine();
          state.write(ch.repeat(uLen));
          state.closeBlock(node);
        } else {
          state.write("#".repeat(level) + " ");
          state.renderInline(node, false);
          state.closeBlock(node);
        }
        headingDepth--;
      },
      blockquote(state, node) {
        state.wrapBlock("> ", null, node, () => state.renderContent(node));
      },
      codeBlock(state, node) {
        const fenceChar = String(node.attrs.fenceChar || "`");
        if (fenceChar === "indent") {
          const raw = node.textContent;
          const lines = raw.split(/\r?\n/).map((l) => `    ${l}`);
          state.write(lines.join(eol));
          state.closeBlock(node);
          return;
        }
        const fChar = fenceChar === "~" ? "~" : "`";
        const fLen = Math.max(3, Number(node.attrs.fenceLen || 3));
        const info = String(node.attrs.info || node.attrs.language || "");
        const backtickMatch = node.textContent.match(new RegExp(`${fChar}+`, "g"));
        const needed = backtickMatch ? Math.max(fLen, ...backtickMatch.map((s) => s.length + 1)) : fLen;
        const fence = fChar.repeat(needed);
        state.write(fence + info + eol);
        state.text(node.textContent, false);
        state.ensureNewLine();
        state.write(fence);
        state.closeBlock(node);
      },
      bulletList(state, node) {
        const marker = String(node.attrs.bulletMarker || "-");
        const tight = node.attrs.tight !== false;
        state.renderList(node, "  ", () => `${marker} `);
        void tight;
      },
      orderedList(state, node) {
        const start = Number(node.attrs.start || 1);
        const delim = node.attrs.orderedDelim === ")" ? ")" : ".";
        const maxW = String(start + node.childCount - 1).length;
        const space = " ".repeat(maxW + 2);
        state.renderList(node, space, (idx) => {
          const nStr = String(start + idx);
          return " ".repeat(Math.max(0, maxW - nStr.length)) + nStr + delim + " ";
        });
      },
      listItem(state, node) {
        state.renderContent(node);
      },
      taskList(state, node) {
        const marker = String(node.attrs.bulletMarker || "-");
        state.renderList(node, "  ", (idx) => {
          const child = node.child(idx);
          const ch = child.attrs.checkChar === "X"
            ? "X"
            : child.attrs.checked
              ? "x"
              : " ";
          return `${marker} [${ch}] `;
        });
      },
      taskItem(state, node) {
        state.renderContent(node);
      },
      horizontalRule(state, node) {
        state.write(String(node.attrs.hrMarker || "---"));
        state.closeBlock(node);
      },
      table(state, node) {
        tableCellDepth++;
        const rows: PMNode[] = [];
        for (let r = 0; r < node.childCount; r++) {
          rows.push(node.child(r));
        }
        if (rows.length > 0) {
          const hdrRow = rows[0];
          const colCount = hdrRow.childCount;
          const aligns: Array<string | null> = [];
          const hdrCells: string[] = [];
          for (let c = 0; c < colCount; c++) {
            const cell = hdrRow.child(c);
            aligns.push((cell.attrs.align as string | null) ?? null);
            hdrCells.push(serializeTableCellInline(cell));
          }
          state.write(`| ${hdrCells.join(" | ")} |${eol}`);
          const sepCells = aligns.map((a) =>
            a === "left" ? ":---" : a === "center" ? ":---:" : a === "right" ? "---:" : "---"
          );
          state.write(`| ${sepCells.join(" | ")} |`);
          for (let r = 1; r < rows.length; r++) {
            const rNode = rows[r];
            const vals: string[] = [];
            for (let c = 0; c < colCount; c++) {
              vals.push(c < rNode.childCount ? serializeTableCellInline(rNode.child(c)) : "");
            }
            state.write(`${eol}| ${vals.join(" | ")} |`);
          }
        }
        tableCellDepth--;
        state.closeBlock(node);
      },
      tableRow() {},
      tableHeader() {},
      tableCell() {},
      md_block(state, node) {
        state.text(String(node.attrs.raw || ""), false);
        state.closeBlock(node);
      },
      md_inline(state, node) {
        state.text(String(node.attrs.raw || ""), false);
      },
      wikilink(state, node) {
        const target = String(node.attrs.target || "");
        const alias = node.attrs.alias !== null && node.attrs.alias !== undefined ? String(node.attrs.alias) : null;
        state.text(alias !== null ? `[[${target}|${alias}]]` : `[[${target}]]`, false);
      },
      tag(state, node) {
        state.text(`#${String(node.attrs.label || "")}`, false);
      },
      remote_image(state, node) {
        if (node.attrs.rawMarkdown) {
          state.text(String(node.attrs.rawMarkdown), false);
          return;
        }
        const alt = String(node.attrs.alt || "").replace(/\]/g, "\\]");
        const src = String(node.attrs.src || "").replace(/([()])/g, "\\$1");
        const title = node.attrs.title ? ` "${String(node.attrs.title).replace(/"/g, '\\"')}"` : "";
        state.text(`![${alt}](${src}${title})`, false);
      },
      hardBreak(state, node, parent, index) {
        for (let i = index + 1; i < parent.childCount; i++) {
          if (parent.child(i).type !== node.type) {
            state.write(node.attrs.breakStyle === "backslash" ? `\\${eol}` : `  ${eol}`);
            return;
          }
        }
      },
      text(state, node, _parent, index) {
        const txt = node.text ?? "";
        const inAutolink = Boolean((state as unknown as { inAutolink?: boolean }).inAutolink);
        const escaped = escapeMinimalText(txt, {
          atLineStart: index === 0,
          inHeading: headingDepth > 0,
          inTableCell: tableCellDepth > 0,
          inAutolink,
        });
        state.text(escaped, false);
      },
    },
    {
      italic: {
        open: (_s, mark) => (mark.attrs.marker === "_" ? "_" : "*"),
        close: (_s, mark) => (mark.attrs.marker === "_" ? "_" : "*"),
        mixable: true,
        expelEnclosingWhitespace: true,
      },
      bold: {
        open: (_s, mark) => (mark.attrs.marker === "__" ? "__" : "**"),
        close: (_s, mark) => (mark.attrs.marker === "__" ? "__" : "**"),
        mixable: true,
        expelEnclosingWhitespace: true,
      },
      strike: {
        open: "~~",
        close: "~~",
        mixable: true,
        expelEnclosingWhitespace: true,
      },
      code: {
        open(_s, _mark, parent, index) {
          return backtickFenceFor(parent.child(index), parent, index, -1, _mark);
        },
        close(_s, _mark, parent, index) {
          return backtickFenceFor(parent.child(index - 1), parent, index - 1, 1, _mark);
        },
        escape: false,
      },
      link: {
        open(state: MarkdownSerializerState, mark: Mark, parent: PMNode, index: number) {
          const isAuto =
            mark.attrs.linkStyle === "autolink" &&
            parent.child(index).isText &&
            parent.child(index).text === mark.attrs.href;
          (state as unknown as { inAutolink?: boolean }).inAutolink = isAuto;
          return isAuto ? "<" : "[";
        },
        close(state: MarkdownSerializerState, mark: Mark) {
          const wasAuto = Boolean((state as unknown as { inAutolink?: boolean }).inAutolink);
          (state as unknown as { inAutolink?: boolean }).inAutolink = false;
          if (wasAuto) return ">";
          const href = String(mark.attrs.href || "").replace(/([()])/g, "\\$1");
          const title = mark.attrs.title ? ` "${String(mark.attrs.title).replace(/"/g, '\\"')}"` : "";
          return `](${href}${title})`;
        },
        mixable: true,
      },
    },
    { hardBreakNodeName: "hardBreak", strict: true }
  );
}

function backtickFenceFor(node: PMNode | null | undefined, parent: PMNode, index: number, side: number, mark: Mark): string {
  // Compute combined adjacent text sharing code mark
  let txt = "";
  let i = index;
  while (i >= 0 && i < parent.childCount && mark.isInSet(parent.child(i).marks)) {
    const ch = parent.child(i);
    if (ch.isText) txt = side < 0 ? (ch.text ?? "") + txt : txt + (ch.text ?? "");
    i += side < 0 ? 1 : -1;
    if (i < 0 || i >= parent.childCount) break;
  }
  if (!txt && node?.isText) txt = node.text ?? "";
  let len = Math.max(1, Number(mark.attrs.fenceLen || 1));
  while (txt.includes("`".repeat(len))) len++;
  const fence = "`".repeat(len);
  const needsPad = /^`|`$/.test(txt) || (len > 1 && (/^ /.test(txt) && / $/.test(txt) && txt.trim().length > 0));
  if (side < 0) return fence + (needsPad ? " " : "");
  return (needsPad ? " " : "") + fence;
}

function serializeTopLevelBlock(node: PMNode, eol: "\r\n" | "\n"): string {
  const s = createNodeMarkdownSerializer(eol);
  const wrapDoc = node.type.schema.nodes.doc.create(null, [node]);
  let serialized = s.serialize(wrapDoc, { tightLists: true });
  if (eol === "\r\n") {
    serialized = serialized.replace(/\r?\n/g, "\r\n");
  }
  return serialized;
}

export function serializeNoteDoc(doc: PMNode, meta?: DocSourceMeta | null): string {
  const eol: "\r\n" | "\n" = meta?.eol ?? "\n";
  if (meta && computeDocHash(doc) === meta.docHash) {
    return meta.originalSource;
  }

  const orig = meta?.originalSource ?? "";
  const origBlocks = meta?.blocks ?? [];
  const usedOrig = new Set<number>();

  interface EmittedBlock {
    text: string;
    origIdx: number | null;
    srcStart: number | null;
    srcEnd: number | null;
    isSplitReplica: boolean;
  }

  const emitted: EmittedBlock[] = [];
  for (let i = 0; i < doc.childCount; i++) {
    const child = doc.child(i);
    const rawOrigIdx = typeof child.attrs.origIdx === "number" ? child.attrs.origIdx : null;
    const isReplica = rawOrigIdx !== null && usedOrig.has(rawOrigIdx);
    if (rawOrigIdx !== null && !isReplica) {
      usedOrig.add(rawOrigIdx);
    }

    const srcStart = typeof child.attrs.srcStart === "number" ? child.attrs.srcStart : null;
    const srcEnd = typeof child.attrs.srcEnd === "number" ? child.attrs.srcEnd : null;
    const srcHash = typeof child.attrs.srcHash === "string" ? child.attrs.srcHash : null;

    const unchanged =
      meta !== null &&
      meta !== undefined &&
      !isReplica &&
      srcStart !== null &&
      srcEnd !== null &&
      srcHash !== null &&
      srcStart >= 0 &&
      srcEnd <= orig.length &&
      srcStart <= srcEnd &&
      computeNodeStructuralHash(child) === srcHash;

    emitted.push({
      text: unchanged ? orig.slice(srcStart, srcEnd) : serializeTopLevelBlock(child, eol),
      origIdx: isReplica ? null : rawOrigIdx,
      srcStart: isReplica ? null : srcStart,
      srcEnd: isReplica ? null : srcEnd,
      isSplitReplica: isReplica,
    });
  }

  if (emitted.length === 0) return "";
  if (emitted.length === 1 && meta && meta.blocks.length === 0 && emitted[0].text === "" && orig.trim() === "") {
    return orig;
  }

  const parts: string[] = [];
  const first = emitted[0];
  if (meta && first.origIdx === 0 && first.srcStart !== null && first.srcStart > 0) {
    parts.push(orig.slice(0, first.srcStart));
  }
  parts.push(first.text);

  for (let i = 1; i < emitted.length; i++) {
    const prev = emitted[i - 1];
    const curr = emitted[i];
    if (
      meta &&
      prev.origIdx !== null &&
      curr.origIdx !== null &&
      curr.origIdx === prev.origIdx + 1 &&
      prev.srcEnd !== null &&
      curr.srcStart !== null &&
      prev.srcEnd <= curr.srcStart
    ) {
      parts.push(orig.slice(prev.srcEnd, curr.srcStart));
    } else {
      parts.push(`${eol}${eol}`);
    }
    parts.push(curr.text);
  }

  const last = emitted[emitted.length - 1];
  if (meta && origBlocks.length > 0 && last.origIdx === origBlocks.length - 1 && last.srcEnd !== null && last.srcEnd < orig.length) {
    parts.push(orig.slice(last.srcEnd));
  }

  return parts.join("");
}

export function isRoundTripIdentical(md: string, schemaArg?: Schema): boolean {
  const { doc, meta } = parseNoteMarkdown(md, schemaArg);
  return serializeNoteDoc(doc, meta) === md;
}

export function insertMarkdownSnippet(state: EditorState, md: string): Transaction {
  const parsed = parseNoteMarkdown(md, state.schema);
  const tr = state.tr;
  const { from, to } = state.selection;
  if (parsed.doc.childCount === 1 && parsed.doc.firstChild?.type.name === "paragraph") {
    const content = parsed.doc.firstChild.content;
    return tr.replaceWith(from, to, content);
  }
  return tr.replaceWith(from, to, parsed.doc.content);
}

export function hasMdBlocks(doc: PMNode): boolean {
  let found = false;
  doc.descendants((node) => {
    if (found) return false;
    if (node.type.name === "md_block" || node.type.name === "md_inline") {
      found = true;
      return false;
    }
    return true;
  });
  return found;
}

/**
 * Extracts inline tags and wikilinks from a ProseMirror document, matching Python semantics:
 * - Tags lowercased and deduplicated preserving appearance order
 * - Wikilinks deduplicated case-insensitively preserving appearance order (`[[Target|Alias]]` -> `Target`)
 */
export function extractTagsAndWikiLinksFromDoc(doc: PMNode): { tags: string[]; wikiLinks: string[] } {
  const tags: string[] = [];
  const seenTags = new Set<string>();
  const wikiLinks: string[] = [];
  const seenLinks = new Set<string>();

  doc.descendants((node) => {
    if (node.type.name === "tag") {
      const clean = String(node.attrs.label || "").trim().toLowerCase();
      if (clean && !seenTags.has(clean)) {
        seenTags.add(clean);
        tags.push(clean);
      }
    } else if (node.type.name === "wikilink") {
      const target = String(node.attrs.target || "").trim().slice(0, 160);
      const lower = target.toLowerCase();
      if (target && !seenLinks.has(lower)) {
        seenLinks.add(lower);
        wikiLinks.push(target);
      }
    }
    return true;
  });
  return { tags, wikiLinks };
}

export function looksLikeMarkdown(raw: string): boolean {
  const txt = String(raw ?? "").replace(/\r\n/g, "\n").trim();
  if (!txt) return false;
  const lines = txt.split("\n");
  if (/^(?:#{1,6}\s|[-*+]\s|\d+[.)]\s|>\s|```|~~~|---\s*$|-\s\[[ xX]\]\s)/.test(lines[0])) {
    return true;
  }
  // GFM table anywhere in pasted snippet
  for (let i = 0; i + 1 < lines.length; i++) {
    if (lines[i].includes("|") && /^\|?\s*:?-{2,}:?(?:\s*\|\s*:?-{2,}:?)*\s*\|?$/.test(lines[i + 1].trim())) {
      return true;
    }
  }
  // Task list or divider or multi-line heading/fence or wikilink syntax
  if (lines.some((l) => /^(?:```|~~~|---\s*$|\*{3,}\s*$|___\s*$|\[\[[^\]\n]+\]\])/.test(l.trim()))) {
    return true;
  }
  return false;
}

// ---------- Pure TypeScript Pasted-HTML Tokenizer & Schema Sanitizer (Node + Browser safe) ----------

interface HtmlDomNode {
  tag: string; // "#text" for text nodes
  text?: string;
  attrs: Record<string, string>;
  children: HtmlDomNode[];
}

const VOID_HTML_TAGS = new Set(["area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"]);
const STRIP_ENTIRE_TAGS = new Set(["script", "style", "noscript", "template", "svg", "math", "iframe", "object", "embed", "applet", "head", "title", "meta", "link", "canvas", "video", "audio"]);

const NAMED_ENTITIES: Record<string, string> = {
  amp: "&", lt: "<", gt: ">", quot: '"', apos: "'", nbsp: " ",
  mdash: "\u2014", ndash: "\u2013", hellip: "\u2026", copy: "\u00a9",
  reg: "\u00ae", bull: "\u2022", lsquo: "\u2018", rsquo: "\u2019",
  ldquo: "\u201c", rdquo: "\u201d",
};

function decodeHtmlEntities(raw: string): string {
  return raw.replace(/&(?:#(\d+)|#x([0-9a-fA-F]+)|([a-zA-Z]+));/g, (full, dec, hex, named) => {
    if (dec) {
      const cp = parseInt(dec, 10);
      return cp > 0 && cp <= 0x10ffff ? String.fromCodePoint(cp) : full;
    }
    if (hex) {
      const cp = parseInt(hex, 16);
      return cp > 0 && cp <= 0x10ffff ? String.fromCodePoint(cp) : full;
    }
    if (named && NAMED_ENTITIES[named]) return NAMED_ENTITIES[named];
    return full;
  });
}

function parseHtmlAttributes(rawAttrs: string): Record<string, string> {
  const attrs: Record<string, string> = {};
  const attrRe = /([a-zA-Z0-9_:-]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g;
  let m: RegExpExecArray | null;
  while ((m = attrRe.exec(rawAttrs)) !== null) {
    const key = m[1].toLowerCase();
    // Strip all event handler attributes (`on*`) immediately
    if (key.startsWith("on")) continue;
    const val = m[2] ?? m[3] ?? m[4] ?? "";
    attrs[key] = decodeHtmlEntities(val);
  }
  return attrs;
}

function tokenizeAndBuildHtmlTree(html: string): HtmlDomNode {
  const root: HtmlDomNode = { tag: "#root", attrs: {}, children: [] };
  const stack: HtmlDomNode[] = [root];
  const src = String(html ?? "");
  let i = 0;
  let stripDepthTag: string | null = null;

  const current = (): HtmlDomNode => stack[stack.length - 1];
  const appendText = (txt: string): void => {
    if (!txt || stripDepthTag) return;
    current().children.push({ tag: "#text", text: decodeHtmlEntities(txt), attrs: {}, children: [] });
  };

  while (i < src.length) {
    const lt = src.indexOf("<", i);
    if (lt === -1) {
      appendText(src.slice(i));
      break;
    }
    if (lt > i) appendText(src.slice(i, lt));

    // Comment or conditional Word/Outlook `<!--[if ...]-->`
    if (src.startsWith("<!--", lt)) {
      const endC = src.indexOf("-->", lt + 4);
      i = endC === -1 ? src.length : endC + 3;
      continue;
    }
    if (src.startsWith("<!", lt) || src.startsWith("<?", lt)) {
      const gt = src.indexOf(">", lt + 2);
      i = gt === -1 ? src.length : gt + 1;
      continue;
    }

    const closeGt = src.indexOf(">", lt + 1);
    if (closeGt === -1) {
      appendText(src.slice(lt));
      break;
    }
    const rawInside = src.slice(lt + 1, closeGt).trim();
    i = closeGt + 1;

    if (rawInside.startsWith("/")) {
      const closeName = rawInside.slice(1).trim().toLowerCase().split(/\s+/)[0];
      if (stripDepthTag) {
        if (closeName === stripDepthTag) stripDepthTag = null;
        continue;
      }
      for (let s = stack.length - 1; s > 0; s--) {
        if (stack[s].tag === closeName) {
          stack.length = s;
          break;
        }
      }
      continue;
    }

    const selfClose = rawInside.endsWith("/");
    const cleanInside = selfClose ? rawInside.slice(0, -1).trim() : rawInside;
    const spIdx = cleanInside.search(/\s/);
    const tagName = (spIdx === -1 ? cleanInside : cleanInside.slice(0, spIdx)).toLowerCase();
    const rawAttrStr = spIdx === -1 ? "" : cleanInside.slice(spIdx + 1);

    if (!/^[a-zA-Z0-9:-]+$/.test(tagName)) continue;

    if (stripDepthTag) continue;
    if (STRIP_ENTIRE_TAGS.has(tagName)) {
      if (!selfClose && !VOID_HTML_TAGS.has(tagName)) {
        stripDepthTag = tagName;
      }
      continue;
    }

    // Strip Office XML tags `<o:p>`, `<w:...>` keeping text unless empty
    const attrs = parseHtmlAttributes(rawAttrStr);
    const elem: HtmlDomNode = { tag: tagName, attrs, children: [] };
    current().children.push(elem);
    if (!selfClose && !VOID_HTML_TAGS.has(tagName)) {
      stack.push(elem);
    }
  }
  return root;
}

export function sanitizePastedHtmlToDoc(html: string, schemaArg?: Schema): PMNode {
  const schema = schemaArg ?? getNoteEditorSchema();
  const root = tokenizeAndBuildHtmlTree(html);

  const collectInlineNodes = (domNodes: HtmlDomNode[], marks: readonly Mark[]): PMNode[] => {
    const out: PMNode[] = [];
    const pushTxt = (t: string, m: readonly Mark[]): void => {
      if (!t) return;
      const prev = out[out.length - 1];
      if (prev && prev.isText && Mark.sameSet(prev.marks, m)) {
        out[out.length - 1] = schema.text((prev.text ?? "") + t, m);
      } else {
        out.push(schema.text(t, m));
      }
    };

    for (const dn of domNodes) {
      if (dn.tag === "#text") {
        // Collapse raw HTML source newlines/tabs nicely into single spaces like HTML inline flow
        const norm = (dn.text ?? "").replace(/[\r\n\t]+/g, " ");
        pushTxt(norm, marks);
        continue;
      }
      if (dn.tag === "br") {
        out.push(schema.nodes.hardBreak.create({ breakStyle: "spaces" }, null, marks));
        continue;
      }
      if (dn.tag === "img") {
        const src = dn.attrs.src ?? "";
        const alt = dn.attrs.alt ?? "";
        const info = inspectRemoteImageUrl(src);
        if (info.safe && !info.isRelativeLocal) {
          out.push(
            schema.nodes.remote_image.create(
              { src, alt, host: info.host },
              null,
              marks
            )
          );
        } else if (alt) {
          pushTxt(alt, marks);
        }
        continue;
      }
      if (dn.tag === "span" && dn.attrs["data-nv2-wikilink"]) {
        out.push(
          schema.nodes.wikilink.create(
            {
              target: dn.attrs["data-nv2-wikilink"],
              alias: dn.attrs["data-nv2-wikilink-alias"] ?? null,
            },
            null,
            marks
          )
        );
        continue;
      }
      if (dn.tag === "span" && dn.attrs["data-nv2-tag"]) {
        out.push(
          schema.nodes.tag.create(
            { label: dn.attrs["data-nv2-tag"] },
            null,
            marks
          )
        );
        continue;
      }

      let nextMarks = marks;
      const styleStr = (dn.attrs.style ?? "").toLowerCase();
      const isDocsNormalB = dn.tag === "b" && /font-weight\s*:\s*(?:normal|400)\b/.test(styleStr);
      if ((dn.tag === "strong" || (dn.tag === "b" && !isDocsNormalB)) || /font-weight\s*:\s*(?:bold|[6-9]00)\b/.test(styleStr)) {
        nextMarks = schema.marks.bold.create({ marker: "**" }).addToSet(nextMarks);
      }
      if (dn.tag === "em" || dn.tag === "i" || /font-style\s*:\s*italic\b/.test(styleStr)) {
        nextMarks = schema.marks.italic.create({ marker: "*" }).addToSet(nextMarks);
      }
      if (dn.tag === "s" || dn.tag === "del" || dn.tag === "strike" || /text-decoration[^;]*line-through/.test(styleStr)) {
        nextMarks = schema.marks.strike.create().addToSet(nextMarks);
      }
      if (dn.tag === "code" || dn.tag === "kbd" || dn.tag === "tt") {
        nextMarks = schema.marks.code.create({ fenceLen: 1 }).addToSet(nextMarks);
      }
      if (dn.tag === "a" && dn.attrs.href) {
        if (isAllowedLinkHref(dn.attrs.href)) {
          nextMarks = schema.marks.link
            .create({ href: dn.attrs.href, title: dn.attrs.title || null, linkStyle: "inline" })
            .addToSet(nextMarks);
        }
      }
      out.push(...collectInlineNodes(dn.children, nextMarks));
    }
    return out;
  };

  const inlineTags = new Set(["#text", "span", "a", "strong", "b", "em", "i", "s", "del", "strike", "code", "kbd", "tt", "br", "img", "u", "sub", "sup", "font", "mark"]);

  const buildBlocks = (domNodes: HtmlDomNode[]): PMNode[] => {
    const out: PMNode[] = [];
    let inlineBuf: HtmlDomNode[] = [];

    const flushInline = (): void => {
      if (inlineBuf.length === 0) return;
      const inlines = collectInlineNodes(inlineBuf, []);
      inlineBuf = [];
      const hasContent = inlines.some((n) => !n.isText || Boolean((n.text ?? "").trim()));
      if (hasContent) {
        out.push(schema.nodes.paragraph.create(null, inlines));
      }
    };

    for (const dn of domNodes) {
      if (inlineTags.has(dn.tag) || dn.tag === "o:p") {
        inlineBuf.push(dn);
        continue;
      }
      flushInline();

      if (/^h[1-6]$/.test(dn.tag)) {
        const level = parseInt(dn.tag.slice(1), 10);
        const inlines = collectInlineNodes(dn.children, []);
        if (inlines.length > 0) {
          out.push(schema.nodes.heading.create({ level, headingStyle: "atx" }, inlines));
        }
        continue;
      }
      if (dn.tag === "hr") {
        out.push(schema.nodes.horizontalRule.create({ hrMarker: "---" }));
        continue;
      }
      if (dn.tag === "pre") {
        const collectRawText = (n: HtmlDomNode): string =>
          n.tag === "#text"
            ? n.text ?? ""
            : n.tag === "br"
              ? "\n"
              : n.children.map(collectRawText).join("");
        const txt = collectRawText(dn).replace(/\n$/, "");
        const codeChild = dn.children.find((c) => c.tag === "code");
        const langClass = codeChild?.attrs.class ?? dn.attrs.class ?? "";
        const langMatch = /language-([A-Za-z0-9_+-]+)/.exec(langClass);
        const lang = langMatch ? langMatch[1] : null;
        out.push(
          schema.nodes.codeBlock.create(
            { language: lang, fenceChar: "`", fenceLen: 3, info: lang ?? "" },
            txt ? schema.text(txt) : undefined
          )
        );
        continue;
      }
      if (dn.tag === "blockquote") {
        const inner = buildBlocks(dn.children);
        out.push(schema.nodes.blockquote.create(null, inner.length > 0 ? inner : [schema.nodes.paragraph.create()]));
        continue;
      }
      if (dn.tag === "ul" || dn.tag === "ol") {
        const isOrdered = dn.tag === "ol";
        const isTaskUl = dn.attrs["data-type"] === "taskList";
        const liNodes = dn.children.filter((c) => c.tag === "li");
        const items: PMNode[] = [];
        let foundTask = isTaskUl;
        for (const li of liNodes) {
          const chkInput = li.children.find((c) => c.tag === "input" && (c.attrs.type ?? "").toLowerCase() === "checkbox");
          const isTaskLi = isTaskUl || li.attrs["data-type"] === "taskItem" || Boolean(chkInput);
          if (isTaskLi) foundTask = true;
          const liInner = buildBlocks(li.children.filter((c) => c !== chkInput));
          const norm = liInner.length > 0 ? liInner : [schema.nodes.paragraph.create()];
          const ensurePara = norm[0].type.name === "paragraph" ? norm : [schema.nodes.paragraph.create(), ...norm];
          if (isTaskLi) {
            const checked = li.attrs["data-checked"] === "true" || ("checked" in (chkInput?.attrs ?? {}));
            items.push(schema.nodes.taskItem.create({ checked, checkChar: checked ? "x" : " " }, ensurePara));
          } else {
            items.push(schema.nodes.listItem.create(null, ensurePara));
          }
        }
        if (items.length > 0) {
          if (foundTask && !isOrdered) {
            const coerced = items.map((it) =>
              it.type.name === "taskItem" ? it : schema.nodes.taskItem.create({ checked: false, checkChar: " " }, it.content)
            );
            out.push(schema.nodes.taskList.create({ bulletMarker: "-", tight: true }, coerced));
          } else if (isOrdered) {
            const start = Math.max(1, parseInt(dn.attrs.start ?? "1", 10) || 1);
            const coerced = items.map((it) =>
              it.type.name === "listItem" ? it : schema.nodes.listItem.create(null, it.content)
            );
            out.push(schema.nodes.orderedList.create({ start, orderedDelim: ".", tight: true }, coerced));
          } else {
            const coerced = items.map((it) =>
              it.type.name === "listItem" ? it : schema.nodes.listItem.create(null, it.content)
            );
            out.push(schema.nodes.bulletList.create({ bulletMarker: "-", tight: true }, coerced));
          }
        }
        continue;
      }
      if (dn.tag === "table") {
        const findTrs = (node: HtmlDomNode): HtmlDomNode[] => {
          if (node.tag === "tr") return [node];
          return node.children.flatMap(findTrs);
        };
        const trs = findTrs(dn);
        const pmRows: PMNode[] = [];
        let maxCols = 0;
        const parsedGrid: Array<{ isHeader: boolean; cells: Array<{ align: string | null; inlines: PMNode[] }> }> = [];
        for (let rIdx = 0; rIdx < trs.length; rIdx++) {
          const tdTh = trs[rIdx].children.filter((c) => c.tag === "th" || c.tag === "td");
          if (tdTh.length === 0) continue;
          maxCols = Math.max(maxCols, tdTh.length);
          const isHeaderRow = rIdx === 0;
          parsedGrid.push({
            isHeader: isHeaderRow,
            cells: tdTh.map((c) => {
              const st = (c.attrs.style ?? "").toLowerCase();
              const alRaw = (c.attrs["data-align"] || c.attrs.align || (/text-align:\s*(left|center|right)/.exec(st)?.[1] ?? "")).toLowerCase();
              const align = alRaw === "left" || alRaw === "center" || alRaw === "right" ? alRaw : null;
              return { align, inlines: collectInlineNodes(c.children, []) };
            }),
          });
        }
        if (parsedGrid.length > 0 && maxCols > 0) {
          for (const row of parsedGrid) {
            const rowCells: PMNode[] = [];
            for (let c = 0; c < maxCols; c++) {
              const info = row.cells[c] ?? { align: null, inlines: [] };
              const cellType = row.isHeader ? schema.nodes.tableHeader : schema.nodes.tableCell;
              rowCells.push(cellType.create({ align: info.align }, [schema.nodes.paragraph.create(null, info.inlines)]));
            }
            pmRows.push(schema.nodes.tableRow.create(null, rowCells));
          }
          out.push(schema.nodes.table.create(null, pmRows));
        }
        continue;
      }

      // Generic block containers (`p`, `div`, `section`, `article`, `main`, etc.)
      if (dn.tag === "p" || dn.tag === "li" || dn.tag === "figcaption") {
        const hasChildBlock = dn.children.some((c) => !inlineTags.has(c.tag) && c.tag !== "o:p");
        if (hasChildBlock) {
          out.push(...buildBlocks(dn.children));
        } else {
          const inlines = collectInlineNodes(dn.children, []);
          const hasText = inlines.some((n) => !n.isText || Boolean((n.text ?? "").trim()));
          if (hasText) out.push(schema.nodes.paragraph.create(null, inlines));
        }
        continue;
      }

      // Unwrap unknown/container blocks recursively
      out.push(...buildBlocks(dn.children));
    }
    flushInline();
    return out;
  };

  const blocks = buildBlocks(root.children);
  const doc = schema.nodes.doc.create(null, blocks.length > 0 ? blocks : [schema.nodes.paragraph.create()]);
  doc.check();
  return doc;
}

export function serializeSliceToMarkdown(slice: Slice, schemaArg?: Schema): string {
  const schema = schemaArg ?? getNoteEditorSchema();
  if (slice.content.childCount === 0) return "";
  const first = slice.content.firstChild;
  if (slice.openStart > 0 && slice.openEnd > 0 && slice.content.childCount === 1 && first && first.isTextblock) {
    const s = createNodeMarkdownSerializer("\n");
    const wrapped = schema.nodes.doc.create(null, [schema.nodes.paragraph.create(null, first.content)]);
    return s.serialize(wrapped);
  }
  const blocks: PMNode[] = [];
  for (let i = 0; i < slice.content.childCount; i++) {
    const ch = slice.content.child(i);
    if (ch.isBlock) {
      blocks.push(ch);
    } else {
      const rest: PMNode[] = [ch];
      while (i + 1 < slice.content.childCount && !slice.content.child(i + 1).isBlock) {
        rest.push(slice.content.child(++i));
      }
      blocks.push(schema.nodes.paragraph.create(null, rest));
    }
  }
  const s = createNodeMarkdownSerializer("\n");
  return s.serialize(schema.nodes.doc.create(null, blocks));
}
