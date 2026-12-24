"""Allow running via `python -m fb_list_optout`."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
