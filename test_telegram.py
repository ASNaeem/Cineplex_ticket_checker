"""Send one test message to check TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID. Run: python test_telegram.py"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from checker import load_config
from notifier import Notifier

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

cfg = load_config()
bot_token = cfg.get("telegram_bot_token", "")
chat_id = cfg.get("telegram_chat_id", "")

print("=== TELEGRAM BOT TEST ===")
print("Bot Token:", "configured" if bot_token else "NOT CONFIGURED")
print("Chat ID  :", chat_id if chat_id else "NOT CONFIGURED")

notifier = Notifier(telegram_bot_token=bot_token, telegram_chat_id=chat_id)
if not notifier._telegram_configured():
    print("\n⚠️ Please set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in your '.env' file first!")
    sys.exit(1)

targets = ", ".join(cfg.get("target_movies", ["ALL"]))
ok = notifier.send_telegram(
    "🔔 <b>TEST NOTIFICATION</b>\n\n"
    "Your Telegram bot is configured. You will get an alert here when tickets go on sale for: "
    f"<b>{targets}</b>.\n\n"
    '🎟️ <a href="https://starcineplex.com/showtimes">Star Cineplex showtimes</a>',
    label="test message",
)
sys.exit(0 if ok else 1)
