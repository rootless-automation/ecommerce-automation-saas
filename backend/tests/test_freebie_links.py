"""Freebie links (`.scratch/freebie-links/` ticket 01, the term in CONTEXT.md): a post with
a link to Daraz's page for sharing one person's freebie task is skipped whole, however it
arrived. No draft is made of it, nothing is posted in the master channel, and its products
are not remembered for spotting Duplicates."""

import asyncio

import pytest

from app.config import Settings
from tests.conftest import OPERATOR_TELEGRAM_ID, LogIn, RunJobs, Webhook, master_channel_of
from tests.fake_daraz import FakeDaraz
from tests.fake_mtproto import FakeMtproto, FakePost
from tests.fake_telegram import FakeTelegram, SentRequest
from tests.fake_web import FakeWeb
from tests.review_helpers import messages_in, operator_with_channels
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


SKIPPED = "Skipped: this post has a Freebie link."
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


async def test_a_hand_forwarded_post_with_a_freebie_link_is_skipped_with_a_reply(
    operator: int, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram
) -> None:
    await send_update(hand_forward("Help me get this for free 👇", FREEBIE, message_id=42))
    await run_jobs()

    assert fake_telegram.review_summaries() == []
    assert sent_to(fake_telegram, MASTER) == []
    [reply] = sent_to(fake_telegram, operator)
    assert reply.payload["text"] == SKIPPED
    assert reply.payload["reply_parameters"]["message_id"] == 42


async def test_a_listened_post_whose_short_link_leads_to_a_freebie_link_is_skipped_quietly(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_web: FakeWeb,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    await listening(log_in, fake_mtproto)
    fake_web.redirect(SHORT, FREEBIE)

    await fake_mtproto.post(DEALS_BD, channel_post(10, "Tap to help me win", SHORT))
    # Only expanding it tells what the short link is: the listener forwards the post.
    [forward] = fake_mtproto.forwards
    await deliver(fake_mtproto, send_update, run_jobs)

    assert fake_telegram.review_summaries() == []
    assert sent_to(fake_telegram, MASTER) == []
    # Nobody asked for this post: the operator is not told.
    assert sent_to(fake_telegram, OPERATOR_TELEGRAM_ID) == []
    assert fake_mtproto.deleted_own == [("helper_test_bot", forward.forwarded_ids[0])]
    # The Freebie link itself is not fetched.
    assert fake_web.requested == [SHORT]


async def test_a_listened_post_with_a_freebie_link_in_sight_is_not_forwarded_to_the_bot(
    log_in: LogIn, fake_mtproto: FakeMtproto
) -> None:
    operator = await listening(log_in, fake_mtproto)

    await fake_mtproto.post(DEALS_BD, channel_post(10, "Deal, and help me win", AIR_FRYER, FREEBIE))

    assert fake_mtproto.forwards == []
    # It was heard all the same.
    assert (await operator.listener())["last_post_at"]


async def test_a_freebie_link_beside_a_product_link_still_skips_the_whole_post(
    log_in: LogIn,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    portal = await operator_with_channels(log_in, fake_telegram)
    await connect(portal, fake_daraz, SESSION)
    converted_before = len(fake_daraz.calls)

    await send_update(hand_forward("Air fryer, and help me win", AIR_FRYER, FREEBIE))
    await run_jobs()

    assert fake_telegram.review_summaries() == []
    assert sent_to(fake_telegram, MASTER) == []
    [reply] = sent_to(fake_telegram, OPERATOR_TELEGRAM_ID)
    assert reply.payload["text"] == SKIPPED
    # Nothing of the post is converted.
    assert len(fake_daraz.calls) == converted_before


async def test_an_album_with_a_freebie_link_in_a_caption_is_skipped_as_one_post(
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
    assert sent_to(fake_telegram, MASTER) == []
    # One reply for the album, to its first item.
    [reply] = sent_to(fake_telegram, operator)
    assert reply.payload["text"] == SKIPPED
    assert reply.payload["reply_parameters"]["message_id"] == 100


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
        # The freebie chooser, a campaign page, and a page another affiliate shared.
        "https://pages.daraz.com.bd/wow/gcp/route/daraz/bd/upr/router?hybrid=1"
        "&wh_pid=%2Flazada%2Fchannel%2Fbd%2Fslash%2Fslash-choose&hide_h5_title=true",
        "https://pages.daraz.com.bd/wow/gcp/route/daraz/bd/upr/router?pha=true"
        "&wh_pid=%2Flazada%2Fmegascenario%2Fbd%2F12-12-sale-2026%2F12-12-sale",
        "https://pages.daraz.com.bd/wow/gcp/route/daraz/bd/upr/router?hybrid=1"
        "&wh_pid=%2Flazada%2Fchannel%2Fbd%2Felectronics-2024%2FelectroSpace&dsource=share"
        "&laz_share_info=7066658284_1_9300_700009863871_7066660284_copy-shareoffer",
    ],
)
async def test_a_post_with_another_daraz_page_is_not_skipped(
    operator: int, send_update: Webhook, run_jobs: RunJobs, fake_telegram: FakeTelegram, page: str
) -> None:
    await send_update(hand_forward("12.12 is here", page))
    await run_jobs()

    [summary] = fake_telegram.review_summaries()
    assert "Other links: 1" in summary.payload["text"]
    [preview] = [p for p in fake_telegram.posts("sendMessage") if p["chat_id"] == MASTER]
    assert page in preview["text"]
    assert sent_to(fake_telegram, operator) == []


async def test_a_skipped_post_is_not_remembered_for_spotting_duplicates(
    log_in: LogIn,
    fake_mtproto: FakeMtproto,
    fake_telegram: FakeTelegram,
    fake_daraz: FakeDaraz,
    fake_web: FakeWeb,
    send_update: Webhook,
    run_jobs: RunJobs,
) -> None:
    portal = await listening(log_in, fake_mtproto, channels=(DEALS_BD, GADGET_DEALS))
    await with_destinations(portal, fake_telegram)
    await connect(portal, fake_daraz, SESSION)
    for chat_id in (DEALS_BD, GADGET_DEALS):
        changed = await portal.set_listened_channel(chat_id, approval_mode="auto_when_clean")
        assert changed.status_code == 200, changed.text
    fake_web.redirect(SHORT, FREEBIE)

    # The air fryer with a Freebie link behind a short link: forwarded, then skipped.
    await fake_mtproto.post(
        DEALS_BD, channel_post(10, "Air fryer, and help me win", AIR_FRYER, SHORT)
    )
    await deliver(fake_mtproto, send_update, run_jobs)
    assert published_to(fake_telegram) == []

    # The same product on its own is the first post of it: it is not held as a Duplicate.
    await fake_mtproto.post(GADGET_DEALS, channel_post(20, "Air fryer deal", AIR_FRYER))
    await deliver(fake_mtproto, send_update, run_jobs)

    assert sorted(published_to(fake_telegram)) == sorted(DESTINATIONS)
    assert fake_telegram.review_summaries() == []
