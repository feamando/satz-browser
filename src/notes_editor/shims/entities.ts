// Lightweight HTML entity decoder for markdown-it (`html: false`) keeping editor chunk compact.
const NAMED_MAP: Record<string, string> = {
  amp: "&",
  apos: "'",
  bull: "\u2022",
  copy: "\u00a9",
  deg: "\u00b0",
  euro: "\u20ac",
  gt: ">",
  hellip: "\u2026",
  laquo: "\u00ab",
  ldquo: "\u201c",
  lsquo: "\u2018",
  lt: "<",
  mdash: "\u2014",
  middot: "\u00b7",
  nbsp: "\u00a0",
  ndash: "\u2013",
  pound: "\u00a3",
  quot: '"',
  raquo: "\u00bb",
  rdquo: "\u201d",
  reg: "\u00ae",
  rsquo: "\u2019",
  sect: "\u00a7",
  times: "\u00d7",
  trade: "\u2122",
  yen: "\u00a5",
};

const ENTITY_RE = /&(?:#(\d+)|#x([0-9a-fA-F]+)|([a-zA-Z][a-zA-Z0-9]+));/g;

export function decodeHTML(str: string): string {
  return String(str ?? "").replace(ENTITY_RE, (full, dec, hex, named) => {
    if (dec) {
      const cp = parseInt(dec, 10);
      return cp > 0 && cp <= 0x10ffff ? String.fromCodePoint(cp) : "\ufffd";
    }
    if (hex) {
      const cp = parseInt(hex, 16);
      return cp > 0 && cp <= 0x10ffff ? String.fromCodePoint(cp) : "\ufffd";
    }
    if (named && Object.prototype.hasOwnProperty.call(NAMED_MAP, named)) {
      return NAMED_MAP[named];
    }
    return full;
  });
}

export const decodeHTMLStrict = decodeHTML;
export const decodeXML = decodeHTML;
export function encodeHTML(str: string): string {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}
