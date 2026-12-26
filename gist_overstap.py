#!/usr/bin/env python3
"""Verhuis de data naar een nieuwe geheime Gist, zonder de oude versiegeschiedenis.

Een Gist bewaart elke oude versie. Gegevens die later zijn opgeschoond blijven dus
leesbaar voor wie de link heeft; alleen een nieuwe Gist lost dat op.

  proef       leest alles en controleert de toegang; maakt en wijzigt niets
  kopieer     maakt de nieuwe Gist, of werkt hem bij zolang GIST_ID nog de oude is
  controleer  na de overstap: wijst GIST_ID naar de nieuwe, en is er na het kopiëren
              nog iets in de oude Gist geschreven?

Dit script verwijdert nooit een Gist. De repo is openbaar: Gist-ID's en inhoud komen
niet in de log, alleen bestandsnamen en aantallen.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys

import requests

import sport_friends

API = "https://api.github.com/gists"
NEW_DESCRIPTION = "RalphFit data (nieuw)"
MARKER = "overstap.json"  # vingerafdrukken van de oude bestanden bij het kopiëren
TIMEOUT = 40


class Stop(Exception):
    """Nette stop met een uitleg voor de log."""


def _call(session, method: str, url: str, **kw):
    resp = session.request(method, url, timeout=TIMEOUT, **kw)
    if not resp.ok:
        # Geen url in de melding: daar staat het Gist-ID in.
        raise Stop(f"GitHub weigert {method} (HTTP {resp.status_code}). Heeft GIST_TOKEN Gist-rechten?")
    return resp


def read_files(session, gist_id: str) -> dict[str, str]:
    """Alle bestanden, volledig. Stopt liever dan een afgekapt bestand te kopiëren."""
    out = {}
    for name, meta in _call(session, "GET", f"{API}/{gist_id}").json()["files"].items():
        content = meta.get("content") or ""
        if meta.get("truncated"):
            resp = _call(session, "GET", meta["raw_url"])
            content = resp.content.decode("utf-8")
        if len(content.encode("utf-8")) != meta["size"]:
            raise Stop(f"{name} is niet volledig gelezen")
        out[name] = content
    return out


def fingerprints(files: dict[str, str]) -> dict[str, str]:
    return {n: hashlib.sha256(c.encode("utf-8")).hexdigest() for n, c in files.items()}


def prepare(files: dict[str, str]) -> dict[str, str]:
    """Wat er meegaat: alles behalve debugpagina's, en geen gegevens van andere sporters."""
    out = {n: c for n, c in files.items()
           if c.strip() and n != MARKER and not (n.startswith("debug_") and n.endswith(".html"))}
    if "sportbit_state.json" not in out:
        raise Stop("sportbit_state.json ontbreekt — is GIST_ID wel de juiste Gist?")
    state = json.loads(out["sportbit_state.json"])
    for entry in (state.get("class_capacity") or {}).values():
        if "participants" in entry:
            entry["participants"] = sport_friends.only_friends(entry["participants"])
    out["sportbit_state.json"] = json.dumps(state, indent=2, ensure_ascii=False)
    return out


def own_gists(session) -> list[dict]:
    out, page = [], 1
    while True:
        batch = _call(session, "GET", API, params={"per_page": 100, "page": page}).json()
        out += batch
        if len(batch) < 100:
            return out
        page += 1


def find_new(session) -> dict | None:
    hits = [g for g in own_gists(session)
            if g.get("description") == NEW_DESCRIPTION and MARKER in g["files"]]
    if len(hits) > 1:
        raise Stop(f"Er zijn {len(hits)} Gists met de naam '{NEW_DESCRIPTION}'. Verwijder eerst de dubbele.")
    return hits[0] if hits else None


def mask(gist_id: str) -> None:
    if os.environ.get("GITHUB_ACTIONS"):
        print(f"::add-mask::{gist_id}", flush=True)


def copy(session, current_id: str, dry_run: bool = False) -> None:
    new = find_new(session)
    if new:
        mask(new["id"])
        if new["id"] == current_id:
            raise Stop("GIST_ID wijst al naar de nieuwe Gist. Kopiëren is niet meer nodig.")
    old_files = read_files(session, current_id)
    files = prepare(old_files)
    skipped = sorted(set(old_files) - set(files))
    print(f"Oude Gist: {len(old_files)} bestanden. Gaat mee: {len(files)}. Blijft achter: {skipped or 'niets'}")
    if dry_run:
        print("Proef geslaagd: er is niets aangemaakt of gewijzigd.")
        return

    files[MARKER] = json.dumps({"old": fingerprints(old_files)}, indent=2)
    payload: dict = {n: {"content": c} for n, c in files.items()}
    if new:
        payload.update({n: None for n in new["files"] if n not in files})
        _call(session, "PATCH", f"{API}/{new['id']}", json={"files": payload})
        new_id = new["id"]
    else:
        created = _call(session, "POST", API, json={
            "description": NEW_DESCRIPTION, "public": False, "files": payload}).json()
        new_id = created["id"]
        mask(new_id)
        if created.get("public"):
            raise Stop("De nieuwe Gist is openbaar in plaats van geheim. Gebruik hem niet.")
    if read_files(session, new_id) != files:
        raise Stop("De kopie is niet gelijk aan het origineel. Stap nog niet over.")
    print(f"Kopie gecontroleerd: {len(files) - 1} bestanden zijn gelijk. De oude Gist is niet gewijzigd.")


def verify(session, current_id: str) -> None:
    new = find_new(session)
    if not new:
        raise Stop("Er is nog geen nieuwe Gist. Draai eerst 'kopieer'.")
    mask(new["id"])
    if new["id"] != current_id:
        raise Stop("GIST_ID wijst nog naar de oude Gist. Pas eerst het secret aan.")
    before = json.loads(read_files(session, new["id"])[MARKER])["old"]

    old = [g for g in own_gists(session) if g["id"] != new["id"] and "sportbit_state.json" in g["files"]]
    if not old:
        print("GIST_ID klopt. Er is geen oude Gist meer.")
        return
    if len(old) > 1:
        raise Stop(f"Er zijn {len(old)} mogelijke oude Gists; ik kan niet kiezen.")
    mask(old[0]["id"])
    now = fingerprints(read_files(session, old[0]["id"]))
    changed = sorted(n for n in set(now) | set(before) if now.get(n) != before.get(n))
    if changed:
        raise Stop(f"Na het kopiëren is nog in de oude Gist geschreven: {changed}. Verwijder hem nog niet.")
    print("GIST_ID klopt en de oude Gist is sinds het kopiëren niet meer gewijzigd.")


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "proef"
    session = requests.Session()
    session.headers.update({"Authorization": f"token {os.environ['GITHUB_TOKEN']}",
                            "Accept": "application/vnd.github+json"})
    actions = {"proef": lambda i: copy(session, i, dry_run=True),
               "kopieer": lambda i: copy(session, i),
               "controleer": lambda i: verify(session, i)}
    try:
        actions[mode](os.environ["GIST_ID"].strip())
    except Stop as exc:
        print(f"GESTOPT: {exc}")
        return 1
    except requests.RequestException as exc:
        print(f"GESTOPT: netwerkfout ({type(exc).__name__})")  # zonder url: bevat het Gist-ID
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
