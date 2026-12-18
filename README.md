# 🎟️ Cineplex BD Automated Ticket Checker

A fast, lightweight, automated ticket release checker for **Star Cineplex Bangladesh** (`starcineplex.com`). Checks every 30 seconds for tickets for your desired movie(s), show date(s), and branch location(s). When tickets are released, it alerts you immediately via **Loud Audio Chime**, **Windows Desktop Toast Notification**, and optional **Discord/Telegram Webhooks**.

---

## ⚡ Quick Start Guide

### Step 1: Install
No login or token is needed: showtimes on starcineplex.com are public. The site only serves its data to a real browser, so the checker uses Playwright to load the public showtimes page and reads the venue, movie and show data that page requests.
```bash
pip install -r requirements.txt
python -m playwright install chromium
```

### Step 2: Configure `.env` (or `config.json`)
Copy [.env.example](.env.example) to `.env` and set your targets:
```
TARGET_MOVIES=Avengers: Doomsday
TARGET_DATES=ALL
TARGET_LOCATIONS=ALL
CHECK_INTERVAL_SECONDS=30
```
- `TARGET_MOVIES`: Comma-separated movie titles (English or Bangla). Substring match is supported.
- `TARGET_DATES`: Comma-separated dates in `YYYY-MM-DD` format, or `ALL`.
- `TARGET_LOCATIONS`: Comma-separated branches, by name (`Bashundhara City`, `Sony Square`), short code (`BSC`, `SNY`, `SKS`) or old cineplexbd location id, or `ALL`.

Each check sends at most one combined alert, listing every newly on-sale movie, branch and date with its showtimes and free seats. A show counts once it is on sale with seats left. Each movie, branch and date is alerted only once: the history is kept in `notified_state.json` (git-ignored; on GitHub Actions it is carried between runs with the Actions cache). Delete that file to be alerted again.

### Change targets from Telegram
Once `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` are set, send these to your bot:

| Command | Example |
|---|---|
| `/watch` movies (or `ALL`) | `/watch Avengers: Doomsday` |
| `/dates` dates (or `ALL`) | `/dates 2026-12-22, tomorrow` (also `22 Dec`) |
| `/branches` names or codes (or `ALL`) | `/branches BSC, SKS` |
| `/status` | shows what is being watched |
| `/movies` (or `/movies all`) | movies on sale and coming soon; tap a name to copy it |
| `/pause`, `/resume` | stop or restart checking |
| `/reset` | go back to the `.env` / GitHub settings |
| `/help` | list the commands |

After `/watch` (and in `/status`), the bot says which movies on the site each name matches and whether they are on sale. It warns when a name matches nothing or matches many movies, and suggests close titles for typos (e.g. `Avangers` → *Avengers: Doomsday*). A name that matches nothing is still saved, so you can watch for a movie before the site lists it.

Commands are read at the start of each check (every 30 seconds locally). Only messages from `TELEGRAM_CHAT_ID` are obeyed. Settings sent this way are saved in `bot_settings.json` (git-ignored) and take priority over `.env` and the GitHub variables. `CHECKER_ENABLED=false` still stops everything, and the bot cannot override it.

Run only one copy of the checker at a time (local *or* GitHub Actions). Each copy keeps its own bot settings, and they would both answer your commands. On GitHub Actions, commands are read only while a run is active, and Telegram keeps unread messages for 24 hours.

### Alert friends too (Telegram group)
1. Create a Telegram group with your friends and add your bot to it.
2. Send `/status` in the group. Get the group's id (a negative number like `-1001234567890`) from `https://api.telegram.org/bot<TOKEN>/getUpdates`.
3. Set `TELEGRAM_CHAT_ID` to the group id, and set `TELEGRAM_ADMIN_ID` to your own Telegram user id (your old private `TELEGRAM_CHAT_ID`). On GitHub, set both as repository secrets.

Alerts then go to the whole group. Everyone in the group can use `/status`, `/movies` and `/help`, but only the admin can change settings with `/watch`, `/dates`, `/branches`, `/pause`, `/resume` and `/reset`. The admin can also send commands to the bot in a private chat, and those replies stay private. Leave `TELEGRAM_ADMIN_ID` empty to let anyone in the group change settings.

### Step 3: Run the Ticket Checker
Run the checker script in PowerShell or Command Prompt:
```bash
python checker.py
```

### Keep it running in the background (Windows)
starcineplex.com does not serve its data to data-center servers (GitHub Actions, Render and similar), so run the checker on a computer at home. [run_local.py](run_local.py) runs it with no window and logs to `logs/checker.log`. To start it at every log-on, register a Task Scheduler task (PowerShell):
```powershell
$root = 'F:\Cineplex_ticket_checker'   # this folder
$action = New-ScheduledTaskAction -Execute (Join-Path (Split-Path (Get-Command python).Source) 'pythonw.exe') -Argument "`"$root\run_local.py`"" -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName 'Cineplex Ticket Checker' -Action $action -Trigger $trigger -Settings $settings
```
Stop it with `Stop-ScheduledTask 'Cineplex Ticket Checker'`, start it with `Start-ScheduledTask 'Cineplex Ticket Checker'`, and remove it with `Unregister-ScheduledTask 'Cineplex Ticket Checker'`. It checks only while the PC is awake. To pause without stopping it, send `/pause` to the bot.

To check your Telegram settings, run `python test_telegram.py`. To run the offline tests (no browser, network or alerts): `python -m unittest discover -s tests -v`.

---

## 📁 Project File Structure
- [checker.py](checker.py): Main application runner and 30-second loop.
- [cineplex_api.py](cineplex_api.py): Loads the public showtimes page in Playwright and reads the venues, movies and shows it fetches.
- [notifier.py](notifier.py): Audio chime sound, native Windows Toast notification, and Webhook triggers.
- [.env.example](.env.example): Configuration template.
- [telegram_control.py](telegram_control.py): Telegram bot commands.
- [matching.py](matching.py): Movie title matching and suggestions.
- [tests/](tests/): Offline tests for matching, alert history, alert messages and bot commands.
