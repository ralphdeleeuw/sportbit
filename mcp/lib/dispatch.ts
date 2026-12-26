// Start een GitHub-workflow vanuit Vercel Cron. GitHub's eigen schedule start vaak
// uren te laat; Vercel Cron is veel stipter (zie "crons" in vercel.json).
//
// Benodigde Vercel-omgevingsvariabelen:
//   CRON_SECRET        — willekeurige string; Vercel stuurt hem mee als Bearer-token.
//   GH_DISPATCH_TOKEN  — GitHub fine-grained token, repo sportbit, "Actions: Read and write".
import type { IncomingMessage, ServerResponse } from "node:http";

const REPO = "ralphdeleeuw/sportbit";

export async function dispatchWorkflow(workflow: string, req: IncomingMessage, res: ServerResponse) {
  const secret = process.env.CRON_SECRET;
  if (!secret || req.headers.authorization !== `Bearer ${secret}`) {
    res.statusCode = 401;
    res.end("Unauthorized");
    return;
  }

  const token = process.env.GH_DISPATCH_TOKEN;
  if (!token) {
    res.statusCode = 500;
    res.end("GH_DISPATCH_TOKEN ontbreekt");
    return;
  }

  const r = await fetch(
    `https://api.github.com/repos/${REPO}/actions/workflows/${workflow}/dispatches`,
    {
      method: "POST",
      headers: {
        Authorization: `Bearer ${token}`,
        Accept: "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "ralphfit-cron",
      },
      body: JSON.stringify({ ref: "main" }),
    },
  );

  res.statusCode = r.ok ? 200 : 502;
  res.setHeader("Content-Type", "application/json");
  res.end(JSON.stringify({ dispatched: r.ok, status: r.status, detail: r.ok ? undefined : await r.text() }));
}
