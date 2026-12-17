"""Affiliate link conversion (ticket 09): every Daraz link in a forwarded post becomes the
operator's own affiliate link, at the same place, before the preview arrives. Failed
links can be retried, or published anyway with their clean URLs."""

import asyncio
from typing import Any

import pytest

from tests.conftest import (
    OPERATOR_TELEGRAM_ID,
    OTHER_OPERATOR_TELEGRAM_ID,
    LogIn,
    Portal,
    RunJobs,
    Webhook,
    master_channel_of,
)
from tests.fake_daraz import ACCOUNT, FakeDaraz, cookie_editor_export
from tests.fake_telegram import FakeTelegram, SentRequest
from tests.review_helpers import (
    CHANNELS,
    buttons,
    channel_posts,
    forward_and_review,
    operator_with_channels,
    press,
    summary_edits,
)
from tests.updates import entity, forwarded_album, forwarded_post

SESSION = {"lzd_sid": "operator-one-session", "_tb_token_": "operator-one-token"}
OTHER_SESSION = {"lzd_sid": "operator-two-session", "_tb_token_": "operator-two-token"}
OTHER_ACCOUNT = "OTHER"

EARBUDS = "https://www.daraz.com.bd/products/earbuds-i401234567-s1800000001.html?spm=a2a0e.x"
EARBUDS_CLEAN = "https://www.daraz.com.bd/products/earbuds-i401234567-s1800000001.html"
FAN = "https://www.daraz.com.bd/products/walton-fan-i210987654.html"
# Someone else's affiliate code rides along in the tracking parameters.
WATCH = "https://www.daraz.com.bd/products/smart-watch-i366666666.html?laz_trackid=someone"
WATCH_CLEAN = "https://www.daraz.com.bd/products/smart-watch-i366666666.html"

FIELDS = ("text", "entities", "reply_markup")


async def connect_daraz(
    portal: Portal, fake_daraz: FakeDaraz, cookies: dict[str, str], account: str
) -> None:
    fake_daraz.log_in(cookies, account=account)
    saved = await portal.connect_daraz(cookie_editor_export(cookies))
    assert saved.status_code == 200, saved.text


async def daraz_operator(log_in: LogIn, fake_telegram: FakeTelegram, fake_daraz: FakeDaraz) -> int:
    """An operator with two destination channels and an active Daraz connection."""
    portal = await operator_with_channels(log_in, fake_telegram)
    await connect_daraz(portal, fake_daraz, SESSION, ACCOUNT)
    return portal.telegram_user_id


def lines(summary: SentRequest) -> list[str]:
    text: str = summary.payload["text"]
    return text.split("\n")


def shown(post: dict[str, Any]) -> dict[str, Any]:
    return {k: post.get(k) for k in FIELDS}


def link_post(operator: int, url: str, *, text: str = "Deal: ") -> dict[str, Any]:
    """A post showing one link."""
    full = text + url
    return forwarded_post(operator, text=full, entities=[entity("url", full, url)])


def preview_request(fake: FakeTelegram, operator: int) -> SentRequest:
    [preview] = [
        r
        for r in fake.requests
        if r.method == "sendMessage"
        and r.delivered
        and r.payload["chat_id"] == master_channel_of(operator)
        and r.payload.get("text") != "Converting…"
        and "callback_data" not in str(r.payload.get("reply_markup"))
    ]
    return preview


async def test_links_in_text_behind_text_and_in_buttons_are_converted_in_place_and_published(
    log_in: LogIn,
    send_update: Webhook,
    run_jobs: RunJobs,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    operator = await daraz_operator(log_in, fake_telegram, fake_daraz)
    text = f"🔥 Earbuds {EARBUDS} today\n⚡ Fan: grab it here\n✅ 50% off!"
    update = forwarded_post(
        operator,
        text=text,
        entities=[
            entity("url", text, EARBUDS),
            entity("text_link", text, "grab it here", url=FAN),
            entity("bold", text, "50% off!"),
        ],
        reply_markup={"inline_keyboard": [[{"text": "Buy watch", "url": WATCH}]]},
    )

    summary = await forward_and_review(send_update, run_jobs, fake_telegram, update)
    await press(send_update, summary, "Publish now", presser=operator)
    await run_jobs()

    # Each link was converted from its clean URL, as the operator.
    assert [(c.product_url, c.account) for c in fake_daraz.calls] == [
        (EARBUDS_CLEAN, ACCOUNT),
        (FAN, ACCOUNT),
        (WATCH_CLEAN, ACCOUNT),
    ]
    earbuds, fan, watch = (
        fake_daraz.made_for(ACCOUNT, url) for url in (EARBUDS_CLEAN, FAN, WATCH_CLEAN)
    )
    expected_text = f"🔥 Earbuds {earbuds} today\n⚡ Fan: grab it here\n✅ 50% off!"
    expected = {
        "text": expected_text,
        "entities": [
            entity("url", expected_text, earbuds),
            entity("text_link", expected_text, "grab it here", url=fan),
            entity("bold", expected_text, "50% off!"),
        ],
        "reply_markup": {"inline_keyboard": [[{"text": "Buy watch", "url": watch}]]},
    }
    [preview, *published] = fake_telegram.posts("sendMessage")
    assert [shown(p) for p in [preview, *published]] == [expected] * (1 + len(CHANNELS))
    assert [p["chat_id"] for p in published] == list(CHANNELS)
    assert lines(summary)[0] == "Daraz ×3 ✓"
    assert buttons(summary) == ["Publish now", "Reject"]


async def test_the_forward_is_acknowledged_before_converting_and_replaced_by_the_preview(
    log_in: LogIn,
    send_update: Webhook,
    run_jobs: RunJobs,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    operator = await daraz_operator(log_in, fake_telegram, fake_daraz)

    summary = await forward_and_review(
        send_update, run_jobs, fake_telegram, link_post(operator, FAN)
    )

    [ack] = [
        r
        for r in fake_telegram.requests
        if r.method == "sendMessage" and r.payload.get("text") == "Converting…"
    ]
    assert ack.payload["chat_id"] == master_channel_of(operator)
    assert ack.at < fake_daraz.calls[0].at
    # It makes way for the preview and its summary: only those stay in the chat.
    assert (master_channel_of(operator), ack.message_id) in fake_telegram.deleted
    [preview] = fake_telegram.posts("sendMessage")
    assert preview["text"] == "Deal: " + fake_daraz.made_for(ACCOUNT, FAN)
    assert lines(summary)[0] == "Daraz ×1 ✓"


async def test_a_product_forwarded_again_is_converted_once_and_a_reforward_is_a_new_draft(
    log_in: LogIn,
    send_update: Webhook,
    run_jobs: RunJobs,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    operator = await daraz_operator(log_in, fake_telegram, fake_daraz)

    for _ in range(2):
        summary = await forward_and_review(
            send_update, run_jobs, fake_telegram, link_post(operator, WATCH)
        )
        await press(send_update, summary, "Publish now", presser=operator)
        await run_jobs()

    assert len(fake_daraz.calls) == 1
    affiliate = fake_daraz.made_for(ACCOUNT, WATCH_CLEAN)
    assert [(p["chat_id"], p["text"]) for p in channel_posts(fake_telegram, "sendMessage")] == [
        (chat_id, "Deal: " + affiliate) for chat_id in CHANNELS
    ] * 2
    assert lines(summary)[0] == "Daraz ×1 ✓"


@pytest.mark.settings(affiliate_link_cache_seconds=0.3)
async def test_a_cached_affiliate_link_is_made_again_once_it_is_too_old(
    log_in: LogIn,
    send_update: Webhook,
    run_jobs: RunJobs,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    operator = await daraz_operator(log_in, fake_telegram, fake_daraz)

    await forward_and_review(send_update, run_jobs, fake_telegram, link_post(operator, FAN))
    await asyncio.sleep(0.4)
    await forward_and_review(send_update, run_jobs, fake_telegram, link_post(operator, FAN))

    assert [c.product_url for c in fake_daraz.calls] == [FAN, FAN]


@pytest.mark.parametrize("change", ["new cookies", "disconnect"])
async def test_cached_affiliate_links_are_forgotten_when_the_daraz_connection_changes(
    log_in: LogIn,
    send_update: Webhook,
    run_jobs: RunJobs,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    change: str,
) -> None:
    operator = await log_in(OPERATOR_TELEGRAM_ID)
    await connect_daraz(operator, fake_daraz, SESSION, ACCOUNT)
    await forward_and_review(
        send_update, run_jobs, fake_telegram, link_post(operator.telegram_user_id, FAN)
    )

    if change == "disconnect":
        await operator.disconnect_daraz()
    # Possibly another affiliate account: its links, not the old account's.
    await connect_daraz(operator, fake_daraz, OTHER_SESSION, OTHER_ACCOUNT)
    await forward_and_review(
        send_update, run_jobs, fake_telegram, link_post(operator.telegram_user_id, FAN)
    )

    assert [c.account for c in fake_daraz.calls] == [ACCOUNT, OTHER_ACCOUNT]
    assert fake_telegram.posts("sendMessage")[-1]["text"] == "Deal: " + fake_daraz.made_for(
        OTHER_ACCOUNT, FAN
    )


async def test_operators_forwarding_the_same_product_each_get_their_own_affiliate_link(
    log_in: LogIn,
    send_update: Webhook,
    run_jobs: RunJobs,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    first = await log_in(OPERATOR_TELEGRAM_ID)
    second = await log_in(OTHER_OPERATOR_TELEGRAM_ID)
    await connect_daraz(first, fake_daraz, SESSION, ACCOUNT)
    await connect_daraz(second, fake_daraz, OTHER_SESSION, OTHER_ACCOUNT)

    for operator in (OPERATOR_TELEGRAM_ID, OTHER_OPERATOR_TELEGRAM_ID):
        await forward_and_review(send_update, run_jobs, fake_telegram, link_post(operator, FAN))

    assert [c.account for c in fake_daraz.calls] == [ACCOUNT, OTHER_ACCOUNT]
    previews = {p["chat_id"]: p["text"] for p in fake_telegram.posts("sendMessage")}
    assert previews == {
        master_channel_of(OPERATOR_TELEGRAM_ID): "Deal: " + fake_daraz.made_for(ACCOUNT, FAN),
        master_channel_of(OTHER_OPERATOR_TELEGRAM_ID): "Deal: "
        + fake_daraz.made_for(OTHER_ACCOUNT, FAN),
    }


async def test_publish_anyway_uses_the_clean_url_of_a_link_daraz_failed_to_convert(
    log_in: LogIn,
    send_update: Webhook,
    run_jobs: RunJobs,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    operator = await daraz_operator(log_in, fake_telegram, fake_daraz)
    fake_daraz.fail_next(503)
    text = f"Earbuds {EARBUDS}\nWatch: buy here"
    update = forwarded_post(
        operator,
        text=text,
        entities=[entity("url", text, EARBUDS), entity("text_link", text, "buy here", url=WATCH)],
    )

    summary = await forward_and_review(send_update, run_jobs, fake_telegram, update)
    await press(send_update, summary, "Publish anyway", presser=operator)
    await run_jobs()

    assert lines(summary)[:2] == [
        "Daraz ×2",
        "⚠ 1 of 2 links failed: Daraz answered with an error (503).",
    ]
    assert buttons(summary) == ["Retry", "Publish anyway", "Reject"]
    watch = fake_daraz.made_for(ACCOUNT, WATCH_CLEAN)
    expected_text = f"Earbuds {EARBUDS_CLEAN}\nWatch: buy here"
    expected = {
        "text": expected_text,
        "entities": [
            entity("url", expected_text, EARBUDS_CLEAN),
            entity("text_link", expected_text, "buy here", url=watch),
        ],
        "reply_markup": None,
    }
    [preview, *published] = fake_telegram.posts("sendMessage")
    assert [shown(p) for p in [preview, *published]] == [expected] * (1 + len(CHANNELS))
    assert summary_edits(fake_telegram, summary)[-1].startswith("Published to 2 channels ✓")


async def test_retry_converts_only_the_failed_links_and_updates_the_preview(
    log_in: LogIn,
    send_update: Webhook,
    run_jobs: RunJobs,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    operator = await daraz_operator(log_in, fake_telegram, fake_daraz)
    fake_daraz.fail_next(503)
    text = f"Earbuds {EARBUDS}\nFan: buy here"
    update = forwarded_post(
        operator,
        text=text,
        entities=[entity("url", text, EARBUDS), entity("text_link", text, "buy here", url=FAN)],
    )
    failed = await forward_and_review(send_update, run_jobs, fake_telegram, update)

    await press(send_update, failed, "Retry", presser=operator)
    await run_jobs()
    retried = fake_telegram.review_summaries()[-1]
    await press(send_update, retried, "Publish now", presser=operator)
    await run_jobs()

    # The fan was converted the first time; only the earbuds were asked for again.
    assert [c.product_url for c in fake_daraz.calls] == [FAN, EARBUDS_CLEAN]
    earbuds, fan = (fake_daraz.made_for(ACCOUNT, url) for url in (EARBUDS_CLEAN, FAN))
    expected_text = f"Earbuds {earbuds}\nFan: buy here"
    expected_entities = [
        entity("url", expected_text, earbuds),
        entity("text_link", expected_text, "buy here", url=fan),
    ]
    preview = preview_request(fake_telegram, operator)
    [preview_edit] = [
        p for p in fake_telegram.calls("editMessageText") if p["message_id"] == preview.message_id
    ]
    assert (preview_edit["text"], preview_edit["entities"]) == (expected_text, expected_entities)
    assert retried.message_id == failed.message_id
    assert lines(retried)[0] == "Daraz ×2 ✓"
    assert buttons(retried) == ["Publish now", "Reject"]
    assert "Converting…" in summary_edits(fake_telegram, failed)
    published = channel_posts(fake_telegram, "sendMessage")
    assert [(p["text"], p["entities"]) for p in published] == [
        (expected_text, expected_entities)
    ] * len(CHANNELS)


async def test_retry_is_refused_once_the_draft_has_no_failed_links(
    log_in: LogIn,
    send_update: Webhook,
    run_jobs: RunJobs,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    operator = await daraz_operator(log_in, fake_telegram, fake_daraz)
    fake_daraz.fail_next(503)
    failed = await forward_and_review(
        send_update, run_jobs, fake_telegram, link_post(operator, FAN)
    )
    await press(send_update, failed, "Retry", presser=operator)
    await run_jobs()

    # An old Retry button pressed again (its message edited meanwhile).
    await press(send_update, failed, "Retry", presser=operator)
    await run_jobs()

    assert len(fake_daraz.calls) == 1
    assert fake_telegram.calls("answerCallbackQuery")[-1]["text"] == "Nothing to retry."


async def test_links_fail_with_a_reason_when_daraz_is_not_connected(
    log_in: LogIn,
    send_update: Webhook,
    run_jobs: RunJobs,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    operator = (await operator_with_channels(log_in, fake_telegram)).telegram_user_id

    summary = await forward_and_review(
        send_update, run_jobs, fake_telegram, link_post(operator, WATCH)
    )

    assert lines(summary)[:2] == [
        "Daraz ×1",
        "⚠ 1 of 1 link failed: Daraz isn't connected. Paste your cookies in the portal.",
    ]
    assert buttons(summary) == ["Retry", "Publish anyway", "Reject"]
    # Never the other affiliate's code, even unconverted.
    [preview] = fake_telegram.posts("sendMessage")
    assert preview["text"] == "Deal: " + WATCH_CLEAN
    assert fake_daraz.calls == []


async def test_an_expired_connection_fails_the_remaining_links_without_asking_daraz_again(
    log_in: LogIn,
    send_update: Webhook,
    run_jobs: RunJobs,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    operator = await operator_with_channels(log_in, fake_telegram)
    await connect_daraz(operator, fake_daraz, SESSION, ACCOUNT)
    fake_daraz.end_session()
    text = f"Earbuds {EARBUDS}\nFan {FAN}"
    update = forwarded_post(
        operator.telegram_user_id,
        text=text,
        entities=[entity("url", text, EARBUDS), entity("url", text, FAN)],
    )

    failed = await forward_and_review(send_update, run_jobs, fake_telegram, update)
    connection = (await operator.daraz_connection()).json()
    fresh = {"lzd_sid": "fresh-session", "_tb_token_": "fresh-token"}
    await connect_daraz(operator, fake_daraz, fresh, ACCOUNT)
    await press(send_update, failed, "Retry", presser=operator.telegram_user_id)
    await run_jobs()

    assert fake_daraz.attempts == 1 + 2
    assert lines(failed)[1] == "⚠ 2 of 2 links failed: connection expired"
    assert connection["status"] == "expired"
    assert lines(fake_telegram.review_summaries()[-1])[0] == "Daraz ×2 ✓"


async def test_a_connection_expiring_halfway_through_a_draft_is_left_expired(
    log_in: LogIn,
    send_update: Webhook,
    run_jobs: RunJobs,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    operator = await operator_with_channels(log_in, fake_telegram)
    await connect_daraz(operator, fake_daraz, SESSION, ACCOUNT)
    fake_daraz.expire_after(1)
    text = f"Earbuds {EARBUDS}\nFan {FAN}"
    update = forwarded_post(
        operator.telegram_user_id,
        text=text,
        entities=[entity("url", text, EARBUDS), entity("url", text, FAN)],
    )

    summary = await forward_and_review(send_update, run_jobs, fake_telegram, update)

    assert lines(summary)[1] == "⚠ 1 of 2 links failed: connection expired"
    assert (await operator.daraz_connection()).json()["status"] == "expired"


async def test_a_post_without_daraz_links_says_it_earns_nothing_and_can_be_published(
    log_in: LogIn,
    send_update: Webhook,
    run_jobs: RunJobs,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    operator = await daraz_operator(log_in, fake_telegram, fake_daraz)
    post = link_post(operator, "https://example.com/opening", text="Shop opens at 10! ")

    summary = await forward_and_review(send_update, run_jobs, fake_telegram, post)
    await press(send_update, summary, "Publish now", presser=operator)
    await run_jobs()

    assert lines(summary)[0] == "ℹ No Daraz or Cartup links found — publishing earns nothing"
    assert buttons(summary) == ["Publish now", "Reject"]
    assert [p["text"] for p in channel_posts(fake_telegram, "sendMessage")] == [
        "Shop opens at 10! https://example.com/opening"
    ] * len(CHANNELS)
    assert fake_daraz.calls == []


async def test_a_photo_post_with_two_daraz_links_is_converted_and_published(
    log_in: LogIn,
    send_update: Webhook,
    run_jobs: RunJobs,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    operator = await daraz_operator(log_in, fake_telegram, fake_daraz)
    caption = f"Two deals:\n{FAN}\nWatch: here"
    update = forwarded_post(
        operator,
        photo_file_ids=["small", "large"],
        caption=caption,
        caption_entities=[
            entity("url", caption, FAN),
            entity("text_link", caption, "here", url=WATCH),
        ],
    )

    summary = await forward_and_review(send_update, run_jobs, fake_telegram, update)
    await press(send_update, summary, "Publish now", presser=operator)
    await run_jobs()

    fan, watch = (fake_daraz.made_for(ACCOUNT, url) for url in (FAN, WATCH_CLEAN))
    expected_caption = f"Two deals:\n{fan}\nWatch: here"
    expected = {
        "photo": "large",
        "caption": expected_caption,
        "caption_entities": [
            entity("url", expected_caption, fan),
            entity("text_link", expected_caption, "here", url=watch),
        ],
    }
    sent = [{k: p.get(k) for k in expected} for p in fake_telegram.posts("sendPhoto")]
    assert sent == [expected] * (1 + len(CHANNELS))


async def test_retry_on_an_album_updates_the_caption_of_its_first_item(
    log_in: LogIn,
    send_update: Webhook,
    run_jobs: RunJobs,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    operator = await daraz_operator(log_in, fake_telegram, fake_daraz)
    fake_daraz.fail_next(503)
    caption = f"Deal: {FAN}"
    for part in forwarded_album(
        operator,
        ["a", "b"],
        captions={0: caption},
        caption_entities={0: [entity("url", caption, FAN)]},
    ):
        await send_update(part)
    await run_jobs()
    failed = fake_telegram.review_summaries()[-1]

    await press(send_update, failed, "Retry", presser=operator)
    await run_jobs()

    [album] = fake_telegram.posts("sendMediaGroup")
    assert album["media"][0]["caption"] == caption
    fan = fake_daraz.made_for(ACCOUNT, FAN)
    [edit] = fake_telegram.calls("editMessageCaption")
    assert edit["message_id"] == preview_album_first_id(fake_telegram)
    assert (edit["caption"], edit.get("reply_markup")) == (f"Deal: {fan}", None)
    assert lines(fake_telegram.review_summaries()[-1])[0] == "Daraz ×1 ✓"


def preview_album_first_id(fake: FakeTelegram) -> int | None:
    [sent] = [r for r in fake.requests if r.method == "sendMediaGroup" and r.delivered]
    return sent.message_id


GAP = 0.2


@pytest.mark.settings(merchant_call_gap_min_seconds=GAP, merchant_call_gap_max_seconds=GAP + 0.1)
async def test_calls_to_daraz_are_spaced_out_even_across_drafts(
    log_in: LogIn,
    send_update: Webhook,
    run_jobs: RunJobs,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
) -> None:
    operator = await daraz_operator(log_in, fake_telegram, fake_daraz)
    text = f"{EARBUDS}\n{FAN}"
    await send_update(
        forwarded_post(
            operator,
            text=text,
            entities=[entity("url", text, EARBUDS), entity("url", text, FAN)],
        )
    )
    await send_update(link_post(operator, WATCH))

    await run_jobs()

    times = [c.at for c in fake_daraz.calls]
    assert len(times) == 3
    gaps = [later - earlier for earlier, later in zip(times, times[1:], strict=False)]
    assert all(gap >= GAP - 0.02 for gap in gaps), gaps
