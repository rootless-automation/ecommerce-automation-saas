"""The listener connection in the portal: connect a Telegram account (phone, code, 2FA
password), see its status, disconnect and wipe (sprint 2 ticket 02)."""

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select

from app.listener.mtproto import LoginRefused, Refusal
from app.models import ListenerConnection, ListenerLogin
from tests.conftest import OPERATOR_TELEGRAM_ID, OTHER_OPERATOR_TELEGRAM_ID, LogIn, Portal
from tests.fake_mtproto import FakeMtproto

PHONE = "+8801711000111"
LISTENER_ID = 555_001


def an_account(fake: FakeMtproto, *, password: str | None = None) -> None:
    fake.add_account(PHONE, LISTENER_ID, "Deal Watcher", username="dealwatcher", password=password)


async def connect(operator: Portal, fake: FakeMtproto, *, phone: str = PHONE) -> httpx.Response:
    started = await operator.listener_step("login", phone=phone)
    assert started.status_code == 200, started.text
    return await operator.listener_step("login/code", code=fake.code_for(phone))


def assert_no_session(fake: FakeMtproto, *responses: httpx.Response) -> None:
    for response in responses:
        for session in fake.sessions:
            assert session not in response.text


async def test_without_an_account_the_listener_is_not_connected(log_in: LogIn) -> None:
    operator = await log_in(OPERATOR_TELEGRAM_ID)

    listener = await operator.listener()

    assert listener["status"] == "not_connected"
    assert listener["account"] is None
    assert listener["login"] is None


async def test_phone_then_code_connects_the_account(
    log_in: LogIn, fake_mtproto: FakeMtproto
) -> None:
    an_account(fake_mtproto)
    operator = await log_in(OPERATOR_TELEGRAM_ID)

    started = await operator.listener_step("login", phone="+880 1711-000111")
    assert started.json()["login"]["step"] == "code"
    assert started.json()["login"]["phone"] == PHONE
    connected = await operator.listener_step("login/code", code=fake_mtproto.code_for(PHONE))

    assert connected.status_code == 200, connected.text
    listener = connected.json()
    assert listener["status"] == "active"
    assert listener["account"] == {
        "telegram_user_id": LISTENER_ID,
        "name": "Deal Watcher",
        "username": "dealwatcher",
    }
    assert listener["connected_at"]
    assert listener["last_post_at"] is None
    assert listener["login"] is None
    assert fake_mtproto.signed_in_sessions()
    assert_no_session(fake_mtproto, started, connected, await operator.http.get("/api/listener"))


async def test_the_session_is_stored_encrypted(
    app: FastAPI, log_in: LogIn, fake_mtproto: FakeMtproto
) -> None:
    an_account(fake_mtproto)
    operator = await log_in(OPERATOR_TELEGRAM_ID)

    await connect(operator, fake_mtproto)

    [session] = fake_mtproto.signed_in_sessions()
    async with app.state.sessionmaker() as db:
        secret = await db.scalar(select(ListenerConnection.secret))
    assert secret is not None
    assert session.encode() not in secret


async def test_an_account_with_2fa_asks_for_the_password(
    log_in: LogIn, fake_mtproto: FakeMtproto
) -> None:
    an_account(fake_mtproto, password="correct horse")
    operator = await log_in(OPERATOR_TELEGRAM_ID)

    after_code = await connect(operator, fake_mtproto)
    wrong = await operator.listener_step("login/password", password="wrong horse")
    right = await operator.listener_step("login/password", password="correct horse")

    assert after_code.json()["status"] == "not_connected"
    assert after_code.json()["login"]["step"] == "password"
    assert wrong.status_code == 422
    assert "password is wrong" in wrong.json()["detail"]
    assert "wrong horse" not in wrong.text
    assert right.status_code == 200, right.text
    assert right.json()["status"] == "active"
    assert_no_session(fake_mtproto, after_code, wrong, right)


async def test_a_wrong_code_can_be_corrected(log_in: LogIn, fake_mtproto: FakeMtproto) -> None:
    an_account(fake_mtproto)
    operator = await log_in(OPERATOR_TELEGRAM_ID)
    await operator.listener_step("login", phone=PHONE)

    wrong = await operator.listener_step("login/code", code="00000")
    right = await operator.listener_step("login/code", code=fake_mtproto.code_for(PHONE))

    assert wrong.status_code == 422
    assert "code is wrong" in wrong.json()["detail"]
    assert (await operator.listener())["status"] == "active"
    assert right.status_code == 200


async def test_an_expired_code_means_starting_again(
    log_in: LogIn, fake_mtproto: FakeMtproto
) -> None:
    an_account(fake_mtproto)
    operator = await log_in(OPERATOR_TELEGRAM_ID)
    await operator.listener_step("login", phone=PHONE)
    fake_mtproto.expire_codes()

    expired = await operator.listener_step("login/code", code="12345")
    again = await operator.listener_step("login/code", code="12345")

    assert expired.status_code == 422
    assert "expired" in expired.json()["detail"]
    assert (await operator.listener())["login"] is None
    assert again.status_code == 409


@pytest.mark.settings(listener_login_seconds=0)
async def test_an_unfinished_login_runs_out_of_time(
    log_in: LogIn, fake_mtproto: FakeMtproto
) -> None:
    an_account(fake_mtproto)
    operator = await log_in(OPERATOR_TELEGRAM_ID)
    await operator.listener_step("login", phone=PHONE)

    late = await operator.listener_step("login/code", code=fake_mtproto.code_for(PHONE))

    assert late.status_code == 409
    assert "phone number again" in late.json()["detail"]
    assert (await operator.listener())["status"] == "not_connected"


async def test_a_code_without_a_login_is_refused(log_in: LogIn) -> None:
    operator = await log_in(OPERATOR_TELEGRAM_ID)

    code = await operator.listener_step("login/code", code="12345")
    password = await operator.listener_step("login/password", password="x")

    assert code.status_code == 409
    assert password.status_code == 409


async def test_a_login_can_be_cancelled(
    app: FastAPI, log_in: LogIn, fake_mtproto: FakeMtproto
) -> None:
    an_account(fake_mtproto)
    operator = await log_in(OPERATOR_TELEGRAM_ID)
    await operator.listener_step("login", phone=PHONE)

    cancelled = await operator.cancel_listener_login()

    assert cancelled.status_code == 204
    assert (await operator.listener())["login"] is None
    async with app.state.sessionmaker() as db:
        assert await db.scalar(select(ListenerLogin)) is None


@pytest.mark.parametrize(
    ("phone", "status", "detail"),
    [
        ("not a phone", 422, "international format"),
        ("+8801999999999", 422, "No Telegram account"),
    ],
)
async def test_a_phone_telegram_cant_use_is_refused(
    log_in: LogIn, fake_mtproto: FakeMtproto, phone: str, status: int, detail: str
) -> None:
    an_account(fake_mtproto)
    operator = await log_in(OPERATOR_TELEGRAM_ID)

    started = await operator.listener_step("login", phone=phone)

    assert started.status_code == status
    assert detail in started.json()["detail"]
    assert (await operator.listener())["login"] is None


async def test_telegram_asking_to_wait_is_passed_on(
    log_in: LogIn, fake_mtproto: FakeMtproto
) -> None:
    an_account(fake_mtproto)
    operator = await log_in(OPERATOR_TELEGRAM_ID)
    fake_mtproto.next_refusals.append(LoginRefused(Refusal.FLOOD_WAIT, wait_seconds=420))

    started = await operator.listener_step("login", phone=PHONE)

    assert started.status_code == 422
    assert "wait 420 s" in started.json()["detail"]


async def test_telegram_out_of_reach_is_said_plainly(
    log_in: LogIn, fake_mtproto: FakeMtproto
) -> None:
    an_account(fake_mtproto)
    operator = await log_in(OPERATOR_TELEGRAM_ID)
    fake_mtproto.unreachable = True

    started = await operator.listener_step("login", phone=PHONE)

    assert started.status_code == 502
    assert "try again" in started.json()["detail"]


async def test_without_a_telegram_app_the_server_says_so(
    log_in: LogIn, fake_mtproto: FakeMtproto
) -> None:
    an_account(fake_mtproto)
    operator = await log_in(OPERATOR_TELEGRAM_ID)
    fake_mtproto.configured = False

    started = await operator.listener_step("login", phone=PHONE)

    assert started.status_code == 503
    assert "app ID and hash" in started.json()["detail"]


async def test_one_account_listens_for_one_operator_only(
    log_in: LogIn, fake_mtproto: FakeMtproto
) -> None:
    an_account(fake_mtproto)
    first = await log_in(OPERATOR_TELEGRAM_ID)
    second = await log_in(OTHER_OPERATOR_TELEGRAM_ID)
    await connect(first, fake_mtproto)
    [first_session] = fake_mtproto.signed_in_sessions()

    refused = await connect(second, fake_mtproto)

    assert refused.status_code == 409
    assert "another operator" in refused.json()["detail"]
    assert (await second.listener())["status"] == "not_connected"
    assert (await second.listener())["login"] is None
    # The second operator's new session is ended; the first operator's keeps working.
    assert fake_mtproto.signed_in_sessions() == [first_session]
    assert (await first.listener())["status"] == "active"


async def test_disconnect_logs_the_session_out_and_wipes_it(
    app: FastAPI, log_in: LogIn, fake_mtproto: FakeMtproto
) -> None:
    an_account(fake_mtproto)
    operator = await log_in(OPERATOR_TELEGRAM_ID)
    await connect(operator, fake_mtproto)
    [session] = fake_mtproto.signed_in_sessions()

    disconnected = await operator.disconnect_listener()

    assert disconnected.status_code == 204
    assert fake_mtproto.logged_out == [session]
    assert (await operator.listener())["status"] == "not_connected"
    async with app.state.sessionmaker() as db:
        assert await db.scalar(select(ListenerConnection)) is None


async def test_disconnect_wipes_even_when_telegram_cant_be_reached(
    log_in: LogIn, fake_mtproto: FakeMtproto
) -> None:
    an_account(fake_mtproto)
    operator = await log_in(OPERATOR_TELEGRAM_ID)
    await connect(operator, fake_mtproto)
    fake_mtproto.unreachable = True

    disconnected = await operator.disconnect_listener()

    assert disconnected.status_code == 204
    assert (await operator.listener())["status"] == "not_connected"


async def test_connecting_another_account_logs_the_old_one_out(
    log_in: LogIn, fake_mtproto: FakeMtproto
) -> None:
    an_account(fake_mtproto)
    fake_mtproto.add_account("+8801711000222", 555_002, "Spare Account")
    operator = await log_in(OPERATOR_TELEGRAM_ID)
    await connect(operator, fake_mtproto)
    [old_session] = fake_mtproto.signed_in_sessions()

    switched = await connect(operator, fake_mtproto, phone="+8801711000222")

    assert switched.json()["account"]["telegram_user_id"] == 555_002
    assert fake_mtproto.logged_out == [old_session]


async def test_operators_see_and_change_only_their_own_listener(
    log_in: LogIn, fake_mtproto: FakeMtproto
) -> None:
    an_account(fake_mtproto)
    first = await log_in(OPERATOR_TELEGRAM_ID)
    second = await log_in(OTHER_OPERATOR_TELEGRAM_ID)
    await connect(first, fake_mtproto)

    seen_by_second = await second.listener()
    await second.disconnect_listener()

    assert seen_by_second["status"] == "not_connected"
    assert fake_mtproto.logged_out == []
    assert (await first.listener())["status"] == "active"


async def test_login_steps_need_the_csrf_token(log_in: LogIn, fake_mtproto: FakeMtproto) -> None:
    an_account(fake_mtproto)
    operator = await log_in(OPERATOR_TELEGRAM_ID)

    started = await operator.http.post("/api/listener/login", json={"phone": PHONE})
    disconnected = await operator.http.delete("/api/listener")

    assert started.status_code == 403
    assert disconnected.status_code == 403
    assert fake_mtproto.sessions == {}


async def test_health_lists_each_operators_listener(
    client: httpx.AsyncClient, log_in: LogIn, fake_mtproto: FakeMtproto
) -> None:
    an_account(fake_mtproto)
    first = await log_in(OPERATOR_TELEGRAM_ID)
    await log_in(OTHER_OPERATOR_TELEGRAM_ID)
    await connect(first, fake_mtproto)
    await fake_mtproto.wait_listening(PHONE)

    health = (await client.get("/health")).json()

    listeners = sorted((found["status"], found["listening"]) for found in health["listeners"])
    assert listeners == [("active", True), ("not_connected", False)]


async def test_the_real_adapter_without_a_telegram_app_refuses_before_calling_telegram() -> None:
    from app.listener.mtproto import MtprotoUnavailable
    from app.listener.telethon_mtproto import TelethonMtproto

    with pytest.raises(MtprotoUnavailable):
        await TelethonMtproto(None, "", timeout_seconds=1).send_code(PHONE)


async def test_another_operators_own_account_cant_be_a_listener(
    log_in: LogIn, fake_mtproto: FakeMtproto
) -> None:
    # The second operator's own Telegram account: its forwards are theirs.
    fake_mtproto.add_account(PHONE, OTHER_OPERATOR_TELEGRAM_ID, "Other Operator")
    first = await log_in(OPERATOR_TELEGRAM_ID)
    await log_in(OTHER_OPERATOR_TELEGRAM_ID)

    refused = await connect(first, fake_mtproto)

    assert refused.status_code == 409
    assert "another operator" in refused.json()["detail"]
