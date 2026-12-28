#!/usr/bin/env python3
"""
Huppa Auto Sign-Up for CrossFit Hilversum

Automatically signs up for WOD classes on a weekly schedule.
Run via cron or manually. Dry-run mode enabled by default.

Usage:
    python3 autosignup.py                  # dry-run (default)
    python3 autosignup.py --live           # actually sign up
    python3 autosignup.py --days 8         # look ahead 8 days (default: 8)
    python3 autosignup.py --live --sync-calendar  # sign up and sync to Google Calendar
    python3 autosignup.py --live --fysio   # alleen fysio: tijden ophalen, aanvragen uit de app uitvoeren

State management:
    A GitHub Gist is used to persist state between runs (signed up / manually cancelled events).
    Set GIST_ID and GITHUB_TOKEN environment variables.
"""

import argparse
import json
import logging
import os
import re
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import requests

import notify
import sport_friends
from gist_utils import file_content as gist_file_content, load_gist, patch_gist
from google_calendar_sync import GoogleCalendarSync

# ──────────────────────────────────────────────────────────────
# Configuration
# ──────────────────────────────────────────────────────────────

HUPPA_API_BASE = "https://api.huppa.app"

# Weekly schedule: list of (weekday_number, time) pairs
# Weekday numbers: 0=Mon, 1=Tue, 2=Wed, 3=Thu, 4=Fri, 5=Sat, 6=Sun
SCHEDULE = [
    (0, "20:00"),  # Monday 20:00
    (2, "08:00"),  # Wednesday 08:00
    (3, "20:00"),  # Thursday 20:00
    (6, "09:00"),  # Sunday 09:00
]

DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

# Lessen die nooit automatisch geboekt worden
EXCLUDED_CLASS_NAMES = {"Open Gym"}


def is_appointment(name: str | None) -> bool:
    """Gratis Huppa-afspraak (bijv. "Fysio OREC"): geen workout, kost geen credit.

    Zelfde regel staat in js/core.js (isAppointment).
    """
    return "fysio" in (name or "").lower()


# Fysio OREC zit op dinsdag in de box. De app toont de vrije tijden zoveel weken vooruit.
FYSIO_WEEKDAY = 1
FYSIO_WEEKS = 8
# Aanvragen uit de app: {"YYYY-MM-DD_HH:MM": {"action": "book"|"cancel", "requested_at": ...}}.
# Een eigen bestand, zodat een lopende run (die sportbit_state.json in zijn geheel
# terugschrijft) een net gemaakte aanvraag niet kan overschrijven.
FYSIO_REQUESTS_FILE = "fysio_requests.json"

# Huppa occurrenceUser-statussen die een échte annulering aangeven. Alleen bij
# deze statussen (of een volledig ontbrekende occurrenceUser) beschouwen we een
# inschrijving als opgezegd. Een onbekende status laten we voor de zekerheid
# als "nog ingeschreven" gelden, zodat we niemand ten onrechte uitschrijven.
CANCELLED_USER_STATUSES = {"cancelled", "canceled", "declined", "removed", "rejected"}

# Familieleden waarvan inschrijvingen zichtbaar moeten zijn in de PWA
FAMILY_MEMBERS = [
    {"name": "Laura", "email_env": "HUPPA_EMAIL_LAURA", "password_env": "HUPPA_PASSWORD_LAURA"},
    {"name": "Eva",   "email_env": "HUPPA_EMAIL_EVA",   "password_env": "HUPPA_PASSWORD_EVA"},
]

# Gist filename for state storage
GIST_FILENAME = "sportbit_state.json"

# Amsterdam timezone
AMS = ZoneInfo("Europe/Amsterdam")

# ──────────────────────────────────────────────────────────────
# Logging
# ──────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("huppa")


# ──────────────────────────────────────────────────────────────
# Gist State Manager
# ──────────────────────────────────────────────────────────────

class GistStateManager:
    """
    Persists signup state to a GitHub Gist between runs.

    State structure:
    {
        "signed_up": {
            "<occurrence_id>": {
                "date": "2026-03-09",
                "time": "20:00",
                "title": "CrossFit WOD",
                "signed_up_at": "2026-03-02T00:01:00"
            }
        },
        "cancelled": {
            "<occurrence_id>": {
                "date": "2026-03-09",
                "time": "20:00",
                "title": "CrossFit WOD",
                "cancelled_at": "2026-03-02T12:00:00"
            }
        },
        "appointments": {  # fysio: geen workout, telt niet mee in het tegoed
            "<occurrence_id>": {"date": "...", "time": "...", "title": "Fysio OREC"}
        },
        "fysio": {  # dinsdagtijden voor de app, zie sync_fysio
            "updated_at": "...",
            "slots": [{"date", "time", "end", "title", "available", "status"}],
            "errors": {"YYYY-MM-DD_HH:MM": "waarom een aanvraag niet lukte"}
        }
    }
    """

    def __init__(self, gist_id: str, github_token: str):
        self.gist_id = gist_id
        self.token = github_token
        self.headers = {
            "Authorization": f"token {github_token}",
            "Accept": "application/vnd.github+json",
        }
        self.state = {"signed_up": {}, "cancelled": {}}
        self.loaded = False
        self._load()

    def _load(self):
        """Load state from Gist."""
        try:
            resp = requests.get(
                f"https://api.github.com/gists/{self.gist_id}",
                headers=self.headers,
                timeout=10,
            )
            resp.raise_for_status()
            files = resp.json().get("files", {})
            if GIST_FILENAME in files:
                # file_content valt terug op raw_url als GitHub het bestand
                # afkapt (>1 MB); anders zouden we state met niets overschrijven.
                content = gist_file_content(files[GIST_FILENAME], self.token) or "{}"
                self.state = json.loads(content)
                self.state.setdefault("signed_up", {})
                self.state.setdefault("cancelled", {})
                self.state.setdefault("exclusions", {})
                # Verwijder SportBit entries (numerieke IDs) van na 1 juni 2026 — historie bewaren
                HUPPA_MIGRATION_DATE = "2026-06-01"
                self.state["signed_up"] = {
                    k: v for k, v in self.state["signed_up"].items()
                    if not k.isdigit() or v.get("date", "") < HUPPA_MIGRATION_DATE
                }
                self.state["cancelled"] = {
                    k: v for k, v in self.state["cancelled"].items()
                    if not k.isdigit() or v.get("date", "") < HUPPA_MIGRATION_DATE
                }
                self._move_appointments()
                # Prune stale exclusions and family bookings (past dates)
                today_str = datetime.now(AMS).date().isoformat()
                self.state["exclusions"] = {
                    k: v for k, v in self.state["exclusions"].items()
                    if k[:10] >= today_str
                }
                self.state["vacations"] = [
                    v for v in self.state.get("vacations", []) or []
                    if (v.get("to") or "") >= today_str
                ]
                self.state.setdefault("family_bookings", {})
                self.state["family_bookings"] = {
                    k: v for k, v in self.state["family_bookings"].items()
                    if k[:10] >= today_str
                }
                log.info(
                    "Loaded state: %d signed up, %d cancelled, %d exclusions.",
                    len(self.state["signed_up"]),
                    len(self.state["cancelled"]),
                    len(self.state["exclusions"]),
                )
            else:
                log.info("No existing state found in Gist; starting fresh.")
            self.loaded = True
        except Exception as e:
            log.error("Failed to load state from Gist: %s", e)

    def _move_appointments(self):
        """Haal fysio-afspraken uit de lessen.

        Alle workout-tellingen en AI-coaches lezen signed_up/cancelled, dus daar
        horen ze niet in. Een als afgemeld gemarkeerde afspraak die volgens Huppa
        wel is bezocht, blijft als afspraak bewaard; de rest vervalt (staat hij
        nog geboekt, dan pakt de scan hem vanzelf weer op).
        """
        appointments = self.state.setdefault("appointments", {})
        attended = {
            (h.get("date"), h.get("time"))
            for h in (self.state.get("huppa_account") or {}).get("history", [])
            if is_appointment(h.get("name"))
        }
        for source in ("signed_up", "cancelled"):
            for eid, info in list(self.state[source].items()):
                if not is_appointment(info.get("title")):
                    continue
                del self.state[source][eid]
                if source == "signed_up" or (info.get("date"), info.get("time")) in attended:
                    appointments[eid] = {k: info.get(k, "") for k in ("date", "time", "title")}

    def _save(self):
        """Save state to Gist."""
        if not self.loaded:
            log.error("State niet opgeslagen: laden was mislukt, opslaan zou alles overschrijven.")
            return
        try:
            resp = requests.patch(
                f"https://api.github.com/gists/{self.gist_id}",
                headers=self.headers,
                json={"files": {GIST_FILENAME: {"content": json.dumps(self.state, indent=2)}}},
                timeout=10,
            )
            resp.raise_for_status()
            log.info("State saved to Gist.")
        except Exception as e:
            log.error("Failed to save state to Gist: %s", e)

    def is_excluded(self, date: str, time: str) -> bool:
        return f"{date}_{time}" in self.state.get("exclusions", {})

    def vacation_for(self, date: str) -> dict | None:
        """Geef de vakantieperiode (uit de PWA) waar `date` in valt, of None.

        Perioden staan in state["vacations"] als [{"from": "YYYY-MM-DD", "to": ..., "note": ...}].
        """
        for v in self.state.get("vacations", []) or []:
            if (v.get("from") or "") <= date <= (v.get("to") or ""):
                return v
        return None

    def is_cancelled(self, occurrence_id: str) -> bool:
        return str(occurrence_id) in self.state["cancelled"]

    def is_signed_up_by_script(self, occurrence_id: str) -> bool:
        return str(occurrence_id) in self.state["signed_up"]

    def mark_signed_up(self, occurrence_id: str, date: str, time: str, title: str):
        self.state["signed_up"][str(occurrence_id)] = {
            "date": date,
            "time": time,
            "title": title,
            "signed_up_at": datetime.now().isoformat(timespec="seconds"),
        }
        self._save()

    def is_appointment_saved(self, occurrence_id: str) -> bool:
        return str(occurrence_id) in self.state.get("appointments", {})

    def save_appointment(self, occurrence_id: str, date: str, time: str, title: str):
        self.state.setdefault("appointments", {})[str(occurrence_id)] = {
            "date": date, "time": time, "title": title,
        }
        self._save()

    def remove_appointment(self, occurrence_id: str):
        self.state.get("appointments", {}).pop(str(occurrence_id), None)
        self._save()

    def load_fysio_requests(self) -> dict[str, dict]:
        raw = load_gist(self.gist_id, self.token).get(FYSIO_REQUESTS_FILE)
        return json.loads(raw) if raw else {}

    def finish_fysio_requests(self, handled: dict[str, dict]):
        """Haal uitgevoerde aanvragen weg; wat intussen in de app is gewijzigd blijft staan."""
        if not handled:
            return
        current = self.load_fysio_requests()
        left = {k: v for k, v in current.items() if handled.get(k) != v}
        patch_gist(self.gist_id, self.token, {FYSIO_REQUESTS_FILE: json.dumps(left, indent=2)})

    def save_fysio(self, fysio: dict):
        self.state["fysio"] = fysio
        self._save()

    def mark_cancelled(self, occurrence_id: str, date: str, time: str, title: str):
        self.state["cancelled"][str(occurrence_id)] = {
            "date": date,
            "time": time,
            "title": title,
            "cancelled_at": datetime.now().isoformat(timespec="seconds"),
        }
        self.state["signed_up"].pop(str(occurrence_id), None)
        self._save()

    def batch_update_capacity(self, capacity_updates: dict[str, dict]) -> None:
        """Update class capacity data for multiple slots and save once.

        capacity_updates: {"YYYY-MM-DD_HH:MM": {"available": int, "is_full": bool}}
        """
        if not capacity_updates:
            return
        self.state.setdefault("class_capacity", {})
        checked_at = datetime.now().isoformat(timespec="seconds")
        for key, data in capacity_updates.items():
            existing = self.state["class_capacity"].get(key, {})
            self.state["class_capacity"][key] = {
                **existing,
                **data,
                "checked_at": checked_at,
            }
        # Keep only the last 90 days of capacity data
        cutoff = (datetime.now().date() - timedelta(days=90)).isoformat()
        self.state["class_capacity"] = {
            k: v for k, v in self.state["class_capacity"].items()
            if k[:10] >= cutoff
        }
        # Ruim ook lessen op die nog met alle deelnemers en foto-links zijn opgeslagen.
        for entry in self.state["class_capacity"].values():
            if "participants" in entry:
                entry["participants"] = sport_friends.only_friends(entry["participants"])
        self._save()
        log.info("Capacity data updated for %d slots.", len(capacity_updates))

    def update_huppa_account(self, account: dict) -> None:
        """Sla het Huppa-maandoverzicht (abonnement, credits, historie) op."""
        if not account:
            return
        self.state["huppa_account"] = account
        self._save()
        log.info("Huppa-overzicht opgeslagen: %d maanden, %d lessen in historie.",
                 len(account.get("months", {})), len(account.get("history", [])))

    def update_family_bookings(self, bookings: dict[str, list[str]]) -> None:
        """Sla family bookings op in state en persist naar gist."""
        self.state["family_bookings"] = bookings
        self._save()
        log.info("Family bookings opgeslagen: %d slots.", len(bookings))
        for key, members in sorted(bookings.items()):
            log.info("  %s: %s", key, members)

    def detect_manual_cancellations(self, events: list[dict], booked_occurrence_ids: set | None = None):
        booked_occurrence_ids = booked_occurrence_ids or set()
        newly_cancelled = []
        for event in events:
            # Lessen buiten het boekingsvenster komen zonder occurrence-id binnen;
            # daar valt niets aan te matchen.
            if not event.get("id"):
                continue
            eid = str(event["id"])
            if eid in self.state["signed_up"] and eid not in self.state["cancelled"]:
                # Bepaal of de sporter nog ingeschreven staat in Huppa. We schrijven
                # alleen uit bij een ondubbelzinnig signaal:
                #  - geen occurrenceUser meer (booking helemaal verdwenen), of
                #  - een status die expliciet "geannuleerd" betekent.
                # Een wachtlijst-plek of een onbekende status telt als nog ingeschreven,
                # zodat we niemand ten onrechte als uitgeschreven markeren in de PWA.
                # /users/me/occurrences laat occurrenceUser soms ten onrechte leeg zien
                # terwijl er wel een actieve boeking is; bookings-and-waitlists is hier
                # betrouwbaarder, dus die telt als die de booking wél ziet. We matchen
                # op occurrence-id (niet tijdstip), want op hetzelfde tijdstip kan een
                # andere les (bijv. Open Gym naast Workout of the Day) wél geboekt zijn.
                user_status = event.get("occurrence_user_status")
                still_registered = (
                    event.get("is_booked", False)
                    or event.get("is_on_waitlist", False)
                    or eid in booked_occurrence_ids
                    or (user_status is not None
                        and str(user_status).lower() not in CANCELLED_USER_STATUSES)
                )
                if not still_registered:
                    title = event.get("name", "?")
                    starts_at = event.get("starts_at", "")
                    date_str = starts_at[:10] if starts_at else "?"
                    time_str = starts_at[11:16] if len(starts_at) > 15 else "?"
                    log.info(
                        "Detected manual cancellation for occurrence %s (%s %s %s).",
                        eid, title, date_str, time_str,
                    )
                    self.mark_cancelled(eid, date_str, time_str, title)
                    newly_cancelled.append(eid)
        if newly_cancelled:
            log.info("Marked %d occurrence(s) as manually cancelled.", len(newly_cancelled))
        return newly_cancelled


# ──────────────────────────────────────────────────────────────
# Huppa Client
# ──────────────────────────────────────────────────────────────

class HuppaClient:
    def __init__(self, email: str, password: str, subdomain: str):
        self.session = requests.Session()
        self.session.headers.update({
            "Accept": "application/json",
            "Content-Type": "application/json",
            "X-Subdomain": subdomain,
            "Origin": f"https://{subdomain}.huppa.app",
            "Referer": f"https://{subdomain}.huppa.app/",
        })
        self.email = email
        self.password = password
        self.subdomain = subdomain

    def login(self) -> bool:
        log.info("Logging in to Huppa as %s ...", self.email)
        resp = self.session.post(
            f"{HUPPA_API_BASE}/auth/login",
            json={"email": self.email, "password": self.password},
            timeout=20,
        )
        if resp.status_code == 200:
            log.info("Huppa login successful.")
            return True
        log.error("Huppa login failed: %s %s", resp.status_code, resp.text[:200])
        return False

    def _get_with_reauth(self, url: str, **kwargs) -> requests.Response:
        resp = self.session.get(url, **kwargs)
        if resp.status_code == 401:
            log.info("Session expired, re-authenticating...")
            self.login()
            resp = self.session.get(url, **kwargs)
        return resp

    @staticmethod
    def _normalize_event(evt: dict) -> dict:
        """Convert camelCase API fields to snake_case with Amsterdam-local datetime strings."""
        def parse_utc(s: str) -> str:
            if not s:
                return ""
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            return dt.astimezone(AMS).strftime("%Y-%m-%d %H:%M")

        trainers = [t.get("name") for t in (evt.get("trainers") or []) if t.get("name")]
        occurrence_user_status = (evt.get("occurrenceUser") or {}).get("status")
        # Sinds de Huppa-update levert /users/me/occurrences ook de deelnemers
        # ("Erik H.", "Ralph D.", ...) met avatar-URL mee, net als in de app.
        # Privacy: alleen sportvrienden bewaren, als "Erik H." en zonder foto.
        participants = sport_friends.only_friends(evt.get("occurrenceParticipants"))
        return {
            "id": evt.get("id"),
            # Huppa maakt een occurrence pas aan zodra iemand de les boekt. Tot
            # dan komt de les binnen als "pattern_slot": geen id, wel een
            # schedulePatternSlotId + datum, waarmee we hem alsnog kunnen boeken.
            "schedule_pattern_slot_id": evt.get("schedulePatternSlotId"),
            "date": evt.get("date") or (evt.get("startsAt") or "")[:10],
            "name": evt.get("name", "CrossFit WOD"),
            "starts_at": parse_utc(evt.get("startsAt", "")),
            "ends_at": parse_utc(evt.get("endsAt", "")),
            "available_slots": evt.get("availableSlots", 0),
            "booked_slots": evt.get("bookedSlots", 0),
            "is_full": evt.get("isFull", False),
            "is_booked": occurrence_user_status == "confirmed",
            "occurrence_user_status": occurrence_user_status,
            "is_on_waitlist": evt.get("occurrenceWaitlistId") is not None,
            "is_eligible_to_book": evt.get("isEligibleToBook", True),
            "organization_id": (evt.get("category") or {}).get("organizationId"),
            "trainers": trainers,
            "participants": participants,
            "description": evt.get("description") or "",
            "room": (evt.get("room") or {}).get("name", ""),
            "location": (evt.get("location") or {}).get("name", ""),
            "credit_cost": evt.get("creditCost"),
            "in_late_cancellation_window": evt.get("isInLateCancellationWindow", False),
        }

    def get_events(self, date: str) -> list[dict]:
        resp = self._get_with_reauth(
            f"{HUPPA_API_BASE}/users/me/occurrences",
            params={"date": date},
            timeout=20,
        )
        resp.raise_for_status()
        data = resp.json()
        raw = data if isinstance(data, list) else data.get("data", data.get("occurrences", []))
        normalized = [self._normalize_event(e) for e in raw]
        log.debug("Fetched %d events for %s: %s", len(normalized), date,
                  [(e["starts_at"], e["name"]) for e in normalized])
        return normalized

    def get_bookings(self) -> list[dict]:
        """Haal actieve boekingen op via bookings-and-waitlists.

        De /users/me/occurrences endpoint laat een occurrenceUser soms leeg
        zien terwijl er wel degelijk een boeking bestaat (gezien bij
        familieleden); deze endpoint geeft het echte boekingsoverzicht zoals
        de Huppa-app dat ook toont. Geeft per niet-geannuleerde boeking een
        dict {"id": occurrence_id, "starts_at": "YYYY-MM-DD HH:MM"} terug.
        We geven ook het occurrence-id mee (niet alleen het tijdstip): op
        hetzelfde tijdstip kunnen meerdere losse lessen staan (bijv. Workout
        of the Day én Open Gym om 20:00), en matchen op alleen het tijdstip
        zou dan ten onrechte ook de les waar je niet voor ingeschreven bent
        als geboekt markeren.
        """
        resp = self._get_with_reauth(
            f"{HUPPA_API_BASE}/users/me/bookings-and-waitlists",
            params={"filter": "upcoming"},
            timeout=20,
        )
        resp.raise_for_status()
        data = resp.json()
        bookings = []
        for group in data.get("data", []):
            for occ in group.get("occurrences", []):
                booking = occ.get("booking")
                if not booking or booking.get("cancelledAt") is not None:
                    continue
                starts_at = occ.get("startsAt", "")
                occ_id = occ.get("id")
                if not starts_at or occ_id is None:
                    continue
                dt = datetime.fromisoformat(starts_at.replace("Z", "+00:00"))
                bookings.append({
                    "id": str(occ_id),
                    "starts_at": dt.astimezone(AMS).strftime("%Y-%m-%d %H:%M"),
                })
        return bookings

    def get_booked_slots(self) -> list[str]:
        """Tijdstippen ('YYYY-MM-DD HH:MM') van alle actieve boekingen.

        Gebruikt voor de familie-weergave, waar alleen het tijdstip nodig is
        (niet welke specifieke les). Zie get_bookings() voor id-based matching.
        """
        return [b["starts_at"] for b in self.get_bookings()]

    def get_booked_occurrence_ids(self) -> set[str]:
        """Set van occurrence-ids waarvoor een actieve boeking bestaat."""
        return {b["id"] for b in self.get_bookings()}

    def get_me(self) -> dict:
        resp = self._get_with_reauth(f"{HUPPA_API_BASE}/users/me", timeout=20)
        resp.raise_for_status()
        data = resp.json()
        return data.get("data", data) if isinstance(data, dict) else {}

    def get_credits(self, since: str, max_pages: int = 10) -> list[dict]:
        """Creditlog (nieuwste eerst) tot en met de maand `since` ('YYYY-MM')."""
        entries: list[dict] = []
        for page in range(1, max_pages + 1):
            resp = self._get_with_reauth(f"{HUPPA_API_BASE}/users/me/credits",
                                         params={"page": page}, timeout=20)
            resp.raise_for_status()
            body = resp.json()
            rows = body.get("data", [])
            entries.extend(rows)
            oldest = min((r.get("createdAt") or "9999" for r in rows), default="")
            if not rows or not (body.get("links") or {}).get("next") or oldest[:7] < since:
                break
        return entries

    def get_past_bookings(self, max_pages: int = 6) -> list[dict]:
        """Gevolgde lessen (nieuwste eerst) uit bookings-and-waitlists?filter=past."""
        out: list[dict] = []
        for page in range(1, max_pages + 1):
            resp = self._get_with_reauth(f"{HUPPA_API_BASE}/users/me/bookings-and-waitlists",
                                         params={"filter": "past", "page": page}, timeout=20)
            resp.raise_for_status()
            body = resp.json()
            for group in body.get("data", []):
                for occ in group.get("occurrences", []):
                    booking = occ.get("booking") or {}
                    if booking.get("cancelledAt") or not occ.get("startsAt"):
                        continue
                    dt = datetime.fromisoformat(occ["startsAt"].replace("Z", "+00:00")).astimezone(AMS)
                    out.append({
                        "date": dt.strftime("%Y-%m-%d"),
                        "time": dt.strftime("%H:%M"),
                        "name": occ.get("name", ""),
                        "status": booking.get("status"),
                        "checked_in": bool(booking.get("checkedInAt")),
                    })
            if (body.get("meta") or {}).get("last_page", 1) <= page:
                break
        return out

    def signup(self, event: dict) -> bool:
        org_id = event.get("organization_id")
        occ_id = event.get("id")
        slot_id = event.get("schedule_pattern_slot_id")
        if not org_id or not (occ_id or slot_id):
            log.error("Cannot sign up: missing organization_id or id in event %s", event)
            return False

        if occ_id:
            # Bestaande occurrence: boeken op het occurrence-id.
            url = f"{HUPPA_API_BASE}/organizations/{org_id}/occurrences/{occ_id}/booking"
            payload: dict = {}
            label = f"occurrence {occ_id}"
        else:
            # Nog geen occurrence (pattern slot): Huppa maakt hem aan op basis
            # van het slot-id plus de datum van de les.
            url = f"{HUPPA_API_BASE}/organizations/{org_id}/occurrences/booking"
            payload = {
                "schedulePatternSlotId": slot_id,
                "schedulePatternSlotDate": event.get("date") or event.get("starts_at", "")[:10],
            }
            label = f"pattern slot {slot_id} op {payload['schedulePatternSlotDate']}"

        self.last_signup_error = None
        resp = self.session.post(url, json=payload, timeout=20)
        if resp.status_code in (200, 201, 204):
            log.info("Signed up for %s.", label)
            return True
        # Huppa vereist een specifiek abonnement als er meerdere actief zijn
        if resp.status_code == 422:
            body = resp.json()
            # Een les buiten het boekingsvenster is geen fout: de run van de
            # volgende nacht ligt dichter bij de les en kan hem wél boeken.
            if "booking window" in str(body.get("message", "")).lower():
                log.info("Boekingsvenster nog niet open voor %s.", label)
                self.last_signup_error = "outside_window"
                return False
            if body.get("code") == "multiple_booking_products_available":
                products = body.get("data", {}).get("userProducts", [])
                if products:
                    product_id = products[0]["id"]
                    log.info("Meerdere abonnementen beschikbaar, gebruik product %s.", product_id)
                    resp = self.session.post(
                        url, json={**payload, "userProductId": product_id}, timeout=20)
                    if resp.status_code in (200, 201, 204):
                        log.info("Signed up for %s (product %s).", label, product_id)
                        return True
        log.error("Sign-up failed for %s: %s %s", label, resp.status_code, resp.text[:200])
        return False

    def cancel(self, event: dict) -> bool:
        org_id = event.get("organization_id")
        occ_id = event.get("id")
        if not org_id or not occ_id:
            log.error("Cannot cancel: missing organization_id or id in event %s", event)
            return False
        resp = self.session.delete(
            f"{HUPPA_API_BASE}/organizations/{org_id}/occurrences/{occ_id}/booking",
            timeout=20,
        )
        if resp.status_code in (200, 204):
            log.info("Cancelled booking for occurrence %s.", occ_id)
            return True
        log.error("Cancel failed for occurrence %s: %s %s", occ_id, resp.status_code, resp.text[:200])
        return False


# ──────────────────────────────────────────────────────────────
# Google Calendar Helper
# ──────────────────────────────────────────────────────────────

def create_calendar_event(event: dict, date: datetime, sync_calendar: bool) -> bool:
    if not sync_calendar:
        return True

    try:
        creds_json = os.environ.get("GOOGLE_CREDENTIALS")
        if not creds_json:
            log.warning("GOOGLE_CREDENTIALS not set; skipping calendar sync.")
            return True

        cal_sync = GoogleCalendarSync(creds_json=creds_json)
        title = event.get("name", "CrossFit WOD")
        starts_at = event.get("starts_at", "")

        # Huppa returns "YYYY-MM-DD HH:MM" in Amsterdam time — add timezone for Google Calendar
        start_dt = datetime.fromisoformat(starts_at).replace(tzinfo=AMS)
        end_dt = start_dt + timedelta(hours=1)
        # Een fysio-afspraak duurt korter dan een les: gebruik de echte eindtijd.
        if is_appointment(title) and event.get("ends_at", "") > starts_at:
            end_dt = datetime.fromisoformat(event["ends_at"]).replace(tzinfo=AMS)

        event_details = {
            "summary": title,
            "description": f"Huppa Occurrence ID: {event.get('id')}",
            "start": {"dateTime": start_dt.isoformat()},
            "end": {"dateTime": end_dt.isoformat()},
        }

        result = cal_sync.create_event(
            calendar_id=os.environ.get("CALENDAR_ID", "primary"),
            event_details=event_details
        )
        log.info("Created Google Calendar event: %s", result.get("id"))
        return True

    except Exception as e:
        log.error("Failed to create Google Calendar event: %s", str(e))
        return False


def delete_calendar_event(occurrence_id: str, sync_calendar: bool) -> bool:
    if not sync_calendar:
        return True

    try:
        creds_json = os.environ.get("GOOGLE_CREDENTIALS")
        if not creds_json:
            log.warning("GOOGLE_CREDENTIALS not set; skipping calendar delete.")
            return True

        cal_sync = GoogleCalendarSync(creds_json=creds_json)
        calendar_id = os.environ.get("CALENDAR_ID", "primary")
        calendar_events = cal_sync.find_events_by_huppa_id(occurrence_id, calendar_id)

        if not calendar_events:
            log.info("No Google Calendar event found for Huppa occurrence %s.", occurrence_id)
            return True

        for cal_event in calendar_events:
            cal_sync.delete_event(cal_event["id"], calendar_id)
            log.info("Deleted Google Calendar event %s for Huppa occurrence %s.", cal_event["id"], occurrence_id)

        return True

    except Exception as e:
        log.error("Failed to delete Google Calendar event for Huppa occurrence %s: %s", occurrence_id, str(e))
        return False


# ──────────────────────────────────────────────────────────────
# Core Logic
# ──────────────────────────────────────────────────────────────

def fetch_family_bookings(subdomain: str, days_ahead: int) -> dict[str, list[str]]:
    """Haal inschrijvingen op van familieleden via hun eigen Huppa accounts.

    Geeft een dict terug: {"YYYY-MM-DD_HH:MM": ["Laura", "Eva"]}
    """
    family_bookings: dict[str, list[str]] = {}
    today = datetime.now(AMS).date()
    horizon_str = (today + timedelta(days=days_ahead)).isoformat()
    today_str = today.isoformat()

    for member in FAMILY_MEMBERS:
        email = os.environ.get(member["email_env"])
        password = os.environ.get(member["password_env"])
        if not email or not password:
            log.debug("Familie-inschrijvingen voor %s overgeslagen: geen credentials.", member["name"])
            continue
        try:
            client = HuppaClient(email, password, subdomain)
            if not client.login():
                log.warning("Login mislukt voor %s; inschrijvingen overgeslagen.", member["name"])
                continue
            for starts_at in client.get_booked_slots():
                date_str, time_str = starts_at.split(" ")
                if not (today_str <= date_str <= horizon_str):
                    continue
                key = f"{date_str}_{time_str}"
                family_bookings.setdefault(key, [])
                if member["name"] not in family_bookings[key]:
                    family_bookings[key].append(member["name"])
            log.info("Familie-inschrijvingen opgehaald voor %s.", member["name"])
        except Exception as exc:
            log.error("Fout bij ophalen inschrijvingen voor %s: %s", member["name"], exc)

    return family_bookings


def _ams(iso: str) -> datetime | None:
    if not iso:
        return None
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(AMS)
    except ValueError:
        return None


def fetch_account_overview(client: "HuppaClient") -> dict:
    """Bouw het Huppa-maandoverzicht: abonnement, credits per maand en historie.

    Late afmeldingen en no-shows komen uit de creditlog van Huppa, zodat ze
    niet meer handmatig gemarkeerd hoeven te worden. Gevolgde lessen komen uit
    de boekingshistorie (per lesdatum).
    """
    me = client.get_me()
    membership = me.get("activeUserMembership") or {}
    quota_match = re.match(r"\s*(\d+)\s*x", membership.get("membershipName") or "")
    today = datetime.now(AMS).date()
    first = today.replace(day=1)
    since = (first - timedelta(days=150)).strftime("%Y-%m")  # ~6 maanden

    months: dict[str, dict] = {}

    def month(key: str) -> dict:
        return months.setdefault(key, {"attended": 0, "late_cancellations": 0, "no_shows": 0})

    late_list = []
    for c in client.get_credits(since):
        dt = _ams(c.get("createdAt"))
        if not dt or dt.strftime("%Y-%m") < since or dt.date() > today:
            continue
        if is_appointment(c.get("activityName")):
            continue
        reason = c.get("description")
        key = dt.strftime("%Y-%m")
        if reason == "late_cancellation":
            month(key)["late_cancellations"] += 1
        elif reason == "no_show":
            month(key)["no_shows"] += 1
        else:
            continue
        late_list.append({"at": dt.strftime("%Y-%m-%d %H:%M"), "type": reason,
                          "activity": c.get("activityName") or ""})

    history = [h for h in client.get_past_bookings() if h["date"][:7] >= since]
    for h in history:
        if is_appointment(h["name"]):
            continue
        # Een no-show staat ook in de historie; die telt via de creditlog.
        if h["status"] in (None, "attended") or h["checked_in"]:
            month(h["date"][:7])["attended"] += 1

    last_check_in = _ams(me.get("lastCheckIn"))
    next_payment = _ams(membership.get("nextPaymentAt"))
    return {
        "updated_at": datetime.now(AMS).isoformat(timespec="seconds"),
        "membership": {
            "name": membership.get("membershipName"),
            "status": membership.get("status"),
            "quota": int(quota_match.group(1)) if quota_match else None,
            "next_payment_at": next_payment.strftime("%Y-%m-%d") if next_payment else None,
            "contract_ends_at": (membership.get("contractEndsAt") or None),
        },
        "bookings_this_month": me.get("bookingsThisMonth"),
        "total_bookings": me.get("totalBooking"),
        "last_check_in": last_check_in.strftime("%Y-%m-%d %H:%M") if last_check_in else None,
        "months": dict(sorted(months.items())),
        "late_cancellations": late_list,
        "history": history,
    }


def find_target_slots(days_ahead: int) -> list[tuple]:
    """Return (date, time) pairs for scheduled classes within the look-ahead window."""
    today = datetime.now(AMS).date()
    target_weekdays = {weekday for weekday, _ in SCHEDULE}
    slots = []
    for offset in range(1, days_ahead + 1):  # Start bij 1 om vandaag over te slaan
        d = today + timedelta(days=offset)
        if d.weekday() in target_weekdays:
            for weekday, time in SCHEDULE:
                if d.weekday() == weekday:
                    slots.append((d, time))
    return slots


def find_event_at_time(events: list[dict], date_str: str, target_time: str) -> dict | None:
    # Huppa starts_at format: "YYYY-MM-DD HH:MM"
    # Sla uitgesloten lessen (bijv. Open Gym) over — alleen CrossFit WOD boeken.
    # Geef voorkeur aan een les waar de sporter al voor ingeschreven is.
    prefix = f"{date_str} {target_time}"
    eligible = [e for e in events if e.get("name") not in EXCLUDED_CLASS_NAMES
                and not is_appointment(e.get("name"))]
    for event in eligible:
        if event.get("starts_at", "").startswith(prefix) and event.get("is_booked", False):
            return event
    for event in eligible:
        if event.get("starts_at", "").startswith(prefix):
            return event
    return None


def sync_fysio(client: HuppaClient, state: GistStateManager, sync_calendar: bool, dry_run: bool):
    """Fysio op dinsdag: aanvragen uit de app uitvoeren en de tijden voor de app bewaren.

    Een les waarvan het boekingsvenster nog dicht is blijft als aanvraag staan; elke
    nachtelijke run probeert het opnieuw. Alle andere aanvragen worden afgehandeld, ook
    als het niet lukt: dan ziet Ralph de reden in de app en als melding.
    """
    now = datetime.now(AMS)
    now_str = now.strftime("%Y-%m-%d %H:%M")
    today = now.date()
    first = today + timedelta(days=(FYSIO_WEEKDAY - today.weekday()) % 7)
    dates = [(first + timedelta(weeks=i)).isoformat() for i in range(FYSIO_WEEKS)]

    # Zonder betrouwbaar boekingsoverzicht geen afspraken als afgezegd behandelen.
    try:
        booked_ids = client.get_booked_occurrence_ids()
    except Exception as exc:
        log.warning("Fysio: boekingsoverzicht niet beschikbaar: %s", exc)
        booked_ids = None

    def fetch(date_str: str) -> dict[str, dict]:
        """Fysio-tijden van één dag, op tijdstip. Bij gelijke tijd wint de eigen of een vrije plek."""
        slots: dict[str, dict] = {}
        for event in client.get_events(date_str):
            starts = event.get("starts_at", "")
            if not is_appointment(event.get("name")) or starts <= now_str or starts[:10] != date_str:
                continue
            if event.get("id") and str(event["id"]) in (booked_ids or ()):
                event["is_booked"] = True
            key = f"{date_str}_{starts[11:16]}"
            rank = (event["is_booked"], event["is_on_waitlist"], not event["is_full"])
            if key not in slots or rank > (slots[key]["is_booked"], slots[key]["is_on_waitlist"],
                                           not slots[key]["is_full"]):
                slots[key] = event
        return slots

    days: dict[str, dict[str, dict]] = {}
    for date_str in dates:
        try:
            days[date_str] = fetch(date_str)
        except Exception as exc:
            log.warning("Fysio: tijden voor %s niet opgehaald: %s", date_str, exc)

    previous = state.state.get("fysio") or {}
    errors = {k: v for k, v in (previous.get("errors") or {}).items() if k.replace("_", " ") > now_str}
    handled: dict[str, dict] = {}

    def fail(key: str, reason: str):
        errors[key] = reason
        notify.send_notification("Fysio niet gelukt ⚠️", f"{key.replace('_', ' ')}: {reason}")

    try:
        requests_ = {} if dry_run else state.load_fysio_requests()
    except Exception as exc:
        log.warning("Fysio: aanvragen niet geladen: %s", exc)
        requests_ = {}

    for key, req in sorted(requests_.items()):
        date_str = key[:10]
        if key.replace("_", " ") <= now_str:
            handled[key] = req
            if req.get("action") == "book":
                fail(key, "het boekingsvenster ging niet op tijd open")
            continue
        if date_str not in days:
            if date_str in dates:
                continue  # ophalen mislukte: volgende run opnieuw
            handled[key] = req
            fail(key, "geen fysio op deze dag")
            continue
        event = days[date_str].get(key)
        if req.get("action") == "cancel":
            handled[key] = req
            if not event or not event["is_booked"]:
                errors.pop(key, None)
            elif client.cancel(event):
                errors.pop(key, None)
                event["is_booked"] = False
                (booked_ids or set()).discard(str(event["id"]))
                state.remove_appointment(event["id"])
                delete_calendar_event(str(event["id"]), sync_calendar)
                notify.send_notification("Fysio afgemeld", f"{key.replace('_', ' ')} is afgezegd.")
            else:
                fail(key, "afmelden mislukt — doe het in de Huppa-app")
            continue

        if event and event["is_booked"]:
            handled[key] = req
            errors.pop(key, None)
        elif not event:
            handled[key] = req
            fail(key, "deze tijd bestaat niet meer")
        elif event["is_full"]:
            handled[key] = req
            fail(key, "deze tijd is net volgeboekt")
        elif client.signup(event):
            handled[key] = req
            errors.pop(key, None)
            event["is_booked"] = True
            notify.send_notification("Fysio geboekt ✅", f"{event['name']} op {key.replace('_', ' om ')}")
            if not event.get("id"):
                # Huppa maakt de afspraak pas bij het boeken aan: haal het id op.
                try:
                    fresh = fetch(date_str).get(key)
                    if fresh and fresh.get("id"):
                        event["id"] = fresh["id"]
                except Exception as exc:
                    log.warning("Fysio: id van de nieuwe afspraak niet opgehaald: %s", exc)
            if booked_ids is not None and event.get("id"):
                booked_ids.add(str(event["id"]))
        elif client.last_signup_error == "outside_window":
            errors.pop(key, None)  # blijft als aanvraag staan
        else:
            handled[key] = req
            fail(key, "boeken mislukt — probeer opnieuw of boek in de Huppa-app")

    # Afspraken en agenda gelijktrekken, ook als er in de Huppa-app zelf is geboekt of afgezegd.
    for date_str, slots in days.items():
        for key, event in slots.items():
            if not event.get("id"):
                continue
            eid, saved = str(event["id"]), state.is_appointment_saved(event["id"])
            if event["is_booked"] and not saved:
                state.save_appointment(eid, date_str, key[11:], event["name"])
                create_calendar_event(event, now, sync_calendar)
            elif saved and not event["is_booked"] and not event["is_on_waitlist"] and booked_ids is not None:
                state.remove_appointment(eid)
                delete_calendar_event(eid, sync_calendar)

    out = []
    for date_str in dates:
        if date_str not in days:  # ophalen mislukt: laat staan wat we hadden
            out += [s for s in previous.get("slots") or [] if s.get("date") == date_str]
            continue
        for key, event in sorted(days[date_str].items()):
            out.append({
                "date": date_str, "time": key[11:], "end": event.get("ends_at", "")[11:16],
                "title": event["name"], "available": event["available_slots"],
                "status": "booked" if event["is_booked"] else "waitlist" if event["is_on_waitlist"]
                          else "full" if event["is_full"] else "free",
            })
    state.save_fysio({"updated_at": now.isoformat(timespec="seconds"), "slots": out, "errors": errors})
    # Pas na het opslaan: valt de run eerder om, dan blijft de aanvraag gewoon staan.
    state.finish_fysio_requests(handled)
    # De log is openbaar: alleen aantallen, geen gekozen tijden.
    log.info("Fysio: %d tijden (%s), %d aanvragen afgehandeld, %d wachten.", len(out),
             ", ".join(f"{d}: {len(days[d])}" for d in dates if d in days),
             len(handled), len(requests_) - len(handled))
    sample = next((e for slots in days.values() for e in slots.values()), None)
    if sample:
        log.info("Fysio voorbeeld: %s", {k: sample.get(k) for k in (
            "name", "starts_at", "ends_at", "available_slots", "credit_cost", "is_eligible_to_book")})


def send_weekly_summary(email: str, password: str, subdomain: str):
    client = HuppaClient(email, password, subdomain)
    if not client.login():
        log.error("Aborting: login failed.")
        sys.exit(1)

    today = datetime.now(AMS).date()
    day_names_nl = ["Ma", "Di", "Wo", "Do", "Vr", "Za", "Zo"]

    # Het overzicht gaat over de week ma–zo na de zondag-run. GitHub start
    # geplande runs soms uren te laat (gezien: zondag 18:03 → maandag 00:06);
    # valt de run al op maandag, dan begint de week vandaag en niet morgen.
    week_start = today if today.weekday() == 0 else today + timedelta(days=1)
    week_days = [week_start + timedelta(days=i) for i in range(7)]

    # Echte boekingen komen uit bookings-and-waitlists: de occurrenceUser-status
    # in /users/me/occurrences is vaak leeg terwijl je wél ingeschreven bent.
    try:
        bookings = client.get_bookings()
    except Exception as exc:
        log.warning("Could not fetch bookings: %s", exc)
        bookings = []
    booked_ids = {b["id"] for b in bookings}

    registered_events = []
    seen_ids: set[str] = set()
    for d in week_days:
        date_str = d.strftime("%Y-%m-%d")
        try:
            events = client.get_events(date_str)
        except Exception as exc:
            log.warning("Could not fetch events for %s: %s", date_str, exc)
            continue
        for event in events:
            event_id = str(event.get("id")) if event.get("id") is not None else None
            booked = event.get("is_booked", False) or (event_id in booked_ids)
            on_waitlist = event.get("is_on_waitlist", False)
            if not booked and not on_waitlist:
                continue
            if event_id:
                seen_ids.add(event_id)
            starts_at = event.get("starts_at", "")
            time_str = starts_at[11:16] if len(starts_at) > 15 else "?"
            title = event.get("name", "CrossFit WOD")
            available = event.get("available_slots", "?")
            status = "✅ ingeschreven" if booked else "⏳ wachtlijst"
            spots_str = f" ({available} vrij)" if available != "?" else ""
            registered_events.append((d, time_str, f"{day_names_nl[d.weekday()]} {d.strftime('%d/%m')} {time_str} — {title}{spots_str} {status}"))

    # Boekingen die niet in het dagrooster terugkwamen toch tonen.
    week_dates = {d.strftime("%Y-%m-%d") for d in week_days}
    for b in bookings:
        if b["id"] in seen_ids or b["starts_at"][:10] not in week_dates:
            continue
        d = datetime.strptime(b["starts_at"][:10], "%Y-%m-%d").date()
        time_str = b["starts_at"][11:16]
        registered_events.append((d, time_str, f"{day_names_nl[d.weekday()]} {d.strftime('%d/%m')} {time_str} — CrossFit ✅ ingeschreven"))

    if not registered_events:
        log.info("Geen inschrijvingen gevonden voor de komende week.")
        message = "Komende week: geen inschrijvingen."
        notify.send_notification("CrossFit week overzicht 📅", message)
        return

    registered_events.sort(key=lambda x: (x[0], x[1]))
    lines = [line for _, _, line in registered_events]
    message = "Komende week:\n" + "\n".join(lines)
    log.info("Weekly summary:\n%s", message)
    notify.send_notification("CrossFit week overzicht 📅", message)


def run(email: str, password: str, subdomain: str, dry_run: bool, days_ahead: int,
        sync_calendar: bool, state: GistStateManager | None):
    client = HuppaClient(email, password, subdomain)

    if not client.login():
        log.error("Aborting: login failed.")
        sys.exit(1)

    slots = find_target_slots(days_ahead)
    if not slots:
        log.info("No scheduled classes in the next %d days.", days_ahead)
        return

    log.info(
        "Checking %d slot(s): %s",
        len(slots),
        ", ".join(f"{DAY_NAMES[d.weekday()]} {d} {t}" for d, t in slots),
    )

    results = {"signed_up": [], "already": [], "full_waitlist": [], "not_found": [],
               "failed": [], "skipped": [], "not_open": []}

    events_cache: dict[str, list[dict]] = {}
    capacity_updates: dict[str, dict] = {}  # {"YYYY-MM-DD_HH:MM": {"available": int, "is_full": bool}}

    # /users/me/occurrences laat occurrenceUser soms ten onrechte leeg zien
    # terwijl er wel een actieve boeking is (zie HuppaClient.get_bookings).
    # Haal daarom altijd de betrouwbaardere bookings-and-waitlists op en
    # gebruik die om is_booked te corrigeren voor élk event dat we ophalen —
    # anders proberen we opnieuw in te schrijven voor een les waar we al voor
    # geboekt staan (409), of missen we een handmatige inschrijving in de PWA.
    # We matchen op occurrence-id, niet op tijdstip: op hetzelfde tijdstip kan
    # een andere les (bijv. Open Gym naast Workout of the Day) los geboekt
    # staan, en matchen op tijdstip zou die dan ten onrechte ook als geboekt
    # markeren.
    try:
        booked_occurrence_ids = client.get_booked_occurrence_ids()
    except Exception as exc:
        log.warning("Could not fetch bookings-and-waitlists for cross-check: %s", exc)
        booked_occurrence_ids = set()

    def fetch_events(date_str: str) -> list[dict]:
        events = client.get_events(date_str)
        for event in events:
            if not event.get("is_booked") and str(event.get("id")) in booked_occurrence_ids:
                event["is_booked"] = True
        return events

    # First pass: fetch events and detect manual cancellations.
    # Scan BOTH upcoming slots AND recent past scheduled days (last 14 days)
    # so that late cancellations for already-passed classes are picked up.
    today = datetime.now(AMS).date()

    if state:
        all_events = []
        scheduled_weekdays = {weekday for weekday, _ in SCHEDULE}
        # Past 14 days: check every scheduled weekday
        for offset in range(1, 15):
            d = today - timedelta(days=offset)
            if d.weekday() not in scheduled_weekdays:
                continue
            date_str = d.strftime("%Y-%m-%d")
            if date_str not in events_cache:
                try:
                    events_cache[date_str] = fetch_events(date_str)
                except Exception as exc:
                    log.warning("Could not fetch past events for %s: %s", date_str, exc)
                    events_cache[date_str] = []
            all_events.extend(events_cache[date_str])
        # Upcoming slots
        for date, _ in slots:
            date_str = date.strftime("%Y-%m-%d")
            if date_str not in events_cache:
                events_cache[date_str] = fetch_events(date_str)
            all_events.extend(events_cache[date_str])
        # Also scan upcoming non-scheduled days that have signed_up events,
        # so manual cancellations on those days are detected.
        today_str = today.strftime("%Y-%m-%d")
        signed_up_dates = {
            info["date"]
            for info in state.state["signed_up"].values()
            if info["date"] >= today_str
        }
        for date_str in signed_up_dates:
            if date_str not in events_cache:
                try:
                    events_cache[date_str] = fetch_events(date_str)
                except Exception as exc:
                    log.warning("Could not fetch events for %s: %s", date_str, exc)
                    events_cache[date_str] = []
            all_events.extend(events_cache[date_str])
        newly_cancelled = state.detect_manual_cancellations(all_events, booked_occurrence_ids)
        for eid in newly_cancelled:
            delete_calendar_event(eid, sync_calendar)

    for date, target_time in slots:
        date_str = date.strftime("%Y-%m-%d")
        day_name = DAY_NAMES[date.weekday()]
        label = f"{day_name} {date_str} {target_time}"
        log.info("--- %s ---", label)

        if state and state.is_excluded(date_str, target_time):
            log.info("Skipping %s — excluded by user.", label)
            results["skipped"].append(f"{label} (excluded)")
            continue

        vacation = state.vacation_for(date_str) if state else None
        if vacation:
            log.info("Skipping %s — vakantiemodus (%s t/m %s).", label, vacation.get("from"), vacation.get("to"))
            results["skipped"].append(f"{label} (vakantie)")
            continue

        if date_str not in events_cache:
            events_cache[date_str] = fetch_events(date_str)
        events = events_cache[date_str]

        event = find_event_at_time(events, date_str, target_time)

        if not event:
            log.warning("No %s class found on %s.", target_time, date_str)
            results["not_found"].append(label)
            continue

        eid = str(event["id"]) if event.get("id") else None
        title = event.get("name", "?")
        available_slots = event.get("available_slots", 0)
        is_full = event.get("is_full", False)
        spots = f"{available_slots} vrij" if not is_full else "vol"
        already = event.get("is_booked", False)
        on_waitlist = event.get("is_on_waitlist", False)
        # Track capacity + trainer for the dashboard
        capacity_updates[f"{date_str}_{target_time}"] = {
            "available": available_slots,
            "booked": event.get("booked_slots", 0),
            "is_full": is_full,
            "trainers": event.get("trainers", []),
            "participants": event.get("participants", []),
            "room": event.get("room", ""),
        }

        # Zonder occurrence-id én zonder pattern-slot-id valt er niets te boeken.
        if not eid and not event.get("schedule_pattern_slot_id"):
            log.info(
                "Nog niet boekbaar: %s at %s (%s) — geen occurrence-id en geen pattern slot.",
                title, target_time, spots,
            )
            results["not_open"].append(label)
            continue

        if eid and state and state.is_cancelled(eid):
            log.info("Skipping %s at %s — manually cancelled. [%s]", title, target_time, eid)
            results["skipped"].append(f"{label} (manually cancelled)")
            continue

        if already:
            log.info("Already signed up for %s at %s (%s) [%s].", title, target_time, spots, eid)
            results["already"].append(label)
            if state and not state.is_signed_up_by_script(eid):
                state.mark_signed_up(eid, date_str, target_time, title)
                if not create_calendar_event(event, date, sync_calendar):
                    log.warning("Calendar sync failed for manually enrolled %s.", label)
            continue

        if on_waitlist:
            log.info("Already on waitlist for %s at %s (%s) [%s].", title, target_time, spots, eid)
            results["full_waitlist"].append(label)
            continue

        status = "vol (wachtlijst)" if is_full else "open"

        if dry_run:
            log.info(
                "[DRY RUN] Would sign up for %s at %s (%s, %s) [%s].",
                title, target_time, spots, status, eid,
            )
            results["signed_up"].append(f"{label} (dry-run)")
        else:
            log.info("Signing up for %s at %s (%s, %s) [%s] ...", title, target_time, spots, status,
                     eid or f"pattern slot {event.get('schedule_pattern_slot_id')}")
            if client.signup(event):
                results["signed_up"].append(label)
                if not eid:
                    # Bij een pattern slot bestaat de occurrence nu pas: haal de
                    # dag opnieuw op zodat we het verse id hebben voor de state
                    # en het agenda-item.
                    events_cache[date_str] = fetch_events(date_str)
                    booked = find_event_at_time(events_cache[date_str], date_str, target_time)
                    if booked and booked.get("id"):
                        event = booked
                        eid = str(booked["id"])
                        log.info("Occurrence aangemaakt door de boeking: %s", eid)
                    else:
                        log.warning(
                            "Boeking geslaagd, maar geen occurrence-id gevonden voor %s; "
                            "state en agenda worden bij de volgende run bijgewerkt.", label)
                if state and eid:
                    state.mark_signed_up(eid, date_str, target_time, title)
                notify.send_notification(
                    "CrossFit Inschrijving ✅",
                    f"Ingeschreven voor {title} op {day_name} {date_str} om {target_time} 💪",
                )
                if eid and not create_calendar_event(event, date, sync_calendar):
                    log.warning("Calendar sync failed for %s, but signup was successful.", label)
            elif getattr(client, "last_signup_error", None) == "outside_window":
                results["not_open"].append(label)
            else:
                results["failed"].append(label)

    # Scan ALL upcoming days for manual enrollments, including today and scheduled days.
    # On scheduled days the main loop only handles the one targeted slot; any
    # other manually enrolled class (e.g. Open Gym at a different time) is detected here.
    for offset in range(0, days_ahead + 1):
        d = today + timedelta(days=offset)
        date_str = d.strftime("%Y-%m-%d")
        if date_str not in events_cache:
            events_cache[date_str] = fetch_events(date_str)
        for event in events_cache[date_str]:
            if not event.get("is_booked", False):
                # Afgezegde fysio-afspraak: weg uit de app en Google Agenda. Alleen
                # als hij nog moet beginnen; daarna is de boekingsstatus onbetrouwbaar.
                if (state and event.get("id") and state.is_appointment_saved(event["id"])
                        and not event.get("is_on_waitlist", False)
                        and event.get("starts_at", "") > datetime.now(AMS).strftime("%Y-%m-%d %H:%M")):
                    log.info("Afspraak afgezegd: %s [%s].", event.get("name"), event["id"])
                    state.remove_appointment(event["id"])
                    delete_calendar_event(str(event["id"]), sync_calendar)
                continue
            # Bewaar ook deelnemers/capaciteit van geboekte lessen buiten het
            # vaste schema (bijv. Open Gym), zodat de PWA die ook kan tonen.
            starts = event.get("starts_at", "")
            if len(starts) > 15:
                capacity_updates[f"{date_str}_{starts[11:16]}"] = {
                    "available": event.get("available_slots", 0),
                    "booked": event.get("booked_slots", 0),
                    "is_full": event.get("is_full", False),
                    "trainers": event.get("trainers", []),
                    "participants": event.get("participants", []),
                    "room": event.get("room", ""),
                }
            eid = str(event["id"])
            if state and (state.is_signed_up_by_script(eid) or state.is_appointment_saved(eid)):
                continue
            title = event.get("name", "?")
            starts_at = event.get("starts_at", "")
            time_str = starts_at[11:16] if len(starts_at) > 15 else "?"
            day_name = DAY_NAMES[d.weekday()]
            label = f"{day_name} {date_str} {time_str}"
            log.info("Detected manual enrollment for %s at %s [%s].", title, label, eid)
            if state and is_appointment(title):
                state.save_appointment(eid, date_str, time_str, title)
            elif state:
                state.mark_signed_up(eid, date_str, time_str, title)
            if not create_calendar_event(event, d, sync_calendar):
                log.warning("Calendar sync failed for manually enrolled %s.", label)
            results["already"].append(f"{label} (manual)")

    # Persist capacity data to gist (single save for all slots)
    if state and capacity_updates:
        state.batch_update_capacity(capacity_updates)

    # Fysio-tijden en aanvragen uit de app. Een fout hier mag de lessen niet raken.
    if state:
        try:
            sync_fysio(client, state, sync_calendar, dry_run)
        except Exception as exc:
            log.warning("Fysio bijwerken mislukt: %s", exc)

    # Huppa-maandoverzicht (alleen lezen): abonnement, late afmeldingen,
    # no-shows en gevolgde lessen. Een fout hier mag de inschrijving niet raken.
    if state:
        try:
            state.update_huppa_account(fetch_account_overview(client))
        except Exception as exc:
            log.warning("Huppa-overzicht ophalen mislukt: %s", exc)

    # Summary
    log.info("=== Summary ===")
    if results["signed_up"]:
        log.info("Signed up:           %s", ", ".join(results["signed_up"]))
    if results["already"]:
        log.info("Already in:          %s", ", ".join(results["already"]))
    if results["full_waitlist"]:
        log.info("On waitlist:         %s", ", ".join(results["full_waitlist"]))
    if results["skipped"]:
        log.info("Skipped (cancelled): %s", ", ".join(results["skipped"]))
    if results["not_found"]:
        log.info("Not found:           %s", ", ".join(results["not_found"]))
    if results["not_open"]:
        log.info("Nog niet boekbaar:   %s", ", ".join(results["not_open"]))
    if results["failed"]:
        log.error("Failed:              %s", ", ".join(results["failed"]))


# ──────────────────────────────────────────────────────────────
# CLI
# ──────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Huppa auto sign-up for CrossFit Hilversum")
    parser.add_argument("--live", action="store_true", help="Actually sign up (default: dry-run)")
    parser.add_argument("--days", type=int, default=8, help="Days to look ahead (default: 8)")
    parser.add_argument("--sync-calendar", action="store_true", help="Sync successful signups to Google Calendar")
    parser.add_argument("--email", "-e", help="Huppa email (or set HUPPA_EMAIL env var)")
    parser.add_argument("--password", "-p", help="Huppa password (or set HUPPA_PASSWORD env var)")
    parser.add_argument("--subdomain", "-s", help="Huppa gym subdomain (or set HUPPA_SUBDOMAIN env var)")
    parser.add_argument("--test-notification", action="store_true", help="Stuur een testnotificatie en stop")
    parser.add_argument("--weekly-summary", action="store_true", help="Stuur een weekoverzicht en stop")
    parser.add_argument("--fysio", action="store_true", help="Alleen fysio-tijden ophalen en aanvragen uitvoeren")
    args = parser.parse_args()

    email = args.email or os.environ.get("HUPPA_EMAIL")
    password = args.password or os.environ.get("HUPPA_PASSWORD")
    subdomain = args.subdomain or os.environ.get("HUPPA_SUBDOMAIN")

    if args.test_notification:
        log.info("Sending test notification...")
        success = notify.send_notification("Huppa Test 🎉", "Dit is een testbericht van Huppa")
        sys.exit(0 if success else 1)

    # Weekly summary mode
    if args.weekly_summary:
        if not email or not password or not subdomain:
            log.error("Provide credentials via --email/--password/--subdomain or HUPPA_EMAIL/HUPPA_PASSWORD/HUPPA_SUBDOMAIN env vars.")
            sys.exit(1)
        send_weekly_summary(email, password, subdomain)
        sys.exit(0)

    if not email or not password or not subdomain:
        log.error("Provide credentials via --email/--password/--subdomain or HUPPA_EMAIL/HUPPA_PASSWORD/HUPPA_SUBDOMAIN env vars.")
        sys.exit(1)

    # Initialize Gist state manager if configured
    gist_id = os.environ.get("GIST_ID")
    github_token = os.environ.get("GITHUB_TOKEN")
    state = None
    if gist_id and github_token:
        log.info("Gist state management enabled (Gist ID: %s).", gist_id)
        state = GistStateManager(gist_id, github_token)
    else:
        log.warning("GIST_ID or GITHUB_TOKEN not set; state management disabled.")

    dry_run = not args.live
    if dry_run:
        log.info("DRY RUN mode - no sign-ups will be made. Use --live to actually sign up.")

    if args.fysio:
        client = HuppaClient(email, password, subdomain)
        if not state or not state.loaded or not client.login():
            log.error("Fysio: inloggen of state laden mislukt.")
            sys.exit(1)
        sync_fysio(client, state, args.sync_calendar, dry_run)
        return

    run(email, password, subdomain, dry_run, args.days, args.sync_calendar, state)

    if not dry_run and state:
        family = fetch_family_bookings(subdomain, args.days)
        state.update_family_bookings(family)


if __name__ == "__main__":
    main()
