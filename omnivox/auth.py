"""Logging in with Playwright, and saving/loading the session cookies.

The only place that ever submits a form to Omnivox is the login here.
"""
from __future__ import annotations

import json
import logging
import os
import time
from urllib.parse import urlsplit

from .config import Settings

log = logging.getLogger("omnivox.auth")

# One user agent for both Playwright and requests, so the session looks consistent.
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class LoginError(Exception):
    pass


class TwoFactorRequired(LoginError):
    pass


def is_login_url(url: str, settings: Settings) -> bool:
    return settings.login_marker.lower() in url.lower()


def is_logged_in_url(url: str, settings: Settings) -> bool:
    """True once the browser is on an Omnivox page that isn't the login flow."""
    host = urlsplit(url).hostname or ""
    return host.endswith(".omnivox.ca") and not is_login_url(url, settings)


# ---------- session.json ----------

def save_cookies(settings: Settings, cookies: list[dict]) -> None:
    path = settings.session_file
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"saved_at": time.time(), "cookies": cookies}, f, indent=1)
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def load_cookies(settings: Settings) -> list[dict]:
    try:
        with open(settings.session_file, encoding="utf-8") as f:
            return json.load(f).get("cookies", [])
    except FileNotFoundError:
        return []


# ---------- Playwright login ----------

def _settle(page) -> None:
    """Give the page a moment to finish loading; never fail on this."""
    try:
        page.wait_for_load_state("networkidle", timeout=15_000)
    except Exception:
        pass

def manual_login(settings: Settings, timeout_s: int = 600) -> None:
    """Open a visible browser; the user logs in (and does 2-step) by hand."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        ctx = browser.new_context(user_agent=USER_AGENT, locale=settings.locale)
        page = ctx.new_page()
        page.goto(settings.url(settings.login_path))
        print("\nLog in in the browser window (enter the code, and tick")
        print('"remember this device" if offered). Waiting up to 10 minutes...\n')
        try:
            # wait_for_url keeps Playwright's event loop running (time.sleep doesn't).
            page.wait_for_url(lambda u: is_logged_in_url(u, settings), timeout=timeout_s * 1000)
            _settle(page)
            page.wait_for_timeout(2000)  # let the last cookies settle
        except Exception as e:
            browser.close()
            if "closed" in str(e).lower():
                raise LoginError("Browser window was closed before login finished.")
            raise LoginError("Timed out waiting for login.")
        save_cookies(settings, ctx.cookies())
        print(f"Logged in (landed on {urlsplit(page.url).netloc}{urlsplit(page.url).path}).")
        browser.close()


def auto_login(settings: Settings) -> list[dict]:
    """Headless login with the .env credentials. Returns the new cookies."""
    if not settings.student_id or not settings.password:
        raise LoginError("OMNIVOX_STUDENT_ID / OMNIVOX_PASSWORD missing in .env")
    from playwright.sync_api import sync_playwright

    log.info("Logging in automatically")
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            # Reuse only long-lived cookies (e.g. "remember this device"); the
            # session cookies are the expired session we're replacing.
            ctx = browser.new_context(user_agent=USER_AGENT, locale=settings.locale)
            persistent = [c for c in load_cookies(settings) if c.get("expires", -1) > 0]
            if persistent:
                ctx.add_cookies(persistent)
            page = ctx.new_page()
            page.goto(settings.url(settings.login_path))
            _settle(page)
            if is_logged_in_url(page.url, settings):  # already logged in
                cookies = ctx.cookies()
                save_cookies(settings, cookies)
                return cookies
            page.locator(settings.user_selector).first.fill(settings.student_id)
            page.locator(settings.password_selector).first.fill(settings.password)
            page.locator(settings.password_selector).first.press("Enter")
            try:
                page.wait_for_url(lambda u: is_logged_in_url(u, settings), timeout=30_000)
            except Exception:
                # Still on a login URL: wrong password, captcha or 2-step page.
                raise TwoFactorRequired(
                    "Automatic login did not complete (wrong credentials or "
                    "2-step verification). Set TWO_FACTOR=true and run login.py."
                )
            _settle(page)
            cookies = ctx.cookies()
            save_cookies(settings, cookies)
            log.info("Automatic login succeeded")
            return cookies
        finally:
            browser.close()
