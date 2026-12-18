import os
import sys
import time
import json
import re
from datetime import datetime, timedelta
from cineplex_api import StarCineplexClient, localized, SITE_URL, SHOWTIMES_URL
from notifier import Notifier
import telegram_control

ENV_FILE = ".env"
CONFIG_FILE = "config.json"

def load_env_file(filepath: str) -> dict:
    env_vars = {}
    if os.path.exists(filepath):
        with open(filepath, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith('#') or '=' not in line:
                    continue
                key, val = line.split('=', 1)
                env_vars[key.strip()] = val.strip().strip('"').strip("'")
    return env_vars

def load_config(include_bot_settings: bool = True) -> dict:
    """Settings from config.json, then .env / environment, then (unless disabled) the Telegram bot's overrides."""
    config = {}
    if os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
            try:
                config.update(json.load(f))
            except Exception:
                pass

    env_vars = load_env_file(ENV_FILE)

    def get_var(key, default=""):
        val = os.environ.get(key)
        if val is not None and val.strip():
            return val.strip()
        val = env_vars.get(key)
        if val is not None and val.strip():
            return val.strip()
        return default

    checker_enabled = get_var("CHECKER_ENABLED")
    if checker_enabled:
        config["CHECKER_ENABLED"] = checker_enabled

    movies = get_var("TARGET_MOVIES")
    if movies:
        config["target_movies"] = [m.strip() for m in movies.split(",") if m.strip()]

    dates = get_var("TARGET_DATES")
    if dates:
        config["target_dates"] = [d.strip() for d in dates.split(",") if d.strip()]

    locations = get_var("TARGET_LOCATIONS")
    if locations:
        config["target_locations"] = [l.strip() for l in locations.split(",") if l.strip()]

    interval = get_var("CHECK_INTERVAL_SECONDS")
    if interval:
        try:
            config["check_interval_seconds"] = int(interval)
        except ValueError:
            pass

    sound = get_var("SOUND_ALERT")
    if sound:
        config["sound_alert"] = str(sound).lower() in ("true", "1", "yes")

    desktop = get_var("DESKTOP_NOTIFICATION")
    if desktop:
        config["desktop_notification"] = str(desktop).lower() in ("true", "1", "yes")

    webhook = get_var("WEBHOOK_URL")
    if webhook:
        config["webhook_url"] = webhook

    tg_token = get_var("TELEGRAM_BOT_TOKEN")
    if tg_token:
        config["telegram_bot_token"] = tg_token

    tg_chat = get_var("TELEGRAM_CHAT_ID")
    if tg_chat:
        config["telegram_chat_id"] = tg_chat

    if include_bot_settings:
        telegram_control.apply_overrides(config)

    return config

def normalize_title(t: str) -> str:
    """Removes spaces and punctuation for robust movie title matching."""
    # Keep letters of any script (titles also come in Bangla), drop the rest.
    return re.sub(r'[\W_]', '', str(t)).lower()

def is_movie_match(movie_title: str, target_movies: list) -> bool:
    if not target_movies or "ALL" in [m.upper() for m in target_movies]:
        return True
    norm_title = normalize_title(movie_title)
    if not norm_title:
        return False
    for target in target_movies:
        norm_target = normalize_title(target)
        if norm_target and (norm_target in norm_title or norm_title in norm_target):
            return True
    return False

def is_date_match(show_date_str: str, target_dates: list) -> bool:
    if not target_dates or "ALL" in [d.upper() for d in target_dates]:
        return True
    
    return show_date_str in [d.strip() for d in target_dates]

def is_location_match(venue: dict, target_locations: list) -> bool:
    """Match a venue by English/Bangla name, slug, short code or the old cineplexbd location id."""
    if not target_locations or "ALL" in [str(l).upper() for l in target_locations]:
        return True
    names = [localized(venue.get("name"), "en"), localized(venue.get("name"), "bn"), venue.get("slug", "")]
    names = [n.lower() for n in names if n]
    ids = {str(venue.get("shortCode", "")).lower(), str(venue.get("cineplexbdLocationId", "")).lower()}
    for target in target_locations:
        target_str = str(target).strip().lower()
        if not target_str:
            continue
        if target_str in ids or any(target_str in n for n in names):
            return True
    return False

def movie_titles(movie: dict) -> list:
    return [t for t in (localized(movie.get("title"), "en"), localized(movie.get("title"), "bn"), movie.get("slug", "")) if t]

def is_bookable(show: dict) -> bool:
    return str(show.get("status", "")).lower() == "selling" and int(show.get("availableSeats") or 0) > 0

_site_alert_sent = False

# Already-alerted (date, venue, movie) keys are kept in this file so a fresh process
# (each GitHub Actions run) does not repeat alerts. Override with NOTIFIED_STATE_FILE.
STATE_FILE = os.environ.get("NOTIFIED_STATE_FILE", "notified_state.json")

def load_notified(path: str = None) -> set:
    path = path or STATE_FILE
    try:
        with open(path, "r", encoding="utf-8") as f:
            keys = set(json.load(f))
    except FileNotFoundError:
        return set()
    except Exception as e:
        print(f"⚠️ Could not read {path} ({e}); starting with an empty alert history.")
        return set()
    # Drop shows more than a day in the past (the runner's clock may be UTC, not Dhaka time).
    cutoff = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
    return {k for k in keys if k[:10] >= cutoff}

def save_notified(keys: set, path: str = None):
    path = path or STATE_FILE
    try:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(sorted(keys), f, indent=1)
        os.replace(tmp, path)
    except Exception as e:
        print(f"⚠️ Could not save alert history to {path}: {e}")

def run_checker_once(notified_releases=None, page=None) -> bool:
    global _site_alert_sent
    if notified_releases is None:
        notified_releases = load_notified()

    base_config = load_config(include_bot_settings=False)
    checker_enabled = str(base_config.get("CHECKER_ENABLED", os.environ.get("CHECKER_ENABLED", "true"))).lower()
    if checker_enabled in ["false", "0", "off", "paused", "no", "disabled"]:
        print("⏸️ Ticket Checker is currently PAUSED. (Set CHECKER_ENABLED=true in GitHub Secrets/Vars or .env to resume.)")
        return False

    # Apply any /watch, /dates, /branches, /pause ... commands sent to the Telegram bot.
    telegram_control.poll_commands(base_config)
    config = telegram_control.apply_overrides(dict(base_config))
    if config.get("bot_paused"):
        print("⏸️ Paused from Telegram. Send /resume to the bot to start checking again.")
        return False

    if page is None:
        print("❌ A Playwright page is required: starcineplex.com only serves showtimes to a browser.")
        return False

    target_movies = config.get("target_movies", ["ALL"])
    target_dates = config.get("target_dates", ["ALL"])
    target_locations = config.get("target_locations", ["ALL"])

    notifier = Notifier(
        sound_alert=config.get("sound_alert", True),
        desktop_notification=config.get("desktop_notification", True),
        webhook_url=config.get("webhook_url", ""),
        telegram_bot_token=config.get("telegram_bot_token", ""),
        telegram_chat_id=config.get("telegram_chat_id", "")
    )

    snapshot = StarCineplexClient(page).fetch()
    if snapshot is None:
        print("⚠️ Could not read showtimes from starcineplex.com.")
        if not _site_alert_sent:
            _site_alert_sent = True
            try:
                notifier.send_site_error_alert()
            except Exception:
                pass
        return False
    _site_alert_sent = False

    # Group bookable shows by (venue, date, movie) so each release is announced once.
    groups = {}
    for show in snapshot.shows:
        venue = snapshot.venues.get(show.get("venueId"))
        movie = snapshot.movies.get(show.get("movieId"))
        show_date = show.get("date") or ""
        if not venue or not movie or not show_date or not is_bookable(show):
            continue
        if not is_location_match(venue, target_locations):
            continue
        if not is_date_match(show_date, target_dates):
            continue
        if not any(is_movie_match(t, target_movies) for t in movie_titles(movie)):
            continue
        groups.setdefault((venue["id"], show_date, movie["id"]), []).append(show)

    print(f"  📋 {len(snapshot.shows)} shows listed across {len(snapshot.venues)} venues; {len(groups)} match your targets.")

    new_matches = []
    for (venue_id, show_date, movie_id), shows in sorted(groups.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        venue = snapshot.venues[venue_id]
        movie = snapshot.movies[movie_id]
        movie_title = localized(movie.get("title"))
        loc_name = localized(venue.get("name"))
        showtimes = [f"{s.get('time')} {s.get('format')}" for s in sorted(shows, key=lambda s: s.get("time") or "")]
        seats = sum(int(s.get("availableSeats") or 0) for s in shows)
        print(f"  🎉 FOUND! Movie: '{movie_title}' | Location: '{loc_name}' | Date: '{show_date}' | {', '.join(showtimes)} | {seats} seats")

        match_key = f"{show_date}|{venue_id}|{movie_id}"
        if match_key not in notified_releases:
            new_matches.append({
                "key": match_key,
                "movie": movie_title,
                "date": show_date,
                "location": loc_name,
                "showtimes": showtimes,
                "seats": seats,
                "url": f"{SITE_URL}/movies/{movie.get('slug')}" if movie.get("slug") else SHOWTIMES_URL,
            })

    if new_matches:
        # Record before sending so a crash mid-send cannot cause a repeat storm next run.
        notified_releases.update(m["key"] for m in new_matches)
        save_notified(notified_releases)
        notifier.notify_releases(new_matches)
    elif groups:
        print("  🔕 All matches were already alerted.")

    if not groups:
        print("  ℹ️ No tickets released yet for target criteria.")

    return bool(groups)

def launch_browser(playwright):
    """Start headless Chromium and return (browser, page)."""
    browser = playwright.chromium.launch(
        headless=True,
        args=["--disable-blink-features=AutomationControlled", "--no-sandbox", "--disable-dev-shm-usage"],
    )
    context = browser.new_context(
        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        viewport={"width": 1920, "height": 1080},
    )
    page = context.new_page()
    page.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined});")
    return browser, page

def main():
    config = load_config()
    checker_enabled = str(config.get("CHECKER_ENABLED", os.environ.get("CHECKER_ENABLED", "true"))).lower()
    if checker_enabled in ["false", "0", "off", "paused", "no", "disabled"]:
        print("=====================================================")
        print(" ⏸️  Cineplex Ticket Checker is PAUSED")
        print("=====================================================")
        print("Set CHECKER_ENABLED=true in .env or GitHub Secrets to resume.\n")
        return

    check_interval = config.get("check_interval_seconds", 30)

    print("\n🎬 =====================================================")
    print("🎟️ STAR CINEPLEX AUTOMATED TICKET CHECKER INITIALIZED")
    print("=====================================================")
    print(f"🎯 Target Movie(s)   : {', '.join(config.get('target_movies', []))}")
    print(f"📅 Target Date(s)    : {', '.join(config.get('target_dates', []))}")
    print(f"📍 Target Location(s): {', '.join(map(str, config.get('target_locations', [])))}")
    if config.get("bot_paused"):
        print("⏸️ Paused from Telegram (send /resume to the bot)")
    print("🤖 Telegram commands: /watch, /dates, /branches, /status, /pause, /resume, /reset, /help")
    print(f"⏱️ Check Interval   : Every {check_interval} seconds")
    print("=====================================================\n")

    from playwright.sync_api import sync_playwright

    notified_releases = load_notified()
    check_count = 0

    with sync_playwright() as p:
        print("[*] Launching Playwright browser instance...")
        browser, page = launch_browser(p)
        try:
            while True:
                check_count += 1
                current_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                print(f"[{current_time}] 🔍 Check #{check_count}: Reading starcineplex.com showtimes...")

                try:
                    run_checker_once(notified_releases, page=page)
                except Exception as e:
                    print(f"⚠️ Check #{check_count} error: {e}")

                print(f"⏳ Waiting {check_interval} seconds until next check...")
                time.sleep(check_interval)
        finally:
            browser.close()

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n🛑 Cineplex Ticket Checker stopped by user.")
