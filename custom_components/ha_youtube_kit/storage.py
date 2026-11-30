"""Atomic persistent JSON storage for YouTube watch history & subscription changes."""
from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import time
from collections import defaultdict
from datetime import datetime
from typing import Any

from .fetcher import is_shorts

_LOGGER = logging.getLogger(__name__)

MASS_DROP_MIN = 20
MASS_DROP_RATIO = 0.5
MASS_DROP_CONFIRM_SEC = 24 * 3600


def _atomic_write_json(path: str, payload: Any) -> None:
    directory = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".yt_store_", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


class WatchHistoryStore:
    """Thread-safe atomic watch history & subscription change store."""

    def __init__(self, history_path: str, subs_path: str) -> None:
        self.history_path = history_path
        self.subs_path = subs_path
        self._lock = threading.RLock()
        self._history: dict[str, list[dict[str, Any]]] | None = None
        self._subs: dict[str, Any] | None = None

    # ------------------------------------------------------------------
    # Watch History
    # ------------------------------------------------------------------

    def load_history(self) -> dict[str, list[dict[str, Any]]]:
        with self._lock:
            if self._history is not None:
                return self._history
            if not os.path.exists(self.history_path):
                self._history = {}
                return self._history
            try:
                with open(self.history_path, encoding="utf-8") as handle:
                    data = json.load(handle)
                self._history = data if isinstance(data, dict) else {}
            except (json.JSONDecodeError, OSError):
                self._history = {}
            return self._history

    def save_history(self, history: dict[str, list[dict[str, Any]]]) -> None:
        with self._lock:
            self._history = history
            _atomic_write_json(self.history_path, history)

    def has_video_id(self, video_id: str) -> bool:
        history = self.load_history()
        for entries in history.values():
            for e in entries:
                if e.get("video_id") == video_id:
                    return True
        return False

    def add_video(self, video: dict[str, Any], timestamp: datetime) -> bool:
        """Record a non-Shorts video if not already stored."""
        if is_shorts(video):
            return False
        vid = video.get("video_id")
        if not vid or vid == "N/A":
            return False
        with self._lock:
            history = self.load_history()
            if self.has_video_id(vid):
                return False
            date_str = timestamp.strftime("%Y-%m-%d")
            entry = {
                "video_id": str(vid)[:32],
                "title": str(video.get("title") or "N/A")[:300],
                "channel": str(video.get("channel") or "N/A")[:200],
                "thumbnail": str(video.get("thumbnail") or "")[:300],
                "url": str(video.get("url") or f"https://www.youtube.com/watch?v={vid}")[:300],
                "duration": str(video.get("duration") or "N/A")[:32],
                "timestamp": timestamp.isoformat(),
            }
            history.setdefault(date_str, []).insert(0, entry)
            self.save_history(history)
            return True

    def import_history_dict(self, imported: dict[str, Any]) -> dict[str, int]:
        """Merge exported add-on yt_history.json into local store without duplicates."""
        if not isinstance(imported, dict):
            raise ValueError("History JSON must be an object mapping YYYY-MM-DD to entry lists.")
        added = 0
        skipped = 0
        with self._lock:
            history = self.load_history()
            existing_ids = {
                e.get("video_id")
                for entries in history.values()
                for e in entries
                if isinstance(e, dict) and e.get("video_id")
            }
            for date_str, entries in imported.items():
                if not isinstance(date_str, str) or len(date_str) != 10 or not isinstance(entries, list):
                    continue
                target_list = history.setdefault(date_str, [])
                for raw in entries:
                    if not isinstance(raw, dict) or is_shorts(raw):
                        skipped += 1
                        continue
                    vid = str(raw.get("video_id") or "").strip()
                    if not vid or vid == "N/A" or vid in existing_ids:
                        skipped += 1
                        continue
                    existing_ids.add(vid)
                    target_list.append({
                        "video_id": vid[:32],
                        "title": str(raw.get("title") or "N/A")[:300],
                        "channel": str(raw.get("channel") or "N/A")[:200],
                        "thumbnail": str(raw.get("thumbnail") or f"https://img.youtube.com/vi/{vid}/hqdefault.jpg")[:300],
                        "url": str(raw.get("url") or f"https://www.youtube.com/watch?v={vid}")[:300],
                        "duration": str(raw.get("duration") or "N/A")[:32],
                        "timestamp": str(raw.get("timestamp") or f"{date_str}T00:00:00"),
                    })
                    added += 1
            if added:
                self.save_history(history)
        return {"added": added, "skipped": skipped}

    def filtered_history(self) -> dict[str, list[dict[str, Any]]]:
        history = self.load_history()
        out: dict[str, list[dict[str, Any]]] = {}
        for date_str, entries in history.items():
            clean = [e for e in entries if isinstance(e, dict) and not is_shorts(e)]
            if clean:
                out[date_str] = clean
        return out

    def get_monthly_stats(self) -> dict[str, int]:
        monthly: dict[str, int] = defaultdict(int)
        for date_str, entries in self.filtered_history().items():
            if len(date_str) >= 7:
                monthly[date_str[:7]] += len(entries)
        return dict(sorted(monthly.items(), reverse=True))

    def get_monthly_breakdown(self) -> dict[str, dict[str, int]]:
        monthly: dict[str, dict[str, int]] = {}
        for date_str, entries in self.filtered_history().items():
            if len(date_str) < 7:
                continue
            month = date_str[:7]
            bucket = monthly.setdefault(month, {"videos": 0, "shorts": 0})
            for e in entries:
                if is_shorts(e):
                    bucket["shorts"] += 1
                else:
                    bucket["videos"] += 1
        return dict(sorted(monthly.items(), reverse=True))

    # ------------------------------------------------------------------
    # Subscriptions Tracking (with mass-drop protection)
    # ------------------------------------------------------------------

    def load_subs(self) -> dict[str, Any]:
        with self._lock:
            if self._subs is not None:
                return self._subs
            if not os.path.exists(self.subs_path):
                self._subs = {"last_snapshot": None, "monthly_changes": {}}
                return self._subs
            try:
                with open(self.subs_path, encoding="utf-8") as handle:
                    data = json.load(handle)
                self._subs = data if isinstance(data, dict) else {"last_snapshot": None, "monthly_changes": {}}
            except (json.JSONDecodeError, OSError):
                self._subs = {"last_snapshot": None, "monthly_changes": {}}
            return self._subs

    def save_subs(self, store: dict[str, Any]) -> None:
        with self._lock:
            self._subs = store
            _atomic_write_json(self.subs_path, store)

    def update_subscriptions(
        self,
        current_channels: list[dict[str, Any]],
        channel_keys: list[str] | None,
        now_dt: datetime,
    ) -> dict[str, dict[str, list[str]]]:
        with self._lock:
            store = self.load_subs()
            current_names = {
                c.get("channel_name", "").strip()
                for c in current_channels
                if c.get("channel_name")
            }
            last = store.get("last_snapshot")
            monthly = store.get("monthly_changes", {})
            prev_keys = store.get("channel_keys", ["default"])

            if channel_keys is not None and channel_keys != prev_keys:
                store["channel_keys"] = channel_keys
                store.pop("pending_drop", None)
                store["last_snapshot"] = {
                    "date": now_dt.strftime("%Y-%m-%d"),
                    "channels": sorted(current_names),
                }
                self.save_subs(store)
                return dict(sorted(monthly.items(), reverse=True))

            if last and last.get("channels"):
                prev_names = set(last.get("channels", []))
                added = current_names - prev_names
                removed = prev_names - current_names

                if len(removed) >= MASS_DROP_MIN and len(removed) >= len(prev_names) * MASS_DROP_RATIO:
                    sig = "\n".join(sorted(current_names))
                    now_ts = time.time()
                    pending = store.get("pending_drop")
                    if not isinstance(pending, dict) or pending.get("signature") != sig:
                        store["pending_drop"] = {"signature": sig, "first_seen": now_ts}
                    elif now_ts - float(pending.get("first_seen", now_ts)) >= MASS_DROP_CONFIRM_SEC:
                        store.pop("pending_drop", None)
                        store["last_snapshot"] = {
                            "date": now_dt.strftime("%Y-%m-%d"),
                            "channels": sorted(current_names),
                        }
                    self.save_subs(store)
                    return dict(sorted(monthly.items(), reverse=True))

                store.pop("pending_drop", None)
                if added or removed:
                    month = now_dt.strftime("%Y-%m")
                    entry = monthly.setdefault(month, {"added": [], "removed": []})
                    entry["added"] = sorted(set(entry["added"]) | added)
                    entry["removed"] = sorted(set(entry["removed"]) | removed)
                    store["monthly_changes"] = dict(sorted(monthly.items(), reverse=True))

            store["last_snapshot"] = {
                "date": now_dt.strftime("%Y-%m-%d"),
                "channels": sorted(current_names),
            }
            self.save_subs(store)
            return dict(sorted(store.get("monthly_changes", {}).items(), reverse=True))

    def get_monthly_subscription_changes(self) -> dict[str, dict[str, list[str]]]:
        store = self.load_subs()
        return dict(sorted(store.get("monthly_changes", {}).items(), reverse=True))
