import os
import argparse
import logging
import sys
import time
import random
from playwright.sync_api import sync_playwright, TimeoutError
from playwright_stealth import Stealth
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

EMAIL = os.getenv("STRAVA_EMAIL")
PASSWORD = os.getenv("STRAVA_PASSWORD")

# Feed scanning and kudos limits
MAX_SCROLL_ATTEMPTS = 15            # Max scroll rounds to load older feed batches
MAX_CONSECUTIVE_ALREADY_GIVEN = 15  # Stop after this many already-kudosed entries in a row (None to disable)
MAX_STALLED_SCROLLS = 3             # Stop after this many consecutive scrolls load no new content
MAX_KUDOS_PER_RUN = 22              # Optional hard cap on kudos given per run (e.g., 15)
CLICK_TIMEOUT_MS = 8000             # Per-click timeout to avoid 30s stalls on overlays
SCROLL_WAIT_TIMEOUT_S = 6.0         # Max seconds to wait for new feed items after scrolling
SCROLL_POLL_INTERVAL_S = 0.5        # Poll interval while waiting for feed growth


def wait_for_feed(page):
    """Wait for the Strava dashboard feed and at least one kudos button to render."""
    try:
        logging.info("Waiting for feed container...")
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            logging.info("networkidle wait timed out; continuing to check feed container.")

        page.wait_for_selector(".dashboard-mfe", timeout=15000)
        time.sleep(2)  # Allow React to finish hydrating

        feed_html = page.inner_html(".dashboard-mfe")
        if not feed_html.strip():
            logging.error("CRITICAL: .dashboard-mfe is empty! React failed to render.")

        page.wait_for_selector('button[data-testid="kudos_button"]', timeout=15000)
        return True
    except Exception as e:
        logging.warning(f"Warning: Feed might not have loaded correctly: {e}")
        with open("feed_load_fail.html", "w", encoding="utf-8") as f:
            f.write(page.content())
        return False


def setup_logging(log_file):
    # Create a custom logger
    logger = logging.getLogger()
    logger.setLevel(logging.INFO)

    # Create formatters and add it to handlers
    formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')

    # Create handler for file
    file_handler = logging.FileHandler(log_file)
    file_handler.setLevel(logging.INFO)
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    # Create handler for console (stream)
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)

def login(page, retry_count=0):
    logging.info(f"Navigating to Strava login page... (Retry count: {retry_count})")
    
    # Debug: Check webdriver property to verify stealth
    try:
        is_webdriver = page.evaluate("navigator.webdriver")
        logging.info(f"navigator.webdriver: {is_webdriver}")
    except Exception as e:
        logging.warning(f"Could not check navigator.webdriver: {e}")

    page.goto("https://www.strava.com/login")

    # Apply stealth to avoid bot detection
    stealth = Stealth(media_codecs=False) # Disable specific codec evasion if it causes issues, but keep others
    stealth.apply_stealth_sync(page)
    
    # Re-check after stealth
    try:
        is_webdriver = page.evaluate("navigator.webdriver")
        logging.info(f"navigator.webdriver after stealth: {is_webdriver}")
    except Exception as e:
        logging.warning(f"Could not check navigator.webdriver: {e}")

    # Block media resources to prevent video player crash (TypeError: setMuted)
    page.route("**/*.{mp4,webm,mp3,wav,ogg}", lambda route: route.fulfill(status=200, body=b""))

    # Handle Cookie Banner automatically whenever it appears
    # This is much more robust for banners that appear late
    # Handle Cookie Banner manually
    # This is more robust than add_locator_handler which can get stuck waiting for the element to hide
    def handle_cookie_banner(page):
        time.sleep(2)
        logging.info("Checking for cookie banner...")
        try:
            # Strava often uses a "Accept All" button in a modal
            # Selectors based on common cookie banner text
            cookie_btn = page.locator("button:has-text('Accept All'), button:has-text('Accept Cookies'), #onetrust-accept-btn-handler, #CybotCookiebotDialogBodyLevelButtonLevelOptinAllowAll")
            if cookie_btn.count() > 0 and cookie_btn.first.is_visible(timeout=2000):
                logging.info(f"Cookie banner detected. Accepting...")
                cookie_btn.first.click()
                logging.info("Cookie banner accepted.")
                time.sleep(1) # Wait for banner to disappear
            else:
                logging.info("No cookie banner found or already accepted.")
        except Exception as e:
            logging.info(f"Cookie banner check skipped or failed: {e}")

    time.sleep(2)
    handle_cookie_banner(page)

    # Email submission loop with retries
    max_retries = 3
    for attempt in range(max_retries):
        logging.info(f"Email submission attempt {attempt + 1}/{max_retries}")

        logging.info("Filling email...")
        # Wait for email field
        # Strava login page often has two email fields (desktop/mobile), we need the visible one
        email_selector = "input[name='email']:visible"
        try:
            page.wait_for_selector(email_selector, timeout=5000)
        except Exception:
            logging.warning("Email selector not found immediately, trying to recover or just continuing...")

        # Human-like typing for email
        try:
            logging.info("Waiting before submitting...")
            # EXTRA DELAY FOR STEALTH
            time.sleep(random.uniform(3.0, 6.0))
            
            email_field = page.locator(email_selector)
            email_field.click()
            # Clear field just in case it is a retry and something is there (though page reload usually clears it)
            email_field.clear()
            # Use press_sequentially for reliable typing
            email_field.press_sequentially(EMAIL, delay=random.randint(100, 300)) # Slower typing
            logging.info("Email field filled.")
        except Exception as e:
            logging.error(f"Error interacting with email field: {e}")

        logging.info("Waiting before submitting...")
        time.sleep(2)

        logging.info("Pressing Enter to submit email...")
        page.keyboard.press("Enter")

        # Check for "Unexpected error" which often happens with bots
        try:
            page.wait_for_load_state("networkidle", timeout=3000)
        except:
            pass

        # Check if error message is present
        if "An unexpected error occurred. Please try again." in page.locator("body").text_content():
            logging.error(f"CRITICAL: 'Unexpected error' detected on attempt {attempt + 1}!")
            page.screenshot(path=f"error_page_attempt_{attempt + 1}.png")

            if attempt < max_retries - 1:
                # Retry logic: refresh and try again
                logging.info("Refreshing and retrying...")
                page.reload()
                page.wait_for_load_state("domcontentloaded")
                time.sleep(2)
                handle_cookie_banner(page)
                continue
            else:
                logging.error("Max retries reached for email submission.")
        else:
            logging.info("Email submitted successfully (no known error detected).")
            break

    # Wait for "Use password instead" button
    logging.info("Waiting for 'Use password instead' button...")
    try:
        # Wait up to 10 seconds for the button to appear
        # Use :visible to ensure we don't pick up hidden mobile buttons
        password_choice_btn = page.locator("button:has-text('Use password instead'):visible, button:has-text('Log in with password'):visible")
        password_choice_btn.first.wait_for(state="visible", timeout=10000)
        logging.info("Found 'Use password instead' button. Clicking...")
        time.sleep(random.uniform(1.0, 2.0))
        password_choice_btn.first.click()
        # Removed wait_for_load_state("networkidle") as it causes unnecessary timeouts
    except Exception as e:
        logging.info(f"'Use password instead' button not found or timed out: {e}")
        logging.info("Checking if we are already on the password screen...")

    logging.info("Waiting for password field...")
    # Use a more specific selector for the password input on the password page
    # The previous page might still be in DOM, so we ensure we get the visible one
    password_selector = "input[name='password']:visible"
    try:
        time.sleep(2)
        page.wait_for_selector(password_selector, timeout=10000)

        logging.info("Filling password...")
        # Human-like typing for password
        password_field = page.locator(password_selector)
        password_field.click()
        password_field.press_sequentially(PASSWORD, delay=100)

        # Trigger input events to ensure the form detects the value
        page.locator(password_selector).dispatch_event("input")
        page.locator(password_selector).dispatch_event("change")

        # Random delay and mouse movement
        time.sleep(random.uniform(1.0, 2.0))
        page.mouse.move(random.randint(0, 500), random.randint(0, 500))
        time.sleep(random.uniform(0.5, 1.0))

        logging.info("Logging in...")
        # The login button on the password page is usually type="submit"
        submit_btn = page.locator("button[type='submit']:visible")

        # Check if enabled
        if not submit_btn.is_enabled():
            logging.info("Submit button disabled. Trying to enable it...")
            page.keyboard.press("Tab")
            time.sleep(2)
            page.keyboard.press("Enter")
        else:
            # Move mouse to button before clicking
            box = submit_btn.bounding_box()
            if box:
                page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
                time.sleep(random.uniform(1.0, 2.0))
            submit_btn.click()

        # Check for immediate error after submission
        # Wait a bit for server response
        time.sleep(2)

        try:
            # Check for specific "Unexpected error" that redirects to email page
            if "An unexpected error occurred. Please try again." in page.locator("body").text_content():
                logging.error("CRITICAL: 'Unexpected error' detected after password submission.")
                if retry_count < 3:
                    logging.info(f"Retrying full login sequence (Retry {retry_count + 1})...")
                    return login(page, retry_count=retry_count + 1)
                else:
                    raise Exception("Max retries reached for unexpected login error.")
        except Exception as e:
            if "Max retries reached" in str(e):
                raise e
            pass

        try:
            error_msg = page.locator("#flashMessage")
            if error_msg.is_visible():
                text = error_msg.text_content()
                logging.error(f"Login failed with error: {text}")
        except Exception:
            pass

        # Wait for navigation to dashboard
        try:
            page.wait_for_url("**/dashboard", timeout=20000, wait_until="domcontentloaded")
        except Exception:
            logging.warning("Warning: Login navigation timed out. Checking if we are on dashboard...")
            if "Dashboard" in page.title():
                logging.info("We are on the dashboard. Proceeding.")
            else:
                raise

        logging.info("Successfully logged in!")

        logging.info(f"User Agent: {page.evaluate('navigator.userAgent')}")
        wait_for_feed(page)

    except TimeoutError:
        logging.error("Password field not found or login failed. Dumping page content.")
        with open("debug_page.html", "w", encoding="utf-8") as f:
            f.write(page.content())
        page.screenshot(path="login_failed.png")
        raise
    except Exception as e:
        logging.error(f"An error occurred during password submission: {e}")
        page.screenshot(path="login_error.png")
        raise

def classify_kudos_button(button):
    """Inspect a kudos button in one evaluate call and return (status, info)."""
    info = button.evaluate("""(el) => {
        const svg = el.querySelector('svg');
        return {
            title: (el.getAttribute('title') || '').trim(),
            ariaLabel: (el.getAttribute('aria-label') || '').trim(),
            ariaPressed: el.getAttribute('aria-pressed'),
            disabled: !!el.disabled,
            svgTestId: svg ? (svg.getAttribute('data-testid') || '') : '',
            html: el.innerHTML || '',
        };
    }""")
    title_lower = info["title"].lower()
    aria_lower = info["ariaLabel"].lower()
    svg_id = info["svgTestId"].lower()

    # Already given indicators (current Strava DOM + legacy fill-orange fallback)
    if (
        svg_id == "filled_kudos"
        or "fill-orange" in info["html"]
        or info["ariaPressed"] == "true"
    ):
        return "already_given", info

    # Buttons that open the kudos modal/list instead of giving kudos, or are disabled
    if info["disabled"] or "view all kudos" in title_lower:
        return "not_actionable", info

    # Explicitly actionable buttons
    if (
        "give kudos" in title_lower
        or "first to give kudos" in title_lower
        or "give kudos" in aria_lower
        or svg_id == "unfilled_kudos"
    ):
        return "actionable", info

    return "unknown", info


def dismiss_overlays(page):
    """Dismiss Strava base-ui portal popovers/modals that can intercept clicks."""
    try:
        if page.locator("[data-base-ui-portal]").count() > 0:
            logging.info("Detected overlay portal; pressing Escape to dismiss...")
            page.keyboard.press("Escape")
            time.sleep(0.3)
    except Exception:
        pass


def scroll_for_more(page, prev_height, prev_total):
    """Scroll to the bottom of the feed and poll until new content loads or times out."""
    # Move mouse into the feed container so wheel events never fire at (0, 0)
    try:
        feed = page.locator(".dashboard-mfe")
        box = feed.bounding_box() if feed.count() > 0 else None
        if box:
            page.mouse.move(box["x"] + box["width"] / 2, min(box["y"] + box["height"] / 2, 500))
        else:
            page.mouse.move(640, 360)
    except Exception:
        pass

    # Scroll the last feed entry into view if present, then jump to bottom and nudge wheel
    try:
        entries = page.locator('[data-testid="web-feed-entry"]')
        if entries.count() > 0:
            entries.last.scroll_into_view_if_needed(timeout=3000)
    except Exception:
        pass

    try:
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    except Exception:
        pass

    try:
        page.mouse.wheel(0, 1200)
    except Exception:
        pass

    deadline = time.monotonic() + SCROLL_WAIT_TIMEOUT_S
    new_height = prev_height
    new_total = prev_total
    while time.monotonic() < deadline:
        time.sleep(SCROLL_POLL_INTERVAL_S)
        try:
            new_height = page.evaluate("document.body.scrollHeight")
            new_total = page.locator('button[data-testid="kudos_button"]').count()
        except Exception:
            break
        if new_height > prev_height or new_total > prev_total:
            return new_height, new_total, True

    return new_height, new_total, False


def give_kudos(
    page,
    dry_run=False,
    max_kudos=MAX_KUDOS_PER_RUN,
    max_scroll_attempts=MAX_SCROLL_ATTEMPTS,
    max_consecutive_already_given=MAX_CONSECUTIVE_ALREADY_GIVEN,
    max_stalled_scrolls=MAX_STALLED_SCROLLS,
):
    mode_label = "[DRY RUN] " if dry_run else ""
    logging.info(
        f"{mode_label}Scanning feed for activities "
        f"(max_scroll_attempts={max_scroll_attempts}, "
        f"max_consecutive_already_given={max_consecutive_already_given}, "
        f"max_stalled_scrolls={max_stalled_scrolls}, "
        f"max_kudos={max_kudos})..."
    )

    unseen_selector = 'button[data-testid="kudos_button"]:not([data-kudos-bot-seen="1"])'
    all_selector = 'button[data-testid="kudos_button"]'

    total_seen = 0
    kudos_given = 0
    would_give = 0
    already_given = 0
    not_actionable = 0
    unknown_count = 0
    failed_count = 0
    consecutive_already_given = 0
    scroll_attempts = 0
    stalled_scrolls = 0
    stop_reason = "completed"
    attr_breakdown = {}

    if page.locator(all_selector).count() == 0:
        logging.warning("Warning: No kudos buttons found initially. Dumping page to empty_feed_debug.html")
        with open("empty_feed_debug.html", "w", encoding="utf-8") as f:
            f.write(page.content())

    while True:
        unseen_buttons = page.locator(unseen_selector)
        batch_count = unseen_buttons.count()

        if batch_count > 0:
            logging.info(
                f"{mode_label}Scroll round {scroll_attempts}: "
                f"processing {batch_count} newly discovered kudos buttons "
                f"(seen so far: {total_seen})."
            )

            for _ in range(batch_count):
                if max_kudos is not None and (would_give if dry_run else kudos_given) >= max_kudos:
                    stop_reason = f"reached max_kudos ({max_kudos})"
                    break

                current_unseen = page.locator(unseen_selector)
                if current_unseen.count() == 0:
                    break

                total_seen += 1
                idx = total_seen

                try:
                    # Mark and pin this exact element so lazy Playwright locators never shift
                    current_unseen.first.evaluate(
                        "(el, id) => {"
                        " el.setAttribute('data-kudos-bot-seen', '1');"
                        " el.setAttribute('data-kudos-bot-id', String(id));"
                        "}",
                        idx,
                    )
                    button = page.locator(
                        f'button[data-testid="kudos_button"][data-kudos-bot-id="{idx}"]'
                    )
                    status, info = classify_kudos_button(button)
                    attr_key = (
                        f"title={info['title'] or '<empty>'}"
                        f" | svg={info['svgTestId'] or '<none>'}"
                        f" | pressed={info['ariaPressed']}"
                    )
                    attr_breakdown[attr_key] = attr_breakdown.get(attr_key, 0) + 1

                    if status == "already_given":
                        already_given += 1
                        consecutive_already_given += 1
                        logging.info(
                            f"{mode_label}Activity {idx}: Kudos already given "
                            f"(consecutive: {consecutive_already_given}, {attr_key})."
                        )
                        if (
                            max_consecutive_already_given is not None
                            and consecutive_already_given >= max_consecutive_already_given
                        ):
                            stop_reason = (
                                f"reached max_consecutive_already_given "
                                f"({max_consecutive_already_given})"
                            )
                            break
                        continue

                    if status == "not_actionable":
                        not_actionable += 1
                        logging.info(
                            f"{mode_label}Activity {idx}: Skipping non-actionable button ({attr_key})."
                        )
                        continue

                    if status == "unknown":
                        unknown_count += 1
                        logging.warning(
                            f"{mode_label}Activity {idx}: Skipping unrecognized kudos button ({attr_key})."
                        )
                        continue

                    # Actionable button
                    consecutive_already_given = 0
                    button.scroll_into_view_if_needed(timeout=CLICK_TIMEOUT_MS)

                    if dry_run:
                        would_give += 1
                        logging.info(f"[DRY RUN] Activity {idx}: Would give kudos ({attr_key}).")
                        continue

                    time.sleep(random.uniform(0.5, 1.0))
                    try:
                        button.click(timeout=CLICK_TIMEOUT_MS)
                    except Exception as first_err:
                        logging.warning(
                            f"Activity {idx}: Initial click failed ({first_err}). "
                            "Dismissing overlays and retrying once..."
                        )
                        dismiss_overlays(page)
                        button.scroll_into_view_if_needed(timeout=CLICK_TIMEOUT_MS)
                        button.click(timeout=CLICK_TIMEOUT_MS)

                    logging.info(f"Activity {idx}: Gave kudos!")
                    kudos_given += 1
                    time.sleep(random.uniform(0.5, 1.5))  # Random delay between clicks

                except Exception as e:
                    failed_count += 1
                    logging.error(f"{mode_label}Error processing activity {idx}: {e}")
                    dismiss_overlays(page)

            if stop_reason != "completed":
                break
            continue

        # No unseen buttons left in the current DOM; try scrolling for more
        if scroll_attempts >= max_scroll_attempts:
            stop_reason = f"reached max_scroll_attempts ({max_scroll_attempts})"
            break

        if stalled_scrolls >= max_stalled_scrolls:
            stop_reason = f"no new activities loaded after {max_stalled_scrolls} stalled scrolls"
            break

        scroll_attempts += 1
        try:
            prev_height = page.evaluate("document.body.scrollHeight")
            prev_total = page.locator(all_selector).count()
        except Exception as e:
            stop_reason = f"failed reading page scroll state: {e}"
            break

        logging.info(
            f"{mode_label}Scrolling for more activities "
            f"(round {scroll_attempts}/{max_scroll_attempts}, "
            f"height={prev_height}, buttons={prev_total})..."
        )
        new_height, new_total, loaded_more = scroll_for_more(page, prev_height, prev_total)
        height_delta = new_height - prev_height
        button_delta = new_total - prev_total

        if loaded_more:
            stalled_scrolls = 0
            logging.info(
                f"{mode_label}Scroll round {scroll_attempts} loaded more content "
                f"(height +{height_delta}px, buttons +{button_delta}, total={new_total})."
            )
            time.sleep(random.uniform(0.8, 1.5))
        else:
            stalled_scrolls += 1
            logging.info(
                f"{mode_label}Scroll round {scroll_attempts} stalled "
                f"({stalled_scrolls}/{max_stalled_scrolls}, "
                f"height={new_height}, total={new_total})."
            )

    logging.info(
        f"{mode_label}Finished! Stop reason: {stop_reason}. "
        f"Summary: seen={total_seen}, "
        f"{'would_give=' + str(would_give) if dry_run else 'given=' + str(kudos_given)}, "
        f"already_given={already_given}, not_actionable={not_actionable}, "
        f"unknown={unknown_count}, failed={failed_count}, "
        f"scroll_rounds={scroll_attempts}."
    )
    if attr_breakdown:
        logging.info(f"{mode_label}Button attribute breakdown:")
        for key, count in sorted(attr_breakdown.items(), key=lambda kv: (-kv[1], kv[0])):
            logging.info(f"  {count}x {key}")

def main():
    parser = argparse.ArgumentParser(description="Strava Kudos Script")
    parser.add_argument("--headless", action="store_true", help="Run in headless mode")
    parser.add_argument("--dry-run", action="store_true", help="Scroll and log kudos buttons without clicking them")
    parser.add_argument("--log-file", default="strava_kudos.log", help="Path to the log file (default: strava_kudos.log)")
    args = parser.parse_args()

    setup_logging(args.log_file)

    with sync_playwright() as p:
        # Launch browser (headless=False for debugging/visibility as requested)
        browser = p.chromium.launch(
            headless=args.headless,
            args=[
                "--enable-unsafe-swiftshader",
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-setuid-sandbox",
                "--disable-infobars",
                "--window-position=0,0",
                "--ignore-certifcate-errors",
                "--ignore-certifcate-errors-spki-list",
            ]
        )
        
        # Load storage state if exists
        state_file = "state.json"
        storage_state = state_file if os.path.exists(state_file) else None
        
        if storage_state:
            logging.info(f"Loading session from {state_file}")
        else:
            logging.info("No existing session found. Starting fresh.")

        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36",
            storage_state=storage_state,
            viewport={"width": 1280, "height": 720},
            locale="en-US",
            timezone_id="America/New_York"
        )
        page = context.new_page()

        # Debug: Listen for console logs immediately
        page.on("console", lambda msg: logging.info(f"CONSOLE: {msg.type}: {msg.text}"))
        page.on("pageerror", lambda exc: logging.error(f"PAGE ERROR: {exc}"))

        try:
            # Login only if needed (though existing login function navigates to login page, 
            # if we have cookies we might be redirected to dashboard or we can check)
            
            # For now, we run login() which handles the flow. 
            # If cookies are valid, accessing /login might redirect or show different UI.
            # Ideally we check /dashboard first? 
            # Let's keep it simple: try to go to dashboard first if we have state.
            
            if storage_state:
                logging.info("Trying to access dashboard directly with saved state...")
                page.goto("https://www.strava.com/dashboard")
                time.sleep(3)
                if "Log In" not in page.title() and "Login" not in page.title() and page.url.endswith("/dashboard"):
                     logging.info("Session is valid! Skipping login.")
                     wait_for_feed(page)
                else:
                     logging.info("Session expired or invalid. Proceeding to login.")
                     login(page)
            else:
                login(page)
            
            # SAVE STATE after successful login (or interaction)
            logging.info(f"Saving session to {state_file}...")
            context.storage_state(path=state_file)
            
            give_kudos(page, dry_run=args.dry_run)

            # Finished successfully
            logging.info("Process completed successfully.")

        except Exception as e:
            logging.error(f"An error occurred: {e}")
            page.screenshot(path="error.png")

            # Keep browser open on error too to allow manual login
            logging.info("An error occurred. Keeping browser open for 300s. PLEASE LOG IN MANUALLY NOW.")
            time.sleep(300)
            
            # Save state after the wait, assuming user logged in
            try:
                logging.info(f"Saving session to {state_file} after manual intervention...")
                context.storage_state(path=state_file)
            except Exception as save_err:
                logging.error(f"Failed to save state: {save_err}")
                
        finally:
            browser.close()

if __name__ == "__main__":
    main()
