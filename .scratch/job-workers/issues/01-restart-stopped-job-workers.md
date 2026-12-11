# 01 — Restart a job worker that stops, and retry jobs on database connection errors

**What to build:** A queue's job worker keeps running for the life of the process, whatever stopped it; a job that could not reach the database is retried, not failed.

**Blocked by:** nothing.

**Status:** done

## Why

Seen on the testing deployment, 2026-12-11. During a deploy the old and new process overlapped, and Supabase's session pooler (15 connections) refused new ones (`EMAXCONNSESSION`). Then:

- A worker's LISTEN side task could not connect. Procrastinate (3.12) logs "Side task listener failed … stopping worker" and **stops the worker cleanly**: `run_worker_async` returns, it does not raise. `Jobs._supervise_worker` restarts a worker only when it raises, so it took the return for a shutdown and ended. That queue had no worker until the service restarted: forwards were recorded, previews never ran, and `/tick` re-queued drafts nobody picked up.
- `send_preview` jobs that could not open a connection failed at once: the retry policy retries Telegram's transient errors only. Their drafts stayed converting until `/tick` resumed them (10 minutes stuck).

Present on `main`, so production is exposed on every deploy overlap or database blip.

## Decisions

- [x] **Restart on return:** a worker that returns while the process is running is restarted, with the same backoff as one that crashed (1 s doubling to 60 s), and a warning in the log. Shutdown cancels the worker's task, which still ends it. The backoff starts again from 1 s after a worker that ran a while (a minute).
- [x] **Database connection errors are transient:** `psycopg.OperationalError`, SQLAlchemy's `OperationalError`, `InterfaceError` and pool `TimeoutError`, and procrastinate's `ConnectorException` are retried like a Telegram network error (exponential backoff, the same number of retries), for every task. Other database errors (a constraint, a bug) still fail the job.
- [x] **No config, no schema change.**

## Tests

- [x] A worker that returns on its own is started again; one whose task is cancelled is not.
- [x] The retry policy retries each database connection error and a Telegram 5xx, and fails a `ValueError` and an `IntegrityError`.

## Comments

**2026-12-11 (implemented, branch `fix/01-restart-stopped-job-workers`):**

- **Restart:** `Jobs._supervise_worker` loops until its task is cancelled: a crash logs "crashed; restarting" with the traceback, a clean stop "stopped; restarting" as a warning; both wait `WORKER_RESTART_DELAY_SECONDS` (1 s), doubling to 60 s, from 1 s again after a run of a minute or more.
- **Retry:** `TransientErrorRetry` treats `_DATABASE_UNREACHABLE` (psycopg and SQLAlchemy `OperationalError`/`InterfaceError`, SQLAlchemy's pool `TimeoutError`, procrastinate's `ConnectorException`) as transient, with the same backoff and `MAX_RETRIES` as a Telegram network error. As with a network error, a job that sent to Telegram and then lost the database may send again on retry; jobs record each step once done, so this is limited to the step in flight.
- **Tests:** `tests/test_job_workers.py` (10). Full suite 476 passed; mypy and ruff clean; the campaign burst as before (150 posts in 64.7 s).
- **Recovering the testing deployment:** restart the service once this is deployed, or now: a worker stopped before the fix stays stopped until the process restarts. Drafts left converting are resumed by `/tick` after 10 minutes.
