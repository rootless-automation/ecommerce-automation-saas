# Deploying to Render and Supabase

The reference for hosting the system: the steps for a free environment, every setting,
later deploys and troubleshooting.

- To deploy **production**, follow [deployment-production.md](deployment-production.md).
  It is complete on its own and links here only for reference.
- To deploy the **free test environment**, follow
  [deployment-testing.md](deployment-testing.md). It is complete on its own too.

`render.yaml` describes production: Singapore, a paid instance, one instance. A free
service is created by hand: [deployment-testing.md](deployment-testing.md), step 3.

This guide puts the system on free hosting, as [ADR-0002](adr/0002-render-free-tier-hosting.md)
decides: the backend on a Render web service, the portal on a Render static site, and
Postgres on Supabase. It's ticket 12 (`.scratch/sprint-1/issues/12-deploy-render-supabase.md`).
Tick that ticket's boxes as you go.

## What runs where

| Part | Where | Notes |
|---|---|---|
| Backend: portal API, Telegram webhook, `/tick`, job worker, listener | Render web service `affiliate-backend` (free) | Defined in [`render.yaml`](../render.yaml). Sleeps after about 15 minutes without traffic, which stops the listener: see "Listening needs a plan that never sleeps" below. |
| Portal | Render static site | Built with Vite. Its `/api/*` is rewritten to the backend, so the portal and the API share one origin and the session cookie is first-party. |
| Database (data, job queue, link cache) | Supabase Postgres (free) | Use the **session pooler** URL. |
| Timed work: Daraz session checks, resuming interrupted sends, expiry alerts not sent yet, pruning old listener pickups and auto-publish counts | cron-job.org calls `POST /tick` every hour | Authenticated with the `X-Tick-Secret` header. |

Telegram sends updates straight to the backend's URL (`/telegram/webhook`). The Telegram
login only works on the **portal's** domain, the one registered with @BotFather.

The examples below use these names. Replace them with the real ones Render gives you:

- `<backend>`: the backend's URL, e.g. `https://affiliate-backend.onrender.com`
- `<portal>`: the portal's URL, e.g. `https://affiliate-portal.onrender.com`

### Listening needs a plan that never sleeps

Everything in this guide works on the free plan except listening (sprint 2). The listener
holds a Telegram connection open inside the backend, and a sleeping service drops it:
posts in listened channels are then only picked up when something wakes the backend, and
only if they are younger than the catch-up window (30 minutes by default). To listen
reliably, put the web service on a paid plan
([ADR-0002](adr/0002-render-free-tier-hosting.md), Phase 2 note;
[deployment-production.md](deployment-production.md)). A test environment can stay on the
free plan with a keep-awake ping ([deployment-testing.md](deployment-testing.md)). `render.yaml` names the paid plan, so a free service is created by hand (step 3 there).

## Before you start

- A Render account and a Supabase account. Both free plans work without a credit card.
- The repo pushed to GitHub or GitLab. Render deploys from a git remote, and this repo
  doesn't have one yet (`docs/todos/migrate-issue-tracker-to-github.md`).
- The bot's token from @BotFather, and your own numeric Telegram ID (from @userinfobot).
- A cron-job.org account.
- The local Docker setup from [`backend/README.md`](../backend/README.md). You run the
  one-off commands (allowlist, set-webhook) from it against the production database,
  because Render's free plan has no shell.

## 1. Create the database (Supabase)

1. Create a project. Pick the region closest to your operators (for Bangladesh,
   Singapore). Save the database password.
2. Open **Connect** and copy the **Session pooler** connection string (port **5432**).
   - Don't use the direct connection: Render has no IPv6, and Supabase's direct host is
     IPv6 only.
   - Don't use the transaction pooler (port 6543): it doesn't support `LISTEN`, which the
     job queue uses.
3. Put the password into the string. If it contains `@`, `:`, `/` or `#`, URL-encode it.
   This string is `DATABASE_URL`.
4. Check whether the connection supports `LISTEN/NOTIFY`:

   ```sh
   cd backend
   docker compose run --rm -e DATABASE_URL='<session pooler URL>' backend \
     python -m app.cli check-listen-notify
   ```

   If it works, keep `JOBS_LISTEN_NOTIFY=true`. If it fails, set `JOBS_LISTEN_NOTIFY=false`
   on Render in step 3. The worker then polls every `JOBS_POLLING_INTERVAL_SECONDS`
   (5 s). Note the result in ticket 12.

You don't need to create any tables. The backend runs its migrations every time it
starts.

## 2. Generate the secrets

Generate these on your machine and keep them in a password manager:

```sh
# CREDENTIALS_MASTER_KEY: encrypts the operators' Daraz cookies and listener sessions.
# 32 random bytes, base64.
python3 -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())"

# TICK_SECRET: the cron sends it to /tick.
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

Render generates `TELEGRAM_WEBHOOK_SECRET` itself (step 3). Use a new
`CREDENTIALS_MASTER_KEY` for production, not your local one.

## 3. Deploy the backend (Render Blueprint)

1. In Render: **New → Blueprint**, then pick the repo. Render reads `render.yaml` and
   offers the `affiliate-backend` web service.
2. Enter the values that `render.yaml` leaves to the dashboard:

   | Variable | Value |
   |---|---|
   | `DATABASE_URL` | The session pooler URL from step 1 |
   | `TELEGRAM_BOT_TOKEN` | The bot's token |
   | `CREDENTIALS_MASTER_KEY` | From step 2 |
   | `TELEGRAM_API_ID`, `TELEGRAM_API_HASH` | The system's Telegram application, from <https://my.telegram.org> → **API development tools**, created under your own account. Needed only for listening: left empty, everything else works and the portal's Listener card answers that the server can't connect Telegram accounts yet. |
   | `TICK_SECRET` | From step 2. Without it every `/tick` is refused (401), so Daraz expiry is never detected. |
   | `OWNER_TELEGRAM_ID` | Your Telegram ID. Without it access requests from the login page don't reach you in Telegram; only `access-requests` lists them. |
   | `TELEGRAM_BOT_USERNAME` | The bot's username, without `@`. Without it nothing breaks: the login button uses the bot's ID, which comes from the token. |

   `TELEGRAM_WEBHOOK_SECRET` is generated. `PYTHON_VERSION`, `JOBS_LISTEN_NOTIFY` and
   `LOG_LEVEL` are set by the Blueprint.
3. Apply. Render builds with `pip install .` and then starts with
   `alembic upgrade head && uvicorn …`, so the migrations run first.
4. Only if step 1.4 failed: add `JOBS_LISTEN_NOTIFY` = `false` under the service's
   **Environment** and save. Saving redeploys.
5. Check it: `curl <backend>/health` should print `"status":"ok"` and `"database":"ok"`.
   The first request after a sleep can take 30–60 s.

### Job queues and database connections

Jobs run in four queues, each with its own worker, so one kind never waits behind
another. The defaults fit the Supabase pooler's default pool size of 15 and need no
variable on Render.

| Variable | Default | What it sets |
|---|---|---|
| `JOBS_CONVERSION_CONCURRENCY` | 2 | Drafts converted at once |
| `JOBS_PUBLISHING_CONCURRENCY` | 3 | Drafts published at once. Each destination channel still gets at most 1 message a second and 20 a minute, whatever this is |
| `JOBS_REPLIES_CONCURRENCY` | 2 | Button answers, notes, alerts and edits sent at once |
| `JOBS_RESULTS_CONCURRENCY` | 2 | Converted drafts shown, and result lines of auto-published drafts sent, at once (they wait for the master channel's turn) |
| `DATABASE_POOL_SIZE` | 5 | Connections the app keeps open |
| `DATABASE_MAX_OVERFLOW` | 2 | Extra connections it may open when those are busy |
| `DATABASE_POOL_TIMEOUT_SECONDS` | 15 | A request or job that waits this long for a connection fails, with an error naming the pool's size |
| `JOBS_POOL_SIZE` | 3 | Connections of the job queue itself |
| `DATABASE_CONNECTION_LIMIT` | 15 | The pooler's pool size (Supabase → **Database settings** → **Connection pooling**) |
| `DATABASE_PING_AFTER_IDLE_SECONDS` | 30 | A pooled connection idle this long is checked before it is used again, and replaced if it no longer works. 0 checks before every use, one more round trip to the database each time |
| `DATABASE_POOL_RECYCLE_SECONDS` | 1800 | A pooled connection is replaced once it is this old |
| `PUBLISHING_RIGHTS_CHECK_REUSE_SECONDS` | 300 | A destination channel where the bot's rights were found fine this recently is not asked about again before a delivery. 0 asks every time |

The service may hold `DATABASE_POOL_SIZE` + `DATABASE_MAX_OVERFLOW` + `JOBS_POOL_SIZE`
connections, plus 4 for LISTEN when `JOBS_LISTEN_NOTIFY` is true: 14 with the defaults,
which leaves 1 of the pooler's 15 for the migrations and the CLI. If
that sum is over `DATABASE_CONNECTION_LIMIT`, the service refuses to start and the log
says which numbers to change. To run more jobs at once, raise the pooler's pool size in
Supabase first, then `DATABASE_CONNECTION_LIMIT` and the pool sizes with it. Keep the
four concurrencies together at or below `DATABASE_POOL_SIZE` + `DATABASE_MAX_OVERFLOW`:
a job holds a connection while it works. During a deploy the old and the new process
overlap for a moment and together may ask for more than the pooler has; whichever waits
longer than `DATABASE_POOL_TIMEOUT_SECONDS` fails and is retried.

### The master channel in a burst

What the bot sends to an operator's master channel keeps to limits of its own, like a
delivery to a destination channel. They need no variable on Render.

| Variable | Default | What it sets |
|---|---|---|
| `MASTER_CHANNEL_INTERVAL_SECONDS` | 1 | Seconds between two messages to one master channel |
| `MASTER_CHANNEL_MAX_PER_WINDOW` | 20 | Messages to one master channel per window (an album counts once per item) |
| `MASTER_CHANNEL_WINDOW_SECONDS` | 60 | The window |
| `TURN_WAIT_ON_THE_SPOT_SECONDS` | 3 | A job waits this long for a channel's turn where it is; for longer it frees its worker and comes back |
| `TURN_RETURN_EARLY_SECONDS` | 2 | How long before a turn booked for it a job comes back (keep it below the wait on the spot) |
| `CONVERTING_MESSAGE_MAX_WAITING` | 5 | While more of an operator's drafts than this are converting, a new one gets no "Converting…" message. 0: no such count is kept. Either way the message is left out when the channel has no turn free within a few seconds |
| `CONVERTING_STUCK_AFTER_SECONDS` | 600 | `/tick` queues conversion again for a draft left converting this long |

A draft shown for review is three messages ("Converting…", the post, the review
summary), or two in a burst, so one master channel shows about 7 to 10 drafts a minute; an auto-published draft
is two (the post and its result line). A draft that has to wait is given a turn of its
own: it frees its worker, comes back for that turn, and is shown whole (its post and its
review summary together). Turns go in the order drafts were ready, and none goes unused.
Telegram states 20 a minute for groups; for a channel the figure
is a cautious guess. Raise `MASTER_CHANNEL_MAX_PER_WINDOW` to try more: if Telegram
answers 429, the bot waits as long as it says, and that costs none of a job's retries.

### The listener in a burst

A listener account forwards posts to the bot one at a time, `LISTENER_FORWARD_GAP_SECONDS`
(1) apart. When Telegram asks the account to wait (FloodWait), all its forwards wait: up
to `LISTENER_FLOOD_WAIT_MAX_SECONDS` (300) on the spot, longer in the background. A post
still waiting after the operator's catch-up window is given up, and the operator gets one
line saying how many. While posts wait, the log says how many once per
`LISTENER_CHECK_SECONDS` (60): `listened posts waiting to be forwarded`.

Posts of a protected channel (ADR-0013) wait in the same line. Each is a download and an
upload, so one takes seconds, and a video near the 50 MB cap up to a minute or so, within
`LISTENER_COPY_TIMEOUT_SECONDS` (300) an attempt. Files go through a temporary directory
on the instance's disk and are removed as soon as the copy is sent. To stop all copying,
set `LISTENER_COPY_PROTECTED` to `false` and restart the service.

A job whose process was killed mid-run is queued again once its worker has sent no
heartbeat for `JOBS_STALLED_AFTER_SECONDS` (30).

Jobs that succeeded are deleted from the queue's tables as they finish; failed ones are
kept. Rows of jobs that succeeded before this change stay until removed by hand
(`DELETE FROM procrastinate_jobs WHERE status = 'succeeded'`).

## 4. Deploy the portal (Render static site)

`render.yaml` has no portal yet, so create it in the dashboard:

1. **New → Static Site**, then pick the same repo.
2. Settings:

   | Setting | Value |
   |---|---|
   | Root directory | `portal` |
   | Build command | `npm ci && npm run build` |
   | Publish directory | `dist` |
   | Environment variable | `NODE_VERSION` = `22.16.0` (the same as `portal/Dockerfile`) |

3. Under **Redirects/Rewrites**, add this rule:

   | Source | Destination | Action |
   |---|---|---|
   | `/api/*` | `<backend>/api/*` | Rewrite |

   Use **Rewrite**, not Redirect. A rewrite serves the backend's response at the portal's
   own URL, so the browser stores the session cookie for the portal's domain. Only `/api`
   goes through the portal: Telegram and the cron call the backend directly.
4. Deploy, then open `<portal>/api/auth/config`. It should show the bot's ID. If you get
   the portal's HTML or a 404, the rewrite isn't working.

## 5. Register the login domain (@BotFather)

In @BotFather, send `/setdomain`, pick the bot, and send the portal's host without
`https://` (e.g. `affiliate-portal.onrender.com`).

A bot has one login domain at a time. This replaces your local tunnel's domain, so the
**Log in with Telegram** button stops working locally until you set it back.

## 6. Point the bot's webhook at the backend

Copy `TELEGRAM_WEBHOOK_SECRET` from the backend's **Environment** page on Render, then run:

```sh
cd backend
docker compose run --rm \
  -e DATABASE_URL='<session pooler URL>' \
  -e TELEGRAM_BOT_TOKEN='<bot token>' \
  -e TELEGRAM_WEBHOOK_SECRET='<value from Render>' \
  backend python -m app.cli set-webhook --url <backend>/telegram/webhook
```

The secret must match Render's. Telegram sends it with every update, and the backend
refuses updates without it.

This command also tells Telegram which kinds of update to send. **Run it again after
deploying a version that handles a new kind.** The master channel release added edits to
channel posts: until the webhook is registered again, editing a draft's post in the
master channel does nothing, with no error anywhere.

> **Warning.** A bot has one webhook. `docker compose --profile tunnel up` (or
> `COMPOSE_PROFILES=tunnel` in `.env`) points it back at your ngrok tunnel, and production
> then stops getting updates. Use a separate bot for local development, or run this step
> again afterwards.

## 7. Let yourself in

1. Allowlist yourself in the production database:

   ```sh
   docker compose run --rm -e DATABASE_URL='<session pooler URL>' backend \
     python -m app.cli allowlist --telegram-id <your Telegram ID>
   ```

2. In Telegram, open the bot and press **Start**. This lets it message you with access
   requests (`OWNER_TELEGRAM_ID`).
3. Open `<portal>`, click **Log in with Telegram**, and confirm. The portal should show
   **Logged in as \<your name\>**. Reload the page: you should still be logged in. If
   reloading logs you out, the session cookie isn't surviving the rewrite (see
   Troubleshooting).

4. Set your **master channel**: create a private channel, add the bot as an admin with
   **Post messages**, and enter its chat ID in the portal's **Master channel** card
   ([user manual](user-manual.md), B2). Until you do, every draft waits and the bot tells
   you so once.

After that, other operators request access from the login page, and you approve them in
Telegram ([user manual](user-manual.md), A5). Each of them sets their own master channel.

## 8. Schedule the tick (cron-job.org)

Create a cron job:

| Field | Value |
|---|---|
| URL | `<backend>/tick` |
| Method | `POST` |
| Header | `X-Tick-Secret: <TICK_SECRET>` |
| Schedule | Every hour |
| Timeout | The maximum. The first call after a sleep waits for the backend to start. |

Run it once by hand. It should answer `200 {"ok": true}`; a 401 means the secret doesn't
match. Move it to every minute once scheduled posts exist (ADR-0002).

## 9. Live check

These come from ticket 12:

- [ ] Forward a post to the bot: the draft appears in your master channel, with its
      review buttons under it.
- [ ] A Telegram account that isn't allowlisted messages the bot: no reply.
- [ ] Wait until the backend sleeps (about 15 minutes idle), then forward a post: the
      draft still arrives, 30–60 s late.
- [ ] In the portal, connect Daraz (paste cookies, then **Test connection**) and add a
      destination channel. Both should show their status.

## Later deploys

### Upgrading to master channels

The release that adds the master channel (ADR-0006) needs two steps right after it is
deployed, in this order:

1. **Register the webhook again** (step 6), so that Telegram sends edits to channel posts.
2. **Each operator sets their master channel** in the portal (user manual, B2).

Between the deploy and step 2, new drafts are held, not lost: the operator gets one
"⚠ Drafts are waiting" alert, and the drafts are posted once the master channel is set,
except those older than the catch-up window (30 minutes by default). Previews that were
already in an operator's chat with the bot keep their working buttons.

### Routine deploys

- **Code:** both services deploy from `main` with auto-deploy off. After tagging a
  release ([branching.md](branching.md), "Release"), start the deploy by hand on the
  backend and on the portal (**Manual Deploy → Deploy latest commit**). The backend runs
  any new migrations as it starts.
- **Rolling back:** Render's **Rollback** redeploys an older build, but it doesn't undo
  migrations. If a deploy added one, check that the older code still works with the new
  schema before you roll back.
- **Moving the domain** (custom domain or a new service name): run step 5 again with the
  new portal host, and step 6 if the backend's URL changed. Update the rewrite in step 4
  and the cron URL in step 8.

### Changing secrets

| Secret | After changing it |
|---|---|
| `TELEGRAM_WEBHOOK_SECRET` | Run step 6 again with the new value. |
| `TICK_SECRET` | Update the cron header. |
| `CREDENTIALS_MASTER_KEY` | Saved Daraz cookies and listener sessions become unreadable, so every operator pastes their cookies again and reconnects their listener account. Only change it if it leaked. |
| `TELEGRAM_BOT_TOKEN` (revoked in @BotFather) | Update it on Render, then run step 6 again. The bot's ID stays the same. |

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| `/health` reports a database error | The wrong Supabase URL (direct or transaction pooler), or a password that isn't URL-encoded. Use the session pooler on port 5432. |
| Telegram's login popup says "Bot domain invalid" | @BotFather's domain isn't the portal's host (step 5). |
| Login works, but a reload logs you out, or every action fails with "Something went wrong" | The `/api/*` rewrite is missing or set to Redirect, or the session cookie isn't passed through. Check `<portal>/api/me` in the browser's network tab: after login it should return 200, not 401. |
| The bot gets no updates | Check the webhook with `curl https://api.telegram.org/bot<token>/getWebhookInfo`. Its `url` must be `<backend>/telegram/webhook`. If `last_error_message` mentions 401 or 403, the secret doesn't match (step 6). |
| Daraz expiry is never detected | The cron isn't running, or `TICK_SECRET` doesn't match (step 8). |
| The portal's Listener card says the server can't connect Telegram accounts yet | `TELEGRAM_API_ID` and `TELEGRAM_API_HASH` aren't set (step 3). |
| Nothing appears in the master channel, and the bot says "Drafts are waiting" | The operator has no master channel, or the bot was removed from it or lost **Post messages**. `/health` lists each operator's master channel status. See the user manual, B2. |
| A post edited in the master channel is published unedited | The webhook was registered before edits were supported: run step 6 again. Or Publish now was pressed before "Edited by hand" appeared. |
| Posts in listened channels arrive late or not at all | The backend slept and the listener lost its connection. See "Listening needs a plan that never sleeps". |
| The first draft of the day is slow | Normal on the free plan: the backend was asleep. Telegram retries, so the post isn't lost. |
| Supabase says the project is paused | Free projects pause after a long period without activity. Resume it in the Supabase dashboard. |
