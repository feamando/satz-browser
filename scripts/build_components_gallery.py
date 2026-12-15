#!/usr/bin/env python3
"""Regenerate docs/design/components.html from icons.ts and COMPONENTS.yaml.

Preserves all existing v1 gallery sections and appends the v2 Registry section
rendering every atom and molecule state defined in docs/design/COMPONENTS.yaml.

Run from the repo root: python3 scripts/build_components_gallery.py
"""
from __future__ import annotations

import html as html_lib
from pathlib import Path
import re
import sys

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
ICONS_TS = REPO_ROOT / "src" / "design-system" / "icons.ts"
REGISTRY_YAML = REPO_ROOT / "docs" / "design" / "COMPONENTS.yaml"
OUT_HTML = REPO_ROOT / "docs" / "design" / "components.html"

_V2_SPRITE_ALIASES: dict[str, str] = {
    "i-sidebar": "panel",
    "i-gear": "settings",
    "i-dots": "more",
    "i-bookmark": "star",
}


def _v2_ico(name: str, cls: str = "ico") -> str:
    return f'<svg class="{html_lib.escape(cls)}" viewBox="0 0 16 16" aria-hidden="true"><use href="#{html_lib.escape(name)}"/></svg>'


def _extract_v2_sprite() -> str:
    """Build the v2 16x16 symbol sprite directly from src/design-system/icons.ts."""
    raw = ICONS_TS.read_text(encoding="utf-8")
    m = re.search(
        r"export const V2_ICONS_16[^=]*=\s*\{(.*?)\n\};",
        raw,
        flags=re.S,
    )
    if not m:
        return ""
    pairs = re.findall(r"^\s*'?(\w+)'?:'(.*)',?\s*$", m.group(1), re.M)
    by_name = {k: v.rstrip("'") for k, v in pairs}
    reverse_alias = {v: k for k, v in _V2_SPRITE_ALIASES.items()}
    symbols: list[str] = []
    for k, geom in by_name.items():
        sym_id = reverse_alias.get(k, f"i-{k}")
        symbols.append(f'<symbol id="{sym_id}" viewBox="0 0 16 16">{geom}</symbol>')
    return '<svg width="0" height="0" style="position:absolute" aria-hidden="true"><defs>' + "".join(symbols) + "</defs></svg>"


def _render_atom_state(cid: str, st: dict[str, object]) -> str:
    sname = str(st.get("name", ""))

    if cid == "atom.wordmark":
        if sname == "dark":
            return '<div class="v2-wm-dark"><span class="mark-tile" aria-label="Wordmark dark"></span><span>Satz</span></div>'
        if sname == "small":
            return '<div class="v2-wm-light"><span class="mark-tile sm" aria-label="Wordmark small"></span><span>Satz</span></div>'
        return '<div class="v2-wm-light"><span class="mark-tile" aria-label="Wordmark light"></span><span>Satz</span></div>'

    if cid == "atom.button":
        size_map = {"size-s": "btn--s", "size-m": "", "size-l": "btn--l"}
        if sname in size_map:
            sz = size_map[sname]
            lbl = {"size-s": "Retry", "size-m": "Send", "size-l": "New chat"}[sname]
            return (
                f'<div class="g-row">'
                f'<button class="btn btn--primary {sz}" type="button">{lbl}</button>'
                f'<button class="btn btn--secondary {sz}" type="button">{lbl}</button>'
                f"</div>"
            )
        variant, _, mod = sname.partition("-")
        cls = f"btn btn--{variant}"
        text = {"primary": "Send", "secondary": "Open", "ghost": "Copy", "danger": "Remove"}.get(variant, "Action")
        if mod == "hover":
            return f'<button class="{cls} is-hover" type="button">{text}</button>'
        if mod == "focus":
            return f'<button class="{cls} is-focus" type="button">{text}</button>'
        if mod == "press":
            return f'<button class="{cls} is-press" type="button">{text}</button>'
        if mod == "disabled":
            return f'<button class="{cls}" type="button" disabled>{text}</button>'
        if mod == "loading":
            return f'<button class="{cls} is-loading" type="button">{text}<span class="dl" data-dl aria-hidden="true"></span></button>'
        return f'<button class="{cls}" type="button">{text}</button>'

    if cid == "atom.icon_button":
        if sname == "size-s":
            return f'<button class="ibtn ibtn--s" type="button" aria-label="More">{_v2_ico("i-dots")}</button>'
        if sname == "size-l":
            return f'<button class="ibtn ibtn--l" type="button" aria-label="Search">{_v2_ico("i-search")}</button>'
        if sname == "primary":
            return f'<button class="ibtn ibtn--primary" type="button" aria-label="Send">{_v2_ico("i-send")}</button>'
        if sname == "primary-l":
            return f'<button class="ibtn ibtn--primary ibtn--l" type="button" aria-label="Send large">{_v2_ico("i-send")}</button>'
        if sname == "disabled":
            return f'<button class="ibtn" type="button" disabled aria-label="Disabled">{_v2_ico("i-share")}</button>'
        return f'<button class="ibtn" type="button" aria-label="Share">{_v2_ico("i-share")}</button>'

    if cid == "atom.chip":
        if sname == "selected":
            return '<button class="chip" type="button" aria-pressed="true">Multi-day</button>'
        if sname == "hover":
            return '<button class="chip is-hover" type="button">Just show me</button>'
        if sname == "disabled":
            return '<button class="chip" type="button" disabled>Disabled</button>'
        if sname == "with-count":
            return '<button class="chip" type="button" aria-pressed="false">Web <span class="count">on</span></button>'
        return '<button class="chip" type="button" aria-pressed="false">Day hikes</button>'

    if cid == "atom.segment":
        if sname == "with-counts":
            return (
                '<div class="seg" role="tablist" aria-label="Lanes">'
                '<span class="seg-ind" aria-hidden="true"></span>'
                '<button role="tab" aria-selected="true" type="button">Chat</button>'
                '<button role="tab" aria-selected="false" type="button">Inbox <span class="count">12</span></button>'
                '<button role="tab" aria-selected="false" type="button">Pings <span class="count">3</span></button>'
                "</div>"
            )
        if sname == "compact":
            return (
                '<div class="seg seg-sm" role="tablist" aria-label="Filter">'
                '<span class="seg-ind" aria-hidden="true"></span>'
                '<button role="tab" aria-selected="true" type="button">All</button>'
                '<button role="tab" aria-selected="false" type="button">Unread</button>'
                '<button role="tab" aria-selected="false" type="button">Pinned</button>'
                "</div>"
            )
        return (
            '<div class="seg" role="tablist" aria-label="Default">'
            '<span class="seg-ind" aria-hidden="true"></span>'
            '<button role="tab" aria-selected="true" type="button">Chat</button>'
            '<button role="tab" aria-selected="false" type="button">Mail</button>'
            '<button role="tab" aria-selected="false" type="button">News</button>'
            "</div>"
        )

    if cid == "atom.count":
        if sname == "accent":
            return '<span class="count count--accent">New 3</span>'
        return '<span class="count">12</span>'

    if cid == "atom.kbd":
        return '<div class="g-row"><span class="kbd">Ctrl K</span><span class="kbd">Enter</span></div>'

    if cid == "atom.field":
        if sname == "focus":
            return '<label class="field is-focus"><input value="Trailline" aria-label="Focused field"><span class="meta">3</span></label>'
        if sname == "error":
            return '<label class="field is-error"><input value="budget" aria-label="Error field"><span class="hint">Enter a number</span></label>'
        if sname == "disabled":
            return '<label class="field is-disabled"><span class="val">Locked profile</span></label>'
        if sname == "address":
            return f'<label class="field">{_v2_ico("i-lock")}<input value="satz / chat / hiking-boots" aria-label="Address field"><span class="meta">Chat</span></label>'
        return '<label class="field"><span class="val">Search conversations</span><span class="meta">Ctrl K</span></label>'

    if cid == "atom.switch":
        if sname == "on":
            return '<input class="switch" type="checkbox" checked aria-label="Switch on">'
        if sname == "disabled":
            return '<input class="switch" type="checkbox" disabled aria-label="Switch disabled">'
        return '<input class="switch" type="checkbox" aria-label="Switch off">'

    if cid == "atom.status":
        mod = "" if sname == "default" else f" status--{sname}"
        lbl = {
            "default": "Local model",
            "good": "Captured",
            "warn": "Timed out",
            "danger": "Failed",
            "live": "Live",
        }.get(sname, sname)
        return f'<span class="status{mod}"><i></i>{html_lib.escape(lbl)}</span>'

    if cid == "atom.badge":
        lbl = {
            "accent": "Update ready",
            "bad": "bounced",
            "soft": "4 new",
            "good": "verified",
            "warn": "no key",
            "danger": "failed",
        }.get(sname, sname)
        return f'<span class="badge {html_lib.escape(sname)}">{html_lib.escape(lbl)}</span>'

    if cid == "atom.flag":
        if sname == "danger":
            return '<span class="flag flag--danger">conflict</span>'
        return '<span class="flag">not verified</span>'

    if cid == "atom.dot":
        mod = "" if sname == "default" else f" dot--{sname}"
        return f'<span class="dot{mod}" aria-label="dot {html_lib.escape(sname)}"></span>'

    if cid == "atom.cite":
        if sname == "double-digit":
            return '<span>Verified across sources <span class="cite">12</span></span>'
        return '<span>Baseline citation <span class="cite">1</span></span>'

    if cid == "atom.avatar":
        if sname == "large":
            return '<span class="avatar avatar--l">S</span>'
        return '<span class="avatar">S</span>'

    if cid == "atom.link":
        return '<a class="link" href="#v2-registry">Open source</a>'

    if cid == "atom.icon":
        v2_names = [
            "i-sidebar", "i-plus", "i-search", "i-gear", "i-sun", "i-moon",
            "i-auto", "i-dots", "i-pin", "i-chev", "i-send", "i-back",
            "i-fwd", "i-reload", "i-lock", "i-share", "i-bookmark", "i-x",
        ]
        tiles = "".join(
            f'<div class="icon-tile">{_v2_ico(n)}<span>{n[2:]}</span></div>'
            for n in v2_names
        )
        return f'<div class="icon-grid">{tiles}</div>'

    return f'<span class="meta">{html_lib.escape(sname)}</span>'


def _render_molecule_state(cid: str, st: dict[str, object]) -> str:
    sname = str(st.get("name", ""))

    if cid == "molecule.browser_toolbar":
        return (
            '<div class="glass chrome" style="position:relative;inset:auto;">'
            '<div class="chrome-row">'
            f'<button class="ibtn" type="button" aria-label="Sidebar">{_v2_ico("i-sidebar")}</button>'
            f'<button class="ibtn" type="button" aria-label="Back">{_v2_ico("i-back")}</button>'
            f'<button class="ibtn" type="button" aria-label="Forward">{_v2_ico("i-fwd")}</button>'
            f'<button class="ibtn" type="button" aria-label="Reload">{_v2_ico("i-reload")}</button>'
            f'<label class="addr">{_v2_ico("i-lock")}<input value="satz / chat / hiking-boots-wide-feet" aria-label="Address"><span class="suffix">Chat · 4 sources</span></label>'
            f'<button class="ibtn" type="button" aria-label="Share">{_v2_ico("i-share")}</button>'
            '<button class="rec" type="button"><i aria-hidden="true"></i>Rec</button>'
            "</div>"
            '<div class="chrome-row">'
            '<div class="seg lanes" role="tablist" aria-label="Lanes"><span class="seg-ind" aria-hidden="true"></span>'
            '<button role="tab" aria-selected="true" type="button">Chat</button>'
            '<button role="tab" aria-selected="false" type="button">Inbox <span class="count">12</span></button>'
            '<button role="tab" aria-selected="false" type="button">Pings <span class="count">3</span></button>'
            "</div>"
            f'<span class="webtab"><span class="ttl">Trailline Mid</span><button class="ibtn ibtn--s" type="button" aria-label="Close tab">{_v2_ico("i-x")}</button></span>'
            f'<button class="ibtn" type="button" aria-label="New tab">{_v2_ico("i-plus")}</button>'
            "</div></div>"
        )

    if cid == "molecule.sidebar_row":
        mod = {"hover": " is-hover", "active": " on"}.get(sname, "")
        title = "Hiking boots, wide feet" if sname == "active" else "Laptop comparison"
        meta = "4 src" if sname == "active" else "2 src"
        return (
            '<div class="side glass">'
            f'<div class="conv-row{mod}"><span class="lbl">{title}</span>'
            f'<span class="row-slot"><span class="row-meta">{meta}</span>'
            f'<span class="row-acts"><button class="ibtn ibtn--s" type="button" aria-label="Pin">{_v2_ico("i-pin")}</button>'
            f'<button class="ibtn ibtn--s" type="button" aria-label="More">{_v2_ico("i-dots")}</button></span>'
            "</span></div></div>"
        )

    if cid == "molecule.sidebar_section":
        return (
            '<div class="side glass" style="max-width:290px;">'
            '<span class="group-label">Work</span>'
            '<a class="nav-item on" href="#v2-registry"><i class="dot-ic"></i><span class="lbl">Chat</span><em>now</em></a>'
            '<a class="nav-item" href="#v2-registry"><i class="dot-ic"></i><span class="lbl">Mail</span><em>12</em></a>'
            '<div class="sec-block">'
            f'<div class="sec-head-row"><span class="sec-label">Conversations</span><span class="sec-count">2</span><button class="ibtn ibtn--s" type="button" aria-expanded="true" aria-label="Collapse">{_v2_ico("i-chev")}</button></div>'
            '<div class="seg seg-sm" role="tablist" aria-label="Filter"><span class="seg-ind" aria-hidden="true"></span>'
            '<button role="tab" aria-selected="true" type="button">All</button>'
            '<button role="tab" aria-selected="false" type="button">Unread</button>'
            '<button role="tab" aria-selected="false" type="button">Pinned</button>'
            "</div></div></div>"
        )

    if cid == "molecule.message_actions":
        return (
            '<div class="asst-head-demo">'
            '<span class="mark" aria-hidden="true"></span>'
            '<span class="meta">Local model · 4 sources</span>'
            '<div class="msg-actions">'
            '<button class="act" type="button">Copy</button>'
            '<button class="act" type="button">Regenerate</button>'
            '<div class="more-wrap">'
            f'<button class="act act-icon" type="button" aria-haspopup="menu" aria-expanded="true" aria-label="More actions">{_v2_ico("i-dots")}</button>'
            '<div class="menu glass is-open static" role="menu">'
            '<button class="menu-item" role="menuitem" type="button">Save as skill</button>'
            '<button class="menu-item" role="menuitem" type="button">Save failure as test <span class="meta">pending</span></button>'
            '<div class="menu-sep"></div>'
            '<button class="menu-item" role="menuitem" type="button">Watch this topic</button>'
            "</div></div></div></div>"
        )

    if cid == "molecule.disclosure":
        is_open = sname == "open"
        cls = "disc is-open" if is_open else "disc"
        exp = "true" if is_open else "false"
        return (
            f'<div class="{cls}"><button class="disc-trigger" type="button" aria-expanded="{exp}">'
            '<span>Sources</span><span class="sub">4 · 1 timed out</span>'
            '<svg class="chev" viewBox="0 0 16 16" aria-hidden="true"><use href="#i-chev"/></svg></button>'
            '<div class="disc-body"><div class="disc-inner"><div class="disc-list">'
            '<div class="src-row"><i></i><div class="u">trail-shop.example<div class="n">Category page</div></div><span class="st">captured</span></div>'
            '<div class="src-row warn"><i></i><div class="u">gear-archive.example<div class="n">Timed out</div></div><span class="st">timed out</span></div>'
            "</div></div></div></div>"
        )

    if cid == "molecule.cite_popover":
        return (
            '<div class="v2-cite-demo">'
            '<p>The Summit GTX runs narrow in the heel.<span class="cite">2</span></p>'
            '<div class="cite-pop is-open"><b>outdoor-reviews.example</b><span>Heel fit, reported by two of three reviewers.</span></div>'
            "</div>"
        )

    if cid == "molecule.composer":
        return (
            '<div class="glass composer">'
            '<div class="composer-text">Ask about 3 open tabs or type a question</div>'
            '<div class="composer-foot">'
            '<button class="btn btn--secondary btn--s" type="button">Tab: 3 open</button>'
            '<button class="btn btn--secondary btn--s is-on" type="button" aria-pressed="true">Web on</button>'
            '<button class="btn btn--ghost btn--s" type="button">Mic</button>'
            '<span class="status"><i></i>Local model</span>'
            '<span class="hint">Enter to send</span>'
            f'<button class="send" type="button" aria-label="Send">{_v2_ico("i-send")}</button>'
            "</div></div>"
        )

    if cid == "molecule.product_tile":
        return (
            '<div class="tile"><div class="tile-img"><em>Wide fit</em></div>'
            '<div class="tile-body"><b>Ridgeback Low Wide, waterproof leather</b>'
            '<span class="price">139 EUR</span><small>Also at 2 sites</small></div></div>'
        )

    if cid == "molecule.banner":
        return (
            '<div class="banner" role="status">'
            "<span>One source timed out. This answer uses 3 of 4 sources.</span>"
            '<button class="btn btn--secondary btn--s" type="button">Retry</button>'
            "</div>"
        )

    if cid == "molecule.option_group":
        return (
            '<div class="chips" role="group" aria-label="Trip type">'
            '<button class="chip" aria-pressed="false" type="button">Day hikes</button>'
            '<button class="chip" aria-pressed="true" type="button">Multi-day</button>'
            '<button class="chip" aria-pressed="false" type="button">Just show me</button>'
            "</div>"
        )

    return f'<span class="meta">{html_lib.escape(sname)}</span>'


def render_v2_registry_section() -> tuple[str, int, int]:
    """Render every v2 atom and molecule state declared in COMPONENTS.yaml."""
    reg = yaml.safe_load(REGISTRY_YAML.read_text(encoding="utf-8"))
    components = reg.get("components", [])
    sprite = _extract_v2_sprite()
    cards: list[str] = []
    comp_count = 0
    state_count = 0

    for entry in components:
        layer = entry.get("layer")
        status = entry.get("status")
        states = entry.get("states") or []
        if layer not in ("atom", "molecule") or not states:
            continue
        cid = str(entry["id"])
        proto = str(entry.get("prototype", ""))
        comp_count += 1
        state_cards: list[str] = []
        wide = layer == "molecule" and cid in (
            "molecule.browser_toolbar",
            "molecule.composer",
            "molecule.message_actions",
            "molecule.banner",
        ) or cid == "atom.icon"

        for st in states:
            sname = str(st.get("name", ""))
            slabel = str(st.get("label", sname))
            if layer == "atom":
                specimen = _render_atom_state(cid, st)
            else:
                specimen = _render_molecule_state(cid, st)
            state_count += 1
            card_cls = "v2-state v2-state--wide" if wide else "v2-state"
            state_cards.append(
                f'<div class="{card_cls}" data-reg-id="{html_lib.escape(cid)}" data-reg-state="{html_lib.escape(sname)}">'
                f'<span class="v2-state-lbl">{html_lib.escape(slabel)}</span>'
                f'<div class="v2-state-demo">{specimen}</div>'
                f"</div>"
            )

        cls_badges = " ".join(
            f"<code>{html_lib.escape(str(c))}</code>" for c in (entry.get("classes") or [])[:6]
        )
        proto_link = (
            f'<a class="v2-proto-link" href="../../{html_lib.escape(proto)}">{html_lib.escape(proto)}</a>'
            if proto
            else ""
        )
        cards.append(
            f'<div class="v2-comp" data-comp-id="{html_lib.escape(cid)}">'
            f'<div class="v2-comp-head">'
            f'<span class="v2-comp-id">{html_lib.escape(cid)}</span>'
            f'<span class="v2-comp-meta">{html_lib.escape(str(layer))} · {html_lib.escape(str(status))}</span>'
            f"{proto_link}"
            f"</div>"
            f'<div class="v2-comp-classes">{cls_badges}</div>'
            f'<div class="v2-states-grid">{"".join(state_cards)}</div>'
            f"</div>"
        )

    section = (
        f'<section class="g-s v2-reg" id="v2-registry">\n'
        f"{sprite}\n"
        f"<h2>7 Design System v2 Registry (Atoms &amp; Molecules)</h2>\n"
        f"<p>Generated from <code>docs/design/COMPONENTS.yaml</code> ({comp_count} registered v2 atoms &amp; molecules, {state_count} states).</p>\n"
        f'{"".join(cards)}\n'
        f"</section>"
    )
    return section, comp_count, state_count


V2_REGISTRY_CSS = """
/* Gallery v2 registry specimen preview styles (scoped strictly to .v2-reg) */
.v2-reg {
  --v2-ink: var(--ink);
  --v2-muted: var(--muted);
  --v2-faint: var(--faint);
  --v2-line: var(--line);
  --v2-solid: var(--solid);
  --v2-field: rgba(20, 20, 30, .05);
  --v2-thumb: #ffffff;
  --v2-thumb-shadow: 0 1px 2px rgba(20, 20, 30, .12), 0 2px 8px -3px rgba(20, 20, 30, .14);
  --v2-hover: #e9e4f4;
  --v2-lilac: #b8afd0;
  --v2-accent-ink: #fffefe;
  --v2-glass-fill: rgba(255, 255, 255, .42);
  --v2-glass-blur: blur(28px) saturate(170%);
  --v2-glass-inner: rgba(255, 255, 255, .55);
  --v2-glass-shadow: rgba(20, 20, 30, .16);
  --v2-r-glass: 16px;
  --v2-r-inner: 12px;
  --v2-r-ctl: 10px;
  --v2-r-sm: 8px;
  --v2-dur-1: 180ms;
  --v2-dur-2: 280ms;
  --v2-dur-3: 420ms;
  --v2-ease-out: cubic-bezier(.22, .61, .36, 1);
  --v2-ease-emph: cubic-bezier(.4, 0, .2, 1);
}
html[data-theme="dark"] .v2-reg {
  --v2-field: rgba(255, 255, 255, .06);
  --v2-thumb: rgba(255, 255, 255, .16);
  --v2-thumb-shadow: 0 1px 2px rgba(0, 0, 0, .4);
  --v2-hover: rgba(122, 104, 170, .24);
  --v2-lilac: #7a68aa;
  --v2-glass-fill: rgba(255, 255, 255, .07);
  --v2-glass-inner: rgba(255, 255, 255, .05);
  --v2-glass-shadow: rgba(0, 0, 0, .55);
}
.v2-comp { background: var(--solid); border: 1px solid var(--line); border-radius: var(--r-inner); padding: 16px; display: flex; flex-direction: column; gap: 10px; }
.v2-comp-head { display: flex; align-items: center; flex-wrap: wrap; gap: 8px 12px; }
.v2-comp-id { font: 600 13px/1.2 var(--font-mono); color: var(--ink); }
.v2-comp-meta { font: 500 11px/1 var(--font-mono); color: var(--faint); padding: 3px 7px; border-radius: 6px; background: var(--v2-field); }
.v2-proto-link { margin-left: auto; font: 500 11px/1.2 var(--font-mono); color: var(--accent); text-decoration: none; }
.v2-proto-link:hover { text-decoration: underline; }
.v2-comp-classes { display: flex; flex-wrap: wrap; gap: 6px; }
.v2-comp-classes code { font: 500 10.5px/1.2 var(--font-mono); color: var(--muted); background: var(--v2-field); padding: 2px 6px; border-radius: 5px; }
.v2-states-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 10px; }
.v2-state { border: 1px solid var(--line); border-radius: var(--v2-r-inner); padding: 10px 12px; background: var(--ground); display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.v2-state--wide { grid-column: 1 / -1; }
.v2-state-lbl { font: 500 10.5px/1.3 var(--font-mono); color: var(--faint); letter-spacing: .04em; text-transform: uppercase; }
.v2-state-demo { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; min-width: 0; }

.v2-reg .ico { width: 14px; height: 14px; flex: none; }
.v2-reg .mark-tile { width: 36px; height: 36px; border-radius: 12px; background: radial-gradient(circle, var(--accent) 1.2px, transparent 1.7px) 0 0 / 6px 6px, var(--v2-field); display: inline-block; }
.v2-reg .mark-tile.sm { width: 24px; height: 24px; border-radius: 8px; }
.v2-wm-light, .v2-wm-dark { display: inline-flex; align-items: center; gap: 10px; padding: 8px 12px; border-radius: 10px; font: 700 16px/1 var(--font-display); }
.v2-wm-light { background: #f5f5f7; color: #1a1a20; }
.v2-wm-dark { background: #0b0b0e; color: #ececf0; }

.v2-reg .btn { display: inline-flex; align-items: center; justify-content: center; gap: 6px; height: 28px; padding: 0 12px; border: 0; border-radius: var(--v2-r-ctl); cursor: pointer; white-space: nowrap; font: 500 12.5px/1 var(--font-ui); color: var(--v2-ink); background: var(--v2-field); transition: background var(--v2-dur-2) var(--v2-ease-out), transform var(--v2-dur-1) var(--v2-ease-out); }
.v2-reg .btn:active, .v2-reg .btn.is-press { transform: scale(.96); }
.v2-reg .btn--primary { background: var(--accent); color: var(--v2-accent-ink); font-weight: 600; }
.v2-reg .btn--primary:hover, .v2-reg .btn--primary.is-hover { background: color-mix(in srgb, var(--accent) 86%, var(--v2-lilac)); }
.v2-reg .btn--secondary { background: var(--v2-field); color: var(--v2-ink); }
.v2-reg .btn--secondary:hover, .v2-reg .btn--secondary.is-hover { background: var(--v2-hover); }
.v2-reg .btn--ghost { background: transparent; color: var(--v2-muted); }
.v2-reg .btn--ghost:hover, .v2-reg .btn--ghost.is-hover { background: var(--v2-hover); color: var(--v2-ink); }
.v2-reg .btn--danger { background: transparent; color: var(--danger); }
.v2-reg .btn--danger:hover, .v2-reg .btn--danger.is-hover { background: var(--v2-hover); }
.v2-reg .btn--s { height: 24px; padding: 0 9px; font-size: 11.5px; border-radius: var(--v2-r-sm); }
.v2-reg .btn--l { height: 32px; padding: 0 14px; font-size: 13px; }
.v2-reg .btn.is-focus, .v2-reg .btn:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.v2-reg .btn:disabled, .v2-reg .btn.is-disabled { opacity: .4; cursor: default; transform: none; }
.v2-reg .btn.is-loading { color: transparent; position: relative; }
.v2-reg .btn.is-loading .dl { position: absolute; inset: 0; margin: auto; width: 20px; height: 20px; display: grid; grid-template-columns: repeat(5, 3px); gap: 2px; }
.v2-reg .dl i { width: 3px; height: 3px; border-radius: 50%; background: var(--v2-ink); opacity: .25; animation: v2-dl 1.4s var(--v2-ease-out) infinite; animation-delay: calc(var(--d, 0) * 70ms); }
.v2-reg .btn--primary.is-loading .dl i { background: var(--v2-accent-ink); }
@keyframes v2-dl { 0%, 100% { opacity: .18; transform: scale(.8); } 40% { opacity: 1; transform: scale(1); } }

.v2-reg .ibtn { width: 28px; height: 28px; display: grid; place-items: center; flex: none; border: 0; border-radius: var(--v2-r-sm); background: transparent; color: var(--v2-muted); cursor: pointer; }
.v2-reg .ibtn:hover { background: var(--v2-hover); color: var(--v2-ink); }
.v2-reg .ibtn--s { width: 22px; height: 22px; border-radius: 6px; }
.v2-reg .ibtn--l { width: 32px; height: 32px; }
.v2-reg .ibtn--primary { background: var(--accent); color: var(--v2-accent-ink); border-radius: 12px; }
.v2-reg .ibtn:disabled { opacity: .4; cursor: default; }

.v2-reg .chip { display: inline-flex; align-items: center; gap: 6px; height: 28px; padding: 0 10px; border: 0; border-radius: var(--v2-r-ctl); background: var(--v2-field); color: var(--v2-muted); font: 500 12.5px/1 var(--font-ui); cursor: pointer; }
.v2-reg .chip:hover, .v2-reg .chip.is-hover { background: var(--v2-hover); color: var(--v2-ink); }
.v2-reg .chip[aria-pressed="true"], .v2-reg .chip.is-on { background: var(--v2-thumb); color: var(--v2-ink); box-shadow: var(--v2-thumb-shadow); }
.v2-reg .chip:disabled { opacity: .4; cursor: default; }

.v2-reg .seg { position: relative; display: inline-flex; gap: 2px; padding: 2px; border-radius: var(--v2-r-ctl); background: var(--v2-field); max-width: 100%; }
.v2-reg .seg-ind { position: absolute; top: 2px; bottom: 2px; left: 0; width: 0; border-radius: var(--v2-r-sm); background: var(--v2-thumb); box-shadow: var(--v2-thumb-shadow); transition: transform var(--v2-dur-3) var(--v2-ease-emph), width var(--v2-dur-3) var(--v2-ease-emph); }
.v2-reg .seg button { position: relative; z-index: 1; height: 24px; padding: 0 9px; border: 0; background: transparent; border-radius: var(--v2-r-sm); font-size: 12px; font-weight: 500; color: var(--v2-muted); cursor: pointer; display: inline-flex; align-items: center; gap: 6px; }
.v2-reg .seg button[aria-selected="true"] { color: var(--v2-ink); }
.v2-reg .seg-sm { width: 100%; }
.v2-reg .seg-sm button { flex: 1; height: 22px; padding: 0 6px; }

.v2-reg .count { font: 500 10.5px/1 var(--font-mono); color: var(--v2-faint); padding: 3px 6px; border-radius: 6px; background: var(--v2-field); }
.v2-reg .count--accent { background: var(--accent); color: var(--v2-accent-ink); }
.v2-reg .kbd { display: inline-flex; align-items: center; height: 18px; padding: 0 5px; border-radius: 6px; background: var(--v2-field); color: var(--v2-faint); font: 500 10px/1 var(--font-mono); }

.v2-reg .field { width: 100%; display: flex; align-items: center; gap: 8px; height: 32px; padding: 0 10px; border-radius: var(--v2-r-ctl); background: var(--v2-field); color: var(--v2-faint); font-size: 13px; min-width: 0; }
.v2-reg .field input, .v2-reg .field .val { flex: 1; min-width: 0; border: 0; background: transparent; outline: none; font: 500 13px/1 var(--font-ui); color: var(--v2-ink); }
.v2-reg .field .val { color: var(--v2-faint); font-weight: 400; }
.v2-reg .field.is-focus { box-shadow: 0 0 0 3px var(--accent-soft), inset 0 0 0 1px var(--accent); }
.v2-reg .field.is-error { box-shadow: inset 0 0 0 1px var(--danger); }
.v2-reg .field.is-error .hint { color: var(--danger); }
.v2-reg .field.is-disabled { opacity: .4; }
.v2-reg .field .hint, .v2-reg .field .meta { font: 500 11px/1 var(--font-mono); color: var(--v2-faint); margin-left: auto; white-space: nowrap; }

.v2-reg .switch { appearance: none; width: 34px; height: 20px; border-radius: 10px; background: color-mix(in srgb, var(--v2-ink) 20%, transparent); position: relative; cursor: pointer; margin: 0; }
.v2-reg .switch::after { content: ""; position: absolute; top: 3px; left: 3px; width: 14px; height: 14px; border-radius: 50%; background: var(--v2-accent-ink); box-shadow: 0 1px 3px rgba(0, 0, 0, .35); transition: transform var(--v2-dur-2) var(--v2-ease-out); }
.v2-reg .switch:checked { background: var(--accent); }
.v2-reg .switch:checked::after { transform: translateX(14px); }
.v2-reg .switch:disabled { opacity: .4; cursor: default; }

.v2-reg .status { display: inline-flex; align-items: center; gap: 6px; height: 22px; padding: 0 8px; border-radius: var(--v2-r-sm); background: var(--v2-field); font: 500 10.5px/1 var(--font-mono); color: var(--v2-muted); }
.v2-reg .status i { width: 6px; height: 6px; border-radius: 50%; background: var(--v2-faint); }
.v2-reg .status--good i { background: var(--good); }
.v2-reg .status--warn i { background: var(--warn); }
.v2-reg .status--danger i { background: var(--danger); }
.v2-reg .status--live i { background: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft); }
.v2-reg .flag { display: inline-flex; align-items: center; height: 18px; padding: 0 6px; border-radius: 6px; font: 500 10.5px/1 var(--font-mono); color: var(--warn); box-shadow: inset 0 0 0 1px currentColor; }
.v2-reg .flag--danger { color: var(--danger); }
.v2-reg .dot { width: 6px; height: 6px; border-radius: 50%; background: var(--v2-faint); display: inline-block; }
.v2-reg .dot--accent { background: var(--accent); }
.v2-reg .dot--good { background: var(--good); }
.v2-reg .dot--danger { background: var(--danger); }
.v2-reg .cite { display: inline-flex; align-items: center; justify-content: center; min-width: 18px; height: 16px; padding: 0 4px; border-radius: 5px; font: 600 10.5px/1 var(--font-mono); color: var(--v2-ink); background: var(--v2-field); }
.v2-reg .badge { border-radius: 6px; }
.v2-reg .badge.accent { background: var(--accent); color: var(--v2-accent-ink); }
.v2-reg .badge.bad { background: color-mix(in srgb, var(--danger) 16%, transparent); color: var(--danger); }
.v2-reg .avatar { width: 24px; height: 24px; border-radius: 8px; display: grid; place-items: center; background: var(--v2-field); font: 600 11px/1 var(--font-ui); color: var(--v2-ink); }
.v2-reg .avatar--l { width: 32px; height: 32px; border-radius: 10px; font-size: 13px; }
.v2-reg .link { color: var(--accent); text-decoration: none; font-weight: 500; }
.v2-reg .link:hover { text-decoration: underline; }
.v2-reg .icon-grid { width: 100%; display: grid; gap: 6px; grid-template-columns: repeat(auto-fill, minmax(74px, 1fr)); }
.v2-reg .icon-tile { display: flex; flex-direction: column; align-items: center; gap: 6px; padding: 10px 4px; border-radius: var(--v2-r-inner); background: var(--v2-field); }
.v2-reg .icon-tile .ico { width: 16px; height: 16px; color: var(--v2-ink); }
.v2-reg .icon-tile span { font: 500 10px/1.1 var(--font-mono); color: var(--v2-faint); }

.v2-reg .glass { background: var(--v2-glass-fill); -webkit-backdrop-filter: var(--v2-glass-blur); backdrop-filter: var(--v2-glass-blur); border-radius: var(--v2-r-glass); box-shadow: inset 0 1px 0 var(--v2-glass-inner), 0 10px 24px -14px var(--v2-glass-shadow); }
.v2-reg .chrome { width: 100%; display: flex; flex-direction: column; gap: 6px; padding: 8px; }
.v2-reg .chrome-row { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.v2-reg .addr { flex: 1; min-width: 180px; height: 30px; display: flex; align-items: center; gap: 7px; padding: 0 8px; border-radius: var(--v2-r-ctl); background: var(--v2-field); }
.v2-reg .addr input { flex: 1; min-width: 0; border: 0; background: transparent; outline: none; font: 500 12.5px/1 var(--font-ui); color: var(--v2-ink); }
.v2-reg .addr .suffix { font: 500 11px/1 var(--font-mono); color: var(--v2-faint); }
.v2-reg .rec { height: 26px; padding: 0 9px; border: 0; border-radius: var(--v2-r-sm); display: inline-flex; align-items: center; gap: 6px; font: 500 11.5px/1 var(--font-ui); color: var(--v2-ink); background: var(--v2-field); cursor: pointer; }
.v2-reg .rec i { width: 7px; height: 7px; border-radius: 50%; background: var(--danger); }
.v2-reg .webtab { display: inline-flex; align-items: center; gap: 6px; height: 26px; padding: 0 4px 0 9px; border-radius: var(--v2-r-sm); font: 500 12px/1 var(--font-ui); color: var(--v2-muted); background: var(--v2-field); }

.v2-reg .side { width: 100%; padding: 8px; display: flex; flex-direction: column; gap: 4px; height: auto; }
.v2-reg .conv-row { display: flex; align-items: center; gap: 4px; min-height: 28px; padding: 4px 6px 4px 8px; border-radius: var(--v2-r-sm); color: var(--v2-muted); font-size: 12.5px; }
.v2-reg .conv-row:hover, .v2-reg .conv-row.is-hover { background: var(--v2-hover); color: var(--v2-ink); }
.v2-reg .conv-row.on { background: var(--v2-thumb); color: var(--v2-ink); box-shadow: var(--v2-thumb-shadow); }
.v2-reg .conv-row .lbl { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.v2-reg .row-slot { display: grid; justify-items: end; align-items: center; flex: none; }
.v2-reg .row-slot > * { grid-area: 1 / 1; }
.v2-reg .row-meta { font: 500 10.5px/1 var(--font-mono); color: var(--v2-faint); }
.v2-reg .row-acts { display: flex; opacity: 0; }
.v2-reg .conv-row:hover .row-meta, .v2-reg .conv-row.is-hover .row-meta { opacity: 0; }
.v2-reg .conv-row:hover .row-acts, .v2-reg .conv-row.is-hover .row-acts { opacity: 1; }

.v2-reg .group-label { font: 500 10px/1 var(--font-mono); letter-spacing: .08em; text-transform: uppercase; color: var(--v2-faint); padding: 4px 8px; }
.v2-reg .nav-item { height: 28px; display: flex; align-items: center; gap: 8px; padding: 0 8px; border-radius: var(--v2-r-sm); color: var(--v2-muted); font: 500 12.5px/1 var(--font-ui); text-decoration: none; }
.v2-reg .nav-item.on { color: var(--v2-ink); background: var(--v2-field); }
.v2-reg .nav-item em { margin-left: auto; font: 500 10.5px/1 var(--font-mono); font-style: normal; color: var(--v2-faint); }
.v2-reg .dot-ic { width: 6px; height: 6px; border-radius: 50%; background: var(--v2-faint); }
.v2-reg .nav-item.on .dot-ic { background: var(--accent); }
.v2-reg .sec-head-row { display: flex; align-items: center; gap: 6px; padding: 6px 4px 4px 8px; }
.v2-reg .sec-label { font: 500 10px/1 var(--font-mono); letter-spacing: .08em; text-transform: uppercase; color: var(--v2-faint); }
.v2-reg .sec-count { font: 500 10px/1 var(--font-mono); color: var(--v2-faint); }
.v2-reg .sec-head-row .ibtn { margin-left: auto; }

.v2-reg .asst-head-demo { width: 100%; display: flex; align-items: center; gap: 10px; min-height: 165px; align-items: flex-start; }
.v2-reg .mark { width: 18px; height: 18px; border-radius: 6px; background: radial-gradient(circle, var(--v2-muted) 1.1px, transparent 1.6px) 0 0 / 5px 5px, var(--v2-field); flex: none; margin-top: 3px; }
.v2-reg .meta { font: 500 11px/1.3 var(--font-mono); color: var(--v2-faint); margin-top: 4px; }
.v2-reg .msg-actions { margin-left: auto; display: flex; gap: 4px; align-items: center; }
.v2-reg .act { height: 24px; padding: 0 8px; border-radius: var(--v2-r-sm); border: 0; background: var(--v2-field); font: 500 11.5px/1 var(--font-ui); color: var(--v2-muted); cursor: pointer; }
.v2-reg .act:hover { background: var(--v2-hover); color: var(--v2-ink); }
.v2-reg .act-icon { width: 24px; padding: 0; display: grid; place-items: center; }
.v2-reg .more-wrap { position: relative; display: inline-flex; }
.v2-reg .menu.static { position: absolute; right: 0; top: calc(100% + 6px); min-width: 210px; padding: 6px; border-radius: var(--v2-r-inner); }
.v2-reg .menu-item { display: flex; align-items: center; width: 100%; height: 28px; padding: 0 8px; border: 0; border-radius: var(--v2-r-sm); background: transparent; font: 500 12px/1 var(--font-ui); color: var(--v2-ink); cursor: pointer; }
.v2-reg .menu-item:hover { background: var(--v2-hover); }
.v2-reg .menu-item .meta { margin-left: auto; margin-top: 0; font-size: 10px; color: var(--v2-faint); }
.v2-reg .menu-sep { height: 1px; background: var(--line); margin: 4px; }

.v2-reg .disc { width: 100%; border-radius: var(--v2-r-inner); background: var(--v2-field); }
.v2-reg .disc-trigger { width: 100%; display: flex; align-items: center; gap: 8px; min-height: 34px; padding: 6px 10px; border: 0; background: transparent; font: 500 12.5px/1.3 var(--font-ui); color: var(--v2-ink); cursor: pointer; }
.v2-reg .disc-trigger .sub { color: var(--v2-muted); font-weight: 400; }
.v2-reg .disc-trigger .chev { margin-left: auto; width: 14px; height: 14px; color: var(--v2-muted); transition: transform var(--v2-dur-2) var(--v2-ease-out); }
.v2-reg .disc.is-open .chev { transform: rotate(180deg); }
.v2-reg .disc-body { display: grid; grid-template-rows: 0fr; transition: grid-template-rows var(--v2-dur-3) var(--v2-ease-emph); }
.v2-reg .disc.is-open .disc-body { grid-template-rows: 1fr; }
.v2-reg .disc-inner { min-height: 0; overflow: hidden; }
.v2-reg .disc-list { padding: 0 10px 8px; }
.v2-reg .src-row { display: grid; grid-template-columns: 7px minmax(0, 1fr) auto; gap: 8px; padding: 6px 0; border-top: 1px solid var(--line); font-size: 12px; }
.v2-reg .src-row:first-child { border-top: 0; }
.v2-reg .src-row i { width: 7px; height: 7px; border-radius: 50%; margin-top: 4px; background: var(--good); }
.v2-reg .src-row.warn i { background: var(--warn); }
.v2-reg .src-row .n { font-size: 11px; color: var(--v2-muted); }
.v2-reg .src-row .st { font: 500 10.5px/1.3 var(--font-mono); color: var(--v2-muted); }

.v2-cite-demo { display: flex; flex-direction: column; gap: 8px; width: 100%; }
.v2-cite-demo p { margin: 0; font-size: 13px; }
.v2-reg .cite-pop { padding: 8px 10px; border-radius: var(--v2-r-inner); background: var(--v2-glass-fill); box-shadow: inset 0 1px 0 var(--v2-glass-inner), 0 10px 24px -14px var(--v2-glass-shadow); font-size: 12px; }
.v2-reg .cite-pop b { display: block; margin-bottom: 2px; }
.v2-reg .cite-pop span { color: var(--v2-muted); }

.v2-reg .composer { width: 100%; max-width: 620px; padding: 12px; border-radius: 18px; }
.v2-reg .composer-text { min-height: 28px; font-size: 14px; color: var(--v2-faint); }
.v2-reg .composer-foot { display: flex; align-items: center; gap: 6px; margin-top: 8px; flex-wrap: wrap; }
.v2-reg .composer-foot .hint { margin-left: auto; font: 400 10.5px/1 var(--font-mono); color: var(--v2-faint); }
.v2-reg .send { width: 32px; height: 32px; border-radius: 10px; border: 0; display: grid; place-items: center; background: var(--accent); color: var(--v2-accent-ink); cursor: pointer; }

.v2-reg .tile { width: 100%; max-width: 210px; border-radius: var(--v2-r-inner); overflow: hidden; background: var(--v2-field); }
.v2-reg .tile-img { aspect-ratio: 16 / 9; position: relative; background: radial-gradient(circle, var(--v2-muted) 1px, transparent 1.6px) 0 0 / 7px 7px, var(--v2-field); }
.v2-reg .tile-img em { position: absolute; left: 6px; top: 6px; padding: 2px 6px; border-radius: 6px; font: 500 10px/1 var(--font-mono); font-style: normal; background: var(--v2-solid); color: var(--v2-ink); }
.v2-reg .tile-body { padding: 8px 10px; display: flex; flex-direction: column; gap: 3px; }
.v2-reg .tile-body b { font: 600 12px/1.3 var(--font-ui); }
.v2-reg .tile-body .price { font: 600 13px/1.2 var(--font-mono); }
.v2-reg .tile-body small { font-size: 11px; color: var(--v2-muted); }

.v2-reg .banner { width: 100%; display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 8px 12px; border-radius: var(--v2-r-inner); background: var(--v2-field); font-size: 12.5px; }
.v2-reg .chips { display: flex; flex-wrap: wrap; gap: 6px; }
"""


def main() -> int:
    ic = ICONS_TS.read_text(encoding="utf-8")
    body = ic[ic.index("{") + 1 : ic.index("} as const")]
    pairs = re.findall(r"^\s*'?(\w+)'?:'(.*)',?\s*$", body, re.M)
    icons = {k: v.rstrip("'") for k, v in pairs}

    def I(n: str, c: str = "") -> str:
        return f'<svg class="ico {c}" viewBox="0 0 24 24" aria-hidden="true">{icons[n]}</svg>'

    grid = "".join(f'<div class="ig">{I(n)}<span class="mono">{n}</span></div>' for n in icons)
    v2_section, v2_comps, v2_states = render_v2_registry_section()

    html = f'''<!doctype html>
<html lang="en" data-layout="floating">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Satz Components</title>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Besley:wght@700&family=Inter:wght@400;500;600&family=JetBrains+Mono:wght@400;500&display=swap">
<link rel="stylesheet" href="../../src/design-system/tokens.css">
<link rel="stylesheet" href="../../src/design-system/components.css">
<style>
/* Gallery-only layout. Do not copy into the app. */
html,body{{margin:0;height:auto}}
body{{padding-block:24px 64px;padding-left:max(16px,env(safe-area-inset-left,0px));padding-right:max(16px,env(safe-area-inset-right,0px))}}
.g{{max-width:1120px;margin:0 auto;display:flex;flex-direction:column;gap:32px}}
.g-h{{display:flex;align-items:center;gap:16px;flex-wrap:wrap;position:sticky;top:0;z-index:5;padding:10px 0;background:var(--ground)}}
.g-h h1{{margin:0;font:700 26px/1 var(--font-display)}}
.g-h .seg:first-of-type{{margin-left:auto}}
.g-s{{display:flex;flex-direction:column;gap:12px}}
.g-s > h2{{margin:0;font:700 18px/1.2 var(--font-display)}}
.g-s > p{{margin:0;color:var(--muted);font-size:var(--fs-sm);max-width:70ch}}
.g-row{{display:flex;flex-wrap:wrap;align-items:center;gap:10px}}
.g-box{{background:var(--solid);border:1px solid var(--line);border-radius:var(--r-inner);padding:18px;display:flex;flex-direction:column;gap:14px;min-width:0}}
.g-2{{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:14px}}
.sw{{display:grid;grid-template-columns:repeat(auto-fill,minmax(130px,1fr));gap:8px}}
.sw div{{border:1px solid var(--line);border-radius:var(--r-ctl);overflow:hidden;font-size:var(--fs-xs)}}
.sw i{{display:block;height:44px}}
.sw span{{display:block;padding:6px 8px}}
.ig{{display:flex;flex-direction:column;align-items:center;gap:6px;padding:12px 4px;border-radius:var(--r-ctl);font-size:10.5px;color:var(--muted)}}
.ig:hover{{background:var(--hover);color:var(--ink)}}
.igrid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(84px,1fr));gap:4px}}
.mini-side{{width:232px;position:relative;overflow:visible;padding:12px 10px 10px;border:1px dashed var(--line);border-radius:var(--r-inner);display:flex;flex-direction:column}}
.thumb-demo{{background:var(--accent-soft) radial-gradient(circle,var(--accent) 1px,transparent 1.5px) 0 0/5px 5px}}
{V2_REGISTRY_CSS}
</style>
</head>
<body class="ds">
<div class="g">
 <div class="g-h">
  <h1>Satz components</h1>
  <span class="faint mono" style="font-size:11px">v2 canonical · spec docs/design/COMPONENTS.yaml</span>
  <div class="seg" role="group" aria-label="Theme"><button id="t-light" data-t="light" aria-pressed="false">Light</button><button id="t-dark" data-t="dark" aria-pressed="false">Dark</button></div>
  <div class="seg" role="group" aria-label="Layout"><button id="l-floating" data-l="floating" aria-pressed="true">Floating</button><button id="l-flush" data-l="flush" aria-pressed="false">Flush</button></div>
 </div>

 <section class="g-s"><h2>2.1 Color</h2><p>Semantic tokens. Components never use hex values.</p>
  <div class="sw">{''.join(f'<div><i style="background:var(--{t})"></i><span class="mono">--{t}</span></div>' for t in ['ground','solid','field','hover','line','ink','muted','faint','accent','accent-soft','thumb','lilac','good','warn','danger'])}</div>
 </section>

 <section class="g-s"><h2>2.2 Type</h2>
  <div class="g-box">
   <div class="display" style="font-size:var(--fs-2xl)">Where do you want to start?</div>
   <div class="display" style="font-size:var(--fs-xl)">Heating maintenance on 24 Nov</div>
   <div style="font:600 var(--fs-lg) var(--font-ui)">EU grid operators agree on a shared winter reserve</div>
   <div style="font-size:var(--fs-md);max-width:62ch;line-height:var(--lh-read)">Reading text at 13.5px Inter with 1.6 line height. Our technician will service the gas boilers in all units on Tuesday between 08:00 and 12:00.</div>
   <div class="muted" style="font-size:var(--fs-xs)">Meta line · orders lane · Deutsche Bahn · 2h</div>
   <div class="label">Section label <span class="ct">4</span></div>
   <div class="mono" style="font-size:var(--fs-xs)">gemma-4-e4b · conf 7.8 · 182 / 200 · satz://news</div>
  </div>
 </section>

 <section class="g-s"><h2>5.1 Primitives</h2>
  <div class="g-2">
   <div class="g-box">
    <div class="label">Buttons</div>
    <div class="g-row"><button class="btn btn--primary">Send</button><button class="btn btn--secondary">Reply</button><button class="btn btn--ghost">Cancel</button><button class="btn btn--danger">Remove</button><button class="btn btn--secondary" disabled>Disabled</button></div>
    <div class="g-row"><button class="btn btn--ghost btn--s">Open reader</button><button class="btn btn--ghost btn--s">Perspectives (3)</button><button class="btn btn--ghost btn--s">Save</button></div>
    <div class="g-row"><button class="ibtn" title="Home" aria-label="Home">{I('home')}</button><button class="ibtn on" title="Brain" aria-label="Brain">{I('brain')}</button><button class="ibtn" title="Telemetry" aria-label="Telemetry">{I('pulse')}<i class="dot"></i></button><button class="ibtn" title="More" aria-label="More">{I('more')}</button></div>
    <div class="seg" role="group" aria-label="Example"><button aria-pressed="true">1 Email</button><button aria-pressed="false">2 Ping</button><button aria-pressed="false">3 Information</button><button aria-pressed="false">4 Promotion</button></div>
   </div>
   <div class="g-box">
    <div class="label">Inputs</div>
    <input id="d-in" class="input" placeholder="Profile name">
    <div class="form-row"><input id="d-pin" class="input pin" placeholder="PIN" value="••••••"><button class="btn btn--primary">Unlock</button><button class="btn btn--secondary">Unlock with Touch ID</button></div>
    <div class="input-wrap">{I('search')}<input id="d-search" class="input" placeholder="Filter domain, category, rubric"></div>
    <select id="d-sel" class="select"><option>EU grid winter reserve</option></select>
    <div class="slider-row"><span class="muted" style="font-size:var(--fs-sm)">Personal trust</span><input id="d-sl" class="slider" type="range" value="60"><span class="slider-val">6.0</span></div>
   </div>
   <div class="g-box">
    <div class="label">Chips, badges, status</div>
    <div class="g-row"><span class="badge soft"><b>dw.com</b> 8.4</span><span class="badge soft"><b>lemonde.fr</b> 8.1 · fr</span><span class="badge soft">+2</span></div>
    <div class="g-row"><button class="chip on">All mail</button><button class="chip">Personal</button><button class="chip">Studio</button></div>
    <div class="g-row"><button class="chip">{I('attach','ico-xs')} tab</button><button class="chip">gemma-4 · local {I('chev','ico-xs')}</button></div>
    <div class="g-row"><span class="badge">12</span><span class="badge soft">4 new</span><span class="status status--good"><i></i>ready</span><span class="status status--warn"><i></i>no key</span><span class="status status--danger"><i></i>offline</span><span class="status status--live"><i></i>running</span></div>
    <div class="g-row" style="font-size:var(--fs-md)">Germany wants pro rata <span class="cite">1</span> and France <span class="cite flagged">3</span><span class="flag">cut</span><span class="flag">translated</span><span class="kbd">⌘K</span></div>
   </div>
   <div class="g-box">
    <div class="label">Banners</div>
    <div class="banner">{I('lock')}<span>Mail is locked. Enter your PIN to read it.</span><button class="btn btn--primary">Unlock</button></div>
    <div class="banner warn">{I('pulse')}<span><b>Gemma is loading.</b> Answers use x-planck until it is warm.</span></div>
    <div class="banner danger">{I('x')}<span><b>Sidecar offline.</b> Restart it from Settings.</span><button class="btn btn--secondary">Retry</button></div>
   </div>
  </div>
 </section>

 <section class="g-s"><h2>5.2 Sidebar, 5.4 Telemetry</h2>
  <div class="g-row" style="align-items:flex-start;gap:24px">
   <div class="mini-side side" style="height:520px">
    <div class="brand"><span class="display" style="font-size:20px">Satz</span><span class="ver">0.7</span></div>
    <div class="group-label">Work</div>
    <a class="nav-item on" href="#v2-registry"><i class="dot-ic"></i><span class="lbl">Mail</span><em>12</em></a>
    <a class="nav-item" href="#v2-registry"><i class="dot-ic"></i><span class="lbl">News</span><em>4 new</em></a>
    <div class="sec-block">
     <div class="sec-head-row"><span class="sec-label">Conversations</span><span class="sec-count">2</span></div>
     <div class="conv-row on"><span class="lbl">Compare induction hobs</span><span class="row-slot"><span class="row-meta">4 tabs</span></span></div>
     <div class="conv-row"><span class="lbl">Steuererklärung Q&amp;A</span><span class="row-slot"><span class="row-meta">5h</span></span></div>
    </div>
    <div class="foot"><button class="ibtn" aria-label="Brain">{I('brain')}</button><button class="ibtn" aria-label="Settings">{I('settings')}</button><button class="ibtn on" aria-label="Telemetry">{I('pulse')}<i class="dot"></i></button><span class="prof"><span class="avatar">N</span>Nikita</span></div>
    <div class="telemetry-pop">
     <div class="label">Model</div>
     <div class="kv"><span>Active</span><span>gemma-4-e4b</span><span>Gemma</span><span class="status status--good"><i></i>warm · gpu</span><span>Privacy</span><span>on-device</span></div>
     <div class="label">Context</div>
     <div class="kv"><span>Sources in context</span><span>14</span><span>Mail processing</span><span>182 / 200</span></div>
     <div class="meter" style="--v:91%"><b></b></div>
    </div>
   </div>
   <div class="g-box" style="flex:1;min-width:300px">
    <div class="label">Menu</div>
    <div class="menu" style="width:220px"><button class="menu-item">{I('compose')}Rename<span class="end">F2</span></button><button class="menu-item">{I('pin')}Unpin</button><button class="menu-item">{I('archive')}Archive</button><div class="sep"></div><button class="menu-item danger">{I('trash')}Delete</button></div>
    <div class="label">Chrome toolbar &amp; tabs</div>
    <div class="chrome" style="margin:0"><div class="chrome-row"><button class="ibtn" aria-label="Back">{I('back')}</button><button class="ibtn" aria-label="Forward">{I('fwd')}</button><button class="ibtn" aria-label="Reload">{I('reload')}</button><div class="addr">{I('globe','ico-sm')}<span class="host">dw.com</span>/en/eu-grid-reserve<span class="kbd">⌘L</span></div><button class="ibtn" aria-label="Bookmark">{I('star')}</button></div>
    <div class="chrome-row"><div class="seg seg-sm lanes"><button aria-selected="false">Chat</button><button aria-selected="true">Inbox <span class="count">12</span></button><button aria-selected="false">Pings <span class="count">3</span></button></div><span class="webtab"><span class="ttl">dw.com</span><button class="ibtn ibtn--s" aria-label="Close">{I('x','ico-xs')}</button></span></div></div>
   </div>
  </div>
 </section>

 <section class="g-s"><h2>5.6 Composer, 5.8 Home bar</h2>
  <div class="g-box">
   <div class="cmd glass"><div class="cmd-field">{I('cmd')}<input id="d-big" placeholder="url, question, mail: term, brain: term, or a command"><span class="kbd">⌘K</span></div><div class="cmd-foot"><div class="chips"><button class="btn btn--secondary btn--s">{I('attach','ico-xs')} tab</button><button class="chip">gemma-4 · local {I('chev','ico-xs')}</button></div><button class="btn btn--primary btn--s send" aria-label="Send">{I('send')}</button></div></div>
   <div class="composer glass" style="padding:var(--sp-3) var(--sp-4)"><input class="composer-text" id="d-comp" placeholder="Ask about today's news"><div class="composer-foot"><div class="chips"><span class="chip"><b>dw.com</b> tab</span><button class="chip">{I('attach','ico-xs')}</button><button class="chip">gemma-4 · local {I('chev','ico-xs')}</button></div><button class="btn btn--primary btn--s send" aria-label="Send">{I('send')}</button></div><div class="sugg"><button>compare perspectives</button><button>what changed since this morning?</button><button>only Berlin</button></div></div>
   <div class="home-cols"><div><div class="label">For you<span class="end">refresh</span></div>
    <div class="digest"><span class="digest-src">{I('mail')}</span><div class="digest-body"><b>DB refund of €38.90 approved</b><small>orders lane · Deutsche Bahn · 2h</small></div></div>
    <div class="digest"><span class="digest-src">{I('news')}</span><div class="digest-body"><b>EU grid operators agree on shared winter reserve</b><small>3 source families · conf 7.8</small></div><span class="digest-thumb thumb-demo"></span></div></div>
    <div><div class="label">Resume<span class="end">all</span></div><div class="row">{I('chat')}<span class="t">Compare induction hobs</span><span class="meta">4 tabs</span></div><div class="row">{I('pin')}<span class="t">Berlin flat search</span><span class="meta">6 src</span></div></div></div>
  </div>
 </section>

 <section class="g-s"><h2>5.9 Chat thread, 5.10 Agent</h2>
  <div class="g-2">
   <div class="g-box"><div class="thread">
    <div class="msg-you">Where do Germany and France disagree on the reserve?</div>
    <div class="msg-bot"><span class="msg-meta">gemma-4-e4b · 09:41 · 3 sources</span><span class="msg-text">The split is over cost allocation. Germany wants idle capacity paid pro rata <span class="cite">1</span>; France argues exporters should carry more <span class="cite">3</span>.</span><div class="msg-sources"><span>1 · dw.com · 8.4</span><span>3 · lemonde.fr · 8.1 · translated</span></div></div>
    <div class="stream"><span class="stream-now"><i class="dot live"></i>Reading reuters.com</span><span class="stream-step">Planned 3 queries · on-device</span><span class="stream-step">Fetched dw.com, lemonde.fr</span></div>
    <div class="draft"><span class="gate">Draft · sends only after you press Send</span><span>Hallo, der Schlüssel liegt bei Frau Weber, Wohnung 2B.</span><div class="acts"><button class="btn btn--primary">Send</button><button class="btn btn--secondary">Edit</button></div></div>
    <div class="findings"><div class="finding"><span class="thumb-demo" style="height:90px;display:block"></span><div><span>Bosch PIE631</span><span class="price">€449</span></div></div><div class="finding"><span class="thumb-demo" style="height:90px;display:block"></span><div><span>Siemens EH645</span><span class="price">€399</span></div></div></div>
   </div></div>
   <div class="g-box" style="padding:0;overflow:hidden"><div class="agent" style="height:100%">
    <div class="ag-h"><span class="spark-tile">{I('spark')}</span><div class="ag-title"><b>On this tab</b><small>Inbox · message 1 of 12</small></div><button class="ibtn" aria-label="Fold agent">{I('panel')}</button></div>
    <div class="tabs"><span class="tab on">Chat</span><span class="tab">Sources <span class="n">14</span></span></div>
    <div class="ag-body"><div class="source-row"><div class="source-row-top"><span class="favicon thumb-demo"></span><span class="t">EU grid reserve deal</span><span class="trust">8.4</span></div><div class="source-row-meta">dw.com <span class="flag">cut</span></div></div><div class="source-row"><div class="source-row-top"><span class="favicon thumb-demo"></span><span class="t">Réserve d'hiver commune</span><span class="trust">8.1 · 6.5</span></div><div class="source-row-meta">lemonde.fr</div></div></div>
    <div class="composer"><input class="composer-text" id="d-ag" placeholder="Ask about this email"><div class="composer-foot"><button class="btn btn--primary btn--s send" aria-label="Send">{I('send')}</button></div></div>
   </div></div>
  </div>
 </section>

 <section class="g-s"><h2>5.11 Cards, tables, 5.13 Mail, 5.14 News</h2>
  <div class="story"><span class="story-thumb thumb-demo"></span><div class="story-c">
   <div class="story-meta"><span class="live">developing · 40m</span><span>energy · EU</span><span class="conf">conf 7.8 <i style="--c:78%"></i></span></div>
   <h3 class="story-title">EU grid operators agree on a shared winter reserve for cross-border shortfalls</h3>
   <ul><li>ENTSO-E members pool 4.2 GW of standby capacity through March.</li><li>Germany and France disagree on who pays for idle reserve.</li></ul>
   <div class="story-foot"><div class="pills"><button class="chip"><b>dw.com</b> 8.4</button><button class="chip"><b>reuters.com</b> 8.9</button><button class="chip" title="lemonde.fr 8.1 · fr">+1</button></div><div class="acts"><button class="btn btn--ghost btn--s">Open reader</button><button class="btn btn--ghost btn--s">Perspectives (3)</button><button class="btn btn--ghost btn--s">Save</button><button class="ibtn ibtn--s" aria-label="More actions">{I('more','ico-sm')}</button></div></div>
  </div></div>
  <div class="g-2">
   <div class="g-box" style="padding:0;overflow:hidden"><div class="mail-list" style="border-right:0">
    <div class="mail-row on"><div class="h"><i class="dot accent"></i><b>Hausverwaltung Kranz</b><span class="time">09:12</span></div><div class="s">Heating maintenance on 24 Nov</div><div class="p">Dear tenants, our technician will service the boilers…</div></div>
    <div class="mail-row read"><div class="h"><b>Finanzamt Berlin</b><span class="time">Mon</span></div><div class="s">Eingangsbestätigung Ihrer Erklärung</div><div class="p">Ihre Einkommensteuererklärung 2025 ist eingegangen…</div></div>
   </div></div>
   <div class="g-box"><h2 class="mail-subject">Heating maintenance on 24 Nov</h2><div class="mail-from"><span class="avatar lg">HK</span><b>Hausverwaltung Kranz</b><span class="when">Wed 18 Nov · 09:12</span></div><div class="extract">{I('cal')}<span><b>Action:</b> be home Tue 24 Nov, 08:00 to 12:00</span><button class="btn btn--primary">Add to calendar</button></div></div>
  </div>
  <div class="table-wrap"><table class="table"><thead><tr><th>Domain</th><th>Category</th><th class="num">System</th><th class="num">Effective</th></tr></thead><tbody><tr><td>dw.com</td><td>public broadcaster</td><td class="num">8.4</td><td class="num">8.6</td></tr><tr><td>euractiv.com</td><td>trade press</td><td class="num">7.4</td><td class="num">7.4</td></tr></tbody></table></div>
  <div class="card"><div class="card-h"><b>Add mail account</b><span class="end"><span class="faint" style="font-size:var(--fs-xs)">Credentials are stored in your encrypted vault</span></span></div><div class="form-row"><input id="d-em" class="input" placeholder="you@gmail.com"><input id="d-pw" class="input" type="password" placeholder="App password"><button class="btn btn--secondary">Test</button><button class="btn btn--primary">Add account</button></div></div>
 </section>

 <section class="g-s"><h2>6 Icons</h2><div class="g-box"><div class="igrid">{grid}</div></div></section>

 {v2_section}
</div>
<script>
(()=>{{const r=document.documentElement;
 const set=(k,v,attr)=>{{r.setAttribute(attr,v);document.querySelectorAll('[data-'+k+']').forEach(b=>b.setAttribute('aria-pressed',b.dataset[k]===v))}};
 const dark=matchMedia('(prefers-color-scheme: dark)').matches; set('t',dark?'dark':'light','data-theme');
 document.querySelectorAll('[data-t]').forEach(b=>b.onclick=()=>set('t',b.dataset.t,'data-theme'));
 document.querySelectorAll('[data-l]').forEach(b=>b.onclick=()=>set('l',b.dataset.l,'data-layout'));
 document.querySelectorAll('.v2-reg [data-dl]').forEach(el=>{{if(el.children.length)return;for(let rr=0;rr<5;rr++)for(let cc=0;cc<5;cc++){{const d=document.createElement('i');d.style.setProperty('--d',String(rr+cc));el.appendChild(d);}}}});
 const placeSeg=s=>{{const ind=s.querySelector('.seg-ind'),sel=s.querySelector('[aria-selected="true"]');if(!ind||!sel||!sel.offsetWidth)return;ind.style.width=sel.offsetWidth+'px';ind.style.transform='translateX('+sel.offsetLeft+'px)';}};
 document.querySelectorAll('.v2-reg .seg').forEach(s=>{{placeSeg(s);s.querySelectorAll('[role="tab"]').forEach(t=>{{t.onclick=()=>{{s.querySelectorAll('[role="tab"]').forEach(x=>x.setAttribute('aria-selected','false'));t.setAttribute('aria-selected','true');placeSeg(s);}};}});}});
 document.querySelectorAll('.v2-reg .disc').forEach(d=>{{const b=d.querySelector('.disc-trigger');if(b)b.onclick=()=>{{const o=!d.classList.contains('is-open');d.classList.toggle('is-open',o);b.setAttribute('aria-expanded',o?'true':'false');}};}});
 document.querySelectorAll('.v2-reg .chips').forEach(g=>{{g.querySelectorAll('.chip').forEach(c=>{{c.onclick=()=>{{g.querySelectorAll('.chip').forEach(x=>x.setAttribute('aria-pressed','false'));c.setAttribute('aria-pressed','true');}};}});}});
}})();
</script>
</body></html>'''
    OUT_HTML.write_text(html, encoding="utf-8")
    print(f"icons={len(icons)} v2_components={v2_comps} v2_states={v2_states}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
