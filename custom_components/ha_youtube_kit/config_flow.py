"""Config flow, Reauth flow, and Options flow for YouTube Watch Kit."""
from __future__ import annotations

import os
import secrets
from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import (
    CONF_COOKIES_TEXT,
    CONF_DUPLICATE_MINUTES,
    CONF_FETCH_RECOMMENDED,
    CONF_ADMIN_ONLY,
    CONF_COOKIE_ROTATE_MINUTES,
    DEFAULT_COOKIE_ROTATE_MINUTES,
    MAX_COOKIE_ROTATE_MINUTES,
    MIN_COOKIE_ROTATE_MINUTES,
    CONF_NOTIFY_COOKIE_INVALID,
    CONF_SCAN_ALL_CHANNELS,
    CONF_SCAN_INTERVAL,
    CONF_SCAN_INTERVAL_RECOMMENDED,
    CONF_WEBHOOK_ID,
    COOKIES_FILENAME,
    DEFAULT_DUPLICATE_MINUTES,
    DEFAULT_FETCH_RECOMMENDED,
    DEFAULT_NOTIFY_COOKIE_INVALID,
    DEFAULT_SCAN_ALL_CHANNELS,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL_RECOMMENDED,
    DOMAIN,
    MAX_DUPLICATE_MINUTES,
    MAX_SCAN_INTERVAL,
    MAX_SCAN_INTERVAL_RECOMMENDED,
    MIN_DUPLICATE_MINUTES,
    MIN_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL_RECOMMENDED,
    STORAGE_DIR_NAME,
)
from .cookie_manager import CookieFileError, CookieManager, parse_cookie_text

# cookies.txt is multi-line: a single-line (password) input drops the line
# breaks and glues every cookie into one unparsable line.
_COOKIES_SELECTOR = TextSelector(
    TextSelectorConfig(type=TextSelectorType.TEXT, multiline=True)
)


class YouTubeWatchKitConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Setup and reauth flow for YouTube Watch Kit."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            cookies_text = (user_input.get(CONF_COOKIES_TEXT) or "").strip()
            if cookies_text:
                try:
                    await self.hass.async_add_executor_job(
                        parse_cookie_text, cookies_text
                    )
                except CookieFileError:
                    errors[CONF_COOKIES_TEXT] = "invalid_cookies"

            if not errors:
                await self.async_set_unique_id(DOMAIN)
                self._abort_if_unique_id_configured()

                if cookies_text:
                    cookies_path = self.hass.config.path(
                        ".storage", STORAGE_DIR_NAME, COOKIES_FILENAME
                    )
                    await self.hass.async_add_executor_job(
                        CookieManager(cookies_path).replace_from_text, cookies_text
                    )

                return self.async_create_entry(
                    title="YouTube Watch Kit",
                    data={
                        CONF_WEBHOOK_ID: secrets.token_hex(24),
                        CONF_SCAN_INTERVAL: int(
                            user_input.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
                        ),
                        CONF_DUPLICATE_MINUTES: int(
                            user_input.get(CONF_DUPLICATE_MINUTES, DEFAULT_DUPLICATE_MINUTES)
                        ),
                        CONF_FETCH_RECOMMENDED: bool(
                            user_input.get(CONF_FETCH_RECOMMENDED, DEFAULT_FETCH_RECOMMENDED)
                        ),
                        CONF_SCAN_INTERVAL_RECOMMENDED: int(
                            user_input.get(
                                CONF_SCAN_INTERVAL_RECOMMENDED,
                                DEFAULT_SCAN_INTERVAL_RECOMMENDED,
                            )
                        ),
                        CONF_SCAN_ALL_CHANNELS: bool(
                            user_input.get(CONF_SCAN_ALL_CHANNELS, DEFAULT_SCAN_ALL_CHANNELS)
                        ),
                        CONF_NOTIFY_COOKIE_INVALID: bool(
                            user_input.get(
                                CONF_NOTIFY_COOKIE_INVALID, DEFAULT_NOTIFY_COOKIE_INVALID
                            )
                        ),
                    },
                )

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_COOKIES_TEXT): _COOKIES_SELECTOR,
                    vol.Optional(
                        CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=MIN_SCAN_INTERVAL,
                            max=MAX_SCAN_INTERVAL,
                            step=10,
                            mode=NumberSelectorMode.BOX,
                            unit_of_measurement="s",
                        )
                    ),
                    vol.Optional(
                        CONF_FETCH_RECOMMENDED, default=DEFAULT_FETCH_RECOMMENDED
                    ): BooleanSelector(),
                    vol.Optional(
                        CONF_SCAN_ALL_CHANNELS, default=DEFAULT_SCAN_ALL_CHANNELS
                    ): BooleanSelector(),
                    vol.Optional(
                        CONF_NOTIFY_COOKIE_INVALID, default=DEFAULT_NOTIFY_COOKIE_INVALID
                    ): BooleanSelector(),
                }
            ),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: dict[str, Any]
    ) -> config_entries.ConfigFlowResult:
        """Handle reauthentication when cookies expire."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        errors: dict[str, str] = {}
        reauth_entry = self._get_reauth_entry()

        if user_input is not None:
            cookies_text = (user_input.get(CONF_COOKIES_TEXT) or "").strip()
            try:
                await self.hass.async_add_executor_job(parse_cookie_text, cookies_text)
            except CookieFileError:
                errors[CONF_COOKIES_TEXT] = "invalid_cookies"

            if not errors:
                ed = self.hass.data.get(DOMAIN, {}).get(reauth_entry.entry_id)
                if ed and "coordinator" in ed:
                    await ed["coordinator"].async_replace_cookies(cookies_text)
                else:
                    cookies_path = self.hass.config.path(
                        ".storage", STORAGE_DIR_NAME, COOKIES_FILENAME
                    )
                    await self.hass.async_add_executor_job(
                        CookieManager(cookies_path).replace_from_text, cookies_text
                    )
                return self.async_abort(reason="reauth_successful")

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {vol.Required(CONF_COOKIES_TEXT): _COOKIES_SELECTOR}
            ),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        return YouTubeWatchKitOptionsFlow()


class YouTubeWatchKitOptionsFlow(config_entries.OptionsFlow):
    """Options flow for YouTube Watch Kit (never prefills cookies)."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self.config_entry

        def _cur(key: str, default: Any) -> Any:
            return entry.options.get(key, entry.data.get(key, default))

        if user_input is not None:
            cookies_text = (user_input.get(CONF_COOKIES_TEXT) or "").strip()
            if cookies_text:
                try:
                    await self.hass.async_add_executor_job(
                        parse_cookie_text, cookies_text
                    )
                except CookieFileError:
                    errors[CONF_COOKIES_TEXT] = "invalid_cookies"

            if not errors:
                ed = self.hass.data.get(DOMAIN, {}).get(entry.entry_id)
                if cookies_text:
                    if ed and "coordinator" in ed:
                        await ed["coordinator"].async_replace_cookies(cookies_text)
                    else:
                        cookies_path = self.hass.config.path(
                            ".storage", STORAGE_DIR_NAME, COOKIES_FILENAME
                        )
                        await self.hass.async_add_executor_job(
                            CookieManager(cookies_path).replace_from_text, cookies_text
                        )

                new_options = {
                    CONF_SCAN_INTERVAL: int(
                        user_input.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
                    ),
                    CONF_DUPLICATE_MINUTES: int(
                        user_input.get(CONF_DUPLICATE_MINUTES, DEFAULT_DUPLICATE_MINUTES)
                    ),
                    CONF_FETCH_RECOMMENDED: bool(
                        user_input.get(CONF_FETCH_RECOMMENDED, DEFAULT_FETCH_RECOMMENDED)
                    ),
                    CONF_SCAN_INTERVAL_RECOMMENDED: int(
                        user_input.get(
                            CONF_SCAN_INTERVAL_RECOMMENDED,
                            DEFAULT_SCAN_INTERVAL_RECOMMENDED,
                        )
                    ),
                    CONF_SCAN_ALL_CHANNELS: bool(
                        user_input.get(CONF_SCAN_ALL_CHANNELS, DEFAULT_SCAN_ALL_CHANNELS)
                    ),
                    CONF_NOTIFY_COOKIE_INVALID: bool(
                        user_input.get(
                            CONF_NOTIFY_COOKIE_INVALID, DEFAULT_NOTIFY_COOKIE_INVALID
                        )
                    ),
                    CONF_ADMIN_ONLY: bool(user_input.get(CONF_ADMIN_ONLY, False)),
                    CONF_COOKIE_ROTATE_MINUTES: int(
                        user_input.get(
                            CONF_COOKIE_ROTATE_MINUTES, DEFAULT_COOKIE_ROTATE_MINUTES
                        )
                    ),
                }
                res = self.async_create_entry(title="", data=new_options)
                if ed and "coordinator" in ed:
                    ed["coordinator"].apply_updated_options()
                return res

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_COOKIES_TEXT): _COOKIES_SELECTOR,
                    vol.Optional(
                        CONF_SCAN_INTERVAL,
                        default=int(_cur(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)),
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=MIN_SCAN_INTERVAL,
                            max=MAX_SCAN_INTERVAL,
                            step=10,
                            mode=NumberSelectorMode.BOX,
                            unit_of_measurement="s",
                        )
                    ),
                    vol.Optional(
                        CONF_DUPLICATE_MINUTES,
                        default=int(_cur(CONF_DUPLICATE_MINUTES, DEFAULT_DUPLICATE_MINUTES)),
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=MIN_DUPLICATE_MINUTES,
                            max=MAX_DUPLICATE_MINUTES,
                            step=1,
                            mode=NumberSelectorMode.BOX,
                            unit_of_measurement="min",
                        )
                    ),
                    vol.Optional(
                        CONF_FETCH_RECOMMENDED,
                        default=bool(_cur(CONF_FETCH_RECOMMENDED, DEFAULT_FETCH_RECOMMENDED)),
                    ): BooleanSelector(),
                    vol.Optional(
                        CONF_SCAN_INTERVAL_RECOMMENDED,
                        default=int(
                            _cur(
                                CONF_SCAN_INTERVAL_RECOMMENDED,
                                DEFAULT_SCAN_INTERVAL_RECOMMENDED,
                            )
                        ),
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=MIN_SCAN_INTERVAL_RECOMMENDED,
                            max=MAX_SCAN_INTERVAL_RECOMMENDED,
                            step=60,
                            mode=NumberSelectorMode.BOX,
                            unit_of_measurement="s",
                        )
                    ),
                    vol.Optional(
                        CONF_SCAN_ALL_CHANNELS,
                        default=bool(_cur(CONF_SCAN_ALL_CHANNELS, DEFAULT_SCAN_ALL_CHANNELS)),
                    ): BooleanSelector(),
                    vol.Optional(
                        CONF_NOTIFY_COOKIE_INVALID,
                        default=bool(
                            _cur(CONF_NOTIFY_COOKIE_INVALID, DEFAULT_NOTIFY_COOKIE_INVALID)
                        ),
                    ): BooleanSelector(),
                    vol.Optional(
                        CONF_COOKIE_ROTATE_MINUTES,
                        default=int(
                            _cur(CONF_COOKIE_ROTATE_MINUTES, DEFAULT_COOKIE_ROTATE_MINUTES)
                        ),
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=MIN_COOKIE_ROTATE_MINUTES,
                            max=MAX_COOKIE_ROTATE_MINUTES,
                            step=1,
                            mode=NumberSelectorMode.BOX,
                            unit_of_measurement="min",
                        )
                    ),
                    vol.Optional(
                        CONF_ADMIN_ONLY,
                        default=bool(_cur(CONF_ADMIN_ONLY, False)),
                    ): BooleanSelector(),
                }
            ),
            errors=errors,
        )
