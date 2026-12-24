"""Core probe, scan, and opt-out runner logic."""

from __future__ import annotations

import json
import random
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from playwright.sync_api import Locator, Page

from .browser import check_for_interruption
from .selectors import (
    ACCOUNTS_CENTER_AD_PREFS_URL,
    ACCOUNTS_CENTER_ORIGIN,
    ADVERTISER_LINK_RE,
    ALREADY_OFF_CONFIRM_RE,
    BACK_OR_CLOSE_RE,
    DONT_ALLOW_RE,
    LIST_USAGE_LABEL_RE,
    is_likely_advertiser_label,
)
from .state import OptOutState, utc_now_iso

EXIT_OK = 0
EXIT_INTERRUPTED = 2


class InterruptionError(RuntimeError):
    """Raised when a login wall, checkpoint, CAPTCHA, or rate limit is detected."""


class JsonlLogger:
    """Append-only structured run logger."""

    def __init__(self, log_path: Path) -> None:
        self.log_path = log_path
        self.log_path.parent.mkdir(parents=True, exist_ok=True)

    def log(self, event: str, **fields: Any) -> None:
        record = {"ts": utc_now_iso(), "event": event, **fields}
        with self.log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")


@dataclass
class RunSummary:
    processed: int = 0
    done: int = 0
    already_off: int = 0
    dry_run_would_click: int = 0
    skipped: int = 0
    errors: int = 0
    interrupted: bool = False
    interruption_reason: str = ""


def _human_sleep(min_delay: float, max_delay: float) -> None:
    if max_delay <= 0:
        return
    low = max(0.0, min(min_delay, max_delay))
    high = max(low, max_delay)
    time.sleep(random.uniform(low, high))


def probe_page(page: Page) -> Dict[str, Any]:
    """Read-only snapshot of visible headings, buttons, and links for selector tuning."""
    def _collect(role: str, limit: int = 40) -> List[str]:
        items: List[str] = []
        loc = page.get_by_role(role)
        count = min(loc.count(), limit)
        for i in range(count):
            try:
                text = " ".join(loc.nth(i).inner_text(timeout=500).split()).strip()
                if text and text not in items:
                    items.append(text[:100])
            except Exception:
                continue
        return items

    body_text = ""
    try:
        body_text = page.locator("body").inner_text(timeout=3000)
    except Exception:
        pass

    return {
        "url": page.url,
        "title": page.title(),
        "has_list_usage": bool(LIST_USAGE_LABEL_RE.search(body_text)),
        "has_dont_allow": bool(re_search_button(page, DONT_ALLOW_RE)),
        "has_already_off_text": bool(ALREADY_OFF_CONFIRM_RE.search(body_text)),
        "headings": _collect("heading", 25),
        "buttons": _collect("button", 40),
        "links": _collect("link", 30),
    }


def re_search_button(page: Page, pattern) -> Optional[Locator]:
    btn = page.get_by_role("button", name=pattern)
    try:
        if btn.count() > 0:
            return btn.first
    except Exception:
        return None
    return None


def _extract_visible_advertiser_names(page: Page) -> List[str]:
    """Extract candidate advertiser names from the current page DOM."""
    # Prefer explicit semantic markers when present (e.g. our mock fixture or labeled rows),
    # then fall back to role="button" / role="listitem" rows inside main content.
    names: List[str] = []
    seen = set()

    selectors = [
        "[data-advertiser-name]",
        "main [role='listitem']",
        "[role='dialog'] [role='listitem']",
        "main [role='button']",
        "[role='dialog'] [role='button']",
    ]
    for selector in selectors:
        loc = page.locator(selector)
        count = loc.count()
        for i in range(count):
            el = loc.nth(i)
            try:
                explicit = el.get_attribute("data-advertiser-name", timeout=300)
                if explicit:
                    candidate = " ".join(explicit.split()).strip()
                else:
                    # Take only the first line to avoid swallowing subtitle text.
                    raw = el.inner_text(timeout=300)
                    candidate = " ".join(raw.splitlines()[0].split()).strip() if raw else ""
            except Exception:
                continue
            if candidate and candidate not in seen and is_likely_advertiser_label(candidate):
                seen.add(candidate)
                names.append(candidate)
        if selector == "[data-advertiser-name]" and names:
            # Explicit markers found; don't mix with heuristic fallback.
            return names
    return names


def _extract_advertiser_links(page: Page) -> List[Dict[str, str]]:
    """Extract direct Audience-Based Advertising advertiser links with numeric IDs."""
    raw_links = page.evaluate(
        """() => Array.from(document.querySelectorAll("a[href*='/ads/audience_based_advertising/']"))
            .map(a => ({
                href: a.getAttribute('href') || '',
                text: (a.innerText || '').trim().split('\\n')[0].trim(),
                aria: (a.getAttribute('aria-label') || '').trim().split('\\n')[0].trim(),
            }))"""
    )
    items: List[Dict[str, str]] = []
    seen = set()
    for link in raw_links:
        href = link.get("href", "")
        match = ADVERTISER_LINK_RE.match(href)
        if not match:
            continue
        adv_id = match.group(1)
        if adv_id in seen:
            continue
        seen.add(adv_id)
        name = link.get("text") or link.get("aria") or adv_id
        name = " ".join(name.split()).strip()
        full_url = f"{ACCOUNTS_CENTER_ORIGIN}{href}" if href.startswith("/") else href
        items.append({"id": adv_id, "name": name, "url": full_url})
    return items


def _scroll_modal_down(page: Page) -> None:
    """Scroll the active Accounts Center modal container if present, else the page."""
    scrolled = page.evaluate(
        """() => {
            const dialogs = Array.from(document.querySelectorAll("[role='dialog']"));
            for (const d of dialogs.reverse()) {
                const candidates = Array.from(d.querySelectorAll("*"))
                    .filter(el => el.scrollHeight > el.clientHeight + 20 && el.clientHeight > 200);
                if (candidates.length > 0) {
                    candidates[candidates.length - 1].scrollTop += 1200;
                    return true;
                }
            }
            return false;
        }"""
    )
    if not scrolled:
        page.mouse.wheel(0, 900)


def _click_see_more_if_present(page: Page) -> bool:
    """Expand the truncated Audience-based advertising list ('See more')."""
    scope = _active_scope(page)
    btn = scope.get_by_role("button", name="See more", exact=True)
    try:
        if btn.count() > 0 and btn.first.is_visible(timeout=500):
            btn.first.click(timeout=5000)
            time.sleep(1.5)
            return True
    except Exception:
        pass
    return False


def scan_advertisers(
    page: Page,
    state: OptOutState,
    state_path: Path,
    *,
    max_scrolls: int = 25,
    scroll_delay: float = 1.0,
    logger: Optional[JsonlLogger] = None,
) -> int:
    """Scroll through the current advertisers view and record entries in state.json."""
    reason = check_for_interruption(page)
    if reason:
        raise InterruptionError(reason)

    total_added = 0
    stable_rounds = 0

    for step in range(max_scrolls):
        expanded = _click_see_more_if_present(page)
        links = _extract_advertiser_links(page)
        if links:
            visible_count = len(links)
            added = state.upsert_discovered_links(links)
        else:
            names = _extract_visible_advertiser_names(page)
            visible_count = len(names)
            added = state.upsert_discovered(names)

        total_added += added
        if added > 0 or expanded:
            state.save(state_path)
            stable_rounds = 0
        else:
            stable_rounds += 1

        if logger:
            logger.log(
                "scan_step",
                step=step,
                visible=visible_count,
                added=added,
                total=len(state.advertisers),
            )

        if step > 0 and stable_rounds >= 3:
            break

        _scroll_modal_down(page)
        if scroll_delay > 0:
            time.sleep(scroll_delay)

    state.save(state_path)
    return total_added


def _is_button_disabled(button: Locator) -> bool:
    try:
        if button.is_disabled(timeout=1000):
            return True
    except Exception:
        pass
    try:
        aria_disabled = button.get_attribute("aria-disabled", timeout=500)
        if aria_disabled and aria_disabled.lower() == "true":
            return True
    except Exception:
        pass
    return False


def _open_advertiser(page: Page, name: str) -> bool:
    """Click the advertiser row by explicit attribute or exact accessible text."""
    explicit = page.locator(f"[data-advertiser-name='{name}']")
    if explicit.count() > 0:
        explicit.first.click(timeout=5000)
        return True

    for role in ("button", "link", "listitem"):
        loc = page.get_by_role(role, name=name, exact=False)
        if loc.count() > 0:
            loc.first.click(timeout=5000)
            return True

    text_loc = page.get_by_text(name, exact=True)
    if text_loc.count() > 0:
        text_loc.first.click(timeout=5000)
        return True

    return False


def _open_list_usage_if_needed(page: Page) -> None:
    """If the 'Don't allow' button is not yet visible, click 'List usage'."""
    if re_search_button(page, DONT_ALLOW_RE) is not None:
        return
    for role in ("button", "link", "listitem"):
        loc = page.get_by_role(role, name=LIST_USAGE_LABEL_RE)
        if loc.count() > 0:
            loc.first.click(timeout=5000)
            return
    text_loc = page.get_by_text(LIST_USAGE_LABEL_RE)
    if text_loc.count() > 0:
        text_loc.first.click(timeout=5000)


def _navigate_back_to_list(page: Page) -> None:
    """Try clicking Back/Close to return to the advertiser list."""
    for _ in range(2):
        # Stop if an advertiser row is actually visible (hidden DOM nodes don't count).
        rows = page.locator("[data-advertiser-name]")
        if rows.count() > 0:
            try:
                if rows.first.is_visible(timeout=300):
                    return
            except Exception:
                pass
        back_btn = re_search_button(page, BACK_OR_CLOSE_RE)
        if back_btn is not None:
            try:
                back_btn.click(timeout=3000)
                time.sleep(0.3)
                continue
            except Exception:
                break
        break


def _active_scope(page: Page) -> Page | Locator:
    """Prefer the topmost visible modal dialog when present."""
    dialogs = page.locator("[role='dialog']")
    count = dialogs.count()
    for i in range(count - 1, -1, -1):
        dlg = dialogs.nth(i)
        try:
            if dlg.is_visible(timeout=200):
                return dlg
        except Exception:
            continue
    return page


def _find_button(scope: Page | Locator, pattern) -> Optional[Locator]:
    btn = scope.get_by_role("button", name=pattern)
    try:
        if btn.count() > 0:
            return btn.first
    except Exception:
        return None
    return None


def _open_list_usage_direct(page: Page, advertiser_id: str) -> None:
    """Navigate directly to an advertiser's List usage modal URL."""
    url = (
        f"{ACCOUNTS_CENTER_ORIGIN}/ads/audience_based_advertising/"
        f"{advertiser_id}/list_upload/?should_show_back_button=true"
    )
    page.goto(url, wait_until="domcontentloaded", timeout=20000)
    # Give the React modal a moment to render its controls.
    time.sleep(1.2)


def apply_optout(
    page: Page,
    state: OptOutState,
    state_path: Path,
    *,
    limit: Optional[int] = None,
    dry_run: bool = False,
    min_delay: float = 2.5,
    max_delay: float = 5.0,
    name_filter: Optional[str] = None,
    screenshot_on_error: bool = False,
    screenshot_dir: Optional[Path] = None,
    logger: Optional[JsonlLogger] = None,
    on_progress: Optional[Callable[[str, str, str], None]] = None,
) -> RunSummary:
    """Iterate through pending advertisers and click 'Don't allow' where enabled."""
    summary = RunSummary()
    queue = state.pending(name_filter=name_filter)
    if limit is not None and limit >= 0:
        queue = queue[:limit]

    for idx, entry in enumerate(queue):
        entry_key = entry.advertiser_id or entry.name
        reason = check_for_interruption(page)
        if reason:
            summary.interrupted = True
            summary.interruption_reason = reason
            if logger:
                logger.log("interrupted", reason=reason, advertiser=entry.name)
            break

        summary.processed += 1
        use_direct = bool(entry.advertiser_id)
        try:
            if use_direct:
                _open_list_usage_direct(page, entry.advertiser_id)
            else:
                opened = _open_advertiser(page, entry.name)
                if not opened:
                    state.mark(
                        entry.name,
                        "error",
                        "Could not locate advertiser row on page",
                        key=entry_key,
                    )
                    state.save(state_path)
                    summary.errors += 1
                    if logger:
                        logger.log("error", advertiser=entry.name, reason="row_not_found")
                    if on_progress:
                        on_progress(entry.name, "error", "row not found")
                    continue
                _open_list_usage_if_needed(page)

            # Check for interruption again after navigating.
            reason = check_for_interruption(page)
            if reason:
                summary.interrupted = True
                summary.interruption_reason = reason
                if logger:
                    logger.log("interrupted", reason=reason, advertiser=entry.name)
                break

            scope = _active_scope(page)
            dont_allow = _find_button(scope, DONT_ALLOW_RE)
            if dont_allow is None:
                body = (
                    scope.locator("body").inner_text(timeout=3000)
                    if scope is page
                    else scope.inner_text(timeout=3000)
                )
                if ALREADY_OFF_CONFIRM_RE.search(body):
                    state.mark(
                        entry.name,
                        "already_off",
                        "Confirmed off (no button)",
                        key=entry_key,
                    )
                    summary.already_off += 1
                    status_label, note = "already_off", "confirmed off"
                else:
                    state.mark(
                        entry.name,
                        "skipped",
                        "No 'List usage' / 'Don't allow' control",
                        key=entry_key,
                    )
                    summary.skipped += 1
                    status_label, note = "skipped", "no List usage control"
            elif _is_button_disabled(dont_allow):
                state.mark(
                    entry.name,
                    "already_off",
                    "Don't allow button already disabled",
                    key=entry_key,
                )
                summary.already_off += 1
                status_label, note = "already_off", "already disabled"
            elif dry_run:
                summary.dry_run_would_click += 1
                status_label, note = "dry_run", "would click Don't allow"
            else:
                dont_allow.click(timeout=5000)
                # Verify state transitioned to disabled or confirmation text.
                time.sleep(0.8)
                scope_after = _active_scope(page)
                body_after = (
                    scope_after.locator("body").inner_text(timeout=3000)
                    if scope_after is page
                    else scope_after.inner_text(timeout=3000)
                )
                btn_after = _find_button(scope_after, DONT_ALLOW_RE)
                confirmed = bool(ALREADY_OFF_CONFIRM_RE.search(body_after)) or (
                    btn_after is not None and _is_button_disabled(btn_after)
                )
                if confirmed:
                    state.mark(
                        entry.name,
                        "done",
                        "Clicked Don't allow (verified)",
                        key=entry_key,
                    )
                    summary.done += 1
                    status_label, note = "done", "toggled off (verified)"
                else:
                    state.mark(
                        entry.name,
                        "done",
                        "Clicked Don't allow (unverified)",
                        key=entry_key,
                    )
                    summary.done += 1
                    status_label, note = "done", "clicked (check manually)"

            if not dry_run:
                state.save(state_path)
            if logger:
                logger.log(
                    "advertiser",
                    advertiser=entry.name,
                    id=entry.advertiser_id,
                    result=status_label,
                    note=note,
                )
            if on_progress:
                on_progress(entry.name, status_label, note)

        except Exception as exc:
            err_msg = str(exc).splitlines()[0][:200]
            state.mark(entry.name, "error", err_msg, key=entry_key)
            state.save(state_path)
            summary.errors += 1
            if screenshot_on_error and screenshot_dir is not None:
                screenshot_dir.mkdir(parents=True, exist_ok=True)
                safe_name = "".join(c if c.isalnum() else "_" for c in entry.name)[:40]
                try:
                    page.screenshot(path=str(screenshot_dir / f"{safe_name}.png"))
                except Exception:
                    pass
            if logger:
                logger.log("error", advertiser=entry.name, reason=err_msg)
            if on_progress:
                on_progress(entry.name, "error", err_msg)
        finally:
            if not use_direct:
                _navigate_back_to_list(page)

        if idx < len(queue) - 1:
            _human_sleep(min_delay, max_delay)

    return summary
