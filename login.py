"""One-time login.

  python login.py          open a browser, log in by hand (2-step verification)
  python login.py --auto   log in headless with the .env credentials
  python login.py --check  only test whether session.json still works
"""
import logging
import sys

from omnivox import auth
from omnivox.client import OmnivoxClient
from omnivox.config import load_settings


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    s = load_settings()
    arg = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        if arg == "--auto":
            auth.auto_login(s)
        elif arg != "--check":
            auth.manual_login(s)
    except auth.LoginError as e:
        print(f"Login failed: {e}")
        return 1
    except Exception as e:  # Playwright errors (bad URL, no network, window closed...)
        print(f"Login failed: {str(e).splitlines()[0]}")
        return 1
    if arg != "--check":
        print(f"Session cookies saved to {s.session_file.name}.")
    print("Checking the session with a plain (non-browser) request...")
    c = OmnivoxClient(s)
    ok = c.check()
    print("OK: session works." if ok else f"Session NOT valid: {c.last_error}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
