"""Harde veiligheidscheck op AI-trainingsteksten.

De prompt vraagt het model om blessures en 1RM's te respecteren, maar dat is geen
garantie. Deze module controleert de gegenereerde tekst in code:

- een gewicht boven de grens (75% van het 1RM in een metcon, 90% bij krachtwerk)
  wordt afgekeurd;
- een beweging die door een actieve blessure verboden is, wordt afgekeurd als hij
  wordt voorgeschreven (ook als "alternatief"). Noemen dat hij vervalt mag wel.

checked_generate() laat het model één keer herstellen; wat daarna nog fout is,
wordt uit de tekst verwijderd en vervangen door een duidelijke waarschuwing.

De bewegingen en grenzen zijn gespiegeld in js/safety.js — houd beide synchroon.
"""
from __future__ import annotations

import logging
import math
import re

from injuries import HOME_WORKOUT_GROUPS, injuries_key, is_worsened

log = logging.getLogger(__name__)

SAFETY_VERSION = 1
METCON_CAP = 0.75
STRENGTH_CAP = 0.90
LBS = 0.4536

# (naam, regex, tags)
_MOVES = [(n, re.compile(rx, re.I), set(tags.split())) for n, rx, tags in [
    ("Handstand push-ups", r"\bhspu'?s?\b|(handstand|pike).?push.?ups?", "push overhead"),
    ("Push-ups", r"push.?ups?\b|opdruk\w*", "push"),
    ("Wall walks / handstand", r"wall.?walks?|handstand.?(walk|hold)\w*|inchworms?", "push overhead"),
    ("Burpees", r"burpees?", "push"),
    ("Devil's press", r"devil.?s?.?press(es)?", "push overhead"),
    ("Push press", r"push.?press(es)?", "push overhead"),
    ("Jerk", r"\bjerks?\b", "push overhead"),
    ("Shoulder press", r"(shoulder|overhead|strict|military|arnold).?press(es)?", "push overhead"),
    ("Bench press", r"(bench|floor|chest).?press(es)?", "push"),
    ("Dips", r"\bdips?\b", "push"),
    ("Muscle-ups", r"muscle.?ups?|\b[br]?mu'?s?\b", "push pull"),
    ("Thrusters", r"thrusters?", "push overhead squat"),
    ("Wall balls", r"wall.?balls?", "push overhead squat"),
    ("Overhead squat", r"overhead.?squats?|\bohs\b", "overhead squat"),
    ("Snatch", r"snatch(es)?\b(?!.?grip)", "overhead"),
    ("Overhead dragen/lunges", r"overhead.?(walking.?)?(lunge|carr|hold|walk)\w*", "overhead"),
    ("Squats", r"squats?\b|pistols?\b", "squat"),
    ("Lunges", r"lunges?\b", "lunge"),
    ("Box jumps", r"box.?jumps?", "jump"),
    ("Double unders", r"double.?unders?", "jump"),
    ("Pull-ups", r"(pull|chin).?ups?\b|toes.?to.?bar|\b[tc]2b\b|chest.?to.?bar", "pull"),
    ("Deadlift", r"deadlifts?|\brdl\b", "hinge"),
    ("Hardlopen", r"\brun(ning)?\b|hardlopen", "run"),
]]
_AVOID_TAGS = [(re.compile(rx, re.I), tag) for rx, tag in [
    (r"push|druk|duw|press", "push"), (r"overhead|boven", "overhead"),
    (r"squat|knieb", "squat"), (r"lunge|uitval", "lunge"), (r"pull|trek|hangen", "pull"),
    (r"deadlift|hinge|tillen", "hinge"), (r"\brun|hardlo|rennen", "run"),
    (r"jump|spring|sprong", "jump"),
]]

_ARROW = re.compile(r"→|->|=>|⇒")
_REPLACE = re.compile(r"vervang|replace|substitut|swap", re.I)
_BY = re.compile(r"\b(?:door|with|by)\b", re.I)
_STRONG = re.compile(r"verboden|vermijd|overslaan|\bskip|avoid|forbidden|vervalt|vervallen|"
                     r"schrap|weglaten|\bsla\b.*\bover\b|off.?limits|uitgesloten", re.I)
_WEAK_BEFORE = re.compile(r"\b(geen|niet|no|not|never|nooit|zonder|without)\b[^.;:]{0,25}$", re.I)
_WEAK_AFTER = re.compile(r"^\W{0,4}(\w+\W+)?(niet|not)\b", re.I)
_PACE = re.compile(r"unbroken|\bsets?\b|tempo|rustig|steady|\breps?\b", re.I)


def banned_moves(injuries: list[dict] | None) -> dict[str, str]:
    """{beweging: blessuregebied} die nu niet voorgeschreven mag worden."""
    out: dict[str, str] = {}
    for inj in injuries or []:
        if inj.get("status") == "hersteld":
            continue
        tags: set[str] = set()
        named: set[str] = set()
        for term in inj.get("avoid") or []:
            hit = {tag for rx, tag in _AVOID_TAGS if rx.search(term)}
            tags |= hit
            if not hit:
                named |= {n for n, rx, _ in _MOVES if rx.search(term)}
        if not tags and not named and (is_worsened(inj) or inj.get("severity") != "licht"):
            text = f"{inj.get('area', '')} {inj.get('description', '')}".lower()
            if HOME_WORKOUT_GROUPS["push"].search(text):
                tags |= {"push", "overhead"}
            if HOME_WORKOUT_GROUPS["squat"].search(text):
                tags |= {"squat", "lunge", "jump"}
        for name, _, move_tags in _MOVES:
            if name in named or move_tags & tags:
                out.setdefault(name, inj.get("area", ""))
    return out


def _lift_table(barbell_lifts: dict | None) -> list[tuple[str, re.Pattern, float]]:
    rows = []
    for name, rms in (barbell_lifts or {}).items():
        vals = [float(v) for v in (rms or {}).values() if isinstance(v, (int, float))]
        if not vals or "+" in name or "(" in name:
            continue
        rx = re.escape(name.lower()).replace(r"\ \&\ ", r"\s*(?:&|and|en|\+)\s*").replace(r"\ ", r"[\s-]+")
        rows.append((name, re.compile(rf"\b{rx}(?:e?s)?\b", re.I), max(vals)))
    # Langste naam eerst: "hang power clean" vóór "clean"
    return sorted(rows, key=lambda r: -len(r[0]))


def _find_lifts(text: str, table) -> list[tuple[int, str, float]]:
    found, buf = [], text
    for name, rx, rm in table:
        for m in rx.finditer(buf):
            found.append((m.start(), name, rm))
        buf = rx.sub(lambda m: " " * len(m.group()), buf)
    return found


def _cap_kg(rm: float, cap: float) -> float:
    return math.floor(rm * cap / 2.5) * 2.5


_WEIGHT = re.compile(r"(\d+(?:[.,]\d+)?)(?:\s*[/–-]\s*(\d+(?:[.,]\d+)?))?\s*\**\s*(kg|kilo|lbs?)\b", re.I)
_REFERENCE = re.compile(r"(1\s?RM\D{0,6}|%\s*(?:van|of)\s*(?:je\s*)?)$", re.I)


def _weight_violations(sentence: str, table, default, cap: float) -> list[tuple[str, float]]:
    if re.search(r"lichaamsgewicht|body.?weight|eiwit|protein", sentence, re.I):
        return []
    lifts = _find_lifts(sentence, table)
    out = []
    for m in _WEIGHT.finditer(sentence):
        if _REFERENCE.search(sentence[:m.start()].replace("*", "")):
            continue  # "1RM: 100 kg" is een verwijzing, geen voorschrift
        kg = max(float(g.replace(",", ".")) for g in m.groups()[:2] if g)
        if m.group(3).lower().startswith("lb"):
            kg *= LBS
        if lifts:
            _, name, rm = min(lifts, key=lambda x: abs(x[0] - m.start()))
        elif default:
            name, rm = default
        else:
            continue
        if kg > rm * cap + 0.5:
            out.append((name, _cap_kg(rm, cap)))
    return out


def _prescribed(segment: str, rx: re.Pattern, replacement: bool) -> bool:
    for m in rx.finditer(segment):
        before, after = segment[:m.start()], segment[m.end():]
        if _WEAK_BEFORE.search(before) or _WEAK_AFTER.search(after) or _STRONG.search(segment):
            continue
        if not replacement and _REPLACE.search(segment):
            continue
        return True
    return False


def _move_violation(sentence: str, rx: re.Pattern) -> bool:
    if not rx.search(sentence):
        return False
    # "A i.p.v. B": A is het voorschrift, B vervalt
    parts = re.split(r"\bipv\b|in plaats van|instead of", sentence, maxsplit=1, flags=re.I)
    if len(parts) == 2:
        return _prescribed(parts[0], rx, True)
    arrows = _ARROW.split(sentence)
    if len(arrows) > 1:
        right = " → ".join(arrows[1:])
        if _PACE.search(right) and not _REPLACE.search(right) and rx.search(arrows[0]) \
                and not _STRONG.search(sentence):
            return True
        return _prescribed(right, rx, True)
    if _REPLACE.search(sentence):
        split = _BY.split(sentence[_REPLACE.search(sentence).start():], maxsplit=1)
        if len(split) == 2:
            return _prescribed(split[1], rx, True)
    return _prescribed(sentence, rx, False)


def _sentences(line: str) -> list[str]:
    line = re.sub(r"i\.p\.v\.", "ipv", line, flags=re.I)
    if line.lstrip().startswith("|"):
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        return [" → ".join(cells)]
    return [s for s in re.split(r"(?<=[.;!?])\s+", line) if s.strip()]


def check(text: str, barbell_lifts: dict | None, injuries: list[dict] | None,
          workout_text: str = "", strength: bool = False) -> list[dict]:
    """Alle overtredingen: [{line, kind, name, limit|area}]. Lege lijst = veilig."""
    table = _lift_table(barbell_lifts)
    cap = STRENGTH_CAP if strength else METCON_CAP
    in_wod = {(n, rm) for _, n, rm in _find_lifts(workout_text, table)}
    default = next(iter(in_wod)) if len(in_wod) == 1 else None
    banned = banned_moves(injuries)
    rules = [(n, rx, banned[n]) for n, rx, _ in _MOVES if n in banned]
    out = []
    for i, line in enumerate(text.split("\n")):
        if line.lstrip().startswith("#"):
            continue
        for sentence in _sentences(line):
            plain = sentence.replace("*", "")
            for name, limit in _weight_violations(plain, table, default, cap):
                out.append({"line": i, "kind": "gewicht", "name": name, "limit": limit})
            for name, rx, area in rules:
                if _move_violation(plain, rx):
                    out.append({"line": i, "kind": "beweging", "name": name, "area": area})
    return out


def is_strength(title: str, description: str = "") -> bool:
    """Krachtonderdeel (5x3, RPE …) i.p.v. een metcon op tijd."""
    if re.search(r"metcon|amrap|emom|for time|rounds", f"{title} {description}", re.I):
        return False
    return bool(re.search(r"\brpe\b|\d\s*x\s*\d|\d-\d-\d|heavy|\b[1-5]\s?rm\b|weightlifting", f"{title} {description}", re.I))


def describe(v: dict) -> str:
    if v["kind"] == "gewicht":
        return f"{v['name']}: maximaal {v['limit']:g} kg"
    return f"{v['name']}: niet doen ({v['area']})"


def rules_prompt(barbell_lifts: dict | None, injuries: list[dict] | None,
                 workout_text: str = "", strength: bool = False) -> str:
    """Harde grenzen voor in de prompt (worden daarna ook in code gecontroleerd)."""
    cap = STRENGTH_CAP if strength else METCON_CAP
    lines = [f"\nHARD SAFETY LIMITS (checked by code, violations are rejected):\n"
             f"- Never prescribe more than {int(cap * 100)}% of the 1RM, also when RX or the coach notes are heavier."]
    seen = {n: rm for _, n, rm in _find_lifts(workout_text, _lift_table(barbell_lifts))}
    lines += [f"  {n}: max {_cap_kg(rm, cap):g} kg" for n, rm in seen.items()]
    banned = banned_moves(injuries)
    if banned:
        lines.append("- Never prescribe these movements, in ANY variation (elevated, knee, light, "
                     "dumbbell), nor as a substitute or skill tip: " + ", ".join(banned) + ".")
    return "\n".join(lines) + "\n"


def sanitize(text: str, violations: list[dict]) -> str:
    """Verwijder regels met een overtreding en zet er een duidelijke grens voor terug."""
    if not violations:
        return text
    bad = {v["line"] for v in violations}
    kept = [ln for i, ln in enumerate(text.split("\n")) if i not in bad]
    notes = list(dict.fromkeys(describe(v) for v in violations))
    head = "**⚠️ Aangepast door de veiligheidscheck**\n\n" + "\n".join(f"- {n}" for n in notes)
    focus = ""
    if kept and kept[0].upper().startswith("FOCUS:"):  # Open Gym: moet de eerste regel blijven
        focus = kept.pop(0) + "\n\n"
    return focus + head + "\n\n" + "\n".join(kept).strip()


def checked_generate(call, prompt: str, barbell_lifts: dict | None, injuries: list[dict] | None,
                     workout_text: str = "", strength: bool = False) -> str:
    """call(messages) → tekst. Controleert, laat één keer herstellen en schoont zo nodig op."""
    args = (barbell_lifts, injuries, workout_text, strength)
    messages = [{"role": "user", "content": prompt}]
    text = call(messages)
    violations = check(text, *args)
    if not violations:
        return text
    notes = list(dict.fromkeys(describe(v) for v in violations))
    log.warning("Veiligheidscheck keurt AI-tekst af: %s", "; ".join(notes))
    try:
        retry = call(messages + [
            {"role": "assistant", "content": text},
            {"role": "user", "content": "Your text breaks these hard safety limits:\n- " + "\n- ".join(notes)
             + "\nRewrite the complete text so it respects them. Same language, format and length. "
               "Return only the text."},
        ])
    except Exception as exc:  # noqa: BLE001 — dan de eerste versie opschonen
        log.warning("Herstelpoging mislukt: %s", exc)
        retry = ""
    if retry:
        text, violations = retry, check(retry, *args)
    if violations:
        log.warning("Na herstel nog %d overtreding(en) — regels verwijderd", len(violations))
    return sanitize(text, violations)


def safety_meta(injuries: list[dict] | None) -> dict:
    """Stempel waarmee de PWA ziet dat de tekst gecontroleerd is, en met welke blessures."""
    return {"version": SAFETY_VERSION, "injuries_key": injuries_key(injuries or [])}
