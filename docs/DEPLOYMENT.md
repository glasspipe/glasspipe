# Deployment

This explains the setup. For the steps to put a new version online, see
[LAUNCH.md](LAUNCH.md).

GlassPipe uses one Vercel project and one Supabase Free Postgres database:

- Vercel serves the static marketing site from `packages/web`.
- Vercel runs the existing Flask share API through `api/index.py`.
- Supabase stores newly shared traces in Postgres.

## Vercel project settings

Connect the `glasspipe/glasspipe` repository and use these settings:

| Setting | Value |
|---|---|
| Root Directory | repository root (`.`) |
| Framework Preset | Other |
| Build Command | leave empty |
| Output Directory | leave empty |
| Install Command | leave empty |

Do not override Build Command or Output Directory in the Vercel dashboard. The
committed `vercel.json` publishes `packages/web` and routes the hosted API and
viewer paths to the Flask function.

Add both `glasspipe.dev` and `www.glasspipe.dev` under Vercel Project Settings
> Domains. The apex domain should be the production domain.

## Supabase database

Create a Supabase Free project and copy its pooled Postgres connection string.
Use the transaction pooler connection string for Vercel's serverless functions.
No old Railway data needs to be migrated.

Set these variables for Production, Preview, and Development in Vercel Project
Settings > Environment Variables:

| Variable | Value |
|---|---|
| `DATABASE_URL` | Supabase transaction pooler connection string |
| `GLASSPIPE_BASE_URL` | `https://glasspipe.dev` |

Optional variables:

| Variable | Default |
|---|---|
| `GLASSPIPE_MAX_PAYLOAD_MB` | `5` |
| `GLASSPIPE_TRACE_TTL_DAYS` | `30` |
| `GLASSPIPE_PINNED_TRACES` | empty — comma-separated trace ids exempt from expiry |

Set `GLASSPIPE_PINNED_TRACES=7sq3QX,TyvF6u` so the demo traces linked from the
landing page and README never expire (shared 2026-07-07; without pinning they
expire after 30 days and the links on the website stop working).

Redeploy after adding or changing environment variables.

## Routes

The single Vercel project serves:

- `GET /` and marketing assets from `packages/web`
- `GET /health` from Flask
- `POST /v1/share` from Flask
- `GET /v1/trace/<id>` and `DELETE /v1/trace/<id>` from Flask
- `GET /t/<id>` and `GET /t/<id>/embed` from Flask
- `GET /static/*` for the trace viewer's assets

The first request that needs the database creates the `shared_traces` table in a
fresh one. The published SDK already posts to
`https://glasspipe.dev/v1/share`; local development can override that endpoint
with `GLASSPIPE_SHARE_API`.

## Verification

```bash
curl -i https://glasspipe.dev/
curl -i https://glasspipe.dev/health
curl -i -X POST https://glasspipe.dev/v1/share \
  -H 'content-type: application/json' \
  --data-binary @packages/web/demo_trace.json
```

The share request should return `201` with a `url`. Open that URL and confirm
the public trace viewer loads.

`/health` reads the shared links table, so `"status": "ok"` means links work. If it
returns 503, the database can't be reached and links show a "temporarily down"
page: check that the Supabase project is running (free projects pause when unused)
and that `DATABASE_URL` is right, then look at the function logs in Vercel.
