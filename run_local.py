"""Run the checker in the background on this PC, logging to logs/checker.log.

Meant to be started by Windows Task Scheduler at log-on with pythonw.exe (no console
window). Run it by hand with:  pythonw run_local.py   (or python run_local.py)
"""
import os
import sys
import traceback
from datetime import datetime

ROOT = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(ROOT, "logs")
LOG_FILE = os.path.join(LOG_DIR, "checker.log")
MAX_LOG_BYTES = 5 * 1024 * 1024


def open_log():
    os.makedirs(LOG_DIR, exist_ok=True)
    if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) > MAX_LOG_BYTES:
        os.replace(LOG_FILE, LOG_FILE + ".1")
    return open(LOG_FILE, "a", encoding="utf-8", buffering=1)


def main():
    os.chdir(ROOT)  # .env, notified_state.json and bot_settings.json live here
    sys.path.insert(0, ROOT)
    log = open_log()
    sys.stdout = sys.stderr = log
    print(f"\n===== Started {datetime.now():%Y-%m-%d %H:%M:%S} (pid {os.getpid()}) =====")
    try:
        import checker
        checker.main()
    except KeyboardInterrupt:
        print("🛑 Stopped.")
    except Exception:
        traceback.print_exc()
        raise
    finally:
        print(f"===== Exited {datetime.now():%Y-%m-%d %H:%M:%S} =====")


if __name__ == "__main__":
    main()
