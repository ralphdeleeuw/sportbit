// Vercel Cron: start de GitHub-workflow "Refresh Health Data" op tijd (zie lib/dispatch.ts).
import type { IncomingMessage, ServerResponse } from "node:http";
import { dispatchWorkflow } from "../lib/dispatch.js";

export default function handler(req: IncomingMessage, res: ServerResponse) {
  return dispatchWorkflow("fetch_health_data.yml", req, res);
}
