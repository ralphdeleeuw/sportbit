"""python3 -m unittest test_fysio"""
import sys
import unittest
from datetime import datetime, timedelta
from unittest import mock

for name in ("pywebpush", "google_calendar_sync"):  # niet nodig voor deze tests
    sys.modules.setdefault(name, mock.MagicMock())

import autosignup as a


def tuesday(weeks=0):
    d = datetime.now(a.AMS).date() + timedelta(days=1)  # nooit vandaag: tijden kunnen al voorbij zijn
    return (d + timedelta(days=(1 - d.weekday()) % 7, weeks=weeks)).isoformat()


class Client:
    def __init__(self, slots, booked=(), window=99):
        self.slots, self.booked, self.window = slots, set(booked), window
        self.calls, self.last_signup_error = [], None

    def get_booked_occurrence_ids(self):
        if self.booked == {"kapot"}:
            raise RuntimeError
        return set(self.booked)

    def get_events(self, date):
        return [{"name": n, "starts_at": f"{date} {t}", "ends_at": f"{date} {t[:3]}50", "id": i, "is_full": full,
                 "is_booked": False, "is_on_waitlist": False, "available_slots": 0 if full else 1}
                for d, t, n, i, full in self.slots if d == date]

    def signup(self, event):
        self.calls.append(("book", event["starts_at"]))
        if event["starts_at"][:10] > tuesday(self.window):
            self.last_signup_error = "outside_window"
            return False
        for s in self.slots:
            if f"{s[0]} {s[1]}" == event["starts_at"] and s[2] == event["name"]:
                s[3] = s[3] or "nieuw"
                self.booked.add(s[3])
        return True

    def cancel(self, event):
        self.calls.append(("cancel", event["id"]))
        self.booked.discard(event["id"])
        return True


class Fysio(unittest.TestCase):
    def setUp(self):
        self.t0, self.t2 = tuesday(), tuesday(2)
        self.slots = [[self.t0, "17:30", "Fysio OREC", "a", False], [self.t0, "18:00", "Fysio OREC", "b", True],
                      [self.t0, "18:00", "Workout of the day", "w", False], [self.t2, "18:00", "Fysio OREC", None, False]]
        self.push = self.patch(a.notify, "send_notification")
        self.cal_add = self.patch(a, "create_calendar_event")
        self.cal_del = self.patch(a, "delete_calendar_event")

    def patch(self, target, name):
        p = mock.patch.object(target, name)
        self.addCleanup(p.stop)
        return p.start()

    def go(self, client, requests=None, appointments=None):
        with mock.patch.object(a.GistStateManager, "_load"):
            st = a.GistStateManager("g", "t")
        st.state["appointments"] = appointments or {}
        self.files = {k: {"action": v} for k, v in (requests or {}).items()}
        st._save = mock.Mock()
        st.load_fysio_requests = lambda: dict(self.files)
        with mock.patch.object(a, "patch_gist", side_effect=lambda g, t, f: setattr(
                self, "files", a.json.loads(f[a.FYSIO_REQUESTS_FILE]))):
            a.sync_fysio(client, st, True, False)
        return st.state

    def status(self, state):
        return {f"{s['date']}_{s['time']}": s["status"] for s in state["fysio"]["slots"]}

    def test_lists_only_fysio(self):
        c = Client(self.slots)
        self.assertEqual(self.status(self.go(c)),
                         {f"{self.t0}_17:30": "free", f"{self.t0}_18:00": "full", f"{self.t2}_18:00": "free"})
        self.assertEqual(c.calls, [])

    def test_book_new_occurrence(self):
        key = f"{self.t2}_18:00"
        st = self.go(Client(self.slots), {key: "book"})
        self.assertEqual(self.status(st)[key], "booked")
        self.assertEqual(st["appointments"]["nieuw"]["time"], "18:00")
        self.assertEqual(st["signed_up"], {})
        self.assertEqual(self.cal_add.call_count, 1)
        self.assertEqual(self.files, {})

    def test_waits_for_booking_window(self):
        key = f"{self.t2}_18:00"
        st = self.go(Client(self.slots, window=0), {key: "book"})
        self.assertIn(key, self.files)
        self.assertEqual(st["fysio"]["errors"], {})
        self.push.assert_not_called()

    def test_full_is_reported_not_booked(self):
        key = f"{self.t0}_18:00"
        c = Client(self.slots)
        st = self.go(c, {key: "book"})
        self.assertEqual(c.calls, [])
        self.assertIn("volgeboekt", st["fysio"]["errors"][key])
        self.assertEqual(self.files, {})

    def test_cancel(self):
        key = f"{self.t0}_17:30"
        appts = {"a": {"date": self.t0, "time": "17:30", "title": "Fysio OREC"}}
        c = Client(self.slots, booked=["a"])
        st = self.go(c, {key: "cancel"}, appts)
        self.assertEqual(c.calls, [("cancel", "a")])
        self.assertEqual((st["appointments"], self.status(st)[key], self.files), ({}, "free", {}))
        self.cal_del.assert_called_once()

    def test_keeps_appointment_without_booking_overview(self):
        appts = {"a": {"date": self.t0, "time": "17:30", "title": "Fysio OREC"}}
        self.assertEqual(self.go(Client(self.slots, booked=["kapot"]), {}, dict(appts))["appointments"], appts)

    def test_reads_requests_from_gist(self):
        for name, content in (("fysio_requests.json", '{"k": {"action": "book"}}'), ("ander.json", "{}")):
            resp = mock.Mock(json=lambda: {"files": {name: {"content": content}}})
            with mock.patch.object(a.requests, "get", return_value=resp):
                got = a.GistStateManager("g", "t").load_fysio_requests()
            self.assertEqual(got, {"k": {"action": "book"}} if name.startswith("fysio") else {})

    def test_failed_load_never_saves(self):
        with mock.patch.object(a.requests, "get", side_effect=RuntimeError), \
                mock.patch.object(a.requests, "patch") as patch:
            a.GistStateManager("g", "t")._save()
        patch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
