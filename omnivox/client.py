"""The single, throttled HTTP client used to talk to Omnivox.

- GET for reading. post_form is used for:
    * the class schedule's view forms (pick a semester, pick the short
      printable format): they only choose what to display;
    * putting the MIO "À relire" marker back on a message the API opened.
  Nothing here can send, delete or reply.
- One request at a time (a lock) with a random pause between requests.
- Detects a redirect to the login page and re-logs in (no 2-step) or raises.
"""
from __future__ import annotations

import logging
import random
import threading
import time

import requests

from . import auth
from .config import Settings

log = logging.getLogger("omnivox.client")


def _accept_language(locale: str) -> str:
    lang = locale.split("-")[0]
    other = "en" if lang != "en" else "fr"
    return f"{locale},{lang};q=0.9,{other};q=0.8"


class SessionExpired(Exception):
    """Raised when Omnivox wants a login and we can't do it automatically."""


class OmnivoxClient:
    def __init__(self, settings: Settings):
        self.s = settings
        self._lock = threading.Lock()
        self._last_request = 0.0
        self.logged_in: bool | None = None  # None = not checked yet
        self.last_ok: float | None = None
        self.last_error: str | None = None
        self._http = self._new_http()
        self._load_cookies()

    # ----- cookies -----
    def _new_http(self) -> requests.Session:
        h = requests.Session()
        h.headers.update({
            "User-Agent": auth.USER_AGENT,
            "Accept-Language": _accept_language(self.s.locale),
        })
        return h

    def _load_cookies(self, cookies: list[dict] | None = None) -> None:
        self._http = self._new_http()
        for c in cookies if cookies is not None else auth.load_cookies(self.s):
            self._http.cookies.set(
                c["name"], c["value"],
                domain=c.get("domain"), path=c.get("path", "/"),
                secure=c.get("secure", True),
                expires=int(c["expires"]) if c.get("expires", -1) > 0 else None,
            )

    def _save_cookies(self) -> None:
        old = {(c["name"], c.get("domain"), c.get("path")): c for c in auth.load_cookies(self.s)}
        for ck in self._http.cookies:
            key = (ck.name, ck.domain, ck.path)
            entry = old.get(key, {"httpOnly": False, "sameSite": "Lax"})
            entry.update(name=ck.name, value=ck.value, domain=ck.domain, path=ck.path,
                         secure=bool(ck.secure), expires=ck.expires or -1)
            old[key] = entry
        auth.save_cookies(self.s, list(old.values()))

    # ----- requests -----
    def _polite_wait(self) -> None:
        gap = random.uniform(self.s.delay_min, self.s.delay_max)
        wait = self._last_request + gap - time.time()
        if wait > 0:
            time.sleep(wait)

    def _raw_get(self, url: str) -> requests.Response:
        self._polite_wait()
        try:
            r = self._http.get(url, timeout=30, allow_redirects=True)
        finally:
            self._last_request = time.time()
        r.raise_for_status()
        return r

    def _raw_post(self, url: str, data: dict) -> requests.Response:
        self._polite_wait()
        try:
            r = self._http.post(url, data=data, timeout=30, allow_redirects=True,
                                headers={"X-Requested-With": "XMLHttpRequest"})
        finally:
            self._last_request = time.time()
        r.raise_for_status()
        return r

    def post_form(self, path: str, data: dict) -> requests.Response:
        """POST a small form (same lock, delay and login handling as get)."""
        url = self.s.url(path)
        with self._lock:
            r = self._raw_post(url, data)
            if auth.is_login_url(r.url, self.s):
                self._relogin()
                r = self._raw_post(url, data)
                if auth.is_login_url(r.url, self.s):
                    raise SessionExpired("Still on the login page after re-login.")
            self.logged_in, self.last_ok = True, time.time()
            return r

    def _relogin(self) -> None:
        if self.s.two_factor:
            raise SessionExpired("Session expired: run `python login.py` to log in again.")
        try:
            cookies = auth.auto_login(self.s)
        except auth.LoginError as e:
            raise SessionExpired(str(e)) from e
        self._load_cookies(cookies)

    def get(self, path: str) -> requests.Response:
        """GET a page. Retries once after re-login if sent to the login page."""
        url = self.s.url(path)
        with self._lock:
            try:
                r = self._raw_get(url)
                if auth.is_login_url(r.url, self.s):
                    log.info("Redirected to login; trying to re-login")
                    self._relogin()
                    r = self._raw_get(url)
                    if auth.is_login_url(r.url, self.s):
                        raise SessionExpired("Still on the login page after re-login.")
            except SessionExpired as e:
                self.logged_in, self.last_error = False, str(e)
                raise
            except requests.RequestException as e:
                self.last_error = f"Network error: {e.__class__.__name__}"
                raise
            self.logged_in, self.last_ok, self.last_error = True, time.time(), None
            self._save_cookies()
            return r

    @property
    def last_request_at(self) -> float:
        """Time of the last request to Omnivox (0 if none yet)."""
        return self._last_request

    def check(self) -> bool:
        """Load a harmless page to see whether the session is valid."""
        try:
            self.get(self.s.home_path)
            return True
        except (SessionExpired, requests.RequestException):
            return False

    def reload_session_file(self) -> None:
        with self._lock:
            self._load_cookies()
