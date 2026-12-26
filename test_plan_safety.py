"""python3 -m unittest test_plan_safety"""
import unittest

import plan_safety as ps

LIFTS = {"Deadlift": {"1RM": 100}, "Clean": {"1RM": 50, "2RM": 53}, "Hang Power Clean": {"1RM": 57.5},
         "Clean & Jerk": {"1RM": 58}, "Back Squat": {"1RM": 67}}
SHOULDER = [{"area": "Linkerschouder", "severity": "matig", "status": "actief",
             "avoid": ["Push", "overhead"], "worsened_on": "2026-11-27", "description": ""}]


class PlanSafety(unittest.TestCase):
    def names(self, text, inj=SHOULDER, **kw):
        return {v["name"] for v in ps.check(text, LIFTS, inj, **kw)}

    def test_weights(self):
        self.assertEqual(self.names("- AMRAP 3: Deadlift **100 kg** (100% 1RM) — cap op 3–4 reps"), {"Deadlift"})
        self.assertEqual(self.names("Reset in AMRAP 3 (100 kg = 100% 1RM)", workout_text="15 Deadlifts @ 135/95"), {"Deadlift"})
        self.assertEqual(self.names("Deadlift 60–85 kg"), {"Deadlift"})
        self.assertEqual(self.names("Deadlift 225 lbs"), {"Deadlift"})
        for ok in ("Deadlift 60 kg (1RM: 100 kg)", "Deadlift **75 kg** (75% van 100 kg)",
                   "Hang power cleans 42,5 kg", "Neem 40 g eiwit"):
            self.assertEqual(self.names(ok), set(), ok)
        self.assertEqual(self.names("Back squat 60 kg", strength=True), set())
        self.assertEqual(self.names("Back squat 60 kg"), {"Back Squat"})

    def test_moves_rejected(self):
        for bad in ("| Push-ups | **Hand-elevated Push-ups** (hoge box) |",
                    "Push-ups → knee push-ups", "Vervang HSPU door pike push-ups",
                    "Doe 10 push-ups per ronde", "Hand-elevated push-ups i.p.v. gewone push-ups",
                    "Geen haast. Doe 5 burpees.", "10 push-ups → unbroken"):
            self.assertTrue(self.names(bad), bad)

    def test_moves_allowed(self):
        for ok in ("Push-ups en HSPU volledig vervangen. Zie hieronder.",
                   "**Push-ups/HSPU → vervangen door Ring Rows of Banded Pull-aparts** (geen schouderbelasting)",
                   "Wall Walks, Push-ups en Devil's Press zijn verboden.", "| Wall Walk | **Ring rows** |",
                   "Ring rows i.p.v. push-ups", "Geen push-ups vandaag", "Push-ups → ring rows",
                   "Dumbbell Push Press → strictly forbidden; substitute both with goblet squats (22.5kg)."):
            self.assertEqual(self.names(ok), set(), ok)
        self.assertEqual(self.names("Doe 10 push-ups", inj=[]), set())
        self.assertEqual(self.names("Doe 10 push-ups", inj=[{**SHOULDER[0], "status": "hersteld"}]), set())

    def test_retry_then_sanitize(self):
        calls = []
        def call(messages):
            calls.append(messages)
            return "Rustig starten\n- Deadlift 100 kg"
        out = ps.checked_generate(call, "p", LIFTS, SHOULDER)
        self.assertEqual(len(calls), 2)
        self.assertNotIn("100 kg", out)
        self.assertIn("Deadlift: maximaal 75 kg", out)
        self.assertEqual(ps.check(out, LIFTS, SHOULDER), [])


if __name__ == "__main__":
    unittest.main()
