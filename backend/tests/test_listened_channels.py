"""Choosing listened channels: the channels and groups the operator's listener account has
joined, with listening switched on per channel and an approval mode (sprint 2 ticket 03)."""

from typing import Any

from app.listener.mtproto import ChatKind
from tests.conftest import OPERATOR_TELEGRAM_ID, OTHER_OPERATOR_TELEGRAM_ID, LogIn, Portal
from tests.fake_mtproto import FakeMtproto
from tests.fake_telegram import FakeTelegram

PHONE = "+8801711000111"
OTHER_PHONE = "+8801711000222"
DEALS_BD = -1001000000001
GADGET_DEALS = -1001000000002
DEAL_HUNTERS_GROUP = -1001000000003
FAMILY_GROUP = -400000001
MY_CHANNEL = -1001999999999


async def connected(
    log_in: LogIn,
    fake: FakeMtproto,
    *,
    phone: str = PHONE,
    operator: int = OPERATOR_TELEGRAM_ID,
    telegram_user_id: int = 555_001,
) -> Portal:
    fake.add_account(phone, telegram_user_id, f"Listener {telegram_user_id}")
    portal = await log_in(operator)
    await portal.listener_step("login", phone=phone)
    done = await portal.listener_step("login/code", code=fake.code_for(phone))
    assert done.json()["status"] == "active", done.text
    return portal


def source_channels(fake: FakeMtproto, phone: str = PHONE) -> None:
    fake.join(phone, DEALS_BD, "Deals BD", username="dealsbd")
    fake.join(phone, GADGET_DEALS, "Gadget Deals")
    fake.join(phone, DEAL_HUNTERS_GROUP, "Deal Hunters", kind=ChatKind.GROUP)
    fake.join(phone, FAMILY_GROUP, "Family", kind=ChatKind.GROUP)
    fake.join(phone, 777_000, "Telegram", kind=ChatKind.PRIVATE)


async def listed(portal: Portal) -> list[dict[str, Any]]:
    response = await portal.listened_channels()
    assert response.status_code == 200, response.text
    channels: list[dict[str, Any]] = response.json()["channels"]
    return channels


def by_id(channels: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    return {c["chat_id"]: c for c in channels}


async def test_lists_the_channels_and_groups_the_account_joined_all_off(
    log_in: LogIn, fake_mtproto: FakeMtproto
) -> None:
    operator = await connected(log_in, fake_mtproto)
    source_channels(fake_mtproto)

    channels = by_id(await listed(operator))

    # Private chats with people or bots are never offered.
    assert set(channels) == {DEALS_BD, GADGET_DEALS, DEAL_HUNTERS_GROUP, FAMILY_GROUP}
    assert channels[DEALS_BD] == {
        "chat_id": DEALS_BD,
        "title": "Deals BD",
        "username": "dealsbd",
        "kind": "channel",
        "joined": True,
        "role": "guest",
        "listening": False,
        "approval_mode": "manual",
        "protected": False,
        "copy_protected": False,
    }
    assert channels[DEAL_HUNTERS_GROUP]["kind"] == "group"
    assert not any(c["listening"] for c in channels.values())


async def test_a_chat_the_account_created_is_marked_owner_any_other_guest(
    log_in: LogIn, fake_mtproto: FakeMtproto
) -> None:
    operator = await connected(log_in, fake_mtproto)
    source_channels(fake_mtproto)
    fake_mtproto.join(PHONE, MY_CHANNEL, "My Deals", owner=True)
    fake_mtproto.join(PHONE, -1001888888888, "My Group", kind=ChatKind.GROUP, owner=True)

    channels = by_id(await listed(operator))

    # Owner means creator only: being an admin, or a subscriber, is being a guest.
    assert channels[MY_CHANNEL]["role"] == "owner"
    assert channels[-1001888888888]["role"] == "owner"
    assert channels[DEALS_BD]["role"] == "guest"
    assert channels[DEAL_HUNTERS_GROUP]["role"] == "guest"


async def test_switching_listening_on_and_off_is_kept(
    log_in: LogIn, fake_mtproto: FakeMtproto
) -> None:
    operator = await connected(log_in, fake_mtproto)
    source_channels(fake_mtproto)

    on = await operator.set_listened_channel(DEALS_BD, listening=True)
    after_on = by_id(await listed(operator))
    off = await operator.set_listened_channel(DEALS_BD, listening=False)
    after_off = by_id(await listed(operator))

    assert on.status_code == 200, on.text
    assert on.json()["listening"] is True
    assert after_on[DEALS_BD]["listening"] is True
    assert after_on[GADGET_DEALS]["listening"] is False
    assert off.json()["listening"] is False
    assert after_off[DEALS_BD]["listening"] is False


async def test_the_approval_mode_is_kept_and_defaults_to_manual(
    log_in: LogIn, fake_mtproto: FakeMtproto
) -> None:
    operator = await connected(log_in, fake_mtproto)
    source_channels(fake_mtproto)

    auto = await operator.set_listened_channel(GADGET_DEALS, approval_mode="auto_when_clean")
    unknown = await operator.set_listened_channel(GADGET_DEALS, approval_mode="yolo")
    channels = by_id(await listed(operator))

    assert auto.status_code == 200, auto.text
    assert channels[GADGET_DEALS]["approval_mode"] == "auto_when_clean"
    # Setting the mode doesn't switch listening on.
    assert channels[GADGET_DEALS]["listening"] is False
    assert channels[DEALS_BD]["approval_mode"] == "manual"
    assert unknown.status_code == 422


async def test_own_destination_channels_are_not_offered(
    log_in: LogIn, fake_mtproto: FakeMtproto, fake_telegram: FakeTelegram
) -> None:
    operator = await connected(log_in, fake_mtproto)
    source_channels(fake_mtproto)
    fake_mtproto.join(PHONE, MY_CHANNEL, "My Deals")
    fake_telegram.add_channel(MY_CHANNEL, title="My Deals", username="mydeals")
    fake_telegram.set_member(MY_CHANNEL, fake_telegram.bot_id, "administrator")
    fake_telegram.set_member(MY_CHANNEL, OPERATOR_TELEGRAM_ID, "creator")
    registered = await operator.register("@mydeals")
    assert registered.status_code == 201, registered.text

    channels = by_id(await listed(operator))
    switched = await operator.set_listened_channel(MY_CHANNEL, listening=True)

    assert MY_CHANNEL not in channels
    assert switched.status_code == 409
    assert "destination" in switched.json()["detail"]


async def test_registering_a_listened_channel_as_a_destination_stops_listening_to_it(
    log_in: LogIn, fake_mtproto: FakeMtproto, fake_telegram: FakeTelegram
) -> None:
    operator = await connected(log_in, fake_mtproto)
    source_channels(fake_mtproto)
    fake_mtproto.join(PHONE, MY_CHANNEL, "My Deals")
    await operator.set_listened_channel(MY_CHANNEL, listening=True)
    fake_telegram.add_channel(MY_CHANNEL, title="My Deals", username="mydeals")
    fake_telegram.set_member(MY_CHANNEL, fake_telegram.bot_id, "administrator")
    fake_telegram.set_member(MY_CHANNEL, OPERATOR_TELEGRAM_ID, "creator")

    registered = await operator.register("@mydeals")
    await operator.remove((await operator.channels())[0]["id"])
    channel = by_id(await listed(operator))[MY_CHANNEL]

    assert registered.status_code == 201, registered.text
    # Listed again once it's no longer a destination, and off.
    assert channel["listening"] is False


async def test_a_new_title_on_refresh_keeps_the_switch(
    log_in: LogIn, fake_mtproto: FakeMtproto
) -> None:
    operator = await connected(log_in, fake_mtproto)
    source_channels(fake_mtproto)
    await operator.set_listened_channel(DEALS_BD, listening=True)
    fake_mtproto.rename(PHONE, DEALS_BD, "Deals Bangladesh", username="dealsbangladesh")

    channel = by_id(await listed(operator))[DEALS_BD]

    assert channel["title"] == "Deals Bangladesh"
    assert channel["username"] == "dealsbangladesh"
    assert channel["listening"] is True


async def test_a_channel_the_account_left_is_listed_as_not_joined(
    log_in: LogIn, fake_mtproto: FakeMtproto
) -> None:
    operator = await connected(log_in, fake_mtproto)
    source_channels(fake_mtproto)
    await operator.set_listened_channel(DEALS_BD, listening=True)
    fake_mtproto.leave(PHONE, DEALS_BD)

    channel = by_id(await listed(operator))[DEALS_BD]
    switched_on_again = await operator.set_listened_channel(DEALS_BD, listening=True)
    switched_off = await operator.set_listened_channel(DEALS_BD, listening=False)

    assert channel["joined"] is False
    # Telegram doesn't say what the account was in a chat it left.
    assert channel["role"] is None
    assert channel["title"] == "Deals BD"
    # Not listened to any more: rejoining takes switching it on again.
    assert channel["listening"] is False
    assert switched_on_again.status_code == 409
    assert "not in this channel" in switched_on_again.json()["detail"]
    assert switched_off.status_code == 200
    assert switched_off.json()["listening"] is False


async def test_a_chat_the_account_isnt_in_cant_be_switched_on(
    log_in: LogIn, fake_mtproto: FakeMtproto
) -> None:
    operator = await connected(log_in, fake_mtproto)
    source_channels(fake_mtproto)

    response = await operator.set_listened_channel(-1001555555555, listening=True)

    assert response.status_code == 404


async def test_without_a_listener_connection_there_is_no_list(log_in: LogIn) -> None:
    operator = await log_in(OPERATOR_TELEGRAM_ID)

    response = await operator.listened_channels()

    assert response.status_code == 409
    assert "Connect" in response.json()["detail"]


async def test_a_session_that_stopped_working_asks_to_log_in_again(
    log_in: LogIn, fake_mtproto: FakeMtproto
) -> None:
    operator = await connected(log_in, fake_mtproto)
    source_channels(fake_mtproto)
    fake_mtproto.end_sessions()

    response = await operator.listened_channels()
    listener = await operator.listener()

    assert response.status_code == 409
    assert "log in again" in response.json()["detail"].lower()
    # The card offers Reconnect instead of the list.
    assert listener["status"] == "expired"
    assert listener["expired_at"]
    # What happened (the card and the alert say what to do).
    assert "ended this account's session" in listener["last_error"]


async def test_operators_see_and_change_only_their_own_channels(
    log_in: LogIn, fake_mtproto: FakeMtproto
) -> None:
    first = await connected(log_in, fake_mtproto)
    source_channels(fake_mtproto)
    second = await connected(
        log_in,
        fake_mtproto,
        phone=OTHER_PHONE,
        operator=OTHER_OPERATOR_TELEGRAM_ID,
        telegram_user_id=555_002,
    )
    fake_mtproto.join(OTHER_PHONE, DEALS_BD, "Deals BD", username="dealsbd")
    await first.set_listened_channel(DEALS_BD, listening=True)

    seen_by_second = by_id(await listed(second))
    not_theirs = await second.set_listened_channel(GADGET_DEALS, listening=True)

    assert set(seen_by_second) == {DEALS_BD}
    assert seen_by_second[DEALS_BD]["listening"] is False
    assert not_theirs.status_code == 404
    assert by_id(await listed(first))[GADGET_DEALS]["listening"] is False


async def test_switching_needs_the_csrf_token(log_in: LogIn, fake_mtproto: FakeMtproto) -> None:
    operator = await connected(log_in, fake_mtproto)
    source_channels(fake_mtproto)

    response = await operator.http.put(
        f"/api/listener/channels/{DEALS_BD}", json={"listening": True}
    )

    assert response.status_code == 403
    assert not by_id(await listed(operator))[DEALS_BD]["listening"]


async def test_the_list_is_read_fresh_from_telegram(
    log_in: LogIn, fake_mtproto: FakeMtproto
) -> None:
    operator = await connected(log_in, fake_mtproto)
    before = await listed(operator)
    fake_mtproto.join(PHONE, DEALS_BD, "Deals BD")

    after = by_id(await listed(operator))

    assert before == []
    assert DEALS_BD in after
