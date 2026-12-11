"""Albums, URL buttons, and reliable delivery (ticket 06)."""

import asyncio
from typing import Any

import pytest

from app.jobs import MAX_RETRIES
from tests.conftest import LogIn, Portal, RunJobs, Webhook, master_channel_of
from tests.fake_telegram import FakeTelegram
from tests.review_helpers import (
    CHANNELS,
    channel_posts,
    forward_and_review,
    operator_with_channels,
    press,
    summary_edits,
)
from tests.updates import forwarded_album, forwarded_post

SHOP_BUTTONS = {
    "inline_keyboard": [
        [{"text": "Buy now", "url": "https://othershop.example/item/123"}],
        [
            {"text": "More deals", "url": "https://othershop.example/deals"},
            # Another bot's button: it would do nothing once republished by this bot.
            {"text": "Vote", "callback_data": "vote:1"},
        ],
    ]
}
URL_BUTTONS = {
    "inline_keyboard": [
        [{"text": "Buy now", "url": "https://othershop.example/item/123"}],
        [{"text": "More deals", "url": "https://othershop.example/deals"}],
    ]
}


async def test_url_buttons_are_shown_in_the_preview_and_published(
    log_in: LogIn, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram
) -> None:
    operator = (await operator_with_channels(log_in, fake_telegram)).telegram_user_id
    summary = await forward_and_review(
        send_update,
        run_jobs,
        fake_telegram,
        forwarded_post(operator, photo_file_ids=["p1"], caption="Deal", reply_markup=SHOP_BUTTONS),
    )
    [preview] = fake_telegram.posts("sendPhoto")

    await press(send_update, summary, "Publish now", presser=operator)
    await run_jobs()

    assert preview["reply_markup"] == URL_BUTTONS
    assert [p["reply_markup"] for p in channel_posts(fake_telegram, "sendPhoto")] == [
        URL_BUTTONS
    ] * len(CHANNELS)


async def test_a_text_post_keeps_its_url_buttons(
    log_in: LogIn, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram
) -> None:
    operator = (await operator_with_channels(log_in, fake_telegram)).telegram_user_id
    summary = await forward_and_review(
        send_update,
        run_jobs,
        fake_telegram,
        forwarded_post(operator, text="Deal", reply_markup=SHOP_BUTTONS),
    )

    await press(send_update, summary, "Publish now", presser=operator)
    await run_jobs()

    assert [p.get("reply_markup") for p in channel_posts(fake_telegram, "sendMessage")] == [
        URL_BUTTONS
    ] * len(CHANNELS)


BOLD_THREE = [{"type": "bold", "offset": 0, "length": 5}]


def album(operator: int, file_ids: list[str]) -> list[dict[str, Any]]:
    return forwarded_album(
        operator, file_ids, captions={0: "Three deals"}, caption_entities={0: BOLD_THREE}
    )


ALBUM_MEDIA = [
    {
        "type": "photo",
        "media": "p1",
        "caption": "Three deals",
        "caption_entities": [{"type": "bold", "offset": 0, "length": 5}],
    },
    {"type": "photo", "media": "p2"},
    {"type": "photo", "media": "p3"},
]


async def test_an_album_becomes_one_draft_published_as_one_media_group_per_channel(
    log_in: LogIn, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram
) -> None:
    operator = (await operator_with_channels(log_in, fake_telegram)).telegram_user_id
    # Telegram may deliver the parts out of order.
    first, second, third = album(operator, ["p1", "p2", "p3"])
    for update in (second, first, third):
        await send_update(update)
    await run_jobs()
    [summary] = fake_telegram.review_summaries()
    previews = fake_telegram.posts("sendMediaGroup")

    await press(send_update, summary, "Publish now", presser=operator)
    await run_jobs()

    assert previews == [{"chat_id": master_channel_of(operator), "media": ALBUM_MEDIA}]
    assert channel_posts(fake_telegram, "sendMediaGroup") == [
        {"chat_id": chat_id, "media": ALBUM_MEDIA} for chat_id in CHANNELS
    ]
    assert fake_telegram.posts("sendPhoto") == []


async def test_an_album_may_mix_photos_and_videos(
    log_in: LogIn, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram
) -> None:
    operator = (await operator_with_channels(log_in, fake_telegram)).telegram_user_id
    photo = forwarded_post(
        operator, photo_file_ids=["p1"], media_group_id="g", message_id=1, caption="Mixed"
    )
    video = forwarded_post(operator, video_file_id="v1", media_group_id="g", message_id=2)

    await send_update(photo)
    await send_update(video)
    await run_jobs()

    assert fake_telegram.posts("sendMediaGroup") == [
        {
            "chat_id": master_channel_of(operator),
            "media": [
                {"type": "photo", "media": "p1", "caption": "Mixed"},
                {"type": "video", "media": "v1"},
            ],
        }
    ]


THIRD_CHANNEL = -1001000000003


async def operator_with_three_channels(log_in: LogIn, fake: FakeTelegram) -> Portal:
    portal = await operator_with_channels(log_in, fake)
    fake.add_channel(THIRD_CHANNEL, title="Deals Three", username="deals_three")
    fake.set_member(THIRD_CHANNEL, fake.bot_id, "administrator")
    fake.set_member(THIRD_CHANNEL, portal.telegram_user_id, "administrator")
    (await portal.register("@deals_three")).raise_for_status()
    return portal


def channels_sent_text(fake: FakeTelegram) -> list[int]:
    return [
        p["chat_id"]
        for p in fake.calls("sendMessage")
        if p["chat_id"] in (*CHANNELS, THIRD_CHANNEL)
    ]


async def test_a_rate_limited_send_waits_for_retry_after_then_succeeds(
    log_in: LogIn, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram
) -> None:
    operator = (await operator_with_channels(log_in, fake_telegram)).telegram_user_id
    summary = await forward_and_review(
        send_update, run_jobs, fake_telegram, forwarded_post(operator, text="Deal!")
    )
    fake_telegram.fail_next(
        "sendMessage", status=429, description="Too Many Requests: retry after 1", retry_after=1
    )

    await press(send_update, summary, "Publish now", presser=operator)
    await run_jobs()
    sent_before_retry_after = channels_sent_text(fake_telegram)
    await asyncio.sleep(1.1)
    await run_jobs()

    assert sent_before_retry_after == []
    assert channels_sent_text(fake_telegram) == list(CHANNELS)
    assert summary_edits(fake_telegram, summary)[-1].startswith("Published to 2 channels ✓")


async def test_telegram_server_errors_on_the_rights_check_are_retried(
    log_in: LogIn, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram
) -> None:
    operator = (await operator_with_channels(log_in, fake_telegram)).telegram_user_id
    summary = await forward_and_review(
        send_update, run_jobs, fake_telegram, forwarded_post(operator, text="Deal!")
    )
    for _ in range(2):
        fake_telegram.fail_next("getChatMember", status=502, description="Bad Gateway")

    await press(send_update, summary, "Publish now", presser=operator)
    await run_jobs()

    assert channels_sent_text(fake_telegram) == list(CHANNELS)
    assert summary_edits(fake_telegram, summary)[-1].startswith("Published to 2 channels ✓")


async def test_a_channel_telegram_keeps_failing_for_is_given_up_after_three_retries(
    log_in: LogIn, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram
) -> None:
    operator = (await operator_with_channels(log_in, fake_telegram)).telegram_user_id
    summary = await forward_and_review(
        send_update, run_jobs, fake_telegram, forwarded_post(operator, text="Deal!")
    )
    for _ in range(1 + MAX_RETRIES):
        fake_telegram.fail_next("getChatMember", status=502, description="Bad Gateway")

    await press(send_update, summary, "Publish now", presser=operator)
    await run_jobs()

    first, second = CHANNELS
    assert channels_sent_text(fake_telegram) == [second]
    assert summary_edits(fake_telegram, summary)[-1] == (
        "Published to 1 of 2 channels\n✗ Deals One (@deals_one): Bad Gateway\n"
        "✓ Deals Two (@deals_two)"
    )


@pytest.mark.parametrize(
    "status, description, channel_status",
    [
        (403, "Forbidden: bot was kicked from the channel chat", "unreachable"),
        (400, "Bad Request: chat not found", "unreachable"),
        (400, "Bad Request: need administrator rights in the channel chat", "bot_not_admin"),
    ],
)
async def test_a_channel_refusing_the_post_fails_at_once_and_is_marked(
    log_in: LogIn,
    send_update: Webhook,
    run_jobs: RunJobs,
    fake_telegram: FakeTelegram,
    status: int,
    description: str,
    channel_status: str,
) -> None:
    portal = await operator_with_three_channels(log_in, fake_telegram)
    operator = portal.telegram_user_id
    summary = await forward_and_review(
        send_update, run_jobs, fake_telegram, forwarded_post(operator, text="Deal!")
    )
    # The rights check still passes; the bot loses the channel just before the send.
    fake_telegram.fail_next("sendMessage", status=status, description=description)

    await press(send_update, summary, "Publish now", presser=operator)
    await run_jobs()

    first, second = CHANNELS
    assert channels_sent_text(fake_telegram) == [second, THIRD_CHANNEL]
    assert fake_telegram.attempts("sendMessage") == len(fake_telegram.calls("sendMessage")) + 1
    reason = "bot not admin" if channel_status == "bot_not_admin" else "unreachable"
    assert summary_edits(fake_telegram, summary)[-1] == (
        "Published to 2 of 3 channels\n"
        f"✗ Deals One (@deals_one): {reason}\n"
        "✓ Deals Two (@deals_two)\n"
        "✓ Deals Three (@deals_three)"
    )
    assert [c["status"] for c in await portal.channels()] == [channel_status, "ok", "ok"]


async def test_a_redelivered_album_part_is_not_added_twice(
    log_in: LogIn, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram
) -> None:
    operator = (await operator_with_channels(log_in, fake_telegram)).telegram_user_id
    first, second, third = album(operator, ["p1", "p2", "p3"])

    for update in (first, second, second, third, first):
        await send_update(update)
    await run_jobs()

    assert fake_telegram.posts("sendMediaGroup") == [
        {"chat_id": master_channel_of(operator), "media": ALBUM_MEDIA}
    ]


async def test_album_parts_arriving_at_the_same_time_make_one_draft(
    log_in: LogIn, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram
) -> None:
    operator = (await operator_with_channels(log_in, fake_telegram)).telegram_user_id

    await asyncio.gather(*(send_update(u) for u in album(operator, ["p1", "p2", "p3"])))
    await run_jobs()

    assert fake_telegram.posts("sendMediaGroup") == [
        {"chat_id": master_channel_of(operator), "media": ALBUM_MEDIA}
    ]
    assert len(fake_telegram.review_summaries()) == 1


async def test_an_album_whose_items_have_several_captions_keeps_them_all(
    log_in: LogIn, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram
) -> None:
    operator = (await operator_with_channels(log_in, fake_telegram)).telegram_user_id
    updates = forwarded_album(
        operator,
        ["p1", "p2"],
        captions={0: "Phone 🔥", 1: "Case"},
        caption_entities={0: [{"type": "bold", "offset": 0, "length": 5}], 1: BOLD_CASE},
    )

    for update in updates:
        await send_update(update)
    await run_jobs()

    # One caption, on the first item, as Telegram shows albums; the second caption's
    # formatting moves with it ("🔥" counts as 2 in Telegram's UTF-16 offsets).
    [preview] = fake_telegram.posts("sendMediaGroup")
    assert preview["media"][0]["caption"] == "Phone 🔥\n\nCase"
    assert preview["media"][0]["caption_entities"] == [
        {"type": "bold", "offset": 0, "length": 5},
        {"type": "italic", "offset": 10, "length": 4},
    ]
    assert "caption" not in preview["media"][1]


BOLD_CASE = [{"type": "italic", "offset": 0, "length": 4}]
