#!/usr/bin/env python3
"""Validate `docs/design/COMPONENTS.yaml` against CSS and TypeScript sources.

Checks enforced:
  1. Valid schema (`version`, `components` list) and unique component `id`.
  2. Required fields on every entry (`id`, `layer`, `classes`, `prototype`,
     `owner`, `status`) with allowed `layer` and `status` values.
  3. Non-empty `states` list on v2 atoms and molecules (`status` in v2-*).
  4. Prototype paths and `#anchor` ids exist inside `docs/design/v2/`.
  5. Every CSS class selector in `src/design-system/components.css` is covered.
  6. No class registered as `deprecated` is referenced in `src/**/*.ts`.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
REGISTRY_PATH = REPO_ROOT / "docs" / "design" / "COMPONENTS.yaml"
COMPONENTS_CSS = REPO_ROOT / "src" / "design-system" / "components.css"

REQUIRED_FIELDS = ("id", "layer", "classes", "prototype", "owner", "status")
VALID_LAYERS = frozenset({"atom", "molecule", "organism", "screen"})
VALID_STATUSES = frozenset({"v1-legacy", "v2-building", "v2-done", "deprecated"})

RE_CLASS_ATTR = re.compile(r"""\bclass\s*=\s*(?:"([^"]*)"|'([^']*)'|`([^`]*)`)""", re.S)
RE_CLASSLIST_CALL = re.compile(
    r"""\.classList\s*\.\s*(?:add|remove|toggle|contains|replace)\s*\(([^)]+)\)""",
    re.S,
)
RE_CLASSNAME_ASSIGN = re.compile(r"""\.className\s*(?:\+?=)\s*([^;\n]+)""")
RE_QUOTED_STR = re.compile(r"""["']([^"'\n]+)["']""")


def _strip_css_comments_keep_lines(text: str) -> str:
    return re.sub(
        r"/\*.*?\*/",
        lambda m: re.sub(r"[^\n]", " ", m.group(0)),
        text,
        flags=re.S,
    )


def extract_css_selector_classes(css_path: Path) -> dict[str, int]:
    """Return {.classname: first_line} for every selector class in `css_path`."""
    raw = css_path.read_text(encoding="utf-8")
    css_nc = _strip_css_comments_keep_lines(raw)
    classes: dict[str, int] = {}
    stack: list[tuple[str, int, int, bool]] = []
    hdr_start = 0
    in_str: str | None = None
    i = 0
    n = len(css_nc)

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
                s, so, bo, _ = stack[-1]
                stack[-1] = (s, so, bo, True)
            sel = css_nc[hdr_start:i]
            stack.append((sel, hdr_start, i + 1, False))
            hdr_start = i + 1
        elif ch == "}":
            if stack:
                sel, so, _bo, _has_nested = stack.pop()
                if not sel.lstrip().startswith("@"):
                    for m in re.finditer(r"\.([a-zA-Z_-][a-zA-Z0-9_-]*)", sel):
                        cls = "." + m.group(1)
                        if cls not in classes:
                            classes[cls] = css_nc.count("\n", 0, so + m.start()) + 1
            hdr_start = i + 1
        elif ch == ";" and not stack:
            header_reset = i + 1
            hdr_start = header_reset
        i += 1
    return classes


def _strip_ts_comments_keep_lines(text: str) -> str:
    """Strip // and /* */ comments outside string/template literals, preserving newlines."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_quote: str | None = None
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if in_quote:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == in_quote:
                in_quote = None
            i += 1
            continue
        if ch == "/" and nxt == "/":
            while i < n and text[i] != "\n":
                out.append(" ")
                i += 1
            continue
        if ch == "/" and nxt == "*":
            out.append("  ")
            i += 2
            while i < n - 1 and not (text[i] == "*" and text[i + 1] == "/"):
                out.append("\n" if text[i] == "\n" else " ")
                i += 1
            if i < n:
                out.append(" ")
                i += 1
            if i < n:
                out.append(" ")
                i += 1
            continue
        if ch in ('"', "'", "`"):
            in_quote = ch
        out.append(ch)
        i += 1
    return "".join(out)


def _extract_class_tokens_from_attr(expr: str) -> list[str]:
    """Parse static class words and quoted tokens inside balanced ${...} chunks."""
    tokens: list[str] = []
    i = 0
    n = len(expr)
    static_buf: list[str] = []

    def flush_static() -> None:
        chunk = "".join(static_buf)
        static_buf.clear()
        for word in chunk.split():
            if re.fullmatch(r"[a-zA-Z_-][a-zA-Z0-9_-]*", word):
                tokens.append("." + word)

    while i < n:
        if expr[i] == "$" and i + 1 < n and expr[i + 1] == "{":
            flush_static()
            i += 2
            depth = 1
            inner_start = i
            in_q: str | None = None
            while i < n and depth > 0:
                c = expr[i]
                if in_q:
                    if c == "\\" and i + 1 < n:
                        i += 2
                        continue
                    if c == in_q:
                        in_q = None
                    i += 1
                    continue
                if c in ('"', "'", "`"):
                    in_q = c
                elif c == "{":
                    depth += 1
                elif c == "}":
                    depth -= 1
                    if depth == 0:
                        inner = expr[inner_start:i]
                        for qm in RE_QUOTED_STR.finditer(inner):
                            for w in qm.group(1).split():
                                if re.fullmatch(r"[a-zA-Z_-][a-zA-Z0-9_-]*", w):
                                    tokens.append("." + w)
                        i += 1
                        break
                i += 1
        else:
            static_buf.append(expr[i])
            i += 1

    flush_static()
    return tokens


def extract_ts_class_usages(ts_path: Path, repo_root: Path) -> list[tuple[str, str, int]]:
    """Return [(cls_name, rel_file, line_no), ...] for CSS class usages in `ts_path`."""
    raw = _strip_ts_comments_keep_lines(ts_path.read_text(encoding="utf-8"))
    rel = ts_path.relative_to(repo_root).as_posix()
    usages: list[tuple[str, str, int]] = []

    for m in RE_CLASS_ATTR.finditer(raw):
        val = m.group(1) if m.group(1) is not None else (m.group(2) if m.group(2) is not None else m.group(3) or "")
        line_no = raw.count("\n", 0, m.start()) + 1
        for tok in _extract_class_tokens_from_attr(val):
            usages.append((tok, rel, line_no))

    for pat in (RE_CLASSLIST_CALL, RE_CLASSNAME_ASSIGN):
        for m in pat.finditer(raw):
            line_no = raw.count("\n", 0, m.start()) + 1
            for qm in RE_QUOTED_STR.finditer(m.group(1)):
                for word in qm.group(1).split():
                    if re.fullmatch(r"[a-zA-Z_-][a-zA-Z0-9_-]*", word):
                        usages.append(("." + word, rel, line_no))

    return usages


def validate_registry(
    repo_root: Path = REPO_ROOT,
    registry_path: Path = REGISTRY_PATH,
    css_path: Path = COMPONENTS_CSS,
) -> dict[str, object]:
    errors: list[str] = []
    if not registry_path.is_file():
        return {"ok": False, "errors": [f"Missing registry file: {registry_path}"], "stats": {}}

    data = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("components"), list):
        return {
            "ok": False,
            "errors": [f"{registry_path}: root must be a mapping containing a `components` list"],
            "stats": {},
        }

    entries = data["components"]
    seen_ids: set[str] = set()
    registered_classes: set[str] = set()
    deprecated_classes: dict[str, str] = {}
    proto_cache: dict[Path, set[str]] = {}

    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            errors.append(f"components[{idx}]: entry must be a mapping")
            continue

        cid = str(entry.get("id", f"<index:{idx}>"))
        for field in REQUIRED_FIELDS:
            val = entry.get(field)
            if val is None or (isinstance(val, (str, list)) and len(val) == 0):
                errors.append(f"{cid}: missing required field `{field}`")

        if cid in seen_ids:
            errors.append(f"{cid}: duplicate component id")
        seen_ids.add(cid)

        layer = entry.get("layer")
        if layer is not None and layer not in VALID_LAYERS:
            errors.append(f"{cid}: invalid layer `{layer}` (expected one of {sorted(VALID_LAYERS)})")

        status = entry.get("status")
        if status is not None and status not in VALID_STATUSES:
            errors.append(f"{cid}: invalid status `{status}` (expected one of {sorted(VALID_STATUSES)})")

        if layer in ("atom", "molecule") and status in ("v2-building", "v2-done"):
            states = entry.get("states")
            if not isinstance(states, list) or len(states) == 0:
                errors.append(f"{cid}: v2 {layer} must define non-empty `states` list")
            else:
                for st in states:
                    if not isinstance(st, dict) or not isinstance(st.get("name"), str) or not st["name"].strip():
                        errors.append(f"{cid}: every state must be a mapping with string `name` (quote YAML on/off booleans)")

        proto = entry.get("prototype")
        if isinstance(proto, str) and proto.strip():
            proto_path_str, _, anchor = proto.partition("#")
            proto_file = repo_root / proto_path_str
            if not proto_file.is_file():
                errors.append(f"{cid}: prototype file not found `{proto_path_str}`")
            elif proto_path_str.startswith("docs/design/v2/"):
                if not anchor:
                    errors.append(f"{cid}: v2 prototype `{proto}` must specify #anchor")
                else:
                    if proto_file not in proto_cache:
                        txt = proto_file.read_text(encoding="utf-8")
                        proto_cache[proto_file] = set(
                            re.findall(r"""\bid\s*=\s*["']([^"']+)["']""", txt)
                        )
                    if anchor not in proto_cache[proto_file]:
                        errors.append(f"{cid}: prototype anchor `#{anchor}` not found in `{proto_path_str}`")

        cls_list = entry.get("classes")
        if isinstance(cls_list, list):
            for c in cls_list:
                if not isinstance(c, str) or not c.strip():
                    errors.append(f"{cid}: invalid class entry `{c}`")
                    continue
                norm = c if c.startswith(".") else "." + c
                registered_classes.add(norm)
                if status == "deprecated":
                    deprecated_classes[norm] = cid

    css_classes = extract_css_selector_classes(css_path) if css_path.is_file() else {}
    unregistered = sorted((cls, ln) for cls, ln in css_classes.items() if cls not in registered_classes)
    for cls, ln in unregistered:
        errors.append(
            f"src/design-system/components.css:{ln}: class `{cls}` is not registered in docs/design/COMPONENTS.yaml"
        )

    deprecated_usages: list[tuple[str, str, str, int]] = []
    if deprecated_classes:
        for ts_path in sorted((repo_root / "src").rglob("*.ts")):
            for cls, rel, ln in extract_ts_class_usages(ts_path, repo_root):
                if cls in deprecated_classes:
                    deprecated_usages.append((cls, deprecated_classes[cls], rel, ln))
                    errors.append(
                        f"{rel}:{ln}: uses deprecated class `{cls}` (component `{deprecated_classes[cls]}`)"
                    )

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "stats": {
            "components": len(entries),
            "css_classes_total": len(css_classes),
            "registered_classes": len(registered_classes),
            "unregistered_classes": len(unregistered),
            "deprecated_classes": len(deprecated_classes),
            "deprecated_usages": len(deprecated_usages),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate docs/design/COMPONENTS.yaml registry")
    parser.add_argument("--json", action="store_true", help="Emit JSON summary")
    args = parser.parse_args(argv)

    result = validate_registry(REPO_ROOT, REGISTRY_PATH, COMPONENTS_CSS)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        st = result["stats"]
        if result["ok"]:
            print(
                f"[components_registry] PASS: {st.get('components', 0)} components, "
                f"{st.get('css_classes_total', 0)}/{st.get('css_classes_total', 0)} CSS classes registered, "
                f"{st.get('deprecated_usages', 0)} deprecated usages in src/."
            )
        else:
            print(f"[components_registry] FAIL: {len(result['errors'])} error(s):")
            for err in result["errors"]:
                print(f"  {err}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
