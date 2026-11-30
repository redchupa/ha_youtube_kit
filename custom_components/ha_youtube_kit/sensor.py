"""Sensor platform for YouTube Watch Kit."""
from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import YouTubeWatchCoordinator


def build_device_info(entry: ConfigEntry) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name="YouTube Watch Kit",
        manufacturer="redchupa",
        model="YouTube Watch History & Subscriptions",
        entry_type=DeviceEntryType.SERVICE,
    )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: YouTubeWatchCoordinator = hass.data[DOMAIN][entry.entry_id]["coordinator"]
    async_add_entities(
        [
            LastWatchedSensor(coordinator, entry),
            TodayWatchedSensor(coordinator, entry),
            MonthlyWatchedSensor(coordinator, entry),
            SubscriptionsSensor(coordinator, entry),
            RecommendedSensor(coordinator, entry),
        ]
    )


class _BaseYouTubeSensor(CoordinatorEntity[YouTubeWatchCoordinator], SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator: YouTubeWatchCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_device_info = build_device_info(entry)

    @property
    def _d(self) -> dict[str, Any]:
        return self.coordinator.data or {}


class LastWatchedSensor(_BaseYouTubeSensor):
    _attr_translation_key = "last_watched"
    _attr_icon = "mdi:youtube"

    def __init__(self, coordinator: YouTubeWatchCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{entry.entry_id}_last_watched"

    @property
    def native_value(self) -> str | None:
        last = self._d.get("last_watched")
        if not isinstance(last, dict):
            return None
        title = str(last.get("title") or "")
        return title[:250] or None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        last = self._d.get("last_watched") or {}
        live = self._d.get("live") or []
        return {
            "video_id": last.get("video_id"),
            "channel": last.get("channel"),
            "duration": last.get("duration"),
            "thumbnail": last.get("thumbnail"),
            "url": last.get("url"),
            "recent_videos": live[:10],
        }


class TodayWatchedSensor(_BaseYouTubeSensor):
    _attr_translation_key = "today_watched"
    _attr_icon = "mdi:calendar-today"
    _attr_state_class = SensorStateClass.TOTAL

    def __init__(self, coordinator: YouTubeWatchCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{entry.entry_id}_today_watched"

    @property
    def native_value(self) -> int:
        return int(self._d.get("today_count", 0))


class MonthlyWatchedSensor(_BaseYouTubeSensor):
    _attr_translation_key = "monthly_watched"
    _attr_icon = "mdi:calendar-month"
    _attr_state_class = SensorStateClass.TOTAL

    def __init__(self, coordinator: YouTubeWatchCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{entry.entry_id}_monthly_watched"

    @property
    def native_value(self) -> int:
        return int(self._d.get("month_count", 0))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "monthly_stats": self._d.get("monthly_stats") or {},
            "monthly_breakdown": self._d.get("monthly_breakdown") or {},
        }


class SubscriptionsSensor(_BaseYouTubeSensor):
    _attr_translation_key = "subscriptions"
    _attr_icon = "mdi:youtube-subscription"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: YouTubeWatchCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{entry.entry_id}_subscriptions"

    @property
    def native_value(self) -> int:
        subs = self._d.get("subscriptions") or {}
        return int(subs.get("total_count", 0))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        subs = self._d.get("subscriptions") or {}
        channels = subs.get("channels") or []
        return {
            "channel_names": [c.get("channel_name") for c in channels[:100]],
            "monthly_changes": self._d.get("monthly_subscription_changes") or {},
        }


class RecommendedSensor(_BaseYouTubeSensor):
    _attr_translation_key = "recommended"
    _attr_icon = "mdi:playlist-play"

    def __init__(self, coordinator: YouTubeWatchCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{entry.entry_id}_recommended"

    @property
    def native_value(self) -> int:
        return len(self._d.get("recommended") or [])

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"videos": self._d.get("recommended") or []}
