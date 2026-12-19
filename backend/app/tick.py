"""POST /tick: timed work, triggered by an external cron with a shared secret, because
the free host sleeps when idle (ADR-0002)."""

import hmac
from datetime import timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Header, HTTPException, Request

from app import duplicates, expiry, master_channel, publishing, publishing_settings, review
from app.config import Settings
from app.listener import expiry as listener_expiry
from app.listener import pickups

router = APIRouter()


@router.post("/tick")
async def tick(
    request: Request, secret: Annotated[str | None, Header(alias="X-Tick-Secret")] = None
) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    expected = settings.tick_secret
    if not expected or secret is None or not hmac.compare_digest(secret, expected):
        raise HTTPException(status_code=401, detail="Invalid tick secret")
    sessionmaker, jobs = request.app.state.sessionmaker, request.app.state.jobs
    await jobs.requeue_stalled()
    await publishing.resume_interrupted(sessionmaker, jobs)
    await review.resume_converting(
        sessionmaker,
        jobs,
        stuck_after=timedelta(seconds=settings.converting_stuck_after_seconds),
    )
    await expiry.queue_due(
        sessionmaker,
        jobs,
        check_due_after=timedelta(seconds=settings.connection_check_due_after_seconds),
        retry_after=timedelta(seconds=settings.connection_check_retry_after_seconds),
    )
    await listener_expiry.queue_unalerted(sessionmaker, jobs)
    await master_channel.recheck_held(sessionmaker, request.app.state.telegram, jobs)
    await publishing_settings.prune_auto_publish_events(
        sessionmaker, window=timedelta(seconds=settings.auto_publish_limit_window_seconds)
    )
    await duplicates.prune(
        sessionmaker, keep=timedelta(seconds=settings.duplicate_memory_keep_seconds)
    )
    await pickups.prune(sessionmaker, keep=timedelta(seconds=settings.listener_pickup_keep_seconds))
    return {"ok": True}
