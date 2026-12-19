"""The sealed secrets stay in the database unless they are needed: a Daraz session is about
19 KB, and every read of it is egress the database's plan counts
(docs/research/database-egress-after-the-health-check-fix.md).

A merchant connection's secret is read once and held, sealed; each use asks the database
only whether the held copy is still the stored one. A row loaded for its status carries no
secret at all."""

import asyncio
import re
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import event, select, update
from sqlalchemy.exc import InvalidRequestError
from sqlalchemy.orm import undefer

from app import connections
from app.models import ListenerConnection, ListenerLogin, MerchantConnection
from tests.conftest import OPERATOR_TELEGRAM_ID, LogIn, RunJobs, Webhook
from tests.fake_daraz import FakeDaraz, cookie_editor_export
from tests.fake_mtproto import FakeMtproto
from tests.fake_telegram import FakeTelegram
from tests.review_helpers import forward_and_review, operator_with_channels
from tests.test_affiliate_conversion import FAN, SESSION, WATCH, lines, link_post
from tests.test_daraz_expiry import CHECK_AT_EVERY_TICK, connect, tick, two_link_post
from tests.test_listener_connection import PHONE, an_account
from tests.test_listener_connection import connect as connect_listener

FRESH_SESSION = {"lzd_sid": "fresh-session", "_tb_token_": "fresh-token"}

# Asking the database for a secret's digest reads no secret.
_DIGEST = re.compile(r"md5\(\w+\.secret\)")
_SECRET = re.compile(r"\b(merchant_connections|listener_connections|listener_logins)\.secret\b")


@contextmanager
def statements(app: FastAPI) -> Iterator[list[str]]:
    """Every statement the app sends to the database meanwhile."""
    sent: list[str] = []

    def record(conn: Any, cursor: Any, statement: str, *rest: Any) -> None:
        sent.append(statement)

    engine = app.state.engine.sync_engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        yield sent
    finally:
        event.remove(engine, "before_cursor_execute", record)


def secret_reads(sent: list[str]) -> list[str]:
    """The statements that made the database send a secret."""
    return [s for s in sent if _SECRET.search(_DIGEST.sub("", s))]


def as_after_a_restart() -> None:
    """The process holds no merchant connection's secret, as when it has just started."""
    connections._held.clear()


async def test_a_draft_reads_the_secret_once_and_the_next_draft_not_at_all(
    app: FastAPI,
    send_update: Webhook,
    run_jobs: RunJobs,
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    portal = await operator_with_channels(log_in, fake_telegram)
    await connect(portal, fake_daraz, SESSION)
    as_after_a_restart()
    # Daraz sets a cookie with the first link's answer, so the stored secret changes
    # between the draft's two links.
    fake_daraz.refresh_next({"lzd_sid": "refreshed-session"})

    with statements(app) as first:
        summary = await forward_and_review(
            send_update, run_jobs, fake_telegram, two_link_post(portal.telegram_user_id)
        )
    fake_daraz.set_next(["isg=anti-bot-token; Domain=.daraz.com.bd; Path=/"])
    with statements(app) as second:
        await forward_and_review(
            send_update, run_jobs, fake_telegram, link_post(portal.telegram_user_id, WATCH)
        )

    assert lines(summary)[0] == "Daraz ×2 ✓"
    assert len(secret_reads(first)) == 1
    assert secret_reads(second) == []
    refreshed = SESSION | {"lzd_sid": "refreshed-session"}
    assert [call.cookies for call in fake_daraz.calls] == [SESSION, refreshed, refreshed]


async def test_a_connection_just_saved_is_used_without_reading_its_secret(
    app: FastAPI,
    send_update: Webhook,
    run_jobs: RunJobs,
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    portal = await operator_with_channels(log_in, fake_telegram)

    with statements(app) as sent:
        await connect(portal, fake_daraz, SESSION)
        await forward_and_review(
            send_update, run_jobs, fake_telegram, link_post(portal.telegram_user_id, WATCH)
        )

    assert secret_reads(sent) == []
    assert [call.cookies for call in fake_daraz.calls] == [SESSION]


@CHECK_AT_EVERY_TICK
async def test_a_secret_another_process_stored_is_used_and_not_the_held_one(
    app: FastAPI,
    client: httpx.AsyncClient,
    run_jobs: RunJobs,
    log_in: LogIn,
    fake_daraz: FakeDaraz,
) -> None:
    await connect(await log_in(OPERATOR_TELEGRAM_ID), fake_daraz, SESSION)
    async with app.state.sessionmaker() as db:
        as_first_saved = await db.scalar(select(MerchantConnection.secret))
    fake_daraz.refresh_next({"lzd_sid": "refreshed-session"})
    await tick(client, run_jobs)
    # Another process (the instance a deploy replaces, say) stores what it holds.
    async with app.state.sessionmaker() as db:
        await db.execute(update(MerchantConnection).values(secret=as_first_saved))
        await db.commit()
    fake_daraz.log_in(SESSION)

    await tick(client, run_jobs)
    await tick(client, run_jobs)

    assert fake_daraz.session_checks == [SESSION, SESSION, SESSION]


async def test_a_disconnected_operators_held_secret_is_not_used(
    send_update: Webhook,
    run_jobs: RunJobs,
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    portal = await operator_with_channels(log_in, fake_telegram)
    await connect(portal, fake_daraz, SESSION)
    await forward_and_review(
        send_update, run_jobs, fake_telegram, link_post(portal.telegram_user_id, WATCH)
    )
    assert (await portal.disconnect("daraz")).status_code == 204

    summary = await forward_and_review(
        send_update, run_jobs, fake_telegram, link_post(portal.telegram_user_id, FAN)
    )

    assert "✓" not in lines(summary)[0]
    assert len(fake_daraz.calls) == 1

    fake_daraz.log_in(FRESH_SESSION)
    assert (await portal.connect_daraz(cookie_editor_export(FRESH_SESSION))).status_code == 200
    await forward_and_review(
        send_update, run_jobs, fake_telegram, link_post(portal.telegram_user_id, FAN)
    )

    assert fake_daraz.calls[-1].cookies == FRESH_SESSION


@CHECK_AT_EVERY_TICK
async def test_status_reads_and_session_checks_read_no_secret(
    app: FastAPI,
    client: httpx.AsyncClient,
    run_jobs: RunJobs,
    log_in: LogIn,
    fake_daraz: FakeDaraz,
    fake_mtproto: FakeMtproto,
) -> None:
    operator = await log_in(OPERATOR_TELEGRAM_ID)
    await connect(operator, fake_daraz, SESSION)
    an_account(fake_mtproto)
    assert (await connect_listener(operator, fake_mtproto)).status_code == 200
    # The listener opens its session to connect to Telegram: that read is its own.
    async with asyncio.timeout(5):
        while not fake_mtproto.listening(PHONE):  # noqa: ASYNC110
            await asyncio.sleep(0.01)

    with statements(app) as sent:
        assert (await operator.daraz_connection()).json()["status"] == "active"
        assert (await operator.listener())["status"] == "active"
        assert (await client.get("/health")).status_code == 200
        await tick(client, run_jobs)
        assert (await operator.test_daraz()).status_code == 200

    assert len(fake_daraz.session_checks) == 1
    assert secret_reads(sent) == []


@pytest.mark.parametrize("model", [MerchantConnection, ListenerConnection, ListenerLogin])
async def test_a_row_loaded_whole_carries_no_secret(
    app: FastAPI,
    log_in: LogIn,
    fake_daraz: FakeDaraz,
    fake_mtproto: FakeMtproto,
    model: type[MerchantConnection] | type[ListenerConnection] | type[ListenerLogin],
) -> None:
    operator = await log_in(OPERATOR_TELEGRAM_ID)
    await connect(operator, fake_daraz, SESSION)
    an_account(fake_mtproto)
    if model is ListenerLogin:
        assert (await operator.listener_step("login", phone=PHONE)).status_code == 200
    else:
        assert (await connect_listener(operator, fake_mtproto)).status_code == 200

    async with app.state.sessionmaker() as db:
        with statements(app) as sent:
            row = await db.scalar(select(model))
        assert row is not None
        assert secret_reads(sent) == []
        # Not loaded behind the caller's back either: it has to be asked for by name.
        with pytest.raises(InvalidRequestError):
            _ = row.secret
        asked_for = await db.scalar(
            select(model).options(undefer(model.secret)).execution_options(populate_existing=True)
        )
        assert asked_for is not None and asked_for.secret
