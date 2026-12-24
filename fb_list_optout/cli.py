"""Command-line interface for fb-list-optout."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

from playwright.sync_api import sync_playwright
from rich.console import Console
from rich.table import Table

from . import __version__
from .browser import (
    DEFAULT_CDP_PORT,
    connect_and_select_page,
    launch_browser_with_cdp,
)
from .runner import (
    EXIT_INTERRUPTED,
    EXIT_OK,
    InterruptionError,
    JsonlLogger,
    apply_optout,
    probe_page,
    scan_advertisers,
)
from .selectors import ACCOUNTS_CENTER_AD_PREFS_URL
from .state import OptOutState

console = Console()


def _default_state_path() -> Path:
    return Path("state.json")


def _default_log_path() -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return Path("logs") / f"run-{stamp}.jsonl"


def _cmd_launch(args: argparse.Namespace) -> int:
    profile_dir = Path(args.profile_dir).resolve()
    proc = launch_browser_with_cdp(
        browser_kind=args.browser,
        port=args.port,
        profile_dir=profile_dir,
        url=args.url,
    )
    console.print(
        f"[green]Launched {args.browser}[/green] (PID {proc.pid}) on CDP port [bold]{args.port}[/bold]."
    )
    console.print(f"Profile dir: {profile_dir}")
    console.print("1. Log in to Facebook manually (including 2FA if prompted).")
    console.print("2. Navigate to your Accounts Center → Ad preferences advertiser list.")
    console.print("3. Run [bold].\\run.ps1 probe[/bold] to verify selectors.")
    return EXIT_OK


def _cmd_probe(args: argparse.Namespace) -> int:
    with sync_playwright() as p:
        browser, page = connect_and_select_page(p, port=args.port)
        try:
            info = probe_page(page)
            console.print_json(json.dumps(info, indent=2, ensure_ascii=False))
        finally:
            browser.close()
    return EXIT_OK


def _cmd_scan(args: argparse.Namespace) -> int:
    state_path = Path(args.state)
    state = OptOutState.load(state_path)
    logger = JsonlLogger(_default_log_path())
    with sync_playwright() as p:
        browser, page = connect_and_select_page(p, port=args.port)
        try:
            added = scan_advertisers(
                page,
                state,
                state_path,
                max_scrolls=args.max_scrolls,
                scroll_delay=args.scroll_delay,
                logger=logger,
            )
            console.print(
                f"[green]Scan complete.[/green] Added [bold]{added}[/bold] new advertiser(s). "
                f"Total tracked: [bold]{len(state.advertisers)}[/bold]."
            )
            return EXIT_OK
        except InterruptionError as exc:
            console.print(f"[red]Stopped safely:[/red] {exc}")
            return EXIT_INTERRUPTED
        finally:
            browser.close()


def _cmd_apply(args: argparse.Namespace) -> int:
    state_path = Path(args.state)
    state = OptOutState.load(state_path)
    pending_count = len(state.pending(name_filter=args.filter))
    if pending_count == 0:
        console.print("[yellow]No pending advertisers found.[/yellow] Run `scan` first.")
        return EXIT_OK

    logger = JsonlLogger(_default_log_path())
    mode_label = "[cyan]DRY RUN[/cyan]" if args.dry_run else "[bold green]LIVE[/bold green]"
    console.print(
        f"Starting {mode_label} pass over up to "
        f"[bold]{args.limit if args.limit is not None else pending_count}[/bold] of {pending_count} pending advertiser(s)."
    )

    def _progress(name: str, status: str, note: str) -> None:
        color = {
            "done": "green",
            "already_off": "dim",
            "dry_run": "cyan",
            "skipped": "yellow",
            "error": "red",
        }.get(status, "white")
        console.print(f"  [{color}]{status:<11}[/{color}] {name} — {note}")

    with sync_playwright() as p:
        browser, page = connect_and_select_page(p, port=args.port)
        try:
            summary = apply_optout(
                page,
                state,
                state_path,
                limit=args.limit,
                dry_run=args.dry_run,
                min_delay=args.min_delay,
                max_delay=args.max_delay,
                name_filter=args.filter,
                screenshot_on_error=args.screenshot_on_error,
                screenshot_dir=Path("logs") / "screenshots",
                logger=logger,
                on_progress=_progress,
            )
        finally:
            browser.close()

    console.print(
        f"\nSummary: processed={summary.processed}, done={summary.done}, "
        f"already_off={summary.already_off}, dry_run_would_click={summary.dry_run_would_click}, "
        f"skipped={summary.skipped}, errors={summary.errors}"
    )
    if summary.interrupted:
        console.print(f"[red]Stopped safely:[/red] {summary.interruption_reason}")
        return EXIT_INTERRUPTED
    return EXIT_OK


def _cmd_status(args: argparse.Namespace) -> int:
    state_path = Path(args.state)
    state = OptOutState.load(state_path)
    counts = state.counts()

    table = Table(title=f"fb-list-optout status ({state_path})")
    table.add_column("Status", style="bold")
    table.add_column("Count", justify="right")
    for key in ("pending", "done", "already_off", "skipped", "error", "total"):
        table.add_row(key, str(counts[key]))
    console.print(table)
    return EXIT_OK


def _cmd_reset_errors(args: argparse.Namespace) -> int:
    state_path = Path(args.state)
    state = OptOutState.load(state_path)
    count = state.reset_errors()
    state.save(state_path)
    console.print(f"Reset [bold]{count}[/bold] error entry/entries back to pending.")
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fb-list-optout",
        description="Safe, resumable CLI to toggle 'Don't allow' on Facebook advertiser List usage settings.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_CDP_PORT,
        help=f"CDP remote debugging port (default: {DEFAULT_CDP_PORT}).",
    )
    parser.add_argument(
        "--state",
        default=str(_default_state_path()),
        help="Path to state.json checkpoint file (default: state.json).",
    )

    sub = parser.add_subparsers(dest="command", required=True)

    p_launch = sub.add_parser("launch", help="Open Edge/Chrome with CDP debugging enabled.")
    p_launch.add_argument("--browser", choices=("edge", "chrome"), default="edge")
    p_launch.add_argument("--profile-dir", default=".browser-profile")
    p_launch.add_argument("--url", default=ACCOUNTS_CENTER_AD_PREFS_URL)
    p_launch.set_defaults(func=_cmd_launch)

    p_probe = sub.add_parser("probe", help="Inspect headings, buttons, and links on the active tab.")
    p_probe.set_defaults(func=_cmd_probe)

    p_scan = sub.add_parser("scan", help="Scroll and record advertisers into state.json.")
    p_scan.add_argument("--max-scrolls", type=int, default=25)
    p_scan.add_argument("--scroll-delay", type=float, default=1.0)
    p_scan.set_defaults(func=_cmd_scan)

    p_apply = sub.add_parser("apply", help="Toggle 'Don't allow' on pending advertisers.")
    p_apply.add_argument("--dry-run", action="store_true", help="Report actions without clicking.")
    p_apply.add_argument("--limit", type=int, default=None, help="Max advertisers to process this run.")
    p_apply.add_argument("--min-delay", type=float, default=2.5, help="Min seconds between advertisers.")
    p_apply.add_argument("--max-delay", type=float, default=5.0, help="Max seconds between advertisers.")
    p_apply.add_argument("--filter", default=None, help="Only process names containing this substring.")
    p_apply.add_argument("--screenshot-on-error", action="store_true")
    p_apply.set_defaults(func=_cmd_apply)

    p_status = sub.add_parser("status", help="Show progress summary from state.json.")
    p_status.set_defaults(func=_cmd_status)

    p_reset = sub.add_parser("reset-errors", help="Reset error entries back to pending.")
    p_reset.set_defaults(func=_cmd_reset_errors)

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))
