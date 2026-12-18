"""Change the checker's targets from Telegram.

At the start of each check the checker reads new messages sent to the bot, applies
any commands and replies. Only messages from TELEGRAM_CHAT_ID are obeyed. Settings
set this way are saved in bot_settings.json and take priority over .env and the
GitHub variables; /reset goes back to those.
"""
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from html import escape

from notifier import Notifier

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

SETTINGS_FILE = os.environ.get("TELEGRAM_SETTINGS_FILE", "bot_settings.json")
DHAKA = timezone(timedelta(hours=6))
OVERRIDE_KEYS = ("target_movies", "target_dates", "target_locations")

HELP_TEXT = (
    "🎟️ <b>Star Cineplex ticket checker</b>\n\n"
    "/watch <i>movie</i>[, <i>movie</i>…] — movies to watch for (or ALL)\n"
    "/dates <i>date</i>[, …] — e.g. 2026-12-22, 22 Dec, today, tomorrow (or ALL)\n"
    "/branches <i>branch</i>[, …] — name or code, e.g. BSC, SKS, Sony Square (or ALL)\n"
    "/status — show what is being watched\n"
    "/pause, /resume — stop or restart checking\n"
    "/reset — go back to the .env / GitHub settings\n\n"
    "Examples:\n"
    "<code>/watch Avengers: Doomsday</code>\n"
    "<code>/dates 2026-12-22, 2026-12-23</code>\n"
    "<code>/branches BSC, SKS</code>"
)


def load_settings(path: str = None) -> dict:
    path = path or SETTINGS_FILE
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception as e:
        print(f"⚠️ Could not read {path} ({e}); ignoring Telegram bot settings.")
        return {}


def save_settings(settings: dict, path: str = None):
    path = path or SETTINGS_FILE
    try:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=1, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception as e:
        print(f"⚠️ Could not save Telegram bot settings to {path}: {e}")


def apply_overrides(config: dict, settings: dict = None) -> dict:
    """Overlay targets and pause state set from Telegram onto a config dict."""
    settings = load_settings() if settings is None else settings
    for key in OVERRIDE_KEYS:
        if key in settings:
            config[key] = list(settings[key])
    config["bot_paused"] = bool(settings.get("paused", False))
    return config


def _split(args: str) -> list:
    return [a.strip() for a in args.split(",") if a.strip()]


_DATE_FORMATS = ("%d %b", "%d %B", "%b %d", "%B %d", "%d-%m", "%d/%m")


def parse_date(text: str, today: date = None):
    """Return YYYY-MM-DD for '2026-12-22', 'today', 'tomorrow', '22 Dec', 'Dec 22', '22/12'; else None."""
    today = today or datetime.now(DHAKA).date()
    t = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", text.strip(), flags=re.I)
    low = t.lower()
    if low == "today":
        return today.isoformat()
    if low == "tomorrow":
        return (today + timedelta(days=1)).isoformat()
    try:
        return date.fromisoformat(t).isoformat()
    except ValueError:
        pass
    for fmt in _DATE_FORMATS:
        try:
            d = datetime.strptime(f"{t} {today.year}", f"{fmt} %Y").date()
        except ValueError:
            continue
        # A date well in the past means next year (e.g. "5 Jan" sent in December).
        if d < today - timedelta(days=30):
            d = d.replace(year=today.year + 1)
        return d.isoformat()
    return None


def _fmt_list(values) -> str:
    values = list(values or [])
    return escape(", ".join(values)) if values else "ALL"


def status_text(base_config: dict, settings: dict) -> str:
    effective = apply_overrides(dict(base_config), settings)

    def line(icon, label, key):
        source = "set from Telegram" if key in settings else ".env / GitHub"
        return f"{icon} <b>{label}</b>: {_fmt_list(effective.get(key, ['ALL']))} <i>({source})</i>"

    state = "⏸️ <b>Paused</b> (send /resume)" if effective["bot_paused"] else "▶️ <b>Checking</b>"
    return "\n".join([
        "📋 <b>Current watch</b>",
        line("🎬", "Movies", "target_movies"),
        line("📅", "Dates", "target_dates"),
        line("📍", "Branches", "target_locations"),
        state,
    ])


def handle_command(text: str, settings: dict, base_config: dict) -> str:
    """Apply one command to settings (in place) and return the reply (Telegram HTML)."""
    match = re.match(r"^/(\w+)(?:@\w+)?\s*(.*)$", text.strip(), flags=re.S)
    if not match:
        return "Unknown command. Send /help for the list."
    cmd, args = match.group(1).lower(), match.group(2).strip()

    if cmd in ("start", "help"):
        return HELP_TEXT
    if cmd == "status":
        return status_text(base_config, settings)

    if cmd in ("watch", "movies", "movie"):
        values = _split(args)
        if not values:
            return "Usage: <code>/watch Avengers: Doomsday</code> (or <code>/watch ALL</code>)"
        settings["target_movies"] = ["ALL"] if any(v.upper() == "ALL" for v in values) else values
        return "✅ Movies updated.\n\n" + status_text(base_config, settings)

    if cmd in ("dates", "date"):
        values = _split(args)
        if not values:
            return "Usage: <code>/dates 2026-12-22, tomorrow</code> (or <code>/dates ALL</code>)"
        if any(v.upper() == "ALL" for v in values):
            settings["target_dates"] = ["ALL"]
        else:
            parsed, bad = [], []
            for v in values:
                d = parse_date(v)
                (parsed if d else bad).append(d or v)
            if bad:
                return f"❌ Could not read: {escape(', '.join(bad))}\nUse e.g. 2026-12-22, 22 Dec, today or tomorrow."
            settings["target_dates"] = sorted(set(parsed))
        return "✅ Dates updated.\n\n" + status_text(base_config, settings)

    if cmd in ("branches", "branch", "locations", "location"):
        values = _split(args)
        if not values:
            return "Usage: <code>/branches BSC, SKS</code> (or <code>/branches ALL</code>)"
        settings["target_locations"] = ["ALL"] if any(v.upper() == "ALL" for v in values) else values
        return "✅ Branches updated.\n\n" + status_text(base_config, settings)

    if cmd == "pause":
        settings["paused"] = True
        return "⏸️ Paused. Send /resume to start checking again."
    if cmd == "resume":
        settings["paused"] = False
        return "▶️ Resumed.\n\n" + status_text(base_config, settings)
    if cmd == "reset":
        for key in OVERRIDE_KEYS + ("paused",):
            settings.pop(key, None)
        return "↩️ Back to the .env / GitHub settings.\n\n" + status_text(base_config, settings)

    return "Unknown command. Send /help for the list."


def fetch_updates(bot_token: str, offset: int = None) -> list:
    params = {"timeout": 0, "allowed_updates": json.dumps(["message"])}
    if offset is not None:
        params["offset"] = offset
    url = f"https://api.telegram.org/bot{bot_token}/getUpdates?{urllib.parse.urlencode(params)}"
    with urllib.request.urlopen(url, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if not data.get("ok"):
        raise RuntimeError(data.get("description", "getUpdates failed"))
    return data.get("result", [])


def poll_commands(base_config: dict) -> bool:
    """Read and apply new bot commands. base_config must not already include bot overrides.

    Returns True if any command was handled.
    """
    notifier = Notifier(sound_alert=False, desktop_notification=False,
                        telegram_bot_token=base_config.get("telegram_bot_token", ""),
                        telegram_chat_id=base_config.get("telegram_chat_id", ""))
    if not notifier._telegram_configured():
        return False
    bot_token = notifier.telegram_bot_token.strip()
    chat_id = notifier.telegram_chat_id.strip()

    settings = load_settings()
    try:
        updates = fetch_updates(bot_token, settings.get("update_offset"))
    except Exception as e:
        print(f"⚠️ Could not read Telegram commands: {e}")
        return False
    if not updates:
        return False

    handled = False
    for update in updates:
        settings["update_offset"] = int(update.get("update_id", 0)) + 1
        message = update.get("message") or {}
        text = (message.get("text") or "").strip()
        if not text.startswith("/"):
            continue
        if str((message.get("chat") or {}).get("id")) != chat_id:
            print(f"🚫 Ignored Telegram command from another chat: {text.split()[0]}")
            continue
        print(f"🤖 Telegram command: {text}")
        reply = handle_command(text, settings, base_config)
        handled = True
        # Save before replying so a failed reply never re-applies the command.
        save_settings(settings)
        notifier.send_telegram(reply, label="bot reply")

    save_settings(settings)
    return handled
