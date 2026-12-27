"""Satz declarative tool registry & domain modules."""
from __future__ import annotations

from satz_tools.registry import (
    REGISTRY,
    SETTINGS_UNIFIED_DOMAINS,
    ToolRegistry,
    ToolSpec,
    satz_tool,
)

# Register all built-in Settings domain tools on import.
from satz_tools import (  # noqa: F401
    news_settings,
    settings_app,
    settings_history,
    settings_i18n,
    settings_mail,
    settings_models,
    settings_notifications,
    settings_oauth,
    settings_passwords,
    settings_profiles,
    settings_providers,
    settings_status,
    settings_surface_tools,
    shop_locate_tools,
)

__all__ = ["REGISTRY", "SETTINGS_UNIFIED_DOMAINS", "ToolRegistry", "ToolSpec", "satz_tool"]
