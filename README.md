# Strava Kudos

A Python automation script that uses Playwright to log into Strava, scroll through your dashboard feed, and give kudos to un-kudosed activities.

## Features

- **Automated Login & Session Reuse**: Logs in with credentials from `.env` and saves browser state to `state.json` so subsequent runs go straight to `/dashboard` when the session is still valid.
- **Stealth & Human-Like Pacing**: Uses `playwright-stealth`, randomized typing/click delays, and mouse movement before interactions. Media files are blocked to avoid player crashes.
- **Iterative Infinite-Scroll Scanning**: Dynamically scrolls the dashboard feed to load older batches instead of doing a fixed number of scrolls, pinning each processed button in the DOM so lazy-loaded or re-rendered entries aren't skipped or double-counted.
- **Accurate Kudos Detection**: Classifies each button using Strava's DOM attributes (`unfilled_kudos` + `Give kudos` / `Be the first to give kudos!` vs. `filled_kudos`), skips non-actionable `View all kudos` / disabled buttons, and dismisses stray portal overlays with `Escape` before retrying failed clicks.
- **Configurable Stop Limits**: Bounds each run by scroll rounds, consecutive already-given activities, stalled scrolls, and an optional hard cap on kudos given.
- **Dry-Run & Headless Modes**: Preview what would be kudosed without clicking (`--dry-run`) or run in the background (`--headless`).
- **Logging & Debug Artifacts**: Logs per-activity actions, stop reasons, and a button-attribute breakdown to both stdout and a log file (`strava_kudos.log` by default), and saves screenshots/HTML dumps on errors.

## Prerequisites

- Python 3.9+
- `pip`

## Installation

1. **Clone the repository**:
   ```bash
   git clone https://github.com/herrsergio/strava-kudos
   cd strava-kudos
   ```

2. **Create and activate a virtual environment** (recommended):
   ```bash
   python -m venv .venv
   source .venv/bin/activate  # On Windows: .venv\Scripts\activate
   ```

3. **Install dependencies**:
   ```bash
   pip install -r requirements.txt
   ```

4. **Install Playwright's Chromium browser**:
   ```bash
   playwright install chromium
   ```

## Configuration

### Credentials (`.env`)

1. Copy the template file to create your local `.env`:
   ```bash
   cp .env.template .env
   ```

2. Fill in your Strava credentials:
   ```ini
   STRAVA_EMAIL=your_email@example.com
   STRAVA_PASSWORD=your_password
   ```

> **Important (Login Method):** Strava's login page now defaults to sending a one-time verification code to your registered email, while still offering an option to log in with a password. **Do not enable or switch to email-code login** on your account — once enabled, you will need to raise a support ticket with Strava to re-enable password login. This script expects password login and automatically selects **"Use password instead"** / **"Log in with password"** during login.

### Feed Scanning & Limit Constants

You can tune the limits directly at the top of [main.py](main.py):

| Constant | Default | Description |
| --- | --- | --- |
| `MAX_KUDOS_PER_RUN` | `15` | Hard cap on kudos given per run (`None` for unlimited). |
| `MAX_SCROLL_ATTEMPTS` | `15` | Maximum number of scroll rounds to load older feed batches. |
| `MAX_CONSECUTIVE_ALREADY_GIVEN` | `15` | Stop after seeing this many already-kudosed entries in a row (`None` to disable). |
| `MAX_STALLED_SCROLLS` | `3` | Stop after this many consecutive scrolls load no new content. |
| `CLICK_TIMEOUT_MS` | `8000` | Per-click timeout in milliseconds (prevents long stalls on overlays). |
| `SCROLL_WAIT_TIMEOUT_S` | `6.0` | Max seconds to poll for new feed items after each scroll. |
| `SCROLL_POLL_INTERVAL_S` | `0.5` | Seconds between polls while waiting for feed growth. |

## Usage

### CLI Options

| Flag | Default | Description |
| --- | --- | --- |
| `--headless` | Off (visible) | Run Chromium in headless mode for background/scheduled execution. |
| `--dry-run` | Off | Scroll and classify kudos buttons without clicking them, then print a summary and attribute breakdown. |
| `--log-file <path>` | `strava_kudos.log` | Path to the log file. |

### Examples

Run in visible mode (opens a browser window so you can watch or intervene manually if needed):

```bash
python main.py
```

Preview what the script finds and would kudos without clicking anything:

```bash
python main.py --dry-run --headless
```

Run in the background with a custom log file:

```bash
python main.py --headless --log-file cron.log
```

### How It Works

1. Launches Chromium with stealth flags and loads `state.json` if it exists.
2. Opens `/dashboard` directly if the saved session is valid; otherwise runs the login flow (handling cookie banners, selecting **"Use password instead"** / **"Log in with password"** rather than the email verification code option, and retrying on errors) and saves `state.json`.
3. Waits for `.dashboard-mfe` and at least one `button[data-testid="kudos_button"]` to render.
4. Iteratively classifies and processes unseen kudos buttons, scrolling to load more feed batches until one of the stop limits is reached.
5. Logs a summary (total seen, given / would-give, already given, skipped, failed, scroll rounds, and stop reason) along with a breakdown of observed button attributes.

### Scheduling with Cron (Optional)

Example cron entry to run every few hours using the virtual environment:

```cron
0 */3 * * * cd /path/to/strava-kudos && .venv/bin/python main.py --headless --log-file cron.log
```

> **Tip:** Run `python main.py` in visible mode once first so `state.json` is populated with a valid session before scheduling headless runs.

## Troubleshooting

If a run fails or finds no activities, check these generated files:

- **Logs**: `strava_kudos.log` (or the path passed to `--log-file`) contains full action logs, browser console warnings, and page errors.
- **Screenshots**:
  - `error.png`: General unhandled error screenshot.
  - `error_page_attempt_1.png`–`3.png`: Unexpected login error retries.
  - `login_failed.png` / `login_error.png`: Failures during password submission.
- **HTML dumps**:
  - `debug_page.html`: Page HTML when the password field isn't found or login times out.
  - `feed_load_fail.html`: Page HTML when `.dashboard-mfe` or kudos buttons fail to appear.
  - `empty_feed_debug.html`: Page HTML when zero kudos buttons are found at scan start.

On an unhandled exception, the script keeps the browser open for **300 seconds** so you can log in manually (in visible mode) and saves `state.json` afterward.

If Strava changes its UI and buttons stop being recognized, run with `--dry-run` and check the `Button attribute breakdown:` section in the log to see the current `title`, `svg data-testid`, and `aria-pressed` values.

> **Disclaimer:** Automating interactions with Strava may violate their Terms of Service. Use responsibly and keep `MAX_KUDOS_PER_RUN` conservative.
