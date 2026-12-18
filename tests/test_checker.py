"""Offline tests: no browser, no network, no real notifications. Run: python -m unittest -v"""
import json
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import checker
from cineplex_api import Snapshot
from notifier import Notifier, _truncate

TOMORROW = (date.today() + timedelta(days=1)).isoformat()
DAY_AFTER = (date.today() + timedelta(days=2)).isoformat()

VENUES = {
    "v-bsc": {"id": "v-bsc", "name": {"en": "Bashundhara City Shopping Mall, Panthapath", "bn": "বসুন্ধরা সিটি"},
              "slug": "bashundhara-city", "shortCode": "BSC", "cineplexbdLocationId": 1},
    "v-sny": {"id": "v-sny", "name": {"en": "Sony Square, Mirpur", "bn": "সনি স্কয়ার"},
              "slug": "sony-square", "shortCode": "SNY", "cineplexbdLocationId": 4},
}
MOVIES = {
    "m-av": {"id": "m-av", "title": {"en": "Avengers: Doomsday", "bn": "অ্যাভেঞ্জার্স: ডুমসডে"}, "slug": "avengers-doomsday"},
    "m-du": {"id": "m-du", "title": {"en": "Dune: Part Three", "bn": "ডুন: পার্ট থ্রি"}, "slug": "dune-part-three"},
}


def show(movie, venue, day, time="19:00", fmt="2D", seats=50, status="Selling"):
    return {"movieId": movie, "venueId": venue, "date": day, "time": time, "format": fmt,
            "availableSeats": seats, "status": status}


class MatchingTests(unittest.TestCase):
    def titles(self, movie_id):
        return checker.movie_titles(MOVIES[movie_id])

    def matches(self, movie_id, targets):
        return any(checker.is_movie_match(t, targets) for t in self.titles(movie_id))

    def test_movie_substring_match(self):
        self.assertTrue(self.matches("m-av", ["Avengers"]))
        self.assertTrue(self.matches("m-av", ["avengers doomsday"]))

    def test_bangla_title_does_not_match_everything(self):
        # Regression: Bangla titles used to normalise to "" and match every target.
        self.assertFalse(self.matches("m-du", ["Avengers"]))
        self.assertFalse(self.matches("m-du", ["Spider-Man: Brand New Day"]))

    def test_bangla_target_matches(self):
        self.assertTrue(self.matches("m-av", ["অ্যাভেঞ্জার্স"]))

    def test_movie_all(self):
        self.assertTrue(self.matches("m-du", ["ALL"]))

    def test_date_match(self):
        self.assertTrue(checker.is_date_match("2026-12-22", ["2026-12-22"]))
        self.assertTrue(checker.is_date_match("2026-12-22", [" 2026-12-21", "2026-12-22 "]))
        self.assertFalse(checker.is_date_match("2026-12-21", ["2026-12-22"]))
        self.assertTrue(checker.is_date_match("2026-12-21", ["ALL"]))

    def test_location_by_name_code_and_old_id(self):
        bsc = VENUES["v-bsc"]
        self.assertTrue(checker.is_location_match(bsc, ["Bashundhara"]))
        self.assertTrue(checker.is_location_match(bsc, ["bsc"]))
        self.assertTrue(checker.is_location_match(bsc, ["1"]))
        self.assertFalse(checker.is_location_match(bsc, ["SNY", "4"]))
        self.assertTrue(checker.is_location_match(bsc, ["ALL"]))

    def test_bookable(self):
        self.assertTrue(checker.is_bookable(show("m-av", "v-bsc", TOMORROW)))
        self.assertFalse(checker.is_bookable(show("m-av", "v-bsc", TOMORROW, seats=0)))
        self.assertFalse(checker.is_bookable(show("m-av", "v-bsc", TOMORROW, status="Cancelled")))


class StateFileTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "state.json")

    def tearDown(self):
        self.dir.cleanup()

    def test_missing_file_is_empty(self):
        self.assertEqual(checker.load_notified(self.path), set())

    def test_round_trip_and_prunes_past_dates(self):
        old = (date.today() - timedelta(days=5)).isoformat()
        checker.save_notified({f"{TOMORROW}|v|m", f"{old}|v|m"}, self.path)
        self.assertEqual(checker.load_notified(self.path), {f"{TOMORROW}|v|m"})

    def test_corrupt_file_is_empty(self):
        with open(self.path, "w") as f:
            f.write("{not json")
        self.assertEqual(checker.load_notified(self.path), set())


class RunCheckerTests(unittest.TestCase):
    """run_checker_once with a fake site snapshot and a recording notifier."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = os.path.join(self.dir.name, "state.json")
        self.sent = []
        self.snapshot = Snapshot(venues=VENUES, movies=MOVIES, shows=[
            show("m-av", "v-bsc", TOMORROW, "11:00", "3D"),
            show("m-av", "v-bsc", TOMORROW, "19:00", "2D", seats=10),
            show("m-av", "v-sny", TOMORROW, "20:00"),
            show("m-av", "v-sny", DAY_AFTER, seats=0),          # sold out: ignored
            show("m-du", "v-bsc", TOMORROW),                    # other movie: ignored
        ])
        sent = self.sent

        class RecordingNotifier:
            def __init__(self, **kw): pass
            def notify_releases(self, matches): sent.append(matches)
            def send_site_error_alert(self): sent.append("site-error")

        snapshot = self.snapshot

        class FakeClient:
            def __init__(self, page): pass
            def fetch(self): return snapshot

        env = {"CHECKER_ENABLED": "true", "TARGET_MOVIES": "Avengers", "TARGET_DATES": "ALL",
               "TARGET_LOCATIONS": "ALL"}
        self.patches = [
            mock.patch.dict(os.environ, env),
            mock.patch.object(checker, "Notifier", RecordingNotifier),
            mock.patch.object(checker, "StarCineplexClient", FakeClient),
            mock.patch.object(checker, "STATE_FILE", self.state),
            mock.patch.object(checker, "ENV_FILE", os.path.join(self.dir.name, "none.env")),
            mock.patch.object(checker, "CONFIG_FILE", os.path.join(self.dir.name, "none.json")),
            mock.patch.object(checker.telegram_control, "SETTINGS_FILE", os.path.join(self.dir.name, "bot.json")),
            mock.patch.object(checker.telegram_control, "poll_commands", lambda *a, **k: False),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.dir.cleanup()

    def test_one_combined_alert_per_check(self):
        self.assertTrue(checker.run_checker_once(checker.load_notified(), page=object()))
        self.assertEqual(len(self.sent), 1)
        matches = self.sent[0]
        self.assertEqual(sorted(m["location"] for m in matches),
                         ["Bashundhara City Shopping Mall, Panthapath", "Sony Square, Mirpur"])
        bsc = next(m for m in matches if m["location"].startswith("Bashundhara"))
        self.assertEqual(bsc["showtimes"], ["11:00 3D", "19:00 2D"])
        self.assertEqual(bsc["seats"], 60)
        self.assertEqual(bsc["url"], "https://starcineplex.com/movies/avengers-doomsday")

    def test_no_repeat_across_processes(self):
        checker.run_checker_once(checker.load_notified(), page=object())
        # A fresh process (like the next GitHub Actions run) reloads history from the file.
        checker.run_checker_once(checker.load_notified(), page=object())
        self.assertEqual(len(self.sent), 1)
        with open(self.state, encoding="utf-8") as f:
            self.assertEqual(len(json.load(f)), 2)

    def test_new_branch_alerts_only_that_branch(self):
        checker.run_checker_once(checker.load_notified(), page=object())
        self.snapshot.shows.append(show("m-av", "v-sny", DAY_AFTER, "10:00"))
        checker.run_checker_once(checker.load_notified(), page=object())
        self.assertEqual(len(self.sent), 2)
        self.assertEqual([(m["location"], m["date"]) for m in self.sent[1]], [("Sony Square, Mirpur", DAY_AFTER)])


    def test_bot_overrides_targets_and_pause(self):
        # Bot settings beat the TARGET_MOVIES=Avengers environment value.
        # Dune only shows at BSC in the fake data, so limiting to SNY finds nothing.
        checker.telegram_control.save_settings({"target_movies": ["Dune"], "target_locations": ["SNY"]})
        self.assertFalse(checker.run_checker_once(checker.load_notified(), page=object()))
        self.assertEqual(self.sent, [])
        checker.telegram_control.save_settings({"target_movies": ["Dune"]})
        self.assertTrue(checker.run_checker_once(checker.load_notified(), page=object()))
        self.assertEqual([(m["movie"], m["location"]) for m in self.sent[-1]],
                         [("Dune: Part Three", "Bashundhara City Shopping Mall, Panthapath")])
        checker.telegram_control.save_settings({"paused": True})
        before = len(self.sent)
        self.assertFalse(checker.run_checker_once(checker.load_notified(), page=object()))
        self.assertEqual(len(self.sent), before)


class NotifierFormatTests(unittest.TestCase):
    def test_combined_message_groups_and_escapes(self):
        n = Notifier(sound_alert=False, desktop_notification=False, telegram_bot_token="x", telegram_chat_id="y")
        captured = {}
        with mock.patch.object(Notifier, "send_telegram", lambda self, text, label="": captured.setdefault("tg", text)), \
             mock.patch("builtins.print"):
            n.notify_releases([
                {"movie": "Fast & <Furious>", "date": "2026-12-22", "location": "SKS Tower, Mohakhali",
                 "showtimes": ["10:00 2D"], "seats": 5, "url": "https://starcineplex.com/movies/f?a=1&b=2"},
                {"movie": "Fast & <Furious>", "date": "2026-12-22", "location": "Bali Arcade, Chattogram",
                 "showtimes": ["11:00 3D", "14:00 2D"], "seats": 9, "url": "https://starcineplex.com/movies/f?a=1&b=2"},
            ])
        text = captured["tg"]
        self.assertIn("(2 branches)", text)
        self.assertEqual(text.count("🎬"), 1)                # one movie/date group
        self.assertIn("Fast &amp; &lt;Furious&gt;", text)     # HTML-escaped
        self.assertLess(text.index("Bali Arcade"), text.index("SKS Tower"))
        self.assertIn("Tue 22 Dec 2026", text)

    def test_truncate(self):
        long = "\n".join(f"line {i}" for i in range(2000))
        out = _truncate(long, 4096)
        self.assertLessEqual(len(out), 4096)
        self.assertTrue(out.endswith("(more not shown)"))


if __name__ == "__main__":
    unittest.main()
