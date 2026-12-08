# Tech Stack

Everything runs on free tiers for now, except that listening needs a web service that
never sleeps (a paid Render plan, sprint 2 ticket 01). Other paid tiers come later, based
on traffic.
The architecture decisions behind this list are in [`docs/adr/`](docs/adr/).

| Area | Choice | Notes |
|---|---|---|
| Portal (frontend) | React, Vite, Tailwind CSS, TypeScript | `portal/`. Talks only to the portal API, on the same origin (system fonts, no web fonts). No component library: a small UI kit in `portal/src/ui.tsx`, and colours as theme tokens in `portal/src/index.css` for the light and dark themes. |
| Backend | Python 3.12, FastAPI, SQLAlchemy 2 (async, psycopg 3), Alembic | `backend/`. One process holds the portal API, the Telegram webhook, `/health`, `/tick`, the job worker ([ADR-0002](docs/adr/0002-render-free-tier-hosting.md)) and the listener ([ADR-0005](docs/adr/0005-listener-connection-forwards-to-the-bot.md)). |
| Jobs and queue | Procrastinate, a job queue stored in Postgres | Runs inside the backend process. No Redis ([ADR-0002](docs/adr/0002-render-free-tier-hosting.md)). |
| Database | PostgreSQL | Supabase (free) in production, Docker locally. The only data store: operator data, the job queue and the link cache. |
| Telegram | One shared bot, Bot API over HTTPS (httpx), webhook | Posts enter by being forwarded to the bot, by the operator or by their listener connection ([ADR-0001](docs/adr/0001-forward-to-bot-ingestion.md)); all operators share one bot ([ADR-0003](docs/adr/0003-one-shared-bot-multi-tenant-ready.md)). The portal logs in with Telegram ([ADR-0004](docs/adr/0004-telegram-login-as-identity.md)). |
| Telegram listening | Telethon (MTProto), one client per operator's own account | Runs inside the backend process. It reads the operator's listened channels and forwards their deal posts to the bot ([ADR-0005](docs/adr/0005-listener-connection-forwards-to-the-bot.md)). |
| Daraz affiliate links | The affiliate dashboard's link generator, called over HTTPS with the operator's own cookies | `backend/app/links/daraz.py`. The cookies are stored encrypted (AES-256-GCM, `cryptography`). |
| Hosting | Render web service (backend) and static site (portal) | `render.yaml` still names the free plan; listening needs a paid plan that never sleeps (sprint 2 ticket 01). Timed work is triggered by an external cron (cron-job.org) calling `/tick` ([ADR-0002](docs/adr/0002-render-free-tier-hosting.md)). |
| Local development | Docker Compose, ngrok tunnel | See "Running locally" below. |
| Quality checks | pytest (real Postgres; the Bot API, Daraz and link targets faked at the HTTP layer, MTProto by a fake client), respx, mypy (strict), ruff; `tsc` for the portal | |

Not used, although the original brief planned them: Redis and Celery/ARQ (replaced by
Postgres and Procrastinate), aiogram (the bot calls the Bot API directly), and
WebSockets/SSE (nothing needs live updates yet). WhatsApp (Node.js, Baileys) is out of scope for now.

# Deployment

Two step-by-step guides, each complete on its own:
[`docs/deployment-production.md`](docs/deployment-production.md) (the client's
environment: paid, never sleeps) and
[`docs/deployment-testing.md`](docs/deployment-testing.md) (free, for a closed test).
[`docs/deployment-render.md`](docs/deployment-render.md) is the reference behind both:
every setting, later deploys and troubleshooting.

# User manual

[`docs/user-manual.md`](docs/user-manual.md) explains how to onboard the Telegram bot
(system owner) and how to use it (operator), for what works so far.

# Running locally

Everything (Postgres, backend, portal, and an ngrok tunnel for the real Telegram bot) runs
with Docker Compose from `backend/`:

```sh
cd backend
docker compose --profile tunnel up -d
```

See [`backend/README.md`](backend/README.md) → "Quick start" for the URLs and everyday
commands, and "Against a real Telegram bot" for first-time setup (`.env`, bot token,
allowlist, @BotFather `/setdomain`).
