// Leest de RalphFit-Gist. Alleen lezen: deze server schrijft nooit naar de Gist.

export type GistFiles = Record<string, string>;
export interface Gist {
  updatedAt: string;
  files: GistFiles;
}

const CACHE_MS = 60_000;
const cache = new Map<string, { at: number; gist: Gist }>();

function headers(): Record<string, string> {
  const h: Record<string, string> = {
    Accept: "application/vnd.github+json",
    "User-Agent": "ralphfit-mcp",
  };
  const token = process.env.GIST_TOKEN;
  if (token) h.Authorization = `token ${token}`;
  return h;
}

export async function loadGist(gistId: string): Promise<Gist> {
  const hit = cache.get(gistId);
  if (hit && Date.now() - hit.at < CACHE_MS) return hit.gist;

  const resp = await fetch(`https://api.github.com/gists/${gistId}`, {
    headers: headers(),
  });
  if (resp.status === 404) throw new Error("Gist niet gevonden — klopt het Gist-ID in de connector-URL?");
  if (resp.status === 403 || resp.status === 429) {
    if (hit) return hit.gist; // liever iets oudere data dan niets
    throw new Error(
      "GitHub-limiet bereikt. Zet een GIST_TOKEN in de Vercel-instellingen (zie mcp/README.md).",
    );
  }
  if (!resp.ok) throw new Error(`GitHub API-fout ${resp.status}`);

  const json = (await resp.json()) as {
    updated_at: string;
    files: Record<string, { content?: string; truncated?: boolean; raw_url?: string }>;
  };
  const files: GistFiles = {};
  await Promise.all(
    Object.entries(json.files ?? {}).map(async ([name, meta]) => {
      let content = meta.content ?? "";
      // GitHub kapt bestanden boven ~1 MB af; haal die volledig op via raw_url.
      if ((meta.truncated || !content) && meta.raw_url) {
        const raw = await fetch(meta.raw_url, { headers: headers() });
        if (raw.ok) content = await raw.text();
      }
      files[name] = content;
    }),
  );
  const gist = { updatedAt: json.updated_at, files };
  cache.set(gistId, { at: Date.now(), gist });
  return gist;
}

export function parseFile<T = any>(gist: Gist, name: string): T | null {
  const raw = gist.files[name];
  if (!raw) return null;
  try {
    return JSON.parse(raw) as T;
  } catch {
    return null;
  }
}
