"""
YouTube watch history, subscriptions, and recommendations fetcher (cookie-based).
All network calls are synchronous and executed off the HA event loop via executor.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from typing import Any
from urllib.parse import unquote

import requests

from .cookie_manager import CookieManager

_LOGGER = logging.getLogger(__name__)

MAX_HISTORY_ITEMS = 20
MAX_RECOMMENDED_ITEMS = 3

INNERTUBE_BROWSE_URL = "https://www.youtube.com/youtubei/v1/browse?prettyPrint=false"
DEFAULT_CLIENT_VERSION = "2.20261106.00.00"
CHANNEL_LIST_TTL = 6 * 3600
_CLIENT_VERSION_RE = re.compile(r'"INNERTUBE_CLIENT_VERSION"\s*:\s*"([0-9.]+)"')
_LOGGED_IN_RE = re.compile(r"""["']LOGGED_IN["']\s*:\s*(true|false)""")


def detect_logged_in(html: str) -> bool | None:
    """Extract LOGGED_IN boolean flag from YouTube HTML."""
    if not html:
        return None
    m = _LOGGED_IN_RE.search(html)
    if m:
        return m.group(1) == "true"
    if '"DELEGATED_SESSION_ID":""' in html:
        return False
    return None


def is_shorts(video_data: dict[str, Any]) -> bool:
    """Return True if the video entry represents YouTube Shorts."""
    if video_data.get("duration") == "Shorts":
        return True
    if video_data.get("channel") == "YouTube Shorts":
        return True
    url = video_data.get("url") or ""
    return "/shorts/" in url


def _parse_subscriber_count(text: str) -> int:
    if not text or not isinstance(text, str):
        return 0
    match = re.search(r"([\d.,]+)\s*(만|천|억|K|M|만명|천명|억명)?", text.strip(), re.IGNORECASE)
    if not match:
        return 0
    try:
        num_str = match.group(1).replace(",", "")
        num = float(num_str) if "." in num_str else int(num_str)
    except (ValueError, TypeError):
        return 0
    unit = (match.group(2) or "").upper().replace("명", "").strip()
    if unit in ("만", "만명"):
        return int(num * 10_000)
    if unit in ("천", "천명"):
        return int(num * 1_000)
    if unit in ("억", "억명"):
        return int(num * 100_000_000)
    if unit == "K":
        return int(num * 1_000)
    if unit == "M":
        return int(num * 1_000_000)
    return int(num)


class YouTubeHistoryFetcher:
    """Fetches watch history, subscriptions, and recommendations using CookieManager."""

    def __init__(self, cookies_path: str) -> None:
        self.cookies_path = cookies_path
        self.cookies = CookieManager(cookies_path)
        self.cookies_valid = False
        self.logged_out_detected = False
        self.rate_limited_until: float = 0.0
        self.history_data: list[dict[str, Any]] = []
        self.subscriptions_data: dict[str, Any] | None = None
        self.recommended_data: list[dict[str, Any]] | None = None
        self.scan_all_channels = True
        self._thumb_cache: dict[str, str] = {}
        self._channels: list[dict[str, Any]] | None = None
        self._channels_at = 0.0
        self._client_version = DEFAULT_CLIENT_VERSION
        self.history_by_channel: dict[str, list[dict[str, Any]]] = {}
        self.subscription_channel_keys: list[str] | None = None

    def _get_session(self) -> requests.Session | None:
        session = self.cookies.session()
        if session is None:
            self.cookies_valid = False
        return session

    def _get(self, url: str) -> requests.Response | None:
        with self.cookies.lock:
            session = self._get_session()
            if session is None:
                return None
            try:
                return session.get(url, timeout=12)
            finally:
                try:
                    self.cookies.save_if_changed()
                except Exception as err:
                    _LOGGER.debug("Cookie save after GET failed: %s", type(err).__name__)

    def _apply_login_state(self, html: str) -> bool | None:
        state = detect_logged_in(html)
        if self.cookies.revoked:
            # Google deleted the login cookies: don't trust a stale page.
            state = False
        if state is False:
            if self.cookies_valid or not self.logged_out_detected:
                _LOGGER.warning("YouTube responded as logged out; cookies may have expired")
            self.cookies_valid = False
            self.logged_out_detected = True
        elif state is True:
            self.cookies_valid = True
            self.logged_out_detected = False
        return state

    def cookie_problem(self) -> str | None:
        if self.cookies.session() is None:
            return "missing"
        if self.cookies.revoked:
            return "revoked"
        if self.logged_out_detected:
            return "logged_out"
        return None

    def rotate_cookies(self, force: bool = False) -> bool | None:
        return self.cookies.rotate(force=force)

    def _get_best_thumbnail(self, video_id: str) -> str:
        if not video_id or video_id == "N/A":
            return ""
        cached = self._thumb_cache.get(video_id)
        if cached:
            return cached
        # Avoid extra HEAD requests per video to stay gentle on YouTube CDNs; hqdefault is always valid
        result = f"https://img.youtube.com/vi/{video_id}/hqdefault.jpg"
        if len(self._thumb_cache) >= 5000:
            self._thumb_cache.clear()
        self._thumb_cache[video_id] = result
        return result

    def _extract_lockup_info(self, lockup: dict) -> dict[str, Any] | None:
        try:
            video_id = lockup.get("contentId")
            if not video_id:
                return None

            metadata = lockup.get("metadata", {}).get("lockupMetadataViewModel", {})
            title = metadata.get("title", {}).get("content", "N/A")
            title = title.strip() if isinstance(title, str) and title.strip() else "N/A"

            channel = "N/A"
            metadata_rows = (
                metadata.get("metadata", {})
                .get("contentMetadataViewModel", {})
                .get("metadataRows", [])
            )
            if metadata_rows:
                parts = metadata_rows[0].get("metadataParts", [])
                if parts:
                    ch_text = parts[0].get("text", {}).get("content", "N/A")
                    if isinstance(ch_text, str) and ch_text.strip():
                        channel = ch_text.strip()

            duration = "N/A"
            thumbnail_vm = lockup.get("contentImage", {}).get("thumbnailViewModel", {})
            for overlay in thumbnail_vm.get("overlays", []):
                if "thumbnailOverlayBadgeViewModel" in overlay:
                    for badge in overlay["thumbnailOverlayBadgeViewModel"].get("thumbnailBadges", []):
                        if "thumbnailBadgeViewModel" in badge:
                            badge_data = badge["thumbnailBadgeViewModel"]
                            text = badge_data.get("text", "")
                            style = badge_data.get("badgeStyle", "")
                            if style == "THUMBNAIL_OVERLAY_BADGE_STYLE_LIVE" or text in ("라이브", "LIVE"):
                                duration = "LIVE"
                                break
                            if text and re.match(r"^\d{1,2}:\d{2}", text):
                                duration = text
                                break
                    if duration != "N/A":
                        break
                elif "thumbnailOverlayTimeStatusRenderer" in overlay:
                    text_obj = overlay["thumbnailOverlayTimeStatusRenderer"].get("text", {})
                    if "simpleText" in text_obj:
                        duration = text_obj["simpleText"]
                        break
                    if "accessibility" in text_obj:
                        duration = text_obj["accessibility"].get("accessibilityData", {}).get("label", "N/A")
                        break
                elif "thumbnailBottomOverlayViewModel" in overlay:
                    for badge in overlay["thumbnailBottomOverlayViewModel"].get("badges", []):
                        if "thumbnailBadgeViewModel" in badge:
                            duration = badge["thumbnailBadgeViewModel"].get("text", "N/A")
                            break
                    if duration != "N/A":
                        break

            if duration == "N/A":
                for row in metadata_rows:
                    for part in row.get("metadataParts", []):
                        text = part.get("text", {}).get("content", "")
                        if re.match(r"^\d{1,2}:\d{2}(:\d{2})?$", text):
                            duration = text
                            break
                    if duration != "N/A":
                        break

            return {
                "channel": channel,
                "title": title,
                "video_id": video_id,
                "duration": duration,
                "thumbnail": self._get_best_thumbnail(video_id),
                "url": f"https://www.youtube.com/watch?v={video_id}",
            }
        except (KeyError, TypeError, AttributeError):
            return None

    def _extract_video_renderer_info(self, vr: dict) -> dict[str, Any] | None:
        try:
            video_id = vr.get("videoId", "N/A")
            title = "N/A"
            if "title" in vr:
                td = vr["title"]
                if "runs" in td and td["runs"]:
                    title = td["runs"][0].get("text", "N/A")
                elif "simpleText" in td:
                    title = td["simpleText"]
                if isinstance(title, str):
                    title = title.strip() or "N/A"

            channel = "N/A"
            for key in ("longBylineText", "shortBylineText", "ownerText"):
                if key in vr:
                    byline = vr[key]
                    if "runs" in byline and byline["runs"]:
                        channel = byline["runs"][0].get("text", "N/A")
                        break
                    if "simpleText" in byline:
                        channel = byline["simpleText"]
                        break

            return {
                "channel": channel,
                "title": title,
                "video_id": video_id,
                "duration": vr.get("lengthText", {}).get("simpleText", "N/A"),
                "thumbnail": self._get_best_thumbnail(video_id),
                "url": f"https://www.youtube.com/watch?v={video_id}",
            }
        except (KeyError, TypeError, AttributeError):
            return None

    def _extract_shorts_info(self, shorts: dict) -> dict[str, Any] | None:
        try:
            entity_id = shorts.get("entityId", "")
            video_id = entity_id.split("-")[-1] if entity_id else None
            if not video_id or video_id == "item":
                video_id = (
                    shorts.get("onTap", {})
                    .get("innertubeCommand", {})
                    .get("reelWatchEndpoint", {})
                    .get("videoId")
                )
            if not video_id:
                return None
            title = (
                shorts.get("overlayMetadata", {})
                .get("primaryText", {})
                .get("content", "YouTube Shorts")
            )
            return {
                "channel": "YouTube Shorts",
                "title": title or "YouTube Shorts",
                "video_id": video_id,
                "duration": "Shorts",
                "thumbnail": self._get_best_thumbnail(video_id),
                "url": f"https://www.youtube.com/shorts/{video_id}",
            }
        except (KeyError, TypeError, AttributeError):
            return None

    def list_channels(self) -> list[dict[str, Any]]:
        now = time.time()
        if self._channels is not None and now - self._channels_at < CHANNEL_LIST_TTL:
            return self._channels
        try:
            resp = self._get("https://www.youtube.com/getAccountSwitcherEndpoint")
            if resp is None or resp.status_code != 200:
                return self._channels or []
            text = resp.text
            data = json.loads(text[text.index("{"):])
        except (requests.exceptions.RequestException, ValueError):
            return self._channels or []

        found: list[dict[str, Any]] = []

        def walk(node: Any) -> None:
            if isinstance(node, dict):
                item = node.get("accountItem")
                if isinstance(item, dict) and item.get("hasChannel", True):
                    page_id = None
                    tokens = (
                        item.get("serviceEndpoint", {})
                        .get("selectActiveIdentityEndpoint", {})
                        .get("supportedTokens", [])
                    )
                    for tok in tokens if isinstance(tokens, list) else []:
                        pid = (tok.get("pageIdToken") or {}).get("pageId") if isinstance(tok, dict) else None
                        if pid:
                            page_id = str(pid)
                    name = (item.get("accountName") or {}).get("simpleText") or "?"
                    found.append({"name": name, "page_id": page_id, "selected": bool(item.get("isSelected"))})
                for v in node.values():
                    walk(v)
            elif isinstance(node, list):
                for v in node:
                    walk(v)

        walk(data)
        unique: dict[Any, dict[str, Any]] = {}
        for ch in found:
            unique.setdefault(ch["page_id"], ch)
        channels = list(unique.values())
        if channels:
            self._channels, self._channels_at = channels, now
        return self._channels or []

    def _innertube_browse(self, browse_id: str, page_id: str | None) -> dict | None:
        with self.cookies.lock:
            session = self._get_session()
            if session is None:
                return None
            sapisid = next(
                (c.value for c in session.cookies if c.name in ("SAPISID", "__Secure-3PAPISID") and c.value),
                None,
            )
            if not sapisid:
                return None
            ts = int(time.time())
            digest = hashlib.sha1(f"{ts} {sapisid} https://www.youtube.com".encode()).hexdigest()
            context: dict[str, Any] = {
                "client": {
                    "clientName": "WEB",
                    "clientVersion": self._client_version,
                    "hl": "ko",
                    "gl": "KR",
                }
            }
            headers = {
                "Authorization": f"SAPISIDHASH {ts}_{digest}",
                "X-Origin": "https://www.youtube.com",
                "Origin": "https://www.youtube.com",
                "X-Goog-AuthUser": "0",
                "Accept": "*/*",
                "Sec-Fetch-Mode": "cors",
            }
            if page_id:
                context["user"] = {"onBehalfOfUser": page_id}
                headers["X-Goog-PageId"] = page_id
            try:
                resp = session.post(
                    INNERTUBE_BROWSE_URL,
                    json={"context": context, "browseId": browse_id},
                    headers=headers,
                    timeout=15,
                )
            except requests.exceptions.RequestException:
                return None
            finally:
                try:
                    self.cookies.save_if_changed()
                except Exception:
                    pass
        if resp.status_code == 429:
            self.rate_limited_until = time.time() + 300
            return None
        if resp.status_code != 200:
            return None
        try:
            data = resp.json()
        except ValueError:
            return None
        return data if isinstance(data, dict) else None

    def _multi_channels(self) -> list[dict[str, Any]]:
        if not self.scan_all_channels:
            return []
        channels = self.list_channels()
        return channels if len(channels) > 1 else []

    def _merge_all_channels_history(self, default_list: list[dict[str, Any]]) -> list[dict[str, Any]]:
        channels = self._multi_channels()
        by_channel: dict[str, list[dict[str, Any]]] = {}
        for ch in channels:
            data = self._innertube_browse("FEhistory", ch["page_id"])
            if data is not None:
                by_channel[ch["page_id"] or "main"] = self._parse_history_data(data)
            time.sleep(1.0)
        if not by_channel:
            self.history_by_channel = {"default": default_list}
            return default_list
        self.history_by_channel = by_channel
        merged: list[dict[str, Any]] = []
        seen: set[str] = set()
        lists = list(by_channel.values())
        for i in range(max(len(x) for x in lists)):
            for lst in lists:
                if i < len(lst) and lst[i].get("video_id") not in seen:
                    seen.add(lst[i].get("video_id"))
                    merged.append(lst[i])
        return merged

    def _merge_all_channels_subscriptions(self, default_list: list[dict[str, Any]]) -> list[dict[str, Any]]:
        channels = self._multi_channels()
        if not channels:
            self.subscription_channel_keys = ["default"]
            return default_list
        union: dict[str, dict[str, Any]] = {}
        for ch in channels:
            data = self._innertube_browse("FEchannels", ch["page_id"])
            time.sleep(1.0)
            if data is None:
                self.subscription_channel_keys = None
                return []
            for c in self._parse_channels_data(data):
                union.setdefault(c.get("channel_id") or c.get("channel_name"), c)
        self.subscription_channel_keys = sorted(ch["page_id"] or "main" for ch in channels)
        merged = list(union.values())
        merged.sort(key=lambda c: (c.get("channel_name") or ""))
        return merged

    def _parse_history_data(self, data: dict) -> list[dict[str, Any]]:
        all_paths: list[list] = []
        try:
            tabs = data["contents"]["twoColumnBrowseResultsRenderer"]["tabs"]
            for tab in tabs:
                if "tabRenderer" not in tab:
                    continue
                sections = tab["tabRenderer"].get("content", {}).get("sectionListRenderer", {}).get("contents", [])
                for section in sections:
                    if "itemSectionRenderer" in section:
                        contents = section["itemSectionRenderer"].get("contents", [])
                        if contents:
                            all_paths.append(contents)
        except (KeyError, TypeError):
            pass

        if not all_paths:
            return []

        lockups: list[dict[str, Any]] = []
        video_renderers: list[dict[str, Any]] = []
        shorts_list: list[dict[str, Any]] = []

        for path in all_paths:
            for item in path:
                if isinstance(item, dict) and "messageRenderer" in item:
                    break
            else:
                for item in path:
                    if len(lockups) + len(video_renderers) >= MAX_HISTORY_ITEMS:
                        break
                    if not isinstance(item, dict):
                        continue
                    if "lockupViewModel" in item:
                        lockup = item["lockupViewModel"]
                        if lockup.get("contentType") == "LOCKUP_CONTENT_TYPE_VIDEO":
                            v = self._extract_lockup_info(lockup)
                            if v:
                                lockups.append(v)
                    elif "videoRenderer" in item:
                        v = self._extract_video_renderer_info(item["videoRenderer"])
                        if v:
                            video_renderers.append(v)
                    elif "richItemRenderer" in item:
                        c = item["richItemRenderer"].get("content", {})
                        if "videoRenderer" in c:
                            v = self._extract_video_renderer_info(c["videoRenderer"])
                            if v:
                                video_renderers.append(v)
                    elif "reelShelfRenderer" in item:
                        for ri in item["reelShelfRenderer"].get("items", []):
                            if "shortsLockupViewModel" in ri:
                                v = self._extract_shorts_info(ri["shortsLockupViewModel"])
                                if v:
                                    shorts_list.append(v)
                                break

        return lockups + video_renderers + shorts_list

    def _parse_channels_data(self, data: dict) -> list[dict[str, Any]]:
        channel_list = None
        try:
            tabs = data["contents"]["twoColumnBrowseResultsRenderer"]["tabs"]
            for tab in tabs:
                if "tabRenderer" not in tab:
                    continue
                tab_content = tab["tabRenderer"].get("content", {})
                if "sectionListRenderer" not in tab_content:
                    continue
                for section in tab_content["sectionListRenderer"].get("contents", []):
                    if "itemSectionRenderer" not in section:
                        continue
                    for item in section["itemSectionRenderer"].get("contents", []):
                        if "shelfRenderer" in item:
                            sc = item["shelfRenderer"].get("content", {})
                            if "expandedShelfContentsRenderer" in sc:
                                channel_list = sc["expandedShelfContentsRenderer"].get("items", [])
                                break
                    if channel_list:
                        break
                if channel_list:
                    break
        except (KeyError, TypeError):
            pass

        if not channel_list:
            return []

        channels: list[dict[str, Any]] = []
        for item in channel_list:
            if "channelRenderer" not in item:
                continue
            ch = item["channelRenderer"]
            title = ch.get("title", {}).get("simpleText", "")
            if not isinstance(title, str) or not title.strip():
                continue
            title = title.strip()

            vct = ch.get("videoCountText", {})
            subscriber_count_text = vct.get("simpleText", "") if isinstance(vct, dict) else ""
            subscriber_count = _parse_subscriber_count(subscriber_count_text)

            sct = ch.get("subscriberCountText", {})
            handle = sct.get("simpleText", "") if isinstance(sct, dict) else ""

            thumb = ch.get("thumbnail", {}).get("thumbnails", [])
            thumbnail_url = ""
            if thumb:
                url = thumb[-1].get("url", "")
                if url and not url.startswith("http"):
                    url = "https:" + url
                thumbnail_url = url

            channel_url = ""
            try:
                base_url = ch.get("navigationEndpoint", {}).get("browseEndpoint", {}).get("canonicalBaseUrl", "")
                if base_url:
                    channel_url = "https://www.youtube.com" + unquote(base_url)
            except (TypeError, KeyError):
                pass

            runs = ch.get("descriptionSnippet", {}).get("runs", [])
            desc = runs[0].get("text", "") if runs and isinstance(runs[0], dict) else ""

            channels.append({
                "channel_name": title,
                "channel_id": ch.get("channelId", ""),
                "subscriber_count_text": subscriber_count_text,
                "subscriber_count": subscriber_count,
                "handle": handle,
                "thumbnail": thumbnail_url,
                "channel_url": channel_url,
                "description_snippet": desc,
            })

        def _sort_key(c: dict) -> tuple[int, str]:
            name = c.get("channel_name", "") or ""
            if not name:
                return (2, name)
            o = ord(name[0])
            if 0xAC00 <= o <= 0xD7A3 or 0x3130 <= o <= 0x318F or 0x1100 <= o <= 0x11FF:
                return (0, name)
            if (0x41 <= o <= 0x5A) or (0x61 <= o <= 0x7A):
                return (1, name.lower())
            return (2, name)

        channels.sort(key=_sort_key)
        return channels

    def fetch_history(self) -> list[dict[str, Any]]:
        if time.time() < self.rate_limited_until:
            return self.history_data
        try:
            response = self._get("https://www.youtube.com/feed/history")
            if response is None:
                self.history_data = []
                return []
            if response.status_code == 429:
                _LOGGER.warning("YouTube rate limit (429) on history; backing off for 5 minutes")
                self.rate_limited_until = time.time() + 300
                return self.history_data
            response.raise_for_status()
        except requests.exceptions.RequestException as err:
            _LOGGER.warning("YouTube history request error: %s", type(err).__name__)
            return self.history_data

        html = response.text
        if self._apply_login_state(html) is False:
            self.history_data = []
            return []

        match = re.search(r"var ytInitialData\s*=\s*({.*?});", html, re.DOTALL)
        if not match:
            match = re.search(r"ytInitialData\s*=\s*({.*?});", html, re.DOTALL)
        if not match:
            return self.history_data

        try:
            data = json.loads(match.group(1))
        except json.JSONDecodeError:
            return self.history_data

        cv = _CLIENT_VERSION_RE.search(html)
        if cv:
            self._client_version = cv.group(1)

        history_list = self._parse_history_data(data)
        history_list = self._merge_all_channels_history(history_list)
        self.history_data = history_list[:MAX_HISTORY_ITEMS]
        if history_list and not self.cookies_valid:
            self.cookies_valid = True
        return self.history_data

    def fetch_subscriptions(self) -> dict[str, Any] | None:
        if time.time() < self.rate_limited_until:
            return self.subscriptions_data
        try:
            response = self._get("https://www.youtube.com/feed/channels")
            if response is None:
                return self.subscriptions_data
            if response.status_code == 429:
                _LOGGER.warning("YouTube rate limit (429) on subscriptions; backing off")
                self.rate_limited_until = time.time() + 300
                return self.subscriptions_data
            response.raise_for_status()
        except requests.exceptions.RequestException as err:
            _LOGGER.warning("YouTube subscriptions request error: %s", type(err).__name__)
            return self.subscriptions_data

        html = response.text
        if self._apply_login_state(html) is False:
            return self.subscriptions_data

        match = re.search(r"var ytInitialData\s*=\s*({.*?});", html, re.DOTALL)
        if not match:
            match = re.search(r"ytInitialData\s*=\s*({.*?});", html, re.DOTALL)
        if not match:
            return self.subscriptions_data

        try:
            data = json.loads(match.group(1))
        except json.JSONDecodeError:
            return self.subscriptions_data

        channels = self._parse_channels_data(data)
        channels = self._merge_all_channels_subscriptions(channels)
        if not channels:
            if self.subscription_channel_keys is None:
                return self.subscriptions_data
            self.subscriptions_data = {"total_count": 0, "channels": []}
            return self.subscriptions_data

        self.subscriptions_data = {"total_count": len(channels), "channels": channels}
        if channels and not self.cookies_valid:
            self.cookies_valid = True
        return self.subscriptions_data

    def fetch_recommended(self) -> list[dict[str, Any]] | None:
        if time.time() < self.rate_limited_until:
            return self.recommended_data or []
        try:
            response = self._get("https://www.youtube.com")
            if response is None:
                return self.recommended_data
            if response.status_code == 429:
                _LOGGER.warning("YouTube rate limit (429) on recommended; backing off")
                self.rate_limited_until = time.time() + 300
                return self.recommended_data or []
            response.raise_for_status()
        except requests.exceptions.RequestException as err:
            _LOGGER.warning("YouTube recommended request error: %s", type(err).__name__)
            return self.recommended_data

        html = response.text
        if self._apply_login_state(html) is False:
            self.recommended_data = []
            return []

        match = re.search(r"var ytInitialData\s*=\s*({.*?});", html, re.DOTALL)
        if not match:
            match = re.search(r"ytInitialData\s*=\s*({.*?});\s*(?:var |$)", html, re.DOTALL)
        if not match:
            self.recommended_data = []
            return []

        try:
            data = json.loads(match.group(1))
        except json.JSONDecodeError:
            self.recommended_data = []
            return []

        videos = self._parse_recommended_from_data(data)
        self.recommended_data = videos[:MAX_RECOMMENDED_ITEMS]
        if videos and not self.cookies_valid:
            self.cookies_valid = True
        return self.recommended_data

    def _parse_recommended_from_data(self, data: dict) -> list[dict[str, Any]]:
        videos: list[dict[str, Any]] = []
        try:
            tabs = data.get("contents", {}).get("twoColumnBrowseResultsRenderer", {}).get("tabs", [])
            for tab in tabs:
                items = tab.get("tabRenderer", {}).get("content", {}).get("richGridRenderer", {}).get("contents", [])
                for item in items:
                    v = self._extract_video_from_grid_item(item)
                    if v:
                        videos.append(v)
                        if len(videos) >= MAX_RECOMMENDED_ITEMS:
                            return videos
                if videos:
                    break
        except (KeyError, TypeError, AttributeError):
            pass

        if len(videos) < MAX_RECOMMENDED_ITEMS:
            try:
                sections = data.get("contents", {}).get("sectionListRenderer", {}).get("contents", [])
                for section in sections:
                    for item in section.get("itemSectionRenderer", {}).get("contents", []):
                        v = self._extract_video_from_grid_item(item)
                        if v:
                            videos.append(v)
                            if len(videos) >= MAX_RECOMMENDED_ITEMS:
                                return videos
            except (KeyError, TypeError, AttributeError):
                pass

        if len(videos) < MAX_RECOMMENDED_ITEMS:
            found = self._find_videos_in_dict(data, max_count=MAX_RECOMMENDED_ITEMS)
            if found:
                return found
        return videos

    def _extract_video_from_grid_item(self, item: dict) -> dict[str, Any] | None:
        content = item.get("richItemRenderer", {}).get("content", item)
        if "lockupViewModel" in content:
            lockup = content["lockupViewModel"]
            if lockup.get("contentType") == "LOCKUP_CONTENT_TYPE_VIDEO":
                return self._extract_lockup_info(lockup)
        if "videoRenderer" in content:
            return self._extract_video_renderer_info(content["videoRenderer"])
        return None

    def _find_videos_in_dict(self, obj: Any, max_count: int = 3, max_depth: int = 8) -> list[dict[str, Any]]:
        videos: list[dict[str, Any]] = []

        def _collect(node: Any, depth: int) -> None:
            if len(videos) >= max_count or depth > max_depth:
                return
            if isinstance(node, dict):
                if "lockupViewModel" in node:
                    lockup = node["lockupViewModel"]
                    if lockup.get("contentType") == "LOCKUP_CONTENT_TYPE_VIDEO":
                        v = self._extract_lockup_info(lockup)
                        if v:
                            videos.append(v)
                    return
                if "videoRenderer" in node:
                    v = self._extract_video_renderer_info(node["videoRenderer"])
                    if v:
                        videos.append(v)
                    return
                for k, v in node.items():
                    if k in ("continuationItemRenderer", "adSlotRenderer"):
                        continue
                    _collect(v, depth + 1)
            elif isinstance(node, list):
                for x in node:
                    _collect(x, depth + 1)
                    if len(videos) >= max_count:
                        return

        _collect(obj, 0)
        return videos
