"""Protected channels (ADR-0013): a channel whose owner has "Restrict saving content" on
can't be forwarded from. Its posts reach the bot as copies, sent by the listener account
as replies to a marker message, and only while the operator has switched Copy protected
posts on for that channel (.scratch/protected-channels/, tickets 02 to 04)."""

import time
from typing import Any

import pytest
from fastapi import FastAPI
from sqlalchemy import text

from app.listener.mtproto import CannotCopy, CopyProblem, LoginRefused, Refusal
from tests.conftest import (
    OPERATOR_TELEGRAM_ID,
    LogIn,
    Portal,
    RunJobs,
    Webhook,
    master_channel_of,
)
from tests.fake_mtproto import FakeMtproto, FakePost
from tests.fake_telegram import FakeTelegram
from tests.test_listened_posts import (
    DEALS_BD,
    GADGET_DEALS,
    LISTENER_ID,
    PHONE,
    PRODUCT,
    daraz_post,
    deliver,
    listening,
)

pytestmark = pytest.mark.settings(telegram_bot_username="helper_test_bot")

MASTER = master_channel_of(OPERATOR_TELEGRAM_ID)
SHOP_BUTTON = [[{"text": "Buy now", "url": PRODUCT}]]


async def copying(log_in: LogIn, fake: FakeMtproto, chat_id: int = DEALS_BD) -> Portal:
    """An operator listening to a protected channel with Copy protected posts on."""
    fake.protected.add(chat_id)
    operator = await listening(log_in, fake, channels=(chat_id,))
    switched = await operator.set_listened_channel(chat_id, copy_protected=True)
    assert switched.status_code == 200, switched.text
    return operator


async def channel(operator: Portal, chat_id: int = DEALS_BD) -> dict[str, Any]:
    listed = (await operator.listened_channels()).json()
    found: dict[str, Any] = next(c for c in listed["channels"] if c["chat_id"] == chat_id)
    return found


def sent_to(fake: FakeTelegram, chat_id: int) -> list[str]:
    return [p["text"] for p in fake.posts("sendMessage") if p["chat_id"] == chat_id]


def notes(fake: FakeTelegram) -> list[str]:
    """What the bot said in the master channel that is not a draft's post."""
    return [t for t in sent_to(fake, MASTER) if t.startswith("Skipped")]


# The mark and the switch (ticket 02)


async def test_a_protected_channel_is_listed_as_protected_with_copying_off(
    log_in: LogIn, fake_mtproto: FakeMtproto
) -> None:
    fake_mtproto.protected.add(DEALS_BD)
    operator = await listening(log_in, fake_mtproto, channels=())

    listed = (await operator.listened_channels()).json()

    assert listed["copy_available"] is True
    found = {c["chat_id"]: c for c in listed["channels"]}
    assert (found[DEALS_BD]["protected"], found[DEALS_BD]["copy_protected"]) == (True, False)
    assert found[GADGET_DEALS]["protected"] is False


async def test_a_protected_channel_is_not_picked_up_until_copying_is_switched_on(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    fake_mtproto.protected.add(DEALS_BD)
    operator = await listening(log_in, fake_mtproto)

    await fake_mtproto.post(DEALS_BD, daraz_post(10))
    await run_jobs()

    assert fake_mtproto.forwards == []
    # Switching listening on for it was the operator's own doing: no alert.
    assert sent_to(fake_telegram, OPERATOR_TELEGRAM_ID) == []

    await operator.set_listened_channel(DEALS_BD, copy_protected=True)
    await fake_mtproto.post(DEALS_BD, daraz_post(11))
    await deliver(fake_mtproto, send_update, run_jobs)

    # Only the post made after: the earlier one counted as seen.
    [copy] = fake_mtproto.forwards
    assert [p.message_id for p in copy.posts] == [11]
    assert len(fake_telegram.review_summaries()) == 1


async def test_a_listened_channel_that_becomes_protected_stops_being_picked_up_with_one_alert(
    log_in: LogIn, fake_mtproto: FakeMtproto, fake_telegram: FakeTelegram, run_jobs: RunJobs
) -> None:
    operator = await listening(log_in, fake_mtproto)

    fake_mtproto.protect(DEALS_BD)
    await fake_mtproto.post(DEALS_BD, daraz_post(10))
    await fake_mtproto.post(DEALS_BD, daraz_post(11))
    await run_jobs()

    assert fake_mtproto.forwards == []
    [alert] = sent_to(fake_telegram, OPERATOR_TELEGRAM_ID)
    assert "Deals BD" in alert and "Copy protected posts" in alert
    found = await channel(operator)
    assert (found["listening"], found["protected"], found["copy_protected"]) == (
        True,
        True,
        False,
    )


async def test_a_refused_forward_marks_the_channel_protected_when_telegram_had_not_said(
    log_in: LogIn, fake_mtproto: FakeMtproto, fake_telegram: FakeTelegram, run_jobs: RunJobs
) -> None:
    operator = await listening(log_in, fake_mtproto)
    fake_mtproto.posts_say_protected = False

    fake_mtproto.protect(DEALS_BD)
    await fake_mtproto.post(DEALS_BD, daraz_post(10))
    await fake_mtproto.post(DEALS_BD, daraz_post(11))
    await run_jobs()

    assert fake_mtproto.forwards == []
    assert len(sent_to(fake_telegram, OPERATOR_TELEGRAM_ID)) == 1
    assert (await channel(operator))["protected"] is True


async def test_a_channel_that_is_no_longer_protected_is_forwarded_from_again(
    log_in: LogIn, fake_mtproto: FakeMtproto, run_jobs: RunJobs
) -> None:
    operator = await copying(log_in, fake_mtproto)

    fake_mtproto.protect(DEALS_BD, on=False)
    await fake_mtproto.post(DEALS_BD, daraz_post(10))

    [forward] = fake_mtproto.forwards
    assert forward.marker_text is None
    found = await channel(operator)
    # The choice is kept, in case protection comes back.
    assert (found["protected"], found["copy_protected"]) == (False, True)


async def test_copying_cannot_be_switched_on_for_a_channel_that_is_not_protected(
    log_in: LogIn, fake_mtproto: FakeMtproto
) -> None:
    operator = await listening(log_in, fake_mtproto)

    refused = await operator.set_listened_channel(DEALS_BD, copy_protected=True)

    assert refused.status_code == 409
    assert "not protected" in refused.json()["detail"]


@pytest.mark.settings(telegram_bot_username="helper_test_bot", listener_copy_protected=False)
async def test_the_system_owner_can_switch_copying_off_for_everyone(
    app: FastAPI, log_in: LogIn, fake_mtproto: FakeMtproto, run_jobs: RunJobs
) -> None:
    fake_mtproto.protected.add(DEALS_BD)
    operator = await listening(log_in, fake_mtproto)
    # The operator's choice from before copying was switched off.
    async with app.state.sessionmaker() as db:
        await db.execute(text("UPDATE listened_channels SET copy_protected = true"))
        await db.commit()

    listed = (await operator.listened_channels()).json()
    refused = await operator.set_listened_channel(DEALS_BD, copy_protected=True)
    await fake_mtproto.post(DEALS_BD, daraz_post(10))

    assert listed["copy_available"] is False
    assert refused.status_code == 409
    assert fake_mtproto.forwards == []
    # Kept, for when copying is switched on again.
    assert (await channel(operator))["copy_protected"] is True


# The copy (ticket 03)


async def test_a_post_in_a_protected_channel_is_copied_and_becomes_a_draft_from_that_channel(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await copying(log_in, fake_mtproto)

    await fake_mtproto.post(DEALS_BD, daraz_post(10))
    [copy] = fake_mtproto.forwards
    await deliver(fake_mtproto, send_update, run_jobs)

    assert copy.to == "helper_test_bot" and copy.marker_text is not None
    [summary] = fake_telegram.review_summaries()
    assert summary.payload["chat_id"] == MASTER
    assert "From Deals BD" in summary.payload["text"]
    assert any(PRODUCT in t for t in sent_to(fake_telegram, MASTER))
    # The marker and the copy are gone from the listener's chat with the bot.
    assert {m for _, m in fake_mtproto.deleted_own} == {copy.marker_id, *copy.forwarded_ids}


async def test_a_copied_photo_post_keeps_its_photo_and_its_url_button(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await copying(log_in, fake_mtproto)

    await fake_mtproto.post(
        DEALS_BD, FakePost(10, text="Air fryer deal", photo="photo-a", buttons=SHOP_BUTTON)
    )
    await deliver(fake_mtproto, send_update, run_jobs)

    [preview] = [p for p in fake_telegram.posts("sendPhoto") if p["chat_id"] == MASTER]
    assert preview["photo"] == "photo-a"
    [[button]] = preview["reply_markup"]["inline_keyboard"]
    assert button["text"] == "Buy now"


async def test_a_copied_album_becomes_one_draft_with_every_item(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await copying(log_in, fake_mtproto)

    await fake_mtproto.post(
        DEALS_BD,
        daraz_post(20, photo="photo-a"),
        FakePost(21, photo="photo-b"),
        FakePost(22, photo="photo-c"),
    )
    [copy] = fake_mtproto.forwards
    await deliver(fake_mtproto, send_update, run_jobs)

    [summary] = fake_telegram.review_summaries()
    assert "From Deals BD" in summary.payload["text"]
    [album] = fake_telegram.calls("sendMediaGroup")
    assert [m["media"] for m in album["media"]] == ["photo-a", "photo-b", "photo-c"]
    assert {m for _, m in fake_mtproto.deleted_own} == {copy.marker_id, *copy.forwarded_ids}


async def test_a_copied_post_loses_its_source_channels_own_link(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await copying(log_in, fake_mtproto)
    body = f"Air fryer deal {PRODUCT}\nMore deals: https://t.me/dealsbd"
    link_at = body.index("https://t.me")

    await fake_mtproto.post(
        DEALS_BD,
        FakePost(
            10,
            text=body,
            entities=[
                {"type": "url", "offset": 15, "length": len(PRODUCT)},
                {"type": "url", "offset": link_at, "length": len("https://t.me/dealsbd")},
            ],
        ),
    )
    await deliver(fake_mtproto, send_update, run_jobs)

    [summary] = fake_telegram.review_summaries()
    [preview] = [t for t in sent_to(fake_telegram, MASTER) if PRODUCT in t]
    assert "t.me/dealsbd" not in preview
    # The source's own link is taken out without being counted as a social link.
    assert "social media link" not in summary.payload["text"]


async def test_only_a_reply_to_a_pickups_marker_gets_in_without_being_a_forward(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await copying(log_in, fake_mtproto)
    listener = {
        "chat": {"id": LISTENER_ID, "type": "private"},
        "from": {"id": LISTENER_ID, "is_bot": False, "first_name": "Listener"},
        "date": 1764300000,
    }
    typed = {**listener, "message_id": 1, "text": f"look {PRODUCT}"}
    reply_to_chatter = {**typed, "message_id": 2, "reply_to_message": {**typed}}
    unknown_marker = {**listener, "message_id": 3, "text": '#pickup {"token":"nope","buttons":[]}'}
    reply_to_unknown = {**typed, "message_id": 4, "reply_to_message": unknown_marker}

    for number, message in enumerate([typed, reply_to_chatter, unknown_marker, reply_to_unknown]):
        response = await send_update({"update_id": 7000 + number, "message": message})
        assert response.status_code == 200
    await run_jobs()

    assert fake_telegram.review_summaries() == []
    assert sent_to(fake_telegram, MASTER) == []


async def test_a_copy_delivered_twice_becomes_one_draft(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await copying(log_in, fake_mtproto)

    await fake_mtproto.post(DEALS_BD, daraz_post(10))
    [copy] = fake_mtproto.forwards
    updates = fake_mtproto.bot_updates(copy)
    for update in [*updates, *updates]:
        assert (await send_update(update)).status_code == 200
    await run_jobs()

    assert len(fake_telegram.review_summaries()) == 1


async def test_a_protected_post_missed_while_offline_is_copied_in_catch_up(
    log_in: LogIn, fake_mtproto: FakeMtproto
) -> None:
    await copying(log_in, fake_mtproto)

    await fake_mtproto.drop_connection(PHONE)
    fake_mtproto.post_unheard(DEALS_BD, daraz_post(10, date=int(time.time()) - 60))
    await fake_mtproto.wait_listening(PHONE)

    [copy] = fake_mtproto.forwards
    assert copy.marker_text is not None and [p.message_id for p in copy.posts] == [10]


async def test_a_channel_found_protected_by_its_refused_forward_is_copied_at_once(
    app: FastAPI, log_in: LogIn, fake_mtproto: FakeMtproto, run_jobs: RunJobs
) -> None:
    await listening(log_in, fake_mtproto)
    fake_mtproto.posts_say_protected = False
    # The operator agreed to copying while the channel was protected earlier.
    async with app.state.sessionmaker() as db:
        await db.execute(text("UPDATE listened_channels SET copy_protected = true"))
        await db.commit()

    fake_mtproto.protect(DEALS_BD)
    await fake_mtproto.post(DEALS_BD, daraz_post(10))

    [copy] = fake_mtproto.forwards
    assert copy.marker_text is not None


# What can't be copied (ticket 04)


async def test_a_post_with_a_file_over_the_cap_is_skipped_with_a_note_and_nothing_downloaded(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    run_jobs: RunJobs,
) -> None:
    await copying(log_in, fake_mtproto)

    await fake_mtproto.post(
        DEALS_BD,
        daraz_post(20, photo="photo-a"),
        FakePost(21, photo="huge-video", file_size=50 * 1024 * 1024 + 1),
    )
    await run_jobs()

    assert fake_mtproto.forwards == [] and fake_mtproto.downloaded == []
    assert notes(fake_telegram) == [
        "Skipped a post from Deals BD: it has a file over 50 MB, which is not copied from a "
        "protected channel.\nhttps://t.me/dealsbd/20"
    ]


async def test_a_post_too_long_for_the_listener_account_is_skipped_with_a_note(
    log_in: LogIn, fake_mtproto: FakeMtproto, fake_telegram: FakeTelegram, run_jobs: RunJobs
) -> None:
    await copying(log_in, fake_mtproto)
    fake_mtproto.next_copy_failures.append(CannotCopy(CopyProblem.TOO_LONG))

    await fake_mtproto.post(DEALS_BD, daraz_post(10))
    await run_jobs()

    assert fake_mtproto.forwards == []
    [note] = notes(fake_telegram)
    assert "longer than your listener account can send" in note


async def test_a_copy_telegram_refuses_is_skipped_with_the_reason(
    log_in: LogIn, fake_mtproto: FakeMtproto, fake_telegram: FakeTelegram, run_jobs: RunJobs
) -> None:
    await copying(log_in, fake_mtproto)
    fake_mtproto.next_copy_failures.append(LoginRefused(Refusal.OTHER, detail="MEDIA_INVALID"))

    await fake_mtproto.post(DEALS_BD, daraz_post(10))
    await run_jobs()

    [note] = notes(fake_telegram)
    assert "MEDIA_INVALID" in note


async def test_a_copy_that_gets_no_answer_is_tried_three_times_then_skipped(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await copying(log_in, fake_mtproto)
    no_answer = CannotCopy(CopyProblem.NO_ANSWER)

    fake_mtproto.next_copy_failures += [no_answer, no_answer]
    await fake_mtproto.post(DEALS_BD, daraz_post(10))
    await deliver(fake_mtproto, send_update, run_jobs)

    # The third attempt went through.
    assert len(fake_telegram.review_summaries()) == 1
    assert notes(fake_telegram) == []

    fake_mtproto.next_copy_failures += [no_answer, no_answer, no_answer]
    await fake_mtproto.post(DEALS_BD, daraz_post(11))
    await run_jobs()

    assert len(fake_mtproto.forwards) == 1
    [note] = notes(fake_telegram)
    assert "got no answer from Telegram 3 times" in note


async def test_a_skipped_post_is_not_picked_up_again_in_catch_up(
    log_in: LogIn, fake_mtproto: FakeMtproto, fake_telegram: FakeTelegram, run_jobs: RunJobs
) -> None:
    await copying(log_in, fake_mtproto)
    fake_mtproto.next_copy_failures.append(CannotCopy(CopyProblem.TOO_LONG))
    await fake_mtproto.post(DEALS_BD, daraz_post(10, date=int(time.time()) - 60))

    await fake_mtproto.drop_connection(PHONE)
    # Catch-up reads the channel again from before the post.
    await fake_mtproto.wait_listening(PHONE)
    await fake_mtproto.post(DEALS_BD, daraz_post(10, date=int(time.time()) - 60))
    await run_jobs()

    assert fake_mtproto.forwards == []
    assert len(notes(fake_telegram)) == 1


async def test_without_a_master_channel_the_skip_note_is_dropped(
    app: FastAPI,
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    run_jobs: RunJobs,
) -> None:
    await copying(log_in, fake_mtproto)
    async with app.state.sessionmaker() as db:
        await db.execute(text("DELETE FROM master_channels"))
        await db.commit()
    fake_mtproto.next_copy_failures.append(CannotCopy(CopyProblem.TOO_LONG))

    await fake_mtproto.post(DEALS_BD, daraz_post(10))
    await run_jobs()

    assert fake_mtproto.forwards == []
    assert [p for p in fake_telegram.posts("sendMessage") if "Skipped" in p["text"]] == []


async def test_an_unprotected_channel_is_forwarded_from_and_never_copied(
    log_in: LogIn, fake_mtproto: FakeMtproto
) -> None:
    await listening(log_in, fake_mtproto)

    await fake_mtproto.post(DEALS_BD, daraz_post(10))

    [forward] = fake_mtproto.forwards
    assert forward.marker_text is None and fake_mtproto.downloaded == []
