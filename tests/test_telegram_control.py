"""Offline tests for Telegram commands: fake updates in, replies captured, no network."""
import os
import sys
import tempfile
import unittest
from datetime import date
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import telegram_control as tc
from notifier import Notifier

BASE = {"target_movies": ["Avengers"], "target_dates": ["ALL"], "target_locations": ["ALL"],
        "telegram_bot_token": "123:abc", "telegram_chat_id": "555"}


def update(uid, text, chat=555):
    return {"update_id": uid, "message": {"chat": {"id": chat}, "text": text}}


class ParseDateTests(unittest.TestCase):
    TODAY = date(2026, 12, 18)

    def p(self, text):
        return tc.parse_date(text, today=self.TODAY)

    def test_formats(self):
        self.assertEqual(self.p("2026-12-22"), "2026-12-22")
        self.assertEqual(self.p("today"), "2026-12-18")
        self.assertEqual(self.p("Tomorrow"), "2026-12-19")
        self.assertEqual(self.p("22 Dec"), "2026-12-22")
        self.assertEqual(self.p("22nd December"), "2026-12-22")
        self.assertEqual(self.p("Dec 22"), "2026-12-22")
        self.assertEqual(self.p("22/12"), "2026-12-22")

    def test_rolls_to_next_year(self):
        self.assertEqual(self.p("5 Jan"), "2027-01-05")

    def test_garbage(self):
        self.assertIsNone(self.p("someday"))
        self.assertIsNone(self.p("2026-13-40"))


class HandleCommandTests(unittest.TestCase):
    def setUp(self):
        self.settings = {}

    def run_cmd(self, text):
        return tc.handle_command(text, self.settings, BASE)

    def test_watch(self):
        reply = self.run_cmd("/watch Dune: Part Three, Avatar")
        self.assertEqual(self.settings["target_movies"], ["Dune: Part Three", "Avatar"])
        self.assertIn("Dune: Part Three, Avatar", reply)
        self.assertIn("set from Telegram", reply)

    def test_watch_with_bot_suffix_and_all(self):
        self.run_cmd("/watch@MyCheckerBot all")
        self.assertEqual(self.settings["target_movies"], ["ALL"])

    def test_watch_without_args_shows_usage(self):
        self.assertIn("Usage", self.run_cmd("/watch"))
        self.assertNotIn("target_movies", self.settings)

    def test_dates_valid_and_invalid(self):
        self.run_cmd("/dates 2026-12-23, 2026-12-22, 2026-12-22")
        self.assertEqual(self.settings["target_dates"], ["2026-12-22", "2026-12-23"])
        reply = self.run_cmd("/dates 2026-12-24, someday")
        self.assertIn("Could not read", reply)
        self.assertEqual(self.settings["target_dates"], ["2026-12-22", "2026-12-23"])  # unchanged

    def test_branches(self):
        self.run_cmd("/branches BSC, sks")
        self.assertEqual(self.settings["target_locations"], ["BSC", "sks"])

    def test_pause_resume_reset(self):
        self.run_cmd("/pause")
        self.assertTrue(self.settings["paused"])
        self.assertTrue(tc.apply_overrides(dict(BASE), self.settings)["bot_paused"])
        self.run_cmd("/resume")
        self.assertFalse(self.settings["paused"])
        self.run_cmd("/watch Dune")
        self.settings["update_offset"] = 42
        reply = self.run_cmd("/reset")
        self.assertEqual(self.settings, {"update_offset": 42})
        self.assertIn("Avengers", reply)

    def test_status_escapes_html(self):
        self.run_cmd("/watch Fast & <Furious>")
        self.assertIn("Fast &amp; &lt;Furious&gt;", self.run_cmd("/status"))

    def test_unknown(self):
        self.assertIn("Unknown command", self.run_cmd("/fly"))


class PollCommandsTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.replies = []
        replies = self.replies
        self.patches = [
            mock.patch.object(tc, "SETTINGS_FILE", os.path.join(self.dir.name, "bot.json")),
            mock.patch.object(Notifier, "send_telegram",
                              lambda self, text, label="": replies.append(text) or True),
            mock.patch("builtins.print"),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.dir.cleanup()

    def test_applies_own_chat_ignores_others_and_advances_offset(self):
        updates = [
            update(10, "/watch Dune"),
            update(11, "/watch Hacked", chat=999),   # someone else: ignored
            update(12, "hello"),                      # not a command: ignored
            update(13, "/dates tomorrow"),
        ]
        with mock.patch.object(tc, "fetch_updates", return_value=updates) as fetch:
            self.assertTrue(tc.poll_commands(BASE))
            fetch.assert_called_once_with("123:abc", None)
        settings = tc.load_settings()
        self.assertEqual(settings["target_movies"], ["Dune"])
        self.assertEqual(len(settings["target_dates"]), 1)
        self.assertEqual(settings["update_offset"], 14)
        self.assertEqual(len(self.replies), 2)

        # Next poll asks Telegram only for newer updates.
        with mock.patch.object(tc, "fetch_updates", return_value=[]) as fetch:
            self.assertFalse(tc.poll_commands(BASE))
            fetch.assert_called_once_with("123:abc", 14)

    def test_network_error_is_harmless(self):
        with mock.patch.object(tc, "fetch_updates", side_effect=OSError("offline")):
            self.assertFalse(tc.poll_commands(BASE))
        self.assertEqual(tc.load_settings(), {})

    def test_not_configured_does_nothing(self):
        with mock.patch.object(tc, "fetch_updates") as fetch:
            self.assertFalse(tc.poll_commands({**BASE, "telegram_bot_token": ""}))
            fetch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
