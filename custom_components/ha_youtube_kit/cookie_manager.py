"""
YouTube cookie lifecycle manager: persistent session, atomic 0600 storage, and RotateCookies refresh.
Never logs raw cookie values.
"""
from __future__ import annotations

import copy
import logging
import os
import tempfile
import threading
import time
from http.cookiejar import LoadError, MozillaCookieJar
from typing import Any

import requests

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
MAX_UPLOAD_BYTES = 1_000_000


class CookieFileError(ValueError):
    """Raised when uploaded/pasted cookie text is invalid or unusable."""


def _domain_ok(domain: str) -> bool:
    d = (domain or "").lstrip(".").lower()
    return any(d == s or d.endswith("." + s) for s in ALLOWED_DOMAIN_SUFFIXES)


def _snapshot(jar: MozillaCookieJar) -> frozenset[tuple[str, str, str, str | None]]:
    return frozenset((c.domain, c.path, c.name, c.value) for c in jar)


def parse_cookie_text(text: str) -> MozillaCookieJar:
    """Validate Netscape cookies.txt text and return filtered MozillaCookieJar."""
    if not isinstance(text, str) or not text.strip():
        raise CookieFileError("Cookie content is empty.")
    if len(text.encode("utf-8")) > MAX_UPLOAD_BYTES:
        raise CookieFileError("Cookie file exceeds 1MB limit.")
    text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    first = text.split("\n", 1)[0]
    if "HTTP Cookie File" not in first:
        text = NETSCAPE_HEADER + text

    for line in text.split("\n")[1:]:
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_"):]
        elif not line.strip() or line.lstrip().startswith(("#", "$")):
            continue
        if len(line.split("\t")) != 7:
            raise CookieFileError(
                "Invalid Netscape cookies.txt format. Export with 'Get cookies.txt LOCALLY'."
            )

    fd, tmp = tempfile.mkstemp(suffix=".txt")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        jar = MozillaCookieJar(tmp)
        try:
            jar.load(ignore_discard=True, ignore_expires=True)
        except (LoadError, OSError, ValueError) as err:
            raise CookieFileError(
                "Invalid Netscape cookies.txt format. Export with 'Get cookies.txt LOCALLY'."
            ) from err
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass

    yt = [c for c in jar if _domain_ok(c.domain)]
    if not yt:
        raise CookieFileError("No youtube.com cookies found. Export cookies from YouTube.")
    if not any(c.name in AUTH_COOKIE_NAMES for c in yt):
        raise CookieFileError(
            "Missing login cookies (SID / __Secure-1PSID). Sign in to YouTube before exporting."
        )
    # Strip unrelated third-party domains before storing
    for c in list(jar):
        if not _domain_ok(c.domain):
            jar.clear(c.domain, c.path, c.name)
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
        self._lost_warned: frozenset[str] = frozenset()
        self.last_rotate_at: float = 0.0
        self.last_rotate_ok: bool | None = None
        self.last_rotate_message: str = ""
        self.last_saved_at: float = 0.0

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

        session = requests.Session()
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
        """Atomically persist updated response cookies if changed."""
        with self.lock:
            if self._jar is None:
                return False
            self._restore_lost_auth()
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

    def _restore_lost_auth(self) -> None:
        assert self._jar is not None
        present = {(c.domain, c.path, c.name) for c in self._jar}
        lost = [key for key in self._auth_backup if key not in present]
        for key in lost:
            self._jar.set_cookie(copy.copy(self._auth_backup[key]))
        names = frozenset(name for (_d, _p, name) in lost)
        if names and names != self._lost_warned:
            _LOGGER.warning(
                "Preserved login cookies after transient server clear (%s)",
                ", ".join(sorted(names)),
            )
        self._lost_warned = names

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
            self._write_jar(jar)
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
            if session is None or not self.has_auth_cookies():
                return None
            self.last_rotate_at = now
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
            }
