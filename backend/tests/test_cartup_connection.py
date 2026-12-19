"""The Cartup connection (.scratch/cartup, ticket 02): the operator pastes their Affise
API key, the system learns whose it is and which offer they promote, and the connection is
tested, checked and found expired like Daraz's."""

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select

from app.models import MerchantConnection
from tests.conftest import (
    OPERATOR_TELEGRAM_ID,
    OTHER_OPERATOR_TELEGRAM_ID,
    TICK_SECRET,
    LogIn,
    LogLines,
    Portal,
    RunJobs,
)
from tests.fake_affise import AFFILIATE_ID, API_KEY, PERSONAL_EMAIL, FakeAffise
from tests.fake_daraz import FakeDaraz, cookie_editor_export
from tests.fake_telegram import FakeTelegram

OTHER_API_KEY = "fedcba9876543210fedcba9876543210"
KETTLE_PATH = "/product/noha_electric_kettle_18_liter_950843133264731_7wxnzs"

# Every active connection is due for a check at every tick.
CHECK_AT_EVERY_TICK = pytest.mark.settings(connection_check_due_after_seconds=0)


async def connected_operator(log_in: LogIn, fake_affise: FakeAffise) -> Portal:
    fake_affise.issue_key()
    operator = await log_in(OPERATOR_TELEGRAM_ID)
    saved = await operator.connect("cartup", API_KEY)
    assert saved.status_code == 200, saved.text
    return operator


async def tick(client: httpx.AsyncClient, run_jobs: RunJobs) -> None:
    response = await client.post("/tick", headers={"X-Tick-Secret": TICK_SECRET})
    assert response.status_code == 200
    await run_jobs()


def alerts(fake: FakeTelegram) -> list[str]:
    """Expiry alerts the bot sent to the operator chat."""
    return [
        p["text"]
        for p in fake.calls("sendMessage")
        if p["chat_id"] == OPERATOR_TELEGRAM_ID
        and p["text"].startswith("⚠ Your Cartup connection has expired")
    ]


async def test_without_a_key_cartup_is_not_connected(log_in: LogIn) -> None:
    operator = await log_in(OPERATOR_TELEGRAM_ID)

    response = await operator.connection("cartup")

    assert response.status_code == 200
    connection = response.json()
    assert (connection["merchant"], connection["name"]) == ("cartup", "Cartup")
    assert connection["status"] == "not_connected"
    assert connection["credential_form"]["label"] == "Cartup API key"
    assert "cartup.affise.com" in connection["credential_form"]["instructions"]
    # The portal hides the key as it is typed.
    assert (connection["credential_form"]["paste"], connection["credential_form"]["input"]) == (
        "API key",
        "secret",
    )


async def test_a_valid_key_connects_cartup_without_showing_the_key(
    log_in: LogIn, fake_affise: FakeAffise
) -> None:
    fake_affise.issue_key()
    operator = await log_in(OPERATOR_TELEGRAM_ID)

    saved = await operator.connect("cartup", f"  {API_KEY}\n")
    read = await operator.connection("cartup")

    assert saved.status_code == 200
    assert saved.json()["status"] == "active"
    assert read.json()["status"] == "active"
    assert read.json()["connected_at"]
    for response in (saved, read):
        assert API_KEY not in response.text
    # Asked once, with the key alone: whose it is and which offer.
    assert fake_affise.sent == [API_KEY]


async def test_the_key_is_stored_sealed(
    app: FastAPI, log_in: LogIn, fake_affise: FakeAffise
) -> None:
    await connected_operator(log_in, fake_affise)

    async with app.state.sessionmaker() as db:
        [secret] = await db.scalars(
            select(MerchantConnection.secret).where(MerchantConnection.merchant == "cartup")
        )

    assert API_KEY.encode() not in secret


async def test_test_connection_makes_a_short_link_for_the_operators_affiliate_id_and_offer(
    log_in: LogIn, fake_affise: FakeAffise
) -> None:
    fake_affise.issue_key(affiliate_id=4242, offers=[9])
    operator = await log_in(OPERATOR_TELEGRAM_ID)
    await operator.connect("cartup", API_KEY)

    tested = await operator.test_connection("cartup")

    assert tested.status_code == 200
    body = tested.json()
    [call] = fake_affise.calls
    assert (call.affiliate_id, call.offer_id, call.api_key) == (4242, 9, API_KEY)
    # The page's path alone: no host, no query.
    assert call.path == KETTLE_PATH
    assert (
        body["affiliate_url"]
        == f"https://cartup.trk2afse.com/{fake_affise.links[4242, 9, KETTLE_PATH]}"
    )
    assert body["error"] is None
    assert body["connection"]["status"] == "active"
    assert body["connection"]["last_verified_at"]
    assert API_KEY not in tested.text


@pytest.mark.parametrize(
    "pasted",
    [
        "",
        "not a key",
        API_KEY[:-1],
        API_KEY + "0",
        API_KEY[:-1] + "g",
        f"api-key: {API_KEY}",
        cookie_editor_export({"lzd_sid": "a-daraz-session"}),
    ],
)
async def test_what_is_not_an_api_key_is_refused_without_asking_cartup(
    log_in: LogIn, fake_affise: FakeAffise, pasted: str
) -> None:
    operator = await log_in(OPERATOR_TELEGRAM_ID)

    saved = await operator.connect("cartup", pasted)

    assert saved.status_code == 422
    assert "not a Cartup API key" in saved.json()["detail"]
    assert fake_affise.sent == []
    assert (await operator.connection("cartup")).json()["status"] == "not_connected"


async def test_a_key_cartup_does_not_know_is_refused(
    log_in: LogIn, fake_affise: FakeAffise
) -> None:
    operator = await log_in(OPERATOR_TELEGRAM_ID)

    saved = await operator.connect("cartup", API_KEY)

    assert saved.status_code == 422
    assert "refused this API key" in saved.json()["detail"]
    assert API_KEY not in saved.text
    assert (await operator.connection("cartup")).json()["status"] == "not_connected"


@pytest.mark.parametrize(
    ("offers", "reason"),
    [([], "no live offer"), ([7, 8], "2 live offers")],
)
async def test_an_account_without_exactly_one_live_offer_is_refused(
    log_in: LogIn, fake_affise: FakeAffise, offers: list[int], reason: str
) -> None:
    fake_affise.issue_key(offers=offers)
    operator = await log_in(OPERATOR_TELEGRAM_ID)

    saved = await operator.connect("cartup", API_KEY)

    assert saved.status_code == 422
    assert reason in saved.json()["detail"]
    assert (await operator.connection("cartup")).json()["status"] == "not_connected"


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(200, json={"status": 1}),
        httpx.Response(200, text="<html>Welcome</html>"),
        httpx.Response(200, json={"offers": [{"id": 7, "link": "https://cartup.trk2afse.com/"}]}),
        httpx.Response(
            200,
            json={"offers": [{"id": 7, "link": "https://x.example/click?pid=me&offer_id=7"}]},
        ),
    ],
)
async def test_an_answer_that_does_not_name_the_account_is_refused(
    log_in: LogIn, fake_affise: FakeAffise, answer: httpx.Response
) -> None:
    fake_affise.issue_key()
    fake_affise.answer_next(answer)
    operator = await log_in(OPERATOR_TELEGRAM_ID)

    saved = await operator.connect("cartup", API_KEY)

    assert saved.status_code == 422
    assert (await operator.connection("cartup")).json()["status"] == "not_connected"


async def test_when_cartup_has_trouble_the_key_is_not_saved_and_an_earlier_one_stays(
    log_in: LogIn, fake_affise: FakeAffise
) -> None:
    operator = await connected_operator(log_in, fake_affise)
    fake_affise.issue_key(OTHER_API_KEY, affiliate_id=99)
    fake_affise.fail_next(502)

    saved = await operator.connect("cartup", OTHER_API_KEY)
    await operator.test_connection("cartup")

    assert saved.status_code == 422
    assert "502" in saved.json()["detail"]
    # Still the first key's connection.
    [call] = fake_affise.calls
    assert (call.api_key, call.affiliate_id) == (API_KEY, AFFILIATE_ID)


async def test_test_connection_before_connecting_says_to_paste_the_key(log_in: LogIn) -> None:
    operator = await log_in(OPERATOR_TELEGRAM_ID)

    tested = await operator.test_connection("cartup")

    assert tested.status_code == 409
    assert tested.json()["detail"] == "Paste your API key first: Cartup isn't connected."


async def test_a_revoked_key_found_by_test_connection_expires_the_connection(
    log_in: LogIn, run_jobs: RunJobs, fake_telegram: FakeTelegram, fake_affise: FakeAffise
) -> None:
    operator = await connected_operator(log_in, fake_affise)
    fake_affise.revoke_key()

    tested = (await operator.test_connection("cartup")).json()
    await run_jobs()

    assert tested["affiliate_url"] is None
    assert tested["error"].startswith("Cartup refused the API key.")
    assert tested["connection"]["status"] == "expired"
    [alert] = alerts(fake_telegram)
    assert "Copy the key from Profile → Security on cartup.affise.com" in alert
    assert "cookies" not in alert


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(200, json={}),
        httpx.Response(200, json={"short_uri": ""}),
        httpx.Response(200, json={"short_uri": "a/../b"}),
        httpx.Response(200, json={"short_uri": 12}),
        httpx.Response(200, text="<html>Welcome</html>"),
        httpx.Response(500, json={"status": 2, "error": "Internal error"}),
    ],
)
async def test_an_answer_without_a_short_link_fails_the_test_and_keeps_the_connection(
    log_in: LogIn, fake_affise: FakeAffise, answer: httpx.Response
) -> None:
    operator = await connected_operator(log_in, fake_affise)
    fake_affise.answer_next(answer)

    tested = (await operator.test_connection("cartup")).json()

    assert tested["affiliate_url"] is None
    assert tested["error"]
    assert tested["connection"]["status"] == "active"


@CHECK_AT_EVERY_TICK
async def test_a_working_key_is_checked_and_stays_active_without_an_alert(
    client: httpx.AsyncClient,
    run_jobs: RunJobs,
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_affise: FakeAffise,
) -> None:
    operator = await connected_operator(log_in, fake_affise)

    await tick(client, run_jobs)

    assert fake_affise.session_checks == [API_KEY]
    connection = (await operator.connection("cartup")).json()
    assert connection["status"] == "active"
    assert connection["last_checked_at"]
    assert alerts(fake_telegram) == []


@CHECK_AT_EVERY_TICK
async def test_a_revoked_key_is_marked_expired_and_alerted_once_across_two_ticks(
    client: httpx.AsyncClient,
    run_jobs: RunJobs,
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_affise: FakeAffise,
) -> None:
    operator = await connected_operator(log_in, fake_affise)
    fake_affise.revoke_key()

    await tick(client, run_jobs)
    await tick(client, run_jobs)

    [alert] = alerts(fake_telegram)
    assert "Cartup refused the API key." in alert
    connection = (await operator.connection("cartup")).json()
    assert connection["status"] == "expired"
    assert connection["expired_at"]
    assert len(fake_affise.session_checks) == 1


@CHECK_AT_EVERY_TICK
@pytest.mark.parametrize("status", [500, 502, 429])
async def test_a_session_check_cartup_does_not_answer_leaves_the_connection_as_it_was(
    client: httpx.AsyncClient,
    run_jobs: RunJobs,
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_affise: FakeAffise,
    status: int,
) -> None:
    operator = await connected_operator(log_in, fake_affise)
    fake_affise.fail_next(status)

    await tick(client, run_jobs)

    connection = (await operator.connection("cartup")).json()
    assert connection["status"] == "active"
    assert connection["last_checked_at"] is None
    assert alerts(fake_telegram) == []


async def test_a_new_key_after_an_expiry_makes_the_connection_active_again(
    log_in: LogIn, fake_affise: FakeAffise
) -> None:
    operator = await connected_operator(log_in, fake_affise)
    fake_affise.revoke_key()
    await operator.test_connection("cartup")
    fake_affise.issue_key(OTHER_API_KEY)

    saved = await operator.connect("cartup", OTHER_API_KEY)
    tested = (await operator.test_connection("cartup")).json()

    assert saved.json()["status"] == "active"
    assert saved.json()["expired_at"] is None
    assert tested["affiliate_url"] is not None
    assert fake_affise.calls[-1].api_key == OTHER_API_KEY


async def test_disconnecting_cartup_wipes_the_key(
    app: FastAPI, log_in: LogIn, fake_affise: FakeAffise
) -> None:
    operator = await connected_operator(log_in, fake_affise)

    removed = await operator.disconnect("cartup")

    assert removed.status_code == 204
    assert (await operator.connection("cartup")).json()["status"] == "not_connected"
    async with app.state.sessionmaker() as db:
        assert list(await db.scalars(select(MerchantConnection))) == []


async def test_each_operator_has_their_own_cartup_connection(
    log_in: LogIn, fake_affise: FakeAffise
) -> None:
    fake_affise.issue_key(API_KEY, affiliate_id=17)
    fake_affise.issue_key(OTHER_API_KEY, affiliate_id=99)
    first = await log_in(OPERATOR_TELEGRAM_ID)
    second = await log_in(OTHER_OPERATOR_TELEGRAM_ID)
    await first.connect("cartup", API_KEY)
    await second.connect("cartup", OTHER_API_KEY)

    first_link = (await first.test_connection("cartup")).json()["affiliate_url"]
    second_link = (await second.test_connection("cartup")).json()["affiliate_url"]

    assert [(c.api_key, c.affiliate_id) for c in fake_affise.calls] == [
        (API_KEY, 17),
        (OTHER_API_KEY, 99),
    ]
    assert first_link != second_link


async def test_cartup_and_daraz_connections_do_not_touch_each_other(
    log_in: LogIn, fake_affise: FakeAffise, fake_daraz: FakeDaraz
) -> None:
    cookies = {"lzd_sid": "a-daraz-session", "_tb_token_": "a-daraz-token"}
    fake_daraz.log_in(cookies)
    operator = await connected_operator(log_in, fake_affise)
    await operator.connect("daraz", cookie_editor_export(cookies))

    fake_affise.revoke_key()
    await operator.test_connection("cartup")
    daraz = (await operator.test_connection("daraz")).json()
    await operator.disconnect("cartup")

    assert daraz["affiliate_url"] == "https://s.daraz.com.bd/s.AFF1"
    assert (await operator.connection("daraz")).json()["status"] == "active"
    assert (await operator.connection("cartup")).json()["status"] == "not_connected"
    # Each merchant was sent its own credentials only.
    assert all("api-key" not in str(sent) for sent in fake_daraz.sent)


@CHECK_AT_EVERY_TICK
async def test_neither_the_key_nor_the_accounts_personal_data_is_logged(
    client: httpx.AsyncClient,
    run_jobs: RunJobs,
    log_in: LogIn,
    fake_affise: FakeAffise,
    log_lines: LogLines,
) -> None:
    operator = await connected_operator(log_in, fake_affise)
    await operator.test_connection("cartup")
    await tick(client, run_jobs)
    fake_affise.revoke_key()
    await tick(client, run_jobs)

    logged = str(log_lines())

    assert fake_affise.session_checks == [API_KEY, API_KEY]
    assert API_KEY not in logged
    assert PERSONAL_EMAIL not in logged


async def test_forged_cartup_requests_are_refused(log_in: LogIn, fake_affise: FakeAffise) -> None:
    operator = await connected_operator(log_in, fake_affise)

    forged = [
        await operator.http.put("/api/connections/cartup", json={"credentials": OTHER_API_KEY}),
        await operator.http.post("/api/connections/cartup/test"),
        await operator.http.delete("/api/connections/cartup"),
    ]

    assert [r.status_code for r in forged] == [403] * 3
    assert fake_affise.calls == []
    assert (await operator.connection("cartup")).json()["status"] == "active"
