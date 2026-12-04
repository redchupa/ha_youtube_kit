"""Static panel JS, reauth start, poll errors and button feedback."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import types
from unittest.mock import AsyncMock, MagicMock

import pytest

ROOT = Path(__file__).resolve().parent.parent
CC = ROOT / "custom_components" / "ha_youtube_kit"


def _load_pkg_module(mod_name: str):
    pkg = "ha_youtube_kit_mfpkg"
    if pkg not in sys.modules:
        stub = types.ModuleType(pkg)
        stub.__path__ = [str(CC)]
        sys.modules[pkg] = stub
    full = f"{pkg}.{mod_name}"
    if full in sys.modules:
        return sys.modules[full]
    spec = importlib.util.spec_from_file_location(full, CC / f"{mod_name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[full] = mod
    spec.loader.exec_module(mod)
    return mod


def test_panel_js_ships_as_static_file() -> None:
    js = CC / "frontend" / "js" / "panel.js"
    assert js.is_file()
    assert "customElements.define('ha-youtube-kit-panel'" in js.read_text(encoding="utf-8")
    panel_src = (CC / "panel.py").read_text(encoding="utf-8")
    assert "open(" not in panel_src  # nothing written into the package at runtime
    assert "_REGISTERED_HASS_IDS" not in panel_src


def test_versions_match() -> None:
    import json
    import re

    manifest = json.loads((CC / "manifest.json").read_text(encoding="utf-8"))
    const = (CC / "const.py").read_text(encoding="utf-8")
    assert re.search(r'^VERSION = "([^"]+)"', const, re.M).group(1) == manifest["version"]


def _bare_coordinator():
    coord_mod = _load_pkg_module("coordinator")
    coord = coord_mod.YouTubeWatchCoordinator.__new__(coord_mod.YouTubeWatchCoordinator)
    coord.hass = MagicMock()
    coord.entry = MagicMock()
    coord._reauth_started = False
    coord._repair_active = False
    coord.notify_cookie_invalid = True
    return coord_mod, coord


def test_reauth_started_once_and_reset_when_cookies_recover() -> None:
    pytest.importorskip("homeassistant")
    _, coord = _bare_coordinator()
    coord._sync_reauth(False, "logged_out")
    coord._sync_reauth(False, "logged_out")
    assert coord.entry.async_start_reauth.call_count == 1
    coord._sync_reauth(True, None)
    coord._sync_reauth(False, "missing")
    assert coord.entry.async_start_reauth.call_count == 2


@pytest.mark.asyncio
async def test_poll_network_error_becomes_update_failed() -> None:
    pytest.importorskip("homeassistant")
    import requests
    from homeassistant.helpers.update_coordinator import UpdateFailed

    _, coord = _bare_coordinator()
    coord.hass.async_add_executor_job = AsyncMock(
        side_effect=requests.exceptions.ConnectionError("down")
    )
    with pytest.raises(UpdateFailed):
        await coord._async_update_data()


@pytest.mark.asyncio
async def test_refresh_button_raises_during_cooldown() -> None:
    pytest.importorskip("homeassistant")
    from homeassistant.exceptions import HomeAssistantError

    button = _load_pkg_module("button")
    coord = MagicMock()
    coord.async_refresh_recommended = AsyncMock(
        return_value={"cooldown": True, "retry_after": 321}
    )
    btn = button.RefreshRecommendedButton.__new__(button.RefreshRecommendedButton)
    btn.coordinator = coord
    with pytest.raises(HomeAssistantError) as err:
        await btn.async_press()
    assert err.value.translation_key == "recommended_cooldown"
    assert err.value.translation_placeholders == {"seconds": "321"}
