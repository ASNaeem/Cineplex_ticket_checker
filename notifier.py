import sys
import os
import time
import subprocess
import json
import urllib.request
from datetime import date
from html import escape
from typing import List

try:
    import winsound
except ImportError:
    winsound = None

# Fix console encoding
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

class Notifier:
    def __init__(self, sound_alert=True, desktop_notification=True, webhook_url="", telegram_bot_token="", telegram_chat_id=""):
        self.sound_alert = sound_alert
        self.desktop_notification = desktop_notification
        self.webhook_url = webhook_url
        self.telegram_bot_token = telegram_bot_token
        self.telegram_chat_id = telegram_chat_id

    def trigger_audio_chime(self):
        """Play a loud, distinctive victory chime when tickets are found."""
        if not winsound:
            return
        try:
            tones = [(523, 150), (659, 150), (784, 150), (1046, 400)]
            for freq, duration in tones:
                winsound.Beep(freq, duration)
        except Exception as e:
            print(f"⚠️ Could not play audio alert: {e}")

    def show_desktop_toast(self, title, message):
        """Display a Windows desktop toast balloon notification."""
        if not self.desktop_notification or os.name != 'nt':
            return
        
        try:
            clean_title = title.replace("'", "''")
            clean_msg = message.replace("'", "''")
            
            ps_script = f"""
            [void] [System.Reflection.Assembly]::LoadWithPartialName('System.Windows.Forms')
            $notify = New-Object System.Windows.Forms.NotifyIcon
            $notify.Icon = [System.Drawing.SystemIcons]::Information
            $notify.Visible = $true
            $notify.ShowBalloonTip(10000, '{clean_title}', '{clean_msg}', [System.Windows.Forms.ToolTipIcon]::Info)
            """
            subprocess.Popen(['powershell', '-WindowStyle', 'Hidden', '-Command', ps_script],
                             creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        except Exception as e:
            print(f"⚠️ Could not trigger desktop notification: {e}")

    def send_webhook(self, text: str):
        """Send optional Discord or generic webhook notification (Discord caps content at 2000 chars)."""
        if not self.webhook_url or not self.webhook_url.strip():
            return

        try:
            payload = {"content": _truncate(text, 2000)}
            req = urllib.request.Request(
                self.webhook_url.strip(),
                data=json.dumps(payload).encode('utf-8'),
                headers={'Content-Type': 'application/json', 'User-Agent': 'CineplexTicketChecker/1.0'}
            )
            urllib.request.urlopen(req, timeout=20)
            print("📱 Webhook alert sent successfully!")
        except Exception as e:
            print(f"⚠️ Failed to send webhook alert: {e}")

    def _telegram_configured(self) -> bool:
        bot_token = (self.telegram_bot_token or "").strip()
        chat_id = (self.telegram_chat_id or "").strip()
        return bool(bot_token and chat_id and bot_token != "PASTE_YOUR_TELEGRAM_BOT_TOKEN_HERE")

    def send_telegram(self, html_text: str, label: str = "alert", chat_id: str = None) -> bool:
        """Send a message via the Telegram Bot API (Telegram HTML), to TELEGRAM_CHAT_ID unless chat_id is given."""
        if not self._telegram_configured():
            return False

        try:
            tg_url = f"https://api.telegram.org/bot{self.telegram_bot_token.strip()}/sendMessage"
            payload = {
                "chat_id": str(chat_id or self.telegram_chat_id).strip(),
                "text": _truncate(html_text, 4096),
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            }
            req = urllib.request.Request(
                tg_url,
                data=json.dumps(payload).encode('utf-8'),
                headers={'Content-Type': 'application/json'}
            )
            urllib.request.urlopen(req, timeout=20)
            print(f"📱 Telegram {label} sent successfully!")
            return True
        except Exception as e:
            print(f"⚠️ Failed to send Telegram {label}: {e}")
            return False

    def send_site_error_alert(self):
        """Send a Telegram notification when starcineplex.com showtimes could not be read."""
        self.send_telegram(
            "⚠️ <b>Cineplex Ticket Checker Alert</b> ⚠️\n\n"
            "Could not read showtimes from starcineplex.com.\n"
            "The site may be down or may have changed. Check the checker's logs; "
            "it keeps retrying and will alert you again if this recurs after a recovery.\n\n"
            '🎟️ <a href="https://starcineplex.com/showtimes">Open Showtimes</a>',
            label="site error alert",
        )

    def notify_releases(self, matches: List[dict]):
        """Send one combined alert for every newly released (movie, branch, date) in this check.

        Each match is a dict with: movie, date (YYYY-MM-DD), location, showtimes (list of str),
        seats (int) and url.
        """
        if not matches:
            return

        groups = {}
        for m in matches:
            groups.setdefault((m["movie"], m["date"], m["url"]), []).append(m)
        branch_count = len(matches)

        html_parts = [f"🎉 <b>TICKETS ON SALE</b> ({branch_count} branch{'es' if branch_count != 1 else ''})"]
        plain_parts = [f"🎉 **TICKETS ON SALE** ({branch_count} branch{'es' if branch_count != 1 else ''})"]
        for (movie, show_date, url), items in groups.items():
            day = _pretty_date(show_date)
            html_parts.append(f"\n🎬 <b>{escape(movie)}</b> · 📅 {escape(day)}")
            plain_parts.append(f"\n🎬 **{movie}** · 📅 {day}")
            for m in sorted(items, key=lambda x: x["location"]):
                times = " · ".join(m["showtimes"])
                html_parts.append(f"📍 <b>{escape(m['location'])}</b>: {m['seats']} seats\n      {escape(times)}")
                plain_parts.append(f"📍 **{m['location']}**: {m['seats']} seats\n      {times}")
            html_parts.append(f'🎟️ <a href="{escape(url, quote=True)}">Book {escape(movie)}</a>')
            plain_parts.append(f"🎟️ Book: {url}")

        print("\n" + "=" * 60)
        print("\n".join(plain_parts).replace("**", ""))
        print("=" * 60 + "\n")

        if self.sound_alert:
            self.trigger_audio_chime()

        summary = "; ".join(f"{movie} {_pretty_date(d)}" for movie, d, _ in groups)
        self.show_desktop_toast("🎉 CINEPLEX TICKETS ON SALE!", f"{summary}\n{branch_count} branch(es) - see Telegram/console")
        self.send_webhook("\n".join(plain_parts))
        self.send_telegram("\n".join(html_parts), label="ticket alert")


def _pretty_date(iso: str) -> str:
    try:
        return date.fromisoformat(iso).strftime("%a %d %b %Y")
    except ValueError:
        return iso


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[: limit - 20]
    cut = cut[: cut.rfind("\n")] if "\n" in cut else cut
    return cut + "\n… (more not shown)"
