# Sequence: background jobs and the tick

There is no separate worker or scheduler. Jobs are stored in PostgreSQL (Procrastinate) and run by workers inside the web process, one per queue. Timed work is triggered from outside: a cron calls `POST /tick`, because the service was designed for a host that sleeps when idle (ADR-0002). Startup repeats the parts of the tick that must not wait.

## Startup

```mermaid
sequenceDiagram
    autonumber
    participant App as Web process (lifespan)
    participant DB as PostgreSQL
    participant Jobs as Job workers (Procrastinate)
    participant L as Listener runtime
    participant MT as Telegram (MTProto)

    App->>App: Build the Vault (a malformed master key stops the start)
    App->>Jobs: open the job queue's connection pool
    App->>DB: Find jobs left running by a worker with no heartbeat (requeue_stalled)
    App->>Jobs: Queue each again
    App->>DB: SELECT drafts WHERE status publishing
    App->>Jobs: defer publish for each (resume_interrupted)
    opt jobs_run_worker
        App->>Jobs: start_worker: one supervised worker per queue, restarted with backoff
        Note over Jobs: A background task repeats requeue_stalled every jobs_stalled_after_seconds
    end
    App->>L: start
    L->>DB: SELECT listener_connections WHERE status active
    loop Each active connection
        L->>MT: connect and listen (one supervised task per operator)
    end
    Note over App: A database that is unreachable at start is logged, and the service still starts
```

## Tick

```mermaid
sequenceDiagram
    autonumber
    participant Cron as External cron
    participant API as Backend (POST /tick)
    participant DB as PostgreSQL
    participant Jobs as Job queue
    participant TG as Telegram Bot API

    Cron->>API: POST /tick with X-Tick-Secret
    alt Secret not set, missing or wrong
        API-->>Cron: 401 Invalid tick secret
    else Secret matches
        API->>DB: Find jobs left running by a worker that is gone
        API->>Jobs: Queue each again
        API->>DB: SELECT drafts WHERE status publishing
        API->>Jobs: defer publish for each
        API->>DB: UPDATE drafts SET updated_at WHERE converting and untouched for 10 minutes RETURNING id
        API->>Jobs: defer send_preview for each
        API->>DB: SELECT merchant_connections: active with no proof of working since the cutoff
        API->>Jobs: defer check_connection for each, except those whose last check got no answer in the last 10 minutes
        API->>DB: SELECT merchant_connections: expired and not alerted
        API->>Jobs: defer expiry_alert for each
        API->>DB: SELECT listener_connections: expired and not alerted
        API->>Jobs: defer listener_expiry_alert for each
        API->>DB: SELECT master_channels that have held drafts
        loop Each
            opt Its status is not ok
                API->>TG: getChat, getChatMember (may the bot post again?)
                API->>DB: UPDATE master_channels SET status
            end
            opt Status ok
                API->>DB: Release the held drafts
                API->>Jobs: defer send_preview for each
            end
        end
        API->>DB: DELETE auto_publish_events older than the limit window
        API->>DB: DELETE remembered_posts decided over a week ago, and waiting ones that old whose draft is gone
        API->>DB: DELETE listener_pickups older than the keep period
        API-->>Cron: 200 ok
    end
```

## Session check and expiry alerts

```mermaid
sequenceDiagram
    autonumber
    participant Jobs as Job worker
    participant DB as PostgreSQL
    participant Vault as Vault
    participant Merchant as Merchant (Daraz or Cartup)
    participant TG as Telegram Bot API
    actor Op as Operator

    Note over Jobs,Merchant: check_connection
    Jobs->>DB: SELECT merchant_connections (must still be active)
    Jobs->>Vault: open(secret)
    Jobs->>Merchant: Session check (Daraz: a dashboard request with the cookies. Cartup: the account behind the API key), paced
    alt The credentials work
        Jobs->>DB: UPDATE merchant_connections SET last_checked_at
        opt Daraz set new cookies with its answer
            Jobs->>DB: UPDATE merchant_connections SET secret (re-sealed)
        end
    else The merchant refuses them
        Jobs->>DB: UPDATE merchant_connections SET status expired, expired_at, last_error
        Jobs->>DB: INSERT connection_expiries
        Jobs->>Jobs: defer expiry_alert
    else No clear answer
        Note over Jobs: Logged, and remembered in the process: the tick asks again only after 10 minutes
    end

    Note over Jobs,Op: expiry_alert and listener_expiry_alert
    Jobs->>DB: SELECT the connection FOR UPDATE (must be expired and not alerted)
    Jobs->>DB: SELECT login_identities (the operator's Telegram user ID is their chat ID)
    Jobs->>TG: sendMessage (what expired, and what to do)
    TG-->>Op: One alert per expiry
    Jobs->>DB: UPDATE the connection SET alerted_at
```

## Job types and queues

Each queue has its own worker, so a job never waits behind another queue's jobs. The concurrency is the default of the setting named.

| Queue | Concurrency | Job types |
| --- | --- | --- |
| `conversion` | 2 (`JOBS_CONVERSION_CONCURRENCY`) | `send_preview`, `flush_album` |
| `publishing` | 3 (`JOBS_PUBLISHING_CONCURRENCY`) | `publish` |
| `results` | 2 (`JOBS_RESULTS_CONCURRENCY`) | `auto_result`, and a `send_preview` that comes back for its booked turn in the master channel |
| `default` | 2 (`JOBS_REPLIES_CONCURRENCY`) | `answer_button`, `edit_message`, `redraw_summary`, `renote_duplicates`, `check_connection`, `expiry_alert`, `listener_expiry_alert`, `skipped_while_expired_note`, `master_channel_alert`, `held_drafts_note`, `catch_up_note`, `forwards_given_up_note`, `delete_listener_forward`, `protected_channel_alert`, `copy_skipped_note`, `access_request_alert` |

## Notes

- Source: `backend/app/main.py`, `backend/app/tick.py`, `backend/app/jobs.py`, `backend/app/expiry.py`, `backend/app/listener/expiry.py`, `backend/app/publishing.py`, `backend/app/review.py`, `backend/app/master_channel.py`, `backend/app/duplicates.py`, `backend/app/listener/pickups.py`, `backend/app/config.py`, `docs/deployment-render.md`, `docs/deployment-production.md`.
- Twenty job types are registered in the code, the ones in the table above.
- Retry policy shared by the jobs: transient Telegram errors (network, 5xx) and an unreachable database retry with exponential backoff, at most 3 times; permanent errors fail at once. Being told to wait, by Telegram (a 429 with `retry_after`) or by the system's own send limits (`MustWait`), is not a failure and is waited out up to 20 times. `publish` retries every error, because it never sends twice.
- Most jobs are deferred with a queueing lock (per draft, connection, operator, channel or pickup), so a redelivered webhook or a second tick does not queue a duplicate. Jobs for one draft also share a lock, so they run one at a time.
- A job left running by a process that was killed would hold its draft's lock for good. `requeue_stalled` finds jobs whose worker has sent no heartbeat for `jobs_stalled_after_seconds` (30 by default) and queues them again: at startup, on every tick, and on a timer while the workers run.
- The alert is sent and then recorded, under a row lock: two alert jobs for one expiry send once, and a crash between the two steps sends it again.
- The interval of the tick is not in the code. The production and testing guides schedule it every minute on cron-job.org, with a second job calling `GET /health` every 5 minutes as a monitor; `docs/deployment-render.md` still describes an hourly tick. A session check is due when a connection has had no proof of working for 45 minutes, so each is checked about hourly.
