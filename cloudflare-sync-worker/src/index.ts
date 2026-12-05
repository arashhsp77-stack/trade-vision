interface Env {
  BACKEND_URL: string;
  BACKEND_SYNC_TOKEN: string;
}

interface SyncResult {
  status?: string;
  exchange?: string;
  market?: string;
  open_positions?: number;
  closed_positions_imported?: number;
  pre_activation_positions_excluded?: number;
  read_only?: boolean;
}

async function callBackend(env: Env): Promise<SyncResult> {
  if (!env.BACKEND_URL || !env.BACKEND_SYNC_TOKEN) {
    throw new Error("Missing BACKEND_URL or BACKEND_SYNC_TOKEN Worker configuration");
  }

  const baseUrl = env.BACKEND_URL.replace(/\/+$/, "");
  const response = await fetch(baseUrl + "/api/internal/toobit/sync", {
    method: "POST",
    headers: {
      "X-Sync-Token": env.BACKEND_SYNC_TOKEN,
      "Accept": "application/json",
    },
  });

  const responseText = await response.text();
  let data: SyncResult = {};
  try {
    data = responseText ? JSON.parse(responseText) as SyncResult : {};
  } catch {
    // Do not log the response body; it may contain upstream details.
  }

  if (!response.ok) {
    throw new Error("Backend sync failed with HTTP " + response.status);
  }

  console.log(JSON.stringify({
    event: "toobit_sync_success",
    at: new Date().toISOString(),
    open_positions: data.open_positions ?? null,
    closed_positions_imported: data.closed_positions_imported ?? null,
    read_only: data.read_only ?? true,
  }));

  return data;
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);
    if (request.method === "GET" && (url.pathname === "/" || url.pathname === "/health")) {
      return Response.json({
        status: "ok",
        worker: "trade-vision-toobit-sync",
        schedule: "every minute (UTC)",
      });
    }
    return new Response("Not found", { status: 404 });
  },

  async scheduled(
    _controller: ScheduledController,
    env: Env,
    ctx: ExecutionContext,
  ): Promise<void> {
    ctx.waitUntil(
      callBackend(env).catch((error: unknown) => {
        const message = error instanceof Error ? error.message : "Unknown sync failure";
        console.error(JSON.stringify({
          event: "toobit_sync_failed",
          at: new Date().toISOString(),
          message,
        }));
        throw error;
      }),
    );
  },
};
