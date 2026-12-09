# Sequence: background jobs and the tick

There is no separate worker or scheduler. Jobs are stored in PostgreSQL (Procrastinate) and run by a worker inside the web process. Timed work is triggered from outside: a cron calls `POST /tick`, because the free host sleeps when idle (ADR-0002). Startup repeats the one part of the tick that must not wait.

## Startup

```mermaid
sequenceDiagram
    autonumber
    participant App as Web process (lifespan)
    participant DB as PostgreSQL
    participant Jobs as Job worker (Procrastinate)
    participant L as Listener runtime
    participant MT as Telegram (MTProto)

    App->>App: Build the Vault (a malformed master key stops the start)
    App->>Jobs: open the job queue's connection pool
    App->>DB: SELECT drafts WHERE status publishing
    App->>Jobs: defer publish for each (resume_interrupted)
    opt jobs_run_worker
        App->>Jobs: start_worker (supervised, restarted with backoff)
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
    participant Jobs as Job worker
    participant Vault as Vault
    participant Daraz as Daraz affiliate dashboard
    participant TG as Telegram Bot API
    actor Op as Operator

    Cron->>API: POST /tick with X-Tick-Secret
    alt Secret not set, missing or wrong
        API-->>Cron: 401 Invalid tick secret
    else Secret matches
        API->>DB: SELECT drafts WHERE status publishing
        API->>Jobs: defer publish for each
        API->>DB: SELECT merchant_connections: active with no proof of working since the cutoff
        API->>Jobs: defer check_connection for each
        API->>DB: SELECT merchant_connections: expired and not alerted
        API->>Jobs: defer expiry_alert for each
        API->>DB: SELECT listener_connections: expired and not alerted
        API->>Jobs: defer listener_expiry_alert for each
        API->>DB: DELETE auto_publish_events older than the limit window
        API->>DB: DELETE remembered_posts older than a week
        API->>DB: DELETE listener_pickups older than the keep period
        API-->>Cron: 200 ok
    end

    Note over Jobs,Daraz: check_connection
    Jobs->>DB: SELECT merchant_connections (must still be active)
    Jobs->>Vault: open(secret)
    Jobs->>Daraz: GET session check (operator's cookies), paced
    alt Session works
        Jobs->>DB: UPDATE merchant_connections SET last_checked_at
    else Daraz asks to log in
        Jobs->>DB: UPDATE merchant_connections SET status expired, expired_at, last_error
        Jobs->>DB: INSERT connection_expiries
        Jobs->>Jobs: defer expiry_alert
    else No clear answer
        Note over Jobs: Logged. Not retried: the next tick checks again.
    end

    Note over Jobs,Op: expiry_alert and listener_expiry_alert
    Jobs->>DB: SELECT the connection FOR UPDATE (must be expired and not alerted)
    Jobs->>DB: SELECT login_identities (the operator's Telegram user ID is their chat ID)
    Jobs->>TG: sendMessage (what expired, and what to do)
    TG-->>Op: One alert per expiry
    Jobs->>DB: UPDATE the connection SET alerted_at
```

## Notes

- Source: `backend/app/main.py`, `backend/app/tick.py`, `backend/app/jobs.py`, `backend/app/expiry.py`, `backend/app/listener/expiry.py`, `backend/app/publishing.py`, `docs/deployment-render.md`.
- Job types registered in the code: `send_preview`, `flush_album`, `publish`, `auto_result`, `answer_button`, `edit_message`, `check_connection`, `expiry_alert`, `listener_expiry_alert`, `skipped_while_expired_note`, `catch_up_note`, `delete_listener_forward`, `access_request_alert`, `master_channel_alert`, `held_drafts_note`, `redraw_summary`.
- Retry policy shared by the jobs: transient Telegram errors (network, 5xx, and 429 after Telegram's `retry_after`) retry with exponential backoff, at most 3 times; permanent errors fail at once. `publish` retries every error, because it never sends twice.
- Most jobs are deferred with a queueing lock (per draft, connection or operator), so a redelivered webhook or a second tick does not queue a duplicate.
- The alert is sent and then recorded, under a row lock: two alert jobs for one expiry send once, and a crash between the two steps sends it again.
- The deployment guides schedule the tick every hour on the free setup and every minute in production; the interval itself is not in the code.
