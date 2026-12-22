#!/usr/bin/env node
// M1 Markdown fidelity, single-block edit locality, tag/wikilink parity, and HTML paste sanitization check.
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { createRequire } from "node:module";
import * as esbuild from "esbuild";

const ROOT = path.resolve(import.meta.dirname, "..");
const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "satz-notes-editor-check-"));
const require = createRequire(import.meta.url);

try {
  const entryCode = `
    export * from ${JSON.stringify(path.join(ROOT, "src/notes_editor/schema.ts"))};
    export * from ${JSON.stringify(path.join(ROOT, "src/notes_editor/markdown.ts"))};
    export { EditorState } from "@tiptap/pm/state";
  `;
  const bundleOut = path.join(tmpDir, "notes_editor_core.cjs");
  await esbuild.build({
    stdin: {
      contents: entryCode,
      resolveDir: ROOT,
      loader: "ts",
    },
    bundle: true,
    platform: "node",
    format: "cjs",
    outfile: bundleOut,
    logLevel: "silent",
    alias: {
      entities: path.join(ROOT, "src/notes_editor/shims/entities.ts"),
      "linkify-it": path.join(ROOT, "src/notes_editor/shims/linkify_it.ts"),
      linkifyjs: path.join(ROOT, "src/notes_editor/shims/linkifyjs.ts"),
    },
  });

  const mod = require(bundleOut);
  const {
    getNoteEditorSchema,
    parseNoteMarkdown,
    serializeNoteDoc,
    isRoundTripIdentical,
    insertMarkdownSnippet,
    extractTagsAndWikiLinksFromDoc,
    hasMdBlocks,
    sanitizePastedHtmlToDoc,
    isAllowedLinkHref,
    looksLikeMarkdown,
    EditorState,
  } = mod;

  const schema = getNoteEditorSchema();

  // 1. Load generated Satz shapes & Python parity fixtures
  const satzShapesPath = path.join(ROOT, "scripts/fixtures/notes_editor/satz_shapes.json");
  const parityPath = path.join(ROOT, "scripts/fixtures/notes_editor/parity_tags_wikilinks.json");
  const satzShapes = JSON.parse(fs.readFileSync(satzShapesPath, "utf8"));
  const parityCases = JSON.parse(fs.readFileSync(parityPath, "utf8"));

  assert.ok(satzShapes.length >= 10, `Expected >=10 satz_shapes fixtures, got ${satzShapes.length}`);
  assert.ok(parityCases.length >= 15, `Expected >=15 parity fixtures, got ${parityCases.length}`);

  // 2. Build 80+ corpus fixtures (10 satz_shapes + 76 hand-written edge cases = 86 fixtures)
  const handFixtures = [
    // Whitespace & EOL
    { id: "empty_string", md: "" },
    { id: "single_newline", md: "\n" },
    { id: "whitespace_only", md: "   \n  " },
    { id: "crlf_paragraphs", md: "First line CRLF.\r\n\r\nSecond paragraph.\r\n\r\nThird." },
    { id: "crlf_trailing_eol", md: "Alpha\r\n\r\nBeta\r\n" },
    { id: "multi_blank_separators", md: "Block one.\n\n\nBlock two.\n\n\n\nBlock three." },
    { id: "leading_blank_lines", md: "\n\nIntro paragraph." },

    // Breaks & wrapping
    { id: "hard_break_two_spaces", md: "Line one  \nLine two." },
    { id: "hard_break_backslash", md: "Line one\\\nLine two." },
    { id: "soft_wrap_paragraph", md: "Wrapped line one\nwrapped line two\nwrapped line three." },
    { id: "hard_break_in_quote", md: "> Quote one  \n> Quote two\\\n> Quote three" },

    // Headings
    { id: "headings_h1_to_h6", md: "# H1\n\n## H2\n\n### H3\n\n#### H4\n\n##### H5\n\n###### H6" },
    { id: "heading_closing_hashes", md: "## Section Title ##\n\nBody text." },
    { id: "setext_h1_h2", md: "Main Title\n=========\n\nSubsection\n---------" },
    { id: "heading_with_marks_and_wiki", md: "## **Bold** *Italic* [[Target Note]] #ignored-heading-tag\n\nAfter." },

    // Inline formatting & minimal escaping
    { id: "em_underscore_and_star", md: "Use *star* and _underscore_ separately." },
    { id: "strong_underscore_and_star", md: "Use **double star** and __double underscore__." },
    { id: "nested_bold_italic_strike", md: "Check **bold *and italic* ~~struck~~** output." },
    { id: "inline_code_single_multi", md: "Code `plain` and double ``backtick ` inside`` and triple ```a `` b```." },
    { id: "hash_inside_code_span", md: "Do not tag `#notatag` or `[[notawiki]]` inside code." },
    { id: "escaped_hash_and_brackets", md: "Escaped \\#notatag and \\[[notawiki]] and \\*literal\\* stay literal." },
    { id: "autolinks_http_mailto", md: "Visit <https://example.org/docs#anchor> or <mailto:team@example.org>." },
    { id: "links_with_titles_and_parens", md: "See [Spec](https://example.org/a_(b) \"Title\") for details." },
    { id: "url_fragment_non_tag", md: "URL https://example.org/#fragment and mail #1234 and foo#bar stay text." },
    { id: "inline_image_remote", md: "Chart below:\n\n![Elevation](https://cdn.example.org/chart.png \"Profile\")" },
    { id: "inline_image_mid_sentence", md: "Look at ![icon](https://example.org/i.png) inline." },

    // Lists
    { id: "bullet_dash_tight", md: "- one\n- two\n- three" },
    { id: "bullet_star_tight", md: "* alpha\n* beta\n* gamma" },
    { id: "bullet_plus_tight", md: "+ first\n+ second" },
    { id: "bullet_loose_blank_lines", md: "- item one\n\n- item two\n\n  continuation para" },
    { id: "ordered_dot_start_1", md: "1. First\n2. Second\n3. Third" },
    { id: "ordered_paren_custom_start", md: "5) Fifth\n6) Sixth\n7) Seventh" },
    { id: "nested_mixed_lists", md: "- Outer bullet\n  1. Nested ordered\n  2. Second ordered\n    * Deep star\n- Back to outer" },
    { id: "list_with_code_and_quote", md: "- Item\n\n  > nested quote\n\n  ```sh\n  echo ok\n  ```" },
    { id: "task_list_mixed_states", md: "- [ ] Open task\n- [x] Done lowercase\n- [X] Done upper" },
    { id: "task_list_star_nested", md: "* [ ] Parent task\n  * [x] Subtask [[Sub Note]] #sub" },
    { id: "empty_list_item", md: "- \n- non-empty" },

    // Blockquotes
    { id: "blockquote_simple_multi", md: "> Line one\n> Line two\n\n> Nested:\n> > Level two" },
    { id: "blockquote_empty", md: ">\n\nParagraph after." },
    { id: "blockquote_with_list", md: "> - Quoted bullet\n> - Second" },

    // Code blocks
    { id: "fence_backtick_info", md: "```ts title=\"demo.ts\"\nconst x: number = 42;\n```" },
    { id: "fence_tilde_python", md: "~~~python\ndef greet():\n    return \"hi\"\n~~~" },
    { id: "fence_four_backticks", md: "````markdown\n```js\nconsole.log(1);\n```\n````" },
    { id: "fence_containing_notes_markers", md: "```md\n# Inner Heading\n## Notes\n---\n- [ ] Fake task\n```" },
    { id: "indented_code_block", md: "Intro paragraph.\n\n    const indented = true;\n    console.log(indented);\n\nOutro paragraph." },
    { id: "empty_code_block", md: "```json\n```" },

    // Dividers
    { id: "dividers_variants", md: "Top\n\n---\n\nMiddle\n\n***\n\nLower\n\n___\n\nBottom" },

    // GFM Tables
    { id: "table_alignments", md: "| Left | Center | Right | Default |\n| :--- | :---: | ---: | --- |\n| a | b | 1 | d |" },
    { id: "table_escaped_pipe", md: "| Expr | Result |\n| --- | --- |\n| a \\| b | `x\\|y` |" },
    { id: "table_with_links_tags", md: "| Note | Tag | Ref |\n| --- | --- | --- |\n| [[Alpha]] | #gear | [docs](https://a.com) |" },
    { id: "table_ragged_rows", md: "| Col 1 | Col 2 | Col 3 |\n| --- | --- | --- |\n| only one |\n| 1 | 2 | 3 |" },
    { id: "table_rtl_cells", md: "| English | עברית | العربية |\n| --- | --- | --- |\n| Hello | שלום | مرحبا |" },

    // Opaque Markdown blocks & inline atoms
    { id: "html_comment_single_multi", md: "<!-- header comment -->\n\nBody text.\n\n<!--\nmulti\nline\n-->" },
    { id: "raw_html_block", md: "<details>\n<summary>More</summary>\nHidden detail\n</details>\n\nAfter." },
    { id: "raw_html_script_inert", md: "<script>alert(1)</script>\n\nSafe paragraph." },
    { id: "inline_html_span_and_comment", md: "Prefix <span data-k=\"1\">mid</span> suffix <!-- end -->." },
    { id: "footnote_block_and_call", md: "Claim requires source[^1].\n\n[^1]: Primary expedition log.\n  Continued footnote line." },
    { id: "link_reference_definitions", md: "Read the [Guide][g1] and [FAQ][g2].\n\n[g1]: https://example.org/guide \"Guide\"\n[g2]: https://example.org/faq" },
    { id: "frontmatter_like_in_body", md: "---\ntopic: alpine\nstage: draft\n---\n\nActual body." },

    // Satz tags, wikilinks, Unicode, long lines
    { id: "wikilink_next_to_punct", md: "Check ([[Plan A]]), [[Plan B]]! And [[Plan C|Alias C]]: done." },
    { id: "wikilink_back_to_back", md: "Links: [[First]][[Second]][[Third]]." },
    { id: "body_only_tags", md: "#alpha #beta-2 #gamma_3" },
    { id: "body_tags_with_prose", md: "#intro at start and #middle and #end." },
    { id: "unicode_cjk_emoji_rtl", md: "日本語テスト 🚀 #tokyo\n\nשלום עולם [[רשימת ציוד]] #rtl\n\nمرحبا بكم #arabic-note" },
    { id: "very_long_line", md: `Long paragraph ${"word ".repeat(350)}end #longline.` },
    { id: "crlf_table_and_list", md: "| A | B |\r\n| --- | --- |\r\n| 1 | 2 |\r\n\r\n- item #crlf\r\n- item [[CRLF Target]]" },
    { id: "mixed_all_features", md: "## Plan\n\nStart **bold** _em_ [[Link A|Alias]] #core.\n\n- [ ] Task one\n- [ ] Task two\n\n| K | V |\n| :--- | ---: |\n| x | 1 |\n\n> Quoted\n\n---\n\n<!-- keep-me -->\n\n```py\nprint(1)\n```" },

    // Additional edge permutations to exceed 80+ corpus coverage
    { id: "heading_setext_underlines", md: "Title Long\n================\n\nSub Long\n--------" },
    { id: "bullet_loose_after_tight", md: "- t1\n- t2\n\n* l1\n\n* l2" },
    { id: "ordered_list_two_digit", md: "9. Nine\n10. Ten\n11. Eleven" },
    { id: "inline_strike_code_link", md: "~~`[link](https://a.com)`~~ text [active](https://b.com)." },
    { id: "escaped_bracket_link_ambig", md: "Literal \\[not a link](https://x.com) stays safe." },
    { id: "double_escaped_backslash", md: "Path C:\\\\Notes\\\\foo and #after." },
    { id: "blockquote_crlf", md: "> Line A\r\n> Line B\r\n\r\nNext." },
    { id: "fence_trailing_spaces_inside", md: "```txt\nline with spaces   \nline 2\n```" },
    { id: "task_list_with_inline_tags", md: "- [ ] Pack poles #gear\n- [ ] Book hut [[Refuge]] #booking" },
    { id: "table_empty_cells", md: "| H1 | H2 |\n| --- | --- |\n|  | b |\n| a |  |" },
    { id: "footnote_orphan_call", md: "Inline[^orphan] without definition." },
    { id: "html_void_br_hr", md: "Line<br/>Break\n\n<hr>\n\nNext" },
    { id: "multiple_code_blocks_adjacent", md: "```a\n1\n```\n\n~~~b\n2\n~~~" },
    { id: "wikilink_and_markdown_link", md: "Compare [[Local]] with [Web](https://example.org)." },
    { id: "trailing_spaces_no_break_on_last_line", md: "Last line trailing spaces  " },
    { id: "blockquote_empty_nested", md: "> > Deep quote\n\nNormal." },
    { id: "hash_number_variants", md: "#1 #2026 #42a vs #a42 real tag." },
    { id: "setext_after_para", md: "Para first.\n\nHeading Here\n---" },
    { id: "single_word", md: "Word" },
    { id: "rtl_only_paragraph", md: "זוהי פסקה בעברית בלבד עם #תג לא חוקי וגם #valid-tag." },
  ];

  const allCorpus = [
    ...satzShapes.map((s) => ({ id: s.id, md: s.notes_body })),
    ...handFixtures,
  ];
  assert.ok(allCorpus.length >= 80, `Corpus must have >= 80 fixtures, has ${allCorpus.length}`);

  let rtPass = 0;
  let locPass = 0;
  let mdBlockHits = 0;
  const rtFailures = [];
  const locFailures = [];

  for (const fx of allCorpus) {
    const parsed = parseNoteMarkdown(fx.md, schema);
    const roundTripped = serializeNoteDoc(parsed.doc, parsed.meta);
    if (roundTripped === fx.md) {
      rtPass++;
    } else {
      rtFailures.push({ id: fx.id, expected: fx.md, got: roundTripped });
    }
    if (hasMdBlocks(parsed.doc)) mdBlockHits++;

    // Single-block edit locality test: edit first AND (when >=2 blocks) last editable block
    const { doc, meta } = parseNoteMarkdown(fx.md, schema);
    const editableIndices = [];
    for (let bi = 0; bi < doc.childCount; bi++) {
      const top = doc.child(bi);
      if (top.type.name === "paragraph" || top.type.name === "heading" || top.type.name === "codeBlock") {
        editableIndices.push(bi);
      }
    }

    if (editableIndices.length > 0) {
      const testIndices = editableIndices.length >= 2
        ? [editableIndices[0], editableIndices[editableIndices.length - 1]]
        : [editableIndices[0]];
      let allSubOk = true;
      for (const targetBlockIdx of testIndices) {
        const top = doc.child(targetBlockIdx);
        let pos = 1;
        for (let k = 0; k < targetBlockIdx; k++) pos += doc.child(k).nodeSize;
        const insertPos = pos + top.content.size;
        const suffixTxt = top.type.name === "codeBlock" ? "\n# EDITED" : " EDITED";
        const editedDoc = EditorState.create({ doc }).tr.insertText(suffixTxt, insertPos).doc;
        const bMeta = meta.blocks[targetBlockIdx];
        if (!bMeta) continue;
        const editedMd = serializeNoteDoc(editedDoc, meta);
        const origPrefix = fx.md.slice(0, bMeta.start);
        const origSuffix = fx.md.slice(bMeta.end);
        const prefixMatch = editedMd.startsWith(origPrefix);
        const suffixMatch = origSuffix.length === 0 || editedMd.endsWith(origSuffix);
        if (!prefixMatch || !suffixMatch || editedMd === fx.md) {
          allSubOk = false;
          locFailures.push({ id: fx.id, targetBlockIdx, prefixMatch, suffixMatch });
        }
      }
      if (allSubOk) locPass++;
    } else {
      // Non-prose single block (e.g. only md_block/divider/empty): append block and verify prefix preserved
      const newPara = schema.nodes.paragraph.create(null, schema.text("ADDED"));
      const appDoc = schema.nodes.doc.create(null, [...doc.content.content, newPara]);
      const appMd = serializeNoteDoc(appDoc, meta);
      if (fx.md.trim() === "" || appMd.startsWith(fx.md.trimEnd())) {
        locPass++;
      } else {
        locFailures.push({ id: fx.id, appendFail: true });
      }
    }
  }

  // Test insertMarkdownSnippet API
  const baseState = EditorState.create({ doc: parseNoteMarkdown("Start paragraph.", schema).doc });
  const trSnippet = insertMarkdownSnippet(
    baseState.tr.setSelection ? EditorState.create({ doc: baseState.doc }) : baseState,
    "middle **bold** [[NoteRef]] #snip"
  );
  const snippetMd = serializeNoteDoc(trSnippet.doc);
  assert.ok(snippetMd.includes("**bold**") && snippetMd.includes("[[NoteRef]]") && snippetMd.includes("#snip"), `insertMarkdownSnippet failed: ${snippetMd}`);

  // 3. Test style-memory preservation explicitly when a styled block IS edited
  const styleCases = [
    {
      md: "* alpha\n* beta\n\nSecond",
      editFirstPara: (d) => {
        // "* alpha" -> "* alpha X"
        let textPos = null;
        d.descendants((n, pos) => {
          if (textPos === null && n.isText && n.text === "alpha") {
            textPos = pos + n.nodeSize;
            return false;
          }
          return true;
        });
        return EditorState.create({ doc: d }).tr.insertText(" X", textPos).doc;
      },
      mustStartWith: "* alpha X\n* beta\n\nSecond",
    },
    {
      md: "5) fifth\n6) sixth",
      editFirstPara: (d) => {
        let textPos = null;
        d.descendants((n, pos) => {
          if (textPos === null && n.isText && n.text === "fifth") {
            textPos = pos + n.nodeSize;
            return false;
          }
          return true;
        });
        return EditorState.create({ doc: d }).tr.insertText("!", textPos).doc;
      },
      mustStartWith: "5) fifth!\n6) sixth",
    },
    {
      md: "Keep _under_ and __strong__",
      editFirstPara: (d) => EditorState.create({ doc: d }).tr.insertText("Now ", 1).doc,
      mustStartWith: "Now Keep _under_ and __strong__",
    },
    {
      md: "Heading\n===\n\nBody",
      editFirstPara: (d) => {
        const h = d.child(0);
        return EditorState.create({ doc: d }).tr.insertText(" X", 1 + h.content.size).doc;
      },
      mustStartWith: "Heading X\n===\n\nBody",
    },
    {
      md: "~~~bash\necho 1\n~~~",
      editFirstPara: (d) => {
        const c = d.child(0);
        return EditorState.create({ doc: d }).tr.insertText("\necho 2", 1 + c.content.size).doc;
      },
      mustStartWith: "~~~bash\necho 1\necho 2\n~~~",
    },
  ];
  for (const sc of styleCases) {
    const { doc, meta } = parseNoteMarkdown(sc.md, schema);
    const out = serializeNoteDoc(sc.editFirstPara(doc), meta);
    assert.equal(out, sc.mustStartWith, `Style preservation mismatch:\nExpected: ${JSON.stringify(sc.mustStartWith)}\nGot:      ${JSON.stringify(out)}`);
  }

  // 4. Tag & Wikilink Parity against shared Python JSON
  const parityFailures = [];
  for (const pc of parityCases) {
    const { doc } = parseNoteMarkdown(pc.text, schema);
    const extracted = extractTagsAndWikiLinksFromDoc(doc);
    if (
      JSON.stringify(extracted.tags) !== JSON.stringify(pc.tags) ||
      JSON.stringify(extracted.wikiLinks) !== JSON.stringify(pc.wiki_links)
    ) {
      parityFailures.push({ id: pc.id, expectedTags: pc.tags, gotTags: extracted.tags, expectedLinks: pc.wiki_links, gotLinks: extracted.wikiLinks });
    }
  }
  for (const s of satzShapes) {
    const { doc } = parseNoteMarkdown(s.notes_body, schema);
    const extracted = extractTagsAndWikiLinksFromDoc(doc);
    if (
      JSON.stringify(extracted.tags) !== JSON.stringify(s.body_inline_tags) ||
      JSON.stringify(extracted.wikiLinks) !== JSON.stringify(s.body_wiki_links)
    ) {
      parityFailures.push({ id: s.id, expectedTags: s.body_inline_tags, gotTags: extracted.tags, expectedLinks: s.body_wiki_links, gotLinks: extracted.wikiLinks });
    }
  }

  // 5. Pasted HTML sanitization fixtures (Docs, Word, News article, Web table, XSS)
  const pasteHtmlFixtures = [
    {
      name: "google_docs",
      html: `<b style="font-weight:normal" id="docs-internal-guid-1"><p style="line-height:1.38"><span>Google Docs </span><span style="font-weight:700">Bold Text</span><span> and </span><span style="font-style:italic">Italic</span><span> plus </span><a href="https://example.org/docs" onclick="alert(1)">Safe Link</a> and <a href="javascript:alert(2)">Bad Link</a></p></b>`,
      verify(doc) {
        const md = serializeNoteDoc(doc);
        assert.ok(md.includes("**Bold Text**"), `Docs bold missing: ${md}`);
        assert.ok(md.includes("*Italic*"), `Docs italic missing: ${md}`);
        assert.ok(md.includes("[Safe Link](https://example.org/docs)"), `Docs link missing: ${md}`);
        assert.ok(!md.includes("javascript:"), `Docs allowed javascript URL: ${md}`);
        assert.ok(!md.startsWith("**Google Docs"), `Docs <b style="font-weight:normal"> misclassified as bold: ${md}`);
      },
    },
    {
      name: "microsoft_word",
      html: `<html xmlns:o="urn:schemas-microsoft-com:office:office"><head><style>p.MsoNormal{color:red}</style></head><body><!--[if gte mso 9]><xml><o:WordDocument/></xml><![endif]--><p class="MsoNormal">Word <strong>Heading Note</strong><o:p></o:p></p><ul><li>Item One</li><li>Item Two</li></ul></body></html>`,
      verify(doc) {
        const md = serializeNoteDoc(doc);
        assert.ok(!md.includes("MsoNormal") && !md.includes("color:red") && !md.includes("WordDocument"), `Word CSS/XML leaked: ${md}`);
        assert.ok(md.includes("**Heading Note**") && md.includes("- Item One") && md.includes("- Item Two"), `Word structure lost: ${md}`);
      },
    },
    {
      name: "news_article",
      html: `<article><h1>Storm Advisory</h1><script>evil()</script><p>Track <img src="https://img.example.org/radar.jpg" alt="Radar"> updated <span onmouseover="steal()">hourly</span>.</p><iframe src="https://evil.invalid"></iframe><blockquote>Stay off exposed ridges.</blockquote></article>`,
      verify(doc) {
        const md = serializeNoteDoc(doc);
        assert.ok(!md.includes("evil()") && !md.includes("onmouseover") && !md.includes("iframe"), `XSS survived: ${md}`);
        assert.ok(md.includes("# Storm Advisory") && md.includes("> Stay off exposed ridges."), `Article nodes missing: ${md}`);
        let remoteImgCount = 0;
        doc.descendants((n) => {
          if (n.type.name === "remote_image") {
            remoteImgCount++;
            assert.equal(n.attrs.host, "img.example.org");
          }
          return true;
        });
        assert.equal(remoteImgCount, 1, "Remote <img> must map to remote_image placeholder node");
      },
    },
    {
      name: "web_table",
      html: `<table><thead><tr><th style="text-align:left;color:red">Route</th><th align="right">Gain</th></tr></thead><tbody><tr><td>North Col</td><td>1250m</td></tr></tbody></table>`,
      verify(doc) {
        const md = serializeNoteDoc(doc);
        assert.ok(md.includes("| Route | Gain |") && md.includes("| :--- | ---: |") && md.includes("| North Col | 1250m |"), `Table mismatch: ${md}`);
        assert.ok(!md.includes("color:red"), `Inline color leaked: ${md}`);
      },
    },
  ];
  for (const hf of pasteHtmlFixtures) {
    const doc = sanitizePastedHtmlToDoc(hf.html, schema);
    doc.check();
    hf.verify(doc);
  }

  // Scheme allowlist checks & Markdown heuristic checks
  assert.equal(isAllowedLinkHref("https://example.org"), true);
  assert.equal(isAllowedLinkHref("http://example.org"), true);
  assert.equal(isAllowedLinkHref("mailto:a@b.org"), true);
  assert.equal(isAllowedLinkHref("satz://note/abc"), true);
  assert.equal(isAllowedLinkHref("javascript:alert(1)"), false);
  assert.equal(isAllowedLinkHref("  java\nscript:alert(1)"), false);
  assert.equal(isAllowedLinkHref("data:text/html,<script>1</script>"), false);
  assert.equal(isAllowedLinkHref("vbscript:msgbox(1)"), false);
  assert.equal(looksLikeMarkdown("# Heading\nBody"), true);
  assert.equal(looksLikeMarkdown("https://example.org"), false);

  assert.equal(rtFailures.length, 0, `Round-trip failures (${rtFailures.length}): ${JSON.stringify(rtFailures.slice(0, 5), null, 2)}`);
  assert.equal(locFailures.length, 0, `Edit locality failures (${locFailures.length}): ${JSON.stringify(locFailures.slice(0, 5), null, 2)}`);
  assert.equal(parityFailures.length, 0, `Tag/wikilink parity failures: ${JSON.stringify(parityFailures, null, 2)}`);
  assert.ok(isRoundTripIdentical("# Simple\n\nBody [[Link]] #tag\n"));

  console.log(JSON.stringify({
    ok: true,
    corpusCount: allCorpus.length,
    roundTripPass: `${rtPass}/${allCorpus.length} (100%)`,
    editLocalityPass: `${locPass}/${allCorpus.length} (100%)`,
    mdBlockFixtures: mdBlockHits,
    tagWikilinkParityCount: parityCases.length + satzShapes.length,
    pasteHtmlFixtures: pasteHtmlFixtures.length,
  }, null, 2));
} finally {
  fs.rmSync(tmpDir, { recursive: true, force: true, maxRetries: 5 });
}
