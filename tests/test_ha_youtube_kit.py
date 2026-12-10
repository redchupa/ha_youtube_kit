"""Unit tests for YouTube Watch Kit (ha_youtube_kit)."""
from __future__ import annotations

import ast
import importlib.util
import json
import re
import sys

import pytest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COMP_DIR = ROOT / "custom_components" / "ha_youtube_kit"

EXPECTED_TRANSLATIONS = [
    "de.json",
    "en.json",
    "es.json",
    "fr.json",
    "it.json",
    "ja.json",
    "ko.json",
    "nl.json",
    "pt.json",
    "zh-Hans.json",
]


def _load_mod(name: str, filename: str):
    # Package stub so relative imports inside the module (e.g. ``.pacing``) resolve.
    pkg = name.rpartition(".")[0]
    if pkg and pkg not in sys.modules:
        import types

        stub = types.ModuleType(pkg)
        stub.__path__ = [str(COMP_DIR)]
        sys.modules[pkg] = stub
    spec = importlib.util.spec_from_file_location(name, COMP_DIR / filename)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_manifest_hassfest_order_and_metadata() -> None:
    manifest = json.loads((COMP_DIR / "manifest.json").read_text(encoding="utf-8"))
    keys = list(manifest.keys())
    assert keys[:2] == ["domain", "name"]
    assert keys[2:] == sorted(keys[2:])
    assert manifest["domain"] == "ha_youtube_kit"
    assert manifest["name"] == "YouTube Watch Kit"
    assert manifest["config_flow"] is True
    for dep in ("frontend", "http", "panel_custom", "webhook", "websocket_api"):
        assert dep in manifest["dependencies"]


def test_translations_10_languages_parity() -> None:
    strings = json.loads((COMP_DIR / "strings.json").read_text(encoding="utf-8"))
    tdir = COMP_DIR / "translations"
    assert sorted(p.name for p in tdir.glob("*.json")) == EXPECTED_TRANSLATIONS
    en = json.loads((tdir / "en.json").read_text(encoding="utf-8"))
    assert strings == en
    for fname in EXPECTED_TRANSLATIONS:
        d = json.loads((tdir / fname).read_text(encoding="utf-8"))
        assert set(d.keys()) == set(en.keys()), fname


def test_security_config_flow_reauth_and_no_pii() -> None:
    cf = (COMP_DIR / "config_flow.py").read_text(encoding="utf-8")
    # cookies.txt needs a multi-line field (a password input drops line breaks)
    assert "multiline=True" in cf
    assert "async_step_reauth" in cf
    assert "default=current_cookies" not in cf
    diag = (COMP_DIR / "diagnostics.py").read_text(encoding="utf-8")
    assert "async_redact_data" in diag
    # Verify no private IPs or real credentials in repo files
    for p in list(COMP_DIR.glob("*.py")) + [ROOT / "README.md", ROOT / "README.en.md"]:
        txt = p.read_text(encoding="utf-8")
        assert not re.search(r"\b192\.168\.\d+\.\d+\b", txt), f"Private IP leaked in {p}"


def test_all_python_modules_compile() -> None:
    for py_file in COMP_DIR.glob("*.py"):
        ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))


def test_brand_assets_rgba() -> None:
    from PIL import Image

    for fname, size in [("icon.png", (256, 256)), ("icon@2x.png", (512, 512))]:
        with Image.open(COMP_DIR / "brand" / fname) as im:
            assert im.size == size and im.mode == "RGBA"
    with Image.open(COMP_DIR / "brand" / "logo.png") as im:
        assert im.height == 256 and im.mode == "RGBA"


def test_cookie_manager_parse_and_filter(tmp_path: Path) -> None:
    cm_mod = _load_mod("ha_youtube_kit.cookie_manager", "cookie_manager.py")
    valid_txt = (
        "# Netscape HTTP Cookie File\n"
        ".youtube.com\tTRUE\t/\tTRUE\t1999999999\tSID\tfake_sid_value\n"
        ".example.com\tTRUE\t/\tTRUE\t1999999999\tTRACK\tignored\n"
    )
    jar = cm_mod.parse_cookie_text(valid_txt)
    domains = {c.domain for c in jar}
    assert ".youtube.com" in domains
    assert ".example.com" not in domains

    mgr = cm_mod.CookieManager(str(tmp_path / "cookies.txt"))
    count = mgr.replace_from_text(valid_txt)
    assert count == 1
    assert mgr.has_auth_cookies() is True


def test_storage_history_import_and_mass_drop_guard(tmp_path: Path) -> None:
    # Prepare package namespace for relative import
    pkg = type(sys)("ha_youtube_kit")
    pkg.__path__ = [str(COMP_DIR)]
    sys.modules["ha_youtube_kit"] = pkg
    _load_mod("ha_youtube_kit.cookie_manager", "cookie_manager.py")
    _load_mod("ha_youtube_kit.fetcher", "fetcher.py")
    st_mod = _load_mod("ha_youtube_kit.storage", "storage.py")

    store = st_mod.WatchHistoryStore(
        str(tmp_path / "history.json"), str(tmp_path / "subs.json")
    )
    now = datetime(2026, 11, 30, 12, 0, 0)
    assert store.add_video(
        {"video_id": "abc12345678", "title": "Test Video", "channel": "Chan", "duration": "10:00"},
        now,
    ) is True
    # Duplicate rejected
    assert store.add_video(
        {"video_id": "abc12345678", "title": "Test Video", "channel": "Chan", "duration": "10:00"},
        now,
    ) is False
    # Shorts ignored
    assert store.add_video(
        {"video_id": "sh123456789", "title": "Short", "channel": "YouTube Shorts", "duration": "Shorts"},
        now,
    ) is False

    # Import legacy yt_history.json
    imp = store.import_history_dict(
        {
            "2026-11-29": [
                {"video_id": "abc12345678", "title": "Dup", "channel": "Chan"},
                {"video_id": "xyz98765432", "title": "Imported", "channel": "Chan2"},
            ]
        }
    )
    assert imp == {"added": 1, "skipped": 1}

    # Subscription mass-drop protection (30 -> 5 must NOT record 25 removals immediately)
    ch30 = [{"channel_name": f"Ch{i}"} for i in range(30)]
    store.update_subscriptions(ch30, ["default"], now)
    ch5 = [{"channel_name": f"Ch{i}"} for i in range(5)]
    changes = store.update_subscriptions(ch5, ["default"], now)
    assert changes == {}


def test_cookie_parser_accepts_real_world_exports(tmp_path: Path) -> None:
    cm_mod = _load_mod("ha_youtube_kit.cookie_manager", "cookie_manager.py")
    # Mixed export: CRLF, BOM, flag/dot mismatch, float expiry, #HttpOnly_,
    # empty value, malformed unrelated domain lines, a space-separated line.
    txt = (
        "﻿# Netscape HTTP Cookie File\r\n"
        "# This is a generated file! Do not edit.\r\n\r\n"
        "www.youtube.com\tTRUE\t/\tTRUE\t1999999999.5\tPREF\tf6=40000000\r\n"
        "#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t1999999999\t__Secure-1PSID\tabc.def\r\n"
        ".youtube.com\tTRUE\t/\tFALSE\t0\tEMPTY\t\r\n"
        ".google.com TRUE / TRUE 1999999999 SID sid value with spaces\r\n"
        "broken.example.org\tonly-three\tfields\r\n"
        ".example.com\tTRUE\t/\tTRUE\t1999999999\tTRACK\tignored\r\n"
    )
    jar = cm_mod.parse_cookie_text(txt)
    names = {c.name for c in jar}
    assert {"PREF", "__Secure-1PSID", "EMPTY", "SID"} <= names
    assert "TRACK" not in names
    sid = next(c for c in jar if c.name == "SID")
    assert sid.value == "sid value with spaces"

    mgr = cm_mod.CookieManager(str(tmp_path / "cookies.txt"))
    assert mgr.replace_from_text(txt) == len(jar)
    assert mgr.has_auth_cookies() is True  # file written and reloaded by MozillaCookieJar


def test_cookie_parser_accepts_json_export() -> None:
    import json

    cm_mod = _load_mod("ha_youtube_kit.cookie_manager", "cookie_manager.py")
    data = [
        {"domain": ".youtube.com", "hostOnly": False, "name": "LOGIN_INFO", "value": "x",
         "path": "/", "secure": True, "httpOnly": True, "expirationDate": 1999999999.25},
        {"domain": "youtube.com", "hostOnly": False, "name": "VISITOR_INFO1_LIVE", "value": "y",
         "path": "/", "secure": True, "session": True},
        {"domain": ".example.com", "name": "X", "value": "z"},
    ]
    jar = cm_mod.parse_cookie_text(json.dumps(data))
    assert {c.name for c in jar} == {"LOGIN_INFO", "VISITOR_INFO1_LIVE"}
    assert all(c.domain.startswith(".") for c in jar)


def test_cookie_parser_errors_are_specific() -> None:
    cm_mod = _load_mod("ha_youtube_kit.cookie_manager", "cookie_manager.py")
    with pytest.raises(cm_mod.CookieFileError, match="no login cookies"):
        cm_mod.parse_cookie_text(".youtube.com\tTRUE\t/\tTRUE\t1999999999\tPREF\tx\n")
    with pytest.raises(cm_mod.CookieFileError, match="No youtube.com"):
        cm_mod.parse_cookie_text(".example.com\tTRUE\t/\tTRUE\t1\tA\tb\n")


def test_cookie_parser_explains_lost_line_breaks() -> None:
    cm_mod = _load_mod("ha_youtube_kit.cookie_manager", "cookie_manager.py")
    line = ".youtube.com\tTRUE\t/\tTRUE\t1999999999\tSID\tredacted"
    with pytest.raises(cm_mod.CookieFileError, match="line breaks"):
        cm_mod.parse_cookie_text("# Netscape HTTP Cookie File" + line + line + line)


def test_rotation_time_survives_restart(tmp_path: Path) -> None:
    cm_mod = _load_mod("ha_youtube_kit.cookie_manager", "cookie_manager.py")
    txt = ".youtube.com\tTRUE\t/\tTRUE\t1999999999\tSID\tredacted\n"
    path = str(tmp_path / "cookies.txt")
    mgr = cm_mod.CookieManager(path)
    mgr.replace_from_text(txt)
    mgr._write_rotate_stamp(1_700_000_000)
    restarted = cm_mod.CookieManager(path)
    assert restarted.session() is not None
    assert restarted.last_rotate_at == 1_700_000_000


def test_server_deleted_login_cookies_mark_session_revoked(tmp_path: Path) -> None:
    cm_mod = _load_mod("ha_youtube_kit.cookie_manager", "cookie_manager.py")
    txt = (
        ".youtube.com\tTRUE\t/\tTRUE\t1999999999\tSID\tredacted\n"
        ".youtube.com\tTRUE\t/\tTRUE\t1999999999\tPREF\tx\n"
    )
    path = tmp_path / "cookies.txt"
    mgr = cm_mod.CookieManager(str(path))
    mgr.replace_from_text(txt)
    assert mgr.session() is not None
    before = path.read_text()
    # Google answers with Set-Cookie deleting SID (server-side sign-out).
    mgr._jar.clear(".youtube.com", "/", "SID")
    assert mgr.save_if_changed() is False
    assert mgr.revoked and "SID" in mgr.revoked_names
    assert mgr.status()["revoked_at"]
    # The deleted cookie is not silently put back, the file keeps the last
    # good copy, and rotating a dead session is skipped.
    assert all(c.name != "SID" for c in mgr._jar)
    assert path.read_text() == before
    assert mgr.rotate(force=True) is None
    # Uploading fresh cookies clears the state.
    mgr.replace_from_text(txt.replace("redacted", "fresh"))
    assert mgr.session() is not None
    assert not mgr.revoked
