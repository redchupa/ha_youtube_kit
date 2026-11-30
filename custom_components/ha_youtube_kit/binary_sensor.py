"""Binary sensor platform for YouTube Watch Kit."""
from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import YouTubeWatchCoordinator
from .sensor import build_device_info


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: YouTubeWatchCoordinator = hass.data[DOMAIN][entry.entry_id]["coordinator"]
    async_add_entities([CookiesValidBinarySensor(coordinator, entry)])


class CookiesValidBinarySensor(
    CoordinatorEntity[YouTubeWatchCoordinator], BinarySensorEntity
):
    """Indicates whether the stored YouTube cookies session is valid."""

    _attr_has_entity_name = True
    _attr_translation_key = "cookies_valid"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_icon = "mdi:cookie-check"

    def __init__(self, coordinator: YouTubeWatchCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_cookies_valid"
        self._attr_device_info = build_device_info(entry)

    @property
    def is_on(self) -> bool:
        return bool((self.coordinator.data or {}).get("cookies_valid", False))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        d = self.coordinator.data or {}
        maint = d.get("cookie_maintenance") or {}
        return {
            "cookie_problem": d.get("cookie_problem"),
            "cookie_count": maint.get("cookie_count", 0),
            "last_rotate_ok": maint.get("last_rotate_ok"),
            "last_rotate_at": maint.get("last_rotate_at"),
        }
