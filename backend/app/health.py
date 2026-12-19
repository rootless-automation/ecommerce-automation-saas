"""GET /health: whether the database is reachable, and each operator's merchant and
listener connections and master channel (so the system owner sees when an operator's
Daraz connection or listener account has expired, an active listener isn't connected to
Telegram, or the bot can't post in a master channel).

It serves two callers. The host asks every few seconds whether the process is up: for
that, each call asks the database one `SELECT 1`. The report about the operators is for
people and for the monitor that calls every few minutes: it is read from the database at
most once in `health_report_reuse_seconds` and reused meanwhile
(docs/research/database-egress-after-the-health-check-fix.md)."""

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import connections, master_channel
from app.config import Settings
from app.links.merchants import enabled_adapters
from app.listener import connection as listener

logger = logging.getLogger(__name__)

router = APIRouter()


@dataclass(frozen=True)
class _Report:
    """What the database says about the operators, and when it was read
    (time.monotonic())."""

    read_at: float
    connections: list[dict[str, Any]]
    listeners: list[tuple[uuid.UUID, listener.ListenerView]]
    master_channels: list[dict[str, Any]]


async def _report(request: Request) -> _Report:
    """The report, read now unless the one read last is recent enough to reuse."""
    settings: Settings = request.app.state.settings
    last: _Report | None = getattr(request.app.state, "health_report", None)
    if last is not None and time.monotonic() - last.read_at < settings.health_report_reuse_seconds:
        return last
    sessionmaker: async_sessionmaker[AsyncSession] = request.app.state.sessionmaker
    async with sessionmaker() as db:
        found = await connections.of_every_operator(db, enabled_adapters())
        listeners = await listener.of_every_operator(db)
        masters = await master_channel.of_every_operator(db)
    report = _Report(
        read_at=time.monotonic(),
        connections=[_connection(user_id, view) for user_id, view in found],
        listeners=listeners,
        master_channels=[
            {
                "operator_id": str(master.user_id),
                "status": master.status,
                "last_checked_at": _when(master.last_checked_at),
            }
            for master in masters
        ],
    )
    request.app.state.health_report = report
    return report


@router.get("/health")
async def health(request: Request) -> JSONResponse:
    try:
        async with asyncio.timeout(3):
            async with request.app.state.engine.connect() as connection:
                await connection.execute(text("SELECT 1"))
            report = await _report(request)
    except Exception:
        logger.warning("health check: database unreachable", exc_info=True)
        return JSONResponse({"status": "error", "database": "unreachable"}, status_code=503)
    return JSONResponse(
        {
            "status": "ok",
            "database": "ok",
            "connections": report.connections,
            "listeners": [
                # Whether it is listening is this process's own knowledge: as it is now.
                _listener(user_id, view, request.app.state.listener.listening(user_id))
                for user_id, view in report.listeners
            ],
            "master_channels": report.master_channels,
        }
    )


def _when(at: datetime | None) -> str | None:
    return at.isoformat() if at is not None else None


def _listener(user_id: uuid.UUID, view: listener.ListenerView, listening: bool) -> dict[str, Any]:
    return {
        "operator_id": str(user_id),
        "status": view.state.value,
        # Connected to Telegram right now. False with an active status: reconnecting (or
        # this process doesn't run the listener), so posts aren't being picked up.
        "listening": listening,
        "last_post_at": _when(view.last_post_at),
        "expired_at": _when(view.expired_at),
    }


def _connection(user_id: uuid.UUID, view: connections.ConnectionView) -> dict[str, Any]:
    return {
        "operator_id": str(user_id),
        "merchant": view.merchant,
        "status": view.state.value,
        "last_verified_at": _when(view.last_verified_at),
        "last_checked_at": _when(view.last_checked_at),
        "expired_at": _when(view.expired_at),
    }
