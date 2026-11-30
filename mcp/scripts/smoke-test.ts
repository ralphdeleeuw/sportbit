// Lokale rooktest: draait de Vercel-handler met een nep-Gist en roept alle tools aan.
// Gebruik: npm test
import http from "node:http";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";
import handler from "../api/mcp.js";
import { isoDate } from "../lib/server.js";

const t = isoDate(new Date());
const fake = {
  "sugarwod_wod.json": {
    by_date: { [t]: [{ title: "Fran", description: "21-15-9" }] },
    personal_records: [{ workout: "Back Squat", date: "20260322", result: "140 kg" }],
    barbell_lifts: { "Back Squat": { "1RM": 140 } },
    barbell_lifts_history: [{ date: t, lifts: { "Back Squat": { "1RM": 140 } } }],
    intervals_data: { wellness: { by_date: { [t]: { hrv: 55, resting_hr: 48, sleep_hrs: 7.5 } } },
      activities: { by_date: { [t]: [{ name: "Run", type: "Run", laps: [1] }] } } },
  },
  "health_input.json": { injuries: [{ area: "schouder", status: "actief" }, { area: "knie", status: "hersteld" }] },
  "sportbit_state.json": { signed_up: { "1": { date: t, time: "20:00", title: "CrossFit" } } },
  "withings_token.json": { secret: "x" },
};
const realFetch = globalThis.fetch;
globalThis.fetch = (async (url: any, init?: any) => {
  if (String(url).startsWith("https://api.github.com/gists/")) {
    const files = Object.fromEntries(Object.entries(fake).map(([k, v]) => [k, { content: JSON.stringify(v) }]));
    return new Response(JSON.stringify({ updated_at: new Date().toISOString(), files }), { status: 200 });
  }
  return realFetch(url, init);
}) as typeof fetch;

const srv = http.createServer(async (req, res) => {
  // Simuleer Vercel: rewrite /:gist/mcp → ?gist=, en JSON-body parsen.
  const m = req.url!.match(/^\/([^/]+)\/mcp/);
  if (m) req.url = `/api/mcp?gist=${m[1]}`;
  const chunks: Buffer[] = [];
  for await (const c of req) chunks.push(c as Buffer);
  const raw = Buffer.concat(chunks).toString();
  (req as any).body = raw ? JSON.parse(raw) : undefined;
  await handler(req as any, res);
});
await new Promise<void>((r) => srv.listen(0, r));
const port = (srv.address() as any).port;

const client = new Client({ name: "test", version: "1" });
await client.connect(new StreamableHTTPClientTransport(new URL(`http://127.0.0.1:${port}/abcdef0123456789abcdef0123456789/mcp`)));
const { tools } = await client.listTools();
console.log("tools:", tools.map((x) => x.name).join(", "));
let failed = 0;
for (const tool of tools) {
  const args = tool.name === "lees_bestand" ? { naam: "sugarwod_wod.json", pad: "barbell_lifts" } : {};
  const r: any = await client.callTool({ name: tool.name, arguments: args });
  const text = r.content[0].text as string;
  if (r.isError) failed++;
  console.log(`\n== ${tool.name}${r.isError ? " (FOUT)" : ""} ==\n${text.slice(0, 300)}`);
}
const leak: any = await client.callTool({ name: "lees_bestand", arguments: { naam: "withings_token.json" } });
if (!leak.isError) { failed++; console.log("LEK: token-bestand leesbaar"); }
const bad = await realFetch(`http://127.0.0.1:${port}/niet-geldig/mcp`, { method: "POST" });
if (bad.status !== 404) { failed++; console.log("Ongeldig Gist-ID niet geweigerd"); }
await client.close();
srv.close();
console.log(failed ? `\n${failed} fout(en)` : "\nAlles OK");
process.exit(failed ? 1 : 0);
