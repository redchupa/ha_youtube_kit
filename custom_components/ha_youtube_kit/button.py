"""Button platform for YouTube Watch Kit."""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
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
    async_add_entities([RefreshRecommendedButton(coordinator, entry)])


class RefreshRecommendedButton(
    CoordinatorEntity[YouTubeWatchCoordinator], ButtonEntity
):
    """Manually refresh recommended videos (subject to 10-minute cooldown)."""

    _attr_has_entity_name = True
    _attr_translation_key = "refresh_recommended"
    _attr_icon = "mdi:refresh"

    def __init__(self, coordinator: YouTubeWatchCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_refresh_recommended"
        self._attr_device_info = build_device_info(entry)

    async def async_press(self) -> None:
        result = await self.coordinator.async_refresh_recommended()
        if result.get("cooldown"):
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="recommended_cooldown",
                translation_placeholders={"seconds": str(result.get("retry_after", 0))},
            )
