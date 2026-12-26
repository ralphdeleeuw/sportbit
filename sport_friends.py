"""Privacy: van andere sporters bewaren we alleen je sportvrienden, zonder foto.

De lijst staat op één plek: SPORT_FRIENDS in js/core.js. Matchen werkt hetzelfde als
isSportFriend() daar. Is de lijst niet te lezen, dan wordt er niemand bewaard.
"""
from __future__ import annotations

import logging
import re
from functools import lru_cache
from pathlib import Path

log = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _friends() -> tuple[tuple[str, list[str]], ...]:
    try:
        source = (Path(__file__).parent / "js" / "core.js").read_text(encoding="utf-8")
        block = re.search(r"const SPORT_FRIENDS = \[(.*?)\];", source, re.S).group(1)
    except (OSError, AttributeError):
        log.warning("SPORT_FRIENDS niet gevonden in js/core.js — geen deelnemers bewaard")
        return ()
    return tuple(p for p in map(_parts, re.findall(r"'([^']+)'", block)) if p[1])


def _parts(name: str) -> tuple[str, list[str]]:
    words = (name or "").lower().replace(".", "").split()
    return (words[0] if words else "", words[1:])


def is_friend(name: str) -> bool:
    first, rest = _parts(name)
    if not rest:
        return False  # alleen een voornaam is te weinig
    initial = len(rest) == 1 and len(rest[0]) == 1
    return any(
        first == f_first and (rest == f_rest or (initial and rest[0] in {w[0] for w in f_rest}))
        for f_first, f_rest in _friends()
    )


def only_friends(participants: list[dict] | None) -> list[dict]:
    """[{"name": "Erik H."}] — alleen vrienden; achternaam wordt een initiaal, foto vervalt."""
    out = []
    for p in participants or []:
        name = (p.get("name") or "").strip()
        if is_friend(name):
            words = name.split()
            out.append({"name": f"{words[0]} {words[-1][0].upper()}."})
    return out
