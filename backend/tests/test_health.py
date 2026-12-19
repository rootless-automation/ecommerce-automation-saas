import asyncio
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import event

from app.config import Settings
from app.db import create_engine
from app.main import create_app
from tests.conftest import OPERATOR_TELEGRAM_ID, LogIn
from tests.fake_daraz import FakeDaraz
from tests.test_affiliate_conversion import SESSION
from tests.test_daraz_expiry import connect
from tests.test_secret_reads import statements


async def test_health_reports_the_database_reachable(client: httpx.AsyncClient) -> None:
    response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "database": "ok",
        "connections": [],
        "listeners": [],
        "master_channels": [],
    }


async def test_health_reports_an_unreachable_database(settings: Settings) -> None:
    unreachable = settings.model_copy(
        update={"database_url": "postgresql://app:app@127.0.0.1:1/app"}
    )
    app = create_app(unreachable)

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://app.test") as client:
            response = await client.get("/health")

    assert response.status_code == 503
    assert response.json() == {"status": "error", "database": "unreachable"}


async def test_health_reads_no_credentials_from_the_database(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    """The check runs every few seconds; the sealed secrets are the bulk of those rows."""
    statements: list[str] = []

    def record(conn: Any, cursor: Any, statement: str, *rest: Any) -> None:
        statements.append(statement)

    engine = app.state.engine.sync_engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        response = await client.get("/health")
    finally:
        event.remove(engine, "before_cursor_execute", record)

    assert response.status_code == 200
    read = [s for s in statements if "_connections" in s]
    assert len(read) == 2
    assert not [s for s in read if "secret" in s]


@pytest.mark.settings(health_report_reuse_seconds=60)
async def test_health_asked_again_soon_reads_only_whether_the_database_is_reachable(
    app: FastAPI, client: httpx.AsyncClient, log_in: LogIn, fake_daraz: FakeDaraz
) -> None:
    """The host asks every few seconds: the operators' rows are read once in a while."""
    operator = await log_in(OPERATOR_TELEGRAM_ID)
    await connect(operator, fake_daraz, SESSION)
    first = await client.get("/health")

    with statements(app) as sent:
        again = await client.get("/health")

    assert sent == ["SELECT 1"]
    assert again.status_code == 200
    assert again.json() == first.json()
    assert again.json()["connections"][0]["status"] == "active"


@pytest.mark.settings(health_report_reuse_seconds=0.2)
async def test_health_shows_a_change_once_what_it_read_is_too_old_to_reuse(
    client: httpx.AsyncClient, log_in: LogIn, fake_daraz: FakeDaraz
) -> None:
    operator = await log_in(OPERATOR_TELEGRAM_ID)
    await client.get("/health")
    await connect(operator, fake_daraz, SESSION)

    soon = (await client.get("/health")).json()
    await asyncio.sleep(0.2)
    later = (await client.get("/health")).json()

    assert soon["connections"][0]["status"] == "not_connected"
    assert later["connections"][0]["status"] == "active"


@pytest.mark.settings(health_report_reuse_seconds=60)
async def test_health_reports_an_unreachable_database_whatever_it_read_before(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    assert (await client.get("/health")).status_code == 200
    working = app.state.engine
    settings: Settings = app.state.settings
    app.state.engine = create_engine(
        settings.model_copy(update={"database_url": "postgresql://app:app@127.0.0.1:1/app"})
    )
    try:
        response = await client.get("/health")
    finally:
        await app.state.engine.dispose()
        app.state.engine = working

    assert response.status_code == 503
    assert response.json() == {"status": "error", "database": "unreachable"}
