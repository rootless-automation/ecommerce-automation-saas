"""Job workers keep running (`.scratch/job-workers/` ticket 01): a queue's worker that
stops is started again, and a job that could not reach the database is retried."""

import asyncio
from typing import Any

import psycopg
import pytest
import sqlalchemy.exc
from fastapi import FastAPI
from procrastinate.exceptions import ConnectorException
from procrastinate.jobs import Job

from app import jobs as jobs_module
from app.jobs import TransientErrorRetry
from app.telegram.client import TelegramError
from tests.test_job_queues import happens


async def test_a_worker_that_stops_on_its_own_is_started_again(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    jobs = app.state.jobs
    monkeypatch.setattr(jobs_module, "WORKER_RESTART_DELAY_SECONDS", 0.01)
    runs: dict[str, int] = {}
    forever = asyncio.Event()

    async def run_worker(*, wait: bool, queues: list[str] | None, concurrency: int) -> None:
        assert queues is not None
        [queue] = queues
        runs[queue] = runs.get(queue, 0) + 1
        if runs[queue] == 1:
            # As procrastinate does when a side task (its LISTEN) fails: it stops, cleanly.
            return
        await forever.wait()

    monkeypatch.setattr(jobs, "_run_worker", run_worker)
    jobs.start_worker()

    assert await happens(lambda: len(runs) == 4 and all(n == 2 for n in runs.values()))
    await asyncio.sleep(0.05)
    assert all(n == 2 for n in runs.values())


async def test_a_cancelled_worker_is_not_started_again(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    jobs = app.state.jobs
    monkeypatch.setattr(jobs_module, "WORKER_RESTART_DELAY_SECONDS", 0.01)
    runs: list[str] = []
    forever = asyncio.Event()

    async def run_worker(*, wait: bool, queues: list[str] | None, concurrency: int) -> None:
        assert queues is not None
        runs.extend(queues)
        await forever.wait()

    monkeypatch.setattr(jobs, "_run_worker", run_worker)
    jobs.start_worker()
    assert await happens(lambda: len(runs) == 4)

    await jobs.close()
    await asyncio.sleep(0.05)

    assert len(runs) == 4


def _job(attempts: int = 0) -> Job:
    return Job(
        id=1,
        queue="conversion",
        lock=None,
        queueing_lock=None,
        task_name="send_preview",
        attempts=attempts,
    )


def _wrapped(error: Exception, kind: type[sqlalchemy.exc.DBAPIError]) -> Exception:
    """A database error as SQLAlchemy raises it, around the driver's."""
    return kind("SELECT 1", {}, error)


CONNECTION_FAILED = psycopg.OperationalError(
    "connection failed: FATAL: (EMAXCONNSESSION) max clients reached in session mode"
)


@pytest.mark.parametrize(
    "error",
    [
        CONNECTION_FAILED,
        _wrapped(CONNECTION_FAILED, sqlalchemy.exc.OperationalError),
        _wrapped(psycopg.InterfaceError("connection is closed"), sqlalchemy.exc.InterfaceError),
        sqlalchemy.exc.TimeoutError("QueuePool limit of size 5 overflow 2 reached"),
        ConnectorException("Database error."),
        TelegramError("sendMessage", 502, "Bad Gateway"),
    ],
    ids=["psycopg", "sqlalchemy", "interface", "pool timeout", "procrastinate", "telegram"],
)
def test_a_job_that_could_not_reach_the_database_is_retried(error: Exception) -> None:
    policy = TransientErrorRetry(base_delay_seconds=2.0)

    assert policy.get_retry_decision(exception=error, job=_job()) is not None
    # As many times as any transient error.
    assert policy.get_retry_decision(exception=error, job=_job(jobs_module.MAX_RETRIES)) is None


@pytest.mark.parametrize(
    "error",
    [
        ValueError("a bug"),
        _wrapped(psycopg.errors.UniqueViolation("duplicate key"), sqlalchemy.exc.IntegrityError),
    ],
    ids=["bug", "constraint"],
)
def test_other_errors_still_fail_the_job(error: Any) -> None:
    policy = TransientErrorRetry(base_delay_seconds=2.0)

    assert policy.get_retry_decision(exception=error, job=_job()) is None
