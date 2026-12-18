import sys
import os
import time

# Fix UTF-8 encoding for Linux console
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

# Ensure workspace root is in sys.path
workspace_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if workspace_dir not in sys.path:
    sys.path.insert(0, workspace_dir)

from checker import run_checker_once, launch_browser, load_notified, load_config
import telegram_control

ITERATIONS = 10
INTERVAL_SECONDS = 30


def main():
    print("🚀 Starting cloud check block (reads public starcineplex.com showtimes in Playwright)...")

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("❌ Playwright not found in cloud environment.")
        return

    with sync_playwright() as p:
        print("[*] Launching Playwright browser...")
        browser, page = launch_browser(p)
        telegram_control.register_bot_commands(load_config(include_bot_settings=False))
        try:
            notified_releases = load_notified()
            print(f"[*] Loaded {len(notified_releases)} previously alerted show(s).")
            for i in range(ITERATIONS):
                print(f"\n--- ⏱️ Cloud Iteration {i+1}/{ITERATIONS} ---")
                try:
                    if run_checker_once(notified_releases, page=page):
                        print("🎯 Matching shows are on sale (alerts go out only for new ones).")
                except Exception as e:
                    print(f"⚠️ Iteration {i+1} error: {e}")

                if i < ITERATIONS - 1:
                    time.sleep(INTERVAL_SECONDS)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
