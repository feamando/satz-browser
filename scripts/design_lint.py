#!/usr/bin/env python3
"""Design System v2 static linter for Satz Browser.

Enforces the v2 UI invariants across `src/design-system/components.css` and
`src/**/*.ts` (excluding `src/design-system/tokens.css` and canvas-only
`src/design-system/brand.ts` where exempted):
  1. raw-color: raw hex, rgb()/hsl()/oklch()..., or named CSS colors
  2. inline-color-style: inline color/background styles in TS templates or DOM
  3. ui-dash: em dash (U+2014) or en dash (U+2013) in catalog/UI string literals
  4. raw-timing: raw ms/s timings in transition/animation declarations
  5. undefined-css-var: var(--x) not declared in tokens.css, same file, or runtime
  6. css-gradient: linear/radial/conic gradients in components.css (except wordmark)
  7. hover-background-token: :hover background not using var(--hover)
  8. legacy-class: removed DS v1 button modifiers (`primary`, `ghost`, `danger`) used as
     bare class tokens inside `class="..."` attributes in TS templates, including tokens
     produced by `${cond ? "primary" : ""}` expressions. DS v2 uses `btn--primary` etc.
     A token is allowed when components.css still defines it standalone or as a compound
     with another class in the same attribute (for example `.banner.danger`).
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
TOKENS_CSS = REPO_ROOT / "src" / "design-system" / "tokens.css"
COMPONENTS_CSS = REPO_ROOT / "src" / "design-system" / "components.css"
BRAND_TS = REPO_ROOT / "src" / "design-system" / "brand.ts"
CATALOG_TS = REPO_ROOT / "src" / "i18n" / "catalog.ts"
DEFAULT_BASELINE = REPO_ROOT / "scripts" / "design_lint_baseline.json"

# Runtime CSS custom properties assigned dynamically in TS or v2 atoms/molecules.
BUILTIN_RUNTIME_VARS = frozenset(
    {
        "--d",
        "--i",
        "--lx",
        "--ly",
        "--scale",
    }
)

CSS_NAMED_COLORS = frozenset(
    {
        "aliceblue", "antiquewhite", "aqua", "aquamarine", "azure", "beige", "bisque",
        "black", "blanchedalmond", "blue", "blueviolet", "brown", "burlywood",
        "cadetblue", "chartreuse", "chocolate", "coral", "cornflowerblue", "cornsilk",
        "crimson", "cyan", "darkblue", "darkcyan", "darkgoldenrod", "darkgray",
        "darkgreen", "darkgrey", "darkkhaki", "darkmagenta", "darkolivegreen",
        "darkorange", "darkorchid", "darkred", "darksalmon", "darkseagreen",
        "darkslateblue", "darkslategray", "darkslategrey", "darkturquoise",
        "darkviolet", "deeppink", "deepskyblue", "dimgray", "dimgrey", "dodgerblue",
        "firebrick", "floralwhite", "forestgreen", "fuchsia", "gainsboro",
        "ghostwhite", "gold", "goldenrod", "gray", "green", "greenyellow", "grey",
        "honeydew", "hotpink", "indianred", "indigo", "ivory", "khaki", "lavender",
        "lavenderblush", "lawngreen", "lemonchiffon", "lightblue", "lightcoral",
        "lightcyan", "lightgoldenrodyellow", "lightgray", "lightgreen", "lightgrey",
        "lightpink", "lightsalmon", "lightseagreen", "lightskyblue", "lightslategray",
        "lightslategrey", "lightsteelblue", "lightyellow", "lime", "limegreen",
        "linen", "magenta", "maroon", "mediumaquamarine", "mediumblue",
        "mediumorchid", "mediumpurple", "mediumseagreen", "mediumslateblue",
        "mediumspringgreen", "mediumturquoise", "mediumvioletred", "midnightblue",
        "mintcream", "mistyrose", "moccasin", "navajowhite", "navy", "oldlace",
        "olive", "olivedrab", "orange", "orangered", "orchid", "palegoldenrod",
        "palegreen", "paleturquoise", "palevioletred", "papayawhip", "peachpuff",
        "peru", "pink", "plum", "powderblue", "purple", "rebeccapurple", "red",
        "rosybrown", "royalblue", "saddlebrown", "salmon", "sandybrown", "seagreen",
        "seashell", "sienna", "silver", "skyblue", "slateblue", "slategray",
        "slategrey", "snow", "springgreen", "steelblue", "tan", "teal", "thistle",
        "tomato", "turquoise", "violet", "wheat", "white", "whitesmoke", "yellow",
        "yellowgreen",
    }
)

COLOR_CSS_PROPS = frozenset(
    {
        "color", "background", "background-color", "background-image",
        "border", "border-color", "border-top", "border-right",
        "border-bottom", "border-left", "border-top-color", "border-right-color",
        "border-bottom-color", "border-left-color", "outline", "outline-color",
        "fill", "stroke", "stop-color", "box-shadow", "text-shadow",
        "caret-color", "accent-color", "column-rule-color",
    }
)

TIMING_CSS_PROPS = frozenset(
    {"transition", "transition-duration", "animation", "animation-duration"}
)

RE_HEX_COLOR = re.compile(
    r"(?<![\w/=&])#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{4}|[0-9a-fA-F]{3})\b"
)
RE_FUNC_COLOR = re.compile(r"\b(?:rgb|rgba|hsl|hsla|oklch|oklab|lab|lch)\s*\(", re.I)
RE_GRADIENT = re.compile(
    r"\b(?:repeating-)?(?:linear|radial|conic)-gradient\s*\(", re.I
)
RE_DOT_GRID_GRADIENT = re.compile(
    r"^\s*radial-gradient\(\s*var\(--dot\)\s+[^,]+,\s*transparent\s+[^)]+\)\s*$", re.I
)
RE_RAW_TIMING = re.compile(r"(?<![a-zA-Z0-9_.-])(?:\d*\.\d+|\d+)m?s\b")
RE_VAR_REF = re.compile(r"var\(\s*(--[a-zA-Z0-9_-]+)")
RE_VAR_DECL = re.compile(r"(--[a-zA-Z0-9_-]+)\s*:")
RE_WORD = re.compile(r"\b[a-zA-Z]+\b")

RE_INLINE_STYLE_ATTR = re.compile(
    r"""\bstyle\s*=\s*(?:"([^"]*)"|'([^']*)'|`([^`]*)`)""", re.S
)
RE_INLINE_COLOR_PROP = re.compile(
    r"""(?:^|[;\s])(color|background|background-color|border-color|"""
    r"""border-top-color|border-right-color|border-bottom-color|border-left-color|"""
    r"""outline-color|fill|stroke|caret-color|accent-color|stop-color)\s*:""",
    re.I,
)
RE_DOM_COLOR_ASSIGN = re.compile(
    r"""\.style\s*\.\s*(?:color|background|backgroundColor|borderColor|"""
    r"""borderTopColor|borderRightColor|borderBottomColor|borderLeftColor|"""
    r"""outlineColor|fill|stroke|caretColor|accentColor)\s*=|"""
    r"""\.style\s*\.\s*setProperty\(\s*['"](?:color|background|background-color|"""
    r"""border-color|outline-color|fill|stroke|caret-color|accent-color)['"]"""
)
RE_TS_RUNTIME_VAR = re.compile(
    r"""\.style\s*\.\s*setProperty\(\s*['"](--[a-zA-Z0-9_-]+)['"]|"""
    r"""\bstyle\s*=\s*["'`][^"'`]*?(--[a-zA-Z0-9_-]+)\s*:"""
)
RE_SVG_COLOR_ATTR = re.compile(
    r"""\b(?:fill|stroke|stop-color)\s*=\s*["']([^"']+)["']""", re.I
)


# 8. legacy-class: DS v1 `.btn.primary` / `.btn.ghost` / `.btn.danger` were replaced by
# `.btn--primary` / `.btn--ghost` / `.btn--danger` in DS v2.
LEGACY_CLASS_TOKENS: dict[str, str] = {
    "primary": "btn--primary",
    "ghost": "btn--ghost",
    "danger": "btn--danger",
}
RE_CLASS_ATTR_START = re.compile(r"""(?<![\w-])class\s*=\s*(["'])""")
RE_CSS_COMPOUND = re.compile(r"(?:\.[A-Za-z0-9_-]+)+")
_CLASS_ATTR_MAX = 4000


@dataclass(frozen=True)
class Violation:
    file: str
    rule: str
    line: int
    message: str
    snippet: str

    def key(self) -> tuple[str, str, str]:
        return (self.file, self.rule, self.snippet)

    def to_baseline_dict(self) -> dict[str, object]:
        return {
            "file": self.file,
            "rule": self.rule,
            "line": self.line,
            "snippet": self.snippet,
        }


def _strip_css_comments_keep_lines(text: str) -> str:
    return re.sub(
        r"/\*.*?\*/",
        lambda m: re.sub(r"[^\n]", " ", m.group(0)),
        text,
        flags=re.S,
    )


def _line_of(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _snippet_at(lines: list[str], line_no: int) -> str:
    if 1 <= line_no <= len(lines):
        return " ".join(lines[line_no - 1].strip().split())[:160]
    return ""


def _strip_var_names_and_urls(val: str) -> str:
    out = re.sub(r"\burl\([^)]*\)", "url()", val)
    out = re.sub(r"\bvar\(\s*--[a-zA-Z0-9_-]+", "var(", out)
    out = re.sub(r'"[^"]*"|\'[^\']*\'', '""', out)
    return out


def _iter_css_blocks(css_nc: str) -> list[tuple[str, int, str, int]]:
    """Return leaf CSS rule blocks as (selector, selector_offset, body, body_offset)."""
    blocks: list[tuple[str, int, str, int]] = []
    stack: list[tuple[str, int, int, bool]] = []
    header_start = 0
    i = 0
    n = len(css_nc)
    in_str: str | None = None

    while i < n:
        ch = css_nc[i]
        if in_str:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == in_str:
                in_str = None
            i += 1
            continue
        if ch in ('"', "'"):
            in_str = ch
            i += 1
            continue
        if ch == "{":
            if stack:
                # Mark enclosing block as container (e.g. @media)
                sel, s_off, b_off, _ = stack[-1]
                stack[-1] = (sel, s_off, b_off, True)
            sel = css_nc[header_start:i].strip()
            stack.append((sel, header_start, i + 1, False))
            header_start = i + 1
        elif ch == "}":
            if stack:
                sel, s_off, b_off, has_nested = stack.pop()
                if not has_nested:
                    blocks.append((sel, s_off, css_nc[b_off:i], b_off))
            header_start = i + 1
        elif ch == ";" and not stack:
            header_start = i + 1
        i += 1
    return blocks


def _iter_css_declarations(body: str, body_offset: int) -> list[tuple[str, str, int]]:
    """Split a CSS rule body into (prop, value, prop_offset)."""
    decls: list[tuple[str, str, int]] = []
    start = 0
    paren = 0
    in_str: str | None = None
    n = len(body)
    for i, ch in enumerate(body):
        if in_str:
            if ch == "\\" and i + 1 < n:
                continue
            if ch == in_str:
                in_str = None
            continue
        if ch in ('"', "'"):
            in_str = ch
        elif ch == "(":
            paren += 1
        elif ch == ")" and paren > 0:
            paren -= 1
        elif ch == ";" and paren == 0:
            chunk = body[start:i]
            if ":" in chunk:
                colon = chunk.index(":")
                prop = chunk[:colon].strip()
                val = chunk[colon + 1 :].strip()
                if prop:
                    ws_lead = len(chunk) - len(chunk.lstrip())
                    decls.append((prop, val, body_offset + start + ws_lead))
            start = i + 1
    tail = body[start:].strip()
    if ":" in tail:
        colon = tail.index(":")
        prop = tail[:colon].strip()
        val = tail[colon + 1 :].strip()
        if prop:
            ws_lead = len(body[start:]) - len(body[start:].lstrip())
            decls.append((prop, val, body_offset + start + ws_lead))
    return decls


def _scan_ts_tokens(text: str) -> tuple[str, list[tuple[int, str]]]:
    """Return (code_without_comments_preserving_lines, [(offset, literal_text)])."""
    out: list[str] = []
    literals: list[tuple[int, str]] = []
    n = len(text)
    i = 0

    def emit_blank(ch: str) -> str:
        return "\n" if ch == "\n" else " "

    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        # Line comment
        if ch == "/" and nxt == "/":
            while i < n and text[i] != "\n":
                out.append(" ")
                i += 1
            continue
        # Block comment
        if ch == "/" and nxt == "*":
            out.append("  ")
            i += 2
            while i < n - 1 and not (text[i] == "*" and text[i + 1] == "/"):
                out.append(emit_blank(text[i]))
                i += 1
            if i < n:
                out.append(" ")
                i += 1
            if i < n:
                out.append(" ")
                i += 1
            continue
        # Quoted strings or template literal
        if ch in ('"', "'", "`"):
            quote = ch
            lit_start = i + 1
            buf: list[str] = []
            out.append(ch)
            i += 1
            if quote == "`":
                brace_depth = 0
                seg_start = i
                while i < n:
                    c = text[i]
                    if c == "\\" and i + 1 < n:
                        if brace_depth == 0:
                            buf.append(text[i : i + 2])
                        out.append(text[i])
                        out.append(text[i + 1])
                        i += 2
                        continue
                    if brace_depth == 0 and c == "$" and i + 1 < n and text[i + 1] == "{":
                        if buf:
                            literals.append((seg_start, "".join(buf)))
                            buf = []
                        brace_depth = 1
                        out.append("${")
                        i += 2
                        continue
                    if brace_depth > 0:
                        if c == "{":
                            brace_depth += 1
                        elif c == "}":
                            brace_depth -= 1
                            if brace_depth == 0:
                                seg_start = i + 1
                        out.append(c)
                        i += 1
                        continue
                    if c == "`":
                        if buf:
                            literals.append((seg_start, "".join(buf)))
                        out.append("`")
                        i += 1
                        break
                    buf.append(c)
                    out.append(c)
                    i += 1
            else:
                while i < n:
                    c = text[i]
                    out.append(c)
                    if c == "\\" and i + 1 < n:
                        buf.append(text[i : i + 2])
                        i += 2
                        continue
                    if c == quote:
                        literals.append((lit_start, "".join(buf)))
                        i += 1
                        break
                    if c == "\n":
                        break
                    buf.append(c)
                    i += 1
            continue

        out.append(ch)
        i += 1

    return "".join(out), literals


def _collect_declared_vars(tokens_path: Path, css_path: Path, ts_paths: list[Path]) -> tuple[set[str], set[str], set[str]]:
    tokens_vars: set[str] = set()
    if tokens_path.is_file():
        tok_nc = _strip_css_comments_keep_lines(tokens_path.read_text(encoding="utf-8"))
        tokens_vars.update(RE_VAR_DECL.findall(tok_nc))

    css_vars: set[str] = set()
    if css_path.is_file():
        css_nc = _strip_css_comments_keep_lines(css_path.read_text(encoding="utf-8"))
        css_vars.update(RE_VAR_DECL.findall(css_nc))

    runtime_vars: set[str] = set(BUILTIN_RUNTIME_VARS)
    for ts_path in ts_paths:
        code_nc, _ = _scan_ts_tokens(ts_path.read_text(encoding="utf-8"))
        for m in RE_TS_RUNTIME_VAR.finditer(code_nc):
            var_name = m.group(1) or m.group(2)
            if var_name:
                runtime_vars.add(var_name)

    return tokens_vars, css_vars, runtime_vars


def lint_components_css(
    css_path: Path,
    tokens_vars: set[str],
    css_vars: set[str],
    runtime_vars: set[str],
    repo_root: Path,
) -> list[Violation]:
    raw = css_path.read_text(encoding="utf-8")
    lines = raw.splitlines()
    css_nc = _strip_css_comments_keep_lines(raw)
    rel = css_path.relative_to(repo_root).as_posix()
    declared = tokens_vars | css_vars | runtime_vars
    violations: list[Violation] = []
    seen_line_rule: set[tuple[int, str, str]] = set()

    def add(rule: str, line_no: int, message: str) -> None:
        sig = (line_no, rule, message)
        if sig in seen_line_rule:
            return
        seen_line_rule.add(sig)
        violations.append(
            Violation(
                file=rel,
                rule=rule,
                line=line_no,
                message=message,
                snippet=_snippet_at(lines, line_no),
            )
        )

    for sel, _sel_off, body, body_off in _iter_css_blocks(css_nc):
        sel_clean = " ".join(sel.split())
        is_wordmark = "wordmark" in sel_clean.lower()
        is_hover = ":hover" in sel_clean

        for prop, val, prop_off in _iter_css_declarations(body, body_off):
            prop_l = prop.lower()
            line_no = _line_of(css_nc, prop_off)
            val_no_url_var = _strip_var_names_and_urls(val)

            # 1. raw-color
            if not is_wordmark:
                for hm in RE_HEX_COLOR.finditer(val_no_url_var):
                    add("raw-color", line_no, f"Raw hex color `{hm.group(0)}` in `{prop}`")
                for fm in RE_FUNC_COLOR.finditer(val_no_url_var):
                    add(
                        "raw-color",
                        line_no,
                        f"Raw functional color `{fm.group(0).rstrip('(')}()` in `{prop}`",
                    )
                if prop_l in COLOR_CSS_PROPS or prop_l.startswith("--"):
                    for wm in RE_WORD.finditer(val_no_url_var):
                        if wm.group(0).lower() in CSS_NAMED_COLORS:
                            add(
                                "raw-color",
                                line_no,
                                f"Raw named CSS color `{wm.group(0)}` in `{prop}`",
                            )

            # 4. raw-timing
            if prop_l in TIMING_CSS_PROPS:
                val_no_var_calls = re.sub(r"\bvar\([^)]*\)", "var()", val)
                for tm in RE_RAW_TIMING.finditer(val_no_var_calls):
                    add(
                        "raw-timing",
                        line_no,
                        f"Raw timing `{tm.group(0)}` in `{prop}`; use var(--dur-*)",
                    )

            # 5. undefined-css-var
            for vm in RE_VAR_REF.finditer(val):
                vname = vm.group(1)
                if vname not in declared:
                    add(
                        "undefined-css-var",
                        line_no,
                        f"Undefined CSS custom property `{vname}`",
                    )

            # 6. css-gradient
            if not is_wordmark and not (
                prop_l == "background-image" and RE_DOT_GRID_GRADIENT.match(val)
            ):
                for gm in RE_GRADIENT.finditer(val):
                    add(
                        "css-gradient",
                        line_no,
                        f"CSS gradient `{gm.group(0).rstrip('(')}` is disallowed outside brand wordmark",
                    )

            # 7. hover-background-token
            if is_hover and prop_l in ("background", "background-color"):
                norm_val = re.sub(r"\s*!important\s*$", "", val, flags=re.I).strip()
                if norm_val != "var(--hover)":
                    add(
                        "hover-background-token",
                        line_no,
                        f":hover `{prop}` must be `var(--hover)`, found `{norm_val}`",
                    )

    violations.sort(key=lambda v: (v.line, v.rule, v.message))
    return violations


def lint_ts_file(
    ts_path: Path,
    tokens_vars: set[str],
    css_vars: set[str],
    runtime_vars: set[str],
    repo_root: Path,
    legacy_css: dict[str, tuple[bool, frozenset[str]]] | None = None,
) -> list[Violation]:
    raw = ts_path.read_text(encoding="utf-8")
    lines = raw.splitlines()
    code_nc, literals = _scan_ts_tokens(raw)
    rel = ts_path.relative_to(repo_root).as_posix()
    is_brand = ts_path.resolve() == BRAND_TS.resolve()
    local_vars: set[str] = set()
    for m in RE_TS_RUNTIME_VAR.finditer(code_nc):
        vn = m.group(1) or m.group(2)
        if vn:
            local_vars.add(vn)
    declared = tokens_vars | css_vars | runtime_vars | local_vars

    violations: list[Violation] = []
    seen_line_rule: set[tuple[int, str, str]] = set()

    def add(rule: str, line_no: int, message: str) -> None:
        sig = (line_no, rule, message)
        if sig in seen_line_rule:
            return
        seen_line_rule.add(sig)
        violations.append(
            Violation(
                file=rel,
                rule=rule,
                line=line_no,
                message=message,
                snippet=_snippet_at(lines, line_no),
            )
        )

    if not is_brand:
        # 2. inline-color-style (DOM style property assignments / setProperty)
        for m in RE_DOM_COLOR_ASSIGN.finditer(code_nc):
            add(
                "inline-color-style",
                _line_of(code_nc, m.start()),
                "Inline DOM color style assignment; use CSS classes instead",
            )

        # 2. inline-color-style (HTML style="..." attributes)
        for m in RE_INLINE_STYLE_ATTR.finditer(code_nc):
            style_val = m.group(1) if m.group(1) is not None else (m.group(2) if m.group(2) is not None else m.group(3) or "")
            attr_line = _line_of(code_nc, m.start())
            if RE_INLINE_COLOR_PROP.search(style_val):
                add(
                    "inline-color-style",
                    attr_line,
                    f"Inline style sets color property (`{style_val.strip()[:60]}`)",
                )
            for wm in RE_WORD.finditer(_strip_var_names_and_urls(style_val)):
                if wm.group(0).lower() in CSS_NAMED_COLORS:
                    add(
                        "raw-color",
                        attr_line,
                        f"Raw named CSS color `{wm.group(0)}` in inline style",
                    )

        # Named color in SVG fill/stroke/stop-color attributes
        for m in RE_SVG_COLOR_ATTR.finditer(code_nc):
            sval = m.group(1).strip()
            ln = _line_of(code_nc, m.start())
            for wm in RE_WORD.finditer(_strip_var_names_and_urls(sval)):
                if wm.group(0).lower() in CSS_NAMED_COLORS:
                    add("raw-color", ln, f"Raw named SVG color `{wm.group(0)}`")

    # Inspect string literals and template text chunks
    for off, lit in literals:
        # 3. ui-dash (catalog + non-comment string literals)
        for dm in re.finditer(r"[\u2014\u2013]", lit):
            ln = _line_of(raw, off + dm.start())
            kind = "em dash (\\u2014)" if dm.group(0) == "\u2014" else "en dash (\\u2013)"
            add("ui-dash", ln, f"Disallowed {kind} in string literal")

        if not is_brand:
            # Skip SVG icon <use href="#..."> or CSS url(#...) fragments when scanning hex
            lit_for_hex = re.sub(r"""(?:xlink:)?href\s*=\s*["'][^"']*["']""", " ", lit)
            lit_for_hex = re.sub(r"""url\(\s*#[^)]*\)""", " ", lit_for_hex)
            for hm in RE_HEX_COLOR.finditer(lit_for_hex):
                ln = _line_of(raw, off + hm.start())
                add("raw-color", ln, f"Raw hex color `{hm.group(0)}` in TS literal")
            for fm in RE_FUNC_COLOR.finditer(lit):
                ln = _line_of(raw, off + fm.start())
                add(
                    "raw-color",
                    ln,
                    f"Raw functional color `{fm.group(0).rstrip('(')}()` in TS literal",
                )

    # 8. legacy-class (removed DS v1 button modifiers inside class="..." attributes)
    if legacy_css is None:
        legacy_css = legacy_class_css_context(COMPONENTS_CSS)
    # Scan the raw text with only whole-line comments blanked: _scan_ts_tokens can drift on
    # regex literals, and this rule needs exact line numbers.
    legacy_src = _blank_line_comments(raw)
    for off, tok in find_legacy_class_tokens(legacy_src, legacy_css):
        add(
            "legacy-class",
            _line_of(legacy_src, off),
            f"Removed DS v1 class `{tok}` in class attribute; use `{LEGACY_CLASS_TOKENS[tok]}`",
        )

    # 5. undefined-css-var in TS
    for vm in RE_VAR_REF.finditer(code_nc):
        vname = vm.group(1)
        if vname not in declared:
            add(
                "undefined-css-var",
                _line_of(code_nc, vm.start()),
                f"Undefined CSS custom property `{vname}`",
            )

    violations.sort(key=lambda v: (v.line, v.rule, v.message))
    return violations


def legacy_class_css_context(css_path: Path) -> dict[str, tuple[bool, frozenset[str]]]:
    """For each legacy token: (defined standalone in CSS, classes it is compounded with)."""
    standalone: dict[str, bool] = {tok: False for tok in LEGACY_CLASS_TOKENS}
    partners: dict[str, set[str]] = {tok: set() for tok in LEGACY_CLASS_TOKENS}
    if css_path.is_file():
        css_nc = _strip_css_comments_keep_lines(css_path.read_text(encoding="utf-8"))
        for sel, _s_off, _body, _b_off in _iter_css_blocks(css_nc):
            if sel.lstrip().startswith("@"):
                continue
            sel_no_str = re.sub(r'"[^"]*"|\'[^\']*\'|\[[^\]]*\]', " ", sel)
            for cm in RE_CSS_COMPOUND.finditer(sel_no_str):
                classes = [c for c in cm.group(0).split(".") if c]
                for tok in LEGACY_CLASS_TOKENS:
                    if tok in classes:
                        others = [c for c in classes if c != tok]
                        if others:
                            partners[tok].update(others)
                        else:
                            standalone[tok] = True
    return {tok: (standalone[tok], frozenset(partners[tok])) for tok in LEGACY_CLASS_TOKENS}


def _blank_line_comments(text: str) -> str:
    """Blank `//` and `/* */` comments that start a line (length and newlines preserved)."""
    blank = lambda m: re.sub(r"[^\n]", " ", m.group(0))  # noqa: E731
    out = re.sub(r"(?m)^[ \t]*/\*.*?\*/", blank, text, flags=re.S)
    return re.sub(r"(?m)^[ \t]*//[^\n]*", blank, out)


def _skip_quoted(code: str, i: int, quote: str) -> int:
    """i points just past an opening quote; return the index just past the closing quote."""
    n = len(code)
    while i < n:
        c = code[i]
        if c == "\\":
            i += 2
            continue
        if c == quote or (c == "\n" and quote != "`"):
            return i + 1
        i += 1
    return n


def _read_template_expr(code: str, i: int, parts: list[tuple[int, str]]) -> int:
    """i points just past `${`; collect plain string literals of the expression into parts.

    Nested template literals contribute their text only when they hold no markup
    (`<` or `=`), so `${on ? `primary` : ""}` counts but a nested `<button class=...>`
    template does not (its own class attribute is scanned separately).
    """
    n = len(code)
    depth = 1
    while i < n:
        c = code[i]
        if c in ('"', "'"):
            end = _skip_quoted(code, i + 1, c)
            parts.append((i + 1, code[i + 1 : max(i + 1, end - 1)]))
            i = end
            continue
        if c == "`":
            end = _skip_template(code, i + 1)
            inner = code[i + 1 : max(i + 1, end - 1)]
            if "<" not in inner and "=" not in inner and "${" not in inner:
                parts.append((i + 1, inner))
            i = end
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return n


def _skip_template(code: str, i: int) -> int:
    """i points just past an opening backtick; return the index just past the closing one."""
    n = len(code)
    while i < n:
        c = code[i]
        if c == "\\":
            i += 2
            continue
        if c == "`":
            return i + 1
        if c == "$" and i + 1 < n and code[i + 1] == "{":
            i = _read_template_expr(code, i + 2, [])
            continue
        i += 1
    return n


def iter_class_attr_tokens(code: str) -> list[list[tuple[int, str]]]:
    """Return the class tokens of every `class="..."` attribute as [(offset, token), ...].

    Static text is split on whitespace; `${...}` expressions contribute the tokens of
    their string literals (both branches of a ternary, for example).
    """
    attrs: list[list[tuple[int, str]]] = []
    n = len(code)
    for m in RE_CLASS_ATTR_START.finditer(code):
        quote = m.group(1)
        i = m.end()
        limit = min(n, i + _CLASS_ATTR_MAX)
        parts: list[tuple[int, str]] = []
        seg_start = i
        closed = False
        while i < limit:
            c = code[i]
            if c == "\\":
                i += 2
                continue
            if c == quote:
                parts.append((seg_start, code[seg_start:i]))
                closed = True
                break
            if c in ("`", "<", ">", "\n"):
                break
            if c == "$" and i + 1 < n and code[i + 1] == "{":
                parts.append((seg_start, code[seg_start:i]))
                i = _read_template_expr(code, i + 2, parts)
                seg_start = i
                continue
            i += 1
        if not closed:
            continue
        tokens = [
            (off + tm.start(), tm.group(0))
            for off, text in parts
            for tm in re.finditer(r"[^\s\"'`]+", text)
        ]
        if tokens:
            attrs.append(tokens)
    return attrs


def find_legacy_class_tokens(
    code: str, css_ctx: dict[str, tuple[bool, frozenset[str]]]
) -> list[tuple[int, str]]:
    """Return (offset, token) for removed DS v1 class tokens in class attributes."""
    hits: list[tuple[int, str]] = []
    for tokens in iter_class_attr_tokens(code):
        names = {tok for _off, tok in tokens}
        for off, tok in tokens:
            if tok not in LEGACY_CLASS_TOKENS:
                continue
            standalone, partners = css_ctx.get(tok, (False, frozenset()))
            if standalone or names & partners:
                continue
            # Flag the removed v1 `.btn.<tok>` compound, and any use of a token that has
            # no v2 meaning at all. `danger` keeps v2 compounds (.banner.danger, ...), so a
            # stray `danger` next to an unrelated class is not reported here.
            if "btn" in names or not partners:
                hits.append((off, tok))
    return hits


def collect_violations(repo_root: Path = REPO_ROOT) -> list[Violation]:
    tokens_path = repo_root / "src" / "design-system" / "tokens.css"
    css_path = repo_root / "src" / "design-system" / "components.css"
    ts_paths = sorted((repo_root / "src").rglob("*.ts"))
    tokens_vars, css_vars, runtime_vars = _collect_declared_vars(tokens_path, css_path, ts_paths)
    legacy_css = legacy_class_css_context(css_path)

    all_violations: list[Violation] = []
    if css_path.is_file():
        all_violations.extend(
            lint_components_css(css_path, tokens_vars, css_vars, runtime_vars, repo_root)
        )
    for ts_path in ts_paths:
        all_violations.extend(
            lint_ts_file(ts_path, tokens_vars, css_vars, runtime_vars, repo_root, legacy_css)
        )
    all_violations.sort(key=lambda v: (v.file, v.line, v.rule, v.message))
    return all_violations


def load_baseline(path: Path) -> list[dict[str, object]]:
    if not path.is_file():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict) and isinstance(data.get("violations"), list):
        return data["violations"]
    if isinstance(data, list):
        return data
    raise ValueError(f"Invalid baseline format in {path}")


def _baseline_key(entry: dict[str, object]) -> tuple[str, str, str]:
    return (
        str(entry.get("file", "")),
        str(entry.get("rule", "")),
        str(entry.get("snippet", "")),
    )


def filter_new_violations(
    violations: list[Violation], baseline_entries: list[dict[str, object]]
) -> tuple[list[Violation], list[Violation]]:
    remaining_counts = Counter(_baseline_key(e) for e in baseline_entries)
    baselined: list[Violation] = []
    new_violations: list[Violation] = []
    for v in violations:
        k = v.key()
        if remaining_counts[k] > 0:
            remaining_counts[k] -= 1
            baselined.append(v)
        else:
            new_violations.append(v)
    return new_violations, baselined


def write_baseline(path: Path, violations: list[Violation]) -> tuple[bool, str]:
    new_entries = [v.to_baseline_dict() for v in violations]
    if path.is_file():
        existing = load_baseline(path)
        existing_counts = Counter(_baseline_key(e) for e in existing)
        new_counts = Counter(_baseline_key(e) for e in new_entries)
        extra = new_counts - existing_counts
        if len(new_entries) > len(existing) or extra:
            sample = ", ".join(f"{f} [{r}]" for (f, r, _) in list(extra.keys())[:3])
            return (
                False,
                f"Refusing to grow baseline ({len(existing)} -> {len(new_entries)}); "
                f"new violation(s) found: {sample or 'count increased'}",
            )
    payload = {
        "version": 1,
        "count": len(new_entries),
        "violations": new_entries,
    }
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return True, f"Wrote {len(new_entries)} baseline entries to {path.relative_to(REPO_ROOT)}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Satz Design System v2 linter")
    parser.add_argument("--json", action="store_true", help="Emit JSON report")
    parser.add_argument(
        "--baseline",
        type=Path,
        default=DEFAULT_BASELINE,
        help="Path to baseline JSON file",
    )
    parser.add_argument(
        "--write-baseline",
        action="store_true",
        help="Write/shrink baseline JSON (fails if any new violation is present)",
    )
    args = parser.parse_args(argv)

    violations = collect_violations(REPO_ROOT)

    if args.write_baseline:
        ok, msg = write_baseline(args.baseline, violations)
        if args.json:
            print(json.dumps({"ok": ok, "message": msg, "count": len(violations)}, indent=2))
        else:
            stream = sys.stdout if ok else sys.stderr
            print(f"[design_lint] {msg}", file=stream)
        return 0 if ok else 1

    baseline_entries = load_baseline(args.baseline)
    new_violations, baselined = filter_new_violations(violations, baseline_entries)
    ok = len(new_violations) == 0

    if args.json:
        print(
            json.dumps(
                {
                    "ok": ok,
                    "new_count": len(new_violations),
                    "baseline_count": len(baseline_entries),
                    "matched_baseline_count": len(baselined),
                    "violations": [asdict(v) for v in new_violations],
                },
                indent=2,
            )
        )
    else:
        if ok:
            print(
                f"[design_lint] PASS: 0 new violations "
                f"({len(baselined)} matched in baseline of {len(baseline_entries)})."
            )
        else:
            print(
                f"[design_lint] FAIL: {len(new_violations)} new violation(s) "
                f"({len(baselined)} baselined):"
            )
            for v in new_violations:
                print(f"  {v.file}:{v.line} [{v.rule}] {v.message}")

    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
