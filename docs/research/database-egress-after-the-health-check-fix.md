# Research: database egress still rising after the health check fix

Date: 2026-12-19. Status: the first change is made (see "Decided and done"); the others
wait for new measurements. The byte counts are estimates from reading the code. The
operator then measured the statements in Supabase: the `merchant_connections` selects were
the largest source.

## Question

Commit `57cef9a` took the sealed secrets out of the two queries `GET /health` runs, and it
is released. The Supabase usage page still shows egress rising, from 347 MB to 369.5 MB in
the last hour. What is still sending that much from the database?

## Short answer

The fix is correct, but it closed one of several places where a sealed secret is read. The
most likely source of what is left is link conversion: for every uncached Daraz link it
reads the whole **Merchant connection** row, secret included, one to three times. The other
candidates are the **Draft** row being loaded whole many times per post, and a session
check that is queued again every minute while Daraz does not answer it.

## The numbers

| | Rate |
| --- | --- |
| Before the fix (780 MB a day) | about 32.5 MB an hour |
| Supabase usage page, last hour | about 22.5 MB an hour |
| What `/health` should cost after the fix (estimate) | about 2 MB an hour |

So roughly 20 MB an hour comes from somewhere other than the health check.

How quickly the Supabase usage page updates was not checked. Part of the last hour's figure
could be from before the deploy. `render.yaml` has `autoDeploy: false`, so it is also worth
checking that the running deploy is `5c1fb37`.

## Where the egress comes from

Ranked by estimated size. The secret is the Daraz cookie export, about 19 KB sealed.

| # | Source | Estimate | Depends on |
| --- | --- | --- | --- |
| 1 | Merchant connection read per generated link | 40–80 KB per link | links generated |
| 2 | Draft read whole, many times per post | 50–150 KB per post | posts, channels per post |
| 3 | Session check queued again each minute | 2–3 MB an hour while it lasts | Daraz not answering |
| 4 | `/health`, every few seconds | about 2 MB an hour | number of operators |
| 5 | Job workers idle, `/tick`, listener | about 1 MB an hour | time only |

The portal does no polling: each card loads once when it is shown.

### 1. Merchant connection: the secret rides on every read

Whether a read carries the secret is decided query by query. Only the health check's query
defers it (`connections.py:110`). Every other read loads the whole row:

- `connections._row` (`connections.py:89`) selects the whole row. It serves both
  `view()`, which shows no secret, and `credentials()`, which opens it.
- A draft's conversion calls `credentials()` once when a merchant's run starts
  (`links/conversion.py:296`) and again for every uncached link, inside the pacer turn
  (`links/conversion.py:321`), to have the credentials "as they are now".
- `connections.refresh` (`connections.py:197`) selects the whole row again, locked, each
  time Daraz answers with `Set-Cookie` (`links/daraz.py:176`, `:205`, `:267`).
- The session check job loads the row with `db.get` (`expiry.py:94`) and then calls
  `credentials()`, which reads it a second time (`expiry.py:107`).
- The portal's connection card reads the whole row through `view()`
  (`portal/connections.py:57`).

Per generated link that is one read in the turn, plus one more when Daraz sets a cookie. A
few hundred generated links an hour would account for the whole figure.

### 2. Draft: the whole post is fetched for every question about it

A Draft row carries three JSONB copies of the post (`forwarded_content`,
`processed_content`, `publishable_content`, `models.py:101-108`), plus `album_parts`.

- The `send_preview` job loads the Draft whole five or six times: `links/drafts.py:49` and
  `:59`, `review.py:315`, `links/conversion.py:136`, `review.py:379`, and `:407` when held.
  The job runs again each time it is deferred for a master channel turn
  (`review.py:176-182`).
- The `publish` job loads it at `publishing.py:211`, refreshes it at `:238`, and loads it
  again at `:275` and `:437`.
- `claim_next` (`publishing.py:302-344`) selects the content once for every queued
  **Delivery**, on every claim. With five **Destination channels** that is 5+4+3+2+1 copies
  of the post for one Draft.
- Each album part selects the Draft locked and rewrites all of `album_parts`
  (`drafts.py:157`), so the cost grows with the square of the album's size.

### 3. Session check: an unanswered check is queued again every minute

`check_connection_job` (`expiry.py:83-138`) records nothing when the check raises
`SessionCheckFailed` or an unexpected error (`expiry.py:130-135`). The connection stays
due, so the next tick, a minute later, queues it again (`expiry.py:53-75`). Each run reads
the secret twice, and a third time if Daraz set a cookie. A working check runs only every
45 to 60 minutes.

### 4. Health: Render's probe pays for the system owner's report

After the fix, each call still runs six statements (`health.py:26-58`): `SELECT 1`, every
user ID twice, and every Merchant connection, **Listener connection** and
**Master channel** row without a `WHERE`. Render calls it every few seconds; cron-job.org
calls it every five minutes. The cost is small today and grows with each **Operator**.

### 5. Fixed background

- Four Procrastinate workers each fetch every 5 seconds and send a heartbeat every
  10 seconds (`jobs.py:167-177`, `config.py:51-63`).
- `/tick` runs about eight small statements a minute (`tick.py`).
- The listener runs two small queries a minute per active operator
  (`listener/runtime.py:249-257`). Its Telegram session is read only on a reconnect.

## How to confirm

1. Count the `links converted generated=` lines in the Render logs for the last hour
   (`links/conversion.py:164-172`). Generated links times 40–80 KB shows whether source 1
   explains the figure.
2. Look for `session check got no answer` repeating every minute in the same logs
   (`expiry.py:131`).
3. Check that the running Render deploy is commit `5c1fb37`.
4. In Supabase, compare the statement totals (Query Performance, or `pg_stat_statements`)
   for the `merchant_connections` and `drafts` selects.

## Possible changes

Not designed yet. Each is a candidate for its own issue.

1. **Merchant connection.** The module decides when the secret is read: status reads never
   load it, and "are these still the current credentials" is answered from the small
   columns, so the secret crosses the wire only when it changed.
2. **Draft.** Steps that need only state read state. The publish job reads the content
   once, and the claim reads no content.
3. **Session check.** Remember the last attempt, so an unanswered check is due again after
   a pause, and read the row once per check. Remembering it in the database is an additive
   column and goes through the `migration` branch (`docs/branching.md`).
4. **Health.** Render's probe answers only whether the process is up and the database
   reachable. The operator status report becomes one read of the status columns, kept for
   a short while. `docs/deployment-production.md` points cron-job.org at `/health`, so the
   docs change with this.

The first is the one to start with: it is the same leak the health check fix closed, still
open on the busiest path.

## Decided and done

The first change is made on `fix/health-check-egress`, alone, so that the next measurement
shows what it removed. What was decided:

1. **How a caller learns the secret changed.** It asks the database for `md5(secret)` with
   the status and `connected_at`, about 100 bytes. A refresh rewrites only the secret, so
   no small column says it changed. A counter column would need a migration and gives
   nothing more. A copy trusted without asking would be wrong whenever another process
   wrote: Render runs the old and the new instance side by side during a deploy.
2. **Where the copy is held.** In `backend/app/connections.py`, for the whole process, by
   operator and merchant. Held per conversion run, every draft would still read the
   secret once.
3. **What is held.** The sealed bytes. They are opened on each use, so nothing decrypted
   outlives a call.
4. **`refresh`.** It keeps its row lock and reads only the digest under it. The secret is
   written without being asked back, and the module then holds what it wrote.
5. **Status reads.** `secret` is deferred on the model, and reading it from a row loaded
   without it raises, so a plain `select(MerchantConnection)` is cheap by default. The
   per-query `defer` of the health check fix is gone.
6. **The listener's secrets.** `ListenerConnection` and `ListenerLogin` get the same
   deferral, so one rule covers every sealed secret. They get no held copy: they are small
   and read only on a reconnect.

`backend/tests/test_secret_reads.py` holds the tests. A draft with two uncached links,
where Daraz sets a cookie between them, reads the secret once after a start; the next
draft, a session check, the portal's cards, Test connection and `/health` read none.

The second change, the **Draft** reads, followed on the same branch at the operator's
request, before a new measurement. What it does:

1. **Publishing.** The post is read once per run of the publish job, with the job's first
   look at the draft, and every delivery is sent from that copy. `claim_next` reads the
   deliveries and their channels only. The post cannot change meanwhile: an edit in the
   master channel counts only while the draft waits for a decision.
2. **Steps that need only where the draft stands** load it without the post
   (`drafts.without_content`): the "Converting…" acknowledgement, the button press, the
   summary redraw, the publish job's progress line and its finish. Conversion reads the
   draft's status and operator only.
3. **Processing the links** reads the post as forwarded once, not twice.
4. **Showing for review** still reads the post, which it sends. Taking the row lock again
   after a commit no longer reads it again (`drafts.lock_again`).
5. **An album part** is appended in the database (`album_parts || part`), so the earlier
   parts are not read back as each part arrives.

Unlike the secrets, the post stays loaded by default: most of the less common paths
(skipping a post, a hand edit, releasing held drafts) need it, and a path that reads it
needlessly costs egress, where one that fails to load it would lose a post.

`backend/tests/test_draft_reads.py` holds the tests. For a post with one link published to
two **Destination channels**, the statements that return a post went from 7 to 3 while
previewing and from 7 to 1 while publishing, and each of the old ones returned every copy.
The round-trip budget of `tests/test_round_trips.py` is unchanged.

The third change, the **session check** retry, is on the same branch too. A check that
gets no answer (the merchant is down or answers with an error, or the connection can't be
opened) is asked again only after `connection_check_retry_after_seconds`, 10 minutes by
default, where every tick used to queue it again a minute later. The pause is remembered
in the process, which is the only one that checks, so it needs no column: after a restart
the next tick checks again. An answered check clears it. Since the first change these
checks read no secret, so this one saves calls to the merchant more than egress.

The fourth change, the **health** probe, completes the list on the same branch. `/health`
keeps one address, so neither `render.yaml` nor the cron-job.org monitor changes. Each
call still asks the database `SELECT 1`, which is all Render's probe needs. The report on
the operators' connections and master channels is read at most once in
`health_report_reuse_seconds`, 30 by default, and reused meanwhile; whether a listener is
listening is the process's own knowledge and stays as of now. A database that can't be
reached is reported at once, whatever was read before.

Still to do after release: measure the `merchant_connections` and `drafts` statements
again over an hour, to see what the four changes removed together.
