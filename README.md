# fb-list-optout

A small, resumable Windows CLI tool that walks through the advertisers in your Facebook **Accounts Center → Ad preferences → Audience-based advertising** and disables **List usage → Showing ads to you using a list → "Don't allow"** for each one.

It drives a real, visible **Microsoft Edge** (or Chrome) window via Playwright + Chrome DevTools Protocol (CDP, port `9222`), so you sign in manually once—no passwords, cookies, or tokens are ever stored or read by this tool.

> **Disclaimer:** Automating interactions with Facebook's UI—even on your own privacy settings—is at your own risk and may trigger temporary rate limits or security checkpoints. This tool runs visibly with conservative randomized delays, supports small `--limit` batches, and immediately stops if it detects a login wall, CAPTCHA, or checkpoint.

## Requirements

- Windows 10/11
- **Python 3.11+** (on `PATH`)
- **Microsoft Edge** (preinstalled on Windows) or **Google Chrome**

## Quick Start (PowerShell)

```powershell
# Clone the repo and move into it
git clone https://github.com/toupeiro/fb-list-optout.git
cd fb-list-optout

# 1. Launch Edge with a dedicated local profile and remote debugging on port 9222
#    (First run automatically creates .venv and installs dependencies)
.\run.ps1 launch

# 2. Log in to Facebook manually in the opened Edge window.
#    It opens: https://accountscenter.facebook.com/ads/audience_based_advertising
#    (You can also get there via: Settings -> Accounts Center -> Ad preferences ->
#     Manage info -> Audience-based advertising)

# 3. Scan and record advertisers into your local state.json (read-only)
#    Automatically clicks "See more" to capture the full list.
.\run.ps1 scan

# 4. Preview what would be toggled without clicking anything
.\run.ps1 apply --dry-run --limit 5

# 5. Toggle "Don't allow" in conservative batches (resumable!)
.\run.ps1 apply --limit 25

# 6. Check progress anytime
.\run.ps1 status
```

## Useful Flags

| Command / Flag | Description |
| :--- | :--- |
| `.\run.ps1 launch --browser chrome` | Use Google Chrome instead of Microsoft Edge. |
| `.\run.ps1 --port 9333 <cmd>` | Use a different local CDP debugging port (default: `9222`). |
| `.\run.ps1 probe` | Read-only dump of visible headings, buttons, and links on the active tab. |
| `.\run.ps1 apply --min-delay 3 --max-delay 6` | Customize randomized delay (seconds) between advertisers. |
| `.\run.ps1 apply --filter "acme"` | Only process advertisers whose name contains `"acme"`. |
| `.\run.ps1 apply --screenshot-on-error` | Save diagnostic PNGs to `logs\screenshots\` when an entry errors. |
| `.\run.ps1 reset-errors` | Move `error` entries back to `pending` so you can retry them. |

## Privacy & Local Files

Everything personal stays strictly on your machine (and is excluded via `.gitignore`):

- `.browser-profile/` — dedicated local Edge/Chrome profile for your manual login.
- `state.json` — your discovered advertiser list and progress checkpoint (updated atomically after every advertiser).
- `logs/` — structured JSONL run logs and optional error screenshots.

To start completely fresh, delete `state.json` (and `.browser-profile/` if you want to clear the browser session).

## Development & Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

All tests run locally against mock HTML fixtures and never touch Facebook.

## License

MIT — see [LICENSE](LICENSE).

## Support

If you find this tool helpful and would like to contribute toward the time and resources to keep it updated, your support is graciously appreciated: [Support on Venmo](https://venmo.com/code?user_id=3502890031253135808&created=1798187353).
