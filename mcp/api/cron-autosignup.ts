// Vercel Cron: start de GitHub-workflow "CrossFit Auto Sign-Up" op tijd (zie lib/dispatch.ts).
import type { IncomingMessage, ServerResponse } from "node:http";
import { dispatchWorkflow } from "../lib/dispatch.js";

export default function handler(req: IncomingMessage, res: ServerResponse) {
  return dispatchWorkflow("autosignup.yml", req, res);
}
