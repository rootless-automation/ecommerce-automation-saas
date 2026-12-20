"""The Postgres-backed job queue (Procrastinate), run inside the web process."""

import asyncio
import contextlib
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import procrastinate
import psycopg
import psycopg_pool
import sqlalchemy.exc
from procrastinate.app import WorkerOptions
from procrastinate.exceptions import ConnectorException
from procrastinate.jobs import Job
from procrastinate.retry import BaseRetryStrategy, RetryDecision

from app.config import JOB_QUEUE_COUNT, Settings
from app.telegram.client import TelegramError
from app.telegram.rate_limit import MustWait

logger = logging.getLogger(__name__)

tasks = procrastinate.Blueprint()

MAX_RETRIES = 3
# Being told to wait is not a failure, whether by Telegram (a 429) or by our own limits
# (MustWait): it is waited out this often before the job gives up, whatever else went
# wrong meanwhile.
MAX_RATE_LIMIT_RETRIES = 20
# The database could not be reached: the connection failed or dropped (the pooler full,
# say, while an old and a new process overlap in a deploy), or the app's pool had none
# free in time. Like a network error, it may work next time. Other database errors (a
# constraint, a bug) would fail again.
_DATABASE_UNREACHABLE = (
    psycopg.OperationalError,
    psycopg.InterfaceError,
    sqlalchemy.exc.OperationalError,
    sqlalchemy.exc.InterfaceError,
    sqlalchemy.exc.TimeoutError,
    ConnectorException,
)

# A queue's worker that stopped is started again after this, doubling up to a minute
# while it keeps stopping.
WORKER_RESTART_DELAY_SECONDS = 1.0
_WORKER_RESTART_DELAY_MAX_SECONDS = 60.0
# A worker that ran this long before it stopped starts the backoff again from the start.
_WORKER_RAN_A_WHILE_SECONDS = 60.0

# Each queue has a worker of its own, so a job never waits behind another queue's jobs:
# a button is answered while posts convert, and publishing starts while they convert.
CONVERSION_QUEUE = "conversion"
PUBLISHING_QUEUE = "publishing"
# Everything quick: button answers, notes, alerts, edits, checks. Procrastinate's
# default queue, so jobs queued before the queues were split are still run.
REPLIES_QUEUE = "default"
# What comes back for a turn in a master channel: a converted draft to be shown at the
# turn booked for it, and an auto-published draft's post and result line. They wait for
# that turn: among the quick jobs they would hold up a button's answer, and among the
# conversions they would keep drafts from being converted (and auto-published) at all.
RESULTS_QUEUE = "results"
_QUEUE_OF = {
    "send_preview": CONVERSION_QUEUE,
    "flush_album": CONVERSION_QUEUE,
    "auto_result": RESULTS_QUEUE,
    "publish": PUBLISHING_QUEUE,
}
# Which finished jobs are deleted: those that succeeded. Failed ones are kept, to be
# looked at.
_DELETE_FINISHED_JOBS = "successful"


def _draft_lock(draft_id: uuid.UUID) -> dict[str, Any]:
    """Jobs working on one draft run one at a time, whichever queues they are in. One
    scheduled for later (a publish waiting for the rate limits) doesn't hold up the
    others meanwhile."""
    return {"lock": f"draft:{draft_id}", "lock_mode": "mutex"}


class TransientErrorRetry(BaseRetryStrategy):
    """Retry only what may succeed next time: network errors, Telegram 5xx and a
    database that could not be reached, with exponential backoff, and 429 after
    Telegram's `retry_after`, which doesn't count as one of the job's retries. Permanent
    errors (and bugs) fail the job immediately, unless `any_error`, for jobs safe to
    re-run."""

    def __init__(self, *, base_delay_seconds: float, any_error: bool = False) -> None:
        self._base_delay_seconds = base_delay_seconds
        # Retry every error, for jobs that are safe to run again whatever went wrong.
        self._any_error = any_error

    def get_retry_decision(self, *, exception: BaseException, job: Job) -> RetryDecision | None:
        if isinstance(exception, MustWait):
            if job.attempts >= MAX_RATE_LIMIT_RETRIES:
                return None
            return RetryDecision(retry_at=datetime.now(UTC) + timedelta(seconds=exception.seconds))
        if isinstance(exception, TelegramError):
            if not exception.is_transient:
                return None
        elif not isinstance(exception, _DATABASE_UNREACHABLE) and not (
            self._any_error and isinstance(exception, Exception)
        ):
            return None
        retry_after = exception.retry_after if isinstance(exception, TelegramError) else None
        if retry_after is not None:
            if job.attempts >= MAX_RATE_LIMIT_RETRIES:
                return None
            delay = retry_after
        elif job.attempts >= MAX_RETRIES:
            return None
        else:
            delay = self._base_delay_seconds * 2**job.attempts
        return RetryDecision(retry_at=datetime.now(UTC) + timedelta(seconds=delay))


class Jobs:
    """Enqueues jobs and runs the workers that execute them, one per queue.

    `dependencies` is handed to every task through the job context, so tasks use the
    same database and Telegram client as the web side.
    """

    def __init__(self, settings: Settings, dependencies: dict[str, Any]) -> None:
        self._settings = settings
        self._dependencies = dependencies
        # The pool is opened without waiting for a connection, so the service starts
        # (and /health can report the problem) even while the database is unreachable.
        self._pool = psycopg_pool.AsyncConnectionPool(
            settings.libpq_url,
            min_size=1,
            max_size=settings.jobs_pool_size,
            kwargs={"prepare_threshold": None},
            open=False,
            check=psycopg_pool.AsyncConnectionPool.check_connection,
        )
        self._app = procrastinate.App(connector=procrastinate.PsycopgConnector())
        self._app.add_tasks_from(tasks, namespace="")
        # Nearly every job here talks to Telegram, so they share one retry policy. Procrastinate
        # task objects are shared between App instances; each Jobs reapplies its policy.
        delay = settings.jobs_retry_base_delay_seconds
        retry = TransientErrorRetry(base_delay_seconds=delay)
        for name, task in self._app.tasks.items():
            task.retry_strategy = retry
            task.queue = _QUEUE_OF.get(name, REPLIES_QUEUE)
        # Publishing is safe to run again after any error: it never sends twice.
        self._app.tasks["publish"].retry_strategy = TransientErrorRetry(
            base_delay_seconds=delay, any_error=True
        )
        self._worker_tasks: list[asyncio.Task[None]] = []

    async def open(self) -> None:
        await self._pool.open(wait=False)
        await self._app.open_async(pool=self._pool)

    async def close(self) -> None:
        for task in self._worker_tasks:
            task.cancel()
        for task in self._worker_tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._worker_tasks = []
        await self._app.close_async()
        await self._pool.close()

    def start_worker(self) -> None:
        """Run each queue's worker in the background for the lifetime of the process."""
        self._worker_tasks = [
            asyncio.create_task(
                self._supervise_worker(queue, concurrency), name=f"jobs-worker-{queue}"
            )
            for queue, concurrency in self._workers().items()
        ]
        self._worker_tasks.append(
            asyncio.create_task(self._keep_requeueing_stalled(), name="jobs-requeue-stalled")
        )

    async def requeue_stalled(self) -> None:
        """Queue again the jobs left running by a worker that is gone (its process was
        killed). Such a job would otherwise hold its draft's lock for good, and no job
        for that draft could ever run. Every job here is safe to run again.

        A worker counts as gone once it has sent no heartbeat for
        `jobs_stalled_after_seconds`, so the jobs of a process still alive (the old one,
        during a deploy) are left alone."""
        manager = self._app.job_manager
        stalled = await manager.get_stalled_jobs(
            seconds_since_heartbeat=self._settings.jobs_stalled_after_seconds
        )
        for job in stalled:
            try:
                await manager.retry_job(job)
            except Exception:
                # The same job is queued already (its queueing lock is taken): this one
                # only has to let go of the draft.
                await manager.finish_job(job, procrastinate.jobs.Status.FAILED, delete_job=True)
            logger.warning("requeued %s, left running by a worker that is gone", job.task_name)

    async def _keep_requeueing_stalled(self) -> None:
        while True:
            await asyncio.sleep(self._settings.jobs_stalled_after_seconds)
            try:
                await self.requeue_stalled()
            except Exception:
                logger.exception("could not look for stalled jobs")

    async def run_until_idle(self) -> None:
        """Run jobs one at a time, whatever their queue, until none is left, then
        return. Used by tests: their calls then come in a set order."""
        await self._run_worker(wait=False, queues=None, concurrency=1)

    async def run_workers_until_idle(self) -> None:
        """Run jobs as `start_worker` does, each queue with its own worker and
        concurrency, until none is due, then return. Used by tests."""
        while True:
            await asyncio.gather(
                *(
                    self._run_worker(wait=False, queues=[queue], concurrency=concurrency)
                    for queue, concurrency in self._workers().items()
                )
            )
            # A worker may have stopped just before another queued a job for it.
            now = datetime.now(UTC)
            waiting = await self._app.job_manager.list_jobs_async(status="todo")
            if not any(job.scheduled_at is None or job.scheduled_at <= now for job in waiting):
                return

    def _workers(self) -> dict[str, int]:
        """How many jobs of each queue run at once."""
        settings = self._settings
        workers = {
            CONVERSION_QUEUE: settings.jobs_conversion_concurrency,
            PUBLISHING_QUEUE: settings.jobs_publishing_concurrency,
            RESULTS_QUEUE: settings.jobs_results_concurrency,
            REPLIES_QUEUE: settings.jobs_replies_concurrency,
        }
        assert len(workers) == JOB_QUEUE_COUNT
        return workers

    async def defer_send_preview(self, draft_id: uuid.UUID) -> None:
        # The queueing lock keeps a redelivered webhook from queueing a second job
        # while the first one is still waiting.
        with contextlib.suppress(procrastinate.exceptions.AlreadyEnqueued):
            await self._app.configure_task(
                "send_preview", queueing_lock=f"send_preview:{draft_id}", **_draft_lock(draft_id)
            ).defer_async(draft_id=str(draft_id))

    async def defer_send_preview_after_wait(
        self, draft_id: uuid.UUID, wait_seconds: float, *, turn_waits: int
    ) -> None:
        """Show the draft at its booked turn in the master channel, `wait_seconds` from
        now (`turn_waits`: how often it has waited for a turn already). It comes back in
        the queue of what waits for such turns, not among the drafts still to convert."""
        delay = max(wait_seconds - self._settings.turn_return_early_seconds, 0.0)
        with contextlib.suppress(procrastinate.exceptions.AlreadyEnqueued):
            await self._app.configure_task(
                "send_preview",
                queueing_lock=f"send_preview:{draft_id}",
                schedule_in={"seconds": delay},
                queue=RESULTS_QUEUE,
                **_draft_lock(draft_id),
            ).defer_async(draft_id=str(draft_id), turn_waits=turn_waits + 1)

    async def defer_flush_album(self, draft_id: uuid.UUID, *, in_seconds: float) -> None:
        # One waiting flush per album: later parts find it queued already.
        with contextlib.suppress(procrastinate.exceptions.AlreadyEnqueued):
            await self._app.configure_task(
                "flush_album",
                queueing_lock=f"flush_album:{draft_id}",
                **_draft_lock(draft_id),
                schedule_in={"seconds": in_seconds},
            ).defer_async(draft_id=str(draft_id))

    async def defer_publish(
        self, draft_id: uuid.UUID, *, announce: bool = False, in_seconds: float = 0
    ) -> None:
        """`announce`: show "Publishing…" first (on the press, not when resuming)."""
        with contextlib.suppress(procrastinate.exceptions.AlreadyEnqueued):
            await self._app.configure_task(
                "publish",
                queueing_lock=f"publish:{draft_id}",
                **_draft_lock(draft_id),
                schedule_in={"seconds": in_seconds},
            ).defer_async(draft_id=str(draft_id), announce=announce)

    async def defer_answer_button(self, callback_query_id: str, notice: str) -> None:
        await self._app.configure_task("answer_button").defer_async(
            callback_query_id=callback_query_id, notice=notice
        )

    async def defer_auto_result(
        self,
        draft_id: uuid.UUID,
        chat_id: int,
        text: str,
        *,
        content: dict[str, Any] | None = None,
        step: str = "preview",
        turn_taken: bool = False,
    ) -> None:
        """The result of an auto-published draft (with its preview first, given
        `content`). One waiting job per draft and step: queued twice, sent once.
        `turn_taken`: the result line's turn in the chat was taken with its preview's."""
        with contextlib.suppress(procrastinate.exceptions.AlreadyEnqueued):
            await self._app.configure_task(
                "auto_result", queueing_lock=f"auto_result:{draft_id}:{step}"
            ).defer_async(
                draft_id=str(draft_id),
                chat_id=chat_id,
                text=text,
                content=content,
                turn_taken=turn_taken,
            )

    async def defer_redraw_summary(self, draft_id: uuid.UUID) -> None:
        """Show a waiting draft's review summary as it stands now (one waiting redraw
        per draft: several edits in a row redraw once)."""
        with contextlib.suppress(procrastinate.exceptions.AlreadyEnqueued):
            await self._app.configure_task(
                "redraw_summary",
                queueing_lock=f"redraw_summary:{draft_id}",
                **_draft_lock(draft_id),
            ).defer_async(draft_id=str(draft_id))

    async def defer_renote_duplicates(self, user_id: uuid.UUID, fingerprint: str) -> None:
        """Bring the duplicate notes of the operator's waiting drafts with these products
        up to date (app.duplicates). One waiting job per deal: it reads what is true when
        it runs."""
        with contextlib.suppress(procrastinate.exceptions.AlreadyEnqueued):
            await self._app.configure_task(
                "renote_duplicates",
                queueing_lock=f"renote_duplicates:{user_id}:{fingerprint}",
            ).defer_async(user_id=str(user_id), fingerprint=fingerprint)

    async def defer_edit_message(self, chat_id: int, message_id: int, text: str) -> None:
        await self._app.configure_task("edit_message").defer_async(
            chat_id=chat_id, message_id=message_id, text=text
        )

    async def defer_check_connection(self, connection_id: uuid.UUID) -> None:
        """Check a merchant connection's session (one waiting check per connection)."""
        with contextlib.suppress(procrastinate.exceptions.AlreadyEnqueued):
            await self._app.configure_task(
                "check_connection", queueing_lock=f"check_connection:{connection_id}"
            ).defer_async(connection_id=str(connection_id))

    async def defer_expiry_alert(self, connection_id: uuid.UUID) -> None:
        """Alert the operator that their merchant connection expired (one waiting alert
        per connection; the job itself sends at most one per expiry)."""
        with contextlib.suppress(procrastinate.exceptions.AlreadyEnqueued):
            await self._app.configure_task(
                "expiry_alert", queueing_lock=f"expiry_alert:{connection_id}"
            ).defer_async(connection_id=str(connection_id))

    async def defer_listener_expiry_alert(self, user_id: uuid.UUID) -> None:
        """Alert the operator that their listener connection expired (one waiting alert
        per operator; the job itself sends at most one per expiry)."""
        with contextlib.suppress(procrastinate.exceptions.AlreadyEnqueued):
            await self._app.configure_task(
                "listener_expiry_alert", queueing_lock=f"listener_expiry_alert:{user_id}"
            ).defer_async(user_id=str(user_id))

    async def defer_skipped_while_expired_note(
        self, user_id: uuid.UUID, merchant: str, skipped: int
    ) -> None:
        await self._app.configure_task("skipped_while_expired_note").defer_async(
            user_id=str(user_id), merchant=merchant, skipped=skipped
        )

    async def defer_master_channel_alert(self, user_id: uuid.UUID) -> None:
        """Alert the operator that drafts are held for want of a usable master channel
        (one waiting alert per operator; the caller sends one per outage)."""
        with contextlib.suppress(procrastinate.exceptions.AlreadyEnqueued):
            await self._app.configure_task(
                "master_channel_alert", queueing_lock=f"master_channel_alert:{user_id}"
            ).defer_async(user_id=str(user_id))

    async def defer_held_drafts_note(
        self, user_id: uuid.UUID, *, skipped: int, window_minutes: int
    ) -> None:
        await self._app.configure_task("held_drafts_note").defer_async(
            user_id=str(user_id), skipped=skipped, window_minutes=window_minutes
        )

    async def defer_catch_up_note(
        self, user_id: uuid.UUID, *, skipped: int, offline_seconds: int, window_minutes: int
    ) -> None:
        await self._app.configure_task("catch_up_note").defer_async(
            user_id=str(user_id),
            skipped=skipped,
            offline_seconds=offline_seconds,
            window_minutes=window_minutes,
        )

    async def defer_forwards_given_up_note(
        self, user_id: uuid.UUID, *, skipped: int, window_minutes: int
    ) -> None:
        await self._app.configure_task("forwards_given_up_note").defer_async(
            user_id=str(user_id), skipped=skipped, window_minutes=window_minutes
        )

    async def defer_delete_listener_forward(self, pickup_id: uuid.UUID) -> None:
        with contextlib.suppress(procrastinate.exceptions.AlreadyEnqueued):
            await self._app.configure_task(
                "delete_listener_forward",
                queueing_lock=f"delete_listener_forward:{pickup_id}",
            ).defer_async(pickup_id=str(pickup_id))

    async def defer_protected_channel_alert(
        self, user_id: uuid.UUID, channel_id: uuid.UUID
    ) -> None:
        """Alert the operator that a listened channel became protected (one waiting alert
        per channel)."""
        with contextlib.suppress(procrastinate.exceptions.AlreadyEnqueued):
            await self._app.configure_task(
                "protected_channel_alert", queueing_lock=f"protected_channel_alert:{channel_id}"
            ).defer_async(user_id=str(user_id), channel_id=str(channel_id))

    async def defer_copy_skipped_note(
        self, pickup_id: uuid.UUID, *, problem: str, detail: str, attempts: int
    ) -> None:
        """Note in the master channel that a protected channel's post was not copied (one
        per pickup)."""
        with contextlib.suppress(procrastinate.exceptions.AlreadyEnqueued):
            await self._app.configure_task(
                "copy_skipped_note", queueing_lock=f"copy_skipped_note:{pickup_id}"
            ).defer_async(
                pickup_id=str(pickup_id), problem=problem, detail=detail, attempts=attempts
            )

    async def defer_access_request_alert(self, telegram_user_id: int) -> None:
        """Tell the system owner about an access request (one waiting alert per ID)."""
        with contextlib.suppress(procrastinate.exceptions.AlreadyEnqueued):
            await self._app.configure_task(
                "access_request_alert", queueing_lock=f"access_request_alert:{telegram_user_id}"
            ).defer_async(telegram_user_id=telegram_user_id)

    async def _supervise_worker(self, queue: str, concurrency: int) -> None:
        """Keep a queue's worker running for the life of the process, restarting it with
        backoff whether it crashed or stopped. Procrastinate stops a worker cleanly, with
        no error, when a side task fails: its LISTEN connection could not be opened, say.
        Only cancelling this task (`close`) ends it."""
        delay = WORKER_RESTART_DELAY_SECONDS
        while True:
            started = asyncio.get_running_loop().time()
            try:
                await self._run_worker(wait=True, queues=[queue], concurrency=concurrency)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("job worker for the %s queue crashed; restarting", queue)
            else:
                logger.warning("job worker for the %s queue stopped; restarting", queue)
            if asyncio.get_running_loop().time() - started >= _WORKER_RAN_A_WHILE_SECONDS:
                delay = WORKER_RESTART_DELAY_SECONDS
            await asyncio.sleep(delay)
            delay = min(delay * 2, _WORKER_RESTART_DELAY_MAX_SECONDS)

    async def _run_worker(self, *, wait: bool, queues: list[str] | None, concurrency: int) -> None:
        """`queues`: None for every queue."""
        options: WorkerOptions = {
            "concurrency": concurrency,
            "delete_jobs": _DELETE_FINISHED_JOBS,
            "wait": wait,
            "install_signal_handlers": False,
            "listen_notify": self._settings.jobs_listen_notify,
            "fetch_job_polling_interval": self._settings.jobs_polling_interval_seconds,
            "abort_job_polling_interval": self._settings.jobs_polling_interval_seconds,
            "additional_context": self._dependencies,
        }
        if queues is not None:
            options["queues"] = queues
        await self._app.run_worker_async(**options)
