// RalphFit MCP-server: alleen-lezen tools op de SportBit-Gist.
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";
import { loadGist, parseFile, type Gist } from "./gist.js";

const TZ = "Europe/Amsterdam";
const MAX_CHARS = 90_000;

// ── helpers ───────────────────────────────────────────────────────────────
export function isoDate(d: Date): string {
  return new Intl.DateTimeFormat("sv-SE", { timeZone: TZ }).format(d); // YYYY-MM-DD
}
function today(): string {
  return isoDate(new Date());
}
function shiftDate(iso: string, days: number): string {
  const d = new Date(`${iso}T12:00:00Z`);
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}
function inRange(date: string | undefined, from: string, to: string): boolean {
  return !!date && date >= from && date <= to;
}
function pickDates<T>(byDate: Record<string, T> | undefined, from: string, to: string) {
  const out: Record<string, T> = {};
  for (const k of Object.keys(byDate ?? {}).sort()) if (inRange(k, from, to)) out[k] = byDate![k];
  return out;
}
/** "20260322" → "2026-03-22"; laat ISO-datums ongemoeid. */
function normDate(s: unknown): string {
  const str = String(s ?? "");
  return /^\d{8}$/.test(str) ? `${str.slice(0, 4)}-${str.slice(4, 6)}-${str.slice(6, 8)}` : str;
}
function out(data: unknown) {
  let text = JSON.stringify(data);
  if (text.length > MAX_CHARS) {
    text = text.slice(0, MAX_CHARS) + "\n…[afgekapt — vraag een kortere periode op]";
  }
  return { content: [{ type: "text" as const, text }] };
}
function fail(e: unknown) {
  return { content: [{ type: "text" as const, text: `Fout: ${(e as Error).message}` }], isError: true };
}

function wod(g: Gist) {
  return parseFile<any>(g, "sugarwod_wod.json") ?? {};
}
function injuries(g: Gist, includeRecovered = false) {
  const raw = parseFile<any>(g, "health_input.json")?.injuries;
  let list: any[] = [];
  if (Array.isArray(raw)) list = raw.map((x) => (typeof x === "string" ? { area: x } : x));
  else if (typeof raw === "string" && raw.trim()) list = [{ area: raw.trim() }];
  return includeRecovered ? list : list.filter((i) => i?.status !== "hersteld");
}
function wodsWithOverrides(g: Gist, from: string, to: string) {
  const byDate = pickDates<any[]>(wod(g).by_date, from, to);
  const overrides = parseFile<any>(g, "workout_overrides.json") ?? {};
  const result: Record<string, any[]> = {};
  for (const [date, list] of Object.entries(byDate)) {
    const ov = overrides[date] ?? {};
    result[date] = (list ?? [])
      .filter((w: any) => !ov[w.title]?.deleted)
      .map((w: any) =>
        ov[w.title]
          ? { ...w, description: ov[w.title].description, athlete_notes: ov[w.title].athlete_notes, aangepast: true }
          : w,
      );
  }
  return result;
}
function slimActivity(a: any) {
  const { laps, hr_zone_times, pace_zone_times, ...rest } = a ?? {};
  return rest;
}
function schedule(g: Gist, from: string, to: string) {
  const state = parseFile<any>(g, "sportbit_state.json") ?? {};
  const plan = parseFile<any>(g, "running_plan.json") ?? {};
  const personal = parseFile<any>(g, "personal_events.json")?.events ?? [];
  const classes = Object.entries(state.signed_up ?? {})
    .map(([id, v]: [string, any]) => ({
      soort: "crossfit_les",
      date: v.date,
      time: v.time,
      title: v.title,
      focus: v.focus_summary,
      id,
    }))
    .filter((e) => inRange(e.date, from, to));
  // Fysio via Huppa: geen workout en geen credit (zie autosignup.py)
  const appointments = Object.values(state.appointments ?? {})
    .filter((a: any) => inRange(a.date, from, to))
    .map((a: any) => ({ soort: "afspraak_geen_workout", date: a.date, time: a.time, title: a.title }));
  const runs = (plan.workouts ?? [])
    .filter((w: any) => inRange(w.date, from, to))
    .map((w: any) => ({
      soort: "hardlopen",
      date: w.date,
      time: w.time,
      title: w.name,
      session: w.session,
      afstand_km: w.total_distance_km,
      geannuleerd: w.cancelled || undefined,
    }));
  const own = personal
    .filter((e: any) => inRange(e.date, from, to))
    .map((e: any) => ({ soort: "eigen_activiteit", date: e.date, time: e.time, title: e.title, location: e.location, notes: e.notes }));
  const items = [...classes, ...appointments, ...runs, ...own].sort((a, b) =>
    `${a.date} ${a.time ?? ""}`.localeCompare(`${b.date} ${b.time ?? ""}`),
  );
  const cancelled = Object.values(state.cancelled ?? {}).filter((c: any) => inRange(c.date, from, to));
  const vacations = (state.vacations ?? []).filter((v: any) => v.to >= from && v.from <= to);
  return { items, afgemelde_lessen: cancelled, vakanties: vacations };
}

const daysArg = (def: number, max: number) =>
  z.number().int().min(1).max(max).default(def).describe(`Aantal dagen (standaard ${def}, max ${max})`);

// ── server ────────────────────────────────────────────────────────────────
export function buildServer(gistId: string): McpServer {
  const server = new McpServer(
    { name: "ralphfit", version: "1.0.0" },
    {
      instructions:
        "Data van RalphFit (SportBit): het CrossFit-, hardloop- en gezondheidsdashboard van Ralph " +
        "(CrossFit Hilversum). Begin met `vandaag` voor een totaaloverzicht. Datums zijn YYYY-MM-DD in " +
        "Europe/Amsterdam. Alle tools zijn alleen-lezen. Houd bij advies altijd rekening met actieve blessures.",
    },
  );
  const get = () => loadGist(gistId);

  const tool = (
    name: string,
    description: string,
    schema: z.ZodRawShape,
    fn: (args: any, g: Gist) => unknown,
  ) =>
    server.registerTool(
      name,
      { description, inputSchema: schema, annotations: { readOnlyHint: true, openWorldHint: false } },
      async (args: any) => {
        try {
          return out(await fn(args, await get()));
        } catch (e) {
          return fail(e);
        }
      },
    );

  tool(
    "vandaag",
    "Totaaloverzicht voor vandaag: herstelcijfers (HRV, slaap, rusthartslag) van de laatste 3 dagen, HRV-trend, actieve blessures, programma van vandaag en de komende 3 dagen, de WOD van vandaag, het laatste herstel-advies en hoe vers de data is.",
    {},
    (_a, g) => {
      const t = today();
      const w = wod(g);
      const iv = w.intervals_data ?? {};
      return {
        vandaag: t,
        herstel_laatste_dagen: pickDates(iv.wellness?.by_date, shiftDate(t, -2), t),
        hrv_trend: iv.hrv_trend,
        laatste_gewicht: (w.withings_data?.measurements ?? [])[0],
        actieve_blessures: injuries(g),
        wod_vandaag: wodsWithOverrides(g, t, t)[t] ?? [],
        workout_plan_vandaag: w.workout_plans?.[t],
        programma: schedule(g, t, shiftDate(t, 3)),
        activiteiten_vandaag: (iv.activities?.by_date?.[t] ?? []).map(slimActivity),
        herstel_advies: w.recovery_advice,
        herstel_advies_gemaakt_op: w.recovery_advice_generated_at,
        omstandigheden: w.environmental_data,
        data_versheid: {
          gist_bijgewerkt: g.updatedAt,
          intervals: iv.fetched_at,
          sugarwod: w.sugarwod_fetched_at,
          withings: w.withings_data?.fetched_at,
          strava: w.strava_data?.fetched_at,
        },
      };
    },
  );

  tool(
    "gezondheid",
    "Dagelijkse gezondheids- en herstelcijfers per datum (intervals.icu/Garmin): HRV, rusthartslag, slaap (uren, score), CTL/ATL/TSB (fitness/vermoeidheid/vorm), VO2max, readiness, stappen, gewicht, huidtemperatuur. Plus HRV-trend en Withings-lichaamssamenstelling.",
    { dagen: daysArg(14, 120) },
    ({ dagen }, g) => {
      const t = today();
      const w = wod(g);
      const from = shiftDate(t, -(dagen - 1));
      return {
        periode: { van: from, tot: t },
        per_dag: pickDates(w.intervals_data?.wellness?.by_date, from, t),
        hrv_trend: w.intervals_data?.hrv_trend,
        withings: (w.withings_data?.measurements ?? []).filter((m: any) => inRange(m.date, from, t)),
      };
    },
  );

  tool(
    "activiteiten",
    "Uitgevoerde trainingen/activiteiten per datum (intervals.icu, met Strava als aanvulling): type, duur, afstand, hartslag, trainingsbelasting, RPE. Zet details=true voor laps en hartslagzones.",
    {
      dagen: daysArg(14, 90),
      type: z.string().optional().describe("Filter op type, bv. 'Run', 'WeightTraining', 'Ride' (hoofdletterongevoelig, deelmatch)"),
      details: z.boolean().default(false).describe("Inclusief laps en zonetijden"),
    },
    ({ dagen, type, details }, g) => {
      const t = today();
      const w = wod(g);
      const from = shiftDate(t, -(dagen - 1));
      const match = (a: any) => !type || String(a.type ?? "").toLowerCase().includes(type.toLowerCase());
      const map = (list: any[]) => list.filter(match).map((a) => (details ? a : slimActivity(a)));
      const intervals: Record<string, any[]> = {};
      for (const [d, l] of Object.entries(pickDates<any[]>(w.intervals_data?.activities?.by_date, from, t))) {
        const m = map(l ?? []);
        if (m.length) intervals[d] = m;
      }
      const strava: Record<string, any[]> = {};
      for (const [d, l] of Object.entries(pickDates<any[]>(w.strava_data?.activities_by_date, from, t))) {
        const m = (l ?? []).filter(match);
        if (m.length) strava[d] = m;
      }
      return { periode: { van: from, tot: t }, intervals, strava };
    },
  );

  tool(
    "crossfit_wods",
    "CrossFit-WOD's (SugarWOD) per datum inclusief eigen aanpassingen en notities, plus wat Ralph als gedaan heeft gelogd. Standaard de afgelopen 14 dagen; met dagen_vooruit ook komende WOD's als die al bekend zijn.",
    { dagen: daysArg(14, 120), dagen_vooruit: z.number().int().min(0).max(14).default(2) },
    ({ dagen, dagen_vooruit }, g) => {
      const t = today();
      const from = shiftDate(t, -(dagen - 1));
      const to = shiftDate(t, dagen_vooruit);
      const log = (parseFile<any>(g, "workout_log.json")?.entries ?? []).filter((e: any) => inRange(e.date, from, to));
      return { periode: { van: from, tot: to }, wods: wodsWithOverrides(g, from, to), gelogd: log };
    },
  );

  tool(
    "prs_en_kracht",
    "Persoonlijke records (PR's), benchmark-WOD's (Girls/Hero) en actuele barbell-maxima (1RM-5RM). Geef 'lift' op voor het verloop van één lift door de tijd.",
    { lift: z.string().optional().describe("Naam (of deel) van een lift, bv. 'Back Squat'") },
    ({ lift }, g) => {
      const w = wod(g);
      const base = {
        barbell_maxima: w.barbell_lifts,
        personal_records: (w.personal_records ?? []).map((p: any) => ({ ...p, date: normDate(p.date) })),
        benchmarks: w.benchmark_workouts,
        deload_alert: w.deload_alert,
      };
      if (!lift) return base;
      const q = lift.toLowerCase();
      const verloop = (w.barbell_lifts_history ?? [])
        .map((s: any) => ({
          date: s.date,
          lifts: Object.fromEntries(Object.entries(s.lifts ?? {}).filter(([n]) => n.toLowerCase().includes(q))),
        }))
        .filter((s: any) => Object.keys(s.lifts).length);
      // Alleen dagen waarop er iets veranderde.
      const changes = verloop.filter(
        (s: any, i: number) => i === 0 || JSON.stringify(s.lifts) !== JSON.stringify(verloop[i - 1].lifts),
      );
      return { lift, verloop: changes, ...base };
    },
  );

  tool(
    "hardloopplan",
    "Het hardloopschema van deze week (sessies met stappen, tempo's en hartslagzones), de planinstellingen (runs per week, loopdagen) en openstaande voorgestelde aanpassingen.",
    {},
    (_a, g) => {
      const plan = parseFile<any>(g, "running_plan.json") ?? {};
      const hi = parseFile<any>(g, "health_input.json") ?? {};
      const an = parseFile<any>(g, "running_analysis.json") ?? {};
      const { workouts, ...meta } = plan;
      return {
        plan: meta,
        workouts: (workouts ?? []).map(({ workout_doc, ...w }: any) => w),
        instellingen: {
          sessions_per_week: hi.sessions_per_week,
          sessions_next_week: hi.sessions_next_week,
          run_days_this_week: hi.run_days_this_week,
          run_days_next_week: hi.run_days_next_week,
          program_start_date: hi.program_start_date,
        },
        voorgestelde_aanpassingen: (an.pending_adjustments ?? []).filter((p: any) => p.status === "pending"),
      };
    },
  );

  tool(
    "hardloopanalyses",
    "AI-analyses van gelopen (of gemiste) hardloopsessies: gepland vs. werkelijk (afstand, tempo, hartslagzones), coach-oordeel en score, en 12-minutentest-resultaten.",
    { dagen: daysArg(28, 365) },
    ({ dagen }, g) => {
      const t = today();
      const from = shiftDate(t, -(dagen - 1));
      const an = parseFile<any>(g, "running_analysis.json") ?? {};
      const entries = pickDates<any>(an.by_date, from, t);
      for (const e of Object.values(entries)) {
        if (e?.workout) delete e.workout.steps; // plan-stappen staan in hardloopplan
      }
      return { periode: { van: from, tot: t }, analyses: entries };
    },
  );

  tool(
    "agenda",
    "Planning: CrossFit-lessen waarvoor Ralph is ingeschreven, geplande runs en eigen activiteiten, plus afgemelde lessen en vakantieperiodes. Standaard van vandaag tot 14 dagen vooruit; met dagen_terug ook het verleden.",
    { dagen_vooruit: z.number().int().min(0).max(60).default(14), dagen_terug: z.number().int().min(0).max(120).default(0) },
    ({ dagen_vooruit, dagen_terug }, g) => {
      const t = today();
      const from = shiftDate(t, -dagen_terug);
      const to = shiftDate(t, dagen_vooruit);
      return { periode: { van: from, tot: to }, ...schedule(g, from, to) };
    },
  );

  tool(
    "blessures",
    "Blessures met ernst, status, sinds-datum, te vermijden bewegingen en verloop. Standaard alleen actieve/herstellende blessures.",
    { inclusief_hersteld: z.boolean().default(false) },
    ({ inclusief_hersteld }, g) => ({ blessures: injuries(g, inclusief_hersteld) }),
  );

  tool(
    "lidmaatschap",
    "Huppa-account van CrossFit Hilversum: abonnement, lessen deze maand, per maand bijgewoond/late afmeldingen/no-shows en lesgeschiedenis.",
    {},
    (_a, g) => ({ huppa_account: parseFile<any>(g, "sportbit_state.json")?.huppa_account ?? null }),
  );

  tool(
    "thuis_en_open_gym",
    "Laatste AI-thuistraining (oefeningen, sets, mobiliteit) met log van uitgevoerde thuistrainingen, en het laatste Open Gym-programma.",
    {},
    (_a, g) => ({
      thuistraining: parseFile<any>(g, "home_workout_plan.json"),
      thuistraining_log: (parseFile<any>(g, "home_workout_log.json")?.entries ?? []).slice(0, 20),
      open_gym: parseFile<any>(g, "open_gym_program.json"),
    }),
  );

  // Generieke uitwijk voor alles wat de tools hierboven niet dekken.
  const HIDDEN = new Set(["withings_token.json", "push_subscription.json", "token.json"]);
  tool(
    "bestanden",
    "Lijst van alle databestanden in de RalphFit-Gist met grootte en top-level velden. Gebruik daarna `lees_bestand` voor data die de andere tools niet dekken.",
    {},
    (_a, g) =>
      Object.entries(g.files)
        .filter(([n]) => !HIDDEN.has(n))
        .map(([naam, inhoud]) => {
          let velden: string[] | undefined;
          try {
            const j = JSON.parse(inhoud);
            if (j && typeof j === "object" && !Array.isArray(j)) velden = Object.keys(j);
          } catch {}
          return { naam, kb: Math.round(inhoud.length / 1024), velden };
        }),
  );

  tool(
    "lees_bestand",
    "Lees (een deel van) een databestand uit de Gist. Met 'pad' kies je een genest veld, punten als scheiding (bv. 'intervals_data.hrv_trend' in sugarwod_wod.json).",
    {
      naam: z.string().describe("Bestandsnaam, bv. 'sugarwod_wod.json'"),
      pad: z.string().optional().describe("Genest veld, bv. 'strava_data.hr_zones'"),
    },
    ({ naam, pad }, g) => {
      if (HIDDEN.has(naam)) throw new Error("Dit bestand bevat inloggegevens en is niet beschikbaar.");
      if (!(naam in g.files)) throw new Error(`Bestand '${naam}' bestaat niet. Gebruik 'bestanden'.`);
      let data: any = parseFile(g, naam) ?? g.files[naam];
      for (const key of (pad ?? "").split(".").filter(Boolean)) {
        if (data == null || typeof data !== "object" || !(key in data)) throw new Error(`Pad '${pad}' niet gevonden.`);
        data = data[key];
      }
      return data;
    },
  );

  return server;
}
