"""Diagnostics support for YouTube Watch Kit (redacts all secrets)."""
from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import CONF_COOKIES_TEXT, CONF_WEBHOOK_ID, DOMAIN

TO_REDACT = {
    CONF_COOKIES_TEXT,
    CONF_WEBHOOK_ID,
    "cookies",
    "cookie",
    "password",
    "token",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return redacted diagnostics for a config entry."""
    ed = hass.data.get(DOMAIN, {}).get(entry.entry_id) or {}
    coordinator = ed.get("coordinator")
    data = coordinator.data if coordinator and coordinator.data else {}

    return {
        "entry_data": async_redact_data(dict(entry.data), TO_REDACT),
        "entry_options": async_redact_data(dict(entry.options), TO_REDACT),
        "runtime": {
            "cookies_valid": data.get("cookies_valid"),
            "cookie_problem": data.get("cookie_problem"),
            "cookie_maintenance": data.get("cookie_maintenance"),
            "today_count": data.get("today_count", 0),
            "month_count": data.get("month_count", 0),
            "subscription_count": (data.get("subscriptions") or {}).get("total_count", 0),
            "recommended_count": len(data.get("recommended") or []),
        },
    }
