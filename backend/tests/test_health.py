from typing import Any

import httpx
from fastapi import FastAPI
from sqlalchemy import event

from app.config import Settings
from app.main import create_app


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
