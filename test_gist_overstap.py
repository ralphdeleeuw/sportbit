"""python3 -m unittest test_gist_overstap"""
import contextlib
import copy
import io
import json
import unittest

import gist_overstap as go


class Resp:
    def __init__(self, data=None, raw=b"", status=200):
        self.data, self.content, self.status_code, self.ok = data, raw, status, status < 400

    def json(self):
        return copy.deepcopy(self.data)


class FakeGitHub:
    """Kleine nabootsing van de Gist-API, inclusief afgekapte grote bestanden."""
    def __init__(self, files):
        self.gists = {"oud": {"description": "sportbit", "public": False, "files": dict(files)}}
        self.writes = []

    def view(self, gid):
        g = self.gists[gid]
        return {"id": gid, "description": g["description"], "public": g["public"], "files": {
            n: {"size": len(c.encode()), "truncated": len(c) > 500, "content": c[:500], "raw_url": f"raw/{gid}/{n}"}
            for n, c in g["files"].items()}}

    def request(self, method, url, timeout=None, params=None, json=None):
        if url.startswith("raw/"):
            _, gid, name = url.split("/")
            return Resp(raw=self.gists[gid]["files"][name].encode())
        gid = url[len(go.API):].strip("/")
        if method != "GET":
            self.writes.append((method, gid))
        if method == "POST":
            gid = "nieuw"
            self.gists[gid] = {"description": json["description"], "public": json["public"], "files": {}}
        if json:
            for n, v in json["files"].items():
                self.gists[gid]["files"].pop(n, None)
                if v:
                    self.gists[gid]["files"][n] = v["content"]
        return Resp(self.view(gid) if gid else [self.view(i) for i in self.gists])


STATE = {"signed_up": {}, "class_capacity": {"2026-12-27_09:00": {
    "booked": 2, "participants": [{"name": "Onbekend Persoon", "avatar": "https://x/y.jpg"}]}}}
FILES = {"sportbit_state.json": json.dumps(STATE), "groot.json": "é" * 900, "debug_prs.html": "<html>",
         "withings_token.json": "{}", "health_input.json": '{"a": 1}'}


class Overstap(unittest.TestCase):
    def setUp(self):
        self.gh = FakeGitHub(FILES)

    def run_(self, fn, *a, **k):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            fn(self.gh, *a, **k)
        return out.getvalue()

    def test_dry_run_writes_nothing(self):
        self.run_(go.copy, "oud", dry_run=True)
        self.assertEqual(self.gh.writes, [])

    def test_copy_is_complete_secret_and_clean(self):
        self.run_(go.copy, "oud")
        new = self.gh.gists["nieuw"]
        self.assertFalse(new["public"])
        self.assertEqual(new["files"]["groot.json"], FILES["groot.json"])
        self.assertIn("withings_token.json", new["files"])
        self.assertNotIn("debug_prs.html", new["files"])
        self.assertNotIn("Onbekend", str(new["files"]))
        self.assertEqual(self.gh.gists["oud"]["files"], FILES)

    def test_copy_again_updates_same_gist(self):
        self.run_(go.copy, "oud")
        self.gh.gists["oud"]["files"]["health_input.json"] = '{"a": 2}'
        self.run_(go.copy, "oud")
        self.assertEqual(set(self.gh.gists), {"oud", "nieuw"})
        self.assertEqual(self.gh.gists["nieuw"]["files"]["health_input.json"], '{"a": 2}')

    def test_never_overwrites_after_switch(self):
        self.run_(go.copy, "oud")
        with self.assertRaises(go.Stop):
            self.run_(go.copy, "nieuw")

    def test_verify(self):
        with self.assertRaises(go.Stop):
            self.run_(go.verify, "oud")
        self.run_(go.copy, "oud")
        with self.assertRaisesRegex(go.Stop, "nog naar de oude"):
            self.run_(go.verify, "oud")
        self.gh.gists["nieuw"]["files"]["health_input.json"] = '{"a": 3}'  # normaal gebruik
        self.assertIn("GIST_ID klopt", self.run_(go.verify, "nieuw"))
        self.gh.gists["oud"]["files"]["health_input.json"] = '{"a": 9}'
        with self.assertRaisesRegex(go.Stop, "health_input"):
            self.run_(go.verify, "nieuw")

    def test_ids_not_in_output(self):
        self.assertNotIn("nieuw", self.run_(go.copy, "oud"))


if __name__ == "__main__":
    unittest.main()
