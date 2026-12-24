"""Semantic, text-based locators for Meta Accounts Center Ad Preferences.

Meta obfuscates CSS classes on every build, so all matching relies on ARIA roles,
visible headings, and text patterns rather than generated class names.
"""

from __future__ import annotations

import re

# Default desktop entry point for Accounts Center Audience-Based Advertising.
ACCOUNTS_CENTER_AD_PREFS_URL = (
    "https://accountscenter.facebook.com/ads/audience_based_advertising"
)
ACCOUNTS_CENTER_ORIGIN = "https://accountscenter.facebook.com"
ADVERTISER_LINK_RE = re.compile(
    r"^/ads/audience_based_advertising/(\d+)/?"
)

# Text patterns for the target "List usage" screen.
LIST_USAGE_LABEL_RE = re.compile(r"list usage", re.IGNORECASE)
SHOWING_ADS_LIST_RE = re.compile(r"showing ads to you using a list", re.IGNORECASE)
DONT_ALLOW_RE = re.compile(r"^\s*don['’]t allow\s*$", re.IGNORECASE)
ALREADY_OFF_CONFIRM_RE = re.compile(
    r"no advertisers are using this list", re.IGNORECASE
)
BACK_OR_CLOSE_RE = re.compile(r"^(back|close)$", re.IGNORECASE)

# Labels that belong to Meta's chrome/navigation rather than advertiser names.
NAV_NOISE_EXACT = {
    "back",
    "close",
    "done",
    "cancel",
    "see more",
    "see less",
    "learn more",
    "show more",
    "ad preferences",
    "ad settings",
    "manage info",
    "accounts center",
    "list usage",
    "don't allow",
    "don’t allow",
    "allow",
    "hide ads",
    "allow ads",
    "search",
    "menu",
    "all advertisers",
    "all profiles",
    "advertisers you saw ads from",
}

# Patterns indicating a login wall, CAPTCHA, checkpoint, or rate limit.
INTERRUPTION_URL_PATTERNS = (
    "/login",
    "/checkpoint",
    "/recover",
    "two_step_verification",
    "/challenge",
)
INTERRUPTION_TEXT_RE = re.compile(
    r"(confirm your identity|"
    r"security check|"
    r"enter the code|"
    r"we['’]re reviewing your account|"
    r"temporarily blocked|"
    r"you['’]re going too fast|"
    r"verify you are human)",
    re.IGNORECASE,
)


def is_likely_advertiser_label(text: str) -> bool:
    """Filter out obvious UI chrome labels when discovering advertiser rows."""
    cleaned = " ".join(text.split()).strip()
    if not cleaned or len(cleaned) < 2 or len(cleaned) > 120:
        return False
    lower = cleaned.lower()
    if lower in NAV_NOISE_EXACT:
        return False
    if lower.startswith("no advertisers are using"):
        return False
    if lower.startswith("you can choose whether"):
        return False
    if lower.startswith("advertisers can upload lists"):
        return False
    return True
