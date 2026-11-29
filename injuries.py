"""Gedeelde blessure-informatie voor alle AI-coaches.

Blessures worden centraal opgeslagen in `health_input.json` in de Gist, onder de
sleutel `injuries`. Alle AI-coaches (WOD-uitvoeringsplan, herstel-advies,
Open Gym, thuistraining, hardloopplan en de hardloop-review) lezen dezelfde
lijst, zodat één invoer in de PWA overal doorwerkt.

Formaat in health_input.json:

    "injuries": [
      {
        "id": "1722345678901",
        "area": "linkerschouder",
        "description": "pijn bij overhead druk",
        "severity": "matig",            // licht | matig | ernstig
        "status": "actief",             // actief | herstellend | hersteld
        "since": "2026-07-20",
        "avoid": ["overhead press", "snatch"],
        "notes": "fysio adviseert geen belasting boven schouderhoogte",
        "worsened_on": "2026-08-02",    // optioneel: datum waarop klachten verergerden
        "worsened_note": "pijn ook in rust",
        "improved_on": "",              // optioneel: datum waarop klachten verminderden
        "improved_note": ""
      }
    ]

Alleen `area` is verplicht. Voor snelle handmatige invoer wordt ook vrije tekst
geaccepteerd (`"injuries": "linkerschouder pijn bij overhead"`) of een lijst met
strings. Blessures met status `hersteld` blijven in het bestand staan als
historie, maar worden niet meer aan de coaches meegegeven.
"""
from __future__ import annotations

VALID_SEVERITIES = ("licht", "matig", "ernstig")
VALID_STATUSES = ("actief", "herstellend", "hersteld")

# Statussen die als "hersteld" tellen (NL + EN, voor handmatige invoer in de Gist)
_RESOLVED = {"hersteld", "resolved", "genezen", "afgerond", "klaar", "healed"}

_SEVERITY_LABEL_NL = {
    "licht": "licht",
    "matig": "matig",
    "ernstig": "ernstig",
}
_SEVERITY_LABEL_EN = {
    "licht": "mild",
    "matig": "moderate",
    "ernstig": "severe",
}
_STATUS_LABEL_EN = {
    "actief": "active",
    "herstellend": "recovering",
    "hersteld": "resolved",
}


def _clean(value) -> str:
    return str(value).strip() if value not in (None, "") else ""


def _normalise_entry(raw) -> dict | None:
    """Zet één ruwe entry om naar een genormaliseerde blessure-dict."""
    if isinstance(raw, str):
        area = _clean(raw)
        return {"area": area, "description": "", "severity": "", "status": "actief",
                "since": "", "avoid": [], "notes": "",
                "worsened_on": "", "worsened_note": "",
                "improved_on": "", "improved_note": ""} if area else None

    if not isinstance(raw, dict):
        return None

    area = _clean(raw.get("area") or raw.get("locatie") or raw.get("body_part") or raw.get("name"))
    description = _clean(raw.get("description") or raw.get("omschrijving") or raw.get("klacht"))
    if not area and not description:
        return None

    severity = _clean(raw.get("severity") or raw.get("ernst")).lower()
    if severity not in VALID_SEVERITIES:
        severity = ""

    status = _clean(raw.get("status")).lower()
    if status in _RESOLVED:
        status = "hersteld"
    elif status not in VALID_STATUSES:
        status = "actief"

    avoid_raw = raw.get("avoid") or raw.get("vermijden") or []
    if isinstance(avoid_raw, str):
        avoid = [p.strip() for p in avoid_raw.replace(";", ",").split(",") if p.strip()]
    elif isinstance(avoid_raw, (list, tuple)):
        avoid = [_clean(p) for p in avoid_raw if _clean(p)]
    else:
        avoid = []

    return {
        "id": _clean(raw.get("id")),
        "area": area or description,
        "description": description if area else "",
        "severity": severity,
        "status": status,
        "since": _clean(raw.get("since") or raw.get("sinds")),
        "avoid": avoid,
        "notes": _clean(raw.get("notes") or raw.get("notitie") or raw.get("opmerking")),
        "worsened_on": _clean(raw.get("worsened_on") or raw.get("verergerd")),
        "worsened_note": _clean(raw.get("worsened_note")),
        "improved_on": _clean(raw.get("improved_on") or raw.get("verbeterd")),
        "improved_note": _clean(raw.get("improved_note")),
    }


def is_worsened(inj: dict) -> bool:
    """Verergerd telt alleen zolang de blessure (weer) actief is."""
    return bool(inj.get("worsened_on")) and inj.get("status") == "actief"


def parse_injuries(health_input: dict | None, include_resolved: bool = False) -> list[dict]:
    """Lees en normaliseer het `injuries`-veld uit health_input.json.

    Accepteert een lijst met dicts, een lijst met strings of één vrije-tekstregel
    (gescheiden door `;` of nieuwe regels). Herstelde blessures worden standaard
    weggefilterd.
    """
    if not isinstance(health_input, dict):
        return []

    raw = health_input.get("injuries")
    if not raw:
        return []

    if isinstance(raw, str):
        items: list = [p.strip() for p in raw.replace("\n", ";").split(";") if p.strip()]
    elif isinstance(raw, dict):
        items = [raw]
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        return []

    result = []
    for item in items:
        entry = _normalise_entry(item)
        if not entry:
            continue
        if not include_resolved and entry["status"] == "hersteld":
            continue
        result.append(entry)
    return result


def _describe(inj: dict, lang: str) -> str:
    """Eén blessure als leesbare regel."""
    nl = lang == "nl"
    parts = [inj["area"]]
    meta = []
    if inj["severity"]:
        meta.append((_SEVERITY_LABEL_NL if nl else _SEVERITY_LABEL_EN)[inj["severity"]])
    if inj["status"] and inj["status"] != "actief":
        meta.append(inj["status"] if nl else _STATUS_LABEL_EN.get(inj["status"], inj["status"]))
    if is_worsened(inj):
        meta.append(f"VERERGERD op {inj['worsened_on']}" if nl else f"WORSENED on {inj['worsened_on']}")
    if inj["improved_on"] and not is_worsened(inj):
        meta.append(f"verbeterd op {inj['improved_on']}" if nl else f"improving since {inj['improved_on']}")
    if meta:
        parts.append(f"({', '.join(meta)})")
    line = "- " + " ".join(parts)
    if inj["description"]:
        line += f": {inj['description']}"
    extra = []
    if inj["since"]:
        extra.append((f"sinds {inj['since']}" if nl else f"since {inj['since']}"))
    if inj["avoid"]:
        joined = ", ".join(inj["avoid"])
        extra.append((f"vermijden: {joined}" if nl else f"avoid: {joined}"))
    if is_worsened(inj) and inj["worsened_note"]:
        extra.append((f"verergering: {inj['worsened_note']}" if nl else f"worsening: {inj['worsened_note']}"))
    if inj["improved_on"] and not is_worsened(inj) and inj["improved_note"]:
        extra.append((f"verbetering: {inj['improved_note']}" if nl else f"improvement: {inj['improved_note']}"))
    if inj["notes"]:
        extra.append(inj["notes"])
    if extra:
        line += " — " + " | ".join(extra)
    return line


_INSTRUCTIONS_NL = (
    "Deze blessures wegen zwaarder dan elk ander advies. Programmeer of adviseer "
    "geen oefeningen die het aangedane gebied belasten: kies een veilig alternatief "
    "of schaal fors terug, en leg in je coaching-notitie kort uit welke aanpassing "
    "je om welke blessure hebt gedaan. Bewegingen onder \"vermijden\" zijn absoluut "
    "verboden — vervang ze altijd."
)
_INSTRUCTIONS_EN = (
    "These injuries override every other recommendation. Do not program or advise "
    "movements that load the affected area: pick a safe alternative or scale back "
    "sharply, and state briefly in your coaching note which adjustment you made for "
    "which injury. Movements listed under \"avoid\" are strictly forbidden — always "
    "substitute them."
)


_WORSENED_NL = (
    "Minstens één blessure is recent VERERGERD: belast dat gebied voorlopig helemaal "
    "niet, kies uitsluitend pijnvrije alternatieven, verlaag het totale volume en de "
    "intensiteit duidelijk en adviseer bij aanhoudende klachten een fysio/arts."
)
_WORSENED_EN = (
    "At least one injury has recently WORSENED: do not load that area at all for now, "
    "choose only pain-free alternatives, clearly reduce overall volume and intensity, "
    "and recommend seeing a physio/doctor if symptoms persist."
)


_IMPROVED_NL = (
    "Bij blessures die als VERBETERD zijn gemeld mag de belasting voorzichtig en "
    "geleidelijk worden opgebouwd, zolang het pijnvrij blijft; \"vermijden\" blijft gelden."
)
_IMPROVED_EN = (
    "For injuries reported as IMPROVING, load may be rebuilt cautiously and gradually "
    "as long as it stays pain-free; the \"avoid\" list still applies."
)


def format_injuries_prompt(injuries: list[dict], lang: str = "nl") -> str:
    """Bouw het prompt-blok met actieve blessures. Lege string als er geen zijn."""
    if not injuries:
        return ""
    nl = lang == "nl"
    header = (
        "⚠️ ACTIEVE BLESSURES — verplicht meenemen in het advies:"
        if nl else
        "⚠️ ACTIVE INJURIES — must be taken into account:"
    )
    lines = [_describe(inj, "nl" if nl else "en") for inj in injuries]
    instructions = _INSTRUCTIONS_NL if nl else _INSTRUCTIONS_EN
    if any(is_worsened(inj) for inj in injuries):
        instructions += " " + (_WORSENED_NL if nl else _WORSENED_EN)
    if any(inj["improved_on"] and not is_worsened(inj) for inj in injuries):
        instructions += " " + (_IMPROVED_NL if nl else _IMPROVED_EN)
    return "\n" + header + "\n" + "\n".join(lines) + "\n" + instructions + "\n"


def format_injuries_summary(injuries: list[dict], lang: str = "nl") -> str:
    """Korte één-regel samenvatting, bijv. voor een profieltabel."""
    if not injuries:
        return "geen" if lang == "nl" else "none"
    parts = []
    for inj in injuries:
        label = inj["area"]
        bits = [b for b in (inj["severity"], inj["status"] if inj["status"] != "actief" else "",
                            "verergerd" if is_worsened(inj) else "") if b]
        if bits:
            label += f" ({', '.join(bits)})"
        parts.append(label)
    return "; ".join(parts)


def injuries_from_gist_files(files: dict, include_resolved: bool = False) -> list[dict]:
    """Gemak: lees blessures direct uit een {bestandsnaam: inhoud} gist-dict."""
    import json  # noqa: PLC0415

    raw = files.get("health_input.json") or ""
    if isinstance(raw, dict):  # sommige callers geven al geparste JSON door
        return parse_injuries(raw, include_resolved)
    try:
        return parse_injuries(json.loads(raw) if raw else {}, include_resolved)
    except (ValueError, TypeError):
        return []


# ── Thuistraining: deterministische blessure-limieten ─────────────────────────
# Gespiegeld in js/injuries.js (homeWorkoutInjuryLimits) — houd beide synchroon.
# Groep → regex op area/omschrijving/vermijden/notitie (lowercase).
import re as _re  # noqa: E402

HOME_WORKOUT_GROUPS = {
    "push": _re.compile(
        r"schouder|shoulder|rotator|pols|wrist|elleboog|elbow|borst|chest|\bpec|tricep"
        r"|\barm|\bhand|push.?up|opdruk"),
    "situp": _re.compile(
        r"(^|[^e])rug|\bback\b|lumba|hernia|\bbuik|abdom|\bcore\b|\bnek\b|neck|stuit"
        r"|sit.?up|heupbuiger|hip.?flexor|\blies|groin"),
    "squat": _re.compile(
        r"knie|knee|heup|\bhip|enkel|ankle|\blies|groin|quad|hamstring|\bbil\b|glute"
        r"|kuit|calf|achilles|menisc|patell|(^|[^e])rug|\bback\b|lumba|squat|lunge"
        r"|\bbeen\b|\bbenen\b|\bleg\b|\bvoet|\bfoot|scheen|shin"),
}
HOME_WORKOUT_ALTERNATIVES = {
    "push": "glute bridges of dead bugs",
    "situp": "bird-dog of glute bridges",
    "squat": "glute bridges binnen pijnvrij bereik",
}
# De oefening zelf (voor de "vermijden"-lijst)
_HOME_WORKOUT_MOVES = {
    "push": _re.compile(r"push.?up|opdruk"),
    "situp": _re.compile(r"sit.?up|crunch"),
    "squat": _re.compile(r"squat|lunge"),
}
# Mobiliteit die bij een ernstige/verergerde blessure in die groep wordt weggelaten
HOME_WORKOUT_MOBILITY_EXCLUDE = {
    "push": {"mob_chest", "mob_shoulder", "mob_wrist", "mob_lat"},
    "situp": {"mob_t_spine"},
    "squat": {"mob_pigeon", "mob_quad", "mob_ankle"},
}


def _injury_factor(inj: dict) -> float:
    """Fractie van de normale reps die nog mag (0 = overslaan)."""
    if is_worsened(inj) or inj.get("severity") == "ernstig":
        return 0.0 if inj.get("status") != "herstellend" else 0.5
    base = {"licht": 0.7, "matig": 0.5}.get(inj.get("severity") or "", 0.5)
    if inj.get("status") == "herstellend":
        base = min(1.0, round(base + 0.2, 2))
    return base


def home_workout_injury_limits(injuries: list[dict]) -> dict:
    """Per oefengroep (push/situp/squat) de strengste limiet uit de actieve blessures.

    Returns {groep: {"factor": float, "areas": [str], "alternative": str}} plus
    "exclude_mobility": set met mobility-id's.
    """
    limits: dict = {}
    exclude: set[str] = set()
    for inj in injuries or []:
        if inj.get("status") == "hersteld":
            continue
        text = " ".join([inj.get("area", ""), inj.get("description", ""),
                         " ".join(inj.get("avoid") or []), inj.get("notes", "")]).lower()
        avoid_text = " ".join(inj.get("avoid") or []).lower()
        factor = _injury_factor(inj)
        for group, rx in HOME_WORKOUT_GROUPS.items():
            if not rx.search(text):
                continue
            # Oefening expliciet onder "vermijden" → altijd overslaan
            f = 0.0 if _HOME_WORKOUT_MOVES[group].search(avoid_text) else factor
            cur = limits.get(group)
            if cur is None or f < cur["factor"]:
                limits[group] = {"factor": f, "areas": [inj["area"]],
                                 "alternative": HOME_WORKOUT_ALTERNATIVES[group]}
            elif inj["area"] not in cur["areas"]:
                cur["areas"].append(inj["area"])
            if factor == 0.0:  # ernstig/verergerd → ook gerelateerde mobiliteit weglaten
                exclude |= HOME_WORKOUT_MOBILITY_EXCLUDE[group]
    limits["exclude_mobility"] = exclude
    return limits


def injuries_key(injuries: list[dict]) -> str:
    """Vingerafdruk van de actieve blessures — gespiegeld in js/injuries.js (injuriesKey)."""
    rows = sorted(
        "|".join([inj.get("area", ""), inj.get("severity", ""), inj.get("status", ""),
                  inj.get("worsened_on", ""), inj.get("improved_on", "")])
        for inj in injuries or [] if inj.get("status") != "hersteld"
    )
    return ";".join(rows)
