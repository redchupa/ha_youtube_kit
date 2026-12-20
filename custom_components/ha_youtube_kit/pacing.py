"""Server-protection pacing for every outgoing request to YouTube.

# ─────────────────────────────────────────────────────────────────────────────
# SERVER-PROTECTION LOGIC — please be kind to YouTube and keep it.
# Every request sent through PacedSession waits at least MIN_INTERVAL seconds
# after the previous one. The floor cannot be lowered at runtime. If you copy
# the request code, please take this module with it rather than a plain
# requests.Session. This is a request from the author, not a license term:
# the code is AGPL-3.0 (see LICENSE).
# Provenance marker (used to identify copies): rk-b481d4c7-redchupa
# ─────────────────────────────────────────────────────────────────────────────
"""
from __future__ import annotations

import math
import threading
import time

import requests

PROVENANCE = "rk-b481d4c7-redchupa"
MIN_INTERVAL = 1.0


def _floor(value, minimum: float) -> float:
    try:
        value = float(value)
    except (TypeError, ValueError):
        return minimum
    return value if math.isfinite(value) and value >= minimum else minimum


class PacedSession(requests.Session):
    """A requests session that spaces every request by at least MIN_INTERVAL seconds."""

    def __init__(self, min_interval: float = MIN_INTERVAL):
        super().__init__()
        self._pace_lock = threading.Lock()
        self._next_request = 0.0
        self.min_interval = min_interval

    @property
    def min_interval(self) -> float:
        return self._min_interval

    @min_interval.setter
    def min_interval(self, value: float) -> None:
        self._min_interval = _floor(value, MIN_INTERVAL)

    def request(self, method, url, *args, **kwargs):
        with self._pace_lock:
            delay = self._next_request - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            self._next_request = time.monotonic() + self._min_interval
        return super().request(method, url, *args, **kwargs)
