"""DataUpdateCoordinator for YouTube Watch Kit."""
from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timedelta
from typing import Any

import requests
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CONF_DUPLICATE_MINUTES,
    CONF_FETCH_RECOMMENDED,
    CONF_ADMIN_ONLY,
    CONF_NOTIFY_COOKIE_INVALID,
    CONF_SCAN_ALL_CHANNELS,
    CONF_SCAN_INTERVAL,
    CONF_SCAN_INTERVAL_RECOMMENDED,
    COOKIES_FILENAME,
    COOKIE_RECOVERY_RETRY_SEC,
    CONF_COOKIE_ROTATE_MINUTES,
    DEFAULT_COOKIE_ROTATE_MINUTES,
    DEFAULT_DUPLICATE_MINUTES,
    DEFAULT_FETCH_RECOMMENDED,
    DEFAULT_NOTIFY_COOKIE_INVALID,
    DEFAULT_SCAN_ALL_CHANNELS,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL_RECOMMENDED,
    DOMAIN,
    HISTORY_FILENAME,
    MIN_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL_RECOMMENDED,
    REFRESH_COOLDOWN_SEC,
    REPAIR_COOKIE_INVALID,
    STORAGE_DIR_NAME,
    SUBSCRIPTIONS_FILENAME,
    SUBSCRIPTIONS_INTERVAL_SEC,
)
from .fetcher import YouTubeHistoryFetcher, is_shorts
from .storage import WatchHistoryStore

_LOGGER = logging.getLogger(__name__)


class YouTubeWatchCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinates YouTube history, subscriptions, recommendations, and cookie health."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.entry = entry
        storage_dir = hass.config.path(".storage", STORAGE_DIR_NAME)
        self.storage_dir = storage_dir
        self.cookies_path = os.path.join(storage_dir, COOKIES_FILENAME)
        self.history_path = os.path.join(storage_dir, HISTORY_FILENAME)
        self.subs_path = os.path.join(storage_dir, SUBSCRIPTIONS_FILENAME)

        self.fetcher = YouTubeHistoryFetcher(self.cookies_path)
        self.store = WatchHistoryStore(self.history_path, self.subs_path)

        self._last_seen_by_channel: dict[str, str] = {}
        self._recent_added: dict[str, float] = {}
        self._last_subs_fetch: float = 0.0
        self._last_recommended_fetch: float = 0.0
        self._last_manual_refresh_recommended: float = 0.0
        self._last_cookie_recovery: float = 0.0
        self._repair_active: bool = False
        self._reauth_started: bool = False

        self._apply_options_from_entry()
        scan_sec = max(MIN_SCAN_INTERVAL, self.scan_interval)

        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=scan_sec),
        )

    def _opt(self, key: str, default: Any) -> Any:
        if key in self.entry.options:
            return self.entry.options[key]
        return self.entry.data.get(key, default)

    def _apply_options_from_entry(self) -> None:
        self.scan_interval = max(
            MIN_SCAN_INTERVAL, int(self._opt(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
        )
        self.duplicate_minutes = int(
            self._opt(CONF_DUPLICATE_MINUTES, DEFAULT_DUPLICATE_MINUTES)
        )
        self.fetch_recommended = bool(
            self._opt(CONF_FETCH_RECOMMENDED, DEFAULT_FETCH_RECOMMENDED)
        )
        # Server-protection floor: never poll recommendations more often than this (AGENTS.md).
        self.scan_interval_recommended = max(MIN_SCAN_INTERVAL_RECOMMENDED, int(
            self._opt(CONF_SCAN_INTERVAL_RECOMMENDED, DEFAULT_SCAN_INTERVAL_RECOMMENDED))
        )
        self.scan_all_channels = bool(
            self._opt(CONF_SCAN_ALL_CHANNELS, DEFAULT_SCAN_ALL_CHANNELS)
        )
        self.notify_cookie_invalid = bool(
            self._opt(CONF_NOTIFY_COOKIE_INVALID, DEFAULT_NOTIFY_COOKIE_INVALID)
        )
        self.admin_only = bool(self._opt(CONF_ADMIN_ONLY, False))
        self.cookie_rotate_sec = 60 * int(
            self._opt(CONF_COOKIE_ROTATE_MINUTES, DEFAULT_COOKIE_ROTATE_MINUTES)
        )
        self.fetcher.scan_all_channels = self.scan_all_channels

    def apply_updated_options(self) -> None:
        """Apply updated OptionsFlow settings immediately."""
        self._apply_options_from_entry()
        self.update_interval = timedelta(seconds=self.scan_interval)

    def _sync_poll(self, now_dt: datetime) -> dict[str, Any]:
        """Run synchronous fetch + cookie maintenance + storage off the event loop."""
        now_ts = time.time()
        self.fetcher.fetch_history()

        # Cookie rotation & recovery
        rotate_on = self.cookie_rotate_sec > 0
        if self.fetcher.cookies_valid:
            if rotate_on and (
                now_ts - self.fetcher.cookies.last_rotate_at >= self.cookie_rotate_sec
            ):
                self.fetcher.rotate_cookies()
        elif rotate_on:
            problem = self.fetcher.cookie_problem()
            if (
                problem == "logged_out"
                and now_ts - self._last_cookie_recovery >= COOKIE_RECOVERY_RETRY_SEC
            ):
                self._last_cookie_recovery = now_ts
                res = self.fetcher.rotate_cookies(force=True)
                if res is not False:
                    time.sleep(2.0)
                    self.fetcher.fetch_history()

        # Subscriptions (throttled to >= 180s)
        if self.fetcher.cookies_valid and now_ts - self._last_subs_fetch >= SUBSCRIPTIONS_INTERVAL_SEC:
            time.sleep(1.5)
            sub_data = self.fetcher.fetch_subscriptions()
            self._last_subs_fetch = time.time()
            if sub_data and sub_data.get("channels"):
                self.store.update_subscriptions(
                    sub_data["channels"],
                    self.fetcher.subscription_channel_keys,
                    now_dt,
                )

        # Recommended videos (throttled to scan_interval_recommended)
        if (
            self.fetch_recommended
            and self.fetcher.cookies_valid
            and now_ts - self._last_recommended_fetch >= self.scan_interval_recommended
        ):
            time.sleep(1.5)
            self.fetcher.fetch_recommended()
            self._last_recommended_fetch = time.time()

        # Record newly watched videos across all channels (excluding Shorts)
        videos = [v for v in (self.fetcher.history_data or []) if not is_shorts(v)]
        dup_sec = self.duplicate_minutes * 60
        by_channel = self.fetcher.history_by_channel or {"default": videos}
        for ch_key, ch_videos in by_channel.items():
            non_shorts = [v for v in ch_videos if not is_shorts(v)]
            if not non_shorts:
                continue
            latest = non_shorts[0]
            vid = latest.get("video_id")
            if not vid or vid == "N/A" or vid == self._last_seen_by_channel.get(ch_key):
                continue
            if now_ts - self._recent_added.get(vid, 0.0) >= dup_sec:
                if self.store.add_video(latest, now_dt):
                    self._recent_added[vid] = now_ts
            self._last_seen_by_channel[ch_key] = vid

        self._recent_added = {
            k: v for k, v in self._recent_added.items() if now_ts - v < dup_sec * 2
        }
        return self._build_snapshot(now_dt)

    def _build_snapshot(self, now_dt: datetime) -> dict[str, Any]:
        by_date = self.store.filtered_history()
        monthly_stats = self.store.get_monthly_stats()
        monthly_breakdown = self.store.get_monthly_breakdown()
        monthly_subs = self.store.get_monthly_subscription_changes()
        live = [v for v in (self.fetcher.history_data or []) if not is_shorts(v)]
        today_key = now_dt.strftime("%Y-%m-%d")
        month_key = now_dt.strftime("%Y-%m")

        last_watched = live[0] if live else None
        if last_watched is None and by_date:
            latest_day = sorted(by_date.keys(), reverse=True)[0]
            if by_date[latest_day]:
                last_watched = by_date[latest_day][0]

        now_ts = time.time()
        elapsed = now_ts - self._last_manual_refresh_recommended
        retry_after = int(max(0, REFRESH_COOLDOWN_SEC - elapsed))

        return {
            "cookies_valid": self.fetcher.cookies_valid,
            "cookie_problem": self.fetcher.cookie_problem(),
            "cookie_maintenance": self.fetcher.cookies.status(),
            "last_watched": last_watched,
            "today_count": len(by_date.get(today_key, [])),
            "month_count": monthly_stats.get(month_key, 0),
            "by_date": by_date,
            "monthly_stats": monthly_stats,
            "monthly_breakdown": monthly_breakdown,
            "live": live,
            "subscriptions": self.fetcher.subscriptions_data,
            "monthly_subscription_changes": monthly_subs,
            "recommended": self.fetcher.recommended_data or [],
            "fetch_recommended": self.fetch_recommended,
            "recommended_refresh_retry_after": retry_after,
            "recommended_refresh_available_at": int(now_ts + retry_after),
        }

    async def _async_update_data(self) -> dict[str, Any]:
        now_dt = dt_util.now()
        try:
            snapshot = await self.hass.async_add_executor_job(self._sync_poll, now_dt)
        except (requests.exceptions.RequestException, OSError, ValueError) as err:
            raise UpdateFailed(f"YouTube poll failed: {type(err).__name__}") from err
        self._sync_repair_issue(snapshot["cookies_valid"], snapshot["cookie_problem"])
        self._sync_reauth(snapshot["cookies_valid"], snapshot["cookie_problem"])
        return snapshot

    def _sync_reauth(self, cookies_valid: bool, problem: str | None) -> None:
        """Start a reauth flow once when cookies are missing or logged out.

        Polling keeps running (no ConfigEntryAuthFailed) so the automatic
        cookie recovery can still fix a logged-out session on its own; the
        reauth card is just the user-facing way to paste fresh cookies.
        """
        if cookies_valid or problem is None:
            self._reauth_started = False
            if cookies_valid:
                # Cookies were fixed elsewhere (sidebar panel or automatic
                # recovery): drop the pending "update cookies" reauth card.
                for flow in self.entry.async_get_active_flows(
                    self.hass, {config_entries.SOURCE_REAUTH}
                ):
                    self.hass.config_entries.flow.async_abort(flow["flow_id"])
            return
        if not self._reauth_started:
            self._reauth_started = True
            self.entry.async_start_reauth(self.hass)

    def _sync_repair_issue(self, cookies_valid: bool, problem: str | None) -> None:
        if cookies_valid or not self.notify_cookie_invalid or problem is None:
            if self._repair_active:
                ir.async_delete_issue(self.hass, DOMAIN, REPAIR_COOKIE_INVALID)
                self._repair_active = False
            return
        if not self._repair_active:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                REPAIR_COOKIE_INVALID,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="cookie_invalid",
                translation_placeholders={"reason": problem},
            )
            self._repair_active = True

    async def async_replace_cookies(self, cookie_text: str) -> dict[str, Any]:
        """Validate, save, and verify uploaded cookies off the event loop."""
        now_dt = dt_util.now()

        def _apply() -> int:
            count = self.fetcher.cookies.replace_from_text(cookie_text)
            self.fetcher.logged_out_detected = False
            self.fetcher.rate_limited_until = 0.0
            self._last_subs_fetch = 0.0
            self._last_recommended_fetch = 0.0
            self.fetcher.fetch_history()
            if self.cookie_rotate_sec <= 0:
                # Cookie refresh is turned off in the options.
                return count, None
            if self.fetcher.logged_out_detected:
                # A stale __Secure-*PSIDTS makes YouTube answer as logged out
                # even though the session is still valid: refresh it once.
                if self.fetcher.rotate_cookies(force=True) is not False:
                    time.sleep(2.0)
                    self.fetcher.fetch_history()
                return count, None
            if not self.fetcher.cookies_valid:
                return count, None
            # Check right away that Google lets us refresh this session.
            # Chrome on Windows binds Google sessions to the PC (DBSC): such
            # cookies work for a few hours but RotateCookies is rejected, so
            # the session is lost later. Tell the user now instead.
            return count, self.fetcher.rotate_cookies(force=True)

        count, rotate_ok = await self.hass.async_add_executor_job(_apply)
        snapshot = await self.hass.async_add_executor_job(self._build_snapshot, now_dt)
        self._sync_repair_issue(snapshot["cookies_valid"], snapshot["cookie_problem"])
        self._sync_reauth(snapshot["cookies_valid"], snapshot["cookie_problem"])
        self.async_set_updated_data(snapshot)
        if snapshot["cookies_valid"]:
            # Load subscriptions and recommendations right away instead of
            # waiting for the next poll (their throttles were reset above).
            self.entry.async_create_background_task(
                self.hass, self.async_request_refresh(), f"{DOMAIN}_refresh_after_cookies"
            )
        # Report cookie state from the snapshot built in the executor:
        # fetcher.cookie_problem() takes the CookieManager lock (held by
        # executor threads during YouTube requests), so it must never run
        # on the event loop.
        return {
            "cookie_count": count,
            "cookies_valid": snapshot["cookies_valid"],
            "cookie_problem": snapshot["cookie_problem"],
            "rotate_ok": rotate_ok,
        }

    async def async_refresh_recommended(self) -> dict[str, Any]:
        """Refresh recommended videos respecting the 10-minute cooldown."""
        now_ts = time.time()
        elapsed = now_ts - self._last_manual_refresh_recommended
        if elapsed < REFRESH_COOLDOWN_SEC:
            retry_after = int(REFRESH_COOLDOWN_SEC - elapsed)
            return {
                "cooldown": True,
                "retry_after": retry_after,
                "recommended": self.fetcher.recommended_data or [],
            }

        self._last_manual_refresh_recommended = now_ts
        self._last_recommended_fetch = now_ts
        videos = await self.hass.async_add_executor_job(self.fetcher.fetch_recommended)
        snapshot = await self.hass.async_add_executor_job(
            self._build_snapshot, dt_util.now()
        )
        self.async_set_updated_data(snapshot)
        return {
            "cooldown": False,
            "retry_after": REFRESH_COOLDOWN_SEC,
            "recommended": videos or [],
        }

    async def async_ingest_video(self, video: dict[str, Any]) -> bool:
        """Record a video ingested from the browser userscript webhook."""
        now_dt = dt_util.now()
        added = await self.hass.async_add_executor_job(
            self.store.add_video, video, now_dt
        )
        if added:
            snapshot = await self.hass.async_add_executor_job(
                self._build_snapshot, now_dt
            )
            self.async_set_updated_data(snapshot)
        return added

    async def async_import_history(self, payload: dict[str, Any]) -> dict[str, int]:
        """Import yt_history.json exported from youtube_monitoring_addon."""
        res = await self.hass.async_add_executor_job(
            self.store.import_history_dict, payload
        )
        snapshot = await self.hass.async_add_executor_job(
            self._build_snapshot, dt_util.now()
        )
        self.async_set_updated_data(snapshot)
        return res

    async def async_export_history(self) -> dict[str, Any]:
        return await self.hass.async_add_executor_job(self.store.filtered_history)
