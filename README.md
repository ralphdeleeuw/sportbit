# SportBit (RalphFit)

Persoonlijk CrossFit- en hardloopdashboard voor CrossFit Hilversum. Python-scripts
halen data op (Huppa, SugarWOD, Garmin/intervals.icu, Strava, Withings, weer/lucht),
bewaren die in één GitHub Gist en laten AI-coaches (Claude) trainingsadvies en
hardloopschema's maken. De PWA (`index.html` + `js/`) toont alles op de telefoon.

## Wat het doet

- **Automatisch inschrijven** voor de vaste lessen (ma 20:00, wo 08:00, do 20:00,
  zo 09:00) via Huppa, incl. Google Agenda-sync. Haalt ook het Huppa-maandoverzicht op
  (abonnement, late afmeldingen, no-shows, gevolgde lessen). **Vakantiemodus** pauzeert dit
  voor een datumbereik.
- **Fysio OREC (dinsdag)**: de app toont onder Schema de vrije tijden 8 weken vooruit; tik op
  een tijd om te boeken of af te melden. Kost geen credit. Is het boekingsvenster in Huppa nog
  dicht, dan blijft de aanvraag staan en probeert de nachtelijke run het opnieuw.
- **Data verzamelen** elke 4 uur (health) en dagelijks (SugarWOD).
- **AI-coaching on-demand**: herstel-advies, workout-plannen, hardloopschema,
  open gym-programma, thuistraining (alleen via knoppen in de app — kostenbesparing).
- **Pushmeldingen** bij nieuwe PR's, mislukte workflows (max. 1× per 12 uur per
  workflow), pre-workout briefing en weekoverzicht.

## De app

| Tab | Inhoud |
|-----|--------|
| Vandaag | Dagadvies met herstelcijfers + AI-coach in één kaart, blessure-/datapillen |
| Schema | Komende lessen, runs en eigen events; nog niet ingeschreven slots |
| Hardlopen | Prestatievoorspeller (5K + 12-minutentest), hardloopplan, analyses |
| CrossFit | PR's, benchmarks, barbell-progressie |
| Acties | Databronnen-versheid, trainingsbelasting, blessures, vakantiemodus, workflowknoppen |

Werkt ook offline: de laatst geladen data staat lokaal (IndexedDB) en wordt bij
opstarten direct getoond. Trek omlaag op Vandaag/Schema om te verversen.

## Workflows (GitHub Actions)

| Workflow | Wanneer |
|----------|---------|
| `autosignup.yml` | dagelijks 23:13, 01:41 en 03:17 UTC + weekoverzicht zo 17:03 UTC |
| `fetch_health_data.yml` | elke 4 uur via Vercel Cron (`mcp/vercel.json`); vangnet 05:43 en 17:43 UTC |
| `fetch_sugarwod.yml` | dagelijks 04:37 UTC |
| `cancel_running_workout.yml` | elke 4 uur op :43 |
| `sync_to_gcal.yml` | dagelijks 07:22 UTC |
| `preworkout_briefing.yml` | 30 min vóór elke les |
| overige | alleen handmatig / via de app |

Workflows die hetzelfde Gist-bestand schrijven delen een `concurrency`-groep
(`gist-wod`, `gist-running`, `gist-state`), zodat ze elkaars wijzigingen niet
overschrijven. Crons staan bewust niet op `:00` (GitHub vertraagt die runs).

## Secrets

`GIST_ID`, `GIST_TOKEN`, `ANTHROPIC_API_KEY`, `VAPID_PRIVATE_KEY`,
`VAPID_CLAIMS_EMAIL`, `HUPPA_*`, `SUGARWOD_*`, `GARMIN_*`, `INTERVALS_*`,
`STRAVA_*`, `WITHINGS_*`, `WAQI_API_TOKEN`, `GOOGLE_CREDENTIALS`, `CALENDAR_ID`.

Het GitHub-token in de app moet een **fine-grained token** zijn met alleen
*Actions: read/write* op deze repo en *Gists: read/write* (uitleg staat in de app
onder Acties → Instellingen).

## Overstappen naar een nieuwe Gist

Een Gist bewaart alle oude versies. Met de workflow `gist_overstap.yml` verhuis je de
data naar een nieuwe geheime Gist zonder geschiedenis:

1. Draai de stap `kopieer`.
2. Open `gist.github.com`, kies "RalphFit data (nieuw)" en kopieer het ID uit de link.
3. Zet het ID in het repo-secret `GIST_ID`.
4. Zet het ID in de app: Acties → Beheer → Instellingen wijzigen (op elk apparaat).
5. Maak de Claude-connector opnieuw aan met het nieuwe ID in de URL.
6. Draai de stap `controleer`. Pas als die slaagt kan de oude Gist weg.

De Vercel-omgevingsvariabelen hoeven niet aangepast te worden (tenzij
`ALLOWED_GIST_ID` is ingesteld). Doe stap 1 t/m 4 vlak na elkaar.

## Code-indeling

- `js/` — PWA, één bestand per onderdeel; `main.js` laadt als laatste.
- `fetch_sugarwod.py` — SugarWOD-scrape + health-orchestratie;
  `sugarwod_coach.py` (AI-coaching) en `sugarwod_config.py` (profiel/constanten).
- `sport_friends.py` — bewaart van andere sporters alleen je sportvrienden (lijst in `js/core.js`), zonder foto
- `plan_safety.py` + `js/safety.js` — harde grenzen op AI-advies (max. gewicht, verboden bewegingen
  bij blessures); test: `python3 -m unittest test_plan_safety`. Houd beide synchroon.
- `fetch_*.py` — databronnen; `generate_*.py` — AI-generatie; `gist_utils.py`,
  `notify.py` — gedeelde helpers.
- `pr_alerts.py`, `notify_failure.py` — meldingen.
