"""Keeping the Daraz session alive: the cookies Daraz sets in its answers replace the
operator's stored ones, as a browser would keep them, so the stored copy does not go
stale between pastes (docs/research/daraz-cookie-auto-capture.md, step 1)."""

import asyncio

import httpx
import pytest

from tests.conftest import (
    OPERATOR_TELEGRAM_ID,
    OTHER_OPERATOR_TELEGRAM_ID,
    LogIn,
    LogLines,
    RunJobs,
    Webhook,
)
from tests.fake_daraz import FakeDaraz, cookie_editor_export
from tests.fake_telegram import FakeTelegram
from tests.review_helpers import forward_and_review, operator_with_channels
from tests.test_affiliate_conversion import (
    EARBUDS,
    FAN,
    OTHER_ACCOUNT,
    OTHER_SESSION,
    SESSION,
    WATCH,
    daraz_operator,
    lines,
    link_post,
)
from tests.test_daraz_expiry import CHECK_AT_EVERY_TICK, connect
from tests.test_daraz_expiry import tick as tick_answered
from tests.updates import entity, forwarded_post

FRESH_SESSION = {"lzd_sid": "fresh-session", "_tb_token_": "fresh-token"}


async def tick(client: httpx.AsyncClient, run_jobs: RunJobs) -> None:
    assert (await tick_answered(client, run_jobs)).status_code == 200


@CHECK_AT_EVERY_TICK
async def test_a_cookie_daraz_refreshes_in_a_session_check_is_sent_from_then_on(
    client: httpx.AsyncClient, run_jobs: RunJobs, log_in: LogIn, fake_daraz: FakeDaraz
) -> None:
    operator = await log_in(OPERATOR_TELEGRAM_ID)
    await connect(operator, fake_daraz, SESSION)
    fake_daraz.refresh_next({"lzd_sid": "refreshed-session"})

    await tick(client, run_jobs)
    await tick(client, run_jobs)

    first, second = fake_daraz.session_checks
    assert first == SESSION
    assert second == {"lzd_sid": "refreshed-session", "_tb_token_": "operator-one-token"}
    assert (await operator.daraz_connection()).json()["status"] == "active"


@CHECK_AT_EVERY_TICK
async def test_a_cookie_daraz_adds_is_sent_and_one_it_deletes_is_not(
    client: httpx.AsyncClient, run_jobs: RunJobs, log_in: LogIn, fake_daraz: FakeDaraz
) -> None:
    fake_daraz.log_in(SESSION)
    operator = await log_in(OPERATOR_TELEGRAM_ID)
    saved = await operator.connect_daraz(cookie_editor_export(SESSION | {"xlly_s": "1"}))
    assert saved.status_code == 200, saved.text
    fake_daraz.set_next(
        [
            "isg=anti-bot-token; Domain=.daraz.com.bd; Path=/; Max-Age=15552000",
            "xlly_s=; Domain=.daraz.com.bd; Path=/; Max-Age=0",
        ]
    )

    await tick(client, run_jobs)
    await tick(client, run_jobs)

    assert fake_daraz.session_checks == [
        SESSION | {"xlly_s": "1"},
        SESSION | {"isg": "anti-bot-token"},
    ]


@CHECK_AT_EVERY_TICK
async def test_a_cookie_set_for_another_site_is_not_kept(
    client: httpx.AsyncClient, run_jobs: RunJobs, log_in: LogIn, fake_daraz: FakeDaraz
) -> None:
    await connect(await log_in(OPERATOR_TELEGRAM_ID), fake_daraz, SESSION)
    fake_daraz.set_next(
        [
            "lzd_sid=whole-suffix; Domain=.com.bd; Path=/",
            "lzd_sid=elsewhere; Domain=.example.com; Path=/",
            "lzd_sid=sibling; Domain=member.daraz.com.bd; Path=/",
        ]
    )

    await tick(client, run_jobs)
    await tick(client, run_jobs)

    assert fake_daraz.session_checks == [SESSION, SESSION]


@CHECK_AT_EVERY_TICK
async def test_a_refresh_keeps_the_connection_and_its_cached_affiliate_links(
    client: httpx.AsyncClient,
    send_update: Webhook,
    run_jobs: RunJobs,
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    portal = await operator_with_channels(log_in, fake_telegram)
    await connect(portal, fake_daraz, SESSION)
    post = link_post(portal.telegram_user_id, WATCH)
    await forward_and_review(send_update, run_jobs, fake_telegram, post)
    saved = (await portal.daraz_connection()).json()
    fake_daraz.refresh_next({"lzd_sid": "refreshed-session"})

    await tick(client, run_jobs)
    await forward_and_review(send_update, run_jobs, fake_telegram, post)

    connection = (await portal.daraz_connection()).json()
    assert connection["status"] == "active"
    assert connection["connected_at"] == saved["connected_at"]
    # The second forward of the product was answered from the operator's cache.
    assert len(fake_daraz.calls) == 1


async def test_a_cookie_refreshed_while_converting_is_sent_with_the_drafts_next_link(
    send_update: Webhook,
    run_jobs: RunJobs,
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    operator = await daraz_operator(log_in, fake_telegram, fake_daraz)
    fake_daraz.refresh_next({"lzd_sid": "refreshed-session"})
    text = f"Earbuds {EARBUDS}\nFan {FAN}"
    post = forwarded_post(
        operator, text=text, entities=[entity("url", text, EARBUDS), entity("url", text, FAN)]
    )

    summary = await forward_and_review(send_update, run_jobs, fake_telegram, post)

    assert lines(summary)[0] == "Daraz ×2 ✓"
    first, second = fake_daraz.calls
    assert first.cookies == SESSION
    assert second.cookies == SESSION | {"lzd_sid": "refreshed-session"}


@CHECK_AT_EVERY_TICK
async def test_the_cookies_of_an_answer_that_asks_to_log_in_are_not_kept(
    client: httpx.AsyncClient, run_jobs: RunJobs, log_in: LogIn, fake_daraz: FakeDaraz
) -> None:
    operator = await log_in(OPERATOR_TELEGRAM_ID)
    await connect(operator, fake_daraz, SESSION)
    fake_daraz.end_session()
    await tick(client, run_jobs)

    tested = await operator.test_daraz()

    assert tested.status_code == 200, tested.text
    # The session check, then Test connection: both with the operator's own cookies.
    assert fake_daraz.sent == [SESSION, SESSION]


@CHECK_AT_EVERY_TICK
async def test_one_operators_refreshed_cookie_is_not_sent_for_another(
    client: httpx.AsyncClient, run_jobs: RunJobs, log_in: LogIn, fake_daraz: FakeDaraz
) -> None:
    await connect(await log_in(OPERATOR_TELEGRAM_ID), fake_daraz, SESSION)
    other = await log_in(OTHER_OPERATOR_TELEGRAM_ID)
    await connect(other, fake_daraz, OTHER_SESSION, account=OTHER_ACCOUNT)
    fake_daraz.refresh_next({"lzd_sid": "refreshed-session"})

    await tick(client, run_jobs)
    await tick(client, run_jobs)

    assert OTHER_SESSION in fake_daraz.session_checks[2:]
    assert SESSION | {"lzd_sid": "refreshed-session"} in fake_daraz.session_checks[2:]
    assert (await other.daraz_connection()).json()["status"] == "active"


@CHECK_AT_EVERY_TICK
async def test_cookies_pasted_while_daraz_answers_are_not_changed_by_that_answer(
    client: httpx.AsyncClient,
    send_update: Webhook,
    run_jobs: RunJobs,
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    portal = await operator_with_channels(log_in, fake_telegram)
    await connect(portal, fake_daraz, SESSION)
    fake_daraz.set_next(["lzd_sid=the-earlier-sessions; Domain=.daraz.com.bd; Path=/"])

    async def paste_fresh_cookies() -> None:
        saved = await portal.connect_daraz(cookie_editor_export(FRESH_SESSION))
        assert saved.status_code == 200, saved.text

    fake_daraz.while_making_next_link(paste_fresh_cookies)
    await forward_and_review(
        send_update, run_jobs, fake_telegram, link_post(portal.telegram_user_id, WATCH)
    )
    fake_daraz.log_in(FRESH_SESSION)

    await tick(client, run_jobs)

    assert fake_daraz.session_checks == [FRESH_SESSION]
    assert (await portal.daraz_connection()).json()["status"] == "active"


@CHECK_AT_EVERY_TICK
async def test_the_log_names_the_cookies_daraz_set_without_their_values(
    client: httpx.AsyncClient,
    run_jobs: RunJobs,
    log_in: LogIn,
    fake_daraz: FakeDaraz,
    log_lines: LogLines,
) -> None:
    await connect(await log_in(OPERATOR_TELEGRAM_ID), fake_daraz, SESSION)
    fake_daraz.refresh_next(
        {"lzd_sid": "refreshed-session"}, attributes="Domain=.daraz.com.bd; Path=/; HttpOnly"
    )

    await tick(client, run_jobs)

    [line] = [line for line in log_lines() if line["message"].startswith("Daraz set cookies")]
    assert line["message"] == "Daraz set cookies: lzd_sid (domain=.daraz.com.bd path=/ httponly)"
    assert "refreshed-session" not in str(log_lines())


@CHECK_AT_EVERY_TICK
async def test_the_cookies_of_an_answer_that_failed_are_not_kept(
    client: httpx.AsyncClient, run_jobs: RunJobs, log_in: LogIn, fake_daraz: FakeDaraz
) -> None:
    await connect(await log_in(OPERATOR_TELEGRAM_ID), fake_daraz, SESSION)
    fake_daraz.set_next(["lzd_sid=an-error-pages; Domain=.daraz.com.bd; Path=/"])
    fake_daraz.fail_next(503)

    await tick(client, run_jobs)
    await tick(client, run_jobs)

    assert fake_daraz.session_checks == [SESSION, SESSION]


@CHECK_AT_EVERY_TICK
async def test_cookies_set_in_two_answers_at_the_same_moment_are_both_kept(
    client: httpx.AsyncClient, run_jobs: RunJobs, log_in: LogIn, fake_daraz: FakeDaraz
) -> None:
    operator = await log_in(OPERATOR_TELEGRAM_ID)
    await connect(operator, fake_daraz, SESSION)
    fake_daraz.set_next(["isg=set-in-the-session-check; Domain=.daraz.com.bd; Path=/"])

    async def check_the_session() -> None:
        await tick(client, run_jobs)
        fake_daraz.set_next(["xlly_s=set-with-the-link; Domain=.daraz.com.bd; Path=/"])

    # The session check runs, start to end, while Test connection waits for its link.
    fake_daraz.while_making_next_link(check_the_session)
    tested = await operator.test_daraz()
    assert tested.status_code == 200, tested.text

    await tick(client, run_jobs)

    assert fake_daraz.session_checks[-1] == SESSION | {
        "isg": "set-in-the-session-check",
        "xlly_s": "set-with-the-link",
    }


@pytest.mark.settings(jobs_conversion_concurrency=2)
async def test_a_draft_converting_beside_the_one_whose_answer_refreshed_a_cookie_sends_it_too(
    log_in: LogIn,
    send_update: Webhook,
    run_workers: RunJobs,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    portal = await operator_with_channels(log_in, fake_telegram)
    await connect(portal, fake_daraz, SESSION)
    fake_daraz.refresh_next({"lzd_sid": "refreshed-session"})

    async def daraz_takes_its_time() -> None:
        # Long enough for the other draft to be waiting for its turn with Daraz.
        await asyncio.sleep(0.3)

    fake_daraz.while_making_next_link(daraz_takes_its_time)
    await send_update(link_post(portal.telegram_user_id, WATCH))
    await send_update(link_post(portal.telegram_user_id, FAN))

    await run_workers()

    assert len(fake_daraz.calls) == 2
    assert fake_daraz.calls[1].cookies == SESSION | {"lzd_sid": "refreshed-session"}
    assert (await portal.daraz_connection()).json()["status"] == "active"
