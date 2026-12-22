# C4: containers

The system is three deployable parts: a React portal, one Python web process, and PostgreSQL. The web process does everything server-side: it serves the portal API and the Telegram webhook, runs the job workers, and runs the listener that reads channels as operators' own Telegram accounts.

```mermaid
C4Container
    title Containers: Affiliate Post Automation

    Person(operator, "Operator", "Runs Telegram deal channels")
    Person(owner, "System owner", "Decides who is allowed in")

    System_Boundary(system, "Affiliate Post Automation") {
        Container(portal, "Portal", "React 19, Vite, TypeScript", "Single-page app for login, channels, connections and publishing settings")
        Container(backend, "Backend", "Python 3.12, FastAPI, SQLAlchemy, Procrastinate, Telethon", "Portal API, Telegram webhook, /tick and /health. Also runs the job workers and the listener in the same process")
        ContainerDb(db, "Database", "PostgreSQL 16", "Operator data, sealed credentials, the job queue and the affiliate link cache")
    }

    System_Ext(botapi, "Telegram Bot API", "The shared bot: receives forwards, posts drafts in master channels, publishes")
    System_Ext(mtproto, "Telegram MTProto", "Operators' own accounts: read listened channels, forward or copy posts to the bot")
    System_Ext(widget, "Telegram Login Widget", "Proves a Telegram account to the portal")
    System_Ext(daraz, "Daraz affiliate dashboard", "Affiliate link generator")
    System_Ext(cartup, "Cartup affiliate API (Affise)", "Affiliate link generator")
    System_Ext(web, "Link targets", "Shorteners and other sites")
    System_Ext(cron, "External cron", "Scheduled caller")

    Rel(operator, portal, "Uses", "HTTPS")
    Rel(operator, botapi, "Forwards posts, presses review buttons", "Telegram app")
    Rel(owner, botapi, "Approves access requests", "Telegram app")
    Rel(portal, widget, "Loads the login button, receives signed login data", "HTTPS")
    Rel(portal, backend, "Calls /api with a session cookie and CSRF token", "HTTPS, JSON")
    Rel(botapi, backend, "POST /telegram/webhook with a secret header", "HTTPS, JSON")
    Rel(backend, botapi, "sendMessage, media sends, edits, deletes, getChat, getChatMember", "HTTPS, JSON")
    Rel(backend, mtproto, "Login, listen, history, forward, copy, as the operator's account", "MTProto (Telethon)")
    Rel(backend, daraz, "Link generator and session check with the operator's cookies", "HTTPS, JSON")
    Rel(backend, cartup, "Live offers, short link and account check with the operator's API key", "HTTPS, JSON")
    Rel(backend, web, "Follows redirects", "HTTPS")
    Rel(cron, backend, "POST /tick with a secret header, GET /health", "HTTPS")
    Rel(backend, db, "Reads and writes data, defers and fetches jobs", "SQL (psycopg), LISTEN/NOTIFY")

    UpdateLayoutConfig($c4ShapeInRow="3", $c4BoundaryInRow="1")
```

## Inside the backend process

These are not separate containers. They start and stop together in the FastAPI lifespan (`backend/app/main.py`).

| Part | What it does | Code |
| --- | --- | --- |
| Portal API | Session-cookie authenticated JSON API under `/api` | `app/portal/` |
| Telegram webhook | Fast path only: identify the operator, record the forward, enqueue, acknowledge | `app/telegram/webhook.py` |
| Tick endpoint | Queues timed work when the cron calls | `app/tick.py` |
| Health endpoint | `SELECT 1` on every call, and a report of every operator's connections and master channel that is reused for 30 seconds | `app/health.py` |
| Job workers | One Procrastinate worker per queue (conversion, publishing, results, default), each supervised and restarted with backoff; all switched off with `JOBS_RUN_WORKER` | `app/jobs.py` |
| Listener | One supervised Telethon client per active listener connection; can be switched off with `LISTENER_RUN` | `app/listener/runtime.py` |
| Vault | Seals and opens merchant credentials and Telegram sessions with a master key from the environment | `app/vault.py` |

## Notes

- Source: `backend/app/main.py`, `backend/app/jobs.py`, `backend/app/health.py`, `backend/app/links/merchants.py`, `backend/pyproject.toml`, `portal/package.json`, `render.yaml`, `backend/docker-compose.yml`, `backend/compose.prod.yml`, `portal/nginx.conf.template`, `docs/deployment-render.md`, `docs/deployment-production.md`.
- There is no separate queue or cache container. The job queue is tables in the same PostgreSQL database, and the affiliate link cache is the `affiliate_link_cache` table. The send rate limiters (destination channels and master channels), the merchant call pacer, the listener's line of forwards and each merchant connection's sealed secret as last read are in memory in the one backend process.
- Only one backend process may run the listener, since Telegram allows one live client per session (ADR-0005). `render.yaml` sets one instance.
- A protected channel's post can't be forwarded, so the listener downloads it and sends it to the bot as a copy (ADR-0013). Its files pass through a temporary directory on the backend's disk and are removed when the copy is sent.
- The portal and the API share one origin, so the session cookie is first-party. In the Render deployment the static site rewrites `/api/*` to the backend; in `compose.prod.yml` an nginx container serves the built portal and proxies `/api`, `/telegram`, `/tick` and `/health`; in development the Vite dev server proxies.
- Hosting from the deployment guides: backend on a Render web service, portal on a Render static site, database on Supabase Postgres. `alembic upgrade head` runs before the backend starts.
- Simplified: the operational CLI (`python -m app.cli`: allowlist, access requests, set-webhook) talks to the database and the Bot API directly and is not drawn. The ngrok tunnel in the Compose `tunnel` profile is also left out.
- Mermaid's C4 layout is automatic and experimental, so line routing may look crowded on GitHub.
