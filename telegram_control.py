"""Change the checker's targets from Telegram.

At the start of each check the checker reads new messages sent to the bot, applies
any commands and replies. Commands are accepted from TELEGRAM_CHAT_ID (which may be
a group) and from the private chats of the TELEGRAM_ADMIN_ID users. When
TELEGRAM_ADMIN_ID is set, only those users can change settings; everyone in the
chat can still use /status, /movies and /help. Settings
set this way are saved in bot_settings.json and take priority over .env and the
GitHub variables; /reset goes back to those.
"""
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from html import escape

from cineplex_api import localized
from matching import (format_dates, is_coming_soon, matching_movies, release_date, sale_by_date,
                      shows_on_sale_by_movie, suggest_movies)
from notifier import Notifier

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

SETTINGS_FILE = os.environ.get("TELEGRAM_SETTINGS_FILE", "bot_settings.json")
DHAKA = timezone(timedelta(hours=6))
OVERRIDE_KEYS = ("target_movies", "target_dates", "target_locations")
TOO_MANY_MATCHES = 4
READ_ONLY_COMMANDS = {"start", "help", "status", "movies"}
ADMIN_ONLY_REPLY = "🔒 Only the admin can change what is watched. You can use /status and /movies."

# (command, menu description, admin only). Order is the order shown in Telegram's "/" menu.
COMMANDS = [
    ("status", "What is watched and whether tickets are out", False),
    ("movies", "Movies on sale and coming soon", False),
    ("watch", "Set movies to watch, e.g. /watch Avengers", True),
    ("dates", "Set dates, e.g. /dates 22 Dec, tomorrow", True),
    ("branches", "Set branches, e.g. /branches BSC, SKS", True),
    ("pause", "Stop checking", True),
    ("resume", "Start checking again", True),
    ("reset", "Go back to the .env / GitHub settings", True),
    ("help", "List the commands", False),
]


def help_text(is_admin: bool = True) -> str:
    lines = ["🎟️ <b>Star Cineplex ticket checker</b>", ""]
    lines += [
        "/status — what is being watched, and whether tickets are out for each date",
        "/movies — movies on sale and coming soon (<code>/movies all</code> for every listed movie)",
    ]
    if is_admin:
        lines += [
            "/watch <i>movie</i>[, <i>movie</i>…] — movies to watch for (or ALL)",
            "/dates <i>date</i>[, …] — e.g. 2026-12-22, 22 Dec, today, tomorrow (or ALL)",
            "/branches <i>branch</i>[, …] — name or code, e.g. BSC, SKS, Sony Square (or ALL)",
            "/pause, /resume — stop or restart checking",
            "/reset — go back to the .env / GitHub settings",
        ]
    lines += ["/help — this list"]
    if is_admin:
        lines += ["", "Examples:", "<code>/watch Avengers: Doomsday</code>",
                  "<code>/dates 2026-12-22, 2026-12-23</code>", "<code>/branches BSC, SKS</code>"]
    else:
        lines += ["", "<i>Only the admin can change what is watched.</i>"]
    return "\n".join(lines)


HELP_TEXT = help_text(True)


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


def _today() -> date:
    return datetime.now(DHAKA).date()


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else ('es' if word.endswith('ch') else 's')}"


def describe_movie(movie: dict, on_sale: dict, today: date, snapshot=None,
                   target_dates: list = None, target_locations: list = None, detail: bool = False) -> str:
    """One movie's ticket status. With detail, also one line per watched date: released or not yet."""
    title = escape(localized(movie.get("title")))
    filtered = bool(target_locations) and "ALL" not in [str(l).upper() for l in target_locations]
    where = " at your branches" if filtered else ""
    by_date = sale_by_date(snapshot.shows, snapshot.venues, movie.get("id"), target_locations) if snapshot else {}

    if by_date:
        total = sum(d["shows"] for d in by_date.values())
        line = f"<b>{title}</b>: tickets out{where} for {format_dates(by_date)} ({_plural(total, 'show')})"
    elif on_sale.get(movie.get("id")) and filtered:
        line = f"<b>{title}</b>: on sale elsewhere, but not at your branches yet"
    elif on_sale.get(movie.get("id")):
        count = on_sale[movie.get("id")]
        line = f"<b>{title}</b>: on sale, {_plural(count, 'show')}"
    elif is_coming_soon(movie, today):
        d = release_date(movie)
        line = f"<b>{title}</b>: coming soon" + (f", {d.strftime('%d %b %Y')}" if d else "")
    else:
        line = f"<b>{title}</b>: listed, no tickets out yet"

    dates = [d for d in (target_dates or []) if d.upper() != "ALL"]
    if detail and snapshot and dates:
        for d in sorted(dates):
            try:
                day = date.fromisoformat(d)
            except ValueError:
                continue
            label = day.strftime("%a %d %b")
            if d in by_date:
                info = by_date[d]
                line += (f"\n          📅 {label}: ✅ <b>tickets out</b>{where}, "
                         f"{_plural(len(info['branches']), 'branch')}, {_plural(info['shows'], 'show')}")
            elif day < today:
                line += f"\n          📅 {label}: date has passed"
            else:
                line += f"\n          📅 {label}: ⏳ not released yet{where}"
    return line


def watch_report(targets: list, snapshot, target_dates: list = None, target_locations: list = None) -> str:
    """For each movie target: matching movies, whether tickets are out (per watched date), or suggestions."""
    targets = [t for t in (targets or []) if t.upper() != "ALL"]
    if not targets:
        return ""
    if snapshot is None:
        return "<i>Could not check these names against the site right now.</i>"
    movies = list(snapshot.movies.values())
    on_sale = shows_on_sale_by_movie(snapshot.shows)
    today = _today()
    lines = []
    for target in targets:
        found = matching_movies(movies, target)
        # Movies on sale first, so the relevant match is at the top.
        found.sort(key=lambda m: (-on_sale.get(m.get("id"), 0), localized(m.get("title"))))
        t = escape(target)
        if not found:
            line = f"⚠️ <b>{t}</b> doesn't match any movie on the site yet. You'll still be alerted if one appears."
            close = suggest_movies(movies, target)
            if close:
                line += "\n      Did you mean: " + ", ".join(
                    f"<code>{escape(localized(m.get('title')))}</code>" for m in close) + "?"
            lines.append(line)
        elif len(found) > TOO_MANY_MATCHES:
            shown = "\n".join("      • " + describe_movie(m, on_sale, today, snapshot, target_dates, target_locations)
                              for m in found[:TOO_MANY_MATCHES])
            lines.append(f"⚠️ <b>{t}</b> matches {len(found)} movies, so a more specific name may be better:\n"
                         f"{shown}\n      … and {len(found) - TOO_MANY_MATCHES} more")
        else:
            label = "matches" if len(found) == 1 else f"matches {len(found)} movies"
            lines.append(f"🔎 <b>{t}</b> {label}:\n" + "\n".join(
                "      • " + describe_movie(m, on_sale, today, snapshot, target_dates, target_locations, detail=True)
                for m in found))
    return "\n".join(lines)


def movies_text(snapshot, show_all: bool = False) -> str:
    if snapshot is None:
        return "⚠️ Could not read the movie list from starcineplex.com right now. Try again in a minute."
    movies = list(snapshot.movies.values())
    on_sale = shows_on_sale_by_movie(snapshot.shows)
    today = _today()

    def entry(m):
        return f"• <code>{escape(localized(m.get('title')))}</code>"

    if show_all:
        ordered = sorted(movies, key=lambda m: localized(m.get("title")).lower())
        return f"🎬 <b>All {len(ordered)} listed movies</b> (tap a name to copy it)\n" + "\n".join(map(entry, ordered))

    selling = sorted((m for m in movies if on_sale.get(m.get("id"))),
                     key=lambda m: -on_sale[m.get("id")])
    soon = sorted((m for m in movies if not on_sale.get(m.get("id")) and is_coming_soon(m, today)),
                  key=lambda m: (release_date(m) or date.max, localized(m.get("title"))))
    parts = ["🎬 <b>On sale now</b> (tap a name to copy it)"]
    parts += [f"{entry(m)}: {on_sale[m.get('id')]} shows" for m in selling] or ["• none"]
    parts += ["", "🔜 <b>Coming soon</b>"]
    parts += [entry(m) + (f": {release_date(m).strftime('%d %b %Y')}" if release_date(m) else "") for m in soon] or ["• none"]
    parts += ["", "Send <code>/watch name</code> to watch one, or <code>/movies all</code> for every listed movie."]
    return "\n".join(parts)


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


def handle_command(text: str, settings: dict, base_config: dict, get_snapshot=None, is_admin: bool = True) -> str:
    """Apply one command to settings (in place) and return the reply (Telegram HTML).

    get_snapshot, if given, returns the site's current Snapshot (or None); it is only
    called for commands that need the movie list.
    """
    get_snapshot = get_snapshot or (lambda: None)

    def with_report(header: str) -> str:
        effective = apply_overrides(dict(base_config), settings)
        report = watch_report(effective.get("target_movies", ["ALL"]), get_snapshot(),
                              effective.get("target_dates", ["ALL"]), effective.get("target_locations", ["ALL"]))
        return header + "\n\n" + status_text(base_config, settings) + ("\n\n" + report if report else "")

    match = re.match(r"^/(\w+)(?:@\w+)?\s*(.*)$", text.strip(), flags=re.S)
    if not match:
        return "Unknown command. Send /help for the list."
    cmd, args = match.group(1).lower(), match.group(2).strip()
    if cmd in ("start", "help"):
        return help_text(is_admin)
    if cmd not in READ_ONLY_COMMANDS and not is_admin:
        return ADMIN_ONLY_REPLY

    if cmd == "status":
        return with_report("")[2:]
    if cmd == "movies":
        return movies_text(get_snapshot(), show_all=args.strip().lower() == "all")

    if cmd in ("watch", "movies", "movie"):
        values = _split(args)
        if not values:
            return "Usage: <code>/watch Avengers: Doomsday</code> (or <code>/watch ALL</code>)"
        settings["target_movies"] = ["ALL"] if any(v.upper() == "ALL" for v in values) else values
        return with_report("✅ Movies updated.")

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
        return with_report("✅ Dates updated.")

    if cmd in ("branches", "branch", "locations", "location"):
        values = _split(args)
        if not values:
            return "Usage: <code>/branches BSC, SKS</code> (or <code>/branches ALL</code>)"
        settings["target_locations"] = ["ALL"] if any(v.upper() == "ALL" for v in values) else values
        return with_report("✅ Branches updated.")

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


def poll_commands(base_config: dict, get_snapshot=None) -> bool:
    """Read and apply new bot commands. base_config must not already include bot overrides.

    get_snapshot (optional) returns the site's current Snapshot, used to check movie names.

    Returns True if any command was handled.
    """
    notifier = Notifier(sound_alert=False, desktop_notification=False,
                        telegram_bot_token=base_config.get("telegram_bot_token", ""),
                        telegram_chat_id=base_config.get("telegram_chat_id", ""))
    if not notifier._telegram_configured():
        return False
    bot_token = notifier.telegram_bot_token.strip()
    chat_id = notifier.telegram_chat_id.strip()
    admin_ids = {str(a).strip() for a in base_config.get("telegram_admin_ids", []) if str(a).strip()}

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
        chat = message.get("chat") or {}
        from_id = str((message.get("from") or {}).get("id", ""))
        msg_chat_id = str(chat.get("id"))
        admin_dm = chat.get("type") == "private" and from_id in admin_ids
        if msg_chat_id != chat_id and not admin_dm:
            print(f"🚫 Ignored Telegram command from another chat: {text.split()[0]}")
            continue
        # Without TELEGRAM_ADMIN_ID everyone in the configured chat may change settings.
        is_admin = not admin_ids or from_id in admin_ids
        print(f"🤖 Telegram command from {'admin' if is_admin else 'member'}: {text}")
        reply = handle_command(text, settings, base_config, get_snapshot, is_admin=is_admin)
        handled = True
        # Save before replying so a failed reply never re-applies the command.
        save_settings(settings)
        notifier.send_telegram(reply, label="bot reply", chat_id=msg_chat_id)

    save_settings(settings)
    # Tell Telegram these updates are done, so another copy of the checker with its own
    # settings file (e.g. the next GitHub Actions run, or a local run) does not answer them again.
    acknowledge_updates(bot_token, settings["update_offset"])
    return handled


def acknowledge_updates(bot_token: str, offset: int):
    """Confirm every update below offset; Telegram then stops returning them to anyone."""
    try:
        params = urllib.parse.urlencode({"offset": offset, "limit": 1, "timeout": 0,
                                         "allowed_updates": json.dumps(["message"])})
        urllib.request.urlopen(f"https://api.telegram.org/bot{bot_token}/getUpdates?{params}", timeout=20).read()
    except Exception as e:
        print(f"⚠️ Could not confirm Telegram updates: {e}")


def _bot_api(bot_token: str, method: str, payload: dict) -> dict:
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{bot_token}/{method}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode("utf-8"))
        except Exception:
            return {"ok": False, "description": f"HTTP {e.code}"}


def register_bot_commands(config: dict) -> bool:
    """Fill Telegram's "/" command menu: everyone sees the read-only commands, admins see all.

    Safe to call at every start; failures are only logged.
    """
    bot_token = (config.get("telegram_bot_token") or "").strip()
    chat_id = (config.get("telegram_chat_id") or "").strip()
    if not bot_token or bot_token == "PASTE_YOUR_TELEGRAM_BOT_TOKEN_HERE":
        return False
    admin_ids = [str(a).strip() for a in config.get("telegram_admin_ids", []) if str(a).strip()]
    everyone = [{"command": c, "description": d} for c, d, admin_only in COMMANDS if not admin_only]
    full = [{"command": c, "description": d} for c, d, _ in COMMANDS]
    is_group = chat_id.startswith("-")

    # Without an admin setting everyone in the chat may change settings, so show everything.
    scopes = [({"type": "default"}, full if not admin_ids else everyone),
              ({"type": "all_group_chats"}, full if not admin_ids else everyone)]
    for admin in admin_ids:
        scopes.append(({"type": "chat", "chat_id": int(admin)}, full))          # admin's private chat
        if is_group:
            scopes.append(({"type": "chat_member", "chat_id": int(chat_id), "user_id": int(admin)}, full))

    ok = True
    for scope, commands in scopes:
        try:
            result = _bot_api(bot_token, "setMyCommands", {"commands": commands, "scope": scope})
        except Exception as e:
            result = {"ok": False, "description": str(e)}
        if not result.get("ok"):
            ok = False
            print(f"⚠️ Could not set the Telegram command menu for {scope['type']}: {result.get('description')}")
    if ok:
        print("🤖 Telegram command menu registered.")
    return ok
