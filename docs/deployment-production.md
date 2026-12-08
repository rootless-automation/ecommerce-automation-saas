# Deploying production (paid plan, never sleeps)

The environment the client's operators use. The backend runs on a paid Render plan that
never sleeps, so the listener keeps its Telegram connections open
([ADR-0002](adr/0002-render-free-tier-hosting.md), Phase 2 note;
[ADR-0005](adr/0005-listener-connection-forwards-to-the-bot.md)). For a free environment
to develop and test on, see [deployment-testing.md](deployment-testing.md).

The steps themselves are in [deployment-render.md](deployment-render.md). This page says
what to do differently at each one. Prices and plan names come from
[research/keep-awake-with-cron-job-org.md](research/keep-awake-with-cron-job-org.md),
which read Render's pages on 2026-12-06; check them again before paying.

The plan for the release now due, the campaign-burst code and the move to Singapore, is
at the end: [This release](#this-release-the-campaign-burst-code-and-the-move-to-singapore).

## What differs from the free setup

| | Production |
|---|---|
| Backend plan | The 1 CPU, 2 GB web service, $25 a month (decided on 2026-12-08, for more jobs at once in a campaign burst). The cheapest paid one, `0.5c-512mb` at $7 a month, also never sleeps. Either needs a payment method on the Render workspace. |
| Instances | Exactly one. No autoscaling and no manual scaling: see "One instance only" under "Things to know". |
| Sleeping | None, so no keep-awake ping. The 6-hourly `/tick` job stays for timed work. |
| Portal | A Render static site, as in the guide. |
| Database | Supabase, as in the guide. The free plan works. A free project pauses after a long period without activity; resume it in the Supabase dashboard. |
| Catch-up window | The default, 30 minutes, covers deploys and restarts. |

## The steps, and what differs

Follow [deployment-render.md](deployment-render.md) from step 1 to step 9 with these
differences.

| Step | Difference |
|---|---|
| Before you start | Add a payment method to the Render workspace. |
| 2. Secrets | Generate new ones for production and keep them in a password manager. Never reuse a test or local `CREDENTIALS_MASTER_KEY`. |
| 3. Backend | After the Blueprint is applied, put the service on the paid plan: see "Putting the backend on the paid plan" below. |
| 3.5 and 9 | Ignore the notes about the first request after a sleep being slow: the service doesn't sleep. |
| 5 and 6 | Use the production bot, and never run the local tunnel with its token: `docker compose --profile tunnel up` points the bot's webhook at your machine and production stops getting updates. |
| 8. Tick | The 6-hourly `/tick` job only. No keep-awake job. |
| 9. Live check | Replace the "wait until the backend sleeps" check with the ones under "Check that it never sleeps". |

### Putting the backend on the paid plan

`render.yaml` still says `plan: free`; changing it is sprint 2 ticket 01
(`.scratch/sprint-2/issues/01-always-on-hosting.md`).

- **Once ticket 01 has landed**, the Blueprint creates the service on the paid plan and
  there is nothing more to do.
- **Until then**, change the backend's instance type in the Render dashboard and set **Auto Sync** to **No** on the Blueprint's **Settings** page.
  Without that, the next push to `main` syncs the Blueprint and puts the service back on
  the free plan: Render's docs say that when dashboard changes "conflict with
  Blueprint-defined configuration, the next Blueprint sync overwrites them".

## Check that it never sleeps

- [ ] Leave the backend without traffic for an hour, then `curl <backend>/health`: it
      answers at once (ticket 01's acceptance check).
- [ ] In that answer, each connected operator under `listeners` has `"listening": true`.
- [ ] Post in a listened channel: the draft appears in the operator's master channel.
- [ ] The Render dashboard shows the paid instance type on the backend.

## Releasing

Auto-deploy is off on both services. A release is tagged on `main` and deployed by hand:
[branching.md](branching.md), "Release", and [deployment-render.md](deployment-render.md),
"Routine deploys". After a deploy:

- Run `set-webhook` again if the release handles a new kind of Telegram update (step 6).
- Check `/health`, and that each listener is listening again.

Roll back by redeploying the previous tag. The database is not rolled back.

## Things to know

- **Deploys and the listener.** Render keeps the old instance running for a short time
  after the new one is live, so two processes may hold the same listener session at once.
  Whether Telegram then ends that session, which would show as an expired listener
  connection in the portal, has not been checked (open question 5 in the research note).
  After each deploy, look at the portal's Listener card or `/health`.
- **Monitoring.** Nothing watches production today. A cron-job.org job calling
  `GET <backend>/health` every 5 minutes, with failure notifications on and "save
  responses" off, would report an outage by email. It is optional here, since the service
  doesn't need waking.
- **Secrets.** "Changing secrets" in [deployment-render.md](deployment-render.md) says
  what to do after changing each one. Changing `CREDENTIALS_MASTER_KEY` makes every
  operator paste their Daraz cookies again and reconnect their listener.
- **One instance only.** The backend is built to run as one process. A second instance
  would open each operator's listener session a second time (`app/listener/runtime.py`:
  "Only one process may run the listener"), let twice Telegram's limit through to a
  channel and halve the gap between Daraz calls (both are counted in memory, per
  process), and ask for more database connections than the pooler has. Keep the instance
  count at 1 and autoscaling off. To do more at once, raise the job concurrencies on the
  one instance ([deployment-render.md](deployment-render.md), "Job queues and database
  connections").
- **Going back to free.** The plan can be changed back at any time; listening then needs
  the keep-awake ping from [deployment-testing.md](deployment-testing.md) and loses its
  reliability.

## This release: the campaign-burst code and the move to Singapore

A one-off plan, written on 2026-12-08 from the repo alone: Render, Supabase and the
commit production runs were not looked at. Once the move is done, cut this section down
to what stays true and bring the rest of this page in line with it (the region, the plan,
the tick interval).

Production today is the backend on Render's free instance in Oregon and the database in
Tokyo. This deployment is two changes: releasing the burst code, and moving both to
Singapore on a paid instance
([ticket 09](../.scratch/campaign-burst/issues/09-move-backend-and-database-to-singapore.md)).
Do them as two separate steps a day apart, so that a problem can be traced to one of
them.

### Decide first

1. **What ships.** Tickets 02, 03, 04, 05, 08, 11 (automated part) and 12 are on `main`.
   Tickets 06, 07 (Daraz pacing) and 10 (backlog notice) are not built. Suggested: ship
   without them. None of the landed work depends on them, and the fixed Daraz gap stays
   as it is.
2. **When.** Ticket 09 says a quiet hour, not during a campaign. If the operators expect
   a 12.12 campaign, the move must be finished and watched for a day before it, or wait
   until after.
3. **Tick interval.** The spec says every minute after the move; the deployment guides
   still say every 6 hours. Re-queuing stuck drafts and resuming publishes happen on
   `/tick`, so "within minutes" needs the one-minute tick.

4. **Instance.** Decided on 2026-12-08: the 1 CPU, 2 GB instance at $25 a month, one
   instance, no autoscaling ("One instance only" above).

### Phase 1: Prepare (no production impact)

- [ ] Open the ticket 09 pull request from `chore/09-singapore-paid-hosting`:
  - `render.yaml`: `region: singapore`, the $25 plan and one instance, with no
    autoscaling block.
  - Both deployment guides: the move runbook.
  - ADR-0002: the dated consequence.
  - [deployment-testing.md](deployment-testing.md) tells its Blueprint to keep
    `plan: free`, so it needs a line on how the test service stays free.
- [ ] Run the checks on `main` after it lands, from `backend/`:

  ```sh
  docker compose run --rm backend alembic heads   # expect exactly one line
  docker compose run --rm backend pytest
  docker compose run --rm backend pytest -m burst -s
  docker compose run --rm portal npm run build
  ```

- [ ] Try the build locally with `compose.prod.yml`, which runs what Render runs.
- [ ] Run the burst test once more with the raised pools and concurrencies from Phase 3
      set in `backend/.env`, against a local Postgres. It shows whether they hold
      together, not how fast production will be.
- [ ] Tag what production runs now. The repo has no tags, so there is no named rollback
      target. Read the deployed commit in Render and tag it, for example
      `release-2026-12-05`.
- [ ] Do the live burst on the testing deployment (ticket 11's open box). Write down the
      times and any 429 or FloodWait.
- [ ] Measure the baseline on production: the 20 `select 1` round trips from ticket 09,
      and whatever ticket 01 still lacks.

### Phase 2: Release the code to current production

- [ ] Tag `main` and push the tag:

  ```sh
  git switch main && git pull
  git tag release-2026-12-09 && git push origin release-2026-12-09
  ```

- [ ] Check that Blueprint Auto Sync is off, then deploy the backend and the portal by
      hand (**Manual Deploy → Deploy latest commit**).
- [ ] `curl <backend>/health`: status ok, database ok, every listener
      `"listening": true`.
- [ ] Smoke test:
  - Forward a post: the draft appears in the master channel.
  - Press Publish now: it reaches a destination channel.
  - Post in a listened channel: it is picked up.
- [ ] Watch the logs for an hour for pool timeouts. The new code holds 14 of the
      pooler's 15 connections, and the old and the new process overlap during a deploy.

Rollback: redeploy the tag made in Phase 1. This batch has no new migrations, so the
older code runs on the same schema.

`set-webhook` is not needed here: the kinds of update are unchanged.

### Phase 3: Move to Singapore (planned outage, quiet hour)

#### Before the outage

- [ ] Add a payment method to the Render workspace.
- [ ] Create the Supabase project in ap-southeast-1 (Singapore) and run
      `check-listen-notify` against its session pooler URL
      ([deployment-render.md](deployment-render.md), step 1.4).
- [ ] Set the pooler's pool size to 40 (Supabase → **Database settings** → **Connection
      pooling**), if the free plan allows it; if not, keep 15 and the default settings.
- [ ] Create the new Render service in Singapore on the 1 CPU, 2 GB instance ($25 a
      month), with one instance and autoscaling off, pointed at the new, empty
      database. Check `/health`, then suspend it.
- [ ] With the pool size at 40, set these on the new service. They are starting values,
      not measured ones: the service holds 35 of the 40 connections, and the four
      concurrencies together (21) stay below the app's pool (25).

      | Variable | Default | Start with |
      |---|---|---|
      | `DATABASE_CONNECTION_LIMIT` | 15 | 40 |
      | `DATABASE_POOL_SIZE` | 5 | 20 |
      | `DATABASE_MAX_OVERFLOW` | 2 | 5 |
      | `JOBS_POOL_SIZE` | 3 | 6 |
      | `JOBS_CONVERSION_CONCURRENCY` | 2 | 6 |
      | `JOBS_PUBLISHING_CONCURRENCY` | 3 | 8 |
      | `JOBS_REPLIES_CONCURRENCY` | 2 | 4 |
      | `JOBS_RESULTS_CONCURRENCY` | 2 | 3 |

- [ ] Copy the rest of the environment from the old service. `CREDENTIALS_MASTER_KEY` must be
      identical, or every operator has to paste their Daraz cookies again and reconnect
      their listener.
- [ ] Rehearse the dump and restore once, at database level only, to time it. Empty the
      new database afterwards.
- [ ] Tell the operators the window.

#### Cutover

Keep it under 30 minutes, the catch-up window: posts older than that when the listener
reconnects are not picked up.

1. Suspend the old service, so nothing writes and no listener session is open in two
   places.
2. Dump the old database and restore it into the new one.
3. Resume the new service. It runs the migrations and starts.
4. Run `set-webhook` with the new URL and the new service's `TELEGRAM_WEBHOOK_SECRET`
   ([deployment-render.md](deployment-render.md), step 6).
5. Point the portal's `/api/*` rewrite at the new backend. The portal's host does not
   change, so @BotFather's login domain stays.
6. Point cron-job.org at the new URL and set it to every minute.

#### Check

- [ ] A forwarded post becomes a draft.
- [ ] The listener reconnects and catches up.
- [ ] A Daraz connection still tests fine.
- [ ] Publish now reaches a destination channel.
- [ ] The portal login survives a reload.
- [ ] The 20 round trips, measured again. Write the median in ticket 09.

#### Rollback

Suspend the new service, resume the old one, and point the webhook, the rewrite and the
cron back. Anything written to the new database in between is lost, so decide within the
first few minutes.

### Phase 4: Afterwards

- [ ] Add a cron-job.org job calling `GET <backend>/health` every 5 minutes, with
      failure notifications on. Nothing watches production today.
- [ ] After the first busy hour, read Render's CPU and memory graphs and the logs. If
      CPU has room and drafts still wait, raise the concurrencies and the pools together.
      More workers do not pass the two limits that stay: 20 messages a minute per
      channel, and the gap between Daraz calls.
- [ ] Reset `development` to `main` and delete the landed local branches
      ([branching.md](branching.md), "Release", step 5).
- [ ] After a week, delete the old Render service and the Tokyo project.
- [ ] Tick ticket 09 and sprint 2 ticket 01, and write the measured figures into
      tickets 01, 09 and 11.

### What most likely goes wrong

- **Two processes on one listener session.** Never run the old and the new backend
  against real data at once: Telegram may end the session.
- **Restoring into a database the new service has already migrated.** The restore then
  conflicts, which is why the new database is emptied before the cutover.
- **A Blueprint sync.** With Auto Sync on and `render.yaml` unmerged, a push to `main`
  puts the service back on the free plan.
