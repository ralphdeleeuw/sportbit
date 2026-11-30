// Vercel-functie: MCP via Streamable HTTP (stateless).
// URL: https://<project>.vercel.app/<GIST_ID>/mcp  (rewrite in vercel.json)
import type { IncomingMessage, ServerResponse } from "node:http";
import { StreamableHTTPServerTransport } from "@modelcontextprotocol/sdk/server/streamableHttp.js";
import { buildServer } from "../lib/server.js";

const GIST_RE = /^[0-9a-f]{20,40}$/i;

export default async function handler(
  req: IncomingMessage & { body?: unknown; query?: Record<string, string | string[]> },
  res: ServerResponse,
) {
  const url = new URL(req.url ?? "/", "http://localhost");
  const gistId = (url.searchParams.get("gist") ?? "").trim();

  // Optioneel vastzetten op één Gist (env ALLOWED_GIST_ID).
  const allowed = process.env.ALLOWED_GIST_ID;
  if (!GIST_RE.test(gistId) || (allowed && gistId !== allowed)) {
    res.statusCode = 404;
    res.end("Not found");
    return;
  }

  if (req.method !== "POST") {
    // Stateless server: geen SSE-stream of sessies.
    res.statusCode = 405;
    res.setHeader("Allow", "POST");
    res.end(JSON.stringify({ jsonrpc: "2.0", error: { code: -32000, message: "Method not allowed" }, id: null }));
    return;
  }

  const server = buildServer(gistId);
  const transport = new StreamableHTTPServerTransport({
    sessionIdGenerator: undefined,
    enableJsonResponse: true,
  });
  res.on("close", () => {
    transport.close();
    server.close();
  });
  await server.connect(transport);
  await transport.handleRequest(req, res, req.body);
}
