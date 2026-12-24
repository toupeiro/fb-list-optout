"""Microsoft Edge / Chrome CDP launch and Playwright attachment helpers."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Optional, Tuple

from playwright.sync_api import Browser, Page, Playwright

from .selectors import (
    ACCOUNTS_CENTER_AD_PREFS_URL,
    INTERRUPTION_TEXT_RE,
    INTERRUPTION_URL_PATTERNS,
)

DEFAULT_CDP_PORT = 9222

EDGE_CANDIDATES = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
)
CHROME_CANDIDATES = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
)


def find_browser_executable(browser_kind: str = "edge") -> str:
    """Locate the installed Edge or Chrome executable on Windows."""
    candidates = EDGE_CANDIDATES if browser_kind == "edge" else CHROME_CANDIDATES
    for path in candidates:
        if os.path.isfile(path):
            return path
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    if browser_kind == "chrome" and local_app_data:
        user_chrome = os.path.join(local_app_data, r"Google\Chrome\Application\chrome.exe")
        if os.path.isfile(user_chrome):
            return user_chrome
    raise FileNotFoundError(
        f"Could not find {browser_kind!r} executable. Checked: {', '.join(candidates)}"
    )


def launch_browser_with_cdp(
    *,
    browser_kind: str = "edge",
    port: int = DEFAULT_CDP_PORT,
    profile_dir: Path,
    url: str = ACCOUNTS_CENTER_AD_PREFS_URL,
) -> subprocess.Popen:
    """Launch a real, visible Edge/Chrome window with remote debugging enabled."""
    exe = find_browser_executable(browser_kind)
    profile_dir.mkdir(parents=True, exist_ok=True)
    args = [
        exe,
        f"--remote-debugging-port={port}",
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        url,
    ]
    return subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def connect_and_select_page(
    playwright: Playwright,
    *,
    port: int = DEFAULT_CDP_PORT,
    url_hint: str = "facebook.com",
) -> Tuple[Browser, Page]:
    """Attach Playwright to an existing CDP browser and pick the active Facebook tab."""
    browser = playwright.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
    all_pages = [p for ctx in browser.contexts for p in ctx.pages]
    if not all_pages:
        raise RuntimeError(
            f"Connected to browser on port {port}, but no open tabs were found."
        )
    # Prefer a tab already on Accounts Center or Facebook.
    for page in all_pages:
        if "accountscenter.facebook.com" in (page.url or "").lower():
            return browser, page
    for page in all_pages:
        if url_hint.lower() in (page.url or "").lower():
            return browser, page
    return browser, all_pages[0]


def check_for_interruption(page: Page) -> Optional[str]:
    """Detect login walls, checkpoints, CAPTCHAs, or rate-limit notices.

    Returns a short human-readable reason if the run must stop immediately, or None.
    """
    url = (page.url or "").lower()
    for token in INTERRUPTION_URL_PATTERNS:
        if token in url:
            return f"Detected auth/checkpoint URL ({token}): {page.url}"
    try:
        body_text = page.locator("body").inner_text(timeout=3000)
    except Exception:
        return None
    match = INTERRUPTION_TEXT_RE.search(body_text)
    if match:
        return f"Detected interruption text on page: {match.group(0)!r}"
    return None
