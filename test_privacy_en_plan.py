"""python3 -m unittest test_privacy_en_plan"""
import sys
import unittest
from datetime import date
from unittest import mock

for name in ("anthropic", "pywebpush"):  # niet nodig voor deze tests
    sys.modules.setdefault(name, mock.MagicMock())

import generate_running_workout as grw
import huppa_discover
import sport_friends


class Privacy(unittest.TestCase):
    def setUp(self):
        sport_friends._friends.cache_clear()
        names = "const SPORT_FRIENDS = [\n 'Anna Jansen', 'Bo de Wit',\n];"
        p = mock.patch.object(sport_friends.Path, "read_text", return_value=names)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(sport_friends._friends.cache_clear)

    def test_only_friends_without_photo(self):
        people = [{"name": n, "avatar": "https://x/y.jpg"} for n in
                  ("Anna Jansen", "Anna J.", "Anna Jacobs", "Anna", "Bo de Wit", "Bo W.", "Cas Smit")]
        self.assertEqual(sport_friends.only_friends(people),
                         [{"name": "Anna J."}, {"name": "Anna J."}, {"name": "Bo W."}, {"name": "Bo W."}])
        self.assertEqual(sport_friends.only_friends(None), [])

    def test_discovery_hides_people(self):
        raw = {"name": "WOD", "occurrenceUser": {"status": "confirmed", "id": 3},
               "occurrenceParticipants": [{"name": "Cas Smit", "avatar": "https://x"}], "email": "a@b.c"}
        out = huppa_discover.anonymize(raw)
        self.assertEqual(out["name"], "WOD")
        self.assertEqual(out["occurrenceUser"]["status"], "confirmed")
        for secret in ("Cas", "https", "a@b.c"):
            self.assertNotIn(secret, str(out))

    def test_real_list_is_readable(self):
        mock.patch.stopall()
        sport_friends._friends.cache_clear()
        self.assertTrue(sport_friends._friends())


class RunWeek(unittest.TestCase):
    H = {"program_start_date": "2026-04-18"}

    def test_restart_after_long_break(self):
        old = {"workouts": [{"date": "2026-07-19"}], "week_number": 13}
        self.assertEqual(grw._program_week(self.H, old, date(2026, 12, 26)), (1, "2026-12-26", "2026-12-26"))

    def test_restart_keeps_counting(self):
        plan = {"workouts": [{"date": "2027-01-02"}], "restarted_on": "2026-12-26"}
        self.assertEqual(grw._program_week(self.H, plan, date(2027, 1, 4))[0], 2)

    def test_running_program_unchanged(self):
        plan = {"workouts": [{"date": "2026-07-12"}]}
        self.assertEqual(grw._program_week(self.H, plan, date(2026, 7, 15)), (13, "2026-04-18", None))
        self.assertEqual(grw._program_week({}, {}, date(2026, 7, 15)), (1, None, None))


if __name__ == "__main__":
    unittest.main()
