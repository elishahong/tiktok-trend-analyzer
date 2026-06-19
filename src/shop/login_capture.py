"""Capture a TikTok login session by letting the *user* sign in themselves.

A real (headed) Chromium window opens pointed at TikTok's login page. The user
logs in with their own credentials — this tool never sees or types a password.
Once the ``sessionid`` cookie appears, the browser's storage state (cookies +
localStorage) is saved to disk so the headless scraper can reuse it.

Run standalone (the web app calls it this way via a subprocess):

    python -m src.shop.login_capture /path/to/session.json --region US
"""
import argparse
import sys
import time
from pathlib import Path

from .models import REGIONS

LOGIN_URL = "https://www.tiktok.com/login"
# cookies that signal an authenticated session
AUTH_COOKIES = ("sessionid", "sessionid_ss")


def _logged_in(cookies) -> bool:
    return any(c.get("name") in AUTH_COOKIES and c.get("value")
               for c in cookies)


def capture(session_path: str, region: str = "US",
            timeout: int = 300, on_log=print) -> bool:
    """Open a browser, wait for the user to log in, save the session.

    Returns True on success. Blocks up to ``timeout`` seconds.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        on_log("ERROR: playwright is not installed. Run: pip install playwright")
        return False

    locale = REGIONS.get(region, REGIONS["US"])[1]
    Path(session_path).parent.mkdir(parents=True, exist_ok=True)

    on_log("Opening a browser window — log in to TikTok in that window.")
    on_log("(Your password is entered by you, in TikTok's own page — never here.)")

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=False)
        except Exception as e:
            on_log(f"ERROR: could not launch Chromium ({e}).")
            on_log("Install the browser once with: playwright install chromium")
            return False
        context = browser.new_context(locale=locale)
        page = context.new_page()
        try:
            page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=60000)
        except Exception:
            on_log("(Login page was slow to load — continuing to watch anyway.)")

        deadline = time.time() + timeout
        ok = False
        while time.time() < deadline:
            try:
                if _logged_in(context.cookies()):
                    ok = True
                    break
            except Exception:
                pass
            remaining = int(deadline - time.time())
            if remaining % 15 == 0:
                on_log(f"Waiting for you to finish signing in… {remaining}s left")
            time.sleep(1)

        if ok:
            context.storage_state(path=session_path)
            on_log("✓ Signed in — session saved. You can close the browser window.")
        else:
            on_log("Timed out before a login was detected. Nothing was saved.")
        try:
            browser.close()
        except Exception:
            pass
        return ok


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("session_path")
    ap.add_argument("--region", default="US", choices=list(REGIONS))
    ap.add_argument("--timeout", type=int, default=300)
    args = ap.parse_args()
    ok = capture(args.session_path, args.region, args.timeout)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
