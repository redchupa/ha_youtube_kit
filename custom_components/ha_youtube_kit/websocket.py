"""WebSocket API commands for YouTube Watch Kit sidebar panel."""
from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant

from .const import CONF_WEBHOOK_ID, DOMAIN, VERSION
from .cookie_manager import CookieFileError


def _get_coordinator(hass: HomeAssistant):
    for ed in hass.data.get(DOMAIN, {}).values():
        if isinstance(ed, dict) and "coordinator" in ed:
            return ed["coordinator"]
    return None


def async_register_websocket_commands(hass: HomeAssistant) -> None:
    websocket_api.async_register_command(hass, ws_get_state)
    websocket_api.async_register_command(hass, ws_upload_cookies)
    websocket_api.async_register_command(hass, ws_refresh_recommended)
    websocket_api.async_register_command(hass, ws_import_history)
    websocket_api.async_register_command(hass, ws_export_history)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/get_state"})
@websocket_api.async_response
async def ws_get_state(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    coord = _get_coordinator(hass)
    if coord is None:
        connection.send_error(msg["id"], "not_loaded", "YouTube Watch Kit is not loaded.")
        return
    if coord.admin_only and not (connection.user and connection.user.is_admin):
        connection.send_error(msg["id"], "unauthorized", "Administrators only.")
        return
    data = dict(coord.data or {})
    data["version"] = VERSION
    data["is_admin"] = bool(connection.user and connection.user.is_admin)
    # Only expose webhook ID to administrators
    if data["is_admin"]:
        wh_id = coord.entry.data.get(CONF_WEBHOOK_ID)
        data["webhook_path"] = f"/api/webhook/{wh_id}" if wh_id else None
    connection.send_result(msg["id"], data)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/upload_cookies",
        vol.Required("cookies"): str,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_upload_cookies(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    coord = _get_coordinator(hass)
    if coord is None:
        connection.send_error(msg["id"], "not_loaded", "YouTube Watch Kit is not loaded.")
        return
    if coord.admin_only and not (connection.user and connection.user.is_admin):
        connection.send_error(msg["id"], "unauthorized", "Administrators only.")
        return
    try:
        result = await coord.async_replace_cookies(msg["cookies"])
    except CookieFileError as err:
        connection.send_error(msg["id"], "invalid_cookies", str(err))
        return
    except Exception as err:
        connection.send_error(msg["id"], "save_failed", str(err))
        return
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/refresh_recommended"})
@websocket_api.async_response
async def ws_refresh_recommended(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    coord = _get_coordinator(hass)
    if coord is None:
        connection.send_error(msg["id"], "not_loaded", "YouTube Watch Kit is not loaded.")
        return
    if coord.admin_only and not (connection.user and connection.user.is_admin):
        connection.send_error(msg["id"], "unauthorized", "Administrators only.")
        return
    result = await coord.async_refresh_recommended()
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/import_history",
        vol.Required("history"): dict,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_import_history(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    coord = _get_coordinator(hass)
    if coord is None:
        connection.send_error(msg["id"], "not_loaded", "YouTube Watch Kit is not loaded.")
        return
    if coord.admin_only and not (connection.user and connection.user.is_admin):
        connection.send_error(msg["id"], "unauthorized", "Administrators only.")
        return
    try:
        res = await coord.async_import_history(msg["history"])
    except ValueError as err:
        connection.send_error(msg["id"], "invalid_history", str(err))
        return
    connection.send_result(msg["id"], res)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/export_history"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_export_history(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    coord = _get_coordinator(hass)
    if coord is None:
        connection.send_error(msg["id"], "not_loaded", "YouTube Watch Kit is not loaded.")
        return
    if coord.admin_only and not (connection.user and connection.user.is_admin):
        connection.send_error(msg["id"], "unauthorized", "Administrators only.")
        return
    history = await coord.async_export_history()
    connection.send_result(msg["id"], {"history": history})
