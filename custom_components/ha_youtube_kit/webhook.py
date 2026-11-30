"""Native Home Assistant webhook handler for real-time YouTube video ingest."""
from __future__ import annotations

import json
import logging
import re
from typing import Any

from aiohttp import web

from homeassistant.components import webhook
from homeassistant.core import HomeAssistant

from .const import DOMAIN, MAX_INGEST_BYTES
from .coordinator import YouTubeWatchCoordinator
from .fetcher import is_shorts

_LOGGER = logging.getLogger(__name__)
_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,20}$")


def _clean_text(value: Any, limit: int = 300) -> str:
    text = " ".join(str(value if value is not None else "").split())[:limit]
    return text or "N/A"


async def async_register_webhook(
    hass: HomeAssistant, webhook_id: str, coordinator: YouTubeWatchCoordinator
) -> None:
    async def _handle(
        hass: HomeAssistant, wh_id: str, request: web.Request
    ) -> web.Response:
        raw = await request.read()
        if not raw or len(raw) > MAX_INGEST_BYTES:
            return web.json_response({"error": "invalid_size"}, status=400)
        try:
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return web.json_response({"error": "invalid_json"}, status=400)
        if not isinstance(body, dict):
            return web.json_response({"error": "invalid_payload"}, status=400)

        vid = str(body.get("video_id") or "").strip()
        if not _VIDEO_ID_RE.fullmatch(vid):
            return web.json_response({"error": "invalid_video_id"}, status=400)

        video = {
            "video_id": vid,
            "title": _clean_text(body.get("title"), 300),
            "channel": _clean_text(body.get("channel"), 200),
            "duration": _clean_text(body.get("duration"), 32),
            "thumbnail": f"https://img.youtube.com/vi/{vid}/hqdefault.jpg",
            "url": f"https://www.youtube.com/watch?v={vid}",
        }
        if is_shorts(video) or "/shorts/" in str(body.get("url") or ""):
            return web.json_response({"ok": True, "ignored": "shorts"})

        added = await coordinator.async_ingest_video(video)
        return web.json_response({"ok": True, "added": added})

    webhook.async_register(
        hass,
        DOMAIN,
        "YouTube Watch Kit Ingest",
        webhook_id,
        _handle,
    )


def async_unregister_webhook(hass: HomeAssistant, webhook_id: str) -> None:
    webhook.async_unregister(hass, webhook_id)
