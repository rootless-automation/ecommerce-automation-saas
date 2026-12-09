# Deploying the test environment, step by step

How to put a hosted copy of the system up for a **closed test with 3 to 5 testers**, on
free Render and Supabase plans. It runs the `development` branch: the batch of features
and fixes under test. A branch reaches `main`, and so production, only after it has
passed here ([branching.md](branching.md)). Follow the steps in order; each ends with a
check.

This page is complete on its own. [deployment-render.md](deployment-render.md) has the
reference behind it (every setting, and troubleshooting).
[deployment-production.md](deployment-production.md) is the guide for production; the
steps here follow the same order, so a test run is also a rehearsal of that deploy.

The limits quoted here come from
[research/keep-awake-with-cron-job-org.md](research/keep-awake-with-cron-job-org.md),
which read Render's and cron-job.org's pages on 2026-12-06; check them again before
relying on them.

## What this environment is, and is not

| Good for | Not good for |
|---|---|
| 3 to 5 testers trying every feature with a real bot and real Telegram channels | Operators who rely on it: Render "might restart a Free web service at any time" |
| Finding what is wrong or unclear before the client sees it | Judging speed. The free instance has a tenth of a CPU; production has ten times that |
| Rehearsing the production deploy | Anything that must not miss a post |

Two things follow for the testers:

- A slow draft here says nothing about production. Report what is wrong, not what is
  slow.
- Testers connect real accounts (Daraz, and a Telegram account for listening). Treat this
  environment's secrets as carefully as production's, and take the accounts out again
  when the test ends ([After the test](#after-the-test)).

## What you end up with

| Part | Where | Notes |
|---|---|---|
| Backend | Render web service `affiliate-backend-test`, Singapore, **Free** instance, created by hand | Sleeps after 15 minutes without traffic; the tick below keeps it awake. |
| Portal | A second Render static site (free) | Its `/api/*` is rewritten to the test backend. |
| Database | A second Supabase project, Singapore, free plan | Session pooler, pool size left at 15. |
| Timed work, and staying awake | cron-job.org calls `POST /tick` every minute | The same schedule as production. |
| Monitoring | cron-job.org calls `GET /health` every 5 minutes | Emails you when the backend is down or asleep. |

The steps use these names. Replace them with the real ones Render gives you:

- `<backend>`: the test backend's URL, e.g. `https://affiliate-backend-test.onrender.com`
- `<portal>`: the test portal's URL, e.g. `https://affiliate-portal-test.onrender.com`

## Keep it apart from production

Give the test environment its own copy of everything below. Sharing any of them breaks
production or mixes its data.

| Thing | Why it must be separate |
|---|---|
| Telegram bot (a second one from @BotFather) | A bot has one webhook and one login domain. Pointing the production bot at the test backend stops production. |
| Supabase project | Test drafts, testers and the job queue must not reach production data. Never give the test service the production `DATABASE_URL`. |
| `CREDENTIALS_MASTER_KEY`, `TICK_SECRET`, `TELEGRAM_WEBHOOK_SECRET` | New values, generated in step 2. |
| Render services | A second backend and a second portal, with their own URLs. |
| cron-job.org jobs | They call the test backend's URL with the test secret. |
| Master channels and destination channels | Test channels only. A draft published here goes to whatever channels a tester registered in this portal. |

`TELEGRAM_API_ID` and `TELEGRAM_API_HASH` can be the same as production's: they identify
the system's Telegram application, not an environment.

A tester must not connect the same Telegram account as a listener here and in production
at the same time, with the same channels listened: both would forward the same posts.

## Before you start

- [ ] The repo on GitHub, with `development` pushed and holding the batch to test
      ([branching.md](branching.md), "Test on `development`"), and the checks passing on
      it ([branching.md](branching.md), "The checks").
- [ ] The Render, Supabase and cron-job.org accounts. No payment method is needed for the
      test services.
- [ ] A **test bot** from @BotFather, and its token.
- [ ] `TELEGRAM_API_ID` and `TELEGRAM_API_HASH` (the system's Telegram application, from
      <https://my.telegram.org> → **API development tools**).
- [ ] The system owner's numeric Telegram ID (from @userinfobot).
- [ ] The local Docker setup from [`backend/README.md`](../backend/README.md), for the
      one-off commands.
- [ ] The list of testers, 3 to 5 people. Each needs a Telegram account, a Daraz
      affiliate account, and two private channels of their own to create: a master
      channel and a test destination channel.

If a test environment from before is still up, for example one that ran `main`, take it
down first ([After the test](#after-the-test)) and start here from step 1. From this
deploy on, the environment is kept, and its database follows the same rules as
production's ([The test database](#the-test-database)).

## 1. Create the database (Supabase)

1. Create a second project in **Southeast Asia (Singapore)**, `ap-southeast-1`, with a
   name that says it is for testing. Save the database password.
2. Leave the pooler's pool size at its default, 15. The backend's default settings fit
   it.
3. Open **Connect** and copy the **Session pooler** connection string (port **5432**).
   Not the direct connection (IPv6 only) and not the transaction pooler (port 6543, no
   `LISTEN`).
4. Put the password into the string. If it contains `@`, `:`, `/` or `#`, URL-encode it.
   This string is `DATABASE_URL`.
5. Check it:

   ```sh
   cd backend
   docker compose run --rm -e DATABASE_URL='<session pooler URL>' backend \
     python -m app.cli check-listen-notify
   ```

   If it fails, you will set `JOBS_LISTEN_NOTIFY=false` in step 3.

## 2. Generate the secrets

Generate all three on your machine and save them in a password manager, marked as the
test environment's:

```sh
# CREDENTIALS_MASTER_KEY: encrypts the testers' Daraz cookies and listener sessions.
python3 -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())"

# TICK_SECRET: cron-job.org sends it to /tick.
python3 -c "import secrets; print(secrets.token_urlsafe(32))"

# TELEGRAM_WEBHOOK_SECRET: Telegram sends it with every update.
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

Don't reuse production's or your local ones.

## 3. Create the backend by hand (Render web service)

Don't use a Blueprint here. `render.yaml` describes production: a Blueprint made from it
creates a paid service, and a sync puts it back on the paid plan if you change it in the
dashboard.

1. In Render: **New → Web Service**, pick the repo and the branch `development`.
2. Settings:

   | Setting | Value |
   |---|---|
   | Name | `affiliate-backend-test` |
   | Region | Singapore. It cannot be changed later. |
   | Language | Python 3 |
   | Root directory | `backend` |
   | Build command | `pip install .` |
   | Start command | `alembic upgrade head && uvicorn app.asgi:app --host 0.0.0.0 --port $PORT` |
   | Instance type | **Free** |
   | Health check path | `/health` |
   | Auto-Deploy | Off |

3. Environment variables:

   | Variable | Value |
   |---|---|
   | `PYTHON_VERSION` | `3.12.8` |
   | `DATABASE_URL` | The session pooler URL from step 1 |
   | `TELEGRAM_BOT_TOKEN` | The **test** bot's token |
   | `TELEGRAM_WEBHOOK_SECRET` | From step 2 |
   | `CREDENTIALS_MASTER_KEY` | From step 2 |
   | `TICK_SECRET` | From step 2 |
   | `TELEGRAM_API_ID`, `TELEGRAM_API_HASH` | The system's Telegram application |
   | `OWNER_TELEGRAM_ID` | The system owner's Telegram ID |
   | `TELEGRAM_BOT_USERNAME` | The test bot's username, without `@` |
   | `LOG_LEVEL` | `INFO` |
   | `JOBS_LISTEN_NOTIFY` | `true`, or `false` if the check in step 1.5 failed |

   Don't add the pool and concurrency variables from the production guide: they need a
   pooler of 40.
4. Create the service and wait for the first deploy.
5. Check it: `curl <backend>/health` prints `"status":"ok"` and `"database":"ok"`.

## 4. Deploy the portal (Render static site)

1. **New → Static Site**, pick the same repo and the branch `development`.
2. Settings:

   | Setting | Value |
   |---|---|
   | Name | `affiliate-portal-test` |
   | Root directory | `portal` |
   | Build command | `npm ci && npm run build` |
   | Publish directory | `dist` |
   | Environment variable | `NODE_VERSION` = `22.16.0` |
   | Auto-Deploy | Off |

3. Under **Redirects/Rewrites**, add:

   | Source | Destination | Action |
   |---|---|---|
   | `/api/*` | `<backend>/api/*` | Rewrite |

   **Rewrite**, not Redirect, and the **test** backend's URL.
4. Deploy, then open `<portal>/api/auth/config`. It shows the test bot's ID.

## 5. Register the login domain (@BotFather)

In @BotFather send `/setdomain`, pick the **test** bot, and send the test portal's host
without `https://`.

## 6. Point the test bot's webhook at the backend

```sh
cd backend
docker compose run --rm \
  -e DATABASE_URL='<session pooler URL>' \
  -e TELEGRAM_BOT_TOKEN='<test bot token>' \
  -e TELEGRAM_WEBHOOK_SECRET='<value from step 2>' \
  backend python -m app.cli set-webhook --url <backend>/telegram/webhook
```

Check it:

```sh
curl https://api.telegram.org/bot<test bot token>/getWebhookInfo
```

Its `url` is `<backend>/telegram/webhook` and there is no `last_error_message`.

## 7. Let the system owner in

1. Allowlist the owner in the test database:

   ```sh
   docker compose run --rm -e DATABASE_URL='<session pooler URL>' backend \
     python -m app.cli allowlist --telegram-id <owner's Telegram ID>
   ```

2. In Telegram, open the test bot and press **Start**, so that it can send you access
   requests.
3. Open `<portal>`, log in with Telegram, and reload: you are still logged in.
4. Set a test **master channel** ([user manual](user-manual.md), B2).

## 8. Schedule the tick and the monitor (cron-job.org)

Create two jobs for the test backend.

| Field | Tick | Monitor |
|---|---|---|
| URL | `<backend>/tick` | `<backend>/health` |
| Method | `POST` | `GET`, no headers, no body |
| Header | `X-Tick-Secret: <TICK_SECRET>` | none |
| Schedule | Every minute | Every 5 minutes |
| Timeout | The default (30 s) | The default (30 s) |
| Save responses | Off | Off. The body lists operators' internal IDs and connection states. |
| Notify on failure | On, after 2 or 3 failures in a row | On, after 2 or 3 failures in a row |
| Notify when the job is disabled | On | On |

Run the tick once by hand. It answers `200 {"ok": true}`; a 401 means the secret doesn't
match.

Render spins a free service down after 15 minutes without inbound traffic. The tick every
minute prevents that, and the monitor still does if the tick job stops. cron-job.org
disables a job after more than 25 failures in a row, and listening then stops without any
other sign: that is what the "disabled" notification is for.

## 9. Check it yourself before inviting anyone

- [ ] Forward a post with a Daraz link to the test bot: the draft appears in your master
      channel with its review buttons.
- [ ] A Telegram account that isn't allowlisted messages the bot: no reply.
- [ ] Connect Daraz in the portal, add a test destination channel, and press **Publish
      now** on a draft: it reaches the channel.
- [ ] Connect a listener account, switch a channel to listened, and post in it: the draft
      appears in the master channel.
- [ ] Leave the environment alone for an hour, then `curl <backend>/health`: it answers
      at once, and under `listeners` shows `"listening": true`.
- [ ] In Render, **Billing → Monthly Included Usage** shows the hours of one free service
      only.

## 10. Tag the test build

Tag what the test environment now runs, so that every report can name the build it was
made on:

```sh
git switch development && git pull
git tag -a test-2026-12-09 -m "Test build: feature/12-auto-publish-limit, fix/15-expiry-race"
git push origin test-2026-12-09
```

- Use an annotated tag (`-a`), as for releases. It records who tagged it and when, and
  the message lists the branches in the batch.
- Name it `test-` and the date. Add `-2` for a second build on the same day.
- Check that the commit Render shows on the latest deploy of the test backend is the one
  `git rev-parse --short test-2026-12-09` prints.

`development` is reset after every release, which drops its commits from the branch. The
tag keeps the tested commit, so a problem found later can still be checked against
exactly what was tested.

## 11. Bring the testers in

1. Send each tester the portal's URL, the test bot's username and the
   [user manual](user-manual.md).
2. Each tester opens `<portal>` and requests access from the login page. The owner
   approves in Telegram ([user manual](user-manual.md), A5). Approve only the people on
   your list.
3. Each tester sets up, in this order: a master channel, their Daraz connection, a test
   destination channel, their listener account and a few listened channels.
4. Each tester raises their **Catch-up window** in **Publishing settings** from 30 to
   between 60 and 120 minutes. A restart of the free service then loses nothing unless
   it lasts longer than the window.
5. Agree where problems are reported, for example one Telegram group with the owner, and
   what a report says: the test build's tag, what they did, what they expected, what
   happened, and the time.

## 12. What the testers try

Give every tester this list. Between them, each line should be done by at least two
people.

**Getting posts in**

- [ ] Forward a post by hand, with one Daraz link and with several.
- [ ] Forward an album.
- [ ] Forward a post with a link of another shop, and one with no link at all.
- [ ] Post in a listened channel while doing nothing else: the draft arrives on its own.

**Review**

- [ ] Publish now and Reject, each on a draft.
- [ ] Edit a draft's post in the master channel, then publish: it goes out as edited.
- [ ] A draft with a failed link: retry it, and publish one with the clean URL.
- [ ] A second person in the master channel presses a button: it works for them too.

**Automatic publishing**

- [ ] Switch one listened channel to *Auto-publish when clean*: a clean post publishes
      without a press and leaves a result line.
- [ ] The same products posted twice within the duplicate window: the second waits as a
      duplicate, with a note naming the first.

**Following the source**

- [ ] Edit a post in a listened channel after it was published: the destination post
      changes.
- [ ] Delete a post in a listened channel: it disappears from the destination channel.

**When things break**

- [ ] Remove the bot from the master channel: one "Drafts are waiting" alert, and the
      drafts arrive after the bot is added again.
- [ ] Let a Daraz connection expire, or paste wrong cookies: the portal and the bot say
      so.

**A burst, once, together**

- [ ] At an agreed time, every tester posts 20 to 30 posts within a few minutes in their
      listened channels, some with the same products. Afterwards: every post became a
      draft or a duplicate, none is left showing "Converting…", nothing was published
      twice, and buttons answered while it ran. Write the times down in ticket 11
      (`.scratch/campaign-burst/issues/11-burst-test-and-live-check.md`), with the note
      that they come from the free instance.

To measure speed as production will have it, change the test backend's instance type to
Standard for the hour of the burst and back to Free afterwards. Render bills that by the
time used; it needs a payment method.

## Testing a new batch

The environment stays up from batch to batch. Auto-deploy is off, so it runs only what
you deploy. For each new batch:

1. Merge the batch's branches into `development`, run the checks and push
   ([branching.md](branching.md), "Test on `development`").
2. Tag it as in [step 10](#10-tag-the-test-build), with the new date and the batch's
   branches in the message.
3. In Render, on the test backend and then on the test portal: **Manual Deploy → Deploy
   latest commit**. The backend runs any new migrations as it starts.
4. Run step 6 again if the batch handles a new kind of Telegram update.
5. `curl <backend>/health`, and check that every listener is listening again.
6. Tell the testers the new tag and what changed, and point them at the lines in step 12
   that cover it.

To go back to the previous build, use Render's **Rollback** on both services. The
database is not rolled back; additive migrations keep the older code working on it.

### After a release

A release resets `development` to `main` ([branching.md](branching.md), "Release"). Then
deploy the test environment again as above, so that it runs what is on the branch.

The test database may hold a migration that `main` doesn't have yet, from a branch still
in progress. The reset in branching.md merges `migration` back into `development` for
that reason, so the backend still finds every migration the database has run.

### The test database

The test database is kept from batch to batch, and treated like production's:

- It is never wiped and never rolled back. Testers don't set up again for each batch.
- Migrations are additive only, and written on `migration` only
  ([branching.md](branching.md), "Add a migration").
- A migration is never edited or deleted once it has run here. A fix is a new migration.
  Alembic records the old one as applied and would not run the edited version, so the
  test schema would no longer be the one production gets.

## When the batch has passed

The batch has passed when:

- every line in step 12 that its changes touch was done by at least two testers, and
  what failed is written down as an issue;
- no post was lost and none was published twice;
- nothing open is something the client must not see.

Then land each branch that passed on `main` by its own pull request, and leave out the
ones that failed ([branching.md](branching.md), "Land a branch on `main`" and
"Release"). Deploy production with [deployment-production.md](deployment-production.md):
the whole guide the first time, "Releasing a new version" after that. Nothing moves over
from here: production has its own database and its own keys, so testers who become
operators set up again there.

### After the test

When the test environment is no longer needed:

- [ ] Each tester disconnects their listener account in the portal, and ends the
      system's session in Telegram (**Settings → Devices**).
- [ ] Each tester logs out of Daraz's affiliate dashboard in the browser the cookies
      came from, which ends the session the cookies carry.
- [ ] Pause the two cron-job.org jobs.
- [ ] Suspend the test backend and the test portal.
- [ ] Delete the Supabase project: it holds the testers' encrypted cookies and sessions.

## Limits to watch

| Limit | What happens |
|---|---|
| 750 free instance hours per workspace per month | One service awake all month uses 744 hours in a 31-day month. A second free web service in the same workspace uses the same allowance, and when it runs out Render suspends all free web services until the next month. Keep one free web service per workspace. Production's paid service does not count. |
| A tenth of a CPU and 512 MB | With 3 to 5 testers and a few listened channels each it works. A burst is slow, and far slower than production. |
| Render restarts | Any time. The listener reconnects and catches up within the window. |
| cron-job.org outage or disabled job | The backend sleeps after 15 minutes. Posts older than the catch-up window when it wakes are skipped. |
| Supabase free plan | Two free projects per organization: this one and production's. |

## Troubleshooting

[deployment-render.md](deployment-render.md), "Troubleshooting", applies. In addition:

| Symptom | Likely cause |
|---|---|
| Listened posts arrive late or not at all | The cron jobs are disabled or failing, so the backend slept. Enable them again and check their history. |
| A cron job's first run after a deploy or a sleep fails | The backend takes about a minute to start, longer than the 30 s timeout. The next run succeeds. |
| Every free service is suspended | The free hours ran out. They come back at the start of the next month. |
| The production bot stopped getting updates | Its webhook was pointed at this environment. Run step 6 of the production guide again, and use the test bot here. |
| A tester's posts appear twice | Their Telegram account is connected as a listener in two environments. Disconnect one. |
| The backend refuses to start, with `Can't locate revision` in its log | The test database holds a migration the deployed code doesn't have. Merge `migration` into `development`, push and deploy again. If it still fails, the migration was written outside `migration` or deleted from it: find it in the last `test-` tag (`git log <tag> -- backend/migrations/versions`), put it back on `migration`, and merge `migration` into `development` again. |
