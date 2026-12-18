"""Offline tests for Telegram commands: fake updates in, replies captured, no network."""
import json
import os
import sys
import tempfile
import unittest
from datetime import date
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import telegram_control as tc
from cineplex_api import Snapshot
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


def movie(mid, en, released=None, bn=""):
    return {"id": mid, "title": {"en": en, "bn": bn}, "slug": en.lower().replace(" ", "-"),
            "localReleaseDate": released}


def selling(mid, n=1):
    return [{"movieId": mid, "status": "Selling", "availableSeats": 10} for _ in range(n)]


SNAP = Snapshot(
    venues={},
    movies={m["id"]: m for m in [
        movie("av", "Avengers: Doomsday", "2026-12-18"),
        movie("ae", "Avengers Endgame: Encore", "2026-09-25"),
        movie("du", "Dune: Part Three", "2026-12-17"),
        movie("ju", "Jumanji: Open World", "2099-12-25"),
        movie("old", "Old Film", "2020-01-01"),
    ]},
    shows=selling("av", 3) + selling("du", 1) + [{"movieId": "ae", "status": "Selling", "availableSeats": 0}],
)


class MovieNameReportTests(unittest.TestCase):
    def watch(self, args):
        settings = {}
        reply = tc.handle_command(f"/watch {args}", settings, BASE, lambda: SNAP)
        return reply, settings

    def test_exact_match_shows_sale_status(self):
        reply, settings = self.watch("avengers doomsday")
        self.assertEqual(settings["target_movies"], ["avengers doomsday"])
        self.assertIn("<b>Avengers: Doomsday</b>: on sale, 3 shows", reply)
        self.assertNotIn("Endgame", reply)

    def test_ambiguous_lists_on_sale_first(self):
        reply, _ = self.watch("Avengers")
        self.assertIn("matches 2 movies", reply)
        self.assertLess(reply.index("Doomsday"), reply.index("Endgame"))
        self.assertIn("Endgame: Encore</b>: listed, no tickets out yet", reply)  # sold-out show is not "on sale"

    def test_typo_suggests_but_still_saves(self):
        reply, settings = self.watch("Avangers")
        self.assertEqual(settings["target_movies"], ["Avangers"])
        self.assertIn("doesn't match any movie", reply)
        self.assertIn("<code>Avengers: Doomsday</code>", reply)

    def test_close_title_suggested(self):
        reply, _ = self.watch("Dune 3")
        self.assertIn("<code>Dune: Part Three</code>", reply)

    def test_unknown_without_suggestion(self):
        reply, _ = self.watch("Zzqx Totally Unknown")
        self.assertIn("doesn't match any movie", reply)
        self.assertNotIn("Did you mean", reply)

    def test_too_many_matches_warns(self):
        many = Snapshot(venues={}, shows=[], movies={str(i): movie(str(i), f"Film {i}") for i in range(7)})
        reply = tc.handle_command("/watch film", {}, BASE, lambda: many)
        self.assertIn("matches 7 movies", reply)
        self.assertIn("and 3 more", reply)

    def test_site_unavailable(self):
        reply = tc.handle_command("/watch Dune", {}, BASE, lambda: None)
        self.assertIn("Could not check these names", reply)

    def test_watch_all_skips_report(self):
        reply = tc.handle_command("/watch ALL", {}, BASE, lambda: SNAP)
        self.assertNotIn("🔎", reply)
        self.assertNotIn("⚠️", reply)

    def test_status_includes_report(self):
        reply = tc.handle_command("/status", {"target_movies": ["dune"]}, BASE, lambda: SNAP)
        self.assertTrue(reply.startswith("📋"))
        self.assertIn("<b>Dune: Part Three</b>: on sale, 1 show", reply)

    def test_movies_lists_on_sale_and_coming_soon(self):
        with mock.patch.object(tc, "_today", return_value=date(2026, 12, 18)):
            reply = tc.handle_command("/movies", {}, BASE, lambda: SNAP)
        on_sale, soon = reply.split("Coming soon")
        self.assertLess(on_sale.index("Avengers: Doomsday"), on_sale.index("Dune: Part Three"))
        self.assertIn("Jumanji: Open World", soon)
        self.assertNotIn("Old Film", reply)
        self.assertNotIn("Endgame", reply)

    def test_movies_all(self):
        reply = tc.handle_command("/movies all", {}, BASE, lambda: SNAP)
        self.assertIn("All 5 listed movies", reply)
        self.assertIn("Old Film", reply)

    def test_snapshot_only_fetched_when_needed(self):
        calls = []
        for cmd in ("/pause", "/resume", "/help", "/reset"):
            tc.handle_command(cmd, {}, BASE, lambda: calls.append(1) or SNAP)
        self.assertEqual(calls, [])


def dated(mid, venue, day, n=1, seats=10):
    return [{"movieId": mid, "venueId": venue, "date": day, "status": "Selling", "availableSeats": seats}
            for _ in range(n)]


DATED = Snapshot(
    venues={"bsc": {"id": "bsc", "name": {"en": "Bashundhara City"}, "shortCode": "BSC"},
            "sny": {"id": "sny", "name": {"en": "Sony Square"}, "shortCode": "SNY"}},
    movies={"av": movie("av", "Avengers: Doomsday", "2026-12-18")},
    shows=dated("av", "bsc", "2026-12-21", 2) + dated("av", "sny", "2026-12-21") + dated("av", "sny", "2026-12-22")
          + dated("av", "bsc", "2026-12-23", seats=0),   # sold out: not "out"
)
DATED_BASE = {**BASE, "target_movies": ["Avengers"]}


class ReleaseStatusTests(unittest.TestCase):
    def status(self, **settings):
        with mock.patch.object(tc, "_today", return_value=date(2026, 12, 20)):
            return tc.handle_command("/status", dict(settings), DATED_BASE, lambda: DATED)

    def test_headline_lists_released_dates(self):
        self.assertIn("tickets out for 21, 22 Dec (4 shows)", self.status())

    def test_per_date_released_and_not_yet(self):
        reply = self.status(target_dates=["2026-12-21", "2026-12-22", "2026-12-23", "2026-12-24"])
        self.assertIn("Mon 21 Dec: ✅ <b>tickets out</b>, 2 branches, 3 shows", reply)
        self.assertIn("Tue 22 Dec: ✅ <b>tickets out</b>, 1 branch, 1 show", reply)
        self.assertIn("Wed 23 Dec: ⏳ not released yet", reply)     # only a sold-out show
        self.assertIn("Thu 24 Dec: ⏳ not released yet", reply)

    def test_past_date(self):
        self.assertIn("Sat 19 Dec: date has passed", self.status(target_dates=["2026-12-19"]))

    def test_branch_filter(self):
        reply = self.status(target_dates=["2026-12-22"], target_locations=["BSC"])
        self.assertIn("tickets out at your branches for 21 Dec (2 shows)", reply)
        self.assertIn("Tue 22 Dec: ⏳ not released yet at your branches", reply)

    def test_on_sale_elsewhere_only(self):
        reply = self.status(target_dates=["2026-12-22"], target_locations=["SKS"])
        self.assertIn("on sale elsewhere, but not at your branches yet", reply)

    def test_dates_command_reports_release(self):
        with mock.patch.object(tc, "_today", return_value=date(2026, 12, 20)):
            reply = tc.handle_command("/dates 2026-12-22", {}, DATED_BASE, lambda: DATED)
        self.assertIn("Tue 22 Dec: ✅ <b>tickets out</b>", reply)

    def test_format_dates_across_months(self):
        from matching import format_dates
        self.assertEqual(format_dates(["2027-01-01", "2026-12-30", "2026-12-31"]), "30, 31 Dec, 1 Jan")


class PollCommandsTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.replies = []
        self.acked = []
        replies = self.replies
        self.patches = [
            mock.patch.object(tc, "SETTINGS_FILE", os.path.join(self.dir.name, "bot.json")),
            mock.patch.object(tc, "acknowledge_updates", lambda token, offset: self.acked.append(offset)),
            mock.patch.object(Notifier, "send_telegram",
                              lambda self, text, label="", chat_id=None: replies.append(text) or True),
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
        self.assertEqual(self.acked, [14])   # confirmed with Telegram so other copies skip them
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


GROUP = -1001234567890
ADMIN, FRIEND, STRANGER = 111, 222, 333
GROUP_BASE = {**BASE, "telegram_chat_id": str(GROUP), "telegram_admin_ids": [str(ADMIN)]}


def msg(uid, text, chat, sender, chat_type="supergroup"):
    return {"update_id": uid, "message": {"chat": {"id": chat, "type": chat_type},
                                          "from": {"id": sender}, "text": text}}


class GroupAdminTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.replies = []
        self.acked = []
        replies = self.replies
        self.patches = [
            mock.patch.object(tc, "SETTINGS_FILE", os.path.join(self.dir.name, "bot.json")),
            mock.patch.object(tc, "acknowledge_updates", lambda token, offset: self.acked.append(offset)),
            mock.patch.object(Notifier, "send_telegram",
                              lambda self, text, label="", chat_id=None: replies.append((chat_id, text)) or True),
            mock.patch("builtins.print"),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.dir.cleanup()

    def poll(self, updates, base=GROUP_BASE):
        with mock.patch.object(tc, "fetch_updates", return_value=updates):
            tc.poll_commands(base, lambda: None)
        return tc.load_settings()

    def test_friend_can_read_but_not_change(self):
        settings = self.poll([msg(1, "/watch Hacked", GROUP, FRIEND), msg(2, "/pause", GROUP, FRIEND),
                              msg(3, "/status", GROUP, FRIEND)])
        self.assertNotIn("target_movies", settings)
        self.assertNotIn("paused", settings)
        self.assertEqual([c for c, _ in self.replies], [str(GROUP)] * 3)
        self.assertIn("Only the admin", self.replies[0][1])
        self.assertIn("Only the admin", self.replies[1][1])
        self.assertIn("Current watch", self.replies[2][1])

    def test_admin_can_change_in_group(self):
        settings = self.poll([msg(1, "/watch Dune", GROUP, ADMIN)])
        self.assertEqual(settings["target_movies"], ["Dune"])
        self.assertEqual(self.replies[0][0], str(GROUP))

    def test_admin_private_chat_is_accepted_and_answered_privately(self):
        settings = self.poll([msg(1, "/dates tomorrow", ADMIN, ADMIN, chat_type="private")])
        self.assertIn("target_dates", settings)
        self.assertEqual(self.replies, [(str(ADMIN), self.replies[0][1])])

    def test_strangers_are_ignored_everywhere(self):
        settings = self.poll([msg(1, "/watch X", STRANGER, STRANGER, chat_type="private"),
                              msg(2, "/watch X", -999, ADMIN)])   # even the admin, in some other group
        self.assertNotIn("target_movies", settings)
        self.assertEqual(self.replies, [])
        self.assertEqual(settings["update_offset"], 3)

    def test_without_admin_setting_anyone_in_chat_may_change(self):
        base = {**GROUP_BASE, "telegram_admin_ids": []}
        settings = self.poll([msg(1, "/watch Dune", GROUP, FRIEND)], base=base)
        self.assertEqual(settings["target_movies"], ["Dune"])


class HelpAndMenuTests(unittest.TestCase):
    def test_help_for_admin_lists_everything(self):
        reply = tc.handle_command("/help", {}, BASE, is_admin=True)
        for cmd in ("/status", "/movies", "/watch", "/dates", "/branches", "/pause", "/resume", "/reset", "/help"):
            self.assertIn(cmd, reply)

    def test_help_for_member_lists_only_usable_commands(self):
        reply = tc.handle_command("/help", {}, BASE, is_admin=False)
        for cmd in ("/status", "/movies", "/help"):
            self.assertIn(cmd, reply)
        for cmd in ("/watch", "/dates", "/branches", "/pause", "/reset"):
            self.assertNotIn(cmd, reply)
        self.assertIn("Only the admin", reply)

    def test_start_is_help(self):
        self.assertEqual(tc.handle_command("/start", {}, BASE, is_admin=False), tc.help_text(False))

    def register(self, config):
        calls = []
        with mock.patch.object(tc, "_bot_api", lambda token, method, payload: calls.append((method, payload)) or {"ok": True}), \
             mock.patch("builtins.print"):
            self.assertTrue(tc.register_bot_commands(config))
        return {json.dumps(p["scope"], sort_keys=True): [c["command"] for c in p["commands"]] for _, p in calls}

    def test_menu_scopes_with_group_and_admin(self):
        scopes = self.register({"telegram_bot_token": "t", "telegram_chat_id": "-100", "telegram_admin_ids": ["7"]})
        everyone = ["status", "movies", "help"]
        full = [c for c, _, _ in tc.COMMANDS]
        self.assertEqual(scopes['{"type": "default"}'], everyone)
        self.assertEqual(scopes['{"type": "all_group_chats"}'], everyone)
        self.assertEqual(scopes['{"chat_id": 7, "type": "chat"}'], full)
        self.assertEqual(scopes['{"chat_id": -100, "type": "chat_member", "user_id": 7}'], full)

    def test_menu_without_admin_shows_everything(self):
        scopes = self.register({"telegram_bot_token": "t", "telegram_chat_id": "5"})
        self.assertEqual(len(scopes), 2)
        self.assertTrue(all(len(v) == len(tc.COMMANDS) for v in scopes.values()))

    def test_menu_needs_token(self):
        self.assertFalse(tc.register_bot_commands({"telegram_bot_token": ""}))


if __name__ == "__main__":
    unittest.main()
