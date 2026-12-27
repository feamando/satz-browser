#!/usr/bin/env python3
"""Settings chat coverage gate (v0.7.11).

Fails when a Settings surface is not reachable from Settings chat. Source of truth on the UI side is `src/`:
`data-settings-accordion="<key>"` sections, `kb-*-section` / `kb-*-card` anchors, deep-link focus targets, the
`ShortcutHandlers` members of `src/keys.ts`, and the card kinds `src/chat.ts` renders. On the sidecar side: the tool
REGISTRY, the history/search setting defaults, and the map in `sidecar/satz_tools/settings_surface.py`.

Checks:
  (a) every Settings section key / anchor found in src/ has a surface entry; every settings-domain tool and every
      stored history/search setting is mapped; every keys.ts shortcut handler is in the shortcut list;
  (b) every entry names tools that exist in REGISTRY (Settings domains) and card kinds the frontend renders; every
      card kind a Settings tool can emit is rendered; every entry anchor exists in src/;
  (c) every entry has at least one fallback intent and one eval prompt, every eval prompt hits its entry's intents,
      every early-route entry has a fallback route, and the generated prompt block names every surface.

Usage: python3 scripts/settings_chat_coverage_check.py [--json]
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SIDECAR = ROOT / "sidecar"
if str(SIDECAR) not in sys.path:
    sys.path.insert(0, str(SIDECAR))

# Anchors that are not Settings surfaces of their own (layout chrome, sub-cards of a mapped surface).
IGNORED_ANCHORS: frozenset[str] = frozenset()


def _src_text() -> dict[str, str]:
    return {str(p.relative_to(ROOT)): p.read_text(encoding="utf-8") for p in sorted((ROOT / "src").rglob("*.ts"))}


def collect(src: dict[str, str]) -> dict[str, set[str]]:
    accordions: set[str] = set()
    anchors: set[str] = set()
    all_ids: set[str] = set()
    for text in src.values():
        accordions.update(re.findall(r'data-settings-accordion="([a-z0-9_-]+)"', text))
        all_ids.update(re.findall(r'id="([a-z][a-z0-9-]*)"', text))
        anchors.update(re.findall(r'id="(kb-[a-z0-9-]+-(?:section|card))"', text))
        anchors.update(re.findall(r'id="([a-z0-9-]+)"[^>]*data-focus-on-deeplink', text))
    anchors.update(re.findall(r'settingsScrollTarget\s*=\s*"([a-z0-9-]+)"', "\n".join(src.values())))
    chat = src.get("src/chat.ts", "")
    rendered = set(re.findall(r'c\.kind === "([a-z_]+_card)"', chat)) | {"settings_status_card"}
    keys_ts = src.get("src/keys.ts", "")
    m = re.search(r"export interface ShortcutHandlers \{(.*?)\n\}", keys_ts, re.S)
    handlers = set(re.findall(r"^\s*(on[A-Za-z]+)\??\s*:", m.group(1), re.M)) if m else set()
    return {"accordions": accordions, "anchors": anchors - IGNORED_ANCHORS, "all_ids": all_ids, "rendered": rendered, "handlers": handlers}


def emitted_card_kinds() -> set[str]:
    out: set[str] = set()
    for p in sorted((SIDECAR / "satz_tools").glob("*.py")):
        out.update(re.findall(r'"kind":\s*"([a-z_]+_card)"', p.read_text(encoding="utf-8")))
    return out


def run() -> list[str]:
    from satz_tools import REGISTRY, SETTINGS_UNIFIED_DOMAINS
    from satz_tools import fallback
    from satz_tools.settings_surface import (
        EARLY_ROUTE_ORDER,
        SHARED_CARD_KINDS,
        SURFACES,
        format_surface_prompt_block,
        surface_matches,
    )
    from satz_tools.settings_surface_tools import SHORTCUTS

    errors: list[str] = []
    src = _src_text()
    ui = collect(src)

    ids = [s.id for s in SURFACES]
    if len(ids) != len(set(ids)):
        errors.append(f"duplicate surface ids: {sorted({i for i in ids if ids.count(i) > 1})}")

    # (a) UI and sidecar sources -> surface entries
    mapped_sections = {k for s in SURFACES for k in s.ui_sections}
    mapped_anchors = {a for s in SURFACES for a in s.ui_anchors}
    for key in sorted(ui["accordions"] - mapped_sections):
        errors.append(f"(a) Settings section data-settings-accordion=\"{key}\" has no entry in settings_surface.py")
    for anc in sorted(ui["anchors"] - mapped_anchors):
        errors.append(f"(a) Settings anchor #{anc} has no entry in settings_surface.py (add it to an entry's ui_anchors)")
    settings_tools = {t.name for t in REGISTRY.list_tools(domains=SETTINGS_UNIFIED_DOMAINS)}
    mapped_tools = {t for s in SURFACES for t in s.tools}
    for name in sorted(settings_tools - mapped_tools):
        errors.append(f"(a) Settings chat tool {name} is not mapped to any surface (the model-facing map would omit it)")
    try:
        from satz_history import SETTINGS_DEFAULTS as HISTORY_DEFAULTS

        mapped_keys = {k for s in SURFACES for k in s.settings_keys}
        for key in sorted(set(HISTORY_DEFAULTS) - mapped_keys):
            errors.append(f"(a) History/search setting '{key}' (satz_history.SETTINGS_DEFAULTS) is not in any entry's settings_keys")
    except Exception as exc:  # pragma: no cover - import guard for minimal interpreters
        errors.append(f"(a) could not import satz_history.SETTINGS_DEFAULTS: {exc}")
    shortcut_handlers = {r["handler"] for r in SHORTCUTS}
    for h in sorted(ui["handlers"] - shortcut_handlers):
        errors.append(f"(a) src/keys.ts ShortcutHandlers.{h} has no row in settings_surface_tools.SHORTCUTS")
    for h in sorted(shortcut_handlers - ui["handlers"]):
        errors.append(f"(a) SHORTCUTS names handler {h} that src/keys.ts no longer has")

    # (b) entries -> registry tools, rendered cards, existing anchors
    rendered = ui["rendered"]
    for s in SURFACES:
        for t in s.tools:
            spec = REGISTRY.get(t)
            if spec is None:
                errors.append(f"(b) {s.id}: tool {t} is not in REGISTRY")
            elif spec.domain not in SETTINGS_UNIFIED_DOMAINS:
                errors.append(f"(b) {s.id}: tool {t} has domain {spec.domain!r}, not exposed to Settings chat")
        for w in s.chat_writes:
            if w not in s.tools:
                errors.append(f"(b) {s.id}: chat_writes names {w}, which is not in the entry's tools")
        for c in s.cards:
            if c not in rendered:
                errors.append(f"(b) {s.id}: card kind {c} is not rendered by src/chat.ts")
        for a in s.ui_anchors:
            if a not in ui["all_ids"]:
                errors.append(f"(b) {s.id}: anchor #{a} does not exist in src/")
        for k in s.ui_sections:
            if k not in ui["accordions"]:
                errors.append(f"(b) {s.id}: section {k!r} is not a data-settings-accordion key in src/")
    for c in sorted(emitted_card_kinds() - rendered):
        errors.append(f"(b) card kind {c} is emitted by a sidecar tool but not rendered by src/chat.ts")
    for c in SHARED_CARD_KINDS:
        if c not in rendered:
            errors.append(f"(b) shared card kind {c} is not rendered by src/chat.ts")

    # (c) intents, eval prompts, routes, prompt block
    for s in SURFACES:
        if not s.fallback_intents:
            errors.append(f"(c) {s.id}: no fallback intent")
        for p in (*s.fallback_intents, *s.exclude_intents):
            try:
                re.compile(p)
            except re.error as exc:
                errors.append(f"(c) {s.id}: bad regex {p!r}: {exc}")
        if not s.eval_prompts:
            errors.append(f"(c) {s.id}: no eval prompt")
        for ep in s.eval_prompts:
            if not surface_matches(s, ep.prompt):
                errors.append(f"(c) {s.id}: eval prompt {ep.prompt!r} matches none of the entry's fallback intents")
            if ep.tool and ep.tool not in s.tools:
                errors.append(f"(c) {s.id}: eval prompt {ep.prompt!r} expects tool {ep.tool}, not in the entry's tools")
            if ep.card and ep.card not in rendered:
                errors.append(f"(c) {s.id}: eval prompt {ep.prompt!r} expects unrendered card {ep.card}")
        if s.route == "early":
            if s.id not in EARLY_ROUTE_ORDER:
                errors.append(f"(c) {s.id}: route='early' but missing from EARLY_ROUTE_ORDER")
            if s.id not in fallback.SURFACE_ROUTES:
                errors.append(f"(c) {s.id}: route='early' but satz_tools.fallback.SURFACE_ROUTES has no route")
    for sid in EARLY_ROUTE_ORDER:
        if sid not in {s.id for s in SURFACES if s.route == "early"}:
            errors.append(f"(c) EARLY_ROUTE_ORDER names {sid}, which is not an early-route surface")
    block = format_surface_prompt_block()
    for s in SURFACES:
        if f"- {s.label}" not in block:
            errors.append(f"(c) generated prompt block omits {s.id} (raise PROMPT_BLOCK_MAX_CHARS or shorten hints)")
    return errors


def main() -> int:
    as_json = "--json" in sys.argv[1:]
    errors = run()
    from satz_tools.settings_surface import SURFACES

    if as_json:
        print(json.dumps({"ok": not errors, "surfaces": len(SURFACES), "errors": errors}, indent=2))
    elif errors:
        print(f"settings_chat_coverage_check: FAIL ({len(errors)} problem(s), {len(SURFACES)} surfaces)")
        for e in errors:
            print(f"  - {e}")
        print("Add or fix the entry in sidecar/satz_tools/settings_surface.py (tool, card, fallback intent, eval prompt).")
    else:
        n_prompts = sum(len(s.eval_prompts) for s in SURFACES)
        print(f"settings_chat_coverage_check: PASS ({len(SURFACES)} surfaces, {n_prompts} eval prompts)")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
