# Deploying production, step by step

How to put the system the client's operators use on hosting, from nothing, on the
project's own GitHub, Render, Supabase and cron-job.org accounts. Follow the steps in
order; each ends with a check.

This page is complete on its own. [deployment-render.md](deployment-render.md) has the
reference behind it (every setting, and troubleshooting), and
[deployment-testing.md](deployment-testing.md) describes a free environment to test on.

## What you end up with

| Part | Where | Notes |
|---|---|---|
| Backend: portal API, Telegram webhook, `/tick`, job workers, listener | Render web service `affiliate-backend`, Singapore, the 1 CPU, 2 GB instance ($25 a month), one instance | Defined in [`render.yaml`](../render.yaml). Never sleeps, so the listener keeps its Telegram connections open. |
| Portal | Render static site (free) | Its `/api/*` is rewritten to the backend, so both share one origin and the session cookie is first-party. |
| Database: data, job queue, link cache | Supabase Postgres, Singapore (ap-southeast-1), free plan | Reached through the **session pooler**. |
| Timed work | cron-job.org calls `POST /tick` every minute | Resumes interrupted sends, re-queues drafts stuck converting, checks Daraz sessions when due, prunes old records. |
| Monitoring | cron-job.org calls `GET /health` every 5 minutes | Emails you when it fails. |

The steps use these names. Replace them with the real ones Render gives you:

- `<backend>`: the backend's URL, e.g. `https://affiliate-backend.onrender.com`
- `<portal>`: the portal's URL, e.g. `https://affiliate-portal.onrender.com`

## Before you start

Have these ready:

- [ ] The repo on GitHub with `main` up to date, and the checks passing on it
      ([branching.md](branching.md), "The checks"). Everything on `main` has passed the
      test environment first ([deployment-testing.md](deployment-testing.md)).
- [ ] A Render account connected to that GitHub account, with a **payment method** on
      the workspace. The backend's instance is paid.
- [ ] A Supabase account and a cron-job.org account.
- [ ] The production bot's token from @BotFather. Use a bot that nothing else uses: a bot
      has one webhook and one login domain.
- [ ] The system's Telegram application: `api_id` and `api_hash` from
      <https://my.telegram.org> → **API development tools**, created under the system
      owner's account. The listener needs them.
- [ ] The system owner's numeric Telegram ID (from @userinfobot).
- [ ] The local Docker setup from [`backend/README.md`](../backend/README.md). The
      one-off commands (check the database, set the webhook, allowlist) run from it.
- [ ] A password manager for the secrets.

If an earlier deployment still runs anywhere with this bot's token or with operators'
listener accounts connected, suspend it first. Otherwise it keeps answering for the bot,
or forwards the same posts a second time.

## 1. Create the database (Supabase)

1. Create a project in **Southeast Asia (Singapore)**, `ap-southeast-1`. Save the
   database password. A region cannot be changed later.
2. Open **Database settings → Connection pooling** and set the **pool size** to **40**.
   If the plan refuses 40, leave it at 15 and skip the table in step 3.5.
3. Open **Connect** and copy the **Session pooler** connection string (port **5432**).
   - Not the direct connection: Render has no IPv6, and Supabase's direct host is IPv6
     only.
   - Not the transaction pooler (port 6543): it doesn't support `LISTEN`, which the job
     queue uses.
4. Put the password into the string. If it contains `@`, `:`, `/` or `#`, URL-encode it.
   This string is `DATABASE_URL`.
5. Check it:

   ```sh
   cd backend
   docker compose run --rm -e DATABASE_URL='<session pooler URL>' backend \
     python -m app.cli check-listen-notify
   ```

   If it fails, you will set `JOBS_LISTEN_NOTIFY=false` in step 3.

You don't create any tables. The backend runs its migrations every time it starts.

## 2. Generate the secrets

Generate both on your machine and save them in the password manager:

```sh
# CREDENTIALS_MASTER_KEY: encrypts the operators' Daraz cookies and listener sessions.
python3 -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())"

# TICK_SECRET: cron-job.org sends it to /tick.
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

Never reuse a local or test `CREDENTIALS_MASTER_KEY`. If it is ever lost or changed,
every operator has to paste their Daraz cookies again and reconnect their listener.

## 3. Deploy the backend (Render Blueprint)

1. In Render: **New → Blueprint**, pick the repo and the branch `main`. Render reads
   `render.yaml` and offers the `affiliate-backend` web service.
2. Enter the values it asks for:

   | Variable | Value |
   |---|---|
   | `DATABASE_URL` | The session pooler URL from step 1 |
   | `TELEGRAM_BOT_TOKEN` | The production bot's token |
   | `CREDENTIALS_MASTER_KEY` | From step 2 |
   | `TICK_SECRET` | From step 2 |
   | `TELEGRAM_API_ID`, `TELEGRAM_API_HASH` | The system's Telegram application |
   | `OWNER_TELEGRAM_ID` | The system owner's Telegram ID |
   | `TELEGRAM_BOT_USERNAME` | The bot's username, without `@` |

   Render generates `TELEGRAM_WEBHOOK_SECRET` itself.
3. Apply. Render builds with `pip install .` and starts with
   `alembic upgrade head && uvicorn …`, so the migrations run first.
4. Open the service and confirm what the Blueprint set:
   - **Region:** Singapore.
   - **Instance type:** Standard (1 CPU, 2 GB).
   - **Scaling:** 1 instance, autoscaling off. Never raise it: see
     [One instance only](#one-instance-only).
   - **Auto-Deploy:** off.
5. If the pooler's pool size is 40 (step 1.2), add these under **Environment** and save.
   Saving redeploys. They let the service run 21 jobs at once instead of 9: see
   [How many workers run](#how-many-workers-run).

   | Variable | Value |
   |---|---|
   | `DATABASE_CONNECTION_LIMIT` | 40 |
   | `DATABASE_POOL_SIZE` | 20 |
   | `DATABASE_MAX_OVERFLOW` | 5 |
   | `JOBS_POOL_SIZE` | 6 |
   | `JOBS_CONVERSION_CONCURRENCY` | 6 |
   | `JOBS_PUBLISHING_CONCURRENCY` | 8 |
   | `JOBS_REPLIES_CONCURRENCY` | 4 |
   | `JOBS_RESULTS_CONCURRENCY` | 3 |

   Add `JOBS_LISTEN_NOTIFY` = `false` here too, only if the check in step 1.5 failed.
6. Check it: `curl <backend>/health` prints `"status":"ok"` and `"database":"ok"`.

If the service refuses to start, read its log: when the pools ask for more connections
than `DATABASE_CONNECTION_LIMIT`, it says which numbers to change.

## 4. Deploy the portal (Render static site)

`render.yaml` has no portal, so create it in the dashboard:

1. **New → Static Site**, pick the same repo and the branch `main`.
2. Settings:

   | Setting | Value |
   |---|---|
   | Root directory | `portal` |
   | Build command | `npm ci && npm run build` |
   | Publish directory | `dist` |
   | Environment variable | `NODE_VERSION` = `22.16.0` (the same as `portal/Dockerfile`) |
   | Auto-Deploy | Off |

3. Under **Redirects/Rewrites**, add:

   | Source | Destination | Action |
   |---|---|---|
   | `/api/*` | `<backend>/api/*` | Rewrite |

   **Rewrite**, not Redirect: the browser must get the backend's answer at the portal's
   own URL, or the login does not last.
4. Deploy, then open `<portal>/api/auth/config`. It shows the bot's ID. If you get the
   portal's HTML or a 404, the rewrite isn't working.

## 5. Register the login domain (@BotFather)

In @BotFather send `/setdomain`, pick the production bot, and send the portal's host
without `https://` (e.g. `affiliate-portal.onrender.com`).

## 6. Point the bot's webhook at the backend

Copy `TELEGRAM_WEBHOOK_SECRET` from the backend's **Environment** page on Render, then:

```sh
cd backend
docker compose run --rm \
  -e DATABASE_URL='<session pooler URL>' \
  -e TELEGRAM_BOT_TOKEN='<bot token>' \
  -e TELEGRAM_WEBHOOK_SECRET='<value from Render>' \
  backend python -m app.cli set-webhook --url <backend>/telegram/webhook
```

Check it:

```sh
curl https://api.telegram.org/bot<bot token>/getWebhookInfo
```

Its `url` is `<backend>/telegram/webhook` and there is no `last_error_message`.

> **Warning.** Never run the local tunnel (`docker compose --profile tunnel up`, or
> `COMPOSE_PROFILES=tunnel` in `.env`) with the production bot's token. It points the
> webhook at your machine and production stops getting updates. Keep a separate bot for
> local work.

## 7. Let the system owner in

1. Allowlist the owner in the production database:

   ```sh
   docker compose run --rm -e DATABASE_URL='<session pooler URL>' backend \
     python -m app.cli allowlist --telegram-id <owner's Telegram ID>
   ```

2. In Telegram, open the bot and press **Start**, so that it can send you access
   requests.
3. Open `<portal>`, click **Log in with Telegram**, and confirm. The portal shows
   **Logged in as \<your name\>**. Reload: you are still logged in.
4. Set a **master channel**: create a private channel, add the bot as an admin with
   **Post messages**, and enter its chat ID in the portal's **Master channel** card
   ([user manual](user-manual.md), B2).

## 8. Schedule the tick and the monitor (cron-job.org)

Create two jobs.

| Field | Tick | Monitor |
|---|---|---|
| URL | `<backend>/tick` | `<backend>/health` |
| Method | `POST` | `GET` |
| Header | `X-Tick-Secret: <TICK_SECRET>` | none |
| Schedule | Every minute | Every 5 minutes |
| Notifications | On failure | On failure |
| Save responses | Off | Off |

Run the tick once by hand. It answers `200 {"ok": true}`; a 401 means the secret doesn't
match.

## 9. Live check

Do all of these before telling the client it is ready.

- [ ] Forward a post with a Daraz link to the bot: the draft appears in your master
      channel with its review buttons.
- [ ] A Telegram account that isn't allowlisted messages the bot: no reply.
- [ ] In the portal, connect Daraz (paste cookies, then **Test connection**) and add a
      destination channel. Both show their status.
- [ ] Press **Publish now** on a draft: it reaches the destination channel, and the
      review summary shows the result.
- [ ] Connect a listener account in the portal and switch a channel to listened. Post in
      that channel: the draft appears in the master channel.
- [ ] `curl <backend>/health`: under `listeners`, `"listening": true`; under
      `master_channels`, your channel's status is fine.
- [ ] Leave the backend without traffic for an hour, then `curl <backend>/health`: it
      answers at once.
- [ ] The Render dashboard shows Singapore, the Standard instance and 1 instance on the
      backend.

## 10. Tag the release

Tag what is now live, so that there is a named version to roll back to:

```sh
git switch main && git pull
git tag -a release-2026-12-09 -m "Release 2026-12-09: <what changed>"
git push origin release-2026-12-09
```

Use an annotated tag (`-a`). It records who tagged it, when, and the message, which a
plain tag doesn't; `git show release-2026-12-09` shows them when you choose a version to
roll back to. Add `-2` for a second release on the same day.

## 11. Bring the operators in

1. Each operator opens `<portal>` and requests access from the login page. The owner
   approves in Telegram ([user manual](user-manual.md), A5).
2. Each operator then sets up, in this order: their master channel, their Daraz
   connection, their destination channels, their listener account and listened channels.
   The [user manual](user-manual.md) covers each.
3. A newly listened channel starts in *Manual*. Let an operator watch a day of drafts
   before switching channels to *Auto-publish when clean*.

## How many workers run

One Render instance runs one process. Inside it:

- the web server, which answers the portal, Telegram's webhook and `/tick`;
- the listener, with one Telegram connection per operator's listener account;
- four job queues, each with its own workers, so that one kind of job never waits behind
  another.

| Queue | What it does | Default | With step 3.5 |
|---|---|---|---|
| Conversion (`JOBS_CONVERSION_CONCURRENCY`) | Turns forwarded posts into drafts | 2 | 6 |
| Publishing (`JOBS_PUBLISHING_CONCURRENCY`) | Sends drafts to destination channels | 3 | 8 |
| Replies (`JOBS_REPLIES_CONCURRENCY`) | Button answers, notes, alerts, edits | 2 | 4 |
| Results (`JOBS_RESULTS_CONCURRENCY`) | Shows converted drafts and result lines in the master channel | 2 | 3 |
| **Jobs at once** | | **9** | **21** |

The values in step 3.5 are a starting point, not a measurement. After the first busy
hour, read Render's CPU and memory graphs and the logs. If CPU has room and drafts still
wait, raise the concurrencies, and the pools with them
([deployment-render.md](deployment-render.md), "Job queues and database connections",
has the rules the numbers must keep).

More workers do not pass two limits, which stay by design:

- Telegram: 20 messages a minute to one channel. One master channel shows about 7 to 10
  drafts a minute, however many workers there are.
- Daraz: a pause between one operator's calls to the link generator.

### One instance only

The backend is built to run as one process. Never raise the instance count and never
switch autoscaling on. A second instance would:

- open each operator's listener session a second time (`app/listener/runtime.py`: "Only
  one process may run the listener"), so Telegram may end the session, or a post is
  forwarded twice;
- let twice Telegram's limit through to a channel and halve the pause between Daraz
  calls, because both are counted in memory, per process;
- ask for more database connections than the pooler has.

To do more at once, raise the concurrencies on the one instance, or move it to a larger
instance type.

## Releasing a new version

Auto-deploy is off on both services. For each release:

1. Land the branches that passed the test environment on `main`, run the checks, tag it
   and push the tag ([branching.md](branching.md), "Release").
2. In Render, on the backend and then on the portal: **Manual Deploy → Deploy latest
   commit**. The backend runs any new migrations as it starts.
3. Run step 6 again if the release handles a new kind of Telegram update.
4. `curl <backend>/health`, and check that every listener is listening again.

Roll back with Render's **Rollback**, or by deploying the previous tag. The database is
not rolled back; additive migrations are what keep the older code working on the newer
schema.

## Things to know

- **Deploys and the listener.** Render keeps the old instance running for a short time
  after the new one is live, so two processes may hold the same listener session for a
  moment. Whether Telegram then ends that session has not been checked. After each
  deploy, look at the portal's Listener card or `/health`.
- **The catch-up window.** A post made while the backend is down is picked up when the
  listener reconnects, if it is younger than the catch-up window (30 minutes by default).
  Keep deploys and outages shorter than that.
- **Blueprint sync.** `render.yaml` is what Render keeps the backend's region, plan and
  instance count at. A change made to those in the dashboard is overwritten at the next
  sync, so change the file.
- **Supabase's free plan.** A free project pauses after a long period without activity;
  with a tick every minute that does not happen. It has no backups you can restore from:
  buy Supabase Pro when the data must not be lost.
- **Secrets.** "Changing secrets" in [deployment-render.md](deployment-render.md) says
  what to do after changing each one.
- **Something is wrong.** "Troubleshooting" in
  [deployment-render.md](deployment-render.md) lists symptoms and their likely causes.
