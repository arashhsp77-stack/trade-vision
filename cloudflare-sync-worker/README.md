# Trade Vision Toobit Sync Worker

This standalone Cloudflare Worker invokes the Render backend once per minute.
The Worker does not hold Toobit API credentials; those remain in Render.

## Cloudflare Workers Builds settings

Connect this directory to the GitHub repository as a new Worker.

- Root directory: `cloudflare-sync-worker`
- Build command: leave empty (or `npm install` if the dashboard requires one)
- Deploy command: `npx wrangler deploy`
- Production branch: `main`

The Wrangler config declares a one-minute Cron Trigger and the public backend URL.

## Runtime secret

In the Worker dashboard, open Settings > Variables and Secrets and add:

- Name: `BACKEND_SYNC_TOKEN`
- Type: Secret
- Value: the same random token stored as `TOOBIT_SYNC_TOKEN` on the Render backend.

Do not put this token in Git, build variables, or frontend code.

## Backend secret

In Render, add `TOOBIT_SYNC_TOKEN` as an environment variable on `trade-vision-api`.
Use a long random value (at least 32 random bytes, encoded as text). Store that exact value in the Cloudflare Worker secret above.

## Verify

The Worker root URL returns a small health response. Cron execution results appear in Workers > Logs / Observability. Successful events log the number of open positions and newly imported closed positions, never credentials.
