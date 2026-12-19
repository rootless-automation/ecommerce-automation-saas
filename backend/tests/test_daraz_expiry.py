"""Detecting and alerting on Daraz expiry (ticket 10): `/tick` checks each active Daraz
connection every hour, and an expiry, found by that check or by a conversion, brings
one alert in the operator chat until fresh cookies are pasted."""

import asyncio
from typing import Any

import httpx
import pytest

from app.jobs import MAX_RETRIES
from tests.conftest import (
    OPERATOR_TELEGRAM_ID,
    OTHER_OPERATOR_TELEGRAM_ID,
    TICK_SECRET,
    LogIn,
    Portal,
    RunJobs,
    Webhook,
)
from tests.fake_daraz import ACCOUNT, FakeDaraz, cookie_editor_export
from tests.fake_telegram import FakeTelegram
from tests.review_helpers import forward_and_review, operator_with_channels, press
from tests.updates import entity, forwarded_post

SESSION = {"lzd_sid": "operator-one-session", "_tb_token_": "operator-one-token"}
FRESH_SESSION = {"lzd_sid": "fresh-session", "_tb_token_": "fresh-token"}
OTHER_SESSION = {"lzd_sid": "operator-two-session", "_tb_token_": "operator-two-token"}

EARBUDS = "https://www.daraz.com.bd/products/earbuds-i401234567-s1800000001.html"
FAN = "https://www.daraz.com.bd/products/walton-fan-i210987654.html"

# Every active connection is due for a check at every tick.
CHECK_AT_EVERY_TICK = pytest.mark.settings(connection_check_due_after_seconds=0)


async def connect(
    portal: Portal, fake_daraz: FakeDaraz, cookies: dict[str, str], *, account: str = ACCOUNT
) -> None:
    fake_daraz.log_in(cookies, account=account)
    saved = await portal.connect_daraz(cookie_editor_export(cookies))
    assert saved.status_code == 200, saved.text


async def tick(client: httpx.AsyncClient, run_jobs: RunJobs) -> httpx.Response:
    response = await client.post("/tick", headers={"X-Tick-Secret": TICK_SECRET})
    await run_jobs()
    return response


def alerts(fake: FakeTelegram, chat_id: int = OPERATOR_TELEGRAM_ID) -> list[str]:
    """Expiry alerts the bot sent to the operator chat."""
    return [
        p["text"]
        for p in fake.calls("sendMessage")
        if p["chat_id"] == chat_id and p["text"].startswith("⚠ Your Daraz connection has expired")
    ]


def two_link_post(operator: int) -> dict[str, Any]:
    text = f"Earbuds {EARBUDS}\nFan {FAN}"
    return forwarded_post(
        operator, text=text, entities=[entity("url", text, EARBUDS), entity("url", text, FAN)]
    )


@pytest.mark.parametrize("secret", [None, "wrong"])
@CHECK_AT_EVERY_TICK
async def test_tick_without_the_secret_checks_nothing(
    client: httpx.AsyncClient,
    run_jobs: RunJobs,
    log_in: LogIn,
    fake_daraz: FakeDaraz,
    secret: str | None,
) -> None:
    await connect(await log_in(OPERATOR_TELEGRAM_ID), fake_daraz, SESSION)
    headers = {} if secret is None else {"X-Tick-Secret": secret}

    response = await client.post("/tick", headers=headers)
    await run_jobs()

    assert response.status_code == 401
    assert fake_daraz.session_checks == []


@CHECK_AT_EVERY_TICK
async def test_a_working_connection_is_checked_and_stays_active_without_an_alert(
    client: httpx.AsyncClient,
    run_jobs: RunJobs,
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    operator = await log_in(OPERATOR_TELEGRAM_ID)
    await connect(operator, fake_daraz, SESSION)

    response = await tick(client, run_jobs)

    assert response.status_code == 200
    [check] = fake_daraz.session_checks
    assert check == SESSION
    connection = (await operator.daraz_connection()).json()
    assert connection["status"] == "active"
    assert connection["last_checked_at"]
    assert alerts(fake_telegram) == []


async def test_a_connection_just_saved_is_not_checked_at_the_next_tick(
    client: httpx.AsyncClient, run_jobs: RunJobs, log_in: LogIn, fake_daraz: FakeDaraz
) -> None:
    await connect(await log_in(OPERATOR_TELEGRAM_ID), fake_daraz, SESSION)

    await tick(client, run_jobs)

    assert fake_daraz.session_checks == []


@CHECK_AT_EVERY_TICK
async def test_an_expired_connection_is_marked_expired_and_alerted_once_across_two_ticks(
    client: httpx.AsyncClient,
    run_jobs: RunJobs,
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    operator = await log_in(OPERATOR_TELEGRAM_ID)
    await connect(operator, fake_daraz, SESSION)
    fake_daraz.end_session()

    await tick(client, run_jobs)
    await tick(client, run_jobs)

    [alert] = alerts(fake_telegram)
    assert "paste fresh cookies in the portal" in alert
    connection = (await operator.daraz_connection()).json()
    assert connection["status"] == "expired"
    assert connection["expired_at"]
    # An expired connection is not checked again: it stays expired until new cookies.
    assert len(fake_daraz.session_checks) == 1


@CHECK_AT_EVERY_TICK
async def test_new_cookies_reset_the_alert_so_a_second_expiry_alerts_again(
    client: httpx.AsyncClient,
    run_jobs: RunJobs,
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    operator = await log_in(OPERATOR_TELEGRAM_ID)
    await connect(operator, fake_daraz, SESSION)
    fake_daraz.end_session()
    await tick(client, run_jobs)

    await connect(operator, fake_daraz, FRESH_SESSION)
    fresh = (await operator.daraz_connection()).json()
    await tick(client, run_jobs)
    alerts_while_fresh = alerts(fake_telegram)
    fake_daraz.end_session()
    await tick(client, run_jobs)

    assert fresh["status"] == "active"
    assert fresh["expired_at"] is None
    assert len(alerts_while_fresh) == 1
    assert len(alerts(fake_telegram)) == 2


@CHECK_AT_EVERY_TICK
async def test_only_the_operator_whose_connection_expired_is_alerted(
    client: httpx.AsyncClient,
    run_jobs: RunJobs,
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    await connect(await log_in(OPERATOR_TELEGRAM_ID), fake_daraz, SESSION)
    other = await log_in(OTHER_OPERATOR_TELEGRAM_ID)
    await connect(other, fake_daraz, OTHER_SESSION, account="OTHER")
    fake_daraz.end_session(ACCOUNT)

    await tick(client, run_jobs)

    assert len(alerts(fake_telegram)) == 1
    assert alerts(fake_telegram, OTHER_OPERATOR_TELEGRAM_ID) == []
    assert (await other.daraz_connection()).json()["status"] == "active"


@CHECK_AT_EVERY_TICK
async def test_a_session_check_daraz_does_not_answer_leaves_the_connection_as_it_was(
    client: httpx.AsyncClient,
    run_jobs: RunJobs,
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    operator = await log_in(OPERATOR_TELEGRAM_ID)
    await connect(operator, fake_daraz, SESSION)
    fake_daraz.fail_next(503)

    await tick(client, run_jobs)

    connection = (await operator.daraz_connection()).json()
    assert connection["status"] == "active"
    assert connection["last_checked_at"] is None
    assert alerts(fake_telegram) == []


@pytest.mark.settings(
    connection_check_due_after_seconds=0, connection_check_retry_after_seconds=0.3
)
async def test_a_session_check_daraz_did_not_answer_is_asked_again_only_after_a_pause(
    client: httpx.AsyncClient, run_jobs: RunJobs, log_in: LogIn, fake_daraz: FakeDaraz
) -> None:
    operator = await log_in(OPERATOR_TELEGRAM_ID)
    await connect(operator, fake_daraz, SESSION)
    fake_daraz.fail_next(503)

    await tick(client, run_jobs)
    await tick(client, run_jobs)
    await tick(client, run_jobs)

    # The ticks in between (a minute apart, in production) leave Daraz alone.
    assert len(fake_daraz.session_checks) == 1

    await asyncio.sleep(0.3)
    await tick(client, run_jobs)

    assert len(fake_daraz.session_checks) == 2
    assert (await operator.daraz_connection()).json()["last_checked_at"] is not None


@pytest.mark.settings(
    connection_check_due_after_seconds=0, connection_check_retry_after_seconds=600
)
async def test_an_answered_session_check_is_not_held_back_by_an_earlier_unanswered_one(
    client: httpx.AsyncClient, run_jobs: RunJobs, log_in: LogIn, fake_daraz: FakeDaraz
) -> None:
    await connect(await log_in(OPERATOR_TELEGRAM_ID), fake_daraz, SESSION)

    await tick(client, run_jobs)
    await tick(client, run_jobs)

    # Each answered check is followed by the next as soon as it is due.
    assert len(fake_daraz.session_checks) == 2


@CHECK_AT_EVERY_TICK
async def test_expiry_during_conversion_fails_links_fast_alerts_once_and_retry_works_after_new_cookies(  # noqa: E501
    client: httpx.AsyncClient,
    send_update: Webhook,
    run_jobs: RunJobs,
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    operator = await operator_with_channels(log_in, fake_telegram)
    await connect(operator, fake_daraz, SESSION)
    fake_daraz.end_session()
    first = await forward_and_review(
        send_update, run_jobs, fake_telegram, two_link_post(operator.telegram_user_id)
    )
    # A second draft and a tick while still expired: no further alert.
    await forward_and_review(
        send_update, run_jobs, fake_telegram, two_link_post(operator.telegram_user_id)
    )
    await tick(client, run_jobs)
    alerts_while_expired = alerts(fake_telegram)

    await connect(operator, fake_daraz, FRESH_SESSION)
    await press(send_update, first, "Retry", presser=operator.telegram_user_id)
    await run_jobs()

    assert first.payload["text"].split("\n")[1] == "⚠ 2 of 2 links failed: connection expired"
    # The first draft's first link found the expiry; nothing after it asked Daraz again.
    assert fake_daraz.attempts == 1 + 2
    assert fake_daraz.session_checks == []
    assert len(alerts_while_expired) == 1
    assert fake_telegram.review_summaries()[-1].payload["text"].startswith("Daraz ×2 ✓")
    assert len(alerts(fake_telegram)) == 1


async def test_test_connection_finding_the_connection_expired_alerts_once(
    log_in: LogIn, fake_telegram: FakeTelegram, fake_daraz: FakeDaraz, run_jobs: RunJobs
) -> None:
    operator = await log_in(OPERATOR_TELEGRAM_ID)
    await connect(operator, fake_daraz, SESSION)
    fake_daraz.end_session()

    await operator.test_daraz()
    await operator.test_daraz()
    await run_jobs()

    assert len(alerts(fake_telegram)) == 1


@CHECK_AT_EVERY_TICK
async def test_an_alert_telegram_refused_at_first_is_sent_by_the_next_tick(
    client: httpx.AsyncClient,
    run_jobs: RunJobs,
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    operator = await log_in(OPERATOR_TELEGRAM_ID)
    await connect(operator, fake_daraz, SESSION)
    fake_daraz.end_session()
    # Telegram is unreachable for longer than the alert job's retries.
    for _ in range(MAX_RETRIES + 1):
        fake_telegram.drop_next_connection("sendMessage")
    await tick(client, run_jobs)
    sent_at_first = alerts(fake_telegram)

    await tick(client, run_jobs)

    assert sent_at_first == []
    assert len(alerts(fake_telegram)) == 1


async def test_health_reports_each_operators_daraz_connection(
    client: httpx.AsyncClient, log_in: LogIn, fake_daraz: FakeDaraz
) -> None:
    connected = await log_in(OPERATOR_TELEGRAM_ID)
    await connect(connected, fake_daraz, SESSION)
    await log_in(OTHER_OPERATOR_TELEGRAM_ID)
    fake_daraz.end_session()
    await connected.test_daraz()

    response = await client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert (body["status"], body["database"]) == ("ok", "ok")
    statuses = sorted(
        (c["merchant"], c["status"], c["expired_at"] is not None) for c in body["connections"]
    )
    assert statuses == [
        ("cartup", "not_connected", False),
        ("cartup", "not_connected", False),
        ("daraz", "expired", True),
        ("daraz", "not_connected", False),
    ]
    assert all(set(c) >= {"operator_id", "last_verified_at"} for c in body["connections"])


@CHECK_AT_EVERY_TICK
async def test_a_connection_working_again_after_an_expiry_alerts_on_its_next_expiry(
    client: httpx.AsyncClient,
    run_jobs: RunJobs,
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    operator = await log_in(OPERATOR_TELEGRAM_ID)
    await connect(operator, fake_daraz, SESSION)
    fake_daraz.end_session()
    await tick(client, run_jobs)
    # Daraz takes the same cookies again (its session was only briefly refused).
    fake_daraz.log_in(SESSION)
    tested = (await operator.test_daraz()).json()

    fake_daraz.end_session()
    await tick(client, run_jobs)

    assert tested["connection"]["status"] == "active"
    assert len(alerts(fake_telegram)) == 2


async def test_a_link_made_while_the_connection_is_found_expired_does_not_undo_the_expiry(
    send_update: Webhook,
    run_jobs: RunJobs,
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    operator = await operator_with_channels(log_in, fake_telegram)
    await connect(operator, fake_daraz, SESSION)

    async def expire_and_test() -> None:
        # The session ends while the draft's link is being made, and Test connection
        # finds that before the draft records its link.
        fake_daraz.end_session()
        await operator.test_daraz()

    fake_daraz.while_making_next_link(expire_and_test)
    await forward_and_review(
        send_update,
        run_jobs,
        fake_telegram,
        forwarded_post(
            operator.telegram_user_id,
            text=f"Fan {FAN}",
            entities=[entity("url", f"Fan {FAN}", FAN)],
        ),
    )
    await run_jobs()

    assert (await operator.daraz_connection()).json()["status"] == "expired"
    assert len(alerts(fake_telegram)) == 1


@CHECK_AT_EVERY_TICK
async def test_the_alert_says_what_to_do_even_after_a_later_error(
    client: httpx.AsyncClient,
    run_jobs: RunJobs,
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    operator = await log_in(OPERATOR_TELEGRAM_ID)
    await connect(operator, fake_daraz, SESSION)
    fake_daraz.end_session()
    for _ in range(MAX_RETRIES + 1):
        fake_telegram.drop_next_connection("sendMessage")
    await tick(client, run_jobs)
    # Before the alert gets through, Test connection meets Daraz having trouble.
    fake_daraz.fail_next(503)
    await operator.test_daraz()

    await tick(client, run_jobs)

    [alert] = alerts(fake_telegram)
    assert "paste fresh cookies in the portal" in alert
