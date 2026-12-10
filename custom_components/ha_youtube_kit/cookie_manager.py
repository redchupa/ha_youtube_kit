"""
YouTube cookie lifecycle manager: persistent session, atomic 0600 storage, and RotateCookies refresh.
Never logs raw cookie values.
"""
from __future__ import annotations

import copy
import json
import logging
import os
import tempfile
import threading
import time
from http.cookiejar import Cookie, MozillaCookieJar
from typing import Any

import requests

from .pacing import PacedSession  # server protection — do not remove (AGENTS.md)

_LOGGER = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
PAGE_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-us,en;q=0.5",
    "Sec-Fetch-Mode": "navigate",
}
NETSCAPE_HEADER = "# Netscape HTTP Cookie File\n"

ROTATE_PAGE_URL = (
    "https://accounts.youtube.com/RotateCookiesPage?origin=https://www.youtube.com&yt_pid=1"
)
ROTATE_URL = "https://accounts.youtube.com/RotateCookies"
ROTATE_BODY = '[000,"-0000000000000000000"]'
ROTATE_MIN_GAP_SEC = 60

AUTH_COOKIE_NAMES = ("SID", "__Secure-1PSID", "__Secure-3PSID", "SAPISID", "LOGIN_INFO")
ALLOWED_DOMAIN_SUFFIXES = ("youtube.com", "google.com")
# Below Home Assistant's 4 MiB WebSocket message limit.
MAX_UPLOAD_BYTES = 3_000_000


class CookieFileError(ValueError):
    """Raised when uploaded/pasted cookie text is invalid or unusable."""


def _domain_ok(domain: str) -> bool:
    d = (domain or "").lstrip(".").lower()
    return any(d == s or d.endswith("." + s) for s in ALLOWED_DOMAIN_SUFFIXES)


def _snapshot(jar: MozillaCookieJar) -> frozenset[tuple[str, str, str, str | None]]:
    return frozenset((c.domain, c.path, c.name, c.value) for c in jar)


def _make_cookie(
    domain: str,
    path: str,
    secure: bool,
    expires: Any,
    name: str,
    value: str,
    http_only: bool = False,
) -> Cookie:
    domain = domain.strip()
    initial_dot = domain.startswith(".")
    try:
        exp = int(float(expires)) if expires not in (None, "", "0", 0) else None
    except (TypeError, ValueError):
        exp = None
    if exp is not None and exp <= 0:
        exp = None
    rest = {"HttpOnly": ""} if http_only else {}
    return Cookie(
        0, name, value, None, False,
        domain, initial_dot, initial_dot,
        path or "/", False,
        bool(secure), exp, exp is None,
        None, None, rest,
    )


def _split_netscape_line(line: str) -> list[str] | None:
    parts = line.split("\t")
    if len(parts) == 7:
        return parts
    if len(parts) > 7:
        # Extra trailing columns (some exporters) or tabs inside the value.
        return parts[:6] + ["\t".join(parts[6:]).rstrip("\t")]
    # Tabs turned into spaces by copy & paste.
    parts = line.split(None, 6)
    if len(parts) == 7:
        return parts
    if len(parts) == 6:
        # Cookie with an empty value.
        return parts + [""]
    return None


def _parse_netscape(text: str) -> tuple[list[Cookie], int]:
    cookies: list[Cookie] = []
    bad = 0
    for raw in text.split("\n"):
        line = raw.strip("\r")
        http_only = False
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_"):]
            http_only = True
        elif not line.strip() or line.lstrip().startswith(("#", "$")):
            continue
        parts = _split_netscape_line(line.strip())
        if parts is None:
            first = line.strip().split(None, 1)[0] if line.strip() else ""
            if _domain_ok(first):
                bad += 1
            continue
        domain, _flag, path, secure, expires, name, value = parts
        if not _domain_ok(domain):
            continue
        if not name:
            bad += 1
            continue
        cookies.append(
            _make_cookie(
                domain, path, secure.strip().upper() == "TRUE", expires.strip(),
                name.strip(), value.strip(), http_only,
            )
        )
    return cookies, bad


def _parse_json(text: str) -> tuple[list[Cookie], int]:
    try:
        data = json.loads(text)
    except ValueError as err:
        raise CookieFileError(
            "Cookie JSON could not be parsed. Export cookies.txt (Netscape) "
            "or JSON from a cookie extension."
        ) from err
    if isinstance(data, dict):
        data = data.get("cookies", [])
    if not isinstance(data, list):
        raise CookieFileError("Cookie JSON must be a list of cookies.")
    cookies: list[Cookie] = []
    bad = 0
    for item in data:
        if not isinstance(item, dict):
            bad += 1
            continue
        domain = str(item.get("domain") or item.get("host") or "")
        name = str(item.get("name") or "")
        if not _domain_ok(domain):
            continue
        if not name:
            bad += 1
            continue
        if item.get("hostOnly") is False and not domain.startswith("."):
            domain = "." + domain
        expires = item.get("expirationDate", item.get("expires", item.get("expiry")))
        if item.get("session") is True:
            expires = None
        cookies.append(
            _make_cookie(
                domain, str(item.get("path") or "/"), bool(item.get("secure")),
                expires, name, str(item.get("value") or ""), bool(item.get("httpOnly")),
            )
        )
    return cookies, bad


def parse_cookie_text(text: str) -> MozillaCookieJar:
    """Validate cookies.txt (Netscape) or cookie JSON and return a filtered jar.

    Only youtube.com / google.com cookies are kept; lines for other domains are
    ignored even if they are malformed, so "export all cookies" files work.
    """
    if not isinstance(text, str) or not text.strip():
        raise CookieFileError("Cookie content is empty.")
    size = len(text.encode("utf-8"))
    if size > MAX_UPLOAD_BYTES:
        raise CookieFileError(
            f"Cookie file is too large ({size // 1024} KB, limit "
            f"{MAX_UPLOAD_BYTES // 1024} KB). Export only youtube.com cookies."
        )
    text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip()

    if text[:1] in "[{":
        cookies, bad = _parse_json(text)
    else:
        cookies, bad = _parse_netscape(text)

    if not cookies:
        if "\n" not in text and text.count("\t") >= 12:
            raise CookieFileError(
                "The line breaks of cookies.txt were lost (pasted into a single-line "
                "field). Upload the file from the YouTube Watch Kit sidebar panel."
            )
        if bad:
            raise CookieFileError(
                f"Could not read the YouTube cookie lines ({bad} malformed). "
                "Each line needs 7 tab-separated fields: domain, flag, path, "
                "secure, expiry, name, value."
            )
        raise CookieFileError(
            "No youtube.com / google.com cookies found. Export cookies while on youtube.com."
        )
    if not any(c.name in AUTH_COOKIE_NAMES for c in cookies):
        raise CookieFileError(
            f"Found {len(cookies)} YouTube cookies but no login cookies "
            "(SID / __Secure-1PSID / __Secure-3PSID / SAPISID / LOGIN_INFO). "
            "Sign in to YouTube before exporting."
        )
    if bad:
        _LOGGER.debug("Skipped %d malformed YouTube cookie lines", bad)
    jar = MozillaCookieJar()
    for c in cookies:
        jar.set_cookie(c)
    return jar


class CookieManager:
    """Synchronizes cookies.txt with a persistent requests.Session and handles rotation."""

    def __init__(self, path: str) -> None:
        self.path = path
        self.lock = threading.RLock()
        self._session: requests.Session | None = None
        self._jar: MozillaCookieJar | None = None
        self._loaded_mtime: int | None = None
        self._saved_snapshot: frozenset | None = None
        self._load_error: str | None = None
        self._auth_backup: dict[tuple[str, str, str], Any] = {}
        # Login cookies Google deleted via Set-Cookie (server-side sign-out).
        self.revoked_names: frozenset[str] = frozenset()
        self.revoked_at: float = 0.0
        self.last_rotate_at: float = 0.0
        self.last_rotate_ok: bool | None = None
        self.last_rotate_message: str = ""
        self.last_saved_at: float = 0.0

    @property
    def _stamp_path(self) -> str:
        return self.path + ".rotated"

    def _read_rotate_stamp(self) -> float:
        try:
            with open(self._stamp_path, encoding="utf-8") as handle:
                return float(handle.read().strip() or 0)
        except (OSError, ValueError):
            return 0.0

    def _write_rotate_stamp(self, ts: float) -> None:
        try:
            with open(self._stamp_path, "w", encoding="utf-8") as handle:
                handle.write(str(int(ts)))
        except OSError:
            pass

    def _file_mtime(self) -> int | None:
        try:
            return os.stat(self.path).st_mtime_ns
        except OSError:
            return None

    def _fail(self, mtime: int | None, message: str) -> bool:
        if message != self._load_error:
            _LOGGER.warning("%s", message)
            self._load_error = message
        self._session = self._jar = None
        self._loaded_mtime = mtime
        return False

    def _load(self) -> bool:
        mtime = self._file_mtime()
        if mtime is None:
            return self._fail(None, "YouTube cookies file not found yet")
        jar = MozillaCookieJar(self.path)
        try:
            jar.load(ignore_discard=True, ignore_expires=True)
        except Exception as err:
            return self._fail(mtime, f"Failed to load cookies: {type(err).__name__}")
        if len(jar) == 0:
            return self._fail(mtime, "Cookies file is empty")
        self._load_error = None
        self.revoked_names = frozenset()
        self.revoked_at = 0.0
        if not self.last_rotate_at:
            self.last_rotate_at = self._read_rotate_stamp()

        # PacedSession spaces every YouTube request by >= 1 s (server protection, see AGENTS.md).
        session = PacedSession()
        session.trust_env = False
        session.headers = dict(PAGE_HEADERS)  # type: ignore[assignment]
        session.cookies = jar  # type: ignore[assignment]
        self._session, self._jar = session, jar
        self._loaded_mtime = mtime
        self._saved_snapshot = _snapshot(jar)
        self._backup_auth(jar)
        _LOGGER.debug("Loaded %d YouTube cookies", len(jar))
        return True

    def session(self) -> requests.Session | None:
        """Return active session, reloading if the underlying cookie file changed."""
        with self.lock:
            mtime = self._file_mtime()
            if self._session is None or mtime != self._loaded_mtime:
                self._load()
            return self._session

    def save_if_changed(self) -> bool:
        """Atomically persist updated response cookies if changed.

        If Google deleted the login cookies (server-side sign-out), the
        session is over: record it and keep the last good file on disk
        instead of saving a jar without login cookies. The deleted cookies
        are not put back (older versions did, which only hid the sign-out
        for hours behind "logged out" retries).
        """
        with self.lock:
            if self._jar is None:
                return False
            if self._detect_revoked():
                return False
            snap = _snapshot(self._jar)
            if snap == self._saved_snapshot:
                return False
            self._write_jar(self._jar)
            self._saved_snapshot = snap
            self._backup_auth(self._jar)
            return True

    def _backup_auth(self, jar: MozillaCookieJar) -> None:
        self._auth_backup = {
            (c.domain, c.path, c.name): copy.copy(c)
            for c in jar
            if c.name in AUTH_COOKIE_NAMES
        }

    def _detect_revoked(self) -> bool:
        """Return True once Google has deleted the stored login cookies."""
        assert self._jar is not None
        if self.revoked_names:
            return True
        present = {(c.domain, c.path, c.name) for c in self._jar}
        names = frozenset(
            name for (d, p, name) in self._auth_backup if (d, p, name) not in present
        )
        if not names:
            return False
        self.revoked_names = names
        self.revoked_at = time.time()
        _LOGGER.warning(
            "Google deleted the YouTube login cookies (%s): the session was signed "
            "out on Google's side. Upload fresh cookies from the sidebar panel",
            ", ".join(sorted(names)),
        )
        return True

    @property
    def revoked(self) -> bool:
        return bool(self.revoked_names)

    def _write_jar(self, jar: MozillaCookieJar) -> None:
        directory = os.path.dirname(os.path.abspath(self.path)) or "."
        os.makedirs(directory, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".yt_cookies_", suffix=".tmp", dir=directory)
        os.close(fd)
        try:
            jar.save(tmp, ignore_discard=True, ignore_expires=True)
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, self.path)
        except Exception:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise
        self._loaded_mtime = self._file_mtime()
        self.last_saved_at = time.time()

    def replace_from_text(self, text: str) -> int:
        """Validate and replace cookies.txt atomically with 0600 permissions."""
        jar = parse_cookie_text(text)
        with self.lock:
            if os.path.exists(self.path):
                try:
                    with open(self.path, "rb") as src, open(self.path + ".bak", "wb") as dst:
                        dst.write(src.read())
                    os.chmod(self.path + ".bak", 0o600)
                except OSError as err:
                    _LOGGER.debug("Cookie backup failed: %s", type(err).__name__)
            self._write_jar(jar)
            self._write_rotate_stamp(0)
            self._session = None
            self._loaded_mtime = None
            self.last_rotate_at = 0.0
            self.last_rotate_ok = None
            self.last_rotate_message = ""
            self.session()
            return len(jar)

    def clear(self) -> None:
        """Remove stored cookies file and clear in-memory session."""
        with self.lock:
            self._session = None
            self._jar = None
            self._loaded_mtime = None
            self._auth_backup = {}
            try:
                if os.path.exists(self.path):
                    os.remove(self.path)
            except OSError:
                pass

    def has_auth_cookies(self) -> bool:
        with self.lock:
            return self._jar is not None and any(
                c.name in ("__Secure-1PSID", "__Secure-3PSID", "SID") for c in self._jar
            )

    def rotate(self, force: bool = False) -> bool | None:
        """Call Google RotateCookies endpoint to refresh __Secure-*PSIDTS."""
        with self.lock:
            now = time.time()
            if not force and now - self.last_rotate_at < ROTATE_MIN_GAP_SEC:
                return None
            session = self.session()
            if session is None or self.revoked or not self.has_auth_cookies():
                return None
            self.last_rotate_at = now
            # Persist so a Home Assistant restart doesn't rotate again at once
            # (every restart used to trigger an immediate RotateCookies call).
            self._write_rotate_stamp(now)
            try:
                try:
                    session.get(ROTATE_PAGE_URL, timeout=10)
                except requests.exceptions.RequestException:
                    pass
                resp = session.post(
                    ROTATE_URL,
                    data=ROTATE_BODY,
                    headers={
                        "Content-Type": "application/json",
                        "Accept": "*/*",
                        "Sec-Fetch-Mode": "cors",
                        "Origin": "https://accounts.youtube.com",
                        "Referer": ROTATE_PAGE_URL,
                    },
                    timeout=10,
                )
            except requests.exceptions.RequestException as err:
                self.last_rotate_ok = None
                self.last_rotate_message = f"network: {type(err).__name__}"
                return None

            status = getattr(resp, "status_code", 0)
            changed = self.save_if_changed()
            if status == 200:
                self.last_rotate_ok = True
                self.last_rotate_message = "ok" + (" (updated)" if changed else "")
                return True
            if status in (401, 403):
                if self.last_rotate_ok is not False:
                    _LOGGER.warning(
                        "Google cookie rotation rejected (HTTP %s); the YouTube session "
                        "is no longer accepted", status
                    )
                self.last_rotate_ok = False
                self.last_rotate_message = f"HTTP {status}"
                return False
            self.last_rotate_ok = None
            self.last_rotate_message = f"HTTP {status}"
            return None

    def status(self) -> dict[str, Any]:
        with self.lock:
            return {
                "cookies_file_exists": os.path.exists(self.path),
                "cookie_count": len(self._jar) if self._jar is not None else 0,
                "last_rotate_at": int(self.last_rotate_at) or None,
                "last_rotate_ok": self.last_rotate_ok,
                "last_rotate_message": self.last_rotate_message,
                "last_saved_at": int(self.last_saved_at) or None,
                "revoked_at": int(self.revoked_at) or None,
            }
