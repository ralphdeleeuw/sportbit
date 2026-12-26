# RalphFit MCP-server

Maakt de SportBit/RalphFit-data uit de Gist beschikbaar in Claude (web, desktop en
mobiel) als **custom connector**. Alleen lezen: de server schrijft nooit naar de Gist.

## Tools

| Tool | Inhoud |
|------|--------|
| `vandaag` | Herstel (HRV, slaap, rusthartslag), blessures, WOD en programma van vandaag |
| `gezondheid` | Dagelijkse herstelcijfers + CTL/ATL/TSB, gewicht (Withings) |
| `activiteiten` | Uitgevoerde trainingen (intervals.icu + Strava) |
| `crossfit_wods` | WOD's per datum + eigen log |
| `prs_en_kracht` | PR's, benchmarks, barbell-maxima en verloop per lift |
| `hardloopplan` | Schema van deze week + instellingen |
| `hardloopanalyses` | Analyse per gelopen run, 12-minutentest |
| `agenda` | Lessen, runs, eigen events, afmeldingen, vakanties |
| `blessures` | Blessures met status en verloop |
| `lidmaatschap` | Huppa-abonnement en bezoekstatistieken |
| `thuis_en_open_gym` | Laatste thuistraining en Open Gym-programma |
| `bestanden` / `lees_bestand` | Ruwe toegang tot elk Gist-bestand (behalve tokens) |

## Werking

- Draait op Vercel (project `ralphfit-mcp`, root directory `mcp/`), deployt
  automatisch bij elke push naar `main` die iets in `mcp/` wijzigt.
- Connector-URL: `https://<vercel-domein>/<GIST_ID>/mcp`. Het Gist-ID in de URL is
  de sleutel — deel de URL dus niet.
- Optionele Vercel-omgevingsvariabelen:
  - `GIST_TOKEN` — GitHub-token (alleen *Gists: read*) om de GitHub-limiet van 60
    verzoeken/uur te ontlopen.
  - `ALLOWED_GIST_ID` — zet de server vast op jouw Gist.
- **Inschrijf-cron**: Vercel Cron roept 3× per nacht `/api/cron-autosignup` aan,
  dat de GitHub-workflow `autosignup.yml` start (GitHub's eigen schedule loopt
  uren achter). Vereist de omgevingsvariabelen:
  - `CRON_SECRET` — willekeurige lange string (Vercel stuurt hem automatisch mee).
  - `GH_DISPATCH_TOKEN` — GitHub fine-grained token, alleen repo `sportbit`,
    permissie *Actions: Read and write*.

- **Gezondheids-cron**: elke 4 uur `/api/cron-health`, dat `fetch_health_data.yml`
  start. Gebruikt dezelfde twee omgevingsvariabelen.

## Lokaal testen

```
cd mcp && npm install && npm run typecheck && npm test
```
