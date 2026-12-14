"""Freebie links (`.scratch/freebie-links/` tickets 01 and 04, the term in CONTEXT.md): a
link to Daraz's page for sharing one person's freebie task is never published. A post that
also has a product or Page link keeps them: its Freebie links are removed and its draft
waits for the operator. Any other post with one is skipped whole, with a message in the
master channel saying so, and its products are not remembered for spotting Duplicates."""

import asyncio

import pytest
from fastapi import FastAPI
from sqlalchemy import text

from app.config import Settings
from tests.conftest import (
    OPERATOR_TELEGRAM_ID,
    LogIn,
    Portal,
    RunJobs,
    Webhook,
    master_channel_of,
)
from tests.fake_daraz import ACCOUNT, FakeDaraz
from tests.fake_mtproto import FakeMtproto, FakePost
from tests.fake_telegram import FakeTelegram, SentRequest
from tests.fake_web import FakeWeb
from tests.review_helpers import buttons, messages_in, operator_with_channels
from tests.test_auto_publish import DESTINATIONS, published_to, with_destinations
from tests.test_daraz_expiry import SESSION, connect
from tests.test_listened_posts import DEALS_BD, GADGET_DEALS, deliver, listening
from tests.updates import entity, forwarded_album, forwarded_post

pytestmark = pytest.mark.settings(telegram_bot_username="helper_test_bot")

FREEBIE = (
    "https://pages.daraz.com.bd/wow/gcp/route/daraz/bd/upr/router?hybrid=1&data_prefetch=true"
    "&wh_pid=%2Flazada%2Fchannel%2Fbd%2Fslash%2Fslash-share&taskId=54632759"
    "&ownerId=700555110010&dsource=share"
    "&laz_share_info=7066632402_0_12300_700555110010_7066634402_referral"
    "&laz_token=10d34bed396345971617cc9136e0ce76&sub_aff_id=social_share"
)
ALBUM_QUIET = 0.3


@pytest.fixture
def settings(settings: Settings) -> Settings:
    return settings.model_copy(update={"album_quiet_seconds": ALBUM_QUIET})


SKIPPED_BY_HAND = "🎁 Skipped a post you forwarded: it has only a Freebie link."
REMOVED_ONE = "🎁 Removed 1 Freebie link: check the text around it. Waits for you to publish."
MASTER = master_channel_of(OPERATOR_TELEGRAM_ID)
AIR_FRYER = "https://www.daraz.com.bd/products/air-fryer-i123456.html"
# A Daraz short link that leads to the Freebie link.
SHORT = "https://s.daraz.com.bd/s.fReeB"


def channel_post(message_id: int, text: str, *urls: str) -> FakePost:
    full = " ".join([text, *urls])
    return FakePost(message_id, text=full, entities=[entity("url", full, url) for url in urls])


def hand_forward(text: str, *urls: str, message_id: int = 42) -> dict[str, object]:
    full = " ".join([text, *urls])
    return forwarded_post(
        OPERATOR_TELEGRAM_ID,
        text=full,
        entities=[entity("url", full, url) for url in urls],
        message_id=message_id,
    )


def sent_to(fake: FakeTelegram, chat_id: int) -> list[SentRequest]:
    """Everything the bot sent to a chat, deleted again or not."""
    return [r for r in messages_in(fake, chat_id) if r.method.startswith("send")]


def texts_in(fake: FakeTelegram, chat_id: int) -> list[str]:
    return [r.payload.get("text") or r.payload.get("caption") or "" for r in sent_to(fake, chat_id)]


async def daraz_operator(
    log_in: LogIn, fake_telegram: FakeTelegram, fake_daraz: FakeDaraz
) -> Portal:
    portal = await operator_with_channels(log_in, fake_telegram)
    await connect(portal, fake_daraz, SESSION)
    return portal


# Case 1: nothing but the Freebie link worth converting. The post is skipped.


async def test_a_hand_forward_with_only_a_freebie_link_is_skipped_with_a_master_channel_note(
    app: FastAPI,
    operator: int,
    send_update: Webhook,
    run_jobs: RunJobs,
    fake_telegram: FakeTelegram,
) -> None:
    await send_update(hand_forward("Help me get this for free 👇", FREEBIE, message_id=42))
    await run_jobs()

    assert fake_telegram.review_summaries() == []
    # The forward came from a private channel: no link to it. Never the Freebie link.
    assert texts_in(fake_telegram, MASTER) == [SKIPPED_BY_HAND]
    [note] = sent_to(fake_telegram, MASTER)
    assert "reply_markup" not in note.payload
    assert sent_to(fake_telegram, operator) == []
    async with app.state.sessionmaker() as db:
        assert await db.scalar(text("SELECT count(*) FROM drafts")) == 0


async def test_the_note_for_a_hand_forward_from_a_public_channel_links_to_the_post(
    operator: int, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram
) -> None:
    await send_update(
        forwarded_post(
            operator,
            text=f"Help me win {FREEBIE}",
            entities=[entity("url", f"Help me win {FREEBIE}", FREEBIE)],
            forward_origin={
                "type": "channel",
                "chat": {"id": -1001234567000, "type": "channel", "username": "freebiehub"},
                "message_id": 512,
                "date": 1764230000,
            },
        )
    )
    await run_jobs()

    assert texts_in(fake_telegram, MASTER) == [f"{SKIPPED_BY_HAND}\nhttps://t.me/freebiehub/512"]


async def test_a_daraz_short_link_that_cannot_be_expanded_keeps_the_post_from_being_skipped(
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    fake_web: FakeWeb,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await daraz_operator(log_in, fake_telegram, fake_daraz)
    unknown = "https://s.daraz.com.bd/s.Unkn0wn"
    fake_web.time_out(unknown)

    await send_update(hand_forward("Deal", unknown, "and help me win", FREEBIE))
    await run_jobs()

    # It may lead to a product: the draft waits for the operator, the Freebie link removed.
    [summary] = fake_telegram.review_summaries()
    assert REMOVED_ONE in summary.payload["text"].split("\n")
    assert all(FREEBIE not in t for t in texts_in(fake_telegram, MASTER))


async def test_a_listened_post_with_only_a_freebie_link_is_skipped_with_a_note_naming_its_channel(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await listening(log_in, fake_mtproto)

    await fake_mtproto.post(DEALS_BD, channel_post(10, "Help me win", FREEBIE))
    # The bot decides what to do with it: the listener forwards it.
    [forward] = fake_mtproto.forwards
    await deliver(fake_mtproto, send_update, run_jobs)

    assert fake_telegram.review_summaries() == []
    # Deals BD is public: the note links to the post.
    assert texts_in(fake_telegram, MASTER) == [
        "🎁 Skipped a post from Deals BD: it has only a Freebie link.\nhttps://t.me/dealsbd/10"
    ]
    assert sent_to(fake_telegram, OPERATOR_TELEGRAM_ID) == []
    assert fake_mtproto.deleted_own == [("helper_test_bot", forward.forwarded_ids[0])]


async def test_a_listened_post_whose_short_link_leads_to_a_freebie_link_is_skipped(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_web: FakeWeb,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await listening(log_in, fake_mtproto, channels=(GADGET_DEALS,))
    fake_web.redirect(SHORT, FREEBIE)

    await fake_mtproto.post(GADGET_DEALS, channel_post(10, "Tap to help me win", SHORT))
    await deliver(fake_mtproto, send_update, run_jobs)

    assert fake_telegram.review_summaries() == []
    # Gadget Deals is private: no link to the post.
    assert texts_in(fake_telegram, MASTER) == [
        "🎁 Skipped a post from Gadget Deals: it has only a Freebie link."
    ]
    # The Freebie link itself is not fetched.
    assert fake_web.requested == [SHORT]


async def test_a_freebie_link_beside_only_an_other_link_skips_the_post(
    operator: int, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram
) -> None:
    await send_update(hand_forward("Help me win, and join", FREEBIE, "https://t.me/+invite123"))
    await run_jobs()

    assert fake_telegram.review_summaries() == []
    assert texts_in(fake_telegram, MASTER) == [SKIPPED_BY_HAND]


@pytest.mark.without_master_channel
async def test_without_a_master_channel_a_skipped_post_is_dropped_not_held(
    log_in: LogIn, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram
) -> None:
    portal = await log_in(OPERATOR_TELEGRAM_ID)

    await send_update(hand_forward("Help me win", FREEBIE))
    await run_jobs()

    assert [r for r in fake_telegram.requests if r.method.startswith("send")] == []
    response = await portal.http.get("/api/master-channel")
    assert response.json()["held_drafts"] == 0


# Case 2: a product or Page link beside it. The Freebie link is removed; the draft waits.


async def test_a_freebie_link_beside_a_product_link_is_removed_and_the_draft_waits(
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await daraz_operator(log_in, fake_telegram, fake_daraz)

    await send_update(hand_forward("Air fryer", AIR_FRYER, "and help me win", FREEBIE))
    await run_jobs()

    affiliate_link = fake_daraz.made_for(ACCOUNT, AIR_FRYER)
    [summary] = fake_telegram.review_summaries()
    [preview] = [p for p in fake_telegram.posts("sendMessage") if p["chat_id"] == MASTER]
    assert preview["text"] == f"Air fryer {affiliate_link} and help me win"
    lines = summary.payload["text"].split("\n")
    # The Freebie link is not one of Daraz's links to convert.
    assert lines[0] == "Daraz ×1 ✓"
    assert REMOVED_ONE in lines
    assert buttons(summary) == ["Publish now", "Reject"]
    assert sent_to(fake_telegram, OPERATOR_TELEGRAM_ID) == []


async def test_a_post_with_a_removed_freebie_link_is_never_auto_published(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    fake_web: FakeWeb,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    portal = await listening(log_in, fake_mtproto)
    await with_destinations(portal, fake_telegram)
    await connect(portal, fake_daraz, SESSION)
    changed = await portal.set_listened_channel(DEALS_BD, approval_mode="auto_when_clean")
    assert changed.status_code == 200, changed.text
    fake_web.redirect(SHORT, FREEBIE)

    # The Freebie link is behind a short link: removed all the same.
    await fake_mtproto.post(DEALS_BD, channel_post(10, "Air fryer", AIR_FRYER, "help me", SHORT))
    await deliver(fake_mtproto, send_update, run_jobs)

    assert published_to(fake_telegram) == []
    [summary] = fake_telegram.review_summaries()
    assert REMOVED_ONE in summary.payload["text"].split("\n")
    assert all(SHORT not in t for t in texts_in(fake_telegram, MASTER))


async def test_a_freebie_link_behind_text_or_on_a_button_is_removed_and_its_text_kept(
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await daraz_operator(log_in, fake_telegram, fake_daraz)
    text = f"Air fryer {AIR_FRYER} Help me win"
    await send_update(
        forwarded_post(
            OPERATOR_TELEGRAM_ID,
            text=text,
            entities=[
                entity("url", text, AIR_FRYER),
                entity("text_link", text, "Help me win", url=FREEBIE),
            ],
            reply_markup={
                "inline_keyboard": [
                    [{"text": "Buy", "url": AIR_FRYER}, {"text": "Help me", "url": FREEBIE}]
                ]
            },
        )
    )
    await run_jobs()

    [summary] = fake_telegram.review_summaries()
    assert "🎁 Removed 2 Freebie links: check the text around them. Waits for you to publish." in (
        summary.payload["text"].split("\n")
    )
    [preview] = [p for p in fake_telegram.posts("sendMessage") if p["chat_id"] == MASTER]
    affiliate_link = fake_daraz.made_for(ACCOUNT, AIR_FRYER)
    assert preview["text"] == f"Air fryer {affiliate_link} Help me win"
    assert all(e.get("url") != FREEBIE for e in preview.get("entities", []))
    assert preview["reply_markup"] == {
        "inline_keyboard": [[{"text": "Buy", "url": affiliate_link}]]
    }


async def test_an_album_with_a_product_in_one_caption_and_a_freebie_link_in_another_is_one_draft(
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await daraz_operator(log_in, fake_telegram, fake_daraz)
    product = f"Air fryer {AIR_FRYER}"
    freebie = f"Help me win {FREEBIE}"
    for update in forwarded_album(
        OPERATOR_TELEGRAM_ID,
        ["p1", "p2", "p3"],
        captions={0: product, 1: freebie},
        caption_entities={
            0: [entity("url", product, AIR_FRYER)],
            1: [entity("url", freebie, FREEBIE)],
        },
        first_message_id=100,
    ):
        await send_update(update)
    await asyncio.sleep(ALBUM_QUIET * 1.5)
    await run_jobs()

    [summary] = fake_telegram.review_summaries()
    assert REMOVED_ONE in summary.payload["text"].split("\n")
    assert all(FREEBIE not in t for t in texts_in(fake_telegram, MASTER))


async def test_an_album_with_only_a_freebie_link_is_skipped_with_one_note(
    operator: int, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram
) -> None:
    caption = f"Help me win {FREEBIE}"
    for update in forwarded_album(
        operator,
        ["p1", "p2", "p3"],
        captions={1: caption},
        caption_entities={1: [entity("url", caption, FREEBIE)]},
        first_message_id=100,
    ):
        await send_update(update)
    await asyncio.sleep(ALBUM_QUIET * 1.5)
    await run_jobs()

    assert fake_telegram.review_summaries() == []
    assert texts_in(fake_telegram, MASTER) == [SKIPPED_BY_HAND]


async def test_a_short_link_that_cannot_be_expanded_is_not_taken_for_a_freebie_link(
    operator: int,
    send_update: Webhook,
    run_jobs: RunJobs,
    fake_telegram: FakeTelegram,
    fake_web: FakeWeb,
) -> None:
    fake_web.time_out(SHORT)

    await send_update(hand_forward("Tap to help me win", SHORT))
    await run_jobs()

    # As before Freebie links were skipped: a draft, with the link as it was.
    [summary] = fake_telegram.review_summaries()
    assert summary.payload["chat_id"] == MASTER
    assert sent_to(fake_telegram, operator) == []


@pytest.mark.parametrize(
    "page",
    [
        # The freebie chooser, a campaign page, and a feature page.
        "https://pages.daraz.com.bd/wow/gcp/route/daraz/bd/upr/router?hybrid=1"
        "&wh_pid=%2Flazada%2Fchannel%2Fbd%2Fslash%2Fslash-choose&hide_h5_title=true",
        "https://pages.daraz.com.bd/wow/gcp/route/daraz/bd/upr/router?pha=true"
        "&wh_pid=%2Flazada%2Fmegascenario%2Fbd%2F12-12-sale-2026%2F12-12-sale",
        "https://pages.daraz.com.bd/wow/gcp/route/daraz/bd/upr/router?hybrid=1"
        "&wh_pid=%2Flazada%2Fchannel%2Fbd%2Felectronics-2024%2FelectroSpace&at_iframe=1",
    ],
)
async def test_a_post_with_another_daraz_page_is_not_skipped(
    operator: int, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram, page: str
) -> None:
    await send_update(hand_forward("12.12 is here", page))
    await run_jobs()

    # A Page link (tests/test_page_links.py): a draft, with the link to convert.
    [summary] = fake_telegram.review_summaries()
    assert summary.payload["text"].startswith("Daraz ×1")
    [preview] = [p for p in fake_telegram.posts("sendMessage") if p["chat_id"] == MASTER]
    assert page in preview["text"]
    assert sent_to(fake_telegram, operator) == []


async def test_a_post_with_a_removed_freebie_link_counts_for_spotting_duplicates(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    portal = await listening(log_in, fake_mtproto, channels=(DEALS_BD, GADGET_DEALS))
    await with_destinations(portal, fake_telegram)
    await connect(portal, fake_daraz, SESSION)
    for chat_id in (DEALS_BD, GADGET_DEALS):
        changed = await portal.set_listened_channel(chat_id, approval_mode="auto_when_clean")
        assert changed.status_code == 200, changed.text

    # The air fryer with a Freebie link: its draft waits, its product is remembered.
    await fake_mtproto.post(
        DEALS_BD, channel_post(10, "Air fryer, and help me", AIR_FRYER, FREEBIE)
    )
    await deliver(fake_mtproto, send_update, run_jobs)
    # The same product on its own: a waiting post blocks nothing (ADR-0011), so it is
    # published, and the waiting one says so.
    await fake_mtproto.post(GADGET_DEALS, channel_post(20, "Air fryer deal", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)
    # And again with another Freebie link: a Duplicate of the published one, both notes.
    await fake_mtproto.post(
        GADGET_DEALS, channel_post(21, "Air fryer, help me", AIR_FRYER, FREEBIE + "&taskId=2")
    )
    await deliver(fake_mtproto, send_update, run_jobs)

    assert len(published_to(fake_telegram)) == len(DESTINATIONS)
    first, first_redrawn, third = fake_telegram.review_summaries()
    assert REMOVED_ONE in first.payload["text"].split("\n")
    assert not first.payload["text"].startswith("Same products as")
    published = "Same products as a post from Gadget Deals, published at"
    assert first_redrawn.method == "editMessageText"
    assert first_redrawn.payload["text"].startswith(published)
    assert REMOVED_ONE in first_redrawn.payload["text"].split("\n")
    third_lines = third.payload["text"].split("\n")
    assert third_lines[0].startswith(published)
    assert REMOVED_ONE in third_lines
