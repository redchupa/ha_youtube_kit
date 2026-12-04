"""YouTube Watch Kit — cookie-based YouTube watch history, subscriptions & analytics."""
from __future__ import annotations

import logging
import secrets

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .const import CONF_WEBHOOK_ID, DOMAIN
from .coordinator import YouTubeWatchCoordinator
from .panel import async_remove_panel, async_setup_panel
from .webhook import async_register_webhook, async_unregister_webhook
from .websocket import async_register_websocket_commands

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.BUTTON]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up YouTube Watch Kit from a config entry."""
    if not entry.data.get(CONF_WEBHOOK_ID):
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_WEBHOOK_ID: secrets.token_hex(24)}
        )

    coordinator = YouTubeWatchCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {
        "coordinator": coordinator,
    }

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    async_register_websocket_commands(hass)
    wh_id = entry.data[CONF_WEBHOOK_ID]
    await async_register_webhook(hass, wh_id, coordinator)
    entry.async_on_unload(lambda: async_unregister_webhook(hass, wh_id))
    await async_setup_panel(hass, require_admin=coordinator.admin_only)

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    ed = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if ed and "coordinator" in ed:
        coordinator = ed["coordinator"]
        coordinator.apply_updated_options()
        # Re-register the panel so a changed admin-only setting applies now.
        await async_remove_panel(hass)
        await async_setup_panel(hass, require_admin=coordinator.admin_only)
        await coordinator.async_request_refresh()


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry cleanly."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)

    if not hass.data.get(DOMAIN):
        await async_remove_panel(hass)

    return unload_ok
