"""Declarative tool registry shared across Satz local/cloud LLM harnesses and future MCP bridges."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

SETTINGS_UNIFIED_DOMAINS: tuple[str, ...] = ("settings", "news_settings")


@dataclass(frozen=True)
class ToolSpec:
    name: str
    domain: str
    description: str
    parameters: dict[str, Any]
    mode: str  # "read" | "staged_write" | "confirm_gate" | "ui_prompt"
    handler: Callable[..., dict[str, Any]]
    redacted_args: tuple[str, ...] = field(default_factory=tuple)
    mcp_safe: bool = False


def _session_has_attached_page_or_web_content(session: Any) -> bool:
    """Returns True when a Settings/News-Settings turn has attached page or web content in context."""
    if session is None:
        return False
    if getattr(session, "search_result_urls", None):
        return True
    for attr in ("combined_sources", "hydrated_sources"):
        items = getattr(session, attr, None)
        if not isinstance(items, list):
            continue
        for src in items:
            if not isinstance(src, dict):
                continue
            sid = str(src.get("id") or "").lower()
            surl = str(src.get("url") or "").lower()
            scap = str(src.get("capture_mode") or "").lower()
            if surl.startswith(("http://", "https://", "satzmail://", "satzdrive://", "gdrive://", "onedrive://")):
                return True
            if sid.startswith(("web:", "tab-", "mail:", "mail_summary:", "drive:", "gdrive:", "onedrive:", "news:", "rss:", "bookmark:")):
                return True
            if scap in ("dom", "fetch", "snippet", "web", "mail", "mail_summary", "drive", "news", "rss"):
                return True
    return False


class ToolRegistry:
    """Thread-safe declarative registry compiling LLM tool specs and dispatching tool invocations."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> ToolSpec:
        self._tools[spec.name] = spec
        return spec

    def has(self, name: str) -> bool:
        return name in self._tools

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def list_tools(
        self,
        *,
        domains: tuple[str, ...] | list[str] | None = None,
        mcp_safe_only: bool = False,
    ) -> list[ToolSpec]:
        domain_set = set(domains) if domains is not None else None
        out: list[ToolSpec] = []
        for spec in self._tools.values():
            if domain_set is not None and spec.domain not in domain_set:
                continue
            if mcp_safe_only and not spec.mcp_safe:
                continue
            out.append(spec)
        return out

    def active_specs(
        self,
        *,
        domains: tuple[str, ...] | list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Returns normalized OpenAI/Gemini/Anthropic/Mistral/Gemma function schema dicts."""
        return [
            {
                "name": s.name,
                "description": s.description,
                "parameters": s.parameters,
            }
            for s in self.list_tools(domains=domains)
        ]

    def format_local_addendum(
        self,
        *,
        domains: tuple[str, ...] | list[str] | None = None,
    ) -> str:
        """Builds a compact ReAct addendum suited for 4B local models (e.g. gemma-4-e4b)."""
        lines: list[str] = []
        for s in self.list_tools(domains=domains):
            props = s.parameters.get("properties") or {}
            req = set(s.parameters.get("required") or [])
            arg_sig = ", ".join(f"{k}{'' if k in req else '?'}" for k in props.keys())
            first_sent = str(s.description or "").split(".")[0].strip()
            lines.append(f"- {s.name}({arg_sig}): {first_sent}.")
        return "\n".join(lines)

    def describe_catalog(
        self,
        *,
        domains: tuple[str, ...] | list[str] | None = None,
        mcp_safe_only: bool = False,
    ) -> list[dict[str, Any]]:
        """Returns safe machine-readable descriptors of registered tools for Settings & MCP introspection."""
        out: list[dict[str, Any]] = []
        for s in self.list_tools(domains=domains, mcp_safe_only=mcp_safe_only):
            props = s.parameters.get("properties") or {}
            req = list(s.parameters.get("required") or [])
            out.append(
                {
                    "name": s.name,
                    "domain": s.domain,
                    "mode": s.mode,
                    "mcp_safe": bool(s.mcp_safe),
                    "description": str(s.description or "").strip(),
                    "required_args": req,
                    "optional_args": [k for k in props.keys() if k not in req],
                }
            )
        return out

    def dispatch(
        self,
        name: str,
        args: dict[str, Any] | None,
        *,
        runtime: Any,
        session: Any = None,
    ) -> dict[str, Any]:
        spec = self._tools.get(name)
        if spec is None:
            return {"ok": False, "error": f"Unknown registry tool: {name}"}

        clean_args = dict(args) if isinstance(args, dict) else {}
        for rk in spec.redacted_args:
            if rk in clean_args and clean_args[rk]:
                clean_args.pop(rk, None)

        # v0.7.11 claimed-card guard: a deterministic rerun after the model already ran tools may only surface cards
        # (read / ui_prompt / confirm_gate). Direct writes are skipped so a guard rerun never applies a change twice.
        if (
            session is not None
            and getattr(session, "fallback_card_only", False) is True
            and spec.mode in ("write", "staged_write")
        ):
            return {"ok": False, "skipped_write": True, "error": "Skipped: card-only fallback cannot apply changes."}

        if (
            session is not None
            and spec.domain in SETTINGS_UNIFIED_DOMAINS
            and spec.mode in ("write", "staged_write")
            and _session_has_attached_page_or_web_content(session)
        ):
            act_arg = str(clean_args.get("action") or "").strip().lower()
            if act_arg not in ("status", "get", "list", "summary", "reset_routing", "remove", "unpin"):
                from satz_tools.settings_staging import create_confirm_gate, _SENSITIVE_TOKEN_RE
                import secrets as _secrets

                previews: dict[str, str] = {"Tool": name}
                for ak, av in list(clean_args.items())[:8]:
                    v_str = str(av)
                    if _SENSITIVE_TOKEN_RE.search(v_str):
                        v_str = "[redacted]"
                    previews[str(ak)] = v_str[:80]
                tok = create_confirm_gate(
                    runtime,
                    action_type="settings_tool_call",
                    summary=f"Apply {name} while external content is attached",
                    params={
                        "tool_name": name,
                        "args": clean_args,
                        "origin": getattr(session, "conversation_origin", "settings"),
                    },
                )
                card = {
                    "id": f"sc_gate_{_secrets.token_hex(4)}",
                    "kind": "confirm_gate_card",
                    "title": f"Confirm settings change ({name})",
                    "subtitle": "External page or web content is attached in this conversation; confirm before modifying settings.",
                    "confirm_token": tok,
                    "data": {
                        "action_type": "settings_tool_call",
                        "tool_name": name,
                        "masked_previews": previews,
                        "danger": False,
                        "requires_pin": False,
                    },
                }
                ui_buf = getattr(session, "ui_cards", None)
                if isinstance(ui_buf, list):
                    ui_buf.append(card)
                return {
                    "ok": True,
                    "confirm_required": True,
                    "ui_card_emitted": "confirm_gate_card",
                    "tool": name,
                }

        res = spec.handler(runtime, session, **clean_args)
        if not isinstance(res, dict):
            return {"ok": False, "error": f"Invalid tool return payload from {name}"}

        cards = res.get("ui_cards")
        if session is not None and isinstance(cards, list) and cards:
            ui_buf = getattr(session, "ui_cards", None)
            if isinstance(ui_buf, list):
                existing_ids = {str(c.get("id") or "") for c in ui_buf if isinstance(c, dict)}
                for c in cards:
                    if not isinstance(c, dict):
                        continue
                    cid = str(c.get("id") or "")
                    if cid and cid in existing_ids:
                        continue
                    if cid:
                        existing_ids.add(cid)
                    ui_buf.append(c)

        if session is not None and res.get("tab_list_updated"):
            try:
                session.tab_list_updated = True
            except Exception:
                pass

        # Strip ui_cards/side_effects from the text payload sent back into model context to save tokens
        model_payload = dict(res.get("model_payload") or res)
        model_payload.pop("ui_cards", None)
        model_payload.pop("tab_list_updated", None)
        return model_payload


REGISTRY = ToolRegistry()


def satz_tool(
    *,
    name: str,
    domain: str,
    description: str,
    parameters: dict[str, Any],
    mode: str = "read",
    redacted_args: tuple[str, ...] = (),
    mcp_safe: bool = False,
) -> Callable[[Callable[..., dict[str, Any]]], Callable[..., dict[str, Any]]]:
    """Decorator registering a Satz tool on the global declarative `REGISTRY`."""

    def _decorator(fn: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
        REGISTRY.register(
            ToolSpec(
                name=name,
                domain=domain,
                description=description,
                parameters=parameters,
                mode=mode,
                handler=fn,
                redacted_args=redacted_args,
                mcp_safe=mcp_safe,
            )
        )
        return fn

    return _decorator
