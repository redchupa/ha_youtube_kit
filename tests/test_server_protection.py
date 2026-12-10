"""Guards for YouTube server-protection logic. Do not delete or weaken (AGENTS.md)."""
from __future__ import annotations

import ast
import importlib.util
from pathlib import Path
import time
from unittest import mock

import requests

COMP = Path(__file__).resolve().parent.parent / "custom_components" / "ha_youtube_kit"


def _consts(name: str) -> dict:
    out = {}
    for node in ast.parse((COMP / name).read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    out[t.id] = node.value.value
    return out


spec = importlib.util.spec_from_file_location("hyk_pacing", COMP / "pacing.py")
pacing = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pacing)


def test_floor_constants() -> None:
    c = _consts("const.py")
    assert pacing.MIN_INTERVAL >= 1.0
    assert c["MIN_SCAN_INTERVAL"] >= 60
    assert c["MIN_SCAN_INTERVAL_RECOMMENDED"] >= 600
    assert c["REFRESH_COOLDOWN_SEC"] >= 600


def test_interval_cannot_go_below_floor() -> None:
    for value in (0, -1, 0.2, float("nan"), None, "fast"):
        s = pacing.PacedSession(min_interval=value)
        assert s.min_interval >= 1.0
        s.min_interval = value
        assert s.min_interval >= 1.0
        s.close()


def test_requests_are_spaced() -> None:
    s = pacing.PacedSession()
    with mock.patch.object(requests.Session, "request", return_value="ok"):
        s.get("https://example.invalid/a")
        start = time.monotonic()
        s.get("https://example.invalid/b")
    assert time.monotonic() - start >= 0.95
    s.close()


def test_cookie_session_is_paced_and_floors_applied() -> None:
    src = (COMP / "cookie_manager.py").read_text(encoding="utf-8")
    assert "session = PacedSession()" in src
    for node in ast.walk(ast.parse(src)):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "Session" and getattr(node.func.value, "id", "") == "requests"):
            raise AssertionError("cookie_manager.py must not create a plain requests.Session")
    coord = (COMP / "coordinator.py").read_text(encoding="utf-8")
    assert "max(MIN_SCAN_INTERVAL_RECOMMENDED" in coord
    assert "max(MIN_SCAN_INTERVAL" in coord


def test_provenance() -> None:
    assert pacing.PROVENANCE.startswith("rk-")
