# Backend

One FastAPI process holds the portal API, the Telegram webhook, `/health`, `/tick`, the
Postgres-backed job workers (Procrastinate, one per queue) and the listener (one Telethon client per
operator's listener connection). See `docs/adr/` for why.

## Quick start

Everything runs in Docker; run these from this `backend/` folder. First time on a new
machine? Do the setup in "Against a real Telegram bot" below first.

```sh
docker compose --profile tunnel up -d             # Postgres, backend, portal, ngrok, webhook registration
docker compose logs telegram-webhook | tail -1    # expect: Webhook set to https://…
```

| What | Where |
|---|---|
| Portal with Telegram login | the tunnel URL (shown at http://localhost:4040). The Telegram login only works on the domain registered with @BotFather, not on localhost. |
| Portal, local only (no Telegram login) | http://localhost:5173 |
| Backend health | http://localhost:8000/health |
| ngrok inspector (public URL, traffic) | http://localhost:4040 |
| The bot | forward a post to it in Telegram |

Without the real bot, `docker compose up -d` starts just Postgres, the backend and the
portal.

To always start the tunnel too, put `COMPOSE_PROFILES=tunnel` in `.env`: plain
`docker compose up -d` and `docker compose down` then include ngrok and the webhook
registration, and `--profile tunnel` is no longer needed.

| Task | Command |
|---|---|
| Follow logs | `docker compose logs -f backend portal` |
| Status | `docker compose --profile tunnel ps` |
| Stop (keeps the database) | `docker compose --profile tunnel down` |
| Stop and wipe the database | `docker compose --profile tunnel down -v` |

- Code changes in `app/` and `../portal/src` reload on their own. Rebuild only after
  changing dependencies: `docker compose build backend portal`.
- After editing `.env`, run `up -d` again; `docker compose restart` keeps the old settings.
- After wiping the database, allowlist yourself again
  (`docker compose exec backend python -m app.cli allowlist --telegram-id <id>`) and log in
  to the portal once: the first login recreates your operator account.

## Local development (Docker)

Everything runs in Docker: Postgres, the backend with live reload (the source is
bind-mounted, so edits restart the server), and the portal (`../portal`, Vite dev server
with hot reload). Tests, mypy, ruff and the CLI run in the backend container.

```sh
cp .env.example .env        # fill in TELEGRAM_BOT_TOKEN and TELEGRAM_BOT_USERNAME; set TELEGRAM_WEBHOOK_SECRET
                            # for listening, also TELEGRAM_API_ID and TELEGRAM_API_HASH (my.telegram.org)
docker compose up -d --wait # Postgres, backend on :8000 (migrations run on start), portal on :5173
docker compose logs -f backend
```

The portal and the API share one origin: the portal's dev server proxies `/api`,
`/health`, `/telegram` and `/tick` to the backend, so the session cookie is first-party.

| Task | Command |
|---|---|
| Tests | `docker compose run --rm backend pytest` |
| Typecheck | `docker compose run --rm backend mypy` |
| Lint / format | `docker compose run --rm backend sh -c "ruff check . && ruff format --check ."` |
| CLI | `docker compose exec backend python -m app.cli <command>` |
| New migration | `docker compose exec backend alembic revision -m "<message>"` |
| Portal typecheck / build | `docker compose exec portal npm run typecheck` / `npm run build` |
| Rebuild after changing dependencies | `docker compose build backend` (or `portal`) |
| Stop (keep data) / wipe data | `docker compose --profile tunnel down` / `… down -v` (`--profile tunnel` also stops ngrok) |

Postgres data lives in the `pgdata` volume. The tests create and drop their own
`app_test` database, so they never touch development data. Inside the compose network the
database is `postgres:5432`; from the host it is `localhost:54329`.

The image's `prod` stage (`docker build --target prod .`) runs migrations, then the server
on `$PORT`. Render currently deploys with its native Python runtime (`render.yaml`); see
ticket 12.

### Against a real Telegram bot

Telegram only delivers webhooks to a public HTTPS URL, and Telegram login (the popup the
portal's **Log in with Telegram** button opens) only works on the domain registered for the
bot. The compose `tunnel` profile starts an ngrok tunnel to
the portal (which forwards the API and the webhook to the backend) and, once the tunnel is
up, a one-shot `telegram-webhook` service points the bot's webhook at it.

1. In Telegram, create a bot with @BotFather (`/newbot`) and put its token in `.env` as
   `TELEGRAM_BOT_TOKEN`. Set `TELEGRAM_WEBHOOK_SECRET` to a random string
   (`python3 -c "import secrets; print(secrets.token_urlsafe(32))"`).
2. Put your ngrok authtoken in `.env` as `NGROK_AUTHTOKEN` (ngrok dashboard → Your
   Authtoken, or the `authtoken:` line of the file `ngrok config check` names). The token
   stays in `.env`, never in the image or the repo.
3. Start everything: `docker compose --profile tunnel up -d`. Check it worked with
   `docker compose logs telegram-webhook` (prints `Webhook set to https://…`); the tunnel
   is also visible at http://localhost:4040. Without a token, `docker compose logs ngrok`
   says so and the webhook is left unchanged.
4. Find your Telegram user ID (e.g. message @userinfobot) and allowlist yourself:
   `docker compose exec backend python -m app.cli allowlist --telegram-id <id>`
5. In @BotFather: `/setdomain` → your bot → the tunnel's host (e.g.
   `something.ngrok-free.dev`, no `https://`). A bot has one login domain at a time.
6. Open the tunnel URL, click **Log in with Telegram** and confirm in Telegram. Your first
   login creates your operator account and links you to the bot; the portal shows your name.
7. Set your master channel: create a private channel, add the bot as an admin with
   **Post messages**, and enter its chat ID in the portal's **Master channel** card
   (`docs/user-manual.md`, B2).
8. Forward any post (text or photo) to your bot: the draft appears in your master channel.
   A message from another Telegram account gets no reply, and neither do forwards from an
   allowlisted account that has never logged in.
8. `docker compose exec backend python -m app.cli check-listen-notify` confirms the job
   queue's connection mode.

Re-running step 3 re-registers the webhook, which is needed whenever the tunnel URL changes.
After editing `.env`, use `docker compose --profile tunnel up -d` (it recreates containers
whose settings changed). `docker compose restart` and Docker Desktop's start button reuse
the old environment, so a newly added token is not seen.
When done, `docker compose --profile tunnel stop ngrok`. Telegram retries the webhook and
then gives up; point it elsewhere with `set-webhook --url …` (a bot has one webhook at a time).

## Without Docker for the backend

Postgres still comes from compose (`docker compose up -d postgres`); the backend runs
from a virtualenv and reads `DATABASE_URL=postgresql://app:app@localhost:54329/app` from `.env`.

```sh
python3.12 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/alembic upgrade head
.venv/bin/uvicorn app.asgi:app --reload --port 8000
.venv/bin/pytest && .venv/bin/mypy && .venv/bin/ruff check .
```

Run the tunnel on the host instead (`ngrok http 8000`) and the CLI as `.venv/bin/python -m app.cli`.

## How the tests work

Tests drive the HTTP edges (the Telegram webhook, the portal API, `/tick`, `/health`) with
crafted requests and run against a real Postgres. What the backend calls is faked at the
outbound HTTP layer: the Telegram Bot API (`tests/fake_telegram.py`), Daraz
(`tests/fake_daraz.py`) and link targets (`tests/fake_web.py`). Operators' Telegram
accounts are a fake MTProto client passed to `create_app` (`tests/fake_mtproto.py`), so no
test opens a real Telegram connection. Tests run the jobs until the queue is empty before asserting: one at a time with
`run_jobs`, or as production does, each queue with its own worker, with `run_workers`.

One test is left out of the plain run because it takes a while:
`docker compose run --rm backend pytest -m burst -s` sends a campaign burst through the
whole pipeline (150 posts from 50 listened channels, with Telegram's limits shortened
sixty times and enforced by the fake) and prints how fast it got through. It fails if a
post is lost or sent twice, if Telegram had to answer 429, or if throughput falls below
its floor (`tests/test_burst.py`).

## Operations

```sh
python -m app.cli allowlist --telegram-id <id>        # allow a Telegram account to log in
python -m app.cli access-requests                     # IDs that asked for access on the login page
python -m app.cli set-webhook --url https://<service>.onrender.com/telegram/webhook
python -m app.cli check-listen-notify                                # LISTEN/NOTIFY or polling?
```

## Deploying (Render + Supabase)

Follow [`deployment-production.md`](../docs/deployment-production.md) for the client's
environment, or [`deployment-testing.md`](../docs/deployment-testing.md) for a free one to
test on. Each is complete on its own: Supabase, the backend, the portal static site, the
webhook, the cron and a live check.
[`deployment-render.md`](../docs/deployment-render.md) is the reference behind both.
